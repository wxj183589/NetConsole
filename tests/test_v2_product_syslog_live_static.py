"""Actual native product Syslog loopback + stopped Raw proof and independent History.

Linux emulates only filesystem identity/CONTROL leases. The explicit Windows
opt-in case runs the real primary bootstrap, CONTROL/native Catalog/collector
pins and loopback TCP/UDP, never field devices or real business rows.
"""

from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
import json
import os
import socket
import sqlite3
from threading import Event
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
from netconsole.application.rail_transit import v2_persistent_syslog_raw_run as rolling
from netconsole.application.rail_transit.v2_integer_syslog_desktop import syslog_listener_revision
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_host_approval as host
from netconsole.backend import v2_product_syslog_approval as product
from netconsole.backend import v2_product_syslog_evidence as evidence
from netconsole.backend import v2_product_syslog_history_approval as history_approval
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage import v2_host_operator_approval as grants
from test_v2_persistent_syslog_raw_run import _fixture, _native_id
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: F401

_LAUNCH = "5"*32
_PRIOR_AUDIENCE = "6"*32
_TOKEN = "synthetic-syslog-catalog-session"
_HEADERS = {"x-netconsole-session": _TOKEN}


def _port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        tcp.bind(("127.0.0.1", 0))
        port = tcp.getsockname()[1]
        udp.bind(("127.0.0.1", port))
        return port


def _store(path, value):
    path.write_bytes(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())


def _stage(selection, receipt, revision, ids, proof_volume, proof_id):
    fields = {
        "schema": 1, "site_id": str(receipt.site_id), "root_volume_id": receipt.root_volume_id,
        "root_file_id": receipt.root_file_id, "ready_marker_sha256": receipt.ready_marker_sha256,
        "settings_revision": revision,
    }
    control = selection.location.directory
    _store(control / "product-syslog-approval.json", {"kind": "netconsole-v2-product-syslog-approval", **fields})
    run = {
        **fields, "kind": product._KIND, "launch_id": _LAUNCH,
        "run_id": 21, "session_id": 31, "raw_stream_id": 41,
        "guard_file_id": ids[0], "raw_layer_id": ids[1], "static_file_id": ids[2], "history_file_id": ids[3],
        "evidence_volume_id": proof_volume, "evidence_file_id": proof_id,
    }
    _store(control / product._FILENAME, run)
    return run


def _wait_file(path):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if path.is_file() and path.stat().st_size:
            return
        time.sleep(0.01)
    pytest.fail(f"expected retained proof {path.name} unavailable")


def test_native_syslog_binding_fails_closed_when_control_database_read_fails(monkeypatch):
    def unavailable(*_args):
        raise sqlite3.DatabaseError("synthetic control database failure")

    monkeypatch.setattr(product, "_read_product_syslog_revision", unavailable)

    assert product.bind_product_syslog_factory(object(), object(), _LAUNCH) is None


def test_native_syslog_start_maps_control_database_read_failure_to_unavailable(monkeypatch):
    def unavailable(*_args):
        raise sqlite3.DatabaseError("synthetic control database failure")

    monkeypatch.setattr(product, "_read_product_syslog_revision", unavailable)
    factory = product.ProductSyslogFactory(object(), object(), object())

    with pytest.raises(PermissionError, match="native Syslog revision approval no longer valid"):
        factory()


