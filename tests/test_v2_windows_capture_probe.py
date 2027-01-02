"""Native identity, private writer, and isolated Raw receipt composition tests."""
import os
from pathlib import Path
import subprocess

import pytest

from netconsole.storage import v2_windows_capture_probe as probe


@pytest.fixture
def capture(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "repository_workspace_root", lambda: tmp_path)
    run = tmp_path / "test-data" / "NetConsole" / "_runs" / "test-task" / "test-run"
    active = run / "active"
    active.mkdir(parents=True)
    root = run / "v2-capture"
    scope = "a" * 64
    stream = root / scope
    stream.mkdir(parents=True)
    (stream / "1.raw").write_bytes(b"synthetic-syslog")
    for key, value in {
        "NETCONSOLE_DATA_ROOT": str(active), "NETCONSOLE_RUNTIME_MODE": "test",
        "NETCONSOLE_STORAGE_MODE": "isolated_test", "NETCONSOLE_COLLECTION_MODE": "disabled",
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
    }.items():
        monkeypatch.setenv(key, value)
    return root, scope, stream


def test_capture_probe_has_no_production_write_path(capture, monkeypatch):
    root, scope, _ = capture
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    with pytest.raises(ValueError, match="isolated Windows TEST"):
        with probe.probe_existing_windows_capture(root, scope):
            pytest.fail("unexpected capture access")


@pytest.mark.skipif(os.name != "nt", reason="requires Windows NTFS")
def test_native_probe_pins_run_and_returns_stable_ids(capture):
    root, scope, stream = capture
    renamed = root.with_name("moved")
    with probe.probe_existing_windows_capture(root, scope, leaf="1.raw") as identity:
        assert identity.volume and len(identity.stream_id) == len(identity.leaf_id or b"") == 16
        assert identity.stream_id != identity.leaf_id
        with pytest.raises(OSError) as exc:
            root.rename(renamed)
        assert exc.value.winerror == 32
        assert (stream / "1.raw").read_bytes() == b"synthetic-syslog"
    with probe.probe_existing_windows_capture(root, scope, leaf="1.raw") as again:
        assert again == identity
    root.rename(renamed)
    assert (renamed / scope / "1.raw").is_file()


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows file handles")
def test_finite_collection_pins_rollback_headers_on_real_windows_handles(capture):
    from contextlib import ExitStack, closing
    from threading import Event
    from types import SimpleNamespace
    import sqlite3

    from netconsole.backend.v2_product_finite_collection_readback import pin_collection_indexes
    from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite

    directory, _, _ = capture
    for domain in ("tasks", "history"):
        path = directory / f"{domain}.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE site_meta(site_id, domain, version)")
            db.execute("INSERT INTO site_meta VALUES (1, ?, ?)", (domain, _SCHEMA_VERSION))
            db.execute("CREATE TABLE payload(data BLOB)")
            db.execute("INSERT INTO payload VALUES (zeroblob(131072))")
        assert path.stat().st_size > 64 * 1024

    api = probe._Win32()
    site = _ReadOnlySite(directory, 1, Event())
    with ExitStack() as held:
        _, root_id = api.open_checked(directory, held, directory=True)
        root = SimpleNamespace(api=api, acl=SimpleNamespace(check=lambda *_a, **_kw: None),
                               file_id=bytes(root_id.file_id).hex(), volume_id=f"{int(root_id.volume):016x}")
        forbidden = {root.file_id}
        expected = pin_collection_indexes(root, site, held, forbidden_ids=forbidden)
        assert len(set(expected) | forbidden) == 3
        assert pin_collection_indexes(root, site, held, forbidden_ids=forbidden, expected=expected) == expected
        handle, _ = api.open_checked(directory / "tasks.sqlite3", held, directory=False, pinned_index=True)
        with pytest.raises(ValueError, match="exceeds its read limit"):
            api.read_snapshot(handle, 100)


@pytest.mark.skipif(os.name != "nt", reason="requires Windows NTFS")
def test_native_probe_rejects_shared_or_invalid_paths(capture):
    root, scope, stream = capture
    other = stream / "another"
    os.link(stream / "1.raw", other)
    with pytest.raises(ValueError, match="link count"):
        with probe.probe_existing_windows_capture(root, scope, leaf="1.raw"):
            pytest.fail("linked file accepted")
    with pytest.raises(ValueError, match="invalid capture"):
        with probe.probe_existing_windows_capture(root, scope, leaf="1.raw:alternate"):
            pytest.fail("alternate stream accepted")
    with pytest.raises(ValueError, match="one TEST run"):
        with probe.probe_existing_windows_capture(root.parent, scope):
            pytest.fail("non-capture target accepted")


@pytest.mark.skipif(os.name != "nt", reason="requires Windows NTFS")
def test_native_probe_rejects_intermediate_junction(capture):
    root, scope, stream = capture
    replacement = root.with_name("separate")
    root.rename(replacement)
    created = subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(root), str(replacement)],
        capture_output=True, check=False,
    )
    if created.returncode != 0:
        pytest.skip("cannot create junction in isolated TEST fixture")
    try:
        assert (root / stream.name / "1.raw").is_file()
        with pytest.raises(ValueError, match="alias"):
            with probe.probe_existing_windows_capture(root, scope, leaf="1.raw"):
                pytest.fail("junction accepted")
    finally:
        root.rmdir()
    assert (replacement / scope / "1.raw").is_file()


