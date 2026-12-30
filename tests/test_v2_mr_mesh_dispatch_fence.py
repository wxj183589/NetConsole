from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
from shutil import copyfile
from sqlite3 import connect
from threading import Event
from time import time_ns
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as mesh
from netconsole.application.rail_transit.v2_persistent_raw_pair import _publish_approved_empty_pair
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_mr_mesh_approval as approvals
from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend import v2_product_runtime_mr_mesh_recovery as recovery
from netconsole.backend.v2_persistent_collection_admission import catalog_collection_job_id
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
from netconsole.backend.v2_product_static_publication import catalog_successor_bytes
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import Pressure, ResourceAction, ResourceBudget, ResourceSample
from netconsole.core.v2_collection_scheduler import ScheduleAdmission
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories import v2_mr_runtime_dispatch_origins as mr_origins
from netconsole.repositories.v2_config_snapshot_schema import upgrade_stopped_config_schema
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_integer_foundation import (
    PersistentIntegerSite, _create_vehicle_assignment_schema, initialize_integer_site,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    _tasks_transaction,
    confirm_collection_drain, finish_collection_task, read_collection_history_task, read_collection_task,
    transition_collection_task,
)
from netconsole.repositories.v2_persistent_device_replacement import register_device_replacement
from netconsole.repositories.v2_persistent_mr_mesh_link import start_mr_mesh_dispatch
from netconsole.repositories.v2_persistent_rail_base_data import (
    add_vehicle_device_address_assignment, close_vehicle_device_address_assignment,
)
from netconsole.storage.v2_catalog_operator_receipt import read_approved_catalog_receipt
from test_v2_config_snapshot_cold_recovery import _write_closed_launch_fixture
from test_v2_integer_catalog import isolated  # noqa: F401
from test_v2_persistent_mr_mesh_link import _CHANNEL_BUSY_RESPONSE, _RESPONSE
from test_v2_product_heartbeat_approval import _wait
from test_v2_product_runtime_heartbeat import enrolled, runtime_site_fixture  # noqa: F401


@pytest.fixture
def mr_admission(monkeypatch, tmp_path, enrolled, request):
    selection = getattr(request, "param", "MR_MESH_LINK")
    operation, radio = selection if isinstance(selection, tuple) else (selection, None)
    runtime, leaf, _, pin, _ = runtime_site_fixture(
        monkeypatch, tmp_path, enrolled, channel_busy=True, switch_history=operation == "MR_MESH_SWITCH_HISTORY",
        writable_receipt=True,
    )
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

    old = owner(runtime, operation)
    request_id = "d" * 32
    old.prepare(11, 21, request_id, radio=radio)
    prior = old.exact_dispatch_owner(11, 21, request_id)._drain_admission()
    return runtime, owner, prior, calls, old


def _publish_replacement_fixture(runtime, site):
    previous = runtime.static_receipt
    marker = previous.root / ".netconsole-v2-persistent"
    receipt_file = runtime._selection.location.directory / "catalog-enrollment.json"
    digest = sha256(site._export_complete_static_snapshot()).hexdigest()
    marker_bytes, receipt_bytes = catalog_successor_bytes(json.loads(marker.read_bytes()), receipt_file.read_bytes(), digest)
    marker.write_bytes(marker_bytes)
    receipt_file.write_bytes(receipt_bytes)
    successor = read_approved_catalog_receipt(
        runtime._selection.location, expected_site_id=previous.site_id, expected_site_schema=previous.site_schema,
    )
    runtime.accept_static_successor(previous, successor)
    return previous


_ORDINARY_MR_RECOVERY_CASES = (
    ("empty", "FAILED"),
    ("sealed", "RAW_ONLY"),
    ("retired-empty", "FAILED"),
    ("replaced-sealed", "RAW_ONLY"),
    ("replaced-wrong-task", "RUNNING"),
    ("partial-pair", "RUNNING"),
    ("wrong-task", "RUNNING"),
    ("wrong-operation", "RUNNING"),
    ("missing-origin", "RUNNING"),
    ("existing-facts", "RUNNING"),
    ("replaced-raw-file", "RUNNING"),
    ("different-launch", "RUNNING"),
    ("tasks-trigger", "RUNNING"),
    ("sessions-trigger", "RUNNING"),
    ("terminal-rollback", "FAILED"),
)


