"""Authenticated product switch route and actual isolated loopback Comware SSH."""

from contextlib import closing, contextmanager
from dataclasses import replace
from hashlib import sha256
import socket
import sqlite3
from threading import Event, Thread, current_thread
from types import SimpleNamespace

import paramiko
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_switch_lldp as switch
from netconsole.application.rail_transit import v2_switch_host_session as host
from netconsole.backend import v2_product_switch_lldp_approval as product
from netconsole.backend.v2_catalog_switch_collection_service import CatalogSwitchCollectionService
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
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

    with open_catalog_collection_scheduler() as scheduler:
        def app(owner):
            instance = FastAPI()
            instance.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
            view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
            install_persistent_switch_lldp_route(instance, view, _LAUNCH, owner=owner, scheduler=scheduler)
            return instance

        params = dict(site_id=str(site.site_id), requested_launch_id=_LAUNCH,
                      device_id=str(request.device_id), address_id=str(request.address_id))
        yield SimpleNamespace(site=site, slot=slot, owner=owner, app=app, params=params, proof=proof, raw=raw,
                               record=record, grant_path=grant_path, payload=payload, pinned=pinned,
                               selection=selection, receipt=receipt, budget=budget, scheduler=scheduler)


def test_queue_expiry_does_not_claim_or_collect_approved_switch_after_deadline(protected_switch, monkeypatch):
    from netconsole.backend import v2_persistent_collection_admission as admission

    f = protected_switch
    entering, release = Event(), Event()
    reads = []

    class Session:
        host = f.slot.approved_address

        def send_command_timing(self, command, **_options):
            reads.append(command)
            return (_HEADER + _ROW + _END).decode()

    owner = f.owner(session=Session())
    state, blocker = f.scheduler.submit(
        "blocked", "other-device", lambda stop: (entering.set(), release.wait(3)),
    )
    assert state == "ACCEPTED" and blocker is not None
    assert entering.wait(2)
    monkeypatch.setattr(admission, "_QUEUE_START_SECONDS", .05)
    try:
        with TestClient(f.app(owner)) as client:
            response = client.post(_PATH + "/collect", params=f.params, headers=_HEADERS)
            assert response.status_code == 503
            assert "queue start deadline" in response.json()["detail"]
            assert owner.last_task_id is None and not reads
            assert not f.proof.exists() and f.raw.read_bytes() == b""
            assert f.scheduler.pending_count == 0
            release.set()
            assert blocker.result(timeout=2) == (None, True)
            # Exact native owner grant was not consumed by queue expiry.
            monkeypatch.setattr(admission, "_QUEUE_START_SECONDS", 5)
            response = client.post(_PATH + "/collect", params=f.params, headers=_HEADERS)
            assert response.status_code == 200 and response.json()["status"] == "observed"
            assert len(reads) == 1 and f.raw.read_bytes()
    finally:
        release.set()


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
        task_id = int(body["task_id"])
        expected_state = "COMPLETED" if count is not None else "RAW_ONLY"
        with closing(sqlite3.connect(f.site.directory / "tasks.sqlite3")) as db:
            assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone() == (expected_state,)
            assert db.execute("SELECT operation FROM collection_admissions WHERE task_id=?", (task_id,)).fetchone() == ("SWITCH_LLDP",)
        with closing(sqlite3.connect(f.site.directory / "history.sqlite3")) as db:
            assert db.execute("SELECT outcome,raw_locator FROM collection_history_index WHERE task_id=?", (task_id,)).fetchone() == (
                "OBSERVED" if count is not None else "RAW_ONLY", f"switch_lldp/session-{f.slot.session_id}/1.raw",
            )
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


