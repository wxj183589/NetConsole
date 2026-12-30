from contextlib import closing
from hashlib import sha256
import sqlite3
from time import time_ns

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend import v2_product_resident_plan_execution_history as execution_history
from netconsole.backend.v2_product_resident_plan_execution_history import (
    ResidentExecutionQueryError,
    list_resident_plan_executions,
    read_latest_resident_plan_execution,
)
from netconsole.backend.v2_product_resident_plan_execution_routes import install_resident_plan_execution_routes
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.core.v2_unattended_plan_contract import AC_MESH_PLAN_FIELD, AC_PLAN_FIELD, OPTICAL_PLAN_FIELD
from netconsole.repositories import v2_ac_mesh_runtime_origins, v2_ac_resource_resident_origins, v2_online_mr_sessions
from netconsole.repositories.v2_parent_child_journal import _journal_schema, _resident_optical_round_schema
from netconsole.repositories.v2_persistent_collection_tasks import (
    _commit_collection_finish,
    _insert_collection_admission,
    _prepare_collection_finish,
    _tasks_history_transaction,
    _tasks_transaction,
    _validate_scope,
    finish_collection_task,
)
from netconsole.repositories.v2_resident_probe_execution import ResidentProbeExecution, record_resident_probe_admission
from test_v2_resident_mixed_syslog_probe_recovery_gap import mixed_probe_site, probe_site  # noqa: F401
from test_v2_persistent_collector_lease import enrolled  # noqa: F401
from test_v2_product_runtime_resident_switch import (  # noqa: F401
    _close_observed_switch_launch,
    _ground_requests,
    _receive_resident_syslog,
    _wait,
    cold_switch_launch,  # noqa: F401
    enrolled_fit_ap,
    ordinary,
    saved_switch_ac_runtime,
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
        _wait(lambda: request("GET", "/status").json(), lambda body: body["cycle"]["rounds_completed"] == 1)
        replacement = cold.read_resident_plan_intent()
        plan = request("GET", "/plan").json()
        paused = _wait(lambda: request("POST", "/plan/pause", json={
            "expected_revision": plan["revision"], "action_token": plan["management"]["action_token"],
        }), lambda response: response.status_code == 200)
        assert paused.json()["management"]["state"] == "PAUSED"
        latest_before_delete = read_latest_resident_plan_execution(cold, plan_generation=1)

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
    assert read_latest_resident_plan_execution(third, plan_generation=1) == latest_before_delete == recent
    assert read_latest_resident_plan_execution(third, plan_generation=2) is None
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


def test_latest_mixed_switch_round_includes_original_ac_members(saved_switch_ac_runtime):  # noqa: F811
    fixture, guard, owners, payload, _, _, _ = saved_switch_ac_runtime
    _close_observed_switch_launch(fixture, guard, owners, payload)
    cold = ProductRuntimeAdmission(fixture.runtime._selection, fixture.runtime.static_receipt, "e" * 32)
    latest = read_latest_resident_plan_execution(cold, plan_generation=1)
    assert latest == list_resident_plan_executions(cold, plan_generation=1)["items"][0]
    assert latest["source"] == "SWITCH" and latest["state"] == "COMPLETED"
    assert sorted(task["operation"] for task in latest["tasks"]) == [
        "AC_FIT_AP_RESOURCES", "AC_FIT_AP_RESOURCES", "SWITCH_LLDP", "SWITCH_PORT_INVENTORY",
    ]
    assert int(latest["completed_at_ns"]) == max(int(task["completed_at_ns"]) for task in latest["tasks"])


def test_latest_probe_ignores_unconfirmed_windows_and_orphan_history(resident_probe_plan, monkeypatch):  # noqa: F811
    owner, execution, identity = resident_probe_plan
    assert read_latest_resident_plan_execution(owner, plan_generation=1) is None
    initial, _ = admit_resident_probes(owner, execution, identity)
    with owner.hold_site() as (site, _, __), site.transaction_guard():
        def complete(round_number):
            values = _validate_scope(site, "QUICK_PING", None, *identity.values(), 11, 22, "BACKUP")
            with _tasks_transaction(site) as db:
                item = _insert_collection_admission(db, values, "QUICK_PING", "BACKUP", time_ns())
                if round_number is not None:
                    record_resident_probe_admission(db, ResidentProbeExecution(execution.intent, round_number), item)
            finish_collection_task(site, item, outcome="CANCELLED", error_code="STOPPED_BEFORE_DISPATCH")
            return item

        later, orphan = complete(6), complete(8)
        complete(None)  # Ordinary collection is outside the resident activation.
        with closing(sqlite3.connect(site.directory / "history.sqlite3")) as db, db:
            db.execute("DELETE FROM collection_history_index WHERE task_id=?", (orphan.task_id,))
        with _tasks_history_transaction(site) as db:
            args = _validate_scope(site, "QUICK_PING", None, *identity.values(), 11, 22, "BACKUP")
            for round_number in range(9, 1009):
                old = _insert_collection_admission(db, args, "QUICK_PING", "BACKUP", 1)
                record_resident_probe_admission(db, ResidentProbeExecution(execution.intent, round_number), old)
                finish = _prepare_collection_finish(site, old, outcome="CANCELLED", observed_at_ns=2)
                _commit_collection_finish(db, site, old, **finish)
            db.execute("""DELETE FROM history_db.collection_history_index WHERE task_id IN (
                SELECT task_id FROM resident_probe_executions WHERE round_number>=509)""")
    reopened = ProductRuntimeAdmission(owner._selection, owner.static_receipt, "e" * 32)
    visited = []
    verify = execution_history._verified_completion

    def count_verification(*args):
        visited.append(args[-3:-1])
        return verify(*args)

    monkeypatch.setattr(execution_history, "_verified_completion", count_verification)
    latest = read_latest_resident_plan_execution(reopened, plan_generation=1)
    assert latest["source"] == "QUICK_PING" and latest["round_number"] == 6 and latest["state"] == "CANCELLED"
    assert latest["tasks"][0]["task_id"] == str(later.task_id)
    assert latest["tasks"][0]["session_id"] == str(later.session_id)
    assert visited == [("QUICK_PING", 6)]
    with reopened.hold_site() as (site, _, __), site.transaction_guard():
        with closing(sqlite3.connect(site.directory / "history.sqlite3")) as db, db:
            db.execute("DELETE FROM collection_history_index WHERE task_id IN (?,?)", (initial.task_id, later.task_id))
            db.execute("DELETE FROM collection_history_index WHERE observed_at_ns=2")
    assert read_latest_resident_plan_execution(reopened, plan_generation=1) is None


@pytest.mark.parametrize("source", ("AC_FIT_AP_RESOURCES", "AC_MESH_LINK", "FIT_AP_OPTICAL", "MR_MESH_LINK"))
def test_completion_ranking_uses_native_origin_group_schemas(resident_probe_plan, source):  # noqa: F811
    runtime, execution, identity = resident_probe_plan
    launch, cycle, batch = runtime.launch_id, "a" * 32, "b" * 32
    source_id, generation_id = identity.values()
    owner = {"action": "ACTIVE", "launch_id": launch, "sequence": execution.intent.sequence,
             "source_id": source_id, "generation_id": generation_id, "ac_mesh_cycle_id": cycle,
             "optical_cycle_id": cycle, "mr_cycle": {"cycle_id": cycle},
             "plan": {AC_PLAN_FIELD: [1], AC_MESH_PLAN_FIELD: [1], OPTICAL_PLAN_FIELD: [1]}}
    activation = sha256(execution_history._canonical(owner)).hexdigest()
    with runtime.hold_site() as (site, _, __), _tasks_history_transaction(site) as db:
        args = _validate_scope(site, source, None, source_id, generation_id, 11, 22, "BACKUP")
        admitted = _insert_collection_admission(db, args, source, "BACKUP", 1)
        task, session = admitted.task_id, admitted.session_id
        finish = _prepare_collection_finish(site, admitted, outcome="CANCELLED", observed_at_ns=2)
        _commit_collection_finish(db, site, admitted, **finish)
        if source == "AC_FIT_AP_RESOURCES":
            v2_ac_resource_resident_origins._origin_schema(db, create=True)
            db.execute("INSERT INTO ac_resource_resident_origins VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
                task, session, launch, owner["sequence"], activation, "f" * 64, batch, 11, 22, "BACKUP", "127.0.0.1",
            ))
            key = task
        elif source == "AC_MESH_LINK":
            ac_mesh = v2_ac_mesh_runtime_origins
            ac_mesh._origin_schema(db, create=True)
            ac_mesh._exact_origin_table(db, ac_mesh._RESIDENT_TABLE, ac_mesh._RESIDENT_DDL, create=True)
            db.execute("INSERT INTO ac_mesh_runtime_origins VALUES (?,?,?,?,?)", (task, session, launch, "f" * 64, "e" * 64))
            db.execute("INSERT INTO ac_mesh_resident_rounds VALUES (?,?,?,?)", (task, cycle, "127.0.0.1", "b" * 64))
            key = task
        elif source == "MR_MESH_LINK":
            v2_online_mr_sessions._require_schema(db)
            db.execute(v2_online_mr_sessions._GROUP_DDL)
            online, = db.execute("""INSERT INTO mr_online_sessions(launch_id,device_id,address_id,role,address,
                period_seconds,state,created_at_ns) VALUES (?,11,22,'BACKUP','127.0.0.1',20,'RUNNING',1)
                RETURNING online_session_id""", (launch,)).fetchone()
            db.execute("INSERT INTO mr_online_cycle_members VALUES (?,?,1,?)", (launch, cycle, online))
            db.execute("INSERT INTO mr_online_session_rounds VALUES (?,1,?,?,1)", (online, task, session))
            key = 1
        else:
            _journal_schema(db, create=True)
            _resident_optical_round_schema(db, create=True)
            parent = db.execute("INSERT INTO tasks(state) VALUES ('CANCELLED')").lastrowid
            db.execute("""INSERT INTO parent_task_journals(parent_task_id,site_id,operation,idempotency_key,
                request_sha256,scope_json,scope_snapshot_id,static_revision,address_role,revision,cancel_intent,
                aggregate_state,created_at_ns) VALUES (?,?,'FIT_AP_OPTICAL_PARENT',?,?,'{}',?,?,'BACKUP',1,1,'CANCELLED',1)""",
                (parent, site.site_id, batch, "f" * 64, "e" * 64, "b" * 64))
            db.execute("INSERT INTO resident_optical_cycles VALUES (?,?,?,?,?,1)", (cycle, launch, activation, source_id, generation_id))
            db.execute("INSERT INTO resident_optical_rounds VALUES (?,1,?,?,?,?,?)", (cycle, launch, activation, source_id, generation_id, parent))
            ref = "d" * 64
            db.execute("""INSERT INTO parent_child_journals(parent_task_id,child_ref,scope_snapshot_id,child_kind,
                scope_target_id,target_id,address_id,address_role,state,latest_attempt,outcome)
                VALUES (?,?,?,'FIT_AP_OPTICAL',11,11,22,'BACKUP','CANCELLED',1,'CANCELLED')""", (parent, ref, "e" * 64))
            db.execute("""INSERT INTO parent_child_attempts(parent_task_id,child_ref,attempt_number,owner_task_id,
                owner_session_id,source_id,generation_id,state,outcome,started_at_ns,completed_at_ns)
                VALUES (?,?,1,?,?,?,?,'CANCELLED','CANCELLED',1,2)""", (parent, ref, task, session, source_id, generation_id))
            key = 1
        selection = execution_history._completion_origins(db, owner, source)
        ranked = execution_history._ranked_completions(db, selection, site.site_id, 0)
        assert ranked.fetchall() == [(key, 2)]


