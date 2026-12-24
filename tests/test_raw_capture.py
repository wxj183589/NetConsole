from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from pathlib import Path

import pytest

from netconsole.core.paths import PathResolver
from netconsole.core.settings import SettingsStore
from netconsole.services import raw_capture as raw_capture_module
from netconsole.services.raw_capture import (
    RAW_CAPTURE_AUTO_CLEANUP_KEY,
    RAW_CAPTURE_COMPRESSION_KEY,
    RAW_CAPTURE_ENABLED_KEY,
    RAW_CAPTURE_MAX_GB_KEY,
    RAW_CAPTURE_MIN_FREE_GB_KEY,
    RAW_CAPTURE_RETENTION_DAYS_KEY,
    RawCaptureStore,
)
from netconsole.services.h3c_ac_collect_service import _persist_fit_ap_raw_capture


def _settings(paths: PathResolver) -> SettingsStore:
    store = SettingsStore(paths)
    store.update_explicit({
        RAW_CAPTURE_ENABLED_KEY: True,
        RAW_CAPTURE_RETENTION_DAYS_KEY: 30,
        RAW_CAPTURE_MAX_GB_KEY: 50,
        RAW_CAPTURE_MIN_FREE_GB_KEY: 1,
        RAW_CAPTURE_COMPRESSION_KEY: True,
        RAW_CAPTURE_AUTO_CLEANUP_KEY: True,
    })
    return store


def test_raw_capture_can_be_explicitly_disabled_without_creating_a_diagnostic_directory(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    SettingsStore(paths).update_explicit({RAW_CAPTURE_ENABLED_KEY: False})
    store = RawCaptureStore(paths)

    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={"device_uuid": "ac-1", "name": "AC-1"},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[],
        status="SUCCESS",
    )

    assert result["stored"] is False
    assert result["reason"] == "disabled"
    assert not paths.diagnostic_raw_capture_root("demo").exists()


def test_raw_capture_is_enabled_by_default(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    SettingsStore(paths).update_explicit({RAW_CAPTURE_MIN_FREE_GB_KEY: 1})
    result = RawCaptureStore(paths).record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={"device_uuid": "ac-1"},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[],
        status="SUCCESS",
    )

    assert result["stored"] is True


def test_raw_capture_usage_is_readable_before_first_capture(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    store = RawCaptureStore(paths)

    usage = store.usage("demo")

    assert usage["batches"] == 0
    assert usage["bytes"] == 0
    assert int(usage["free_bytes"]) > 0


def test_raw_capture_writes_redacted_command_archive_and_can_be_deleted(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)

    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={"device_uuid": "ac-1", "name": "AC-1", "model": "WX"},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[{
            "command": "display transceiver diagnosis interface",
            "success": True,
            "status": "SUCCESS",
            "output": "Rx power: -11.2\npassword: should-not-be-exported\n<AC-1>",
            "page_count": 1,
        }],
        parsed_summary=[{"ap_name": "AP-1", "rx_power": "-11.2"}],
        status="SUCCESS",
    )

    capture_id = str(result["capture_id"])
    items = store.list("demo")
    assert len(items) == 1
    assert items[0]["integrity_status"] == "COMPLETE"
    archive_path = Path(str(result["archive_path"]))
    assert archive_path.is_file()
    with zipfile.ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        lines = archive.read("commands.jsonl").decode("utf-8")
    assert manifest["capture_id"] == capture_id
    assert "should-not-be-exported" not in lines
    assert "<REDACTED>" in lines
    assert store.usage("demo")["batches"] == 1

    assert store.delete("demo", capture_id) is True
    assert store.list("demo") == []
    assert store.usage("demo")["bytes"] == 0


def test_raw_capture_respects_minimum_free_space_before_writing(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths).update_explicit({RAW_CAPTURE_MIN_FREE_GB_KEY: 999_999})
    store = RawCaptureStore(paths)

    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[],
        status="PARTIAL",
    )

    assert result["stored"] is False
    assert result["reason"] == "minimum_free_space"


