"""Authenticated product switch route and actual isolated loopback Comware SSH."""

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import socket
from threading import Event, Thread
from types import SimpleNamespace

import paramiko
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_switch_lldp as switch
from netconsole.application.rail_transit import v2_switch_host_session as host
from netconsole.backend import v2_product_switch_lldp_approval as product
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
from netconsole.backend.v2_persistent_switch_lldp import install_persistent_switch_lldp_route
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage import v2_host_operator_approval as grants
from test_v2_fit_ap_host_session import _ComwareSimulator, _PASSWORD, _USER
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_persistent_switch_lldp import _END, _HEADER, _ROW, native_switch  # noqa: F401

_LAUNCH, _TOKEN = "a"*32, "b"*32
_HEADERS = {DESKTOP_SESSION_HEADER: _TOKEN}
_PATH = "/api/v2/integer/catalog/switch-lldp"


@pytest.fixture
def protected_switch(native_switch, monkeypatch, tmp_path):  # noqa: F811
    site, prepare, raw = native_switch
    prior = prepare(100)
    payload = raw.read_bytes()
    address = site.register_management_address(prior.request.device_id, "PRIMARY", "127.0.0.1")
    request = replace(prior.request, address_id=address)
    static_id = "19"*16
    slot = switch.ApprovedSwitchLldpSlot(
        prior.reservation, request, "127.0.0.1", prior.session_id, prior.dynamic_file_id,
        prior.raw_directory_id, prior.raw_file_id, prior.receipt_file_id, static_file_id=static_id,
    )
    raw.write_bytes(b"")
    raw.with_suffix(".receipt").write_bytes(b"")
    original = switch._publish_approved_empty_pair
    monkeypatch.setattr(switch, "_publish_approved_empty_pair", lambda *a, **kw: original(
        *a, **kw, write_and_flush=lambda path, data: path.write_bytes(data),
    ))
    monkeypatch.setattr(switch, "time_ns", lambda: 101)
    original_reserve = switch._reserve_persistent_v2_collector

    def reserve(actual, *, approved_static_file_id):
        if actual != slot.reservation or approved_static_file_id != static_id:
            raise PermissionError("Static approval changed")
        # Existing test lease checks original fixture object identity.
        return original_reserve(slot.reservation)

    monkeypatch.setattr(switch, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(product, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(product, "pin_persistent_windows_root", switch.pin_persistent_windows_root)
    monkeypatch.setattr(host, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    enrollment = slot.reservation.enrollment
    control = tmp_path / "synthetic-switch-control"
    evidence = control / "switch-lldp-evidence"
    evidence.mkdir(parents=True)
    control_id, evidence_id = "c"*32, "3"*32
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    selection = controls.ApprovedCatalogSelection(
        controls.TrustedCatalogReceiptLocation(control, enrollment.approved_root_volume_id, control_id), enrollment.site_id,
    )
    receipt = controls.ApprovedCatalogReceipt(
        enrollment.root, enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
        enrollment.site_id, 3, enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
    )
    grant_path = control / product._FILENAME
    profiles = {control: control_id, evidence: evidence_id}
    pinned = set()

    class Driver:
        def open_checked(self, path, _stack, **_options):
            if not path.is_file():
                raise FileNotFoundError(path)
            return path, SimpleNamespace(volume=int(receipt.root_volume_id, 16),
                                         file_id=bytes.fromhex("1"*32 if path == grant_path else "2"*32))

        def snapshot_length(self, path, limit):
            length = path.stat().st_size
            if length > limit:
                raise ValueError("synthetic bound exceeded")
            return length

        def read_snapshot(self, path, size):
            return path.read_bytes()[:size]

        def create_empty_raw_slot(self, path, stack):
            assert path.parent in pinned
            with path.open("xb"):
                pass
            return self.open_checked(path, stack)

    @contextmanager
    def protected(path):
        pinned.add(path)
        try:
            yield SimpleNamespace(api=Driver(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
                                  volume_id=receipt.root_volume_id, file_id=profiles[path])
        finally:
            pinned.discard(path)

    monkeypatch.setattr(product, "_protected_profile", protected)
    monkeypatch.setattr(grants, "_protected_profile", protected)
    monkeypatch.setattr(product, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    record = {
        "kind": product._KIND, "schema": 1, "site_id": str(receipt.site_id), "root_volume_id": receipt.root_volume_id,
        "root_file_id": receipt.root_file_id, "ready_marker_sha256": receipt.ready_marker_sha256,
        "static_snapshot_sha256": receipt.static_snapshot_sha256, "launch_id": _LAUNCH,
        "source_id": request.source_id, "generation_id": request.generation_id, "local_device_id": request.local_device_id,
        "device_id": request.device_id, "address_id": request.address_id, "role": request.role, "address": slot.approved_address,
        "session_id": slot.session_id, "guard_file_id": slot.reservation.guard_file_id, "static_file_id": static_id,
        "dynamic_file_id": slot.dynamic_file_id, "raw_directory_id": slot.raw_directory_id,
        "raw_file_id": slot.raw_file_id, "receipt_file_id": slot.receipt_file_id,
        "evidence_volume_id": receipt.root_volume_id, "evidence_file_id": evidence_id,
    }
    grant_path.write_bytes(product._wire(record))
    proof = evidence / f"switch-lldp-{site.site_id}-{slot.session_id}-consumed.proof"
    budget = ResourceBudget()

    def owner(**kwargs):
        return product.ProductSwitchLldpOwner(
            selection, receipt, _LAUNCH, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1), **kwargs,
        )

    def app(owner):
        instance = FastAPI()
        instance.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        install_persistent_switch_lldp_route(instance, view, _LAUNCH, owner=owner)
        return instance

    params = dict(site_id=str(site.site_id), requested_launch_id=_LAUNCH,
                  device_id=str(request.device_id), address_id=str(request.address_id))
    return SimpleNamespace(site=site, slot=slot, owner=owner, app=app, params=params, proof=proof, raw=raw,
                           record=record, grant_path=grant_path, payload=payload, pinned=pinned)


@pytest.mark.parametrize("output,count", [(_HEADER + _ROW + _END, 1), (_HEADER + _END, 0), (_HEADER, None)])
def test_owned_exact_route_persists_raw_before_projection_and_never_reuses(protected_switch, output, count):
    f = protected_switch
    calls = []

    class Session:
        host = f.slot.approved_address

        def send_command_timing(self, command, **options):
            assert f.proof.is_file()
            assert command == "display lldp neighbor-information list"
            calls.append(command)
            return output.decode()

    owner = f.owner(session=Session())
    with TestClient(f.app(owner)) as client:
        def collect(params=f.params, headers=_HEADERS, **kwargs):
            return client.post(_PATH + "/collect", params=params, headers=headers, **kwargs)

        assert collect(headers={}).status_code == 401
        assert collect(f.params | {"device_id": "99"}).status_code == 403
        assert collect(f.params | {"ip": "127.0.0.1"}).status_code == 400
        assert collect(json={"host": "127.0.0.1"}).status_code == 400
        assert not calls and not f.proof.exists()
        result = collect()
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["count"] == count and body["status"] == ("observed" if count is not None else "raw_only")
        if count is None:
            assert body["reason"] == "parse_failed"
        assert f.raw.read_bytes() == output
        saved = client.get(_PATH, params=f.params, headers=_HEADERS).json()
        assert saved["status"] == ("observed" if count is not None else "absent")
        assert len(saved["items"]) == (count or 0)
        assert collect().status_code == 403
        assert len(calls) == 1
    owner.request_shutdown()
    assert owner.shutdown_drained


def test_cancel_after_receiving_preserves_raw_as_cancelled_not_zero(protected_switch):
    f = protected_switch

    class Session:
        host = f.slot.approved_address

        def send_command_timing(self, *_a, **_kw):
            owner.request_shutdown()
            return (_HEADER + _END).decode()

    owner = f.owner(session=Session())
    with TestClient(f.app(owner)) as client:
        result = client.post(_PATH + "/collect", params=f.params, headers=_HEADERS)
    assert result.status_code == 200 and result.json()["reason"] == "cancelled"
    assert result.json()["count"] is None and f.raw.read_bytes() == _HEADER + _END
    assert owner.shutdown_drained
    from netconsole.repositories.v2_persistent_switch_lldp import read_switch_lldp_current

    read = read_switch_lldp_current(
        _ReadOnlySite(f.site.directory, f.site.site_id, Event()), device_id=f.slot.request.device_id,
        address_id=f.slot.request.address_id, limit=10, cursor=None,
    )
    assert read["status"] == "absent"


@pytest.fixture
def simulated_switch():
    listener = socket.socket()
    try:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
    except OSError:
        listener.close()
        pytest.skip("isolated SSH loopback unavailable")
    listener.settimeout(5)
    commands, faults = [], []
    done = Event()
    server = _ComwareSimulator()
    prompt = b"<TEST-SW>"

    def serve():
        transport = None
        try:
            conn, peer = listener.accept()
            assert peer[0] == "127.0.0.1"
            transport = paramiko.Transport(conn)
            transport.add_server_key(paramiko.RSAKey.generate(1024))
            transport.start_server(server=server)
            channel = transport.accept(4)
            assert channel is not None and server.shell.wait(3)
            channel.settimeout(1)
            channel.sendall(prompt)
            pending = b""
            while transport.is_active():
                try:
                    data = channel.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    break
                pending += data.replace(b"\r", b"\n")
                while b"\n" in pending:
                    line, pending = pending.split(b"\n", 1)
                    command = line.strip()
                    if not command:
                        channel.sendall(b"\r\n" + prompt)
                        continue
                    commands.append(command)
                    if command == b"display lldp neighbor-information list":
                        channel.sendall(_HEADER + _ROW + _END)
                    elif command == b"quit":
                        return
                    else:
                        channel.sendall(command + b"\r\n" + prompt)
        except (EOFError, OSError, paramiko.SSHException):
            pass
        except BaseException as exc:
            faults.append(exc)
        finally:
            if transport is not None:
                transport.close()
            listener.close()
            done.set()

    thread = Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield listener.getsockname()[1], commands, done
    finally:
        listener.close()
        thread.join(6)
        assert not thread.is_alive() and not faults


def test_product_host_real_loopback_comware_raw_dynamic_and_resource_release(protected_switch, simulated_switch):
    f, (port, commands, done) = protected_switch, simulated_switch
    credentials = []

    def provide(slot):
        assert slot == f.slot
        assert f.proof.exists()
        credentials.append(slot)
        return host.HostSwitchSshCredential(slot, port, _USER, _PASSWORD)

    owner = f.owner(credential_provider=provide)
    with TestClient(f.app(owner)) as client:
        response = client.post(_PATH + "/collect", params=f.params, headers=_HEADERS)
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "observed", f.raw.read_bytes()
        assert response.json()["count"] == 1
        result = client.get(_PATH, params=f.params, headers=_HEADERS).json()
        assert result["status"] == "observed" and len(result["items"]) == 1
    assert done.wait(3) and credentials == [f.slot]
    assert commands.count(b"display lldp neighbor-information list") == 1
    assert b"NEIGHBOR" in f.raw.read_bytes()
    raw_receipt = f.raw.with_suffix(".receipt").read_bytes()
    assert sha256(f.raw.read_bytes()).hexdigest().encode() in raw_receipt
    owner.request_shutdown()
    assert owner.shutdown_drained
