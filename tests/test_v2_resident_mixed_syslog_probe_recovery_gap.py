"""Cold admission must account for every owner in a saved mixed plan."""
from contextlib import ExitStack, closing, contextmanager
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
            def call(method, route, *, params=None, **kwargs):
                scope = {"site_id": str(owner.enrollment.site_id), "launch_id": owner.launch_id}
                return client.request(method, "/api/v2/integer/" + route, params=scope if params is None else params,
                                      headers={"x-netconsole-session": "a" * 32}, **kwargs)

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
def mixed_probe_site(probe_site, request):
    original, directory, open_product, dispatched = (probe_site.original, probe_site.directory,
                                                    probe_site.open_product, probe_site.dispatched)
    probe_tasks, probe_evidence = probe_site.probe_tasks, probe_site.probe_evidence
    pause_for_role_swap = getattr(request, "param", False)
    if pause_for_role_swap:
        with original.metadata_writer().open(runtime=original) as writer:
            writer.mutate(lambda site: site.register_management_address(44, "BACKUP", "192.0.2.5"))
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
        if pause_for_role_swap:
            yield SimpleNamespace(original=original, active=active, call=call, probe_tasks=probe_tasks,
                                  probe_evidence=probe_evidence, probe_origins=probe_site.probe_origins,
                                  dispatched=dispatched)
            _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")
            return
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

    yield SimpleNamespace(
        original=original, active=active, open_product=open_product, initial_dispatch=initial_dispatch,
        initial_tasks=initial_tasks, probe_tasks=probe_tasks, dispatched=dispatched,
        remove_index=remove_index, verify_missing_index=verify_missing_index, verify_raw_and_facts=verify_raw_and_facts,
    )


