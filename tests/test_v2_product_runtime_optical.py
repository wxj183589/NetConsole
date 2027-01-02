"""Runtime FIT-AP ordinary parent selection, real SQLite/Raw; native handles emulated."""
from contextlib import closing, contextmanager, nullcontext
from dataclasses import replace
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_fit_ap_optical as optical
from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import IntegerPersistentBootstrapPin, _marker_bytes
from netconsole.backend import v2_product_fit_ap_optical_approval as fixed
from netconsole.backend import v2_product_runtime_admission as admission_module
from netconsole.backend import v2_product_local_source as profile
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
from netconsole.backend.v2_persistent_fit_ap_optical import install_persistent_fit_ap_optical_route
from netconsole.backend.v2_persistent_trackside_ap import install_persistent_trackside_ap_route
from netconsole.backend.v2_product_primary_anchor import enrollment_for_receipt
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
from netconsole.backend.v2_product_runtime_optical import (
    ProductRuntimeOpticalCoordinator, _require_parent_child_admission_metadata,
    _resolve_parent_optical_frozen_target,
)
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import SourceDeviceKey, encode_id
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401


@pytest.mark.parametrize("attempt,revision", [(1, 1), (2, 9)])
def test_optical_parent_admission_requires_exact_attempt_metadata(attempt, revision):
    value = SimpleNamespace(child_ref="a" * 64, attempt_number=attempt, parent_revision=revision)
    _require_parent_child_admission_metadata(value, "a" * 64)


@pytest.mark.parametrize(
    "changes",
    [
        {"child_ref": "b" * 64},
        {"attempt_number": 0},
        {"attempt_number": True},
        {"parent_revision": 0},
        {"parent_revision": True},
    ],
)
def test_optical_parent_admission_rejects_invalid_attempt_metadata(changes):
    values = {"child_ref": "a" * 64, "attempt_number": 1, "parent_revision": 1} | changes
    with pytest.raises(PermissionError):
        _require_parent_child_admission_metadata(SimpleNamespace(**values), "a" * 64)


def test_optical_parent_identity_uses_frozen_fit_ap_and_its_associated_ac():
    address = SimpleNamespace(address_id="22", role="BACKUP", address="192.0.2.21")
    target = SimpleNamespace(device_id="21", kind="fit_ap", ac_id="11", addresses=(address,))
    scope = SimpleNamespace(targets=(target,))
    assert _resolve_parent_optical_frozen_target(
        scope, scope_target_id=21, device_id=21, address_id=22, address_role="BACKUP",
    ) == ("BACKUP", "192.0.2.21", 11)
    with pytest.raises(PermissionError):
        _resolve_parent_optical_frozen_target(
            scope, scope_target_id=11, device_id=21, address_id=22, address_role="BACKUP",
        )


@pytest.fixture
def ordinary(enrolled_fit_ap, monkeypatch, tmp_path):  # noqa: F811
    site, old, _, keys, other_ac, backup, other_address = enrolled_fit_ap
    enrollment = old.reservation.enrollment
    from netconsole.storage import v2_catalog_operator_receipt as controls
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    control_dir = tmp_path / "ordinary-control"
    control_dir.mkdir()
    (site.directory / admission_module._GUARD).touch()
    # The original fixture represents a registered independent peer source.
    # The ordinary product must create its own source, not adopt that peer.
    peer_source = keys[0].source_id
    site.register_management_address(old.request.ac_id, "PRIMARY", "192.0.2.44")
    identity = lambda path: sha256(str(path).encode()).digest()[:16]
    receipt = ApprovedCatalogReceipt(
        enrollment.root, enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
        site.site_id, 3, enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
    )
    selection = ApprovedCatalogSelection(
        TrustedCatalogReceiptLocation(control_dir, enrollment.approved_root_volume_id, identity(control_dir).hex()),
        site.site_id,
    )

    parse_receipt = controls._parse

    def publish_static_fixture():
        """Update the emulated enrollment after an isolated Static fixture edit."""
        nonlocal receipt
        digest = sha256(site._export_complete_static_snapshot()).hexdigest()
        pin = IntegerPersistentBootstrapPin(receipt.root_volume_id, receipt.root_file_id, site.site_id, digest)
        marker = _marker_bytes(pin, state="READY")
        (receipt.root / ".netconsole-v2-persistent").write_bytes(marker)
        receipt = replace(receipt, static_snapshot_sha256=digest, ready_marker_sha256=sha256(marker).hexdigest())

        def canonical(value):
            return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

        (control_dir / controls._RECEIPT).write_bytes(canonical({
            "kind": "netconsole-v2-catalog-enrollment", "schema": 1, "state": "READY",
            "site_id": encode_id(receipt.site_id), "site_schema": receipt.site_schema, "root": str(receipt.root),
            "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
            "static_snapshot_sha256": digest, "ready_marker_sha256": receipt.ready_marker_sha256,
        }))
        def parse_fixture_receipt(raw, location, expected_site_id, expected_site_schema, **kwargs):
            value = json.loads(raw)
            assert raw == canonical(value) and value["root"] == str(receipt.root)
            # The production parser excludes the isolated DATA directory beneath _runs.
            value["root"] = str(Path(receipt.root.anchor) / "synthetic-data-root")
            parsed = parse_receipt(canonical(value), location, expected_site_id, expected_site_schema, **kwargs)
            return replace(parsed, root=receipt.root)

        monkeypatch.setattr(controls, "_parse", parse_fixture_receipt)
        return receipt

    class Driver:
        def open_checked(self, path, stack, **options):
            if not path.exists():
                raise FileNotFoundError(path)
            return path, SimpleNamespace(volume=int(enrollment.approved_root_volume_id, 16), file_id=identity(path))

        def snapshot_length(self, path, limit):
            size = path.stat().st_size
            if size > limit:
                raise ValueError("fixture exceeds native bound")
            return size

        def read_snapshot(self, path, size):
            return path.read_bytes()[:size]

        def snapshot_chunks(self, path, size):
            yield self.read_snapshot(path, min(size, 512))

        def create_empty_raw_slot(self, path, stack):
            with path.open("xb"):
                pass
            return self.open_checked(path, stack)

    def native(file_id, path):
        return SimpleNamespace(api=Driver(), acl=SimpleNamespace(check=lambda *_a, **_kw: None),
                               file_id=file_id, volume_id=enrollment.approved_root_volume_id, canonical_root=path)

    @contextmanager
    def root_pin(path):
        assert path == enrollment.root
        yield native(enrollment.approved_root_file_id, path)

    @contextmanager
    def protected(path):
        assert path == control_dir
        yield native(identity(control_dir).hex(), path)

    @contextmanager
    def reserve(reservation, *, approved_static_file_id, **_kw):
        assert reservation.enrollment == enrollment_for_receipt(receipt)
        assert approved_static_file_id == identity(site.directory / "static.sqlite3").hex()
        broker = reservation.runtime_guard
        with broker.hold(reservation) if broker else nullcontext():
            view = _ReadOnlySite(site.directory, site.site_id, Event(),_transaction_gate=broker.transaction_gate if broker else None)
            try:
                yield view
            finally:
                view.closed.set()

    from netconsole.application.rail_transit import v2_integer_persistent_collector_lease as shared_lease
    monkeypatch.setattr(shared_lease,"pin_persistent_windows_root",root_pin)
    monkeypatch.setattr(admission_module, "read_approved_catalog_receipt", lambda *_a, **_kw: receipt)
    monkeypatch.setattr(admission_module, "pin_persistent_windows_root", root_pin)
    monkeypatch.setattr(admission_module, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(admission_module, "_write_marker_handle", lambda path, payload: path.write_bytes(payload))
    monkeypatch.setattr(profile, "_protected_profile", protected)
    monkeypatch.setattr(profile, "_write_marker_handle", lambda path, payload: path.write_bytes(payload))
    from netconsole.backend import (
        v2_product_runtime_resident_plan as resident_plan,
        v2_product_site_ssh_relay as site_relay,
    )
    monkeypatch.setattr(resident_plan, "_protected_profile", protected)
    monkeypatch.setattr(site_relay, "_protected_profile", protected)
    monkeypatch.setattr(site_relay, "_write_marker_handle", lambda path, payload: path.write_bytes(payload))
    monkeypatch.setattr(optical, "pin_persistent_windows_root", root_pin)
    monkeypatch.setattr(optical, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(optical, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(optical, "_publish_approved_empty_pair", (lambda original: lambda *a, **kw: original(
        *a, **kw, write_and_flush=lambda path, data: path.write_bytes(data)
    ))(optical._publish_approved_empty_pair))
    monkeypatch.setattr(fixed, "pin_persistent_windows_root", root_pin)
    monkeypatch.setattr(fixed, "_reserve_persistent_v2_collector", reserve)
    @contextmanager
    def external(*_a):
        pytest.fail("ordinary optical must never open external per-operation grant")
        yield
    monkeypatch.setattr(fixed, "_hold_native_grant", external)

    launch = "a" * 32
    initial = admission_module.ProductRuntimeAdmission(selection, receipt, launch)
    assert initial.local_source_state() == "SETUP_REQUIRED"
    initial.register_local_source(old.request.fit_ap_id, backup)
    assert initial.local_source_state() == "READY"
    profile_path = control_dir / profile.profile_filename(site.site_id)
    runtime = admission_module.ProductRuntimeAdmission(selection, receipt, launch)
    assert runtime.local_source_state() == "READY"
    local = runtime.resolve_target(old.request.fit_ap_id, backup)
    assert local.source_id != peer_source and local.local_device_id == 1
    with closing(site._open("static")) as db:
        assert db.execute("SELECT local_device_id FROM source_device_bindings WHERE source_id=? AND device_id=?",
                          (peer_source, old.request.fit_ap_id)).fetchone() == (keys[2].local_device_id,)
    payload = (
        b"GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
        b"Current diagnostic parameters:\r\n"
        b"Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
        b"43       3.31       6.10     -7.55         -6.09\r\n"
    )
    calls = []
    relay_routes = []
    class Host:
        host = old.approved_address
        output = payload

        def send_command_timing(self, command, **_kw):
            assert command == "display transceiver diagnosis interface"
            calls.append(command)
            return self.output.decode()

    host = Host()
    @contextmanager
    def open_session(slot, *, credential_provider, **_kw):
        credential = credential_provider(slot.target)
        assert credential.target == slot.target
        route_provider = _kw.get("relay_provider")
        relay_routes.append(None if route_provider is None else route_provider(credential))
        try:
            yield host
        finally:
            calls.append("closed")
    monkeypatch.setattr(fixed, "open_native_fit_ap_ssh_session", open_session)
    budget = ResourceBudget()
    coordinator = ProductRuntimeOpticalCoordinator(
        runtime, "FIT_AP_OPTICAL", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    output = StringIO()
    def optical_selection(address):
        from netconsole.repositories.v2_integer_foundation import read_fit_ap_assignment_periods

        with closing(site._open("static")) as db:
            ap_id, role, endpoint = db.execute(
                "SELECT device_id, role, address FROM management_addresses WHERE address_id=?", (address,),
            ).fetchone()
            ac_id, = db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (ap_id,)).fetchone()
            period = read_fit_ap_assignment_periods(db, (ap_id,)).get(ap_id, 0)
        return {"ac_id": str(ac_id), "role": role, "address": endpoint, "assignment_period": str(period)}

    def private(message, *, selected=True):
        if selected and message["command"] == "prepare-runtime-collection" and "optical_selection" not in message:
            message["optical_selection"] = optical_selection(message["address_id"])
        assert runtime_finite_private_command(
            message, coordinators={"FIT_AP_OPTICAL": coordinator},
            site_id=site.site_id, launch_id=launch, running=lambda: True, output=output,
        )
        assert message == {}
        return json.loads(output.getvalue().splitlines()[-1])
    yield SimpleNamespace(site=site, runtime=runtime, coordinator=coordinator, calls=calls,
        payload=payload, host=host, private=private, launch=launch, ap=old.request.fit_ap_id,
        backup=backup, other_address=other_address, output=output, profile_path=profile_path,
        relay_routes=relay_routes, optical_selection=optical_selection, ac=old.request.ac_id, other_ac=other_ac,
        publish_static_fixture=publish_static_fixture)


@pytest.fixture
def optical_relay(ordinary, monkeypatch):
    from netconsole.backend import v2_product_site_ssh_relay as relay_store
    from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target
    from netconsole.services.v2_site_ssh_relay import SiteSshRelayConfiguration, SiteSshRelayRoute, SiteSshTargetKey

    vault = {}

    def protect(raw, entropy):
        cipher = sha256(raw + entropy).digest()
        vault[cipher, entropy] = raw
        return cipher

    def unprotect(cipher, entropy):
        try:
            return vault[cipher, entropy]
        except KeyError:
            raise OSError("fixture ciphertext authentication failed") from None

    monkeypatch.setattr(relay_store, "protect_windows_data", protect)
    monkeypatch.setattr(relay_store, "unprotect_windows_data", unprotect)
    config = SiteSshRelayConfiguration("jump.example", 2222, "SHA256:" + "A" * 43, "relay-user", "relay-secret")
    store = relay_store.ProductSiteSshRelayStore(ordinary.runtime._selection, ordinary.runtime.static_receipt)
    with ordinary.runtime.hold_site() as (site, _, __):
        target = preview_runtime_target(site, ordinary.ap, ordinary.backup)
        key = SiteSshTargetKey(target.address, 22, "SHA256:" + "A" * 43)
        store.save(site.site_id, config)
        store.save_target(site.site_id, target, key)
    return SiteSshRelayRoute(config, key)


@pytest.mark.parametrize("use_relay", [False, True])
def test_ordinary_optical_parent_selection_raw_current_history_and_cancel(ordinary, request, use_relay):
    relay = request.getfixturevalue("optical_relay") if use_relay else None
    f = ordinary
    dispatch = "d" * 32
    def prepare(token, address):
        return f.private({
            "command": "prepare-runtime-collection", "operation": "fit-ap", "request_id": token,
            "site_id": str(f.site.site_id), "launch_id": f.launch,
            "device_id": str(f.ap), "address_id": str(address),
        })
    assert prepare("e" * 32, f.other_address)["status"] == "failed"
    prepared = prepare(dispatch, f.backup)
    assert prepared["status"] == "prepared"
    scope = prepared["scope"]
    assert scope["role"] == "BACKUP" and scope["fit_ap_id"] == str(f.ap)
    assert not f.calls
    assert f.private({
        "command": "provide-fit-ap-credential", "request_id": dispatch,
        "scope": scope, "port": 22, "username": "fixture", "password": "test-only-secret",
    })["status"] == "accepted"
    assert "test-only-secret" not in f.output.getvalue()

    with open_catalog_collection_scheduler() as scheduler:
        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token="b"*32)
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        install_persistent_fit_ap_optical_route(app, view, f.launch, runtime_owner=f.coordinator, scheduler=scheduler)
        params = {"site_id": str(f.site.site_id), "requested_launch_id": f.launch,
                  "fit_ap_id": str(f.ap), "address_id": str(f.backup)}
        path = "/api/v2/integer/catalog/fit-ap-optical"
        headers = {DESKTOP_SESSION_HEADER: "b"*32}
        with TestClient(app) as client:
            exact_headers = headers | {"x-netconsole-optical-request": dispatch}
            assert client.post(path + "/collect", params=params, headers=headers).status_code == 403
            assert client.post(path + "/collect", params=params | {"address_id": str(f.other_address)},
                               headers=exact_headers).status_code == 403
            assert not f.calls
            result = client.post(path + "/collect", params=params, headers=exact_headers)
            assert result.status_code == 200, result.text
            assert result.json()["status"] == "observed" and result.json()["count"] == 1
            task_id = int(result.json()["task_id"])
            assert f.calls == ["display transceiver diagnosis interface", "closed"]
            assert f.relay_routes == [relay]
            evidence = f.coordinator.read_collection_evidence(task_id)
            assert evidence.payload == f.payload and evidence.item.role == "BACKUP" and evidence.task.state == "COMPLETED"
            assert evidence.task.session_id == result.json()["session_id"]
            assert evidence.item.raw_receipt_sha256 == result.json()["raw_receipt_sha256"]

            # The caller loses the collection response and only retains its dispatch identity.
            assert scheduler.budget_snapshot()["parked_native_slots"] == 0
            assert client.post(path + "/recover", params=params | {"address_id": str(f.other_address)},
                               headers=exact_headers).status_code == 403
            assert client.post(path + "/recover", params=params,
                               headers=headers | {"x-netconsole-optical-request": "9" * 32}).status_code == 403
            assert client.post(path + "/recover", params=params | {"requested_launch_id": "9" * 32},
                               headers=exact_headers).status_code == 409
            raw = f.site.directory / "raw" / evidence.item.raw_locator
            raw.write_bytes(b"x" + f.payload[1:])
            try:
                recovery = client.post(path + "/recover", params=params, headers=exact_headers)
                assert recovery.status_code == 200 and recovery.json()["status"] == "unconfirmed"
            finally:
                raw.write_bytes(f.payload)
            for _ in range(2):
                recovery = client.post(path + "/recover", params=params, headers=exact_headers)
                assert recovery.status_code == 200 and recovery.headers["cache-control"] == "no-store"
                assert recovery.json() == {
                    "site_id": params["site_id"], "launch_id": f.launch, "fit_ap_id": str(f.ap),
                    "address_id": str(f.backup), "status": "drained",
                }
            assert client.get(path, params=params, headers=headers).json()["items"][0]["rx_dbm"] == -7.55
            assert client.post(path + "/collect", params=params, headers=exact_headers).status_code == 403
            assert f.calls == ["display transceiver diagnosis interface", "closed"]
    assert prepare("f" * 32, f.backup)["status"] == "prepared"
    cancelled = f.private({"command": "cancel-runtime-collection", "operation": "fit-ap", "request_id": "f"*32,
                           "site_id": str(f.site.site_id), "launch_id": f.launch})
    assert cancelled["status"] == "cancelled"
    assert f.coordinator.task_snapshot()["tasks"][0]["state"] == "CANCELLED"
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained


def test_prepared_optical_recovery_requires_original_dispatch_and_exact_terminal_task(ordinary, monkeypatch):
    from dataclasses import replace
    from netconsole.backend import v2_product_runtime_optical as runtime_optical

    f = ordinary
    dispatch = "b" * 32
    prepared = f.private({
        "command": "prepare-runtime-collection", "operation": "fit-ap", "request_id": dispatch,
        "site_id": str(f.site.site_id), "launch_id": f.launch,
        "device_id": str(f.ap), "address_id": str(f.backup),
    })
    assert prepared["status"] == "prepared"

    def recover(request_id, dispatched=dispatch, device=f.ap, address=f.backup):
        return f.private({
            "command": "recover-fit-ap-preparation", "operation": "fit-ap", "request_id": request_id,
            "site_id": str(f.site.site_id), "launch_id": f.launch, "dispatch_id": dispatched,
            "device_id": str(device), "address_id": str(address),
        })

    assert recover("c" * 32, device=f.ap + 1)["status"] == "failed"
    assert f.coordinator.task_snapshot()["tasks"][0]["state"] == "ADMITTED"
    with open_catalog_collection_scheduler() as scheduler:
        f.coordinator.attach_batch(scheduler, lambda: True)
        read_task = runtime_optical.read_collection_task
        with monkeypatch.context() as patch:
            patch.setattr(runtime_optical, "read_collection_task", lambda *args: replace(read_task(*args), session_id=99))
            assert recover("8" * 32)["status"] == "unconfirmed"
        assert recover("d" * 32)["status"] == "cancelled"
        task = f.coordinator.task_snapshot()["tasks"][0]
        assert task["state"] == "CANCELLED"
        assert task["outcome"] == "CANCELLED"
        assert f.calls == []
        assert recover("e" * 32)["status"] == "cancelled"
        assert recover("f" * 32, dispatched="9" * 32)["status"] == "failed"
        assert recover("a" * 32, address=f.other_address)["status"] == "failed"
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained


@pytest.mark.parametrize("recovery", ["ipc", "http", "ipc_parked", "http_parked"])
def test_optical_recovers_exact_preparation_after_cancel_index_contention(ordinary, monkeypatch, recovery):
    from concurrent.futures import ThreadPoolExecutor
    import sqlite3
    from netconsole.backend import v2_persistent_fit_ap_optical as route
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task, read_collection_task

    f = ordinary
    dispatch = "c" * 32
    scope = {"site_id": str(f.site.site_id), "launch_id": f.launch, "operation": "fit-ap"}
    target = {"device_id": str(f.ap), "address_id": str(f.backup)}
    prepared = f.private({"command": "prepare-runtime-collection", "request_id": dispatch, **scope, **target})
    assert prepared["status"] == "prepared"
    assert f.private({
        "command": "provide-fit-ap-credential", "request_id": dispatch, "scope": prepared["scope"],
        "port": 22, "username": "fixture", "password": "synthetic",
    })["status"] == "accepted"
    owner = f.coordinator.batch_owner_token(dispatch, f.ap, f.backup)
    admission = owner._runtime_binding.admission
    folder = f.site.directory / "raw" / "fit_ap_optical" / f"session-{admission.session_id}"
    slots = {path.name: path.read_bytes() for path in folder.iterdir()}
    assert slots and not any(slots.values())

    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token="b" * 32)
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        install_persistent_fit_ap_optical_route(app, view, f.launch, runtime_owner=f.coordinator, scheduler=scheduler)
        params = {"site_id": scope["site_id"], "requested_launch_id": f.launch,
                  "fit_ap_id": str(f.ap), "address_id": str(f.backup)}
        headers = {DESKTOP_SESSION_HEADER: "b" * 32, "x-netconsole-optical-request": dispatch}
        path = "/api/v2/integer/catalog/fit-ap-optical"

        def recover_ipc(request_id):
            return f.private({"command": "recover-fit-ap-preparation", "request_id": request_id,
                              "dispatch_id": dispatch, **scope, **target})

        entered, release = Event(), Event()
        if recovery.endswith("_parked"):
            schedule = route.run_catalog_collection

            def late_schedule(*args, **kwargs):
                entered.set()
                assert release.wait(10)
                return schedule(*args, **kwargs)

            monkeypatch.setattr(route, "run_catalog_collection", late_schedule)
        with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as executor:
            try:
                pending = None
                if recovery.endswith("_parked"):
                    pending = executor.submit(client.post, path + "/collect", params=params, headers=headers)
                    assert entered.wait(10)
                with closing(sqlite3.connect(f.site.directory / "tasks.sqlite3")) as blocker:
                    blocker.execute("BEGIN IMMEDIATE")
                    stopped = f.private({"command": "cancel-runtime-collection", "request_id": dispatch, **scope})
                    assert stopped["status"] == "failed"
                    assert owner.unattended_state == "DRAIN_UNCONFIRMED" and not owner.pending.authorized(dispatch)
            finally:
                release.set()
            if pending is not None:
                assert pending.result(timeout=10).status_code == 403
                assert scheduler.owns_parked_device(f"{admission.site_id}:{admission.device_id}", owner)
            with f.runtime.hold_site() as (site, _, __):
                assert read_collection_task(site, admission.task_id).state == "ADMITTED"
                assert read_collection_history_task(site, admission.task_id) is None
            assert client.post(path + "/recover", params=params, headers={
                **headers, "x-netconsole-optical-request": "e" * 32,
            }).status_code == 403
            if recovery.startswith("ipc"):
                result = recover_ipc("d" * 32)
                assert result["status"] == "cancelled", result
                assert not scheduler.owns_parked_device(f"{admission.site_id}:{admission.device_id}", owner)
            result = client.post(path + "/recover", params=params, headers=headers)
            assert result.status_code == 200 and result.json()["status"] == "drained", result.text
            assert recover_ipc("f" * 32)["status"] == "cancelled"
            assert client.post(path + "/collect", params=params, headers=headers).status_code == 403
            assert scheduler.budget_snapshot()["parked_native_slots"] == 0
        with f.runtime.hold_site() as (site, _, __):
            task = read_collection_task(site, admission.task_id)
            history = read_collection_history_task(site, admission.task_id)
        assert (task.task_id, task.session_id, task.state) == (admission.task_id, admission.session_id, "CANCELLED")
        assert (history.task_id, history.session_id, history.outcome) == (
            admission.task_id, admission.session_id, "CANCELLED",
        )
        assert history.observed_at_ns == task.completed_at_ns
        assert history.raw_locator is None and history.fact_count is None
        assert {path.name: path.read_bytes() for path in folder.iterdir()} == slots and f.calls == []
        assert owner.shutdown_drained


@pytest.mark.parametrize("arrival", ["lost", "before_schedule", "after_claim"])
def test_dispatched_optical_recovery_serializes_with_late_collect(ordinary, monkeypatch, arrival):
    from concurrent.futures import ThreadPoolExecutor
    from netconsole.backend import v2_persistent_fit_ap_optical as route
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task

    f = ordinary
    dispatch = "c" * 32
    prepared = f.private({
        "command": "prepare-runtime-collection", "operation": "fit-ap", "request_id": dispatch,
        "site_id": str(f.site.site_id), "launch_id": f.launch,
        "device_id": str(f.ap), "address_id": str(f.backup),
    })
    assert prepared["status"] == "prepared"
    assert f.private({
        "command": "provide-fit-ap-credential", "request_id": dispatch, "scope": prepared["scope"],
        "port": 22, "username": "fixture", "password": "synthetic-secret",
    })["status"] == "accepted"
    owner = f.coordinator.batch_owner_token(dispatch, f.ap, f.backup)
    task_id = owner.last_task_id
    session_id = owner.task_snapshot()["session_id"]
    entered, release = Event(), Event()

    if arrival == "before_schedule":
        original_schedule = route.run_catalog_collection

        def schedule(*args, **kwargs):
            entered.set()
            assert release.wait(10)
            return original_schedule(*args, **kwargs)

        monkeypatch.setattr(route, "run_catalog_collection", schedule)
    elif arrival == "after_claim":
        original_session = fixed.open_native_fit_ap_ssh_session

        def open_session(*args, **kwargs):
            entered.set()
            assert release.wait(10)
            return original_session(*args, **kwargs)

        monkeypatch.setattr(fixed, "open_native_fit_ap_ssh_session", open_session)

    params = {"site_id": str(f.site.site_id), "requested_launch_id": f.launch,
              "fit_ap_id": str(f.ap), "address_id": str(f.backup)}
    headers = {DESKTOP_SESSION_HEADER: "b" * 32, "x-netconsole-optical-request": dispatch}
    path = "/api/v2/integer/catalog/fit-ap-optical"
    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token="b" * 32)
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        install_persistent_fit_ap_optical_route(app, view, f.launch, runtime_owner=f.coordinator, scheduler=scheduler)
        with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as executor:
            pending = None
            if arrival != "lost":
                pending = executor.submit(client.post, path + "/collect", params=params, headers=headers)
            try:
                if pending is not None:
                    assert entered.wait(10)
                assert owner.pending.authorized(dispatch)
                recovery = client.post(path + "/recover", params=params, headers=headers)
                assert recovery.status_code == 200 and recovery.headers["cache-control"] == "no-store"
                with f.runtime.hold_site() as (site, _, __):
                    task = read_collection_task(site, task_id)
                assert task.session_id == session_id
                assert f.calls == [] and scheduler.budget_snapshot()["parked_native_slots"] == 0
                if arrival == "after_claim":
                    assert recovery.json()["status"] == "unconfirmed"
                    assert task.state == "RUNNING" and owner.pending.authorized(dispatch)
                else:
                    assert recovery.json()["status"] == "drained"
                    assert (task.state, task.outcome) == ("CANCELLED", "CANCELLED")
                    assert not owner.pending.authorized(dispatch)
            finally:
                release.set()
            if pending is not None:
                expected = 200 if arrival == "after_claim" else 403
                assert pending.result(timeout=10).status_code == expected
            assert client.post(path + "/collect", params=params, headers=headers).status_code == 403
            assert client.post(path + "/recover", params=params, headers=headers).json()["status"] == "drained"
            assert f.calls == (["display transceiver diagnosis interface", "closed"] if arrival == "after_claim" else [])
        f.coordinator.request_shutdown()
        assert f.coordinator.shutdown_drained

    # A new launch can read its own live catalog, but its fresh owner registry
    # cannot recover or dispatch the old token against the same persisted task.
    new_launch = "e" * 32
    runtime = admission_module.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, new_launch)
    budget = ResourceBudget()
    coordinator = ProductRuntimeOpticalCoordinator(
        runtime, "FIT_AP_OPTICAL", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token="b" * 32)
        install_persistent_fit_ap_optical_route(app, view, new_launch, runtime_owner=coordinator, scheduler=scheduler)
        with TestClient(app) as client:
            restarted = params | {"requested_launch_id": new_launch}
            assert client.post(path + "/recover", params=params, headers=headers).status_code == 409
            assert client.post(path + "/recover", params=restarted, headers=headers).status_code == 403
            assert client.post(path + "/collect", params=restarted, headers=headers).status_code == 403


def _reassign_optical_fixture(f, *, return_to_original):
    from netconsole.repositories.v2_persistent_fit_ap_assignment import replace_fit_ap_controller

    current = f.optical_selection(f.backup)
    replace_fit_ap_controller(f.site, f.ap, "same name AP", None, f.other_ac, "same name AC", None, None, None,
                              expected_ac_id=f.ac, expected_assignment_period=int(current["assignment_period"]))
    if return_to_original:
        replace_fit_ap_controller(f.site, f.ap, "same name AP", None, f.ac, "same name AC", None, "192.0.2.44", None,
                                  expected_ac_id=f.other_ac, expected_assignment_period=int(current["assignment_period"]) + 1)


def test_ordinary_optical_rejects_stale_selection_before_allocating_task_or_raw(ordinary):
    f = ordinary
    exact = f.optical_selection(f.backup)
    raw = f.site.directory / "raw"
    databases = tuple(f.site.directory / name for name in ("tasks.sqlite3", "history.sqlite3", "dynamic.sqlite3"))

    def rejects(token, selection=None):
        before = tuple(path.read_bytes() for path in databases)
        entries = set(raw.rglob("*"))
        message = {"command": "prepare-runtime-collection", "operation": "fit-ap", "request_id": token * 32,
                   "site_id": str(f.site.site_id), "launch_id": f.launch,
                   "device_id": str(f.ap), "address_id": str(f.backup)}
        if selection is not None:
            message["optical_selection"] = selection
        assert f.private(message, selected=False)["status"] == "failed"
        assert tuple(path.read_bytes() for path in databases) == before
        assert set(raw.rglob("*")) == entries and not f.calls

    rejects("1")
    rejects("2", exact | {"role": "PRIMARY"})  # The IP is the same for both roles in this fixture.
    rejects("3", exact | {"address": "192.0.2.99"})
    _reassign_optical_fixture(f, return_to_original=False)
    rejects("4", exact | {"assignment_period": "1"})  # Even the current period cannot authorize the old AC.
    f.site.register_management_address(f.other_ac, "PRIMARY", "192.0.2.46")
    fresh = f.optical_selection(f.backup)
    reply = f.private({"command": "prepare-runtime-collection", "operation": "fit-ap", "request_id": "5" * 32,
                       "site_id": str(f.site.site_id), "launch_id": f.launch,
                       "device_id": str(f.ap), "address_id": str(f.backup), "optical_selection": fresh})
    assert reply["status"] == "prepared" and reply["scope"]["ac_id"] == str(f.other_ac)
    assert f.coordinator.cancel("5" * 32)


@pytest.mark.parametrize("mutation", ["address", "role", "assignment_roundtrip"])
@pytest.mark.parametrize("terminal_write", ["normal", "locked", "lost_ack"])
def test_single_optical_target_change_before_dispatch_finishes_admission_without_capture(
    ordinary, monkeypatch, mutation, terminal_write,
):
    from sqlite3 import OperationalError, connect

    from netconsole.backend import v2_product_runtime_optical as runtime_optical

    f = ordinary
    dispatch = "e" * 32
    prepared = f.private({
        "command": "prepare-runtime-collection", "operation": "fit-ap", "request_id": dispatch,
        "site_id": str(f.site.site_id), "launch_id": f.launch,
        "device_id": str(f.ap), "address_id": str(f.backup),
    })
    assert prepared["status"] == "prepared"
    assert f.private({
        "command": "provide-fit-ap-credential", "request_id": dispatch,
        "scope": prepared["scope"], "port": 22, "username": "fixture", "password": "test-only-secret",
    })["status"] == "accepted"
    if mutation == "assignment_roundtrip":
        _reassign_optical_fixture(f, return_to_original=True)
    else:
        with closing(f.site._open("static", writable=True)) as db, db:
            if mutation == "address":
                db.execute("UPDATE management_addresses SET address='192.0.2.99' WHERE address_id=?", (f.backup,))
            else:
                db.execute("UPDATE management_addresses SET address='192.0.2.99' WHERE device_id=? AND role='PRIMARY'",
                           (f.ap,))
                db.execute("UPDATE management_addresses SET role='PRIMARY' WHERE address_id=?", (f.backup,))

    with open_catalog_collection_scheduler() as scheduler:
        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token="b"*32)
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        install_persistent_fit_ap_optical_route(app, view, f.launch, runtime_owner=f.coordinator, scheduler=scheduler)
        params = {"site_id": str(f.site.site_id), "requested_launch_id": f.launch,
                  "fit_ap_id": str(f.ap), "address_id": str(f.backup)}
        headers = {DESKTOP_SESSION_HEADER: "b"*32, "x-netconsole-optical-request": dispatch}
        with TestClient(app) as client:
            path = "/api/v2/integer/catalog/fit-ap-optical"
            finish = runtime_optical.finish_collection_task
            owner = f.coordinator.batch_owner_token(dispatch)
            admission = owner._runtime_binding.admission
            attempts = []

            def interrupted_finish(site, exact_admission, **kwargs):
                assert exact_admission == admission
                assert kwargs["error_code"] == "target_changed_before_dispatch"
                attempts.append(kwargs["observed_at_ns"])
                if terminal_write == "locked":
                    with closing(connect(f.site.directory / "tasks.sqlite3", timeout=0)) as blocker:
                        blocker.execute("BEGIN IMMEDIATE")
                        return finish(site, exact_admission, **kwargs)
                finish(site, exact_admission, **kwargs)
                raise OperationalError("synthetic terminal write acknowledgement loss")

            with monkeypatch.context() as write:
                if terminal_write != "normal":
                    write.setattr(runtime_optical, "finish_collection_task", interrupted_finish)
                response = client.post(path + "/collect", params=params, headers=headers)
            assert response.status_code == (403 if terminal_write == "normal" else 503)
            assert not owner.pending.ready
            assert scheduler.budget_snapshot()["parked_native_slots"] == int(terminal_write != "normal")
            assert client.post(path + "/recover", params=params | {"address_id": str(f.other_address)}, headers=headers).status_code == 403
            for _ in range(2):
                recovered = client.post(path + "/recover", params=params, headers=headers)
                assert recovered.status_code == 200, recovered.text
                assert recovered.json()["status"] == "drained"
            assert scheduler.budget_snapshot()["parked_native_slots"] == 0
            assert client.post(path + "/collect", params=params, headers=headers).status_code == 403
            assert not f.calls
            raw_slots = f.site.directory / "raw" / "fit_ap_optical" / f"session-{admission.session_id}"
            assert all(path.stat().st_size == 0 for path in raw_slots.iterdir())
            with f.runtime.hold_site() as (site, _, __):
                task = runtime_optical.read_collection_task(site, admission.task_id)
                history = runtime_optical.read_collection_history_task(site, admission.task_id)
                assert task.session_id == admission.session_id and (task.state, task.outcome) == ("FAILED", "FAILED")
                assert (history.session_id, history.device_id, history.address_id, history.role) == (
                    admission.session_id, f.ap, f.backup, "BACKUP",
                )
                assert history.fact_count is history.raw_receipt_sha256 is history.raw_locator is None
                assert task.completed_at_ns == history.observed_at_ns
                if terminal_write != "normal":
                    assert attempts == [history.observed_at_ns]

            fresh = "d" * 32
            prepared = f.private({
                "command": "prepare-runtime-collection", "operation": "fit-ap", "request_id": fresh,
                "site_id": str(f.site.site_id), "launch_id": f.launch,
                "device_id": str(f.ap), "address_id": str(f.backup),
            })
            assert prepared["status"] == "prepared"
            assert f.private({
                "command": "provide-fit-ap-credential", "request_id": fresh,
                "scope": prepared["scope"], "port": 22, "username": "fixture", "password": "test-only-secret",
            })["status"] == "accepted"
            f.host.host = "192.0.2.99" if mutation == "address" else f.host.host
            result = client.post(path + "/collect", params=params, headers=headers | {"x-netconsole-optical-request": fresh})
            assert result.status_code == 200, result.text
            row = result.json()
            assert row["status"] == "observed" and int(row["task_id"]) != admission.task_id
            assert int(row["session_id"]) != admission.session_id and row["raw_receipt_sha256"]
            assert f.calls == ["display transceiver diagnosis interface", "closed"]


