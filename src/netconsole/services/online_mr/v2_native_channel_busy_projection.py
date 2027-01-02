"""Strictly parse one complete, radio-scoped native Channel Busy response.

This parser deliberately does not use the historical Online MR fallback parser.
Only rows inside a complete command envelope and a recognized table are facts.
"""

from dataclasses import dataclass
import re

MAX_CHANNEL_BUSY_RAW = 4 * 1024 * 1024
_COMMAND = "display ar5drv {radio} channelbusy"
_OPEN = re.compile(r"(?P<prompt><[^<>\s]{1,80}>)\s*(?P<command>display ar5drv [1-3] channelbusy)", re.IGNORECASE)
_CLOSE = re.compile(r"<[^<>\s]{1,80}>")
_TITLE = re.compile(r"ChannelBusy information", re.IGNORECASE)
_CHANNEL = re.compile(r"Ctl Channel\s*:\s*(?P<value>\d+)", re.IGNORECASE)
_BAND = re.compile(r"(?:Channel Band|BandWidth)\s*:\s*(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>[MG](?:Hz)?)?", re.IGNORECASE)
_INTERVAL = re.compile(r"Record Interval\(s\)\s*:\s*(?P<value>\d+)", re.IGNORECASE)
_DATE = re.compile(r"Date/Month/Year\s*:\s*(?P<day>\d{1,2})/(?P<month>\d{1,2})/(?P<year>\d{4})", re.IGNORECASE)
_HEADER = re.compile(r"Time\(h/m/s\):\s+CtlBusy\(%\)\s+TxBusy\(%\)\s+RxBusy\(%\)(?:\s+ExtBusy\(%\))?", re.IGNORECASE)
_ROW = re.compile(r"(?P<index>0?[1-9][0-9]{0,2})\s+(?P<time>\d{2}:\d{2}:\d{2})\s+(?P<ctl>\d{1,3}|-)\s+(?P<tx>\d{1,3}|-)\s+(?P<rx>\d{1,3}|-)(?:\s+(?P<ext>\d{1,3}|-))?")
_SEPARATOR = re.compile(r"-{2,}(?:[ \t]+-{2,})*")


@dataclass(frozen=True, slots=True)
class NativeChannelBusyRow:
    radio: int
    row_index: int
    device_time: str
    ctl_busy: int | None
    tx_busy: int | None
    rx_busy: int | None
    ext_busy: int | None
    ctl_channel: int
    channel_band: str
    bandwidth_mhz: int | float
    record_interval_seconds: int


def parse_native_channel_busy_rows(payload: bytes, *, radio: int) -> tuple[NativeChannelBusyRow, ...]:
    if type(payload) is not bytes or not 1 <= len(payload) <= MAX_CHANNEL_BUSY_RAW or type(radio) is not int or radio not in (1, 2, 3):
        raise ValueError("Channel Busy requires bounded Raw and an approved radio")
    text = payload.decode("utf-8", errors="strict")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x85\u2028\u2029]|--\s*more\s*--", text, re.IGNORECASE):
        raise ValueError("Channel Busy response contains terminal control or incomplete paging")
    lines = [(number, line.strip()) for number, line in enumerate(text.splitlines(), 1) if line.strip()]
    if len(lines) < 7:
        raise ValueError("Channel Busy response is incomplete")
    opening = _OPEN.fullmatch(lines[0][1])
    if opening is None or opening.group("command").lower() != _COMMAND.format(radio=radio):
        raise ValueError("Channel Busy response command does not match the approved radio")
    closing = _CLOSE.fullmatch(lines[-1][1])
    if closing is None or closing.group(0).lower() != opening.group("prompt").lower():
        raise ValueError("Channel Busy response lacks the matching closing prompt")
    body = lines[1:-1]
    if not any(_TITLE.fullmatch(line) for _, line in body):
        raise ValueError("Channel Busy response lacks its recognized table title")
    channel = _one_value(_CHANNEL, body, "control channel")
    interval = _one_value(_INTERVAL, body, "record interval")
    band_match = _one_match(_BAND, body, "channel bandwidth")
    header_positions = [index for index, (_, line) in enumerate(body) if _HEADER.fullmatch(line)]
    if len(header_positions) != 1:
        raise ValueError("Channel Busy response must contain exactly one recognized table header")
    band = band_match.group("value") + (band_match.group("unit") or "").upper()
    factor = 1000 if (band_match.group("unit") or "").upper().startswith("G") else 1
    bandwidth = float(band_match.group("value")) * factor
    bandwidth_mhz = int(bandwidth) if bandwidth.is_integer() else bandwidth
    if not 1 <= channel <= 233 or not 1 <= interval <= 3600 or not 1 <= bandwidth_mhz <= 1000:
        raise ValueError("Channel Busy metadata is outside supported bounds")
    rows = []
    for _, line in body[header_positions[0] + 1:]:
        if _SEPARATOR.fullmatch(line):
            continue
        match = _ROW.fullmatch(line)
        if match is None:
            raise ValueError("Channel Busy response contains an unrecognized table row")
        values = tuple(_busy(match.group(key)) for key in ("ctl", "tx", "rx", "ext"))
        if any(value is not None and value > 100 for value in values):
            raise ValueError("Channel Busy percentage is outside 0-100")
        rows.append(NativeChannelBusyRow(radio, int(match.group("index")), match.group("time"), *values, channel, band, bandwidth_mhz, interval))
        if len(rows) > 256:
            raise ValueError("Channel Busy response exceeds the bounded row count")
    if not rows or len({row.row_index for row in rows}) != len(rows):
        raise ValueError("Channel Busy response has no rows or duplicate row indexes")
    return tuple(rows)


def _one_match(pattern: re.Pattern[str], lines: list[tuple[int, str]], label: str) -> re.Match[str]:
    matches = [match for _, line in lines if (match := pattern.search(line)) is not None]
    if len(matches) != 1:
        raise ValueError(f"Channel Busy response requires exactly one {label}")
    return matches[0]


def _one_value(pattern: re.Pattern[str], lines: list[tuple[int, str]], label: str) -> int:
    return int(_one_match(pattern, lines, label).group("value"))


def _busy(value: str | None) -> int | None:
    return None if value in (None, "-") else int(value)