@pytest.mark.skipif(os.name != "nt", reason="requires Windows NTFS and its native access checks")
def test_private_windows_capture_checks_same_handle_owner_dacl(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "repository_workspace_root", lambda: tmp_path)
    run = tmp_path / "test-data" / "NetConsole" / "_runs" / "acl-task" / "acl-run"
    run.mkdir(parents=True)
    root = run / "v2-capture"
    active = run / "active"
    scope = "c" * 64
    stream = root / scope

    def set_fixture_acl(path, *, wide=False):
        # Only the fixture's own path is modified. Do not depend on an
        # interactive PowerShell profile or an optional PowerShell module.
        import ctypes
        from ctypes import wintypes

        native = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        owner = probe._PrivateCaptureAcl()._owner
        convert = native.ConvertStringSecurityDescriptorToSecurityDescriptorW
        convert.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
        ]
        convert.restype = wintypes.BOOL
        apply_acl = native.SetFileSecurityW
        apply_acl.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
        apply_acl.restype = wintypes.BOOL
        free = kernel.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
        descriptor = ctypes.c_void_p()
        propagation = "OICI" if path.is_dir() else ""
        everyone = "(A;;FR;;;WD)" if wide else ""
        sddl = f"D:P(A;{propagation};FA;;;{owner}){everyone}"
        if not convert(sddl, 1, ctypes.byref(descriptor), None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            flags = 4 | 0x80000000  # protected DACL on the owned fixture only
            if not apply_acl(str(path), flags, descriptor):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            free(descriptor)

    set_fixture_acl(run)
    active.mkdir()
    stream.mkdir(parents=True)
    leaf = stream / "1.raw"
    leaf.write_bytes(b"synthetic and never read by the ACL probe")
    for key, value in {
        "NETCONSOLE_DATA_ROOT": str(active), "NETCONSOLE_RUNTIME_MODE": "test",
        "NETCONSOLE_STORAGE_MODE": "isolated_test", "NETCONSOLE_COLLECTION_MODE": "disabled",
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
    }.items():
        monkeypatch.setenv(key, value)
    with probe.probe_private_windows_capture(root, scope, leaf="1.raw") as result:
        assert result.volume and result.leaf_id and result.leaf_id != result.stream_id

    with probe.open_private_windows_test_raw(root, scope) as writer:
        assert writer.read() == b"synthetic and never read by the ACL probe"
        assert writer.write(b"-appended") == len(b"-appended")
        os.fsync(writer.fileno())
        with pytest.raises(OSError) as busy:
            with probe.open_private_windows_test_raw(root, scope):
                pytest.fail("a second writer obtained the same Raw object")
        assert busy.value.winerror == 32
    assert leaf.read_bytes().endswith(b"-appended")
    with probe.open_private_windows_test_raw(root, scope) as reopened:
        assert reopened.read().endswith(b"-appended")

    _assert_native_writer_receipt_composition(root)
    _assert_native_heartbeat_receipt(root)
    _assert_native_quick_ping_receipt(root)
    _assert_native_finite_quick_ping(root, active)
    _assert_native_factory_quick_ping(root, set_fixture_acl, monkeypatch)
    _assert_native_detached_shadow(root, set_fixture_acl, monkeypatch)
    _assert_native_product_receiver(root, active)
    _assert_native_receiver_process_interruption(tmp_path, root, active)
    _assert_crash_snapshot_guard(tmp_path, root, set_fixture_acl)

    set_fixture_acl(leaf, wide=True)
    with pytest.raises(ValueError, match="unrelated identity"):
        with probe.probe_private_windows_capture(root, scope, leaf="1.raw"):
            pytest.fail("Everyone must not have access to a private capture")
    # The metadata-only diagnostic remains intentionally separate.
    with probe.probe_existing_windows_capture(root, scope, leaf="1.raw") as result:
        assert result.leaf_id

    # Start from a separate, newly inherited directory. SetFileSecurityW does
    # not reliably clear an already protected descriptor on this TEST host.
    inherited_run = run.with_name("inherited-run")
    inherited_root = inherited_run / "v2-capture"
    (inherited_run / "active").mkdir(parents=True)
    (inherited_root / scope).mkdir(parents=True)
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(inherited_run / "active"))
    with pytest.raises(ValueError, match="protected from inheritance"):
        with probe.probe_private_windows_capture(inherited_root, scope):
            pytest.fail("a TEST run must not inherit the outer directory's policy")



def _assert_native_writer_receipt_composition(root):
    from contextlib import closing

    from netconsole.core.database import Database
    from netconsole.core.v2_collection_engine import Capture, Received
    from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
    from netconsole.storage.v2_syslog_test_segment import TestSyslogReceiptSegment

    key = StreamKey(*(f"00000000-0000-4000-8000-00000000000{i}" for i in range(1, 5)))
    payload = b"<31>isolated native handle Syslog fixture"
    item = Received(
        ObservationKey(key, 1), "syslog_udp_application", 1,
        Capture(payload, CaptureFormat.SYSLOG_APPLICATION_BYTES, TargetRole.UNKNOWN), 124,
    )
    scope = "d" * 64
    stream = root / scope
    stream.mkdir()
    raw_path = stream / "1.raw"
    raw_path.touch(exist_ok=False)
    index = stream / "receipts.sqlite3"
    with closing(Database(index).connect()) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    for reopen in (False, True):
        assert index.is_file()
        with (
            probe.open_private_windows_test_raw(root, scope) as raw,
            closing(Database(index).connect()) as db,
        ):
            db.row_factory = None
            db.execute("PRAGMA synchronous=FULL")
            segment = TestSyslogReceiptSegment(raw, db, key)
            proof = segment.persist(item)
            assert proof.key == item.key and proof.raw.byte_length == len(payload)
            assert proof.replayed is reopen
            if reopen:
                (observed,) = segment.replay_sealed()
                assert observed.received == item and observed.receipt.raw == proof.raw
            else:
                segment.seal(1)
    assert raw_path.read_bytes() == payload



