from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from threading import Event
from time import monotonic, sleep

import pytest

from netconsole.core.v2_collection_engine import CollectionIssue, CollectionMode, CollectionProgress
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.services.ground_unattended.application_service import GroundUnattendedError
from netconsole.services.v2_ground_run_registry import GroundRunRegistry

CAPTURE = CollectionMode.COLLECT_ONLY
REPLAY = CollectionMode.OFFLINE_REPLAY


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    approved = repository_workspace_root() / "test-data" / "NetConsole" / "_runs"
    task = approved / "v2-ground-registry"
    task.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=task) as run:
        root = Path(run)
        active, ledger = root / "active", root / "ledger"
        active.mkdir(mode=0o700)
        ledger.mkdir(mode=0o700)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
        yield active, ledger


def wait_until(worker, site, mode, run_id, states):
    deadline = monotonic() + 3
    while monotonic() < deadline:
        current = worker.status(site, mode, run_id)
        if current.state in states:
            return current
        sleep(0.01)
    pytest.fail("never reached target state")


def test_durable_receipt_scope_capacity_and_cooperative_stop(paths):
    active, ledger = paths
    entered, release = Event(), Event()

    def work(cancel):
        # Both the admission receipt and worker transition are already durable.
        assert json.loads((ledger / "runs.json").read_text(encoding="utf-8"))["runs"][0]["state"] == "RUNNING"
        entered.set()
        assert cancel.wait(2)
        assert release.wait(2)
        return CollectionProgress(received=1, persisted=1, last_issue=CollectionIssue.CANCELLED)

    registry = GroundRunRegistry(ledger, active_data_root=active, max_workers=1)
    try:
        response = registry.submit("site-a", CAPTURE, work)
        assert entered.wait(2)
        run_id = response.run_id
        assert registry.status("site-a", CAPTURE, run_id).progress is None
        for site, mode, ident in [("site-b", CAPTURE, run_id), ("site-a", REPLAY, run_id), ("site-a", CAPTURE, "v2run_" + "0"*32)]:
            with pytest.raises(GroundUnattendedError) as error:
                registry.stop(site, mode, ident)
            assert error.value.status_code == 404
        with pytest.raises(GroundUnattendedError) as busy:
            registry.submit("site-a", CAPTURE, lambda _: pytest.fail("cannot enqueue"))
        assert busy.value.code == "GROUND_V2_RUN_BUSY"
        row = registry.stop("site-a", CAPTURE, run_id)
        assert row.state == "STOP_REQUESTED"
        assert registry.stop("site-a", CAPTURE, run_id) == row
        release.set()
        row = wait_until(registry, "site-a", CAPTURE, run_id, {"CANCELLED"})
        assert row.progress.persisted == row.progress.received == 1
        assert registry.stop("site-a", CAPTURE, run_id) == row
    finally:
        release.set()
        assert registry.close()
    restarted = GroundRunRegistry(ledger, active_data_root=active)
    try:
        assert restarted.status("site-a", CAPTURE, run_id) == row
    finally:
        assert restarted.close()


def test_close_keeps_exclusive_lock_until_noncooperating_work_leaves(paths):
    active, ledger = paths
    entered, release = Event(), Event()
    first = GroundRunRegistry(ledger, active_data_root=active)
    def work(_):
        entered.set()
        release.wait(2)
        return CollectionProgress()
    try:
        first.submit("site-a", CAPTURE, work)
        assert entered.wait(2)
        assert not first.close(timeout_s=0)
        with pytest.raises(BlockingIOError):
            GroundRunRegistry(ledger, active_data_root=active)
    finally:
        release.set()
        assert first.close()
    opened = GroundRunRegistry(ledger, active_data_root=active)
    assert opened.close()


