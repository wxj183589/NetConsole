from __future__ import annotations

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from netconsole.repositories.task_repository import TaskRepository
from scripts.maintenance.rehearse_legacy_site_tasks import (
    MigrationBlocked,
    rehearse_site,
)


LEGACY_TASK_SCHEMA = """
CREATE TABLE task_schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT INTO task_schema_meta VALUES ('schema_version', '1');
CREATE TABLE task_snapshots (
    task_id TEXT PRIMARY KEY,
    task_type TEXT NOT NULL,
    task_name TEXT NOT NULL,
    created_time TEXT NOT NULL,
    updated_time TEXT NOT NULL,
    status TEXT NOT NULL,
    site_name TEXT NOT NULL,
    parent_task_id TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE task_events (
    sequence INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL UNIQUE,
    task_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    event_time TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}'
);
INSERT INTO task_snapshots VALUES
    ('parent', 'ground', '线路巡检', '2026-01-02', '2026-01-04', 'COMPLETED', 'rail-test', '', '{}'),
    ('child', 'mr', 'CT 连通性', '2026-01-03', '2026-01-04', 'COMPLETED', 'rail-test', 'parent', '{}');
INSERT INTO task_events VALUES
    (8, 'evt-8', 'parent', 'finished', '2026-01-03', '{}'),
    (15, 'evt-15', 'child', 'finished', '2026-01-04', '{"role":"CT"}');
"""


def _legacy_source(tmp_path: Path) -> Path:
    source = tmp_path / "source" / "sites" / "rail-test" / "db" / "tasks.db"
    source.parent.mkdir(parents=True)
    with closing(sqlite3.connect(source)) as conn:
        conn.executescript(LEGACY_TASK_SCHEMA)
    return source


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_isolated_legacy_rebuild_resumes_preserves_keys_and_is_idempotent(
    tmp_path: Path,
) -> None:
    source = _legacy_source(tmp_path)
    original_digest = _sha256(source)
    partial = rehearse_site(
        tmp_path, "rail-test", original_digest, batch_size=1, batch_limit=1
    )
    assert partial["status"] == "IN_PROGRESS"
    with closing(sqlite3.connect(partial["candidate"])) as candidate:
        assert candidate.execute("SELECT task_id FROM task_snapshots").fetchall() == [
            ("child",)
        ]
        assert candidate.execute("SELECT count(*) FROM task_events").fetchone() == (0,)

    report = rehearse_site(tmp_path, "rail-test", original_digest, batch_size=1)
    assert report["status"] == "PASS"
    assert report["target_schema_version"] == "5"
    assert report["tables"] == {
        "task_snapshots": {
            "count": 2,
            "key_count": 2,
            "start": "2026-01-02",
            "end": "2026-01-03",
        },
        "task_events": {
            "count": 2,
            "key_count": 2,
            "start": "2026-01-03",
            "end": "2026-01-04",
        },
    }
    with closing(sqlite3.connect(report["candidate"])) as candidate:
        assert candidate.execute("""
            SELECT event.sequence, event.payload_json, task.parent_task_id
            FROM task_events AS event JOIN task_snapshots AS task USING (task_id)
            WHERE event.event_id = 'evt-15'
        """).fetchone() == (15, '{"role":"CT"}', "parent")
        assert "result_id" in {
            row[1] for row in candidate.execute("PRAGMA table_info(task_snapshots)")
        }
    assert report["source_schema_version"] == "1"
    assert rehearse_site(tmp_path, "rail-test", original_digest) == report
    repository = TaskRepository(report["candidate"])
    snapshot = repository.get("child")
    assert snapshot is not None
    assert snapshot.parent_task_id == "parent"
    assert snapshot.site_name == "rail-test"
    assert repository.list_events("child")[0]["sequence"] == 15
    assert _sha256(source) == original_digest
    assert [item.name for item in source.parent.iterdir()] == ["tasks.db"]


