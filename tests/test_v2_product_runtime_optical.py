"""Runtime FIT-AP ordinary parent selection, real SQLite/Raw; native handles emulated."""
from contextlib import closing, contextmanager
from hashlib import sha256
from io import StringIO
import json
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_fit_ap_optical as optical
from netconsole.backend import v2_product_fit_ap_optical_approval as fixed
from netconsole.backend import v2_product_runtime_admission as admission_module
from netconsole.backend import v2_product_local_source as profile
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
from netconsole.backend.v2_persistent_fit_ap_optical import install_persistent_fit_ap_optical_route
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401


@pytest.fixture
def ordinary(enrolled_fit_ap, monkeypatch, tmp_path):  # noqa: F811
    site, old, _, keys, _, backup, other_address = enrolled_fit_ap
    enrollment = old.reservation.enrollment
    from netconsole.storage import v2_catalog_operator_receipt as controls
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    control_dir = tmp_path / "ordinary-control"
    control_dir.mkdir()
    (site.directory / admission_module._GUARD).touch()
    source = keys[0].source_id
    name = "local-collector:fixture"
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("UPDATE sources SET name=? WHERE source_id=?", (name, source))
    identity = lambda path: sha256(str(path).encode()).digest()[:16]
    receipt = ApprovedCatalogReceipt(
        enrollment.root, enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
        site.site_id, 3, enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
    )
    selection = ApprovedCatalogSelection(
        TrustedCatalogReceiptLocation(control_dir, enrollment.approved_root_volume_id, identity(control_dir).hex()),
        site.site_id,
    )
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

    def native(file_id):
        return SimpleNamespace(api=Driver(), acl=SimpleNamespace(check=lambda *_a, **_kw: None),
                               file_id=file_id, volume_id=enrollment.approved_root_volume_id)

    @contextmanager
    def root_pin(path):
        assert path == enrollment.root
        yield native(enrollment.approved_root_file_id)

    @contextmanager
    def protected(path):
        assert path == control_dir
        yield native(identity(control_dir).hex())

    @contextmanager
    def reserve(reservation, *, approved_static_file_id, **_kw):
        assert reservation.enrollment == enrollment and approved_static_file_id == identity(site.directory / "static.sqlite3").hex()
        view = _ReadOnlySite(site.directory, site.site_id, Event())
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(admission_module, "read_approved_catalog_receipt", lambda *_a, **_kw: receipt)
    monkeypatch.setattr(admission_module, "pin_persistent_windows_root", root_pin)
    monkeypatch.setattr(admission_module, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(admission_module, "_write_marker_handle", lambda path, payload: path.write_bytes(payload))
    monkeypatch.setattr(profile, "_protected_profile", protected)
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
    profile_path = control_dir / profile._FILENAME
    profile_path.write_bytes(profile._wire(profile._metadata(initial) | {
        "source_id": source, "generation_id": keys[0].generation_id, "name": name,
    }))
    runtime = admission_module.ProductRuntimeAdmission(selection, receipt, launch)
    payload = (
        b"GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
        b"Current diagnostic parameters:\r\n"
        b"Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
        b"43       3.31       6.10     -7.55         -6.09\r\n"
    )
    calls = []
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
    def private(message):
        assert runtime_finite_private_command(
            message, coordinators={"FIT_AP_OPTICAL": coordinator},
            site_id=site.site_id, launch_id=launch, running=lambda: True, output=output,
        )
        assert message == {}
        return json.loads(output.getvalue().splitlines()[-1])
    yield SimpleNamespace(site=site, runtime=runtime, coordinator=coordinator, calls=calls,
        payload=payload, host=host, private=private, launch=launch, ap=old.request.fit_ap_id,
        backup=backup, other_address=other_address, output=output, profile_path=profile_path)


def test_ordinary_optical_parent_selection_raw_current_history_and_cancel(ordinary):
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
            assert client.post(path + "/collect", params=params, headers=headers).status_code == 403
            assert client.post(path + "/collect", params=params | {"address_id": str(f.other_address)},
                               headers=headers | {"x-netconsole-optical-request": dispatch}).status_code == 403
            assert not f.calls
            result = client.post(path + "/collect", params=params, headers=headers | {"x-netconsole-optical-request": dispatch})
            assert result.status_code == 200, result.text
            assert result.json()["status"] == "observed"
            task_id = int(result.json()["task_id"])
            assert f.calls == ["display transceiver diagnosis interface", "closed"]
            evidence = f.coordinator.read_collection_evidence(task_id)
            assert evidence.payload == f.payload and evidence.item.role == "BACKUP" and evidence.task.state == "COMPLETED"
            assert client.get(path, params=params, headers=headers).json()["items"][0]["rx_dbm"] == -7.55
            assert client.post(path + "/collect", params=params, headers=headers | {"x-netconsole-optical-request": dispatch}).status_code == 403
    assert prepare("f" * 32, f.backup)["status"] == "prepared"
    cancelled = f.private({"command": "cancel-runtime-collection", "operation": "fit-ap", "request_id": "f"*32,
                           "site_id": str(f.site.site_id), "launch_id": f.launch})
    assert cancelled["status"] == "cancelled"
    assert f.coordinator.task_snapshot()["tasks"][0]["state"] == "CANCELLED"
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained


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
            assert client.get(path, params=params, headers=headers).json()["items"] == []
    assert f.calls == ["display transceiver diagnosis interface", "closed"]
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained
