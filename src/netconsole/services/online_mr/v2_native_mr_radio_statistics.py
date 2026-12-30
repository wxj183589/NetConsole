"""Collect bounded counters from one complete, approved H3C MR command."""

import re
from typing import NamedTuple

from netconsole.core.mr_collect.parser.online_mr_parser import (
    AP_RADIO_STAT_COUNTERS, parse_ap_radio_statistics_text,
)
from netconsole.services.online_mr.v2_native_mesh_projection import MAX_MR_MESH_RAW

MR_RADIO_STATISTICS = "MR_RADIO_STATISTICS"
MR_RADIO_SCOPED_OPERATIONS = frozenset({"MR_CHANNEL_BUSY", MR_RADIO_STATISTICS})
SUPPORTED_AR5DRV_RADIOS = (1, 2, 3)

_PROMPT = r"<[^<>\s]{1,80}>"
_OPEN = re.compile(rf"(?P<prompt>{_PROMPT})\s*display ar5drv (?P<radio>[1-3]) statistics", re.IGNORECASE)
_CLOSE = re.compile(_PROMPT)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x85\u2028\u2029]|--\s*more\s*--", re.IGNORECASE)
_FIELD = re.compile(r"(?P<key>\w+)\s*:\s*(?P<value>.*)")
_COUNTER_VALUES = re.compile(r"[0-9]{1,19}(?:[ \t]+[0-9]{1,19}){0,3}")
_RADIO_FIELD = re.compile(r"Radio(?:\s*(?:ID|Index|Number))?\s*:\s*(?P<value>[0-9]+)", re.IGNORECASE)
_COUNTER_NAMES = {name.lower(): name for name in AP_RADIO_STAT_COUNTERS}
_COMPONENT_COUNTERS = frozenset({"TxRetryFrmCnt", "TxErrFrmCnt", "TxDiscardFrmCnt"})
_MAX_COUNTER = (1 << 63) - 1


class NativeMrRadioCounter(NamedTuple):
    radio: int
    raw_line_number: int
    counter: str
    component: int | None
    value: int


def native_mr_radio_statistics_command(radio: int) -> str:
    if type(radio) is not int or radio not in SUPPORTED_AR5DRV_RADIOS:
        raise ValueError("MR radio statistics require an approved ar5drv radio selector")
    return f"display ar5drv {radio} statistics"


def parse_native_mr_radio_statistics(payload: bytes, *, radio: int) -> tuple[NativeMrRadioCounter, ...]:
    native_mr_radio_statistics_command(radio)
    if type(payload) is not bytes or not 1 <= len(payload) <= MAX_MR_MESH_RAW:
        raise ValueError("MR radio statistics require bounded Raw")
    text = payload.decode("utf-8", errors="strict")
    if _CONTROL.search(text):
        raise ValueError("MR radio statistics contain terminal control or incomplete paging")
    lines = [(number, line.strip()) for number, line in enumerate(text.splitlines(), 1) if line.strip()]
    if len(lines) < 4:
        raise ValueError("MR radio statistics response is incomplete")
    opening = _OPEN.fullmatch(lines[0][1])
    if opening is None or int(opening["radio"]) != radio:
        raise ValueError("MR radio statistics echo differs from the approved radio")
    if not _CLOSE.fullmatch(lines[-1][1]) or lines[-1][1].casefold() != opening["prompt"].casefold():
        raise ValueError("MR radio statistics response lacks the matching closing prompt")
    body = lines[1:-1]
    titles = [index for index, (_, line) in enumerate(body) if line.casefold() == "[radio statistics]"]
    if len(titles) != 1 or any(line.startswith("<") for _, line in body):
        raise ValueError("MR radio statistics require one recognized response")
    if any(match["value"] != str(radio) for _, line in body if (match := _RADIO_FIELD.fullmatch(line))):
        raise ValueError("MR radio statistics reported radio differs from the approved radio")

    counters = {}
    for number, line in body[titles[0] + 1:]:
        field = _FIELD.fullmatch(line)
        if field is None or (counter := _COUNTER_NAMES.get(field["key"].lower())) is None:
            continue
        if counter in counters or not _COUNTER_VALUES.fullmatch(field["value"]):
            raise ValueError("MR radio statistics contain duplicate or malformed counters")
        counters[counter] = number, line
    if not counters:
        raise ValueError("MR radio statistics response has no recognized counters")
    parsed = parse_ap_radio_statistics_text("\n".join(line for _, line in counters.values()))["counter_values"]
    rows = []
    for counter, (number, _) in counters.items():
        values = parsed[counter]
        allowed_counts = (1, 4) if counter in _COMPONENT_COUNTERS else (1,)
        if len(values) not in allowed_counts or any(value > _MAX_COUNTER for value in values):
            raise ValueError("MR radio statistics counter is outside supported bounds")
        rows.extend(NativeMrRadioCounter(radio, number, counter, index if len(values) > 1 else None, value)
                    for index, value in enumerate(values, 1))
    return tuple(rows)
