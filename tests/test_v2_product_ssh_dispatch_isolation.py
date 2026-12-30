"""Catalog probe and listener progress with all native SSH slots reserved."""
import json
import socket
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from io import StringIO
from threading import Event, current_thread
from time import monotonic
from types import SimpleNamespace

import netmiko
import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import (
    v2_persistent_ac_mesh_link as ac_mesh_raw,
    v2_persistent_heartbeat_desktop as heartbeat,
    v2_persistent_mr_mesh_link as mr_mesh_raw,
    v2_persistent_quick_ping_facts as qp_facts,
    v2_persistent_quick_ping_native as qp_native,
    v2_persistent_quick_ping_raw as qp_raw,
    v2_persistent_quick_ping_raw_provision as qp_provision,
    v2_persistent_quick_ping_runner as qp_runner,
    v2_persistent_switch_lldp as lldp,
    v2_persistent_switch_port_capture as port_raw,
    v2_persistent_switch_ports as ports,
    v2_switch_host_session,
)
from netconsole.backend import (
    electron_integer_quick_ping as qp_desktop,
    v2_persistent_collection_admission as finite_admission,
    v2_product_ac_mesh_approval as ac_mesh,
    v2_product_mesh_cycle as mesh_cycles,
    v2_product_mr_mesh_approval as mr_mesh,
    v2_product_mr_mesh_dispatch as mr_mesh_dispatch,
    v2_product_runtime_admission as admission,
    v2_product_runtime_syslog_history as syslog_history,
    v2_product_switch_lldp_approval as lldp_approval,
    v2_product_switch_ports_approval as port_approval,
)
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator, runtime_finite_private_command
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import Pressure, ResourceAction, ResourceBudget, ResourceSample
from netconsole.core.v2_collection_scheduler import (
    CollectionPrelaunchResourceBlocked, CollectionScheduler, ScheduleAdmission,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_collection_history_task, read_collection_task, validate_collection_history_tasks_binding,
)
from netconsole.repositories.v2_persistent_device_metadata import save_confirmed_device_metadata
from netconsole.services import v2_native_ssh_budget as budget
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig

import test_v2_product_runtime_heartbeat as hb_test
import test_v2_product_runtime_syslog as ground
from test_v2_persistent_collector_lease import _RAW_TIME
from test_v2_persistent_ac_mesh_link import _RESPONSE as _AC_MESH_RESPONSE
from test_v2_persistent_heartbeat import _STAMP
from test_v2_persistent_mr_mesh_link import MR_MESH_COMMAND, _RESPONSE as _MR_MESH_RESPONSE
from test_v2_persistent_switch_lldp import _END, _HEADER, _ROW
from test_v2_product_heartbeat_approval import _Child, _wait
from test_v2_product_quick_ping_native_control import _acl, control_temp, windows_control  # noqa: F401
from test_v2_product_runtime_heartbeat import enrolled  # noqa: F401


def _prepare_synthetic_product(monkeypatch, tmp_path, enrollment_fixture):
    seed = hb_test.seed_runtime_heartbeat_catalog

    def seed_catalog(directory):
        seed(directory)
        with closing(sqlite3.connect(directory / "static.sqlite3")) as db, db:
            db.execute("INSERT INTO devices(device_id,name,kind) VALUES(55,'fourth','switch')")
            db.execute("INSERT INTO management_addresses VALUES(25,55,'PRIMARY','192.0.2.5')")
            for device_id in (11, 33):
                save_confirmed_device_metadata(db, device_id, values=("H3C", None, None), expected_updated_at_ns=None)

    monkeypatch.setattr(hb_test, "seed_runtime_heartbeat_catalog", seed_catalog)
    owned, leaf, _, pin, protected = ground.runtime_site_fixture(
        monkeypatch, tmp_path, enrollment_fixture, writable_receipt=True, extra_devices=True,
    )
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (ground.raw, ground.history, ground.segment, qp_facts, qp_raw, qp_runner, qp_provision,
                   lldp, port_raw, lldp_approval, port_approval):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (lldp, port_raw, lldp_approval, port_approval):
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    for module in (ground.raw, ground.evidence, qp_raw, qp_provision, admission):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    for module in (ground.segment, lldp, port_raw):
        def publish(*args, original=module._publish_approved_empty_pair, **kwargs):
            return original(*args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data))
        monkeypatch.setattr(module, "_publish_approved_empty_pair", publish)
    for module in (ground.evidence, syslog_history):
        monkeypatch.setattr(module, "_protected_profile", protected)
    for module in (lldp, port_raw, ports, v2_switch_host_session, qp_desktop, qp_native):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    return owned, leaf, pin