def _assert_native_product_receiver(root, active):
    import socket
    import time
    from contextlib import closing
    from dataclasses import replace
    from hashlib import sha256

    from netconsole.core.database import Database
    from netconsole.core.v2_collection_engine import CollectionMode
    from netconsole.services.ground_unattended.syslog_runtime import SyslogUdpReceiver
    from netconsole.services.ground_unattended.syslog_v2 import SyslogV2Capture, _WindowsTestSyslogSink
    from netconsole.storage.v2_syslog_crash_verifier import verify_pinned_closed_windows_test_syslog

    site = "00000000-0000-4000-8000-000000000007"
    suite_payload = b"<31>actual receiver on private Windows loopback"
    second_payload = b"<30>distinct frame on private Windows loopback"
    args = dict(
        run_id="v2run_" + "5" * 32, run_date="2026-12-20", active_dir=active, listen_host="127.0.0.1",
        listen_port=0, queue_capacity=100, flush_records=1, flush_interval_seconds=0.1,
        event_batch_size=1, event_batch_interval_seconds=0.1, tcp_enabled=False,
    )
    for expected in (True, False):
        slot = ("e" if expected else "f") * 64
        stream_dir = root / slot
        stream_dir.mkdir()
        raw_path = stream_dir / "1.raw"
        raw_path.touch(exist_ok=False)
        with closing(Database(stream_dir / "receipts.sqlite3").connect()) as index:
            assert index.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        with (
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender,
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other,
        ):
            sender.bind(("127.0.0.1", 0))
            other.bind(("127.0.0.1", 0))
            with _WindowsTestSyslogSink(root, slot, "site", site, args["run_id"], sender) as sink:
                receiver = SyslogUdpReceiver(
                    repository=object(), site_id="site",
                    v2_capture=SyslogV2Capture("site", site, sink, CollectionMode.COLLECT_ONLY),
                )
                with pytest.raises(PermissionError, match="ephemeral UDP"):
                    receiver.start(**(args | {"tcp_enabled": True}))
                with pytest.raises(PermissionError, match="ephemeral UDP"):
                    receiver.start(**(args | {"listen_port": 5514}))
                registration = receiver.start(**args)
                assert registration is not None
                assert receiver.start(**args) == registration
                # The real receiver holds the Raw writer until it has drained.
                with pytest.raises(OSError) as busy:
                    probe.read_private_windows_test_crash_snapshot(root, slot)
                assert busy.value.winerror == 32
                with pytest.raises(ValueError, match="closed seal"):
                    sink.read_closed_witness()
                payloads = (suite_payload, second_payload) if expected else (suite_payload,)
                for body in payloads:
                    (sender if expected else other).sendto(body, registration.address)
                try:
                    deadline = time.monotonic() + 3
                    while not (receiver._v2_persisted == len(payloads) or receiver._v2_capture_failed) and time.monotonic() < deadline:
                        time.sleep(0.005)
                finally:
                    outcome = receiver.stop(timeout_seconds=2)
                assert outcome["success"] and outcome["udp_port_released"] and outcome["received_count"] == len(payloads)
                if expected:
                    assert outcome["data_complete"] and outcome["v2_raw_persisted"] == len(payloads)
                    sink.seal_after_stop(outcome, len(payloads))
                else:
                    assert not outcome["data_complete"] and outcome["v2_raw_persisted"] == 0
                    with pytest.raises(ValueError, match="drain is not confirmed"):
                        sink.seal_after_stop(outcome, 1)
            if expected:
                stream = registration.stream_for_peer(sender.getsockname())
                index_path = stream_dir / "receipts.sqlite3"
                files_before = {entry.name: entry.read_bytes() for entry in stream_dir.iterdir()}
                assert set(files_before) == {"1.raw", "receipts.sqlite3"}
                result = sink.read_closed_witness()
                assert result.summary.confirmed_count == result.summary.sealed_count == 2
                assert result.witnesses is not None
                assert [w.payload for w in result.witnesses] == list(payloads)
                _assert_native_ground_syslog_completion(sink, site, args["run_id"])
                assert [w.key.sequence for w in result.witnesses] == [1, 2]
                assert all(w.key.stream == stream and w.scope.peer_port == sender.getsockname()[1] for w in result.witnesses)
                assert all(w.scope.site_alias == "site" and w.scope.run_id == args["run_id"] for w in result.witnesses)
                assert {entry.name: entry.read_bytes() for entry in stream_dir.iterdir()} == files_before
                pin = sink.pin_closed_witness()
                assert pin.content_sha256 == tuple(
                    sha256(files_before[name]).hexdigest() for name in ("1.raw", "receipts.sqlite3")
                )
                assert verify_pinned_closed_windows_test_syslog(root, pin) == result
                wrong_digest = replace(pin, content_sha256=(pin.content_sha256[0], "f" * 64))
                with pytest.raises(ValueError, match="pair content pin mismatch"):
                    verify_pinned_closed_windows_test_syslog(root, wrong_digest)
                original = files_before[index_path.name]
                index_path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
                try:
                    with pytest.raises(ValueError, match="pair content pin mismatch"):
                        verify_pinned_closed_windows_test_syslog(root, pin)
                finally:
                    index_path.write_bytes(original)
                assert verify_pinned_closed_windows_test_syslog(root, pin) == result
                sidecar = stream_dir / "receipts.sqlite3-wal"
                sidecar.touch()
                try:
                    with pytest.raises(ValueError, match="without sidecars"):
                        sink.read_closed_witness()
                    assert sidecar.read_bytes() == b""
                    assert index_path.read_bytes() == files_before[index_path.name]
                finally:
                    sidecar.unlink()
                # Identical bytes at the same name are not the enrolled file.
                retired = root / "retired-syslog-test-raw"
                raw_path.rename(retired)
                try:
                    raw_path.write_bytes(files_before[raw_path.name])
                    with pytest.raises(ValueError, match="enrolled file identity changed"):
                        sink.read_closed_witness()
                    assert raw_path.read_bytes() == retired.read_bytes()
                finally:
                    if raw_path.exists():
                        raw_path.unlink()
                    retired.rename(raw_path)
            else:
                with pytest.raises(ValueError, match="closed seal"):
                    sink.read_closed_witness()
                with pytest.raises(ValueError, match="closed seal"):
                    sink.pin_closed_witness()
                assert raw_path.read_bytes() == b""



def _assert_native_ground_syslog_completion(sink, site_uuid, run_id):
    from hashlib import sha256

    from netconsole.core.v2_collection_engine import CollectionMode, SegmentState
    from netconsole.models.api.ground_unattended import (
        GroundModeProgressDTO, GroundModeRunStatusDTO, GroundModeSourceProgressDTO,
    )
    from netconsole.services.v2_ground_run_registry import _encode, verify_windows_test_ground_syslog_completion

    def make_row(count=2, *, state="COMPLETED"):
        seal = SegmentState.SEALED if count else None
        progress = GroundModeProgressDTO(
            received=count, persisted=count, parsed=0, projected=0, failed=0,
            duplicate_raw_receipts=0, last_issue=None, raw_segment_state=seal,
            source_counts=[GroundModeSourceProgressDTO(
                name="syslog", received=count, persisted=count, failed=0, raw_segment_state=seal,
            )],
        )
        return GroundModeRunStatusDTO(
            mode=CollectionMode.COLLECT_ONLY, site_id="site", run_id=run_id, state=state, progress=progress,
        )

    def verify(row, *, authority=site_uuid, digest=None):
        ledger = _encode({row.run_id: row})
        return verify_windows_test_ground_syslog_completion(
            ledger, digest or sha256(ledger).hexdigest(),
            authority_site=authority, site="site", run_id=run_id, owner=sink,
        )

    assert verify(make_row()) == make_row()
    with pytest.raises(ValueError, match="explicit pinned"):
        verify(make_row(), digest="f" * 64)
    with pytest.raises(ValueError, match="completed Ground"):
        verify(make_row(state="RUNNING"))
    with pytest.raises(ValueError, match="positive single Syslog"):
        verify(make_row(0))
    with pytest.raises(ValueError, match="all sealed Syslog receipts"):
        verify(make_row(1))
    with pytest.raises(ValueError, match="outside the enrolled Syslog scope"):
        verify(make_row(), authority="00000000-0000-4000-8000-000000000008")