@pytest.mark.parametrize("setup", ["connection_failure", "cancelled", "corrupt_relay", "missing_target_key"])
def test_single_optical_native_setup_finishes_without_raw_or_facts(ordinary, monkeypatch, request, setup):
    f = ordinary
    if setup in {"corrupt_relay", "missing_target_key"}:
        request.getfixturevalue("optical_relay")
    if setup == "corrupt_relay":
        path = f.profile_path.parent / f"site-ssh-relay-{f.site.site_id}.json"
        record = json.loads(path.read_bytes())
        record["ciphertext"] = "AA=="
        path.write_bytes(json.dumps(record, separators=(",", ":"), sort_keys=True).encode())
    if setup == "missing_target_key":
        (f.profile_path.parent / f"site-ssh-target-{f.site.site_id}-{f.ap}-{f.backup}-22.json").unlink()
    dispatch = "f" * 32
    prepared = f.private({
        "command": "prepare-runtime-collection", "operation": "fit-ap", "request_id": dispatch,
        "site_id": str(f.site.site_id), "launch_id": f.launch,
        "device_id": str(f.ap), "address_id": str(f.backup),
    })
    assert prepared["status"] == "prepared"
    assert f.private({
        "command": "provide-fit-ap-credential", "request_id": dispatch,
        "scope": prepared["scope"], "port": 22, "username": "fixture", "password": "test-only-secret",
    })["status"] == "accepted"

    @contextmanager
    def failed_setup(slot, **kwargs):
        if setup in {"corrupt_relay", "missing_target_key"}:
            kwargs["relay_provider"](kwargs["credential_provider"](slot.target))
            pytest.fail("unapproved relay record attempted a device connection")
        if setup == "cancelled":
            kwargs["stop"].set()
            raise InterruptedError("synthetic optical cancellation during SSH setup")
        raise ConnectionError("synthetic optical connection failure")
        yield  # pragma: no cover

    monkeypatch.setattr(fixed, "open_native_fit_ap_ssh_session", failed_setup)
    with open_catalog_collection_scheduler() as scheduler:
        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token="b"*32)
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        install_persistent_fit_ap_optical_route(app, view, f.launch, runtime_owner=f.coordinator, scheduler=scheduler)
        params = {"site_id": str(f.site.site_id), "requested_launch_id": f.launch,
                  "fit_ap_id": str(f.ap), "address_id": str(f.backup)}
        headers = {DESKTOP_SESSION_HEADER: "b"*32, "x-netconsole-optical-request": dispatch}
        with TestClient(app) as client:
            response = client.post("/api/v2/integer/catalog/fit-ap-optical/collect", params=params, headers=headers)
            assert response.status_code == (403 if setup in {"corrupt_relay", "missing_target_key"} else 503)

    task = f.coordinator.task_snapshot()["tasks"][0]
    expected = "CANCELLED" if setup == "cancelled" else "FAILED"
    assert task["state"] == task["outcome"] == expected
    assert task["fact_count"] is None
    assert not f.calls
    with closing(f.site._open("history")) as db:
        assert db.execute("SELECT outcome,raw_receipt_sha256,raw_locator FROM collection_history_index WHERE task_id=?",
                          (int(task["task_id"]),)).fetchone() == (expected, None, None)
    with closing(f.site._open("dynamic")) as db:
        assert db.execute("SELECT count(*) FROM fit_ap_optical_current").fetchone() == (0,)


def test_optical_owner_terminalizes_task_when_running_transition_fails(ordinary, monkeypatch):
    f = ordinary
    dispatch = "a" * 32
    prepared = f.private({
        "command": "prepare-runtime-collection", "operation": "fit-ap", "request_id": dispatch,
        "site_id": str(f.site.site_id), "launch_id": f.launch,
        "device_id": str(f.ap), "address_id": str(f.backup),
    })
    assert prepared["status"] == "prepared"
    assert f.private({
        "command": "provide-fit-ap-credential", "request_id": dispatch,
        "scope": prepared["scope"], "port": 22, "username": "fixture", "password": "test-only-secret",
    })["status"] == "accepted"
    owner = f.coordinator._prepared[dispatch].owner
    original_transition = fixed.transition_collection_task

    def fail_running_transition(site, admission, *, expected, state):
        if expected == "DISPATCH_CLAIMED" and state == "RUNNING":
            raise RuntimeError("injected optical RUNNING transition failure")
        return original_transition(site, admission, expected=expected, state=state)

    monkeypatch.setattr(fixed, "transition_collection_task", fail_running_transition)
    with pytest.raises(RuntimeError, match="injected optical RUNNING transition failure"):
        owner.run(dispatch_id=dispatch)

    task = f.coordinator.task_snapshot()["tasks"][0]
    assert task["state"] == task["outcome"] == "FAILED"
    with closing(f.site._open("history")) as db:
        assert db.execute("SELECT outcome,raw_receipt_sha256,raw_locator FROM collection_history_index WHERE task_id=?",
                          (int(task["task_id"]),)).fetchone() == ("FAILED", None, None)
    assert owner.unattended_state == "ATTEMPTED"


def test_ordinary_optical_failed_parse_retains_raw_without_masquerading_as_observed(ordinary):
    f = ordinary
    token = "c" * 32
    result = f.private({
        "command": "prepare-runtime-collection", "operation": "fit-ap", "request_id": token,
        "site_id": str(f.site.site_id), "launch_id": f.launch, "device_id": str(f.ap), "address_id": str(f.backup),
    })
    assert result["status"] == "prepared"
    scope = result["scope"]
    assert f.private({
        "command": "provide-fit-ap-credential", "request_id": token, "scope": scope | {"role": "PRIMARY"},
        "port": 22, "username": "fixture", "password": "wrong-test-secret",
    })["status"] == "failed"
    assert f.private({
        "command": "provide-fit-ap-credential", "request_id": token, "scope": scope,
        "port": 22, "username": "fixture", "password": "test-only-secret",
    })["status"] == "accepted"
    f.host.output = b"% Unrecognized command.\r\n"
    with open_catalog_collection_scheduler() as scheduler:
        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token="b"*32)
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        install_persistent_fit_ap_optical_route(app, view, f.launch, runtime_owner=f.coordinator, scheduler=scheduler)
        params = {"site_id": str(f.site.site_id), "requested_launch_id": f.launch,
                  "fit_ap_id": str(f.ap), "address_id": str(f.backup)}
        path = "/api/v2/integer/catalog/fit-ap-optical"
        headers = {DESKTOP_SESSION_HEADER: "b"*32}
        with TestClient(app) as client:
            result = client.post(path + "/collect", params=params, headers=headers | {"x-netconsole-optical-request": token})
            assert result.status_code == 200
            assert result.json()["status"] == "raw_only" and result.json()["count"] is None
            evidence = f.coordinator.read_collection_evidence(int(result.json()["task_id"]))
            assert evidence.payload == f.host.output and evidence.task.state == "RAW_ONLY"
            recovered = client.post(path + "/recover", params=params, headers=headers | {"x-netconsole-optical-request": token})
            assert recovered.status_code == 200 and recovered.json()["status"] == "drained"
            assert client.get(path, params=params, headers=headers).json()["items"] == []
    assert f.calls == ["display transceiver diagnosis interface", "closed"]
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained


def test_runtime_optical_current_read_does_not_allocate_local_binding(ordinary):
    f = ordinary
    with closing(f.site._open("static", writable=True)) as db, db:
        db.execute("DELETE FROM source_device_bindings WHERE device_id=?", (f.ap,))
        before = db.execute("SELECT * FROM source_device_bindings ORDER BY source_id,generation_id,local_device_id").fetchall()
    assert f.coordinator.read_current(fit_ap_id=f.ap, address_id=f.backup, after="", limit=40) == ([], None)
    with closing(f.site._open("static")) as db:
        assert db.execute("SELECT * FROM source_device_bindings ORDER BY source_id,generation_id,local_device_id").fetchall() == before
    assert not f.calls


def test_runtime_optical_mounted_catalog_shared_scheduler_and_exact_task_evidence(ordinary, monkeypatch):
    from netconsole.backend import v2_persistent_catalog as product
    f=ordinary
    @contextmanager
    def live_scope(enrollment, **kwargs):
        view=_ReadOnlySite(f.site.directory,f.site.site_id,Event(),domains=("static",))
        try: yield view
        finally: view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    token="synthetic-runtime-optical-session-token"
    scope={"site_id":str(f.site.site_id),"launch_id":f.launch}
    query={"site_id":str(f.site.site_id),"requested_launch_id":f.launch}
    params={**query,"fit_ap_id":str(f.ap),"address_id":str(f.backup)}
    headers={DESKTOP_SESSION_HEADER:token}
    dispatch="f"*32
    with product.open_v2_persistent_catalog(f.runtime.enrollment,session_token=token,launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment,runtime_admission=f.runtime,
        runtime_finite_owners={"FIT_AP_OPTICAL":f.coordinator}) as app:
        client=TestClient(app)
        status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
        assert status["owners"]["fit_ap_optical"]["configured"] is True
        prepared=f.private({"command":"prepare-runtime-collection","operation":"fit-ap","request_id":dispatch,
            "site_id":scope["site_id"],"launch_id":f.launch,"device_id":str(f.ap),"address_id":str(f.backup)})
        assert prepared["status"]=="prepared"
        assert f.private({"command":"provide-fit-ap-credential","request_id":dispatch,"scope":prepared["scope"],
            "port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
        result=client.post("/api/v2/integer/catalog/fit-ap-optical/collect",params=params,
            headers={**headers,"x-netconsole-optical-request":dispatch})
        assert result.status_code==200 and result.json()["status"]=="observed"
        task_id=str(result.json()["task_id"])
        proof = f.coordinator.read_collection_evidence(int(task_id))
        child_evidence = f.coordinator.read_parent_child(int(task_id), proof.task.session_id)
        assert (child_evidence.task_id, child_evidence.session_id, child_evidence.operation,
                child_evidence.device_id, child_evidence.address_id, child_evidence.outcome) == (
            proof.task.task_id, proof.task.session_id, "FIT_AP_OPTICAL", f.ap, f.backup, "OBSERVED",
        )
        assert {item["kind"] for item in child_evidence.receipt_refs} == {"raw_payload", "raw_receipt"}
        retained = f.coordinator._prepared.copy()
        f.coordinator._prepared.clear()
        try:
            assert f.coordinator.read_parent_child(int(task_id), proof.task.session_id) == child_evidence
            with closing(f.site._open("tasks", writable=True)) as db, db:
                db.execute("UPDATE collection_admissions SET fact_count=fact_count+1 WHERE task_id=?", (int(task_id),))
            with pytest.raises(PermissionError, match="Tasks and History"):
                f.coordinator.read_parent_child(int(task_id), proof.task.session_id)
            with closing(f.site._open("tasks", writable=True)) as db, db:
                db.execute("UPDATE collection_admissions SET fact_count=fact_count-1 WHERE task_id=?", (int(task_id),))
                db.execute("UPDATE tasks SET state='FAILED' WHERE task_id=?", (int(task_id),))
            with pytest.raises(ValueError, match="terminal state differs from its persisted outcome"):
                f.coordinator.read_parent_child(int(task_id), proof.task.session_id)
            with closing(f.site._open("tasks", writable=True)) as db, db:
                db.execute("UPDATE tasks SET state='COMPLETED' WHERE task_id=?", (int(task_id),))
        finally:
            f.coordinator._prepared.update(retained)
        snapshot=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()
        assert snapshot["other_runs"][0]["owner"]=="fit_ap_optical"
        assert snapshot["other_runs"][0]["tasks"][0]["operation"]=="FIT_AP_OPTICAL"
        assert str(snapshot["other_runs"][0]["tasks"][0]["task_id"])==task_id
        exact=client.get(f"/api/v2/integer/collection-tasks/{task_id}",params=query,headers=headers)
        assert exact.status_code==200 and exact.json()["state"]=="COMPLETED"
        history=client.get("/api/v2/integer/collection-history",params={**query,"operation":"FIT_AP_OPTICAL",
            "device_id":str(f.ap),"address_id":str(f.backup)},headers=headers)
        assert history.status_code==200 and str(history.json()["items"][0]["task_id"])==task_id
        exact_role=client.get("/api/v2/integer/collection-history",params={**query,"operation":"FIT_AP_OPTICAL",
            "device_id":str(f.ap),"address_id":str(f.backup),"role":"BACKUP"},headers=headers)
        other_role=client.get("/api/v2/integer/collection-history",params={**query,"operation":"FIT_AP_OPTICAL",
            "device_id":str(f.ap),"address_id":str(f.backup),"role":"PRIMARY"},headers=headers)
        assert exact_role.status_code==200 and str(exact_role.json()["items"][0]["task_id"])==task_id
        assert other_role.status_code==200 and other_role.json()["items"]==[]
        raw=client.get(f"/api/v2/integer/collection-history/{task_id}/raw",params=query,headers=headers)
        assert raw.status_code==200 and raw.content==f.payload
        from openpyxl import load_workbook
        from io import BytesIO
        trackside="/api/v2/integer/catalog/trackside-ap"
        page=client.get(trackside,params=query,headers=headers)
        assert page.status_code==200,page.text
        assert page.json()["facts_status"]=="available"
        selected=next(row for row in page.json()["items"] if str(row["fit_ap_id"])==str(f.ap))
        assert selected["ap_rx_power"]==-7.55 and selected["ap_optical_state"]=="observed"
        report_query=query|{"mode":"selected","selected_ids":str(f.ap)}
        report=client.get(trackside+"/export",params=report_query,headers=headers)
        assert report.status_code==200,report.text[:100]
        workbook=load_workbook(BytesIO(report.content),read_only=True)
        rows=list(workbook["轨旁AP业务"].values)
        assert len(rows)==2 and rows[1][10]==-7.55
        evidence=list(workbook["观测证据"].values)
        assert evidence[1][1]==str(f.ap) and evidence[1][7]==selected["ap_optical_observed_at_ns"]
        workbook.close()
        filter_query=query|{"mode":"filtered","ap_name":selected["ap_name"]}
        filtered=client.get(trackside+"/export",params=filter_query,headers=headers)
        assert filtered.status_code==200,filtered.text[:100]
        filter_book=load_workbook(BytesIO(filtered.content),read_only=True)
        assert all(selected["ap_name"].casefold() in row[6].casefold() for row in list(filter_book["轨旁AP业务"].values)[1:])
        filter_book.close()
        assert client.get(trackside+"/export",params=report_query|{"selected_ids":str(f.ap)+",99999"},headers=headers).status_code==409
        assert client.get(trackside+"/export",params=report_query|{"station":"unexpected"},headers=headers).status_code==400
        with f.runtime.hold_site():
            refusal=client.get(trackside+"/export",params=report_query,headers=headers)
            assert refusal.status_code==409
            assert not f.runtime.collector_guard_drained
        stop=client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers)
        assert stop.status_code==200 and stop.json()["owners"]["fit_ap_optical"]["drain"]=="DRAINED"
    assert f.coordinator.shutdown_drained


@pytest.mark.parametrize("use_relay", [False, True])
def test_native_optical_group_private_saved_credentials_actual_scheduler_and_raw(ordinary, monkeypatch, tmp_path, request, use_relay):
    relay = request.getfixturevalue("optical_relay") if use_relay else None
    import sqlite3
    from threading import current_thread
    from time import sleep, monotonic
    from test_v2_config_read_runtime_origin import _upgrade_diagnostic
    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.backend import v2_product_ssh_credentials as credentials
    from netconsole.backend.v2_product_optical_batch import optical_batch_private_command
    from netconsole.core.v2_collection_resources import Pressure, ResourceAction
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task, read_collection_task
    f=ordinary
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog
    with f.runtime.hold_site() as (scope,_,__):
        original = IntegerCatalog(scope).get_device(f.ap)
        selected = next(a for a in original.addresses.items if a.address_id == f.backup)
    second=f.site.register_device("TEST second optical",kind="fit_ap")
    f.site.enroll_fit_ap(second,original.controller_id)
    second_address=f.site.register_management_address(second,"PRIMARY","192.0.2.190")
    second_route = None
    if relay is not None:
        from dataclasses import replace
        from netconsole.backend.v2_product_site_ssh_relay import ProductSiteSshRelayStore
        from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target

        relay_store = ProductSiteSshRelayStore(f.runtime._selection, f.runtime.static_receipt)
        with f.runtime.hold_site() as (native, _, __):
            second_target = preview_runtime_target(native, second, second_address)
            second_route = replace(relay, target=replace(relay.target, address=second_target.address))
            relay_store.save_target(native.site_id, second_target, second_route.target)
    targets=[{"device_id":str(f.ap),"address_id":str(f.backup),"ac_id":str(original.controller_id),
              "role":selected.role,"address":selected.address},
             {"device_id":str(second),"address_id":str(second_address),"ac_id":str(original.controller_id),
              "role":"PRIMARY","address":"192.0.2.190"}]
    monkeypatch.setattr(credentials,"_protected_profile",profile._protected_profile)
    monkeypatch.setattr(credentials,"_write_marker_handle",lambda handle,data:handle.write_bytes(data))
    vault={}
    def protect(raw,entropy):
        token=sha256(raw+entropy).digest();vault[(token,entropy)]=raw;return token
    monkeypatch.setattr(credentials,"protect_windows_data",protect)
    monkeypatch.setattr(credentials,"unprotect_windows_data",lambda cipher,entropy:vault[(cipher,entropy)])
    store=credentials.ProductSshCredentialStore(f.runtime)
    config=credentials.SshConfiguration(22,"synthetic-user","synthetic-secret")
    store.save(f.ap,f.backup,config)
    original_open=fixed.open_native_fit_ap_ssh_session
    @contextmanager
    def open_current(slot,**kwargs):
        f.host.host=slot.target.approved_address
        with original_open(slot,**kwargs) as session: yield session
    monkeypatch.setattr(fixed,"open_native_fit_ap_ssh_session",open_current)
    @contextmanager
    def live_scope(enrollment, **kwargs):
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    with product.open_v2_persistent_catalog(
        f.runtime.enrollment, session_token="b" * 32, launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment, runtime_admission=f.runtime,
        runtime_finite_owners={"FIT_AP_OPTICAL": f.coordinator},
    ) as app:
        scope={"site_id":str(f.site.site_id),"requested_launch_id":f.launch}
        headers={DESKTOP_SESSION_HEADER:"b"*32}
        path="/api/v2/integer/catalog/fit-ap-optical/batch/status"
        def start(request_id):
            out=StringIO()
            command={"command":"start-fit-ap-batch","request_id":request_id,"site_id":scope["site_id"],
                     "launch_id":f.launch,"targets":targets}
            assert optical_batch_private_command(command,coordinator=f.coordinator,site_id=f.site.site_id,
                launch_id=f.launch,running=lambda:True,output=out)
            assert not command and "synthetic" not in out.getvalue()
            return json.loads(out.getvalue())["status"]
        def wait(client):
            deadline=monotonic()+15
            while monotonic() < deadline:
                value=client.get(path,params=scope,headers=headers).json()
                if value["status"] not in ("running","preflight"):
                    return value
                sleep(.01)
            pytest.fail("optical batch not drained")

        scheduler = f.coordinator.batch.scheduler
        hold = Pressure(ResourceAction.HOLD_NEW_CAPTURE, ("CONNECTION_LIMIT",))
        normal = Pressure(ResourceAction.NORMAL, ())

        def waiting_row(client, index):
            deadline = monotonic() + 5
            while monotonic() < deadline:
                rows = client.get(path, params=scope, headers=headers).json()["items"]
                usage = scheduler.budget_snapshot()
                if rows[index]["state"] == "queued" and rows[index]["task_id"] and (
                    usage["dispatched_slots"] == usage["pending_tickets"] == usage["reserved_raw_bytes"] == 0
                ):
                    return rows[index]
                sleep(.01)
            pytest.fail("optical target did not wait outside the finite scheduler")

        with TestClient(app) as client:
            assert client.get(path,params=scope).status_code==401
            assert client.get(path,params=scope|{"summary":"1"},headers=headers).json()=={
                "site_id":scope["site_id"],"launch_id":f.launch,"batch_id":None,"status":"idle"}
            assert client.get(path,params=scope|{"summary":"0"},headers=headers).status_code==400
            assert start("d"*32)=="accepted"
            rejected=wait(client)
            assert rejected["status"]=="partial" and [r["state"] for r in rejected["items"]]==["not_submitted","blocked"]
            assert not f.calls
            store.save(second,second_address,config)
            assert start("d"*32)=="failed"
            prelaunch, released = Event(), Event()

            def hold_at_prelaunch():
                if released.is_set():
                    return normal
                if current_thread().name.startswith("v2-collection-"):
                    prelaunch.set()
                return hold if prelaunch.is_set() else normal

            with monkeypatch.context() as patch:
                patch.setattr(scheduler, "_resource_probe", hold_at_prelaunch)
                assert start("e" * 32) == "accepted"
                assert prelaunch.wait(5)
                waiting = waiting_row(client, 0)
                assert not f.calls
                # The second target shares the controller and has not been prepared.
                assert f.coordinator.batch.snapshot()["items"][1]["task_id"] is None
                task_id = int(waiting["task_id"])
                dispatch = next(iter(f.coordinator._prepared))
                target = {"fit_ap_id": waiting["device_id"], "address_id": waiting["address_id"]}
                recovery = client.post(path.removesuffix("/batch/status") + "/recover", params=scope | target,
                                       headers=headers | {"x-netconsole-optical-request": dispatch})
                assert recovery.status_code == 200 and recovery.json()["status"] == "unconfirmed"
                recovery = f.private({"command": "recover-fit-ap-preparation", "operation": "fit-ap",
                                      "request_id": "7" * 32, "site_id": scope["site_id"], "launch_id": f.launch,
                                      "device_id": target["fit_ap_id"], "address_id": target["address_id"],
                                      "dispatch_id": dispatch})
                assert recovery["status"] == "unconfirmed"
                with f.runtime.hold_site() as (native, _, __):
                    task = read_collection_task(native, task_id)
                    assert (task.session_id, task.state, task.outcome) == (int(waiting["session_id"]), "ADMITTED", None)
                    assert read_collection_history_task(native, task_id) is None
                    with closing(native._open("dynamic")) as dynamic:
                        assert dynamic.execute("SELECT count(*) FROM fit_ap_optical_current").fetchone() == (0,)
                raw_files = (f.site.directory / "raw").rglob("*")
                assert all(file.stat().st_size == 0 for file in raw_files if file.is_file())
                released.set()
                result = wait(client)
            assert result["status"]=="completed",result
            assert [r["state"] for r in result["items"]]==["observed","observed"]
            first = result["items"][0]
            assert (first["task_id"], first["session_id"]) == (waiting["task_id"], waiting["session_id"])
            assert client.get(path, params=scope | {"task_id": first["task_id"], "session_id": first["session_id"]},
                              headers=headers).status_code == 404
            assert f.calls==["display transceiver diagnosis interface","closed"]*2
            assert f.relay_routes == [relay, second_route]
            for row in result["items"]:
                evidence=f.coordinator.read_collection_evidence(int(row["task_id"]))
                assert evidence.payload==f.payload
                assert evidence.item.device_id==int(row["device_id"]) and evidence.item.role==row["role"]
                assert evidence.item.raw_receipt_sha256==row["raw_receipt_sha256"]
            with monkeypatch.context() as patch:
                patch.setattr(scheduler, "_resource_probe", lambda: hold)
                assert start("a" * 32) == "accepted"
                waiting = waiting_row(client, 0)
                cancel_scope = {"site_id": scope["site_id"], "launch_id": f.launch, "operation": "FIT_AP_OPTICAL",
                                "session_id": waiting["session_id"]}
                cancel_path = f'/api/v2/integer/unattended/tasks/{waiting["task_id"]}/cancel'
                assert client.post(cancel_path, params=cancel_scope | {"session_id": "1000"}, headers=headers).status_code == 403
                cancelled = client.post(cancel_path, params=cancel_scope, headers=headers)
                assert cancelled.status_code in (200, 202) and cancelled.json()["state"] == "CANCELLED", cancelled.text
                next_target = waiting_row(client, 1)
                drained = client.post(cancel_path, params=cancel_scope, headers=headers)
                assert drained.status_code == 200 and drained.json()["drain"] == "DRAINED", drained.text
                stop = client.post(path.replace("/status", "/stop"), params=scope | {"batch_id": "a" * 32}, headers=headers)
                assert stop.status_code == 200, stop.text
                stopped = wait(client)
            assert stopped["status"] == "cancelled"
            for row, retained in zip(stopped["items"], (waiting, next_target), strict=True):
                assert (row["task_id"], row["session_id"], row["state"]) == (retained["task_id"], retained["session_id"], "cancelled")
                with f.runtime.hold_site() as (native, _, __):
                    history = read_collection_history_task(native, int(retained["task_id"]))
                assert history.outcome == "CANCELLED" and history.raw_receipt_sha256 is None
            pressure_cases = (
                ("b" * 32, Pressure(ResourceAction.HOLD_NEW_CAPTURE, ("CONNECTION_LIMIT", "DURABLE_BACKLOG_LIMIT"))),
                ("8" * 32, Pressure(ResourceAction.STOP_CAPTURE, ("DISK_RESERVE",))),
            )
            for request_id, pressure in pressure_cases:
                with monkeypatch.context() as patch:
                    patch.setattr(scheduler, "_resource_probe", lambda pressure=pressure: pressure)
                    assert start(request_id) == "accepted"
                    rejected = wait(client)
                assert [row["state"] for row in rejected["items"]] == ["not_submitted", "not_submitted"]
                with f.runtime.hold_site() as (native, _, __):
                    for row in rejected["items"]:
                        task = read_collection_task(native, int(row["task_id"]))
                        history = read_collection_history_task(native, task.task_id)
                        assert (task.session_id, task.state, task.outcome) == (int(row["session_id"]), "FAILED", "FAILED")
                        assert (history.outcome, history.raw_receipt_sha256, history.raw_locator) == ("FAILED", None, None)
            for row in result["items"]:
                evidence = f.coordinator.read_batch_evidence(next(
                    dispatch for dispatch, item in f.coordinator._prepared.items()
                    if item.owner.last_task_id == int(row["task_id"])
                ))
                assert evidence.payload == f.payload
                assert evidence.item.raw_receipt_sha256 == row["raw_receipt_sha256"]
            assert f.calls==["display transceiver diagnosis interface","closed"]*2
            # The user may stop after exact Task admission but before the
            # saved credential is supplied. Read the terminal state *after*
            # the owner closes, not the earlier ADMITTED snapshot.
            resolved,unlock=Event(),Event()
            original_resolve=credentials.ProductSshCredentialStore.resolve
            def delayed_resolve(self,device_id,address_id,**kwargs):
                if device_id==f.ap:
                    resolved.set()
                    assert unlock.wait(5)
                return original_resolve(self,device_id,address_id,**kwargs)
            monkeypatch.setattr(credentials.ProductSshCredentialStore,"resolve",delayed_resolve)
            assert start("c"*32)=="accepted"
            try:
                assert resolved.wait(5)
                response=client.post(path.replace("/status","/stop"),params=scope|{"batch_id":"c"*32},headers=headers)
                assert response.status_code==200,response.text
            finally:unlock.set()
            before_capture=wait(client)
            assert before_capture["status"]=="cancelled"
            assert [row["state"] for row in before_capture["items"]]==["cancelled","not_submitted"],before_capture
            with f.runtime.hold_site() as (native,_,__):
                task=read_collection_task(native,int(before_capture["items"][0]["task_id"]))
                assert task.state=="CANCELLED" and task.outcome=="CANCELLED"
            assert f.calls==["display transceiver diagnosis interface","closed"]*2
            monkeypatch.setattr(credentials.ProductSshCredentialStore,"resolve",original_resolve)
            # Running stop is a private owner signal, never a successful
            # cancellation fabricated from a completed HTTP response.
            entered, release = Event(),Event()
            original_send=f.host.send_command_timing
            def delayed(command,**kwargs):
                entered.set()
                assert release.wait(5)
                return original_send(command,**kwargs)
            monkeypatch.setattr(f.host,"send_command_timing",delayed)
            assert start("f"*32)=="accepted"
            assert entered.wait(5)
            try:
                stop_path=path.replace("/status","/stop")
                assert client.post(stop_path,params=scope|{"batch_id":"e"*32},headers=headers).status_code==409
                stopped=client.post(stop_path,params=scope|{"batch_id":"f"*32},headers=headers)
                assert stopped.status_code==200
                assert stopped.json()["status"]=="running"
            finally:
                release.set()
            terminal=wait(client)
            assert terminal["status"] in ("cancelled","drain_unconfirmed"),terminal
            assert terminal["items"][1]["state"]=="not_submitted"
            assert f.calls==["display transceiver diagnosis interface","closed"]*3
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained

    backup = tmp_path / "post-optical-batch-schema-backup"
    _upgrade_diagnostic(f.site, backup)
    expected = [(int(row["task_id"]), int(row["session_id"]), int(row["ac_id"])) for row in result["items"]]
    args = (f.launch, result["batch_id"])
    query = """SELECT task_id,session_id,ac_id FROM fit_ap_optical_batch_origins
               WHERE launch_id=? AND batch_id=? ORDER BY position"""
    with closing(sqlite3.connect(backup / "tasks.sqlite3")) as db:
        assert db.execute(query, args).fetchall() == expected
    with closing(f.site._open("tasks")) as db:
        assert db.execute(query, args).fetchall() == expected

    fresh = admission_module.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "9" * 32)
    budget = ResourceBudget()
    cold = ProductRuntimeOpticalCoordinator(fresh, "FIT_AP_OPTICAL", budget=budget,
                                            sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    cold_scope = scope | {"requested_launch_id": fresh.launch_id}
    previous = cold_scope | {"batch_launch_id": f.launch, "batch_id": result["batch_id"]}
    with product.open_v2_persistent_catalog(
        fresh.enrollment, session_token="b" * 32, launch_id=fresh.launch_id,
        live_static_enrollment=fresh.live_static_enrollment, runtime_admission=fresh,
        runtime_finite_owners={"FIT_AP_OPTICAL": cold},
    ) as app, TestClient(app) as client:
        assert client.get(path, params=previous).status_code == 401
        assert client.get(path, params=previous | scope, headers=headers).status_code == 409
        assert client.get(path, params=cold_scope, headers=headers).json()["status"] == "idle"
        assert client.get(path, params=previous | {"summary": "1"}, headers=headers).status_code == 400
        assert client.get(path, params=previous | {"batch_launch_id": fresh.launch_id}, headers=headers).status_code == 400
        assert client.get(path, params=previous | {"batch_launch_id": "0" * 32}, headers=headers).status_code == 404
        assert client.get(path, params=previous | {"batch_id": "d" * 32}, headers=headers).status_code == 404
        replay = client.get(path, params=previous, headers=headers)
        assert replay.status_code == 200 and replay.headers["cache-control"] == "no-store", replay.text
        assert replay.json() == result | {
            "launch_id": fresh.launch_id, "batch_launch_id": f.launch, "selected_count": len(targets),
            "items": [item | {"name": None} for item in result["items"]],
        }
        old_stop = client.post(path.replace("/status", "/stop"),
                               params=cold_scope | {"batch_id": result["batch_id"]}, headers=headers)
        assert old_stop.status_code == 409
        incomplete = client.get(path, params=previous | {"batch_id": before_capture["batch_id"]}, headers=headers)
        assert incomplete.status_code == 200, incomplete.text
        assert (incomplete.json()["selected_count"], incomplete.json()["status"]) == (2, "partial")
        cancelled = before_capture["items"][0]
        assert incomplete.json()["items"] == [cancelled | {
            "name": None, "reason": None, "task_id": str(cancelled["task_id"]),
            "session_id": str(cancelled["session_id"]),
        }]
        history = client.get("/api/v2/integer/tasks/history", params=cold_scope | {"operation": "FIT_AP_OPTICAL"}, headers=headers)
        assert history.status_code == 200, history.text
        for row in result["items"]:
            stored = next(item for item in history.json()["items"] if str(item["task_id"]) == row["task_id"])
            assert str(stored["session_id"]) == row["session_id"]
            by_task = cold_scope | {"task_id": stored["task_id"], "session_id": stored["session_id"]}
            discovered = client.get(path, params=by_task, headers=headers)
            assert discovered.status_code == 200 and discovered.json() == replay.json(), discovered.text
            assert client.get(path, params=by_task).status_code == 401
            assert client.get(path, params=by_task | {"requested_launch_id": f.launch}, headers=headers).status_code == 409
            assert client.get(path, params=by_task | {"session_id": int(stored["session_id"]) + 1}, headers=headers).status_code == 404
            assert client.get(path, params=by_task | {"task_id": "0" + str(stored["task_id"])}, headers=headers).status_code == 400
            assert client.get(path, params=by_task | {"batch_id": result["batch_id"]}, headers=headers).status_code == 400
            assert client.get(path, params=cold_scope | {"task_id": stored["task_id"]}, headers=headers).status_code == 400
            raw = client.get(
                f'/api/v2/integer/catalog/fit-ap-optical/local-history/{row["task_id"]}/raw', params=cold_scope | {
                    "fit_ap_id": row["device_id"], "address_id": row["address_id"], "ac_id": row["ac_id"],
                    "session_id": row["session_id"], "receipt_sha256": row["raw_receipt_sha256"],
                }, headers=headers,
            )
            assert raw.status_code == 200 and raw.content == f.payload, raw.text
        with closing(f.site._open("tasks", writable=True)) as db, db:
            db.execute("UPDATE fit_ap_optical_batch_origins SET ac_id=? WHERE task_id=?", (999, expected[0][0]))
        assert client.get(path, params=previous, headers=headers).status_code == 503
        assert client.get(path, params=by_task, headers=headers).status_code == 503
        assert f.calls == ["display transceiver diagnosis interface", "closed"] * 3

def test_optical_batch_origin_insert_failure_rolls_back_exact_admission(ordinary, monkeypatch):
    import sqlite3
    from netconsole.repositories import v2_persistent_collection_tasks as tasks
    from netconsole.repositories.v2_finite_batch_origins import FiniteBatchOrigin
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog

    f = ordinary
    with f.runtime.hold_site() as (site, _, __):
        device = IntegerCatalog(site).get_device(f.ap)
        address = next(item for item in device.addresses.items if item.address_id == f.backup)
    transaction = tasks._tasks_transaction

    @contextmanager
    def reject_origin(site):
        with transaction(site) as db:
            db.set_authorizer(lambda action, table, *_: sqlite3.SQLITE_DENY
                              if action == sqlite3.SQLITE_INSERT and table == "fit_ap_optical_batch_origins"
                              else sqlite3.SQLITE_OK)
            yield db

    with monkeypatch.context() as patch:
        patch.setattr(tasks, "_tasks_transaction", reject_origin)
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            f.coordinator._make_owner(
                f.ap, f.backup, expected_scope=(device.controller_id, address.role, address.address),
                ordinary_origin=FiniteBatchOrigin("d" * 32, 1, 1),
            )
    with f.runtime.hold_site() as (site, _, __), closing(site._open("tasks")) as db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM collection_admissions").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone() == (0,)
        assert db.execute("SELECT 1 FROM sqlite_schema WHERE name='fit_ap_optical_batch_origins'").fetchone() is None
    assert not f.calls


def test_optical_batch_stop_does_not_return_or_cancel_a_successor(ordinary, monkeypatch):
    from time import monotonic, sleep

    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.backend.v2_product_optical_batch import parse_targets
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog

    f = ordinary
    with f.runtime.hold_site() as (site, _, __):
        original = IntegerCatalog(site).get_device(f.ap)
        backup = next(address for address in original.addresses.items if address.address_id == f.backup)
    successor_device = f.site.register_device("Successor FIT-AP", kind="fit_ap")
    f.site.enroll_fit_ap(successor_device, original.controller_id)
    successor_address = f.site.register_management_address(successor_device, "PRIMARY", "192.0.2.190")
    first_targets = parse_targets([{
        "device_id": str(f.ap), "address_id": str(f.backup), "ac_id": str(original.controller_id),
        "role": backup.role, "address": backup.address,
    }])
    successor_targets = parse_targets([{
        "device_id": str(successor_device), "address_id": str(successor_address), "ac_id": str(original.controller_id),
        "role": "PRIMARY", "address": "192.0.2.190",
    }])

    @contextmanager
    def live_scope(enrollment, **kwargs):
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    first_id, successor_id = "c" * 32, "d" * 32
    token = "b" * 32
    with product.open_v2_persistent_catalog(
        f.runtime.enrollment, session_token=token, launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment, runtime_admission=f.runtime,
        runtime_finite_owners={"FIT_AP_OPTICAL": f.coordinator},
    ) as app, TestClient(app) as client:
        batch = f.coordinator.batch

        def wait_for_finish():
            deadline = monotonic() + 5
            while batch.busy and monotonic() < deadline:
                sleep(.01)
            assert not batch.busy

        def stop_first_batch():
            return client.post(
                "/api/v2/integer/catalog/fit-ap-optical/batch/stop",
                params={"site_id": str(f.site.site_id), "requested_launch_id": f.launch, "batch_id": first_id},
                headers={DESKTOP_SESSION_HEADER: token},
            )

        f.coordinator.start_batch(first_id, first_targets)
        wait_for_finish()
        first_stop, repeated_stop = stop_first_batch(), stop_first_batch()
        assert first_stop.status_code == repeated_stop.status_code == 200
        assert first_stop.json() == repeated_stop.json()
        assert repeated_stop.json()["batch_id"] == first_id

        entered, release = Event(), Event()
        recover, credential_key = batch.recover, batch._credential_key

        def hold_successor_preflight(store, selected):
            if selected == successor_targets[0]:
                entered.set()
                assert release.wait(10), "successor preflight was not released"
            return credential_key(store, selected)

        def start_successor_after_recover(group=None):
            drained = recover(group)
            if group == first_id:
                assert drained
                f.coordinator.start_batch(successor_id, successor_targets)
                assert entered.wait(5), "successor preflight did not start"
            return drained

        try:
            with monkeypatch.context() as patch:
                patch.setattr(batch, "_credential_key", hold_successor_preflight)
                patch.setattr(batch, "recover", start_successor_after_recover)
                raced_stop = stop_first_batch()
            for response in (raced_stop, stop_first_batch()):
                assert response.status_code == 409, response.text
                assert response.headers["cache-control"] == "no-store"
            assert not batch._stop.is_set()
            assert batch.snapshot(summary=True) == {"batch_id": successor_id, "status": "preflight"}
        finally:
            release.set()
            wait_for_finish()
    assert not f.calls


def test_optical_batch_private_line_limit_does_not_expand_other_commands():
    from netconsole.backend.v2_persistent_catalog_child import _read_control
    from netconsole.backend.v2_product_optical_batch import parse_targets
    targets=[{"device_id":str(i+1),"address_id":str(i+1),"ac_id":"2","role":"PRIMARY","address":"192.0.2.1"} for i in range(1000)]
    line=json.dumps({"command":"start-fit-ap-batch","targets":targets},separators=(",",":"))+"\n"
    assert 8192<len(line)<256*1024
    assert len(parse_targets(_read_control(StringIO(line))["targets"]))==1000
    with pytest.raises(ValueError):
        _read_control(StringIO(line.replace("start-fit-ap-batch","other-command")))
    with pytest.raises(ValueError):
        _read_control(StringIO('{"command":"start-fit-ap-batch","junk":"' + "x"*262144 + '"}\n'))


@pytest.mark.parametrize("stopping",[False,True,"individual","failure-during-stop"])
def test_independent_ac_optical_group_two_actual_workers_and_same_ac_exclusive(ordinary, monkeypatch, stopping):
    from time import monotonic,sleep
    from threading import Lock
    from netconsole.backend import v2_product_ssh_credentials as credentials
    from netconsole.backend.v2_product_optical_batch import optical_batch_private_command
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
    f=ordinary
    with f.runtime.hold_site() as (site,_,__):
        original=IntegerCatalog(site).get_device(f.ap)
        address=next(a for a in original.addresses.items if a.address_id==f.backup)
    ac2=f.site.register_device("TEST independent AC",kind="ac")
    f.site.register_management_address(ac2,"PRIMARY","192.0.2.191")
    ap2=f.site.register_device("TEST independent AP",kind="fit_ap")
    f.site.enroll_fit_ap(ap2,ac2)
    addr2=f.site.register_management_address(ap2,"PRIMARY","192.0.2.192")
    same=f.site.register_device("TEST same AC AP",kind="fit_ap")
    f.site.enroll_fit_ap(same,original.controller_id)
    addr3=f.site.register_management_address(same,"PRIMARY","192.0.2.193")
    targets=[{"device_id":str(f.ap),"address_id":str(f.backup),"ac_id":str(original.controller_id),"role":address.role,"address":address.address},
             {"device_id":str(same),"address_id":str(addr3),"ac_id":str(original.controller_id),"role":"PRIMARY","address":"192.0.2.193"},
             {"device_id":str(ap2),"address_id":str(addr2),"ac_id":str(ac2),"role":"PRIMARY","address":"192.0.2.192"}]
    monkeypatch.setattr(credentials,"_protected_profile",profile._protected_profile)
    monkeypatch.setattr(credentials,"_write_marker_handle",lambda handle,data:handle.write_bytes(data))
    vault={}
    def protect(raw,entropy):
        token=sha256(raw+entropy).digest();vault[(token,entropy)]=raw;return token
    monkeypatch.setattr(credentials,"protect_windows_data",protect)
    monkeypatch.setattr(credentials,"unprotect_windows_data",lambda cipher,entropy:vault[(cipher,entropy)])
    store=credentials.ProductSshCredentialStore(f.runtime)
    for item in targets:
        store.save(int(item["device_id"]),int(item["address_id"]),credentials.SshConfiguration(22,"fixture","synthetic-secret"))
    release,both=Event(),Event()
    active=set()
    started=[]
    closed=[]
    counts=[]
    lock=Lock()
    @contextmanager
    def open_parallel(slot,*,credential_provider,**kwargs):
        credential=credential_provider(slot.target)
        assert credential.target==slot.target
        device=slot.capture.target.fit_ap_id
        ac=slot.capture.target.ac_id
        class Session:
            host=slot.target.approved_address
            def send_command_timing(self,command,**kw):
                assert command=="display transceiver diagnosis interface"
                with lock:
                    assert ac not in active
                    active.add(ac);started.append(device);counts.append(len(active))
                    if len(active)==2: both.set()
                try:
                    assert release.wait(10),"native independent groups did not overlap"
                    if stopping=="failure-during-stop" and device==f.ap:
                        raise ConnectionError("controlled SSH receive failure")
                    return f.payload.decode()
                finally:
                    with lock:active.remove(ac)
        try:
            yield Session()
        finally:
            with lock:closed.append(device)
    monkeypatch.setattr(fixed,"open_native_fit_ap_ssh_session",open_parallel)
    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        app=FastAPI();app.add_middleware(DesktopSessionMiddleware,token="b"*32)
        view=_ReadOnlySite(f.site.directory,f.site.site_id,Event(),domains=("static",))
        install_persistent_fit_ap_optical_route(app,view,f.launch,runtime_owner=f.coordinator,scheduler=scheduler)
        query={"site_id":str(f.site.site_id),"requested_launch_id":f.launch}
        headers={DESKTOP_SESSION_HEADER:"b"*32}
        path="/api/v2/integer/catalog/fit-ap-optical/batch/status"
        out=StringIO()
        msg={"command":"start-fit-ap-batch","site_id":query["site_id"],"launch_id":f.launch,"request_id":"d"*32,"targets":targets}
        assert optical_batch_private_command(msg,coordinator=f.coordinator,site_id=f.site.site_id,
                  launch_id=f.launch,running=lambda:True,output=out)
        assert json.loads(out.getvalue())["status"]=="accepted"
        with TestClient(app) as client:
            try:
                assert both.wait(8),client.get(path,params=query,headers=headers).json()
                assert set(started)=={f.ap,ap2} and same not in started
                assert f.runtime.pins.reservation.runtime_guard._references>=2
                # The actual short gate is free while both native command
                # responses are blocked. No SQLite lock is held across capture.
                gate=f.runtime.pins.reservation.runtime_guard.transaction_gate
                assert gate.acquire(timeout=1)
                gate.release()
                if stopping=="individual":
                    row=next(item for item in f.coordinator._prepared.values() if item.device_id==f.ap)
                    admitted=row.owner._runtime_binding.admission
                    controls=f.coordinator.control_tasks(scheduler)
                    assert len([task for task in controls if task["state"]=="RUNNING"])==2
                    with pytest.raises(PermissionError):f.coordinator.cancel_exact_task(scheduler,admitted.task_id,99999)
                    result=f.coordinator.cancel_exact_task(scheduler,admitted.task_id,admitted.session_id)
                    assert result["drain"]=="DRAIN_PENDING" and row.owner._stop.is_set()
                    assert all(not item.owner._stop.is_set() for item in f.coordinator._prepared.values() if item.device_id!=f.ap)
                elif stopping:
                    assert client.post(path.replace("/status","/stop"),params=query|{"batch_id":"d"*32},headers=headers).status_code==200
            finally:
                release.set()
            deadline=monotonic()+15
            while monotonic()<deadline:
                result=client.get(path,params=query,headers=headers).json()
                if result["status"] not in ("preflight","running"):break
                sleep(.01)
            else:pytest.fail("native group drain not confirmed")
        assert max(counts)==2
        assert set(closed)==set(started)
        assert f.runtime.collector_guard_drained
        if stopping=="individual":
            assert result["status"]=="partial",result
            assert set(started)=={f.ap,ap2,same}
            assert [row["state"] for row in result["items"]]==["raw_only","observed","observed"]
            with f.runtime.hold_site() as (site,_,__):
                item,payload,_=read_collection_raw_evidence(site,int(result["items"][0]["task_id"]))
                assert payload==f.payload and item.outcome=="RAW_ONLY"
        elif stopping=="failure-during-stop":
            # Stopping a group does not rewrite an actual failed device read.
            # Its independent sibling has durable Raw and is not mislabeled.
            assert same not in started and result["status"]=="cancelled"
            assert [row["state"] for row in result["items"]]==["failed","not_submitted","raw_only"],result
            from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task, read_collection_history_task
            with f.runtime.hold_site() as (site,_,__):
                failed=read_collection_task(site,int(result["items"][0]["task_id"]))
                assert failed.state=="FAILED" and failed.outcome=="FAILED"
                index=read_collection_history_task(site,failed.task_id)
                assert index is None or index.raw_receipt_sha256 is None
                sibling,payload,_=read_collection_raw_evidence(site,int(result["items"][2]["task_id"]))
                assert sibling.outcome=="RAW_ONLY" and payload==f.payload and sibling.device_id==ap2
            assert result["items"][0]["raw_receipt_sha256"] is None
            assert scheduler.budget_snapshot()["parked_native_slots"]==0 and f.runtime.collector_guard_drained
        elif stopping:
            assert same not in started
            assert result["status"]=="cancelled"
            assert result["items"][1]["state"]=="not_submitted"
            # A stop during the actual device read still retains the received
            # Raw and terminal index, irrespective of stopped Current.
            with f.runtime.hold_site() as (site,_,__):
                for row in (result["items"][0],result["items"][2]):
                    item,payload,_=read_collection_raw_evidence(site,int(row["task_id"]))
                    assert payload==f.payload and item.outcome=="RAW_ONLY"
        else:
            assert result["status"]=="completed",result
            assert set(started)=={f.ap,ap2,same}
            for row in result["items"]:
                proof=f.coordinator.read_collection_evidence(int(row["task_id"]))
                assert proof.payload==f.payload and proof.item.fact_count==1
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained


@pytest.mark.parametrize("recover",[False,True,"no-raw"])
def test_optical_unconfirmed_transport_fences_exact_ap_and_parent_ac_in_shared_scheduler(ordinary, monkeypatch,recover):
    from time import monotonic,sleep
    from netconsole.backend import v2_product_ssh_credentials as credentials
    from netconsole.backend.v2_product_optical_batch import optical_batch_private_command
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog
    from netconsole.core.v2_collection_scheduler import ScheduleAdmission
    from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
    f=ordinary
    with f.runtime.hold_site() as (site,_,__):
        detail=IntegerCatalog(site).get_device(f.ap)
        address=next(a for a in detail.addresses.items if a.address_id==f.backup)
    monkeypatch.setattr(credentials,"_protected_profile",profile._protected_profile)
    monkeypatch.setattr(credentials,"_write_marker_handle",lambda handle,data:handle.write_bytes(data))
    vault={}
    def protect(raw,entropy):
        token=sha256(raw+entropy).digest();vault[(token,entropy)]=raw;return token
    monkeypatch.setattr(credentials,"protect_windows_data",protect)
    monkeypatch.setattr(credentials,"unprotect_windows_data",lambda cipher,entropy:vault[(cipher,entropy)])
    credentials.ProductSshCredentialStore(f.runtime).save(f.ap,f.backup,credentials.SshConfiguration(22,"fixture","synthetic-secret"))
    original=fixed.open_native_fit_ap_ssh_session
    confirmed=Event()
    if recover=="no-raw":
        def fail_receive(command,**kwargs):
            f.calls.append(command)
            raise ConnectionError("controlled receive failure before any Raw")
        monkeypatch.setattr(f.host,"send_command_timing",fail_receive)
    @contextmanager
    def close_unconfirmed(slot,**kwargs):
        try:
            with original(slot,**kwargs) as session:
                yield session
        finally:
            raise HostFitApSshCloseUnconfirmed("synthetic native close not confirmed",confirmed.is_set)
    monkeypatch.setattr(fixed,"open_native_fit_ap_ssh_session",close_unconfirmed)
    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        app=FastAPI();app.add_middleware(DesktopSessionMiddleware,token="b"*32)
        view=_ReadOnlySite(f.site.directory,f.site.site_id,Event(),domains=("static",))
        install_persistent_fit_ap_optical_route(app,view,f.launch,runtime_owner=f.coordinator,scheduler=scheduler)
        query={"site_id":str(f.site.site_id),"requested_launch_id":f.launch}
        headers={DESKTOP_SESSION_HEADER:"b"*32}
        msg={"command":"start-fit-ap-batch","request_id":"d"*32,"site_id":query["site_id"],"launch_id":f.launch,
             "targets":[{"device_id":str(f.ap),"address_id":str(f.backup),"ac_id":str(detail.controller_id),"role":address.role,"address":address.address}]}
        out=StringIO()
        assert optical_batch_private_command(msg,coordinator=f.coordinator,site_id=f.site.site_id,launch_id=f.launch,running=lambda:True,output=out)
        with TestClient(app) as client:
            deadline=monotonic()+10
            while monotonic()<deadline:
                state=client.get("/api/v2/integer/catalog/fit-ap-optical/batch/status",params=query,headers=headers).json()
                if state["status"] not in ("preflight","running"):break
                sleep(.01)
            else:pytest.fail("unconfirmed optical owner did not report")
        assert state["status"]=="drain_unconfirmed",state
        assert state["items"][0]["state"]=="drain_unconfirmed"
        assert f.calls==["display transceiver diagnosis interface","closed"]
        assert scheduler.budget_snapshot()["parked_native_slots"]==1
        # Neither another business using that AP endpoint nor a related parent
        # AC operation may start while this old native owner remains uncertain.
        for device in (f.ap,detail.controller_id):
            result,future=scheduler.submit(f"other:{device}",f"{f.site.site_id}:{device}",lambda stop:"unsafe")
            assert result==ScheduleAdmission.DRAIN_UNCONFIRMED and future is None
        assert not scheduler.release_parked_device(f"{f.site.site_id}:{f.ap}",object())
        assert f.coordinator.batch.snapshot()["status"]=="drain_unconfirmed"
        assert not f.runtime.collector_guard_drained
        task_id=int(state["items"][0]["task_id"])
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence, read_collection_history_task
        with f.runtime.hold_site() as (native,_,__):
            if recover=="no-raw":
                indexed=read_collection_history_task(native,task_id)
                assert indexed.outcome=="DRAIN_UNCONFIRMED" and indexed.raw_receipt_sha256 is None
                original_raw=None
            else:
                indexed,original_raw,_=read_collection_raw_evidence(native,task_id)
                assert indexed.outcome=="DRAIN_UNCONFIRMED" and original_raw==f.payload
        if recover:
            stop="/api/v2/integer/catalog/fit-ap-optical/batch/stop"
            with TestClient(app) as client:
                initial=client.post(stop,params=query|{"batch_id":"d"*32},headers=headers)
                assert initial.json()["status"]=="drain_unconfirmed"
                assert scheduler.budget_snapshot()["parked_native_slots"]==1
                confirmed.set()
                resolved=client.post(stop,params=query|{"batch_id":"d"*32},headers=headers)
                assert resolved.status_code==200,resolved.text
                assert resolved.json()["status"]=="partial" and resolved.json()["items"][0]["state"]=="failed"
                restored=resolved.json()["items"][0]
                assert str(restored["task_id"])==str(task_id) and str(restored["session_id"])==str(indexed.session_id)
                assert restored["raw_receipt_sha256"]==indexed.raw_receipt_sha256 and restored["fact_count"] is None
            assert scheduler.budget_snapshot()["parked_native_slots"]==0
            assert f.runtime.collector_guard_drained
            if recover=="no-raw":
                with pytest.raises(PermissionError):
                    f.coordinator.read_collection_evidence(task_id)
            else:
                recovered_proof=f.coordinator.read_collection_evidence(task_id)
                assert recovered_proof.task.state=="FAILED" and recovered_proof.payload==original_raw
                retained = f.coordinator._prepared.copy()
                f.coordinator._prepared.clear()
                child = f.coordinator.read_parent_child(task_id, indexed.session_id)
                f.coordinator._prepared.update(retained)
                assert child.outcome == "FAILED" and child.fact_count is None
                assert child.raw_receipt_sha256 == indexed.raw_receipt_sha256
                assert {item["kind"] for item in child.receipt_refs} == {"raw_payload", "raw_receipt"}
            with f.runtime.hold_site() as (native,_,__):
                if recover=="no-raw":
                    item=read_collection_history_task(native,task_id)
                    assert item.outcome=="FAILED" and item.raw_receipt_sha256 is None
                else:
                    item,raw,_=read_collection_raw_evidence(native,task_id)
                    assert item.outcome=="FAILED" and item.observed_at_ns==indexed.observed_at_ns and raw==original_raw
                with closing(native._open("tasks")) as db:
                    code=db.execute("SELECT error_code FROM collection_admissions WHERE task_id=?",(task_id,)).fetchone()[0]
                    assert code.startswith("HOST_CLOSE_UNCONFIRMED;CONFIRMED_")
            for device in (f.ap,detail.controller_id):
                result,future=scheduler.submit(f"safe:{device}",f"{f.site.site_id}:{device}",lambda stop:"safe")
                assert result==ScheduleAdmission.ACCEPTED and future.result()=="safe"
            assert f.calls==["display transceiver diagnosis interface","closed"]
        f.coordinator.request_shutdown()
        assert f.coordinator.shutdown_drained is bool(recover)


@pytest.mark.parametrize("close_index_failure", [None, "locked", "lost_ack"])
def test_single_optical_recovery_requires_original_private_dispatch_and_closed_native_handle(
    ordinary, monkeypatch, close_index_failure,
):
    from sqlite3 import OperationalError, connect

    from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
    from netconsole.repositories import v2_persistent_collection_tasks as tasks

    f=ordinary
    closed=Event()
    close_failure = Event()
    original=fixed.open_native_fit_ap_ssh_session
    @contextmanager
    def close_unconfirmed(slot,**kwargs):
        with original(slot,**kwargs) as session:yield session
        if close_failure.is_set():
            raise HostFitApSshCloseUnconfirmed("synthetic native close not confirmed",closed.is_set)
    monkeypatch.setattr(fixed,"open_native_fit_ap_ssh_session",close_unconfirmed)
    def prepare(dispatch):
        return f.private({"command":"prepare-runtime-collection","operation":"fit-ap","request_id":dispatch,
                          "site_id":str(f.site.site_id),"launch_id":f.launch,"device_id":str(f.ap),"address_id":str(f.backup)})
    def authorize(dispatch):
        prepared = prepare(dispatch)
        assert prepared["status"] == "prepared"
        assert f.private({"command":"provide-fit-ap-credential","request_id":dispatch,"scope":prepared["scope"],
                         "port":22,"username":"fixture","password":"synthetic-secret"})["status"] == "accepted"

    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        app=FastAPI();app.add_middleware(DesktopSessionMiddleware,token="b"*32)
        view=_ReadOnlySite(f.site.directory,f.site.site_id,Event(),domains=("static",))
        install_persistent_fit_ap_optical_route(app,view,f.launch,runtime_owner=f.coordinator,scheduler=scheduler)
        query={"site_id":str(f.site.site_id),"requested_launch_id":f.launch,"fit_ap_id":str(f.ap),"address_id":str(f.backup)}
        headers={DESKTOP_SESSION_HEADER:"b"*32}
        path="/api/v2/integer/catalog/fit-ap-optical"
        task_view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("tasks", "history"))
        finish = fixed.finish_collection_task
        failures = []

        def write_close_index(site, exact_admission, **kwargs):
            assert exact_admission == admission and kwargs["outcome"] == "DRAIN_UNCONFIRMED"
            failures.append(kwargs["observed_at_ns"])
            if close_index_failure == "lost_ack":
                finish(site, exact_admission, **kwargs)
            raise OperationalError("database is locked")

        with TestClient(app) as client:
            previous = "b" * 32
            authorize(previous)
            assert client.post(path + "/collect", params=query, headers=headers | {
                "x-netconsole-optical-request": previous,
            }).status_code == 200
            with closing(f.site._open("dynamic")) as db:
                current = db.execute("SELECT * FROM fit_ap_optical_current").fetchall()
            assert current
            f.calls.clear()

            close_failure.set()
            dispatch = "c" * 32
            authorize(dispatch)
            owner = f.coordinator.batch_owner_token(dispatch)
            admission = owner._runtime_binding.admission
            exact_headers = headers | {"x-netconsole-optical-request": dispatch}
            with monkeypatch.context() as write:
                if close_index_failure is not None:
                    write.setattr(fixed, "finish_collection_task", write_close_index)
                assert client.post(path + "/collect", params=query, headers=exact_headers).status_code == 503
            assert scheduler.budget_snapshot()["parked_native_slots"]==1
            assert client.post(path+"/recover",params=query,headers=headers).status_code==403
            assert client.post(path+"/recover",params=query,headers=headers|{"x-netconsole-optical-request":"f"*32}).status_code==403
            assert client.post(path + "/recover", params=query, headers=exact_headers).json()["status"] == "unconfirmed"
            index = tasks.read_collection_history_task(task_view, admission.task_id)
            expected_state = "RUNNING" if close_index_failure == "locked" else "DRAIN_UNCONFIRMED"
            assert tasks.read_collection_task(task_view, admission.task_id).state == expected_state
            assert (index is None) == (close_index_failure == "locked")
            with closing(f.site._open("dynamic")) as db:
                assert db.execute("SELECT * FROM fit_ap_optical_current").fetchall() == current
            closed.set()
            raw_path = f.site.directory / "raw" / "fit_ap_optical" / f"session-{admission.session_id}" / "1.raw"
            if close_index_failure == "locked":
                with closing(connect(f.site.directory / "tasks.sqlite3", timeout=0)) as blocker:
                    blocker.execute("BEGIN IMMEDIATE")
                    assert client.post(path + "/recover", params=query, headers=exact_headers).json()["status"] == "unconfirmed"
                    assert scheduler.budget_snapshot()["parked_native_slots"] == 1
                    blocker.rollback()
                raw_path.write_bytes(f.payload + b"changed")
                try:
                    assert client.post(path + "/recover", params=query, headers=exact_headers).json()["status"] == "unconfirmed"
                    assert scheduler.budget_snapshot()["parked_native_slots"] == 1
                    assert tasks.read_collection_history_task(task_view, admission.task_id) is None
                finally:
                    raw_path.write_bytes(f.payload)
            result = client.post(path + "/recover", params=query, headers=exact_headers)
            assert result.status_code == 200 and result.json()["status"] == "drained", result.text
            assert client.post(path + "/recover", params=query, headers=exact_headers).json() == result.json()
            item, raw, _ = tasks.read_collection_raw_evidence(task_view, admission.task_id)
            assert (item.session_id, item.device_id, item.address_id, item.role, item.outcome, item.fact_count) == (
                admission.session_id, admission.device_id, admission.address_id, admission.role, "FAILED", None,
            )
            assert raw == f.payload
            if close_index_failure is not None:
                assert failures == [item.observed_at_ns]
            with closing(f.site._open("dynamic")) as db:
                assert db.execute("SELECT * FROM fit_ap_optical_current").fetchall() == current
            assert f.calls==["display transceiver diagnosis interface","closed"]
            assert scheduler.budget_snapshot()["parked_native_slots"]==0
            assert prepare("e" * 32)["status"] == "prepared"
            successor = f.coordinator.batch_owner_token("e" * 32)._runtime_binding.admission
            assert client.post(path + "/recover", params=query, headers=exact_headers).json() == result.json()
            assert tasks.read_collection_task(task_view, successor.task_id).state == "ADMITTED"
        assert f.runtime.collector_guard_drained
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained


def test_optical_job_center_direct_native_drain_preserves_ap_and_controller_fence(ordinary,monkeypatch):
    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
    f=ordinary;closed=Event()
    @contextmanager
    def live_scope(enrollment,**kwargs):
        view=_ReadOnlySite(f.site.directory,f.site.site_id,Event(),domains=("static",))
        try:yield view
        finally:view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    original=fixed.open_native_fit_ap_ssh_session
    @contextmanager
    def delayed(slot,**kwargs):
        with original(slot,**kwargs) as session:yield session
        raise HostFitApSshCloseUnconfirmed("synthetic retained optical close",closed.is_set)
    monkeypatch.setattr(fixed,"open_native_fit_ap_ssh_session",delayed)
    scope={"site_id":str(f.site.site_id),"launch_id":f.launch};headers={DESKTOP_SESSION_HEADER:"b"*32}
    dispatch="c"*32
    prepared=f.private({"command":"prepare-runtime-collection","operation":"fit-ap","request_id":dispatch,
        "site_id":scope["site_id"],"launch_id":f.launch,"device_id":str(f.ap),"address_id":str(f.backup)})
    assert prepared["status"]=="prepared"
    assert f.private({"command":"provide-fit-ap-credential","request_id":dispatch,"scope":prepared["scope"],
        "port":22,"username":"fixture","password":"synthetic-secret"})["status"]=="accepted"
    with product.open_v2_persistent_catalog(f.runtime.enrollment,session_token="b"*32,launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment,runtime_admission=f.runtime,
        runtime_finite_owners={"FIT_AP_OPTICAL":f.coordinator}) as app,TestClient(app) as client:
        params={"site_id":scope["site_id"],"requested_launch_id":f.launch,"fit_ap_id":str(f.ap),"address_id":str(f.backup)}
        result=client.post("/api/v2/integer/catalog/fit-ap-optical/collect",params=params,headers={**headers,"x-netconsole-optical-request":dispatch})
        assert result.status_code==503
        row=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()["optical_tasks"][0]
        assert row["state"]=="DRAIN_UNCONFIRMED" and row["individual_cancel_available"]
        path=f"/api/v2/integer/unattended/tasks/{row['task_id']}/cancel";exact={**scope,"session_id":str(row["session_id"]),"operation":"FIT_AP_OPTICAL"}
        assert client.post(path,params={**exact,"session_id":"9999"},headers=headers).status_code==403
        result=client.post(path,params=exact,headers=headers)
        assert result.status_code==202 and result.json()["state"]=="DRAIN_UNCONFIRMED" and not f.runtime.collector_guard_drained
        assert client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]["parked_native_slots"]==1
        closed.set()
        result=client.post(path,params=exact,headers=headers)
        assert result.status_code==200 and result.json()["state"]=="FAILED" and result.json()["drain"]=="DRAINED" and f.runtime.collector_guard_drained
        proof=f.coordinator.read_collection_evidence(int(row["task_id"]))
        assert proof.task.state=="FAILED" and proof.payload==f.payload
        from netconsole.repositories import v2_persistent_collection_tasks as repository
        def no_raw_scan(*args,**kwargs):
            pytest.fail("TaskCenter summary must not reread Raw payload")
        with monkeypatch.context() as check:
            check.setattr(repository,"_read_bounded",no_raw_scan)
            shown=next(task for task in client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()["optical_tasks"]
                       if str(task["task_id"])==str(row["task_id"]))
        assert shown["state"]=="FAILED" and shown["outcome"]=="FAILED" and shown["individual_cancel_available"] is False
        assert shown["fact_count"] is None and shown["raw_receipt_sha256"]==proof.item.raw_receipt_sha256
        raw_query={"site_id":scope["site_id"],"requested_launch_id":scope["launch_id"]}
        raw=client.get(f"/api/v2/integer/collection-history/{row['task_id']}/raw",params=raw_query,headers=headers)
        assert raw.status_code==200 and raw.content==f.payload and raw.headers["x-netconsole-raw-receipt-sha256"]==shown["raw_receipt_sha256"]
        # Metadata drift must not erase the real FAILED Task, nor advertise a
        # receipt that no longer matches its original verified owner proof.
        with closing(f.site._open("history",writable=True)) as db,db:
            db.execute("UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=?",("0"*64,int(row["task_id"])))
        tampered=next(task for task in client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()["optical_tasks"]
                      if str(task["task_id"])==str(row["task_id"]))
        assert tampered["state"]=="FAILED" and tampered.get("raw_receipt_sha256") is None
        raw=client.get(f"/api/v2/integer/collection-history/{row['task_id']}/raw",params=raw_query,headers=headers)
        assert raw.status_code in (403,503)
        with closing(f.site._open("history",writable=True)) as db,db:
            db.execute("UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=?",(proof.item.raw_receipt_sha256,int(row["task_id"])))
        with closing(f.site._open("tasks",writable=True)) as db,db:
            db.execute("UPDATE collection_admissions SET raw_receipt_sha256=? WHERE task_id=?",("0"*64,int(row["task_id"])))
        tampered=next(task for task in client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()["optical_tasks"]
                      if str(task["task_id"])==str(row["task_id"]))
        assert tampered["state"]=="FAILED" and tampered.get("raw_receipt_sha256") is None
        raw=client.get(f"/api/v2/integer/collection-history/{row['task_id']}/raw",params=raw_query,headers=headers)
        assert raw.status_code in (403,503)
        with closing(f.site._open("tasks",writable=True)) as db,db:
            db.execute("UPDATE collection_admissions SET raw_receipt_sha256=? WHERE task_id=?",(proof.item.raw_receipt_sha256,int(row["task_id"])))
        raw=client.get(f"/api/v2/integer/collection-history/{row['task_id']}/raw",params=raw_query,headers=headers)
        assert raw.status_code==200 and raw.content==f.payload
        assert client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["state"]=="OPEN"
    cold=_ReadOnlySite(f.site.directory,f.site.site_id,Event())
    try:
        item,payload,_receipt=repository.read_collection_raw_evidence(cold,int(row["task_id"]))
        assert item==proof.item and payload==f.payload
        exact,preserved=repository.read_exact_persisted_task_raw(cold,item.task_id,item.session_id,item.raw_receipt_sha256)
        assert exact==item and preserved==payload and exact.outcome=="FAILED"
        assert repository.read_collection_task(cold,int(row["task_id"])).state=="FAILED"
        with closing(f.site._open("tasks",writable=True)) as db,db:
            db.execute("UPDATE collection_admissions SET raw_receipt_sha256=? WHERE task_id=?",("0"*64,int(row["task_id"])))
        try:
            with pytest.raises(PermissionError):
                repository.read_collection_raw_evidence(cold,int(row["task_id"]))
        finally:
            with closing(f.site._open("tasks",writable=True)) as db,db:
                db.execute("UPDATE collection_admissions SET raw_receipt_sha256=? WHERE task_id=?",(proof.item.raw_receipt_sha256,int(row["task_id"])))
        with pytest.raises((PermissionError,ValueError)):
            repository._read_completed_raw_binding(cold,operation=item.operation,locator=item.raw_locator,
                source_id=item.source_id,generation_id=item.generation_id,device_id=item.device_id,address_id=item.address_id,
                role=item.role,fact_count=None,receipt_sha256=item.raw_receipt_sha256)
    finally:
        cold.closed.set()


