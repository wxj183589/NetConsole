"""Real SQLite + existing auth/API on synthetic protected-roster fixtures.

Only the Windows file/ACL API is emulated on Linux. No native ACL claim and no
production path, Electron window, new default, or live network listener.
"""
from contextlib import closing, contextmanager
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sqlite3
import stat
import sys
from threading import Event, Thread
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.v2_persistent_catalog import _heartbeat_batch_status, open_v2_persistent_catalog
from netconsole.application.rail_transit.v2_imported_quick_ping_history import (
    ImportedQuickPingEvent, ImportedQuickPingFact, ImportedQuickPingRunTotal, create_import_tables,
    write_imported_quick_ping_history,
)
from netconsole.application.rail_transit.v2_integer_syslog_desktop import syslog_listener_revision
from netconsole.repositories import v2_persistent_catalog as catalog
from netconsole.core.runtime_environment import test_data_root_base as isolated_base
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.repositories.v2_integer_foundation import initialize_integer_site
from netconsole.storage import v2_persistent_bootstrap as bootstrap

pytest_plugins = ["test_v2_product_quick_ping_native_control"]

_SITE = 9007199254740993
_VOLUME = 7
_ROOT_ID = "ab" * 16
_TOKEN = "a-synthetic-desktop-session-value-for-v2"
_LAUNCH = "a" * 32
_PATH = "/api/v2/integer/catalog/devices"
_HEADERS = {"x-netconsole-session": _TOKEN}


@pytest.mark.parametrize(("state", "complete_windows", "expected"), [
    ("COMPLETED", [1], "COMPLETED"),
    ("PARTIAL", [1], "PARTIAL"),
    ("UNCONFIRMED", [1], "UNCONFIRMED"),
    ("CANCELLED", [], "CANCELLED"),
])
def test_heartbeat_batch_status_uses_declared_state(state, complete_windows, expected):
    assert _heartbeat_batch_status({"state": state, "complete_windows": complete_windows}) == expected


def _snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def enrolled(monkeypatch, tmp_path):
    monkeypatch.setenv("NETCONSOLE_PROJECT_ROOT", str(tmp_path / "checkout"))
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    root = isolated_base() / "_runs" / "catalogs" / "one"
    root.mkdir(parents=True)
    site = initialize_integer_site(root, _SITE)
    site.register_device("SYNTHETIC ENROLLED CATALOG")
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("INSERT INTO devices(device_id,name,kind) VALUES(?,?,'other')", (_SITE, "large device"))
    fields = {
        "kind": "netconsole-v2-persistent", "schema": 1, "profile": "integer-v2", "state": "READY",
        "root_volume_id": f"{_VOLUME:016x}", "root_file_id": _ROOT_ID,
        "site_id": str(_SITE), "site_schema": 3, "static_snapshot_sha256": "a" * 64,
    }

    @contextmanager
    def root_pin(path):
        assert path == root
        if path.is_symlink():
            raise ValueError("test emulation rejected linked root")
        yield SimpleNamespace(canonical_root=root, volume_id=f"{_VOLUME:016x}", file_id=_ROOT_ID)

    class WindowsFiles:
        def open_checked(self, path, stack, *, directory, read_control, snapshot_reader):
            assert read_control
            assert snapshot_reader is not directory
            info = path.lstat()
            if directory and not stat.S_ISDIR(info.st_mode) or not directory and (
                not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            ):
                raise ValueError("test emulation rejected alias or wrong file")
            return path, SimpleNamespace(volume=_VOLUME)

        def snapshot_length(self, path, limit):
            size = path.stat().st_size
            if size > limit:
                raise ValueError("fixture metadata exceeds its limit")
            return size

        def read_snapshot(self, path, length):
            with path.open("rb") as f:
                return f.read(length)

        def snapshot_chunks(self, path, length):
            yield self.read_snapshot(path, min(length, 65536))

    class WindowsAcl:
        def check(self, handle, *, protected):
            assert isinstance(handle, Path) and not protected

    monkeypatch.setattr(bootstrap, "pin_persistent_windows_root", root_pin)
    monkeypatch.setattr(catalog, "_Win32", WindowsFiles)
    monkeypatch.setattr(catalog, "_PrivateCaptureAcl", WindowsAcl)

    def issue(**changes):
        body = json.dumps({**fields, **changes}, sort_keys=True, separators=(",", ":")).encode()
        (root / catalog._MARKER).write_bytes(body)
        return catalog.TrustedV2CatalogEnrollment(root, _SITE, hashlib.sha256(body).hexdigest())

    return site, issue


def _open(enrollment, **kwargs):
    return open_v2_persistent_catalog(enrollment, session_token=_TOKEN, launch_id=_LAUNCH, **kwargs)


def test_product_catalog_real_authenticated_query_no_writes_or_fallback(enrolled):
    site, issue = enrolled
    enrollment = issue()
    before = _snapshot(enrollment.root)
    q = {"site_id": str(_SITE), "limit": 1}
    with _open(enrollment) as app, TestClient(app) as client:
        assert client.get(_PATH, params=q).status_code == 401
        ready = client.get("/api/v2/integer/ready", headers=_HEADERS)
        assert ready.json()["profile"] == "persistent-readonly"
        assert ready.json()["address_correction_enabled"] is False
        assert ready.headers["cache-control"] == "no-store"
        assert client.get(_PATH, params={**q, "site_id": "7001"}, headers=_HEADERS).status_code == 409
        assert client.get(_PATH, params={**q, "after_id": "01"}, headers=_HEADERS).status_code == 400
        first = client.get(_PATH, params=q, headers=_HEADERS)
        assert first.json()["items"][0]["name"] == "SYNTHETIC ENROLLED CATALOG"
        assert first.json()["next_cursor"] == 1
        second = client.get(_PATH, params={**q, "after_id": "1"}, headers=_HEADERS)
        assert second.json()["items"][0]["device_id"] == str(_SITE)
        assert client.post(_PATH, headers=_HEADERS).status_code == 405
        assert client.get("/api/device-management/devices", headers=_HEADERS).status_code == 404
        optics = "/api/v2/integer/catalog/fit-ap-optical"
        optical_params = {"site_id": str(_SITE), "requested_launch_id": _LAUNCH,
                          "fit_ap_id": "1", "address_id": "2"}
        assert client.get(optics, params=optical_params).status_code == 401
        assert client.get(optics, params={**optical_params, "requested_launch_id": "wrong"},
                          headers=_HEADERS).status_code == 409
        assert client.get(optics, params=optical_params, headers=_HEADERS).status_code == 404
        assert client.get("/api/v2/integer/quick-ping/status", params={"site_id": str(_SITE), "launch_id": _LAUNCH}, headers=_HEADERS).status_code == 403
        assert client.post("/api/v2/integer/syslog/start", headers=_HEADERS).status_code == 404
        history = "/api/v2/integer/syslog/history"
        history_params = {"site_id": str(_SITE), "requested_launch_id": _LAUNCH,
                          "capture_launch_id": "b" * 32, "run_id": "1", "session_id": "1",
                          "raw_stream_id": "1", "segment_id": "1"}
        assert client.get(history, params=history_params).status_code == 401
        assert client.get(history, params=history_params, headers=_HEADERS).status_code == 403
        with catalog.open_pinned_catalog_scope(enrollment) as scoped, closing(scoped._open("static")) as db:
            assert db.execute("PRAGMA query_only").fetchone() == (1,)
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                db.execute("DELETE FROM devices")
    assert _snapshot(enrollment.root) == before
    assert site.device(1) == (1, "SYNTHETIC ENROLLED CATALOG", False)
    with TestClient(app) as client:
        assert client.get(_PATH, params=q, headers=_HEADERS).status_code == 503


def test_imported_v1_quick_ping_history_has_an_authenticated_separate_read_route(enrolled):
    site, issue = enrolled
    enrollment = issue()
    fact = ImportedQuickPingFact(
        "synthetic-v1", "run-1", 67, _SITE, 1, 96, "PRIMARY", "198.51.100.10",
        "2026-12-17T18:39:21.827+08:00", "2026-12-17T18:40:00.000+08:00", "INTERRUPTED",
        12, 12, 10, 2, 141.5, 10.0, 14.15, 20.0, "2026-12-17T18:39:59.000+08:00",
    )
    event = ImportedQuickPingEvent(
        "synthetic-v1", "run-1", 1, "STARTED", "RUNNING", "2026-12-17T18:39:13.948+08:00",
    )
    run_total = ImportedQuickPingRunTotal(
        "synthetic-v1", "run-1", "2026-12-17T18:39:13.948+08:00", "2026-12-17T20:00:00.000+08:00",
        "INTERRUPTED", 44_543, 44_543, 34_178, 10_365, 1_186_294.66, 1.93, 930.0,
        "2026-12-17T19:53:36.486+08:00",
    )
    with closing(site._open("history", writable=True)) as db, db:
        create_import_tables(db)
        write_imported_quick_ping_history(
            db, import_id="synthetic-import", source_index_sha256="a" * 64,
            source_devices_sha256="b" * 64, facts=(fact,), run_totals=(run_total,), events=(event,),
            imported_at="2026-12-26T00:00:00+00:00",
        )
    query = {
        "site_id": str(_SITE), "start_time": "2026-12-17T00:00:00Z",
        "end_time": "2026-12-18T00:00:00Z",
    }
    with _open(enrollment) as app, TestClient(app) as client:
        path = "/api/v2/integer/quick-ping/imported-history"
        assert client.get(path, params=query).status_code == 401
        response = client.get(path, params=query, headers=_HEADERS)
    assert response.status_code == 200
    assert response.json()["origin"] == "IMPORTED_V1"
    assert response.json()["complete"] is True
    assert response.json()["truncated_sources"] == []
    assert response.json()["facts"][0]["mapping_status"] == "CONFLICT"
    assert response.json()["run_totals"][0]["raw_samples"] == 44_543
    assert response.json()["events"][0]["event_type"] == "STARTED"


@pytest.mark.parametrize(("partial", "status"), [(False, 200), (True, 503)], ids=["absent", "partial"])
def test_imported_v1_quick_ping_history_distinguishes_absent_from_partial_tables(enrolled, partial, status):
    site, issue = enrolled
    enrollment = issue()
    if partial:
        with closing(site._open("history", writable=True)) as db, db:
            create_import_tables(db)
            db.execute("DROP TABLE v1_imported_quick_ping_events")
    before = _snapshot(enrollment.root)
    query = {
        "site_id": str(_SITE), "start_time": "2026-12-17T00:00:00Z",
        "end_time": "2026-12-18T00:00:00Z",
    }
    with _open(enrollment) as app, TestClient(app) as client:
        response = client.get("/api/v2/integer/quick-ping/imported-history", params=query, headers=_HEADERS)
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    if partial:
        assert response.json() == {"detail": "imported Quick Ping History unavailable"}
    else:
        payload = response.json()
        assert payload["complete"] is True
        assert payload["facts"] == payload["events"] == payload["run_totals"] == []
    assert _snapshot(enrollment.root) == before


def test_product_catalog_kind_filter_supports_native_mr_selection_before_paging(enrolled):
    site, issue = enrolled
    site.register_device("same target", kind="switch")
    first = site.register_device("same target", kind="mr")
    ac = site.register_device("same target", kind="ac")
    second = site.register_device("same target", kind="mr")
    enrollment = issue()
    before = _snapshot(enrollment.root)
    query = {"site_id": str(_SITE), "kind": "mr", "limit": 1}
    with _open(enrollment) as app, TestClient(app) as client:
        assert client.get(_PATH, params=query).status_code == 401
        response = client.get(_PATH, params=query, headers=_HEADERS)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        page = response.json()
        assert [row["device_id"] for row in page["items"]] == [str(first)]
        assert page["next_cursor"] == str(first) and page["has_more"]
        response = client.get(_PATH, params={**query, "after_id": str(first), "name": "same"}, headers=_HEADERS)
        assert response.status_code == 200
        assert [row["device_id"] for row in response.json()["items"]] == [str(second)]
        assert response.json()["next_cursor"] is None
        assert not response.json()["has_more"]
        assert client.get(_PATH, params={**query, "device_id": str(ac)}, headers=_HEADERS).json()["items"] == []
        assert client.get(_PATH, params={**query, "kind": "MR"}, headers=_HEADERS).status_code == 400
        assert client.get(_PATH, params={**query, "org_id": "1"}, headers=_HEADERS).status_code == 400
        assert client.get(_PATH, params={**query, "inventory": "true"}, headers=_HEADERS).status_code == 200
        assert client.get(_PATH, params={**query, "site_id": "7001"}, headers=_HEADERS).status_code == 409
    assert _snapshot(enrollment.root) == before


def test_product_catalog_mounts_local_mesh_inspection_without_writing_or_opening_v1(enrolled):
    _, issue = enrolled
    enrollment = issue()
    before = _snapshot(enrollment.root)
    with _open(enrollment) as app, TestClient(app) as client:
        raw = b"[1] 2025/12/03 10:12:33.579 (3)\r\n"
        response = client.post("/api/v2/integer/local-mesh-log/inspect", content=raw,
                               params={"site_id": str(_SITE), "requested_launch_id": _LAUNCH, "format": "text"},
                               headers={**_HEADERS, "Content-Type": "application/octet-stream"})
        assert response.status_code == 200, response.text
        assert response.json()["preview_first_log_time"] == "2025-12-03T10:12:33.579000"
        assert response.json()["observations"] == []
        assert client.get("/api/rail-transit/mesh-analysis/profiles", headers=_HEADERS).status_code == 404
    assert _snapshot(enrollment.root) == before


@pytest.mark.parametrize("analysis", (False, True), ids=("preview", "staged-report"))
def test_catalog_shutdown_fences_local_mesh_and_waits_for_active_work(enrolled, monkeypatch, analysis):
    from netconsole.backend import v2_local_mesh_log as mesh

    _, issue = enrolled
    enrollment = issue()
    before = _snapshot(enrollment.root)
    entered, release = Event(), Event()
    operation = "analyze_report" if analysis else "result"
    original = getattr(mesh.LocalMeshLogInspection, operation)
    staged_reports = []

    def blocked_result(scanner, **kwargs):
        result = original(scanner, **kwargs)
        if analysis:
            staged_reports.append(result)
        entered.set()
        assert release.wait(5)
        return result

    monkeypatch.setattr(mesh.LocalMeshLogInspection, operation, blocked_result)
    responses = []
    params = {"site_id": str(_SITE), "requested_launch_id": _LAUNCH, "format": "text"}
    headers = {**_HEADERS, "Content-Type": "application/octet-stream"}
    raw = b"[1] 2025/12/03 10:12:33.579 (3)\r\n"
    preview_path = mesh.LOCAL_MESH_INSPECT_PATH
    analyze_path = preview_path + "/analyze"
    analyze_params = {**params, "source_name": "mesh.log"}
    with _open(enrollment) as app, TestClient(app) as client:
        def inspect():
            path, query = (analyze_path, analyze_params) if analysis else (preview_path, params)
            responses.append(client.post(path, content=raw, params=query, headers=headers))

        worker = Thread(target=inspect)
        worker.start()
        try:
            assert entered.wait(2)
            app.state.request_quick_ping_shutdown()
            assert app.state.probe_owned_shutdown() == "pending"
            assert client.post(preview_path, content=raw, params=params, headers=headers).status_code == 503
            assert client.post(analyze_path, content=raw, params=analyze_params, headers=headers).status_code == 503
        finally:
            release.set()
            worker.join(5)
        assert not worker.is_alive()
        assert [response.status_code for response in responses] == [503]
        if analysis:
            report, payload = staged_reports[0]
            assert payload.closed
            report_path = preview_path + "/reports/" + report["report_id"]
            report_params = {"site_id": str(_SITE), "requested_launch_id": _LAUNCH}
            assert client.get(report_path, params=report_params, headers=_HEADERS).status_code == 404
        assert app.state.probe_owned_shutdown() == "closed"
    assert _snapshot(enrollment.root) == before