def test_raw_capture_auto_cleanup_can_be_disabled(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    settings = _settings(paths)
    store = RawCaptureStore(paths)
    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[],
        status="SUCCESS",
    )
    capture_id = str(result["capture_id"])
    manifest = paths.diagnostic_raw_capture_root("demo") / f"{capture_id}.manifest.json"
    value = json.loads(manifest.read_text(encoding="utf-8"))
    value["ended_at"] = "2000-01-01T00:00:00+00:00"
    manifest.write_text(json.dumps(value), encoding="utf-8")
    settings.update_explicit({RAW_CAPTURE_RETENTION_DAYS_KEY: 1, RAW_CAPTURE_AUTO_CLEANUP_KEY: False})

    assert store.cleanup(site_name="demo", dry_run=False)["deleted"] == 0
    assert store.list("demo")[0]["capture_id"] == capture_id


def test_raw_capture_capacity_is_global_across_sites(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)

    for site in ("site-a", "site-b"):
        result = store.record_batch(
            site_name=site,
            task_id=f"task-{site}",
            session_id=f"session-{site}",
            device={},
            protocol="telnet",
            task_type="trackside_ap_optical",
            command_results=[{"command": "display version", "success": True, "output": site}],
            status="SUCCESS",
        )
        assert result["stored"] is True

    assert store.usage("site-a")["bytes"] > 0
    assert store.usage("site-b")["bytes"] > 0
    assert store.usage("site-a")["global_bytes"] == store.usage("site-b")["global_bytes"]


def test_raw_capture_preflight_rejects_global_capacity_before_write(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    store.settings = lambda: {
        "enabled": True,
        "retention_days": None,
        "max_gb": 1,
        "min_free_gb": 1,
        "compression": True,
        "auto_cleanup": False,
    }
    store._global_bytes = lambda: 1024 ** 3 - 1

    result = store.record_batch(
        site_name="site-b",
        task_id="task-1",
        session_id="session-1",
        device={},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[{"command": "display version", "success": True, "output": "x"}],
        status="SUCCESS",
    )

    assert result["stored"] is False
    assert result["reason"] == "capacity_limit"
    assert not paths.diagnostic_raw_capture_root("site-b").exists()


def test_raw_capture_download_lease_blocks_delete_until_released(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[],
        status="SUCCESS",
    )
    capture_id = str(result["capture_id"])

    store.begin_download("demo", capture_id)
    try:
        import pytest
        with pytest.raises(RuntimeError, match="正在下载"):
            store.delete("demo", capture_id)
    finally:
        store.end_download("demo", capture_id)
    assert store.delete("demo", capture_id) is True


def test_raw_capture_process_identity_probe_is_non_destructive(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[],
        status="SUCCESS",
    )
    capture_id = str(result["capture_id"])
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        state, start_time = raw_capture_module._process_identity(child.pid)
        assert state == "running"
        assert start_time is not None
        lease = store._download_lease("demo", capture_id, "child")
        lease.write_text(json.dumps({"pid": child.pid, "process_start_time": start_time}), encoding="utf-8")
        assert store._has_active_download("demo", capture_id) is True
        assert child.poll() is None
        child.terminate()
        child.wait(timeout=10)
        assert store._has_active_download("demo", capture_id) is False
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)


def test_raw_capture_reclaims_reused_or_unknown_download_leases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[],
        status="SUCCESS",
    )
    capture_id = str(result["capture_id"])
    reused = store._download_lease("demo", capture_id, "reused")
    reused.write_text(json.dumps({"pid": 123, "process_start_time": 1}), encoding="utf-8")
    monkeypatch.setattr(raw_capture_module, "_process_identity", lambda _pid: ("running", 2))
    assert store._has_active_download("demo", capture_id) is False
    assert not reused.exists()

    unknown = store._download_lease("demo", capture_id, "unknown")
    unknown.write_text(json.dumps({"pid": 123, "created_at": "2000-01-01T00:00:00+00:00"}), encoding="utf-8")
    monkeypatch.setattr(raw_capture_module, "_process_identity", lambda _pid: ("unknown", None))
    assert store._has_active_download("demo", capture_id) is False
    assert not unknown.exists()


