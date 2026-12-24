"""Read bounded V1 switch observations through an exact Static reconciliation.

This is an offline read-only query. Legacy snapshots and retained changes do
not authorize V2 Current, native Raw, collection success, or event publication.
"""
from __future__ import annotations

import argparse
from hashlib import file_digest
import json
import math
from pathlib import Path

from scripts.storage.convert_v1_device_static import (
    DEV_SITES, DeviceIdentityReconciliation, checked_path, output_base, reconcile_device_identities,
)
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.storage.quiescent_sqlite import read_quiescent_sqlite

_COMMON = ("id", "collected_at", "first_seen_at", "last_seen_at", "changed_at", "source_revision")
_LLDP = ("local_interface", "neighbor_sysname", "neighbor_mac", "neighbor_interface", "neighbor_ip")
_OPTICAL = ("interface_name", "rx_power", "tx_power", "status")
_STREAMS = {
    "lldp-current": ("device_lldp_neighbors", _LLDP, "legacy_snapshot"),
    "lldp-history": ("device_lldp_neighbors_history", _LLDP, "legacy_retained_change"),
    "optical-current": ("device_optical_modules", _OPTICAL, "legacy_snapshot"),
    "optical-history": ("device_optical_modules_history", _OPTICAL, "legacy_retained_change"),
}


def query_switch_observations(
    source: Path, identity: DeviceIdentityReconciliation, *, device_id: int, stream: str,
    after_id: int | None = None, limit: int = 40,
) -> dict:
    """Return only exact-site, exact-device evidence from one quiescent file.

    The source digest binds pagination to the reconciliation. Missing or
    conflicting scope is counted separately and cannot acquire authority
    through a matching name, IP, interface or MAC. Raw references stay private.
    """
    if type(identity) is not DeviceIdentityReconciliation:
        raise ValueError("an exact Static device reconciliation is required")
    device_id = require_id(device_id)
    if after_id is not None:
        require_id(after_id)
    if type(limit) is not int or not 1 <= limit <= 40 or type(stream) is not str or stream not in _STREAMS:
        raise ValueError("invalid bounded switch observation query")
    matches = [uuid for uuid, key in identity.device_ids.items() if key == device_id]
    if len(matches) != 1:
        raise ValueError("target device is absent or ambiguous in the reconciliation")
    source = checked_path(source)
    authority = checked_path(DEV_SITES)
    if source.is_relative_to(authority):
        if source.relative_to(authority).parts != (identity.source_site, "db", "devices.db"):
            raise ValueError("source path differs from the reconciled site")
    elif not source.is_relative_to(output_base()):
        raise ValueError("source must belong to the development Authority or an isolated run")
    if source.name != "devices.db" or source.parent.name != "db":
        raise ValueError("source must be a selected site db/devices.db")
    table, fields, basis = _STREAMS[stream]

    def read(db):
        with source.open("rb") as handle:
            digest = file_digest(handle, "sha256").hexdigest()
        if digest != identity.source_sha256:
            raise ValueError("source digest changed since Static reconciliation")
        if db.execute("SELECT device_uuid FROM devices WHERE id=? AND device_type='SW'",
                      (device_id,)).fetchall() != [(matches[0],)]:
            raise ValueError("reconciled target is not the exact source switch")
        columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        selected = (*_COMMON, *fields, *(("change_kind",) if basis == "legacy_retained_change" else ()))
        if not {*selected, "device_uuid", "site_id", "raw_log_path"} <= columns:
            raise ValueError("legacy observation table lacks the explicit scope contract")
        total, confirmed = db.execute(
            f"SELECT COUNT(*),COUNT(CASE WHEN site_id=? THEN 1 END) FROM {table} WHERE device_uuid=?",
            (identity.source_site, matches[0]),
        ).fetchone()
        rows = db.execute(
            f"SELECT {','.join(selected)},CASE WHEN raw_log_path IS NOT NULL AND raw_log_path!='' THEN 1 ELSE 0 END "
            f"FROM {table} WHERE device_uuid=? AND site_id=? AND id>? ORDER BY id LIMIT ?",
            (matches[0], identity.source_site, after_id or 0, limit + 1),
        ).fetchall()
        items = []
        for row in rows[:limit]:
            source_row = require_id(row[0])
            if any(type(value) not in (str, int, float, type(None)) or
                   (type(value) is float and not math.isfinite(value)) or
                   (type(value) is str and len(value.encode("utf-8")) > 16384) for value in row):
                raise ValueError("legacy observation exceeds the bounded field contract")
            item = dict(zip(selected, row[:-1], strict=True))
            item["id"] = encode_id(source_row)
            item["raw_reference_present"] = bool(row[-1])
            items.append(item)
        return {
            "source_site": identity.source_site, "target_site_id": encode_id(identity.target_site),
            "device_id": encode_id(device_id), "stream": stream, "evidence_basis": basis,
            "source_sha256": digest, "target_static_sha256": identity.target_static_sha256,
            "scope_confirmed_rows": confirmed, "scope_unconfirmed_rows": total - confirmed,
            "native_raw_verified": False, "event_importable": False, "items": items,
            "next_cursor": items[-1]["id"] if len(rows) > limit else None,
        }

    return read_quiescent_sqlite(source, read)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--source-site", required=True)
    parser.add_argument("--target-site", required=True, type=int)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--target-snapshot", required=True, type=Path)
    parser.add_argument("--device-id", required=True, type=int)
    parser.add_argument("--stream", required=True, choices=tuple(_STREAMS))
    parser.add_argument("--after-id", type=int)
    parser.add_argument("--limit", type=int, default=40)
    args = parser.parse_args()
    snapshot_path = checked_path(args.target_snapshot)
    if not snapshot_path.is_relative_to(output_base()):
        raise ValueError("target snapshot must belong to an isolated run")
    with snapshot_path.open("rb") as handle:
        snapshot = handle.read(16 * 1024 * 1024 + 1)
    identity = reconcile_device_identities(args.source, source_site=args.source_site, target_site=args.target_site,
        display_name=args.display_name, expected_source_sha256=args.source_sha256, target_snapshot=snapshot)
    result = query_switch_observations(args.source, identity, device_id=args.device_id, stream=args.stream,
                                       after_id=args.after_id, limit=args.limit)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
