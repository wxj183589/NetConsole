from contextlib import closing, contextmanager
from sqlite3 import connect
from time import time_ns
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as mesh
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_mr_mesh_approval as approvals
from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_persistent_collection_tasks import (
    confirm_collection_drain, finish_collection_task, read_collection_history_task, read_collection_task,
    transition_collection_task,
)
from netconsole.repositories.v2_persistent_mr_mesh_link import start_mr_mesh_dispatch
from test_v2_product_runtime_heartbeat import enrolled, runtime_site_fixture  # noqa: F401


@pytest.fixture
def mr_admission(monkeypatch, tmp_path, enrolled):
    runtime, leaf, _, pin, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled, channel_busy=True)
    with closing(connect(leaf / "static.sqlite3")) as db, db:
        db.execute("UPDATE devices SET kind='mr' WHERE device_id=11")
    for module in (mesh, approvals, dispatch):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(admission, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    runtime.register_local_source(11, 21)
    assert runtime.local_source_state() == "READY"
    calls = []

    @contextmanager
    def open_session(slot, *, credential_provider, **_options):
        assert credential_provider(slot).slot == slot

        def send_command(command, **_options):
            calls.append((slot.task_id, command))
            raise TimeoutError("fixture capture ended normally without Raw")

        yield SimpleNamespace(host=slot.address, send_command_timing=send_command)

    monkeypatch.setattr(approvals, "open_native_mr_mesh_ssh_session", open_session)
    budget = ResourceBudget()

    def owner(current, operation="MR_MESH_LINK"):
        return ProductRuntimeMeshCoordinator(current, operation, budget=budget,
                                             sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))

    old = owner(runtime)
    request_id = "d" * 32
    old.prepare(11, 21, request_id)
    prior = old.exact_dispatch_owner(11, 21, request_id)._drain_admission()
    return runtime, owner, prior, calls


@pytest.mark.parametrize("prior_state", ["DISPATCH_CLAIMED", "RUNNING", "DRAIN_UNCONFIRMED"])
def test_restarted_mr_keeps_same_device_blocked_until_exact_drain(mr_admission, prior_state):
    old_runtime, owner, prior, calls = mr_admission
    with old_runtime.hold_site() as (site, _, __):
        if prior_state == "DISPATCH_CLAIMED":
            transition_collection_task(site, prior, expected="ADMITTED", state="DISPATCH_CLAIMED")
        else:
            start_mr_mesh_dispatch(site, prior)

    def publish_pending_close():
        with old_runtime.hold_site() as (site, _, __):
            finish_collection_task(site, prior, outcome="DRAIN_UNCONFIRMED", error_code="HOST_CLOSE_UNCONFIRMED")

    if prior_state == "DRAIN_UNCONFIRMED":
        publish_pending_close()
    cold = admission.ProductRuntimeAdmission(old_runtime._selection, old_runtime._receipt, "9" * 32)
    mesh_owner = owner(cold)
    busy_owner = owner(cold, "MR_CHANNEL_BUSY")
    with pytest.raises(PermissionError, match="unconfirmed native MR dispatch"):
        mesh_owner.reserve_cycle("1" * 32, 11)
    with pytest.raises(PermissionError, match="unconfirmed native MR dispatch"):
        mesh_owner.prepare(11, 21, "2" * 32)
    with pytest.raises(PermissionError, match="unconfirmed native MR dispatch"):
        busy_owner.prepare(11, 22, "3" * 32, radio=2)
    with cold.hold_site() as (site, _, __):
        assert read_collection_task(site, prior.task_id).state == prior_state
        with closing(site._open("tasks")) as db:
            assert db.execute("SELECT COUNT(*) FROM collection_admissions").fetchone() == (1,)
    assert not calls
    independent = busy_owner.prepare(55, 25, "4" * 32, radio=2)
    assert independent["device_id"] == "55" and busy_owner.cancel("4" * 32)

    if prior_state == "DISPATCH_CLAIMED":
        with cold.hold_site() as (site, _, __):
            transition_collection_task(site, prior, expected="DISPATCH_CLAIMED", state="RUNNING")
    if prior_state != "DRAIN_UNCONFIRMED":
        publish_pending_close()
    with cold.hold_site() as (site, _, __):
        confirm_collection_drain(site, prior, confirmed_at_ns=time_ns())
        assert read_collection_history_task(site, prior.task_id).outcome == "FAILED"
    next_scope = mesh_owner.prepare(11, 21, "5" * 32)
    assert next_scope["device_id"] == "11" and mesh_owner.cancel("5" * 32)
    assert not calls


def test_mr_private_preparation_cannot_bypass_a_later_dispatch_claim(mr_admission):
    runtime, owner, prior, calls = mr_admission
    busy = owner(runtime, "MR_CHANNEL_BUSY")
    with catalog.open_v2_persistent_catalog(
        runtime.enrollment, session_token="a" * 32, launch_id=runtime.launch_id,
        runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment,
        runtime_finite_owners={"MR_CHANNEL_BUSY": busy},
    ) as app, TestClient(app) as client:
        route = "/api/v2/integer/catalog/mr-channel-busy/collect"
        params = {"site_id": str(prior.site_id), "requested_launch_id": runtime.launch_id,
                  "device_id": "11", "address_id": "22", "radio": "2"}

        def prepare(ticket):
            scope = busy.prepare(11, 22, ticket, radio=2)
            busy.provide(ticket, scope, 22, "fixture", "fixture-secret")
            queued = busy.exact_dispatch_owner(11, 22, ticket)._drain_admission()
            return queued, {"x-netconsole-session": "a" * 32, "x-netconsole-mr-channel-busy-request": ticket}

        prepared, headers = prepare("6" * 32)
        with runtime.hold_site() as (site, _, __):
            start_mr_mesh_dispatch(site, prior)
        rejected = client.post(route, params=params, headers=headers)
        assert rejected.status_code == 403, f"{rejected.text}, SSH calls: {calls}"
        assert not calls
        recovered = client.post(route + "/recover", params=params, headers=headers)
        assert recovered.json()["status"] == "drained"
        with runtime.hold_site() as (site, _, __):
            assert read_collection_task(site, prepared.task_id).state == "CANCELLED"
            assert read_collection_task(site, prior.task_id).state == "RUNNING"
            finish_collection_task(site, prior, outcome="FAILED", error_code="fixture-exit")
        next_task, next_headers = prepare("7" * 32)
        assert client.post(route, params=params, headers=next_headers).status_code == 503
        assert calls == [(next_task.task_id, mesh.mr_command_contract("MR_CHANNEL_BUSY", 2)[2])]
        with runtime.hold_site() as (site, _, __):
            assert read_collection_task(site, next_task.task_id).state == "FAILED"
