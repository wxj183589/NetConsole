from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from io import StringIO
import json
from sqlite3 import connect
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as mesh
from netconsole.application.rail_transit.v2_persistent_raw_pair import _publish_approved_empty_pair
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_mesh_cycle as cycles
from netconsole.backend import v2_product_mr_mesh_approval as approvals
from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator, RuntimeMrMeshOwner
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_online_mr_sessions import read_online_mr_session
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task, read_collection_task
from test_v2_persistent_mr_mesh_link import _RESPONSE
from test_v2_product_heartbeat_approval import _wait
from test_v2_product_runtime_heartbeat import enrolled, runtime_site_fixture  # noqa: F401


@pytest.mark.parametrize("terminal_fault", ["sqlite_busy", "identity_mismatch"])
def test_online_mr_status_rechecks_only_the_original_confirmed_stop(
    monkeypatch, tmp_path, enrolled, terminal_fault,
):
    runtime, leaf, _, pin, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    with closing(connect(leaf / "static.sqlite3")) as db, db:
        db.execute("UPDATE devices SET kind='mr' WHERE device_id=11")
    for module in (mesh, approvals, dispatch):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(mesh, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(admission, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(
        dispatch, "_publish_approved_empty_pair",
        lambda *args, **kwargs: _publish_approved_empty_pair(
            *args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data),
        ),
    )
    runtime.register_local_source(11, 21)

    class CredentialStore:
        def __init__(self, current):
            assert current is runtime

        def status(self, device, address):
            target = runtime.preview_target(device, address)
            return {"configured": True, "unreadable": False, "role": target.role,
                    "address": target.address, "scope_key": str(address)}

        def resolve(self, device, address, expected_scope):
            assert expected_scope == self.status(device, address)["scope_key"]
            return SimpleNamespace(port=22, username="fixture", password="fixture")

    commands = []

    @contextmanager
    def open_session(slot, *, credential_provider, **_options):
        assert credential_provider(slot).slot == slot

        def send_command(command, **_options):
            commands.append(command)
            return _RESPONSE.decode()

        yield SimpleNamespace(host=slot.address, send_command_timing=send_command)

    monkeypatch.setattr(cycles, "ProductSshCredentialStore", CredentialStore)
    monkeypatch.setattr(approvals, "open_native_mr_mesh_ssh_session", open_session)
    budget = ResourceBudget()
    owner = ProductRuntimeMeshCoordinator(runtime, "MR_MESH_LINK", budget=budget,
                                          sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))

    site_id, launch = str(runtime.enrollment.site_id), runtime.launch_id
    request_id = "d" * 32
    selected = runtime.preview_target(11, 21)
    target = {"device_id": "11", "address_id": "21", "address": selected.address, "role": selected.role}
    params = {"site_id": site_id, "requested_launch_id": launch}
    headers = {"x-netconsole-session": "a" * 32}
    route = "/api/v2/integer/catalog/mesh-cycle/mr-mesh-link"
    with (
        catalog.open_v2_persistent_catalog(
            runtime.enrollment, session_token=headers["x-netconsole-session"], launch_id=launch,
            runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment,
            runtime_finite_owners={"MR_MESH_LINK": owner},
        ) as app,
        TestClient(app) as client,
        closing(connect(leaf / "tasks.sqlite3", isolation_level=None, timeout=0)) as writer,
        ExitStack() as cleanup,
    ):
        output = StringIO()
        assert cycles.runtime_mesh_cycle_private_command(
            {"command": "start-mesh-cycle", "request_id": request_id, "operation": "mr-mesh-link",
             "site_id": site_id, "launch_id": launch, "target": target, "period_seconds": 3600},
            coordinators={"MR_MESH_LINK": owner}, site_id=int(site_id), launch_id=launch,
            running=lambda: True, output=output,
        )
        assert json.loads(output.getvalue())["status"] == "accepted"
        cleanup.callback(owner.cycle.stop)
        _wait(lambda: owner.cycle.snapshot()["state"] == "waiting" or not owner.cycle.active)
        prior = owner.cycle.snapshot()
        assert prior["state"] == "waiting", (prior, commands)
        admitted_task = int(prior["last"]["task_id"])
        session_id = int(prior["online_session_id"])
        with runtime.hold_site() as (site, _, __):
            task_before = read_collection_task(site, admitted_task)
            history_before = read_collection_history_task(site, admitted_task)
            assert read_online_mr_session(site, session_id)[1][0].confirmed
        raw = (leaf / "raw" / history_before.raw_locator).read_bytes()
        assert raw == _RESPONSE

        def stop():
            return client.post(route + "/stop", params=params | {"cycle_id": request_id}, headers=headers)

        def wrong_identity(*_args, **_kwargs):
            raise PermissionError("fixture session identity differs")

        try:
            with monkeypatch.context() as fault:
                if terminal_fault == "sqlite_busy":
                    writer.execute("BEGIN IMMEDIATE")
                else:
                    fault.setattr(cycles, "finish_online_mr_session", wrong_identity)
                assert stop().status_code == 202
                _wait(lambda: owner.cycle.snapshot()["state"] == "drain_unconfirmed")
                assert client.get(route, params=params, headers=headers).json()["state"] == "drain_unconfirmed"
        finally:
            if writer.in_transaction:
                writer.rollback()

        assert client.get(route, params=params | {"requested_launch_id": "f" * 32}, headers=headers).status_code == 409
        assert client.get(route, params=params).status_code == 401
        assert owner.cycle.snapshot()["state"] == "drain_unconfirmed"
        history = client.get(f"{route}/sessions/{session_id}", params=params, headers=headers)
        assert history.status_code == 200 and history.json()["state"] == "RUNNING"
        assert owner.cycle.snapshot()["state"] == "drain_unconfirmed"

        def forbid_raw_recheck(*_):
            pytest.fail("stop status tried to reread the finished round's Raw")

        monkeypatch.setattr(RuntimeMrMeshOwner, "read_collection_evidence", forbid_raw_recheck)
        if terminal_fault == "sqlite_busy":
            gate = runtime.pins.reservation.runtime_guard.transaction_gate
            with ThreadPoolExecutor(max_workers=1) as worker, gate:
                requested = worker.submit(client.get, route, params=params, headers=headers)
                still_busy = requested.result(timeout=3)
                assert still_busy.status_code == 200 and still_busy.json()["state"] == "drain_unconfirmed"

        polled = client.get(route, params=params, headers=headers)
        assert polled.status_code == 200
        if terminal_fault == "identity_mismatch":
            assert polled.json()["state"] == "drain_unconfirmed"
            polled = stop()
            assert polled.status_code == 200
        stopped = polled.json()
        assert stopped["cycle_id"] == request_id and stopped["state"] == "stopped"
        assert stopped["last"] == prior["last"] and stopped["rounds_completed"] == 1
        assert client.get(route, params=params, headers=headers).json() == stopped

        with runtime.hold_site() as (site, _, __):
            session, rounds, _ = read_online_mr_session(site, session_id)
            assert session.state == "STOPPED" and session.closed_at_ns is not None
            assert rounds[0].task_id == admitted_task and rounds[0].confirmed
            assert read_collection_task(site, admitted_task) == task_before
            assert read_collection_history_task(site, admitted_task) == history_before
        assert (leaf / "raw" / history_before.raw_locator).read_bytes() == raw
        assert commands == [mesh.mr_command_contract("MR_MESH_LINK")[2]]
