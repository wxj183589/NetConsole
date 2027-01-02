"""First-party optical operator route, using only isolated native handle fixtures."""

from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
import sqlite3
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_fit_ap_optical as optical
from netconsole.backend import v2_product_fit_ap_optical_approval as product
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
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
            if not path.is_file():
                raise FileNotFoundError(path)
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

    with open_catalog_collection_scheduler() as scheduler:
        def app(owner):
            instance = FastAPI()
            instance.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
            view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
            install_persistent_fit_ap_optical_route(instance, view, _LAUNCH, owner=owner, scheduler=scheduler)
            return instance

        params = dict(site_id=str(site.site_id), requested_launch_id=_LAUNCH,
                      fit_ap_id=str(request.fit_ap_id), address_id=str(request.address_id))
        yield SimpleNamespace(
            owner=owner, app=app, params=params, record=record, grant_path=grant_path,
            calls=calls, session=session, raw=raw, proof=proof, selection=selection, receipt=receipt,
            slot=approved, payload=payload, site=site, budget=budget,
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
        task_id = int(response.json()["task_id"])
        with closing(sqlite3.connect(f.site.directory / "tasks.sqlite3")) as db:
            assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone() == ("COMPLETED",)
            assert db.execute("SELECT operation,error_code FROM collection_admissions WHERE task_id=?", (task_id,)).fetchone() == ("FIT_AP_OPTICAL", None)
        with closing(sqlite3.connect(f.site.directory / "history.sqlite3")) as db:
            assert db.execute("SELECT outcome,raw_locator FROM collection_history_index WHERE task_id=?", (task_id,)).fetchone() == (
                "OBSERVED", f"fit_ap_optical/session-{f.slot.capture.session_id}/{f.slot.capture.sequence}.raw",
            )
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
        assert client.get(_PATH, params=f.params, headers=_HEADERS).status_code == 503
    from contextlib import closing

    with closing(f.site._open("dynamic")) as db:
        assert db.execute("SELECT count(*) FROM fit_ap_optical_current").fetchone() == (0,)
    with closing(f.site._open("tasks")) as db:
        assert db.execute("SELECT error_code FROM collection_admissions").fetchone() == (None,)


@pytest.mark.parametrize(("payload", "disconnect", "error_code"), [
    (b"GigabitEthernet1/0/2 incomplete\r\n", True, "FIT_AP_OPTICAL_SSH_DISCONNECTED"),
    (b"% Unrecognized command.\r\n", False, "FIT_AP_OPTICAL_COMMAND_REJECTED"),
    (b"No transceiver module is present.\r\n", False, None),
])
def test_optical_product_persists_only_known_raw_only_command_failures(
    protected_optical, monkeypatch, payload, disconnect, error_code,
):
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
    from netconsole.repositories.v2_persistent_fit_ap_optical import _publish_verified_fit_ap_optical

    f = protected_optical
    request = f.slot.capture.target
    interface = optical._fit_ap_optical_rows(f.payload)[0]["optical_interface_normalized"]
    previous = (request.fit_ap_id, request.address_id, interface, request.ac_id,
                request.target.source_id, request.target.generation_id, 100, -9.0, -5.0, "unknown", "unknown", "a" * 64)
    view = _ReadOnlySite(f.site.directory, f.site.site_id, Event())
    assert _publish_verified_fit_ap_optical(view, (previous,))

    channel = SimpleNamespace(closed=False)
    channel.transport = SimpleNamespace(is_active=lambda: not channel.closed)
    f.session.remote_conn = channel
    f.session.output = payload
    f.session.on_read = lambda: setattr(channel, "closed", disconnect)

    @contextmanager
    def session(*_args, **_kwargs):
        try:
            yield f.session
        finally:
            channel.closed = True

    monkeypatch.setattr(product, "open_native_fit_ap_ssh_session", session)
    owner = product.ProductFitApOpticalOwner(
        f.selection, f.receipt, _LAUNCH, credential_provider=lambda _: pytest.fail("unexpected credential request"),
        budget=f.budget, sample=lambda: ResourceSample(f.budget.disk_soft_bytes + 1),
    )
    owner._retain_unconfirmed = True
    with TestClient(f.app(owner)) as client:
        reply = client.post(f"{_PATH}/collect", params=f.params, headers=_HEADERS)

    assert reply.status_code == 200 and reply.json()["status"] == "raw_only", reply.text
    assert reply.json()["count"] is None and channel.closed and len(f.calls) == 1
    with closing(view._open("tasks")) as db:
        assert db.execute(
            "SELECT outcome,error_code,fact_count FROM collection_admissions WHERE task_id=?", (owner.last_task_id,),
        ).fetchone() == ("RAW_ONLY", error_code, None)
    with closing(view._open("dynamic")) as db:
        assert db.execute("SELECT observed_at_ns,rx_dbm,evidence FROM fit_ap_optical_current").fetchall() == [
            (100, -9.0, "a" * 64),
        ]
    item, raw, receipt = read_collection_raw_evidence(view, owner.last_task_id)
    assert (item.outcome, item.fact_count, raw, receipt) == ("RAW_ONLY", None, payload, f.raw.with_suffix(".receipt").read_bytes())


def test_optical_terminal_write_failure_keeps_previous_current_and_exact_raw(protected_optical, monkeypatch):
    from netconsole.repositories import v2_persistent_collection_tasks as tasks
    from netconsole.repositories import v2_persistent_fit_ap_optical as repository

    from hashlib import sha256

    f = protected_optical
    owner = f.owner()
    owner._retain_unconfirmed = True
    request = f.slot.capture.target
    interface = optical._fit_ap_optical_rows(f.payload)[0]["optical_interface_normalized"]
    previous = (request.fit_ap_id, request.address_id, interface, request.ac_id,
                request.target.source_id, request.target.generation_id, 100, -9.0, -5.0, "unknown", "unknown", "a" * 64)
    view = _ReadOnlySite(f.site.directory, f.site.site_id, Event())
    assert repository._publish_verified_fit_ap_optical(view, (previous,))
    commit = tasks._commit_collection_finish

    def interrupt_after_terminal_writes(db, *args, **kwargs):
        commit(db, *args, **kwargs)
        if kwargs["outcome"] == "OBSERVED":
            tables = {item[1] for item in db.execute("PRAGMA database_list")}
            if "dynamic_db" in tables:
                assert db.execute("SELECT observed_at_ns FROM dynamic_db.fit_ap_optical_current").fetchone() == (101,)
            raise OSError("interrupted before optical terminal commit")

    monkeypatch.setattr(tasks, "_commit_collection_finish", interrupt_after_terminal_writes)
    monkeypatch.setattr(repository, "_commit_collection_finish", interrupt_after_terminal_writes, raising=False)
    with TestClient(f.app(owner)) as client:
        reply = client.post(f"{_PATH}/collect", params=f.params, headers=_HEADERS)
    with closing(f.site._open("dynamic")) as db:
        assert db.execute("SELECT observed_at_ns,rx_dbm,evidence FROM fit_ap_optical_current").fetchall() == [(100, -9.0, "a" * 64)]
    assert reply.status_code == 200 and reply.json()["status"] == "raw_only", reply.text
    view.closed.set()
    cold = _ReadOnlySite(f.site.directory, f.site.site_id, Event())
    task = tasks.read_collection_task(cold, owner.last_task_id)
    history = tasks.read_collection_history_task(cold, owner.last_task_id)
    receipt_digest = sha256(f.raw.with_suffix(".receipt").read_bytes()).hexdigest()
    assert f.raw.read_bytes() == f.payload and len(f.calls) == 1
    assert (task.state, history.outcome, history.raw_receipt_sha256) == ("RAW_ONLY", "RAW_ONLY", receipt_digest)


def test_optical_terminal_commit_precedes_owner_readback(protected_optical, monkeypatch):
    from hashlib import sha256

    from netconsole.repositories import v2_persistent_collection_tasks as tasks

    f = protected_optical
    owner = f.owner()

    def interrupt_readback(*args, **kwargs):
        raise RuntimeError("interrupted after optical terminal commit")

    monkeypatch.setattr(product, "ExactFiniteCollectionReadback", interrupt_readback)
    with TestClient(f.app(owner), raise_server_exceptions=False) as client:
        assert client.post(f"{_PATH}/collect", params=f.params, headers=_HEADERS).status_code == 503
    cold = _ReadOnlySite(f.site.directory, f.site.site_id, Event())
    task = tasks.read_collection_task(cold, owner.last_task_id)
    item = tasks.read_collection_history_task(cold, owner.last_task_id)
    digest = sha256(f.raw.with_suffix(".receipt").read_bytes()).hexdigest()
    assert (task.state, task.fact_count, item.outcome, item.raw_receipt_sha256) == ("COMPLETED", 1, "OBSERVED", digest)
    with closing(cold._open("dynamic")) as db:
        assert db.execute("SELECT rx_dbm,evidence FROM fit_ap_optical_current").fetchall() == [(-7.55, digest)]
    assert f.raw.read_bytes() == f.payload and len(f.calls) == 1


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


@pytest.fixture
def optical_product_child(protected_optical, monkeypatch, tmp_path):
    """Run real Product factory, child handoff, Catalog and HTTP route, without a server socket."""
    from io import StringIO

    from netconsole.backend import v2_persistent_catalog as catalog
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.backend import v2_persistent_product_child as product_child
    from netconsole.backend.v2_product_host_approval import ProductCollectorApprovalProvider

    f = protected_optical
    enrollment = f.slot.target.reservation.enrollment
    approved_launch = [_LAUNCH]

    @contextmanager
    def live_scope(live):
        assert live.catalog == enrollment
        assert live.approved_static_file_id == f.slot.static_file_id
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    @contextmanager
    def closed_scope(actual):
        assert actual == enrollment
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event())
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", live_scope)
    monkeypatch.setattr(catalog, "open_pinned_catalog_scope", closed_scope)
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda *_a: f.selection)
    monkeypatch.setattr(child, "read_approved_catalog_receipt", lambda *_a, **_kw: f.receipt)
    monkeypatch.setattr(child, "read_fixed_catalog_roster", lambda *_a: {})
    monkeypatch.setattr(child, "consume_product_native_launch", lambda *_a: approved_launch[0])

    wire = {"schema": 1, "profile": "persistent-readonly", "session_token": _TOKEN,
            "launch_id": _LAUNCH, "operator_directory": str(tmp_path / "NetConsole-V2-Operator")}

    def exercise(callback, *, with_session=True, native_launch=True, credential_provider=None, private_wire=None, prompt_mode=False):
        approved_launch[0] = _LAUNCH if native_launch else None
        host = ProductCollectorApprovalProvider(**(
            dict(fit_ap_optical_session=f.session if with_session else None,
                 fit_ap_optical_credential_provider=credential_provider,
                 fit_ap_optical_budget=f.budget,
                 fit_ap_optical_sample=lambda: ResourceSample(f.budget.disk_soft_bytes + 1))
            if with_session or credential_provider is not None else {}
        ))
        entered = []

        @contextmanager
        def owner_before_socket(actual, **kwargs):
            entered.append(kwargs)
            with catalog.open_v2_persistent_catalog(actual, **kwargs) as app:
                callback(app, kwargs)
            raise RuntimeError("TEST stops before real socket binding")
            yield  # pragma: no cover

        monkeypatch.setattr(product_child, "serve_from_parent", lambda control, output, **kwargs:
                            child.serve_from_parent(control, output, app_owner=owner_before_socket, **kwargs))
        output = StringIO()
        assert product_child.serve_product_from_parent(
            StringIO(product._canonical(wire if private_wire is None else wire | {"fit_ap_credential": private_wire})
                     .decode("utf-8") + "\n"), output,
            product_approval_provider=host if private_wire is None and not prompt_mode else None,
        ) == 1  # test-only interruption before a listening socket
        assert len(entered) == 1 and output.getvalue() == '{"event":"startup-blocked"}\n'

    return f, exercise


def test_actual_product_factory_child_and_catalog_optical_post(optical_product_child):
    f, exercise = optical_product_child

    def callback(app, kwargs):
        assert type(kwargs["fit_ap_optical_owner"]) is product.ProductFitApOpticalOwner
        assert kwargs["fit_ap_optical_owner"].live_static_enrollment == kwargs["live_static_enrollment"]
        with TestClient(app) as client:
            response = client.post(f"{_PATH}/collect", params=f.params, headers=_HEADERS)
            assert response.status_code == 200 and response.json()["status"] == "observed"
            result = client.get(_PATH, params=f.params, headers=_HEADERS)
            assert result.status_code == 200 and result.json()["items"][0]["rx_dbm"] == -7.55
            task_id = response.json()["task_id"]
            scope = {"site_id": f.params["site_id"], "requested_launch_id": _LAUNCH}
            task_path = f"/api/v2/integer/collection-tasks/{task_id}"
            raw_path = f"/api/v2/integer/collection-history/{task_id}/raw"
            history_path = "/api/v2/integer/collection-history"
            history_scope = scope | {
                "operation": "FIT_AP_OPTICAL", "device_id": f.params["fit_ap_id"],
                "address_id": f.params["address_id"],
            }
            assert client.get(task_path, params=scope, headers=_HEADERS).json()["state"] == "COMPLETED"
            history = client.get(history_path, params=history_scope, headers=_HEADERS)
            assert history.status_code == 200 and len(history.json()["items"]) == 1
            assert client.get(raw_path, params=scope, headers=_HEADERS).content == f.payload
            # Tampered Raw bytes cannot be accepted as a committed Task or
            # History result, even with the same enrolled native file identity.
            original = f.raw.read_bytes()
            try:
                f.raw.write_bytes(b"tampered synthetic Raw")
                assert client.get(task_path, params=scope, headers=_HEADERS).status_code == 503
                assert client.get(history_path, params=history_scope, headers=_HEADERS).status_code == 503
                assert client.get(raw_path, params=scope, headers=_HEADERS).status_code == 503
            finally:
                f.raw.write_bytes(original)
            app.state.request_quick_ping_shutdown()
            assert client.get(task_path, params=scope, headers=_HEADERS).status_code == 403
        app.state.request_quick_ping_shutdown()
        assert app.state.probe_owned_shutdown() == "closed"

    exercise(callback)
    assert len(f.calls) == 1 and f.raw.read_bytes() == f.payload