def test_fixed_child_exact_stop_cancels_running_lldp_and_preserves_raw(protected_switch):
    from concurrent.futures import ThreadPoolExecutor

    f = protected_switch
    entered, release = Event(), Event()

    class Session:
        host = f.slot.approved_address

        def send_command_timing(self, command, **_options):
            assert command == "display lldp neighbor-information list"
            entered.set()
            assert release.wait(5)
            return (_HEADER + _ROW + _END).decode()

    owner = f.owner(session=Session())
    view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
    child_service = CatalogSwitchCollectionService(view, f.scheduler)
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    install_persistent_switch_lldp_route(
        app, view, _LAUNCH, owner=owner, scheduler=f.scheduler, child_service=child_service,
    )
    collect_path = _PATH + "/collect"
    stop_path = _PATH + "/collect/stop"
    dispatch = "d" * 32
    headers = _HEADERS | {"x-netconsole-switch-request": dispatch}
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as workers:
        pending = workers.submit(client.post, collect_path, params=f.params, headers=headers)
        try:
            assert entered.wait(5)
            assert client.post(stop_path, params=f.params, headers=_HEADERS | {
                "x-netconsole-switch-request": "e" * 32,
            }).status_code == 403
            wrong_scope = f.params | {"address_id": str(f.slot.request.address_id + 1)}
            assert client.post(stop_path, params=wrong_scope, headers=headers).status_code == 403
            stopping = client.post(stop_path, params=f.params, headers=headers)
            assert stopping.status_code == 202, stopping.text
            assert stopping.json()["drain"] == "DRAIN_PENDING"
            assert int(stopping.json()["device_id"]) == f.slot.request.device_id
        finally:
            release.set()
        collected = pending.result(timeout=5)
        assert collected.status_code == 200, collected.text
        result = collected.json()
        assert result["status"] == "raw_only"
        task_id = int(result["task_id"])
        drained = client.post(stop_path, params=f.params, headers=headers)
        assert drained.status_code == 200, drained.text
        assert drained.json()["drain"] == "DRAINED"
        assert drained.json()["state"] == "CANCELLED"
        assert int(drained.json()["task_id"]) == task_id
        assert drained.json()["raw_receipt_sha256"] == result["raw_receipt_sha256"]
        with closing(sqlite3.connect(f.site.directory / "tasks.sqlite3")) as db:
            assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone() == ("CANCELLED",)
        with closing(sqlite3.connect(f.site.directory / "history.sqlite3")) as db:
            assert db.execute("SELECT outcome,session_id,raw_locator FROM collection_history_index WHERE task_id=?", (task_id,)).fetchone() == (
                "CANCELLED", f.slot.session_id, f"switch_lldp/session-{f.slot.session_id}/1.raw",
            )
        assert f.raw.read_bytes() == (_HEADER + _ROW + _END)
    view.closed.set()


def test_fixed_child_dispatch_releases_completed_owners_and_keeps_bounded_readback(protected_switch, monkeypatch):
    import gc
    import weakref
    from types import SimpleNamespace

    from netconsole.backend import v2_catalog_switch_collection_service as child_module

    f = protected_switch
    view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
    child_service = CatalogSwitchCollectionService(view, f.scheduler)
    references = []

    class FixedOwner:
        def __init__(self, device_id, address_id, session_id, task_id):
            self.request = SimpleNamespace(site_id=f.site.site_id, device_id=device_id, address_id=address_id)
            self._grant = SimpleNamespace(slot=SimpleNamespace(session_id=session_id))
            self.last_task_id = task_id
            self._readback = SimpleNamespace(
                admission=SimpleNamespace(task_id=task_id, session_id=session_id, operation="SWITCH_LLDP",
                                          device_id=device_id, address_id=address_id),
                outcome="OBSERVED", count=0, receipt_sha256="a" * 64,
            )

        def read_collection_evidence(self, task_id):
            return SimpleNamespace(item=SimpleNamespace(
                task_id=task_id, session_id=self._grant.slot.session_id, operation="SWITCH_LLDP",
                device_id=self.request.device_id, address_id=self.request.address_id, outcome="OBSERVED",
                fact_count=0, raw_receipt_sha256="a" * 64,
            ))

    monkeypatch.setattr(child_module, "run_native_finite_ssh_collection", lambda *_args, **_kwargs: None)
    for index in range(child_module._FIXED_TERMINAL_LIMIT + 2):
        device_id = f.slot.request.device_id + index
        address_id = f.slot.request.address_id + index
        session_id = f.slot.session_id + index
        task_id = 7000 + index
        dispatch = f"{index + 1:032x}"
        owner = FixedOwner(device_id, address_id, session_id, task_id)
        reference = weakref.ref(owner)
        child_service.run_fixed("SWITCH_LLDP", owner, dispatch)
        assert child_service._fixed_dispatches == {}
        assert child_service.cancel_fixed("SWITCH_LLDP", device_id, address_id, dispatch) == {
            "state": "COMPLETED", "outcome": "OBSERVED", "task_id": task_id,
            "session_id": session_id, "fact_count": 0, "raw_receipt_sha256": "a" * 64,
            "drain": "DRAINED",
        }
        references.append(reference)
        del owner
    gc.collect()
    assert all(reference() is None for reference in references)
    assert len(child_service._fixed_terminal) == child_module._FIXED_TERMINAL_LIMIT
    with pytest.raises(PermissionError):
        child_service.cancel_fixed("SWITCH_LLDP", f.slot.request.device_id, f.slot.request.address_id, f"{1:032x}")
    view.closed.set()


