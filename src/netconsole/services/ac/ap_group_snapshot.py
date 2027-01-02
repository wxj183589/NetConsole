"""Per-site, per-controller projection of retained AP-group command evidence."""

from hashlib import sha256
import json
import sqlite3
from pathlib import Path
from typing import Iterable

from netconsole.core.atomic_file import atomic_write_bytes, locked_file
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.api.ac_management import AcApGroupDTO, AcApGroupMemberDTO, AcApGroupSnapshotDTO
from netconsole.parsers.h3c.ac.wlan_ap_group_parser import (
    ApGroupMember,
    WlanApGroup,
    merge_wlan_ap_groups,
    parse_wlan_ap_group_table,
    parse_wlan_ap_groups,
    parse_wlan_ap_models,
)
from netconsole.repositories.trackside_switch_publication import TracksideSwitchPublicationRepository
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


def _projection_revision(value: dict) -> tuple[int, str] | None:
    generation = value.get("resource_generation")
    run_uuid = value.get("resource_run_uuid")
    if type(generation) is not int or generation < 1 or not isinstance(run_uuid, str) or not run_uuid:
        return None
    return generation, run_uuid


def _valid_group_payload(value: dict) -> bool:
    return (
        value.get("status", "UNAVAILABLE") in ("SUCCESS", "PARTIAL", "EMPTY", "UNAVAILABLE", "FAILED")
        and all(
            isinstance(value[key], str)
            for key in (
                "message", "attempted_at", "collected_at", "output",
                "inventory_collected_at", "inventory_output", "model_collected_at", "model_output",
            )
            if key in value
        )
    )


def save_ap_group_attempt(
    paths: PathResolver, site: str, ac_id: str, started_at: str,
    status: str,
    message: str,
    successful_output: str | None,
    *,
    inventory_output: str | None = None,
    model_output: str | None = None,
    resource_revision: tuple[int, str] | None = None,
) -> None:
    path = _path(paths, site, ac_id)
    with locked_file(path):
        previous = _read(path)
        prior_revision = _projection_revision(previous)
        if prior_revision is not None and (
            resource_revision is None or resource_revision[0] < prior_revision[0]
        ):
            return
        if resource_revision != prior_revision or not _valid_group_payload(previous):
            # Never carry damaged evidence or a different generation's outputs into a refresh.
            previous = {}
            if resource_revision is not None:
                previous.update(resource_generation=resource_revision[0], resource_run_uuid=resource_revision[1])
        if started_at >= previous.get("attempted_at", ""):
            if resource_revision is not None and status == "EMPTY" and successful_output is not None:
                for key in ("inventory_output", "inventory_collected_at", "model_output", "model_collected_at"):
                    previous.pop(key, None)
            previous.update(status=status, message=message, attempted_at=started_at)
        if successful_output is not None and started_at >= previous.get("collected_at", ""):
            previous.update(output=successful_output, collected_at=started_at)
        if inventory_output is not None and started_at >= previous.get("inventory_collected_at", ""):
            previous.update(inventory_output=inventory_output, inventory_collected_at=started_at)
        if model_output is not None and started_at >= previous.get("model_collected_at", ""):
            previous.update(model_output=model_output, model_collected_at=started_at)
        atomic_write_bytes(path, json.dumps(previous, ensure_ascii=False).encode("utf-8"))


def read_ap_groups(
    paths: PathResolver, site: str, ac_id: str,
    records: Iterable[tuple[str, str, str]] = (),
) -> tuple[AcApGroupSnapshotDTO, tuple[WlanApGroup, ...]]:
    snapshot, groups, _ = read_ap_group_view(paths, site, ac_id, records)
    return snapshot, groups