def _assert_native_receiver_process_interruption(workspace, root, active):
    import hashlib
    import json
    import os
    import sys
    from contextlib import closing

    from netconsole.core.database import Database
    from netconsole.core.v2_identity_contract import StreamKey
    from netconsole.storage.v2_syslog_crash_verifier import verify_windows_test_crash_receipts

    payload = b"<31>interrupted Windows receiver"
    index_name = "receipts.sqlite3"
    for phase, slot, receipt_count in (
        ("before-fsync", "1" * 64, 0), ("after-fsync", "2" * 64, 0), ("after-confirm", "3" * 64, 1),
    ):
        stream = root / slot
        stream.mkdir()
        (stream / "1.raw").touch(exist_ok=False)
        with closing(Database(stream / index_name).connect()) as index:
            assert index.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        child_env = os.environ.copy()
        src = str(Path(__file__).resolve().parents[1] / "src")
        child_env["PYTHONPATH"] = src + os.pathsep + child_env.get("PYTHONPATH", "")
        result = subprocess.run(
            [
                sys.executable, "-c",
                "import sys; from tests.test_v2_windows_capture_probe import _run_native_receiver_crash;"
                " _run_native_receiver_crash(*sys.argv[1:])",
                str(workspace), str(root), str(active), slot, phase,
            ],
            cwd=Path(__file__).resolve().parents[1], env=child_env, capture_output=True, timeout=15,
        )
        assert result.returncode == 17, result.stderr.decode(errors="replace")
        markers = [
            json.loads(line.removeprefix("NATIVE_SYSLOG_CRASH "))
            for line in result.stdout.decode().splitlines() if line.startswith("NATIVE_SYSLOG_CRASH ")
        ]
        assert len(markers) == 1
        marker = markers[0]
        assert marker["phase"] == phase and marker["slot"] == slot and marker["acknowledged"] == 0
        assert marker["transaction"] is (phase != "after-confirm")

        # Quarantined originals must not be altered to make the test pass.
        captured = probe.read_private_windows_test_crash_snapshot(root, slot)
        files = dict(captured.files)
        assert captured.volume and captured.stream_id and len(captured.file_ids) == len(files)
        assert len({identity for _, identity in captured.file_ids}) == len(files)
        assert {child.name: child.read_bytes() for child in stream.iterdir()} == files
        assert f"{index_name}-wal" in files and f"{index_name}-shm" in files
        assert files["1.raw"] == payload  # Observed after process exit, not proof of power-loss durability.
        verified = verify_windows_test_crash_receipts(root, slot, StreamKey(**marker["stream"]))
        assert verified.confirmed_count == receipt_count
        assert verified.confirmed_bytes == len(payload) * receipt_count
        assert verified.unconfirmed_raw_bytes == len(payload) * (1 - receipt_count)
        assert verified.sealed_count is None
        with pytest.raises(ValueError, match="unverified sidecars"):
            with probe.open_private_windows_test_receipt_index(root, slot):
                pytest.fail("unverified interrupted index unexpectedly opened")
        assert {child.name: child.read_bytes() for child in stream.iterdir()} == files

        # A disposable independent copy lets SQLite interpret WAL commits for the
        # fixture; this is evidence, not authorization to recover the originals.
        forensic = workspace / ("forensic-" + phase)
        forensic.mkdir()
        for name in (index_name, index_name + "-wal", index_name + "-shm"):
            (forensic / name).write_bytes(files[name])
        with closing(Database(forensic / index_name).connect_readonly()) as copied:
            scope, sealed_count = copied.execute("SELECT scope, sealed_count FROM test_syslog_segment").fetchone()
            assert json.loads(scope) == marker["stream"] and sealed_count is None
            rows = copied.execute("SELECT sequence, offset, size, digest FROM test_syslog_receipt").fetchall()
            expected = [(1, 0, len(payload), hashlib.sha256(payload).hexdigest())] if receipt_count else []
            assert [tuple(row) for row in rows] == expected
            if phase == "after-confirm":
                encoded, = copied.execute("SELECT witness FROM test_syslog_receipt").fetchone()
                witness = json.loads(encoded)["scope"]
                assert witness["version"] == 2 and witness["site_alias"] == "demo"
                assert witness["run_id"] == "syslog_win_interrupted"
                assert (witness["peer_ip"], witness["peer_port"]) == ("127.0.0.1", marker["peer_port"])
                assert witness["stream"] == marker["stream"] and witness["peer_receive_sequence"] == 1
                assert witness["raw_sha256"] == hashlib.sha256(payload).hexdigest()
        assert {child.name: child.read_bytes() for child in stream.iterdir()} == files
        if phase == "after-confirm":
            _assert_native_crash_product_readback(root, active, slot, StreamKey(**marker["stream"]), verified)
            assert {child.name: child.read_bytes() for child in stream.iterdir()} == files


