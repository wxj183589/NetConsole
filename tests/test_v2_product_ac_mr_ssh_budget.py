"""AC/FIT-AP and MR Mesh-Link Owners contend for the same native SSH slot."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from functools import partial
from io import StringIO
import json
import socket
from threading import BoundedSemaphore, Event

from fastapi.testclient import TestClient
import netmiko
import pytest

from netconsole.application.rail_transit import v2_ac_resource_host_session as ac_host
from netconsole.application.rail_transit import v2_mr_mesh_host_session as mr_host
from netconsole.application.rail_transit import v2_persistent_ac_resources as ac_raw
from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as capture
from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as mr_raw
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_ac_resources_approval as ac_approval
from netconsole.backend import v2_product_mr_mesh_approval as mr_approval
from netconsole.backend import v2_product_mr_mesh_dispatch as mr_dispatch
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator, runtime_finite_private_command
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_integer_foundation import _MR_MESH_HISTORY_RANGE_DDL, _MR_MESH_LINK_DDL
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_collection_history_task, read_collection_task, validate_collection_history_tasks_binding,
)
from netconsole.services import v2_native_ssh_budget
from netconsole.services.online_mr.v2_native_mesh_projection import MR_MESH_COMMAND
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_persistent_mr_mesh_link import _RESPONSE
from test_v2_product_runtime_ac_resources import _OUTPUTS
from test_v2_product_runtime_optical import ordinary  # noqa: F401


@pytest.mark.parametrize("stop_waiter", [False, True], ids=["cancel-ac-holder", "cancel-mr-waiter"])
def test_ac_resources_and_mr_mesh_share_ssh_slot(ordinary, monkeypatch, stop_waiter):  # noqa: F811
    site, runtime, launch = ordinary.site, ordinary.runtime, ordinary.launch
    ac_ip, mr_ip = "192.0.2.45", "192.0.2.82"
    ac = ordinary.ac
    ac_address = site.register_management_address(ac, "BACKUP", ac_ip)
    mr = site.register_device("MR", kind="mr")
    mr_address = site.register_management_address(mr, "PRIMARY", mr_ip)
    with closing(site._open("history", writable=True)) as db, db:
        db.execute(_MR_MESH_LINK_DDL)
        db.execute(_MR_MESH_HISTORY_RANGE_DDL)

    for module in (ac_host, ac_approval, ac_raw, mr_host, mr_approval, mr_dispatch, mr_raw):
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    for module in (ac_approval, ac_raw, mr_approval, mr_dispatch, mr_raw):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
    for module in (ac_host, ac_raw, capture, mr_host, mr_raw):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    for module in (ac_raw, mr_dispatch):
        monkeypatch.setattr(module, "_publish_approved_empty_pair", partial(
            module._publish_approved_empty_pair, write_and_flush=lambda path, data: path.write_bytes(data),
        ))

    @contextmanager
    def live_scope(_enrollment, **_kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", live_scope)
    ac_entered, mr_waited, release_ac = Event(), Event(), Event()
    first_ac_command = capture.FIT_AP_RESOURCE_COMMANDS[0]

    class Slots(BoundedSemaphore):
        def acquire(self, blocking=True, timeout=None):
            acquired = super().acquire(blocking=blocking, timeout=timeout)
            if not acquired:
                mr_waited.set()
            return acquired

    slots = Slots(1)
    monkeypatch.setattr(v2_native_ssh_budget, "_slots", slots)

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
            if self.host == mr_ip:
                assert command == MR_MESH_COMMAND
                return _RESPONSE.decode()
            if command == first_ac_command:
                ac_entered.set()
                assert release_ac.wait(10)
            return _OUTPUTS[command]

    monkeypatch.setattr(netmiko, "ConnectHandler", Host)
    budget = ResourceBudget()

    def sample():
        return ResourceSample(budget.disk_soft_bytes + 1)

    owners = {
        "AC_FIT_AP_RESOURCES": ProductRuntimeAcResourceCoordinator(
            runtime, "AC_FIT_AP_RESOURCES", budget=budget, sample=sample,
        ),
        "MR_MESH_LINK": ProductRuntimeMeshCoordinator(runtime, "MR_MESH_LINK", budget=budget, sample=sample),
    }
    scope = {"site_id": str(site.site_id), "launch_id": launch}
    query = {"site_id": str(site.site_id), "requested_launch_id": launch}
    headers = {DESKTOP_SESSION_HEADER: "b" * 32}

    def prepare(operation, token, device_key, device, address, request_header):
        def private(command, **fields):
            output = StringIO()
            assert runtime_finite_private_command(
                {"command": command, "request_id": token, **fields}, coordinators=owners,
                site_id=site.site_id, launch_id=launch, running=lambda: True, output=output,
            )
            return json.loads(output.getvalue())

        prepared = private("prepare-runtime-collection", operation=operation, **scope,
                           device_id=str(device), address_id=str(address))
        assert prepared["status"] == "prepared", prepared
        accepted = private(f"provide-{operation}-credential", scope=prepared["scope"],
                           port=22, username="fixture", password="synthetic")
        assert accepted["status"] == "accepted", accepted
        return (f"/api/v2/integer/catalog/{operation}/collect",
                query | {device_key: str(device), "address_id": str(address)}, headers | {request_header: token})

    ac_request = prepare("ac-fit-ap-resources", "a" * 32, "ac_id", ac, ac_address, "x-netconsole-ac-resource-request")

    def prepare_mr(token):
        return prepare("mr-mesh-link", token, "device_id", mr, mr_address, "x-netconsole-mr-mesh-request")

    mr_request = prepare_mr("b" * 32)
    dials = []
    with ExitStack() as sockets:
        def connect(endpoint, *, timeout):
            assert endpoint in {(ac_ip, 22), (mr_ip, 22)} and timeout > 0
            if endpoint[0] == mr_ip:
                assert dials[0][1].fileno() == -1, "MR dialed before the AC connection closed"
            owned, peer = socket.socketpair()
            sockets.enter_context(owned)
            sockets.enter_context(peer)
            peer.settimeout(1)
            dials.append((endpoint[0], owned, peer))
            return owned

        monkeypatch.setattr(socket, "create_connection", connect)
        with catalog.open_v2_persistent_catalog(
            runtime.enrollment, session_token="b" * 32, launch_id=launch,
            live_static_enrollment=runtime.live_static_enrollment, runtime_admission=runtime,
            runtime_finite_owners=owners,
        ) as app, TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as executor:
            def post(request):
                path, params, request_headers = request
                return client.post(path, params=params, headers=request_headers)

            def cancel(task):
                return client.post(f"/api/v2/integer/unattended/tasks/{task['task_id']}/cancel", headers=headers,
                                   params=scope | {field: str(task[field]) for field in ("session_id", "operation")})

            ac_future = executor.submit(post, ac_request)
            try:
                assert ac_entered.wait(5), "AC never entered its native SSH command"
                mr_future = executor.submit(post, mr_request)
                assert mr_waited.wait(5), "MR never waited for the occupied native SSH slot"
                assert [ip for ip, _, _ in dials] == [ac_ip]
                active = client.get("/api/v2/integer/unattended/tasks", params=scope, headers=headers).json()
                ac_task, = next(run["tasks"] for run in active["other_runs"] if run["owner"] == "ac_fit_ap_resources")
                mr_task, = next(run["tasks"] for run in active["other_runs"] if run["owner"] == "mr_mesh_link")
                assert ac_task["state"] == "RUNNING"
                assert mr_task["state"] == "ADMITTED"
                assert ac_task["session_id"] != mr_task["session_id"]
                ready = client.get("/api/v2/integer/ready", headers=headers).json()
                assert ready["collection_finite_budget"]["dispatched_slots"] == 1
                assert ready["collection_finite_budget"]["pending_tickets"] == 1
                assert ready["collection_finite_budget"]["reserved_raw_bytes"] == 8 * 1024 * 1024
                stopped = mr_task if stop_waiter else ac_task
                cancellation = cancel(stopped)
                assert cancellation.status_code in {200, 202}, cancellation.text
                assert (cancellation.json()["task_id"], cancellation.json()["session_id"]) == (
                    stopped["task_id"], stopped["session_id"],
                )
                if stop_waiter:
                    mr_future.result(timeout=5)
                    assert not ac_future.done() and dials[0][1].fileno() != -1
                else:
                    assert cancellation.json()["drain"] == "DRAIN_PENDING"
                    assert not mr_future.done()
                assert [ip for ip, _, _ in dials] == [ac_ip]
            finally:
                release_ac.set()

            ac_result, mr_result = ac_future.result(timeout=8), mr_future.result(timeout=8)
            observed = ac_result if stop_waiter else mr_result
            assert observed.status_code == 200 and observed.json()["status"] == "observed", observed.text
            drained = cancel(stopped)
            assert drained.status_code == 200 and drained.json()["drain"] == "DRAINED", drained.text
            for recorded, state in (
                (ac_task, "COMPLETED" if stop_waiter else "RAW_ONLY"),
                (mr_task, "CANCELLED" if stop_waiter else "COMPLETED"),
            ):
                task_id, session_id = int(recorded["task_id"]), int(recorded["session_id"])
                with runtime.hold_site() as (held_site, _, _):
                    task = read_collection_task(held_site, task_id)
                    history = read_collection_history_task(held_site, task_id)
                    validate_collection_history_tasks_binding(held_site, (history,))
                outcome = "OBSERVED" if state == "COMPLETED" else state
                assert (task.state, task.session_id, task.outcome) == (state, session_id, outcome)
                assert (history.operation, history.outcome, history.session_id) == (task.operation, outcome, session_id)
                raw = client.get(f"/api/v2/integer/collection-history/{task_id}/raw", params=query, headers=headers)
                if state == "CANCELLED":
                    assert history.raw_locator is None and raw.status_code != 200
                elif task.operation == "MR_MESH_LINK":
                    assert history.raw_locator and raw.status_code == 200 and raw.content == _RESPONSE
                else:
                    expected_ac_raw = _OUTPUTS if stop_waiter else {first_ac_command: _OUTPUTS[first_ac_command]}
                    assert history.raw_locator and raw.status_code == 200 and json.loads(raw.content) == expected_ac_raw

            assert [ip for ip, _, _ in dials] == ([ac_ip] if stop_waiter else [ac_ip, mr_ip])
            if stop_waiter:
                continued = post(prepare_mr("c" * 32))
                assert continued.status_code == 200 and continued.json()["status"] == "observed", continued.text
                assert continued.json()["task_id"] != mr_task["task_id"]
            assert [ip for ip, _, _ in dials] == [ac_ip, mr_ip]
            assert all(owned.fileno() == -1 and peer.recv(1) == b"" for _, owned, peer in dials)
            assert slots.acquire(blocking=False), "native SSH slot was not returned"
            slots.release()
            ready = client.get("/api/v2/integer/ready", headers=headers).json()
            assert ready["collection_finite_budget"]["dispatched_slots"] == 0
            assert ready["collection_finite_budget"]["reserved_raw_bytes"] == 0
            assert runtime.collector_guard_drained
