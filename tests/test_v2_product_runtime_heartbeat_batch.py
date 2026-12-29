from dataclasses import dataclass
from concurrent.futures import Future
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as desktop
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend.electron_integer_heartbeat import IntegerHeartbeatDesktopApplication
from netconsole.backend.v2_product_runtime_heartbeat_batch import ProductHeartbeatBatch
from netconsole.core.v2_collection_scheduler import ScheduleAdmission
from test_v2_persistent_collector_lease import enrolled as enrolled
from test_v2_product_heartbeat_approval import _wait
from test_v2_product_runtime_heartbeat import _STAMP, runtime_site_fixture


def test_heartbeat_batch_drain_does_not_ignore_pending_scheduler_future():
    class Runtime:
        enrollment = SimpleNamespace(site_id=8)

    class Scheduler:
        def cancel_pending(self, *_args):
            return False

    batch = ProductHeartbeatBatch(Runtime(), Scheduler(), lambda: True)
    pending = Future()
    batch._pending["HEARTBEAT:8:11"] = pending

    assert batch.busy
    assert batch.snapshot()["active"]
    assert batch.shutdown_drained() is False

    pending.cancel()
    batch._pending.clear()
    assert not batch.busy
    assert not batch.snapshot()["active"]
    assert batch.shutdown_drained() is True


def test_heartbeat_batch_continues_after_one_scheduler_admission_rejection():
    calls = []

    @dataclass(frozen=True)
    class Target:
        device_id: int
        address_id: int

    class Scheduler:
        max_active = 1

        def budget_snapshot(self):
            return {"parked_native_slots": 0}

        def submit(self, job_id, _device_key, _run, **_kwargs):
            calls.append(job_id)
            return ScheduleAdmission.RESOURCE_HOLD, None

    class Runtime:
        enrollment = SimpleNamespace(site_id=8)

        def preview_target(self, device_id, address_id):
            return SimpleNamespace(address=f"192.0.2.{device_id}", role="PRIMARY")

    batch = ProductHeartbeatBatch(Runtime(), Scheduler(), lambda: True)
    first = Target(11, 21)
    second = Target(33, 23)

    result = batch.run((first, second))

    assert calls == ["HEARTBEAT:8:11", "HEARTBEAT:8:33"]
    assert result["state"] == "FAILED"
    assert all(row["reason"] == ScheduleAdmission.RESOURCE_HOLD for row in result["items"])


def test_all_source_shutdown_retries_original_heartbeat_tasks_after_native_exit(monkeypatch, tmp_path, enrolled):
    owned, *_ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    entered, native_exit, read_blocked = Event(), Event(), Event()
    captures, reads = [], []

    class Child:
        def poll(self):
            return 0 if native_exit.is_set() else None

    def listen(**kwargs):
        captures.append(kwargs["target"])
        kwargs["process_observer"](Child())
        entered.set()
        assert kwargs["stop_event"].wait(5)
        assert native_exit.wait(5)
        return iter(())

    original_read = IntegerHeartbeatDesktopApplication.collection_tasks

    def read_tasks(application):
        if read_blocked.is_set():
            raise OSError("injected Heartbeat Task read failure")
        rows = original_read(application)
        reads.append((application, rows))
        return rows

    monkeypatch.setattr(desktop, "run_fping_v5_json", listen)
    monkeypatch.setattr(IntegerHeartbeatDesktopApplication, "collection_tasks", read_tasks)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    target = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=token, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=target).status_code == 200
        selection = {"quick_ping_targets": [], "heartbeat_targets": [target], "syslog": False,
                     "syslog_revision": None, "period_seconds": 20}
        started = client.post(base + "unattended/start", params=scope, headers=headers, json=selection)
        assert started.status_code == 202, started.text

        def stop():
            return client.post(base + "unattended/stop", params=scope, headers=headers)

        try:
            assert entered.wait(5)
            _wait(lambda: any(rows for _, rows in reads))
            original_application, original_tasks = next((owner, rows) for owner, rows in reads if rows)
            read_blocked.set()
            assert stop().status_code == 202
            native_exit.set()

            def native_slot_released():
                drained = stop()
                budget = client.get(base + "ready", headers=headers).json()["collection_finite_budget"]
                if not owned.collector_guard_drained or budget["parked_native_slots"] or budget["dispatched_slots"]:
                    return False
                assert drained.status_code == 202 and drained.json()["state"] == "DRAIN_PENDING", drained.text
                item, = drained.json()["heartbeat_batch"]["items"]
                assert item["reason"] == "TASK_READBACK_UNCONFIRMED"
                assert drained.json()["owners"]["heartbeat"]["drain"] == "UNCONFIRMED"
                assert drained.json()["owners"]["quick_ping"]["drain"] == "DRAINED"
                return True

            _wait(native_slot_released)
        finally:
            native_exit.set()
            read_blocked.clear()
        response = stop()
        assert response.status_code == 200 and response.json()["state"] == "DRAINED", response.text
        item, = response.json()["heartbeat_batch"]["items"]
        assert item["state"] == "CANCELLED" and item["reason"] is None
        settled_application, settled_tasks = reads[-1]
        assert settled_application is original_application
        assert {(row["task_id"], row["session_id"]) for row in settled_tasks} == {
            (row["task_id"], row["session_id"]) for row in original_tasks
        }
        assert all(row["outcome"] == "CANCELLED" for row in settled_tasks)
        assert captures == ["127.0.0.1"]