def _run_native_receiver_crash(workspace_text, root_text, active_text, slot, phase):
    import json
    import socket
    import time
    from contextlib import contextmanager
    from dataclasses import asdict
    from threading import current_thread

    from netconsole.core.v2_collection_engine import CollectionMode
    from netconsole.services.ground_unattended.syslog_runtime import SyslogUdpReceiver
    from netconsole.services.ground_unattended.syslog_v2 import SyslogV2Capture, _WindowsTestSyslogSink
    from netconsole.storage.v2_syslog_test_segment import TestSyslogReceiptSegment

    workspace, root, active = map(Path, (workspace_text, root_text, active_text))
    probe.repository_workspace_root = lambda: workspace
    site = "00000000-0000-4000-8000-000000000007"
    run = "syslog_win_interrupted"
    site_alias = "demo" if phase == "after-confirm" else "site"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.bind(("127.0.0.1", 0))
        with _WindowsTestSyslogSink(root, slot, site_alias, site, run, sender) as sink:
            receiver = SyslogUdpReceiver(
                repository=object(), site_id=site_alias,
                v2_capture=SyslogV2Capture(site_alias, site, sink, CollectionMode.COLLECT_ONLY),
            )
            registration = receiver.start(
                run_id=run, run_date="2026-12-20", active_dir=active, listen_host="127.0.0.1",
                listen_port=0, queue_capacity=100, flush_records=1, flush_interval_seconds=0.1,
                event_batch_size=1, event_batch_interval_seconds=0.1,
            )
            assert registration is not None
            stream = registration.stream_for_peer(sender.getsockname())
            raw_fd = sink._raw.fileno()
            native_sync = os.fsync
            original_transaction = TestSyslogReceiptSegment._transaction

            def exit_at_phase():
                assert current_thread() is receiver._recv_thread
                print("NATIVE_SYSLOG_CRASH " + json.dumps({
                    "phase": phase, "slot": slot, "stream": asdict(stream), "peer_port": sender.getsockname()[1],
                    "acknowledged": receiver._v2_persisted, "transaction": sink._db.in_transaction,
                }), flush=True)
                os._exit(17)

            def fsync(fd):
                if fd == raw_fd and phase == "before-fsync":
                    exit_at_phase()
                native_sync(fd)
                if fd == raw_fd and phase == "after-fsync":
                    exit_at_phase()

            @contextmanager
            def transaction(segment):
                with original_transaction(segment):
                    yield
                if phase == "after-confirm" and segment is sink._segment:
                    exit_at_phase()

            os.fsync = fsync
            TestSyslogReceiptSegment._transaction = transaction
            try:
                sender.sendto(b"<31>interrupted Windows receiver", registration.address)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not receiver._v2_capture_failed:
                    time.sleep(0.01)
            finally:
                receiver.stop(timeout_seconds=2)
                os.fsync = native_sync
                TestSyslogReceiptSegment._transaction = original_transaction
            raise AssertionError("Windows receiver did not reach the selected interruption point")


def _assert_native_crash_product_readback(root, active, slot, stream, verified):
    from dataclasses import asdict, replace
    from uuid import uuid4
    from fastapi.testclient import TestClient
    from netconsole.application.rail_transit.v2_windows_local_syslog_crash import (
        LocalTestSyslogCrashRegistration, WindowsLocalSyslogCrashOwner,
    )
    from netconsole.backend.api.main import create_app
    from netconsole.core.paths import PathResolver
    from netconsole.core.runtime_mode import RuntimeMode

    token = "T" * 48
    url = "/api/v2/test/syslog/crash-evidence"
    owner = WindowsLocalSyslogCrashOwner(
        LocalTestSyslogCrashRegistration(root, "demo", "syslog_win_interrupted", slot, stream)
    )
    paths = PathResolver(root.parent / "app", active)
    app = create_app(RuntimeMode.TEST, paths=paths, desktop_session_token=token, local_test_syslog_crash_owner=owner)
    before = probe.read_private_windows_test_crash_snapshot(root, slot)
    with TestClient(app) as client:
        assert client.get(url).status_code == 401
        response = client.get(url, headers={"x-netconsole-session": token})
        assert response.status_code == 200 and response.json() == asdict(verified)
        assert response.headers["Cache-Control"] == "no-store"
    mismatch = WindowsLocalSyslogCrashOwner(LocalTestSyslogCrashRegistration(
        root, "demo", "syslog_win_interrupted", slot, replace(stream, generation_id=str(uuid4())),
    ))
    wrong = create_app(RuntimeMode.TEST, paths=paths, desktop_session_token=token, local_test_syslog_crash_owner=mismatch)
    with TestClient(wrong) as client:
        result = client.get(url, headers={"x-netconsole-session": token})
        assert result.status_code == 503 and result.json() == {"detail": "Syslog crash evidence unavailable"}
    after = probe.read_private_windows_test_crash_snapshot(root, slot)
    assert after == before


def _assert_crash_snapshot_guard(workspace, root, set_acl):
    slot = "7" * 64
    stream = root / slot
    stream.mkdir()
    members = {"1.raw": b"fixture Raw", "receipts.sqlite3": b"fixture index"}
    for name, data in members.items():
        (stream / name).write_bytes(data)
    with pytest.raises(ValueError, match="exact files and a WAL"):
        probe.read_private_windows_test_crash_snapshot(root, slot)

    wal = stream / "receipts.sqlite3-wal"
    external = workspace / "synthetic outside-WAL fixture"
    external.write_bytes(b"byte-addressable fixture, deliberately not real WAL")
    os.link(external, wal)
    with pytest.raises(ValueError, match="type, alias, or link count"):
        probe.read_private_windows_test_crash_snapshot(root, slot)
    wal.unlink()  # A deliberately created alias in this fixture, not interrupted source data.
    tested_wal = b"arbitrary raw evidence, including a partial tail"
    wal.write_bytes(tested_wal)
    members[wal.name] = tested_wal
    assert dict(probe.read_private_windows_test_crash_snapshot(root, slot).files) == members  # No SHM required.
    extra = stream / "receipts.sqlite3-journal"
    extra.touch()
    with pytest.raises(ValueError, match="exact files and a WAL"):
        probe.read_private_windows_test_crash_snapshot(root, slot)
    extra.unlink()
    set_acl(wal, wide=True)
    with pytest.raises(ValueError, match="unrelated identity"):
        probe.read_private_windows_test_crash_snapshot(root, slot)
    set_acl(wal)
    with wal.open("r+b") as writer:
        writer.truncate(probe._CRASH_REQUIRED[wal.name] + 1)
    with pytest.raises(ValueError, match="exceeds its read limit"):
        probe.read_private_windows_test_crash_snapshot(root, slot)

