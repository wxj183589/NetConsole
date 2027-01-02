"""Parse the H3C WX3800X R1210P01 AP switch-over report."""

import re
from calendar import monthrange


_HEADER = re.compile(
    r"AP\s+name\s+Switch-over\s+at\s+Switch-over\s+Reason\s+Switch-over\s+result\s+Tunnel\s+Down\s+Reason",
    re.IGNORECASE,
)
_ROW = re.compile(
    r"(?P<reported_ap_name>\S(?:.*?\S)?)\s+"
    r"(?P<device_time>(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])/"
    r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9])\s+"
    r"(?P<reason>\S+)\s+(?P<result>\S(?:.*?\S)?)(?:\t|[^\S\t]{2,})\s*(?P<tunnel_down_reason>\S.*)",
)
_PROMPT_OR_ECHO = re.compile(r"(?:<[^<>]+>|\[[^\[\]]+\])(?:\s*display wlan ap statistics switch-over-record)?")


def parse_wlan_ap_switch_over_record(output: str) -> tuple[list[dict[str, str]], bool]:
    """Return literal report fields and whether every report line was recognized."""
    records = []
    header = False
    complete = True
    for line in output.splitlines():
        line = line.strip()
        if len(line) > 1024:
            complete = False
            continue
        if not line or re.fullmatch(r"[-=\s]+", line) or _PROMPT_OR_ECHO.fullmatch(line):
            continue
        if line == "display wlan ap statistics switch-over-record":
            continue
        if _HEADER.fullmatch(line):
            header = True
            continue
        match = _ROW.fullmatch(line) if header else None
        if match is None:
            complete = False
            continue
        device_time = match["device_time"]
        month, day = int(device_time[:2]), int(device_time[3:5])
        # The report has no year. Use a leap year only to validate possible dates.
        if day > monthrange(2000, month)[1]:
            complete = False
            continue
        records.append(match.groupdict())
    return records, header and complete