@pytest.mark.parametrize("mixed_probe_site", [True], ids=["backup-heartbeat"], indirect=True)
@pytest.mark.parametrize("swap_back", [False, True], ids=["new-role", "restored-role"])
def test_paused_resident_plan_requires_fresh_review_after_role_swap(mixed_probe_site, monkeypatch, swap_back):
    from pathlib import Path

    from netconsole.backend import v2_product_primary_anchor as primary_anchor, v2_product_static_publication as publication
    from netconsole.backend.v2_product_runtime_heartbeat import _SLOT_COUNT
    from test_v2_persistent_management_address import _role_swap_request

    def identity(handle):
        return f"{handle.stat().st_ino:032x}"

    create, pin = publication._create_file, publication._pin_raw_object

    def create_record(*args):
        handle, _ = create(*args)
        return handle, identity(handle)

    def pin_record(*args, **kwargs):
        handle, file_id = pin(*args, **kwargs)
        if not any(text in handle.name for text in ("-static-successor-", "-publication-pending")):
            return handle, file_id
        return handle, identity(handle)

    @contextmanager
    def rename_ticket(control, path):
        yield path, identity(path)

    monkeypatch.setattr(publication, "_write_marker_handle", Path.write_bytes)
    monkeypatch.setattr(publication, "_rename_no_replace", Path.rename)
    monkeypatch.setattr(publication, "_create_file", create_record)
    monkeypatch.setattr(publication, "_pin_raw_object", pin_record)
    monkeypatch.setattr(primary_anchor, "_pin_raw_object", pin_record)
    monkeypatch.setattr(publication, "_rename_ticket", rename_ticket)
    monkeypatch.setattr(publication, "_move_ticket", Path.rename)
    fixture = mixed_probe_site
    runtime, call = fixture.original, fixture.call

    def action(view):
        return {"expected_revision": view["revision"], "action_token": view["management"]["action_token"]}

    active = call("GET", "unattended/plan").json()
    assert active["management"]["state"] == "ACTIVE"
    paused = _wait(lambda: call("POST", "unattended/plan/pause", json=action(active)),
                   lambda response: response.status_code == 200).json()
    assert paused["management"]["state"] == "PAUSED"
    assert runtime.read_resident_plan_intent(include_revoked=True).action == "REVOKED"
    old_review = action(paused) | {"syslog_revision": fixture.active.syslog_revision}
    old_tasks = fixture.probe_tasks()
    old_origins = fixture.probe_origins()
    old_evidence = fixture.probe_evidence()
    old_dispatch = tuple(fixture.dispatched)
    params = {"site_id": str(runtime.enrollment.site_id), "requested_launch_id": runtime.launch_id}
    endpoint = "catalog/devices/44"

    def swap():
        roles = call("GET", endpoint + "/management-address-roles", params=params)
        assert roles.status_code == 200, roles.text
        result = call("POST", endpoint + "/swap-management-address-roles", params=params,
                      json=_role_swap_request(roles.json()))
        assert result.status_code == 200, result.text

    if swap_back:
        swap()
    else:
        from netconsole.backend import v2_persistent_unattended

        parse_start = v2_persistent_unattended.parse_saved_resident_start

        def swap_after_review(*args):
            swap()
            return parse_start(*args)

        with monkeypatch.context() as race:
            race.setattr(v2_persistent_unattended, "parse_saved_resident_start", swap_after_review)
            stale_at_admission = call("POST", "unattended/plan/resume", json=old_review)
        assert stale_at_admission.status_code == 409, stale_at_admission.text
        assert stale_at_admission.json()["detail"] == "resident plan changed before admission"
        assert fixture.probe_tasks() == old_tasks and tuple(fixture.dispatched) == old_dispatch
    stale = call("POST", "unattended/plan/resume", json=old_review)
    assert stale.status_code == 409, stale.text
    assert fixture.probe_tasks() == old_tasks and tuple(fixture.dispatched) == old_dispatch
    after = fixture.probe_evidence()
    assert (after.quick_ping, after.heartbeat, after.raw_hashes) == (
        old_evidence.quick_ping, old_evidence.heartbeat, old_evidence.raw_hashes,
    )
    fresh = call("GET", "unattended/plan").json()
    target = next(row for row in fresh["plan"]["heartbeat_targets"] if str(row["device_id"]) == "44")
    assert (str(target["address_id"]), target["role"]) == ("24", "BACKUP")
    assert fresh["revision"] == paused["revision"] and action(fresh) != action(paused)

    latest = fresh
    if swap_back:
        swap()
        stale = call("POST", "unattended/plan/resume", json=old_review)
        assert stale.status_code == 409 and fixture.probe_tasks() == old_tasks, stale.text
        latest = call("GET", "unattended/plan").json()
        assert action(latest) != action(fresh) and action(latest) != action(paused)
    reviewed = action(latest) | {"syslog_revision": fixture.active.syslog_revision}
    resumed = call("POST", "unattended/plan/resume", json=reviewed)
    assert resumed.status_code == 202, resumed.text
    assert call("POST", "unattended/plan/resume", json=reviewed).status_code == 409
    _wait(lambda: call("GET", "unattended/status").json()["cycle"], lambda cycle: cycle["rounds_completed"] == 1)
    all_tasks = fixture.probe_tasks()
    assert all_tasks[:len(old_tasks)] == old_tasks
    new_tasks = all_tasks[len(old_tasks):]
    completed = [(operation, "COMPLETED") for operation, _ in old_dispatch]
    unused_slots = _SLOT_COUNT - 1
    closed_slots = [("HEARTBEAT", "CANCELLED")] * (
        unused_slots * sum(operation == "HEARTBEAT" for operation, _ in old_dispatch)
    )
    assert sorted((row[0], row[3]) for row in new_tasks) == sorted(completed + closed_slots)
    assert len({row[1] for row in all_tasks}) == len({row[2] for row in all_tasks}) == len(all_tasks)
    origins = fixture.probe_origins()
    assert origins[:len(old_origins)] == old_origins
    new_origins = origins[len(old_origins):]
    assert [row[:3] for row in new_origins] == [row[:3] for row in new_tasks]
    activation = runtime.read_resident_plan_intent()
    assert {row[3:] for row in new_origins} == {
        (activation.launch_id, activation.sequence, activation.record_sha256, 1),
    }
    assert sorted(fixture.dispatched[len(old_dispatch):]) == sorted(old_dispatch)
    evidence = fixture.probe_evidence()
    assert set(old_evidence.quick_ping).issubset(evidence.quick_ping)
    assert set(old_evidence.heartbeat).issubset(evidence.heartbeat)
    assert all(evidence.raw_hashes.get(path) == digest for path, digest in old_evidence.raw_hashes.items())
    new_heartbeat = set(evidence.heartbeat) - set(old_evidence.heartbeat)
    assert len(new_heartbeat) == sum(operation == "HEARTBEAT" for operation, _ in old_dispatch)
    new_runs = {row[0] for row in new_heartbeat}
    assert len(new_runs) == len(new_heartbeat)
    role = "PRIMARY" if swap_back else "BACKUP"
    newest, = (row for row in evidence.current if row[0] == 44 and row[3] in new_runs)
    new_run = newest[3]
    assert newest[:5] == (44, 24, role, new_run, "REPLY")
    if not swap_back:
        previous, = (row for row in old_evidence.current if row[:3] == (44, 24, "PRIMARY"))
        assert previous in evidence.current
    endpoint = "heartbeat/current"
    target = {"device_id": "44", "address_id": "24", "role": role,
              "source_id": str(fixture.active.source_id), "generation_id": str(fixture.active.generation_id)}
    current = call("POST", endpoint, json={"targets": [target]})
    assert current.status_code == 200, current.text
    row, = current.json()["current"]
    assert (row["role"], row["run_id"], row["status"], row["receipt_sha256"]) == (
        role, new_run, "REPLY", newest[-1],
    )
    assert (new_run, int(row["sequence"]), newest[-1]) in new_heartbeat
    assert row["received_at"] == _STAMP
    obsolete_role = "BACKUP" if swap_back else "PRIMARY"
    rejected = call("POST", endpoint, json={"targets": [target | {"role": obsolete_role}]})
    assert rejected.status_code == 403, rejected.text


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