def _assert_native_heartbeat_receipt(root):
    from contextlib import closing
    from uuid import UUID

    from netconsole.core.database import Database
    from netconsole.core.v2_collection_engine import Capture, Received
    from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
    from netconsole.core.v2_heartbeat_shard_contract import heartbeat_shard_source
    from netconsole.storage.v2_windows_heartbeat_test_storage import (
        heartbeat_windows_test_scope,
        open_private_windows_test_heartbeat,
    )
    from netconsole.storage.v2_heartbeat_timing_witness import TIMED_HEARTBEAT_SELECTOR

    roster = (("127.0.0.1", "synthetic-mr", "PRIMARY"),)
    site = str(UUID(int=11))
    stream = StreamKey(site, heartbeat_shard_source(site, roster, timed=True), str(UUID(int=12)), str(UUID(int=13)))
    directory = root / heartbeat_windows_test_scope(stream)
    directory.mkdir()
    (directory / "1.raw").touch()
    with closing(Database(directory / "receipts.sqlite3").connect()) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    read_time = "2026-12-20T01:02:03.400+08:00"
    item = Received(ObservationKey(stream, 1), TIMED_HEARTBEAT_SELECTOR, 1,
                    Capture(b"native fixture: 0.8 ms\r\n", CaptureFormat.PROCESS_OUTPUT_BYTES,
                            TargetRole.UNKNOWN), 1)
    with open_private_windows_test_heartbeat(root, stream, site_alias="fixture", roster=roster) as writer:
        assert not writer.confirm_timed(item, read_time, 1000).replayed
        with pytest.raises(OSError) as busy:
            with open_private_windows_test_heartbeat(root, stream, site_alias="fixture", roster=roster):
                pytest.fail("second Heartbeat writer obtained the scoped Raw")
        assert busy.value.winerror == 32
        writer.seal(1)
    with open_private_windows_test_heartbeat(root, stream, site_alias="fixture", roster=roster) as reader:
        assert reader.read_sealed()[0][0] == item
        assert reader.confirm_timed(item, read_time, 1000).replayed

def _assert_native_quick_ping_receipt(root):
    from contextlib import closing
    from uuid import UUID

    from netconsole.core.database import Database
    from netconsole.core.ping.fping_v5_models import TIMED_OUTPUT_SELECTOR
    from netconsole.core.v2_collection_engine import Capture, Received
    from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
    from netconsole.storage.v2_windows_quick_ping_test_storage import open_private_windows_test_quick_ping

    slot = "6" * 64
    directory = root / slot
    directory.mkdir()
    raw = directory / "1.raw"
    raw.touch(exist_ok=False)
    index = directory / "receipts.sqlite3"
    with closing(Database(index).connect()) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    stream = StreamKey(*(str(UUID(int=n)) for n in range(20, 24)))
    payload = b"native Quick Ping TEST fixture: 0.6 ms\r\n"
    item = Received(ObservationKey(stream, 1), TIMED_OUTPUT_SELECTOR, 1,
                    Capture(payload, CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.PRIMARY), 1)
    stamp = "2026-12-21T02:10:00.000+08:00"
    with open_private_windows_test_quick_ping(root, slot, stream, role=TargetRole.PRIMARY) as writer:
        assert writer.persist(item, stamp, 1000).key == item.key
        with pytest.raises(OSError) as busy:
            with open_private_windows_test_quick_ping(root, slot, stream, role=TargetRole.PRIMARY):
                pytest.fail("a second writer opened the same native Quick Ping slot")
        assert busy.value.winerror == 32
        writer.seal(1)
        (proof,) = writer.replay_sealed()
        assert proof.capture.received == item
        assert (proof.received_ts, proof.timeout_ms) == (stamp, 1000)
    assert raw.read_bytes() == payload
    with pytest.raises(ValueError, match="Raw slot is not new"):
        with open_private_windows_test_quick_ping(root, slot, stream, role=TargetRole.PRIMARY):
            pytest.fail("closed Quick Ping slot was adopted as a writer")
    with closing(Database(index).connect_readonly()) as db:
        assert tuple(db.execute("SELECT sealed_count FROM test_syslog_segment").fetchone()) == (1,)

def _assert_native_finite_quick_ping(root, active):
    from contextlib import closing
    from dataclasses import replace
    import json
    from threading import Event
    from uuid import UUID

    from netconsole.application.rail_transit.v2_windows_local_quick_ping import (
        capture_preallocated_windows_test_loopback,
    )
    from netconsole.core.database import Database
    from netconsole.services.ground_unattended.quick_ping_v2 import QuickPingOutputScope

    slot = "b" * 64
    directory = root / slot
    directory.mkdir()
    raw = directory / "1.raw"
    raw.touch(exist_ok=False)
    index = directory / "receipts.sqlite3"
    with closing(Database(index).connect()) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    config = active / "config"
    config.mkdir()
    pointer = config / "application.json"
    pointer.write_text(
        '{"current_site":"finite-test","active_site_id":"finite-test"}', encoding="utf-8",
    )
    try:
        scope = QuickPingOutputScope("finite-test", str(UUID(int=81)), "test-mr", "127.0.0.1", "PRIMARY")
        site = str(UUID(int=80))
        pristine_index = index.read_bytes()
        with pytest.raises(ValueError, match="active TEST site"):
            capture_preallocated_windows_test_loopback(
                root, slot, site, replace(scope, site_alias="other"), Event(),
            )
        assert raw.read_bytes() == b""
        assert index.read_bytes() == pristine_index
        assert not index.with_name(index.name + "-wal").exists()
        assert not index.with_name(index.name + "-shm").exists()
        proof = capture_preallocated_windows_test_loopback(root, slot, site, scope, Event())
        assert [x.capture.received.key.sequence for x in proof] == [1, 2, 3, 4]
        lines = [x.capture.received.capture.payload for x in proof]
        assert raw.read_bytes() == b"".join(lines)
        assert [json.loads(line)["resp"]["seq"] for line in lines[:3]] == [0, 1, 2]
        assert json.loads(lines[-1])["summary"]["rcv"] == 3
        with pytest.raises(ValueError, match="Raw slot is not new"):
            capture_preallocated_windows_test_loopback(root, slot, site, scope, Event())
    finally:
        pointer.unlink()
        config.rmdir()

