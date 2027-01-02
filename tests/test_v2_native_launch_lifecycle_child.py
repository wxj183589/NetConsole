"""Actual managed product child loopback and durable launch closure, synthetic DATA only."""

from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
from queue import Queue
import signal
import sqlite3
import subprocess
import sys
from textwrap import dedent
from threading import Event, Thread
from types import SimpleNamespace
from time import monotonic, sleep

import pytest

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_persistent_catalog_child as managed
from netconsole.backend import v2_persistent_product_child as product
from netconsole.backend import v2_product_native_launch as launch
from netconsole.backend import v2_product_launch_rotation as rotation
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.storage import v2_catalog_operator_receipt as controls, v2_host_operator_approval as approval_storage
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task, transition_collection_task
from netconsole.repositories.v2_persistent_mr_mesh_link import IntegerMrMeshTarget
from netconsole.services.online_mr.v2_native_mesh_projection import MR_MESH_COMMAND
from test_v2_persistent_syslog_raw_run import RunDriver
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.storage import v2_persistent_bootstrap as storage
from test_v2_product_heartbeat_approval import _product_fixture, _LAUNCH
from test_v2_product_native_launch import launch_record, stage

_TOKEN = "synthetic-launch-lifecycle-child-token"
_HEADERS = {"x-netconsole-session": _TOKEN}


def _seed_running_mr(directory: Path) -> None:
    with closing(sqlite3.connect(directory / "static.sqlite3")) as db, db:
        db.executescript("""
            INSERT INTO devices(device_id,name,kind,retired) VALUES (11,'synthetic MR','mr',0);
            INSERT INTO management_addresses(address_id,device_id,role,address) VALUES (22,11,'BACKUP','192.0.2.11');
            INSERT INTO source_device_bindings VALUES (3,4,11,11);
        """)
    site = _ReadOnlySite(directory, 12, Event())
    task = admit_collection_task(
        site, operation="MR_MESH_LINK", session_id=31, source_id=3, generation_id=4,
        device_id=11, address_id=22, role="BACKUP", admitted_at_ns=1,
    )
    transition_collection_task(site, task, expected="ADMITTED", state="RUNNING")
    target = IntegerMrMeshTarget(12, SourceDeviceKey(3, 4, 11), 11, 22, "BACKUP")
    payload = f"<MR>{MR_MESH_COMMAND}\n<MR>\n".encode("ascii")
    raw = directory / "raw" / "mr_mesh_link" / "session-31" / "1.raw"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(payload)
    raw.with_suffix(".receipt").write_text(json.dumps({
        "kind": "mr-mesh-link-command", "schema": 1, "target": asdict(target),
        "address": "192.0.2.11", "task_id": task.task_id, "session_id": task.session_id,
        "sequence": 1, "command": MR_MESH_COMMAND, "received_ns": 2,
        "size": len(payload), "raw_sha256": sha256(payload).hexdigest(),
    }, sort_keys=True, separators=(",", ":")), encoding="ascii")


def _serve_fixture(folder: Path, pending=False, expired=False, running_mr=False, prepare=None):
    assert "test-data" in folder.parts and os.environ["NETCONSOLE_RUNTIME_MODE"] == "test"
    with pytest.MonkeyPatch.context() as mp:
        f = _product_fixture(mp, folder, native=False)
        enrollment = f.slot.reservation.enrollment
        if running_mr:
            _seed_running_mr(f.directory)
        record = launch_record(f.receipt)
        if expired:
            record.update(issued_at_unix=1, expires_at_unix=2)
        stage(f.control, record)
        if pending:
            f.stage(f.record)
        mp.setattr(launch, "_write_marker_handle", f.driver.flush)
        mp.setattr(rotation, "_protected_profile", approval_storage._protected_profile)
        # First synthetic child has no independently confirmed stopped owner.
        # Emulate its OS identity handle only; the second child exercises the
        # full rotation with stopped proof, and the native Windows test below
        # continues to use the actual kernel rename/exclusion implementation.
        @contextmanager
        def first_rename_pin(control, path):
            with ExitStack() as held:
                yield rotation._pin_raw_object(control, path, held)

        @contextmanager
        def first_stopped(_receipt):
            raise PermissionError("first synthetic child has no stopped-owner proof")
            yield  # pragma: no cover

        mp.setattr(rotation, "_rename_ticket", first_rename_pin)
        mp.setattr(rotation, "_stopped_data", first_stopped)
        @contextmanager
        def synthetic_data_root(candidate):
            assert candidate == f.receipt.root
            yield SimpleNamespace(
                canonical_root=candidate, api=f.driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                volume_id=f.receipt.root_volume_id,
                file_id=f.receipt.root_file_id,
            )
        mp.setattr(storage, "pin_persistent_windows_root", synthetic_data_root)
        mp.setattr(managed, "read_fixed_catalog_selection", lambda _: f.selection)
        mp.setattr(managed, "read_approved_catalog_receipt", lambda *_a, **_k: f.receipt)
        mp.setattr(managed, "read_fixed_catalog_roster", lambda *_: {})
        # Legacy launch lifecycle fixture has no independently pinned
        # ordinary runtime profile. Return a real refusal, not a fabricated
        # successful context with a None native identity.
        runtime_directory=folder/"catalog-runtime"
        runtime_directory.mkdir(exist_ok=True)
        @contextmanager
        def synthetic_runtime_profile(path):
            if path!=runtime_directory:
                raise PermissionError("synthetic ordinary runtime authority unavailable")
            with ExitStack() as held:
                _, identity=f.driver.open_checked(path,held,directory=True,read_control=True)
                yield SimpleNamespace(api=f.driver,acl=SimpleNamespace(check=lambda *_a,**_k:None),
                                      canonical_root=path, volume_id=f.receipt.root_volume_id, file_id=identity.file_id.hex())
        mp.setattr(storage, "pin_operator_private_windows_profile", synthetic_runtime_profile)
        mp.setattr(managed, "_mount_fixed_renderer", lambda _: None)

        def absent(*_args):
            raise FileNotFoundError("fixture has no other grants")
        mp.setattr(managed, "open_static_export_destination", absent)
        mp.setattr(managed, "read_static_catalog_import_approval", absent)

        @contextmanager
        def lease(value):
            assert value == enrollment
            closed = Event()
            try:
                yield _ReadOnlySite(f.directory, enrollment.site_id, closed)
            finally:
                closed.set()
        mp.setattr(catalog, "open_pinned_catalog_scope", lease)
        mp.setattr(catalog, "open_pinned_live_static_catalog_scope", lambda value, **_options: lease(value.catalog))
        if prepare is not None:
            prepare(mp, f)
        return product.serve_product_from_parent(sys.stdin, sys.stdout)


