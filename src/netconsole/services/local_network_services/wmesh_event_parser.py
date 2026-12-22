"""Pure H3C WMESH, IFNET and CFGMAN event parsing shared by both product paths."""

import re
from datetime import datetime
from typing import Any

_WMESH_EVENT_RE = re.compile(
    r"WMESH/\d+/(?P<event>MESH_LINKUP|MESH_LINKDOWN|MESH_ACTIVELINK_SWITCH)\s*:",
    re.IGNORECASE,
)
_IFNET_EVENT_RE = re.compile(r"IFNET/\d+/PHY_UPDOWN\s*:", re.IGNORECASE)
_CFGMAN_EVENT_RE = re.compile(
    r"CFGMAN/\d+/CFGMAN_CFGCHANGED\s*:", re.IGNORECASE
)
_CFGMAN_FIELD_RE = re.compile(
    r"-(?P<key>[A-Za-z][A-Za-z0-9_]*)=(?P<value>.*?)(?=-[A-Za-z][A-Za-z0-9_]*=|;|$)",
    re.DOTALL,
)
_LINKUP_RE = re.compile(
    r"mesh\s+link\s+on\s+(?:the\s+)?interface\s+(?P<interface>\S+)\s+is\s+up\s*:\s*"
    r".*?peer\s+MAC\s*=\s*(?P<peer_mac>[0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4})"
    r".*?peer\s+radio\s+mode\s*=\s*(?P<radio_mode>\d+)"
    r".*?RSSI\s*=\s*(?P<rssi>-?\d+)",
    re.IGNORECASE | re.DOTALL,
)
_LINKDOWN_RE = re.compile(
    r"mesh\s+link\s+on\s+(?:the\s+)?interface\s+(?P<interface>\S+)\s+is\s+down\s*:\s*"
    r".*?peer\s+MAC\s*=\s*(?P<peer_mac>[0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4})"
    r".*?RSSI\s*=\s*(?P<rssi>-?\d+)\s*,?\s*reason\s*:\s*(?P<reason>.+?)\.?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_ACTIVE_LINK_SWITCH_RE = re.compile(
    r"switch\s+an\s+active\s+link\s+from\s+(?P<old>\S+)\s+to\s+(?P<new>\S+)\s*:\s*"
    r"peer\s+quantity\s*=\s*(?P<peer_quantity>\d+)\s*,\s*"
    r"link\s+quantity\s*=\s*(?P<link_quantity>\d+)\s*,\s*"
    r"switch\s+reason\s*=\s*(?P<reason>\d+)\s*\.",
    re.IGNORECASE | re.DOTALL,
)
_ACTIVE_LINK_ENDPOINT_RE = re.compile(
    r"^(?P<radio>[0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4})_"
    r"(?P<peer>[0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4})"
    r"\((?P<rssi>-?\d+)\)$"
)
_ACTIVE_LINK_SINGLE_MAC_ENDPOINT_RE = re.compile(
    r"^(?:.*?)_?(?P<peer>[0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4})"
    r"\((?P<rssi>-?\d+)\)$"
)
_IFNET_PHY_RE = re.compile(
    r"physical\s+state\s+on\s+the\s+interface\s+(?P<interface>\S+)\s+changed\s+to\s+(?P<state>up|down)\b",
    re.IGNORECASE,
)
_LEGACY_PEER_RE = re.compile(
    r"(?P<name>[A-Za-z0-9_.-]+)_?(?P<mac>[0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4})",
    re.IGNORECASE,
)
_DEVICE_TIME_RE = re.compile(
    r"(?:<\d+>)?[*%#]?(?P<month>[A-Za-z]{3})\s+(?P<day>\d{1,2})\s+"
    r"(?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})(?::(?P<millisecond>\d{1,3}))?"
    r"(?:\s+(?P<year>\d{4}))?",
)
_MONTHS = {
    name: index
    for index, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"),
        start=1,
    )
}


def _event_identity(raw_text: str) -> tuple[str, str] | None:
    event_match = _WMESH_EVENT_RE.search(raw_text)
    if event_match:
        return "WMESH", event_match.group("event").upper()
    if _IFNET_EVENT_RE.search(raw_text):
        return "IFNET", "IFNET_PHY_UPDOWN"
    if _CFGMAN_EVENT_RE.search(raw_text):
        return "CFGMAN", "CFGMAN_CFGCHANGED"
    return None


