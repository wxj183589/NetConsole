from __future__ import annotations

import hashlib
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from netconsole.storage.quiescent_sqlite import QuiescentSqliteError, read_quiescent_sqlite


@pytest.fixture
def database(tmp_path: Path) -> Path:
    path = tmp_path / "source # %.db"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE device_facts_history (id INTEGER PRIMARY KEY)")
    return path


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.skipif(os.name != "nt", reason="Windows-only share checks")
def test_windows_reads_checkpointed_database_with_retained_shm_and_empty_wal(database) -> None:
    with closing(sqlite3.connect(database)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        writer.execute("INSERT INTO device_facts_history VALUES (7)")
        writer.commit()
        assert writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone() == (0, 0, 0)
        shm_content = database.with_name(database.name + "-shm").read_bytes()
        assert shm_content

    database.with_name(database.name + "-wal").touch()
    database.with_name(database.name + "-shm").write_bytes(shm_content)
    before = {path.name: _hash(path) for path in database.parent.iterdir()}
    def read(connection: sqlite3.Connection) -> list[tuple]:
        return connection.execute("SELECT id FROM device_facts_history").fetchall()

    assert read_quiescent_sqlite(database, read) == [(7,)]
    assert {path.name: _hash(path) for path in database.parent.iterdir()} == before


@pytest.mark.skipif(os.name != "nt", reason="Windows-only share checks")
def test_windows_rejects_connected_writer_before_rollback_journal_exists(database) -> None:
    with closing(sqlite3.connect(database)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        assert not database.with_name(database.name + "-journal").exists()
        with pytest.raises(QuiescentSqliteError, match="active writer or sharing conflict"):
            read_quiescent_sqlite(database, lambda _connection: pytest.fail("opened active database"))


@pytest.mark.skipif(os.name != "nt", reason="Windows-only share checks")
def test_windows_blocks_new_writer_throughout_callback(database) -> None:
    before = {path.name: _hash(path) for path in database.parent.iterdir()}

    def read(connection: sqlite3.Connection) -> list[tuple]:
        with pytest.raises(sqlite3.OperationalError):
            with closing(sqlite3.connect(database, timeout=0.1)) as writer, writer:
                writer.execute("INSERT INTO device_facts_history VALUES (1)")
        return connection.execute("SELECT id FROM device_facts_history").fetchall()

    assert read_quiescent_sqlite(database, read) == []
    assert {path.name: _hash(path) for path in database.parent.iterdir()} == before
    with closing(sqlite3.connect(database)) as writer, writer:
        writer.execute("INSERT INTO device_facts_history VALUES (1)")
    assert read_quiescent_sqlite(database, read) == [(1,)]


def test_callback_cannot_write_database_or_attach_another_file(database, tmp_path) -> None:
    outside = tmp_path / "outside.db"

    def read(connection: sqlite3.Connection) -> int:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            connection.execute("INSERT INTO device_facts_history VALUES (1)")
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            connection.execute("ATTACH DATABASE ? AS outside", (str(outside),))
        return connection.execute("SELECT COUNT(*) FROM device_facts_history").fetchone()[0]

    assert read_quiescent_sqlite(database, read) == 0
    assert not outside.exists()