def _serve_reopened_fixture(folder: Path, active=False):
    """A second OS process, same retained synthetic DATA and CONTROL bytes."""
    assert "test-data" in folder.parts and os.environ["NETCONSOLE_RUNTIME_MODE"] == "test"
    profile = folder / "synthetic-operator-control"
    root = folder / "fixture"
    volume = "000000000000000b"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(controls, "_BOUNDARY_NAMES", frozenset())
        selection = controls.ApprovedCatalogSelection(
            controls.TrustedCatalogReceiptLocation(profile, volume, "43"*16), 12,
        )
        receipt = controls.ApprovedCatalogReceipt(root, volume, "2"*32, 12, 3, "3"*64, "1"*64)
        enrollment = TrustedV2CatalogEnrollment(root, 12, "1"*64, volume, "2"*32, "3"*64)
        class Driver(RunDriver):
            def rewind(self, _handle):
                pass
            def read_snapshot(self, handle, size):
                assert handle in self.handles
                return handle.read_bytes()[:size]
        driver = Driver(root / "12" / "raw")
        driver.ids[profile] = bytes.fromhex(selection.location.file_id)
        driver.ids[profile / "heartbeat-evidence"] = bytes.fromhex("42"*16)

        @contextmanager
        def protected(path):
            assert path in (profile, profile / "heartbeat-evidence")
            native = SimpleNamespace(api=driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                                     volume_id=volume, file_id=driver.ids[path].hex(), canonical_root=path)
            # Mirror native directory read sharing, preserving per-file
            # exclusive fake handle checks.
            if path in driver.handles:
                yield native
                return
            with ExitStack() as held:
                driver.open_checked(path, held, directory=True, read_control=True)
                yield native

        @contextmanager
        def lease(value):
            assert value == enrollment
            closed = Event()
            try:
                yield _ReadOnlySite(root / "12", 12, closed)
            finally:
                closed.set()

        @contextmanager
        def stopped(candidate):
            assert candidate == receipt
            if active:
                raise PermissionError("synthetic native sharing violation")
            with lease(enrollment) as site:
                yield site

        @contextmanager
        def rename_pin(control, path):
            with ExitStack() as held:
                yield rotation._pin_raw_object(control, path, held)

        def move(handle, archive):
            assert not archive.exists()
            handle.rename(archive)
            driver.ids[archive] = driver.ids.pop(handle)

        # Only OS identity and sharing/rename seams are emulated. Actual
        # product launch routing, proof validation and new ticket writes run.
        mp.setattr(approval_storage, "_protected_profile", protected)
        mp.setattr(rotation, "_protected_profile", protected)
        mp.setattr(rotation, "_stopped_data", stopped)
        mp.setattr(rotation, "_rename_ticket", rename_pin)
        mp.setattr(rotation, "_move_ticket", move)
        mp.setattr(rotation, "_write_marker_handle", driver.flush)
        mp.setattr(launch, "_write_marker_handle", driver.flush)
        @contextmanager
        def synthetic_data_root(candidate):
            assert candidate == receipt.root
            yield SimpleNamespace(
                canonical_root=candidate, api=driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                volume_id=receipt.root_volume_id, file_id=receipt.root_file_id,
            )
        mp.setattr(storage, "pin_persistent_windows_root", synthetic_data_root)
        mp.setattr(managed, "read_fixed_catalog_selection", lambda _: selection)
        mp.setattr(managed, "read_approved_catalog_receipt", lambda *_a, **_k: receipt)
        mp.setattr(managed, "read_fixed_catalog_roster", lambda *_: {})
        # Legacy launch lifecycle fixture has no independently pinned
        # ordinary runtime profile. Return a real refusal, not a fabricated
        # successful context with a None native identity.
        runtime_directory=folder/"catalog-runtime"
        runtime_directory.mkdir(exist_ok=True)
        @contextmanager
        def synthetic_runtime_profile(path):
            if path!=runtime_directory:
                raise PermissionError("synthetic ordinary runtime authority unavailable")
            with ExitStack() as held:
                _, identity=driver.open_checked(path,held,directory=True,read_control=True)
                yield SimpleNamespace(api=driver,acl=SimpleNamespace(check=lambda *_a,**_k:None),
                                      canonical_root=path, volume_id=volume, file_id=identity.file_id.hex())
        mp.setattr(storage, "pin_operator_private_windows_profile", synthetic_runtime_profile)
        mp.setattr(managed, "_mount_fixed_renderer", lambda _: None)
        def absent(*_args):
            raise FileNotFoundError
        mp.setattr(managed, "open_static_export_destination", absent)
        mp.setattr(managed, "read_static_catalog_import_approval", absent)
        mp.setattr(catalog, "open_pinned_catalog_scope", lease)
        return product.serve_product_from_parent(sys.stdin, sys.stdout)


@contextmanager
def _process(folder, source, first, *, pending=False, active=False, expired=False, running_mr=False, prepare=None):
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join((str(source / "src"), str(source / "tests"), env.get("PYTHONPATH", "")))
    helper = "_serve_fixture" if first else "_serve_reopened_fixture"
    arguments = f"{pending!r}, {expired!r}, {running_mr!r}" if first else f"{active!r}"
    setup = ""
    if prepare is not None:
        assert first
        setup = f"from {prepare.__module__} import {prepare.__name__}; "
        arguments += f", {prepare.__name__}"
    command = [sys.executable, "-c", f"from pathlib import Path; from test_v2_native_launch_lifecycle_child import {helper}; "
               f"{setup}import sys; raise SystemExit({helper}(Path(sys.argv[1]), {arguments}))", str(folder)]
    events = Queue()
    stderr = folder / ("first-stderr.log" if first else "second-stderr.log")
    with stderr.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(command, cwd=source, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=log, text=True, encoding="utf-8")
        assert process.stdin is not None and process.stdout is not None
        def pump():
            for line in process.stdout:
                events.put(line)
            events.put(None)
        reader = Thread(target=pump, daemon=True)
        reader.start()
        try:
            wire = {"schema": 1, "profile": "persistent-readonly", "session_token": _TOKEN,
                    "operator_directory": str(folder), "launch_id": "b"*32}
            process.stdin.write(json.dumps(wire) + "\n")
            process.stdin.flush()
            line = events.get(timeout=25)
            assert line is not None, stderr.read_text(encoding="utf-8", errors="replace")
            event = json.loads(line)
            assert event["event"] == "listening", event
            deadline = monotonic() + 15
            while True:
                connection = http.client.HTTPConnection("127.0.0.1", event["port"], timeout=2)
                try:
                    connection.request("GET", "/api/v2/integer/ready", headers=_HEADERS)
                    response = connection.getresponse()
                    if response.status == 200:
                        assert json.loads(response.read())["launch_id"] == event["launch_id"]
                        break
                except (OSError, http.client.HTTPException):
                    pass
                finally:
                    connection.close()
                assert process.poll() is None and monotonic() < deadline
                sleep(0.05)
            yield process, events, event
        finally:
            if not process.stdin.closed:
                process.stdin.close()
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            process.stdout.close()
            reader.join(timeout=2)