def test_site_profile_is_authenticated_scoped_read_and_missing_is_explicit(enrolled):
    site, issue = enrolled
    line = site.register_organization("SYNTHETIC LINE", "line")
    site.register_site_profile("SYNTHETIC SITE", line)
    enrollment = issue()
    before = _snapshot(enrollment.root)
    path = "/api/v2/integer/catalog/site-profile"
    query = {"site_id": str(_SITE)}

    with _open(enrollment) as app, TestClient(app) as client:
        assert client.get(path, params=query).status_code == 401
        wrong_site = client.get(path, params={**query, "site_id": "7001"}, headers=_HEADERS)
        assert wrong_site.status_code == 409
        response = client.get(path, params=query, headers=_HEADERS)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["site_profile"] == {
            "site_id": str(_SITE), "display_name": "SYNTHETIC SITE", "line_org_id": line,
        }
        assert client.post(path, params=query, headers=_HEADERS).status_code == 405
    assert _snapshot(enrollment.root) == before


def test_syslog_config_is_read_from_active_static_catalog_without_collector_approval(enrolled):
    site, issue = enrolled
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("CREATE INDEX syslog_management_addr_lookup ON management_addresses(address)")
    site.set_syslog_settings(bind_address="192.0.2.10", port=6514, tcp_enabled=True, udp_enabled=False)
    enrollment = issue()
    before = _snapshot(enrollment.root)
    path = "/api/v2/integer/syslog/config"
    query = {"site_id": str(_SITE), "launch_id": _LAUNCH}

    with _open(enrollment) as app, TestClient(app) as client:
        assert client.get(path, params=query).status_code == 401
        assert client.get(path, params={**query, "site_id": "7001"}, headers=_HEADERS).status_code == 409
        assert client.get(path, params={**query, "launch_id": "b" * 32}, headers=_HEADERS).status_code == 409
        response = client.get(path, params=query, headers=_HEADERS)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {
            "model": "netconsole-v2-integer", "schema_version": 1,
            "site_id": str(_SITE), "launch_id": _LAUNCH,
            "saved_listener": {
                "address": "192.0.2.10", "port": 6514, "tcp_enabled": True, "udp_enabled": False,
                "revision": syslog_listener_revision(_SITE, SyslogListenerConfig(
                    address="192.0.2.10", port=6514, tcp_enabled=True, udp_enabled=False,
                )),
            },
        }
        assert client.post(path, params=query, headers=_HEADERS).status_code == 405
    assert _snapshot(enrollment.root) == before


def test_site_profile_missing_is_not_synthesized(enrolled):
    _, issue = enrolled
    enrollment = issue()

    with _open(enrollment) as app, TestClient(app) as client:
        response = client.get(
            "/api/v2/integer/catalog/site-profile", params={"site_id": str(_SITE)}, headers=_HEADERS,
        )

    assert response.status_code == 404
    assert response.json()["detail"] == "persistent V2 site profile not found"


def test_quick_ping_product_control_requires_host_approval_and_uses_no_renderer_target(enrolled):
    _, issue = enrolled
    enrollment = issue()
    params = {"site_id": str(_SITE), "launch_id": _LAUNCH}
    with _open(enrollment) as app, TestClient(app) as client:
        denied = client.post("/api/v2/integer/quick-ping/start", params=params, headers=_HEADERS)
        assert denied.status_code == 403 and "approval" in denied.json()["detail"]

    calls = []

    class ApprovedApplication:
        def run(self):
            calls.append("run")
            return 3

        def release_after_confirmed_exit(self):
            calls.append("release")
            return True

    def factory(*args):
        assert not args
        calls.append("factory")
        return ApprovedApplication()
    factory.device_id = _SITE

    with _open(enrollment, quick_ping_application_factory=factory) as app, TestClient(app) as client:
        wrong_launch = client.post(
            "/api/v2/integer/quick-ping/start", params={**params, "launch_id": "b" * 32}, headers=_HEADERS,
        )
        assert wrong_launch.status_code == 409 and calls == []
        response = client.post(
            "/api/v2/integer/quick-ping/start", params={**params, "target": "192.0.2.10"}, headers=_HEADERS,
        )
        assert response.status_code == 200
        assert response.json()["status"] == "completed" and response.json()["facts"] == 3
        assert calls == ["factory", "run", "release"]


def test_fixed_quick_ping_route_submits_catalog_scheduler_ticket(enrolled, monkeypatch):
    from netconsole.backend import v2_persistent_catalog as backend_catalog

    _, issue = enrolled
    calls = []
    original_run = backend_catalog.run_catalog_collection

    def observe(scheduler, **kwargs):
        calls.append((kwargs["operation"], kwargs["device_id"]))
        return original_run(scheduler, **kwargs)

    class Application:
        def run(self):
            return 1

        def release_after_confirmed_exit(self):
            return True

    def factory():
        return Application()

    factory.device_id = 23
    monkeypatch.setattr(backend_catalog, "run_catalog_collection", observe)
    with _open(issue(), quick_ping_application_factory=factory) as app, TestClient(app) as client:
        response = client.post(
            "/api/v2/integer/quick-ping/start",
            params={"site_id": str(_SITE), "launch_id": _LAUNCH}, headers=_HEADERS,
        )
    assert response.status_code == 200
    assert calls == [("QUICK_PING", 23)]


def test_quick_ping_stop_signals_the_real_owner_and_keeps_partial_raw_count(enrolled):
    _, issue = enrolled
    params = {"site_id": str(_SITE), "launch_id": _LAUNCH}
    started = Event()
    stopped = Event()
    calls = []

    class ApprovedApplication:
        device_id = _SITE
        raw_records = 2

        def run(self):
            from netconsole.application.rail_transit.v2_persistent_quick_ping_runner import QuickPingStopped

            calls.append("run")
            started.set()
            assert stopped.wait(2)
            raise QuickPingStopped("cancelled by test")

        def request_stop(self):
            calls.append("stop")
            stopped.set()
            return True

        def release_after_confirmed_exit(self):
            calls.append("release")
            return True

    with _open(issue(), quick_ping_application_factory=ApprovedApplication) as app, TestClient(app) as client:
        response = []
        worker = Thread(target=lambda: response.append(client.post(
            "/api/v2/integer/quick-ping/start", params=params, headers=_HEADERS,
        )))
        worker.start()
        assert started.wait(2)
        stopped_response = client.post("/api/v2/integer/quick-ping/stop", params=params, headers=_HEADERS)
        worker.join(2)
        assert not worker.is_alive()
        assert stopped_response.status_code == 200
        assert stopped_response.json()["status"] == "cancelled"
        assert stopped_response.json()["raw_records"] == 2
        assert response[0].status_code == 200 and response[0].json()["status"] == "cancelled"
        assert calls == ["run", "stop", "release"]


@pytest.mark.parametrize("confirmed_on_close", [True, False])
def test_quick_ping_unconfirmed_owner_is_retained_through_product_close(enrolled, confirmed_on_close):
    _, issue = enrolled
    params = {"site_id": str(_SITE), "launch_id": _LAUNCH}
    calls = []
    released_on_close = False

    class ApprovedApplication:
        device_id = _SITE
        def run(self):
            calls.append("run")
            raise RuntimeError("synthetic incomplete native owner")

        def release_after_confirmed_exit(self):
            calls.append("release")
            return released_on_close and confirmed_on_close

    def factory():
        calls.append("factory")
        return ApprovedApplication()
    factory.device_id = _SITE

    def operate():
        nonlocal released_on_close
        with _open(issue(), quick_ping_application_factory=factory) as app, TestClient(app) as client:
            path = "/api/v2/integer/quick-ping/start"
            first = client.post(path, params=params, headers=_HEADERS)
            assert first.status_code == 503 and first.json()["detail"] == "Quick Ping drain is not confirmed"
            repeat = client.post(path, params=params, headers=_HEADERS)
            assert repeat.status_code == 503 and repeat.json()["detail"] == "Quick Ping drain is not confirmed"
            assert calls == ["factory", "run", "release"]
            app.state.request_quick_ping_shutdown()
            stopped = client.post(path, params=params, headers=_HEADERS)
            assert stopped.status_code == 503 and stopped.json()["detail"] == "Quick Ping product host is stopping"
            released_on_close = True

    if confirmed_on_close:
        operate()
    else:
        with pytest.raises(RuntimeError, match="owner exit remains unconfirmed"):
            operate()
    assert calls == ["factory", "run", "release", "release"]


def test_managed_quick_ping_probes_preserve_owner_until_exact_confirmation(enrolled):
    _, issue = enrolled
    calls = []
    confirmed = False

    class ApprovedApplication:
        device_id = _SITE
        def run(self):
            calls.append("run")
            raise RuntimeError("synthetic incomplete run")

        def release_after_confirmed_exit(self):
            calls.append("release")
            return confirmed

    with _open(issue(), quick_ping_application_factory=ApprovedApplication) as app, TestClient(app) as client:
        params = {"site_id": str(_SITE), "launch_id": _LAUNCH}
        path = "/api/v2/integer/quick-ping/start"
        assert client.post(path, params=params, headers=_HEADERS).status_code == 503
        assert app.state.probe_owned_shutdown() == "pending"
        assert app.state.probe_owned_shutdown() == "pending"
        assert client.post(path, params=params, headers=_HEADERS).status_code == 503
        confirmed = True
        assert app.state.probe_owned_shutdown() == "closed"
        assert app.state.probe_owned_shutdown() == "closed"
    assert calls == ["run", "release", "release", "release", "release"]


def test_quick_ping_product_rejects_new_start_after_one_shot_or_shutdown(enrolled):
    _, issue = enrolled
    params = {"site_id": str(_SITE), "launch_id": _LAUNCH}
    calls = []
    application = SimpleNamespace(run=lambda: 3, release_after_confirmed_exit=lambda: True)

    def factory():
        calls.append("factory")
        return application
    factory.device_id = _SITE

    path = "/api/v2/integer/quick-ping/start"
    with _open(issue(), quick_ping_application_factory=factory) as app, TestClient(app) as client:
        assert client.post(path, params=params, headers=_HEADERS).status_code == 200
        assert client.post(path, params=params, headers=_HEADERS).status_code == 409
        app.state.request_quick_ping_shutdown()
        assert client.post(path, params=params, headers=_HEADERS).status_code == 503
    assert calls == ["factory"]


def test_quick_ping_host_factory_rejects_unapproved_input():
    from netconsole.backend.v2_persistent_quick_ping_control import TrustedQuickPingApplicationFactory

    with pytest.raises(PermissionError, match="approval"):
        TrustedQuickPingApplicationFactory(object())


def test_syslog_product_readback_requires_host_factory_and_keeps_lifecycle_host_owned(enrolled):
    _, issue = enrolled
    enrollment = issue()
    params = {"site_id": str(_SITE), "launch_id": _LAUNCH}
    paths = ("status", "facts", "readback", "stop", "reopen")
    with _open(enrollment) as app, TestClient(app) as client:
        for path in paths:
            response = client.post(f"/api/v2/integer/syslog/{path}", params=params, headers=_HEADERS) \
                if path in {"stop", "reopen"} else client.get(
                    f"/api/v2/integer/syslog/{path}", params=params, headers=_HEADERS,
                )
            assert response.status_code == 403

    calls = []

    class ApprovedSyslog:
        state = SimpleNamespace(value="READY")
        address = tcp_address = udp_address = None
        saved_listener = SyslogListenerConfig()
        saved_revision = syslog_listener_revision(_SITE, saved_listener)

        def loss_snapshot(self):
            return {"capacity_rejections": 0}

        def readback(self):
            calls.append("readback")
            return ({"sequence": 1, "transport": "UDP"},)

        def stop(self):
            calls.append("stop")
            self.state = SimpleNamespace(value="STOPPED")
            return True

        def reopen(self):
            calls.append("reopen")
            self.state = SimpleNamespace(value="RUNNING")
            self.address = self.tcp_address = self.udp_address = ("0.0.0.0", 514)
            return self.address

    application = ApprovedSyslog()

    def factory(*args):
        assert not args
        calls.append("factory")
        return application

    with _open(enrollment, syslog_application_factory=factory) as app, TestClient(app) as client:
        status = client.get(
            "/api/v2/integer/syslog/status", params={**params, "bind": "renderer", "path": "bad"},
            headers=_HEADERS,
        ).json()
        assert status["state"] == "READY"
        assert status["saved_listener"] == {
            "address": "0.0.0.0", "port": 514, "tcp_enabled": True, "udp_enabled": True,
            "revision": syslog_listener_revision(_SITE, SyslogListenerConfig()),
        }
        assert client.get("/api/v2/integer/syslog/facts", params=params, headers=_HEADERS).json()["facts"] == [
            {"sequence": 1, "transport": "UDP"},
        ]
        assert client.get("/api/v2/integer/syslog/readback", params=params, headers=_HEADERS).json()["count"] == 1
        assert client.post("/api/v2/integer/syslog/stop", params=params, headers=_HEADERS).json()["state"] == "STOPPED"
        reopened = client.post(
            "/api/v2/integer/syslog/reopen", params={**params, "config": "renderer", "approval": "bad"},
            headers=_HEADERS,
        )
        assert reopened.json()["reopened"] is True and reopened.json()["state"] == "RUNNING"
        assert calls == ["factory", "readback", "readback", "stop", "reopen"]
        app.state.request_quick_ping_shutdown()
        refused = client.post("/api/v2/integer/syslog/reopen", params=params, headers=_HEADERS)
        assert refused.status_code == 503
    assert calls == ["factory", "readback", "readback", "stop", "reopen", "stop"]


@pytest.mark.parametrize("raise_on_stop", [False, True])
def test_catalog_close_requires_positive_syslog_drain(enrolled, raise_on_stop):
    _, issue = enrolled
    calls = []

    def stop():
        calls.append("stop")
        if raise_on_stop:
            raise OSError("synthetic unconfirmed stop")
        return False

    application = SimpleNamespace(
        state="RUNNING", address=None, tcp_address=None, udp_address=None,
        saved_listener=SyslogListenerConfig(),
        saved_revision=syslog_listener_revision(_SITE, SyslogListenerConfig()),
        loss_snapshot=lambda: {}, readback=lambda: (), stop=stop, reopen=lambda: ("127.0.0.1", 514),
    )
    with pytest.raises(RuntimeError, match="Syslog owner drain remains unconfirmed"):
        with _open(issue(), syslog_application_factory=lambda: application) as app, TestClient(app) as client:
            params = {"site_id": str(_SITE), "launch_id": _LAUNCH}
            response = client.get("/api/v2/integer/syslog/status", params=params, headers=_HEADERS)
            assert response.status_code == 200
    assert calls == ["stop"]



