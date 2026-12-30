"""Actual product Catalog route and managed child handoff; synthetic devices only."""

from contextlib import contextmanager
from dataclasses import replace
from io import StringIO
import json
from threading import Event
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_persistent_catalog_child as child
from netconsole.backend import v2_persistent_product_child as product_child
from netconsole.backend import v2_product_host_approval as host
from netconsole.backend import v2_product_heartbeat_approval as product
from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as adapter
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from test_v2_product_heartbeat_approval import _LAUNCH, _product_fixture, _wait, _Child
from test_v2_persistent_heartbeat import _REPLY, _STAMP

_TOKEN = "synthetic-authorized-catalog-session"
_HEADERS = {"x-netconsole-session": _TOKEN}
_PATH = "/api/v2/integer/heartbeat"
_PARAMS = {"site_id": "12", "launch_id": _LAUNCH}


def _open_fixture(monkeypatch, tmp_path):
    f = _product_fixture(monkeypatch, tmp_path)
    enrollment = f.slot.reservation.enrollment
    f.stage(f.record)

    @contextmanager
    def live_static(value):
        assert value.catalog == enrollment and value.approved_static_file_id == f.slot.static_file_id
        closed = Event()
        try:
            yield _ReadOnlySite(f.directory, enrollment.site_id, closed, ("static",))
        finally:
            closed.set()

    @contextmanager
    def read_only(value):
        assert value == enrollment
        closed = Event()
        try:
            yield _ReadOnlySite(f.directory, enrollment.site_id, closed)
        finally:
            closed.set()

    monkeypatch.setattr(catalog, "open_pinned_catalog_scope", read_only)
    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", live_static)
    approval, live = host.ProductCollectorApprovalProvider().bind(f.selection, f.receipt, _LAUNCH)
    assert type(approval.heartbeat_application_factory) is product.ProductHeartbeatFactory
    assert live.catalog == enrollment and approval.quick_ping_application_factory is None
    return f, enrollment, approval.heartbeat_application_factory, live


def test_real_authenticated_product_heartbeat_routes_lazy_exact_and_stop(monkeypatch, tmp_path):
    f, enrollment, factory, live = _open_fixture(monkeypatch, tmp_path)
    with catalog.open_v2_persistent_catalog(enrollment, session_token=_TOKEN, launch_id=_LAUNCH) as app, TestClient(app) as client:
        assert client.get(f"{_PATH}/status", params=_PARAMS).status_code == 401
        assert client.post(f"{_PATH}/start", params=_PARAMS, headers=_HEADERS).status_code == 403
    with pytest.raises(ValueError, match="live Static"):
        with catalog.open_v2_persistent_catalog(
            enrollment, session_token=_TOKEN, launch_id=_LAUNCH, heartbeat_application_factory=factory,
        ):
            pytest.fail("Heartbeat cannot inherit an all-domain reader pin")
    with catalog.open_v2_persistent_catalog(
        enrollment, session_token=_TOKEN, launch_id=_LAUNCH,
        heartbeat_application_factory=factory, live_static_enrollment=live,
    ) as app, TestClient(app) as client:
        assert client.get(f"{_PATH}/status", params=_PARAMS, headers=_HEADERS).json()["state"] == "READY"
        assert client.get(f"{_PATH}/readback", params=_PARAMS, headers=_HEADERS).json()["readback"] == []
        assert client.get(f"{_PATH}/facts", params=_PARAMS, headers=_HEADERS).json()["count"] == 0
        assert not f.invoked and not list(f.evidence.iterdir())
        assert client.post(f"{_PATH}/start", params={**_PARAMS, "site_id": "13"}, headers=_HEADERS).status_code == 409
        assert client.post(f"{_PATH}/start", params={**_PARAMS, "launch_id": "b"*32}, headers=_HEADERS).status_code == 409
        assert client.post(f"{_PATH}/start", params={**_PARAMS, "target": "wrong"}, headers=_HEADERS).status_code == 400
        assert client.post(f"{_PATH}/start", params=_PARAMS, headers=_HEADERS, json={"target": "wrong"}).status_code == 400
        assert not f.invoked
        start = client.post(f"{_PATH}/start", params=_PARAMS, headers=_HEADERS)
        assert start.status_code == 202 and start.headers["cache-control"] == "no-store"
        _wait(lambda: client.get(f"{_PATH}/status", params=_PARAMS, headers=_HEADERS).json()["state"] == "STOPPED")
        facts = client.get(f"{_PATH}/readback", params=_PARAMS, headers=_HEADERS).json()
        assert facts["count"] == 1 and facts["site_id"] == 12 and facts["launch_id"] == _LAUNCH
        row = facts["readback"][0]
        assert (row["device_id"], row["address_id"], row["outcome"], row["rtt_ms"]) == (1, 2, "REPLY", 12.25)
        assert not {"receipt_sha256", "target", "raw_file_id", "approved_address"} & row.keys()
        assert client.post(f"{_PATH}/start", params=_PARAMS, headers=_HEADERS).status_code == 409
        stopped = client.post(f"{_PATH}/stop", params=_PARAMS, headers=_HEADERS)
        assert stopped.json()["drained"] is True and not stopped.json()["drain_unconfirmed"]
        f.stage({**f.record, "window_ms": 2999})
        assert client.get(f"{_PATH}/readback", params=_PARAMS, headers=_HEADERS).status_code == 403
        assert client.get(f"{_PATH}/status", params=_PARAMS, headers=_HEADERS).status_code == 403
        # Revocation does not prevent the trusted stop/cleanup path.
        assert client.post(f"{_PATH}/stop", params=_PARAMS, headers=_HEADERS).json()["drained"] is True
    assert len(f.invoked) == 1 and not f.active_profiles