@pytest.mark.parametrize("stage_writer", ["owner", "successor"])
@pytest.mark.parametrize("fault", [None, "QUICK_PING", "HEARTBEAT", "syslog-raw", "unknown-writer",
                                        "duplicate-stage", "truncated-stage", "not-pause", "conflicting-stop-reason"])
def test_staged_mixed_stop_recovers_only_verified_original_evidence(mixed_probe_site, monkeypatch, stage_writer, fault):
    from netconsole.backend import v2_product_launch_rotation as rotation

    @contextmanager
    def rename_fixture_stage(control, path):
        # This fixture's pinned driver models file identity, not Win32 handles.
        with ExitStack() as held:
            _, file_id = resident_plan._pin_raw_object(control, path, held)
            yield path, file_id

    monkeypatch.setattr(rotation, "_rename_ticket", rename_fixture_stage)
    monkeypatch.setattr(rotation, "_move_ticket", lambda path, final: path.rename(final))
    fixture = mixed_probe_site
    original, active = fixture.original, fixture.active
    _write_closed_launch_fixture(original, original.launch_id)
    publisher = (original if stage_writer == "owner" else
                 ProductRuntimeAdmission(original._selection, original._receipt, "e" * 32))
    stop_reason = None if fault in {"not-pause", "conflicting-stop-reason"} else "PAUSE"
    stopped = publisher.append_resident_plan_event(
        "STOP_REQUESTED", plan=active.plan, syslog_revision=active.syslog_revision,
        source_id=active.source_id, generation_id=active.generation_id, prior=active,
        stop_reason=stop_reason,
    )
    rename = resident_plan._rename_no_replace
    staged = []

    def interrupt_publication(stage, final):
        if json.loads(stage.read_bytes())["action"] == "REVOKED":
            staged.append((stage, final, stage.read_bytes()))
            raise OSError("fixture interruption after durable revocation stage")
        return rename(stage, final)

    with monkeypatch.context() as patch:
        patch.setattr(resident_plan, "_rename_no_replace", interrupt_publication)
        with pytest.raises(OSError, match="after durable revocation stage"):
            publisher.append_resident_plan_event(
                "REVOKED", plan=stopped.plan, syslog_revision=stopped.syslog_revision,
                source_id=stopped.source_id, generation_id=stopped.generation_id, prior=stopped,
            )
    stage, final, body = staged[0]
    assert not final.exists()
    if publisher is not original:
        _write_closed_launch_fixture(publisher, publisher.launch_id)
    if fault in {"QUICK_PING", "HEARTBEAT"}:
        fixture.remove_index(fault)
    elif fault == "syslog-raw":
        directory = original.enrollment.root / str(original.enrollment.site_id) / "raw" / "syslog"
        raw_file = next(directory.glob("*/*.raw"))
        raw_file.write_bytes(raw_file.read_bytes() + b"corrupt")
    elif fault == "duplicate-stage":
        duplicate = stage.with_name(resident_plan._stage_prefix(original.enrollment.site_id) + "0" * 24 + ".json")
        duplicate.write_bytes(body)
    elif fault == "truncated-stage":
        stage.write_bytes(body[:len(body) // 2])
    elif fault == "conflicting-stop-reason":
        # Keep the stage canonical and valid in isolation; only its reason
        # disagrees with the preceding explicit stop fence.
        stage.write_bytes(resident_plan._canonical(json.loads(body) | {"stop_reason": "PAUSE"}))
    snapshots = {path: path.read_bytes() for path in stage.parent.glob("unattended-resident-plan-*.json")}
    raw_root = original.enrollment.root / str(original.enrollment.site_id) / "raw"
    raw_snapshot = {path: sha256(path.read_bytes()).hexdigest() for path in raw_root.rglob("*") if path.is_file()}

    for launch in ("f" * 32, "9" * 32):
        recovery = {} if fault == "unknown-writer" else {"recovered_writer_launch_id": publisher.launch_id}
        cold = ProductRuntimeAdmission(original._selection, original._receipt, launch, **recovery)
        with fixture.open_product(cold) as (app, call):
            response = call("GET", "unattended/plan")
            assert response.status_code == 200, response.text
            management = response.json()["management"]
            assert tuple(fixture.dispatched) == fixture.initial_dispatch
            assert fixture.probe_tasks() == fixture.initial_tasks
            assert {path: sha256(path.read_bytes()).hexdigest() for path in raw_root.rglob("*") if path.is_file()} == raw_snapshot
            if fault != "syslog-raw":
                fixture.verify_raw_and_facts()
            if fault in {None, "not-pause"}:
                assert management["state"] == ("PAUSED" if stop_reason == "PAUSE" else "STOPPED"), management
                assert management["can_resume"] and management["action_token"]
                assert not stage.exists() and final.read_bytes() == body
                assert cold.read_resident_plan_intent(include_revoked=True).stop_reason == stop_reason
                fixture.verify_raw_and_facts()
            else:
                assert management["state"] == "BLOCKED", management
                assert management["action_token"] is None
                assert not any(management[key] for key in ("can_pause", "can_resume", "can_delete"))
                assert not final.exists()
                assert all(path.read_bytes() == raw for path, raw in snapshots.items())
            _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")

    if fault is None:
        cold = ProductRuntimeAdmission(original._selection, original._receipt, "8" * 32)
        with fixture.open_product(cold) as (app, call):
            view = call("GET", "unattended/plan").json()
            resumed = call("POST", "unattended/plan/resume", json={
                "expected_revision": view["revision"], "action_token": view["management"]["action_token"],
                "syslog_revision": active.syslog_revision,
            })
            assert resumed.status_code == 202, resumed.text
            _wait(lambda: call("GET", "unattended/status").json()["cycle"],
                  lambda cycle: cycle["rounds_completed"] == 1)
            assert len(fixture.dispatched) == len(fixture.initial_dispatch) * 2
            assert len(fixture.probe_tasks()) == len(fixture.initial_tasks) * 2
            fixture.verify_raw_and_facts(renewed=True)
            _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")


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
