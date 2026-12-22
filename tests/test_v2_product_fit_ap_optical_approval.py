"""First-party optical operator route, using only isolated native handle fixtures."""

from contextlib import contextmanager
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_fit_ap_optical as optical
from netconsole.backend import v2_product_fit_ap_optical_approval as product
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
from netconsole.backend.v2_persistent_fit_ap_optical import install_persistent_fit_ap_optical_route
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage import v2_host_operator_approval as grants
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_persistent_fit_ap_optical import native_optics  # noqa: F401

_LAUNCH = "a"*32
_TOKEN = "b"*32
_PATH = "/api/v2/integer/catalog/fit-ap-optical"
_HEADERS = {DESKTOP_SESSION_HEADER: _TOKEN}


@pytest.fixture
def protected_optical(native_optics, monkeypatch, tmp_path):  # noqa: F811
    site, prepare, raw = native_optics
    approved = prepare(100)
    payload = raw.read_bytes()
    raw.write_bytes(b"")
    raw.with_suffix(".receipt").write_bytes(b"")
    original = optical._publish_approved_empty_pair
    monkeypatch.setattr(optical, "_publish_approved_empty_pair", lambda *args, **kw: original(
        *args, **kw, write_and_flush=lambda path, data: path.write_bytes(data),
    ))
    monkeypatch.setattr(optical, "time_ns", lambda: 101)
    original_reserve = optical._reserve_persistent_v2_collector

    def reserve(actual, *, approved_static_file_id):
        if actual != approved.target.reservation or approved_static_file_id != approved.static_file_id:
            raise ValueError("Static file differs from the independently approved identity")
        return original_reserve(approved.target.reservation, approved_static_file_id=approved_static_file_id)

    monkeypatch.setattr(optical, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(product, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(product, "pin_persistent_windows_root", optical.pin_persistent_windows_root)
    enrollment = approved.target.reservation.enrollment
    control = tmp_path / "synthetic-operator-control"
    evidence = control / "fit-ap-optical-evidence"
    evidence.mkdir(parents=True)
    control_id, evidence_id = "c"*32, "3"*32
    # Synthetic fixture only; production operator enrollment rejects TEST roots.
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    selection = controls.ApprovedCatalogSelection(
        controls.TrustedCatalogReceiptLocation(control, enrollment.approved_root_volume_id, control_id),
        enrollment.site_id,
    )
    receipt = controls.ApprovedCatalogReceipt(
        enrollment.root, enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
        enrollment.site_id, 3, enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
    )
    grant_path = control / product._FILENAME
    profiles = {control: control_id, evidence: evidence_id}
    pinned = set()

    class OperatorDriver:
        def open_checked(self, path, _stack, **_options):
            assert path.is_file()
            return path, SimpleNamespace(
                volume=int(receipt.root_volume_id, 16),
                file_id=bytes.fromhex("1"*32 if path == grant_path else "2"*32),
            )

        def snapshot_length(self, path, limit):
            length = path.stat().st_size
            if length > limit:
                raise ValueError("synthetic snapshot exceeded bound")
            return length

        def read_snapshot(self, path, size):
            return path.read_bytes()[:size]

        def create_empty_raw_slot(self, path, _stack):
            assert path.parent in pinned
            with path.open("xb"):
                pass
            return self.open_checked(path, _stack)

    @contextmanager
    def protected(path: Path):
        assert path in profiles
        pinned.add(path)
        try:
            yield SimpleNamespace(
                api=OperatorDriver(), acl=SimpleNamespace(check=lambda *_a, **_kw: None),
                volume_id=receipt.root_volume_id, file_id=profiles[path],
            )
        finally:
            pinned.discard(path)

    monkeypatch.setattr(product, "_protected_profile", protected)
    monkeypatch.setattr(grants, "_protected_profile", protected)
    monkeypatch.setattr(product, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    request = approved.capture.target
    record = {
        "kind": product._KIND, "schema": 1, "site_id": str(receipt.site_id), "root_volume_id": receipt.root_volume_id,
        "root_file_id": receipt.root_file_id, "ready_marker_sha256": receipt.ready_marker_sha256,
        "static_snapshot_sha256": receipt.static_snapshot_sha256, "launch_id": _LAUNCH,
        "source_id": request.target.source_id, "generation_id": request.target.generation_id,
        "controller_local_id": request.controller.local_device_id, "target_local_id": request.target.local_device_id,
        "ac_id": request.ac_id, "fit_ap_id": request.fit_ap_id, "address_id": request.address_id,
        "role": request.role, "address": approved.target.approved_address,
        "session_id": approved.capture.session_id, "sequence": approved.capture.sequence,
        "guard_file_id": approved.target.reservation.guard_file_id, "static_file_id": approved.static_file_id,
        "dynamic_file_id": approved.dynamic_file_id, "raw_directory_id": approved.raw_directory_id,
        "raw_file_id": approved.raw_file_id, "receipt_file_id": approved.receipt_file_id,
        "evidence_volume_id": receipt.root_volume_id, "evidence_file_id": evidence_id,
    }
    grant_path.write_bytes(product._canonical(record))
    calls = []
    budget = ResourceBudget()
    proof = evidence / f"fit-ap-optical-{site.site_id}-{approved.capture.session_id}-{approved.capture.sequence}-consumed.proof"

    class Session:
        host = approved.target.approved_address
        output = payload
        def on_read(self):
            pass

        def send_command_timing(self, command, **options):
            assert proof.is_file() and pinned == {control, evidence}
            assert command == "display transceiver diagnosis interface"
            assert options == dict(read_timeout=12, last_read=2, strip_prompt=False, strip_command=False)
            calls.append(command)
            self.on_read()
            return self.output.decode("utf-8")

    session = Session()

    def owner():
        return product.ProductFitApOpticalOwner(
            selection, receipt, _LAUNCH, session=session, budget=budget,
            sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
        )

    def app(owner):
        instance = FastAPI()
        instance.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        install_persistent_fit_ap_optical_route(instance, view, _LAUNCH, owner=owner)
        return instance

    params = dict(site_id=str(site.site_id), requested_launch_id=_LAUNCH,
                  fit_ap_id=str(request.fit_ap_id), address_id=str(request.address_id))
    return SimpleNamespace(
        owner=owner, app=app, params=params, record=record, grant_path=grant_path,
        calls=calls, session=session, raw=raw, proof=proof, selection=selection, receipt=receipt,
        slot=approved, payload=payload,
    )


def test_real_product_post_scope_raw_publish_live_read_and_one_use(protected_optical):
    f = protected_optical
    owner = f.owner()
    assert owner.live_static_enrollment.catalog.site_id == f.receipt.site_id
    assert not f.calls and not f.proof.exists()
    with TestClient(f.app(None)) as client:
        assert client.post(f"{_PATH}/collect", params=f.params, headers=_HEADERS).status_code == 403
    with TestClient(f.app(owner)) as client:
        def collect(params=f.params, headers=_HEADERS, **kwargs):
            return client.post(f"{_PATH}/collect", params=params, headers=headers, **kwargs)

        assert collect(headers={}).status_code == 401
        assert collect(f.params | {"address": "192.0.2.99"}).status_code == 400
        assert collect(f.params | {"address_id": "999"}).status_code == 403
        assert collect(f.params | {"requested_launch_id": "c"*32}).status_code == 409
        assert collect(json={"host": "192.0.2.99"}).status_code == 400
        assert not f.calls and not f.proof.exists()
        response = collect()
        assert response.status_code == 200 and response.json()["status"] == "observed"
        assert response.json()["count"] == 1
        assert f.raw.read_bytes() == f.payload and f.proof.is_file()
        result = client.get(_PATH, params=f.params, headers=_HEADERS)
        assert result.status_code == 200, result.text
        assert result.json()["items"][0]["rx_dbm"] == -7.55
        assert result.json()["items"][0]["observed_at_ns"] == "101"
        assert collect().status_code == 403
    # Another owner on the same launch cannot recreate the durable consumption proof.
    with TestClient(f.app(f.owner())) as client:
        assert client.post(f"{_PATH}/collect", params=f.params, headers=_HEADERS).status_code == 503
    assert len(f.calls) == 1


@pytest.mark.parametrize("change", [
    {"launch_id": "c"*32}, {"static_snapshot_sha256": "0"*64}, {"guard_file_id": "e"*32},
    {"target_local_id": 10}, {"address": "192.0.2.99"}, {"unexpected": "path"},
    {"evidence_file_id": "c"*32},
])
def test_optical_fixed_grant_rejects_wrong_launch_identity_and_scope(protected_optical, change):
    f = protected_optical
    f.grant_path.write_bytes(product._canonical(f.record | change))
    with pytest.raises((ValueError, PermissionError)):
        f.owner()
    assert not f.calls and not f.proof.exists()


def test_optical_revoked_grant_prevents_touching_slot(protected_optical):
    f = protected_optical
    owner = f.owner()
    f.grant_path.write_bytes(product._canonical(f.record | {"sequence": 2}))
    with TestClient(f.app(owner)) as client:
        assert client.post(f"{_PATH}/collect", params=f.params, headers=_HEADERS).status_code == 403
    assert not f.calls and not f.proof.exists() and f.raw.read_bytes() == b""


def test_optical_product_shutdown_during_reply_retains_raw_not_facts(protected_optical):
    f = protected_optical
    owner = f.owner()
    f.session.on_read = owner.request_shutdown
    with TestClient(f.app(owner)) as client:
        response = client.post(f"{_PATH}/collect", params=f.params, headers=_HEADERS)
        assert response.status_code == 200 and response.json()["status"] == "raw_only"
        assert response.json()["count"] is None and f.raw.read_bytes() == f.payload
        assert client.get(_PATH, params=f.params, headers=_HEADERS).json()["items"] == []


def test_optical_static_file_pin_mismatch_prevents_capture(protected_optical):
    f = protected_optical
    f.grant_path.write_bytes(product._canonical(f.record | {"static_file_id": "5"*32}))
    with TestClient(f.app(f.owner())) as client:
        assert client.post(f"{_PATH}/collect", params=f.params, headers=_HEADERS).status_code == 503
    assert not f.calls and f.raw.read_bytes() == b""


@pytest.mark.parametrize("payload", [b"No transceiver module is present.\r\n", b"% Unrecognized command.\r\n"])
def test_optical_product_failed_reply_is_not_zero_collection(protected_optical, payload):
    f = protected_optical
    f.session.output = payload
    with TestClient(f.app(f.owner())) as client:
        response = client.post(f"{_PATH}/collect", params=f.params, headers=_HEADERS)
        assert response.status_code == 503
        assert client.get(_PATH, params=f.params, headers=_HEADERS).json()["items"] == []
    assert f.raw.read_bytes() == payload and f.raw.with_suffix(".receipt").read_bytes()
