"""Catalog parent coverage using real AC and FIT-AP Owners and synthetic SSH."""

import json
import os
import subprocess
import sys
from pathlib import Path
from contextlib import closing, contextmanager
from hashlib import sha256
from threading import Event, Timer, current_thread
from time import monotonic, sleep, time_ns
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_ac_resources as ac_raw
from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as ac_capture
from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
from netconsole.backend import v2_product_ac_resources_approval as ac_approval
from netconsole.backend import v2_product_fit_ap_optical_approval as optical_approval
from netconsole.backend import v2_product_local_source as profile
from netconsole.backend import v2_product_runtime_admission as admission_module
from netconsole.backend import v2_product_ssh_credentials as ssh
from netconsole.backend import v2_product_trackside_optical_parent_route as route
from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.v2_catalog_ac_fit_ap_parent_child_adapter import CatalogAcFitApParentChildAdapter
from netconsole.backend.v2_persistent_collection_admission import catalog_collection_job_id
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
from netconsole.backend.v2_product_trackside_optical_parent import TracksideOpticalChildKind
from netconsole.backend.v2_product_trackside_optical_parent_route import install_persistent_trackside_optical_parent_route
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample, decide_pressure
from netconsole.core.v2_collection_scheduler import ScheduleAdmission
from netconsole.repositories.v2_parent_child_journal import read_parent_journal
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    _require_raw_tasks_history_binding, read_collection_history_task, read_collection_raw_evidence, read_collection_task,
)
from netconsole.repositories.v2_persistent_fit_ap_optical import read_fit_ap_optical_current
from netconsole.repositories.v2_persistent_management_address import MANAGEMENT_ADDRESS_PERIODS_DDL
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_ac_resources import _OUTPUTS
from test_v2_product_runtime_optical import ordinary  # noqa: F401
from test_v2_product_trackside_optical_parent_route import catalog_parent  # noqa: F401