def read_ap_group_view(
    paths: PathResolver, site: str, ac_id: str,
    records: Iterable[tuple[str, str, str]] = (),
) -> tuple[AcApGroupSnapshotDTO, tuple[WlanApGroup, ...], bool]:
    """Read the scoped projection and whether legacy verbose groups may supply gaps."""
    value = _read(_path(paths, site, ac_id))
    publication = TracksideSwitchPublicationRepository(Database(paths.site_db_path(site)), stream="ac_resources")
    try:
        current_revision = publication.latest_published_revision(site, ac_id)
    except sqlite3.Error:
        return AcApGroupSnapshotDTO(status="UNAVAILABLE", message="暂无法核对 AC 资源发布状态"), (), False
    if _projection_revision(value) != current_revision or not _valid_group_payload(value):
        return AcApGroupSnapshotDTO(status="UNAVAILABLE", message="当前 AC 资源的分组快照待恢复，请重新刷新"), (), False
    if value.get("status") == "EMPTY":
        return AcApGroupSnapshotDTO(
            status="EMPTY", message=value.get("message", ""),
            attempted_at=value.get("attempted_at", ""), collected_at=value.get("collected_at", ""),
        ), (), False
    collections: list[tuple[WlanApGroup, ...]] = []
    parse_error = False
    if value.get("output"):
        try:
            collections.append(parse_wlan_ap_groups(value["output"]))
        except (TypeError, ValueError):
            parse_error = True
    if value.get("inventory_output"):
        try:
            collections.append(parse_wlan_ap_group_table(value["inventory_output"]))
        except (TypeError, ValueError):
            parse_error = True
    if value.get("model_output"):
        try:
            collections.append(tuple(
                WlanApGroup(
                    name=item.name,
                    description=None,
                    models=(),
                    members=tuple(ApGroupMember(name=name) for name in item.created_ap_names) or None,
                    created_ap_names=item.created_ap_names,
                    not_created_ap_names=item.not_created_ap_names,
                )
                for item in parse_wlan_ap_models(value["model_output"])
            ))
        except (TypeError, ValueError):
            parse_error = True
    groups = merge_wlan_ap_groups(*collections)
    if not groups and parse_error and value.get("output"):
        return AcApGroupSnapshotDTO(status="FAILED", message="分组快照无法解析"), (), False
    by_mac, by_name, names = _membership_index(records)
    return AcApGroupSnapshotDTO(
        status=value.get("status", "UNAVAILABLE"),
        message=value.get("message", ""),
        attempted_at=value.get("attempted_at", ""),
        collected_at=value.get("collected_at", ""),
        groups=[AcApGroupDTO(
            name=item.name, description=item.description, models=list(item.models),
            member_count=None if item.members is None else len(item.members),
            created_ap_names=list(item.created_ap_names),
            not_created_ap_names=list(item.not_created_ap_names),
            members=[
                AcApGroupMemberDTO(
                    label=names.get(ap_id or "") or member.name or member.mac or "",
                    ap_id=ap_id,
                )
                for member in item.members or ()
                for ap_id in [_resolve_member(member, by_mac, by_name)]
            ],
        ) for item in groups],
    ), groups, current_revision is None


def group_member_ids(
    group: WlanApGroup, records: Iterable[tuple[str, str, str]],
) -> set[str]:
    """Resolve unique members within the caller's already scoped AC inventory."""
    by_mac, by_name, _ = _membership_index(records)
    return {
        ap_id for member in group.members or ()
        if (ap_id := _resolve_member(member, by_mac, by_name)) is not None
    }


def _membership_index(
    records: Iterable[tuple[str, str, str]],
) -> tuple[dict[str, set[str]], dict[str, set[str]], dict[str, str]]:
    by_mac: dict[str, set[str]] = {}
    by_name: dict[str, set[str]] = {}
    names: dict[str, str] = {}
    for ap_id, name, mac in records:
        if not ap_id:
            continue
        names[ap_id] = name
        if name.strip():
            by_name.setdefault(name.strip().casefold(), set()).add(ap_id)
        try:
            mac_key = normalize_mac(mac)
        except MacAddressError:
            continue
        by_mac.setdefault(mac_key, set()).add(ap_id)
    return by_mac, by_name, names


def _resolve_member(
    member: ApGroupMember, by_mac: dict[str, set[str]], by_name: dict[str, set[str]],
) -> str | None:
    matches = by_mac.get(member.mac, set()) if member.mac else set()
    if not matches and member.name:
        matches = by_name.get(member.name.strip().casefold(), set())
    return next(iter(matches)) if len(matches) == 1 else None
