"""Exact H3C switch-history reported rows, not reconstructed transitions."""
import re
from datetime import datetime

from netconsole.core.mr_collect.parser.online_mr_parser import SWITCH_HISTORY_ROW_RE
from netconsole.services.online_mr.v2_native_mesh_projection import MAX_MR_MESH_RAW

MR_SWITCH_HISTORY_COMMAND = "display wlan mesh-link switch-history"
_OPEN = re.compile(r"(<[^<>\s]{1,80}>)\s*" + re.escape(MR_SWITCH_HISTORY_COMMAND), re.IGNORECASE)
_HEADER = re.compile(r"Peer Name\s+Peer MAC\s+Reason\s+In/Out RSSI\s+Switched At\s+ActiveTime", re.IGNORECASE)


def parse_native_mr_switch_history(payload: bytes) -> tuple[tuple, ...]:
    if type(payload) is not bytes or not 1 <= len(payload) <= MAX_MR_MESH_RAW:
        raise ValueError("MR switch-history bounded exact response required")
    text = payload.decode("utf-8", errors="strict")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x85\u2028\u2029]|--\s*more\s*--", text, re.IGNORECASE):
        raise ValueError("MR switch-history incomplete terminal response")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    opening = _OPEN.fullmatch(lines[0]) if len(lines) >= 3 else None
    if opening is None or not _HEADER.fullmatch(lines[1]) or lines[-1] != opening[1]:
        raise ValueError("MR switch-history lacks matching command and complete table")
    records = []
    for line in lines[2:-1]:
        if re.fullmatch(r"-{2,}(?:[ \t]+-{2,})*", line):
            continue
        # Keep the leading whitespace needed by the mature row regex for empty peer name.
        match = SWITCH_HISTORY_ROW_RE.fullmatch(" " + line)
        if match is None:
            raise ValueError("MR switch-history unknown row; retain Raw instead of partial Facts")
        row = match.groupdict()
        stamp = row["switched_at"]
        # Leap year chosen solely to check valid month/day syntax; never output it.
        datetime.strptime("2000-" + stamp, "%Y-%m-%d %H:%M:%S")
        in_rssi, out_rssi = int(row["in_rssi"]), int(row["out_rssi"])
        reason, role = row["reason"], row["role"] or ""
        if not (1 <= len(reason) <= 256 and len(role) <= 32
                and -256 <= in_rssi <= 256 and -256 <= out_rssi <= 256):
            raise ValueError("MR switch-history reported value outside supported bounds")
        records.append((row["peer_name"],row["peer_mac"],role,reason,in_rssi,out_rssi,stamp,row["active_time"]))
        if len(records) > 256:
            raise ValueError("MR switch-history bounded row count exceeded")
    if not records:
        raise ValueError("MR switch-history no positive reported rows; retain Raw")
    return tuple(records)
