"""Seed a pair of isolated roots with the same Site ID and distinct archive evidence."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from netconsole.core.paths import PathResolver
from netconsole.core.storage_manifest import prepare_storage_manifest
from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository
from netconsole.services.site_storage import SiteApplicationService

SITE_ID = "hzl10"
MR_ID = "d221-shared-mr"


def seed(root: Path, label: str, rssi: float) -> dict[str, str]:
    root = root.resolve()
    paths = PathResolver(data_root=root)
    prepare_storage_manifest(paths)
    sites = SiteApplicationService(paths)
    sites.create_site(SITE_ID, f"D2.21 {label}", remark=f"SYNTHETIC_D221_{label}")
    GroundUnattendedRepository(paths.ground_unattended_db_path(SITE_ID), site_id=SITE_ID).initialize()
    site = sites.switch_site(SITE_ID)

    archive_root = paths.ground_unattended_root(SITE_ID)
    archive_root.mkdir(parents=True, exist_ok=True)
    database_path = archive_root / "index.sqlite"
    raw_file_id = f"d221-{label}-mesh-raw"
    observed_at = (datetime.now(timezone.utc) - timedelta(minutes=2)).replace(microsecond=0)
    start = observed_at.isoformat(timespec="seconds")
    end = (observed_at + timedelta(seconds=30)).isoformat(timespec="seconds")

    with closing(sqlite3.connect(database_path)) as connection, connection:
        connection.execute(
            "INSERT INTO ground_unattended_train_endpoints (site_id, device_uuid, train_id, mr_role, device_name, management_ip, first_seen_at, last_seen_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (SITE_ID, MR_ID, "D221", "CT", f"Synthetic MR {label}", "192.0.2.221", start, end, start),
        )
        connection.execute(
            "INSERT INTO ground_unattended_ping_summaries (site_id, run_id, bucket_kind, bucket_start, bucket_end, target_ip, train_id, mr_id, raw_sample_count, success_count, loss_count, loss_rate_percent, min_rtt_ms, avg_rtt_ms, max_rtt_ms, created_at) VALUES (?, ?, '1m', ?, ?, '192.0.2.221', 'D221', ?, 1, 1, 0, 0, ?, ?, ?, ?)",
            (SITE_ID, f"d221-{label}", start, end, MR_ID, rssi, rssi, rssi, start),
        )
        connection.execute(
            "INSERT INTO ground_unattended_ac_snapshots (snapshot_id, site_id, run_id, received_at, mr_id, mr_online_status, raw_source_reference) VALUES (?, ?, ?, ?, ?, 'online', ?)",
            (f"snapshot-{label}", SITE_ID, f"d221-{label}", observed_at.strftime("%Y-%m-%d %H:%M:%S"), MR_ID, f"synthetic://{label}/heartbeat"),
        )
        connection.execute(
            "INSERT INTO ground_unattended_wmesh_events (site_id, run_id, device_uuid, event_type, receive_time, event_time, raw_file_id, raw_line_number, created_at) VALUES (?, ?, ?, 'MESH_LINKUP', ?, ?, ?, 7, ?)",
            (SITE_ID, f"d221-{label}", MR_ID, start, start, raw_file_id, start),
        )
        connection.execute(
            "INSERT INTO ground_unattended_events (site_id, run_id, ts, event_type, severity, mr_id, title, message, details_json) VALUES (?, ?, ?, 'mesh_link', 'warning', ?, ?, ?, ?)",
            (SITE_ID, f"d221-{label}", start, MR_ID, f"Synthetic event {label}", f"D221_MARKER_{label}", json.dumps({"fixture": label})),
        )

    raw_directory = archive_root / "raw"
    raw_directory.mkdir(exist_ok=True)
    raw_file = raw_directory / f"{raw_file_id}.log"
    raw_file.write_text(f"D221_RAW_MARKER_{label}\n", encoding="utf-8")
    return {
        "label": label,
        "data_root": str(root),
        "site_id": SITE_ID,
        "site_revision": str(site.get("revision") or site.get("runtime_revision") or ""),
        "database": str(database_path),
        "raw_file": str(raw_file),
        "raw_file_id": raw_file_id,
        "event_marker": f"D221_MARKER_{label}",
        "expected_rssi": str(rssi),
        "start_time": start,
        "end_time": end,
    }


def main() -> None:
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "test"
    os.environ["NETCONSOLE_STORAGE_MODE"] = "isolated_test"
    roots = [Path(value) for value in sys.argv[1:]]
    if len(roots) != 2 or roots[0].resolve() == roots[1].resolve():
        raise SystemExit("expected two distinct isolated DataRoot paths")
    evidence = [seed(root, label, rssi) for root, label, rssi in zip(roots, ("A", "B"), (-41.0, -73.0), strict=True)]
    print(json.dumps(evidence, ensure_ascii=False))


if __name__ == "__main__":
    main()