def test_isolated_legacy_rebuild_refuses_existing_sidecars_even_empty(
    tmp_path: Path,
) -> None:
    source = _legacy_source(tmp_path)
    wal = source.with_name("tasks.db-wal")
    wal.touch()
    with pytest.raises(MigrationBlocked, match="sidecar"):
        rehearse_site(tmp_path, "rail-test", _sha256(source))
    assert wal.stat().st_size == 0
    assert not (tmp_path / "candidate").exists()


def test_isolated_legacy_rebuild_refuses_orphan_and_foreign_site(
    tmp_path: Path,
) -> None:
    source = _legacy_source(tmp_path)
    with closing(sqlite3.connect(source)) as conn, conn:
        conn.execute(
            "UPDATE task_snapshots SET site_name = 'unrelated' WHERE task_id = 'child'"
        )
    with pytest.raises(MigrationBlocked, match="站点归属"):
        rehearse_site(tmp_path, "rail-test", _sha256(source))
    with closing(sqlite3.connect(source)) as conn, conn:
        conn.execute(
            "UPDATE task_snapshots SET site_name = 'rail-test' WHERE task_id = 'child'"
        )
        conn.execute("UPDATE task_events SET task_id = 'orphan' WHERE sequence = 15")
    with pytest.raises(MigrationBlocked, match="不存在的任务"):
        rehearse_site(tmp_path, "rail-test", _sha256(source))
    assert not (tmp_path / "candidate").exists()


def test_isolated_legacy_rebuild_refuses_changed_snapshot_on_resume(
    tmp_path: Path,
) -> None:
    source = _legacy_source(tmp_path)
    rehearse_site(tmp_path, "rail-test", _sha256(source), batch_size=1, batch_limit=1)
    with closing(sqlite3.connect(source)) as conn, conn:
        conn.execute(
            "UPDATE task_snapshots SET task_name = 'different' WHERE task_id = 'child'"
        )
    with pytest.raises(MigrationBlocked, match="归属或快照指纹"):
        rehearse_site(tmp_path, "rail-test", _sha256(source))


def test_isolated_legacy_rebuild_preserves_unowned_candidate(tmp_path: Path) -> None:
    source = _legacy_source(tmp_path)
    candidate = tmp_path / "candidate" / "sites" / "rail-test" / "db" / "tasks.db"
    candidate.parent.mkdir(parents=True)
    old_contents = b"an unrelated file"
    candidate.write_bytes(old_contents)
    with pytest.raises(MigrationBlocked, match="归属或快照指纹"):
        rehearse_site(tmp_path, "rail-test", _sha256(source))
    assert candidate.read_bytes() == old_contents
    assert list(candidate.parent.iterdir()) == [candidate]


def test_isolated_legacy_rebuild_refuses_wal_format_without_sidecars(
    tmp_path: Path,
) -> None:
    source = _legacy_source(tmp_path)
    with closing(sqlite3.connect(source)) as conn:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    assert list(source.parent.iterdir()) == [source]
    with pytest.raises(MigrationBlocked, match="rollback-journal"):
        rehearse_site(tmp_path, "rail-test", _sha256(source))
    assert not (tmp_path / "candidate").exists()


def _legacy_ref_source(tmp_path: Path) -> Path:
    from netconsole.models.task_snapshot import TaskEvent, TaskSnapshot
    from netconsole.models.task_state import TaskState

    source = tmp_path / "source" / "sites" / "rail-test" / "db" / "tasks.db"
    source.parent.mkdir(parents=True)
    owner = TaskRepository(source)
    timestamp = "2026-01-02T01:00:00Z"
    result = {"status": "synthetic terminal result"}
    for task_id in ("first-task", "second-task"):
        owner.record(
            TaskSnapshot(
                task_id=task_id, task_type="fixture", task_name="fixture",
                site_name="rail-test", status=TaskState.COMPLETED,
                created_time=timestamp, finished_time=timestamp,
                updated_time=timestamp, progress=100, result=result,
            ),
            TaskEvent(
                event_id=f"event-{task_id}", task_id=task_id, type="finished",
                time=timestamp, source="test", payload={"result": result},
            ),
        )
    with closing(sqlite3.connect(source)) as connection, connection:
        assert connection.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
        connection.executescript("""
            CREATE TABLE online_mr_task_session_schema (singleton INTEGER PRIMARY KEY, version INTEGER NOT NULL);
            INSERT INTO online_mr_task_session_schema VALUES (1, 3);
            CREATE TABLE online_mr_task_sessions (controller_task_id TEXT PRIMARY KEY);
        """)
    return source


