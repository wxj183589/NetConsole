"""Native identity, private writer, and isolated Raw receipt composition tests."""
import os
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