def test_explicit_exit_signals_current_owner_and_denies_overlap(monkeypatch, tmp_path):
    f, enrollment, factory, live = _open_fixture(monkeypatch, tmp_path)
    started = Event()

    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        started.set()
        assert kwargs["stop_event"].wait(2)
        kwargs["persist_timed_output"](_REPLY, _STAMP, 100)
        return iter(())

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    with catalog.open_v2_persistent_catalog(
        enrollment, session_token=_TOKEN, launch_id=_LAUNCH,
        heartbeat_application_factory=factory, live_static_enrollment=live,
    ) as app, TestClient(app) as client:
        assert client.post(f"{_PATH}/start", params=_PARAMS, headers=_HEADERS).status_code == 202
        assert started.wait(2)
        app.state.request_quick_ping_shutdown()
        assert client.post(f"{_PATH}/start", params=_PARAMS, headers=_HEADERS).status_code == 503
    assert not f.active_profiles
    assert (f.folder / "1.raw").read_bytes() == _REPLY


@pytest.mark.parametrize("managed", [False, True])
def test_unconfirmed_exit_retains_native_lease_and_refuses_catalog_close(monkeypatch, tmp_path, managed):
    f, enrollment, factory, live = _open_fixture(monkeypatch, tmp_path)
    process = _Child()
    process.poll = lambda: None
    applications = []
    original = product.ProductHeartbeatFactory.__call__

    def track(permit):
        application = original(permit)
        applications.append(application)
        return application

    monkeypatch.setattr(product.ProductHeartbeatFactory, "__call__", track)

    def fping(**kwargs):
        kwargs["process_observer"](process)
        kwargs["persist_timed_output"](_REPLY, _STAMP, 100)
        raise RuntimeError("synthetic exit unconfirmed")
        yield

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    from contextlib import nullcontext

    with (nullcontext() if managed else pytest.raises(RuntimeError, match="Heartbeat owner drain remains unconfirmed")):
        with catalog.open_v2_persistent_catalog(
            enrollment, session_token=_TOKEN, launch_id=_LAUNCH,
            heartbeat_application_factory=factory, live_static_enrollment=live,
        ) as app, TestClient(app) as client:
            assert client.post(f"{_PATH}/start", params=_PARAMS, headers=_HEADERS).status_code == 202
            _wait(lambda: client.get(f"{_PATH}/status", params=_PARAMS, headers=_HEADERS).json()["state"] == "FAILED")
            status = client.get(f"{_PATH}/status", params=_PARAMS, headers=_HEADERS).json()
            assert status["drain_unconfirmed"] is True and status["drained"] is False
            assert client.post(f"{_PATH}/stop", params=_PARAMS, headers=_HEADERS).status_code == 503
            if managed:
                for _ in range(3):
                    assert app.state.probe_owned_shutdown() == "pending"
                    assert f.active_profiles
                assert client.post(f"{_PATH}/start", params=_PARAMS, headers=_HEADERS).status_code == 503
                process.poll = lambda: 1
                assert app.state.probe_owned_shutdown() == "closed"
                assert app.state.probe_owned_shutdown() == "closed"
                assert not f.active_profiles
    assert len(applications) == 1
    if managed:
        assert not f.active_profiles
        return
    assert f.active_profiles
    # Subsequent exact exit evidence releases the same retained owner; no rearm.
    process.poll = lambda: 1
    assert applications[0].release_after_confirmed_exit() and not f.active_profiles