def test_fixed_syslog_collection_history_uses_lookahead_for_pagination(enrolled, monkeypatch):
    from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission, CollectionHistoryItem
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.backend import v2_product_runtime_syslog_history as runtime_history
    from netconsole.backend import v2_persistent_catalog as backend_catalog

    _, issue = enrolled
    enrollment = replace(issue(), approved_root_volume_id=f"{_VOLUME:016x}",
                         approved_root_file_id=_ROOT_ID, approved_snapshot_sha256="d" * 64)
    live = catalog.TrustedLiveStaticCatalogEnrollment(enrollment, "c" * 32)
    rows = tuple(CollectionHistoryItem(
        task_id=task_id, session_id=task_id, site_id=_SITE, operation="SYSLOG", source_id=None,
        generation_id=None, device_id=None, address_id=None, role=None, observed_at_ns=task_id * 100,
        outcome="OBSERVED", fact_count=1, raw_receipt_sha256="a" * 64,
        raw_file_id="b" * 32, receipt_file_id="c" * 32, raw_locator=f"syslog/{task_id}.raw",
    ) for task_id in (1, 2, 3))
    admissions = {row.task_id: CollectionAdmission(_SITE, row.task_id, row.session_id, "SYSLOG", None, None, None, None, None)
                  for row in rows}

    class FakeSyslogApplication:
        state = "STOPPED"
        address = tcp_address = udp_address = None
        saved_listener = SyslogListenerConfig()
        saved_revision = syslog_listener_revision(_SITE, saved_listener)
        shutdown_resources_released = True

        def readback(self):
            return ()

        def stop(self):
            return True

        def reopen(self):
            return None

        def loss_snapshot(self):
            return {}

        def desktop_stop_status(self):
            return {}

        def request_shutdown(self):
            return True

        def closed_collection_entries(self, *, task_id=None, after=0, before=None, limit=100, after_task_id=None):
            selected = [row for row in rows if row.observed_at_ns >= after and (before is None or row.observed_at_ns < before)]
            if task_id is not None:
                selected = [row for row in selected if row.task_id == task_id]
            if after_task_id is not None:
                selected = [row for row in selected if (row.observed_at_ns, row.task_id) > (after, after_task_id)]
            return "d" * 32, tuple((row.observed_at_ns, admissions[row.task_id], row) for row in selected[:limit])

    class FakeSyslogFactory:
        live_static_enrollment = live

        def matches(self, _enrollment, _launch_id):
            return True

        def __call__(self):
            return FakeSyslogApplication()

    @contextmanager
    def static_scope(scope, **_kwargs):
        yield _ReadOnlySite(scope.catalog.root, _SITE, Event(), domains=("static",))

    monkeypatch.setattr(backend_catalog, "ProductSyslogFactory", FakeSyslogFactory)
    monkeypatch.setattr(backend_catalog, "IntegerSyslogDesktopRuntime", FakeSyslogApplication)
    monkeypatch.setattr(backend_catalog, "open_pinned_live_static_catalog_scope", static_scope)
    monkeypatch.setattr(runtime_history, "read_fixed_syslog_collection_evidence",
                        lambda _factory, **values: SimpleNamespace(item=values["retained"]))
    params = {"site_id": str(_SITE), "requested_launch_id": _LAUNCH, "operation": "SYSLOG",
              "after_observed_at_ns": "0", "limit": 2}
    with _open(enrollment, syslog_application_factory=FakeSyslogFactory(), live_static_enrollment=live) as app, TestClient(app) as client:
        status = client.get("/api/v2/integer/syslog/status",
                            params={"site_id": str(_SITE), "launch_id": _LAUNCH}, headers=_HEADERS)
        assert status.status_code == 200, status.text
        first = client.get("/api/v2/integer/collection-history", params=params, headers=_HEADERS)
        assert first.status_code == 200, first.text
        assert [row["task_id"] for row in first.json()["items"]] == [1, 2]
        assert first.json()["next_cursor"] == {"observed_at_ns": "200", "task_id": 2}
        second = client.get("/api/v2/integer/collection-history",
                            params=params | {"after_observed_at_ns": "200", "after_task_id": "2"}, headers=_HEADERS)
        assert second.status_code == 200, second.text
        assert [row["task_id"] for row in second.json()["items"]] == [3]
        assert second.json()["next_cursor"] is None


def test_syslog_host_factory_rejects_unapproved_input():
    from netconsole.backend.v2_persistent_syslog_control import TrustedSyslogApplicationFactory

    with pytest.raises(PermissionError, match="approval"):
        TrustedSyslogApplicationFactory(object())


@pytest.mark.parametrize("changes", [
    {"state": "INCOMPLETE"}, {"site_id": "7001"}, {"site_schema": 99},
    {"root_volume_id": "a" * 16}, {"root_file_id": "a" * 32}, {"extra": True},
])
def test_rejects_even_hash_pinned_wrong_marker_or_native_identity(enrolled, changes):
    _, issue = enrolled
    with pytest.raises(ValueError), _open(issue(**changes)):
        pytest.fail("not enrolled")


def test_rejects_missing_marker_and_unpinned_replacement(enrolled):
    _, issue = enrolled
    original = issue()
    issue(profile="replacement")
    with pytest.raises(ValueError, match="pin mismatch"), _open(original):
        pytest.fail("must not self-pin current bytes")
    (original.root / catalog._MARKER).unlink()
    with pytest.raises(FileNotFoundError), _open(original):
        pytest.fail("missing marker")


def test_rejects_same_schema_wrong_domain_and_any_live_sidecar(enrolled):
    site, issue = enrolled
    enrollment = issue()
    path = site.directory / "history.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE site_meta SET domain='tasks'")
    with pytest.raises(ValueError, match="database identity mismatch"), _open(enrollment):
        pytest.fail("mixed domain")
    (site.directory / "history.sqlite3-wal").write_bytes(b"unconfirmed TEST sidecar")
    with pytest.raises(ValueError, match="closed, checkpointed"), _open(enrollment):
        pytest.fail("live sidecar")


@pytest.mark.parametrize("layer", ("raw", "facts", "derived", "archive"))
def test_rejects_persistent_site_missing_a_required_data_layer(enrolled, layer):
    site, issue = enrolled
    (site.directory / layer).rmdir()
    with pytest.raises(FileNotFoundError), _open(issue()):
        pytest.fail("persistent site must expose every Raw/Facts/Derived/Archive layer")


def test_rejects_aliased_marker_even_when_bytes_match(enrolled):
    _, issue = enrolled
    enrollment = issue()
    original = enrollment.root / catalog._MARKER
    displaced = enrollment.root / "copied-fixture"
    original.rename(displaced)
    original.hardlink_to(displaced)
    with pytest.raises(ValueError, match="rejected alias"), _open(enrollment):
        pytest.fail("aliased marker")


def test_rejects_wal_header_in_absence_of_sidecars(enrolled):
    site, issue = enrolled
    enrollment = issue()
    path = site.directory / "history.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    assert not path.with_name("history.sqlite3-wal").exists()
    with pytest.raises(ValueError, match="rollback-format"), _open(enrollment):
        pytest.fail("WAL-format DB not writable even when fully checkpointed")


def test_readonly_organizations_fit_ap_controller_and_address_pages(enrolled):
    site, issue = enrolled
    line = site.register_organization("SYNTHETIC LINE", "line")
    station = site.register_organization("SYNTHETIC STATION", "station", parent_id=line)
    ac = site.register_device("SYNTHETIC AC", kind="ac", org_id=station)
    ap = site.register_device("SYNTHETIC FIT-AP", kind="fit_ap", org_id=station)
    site.enroll_fit_ap(ap, ac)
    primary = site.register_management_address(ap, "PRIMARY", "192.0.2.11")
    backup = site.register_management_address(ap, "BACKUP", "192.0.2.12")
    port = site.register_port(ap, "synthetic-link")
    enrollment = issue()
    before = _snapshot(enrollment.root)
    query = {"site_id": str(_SITE), "limit": 1}
    org_url = "/api/v2/integer/catalog/organizations"
    device_url = f"{_PATH}/{ap}"
    with _open(enrollment) as app, TestClient(app) as client:
        assert client.get(org_url, params=query).status_code == 401
        first_org = client.get(org_url, params=query, headers=_HEADERS).json()
        assert first_org["next_cursor"] == line and first_org["items"][0]["kind"] == "line"
        next_org = client.get(org_url, params={**query, "after_id": str(line)}, headers=_HEADERS).json()
        assert next_org["items"][0]["parent_org_id"] == line
        assert next_org["items"][0]["org_id"] == station
        assert client.get(device_url, params={**query, "site_id": "7001"}, headers=_HEADERS).status_code == 409
        detail = client.get(device_url, params=query, headers=_HEADERS)
        assert detail.headers["cache-control"] == "no-store"
        data = detail.json()
        assert data["device"]["kind"] == "fit_ap" and data["device"]["org_id"] == station
        assert data["controller_id"] == str(ac) and data["device"]["device_id"] == str(ap)
        assert data["ports"]["items"][0]["port_id"] == port
        assert data["addresses"]["next_cursor"] == primary
        assert data["addresses"]["items"][0]["role"] == "PRIMARY"
        second = client.get(device_url, params={**query, "after_address_id": str(primary)}, headers=_HEADERS).json()
        assert second["addresses"]["items"] == [{"address_id": backup, "address": "192.0.2.12", "role": "BACKUP"}]
        assert client.get(device_url, params={**query, "after_port_id": "00"}, headers=_HEADERS).status_code == 400
        assert client.get(f"{_PATH}/099", params=query, headers=_HEADERS).status_code == 400
        assert client.get(f"{_PATH}/99", params=query, headers=_HEADERS).status_code == 404
        assert client.get(f"{_PATH}/{_SITE}", params=query, headers=_HEADERS).json()["device"]["device_id"] == str(_SITE)
        assert client.post(org_url, headers=_HEADERS).status_code == 405
        # There is no GET endpoint at the organization-item URL; in a read-only
        # Catalog the mutation route is absent, not an unauthorized mutation.
        assert client.put(f"{org_url}/1", headers=_HEADERS, json={"name": "blocked", "parent_id": None}).status_code == 404
    assert _snapshot(enrollment.root) == before


def test_approved_persistent_writer_uses_native_site_and_preserves_address_history(enrolled, monkeypatch):
    site, issue = enrolled
    from netconsole.backend.v2_persistent_catalog_writer import PersistentCatalogWriteOwner
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog
    from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
    from netconsole.storage.v2_catalog_operator_receipt import (
        ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
    )

    enrollment = catalog.TrustedV2CatalogEnrollment(
        site.root, _SITE, issue().approved_ready_marker_sha256,
        f"{_VOLUME:016x}", _ROOT_ID, "a" * 64,
    )
    profile = Path(Path.cwd().anchor) / "synthetic-writer-control" / "NetConsole-V2-Operator"
    selection = ApprovedCatalogSelection(
        TrustedCatalogReceiptLocation(profile, f"{_VOLUME:016x}", "2" * 32), _SITE,
    )
    receipt = ApprovedCatalogReceipt(
        site.root, f"{_VOLUME:016x}", _ROOT_ID, _SITE, 3, "a" * 64,
        enrollment.approved_ready_marker_sha256,
    )
    owner = PersistentCatalogWriteOwner(enrollment, selection, receipt, _LAUNCH)
    writes = []
    protected_line_id = site.register_organization("Protected line", "line")

    @contextmanager
    def approved_writer(_self):
        writes.append("open")
        yield SimpleNamespace(
            site=PersistentIntegerSite(site.root, _SITE),
            is_available=lambda lease_active: lease_active(),
            mutate=lambda operation: (writes.append("generation"), operation(PersistentIntegerSite(site.root, _SITE)))[1],
        )

    monkeypatch.setattr(PersistentCatalogWriteOwner, "open", approved_writer)
    with _open(enrollment, catalog_write_owner=owner) as app, TestClient(app) as client:
        ready = client.get("/api/v2/integer/ready", headers=_HEADERS)
        assert ready.status_code == 200 and ready.json()["write_enabled"] is True
        assert ready.json()["address_correction_enabled"] is True
        node = client.post(
            "/api/v2/integer/catalog/organizations", params={"site_id": str(_SITE)},
            headers=_HEADERS, json={"name": "Synthetic node", "kind": "other", "parent_id": None},
        )
        assert node.status_code == 200
        parent = client.post(
            "/api/v2/integer/catalog/organizations", params={"site_id": str(_SITE)},
            headers=_HEADERS, json={"name": "Synthetic parent", "kind": "other", "parent_id": None},
        )
        assert parent.status_code == 200
        node_id = node.json()["org_id"]
        parent_id = parent.json()["org_id"]
        numeric_org = client.post(
            "/api/v2/integer/catalog/devices", params={"site_id": str(_SITE)}, headers=_HEADERS,
            json={"name": "Rounded identity", "kind": "switch", "org_id": 9007199254740992,
                  "primary_address": "192.0.2.39", "backup_address": None},
        )
        assert numeric_org.status_code == 400 and "safe integer" in numeric_org.json()["detail"]
        device = client.post(
            "/api/v2/integer/catalog/devices", params={"site_id": str(_SITE)}, headers=_HEADERS,
            json={"name": "Synthetic switch", "kind": "switch", "org_id": node_id,
                  "primary_address": "192.0.2.40", "backup_address": "2001:db8::40"},
        )
        assert device.status_code == 200
        device_id = device.json()["device_id"]
        numeric_update = client.put(
            f"{_PATH}/{device_id}", params={"site_id": str(_SITE)}, headers=_HEADERS,
            json={"name": "Synthetic switch", "kind": "switch", "org_id": 9007199254740992},
        )
        assert numeric_update.status_code == 400 and "safe integer" in numeric_update.json()["detail"]
        detail = client.get(f"{_PATH}/{device_id}", params={"site_id": str(_SITE)}, headers=_HEADERS).json()
        addresses = [(item["address_id"], item["role"], item["address"]) for item in detail["addresses"]["items"]]
        denied_line_move = client.put(
            f"/api/v2/integer/catalog/organizations/{protected_line_id}", params={"site_id": str(_SITE)},
            headers=_HEADERS, json={"name": "Must remain unchanged", "parent_id": parent_id},
        )
        assert denied_line_move.status_code == 400
        assert "line organization must remain a root" in denied_line_move.json()["detail"]
        protected = IntegerCatalog(site).get_organization(protected_line_id).organization
        assert protected.name == "Protected line" and protected.parent_org_id is None
        moved = client.put(
            f"/api/v2/integer/catalog/organizations/{node_id}", params={"site_id": str(_SITE)},
            headers=_HEADERS, json={"name": "Synthetic node renamed", "parent_id": parent_id},
        )
        assert moved.status_code == 200 and moved.json()["org_id"] == node_id
        moved_device = client.get(
            f"{_PATH}/{device_id}", params={"site_id": str(_SITE)}, headers=_HEADERS,
        ).json()
        assert moved_device["device"]["org_id"] == node_id
        assert [(item["address_id"], item["role"], item["address"]) for item in moved_device["addresses"]["items"]] == addresses
        sibling = client.post(
            "/api/v2/integer/catalog/organizations", params={"site_id": str(_SITE)},
            headers=_HEADERS, json={"name": "Synthetic sibling", "kind": "other", "parent_id": parent_id},
        )
        assert sibling.status_code == 200
        cycle = client.put(
            f"/api/v2/integer/catalog/organizations/{parent_id}", params={"site_id": str(_SITE)},
            headers=_HEADERS, json={"name": "Synthetic parent", "parent_id": node_id},
        )
        assert cycle.status_code == 400 and "cycle" in cycle.json()["detail"]
        sibling = client.post(
            "/api/v2/integer/catalog/organizations", params={"site_id": str(_SITE)},
            headers=_HEADERS, json={"name": "Synthetic sibling", "kind": "other", "parent_id": parent_id},
        )
        assert sibling.status_code == 200
        duplicate = client.put(
            f"/api/v2/integer/catalog/organizations/{node_id}", params={"site_id": str(_SITE)},
            headers=_HEADERS, json={"name": "Synthetic sibling", "parent_id": parent_id},
        )
        assert duplicate.status_code == 400 and "duplicate" in duplicate.json()["detail"]
        numeric_parent = client.put(
            f"/api/v2/integer/catalog/organizations/{node_id}", params={"site_id": str(_SITE)},
            headers=_HEADERS, json={"name": "Synthetic node renamed", "parent_id": 9007199254740992},
        )
        assert numeric_parent.status_code == 400 and "safe integer" in numeric_parent.json()["detail"]
        organizations = client.get(
            "/api/v2/integer/catalog/organizations", params={"site_id": str(_SITE)}, headers=_HEADERS,
        ).json()["items"]
        node_row = next(item for item in organizations if item["org_id"] == node_id)
        assert node_row["name"] == "Synthetic node renamed" and node_row["parent_org_id"] == parent_id
        corrected = client.put(
            f"{_PATH}/{device_id}", params={"site_id": str(_SITE)}, headers=_HEADERS,
            json={"name": "Synthetic switch", "kind": "switch", "org_id": node_id,
                  "primary_address": "192.0.2.41", "backup_address": "2001:db8::40"},
        )
        assert corrected.status_code == 200 and corrected.json()["device_id"] == device_id
        addresses = [(address_id, role, "192.0.2.41" if role == "PRIMARY" else address)
                     for address_id, role, address in addresses]
        with closing(site._open("history", writable=True)) as history, history:
            history.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,?,?,?)",
                            (int(device_id), 1, 1, "inventory"))
        history_before = (site.directory / "history.sqlite3").read_bytes()
        denied = client.put(
            f"{_PATH}/{device_id}", params={"site_id": str(_SITE)}, headers=_HEADERS,
            json={"name": "incorrect update", "kind": "switch", "org_id": None,
                  "primary_address": "192.0.2.42", "backup_address": "2001:db8::40"},
        )
        assert denied.status_code == 400 and "no collection evidence" in denied.json()["detail"]
        assert (site.directory / "history.sqlite3").read_bytes() == history_before
        edited = client.put(
            f"{_PATH}/{device_id}", params={"site_id": str(_SITE)}, headers=_HEADERS,
            json={"name": "Synthetic switch renamed", "kind": "switch", "org_id": None},
        )
        assert edited.status_code == 200
        retired = client.delete(f"{_PATH}/{device_id}", params={"site_id": str(_SITE)}, headers=_HEADERS)
        assert retired.status_code == 200
    reopened = PersistentIntegerSite(site.root, _SITE)
    final = IntegerCatalog(reopened).get_device(int(device_id))
    assert final is not None and final.device.retired and final.device.name == "Synthetic switch renamed"
    assert [(item.address_id, item.role, item.address) for item in final.addresses.items] == addresses

    # Even a writer with a separate collector approval cannot repurpose the
    # target IP for that owner. The check occurs before calling the mutation.
    def approved_collector():
        pytest.fail("address correction must not start the approved collector")

    other = site.save_device("uncollected switch", kind="switch", primary_address="192.0.2.50")
    with _open(enrollment, catalog_write_owner=owner, quick_ping_application_factory=approved_collector) as app, TestClient(app) as client:
        ready = client.get("/api/v2/integer/ready", headers=_HEADERS).json()
        assert ready["write_enabled"] is True and ready["address_correction_enabled"] is False
        before_writes = list(writes)
        denied = client.put(
            f"{_PATH}/{other}", params={"site_id": str(_SITE)}, headers=_HEADERS,
            json={"name": "uncollected switch", "kind": "switch", "org_id": None,
                  "primary_address": "192.0.2.51", "backup_address": None},
        )
        assert denied.status_code == 403 and "catalog-only owner" in denied.json()["detail"]
        assert writes == before_writes
        assert IntegerCatalog(site).get_device(other).addresses.items[0].address == "192.0.2.50"

    stale = replace(owner, launch_id="b" * 32)
    with pytest.raises(ValueError, match="authenticated launch"):
        with _open(enrollment, catalog_write_owner=stale):
            pytest.fail("stale writer was accepted")


