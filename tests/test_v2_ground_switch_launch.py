from contextlib import closing, contextmanager
from functools import partial
import sqlite3
from threading import Event, current_thread
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_switch_ports as port_commands
from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
from netconsole.backend import v2_catalog_switch_parent_child_adapter as switch_adapter
from netconsole.backend import v2_ground_switch_cycle as ground
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_runtime_resident_plan as resident_plan
from netconsole.backend import v2_product_switch_lldp_approval as lldp
from netconsole.backend import v2_product_switch_ports_approval as ports
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.backend.v2_product_switch_cycle import read_ground_switch_round_evidence
from netconsole.backend.v2_product_switch_port_history import read_exact_switch_lldp_history, read_exact_switch_port_history
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample, decide_pressure
from netconsole.repositories import v2_persistent_collection_tasks as collection_tasks
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
from test_v2_config_read_runtime_origin import _upgrade_diagnostic
from test_v2_ground_switch_cycle import _LLDP_OPERATION, _PORT_OPERATION, _selection, _use_native_fixture
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_persistent_switch_lldp import _END, _HEADER, _ROW
from test_v2_persistent_switch_ports import _INTERFACE, _LLDP, _OPTICAL
from test_v2_product_runtime_optical import ordinary  # noqa: F401


_BASE = "/api/v2/integer"
_GROUND = _BASE + "/unattended"
_TOKEN = "b" * 32


def _wait(read, predicate):
    deadline = monotonic() + 10
    while True:
        result = read()
        if predicate(result):
            return result
        assert monotonic() < deadline, result
        sleep(.02)


