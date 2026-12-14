"""Raw registry migration keeps gaps explicit and copies in isolation."""

from __future__ import annotations

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

from scripts.maintenance.raw_registry_migration import migrate_registered_raw


def _write_ground_db(site: Path, relative_path: str, digest: str) -> Path:
    database = site / "files" / "rail_transit" / "ground_unattended" / "index.sqlite"
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS ground_unattended_raw_files ("
            "file_id TEXT, relative_path TEXT, sha256 TEXT"
            ")"
        )
        connection.execute(
            "INSERT INTO ground_unattended_raw_files VALUES (?, ?, ?)",
            ("raw-1", relative_path, digest),
        )
        connection.commit()
    return database


def test_ground_registry_copies_available_raw_and_reports_missing(tmp_path: Path) -> None:
    source = tmp_path / "source"
    relative = "heartbeat/syslog/2026/01.log"
    raw = source / "files" / "rail_transit" / "ground_unattended" / relative
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_bytes(b"one\ntwo\n")
    digest = hashlib.sha256(raw.read_bytes()).hexdigest()
    database = _write_ground_db(source, relative, digest)
    target = tmp_path / "target"

    result = migrate_registered_raw(source, target, database_paths=[database.relative_to(source)])

    assert result["status"] == "PASS"
    assert result["copied_count"] == 1
    assert (target / "files" / "rail_transit" / "ground_unattended" / relative).read_bytes() == b"one\ntwo\n"

    missing = "heartbeat/syslog/missing.log"
    _write_ground_db(source, missing, "")
    second = migrate_registered_raw(source, tmp_path / "target-2", database_paths=[database.relative_to(source)])
    assert second["status"] == "PASS_PARTIAL"
    assert second["missing_count"] == 1


def test_ground_registry_refuses_source_hash_mismatch(tmp_path: Path) -> None:
    source = tmp_path / "source"
    relative = "ping/segment.ndjson"
    raw = source / "files" / "rail_transit" / "ground_unattended" / relative
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_bytes(b"actual")
    database = _write_ground_db(source, relative, "0" * 64)

    result = migrate_registered_raw(source, tmp_path / "target", database_paths=[database.relative_to(source)])

    assert result["status"] == "BLOCKED"
    assert result["blocked_count"] == 1
    assert not (tmp_path / "target" / "files").exists()