def _assert_native_factory_quick_ping(root, set_fixture_acl, monkeypatch):
    from contextlib import closing
    import json
    from uuid import UUID

    from fastapi.testclient import TestClient

    from netconsole.application.rail_transit.v2_windows_local_quick_ping import (
        LocalTestQuickPingRegistration, WindowsLocalQuickPingOwner,
    )
    from netconsole.backend.api.main import create_app
    from netconsole.core.database import Database
    from netconsole.core.paths import PathResolver
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.services.ground_unattended.quick_ping_v2 import QuickPingOutputScope
    from tests.test_trackside_ap_plan_endpoint_stability import _NoopAsyncService

    run = root.parent.with_name("finite-product")
    run.mkdir()
    set_fixture_acl(run)
    active = run / "active"
    active.mkdir()
    capture = run / "v2-capture"
    slot = "9" * 64
    directory = capture / slot
    directory.mkdir(parents=True)
    raw = directory / "1.raw"
    raw.touch(exist_ok=False)
    index = directory / "receipts.sqlite3"
    with closing(Database(index).connect()) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    scope = QuickPingOutputScope("demo", str(UUID(int=91)), "owned-mr", "127.0.0.1", "PRIMARY")
    owner = WindowsLocalQuickPingOwner(
        LocalTestQuickPingRegistration(capture, slot, str(UUID(int=90)), scope),
    )
    with monkeypatch.context() as scoped:
        scoped.setenv("NETCONSOLE_DATA_ROOT", str(active))
        token = "Q" * 48
        app = create_app(
            RuntimeMode.TEST, paths=PathResolver(run / "app", active), desktop_session_token=token,
            local_test_quick_ping_owner=owner,
            agent_service=_NoopAsyncService(), traffic_service=_NoopAsyncService(),
        )
        assert raw.read_bytes() == b""
        with TestClient(app, headers={"x-netconsole-session": token}) as client:
            assert client.get("/api/health").status_code == 200
            evidence = app.state.local_test_quick_ping_owner.capture()
            assert len(evidence.samples) == 3
            lines = [item.capture.received.capture.payload for item in evidence.samples]
            summary = evidence.raw_summary.capture.received.capture.payload
            assert [json.loads(line)["resp"]["seq"] for line in lines] == [0, 1, 2]
            assert json.loads(summary)["summary"]["xmt"] == 3
            assert raw.read_bytes() == b"".join([*lines, summary])
            with pytest.raises(ValueError, match="one-use"):
                owner.capture()
        with pytest.raises(ValueError, match="not active"):
            owner.capture()

def _assert_native_detached_shadow(root, set_fixture_acl, monkeypatch):
    from dataclasses import replace
    from hashlib import sha256
    from uuid import UUID

    from netconsole.core.v2_identity_contract import DeviceKey, LocalDeviceBinding
    from netconsole.repositories.v2_shadow import Shadow
    from netconsole.storage.v2_windows_detached_shadow import (
        WindowsDetachedShadowPin, verify_windows_test_detached_shadow,
    )

    pin = WindowsDetachedShadowPin(str(UUID(int=150)), str(UUID(int=151)), ("0" * 64,) * 4)
    slot = root / pin.slot
    slot.mkdir()
    directory = slot / "v2-shadow"
    shadow = Shadow(directory, pin.site)
    shadow.create()
    authority, incarnation, device = (str(UUID(int=n)) for n in (153, 154, 155))
    shadow.register_binding(LocalDeviceBinding(
        authority, 7, DeviceKey(pin.site, device), incarnation, "static",
    ))
    names = shadow.registered_files()
    # Python's Windows 0o700 directory creation can add a logon SID.
    # Provision the actual owned fixture with the required explicit DACL.
    set_fixture_acl(directory)
    for name in (*names, "ready"):
        set_fixture_acl(directory / name)
    original_bytes = {name: (directory / name).read_bytes() for name in (*names, "ready")}
    pin = replace(pin, content_sha256=tuple(sha256(original_bytes[name]).hexdigest() for name in names))
    original_validate = Shadow._validated_files
    validated = []

    def watch_validation(repository, *, immutable_snapshot):
        assert immutable_snapshot is True
        validated.append(repository.site)
        for name in (*names, "ready"):
            with pytest.raises(OSError) as locked:
                (directory / name).rename(slot / name)
            assert locked.value.winerror == 32
        return original_validate(repository, immutable_snapshot=immutable_snapshot)

    with monkeypatch.context() as patch:
        patch.setattr(Shadow, "_validated_files", watch_validation)
        wrong = replace(pin, content_sha256=("f" * 64, *pin.content_sha256[1:]))
        with pytest.raises(ValueError, match="content pin mismatch"):
            verify_windows_test_detached_shadow(root, wrong)
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = directory / (names[0] + suffix)
            sidecar.touch(exist_ok=False)
            try:
                with pytest.raises(ValueError, match="sidecars"):
                    verify_windows_test_detached_shadow(root, pin)
            finally:
                sidecar.unlink()
        assert validated == []
        evidence = verify_windows_test_detached_shadow(root, pin)
        assert validated == [pin.site]
        assert evidence.pin == pin
        assert evidence.domain_bytes == tuple(len(original_bytes[name]) for name in names)
        wrong_site = replace(pin, site=str(UUID(int=152)))
        with pytest.raises(ValueError, match="domain/site/schema mismatch"):
            verify_windows_test_detached_shadow(root, wrong_site)
    late_sidecar = directory / (names[0] + "-wal")

    def insert_sidecar_after_validation(repository, *, immutable_snapshot):
        result = original_validate(repository, immutable_snapshot=immutable_snapshot)
        late_sidecar.touch(exist_ok=False)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(Shadow, "_validated_files", insert_sidecar_after_validation)
        try:
            with pytest.raises(ValueError, match="sidecars"):
                verify_windows_test_detached_shadow(root, pin)
        finally:
            late_sidecar.unlink(missing_ok=True)
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == original_bytes
    _assert_native_detached_migration(
        root, pin, slot, set_fixture_acl, monkeypatch, (authority, incarnation, device),
    )
    after_release = slot / "post-verification"
    (directory / names[0]).rename(after_release)
    assert after_release.read_bytes() == original_bytes[names[0]]