@pytest.mark.parametrize("drift",["before-ac","before-address","after-admission-ac","after-admission-address","after-registered-ac","while-held-address"])
def test_optical_batch_rejects_changed_selected_scope_and_keeps_admitted_task(ordinary,monkeypatch,drift):
    from time import monotonic,sleep
    from netconsole.backend import v2_product_ssh_credentials as credentials
    from netconsole.backend.v2_product_optical_batch import optical_batch_private_command
    from netconsole.core.v2_collection_resources import Pressure, ResourceAction
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task,read_collection_history_task
    f=ordinary
    with f.runtime.hold_site() as (site,_,__):
        detail=IntegerCatalog(site).get_device(f.ap)
        address=next(a for a in detail.addresses.items if a.address_id==f.backup)
        with closing(site._open("tasks")) as db:
            original_count=db.execute("SELECT count(*) FROM collection_admissions").fetchone()[0]
    replacement=f.site.register_device("TEST replacement AC",kind="ac")
    f.site.register_management_address(replacement,"PRIMARY","192.0.2.199")
    monkeypatch.setattr(credentials,"_protected_profile",profile._protected_profile)
    monkeypatch.setattr(credentials,"_write_marker_handle",lambda handle,data:handle.write_bytes(data))
    vault={}
    def protect(raw,entropy):
        token=sha256(raw+entropy).digest();vault[(token,entropy)]=raw;return token
    monkeypatch.setattr(credentials,"protect_windows_data",protect)
    monkeypatch.setattr(credentials,"unprotect_windows_data",lambda cipher,entropy:vault[(cipher,entropy)])
    credentials.ProductSshCredentialStore(f.runtime).save(f.ap,f.backup,credentials.SshConfiguration(22,"fixture","synthetic-secret"))
    original_make=f.coordinator._make_owner
    entered=[]
    def change_scope():
        with closing(f.site._open("static",writable=True)) as db,db:
            if drift.endswith("ac"):
                db.execute("UPDATE fit_ap_ac SET ac_id=? WHERE fit_ap_id=?",(replacement,f.ap))
            else:
                db.execute("UPDATE management_addresses SET address=? WHERE address_id=?",("192.0.2.198",f.backup))
    def make_after_preflight(device_id,address_id,**kwargs):
        assert (device_id,address_id)==(f.ap,f.backup)
        entered.append(True)
        if drift.startswith("before"):change_scope()
        owner=original_make(device_id,address_id,**kwargs)
        if drift.startswith("after"):change_scope()
        return owner
    monkeypatch.setattr(f.coordinator,"_make_owner",make_after_preflight)
    if drift=="after-registered-ac":
        # A retained exact owner must be discoverable even when an exceptional
        # scope response occurs before the batch receives its return value.
        from netconsole.backend.v2_product_runtime_optical import OpticalBatchScopeChanged
        original_prepare=f.coordinator.prepare_batch_target
        def exceptional_prepare(device_id,address_id,request_id,*args,**kwargs):
            original_prepare(device_id,address_id,request_id,*args,**kwargs)
            assert not f.coordinator.recover_prepared_target(request_id,device_id,address_id)
            assert f.coordinator.batch_task_snapshot(request_id)["tasks"][0]["state"] == "ADMITTED"
            raise OpticalBatchScopeChanged("controlled scope response rejected after owner registration")
        monkeypatch.setattr(f.coordinator,"prepare_batch_target",exceptional_prepare)
    target={"device_id":str(f.ap),"address_id":str(f.backup),"ac_id":str(detail.controller_id),"role":address.role,"address":address.address}
    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        app=FastAPI();app.add_middleware(DesktopSessionMiddleware,token="b"*32)
        view=_ReadOnlySite(f.site.directory,f.site.site_id,Event(),domains=("static",))
        install_persistent_fit_ap_optical_route(app,view,f.launch,runtime_owner=f.coordinator,scheduler=scheduler)
        query={"site_id":str(f.site.site_id),"requested_launch_id":f.launch}
        headers={DESKTOP_SESSION_HEADER:"b"*32}
        released = Event()
        if drift == "while-held-address":
            hold = Pressure(ResourceAction.HOLD_NEW_CAPTURE, ("CONNECTION_LIMIT",))
            normal = Pressure(ResourceAction.NORMAL, ())
            monkeypatch.setattr(scheduler, "_resource_probe", lambda: normal if released.is_set() else hold)
        msg={"command":"start-fit-ap-batch","site_id":query["site_id"],"launch_id":f.launch,"request_id":"d"*32,"targets":[target]}
        out=StringIO()
        assert optical_batch_private_command(msg,coordinator=f.coordinator,site_id=f.site.site_id,launch_id=f.launch,running=lambda:True,output=out)
        assert json.loads(out.getvalue())["status"]=="accepted"
        with TestClient(app) as client:
            deadline=monotonic()+10
            while monotonic()<deadline:
                response=client.get("/api/v2/integer/catalog/fit-ap-optical/batch/status",params=query,headers=headers)
                assert response.status_code==200
                state=response.json()
                if state["status"] not in ("running","preflight"):break
                if drift == "while-held-address" and not released.is_set() and state["items"][0]["state"] == "queued":
                    retained = state["items"][0]
                    change_scope()
                    released.set()
                sleep(.01)
            else:pytest.fail("scope-drift optical task did not terminate")
        row=state["items"][0]
        if drift == "while-held-address":
            assert (row["task_id"], row["session_id"]) == (retained["task_id"], retained["session_id"])
        assert entered==[True] and not f.calls
        assert all(row[key]==value for key,value in target.items())
        assert state["status"]=="partial" and row["raw_receipt_sha256"] is None and row["fact_count"] is None
        with f.runtime.hold_site() as (site,_,__):
            with closing(site._open("tasks")) as db:
                count=db.execute("SELECT count(*) FROM collection_admissions").fetchone()[0]
            if drift.startswith("before"):
                assert count==original_count and row["task_id"] is None and row["state"]=="failed"
                assert row["reason"]=="target_scope_changed_before_admission"
            else:
                assert count==original_count+1 and row["state"]=="cancelled"
                assert row["reason"]=="target_scope_changed_after_admission"
                actual=read_collection_task(site,int(row["task_id"]))
                assert actual.state==actual.outcome=="CANCELLED" and str(actual.session_id)==str(row["session_id"])
                history=read_collection_history_task(site,actual.task_id)
                assert history.outcome=="CANCELLED" and history.raw_receipt_sha256 is None
        assert scheduler.budget_snapshot()["dispatched_slots"]==0 and scheduler.budget_snapshot()["parked_native_slots"]==0
        assert f.runtime.collector_guard_drained
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained


@pytest.mark.parametrize("terminal_uncertain",[False,True])
def test_optical_batch_reports_exact_admitted_failure_when_raw_slot_cannot_be_provisioned(ordinary,monkeypatch,terminal_uncertain):
    from time import monotonic,sleep
    from netconsole.backend.v2_persistent_fit_ap_optical import _read_prior_batch
    from netconsole.backend import v2_product_ssh_credentials as credentials
    from netconsole.backend.v2_product_optical_batch import optical_batch_private_command
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task,read_collection_history_task
    f=ordinary
    with f.runtime.hold_site() as (site,_,__):
        detail=IntegerCatalog(site).get_device(f.ap)
        address=next(a for a in detail.addresses.items if a.address_id==f.backup)
    monkeypatch.setattr(credentials,"_protected_profile",profile._protected_profile)
    monkeypatch.setattr(credentials,"_write_marker_handle",lambda handle,data:handle.write_bytes(data))
    vault={}
    def protect(raw,entropy):
        token=sha256(raw+entropy).digest();vault[(token,entropy)]=raw;return token
    monkeypatch.setattr(credentials,"protect_windows_data",protect)
    monkeypatch.setattr(credentials,"unprotect_windows_data",lambda cipher,entropy:vault[(cipher,entropy)])
    credentials.ProductSshCredentialStore(f.runtime).save(f.ap,f.backup,credentials.SshConfiguration(22,"fixture","synthetic-secret"))
    provisioned=[]
    def fail_slot(root,site,held,*,operation_directory,session_id):
        provisioned.append(session_id)
        raise OSError("controlled raw-slot I/O failure")
    monkeypatch.setattr(admission_module,"provision_finite_raw",fail_slot)
    terminal_ready=Event()
    if terminal_uncertain:
        from netconsole.backend import v2_product_runtime_optical as runtime_optical, v2_product_optical_batch as batch_optical
        original_finish=runtime_optical.finish_collection_task
        def gated_finish(*args,**kwargs):
            if not terminal_ready.is_set():
                raise OSError("controlled terminal Tasks write unavailable")
            return original_finish(*args,**kwargs)
        monkeypatch.setattr(runtime_optical,"finish_collection_task",gated_finish)
        monkeypatch.setattr(batch_optical,"finish_collection_task",gated_finish)
    target={"device_id":str(f.ap),"address_id":str(f.backup),"ac_id":str(detail.controller_id),"role":address.role,"address":address.address}
    from netconsole.backend import v2_persistent_catalog as product
    @contextmanager
    def live_scope(enrollment,**kwargs):
        view=_ReadOnlySite(f.site.directory,f.site.site_id,Event(),domains=("static",))
        try:yield view
        finally:view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    with product.open_v2_persistent_catalog(f.runtime.enrollment,session_token="b"*32,launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment,runtime_admission=f.runtime,
        runtime_finite_owners={"FIT_AP_OPTICAL":f.coordinator}) as app:
        query={"site_id":str(f.site.site_id),"requested_launch_id":f.launch}
        headers={DESKTOP_SESSION_HEADER:"b"*32}
        msg={"command":"start-fit-ap-batch","site_id":query["site_id"],"launch_id":f.launch,"request_id":"d"*32,"targets":[target]}
        out=StringIO()
        assert optical_batch_private_command(msg,coordinator=f.coordinator,site_id=f.site.site_id,launch_id=f.launch,running=lambda:True,output=out)
        with TestClient(app) as client:
            deadline=monotonic()+10
            while monotonic()<deadline:
                state=client.get("/api/v2/integer/catalog/fit-ap-optical/batch/status",params=query,headers=headers).json()
                if state["status"] not in ("running","preflight"):break
                sleep(.01)
            else:pytest.fail("failed raw slot admission did not finalize")
        row=state["items"][0]
        with TestClient(app) as client:
            task_scope={"site_id":query["site_id"],"launch_id":f.launch}
            snapshot=client.get("/api/v2/integer/unattended/tasks",params=task_scope,headers=headers)
            assert snapshot.status_code==200,snapshot.text
            matching=[task for task in snapshot.json()["optical_tasks"] if str(task["task_id"])==str(row["task_id"])]
            assert len(matching)==1,snapshot.json()
            shown=matching[0]
            assert shown["state"]==("ADMITTED" if terminal_uncertain else "FAILED")
            assert shown["preparation"]["batch_id"]=="d"*32 and shown["preparation"]["recovery_available"] is terminal_uncertain
            assert shown["preparation"]["address"]==address.address and shown["preparation"]["role"]==address.role
            assert shown["individual_cancel_available"] is False and shown["raw_receipt_sha256"] is None
            endpoint=f'/api/v2/integer/unattended/tasks/{row["task_id"]}/cancel'
            assert client.post(endpoint,params=task_scope|{"session_id":str(row["session_id"]),"operation":"FIT_AP_OPTICAL"},headers=headers).status_code==403
        assert len(provisioned)==1 and not f.calls
        fresh = admission_module.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "9" * 32)
        cold = _read_prior_batch(fresh, f.launch, "d" * 32)
        assert _read_prior_batch(fresh, task_identity=(int(row["task_id"]), int(row["session_id"]))) == cold
        original, = cold["items"]
        assert original == row | {
            "name": None, "reason": "prior_launch_drain_unconfirmed" if terminal_uncertain else None,
        }
        assert cold["status"] == ("drain_unconfirmed" if terminal_uncertain else "partial")
        if terminal_uncertain:
            assert state["status"]=="drain_unconfirmed" and row["state"]=="drain_unconfirmed"
            assert row["reason"]=="admission_terminal_unconfirmed"
            with f.runtime.hold_site() as (site,_,__):
                assert read_collection_task(site,int(row["task_id"])).state=="ADMITTED"
            f.coordinator.request_shutdown()
            assert not f.coordinator.shutdown_drained
            with TestClient(app) as client:
                stop="/api/v2/integer/catalog/fit-ap-optical/batch/stop"
                blocked=client.post(stop,params=query|{"batch_id":"d"*32},headers=headers)
                assert blocked.json()["status"]=="drain_unconfirmed"
                terminal_ready.set()
                recovered=client.post(stop,params=query|{"batch_id":"d"*32},headers=headers)
                assert recovered.status_code==200,recovered.text
                state=recovered.json()
                new_row=state["items"][0]
                assert (new_row["task_id"],new_row["session_id"])==(row["task_id"],row["session_id"])
                row=new_row
                tasks=client.get("/api/v2/integer/unattended/tasks",params=task_scope,headers=headers).json()["optical_tasks"]
                shown=next(task for task in tasks if str(task["task_id"])==str(row["task_id"]))
                assert shown["state"]=="FAILED" and shown["outcome"]=="FAILED" and not shown["preparation"]["recovery_available"]
        cold = _read_prior_batch(fresh, f.launch, "d" * 32)
        assert cold["status"] == "partial" and cold["items"] == [row | {"name": None, "reason": None}]
        assert state["status"]=="partial" and row["state"]=="failed" and row["reason"]=="native_preparation_failed"
        assert str(row["session_id"])==str(provisioned[0]) and row["task_id"] is not None
        with f.runtime.hold_site() as (site,_,__):
            actual=read_collection_task(site,int(row["task_id"]))
            history=read_collection_history_task(site,actual.task_id)
            assert actual.state==actual.outcome=="FAILED" and history.outcome=="FAILED"
            assert history.address_id==f.backup and history.role==address.role and history.raw_receipt_sha256 is None
        assert row["raw_receipt_sha256"] is None and row["fact_count"] is None
        with TestClient(app) as client:
            budget=client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]
            assert budget["dispatched_slots"]==0 and budget["parked_native_slots"]==0
            historical=client.get("/api/v2/integer/tasks/history",params=query|{"operation":"FIT_AP_OPTICAL","state":"FAILED","limit":"50"},headers=headers)
            assert historical.status_code==200,historical.text
            history_row=next(item for item in historical.json()["items"] if str(item["session_id"])==str(row["session_id"]))
            assert str(history_row["task_id"])==str(row["task_id"]) and history_row["state"]=="FAILED"
        assert f.runtime.collector_guard_drained
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained


def test_optical_control_snapshot_64_actual_tasks_one_sqlite_read_same_order(ordinary,monkeypatch):
    """Actual owner/SQLite workload; compare old individual SELECTs with one snapshot."""
    from statistics import median
    from time import perf_counter_ns
    from netconsole.backend.v2_product_runtime_mesh import _Prepared
    f=ordinary
    # Build the maximum retained set with actual durable Task/session identities.
    # No credential or SSH is supplied; 63 are terminal, one remains ADMITTED.
    for index in range(64):
        dispatch=f"{index+1:032x}"
        owner=f.coordinator._make_owner(f.ap,f.backup)
        f.coordinator._prepared[dispatch]=_Prepared(dispatch,owner,f.ap,f.backup)
        if index<63:owner.request_shutdown()
    assert not f.calls
    opens=[0]
    original_open=_ReadOnlySite._open
    def counted_open(self,domain,*args,**kwargs):
        if domain=="tasks":opens[0]+=1
        return original_open(self,domain,*args,**kwargs)
    monkeypatch.setattr(_ReadOnlySite,"_open",counted_open)
    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        def previous():
            from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task
            with f.runtime.hold_site() as (site,_,__):
                rows=[f.coordinator._control_row(item,scheduler,site) for item in f.coordinator._prepared.values()]
                active=[row for row in rows if row["individual_cancel_available"]]
                terminal=[row for row in reversed(rows) if not row["individual_cancel_available"]]
                prep=[]
                if f.coordinator.batch is not None:
                    candidates=f.coordinator.batch.preparation_control_candidates(64-len(active))
                    statuses={admission.task_id:read_collection_task(site,admission.task_id) for admission,_,_ in candidates[2]}
                    prep=f.coordinator.batch.preparation_control_tasks(candidates,statuses,64-len(active))
            return (active+prep+terminal)[:64]
        def current():
            return f.coordinator.control_tasks(scheduler)
        # Warm both paths; timing is observational, connection count is a
        # deterministic assertion independent of machine load.
        expected=previous()
        assert current()==expected and len(expected)==64
        assert expected[0]["state"]=="ADMITTED" and expected[0]["individual_cancel_available"]
        assert all(row["state"]=="CANCELLED" for row in expected[1:])
        samples={"previous":[],"current":[]}
        for round in range(7):
            paths=[("previous",previous,65),("current",current,2)]
            if round%2:paths.reverse()
            for name,read,connections in paths:
                opens[0]=0
                started=perf_counter_ns()
                actual=read()
                samples[name].append((perf_counter_ns()-started)/1e6)
                assert actual==expected
                assert opens[0]==connections,(name,opens[0])
        def measures(values):return (round_float(median(values)),round_float(sorted(values)[-1]))
        def round_float(value):return f"{value:.3f}"
        print("OPTICAL_CONTROL_64 exact rows=64 task_status_reads=64->1 total_task_sqlite_connections=65->2 "
              f"old_P50/P95_ms={measures(samples['previous'])} new_P50/P95_ms={measures(samples['current'])}")
        # Real unmounted Task: prepared slot failure with its terminal write
        # still unresolved. It must share the one snapshot and stay behind the
        # active mounted owner, ahead of past terminal records, at 64 rows.
        from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task
        mounted=next(iter(f.coordinator._prepared.values())).owner._runtime_binding
        original=mounted.admission
        with f.runtime.hold_site() as (site,_,__):
            unmounted=admit_collection_task(site,operation=original.operation,session_id=None,source_id=original.source_id,
                generation_id=original.generation_id,device_id=original.device_id,address_id=original.address_id,role=original.role)
        f.coordinator.attach_batch(scheduler,lambda:True)
        batch=f.coordinator.batch
        preparation=(unmounted,"OSError")
        batch._group="b"*32;batch._status="drain_unconfirmed"
        batch._rows=[{"device_id":str(original.device_id),"address_id":str(original.address_id),
            "ac_id":str(mounted.slot.capture.target.ac_id),"role":original.role,"address":mounted.slot.target.approved_address,
            "task_id":str(unmounted.task_id),"session_id":str(unmounted.session_id),"state":"drain_unconfirmed",
            "reason":"admission_terminal_unconfirmed","name":None,"fact_count":None,"raw_receipt_sha256":None}]
        batch._preparation_admissions[0]=preparation;batch._unmounted[0]=preparation
        opens[0]=0
        mixed_reference=previous()
        assert opens[0]==66
        opens[0]=0
        mixed_actual=current()
        assert opens[0]==2 and mixed_actual==mixed_reference and len(mixed_actual)==64
        assert mixed_actual[0]["state"]=="ADMITTED" and mixed_actual[0]["individual_cancel_available"]
        assert str(mixed_actual[1]["task_id"])==str(unmounted.task_id) and mixed_actual[1]["preparation"]["recovery_available"]
        assert not mixed_actual[1]["individual_cancel_available"]
        print("OPTICAL_CONTROL_MIXED_64 same rows and order total_task_sqlite_connections=66->2")
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained


def test_local_optical_history_reopens_original_values_and_exact_receipt_without_owner(ordinary):
    from time import time_ns
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    f=ordinary
    start=time_ns()-3_600_000_000_000
    headers={DESKTOP_SESSION_HEADER:"b"*32}
    base={"site_id":str(f.site.site_id),"requested_launch_id":f.launch,"fit_ap_id":str(f.ap),"address_id":str(f.backup)}
    target="/api/v2/integer/catalog/fit-ap-optical"
    tasks=[]
    with open_catalog_collection_scheduler() as scheduler:
        app=FastAPI();app.add_middleware(DesktopSessionMiddleware,token="b"*32)
        view=_ReadOnlySite(f.site.directory,f.site.site_id,Event(),domains=("static",))
        install_persistent_fit_ap_optical_route(app,view,f.launch,runtime_owner=f.coordinator,scheduler=scheduler)
        with TestClient(app) as client:
            status_only = (
                b"GigabitEthernet1/0/3 transceiver diagnostic information:\r\n"
                b"  Module status: failed\r\n"
                b"  Optical status: alarm\r\n"
            )
            for token,payload in (("1"*32,f.payload),("2"*32,f.payload.replace(b"-7.55",b"-11.11") + status_only)):
                f.host.output=payload
                prepared=f.private({"command":"prepare-runtime-collection","operation":"fit-ap","request_id":token,
                    "site_id":str(f.site.site_id),"launch_id":f.launch,"device_id":str(f.ap),"address_id":str(f.backup)})
                assert prepared["status"]=="prepared"
                assert f.private({"command":"provide-fit-ap-credential","request_id":token,"scope":prepared["scope"],
                    "port":22,"username":"fixture","password":"test-only-secret"})["status"]=="accepted"
                response=client.post(target+"/collect",params=base,headers=headers|{"x-netconsole-optical-request":token})
                assert response.status_code==200,response.text
                assert response.json()["status"]=="observed"
                tasks.append(int(response.json()["task_id"]))
            current=client.get(target,params=base,headers=headers).json()
            assert current["items"][0]["rx_dbm"]==-11.11
            captured_ac_id=current["items"][0]["ac_id"]
            with closing(f.site._open("static", writable=True)) as db, db:
                db.execute("UPDATE management_addresses SET address='192.0.2.99' WHERE device_id=? AND role='PRIMARY'",
                           (f.ap,))
                db.execute("UPDATE management_addresses SET role='PRIMARY' WHERE address_id=?", (f.backup,))
                db.execute("UPDATE devices SET retired=1 WHERE device_id=?", (f.ap,))
            replacement_ac = f.site.register_device("TEST replacement AC", kind="ac")
            assert str(replacement_ac)!=str(captured_ac_id)
            with closing(f.site._open("static", writable=True)) as db, db:
                db.execute("UPDATE fit_ap_ac SET ac_id=? WHERE fit_ap_id=?", (replacement_ac, f.ap))
    calls=list(f.calls)
    launch="c"*32
    reboot=ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,launch)
    budget=ResourceBudget()
    coordinator=ProductRuntimeOpticalCoordinator(reboot,"FIT_AP_OPTICAL",budget=budget,sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    assert coordinator.latest_task_id(f.ap,f.backup) is None
    before=time_ns()+1_000_000_000
    params=base|{"requested_launch_id":launch,"from_ns":str(start),"before_ns":str(before),"limit":1}
    with open_catalog_collection_scheduler() as scheduler:
        app=FastAPI();app.add_middleware(DesktopSessionMiddleware,token="b"*32)
        view=_ReadOnlySite(f.site.directory,f.site.site_id,Event(),domains=("static",))
        install_persistent_fit_ap_optical_route(app,view,launch,runtime_owner=coordinator,scheduler=scheduler)
        with TestClient(app) as client:
            path=target+"/local-history"
            assert client.get(path,params=params).status_code==401
            first=client.get(path,params=params,headers=headers)
            assert first.status_code==200,first.text
            a=first.json()
            assert a["evidence"]=="LOCAL_RAW_RECEIPT_REPARSED_AND_TASK_INDEX"
            row=a["items"][0]
            assert str(row["task_id"])==str(tasks[0]) and row["role"]=="BACKUP"
            assert row["ac_id"]==captured_ac_id
            assert row["observations"][0]["rx_dbm"]==-7.55
            assert a["next_cursor"] and a["scanned_count"]==1
            mark=a["next_cursor"]
            b=client.get(path,params=params|{"cursor_ns":mark["observed_at_ns"],"cursor_task":str(mark["task_id"])},headers=headers).json()
            assert b["items"][0]["observations"][0]["rx_dbm"]==-11.11 and b["next_cursor"] is None
            assert b["items"][0]["ac_id"]==captured_ac_id
            assert b["items"][0]["observations"][1] == {
                "interface": "ge1/0/3", "rx_dbm": None, "tx_dbm": None,
                "module_status": "failed", "optical_status": "alarm",
            }
            from datetime import UTC, datetime
            from netconsole.backend.v2_unattended_history_export import build_enrolled_unattended_history_export

            def utc(ns):
                return datetime.fromtimestamp(ns / 10**9, UTC).isoformat(timespec="milliseconds")

            scope = dict(operation="FIT_AP_OPTICAL", device_id=f.ap, address_id=f.backup,
                         from_at=utc(start), before_at=utc(before), role="PRIMARY")
            with build_enrolled_unattended_history_export(reboot, **scope) as stream:
                exported = json.load(stream)
            assert exported["interval"]["time_basis"] == "COMPLETED_AT"
            assert [entry["history"]["task_id"] for entry in exported["items"]] == tasks
            for entry, original_row in zip(exported["items"], [row, b["items"][0]], strict=True):
                assert entry["history"]["role"] == original_row["role"]
                assert entry["history"]["raw_receipt_sha256"] == original_row["raw_receipt_sha256"]
                assert entry["facts"] == original_row["observations"]
            with pytest.raises(ValueError, match="角色"):
                build_enrolled_unattended_history_export(reboot, **(scope | {"role": "BACKUP"}))
            with pytest.raises(ValueError, match="筛选"):
                build_enrolled_unattended_history_export(reboot, **scope, collection_id=1)
            with closing(f.site._open("history",writable=True)) as db,db:
                db.execute("UPDATE collection_history_index SET role='PRIMARY' WHERE task_id=?",(tasks[0],))
            try:
                assert client.get(path,params=params,headers=headers).status_code==503
            finally:
                with closing(f.site._open("history",writable=True)) as db,db:
                    db.execute("UPDATE collection_history_index SET role='BACKUP' WHERE task_id=?",(tasks[0],))
            before_db={p.name:p.read_bytes() for p in f.site.directory.glob("*.sqlite3")}
            assert client.get(path,params=params|{"address_id":str(f.other_address)},headers=headers).status_code==503
            assert before_db=={p.name:p.read_bytes() for p in f.site.directory.glob("*.sqlite3")}
            from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
            with reboot.hold_site() as (site,_,__):
                item=read_collection_history_task(site,tasks[0])
            raw_path=f.site.directory/"raw"/item.raw_locator
            original=raw_path.read_bytes()
            try:
                raw_path.write_bytes(original+b"x")
                assert client.get(path,params=params,headers=headers).status_code==503
            finally:
                raw_path.write_bytes(original)
            with closing(f.site._open("tasks",writable=True)) as db:
                db.execute("UPDATE collection_admissions SET raw_receipt_sha256=? WHERE task_id=?",("f"*64,tasks[0]))
                db.commit()
            try:
                assert client.get(path,params=params,headers=headers).status_code==503
            finally:
                with closing(f.site._open("tasks",writable=True)) as db:
                    db.execute("UPDATE collection_admissions SET raw_receipt_sha256=? WHERE task_id=?",(item.raw_receipt_sha256,tasks[0]))
                    db.commit()
    assert calls==f.calls


def test_native_optical_cold_missing_profile_rechecks_current(ordinary):
    f = ordinary
    token = "b" * 32
    headers = {DESKTOP_SESSION_HEADER: token}
    path = "/api/v2/integer/catalog/fit-ap-optical"
    scope = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))

    def app_for(runtime, owner, scheduler):
        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token=token)
        install_persistent_fit_ap_optical_route(app, scope, runtime.launch_id, runtime_owner=owner, scheduler=scheduler)
        return app

    params = {"site_id": str(f.site.site_id), "requested_launch_id": f.launch,
              "fit_ap_id": str(f.ap), "address_id": str(f.backup)}
    selected = f.coordinator.prepare(f.ap, f.backup, token)
    f.coordinator.provide(token, selected, 22, "fixture", "synthetic")
    with open_catalog_collection_scheduler() as scheduler, TestClient(app_for(f.runtime, f.coordinator, scheduler)) as client:
        result = client.post(path + "/collect", params=params, headers=headers | {"x-netconsole-optical-request": token})
        assert result.status_code == 200 and result.json()["status"] == "observed", result.text
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained
    f.profile_path.unlink()
    cold = admission_module.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "d" * 32)
    assert cold._local_profile_id is None and not f.profile_path.exists()
    budget = ResourceBudget()
    owner = ProductRuntimeOpticalCoordinator(cold, "FIT_AP_OPTICAL", budget=budget,
                                             sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    params["requested_launch_id"] = cold.launch_id
    with open_catalog_collection_scheduler() as scheduler, TestClient(app_for(cold, owner, scheduler)) as client:
        original = client.get(path, params=params, headers=headers)
        assert original.status_code == 200 and original.json()["items"][0]["rx_dbm"] == -7.55, original.text
        with closing(f.site._open("dynamic", writable=True)) as db, db:
            db.execute("UPDATE fit_ap_optical_current SET rx_dbm=-2 WHERE fit_ap_id=? AND address_id=?", (f.ap, f.backup))
        rejected = client.get(path, params=params, headers=headers)
        assert rejected.status_code == 503, rejected.text
    assert not f.profile_path.exists()
    assert len(f.calls) == 2


def test_optical_parent_child_cold_read_preserves_unconfirmed_drain(ordinary, enrolled_fit_ap):  # noqa: F811
    from netconsole.backend.v2_product_runtime_optical import ParentChildEvidence
    from netconsole.repositories.v2_persistent_collection_tasks import (
        admit_collection_task, finish_collection_task, read_collection_task,
    )

    f = ordinary
    _, old, *_ = enrolled_fit_ap
    coordinator = ProductRuntimeOpticalCoordinator(
        f.runtime, "FIT_AP_OPTICAL", budget=ResourceBudget(), sample=lambda: ResourceSample(0),
    )
    with f.runtime.hold_site() as (site, _, __):
        with f.runtime.hold_local_source(site) as source:
            admission = admit_collection_task(
                site, operation="FIT_AP_OPTICAL", session_id=None,
                source_id=source.source_id, generation_id=source.generation_id,
                device_id=old.request.fit_ap_id, address_id=old.request.address_id, role=old.request.role,
            )
        finish_collection_task(
            site, admission, outcome="DRAIN_UNCONFIRMED", error_code="HOST_CLOSE_UNCONFIRMED",
        )
        result = coordinator.read_parent_child(admission.task_id, admission.session_id)
        task = read_collection_task(site, admission.task_id)

    assert isinstance(result, ParentChildEvidence)
    assert (result.task_id, result.session_id, result.operation, result.outcome) == (
        admission.task_id, admission.session_id, "FIT_AP_OPTICAL", "DRAIN_UNCONFIRMED",
    )
    assert result.fact_count is None and result.raw_receipt_sha256 is None and result.receipt_refs == ()
    assert (task.state, task.outcome) == ("DRAIN_UNCONFIRMED", "DRAIN_UNCONFIRMED")


def test_optical_atomic_failure_keeps_prior_observation_across_restart(ordinary, monkeypatch):
    from netconsole.repositories import v2_persistent_fit_ap_optical as repository
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence, read_collection_task

    f = ordinary
    token = "b" * 32
    headers = {DESKTOP_SESSION_HEADER: token}
    path = "/api/v2/integer/catalog/fit-ap-optical"
    params = {"site_id": str(f.site.site_id), "requested_launch_id": f.launch,
              "fit_ap_id": str(f.ap), "address_id": str(f.backup)}

    def app_for(runtime, owner, scheduler):
        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token=token)
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        install_persistent_fit_ap_optical_route(app, view, runtime.launch_id, runtime_owner=owner, scheduler=scheduler)
        return app

    def collect(client, dispatch):
        selected = f.coordinator.prepare(f.ap, f.backup, dispatch)
        f.coordinator.provide(dispatch, selected, 22, "fixture", "synthetic")
        response = client.post(path + "/collect", params=params, headers=headers | {"x-netconsole-optical-request": dispatch})
        assert response.status_code == 200, response.text
        return response.json()

    commit = repository._commit_collection_finish

    def fail_before_commit(db, *args, **kwargs):
        commit(db, *args, **kwargs)
        raise OSError("simulated optical write interruption before commit")

    with open_catalog_collection_scheduler() as scheduler, TestClient(app_for(f.runtime, f.coordinator, scheduler)) as client:
        first = collect(client, "b" * 32)
        assert first["status"] == "observed"
        monkeypatch.setattr(repository, "_commit_collection_finish", fail_before_commit)
        second = collect(client, "c" * 32)
        assert second["status"] == "raw_only"
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained
    before = list(f.calls)
    restart = admission_module.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "d" * 32)
    budget = ResourceBudget()
    cold = ProductRuntimeOpticalCoordinator(restart, "FIT_AP_OPTICAL", budget=budget,
                                            sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    with open_catalog_collection_scheduler() as scheduler, TestClient(app_for(restart, cold, scheduler)) as client:
        result = client.get(path, params=params | {"requested_launch_id": restart.launch_id}, headers=headers)
        assert result.status_code == 200 and result.json()["items"][0]["rx_dbm"] == -7.55, result.text
        with restart.hold_site() as (site, _, __):
            old, _, _ = read_collection_raw_evidence(site, int(first["task_id"]))
            retained, raw, _ = read_collection_raw_evidence(site, int(second["task_id"]))
            assert read_collection_task(site, int(second["task_id"])).state == "RAW_ONLY"
            assert old.outcome == "OBSERVED" and retained.outcome == "RAW_ONLY" and raw
            assert old.raw_receipt_sha256 != retained.raw_receipt_sha256
        with closing(f.site._open("dynamic")) as db:
            assert db.execute("SELECT evidence FROM fit_ap_optical_current").fetchall() == [(old.raw_receipt_sha256,)]
    assert f.calls == before


def test_native_optical_cold_current_refuses_unconfirmed_projection(ordinary,monkeypatch):
    from io import BytesIO
    from openpyxl import load_workbook
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task,read_collection_raw_evidence
    from netconsole.repositories.v2_persistent_fit_ap_optical import _publish_verified_fit_ap_optical
    from netconsole.repositories.v2_persistent_switch_lldp import _publish_verified_switch_lldp
    from netconsole.repositories.v2_persistent_switch_ports import publish_switch_port_snapshot
    f=ordinary;site=f.site
    site.register_management_address(f.ap,"PRIMARY","192.0.2.93")
    switch=site.register_device("TEST trackside switch",kind="switch")
    switch_address=site.register_management_address(switch,"PRIMARY","192.0.2.94")
    source=site.register_source("TEST independent switch collector")
    generation=site.enroll_source_generation(source)
    site.bind_source_device(SourceDeviceKey(source,generation,1),switch)
    peer={"neighbor_ip":"192.0.2.93","local_interface":"GE1/0/1","neighbor_mac":"00:11:22:33:44:55"}
    switch_scope=_ReadOnlySite(site.directory,site.site_id,Event())
    _publish_verified_switch_lldp(switch_scope,(switch,switch_address,source,generation,100,"a"*64,json.dumps([peer])))
    publish_switch_port_snapshot(switch_scope,task_id=1,session_id=1,device_id=switch,address_id=switch_address,
        source_id=source,generation_id=generation,observed_at_ns=110,evidence="b"*64,
        ports=[{"interface_name":"GE1/0/1","link_status":"UP","rx_power":"-3.4",
                "neighbor_ip":peer["neighbor_ip"],"neighbor_mac":peer["neighbor_mac"]}])
    peer_ac=site.register_device("TEST imported AC",kind="ac")
    peer_ap=site.register_device("TEST imported AP",kind="fit_ap")
    site.enroll_fit_ap(peer_ap,peer_ac)
    peer_address=site.register_management_address(peer_ap,"BACKUP","192.0.2.95")
    site.bind_source_device(SourceDeviceKey(source,generation,2),peer_ac)
    site.bind_source_device(SourceDeviceKey(source,generation,3),peer_ap)
    assert _publish_verified_fit_ap_optical(switch_scope,((
        peer_ap,peer_address,"GE1/0/1",peer_ac,source,generation,120,-9.5,-4.0,"unknown","unknown","c"*64,
    ),))
    budget=ResourceBudget()
    def new_owner(runtime):
        return ProductRuntimeOpticalCoordinator(runtime,"FIT_AP_OPTICAL",budget=budget,
            sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    def prepare(owner,token):
        selected=owner.prepare(f.ap,f.backup,token)
        owner.provide(token,selected,22,"fixture","synthetic")
    def app_for(runtime,owner,scheduler):
        app=FastAPI()
        app.add_middleware(DesktopSessionMiddleware,token="b"*32)
        view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
        install_persistent_fit_ap_optical_route(app,view,runtime.launch_id,runtime_owner=owner,scheduler=scheduler)
        install_persistent_trackside_ap_route(app,view,runtime.launch_id,runtime=runtime)
        return app
    path="/api/v2/integer/catalog/fit-ap-optical"
    params={"site_id":str(site.site_id),"requested_launch_id":f.launch,"fit_ap_id":str(f.ap),"address_id":str(f.backup)}
    headers={DESKTOP_SESSION_HEADER:"b"*32}

    def trackside(client, launch_id=f.launch, *, fit_ap_id=f.ap, **filters):
        response=client.get("/api/v2/integer/catalog/trackside-ap",params={
            "site_id":str(site.site_id),"requested_launch_id":launch_id,**filters,
        },headers=headers)
        assert response.status_code==200,response.text
        assert response.json()["facts_status"]=="available"
        return next((row for row in response.json()["items"] if row["fit_ap_id"]==fit_ap_id),None)

    def workbook_rows(client, launch_id, **scope):
        response=client.get("/api/v2/integer/catalog/trackside-ap/export",params={
            "site_id":str(site.site_id),"requested_launch_id":launch_id,**scope,
        },headers=headers)
        assert response.status_code==200,response.text[:200]
        with closing(load_workbook(BytesIO(response.content),read_only=True)) as workbook:
            return list(workbook["轨旁AP业务"].values)[1:],list(workbook["观测证据"].values)[1:]

    def assert_trackside_unavailable(client, launch_id=f.launch, *, port_available=False):
        row=trackside(client,launch_id)
        assert row["ap_optical_state"]=="unavailable",row
        assert row["ap_rx_power"] is None and row["ap_optical_observed_at_ns"] is None
        assert row["association_state"]=="reported_ip_match" and row["switch_device_id"]==switch
        # A disappeared pinned profile blocks port proof in the existing launch.
        port_time, link, switch_rx = ("110", "UP", -3.4) if port_available else (None, None, None)
        assert row["lldp_observed_at_ns"] == "100" and row["switch_port_observed_at_ns"] == port_time
        assert (row["link_status"], row["switch_rx_power"], row["updated_at"]) == (link, switch_rx, port_time or "100")
        assert trackside(client,launch_id,optical_state="unavailable")==row
        assert trackside(client,launch_id,optical_state="observed") is None
        assert trackside(client,launch_id,fit_ap_id=peer_ap)["ap_optical_state"]=="unavailable"
        assert trackside(client,launch_id,fit_ap_id=peer_ap,optical_state="observed") is None
        rows,evidence=workbook_rows(client,launch_id,mode="selected",selected_ids=str(f.ap))
        assert len(rows)==len(evidence)==1 and rows[0][7]==switch_rx and rows[0][10] is None
        assert evidence[0][4:9]==("reported_ip_match","unavailable","100",None,port_time)
        assert workbook_rows(client,launch_id,mode="filtered",ap_name=row["ap_name"],optical_state="observed")==([],[])

    pin_profile=profile._pin_raw_object

    def missing_profile(root, path, *args, **kwargs):
        if path==f.profile_path:
            raise FileNotFoundError(path)
        return pin_profile(root,path,*args,**kwargs)

    with monkeypatch.context() as absent:
        absent.setattr(profile,"_pin_raw_object",missing_profile)
        unconfigured=admission_module.ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,"f"*32)
        assert unconfigured.local_source_state()=="SETUP_REQUIRED"
        with open_catalog_collection_scheduler() as scheduler,TestClient(app_for(unconfigured,new_owner(unconfigured),scheduler)) as client:
            # An independently named source and a Dynamic row are not a peer
            # receipt. A cold runtime must not skip provenance verification.
            assert trackside(client,unconfigured.launch_id,fit_ap_id=peer_ap)["ap_optical_state"]=="unavailable"
            assert trackside(client,unconfigured.launch_id)["ap_optical_state"]=="not_observed"

    prepare(f.coordinator,"b"*32)
    with open_catalog_collection_scheduler() as scheduler,TestClient(app_for(f.runtime,f.coordinator,scheduler)) as client:
        first=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-optical-request":"b"*32})
        assert first.status_code==200 and first.json()["status"]=="observed",first.text
        first_task=int(first.json()["task_id"])
        assert client.get(path,params=params,headers=headers).json()["items"][0]["rx_dbm"]==-7.55
        observed=trackside(client,optical_state="observed")
        assert observed["ap_optical_state"]=="observed" and observed["ap_rx_power"]==-7.55
        with monkeypatch.context() as absent:
            absent.setattr(profile,"_pin_raw_object",missing_profile)
            assert_trackside_unavailable(client,port_available=False)
        with f.runtime.hold_site() as (native_site,_,__):
            prior=read_collection_raw_evidence(native_site,first_task)
        with monkeypatch.context() as absent:
            absent.setattr(profile,"_pin_raw_object",missing_profile)
            unconfigured=admission_module.ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,"f"*32)
            with TestClient(app_for(unconfigured,new_owner(unconfigured),scheduler)) as cold_client:
                assert trackside(cold_client,unconfigured.launch_id)["ap_rx_power"]==-7.55
                rows,evidence=workbook_rows(cold_client,unconfigured.launch_id,mode="selected",selected_ids=str(f.ap))
                assert rows[0][10]==-7.55 and evidence[0][5]=="observed"
                with closing(site._open("dynamic",writable=True)) as db,db:
                    db.execute("UPDATE fit_ap_optical_current SET rx_dbm=-2 WHERE fit_ap_id=?",(f.ap,))
                try:
                    assert_trackside_unavailable(cold_client,unconfigured.launch_id)
                finally:
                    with closing(site._open("dynamic",writable=True)) as db,db:
                        db.execute("UPDATE fit_ap_optical_current SET rx_dbm=-7.55 WHERE fit_ap_id=?",(f.ap,))
        with closing(site._open("dynamic",writable=True)) as db,db:
            old_evidence,old_rx=db.execute("SELECT evidence,rx_dbm FROM fit_ap_optical_current WHERE fit_ap_id=? AND address_id=?",(f.ap,f.backup)).fetchone()
            db.execute("UPDATE fit_ap_optical_current SET evidence=? WHERE fit_ap_id=? AND address_id=?",("0"*64,f.ap,f.backup))
        try:
            assert client.get(path,params=params,headers=headers).status_code==503
            assert_trackside_unavailable(client)
        finally:
            with closing(site._open("dynamic",writable=True)) as db,db:
                db.execute("UPDATE fit_ap_optical_current SET evidence=?,rx_dbm=? WHERE fit_ap_id=? AND address_id=?",(old_evidence,old_rx+1,f.ap,f.backup))
        try:
            assert client.get(path,params=params,headers=headers).status_code==503
            assert_trackside_unavailable(client)
        finally:
            with closing(site._open("dynamic",writable=True)) as db,db:
                db.execute("UPDATE fit_ap_optical_current SET rx_dbm=? WHERE fit_ap_id=? AND address_id=?",(old_rx,f.ap,f.backup))
        raw=site.directory/"raw"/prior[0].raw_locator
        raw.write_bytes(prior[1]+b"changed")
        try:
            assert_trackside_unavailable(client)
        finally:
            raw.write_bytes(prior[1])
        assert client.get(path,params=params,headers=headers).status_code==200
        publish=optical.publish_native_fit_ap_optical
        def commit_then_fail(projection, *, stop=None, admission=None):
            # Explicitly reproduce the previously split write so the cold-read
            # defense against historical unmatched Current data stays covered.
            assert admission is not None
            assert publish(projection, stop=stop) > 0
            raise OSError("injected optical post-projection interruption")
        monkeypatch.setattr(optical,"publish_native_fit_ap_optical",commit_then_fail)
        prepare(f.coordinator,"c"*32)
        failed=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-optical-request":"c"*32})
        assert failed.status_code==200 and failed.json()["status"]=="raw_only",failed.text
        failed_task=int(failed.json()["task_id"])
        with f.runtime.hold_site() as (native_site,_,__):
            assert read_collection_task(native_site,failed_task).state=="RAW_ONLY"
            retained=read_collection_raw_evidence(native_site,failed_task)
            assert retained[0].outcome=="RAW_ONLY"
        with closing(site._open("dynamic")) as db:
            assert db.execute("SELECT DISTINCT evidence FROM fit_ap_optical_current WHERE fit_ap_id=? AND address_id=?",
                (f.ap,f.backup)).fetchall()==[(retained[0].raw_receipt_sha256,)]
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained
    restart=admission_module.ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,"d"*32)
    cold=new_owner(restart)
    before={p:p.read_bytes() for p in site.directory.rglob("*") if p.is_file()}
    with open_catalog_collection_scheduler() as scheduler,TestClient(app_for(restart,cold,scheduler)) as client:
        assert_trackside_unavailable(client,restart.launch_id)
        response=client.get(path,params=params|{"requested_launch_id":restart.launch_id},headers=headers)
        assert response.status_code==503,response.text
        with restart.hold_site() as (native_site,_,__):
            assert read_collection_raw_evidence(native_site,first_task)==prior
            assert read_collection_raw_evidence(native_site,failed_task)==retained
    assert {p:p.read_bytes() for p in site.directory.rglob("*") if p.is_file()}==before
    # No automatic repair. Explicit new positive collection recovers Current.
    monkeypatch.setattr(optical,"publish_native_fit_ap_optical",publish)
    final=admission_module.ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,"e"*32)
    recovered=new_owner(final);prepare(recovered,"d"*32)
    query=params|{"requested_launch_id":final.launch_id}
    with open_catalog_collection_scheduler() as scheduler,TestClient(app_for(final,recovered,scheduler)) as client:
        third=client.post(path+"/collect",params=query,headers=headers|{"x-netconsole-optical-request":"d"*32})
        assert third.status_code==200 and third.json()["status"]=="observed",third.text
        third_task=int(third.json()["task_id"])
        with final.hold_site() as (native_site,_,__):
            third_proof=read_collection_raw_evidence(native_site,third_task)
        assert client.get(path,params=query,headers=headers).json()["items"][0]["rx_dbm"]==-7.55
        assert trackside(client,final.launch_id,optical_state="observed")["ap_rx_power"]==-7.55
        # Synthetic same-time unrelated terminal row must not be mistaken
        # for the receipt. Two matching receipt digests must be refused.
        with closing(site._open("history",writable=True)) as db,db:
            old_time,old_digest=db.execute("SELECT observed_at_ns,raw_receipt_sha256 FROM collection_history_index WHERE task_id=?",(first_task,)).fetchone()
            db.execute("UPDATE collection_history_index SET observed_at_ns=? WHERE task_id=?",(third_proof[0].observed_at_ns,first_task))
        try:
            assert client.get(path,params=query,headers=headers).status_code==200
            with closing(site._open("history",writable=True)) as db,db:
                db.execute("UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=?",(third_proof[0].raw_receipt_sha256,first_task))
            assert client.get(path,params=query,headers=headers).status_code==503
        finally:
            with closing(site._open("history",writable=True)) as db,db:
                db.execute("UPDATE collection_history_index SET observed_at_ns=?,raw_receipt_sha256=? WHERE task_id=?",(old_time,old_digest,first_task))
        assert client.get(path,params=query,headers=headers).status_code==200
        with final.hold_site() as (native_site,_,__):
            assert read_collection_raw_evidence(native_site,first_task)==prior
            assert read_collection_raw_evidence(native_site,failed_task)==retained