@pytest.mark.parametrize("failure_call", [1, 2, 3])
def test_windows_native_writer_stops_on_publication_failure_and_preserves_committed_data(
    control_temp, tmp_path, monkeypatch, failure_call,
):
    """Actual native owner: share conflict and publication failure are fail-closed."""
    from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
    from netconsole.backend import v2_persistent_catalog_writer as writer_module
    from netconsole.backend.v2_persistent_catalog_writer import PersistentCatalogWriteOwner
    from netconsole.core import runtime_environment
    from netconsole.core.v2_integer_identity import encode_id
    from netconsole.repositories.v2_integer_foundation import initialize_integer_site
    from netconsole.storage.v2_catalog_operator_receipt import (
        ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
        read_approved_catalog_receipt,
    )
    from netconsole.storage.v2_persistent_bootstrap import (
        pin_operator_private_windows_profile, pin_persistent_windows_root,
    )
    from test_v2_product_quick_ping_native_control import _acl
    site_id = _SITE
    seed = tmp_path / "seed"
    seed.mkdir()
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    seed_site = initialize_integer_site(seed, site_id)
    line = seed_site.register_organization("native line", "line")
    seed_site.register_site_profile("native site", line)
    seed_site.set_syslog_settings()
    seed_site.register_device("native seed", kind="switch")
    if failure_call == 1:
        # A realistic large Static store must not be rejected by a fixed
        # one-MiB full-file header probe. This is synthetic TEST data only.
        with closing(seed_site._open("static", writable=True)) as connection, connection:
            connection.executemany(
                "INSERT INTO devices(name,kind) VALUES (?,?)",
                ((f"synthetic switch {index:04d} " + "x" * 220, "switch") for index in range(5000)),
            )
        assert (seed_site.directory / "static.sqlite3").stat().st_size > 1 << 20
    snapshot = seed_site.export_static_snapshot(include_collection_config=True)
    root = control_temp / "synthetic-data"
    operator = control_temp / "NetConsole-V2-Operator"
    profile = operator / "catalog-control"
    for path in (root, operator, profile):
        path.mkdir()
        _acl(path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    monkeypatch.setattr(runtime_environment, "runtime_mode", lambda: runtime_environment.RuntimeMode.DESKTOP)
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: runtime_environment.RuntimeMode.DESKTOP)

    with pin_persistent_windows_root(root) as pinned:
        pin = bootstrap.IntegerPersistentBootstrapPin(
            pinned.volume_id, pinned.file_id, encode_id(site_id), hashlib.sha256(snapshot).hexdigest(),
        )
    result = bootstrap.IntegerPersistentBootstrapOperator(root, pin, snapshot).construct()
    if failure_call == 1:
        assert (root / str(site_id) / "static.sqlite3").stat().st_size > 1 << 20
    with pin_operator_private_windows_profile(profile) as pinned:
        selection = ApprovedCatalogSelection(
            TrustedCatalogReceiptLocation(profile, pinned.volume_id, pinned.file_id), site_id,
        )
    receipt_value = {
        "kind": "netconsole-v2-catalog-enrollment", "schema": 1, "site_id": encode_id(site_id), "state": "READY",
        "root": str(root), "site_schema": 3, "root_volume_id": result.root_volume_id,
        "root_file_id": result.root_file_id, "static_snapshot_sha256": result.static_snapshot_sha256,
        "ready_marker_sha256": result.ready_marker_sha256,
    }
    (profile / "catalog-enrollment.json").write_bytes(
        json.dumps(receipt_value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    )
    (profile / "product-catalog-write-approval.json").write_bytes(json.dumps({
        "kind": "netconsole-v2-product-catalog-write-approval", "schema": 1, "site_id": str(site_id),
        "root_volume_id": result.root_volume_id, "root_file_id": result.root_file_id,
        "ready_marker_sha256": result.ready_marker_sha256,
    }, sort_keys=True, separators=(",", ":")).encode())

    def make_owner():
        current = read_approved_catalog_receipt(selection.location, expected_site_id=site_id, expected_site_schema=3)
        enrolled = catalog.TrustedV2CatalogEnrollment(
            current.root, site_id, current.ready_marker_sha256, current.root_volume_id,
            current.root_file_id, current.static_snapshot_sha256,
        )
        return enrolled, PersistentCatalogWriteOwner(enrolled, selection, current, _LAUNCH)

    enrollment, owner = make_owner()
    with _open(enrollment, catalog_write_owner=owner) as app, TestClient(app) as client:
        created = client.post(
            "/api/v2/integer/catalog/organizations", params={"site_id": str(site_id)}, headers=_HEADERS,
            json={"name": "native line", "kind": "line", "parent_id": None},
        )
        assert created.status_code == 200
        native_device = client.post(
            "/api/v2/integer/catalog/devices", params={"site_id": str(site_id)}, headers=_HEADERS,
            json={"name": "native switch", "kind": "switch", "org_id": created.json()["org_id"],
                  "primary_address": "192.0.2.41", "backup_address": "2001:db8::41"},
        )
        assert native_device.status_code == 200
        native_device_id = native_device.json()["device_id"]
        native_before = client.get(
            f"/api/v2/integer/catalog/devices/{native_device_id}",
            params={"site_id": str(site_id)}, headers=_HEADERS,
        ).json()
        edited = client.put(
            f"/api/v2/integer/catalog/devices/{native_device_id}",
            params={"site_id": str(site_id)}, headers=_HEADERS,
            json={"name": "native switch renamed", "kind": "switch", "org_id": None},
        )
        assert edited.status_code == 200
        native_after = client.get(
            f"/api/v2/integer/catalog/devices/{native_device_id}",
            params={"site_id": str(site_id)}, headers=_HEADERS,
        ).json()
        assert native_after["device"]["device_id"] == native_before["device"]["device_id"] == native_device_id
        assert [item["address_id"] for item in native_after["addresses"]["items"]] == [
            item["address_id"] for item in native_before["addresses"]["items"]
        ]

    enrollment, owner = make_owner()
    with _open(enrollment) as readonly, TestClient(readonly) as read_client:
        with _open(enrollment, catalog_write_owner=owner) as writable, TestClient(writable) as write_client:
            blocked = write_client.post(
                "/api/v2/integer/catalog/devices", params={"site_id": str(site_id)}, headers=_HEADERS,
                json={"name": "share-blocked", "kind": "switch", "org_id": None,
                      "primary_address": None, "backup_address": None},
            )
            assert blocked.status_code == 409
        assert read_client.get(
            "/api/v2/integer/catalog/organizations", params={"site_id": str(site_id)}, headers=_HEADERS,
        ).status_code == 200

    enrollment, owner = make_owner()
    from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
    native_save_device = PersistentIntegerSite.save_device

    def fail_before_db_commit(*_args, **_kwargs):
        raise sqlite3.DatabaseError("synthetic DB boundary interruption")

    monkeypatch.setattr(PersistentIntegerSite, "save_device", fail_before_db_commit)
    with _open(enrollment, catalog_write_owner=owner) as app, TestClient(app) as client:
        assert client.post(
            "/api/v2/integer/catalog/devices", params={"site_id": str(site_id)}, headers=_HEADERS,
            json={"name": "db-failure", "kind": "switch", "org_id": None,
                  "primary_address": None, "backup_address": None},
        ).status_code == 409
    monkeypatch.setattr(PersistentIntegerSite, "save_device", native_save_device)

    enrollment, owner = make_owner()
    calls = 0
    native_write = writer_module._write_marker_handle

    def fail_at_grant(handle, data):
        nonlocal calls
        calls += 1
        if calls == failure_call:
            raise OSError("synthetic publication interruption")
        native_write(handle, data)

    monkeypatch.setattr(writer_module, "_write_marker_handle", fail_at_grant)
    with _open(enrollment, catalog_write_owner=owner) as app, TestClient(app) as client:
        failed = client.post(
            "/api/v2/integer/catalog/devices", params={"site_id": str(site_id)}, headers=_HEADERS,
            json={"name": "committed-before-grant-failure", "kind": "switch", "org_id": None,
                  "primary_address": "192.0.2.50", "backup_address": None},
        )
        assert failed.status_code == 409
        assert client.get("/api/v2/integer/ready", headers=_HEADERS).json()["write_enabled"] is False
        assert client.post(
            "/api/v2/integer/catalog/organizations", params={"site_id": str(site_id)}, headers=_HEADERS,
            json={"name": "stopped", "kind": "line", "parent_id": None},
        ).status_code == 409
    with closing(sqlite3.connect(root / str(site_id) / "static.sqlite3")) as db:
        assert db.execute(
            "SELECT name FROM devices WHERE name=?", ("committed-before-grant-failure",),
        ).fetchone() == ("committed-before-grant-failure",)
    current = read_approved_catalog_receipt(selection.location, expected_site_id=site_id, expected_site_schema=3)
    stopped_enrollment = catalog.TrustedV2CatalogEnrollment(
        current.root, site_id, current.ready_marker_sha256, current.root_volume_id,
        current.root_file_id, current.static_snapshot_sha256,
    )
    stopped_owner = PersistentCatalogWriteOwner(stopped_enrollment, selection, current, _LAUNCH)
    with pytest.raises((PermissionError, ValueError, OSError)):
        with _open(stopped_enrollment, catalog_write_owner=stopped_owner):
            pytest.fail("incomplete native publication reopened")


def test_windows_managed_product_child_real_write_api_roundtrip_and_restart(control_temp, tmp_path, monkeypatch):
    """Exercise the real Product child, grant binding, writer lease and HTTP writes."""
    from http.client import HTTPConnection
    from io import StringIO
    import os
    from threading import Thread
    from time import monotonic, sleep

    from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
    from netconsole.backend import v2_persistent_catalog_child as catalog_child
    from netconsole.backend import v2_persistent_product_child as product_child
    from netconsole.core.v2_integer_identity import encode_id
    from netconsole.repositories.v2_integer_foundation import initialize_integer_site
    from netconsole.storage.v2_catalog_operator_receipt import (
        ApprovedCatalogSelection, TrustedCatalogReceiptLocation, read_approved_catalog_receipt,
    )
    from netconsole.storage.v2_persistent_bootstrap import (
        pin_operator_private_windows_profile, pin_persistent_windows_root,
    )
    from test_v2_product_native_launch import launch_record
    from test_v2_product_quick_ping_native_control import _acl

    site_id = _SITE
    launch_ids = ("c" * 32, "d" * 32, "e" * 32)
    root = control_temp / "synthetic-product-data"
    operator = control_temp / "NetConsole-V2-Operator"
    profile = operator / "catalog-control"
    runtime = operator / "catalog-runtime"
    for directory in (root, operator, profile, runtime):
        directory.mkdir()
        _acl(directory)

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    monkeypatch.setattr(catalog_child, "_mount_fixed_renderer", lambda _app: None)

    seed = tmp_path / "seed"
    seed.mkdir()
    seed_site = initialize_integer_site(seed, site_id)
    seed_line = seed_site.register_organization("synthetic seed line", "line")
    seed_site.register_site_profile("synthetic product site", seed_line)
    seed_site.set_syslog_settings()
    seed_site.register_device("synthetic seed device", kind="switch")
    snapshot = seed_site.export_static_snapshot(include_collection_config=True)

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    with pin_persistent_windows_root(root) as pinned:
        bootstrap_pin = bootstrap.IntegerPersistentBootstrapPin(
            pinned.volume_id, pinned.file_id, encode_id(site_id), hashlib.sha256(snapshot).hexdigest(),
        )
    result = bootstrap.IntegerPersistentBootstrapOperator(root, bootstrap_pin, snapshot).construct()

    with pin_operator_private_windows_profile(profile) as pinned:
        selection = ApprovedCatalogSelection(
            TrustedCatalogReceiptLocation(profile, pinned.volume_id, pinned.file_id), site_id,
        )
    receipt = {
        "kind": "netconsole-v2-catalog-enrollment", "schema": 1, "site_id": encode_id(site_id), "state": "READY",
        "root": str(root), "site_schema": 3, "root_volume_id": result.root_volume_id,
        "root_file_id": result.root_file_id, "static_snapshot_sha256": result.static_snapshot_sha256,
        "ready_marker_sha256": result.ready_marker_sha256,
    }
    (operator / "catalog-selection.json").write_bytes(json.dumps({
        "kind": "netconsole-v2-catalog-selection", "schema": 1, "site_id": encode_id(site_id),
        "volume_id": selection.location.volume_id, "file_id": selection.location.file_id,
    }, sort_keys=True, separators=(",", ":")).encode())
    (profile / "catalog-enrollment.json").write_bytes(
        json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()
    )
    from netconsole.backend.v2_product_catalog_write_prepare import prepare_fixed_product_catalog_write
    with pytest.raises(PermissionError, match="explicit primary Catalog"):
        prepare_fixed_product_catalog_write(operator, review=lambda _: None, confirm=lambda: False)
    assert not (profile / "product-catalog-write-approval.json").exists()
    assert prepare_fixed_product_catalog_write(operator, review=lambda _: None, confirm=lambda: True) == site_id

    def stage_launch(receipt_value, launch_id):
        record = launch_record(SimpleNamespace(
            site_id=site_id, root_volume_id=receipt_value.root_volume_id, root_file_id=receipt_value.root_file_id,
            ready_marker_sha256=receipt_value.ready_marker_sha256,
            static_snapshot_sha256=receipt_value.static_snapshot_sha256,
        ))
        record["launch_id"] = launch_id
        (profile / "product-native-launch-intent.json").write_bytes(
            json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        )

    current = read_approved_catalog_receipt(
        selection.location, expected_site_id=site_id, expected_site_schema=3,
    )
    stage_launch(current, launch_ids[0])

    def start_child(launch_id):
        token = "synthetic-managed-product-session-value"
        output = StringIO()
        codes = []
        read_fd, write_fd = os.pipe()
        incoming = os.fdopen(read_fd, "r")
        parent = os.fdopen(write_fd, "w")
        thread = Thread(
            target=lambda: codes.append(product_child.serve_product_from_parent(incoming, output)), daemon=True,
        )
        thread.start()
        parent.write(json.dumps({
            "schema": 1, "profile": "persistent-readonly", "session_token": token,
            "launch_id": launch_id, "operator_directory": str(operator),
        }) + "\n")
        parent.flush()
        deadline = monotonic() + 15
        while "\n" not in output.getvalue() and monotonic() < deadline:
            sleep(0.02)
        lines = output.getvalue().splitlines()
        assert lines, output.getvalue()
        event = json.loads(lines[0])
        assert event["event"] == "listening", output.getvalue()
        return token, incoming, parent, thread, output, event, deadline, codes

    def request(port, token, path, *, method="GET", payload=None, deadline):
        body = None if payload is None else json.dumps(payload)
        headers = {} if token is None else {"x-netconsole-session": token}
        if body is not None:
            headers["content-type"] = "application/json"
        while monotonic() < deadline:
            connection = HTTPConnection("127.0.0.1", port, timeout=1)
            try:
                connection.request(method, path, body=body, headers=headers)
                response = connection.getresponse()
                raw = response.read()
                return response.status, json.loads(raw) if raw else {}
            except (ConnectionRefusedError, ConnectionResetError):
                sleep(0.03)
            finally:
                connection.close()
        pytest.fail(f"managed product child did not answer {method} {path}")

    token, incoming, parent, thread, output, event, deadline, codes = start_child(launch_ids[0])
    try:
        base = f"/api/v2/integer/catalog/organizations?site_id={site_id}"
        status, _ = request(event["port"], None, "/api/v2/integer/ready", deadline=deadline)
        assert status == 401
        status, _ = request(
            event["port"], None, base, method="POST",
            payload={"name": "unauthorized", "kind": "other", "parent_id": None}, deadline=deadline,
        )
        assert status == 401
        status, ready = request(
            event["port"], token, "/api/v2/integer/ready", deadline=deadline,
        )
        assert status == 200 and ready["write_enabled"] is True and ready["launch_id"] == launch_ids[0]
        assert ready["address_correction_enabled"] is True

        status, node = request(
            event["port"], token, base, method="POST", payload={"name": "managed node", "kind": "other", "parent_id": None},
            deadline=deadline,
        )
        assert status == 200 and type(node["org_id"]) is int and node["org_id"] > 0
        status, station = request(
            event["port"], token, base, method="POST",
            payload={"name": "managed station", "kind": "station", "parent_id": node["org_id"]}, deadline=deadline,
        )
        assert status == 200 and type(station["org_id"]) is int and station["org_id"] > 0
        org_path = "/api/v2/integer/catalog/organizations"
        status, protected_line = request(
            event["port"], token, base, method="POST",
            payload={"name": "protected line", "kind": "line", "parent_id": None}, deadline=deadline,
        )
        assert status == 200
        status, denied_line_move = request(
            event["port"], token, f"{org_path}/{protected_line['org_id']}?site_id={site_id}", method="PUT",
            payload={"name": "must remain unchanged", "parent_id": station["org_id"]}, deadline=deadline,
        )
        assert status == 400 and "line organization must remain a root" in denied_line_move["detail"]
        status, moved_node = request(
            event["port"], token, f"{org_path}/{node['org_id']}?site_id={site_id}", method="PUT",
            payload={"name": "managed node renamed", "parent_id": station["org_id"]}, deadline=deadline,
        )
        assert status == 400 and "cycle" in moved_node["detail"]
        status, moved_node = request(
            event["port"], token, f"{org_path}/{node['org_id']}?site_id={site_id}", method="PUT",
            payload={"name": "managed node renamed", "parent_id": None}, deadline=deadline,
        )
        assert status == 200 and moved_node["org_id"] == node["org_id"]
        status, parent_org = request(
            event["port"], token, base, method="POST",
            payload={"name": "managed parent", "kind": "other", "parent_id": None}, deadline=deadline,
        )
        assert status == 200
        status, moved_node = request(
            event["port"], token, f"{org_path}/{node['org_id']}?site_id={site_id}", method="PUT",
            payload={"name": "managed node renamed", "parent_id": parent_org["org_id"]}, deadline=deadline,
        )
        assert status == 200 and moved_node["org_id"] == node["org_id"]
        status, sibling = request(
            event["port"], token, base, method="POST",
            payload={"name": "managed sibling", "kind": "other", "parent_id": parent_org["org_id"]}, deadline=deadline,
        )
        assert status == 200
        status, invalid = request(
            event["port"], token, f"{org_path}/{sibling['org_id']}?site_id={site_id}", method="PUT",
            payload={"name": "managed node renamed", "parent_id": parent_org["org_id"]}, deadline=deadline,
        )
        assert status == 400 and "duplicate" in invalid["detail"]
        status, invalid = request(
            event["port"], token, f"{org_path}/{parent_org['org_id']}?site_id={site_id}", method="PUT",
            payload={"name": "managed parent", "parent_id": node["org_id"]}, deadline=deadline,
        )
        assert status == 400 and "cycle" in invalid["detail"]
        status, invalid = request(
            event["port"], token, f"{org_path}/{node['org_id']}?site_id={site_id}", method="PUT",
            payload={"name": "managed node renamed", "parent_id": 999999}, deadline=deadline,
        )
        assert status == 400 and "does not exist" in invalid["detail"]
        status, invalid = request(
            event["port"], token, f"{org_path}/{node['org_id']}?site_id={site_id}", method="PUT",
            payload={"name": "managed node renamed", "parent_id": node["org_id"]}, deadline=deadline,
        )
        assert status == 400 and "own parent" in invalid["detail"]

        devices = f"/api/v2/integer/catalog/devices?site_id={site_id}"
        status, created = request(
            event["port"], token, devices, method="POST",
            payload={"name": "managed switch", "kind": "switch", "org_id": station["org_id"],
                     "primary_address": "192.0.2.61", "backup_address": "2001:db8::61"},
            deadline=deadline,
        )
        assert status == 200 and type(created["device_id"]) is int and created["device_id"] > 0
        device_id = created["device_id"]
        detail_path = f"/api/v2/integer/catalog/devices/{device_id}?site_id={site_id}"
        status, before = request(event["port"], token, detail_path, deadline=deadline)
        assert status == 200
        address_ids = [item["address_id"] for item in before["addresses"]["items"]]
        history_path = root / str(site_id) / "history.sqlite3"
        history_before = history_path.read_bytes()
        status, edited = request(
            event["port"], token, detail_path, method="PUT",
            payload={"name": "managed switch renamed", "kind": "switch", "org_id": node["org_id"],
                     "primary_address": "192.0.2.62", "backup_address": "2001:db8::62"},
            deadline=deadline,
        )
        assert status == 200 and edited["device_id"] == device_id
        status, after = request(event["port"], token, detail_path, deadline=deadline)
        assert status == 200 and after["device"]["name"] == "managed switch renamed"
        assert [item["address_id"] for item in after["addresses"]["items"]] == address_ids
        assert [(item["role"], item["address"]) for item in after["addresses"]["items"]] == [
            ("PRIMARY", "192.0.2.62"), ("BACKUP", "2001:db8::62"),
        ]
        assert history_path.read_bytes() == history_before
        with closing(sqlite3.connect(history_path)) as history, history:
            history.execute(
                "INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,?,?,?)",
                (device_id, 1, 1, "inventory"),
            )
        history_before = history_path.read_bytes()
        status, rejected = request(
            event["port"], token, detail_path, method="PUT",
            payload={"name": "must not overwrite", "kind": "switch", "org_id": None,
                     "primary_address": "192.0.2.63", "backup_address": "2001:db8::62"},
            deadline=deadline,
        )
        assert status == 400 and "no collection evidence" in rejected["detail"]
        assert history_path.read_bytes() == history_before

        status, retired = request(
            event["port"], token, detail_path, method="DELETE", deadline=deadline,
        )
        assert status == 200 and retired["retired"] is True
    finally:
        parent.close()
        thread.join(15)
        incoming.close()
    assert not thread.is_alive() and codes == [0]
    assert output.getvalue().splitlines()[-1] == '{"event":"closed"}'

    current = read_approved_catalog_receipt(selection.location, expected_site_id=site_id, expected_site_schema=3)
    prior_ticket = (profile / "product-native-launch-intent.json").read_bytes()
    closed = json.loads((profile / f"product-native-launch-{launch_ids[0]}-closed.proof").read_bytes())
    assert closed["successor_ready_marker_sha256"] == current.ready_marker_sha256
    assert closed["successor_static_snapshot_sha256"] == current.static_snapshot_sha256
    # No fixture overwrites the old ticket. The actual managed child must
    # verify the prior close and rotate to the durable new generation itself.
    token, incoming, parent, thread, output, event, deadline, codes = start_child(launch_ids[1])
    try:
        status, ready = request(event["port"], token, "/api/v2/integer/ready", deadline=deadline)
        assert status == 200 and ready["write_enabled"] is True
        assert ready["launch_id"] == event["launch_id"] and event["launch_id"] not in launch_ids
        assert (profile / f"product-native-launch-{launch_ids[0]}-retired.json").read_bytes() == prior_ticket
        status, persisted = request(
            event["port"], token, f"/api/v2/integer/catalog/devices/{device_id}?site_id={site_id}", deadline=deadline,
        )
        assert status == 200 and persisted["device"]["name"] == "managed switch renamed"
        assert persisted["device"]["retired"] is True
        assert [item["address_id"] for item in persisted["addresses"]["items"]] == address_ids
        assert [(item["role"], item["address"]) for item in persisted["addresses"]["items"]] == [
            ("PRIMARY", "192.0.2.62"), ("BACKUP", "2001:db8::62"),
        ]
        status, organizations = request(
            event["port"], token, f"/api/v2/integer/catalog/organizations?site_id={site_id}", deadline=deadline,
        )
        assert status == 200
        node_row = next(item for item in organizations["items"] if item["org_id"] == node["org_id"])
        assert node_row["name"] == "managed node renamed" and node_row["parent_org_id"] == parent_org["org_id"]
    finally:
        parent.close()
        thread.join(15)
        incoming.close()
    assert not thread.is_alive() and codes == [0]
    assert output.getvalue().splitlines()[-1] == '{"event":"closed"}'

    current = read_approved_catalog_receipt(selection.location, expected_site_id=site_id, expected_site_schema=3)
    (profile / "product-catalog-write-approval.json").unlink()
    stage_launch(current, launch_ids[2])
    token, incoming, parent, thread, output, event, deadline, codes = start_child(launch_ids[2])
    try:
        status, ready = request(event["port"], token, "/api/v2/integer/ready", deadline=deadline)
        assert status == 200 and ready["write_enabled"] is False
        status, denied = request(
            event["port"], token, f"/api/v2/integer/catalog/organizations/{node['org_id']}?site_id={site_id}",
            method="PUT", payload={"name": "must stay unchanged", "parent_id": parent_org["org_id"]}, deadline=deadline,
        )
        # The read-only router has no organization-item mutation endpoint.
        assert status == 404
    finally:
        parent.close()
        thread.join(15)
        incoming.close()
    assert not thread.is_alive() and codes == [0]
    assert output.getvalue().splitlines()[-1] == '{"event":"closed"}'


def _windows_ipv4_table_has_catalog_listener(table: bytes, port: int) -> bool:
    import socket
    import struct

    row_format = struct.Struct("<IIIII")
    if len(table) < 4:
        raise ValueError("invalid Windows TCP table")
    count = struct.unpack_from("<I", table)[0]
    declared_end = 4 + count * row_format.size
    if declared_end > len(table):
        raise ValueError("invalid Windows TCP table length")
    # Allow only bounded zero alignment bytes after the declared row array.
    padding = table[declared_end:]
    if len(padding) >= row_format.size or any(padding):
        raise ValueError("invalid Windows TCP table padding")
    loopback = int.from_bytes(socket.inet_aton("127.0.0.1"), "little")
    listening = False
    for state, local_address, local_port, _, _ in row_format.iter_unpack(table[4:declared_end]):
        if not 1 <= state <= 12:
            raise ValueError("invalid Windows TCP row state")
        if state == 2 and local_address in (0, loopback) and socket.ntohs(local_port & 0xFFFF) == port:
            listening = True
    return listening


def _windows_ipv4_catalog_listener_absent(port: int) -> bool:
    import ctypes
    from ctypes import wintypes

    # GetTcpTable returns the current IPv4 table from IP Helper. Do not
    # interpret an error, missing result, or incomplete table as no listener.
    get_table = ctypes.WinDLL("iphlpapi.dll").GetTcpTable
    get_table.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG), wintypes.BOOL]
    get_table.restype = wintypes.ULONG
    size = wintypes.ULONG()
    first_result = get_table(None, ctypes.byref(size), False)
    if first_result != 122 or not 4 <= size.value <= 32 * 1024 * 1024:
        raise OSError(f"Windows IPv4 TCP table size unconfirmed: {first_result}")
    buffer = ctypes.create_string_buffer(size.value)
    result = get_table(buffer, ctypes.byref(size), False)
    if result != 0 or not 4 <= size.value <= len(buffer):
        raise OSError(f"Windows IPv4 TCP table unavailable: {result}")
    return not _windows_ipv4_table_has_catalog_listener(buffer.raw[:size.value], port)