@pytest.mark.parametrize("postcommit", [False, True])
def test_lldp_terminal_failure_keeps_durable_current_and_raw(protected_switch, monkeypatch, postcommit):
    from netconsole.repositories import v2_persistent_collection_tasks as tasks

    f = protected_switch
    request = f.slot.request
    old = (100, "a" * 64, "[]")
    with closing(sqlite3.connect(f.site.directory / "dynamic.sqlite3")) as db, db:
        db.execute(
            "INSERT INTO switch_lldp_current(device_id,address_id,source_id,generation_id,"
            "observed_at_ns,evidence,neighbors_json) VALUES (?,?,?,?,?,?,?)",
            (request.device_id, request.address_id, request.source_id, request.generation_id, *old),
        )

    class Session:
        host = f.slot.approved_address

        def send_command_timing(self, *_args, **_kwargs):
            return (_HEADER + _ROW + _END).decode()

    commit = tasks._commit_collection_finish

    def fail_observed(db, site, admission, **fields):
        commit(db, site, admission, **fields)
        if fields["outcome"] == "OBSERVED":
            raise sqlite3.OperationalError("injected terminal failure before COMMIT")

    witness = []
    publish = product.publish_native_switch_lldp

    def record_projection(projection, *, admission):
        witness.append((projection, admission))
        result = publish(projection, admission=admission)
        if postcommit:
            raise OSError("injected interruption after COMMIT")
        return result

    if not postcommit:
        monkeypatch.setattr(tasks, "_commit_collection_finish", fail_observed)
    monkeypatch.setattr(product, "publish_native_switch_lldp", record_projection)
    owner = f.owner(session=Session())
    with TestClient(f.app(owner)) as client:
        response = client.post(_PATH + "/collect", params=f.params, headers=_HEADERS)
    if postcommit:
        assert response.status_code == 503, response.text
    else:
        assert response.status_code == 200, response.text
        assert (response.json()["status"], response.json()["reason"], response.json()["count"]) == (
            "raw_only", "not_published", None,
        )
    approval, admission = witness[0]
    with closing(sqlite3.connect(f.site.directory / "dynamic.sqlite3")) as db:
        saved = db.execute("SELECT observed_at_ns,evidence,neighbors_json FROM switch_lldp_current").fetchone()
    if postcommit:
        assert saved[:2] == (approval.observed_at_ns, approval.receipt_sha256)
    else:
        assert saved == old
    view = _ReadOnlySite(f.site.directory, f.site.site_id, Event())
    item, raw, receipt = tasks.read_collection_raw_evidence(view, admission.task_id)
    task = tasks.read_collection_task(view, admission.task_id)
    assert (task.state, item.outcome, item.fact_count) == (
        ("COMPLETED", "OBSERVED", 1) if postcommit else ("RAW_ONLY", "RAW_ONLY", None)
    )
    assert (item.observed_at_ns, item.raw_receipt_sha256, item.raw_file_id, item.receipt_file_id, item.raw_locator) == (
        approval.observed_at_ns, approval.receipt_sha256, approval.raw_file_id, approval.receipt_file_id,
        f"switch_lldp/session-{approval.session_id}/1.raw",
    )
    assert raw == _HEADER + _ROW + _END and sha256(receipt).hexdigest() == approval.receipt_sha256
    assert owner.read_collection_evidence(admission.task_id).payload == raw
    if not postcommit:
        monkeypatch.setattr(tasks, "_commit_collection_finish", commit)
        assert publish(approval, admission=admission) == 1
        assert publish(approval, admission=admission) == 1
        assert tasks.read_collection_task(view, admission.task_id).state == "COMPLETED"
        assert tasks.read_collection_raw_evidence(view, admission.task_id)[1:] == (raw, receipt)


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