def test_fit_ap_raw_capture_keeps_ap_identity_and_skips_disabled_serialization() -> None:
    class CaptureStore:
        def __init__(self, enabled: bool) -> None:
            self.enabled = enabled
            self.payload = None

        def settings(self):
            return {"enabled": self.enabled}

        def record_batch(self, **payload):
            self.payload = payload

    device = SimpleNamespace(device_uuid="ac-1")
    row = {
        "ap_uuid": "ap-1",
        "ap_name": "AP-1",
        "ap_mac": "00:11:22:33:44:55",
        "_diagnostic_command_results": [{"command": "display version", "success": True, "output": "ok"}],
    }
    disabled = CaptureStore(False)
    _persist_fit_ap_raw_capture(disabled, "demo", "task", "session", device, "run", [], [row], "SUCCESS")
    assert disabled.payload is None

    enabled = CaptureStore(True)
    _persist_fit_ap_raw_capture(
        enabled, "demo", "task", "session", device, "run", [], [row], "SUCCESS",
        requested_concurrency=20, effective_concurrency=2, platform_concurrency_limit=8,
    )
    record = enabled.payload["command_results"][0]
    assert record["ap_identity"]["ap_uuid"] == "ap-1"
    assert record["execution_id"] == "run:ap:ap-1"
    assert enabled.payload["context"]["requested_concurrency"] == 20
    assert enabled.payload["context"]["effective_concurrency"] == 2


def test_fit_ap_raw_capture_skip_surfaces_task_warning() -> None:
    class SkipStore:
        def __init__(self, result) -> None:
            self.result = result

        def settings(self):
            return {"enabled": True}

        def record_batch(self, **payload):
            return self.result

    device = SimpleNamespace(device_uuid="ac-1", name="AC-1", primary_address="10.0.0.1")

    def persist(result, messages: list[str]) -> None:
        _persist_fit_ap_raw_capture(
            SkipStore(result), "demo", "task", "session", device, "run", [], [], "SUCCESS",
            progress=messages.append,
        )

    low_disk: list[str] = []
    persist({"stored": False, "reason": "minimum_free_space", "free_bytes": 5 * 1024**3}, low_disk)
    assert len(low_disk) == 1
    assert "原始采集归档未保存" in low_disk[0]
    assert "磁盘剩余空间低于保留下限" in low_disk[0]

    capacity: list[str] = []
    persist(
        {"stored": False, "reason": "capacity_limit", "used_bytes": 49 * 1024**3, "max_bytes": 50 * 1024**3},
        capacity,
    )
    assert len(capacity) == 1
    assert "归档用量已达上限" in capacity[0]

    stored: list[str] = []
    persist({"stored": True}, stored)
    assert stored == []

    disabled: list[str] = []
    persist({"stored": False, "reason": "disabled"}, disabled)
    assert disabled == []


def test_raw_capture_checks_minimum_free_space_after_estimated_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths).update_explicit({RAW_CAPTURE_MIN_FREE_GB_KEY: 1})
    store = RawCaptureStore(paths)
    free_before = 1024 ** 3 + 1024 * 1024
    free_after = 1024 ** 3 - 1
    values = iter([
        SimpleNamespace(free=free_before),
        SimpleNamespace(free=free_after),
    ])
    monkeypatch.setattr(store, "_disk_usage", lambda _path: next(values))

    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={"device_uuid": "ac-1"},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[{"command": "display version", "success": True, "output": "x"}],
        status="SUCCESS",
    )

    assert result["stored"] is False
    assert result["reason"] == "minimum_free_space_after_write"
    assert store.list("demo") == []
    assert not list(paths.diagnostic_raw_capture_root("demo").glob("*.zip"))