def _assert_closed_catalog_port(connection, port, *, platform=sys.platform,
                                windows_listener_absent=_windows_ipv4_catalog_listener_absent):
    with closing(connection):
        try:
            # Connection-level only: nothing is sent and no HTTP timeout can
            # satisfy this negative check.
            connection.connect()
        except ConnectionRefusedError:
            return
        except TimeoutError:
            if platform != "win32":
                raise
            assert windows_listener_absent(port), "Windows still reports the owned Catalog port listening"
            return
    pytest.fail("closed Catalog still accepts TCP connections")


def test_post_close_timeout_requires_windows_tcp_table_proof():
    from unittest.mock import Mock

    connection = Mock()
    proof = Mock(return_value=True)
    connection.connect.side_effect = ConnectionRefusedError
    _assert_closed_catalog_port(connection, 514, platform="win32", windows_listener_absent=proof)
    proof.assert_not_called()
    connection.connect.side_effect = TimeoutError
    _assert_closed_catalog_port(connection, 514, platform="win32", windows_listener_absent=proof)
    proof.assert_called_once_with(514)
    proof.return_value = False
    with pytest.raises(AssertionError, match="still reports"):
        _assert_closed_catalog_port(connection, 514, platform="win32", windows_listener_absent=proof)
    proof.side_effect = OSError("OS state unavailable")
    with pytest.raises(OSError, match="unavailable"):
        _assert_closed_catalog_port(connection, 514, platform="win32", windows_listener_absent=proof)
    with pytest.raises(TimeoutError):
        _assert_closed_catalog_port(connection, 514, platform="linux", windows_listener_absent=proof)
    connection.connect.side_effect = None
    with pytest.raises(pytest.fail.Exception, match="still accepts"):
        _assert_closed_catalog_port(connection, 514, platform="win32", windows_listener_absent=proof)
    connection.request.assert_not_called()
    connection.getresponse.assert_not_called()
    assert connection.close.call_count == 6


def test_windows_tcp_table_filters_owned_ipv4_listener_and_rejects_invalid_size():
    import socket
    import struct

    def row(state, address, port):
        ip = int.from_bytes(socket.inet_aton(address), "little")
        return struct.pack("<IIIII", state, ip, socket.htons(port), 0, 0)

    other = row(2, "127.0.0.1", 515) + row(5, "127.0.0.1", 514)
    assert not _windows_ipv4_table_has_catalog_listener(struct.pack("<I", 2) + other, 514)
    for address in ("127.0.0.1", "0.0.0.0"):
        matching = struct.pack("<I", 3) + other + row(2, address, 514)
        assert _windows_ipv4_table_has_catalog_listener(matching, 514)
        assert _windows_ipv4_table_has_catalog_listener(matching + bytes(8), 514)
    assert not _windows_ipv4_table_has_catalog_listener(struct.pack("<I", 2) + other + bytes(8), 514)
    with pytest.raises(ValueError, match="table length"):
        _windows_ipv4_table_has_catalog_listener(struct.pack("<I", 3) + other, 514)
    for trailer in (b"\x00\x01", bytes(20)):
        with pytest.raises(ValueError, match="table padding"):
            _windows_ipv4_table_has_catalog_listener(struct.pack("<I", 2) + other + trailer, 514)
    with pytest.raises(ValueError, match="row state"):
        _windows_ipv4_table_has_catalog_listener(struct.pack("<I", 1) + row(0, "127.0.0.1", 514), 514)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows IPv4 IP Helper contract")
