from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from scripts.maintenance.incremental_online_mr_recovery import (
    OnlineMrRecoveryError,
    _guard,
    _reuse_consistency_report,
    recover,
)
from netconsole.services.database_upgrade.sqlite_consistency import sha256_file


SCHEMA = """
CREATE TABLE vehicle_mr_online_sessions (id INTEGER PRIMARY KEY, session_id TEXT UNIQUE, ac_device_id TEXT, ac_name TEXT, started_at TEXT, stopped_at TEXT, sample_interval_seconds INTEGER, status TEXT, last_ac_time TEXT, last_error TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE vehicle_mr_online_snapshots (id INTEGER PRIMARY KEY, session_id TEXT, sample_index INTEGER, ac_time TEXT, local_time TEXT, command_duration_ms INTEGER, link_count INTEGER, parse_status TEXT, error_message TEXT);
CREATE TABLE vehicle_mr_online_links (id INTEGER PRIMARY KEY, session_id TEXT, snapshot_id INTEGER, ac_time TEXT, peer_name TEXT, peer_mac TEXT, local_ap_name TEXT, local_mac TEXT, status TEXT, rssi REAL, train_id TEXT);
CREATE TABLE vehicle_mr_train_current_state (id INTEGER PRIMARY KEY, session_id TEXT, train_id TEXT UNIQUE, train_display_name TEXT, status TEXT);
CREATE TABLE vehicle_mr_train_pass_events (id INTEGER PRIMARY KEY, session_id TEXT, train_id TEXT, event_time TEXT, event_type TEXT, station TEXT, ap_name TEXT);
"""


def _db(path, *, source: bool) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(SCHEMA)
        connection.execute(
            "INSERT INTO vehicle_mr_online_sessions VALUES (1, ?, 'ac', 'AC', '', '', 5, 'DONE', '', '', '', '')",
            ("hist-session" if source else "current-session",),
        )
        session = "hist-session" if source else "current-session"
        connection.execute(
            "INSERT INTO vehicle_mr_online_snapshots VALUES (1, ?, 0, 't', 't', 1, 1, 'OK', '')",
            (session,),
        )
        connection.execute(
            "INSERT INTO vehicle_mr_online_links VALUES (1, ?, 1, 't', 'peer', 'mac', 'ap', 'mac2', 'UP', -40, 'train')",
            (session,),
        )
        connection.execute(
            "INSERT INTO vehicle_mr_train_current_state VALUES (1, ?, 'train', 'train', 'ONLINE')",
            (session,),
        )
        connection.execute(
            "INSERT INTO vehicle_mr_train_pass_events VALUES (1, ?, 'train', 't', 'UP', 'station', 'ap')",
            (session,),
        )


def test_online_mr_recovery_remaps_snapshot_and_is_idempotent(tmp_path, monkeypatch) -> None:
    target = tmp_path / "target.db"
    source = tmp_path / "source.db"
    _db(target, source=False)
    _db(source, source=True)
    monkeypatch.setattr(
        "scripts.maintenance.incremental_online_mr_recovery.diagnose_sqlite",
        lambda path: {"migration_status": "PASS", "journal_mode": "delete", "consistency_fingerprint": "test"},
    )

    first = recover(target, source, site_id="hzl10")
    second = recover(target, source, site_id="hzl10")

    with sqlite3.connect(target) as connection:
        assert connection.execute("SELECT COUNT(*) FROM vehicle_mr_online_sessions").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM vehicle_mr_online_snapshots").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM vehicle_mr_online_links").fetchone()[0] == 2
    assert first["rows_inserted"]["sessions"] == 1
    assert first["rows_inserted"]["snapshots"] == 1
    assert first["rows_inserted"]["links"] == 1
    assert second["rows_inserted"] == {}


def test_reuses_consistency_report_only_for_unchanged_source(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source.db"
    report = tmp_path / "consistency.json"
    _db(source, source=True)
    stat = source.stat()
    files = {
        "database": {
            "path": str(source),
            "exists": True,
            "size_bytes": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
            "ctime_ns": stat.st_ctime_ns,
            "sha256": sha256_file(source),
        },
        "wal": {"exists": False},
        "shm": {"exists": False},
        "journal": {"exists": False},
    }
    report.write_text(
        json.dumps(
            {
                "databases": [
                    {
                        "path": str(source),
                        "migration_status": "PASS",
                        "consistency_status": "PASS",
                        "files_after": files,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "scripts.maintenance.incremental_online_mr_recovery.probe_sqlite_handles",
        lambda paths: {"status": "PASS"},
    )
    result = _reuse_consistency_report(report, source)
    assert result["migration_status"] == "PASS"


def _guard_fixture(tmp_path: Path, monkeypatch) -> tuple[Path, Path, Path, Path]:
    test_root = tmp_path / "test-root"
    monkeypatch.setattr(
        "scripts.maintenance.incremental_online_mr_recovery.TEST_ROOT",
        test_root.resolve(),
    )
    historical_root = tmp_path / "netconsoledata-124"
    historical_db = historical_root / "sites" / "hzl10" / "files" / "rail_transit" / "online_mr" / "parsed" / "vehicle_mr_online.sqlite"
    historical_db.parent.mkdir(parents=True)
    _db(historical_db, source=True)
    target_db = test_root / "candidate" / "sites" / "hzl10" / "online_mr.sqlite"
    target_db.parent.mkdir(parents=True)
    _db(target_db, source=False)
    output = test_root / "reports" / "recovery.json"
    return target_db, historical_db, historical_root, output


def test_guard_rejects_target_hardlink_and_same_source(tmp_path, monkeypatch) -> None:
    target_db, historical_db, historical_root, output = _guard_fixture(tmp_path, monkeypatch)
    hardlink_target = target_db.with_name("hardlink-target.sqlite")
    hardlink_target.hardlink_to(target_db)
    with pytest.raises(OnlineMrRecoveryError, match="TARGET_HARDLINK_REFUSE_WRITE"):
        _guard(hardlink_target, historical_db, historical_root, output, site_id="hzl10")


def test_guard_refuses_existing_report_and_path_escape(tmp_path, monkeypatch) -> None:
    target_db, historical_db, historical_root, output = _guard_fixture(tmp_path, monkeypatch)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("existing", encoding="utf-8")
    with pytest.raises(OnlineMrRecoveryError, match="REPORT_EXISTS_REFUSE_OVERWRITE"):
        _guard(target_db, historical_db, historical_root, output, site_id="hzl10")

    outside = tmp_path / "outside.json"
    with pytest.raises(OnlineMrRecoveryError, match="TARGET_OR_REPORT_OUTSIDE_WORKSPACE"):
        _guard(target_db, historical_db, historical_root, outside, site_id="hzl10")


def test_guard_rejects_reparse_ancestor_when_supported(tmp_path, monkeypatch) -> None:
    target_db, historical_db, historical_root, output = _guard_fixture(tmp_path, monkeypatch)
    link_root = tmp_path / "linked"
    try:
        link_root.symlink_to(target_db.parent, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink unavailable: {exc}")
    linked_target = link_root / target_db.name
    with pytest.raises(OnlineMrRecoveryError, match="UNSAFE_PATH"):
        _guard(linked_target, historical_db, historical_root, output, site_id="hzl10")
