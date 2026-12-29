"""V1 original WMESH bytes through isolated V2 Raw and the shared History index."""

import os
import sqlite3
from base64 import b64decode
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_v2_legacy_wmesh_conversion import (
    _PARTIAL,
    _UP,
    _UTC_NS,
    _event,
    _index,
    _raw,
    _segment,
)
from test_v2_persistent_syslog_raw_run import _fixture, _native_id, rolling

from netconsole.application.rail_transit import v2_imported_wmesh_history as reader
from netconsole.application.rail_transit import v2_legacy_wmesh_history as history
from netconsole.application.rail_transit import v2_persistent_raw_pair as pair
from netconsole.backend import v2_product_runtime_syslog_history as replay
from netconsole.backend.v2_persistent_history_index import (
    install_persistent_history_index_route,
)
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.repositories.v2_persistent_syslog_facts import (
    read_stopped_copy_syslog_facts,
    read_stopped_copy_unassociated_syslog_facts,
)
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage.v2_catalog_operator_receipt import TrustedCatalogReceiptLocation


def _assert_product_route(monkeypatch, tmp_path, site, root, enrollment, grant, *, native):
    directory = tmp_path / "fixture-operator-control"
    directory.mkdir()
    if native:
        with ExitStack() as held:
            _, identity = root.api.open_checked(directory, held, directory=True, read_control=True)
            control_id = bytes(identity.file_id).hex()
    else:
        control_id = "c" * 32
    # This fixture uses native file handles but keeps both stores in TEST.
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    location = TrustedCatalogReceiptLocation(directory, root.volume_id, control_id)

    @contextmanager
    def protected(path):
        assert path == directory
        yield SimpleNamespace(api=root.api, acl=root.acl, volume_id=root.volume_id, file_id=control_id)

    lease_modes = []

    @contextmanager
    def hold_site(*, exclusive=False):
        lease_modes.append(exclusive)
        yield site, root, None

    monkeypatch.setattr(replay, "_protected_profile", protected)
    runtime = object.__new__(ProductRuntimeAdmission)
    runtime._selection = SimpleNamespace(location=location)
    runtime.pins = SimpleNamespace(history_file_id=grant.history_file_id, raw_layer_id=grant.raw_layer_id)
    runtime.enrollment, runtime.launch_id, runtime.hold_site = enrollment, "a" * 32, hold_site
    app = FastAPI()

    @app.middleware("http")
    async def authenticate_fixture(request, call_next):
        request.state.desktop_session_authenticated = request.headers.get("x-fixture-session") == "allowed"
        return await call_next(request)

    install_persistent_history_index_route(app, enrollment, runtime.launch_id, lease_active=site.active,
                                           runtime_admission=runtime)
    proof = directory / reader.legacy_wmesh_approval_name(site.site_id, grant.run_id)
    endpoint = "/api/v2/integer/history-index/syslog-unassociated-facts"
    query = {"site_id": str(site.site_id), "requested_launch_id": runtime.launch_id, "limit": 1,
             "source_ip": "192.0.2.9", "mapping_state": "UNMAPPED",
             "received_from_ns": str(_UTC_NS), "received_before_ns": str(_UTC_NS + 1)}
    headers = {"x-fixture-session": "allowed"}
    export = "/api/v2/integer/history-index/syslog-unassociated-export"
    selection = {key: query[key] for key in ("site_id", "requested_launch_id", "source_ip", "mapping_state")}
    selection.update(from_at="2026-12-22T04:00:00.123Z", before_at="2026-12-22T04:00:00.124Z")

    def approve(value):
        proof.write_bytes(reader.encode_legacy_wmesh_control_approval(location, value))

    with TestClient(app) as client:
        assert client.get(endpoint, params=query).status_code == 401
        assert client.get(endpoint, params=query, headers=headers).status_code == 503
        approve(replace(grant, target_site=13))
        assert client.get(endpoint, params=query, headers=headers).status_code == 403
        assert client.get(export, params=selection, headers=headers).status_code == 403
        approve(replace(grant, approved_receipt_sha256="f" * 64))
        assert client.get(endpoint, params=query, headers=headers).status_code == 503
        approve(grant)
        verified = client.get(endpoint, params=query, headers=headers)
        assert verified.status_code == 200, verified.text
        page = verified.json()
        assert page["evidence"] == "ENROLLED_UNASSOCIATED_RAW_FACTS_RECONCILED"
        first, = page["items"]
        assert first["origin"] == "LEGACY_WMESH_CONVERSION"
        assert first["device_id"] is None and first["address_id"] is None
        assert page["has_more"] and page["next_cursor"]["sequence"] == 1
        tail = client.get(endpoint, params=query | {f"after_{key}": str(value) for key, value in page["next_cursor"].items()},
                          headers=headers)
        assert tail.status_code == 200, tail.text
        second, = tail.json()["items"]
        assert second["sequence"] == 2 and second["received_ns"] == first["received_ns"] == str(_UTC_NS)
        assert not tail.json()["has_more"]
        wrong_scope = client.get(endpoint, params=query | {"site_id": "13"}, headers=headers)
        assert wrong_scope.status_code == 409
        assert client.get(export, params=selection).status_code == 401
        lease_modes.clear()
        monkeypatch.setattr("netconsole.backend.v2_wmesh_event_export._PAGE", 1)
        response = client.get(export, params=selection, headers=headers)
        assert response.status_code == 200, response.text
        assert lease_modes == [True]
        document = response.json()
        assert document["evidence"] == "SELECTED_COMMITTED_UNASSOCIATED_RAW_FACTS_RECONCILED"
        assert [b64decode(item["original_payload_base64"]) for item in document["items"]] == [_UP, _PARTIAL]
        for item in document["items"]:
            assert item["origin"] == reader.ORIGIN and item["received_ns"] == str(_UTC_NS)
            assert item["source_id"] is item["generation_id"] is None
            assert item["device_id"] is item["address_id"] is None and item["mapping_state"] == "UNMAPPED"
            assert item["segment_receipt_sha256"] == grant.approved_receipt_sha256
        approve(replace(grant, approved_receipt_sha256="f" * 64))
        rejected = client.get(export, params=selection, headers=headers)
        assert rejected.status_code == 409 and "content-disposition" not in rejected.headers
        approve(grant)
        with pytest.raises(PermissionError):
            replay.read_held_enrolled_syslog_page(
                runtime, site, root, source_ip=query["source_ip"], mapping_state="UNMAPPED",
                received_from_ns=_UTC_NS, received_before_ns=_UTC_NS+1, include_origins=True,
                include_radio_events=True, include_original_payloads=True, include_collection_evidence=True,
            )