def test_fixed_lldp_owner_rejects_same_identity_dynamic_tamper(protected_switch):
    f = protected_switch

    class Session:
        host = f.slot.approved_address

        def send_command_timing(self, *_args, **_kwargs):
            return (_HEADER + _ROW + _END).decode()

    owner = f.owner(session=Session())
    with TestClient(f.app(owner)) as client:
        collected = client.post(_PATH + "/collect", params=f.params, headers=_HEADERS)
        assert collected.status_code == 200 and collected.json()["status"] == "observed"
        with closing(sqlite3.connect(f.site.directory / "dynamic.sqlite3")) as db, db:
            db.execute("UPDATE switch_lldp_current SET neighbors_json=? WHERE device_id=? AND address_id=?",
                       ('[{\"local_interface\":\"TAMPERED\"}]', f.slot.request.device_id, f.slot.request.address_id))
        current = client.get(_PATH, params=f.params, headers=_HEADERS)
        assert current.status_code == 503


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


@pytest.fixture
def switch_product_child(protected_switch, monkeypatch, tmp_path):
    """Actual product factory, fixed child handoff and real Catalog FastAPI without HTTP listener."""
    from io import StringIO

    from netconsole.backend import v2_persistent_catalog as catalog
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.backend import v2_persistent_product_child as product_child
    from netconsole.backend.v2_product_host_approval import ProductCollectorApprovalProvider

    f = protected_switch
    enrollment = f.slot.reservation.enrollment
    launch = [_LAUNCH]

    @contextmanager
    def scope(actual, *, live=False):
        assert actual == enrollment
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",)) if live else (
            _ReadOnlySite(f.site.directory, f.site.site_id, Event())
        )
        try:
            yield view
        finally:
            view.closed.set()

    @contextmanager
    def live_scope(actual):
        assert actual.approved_static_file_id == f.slot.static_file_id
        with scope(actual.catalog, live=True) as view:
            yield view

    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", live_scope)
    monkeypatch.setattr(catalog, "open_pinned_catalog_scope", scope)
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda *_: f.selection)
    monkeypatch.setattr(child, "read_approved_catalog_receipt", lambda *_a, **_k: f.receipt)
    monkeypatch.setattr(child, "read_fixed_catalog_roster", lambda *_: {})
    monkeypatch.setattr(child, "consume_product_native_launch", lambda *_: launch[0])
    wire = {"schema": 1, "profile": "persistent-readonly", "session_token": _TOKEN,
            "launch_id": _LAUNCH, "operator_directory": str(tmp_path / "NetConsole-V2-Operator")}

    def exercise(callback, *, native_launch=True, session=None, credential_provider=None, prompt_mode=False):
        launch[0] = _LAUNCH if native_launch else None
        provider = ProductCollectorApprovalProvider(**(
            dict(switch_lldp_session=session, switch_lldp_credential_provider=credential_provider,
                 switch_lldp_budget=f.budget, switch_lldp_sample=lambda: ResourceSample(f.budget.disk_soft_bytes + 1))
            if session is not None or credential_provider is not None else {}
        ))
        entered = []

        @contextmanager
        def owner_before_socket(actual, **kwargs):
            entered.append(kwargs)
            with catalog.open_v2_persistent_catalog(actual, **kwargs) as app:
                callback(app, kwargs)
            raise RuntimeError("TEST stops before real product HTTP listener")
            yield  # pragma: no cover

        monkeypatch.setattr(product_child, "serve_from_parent", lambda control, output, **kwargs:
                            child.serve_from_parent(control, output, app_owner=owner_before_socket, **kwargs))
        out = StringIO()
        assert product_child.serve_product_from_parent(
            StringIO(product._wire(wire).decode() + "\n"), out, product_approval_provider=None if prompt_mode else provider,
        ) == 1  # controlled fixture abort before binding the HTTP listener
        assert len(entered) == 1 and out.getvalue() == '{"event":"startup-blocked"}\n'

    return f, exercise


