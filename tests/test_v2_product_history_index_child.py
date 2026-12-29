"""Managed product child over real loopback HTTP, using only isolated synthetic DATA."""

from contextlib import contextmanager, nullcontext
import http.client
import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

from netconsole.application.rail_transit import v2_persistent_heartbeat as native
from netconsole.application.rail_transit import v2_persistent_history_index as native_index
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_persistent_catalog_child as managed
from netconsole.backend import v2_persistent_product_child as product
from netconsole.backend import v2_product_history_index_approval as grants
from netconsole.backend import v2_product_launch_rotation as rotation
from netconsole.storage import v2_host_operator_approval as approval_storage
from netconsole.backend.v2_product_host_approval import ProductCollectorApprovalProvider
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.storage import v2_persistent_bootstrap as storage
from test_v2_persistent_history_index import _END, _HEADERS, _LAUNCH, _PATH, _START, _TOKEN, _seed
from test_v2_product_heartbeat_approval import _product_fixture


def _record(f):
    enrollment = f.slot.reservation.enrollment
    return {
        "kind": grants._KIND, "schema": 1, "site_id": "12", "root_volume_id": enrollment.approved_root_volume_id,
        "root_file_id": enrollment.approved_root_file_id, "ready_marker_sha256": enrollment.approved_ready_marker_sha256,
        "static_snapshot_sha256": enrollment.approved_snapshot_sha256, "audience_launch_id": _LAUNCH,
        "guard_file_id": f.slot.reservation.guard_file_id, "static_file_id": f.slot.static_file_id,
        "history_file_id": f.slot.history_file_id, "history_kind": "HEARTBEAT",
        "device_id": 1, "address_id": 2, "role": "PRIMARY", "received_from": _START, "received_before": _END,
    }


def _serve_fixture(folder: Path) -> int:
    """Actual product listener/provider/routes; only native test authority emulated."""
    assert "test-data" in folder.parts and os.environ["NETCONSOLE_RUNTIME_MODE"] == "test"
    with pytest.MonkeyPatch.context() as monkeypatch:
        f = _product_fixture(monkeypatch, folder, native=False)
        enrollment = f.slot.reservation.enrollment
        _seed(f.directory / "history.sqlite3", both=False)
        (f.control / grants._FILENAME).write_bytes(json.dumps(_record(f), sort_keys=True, separators=(",", ":")).encode())
        monkeypatch.setattr(native_index, "_reserve_persistent_v2_collector", native._reserve_persistent_v2_collector)
        monkeypatch.setattr(native_index, "pin_persistent_windows_root", native.pin_persistent_windows_root)
        monkeypatch.setattr(managed, "read_fixed_catalog_selection", lambda _: f.selection)
        monkeypatch.setattr(managed, "read_approved_catalog_receipt", lambda *_a, **_k: f.receipt)
        monkeypatch.setattr(managed, "read_fixed_catalog_roster", lambda *_: {})
        monkeypatch.setattr(storage, "pin_operator_private_windows_profile", lambda _: nullcontext())


        @contextmanager
        def synthetic_data_root(candidate):
            assert candidate == enrollment.root
            yield SimpleNamespace(
                canonical_root=candidate, volume_id=enrollment.approved_root_volume_id,
                file_id=enrollment.approved_root_file_id,
            )

        monkeypatch.setattr(storage, "pin_persistent_windows_root", synthetic_data_root)
        monkeypatch.setattr(managed, "_mount_fixed_renderer", lambda _: None)

        # This synthetic product has a verified range grant but deliberately
        # no native launch ticket. Emulate only the native missing-file seam,
        # not the production rotation/authorization decision.
        @contextmanager
        def absent_ticket(control, path):
            assert path == f.control / rotation.native._FILENAME
            assert not path.exists()
            raise FileNotFoundError(path)
            yield  # pragma: no cover

        monkeypatch.setattr(rotation, "_protected_profile", approval_storage._protected_profile)
        monkeypatch.setattr(rotation, "_rename_ticket", absent_ticket)

        def absent(*_args):
            raise FileNotFoundError("fixture has no unrelated import/export grant")

        monkeypatch.setattr(managed, "open_static_export_destination", absent)
        monkeypatch.setattr(managed, "read_static_catalog_import_approval", absent)

        @contextmanager
        def lease(value):
            assert value == enrollment
            closed = Event()
            try:
                yield _ReadOnlySite(f.directory, enrollment.site_id, closed)
            finally:
                closed.set()

        monkeypatch.setattr(catalog, "open_pinned_catalog_scope", lease)
        # No native-launch grant, collector authority or fake prepared reader.
        # The managed ProductCollectorApprovalProvider binds the fixed grant.
        return product.serve_product_from_parent(sys.stdin, sys.stdout)


