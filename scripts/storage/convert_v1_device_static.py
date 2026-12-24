"""Read-only V1 inventory conversion to the existing schema-3 Static importer.

No credential columns are selected. Existing V2 sites are never matched or changed.
V1 groups have no semantic kind or parent, so they become flat other nodes.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from hashlib import file_digest
from ipaddress import ip_address
import json
from pathlib import Path
import sqlite3

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot

TYPE_MAP = {"AC": "ac", "SW": "switch", "FIT-AP": "fit_ap", "MR": "mr"}


def source_digest(source):
    # Refuse live rollback/WAL state instead of reading an incomplete database.
    if any(path.exists() and path.stat().st_size for path in
           (Path(str(source) + suffix) for suffix in ("-wal", "-journal"))):
        raise ValueError("source has live SQLite sidecars; close V1 before conversion")
    with source.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def convert(source: Path, *, source_site: str, target_site: int, display_name: str):
    """Return deterministic validated bytes and credential-free reconciliation."""
    source = source.resolve(strict=True)
    target_site = require_id(target_site)
    before = source_digest(source)
    # immutable opens no journal or shared-memory file on the real source.
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        groups = db.execute("SELECT id,site_id,name FROM device_groups ORDER BY id LIMIT 50001").fetchall()
        devices = db.execute(
            "SELECT id,device_uuid,name,device_type,group_id,primary_address,backup_address FROM devices ORDER BY id LIMIT 50001"
        ).fetchall()
    if before != source_digest(source):
        raise ValueError("source database changed during conversion")
    if len(groups) > 50000 or len(devices) > 50000:
        raise ValueError("source exceeds Static row budget")
    if any(site != source_site for _, site, _ in groups):
        raise ValueError("source group site differs from explicit selected site")
    if any(not isinstance(uuid, str) or not uuid for _, uuid, *_ in devices):
        raise ValueError("source device UUID is missing")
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
    return raw, report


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
        output = args.output.resolve()
        if output.is_relative_to(args.source.resolve().parent.parent):
            raise ValueError("conversion output must be outside the source site")
        with output.open("xb") as stream:
            stream.write(raw)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