def test_actual_product_child_switch_loopback_finite_post_get_and_shutdown(switch_product_child, simulated_switch, monkeypatch):
    f, exercise = switch_product_child
    port, commands, done = simulated_switch
    asked = []
    dispatch_threads = []

    def credentials(slot):
        assert slot == f.slot and f.proof.is_file()
        asked.append(slot)
        dispatch_threads.append(current_thread().name)
        return host.HostSwitchSshCredential(slot, port, _USER, _PASSWORD)

    def callback(app, kwargs):
        owner = kwargs["switch_lldp_owner"]
        assert type(owner) is product.ProductSwitchLldpOwner
        assert kwargs["live_static_enrollment"] == owner.live_static_enrollment
        assert not asked
        with TestClient(app) as client:
            response = client.post(_PATH + "/collect", params=f.params, headers=_HEADERS)
            assert response.status_code == 200 and response.json()["status"] == "observed"
            assert response.json()["count"] == 1
            result = client.get(_PATH, params=f.params, headers=_HEADERS)
            assert result.status_code == 200 and len(result.json()["items"]) == 1
            # Follow the actual Electron caller's Tasks -> History -> Raw read
            # sequence while the formal Catalog owns only a Static lease.
            task_id = response.json()["task_id"]
            scope = {"site_id": f.params["site_id"], "requested_launch_id": _LAUNCH}
            task_path = f"/api/v2/integer/collection-tasks/{task_id}"
            raw_path = f"/api/v2/integer/collection-history/{task_id}/raw"
            history_path = "/api/v2/integer/collection-history"
            history_scope = f.params | {"operation": "SWITCH_LLDP"}
            task = client.get(task_path, params=scope, headers=_HEADERS)
            assert task.status_code == 200 and task.json()["state"] == "COMPLETED"
            history = client.get(history_path, params=history_scope, headers=_HEADERS)
            assert history.status_code == 200 and len(history.json()["items"]) == 1
            item = history.json()["items"][0]
            assert str(item["task_id"]) == str(task_id) and item["outcome"] == "OBSERVED"
            raw = client.get(raw_path, params=scope, headers=_HEADERS)
            assert raw.status_code == 200 and raw.content == f.raw.read_bytes()
            assert client.get(task_path, params=scope).status_code == 401
            unrelated = str(int(task_id) + 1)
            assert client.get(f"/api/v2/integer/collection-tasks/{unrelated}", params=scope,
                              headers=_HEADERS).status_code == 403
            assert client.get(f"/api/v2/integer/collection-history/{unrelated}/raw", params=scope,
                              headers=_HEADERS).status_code == 403
            assert client.get(history_path, params=history_scope | {"device_id": "99"},
                              headers=_HEADERS).status_code == 403
            assert client.get(history_path, params=history_scope | {"operation": "FIT_AP_OPTICAL"},
                              headers=_HEADERS).status_code == 403
            after = str(int(item["observed_at_ns"]) + 1)
            assert client.get(history_path, params=history_scope | {"after_observed_at_ns": after},
                              headers=_HEADERS).json()["items"] == []

            # Existing bytes alone are not authority after a domain identity
            # replacement; force the synthetic NTFS driver to return another
            # identity on reopen and ensure all readback fails closed.
            original_pin = product.pin_persistent_windows_root

            @contextmanager
            def changed_index(path):
                with original_pin(path) as root:
                    original_open = root.api.open_checked

                    def open_changed(candidate, *args, **kwargs):
                        handle, identity = original_open(candidate, *args, **kwargs)
                        if candidate.name == "tasks.sqlite3":
                            identity = SimpleNamespace(volume=identity.volume, file_id=b"z"*16)
                        return handle, identity

                    root.api.open_checked = open_changed
                    yield root

            with monkeypatch.context() as changed:
                changed.setattr(product, "pin_persistent_windows_root", changed_index)
                assert client.get(task_path, params=scope, headers=_HEADERS).status_code == 403
                assert client.get(history_path, params=history_scope, headers=_HEADERS).status_code == 403
                assert client.get(raw_path, params=scope, headers=_HEADERS).status_code == 403
        app.state.request_quick_ping_shutdown()
        assert app.state.probe_owned_shutdown() == "closed"

    exercise(callback, credential_provider=credentials)
    assert done.wait(3) and asked == [f.slot]
    assert dispatch_threads == ["v2-collection-0"]
    assert commands.count(b"display lldp neighbor-information list") == 1
    assert b"NEIGHBOR" in f.raw.read_bytes()


