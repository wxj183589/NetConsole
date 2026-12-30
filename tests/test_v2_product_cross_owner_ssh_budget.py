"""Two formal Catalog collectors contend for one native SSH connection."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from io import StringIO
import json
import socket
from threading import BoundedSemaphore, Event

from fastapi.testclient import TestClient
import netmiko
import pytest

from netconsole.application.rail_transit import v2_persistent_switch_lldp as lldp
from netconsole.application.rail_transit import v2_persistent_switch_port_capture as port_raw
from netconsole.application.rail_transit import v2_persistent_switch_ports as ports
from netconsole.application.rail_transit import v2_switch_host_session
from netconsole.backend import v2_persistent_catalog as product
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend import v2_product_switch_lldp_approval as lldp_approval
from netconsole.backend import v2_product_switch_ports_approval as port_approval
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_collection_history_task, read_collection_task, validate_collection_history_tasks_binding,
)
from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
from netconsole.services import v2_native_ssh_budget
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_persistent_switch_lldp import _END, _HEADER, _ROW
from test_v2_persistent_switch_ports import _INTERFACE, _LLDP, _OPTICAL
from test_v2_product_runtime_optical import ordinary  # noqa: F401


@pytest.mark.parametrize("stop_waiter", [False, True], ids=["stop-holder", "stop-waiter"])
def test_lldp_and_port_inventory_share_ssh_slot_and_stop_independently(ordinary, monkeypatch, stop_waiter):  # noqa: F811
    site, runtime, launch = ordinary.site, ordinary.runtime, ordinary.launch
    holder_ip, waiter_ip = "192.0.2.81", "192.0.2.83"
    targets = []
    for ip in (holder_ip, waiter_ip):
        device = site.register_device(f"Switch {ip}", kind="switch")
        write_device_metadata(site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
        targets.append((device, site.register_management_address(device, "PRIMARY", ip)))
    for module in (lldp, port_raw, lldp_approval, port_approval):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    for module in (lldp, port_raw, ports, v2_switch_host_session):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    for module in (lldp, port_raw):
        def publish(*args, original=module._publish_approved_empty_pair, **kwargs):
            return original(*args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data))

        monkeypatch.setattr(module, "_publish_approved_empty_pair", publish)

    @contextmanager
    def live_scope(enrollment, **_kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    port_entered, ssh_waited, release_port = Event(), Event(), Event()

    class Slots(BoundedSemaphore):
        def acquire(self, blocking=True, timeout=None):
            acquired = super().acquire(blocking=blocking, timeout=timeout)
            if not acquired:
                ssh_waited.set()
            return acquired

    slots = Slots(1)
    monkeypatch.setattr(v2_native_ssh_budget, "_slots", slots)
    port_outputs = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))

    class Host:
        RETURN = "\n"
        protocol = "ssh"

        def __init__(self, *, host, sock, **_options):
            self.host, self.sock = host, sock

        def establish_connection(self):
            assert self.sock.fileno() != -1

        def write_channel(self, _text):
            pass

        def session_preparation(self):
            pass

        def clear_buffer(self, *, backoff):
            assert not backoff

        def disconnect(self):
            assert self.sock.fileno() == -1

        def send_command_timing(self, command, **_kwargs):
            if self.host == waiter_ip:
                assert command == lldp._LLDP_COMMAND
                return (_HEADER + _ROW + _END).decode()
            if command == ports._COMMANDS[0]:
                port_entered.set()
                assert release_port.wait(10)
            return port_outputs[command]

    monkeypatch.setattr(netmiko, "ConnectHandler", Host)
    budget = ResourceBudget()

    def sample():
        return ResourceSample(budget.disk_soft_bytes + 1)

    owners = {
        "SWITCH_PORT_INVENTORY": ProductRuntimeSwitchPortCoordinator(
            runtime, "SWITCH_PORT_INVENTORY", budget=budget, sample=sample),
        "SWITCH_LLDP": ProductRuntimeSwitchLldpCoordinator(runtime, "SWITCH_LLDP", budget=budget, sample=sample),
    }
    query = {"site_id": str(site.site_id), "requested_launch_id": launch}
    scope = {"site_id": str(site.site_id), "launch_id": launch}
    headers = {DESKTOP_SESSION_HEADER: "b" * 32}

    def dispatch(operation, request_header, token, target):
        device, address = target

        def private(command, **fields):
            output = StringIO()
            assert runtime_finite_private_command(
                {"command": command, "request_id": token, **fields}, coordinators=owners,
                site_id=site.site_id, launch_id=launch, running=lambda: True, output=output,
            )
            return json.loads(output.getvalue().splitlines()[-1])

        prepared = private("prepare-runtime-collection", operation=operation, **scope,
                           device_id=str(device), address_id=str(address))
        assert prepared["status"] == "prepared", prepared
        accepted = private(f"provide-{operation}-credential", scope=prepared["scope"],
                           port=22, username="fixture", password="synthetic")
        assert accepted["status"] == "accepted", accepted
        return (f"/api/v2/integer/catalog/{operation}/collect",
                query | {"device_id": str(device), "address_id": str(address)}, headers | {request_header: token})

    holder = dispatch("switch-port-inventory", "x-netconsole-switch-port-request", "a" * 32, targets[0])
    waiter = dispatch("switch-lldp", "x-netconsole-switch-request", "b" * 32, targets[1])
    dials = []
    with ExitStack() as sockets:
        def connect(endpoint, *, timeout):
            assert endpoint in {(holder_ip, 22), (waiter_ip, 22)} and timeout > 0
            if endpoint[0] == waiter_ip:
                assert dials[0][1].fileno() == -1, "LLDP dialed before the port inventory connection closed"
            owned, peer = socket.socketpair()
            sockets.enter_context(owned)
            sockets.enter_context(peer)
            peer.settimeout(1)
            dials.append((endpoint[0], owned, peer))
            return owned

        monkeypatch.setattr(socket, "create_connection", connect)
        with product.open_v2_persistent_catalog(
            runtime.enrollment, session_token="b" * 32, launch_id=launch,
            live_static_enrollment=runtime.live_static_enrollment, runtime_admission=runtime,
            runtime_finite_owners=owners,
        ) as app, TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as executor:
            def post(selection, suffix=""):
                path, params, request_headers = selection
                return client.post(path + suffix, params=params, headers=request_headers)

            port_future = executor.submit(post, holder)
            try:
                assert port_entered.wait(5), "port inventory never opened its SSH command"
                lldp_future = executor.submit(post, waiter)
                assert ssh_waited.wait(5), "LLDP never waited for the occupied native SSH slot"
                assert [ip for ip, _, _ in dials] == [holder_ip]
                ready = client.get("/api/v2/integer/ready", headers=headers).json()
                assert ready["collection_finite_budget"]["dispatched_slots"] == 1
                assert ready["collection_finite_budget"]["pending_tickets"] == 1
                assert ready["collection_finite_budget"]["reserved_raw_bytes"] == 8 * 1024 * 1024
                active = client.get("/api/v2/integer/unattended/tasks", params=scope, headers=headers).json()
                port_task, = active["switch_port_tasks"]
                lldp_run = next(run for run in active["other_runs"] if run["owner"] == "switch_lldp")
                lldp_task, = lldp_run["tasks"]
                assert port_task["state"] == "RUNNING"
                assert lldp_task["state"] == "ADMITTED"
                assert port_task["session_id"] != lldp_task["session_id"]
                cancelled = post(waiter if stop_waiter else holder, "/stop")
                assert cancelled.status_code in {200, 202}, cancelled.text
                expected = lldp_task if stop_waiter else port_task
                assert str(cancelled.json()["task_id"]) == str(expected["task_id"])
                assert str(cancelled.json()["session_id"]) == str(expected["session_id"])
                if stop_waiter:
                    lldp_future.result(timeout=5)
                    assert not port_future.done() and dials[0][1].fileno() != -1
                else:
                    assert cancelled.json()["drain"] == "DRAIN_PENDING"
                    assert not lldp_future.done()
                assert [ip for ip, _, _ in dials] == [holder_ip]
            finally:
                release_port.set()

            port_result, lldp_result = port_future.result(timeout=8), lldp_future.result(timeout=8)
            observed = port_result if stop_waiter else lldp_result
            assert observed.status_code == 200 and observed.json()["status"] == "observed", observed.text
            stopped = post(waiter if stop_waiter else holder, "/stop")
            assert stopped.status_code == 200 and stopped.json()["drain"] == "DRAINED", stopped.text
            for recorded, state in (
                (port_task, "COMPLETED" if stop_waiter else "RAW_ONLY"),
                (lldp_task, "CANCELLED" if stop_waiter else "COMPLETED"),
            ):
                task_id, session_id = int(recorded["task_id"]), int(recorded["session_id"])
                with runtime.hold_site() as (held_site, _, _):
                    task = read_collection_task(held_site, task_id)
                    history = read_collection_history_task(held_site, task_id)
                    validate_collection_history_tasks_binding(held_site, (history,))
                assert (task.state, task.session_id) == (state, session_id)
                outcome = "OBSERVED" if state == "COMPLETED" else state
                assert (history.outcome, history.session_id) == (outcome, session_id)
                raw_response = client.get(f"/api/v2/integer/collection-history/{task_id}/raw", params=query, headers=headers)
                if state == "CANCELLED":
                    assert history.raw_locator is None and raw_response.status_code != 200
                else:
                    assert history.raw_locator and raw_response.status_code == 200 and raw_response.content

            assert [ip for ip, _, _ in dials] == ([holder_ip] if stop_waiter else [holder_ip, waiter_ip])
            if stop_waiter:
                replacement = dispatch("switch-lldp", "x-netconsole-switch-request", "c" * 32, targets[1])
                continued = post(replacement)
                assert continued.status_code == 200 and continued.json()["status"] == "observed", continued.text
                assert str(continued.json()["task_id"]) != str(lldp_task["task_id"])
            assert [ip for ip, _, _ in dials] == [holder_ip, waiter_ip]
            assert all(owned.fileno() == -1 and peer.recv(1) == b"" for _, owned, peer in dials)
            assert slots.acquire(blocking=False), "native SSH slot was not returned"
            slots.release()
            ready = client.get("/api/v2/integer/ready", headers=headers).json()
            assert ready["collection_finite_budget"]["dispatched_slots"] == 0
            assert ready["collection_finite_budget"]["reserved_raw_bytes"] == 0
            assert runtime.collector_guard_drained
