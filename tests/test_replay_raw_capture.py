from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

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
from scripts.dev import replay_raw_capture


def test_replay_preserves_same_command_outputs_per_ap(tmp_path: Path, monkeypatch) -> None:
    paths = PathResolver(data_root=tmp_path)
    SettingsStore(paths).update_explicit({
        RAW_CAPTURE_ENABLED_KEY: True,
        RAW_CAPTURE_RETENTION_DAYS_KEY: 30,
        RAW_CAPTURE_MAX_GB_KEY: 50,
        RAW_CAPTURE_MIN_FREE_GB_KEY: 1,
        RAW_CAPTURE_COMPRESSION_KEY: True,
        RAW_CAPTURE_AUTO_CLEANUP_KEY: False,
    })
    result = RawCaptureStore(paths).record_batch(
        site_name="demo",
        task_id="task-1",
        session_id="session-1",
        device={},
        protocol="telnet",
        task_type="trackside_ap_optical",
        command_results=[
            {"result": {"command": "display lldp neighbor-information list", "success": True, "output": "lldp-ap-1"}, "ap_identity": {"ap_uuid": "ap-1"}, "execution_id": "run:ap-1"},
            {"result": {"command": "display transceiver diagnosis interface", "success": True, "output": "optical-ap-1"}, "ap_identity": {"ap_uuid": "ap-1"}, "execution_id": "run:ap-1"},
            {"result": {"command": "display lldp neighbor-information list", "success": True, "output": "lldp-ap-2"}, "ap_identity": {"ap_uuid": "ap-2"}, "execution_id": "run:ap-2"},
            {"result": {"command": "display transceiver diagnosis interface", "success": False, "output": "failed"}, "ap_identity": {"ap_uuid": "ap-2"}, "execution_id": "run:ap-2", "retry": True},
            {"result": {"command": "display transceiver diagnosis interface", "success": True, "output": "optical-ap-2"}, "ap_identity": {"ap_uuid": "ap-2"}, "execution_id": "run:ap-2", "retry": True},
            {"result": {"command": "display lldp neighbor-information list", "success": True, "output": "lldp-ap-3"}, "ap_identity": {"ap_uuid": "ap-3"}, "execution_id": "run:ap-3"},
            {"result": {"command": "display transceiver diagnosis interface", "success": True, "output": "optical-ap-3"}, "ap_identity": {"ap_uuid": "ap-3"}, "execution_id": "run:ap-3"},
        ],
        status="SUCCESS",
    )
    monkeypatch.setattr(replay_raw_capture, "parse_fit_ap_optical", lambda lldp, optical, *_: {"lldp": lldp, "optical": optical})

    replayed = replay_raw_capture.replay_fit_ap(Path(str(result["archive_path"])))

    assert replayed["target_count"] == 3
    assert {item["identity"]["ap_uuid"] for item in replayed["parsed"]} == {"ap-1", "ap-2", "ap-3"}
    ap2 = next(item for item in replayed["parsed"] if item["identity"]["ap_uuid"] == "ap-2")
    assert ap2["parsed"]["optical"] == "optical-ap-2"


