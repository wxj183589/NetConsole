"""Product HTTP guard over one close-proven Syslog segment; no listener or real DATA."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_syslog_raw_run as rolling
from netconsole.backend import v2_persistent_syslog_history as product
from netconsole.backend import v2_product_syslog_evidence as evidence
from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.storage import v2_catalog_operator_receipt as controls
from test_v2_persistent_syslog_raw_run import _VOLUME, _env, _fixture, _native_id

_TOKEN = "s" * 32
_CURRENT = "a" * 32
_CAPTURE = "b" * 32
_HEADERS = {"x-netconsole-session": _TOKEN}
_PATH = "/api/v2/integer/syslog/history"


def _app(enrollment, active, reader, *, middleware=True):
    app = FastAPI()
    if middleware:
        app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    product.install_persistent_syslog_history_route(app, enrollment, _CURRENT, lease_active=active, reader=reader)
    return app


def test_product_syslog_history_cold_pages_only_one_separately_approved_segment(monkeypatch, tmp_path):
    raw, native, run, _ = _fixture(monkeypatch, tmp_path, with_history=True)
    enrollment = raw.reservation.enrollment
    control = tmp_path / "synthetic-operator-control"
    control.mkdir()
    profile_id = bytes.fromhex("42" * 16)
    native.ids[control] = profile_id
    volume = f"{_VOLUME:016x}"
    # Only the portable CONTROL fixture emulates its private native profile.
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    location = controls.TrustedCatalogReceiptLocation(control, volume, profile_id.hex())
    receipt = controls.ApprovedCatalogReceipt(
        enrollment.root, volume, enrollment.approved_root_file_id, enrollment.site_id, 3,
        enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
    )

    @contextmanager
    def protected(path):
        assert path == control
        with ExitStack() as held:
            native.open_checked(path, held, directory=True, read_control=True)
            yield SimpleNamespace(api=native, acl=SimpleNamespace(check=lambda *_a, **_kw: None),
                                  volume_id=volume, file_id=profile_id.hex())

    monkeypatch.setattr(evidence, "_protected_profile", protected)
    monkeypatch.setattr(evidence, "_write_marker_handle", native.flush)
    producer = evidence.ProtectedSyslogSegmentEvidence(raw, location, _CAPTURE)
    site = run.parents[2]
    static_id = _native_id(native, site / "static.sqlite3", native=False)
    history_id = _native_id(native, site / "history.sqlite3", native=False)
    with rolling.open_persistent_syslog_raw_run(raw) as writer:
        writer.admit(site_id=12, run_id=21)
        producer.retain(writer.persist_batch((_env(1), _env(2))))
        producer.retain(writer.persist_batch((_env(3),)))
        producer.retain_close(writer.close(), static_id, history_id)
    del producer
    cold = evidence.ProtectedSyslogSegmentEvidence(raw, location, _CAPTURE)
    approved = product.TrustedProductSyslogHistoryApproval(
        enrollment, _CURRENT, _CAPTURE, 21, 31, 41, 1, 1, 2, static_id, history_id,
    )
    active, allowed = True, True
    reader = product.TrustedProductSyslogHistoryReader(
        approved, lambda: approved if allowed else None, raw, receipt, cold,
    )
    params = dict(site_id="12", requested_launch_id=_CURRENT, capture_launch_id=_CAPTURE,
                  run_id="21", session_id="31", raw_stream_id="41", segment_id="1", limit=1)
    monkeypatch.setattr(rolling, "open_persistent_syslog_raw_run",
                        lambda *_a, **_kw: pytest.fail("History restarted the native capture"))
    # Retained evidence alone grants neither a query nor an implicit Data write.
    with TestClient(_app(enrollment, lambda: active, None)) as client:
        assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 403
    with TestClient(_app(enrollment, lambda: active, reader, middleware=False)) as client:
        assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 401
    with pytest.raises(ValueError, match="does not match"):
        _app(replace(enrollment, site_id=23), lambda: active, reader)
    with TestClient(_app(enrollment, lambda: active, reader)) as client:
        prior = (site / "history.sqlite3").read_bytes()
        assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 503
        assert (site / "history.sqlite3").read_bytes() == prior
        # Only the Host's explicit projection action commits, outside this GET.
        cold.closed_history_segment(receipt, 1, static_file_id=static_id, history_file_id=history_id, publish=True)
        captures = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
        native.operations.clear()
        assert client.get(_PATH, params=params).status_code == 401
        for key in ("site_id", "requested_launch_id"):
            assert client.get(_PATH, headers=_HEADERS, params={**params, key: "409"}).status_code == 409
        for key in ("run_id", "session_id", "raw_stream_id", "capture_launch_id", "segment_id"):
            assert client.get(_PATH, headers=_HEADERS, params={**params, key: "2"}).status_code == 403
        assert client.get(_PATH, headers=_HEADERS, params={**params, "after_sequence": "3"}).status_code == 400
        assert not native.operations
        first = client.get(_PATH, headers=_HEADERS, params=params)
        assert first.status_code == 200 and first.headers["cache-control"] == "no-store"
        page = first.json()
        assert page["has_more"] and page["next_cursor"] == 1
        [item] = page["items"]
        assert item["sequence"] == 1 and item["source_ip"] == "192.0.2.9" and item["device_id"] == 1
        assert "raw_sha256" not in item and "receipt_sha256" not in item
        second = client.get(_PATH, headers=_HEADERS, params={**params, "after_sequence": "1"}).json()
        assert not second["has_more"] and second["next_cursor"] is None and second["items"][0]["sequence"] == 2
        opened = {name for action, name in native.operations if action == "open-read"}
        assert {"1.raw", "1.receipt", "run.closed"} <= opened
        assert {"2.raw", "2.receipt", f"syslog-{_CAPTURE}-2.proof"}.isdisjoint(opened)
        assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == captures
        active = False
        assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 503
        active = True
        allowed = False
        assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 403
        allowed = True
        (run / "run.closed").write_bytes(b"invalid protected closure")
        assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 503