def test_first_party_child_forwards_bound_heartbeat_and_live_static_only(monkeypatch, tmp_path):
    f, enrollment, _factory, _live = _open_fixture(monkeypatch, tmp_path)
    from netconsole.backend import v2_product_native_launch as native_launch
    from netconsole.storage import v2_persistent_bootstrap as bootstrap
    from test_v2_product_native_launch import stage, launch_record

    monkeypatch.setattr(native_launch, "_write_marker_handle", f.driver.flush)
    stage(f.control, launch_record(f.receipt))
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _: f.selection)
    monkeypatch.setattr(child, "read_approved_catalog_receipt", lambda *_a, **_k: f.receipt)
    monkeypatch.setattr(child, "read_fixed_catalog_roster", lambda *_: {})

    @contextmanager
    def pinned_data_root(path):
        assert path == f.receipt.root
        yield SimpleNamespace(
            canonical_root=path, api=f.driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
            volume_id=f.receipt.root_volume_id, file_id=f.receipt.root_file_id,
        )

    # The managed child now proves and holds its writer against the exact
    # DATA root and site directory before forwarding a launch-bound grant.
    monkeypatch.setattr(bootstrap, "pin_persistent_windows_root", pinned_data_root)
    seen = []

    @contextmanager
    def inspect_owner(value, **kwargs):
        seen.append((value, kwargs))
        if kwargs["launch_id"] == _LAUNCH:
            proof = json.loads((f.control / f"product-native-launch-{_LAUNCH}-writer.proof").read_bytes())
            assert (proof["launch_id"], proof["root_file_id"]) == (_LAUNCH, f.receipt.root_file_id)
            with catalog.open_v2_persistent_catalog(value, **kwargs) as app, TestClient(app) as client:
                status = client.get(f"{_PATH}/status", params=_PARAMS, headers=_HEADERS)
                assert status.status_code == 200 and status.json()["state"] == "READY"
                assert not f.invoked and not list(f.evidence.iterdir())
                assert client.post(f"{_PATH}/start", params=_PARAMS, headers=_HEADERS).status_code == 202
                _wait(lambda: client.get(f"{_PATH}/status", params=_PARAMS, headers=_HEADERS).json()["drained"])
                readback = client.get(f"{_PATH}/readback", params=_PARAMS, headers=_HEADERS)
                assert readback.status_code == 200 and readback.json()["count"] == 1
                fact, = readback.json()["readback"]
                assert (fact["device_id"], fact["address_id"], fact["outcome"]) == (1, 2, "REPLY")
        raise RuntimeError("synthetic inspection before socket")
        yield

    monkeypatch.setattr(product_child, "serve_from_parent", lambda control, output, **kwargs:
                        child.serve_from_parent(control, output, app_owner=inspect_owner, **kwargs))

    wire = {
        "schema": 1, "profile": "persistent-readonly", "session_token": _TOKEN,
        "operator_directory": str(f.control.parent), "launch_id": "b" * 32,
    }
    output = StringIO()
    assert product_child.serve_product_from_parent(StringIO(json.dumps(wire) + "\n"), output) == 1
    assert output.getvalue() == '{"event":"startup-blocked"}\n'
    value, settings = seen[0]
    assert value == enrollment
    assert settings["heartbeat_application_factory"].matches(enrollment, _LAUNCH)
    assert settings["launch_id"] == _LAUNCH
    assert settings["live_static_enrollment"] == settings["heartbeat_application_factory"].live_static_enrollment
    assert len(f.invoked) == 1
    with pytest.raises(ValueError, match="Heartbeat owner"):
        with catalog.open_v2_persistent_catalog(
            enrollment, session_token=_TOKEN, launch_id="b"*32,
            heartbeat_application_factory=settings["heartbeat_application_factory"],
            live_static_enrollment=settings["live_static_enrollment"],
        ):
            pytest.fail("mismatched launch accepted")

    # Reopening cannot select that consumed launch, even if caller knows it.
    seen.clear()
    output = StringIO()
    assert product_child.serve_product_from_parent(StringIO(json.dumps(wire) + "\n"), output) == 1
    assert "heartbeat_application_factory" not in seen[0][1]
    assert seen[0][1]["launch_id"] == "b" * 32
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _: replace(f.selection, additive=True))
    seen.clear()
    output = StringIO()
    assert product_child.serve_product_from_parent(StringIO(json.dumps(wire) + "\n"), output) == 1
    assert "heartbeat_application_factory" not in seen[0][1]
    assert len(f.invoked) == 1