def enable_resident_journal(monkeypatch):
    monkeypatch.setattr(resident_plan, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    create, pin = resident_plan._create_file, resident_plan._pin_raw_object

    def create_event(control, path, held, forbidden):
        handle, _ = create(control, path, held, forbidden)
        return handle, "d" * 32

    def pin_event(control, path, held):
        handle, _ = pin(control, path, held)
        return handle, "d" * 32

    # The fixture driver derives identity from a path. Keep event identity stable across that fake rename.
    monkeypatch.setattr(resident_plan, "_create_file", create_event)
    monkeypatch.setattr(resident_plan, "_pin_raw_object", pin_event)


@pytest.fixture
def switch_runtime(ordinary, monkeypatch):  # noqa: F811
    f = ordinary
    device = f.site.register_device("Ground switch", kind="switch")
    address = f.site.register_management_address(device, "BACKUP", "192.0.2.69")
    write_device_metadata(f.site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    guard = SimpleNamespace(credential_ready=True, hold_exit=False, exit_confirmed=True, connections=[], scope={
        "site_id": str(f.site.site_id), "launch_id": f.launch,
    }, headers={DESKTOP_SESSION_HEADER: _TOKEN})

    _use_native_fixture(monkeypatch)
    monkeypatch.setattr(resident_plan, "_protected_profile", local_source._protected_profile)
    port_outputs = dict(zip(port_commands._COMMANDS,
                            (_INTERFACE, _LLDP, _OPTICAL), strict=True))

    class Credentials:
        def __init__(self, runtime):
            assert runtime.enrollment == f.runtime.enrollment
            self.runtime = runtime

        def status(self, selected_device, selected_address):
            target = self.runtime.preview_target(selected_device, selected_address)
            return {"configured": guard.credential_ready, "unreadable": False, "role": target.role,
                    "address": target.address, "scope_key": str(selected_address)}

        def resolve(self, selected_device, selected_address, *, expected_scope):
            assert expected_scope == self.status(selected_device, selected_address)["scope_key"]
            return SimpleNamespace(port=22, username="fixture", password="synthetic")

    @contextmanager
    def session(operation, slot, *, credential_provider, **_kwargs):
        assert slot.approved_address == "192.0.2.69"
        assert credential_provider(slot).slot is slot
        guard.connections.append((operation, slot.session_id))

        def output(command, **_kwargs):
            return (_HEADER + _ROW + _END).decode() if operation == _LLDP_OPERATION else port_outputs[command]

        yield SimpleNamespace(host=slot.approved_address, send_command_timing=output)
        if guard.hold_exit and operation == _LLDP_OPERATION:
            raise HostFitApSshCloseUnconfirmed("synthetic SSH close pending", lambda: guard.exit_confirmed)

    @contextmanager
    def live_scope(_enrollment, **_kwargs):
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", live_scope)
    monkeypatch.setattr(ground, "ProductSshCredentialStore", Credentials)
    monkeypatch.setattr(switch_adapter, "ProductSshCredentialStore", Credentials)
    monkeypatch.setattr(lldp, "open_native_switch_ssh_session", partial(session, _LLDP_OPERATION))
    monkeypatch.setattr(ports, "open_native_switch_ssh_session", partial(session, _PORT_OPERATION))

    budget = ResourceBudget()

    def sample():
        return ResourceSample(budget.disk_soft_bytes + 1)

    owners = {
        _LLDP_OPERATION: ProductRuntimeSwitchLldpCoordinator(f.runtime, _LLDP_OPERATION, budget=budget, sample=sample),
        _PORT_OPERATION: ProductRuntimeSwitchPortCoordinator(f.runtime, _PORT_OPERATION, budget=budget, sample=sample),
    }
    payload = {"quick_ping_targets": [], "heartbeat_targets": [], "syslog": False, "syslog_revision": None,
               "period_seconds": 3600, "switch_targets": [_selection(op, device, address) for op in reversed(owners)]}
    return f, guard, owners, payload, Credentials, budget, sample


@pytest.mark.parametrize("operation", [_LLDP_OPERATION, _PORT_OPERATION])
@pytest.mark.parametrize("failure_point", ["origin", "members", "commit"])
def test_ground_switch_admission_failure_rolls_back_tasks_and_origin(switch_runtime, monkeypatch, operation, failure_point):
    f, guard, owners, payload, *_ = switch_runtime
    offered = next(target for target in payload["switch_targets"] if target["operation"] == operation)
    connect = sqlite3.connect
    attempted = []

    def guarded_connect(database, *args, **kwargs):
        writes_origin = False

        def reject_admission(action, argument, *_):
            nonlocal writes_origin
            inserting_origin = action == sqlite3.SQLITE_INSERT and argument == "ground_switch_dispatch_origins"
            writes_origin |= inserting_origin
            updating_members = writes_origin and action == sqlite3.SQLITE_UPDATE and argument == "ground_switch_round_members"
            committing_origin = writes_origin and action == sqlite3.SQLITE_TRANSACTION and argument == "COMMIT"
            if ((inserting_origin and failure_point == "origin") or (updating_members and failure_point == "members")
                    or (committing_origin and failure_point == "commit")):
                attempted.append(failure_point)
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        db = connect(database, *args, **kwargs)
        if str(database).endswith("/tasks.sqlite3?mode=rw"):
            db.set_authorizer(reject_admission)
        return db

    uri = (f.site.directory / "tasks.sqlite3").as_uri() + "?mode=ro"

    def task_snapshot():
        with closing(connect(uri, uri=True)) as db:
            return (
                db.execute("""SELECT name FROM sqlite_schema
                              WHERE name NOT IN ('ground_switch_cycle_origins','ground_switch_round_members')
                              ORDER BY name""").fetchall(),
                db.execute("SELECT * FROM tasks ORDER BY task_id").fetchall(),
                db.execute("SELECT * FROM sessions ORDER BY session_id").fetchall(),
                db.execute("SELECT * FROM collection_admissions ORDER BY task_id").fetchall(),
            )

    before = task_snapshot()
    monkeypatch.setattr(collection_tasks.sqlite3, "connect", guarded_connect)
    with catalog.open_v2_persistent_catalog(
        f.runtime.enrollment, session_token=_TOKEN, launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment, runtime_admission=f.runtime,
        runtime_finite_owners=owners,
    ) as app, TestClient(app) as client:
        def request(method, path, **kwargs):
            return client.request(method, _GROUND + path, params=guard.scope, headers=guard.headers, **kwargs)

        try:
            launched = request("POST", "/start", json={**payload, "switch_targets": [offered]})
            assert launched.status_code == 202, launched.text
            result = _wait(lambda: request("GET", "/status").json(),
                           lambda status: status["cycle"]["state"] == "FAILED")
            assert (result["cycle"]["state"], guard.connections, task_snapshot()) == ("FAILED", [], before)
            assert attempted == [failure_point]
            with closing(connect(uri, uri=True)) as db:
                assert db.execute(
                    "SELECT rounds_started,rounds_completed,closed_at_ns FROM ground_switch_cycle_origins"
                ).fetchall() == [(1, 0, None)]
                assert db.execute("SELECT round_number,members_json FROM ground_switch_round_members").fetchall() == [(1, "[]")]
            stopped = _wait(lambda: request("POST", "/cycle/stop", json={"generation": result["cycle"]["generation"]}),
                            lambda response: response.status_code == 200)
            assert stopped.json()["cycle"]["last_results"] == result["cycle"]["last_results"]
            assert stopped.json()["cycle"]["fault"] == "SWITCH_ROUND_UNCONFIRMED"
        finally:
            _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)


@pytest.mark.parametrize("operation", [_PORT_OPERATION, _LLDP_OPERATION])
@pytest.mark.parametrize("action", ["release", "task_stop", "cycle_stop", "launch_stop", "disk_stop"])
def test_ground_http_switch_cycle_settles_original_task_through_connection_hold(
    switch_runtime, monkeypatch, operation, action,
):
    f, guard, owners, payload, _, budget, _ = switch_runtime
    worker_blocked, waiting, resolved = Event(), Event(), Event()
    normal = decide_pressure(ResourceSample(budget.disk_soft_bytes + 1), budget)
    held = decide_pressure(ResourceSample(budget.disk_soft_bytes + 1, open_connections=budget.max_connections), budget)
    stopped = decide_pressure(ResourceSample(budget.disk_reserve_bytes), budget)

    def resource_pressure(_probe):
        if resolved.is_set():
            return stopped if action == "disk_stop" else normal
        if not guard.connections:
            return normal
        if current_thread().name.startswith("v2-collection-"):
            worker_blocked.set()
        elif worker_blocked.is_set():
            waiting.set()
        return held if worker_blocked.is_set() else normal

    monkeypatch.setattr(catalog.CatalogRuntimeResourceProbe, "__call__", resource_pressure)
    targets = sorted(payload["switch_targets"], key=lambda target: target["operation"] == operation)
    with catalog.open_v2_persistent_catalog(
        f.runtime.enrollment, session_token=_TOKEN, launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment, runtime_admission=f.runtime,
        runtime_finite_owners=owners,
    ) as app, TestClient(app) as client:
        def request(method, path, *, params=None, **kwargs):
            return client.request(method, _GROUND + path, params=guard.scope | (params or {}),
                                  headers=guard.headers, **kwargs)

        def status():
            response = request("GET", "/status")
            assert response.status_code == 200, response.text
            return response.json()

        try:
            start = request("POST", "/start", json={**payload, "switch_targets": targets})
            assert start.status_code == 202, start.text
            generation = start.json()["cycle"]["generation"]
            assert waiting.wait(5), status()
            with closing(f.site._open("tasks")) as db:
                (cycle_id,), = db.execute("SELECT cycle_id FROM ground_switch_cycle_origins").fetchall()
            scope = {"launch_id": f.launch, "cycle_id": cycle_id, "round_number": 1}
            (first_origin, first_item), (original, pending) = read_ground_switch_round_evidence(f.runtime, **scope)
            task = original.admission
            assert task.operation == operation and pending.state == "ADMITTED"
            assert status()["cycle"]["active"]
            assert first_item.outcome == "OBSERVED"
            assert guard.connections == [(first_item.operation, first_item.session_id)]
            with f.runtime.hold_site() as (site, _, __):
                first_raw = read_collection_raw_evidence(site, first_item.task_id)
            raw_dir = f.site.directory / "raw" / operation.lower() / f"session-{task.session_id}"
            assert [(raw_dir / name).read_bytes() for name in ("1.raw", "1.receipt")] == [b"", b""]

            if action == "task_stop":
                cancelled = _wait(lambda: request(
                    "POST", f"/tasks/{task.task_id}/cancel",
                    params={"session_id": str(task.session_id), "operation": task.operation},
                ), lambda response: response.status_code == 200)
                assert cancelled.json()["state"] == "CANCELLED"
            elif action == "cycle_stop":
                _wait(lambda: request("POST", "/cycle/stop", json={"generation": generation}),
                      lambda response: response.status_code == 200)
            elif action == "launch_stop":
                _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)
            else:
                resolved.set()

            expected = "OBSERVED" if action == "release" else "CANCELLED"
            final = _wait(status, lambda state: state["cycle"]["rounds_completed"] == 1 if action == "release"
                          else not state["cycle"]["active"])
            assert final["cycle"]["rounds_started"] == 1
            old, (last_origin, item) = read_ground_switch_round_evidence(f.runtime, **scope)
            assert old == (first_origin, first_item)
            assert last_origin == original
            assert (item.operation, item.task_id, item.session_id, item.outcome) == (operation, task.task_id,
                                                                                  task.session_id, expected)
            with f.runtime.hold_site() as (site, _, __):
                assert read_collection_raw_evidence(site, first_item.task_id) == first_raw
                if action == "release":
                    indexed, raw, receipt = read_collection_raw_evidence(site, task.task_id)
                    assert indexed.session_id == task.session_id and raw and receipt
                    assert guard.connections == [(first_item.operation, first_item.session_id), (operation, task.session_id)]
                else:
                    assert item.raw_receipt_sha256 is None
                    assert [(raw_dir / name).read_bytes() for name in ("1.raw", "1.receipt")] == [b"", b""]
                    assert guard.connections == [(first_item.operation, first_item.session_id)]
        finally:
            _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)