@pytest.mark.parametrize("native", [False, pytest.param(True, marks=pytest.mark.skipif(os.name != "nt", reason="Windows handles"))])
def test_approved_original_raw_import_is_unmapped_and_idempotent(tmp_path, monkeypatch, native):
    import netconsole.application.rail_transit.v2_legacy_wmesh_conversion as conversion

    source_site = "示例12号线" if native else "fixture"
    index = _index(tmp_path, source_site)
    file_id = _segment(index, "source", [_raw(site_id=source_site, source_ip="192.0.2.9"),
                                        _raw(_PARTIAL, site_id=source_site, source_ip="192.0.2.9")], site_id=source_site)
    _event(index, file_id, 1, source_ip="192.0.2.9", site_id=source_site)
    _event(index, file_id, 2, source_ip="192.0.2.9", site_id=source_site)
    sources = conversion.prepare_legacy_wmesh_conversion(index, site_id=source_site).candidates
    with pytest.raises(ValueError, match="one source site"):
        history.encode_legacy_wmesh_segment(sources, source_site="other", target_site=12, run_id=77)
    with pytest.raises(ValueError, match="repeated provenance"):
        history.encode_legacy_wmesh_segment((sources[0], sources[0]), source_site=source_site, target_site=12, run_id=77)
    raw, receipt = history.encode_legacy_wmesh_segment(sources, source_site=source_site, target_site=12, run_id=77)
    assert raw == _UP + _PARTIAL and b"mr-fixture" not in receipt
    approved, api, unused, _ = _fixture(monkeypatch, tmp_path, native=native, with_history=True)
    if not native:
        monkeypatch.setattr(history, "_publish_approved_empty_pair", lambda *args, **kwargs:
                            pair._publish_approved_empty_pair(*args, **kwargs, write_and_flush=api.flush))
    target = unused.parents[2]
    run = unused.with_name("run-77-session-77-stream-77")
    run.mkdir(parents=True)
    for suffix in ("raw", "receipt"):
        (run / f"1.{suffix}").touch(exist_ok=False)
    if native:
        with ExitStack() as held:
            _, fid = api.open_checked(run, held, directory=True)
            directory_id = bytes(fid.file_id).hex()
    else:
        directory_id = _native_id(api, run, native=False)
    enrollment = approved.reservation.enrollment
    grant = reader.LegacyWmeshHistoryGrant(
        source_site, 12, 77, enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
        _native_id(api, target / "history.sqlite3", native=native), approved.raw_layer_id, directory_id,
        _native_id(api, run / "1.raw", native=native), _native_id(api, run / "1.receipt", native=native),
        sha256(receipt).hexdigest(),
    )
    for unsafe in ("线/站", "线\\站", "线:流", "CON", "线\n站"):
        with pytest.raises(ValueError, match="site ID"):
            replace(grant, source_site=unsafe)
    paths = (target / "tasks.sqlite3", target / "static.sqlite3", target / "dynamic.sqlite3")
    untouched = {path: path.read_bytes() for path in paths}
    with rolling._reserve_persistent_v2_collector(approved.reservation) as site, rolling.pin_persistent_windows_root(enrollment.root) as root:
        with monkeypatch.context() as forbidden:
            forbidden.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
            with pytest.raises(PermissionError, match="isolated TEST"):
                history.publish_held_legacy_wmesh_segment(site, root, grant, raw=raw, receipt=receipt)
        with pytest.raises(ValueError, match="source, target"):
            history.publish_held_legacy_wmesh_segment(site, root, replace(grant, target_site=13), raw=raw, receipt=receipt)
        with pytest.raises(ValueError, match="source, target"):
            history.publish_held_legacy_wmesh_segment(site, root, replace(grant, source_site="other"), raw=raw, receipt=receipt)
        with pytest.raises(ValueError, match="approved digest"):
            history.publish_held_legacy_wmesh_segment(site, root, replace(grant, approved_receipt_sha256="f" * 64), raw=raw, receipt=receipt)
        assert not (run / "1.raw").read_bytes() and not (run / "1.receipt").read_bytes()
        if not native:
            api.fail_flush = "1.receipt"
            with pytest.raises(OSError, match="fixture flush|synthetic native flush"):
                history.publish_held_legacy_wmesh_segment(site, root, grant, raw=raw, receipt=receipt)
            with closing(site._open("history")) as db:
                assert db.execute("SELECT COUNT(*) FROM syslog_facts").fetchone() == (0,)
            with pytest.raises(ValueError, match="retain evidence"):
                history.publish_held_legacy_wmesh_segment(site, root, grant, raw=raw, receipt=receipt)
            assert (run / "1.raw").read_bytes() == raw and not (run / "1.receipt").read_bytes()
            # Restore only the owned synthetic test slot to exercise the success path.
            (run / "1.raw").write_bytes(b"")
            api.fail_flush = None
        result = history.publish_held_legacy_wmesh_segment(site, root, grant, raw=raw, receipt=receipt)
        unchanged = (target / "history.sqlite3").read_bytes()
        assert history.publish_held_legacy_wmesh_segment(site, root, grant, raw=raw, receipt=receipt) == result
        assert (target / "history.sqlite3").read_bytes() == unchanged
        assert reader.read_held_legacy_wmesh_segment(site, root, grant) == result
        assert result.origin == "LEGACY_WMESH_CONVERSION"
        assert result.payloads == (_UP, _PARTIAL)
        assert [item.state for item in result.radio_events] == ["PARSED", "PARTIAL"]
        limits = {"received_from_ns": _UTC_NS, "received_before_ns": _UTC_NS + 1}
        rows, more = read_stopped_copy_unassociated_syslog_facts(site, source_ip="192.0.2.9", mapping_state="UNMAPPED", **limits)
        assert not more and [row[8] for row in rows] == [_UTC_NS, _UTC_NS]
        assert all(row[-3:] == (None, None, "UNMAPPED") for row in rows)
        assert read_stopped_copy_unassociated_syslog_facts(site, source_ip="192.0.2.10", mapping_state="UNMAPPED", **limits) == ((), False)
        assert read_stopped_copy_unassociated_syslog_facts(site, source_ip="192.0.2.9", mapping_state="UNMAPPED",
                                                          received_from_ns=_UTC_NS + 1, received_before_ns=_UTC_NS + 2) == ((), False)
        assert read_stopped_copy_syslog_facts(site, device_id=1, address_id=1, **limits) == ((), False)
        with closing(site._open("history")) as db:
            assert db.execute("SELECT COUNT(*) FROM collection_history_index").fetchone() == (0,)
        _assert_product_route(monkeypatch, tmp_path, site, root, enrollment, grant, native=native)
        (run / "1.raw").write_bytes(b"different")
        with pytest.raises(ValueError, match="receipt source, target, or Raw"):
            reader.read_held_legacy_wmesh_segment(site, root, grant)
    assert {path: path.read_bytes() for path in paths} == untouched
    with closing(sqlite3.connect(target / "history.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM syslog_facts").fetchone() == (2,)