@pytest.fixture
def optical_parent(request, ordinary, monkeypatch):  # noqa: F811
    runtime = ordinary.runtime
    with closing(ordinary.site._open("static")) as db:
        (ac_id, ac_address), = db.execute(
            "SELECT device_id,address_id FROM management_addresses WHERE address=?", ("192.0.2.44",),
        )
        (ap_address,), = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (ordinary.ap,),
        )

    vault = {}

    def protect(payload, entropy):
        digest = sha256(payload + entropy).digest()
        vault[digest, entropy] = payload
        return digest

    monkeypatch.setattr(ssh, "protect_windows_data", protect)
    monkeypatch.setattr(ssh, "unprotect_windows_data", lambda data, entropy: vault[data, entropy])
    monkeypatch.setattr(ssh, "_protected_profile", profile._protected_profile)
    monkeypatch.setattr(ssh, "_write_marker_handle", lambda path, body: path.write_bytes(body))
    store = ssh.ProductSshCredentialStore(runtime)
    credentials = ssh.SshConfiguration(22, "fixture", "synthetic")
    store.save(ac_id, ac_address, credentials)
    store.save(ordinary.ap, ap_address, credentials)
    for module in (ac_raw, ac_approval):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission_module.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission_module._reserve_persistent_v2_collector)
    monkeypatch.setattr(ac_raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(ac_capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = ac_raw._publish_approved_empty_pair
    monkeypatch.setattr(ac_raw, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=lambda path, body: path.write_bytes(body),
    ))

    @contextmanager
    def ac_transport(slot, *, credential_provider, **_kwargs):
        assert credential_provider(slot).slot == slot
        yield SimpleNamespace(host="192.0.2.44", send_command_timing=lambda command, **_kw: _OUTPUTS[command])

    initialize_ac = ProductRuntimeAcResourceCoordinator.__init__

    def with_disk_space(self, *args, **kwargs):
        initialize_ac(self, *args, **(kwargs | {"sample": lambda: ResourceSample(1 << 40)}))

    monkeypatch.setattr(ac_approval, "open_native_ac_resource_ssh_session", ac_transport)
    monkeypatch.setattr(ProductRuntimeAcResourceCoordinator, "__init__", with_disk_space)
    return request.getfixturevalue("catalog_parent"), ac_id, ap_address


@pytest.mark.parametrize(("operation", "action"), [
    (operation, action)
    for operation in ("AC_FIT_AP_RESOURCES", "FIT_AP_OPTICAL", "SWITCH_PORT_INVENTORY", "SWITCH_LLDP")
    for action in ("release", "parent_stop", "launch_stop", "disk_stop", "lifespan_stop")
] + [
    ("FIT_AP_OPTICAL", "ac_current_changed"),
    ("SWITCH_PORT_INVENTORY", "credential_revoked"),
    ("SWITCH_LLDP", "credential_revoked"),
])
def test_parent_preserves_original_child_under_connection_pressure(ordinary, optical_parent, monkeypatch, operation, action):  # noqa: F811
    from netconsole.application.rail_transit import v2_persistent_switch_ports as port_commands
    from netconsole.backend import v2_persistent_catalog as catalog
    from netconsole.backend import v2_product_switch_lldp_approval as lldp_approval
    from netconsole.backend import v2_product_switch_ports_approval as port_approval
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
    from test_v2_ground_switch_cycle import _use_native_fixture
    from test_v2_persistent_switch_lldp import _END, _HEADER, _ROW
    from test_v2_persistent_switch_ports import _INTERFACE, _LLDP, _OPTICAL

    product, ac_id, _ = optical_parent
    site, runtime = product.site, ordinary.runtime
    budget = ResourceBudget()
    normal = decide_pressure(ResourceSample(budget.disk_soft_bytes + 1), budget)
    limited = decide_pressure(ResourceSample(budget.disk_soft_bytes + 1, open_connections=budget.max_connections), budget)
    disk_stop = decide_pressure(ResourceSample(budget.disk_reserve_bytes), budget)
    arming, submitted, worker_blocked, waiting, released = Event(), Event(), Event(), Event(), Event()
    connections = []

    if operation.startswith("SWITCH_"):
        site.set_syslog_settings()
        write_device_metadata(site, product.switch, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
        ssh.ProductSshCredentialStore(runtime).save(product.switch, product.switch_address,
                                                  ssh.SshConfiguration(22, "fixture", "synthetic"))
        _use_native_fixture(monkeypatch)
        port_outputs = dict(zip(port_commands._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))

        def switch_transport(owner_operation):
            @contextmanager
            def session(slot, *, credential_provider, **_kwargs):
                assert credential_provider(slot).slot is slot
                output = (lambda _command, **_options: (_HEADER + _ROW + _END).decode()) if owner_operation == "SWITCH_LLDP" else (
                    lambda command, **_options: port_outputs[command]
                )
                yield SimpleNamespace(host=slot.approved_address, send_command_timing=output)
            return session

        for name, module in (("SWITCH_PORT_INVENTORY", port_approval), ("SWITCH_LLDP", lldp_approval)):
            monkeypatch.setattr(product.owners[name], "_sample", lambda: ResourceSample(budget.disk_soft_bytes + 1))
            monkeypatch.setattr(module, "open_native_switch_ssh_session", switch_transport(name))
        device_id = product.switch
        selector = {"role": "PRIMARY"}
        transport_module, transport_name = (
            lldp_approval if operation == "SWITCH_LLDP" else port_approval, "open_native_switch_ssh_session",
        )
    else:
        device_id = ac_id if operation == "AC_FIT_AP_RESOURCES" else ordinary.ap
        selector = {"role": "PRIMARY", "ap_name": "same name AP"}
        transport_module, transport_name = (
            (ac_approval, "open_native_ac_resource_ssh_session") if operation == "AC_FIT_AP_RESOURCES"
            else (optical_approval, "open_native_fit_ap_ssh_session")
        )
    transport = getattr(transport_module, transport_name)

    @contextmanager
    def tracked_transport(slot, **kwargs):
        connections.append(slot)
        with transport(slot, **kwargs) as session:
            yield session

    scheduler = ordinary.coordinator.batch.scheduler
    submit = scheduler.submit
    job_id = catalog_collection_job_id(operation, site.site_id, device_id)

    def track_submit(job, *args, **kwargs):
        if job == job_id and arming.is_set():
            submitted.set()
        return submit(job, *args, **kwargs)

    def pressure(_probe):
        if released.is_set():
            return disk_stop if action == "disk_stop" else normal
        if submitted.is_set() and current_thread().name.startswith("v2-collection-"):
            worker_blocked.set()
        elif worker_blocked.is_set():
            waiting.set()
        return limited if worker_blocked.is_set() else normal

    monkeypatch.setattr(transport_module, transport_name, tracked_transport)
    monkeypatch.setattr(scheduler, "submit", track_submit)
    monkeypatch.setattr(catalog.CatalogRuntimeResourceProbe, "__call__", pressure)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    child_kind = "AC_RESOURCES" if operation == "AC_FIT_AP_RESOURCES" else operation

    def start(client, key):
        response = client.post(base + "/start", params=product.parent_scope, json=selector,
                               headers=product.headers | {"Idempotency-Key": key * 32})
        assert response.status_code == 202, response.text
        return product.parent_scope | {"parent_task_id": response.json()["parent_task_id"]}

    def selected_child(body):
        return next(item for item in body["items"] if item["kind"] == child_kind and int(item["target_id"]) == device_id)

    def status(client, scope):
        response = client.get(base + "/status", params=scope, headers=product.headers)
        assert response.status_code == 200, response.text
        return response.json()

    def wait_until(read, done):
        deadline = monotonic() + 8
        while True:
            result = read()
            if done(result):
                return result
            assert monotonic() < deadline, result
            sleep(0.02)

    fallback = Timer(8, released.set)
    fallback.daemon = True
    try:
        with TestClient(product.app) as client:
            try:
                first = start(client, "a")
                terminal = {"completed", "partial", "failed", "cancelled"}
                previous = selected_child(wait_until(lambda: status(client, first), lambda body: body["status"] in terminal))
                assert previous["state"] == "observed"
                assert len(connections) == 1
                with runtime.hold_site() as (native, _, __):
                    previous_raw = read_collection_raw_evidence(native, int(previous["task_id"]))
                arming.set()
                scope = start(client, "b")
                assert waiting.wait(5), status(client, scope)
                original = selected_child(status(client, scope))
                task_id, session_id = int(original["task_id"]), int(original["session_id"])
                with runtime.hold_site() as (native, _, __):
                    admitted = read_collection_task(native, task_id)
                    assert (admitted.session_id, admitted.operation, admitted.state) == (session_id, operation, "ADMITTED")
                    assert read_collection_history_task(native, task_id) is None
                assert len(connections) == 1
                assert scheduler.job_state(job_id) is None

                if action == "parent_stop":
                    stop = client.post(base + "/stop", params=scope, headers=product.headers)
                    assert stop.status_code == 200, stop.text
                elif action == "launch_stop":
                    wait_until(lambda: client.post("/api/v2/integer/unattended/stop", params=product.stop_scope,
                                                  headers=product.headers), lambda response: response.status_code == 200)
                elif action == "lifespan_stop":
                    fallback.start()
                else:
                    if action == "ac_current_changed":
                        with closing(site._open("dynamic", writable=True)) as db, db:
                            assert db.execute("DELETE FROM fit_ap_resource_current WHERE ac_id=?", (ac_id,)).rowcount == 1
                    if action == "credential_revoked":
                        store = ssh.ProductSshCredentialStore(runtime)
                        credential = store.status(product.switch, product.switch_address)
                        store.reset(product.switch, product.switch_address, expected_scope=credential["scope_key"])
                    released.set()
                if action != "lifespan_stop":
                    settled = selected_child(wait_until(lambda: status(client, scope), lambda body: body["status"] in terminal))
                    assert (int(settled["task_id"]), int(settled["session_id"])) == (task_id, session_id)
            except BaseException:
                released.set()
                raise
    finally:
        fallback.cancel()

    if action == "lifespan_stop":
        assert not released.is_set(), "lifespan waited for the fixture to restore connection capacity"
    with runtime.hold_site() as (native, _, __):
        assert read_collection_raw_evidence(native, int(previous["task_id"])) == previous_raw
        journal = read_parent_journal(native, int(scope["parent_task_id"]))
        assert journal.aggregate_state in {"SUCCEEDED", "PARTIAL", "FAILED", "CANCELLED"}
        latest = read_collection_history_task(native, task_id)
        assert latest.session_id == session_id and latest.operation == operation
        if action in {"ac_current_changed", "credential_revoked"}:
            reason = ("parent_ac_current_changed_before_dispatch" if action == "ac_current_changed"
                      else "SAVED_SWITCH_SSH_CREDENTIAL_UNAVAILABLE")
            assert latest.outcome == "FAILED"
            assert _require_raw_tasks_history_binding(native, latest) == reason
        else:
            assert latest.outcome == ("OBSERVED" if action == "release" else "CANCELLED")
        assert (latest.raw_receipt_sha256 is not None) == (action == "release")
        assert len(connections) == (2 if action == "release" else 1)


@pytest.mark.parametrize("close_address", (False, True), ids=("corrected_ip", "closed_address"))
def test_product_archive_replays_original_optical_history_and_raw_after_restart(ordinary, optical_parent, close_address):  # noqa: F811
    product, ac_id, address_id = optical_parent
    f = ordinary
    base = "/api/v2/integer/catalog/fit-ap-optical"
    parent = base + "/parent"
    safe_max = 2**53 - 1
    with closing(f.site._open("tasks", writable=True)) as tasks, tasks:
        tasks.execute("INSERT INTO tasks(task_id,state) VALUES (?, 'CANCELLED')", (safe_max,))
        tasks.execute("INSERT INTO sqlite_sequence(name,seq) SELECT 'sessions',? WHERE NOT EXISTS "
                      "(SELECT 1 FROM sqlite_sequence WHERE name='sessions')", (safe_max,))
        tasks.execute("UPDATE sqlite_sequence SET seq=? WHERE name='sessions'", (safe_max,))
    started_at = time_ns()
    with TestClient(product.app) as client:
        started = client.post(parent + "/start", params=product.parent_scope,
                              headers=product.headers | {"Idempotency-Key": "e" * 32},
                              json={"role": "PRIMARY", "ap_name": "same name AP"})
        assert started.status_code == 202, started.text
        parent_id = started.json()["parent_task_id"]
        assert parent_id == str(safe_max + 1)
        deadline = monotonic() + 8
        while monotonic() < deadline:
            status = client.get(parent + "/status", params=product.parent_scope | {"parent_task_id": parent_id},
                                headers=product.headers)
            assert status.status_code == 200, status.text
            detail = status.json()
            if detail["status"] in {"completed", "partial", "failed", "cancelled"}:
                break
            sleep(0.01)
        else:
            pytest.fail(f"original optical parent did not finish: {status.text}")
        assert detail["status"] == "completed", detail

    # Archive reads use the original receipt after a Static correction or a closed address period.
    with closing(f.site._open("static", writable=True)) as db, db:
        if close_address:
            successor = db.execute(
                "INSERT INTO management_addresses(device_id,role,address) VALUES (?,'PRIMARY','192.0.2.99')", (f.ap,),
            ).lastrowid
            changed_at = time_ns()
            db.execute(MANAGEMENT_ADDRESS_PERIODS_DDL)
            db.execute("INSERT INTO management_address_periods(address_id,closed_at_ns,successor_address_id) VALUES (?,?,?)",
                       (address_id, changed_at, successor))
            db.execute("INSERT INTO management_address_periods(address_id,opened_at_ns) VALUES (?,?)", (successor, changed_at))
        else:
            db.execute("UPDATE management_addresses SET address='192.0.2.99' WHERE address_id=?", (address_id,))
    with closing(f.site._open("tasks")) as db:
        original_tasks = db.execute("SELECT task_id,state FROM tasks ORDER BY task_id").fetchall()
        assert (int(parent_id), "COMPLETED") in original_tasks
    cold_runtime = admission_module.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "b" * 32)
    cold_owner = ProductRuntimeOpticalCoordinator(
        cold_runtime, "FIT_AP_OPTICAL", budget=f.coordinator._budget, sample=f.coordinator._sample,
    )
    with product.open_product(cold_runtime, cold_owner) as cold, TestClient(cold.app) as client:
        scope, headers = cold.parent_scope, cold.headers
        assert client.get(parent + "/archive", params=scope).status_code == 401
        assert client.get(parent + "/archive", params=product.parent_scope, headers=headers).status_code == 409
        archive = client.get(parent + "/archive", params=scope, headers=headers)
        assert archive.status_code == 200 and archive.headers["Cache-Control"] == "no-store", archive.text
        entry, = archive.json()["items"]
        assert (entry["parent_task_id"], entry["status"], entry["role"]) == (parent_id, "completed", "PRIMARY")
        restored = client.get(parent + "/status", params=scope | {"parent_task_id": parent_id}, headers=headers)
        assert restored.status_code == 200, restored.text
        restored = restored.json()
        assert restored["parent_task_id"] == parent_id and restored["launch_id"] == cold_runtime.launch_id
        by_kind = {item["kind"]: item for item in restored["items"]}
        assert set(by_kind) == {"FIT_AP_OPTICAL", "AC_RESOURCES"}
        item = by_kind["FIT_AP_OPTICAL"]
        original = next(row for row in detail["items"] if row["kind"] == "FIT_AP_OPTICAL")
        assert item == original
        assert (item["target_id"], item["ac_id"], item["address_id"], item["address"], item["role"]) == (
            str(f.ap), str(ac_id), str(address_id), "192.0.2.12", "PRIMARY",
        )
        history = client.get(base + "/local-history", params=scope | {
            "fit_ap_id": item["target_id"], "address_id": item["address_id"],
            "from_ns": str(started_at), "before_ns": str(time_ns() + 1),
        }, headers=headers)
        assert history.status_code == 200, history.text
        optical, = history.json()["items"]
        assert (optical["task_id"], optical["session_id"], optical["raw_receipt_sha256"]) == (
            item["task_id"], item["session_id"], item["raw_receipt_sha256"],
        )
        assert optical["observations"][0]["rx_dbm"] == -7.55
        if close_address:
            current_scope = scope | {"fit_ap_id": item["target_id"], "address_id": item["address_id"]}
            assert client.get(base, params=current_scope, headers=headers).status_code == 403
            current = client.get(base, params=current_scope | {"address_id": str(successor)}, headers=headers)
            assert current.status_code == 200 and current.json()["items"] == [], current.text
        for kind, child in by_kind.items():
            task_id, session_id = child["task_id"], child["session_id"]
            assert all(isinstance(value, str) and int(value) > safe_max for value in (task_id, session_id))
            summary = client.get(f"/api/v2/integer/tasks/{task_id}", params=scope, headers=headers)
            assert summary.status_code == 200, summary.text
            row = summary.json()["task"]
            operation = "AC_FIT_AP_RESOURCES" if kind == "AC_RESOURCES" else kind
            assert (row["task_id"], row["session_id"], row["operation"], row["outcome"], row["fact_count"]) == (
                task_id, session_id, operation, "OBSERVED", child["fact_count"],
            )
            path = f"/api/v2/integer/tasks/history/{task_id}/raw"
            raw_scope = scope | {"session_id": session_id, "receipt_sha256": child["raw_receipt_sha256"]}
            replay = client.get(path, params=raw_scope, headers=headers)
            assert replay.status_code == 200 and replay.headers["Cache-Control"] == "no-store", replay.text
            assert replay.headers["X-NetConsole-Raw-Receipt-SHA256"] == child["raw_receipt_sha256"]
            with cold_runtime.hold_site() as (native, _, __):
                _, payload, _ = read_collection_raw_evidence(native, int(task_id))
            assert replay.content == payload
            assert replay.headers["X-NetConsole-Raw-Payload-SHA256"] == sha256(payload).hexdigest()
            assert client.get(path, params=raw_scope | {"session_id": str(int(session_id) + 1)}, headers=headers).status_code == 409
        assert client.get(parent + "/current", params=scope, headers=headers).json()["status"] == "idle"
    with closing(f.site._open("tasks")) as db:
        assert db.execute("SELECT task_id,state FROM tasks ORDER BY task_id").fetchall() == original_tasks
    assert f.calls == ["display transceiver diagnosis interface", "closed"]


@pytest.mark.parametrize("reset_credential", [False, True], ids=["rotated", "revoked"])
def test_parent_optical_revalidates_saved_credential_at_dispatch(ordinary, optical_parent, monkeypatch, reset_credential):  # noqa: F811
    product, _, address_id = optical_parent
    scheduler = ordinary.coordinator.batch.scheduler
    store = ssh.ProductSshCredentialStore(ordinary.runtime)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    job_id = catalog_collection_job_id("FIT_AP_OPTICAL", product.site.site_id, ordinary.ap)
    slot_release, optical_queued = Event(), Event()
    blockers = []
    used_login = []
    submit = scheduler.submit
    open_session = optical_approval.open_native_fit_ap_ssh_session

    def record_login(slot, *, credential_provider, **kwargs):
        def provide(target):
            credential = credential_provider(target)
            used_login.append((credential.port, credential.username))
            return credential

        return open_session(slot, credential_provider=provide, **kwargs)

    def queue_optical(job, device, run, **kwargs):
        if job != job_id:
            return submit(job, device, run, **kwargs)
        for index in range(scheduler.max_active):
            entered = Event()

            def hold_slot(_stop, ready=entered):
                ready.set()
                assert slot_release.wait(8)

            blocker = f"fixture:{index}"
            status, future = submit(blocker, blocker, hold_slot)
            assert status == ScheduleAdmission.ACCEPTED and entered.wait(3)
            blockers.append(future)
        ticket = submit(job, device, run, **kwargs)
        assert ticket[0] == ScheduleAdmission.ACCEPTED and scheduler.job_state(job_id) == "QUEUED"
        optical_queued.set()
        return ticket

    def start(client, request_id):
        response = client.post(base + "/start", params=product.parent_scope,
                               headers=product.headers | {"Idempotency-Key": request_id},
                               json={"role": "PRIMARY", "ap_name": "same name AP"})
        assert response.status_code == 202, response.text
        return product.parent_scope | {"parent_task_id": response.json()["parent_task_id"]}

    def finish(client, scope):
        deadline = monotonic() + 8
        while monotonic() < deadline:
            response = client.get(base + "/status", params=scope, headers=product.headers)
            assert response.status_code == 200, response.text
            detail = response.json()
            if detail["status"] in {"completed", "partial", "failed", "cancelled"}:
                return detail
            sleep(0.01)
        pytest.fail(f"optical parent did not finish: {response.text}")

    with TestClient(product.app) as client:
        assert finish(client, start(client, "e" * 32))["status"] == "completed"
        before_calls = list(ordinary.calls)
        with ordinary.runtime.hold_site() as (native, _, __):
            previous = read_fit_ap_optical_current(native, fit_ap_id=ordinary.ap, address_id=address_id, after="", limit=8)
        assert previous
        monkeypatch.setattr(optical_approval, "open_native_fit_ap_ssh_session", record_login)
        monkeypatch.setattr(scheduler, "submit", queue_optical)
        try:
            scope = start(client, "d" * 32)
            assert optical_queued.wait(5), "FIT-AP ticket did not enter the shared scheduler queue"
            if reset_credential:
                store.reset(ordinary.ap, address_id)
            else:
                store.save(ordinary.ap, address_id, ssh.SshConfiguration(2222, "rotated-fixture", "new-synthetic"),
                           replace_existing=True)
        finally:
            slot_release.set()
        for blocker in blockers:
            blocker.result(timeout=5)

        detail = finish(client, scope)
        item, = (row for row in detail["items"] if row["kind"] == "FIT_AP_OPTICAL")
        assert scheduler.budget_snapshot()["reserved_raw_bytes"] == 0
        assert scheduler.budget_snapshot()["dispatched_slots"] == 0
        with ordinary.runtime.hold_site() as (native, _, __):
            task = read_collection_task(native, int(item["task_id"]))
            history = read_collection_history_task(native, task.task_id)
            current = read_fit_ap_optical_current(native, fit_ap_id=ordinary.ap, address_id=address_id, after="", limit=8)
            if reset_credential:
                assert _require_raw_tasks_history_binding(native, history) == "saved_credential_unavailable_before_dispatch"
        assert task.session_id == history.session_id == int(item["session_id"])
        if reset_credential:
            assert (detail["status"], item["state"]) == ("partial", "failed")
            assert (task.state, task.outcome, history.outcome, history.raw_receipt_sha256) == ("FAILED", "FAILED", "FAILED", None)
            assert task.fact_count is None and current == previous
            assert used_login == [] and ordinary.calls == before_calls
            assert client.get(base + "/status", params=scope, headers=product.headers).json() == detail
        else:
            assert (detail["status"], item["state"]) == ("completed", "observed")
            assert (task.state, task.outcome, history.outcome) == ("COMPLETED", "OBSERVED", "OBSERVED")
            assert history.raw_receipt_sha256 == item["raw_receipt_sha256"] and current != previous
            assert used_login == [(2222, "rotated-fixture")]
            assert ordinary.calls == before_calls + ["display transceiver diagnosis interface", "closed"]


@pytest.mark.parametrize("view", ["live", "cold", "no-raw"])
def test_parent_optical_preserves_exact_drain_receipt(ordinary, optical_parent, monkeypatch, view):  # noqa: F811
    product, ac_id, address_id = optical_parent
    f = ordinary
    coordinator = f.coordinator
    scheduler = coordinator.batch.scheduler
    device_key = f"{product.site.site_id}:{f.ap}"
    controller_key = f"{product.site.site_id}:{ac_id}"
    job_key = catalog_collection_job_id("FIT_AP_OPTICAL", product.site.site_id, f.ap)
    close_confirmed = Event()
    with_raw = view != "no-raw"
    open_session = optical_approval.open_native_fit_ap_ssh_session

    @contextmanager
    def optical_transport(slot, **kwargs):
        if with_raw:
            with open_session(slot, **kwargs) as session:
                yield session
        raise HostFitApSshCloseUnconfirmed("synthetic FIT-AP close pending", close_confirmed.is_set)

    monkeypatch.setattr(optical_approval, "open_native_fit_ap_ssh_session", optical_transport)
    if view == "cold":
        dispatch = coordinator.dispatch_parent_child

        def lose_parent_result(prepared, **kwargs):
            dispatch(prepared, **kwargs)
            raise RuntimeError("synthetic interruption before parent journals child evidence")

        monkeypatch.setattr(coordinator, "dispatch_parent_child", lose_parent_result)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"

    def optical_item(response):
        return next(item for item in response.json()["items"]
                    if item["kind"] == "FIT_AP_OPTICAL" and item["target_id"] == str(f.ap))

    with TestClient(product.app) as client:
        started = client.post(f"{base}/start", params=product.parent_scope,
                              headers=product.headers | {"Idempotency-Key": "e" * 32},
                              json={"role": "PRIMARY", "ap_name": "same name AP"})
        assert started.status_code == 202, started.text
        scope = product.parent_scope | {"parent_task_id": started.json()["parent_task_id"]}
        parked = None
        try:
            deadline = monotonic() + 6
            while monotonic() < deadline:
                status = client.get(f"{base}/status", params=scope, headers=product.headers)
                assert status.status_code == 200, status.text
                item = optical_item(status)
                if item.get("task_id"):
                    task_id, session_id = int(item["task_id"]), int(item["session_id"])
                    parked = coordinator._parent_child_owner(task_id, session_id).owner
                    if parked.unattended_state == "DRAIN_UNCONFIRMED" and not scheduler.owns_job(job_key, parked):
                        break
                sleep(0.01)
            else:
                pytest.fail(f"original FIT-AP Owner did not reach native close uncertainty: {status.text}")

            with f.runtime.hold_site() as (native, _, __):
                history = read_collection_history_task(native, task_id)
                assert history.outcome == "DRAIN_UNCONFIRMED" and history.fact_count is None
                assert (history.raw_receipt_sha256 is not None) == with_raw
                if with_raw:
                    _, payload, receipt = read_collection_raw_evidence(native, task_id)
                    assert 0 < json.loads(receipt)["observed_at_ns"] <= history.observed_at_ns
                before_current = read_fit_ap_optical_current(
                    native, fit_ap_id=f.ap, address_id=address_id, after="", limit=8,
                )

            if view == "cold":
                cold_runtime = admission_module.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "b" * 32)
                cold = ProductRuntimeOpticalCoordinator(
                    cold_runtime, "FIT_AP_OPTICAL", budget=coordinator._budget, sample=coordinator._sample,
                )
                adapter = CatalogAcFitApParentChildAdapter(cold, "FIT_AP_OPTICAL")
                evidence = adapter.read_parent_child(task_id, session_id)
                assert (evidence.outcome, evidence.raw_receipt_sha256, evidence.fact_count) == (
                    "DRAIN_UNCONFIRMED", history.raw_receipt_sha256, None,
                )
                assert evidence.receipt_refs == (
                    {"kind": "raw_payload", "id": history.raw_file_id, "sha256": sha256(payload).hexdigest()},
                    {"kind": "raw_receipt", "id": history.receipt_file_id, "sha256": sha256(receipt).hexdigest()},
                )
                assert not adapter.cancel_parent_child(task_id, session_id)
                with pytest.raises(PermissionError, match="exact persisted FIT-AP parent child"):
                    adapter.read_parent_child(task_id, session_id + 1)
                with closing(f.site._open("tasks", writable=True)) as tasks, closing(
                    f.site._open("history", writable=True),
                ) as index, tasks, index:
                    tasks.execute("UPDATE collection_admissions SET completed_at_ns=1 WHERE task_id=?", (task_id,))
                    index.execute("UPDATE collection_history_index SET observed_at_ns=1 WHERE task_id=?", (task_id,))
                try:
                    with pytest.raises(ValueError, match="capture time follows its durable completion time"):
                        adapter.read_parent_child(task_id, session_id)
                finally:
                    with closing(f.site._open("tasks", writable=True)) as tasks, closing(
                        f.site._open("history", writable=True),
                    ) as index, tasks, index:
                        timestamp = (history.observed_at_ns, task_id)
                        tasks.execute("UPDATE collection_admissions SET completed_at_ns=? WHERE task_id=?", timestamp)
                        index.execute("UPDATE collection_history_index SET observed_at_ns=? WHERE task_id=?", timestamp)

                assert item["state"] == "running"
                app = FastAPI()
                token, = product.headers.values()
                app.add_middleware(DesktopSessionMiddleware, token=token)
                static = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
                startup_drained = install_persistent_trackside_optical_parent_route(
                    app, static, cold_runtime.launch_id, runtime=cold_runtime, launch_stopping=lambda: False,
                    adapters={TracksideOpticalChildKind.FIT_AP_OPTICAL: adapter},
                )
                with TestClient(app) as restarted:
                    deadline = monotonic() + 6
                    while not startup_drained() and monotonic() < deadline:
                        sleep(0.01)
                    assert startup_drained()
                    cold_scope = scope | {"requested_launch_id": cold_runtime.launch_id}
                    readback = restarted.get(f"{base}/status", params=cold_scope, headers=product.headers)
                    assert readback.status_code == 200, readback.text
                    restored = optical_item(readback)
                    assert (restored["state"], restored["raw_receipt_sha256"], int(restored["task_id"]),
                            int(restored["session_id"])) == (
                        "drain_unconfirmed", history.raw_receipt_sha256, task_id, session_id,
                    )
                assert not cold._prepared

            assert scheduler.owns_parked_device(device_key, parked)
            assert scheduler.budget_snapshot()["reserved_raw_bytes"] > 0
            for key in (device_key, controller_key):
                assert scheduler.submit(f"blocked:{key}", key, lambda _stop: None) == (
                    ScheduleAdmission.DRAIN_UNCONFIRMED, None,
                )
            assert not f.runtime.collector_guard_drained
            stale = client.post(f"{base}/stop", params=scope | {"requested_launch_id": "0" * 32}, headers=product.headers)
            assert stale.status_code == 409
            pending = client.post(f"{base}/stop", params=scope, headers=product.headers)
            assert pending.status_code == 200, pending.text
            item = optical_item(pending)
            assert (item["state"], item["raw_receipt_sha256"], item["fact_count"]) == (
                "drain_unconfirmed", history.raw_receipt_sha256, None,
            )

            close_confirmed.set()
            if with_raw:
                path = product.site.directory / "raw" / history.raw_locator
                path.write_bytes(payload + b"damaged")
                try:
                    blocked = client.post(f"{base}/stop", params=scope, headers=product.headers)
                    assert blocked.status_code == 409
                    assert scheduler.owns_parked_device(device_key, parked) and not f.runtime.collector_guard_drained
                finally:
                    path.write_bytes(payload)
            settled = client.post(f"{base}/stop", params=scope, headers=product.headers)
            assert settled.status_code == 200, settled.text
            assert optical_item(settled) == item | {"state": "failed", "reason_code": None}
            assert not scheduler.owns_parked_device(device_key, parked)
            assert scheduler.budget_snapshot()["reserved_raw_bytes"] == 0 and f.runtime.collector_guard_drained
            successor_request = "9" * 32
            coordinator.prepare(f.ap, address_id, successor_request)
            successor = coordinator._prepared[successor_request].owner._runtime_binding.admission
            assert (successor.task_id, successor.session_id) != (task_id, session_id)
            assert client.post(f"{base}/stop", params=scope, headers=product.headers).json() == settled.json()
            with f.runtime.hold_site() as (native, _, __):
                final = read_collection_history_task(native, task_id)
                assert (final.outcome, final.observed_at_ns, final.raw_receipt_sha256) == (
                    "FAILED", history.observed_at_ns, history.raw_receipt_sha256,
                )
                if with_raw:
                    assert read_collection_raw_evidence(native, task_id) == (final, payload, receipt)
                assert read_collection_task(native, successor.task_id).state == "ADMITTED"
                assert read_fit_ap_optical_current(native, fit_ap_id=f.ap, address_id=address_id,
                                                  after="", limit=8) == before_current
            if view == "cold":
                terminal = adapter.read_parent_child(task_id, session_id)
                assert (terminal.outcome, terminal.raw_receipt_sha256, terminal.receipt_refs) == (
                    "FAILED", evidence.raw_receipt_sha256, evidence.receipt_refs,
                )
            assert f.calls == (["display transceiver diagnosis interface", "closed"] if with_raw else [])
        finally:
            close_confirmed.set()
            if parked is not None and not coordinator.recover_parked_owner(parked, scheduler, f.ap):
                parked.confirm_drain()