def _exercise(selection, receipt, config, ids, proof_volume, proof_id):
    run_grant = _stage(selection, receipt, syslog_listener_revision(receipt.site_id, config), ids, proof_volume, proof_id)
    approved, live = host.ProductCollectorApprovalProvider().bind(selection, receipt, _LAUNCH)
    factory = approved.syslog_application_factory
    assert type(factory) is product.ProductSyslogFactory and live == factory.live_static_enrollment
    root = receipt.root
    run = root / "12" / "raw" / "syslog" / "run-21-session-31-stream-41"
    proof = selection.location.directory / "syslog-evidence"
    assert not run.exists() and not list(proof.iterdir())
    params = {"site_id": "12", "launch_id": _LAUNCH}
    with catalog.open_v2_persistent_catalog(
        live.catalog, session_token=_TOKEN, launch_id=_LAUNCH, syslog_application_factory=factory,
        live_static_enrollment=live,
    ) as app, TestClient(app) as client:
        aggregate = "/api/v2/integer/unattended"
        initial = client.get(f"{aggregate}/status", params=params, headers=_HEADERS).json()
        assert initial["state"] == "OPEN" and initial["owners"]["syslog"]["state"] == "NOT_STARTED"
        tasks = client.get(f"{aggregate}/tasks", params=params, headers=_HEADERS).json()
        assert tasks["other_runs"] == [{
            "owner": "syslog", "identity_origin": "HOST_BOUND_RUN",
            "run_id": 21, "session_id": 31, "tasks_binding": "NOT_STARTED", "tasks": [],
        }]
        assert tasks["quick_ping_task"] == {"status": "NOT_BOUND", "task": None}
        assert not run.exists() and not list(proof.iterdir())
        assert client.get("/api/v2/integer/syslog/status", params=params).status_code == 401
        status = client.get("/api/v2/integer/syslog/status", params=params, headers=_HEADERS).json()
        assert status["state"] == "READY" and status["tcp_address"] is None and status["udp_address"] is None
        assert not run.exists() and not list(proof.iterdir())
        started = client.post("/api/v2/integer/syslog/reopen", params=params, headers=_HEADERS)
        assert started.status_code == 200, started.text
        data = started.json()
        assert data["tcp_address"] == data["udp_address"] == {"host": "127.0.0.1", "port": config.port}
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.sendto(b"<34>Dec 22 12:00:00 host UDP-message", ("127.0.0.1", config.port))
        _wait_file(proof / f"syslog-{_LAUNCH}-1.proof")
        with socket.create_connection(("127.0.0.1", config.port), timeout=2) as tcp:
            msg = b"<34>Dec 22 12:00:01 host TCP-message"
            tcp.sendall(str(len(msg)).encode() + b" " + msg)
        _wait_file(proof / f"syslog-{_LAUNCH}-2.proof")
        assert client.get(f"{aggregate}/status", params=params, headers=_HEADERS).json()["owners"]["syslog"]["state"] == "RUNNING"
        stopped = client.post(f"{aggregate}/stop", params=params, headers=_HEADERS)
        assert stopped.status_code == 200, stopped.text
        assert stopped.json()["state"] == "DRAINED"
        assert stopped.json()["owners"]["syslog"]["drain"] == "DRAINED"
        stopped_tasks = client.get(f"{aggregate}/tasks", params=params, headers=_HEADERS).json()["other_runs"][0]
        assert stopped_tasks["tasks_binding"] == "READ"
        assert len(stopped_tasks["tasks"]) == 2
        assert {row["outcome"] for row in stopped_tasks["tasks"]} == {"OBSERVED"}
        collection_history = client.get(
            "/api/v2/integer/collection-history",
            params={"site_id": params["site_id"], "requested_launch_id": params["launch_id"], "operation": "SYSLOG"},
            headers=_HEADERS,
        )
        assert collection_history.status_code == 200, collection_history.text
        history_items = collection_history.json()["items"]
        assert len(history_items) == 2 and all(
            item["device_id"] is None and item["address_id"] is None and item["outcome"] == "OBSERVED"
            for item in history_items
        )
        raw_response = client.get(
            f"/api/v2/integer/collection-history/{history_items[0]['task_id']}/raw",
            params={"site_id": params["site_id"], "requested_launch_id": params["launch_id"]}, headers=_HEADERS,
        )
        assert raw_response.status_code == 200 and raw_response.content.startswith(b"NCSYSLOG\x01")
        page_params = {"site_id":params["site_id"], "requested_launch_id":params["launch_id"], "operation":"SYSLOG", "limit":1}
        page = client.get("/api/v2/integer/collection-history", params=page_params, headers=_HEADERS)
        assert page.status_code == 200 and len(page.json()["items"]) == 1
        first = page.json()["items"][0]
        page_params.update(after_observed_at_ns=str(first["observed_at_ns"]), after_task_id=str(first["task_id"]))
        next_page = client.get("/api/v2/integer/collection-history", params=page_params, headers=_HEADERS)
        assert next_page.status_code == 200 and next_page.json()["items"][0]["task_id"] == history_items[1]["task_id"]
        assert client.get("/api/v2/integer/collection-history", params={**page_params,"after_task_id":"999999"},headers=_HEADERS).status_code == 403
        assert client.get("/api/v2/integer/collection-history/999999/raw", params={"site_id":params["site_id"],"requested_launch_id":params["launch_id"]},headers=_HEADERS).status_code == 403
        assert client.post("/api/v2/integer/syslog/reopen", params=params, headers=_HEADERS).status_code == 503
        assert (run / "run.closed").is_file()
        retainer = evidence.ProtectedSyslogSegmentEvidence(factory.grant.raw, factory.grant.proof, _LAUNCH)
        witness = retainer.read_close(static_file_id=ids[2], history_file_id=ids[3])
        assert (witness.segments, witness.records) == (2, 2)
        # Re-read the closed projection through the native evidence boundary to
        # verify the product stop projection is idempotent and cold-read safe.
        first = retainer.closed_history_segment(receipt, 1, static_file_id=ids[2], history_file_id=ids[3], publish=True)
        second = retainer.closed_history_segment(receipt, 2, static_file_id=ids[2], history_file_id=ids[3], publish=True)
        assert first[0].transport == "UDP" and second[0].transport == "TCP"
        assert first[0].device_id == second[0].device_id == 1
    prior_grant = {
        **{k: v for k, v in run_grant.items() if k not in {"kind", "launch_id"}},
        "kind": history_approval._KIND, "static_snapshot_sha256": receipt.static_snapshot_sha256,
        "capture_launch_id": _LAUNCH, "segment_id": 2, "first_sequence": 2, "count": 1,
    }
    _store(selection.location.directory / history_approval._FILENAME, prior_grant)
    approved, live = host.ProductCollectorApprovalProvider().bind(selection, receipt, _PRIOR_AUDIENCE)
    assert approved.syslog_application_factory is None and live is None
    params = {"site_id": "12", "requested_launch_id": _PRIOR_AUDIENCE, "capture_launch_id": _LAUNCH,
              "run_id": "21", "session_id": "31", "raw_stream_id": "41", "segment_id": "2"}
    with catalog.open_v2_persistent_catalog(
        factory.live_static_enrollment.catalog, launch_id=_PRIOR_AUDIENCE, session_token=_TOKEN,
        syslog_history_reader=approved.syslog_history_reader,
    ) as app, TestClient(app) as client:
        response = client.get("/api/v2/integer/syslog/history", params=params, headers=_HEADERS)
        assert response.status_code == 200, response.text
        item = response.json()["items"][0]
        assert item["transport"] == "TCP" and item["device_id"] == 1 and "TCP-message" in item["message"]


