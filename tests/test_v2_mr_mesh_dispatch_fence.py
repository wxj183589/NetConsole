from contextlib import closing, contextmanager
from dataclasses import replace
from sqlite3 import connect
from time import time_ns
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as mesh
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_mr_mesh_approval as approvals
from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend import v2_product_runtime_mr_mesh_recovery as recovery
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories import v2_mr_runtime_dispatch_origins as mr_origins
from netconsole.repositories.v2_persistent_collection_tasks import (
    _tasks_transaction,
    confirm_collection_drain, finish_collection_task, read_collection_history_task, read_collection_task,
    transition_collection_task,
)
from netconsole.repositories.v2_persistent_mr_mesh_link import start_mr_mesh_dispatch
from test_v2_config_snapshot_cold_recovery import _write_closed_launch_fixture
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
    return runtime, owner, prior, calls, old


@pytest.mark.parametrize(("proof", "expected"), [
    ("empty", "FAILED"),
    ("sealed", "RAW_ONLY"),
    ("partial-pair", "RUNNING"),
    ("wrong-task", "RUNNING"),
    ("replaced-raw-file", "RUNNING"),
    ("different-launch", "RUNNING"),
    ("tasks-trigger", "RUNNING"),
    ("sessions-trigger", "RUNNING"),
    ("terminal-rollback", "FAILED"),
])
def test_cold_start_recovers_only_the_exact_closed_ordinary_mr_dispatch(mr_admission, monkeypatch, proof, expected):
    old_runtime, owner, prior, calls, old = mr_admission
    monkeypatch.setattr(recovery, "_protected_profile", local_source._protected_profile)
    ticket = "d" * 32
    old_dispatch = old.exact_dispatch_owner(11, 21, ticket)
    slot = old_dispatch._runtime_binding.slot
    old.provide(ticket, old_dispatch.pending.scope, 22, "fixture", "fixture-secret")
    start_dispatch = old_dispatch._start_dispatch

    def exit_before_ssh(site, task):
        start_dispatch(site, task)
        raise RuntimeError("fixture exit after durable MR dispatch")

    monkeypatch.setattr(old_dispatch, "_start_dispatch", exit_before_ssh)
    with pytest.raises(RuntimeError, match="fixture exit after durable MR dispatch"):
        old.run(11, 21, dispatch_id=ticket)
    # Model OS handle release after the process exits without running its drain logic.
    old_dispatch._parked_guard.close()
    assert old_runtime.collector_guard_drained
    payload = b"original ordinary MR capture"
    with old_runtime.hold_site() as (site, root, _):
        assert read_collection_task(site, prior.task_id).state == "RUNNING"
        raw = site.directory / "raw" / "mr_mesh_link" / f"session-{prior.session_id}" / "1.raw"
        if proof in {"sealed", "partial-pair", "wrong-task"}:
            raw.write_bytes(payload)
        if proof in {"sealed", "wrong-task"}:
            receipt_slot = replace(slot, task_id=slot.task_id + 1) if proof == "wrong-task" else slot
            raw.with_suffix(".receipt").write_bytes(mesh.canonical_mr_mesh_receipt(receipt_slot, payload, time_ns()))
        if proof in {"tasks-trigger", "sessions-trigger"}:
            table = proof.removesuffix("-trigger")
            with _tasks_transaction(site) as db:
                db.execute(f"CREATE TRIGGER unexpected_mr_writer AFTER UPDATE ON {table} BEGIN SELECT 1; END")
    if proof == "replaced-raw-file":
        original_open = type(root.api).open_checked

        def replaced_file(api, path, *args, **kwargs):
            handle, identity = original_open(api, path, *args, **kwargs)
            if path == raw:
                identity = SimpleNamespace(volume=identity.volume, file_id=b"r" * 16)
            return handle, identity

        monkeypatch.setattr(type(root.api), "open_checked", replaced_file)
    _write_closed_launch_fixture(old_runtime, "8" * 32 if proof == "different-launch" else old_runtime.launch_id)

    def restart(launch_id):
        return admission.ProductRuntimeAdmission(old_runtime._selection, old_runtime._receipt, launch_id)

    if proof == "terminal-rollback":
        commit = mr_origins._commit_collection_finish

        def interrupt_transaction(*args, **kwargs):
            commit(*args, **kwargs)
            raise RuntimeError("fixture exit during ordinary MR terminal write")

        with monkeypatch.context() as patch:
            patch.setattr(mr_origins, "_commit_collection_finish", interrupt_transaction)
            with restart("7" * 32).hold_site() as (site, _, __):
                assert read_collection_task(site, prior.task_id).state == "RUNNING"
                assert read_collection_history_task(site, prior.task_id) is None

    current = restart("9" * 32)
    with current.hold_site() as (site, _, __):
        status = read_collection_task(site, prior.task_id)
        history = read_collection_history_task(site, prior.task_id)
        assert (status.session_id, status.state) == (prior.session_id, expected)
        if expected == "RUNNING":
            assert history is None
        else:
            assert (history.session_id, history.outcome, history.fact_count) == (prior.session_id, expected, None)
            assert status.completed_at_ns == history.observed_at_ns
            assert bool(history.raw_locator) == (expected == "RAW_ONLY")
        with closing(site._open("history")) as db:
            assert db.execute("SELECT 1 FROM mr_mesh_link_observations").fetchone() is None
        with closing(site._open("dynamic")) as db:
            assert db.execute("SELECT 1 FROM mr_mesh_link_current").fetchone() is None
    if expected == "RAW_ONLY":
        with catalog.open_v2_persistent_catalog(
            current.enrollment, session_token="a" * 32, launch_id=current.launch_id,
            runtime_admission=current, live_static_enrollment=current.live_static_enrollment,
        ) as app, TestClient(app) as client:
            response = client.get(f"/api/v2/integer/history-index/mr-mesh/{prior.task_id}/result/raw", params={
                "site_id": str(prior.site_id), "requested_launch_id": current.launch_id,
                "device_id": str(prior.device_id), "address_id": str(prior.address_id), "role": prior.role,
                "session_id": str(prior.session_id), "receipt_sha256": history.raw_receipt_sha256,
            }, headers={"x-netconsole-session": "a" * 32})
            assert response.status_code == 200 and response.content == payload
    with restart("3" * 32).hold_site() as (site, _, __):
        assert read_collection_task(site, prior.task_id) == status
        assert read_collection_history_task(site, prior.task_id) == history
    fresh = owner(current)
    if expected == "RUNNING":
        with pytest.raises(PermissionError, match="unconfirmed native MR dispatch"):
            fresh.prepare(11, 21, "5" * 32)
    else:
        scope = fresh.prepare(11, 21, "5" * 32)
        assert scope["device_id"] == "11" and fresh.cancel("5" * 32)
    assert not calls


@pytest.mark.parametrize("prior_state", ["DISPATCH_CLAIMED", "RUNNING", "DRAIN_UNCONFIRMED"])
def test_restarted_mr_keeps_same_device_blocked_until_exact_drain(mr_admission, prior_state, monkeypatch):
    old_runtime, owner, prior, calls, _ = mr_admission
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
    monkeypatch.setattr(recovery, "_protected_profile", local_source._protected_profile)
    _write_closed_launch_fixture(old_runtime, old_runtime.launch_id)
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
    runtime, owner, prior, calls, _ = mr_admission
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
