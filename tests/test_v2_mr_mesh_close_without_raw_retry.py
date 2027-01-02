from contextlib import ExitStack, closing, contextmanager, nullcontext
from sqlite3 import OperationalError, connect
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as mesh
from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_mesh_cycle as cycles
from netconsole.backend import v2_product_mr_mesh_approval as approvals
from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend.v2_persistent_collection_admission import run_catalog_collection
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task, read_collection_task
from test_v2_mr_mesh_cancel_retry import stopped_mr_candidate  # noqa: F401
from test_v2_persistent_mr_mesh_link import native_mr  # noqa: F401
from test_v2_product_heartbeat_approval import _wait
from test_v2_product_runtime_heartbeat import enrolled, runtime_site_fixture  # noqa: F401


@pytest.mark.parametrize("database", ["tasks.sqlite3", "history.sqlite3"])
@pytest.mark.parametrize(("close_pending", "outcome"), [
    (True, "FAILED"), (False, "FAILED"), (False, "CANCELLED"),
], ids=["pending-exit", "verified-exit", "verified-stop"])
def test_mr_close_before_raw_waits_for_exit_and_index_without_redispatch(
    stopped_mr_candidate, monkeypatch, database, close_pending, outcome,
):
    site, slot, raw, receipt, owner, hold_site = stopped_mr_candidate
    for module in (approvals, dispatch):
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", mesh._reserve_persistent_v2_collector)
        monkeypatch.setattr(module, "pin_persistent_windows_root", mesh.pin_persistent_windows_root)

    @contextmanager
    def hold_recovery_site():
        with (hold_site() as (view, _, __), ExitStack() as held,
              mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root):
            yield view, root, held

    monkeypatch.setattr(owner._runtime_admission, "hold_site", hold_recovery_site)
    monkeypatch.setattr(owner._runtime_admission, "hold_local_source", lambda _site: nullcontext(), raising=False)
    positive_exit = Event()
    commands = []
    closed_sessions = []

    class Host:
        host = slot.address

        def send_command_timing(self, command, **_options):
            commands.append(command)
            if outcome == "CANCELLED":
                owner.request_shutdown()
            raise TimeoutError("fixture has no complete response")

    dispatch_id = "d" * 32
    owner.pending.supply(owner.pending.scope, 22, "fixture", "fixture-secret", dispatch_id)
    key = f"{site.site_id}:{slot.target.device_id}"
    scheduler = CollectionScheduler()
    try:
        with closing(connect(site.directory / database, isolation_level=None, timeout=0,
                             check_same_thread=False)) as writer:
            @contextmanager
            def open_session(approved, *, credential_provider, **_options):
                assert approved == slot and credential_provider(approved).slot == slot
                try:
                    yield Host()
                finally:
                    closed_sessions.append(approved.session_id)
                    writer.execute("BEGIN IMMEDIATE")
                    if close_pending:
                        raise HostFitApSshCloseUnconfirmed("fixture exit not yet proven", positive_exit.is_set)

            monkeypatch.setattr(approvals, "open_native_mr_mesh_ssh_session", open_session)

            def collect():
                try:
                    return owner.run(dispatch_id=dispatch_id)
                finally:
                    if owner.unattended_state == "DRAIN_UNCONFIRMED":
                        scheduler.park_device(key, owner)
                        owner.bind_parked_scheduler(scheduler, key)

            with pytest.raises(OperationalError, match="locked"):
                run_catalog_collection(scheduler, operation=slot.operation, site_id=site.site_id,
                                       device_id=slot.target.device_id, lease_active=lambda: True,
                                       run=collect, runtime_shared_owner=True, owner_token=owner)
            assert closed_sessions == [slot.session_id]
            assert scheduler.owns_parked_device(key, owner)
            with hold_site() as (view, _, __):
                assert read_collection_task(view, slot.task_id).state == "RUNNING"
                assert read_collection_history_task(view, slot.task_id) is None
            assert not owner.recover_drain()
            if close_pending and database == "tasks.sqlite3":
                positive_exit.set()
                assert not owner.recover_drain()
            writer.execute("ROLLBACK")

        if close_pending and not positive_exit.is_set():
            assert not owner.recover_drain()
            positive_exit.set()
        for candidate in (raw, receipt):
            candidate.write_bytes(b"unverified fixture bytes")
            try:
                assert not owner.recover_drain()
                assert scheduler.owns_parked_device(key, owner)
                assert candidate.read_bytes() == b"unverified fixture bytes"
                with hold_site() as (view, _, __):
                    assert read_collection_task(view, slot.task_id).state == "RUNNING"
                    assert read_collection_history_task(view, slot.task_id) is None
            finally:
                candidate.write_bytes(b"")

        assert owner.recover_drain() and owner.recover_drain()
        assert not scheduler.owns_parked_device(key, owner)
        assert commands == [mesh.mr_command_contract(slot.operation)[2]]
        assert raw.read_bytes() == receipt.read_bytes() == b""
        with hold_site() as (view, _, __):
            task = read_collection_task(view, slot.task_id)
            history = read_collection_history_task(view, slot.task_id)
        assert (task.task_id, task.session_id, task.state, task.outcome) == (
            slot.task_id, slot.session_id, outcome, outcome,
        )
        assert (history.task_id, history.session_id, history.outcome) == (slot.task_id, slot.session_id, outcome)
        assert (history.fact_count, history.raw_receipt_sha256, history.raw_file_id,
                history.receipt_file_id, history.raw_locator) == (None, None, None, None, None)
        with closing(site._open("tasks")) as db:
            error_code, = db.execute("SELECT error_code FROM collection_admissions WHERE task_id=?",
                                     (slot.task_id,)).fetchone()
        if close_pending:
            confirmed_at = error_code.removeprefix("HOST_CLOSE_UNCONFIRMED;CONFIRMED_")
            assert confirmed_at.isascii() and confirmed_at.isdecimal() and int(confirmed_at) >= history.observed_at_ns
        else:
            assert error_code == "TimeoutError"
        with closing(site._open("history")) as db:
            assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone() == (0,)
        with pytest.raises(PermissionError, match="exact current owner result"):
            owner.read_collection_evidence(slot.task_id)
    finally:
        scheduler.shutdown()


