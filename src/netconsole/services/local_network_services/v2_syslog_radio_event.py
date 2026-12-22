"""Bounded read-time interpretation of an independently verified H3C Syslog payload."""

from dataclasses import dataclass

from netconsole.services.local_network_services.wmesh_event_parser import WmeshRealtimeParser, _event_identity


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
    )