def test_terminal_history_cap_and_untrusted_exception_redaction(paths):
    active, ledger = paths
    registry = GroundRunRegistry(ledger, active_data_root=active, max_workers=1, max_history=1)
    def error(_):
        raise RuntimeError("EXAMPLE_PRIVATE_INPUT")
    try:
        first = registry.submit("site-a", CAPTURE, error)
        assert wait_until(registry, "site-a", CAPTURE, first.run_id, {"FAILED"}).progress is None
        second = registry.submit("site-a", REPLAY, lambda _: CollectionProgress(received=1, persisted=1, parsed=1, projected=1))
        with pytest.raises(GroundUnattendedError, match="未找到"):
            registry.status("site-a", CAPTURE, first.run_id)
        assert wait_until(registry, "site-a", REPLAY, second.run_id, {"COMPLETED"}).progress.projected == 1
        value = (ledger / "runs.json").read_text(encoding="utf-8")
        assert "EXAMPLE_PRIVATE_INPUT" not in value and len(json.loads(value)["runs"]) == 1
    finally:
        assert registry.close()


def test_fsync_failure_never_starts_job_or_reports_unconfirmed_receipt(paths, monkeypatch):
    active, ledger = paths
    registry = GroundRunRegistry(ledger, active_data_root=active)
    called = Event()
    original = os.fsync
    def fail_sync(fd):
        raise OSError("simulated write failure")
    monkeypatch.setattr(os, "fsync", fail_sync)
    try:
        with pytest.raises(GroundUnattendedError) as error:
            registry.submit("site-a", CAPTURE, lambda _: called.set())
        assert error.value.status_code == 503 and not called.is_set()
        with pytest.raises(GroundUnattendedError, match="不可用"):
            registry.submit("site-a", CAPTURE, lambda _: called.set())
    finally:
        monkeypatch.setattr(os, "fsync", original)
        assert registry.close()
    opened = GroundRunRegistry(ledger, active_data_root=active)
    assert not (ledger / ".runs.next").exists()
    assert not (ledger / "runs.json").exists()
    assert opened.close()


def test_process_death_receipt_is_marked_interrupted_without_reacquisition(paths):
    active, ledger = paths
    script = r"""
import os
import sys
from pathlib import Path
from threading import Event
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.services.v2_ground_run_registry import GroundRunRegistry

r = GroundRunRegistry(Path(sys.argv[2]), active_data_root=Path(sys.argv[1]))
entered = Event()
def interrupted(_):
    entered.set()
    Event().wait(4)
response = r.submit("site-a", CollectionMode.COLLECT_ONLY, interrupted)
assert entered.wait(2)
print(response.run_id, flush=True)
os._exit(23)
"""
    child_env = os.environ.copy()
    source_root = str(Path(__file__).resolve().parents[1] / "src")
    child_env["PYTHONPATH"] = os.pathsep.join(
        value for value in (source_root, child_env.get("PYTHONPATH", "")) if value
    )
    cp = subprocess.run(
        [sys.executable, "-c", script, str(active), str(ledger)],
        capture_output=True, text=True, timeout=9, check=False, env=child_env,
    )
    assert cp.returncode == 23, cp.stderr
    run_id = cp.stdout.strip()
    assert json.loads((ledger / "runs.json").read_text(encoding="utf-8"))["runs"][0]["state"] == "RUNNING"
    recovered = GroundRunRegistry(ledger, active_data_root=active)
    try:
        result = recovered.status("site-a", CAPTURE, run_id)
        assert result.state == "FAILED" and result.progress is None and "未自动重启" in result.message
        assert json.loads((ledger / "runs.json").read_text(encoding="utf-8"))["runs"][0]["state"] == "FAILED"
    finally:
        assert recovered.close()
    # Recovery must release the Windows registry lock before the next process
    # (or the next desktop backend instance) opens the same ledger.
    reopened = GroundRunRegistry(ledger, active_data_root=active)
    try:
        assert reopened.status("site-a", CAPTURE, run_id).state == "FAILED"
    finally:
        assert reopened.close()