def test_raw_capture_usage_and_light_list_do_not_open_historical_zips(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={"device_uuid": "ac-1"},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[{"command": "display version", "success": True, "output": "x"}],
        status="SUCCESS",
    )
    archive_path = Path(str(result["archive_path"]))

    class _ZipMustNotOpen:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("lightweight management query opened a ZIP")

    monkeypatch.setattr(raw_capture_module.zipfile, "ZipFile", _ZipMustNotOpen)

    items = store.list("demo")
    usage = store.usage("demo")

    assert items[0]["capture_id"] == result["capture_id"]
    assert items[0]["integrity_verified"] is False
    assert usage["bytes"] >= archive_path.stat().st_size


def test_raw_capture_uses_independent_download_leases(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={"device_uuid": "ac-1"},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[],
        status="SUCCESS",
    )
    capture_id = str(result["capture_id"])

    path_a, lease_a = store.begin_download("demo", capture_id)
    path_b, lease_b = store.begin_download("demo", capture_id)
    assert path_a == path_b
    assert lease_a != lease_b
    with pytest.raises(RuntimeError, match="正在下载"):
        store.delete("demo", capture_id)
    store.end_download("demo", capture_id, lease_a)
    with pytest.raises(RuntimeError, match="正在下载"):
        store.delete("demo", capture_id)
    store.end_download("demo", capture_id, lease_b)
    assert store.delete("demo", capture_id) is True