@pytest.mark.parametrize("case", ["normal", "abrupt", "corrupt-consumed", "pending", "active", "expired"])
def test_managed_child_close_evidence_requires_positive_owned_exit(tmp_path, case):
    folder = tmp_path / "child"
    folder.mkdir()
    source = Path(__file__).resolve().parents[1]
    with _process(folder, source, True, pending=case == "pending", expired=case == "expired",
                  running_mr=case == "abrupt") as (process, events, event):
        assert event["launch_id"] == ("b"*32 if case == "expired" else _LAUNCH)
        profile = folder / "synthetic-operator-control"
        intent = (profile / launch._FILENAME).read_bytes()
        consumed_path = profile / f"product-native-launch-{_LAUNCH}-consumed.proof"
        consumed = None if case == "expired" else consumed_path.read_bytes()
        closed = profile / f"product-native-launch-{_LAUNCH}-closed.proof"
        assert not closed.exists()
        database = folder / "fixture" / "12" / "history.sqlite3"
        before = database.read_bytes()
        if case == "abrupt":
            site = database.parent
            raw = site / "raw" / "mr_mesh_link" / "session-31" / "1.raw"
            retained = {path: path.read_bytes() for path in (*site.glob("*.sqlite3"), raw, raw.with_suffix(".receipt"))}
        if case in {"abrupt", "corrupt-consumed"}:
            process.kill()
            assert process.wait(timeout=20) != 0
            assert not closed.exists()
        else:
            process.stdin.close()
            assert process.wait(timeout=20) == 0
            assert json.loads(events.get(timeout=5)) == {"event": "closed"}
            if case == "expired":
                assert not closed.exists() and not consumed_path.exists()
            else:
                proof = json.loads(closed.read_bytes())
                assert proof["launch_id"] == _LAUNCH
                assert proof["intent_sha256"] == sha256(intent).hexdigest()
                assert proof["consumed_sha256"] == sha256(consumed).hexdigest()
        assert database.read_bytes() == before
        assert (profile / launch._FILENAME).read_bytes() == intent
        assert (consumed_path.read_bytes() if consumed_path.exists() else None) == consumed
    if case == "corrupt-consumed":
        consumed = b"corrupt consumed marker"
        consumed_path.write_bytes(consumed)
    closed_bytes = closed.read_bytes() if closed.exists() else None
    with _process(folder, source, False, active=case == "active") as (process, events, event):
        if case in {"normal", "expired"}:
            assert event["launch_id"] not in (_LAUNCH, "b"*32)
            assert (profile / f"product-native-launch-{_LAUNCH}-retired.json").read_bytes() == intent
            assert json.loads((profile / launch._FILENAME).read_bytes())["launch_id"] == event["launch_id"]
        else:
            # Existing read-only Catalog fallback remains usable. No new
            # approved launch or collector authorization is synthesized.
            assert event["launch_id"] == "b"*32
            assert (profile / launch._FILENAME).read_bytes() == intent
            assert not (profile / f"product-native-launch-{_LAUNCH}-retired.json").exists()
        assert database.read_bytes() == before
        assert (consumed_path.read_bytes() if consumed_path.exists() else None) == consumed
        assert (closed.read_bytes() if closed.exists() else None) == closed_bytes
        # New identity or read-only fallback cannot acquire the old Heartbeat grant.
        connection = http.client.HTTPConnection("127.0.0.1", event["port"], timeout=2)
        try:
            connection.request("GET", "/api/v2/integer/ready")
            untrusted = connection.getresponse()
            assert untrusted.status == 401
            assert b"PRIOR_LAUNCH_CLOSE_PROOF_MISSING" not in untrusted.read()
            connection.request("GET", "/api/v2/integer/ready", headers=_HEADERS)
            response = connection.getresponse()
            assert response.status == 200
            ready = json.loads(response.read())
            assert (ready["status"], ready["site_id"], ready["launch_id"]) == ("ready", 12, event["launch_id"])
            if case == "abrupt":
                assert ready["launch_fallback_reason"] == "PRIOR_LAUNCH_CLOSE_PROOF_MISSING"
                assert not ready["write_enabled"] and not ready["metadata_edit_enabled"]
                assert "quick_ping_runtime_admission" not in ready
                _assert_read_only_tasks_after_exit(connection, event["launch_id"], retained[raw.with_suffix(".receipt")])
            else:
                assert "launch_fallback_reason" not in ready
                if case in {"corrupt-consumed", "pending", "active"}:
                    path = f"/api/v2/integer/tasks/history?site_id=12&requested_launch_id={event['launch_id']}"
                    connection.request("GET", path, headers=_HEADERS)
                    unavailable = connection.getresponse()
                    assert unavailable.status == 404
                    unavailable.read()
            connection.request("GET", "/api/v2/integer/heartbeat/status?site_id=12&launch_id=" + event["launch_id"], headers=_HEADERS)
            assert connection.getresponse().status == 403
        finally:
            connection.close()
        process.stdin.close()
        assert process.wait(timeout=20) == 0
        assert json.loads(events.get(timeout=5)) == {"event": "closed"}
    if case == "abrupt":
        for path, expected in retained.items():
            assert path.read_bytes() == expected
        assert not closed.exists()


def _assert_read_only_tasks_after_exit(connection, launch_id, receipt):
    def request(method, path, headers=_HEADERS):
        connection.request(method, path, headers=headers)
        response = connection.getresponse()
        return response, json.loads(response.read())

    path = "/api/v2/integer/tasks/history"
    scope = f"site_id=12&requested_launch_id={launch_id}"
    assert request("GET", f"{path}?{scope}", {})[0].status == 401
    assert request("GET", f"{path}?site_id=13&requested_launch_id={launch_id}")[0].status == 409
    assert request("GET", f"{path}?site_id=12&requested_launch_id={_LAUNCH}")[0].status == 409
    response, page = request("GET", f"{path}?{scope}&operation=MR_MESH_LINK&state=RUNNING")
    assert response.status == 200, page
    assert response.getheader("Cache-Control") == "no-store"
    assert (page["site_id"], page["launch_id"], page["next_cursor"]) == ("12", launch_id, None)
    task, = page["items"]
    assert (task["session_id"], task["operation"], task["state"], task["device_id"], task["address_id"]) == (
        31, "MR_MESH_LINK", "RUNNING", 11, 22,
    )
    assert task["outcome"] is task["completed_at_ns"] is task["fact_count"] is task.get("raw_receipt_sha256") is None
    raw_query = f"{scope}&session_id=31&receipt_sha256={sha256(receipt).hexdigest()}"
    assert request("GET", f"{path}/{task['task_id']}/raw?{raw_query}")[0].status == 404
    assert request("GET", f"{path}/{task['task_id']}/switch-port-facts?{raw_query}")[0].status == 404
    recover = "/api/v2/integer/catalog/mr-mesh-link/collect/recover"
    assert request("POST", f"{recover}?{scope}&device_id=11&address_id=22")[0].status == 403


