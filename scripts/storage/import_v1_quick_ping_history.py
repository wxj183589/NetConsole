"""Import a selected V1 Quick Ping history into an isolated TEST History DB."""

from __future__ import annotations

import argparse
from contextlib import closing
from hashlib import file_digest, sha256
import json
from pathlib import Path
import sqlite3
from datetime import datetime, timezone

from netconsole.application.rail_transit.v2_imported_quick_ping_history import (
    ImportedQuickPingEvent, ImportedQuickPingFact, ImportedQuickPingRunTotal, create_import_tables,
    write_imported_quick_ping_history,
)
from netconsole.storage.quiescent_sqlite import read_quiescent_sqlite
from netconsole.core.runtime_environment import RuntimeMode, runtime_mode, test_data_root_base


_SOURCE_TABLES = (
    "ground_unattended_quick_ping_runs",
    "ground_unattended_quick_ping_stats",
    "ground_unattended_quick_ping_events",
)


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _read_source(index: Path, devices: Path, static: Path, expected_site_id: int):
    def read_index(db):
        index_hash = _sha256(index)
        available = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if not set(_SOURCE_TABLES) <= available:
            raise ValueError("V1 Quick Ping schema is incomplete")
        runs = db.execute(
            "SELECT site_id,run_id,targets_json,started_at,ended_at,state FROM "
            "ground_unattended_quick_ping_runs ORDER BY run_id LIMIT 10001"
        ).fetchall()
        stats = db.execute(
            "SELECT site_id,run_id,target_ip,raw_samples,sent,received,lost,rtt_sum_ms,min_rtt_ms,"
            "max_rtt_ms,last_sample_at FROM ground_unattended_quick_ping_stats ORDER BY run_id,target_ip LIMIT 50001"
        ).fetchall()
        events = db.execute(
            "SELECT site_id,run_id,id,event_type,state,ts FROM ground_unattended_quick_ping_events "
            "ORDER BY run_id,id LIMIT 50001"
        ).fetchall()
        if len(runs) > 10000 or len(stats) > 50000 or len(events) > 50000:
            raise ValueError("V1 Quick Ping source exceeds bounded import limits")
        return index_hash, runs, stats, events

    def read_devices(db):
        devices_hash = _sha256(devices)
        names = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if "devices" not in names:
            raise ValueError("V1 devices schema is missing")
        columns = {row[1] for row in db.execute('PRAGMA table_info("devices")')}
        if not {"id", "device_uuid"} <= columns:
            raise ValueError("V1 device identity schema is unsupported")
        rows = db.execute("SELECT id,device_uuid FROM devices ORDER BY id LIMIT 50001").fetchall()
        if len(rows) > 50000:
            raise ValueError("V1 device identity table exceeds bounded import limits")
        by_uuid = {}
        for device_id, device_uuid in rows:
            if not device_uuid:
                continue
            by_uuid.setdefault(device_uuid, []).append(device_id)
        return by_uuid, devices_hash

    def read_static(db):
        site_rows = db.execute("SELECT site_id FROM site_meta WHERE domain='static'").fetchall()
        if len(site_rows) != 1 or site_rows[0][0] != expected_site_id:
            raise ValueError("V2 Static authority site identity changed")
        rows = db.execute(
            "SELECT address_id,device_id,role,address FROM management_addresses ORDER BY address_id"
        ).fetchall()
        devices_found = {row[0] for row in db.execute("SELECT device_id FROM devices")}
        return rows, devices_found

    index_hash, runs, stats, events = read_quiescent_sqlite(index, read_index)
    v1_devices, devices_hash = read_quiescent_sqlite(devices, read_devices)
    address_rows, v2_devices = read_quiescent_sqlite(static, read_static)
    address_to_row = {}
    for row in address_rows:
        address_to_row.setdefault(row[3], []).append(row)
    run_map = {}
    for site_id, run_id, targets_json, started, ended, state in runs:
        if site_id != "hzdt-09":
            continue
        targets = json.loads(targets_json)
        if type(targets) is not list:
            raise ValueError("V1 run target snapshot is invalid")
        run_map[run_id] = (targets, started, ended, state)
    facts = []
    run_totals = []
    run_total_ids = set()
    address_snapshot = {}
    for site_id, run_id, address, raw, sent, received, lost, rtt_sum, minimum, maximum, last_sample in stats:
        if site_id != "hzdt-09" or run_id not in run_map:
            continue
        targets, started, ended, state = run_map[run_id]
        if not address or not address.strip():
            if run_id in run_total_ids:
                raise ValueError("V1 run has duplicate aggregate Quick Ping totals")
            run_total_ids.add(run_id)
            run_totals.append(ImportedQuickPingRunTotal(
                "hzdt-09", run_id, started, ended, state, raw, sent, received, lost, float(rtt_sum),
                minimum, maximum, last_sample,
            ))
            continue
        candidates = address_to_row.get(address, [])
        if len(candidates) != 1:
            raise ValueError("V1 target has unknown or ambiguous V2 address mapping")
        address_id, device_id, role, literal = candidates[0]
        if device_id not in v2_devices:
            raise ValueError("V2 address references an unknown device")
        matched = [target for target in targets if isinstance(target, dict) and target.get("target_ip") == address]
        if len(matched) != 1:
            raise ValueError("V1 run target mapping is unknown or ambiguous")
        source_devices = v1_devices.get(matched[0].get("mr_id"), [])
        if len(source_devices) != 1:
            raise ValueError("V1 target device identity cannot be bound to source devices.db")
        source_device_id = source_devices[0]
        address_snapshot[address_id] = (device_id, role, literal)
        facts.append(ImportedQuickPingFact(
            "hzdt-09", run_id, source_device_id, expected_site_id, device_id, address_id, role,
            literal, started, ended, state, raw, sent, received, lost, float(rtt_sum), minimum,
            (float(rtt_sum) / received if received else None), maximum, last_sample,
        ))
    imported_events = tuple(
        ImportedQuickPingEvent("hzdt-09", run_id, event_id, event_type, state, stamp)
        for site_id, run_id, event_id, event_type, state, stamp in events
        if site_id == "hzdt-09" and run_id in run_map
    )
    if not facts:
        raise ValueError("no mapped V1 Quick Ping summary facts were found")
    return index_hash, devices_hash, tuple(facts), tuple(run_totals), imported_events, address_snapshot


