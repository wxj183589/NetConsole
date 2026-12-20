from __future__ import annotations

import hashlib
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
import scripts.maintenance.close_task_result_ref_only as ref_only

from netconsole.core.runtime_environment import write_data_environment
from netconsole.core.runtime_mode import DataEnvironmentInfo, DataEnvironmentMode
from netconsole.models.task_snapshot import TaskEvent, TaskSnapshot
from netconsole.models.task_state import TaskState
from netconsole.repositories.task_repository import TaskRepository
from netconsole.repositories.task_result_blob_repository import read_blob
from scripts.maintenance.close_task_result_ref_only import (
    TaskResultClosureError,
    apply_ref_only_plan,
    build_ref_only_plan,
    write_ref_only_plan,
)


def _make_db(path: Path) -> None:
    write_data_environment(
        path.parents[3],
        DataEnvironmentInfo(DataEnvironmentMode.DEVELOPMENT),
    )
    repository = TaskRepository(path)
    timestamp = "2026-08-29T01:00:00Z"
    for index in range(2):
        task_id = f"task-{index}"
        result = {"task": task_id, "value": index}
        repository.record(
            TaskSnapshot(
                task_id=task_id,
                task_type="test",
                task_name="test",
                status=TaskState.COMPLETED,
                created_time=timestamp,
                finished_time=timestamp,
                updated_time=timestamp,
                progress=100,
                result=result,
            ),
            TaskEvent(
                event_id=f"event-{index}",
                task_id=task_id,
                type="finished",
                time=timestamp,
                source="test",
                payload={"result": result},
            ),
        )
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        trigger = connection.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type='trigger' AND name='trg_task_results_immutable'"
        ).fetchone()[0]
        connection.execute("DROP TRIGGER trg_task_results_immutable")
        for row in connection.execute(
            "SELECT result_id, content_sha256, byte_size FROM task_results"
        ).fetchall():
            canonical = read_blob(
                connection, content_sha256=row[1], expected_bytes=row[2]
            )
            connection.execute(
                "UPDATE task_results SET canonical_json=? WHERE result_id=?",
                (canonical, row[0]),
            )
        connection.execute(trigger)
        connection.commit()
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def test_ref_only_apply_is_digest_bound_and_semantically_idempotent(
    tmp_path: Path,
) -> None:
    db = tmp_path / "sites" / "demo" / "db" / "tasks.db"
    db.parent.mkdir(parents=True)
    _make_db(db)
    plan = build_ref_only_plan(db, site_id="demo", data_root=tmp_path)
    plan_path = write_ref_only_plan(plan, tmp_path / "plan.json")

    with pytest.raises(TaskResultClosureError, match="PLAN_DIGEST"):
        apply_ref_only_plan(
            plan_path,
            expected_plan_digest="wrong-digest",
            backup_path=tmp_path.parent / "rejected-backup.db",
            authorization="PRODUCTION_MAINTENANCE_AUTHORIZED",
        )

    backup = tmp_path.parent / f"{tmp_path.name}-backup.db"
    result = apply_ref_only_plan(
        plan_path,
        expected_plan_digest=plan["plan_digest"],
        backup_path=backup,
        authorization="PRODUCTION_MAINTENANCE_AUTHORIZED",
    )

    assert result["task_result_authority"] == "PASS"
    assert result["released_rows"] == 2
    assert result["logical_bytes_reclaimed"] > 0
    witness = result["backup"]
    backup_bytes = backup.read_bytes()
    assert witness["plan_digest"] == plan["plan_digest"]
    assert witness["site_id"] == plan["site_id"]
    assert witness["database"] == "tasks.db"
    assert witness["size_bytes"] == len(backup_bytes)
    assert witness["sha256"] == hashlib.sha256(backup_bytes).hexdigest()
    backup_uri = backup.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(backup_uri, uri=True)) as copied:
        assert copied.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert copied.execute(
            "SELECT COUNT(*) FROM task_results WHERE canonical_json<>''"
        ).fetchone() == (2,)
    assert backup.read_bytes() == backup_bytes
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM task_results").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM task_result_blobs").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM task_events").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM task_snapshots").fetchone()[0] == 2
        assert connection.execute(
            "SELECT COUNT(*) FROM task_results WHERE canonical_json<>''"
        ).fetchone()[0] == 0
    with sqlite3.connect(db) as connection:
        result_id = connection.execute(
            "SELECT result_id FROM task_results ORDER BY result_id LIMIT 1"
        ).fetchone()[0]
    assert TaskRepository(db).get_result(result_id)["result"]
    with sqlite3.connect(db) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    second = build_ref_only_plan(db, site_id="demo", data_root=tmp_path)
    assert second["candidate_count"] == 0

    replay = apply_ref_only_plan(
        plan_path,
        expected_plan_digest=plan["plan_digest"],
        backup_path=tmp_path.parent / "replay-backup.db",
        authorization="PRODUCTION_MAINTENANCE_AUTHORIZED",
    )
    assert replay["no_op"] is True


def test_ref_only_preview_fails_closed_when_blob_is_missing(tmp_path: Path) -> None:
    db = tmp_path / "sites" / "demo" / "db" / "tasks.db"
    db.parent.mkdir(parents=True)
    _make_db(db)
    with sqlite3.connect(db) as connection:
        connection.execute("DELETE FROM task_result_blobs")
        connection.commit()
    with sqlite3.connect(db) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    with pytest.raises(TaskResultClosureError, match="TASK_RESULT_AUTHORITY_INVALID"):
        build_ref_only_plan(db, site_id="demo", data_root=tmp_path)