def test_rehearse_preserves_ref_only_task_results_and_shared_blob_after_restart(tmp_path):
    source = _legacy_ref_source(tmp_path)
    digest = _sha256(source)
    assert rehearse_site(tmp_path, "rail-test", digest, batch_size=1, batch_limit=3)["status"] == "IN_PROGRESS"
    report = rehearse_site(tmp_path, "rail-test", digest, batch_size=1)
    assert report["status"] == "PASS"
    assert report["source_online_mr_marker_version"] == 3
    assert report["tables"]["task_results"]["count"] == 2
    assert report["tables"]["task_result_blobs"]["count"] == 1
    target = TaskRepository(report["candidate"], read_only=True)
    for task_id in ("first-task", "second-task"):
        snapshot = target.get(task_id)
        assert snapshot.result_id
        assert target.list_events(task_id)[0]["id"] == f"event-{task_id}"
        assert target.get_result(snapshot.result_id)["result"] == {"status": "synthetic terminal result"}
    assert _sha256(source) == digest
    assert rehearse_site(tmp_path, "rail-test", digest, batch_size=1) == report


@pytest.mark.parametrize("corruption", ["blob", "event", "session", "marker"])
def test_rehearse_rejects_unverified_result_or_session_before_candidate(tmp_path, corruption):
    source = _legacy_ref_source(tmp_path)
    statements = {
        "blob": "UPDATE task_result_blobs SET compressed_blob=zeroblob(compressed_bytes)",
        "event": """UPDATE task_events SET payload_json='{"result_id":"missing","result_hash":"wrong"}'""",
        "session": "INSERT INTO online_mr_task_sessions VALUES ('actual-session-is-not-mapped')",
        "marker": "UPDATE online_mr_task_session_schema SET version=999",
    }
    with closing(sqlite3.connect(source)) as connection, connection:
        connection.execute(statements[corruption])
    with pytest.raises(MigrationBlocked):
        rehearse_site(tmp_path, "rail-test", _sha256(source), batch_size=1)
    assert not (tmp_path / "candidate").exists()


def test_rehearse_ref_results_in_enrolled_v2_home(tmp_path, monkeypatch):
    home = tmp_path / "dedicated-v2"
    run = home / "_runs" / "migration-check" / "first"
    (run / "active").mkdir(parents=True)
    (home / ".netconsole-v2-test-home").write_bytes(b"netconsole-v2-test-home:v1\n")
    for name, value in {
        "NETCONSOLE_RUNTIME_MODE": "test",
        "NETCONSOLE_STORAGE_MODE": "isolated_test",
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
        "NETCONSOLE_V2_TEST_HOME": str(home),
        "NETCONSOLE_DATA_ROOT": str(run / "active"),
    }.items():
        monkeypatch.setenv(name, value)
    source = _legacy_ref_source(run)
    digest = _sha256(source)
    with pytest.raises(MigrationBlocked, match="本次登记"):
        rehearse_site(run.parent / "another", "rail-test", digest)
    report = rehearse_site(run, "rail-test", digest)
    assert report["status"] == "PASS"
    assert Path(report["candidate"]).is_relative_to(run / "candidate")
    assert report["tables"]["task_results"]["count"] == 2
    assert report["tables"]["task_result_blobs"]["count"] == 1
    assert _sha256(source) == digest


def test_rehearse_refuses_event_refs_without_result_tables(tmp_path):
    source = _legacy_source(tmp_path)
    with closing(sqlite3.connect(source)) as connection, connection:
        connection.execute(
            "UPDATE task_events SET payload_json=? WHERE event_id=?",
            ('{"result_id":"unmapped-id","result_hash":"unmapped-digest"}', "evt-15"),
        )
    with pytest.raises(MigrationBlocked, match="缺失的正式结果表"):
        rehearse_site(tmp_path, "rail-test", _sha256(source))
    assert not (tmp_path / "candidate").exists()