def _observe_probe_processes(monkeypatch):
    started = {"quick_ping": Event(), "heartbeat": Event()}

    class QuickChild:
        def records(self):
            started["quick_ping"].set()
            for sequence in range(3):
                payload = {"resp": {"host": "192.0.2.4", "seq": sequence, "size": 72, "rtt": .1}}
                yield (json.dumps(payload) + "\n").encode(), _RAW_TIME, 100
            payload = {"summary": {"host": "192.0.2.4", "xmt": 3, "rcv": 3, "loss": 0}}
            yield (json.dumps(payload) + "\n").encode(), "2026-12-21T00:01:01.123+08:00", 100

        def request_stop(self):
            pass

        def finish(self):
            return 0

    def fping(**kwargs):
        assert kwargs["target"] == "192.0.2.5"
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](b'{"resp":{"host":"192.0.2.5","seq":1,"rtt":4.25}}',
                                        _STAMP, kwargs["timeout_ms"])
        started["heartbeat"].set()
        assert kwargs["stop_event"].wait(10)
        return iter(())

    monkeypatch.setattr(qp_native, "_spawn_desktop", lambda *_: QuickChild())
    monkeypatch.setattr(heartbeat, "run_fping_v5_json", fping)
    return started


@windows_control
def test_waiting_ssh_owners_leave_catalog_probe_slots_and_syslog_live(
    monkeypatch, tmp_path, enrolled, control_temp, record_property,  # noqa: F811
):
    owned, leaf, _ = _prepare_synthetic_product(monkeypatch, tmp_path, enrolled)
    process_started = _observe_probe_processes(monkeypatch)
    resource_budget = ResourceBudget()
    assert resource_budget.max_connections == 16
    owners = {
        "SWITCH_PORT_INVENTORY": ProductRuntimeSwitchPortCoordinator(
            owned, "SWITCH_PORT_INVENTORY", budget=resource_budget,
            sample=lambda: ResourceSample(resource_budget.disk_soft_bytes + 1)),
        "SWITCH_LLDP": ProductRuntimeSwitchLldpCoordinator(
            owned, "SWITCH_LLDP", budget=resource_budget,
            sample=lambda: ResourceSample(resource_budget.disk_soft_bytes + 1)),
    }
    url = "/api/v2/integer/"
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    finite_scope = {"site_id": scope["site_id"], "requested_launch_id": scope["launch_id"]}

    def prepare(operation, header, target, token):
        def private(command, **fields):
            output = StringIO()
            assert runtime_finite_private_command(
                {"command": command, "request_id": token, **fields}, coordinators=owners,
                site_id=owned.enrollment.site_id, launch_id=owned.launch_id, running=lambda: True, output=output,
            )
            return json.loads(output.getvalue().splitlines()[-1])
        prepared = private("prepare-runtime-collection", operation=operation, **scope, **target)
        assert prepared["status"] == "prepared", prepared
        accepted = private(f"provide-{operation}-credential", scope=prepared["scope"],
                           port=22, username="fixture", password="synthetic")
        assert accepted["status"] == "accepted", accepted
        return url + f"catalog/{operation}/collect", finite_scope | target, headers | {header: token}

    sockets = []
    connect = socket.create_connection

    def observed_socket(address, *, timeout):
        if address != ("192.0.2.3", 22):
            assert address[0] == "127.0.0.1", address
            return connect(address, timeout=timeout)
        native, peer = socket.socketpair()
        peer.settimeout(2)
        sockets.append((native, peer))
        return native

    class Host:
        RETURN = "\n"
        protocol = "ssh"

        def __init__(self, *, host, sock, **_):
            self.host = host
            self.sock = sock

        def establish_connection(self):
            assert self.sock.fileno() >= 0

        def write_channel(self, _):
            pass

        def session_preparation(self):
            pass

        def clear_buffer(self, *, backoff):
            assert not backoff

        def disconnect(self):
            assert self.sock.fileno() == -1

        def send_command_timing(self, command, **_):
            assert command == lldp._LLDP_COMMAND
            return (_HEADER + _ROW + _END).decode()

    monkeypatch.setattr(netmiko, "ConnectHandler", Host)
    monkeypatch.setattr(socket, "create_connection", observed_socket)
    _acl(control_temp)
    observations = {}
    lease_stop = Event()
    with budget.bind_operator_native_ssh_budget(control_temp), ExitStack() as leases:
        releases = [budget.reserve_native_ssh_slot(lease_stop, wait=False) for _ in range(16)]
        for release in releases:
            leases.callback(release)
        with ground.catalog.open_v2_persistent_catalog(
            owned.enrollment, session_token=headers["x-netconsole-session"], launch_id=owned.launch_id,
            runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
            runtime_finite_owners=owners,
        ) as app, TestClient(app) as client, ThreadPoolExecutor(max_workers=4) as pool:
            def get(path, *, finite=False):
                response = client.get(url + path, params=finite_scope if finite else scope, headers=headers)
                assert response.status_code == 200, response.text
                return response.json()

            def post(path, payload=None):
                return client.post(url + path, params=scope, headers=headers, json=payload)

            def exec_switch(prepared, suffix=""):
                path, params, request_headers = prepared
                return client.post(path + suffix, params=params, headers=request_headers)

            def scheduler():
                return get("ready")["collection_finite_budget"]

            assert post("runtime/local-source", {"device_id": "11", "address_id": "22"}).is_success
            config = SyslogListenerConfig("127.0.0.1", ground._port(), True, True)
            revision = get("syslog/config")["saved_listener"]["revision"]
            saved = client.put(url + "syslog/config", params=scope, headers=headers,
                               json=config.as_settings() | {"expected_revision": revision})
            assert saved.is_success, saved.text
            opened = post("syslog/reopen")
            assert opened.is_success, opened.text
            port = prepare("switch-port-inventory", "x-netconsole-switch-port-request",
                           {"device_id": "11", "address_id": "21"}, "c" * 32)
            neighbor = prepare("switch-lldp", "x-netconsole-switch-request",
                               {"device_id": "33", "address_id": "23"}, "d" * 32)
            ports_result = pool.submit(exec_switch, port)
            lldp_result = pool.submit(exec_switch, neighbor)
            try:
                _wait(lambda: scheduler()["pending_tickets"] == 2)
                observations["ssh_waiting"] = scheduler()
                assert observations["ssh_waiting"]["dispatched_slots"] == 0
                assert observations["ssh_waiting"]["reserved_raw_bytes"] == 8 * 1024 * 1024
                active = get("unattended/tasks")
                port_task, = active["switch_port_tasks"]
                lldp_task, = next(run["tasks"] for run in active["other_runs"] if run["owner"] == "switch_lldp")
                assert port_task["state"] == lldp_task["state"] == "ADMITTED"
                observations["ssh_tasks"] = [port_task, lldp_task]

                target = {"device_id": "44", "address_id": "24"}
                pulse_target = {"device_id": "55", "address_id": "25"}
                pulse = post("heartbeat/start", pulse_target)
                assert pulse.status_code == 202, pulse.text
                assert process_started["heartbeat"].wait(3)
                ping = post("quick-ping/start", target)
                assert ping.is_success, ping.text
                assert process_started["quick_ping"].is_set()
                observations["quick_ping_with_16_ssh_leases"] = ping.json()
                observations["heartbeat_with_16_ssh_leases"] = pulse.json()
                ping_ids = {key: ping.json()[key] for key in ("task_id", "session_id")}
                ping_history = client.get(url + "quick-ping/history", params=scope | ping_ids, headers=headers)
                assert ping_history.is_success, ping_history.text
                assert {key: ping_history.json()[key] for key in ping_ids} == ping_ids
                assert len(ping_history.json()["facts"]) == 3
                assert not sockets and not ports_result.done() and not lldp_result.done()
                with pytest.raises(RuntimeError, match="native SSH connection budget unavailable"):
                    budget.reserve_native_ssh_slot(lease_stop, wait=False)

                address = ("127.0.0.1", config.port)
                with socket.create_connection(address, timeout=2) as sender, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                    message = b"<34>Dec 22 12:00:00 host saturation-tcp"
                    sender.sendall(str(len(message)).encode() + b" " + message)
                    udp.sendto(b"<34>Dec 22 12:00:00 host saturation-udp", address)
                _wait(lambda: get("syslog/status")["storage"]["sealed_records"] == 2)
                observations["syslog_while_ssh_waiting"] = get("syslog/status")["storage"]
                stopped_heartbeat = post("heartbeat/stop")
                assert stopped_heartbeat.is_success, stopped_heartbeat.text
                heartbeat_facts = get("heartbeat/facts")
                assert heartbeat_facts["count"] == 1
                observations["heartbeat_facts_after_drain"] = heartbeat_facts["facts"]

                started = monotonic()
                cancelled = exec_switch(port, "/stop")
                assert cancelled.status_code == 200 and cancelled.json()["drain"] == "DRAINED", cancelled.text
                assert str(cancelled.json()["task_id"]) == str(port_task["task_id"])
                assert str(cancelled.json()["session_id"]) == str(port_task["session_id"])
                assert ports_result.result(timeout=3).status_code == 503
                observations["cancel_without_ssh_release_ms"] = round((monotonic() - started) * 1000)
                assert not sockets and not lldp_result.done()
                releases[-1]()
                observed = lldp_result.result(timeout=5)
                assert observed.is_success and observed.json()["status"] == "observed", observed.text
                assert len(sockets) == 1 and sockets[0][0].fileno() == -1 and sockets[0][1].recv(1) == b""
                observations["lldp_after_one_ssh_lease_released"] = observed.json()
                returned_slot = budget.reserve_native_ssh_slot(lease_stop, wait=False)
                leases.callback(returned_slot)
                monkeypatch.setattr(finite_admission, "_QUEUE_START_SECONDS", 0.3)
                expired = prepare("switch-port-inventory", "x-netconsole-switch-port-request",
                                  {"device_id": "11", "address_id": "21"}, "e" * 32)
                expired_task = next(task for task in get("unattended/tasks")["switch_port_tasks"] if task["state"] == "ADMITTED")
                elapsed = monotonic()
                request = exec_switch(expired)
                observations["expired_ssh_http_ms"] = round((monotonic() - elapsed) * 1000)
                assert request.status_code == 503
                assert request.json()["detail"] == "collection queue start deadline exceeded"
                assert len(sockets) == 1 and expired_task["task_id"] != port_task["task_id"]
                assert scheduler()["pending_tickets"] == 0
                for task_row, state, outcome in (
                    (port_task, "CANCELLED", "CANCELLED"),
                    (lldp_task, "COMPLETED", "OBSERVED"),
                    (expired_task, "CANCELLED", "CANCELLED"),
                ):
                    task_id, session_id = int(task_row["task_id"]), int(task_row["session_id"])
                    with owned.hold_site() as (site, _, _):
                        task = read_collection_task(site, task_id)
                        history = read_collection_history_task(site, task_id)
                        validate_collection_history_tasks_binding(site, (history,))
                    assert (task.state, task.session_id, history.outcome, history.session_id) == (state, session_id, outcome, session_id)
                    assert bool(history.raw_locator) == (state == "COMPLETED")
                syslog_run = next(run for run in get("unattended/tasks")["other_runs"] if run["owner"] == "syslog")
                exact_stop = client.post(url + f"unattended/syslog-runs/{syslog_run['run_id']}/stop",
                                         params=scope | {"session_id": str(syslog_run["session_id"])}, headers=headers)
                assert exact_stop.is_success, exact_stop.text
                observations["syslog_stopped_exactly"] = exact_stop.json()
                assert exact_stop.json()["drain"] == "DRAINED" and exact_stop.json()["archive_confirmed"] is True
                low, high = ground.runtime_syslog_test_receive_bounds(leaf)
                replay = client.get(url + "history-index/syslog-facts", params=finite_scope | {
                    "device_id": "11", "address_id": "22", "received_from_ns": str(low),
                    "received_before_ns": str(high + 1), "limit": 2,
                }, headers=headers)
                assert replay.is_success, replay.text
                assert {row["transport"] for row in replay.json()["items"]} == {"TCP", "UDP"}
                observations["syslog_history"] = replay.json()["items"]
                observations["drained"] = scheduler()
                assert all(observations["drained"][key] == 0 for key in
                           ("dispatched_slots", "pending_tickets", "parked_native_slots", "reserved_raw_bytes"))
                assert owned.collector_guard_drained
            finally:
                for release in releases:
                    release()
                for native, peer in sockets:
                    native.close()
                    peer.close()
        returned_slot()
        with ExitStack() as return_check:
            for _ in range(16):
                return_check.callback(budget.reserve_native_ssh_slot(lease_stop, wait=False))
    record_property("native_ssh_dispatch_isolation", json.dumps(observations, sort_keys=True))