def test_actual_product_syslog_only_loopback_and_prior_history_synthetic_pins(monkeypatch, tmp_path):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    raw, driver, run, leased = _fixture(monkeypatch, tmp_path, with_history=True)
    config = SyslogListenerConfig(address="127.0.0.1", port=_port())
    site = run.parents[2]
    with closing(sqlite3.connect(site / "static.sqlite3")) as db, db:
        db.execute("UPDATE management_addresses SET address='127.0.0.1' WHERE address_id=1")
        db.execute("UPDATE syslog_settings SET bind_address='127.0.0.1',port=? WHERE site_id=12", (config.port,))
    control = tmp_path / "synthetic-operator-control"
    control.mkdir()
    proof = control / "syslog-evidence"
    proof.mkdir()
    enroll = raw.reservation.enrollment
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    control_id, proof_id = (_native_id(driver, path, native=False) for path in (control, proof))
    location = controls.TrustedCatalogReceiptLocation(control, enroll.approved_root_volume_id, control_id)
    selection = controls.ApprovedCatalogSelection(location, 12)
    receipt = controls.ApprovedCatalogReceipt(
        enroll.root, enroll.approved_root_volume_id, enroll.approved_root_file_id, 12, 3,
        enroll.approved_snapshot_sha256, enroll.approved_ready_marker_sha256,
    )

    @contextmanager
    def protected(path):
        assert path in {control, proof}
        with ExitStack() as held:
            _, identity = driver.open_checked(path, held, directory=True, read_control=True)
            yield SimpleNamespace(
                api=driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                volume_id=receipt.root_volume_id, file_id=bytes(identity.file_id).hex(),
            )

    @contextmanager
    def live(value):
        assert value.catalog == enroll and value.approved_static_file_id == _native_id(driver, site / "static.sqlite3", native=False)
        closed = Event()
        try:
            yield _ReadOnlySite(site, 12, closed, ("static",))
        finally:
            closed.set()

    @contextmanager
    def read_only(value):
        assert value == enroll
        closed = Event()
        try:
            yield _ReadOnlySite(site, 12, closed)
        finally:
            closed.set()

    monkeypatch.setattr(grants, "_protected_profile", protected)
    monkeypatch.setattr(evidence, "_protected_profile", protected)
    monkeypatch.setattr(evidence, "_write_marker_handle", driver.flush)
    monkeypatch.setattr(product, "_reserve_persistent_v2_collector", rolling._reserve_persistent_v2_collector)
    monkeypatch.setattr(product, "pin_persistent_windows_root", rolling.pin_persistent_windows_root)
    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", live)
    monkeypatch.setattr(catalog, "open_pinned_catalog_scope", read_only)
    ids = (raw.reservation.guard_file_id, raw.raw_layer_id, _native_id(driver, site / "static.sqlite3", native=False),
           _native_id(driver, site / "history.sqlite3", native=False))
    _exercise(selection, receipt, config, ids, receipt.root_volume_id, proof_id)
    assert not leased and not driver.handles


