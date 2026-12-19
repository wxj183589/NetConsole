"""Native capture identity/rename tests. This does not exercise Raw durability."""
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