def test_actual_product_unattended_status_shows_queued_owner_without_task(switch_product_child, monkeypatch):
    from time import monotonic, sleep
    from netconsole.backend import v2_persistent_catalog as catalog

    f, exercise = switch_product_child
    entering, release_queue, receiving, release_read = Event(), Event(), Event(), Event()
    original_scheduler = catalog.open_catalog_collection_scheduler

    @contextmanager
    def occupied_scheduler():
        with original_scheduler() as scheduler:
            admission, blocker = scheduler.submit(
                "synthetic-occupied-worker", "other-device", lambda _stop: (entering.set(), release_queue.wait(4)),
            )
            assert admission == "ACCEPTED" and blocker is not None
            assert entering.wait(2)
            try:
                yield scheduler
            finally:
                release_queue.set()
                assert blocker.result(timeout=2) == (None, True)

    class Session:
        host = f.slot.approved_address

        def send_command_timing(self, command, **_options):
            receiving.set()
            assert release_read.wait(4)
            return (_HEADER + _ROW + _END).decode()

    monkeypatch.setattr(catalog, "open_catalog_collection_scheduler", occupied_scheduler)

    def callback(app, kwargs):
        owner = kwargs["switch_lldp_owner"]
        status_params = dict(site_id=str(f.site.site_id), launch_id=_LAUNCH)
        collected = []
        with TestClient(app) as client:
            def post():
                collected.append(client.post(_PATH + "/collect", params=f.params, headers=_HEADERS))

            thread = Thread(target=post, daemon=True)
            thread.start()
            try:
                deadline = monotonic() + 3
                while monotonic() < deadline:
                    response = client.get("/api/v2/integer/unattended/tasks", params=status_params, headers=_HEADERS)
                    assert response.status_code == 200
                    snapshot = response.json()
                    if snapshot["owners"]["switch_lldp"]["state"] == "QUEUED":
                        break
                    sleep(.01)
                else:
                    pytest.fail("exact finite owner did not report queued admission")
                assert owner.last_task_id is None and not f.proof.exists() and f.raw.read_bytes() == b""
                assert snapshot["other_runs"] == [] and snapshot["quick_ping_task"]["task"] is None
                release_queue.set()
                assert receiving.wait(2)
                observed = client.get("/api/v2/integer/unattended/status", params=status_params, headers=_HEADERS).json()
                assert observed["owners"]["switch_lldp"]["state"] == "BUSY"
                assert owner.last_task_id is not None
            finally:
                release_queue.set()
                release_read.set()
                thread.join(5)
            assert not thread.is_alive()
            assert collected[0].status_code == 200 and collected[0].json()["status"] == "observed"
            observed = client.get("/api/v2/integer/unattended/status", params=status_params, headers=_HEADERS).json()
            assert observed["owners"]["switch_lldp"]["state"] == "ATTEMPTED"

    exercise(callback, session=Session())