def test_replay_groups_retries_by_execution_without_cross_execution_mixing(tmp_path: Path, monkeypatch) -> None:
    commands = [
        {"sequence": 1, "command": "display lldp neighbor-information list", "success": True, "cleaned_output": "old-lldp", "execution_id": "old", "ap_identity": {"ap_uuid": "ap-1"}},
        {"sequence": 2, "command": "display transceiver diagnosis interface", "success": False, "cleaned_output": "old-optical-failed", "execution_id": "old", "ap_identity": {"ap_uuid": "ap-1"}},
        {"sequence": 3, "command": "display lldp neighbor-information list", "success": True, "cleaned_output": "new-lldp", "execution_id": "new", "ap_identity": {"ap_uuid": "ap-1", "ap_name": "renamed"}},
        {"sequence": 4, "command": "display transceiver diagnosis interface", "success": True, "cleaned_output": "new-optical", "execution_id": "new", "ap_identity": {"ap_uuid": "ap-1", "ap_name": "renamed"}},
    ]
    content = "".join(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n" for item in commands).encode()
    manifest = {
        "schema_version": 1,
        "capture_id": "a" * 32,
        "site_id": "demo",
        "session_id": "session-1",
        "command_count": len(commands),
        "content_sha256": hashlib.sha256(content).hexdigest(),
        "capture_layer": "decoded_command_output",
        "parser": {"id": "test", "version": "1"},
    }
    archive = tmp_path / "capture.zip"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("manifest.json", json.dumps(manifest))
        package.writestr("commands.jsonl", content)
    monkeypatch.setattr(replay_raw_capture, "parse_fit_ap_optical", lambda lldp, optical, *_: {"lldp": lldp, "optical": optical})

    result = replay_raw_capture.replay_fit_ap(archive)

    target = result["parsed"][0]
    assert target["selected_execution_id"] == "new"
    assert target["selected_execution_complete"] is True
    assert target["parsed"] == {"lldp": "new-lldp", "optical": "new-optical"}
    assert len(target["executions"]) == 2


def test_replay_rejects_incomplete_new_schema_contract(tmp_path: Path) -> None:
    archive = tmp_path / "missing-fields.zip"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("manifest.json", json.dumps({"schema_version": 1, "capture_id": "b" * 32}))
        package.writestr("commands.jsonl", "")

    with pytest.raises(ValueError, match="新格式字段"):
        replay_raw_capture._read_capture(archive)


@pytest.mark.parametrize("schema_version", [-1, 2, True, "1", ""])
def test_replay_rejects_unknown_or_non_integer_schema_versions(tmp_path: Path, schema_version: object) -> None:
    archive = tmp_path / "invalid-schema.zip"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("manifest.json", json.dumps({"schema_version": schema_version, "capture_id": "c" * 32}))
        package.writestr("commands.jsonl", "")

    with pytest.raises(ValueError, match="schema_version"):
        replay_raw_capture._read_capture(archive)


def test_replay_accepts_explicit_legacy_schema_zero(tmp_path: Path) -> None:
    archive = tmp_path / "legacy.zip"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("manifest.json", json.dumps({"schema_version": 0, "capture_id": "d" * 32}))
        package.writestr("commands.jsonl", "{}\n")

    manifest, commands = replay_raw_capture._read_capture(archive)

    assert manifest["schema_version"] == 0
    assert commands == [{}]


def test_replay_does_not_complete_multiple_records_without_stable_identity(tmp_path: Path) -> None:
    content = b'{"sequence":1,"command":"display lldp neighbor-information list","success":true,"cleaned_output":"lldp"}\n{"sequence":2,"command":"display transceiver diagnosis interface","success":true,"cleaned_output":"optical"}\n'
    manifest = {
        "schema_version": 1,
        "capture_id": "e" * 32,
        "site_id": "demo",
        "session_id": "session-1",
        "command_count": 2,
        "content_sha256": hashlib.sha256(content).hexdigest(),
        "capture_layer": "decoded_command_output",
        "parser": {"id": "test"},
    }
    archive = tmp_path / "unresolved.zip"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("manifest.json", json.dumps(manifest))
        package.writestr("commands.jsonl", content)

    result = replay_raw_capture.replay_fit_ap(archive)

    assert result["parsed"][0]["identity_resolution"] == "UNRESOLVED"
    assert result["parsed"][0]["selected_execution_complete"] is False
    assert result["parsed"][0]["parsed"] == {}


def test_replay_rejects_conflicting_stable_identity(tmp_path: Path) -> None:
    commands = [
        {"sequence": 1, "command": "display lldp neighbor-information list", "success": True, "cleaned_output": "lldp", "execution_id": "run", "ap_identity": {"ap_uuid": "ap-1", "ap_mac": "00:11:22:33:44:55"}},
        {"sequence": 2, "command": "display transceiver diagnosis interface", "success": True, "cleaned_output": "optical", "execution_id": "run", "ap_identity": {"ap_uuid": "ap-1", "ap_mac": "00:11:22:33:44:66"}},
    ]
    content = "".join(json.dumps(item) + "\n" for item in commands).encode()
    manifest = {
        "schema_version": 1,
        "capture_id": "f" * 32,
        "site_id": "demo",
        "session_id": "session-1",
        "command_count": 2,
        "content_sha256": hashlib.sha256(content).hexdigest(),
        "capture_layer": "decoded_command_output",
        "parser": {"id": "test"},
    }
    archive = tmp_path / "conflict.zip"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("manifest.json", json.dumps(manifest))
        package.writestr("commands.jsonl", content)

    with pytest.raises(ValueError, match="冲突"):
        replay_raw_capture.replay_fit_ap(archive)
