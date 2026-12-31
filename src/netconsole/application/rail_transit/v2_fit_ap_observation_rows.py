"""Stable AC inventory locations in the original decoded command envelope."""

from hashlib import sha256
import json

from netconsole.parsers.h3c.ac.wlan_ap_parser import _parse_ap_row


INVENTORY_COMMAND = "display wlan ap all"
INVENTORY_KIND = "INVENTORY"


def original_inventory_rows(payload):
    outputs = json.loads(payload)
    text = outputs.get(INVENTORY_COMMAND)
    if type(text) is not str:
        raise ValueError("original AC inventory command is unavailable")
    rows = {}
    for ordinal, line in enumerate(text.splitlines(), 1):
        if _parse_ap_row(line.strip()) is not None:
            if len(rows) >= 5000:
                raise ValueError("original AC inventory exceeds observation bound")
            rows[(INVENTORY_KIND, ordinal)] = {
                "command": INVENTORY_COMMAND, "line_number": ordinal,
                "line_sha256": sha256(line.encode("utf-8")).hexdigest(),
                "command_sha256": sha256(text.encode("utf-8")).hexdigest(),
            }
    return rows
