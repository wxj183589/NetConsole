"""Per-site, per-controller projection of retained AP-group command evidence."""

from hashlib import sha256
import json
from pathlib import Path
from typing import Iterable

from netconsole.core.atomic_file import atomic_write_bytes, locked_file
from netconsole.core.paths import PathResolver
from netconsole.models.api.ac_management import AcApGroupDTO, AcApGroupSnapshotDTO
from netconsole.parsers.h3c.ac.wlan_ap_group_parser import WlanApGroup, parse_wlan_ap_groups
from netconsole.utils.mac_utils import MacAddressError, normalize_mac


def _path(paths: PathResolver, site: str, ac_id: str) -> Path:
    key = sha256(ac_id.encode()).hexdigest()
    return paths.trackside_ap_parsed_dir(site) / f"ap-groups-{key}.json"


def _read(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_ap_group_attempt(
    paths: PathResolver, site: str, ac_id: str, started_at: str,
    status: str, message: str, successful_output: str | None,
) -> None:
    path = _path(paths, site, ac_id)
    with locked_file(path):
        previous = _read(path)
        if started_at >= previous.get("attempted_at", ""):
            previous.update(status=status, message=message, attempted_at=started_at)
        if successful_output is not None and started_at >= previous.get("collected_at", ""):
            previous.update(output=successful_output, collected_at=started_at)
        atomic_write_bytes(path, json.dumps(previous, ensure_ascii=False).encode("utf-8"))


def read_ap_groups(
    paths: PathResolver, site: str, ac_id: str,
) -> tuple[AcApGroupSnapshotDTO, tuple[WlanApGroup, ...]]:
    value = _read(_path(paths, site, ac_id))
    groups = ()
    if value.get("output"):
        try:
            groups = parse_wlan_ap_groups(value["output"])
        except (TypeError, ValueError):
            return AcApGroupSnapshotDTO(status="FAILED", message="分组快照无法解析"), ()
    return AcApGroupSnapshotDTO(
        status=value.get("status", "UNAVAILABLE"),
        message=value.get("message", ""),
        attempted_at=value.get("attempted_at", ""),
        collected_at=value.get("collected_at", ""),
        groups=[AcApGroupDTO(
            name=item.name, description=item.description, models=list(item.models),
            member_count=None if item.members is None else len(item.members),
        ) for item in groups],
    ), groups


def group_member_ids(
    group: WlanApGroup, records: Iterable[tuple[str, str, str]],
) -> set[str]:
    """Resolve unique members within the caller's already scoped AC inventory."""
    by_mac: dict[str, set[str]] = {}
    by_name: dict[str, set[str]] = {}
    for ap_id, name, mac in records:
        if name.strip():
            by_name.setdefault(name.strip().casefold(), set()).add(ap_id)
        try:
            mac_key = normalize_mac(mac)
        except MacAddressError:
            continue
        by_mac.setdefault(mac_key, set()).add(ap_id)
    result: set[str] = set()
    for member in group.members or ():
        matches = by_mac.get(member.mac, set()) if member.mac else set()
        if not matches and member.name:
            matches = by_name.get(member.name.strip().casefold(), set())
        if len(matches) == 1:
            result.update(matches)
    return result
