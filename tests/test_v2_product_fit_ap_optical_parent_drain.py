"""Catalog parent coverage using real AC and FIT-AP Owners and synthetic SSH."""

import json
from contextlib import closing, contextmanager
from hashlib import sha256
from threading import Event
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
from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.v2_catalog_ac_fit_ap_parent_child_adapter import CatalogAcFitApParentChildAdapter
from netconsole.backend.v2_persistent_collection_admission import catalog_collection_job_id
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
from netconsole.backend.v2_product_trackside_optical_parent import TracksideOpticalChildKind
from netconsole.backend.v2_product_trackside_optical_parent_route import install_persistent_trackside_optical_parent_route
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceSample
from netconsole.core.v2_collection_scheduler import ScheduleAdmission
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_collection_history_task, read_collection_raw_evidence, read_collection_task,
)
from netconsole.repositories.v2_persistent_fit_ap_optical import read_fit_ap_optical_current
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


def test_product_archive_replays_original_optical_history_and_raw_after_restart(ordinary, optical_parent):  # noqa: F811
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

    # Static metadata may change while the original journal and History retain their own identities.
    with closing(f.site._open("static", writable=True)) as db, db:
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

        def lose_parent_result(prepared):
            dispatch(prepared)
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