def _assert_native_detached_migration(root, shadow_pin, slot, set_fixture_acl, monkeypatch, binding):
    from dataclasses import replace
    from hashlib import sha256

    from netconsole.repositories.v2_shadow import Shadow
    from netconsole.storage.v2_shadow_switch import GenerationPin, _encoded
    from netconsole.storage.v2_windows_detached_shadow import (
        resolve_windows_test_detached_binding, verify_windows_test_detached_migration,
    )

    legacy = slot / "legacy.sqlite"
    report_path = slot / "parity.json"
    # Reuse an already closed synthetic SQLite file as opaque source evidence.
    shadow = Shadow(slot / "v2-shadow", shadow_pin.site)
    legacy.write_bytes((shadow.root / shadow.registered_files()[0]).read_bytes())
    legacy_digest = sha256(legacy.read_bytes()).hexdigest()
    report = _encoded({
        "version": 1, "site": shadow_pin.site, "generation": shadow_pin.generation,
        "legacy_sha256": legacy_digest, "content_sha256": shadow_pin.content_sha256,
        "comparisons": {"fixture": [1, "a" * 64, "a" * 64]},
    })
    report_path.write_bytes(report)
    for path in (legacy, report_path):
        set_fixture_acl(path)
    pin = GenerationPin(
        shadow_pin.site, shadow_pin.generation, 1, legacy_digest, sha256(report).hexdigest(),
        shadow_pin.content_sha256,
    )
    with pytest.raises(ValueError, match="legacy content pin mismatch"):
        verify_windows_test_detached_migration(root, replace(pin, legacy_sha256="f" * 64))
    with pytest.raises(ValueError, match="report pin mismatch"):
        verify_windows_test_detached_migration(root, replace(pin, parity_sha256="f" * 64))
    sidecar = slot / "legacy.sqlite-wal"
    sidecar.touch()
    try:
        with pytest.raises(ValueError, match="migration inventory"):
            verify_windows_test_detached_migration(root, pin)
    finally:
        sidecar.unlink()

    original_validate = Shadow._validated_files

    def verify_locked(repository, *, immutable_snapshot):
        for path in (legacy, report_path):
            with pytest.raises(OSError) as locked:
                path.rename(path.with_suffix(".renamed"))
            assert locked.value.winerror == 32
        return original_validate(repository, immutable_snapshot=immutable_snapshot)

    with monkeypatch.context() as patch:
        patch.setattr(Shadow, "_validated_files", verify_locked)
        evidence = verify_windows_test_detached_migration(root, pin)
    assert evidence.pin == pin and evidence.legacy_bytes == legacy.stat().st_size
    assert len(evidence.domain_bytes) == 4
    assert sha256(legacy.read_bytes()).hexdigest() == legacy_digest
    assert report_path.read_bytes() == report

    authority, incarnation, device = binding
    static = shadow.root / shadow.registered_files()[0]
    original_read = Shadow._device_id_for_binding
    looked_up = []

    def read_under_lock(repository, *key, pinned_snapshot):
        assert pinned_snapshot is True
        looked_up.append(key)
        for path in (legacy, report_path, static):
            with pytest.raises(OSError) as locked:
                path.rename(path.with_suffix(".renamed"))
            assert locked.value.winerror == 32
        return original_read(repository, *key, pinned_snapshot=pinned_snapshot)

    with monkeypatch.context() as patch:
        patch.setattr(Shadow, "_device_id_for_binding", read_under_lock)
        invalid = replace(pin, parity_sha256="f" * 64)
        with pytest.raises(ValueError, match="report pin mismatch"):
            resolve_windows_test_detached_binding(root, invalid, authority, incarnation, "static", 7)
        assert looked_up == []
        assert resolve_windows_test_detached_binding(root, pin, authority, incarnation, "static", 7) == device
        assert resolve_windows_test_detached_binding(root, pin, authority, incarnation, "static", 8) is None
        assert len(looked_up) == 2
        _assert_native_detached_binding_http(root, pin, binding, report_path, monkeypatch)
        assert len(looked_up) == 3
    moved = legacy.with_suffix(".renamed")
    legacy.rename(moved)
    moved.rename(legacy)
    assert sha256(legacy.read_bytes()).hexdigest() == legacy_digest

def _assert_native_detached_binding_http(root, pin, binding, report_path, monkeypatch):
    from uuid import UUID

    from fastapi.testclient import TestClient

    from netconsole.backend.api import main
    from netconsole.core.paths import PathResolver
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.services.v2_product_repository import WindowsDetachedBindingReader

    token = "I" * 48
    auth = {"x-netconsole-session": token}
    authority, incarnation, device = binding
    url = f"/api/v2/sites/{pin.site}/bindings/{authority}/{incarnation}/static/7"
    reader = WindowsDetachedBindingReader(root, pin)
    active = root.parent / "active"
    scope = PathResolver(root.parent / "app", active)
    original_names = sorted(p.name for p in active.iterdir())

    def unexpected_bootstrap(*args, **kwargs):
        pytest.fail("detached binding TEST app ran mutable product bootstrap")

    with monkeypatch.context() as scoped:
        scoped.setattr(main, "recover_incomplete_upgrades", unexpected_bootstrap)
        with pytest.raises(ValueError, match="session-protected"):
            main.create_app(RuntimeMode.TEST, paths=scope, local_test_detached_binding=reader)
        scoped.setenv("NETCONSOLE_DEV_REAL_DATA", "1")
        with pytest.raises(ValueError, match="sole isolated"):
            main.create_app(
                RuntimeMode.TEST, paths=scope, desktop_session_token=token, local_test_detached_binding=reader,
            )
        scoped.delenv("NETCONSOLE_DEV_REAL_DATA")
        app = main.create_app(
            RuntimeMode.TEST, paths=scope, desktop_session_token=token, local_test_detached_binding=reader,
        )
        with TestClient(app) as client:
            assert client.get(url).status_code == 401
            response = client.get(url, headers=auth)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            assert response.json() == {
                "site_id": pin.site, "authority": authority, "incarnation": incarnation,
                "domain": "static", "local_id": 7, "device_id": device,
            }
            assert client.get(url.replace(pin.site, str(UUID(int=999))), headers=auth).status_code == 404
            assert client.get(url.replace(authority, "invalid"), headers=auth).status_code == 422
            assert client.post(url, headers=auth).status_code == 405
            assert client.get(f"/api/v2/sites/{pin.site}/repository", headers=auth).status_code == 404
            assert client.get("/api/health", headers=auth).status_code == 404
            assert client.get("/openapi.json", headers=auth).status_code == 404
            exact = report_path.read_bytes()
            report_path.write_bytes(exact + b" ")
            try:
                failed = client.get(url, headers=auth)
                assert failed.status_code == 503 and failed.json() == {"detail": "V2 repository unavailable"}
            finally:
                report_path.write_bytes(exact)
    assert sorted(p.name for p in active.iterdir()) == original_names
