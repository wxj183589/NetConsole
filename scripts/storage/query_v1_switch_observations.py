"""Read bounded V1 switch observations through an exact Static reconciliation.

This is an offline read-only query. Legacy snapshots and retained changes do
not authorize V2 Current, native Raw, collection success, or event publication.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from hashlib import file_digest, sha256
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import stat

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


def _bounded_sqlite_text(column: str, limit: int) -> str:
    # SQLite substr coerces numbers to text and truncates at embedded NUL.
    # Return a small non-text marker for invalid fields in both reads.
    return (f"CASE WHEN {column} IS NULL THEN NULL "
            f"WHEN typeof({column})='text' AND instr({column},char(0))=0 "
            f"THEN substr({column},1,{limit}) ELSE 1 END")


def _raw_reference_status(reference: object, run: object, uuid: object, *, has_run_contract: bool = True) -> str:
    """Classify stored text only, without resolving, opening or locating Raw.

    EXACT_RELATIVE_CANDIDATE means only the strict device/run path shape
    matches. File existence, stable bytes and historical provenance remain
    unverified until their separate bounded checks.
    """
    if reference is None or reference == "":
        return "MISSING_REFERENCE"
    if type(reference) is not str:
        return "INVALID_REFERENCE"
    windows = PureWindowsPath(reference)
    if windows.drive or windows.root:
        return "NON_RELATIVE_REFERENCE"
    if not has_run_contract:
        return "MISSING_RUN_CONTRACT"
    if run is None or run == "":
        return "MISSING_RUN"
    if type(run) is not str or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", run) is None:
        return "INVALID_RUN"
    if type(uuid) is not str or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", uuid) is None:
        return "INVALID_DEVICE_IDENTITY"
    if reference != f"files/config_center/raw_logs/collect/{run}/{uuid}.log":
        return "REFERENCE_MISMATCH"
    return "EXACT_RELATIVE_CANDIDATE"


def query_switch_observations(
    source: Path, identity: DeviceIdentityReconciliation, *, device_id: int, stream: str,
    after_id: int | None = None, limit: int = 40,
) -> dict:
    """Return only exact-site, exact-device evidence from one quiescent file.

    The source digest binds pagination to the reconciliation. Missing or
    conflicting scope is counted separately and cannot acquire authority
    through a matching name, IP, interface or MAC. Raw references stay private.
    Their status classifies stored text only and never promises a readable file.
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
        has_run_contract = "collect_run_uuid" in columns
        raw_field = _bounded_sqlite_text("raw_log_path", 4097)
        run_field = _bounded_sqlite_text("collect_run_uuid", 129) if has_run_contract else "NULL"
        total, confirmed = db.execute(
            f"SELECT COUNT(*),COUNT(CASE WHEN site_id=? THEN 1 END) FROM {table} WHERE device_uuid=?",
            (identity.source_site, matches[0]),
        ).fetchone()
        rows = db.execute(
            f"SELECT {','.join(selected)},CASE WHEN raw_log_path IS NOT NULL AND raw_log_path!='' THEN 1 ELSE 0 END,"
            f"{raw_field},{run_field} "
            f"FROM {table} WHERE device_uuid=? AND site_id=? AND id>? ORDER BY id LIMIT ?",
            (matches[0], identity.source_site, after_id or 0, limit + 1),
        ).fetchall()
        items = []
        for row in rows[:limit]:
            source_row = require_id(row[0])
            if any(type(value) not in (str, int, float, type(None)) or
                   (type(value) is float and not math.isfinite(value)) or
                   (type(value) is str and len(value.encode("utf-8")) > 16384) for value in row[:-2]):
                raise ValueError("legacy observation exceeds the bounded field contract")
            item = dict(zip(selected, row[:-3], strict=True))
            item["id"] = encode_id(source_row)
            item["raw_reference_present"] = bool(row[-3])
            item["raw_reference_status"] = _raw_reference_status(
                row[-2], row[-1], matches[0], has_run_contract=has_run_contract,
            )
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


