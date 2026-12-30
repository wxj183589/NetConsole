from contextlib import closing
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.v2_product_resident_plan_execution_history import (
    ResidentExecutionQueryError,
    list_resident_plan_executions,
)
from netconsole.backend.v2_product_resident_plan_execution_routes import install_resident_plan_execution_routes
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from test_v2_persistent_collector_lease import enrolled  # noqa: F401
from test_v2_product_runtime_resident_switch import (  # noqa: F401
    _close_observed_switch_launch,
    _ground_requests,
    _receive_resident_syslog,
    _wait,
    cold_switch_launch,  # noqa: F401
    enrolled_fit_ap,
    ordinary,
    saved_switch_runtime,
    saved_switch_syslog_runtime,
    switch_runtime,
)
from test_v2_resident_probe_execution import admit_resident_probes, resident_probe_plan  # noqa: F401


def test_switch_history_pages_original_tasks_across_cold_activation_and_static_deletion(
    saved_switch_runtime, cold_switch_launch,  # noqa: F811
):
    fixture, guard, owners, payload, _ = saved_switch_runtime
    original = _close_observed_switch_launch(fixture, guard, owners, payload)
    cold, cold_owners = cold_switch_launch()
    with _ground_requests(cold, guard, owners=cold_owners) as (_, request):
        status = _wait(lambda: request("GET", "/status").json(),
                       lambda body: body["cycle"]["rounds_completed"] == 1)
        replacement = cold.read_resident_plan_intent()
        stopped = _wait(lambda: request("POST", "/cycle/stop", json={"generation": status["cycle"]["generation"]}),
                        lambda response: response.status_code == 200)
        assert stopped.json()["aggregate_reserved_owners"] == []

    # This isolated Static fixture mimics the removal of a saved plan. Its
    # independently admitted Task, Session, History and CONTROL journals remain.
    with closing(sqlite3.connect(fixture.site.directory / "static.sqlite3")) as db, db:
        db.execute("DELETE FROM unattended_plan_switch_targets")
        db.execute("DELETE FROM unattended_plan_options")
    third = ProductRuntimeAdmission(cold._selection, cold.static_receipt, "e" * 32)
    first_page = list_resident_plan_executions(third, plan_generation=1, limit=1)
    assert first_page["launch_id"] == third.launch_id and first_page["next_cursor"] is not None
    second_page = list_resident_plan_executions(third, plan_generation=1, limit=1, cursor=first_page["next_cursor"])
    assert second_page["next_cursor"] is None
    recent, = first_page["items"]
    prior, = second_page["items"]
    assert (prior["origin_launch_id"], recent["origin_launch_id"]) == (original.launch_id, replacement.launch_id)
    assert (prior["round_number"], recent["round_number"]) == (1, 1)
    assert prior["execution_key"] != recent["execution_key"]
    assert prior["state"] == recent["state"] == "COMPLETED"
    assert {task["task_id"] for task in prior["tasks"]}.isdisjoint(task["task_id"] for task in recent["tasks"])
    assert {task["session_id"] for task in prior["tasks"]}.isdisjoint(task["session_id"] for task in recent["tasks"])
    assert len(prior["tasks"]) == len(recent["tasks"]) == 2
    for task in prior["tasks"] + recent["tasks"]:
        assert task["outcome"] == "OBSERVED" and len(task["history"]["raw_receipt_sha256"]) == 64
        assert int(task["admitted_at_ns"]) <= int(task["started_at_ns"]) <= int(task["completed_at_ns"])
    with pytest.raises(ResidentExecutionQueryError, match="scope"):
        list_resident_plan_executions(third, cursor=first_page["next_cursor"])
    malformed = first_page["next_cursor"].replace(".", "-", 1)
    with pytest.raises(ResidentExecutionQueryError, match="invalid"):
        list_resident_plan_executions(third, plan_generation=1, cursor=malformed)
    assert list_resident_plan_executions(third, plan_generation=2)["items"] == []

    with closing(sqlite3.connect(fixture.site.directory / "history.sqlite3")) as db, db:
        db.execute("UPDATE collection_history_index SET fact_count=fact_count+1 WHERE task_id=?",
                   (int(prior["tasks"][0]["task_id"]),))
    with pytest.raises(PermissionError, match="History differs"):
        list_resident_plan_executions(third, plan_generation=1, cursor=first_page["next_cursor"])


