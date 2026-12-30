"""Formal Catalog retirement must preserve exact targets until the plan drains."""

from contextlib import closing, contextmanager
from functools import partial
import json
import sqlite3
from threading import Event
from types import SimpleNamespace

from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as heartbeat
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_runtime_resident_plan as resident
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from test_v2_persistent_heartbeat import _STAMP
from test_v2_product_heartbeat_approval import _Child, _wait
from test_v2_product_runtime_heartbeat import runtime_site_fixture

pytest_plugins = ("test_v2_product_runtime_heartbeat",)


def test_retirement_preserves_active_plan_recovery_and_original_evidence(monkeypatch, tmp_path, enrolled):
    owner, leaf, _, _, protected = runtime_site_fixture(
        monkeypatch, tmp_path, enrolled, writable_receipt=True, extra_devices=True,
    )
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    monkeypatch.setattr(resident, "_protected_profile", protected)
    monkeypatch.setattr(resident, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    pin_file = resident._pin_raw_object

    def pin_event(control, path, held, **kwargs):
        handle, file_id = pin_file(control, path, held, **kwargs)
        return handle, "d" * 32 if path.name.startswith("unattended-resident-plan-") else file_id

    def create_event(control, path, stack, forbidden):
        handle, _ = control.api.create_empty_raw_slot(path, stack)
        control.acl.check(handle, protected=False)
        return handle, "d" * 32

    monkeypatch.setattr(resident, "_pin_raw_object", pin_event)
    monkeypatch.setattr(resident, "_create_file", create_event)
    runs = []

    def fping(**kwargs):
        target = kwargs["target"]
        runs.append(target)
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](
            json.dumps({"resp": {"host": target, "seq": 1, "rtt": 4.25}}).encode(),
            _STAMP, kwargs["timeout_ms"],
        )
        return iter(())

    monkeypatch.setattr(heartbeat, "run_fping_v5_json", fping)
    headers = {"x-netconsole-session": "a" * 32}
    prefix = "/api/v2/integer/"
    devices = prefix + "catalog/devices"
    site = {"site_id": str(owner.enrollment.site_id)}
    third = {"device_id": "44", "name": "third", "kind": "switch", "org_id": None,
             "primary_address": "192.0.2.4", "backup_address": None}
    second = {**third, "device_id": "33", "name": "second", "primary_address": "192.0.2.3"}
    active_target = {"device_id": "44", "address_id": "24"}
    next_target = {"device_id": "33", "address_id": "23"}

    def open_catalog(runtime):
        return catalog.open_v2_persistent_catalog(
            runtime.enrollment, session_token=headers["x-netconsole-session"], launch_id=runtime.launch_id,
            runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment,
        )

    def start_plan(client, scope, target, revision=None):
        plan = {"quick_ping_targets": [], "heartbeat_targets": [target], "syslog": False, "period_seconds": 3600}
        saved = client.put(prefix + "unattended/plan", params=scope, json={
            "plan": plan, "expected_revision": revision, "syslog_revision": None,
        })
        assert saved.status_code == 200, saved.text
        started = client.post(prefix + "unattended/start", params=scope, json={**plan, "syslog_revision": None})
        assert started.status_code == 202, started.text
        return saved.json()["revision"]

    def wait_for_round(client, scope, expected_target):
        current = None

        def completed_round():
            nonlocal current
            result = client.get(prefix + "unattended/status", params=scope)
            assert result.status_code == 200, result.text
            current = result.json()["cycle"]
            return ((current["state"], current["rounds_started"], current["rounds_completed"]) == ("WAITING", 1, 1)
                    and runs[-1:] == [expected_target])

        _wait(completed_round)
        assert current["fault"] is None, current
        return current["generation"]

    def tasks(client, scope, target):
        result = client.get(prefix + "tasks/history", params={
            **scope, **target, "role": "PRIMARY", "operation": "HEARTBEAT", "state": "COMPLETED",
        })
        assert result.status_code == 200, result.text
        return result.json()["items"]

    def raw(client, scope, task):
        result = client.get(prefix + f"tasks/history/{task['task_id']}/raw", params={
            **scope, "session_id": task["session_id"], "receipt_sha256": task["raw_receipt_sha256"],
        })
        assert result.status_code == 200, result.text
        return result.content

    def stop_and_drain(client, scope, generation):
        def stopped():
            result = client.post(prefix + "unattended/cycle/stop", params=scope, json={"generation": generation})
            assert result.status_code in (200, 202), result.text
            return result.status_code == 200 and result.json()["cycle"]["state"] == "STOPPED"

        _wait(stopped)

    start_scope = {**site, "launch_id": owner.launch_id}
    catalog_scope = {**site, "requested_launch_id": owner.launch_id}
    with open_catalog(owner) as app, TestClient(app, headers=headers) as client:
        local = client.post(prefix + "runtime/local-source", params=start_scope, json={
            "device_id": "11", "address_id": "22",
        })
        assert local.status_code == 200, local.text
        revision = start_plan(client, start_scope, active_target)
        wait_for_round(client, start_scope, third["primary_address"])
        receipt = owner.static_receipt
        intent = owner.read_resident_plan_intent()
        assert intent.action == "ACTIVE"
        first_task, = tasks(client, catalog_scope, active_target)
        assert first_task["outcome"] == "OBSERVED"
        first_raw = raw(client, catalog_scope, first_task)
        assert first_raw

        denied_single = client.delete(devices + "/44", params=site)
        denied_batch = client.post(devices + "/batch-retire", params=catalog_scope, json={
            "targets": [second, third],
        })
        for blocked in (denied_single, denied_batch):
            assert blocked.status_code == 409, blocked.text
            assert blocked.json()["detail"] == "stop and drain the unattended plan before retiring its devices"
        assert owner.static_receipt == receipt
        assert owner.read_resident_plan_intent() == intent
        with closing(sqlite3.connect(leaf / "static.sqlite3")) as db:
            assert db.execute("SELECT device_id,retired FROM devices ORDER BY device_id").fetchall() == [(11, 0), (33, 0), (44, 0)]
        assert tasks(client, catalog_scope, active_target) == [first_task]
        assert raw(client, catalog_scope, first_task) == first_raw
        _wait(lambda: app.state.probe_owned_shutdown() == "closed")

    reopened = ProductRuntimeAdmission(owner._selection, receipt, "c" * 32)
    start_scope["launch_id"] = catalog_scope["requested_launch_id"] = reopened.launch_id
    with open_catalog(reopened) as app, TestClient(app, headers=headers) as client:
        generation = wait_for_round(client, start_scope, third["primary_address"])
        assert reopened.read_resident_plan_intent().launch_id == reopened.launch_id
        assert runs == [third["primary_address"]] * 2
        stop_and_drain(client, start_scope, generation)
        assert reopened.read_resident_plan_intent() is None

        retired = client.post(devices + "/batch-retire", params=catalog_scope, json={"targets": [third]})
        assert retired.status_code == 200 and retired.json()["retired"] is True, retired.text
        assert reopened.static_receipt != receipt
        retired_detail = client.get(devices + "/44", params=site)
        assert retired_detail.status_code == 200 and retired_detail.json()["device"]["retired"] is True
        old_tasks = tasks(client, catalog_scope, active_target)
        assert len(old_tasks) == 2
        assert all((row["device_id"], row["address_id"]) == (44, 24) for row in old_tasks), old_tasks
        assert any(row["task_id"] == first_task["task_id"] and row["session_id"] == first_task["session_id"] for row in old_tasks)
        assert raw(client, catalog_scope, first_task) == first_raw

        start_plan(client, start_scope, next_target, revision)
        generation = wait_for_round(client, start_scope, second["primary_address"])
        new_task, = tasks(client, catalog_scope, next_target)
        assert new_task["outcome"] == "OBSERVED" and new_task["task_id"] != first_task["task_id"]
        assert raw(client, catalog_scope, new_task) != first_raw
        stop_and_drain(client, start_scope, generation)


