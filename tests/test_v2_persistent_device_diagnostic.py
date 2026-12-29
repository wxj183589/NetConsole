from contextlib import closing, contextmanager
from hashlib import sha256
from shutil import copyfile
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_config_snapshot_capture as capture
from netconsole.backend import v2_persistent_catalog as product
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
from netconsole.backend import v2_persistent_device_diagnostic as routes
from netconsole.backend import v2_product_runtime_config_snapshot as owner_module
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.repositories.v2_config_snapshot_schema import upgrade_stopped_config_schema
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_device_replacement import register_device_replacement
from netconsole.repositories.v2_persistent_management_address import change_management_address
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401
from threading import Event
import json
import pytest
import sqlite3


def test_device_diagnostic_keeps_registered_profile_output_as_raw_only(monkeypatch):
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(owner_module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    target = capture.IntegerConfigSnapshotTarget(1, 2, 3, 4, 5, 6, "BACKUP", "192.0.2.1")
    budget = ResourceBudget()
    commands = []
    raw = []

    class Session:
        host = target.address

        def send_command_timing(self, command, **kwargs):
            commands.append((command, kwargs))
            return f"<fixture>{command}\r\nsynthetic diagnostic output\r\n<fixture>"

    stamp, payload, version_facts = owner_module.capture_device_diagnostic(
        target, device_kind="switch", session=Session(), budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1), stop=Event(),
        persist_raw=lambda body, observed_at_ns: raw.append((body, observed_at_ns)),
    )

    assert raw == [(payload, stamp)]
    document = json.loads(payload)
    assert document["kind"] == "device-diagnostic"
    assert document["scope"]["device_id"] == 5
    assert [entry["command"] for entry in document["commands"]] == [
        "display version", "screen-length disable", "display diagnostic-information", "n",
    ]
    assert version_facts is None
    assert len(commands) == 4
    assert all(call[1]["strip_prompt"] is False and call[1]["strip_command"] is False for call in commands)

    with pytest.raises(PermissionError):
        owner_module.capture_device_diagnostic(
            target, device_kind="fit_ap", session=Session(), budget=budget,
            sample=lambda: ResourceSample(budget.disk_soft_bytes + 1), stop=Event(),
            persist_raw=lambda body, observed_at_ns: None,
        )


def test_device_diagnostic_accepts_registered_h3c_mobile_router_profile(monkeypatch):
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(owner_module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    target = capture.IntegerConfigSnapshotTarget(1, 2, 3, 4, 5, 6, "PRIMARY", "192.0.2.1")
    budget = ResourceBudget()
    commands = []
    raw = []

    class Session:
        host = target.address

        def send_command_timing(self, command, **_kwargs):
            commands.append(command)
            if command == "display version":
                return "H3C Comware Software, Version 7.1.070, Release 6607P20\r\nMR01 uptime is 1 day"
            return f"{command} completed"

    stamp, payload, version_facts = owner_module.capture_device_diagnostic(
        target, device_kind="mr", session=Session(), budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1), stop=Event(),
        persist_raw=lambda body, observed_at_ns: raw.append((body, observed_at_ns)),
    )

    assert commands == ["display version", "screen-length disable", "display diagnostic-information", "n"]
    assert raw == [(payload, stamp)]
    assert version_facts == {
        "software_version": "Version 7.1.070 Release 6607P20",
        "software_major": "7",
        "software_release": "6607P20",
    }