@pytest.mark.skipif(os.name != "nt", reason="requires actual Windows native persistent site and CONTROL pins")
def test_native_product_syslog_only_real_catalog_loopback(control_temp, monkeypatch):  # noqa: F811
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.storage.v2_persistent_bootstrap import (
        PERSISTENT_COLLECTOR_GUARD_NAME, pin_operator_private_windows_profile, pin_persistent_windows_root,
    )

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    operator = control_temp / "NetConsole-V2-Operator"
    operator.mkdir()
    _acl(operator)
    control = operator / "catalog-control"
    control.mkdir()
    _acl(control)
    proof = control / "syslog-evidence"
    proof.mkdir()
    _acl(proof)
    root = control_temp / "synthetic-data"
    root.mkdir()
    _acl(root)
    config = SyslogListenerConfig(address="127.0.0.1", port=_port())
    snapshot = json.dumps({
        "kind": "netconsole-v2-static-snapshot", "schema": 4, "site_id": 12,
        "records": {
            "organizations": [{"org_id": 1, "parent_org_id": None, "kind": "line", "name": "Test line"}],
            "devices": [{"device_id": 1, "name": "Loopback source", "kind": "switch", "org_id": 1, "retired": False}],
            "management_addresses": [{"address_id": 1, "device_id": 1, "role": "PRIMARY", "address": "127.0.0.1"}],
            "ports": [], "fit_ap_ac": [], "rail_segments": [], "fit_ap_segments": [], "vehicles": [],
            "site_profile": [{"site_id": 12, "display_name": "Test line", "line_org_id": 1}],
            "syslog_settings": [{"site_id": 12, "bind_address": config.address, "port": config.port,
                                 "tcp_enabled": True, "udp_enabled": True}],
        },
    }, sort_keys=True, separators=(",", ":")).encode()
    with pin_persistent_windows_root(root) as admitted:
        pin = bootstrap.IntegerPersistentBootstrapPin(admitted.volume_id, admitted.file_id, 12, sha256(snapshot).hexdigest())
    result = bootstrap.IntegerPersistentBootstrapOperator(root, pin, snapshot).construct()
    receipt = controls.ApprovedCatalogReceipt(
        root, result.root_volume_id, result.root_file_id, 12, 3,
        result.static_snapshot_sha256, result.ready_marker_sha256,
    )
    with pin_operator_private_windows_profile(control) as admitted:
        location = controls.TrustedCatalogReceiptLocation(control, admitted.volume_id, admitted.file_id)
    selection = controls.ApprovedCatalogSelection(location, 12)
    with pin_operator_private_windows_profile(proof) as admitted:
        proof_volume, proof_id = admitted.volume_id, admitted.file_id
    ids = []
    directory = root / "12"
    with pin_persistent_windows_root(root) as admitted, ExitStack() as held:
        for name in (PERSISTENT_COLLECTOR_GUARD_NAME, "raw", "static.sqlite3", "history.sqlite3"):
            _, ident = admitted.api.open_checked(
                directory / name, held, directory=name == "raw", read_control=True, snapshot_reader=name != "raw",
            )
            ids.append(bytes(ident.file_id).hex())
    assert ids[0] == result.collector_guard_file_id
    _exercise(selection, receipt, config, tuple(ids), proof_volume, proof_id)