def test_ref_only_postcheck_failure_restores_external_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "sites" / "demo" / "db" / "tasks.db"
    db.parent.mkdir(parents=True)
    _make_db(db)
    with sqlite3.connect(db) as connection:
        expected_results = connection.execute(
            "SELECT result_id, canonical_json FROM task_results ORDER BY result_id"
        ).fetchall()
    assert len(expected_results) == 2 and all(canonical for _, canonical in expected_results)
    plan = build_ref_only_plan(db, site_id="demo", data_root=tmp_path)
    plan_path = write_ref_only_plan(plan, tmp_path / "plan.json")

    def fail_postcheck(_path: Path) -> dict[str, object]:
        raise TaskResultClosureError("forced post-check failure")

    original_restore = ref_only._restore_database
    restore_calls = []

    def verify_lease_around_restore(*args, **kwargs):
        assert _probe_task_maintenance_lease(tmp_path, "demo") == "busy"
        assert _probe_task_maintenance_lease(tmp_path, "neighbor") == "acquired"
        original_restore(*args, **kwargs)
        assert _probe_task_maintenance_lease(tmp_path, "demo") == "busy"
        restore_calls.append(True)

    monkeypatch.setattr(ref_only, "_restore_database", verify_lease_around_restore)
    monkeypatch.setattr(ref_only, "_collect", fail_postcheck)
    with pytest.raises(TaskResultClosureError, match="forced post-check failure"):
        apply_ref_only_plan(
            plan_path,
            expected_plan_digest=plan["plan_digest"],
            backup_path=tmp_path.parent / f"{tmp_path.name}-postcheck-backup.db",
            authorization="PRODUCTION_MAINTENANCE_AUTHORIZED",
        )

    assert restore_calls == [True]
    assert _probe_task_maintenance_lease(tmp_path, "demo") == "acquired"
    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT result_id, canonical_json FROM task_results ORDER BY result_id"
        ).fetchall() == expected_results


def _probe_task_maintenance_lease(data_root: Path, site_id: str) -> str:
    root = Path(__file__).resolve().parents[1]
    program = """
import sys
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path.cwd() / "src"))
from netconsole.core.paths import PathResolver
from netconsole.services.database_upgrade import coordinator

# Only shorten the wait. Use the real coordinator's key/path and OS locking.
bounded_lock = partial(coordinator.interprocess_file_lock, timeout_seconds=0.15)
coordinator.interprocess_file_lock = lambda path, *, timeout_seconds: bounded_lock(path)
paths = PathResolver(data_root=Path(sys.argv[1]))
try:
    with coordinator.database_maintenance_lock(paths, coordinator.site_database_maintenance_key(sys.argv[2])):
        print("acquired")
except TimeoutError:
    print("busy")
"""
    child = subprocess.run(
        [sys.executable, "-c", program, str(data_root), site_id],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    result = child.stdout.strip()
    assert result in {"acquired", "busy"}, (result, child.stderr)
    return result


@pytest.mark.parametrize("interrupt", [False, True])
def test_ref_only_checkpoint_closes_the_owned_connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, interrupt: bool):
    db = tmp_path / "checkpoint.db"
    original_connect = sqlite3.connect
    initial = original_connect(db)
    try:
        assert initial.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        initial.execute("CREATE TABLE fixture (id INTEGER)")
        initial.commit()
    finally:
        initial.close()

    opened = []

    class ObservedConnection(sqlite3.Connection):
        def execute(self, sql, parameters=(), /):
            if interrupt and sql == "PRAGMA wal_checkpoint(TRUNCATE)":
                raise sqlite3.OperationalError("fixture checkpoint interrupted")
            return super().execute(sql, parameters)

    def tracked_connect(path, **kwargs):
        assert path == db
        connection = original_connect(path, factory=ObservedConnection, **kwargs)
        opened.append(connection)
        return connection

    monkeypatch.setattr(ref_only.sqlite3, "connect", tracked_connect)
    try:
        if interrupt:
            with pytest.raises(sqlite3.OperationalError, match="fixture checkpoint interrupted"):
                ref_only._checkpoint_wal(db)
        else:
            ref_only._checkpoint_wal(db)
        assert len(opened) == 1
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            opened[0].execute("SELECT 1")
    finally:
        for connection in opened:
            connection.close()


@pytest.mark.parametrize("immutable", [False, True])
def test_ref_only_closes_connection_if_setup_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, immutable: bool):
    db = tmp_path / "open-fixture.db"
    original_connect = sqlite3.connect
    original_connect(db).close()
    opened = []
    interrupted = sqlite3.OperationalError("fixture could not set busy timeout")

    class SetupFailureConnection(sqlite3.Connection):
        def execute(self, sql, parameters=(), /):
            if sql == "PRAGMA busy_timeout=60000":
                raise interrupted
            return super().execute(sql, parameters)

    def tracked_connect(target, **kwargs):
        connection = original_connect(target, factory=SetupFailureConnection, **kwargs)
        opened.append(connection)
        return connection

    monkeypatch.setattr(ref_only.sqlite3, "connect", tracked_connect)
    try:
        with pytest.raises(sqlite3.OperationalError) as raised:
            ref_only._open(db, immutable=immutable)
        assert raised.value is interrupted
        assert len(opened) == 1
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            opened[0].execute("SELECT 1")
    finally:
        for connection in opened:
            connection.close()