@pytest.mark.parametrize(("outcome", "fact_count", "close_address"), [
    ("OBSERVED", 1, False), ("RAW_ONLY", None, False), ("OBSERVED", 1, True),
])
def test_product_reopens_diagnostic_at_exact_address(ordinary, monkeypatch, tmp_path, outcome, fact_count, close_address):
    site = ordinary.site
    schema_backup = tmp_path / "diagnostic-schema-backup"
    schema_backup.mkdir()
    for domain in ("dynamic", "tasks", "history"):
        name = f"{domain}.sqlite3"
        copyfile(site.directory / name, schema_backup / name)
    upgrade_stopped_config_schema(
        _ReadOnlySite(site.directory, site.site_id, Event()), backup_root=schema_backup,
        recheck_stopped=lambda: True, capability="DEVICE_DIAGNOSTIC_SCHEMA_V1",
    )
    device = site.register_device("Diagnostic switch", kind="switch")
    primary = site.register_management_address(device, "PRIMARY", "192.0.2.81")
    backup = site.register_management_address(device, "BACKUP", "192.0.2.82")
    endpoint = "/api/v2/integer/catalog/device-diagnostic/collect"
    history_path = "/api/v2/integer/tasks/history"
    operation = "DEVICE_DIAGNOSTIC"
    budget = ResourceBudget()

    class Session:
        host = "192.0.2.82"

        def send_command_timing(self, command, **_kwargs):
            if fact_count is not None and command == "display version":
                return "H3C Comware Software, Version 7.1.070, Release 6607P20\r\nSwitch01 uptime is 1 day"
            return f"synthetic output for {command}"

    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(owner_module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(owner_module, "_open_direct", lambda *_a, **_kw: (Session(), object()))
    monkeypatch.setattr(owner_module, "_close_owned", lambda *_: None)
    publish = owner_module._publish_approved_empty_pair
    monkeypatch.setattr(owner_module, "_publish_approved_empty_pair", lambda *a, **kw: publish(
        *a, **kw, write_and_flush=lambda path, payload: path.write_bytes(payload),
    ))

    @contextmanager
    def live_scope(_enrollment, **_kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)

    def make_owner(runtime):
        return owner_module.ProductRuntimeConfigSnapshotCoordinator(
            runtime, operation, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
        )

    def open_product(runtime, owner, launch, token):
        return product.open_v2_persistent_catalog(
            runtime.enrollment, session_token=token, launch_id=launch,
            live_static_enrollment=runtime.live_static_enrollment, runtime_admission=runtime,
            runtime_finite_owners={operation: owner},
        )

    owner = make_owner(ordinary.runtime)
    scope = {"site_id": str(site.site_id), "requested_launch_id": ordinary.launch}
    target = {"device_id": str(device), "address_id": str(backup)}
    request_id = "b" * 32
    state = "COMPLETED" if outcome == "OBSERVED" else outcome

    prepared = owner.prepare(device, backup, request_id)
    assert prepared["role"] == "BACKUP"
    owner.provide(request_id, prepared, 22, "fixture", "synthetic")
    headers = {DESKTOP_SESSION_HEADER: "c" * 32}
    with open_product(ordinary.runtime, owner, ordinary.launch, "c" * 32) as app, TestClient(app) as client:
        collected = client.post(endpoint, params=scope | target, headers=headers | {
            "x-netconsole-device-diagnostic-request": request_id,
        })
        assert collected.status_code == 200, collected.text
        capture_result = collected.json()
        assert (capture_result["status"], capture_result["count"]) == (outcome.lower(), fact_count)
        raw_before_restart = owner.read_collection_evidence(int(capture_result["task_id"])).payload
        task_id = capture_result["task_id"]
        task = client.get(f"/api/v2/integer/collection-tasks/{task_id}", params=scope, headers=headers)
        assert task.status_code == 200, task.text
        assert (task.json()["state"], task.json()["outcome"], task.json()["fact_count"]) == (state, outcome, fact_count)
        index = client.get("/api/v2/integer/collection-history",
                           params=scope | target | {"operation": operation}, headers=headers)
        assert index.status_code == 200, index.text
        item, = index.json()["items"]
        assert (str(item["task_id"]), str(item["session_id"]), item["fact_count"], item["raw_receipt_sha256"]) == (
            task_id, capture_result["session_id"], fact_count, capture_result["raw_receipt_sha256"],
        )
        readback = client.get(f"/api/v2/integer/collection-history/{task_id}/raw", params=scope, headers=headers)
        assert readback.status_code == 200, readback.text
        assert readback.content == raw_before_restart
        assert readback.headers["x-netconsole-raw-receipt-sha256"] == capture_result["raw_receipt_sha256"]
        version_path = endpoint.removesuffix("/collect") + "/software-version"
        current = client.get(version_path + "/current", params=scope | target, headers=headers)
        assert current.status_code == 200, current.text
        assert current.json()["status"] == ("observed" if outcome == "OBSERVED" else "absent")
        if outcome == "OBSERVED":
            import sqlite3

            assert current.json()["role"] == "BACKUP"
            with sqlite3.connect(site.directory / "dynamic.sqlite3") as dynamic:
                dynamic.execute(
                    "UPDATE device_software_version_current SET role='PRIMARY' WHERE device_id=? AND address_id=?",
                    (device, backup),
                )
            mismatched = client.get(version_path + "/current", params=scope | target, headers=headers)
            assert mismatched.status_code == 200, mismatched.text
            assert mismatched.json()["status"] == "absent"
            assert mismatched.json()["software_version"] is None
    owner.request_shutdown()
    assert owner.shutdown_drained

    replacement_backup = "192.0.2.83" if close_address else "192.0.2.82"
    if close_address:
        line = site.register_organization("Diagnostic test line", "line")
        site.register_site_profile("Diagnostic test site", line)
        site.set_syslog_settings()
        changed = change_management_address(
            site, device, role="BACKUP", expected_address_id=backup, expected_address="192.0.2.82",
            replacement_address=replacement_backup, allow_period_schema=True,
        )
        assert changed != backup
    assert site.retire_managed_device(device)
    replacement = register_device_replacement(
        site, device, expected_primary_address_id=primary,
        name="Diagnostic switch", kind="switch", org_id=None,
        primary_address="192.0.2.81", backup_address=replacement_backup,
    )
    with closing(site._open("static")) as db:
        replacement_address, = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='BACKUP'", (replacement,),
        ).fetchone()
    assert replacement != device and replacement_address != backup
    replacement_target = {"device_id": str(replacement), "address_id": str(replacement_address)}
    cold_launch = "e" * 32
    cold_runtime = ProductRuntimeAdmission(ordinary.runtime._selection, ordinary.runtime._receipt, cold_launch)
    cold_owner = make_owner(cold_runtime)
    assert cold_owner.latest_task_id(device, backup) is None
    cold_scope = scope | {"requested_launch_id": cold_launch}
    params = cold_scope | target | {"operation": operation, "role": "BACKUP", "limit": 50}
    headers = {DESKTOP_SESSION_HEADER: "d" * 32}
    with open_product(cold_runtime, cold_owner, cold_launch, "d" * 32) as app, TestClient(app) as client:
        addresses_path = "/api/v2/integer/catalog/devices/{}/management-address-history"
        if close_address:
            addresses = client.get(addresses_path.format(device), params=cold_scope, headers=headers)
            assert addresses.status_code == 200, addresses.text
            closed, = addresses.json()["items"]
            assert (str(closed["address_id"]), closed["role"], closed["address"]) == (str(backup), "BACKUP", "192.0.2.82")
            successor = client.get(addresses_path.format(replacement), params=cold_scope, headers=headers)
            assert successor.status_code == 200, successor.text
            assert successor.json()["items"] == []
        retired_current = client.get(version_path + "/current", params=cold_scope | target, headers=headers)
        assert retired_current.status_code == 404, retired_current.text
        current = client.get(version_path + "/current", params=cold_scope | replacement_target, headers=headers)
        assert current.status_code == 200, current.text
        assert current.json()["status"] == "absent"
        assert current.json()["software_version"] is None
        cross_identity = client.get(version_path + "/current", params=cold_scope | target | {
            "address_id": str(replacement_address),
        }, headers=headers)
        assert cross_identity.status_code == 404, cross_identity.text
        versions = client.get(version_path + "/history", params=cold_scope | target, headers=headers)
        assert versions.status_code == 200, versions.text
        assert [item["task_id"] for item in versions.json()["items"]] == (
            [task_id] if outcome == "OBSERVED" else []
        )
        replacement_versions = client.get(version_path + "/history", params=cold_scope | replacement_target, headers=headers)
        assert replacement_versions.status_code == 200, replacement_versions.text
        assert replacement_versions.json()["items"] == []
        response = client.get(history_path, params=params, headers=headers)
        assert response.status_code == 200, response.text
        assert len(response.json()["items"]) == 1
        row = response.json()["items"][0]
        assert (row["state"], row["outcome"], row["fact_count"]) == (state, outcome, fact_count)
        assert (str(row["task_id"]), str(row["session_id"]), row["raw_receipt_sha256"]) == (
            capture_result["task_id"], capture_result["session_id"], capture_result["raw_receipt_sha256"],
        )
        wrong_address = client.get(history_path, params=params | {"address_id": str(primary), "role": "PRIMARY"}, headers=headers)
        assert wrong_address.status_code == 200 and wrong_address.json()["items"] == []
        raw = client.get(f"{history_path}/{row['task_id']}/raw", params=cold_scope | {
            "session_id": str(row["session_id"]), "receipt_sha256": row["raw_receipt_sha256"],
        }, headers=headers)
        assert raw.status_code == 200, raw.text
        assert raw.content == raw_before_restart
        assert raw.headers["cache-control"] == "no-store"
        assert raw.headers["x-netconsole-raw-receipt-sha256"] == row["raw_receipt_sha256"]
        assert raw.headers["x-netconsole-raw-payload-sha256"] == sha256(raw_before_restart).hexdigest()