class WmeshRealtimeParser:
    def parse(self, raw_text: str, *, receive_time: datetime) -> dict[str, Any] | None:
        """Historical caller clock policy is retained; new V2 never invokes it."""
        parsed = self.parse_payload(raw_text)
        if parsed is None:
            return None
        family, event_type = parsed.pop("event_family"), parsed.pop("event_type")
        return {"event_type": event_type, "event_family": family,
                "device_time": _parse_device_time(raw_text, receive_time), **parsed}

    def parse_payload(self, raw_text: str) -> dict[str, Any] | None:
        """Interpret event payload only, without inventing a device date or zone."""
        identity = _event_identity(raw_text)
        if identity is None:
            return None
        event_family, event_type = identity
        if event_family == "WMESH":
            payload = self._parse_wmesh_event(event_type, raw_text)
        elif event_family == "IFNET":
            payload = self._parse_ifnet_event(raw_text)
        else:
            payload = self._parse_cfgman_event(raw_text)
        if payload is None:
            return None
        return {"event_type": event_type, "event_family": event_family, **payload}

    @staticmethod
    def _parse_wmesh_event(event_type: str, raw_text: str) -> dict[str, Any] | None:
        if event_type == "MESH_LINKUP":
            match = _LINKUP_RE.search(raw_text)
            if not match:
                return _legacy_link_event(raw_text)
            peer_mac = match.group("peer_mac")
            return {
                "peer_name": "",
                "peer_mac": peer_mac,
                "previous_peer_name": "",
                "previous_peer_mac": "",
                "details": {
                    "mesh_interface": match.group("interface"),
                    "peer_mac": peer_mac,
                    "peer_radio_mode": int(match.group("radio_mode")),
                    "rssi": int(match.group("rssi")),
                },
            }
        if event_type == "MESH_LINKDOWN":
            match = _LINKDOWN_RE.search(raw_text)
            if not match:
                return _legacy_link_event(raw_text)
            peer_mac = match.group("peer_mac")
            reason = match.group("reason").strip().rstrip(".")
            reason_code = _linkdown_reason_code(reason)
            return {
                "peer_name": "",
                "peer_mac": peer_mac,
                "previous_peer_name": "",
                "previous_peer_mac": "",
                "details": {
                    "mesh_interface": match.group("interface"),
                    "peer_mac": peer_mac,
                    "rssi": int(match.group("rssi")),
                    "reason_raw": reason,
                    "reason_code": reason_code,
                    "reason_label": _linkdown_reason_label(reason_code),
                },
            }
        match = _ACTIVE_LINK_SWITCH_RE.search(raw_text)
        if not match:
            return None
        old = _parse_active_endpoint(match.group("old"))
        new = _parse_active_endpoint(match.group("new"))
        return {
            "peer_name": "",
            "peer_mac": str(new["peer_mac"] or ""),
            "previous_peer_name": "",
            "previous_peer_mac": str(old["peer_mac"] or ""),
            "details": {
                "old_peer_radio_mac": old["radio_mac"],
                "old_peer_mac": old["peer_mac"],
                "old_rssi": old["rssi"],
                "old_active_link_missing": old["missing"],
                "new_peer_radio_mac": new["radio_mac"],
                "new_peer_mac": new["peer_mac"],
                "new_rssi": new["rssi"],
                "peer_quantity": int(match.group("peer_quantity")),
                "link_quantity": int(match.group("link_quantity")),
                "switch_reason_code": int(match.group("reason")),
            },
        }

    @staticmethod
    def _parse_ifnet_event(raw_text: str) -> dict[str, Any] | None:
        match = _IFNET_PHY_RE.search(raw_text)
        if not match:
            return None
        return {
            "peer_name": "",
            "peer_mac": "",
            "previous_peer_name": "",
            "previous_peer_mac": "",
            "interface_name": match.group("interface"),
            "interface_type": (
                "RADIO"
                if match.group("interface").casefold().startswith("wlan-radio")
                else "OTHER"
            ),
            "physical_state": match.group("state").upper(),
            "details": {
                "interface": match.group("interface"),
                "interface_name": match.group("interface"),
                "interface_type": (
                    "RADIO"
                    if match.group("interface")
                    .casefold()
                    .startswith("wlan-radio")
                    else "OTHER"
                ),
                "physical_state": match.group("state").upper(),
            },
        }

    @staticmethod
    def _parse_cfgman_event(raw_text: str) -> dict[str, Any] | None:
        marker = _CFGMAN_EVENT_RE.search(raw_text)
        if marker is None:
            return None
        tail = raw_text[marker.end() :]
        fields = {
            match.group("key").casefold(): match.group("value").strip()
            for match in _CFGMAN_FIELD_RE.finditer(tail)
        }
        message = tail.split(";", 1)[1].strip() if ";" in tail else ""
        return {
            "peer_name": "",
            "peer_mac": "",
            "previous_peer_name": "",
            "previous_peer_mac": "",
            "cfg_event_index": fields.get("eventindex", ""),
            "cfg_command_source": fields.get("commandsource", "").casefold(),
            "cfg_source": fields.get("configsource", "").casefold(),
            "cfg_destination": fields.get(
                "configdestination", ""
            ).casefold(),
            "details": {
                "cfg_fields": fields,
                "cfg_event_index": fields.get("eventindex", ""),
                "cfg_command_source": fields.get(
                    "commandsource", ""
                ).casefold(),
                "cfg_source": fields.get("configsource", "").casefold(),
                "cfg_destination": fields.get(
                    "configdestination", ""
                ).casefold(),
                "message": message.rstrip("."),
            },
        }