def test_raw_capture_rebuilds_stale_usage_index_after_manual_file_removal(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    results = [
        store.record_batch(
            site_name=site,
            task_id=f"task-{site}",
            session_id=f"session-{site}",
            device={"device_uuid": site},
            protocol="telnet",
            task_type="trackside_ap_optical",
            command_results=[],
            status="SUCCESS",
        )
        for site in ("site-a", "site-b")
    ]
    archive = Path(str(results[0]["archive_path"]))
    manifest = archive.with_name(f"{archive.stem}.manifest.json")
    archive.unlink()
    manifest.unlink()

    usage = store.usage("site-b")

    assert usage["global_bytes"] == store.usage("site-b")["bytes"]
    assert usage["global_bytes"] > 0


def test_raw_capture_usage_index_tracks_external_size_changes_without_opening_archives(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[],
        status="SUCCESS",
    )
    root = paths.diagnostic_raw_capture_root("demo")
    before = store.usage("demo")["global_bytes"]
    external = root / f"{result['capture_id']}.external"
    external.write_bytes(b"external-size-change")

    after = store.usage("demo")["global_bytes"]

    assert after == before + external.stat().st_size


def test_raw_capture_auto_cleanup_removes_orphan_archives_and_manifests(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    root = paths.diagnostic_raw_capture_root("demo")
    root.mkdir(parents=True)
    orphan_zip = root / ("a" * 32 + ".zip")
    orphan_manifest = root / ("b" * 32 + ".manifest.json")
    orphan_tmp = root / ("." + "c" * 32 + ".zip.tmp")
    orphan_zip.write_bytes(b"orphan")
    orphan_manifest.write_text(json.dumps({"capture_id": "b" * 32}), encoding="utf-8")
    orphan_tmp.write_bytes(b"temporary")

    result = store.cleanup(site_name="demo", dry_run=False)

    assert result["bytes_deleted"] >= len(b"orphan") + len(b"temporary")
    assert not orphan_zip.exists()
    assert not orphan_manifest.exists()
    assert not orphan_tmp.exists()


def test_raw_capture_does_not_mark_business_success_complete_without_capture_contract(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)

    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={"device_uuid": "ac-1"},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[{"command": "display version", "success": True, "output": "x"}],
        status="SUCCESS",
        context={"expected_commands": ["display version", "display interface"]},
    )

    assert result["integrity_status"] == "PARTIAL"
    assert result["integrity_reason"] == "expected_commands_missing"


def test_raw_capture_checks_integrity_for_each_ap_execution(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={"device_uuid": "ac-1"},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[
            {"command": "display lldp neighbor-information list", "success": True, "output": "A", "execution_id": "run:ap-a", "ap_identity": {"ap_uuid": "ap-a"}},
            {"command": "display transceiver diagnosis interface", "success": True, "output": "A", "execution_id": "run:ap-a", "ap_identity": {"ap_uuid": "ap-a"}},
            {"command": "display lldp neighbor-information list", "success": True, "output": "B", "execution_id": "run:ap-b", "ap_identity": {"ap_uuid": "ap-b"}},
        ],
        status="SUCCESS",
        context={
            "expected_ap_commands": [
                {"execution_id": "run:ap-a", "ap_identity": {"ap_uuid": "ap-a"}, "expected_commands": [
                    "display lldp neighbor-information list", "display transceiver diagnosis interface",
                ]},
                {"execution_id": "run:ap-b", "ap_identity": {"ap_uuid": "ap-b"}, "expected_commands": [
                    "display lldp neighbor-information list", "display transceiver diagnosis interface",
                ]},
            ],
        },
    )

    assert result["integrity_status"] == "PARTIAL"
    assert result["integrity_reason"] == "ap_command_capture_incomplete"
    assert [item["integrity_status"] for item in result["per_ap_integrity"]] == ["COMPLETE", "PARTIAL"]


def test_raw_capture_failed_write_reconciles_under_global_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    original_write_index = store._write_usage_index
    calls = {"count": 0}

    def fail_first(total: int) -> None:
        calls["count"] += 1
        if calls["count"] == 1:
            raise OSError("injected index failure")
        original_write_index(total)

    monkeypatch.setattr(store, "_write_usage_index", fail_first)

    def write(task: str) -> object:
        try:
            return store.record_batch(
                site_name="demo",
                task_id=task,
                session_id=task,
                device={},
                protocol="telnet",
                task_type="trackside_ap_optical",
                command_results=[{"command": "display version", "success": True, "output": task}],
                status="SUCCESS",
            )
        except Exception as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [future.result() for future in [pool.submit(write, "task-a"), pool.submit(write, "task-b")]]

    assert sum(isinstance(item, dict) and item.get("stored") is True for item in results) == 1
    assert store.usage("demo")["global_bytes"] == sum(
        path.stat().st_size
        for path in paths.diagnostic_raw_capture_root("demo").iterdir()
        if path.is_file() and not path.name.startswith(".")
    )


def test_raw_capture_redacts_nested_manifest_context_and_summary(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)

    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={"device_uuid": "ac-1"},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[],
        parsed_summary=[{"nested": {"token": "secret-token"}, "error_message": "password=secret-pass"}],
        context={"nested": {"password": "secret-password", "url": "ssh://u:secret-url@host"}},
        status="PARTIAL",
    )
    manifest = json.loads((paths.diagnostic_raw_capture_root("demo") / f"{result['capture_id']}.manifest.json").read_text(encoding="utf-8"))

    assert manifest["context"]["nested"]["password"] == "<REDACTED>"
    assert manifest["parsed_result_summary"][0]["nested"]["token"] == "<REDACTED>"
    assert "secret-pass" not in json.dumps(manifest, ensure_ascii=False)