def test_windows_tcp_table_detects_live_ephemeral_loopback_listener():
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        assert _windows_ipv4_catalog_listener_absent(port)
        listener.listen()
        assert not _windows_ipv4_catalog_listener_absent(port)


def test_managed_catalog_child_real_loopback_admission_and_clean_pipe_shutdown(enrolled, monkeypatch):
    from http.client import HTTPConnection
    from io import StringIO
    import os
    from threading import Thread
    from time import monotonic, sleep

    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.storage import v2_persistent_bootstrap as bootstrap
    from netconsole.storage.v2_catalog_operator_receipt import (
        ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
    )
    from netconsole.storage.v2_host_operator_approval import TrustedCatalogHostApprovalSupplier

    site, issue = enrolled
    enrollment = issue()
    original = _snapshot(site.root)
    profile = Path(Path.cwd().anchor) / "synthetic-operator-control" / "NetConsole-V2-Operator"
    selection = ApprovedCatalogSelection(
        TrustedCatalogReceiptLocation(profile, f"{_VOLUME:016x}", "1" * 32), _SITE,
    )

    def read_enrollment(location, *, expected_site_id, expected_site_schema, additive=False):
        assert location.directory == profile
        assert location.volume_id == f"{_VOLUME:016x}" and location.file_id == "1" * 32
        assert expected_site_id == _SITE and expected_site_schema == 3 and not additive
        return ApprovedCatalogReceipt(
            enrollment.root, f"{_VOLUME:016x}", _ROOT_ID, _SITE, 3, "a" * 64,
            enrollment.approved_ready_marker_sha256,
        )

    monkeypatch.setattr(child, "read_approved_catalog_receipt", read_enrollment)
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _directory: selection)
    monkeypatch.setattr(child, "read_fixed_catalog_roster", lambda *_: {})
    monkeypatch.setattr(child, "_mount_fixed_renderer", lambda _app: None)

    @contextmanager
    def operator_runtime(_directory):
        yield

    monkeypatch.setattr(bootstrap, "pin_operator_private_windows_profile", operator_runtime)
    calls = []

    class ApprovedApplication:
        def run(self):
            calls.append("run")
            return 3

        def release_after_confirmed_exit(self):
            calls.append("release")
            return True

    def quick_ping_factory():
        calls.append("factory")
        return ApprovedApplication()
    quick_ping_factory.device_id = _SITE

    class ApprovedSyslog:
        state = SimpleNamespace(value="READY")
        address = tcp_address = udp_address = None
        saved_listener = SyslogListenerConfig()
        saved_revision = syslog_listener_revision(_SITE, saved_listener)
        loss_snapshot = {"capacity_rejections": 0}

        def readback(self):
            return ()

        def stop(self):
            return True

        def reopen(self):
            return ("0.0.0.0", 514)

    def syslog_factory():
        calls.append("syslog_factory")
        return ApprovedSyslog()

    payload = {
        "operator_directory": str(profile), "profile": "persistent-readonly", "schema": 1,
        "session_token": _TOKEN, "launch_id": _LAUNCH,
    }
    supplier = TrustedCatalogHostApprovalSupplier(
        selection, quick_ping_application_factory=quick_ping_factory, syslog_application_factory=syslog_factory,
    )
    output = StringIO()
    codes = []
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd) as incoming, os.fdopen(write_fd, "w") as parent:
        thread = Thread(target=lambda: codes.append(child.serve_from_parent(
            incoming, output, host_approval_supplier=supplier,
        )), daemon=True)
        thread.start()
        try:
            parent.write(json.dumps(payload) + "\n")
            parent.flush()
            deadline = monotonic() + 10
            while "\n" not in output.getvalue() and monotonic() < deadline:
                sleep(0.02)
            event = json.loads(output.getvalue().splitlines()[0])
            assert event["event"] == "listening" and event["site_id"] == str(_SITE)

            def request(path, headers, method="GET"):
                while monotonic() < deadline:
                    connection = HTTPConnection("127.0.0.1", event["port"], timeout=1)
                    try:
                        connection.request(method, path, headers=headers)
                        response = connection.getresponse()
                        return response.status, json.loads(response.read())
                    except ConnectionRefusedError:
                        sleep(0.03)
                    finally:
                        connection.close()
                pytest.fail("owned Catalog listener did not become ready")

            assert request("/api/v2/integer/ready", {})[0] == 401
            status, body = request("/api/v2/integer/ready", _HEADERS)
            assert status == 200 and body["site_id"] == str(_SITE)
            assert body["profile"] == "persistent-readonly" and body["launch_id"] == _LAUNCH
            status, body = request(f"{_PATH}?site_id={_SITE}", _HEADERS)
            assert status == 200 and body["items"][0]["name"] == "SYNTHETIC ENROLLED CATALOG"
            status, body = request(
                f"/api/v2/integer/quick-ping/start?site_id={_SITE}&launch_id={_LAUNCH}", _HEADERS, "POST",
            )
            assert status == 200 and body["facts"] == 3 and calls == ["factory", "run", "release"]
            status, body = request(
                f"/api/v2/integer/syslog/status?site_id={_SITE}&launch_id={_LAUNCH}", _HEADERS,
            )
            assert status == 200 and body["state"] == "READY"
            assert calls == ["factory", "run", "release", "syslog_factory"]
        finally:
            parent.close()  # Parent loss also releases the held scope.
            thread.join(10)
    assert not thread.is_alive() and codes == [0]
    assert output.getvalue().splitlines()[-1] == '{"event":"closed"}'
    assert all(secret not in output.getvalue() for secret in [str(site.root), _TOKEN, _LAUNCH])
    assert _snapshot(site.root) == original
    # Only consult the IPv4 table after the original AF_INET owner has
    # independently emitted CLOSED and exited; this is not a generic check
    # for other host processes or IPv6 port availability.
    _assert_closed_catalog_port(HTTPConnection("127.0.0.1", event["port"], timeout=1), event["port"])


def test_managed_catalog_bad_or_unapproved_input_never_announces_listener(enrolled):
    from io import StringIO

    from netconsole.backend.v2_persistent_catalog_child import serve_from_parent

    site, issue = enrolled
    original = issue()
    payload = {
        "root": str(original.root), "site_id": str(original.site_id), "profile": "persistent-readonly",
        "schema": 1, "marker_sha256": "0" * 64, "session_token": _TOKEN, "launch_id": _LAUNCH,
    }
    for message in [json.dumps(payload), '{"profile":"legacy"}', '{"schema":1,"schema":2}', "x" * 9000]:
        output = StringIO()
        assert serve_from_parent(StringIO(message + "\n"), output) == 1
        assert output.getvalue() == '{"event":"startup-blocked"}\n'


@pytest.mark.parametrize("eventual", [False, True])
def test_managed_child_never_emits_closed_when_product_owner_cannot_drain(enrolled, monkeypatch, eventual):
    import json
    from io import StringIO

    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt

    _, issue = enrolled
    enrollment = issue()
    notices = []

    probes = []
    output = StringIO()

    def probe():
        probes.append("probe")
        assert "listener closed" not in notices
        assert "closed" not in output.getvalue()
        return "pending" if len(probes) < 3 else "closed"

    def wait(delay):
        assert delay >= 0.1
        assert probes and notices == ["stop"]
        assert "closed" not in output.getvalue()

    @contextmanager
    def incomplete_owner(*_args, **_kwargs):
        state = SimpleNamespace(request_quick_ping_shutdown=lambda: notices.append("stop"))
        if eventual:
            state.probe_owned_shutdown = probe
        yield SimpleNamespace(state=state)
        if eventual:
            assert len(probes) == 3
        else:
            raise RuntimeError("synthetic unconfirmed owner")

    monkeypatch.setattr(child, "sleep", wait)

    class FakeSocket:
        def bind(self, address):
            assert address == ("127.0.0.1", 0)

        def getsockname(self):
            return "127.0.0.1", 12345

        def close(self):
            notices.append("listener closed")

    class FakeServer:
        started = should_exit = False

        def run(self, *, sockets):
            assert len(sockets) == 1 and self.should_exit
            self.started = True

    monkeypatch.setattr(child, "socket", SimpleNamespace(
        AF_INET=2, SOCK_STREAM=1, socket=lambda *_: FakeSocket(),
    ))
    monkeypatch.setattr(child, "uvicorn", SimpleNamespace(
        Config=lambda *_a, **_k: None, Server=lambda *_: FakeServer(),
    ))
    monkeypatch.setattr(child, "Thread", lambda *, target, **_kwargs: SimpleNamespace(start=target))
    monkeypatch.setattr(child, "read_approved_catalog_receipt", lambda *_a, **_kwargs: ApprovedCatalogReceipt(
        enrollment.root, f"{_VOLUME:016x}", _ROOT_ID, _SITE, 3, "a" * 64,
        enrollment.approved_ready_marker_sha256,
    ))
    wire = {
        "schema": 1, "profile": "persistent-readonly",
        "control_directory": str(Path.cwd() / "synthetic-control"),
        "control_volume_id": f"{_VOLUME:016x}", "control_file_id": "1" * 32,
        "site_id": str(_SITE), "session_token": _TOKEN, "launch_id": _LAUNCH,
    }
    assert child.serve_from_parent(StringIO(json.dumps(wire) + "\n"), output, app_owner=incomplete_owner) == (
        0 if eventual else 1
    )
    assert notices == ["stop", "listener closed"]
    assert [json.loads(line)["event"] for line in output.getvalue().splitlines()] == [
        "listening", "closed" if eventual else "shutdown-unconfirmed",
    ]


def test_pinned_ready_digest_cannot_override_conflicting_operator_source_identity(enrolled):
    _, issue = enrolled
    original = issue()
    for identity in [(_VOLUME + 1, _ROOT_ID, "a"), (_VOLUME, "f" * 32, "a"), (_VOLUME, _ROOT_ID, "b")]:
        volume, root_id, source_digest = identity
        mismatched = catalog.TrustedV2CatalogEnrollment(
            original.root, _SITE, original.approved_ready_marker_sha256,
            f"{volume:016x}", root_id, source_digest * 64,
        )
        with pytest.raises(ValueError), _open(mismatched):
            pytest.fail("matching READY bytes do not override a mismatched control receipt")


def test_existing_renderer_assets_are_served_same_origin_only_to_authorized_catalog(enrolled, tmp_path, monkeypatch):
    from netconsole.backend import v2_persistent_catalog_child as child

    monkeypatch.setattr(child, "__file__", str(tmp_path / "src/netconsole/backend/v2_persistent_catalog_child.py"))
    dist = tmp_path / "apps/desktop_renderer/dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text('<div id="app"></div>', encoding="utf-8")
    (dist / "assets/device.js").write_text('syntheticExistingBundle()', encoding="utf-8")
    _, issue = enrolled
    with _open(issue()) as app:
        child._mount_fixed_renderer(app)
        with TestClient(app) as client:
            assert client.get("/network/devices").status_code == 401
            assert client.get("/assets/device.js").status_code == 401
            client.cookies.set("netconsole_desktop_session", _TOKEN)
            assert client.get("/network/devices").text == '<div id="app"></div>'
            assert client.get("/assets/device.js").text == 'syntheticExistingBundle()'
            assert client.get("/dashboard").status_code == 404
            assert client.get("/api/device-management/devices").status_code == 404


def test_packaged_renderer_assets_use_the_frozen_backend_resource(enrolled, tmp_path):
    from netconsole.backend import v2_persistent_catalog_child as child

    dist = tmp_path / "frozen" / "netconsole" / "assets" / "desktop_renderer"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text('<div id="packaged-app"></div>', encoding="utf-8")
    (dist / "assets/device.js").write_text('syntheticPackagedBundle()', encoding="utf-8")
    _, issue = enrolled
    with _open(issue()) as app:
        child._mount_fixed_renderer(app, bundled_root=dist)
        with TestClient(app) as client:
            client.cookies.set("netconsole_desktop_session", _TOKEN)
            assert client.get("/network/devices").text == '<div id="packaged-app"></div>'
            assert client.get("/assets/device.js").text == 'syntheticPackagedBundle()'


def _issue_additive(enrolled):
    _, issue = enrolled
    primary = issue()
    site_id = _SITE + 1
    second = initialize_integer_site(primary.root, site_id)
    assert second.register_device("SYNTHETIC SECOND SITE") == 1
    marker = primary.root / str(site_id) / catalog._ADDITIVE_MARKER
    anchor_hash = primary.approved_ready_marker_sha256
    fields = {
        "kind": "netconsole-v2-site-ready", "schema": 1, "profile": "integer-v2", "state": "READY",
        "root_volume_id": f"{_VOLUME:016x}", "root_file_id": _ROOT_ID, "site_id": str(site_id),
        "site_schema": 3, "static_snapshot_sha256": "b" * 64, "primary_ready_marker_sha256": anchor_hash,
    }
    body = json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    marker.write_bytes(body)
    second_enrollment = catalog.TrustedV2CatalogEnrollment(
        primary.root, site_id, hashlib.sha256(body).hexdigest(), f"{_VOLUME:016x}", _ROOT_ID,
        "b" * 64, _SITE, anchor_hash,
    )
    return primary, second_enrollment, marker


def test_additive_catalog_reopens_independent_site_without_mutating_either(enrolled):
    primary, second, _ = _issue_additive(enrolled)
    before = _snapshot(primary.root)
    for selected, rejected, label in (
        (primary, second, "SYNTHETIC ENROLLED CATALOG"),
        (second, primary, "SYNTHETIC SECOND SITE"),
        (primary, second, "SYNTHETIC ENROLLED CATALOG"),
    ):
        with _open(selected) as app, TestClient(app) as client:
            assert client.get(_PATH, params={"site_id": str(rejected.site_id)}, headers=_HEADERS).status_code == 409
            result = client.get(_PATH + "/1", params={"site_id": str(selected.site_id)}, headers=_HEADERS).json()
            assert result["site_id"] == str(selected.site_id)
            assert result["device"]["device_id"] == 1 and result["device"]["name"] == label
    assert _snapshot(primary.root) == before


@pytest.mark.parametrize("what", ["missing", "foreign-anchor", "foreign-site", "incomplete", "changed-primary"])
def test_additive_catalog_rejects_unproven_receipt_before_any_catalog(enrolled, what):
    from dataclasses import replace

    primary, selected, marker = _issue_additive(enrolled)
    if what == "missing":
        marker.unlink()
    elif what == "changed-primary":
        raw = primary.root / catalog._MARKER
        raw.write_bytes(raw.read_bytes() + b" ")
    else:
        bad = json.loads(marker.read_bytes())
        if what == "foreign-anchor":
            bad["primary_ready_marker_sha256"] = "c" * 64
        if what == "foreign-site":
            bad["site_id"] = str(primary.site_id)
        if what == "incomplete":
            bad["state"] = "INCOMPLETE"
        raw = json.dumps(bad, sort_keys=True, separators=(",", ":")).encode()
        marker.write_bytes(raw)
        selected = replace(selected, approved_ready_marker_sha256=hashlib.sha256(raw).hexdigest())
    with pytest.raises((ValueError, FileNotFoundError)):
        with _open(selected):
            pytest.fail("unapproved site reached Catalog")