@pytest.mark.parametrize("with_session,native_launch", [(False, True), (True, False)])
def test_product_factory_cannot_enable_optical_without_host_session_and_native_launch(
    optical_product_child, with_session, native_launch,
):
    f, exercise = optical_product_child

    def callback(app, kwargs):
        assert "fit_ap_optical_owner" not in kwargs and "live_static_enrollment" not in kwargs
        with TestClient(app) as client:
            assert client.post(f"{_PATH}/collect", params=f.params, headers=_HEADERS).status_code == 403

    exercise(callback, with_session=with_session, native_launch=native_launch)
    assert not f.calls and not f.proof.exists()


def test_real_product_shutdown_waits_for_native_raw_drain(optical_product_child):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing

    f, exercise = optical_product_child
    entered, release = Event(), Event()

    def await_shutdown():
        entered.set()
        assert release.wait(3)

    f.session.on_read = await_shutdown

    def callback(app, kwargs):
        owner = kwargs["fit_ap_optical_owner"]
        with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as future:
            response = future.submit(client.post, f"{_PATH}/collect", params=f.params, headers=_HEADERS)
            try:
                assert entered.wait(3)
                app.state.request_quick_ping_shutdown()
                assert not owner.shutdown_drained and app.state.probe_owned_shutdown() == "pending"
            finally:
                release.set()
            result = response.result(timeout=3)
            assert result.status_code == 200 and result.json()["status"] == "raw_only"
            assert owner.shutdown_drained and app.state.probe_owned_shutdown() == "closed"
        with closing(f.site._open("dynamic")) as db:
            assert db.execute("SELECT count(*) FROM fit_ap_optical_current").fetchone() == (0,)

    exercise(callback)
    assert len(f.calls) == 1 and f.raw.read_bytes() == f.payload


def test_product_factory_drops_conflicting_optical_static_pin(protected_optical, monkeypatch):
    from netconsole.backend import v2_product_host_approval as provider
    from netconsole.repositories.v2_persistent_catalog import TrustedLiveStaticCatalogEnrollment

    f = protected_optical
    host = provider.ProductCollectorApprovalProvider(
        fit_ap_optical_session=f.session, fit_ap_optical_budget=f.budget,
        fit_ap_optical_sample=lambda: ResourceSample(f.budget.disk_soft_bytes + 1),
    )
    competing = TrustedLiveStaticCatalogEnrollment(f.slot.target.reservation.enrollment, "f"*32)
    def competing_factory():
        pytest.fail("binding must not start a collector")

    competing_factory.live_static_enrollment = competing
    monkeypatch.setattr(provider, "bind_product_heartbeat_factory", lambda *_args: competing_factory)
    approval, live = host.bind(f.selection, f.receipt, _LAUNCH)
    assert approval.fit_ap_optical_owner is None and live == competing
    assert not f.calls and not f.proof.exists()