@pytest.mark.parametrize("with_session,native_launch", [(False, True), (True, False)])
def test_actual_product_child_needs_both_independent_launch_and_host_session(switch_product_child, with_session, native_launch):
    f, exercise = switch_product_child

    class Session:
        host = f.slot.approved_address

        def send_command_timing(self, *_a, **_k):
            pytest.fail("unapproved switch command")

    def callback(app, kwargs):
        assert "switch_lldp_owner" not in kwargs and "live_static_enrollment" not in kwargs
        with TestClient(app) as client:
            assert client.post(_PATH + "/collect", params=f.params, headers=_HEADERS).status_code == 403

    exercise(callback, native_launch=native_launch, session=Session() if with_session else None)
    assert not f.proof.exists() and f.raw.read_bytes() == b""


def test_owned_shutdown_waits_until_received_switch_raw_drained(switch_product_child):
    from concurrent.futures import ThreadPoolExecutor

    f, exercise = switch_product_child
    entered, release = Event(), Event()

    class Session:
        host = f.slot.approved_address

        def send_command_timing(self, *_a, **_k):
            entered.set()
            assert release.wait(3)
            return (_HEADER + _END).decode()

    def callback(app, kwargs):
        owner = kwargs["switch_lldp_owner"]
        with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as background:
            future = background.submit(client.post, _PATH + "/collect", params=f.params, headers=_HEADERS)
            try:
                assert entered.wait(3)
                app.state.request_quick_ping_shutdown()
                assert not owner.shutdown_drained and app.state.probe_owned_shutdown() == "pending"
            finally:
                release.set()
            result = future.result(timeout=3)
            assert result.status_code == 200 and result.json()["reason"] == "cancelled"
            assert result.json()["count"] is None
            assert owner.shutdown_drained and app.state.probe_owned_shutdown() == "closed"

    exercise(callback, session=Session())
    assert f.raw.read_bytes() == _HEADER + _END


def test_product_provider_refuses_conflicting_switch_live_static(protected_switch, monkeypatch):
    from netconsole.backend import v2_product_host_approval as provider
    from netconsole.repositories.v2_persistent_catalog import TrustedLiveStaticCatalogEnrollment

    f = protected_switch
    class Session:
        host = f.slot.approved_address

        def send_command_timing(self, *_a, **_k):
            pytest.fail("conflicting Static switch command")

    # Existing heartbeat exact pin wins; switch never broadens the shared one.
    live = TrustedLiveStaticCatalogEnrollment(f.slot.reservation.enrollment, "8"*32)
    def heartbeat():
        pytest.fail("heartbeat factory must not start")

    heartbeat.live_static_enrollment = live
    monkeypatch.setattr(provider, "bind_product_heartbeat_factory", lambda *_: heartbeat)
    host_provider = provider.ProductCollectorApprovalProvider(
        switch_lldp_session=Session(), switch_lldp_budget=f.budget,
        switch_lldp_sample=lambda: ResourceSample(f.budget.disk_soft_bytes + 1),
    )
    approved, scope = host_provider.bind(f.selection, f.receipt, _LAUNCH)
    assert scope == live and approved.switch_lldp_owner is None
    assert not f.proof.exists() and f.raw.read_bytes() == b""