def test_latest_verified_probe_requires_original_completion_and_window_evidence(mixed_probe_site):  # noqa: F811
    owner = mixed_probe_site.original
    reopened = ProductRuntimeAdmission(owner._selection, owner.static_receipt, "e" * 32)
    with owner.hold_site() as (site, _, __), site.transaction_guard():
        quick_ping = next(task for op, task, _, _ in mixed_probe_site.initial_tasks if op == "QUICK_PING")
        with closing(sqlite3.connect(site.directory / "tasks.sqlite3")) as tasks, tasks:
            boundary, = tasks.execute("SELECT MAX(completed_at_ns) FROM collection_admissions").fetchone()
            tasks.execute("UPDATE collection_admissions SET completed_at_ns=? WHERE task_id=?", (boundary + 1, quick_ping))
        with closing(sqlite3.connect(site.directory / "history.sqlite3")) as history, history:
            history.execute("UPDATE collection_history_index SET observed_at_ns=? WHERE task_id=?", (boundary + 1, quick_ping))
    latest = read_latest_resident_plan_execution(reopened, plan_generation=1)
    assert (latest["source"], latest["state"], latest["tasks"][0]["task_id"]) == ("QUICK_PING", "COMPLETED", str(quick_ping))
    with owner.hold_site() as (site, _, __), site.transaction_guard():
        with closing(sqlite3.connect(site.directory / "history.sqlite3")) as history, history:
            history.execute("DELETE FROM quick_ping_completion_evidence WHERE task_id=?", (quick_ping,))
    assert read_latest_resident_plan_execution(reopened, plan_generation=1)["source"] in {"HEARTBEAT", "SYSLOG"}
    with owner.hold_site() as (site, _, __), site.transaction_guard():
        heartbeat = next(task for op, task, _, _ in mixed_probe_site.initial_tasks if op == "HEARTBEAT")
        with closing(sqlite3.connect(site.directory / "tasks.sqlite3")) as tasks, tasks:
            tasks.execute("UPDATE collection_admissions SET completed_at_ns=? WHERE task_id=?", (boundary + 2, heartbeat))
        with closing(sqlite3.connect(site.directory / "history.sqlite3")) as history, history:
            history.execute("UPDATE collection_history_index SET observed_at_ns=? WHERE task_id=?", (boundary + 2, heartbeat))
    latest = read_latest_resident_plan_execution(reopened, plan_generation=1)
    assert (latest["source"], latest["state"], latest["tasks"][0]["task_id"]) == ("HEARTBEAT", "PARTIAL", str(heartbeat))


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
        assert read_latest_resident_plan_execution(cold) == first["items"][0]
    else:
        task, = row["tasks"]
        assert task["run_id"] == row["run_id"] and len(task["history"]["raw_receipt_sha256"]) == 64
        with closing(fixture.site._open("history")) as db:
            assert db.execute("SELECT task_id,session_id FROM collection_history_index WHERE operation='SYSLOG'").fetchall() == [
                (int(task["task_id"]), int(task["session_id"])),
            ]
        assert read_latest_resident_plan_execution(cold) == row
        tie = int(first["items"][0]["completed_at_ns"])
        with closing(sqlite3.connect(fixture.site.directory / "tasks.sqlite3")) as tasks, tasks:
            tasks.execute("UPDATE collection_admissions SET completed_at_ns=? WHERE task_id=?", (tie, task["task_id"]))
        with closing(sqlite3.connect(fixture.site.directory / "history.sqlite3")) as history, history:
            history.execute("UPDATE collection_history_index SET observed_at_ns=? WHERE task_id=?", (tie, task["task_id"]))
        assert read_latest_resident_plan_execution(cold) == first["items"][0]