@pytest.mark.skipif(os.name != "nt", reason="native Windows protected file rename and root marker exclusion")
def test_native_rotation_same_identity_no_data_writes_after_verified_close(control_temp, monkeypatch):  # noqa: F811
    from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.repositories.v2_persistent_catalog import open_pinned_catalog_scope
    from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile, pin_persistent_windows_root
    from test_v2_product_quick_ping_native_control import _acl

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    root = control_temp / "synthetic-data"
    root.mkdir()
    _acl(root)
    snapshot = launch._canonical({
        "kind": "netconsole-v2-static-snapshot", "schema": 4, "site_id": 12,
        "records": {
            "organizations": [{"org_id": 1, "parent_org_id": None, "kind": "line", "name": "Synthetic line"}],
            "devices": [{"device_id": 1, "name": "Synthetic device", "kind": "switch", "org_id": 1, "retired": False}],
            "management_addresses": [{"address_id": 1, "device_id": 1, "role": "PRIMARY", "address": "127.0.0.1"}],
            "ports": [], "fit_ap_ac": [], "rail_segments": [], "fit_ap_segments": [], "vehicles": [],
            "site_profile": [{"site_id": 12, "display_name": "Synthetic", "line_org_id": 1}],
            "syslog_settings": [{"site_id": 12, "bind_address": "127.0.0.1", "port": 1514,
                                 "tcp_enabled": True, "udp_enabled": True}],
        },
    })
    with pin_persistent_windows_root(root) as pinned:
        pin = bootstrap.IntegerPersistentBootstrapPin(pinned.volume_id, pinned.file_id, 12, sha256(snapshot).hexdigest())
    built = bootstrap.IntegerPersistentBootstrapOperator(root, pin, snapshot).construct()
    receipt = controls.ApprovedCatalogReceipt(root, built.root_volume_id, built.root_file_id, 12, 3,
                                              built.static_snapshot_sha256, built.ready_marker_sha256)
    enrollment = TrustedV2CatalogEnrollment(root, 12, receipt.ready_marker_sha256, receipt.root_volume_id,
                                            receipt.root_file_id, receipt.static_snapshot_sha256)
    profile = control_temp / "synthetic-control"
    profile.mkdir()
    _acl(profile)
    with pin_operator_private_windows_profile(profile) as native:
        selection = controls.ApprovedCatalogSelection(controls.TrustedCatalogReceiptLocation(
            profile, native.volume_id, native.file_id,
        ), 12)
    ticket, original = stage(profile, launch_record(receipt))
    _acl(ticket)
    with pin_operator_private_windows_profile(profile) as native, ExitStack() as held:
        _, original_id = rotation._pin_raw_object(native, ticket, held)
    before = {p.relative_to(root): sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}
    assert launch.consume_product_native_launch(selection, receipt) == _LAUNCH
    with pytest.raises(rotation.PriorLaunchCloseProofMissing):
        rotation.rotate_stopped_product_native_launch(selection, receipt)
    assert ticket.read_bytes() == original
    assert not (profile / f"product-native-launch-{_LAUNCH}-closed.proof").exists()
    assert not (profile / f"product-native-launch-{_LAUNCH}-retired.json").exists()
    assert {p.relative_to(root): sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()} == before
    launch.persist_product_native_launch_closed(selection, receipt, _LAUNCH)
    # Real native share conflict, even with otherwise valid clean close proof.
    with open_pinned_catalog_scope(enrollment):
        with pytest.raises(OSError):
            rotation.rotate_stopped_product_native_launch(selection, receipt)
    assert ticket.read_bytes() == original
    fresh = rotation.rotate_stopped_product_native_launch(selection, receipt)
    archive = profile / f"product-native-launch-{_LAUNCH}-retired.json"
    with pin_operator_private_windows_profile(profile) as native, ExitStack() as held:
        _, moved_id = rotation._pin_raw_object(native, archive, held)
    assert moved_id == original_id and archive.read_bytes() == original
    assert fresh != _LAUNCH and launch.consume_product_native_launch(selection, receipt) == fresh
    assert {p.relative_to(root): sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()} == before