def test_raw_capture_scopes_retries_and_ac_enable_without_changing_archive(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    commands = [
        {"command": "same", "success": True, "output": "ac", "execution_id": "run:ac", "scope": "ac"},
        {"command": "same", "success": False, "output": "initial failure", "execution_id": "ap-a"},
        {"command": "same", "success": True, "output": "重试结果\n第二行", "execution_id": "ap-a", "retry": True},
        {"command": "empty", "success": True, "output": "", "execution_id": "ap-a"},
        {"command": "same", "success": False, "output": "other failure", "execution_id": "ap-b"},
        {"command": "missing", "success": True, "output": "unassigned"},
        {"command": "literal", "success": True, "output": "space ID", "execution_id": " "},
    ]
    result = RawCaptureStore(paths).record_batch(
        site_name="demo",
        task_id="same-task",
        session_id="same-session",
        device={"device_uuid": "ac-1"},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=commands,
        status="SUCCESS",
        context={"expected_ap_commands": [
            {"execution_id": "ap-a", "expected_commands": ["same", "missing", "empty", "missing"]},
            {"execution_id": "ap-a", "expected_commands": ["same"]},
            {"execution_id": "ap-b", "expected_commands": ["same"]},
            {"execution_id": "", "expected_commands": ["missing"]},
            {"execution_id": " ", "expected_commands": ["literal"]},
            "ignored entry",
        ]},
    )

    assert result["integrity_reason"] == "ap_command_capture_incomplete"
    assert [
        (item["execution_id"], item["record_count"], item["captured_commands"],
         item["missing_commands"], item["failed_commands"], item["integrity_status"])
        for item in result["per_ap_integrity"]
    ] == [
        ("ap-a", 3, ["empty", "same"], ["missing", "missing"], ["empty"], "PARTIAL"),
        ("ap-a", 3, ["empty", "same"], [], [], "COMPLETE"),
        ("ap-b", 1, ["same"], [], ["same"], "PARTIAL"),
        ("", 0, [], ["missing"], [], "PARTIAL"),
        (" ", 1, ["literal"], [], [], "COMPLETE"),
    ]
    with zipfile.ZipFile(str(result["archive_path"])) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        raw_lines = archive.read("commands.jsonl")
        records = [json.loads(line) for line in raw_lines.splitlines()]
    assert raw_lines == b"".join(
        (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        for record in records
    )
    assert hashlib.sha256(raw_lines).hexdigest() == manifest["content_sha256"]
    assert manifest["per_ap_integrity"] == result["per_ap_integrity"]
    assert [record["raw_output"] for record in records] == [command["output"] for command in commands]
    assert [record["sequence"] for record in records] == list(range(1, len(commands) + 1))
    assert records[0]["scope"] == "ac"
    assert records[2]["retry"] is True


def test_raw_capture_does_not_scan_history_before_cleanup_that_will_measure_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    store.usage("demo")
    original = store._usage_signature
    calls = 0

    def count_signature() -> dict[str, str]:
        nonlocal calls
        calls += 1
        return original()

    monkeypatch.setattr(store, "_usage_signature", count_signature)
    result = store.record_batch(
        site_name="demo",
        task_id="task",
        session_id="session",
        device={},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[{"command": "display version", "success": True, "output": "fixture"}],
        status="SUCCESS",
    )
    assert result["stored"] is True
    # One pre-write quota check (shared with the due cleanup), one refreshed
    # index after publishing. Deferred cleanups add no scans at all.
    assert calls == 2
    assert store.usage("demo")["global_bytes"] >= Path(str(result["archive_path"])).stat().st_size


def _record_fixture(store: RawCaptureStore, *, task: str, session: str):
    return store.record_batch(
        site_name="demo",
        task_id=task,
        session_id=session,
        device={},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[{"command": "display version", "success": True, "output": "fixture"}],
        status="SUCCESS",
    )


def _expire_manifest(paths: PathResolver, capture_id: object) -> None:
    manifest = paths.diagnostic_raw_capture_root("demo") / f"{capture_id}.manifest.json"
    value = json.loads(manifest.read_text(encoding="utf-8"))
    value["ended_at"] = "2000-01-01T00:00:00+00:00"
    manifest.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def test_raw_capture_record_batch_defers_cleanup_until_due(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    first = _record_fixture(store, task="task-1", session="session-1")
    _expire_manifest(paths, first["capture_id"])

    cleanup_item_calls = 0
    original_cleanup_items = store._cleanup_items

    def counting_cleanup_items(site_name: str):
        nonlocal cleanup_item_calls
        cleanup_item_calls += 1
        return original_cleanup_items(site_name)

    store._cleanup_items = counting_cleanup_items

    second = _record_fixture(store, task="task-2", session="session-2")
    assert second["stored"] is True
    assert cleanup_item_calls == 0
    assert {item["capture_id"] for item in store.list("demo")} == {
        str(first["capture_id"]),
        str(second["capture_id"]),
    }

    marker = store._cleanup_marker_path()
    aged = marker.stat().st_mtime - 7200
    os.utime(marker, (aged, aged))
    third = _record_fixture(store, task="task-3", session="session-3")
    assert third["stored"] is True
    assert cleanup_item_calls >= 1
    assert {item["capture_id"] for item in store.list("demo")} == {
        str(second["capture_id"]),
        str(third["capture_id"]),
    }


def test_raw_capture_capacity_pressure_runs_cleanup_despite_fresh_marker(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths).update_explicit({RAW_CAPTURE_MAX_GB_KEY: 1})
    store = RawCaptureStore(paths)
    first = _record_fixture(store, task="task-1", session="session-1")
    _expire_manifest(paths, first["capture_id"])
    root = paths.diagnostic_raw_capture_root("demo")
    sparse = root / ("f" * 32 + ".bin")
    with sparse.open("wb") as stream:
        stream.truncate(1024**3 - 1000)

    rejected = _record_fixture(store, task="task-2", session="session-2")

    assert rejected["stored"] is False
    assert rejected["reason"] == "capacity_limit"
    # Capacity pressure forced the deferred cleanup to run immediately.
    assert store.list("demo") == []

    sparse.unlink()
    stored = _record_fixture(store, task="task-3", session="session-3")
    assert stored["stored"] is True


def test_raw_capture_cleanup_items_use_manifest_head_for_new_layout(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[{"command": "display version", "success": True, "output": "x"}],
        status="SUCCESS",
        context={"blob": "x" * 200_000},
    )
    capture_id = str(result["capture_id"])
    manifest = json.loads(
        (paths.diagnostic_raw_capture_root("demo") / f"{capture_id}.manifest.json").read_text(encoding="utf-8")
    )

    items = store._cleanup_items("demo")

    assert len(items) == 1
    assert set(items[0]) == {"capture_id", "started_at", "ended_at", "archive_size_bytes"}
    assert items[0]["capture_id"] == capture_id
    assert items[0]["ended_at"] == manifest["ended_at"]
    assert items[0]["archive_size_bytes"] == Path(str(result["archive_path"])).stat().st_size


def test_raw_capture_cleanup_items_fall_back_when_head_capture_mismatches_file(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    result = _record_fixture(store, task="task-1", session="session-1")
    capture_id = str(result["capture_id"])
    _expire_manifest(paths, capture_id)
    manifest_path = paths.diagnostic_raw_capture_root("demo") / f"{capture_id}.manifest.json"
    value = json.loads(manifest_path.read_text(encoding="utf-8"))
    value["capture_id"] = "f" * 32
    manifest_path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")

    assert store._cleanup_items("demo") == []
    assert store.cleanup(site_name="demo", dry_run=False)["deleted"] == 0
    assert manifest_path.exists()


def test_raw_capture_cleanup_items_fall_back_for_legacy_manifest_layout(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
    _settings(paths)
    store = RawCaptureStore(paths)
    result = store.record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[{"command": "display version", "success": True, "output": "x"}],
        status="SUCCESS",
        context={"blob": "x" * 200_000},
    )
    capture_id = str(result["capture_id"])
    manifest_path = paths.diagnostic_raw_capture_root("demo") / f"{capture_id}.manifest.json"
    value = json.loads(manifest_path.read_text(encoding="utf-8"))
    legacy = {
        "per_ap_integrity": value["per_ap_integrity"],
        "context": value["context"],
        "capture_id": capture_id,
        "started_at": value["started_at"],
        "ended_at": "2000-01-01T00:00:00+00:00",
    }
    manifest_path.write_text(json.dumps(legacy, ensure_ascii=False, indent=2), encoding="utf-8")

    items = store._cleanup_items("demo")

    assert len(items) == 1
    assert items[0]["ended_at"] == "2000-01-01T00:00:00+00:00"
    assert store.cleanup(site_name="demo", dry_run=False)["deleted"] == 1