def read_switch_raw_page(
    source: Path, identity: DeviceIdentityReconciliation, *, device_id: int, stream: str,
    observation_id: int, offset: int = 0, limit: int = 16384, expected_raw_sha256: str | None = None,
) -> dict:
    """Read original bytes only for an exact site/device/run relative reference.

    The observed hash identifies the file read now. It does not prove that the
    legacy observation was parsed from these bytes or grant native authority.
    Callers must pass that hash on subsequent pages to reject observed drift.
    """
    observation_id = require_id(observation_id)
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 16384:
        raise ValueError("invalid bounded raw page")
    if expected_raw_sha256 is not None and (type(expected_raw_sha256) is not str or
            re.fullmatch(r"[0-9a-f]{64}", expected_raw_sha256) is None):
        raise ValueError("expected Raw SHA-256 must be lowercase hexadecimal")
    if offset and expected_raw_sha256 is None:
        raise ValueError("subsequent raw pages require the first observed SHA-256")
    page = query_switch_observations(source, identity, device_id=device_id, stream=stream,
                                     after_id=observation_id - 1 if observation_id > 1 else None, limit=1)
    if not page["items"] or page["items"][0]["id"] != encode_id(observation_id):
        raise ValueError("observation is absent from the exact switch and selected site")
    source = checked_path(source)
    uuid = next(key for key, value in identity.device_ids.items() if value == device_id)
    table = _STREAMS[stream][0]

    def read(db):
        with source.open("rb") as handle:
            if file_digest(handle, "sha256").hexdigest() != identity.source_sha256:
                raise ValueError("source digest changed before raw read")
        columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        if "collect_run_uuid" not in columns:
            raise ValueError("legacy observation lacks the explicit raw run contract")
        raw_field = _bounded_sqlite_text("raw_log_path", 4097)
        run_field = _bounded_sqlite_text("collect_run_uuid", 129)
        row = db.execute(f"SELECT {raw_field},{run_field} FROM {table} "
                         "WHERE id=? AND device_uuid=? AND site_id=?",
                         (observation_id, uuid, identity.source_site)).fetchone()
        if row is None:
            raise ValueError("observation disappeared before raw read")
        reference, run = row
        if _raw_reference_status(reference, run, uuid) != "EXACT_RELATIVE_CANDIDATE":
            raise ValueError("raw reference is not the exact selected-site device/run relative file")
        raw_path = checked_path(source.parent.parent / reference)
        if not raw_path.is_file():
            raise ValueError("referenced raw file is absent or is not a regular file")
        with ExitStack() as pins:
            if os.name == "nt":
                from netconsole.storage.v2_windows_capture_probe import _Win32
                api = _Win32()
                for parent in reversed(raw_path.parents):
                    api.open_checked(parent, pins, directory=True)
                api.open_checked(raw_path, pins, directory=False, snapshot_reader=True)
            before = raw_path.stat()
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > 1048576:
                raise ValueError("raw file is linked, non-regular, or exceeds one MiB")
            with raw_path.open("rb") as handle:
                opened = os.fstat(handle.fileno())
                payload = handle.read(1048577)
            after = raw_path.stat()
            def stamp(item):
                return (item.st_dev, item.st_ino, item.st_nlink, item.st_size,
                        item.st_mtime_ns)
            # Windows stat/fstat may use different ctime semantics. Compare
            # that field only between path snapshots, retaining handle identity.
            if (len(payload) > 1048576 or len(payload) != before.st_size or
                    len({stamp(before), stamp(opened), stamp(after)}) != 1 or
                    before.st_ctime_ns != after.st_ctime_ns):
                raise ValueError("raw file changed during bounded read")
        digest = sha256(payload).hexdigest()
        if expected_raw_sha256 is not None and digest != expected_raw_sha256:
            raise ValueError("raw digest differs from the supplied observed SHA-256")
        if offset > len(payload):
            raise ValueError("raw page offset exceeds the file")
        end = min(len(payload), offset + limit)
        return {
            "source_site": identity.source_site, "target_site_id": encode_id(identity.target_site),
            "device_id": encode_id(device_id), "stream": stream, "observation_id": encode_id(observation_id),
            "source_sha256": identity.source_sha256, "target_static_sha256": identity.target_static_sha256,
            "raw_sha256": digest,
            "raw_size": len(payload), "offset": offset, "raw_bytes": payload[offset:end],
            "next_offset": end if end < len(payload) else None,
            "evidence_basis": "legacy_local_raw_read", "historical_raw_provenance_verified": False,
            "native_raw_verified": False, "event_importable": False,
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
    parser.add_argument("--include-fit-aps", action="store_true",
                        help="Reconcile a Static snapshot converted with --include-fit-aps.")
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
        display_name=args.display_name, expected_source_sha256=args.source_sha256, target_snapshot=snapshot,
        include_fit_aps=args.include_fit_aps)
    result = query_switch_observations(args.source, identity, device_id=args.device_id, stream=args.stream,
                                       after_id=args.after_id, limit=args.limit)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
