"""Bounded read-time interpretation of an independently verified H3C Syslog payload."""

from dataclasses import dataclass
import re

from netconsole.services.local_network_services.wmesh_event_parser import WmeshRealtimeParser, _event_identity

# The WX2800X/WSG1800X System Log Messages Reference documents LOG_ONLINE
# with "came online". The original AP_* reports use "went" in both directions.
APMGR_TRANSITIONS = {
    "APMGR_AP_ONLINE": ("AP_ONLINE", "RUN", "went online"),
    "APMGR_AP_OFFLINE": ("AP_OFFLINE", "IDLE", "went offline"),
    "APMGR_LOG_ONLINE": ("AP_ONLINE", "RUN", "came online"),
    "APMGR_LOG_OFFLINE": ("AP_OFFLINE", "IDLE", "went offline"),
}
_APMGR_TAGS = "|".join(APMGR_TRANSITIONS)
_APMGR_EVENT_RE = re.compile(
    rf"APMGR/\d+/(?P<event>{_APMGR_TAGS})\s*:\s*",
    re.IGNORECASE,
)
_APMGR_AP_STATE_RE = re.compile(
    r"AP\s+(?P<ap_name>.+?)\s+(?P<verb>went|came)\s+(?P<direction>online|offline)\.\s+"
    r"State\s+changed\s+to\s+(?P<state>Run|Idle)\.\s*",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class SyslogRadioEvent:
    """Payload evidence only; no inferred MR/vehicle, clock, link or active state."""

    state: str
    family: str | None = None
    event_type: str | None = None
    peer_mac: str | None = None
    previous_peer_mac: str | None = None
    reported_rssi: int | None = None
    previous_reported_rssi: int | None = None
    interface_name: str | None = None
    physical_state: str | None = None
    reason_code: str | None = None
    switch_reason_code: int | None = None
    old_active_link_missing: bool | None = None
    peer_radio_mac: str | None = None
    previous_peer_radio_mac: str | None = None
    reported_peer_quantity: int | None = None
    reported_link_quantity: int | None = None
    reported_peer_radio_mode: int | None = None
    reason_raw: str | None = None
    interface_type: str | None = None
    ap_name: str | None = None
    ap_reported_state: str | None = None


def classify_verified_syslog_radio_event(payload: bytes, *, parsed: bool) -> SyslogRadioEvent:
    """Derive presentation from original Raw, not the generic Fact's stripped message.

    The original observation is already independently verified and its original
    bytes retained. The generic parser's bound/strict UTF-8 decision applies:
    unsupported or malformed event syntax does not invalidate the Syslog Fact.
    Radio evidence is not a persisted second Fact or a vehicle attribution.
    """
    if not parsed:
        return SyslogRadioEvent("RAW_ONLY")
    raw_text = payload.rstrip(b"\x00\r\n").decode("utf-8", errors="strict")
    apmgr = _APMGR_EVENT_RE.search(raw_text)
    if apmgr is not None:
        family, event_type = "APMGR", apmgr.group("event").upper()
        match = _APMGR_AP_STATE_RE.fullmatch(raw_text[apmgr.end():].strip())
        if match is None:
            return SyslogRadioEvent("MALFORMED", family, event_type)
        reported_phrase = f"{match.group('verb')} {match.group('direction')}".lower()
        reported_state = match.group("state").upper()
        _, expected_state, expected_phrase = APMGR_TRANSITIONS[event_type]
        ap_name = match.group("ap_name").strip()
        if (reported_phrase != expected_phrase or reported_state != expected_state
                or not ap_name or len(ap_name) > 128
                or any(ord(char) < 32 or ord(char) == 127 for char in ap_name)):
            return SyslogRadioEvent("MALFORMED", family, event_type)
        return SyslogRadioEvent(
            "PARSED", family, event_type, ap_name=ap_name,
            ap_reported_state=reported_state,
        )
    identity = _event_identity(raw_text)
    if identity is None:
        return SyslogRadioEvent("UNSUPPORTED")
    family, event_type = identity
    try:
        event = WmeshRealtimeParser().parse_payload(raw_text)
    except (ValueError, OverflowError):
        event = None
    if event is None:
        return SyslogRadioEvent("MALFORMED", family, event_type)
    details = event["details"]
    # Legacy syntax accepts arbitrary-width decimal strings. The V2 wire
    # projection must not emit unbounded numbers or lose precision in JS.
    for key in ("new_rssi", "rssi", "old_rssi", "switch_reason_code"):
        number = details.get(key)
        if number is not None and (type(number) is not int or not -(1 << 31) <= number < (1 << 31)):
            return SyslogRadioEvent("MALFORMED", family, event_type)
    for key in ("peer_quantity", "link_quantity", "peer_radio_mode"):
        number = details.get(key)
        if number is not None and (type(number) is not int or not 0 <= number < (1 << 31)):
            return SyslogRadioEvent("MALFORMED", family, event_type)
    state = "PARSED"
    if (
        details.get("legacy_compact_format")
        or (event_type == "MESH_ACTIVELINK_SWITCH" and (
            not event["peer_mac"] or (not event["previous_peer_mac"] and not details["old_active_link_missing"])
        ))
        or (family == "CFGMAN" and not details["cfg_fields"])
    ):
        state = "PARTIAL"
    return SyslogRadioEvent(
        state, family, event_type, event.get("peer_mac") or None, event.get("previous_peer_mac") or None,
        details.get("new_rssi", details.get("rssi")), details.get("old_rssi"),
        details.get("mesh_interface", details.get("interface_name")),
        details.get("physical_state"), details.get("reason_code"), details.get("switch_reason_code"),
        details.get("old_active_link_missing"),
        # The source reports two different MACs in each switch endpoint;
        # preserve both instead of substituting one for an AP identity.
        peer_radio_mac=details.get("new_peer_radio_mac") or None,
        previous_peer_radio_mac=details.get("old_peer_radio_mac") or None,
        reported_peer_quantity=details.get("peer_quantity"),
        reported_link_quantity=details.get("link_quantity"),
        reported_peer_radio_mode=details.get("peer_radio_mode"),
        reason_raw=details.get("reason_raw") or None,
        interface_type=details.get("interface_type"),
        ap_name=details.get("ap_name"),
        ap_reported_state=details.get("ap_reported_state"),
    )
