"""H3C AC Mesh-Link command detection and Comware V9 response parsing."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from netconsole.core.ap_identity.normalizers import normalize_mac


C08_MESH_V9 = "display wlan mesh-link ap"
CLI_FAILURE_MARKERS = (
    "% unrecognized command", "% incomplete command", "% wrong parameter", "permission denied", "error:",
)


def needs_mesh_v5_fallback(output: str) -> bool:
    text = str(output or "")
    lowered = text.casefold()
    return not text.strip() or any(marker in lowered for marker in CLI_FAILURE_MARKERS)


@dataclass(frozen=True)
class VehicleMrMeshLink:
    local_ap_name: str
    peer_name: str
    peer_name_canonical: str = ""
    peer_mac: str = ""
    local_mac: str = ""
    status: str = ""
    rssi: int | None = None
    rx_packets: int | None = None
    tx_packets: int | None = None


@dataclass(frozen=True)
class VehicleMrMeshParseResult:
    ac_time: str = ""
    links: list[VehicleMrMeshLink] = field(default_factory=list)
    parse_status: str = "OK"
    error_message: str = ""


def parse_ac_clock_line(line: str, fallback: datetime | None = None) -> str:
    fallback = fallback or datetime.now()
    date_match = re.search(r"(?P<date>\d{1,2}/\d{1,2}/\d{4})", str(line or ""))
    time_match = re.search(r"(?P<time>\d{1,2}:\d{2}:\d{2})", str(line or ""))
    if not time_match:
        return fallback.strftime("%Y-%m-%d %H:%M:%S")
    time_text = time_match.group("time")
    if date_match:
        parsed = datetime.strptime(f"{date_match.group('date')} {time_text}", "%m/%d/%Y %H:%M:%S")
        return parsed.strftime("%Y-%m-%d %H:%M:%S")
    return f"{fallback:%Y-%m-%d} {time_text}"


def canonical_peer_name(value: object) -> str:
    text = re.sub(r"\s+", " ", str(value or "").strip())
    text = re.sub(r"(?i)\b(AP|MR)\s*-\s*(CT|CW)\b", lambda match: f"{match.group(1).upper()}-{match.group(2).upper()}", text)
    return text


class VehicleMrMeshLinkParser:
    def parse(self, raw_text: str) -> VehicleMrMeshParseResult:
        raise NotImplementedError


class H3CComwareV9VehicleMrMeshLinkParser(VehicleMrMeshLinkParser):
    _clock_re = re.compile(r"^\s*(?P<time>\d{1,2}:\d{2}:\d{2})\b")
    _clock_date_re = re.compile(r"^\s*(?P<time>\d{1,2}:\d{2}:\d{2})\b.*?\b(?P<date>\d{1,2}/\d{1,2}/\d{4})\b")
    _ap_re = re.compile(r"^\s*AP\s+name\s*:\s*(?P<name>.+?)\s*$", re.IGNORECASE)
    _peer_re = re.compile(
        r"^\s*(?P<peer>.+?)\s+"
        r"(?P<peer_mac>[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4})\s+"
        r"(?P<local_mac>[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4})\s+"
        r"(?P<status>\S+)\s+"
        r"(?P<rssi>-?\d+|-)\s+"
        r"(?P<rx>\d+)\s*/\s*(?P<tx>\d+)\s*$"
    )
    _peer_without_name_re = re.compile(
        r"^\s*(?P<peer_mac>[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4})\s+"
        r"(?P<local_mac>[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4}[-:.]?[0-9a-fA-F]{4})\s+"
        r"(?P<status>\S+)\s+"
        r"(?P<rssi>-?\d+|-)\s+"
        r"(?P<rx>\d+)\s*/\s*(?P<tx>\d+)\s*$"
    )

    def parse(self, raw_text: str) -> VehicleMrMeshParseResult:
        ac_time = ""
        links: list[VehicleMrMeshLink] = []
        current_ap = ""
        try:
            for raw_line in raw_text.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                clock_match = self._clock_date_re.match(line) or self._clock_re.match(line)
                if clock_match and not ac_time:
                    ac_time = parse_ac_clock_line(line)
                    continue
                ap_match = self._ap_re.match(line)
                if ap_match:
                    current_ap = ap_match.group("name").strip()
                    continue
                if "Peer Name" in line and "Peer Mac" in line:
                    continue
                if line.startswith("<") or line.lower().startswith("display ") or line.lower().startswith("time zone"):
                    continue
                match = self._peer_re.match(line) or self._peer_without_name_re.match(line)
                if not match or not current_ap:
                    continue
                rssi_text = match.group("rssi")
                peer_name = match.groupdict().get("peer", "").strip()
                links.append(
                    VehicleMrMeshLink(
                        local_ap_name=current_ap,
                        peer_name=peer_name,
                        peer_name_canonical=canonical_peer_name(peer_name),
                        peer_mac=normalize_mac(match.group("peer_mac")),
                        local_mac=normalize_mac(match.group("local_mac")),
                        status=match.group("status").strip(),
                        rssi=int(rssi_text) if rssi_text.lstrip("-").isdigit() else None,
                        rx_packets=int(match.group("rx")),
                        tx_packets=int(match.group("tx")),
                    )
                )
        except Exception as exc:
            return VehicleMrMeshParseResult(ac_time=ac_time, links=links, parse_status="FAILED", error_message=str(exc))
        if not ac_time:
            if not links:
                return VehicleMrMeshParseResult(ac_time=ac_time, links=links, parse_status="FAILED", error_message="解析失败/格式未适配：未找到 AC 时间")
        return VehicleMrMeshParseResult(ac_time=ac_time, links=links, parse_status="OK")