@pytest.mark.parametrize("capture_fails", [False, True], ids=["verified-cancel", "failed-slot"])
def test_ground_cycle_stop_retains_heartbeat_slot_evidence(monkeypatch, tmp_path, enrolled, capture_fails):
    owned, *_ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    entered, stopping, release = Event(), Event(), Event()

    class Child:
        def poll(self):
            return 0 if release.is_set() else None

    def listen(**kwargs):
        kwargs["process_observer"](Child())
        entered.set()
        assert kwargs["stop_event"].wait(5)
        stopping.set()
        assert release.wait(5)
        if capture_fails:
            kwargs["persist_timed_output"](b"unavailable frame", _STAMP, kwargs["timeout_ms"])
        return iter(())

    def failed_slot(*_args, **_kwargs):
        raise OSError("injected Heartbeat slot write failure")

    monkeypatch.setattr(desktop, "run_fping_v5_json", listen)
    if capture_fails:
        monkeypatch.setattr(desktop.native, "_persist_held_heartbeat_slot", failed_slot)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    target = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=token, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=target).status_code == 200
        selection = {"quick_ping_targets": [], "heartbeat_targets": [target], "syslog": False,
                     "syslog_revision": None, "period_seconds": 20}
        endpoint = base + "unattended/"
        started = client.post(endpoint + "start", params=scope, headers=headers, json=selection)
        assert started.status_code == 202, started.text
        generation = {"generation": started.json()["cycle"]["generation"]}

        def stop():
            response = client.post(endpoint + "cycle/stop", params=scope, headers=headers, json=generation)
            assert response.status_code in {200, 202}, response.text
            return response

        try:
            assert entered.wait(5)
            pending = stop()
            assert pending.status_code == 202 and pending.json()["cycle"]["local_stop_pending"]
            assert stopping.wait(5)
            duplicate = client.post(endpoint + "start", params=scope, headers=headers, json=selection)
            assert duplicate.status_code == 409, duplicate.text
        finally:
            release.set()
        _wait(lambda: stop().status_code == 200)
        reopened = client.get(endpoint + "status", params=scope, headers=headers).json()
        assert reopened["state"] == "OPEN" and reopened["cycle"]["state"] == "STOPPED"
        assert reopened["aggregate_start_available"] and owned.collector_guard_drained
        batch = reopened["heartbeat_batch"]
        assert not batch["active"] and not batch["complete_windows"]
        item, = batch["items"]
        assert item["failed"] == int(capture_fails) and item["pending"] == 0
        assert item["state"] == ("UNCONFIRMED" if capture_fails else "CANCELLED")
        assert batch["state"] == ("PARTIAL" if capture_fails else "CANCELLED")
        assert reopened["cycle"]["last_results"] == [
            {"owner": "heartbeat", "status": "PARTIAL" if capture_fails else "CANCELLED"},
        ]
