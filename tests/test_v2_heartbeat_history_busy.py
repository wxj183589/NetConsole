"""Real SQLite lock windows through the ordinary native Heartbeat owner."""

from contextlib import closing
import hashlib
import json
import sqlite3
from threading import Event

from fastapi.testclient import TestClient
import pytest

from test_v2_persistent_collector_lease import enrolled  # noqa: F401
from test_v2_product_runtime_heartbeat import _STAMP, adapter, catalog, heartbeat, runtime_site_fixture


@pytest.mark.parametrize("fault", [
    "tasks-locked", "history-transient", "history-extended-busy", "history-still-locked", "native-exit-pending",
    "task-binding-changed", "raw-changed", "history-already-committed", "history-then-tasks-locked",
    "history-raw-only",
])
def test_heartbeat_resumes_exact_slot_after_real_sqlite_busy(monkeypatch, tmp_path, enrolled, fault):  # noqa: F811
    owned, leaf, *_ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    enrollment, launch = owned.enrollment, owned.launch_id
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": str(enrollment.site_id), "launch_id": launch}
    target = {"device_id": "11", "address_id": "22"}
    start_capture, deliver_sample, saw_busy, released, exited = (Event() for _ in range(5))
    attempts, captures, committed, publications = [], [], [], []
    history, tasks = leaf / "history.sqlite3", leaf / "tasks.sqlite3"
    history_table = "SELECT * FROM heartbeat_facts"
    after_commit = fault == "history-already-committed"
    retry_must_wait = fault in {
        "history-still-locked", "native-exit-pending", "task-binding-changed", "raw-changed", "history-then-tasks-locked",
    }
    if not retry_must_wait:
        exited.set()
    base = "/api/v2/integer/"
    publish, finish = heartbeat.publish_native_heartbeat_fact, adapter.finish_collection_task

    def query(path, sql, parameters=()):
        with closing(sqlite3.connect(path, timeout=0)) as db:
            return db.execute(sql, parameters).fetchall()

    def observe_busy(call, args, kwargs):
        try:
            return call(*args, **kwargs)
        except sqlite3.OperationalError as error:
            attempts.append((error.sqlite_errorname, error.sqlite_errorcode))
            saw_busy.set()
            if fault in {"history-transient", "history-extended-busy"}:
                assert released.wait(5)
            if fault == "history-extended-busy":
                # Keep the actual SQLite lock and emulate a build returning its
                # extended BUSY code at the adapter boundary.
                extended = sqlite3.OperationalError(str(error))
                extended.sqlite_errorcode = sqlite3.SQLITE_BUSY_TIMEOUT
                raise extended from error
            raise

    def publish_fact(*args, **kwargs):
        publications.append(args[2])
        if after_commit and not committed:
            # Lose the readback only after the exact real History COMMIT.
            committed.extend(publish(*args, **kwargs))
            with closing(sqlite3.connect(history, isolation_level=None, timeout=0)) as writer:
                writer.execute("BEGIN EXCLUSIVE")
                return observe_busy(query, (history, history_table), {})
        return observe_busy(publish, args, kwargs)

    def finish_task(*args, **kwargs):
        return observe_busy(finish, args, kwargs)

    class Child:
        def poll(self):
            return 0 if exited.is_set() else None

    def fping(**kwargs):
        kwargs["process_observer"](Child())
        start_capture.set()
        assert deliver_sample.wait(5)
        data = json.dumps({"resp": {"host": kwargs["target"], "seq": 1, "rtt": 2.25}}).encode()
        if fault == "history-raw-only":
            data = b"unrecognized Heartbeat output"
        captures.append(data)
        kwargs["persist_timed_output"](data, _STAMP, kwargs["timeout_ms"])
        return iter(())

    monkeypatch.setattr(heartbeat, "publish_native_heartbeat_fact", publish_fact)
    monkeypatch.setattr(adapter, "finish_collection_task", finish_task)
    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)

    with catalog.open_v2_persistent_catalog(
        enrollment, session_token="a" * 32, launch_id=launch, runtime_admission=owned,
        live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client, closing(sqlite3.connect(
        tasks if fault == "tasks-locked" else history, isolation_level=None, timeout=0,
    )) as blocker, closing(sqlite3.connect(tasks, isolation_level=None, timeout=0)) as next_blocker:
        def stop():
            return client.post(base + "heartbeat/stop", params=scope, headers=headers)

        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=target).status_code == 200
        started = client.post(base + "heartbeat/start", params=scope, headers=headers, json=target)
        assert started.status_code == 202, started.text
        assert start_capture.wait(3)
        run = started.json()["run_id"]
        raw = leaf / "raw" / "heartbeat" / f"run-{run}" / "1.raw"
        receipt = raw.with_suffix(".receipt")
        drifted_task = None
        try:
            if fault in {"tasks-locked", "history-raw-only"}:
                blocker.execute("BEGIN IMMEDIATE")
            elif not after_commit:
                blocker.execute("BEGIN")
                assert blocker.execute(history_table).fetchall() == []
            deliver_sample.set()
            assert saw_busy.wait(3), attempts
            assert attempts[0] == ("SQLITE_BUSY", sqlite3.SQLITE_BUSY)
            assert raw.read_bytes() == captures[0]
            receipt_bytes = receipt.read_bytes()
            digest = hashlib.sha256(receipt_bytes).hexdigest()
            ((task_id, address_id),) = query(tasks, "SELECT task_id,address_id FROM collection_admissions ORDER BY task_id LIMIT 1")
            if fault == "history-still-locked":
                exited.set()
            if fault in {"tasks-locked", "history-still-locked"}:
                blocked = stop()
                assert blocked.status_code == 503, blocked.text
                assert blocker.in_transaction
                if fault == "history-still-locked":
                    assert attempts.count(("SQLITE_BUSY", sqlite3.SQLITE_BUSY)) >= 2
            if blocker.in_transaction:
                blocker.execute("ROLLBACK")
            released.set()
            if retry_must_wait:
                assert query(history, history_table) == []
                if fault == "task-binding-changed":
                    with closing(sqlite3.connect(tasks)) as db, db:
                        db.execute("UPDATE collection_admissions SET address_id=21 WHERE task_id=?", (task_id,))
                    drifted_task = task_id, address_id
                if fault == "raw-changed":
                    raw.write_bytes(b"invalid replacement")
                if fault == "history-then-tasks-locked":
                    next_blocker.execute("BEGIN IMMEDIATE")
                if fault != "native-exit-pending":
                    exited.set()
                if fault != "history-still-locked":
                    blocked = stop()
                    assert blocked.status_code == 503, blocked.text
                    assert len(query(history, history_table)) == int(fault == "history-then-tasks-locked")
                    assert query(tasks, "SELECT state FROM tasks WHERE task_id=?", (task_id,)) == [("RUNNING",)]
                    assert receipt.read_bytes() == receipt_bytes
        finally:
            if next_blocker.in_transaction:
                next_blocker.execute("ROLLBACK")
            if blocker.in_transaction:
                blocker.execute("ROLLBACK")
            if drifted_task is not None:
                with closing(sqlite3.connect(tasks)) as db, db:
                    db.execute("UPDATE collection_admissions SET address_id=? WHERE task_id=?", drifted_task[::-1])
            if fault == "raw-changed" and captures:
                raw.write_bytes(captures[0])
            for signal in (deliver_sample, released, exited):
                signal.set()
        stopped = stop()
        assert stopped.status_code == 200 and stopped.json()["drained"], stopped.text
        assert stop().status_code == 200
        assert len(captures) == 1 and raw.read_bytes() == captures[0]
        assert receipt.read_bytes() == receipt_bytes
        facts = query(history, history_table)
        raw_only = fault == "history-raw-only"
        if raw_only:
            assert facts == []
        else:
            assert len(facts) == 1 and facts[0][-1] == digest
        if after_commit:
            assert facts == committed
        if fault in {"history-then-tasks-locked", "history-extended-busy"}:
            assert len(publications) == 2
        indexed = query(history, "SELECT outcome, fact_count, raw_receipt_sha256 FROM collection_history_index WHERE task_id=?", (task_id,))
        expected_outcome = "RAW_ONLY" if raw_only else "OBSERVED"
        expected_state = "RAW_ONLY" if raw_only else "COMPLETED"
        assert indexed == [(expected_outcome, int(not raw_only), digest)]
        assert query(tasks, "SELECT state FROM tasks WHERE task_id=?", (task_id,)) == [(expected_state,)]
        assert query(tasks, "SELECT count(*) FROM collection_admissions WHERE outcome IS NULL") == [(0,)]
