"""Product HTTP guard over one close-proven Syslog segment; no listener or real DATA."""

import json
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_v2_persistent_syslog_raw_run import _VOLUME, _env, _fixture, _native_id

from netconsole.application.rail_transit import v2_persistent_syslog_raw_run as rolling
from netconsole.backend import v2_persistent_syslog_history as product
from netconsole.backend import v2_product_syslog_evidence as evidence
from netconsole.backend import v2_product_syslog_history_approval as host
from netconsole.backend import v2_product_syslog_projection as projection
from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage import v2_host_operator_approval as grants

_TOKEN = "s" * 32
_CURRENT = "a" * 32
_CAPTURE = "b" * 32
_HEADERS = {"x-netconsole-session": _TOKEN}
_PATH = "/api/v2/integer/syslog/history"
_RAW_PATH = f"{_PATH}/raw"
_SCOPE_PATH = f"{_PATH}/scope"


def _app(enrollment, active, reader, *, middleware=True):
    app = FastAPI()
    if middleware:
        app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    product.install_persistent_syslog_history_route(app, enrollment, _CURRENT, lease_active=active, reader=reader)
    return app


@pytest.mark.parametrize("pre_year_facts", [False, True])
@pytest.mark.parametrize("header_shape", ["plain", "trailing", "old-app-limit"])
def test_product_syslog_history_cold_pages_only_one_separately_approved_segment(monkeypatch, tmp_path, pre_year_facts, header_shape):
    raw, native, run, _ = _fixture(monkeypatch, tmp_path, with_history=True)
    enrollment = raw.reservation.enrollment
    control = tmp_path / "synthetic-operator-control"
    control.mkdir()
    evidence_dir = control / "syslog-evidence"
    evidence_dir.mkdir()
    control_id = bytes.fromhex("43" * 16)
    profile_id = bytes.fromhex("42" * 16)
    native.ids[control] = control_id
    native.ids[evidence_dir] = profile_id
    volume = f"{_VOLUME:016x}"
    # Only the portable CONTROL fixture emulates its private native profile.
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    location = controls.TrustedCatalogReceiptLocation(evidence_dir, volume, profile_id.hex())
    selection = controls.ApprovedCatalogSelection(
        controls.TrustedCatalogReceiptLocation(control, volume, control_id.hex()), enrollment.site_id,
    )
    receipt = controls.ApprovedCatalogReceipt(
        enrollment.root, volume, enrollment.approved_root_file_id, enrollment.site_id, 3,
        enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
    )

    @contextmanager
    def protected(path):
        assert path in {control, evidence_dir}
        with ExitStack() as held:
            native.open_checked(path, held, directory=True, read_control=True)
            def check(handle, *, protected):
                if handle.parent == control and handle.is_file():
                    assert handle.name in {host._FILENAME, projection._FILENAME, projection._NATIVE_FILENAME} and not protected
                if handle == evidence_dir:
                    assert path == evidence_dir

            yield SimpleNamespace(api=native, acl=SimpleNamespace(check=check),
                                  volume_id=volume, file_id=native.ids[path].hex())

    monkeypatch.setattr(evidence, "_protected_profile", protected)
    monkeypatch.setattr(grants, "_protected_profile", protected)
    monkeypatch.setattr(evidence, "_write_marker_handle", native.flush)
    monkeypatch.setattr(projection, "_write_marker_handle", native.flush)
    producer = evidence.ProtectedSyslogSegmentEvidence(raw, location, _CAPTURE)
    site = run.parents[2]
    static_id = _native_id(native, site / "static.sqlite3", native=False)
    history_id = _native_id(native, site / "history.sqlite3", native=False)
    with rolling.open_persistent_syslog_raw_run(raw) as writer:
        writer.admit(site_id=12, run_id=21)
        # The H3C marker is omitted from the generic RFC3164 message but
        # survives in independently verified Raw, required for radio events.
        radio = (b"<189>Jul 26 05:25:35 2026 TEST-MR %%10WMESH/5/MESH_LINKUP: "
                  b"Mesh Link on the interface WLAN-MeshLink1 is up: peer MAC = 0200-0000-0001, "
                  b"peer radio mode = 3, RSSI = 25")
        if header_shape == "trailing":
            radio += b"   "
        elif header_shape == "old-app-limit":
            radio = radio.replace(b"TEST-MR", b"H" * 105)
        producer.retain(writer.persist_batch((_env(1, radio), _env(2))))
        producer.retain(writer.persist_batch((_env(3),)))
        producer.retain_close(writer.close(), static_id, history_id)
    del producer
    cold = evidence.ProtectedSyslogSegmentEvidence(raw, location, _CAPTURE)
    assert host.bind_product_syslog_history(selection, receipt, _CURRENT) is None
    payload = {
        "kind": host._KIND, "schema": 1, "site_id": str(receipt.site_id), "root_volume_id": volume,
        "root_file_id": receipt.root_file_id, "ready_marker_sha256": receipt.ready_marker_sha256,
        "static_snapshot_sha256": receipt.static_snapshot_sha256, "capture_launch_id": _CAPTURE,
        "settings_revision": raw.settings_revision, "run_id": 21, "session_id": 31, "raw_stream_id": 41,
        "segment_id": 1, "first_sequence": 1, "count": 2, "guard_file_id": raw.reservation.guard_file_id,
        "raw_layer_id": raw.raw_layer_id, "static_file_id": static_id, "history_file_id": history_id,
        "evidence_volume_id": volume, "evidence_file_id": profile_id.hex(),
    }
    grant_path = control / host._FILENAME
    projection_path = control / projection._FILENAME
    monkeypatch.setattr(projection, "read_fixed_catalog_selection", lambda _: selection)
    monkeypatch.setattr(projection, "read_approved_catalog_receipt", lambda *_a, **_kw: receipt)

    def project(record, confirm=True):
        projection_path.write_bytes(json.dumps(record, separators=(",", ":"), sort_keys=True).encode())
        return projection.project_fixed_product_syslog_segment(control, confirm=lambda _capture, _approval: confirm)

    def stage(record):
        grant_path.write_bytes(json.dumps(record, separators=(",", ":"), sort_keys=True).encode())

    for invalid in (
        {"capture_launch_id": _CURRENT}, {"count": True}, {"segment_id": "1"},
        {"static_snapshot_sha256": "9" * 64}, {"evidence_file_id": control_id.hex()},
        {"kind": "netconsole-v2-product-syslog-native-run-approval"}, {"evidence_directory": str(tmp_path)},
    ):
        stage({**payload, **invalid})
        assert host.bind_product_syslog_history(selection, receipt, _CURRENT) is None
    stage(payload)
    # This cold authority binds despite having no current collection grant.
    assert not (control / "product-syslog-native-run-approval.json").exists()
    reader = host.bind_product_syslog_history(selection, receipt, _CURRENT)
    assert reader.raw == raw and reader.approval.capture_launch_id == _CAPTURE
    active = True
    params = {
        "site_id": "12", "requested_launch_id": _CURRENT, "capture_launch_id": _CAPTURE,
        "run_id": "21", "session_id": "31", "raw_stream_id": "41", "segment_id": "1", "limit": 1,
    }
    monkeypatch.setattr(rolling, "open_persistent_syslog_raw_run",
                        lambda *_a, **_kw: pytest.fail("History restarted the native capture"))
    # Retained evidence alone grants neither a query nor an implicit Data write.
    with TestClient(_app(enrollment, lambda: active, None)) as client:
        assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 403
        discovered = client.get(
            _SCOPE_PATH, headers=_HEADERS,
            params={"site_id": "12", "requested_launch_id": _CURRENT},
        )
        assert discovered.status_code == 200
        assert discovered.json() == {}
    with TestClient(_app(enrollment, lambda: active, reader, middleware=False)) as client:
        assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 401
    with pytest.raises(ValueError, match="does not match"):
        _app(replace(enrollment, site_id=23), lambda: active, reader)
    with TestClient(_app(enrollment, lambda: active, reader)) as client:
        prior = (site / "history.sqlite3").read_bytes()
        discovered = client.get(
            _SCOPE_PATH, headers=_HEADERS,
            params={"site_id": "12", "requested_launch_id": _CURRENT},
        )
        assert discovered.status_code == 200 and discovered.headers["cache-control"] == "no-store"
        assert discovered.json() == {
            "site_id": 12, "launch_id": _CURRENT, "capture_launch_id": _CAPTURE,
            "run_id": 21, "session_id": 31, "raw_stream_id": 41, "segment_id": 1,
            "raw_sha256": reader.raw_receipt_sha256(),
        }
        assert "static_file_id" not in discovered.json() and "history_file_id" not in discovered.json()
        raw_params = {key: params[key] for key in (
            "site_id", "requested_launch_id", "capture_launch_id", "run_id",
            "session_id", "raw_stream_id", "segment_id",
        )} | {"raw_sha256": discovered.json()["raw_sha256"]}
        assert reader.read_raw()[0] == (run / "1.raw").read_bytes()
        raw_response = client.get(_RAW_PATH, headers=_HEADERS, params=raw_params)
        assert raw_response.status_code == 200 and raw_response.headers["cache-control"] == "no-store"
        assert raw_response.content == (run / "1.raw").read_bytes()
        assert raw_response.headers["x-netconsole-raw-payload-sha256"] == discovered.json()["raw_sha256"]
        duplicate_raw_query = list(raw_params.items()) + [("segment_id", "1")]
        assert client.get(_RAW_PATH, headers=_HEADERS, params=duplicate_raw_query).status_code == 400
        assert client.get(_RAW_PATH, headers=_HEADERS, params={**raw_params, "raw_sha256": "f" * 64}).status_code == 403
        for key in ("run_id", "session_id", "raw_stream_id", "capture_launch_id", "segment_id"):
            assert client.get(_RAW_PATH, headers=_HEADERS, params={**raw_params, key: "2"}).status_code == 403
        assert client.get(_RAW_PATH, headers=_HEADERS, params={key: value for key, value in raw_params.items() if key != "raw_sha256"}).status_code == 422
        assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 503
        assert (site / "history.sqlite3").read_bytes() == prior
        # Existing read approval cannot project. A separate, current, explicit bounded
        # operator command must validate the original protected close and segment.
        with pytest.raises(OSError):
            projection.project_fixed_product_syslog_segment(control, confirm=lambda *_: True)
        # Actual operator preparation derives exact scope from the original
        # native grant and protected close/segment proofs, not renderer input.
        with pytest.raises(OSError):
            projection.preview_fixed_product_syslog_segment(control, _CAPTURE, 1)
        native_grant = {key: payload[key] for key in projection._NATIVE_FIELDS & payload.keys()}
        native_grant.update(kind=projection._NATIVE_KIND, launch_id=_CAPTURE)
        native_path = control / projection._NATIVE_FILENAME
        native_path.write_bytes(json.dumps(native_grant, separators=(",", ":"), sort_keys=True).encode())
        before_preview = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
        with pytest.raises(PermissionError):
            projection.preview_fixed_product_syslog_segment(control, _CURRENT, 1)
        preview = projection.preview_fixed_product_syslog_segment(control, _CAPTURE, 1)
        assert preview.seal.count == 2
        with pytest.raises(PermissionError):
            projection.stage_fixed_product_syslog_projection(control, _CAPTURE, 1, confirm=lambda *_: False)
        assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before_preview
        assert projection.stage_fixed_product_syslog_projection(
            control, _CAPTURE, 1, confirm=lambda launch, approval: (launch, approval) == (_CAPTURE, preview),
        ) == preview
        assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file() and path != projection_path} == before_preview
        sealed_intent = projection_path.read_bytes()
        with pytest.raises(FileExistsError):
            projection.stage_fixed_product_syslog_projection(control, _CAPTURE, 2, confirm=lambda *_: True)
        assert projection_path.read_bytes() == sealed_intent
        intent = json.loads(sealed_intent)
        for invalid in (
            {"kind": host._KIND}, {"expires_at_unix": intent["issued_at_unix"]},
            {"raw_sha256": "f" * 64}, {"closed_marker_id": "a" * 32},
            {"count": 1}, {"first_sequence": 2}, {"segment_id": 2},
            {"settings_revision": "0" * 64}, {"capture_launch_id": _CURRENT},
        ):
            with pytest.raises((OSError, ValueError)):
                project({**intent, **invalid})
            assert (site / "history.sqlite3").read_bytes() == prior
        with pytest.raises(PermissionError, match="explicit operator"):
            project(intent, confirm=False)
        assert (site / "history.sqlite3").read_bytes() == prior
        # A preserved external seal cannot make damaged original bytes publishable.
        raw_file = run / "1.raw"
        original_raw = raw_file.read_bytes()
        raw_file.write_bytes(original_raw + b"damage")
        with pytest.raises(ValueError):
            project(intent)
        assert (site / "history.sqlite3").read_bytes() == prior
        raw_file.write_bytes(original_raw)
        native.operations.clear()
        if pre_year_facts:
            import subprocess
            from pathlib import Path
            from netconsole.services.local_network_services import syslog_facts_parser as parser

            source = subprocess.run([
                "git", "show", "9d2b3510358de1e63dd688dca97a763170a42bbb:src/netconsole/services/local_network_services/protocols.py",
            ], cwd=Path(__file__).resolve().parents[1], check=True, stdout=subprocess.PIPE).stdout
            old_parser = {"__name__": "baseline_syslog_protocols"}
            exec(compile(source, "baseline_syslog_protocols", "exec"), old_parser)
            with monkeypatch.context() as old:
                old.setattr(parser, "parse_syslog_record", old_parser["parse_syslog_record"])
                project(intent)
        facts = project(intent)
        assert len(facts) == 2 and project(intent) == facts
        assert cold.closed_history_segment(receipt, 1, static_file_id=static_id, history_file_id=history_id) == facts
        opened = {name for op, name in native.operations if op == "open-read"}
        assert {"2.raw", "2.receipt", f"syslog-{_CAPTURE}-2.proof"}.isdisjoint(opened)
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
        assert item["message"] is None or "WMESH/" not in item["message"]
        assert item["device_time_with_offset"] is None  # never infer the source timezone
        assert item["reported_time_text"] == (
            None if pre_year_facts and header_shape == "old-app-limit" else
            "Jul 26 05:25:35" if pre_year_facts else "Jul 26 05:25:35 2026"
        )
        assert item["received_ns"] == "1000000001" and item["address_id"] == 1
        if pre_year_facts and header_shape == "old-app-limit":
            assert item["radio_event"]["state"] == "RAW_ONLY"
            assert item["message"] is None
        else:
            assert item["radio_event"]["state"] == "PARSED"
            assert item["radio_event"]["event_type"] == "MESH_LINKUP"
            assert item["radio_event"]["reported_rssi"] == 25
            assert item["radio_event"]["reported_peer_radio_mode"] == 3
            assert item["radio_event"]["reported_peer_quantity"] is None
            assert item["radio_event"]["peer_mac"] == "0200-0000-0001"
        second = client.get(_PATH, headers=_HEADERS, params={**params, "after_sequence": "1"}).json()
        assert not second["has_more"] and second["next_cursor"] is None and second["items"][0]["sequence"] == 2
        assert second["items"][0]["parse_state"] == "UNINTERPRETED"
        assert all(second["items"][0][field] is None for field in ("format", "priority", "message"))
        assert second["items"][0]["radio_event"]["state"] == "RAW_ONLY"
        assert second["items"][0]["radio_event"]["family"] is None
        opened = {name for action, name in native.operations if action == "open-read"}
        assert {"1.raw", "1.receipt", "run.closed"} <= opened
        assert {"2.raw", "2.receipt", f"syslog-{_CAPTURE}-2.proof"}.isdisjoint(opened)
        assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == captures
        active = False
        assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 503
        active = True
        for update in ({"segment_id": 2}, {"settings_revision": "0" * 64}, {"evidence_file_id": "8" * 32}):
            stage({**payload, **update})
            native.operations.clear()
            discovered = client.get(
                _SCOPE_PATH, headers=_HEADERS,
                params={"site_id": "12", "requested_launch_id": _CURRENT},
            )
            assert discovered.status_code == 200
            assert discovered.json() == {}
            native.operations.clear()
            assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 403
            assert {name for op, name in native.operations if op == "open-read"} == {host._FILENAME}
        grant_path.unlink()
        assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 403
        stage(payload)
        (run / "run.closed").write_bytes(b"invalid protected closure")
        assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 503