def test_path_and_environment_guards(paths, tmp_path, monkeypatch):
    active, ledger = paths
    child = active / "bad"
    child.mkdir(mode=0o700)
    with pytest.raises(ValueError, match="outside"):
        GroundRunRegistry(child, active_data_root=active)
    link = ledger.parent / "link"
    link.symlink_to(ledger, target_is_directory=True)
    with pytest.raises(ValueError, match="Reparse"):
        GroundRunRegistry(link, active_data_root=active)
    if os.name == "nt":
        regular = ledger.parent / "regular"
        regular.write_bytes(b"not a directory")
        with pytest.raises(ValueError, match="private registry directory"):
            GroundRunRegistry(regular, active_data_root=active)
    else:
        ledger.chmod(0o755)
        with pytest.raises(ValueError, match="private"):
            GroundRunRegistry(ledger, active_data_root=active)
        ledger.chmod(0o700)
    registry = GroundRunRegistry(ledger, active_data_root=active)
    try:
        monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
        with pytest.raises(GroundUnattendedError):
            registry.submit("site-a", REPLAY, lambda _: pytest.fail("production permitted"))
    finally:
        monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
        assert registry.close()
    (ledger / "runs.json").write_bytes(b"x" * (256 * 1024 + 1))
    (ledger / "runs.json").chmod(0o600)
    with pytest.raises(ValueError, match="storage"):
        GroundRunRegistry(ledger, active_data_root=active)


def test_reparse_registry_lock_is_rejected_without_leaking_the_handle(paths):
    active, ledger = paths
    registry = GroundRunRegistry(ledger, active_data_root=active)
    assert registry.close()
    lock = ledger / ".runs.lock"
    enrolled = ledger.parent / "enrolled.lock"
    lock.rename(enrolled)
    lock.symlink_to(enrolled)
    try:
        with pytest.raises(ValueError, match="registry lock"):
            GroundRunRegistry(ledger, active_data_root=active)
    finally:
        lock.unlink()
        enrolled.rename(lock)


def test_second_mode_can_run_in_parallel_but_same_mode_cannot_double_start(paths):
    active, ledger = paths
    entered_capture, entered_replay, release = Event(), Event(), Event()
    registry = GroundRunRegistry(ledger, active_data_root=active, max_workers=2)
    def work(entered):
        def effect(_):
            entered.set()
            assert release.wait(3)
            return CollectionProgress()
        return effect
    try:
        one = registry.submit("site-a", CAPTURE, work(entered_capture))
        assert entered_capture.wait(2)
        with pytest.raises(GroundUnattendedError, match="同模式"):
            registry.submit("site-a", CAPTURE, lambda _: pytest.fail("duplicate job"))
        two = registry.submit("site-a", REPLAY, work(entered_replay))
        assert entered_replay.wait(2)
        assert registry.status("site-a", CAPTURE, one.run_id).state == "RUNNING"
        assert registry.status("site-a", REPLAY, two.run_id).state == "RUNNING"
        release.set()
        wait_until(registry, "site-a", CAPTURE, one.run_id, {"COMPLETED"})
        wait_until(registry, "site-a", REPLAY, two.run_id, {"COMPLETED"})
    finally:
        release.set()
        assert registry.close()


def test_unconfirmed_post_replace_receipt_is_interrupted_not_accepted(paths, monkeypatch):
    import stat
    import netconsole.services.v2_ground_run_registry as registry_module

    active, ledger = paths
    registry = GroundRunRegistry(ledger, active_data_root=active)
    called = Event()
    original = os.fsync
    original_directory_sync = registry_module._fsync
    def fail_directory_sync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("directory durability unconfirmed")
        return original(fd)
    if os.name == "nt":
        monkeypatch.setattr(
            registry_module, "_fsync",
            lambda path: (_ for _ in ()).throw(OSError("directory durability unconfirmed")),
        )
    else:
        monkeypatch.setattr(os, "fsync", fail_directory_sync)
    try:
        with pytest.raises(GroundUnattendedError) as error:
            registry.submit("site-a", CAPTURE, lambda _: called.set())
        assert error.value.status_code == 503 and not called.is_set()
    finally:
        monkeypatch.setattr(os, "fsync", original)
        monkeypatch.setattr(registry_module, "_fsync", original_directory_sync)
        assert registry.close()
    unconfirmed = json.loads((ledger / "runs.json").read_text(encoding="utf-8"))["runs"][0]
    recovered = GroundRunRegistry(ledger, active_data_root=active)
    try:
        assert recovered.status("site-a", CAPTURE, unconfirmed["run_id"]).state == "FAILED"
    finally:
        assert recovered.close()