def test_probe_history_reopens_with_original_ids(resident_probe_plan):  # noqa: F811
    owner, execution, identity = resident_probe_plan
    unindexed = list_resident_plan_executions(owner)
    assert unindexed["items"] == [] and unindexed["unindexed_sources"] == ["HEARTBEAT", "QUICK_PING"]
    ping, heartbeat = admit_resident_probes(owner, execution, identity)
    reopened = ProductRuntimeAdmission(owner._selection, owner.static_receipt, "e" * 32)
    with pytest.raises(PermissionError, match="activation changed"):
        execution.require_current(reopened)
    cold = list_resident_plan_executions(reopened, limit=1)
    assert cold["launch_id"] == reopened.launch_id and cold["unindexed_sources"] == []
    second = list_resident_plan_executions(reopened, cursor=cold["next_cursor"])
    for item, origin in zip(cold["items"] + second["items"], (ping, heartbeat), strict=True):
        assert item["origin_launch_id"] == owner.launch_id
        assert item["round_number"] == 7
        assert item["state"] == ("UNCONFIRMED" if origin.operation == "HEARTBEAT" else "CANCELLED")
        assert item["started_at_ns"] is None
        task, = item["tasks"]
        assert (task["task_id"], task["session_id"], task["operation"]) == (
            str(origin.task_id), str(origin.session_id), origin.operation,
        )
        assert task["failure_reason"] == "STOPPED_BEFORE_DISPATCH"


def test_execution_route_requires_desktop_session_and_exact_query(resident_probe_plan):  # noqa: F811
    owner, execution, identity = resident_probe_plan
    ping, _ = admit_resident_probes(owner, execution, identity)
    reopened = ProductRuntimeAdmission(owner._selection, owner.static_receipt, "e" * 32)
    app = FastAPI()

    @app.middleware("http")
    async def desktop_session(request, call_next):
        request.state.desktop_session_authenticated = request.headers.get("x-fixture-session") == "valid"
        return await call_next(request)

    install_resident_plan_execution_routes(app, reopened, lease_active=lambda: True)
    query = {"site_id": str(reopened.enrollment.site_id), "launch_id": reopened.launch_id, "plan_generation": "1", "limit": "1"}
    path = "/api/v2/integer/unattended/plan/executions"
    headers = {"x-fixture-session": "valid"}
    with TestClient(app) as client:
        assert client.get(path, params=query).status_code == 401
        for field, value, status in (
            ("site_id", "99", 409), ("launch_id", owner.launch_id, 409), ("limit", "51", 400),
            ("plan_generation", "01", 400), ("cursor", "v1-not-canonical", 400), ("x", "unexpected", 400),
        ):
            response = client.get(path, params=query | {field: value}, headers=headers)
            assert (response.status_code, response.headers["Cache-Control"]) == (status, "no-store")
        duplicate = list(query.items()) + [("site_id", query["site_id"])]
        assert client.get(path, params=duplicate, headers=headers).status_code == 400
        response = client.get(path, params=query, headers=headers)
        assert (response.status_code, response.headers["Cache-Control"]) == (200, "no-store")
        body = response.json()
        assert body["launch_id"] == reopened.launch_id and body["items"][0]["origin_launch_id"] == owner.launch_id
        assert body["items"][0]["tasks"][0]["task_id"] == str(ping.task_id)
        assert body["next_cursor"] is not None


@pytest.mark.parametrize("saved_switch_syslog_runtime", (False,), indirect=True)
@pytest.mark.parametrize("empty", (False, True))
def test_syslog_history_uses_exact_original_segment_or_closed_empty_run(saved_switch_syslog_runtime, empty):  # noqa: F811
    fixture, guard, owners, payload, config, _, __ = saved_switch_syslog_runtime
    with _ground_requests(fixture.runtime, guard, owners=owners) as (app, request):
        started = request("POST", "/start", json=payload)
        assert started.status_code == 202, started.text
        _wait(lambda: request("GET", "/status").json()["cycle"], lambda status: status["rounds_completed"] == 1)
        if not empty:
            _receive_resident_syslog(request, config, b"<34>Dec 30 12:00:00 resident execution history")
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")

    original = fixture.runtime.read_resident_plan_intent()
    cold = ProductRuntimeAdmission(fixture.runtime._selection, fixture.runtime.static_receipt, "e" * 32)
    first = list_resident_plan_executions(cold, limit=1)
    assert first["items"][0]["source"] == "SWITCH"
    second = list_resident_plan_executions(cold, limit=1, cursor=first["next_cursor"])
    assert second["next_cursor"] is None
    row, = second["items"]
    assert (row["source"], row["run_id"], row["origin_launch_id"], row["state"]) == (
        "SYSLOG", str(original.switch_syslog_run_id), original.launch_id, "COMPLETED",
    )
    if empty:
        assert row["tasks"] == []
    else:
        task, = row["tasks"]
        assert task["run_id"] == row["run_id"] and len(task["history"]["raw_receipt_sha256"]) == 64
        with closing(fixture.site._open("history")) as db:
            assert db.execute("SELECT task_id,session_id FROM collection_history_index WHERE operation='SYSLOG'").fetchall() == [
                (int(task["task_id"]), int(task["session_id"])),
            ]