@windows_control
def test_shutdown_before_owner_start_releases_reserved_native_connection(control_temp):  # noqa: F811
    sampling_dispatch = Event()
    finish_sampling = Event()

    def sample():
        if sampling_dispatch.is_set():
            assert finish_sampling.wait(3)
            return Pressure(ResourceAction.STOP_CAPTURE, ("SYNTHETIC_PRESSURE",))
        return Pressure(ResourceAction.NORMAL, ())

    def reserve(stop):
        scope = budget.try_reserve_native_ssh_dispatch(stop)
        assert scope is not None
        sampling_dispatch.set()
        return scope

    _acl(control_temp)
    with budget.bind_operator_native_ssh_budget(control_temp), ExitStack() as leases:
        stop = Event()
        for _ in range(ResourceBudget().max_connections - 1):
            leases.callback(budget.reserve_native_ssh_slot(stop, wait=False))
        scheduler = CollectionScheduler(resource_probe=sample)
        try:
            admission, future = scheduler.submit(
                "ssh", "device", lambda _: pytest.fail("owner started under pressure"),
                reserve_dispatch=reserve,
            )
            assert admission == ScheduleAdmission.ACCEPTED and future is not None
            assert sampling_dispatch.wait(3)
            with pytest.raises(RuntimeError, match="native SSH connection budget unavailable"):
                budget.reserve_native_ssh_slot(stop, wait=False)
            scheduler.shutdown(wait=False)
            finish_sampling.set()
            with pytest.raises(CollectionPrelaunchResourceBlocked):
                future.result(timeout=3)
            leases.callback(budget.reserve_native_ssh_slot(stop, wait=False))
            assert scheduler.active_count == scheduler.pending_count == 0
        finally:
            finish_sampling.set()
            scheduler.shutdown()


