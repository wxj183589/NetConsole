from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from scripts.maintenance.legacy_schema_evidence import audit_database


def test_audit_archives_retired_tables_without_changing_source(tmp_path: Path) -> None:
    source = tmp_path / "devices.db"
    with closing(sqlite3.connect(source)) as connection:
        connection.executescript(
            """
            CREATE TABLE history_state (
                kind TEXT NOT NULL,
                entity_key TEXT NOT NULL,
                state_json TEXT NOT NULL,
                PRIMARY KEY(kind, entity_key)
            );
            CREATE TABLE cloud_sync_documents (
                document_id TEXT PRIMARY KEY,
                payload BLOB NOT NULL
            );
            CREATE TABLE devices (device_uuid TEXT PRIMARY KEY, name TEXT NOT NULL);
            INSERT INTO history_state VALUES ('device_fact', 'd-1', '{"ok":true}');
            INSERT INTO cloud_sync_documents VALUES ('doc-1', X'000102');
            INSERT INTO devices VALUES ('device-1', '设备');
            """
        )

    before = source.read_bytes()
    report = audit_database(
        source,
        archive_root=tmp_path / "evidence",
        site_id="site-a",
        relative_path="db/devices.db",
    )

    assert report["status"] == "PASS"
    assert {item["table"] for item in report["tables"]} == {
        "history_state",
        "cloud_sync_documents",
    }
    assert {item["row_count"] for item in report["tables"]} == {1}
    assert source.read_bytes() == before
    for item in report["tables"]:
        archive = Path(item["archive_path"])
        assert archive.is_file()
        assert len(archive.read_text(encoding="utf-8").splitlines()) == 1


def test_audit_blocks_unreadable_source_without_creating_evidence(tmp_path: Path) -> None:
    source = tmp_path / "not-a-database.db"
    source.write_bytes(b"not sqlite")

    report = audit_database(source, archive_root=tmp_path / "evidence")

    assert report["status"] == "BLOCKED"
    assert not (tmp_path / "evidence").exists()