def _parse_device_time(raw_text: str, receive_time: datetime) -> str:
    match = _DEVICE_TIME_RE.search(raw_text)
    if not match:
        return ""
    month = _MONTHS.get(match.group("month").casefold())
    if month is None:
        return ""
    value = datetime(
        int(match.group("year") or receive_time.year),
        month,
        int(match.group("day")),
        int(match.group("hour")),
        int(match.group("minute")),
        int(match.group("second")),
        int((match.group("millisecond") or "0").ljust(3, "0")[:3]) * 1000,
        tzinfo=receive_time.tzinfo,
    )
    return value.isoformat(timespec="milliseconds")


def _parse_active_endpoint(value: str) -> dict[str, Any]:
    candidate = str(value or "").strip()
    if candidate.casefold() == "na_0000-0000-0000(0)":
        return {"radio_mac": "", "peer_mac": "", "rssi": None, "missing": True}
    match = _ACTIVE_LINK_ENDPOINT_RE.fullmatch(candidate)
    if match:
        return {
            "radio_mac": match.group("radio"),
            "peer_mac": match.group("peer"),
            "rssi": int(match.group("rssi")),
            "missing": False,
        }
    single = _ACTIVE_LINK_SINGLE_MAC_ENDPOINT_RE.fullmatch(candidate)
    if single:
        return {
            "radio_mac": "",
            "peer_mac": single.group("peer"),
            "rssi": int(single.group("rssi")),
            "missing": False,
        }
    return {"radio_mac": "", "peer_mac": "", "rssi": None, "missing": False}


def _linkdown_reason_code(reason: str) -> str:
    normalized = " ".join(str(reason or "").casefold().split())
    if "weak rssi" in normalized:
        return "WEAK_RSSI_LOCAL" if "local" in normalized else "WEAK_RSSI"
    if "radio status change" in normalized:
        return "RADIO_STATUS_CHANGE_LOCAL" if "local" in normalized else "RADIO_STATUS_CHANGE"
    return "UNKNOWN"


def _linkdown_reason_label(reason_code: str) -> str:
    return {
        "WEAK_RSSI_LOCAL": "弱信号（本端）",
        "WEAK_RSSI": "弱信号",
        "RADIO_STATUS_CHANGE_LOCAL": "射频状态变化（本端）",
        "RADIO_STATUS_CHANGE": "射频状态变化",
    }.get(reason_code, "未知原因")


def _legacy_link_event(raw_text: str) -> dict[str, Any] | None:
    """Keep historical compact WMESH records parseable when detail fields are absent."""

    match = _LEGACY_PEER_RE.search(raw_text)
    if not match:
        return None
    return {
        "peer_name": match.group("name"),
        "peer_mac": match.group("mac"),
        "previous_peer_name": "",
        "previous_peer_mac": "",
        "details": {"legacy_compact_format": True},
    }