@windows_control
@pytest.mark.parametrize("kind,stop_at", [("ac", None), ("mr", None), ("mr", "queued"), ("mr", "prelaunch")])
def test_managed_mesh_cycle_keeps_original_ticket_after_queue_deadline(
    monkeypatch, tmp_path, enrolled, control_temp, kind, stop_at,  # noqa: F811
):
    runtime, leaf, pin = _prepare_synthetic_product(monkeypatch, tmp_path, enrolled)
    with closing(sqlite3.connect(leaf / "static.sqlite3")) as db, db:
        db.execute("UPDATE devices SET kind=? WHERE device_id=33", (kind,))
    scope = {"site_id": str(runtime.enrollment.site_id), "launch_id": runtime.launch_id}
    params = {"site_id": scope["site_id"], "requested_launch_id": scope["launch_id"]}
    headers = {"x-netconsole-session": "a" * 32}
    route = f"{kind}-mesh-link"
    operation = f"{kind.upper()}_MESH_LINK"
    cycle_id = "d" * 32
    target = {"device_id": "33", "address_id": "23", "role": "PRIMARY", "address": "192.0.2.3"}
    exhausted = Event()
    capture_started = Event()
    reservation_acquired = Event()
    prelaunch = Event()
    release_prelaunch = Event()
    reserve = finite_admission._reserve_catalog_ssh_dispatch
    sample = finite_admission.CatalogRuntimeResourceProbe.__call__

    def observe_reservation(stop):
        scope = reserve(stop)
        if scope is None:
            exhausted.set()
        else:
            reservation_acquired.set()
        return scope

    def sample_before_owner(probe):
        if stop_at == "prelaunch" and reservation_acquired.is_set() and current_thread().name.startswith("v2-collection-"):
            prelaunch.set()
            assert release_prelaunch.wait(4)
        return sample(probe)

    class CredentialStore:
        def __init__(self, owner_runtime):
            assert owner_runtime is runtime

        def status(self, device, address):
            assert (device, address) == (33, 23)
            return {"configured": True, "unreadable": False, "role": "PRIMARY",
                    "address": target["address"], "scope_key": "fixture"}

        def resolve(self, device, address, expected_scope):
            assert expected_scope == self.status(device, address)["scope_key"]
            return SimpleNamespace(port=22, username="fixture", password="synthetic")

    calls = []

    def send_command(command, **_):
        calls.append(command)
        assert command == (ac_mesh_raw.C08_MESH_V9 if kind == "ac" else MR_MESH_COMMAND)
        capture_started.set()
        return _AC_MESH_RESPONSE if kind == "ac" else _MR_MESH_RESPONSE.decode()

    @contextmanager
    def open_session(slot, *, credential_provider, budget, sample, stop):
        assert credential_provider(slot).slot == slot
        yield SimpleNamespace(host=target["address"], send_command_timing=send_command)

    approval = ac_mesh if kind == "ac" else mr_mesh
    raw = ac_mesh_raw if kind == "ac" else mr_mesh_raw
    raw_setup = ac_mesh_raw if kind == "ac" else mr_mesh_dispatch
    for module in (raw, approval, raw_setup):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = raw_setup._publish_approved_empty_pair
    monkeypatch.setattr(raw_setup, "_publish_approved_empty_pair", lambda *args, **kwargs:
                        publish(*args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data)))
    monkeypatch.setattr(approval, f"open_native_{kind}_mesh_ssh_session", open_session)
    monkeypatch.setattr(mesh_cycles, "ProductSshCredentialStore", CredentialStore)
    monkeypatch.setattr(finite_admission, "_QUEUE_START_SECONDS", 0.3)
    monkeypatch.setattr(finite_admission, "_reserve_catalog_ssh_dispatch", observe_reservation)
    monkeypatch.setattr(finite_admission.CatalogRuntimeResourceProbe, "__call__", sample_before_owner)
    resource_budget = ResourceBudget()
    owner = ProductRuntimeMeshCoordinator(runtime, operation, budget=resource_budget,
                                          sample=lambda: ResourceSample(resource_budget.disk_soft_bytes + 1))
    owners = {operation: owner}
    _acl(control_temp)
    with budget.bind_operator_native_ssh_budget(control_temp), ExitStack() as leases:
        releases = [budget.reserve_native_ssh_slot(Event(), wait=False) for _ in range(resource_budget.max_connections)]
        for release in releases:
            leases.callback(release)
        with ground.catalog.open_v2_persistent_catalog(
            runtime.enrollment, session_token=headers["x-netconsole-session"], launch_id=runtime.launch_id,
            runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment, runtime_finite_owners=owners,
        ) as app, TestClient(app) as client, ExitStack() as cycle_cleanup:
            assert client.post("/api/v2/integer/runtime/local-source", params=scope, headers=headers,
                               json={"device_id": "11", "address_id": "21"}).is_success
            output = StringIO()
            assert mesh_cycles.runtime_mesh_cycle_private_command(
                {"command": "start-mesh-cycle", "operation": route, "request_id": cycle_id,
                 "period_seconds": 30, "target": target, **scope},
                coordinators=owners, site_id=runtime.enrollment.site_id, launch_id=runtime.launch_id,
                running=lambda: True, output=output,
            )
            assert json.loads(output.getvalue())["status"] == "accepted"

            def finish_cycle():
                release_prelaunch.set()
                owner.cycle.stop(cycle_id)
                _wait(lambda: owner.cycle.shutdown_drained)

            cycle_cleanup.callback(finish_cycle)
            assert exhausted.wait(2)
            assert not capture_started.wait(0.6)
            with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
                (task_id, session_id, state), = db.execute(
                    "SELECT task_id,session_id,state FROM tasks JOIN sessions USING(task_id)",
                ).fetchall()
            assert state == "ADMITTED"
            scheduler = client.get("/api/v2/integer/ready", headers=headers).json()["collection_finite_budget"]
            assert (scheduler["pending_tickets"], scheduler["dispatched_slots"]) == (1, 0)
            cycle_path = f"/api/v2/integer/catalog/mesh-cycle/{route}"
            if stop_at != "queued":
                releases[-1]()
            if stop_at == "prelaunch":
                assert prelaunch.wait(3) and not capture_started.is_set()
                scheduler = client.get("/api/v2/integer/ready", headers=headers).json()["collection_finite_budget"]
                assert (scheduler["pending_tickets"], scheduler["dispatched_slots"]) == (0, 1)
                assert scheduler["reserved_raw_bytes"] == 4 * 1024 * 1024
            if stop_at is None:
                assert capture_started.wait(3)
                _wait(lambda: owner.cycle.snapshot()["rounds_completed"] == 1)
            response = client.post(cycle_path + "/stop", params=params | {"cycle_id": cycle_id}, headers=headers)
            assert response.is_success, response.text
            release_prelaunch.set()
            _wait(lambda: owner.cycle.shutdown_drained)
            assert owner.cycle.snapshot()["rounds_started"] == 1
            assert owner.cycle.snapshot()["rounds_completed"] == 1
            assert len(calls) == (1 if stop_at is None else 0)
            with runtime.hold_site() as (site, _, _):
                task = read_collection_task(site, task_id)
                history = read_collection_history_task(site, task.task_id)
                validate_collection_history_tasks_binding(site, (history,))
            expected = ("COMPLETED", "OBSERVED") if stop_at is None else ("CANCELLED", "CANCELLED")
            assert (task.state, history.outcome) == expected
            assert task.session_id == history.session_id == session_id
            assert bool(history.raw_locator) == (stop_at is None)
            with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
                assert db.execute("SELECT task_id FROM tasks").fetchall() == [(task_id,)]
            scheduler = client.get("/api/v2/integer/ready", headers=headers).json()["collection_finite_budget"]
            assert all(scheduler[key] == 0 for key in ("pending_tickets", "dispatched_slots", "reserved_raw_bytes"))
            if stop_at != "queued":
                leases.callback(budget.reserve_native_ssh_slot(Event(), wait=False))
