from __future__ import annotations

import json
import zipfile
from pathlib import Path

from netconsole.core.paths import PathResolver
from netconsole.core.settings import SettingsStore
from netconsole.services.raw_capture import (
    RAW_CAPTURE_AUTO_CLEANUP_KEY,
    RAW_CAPTURE_COMPRESSION_KEY,
    RAW_CAPTURE_ENABLED_KEY,
    RAW_CAPTURE_MAX_GB_KEY,
    RAW_CAPTURE_MIN_FREE_GB_KEY,
    RAW_CAPTURE_RETENTION_DAYS_KEY,
    RawCaptureStore,
)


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


def test_raw_capture_is_off_without_creating_a_diagnostic_directory(tmp_path: Path) -> None:
    paths = PathResolver(data_root=tmp_path)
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
