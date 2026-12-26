"""Interpret one complete approved MR Mesh-Link command response.

Reuse the mature table row parser without accepting its historical fallback
clock/radio defaults or incomplete repeat-stream fragments.
"""

import re

from netconsole.core.mr_collect.parser.online_mr_parser import parse_mesh_link_row
from netconsole.services.online_mr.collection_commands import TASK_COMMANDS

MR_MESH_COMMAND = TASK_COMMANDS["mesh_link"][1]
MAX_MR_MESH_RAW = 4 * 1024 * 1024
_OPEN = re.compile(r"(<[^<>\s]{1,80}>)\s*" + re.escape(MR_MESH_COMMAND), re.IGNORECASE)
_HEADER = re.compile(r"Peer Name\s+Peer MAC\s+RSSI\s+BSSID\s+Interface\s+Link state\s+Online time", re.IGNORECASE)
_SEPARATOR = re.compile(r"-{2,}(?:[ \t]+-{2,})*")


def parse_native_mr_mesh_rows(payload: bytes) -> tuple[tuple, ...]:
    """Return only explicit positive observations; no inferred zero or current state."""
    return tuple(record for _, record in locate_native_mr_mesh_rows(payload))


def locate_native_mr_mesh_rows(payload: bytes) -> tuple[tuple[int, tuple], ...]:
    """Bind each verified table row to its one-based original response line."""
    if type(payload) is not bytes or not 1 <= len(payload) <= MAX_MR_MESH_RAW:
        raise ValueError("MR Mesh-Link bounded command response required")
    text = payload.decode("utf-8", errors="strict")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x85\u2028\u2029]|--\s*more\s*--", text, re.IGNORECASE):
        raise ValueError("MR Mesh-Link response has terminal control or incomplete paging")
    lines = [(number, line.strip()) for number, line in enumerate(text.splitlines(), 1) if line.strip()]
    opening = _OPEN.fullmatch(lines[0][1]) if len(lines) >= 3 else None
    if opening is None or not _HEADER.fullmatch(lines[1][1]) or lines[-1][1] != opening[1]:
        raise ValueError("MR Mesh-Link lacks complete verified table and matching command prompt")
    records = []
    for number, line in lines[2:-1]:
        if _SEPARATOR.fullmatch(line):
            continue
        row = parse_mesh_link_row(line)
        if row is None:
            raise ValueError("MR Mesh-Link response contains unrecognized table row")
        peer, mac, bssid, interface, state, rssi, mode, online = (
            row["peer_name"], row["peer_mac"], row["bssid"], row["interface"], row["link_state_raw"],
            row["rssi"], row["radio_mode"], row["online_time"],
        )
        if (len(peer) > 256 or not 1 <= len(interface) <= 80 or not 1 <= len(state) <= 80
            or len(mode) > 32 or len(online) > 80 or type(rssi) is not int or not -256 <= rssi <= 256):
            raise ValueError("MR Mesh-Link explicit observation outside supported bounds")
        records.append((number, (peer, mac, bssid, interface, state, rssi, mode, online)))
        if len(records) > 256:
            raise ValueError("MR Mesh-Link bounded observation count exceeded")
    if not records:
        raise ValueError("MR Mesh-Link no positive observations; preserve Raw without inferring zero online state")
    return tuple(records)