from test_v2_product_quick_ping_native_control import control_temp as control_temp  # noqa: E402


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows first-run directory admission")
@pytest.mark.parametrize("case", [
    "fresh", "missing", "abrupt", "abrupt-writer", "abrupt-writer-corrupt", "abrupt-writer-sidecar",
    "abrupt-writer-edited", "abrupt-writer-edited-unconfirmed",
    "additive-abrupt-writer", "additive-abrupt-writer-edited", "additive-abrupt-writer-edited-unconfirmed",
    "additive-abrupt-writer-edited-missing", "additive-legacy-clean", "additive-legacy-abrupt",
    "additive-abrupt-writer-rotation", "additive-abrupt-writer-intermediate-quick-ping",
    "acl", "junction", "pending", "ready-mismatch",
])
def test_first_run_runtime_directory_precedes_launch_consumption(control_temp, case):  # noqa: F811
    from netconsole.backend.v2_product_first_run import verify_first_run_completion
    from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
    from netconsole.services.ground_unattended.quick_ping_ownership import process_identity
    from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile
    from netconsole.storage.v2_windows_capture_probe import _Win32
    from test_v2_product_quick_ping_native_control import _acl

    additive = case.startswith("additive-")
    case = case.removeprefix("additive-")
    operator = control_temp / "NetConsole-V2-Operator"
    business, renderer = control_temp / "business", control_temp / "renderer"
    _acl(control_temp)
    business.mkdir()
    (renderer / "assets").mkdir(parents=True)
    (renderer / "index.html").write_text("<!doctype html><title>Synthetic</title>", encoding="utf-8")
    env = os.environ.copy()
    env.update(PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"),
               NETCONSOLE_RUNTIME_MODE="desktop-development", NETCONSOLE_ALLOW_PRODUCTION_WRITE="0")
    for key in ("NETCONSOLE_DATA_ROOT", "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_STORAGE_MODE"):
        env.pop(key, None)
    first = (
        "from pathlib import Path; import sys; "
        "from netconsole.backend import v2_product_quick_ping_prepare as profiles, v2_product_first_run as first; "
        "profiles._windows_operator_directory = lambda: Path(sys.argv[1]); "
        "first.token_hex = lambda n: 'a' * 32; raise SystemExit(first.main())"
    )
    steps = [{"command": "preview-first-empty", "display_name": "Synthetic", "data_parent": str(business)},
             {"command": "confirm-first-import", "preview_id": "a" * 32}]
    created = subprocess.run([sys.executable, "-B", "-c", first, str(operator)],
                             input="".join(json.dumps(step) + "\n" for step in steps),
                             env=env, capture_output=True, encoding="utf-8", timeout=20)
    assert created.returncode == 0, created.stdout + created.stderr
    assert [json.loads(line)["event"] for line in created.stdout.splitlines()] == ["preview", "created"]

    selection = controls.read_fixed_catalog_selection(operator)
    receipt = controls.read_approved_catalog_receipt(selection.location, expected_site_id=1,
                                                     expected_site_schema=_SCHEMA_VERSION)
    verify_first_run_completion(operator, receipt)
    runtime = operator / "catalog-runtime"
    with pin_operator_private_windows_profile(runtime):
        assert not list(runtime.iterdir())
    if case != "fresh" and not additive:
        runtime.rmdir()  # Reproduce a completed registration from the prior product.
    if case == "abrupt":
        assert launch.consume_product_native_launch(selection, receipt) is not None
    if case == "acl":
        runtime.mkdir()
        _acl(runtime, shared=True)
    if case == "pending":
        pending = operator / "first-run-pending.json"
        value = json.loads(pending.read_bytes())
        pending.write_bytes(launch._canonical({**value, "state": "PENDING"}))
    if case == "ready-mismatch":
        marker = receipt.root / storage._V2_MARKER
        marker.write_bytes(marker.read_bytes() + b"\n")
    other = control_temp / "other"
    if case == "junction":
        other.mkdir()
        result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(runtime), str(other)],
                                capture_output=True, timeout=10)
        assert result.returncode == 0, result.stderr

    cold = dedent("""
        from pathlib import Path
        import json
        import os
        import sys
        from threading import Event

        from netconsole.backend import v2_persistent_catalog_child as managed, v2_product_launch_rotation as rotation
        from netconsole.backend.v2_product_host_approval import ProductCollectorApprovalProvider, _bind_product_catalog_write_owner

        mode, marker = sys.argv[3], Path(sys.argv[4])
        consume = managed.consume_product_native_launch
        move = rotation._move_ticket
        claim = rotation.native._consume_held_launch

        def pause():
            marker.touch()
            Event().wait()

        def move_then_pause(handle, target):
            move(handle, target)
            if ((mode == 'park-staged' and target.name == rotation._ADDITIVE_STAGE)
                or (mode == 'park-retired' and target.name.endswith('-retired.json'))
                or (mode == 'park-published' and target.name == rotation.native._FILENAME)):
                pause()

        def claim_then_pause(*args, **kwargs):
            result = claim(*args, **kwargs)
            if mode == 'park-consumed' and kwargs.get('verified_recovery'):
                pause()
            return result

        if mode == 'legacy':
            managed.consume_product_native_launch = lambda selection, receipt, _writer: consume(selection, receipt)
        if mode == 'quick-ping-origin':
            from netconsole.backend import v2_product_runtime_quick_ping_recovery as recovery
            retain = recovery.retain_runtime_quick_ping_origin
            def retain_then_pause(*args, **kwargs):
                retain(*args, **kwargs)
                pause()
            recovery.retain_runtime_quick_ping_origin = retain_then_pause
        if mode == 'park-intermediate-task':
            from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
            from netconsole.application.rail_transit.v2_persistent_quick_ping_raw import persist_quick_ping_raw
            from netconsole.repositories.v2_persistent_quick_ping_admission import _claim_dispatch_under_held_pins

            init_runtime = ProductRuntimeAdmission.__init__
            mark_ready = rotation.persist_additive_handoff_ready
            admissions = {}

            def capture_runtime(instance, *args, **kwargs):
                init_runtime(instance, *args, **kwargs)
                admissions[instance.launch_id] = instance

            def task_before_ready(selection, receipt, launch):
                # Requests are admitted after handoff-ready. Park inside startup to
                # exercise a durable task from a verified, unfinished writer.
                admission = admissions[launch]
                device, address = json.loads(marker.with_suffix('.target').read_bytes())
                approval = admission.prepare_quick_ping(device, address).approval
                dispatch = approval.start
                with admission.hold_site() as (site, _, __):
                    claimed = _claim_dispatch_under_held_pins(
                        site, dispatch.scope.approved_request, dispatch.approved_admission, dispatch.approved_address,
                    )
                persist_quick_ping_raw(approval.slots[0], claimed, b'intermediate writer synthetic probe',
                                       '2026-01-01T12:00:00.123+08:00', 1000)
                marker.with_suffix('.launch').write_text(launch, encoding='ascii')
                pause()
                return mark_ready(selection, receipt, launch)

            ProductRuntimeAdmission.__init__ = capture_runtime
            rotation.persist_additive_handoff_ready = task_before_ready
        if mode.startswith('park-'):
            rotation._move_ticket = move_then_pause
            rotation.native._consume_held_launch = claim_then_pause
        print(json.dumps({'pid': os.getpid()}), flush=True)
        raise SystemExit(managed.serve_from_parent(
            sys.stdin, sys.stdout, fixed_operator_directory=Path(sys.argv[1]), bundled_renderer_root=Path(sys.argv[2]),
            allow_private_fit_ap_credential=True,
            product_approval_provider=ProductCollectorApprovalProvider(catalog_write_owner_factory=_bind_product_catalog_write_owner),
        ))
    """)
    wire = {"schema": 1, "profile": "persistent-readonly", "operator_directory": str(operator),
            "session_token": _TOKEN, "launch_id": "b" * 32}
    site_id = receipt.site_id
    blocked = case in {"acl", "junction", "pending", "ready-mismatch"}
    interrupted = case.startswith("abrupt-writer")
    edited = case.startswith("abrupt-writer-edited")
    legacy = case in {"legacy-clean", "legacy-abrupt"}
    rotating_writer = case == "abrupt-writer-rotation"
    intermediate_ping = case == "abrupt-writer-intermediate-quick-ping"

    def await_marker(marker, child):
        deadline = monotonic() + 20
        while not marker.exists() and child.poll() is None and monotonic() < deadline:
            sleep(0.03)
        assert marker.is_file()

    def post(announced, operation, scope, payload):
        with closing(http.client.HTTPConnection("127.0.0.1", announced["port"], timeout=20)) as conn:
            conn.request("POST", f"/api/v2/integer/{operation}?site_id={site_id}&{scope}={announced['launch_id']}",
                         body=json.dumps(payload), headers={**_HEADERS, "Content-Type": "application/json"})
            response = conn.getresponse()
            return response.status, json.loads(response.read())

    @contextmanager
    def start(mode="current"):
        marker = control_temp / mode
        command = [sys.executable, "-B", "-c", cold, str(operator), str(renderer), mode, str(marker)]
        with subprocess.Popen(command, env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8") as child:
            events = Queue()

            def pump():
                for line in child.stdout:
                    events.put(json.loads(line))

            reader = Thread(target=pump, daemon=True)
            reader.start()
            try:
                child.stdin.write(json.dumps(wire) + "\n")
                child.stdin.flush()
                pid = events.get(timeout=20)["pid"]
                if mode.startswith("park-"):
                    await_marker(marker, child)
                    announced = None
                else:
                    announced = events.get(timeout=20)
                yield child, events, pid, announced
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)
                reader.join(timeout=2)

    def assert_ready(announced, *, read_only):
        assert announced["event"] == "listening"
        with closing(http.client.HTTPConnection("127.0.0.1", announced["port"], timeout=5)) as connection:
            connection.request("GET", "/api/v2/integer/ready", headers=_HEADERS)
            response = connection.getresponse()
            assert response.status == 200
            ready = json.loads(response.read())
        assert (ready["status"], ready["launch_id"]) == ("ready", announced["launch_id"])
        assert ready["site_id"] == site_id
        assert ready.get("launch_fallback_reason") == ("PRIOR_LAUNCH_CLOSE_PROOF_MISSING" if read_only else None)
        trackside_operations = {"fit-ap", "ac-fit-ap-resources", "switch-lldp", "switch-port-inventory"}
        available = set(announced.get("runtime_collection_operations", ()))
        if read_only:
            assert ready["write_enabled"] is False
            assert ready["metadata_edit_enabled"] is False
            assert not trackside_operations & available
        elif additive:
            assert trackside_operations <= available
            trackside = "/api/v2/integer/catalog/fit-ap-optical/parent/current"
            requested_launch = announced["launch_id"]
            with closing(http.client.HTTPConnection("127.0.0.1", announced["port"], timeout=5)) as connection:
                connection.request("GET", f"{trackside}?site_id={site_id}&requested_launch_id={requested_launch}", headers=_HEADERS)
                response = connection.getresponse()
                payload = json.loads(response.read())
                assert response.status == 200 and payload["status"] == "idle", payload
            other_site = 1 if site_id != 1 else 2
            with closing(http.client.HTTPConnection("127.0.0.1", announced["port"], timeout=5)) as connection:
                connection.request("GET", f"{trackside}?site_id={other_site}&requested_launch_id={requested_launch}", headers=_HEADERS)
                response = connection.getresponse()
                assert response.status == 409, response.read()
        return ready

    def assert_read_only_start():
        with start() as (child, events, _, announced):
            assert announced["launch_id"] == wire["launch_id"]
            assert_ready(announced, read_only=True)
            child.stdin.close()
            assert child.wait(timeout=15) == 0
            assert events.get(timeout=5) == {"event": "closed"}

    primary_before = {}
    if additive:
        with start() as (child, events, _, announced):
            assert assert_ready(announced, read_only=False)["metadata_edit_enabled"]
            with closing(http.client.HTTPConnection("127.0.0.1", announced["port"], timeout=5)) as connection:
                connection.request(
                    "POST", f"/api/v2/integer/catalog/sites?site_id={site_id}&requested_launch_id={announced['launch_id']}",
                    body=json.dumps({"display_name": "Synthetic secondary", "confirmed": True}),
                    headers={**_HEADERS, "Content-Type": "application/json"},
                )
                response = connection.getresponse()
                payload = json.loads(response.read())
                assert response.status == 200, payload
            child.stdin.close()
            assert child.wait(timeout=15) == 0
            assert events.get(timeout=5) == {"event": "closed"}
        primary_paths = [receipt.root / storage._V2_MARKER, *(receipt.root / "1").glob("*.sqlite3")]
        primary_before = {path: path.read_bytes() for path in primary_paths}
        site_id = payload["created_site_id"]
        selection_location = controls.read_fixed_catalog_roster(operator, receipt.site_id)[site_id]
        selection = controls.ApprovedCatalogSelection(selection_location, site_id, True)
        receipt = controls.read_approved_catalog_receipt(
            selection.location, expected_site_id=site_id, expected_site_schema=_SCHEMA_VERSION, additive=True,
        )
        wire["requested_site_id"] = site_id
    control = selection.location.directory
    site_directory = receipt.root / str(site_id)
    databases = {path: path.read_bytes() for path in site_directory.glob("*.sqlite3")}
    assert len(databases) == 4

    def quick_ping_rows():
        with closing(sqlite3.connect(site_directory / "tasks.sqlite3")) as db:
            return db.execute("""SELECT t.task_id, s.session_id, t.state, s.source_id, s.generation_id
                               FROM tasks t JOIN sessions s USING (task_id) ORDER BY t.task_id""").fetchall()

    try:
        original_mode = "legacy" if legacy else "quick-ping-origin" if rotating_writer else "current"
        with start(original_mode) as (child, events, pid, announced):
            if blocked:
                assert announced == {"event": "startup-blocked"}
                assert child.wait(timeout=8) == 1
            else:
                assert_ready(announced, read_only=case == "abrupt")
                if case != "abrupt" and not legacy:
                    path = control / f"product-native-launch-{announced['launch_id']}-writer.proof"
                    assert path.is_file()
                    creation_stamp = process_identity(pid)
                    assert creation_stamp.isdecimal() and int(creation_stamp) > 0
                    with pin_operator_private_windows_profile(control) as pin, ExitStack() as held:
                        with pytest.raises(OSError) as in_use:
                            launch._pin_raw_object(pin, path, held)
                        assert in_use.value.winerror == 32
                else:
                    assert not list(control.glob("*-writer.proof"))
                if case == "legacy-abrupt":
                    child.kill()
                    assert child.wait(timeout=15) != 0
                elif interrupted:
                    if edited or rotating_writer or intermediate_ping:
                        for number in ((1, 2) if edited else (1,)):
                            status, payload = post(announced, "catalog/devices", "requested_launch_id", {
                                "name": f"Synthetic device {number}", "kind": "mr", "org_id": "1",
                                "primary_address": f"127.0.0.{number}", "backup_address": None,
                            })
                            assert status == 200, payload
                    assert_read_only_start()
                    assert len(list(control.glob("*-writer.proof"))) == 1
                    assert process_identity(pid) == creation_stamp
                    if rotating_writer or intermediate_ping:
                        with closing(sqlite3.connect(site_directory / "static.sqlite3")) as db:
                            address_id, = db.execute("SELECT address_id FROM management_addresses WHERE device_id = ?",
                                                     (int(payload["device_id"]),)).fetchone()
                        target = {"device_id": str(payload["device_id"]), "address_id": str(address_id)}
                        status, result = post(announced, "runtime/local-source", "launch_id", target)
                        assert status == 200, result
                    if rotating_writer:
                        outcomes = Queue()

                        def start_original_ping():
                            try:
                                outcomes.put(post(announced, "quick-ping/start", "launch_id", target))
                            except (ConnectionResetError, http.client.RemoteDisconnected) as error:
                                outcomes.put(error)

                        request = Thread(target=start_original_ping, daemon=True)
                        request.start()
                        await_marker(control_temp / original_mode, child)
                        original_task, = quick_ping_rows()
                        assert original_task[2] == "ADMITTED"
                    os.kill(pid, signal.SIGTERM)
                    assert child.wait(timeout=15) != 0
                    if rotating_writer:
                        request.join(timeout=10)
                        assert isinstance(outcomes.get(timeout=2), (ConnectionResetError, http.client.RemoteDisconnected))
                    if edited or rotating_writer or intermediate_ping:
                        assert (site_directory / "static.sqlite3").read_bytes() != databases[site_directory / "static.sqlite3"]
                        databases = {path: path.read_bytes() for path in databases}
                else:
                    child.stdin.close()
                    assert child.wait(timeout=15) == 0
                    assert events.get(timeout=5) == {"event": "closed"}
                if case != "abrupt" and not legacy:
                    writer_proof = path.read_bytes()
                    consumed = control / f"product-native-launch-{announced['launch_id']}-consumed.proof"
                    with ExitStack() as held:
                        _, site = _Win32().open_checked(site_directory, held, directory=True)
                    with pin_operator_private_windows_profile(control) as pin, ExitStack() as held:
                        _, consumed_id = launch._pin_raw_object(pin, consumed, held)
                    assert json.loads(writer_proof) == {
                        "kind": "netconsole-v2-product-native-launch-writer", "schema": 1,
                        "site_id": str(site_id), "launch_id": announced["launch_id"],
                        "control_volume_id": selection.location.volume_id, "control_file_id": selection.location.file_id,
                        "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
                        "site_file_id": bytes(site.file_id).hex(),
                        "consumed_file_id": consumed_id, "consumed_sha256": sha256(consumed.read_bytes()).hexdigest(),
                        "pid": pid, "process_creation_stamp": creation_stamp,
                    }

        if blocked:
            assert not list(control.glob("*-consumed.proof"))
            if case == "junction":
                assert runtime.is_junction() and not list(other.iterdir())
            elif case == "acl":
                assert runtime.is_dir()
                with pytest.raises((OSError, ValueError)):
                    with pin_operator_private_windows_profile(runtime):
                        pytest.fail("untrusted ACL changed during blocked startup")
            else:
                assert not runtime.exists()
        else:
            with pin_operator_private_windows_profile(runtime):
                pass
            if legacy:
                old = announced["launch_id"]
                assert not (control / f"product-native-launch-{old}-writer.proof").exists()
                if case == "legacy-abrupt":
                    assert_read_only_start()
                    assert not (control / f"product-native-launch-{old}-retired.json").exists()
                    assert len(list(control.glob("*-consumed.proof"))) == 1
                else:
                    assert (control / f"product-native-launch-{old}-closed.proof").is_file()
                    identities = {old}
                    for _ in range(2):
                        with start() as (successor, _, _, next_announcement):
                            assert assert_ready(next_announcement, read_only=False)["metadata_edit_enabled"]
                            launch_id = next_announcement["launch_id"]
                            assert launch_id not in identities
                            identities.add(launch_id)
                            assert (control / f"product-native-launch-{launch_id}-writer.proof").is_file()
                            successor.kill()
                            assert successor.wait(timeout=15) != 0
                    with start() as (successor, events, _, next_announcement):
                        assert assert_ready(next_announcement, read_only=False)["metadata_edit_enabled"]
                        assert next_announcement["launch_id"] not in identities
                        successor.stdin.close()
                        assert successor.wait(timeout=15) == 0
                        assert events.get(timeout=5) == {"event": "closed"}
            elif interrupted:
                old_launch = announced["launch_id"]
                retired = control / f"product-native-launch-{old_launch}-retired.json"
                if case == "abrupt-writer-corrupt":
                    proof = json.loads(writer_proof)
                    proof["consumed_file_id"] = "d" * 32
                    path.write_bytes(launch._canonical(proof))
                    compromised = path.read_bytes()
                    assert_read_only_start()
                    assert path.read_bytes() == compromised
                    assert not retired.exists()
                elif case in {"abrupt-writer-edited-unconfirmed", "abrupt-writer-edited-missing"}:
                    prefix = "additive" if additive else "primary"
                    first_edge = control / f"{prefix}-static-successor-{receipt.ready_marker_sha256}.json"
                    edge = json.loads(first_edge.read_bytes())
                    if case == "abrupt-writer-edited-missing":
                        withheld = first_edge.with_suffix(".withheld")
                        first_edge.rename(withheld)
                        assert_read_only_start()
                        assert not first_edge.exists() and json.loads(withheld.read_bytes()) == edge
                    else:
                        field = "primary_site_id" if additive else "next_static_sha256"
                        edge[field] = "19" if additive else "e" * 64
                        compromised = launch._canonical(edge)
                        first_edge.write_bytes(compromised)
                        assert_read_only_start()
                        assert first_edge.read_bytes() == compromised
                    assert not retired.exists()
                elif case == "abrupt-writer-sidecar":
                    sidecar = site_directory / "tasks.sqlite3-journal"
                    sidecar.write_bytes(b"synthetic unverified sidecar")
                    try:
                        with start() as (successor, _, _, next_announcement):
                            assert next_announcement == {
                                "event": "startup-blocked", "reason": "DATABASE_SIDECARS_REQUIRE_REVIEW",
                            }
                            assert successor.wait(timeout=15) == 1
                        assert sidecar.read_bytes() == b"synthetic unverified sidecar"
                        assert not retired.exists()
                    finally:
                        sidecar.unlink()
                elif intermediate_ping:
                    marker = control_temp / "park-intermediate-task"
                    marker.with_suffix(".target").write_text(json.dumps([int(target["device_id"]), int(target["address_id"])]))
                    with start("park-intermediate-task") as (rotating, _, intermediate_pid, _):
                        interim = marker.with_suffix(".launch").read_text(encoding="ascii")
                        assert interim != old_launch
                        intermediate_proof = control / f"product-native-launch-{interim}-handoff.proof"
                        proof = json.loads(intermediate_proof.read_bytes())
                        assert proof["origin"]["launch_id"] == proof["previous"]["launch_id"] == old_launch
                        assert not (control / f"product-native-launch-{interim}-handoff-ready.proof").exists()
                        original, = quick_ping_rows()
                        task_id, session_id = original[:2]
                        assert original[2] == "DISPATCH_CLAIMED"
                        with closing(sqlite3.connect(site_directory / "tasks.sqlite3")) as db:
                            assert db.execute("SELECT launch_id FROM quick_ping_runtime_origins WHERE task_id=? AND session_id=?",
                                              (task_id, session_id)).fetchone() == (interim,)
                        raw_dir = site_directory / "raw" / "quick_ping" / f"task-{task_id}-session-{session_id}"
                        original_raw = {path.name: path.read_bytes() for path in raw_dir.iterdir()}
                        assert original_raw["1.raw"] == b"intermediate writer synthetic probe"
                        receipt_sha = sha256(original_raw["1.receipt"]).hexdigest()
                        rotating.kill()
                        assert rotating.wait(timeout=15) != 0
                        assert not process_identity(intermediate_pid)
                    saved = intermediate_proof.read_bytes()
                    wrong = json.loads(saved)
                    wrong["previous"]["file_id"] = "e" * 32
                    malformed = launch._canonical(wrong)
                    intermediate_proof.write_bytes(malformed)
                    before = {path: path.read_bytes() for path in databases}
                    assert_read_only_start()
                    assert quick_ping_rows() == [original]
                    assert intermediate_proof.read_bytes() == malformed
                    assert all(path.read_bytes() == snapshot for path, snapshot in before.items())
                    assert {path.name: path.read_bytes() for path in raw_dir.iterdir()} == original_raw
                    assert not (control / f"product-native-launch-{interim}-retired.json").exists()
                    assert len(list(control.glob("*-consumed.proof"))) == 2
                    intermediate_proof.write_bytes(saved)
                    for attempt in range(2):
                        with start() as (successor, events, _, next_announcement):
                            assert assert_ready(next_announcement, read_only=False)["metadata_edit_enabled"]
                            current = next_announcement["launch_id"]
                            assert current not in {old_launch, interim}
                            if attempt == 0:
                                ready_proof = control / f"product-native-launch-{current}-handoff-ready.proof"
                                lineage = json.loads(ready_proof.read_bytes())
                                assert lineage["origin"]["launch_id"] == old_launch
                                assert lineage["previous"]["launch_id"] == interim
                            recovered, = quick_ping_rows()
                            with closing(sqlite3.connect(site_directory / "history.sqlite3")) as db:
                                history = db.execute("SELECT task_id,session_id,outcome FROM collection_history_index").fetchall()
                                facts = db.execute("SELECT count(*) FROM quick_ping_facts").fetchone()[0]
                            assert recovered == (*original[:2], "CANCELLED", *original[3:]), (recovered, history, facts)
                            assert history == [(task_id, session_id, "CANCELLED")]
                            assert facts == 0
                            assert {path.name: path.read_bytes() for path in raw_dir.iterdir()} == original_raw
                            proof_path, = control.glob(f"quick-ping-runtime-*-launch-{interim}-*-interrupted.proof")
                            assert json.loads(proof_path.read_bytes())["receipts"][0]["receipt_sha256"] == receipt_sha
                            with closing(http.client.HTTPConnection("127.0.0.1", next_announcement["port"], timeout=10)) as conn:
                                conn.request("GET", f"/api/v2/integer/quick-ping/history/{task_id}/raw?site_id={site_id}"
                                             f"&launch_id={current}&session_id={session_id}&probe_sequence=0"
                                             f"&receipt_sha256={receipt_sha}&prior_launch_id={interim}", headers=_HEADERS)
                                response = conn.getresponse()
                                downloaded = response.read()
                            assert response.status == 200 and downloaded == original_raw["1.raw"], (response.status, downloaded)
                            if attempt == 1:
                                status, result = post(next_announcement, "quick-ping/start", "launch_id", target)
                                assert status == 200 and result["facts"] == 3, result
                                retained, fresh = quick_ping_rows()
                                assert retained == recovered and fresh[0] > task_id and fresh[1] > session_id
                                assert fresh[2] == "COMPLETED"
                            successor.stdin.close()
                            assert successor.wait(timeout=15) == 0
                            assert events.get(timeout=5) == {"event": "closed"}
                    databases = {path: path.read_bytes() for path in databases}
                    assert retired.is_file() and path.read_bytes() == writer_proof
                    assert not (control / f"product-native-launch-{interim}-closed.proof").exists()
                else:
                    if rotating_writer:
                        for phase, retired_present, ticket_present, consumed_count in (
                            ("staged", False, True, 1), ("retired", True, False, 1),
                            ("published", True, True, 1), ("consumed", True, True, 2),
                        ):
                            with start(f"park-{phase}") as (rotating, _, _, _):
                                assert retired.exists() == retired_present
                                assert (control / launch._FILENAME).exists() == ticket_present
                                assert len(list(control.glob("*-consumed.proof"))) == consumed_count
                                rotating.kill()
                                assert rotating.wait(timeout=15) != 0
                            if phase == "published":
                                fixed = control / launch._FILENAME
                                proof, = control.glob("*-handoff.proof")
                                saved = proof.read_bytes()
                                withheld = proof.with_suffix(".withheld")
                                for alteration in ("missing", "invalid", "cross-site"):
                                    if alteration == "missing":
                                        proof.rename(withheld)
                                    elif alteration == "invalid":
                                        proof.write_bytes(b"synthetic malformed handoff")
                                    else:
                                        wrong = json.loads(saved)
                                        wrong["control_file_id"] = "e" * 32
                                        proof.write_bytes(launch._canonical(wrong))
                                    assert_read_only_start()
                                    assert json.loads(fixed.read_bytes())["kind"] == launch._RECOVERY_KIND
                                    assert len(list(control.glob("*-consumed.proof"))) == 1
                                    if alteration == "missing":
                                        withheld.rename(proof)
                                    else:
                                        proof.write_bytes(saved)
                        interim, = (proof.name.removeprefix("product-native-launch-").removesuffix("-consumed.proof")
                                   for proof in control.glob("*-consumed.proof") if old_launch not in proof.name)
                        (control_temp / "park-consumed").unlink()
                        with start("park-consumed") as (rotating, _, _, _):
                            consumed_launches = {
                                proof.name.removeprefix("product-native-launch-").removesuffix("-consumed.proof")
                                for proof in control.glob("*-consumed.proof")
                            }
                            assert {old_launch, interim} < consumed_launches and len(consumed_launches) == 3
                            bridge, = consumed_launches - {old_launch, interim}
                            rotating.kill()
                            assert rotating.wait(timeout=15) != 0
                        bridge_proof = control / f"product-native-launch-{bridge}-handoff.proof"
                        bridge_evidence = json.loads(bridge_proof.read_bytes())
                        assert bridge_evidence["previous"]["launch_id"] == interim
                        assert bridge_evidence["origin"]["launch_id"] == old_launch
                        interim_proof = control / f"product-native-launch-{interim}-handoff.proof"
                        saved = interim_proof.read_bytes()
                        wrong = json.loads(saved)
                        wrong["previous"]["file_id"] = "e" * 32
                        interim_proof.write_bytes(launch._canonical(wrong))
                        assert_read_only_start()
                        assert not (control / f"product-native-launch-{bridge}-retired.json").exists()
                        assert len(list(control.glob("*-consumed.proof"))) == 3
                        interim_proof.write_bytes(saved)
                    restart_ids = []
                    for _ in range(2):
                        with start() as (successor, events, _, next_announcement):
                            ready = assert_ready(next_announcement, read_only=False)
                            assert ready["metadata_edit_enabled"] is True
                            assert next_announcement["launch_id"] not in {old_launch, wire["launch_id"], *restart_ids}
                            restart_ids.append(next_announcement["launch_id"])
                            if rotating_writer:
                                ready_proof = control / f"product-native-launch-{restart_ids[-1]}-handoff-ready.proof"
                                assert json.loads(ready_proof.read_bytes())["origin"]["launch_id"] == (
                                    old_launch if len(restart_ids) == 1 else restart_ids[-2]
                                )
                            if rotating_writer and len(restart_ids) == 1:
                                origin, = quick_ping_rows()
                                assert origin[:2] == original_task[:2] and origin[3:] == original_task[3:]
                                assert origin[2] == "CANCELLED"
                                proof, = control.glob(f"quick-ping-runtime-*-launch-{old_launch}-*-interrupted.proof")
                                interrupted_ping = json.loads(proof.read_bytes())
                                assert interrupted_ping["receipts"] == []
                                assert (interrupted_ping["task_id"], interrupted_ping["session_id"]) == origin[:2]
                                status, result = post(next_announcement, "quick-ping/start", "launch_id", target)
                                assert status == 200 and result["facts"] == 3, result
                                original_final, new_task = quick_ping_rows()
                                assert original_final == origin
                                assert new_task[0] > origin[0] and new_task[1] > origin[1]
                                assert new_task[2:] == ("COMPLETED", *origin[3:])
                                with closing(sqlite3.connect(site_directory / "history.sqlite3")) as db:
                                    facts = db.execute("""SELECT task_id, session_id, site_id, device_id, address_id,
                                                                launch_id, receipt_sha256
                                                         FROM quick_ping_facts ORDER BY probe_sequence""").fetchall()
                                assert [fact[:-1] for fact in facts] == [
                                    (*new_task[:2], site_id, int(target["device_id"]), int(target["address_id"]), restart_ids[-1]),
                                ] * 3
                                raw = site_directory / "raw" / "quick_ping" / f"task-{new_task[0]}-session-{new_task[1]}"
                                for sequence, fact in enumerate(facts, start=1):
                                    payload = (raw / f"{sequence}.raw").read_bytes()
                                    receipt_bytes = (raw / f"{sequence}.receipt").read_bytes()
                                    assert payload and sha256(payload).hexdigest() == json.loads(receipt_bytes)["raw_sha256"]
                                    assert sha256(receipt_bytes).hexdigest() == fact[-1]
                                databases = {path: path.read_bytes() for path in databases}
                                successor.kill()
                                assert successor.wait(timeout=15) != 0
                                continue
                            if rotating_writer:
                                assert quick_ping_rows() == [origin, new_task]
                            successor.stdin.close()
                            assert successor.wait(timeout=15) == 0
                            assert events.get(timeout=5) == {"event": "closed"}
                    assert retired.is_file()
                    assert path.read_bytes() == writer_proof
                assert not (control / f"product-native-launch-{old_launch}-closed.proof").exists()
                recovered = case in {"abrupt-writer", "abrupt-writer-edited", "abrupt-writer-rotation"}
                expected_consumed = 5 if rotating_writer else 4 if intermediate_ping else 3 if recovered else 1
                assert len(list(control.glob("*-consumed.proof"))) == expected_consumed
                expected_closed = 1 if rotating_writer else 2 if recovered or intermediate_ping else 0
                assert len(list(control.glob("*-closed.proof"))) == expected_closed
            else:
                assert len(list(control.glob("*-consumed.proof"))) == 1
                assert len(list(control.glob("*-closed.proof"))) == (0 if case == "abrupt" else 1)
    finally:
        if case == "junction" and runtime.is_junction():
            runtime.rmdir()
    assert all(path.read_bytes() == snapshot for path, snapshot in databases.items())
    assert all(path.read_bytes() == snapshot for path, snapshot in primary_before.items())


