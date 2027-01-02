from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from netconsole.core.backend_instance_lock import BackendInstanceInUseError, BackendInstanceLock
from netconsole.core.paths import PathResolver
from netconsole.core.storage_manifest import (
    CURRENT_STORAGE_SCHEMA_VERSION,
    StorageCompatibilityError,
    StorageMigrationConfirmationRequired,
    prepare_storage_manifest,
    validate_storage_manifest_read_only,
)
from netconsole.core.version import APP_VERSION


def _paths(tmp_path: Path) -> PathResolver:
    return PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data-root")


def test_backend_instance_lock_records_owner_and_reclaims_after_release(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    first = BackendInstanceLock(paths, active_site_id="line-a")
    second = BackendInstanceLock(paths)

    first.acquire()
    owner = json.loads(first.path.read_text(encoding="utf-8"))
    assert set(owner) == {
        "pid", "started_at", "version", "executable", "data_root", "instance_id", "active_site_id"
    }
    assert owner["version"] == APP_VERSION
    assert owner["data_root"] == str(paths.data_root)
    assert owner["instance_id"]
    assert owner["active_site_id"] == "line-a"
    with pytest.raises(BackendInstanceInUseError, match="另一个 NetConsole Backend"):
        second.acquire()

    first.release()
    second.acquire()
    second.release()


def test_warm_handoff_uses_owner_and_transition_lock_until_primary_promotion(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    current = BackendInstanceLock(paths, active_site_id="line-a")
    current.acquire()
    owner = json.loads(current.path.read_text(encoding="utf-8"))
    candidate = BackendInstanceLock(
        paths,
        active_site_id="line-b",
        warm_handoff_owner_id=str(owner["instance_id"]),
    )
    candidate.acquire()
    assert candidate.warm_handoff is True
    assert candidate.handle is None
    assert candidate.transition_handle is not None

    with pytest.raises(BackendInstanceInUseError):
        BackendInstanceLock(paths, active_site_id="line-c").acquire()

    current.release()
    deadline = time.monotonic() + 2
    while candidate.handle is None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert candidate.handle is not None
    assert candidate.transition_handle is None
    promoted_owner = json.loads(candidate.path.read_text(encoding="utf-8"))
    assert promoted_owner["active_site_id"] == "line-b"
    candidate.release()


@pytest.mark.parametrize("old_exits_before_admission", [False, True])
def test_warm_handoff_requires_live_primary_file_lock(tmp_path: Path, old_exits_before_admission: bool) -> None:
    paths = _paths(tmp_path)
    ready = tmp_path / "fixture-ready"
    source = str(Path(__file__).resolve().parents[1] / "src")
    pythonpath = os.pathsep.join(filter(None, (source, os.environ.get("PYTHONPATH", ""))))
    old_process = subprocess.Popen(
        [sys.executable, "-c", """
import os
import sys
from pathlib import Path
from netconsole.core.backend_instance_lock import BackendInstanceLock
from netconsole.core.paths import PathResolver
with BackendInstanceLock(PathResolver(data_root=Path(sys.argv[1])), active_site_id='line-a'):
    ready = Path(sys.argv[2])
    staged = ready.with_suffix(".tmp")
    staged.write_text(str(os.getpid()), encoding="ascii")
    staged.replace(ready)
    sys.stdin.readline()
""", str(paths.data_root), str(ready)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        env={**os.environ, "PYTHONPATH": pythonpath},
    )
    try:
        deadline = time.monotonic() + 10
        while not ready.exists() and old_process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists(), "fixture Backend did not acquire its primary lock"
        primary = paths.locks_dir / "netconsole-backend.lock"
        old_bytes = primary.read_bytes()
        owner = json.loads(old_bytes)
        # A Windows venv launcher PID can differ from the Python interpreter PID.
        pid_text = ready.read_text(encoding="ascii")
        assert pid_text.isascii() and pid_text.isdecimal()
        child_pid = int(pid_text)
        assert child_pid > 0 and type(owner["pid"]) is int and owner["pid"] == child_pid
        candidate = BackendInstanceLock(
            paths, active_site_id="line-b", warm_handoff_owner_id=owner["instance_id"],
        )
        if old_exits_before_admission:
            old_process.communicate("\n", timeout=5)
            assert old_process.returncode == 0
            assert primary.read_bytes() == old_bytes
            try:
                with pytest.raises(BackendInstanceInUseError):
                    candidate.acquire()
            finally:
                candidate.release()
            assert primary.read_bytes() == old_bytes
            with BackendInstanceLock(paths, active_site_id="line-c"):
                assert json.loads(primary.read_bytes())["active_site_id"] == "line-c"
        else:
            with candidate:
                assert candidate.warm_handoff
                assert candidate.handle is None
                assert primary.read_bytes() == old_bytes
                old_process.communicate("\n", timeout=5)
                assert old_process.returncode == 0
                deadline = time.monotonic() + 5
                while candidate.handle is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                assert candidate.handle is not None
                assert json.loads(primary.read_bytes())["active_site_id"] == "line-b"
    finally:
        if old_process.poll() is None:
            # EOF releases the actual interpreter even if Popen wraps it.
            if old_process.stdin is not None and not old_process.stdin.closed:
                old_process.stdin.close()
            try:
                old_process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                old_process.kill()
                old_process.wait(timeout=5)
        if old_process.stderr is not None:
            old_process.stderr.close()


def test_warm_handoff_ambiguous_primary_io_rejects_and_releases_transition(tmp_path: Path, monkeypatch) -> None:
    import errno
    from netconsole.core import backend_instance_lock

    paths = _paths(tmp_path)
    with BackendInstanceLock(paths, active_site_id="line-a") as old:
        original = old.path.read_bytes()
        owner_id = json.loads(original)["instance_id"]

        def uncertain(_primary):
            raise PermissionError(errno.EACCES, "not a proven primary lock conflict")

        with monkeypatch.context() as patch:
            patch.setattr(backend_instance_lock, "_primary_lock_is_held", uncertain)
            with pytest.raises(BackendInstanceInUseError):
                BackendInstanceLock(paths, active_site_id="line-b", warm_handoff_owner_id=owner_id).acquire()
        assert old.path.read_bytes() == original
        with BackendInstanceLock(paths, active_site_id="line-b", warm_handoff_owner_id=owner_id) as safe:
            assert safe.warm_handoff
            assert old.path.read_bytes() == original


def test_warm_handoff_rejects_unknown_owner_or_same_site(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    current = BackendInstanceLock(paths, active_site_id="line-a")
    current.acquire()
    owner = json.loads(current.path.read_text(encoding="utf-8"))
    with pytest.raises(BackendInstanceInUseError):
        BackendInstanceLock(
            paths,
            active_site_id="line-b",
            warm_handoff_owner_id="0" * 32,
        ).acquire()
    with pytest.raises(BackendInstanceInUseError):
        BackendInstanceLock(
            paths,
            active_site_id="line-a",
            warm_handoff_owner_id=str(owner["instance_id"]),
        ).acquire()
    current.release()


def test_storage_manifest_is_created_and_updated_without_schema_migration(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    created = prepare_storage_manifest(paths)
    opened = prepare_storage_manifest(paths)

    assert created.schema_version == CURRENT_STORAGE_SCHEMA_VERSION
    assert opened.minimum_app_version == APP_VERSION
    assert opened.last_opened_app_version == APP_VERSION
    persisted = json.loads(paths.storage_manifest_path.read_text(encoding="utf-8"))
    assert persisted["migration_id"] == ""
    assert persisted["format_version"] == 1
    assert persisted["data_root"] == str(paths.data_root)
    assert persisted["installation_id"]


def test_read_only_storage_manifest_accepts_relocated_snapshot_without_writing(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.config_dir.mkdir(parents=True)
    original = {
        "format_version": 1,
        "data_root": r"D:\\NetConsoleData",
        "created_at": "2026-01-01T00:00:00+00:00",
        "last_opened_at": "2026-01-02T00:00:00+00:00",
        "installation_id": "snapshot-installation",
        "schema_version": CURRENT_STORAGE_SCHEMA_VERSION,
        "minimum_app_version": APP_VERSION,
        "last_opened_app_version": APP_VERSION,
        "last_migration_time": "",
        "migration_id": "",
    }
    paths.storage_manifest_path.write_text(json.dumps(original), encoding="utf-8")
    before = paths.storage_manifest_path.read_bytes()

    manifest = validate_storage_manifest_read_only(paths)

    assert manifest.data_root == original["data_root"]
    assert paths.storage_manifest_path.read_bytes() == before


def test_storage_manifest_rejects_newer_schema_and_older_app(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.config_dir.mkdir(parents=True)
    paths.storage_manifest_path.write_text(
        json.dumps(
            {
                "schema_version": CURRENT_STORAGE_SCHEMA_VERSION + 1,
                "minimum_app_version": APP_VERSION,
                "last_opened_app_version": APP_VERSION,
                "last_migration_time": "",
                "migration_id": "future",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(StorageCompatibilityError, match="高于当前应用"):
        prepare_storage_manifest(paths)

    paths.storage_manifest_path.write_text(
        json.dumps(
            {
                "schema_version": CURRENT_STORAGE_SCHEMA_VERSION,
                "minimum_app_version": "v99.0.0",
                "last_opened_app_version": "v99.0.0",
                "last_migration_time": "",
                "migration_id": "future-version",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(StorageCompatibilityError, match="最低版本"):
        prepare_storage_manifest(paths)


def test_storage_manifest_rejects_legacy_layout_before_creating_empty_sites(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    (paths.data_root / "data" / "sites" / "legacy").mkdir(parents=True)

    with pytest.raises(StorageMigrationConfirmationRequired, match="受控迁移"):
        prepare_storage_manifest(paths)

    assert not paths.sites_dir.exists()
    assert not paths.storage_manifest_path.exists()