@pytest.mark.parametrize("close_pending", [True, False])
def test_ground_stop_waits_for_exact_no_raw_mr_close_and_sqlite_recovery(monkeypatch, tmp_path, enrolled, close_pending):
    runtime, leaf, _, pin, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    with closing(connect(leaf / "static.sqlite3")) as static, static:
        static.execute("UPDATE devices SET kind='mr' WHERE device_id=11")
    for module in (mesh, approvals, dispatch):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(admission, "_write_marker_handle", lambda path, data: path.write_bytes(data))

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

    positive_exit = Event()
    calls = []
    slots = []
    budget = ResourceBudget()
    coordinator = ProductRuntimeMeshCoordinator(runtime, "MR_MESH_LINK", budget=budget,
                                                sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    with closing(connect(leaf / "history.sqlite3", isolation_level=None, timeout=0, check_same_thread=False)) as writer:
        @contextmanager
        def open_session(slot, *, credential_provider, **_options):
            assert credential_provider(slot).slot == slot
            slots.append(slot)

            def send_command(command, **_kwargs):
                calls.append(command)
                raise TimeoutError("fixture has no complete response")

            try:
                yield SimpleNamespace(host=slot.address, send_command_timing=send_command)
            finally:
                writer.execute("BEGIN IMMEDIATE")
                if close_pending:
                    raise HostFitApSshCloseUnconfirmed("fixture exit not yet proven", positive_exit.is_set)

        monkeypatch.setattr(cycles, "ProductSshCredentialStore", CredentialStore)
        monkeypatch.setattr(approvals, "open_native_mr_mesh_ssh_session", open_session)
        scope = {"site_id": str(runtime.enrollment.site_id), "launch_id": runtime.launch_id}
        headers = {"x-netconsole-session": "a" * 32}
        prefix = "/api/v2/integer/unattended"
        with catalog.open_v2_persistent_catalog(
            runtime.enrollment, session_token="a" * 32, launch_id=runtime.launch_id,
            runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment,
            runtime_finite_owners={"MR_MESH_LINK": coordinator},
        ) as app, TestClient(app) as client:
            target = {"device_id": "11", "address_id": "21"}
            assert client.post("/api/v2/integer/runtime/local-source", params=scope, headers=headers, json=target).status_code == 200
            plan = {"quick_ping_targets": [], "heartbeat_targets": [], "mr_mesh_targets": [target],
                    "syslog": False, "syslog_revision": None, "period_seconds": 3600}
            started = client.post(prefix + "/start", params=scope, headers=headers, json=plan)
            assert started.status_code == 202, started.text
            generation = {"generation": started.json()["cycle"]["generation"]}

            def stop():
                return client.post(prefix + "/cycle/stop", params=scope, headers=headers, json=generation)

            try:
                _wait(lambda: coordinator.cycle.snapshot()["state"] == "drain_unconfirmed")
                assert stop().status_code == 202
                positive_exit.set()
                assert stop().status_code == 202
                writer.execute("ROLLBACK")
                stopped = stop()
                assert stopped.status_code == 200, stopped.text
                assert stopped.json()["cycle"]["state"] == "STOPPED"
                cycle = stopped.json()["mr_mesh_cycle"]
                assert cycle["rounds_started"] == cycle["rounds_completed"] == 1
                slot, = slots
                assert cycle["last"]["task_id"] == str(slot.task_id)
                assert cycle["last"]["session_id"] == str(slot.session_id)
                assert cycle["last"]["outcome"] == "FAILED"
                assert cycle["last"]["raw_receipt_sha256"] is None
                assert calls == [mesh.mr_command_contract(slot.operation)[2]]
            finally:
                positive_exit.set()
                if writer.in_transaction:
                    writer.execute("ROLLBACK")