def test_fixed_roster_opens_separate_authenticated_native_style_listeners(enrolled, monkeypatch):
    from http.client import HTTPConnection
    from io import StringIO
    import os
    from threading import Thread
    from time import monotonic, sleep

    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt

    first, second, _ = _issue_additive(enrolled)
    before = _snapshot(first.root)
    operator = Path(Path.cwd().anchor) / "synthetic-appdata" / "NetConsole-V2-Operator"
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _: SimpleNamespace(
        location=first.site_id, site_id=first.site_id, additive=False,
    ))
    monkeypatch.setattr(child, "read_fixed_catalog_roster", lambda *_: {second.site_id: second.site_id})
    monkeypatch.setattr(child, "_mount_fixed_renderer", lambda _: None)

    def enrollment(location, *, expected_site_id, expected_site_schema, additive=False):
        assert location == expected_site_id and expected_site_schema == 3
        value = second if additive else first
        return ApprovedCatalogReceipt(
            value.root, f"{_VOLUME:016x}", _ROOT_ID, value.site_id, 3,
            value.approved_snapshot_sha256 or "a" * 64, value.approved_ready_marker_sha256,
            value.primary_site_id, value.approved_primary_marker_sha256,
        )

    monkeypatch.setattr(child, "read_approved_catalog_receipt", enrollment)

    @contextmanager
    def runtime(directory):
        assert directory == operator / "catalog-runtime"
        yield

    monkeypatch.setattr(bootstrap, "pin_operator_private_windows_profile", runtime)

    args = {"operator_directory": str(operator), "profile": "persistent-readonly", "schema": 1}
    denied = StringIO()
    result = child.serve_from_parent(StringIO(json.dumps({
        **args, "requested_site_id": 1, "session_token": _TOKEN, "launch_id": _LAUNCH,
    }) + "\n"), denied)
    assert result != 0 and "listening" not in denied.getvalue()

    prior_token = None
    for index, (selected, label) in enumerate([
        (first, "SYNTHETIC ENROLLED CATALOG"),
        (second, "SYNTHETIC SECOND SITE"),
        (first, "SYNTHETIC ENROLLED CATALOG"),
    ], start=1):
        token = f"{_TOKEN}-{index}"
        launch = str(index) * 32
        payload = {**args, "session_token": token, "launch_id": launch}
        if index > 1:
            payload["requested_site_id"] = str(selected.site_id)
        output, codes = StringIO(), []
        read_fd, write_fd = os.pipe()
        with os.fdopen(read_fd) as incoming, os.fdopen(write_fd, "w") as parent:
            thread = Thread(target=lambda: codes.append(child.serve_from_parent(incoming, output)), daemon=True)
            thread.start()
            try:
                parent.write(json.dumps(payload) + "\n")
                parent.flush()
                deadline = monotonic() + 8
                while "\n" not in output.getvalue() and monotonic() < deadline:
                    sleep(0.02)
                event = json.loads(output.getvalue().splitlines()[0])
                assert event["event"] == "listening" and event["site_id"] == str(selected.site_id)
                assert event["site_choices"] == [str(first.site_id), str(second.site_id)]
                port = event["port"]

                def get(path, key):
                    while monotonic() < deadline:
                        connection = HTTPConnection("127.0.0.1", port, timeout=1)
                        try:
                            connection.request("GET", path, headers={"x-netconsole-session": key})
                            response = connection.getresponse()
                            return response.status, json.loads(response.read())
                        except ConnectionRefusedError:
                            sleep(0.02)
                        finally:
                            connection.close()
                    pytest.fail("owned selected Catalog did not become ready")

                path = "/api/v2/integer/ready"
                assert get(path, token)[1]["launch_id"] == launch
                if prior_token:
                    assert get(path, prior_token)[0] == 401
                code, body = get(f"{_PATH}/1?site_id={selected.site_id}", token)
                assert code == 200 and body["device"]["device_id"] == 1 and body["device"]["name"] == label
                other = second.site_id if selected.site_id == first.site_id else first.site_id
                assert get(f"{_PATH}/1?site_id={other}", token)[0] == 409
            finally:
                parent.close()
                thread.join(10)
        assert not thread.is_alive() and codes == [0]
        _assert_closed_catalog_port(HTTPConnection("127.0.0.1", port, timeout=1), port)
        prior_token = token
    assert _snapshot(first.root) == before


def test_persistent_catalog_search_filters_before_keyset_and_does_not_change_static(enrolled):
    site, issue = enrolled
    first = site.register_device("Switch % exact")
    second = site.register_device("switch % 后续")
    site.register_device("switch ordinary")
    enrollment = issue()
    before = _snapshot(site.root)
    with _open(enrollment) as app, TestClient(app) as client:
        query = {"site_id": str(_SITE), "limit": 1, "name": "SWITCH %"}
        assert client.get(_PATH, params=query).status_code == 401
        response = client.get(_PATH, headers=_HEADERS, params=query)
        page = response.json()
        assert response.headers["cache-control"] == "no-store"
        assert page["items"][0]["device_id"] == str(first) and page["next_cursor"] == str(first)
        page = client.get(_PATH, headers=_HEADERS, params={**query, "after_id": str(first)}).json()
        assert [row["device_id"] for row in page["items"]] == [str(second)] and not page["has_more"]
        high = client.get(_PATH, headers=_HEADERS, params={"site_id": str(_SITE), "device_id": str(_SITE)}).json()
        assert [r["device_id"] for r in high["items"]] == [str(_SITE)]
        empty = client.get(_PATH, headers=_HEADERS, params={**query, "name": "%'"}).json()
        assert empty["items"] == []
        for invalid in [{"device_id": "01"}, {"device_id": "9223372036854775808"},
                        {"device_id": str(first), "name": "switch"}, {"name": ""}]:
            assert client.get(_PATH, params={"site_id": str(_SITE), **invalid}, headers=_HEADERS).status_code == 400
        assert client.get(_PATH, params={**query, "site_id": "2"}, headers=_HEADERS).status_code == 409
    assert _snapshot(site.root) == before


def test_unattended_product_empty_scope_and_no_lazy_owner_construction(enrolled):
    _, issue = enrolled
    q = {"site_id": str(_SITE), "launch_id": _LAUNCH}
    path = "/api/v2/integer/unattended"
    calls = []
    def factory():
        calls.append("factory")
        raise AssertionError("aggregate must never create a collector")
    with _open(issue()) as app, TestClient(app) as client:
        assert client.get(f"{path}/status", params=q, headers=_HEADERS).json()["state"] == "EMPTY"
    with _open(issue(), quick_ping_application_factory=factory, syslog_application_factory=factory) as app, TestClient(app) as client:
        assert client.get(f"{path}/status", params=q).status_code == 401
        assert client.post(f"{path}/stop", params={**q, "launch_id": "0" * 32}, headers=_HEADERS).status_code == 409
        assert client.post(f"{path}/stop", params={**q, "target": "192.0.2.1"}, headers=_HEADERS).status_code == 400
        assert client.post(f"{path}/stop", params=q, headers=_HEADERS, json={}).status_code == 400
        status = client.get(f"{path}/status", params=q, headers=_HEADERS).json()
        assert status["state"] == "OPEN" and status["aggregate_start_available"] is False
        assert status["owners"]["quick_ping"]["state"] == "NOT_STARTED"
        assert status["owners"]["heartbeat"]["state"] == "NOT_CONFIGURED"
        assert client.post(f"{path}/start", params=q, headers=_HEADERS).status_code == 404
        stopped = client.post(f"{path}/stop", params=q, headers=_HEADERS)
        assert stopped.status_code == 200
        assert stopped.json()["state"] == "DRAINED" and stopped.json()["terminal_for_launch"] is True
        assert client.post("/api/v2/integer/quick-ping/start", params=q, headers=_HEADERS).status_code == 503
        assert app.state.probe_owned_shutdown() == "closed"
    assert calls == []


def test_unattended_product_retains_pending_quick_ping_and_drains_actual_owner(enrolled):
    _, issue = enrolled
    q = {"site_id": str(_SITE), "launch_id": _LAUNCH}
    path = "/api/v2/integer/unattended"
    confirmed = False
    attempts = []
    class Owner:
        device_id = _SITE
        def run(self):
            raise RuntimeError("synthetic run failure")
        def release_after_confirmed_exit(self):
            attempts.append(confirmed)
            return confirmed
    with _open(issue(), quick_ping_application_factory=Owner) as app, TestClient(app) as client:
        assert client.post("/api/v2/integer/quick-ping/start", params=q, headers=_HEADERS).status_code == 503
        assert client.get(f"{path}/status", params=q, headers=_HEADERS).json()["owners"]["quick_ping"]["state"] == "OWNED"
        pending = client.post(f"{path}/stop", params=q, headers=_HEADERS)
        assert pending.status_code == 202
        assert pending.json()["state"] == "DRAIN_PENDING"
        assert pending.json()["owners"]["quick_ping"]["drain"] == "UNCONFIRMED"
        assert attempts == [False, False]
        assert client.get(f"{path}/status", params=q, headers=_HEADERS).json()["state"] == "DRAIN_PENDING"
        assert attempts == [False, False]  # GET never polls native resources
        confirmed = True
        drained = client.post(f"{path}/stop", params=q, headers=_HEADERS)
        assert drained.status_code == 200 and drained.json()["state"] == "DRAINED"
        assert drained.json()["owners"]["quick_ping"]["drain"] == "DRAINED"
        assert app.state.probe_owned_shutdown() == "closed"
    assert attempts == [False, False, True]


def test_mature_inventory_organization_address_and_type_filter_before_paging(enrolled):
    site, issue = enrolled
    line = site.register_organization("Inventory line", "line")
    station = site.register_organization("Station", "station", line)
    depot = site.register_organization("Depot", "depot")
    first = site.register_device("Switch A", kind="switch", org_id=station)
    wrong = site.register_device("Switch outside", kind="switch", org_id=depot)
    second = site.register_device("Switch B", kind="switch", org_id=line)
    loose = site.register_device("Loose device")
    fit_ap = site.register_device("Trackside AP", kind="fit_ap", org_id=station)
    site.register_management_address(first, "PRIMARY", "192.0.2.1")
    site.register_management_address(first, "BACKUP", "198.51.100.8")
    site.register_management_address(wrong, "BACKUP", "198.51.100.8")
    site.register_management_address(second, "PRIMARY", "198.51.100.9")
    enrollment = issue()
    before = _snapshot(site.root)
    with _open(enrollment) as app, TestClient(app) as client:
        query = {"site_id": str(_SITE), "inventory": "true", "org_id": str(line), "search": "198.51.100", "limit": 1}
        assert client.get(_PATH, params=query).status_code == 401
        page = client.get(_PATH, params=query, headers=_HEADERS).json()
        assert page["items"] == [{"device_id": str(first), "name": "Switch A", "kind": "switch",
                                  "org_id": station, "retired": False,
                                      "primary_address": "192.0.2.1", "backup_address": "198.51.100.8",
                                      "engineering_attributes": {"project_phase": "unspecified", "debugging_status": "unspecified",
                                          "work_scope_status": "included", "work_scope_reason": None, "updated_at_ns": None}}]
        assert page["has_more"] and page["next_cursor"] == str(first)
        page = client.get(_PATH, params=query | {"after_id": str(first)}, headers=_HEADERS).json()
        assert page["items"][0]["device_id"] == str(second) and not page["has_more"]
        scope = {"site_id": str(_SITE), "inventory": "true", "search": "Loose", "unassigned": "true"}
        assert client.get(_PATH, params=scope, headers=_HEADERS).json()["items"][0]["device_id"] == str(loose)
        ordinary = client.get(_PATH, params={"site_id": str(_SITE), "inventory": "true"}, headers=_HEADERS).json()
        assert all(row["device_id"] != str(fit_ap) and row["kind"] != "fit_ap" for row in ordinary["items"])
        assert client.get(_PATH, params=query | {"kind": "ac"}, headers=_HEADERS).json()["items"] == []
        for invalid in [{"org_id": "01"}, {"kind": "bad"}, {"kind": "fit_ap"}, {"unassigned": "true"}, {"search": ""}]:
            assert client.get(_PATH, params=query | invalid, headers=_HEADERS).status_code == 400
        assert client.get(_PATH, params=query | {"site_id": "2"}, headers=_HEADERS).status_code == 409
    assert _snapshot(site.root) == before



def test_mature_inventory_detail_reports_named_ac_fit_ap_and_independent_relation_pages(enrolled):
    site, issue = enrolled
    ac = site.register_device("Controller", kind="ac")
    ap1 = site.register_device("AP A", kind="fit_ap")
    ap2 = site.register_device("AP B", kind="fit_ap")
    site.enroll_fit_ap(ap1, ac)
    site.enroll_fit_ap(ap2, ac)
    enrollment = issue()
    before = _snapshot(site.root)
    query = {"site_id": str(_SITE), "inventory": "true", "limit": 1}
    with _open(enrollment) as app, TestClient(app) as client:
        first = client.get(f"{_PATH}/{ac}", params=query, headers=_HEADERS).json()
        assert first["fit_aps"]["items"][0]["name"] == "AP A" and first["fit_aps"]["has_more"]
        second = client.get(f"{_PATH}/{ac}", params=query | {"after_fit_ap_id": str(ap1)}, headers=_HEADERS).json()
        assert second["fit_aps"]["items"][0]["name"] == "AP B" and not second["fit_aps"]["has_more"]
        detail = client.get(f"{_PATH}/{ap1}", params=query, headers=_HEADERS).json()
        assert detail["controller_name"] == "Controller" and str(detail["controller_id"]) == str(ac)
        ordinary = client.get(f"{_PATH}/{ap1}", params={"site_id": str(_SITE)}, headers=_HEADERS).json()
        assert "fit_aps" not in ordinary and "controller_name" not in ordinary
    assert _snapshot(site.root) == before


def test_ac_fit_ap_exact_organization_filter_counts_before_cursor_and_has_no_online_inference(enrolled):
    site, issue = enrolled
    line_a = site.register_organization("Line A", "line")
    line_b = site.register_organization("Line B", "line")
    org_a = site.register_organization("Same station", "station", parent_id=line_a)
    org_b = site.register_organization("Same station", "station", parent_id=line_b)
    ac = site.register_device("AC A", kind="ac")
    other_ac = site.register_device("AC B", kind="ac")
    ap_a = site.register_device("AP A1", kind="fit_ap", org_id=org_a)
    ap_b = site.register_device("AP B1", kind="fit_ap", org_id=org_b)
    ap_retired = site.register_device("AP A2", kind="fit_ap", org_id=org_a)
    unassigned = site.register_device("AP Unknown", kind="fit_ap")
    outside = site.register_device("AP Other AC", kind="fit_ap", org_id=org_a)
    for ap in (ap_a, ap_b, ap_retired, unassigned):
        site.enroll_fit_ap(ap, ac)
    site.enroll_fit_ap(outside, other_ac)
    segment = site.register_rail_segment(org_a, org_b, "up")
    site.assign_fit_ap_segment(ap_a, segment)
    site.register_management_address(ap_a, "PRIMARY", "192.0.2.10")
    site.register_management_address(ap_a, "BACKUP", "192.0.2.20")
    site.register_management_address(ap_retired, "BACKUP", "192.0.2.25")
    site.retire_device(ap_retired)
    enrollment = issue()
    before = _snapshot(site.root)
    query = {"site_id": str(_SITE), "inventory": "true", "limit": 1, "fit_ap_org_id": str(org_a)}
    path = f"{_PATH}/{ac}"
    with _open(enrollment) as app, TestClient(app) as client:
        first = client.get(path, params=query, headers=_HEADERS).json()
        assert str(first["fit_aps"]["items"][0]["device_id"]) == str(ap_a)
        assert first["fit_aps"]["has_more"]
        assert first["fit_aps"]["items"][0]["primary_address"] == "192.0.2.10"
        assert first["fit_aps"]["items"][0]["backup_address"] == "192.0.2.20"
        summary = {"total": 2, "retired": 1, "unassigned": 0, "segment_unrecorded": 1}
        assert first["fit_ap_summary"] == summary
        second = client.get(path, params=query | {"after_fit_ap_id": str(ap_a)}, headers=_HEADERS).json()
        assert str(second["fit_aps"]["items"][0]["device_id"]) == str(ap_retired)
        assert second["fit_aps"]["items"][0]["primary_address"] is None
        assert second["fit_aps"]["items"][0]["backup_address"] == "192.0.2.25"
        assert not second["fit_aps"]["has_more"] and second["fit_ap_summary"] == summary
        narrowed = client.get(path, params=query | {"fit_ap_search": "192.0.2.25"}, headers=_HEADERS).json()
        assert narrowed["fit_ap_summary"]["total"] == narrowed["fit_ap_summary"]["retired"] == 1
        same_name = client.get(path, params=query | {"fit_ap_org_id": str(org_b)}, headers=_HEADERS).json()
        assert str(same_name["fit_aps"]["items"][0]["device_id"]) == str(ap_b) and same_name["fit_ap_summary"]["total"] == 1
        ungrouped = client.get(path, params={"site_id": str(_SITE), "inventory": "true", "fit_ap_unassigned": "true"}, headers=_HEADERS).json()
        assert str(ungrouped["fit_aps"]["items"][0]["device_id"]) == str(unassigned)
        assert ungrouped["fit_ap_summary"] == {"total": 1, "retired": 0, "unassigned": 1, "segment_unrecorded": 1}
        missing = client.get(path, params=query | {"fit_ap_search": "no match"}, headers=_HEADERS).json()
        assert missing["fit_aps"]["items"] == [] and missing["fit_ap_summary"]["total"] == 0
        for invalid in ({"fit_ap_org_id": "01"}, {"fit_ap_unassigned": "true"}, {"fit_ap_search": ""}, {"inventory": "false"}):
            assert client.get(path, params=query | invalid, headers=_HEADERS).status_code == 400
        assert client.get(path, params=query | {"site_id": "2"}, headers=_HEADERS).status_code == 409
    assert _snapshot(site.root) == before


