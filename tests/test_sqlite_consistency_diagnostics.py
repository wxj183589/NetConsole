from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from netconsole.services.database_upgrade import sqlite_consistency as tool


def _database(tmp_path: Path) -> Path:
    path = tmp_path / "source.sqlite"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE samples (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
        connection.execute("INSERT INTO samples(value) VALUES ('ok')")
        connection.commit()
    return path


def _pass_handles(monkeypatch):
    monkeypatch.setattr(
        tool,
        "probe_sqlite_handles",
        lambda paths: {"status": "PASS", "checked_paths": [str(path) for path in paths]},
    )


def test_diagnose_clean_database_proves_closed_stable_source(tmp_path, monkeypatch):
    _pass_handles(monkeypatch)

    result = tool.diagnose_sqlite(_database(tmp_path))

    assert result["migration_status"] == "PASS"
    assert result["consistency_status"] == "PASS"
    assert result["source_state"] == "NORMAL_CLOSED"
    assert result["migration_strategy"] == "LOGICAL_READ"
    assert result["foreign_key_violations"] == []
    assert result["files_before"] == result["files_after"]


def test_diagnose_distinguishes_wal_without_pending_frames(tmp_path, monkeypatch):
    _pass_handles(monkeypatch)
    path = _database(tmp_path)
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    path.with_name(path.name + "-wal").touch()
    path.with_name(path.name + "-shm").write_bytes(b"stale shared memory")

    result = tool.diagnose_sqlite(path)

    assert result["migration_status"] == "PASS"
    assert result["source_state"] == "WAL_NO_PENDING_FRAMES"
    assert result["sidecar_provenance"] == "UNKNOWN_PRESENT"
    assert result["wal"]["status"] == "EMPTY"


def test_diagnose_accepts_valid_wal_as_logical_read_source(tmp_path, monkeypatch):
    _pass_handles(monkeypatch)
    path = _database(tmp_path)
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    wal = path.with_name(path.name + "-wal")
    wal.write_bytes((0x377F0682).to_bytes(4, "big") + (3007000).to_bytes(4, "big") + (4096).to_bytes(4, "big") + b"\0" * 20)

    result = tool.diagnose_sqlite(path)

    assert result["migration_status"] == "PASS"
    assert result["source_state"] == "VALID_WAL"
    assert result["migration_strategy"] == "LOGICAL_READ_INCLUDES_WAL"
    assert result["wal"]["frame_count"] == 0


def test_diagnose_blocks_active_handles_before_read(tmp_path, monkeypatch):
    path = _database(tmp_path)
    monkeypatch.setattr(
        tool,
        "probe_sqlite_handles",
        lambda paths: {"status": "BLOCKED_ACTIVE_HANDLE", "processes": [{"pid": 7}]},
    )

    result = tool.diagnose_sqlite(path)

    assert result["migration_status"] == "BLOCKED"
    assert result["reason"] == "BLOCKED_ACTIVE_HANDLE"
    assert "integrity_check" not in result


def test_diagnose_blocks_rollback_journal_even_when_empty(tmp_path, monkeypatch):
    _pass_handles(monkeypatch)
    path = _database(tmp_path)
    path.with_name(path.name + "-journal").touch()

    result = tool.diagnose_sqlite(path)

    assert result["migration_status"] == "BLOCKED"
    assert result["consistency_status"] == "BLOCKED_ROLLBACK_JOURNAL"
    assert "not proven" in result["reason"]


def test_diagnose_blocks_source_changed_during_read(tmp_path, monkeypatch):
    path = _database(tmp_path)
    _pass_handles(monkeypatch)

    def mutate_then_read(database: Path, *, immutable: bool):
        database.write_bytes(database.read_bytes() + b"changed")
        return {
            "journal_mode": "delete",
            "user_version": 0,
            "quick_check": "ok",
            "integrity_check": "ok",
            "foreign_key_violations": [],
            "tables": [],
            "table_counts": {},
            "schema_sha256": "schema",
            "immutable_read": immutable,
        }

    monkeypatch.setattr(tool, "_read_only_state", mutate_then_read)

    result = tool.diagnose_sqlite(path)

    assert result["migration_status"] == "BLOCKED"
    assert result["consistency_status"] == "BLOCKED_SOURCE_CHANGED"