@pytest.fixture(params=("CONFIG_SNAPSHOT", "DEVICE_DIAGNOSTIC"))
def undispatched_config_read(request, ordinary, monkeypatch, tmp_path):
    operation = request.param
    site = ordinary.site
    if operation == "DEVICE_DIAGNOSTIC":
        backup = tmp_path / "cancel-schema-backup"
        backup.mkdir()
        for name in ("dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3"):
            copyfile(site.directory / name, backup / name)
        upgrade_stopped_config_schema(
            _ReadOnlySite(site.directory, site.site_id, Event()), backup_root=backup,
            recheck_stopped=lambda: True, capability="DEVICE_DIAGNOSTIC_SCHEMA_V1",
        )
    device = site.register_device("Undispatched switch", kind="switch")
    address = site.register_management_address(device, "PRIMARY", "192.0.2.82")
    budget = ResourceBudget()
    coordinator = owner_module.ProductRuntimeConfigSnapshotCoordinator(
        ordinary.runtime, operation, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    request_id = "b" * 32
    scope = coordinator.prepare(device, address, request_id)
    coordinator.provide(request_id, scope, 22, "fixture", "synthetic")
    owner = coordinator.exact_dispatch_owner(device, address, request_id)
    monkeypatch.setattr(owner_module, "_open_direct", lambda *_a, **_kw: pytest.fail("unexpected SSH open"))
    monkeypatch.setattr(owner_module, "_publish_approved_empty_pair",
                        lambda *_a, **_kw: pytest.fail("unexpected Raw publication"))
    assert owner.pending.authorized(request_id)
    return site, coordinator, owner, (device, address, request_id)


@pytest.mark.parametrize("domain", ("tasks", "history"))
def test_undispatched_read_recovers_after_sqlite_unlock(undispatched_config_read, domain):
    from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem, read_collection_history_task

    site, coordinator, owner, scope = undispatched_config_read
    device, address, request_id = scope
    a = owner._drain_admission()
    raw = site.directory / "raw" / owner._runtime_binding.locator
    original_files = sorted(raw.parent.iterdir())
    with closing(sqlite3.connect(site.directory / f"{domain}.sqlite3")) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                coordinator.cancel(request_id)
            assert owner.unattended_state == "DRAIN_UNCONFIRMED"
            assert not owner.pending.ready and not owner.pending.authorized(request_id)
            assert not owner.shutdown_drained
            assert owner.read_control_task().state == "ADMITTED"
            scheduler = CollectionScheduler(max_active=1)
            try:
                with pytest.raises(PermissionError, match="private dispatch no longer valid"):
                    coordinator.run_scheduled(scheduler, *scope, lease_active=lambda: True)
                assert not scheduler.owns_parked_device(f"{site.site_id}:{device}", owner)
            finally:
                scheduler.shutdown()
        finally:
            db.rollback()

    with pytest.raises(PermissionError):
        coordinator.recover_exact(device, address + 1, request_id)
    assert coordinator.recover_exact(*scope)
    assert owner.shutdown_drained
    assert coordinator.recover_exact(*scope)
    assert coordinator.exact_dispatch_owner(*scope) is owner
    with pytest.raises(PermissionError):
        coordinator.run(device, address, dispatch_id=request_id)
    assert owner.shutdown_drained
    status = owner.read_control_task()
    assert (status.task_id, status.session_id, status.state, status.outcome) == (
        a.task_id, a.session_id, "CANCELLED", "CANCELLED",
    )
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    assert read_collection_history_task(view, a.task_id) == CollectionHistoryItem(
        a.task_id, a.session_id, a.site_id, a.operation, a.source_id, a.generation_id,
        device, address, a.role, status.completed_at_ns, "CANCELLED", None, None, None, None, None,
    )
    with closing(sqlite3.connect(site.directory / "tasks.sqlite3")) as db:
        assert db.execute("SELECT task_id,session_id,started_at_ns,error_code FROM collection_admissions").fetchall() == [
            (a.task_id, a.session_id, None, "owner_stopped_before_dispatch"),
        ]
    assert sorted(raw.parent.iterdir()) == original_files
    assert [path.read_bytes() for path in original_files] == [b"", b""]


@pytest.mark.parametrize("conflict", ("missing_session", "claimed", "running", "missing_history",
                                       "history", "missing_raw", "raw", "facts"))
def test_undispatched_read_recovery_preserves_conflicting_evidence(undispatched_config_read, conflict):
    site, coordinator, owner, scope = undispatched_config_read
    a = owner._drain_admission()
    tasks_path = site.directory / "tasks.sqlite3"
    history_path = site.directory / "history.sqlite3"
    raw = site.directory / "raw" / owner._runtime_binding.locator
    with closing(sqlite3.connect(tasks_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            coordinator.cancel(scope[2])
        db.rollback()
        if conflict == "missing_session":
            db.execute("DELETE FROM sessions WHERE session_id=?", (a.session_id,))
        if conflict in {"claimed", "running"}:
            state = {"claimed": "DISPATCH_CLAIMED", "running": "RUNNING"}[conflict]
            db.execute("UPDATE tasks SET state=? WHERE task_id=?", (state, a.task_id))
        if conflict == "missing_history":
            db.execute("UPDATE tasks SET state='CANCELLED' WHERE task_id=?", (a.task_id,))
            db.execute("UPDATE collection_admissions SET completed_at_ns=1,outcome='CANCELLED',error_code=? WHERE task_id=?",
                       ("owner_stopped_before_dispatch", a.task_id))
        db.commit()
    with closing(sqlite3.connect(history_path)) as db:
        if conflict == "history":
            db.execute("INSERT INTO collection_history_index VALUES(?,?,?,?,?,?,?,?,?,1,'FAILED',NULL,NULL,NULL,NULL,NULL)",
                       (a.task_id, a.session_id, a.site_id, a.operation, a.source_id, a.generation_id,
                        a.device_id, a.address_id, a.role))
        if conflict == "facts":
            if a.operation == "CONFIG_SNAPSHOT":
                db.execute("INSERT INTO config_snapshot_facts VALUES(?,?,?,?,?,?,?,?,1,'running',?,?,1,1)",
                           (a.task_id, a.session_id, a.site_id, a.source_id, a.generation_id,
                            a.device_id, a.address_id, a.role, "a" * 64, "b" * 64))
            else:
                db.execute("INSERT INTO device_software_version_facts VALUES(?,?,?,?,?,?,?,?,1,?,'fixture',NULL,NULL)",
                           (a.task_id, a.session_id, a.site_id, a.device_id, a.address_id,
                            a.source_id, a.generation_id, a.role, "a" * 64))
        db.commit()
    if conflict == "raw":
        raw.write_bytes(b"preserve capture bytes")
    if conflict == "missing_raw":
        raw.unlink()
    files = (tasks_path, history_path, raw, raw.with_suffix(".receipt"))
    before = [path.read_bytes() if path.exists() else None for path in files]
    assert not coordinator.recover_exact(*scope)
    assert owner.unattended_state == "DRAIN_UNCONFIRMED"
    assert not owner.shutdown_drained
    assert not owner.pending.ready
    assert [path.read_bytes() if path.exists() else None for path in files] == before


@pytest.mark.parametrize("history_missing", (False, True))
def test_undispatched_read_recovers_only_exact_lost_commit_ack(undispatched_config_read, monkeypatch, history_missing):
    from netconsole.repositories import v2_persistent_collection_tasks as tasks

    site, coordinator, owner, scope = undispatched_config_read
    a = owner._drain_admission()
    transaction = tasks._tasks_history_transaction

    @contextmanager
    def lose_commit_ack(*args, **kwargs):
        with transaction(*args, **kwargs) as db:
            yield db
        raise sqlite3.OperationalError("cancel commit acknowledgement lost")

    with monkeypatch.context() as patch:
        patch.setattr(tasks, "_tasks_history_transaction", lose_commit_ack)
        with pytest.raises(sqlite3.OperationalError, match="acknowledgement lost"):
            coordinator.cancel(scope[2])
    assert owner.unattended_state == "DRAIN_UNCONFIRMED"
    assert not owner.pending.ready
    assert owner.read_control_task().state == "CANCELLED"
    history = site.directory / "history.sqlite3"
    if history_missing:
        with closing(sqlite3.connect(history)) as db:
            db.execute("DELETE FROM collection_history_index WHERE task_id=?", (a.task_id,))
            db.commit()
    before = history.read_bytes()
    assert coordinator.recover_exact(*scope) is not history_missing
    assert owner.shutdown_drained is not history_missing
    assert history.read_bytes() == before


@pytest.mark.parametrize(("operation", "commit_succeeded", "shutdown_recovery"), [
    pytest.param("CONFIG_SNAPSHOT", False, False, id="config-rollback"),
    pytest.param("CONFIG_SNAPSHOT", True, False, id="config-lost-ack"),
    pytest.param("DEVICE_DIAGNOSTIC", False, False, id="diagnostic-rollback"),
    pytest.param("DEVICE_DIAGNOSTIC", True, False, id="diagnostic-lost-ack"),
    pytest.param("DEVICE_DIAGNOSTIC", False, True, id="diagnostic-shutdown"),
])
def test_product_recovers_terminal_write_after_confirmed_ssh_close(
    ordinary, monkeypatch, tmp_path, operation, commit_succeeded, shutdown_recovery,
):
    from netconsole.repositories import v2_persistent_collection_tasks as tasks
    from test_v2_config_snapshot_capture import _RUNNING, _SAVED

    site = ordinary.site
    diagnostic = operation == "DEVICE_DIAGNOSTIC"
    if diagnostic:
        schema_backup = tmp_path / "terminal-recovery-schema-backup"
        schema_backup.mkdir()
        for domain in ("dynamic", "tasks", "history"):
            name = f"{domain}.sqlite3"
            copyfile(site.directory / name, schema_backup / name)
        upgrade_stopped_config_schema(
            _ReadOnlySite(site.directory, site.site_id, Event()), backup_root=schema_backup,
            recheck_stopped=lambda: True, capability="DEVICE_DIAGNOSTIC_SCHEMA_V1",
        )
    device = site.register_device("Terminal recovery switch", kind="switch")
    address = site.register_management_address(device, "PRIMARY", "192.0.2.81")
    segment = operation.lower().replace("_", "-")
    endpoint = f"/api/v2/integer/catalog/{segment}/collect"
    io = []
    if diagnostic:
        replies = {
            "display version": "H3C Comware Software, Version 7.1.070, Release 6607P20\r\nSwitch uptime is 1 day",
            "screen-length disable": "ok", "display diagnostic-information": "synthetic diagnostics", "n": "ok",
        }
    else:
        replies = dict(zip((command for _, command in capture.CONFIG_COMMANDS), (_RUNNING, _SAVED), strict=True))

    class Session:
        host = "192.0.2.81"

        def send_command_timing(self, command, **_kwargs):
            io.append(command)
            return replies[command]

    def connect(*_args, **_kwargs):
        io.append("open")
        return Session(), object()

    monkeypatch.setattr(owner_module, "_open_direct", connect)
    monkeypatch.setattr(owner_module, "_close_owned", lambda *_: io.append("close"))
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(owner_module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = owner_module._publish_approved_empty_pair
    monkeypatch.setattr(owner_module, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=lambda path, payload: path.write_bytes(payload),
    ))

    @contextmanager
    def live_scope(_enrollment, **_kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    budget = ResourceBudget()
    owner = owner_module.ProductRuntimeConfigSnapshotCoordinator(
        ordinary.runtime, operation, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    request_id = "b" * 32
    prepared = owner.prepare(device, address, request_id)
    owner.provide(request_id, prepared, 22, "fixture", "synthetic")
    selected = owner.exact_dispatch_owner(device, address, request_id)
    admission = selected._drain_admission()
    transaction = tasks._tasks_history_transaction
    injected = []

    @contextmanager
    def interrupt_terminal_write(*args, **kwargs):
        inject = False
        with transaction(*args, **kwargs) as db:
            yield db
            if not injected and io == ["open", *replies, "close"] and db.execute(
                "SELECT state FROM tasks WHERE task_id=?", (admission.task_id,),
            ).fetchone() == ("COMPLETED",):
                inject = True
                injected.append(admission.task_id)
                if not commit_succeeded:
                    db.execute("SELECT * FROM missing_terminal_write_fault_fixture")
        if inject:
            raise sqlite3.OperationalError("fixture lost the terminal commit acknowledgement")

    monkeypatch.setattr(tasks, "_tasks_history_transaction", interrupt_terminal_write)
    scope = {"site_id": str(site.site_id), "requested_launch_id": ordinary.launch}
    target = {"device_id": str(device), "address_id": str(address)}
    headers = {DESKTOP_SESSION_HEADER: "c" * 32}
    with product.open_v2_persistent_catalog(
        ordinary.runtime.enrollment, session_token="c" * 32, launch_id=ordinary.launch,
        live_static_enrollment=ordinary.runtime.live_static_enrollment, runtime_admission=ordinary.runtime,
        runtime_finite_owners={operation: owner},
    ) as app, TestClient(app) as client:
        response = client.post(endpoint, params=scope | target, headers=headers | {f"x-netconsole-{segment}-request": request_id})
        assert response.status_code == 503, response.text
        assert injected == [admission.task_id]
        assert selected.unattended_state == "DRAIN_UNCONFIRMED"
        scheduler, key = selected._parked_scheduler
        assert scheduler.owns_parked_device(key, selected)
        before = selected.read_control_task()
        assert before.state == ("COMPLETED" if commit_succeeded else "RUNNING")
        raw_path = site.directory / "raw" / selected._runtime_binding.locator
        raw_before = raw_path.read_bytes()
        receipt_before = raw_path.with_suffix(".receipt").read_bytes()

        if not commit_succeeded and not shutdown_recovery:
            raw_path.write_bytes(raw_before + b"changed")
            try:
                assert not owner.recover_exact(device, address, request_id)
                assert scheduler.owns_parked_device(key, selected)
                assert selected.read_control_task().state == "RUNNING"
            finally:
                raw_path.write_bytes(raw_before)

        if shutdown_recovery:
            lifecycle = "/api/v2/integer/unattended"
            launch_scope = {"site_id": scope["site_id"], "launch_id": scope["requested_launch_id"]}
            try:
                raw_path.write_bytes(raw_before + b"changed")
                try:
                    pending = client.post(f"{lifecycle}/stop", params=launch_scope, headers=headers)
                    assert pending.status_code == 202, pending.text
                    assert pending.json()["state"] == "DRAIN_PENDING"
                    assert scheduler.owns_parked_device(key, selected)
                    assert scheduler.active_count == scheduler.pending_count == 0
                    assert selected.read_control_task().state == "RUNNING"
                finally:
                    raw_path.write_bytes(raw_before)

                assert app.state.probe_owned_shutdown() == "closed"
                assert ordinary.runtime.collector_guard_drained
                assert pending.json()["owners"]["device_diagnostic"] == {
                    "configured": True, "state": "DRAIN_UNCONFIRMED", "drain": "UNCONFIRMED",
                }
                closed = client.get(f"{lifecycle}/status", params=launch_scope, headers=headers)
                assert closed.status_code == 200, closed.text
                assert closed.json()["state"] == "DRAINED"
                assert closed.json()["owners"]["device_diagnostic"]["drain"] == "DRAINED"
            finally:
                # Keep fixture teardown from masking a failed lifecycle assertion.
                if scheduler.owns_parked_device(key, selected):
                    owner.recover_exact(device, address, request_id)
        else:
            next_request = "e" * 32
            owner.prepare(device, address, next_request)
            assert owner.cancel(next_request)
            assert owner.recover_exact(device, address, request_id)
        assert not scheduler.owns_parked_device(key, selected)
        assert io == ["open", *replies, "close"]
        evidence = selected.read_collection_evidence(admission.task_id)
        expected_outcome = "OBSERVED" if commit_succeeded else "RAW_ONLY"
        expected_count = (1 if diagnostic else 2) if commit_succeeded else None
        assert (evidence.task.state, evidence.task.fact_count) == (
            ("COMPLETED" if commit_succeeded else "RAW_ONLY"), expected_count,
        )
        item = evidence.item
        assert (item.task_id, item.session_id, item.device_id, item.address_id, item.outcome, item.raw_receipt_sha256) == (
            admission.task_id, admission.session_id, device, address, expected_outcome, sha256(receipt_before).hexdigest(),
        )
        assert evidence.payload == raw_before
        assert raw_path.read_bytes() == raw_before
        assert raw_path.with_suffix(".receipt").read_bytes() == receipt_before
        persisted = client.get(f"/api/v2/integer/tasks/history/{item.task_id}/raw", params=scope | {
            "session_id": str(item.session_id), "receipt_sha256": item.raw_receipt_sha256,
        }, headers=headers)
        assert persisted.status_code == 200, persisted.text
        assert persisted.content == raw_before
        if diagnostic:
            current = client.get(endpoint.removesuffix("/collect") + "/software-version/current", params=scope | target, headers=headers)
            assert current.status_code == 200, current.text
            assert current.json()["status"] == ("observed" if commit_succeeded else "absent")
        with closing(site._open("history")) as db:
            table = "device_software_version_facts" if diagnostic else "config_snapshot_facts"
            assert db.execute(f"SELECT count(*) FROM {table} WHERE task_id=?", (admission.task_id,)).fetchone() == (expected_count or 0,)


@pytest.mark.parametrize(("outcome", "fact_count"), [
    ("OBSERVED", 1), ("RAW_ONLY", None), ("FAILED", None), ("CANCELLED", None),
])
def test_device_diagnostic_route_requires_exact_private_native_dispatch(monkeypatch, tmp_path, outcome, fact_count):
    calls = []

    class Scheduler:
        pass

    class Owner:
        operation = "DEVICE_DIAGNOSTIC"
        live_static_enrollment = SimpleNamespace(catalog=SimpleNamespace(root=tmp_path))

        def matches(self, catalog, launch_id):
            return catalog.root == tmp_path and launch_id == "a" * 32

        def has_request(self, request_id):
            return request_id == "b" * 32

        def run_scheduled(self, scheduler, device_id, address_id, request_id, active):
            calls.append((scheduler, device_id, address_id, request_id, active()))
            return {
                "task_id": "91", "session_id": "92", "outcome": outcome,
                "fact_count": fact_count, "raw_receipt_sha256": "c" * 64 if outcome in {"OBSERVED", "RAW_ONLY"} else None,
            }

    monkeypatch.setattr(routes, "ProductRuntimeConfigSnapshotCoordinator", Owner)
    monkeypatch.setattr(routes, "CollectionScheduler", Scheduler)
    scheduler = Scheduler()
    def active():
        return True
    site = SimpleNamespace(site_id=7, directory=tmp_path / "7", active=active)
    app = FastAPI()

    @app.middleware("http")
    async def authenticate(request, call_next):
        request.state.desktop_session_authenticated = request.headers.get(DESKTOP_SESSION_HEADER) == "d" * 32
        return await call_next(request)

    routes.install_persistent_device_diagnostic_routes(app, site, "a" * 32, owner=Owner(), scheduler=scheduler)
    endpoint = "/api/v2/integer/catalog/device-diagnostic/collect"
    params = {
        "site_id": "7", "requested_launch_id": "a" * 32,
        "device_id": "9007199254740993", "address_id": "9007199254740994",
    }
    headers = {DESKTOP_SESSION_HEADER: "d" * 32, "x-netconsole-device-diagnostic-request": "b" * 32}

    with TestClient(app) as client:
        denied = client.post(endpoint, params=params, headers={DESKTOP_SESSION_HEADER: "x" * 32})
        assert denied.status_code == 401
        assert denied.headers["cache-control"] == "no-store"

        wrong_request = client.post(endpoint, params=params, headers={
            DESKTOP_SESSION_HEADER: "d" * 32,
            "x-netconsole-device-diagnostic-request": "e" * 32,
        })
        assert wrong_request.status_code == 403

        response = client.post(endpoint, params=params, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json() == {
            "site_id": "7", "launch_id": "a" * 32,
            "device_id": "9007199254740993", "address_id": "9007199254740994",
            "task_id": "91", "session_id": "92", "status": outcome.lower(),
            "count": fact_count, "raw_receipt_sha256": "c" * 64 if outcome in {"OBSERVED", "RAW_ONLY"} else None,
        }
        assert calls == [(scheduler, 9007199254740993, 9007199254740994, "b" * 32, True)]

        for changed in (
            params | {"device_id": "01"},
            params | {"address_id": "1", "extra": "unexpected"},
            params | {"site_id": "8"},
        ):
            result = client.post(endpoint, params=changed, headers=headers)
            assert result.status_code in {400, 409}
        assert len(calls) == 1


def test_software_version_current_route_returns_exact_integer_scope_as_strings(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "netconsole.repositories.v2_config_snapshot_schema.require_device_diagnostic_schema",
        lambda site: None,
    )
    monkeypatch.setattr(
        "netconsole.repositories.v2_persistent_device_software_version.read_device_software_version_current",
        lambda site, **scope: {
            "status": "observed", "device_id": scope["device_id"], "address_id": scope["address_id"],
            "source_id": 9007199254740995, "generation_id": 9007199254740997, "role": "BACKUP",
            "observed_at_ns": "123", "evidence": "a" * 64, "software_version": "Comware 7.1.070",
            "software_major": "7", "software_release": "7.1.070",
        },
    )
    site = SimpleNamespace(site_id=7, directory=tmp_path / "7", active=lambda: True)
    app = FastAPI()

    @app.middleware("http")
    async def authenticate(request, call_next):
        request.state.desktop_session_authenticated = request.headers.get(DESKTOP_SESSION_HEADER) == "d" * 32
        return await call_next(request)

    routes.install_persistent_device_diagnostic_routes(app, site, "a" * 32, owner=None, scheduler=None)
    endpoint = "/api/v2/integer/catalog/device-diagnostic/software-version/current"
    params = {
        "site_id": "7", "requested_launch_id": "a" * 32,
        "device_id": "9007199254740993", "address_id": "9007199254740994",
    }
    with TestClient(app) as client:
        denied = client.get(endpoint, params=params)
        assert denied.status_code == 401
        result = client.get(endpoint, params=params, headers={DESKTOP_SESSION_HEADER: "d" * 32})
        assert result.status_code == 200, result.text
        assert result.json()["source_id"] == "9007199254740995"
        assert result.json()["generation_id"] == "9007199254740997"
        assert result.json()["device_id"] == params["device_id"]
        assert result.json()["address_id"] == params["address_id"]
        assert result.headers["cache-control"] == "no-store"
        assert client.get(endpoint, params={**params, "extra": "1"},
                          headers={DESKTOP_SESSION_HEADER: "d" * 32}).status_code == 400


def test_software_version_history_route_pages_exact_integer_target(monkeypatch, tmp_path):
    calls = []
    owned = object()

    def require_schema(site):
        assert site is owned

    @contextmanager
    def hold_site():
        yield owned, None, None

    monkeypatch.setattr("netconsole.repositories.v2_config_snapshot_schema.require_device_diagnostic_schema", require_schema)

    def read_history(site, **scope):
        assert site is owned
        calls.append(scope)
        return (({
            "task_id": 9007199254740997, "session_id": 9007199254740998, "site_id": 7,
            "device_id": scope["device_id"], "address_id": scope["address_id"],
            "source_id": 9007199254740999, "generation_id": 9007199254741001,
            "role": "BACKUP", "observed_at_ns": "1735689600000000000", "evidence": "a" * 64,
            "raw_receipt_sha256": "b" * 64,
            "software_version": "Comware 7.1.070", "software_major": "7", "software_release": "7.1.070",
        },), (1735689600000000000, 9007199254740997))

    monkeypatch.setattr(
        "netconsole.repositories.v2_persistent_device_software_version.read_device_software_version_history",
        read_history,
    )
    site = SimpleNamespace(site_id=7, directory=tmp_path / "7", active=lambda: True)
    runtime = SimpleNamespace(hold_site=hold_site)
    app = FastAPI()

    @app.middleware("http")
    async def authenticate(request, call_next):
        request.state.desktop_session_authenticated = request.headers.get(DESKTOP_SESSION_HEADER) == "d" * 32
        return await call_next(request)

    routes.install_persistent_device_diagnostic_routes(app, site, "a" * 32, owner=None, scheduler=None, runtime=runtime)
    endpoint = "/api/v2/integer/catalog/device-diagnostic/software-version/history"
    params = {
        "site_id": "7", "requested_launch_id": "a" * 32,
        "device_id": "9007199254740993", "address_id": "9007199254740994", "limit": "1",
    }
    headers = {DESKTOP_SESSION_HEADER: "d" * 32}
    with TestClient(app) as client:
        denied = client.get(endpoint, params=params)
        assert denied.status_code == 401
        result = client.get(endpoint, params=params, headers=headers)
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["items"][0]["task_id"] == "9007199254740997"
        assert body["items"][0]["generation_id"] == "9007199254741001"
        assert body["items"][0]["raw_receipt_sha256"] == "b" * 64
        assert body["next_cursor"] == {
            "observed_at_ns": "1735689600000000000", "task_id": "9007199254740997",
        }
        cursor = params | {"after_observed_at_ns": "1735689600000000000", "after_task_id": "9007199254740997"}
        assert client.get(endpoint, params=cursor, headers=headers).status_code == 200
        assert calls[-1]["after"] == (1735689600000000000, 9007199254740997)
        assert client.get(endpoint, params=params | {"after_task_id": "9"}, headers=headers).status_code == 400
        assert client.get(endpoint, params=params | {"extra": "1"}, headers=headers).status_code == 400