def test_native_device_archive_csv_exports_exact_filtered_scope_without_credentials(enrolled):
    import csv
    from io import StringIO

    site, issue = enrolled
    line = site.register_organization("Archive line", "line")
    site.register_site_profile("真实局点", line)
    station = site.register_organization("Station", "station", line)
    depot = site.register_organization("Outside", "depot")
    first = site.register_device("=unsafe", kind="switch", org_id=station)
    from netconsole.repositories.v2_persistent_device_engineering import (
        write_device_engineering,
    )
    write_device_engineering(site, first, fields={"project_phase": "phase_2", "debugging_status": "included",
        "work_scope_status": "excluded", "work_scope_reason": "=reason, with \"quotes\""}, expected_updated_at_ns=None)
    wrong = site.register_device("Switch outside", kind="switch", org_id=depot)
    second = site.register_device("Switch B", kind="switch", org_id=line)
    site.register_management_address(first, "BACKUP", "198.51.100.8")
    site.register_management_address(wrong, "BACKUP", "198.51.100.8")
    site.register_management_address(second, "PRIMARY", "198.51.100.9")
    enrollment = issue()
    before = _snapshot(site.root)
    path = "/api/v2/integer/catalog/device-archive/export"
    query = {"site_id": str(_SITE), "requested_launch_id": _LAUNCH, "org_id": str(line),
             "search": "198.51.100", "kind": "switch"}
    with _open(enrollment) as app, TestClient(app) as client:
        assert client.get(path, params=query).status_code == 401
        response = client.get(path, params=query, headers=_HEADERS)
        assert response.status_code == 200
        assert response.headers["content-length"] == str(len(response.content))
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["content-disposition"].endswith('device-archive.csv"')
        assert list(csv.reader(StringIO(response.content.decode("utf-8-sig")))) == [
            ["局点", "设备名称", "设备类型", "组织归属", "管理 IP", "备用地址", "资源状态", "厂商", "型号", "序列号", "资料来源", "确认时间 UTC", "建设阶段", "参与调试", "参与收集", "当前工作状态说明"],
            ["真实局点", "'=unsafe", "交换机", "Station", "", "198.51.100.8", "在库", "", "", "", "", "", "二期", "是", "否", "'=reason, with \"quotes\""],
            ["真实局点", "Switch B", "交换机", "Archive line", "198.51.100.9", "", "在库", "", "", "", "", "", "未设置", "未设置", "是", ""],
        ]
        for invalid, status in (({"site_id": "2"}, 409), ({"requested_launch_id": "b"*32}, 409),
                                ({"unassigned": "true"}, 400), ({"org_id": "01"}, 400),
                                ({"kind": "all"}, 400), ({"search": " "}, 400)):
            assert client.get(path, params=query | invalid, headers=_HEADERS).status_code == status
        selected = {"site_id": str(_SITE), "requested_launch_id": _LAUNCH,
                    "mode": "selected", "selected_ids": f"{wrong},{first}"}
        selected_response = client.get(path, params=selected, headers=_HEADERS)
        assert selected_response.status_code == 200, selected_response.text
        exported = list(csv.reader(StringIO(selected_response.content.decode("utf-8-sig"))))
        assert {row[1] for row in exported[1:]} == {"'=unsafe", "Switch outside"}
        assert {row[1]: row[-1] for row in exported[1:]} == {"'=unsafe": "'=reason, with \"quotes\"", "Switch outside": ""}
        assert len(exported) == 3
        large_response = client.get(path, params=selected | {"selected_ids": str(_SITE)}, headers=_HEADERS)
        assert large_response.status_code == 200
        assert [row[1] for row in list(csv.reader(StringIO(large_response.content.decode("utf-8-sig"))))[1:]] == ["large device"]
        assert client.get(path, params=selected).status_code == 401
        assert client.get(path, params={"site_id": str(_SITE), "requested_launch_id": _LAUNCH, "mode": "selected"}, headers=_HEADERS).status_code == 400
        for invalid in ({"selected_ids": f"{first},{first}"}, {"selected_ids": f"0{first}"},
                        {"selected_ids": ""}, {"selected_ids": "0"}, {"selected_ids": "9223372036854775808"},
                        {"selected_ids": ",".join(str(n) for n in range(1, 102))},
                        {"kind": "switch"}, {"search": "x"}, {"org_id": str(line)},
                        {"unassigned": "false"}, {"mode": "all"}, {"unknown": "x"}):
            assert client.get(path, params=selected | invalid, headers=_HEADERS).status_code == 400
        assert client.get(path, params=selected | {"selected_ids": f"{first},9223372036854775807"}, headers=_HEADERS).status_code == 409
        assert client.get(path, params=selected | {"site_id": "2"}, headers=_HEADERS).status_code == 409
        assert client.get(path, params=selected | {"requested_launch_id": "b"*32}, headers=_HEADERS).status_code == 409
        assert client.get(path, params=list(selected.items()) + [("mode", "selected")], headers=_HEADERS).status_code == 400
    assert _snapshot(site.root) == before


def test_native_device_archive_xlsx_exports_exact_filtered_scope_as_literal_cells(enrolled):
    from io import BytesIO
    from openpyxl import load_workbook

    site, issue = enrolled
    line = site.register_organization("Archive line", "line")
    site.register_site_profile("真实局点", line)
    station = site.register_organization("Station", "station", line)
    first = site.register_device("=unsafe", kind="switch", org_id=station)
    from netconsole.repositories.v2_persistent_device_engineering import (
        write_device_engineering,
    )
    write_device_engineering(site, first, fields={"project_phase": "phase_3", "debugging_status": "excluded",
        "work_scope_status": "included", "work_scope_reason": "=literal explanation"}, expected_updated_at_ns=None)
    site.register_management_address(first, "BACKUP", "198.51.100.8")
    site.register_device("Outside", kind="switch")
    enrollment = issue()
    before = _snapshot(site.root)
    query = {"site_id": str(_SITE), "requested_launch_id": _LAUNCH, "search": "198.51.100", "format": "xlsx"}
    with _open(enrollment) as app, TestClient(app) as client:
        response = client.get("/api/v2/integer/catalog/device-archive/export", params=query, headers=_HEADERS)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        assert response.headers["content-disposition"].endswith('device-archive.xlsx"')
        assert response.headers["content-length"] == str(len(response.content))
        book = load_workbook(BytesIO(response.content), read_only=True, data_only=False)
        sheet = book["设备档案"]
        rows = list(sheet.iter_rows(values_only=False))
        assert [cell.value for cell in rows[0]] == ["局点", "设备名称", "设备类型", "组织归属", "管理 IP", "备用地址", "资源状态", "厂商", "型号", "序列号", "资料来源", "确认时间 UTC", "建设阶段", "参与调试", "参与收集", "当前工作状态说明"]
        assert [cell.value for cell in rows[1]][:6] == ["真实局点", "=unsafe", "交换机", "Station", None, "198.51.100.8"]
        assert rows[1][1].data_type == "s"
        assert [cell.value for cell in rows[1]][12:] == ["三期", "否", "是", "=literal explanation"]
        assert rows[1][-1].data_type == "s"
        assert len(rows) == 2
        assert client.get("/api/v2/integer/catalog/device-archive/export", params=query | {"format": "ods"}, headers=_HEADERS).status_code == 400
        selected = {"site_id": str(_SITE), "requested_launch_id": _LAUNCH, "mode": "selected", "selected_ids": str(first), "format": "xlsx"}
        selected_book = load_workbook(BytesIO(client.get("/api/v2/integer/catalog/device-archive/export", params=selected, headers=_HEADERS).content), read_only=True)
        selected_row = list(selected_book["设备档案"].values)[1]
        assert selected_row[1] == "=unsafe" and selected_row[-1] == "=literal explanation"
    assert _snapshot(site.root) == before


def test_metadata_edit_preserves_repeated_role_addresses_and_rejects_scalar_correction(enrolled):
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog
    from netconsole.repositories.v2_integer_foundation import DeviceEditConflict, PersistentIntegerSite

    site, _ = enrolled
    site = PersistentIntegerSite(site.root, _SITE)
    device_id = site.save_device(
        "Synthetic multiple addresses", kind="switch",
        primary_address="192.0.2.1", backup_address="192.0.2.1",
    )
    site.register_management_address(device_id, "PRIMARY", "2001:db8::4")
    site.register_management_address(device_id, "BACKUP", "198.51.100.6")
    before = IntegerCatalog(site).get_device(device_id).addresses
    other_databases = {name: (site.directory / f"{name}.sqlite3").read_bytes()
                       for name in ("dynamic", "tasks", "history")}
    site.save_device(
        "Synthetic renamed", kind="switch", device_id=device_id,
        expected_metadata=("Synthetic multiple addresses", "switch", None),
    )
    cold = PersistentIntegerSite(site.root, _SITE)
    assert IntegerCatalog(cold).get_device(device_id).addresses == before
    static = (site.directory / "static.sqlite3").read_bytes()
    with pytest.raises(DeviceEditConflict, match="roles changed"):
        cold.save_device(
            "Must not overwrite", kind="switch", device_id=device_id,
            primary_address="192.0.2.2", backup_address="192.0.2.1",
            expected_metadata=("Synthetic renamed", "switch", None),
            expected_addresses=("192.0.2.1", "192.0.2.1"),
        )
    assert (site.directory / "static.sqlite3").read_bytes() == static
    assert IntegerCatalog(PersistentIntegerSite(site.root, _SITE)).get_device(device_id).addresses == before
    assert {name: (site.directory / f"{name}.sqlite3").read_bytes()
            for name in other_databases} == other_databases


def test_native_archive_csv_preserves_every_management_address_in_role_order(enrolled):
    import csv
    from io import StringIO

    site, issue = enrolled
    line = site.register_organization('Address line', 'line')
    site.register_site_profile('Synthetic site', line)
    device = site.register_device('=unsafe', kind='ac', org_id=line)
    expected = {'PRIMARY': ['192.0.2.9', '2001:db8::1', '192.0.2.2'],
                'BACKUP': ['192.0.2.9', '2001:db8::2']}
    for role, addresses in expected.items():
        for address in addresses:
            site.register_management_address(device, role, address)
    with closing(site._open('static')) as db:
        assert db.execute("SELECT 1 FROM sqlite_schema WHERE name='device_engineering_reasons'").fetchone() is None
    enrollment = issue()
    before = _snapshot(site.root)
    with _open(enrollment) as app, TestClient(app) as client:
        response = client.get('/api/v2/integer/catalog/device-archive/export', headers=_HEADERS,
                              params={'site_id': str(_SITE), 'requested_launch_id': _LAUNCH, 'search': '2001:db8::1'})
        assert response.status_code == 200, response.text
        rows = list(csv.reader(StringIO(response.content.decode('utf-8-sig'))))
        assert len(rows) == 2 and all(len(row) == 16 for row in rows)
        assert rows[1][1] == "'=unsafe"
        assert rows[1][4].splitlines() == expected['PRIMARY']
        assert rows[1][5].splitlines() == expected['BACKUP']
        assert rows[0][-1] == '当前工作状态说明' and rows[1][-1] == ''
        assert response.headers['content-length'] == str(len(response.content))
    assert _snapshot(site.root) == before


def test_native_archive_csv_preserves_size_limit_without_partial_download(enrolled, monkeypatch):
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog

    _, issue = enrolled
    # Check the response cap without allocating hundreds of thousands of database rows.
    row = (1, 'Large address list', 'ac', None, False, '192.0.2.1\n' * (2 * 1024 * 1024),
           None, None, None, None, None, None, None, None, 'unspecified', 'unspecified', 'included', None)
    monkeypatch.setattr(IntegerCatalog, 'export_archive_inventory', lambda self, **filters: [row])
    with _open(issue()) as app, TestClient(app) as client:
        response = client.get('/api/v2/integer/catalog/device-archive/export', headers=_HEADERS,
                              params={'site_id': str(_SITE), 'requested_launch_id': _LAUNCH})
        assert response.status_code == 413 and 'content-disposition' not in response.headers
        assert response.headers['cache-control'] == 'no-store'


def test_native_archive_csv_rejects_excess_scope_without_partial_download(enrolled):
    site, issue = enrolled
    with closing(site._open("static", writable=True)) as db, db:
        db.executemany("INSERT INTO devices(name,kind) VALUES(?, 'other')",
                       ((f"bulk device {n}",) for n in range(5001)))
    with _open(issue()) as app, TestClient(app) as client:
        path = "/api/v2/integer/catalog/device-archive/export"
        query = {"site_id": str(_SITE), "requested_launch_id": _LAUNCH}
        result = client.get(path, params=query, headers=_HEADERS)
        assert result.status_code == 413 and "content-disposition" not in result.headers
        narrowed = client.get(path, params=query | {"search": "bulk device 5000"}, headers=_HEADERS)
        assert narrowed.status_code == 200
        assert "bulk device 5000" in narrowed.content.decode("utf-8-sig")


def test_native_fit_ap_workbook_exact_inventory_filter_selection_no_inferred_fields(enrolled):
    from io import BytesIO
    from openpyxl import load_workbook
    site,issue=enrolled
    line=site.register_organization("Test line","line")
    site.register_site_profile("Test site",line)
    org=site.register_organization("Test station","station",parent_id=line)
    ac=site.register_device("AC A",kind="ac")
    other_ac=site.register_device("AC B",kind="ac")
    ap1=site.register_device("=literal",kind="fit_ap",org_id=org)
    ap2=site.register_device("Second AP",kind="fit_ap")
    outside=site.register_device("Other AC AP",kind="fit_ap",org_id=org)
    site.enroll_fit_ap(ap1,ac);site.enroll_fit_ap(ap2,ac);site.enroll_fit_ap(outside,other_ac)
    site.register_management_address(ap1,"PRIMARY","192.0.2.1")
    site.register_management_address(ap2,"BACKUP","192.0.2.2")
    enrollment=issue();before=_snapshot(site.root)
    path="/api/v2/integer/catalog/fit-ap-inventory/export"
    query={"site_id":str(_SITE),"requested_launch_id":_LAUNCH,"ac_id":str(ac),"mode":"filtered","org_id":str(org)}
    with _open(enrollment) as app,TestClient(app) as client:
        assert client.get(path,params=query).status_code==401
        def workbook(params):
            response=client.get(path,params=params,headers=_HEADERS)
            assert response.status_code==200,response.text[:100]
            assert int(response.headers["content-length"])==len(response.content)
            assert response.headers["cache-control"]=="no-store"
            return load_workbook(BytesIO(response.content),read_only=True)
        book=workbook(query)
        rows=list(book["AP资源清单"].iter_rows())
        assert len(rows)==2 and rows[1][2].value=="=literal" and rows[1][2].data_type=="s"
        assert rows[1][3].value=="192.0.2.1" and rows[1][4].value is None and all(cell.value is None for cell in rows[1][7:])
        book.close()
        base={key:value for key,value in query.items() if key!="org_id"}
        book=workbook(base|{"mode":"all"})
        assert [row[2] for row in list(book["AP资源清单"].values)[1:]]==["=literal","Second AP"]
        book.close()
        book=workbook(base|{"mode":"selected","selected_ids":str(ap2)})
        assert list(book["AP资源清单"].values)[1][2:5]==("Second AP",None,"192.0.2.2")
        book.close()
        assert client.get(path,params=base|{"mode":"selected","selected_ids":str(outside)},headers=_HEADERS).status_code==409
        assert client.get(path,params=query|{"mode":"all"},headers=_HEADERS).status_code==400
        assert client.get(path,params=query|{"requested_launch_id":"b"*32},headers=_HEADERS).status_code==409
    assert _snapshot(site.root)==before