def test_stopped_diagnostic_upgrade_preserves_ground_switch_origin_and_raw(switch_runtime, tmp_path):
    f, guard, owners, payload, *_ = switch_runtime
    with catalog.open_v2_persistent_catalog(
        f.runtime.enrollment, session_token=_TOKEN, launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment, runtime_admission=f.runtime,
        runtime_finite_owners=owners,
    ) as app, TestClient(app) as client:
        def request(method, path, **kwargs):
            return client.request(method, _GROUND + path, params=guard.scope, headers=guard.headers, **kwargs)

        try:
            started = request("POST", "/start", json=payload)
            assert started.status_code == 202, started.text
            completed = _wait(lambda: request("GET", "/status").json(),
                              lambda status: status["cycle"]["rounds_completed"] == 1)
            result, = completed["cycle"]["last_results"]
            assert result["status"] == "COMPLETED"
        finally:
            _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)

    def task_evidence():
        with closing(f.site._open("tasks")) as db:
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
            return (
                db.execute("SELECT * FROM tasks ORDER BY task_id").fetchall(),
                db.execute("SELECT * FROM sessions ORDER BY session_id").fetchall(),
                db.execute("SELECT * FROM collection_admissions ORDER BY task_id").fetchall(),
                db.execute("SELECT * FROM ground_switch_dispatch_origins ORDER BY position").fetchall(),
                db.execute("SELECT * FROM ground_switch_cycle_origins").fetchall(),
            )

    before = task_evidence()
    assert [len(rows) for rows in before] == [2, 2, 2, 2, 1]
    cycle, = before[-1]
    assert cycle[-4:-2] == (1, 1) and cycle[-1] is not None
    with closing(f.site._open("tasks")) as db:
        (cycle_id,), = db.execute("SELECT DISTINCT cycle_id FROM ground_switch_dispatch_origins").fetchall()
    scope = {"launch_id": f.launch, "cycle_id": cycle_id, "round_number": 1}
    original = read_ground_switch_round_evidence(f.runtime, **scope)
    assert [origin.admission.operation for origin, _ in original] == [_PORT_OPERATION, _LLDP_OPERATION]

    def raw_evidence(runtime):
        with runtime.hold_site() as (site, _, __):
            return tuple(read_collection_raw_evidence(site, item["task_id"]) for item in result["items"])

    raw_before = raw_evidence(f.runtime)
    assert all(raw and receipt for _, raw, receipt in raw_before)
    _upgrade_diagnostic(f.site, tmp_path / "switch-origin-schema-backup")

    cold = ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "c" * 32)
    assert task_evidence() == before
    assert read_ground_switch_round_evidence(cold, **scope) == original
    assert raw_evidence(cold) == raw_before
    with closing(f.site._open("tasks", writable=True)) as db, db:
        db.execute("DELETE FROM collection_admissions WHERE task_id=?", (original[0][0].admission.task_id,))
    with pytest.raises(PermissionError, match="differs from its original Task and Session"):
        read_ground_switch_round_evidence(cold, **scope)


@pytest.mark.parametrize("global_stop", [False, True], ids=["generation_stop", "launch_shutdown"])
@pytest.mark.parametrize("remaining_target", [False, True], ids=["all_dispatched", "one_undispatched"])
def test_ground_http_switch_cycle_keeps_exact_tasks_through_stop_retry(switch_runtime, global_stop, remaining_target):
    f, guard, owners, payload, *_ = switch_runtime
    guard.hold_exit = True
    guard.exit_confirmed = False
    first_plan = payload
    if remaining_target:
        device = f.site.register_device("Queued switch", kind="switch")
        address = f.site.register_management_address(device, "PRIMARY", "192.0.2.72")
        write_device_metadata(f.site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
        first_plan = {**payload, "switch_targets": [*payload["switch_targets"], _selection(_LLDP_OPERATION, device, address)]}
    with catalog.open_v2_persistent_catalog(
        f.runtime.enrollment, session_token=_TOKEN, launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment, runtime_admission=f.runtime,
        runtime_finite_owners=owners,
    ) as app, TestClient(app) as client:
        def request(method, path, **kwargs):
            return client.request(method, _GROUND + path, params=guard.scope, headers=guard.headers, **kwargs)

        def status():
            response = request("GET", "/status")
            assert response.status_code == 200, response.text
            return response.json()

        def stop(generation):
            if global_stop:
                return request("POST", "/stop")
            return request("POST", "/cycle/stop", json={"generation": generation})

        try:
            assert status()["switch_cycle_operations"] == [_LLDP_OPERATION, _PORT_OPERATION]
            invalid = {**payload, "period_seconds": None}
            assert request("POST", "/start", json=invalid).status_code == 400
            legacy = {key: value for key, value in payload.items() if key != "heartbeat_targets"}
            legacy["heartbeat_target"] = {key: payload["switch_targets"][0][key] for key in ("device_id", "address_id")}
            assert request("POST", "/start", json=legacy).status_code == 400
            guard.credential_ready = False
            rejected = request("POST", "/start", json=payload)
            assert rejected.status_code == 403, rejected.text
            assert status()["aggregate_start_available"] and status()["aggregate_reserved_owners"] == []
            assert guard.connections == []

            guard.credential_ready = True
            started = request("POST", "/start", json=first_plan)
            assert started.status_code == 202, started.text
            assert started.json()["start_results"] == [{"owner": "switch_collection", "status": "QUEUED"}]
            generation = started.json()["cycle"]["generation"]
            failed = _wait(status, lambda state: state["cycle"]["state"] == "FAILED" and not state["cycle"]["active"])
            assert failed["aggregate_reserved_owners"] == ["switch_port_inventory", "switch_lldp"]
            assert failed["cycle"]["fault"] == "SWITCH_ROUND_UNCONFIRMED"
            partial, = failed["cycle"]["last_results"]
            assert partial["status"] == "UNCONFIRMED"
            observed, = partial["items"]
            assert observed["operation"] == _PORT_OPERATION and observed["outcome"] == "OBSERVED"
            history = read_exact_switch_port_history(f.runtime, observed["task_id"], observed["session_id"],
                                                     observed["raw_receipt_sha256"])
            assert history["captured_address"] == "192.0.2.69" and len(history["items"]) == observed["fact_count"]
            assert request("POST", "/cycle/stop", json={"generation": generation + 1}).status_code == 409
            assert status()["cycle"] == failed["cycle"]
            assert request("POST", "/start", json=payload).status_code == 409
            pending = stop(generation)
            assert pending.status_code == 202, pending.text
            assert pending.json()["cycle"]["last_results"] == [partial]
            assert pending.json()["cycle"]["fault"] == "SWITCH_ROUND_UNCONFIRMED"
            guard.exit_confirmed = True
            terminal = stop(generation)
            assert terminal.status_code == 200, terminal.text
            assert terminal.json()["aggregate_reserved_owners"] == []
            result, = terminal.json()["cycle"]["last_results"]
            assert terminal.json()["cycle"]["generation"] == generation
            assert terminal.json()["cycle"]["rounds_completed"] == 0
            assert terminal.json()["cycle"]["fault"] == "SWITCH_ROUND_INCOMPLETE"
            assert result["status"] == "PARTIAL"
            recovered = result["items"]
            assert recovered[0] == observed
            assert [(row["operation"], row["session_id"]) for row in recovered] == guard.connections
            assert recovered[1]["outcome"] == "FAILED"
            with f.runtime.hold_site() as (site, _, __):
                indexed, raw, _ = read_collection_raw_evidence(site, recovered[1]["task_id"])
            with closing(f.site._open("tasks")) as db:
                assert db.execute("SELECT COUNT(*) FROM ground_switch_dispatch_origins").fetchone() == (2,)
            assert indexed.raw_receipt_sha256 == recovered[1]["raw_receipt_sha256"] and raw
            assert f.runtime.read_resident_plan_intent() is None
            if global_stop:
                assert terminal.json()["state"] == "DRAINED"
                repeated_stop = stop(generation)
                assert repeated_stop.status_code == 200
                assert repeated_stop.json()["cycle"] == terminal.json()["cycle"]
            else:
                assert stop(generation).status_code == 409
                assert status()["cycle"] == terminal.json()["cycle"]
                guard.hold_exit = False
                retry = request("POST", "/start", json={**payload, "period_seconds": 1})
                assert retry.status_code == 202, retry.text
                next_generation = retry.json()["cycle"]["generation"]
                assert next_generation > generation
                assert stop(generation).status_code == 409
                completed = _wait(status, lambda state: state["cycle"]["rounds_completed"] >= 1)
                last, = completed["cycle"]["last_results"]
                assert last["status"] == "COMPLETED"
                first, final = last["items"]
                assert first["task_id"] != recovered[0]["task_id"] and final["task_id"] != recovered[1]["task_id"]
                lldp_history = read_exact_switch_lldp_history(f.runtime, final["task_id"], final["session_id"], final["raw_receipt_sha256"])
                assert lldp_history["captured_address"] == "192.0.2.69" and len(lldp_history["items"]) == final["fact_count"]
                with f.runtime.hold_site() as (site, _, __):
                    original_indexed, original_raw, _ = read_collection_raw_evidence(site, recovered[1]["task_id"])
                assert original_indexed == indexed and original_raw == raw
                repeated = _wait(status, lambda state: state["cycle"]["rounds_completed"] > completed["cycle"]["rounds_completed"])
                next_first, next_final = repeated["cycle"]["last_results"][0]["items"]
                assert next_first["task_id"] != first["task_id"] and next_final["task_id"] != final["task_id"]
                _wait(lambda: stop(next_generation), lambda response: response.status_code == 200)
        finally:
            guard.exit_confirmed = True
            _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)


