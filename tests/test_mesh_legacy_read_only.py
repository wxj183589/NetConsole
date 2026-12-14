from __future__ import annotations

import sqlite3

import pytest

from netconsole.repositories.mesh_mr_repository import (
    MeshMrRepository,
    MeshSchemaRebuildRequired,
)


@pytest.mark.parametrize("schema_version", ["meshlog_compact_v1", "meshlog_compact_v2_single_log"])
def test_legacy_compact_schema_is_readable_without_upgrade(tmp_path, schema_version) -> None:
    path = tmp_path / "legacy.mesh.sqlite"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE source_files (id INTEGER PRIMARY KEY, imported_at TEXT, records_parsed INTEGER);
            CREATE TABLE mesh_links (
                id INTEGER PRIMARY KEY, sample_id INTEGER, sample_time TEXT,
                session_id TEXT
            );
            CREATE TABLE switch_events (id INTEGER PRIMARY KEY);
            INSERT INTO schema_meta(key, value) VALUES ('schema_version', 'placeholder');
            """
        )
        connection.execute(
            "UPDATE schema_meta SET value = ? WHERE key = 'schema_version'",
            (schema_version,),
        )
        connection.execute(
            "INSERT INTO meta(key, value) VALUES ('schema_version', ?)",
            (schema_version,),
        )

    reader = MeshMrRepository(path, read_only=True)

    assert reader.summary()["link_record_count"] == 0
    with pytest.raises(MeshSchemaRebuildRequired):
        MeshMrRepository(path)