def test_current_scope_only_status_never_mints_grant_or_starts_capture(protected_switch):
    f = protected_switch
    calls = []

    class Session:
        host = f.slot.approved_address

        def send_command_timing(self, *_a, **_kw):
            calls.append("capture")
            return (_HEADER + _END).decode()

    owner = f.owner(session=Session())
    path = _PATH + "/collect/status"
    with TestClient(f.app(None)) as client:
        assert client.get(path, params=f.params, headers=_HEADERS).json()["collection_available"] is False
    with TestClient(f.app(owner)) as client:
        assert client.get(path, params=f.params).status_code == 401
        assert client.get(path, params=f.params | {"requested_launch_id": "c"*32}, headers=_HEADERS).status_code == 409
        assert client.get(path, params=f.params | {"address": "127.0.0.1"}, headers=_HEADERS).status_code == 400
        assert client.get(path, params=f.params | {"device_id": "99"}, headers=_HEADERS).json()["collection_available"] is False
        status = client.get(path, params=f.params, headers=_HEADERS).json()
        assert status == {
            "site_id": f.site.site_id, "launch_id": _LAUNCH, "device_id": f.slot.request.device_id,
            "address_id": f.slot.request.address_id, "collection_available": True,
        }
        assert not calls and not f.proof.exists() and f.raw.read_bytes() == b""
        # Revocation is reflected without initiating any collection.
        f.grant_path.write_bytes(product._wire(f.record | {"session_id": 99}))
        assert client.get(path, params=f.params, headers=_HEADERS).json()["collection_available"] is False
        f.grant_path.write_bytes(product._wire(f.record))
        result = client.post(_PATH + "/collect", params=f.params, headers=_HEADERS)
        assert result.status_code == 200 and result.json()["device_id"] == f.slot.request.device_id
        assert result.json()["address_id"] == f.slot.request.address_id
        assert client.get(path, params=f.params, headers=_HEADERS).json()["collection_available"] is False
    with TestClient(f.app(f.owner(session=Session()))) as client:
        assert client.get(path, params=f.params, headers=_HEADERS).json()["collection_available"] is False
    assert calls == ["capture"]

def test_switch_product_prompt_exact_private_dispatch_and_local_ssh(switch_product_child, simulated_switch):
    from io import StringIO
    from netconsole.backend import v2_persistent_catalog_child as child

    f, exercise = switch_product_child
    port, commands, done = simulated_switch

    def callback(app, kwargs):
        owner = kwargs["switch_lldp_owner"]
        pending = owner._credential_provider
        scope = pending.scope
        output = StringIO()
        assert not pending.ready and not owner.collection_available()

        def provide(scope, operation="switch-lldp"):
            command = {"command": "provide-"+operation+"-credential", "request_id": "e"*32,
                       "scope": scope, "port": port, "username": _USER, "password": _PASSWORD}
            assert child._fit_ap_credential_command(
                command, pending=pending, owner=owner, selection=f.selection, receipt=f.receipt,
                launch_id=_LAUNCH, running=lambda: True, output=output, operation=operation,
            )
            assert not command and _PASSWORD not in output.getvalue()

        with TestClient(app) as client:
            assert client.post(_PATH+"/collect", params=f.params, headers=_HEADERS).status_code == 403
            assert not f.proof.exists()
            provide(scope | {"device_id": "999"})
            provide(scope, "fit-ap")
            assert not pending.ready
            provide(scope)
            assert pending.ready and not commands and not f.proof.exists()
            assert '"status":"accepted"' in output.getvalue()
            assert not owner.collection_available()
            assert client.post(_PATH+"/collect", params=f.params, headers=_HEADERS).status_code == 403
            assert client.post(_PATH+"/collect", params=f.params, headers=_HEADERS | {
                "x-netconsole-switch-request": "f"*32,
            }).status_code == 403
            assert pending.ready and not f.proof.exists()
            response = client.post(_PATH+"/collect", params=f.params, headers=_HEADERS | {
                "x-netconsole-switch-request": "e"*32,
            })
            assert response.status_code == 200 and response.json()["count"] == 1, response.text
            assert not pending.ready
            assert client.get(_PATH, params=f.params, headers=_HEADERS).json()["status"] == "observed"
            provide(scope)
            assert output.getvalue().endswith('"status":"failed"}\n')
        app.state.request_quick_ping_shutdown()
        assert owner.shutdown_drained and app.state.probe_owned_shutdown() == "closed" and done.wait(3)

    exercise(callback, prompt_mode=True)
    assert commands.count(b"display lldp neighbor-information list") == 1
    assert b"NEIGHBOR" in f.raw.read_bytes()
    assert _PASSWORD.encode() not in f.raw.read_bytes() + f.proof.read_bytes()