@pytest.mark.parametrize("delayed_switch_exit", [False, True], ids=["observed", "switch_stop_retry"])
@pytest.mark.parametrize("resident", [False, True], ids=["explicit", "saved_resident"])
def test_ground_http_checks_mr_and_heartbeat_while_running_switches(
    switch_runtime, monkeypatch, tmp_path, delayed_switch_exit, resident,
):
    import json

    from netconsole.application.rail_transit import (
        v2_persistent_heartbeat as hb,
        v2_persistent_heartbeat_desktop as heartbeat,
        v2_persistent_mr_mesh_link as mesh,
    )
    from netconsole.backend import (
        v2_product_mesh_cycle as mesh_cycles,
        v2_product_mr_mesh_approval as mr_approval,
        v2_product_mr_mesh_dispatch as dispatch,
        v2_product_runtime_admission as admission,
        v2_product_runtime_heartbeat as runtime_hb,
        v2_product_ssh_credentials as ssh_credentials,
    )
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.repositories import v2_integer_foundation as foundation
    from netconsole.repositories.v2_persistent_unattended_plan import read_unattended_plan, save_unattended_plan
    from test_v2_persistent_heartbeat import _STAMP
    from test_v2_persistent_mr_mesh_link import MR_MESH_COMMAND, _RESPONSE
    from test_v2_product_heartbeat_approval import _Child

    f, guard, owners, payload, credentials, budget, sample = switch_runtime
    guard.hold_exit = delayed_switch_exit
    guard.exit_confirmed = not delayed_switch_exit
    mr = f.site.register_device("Ground MR", kind="mr")
    mr_address = f.site.register_management_address(mr, "PRIMARY", "192.0.2.70")
    hb_device = f.site.register_device("Ground Heartbeat", kind="switch")
    hb_address = f.site.register_management_address(hb_device, "PRIMARY", "192.0.2.71")
    saved = {"site_id": f.site.site_id, "quick_ping": [], "syslog_enabled": False,
             "mr_mesh_link": [{"device_id": mr, "address_id": mr_address}],
             "heartbeat": [{"device_id": hb_device, "address_id": hb_address}], "period_seconds": 3600}
    switch_target = payload["switch_targets"][-1]
    if resident:
        switch_target = switch_target | {"role": "BACKUP", "address": "192.0.2.69"}
        saved["switch_targets"] = [switch_target | {key: int(switch_target[key]) for key in ("device_id", "address_id")}]
        enable_resident_journal(monkeypatch)
    with closing(f.site._open("history", writable=True)) as db, db:
        for schema in (foundation._MR_MESH_LINK_DDL, foundation._MR_MESH_HISTORY_RANGE_DDL,
                       foundation._HEARTBEAT_FACTS_DDL, foundation._HEARTBEAT_HISTORY_RANGE_DDL):
            db.execute(schema)
    save_unattended_plan(f.site, saved, None)
    payload = {**payload, "switch_targets": [switch_target],
               "mr_mesh_targets": [{key: str(value) for key, value in saved["mr_mesh_link"][0].items()}],
               "heartbeat_targets": [{key: str(value) for key, value in saved["heartbeat"][0].items()}]}
    for module in (hb, mesh, mr_approval, dispatch):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    for module in (hb, dispatch):
        publish = module._publish_approved_empty_pair
        monkeypatch.setattr(module, "_publish_approved_empty_pair",
                            lambda *a, _publish=publish, **kw: _publish(
                                *a, **kw, write_and_flush=lambda path, data: path.write_bytes(data)))
    for module in (mesh, heartbeat):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr("netconsole.application.rail_transit.v2_integer_heartbeat_desktop.runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(heartbeat, "_pin_tools", lambda _held: tmp_path / "synthetic-fping.exe")
    protected_profile = local_source._protected_profile

    @contextmanager
    def profile(path):
        with protected_profile(path) as control:
            control.canonical_root = path
            yield control

    monkeypatch.setattr(local_source, "_protected_profile", profile)
    monkeypatch.setattr(runtime_hb, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(mesh_cycles, "ProductSshCredentialStore", credentials)
    monkeypatch.setattr(ssh_credentials, "ProductSshCredentialStore", credentials)
    heartbeat_observed = Event()
    mr_entered, release_mr = Event(), Event()

    def fping(**kwargs):
        assert kwargs["target"] == "192.0.2.71"
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](json.dumps({"resp": {"host": kwargs["target"], "seq": 1, "rtt": 2.25}}).encode(),
                                        _STAMP, kwargs["timeout_ms"])
        heartbeat_observed.set()
        return iter(())

    @contextmanager
    def mr_session(slot, *, credential_provider, **_kwargs):
        assert slot.address == "192.0.2.70" and credential_provider(slot).slot is slot

        def output(command, **_kwargs):
            assert command == MR_MESH_COMMAND
            mr_entered.set()
            assert release_mr.wait(12)
            return _RESPONSE.decode()

        yield SimpleNamespace(host=slot.address, send_command_timing=output)

    monkeypatch.setattr(heartbeat, "run_fping_v5_json", fping)
    monkeypatch.setattr(mr_approval, "open_native_mr_mesh_ssh_session", mr_session)
    owners["MR_MESH_LINK"] = ProductRuntimeMeshCoordinator(f.runtime, "MR_MESH_LINK", budget=budget, sample=sample)
    with catalog.open_v2_persistent_catalog(
        f.runtime.enrollment, session_token=_TOKEN, launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment, runtime_admission=f.runtime,
        runtime_finite_owners=owners,
    ) as app, TestClient(app) as client:
        def request(method, path, **kwargs):
            return client.request(method, _GROUND + path, params=guard.scope, headers=guard.headers, **kwargs)

        def status():
            response = request("GET", "/status")
            assert response.status_code == 200, response.text
            return response.json()

        try:
            started = request("POST", "/start", json=payload)
            assert started.status_code == 202, started.text
            assert {row["owner"] for row in started.json()["start_results"]} == {"heartbeat", "switch_collection", "mr_mesh_link"}
            assert mr_entered.wait(5), (started.json()["start_results"], status()["mr_mesh_cycle"], status()["cycle"])
            assert heartbeat_observed.wait(5), (status()["heartbeat_batch"], status()["cycle"])
            _wait(status, lambda _: bool(guard.connections))
            assert status()["cycle"]["rounds_completed"] == 0
            assert set(status()["aggregate_reserved_owners"]) == {"mr_mesh_link", "heartbeat", "switch_lldp"}
            intent = f.runtime.read_resident_plan_intent()
            if resident:
                assert intent.action == "ACTIVE" and intent.mr_cycle is not None and intent.switch_cycle_id is not None
            else:
                assert intent is None
            release_mr.set()
            completed = _wait(status, lambda state: state["cycle"]["state"] in {"WAITING", "FAILED"})
            hb_result, sw_result = completed["cycle"]["last_results"]
            assert hb_result == {"owner": "heartbeat", "status": "PARTIAL"}
            generation = started.json()["cycle"]["generation"]
            stop = partial(request, "POST", "/cycle/stop", json={"generation": generation})
            if delayed_switch_exit:
                assert completed["cycle"]["rounds_completed"] == 0
                assert completed["cycle"]["fault"] == "SWITCH_ROUND_UNCONFIRMED"
                assert sw_result == {"owner": "switch_collection", "status": "UNCONFIRMED", "items": []}
                assert stop().status_code == 202
                guard.exit_confirmed = True
            else:
                assert completed["cycle"]["rounds_completed"] == 1, completed
                assert completed["mr_mesh_cycle"]["rounds_completed"] == 1
                assert completed["mr_mesh_cycle"]["last"]["outcome"] == "OBSERVED"
                assert sw_result["owner"] == "switch_collection" and sw_result["status"] == "COMPLETED"
            stopped = _wait(stop, lambda response: response.status_code == 200)
            assert stopped.json()["aggregate_reserved_owners"] == []
            assert stopped.json()["mr_mesh_cycle"]["active"] is False
            final_hb, final_switch = stopped.json()["cycle"]["last_results"]
            assert final_hb == hb_result
            if delayed_switch_exit:
                assert stopped.json()["cycle"]["fault"] == "SWITCH_ROUND_INCOMPLETE"
                assert final_switch["status"] == "PARTIAL"
                recovered, = final_switch["items"]
                assert recovered["session_id"] == guard.connections[0][1] and recovered["outcome"] == "FAILED"
            else:
                assert final_switch == sw_result
            assert f.runtime.read_resident_plan_intent() is None and read_unattended_plan(f.site) == saved
        finally:
            release_mr.set()
            guard.exit_confirmed = True
            _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)
