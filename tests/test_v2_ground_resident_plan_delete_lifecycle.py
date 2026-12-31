"""Formal Catalog lifecycle for deleting a drained mixed-source resident plan."""

import json
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import (
    v2_persistent_quick_ping_facts as quick_ping_facts,
    v2_persistent_quick_ping_native as quick_ping_native,
    v2_persistent_quick_ping_raw as quick_ping_raw,
    v2_persistent_quick_ping_raw_provision as quick_ping_provision,
    v2_persistent_quick_ping_runner as quick_ping_runner,
)
from netconsole.backend import electron_integer_quick_ping as quick_ping_desktop
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_runtime_resident_plan as resident_plan
from test_v2_persistent_collector_lease import _RAW_TIME
from test_v2_product_runtime_heartbeat import enrolled, runtime_site_fixture
from test_v2_product_heartbeat_approval import _wait

pytest_plugins = ("test_v2_product_runtime_heartbeat",)


def _use_synthetic_resident_plan_files(monkeypatch, protected):
    monkeypatch.setattr(resident_plan, "_protected_profile", protected)
    monkeypatch.setattr(resident_plan, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    original_pin = resident_plan._pin_raw_object

    def pin_event(root, path, held, **kwargs):
        handle, file_id = original_pin(root, path, held, **kwargs)
        return handle, "d" * 32 if path.name.startswith("unattended-resident-plan-") else file_id

    def create_event(root, path, held, forbidden):
        handle, _ = root.api.create_empty_raw_slot(path, held)
        root.acl.check(handle, protected=False)
        return handle, "d" * 32

    monkeypatch.setattr(resident_plan, "_pin_raw_object", pin_event)
    monkeypatch.setattr(resident_plan, "_create_file", create_event)


def test_mixed_resident_plan_delete_requires_drain_and_preserves_history_raw(
    monkeypatch, tmp_path, enrolled,
):
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission

    owned, leaf, _control, pin, protected = runtime_site_fixture(
        monkeypatch, tmp_path, enrolled, writable_receipt=True, extra_devices=True,
    )
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (quick_ping_facts, quick_ping_raw, quick_ping_runner, quick_ping_provision):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (quick_ping_raw, quick_ping_provision):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    _use_synthetic_resident_plan_files(monkeypatch, protected)

    class QuickPingChild:
        def __init__(self, target):
            self.target = target

        def records(self):
            for sequence in range(3):
                row = {"resp": {"host": self.target, "seq": sequence, "size": 72, "rtt": 0.1}}
                yield (json.dumps(row) + "\n").encode(), _RAW_TIME, 100
            summary = {"summary": {"host": self.target, "xmt": 3, "rcv": 3, "loss": 0}}
            yield (json.dumps(summary) + "\n").encode(), "2026-12-21T00:01:01.123+08:00", 100

        def request_stop(self):
            pass

        def finish(self):
            return 0

    monkeypatch.setattr(quick_ping_desktop, "runtime_mode", lambda: quick_ping_desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(quick_ping_native, "runtime_mode", lambda: quick_ping_desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(quick_ping_native, "_spawn_desktop", lambda target, *_: QuickPingChild(target))

    headers = {"x-netconsole-session": "a" * 32}
    base = "/api/v2/integer/"
    target = {"device_id": "11", "address_id": "22"}
    plan = {"quick_ping_targets": [target], "heartbeat_targets": [], "syslog": False, "period_seconds": 3600}

    def open_product(admission):
        return catalog.open_v2_persistent_catalog(
            admission.enrollment, session_token="a" * 32, launch_id=admission.launch_id,
            runtime_admission=admission, live_static_enrollment=admission.live_static_enrollment,
        )

    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    plan_path = base + "unattended/plan"
    with open_product(owned) as app, TestClient(app) as client:
        saved = client.put(plan_path, params=scope, headers=headers, json={
            "plan": plan, "expected_revision": None, "syslog_revision": None,
        })
        assert saved.status_code == 200, saved.text
        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=target).status_code == 200

        started = client.post(base + "unattended/start", params=scope, headers=headers, json={
            **plan, "syslog_revision": None,
        })
        assert started.status_code == 202, started.text
        _wait(lambda: client.get(base + "unattended/status", params=scope, headers=headers).json()
              ["cycle"]["rounds_completed"] == 1)

        active = client.get(plan_path, params=scope, headers=headers)
        assert active.status_code == 200, active.text
        active_view = active.json()
        assert active_view["management"]["state"] == "ACTIVE"
        assert owned.read_resident_plan_intent() is not None
        stale = client.request("DELETE", plan_path, params=scope, headers=headers, json={
            "expected_revision": "0" * 64,
            "action_token": active_view["management"]["action_token"],
        })
        assert stale.status_code == 409, stale.text
        pinned = client.request("DELETE", plan_path, params=scope, headers=headers, json={
            "expected_revision": active_view["revision"],
            "action_token": active_view["management"]["action_token"],
        })
        assert pinned.status_code == 409, pinned.text

        generation = started.json()["cycle"]["generation"]
        stop_responses = []

        def stop_cycle():
            response = client.post(base + "unattended/cycle/stop", params=scope, headers=headers, json={
                "generation": generation,
            })
            stop_responses.append(response)
            return response.status_code == 200

        _wait(stop_cycle)
        stopped_cycle = next(response for response in stop_responses if response.status_code == 200)
        assert stopped_cycle.status_code == 200, stopped_cycle.text
        assert stopped_cycle.json()["cycle"]["state"] == "STOPPED"
        assert owned.read_resident_plan_intent() is None
        stopped = client.get(plan_path, params=scope, headers=headers).json()
        assert stopped["management"]["state"] == "STOPPED"
        stale_token = client.request("DELETE", plan_path, params=scope, headers=headers, json={
            "expected_revision": stopped["revision"],
            "action_token": "0" * 64,
        })
        assert stale_token.status_code == 409, stale_token.text
        deleted = client.request("DELETE", plan_path, params=scope, headers=headers, json={
            "expected_revision": stopped["revision"],
            "action_token": stopped["management"]["action_token"],
        })
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["plan"] is None
        assert deleted.json()["management"]["state"] == "ABSENT"

        tasks = client.get(base + "unattended/tasks", params=scope, headers=headers)
        assert tasks.status_code == 200, tasks.text
        task, = tasks.json()["quick_ping_batch_tasks"]
        assert task["state"] == "COMPLETED" and task["native_outcome"] == "COMPLETED"
        task_id, session_id = task["task_id"], task["session_id"]

    cold = ProductRuntimeAdmission(owned._selection, owned.static_receipt, "b" * 32)
    cold_scope = {"site_id": str(cold.enrollment.site_id), "launch_id": cold.launch_id}
    with open_product(cold) as app, TestClient(app) as client:
        plan_view = client.get(plan_path, params=cold_scope, headers=headers)
        assert plan_view.status_code == 200, plan_view.text
        assert plan_view.json()["plan"] is None
        status = client.get(base + "unattended/status", params=cold_scope, headers=headers)
        assert status.status_code == 200, status.text
        assert status.json()["cycle"]["rounds_started"] == 0
        assert cold.read_resident_plan_intent() is None

        history = client.get(base + "quick-ping/history", params=cold_scope | {
            "task_id": str(task_id), "session_id": str(session_id),
            "prior_launch_id": owned.launch_id,
        }, headers=headers)
        assert history.status_code == 200, history.text
        assert [row["probe_sequence"] for row in history.json()["facts"]] == [0, 1, 2]
        first_receipt = history.json()["facts"][0]["raw_receipt_sha256"]
        raw = client.get(base + f"quick-ping/history/{task_id}/raw", params=cold_scope | {
            "session_id": str(session_id), "probe_sequence": 0,
            "receipt_sha256": first_receipt, "prior_launch_id": owned.launch_id,
        }, headers=headers)
        assert raw.status_code == 200, raw.text
        assert b'"resp"' in raw.content

        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
            row, = db.execute("SELECT state FROM tasks WHERE task_id=?", (int(task_id),)).fetchall()
            assert row == ("COMPLETED",)