def test_product_provider_binds_only_independent_history_metadata(monkeypatch, tmp_path):
    f = _product_fixture(monkeypatch, tmp_path, native=False)
    provider = ProductCollectorApprovalProvider()
    assert provider.bind(f.selection, f.receipt, _LAUNCH, allow_launch_bound=False) == (None, None)
    (f.control / grants._FILENAME).write_bytes(json.dumps(_record(f), sort_keys=True, separators=(",", ":")).encode())
    approval, live = provider.bind(f.selection, f.receipt, _LAUNCH, allow_launch_bound=False)
    assert live is None and approval.history_index_reader is not None
    assert approval.heartbeat_application_factory is None and approval.quick_ping_application_factory is None
    assert approval.syslog_application_factory is None and approval.fit_ap_optical_owner is None
    assert approval.switch_lldp_owner is None
    with pytest.raises(ValueError, match="History metadata index reader"):
        with catalog.open_v2_persistent_catalog(
            f.slot.reservation.enrollment, session_token=_TOKEN, launch_id="b"*32,
            history_index_reader=approval.history_index_reader,
        ):
            pytest.fail("mismatched audience entered Catalog lease")


def test_real_managed_product_child_history_index_http_and_shutdown(tmp_path):
    folder = tmp_path / "managed-child"
    folder.mkdir()
    source = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join((str(source / "src"), str(source / "tests"), env.get("PYTHONPATH", "")))
    # The child builds its own disposable fixture. Parent sends the actual
    # managed handoff and uses only the emitted loopback port, no port scan.
    command = [sys.executable, "-c",
               "from pathlib import Path; from test_v2_product_history_index_child import _serve_fixture; "
               "import sys; raise SystemExit(_serve_fixture(Path(sys.argv[1])))", str(folder)]
    events = Queue()
    with (folder / "stderr.log").open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(command, cwd=source, env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8")
        assert proc.stdin is not None and proc.stdout is not None

        def pump():
            for line in proc.stdout:
                events.put(line)

        reader = Thread(target=pump, daemon=True)
        reader.start()
        try:
            wire = {"schema": 1, "profile": "persistent-readonly", "session_token": _TOKEN,
                    "operator_directory": str(folder), "launch_id": _LAUNCH}
            proc.stdin.write(json.dumps(wire) + "\n")
            proc.stdin.flush()
            event = json.loads(events.get(timeout=25))
            assert event["event"] == "listening" and event["launch_id"] == _LAUNCH and event["site_id"] == "12", event

            def get(path, params=None, headers=None):
                conn = http.client.HTTPConnection("127.0.0.1", event["port"], timeout=2)
                try:
                    conn.request("GET", path + ("?" + urlencode(params) if params else ""), headers=headers or {})
                    response = conn.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    conn.close()

            deadline = monotonic() + 15
            while True:
                try:
                    status, _ = get("/api/v2/integer/ready", headers=_HEADERS)
                    if status == 200:
                        break
                except (OSError, http.client.HTTPException):
                    pass
                assert proc.poll() is None and monotonic() < deadline
                sleep(0.05)
            database = folder / "fixture" / "12" / "history.sqlite3"
            before = database.read_bytes()
            params = dict(site_id="12", requested_launch_id=_LAUNCH, kind="HEARTBEAT", device_id="1",
                          address_id="2", role="PRIMARY", received_from=_START, received_before=_END, limit=2)
            assert get(_PATH, params)[0] == 401
            status, page = get(_PATH, params, _HEADERS)
            assert status == 200 and page["evidence"] == "COMMITTED_FACT_METADATA_ONLY"
            assert [item["run_id"] for item in page["items"]] == [9, 10]
            assert all("rtt_ms" not in item and "receipt_sha256" not in item for item in page["items"])
            cursor = {f"after_{key}": str(value) for key, value in page["next_cursor"].items()}
            status, tail = get(_PATH, params | cursor, _HEADERS)
            assert status == 200 and [item["sequence"] for item in tail["items"]] == [3, 2]
            assert get(_PATH, params | {"device_id": "2"}, _HEADERS)[0] == 403
            assert get(_PATH, params | {"site_id": "13"}, _HEADERS)[0] == 409
            assert get("/api/v2/integer/heartbeat/status", {"site_id": "12", "launch_id": _LAUNCH}, _HEADERS)[0] == 403
            (folder / "synthetic-operator-control" / grants._FILENAME).unlink()
            assert get(_PATH, params, _HEADERS)[0] == 403
            assert get("/api/v2/integer/ready", headers=_HEADERS)[0] == 200
            assert database.read_bytes() == before
            proc.stdin.close()
            assert proc.wait(timeout=20) == 0
            reader.join(timeout=2)
            assert json.loads(events.get(timeout=2)) == {"event": "closed"}
        finally:
            if not proc.stdin.closed:
                proc.stdin.close()
            if proc.poll() is None:
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            proc.stdout.close()
            reader.join(timeout=2)