def test_mr_radio_intent_blocks_retirement_before_cold_recovery(monkeypatch, tmp_path, enrolled):
    import test_v2_product_runtime_heartbeat as fixtures
    from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as mesh
    from netconsole.backend import v2_product_mr_mesh_approval as approval
    from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch
    from netconsole.backend import v2_product_runtime_admission as admission
    from netconsole.backend import v2_product_runtime_syslog_history as syslog_history
    from netconsole.backend import v2_product_ssh_credentials as ssh
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.storage import v2_host_operator_approval as grants
    from test_v2_product_mr_radio_cycle_managed_restart import _COMMAND, _RAW
    from test_v2_product_runtime_resident_plan import _preserve_fixture_journal_file_identity

    monkeypatch.setattr(fixtures, "_build_integer_site", partial(
        fixtures._build_integer_site, include_formal_mr_radio_statistics=True,
    ))
    runtime, leaf, _, pin, protected = runtime_site_fixture(
        monkeypatch, tmp_path, enrolled, writable_receipt=True, channel_busy=True,
    )
    _preserve_fixture_journal_file_identity(monkeypatch)
    for module in (mesh, approval, dispatch):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (ssh, grants, syslog_history):
        monkeypatch.setattr(module, "_protected_profile", protected)
    monkeypatch.setattr(mesh, "runtime_mode", lambda: mesh.RuntimeMode.DESKTOP)
    for module in (ssh, admission):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(ssh, "protect_windows_data", lambda data, entropy: data)
    monkeypatch.setattr(ssh, "unprotect_windows_data", lambda data, entropy: data)
    publish = dispatch._publish_approved_empty_pair
    monkeypatch.setattr(dispatch, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data),
    ))

    @contextmanager
    def transport(slot, *, credential_provider, **_options):
        assert (slot.operation, slot.radio, slot.address) == ("MR_RADIO_STATISTICS", 2, "192.0.2.55")
        assert credential_provider(slot).slot == slot

        def send(command, **_kwargs):
            assert command == _COMMAND
            return _RAW.decode()

        yield SimpleNamespace(host=slot.address, send_command_timing=send)

    monkeypatch.setattr(approval, "open_native_mr_mesh_ssh_session", transport)
    runtime.register_local_source(11, 22)
    ssh.ProductSshCredentialStore(runtime).save(55, 25, ssh.SshConfiguration(22, "fixture", "synthetic"))

    base = "/api/v2/integer"
    ground, devices = base + "/unattended", base + "/catalog/devices"
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    site = {"site_id": str(runtime.enrollment.site_id)}
    endpoint = {"device_id": "55", "address_id": "25", "role": "BACKUP", "address": "192.0.2.55", "radio": 2}
    plan = {"quick_ping_targets": [], "heartbeat_targets": [], "syslog": False, "period_seconds": 3600,
            "mr_radio_targets": [endpoint]}
    batch = {"targets": [{"device_id": "55", "name": "synthetic MR", "kind": "mr", "org_id": None,
                          "primary_address": None, "backup_address": endpoint["address"]}]}
    budget = ResourceBudget()

    @contextmanager
    def catalog_for(owner, *, radio_owner=False):
        @contextmanager
        def live_scope(candidate, *, hold_files=True):
            assert candidate == owner.live_static_enrollment and not hold_files
            closed = Event()
            try:
                yield _ReadOnlySite(leaf, owner.enrollment.site_id, closed, ("static",))
            finally:
                closed.set()

        owners = {"MR_RADIO_STATISTICS": ProductRuntimeMeshCoordinator(
            owner, "MR_RADIO_STATISTICS", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
        )} if radio_owner else {}
        with monkeypatch.context() as patch:
            patch.setattr(catalog, "open_pinned_live_static_catalog_scope", live_scope)
            with catalog.open_v2_persistent_catalog(
                owner.enrollment, session_token=token, launch_id=owner.launch_id,
                runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
                runtime_finite_owners=owners,
            ) as app:
                yield app

    def history(client, owner):
        result = client.get(base + "/tasks/history", params={
            **site, "requested_launch_id": owner.launch_id, "operation": "MR_RADIO_STATISTICS",
            "device_id": "55", "address_id": "25", "role": "BACKUP", "state": "COMPLETED",
        })
        assert result.status_code == 200, result.text
        return result.json()["items"]

    def raw(client, owner, task):
        result = client.get(base + f"/tasks/history/{task['task_id']}/raw", params={
            **site, "requested_launch_id": owner.launch_id, "session_id": task["session_id"],
            "receipt_sha256": task["raw_receipt_sha256"],
        })
        assert result.status_code == 200, result.text
        return result.content

    def deny_retirement(client, owner):
        single = client.delete(devices + "/55", params=site)
        many = client.post(devices + "/batch-retire", params=site | {"requested_launch_id": owner.launch_id}, json=batch)
        for response in (single, many):
            assert response.status_code == 409, response.text
            assert response.json()["detail"] == "stop and drain the unattended plan before retiring its devices"

    scope = site | {"launch_id": runtime.launch_id}
    with catalog_for(runtime, radio_owner=True) as app, TestClient(app, headers=headers) as client:
        saved = client.put(ground + "/plan", params=scope, json={
            "plan": plan, "expected_revision": None, "syslog_revision": None,
        })
        assert saved.status_code == 200, saved.text
        started = client.post(ground + "/start", params=scope, json=plan | {"syslog_revision": None})
        assert started.status_code == 202, started.text
        _wait(lambda: bool(history(client, runtime)))
        first, = history(client, runtime)
        original = raw(client, runtime, first)
        assert b"RxFrameAllBytes: 901" in original
        intent = runtime.read_resident_plan_intent()
        assert intent.action == "ACTIVE" and intent.launch_id == runtime.launch_id
        deny_retirement(client, runtime)
        _wait(lambda: app.state.probe_owned_shutdown() == "closed")

    reopened = ProductRuntimeAdmission(runtime._selection, runtime.static_receipt, "c" * 32,
                                       recovered_writer_launch_id=runtime.launch_id)
    static = leaf / "static.sqlite3"
    with catalog_for(reopened) as app, TestClient(app, headers=headers) as client:
        ready = client.get(base + "/ready").json()
        assert ready["metadata_edit_enabled"]
        assert reopened.read_resident_plan_intent() == intent
        scope = site | {"launch_id": reopened.launch_id}
        status = client.get(ground + "/status", params=scope).json()
        assert not status["cycle"]["active"] and status["cycle"]["rounds_started"] == 0
        receipt = reopened.static_receipt
        before = static.read_bytes()
        deny_retirement(client, reopened)
        assert static.read_bytes() == before and reopened.static_receipt == receipt
        assert reopened.read_resident_plan_intent() == intent
        assert history(client, reopened) == [first]
        assert raw(client, reopened, first) == original

        def stopped():
            response = client.post(ground + "/stop", params=scope)
            assert response.status_code in (200, 202), response.text
            return response.status_code == 200 and reopened.read_resident_plan_intent() is None

        _wait(stopped)
        retired = client.post(devices + "/batch-retire", params=site | {"requested_launch_id": reopened.launch_id},
                              json=batch)
        assert retired.status_code == 200 and retired.json()["retired"], retired.text
        assert history(client, reopened) == [first] and raw(client, reopened, first) == original

    cold = ProductRuntimeAdmission(runtime._selection, reopened.static_receipt, "d" * 32)
    with catalog_for(cold) as app, TestClient(app, headers=headers) as client:
        detail = client.get(devices + "/55", params=site)
        assert detail.status_code == 200 and detail.json()["device"]["retired"], detail.text
        assert history(client, cold) == [first] and raw(client, cold, first) == original
