from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
import sqlite3
from threading import Event, Lock
from time import monotonic

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import (
    v2_persistent_quick_ping_facts as facts,
    v2_persistent_quick_ping_native as native,
    v2_persistent_quick_ping_raw as raw,
    v2_persistent_quick_ping_raw_provision as provision,
    v2_persistent_quick_ping_runner as runner,
)
from netconsole.backend import electron_integer_quick_ping as desktop
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend.v2_product_quick_ping_batch import ProductQuickPingBatch
from test_v2_persistent_collector_lease import enrolled as enrolled
from test_v2_product_runtime_heartbeat import runtime_site_fixture


@pytest.mark.parametrize("during_claim", [False, True], ids=["raw-preflight", "dispatch-claim"])
def test_exact_batch_cancel_before_native_launch_never_starts_child(monkeypatch, tmp_path, enrolled, during_claim):
    owned, leaf, _, pin, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    for module in (facts, raw, provision, runner):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, provision):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(desktop, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(native, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    paused, resume = Event(), Event()
    publish_pair = runner._publish_pair
    launches = []

    def pause_after(operation):
        def paused_operation(*args):
            result = operation(*args)
            if not paused.is_set():
                paused.set()
                assert resume.wait(5)
            return result
        return paused_operation

    class Child:
        def request_stop(self):
            pass

        def records(self):
            return iter(())

        def finish(self):
            return 0

    def spawn(*args):
        launches.append(args)
        return Child()

    if during_claim:
        monkeypatch.setattr(runner, "_claim_dispatch_under_held_pins", pause_after(runner._claim_dispatch_under_held_pins))
    else:
        monkeypatch.setattr(runner, "_publish_pair", pause_after(publish_pair))
    monkeypatch.setattr(native, "_spawn_desktop", spawn)
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    selection = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=selection).status_code == 200
        future = pool.submit(client.post, base + "quick-ping/batch/start", params=scope, headers=headers,
                             json={"targets": [selection]})
        try:
            assert paused.wait(5), future.result().text if future.done() else "native preflight did not start"
            status = client.get(base + "quick-ping/batch/status", params=scope, headers=headers).json()
            item, = status["items"]
            cancel_path = base + f"unattended/tasks/{item['task_id']}/cancel"
            cancel_scope = {**scope, "session_id": item["session_id"], "operation": "QUICK_PING"}
            accepted = client.post(cancel_path, params=cancel_scope, headers=headers)
            assert accepted.status_code == 202, accepted.text
            assert accepted.json()["state"] == ("DISPATCH_CLAIMED" if during_claim else "ADMITTED")
        finally:
            resume.set()
        completed = future.result(timeout=5)
        assert completed.status_code == 200, completed.text
        assert not launches, "an already-cancelled probe must not launch a native child"
        item, = completed.json()["items"]
        expected = "FAILED_UNCONFIRMED" if during_claim else "CANCELLED"
        assert item["state"] == expected and item["raw_records"] == 0
        if during_claim:
            assert item["reason"] == "CANCELLATION_TASK_READBACK_UNCONFIRMED"
        persisted = "DISPATCH_CLAIMED" if during_claim else "PREPARATION_ABANDONED"
        assert item["persisted_state"] == persisted
        cancelled = client.post(cancel_path, params=cancel_scope, headers=headers)
        assert cancelled.status_code == 200 and cancelled.json()["drain"] == "DRAINED", cancelled.text
        assert cancelled.json()["state"] == persisted and cancelled.json()["native_outcome"] == expected
        assert owned.collector_guard_drained
        with sqlite3.connect(leaf / "tasks.sqlite3") as db:
            assert db.execute("SELECT state FROM tasks WHERE task_id=?", (int(item["task_id"]),)).fetchone() == (persisted,)
        with sqlite3.connect(leaf / "history.sqlite3") as db:
            assert db.execute("SELECT count(*) FROM collection_history_index WHERE task_id=?", (int(item["task_id"]),)).fetchone() == (0,)


def test_exact_batch_stop_releases_exited_child_when_task_readback_fails(monkeypatch, tmp_path, enrolled):
    from netconsole.backend import v2_product_quick_ping_batch as batch_module

    owned, leaf, _, pin, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    for module in (facts, raw, provision, runner):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, provision):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(desktop, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(native, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    child_exited = Event()

    class Child:
        def request_stop(self):
            pass

        def records(self):
            return iter(())

        def finish(self):
            return 0 if child_exited.is_set() else None

    def unavailable_task(_approval):
        raise OSError("fixture Task readback unavailable")

    monkeypatch.setattr(native, "_spawn_desktop", lambda *args: Child())
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    selection = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=selection).status_code == 200
        started = client.post(base + "quick-ping/batch/start", params=scope, headers=headers, json={"targets": [selection]})
        assert started.status_code == 200, started.text
        item, = started.json()["items"]
        assert item["state"] == "DRAIN_UNCONFIRMED"
        endpoint = base + f"unattended/tasks/{item['task_id']}/cancel"
        exact = {**scope, "operation": "QUICK_PING", "session_id": item["session_id"]}

        def parked_slots():
            ready = client.get(base + "ready", headers=headers).json()
            return ready["collection_finite_budget"]["parked_native_slots"]

        try:
            pending = client.post(endpoint, params=exact, headers=headers)
            assert pending.status_code == 202 and pending.json()["drain"] == "DRAIN_PENDING", pending.text
            assert parked_slots() == 1
        finally:
            child_exited.set()

        wrong = client.post(endpoint, params=exact | {"session_id": str(int(item["session_id"]) + 1)}, headers=headers)
        assert wrong.status_code == 403 and parked_slots() == 1
        with monkeypatch.context() as readback:
            readback.setattr(batch_module, "read_persisted_quick_ping_task_state", unavailable_task)
            retry = client.post(endpoint, params=exact, headers=headers)
            assert parked_slots() == 0
            assert retry.status_code == 503, retry.text
            observed = client.get(base + "quick-ping/batch/status", params=scope, headers=headers).json()
            assert observed["status"] == "partial" and observed["drain_unconfirmed"] is False
            final, = observed["items"]
            assert (final["task_id"], final["session_id"]) == (item["task_id"], item["session_id"])
            assert final["state"] == "FAILED_UNCONFIRMED" and final["persisted_state"] is None
            assert final["reason"] == "CANCELLATION_TASK_READBACK_UNCONFIRMED"
        assert owned.collector_guard_drained
        with sqlite3.connect(leaf / "tasks.sqlite3") as db:
            assert db.execute("SELECT state FROM tasks WHERE task_id=?", (int(item["task_id"]),)).fetchone() == ("DISPATCH_CLAIMED",)


def test_batch_continues_after_one_scheduler_admission_rejection(monkeypatch):
    batch = object.__new__(ProductQuickPingBatch)
    batch._runtime = object()
    batch._scheduler = type("Scheduler", (), {"max_active": 1})()
    batch._lease_active = lambda: True
    batch._lock = Lock()
    batch._drain_lock = Lock()
    batch._stop = Event()
    batch._closed = False
    batch._running = False
    batch._sequence = 0
    batch._state = "READY"
    batch._rows = []
    batch._pending = {}
    batch._active = {}
    submitted = []

    def submit(row):
        submitted.append(row.device_id)
        if row.device_id == 1:
            batch._update(row, state="NOT_STARTED", admission="SATURATED", reason="ADMISSION_REJECTED")
            return None
        future = Future()
        future.set_result(None)
        return row, "job-2", future, monotonic() + 1

    monkeypatch.setattr(batch, "_submit_one", submit)

    result = batch.start({"targets": [
        {"device_id": "1", "address_id": "11"},
        {"device_id": "2", "address_id": "22"},
    ]})

    assert submitted == [1, 2]
    assert result["status"] == "partial"
    assert result["items"][0]["reason"] == "ADMISSION_REJECTED"
    assert result["items"][1]["state"] == "NOT_STARTED"


@pytest.mark.parametrize(("raw_records", "expected"), [(0, "cancelled"), (1, "partial")])
def test_cancelled_batch_aggregate_reflects_retained_raw_evidence(monkeypatch, raw_records, expected):
    batch = object.__new__(ProductQuickPingBatch)
    batch._runtime = object()
    batch._scheduler = type("Scheduler", (), {"max_active": 1})()
    batch._lease_active = lambda: True
    batch._lock = Lock()
    batch._drain_lock = Lock()
    batch._stop = Event()
    batch._closed = False
    batch._running = False
    batch._sequence = 0
    batch._state = "READY"
    batch._rows = []
    batch._pending = {}
    batch._active = {}

    def stop_after_native_evidence(row):
        batch._stop.set()
        row.state = "CANCELLED"
        row.raw_records = raw_records
        return None

    monkeypatch.setattr(batch, "_submit_one", stop_after_native_evidence)
    result = batch.start({"targets": [{"device_id": "11", "address_id": "22"}]})

    assert result["status"] == expected
    assert result["items"][0]["state"] == "CANCELLED"
    assert result["items"][0]["raw_records"] == raw_records


def test_shutdown_drained_keeps_owner_when_scheduler_release_is_not_confirmed():
    batch = object.__new__(ProductQuickPingBatch)
    batch._runtime = type("Runtime", (), {"enrollment": type("Enrollment", (), {"site_id": 733})()})()
    batch._lock = Lock()
    batch._drain_lock = Lock()
    batch._active = {}
    batch._running = False
    batch._state = "DRAIN_UNCONFIRMED"
    application = type("Application", (), {"release_after_confirmed_exit": lambda self: True})()
    row = type("Row", (), {"device_id": 11, "state": "DRAIN_UNCONFIRMED", "reason": None, "persisted_state": None})()
    key = (row.device_id, 22)
    batch._active[key] = (application, row)
    batch._record_persisted = lambda app, target: setattr(target, "persisted_state", "DISPATCH_CLAIMED")

    class Scheduler:
        def release_parked_device(self, device_key, owner):
            return False

    batch._scheduler = Scheduler()
    assert batch.shutdown_drained() is False
    assert batch._active[key] == (application, row)
    assert row.state == "DRAIN_UNCONFIRMED"