def test_unified_stop_waits_for_recovered_optical_parent(ordinary, optical_parent, monkeypatch):  # noqa: F811
    live, _, address_id = optical_parent
    f = ordinary
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    close_confirmed = Event()
    open_session = optical_approval.open_native_fit_ap_ssh_session

    @contextmanager
    def delayed_close(slot, **kwargs):
        with open_session(slot, **kwargs) as session:
            yield session
        raise HostFitApSshCloseUnconfirmed("synthetic FIT-AP close pending", close_confirmed.is_set)

    monkeypatch.setattr(optical_approval, "open_native_fit_ap_ssh_session", delayed_close)
    with TestClient(live.app) as original:
        started = original.post(f"{base}/start", params=live.parent_scope,
                                headers=live.headers | {"Idempotency-Key": "f" * 32},
                                json={"role": "PRIMARY", "ap_name": "same name AP"})
        assert started.status_code == 202, started.text
        parent_id = started.json()["parent_task_id"]
        original_scope = live.parent_scope | {"parent_task_id": parent_id}
        deadline = monotonic() + 8
        while monotonic() < deadline:
            before = original.get(f"{base}/status", params=original_scope, headers=live.headers).json()
            if before["status"] == "drain_unconfirmed":
                break
            sleep(0.01)
        else:
            pytest.fail(f"original parent did not record the native drain: {before}")

        original_item = next(item for item in before["items"] if item["kind"] == "FIT_AP_OPTICAL")
        task_id = int(original_item["task_id"])
        with f.runtime.hold_site() as (site, _, __):
            before_history, payload, receipt = read_collection_raw_evidence(site, task_id)
            before_current = read_fit_ap_optical_current(site, fit_ap_id=f.ap, address_id=address_id, after="", limit=8)

        pending = original.post("/api/v2/integer/unattended/stop", params=live.stop_scope, headers=live.headers)
        assert pending.status_code == 202, pending.text
        runtime = admission_module.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "b" * 32)
        optical = ProductRuntimeOpticalCoordinator(
            runtime, "FIT_AP_OPTICAL", budget=f.coordinator._budget, sample=f.coordinator._sample,
        )
        with live.open_product(runtime, optical) as restarted, TestClient(restarted.app) as cold:
            recovered_scope = restarted.parent_scope | {"parent_task_id": parent_id}

            def stop():
                return cold.post("/api/v2/integer/unattended/stop", params=restarted.stop_scope, headers=restarted.headers)

            try:
                blocked = stop()
                assert (blocked.status_code, blocked.json()["state"]) == (202, "DRAIN_PENDING"), blocked.text
                recovered = cold.get(f"{base}/status", params=recovered_scope, headers=restarted.headers).json()
                assert recovered["status"] == "drain_unconfirmed" and recovered["items"] == before["items"]
            finally:
                close_confirmed.set()
                deadline = monotonic() + 8
                while pending.status_code == 202 and monotonic() < deadline:
                    pending = original.post("/api/v2/integer/unattended/stop", params=live.stop_scope, headers=live.headers)
                    sleep(0.01)
                assert pending.status_code == 200, pending.text

            closed = stop()
            assert (closed.status_code, closed.json()["state"]) == (200, "DRAINED"), closed.text
            assert stop().json() == closed.json()
            assert not optical._prepared
            settled = cold.get(f"{base}/status", params=recovered_scope, headers=restarted.headers).json()
            assert settled["parent_task_id"] == parent_id
            settled_item = next(item for item in settled["items"] if item["kind"] == "FIT_AP_OPTICAL")
            assert settled_item == original_item | {"state": "failed", "reason_code": None}
            with runtime.hold_site() as (site, _, __):
                history, cold_payload, cold_receipt = read_collection_raw_evidence(site, task_id)
                assert (history.outcome, history.generation_id, history.raw_receipt_sha256) == (
                    "FAILED", before_history.generation_id, before_history.raw_receipt_sha256,
                )
                assert (cold_payload, cold_receipt) == (payload, receipt)
                assert read_fit_ap_optical_current(site, fit_ap_id=f.ap, address_id=address_id, after="", limit=8) == before_current
    assert f.calls == ["display transceiver diagnosis interface", "closed"]