@pytest.mark.parametrize(("mr_admission", "route", "payload", "expected_facts"), [
    ("MR_MESH_LINK", "mr-mesh", _RESPONSE, 2),
    ("MR_MESH_SWITCH_HISTORY", "mr-mesh-switch-history", (
        f"<MR>{mesh.mr_command_contract('MR_MESH_SWITCH_HISTORY')[2]}\n"
        " Peer Name Peer MAC Reason In/Out RSSI Switched At ActiveTime\n"
        " bc5a-3457-cde0 bc5a-3457-cdef(A) N/A 54/0 01-01 00:00:01 01h 07m 41s\n"
        "<MR>\n"
    ).encode(), 1),
    (("MR_CHANNEL_BUSY", 2), "mr-channel-busy", _CHANNEL_BUSY_RESPONSE, 2),
], indirect=["mr_admission"], ids=["mesh-link", "switch-history", "channel-busy"])
def test_observed_mr_archive_replays_original_retired_device(mr_admission, route, payload, expected_facts, monkeypatch):
    runtime, owner, prior, calls, coordinator = mr_admission
    ticket = "d" * 32
    dispatch_owner = coordinator.exact_dispatch_owner(prior.device_id, prior.address_id, ticket)
    coordinator.provide(ticket, dispatch_owner.pending.scope, 22, "fixture", "fixture-secret")

    @contextmanager
    def open_session(slot, *, credential_provider, **_options):
        assert credential_provider(slot).slot == slot

        def send_command(command, **_options):
            calls.append((slot.task_id, command))
            return payload.decode()

        yield SimpleNamespace(host=slot.address, send_command_timing=send_command)

    def publish(root, folder, **kwargs):
        _publish_approved_empty_pair(root, folder, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data))

    monkeypatch.setattr(approvals, "open_native_mr_mesh_ssh_session", open_session)
    monkeypatch.setattr(dispatch, "_publish_approved_empty_pair", publish)
    monkeypatch.setattr(mesh, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    collected = coordinator.run(prior.device_id, prior.address_id, dispatch_id=ticket)
    assert collected["status"] == "observed", collected
    assert len(calls) == 1
    coordinator.request_shutdown()
    assert coordinator.shutdown_drained

    with runtime.hold_site() as (site, _, __):
        item = read_collection_history_task(site, prior.task_id)
        detail = IntegerCatalog(site).get_device(prior.device_id)
        primary = next(address for address in detail.addresses.items if address.role == "PRIMARY")
        backup = next(address for address in detail.addresses.items if address.role == "BACKUP")
    assert item.outcome == "OBSERVED" and item.fact_count == expected_facts
    assert primary.address_id == prior.address_id
    persistent = PersistentIntegerSite(runtime.enrollment.root, prior.site_id)
    received = datetime.fromtimestamp(item.observed_at_ns // 1_000_000_000, UTC)
    from_at = (received - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    before_at = (received + timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    with closing(persistent._open("static", writable=True)) as db, db:
        _create_vehicle_assignment_schema(db)
    vehicle = persistent.register_vehicle("fixture vehicle")
    assignment = add_vehicle_device_address_assignment(
        persistent, vehicle_id=vehicle, device_id=prior.device_id, address_id=prior.address_id,
        role=prior.role, expected_address=primary.address, effective_from=from_at,
    )
    close_vehicle_device_address_assignment(
        persistent, assignment_id=assignment, expected_effective_until=None, effective_until=before_at,
    )
    # Retirement occurs after the closed assignment window, without waiting on wall time.
    retired_at = received + timedelta(seconds=3)
    with monkeypatch.context() as retirement_clock:
        retirement_clock.setattr(foundation, "datetime", SimpleNamespace(now=retired_at.astimezone))
        assert persistent.retire_managed_device(prior.device_id)
    replacement = register_device_replacement(
        persistent, prior.device_id, expected_primary_address_id=primary.address_id, name=detail.device.name,
        kind="mr", org_id=detail.device.org_id, primary_address=primary.address, backup_address=backup.address,
    )
    previous_receipt = _publish_replacement_fixture(runtime, persistent)
    _write_closed_launch_fixture(runtime, runtime.launch_id, previous_receipt=previous_receipt)
    cold = admission.ProductRuntimeAdmission(runtime._selection, runtime._receipt, "9" * 32)
    with cold.hold_site() as (site, _, __):
        successor = IntegerCatalog(site).get_device(replacement)
        successor_primary = next(address for address in successor.addresses.items if address.role == "PRIMARY")
    assert successor_primary.address == primary.address and successor_primary.address_id != primary.address_id

    base = "/api/v2/integer/history-index/" + route
    exact_url = f"{base}/{prior.task_id}/result"
    scope = {"site_id": str(prior.site_id), "requested_launch_id": cold.launch_id,
             "device_id": str(prior.device_id), "address_id": str(prior.address_id), "role": prior.role}
    exact = scope | {"session_id": str(prior.session_id), "receipt_sha256": item.raw_receipt_sha256}
    window = scope | {"from_ns": str(item.observed_at_ns), "before_ns": str(item.observed_at_ns + 1)}
    token = "a" * 32
    with catalog.open_v2_persistent_catalog(
        cold.enrollment, session_token=token, launch_id=cold.launch_id,
        runtime_admission=cold, live_static_enrollment=cold.live_static_enrollment,
    ) as app, TestClient(app, headers={"x-netconsole-session": token}) as client:
        archive = client.get(base + "/archive", params=window)
        assert archive.status_code == 200, archive.text
        row, = archive.json()["items"]
        assert (row["task_id"], row["outcome"], row["raw_receipt_sha256"]) == (
            prior.task_id, "OBSERVED", item.raw_receipt_sha256,
        )
        result = client.get(exact_url, params=exact)
        assert result.status_code == 200, result.text
        command = result.json()["command"]
        assert (command["device_id"], command["address_id"], command["source_id"], command["generation_id"]) == (
            prior.device_id, prior.address_id, prior.source_id, prior.generation_id,
        )
        assert command["observed_address"] == primary.address
        assert len(command["observations"]) == expected_facts
        history = client.get(base, params=window)
        assert history.status_code == 200, history.text
        assert history.json()["items"] == [command]
        raw = client.get(exact_url + "/raw", params=exact)
        assert raw.status_code == 200 and raw.content == payload
        assert raw.headers["x-netconsole-raw-receipt-sha256"] == item.raw_receipt_sha256
        assert raw.headers["x-netconsole-raw-payload-sha256"] == sha256(payload).hexdigest()
        if route != "mr-mesh":
            history_raw = client.get(f"{base}/{prior.task_id}/raw", params=scope)
            assert history_raw.status_code == 200 and history_raw.content == payload
        successor_scope = {"device_id": str(replacement), "address_id": str(successor_primary.address_id)}
        for wrong in (successor_scope, {"session_id": str(prior.session_id + 1)}, {"receipt_sha256": "0" * 64}):
            assert client.get(exact_url, params=exact | wrong).status_code == 403
            assert client.get(exact_url + "/raw", params=exact | wrong).status_code == 403

        export_scope = scope | {"operation": prior.operation, "origin": "NATIVE_CAPTURE",
                                "from_at": from_at, "before_at": before_at}
        for options in ({}, {"include_raw_only": "true"}):
            exported = client.get("/api/v2/integer/history-index/mesh-observation-export", params=export_scope | options)
            assert exported.status_code == 200, exported.text
            exported_command, = exported.json()["items"]
            assert exported_command["observations"] == command["observations"]
            assert b64decode(exported_command["raw_payload_base64"]) == payload

        timeline = client.get("/api/v2/integer/history-index/vehicle-assignment", params={
            "site_id": scope["site_id"], "requested_launch_id": cold.launch_id, "vehicle_id": str(vehicle),
            "assignment_id": str(assignment), "kind": prior.operation,
            "received_from": from_at, "received_before": before_at,
        })
        assert timeline.status_code == 200, timeline.text
        observation, = timeline.json()["items"]
        assert observation["vehicle_location"]["status"] == "MATCHED"
        assert observation["raw_ref"]["receipt_sha256"] == item.raw_receipt_sha256
        assert observation["fact"]["observations"] == command["observations"]

    with pytest.raises(PermissionError, match="selected management address is not current"):
        owner(cold).prepare(prior.device_id, prior.address_id, "5" * 32)
    assert len(calls) == 1


@pytest.mark.parametrize(("mr_admission", "proof", "expected"), [
    (operation, proof, expected)
    for operation in ("MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY")
    for proof, expected in _ORDINARY_MR_RECOVERY_CASES
] + [
    pytest.param(("MR_CHANNEL_BUSY", radio), proof, expected, id=f"channel-busy-radio-{radio}-{proof}")
    for radio in (1, 2, 3)
    for proof, expected in (("empty", "FAILED"), ("sealed", "RAW_ONLY"))
] + [
    pytest.param(("MR_CHANNEL_BUSY", 1), proof, "RUNNING", id=f"channel-busy-{proof}")
    for proof in ("wrong-radio", "missing-origin", "missing-radio", "changed-radio", "radio-trigger")
] + [
    pytest.param(("MR_CHANNEL_BUSY", 2), "stopped-schema-upgrade", "RAW_ONLY", id="channel-busy-stopped-schema-upgrade"),
    pytest.param(("MR_CHANNEL_BUSY", 2), "replaced-sealed", "RAW_ONLY", id="channel-busy-replaced-sealed"),
], indirect=["mr_admission"])
def test_cold_start_recovers_only_the_exact_closed_ordinary_mr_dispatch(mr_admission, monkeypatch, tmp_path, proof, expected):
    old_runtime, owner, prior, calls, old = mr_admission
    monkeypatch.setattr(recovery, "_protected_profile", local_source._protected_profile)
    ticket = "d" * 32
    old_dispatch = old.exact_dispatch_owner(11, 21, ticket)
    slot = old_dispatch._runtime_binding.slot
    old.provide(ticket, old_dispatch.pending.scope, 22, "fixture", "fixture-secret")
    start_dispatch = old_dispatch._start_dispatch

    if proof == "missing-origin":
        monkeypatch.setattr("netconsole.backend.v2_product_runtime_mesh.record_mr_runtime_dispatch_origin", lambda *_: None)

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
    domain_name = mesh.mr_command_contract(prior.operation, slot.radio)[0]
    switch_history = prior.operation == "MR_MESH_SWITCH_HISTORY"
    other_operation = "MR_MESH_LINK" if switch_history else "MR_MESH_SWITCH_HISTORY"
    facts_table, route = {
        "MR_MESH_LINK": ("mr_mesh_link_observations", "mr-mesh"),
        "MR_MESH_SWITCH_HISTORY": ("mr_mesh_switch_history_facts", "mr-mesh-switch-history"),
        "MR_CHANNEL_BUSY": ("mr_channel_busy_facts", "mr-channel-busy"),
    }[prior.operation]
    receipt_ns = None
    with old_runtime.hold_site() as (site, root, _):
        assert read_collection_task(site, prior.task_id).state == "RUNNING"
        site_directory = site.directory
        raw = site.directory / "raw" / domain_name / f"session-{prior.session_id}" / "1.raw"
        complete_pair = proof in {"sealed", "wrong-task", "wrong-operation", "wrong-radio", "stopped-schema-upgrade",
                                  "replaced-sealed", "replaced-wrong-task"}
        if complete_pair or proof == "partial-pair":
            raw.write_bytes(payload)
        if complete_pair:
            receipt_slot = replace(slot, task_id=slot.task_id + 1) if proof in {"wrong-task", "replaced-wrong-task"} else slot
            if proof == "wrong-operation":
                receipt_slot = replace(slot, operation=other_operation)
            if proof == "wrong-radio":
                receipt_slot = replace(slot, radio=2)
            receipt_ns = time_ns()
            raw.with_suffix(".receipt").write_bytes(mesh.canonical_mr_mesh_receipt(receipt_slot, payload, receipt_ns))
        if proof in {"missing-radio", "changed-radio", "radio-trigger"}:
            with _tasks_transaction(site) as db:
                table = "mr_channel_busy_dispatch_radios"
                assert db.execute(f"SELECT radio FROM {table} WHERE task_id=?", (prior.task_id,)).fetchone() == (1,)
                if proof == "missing-radio":
                    db.execute(f"DELETE FROM {table} WHERE task_id=?", (prior.task_id,))
                elif proof == "changed-radio":
                    db.execute(f"UPDATE {table} SET radio=2 WHERE task_id=?", (prior.task_id,))
                else:
                    db.execute(f"CREATE TRIGGER unexpected_radio_writer AFTER UPDATE ON {table} BEGIN SELECT 1; END")
        if proof in {"tasks-trigger", "sessions-trigger"}:
            table = proof.removesuffix("-trigger")
            with _tasks_transaction(site) as db:
                db.execute(f"CREATE TRIGGER unexpected_mr_writer AFTER UPDATE ON {table} BEGIN SELECT 1; END")
        if proof == "existing-facts":
            fields = ("ACTIVE", "Link establish", -50, -51, "01-01 00:00:01", "00h 00m 07s") if switch_history else (
                "", "WLAN-Mesh1", "ACTIVE", -50, "11ax", "00h 00m 07s",
            )
            with closing(connect(site.directory / "history.sqlite3")) as db, db:
                db.execute(f"INSERT INTO {facts_table} VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    prior.session_id, 1, 1, prior.device_id, prior.address_id, prior.source_id, prior.generation_id,
                    time_ns(), "fixture-peer", "0011-2233-4455", *fields, "a" * 64,
                ))
    if proof == "replaced-raw-file":
        original_open = type(root.api).open_checked

        def replaced_file(api, path, *args, **kwargs):
            handle, identity = original_open(api, path, *args, **kwargs)
            if path == raw:
                identity = SimpleNamespace(volume=identity.volume, file_id=b"r" * 16)
            return handle, identity

        monkeypatch.setattr(type(root.api), "open_checked", replaced_file)
    retired_launch_id = "8" * 32 if proof == "different-launch" else old_runtime.launch_id
    device_replaced = proof in {"replaced-sealed", "replaced-wrong-task"}
    retired = proof == "retired-empty" or device_replaced
    replacement = None
    previous_receipt = None
    if retired:
        persistent = PersistentIntegerSite(old_runtime.enrollment.root, prior.site_id)
        assert persistent.retire_managed_device(prior.device_id)
        if device_replaced:
            detail = IntegerCatalog(_ReadOnlySite(site_directory, prior.site_id, Event())).get_device(prior.device_id)
            backup = next(address.address for address in detail.addresses.items if address.role == "BACKUP")
            replacement = register_device_replacement(
                persistent, prior.device_id, expected_primary_address_id=prior.address_id,
                name=detail.device.name, kind="mr", org_id=detail.device.org_id,
                primary_address=slot.address, backup_address=backup,
            )
            previous_receipt = _publish_replacement_fixture(old_runtime, persistent)
    _write_closed_launch_fixture(old_runtime, retired_launch_id, previous_receipt=previous_receipt)
    if proof == "stopped-schema-upgrade":
        backup = tmp_path / "stopped-backup"
        backup.mkdir()
        for name in ("tasks.sqlite3", "history.sqlite3", "dynamic.sqlite3"):
            copyfile(site_directory / name, backup / name)
        upgrade_stopped_config_schema(
            _ReadOnlySite(site_directory, prior.site_id, Event()), backup_root=backup,
            recheck_stopped=lambda: True, capability="DEVICE_DIAGNOSTIC_SCHEMA_V1",
        )
        with closing(connect(site_directory / "tasks.sqlite3")) as db, closing(connect(backup / "tasks.sqlite3")) as old_db:
            for table in ("mr_runtime_dispatch_origins", "mr_channel_busy_dispatch_radios"):
                assert db.execute(f"SELECT * FROM {table}").fetchall() == old_db.execute(f"SELECT * FROM {table}").fetchall()
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []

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
        assert (status.operation, status.session_id, status.state) == (prior.operation, prior.session_id, expected)
        if expected == "RUNNING":
            assert history is None
        else:
            assert (history.operation, history.session_id, history.outcome, history.fact_count) == (
                prior.operation, prior.session_id, expected, None,
            )
            assert status.completed_at_ns == history.observed_at_ns
            assert history.raw_locator == (f"{domain_name}/session-{prior.session_id}/1.raw" if expected == "RAW_ONLY" else None)
            if expected == "RAW_ONLY":
                assert history.observed_at_ns == receipt_ns
                assert (history.device_id, history.address_id, history.role) == (prior.device_id, prior.address_id, prior.role)
        with closing(site._open("history")) as db:
            assert db.execute(f"SELECT COUNT(*) FROM {facts_table}").fetchone() == (int(proof == "existing-facts"),)
            if switch_history:
                assert db.execute("SELECT 1 FROM mr_mesh_link_observations").fetchone() is None
        with closing(site._open("dynamic")) as db:
            assert db.execute("SELECT 1 FROM mr_mesh_link_current").fetchone() is None
    if expected == "RAW_ONLY":
        with catalog.open_v2_persistent_catalog(
            current.enrollment, session_token="a" * 32, launch_id=current.launch_id,
            runtime_admission=current, live_static_enrollment=current.live_static_enrollment,
        ) as app, TestClient(app) as client:
            history_url = f"/api/v2/integer/history-index/{route}"
            result_url = f"{history_url}/{prior.task_id}/result"
            scope = {
                "site_id": str(prior.site_id), "requested_launch_id": current.launch_id,
                "device_id": str(prior.device_id), "address_id": str(prior.address_id), "role": prior.role,
            }
            params = {**scope,
                "session_id": str(prior.session_id), "receipt_sha256": history.raw_receipt_sha256,
            }
            headers = {"x-netconsole-session": "a" * 32}
            archive = client.get(history_url + "/archive", params={**scope,
                "from_ns": str(history.observed_at_ns), "before_ns": str(history.observed_at_ns + 1),
            }, headers=headers)
            assert archive.status_code == 200, archive.text
            item, = archive.json()["items"]
            assert (item["task_id"], item["session_id"], item["operation"], item["raw_locator"]) == (
                prior.task_id, prior.session_id, prior.operation, history.raw_locator,
            )
            response = client.get(result_url + "/raw", params=params, headers=headers)
            assert response.status_code == 200 and response.content == payload
            assert response.headers["X-NetConsole-Raw-Receipt-SHA256"] == history.raw_receipt_sha256
            result = client.get(result_url, params=params, headers=headers).json()
            assert (result["operation"], result["outcome"]) == (prior.operation, "RAW_ONLY")
            assert result["command"]["observed_address"] == slot.address
            for wrong in ({"session_id": str(prior.session_id + 1)}, {"receipt_sha256": "0" * 64}):
                assert client.get(result_url + "/raw", params={**params, **wrong}, headers=headers).status_code == 403
            if replacement is not None:
                successor = IntegerCatalog(_ReadOnlySite(site_directory, prior.site_id, Event())).get_device(replacement)
                primary = next(address for address in successor.addresses.items if address.role == "PRIMARY")
                assert primary.address == slot.address and primary.address_id != prior.address_id
                assert client.get(result_url + "/raw", params={**params, "device_id": str(replacement),
                    "address_id": str(primary.address_id)}, headers=headers).status_code == 403
    with restart("3" * 32).hold_site() as (site, _, __):
        assert read_collection_task(site, prior.task_id) == status
        assert read_collection_history_task(site, prior.task_id) == history
    fresh = owner(current)
    if retired:
        with pytest.raises(PermissionError, match="selected management address is not current"):
            fresh.prepare(11, 21, "5" * 32)
    elif expected == "RUNNING":
        active_target = current.resolve_target(prior.device_id, prior.address_id)
        assert (active_target.role, active_target.address) == (prior.role, slot.address)
        with pytest.raises(PermissionError, match="unconfirmed native MR dispatch"):
            fresh.prepare(11, 21, "5" * 32)
    else:
        scope = fresh.prepare(11, 21, "5" * 32)
        assert scope["device_id"] == "11" and fresh.cancel("5" * 32)
    assert not calls


@pytest.mark.parametrize("mr_admission", [("MR_CHANNEL_BUSY", 2)], indirect=True)
def test_channel_busy_dispatch_rolls_back_when_radio_evidence_cannot_be_written(mr_admission, monkeypatch):
    runtime, _, prior, calls, owner = mr_admission
    dispatch_owner = owner.exact_dispatch_owner(11, 21, "d" * 32)
    create_radio_table = mr_origins._mr_channel_busy_dispatch_radio_schema_ready

    def fail_before_radio_insert(db, *, create):
        create_radio_table(db, create=create)
        raise OSError("fixture failure before durable radio evidence")

    with runtime.hold_site() as (site, _, __):
        with monkeypatch.context() as patch:
            patch.setattr(mr_origins, "_mr_channel_busy_dispatch_radio_schema_ready", fail_before_radio_insert)
            with pytest.raises(OSError, match="before durable radio evidence"):
                dispatch_owner._start_dispatch(site, prior)
        assert read_collection_task(site, prior.task_id).state == "ADMITTED"
        assert read_collection_history_task(site, prior.task_id) is None
        with closing(site._open("tasks")) as db:
            assert db.execute(
                "SELECT name FROM sqlite_schema WHERE name IN ('mr_runtime_dispatch_origins', 'mr_channel_busy_dispatch_radios')",
            ).fetchall() == []

        dispatch_owner._start_dispatch(site, prior)
        assert read_collection_task(site, prior.task_id).state == "RUNNING"
        with closing(site._open("tasks")) as db:
            assert db.execute("SELECT task_id,radio FROM mr_channel_busy_dispatch_radios").fetchall() == [(prior.task_id, 2)]
    assert not calls


def test_unused_address_correction_rejects_malformed_channel_busy_dispatch_schema(isolated):  # noqa: F811
    site = initialize_integer_site(isolated, 77)
    device = site.save_device("mr", kind="mr", primary_address="192.0.2.10")
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("CREATE TABLE mr_channel_busy_dispatch_radios(task_id INTEGER, radio INTEGER)")
    with pytest.raises(ValueError, match="no collection evidence"):
        site.save_device("mr", kind="mr", device_id=device, primary_address="192.0.2.11", backup_address=None)
    assert IntegerCatalog(site).get_device(device).addresses.items[0].address == "192.0.2.10"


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


def test_mr_duplicate_resource_hold_preserves_original_queued_owner(mr_admission, monkeypatch):
    runtime, _, prior, calls, owner = mr_admission
    ticket = "d" * 32
    dispatch_owner = owner.exact_dispatch_owner(11, 21, ticket)
    owner.provide(ticket, dispatch_owner.pending.scope, 22, "fixture", "fixture-secret")
    session_token = "a" * 32
    launch_id = runtime.launch_id
    job_id = catalog_collection_job_id("MR_MESH_LINK", prior.site_id, 11)
    route = "/api/v2/integer/catalog/mr-mesh-link/collect"
    params = {"site_id": str(prior.site_id), "requested_launch_id": launch_id,
              "device_id": "11", "address_id": "21"}
    headers = {"x-netconsole-session": session_token, "x-netconsole-mr-mesh-request": ticket}
    scheduler_ref = []
    open_scheduler = catalog.open_catalog_collection_scheduler

    @contextmanager
    def expose_scheduler(**options):
        with open_scheduler(**options) as scheduler:
            scheduler_ref.append(scheduler)
            yield scheduler

    monkeypatch.setattr(catalog, "open_catalog_collection_scheduler", expose_scheduler)
    hold, release = Event(), Event()
    with (
        catalog.open_v2_persistent_catalog(
            runtime.enrollment, session_token=session_token, launch_id=launch_id,
            runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment,
            runtime_finite_owners={"MR_MESH_LINK": owner},
        ) as app,
        TestClient(app) as client,
        ThreadPoolExecutor(max_workers=1) as worker,
    ):
        scheduler, = scheduler_ref
        monkeypatch.setattr(scheduler, "resource_pressure", lambda: Pressure(
            ResourceAction.HOLD_NEW_CAPTURE if hold.is_set() else ResourceAction.NORMAL, (),
        ))
        admitted, blocker = scheduler.submit("fixture-blocker", "fixture-device", lambda _: release.wait(10), exclusive=True)
        assert admitted == ScheduleAdmission.ACCEPTED
        try:
            _wait(lambda: scheduler.job_state("fixture-blocker") == "RUNNING")
            original = worker.submit(client.post, route, params=params, headers=headers)
            _wait(lambda: scheduler.job_state(job_id) == "QUEUED")
            hold.set()
            duplicate = client.post(route, params=params, headers=headers)
            assert duplicate.status_code == 503 and "RESOURCE_HOLD" in duplicate.text
            assert scheduler.owns_job(job_id, dispatch_owner) and not calls
            with runtime.hold_site() as (site, _, __):
                assert read_collection_task(site, prior.task_id).state == "ADMITTED"
                assert read_collection_history_task(site, prior.task_id) is None
        finally:
            hold.clear()
            release.set()
        assert blocker.result(timeout=5) is True
        assert original.result(timeout=5).status_code == 503
        assert calls == [(prior.task_id, mesh.mr_command_contract("MR_MESH_LINK")[2])]
        with runtime.hold_site() as (site, _, __):
            assert read_collection_task(site, prior.task_id).state == "FAILED"
            history = read_collection_history_task(site, prior.task_id)
            assert history.outcome == "FAILED" and history.raw_locator is None