def import_v1_quick_ping_history(
    *, index: Path, devices: Path, static: Path, test_history: Path, test_site_id: int,
) -> dict:
    """Write only to one pre-created TEST History database."""
    workspace = Path(__file__).absolute().parents[2]
    allowed_root = (test_data_root_base(workspace) / "_runs").resolve()
    try:
        resolved_test_history = test_history.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ValueError("an existing explicit TEST History database is required") from None
    if runtime_mode() is not RuntimeMode.TEST or not resolved_test_history.is_relative_to(allowed_root):
        raise ValueError("import writes require RuntimeMode.TEST and a Workspace TEST run root")
    if not test_history.is_absolute() or not resolved_test_history.is_file():
        raise ValueError("an existing explicit TEST History database is required")
    test_history = resolved_test_history
    if test_history in {index.resolve(), devices.resolve(), static.resolve()}:
        raise ValueError("TEST History target aliases a read-only source")
    index_hash, devices_hash, facts, run_totals, events, snapshot = _read_source(index, devices, static, test_site_id)
    # Re-read the full mapping snapshot immediately before the isolated write.
    index_hash_again, devices_hash_again, facts_again, totals_again, events_again, snapshot_again = _read_source(index, devices, static, test_site_id)
    if (index_hash, devices_hash, facts, run_totals, events, snapshot) != (
        index_hash_again, devices_hash_again, facts_again, totals_again, events_again, snapshot_again,
    ):
        raise ValueError("V1 or V2 address mapping changed during import preparation")
    import_id = sha256(f"hzdt-09:{index_hash}".encode("ascii")).hexdigest()
    with closing(sqlite3.connect(test_history, timeout=10, isolation_level=None)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        try:
            if db.execute("SELECT site_id,domain,version FROM site_meta").fetchall() != [(test_site_id, "history", 3)]:
                raise ValueError("TEST History database identity mismatch")
            existing_tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            if "v1_imported_quick_ping_imports" not in existing_tables:
                create_import_tables(db)
            changed = write_imported_quick_ping_history(
                db, import_id=import_id, source_index_sha256=index_hash, source_devices_sha256=devices_hash,
                facts=facts, run_totals=run_totals, events=events,
                imported_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            )
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        verify = db.execute(
            "SELECT COUNT(*),MIN(origin),MAX(origin) FROM v1_imported_quick_ping_facts WHERE import_id=?",
            (import_id,),
        ).fetchone()
        if verify != (len(facts), "IMPORTED_V1", "IMPORTED_V1"):
            raise ValueError("TEST History import readback failed")
    with closing(sqlite3.connect(test_history.as_uri() + "?mode=ro", uri=True)) as verify_db:
        mapping_hash = verify_db.execute(
            "SELECT mapping_snapshot_sha256 FROM v1_imported_quick_ping_imports WHERE import_id=?", (import_id,),
        ).fetchone()[0]
    return {"status": "IMPORTED" if changed else "ALREADY_IMPORTED", "fact_count": len(facts),
            "run_total_count": len(run_totals), "event_count": len(events), "mapping_count": len(snapshot),
            "source_index_sha256": index_hash,
            "source_devices_sha256": devices_hash, "mapping_snapshot_sha256": mapping_hash}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--devices", type=Path, required=True)
    parser.add_argument("--static", type=Path, required=True)
    parser.add_argument("--test-history", type=Path, required=True)
    parser.add_argument("--test-site-id", type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(import_v1_quick_ping_history(index=args.index, devices=args.devices, static=args.static,
                                                  test_history=args.test_history, test_site_id=args.test_site_id),
                     ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