def test_optical_parent_cancel_intent_survives_child_process_exit(ordinary, optical_parent, monkeypatch):  # noqa: F811
    product, _, _ = optical_parent
    f = ordinary
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    reached = Event()
    release = Event()
    to_thread = route.asyncio.to_thread

    async def pause_dispatch(function, *args):
        if function.__name__ == "dispatch_parent":
            reached.set()
            assert await to_thread(release.wait, 20)
        return await to_thread(function, *args)

    monkeypatch.setattr(route.asyncio, "to_thread", pause_dispatch)
    with TestClient(product.app) as original:
        try:
            started = original.post(f"{base}/start", params=product.parent_scope,
                                    headers=product.headers | {"Idempotency-Key": "c" * 32},
                                    json={"role": "PRIMARY", "ap_name": "same name AP"})
            assert started.status_code == 202 and reached.wait(3), started.text
            parent_id = str(started.json()["parent_task_id"])
            with f.runtime.hold_site() as (site, _, __):
                parent = read_parent_journal(site, int(parent_id))
            process = subprocess.run(
                [sys.executable, "-c", """
import os
import sys
from pathlib import Path
from threading import Event
from netconsole.repositories.v2_parent_child_journal import request_parent_cancel
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite

path, site_id, parent_id, revision = sys.argv[1:]
assert 'test-data' in Path(path).parts and os.environ['NETCONSOLE_RUNTIME_MODE'] == 'test'
site = _ReadOnlySite(Path(path), int(site_id), Event())
assert request_parent_cancel(site, int(parent_id), expected_revision=int(revision)).cancel_intent
os._exit(79)
""", str(f.site.directory), str(f.site.site_id), parent_id, str(parent.revision)],
                env=os.environ | {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
                capture_output=True, text=True, timeout=15, check=False,
            )
            assert process.returncode == 79, process.stdout + process.stderr
            runtime = admission_module.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "b" * 32)
            optical = ProductRuntimeOpticalCoordinator(
                runtime, "FIT_AP_OPTICAL", budget=f.coordinator._budget, sample=f.coordinator._sample,
            )
            with product.open_product(runtime, optical) as restarted, TestClient(restarted.app) as cold:
                scope = restarted.parent_scope | {"parent_task_id": parent_id}
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    recovered = cold.get(f"{base}/status", params=scope, headers=restarted.headers).json()
                    if recovered["status"] == "cancelled":
                        break
                    sleep(0.01)
                else:
                    pytest.fail(f"cold startup did not finish the original cancelled parent: {recovered}")
                assert str(recovered["parent_task_id"]) == parent_id
                assert all(item["state"] == "cancelled" and item["task_id"] is None for item in recovered["items"])
                assert not optical._prepared
        finally:
            release.set()
    assert not f.calls