def test_projection_command_accepts_only_exact_modes_and_canonical_segment(monkeypatch, tmp_path, capsys):
    calls = []
    monkeypatch.setattr(projection, "_local_console", lambda **_: True)
    monkeypatch.setattr(projection, "_windows_operator_directory", lambda: tmp_path)
    monkeypatch.setattr(projection, "_show", lambda launch, approval: calls.append(("show", launch, approval)))
    monkeypatch.setattr(
        projection, "preview_fixed_product_syslog_segment",
        lambda operator, launch, segment: calls.append(("preview", operator, launch, segment)) or "proof",
    )

    def stage(operator, launch, segment, *, confirm):
        assert confirm(launch, "proof") is True
        calls.append(("stage", operator, launch, segment))

    monkeypatch.setattr(projection, "stage_fixed_product_syslog_projection", stage)
    monkeypatch.setattr("builtins.input", lambda _prompt: "PREPARE SYSLOG")
    assert projection.main(["--preview-projection", _CAPTURE, "9223372036854775807"]) == 0
    assert calls[0] == ("preview", tmp_path, _CAPTURE, 9223372036854775807)
    assert projection.main(["--prepare-projection", _CAPTURE, "1"]) == 0
    assert calls[-1] == ("stage", tmp_path, _CAPTURE, 1)
    for invalid in ("0", "01", "+1", "1.0", "9223372036854775808", "../1"):
        assert projection.main(["--prepare-projection", _CAPTURE, invalid]) == 1
    assert projection.main(["--prepare-projection", _CAPTURE, "1", str(tmp_path)]) == 1
    assert len(calls) == 4
    monkeypatch.setattr(projection, "_local_console", lambda **_: False)
    assert projection.main(["--confirm-projection"]) == 1
    assert "REQUIRES_LOCAL_OPERATOR" in capsys.readouterr().err
