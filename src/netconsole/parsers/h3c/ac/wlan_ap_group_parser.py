"""Parse the Comware AP-group report without inferring membership from rules."""

from dataclasses import dataclass, field
import re

from netconsole.utils.mac_utils import normalize_mac
from netconsole.utils.text_encoding import clean_interactive_device_text


_TOTAL = re.compile(r"Total number of AP groups\s*:\s*(\d+)", re.I)
_FIELD = re.compile(r"([\w ]+?)\s*:\s*(.*)")
_PROMPT = re.compile(r"(?:<[^>]+>|\[[^\]]+\])(?:\s*display\s+wlan\s+ap-group)?", re.I)
_MAC = re.compile(r"(?:[0-9a-f]{12}|[0-9a-f]{4}(?:[-.][0-9a-f]{4}){2}|[0-9a-f]{2}(?::[0-9a-f]{2}){5})", re.I)
_RULES = {"ap name", "serial id", "mac address", "ipv4 address", "ipv6 address"}
_REPORT_FIELDS = {"ap group name", "description", "ap model", "aps", "ap grouping rules", *_RULES}
_PAGER = re.compile(r"(?i)(?:-{2,}\s*more\s*-{2,})(?:\x08|\x00| )*")


@dataclass(frozen=True)
class ApGroupMember:
    name: str | None = None
    mac: str | None = None


@dataclass(frozen=True)
class WlanApGroup:
    name: str
    description: str | None
    models: tuple[str, ...]
    rules: dict[str, tuple[str, ...]] = field(default_factory=dict)
    members: tuple[ApGroupMember, ...] | None = None


def _configured(value: str) -> str | None:
    return value if value.casefold() not in {"", "not configured", "n/a"} else None


def _values(value: str) -> tuple[str, ...]:
    return tuple(item for raw in value.split(",") if (item := _configured(raw.strip())))


def _member(value: str) -> ApGroupMember:
    label = re.fullmatch(r"(.+?)\s*\((AP name|MAC address)\)", value, re.I)
    if label:
        identifier = label[1].strip()
        if label[2].casefold() == "ap name":
            return ApGroupMember(name=identifier)
        if not _MAC.fullmatch(identifier):
            raise ValueError("Invalid MAC address in AP group membership")
        return ApGroupMember(mac=normalize_mac(identifier))
    if _MAC.fullmatch(value):
        return ApGroupMember(mac=normalize_mac(value))
    return ApGroupMember(name=value)


def parse_wlan_ap_groups(output: str) -> tuple[WlanApGroup, ...]:
    """Return an empty tuple only for a confirmed zero-group report."""
    total: int | None = None
    blocks: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    last_key = ""
    in_rules = False
    cleaned = clean_interactive_device_text(_PAGER.sub("\n", output), remove_pager=False)
    for raw in cleaned.splitlines():
        line = raw.strip("\x00 \t")
        if not line or _PROMPT.fullmatch(line):
            continue
        if match := _TOTAL.fullmatch(line):
            if total is not None:
                raise ValueError("Multiple AP group reports")
            total = int(match[1])
            continue
        match = _FIELD.fullmatch(line)
        key = " ".join(match[1].casefold().split()) if match else ""
        if match and key in _REPORT_FIELDS:
            value = match[2].strip()
            if key == "ap group name":
                current = {key: value}
                blocks.append(current)
                in_rules = False
            elif current is not None:
                if key == "ap grouping rules":
                    in_rules = True
                elif key in {"description", "ap model", "aps"}:
                    in_rules = False
                    current[key] = value
                elif in_rules and key in _RULES:
                    current[key] = value
                else:
                    key = ""
            last_key = key
        elif current is not None and last_key in {"ap model", "aps", *_RULES}:
            previous = current[last_key]
            if previous.endswith(",") or line.startswith(","):
                current[last_key] = f"{previous} {line}"
    names = {block["ap group name"].casefold() for block in blocks}
    if total != len(blocks) or len(names) != len(blocks) or "" in names:
        raise ValueError("Missing, incomplete or duplicate AP group report")
    result = []
    for block in blocks:
        if "aps" not in block:
            raise ValueError("AP group membership field is missing")
        members = _configured(block["aps"])
        result.append(WlanApGroup(
            name=block["ap group name"],
            description=_configured(block.get("description", "")),
            models=_values(block.get("ap model", "")),
            rules={key: _values(block[key]) for key in sorted(_RULES & block.keys())},
            members=(
                tuple(_member(value) for value in _values(members)) if members
                else () if not block["aps"] else None
            ),
        ))
    return tuple(result)
