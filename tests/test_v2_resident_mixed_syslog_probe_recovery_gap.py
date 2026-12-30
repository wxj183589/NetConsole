"""Cold admission must account for every owner in a saved mixed plan."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import socket
import sqlite3
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as heartbeat_desktop
from netconsole.application.rail_transit import v2_persistent_quick_ping_facts as qp_facts
from netconsole.application.rail_transit import v2_persistent_quick_ping_native as qp_native
from netconsole.application.rail_transit import v2_persistent_quick_ping_raw as qp_raw
from netconsole.application.rail_transit import v2_persistent_quick_ping_raw_provision as qp_provision
from netconsole.application.rail_transit import v2_persistent_quick_ping_runner as qp_runner
from netconsole.backend import electron_integer_quick_ping as quick_ping_desktop
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend.v2_product_local_source import hold_profile
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.backend.v2_product_runtime_heartbeat_recovery import require_retired_resident_heartbeat_terminal
from netconsole.backend.v2_product_runtime_quick_ping_recovery import require_retired_resident_quick_ping_terminal
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from test_v2_config_snapshot_cold_recovery import _write_closed_launch_fixture
from test_v2_ground_switch_launch import _wait
from test_v2_persistent_collector_lease import _RAW_TIME
from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes
from test_v2_product_runtime_heartbeat import _Child, _STAMP
from test_v2_product_runtime_syslog import (
    _port, _use_synthetic_resident_plan_files, evidence, history, pair, raw,
    resident_plan, runtime_site_fixture, segment, syslog_runtime_history,
)

pytest_plugins = ("test_v2_product_runtime_heartbeat",)


@pytest.fixture
def probe_site(monkeypatch, tmp_path, enrolled):
    original, directory, _, pin, protected = runtime_site_fixture(
        monkeypatch, tmp_path, enrolled, writable_receipt=True, extra_devices=True,
    )
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment, qp_facts, qp_raw, qp_runner, qp_provision):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence, resident_plan, qp_raw, qp_provision):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    for module in (resident_plan, evidence, syslog_runtime_history):
        monkeypatch.setattr(module, "_protected_profile", protected)
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *args, **kwargs:
                        pair._publish_approved_empty_pair(*args, **kwargs,
                                                          write_and_flush=lambda path, data: path.write_bytes(data)))
    _use_synthetic_resident_plan_files(monkeypatch)
    dispatched = []

    class QuickChild:
        def __init__(self, target):
            self.target = target

        def records(self):
            dispatched.append(("QUICK_PING", self.target))
            for sequence in range(3):
                response = {"host": self.target, "seq": sequence, "size": 72, "rtt": 0.1}
                yield (json.dumps({"resp": response}) + "\n").encode(), _RAW_TIME, 100
            summary = {"host": self.target, "xmt": 3, "rcv": 3, "loss": 0}
            yield (json.dumps({"summary": summary}) + "\n").encode(), "2026-12-21T00:01:01.123+08:00", 100

        def request_stop(self):
            pass

        def finish(self):
            return 0

    def fping(**kwargs):
        dispatched.append(("HEARTBEAT", kwargs["target"]))
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](
            json.dumps({"resp": {"host": kwargs["target"], "seq": 1, "rtt": 4.25}}).encode(),
            _STAMP, kwargs["timeout_ms"],
        )
        return iter(())

    monkeypatch.setattr(quick_ping_desktop, "runtime_mode", lambda: quick_ping_desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(qp_native, "runtime_mode", lambda: quick_ping_desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(qp_native, "_spawn_desktop", lambda target, *_: QuickChild(target))
    monkeypatch.setattr(heartbeat_desktop, "run_fping_v5_json", fping)

    @contextmanager
    def open_product(owner):
        with catalog.open_v2_persistent_catalog(
            owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
            runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
        ) as app, TestClient(app) as client:
            def call(method, route, **kwargs):
                return client.request(method, "/api/v2/integer/" + route, params={
                    "site_id": str(owner.enrollment.site_id), "launch_id": owner.launch_id,
                }, headers={"x-netconsole-session": "a" * 32}, **kwargs)

            yield app, call

    def probe_tasks():
        with closing(sqlite3.connect(directory / "tasks.sqlite3")) as db:
            return db.execute(
                """SELECT a.operation, a.task_id, a.session_id, t.state
                   FROM collection_admissions a JOIN tasks t USING(task_id) JOIN sessions s USING(task_id,session_id)
                   WHERE a.operation IN ('QUICK_PING', 'HEARTBEAT') ORDER BY a.task_id""",
            ).fetchall()

    def probe_evidence():
        with closing(sqlite3.connect(directory / "static.sqlite3")) as static:
            addresses = static.execute(
                "SELECT device_id, address_id, role, address FROM management_addresses ORDER BY address_id",
            ).fetchall()
        with closing(sqlite3.connect(directory / "dynamic.sqlite3")) as dynamic:
            current = dynamic.execute(
                "SELECT device_id, address_id, role, run_id, outcome, receipt_sha256 FROM heartbeat_current ORDER BY address_id",
            ).fetchall()
        with closing(sqlite3.connect(directory / "history.sqlite3")) as db:
            quick_ping = db.execute(
                "SELECT task_id, session_id, probe_sequence, receipt_sha256 FROM quick_ping_facts ORDER BY session_id, probe_sequence",
            ).fetchall()
            heartbeat = db.execute(
                "SELECT run_id, sequence, receipt_sha256 FROM heartbeat_facts ORDER BY run_id, sequence",
            ).fetchall()
        raw_root = directory / "raw"
        raw_hashes = {path.relative_to(raw_root): sha256(path.read_bytes()).hexdigest()
                      for path in raw_root.rglob("*") if path.is_file()}
        return SimpleNamespace(addresses=addresses, current=current, quick_ping=quick_ping,
                               heartbeat=heartbeat, raw_hashes=raw_hashes)

    def probe_origins():
        with closing(sqlite3.connect(directory / "tasks.sqlite3")) as db:
            return db.execute(
                """SELECT operation,task_id,session_id,launch_id,activation_sequence,activation_sha256,round_number
                   FROM resident_probe_executions ORDER BY task_id""",
            ).fetchall()

    return SimpleNamespace(original=original, open_product=open_product, dispatched=dispatched,
                           probe_tasks=probe_tasks, probe_evidence=probe_evidence, probe_origins=probe_origins,
                           directory=directory)


@pytest.fixture
def mixed_probe_site(probe_site):
    original, directory, open_product, dispatched = (probe_site.original, probe_site.directory,
                                                    probe_site.open_product, probe_site.dispatched)
    probe_tasks, probe_evidence = probe_site.probe_tasks, probe_site.probe_evidence
    selected = {"device_id": "11", "address_id": "22"}
    plan = {"quick_ping_targets": [selected], "heartbeat_targets": [
        {"device_id": "33", "address_id": "23"}, {"device_id": "44", "address_id": "24"},
    ], "syslog": True, "period_seconds": 3600}
    config = SyslogListenerConfig("127.0.0.1", _port(), False, True)
    message = b"<34>Dec 22 12:00:00 host original-closed-mixed-run"
    with open_product(original) as (app, call):
        assert call("POST", "runtime/local-source", json=selected).status_code == 200
        saved_listener = call("GET", "syslog/config").json()["saved_listener"]
        listener = call("PUT", "syslog/config", json={
            **config.as_settings(), "expected_revision": saved_listener["revision"],
        })
        assert listener.status_code == 200, listener.text
        revision = listener.json()["saved_listener"]["revision"]
        saved = call("PUT", "unattended/plan", json={"plan": plan, "expected_revision": None, "syslog_revision": revision})
        assert saved.status_code == 200, saved.text
        started = call("POST", "unattended/start", json=plan | {"syslog_revision": revision})
        assert started.status_code == 202, started.text
        active = original.read_resident_plan_intent()
        assert active.action == "ACTIVE" and active.switch_syslog_run_id is not None
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.sendto(message, (config.address, config.port))
        _wait(lambda: call("GET", "syslog/status").json(),
              lambda state: state["traffic"]["UDP"]["raw_confirmed_records"] == 1)
        _wait(lambda: call("GET", "unattended/status").json()["cycle"], lambda cycle: cycle["rounds_completed"] == 1)
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")
    assert_synthetic_syslog_raw_hashes(directory, [message], expected_runs=1)
    initial_dispatch = tuple(dispatched)
    initial_tasks = probe_tasks()
    assert len(initial_dispatch) == 3
    assert len([row for row in initial_tasks if row[3] == "COMPLETED"]) == 3, initial_tasks
    origins = probe_site.probe_origins()
    assert {(row[0], row[1], row[2]) for row in origins} == {row[:3] for row in initial_tasks}
    assert {row[3:] for row in origins} == {(active.launch_id, active.sequence, active.record_sha256, 1)}
    original_evidence = probe_evidence()
    assert {(row[0], row[1]) for row in original_evidence.current if row[4] == "REPLY"} == {(33, 23), (44, 24)}
    assert len(original_evidence.quick_ping) == 3 and len(original_evidence.heartbeat) == 2

    def verify_raw_and_facts(*, renewed=False):
        current = probe_evidence()
        assert current.addresses == original_evidence.addresses
        assert all(current.raw_hashes.get(path) == digest for path, digest in original_evidence.raw_hashes.items())
        assert all(row in current.quick_ping for row in original_evidence.quick_ping)
        assert all(row in current.heartbeat for row in original_evidence.heartbeat)
        if not renewed:
            assert current.current == original_evidence.current
        return current

    def remove_index(operation):
        _, task, session, _ = next(row for row in initial_tasks if (row[0], row[3]) == (operation, "COMPLETED"))
        with closing(sqlite3.connect(directory / "history.sqlite3")) as db, db:
            assert db.execute("DELETE FROM collection_history_index WHERE task_id=? AND session_id=?",
                              (task, session)).rowcount == 1
        return task, session

    def verify_missing_index(cold, operation, task, session, *, verify_terminal):
        with closing(sqlite3.connect(directory / "history.sqlite3")) as db:
            assert db.execute("SELECT count(*) FROM collection_history_index WHERE task_id=? AND session_id=?",
                              (task, session)).fetchone() == (0,)
        if verify_terminal:
            terminal = (require_retired_resident_quick_ping_terminal if operation == "QUICK_PING"
                        else require_retired_resident_heartbeat_terminal)
            owner = {"launch_id": active.launch_id, "source_id": active.source_id, "generation_id": active.generation_id,
                     "plan": active.plan}
            with (cold.hold_site() as (site, root, _), hold_profile(cold) as (control, _, _, _),
                  pytest.raises(PermissionError, match="terminal History record")):
                terminal(cold, site, root, control, owner, admitted_from_ns=1, allow_unadmitted=True)

    return SimpleNamespace(
        original=original, active=active, open_product=open_product, initial_dispatch=initial_dispatch,
        initial_tasks=initial_tasks, probe_tasks=probe_tasks, dispatched=dispatched,
        remove_index=remove_index, verify_missing_index=verify_missing_index, verify_raw_and_facts=verify_raw_and_facts,
    )


@pytest.mark.parametrize("operation", ["QUICK_PING", "HEARTBEAT"])
@pytest.mark.parametrize("launch_closed", [True, False], ids=["closed-writer", "interrupted-writer"])
def test_missing_mixed_probe_history_blocks_two_cold_launches(mixed_probe_site, operation, launch_closed):
    fixture = mixed_probe_site
    original = fixture.original
    missing_task, missing_session = fixture.remove_index(operation)

    predecessor = original
    seen = []
    for index, launch in enumerate(("e" * 32, "f" * 32)):
        if launch_closed:
            _write_closed_launch_fixture(predecessor, predecessor.launch_id)
        recovery = {} if launch_closed else {"recovered_writer_launch_id": predecessor.launch_id}
        cold = ProductRuntimeAdmission(original._selection, original._receipt, launch, **recovery)
        fixture.verify_missing_index(cold, operation, missing_task, missing_session,
                                     verify_terminal=index == 0 and not launch_closed)
        with fixture.open_product(cold) as (app, call):
            observed = cold.read_resident_plan_intent()
            if observed is not None and observed.launch_id == launch and observed.action == "ACTIVE":
                _wait(lambda: call("GET", "unattended/status").json()["cycle"],
                      lambda cycle: cycle["rounds_completed"] == 1 or cycle["state"] == "FAILED")
            current_tasks = fixture.probe_tasks()
            seen.append((launch, observed.launch_id if observed else None,
                         len(fixture.dispatched) - len(fixture.initial_dispatch),
                         len(current_tasks) - len(fixture.initial_tasks)))
            assert all(row in current_tasks for row in fixture.initial_tasks)
            _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")
        predecessor = cold

    assert seen == [(launch, original.launch_id, 0, 0) for launch in ("e" * 32, "f" * 32)], (
        operation, (missing_task, missing_session), seen,
    )
    fixture.verify_raw_and_facts()


@pytest.mark.parametrize("operation", ["QUICK_PING", "HEARTBEAT"])
def test_missing_mixed_probe_history_keeps_cold_stop_pending(mixed_probe_site, operation):
    fixture = mixed_probe_site
    original, active = fixture.original, fixture.active
    task, session = fixture.remove_index(operation)
    _write_closed_launch_fixture(original, original.launch_id)
    cold = ProductRuntimeAdmission(original._selection, original._receipt, "e" * 32)
    fixture.verify_missing_index(cold, operation, task, session, verify_terminal=False)
    stopped = cold.append_resident_plan_event(
        "STOP_REQUESTED", plan=active.plan, syslog_revision=active.syslog_revision,
        source_id=active.source_id, generation_id=active.generation_id, prior=active,
    )
    with fixture.open_product(cold) as (_, call):
        result = _wait(lambda: call("POST", "unattended/stop"),
                       lambda response: response.json()["state"] in {"DRAIN_PENDING", "DRAINED"})
        observed = (result.status_code, result.json()["state"], cold.read_resident_plan_intent())
    assert tuple(fixture.dispatched) == fixture.initial_dispatch
    assert fixture.probe_tasks() == fixture.initial_tasks
    fixture.verify_raw_and_facts()
    assert observed == (202, "DRAIN_PENDING", stopped), (operation, task, session, observed)


@pytest.mark.parametrize("launch_closed", [True, False], ids=["closed-writer", "interrupted-writer"])
def test_complete_mixed_probe_history_allows_cold_resume(mixed_probe_site, launch_closed):
    fixture = mixed_probe_site
    original = fixture.original
    if launch_closed:
        _write_closed_launch_fixture(original, original.launch_id)
    recovery = {} if launch_closed else {"recovered_writer_launch_id": original.launch_id}
    cold = ProductRuntimeAdmission(original._selection, original._receipt, "e" * 32, **recovery)
    with fixture.open_product(cold) as (app, call):
        active = cold.read_resident_plan_intent()
        assert (active.action, active.launch_id) == ("ACTIVE", cold.launch_id)
        _wait(lambda: call("GET", "unattended/status").json()["cycle"], lambda cycle: cycle["rounds_completed"] == 1)
        assert len(fixture.dispatched) == len(fixture.initial_dispatch) * 2
        assert len(fixture.probe_tasks()) == len(fixture.initial_tasks) * 2
        executions = call("GET", "unattended/plan/executions")
        assert executions.status_code == 200, executions.text
        assert executions.json()["unindexed_sources"] == []
        probes = [item for item in executions.json()["items"] if item["source"] in {"QUICK_PING", "HEARTBEAT"}]
        assert {(item["origin_launch_id"], item["activation_sequence"], item["round_number"]) for item in probes} == {
            (fixture.active.launch_id, str(fixture.active.sequence), 1),
            (active.launch_id, str(active.sequence), 1),
        }
        prior = {(task["operation"], int(task["task_id"]), int(task["session_id"]))
                 for item in probes if item["origin_launch_id"] == original.launch_id for task in item["tasks"]}
        assert prior == {row[:3] for row in fixture.initial_tasks}
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")
    evidence = fixture.verify_raw_and_facts(renewed=True)
    assert len(evidence.quick_ping) == 6 and len(evidence.heartbeat) == 4


def test_complete_mixed_probe_history_allows_cold_revoke(mixed_probe_site):
    fixture = mixed_probe_site
    original, active = fixture.original, fixture.active
    _write_closed_launch_fixture(original, original.launch_id)
    cold = ProductRuntimeAdmission(original._selection, original._receipt, "e" * 32)
    cold.append_resident_plan_event(
        "STOP_REQUESTED", plan=active.plan, syslog_revision=active.syslog_revision,
        source_id=active.source_id, generation_id=active.generation_id, prior=active,
    )
    with fixture.open_product(cold) as (_, call):
        stopped = _wait(lambda: call("POST", "unattended/stop"), lambda response: response.status_code == 200)
        assert stopped.json()["state"] == "DRAINED"
        assert cold.read_resident_plan_intent() is None
    assert tuple(fixture.dispatched) == fixture.initial_dispatch
    assert fixture.probe_tasks() == fixture.initial_tasks
    fixture.verify_raw_and_facts()


@pytest.mark.parametrize("operation", ["QUICK_PING", "HEARTBEAT"])
@pytest.mark.parametrize("stop_claim", [False, True], ids=["recover", "revoke"])
def test_unactivated_mixed_claim_cannot_hide_previous_probe_history(mixed_probe_site, monkeypatch, operation, stop_claim):
    fixture = mixed_probe_site
    original, active = fixture.original, fixture.active
    _write_closed_launch_fixture(original, original.launch_id)
    interrupted = ProductRuntimeAdmission(original._selection, original._receipt, "e" * 32)
    append = interrupted.append_resident_plan_event

    def interrupt_before_active(action, **kwargs):
        if action == "ACTIVE":
            raise OSError("fixture interruption after Syslog start and before Probe dispatch")
        return append(action, **kwargs)

    monkeypatch.setattr(interrupted, "append_resident_plan_event", interrupt_before_active)
    with fixture.open_product(interrupted) as (app, call):
        _wait(lambda: call("GET", "unattended/status").json()["cycle"], lambda cycle: cycle["state"] == "FAILED")
        claim = interrupted.read_resident_plan_intent()
        assert (claim.action, claim.previous_sha256) == ("RECOVERY_CLAIM", active.record_sha256)
        assert claim.switch_syslog_run_id is not None
        assert tuple(fixture.dispatched) == fixture.initial_dispatch
        assert fixture.probe_tasks() == fixture.initial_tasks
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")
    _write_closed_launch_fixture(interrupted, interrupted.launch_id)

    task, session = fixture.remove_index(operation)
    cold = ProductRuntimeAdmission(original._selection, original._receipt, "f" * 32)
    fixture.verify_missing_index(cold, operation, task, session, verify_terminal=False)
    expected = claim
    if stop_claim:
        expected = cold.append_resident_plan_event(
            "STOP_REQUESTED", plan=claim.plan, syslog_revision=claim.syslog_revision,
            source_id=claim.source_id, generation_id=claim.generation_id, prior=claim,
        )
    with fixture.open_product(cold) as (app, call):
        if stop_claim:
            stopped = _wait(lambda: call("POST", "unattended/stop"),
                            lambda response: response.json()["state"] in {"DRAIN_PENDING", "DRAINED"})
            assert (stopped.status_code, stopped.json()["state"]) == (202, "DRAIN_PENDING")
        observed = cold.read_resident_plan_intent()
        if observed is not None and observed.launch_id == cold.launch_id and observed.action == "ACTIVE":
            _wait(lambda: call("GET", "unattended/status").json()["cycle"],
                  lambda cycle: cycle["rounds_completed"] == 1 or cycle["state"] == "FAILED")
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")
    assert (observed, tuple(fixture.dispatched), fixture.probe_tasks()) == (
        expected, fixture.initial_dispatch, fixture.initial_tasks,
    ), (operation, task, session, observed.action, observed.launch_id,
        len(fixture.dispatched) - len(fixture.initial_dispatch), len(fixture.probe_tasks()) - len(fixture.initial_tasks))
    fixture.verify_raw_and_facts()


@pytest.mark.parametrize("operation,single,rounds", [
    pytest.param("QUICK_PING", False, 2, id="quick-ping-renewal"),
    pytest.param("HEARTBEAT", False, 1, id="heartbeat-batch"),
    pytest.param("HEARTBEAT", True, 1, id="heartbeat-single-owner"),
])
def test_pure_resident_probe_routes_bind_only_active_rounds(probe_site, operation, single, rounds):
    owner, target = probe_site.original, {"device_id": "11", "address_id": "22"}
    selected = {"quick_ping_targets": [target] if operation == "QUICK_PING" else [],
                "heartbeat_targets": [target] if operation == "HEARTBEAT" else [],
                "syslog": False, "period_seconds": 1 if rounds > 1 else 3600}
    with probe_site.open_product(owner) as (app, call):
        assert call("POST", "runtime/local-source", json=target).status_code == 200
        if operation == "QUICK_PING":
            manual = call("POST", "quick-ping/batch/start", json={"targets": [target]})
            assert manual.status_code == 200 and manual.json()["status"] == "completed", manual.text
        else:
            manual = call("POST", "heartbeat/start", json=target)
            assert manual.status_code == 202, manual.text
            _wait(lambda: call("GET", "heartbeat/status").json(), lambda state: state["drained"])
        manual_tasks = {row[:3] for row in probe_site.probe_tasks()}
        assert manual_tasks

        saved = call("PUT", "unattended/plan", json={"plan": selected, "expected_revision": None, "syslog_revision": None})
        assert saved.status_code == 200, saved.text
        if single:
            # This wire form shares the direct Heartbeat owner and exact-run drain.
            selected = {key: value for key, value in selected.items() if key != "heartbeat_targets"}
            selected["heartbeat_target"] = target
        started = call("POST", "unattended/start", json=selected | {"syslog_revision": None})
        assert started.status_code == 202, started.text
        active = owner.read_resident_plan_intent()
        assert active.action == "ACTIVE"
        _wait(lambda: call("GET", "unattended/status").json()["cycle"],
              lambda cycle: cycle["rounds_completed"] >= rounds or cycle["state"] == "FAILED")
        cycle = call("GET", "unattended/status").json()["cycle"]
        assert cycle["rounds_completed"] >= rounds and cycle["fault"] is None, cycle
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")

    origins = probe_site.probe_origins()
    assert {row[0] for row in origins} == {operation}
    assert {row[3:6] for row in origins} == {(active.launch_id, active.sequence, active.record_sha256)}
    assert {row[6] for row in origins if row[6] <= rounds} == set(range(1, rounds + 1))
    assert {row[:3] for row in origins}.isdisjoint(manual_tasks)
    assert {row[:3] for row in origins} == {row[:3] for row in probe_site.probe_tasks()} - manual_tasks


def test_pending_probe_activation_does_not_dispatch(probe_site, monkeypatch):
    owner, target = probe_site.original, {"device_id": "11", "address_id": "22"}
    append = owner.append_resident_plan_event

    def interrupt_before_active(action, **kwargs):
        if action == "ACTIVE":
            raise OSError("fixture interruption before ACTIVE publication")
        return append(action, **kwargs)

    monkeypatch.setattr(owner, "append_resident_plan_event", interrupt_before_active)
    plan = {"quick_ping_targets": [target], "heartbeat_targets": [], "syslog": False, "period_seconds": 1}
    with probe_site.open_product(owner) as (app, call):
        assert call("POST", "runtime/local-source", json=target).status_code == 200
        saved = call("PUT", "unattended/plan", json={"plan": plan, "expected_revision": None, "syslog_revision": None})
        assert saved.status_code == 200, saved.text
        started = call("POST", "unattended/start", json=plan | {"syslog_revision": None})
        assert started.status_code == 202, started.text
        assert owner.read_resident_plan_intent().action == "START_PENDING"
        failed = _wait(lambda: call("GET", "unattended/status").json()["cycle"],
                       lambda cycle: cycle["state"] == "FAILED")
        assert (failed["fault"], failed["rounds_started"]) == ("RESIDENT_ADMISSION_UNCONFIRMED", 0)
        assert probe_site.dispatched == probe_site.probe_tasks() == []
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")
