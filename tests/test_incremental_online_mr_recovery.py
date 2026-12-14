from __future__ import annotations

import sqlite3

from scripts.maintenance.incremental_online_mr_recovery import recover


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
