"""Read-only V1 inventory conversion to the existing schema-3 Static importer.

No credential columns are selected. Existing V2 sites are never matched or changed.
V1 groups have no semantic kind or parent, so they become flat other nodes.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, field
from hashlib import file_digest, sha256
from ipaddress import ip_address
import json
import os
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.core.runtime_environment import test_data_root_base
from netconsole.storage.quiescent_sqlite import read_quiescent_sqlite

TYPE_MAP = {"AC": "ac", "SW": "switch", "FIT-AP": "fit_ap", "MR": "mr"}
DEV_SITES = Path("D:/NetConsoleData-dev/sites")


def checked_path(path: Path) -> Path:
    """Reject every existing symlink/junction before any resolution."""
    path = Path(os.path.abspath(path))
    for component in (path, *path.parents):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if component.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("linked or reparse paths are not allowed")
    return path


def output_base():
    return checked_path(test_data_root_base(Path(__file__).absolute().parents[2]) / "_runs")


def write_output(path: Path, raw: bytes):
    path = checked_path(path)
    base = output_base()
    if not path.is_relative_to(base) or len(path.relative_to(base).parts) < 3:
        raise ValueError("output must belong to an existing Workspace task/run directory")
    if not path.parent.is_dir():
        raise ValueError("output task/run directory must already exist")
    with path.open("xb") as stream:
        stream.write(raw)


def read_inventory(db, source):
    """Materialize allowed columns while the shared reader holds its pins."""
    with source.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    groups = db.execute("SELECT id,site_id,name FROM device_groups ORDER BY id LIMIT 50001").fetchall()
    devices = db.execute(
        "SELECT id,device_uuid,name,device_type,group_id,primary_address,backup_address FROM devices ORDER BY id LIMIT 50001"
    ).fetchall()
    return groups, devices, digest


def metadata_site_id(metadata):
    """Read bounded metadata and reject observed changes."""
    if not metadata.exists():
        return None
    before = metadata.stat()
    with metadata.open("rb") as stream:
        raw = stream.read(65537)
        opened = os.fstat(stream.fileno())
    after = metadata.stat()
    stamps = {(item.st_dev, item.st_ino, item.st_nlink, item.st_size,
               item.st_mtime_ns) for item in (before, opened, after)}
    if (len(raw) > 65536 or len(stamps) != 1 or before.st_nlink != 1
            or before.st_ctime_ns != after.st_ctime_ns):
        raise ValueError("source metadata is oversized, linked, or changed during read")
    value = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("source metadata must be an object")
    return value.get("site_id")


def _convert_inventory(source: Path, *, source_site: str, target_site: int, display_name: str):
    """Return deterministic validated bytes and credential-free reconciliation."""
    source = checked_path(source)
    if not isinstance(source_site, str) or not source_site or source_site != source_site.strip():
        raise ValueError("invalid selected site identity")
    dev_sites = checked_path(DEV_SITES)
    if source.is_relative_to(dev_sites):
        if source.relative_to(dev_sites).parts != (source_site, "db", "devices.db"):
            raise ValueError("source must be the selected site db/devices.db")
    elif not source.is_relative_to(output_base()):
        raise ValueError("source must belong to the development Authority or an isolated test run")
    if source.name != "devices.db" or source.parent.name != "db":
        raise ValueError("source must be the selected site db/devices.db")
    target_site = require_id(target_site)
    groups, devices, before = read_quiescent_sqlite(source, lambda db: read_inventory(db, source))
    if len(groups) > 50000 or len(devices) > 50000:
        raise ValueError("source exceeds Static row budget")
    if any(site != source_site for _, site, _ in groups):
        raise ValueError("source group site differs from explicit selected site")
    metadata = checked_path(source.parent.parent / "site_meta.json")
    meta_site = metadata_site_id(metadata)
    if meta_site is not None and meta_site != source_site:
        raise ValueError("source metadata site differs from explicit selected site")
    if not groups and meta_site != source_site:
        raise ValueError("empty groups require explicit site_id in site_meta.json")
    if any(not isinstance(uuid, str) or not uuid or uuid != uuid.strip() for _, uuid, *_ in devices):
        raise ValueError("source device UUID is missing or has surrounding whitespace")
    if len({row[1] for row in devices}) != len(devices):
        raise ValueError("duplicate source device UUID")
    group_ids = {require_id(row[0]) for row in groups}
    root = require_id(max(group_ids, default=0) + 1)
    records = {"organizations": [dict(org_id=encode_id(root), parent_org_id=None, kind="line", name=display_name)],
               "devices": [], "management_addresses": [], "ports": [], "fit_ap_ac": [],
               "rail_segments": [], "fit_ap_segments": [], "vehicles": [],
               "site_profile": [dict(site_id=encode_id(target_site), display_name=display_name, line_org_id=encode_id(root))]}
    for key, _, name in groups:
        records["organizations"].append(dict(org_id=encode_id(key), parent_org_id=encode_id(root), kind="other", name=name))
    records["organizations"].sort(key=lambda row: int(row["org_id"]))
    address_id = 0
    for key, _, name, kind, group, primary, backup in devices:
        if group is not None and group not in group_ids:
            raise ValueError("device references a missing selected-site group")
        records["devices"].append(dict(device_id=encode_id(require_id(key)), name=name, kind=TYPE_MAP.get(kind, "other"),
                                       org_id=None if group is None else encode_id(group), retired=False))
        for role, value in (("PRIMARY", primary), ("BACKUP", backup)):
            if value is None or value == "":
                continue
            if type(value) is not str or "%" in value:
                raise ValueError("invalid source management address")
            address_id += 1
            records["management_addresses"].append(dict(address_id=encode_id(address_id), device_id=encode_id(key),
                                                       role=role, address=str(ip_address(value))))
    raw = json.dumps(dict(kind="netconsole-v2-static-snapshot", schema=3, site_id=encode_id(target_site), records=records),
                     ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    checked = preflight_static_snapshot(raw, expected_site_id=target_site)
    report = dict(source_devices=len(devices), source_groups=len(groups), target_devices=len(checked.records["devices"]),
                  target_groups=len(checked.records["organizations"])-1, addresses=address_id,
                  types_without_exact_target=dict(sorted(Counter(row[3] for row in devices if row[3] not in TYPE_MAP).items())),
                  source_sha256=before, credentials_exported=False, inferred_associations=0, source_modified=False)
    return raw, report, devices


def convert(source: Path, *, source_site: str, target_site: int, display_name: str):
    """Return deterministic Static bytes without exposing legacy UUIDs."""
    raw, report, _ = _convert_inventory(
        source, source_site=source_site, target_site=target_site, display_name=display_name,
    )
    return raw, report


@dataclass(frozen=True, slots=True)
class DeviceIdentityReconciliation:
    """In-memory device identity proof only, without History or role authority."""

    source_site: str
    target_site: int
    source_sha256: str
    target_static_sha256: str
    device_ids: Mapping[str, int] = field(repr=False)

    def device_id_for_uuid(self, *, source_site: str, device_uuid: str) -> int:
        if source_site != self.source_site:
            raise ValueError("observation source site differs from reconciled source")
        try:
            return self.device_ids[device_uuid]
        except KeyError:
            raise ValueError("device UUID is absent from the reconciled source") from None


def reconcile_device_identities(
    source: Path, *, source_site: str, target_site: int, display_name: str,
    expected_source_sha256: str, target_snapshot: bytes,
) -> DeviceIdentityReconciliation:
    """Re-read an explicitly authorized source and prove exact Static equality.

    Callers supply the digest from their approved conversion and a fresh target
    Static export including site profile. No target database is opened here.
    Returned UUIDs stay in memory and grant no source/generation registration,
    sampled-address role, or formal History import permission.
    """
    if (not isinstance(expected_source_sha256, str) or len(expected_source_sha256) != 64
            or any(char not in "0123456789abcdef" for char in expected_source_sha256)):
        raise ValueError("expected source SHA-256 must be an explicit lowercase digest")
    raw, report, devices = _convert_inventory(
        source, source_site=source_site, target_site=target_site, display_name=display_name,
    )
    if report["source_sha256"] != expected_source_sha256:
        raise ValueError("source digest differs from the approved conversion")
    expected = preflight_static_snapshot(raw, expected_site_id=target_site)
    target = preflight_static_snapshot(target_snapshot, expected_site_id=target_site)
    if target.records != expected.records:
        raise ValueError("target Static records differ from the converted source")
    return DeviceIdentityReconciliation(
        source_site=source_site, target_site=target_site, source_sha256=expected_source_sha256,
        target_static_sha256=sha256(target_snapshot).hexdigest(),
        device_ids=MappingProxyType({row[1]: require_id(row[0]) for row in devices}),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--source-site", required=True)
    parser.add_argument("--target-site", type=int, required=True)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--output", type=Path, help="Absent means read-only preflight. Existing files are never overwritten.")
    args = parser.parse_args()
    raw, report = convert(args.source, source_site=args.source_site, target_site=args.target_site, display_name=args.display_name)
    if args.output:
        write_output(args.output, raw)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
