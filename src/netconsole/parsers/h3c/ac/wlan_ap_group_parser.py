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
    created_ap_names: tuple[str, ...] = ()
    not_created_ap_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class WlanApModelGroup:
    """Comware V5 ``display wlan ap-model`` group evidence."""

    name: str
    created_ap_names: tuple[str, ...] = ()
    not_created_ap_names: tuple[str, ...] = ()


def _configured(value: str) -> str | None:
    return value if value.casefold() not in {"", "none", "not configured", "n/a"} else None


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
    """Parse one or more Comware AP-group reports and de-duplicate retries.

    V9 devices can return the same report more than once when abbreviated and
    expanded commands are issued in one terminal transcript.  The report
    count is validated per occurrence, then equal group names are merged.
    Wrapped AP names are joined without inserting a space because Comware may
    break in the middle of ``AP name`` and ``(AP name)`` tokens.
    """
    cleaned = clean_interactive_device_text(_PAGER.sub("\n", output), remove_pager=False)
    lines = [line.strip("\x00 \t") for line in cleaned.splitlines()]
    total_positions = [index for index, line in enumerate(lines) if _TOTAL.fullmatch(line)]
    if not total_positions:
        raise ValueError("Missing, incomplete or duplicate AP group report")
    parsed_reports: list[tuple[int, tuple[WlanApGroup, ...]]] = []
    for position, start in enumerate(total_positions):
        end = total_positions[position + 1] if position + 1 < len(total_positions) else len(lines)
        total_match = _TOTAL.fullmatch(lines[start])
        assert total_match is not None
        parsed_reports.append((int(total_match[1]), _parse_group_report(lines[start + 1:end])))
    merged: dict[str, WlanApGroup] = {}
    for total, groups in parsed_reports:
        groups = tuple(
            group for group in groups
            if "ponap" not in group.name.casefold()
        )
        names = {group.name.casefold() for group in groups}
        if total != len(groups) or len(names) != len(groups) or "" in names:
            raise ValueError("Missing, incomplete or duplicate AP group report")
        for group in groups:
            key = group.name.casefold()
            merged[key] = _merge_group(merged.get(key), group)
    return tuple(merged.values())


def parse_wlan_ap_group_table(output: str) -> tuple[WlanApGroup, ...]:
    """Project ``display wlan ap all`` Group name rows into AP groups."""
    from netconsole.parsers.h3c.ac.wlan_ap_parser import parse_wlan_ap_list

    groups: dict[str, WlanApGroup] = {}
    for row in parse_wlan_ap_list(output):
        group_name = str(row.get("group_name") or "").strip()
        ap_name = str(row.get("ap_name") or "").strip()
        if not group_name or not ap_name:
            continue
        member = ApGroupMember(name=ap_name)
        current = groups.get(group_name.casefold())
        groups[group_name.casefold()] = _merge_group(
            current,
            WlanApGroup(
                name=group_name,
                description=None,
                models=tuple(filter(None, [str(row.get("model") or "").strip()])),
                members=(member,),
            ),
        )
    return tuple(groups.values())


def parse_wlan_ap_models(output: str) -> tuple[WlanApModelGroup, ...]:
    """Parse Comware V5 AP Group Information created/not-created lists."""
    field_re = re.compile(r"^\s*([A-Za-z][A-Za-z -]*?)\s*:\s*(.*?)\s*$")
    groups: list[dict[str, list[str] | str]] = []
    current: dict[str, list[str] | str] | None = None
    active_list: str | None = None
    cleaned = clean_interactive_device_text(_PAGER.sub("\n", output), remove_pager=False)
    for raw in cleaned.splitlines():
        line = raw.strip("\x00 \t")
        if not line or _is_prompt(line) or set(line) <= {"-", "=", "_"}:
            continue
        match = field_re.fullmatch(line)
        if match:
            key = re.sub(r"[^a-z]", "", match[1].casefold())
            value = match[2].strip()
            if key == "apgroupname":
                current = {"name": value, "created": [], "not_created": []}
                groups.append(current)
                active_list = None
            elif current is not None and key in {"createdaplist", "notcreatedaplist"}:
                active_list = "created" if key == "createdaplist" else "not_created"
                current[active_list] = [value]
            else:
                active_list = None
            continue
        if current is not None and active_list is not None:
            current[active_list].append(line)
    if not groups or any(not str(item.get("name") or "").strip() for item in groups):
        raise ValueError("Missing, incomplete or duplicate AP model report")
    result: dict[str, WlanApModelGroup] = {}
    for item in groups:
        parsed = WlanApModelGroup(
            name=str(item["name"]).strip(),
            created_ap_names=_list_values(item.get("created", [])),
            not_created_ap_names=_list_values(item.get("not_created", [])),
        )
        result[parsed.name.casefold()] = _merge_model_group(result.get(parsed.name.casefold()), parsed)
    return tuple(result.values())