def test_pending_quick_ping_grant_cannot_be_rebound_even_if_launch_closed(facts_trial, tmp_path, monkeypatch):
    from test_v2_product_quick_ping_completion_preallocate import _fixture
    from netconsole.backend import v2_product_quick_ping_completion_stage as completion
    f = _fixture(facts_trial, tmp_path / "NetConsole-V2-Operator", monkeypatch)
    with completion._protected_profile(f.profile) as control, ExitStack() as held:
        closed = Event()
        site = _ReadOnlySite(f.tasks.parent, f.receipt.site_id, closed)
        try:
            with pytest.raises(ValueError, match="completed task"):
                rotation._spent_grants(f.selection, f.receipt, control, held, site, f.approved.launch_id)
        finally:
            closed.set()
    f.facts.publish_verified_quick_ping_completion(
        f.approved, f.proof(losses=(1,)), current_launch_id=f.approved.launch_id,
    )
    original = f.dispatch_file.read_bytes()
    with completion._protected_profile(f.profile) as control, ExitStack() as held:
        ended = Event()
        try:
            rotation._spent_grants(f.selection, f.receipt, control, held,
                                   _ReadOnlySite(f.tasks.parent, f.receipt.site_id, ended), f.approved.launch_id)
        finally:
            ended.set()
    assert f.dispatch_file.read_bytes() == original


from test_v2_persistent_collector_lease import enrolled as enrolled, facts_trial as facts_trial, quick_ping as quick_ping  # noqa: E402
