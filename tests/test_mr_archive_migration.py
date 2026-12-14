from __future__ import annotations

import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from scripts.maintenance.mr_archive_migration import (
    MrArchiveMigrationError,
    inspect_archive,
    migrate_archive,
    safe_folder_name,
)


def _write_package(path: Path, *, unsafe: bool = False) -> None:
    root = "session-root"
    with ZipFile(path, "w") as archive:
        archive.writestr(
            f"{root}/manifest.json",
            json.dumps({"package_type": "netconsole_agent_collect_package", "task_type": "mr_realtime_collect"}),
        )
        archive.writestr(
            f"{root}/session_meta.json",
            json.dumps({"session_id": "session-1", "mr_name": "MR/1", "device_id": "device-1"}),
        )
        archive.writestr(f"{root}/raw/fping_v5_samples.jsonl", "")
        if unsafe:
            archive.writestr(f"{root}/../escape.txt", "bad")


def test_archive_inspection_rejects_path_traversal(tmp_path: Path) -> None:
    package = tmp_path / "source.zip"
    _write_package(package, unsafe=True)

    with pytest.raises(MrArchiveMigrationError, match="unsafe archive member"):
        inspect_archive(package)


def test_archive_migration_is_current_and_refuses_overwrite(tmp_path: Path) -> None:
    package = tmp_path / "source.zip"
    destination = tmp_path / "candidate"
    _write_package(package)

    report = migrate_archive(package, destination, site_id="site-1", enforce_test_root=False)

    assert report["status"] == "PASS_PARTIAL"
    assert report["parsed_contract"]["current"] is True
    assert (destination / "migrations" / "mr-archive-report.json").is_file()
    metadata = json.loads(next(destination.glob("sites/site-1/files/rail_transit/online_mr/*/sessions/session-1/session_meta.json")).read_text())
    assert metadata["device_id"] is None
    assert metadata["source_device_id"] == "device-1"
    assert metadata["site"] == "site-1"
    with pytest.raises(MrArchiveMigrationError, match="refusing overwrite"):
        migrate_archive(package, destination, site_id="site-1", enforce_test_root=False)


def test_safe_folder_name_is_deterministic() -> None:
    assert safe_folder_name("MR/1") == "MR_1"
    assert safe_folder_name("...") == "mr"