def merge_wlan_ap_groups(*collections: tuple[WlanApGroup, ...]) -> tuple[WlanApGroup, ...]:
    merged: dict[str, WlanApGroup] = {}
    for collection in collections:
        for group in collection:
            merged[group.name.casefold()] = _merge_group(merged.get(group.name.casefold()), group)
    return tuple(merged.values())


def _parse_group_report(lines: list[str]) -> tuple[WlanApGroup, ...]:
    blocks: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    last_key = ""
    in_rules = False
    for line in lines:
        if not line or _is_prompt(line):
            if current is not None and _is_prompt(line):
                last_key = ""
            continue
        if line.casefold().startswith(("total number of aps", "ap information")):
            break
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
            current[last_key] = _append_wrapped(current[last_key], line, last_key)
    result: list[WlanApGroup] = []
    for block in blocks:
        if "aps" not in block:
            raise ValueError("AP group membership field is missing")
        members_text = _configured(block["aps"])
        result.append(WlanApGroup(
            name=block["ap group name"],
            description=_configured(block.get("description", "")),
            models=_values(block.get("ap model", "")),
            rules={key: _values(block[key]) for key in sorted(_RULES & block.keys())},
            members=(
                tuple(_member(value) for value in _values(members_text)) if members_text
                else () if not block["aps"] else None
            ),
        ))
    return tuple(result)


def _append_wrapped(previous: str, continuation: str, key: str) -> str:
    value = continuation.strip()
    if key in {"ap model", "aps", *_RULES}:
        return f"{previous}{value}"
    return f"{previous} {value}".strip()


def _list_values(values: list[str] | str) -> tuple[str, ...]:
    text = ",".join(values) if isinstance(values, list) else values
    return _values(text)


def _is_prompt(line: str) -> bool:
    return bool(_PROMPT.fullmatch(line) or line.startswith(("<", "[")) and (">" in line or "]" in line))


def _merge_model_group(left: WlanApModelGroup | None, right: WlanApModelGroup) -> WlanApModelGroup:
    if left is None:
        return right
    return WlanApModelGroup(
        name=left.name,
        created_ap_names=_unique((*left.created_ap_names, *right.created_ap_names)),
        not_created_ap_names=_unique((*left.not_created_ap_names, *right.not_created_ap_names)),
    )


def _merge_group(left: WlanApGroup | None, right: WlanApGroup) -> WlanApGroup:
    if left is None:
        return right
    members: tuple[ApGroupMember, ...] | None
    if left.members is None and right.members is None:
        members = None
    else:
        members = _unique_members((*(left.members or ()), *(right.members or ())))
    rules = {
        key: _unique((*left.rules.get(key, ()), *right.rules.get(key, ())))
        for key in {*left.rules, *right.rules}
    }
    return WlanApGroup(
        name=left.name,
        description=left.description or right.description,
        models=_unique((*left.models, *right.models)),
        rules=rules,
        members=members,
        created_ap_names=_unique((*left.created_ap_names, *right.created_ap_names)),
        not_created_ap_names=_unique((*left.not_created_ap_names, *right.not_created_ap_names)),
    )


def _unique(values: tuple[str, ...]) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        key = value.casefold()
        if value and key not in seen:
            seen.add(key)
            result.append(value)
    return tuple(result)


def _unique_members(values: tuple[ApGroupMember, ...]) -> tuple[ApGroupMember, ...]:
    result: list[ApGroupMember] = []
    seen: set[tuple[str, str]] = set()
    for value in values:
        identity = ("mac", value.mac.casefold()) if value.mac else ("name", (value.name or "").casefold())
        if identity[1] and identity not in seen:
            seen.add(identity)
            result.append(value)
    return tuple(result)
