from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from netconsole.core.paths import PathResolver
from netconsole.core.database import Database
from netconsole.models.wps_sync import TRACKSIDE_AP_WPS_BUSINESS_KEY, WpsTargetType
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.wps_sync_repository import WpsSyncRepository
from netconsole.backend.api.main import _current_site_name
from netconsole.services.job_center.job_context import JobContext
from netconsole.services.job_center.handlers.site_jobs import site_export as run_site_export
from netconsole.services.ap_identity import ApIdentityQueryService
from netconsole.services.site_storage import (
    DataRootApplicationService,
    SiteApplicationService,
    SitePackageService,
    SiteRecord,
    SiteStorageError,
    validate_display_name,
    validate_site_id,
)
from netconsole.services.site_manager import SiteManager
from netconsole.services.site_lifecycle import SiteCleanupApplicationService
from netconsole.services.site_package_staging import SitePackageStagingLifecycle


def _paths(tmp_path: Path) -> PathResolver:
    app = tmp_path / "app"
    app.mkdir(parents=True)
    return PathResolver(app_root=app, data_root=tmp_path / "data-root")


def _create_auxiliary_sqlite(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE samples (value TEXT NOT NULL)")
        connection.execute("INSERT INTO samples (value) VALUES (?)", (value,))
        connection.commit()
    finally:
        connection.close()


def _set_device_station(
    database_path: Path,
    device_uuid: str,
    station_name: str,
    updated_at: str,
) -> None:
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "INSERT INTO rail_device_engineering "
            "(device_uuid, station_id, station_name, project_phase, updated_at) "
            "VALUES (?, '', ?, 'unspecified', ?) "
            "ON CONFLICT(device_uuid) DO UPDATE SET "
            "station_name=excluded.station_name, updated_at=excluded.updated_at",
            (device_uuid, station_name, updated_at),
        )
        connection.commit()
def _test_wps_protection(value: bytes, entropy: bytes) -> bytes:
    key = hashlib.sha256(entropy).digest()
    return bytes(item ^ key[index % len(key)] for index, item in enumerate(value))


def test_site_package_staging_recovers_interrupted_internal_and_publish_work(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    lifecycle = SitePackageStagingLifecycle(paths)
    internal = paths.temp_dir / "netconsole-site-export-interrupted"
    internal.mkdir(parents=True)
    (internal / "devices.db").write_bytes(b"sqlite-staging")
    batch = paths.temp_dir / "netconsole-batch-lightweight-interrupted"
    batch.mkdir(parents=True)
    (batch / "site-one.zip").write_bytes(b"zip-staging")
    imported = paths.temp_dir / "site-import-staging" / "interrupted"
    imported.mkdir(parents=True)
    (imported / "tasks.sqlite").write_bytes(b"sqlite-staging")

    destination = (tmp_path / "exports" / "site.ncsite").resolve()
    destination.parent.mkdir(parents=True)
    operation_id = "a" * 32
    publish = destination.with_name(f".{destination.name}.{operation_id}.tmp")
    publish.write_bytes(b"partial-package")
    lifecycle.journal_dir.mkdir(parents=True)
    (lifecycle.journal_dir / f"{operation_id}.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "operation_id": operation_id,
                "staging_path": str(publish),
                "destination_path": str(destination),
            }
        ),
        encoding="utf-8",
    )

    result = lifecycle.recover_orphans()

    assert result.to_dict() == {
        "status": "PASS",
        "removed_internal_entries": 3,
        "removed_publish_files": 1,
        "removed_journals": 1,
        "restored_site_imports": 0,
        "completed_site_imports": 0,
        "restored_sync_imports": 0,
        "completed_sync_imports": 0,
        "pending_sync_imports": 0,
        "rolled_back_lightweight_assets": 0,
        "completed_lightweight_assets": 0,
        "failures": [],
    }
    assert not internal.exists()
    assert not batch.exists()
    assert not imported.exists()
    assert not publish.exists()
    assert lifecycle.recover_orphans().status == "PASS"


def test_site_package_staging_recovery_rejects_unbound_external_path(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    lifecycle = SitePackageStagingLifecycle(paths)
    operation_id = "b" * 32
    destination = (tmp_path / "exports" / "site.ncsite").resolve()
    protected = (tmp_path / "protected.txt").resolve()
    protected.write_text("protect", encoding="utf-8")
    lifecycle.journal_dir.mkdir(parents=True)
    journal = lifecycle.journal_dir / f"{operation_id}.json"
    journal.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "operation_id": operation_id,
                "staging_path": str(protected),
                "destination_path": str(destination),
            }
        ),
        encoding="utf-8",
    )

    result = lifecycle.recover_orphans()

    assert result.status == "PARTIAL"
    assert protected.read_text(encoding="utf-8") == "protect"
    assert journal.is_file()


@pytest.mark.parametrize("mode", ["structured", "raw", "legacy-raw", "missing-mode", "invalid-mode", "assets-phase", "database-intent"])
def test_site_sync_import_startup_recovery_only_removes_verified_assets(
    tmp_path: Path, mode: str,
) -> None:
    staged_asset_phase = mode in {"assets-phase", "database-intent"}
    if staged_asset_phase and os.name != "posix":
        pytest.skip("differentiated file-phase journal is POSIX-only")
    paths = _paths(tmp_path)
    lifecycle = SitePackageStagingLifecycle(paths)
    operation_id = "1" * 32
    import_uuid = "11111111-1111-1111-1111-111111111111"
    target = paths.sites_dir / "line-one"
    devices = target / "db" / "devices.db"
    tasks = target / "db" / "tasks.db"
    metadata = target / "site_meta.json"
    recovery = target / "files" / "backups" / f"sync-import-{import_uuid}"
    audit = target / "sync" / "imports" / f"{import_uuid}.json"
    _create_auxiliary_sqlite(devices, "after")
    _create_auxiliary_sqlite(tasks, "after")
    metadata.write_text('{"revision":2}', encoding="utf-8")
    _create_auxiliary_sqlite(recovery / "db" / "devices.db", "before")
    _create_auxiliary_sqlite(recovery / "db" / "tasks.db", "before")
    (recovery / "site_meta.json").write_text('{"revision":1}', encoding="utf-8")
    journal = lifecycle.begin_sync_import(
        operation_id=operation_id,
        target=target,
        recovery=recovery,
        package_id="package-1",
        package_sha256="a" * 64,
        base_revision=1,
        raw_only=mode not in {"structured", "assets-phase", "database-intent"},
        staged_asset_phase=staged_asset_phase,
        devices_existed=True,
        tasks_existed=True,
        metadata_existed=True,
        audit_path=audit,
    )
    lifecycle.mark_sync_import(journal, "PREPARED")
    if staged_asset_phase:
        lifecycle.mark_sync_import(journal, "ASSETS_APPLYING")
    if mode != "assets-phase":
        lifecycle.mark_sync_import(journal, "APPLYING")
    if mode in {"raw", "assets-phase"}:
        for reserved in (target / "db/devices.db", target / "DB/devices.db-wal", target / "db/extra/../tasks.db-shm"):
            with pytest.raises(ValueError, match="cannot register a database path"):
                lifecycle.record_sync_import_created_path(journal, reserved)
    created = target / "files" / "sync-imports" / "new.log"
    lifecycle.record_sync_import_created_path(journal, created)
    created.parent.mkdir(parents=True)
    created.write_text("new", encoding="utf-8")
    if mode != "assets-phase":
        audit.parent.mkdir(parents=True)
        audit.write_text("{}", encoding="utf-8")

    if mode in {"legacy-raw", "missing-mode", "invalid-mode"}:
        journal_payload = json.loads(journal.read_text(encoding="utf-8"))
        if mode == "legacy-raw":
            journal_payload["schema_version"] = 1
        elif mode == "missing-mode":
            journal_payload.pop("raw_only")
        else:
            journal_payload["raw_only"] = "true"
        journal.write_text(json.dumps(journal_payload), encoding="utf-8")

    result = lifecycle.recover_orphans()
    untrusted_mode = mode in {"missing-mode", "invalid-mode"}
    if untrusted_mode:
        assert result.failures and journal.is_file() and recovery.is_dir()
        assert created.read_text(encoding="utf-8") == "new"
        assert json.loads(metadata.read_text(encoding="utf-8"))["revision"] == 2
    else:
        assert result.failures == []

    expected = ("after",)
    with sqlite3.connect(devices) as connection:
        assert connection.execute("SELECT value FROM samples").fetchone() == expected
    with sqlite3.connect(tasks) as connection:
        assert connection.execute("SELECT value FROM samples").fetchone() == expected
    if untrusted_mode:
        return
    if mode in {"structured", "legacy-raw", "database-intent"}:
        assert result.status == "PARTIAL"
        assert result.pending_sync_imports == 1 and result.restored_sync_imports == 0
        assert lifecycle.has_pending_structured_sync_import(target)
        assert not lifecycle.has_pending_structured_sync_import(paths.sites_dir / "another-site")
        assert created.read_text(encoding="utf-8") == "new"
        assert json.loads(metadata.read_text(encoding="utf-8"))["revision"] == 2
        assert audit.is_file() and journal.is_file() and recovery.is_dir()
        assert lifecycle.recover_orphans().pending_sync_imports == 1
        return
    assert result.pending_sync_imports == 0
    assert json.loads(metadata.read_text(encoding="utf-8"))["revision"] == (2 if mode == "assets-phase" else 1)
    assert not created.exists()
    assert not audit.exists()
    assert not recovery.exists()
    assert not journal.exists()
    assert result.restored_sync_imports == 1


@pytest.mark.parametrize("task_sha_matches", [True, False])
def test_sync_import_with_task_receipt_without_device_receipt_stays_pending(
    tmp_path: Path, task_sha_matches: bool,
) -> None:
    from contextlib import closing

    from netconsole.services.site_package_staging import write_local_sync_receipt
    from netconsole.services.site_sync import _pending_database_recovery
    from netconsole.services.site_storage import SiteStorageError

    paths = _paths(tmp_path)
    lifecycle = SitePackageStagingLifecycle(paths)
    import_uuid = "22222222-2222-2222-2222-222222222222"
    operation_id = import_uuid.replace("-", "")
    site_uuid = "site-33333333-3333-3333-3333-333333333333"
    target = paths.sites_dir / "line-two"
    recovery = target / "files" / "backups" / f"sync-import-{import_uuid}"
    audit = target / "sync" / "imports" / f"{import_uuid}.json"
    devices = target / "db" / "devices.db"
    tasks = target / "db" / "tasks.db"
    _create_auxiliary_sqlite(devices, "subsequent-edit")
    _create_auxiliary_sqlite(tasks, "committed-tasks")
    _create_auxiliary_sqlite(recovery / "db" / "devices.db", "old-snapshot")
    with closing(sqlite3.connect(tasks)) as db, db:
        digest = "b" * 64 if task_sha_matches else "c" * 64
        write_local_sync_receipt(db, (operation_id, digest, site_uuid), "tasks")
    journal = lifecycle.begin_sync_import(
        operation_id=operation_id, target=target, recovery=recovery,
        audit_path=audit, package_id="package-2", package_sha256="b" * 64,
        base_revision=4, raw_only=False, devices_existed=True,
        tasks_existed=True, metadata_existed=True, receipt_site_uuid=site_uuid,
    )
    lifecycle.mark_sync_import(journal, "PREPARED")
    lifecycle.mark_sync_import(journal, "APPLYING")

    for _ in range(2):
        cold = SitePackageStagingLifecycle(paths)
        result = cold.recover_orphans()
        assert result.status == "PARTIAL"
        assert result.pending_sync_imports == 1 and result.completed_sync_imports == 0
        stage = cold.pending_structured_sync_stage(target)
        with pytest.raises(SiteStorageError) as blocked:
            _pending_database_recovery(stage)
        assert blocked.value.code == "SITE_IMPORT_RECOVERY_REQUIRED"
        expected = (
            "任务库提交已确认，但缺少设备库提交证据，与正常提交顺序不符"
            if task_sha_matches else "尚未取得可核对的提交证据"
        )
        assert expected in str(blocked.value)
        assert journal.is_file() and recovery.is_dir()
        with closing(sqlite3.connect(devices)) as db:
            assert db.execute("SELECT value FROM samples").fetchone() == ("subsequent-edit",)
        with closing(sqlite3.connect(tasks)) as db:
            assert db.execute("SELECT value FROM samples").fetchone() == ("committed-tasks",)
            assert db.execute("SELECT role FROM netconsole_sync_commit_receipt").fetchall() == [("tasks",)]


def test_site_sync_import_startup_recovery_keeps_applied_operation(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    lifecycle = SitePackageStagingLifecycle(paths)
    operation_id = "2" * 32
    import_uuid = "22222222-2222-2222-2222-222222222222"
    target = paths.sites_dir / "line-two"
    recovery = target / "files" / "backups" / f"sync-import-{import_uuid}"
    audit = target / "sync" / "imports" / f"{import_uuid}.json"
    _create_auxiliary_sqlite(target / "db" / "devices.db", "committed")
    (target / "site_meta.json").write_text('{"revision":5}', encoding="utf-8")
    _create_auxiliary_sqlite(recovery / "db" / "devices.db", "before")
    journal = lifecycle.begin_sync_import(
        operation_id=operation_id,
        target=target,
        recovery=recovery,
        package_id="package-2",
        package_sha256="b" * 64,
        base_revision=4,
        raw_only=False,
        devices_existed=True,
        tasks_existed=False,
        metadata_existed=False,
        audit_path=audit,
    )
    lifecycle.mark_sync_import(journal, "PREPARED")
    lifecycle.mark_sync_import(journal, "APPLYING")
    audit.parent.mkdir(parents=True)
    audit.write_text(
        json.dumps(
            {
                "package_id": "package-2",
                "package_sha256": "b" * 64,
                "applied_revision": 5,
            }
        ),
        encoding="utf-8",
    )
    lifecycle.mark_sync_import(journal, "APPLIED", applied_revision=5)

    result = lifecycle.recover_orphans()

    with sqlite3.connect(target / "db" / "devices.db") as connection:
        assert connection.execute("SELECT value FROM samples").fetchone() == ("committed",)
    assert recovery.is_dir()
    assert audit.is_file()
    assert not journal.exists()
    assert result.completed_sync_imports == 1


@pytest.mark.parametrize("metadata", [None, '{"revision":4}'])
def test_site_sync_applied_recovery_requires_published_target_revision(
    tmp_path: Path,
    metadata: str | None,
) -> None:
    paths = _paths(tmp_path)
    lifecycle = SitePackageStagingLifecycle(paths)
    operation_id = "3" * 32
    import_uuid = "33333333-3333-3333-3333-333333333333"
    target = paths.sites_dir / "line-three"
    recovery = target / "files" / "backups" / f"sync-import-{import_uuid}"
    audit = target / "sync" / "imports" / f"{import_uuid}.json"
    _create_auxiliary_sqlite(target / "db" / "devices.db", "unverified")
    _create_auxiliary_sqlite(recovery / "db" / "devices.db", "before")
    if metadata is not None:
        (target / "site_meta.json").write_text(metadata, encoding="utf-8")
    journal = lifecycle.begin_sync_import(
        operation_id=operation_id,
        target=target,
        recovery=recovery,
        package_id="package-3",
        package_sha256="c" * 64,
        base_revision=4,
        raw_only=False,
        devices_existed=True,
        tasks_existed=False,
        metadata_existed=False,
        audit_path=audit,
    )
    lifecycle.mark_sync_import(journal, "PREPARED")
    lifecycle.mark_sync_import(journal, "APPLYING")
    audit.parent.mkdir(parents=True)
    audit.write_text(
        json.dumps(
            {
                "package_id": "package-3",
                "package_sha256": "c" * 64,
                "applied_revision": 5,
            }
        ),
        encoding="utf-8",
    )
    lifecycle.mark_sync_import(journal, "APPLIED", applied_revision=5)

    result = lifecycle.recover_orphans()

    assert result.completed_sync_imports == 0
    assert result.failures and result.failures[0]["path"] == str(journal)
    assert journal.is_file()
    assert recovery.is_dir()
    assert audit.is_file()


def test_site_package_staging_recovers_interrupted_site_replacement(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    lifecycle = SitePackageStagingLifecycle(paths)
    target = paths.sites_dir / "site-one"
    target.mkdir(parents=True)
    (target / "site_meta.json").write_text("original", encoding="utf-8")
    backup = paths.archive_dir / f"site-import-{target.name}-{'c' * 32}"
    backup.parent.mkdir(parents=True)
    journal = lifecycle.begin_site_replacement(target, backup)
    os.replace(target, backup)
    lifecycle.mark_site_replacement(journal, "BACKUP_PUBLISHED")

    result = lifecycle.recover_orphans()

    assert result.status == "PASS"
    assert result.restored_site_imports == 1
    assert result.removed_journals == 1
    assert (target / "site_meta.json").read_text(encoding="utf-8") == "original"
    assert not backup.exists()
    assert not journal.exists()


def test_site_package_staging_rolls_back_published_uncommitted_replacement(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    lifecycle = SitePackageStagingLifecycle(paths)
    target = paths.sites_dir / "site-one"
    target.mkdir(parents=True)
    (target / "site_meta.json").write_text("original", encoding="utf-8")
    backup = paths.archive_dir / f"site-import-{target.name}-{'d' * 32}"
    backup.parent.mkdir(parents=True)
    journal = lifecycle.begin_site_replacement(target, backup)
    os.replace(target, backup)
    lifecycle.mark_site_replacement(journal, "BACKUP_PUBLISHED")
    target.mkdir()
    (target / "site_meta.json").write_text("uncommitted", encoding="utf-8")
    lifecycle.mark_site_replacement(journal, "TARGET_PUBLISHED")

    result = lifecycle.recover_orphans()

    assert result.status == "PASS"
    assert result.restored_site_imports == 1
    assert (target / "site_meta.json").read_text(encoding="utf-8") == "original"
    assert not backup.exists()
    assert not journal.exists()


def test_site_package_staging_preserves_application_committed_replacement(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    lifecycle = SitePackageStagingLifecycle(paths)
    target = paths.sites_dir / "site-one"
    target.mkdir(parents=True)
    (target / "site_meta.json").write_text("committed", encoding="utf-8")
    backup = paths.archive_dir / f"site-import-{target.name}-{'e' * 32}"
    backup.mkdir(parents=True)
    (backup / "site_meta.json").write_text("original", encoding="utf-8")
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    (paths.config_dir / "site_registry.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "sites": [
                    {
                        "site_id": "site-one",
                        "display_name": "site-one",
                        "relative_path": "sites/site-one",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    journal = lifecycle.begin_site_replacement(target, backup)
    lifecycle.mark_site_replacement(journal, "TARGET_PUBLISHED")
    lifecycle.bind_site_replacement_registry(
        journal,
        site_id="site-one",
        preimage={
            "site_id": "site-one",
            "display_name": "site-one",
            "relative_path": "sites/site-one",
        },
        expected={
            "site_id": "site-one",
            "display_name": "site-one",
            "relative_path": "sites/site-one",
        },
    )
    lifecycle.mark_site_replacement(journal, "APPLICATION_COMMITTED")

    result = lifecycle.recover_orphans()

    assert result.status == "PASS"
    assert result.completed_site_imports == 1
    assert (target / "site_meta.json").read_text(encoding="utf-8") == "committed"
    assert (backup / "site_meta.json").read_text(encoding="utf-8") == "original"
    assert not journal.exists()


def test_site_package_staging_rejects_committed_journal_after_target_tamper(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    lifecycle = SitePackageStagingLifecycle(paths)
    target = paths.sites_dir / "site-one"
    target.mkdir(parents=True)
    (target / "site_meta.json").write_text("committed", encoding="utf-8")
    backup = paths.archive_dir / f"site-import-{target.name}-{'f' * 32}"
    backup.mkdir(parents=True)
    (backup / "site_meta.json").write_text("original", encoding="utf-8")
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    (paths.config_dir / "site_registry.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "sites": [
                    {
                        "site_id": "site-one",
                        "display_name": "site-one",
                        "relative_path": "sites/site-one",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    journal = lifecycle.begin_site_replacement(target, backup)
    lifecycle.mark_site_replacement(journal, "TARGET_PUBLISHED")
    lifecycle.bind_site_replacement_registry(
        journal,
        site_id="site-one",
        preimage={
            "site_id": "site-one",
            "display_name": "site-one",
            "relative_path": "sites/site-one",
        },
        expected={
            "site_id": "site-one",
            "display_name": "site-one",
            "relative_path": "sites/site-one",
        },
    )
    lifecycle.mark_site_replacement(journal, "APPLICATION_COMMITTED")
    (target / "site_meta.json").write_text("tampered", encoding="utf-8")

    result = lifecycle.recover_orphans()

    assert result.status == "PASS"
    assert result.completed_site_imports == 0
    assert result.restored_site_imports == 1
    assert (target / "site_meta.json").read_text(encoding="utf-8") == "original"


def test_site_package_staging_requires_application_commit_state_for_recovery(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    lifecycle = SitePackageStagingLifecycle(paths)
    target = paths.sites_dir / "site-one"
    target.mkdir(parents=True)
    (target / "site_meta.json").write_text("published", encoding="utf-8")
    backup = paths.archive_dir / f"site-import-{target.name}-{'a' * 32}"
    backup.mkdir(parents=True)
    (backup / "site_meta.json").write_text("original", encoding="utf-8")
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    (paths.config_dir / "site_registry.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "sites": [
                    {
                        "site_id": "site-one",
                        "display_name": "site-one",
                        "relative_path": "sites/site-one",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    journal = lifecycle.begin_site_replacement(target, backup)
    lifecycle.mark_site_replacement(journal, "TARGET_PUBLISHED")
    lifecycle.bind_site_replacement_registry(
        journal,
        site_id="site-one",
        preimage={
            "site_id": "site-one",
            "display_name": "site-one",
            "relative_path": "sites/site-one",
        },
        expected={
            "site_id": "site-one",
            "display_name": "site-one",
            "relative_path": "sites/site-one",
        },
    )

    result = lifecycle.recover_orphans()

    assert result.status == "PASS"
    assert result.completed_site_imports == 0
    assert result.restored_site_imports == 1
    assert (target / "site_meta.json").read_text(encoding="utf-8") == "original"


def test_site_package_staging_removes_uncommitted_new_site(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    lifecycle = SitePackageStagingLifecycle(paths)
    target = paths.sites_dir / "new-site"
    journal = lifecycle.begin_site_replacement(target, None)
    target.mkdir(parents=True)
    (target / "site_meta.json").write_text("uncommitted", encoding="utf-8")
    lifecycle.mark_site_replacement(journal, "TARGET_PUBLISHED")

    result = lifecycle.recover_orphans()

    assert result.status == "PASS"
    assert result.restored_site_imports == 1
    assert not target.exists()
    assert not journal.exists()


def test_site_package_publish_journal_cleans_after_normal_completion(
    tmp_path: Path,
) -> None:
    lifecycle = SitePackageStagingLifecycle(_paths(tmp_path))
    destination = tmp_path / "exports" / "site.ncsite"
    destination.parent.mkdir(parents=True)

    with lifecycle.publish_path(destination) as staging:
        staging.write_bytes(b"package")
        assert len(list(lifecycle.journal_dir.glob("*.json"))) == 1

    assert not staging.exists()
    assert not list(lifecycle.journal_dir.glob("*.json"))


def test_site_package_recovery_waits_for_active_staging_operation(
    tmp_path: Path,
) -> None:
    lifecycle = SitePackageStagingLifecycle(_paths(tmp_path))
    active = lifecycle.paths.temp_dir / "netconsole-site-export-active"
    active.mkdir(parents=True)
    entered = threading.Event()

    def recover() -> object:
        entered.set()
        return lifecycle.recover_orphans()

    with ThreadPoolExecutor(max_workers=1) as executor:
        with lifecycle.operation_lease():
            future = executor.submit(recover)
            assert entered.wait(timeout=2)
            assert not future.done()
            assert active.is_dir()
        result = future.result(timeout=2)

    assert result.status == "PASS"
    assert not active.exists()


def test_site_creation_uses_stable_id_and_chinese_display_name(tmp_path: Path) -> None:
    service = SiteApplicationService(_paths(tmp_path))

    created = service.create_site("ningbo-line-12", "宁波地铁12号线")

    assert created["site_id"] == "ningbo-line-12"
    assert created["display_name"] == "宁波地铁12号线"
    assert (service.paths.sites_dir / "ningbo-line-12" / "db" / "devices.db").is_file()
    assert not any((service.paths.sites_dir / ".staging").glob("*"))


def test_legacy_chinese_site_directory_is_discovered_and_switchable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    legacy_name = "宁波地铁12号线"
    legacy_root = paths.sites_dir / legacy_name
    paths.ensure_site_dirs(legacy_name)
    Database(paths.site_db_path(legacy_name)).initialize()
    (legacy_root / "site_meta.json").write_text(
        json.dumps(
            {"display_name": legacy_name, "created_at": "2026-07-01T00:00:00"},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    service = SiteApplicationService(paths)
    first = next(
        item for item in service.list_sites() if item["display_name"] == legacy_name
    )
    second = next(
        item for item in service.list_sites() if item["display_name"] == legacy_name
    )

    assert str(first["site_id"]).startswith("legacy-")
    assert first["site_id"] == second["site_id"]
    assert Path(str(first["path"])) == legacy_root.resolve()
    assert json.loads(service.registry.path.read_text(encoding="utf-8"))["sites"]
    monkeypatch.setenv("NETCONSOLE_ACTIVE_SITE_ID", str(first["site_id"]))
    assert _current_site_name(paths) == legacy_name

    switched = service.switch_site(str(first["site_id"]))

    assert switched["site_id"] == first["site_id"]
    assert (
        json.loads(paths.app_config_path.read_text(encoding="utf-8"))["current_site"]
        == legacy_name
    )
    assert paths.site_db_path(legacy_name).is_file()


def test_read_only_snapshot_site_scope_uses_explicit_registry_id_without_rewriting_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    site_name = "宁波地铁12号线"
    paths.ensure_site_dirs(site_name)
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.app_config_path.write_text(
        json.dumps({"current_site": "hzl10", "active_site_id": "hzl10"}),
        encoding="utf-8",
    )
    (paths.config_dir / "site_registry.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "sites": [
                    {
                        "site_id": "site-nb12",
                        "display_name": site_name,
                        "relative_path": f"sites/{site_name}",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    before = paths.app_config_path.read_bytes()
    monkeypatch.setenv("NETCONSOLE_DEV_REAL_DATA", "1")
    monkeypatch.setenv("NETCONSOLE_SITE_DATA_MODE", "read_only")
    monkeypatch.setenv("NETCONSOLE_ACTIVE_SITE_ID", "site-nb12")

    manager = SiteManager(paths)

    assert manager.get_current_site() == site_name
    assert manager.get_current_site_id() == "site-nb12"
    assert paths.app_config_path.read_bytes() == before


def test_ephemeral_read_only_site_switch_rebinds_without_persisting_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    service = SiteApplicationService(paths)
    service.create_site("site-a", "局点 A")
    service.create_site("site-b", "局点 B")
    monkeypatch.setenv("NETCONSOLE_DEV_REAL_DATA", "1")
    monkeypatch.setenv("NETCONSOLE_SITE_DATA_MODE", "read_only")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setenv("NETCONSOLE_SITE_SWITCH_MODE", "ephemeral_read_only")
    monkeypatch.setenv("NETCONSOLE_ACTIVE_SITE_ID", "site-a")

    rebound: list[str] = []
    service.set_runtime_rebind_handler(rebound.append)

    def snapshot() -> list[tuple[str, int, int, str]]:
        rows: list[tuple[str, int, int, str]] = []
        for path in sorted(paths.data_root.rglob("*")):
            if not path.is_file():
                continue
            stat = path.stat()
            rows.append(
                (
                    str(path.relative_to(paths.data_root)),
                    stat.st_size,
                    stat.st_mtime_ns,
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                )
            )
        return rows

    before = snapshot()
    switched_b = service.switch_site_read_only("site-b")
    assert switched_b["read_only"] is True
    assert switched_b["previous_site_id"] == "site-a"
    assert service.active_site_id() == "site-b"
    assert service.get_runtime_context()["active_site_id"] == "site-b"
    switched_a = service.switch_site_read_only("site-a")
    assert switched_a["previous_site_id"] == "site-b"
    assert service.active_site_id() == "site-a"
    assert rebound == ["site-b", "site-a"]
    assert snapshot() == before


@pytest.mark.parametrize("value", ["../bad", "a.b", "a b", "a/b", "_"])
def test_site_id_rejects_unsafe_values(value: str) -> None:
    with pytest.raises(SiteStorageError, match="局点标识"):
        validate_site_id(value)


@pytest.mark.parametrize("value", ["CON", "bad/name", "name.", "name "])
def test_display_name_rejects_windows_unsafe_values(value: str) -> None:
    with pytest.raises(SiteStorageError):
        validate_display_name(value)


def test_duplicate_site_id_and_display_name_are_rejected(tmp_path: Path) -> None:
    service = SiteApplicationService(_paths(tmp_path))
    service.create_site("site-one", "一号线")

    with pytest.raises(SiteStorageError) as duplicate_id:
        service.create_site("site-one", "二号线")
    with pytest.raises(SiteStorageError) as duplicate_name:
        service.create_site("site-two", "一号线")

    assert duplicate_id.value.code == "SITE_ALREADY_EXISTS"
    assert duplicate_name.value.code == "SITE_ALREADY_EXISTS"


def test_site_info_update_persists_nullable_fields_without_renaming_directory(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    service = SiteApplicationService(paths)
    created = service.create_site("line-12", "十二号线")
    original_path = Path(str(created["path"]))

    updated = service.update_site_info(
        "line-12",
        display_name="  杭州地铁10号线  ",
        line_name=" 杭州地铁10号线 ",
        project_type=" PIS车地无线系统 ",
    )

    assert updated["site_id"] == "line-12"
    assert updated["display_name"] == "杭州地铁10号线"
    assert updated["line_name"] == "杭州地铁10号线"
    assert updated["project_type"] == "PIS车地无线系统"
    assert Path(str(updated["path"])) == original_path
    assert original_path.is_dir()
    reloaded = SiteApplicationService(paths).get_site("line-12")
    assert reloaded["display_name"] == "杭州地铁10号线"
    assert reloaded["line_name"] == "杭州地铁10号线"
    assert reloaded["project_type"] == "PIS车地无线系统"
    metadata = json.loads(
        (original_path / "site_meta.json").read_text(encoding="utf-8")
    )
    assert metadata["display_name"] == "杭州地铁10号线"
    assert metadata["line_name"] == "杭州地铁10号线"
    assert metadata["system_type"] == "PIS车地无线系统"

    cleared = service.update_site_info(
        "line-12",
        display_name="杭州地铁10号线",
        line_name="   ",
        project_type="",
    )
    assert cleared["line_name"] is None
    assert cleared["project_type"] is None


def test_site_info_duplicate_name_restores_original_manifest(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    service = SiteApplicationService(paths)
    service.create_site("line-1", "一号线")
    service.create_site("line-2", "二号线")
    metadata_path = paths.site_dir("line-2") / "site_meta.json"
    before = metadata_path.read_bytes()

    with pytest.raises(SiteStorageError) as conflict:
        service.update_site_info(
            "line-2",
            display_name="一号线",
            line_name="被回滚的线路",
            project_type="信号系统",
        )

    assert conflict.value.code == "SITE_NAME_CONFLICT"
    assert metadata_path.read_bytes() == before
    assert service.get_site("line-2")["display_name"] == "二号线"


def test_legacy_registry_without_site_info_fields_returns_null(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    service = SiteApplicationService(paths)
    service.create_site("line-1", "一号线")
    registry = json.loads(service.registry.path.read_text(encoding="utf-8"))
    registry["sites"][0].pop("line_name", None)
    registry["sites"][0].pop("project_type", None)
    service.registry.path.write_text(
        json.dumps(registry, ensure_ascii=False), encoding="utf-8"
    )
    metadata_path = paths.site_dir("line-1") / "site_meta.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata.pop("line_name", None)
    metadata.pop("system_type", None)
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

    loaded = SiteApplicationService(paths).get_site("line-1")

    assert loaded["line_name"] is None
    assert loaded["project_type"] is None


def test_first_run_initialization_supports_portable_default_site_without_demo_data(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    service = SiteApplicationService(paths)

    record = service.initialize_first_run_site(
        site_id="default",
        display_name="默认局点",
    )

    assert record is not None
    assert record.site_id == "default"
    assert paths.site_dir("default").is_dir()
    assert not paths.site_dir("demo").exists()
    with sqlite3.connect(paths.site_db_path("default")) as connection:
        assert connection.execute("SELECT COUNT(*) FROM devices").fetchone() == (0,)


def test_site_trash_moves_directory_and_unregisters_site(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    if not paths.site_dir("demo").is_dir():
        sites.create_site("demo", "演示局点")
    created = sites.create_site("line-1", "一号线")
    source = Path(str(created["path"]))

    result = SiteCleanupApplicationService(paths, sites).trash_site(
        "line-1", confirm_display_name="一号线"
    )

    destination = paths.data_root / str(result["trash_path"])
    assert not source.exists()
    assert destination.is_dir()
    assert destination.parent == paths.trash_dir
    assert (destination / ".netconsole-trash.json").is_file()
    with pytest.raises(SiteStorageError) as missing:
        sites.get_site("line-1")
    assert missing.value.code == "SITE_NOT_FOUND"


def test_site_trash_catalog_failure_rolls_directory_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("demo", "演示局点")
    created = sites.create_site("line-1", "一号线")
    source = Path(str(created["path"]))
    cleanup = SiteCleanupApplicationService(paths, sites)
    monkeypatch.setattr(
        cleanup.registry,
        "unregister",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("catalog failed")),
    )

    with pytest.raises(SiteStorageError) as failed:
        cleanup.trash_site("line-1", confirm_display_name="一号线")

    assert failed.value.code == "SITE_TRASH_FAILED"
    assert source.is_dir()
    assert sites.get_site("line-1")["display_name"] == "一号线"


@pytest.mark.parametrize("publish_newer", [False, True])
def test_site_trash_metadata_failure_only_rolls_back_own_pointer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, publish_newer: bool
) -> None:
    from netconsole.services import site_lifecycle

    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("demo", "演示局点")
    sites.create_site("line-1", "一号线")
    sites.create_site("line-2", "二号线")
    sites.manager.set_current_site_reference("demo", site_id="demo")
    app_path = paths.app_config_path
    config = json.loads(app_path.read_bytes())
    config["recent_sites"] = ["demo", "line-1"]
    app_path.write_text(json.dumps(config), encoding="utf-8")
    expected = app_path.read_bytes()
    real_atomic_json = site_lifecycle._atomic_json

    def fail_trash_metadata(path: Path, payload: object) -> None:
        nonlocal expected
        if path.name == ".netconsole-trash.json":
            if publish_newer:
                sites.manager.set_current_site_reference("line-2", site_id="line-2")
                expected = app_path.read_bytes()
                assert json.loads(expected)["current_site"] == "line-2"
            raise OSError("synthetic trash metadata failure")
        real_atomic_json(path, payload)

    monkeypatch.setattr(site_lifecycle, "_atomic_json", fail_trash_metadata)
    with pytest.raises(SiteStorageError) as failed:
        SiteCleanupApplicationService(paths, sites).trash_site(
            "line-1", confirm_display_name="一号线"
        )

    assert failed.value.code == "SITE_TRASH_FAILED"
    assert sites.get_site("line-1")["display_name"] == "一号线"
    assert paths.site_dir("line-1").is_dir()
    assert app_path.read_bytes() == expected


def test_site_trash_rejects_out_of_root_and_locked_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    cleanup = SiteCleanupApplicationService(paths, sites)
    outside = tmp_path / "outside-site"
    outside.mkdir()
    unsafe = cleanup.registry.get
    monkeypatch.setattr(
        cleanup.registry,
        "get",
        lambda _site_id: SiteRecord("line-unsafe", "越界局点", outside),
    )
    with pytest.raises(SiteStorageError) as invalid:
        cleanup.trash_site("line-unsafe", confirm_display_name="越界局点")
    assert invalid.value.code == "SITE_TRASH_PATH_INVALID"

    monkeypatch.setattr(cleanup.registry, "get", unsafe)
    if not paths.site_dir("demo").is_dir():
        sites.create_site("demo", "演示局点")
    sites.create_site("line-locked", "锁定局点")
    original_replace = os.replace

    def locked_replace(source: object, destination: object) -> None:
        if Path(source) == paths.site_dir("line-locked"):
            raise PermissionError("locked")
        original_replace(source, destination)

    monkeypatch.setattr("netconsole.services.site_lifecycle.os.replace", locked_replace)
    with pytest.raises(SiteStorageError) as locked:
        cleanup.trash_site("line-locked", confirm_display_name="锁定局点")
    assert locked.value.code == "SITE_TRASH_LOCKED"
    assert paths.site_dir("line-locked").is_dir()


def test_site_trash_rejects_registry_symlink_alias(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("demo", "演示局点")
    sites.create_site("line-target", "目标局点")
    sites.create_site("line-link", "链接局点")
    link = paths.site_dir("line-link")
    displaced = tmp_path / "line-link-original"
    os.replace(link, displaced)
    try:
        link.symlink_to(paths.site_dir("line-target"), target_is_directory=True)
    except OSError as exc:
        os.replace(displaced, link)
        pytest.skip(f"当前 Windows 环境不允许创建目录符号链接：{exc}")

    cleanup = SiteCleanupApplicationService(paths, sites)
    with pytest.raises(SiteStorageError) as invalid:
        cleanup.trash_site("line-link", confirm_display_name="链接局点")

    assert invalid.value.code == "SITE_TRASH_PATH_INVALID"
    assert paths.site_dir("line-target").is_dir()
    assert not paths.trash_dir.exists()


def test_concurrent_site_trash_only_moves_once(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("demo", "演示局点")
    sites.create_site("line-1", "一号线")
    cleanup = SiteCleanupApplicationService(paths, sites)

    def run() -> str:
        try:
            cleanup.trash_site("line-1", confirm_display_name="一号线")
            return "moved"
        except SiteStorageError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _index: run(), range(2)))

    assert results.count("moved") == 1
    assert len(list(paths.trash_dir.glob("line-1-*"))) == 1


def test_data_root_rejects_project_and_nested_paths(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    service = DataRootApplicationService(paths)

    with pytest.raises(SiteStorageError) as project_error:
        service.validate(paths.app_root / "data")
    with pytest.raises(SiteStorageError) as nested_error:
        service.validate(paths.data_root / "nested")

    assert project_error.value.code == "DATA_ROOT_UNSAFE_LOCATION"
    assert nested_error.value.code == "DATA_ROOT_NESTED_PATH"


def test_data_root_migration_keeps_old_data_and_verifies_sqlite(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("site-one", "一号线")
    target = tmp_path / "migrated-root"

    result = DataRootApplicationService(paths, sites).migrate(target)

    assert result["old_data_root_retained"] is True
    assert paths.site_db_path("site-one").is_file()
    assert (target / "sites" / "site-one" / "db" / "devices.db").is_file()
    assert next((target / "migrations").glob("migration-*.json")).is_file()
    assert not list(tmp_path.glob("migrated-root.staging-*"))


def test_data_root_migration_records_file_hashes_and_database_inventory(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("site-one", "一号线")
    report_file = paths.site_files_dir("site-one") / "reports" / "验收 报告.txt"
    report_file.parent.mkdir(parents=True)
    report_file.write_text("NetConsole data root migration", encoding="utf-8")
    target = tmp_path / "migrated-root"

    DataRootApplicationService(paths, sites).migrate(target)

    manifests = list((target / "migrations").glob("migration-*.json"))
    assert len(manifests) == 1
    manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
    assert manifest["version"] == 3
    assert manifest["site_count"] == 1
    assert manifest["file_count"] == len(manifest["files"])
    assert manifest["total_bytes"] == sum(
        entry["size_bytes"] for entry in manifest["files"].values()
    )
    report_entry = manifest["files"]["sites/site-one/files/reports/验收 报告.txt"]
    assert report_entry["sha256"] == hashlib.sha256(
        report_file.read_bytes()
    ).hexdigest()
    device_database = next(
        item
        for item in manifest["databases"]
        if item["path"] == "sites/site-one/db/devices.db"
    )
    assert device_database["integrity_check"] == "ok"
    assert device_database["tables"]["devices"] == 0
    assert manifest["credential_migration"]["dpapi_credentials"] == (
        "requires_origin_windows_user_context_or_reentry"
    )


def test_data_root_migration_rejects_reparse_point_entries(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("site-one", "一号线")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    link = paths.site_files_dir("site-one") / "link.txt"
    try:
        link.symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"当前 Windows 环境不允许创建文件符号链接：{exc}")

    with pytest.raises(SiteStorageError) as failure:
        DataRootApplicationService(paths, sites).migrate(tmp_path / "migrated-root")

    assert failure.value.code == "DATA_ROOT_MIGRATION_REPARSE_POINT"
    assert not (tmp_path / "migrated-root").exists()


def test_data_root_migration_rebinds_the_storage_manifest_to_the_published_root(
    tmp_path: Path,
) -> None:
    from netconsole.core.storage_manifest import prepare_storage_manifest

    paths = _paths(tmp_path)
    prepare_storage_manifest(paths)
    target = tmp_path / "migrated-root"

    DataRootApplicationService(paths).migrate(target)

    manifest = json.loads(
        (target / "config" / "storage-manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["data_root"] == str(target.resolve())


def test_site_package_sanitizes_credentials_and_has_checksums(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("site-one", "一号线")
    with sqlite3.connect(paths.site_db_path("site-one")) as connection:
        connection.execute(
            "INSERT INTO devices (device_uuid, name, primary_address, username, password, ssh_password, snmp_ro_community, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
            ("device-1", "SW1", "192.0.2.1", "admin", "plain", "ssh-secret", "public"),
        )
        connection.commit()
    package_path = tmp_path / "exports" / "site.ncsite"

    result = SitePackageService(paths, sites).export_site(
        "site-one", package_path, package_type="sanitized_share"
    )

    assert result["contains_credentials"] is False
    assert result["credential_reentry_count"] == 1
    with zipfile.ZipFile(package_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["contains_credentials"] is False
        assert manifest["credential_reentry_count"] == 1
        archive.extract("site/db/devices.db", tmp_path / "inspect")
    with sqlite3.connect(
        tmp_path / "inspect" / "site" / "db" / "devices.db"
    ) as connection:
        row = connection.execute(
            "SELECT password, ssh_password, snmp_ro_community FROM devices WHERE name = 'SW1'"
        ).fetchone()
        states = connection.execute(
            "SELECT credential_field, status, source, error_code "
            "FROM device_credential_states WHERE device_uuid = 'device-1' "
            "ORDER BY credential_field"
        ).fetchall()
    assert row == (None, None, None)
    assert states == [
        (
            "snmp_ro_community",
            "needs_reentry",
            "imported_reference",
            "CREDENTIAL_REENTRY_REQUIRED",
        ),
        (
            "ssh_password",
            "needs_reentry",
            "imported_reference",
            "CREDENTIAL_REENTRY_REQUIRED",
        ),
    ]


def test_lightweight_package_round_trips_device_inventory_without_package_password(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("site-one", "一号线")
    secret = "Lightweight-Device-Password-123"
    from netconsole.services.terminal_settings import TerminalSettingsService

    TerminalSettingsService(paths).update_settings({"font_size": 18, "manual_log_recent_directory": "D:/machine-only"})
    drawing_path = "files/rail_transit/design/fixture.dxf"
    drawing = paths.site_dir("site-one") / drawing_path
    drawing.parent.mkdir(parents=True, exist_ok=True)
    drawing.write_bytes(b"0\nEOF\n")
    with sqlite3.connect(paths.site_db_path("site-one")) as connection:
        from netconsole.core.ap_design_schema import AP_DESIGN_SCHEMA
        from netconsole.core.sqlite_utils import configure_sqlite_connection

        configure_sqlite_connection(connection)
        connection.execute("INSERT INTO device_groups VALUES (42, 'site-one', '无线设备', 0, '', '')")
        connection.execute(
            "INSERT INTO devices (device_uuid, name, primary_address, device_vendor, "
            "device_type, username, password, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
            ("device-1", "H3C-AC", "192.0.2.20", "H3C", "AC", "admin", secret),
        )
        connection.execute("UPDATE devices SET group_id=42 WHERE device_uuid='device-1'")
        connection.execute("INSERT INTO rail_infra_node VALUES ('station-1', 'station', '101', '正式站名')")
        connection.execute("INSERT INTO rail_infra_node_name VALUES ('name-1', 'station-1', '工程站名', 'engineering', 'fixture', NULL, NULL)")
        connection.execute("INSERT INTO rail_infra_node_layout (node_uid, sort_order) VALUES ('station-1', 3)")
        connection.execute("INSERT INTO rail_infra_device_link (node_uid, device_uuid) VALUES ('station-1', 'device-1')")
        connection.execute("INSERT INTO rail_infra_ac_service VALUES ('device-1', 'station-1')")
        connection.execute(
            "INSERT INTO ac_fit_ap_resources (ac_device_uuid, ap_uuid, ap_name, ap_mac, collected_at, updated_at) "
            "VALUES ('device-1', 'ap-1', '现场 AP', '0011-2233-4455', datetime('now'), datetime('now'))"
        )
        for ddl in AP_DESIGN_SCHEMA:
            connection.execute(ddl)
        connection.execute("INSERT INTO rail_ap_design_schema VALUES (1)")
        connection.execute("INSERT INTO rail_ap_design_project VALUES ('p', '工程', 'v1', '')")
        connection.execute("INSERT INTO rail_ap_design_version VALUES ('v1', 'p', 1, 'published', 1, '{}', '')")
        connection.execute(
            "INSERT INTO rail_ap_design_version VALUES ('v2', 'p', 2, 'draft', 1, ?, '')",
            (json.dumps({"project_engineering": {"drawings": [
                {"id": "cad-1", "reference": drawing_path},
                {"id": "cad-2", "reference": "files/rail_transit/design/missing.pdf"},
            ]}}),),
        )
        connection.execute(
            "INSERT INTO rail_ap_design_baseline VALUES ('p', 'v1', '2026-12-15T01:02:03Z')"
        )
        connection.execute(
            "INSERT INTO rail_ap_design_baseline_audit "
            "(id, project_id, version_id, action, details_json, created_at) "
            "VALUES (71, 'p', 'v1', 'confirm', ?, '2026-12-15T01:02:03Z')",
            (json.dumps({"source": "fixture", "previous_version_id": None}),),
        )
        connection.execute("INSERT INTO rail_ap_design_point_identity VALUES ('point', 'p')")
        connection.execute(
            "INSERT INTO rail_ap_design_point VALUES (?, 'point', 'p', 0, ?)",
            ("v1", json.dumps({"code": "AP-1", "mileage_m": 100, "direction": "up"})),
        )
        connection.execute("INSERT INTO rail_ap_design_association VALUES ('a','point','v1','ap-1','active',0,'','')")
        connection.execute(
            "INSERT INTO ac_trackside_ap_plan "
            "(mode, station_id, sequence_no, planning_order, station_name, ap_count, "
            "management_vlan, ap_management_vlans, remark, created_at, updated_at) "
            "VALUES ('unified', 'station-1', 1, 1, '正式站名', 1, 921, '921', 'fixture remark', ?, ?)",
            ("2026-12-15T01:02:03Z", "2026-12-15T01:02:03Z"),
        )
        connection.execute(
            "INSERT INTO rail_ap_vlan_plans "
            "(line_id, planning_mode, created_at, updated_at) VALUES ('line-1', 'line_single', ?, ?)",
            ("2026-12-15T01:02:03Z", "2026-12-15T01:02:03Z"),
        )
        connection.execute(
            "INSERT INTO rail_ap_vlan_groups "
            "(group_id, line_id, group_code, group_name, sequence, management_vlan, created_at, updated_at) "
            "VALUES ('group-1', 'line-1', 'G1', '一组', 1, 921, ?, ?)",
            ("2026-12-15T01:02:03Z", "2026-12-15T01:02:03Z"),
        )
        connection.execute(
            "INSERT INTO rail_ap_vlan_group_members "
            "(group_id, station_id, station_name, station_sequence, ap_count, created_at, updated_at) "
            "VALUES ('group-1', 'station-1', '正式站名', 1, 1, ?, ?)",
            ("2026-12-15T01:02:03Z", "2026-12-15T01:02:03Z"),
        )
        connection.execute(
            "INSERT INTO rail_ap_vlan_assignments "
            "(assignment_id, assignment_type, target_id, group_id, source, created_at, updated_at) "
            "VALUES ('assignment-1', 'section_default', 'section-1', 'group-1', 'fixture', ?, ?)",
            ("2026-12-15T01:02:03Z", "2026-12-15T01:02:03Z"),
        )
        connection.execute(
            "INSERT INTO rail_ap_vlan_allocations "
            "(ap_id, group_id, planned_ip, allocation_order, source, created_at, updated_at) "
            "VALUES ('ap-1', 'group-1', '192.0.2.101', 1, 'fixture', ?, ?)",
            ("2026-12-15T01:02:03Z", "2026-12-15T01:02:03Z"),
        )
        connection.commit()
    SiteManager(paths).save_site_metadata(
        "site-one",
        {
            "trackside_ap_maintenance_scope": {
                "version": 1,
                "project_ids": [],
                "overrides": [{
                    "level": "port",
                    "mode": "include",
                    "device_uuid": "device-1",
                    "interface_name": "GigabitEthernet0/0/1",
                }],
            },
        },
    )
    for relative in (
        "history/device-history.json",
        "raw/capture.log",
        "artifacts/report.xlsx",
        "cache/render.json",
        "backup/old.sqlite",
        "staging/partial.part",
    ):
        path = paths.site_dir("site-one") / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("must not be packaged", encoding="utf-8")
    package = tmp_path / "exports" / "site-lightweight.zip"

    packages = SitePackageService(paths, sites)
    result = packages.export_site("site-one", package, package_type="lightweight")

    assert result["contains_credentials"] is True
    assert result["device_passwords_included"] is True
    with zipfile.ZipFile(package) as archive:
        names = set(archive.namelist())
        manifest_bytes = archive.read("manifest.json")
        manifest = json.loads(manifest_bytes)
        payload = archive.read("site/db/devices.db")
        files = manifest["portable_files"]
        workbook = next(item for item in files if item["kind"] == "trackside_workbook")
        assert workbook["database_revision"] == manifest["trackside_snapshot"]["business_revision"]
        assert hashlib.sha256(archive.read(workbook["path"])).hexdigest() == workbook["sha256"]
        assert archive.read(f"site/{drawing_path}") == drawing.read_bytes()
        assert next(item for item in files if item.get("attachment_id") == "cad-2")["status"] == "missing"
        assert secret.encode() in payload
        with sqlite3.connect(":memory:") as snapshot:
            snapshot.deserialize(payload)
            assert snapshot.execute("SELECT COUNT(*) FROM devices").fetchone()[0] == 1
            resource_columns = {
                row[1]
                for row in snapshot.execute(
                    "PRAGMA table_info(ac_fit_ap_resources)"
                )
            }
            assert not resource_columns.intersection({"mileage", "location_note", "direction"})
            assert snapshot.execute(
                "SELECT project_id, version_id, confirmed_at FROM rail_ap_design_baseline"
            ).fetchone() == ("p", "v1", "2026-12-15T01:02:03Z")
            assert snapshot.execute(
                "SELECT project_id, version_id, action, details_json FROM rail_ap_design_baseline_audit"
            ).fetchone() == (
                "p", "v1", "confirm", json.dumps({"source": "fixture", "previous_version_id": None})
            )
            assert snapshot.execute(
                "SELECT station_id, management_vlan, remark FROM ac_trackside_ap_plan"
            ).fetchone() == ("station-1", 921, "fixture remark")
            assert snapshot.execute("SELECT COUNT(*) FROM rail_ap_vlan_allocations").fetchone() == (1,)
        assert "site/site_meta.json" in names
        assert "site/db/devices.db" in names
        assert "security/device-credentials.enc" not in names
        assert "checksums.json" in names
        assert "README.txt" in names
        exported_metadata = json.loads(archive.read("site/site_meta.json"))
        assert exported_metadata["trackside_ap_maintenance_scope"]["project_ids"] == []
        assert exported_metadata["trackside_ap_maintenance_scope"]["overrides"][0]["device_uuid"] == "device-1"
    assert "device-management/devices.csv" not in names
    assert "ac-management/fit-ap-resources.csv" not in names
    assert manifest["ap_design_engineering"]["schema_version"] == 3
    assert manifest["trackside_snapshot"]["schema_version"] == 2
    assert manifest["ap_design_engineering"]["counts"]["rail_ap_design_baseline"] == 1
    assert manifest["ap_design_engineering"]["counts"]["rail_ap_design_baseline_audit"] == 1
    assert manifest["ap_design_engineering"]["counts"]["ac_trackside_ap_plan"] == 1
    assert manifest["ap_design_engineering"]["counts"]["rail_ap_vlan_allocations"] == 1
    assert secret not in manifest_bytes.decode("utf-8")
    assert not any(
        any(part.casefold() in {"logs", "history", "raw", "artifact", "artifacts", "backup", "cache", "staging", "temp"}
            for part in name.split("/"))
        for name in names
    )
    assert manifest["format"] == "netconsole-site-package"
    assert manifest["format_version"] == 4
    assert manifest["package_type"] == "lightweight"
    assert manifest["package_profile"] == "lightweight"
    assert manifest["required_files"] == [
        "site/site_meta.json",
        "site/db/devices.db",
    ]
    assert set(manifest["component_paths"]) == {
        "device_management",
        "device_archive",
        "rail_transit_base_data",
        "organization",
        "trackside_ap_business",
        "ground_unattended",
    }
    assert manifest["contains_credentials"] is True
    assert manifest["device_passwords_included"] is True
    assert manifest["credentials_encrypted"] is False
    assert "credential_envelope" not in manifest
    inspected = packages.inspect_package(package)
    assert inspected["can_import"] is True
    assert inspected["package_profile"] == "lightweight"
    for index, member in enumerate(("manifest.json", workbook["path"], f"site/{drawing_path}")):
        tampered = tmp_path / f"changed-{index}.zip"
        with zipfile.ZipFile(package) as source, zipfile.ZipFile(tampered, "w") as target:
            for entry in source.namelist():
                contents = source.read(entry)
                target.writestr(entry, contents + (b"\n" if entry == member else b""))
        with pytest.raises(SiteStorageError) as changed_error:
            packages.inspect_package(tampered)
        assert changed_error.value.code == "SITE_IMPORT_CHECKSUM_FAILED"

    invalid_database = tmp_path / "orphan-reference.db"
    invalid_database.write_bytes(payload)
    with sqlite3.connect(invalid_database) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("UPDATE rail_infra_ac_service SET node_uid='missing-station'")
    invalid_contents = invalid_database.read_bytes()
    invalid_package = tmp_path / "orphan-reference.zip"
    with zipfile.ZipFile(package) as source, zipfile.ZipFile(invalid_package, "w") as target:
        altered_manifest = json.loads(source.read("manifest.json"))
        member = "site/db/devices.db"
        altered_manifest["checksums"][member] = hashlib.sha256(invalid_contents).hexdigest()
        altered_manifest["file_sizes"][member] = len(invalid_contents)
        altered_manifest_bytes = json.dumps(altered_manifest).encode("utf-8")
        replacements = {
            member: invalid_contents, "manifest.json": altered_manifest_bytes,
            "manifest.sha256": hashlib.sha256(altered_manifest_bytes).hexdigest().encode("ascii"),
            "checksums.json": json.dumps(altered_manifest["checksums"]).encode("utf-8"),
        }
        for entry in source.namelist():
            contents = replacements[entry] if entry in replacements else source.read(entry)
            target.writestr(entry, contents)
    with pytest.raises(SiteStorageError) as orphan:
        packages.inspect_package(invalid_package)
    assert orphan.value.code == "SITE_IMPORT_INVALID_PACKAGE"

    target_paths = _paths(tmp_path / "target")
    target_terminal = TerminalSettingsService(target_paths)
    target_terminal.update_settings({"font_size": 12})
    target_sites = SiteApplicationService(target_paths)
    target_packages = SitePackageService(target_paths, target_sites)
    from netconsole.services.job_center.job_context import BackgroundTaskCancelled

    cancel_checks = iter((False, True))

    def cancel_during_extraction():
        if next(cancel_checks):
            raise BackgroundTaskCancelled("fixture cancellation")

    with pytest.raises(BackgroundTaskCancelled):
            target_packages.import_site(package, site_id="restored-site", check_cancel=cancel_during_extraction)
    assert not target_paths.site_dir("restored-site").exists()
    assert not list((target_paths.temp_dir / "site-import-staging").glob("*"))
    open_path = Path.open

    def fail_attachment_write(path, mode="r", *args, **kwargs):
        if path.name == drawing.name and "site-import-staging" in path.parts and "w" in mode:
            raise PermissionError("fixture cannot stage the attachment")
        return open_path(path, mode, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", fail_attachment_write)
        with pytest.raises(SiteStorageError) as failed_copy:
            target_packages.import_site(package, site_id="restored-site")
    assert failed_copy.value.code == "SITE_IMPORT_STAGE_IO_FAILED"
    assert not target_paths.site_dir("restored-site").exists()
    assert not list((target_paths.temp_dir / "site-import-staging").glob("*"))
    imported = SitePackageService(target_paths, target_sites).import_site(
        package,
        site_id="restored-site",
        display_name="恢复轻量局点",
    )
    restored = DeviceRepository(
        Database(target_paths.site_db_path("restored-site"))
    ).get_by_uuid("device-1")
    assert imported["package_type"] == "lightweight"
    assert restored is not None
    assert restored.password == secret
    target_root = target_paths.site_dir("restored-site")
    assert (target_root / drawing_path).read_bytes() == drawing.read_bytes()
    restored_metadata = json.loads((target_root / "site_meta.json").read_text(encoding="utf-8"))
    assert restored_metadata["trackside_ap_maintenance_scope"]["project_ids"] == []
    assert target_terminal.settings()["font_size"] == 12
    profile = json.loads((target_root / "files/terminal/migration-display-profile.json").read_text(encoding="utf-8"))
    assert profile["font_size"] == 18
    assert "manual_log_recent_directory" not in profile
    from openpyxl import load_workbook

    restored_book = load_workbook(target_root / workbook["path"].removeprefix("site/"), read_only=True)
    try:
        assert len(restored_book.sheetnames) >= 2
    finally:
        restored_book.close()
    with sqlite3.connect(target_paths.site_db_path("restored-site")) as connection:
        assert connection.execute("SELECT id, site_id, name FROM device_groups WHERE id=42").fetchone() == (42, "restored-site", "无线设备")
        assert connection.execute("SELECT official_name FROM rail_infra_node").fetchone() == ("正式站名",)
        assert connection.execute("SELECT name_id, name FROM rail_infra_node_name").fetchone() == ("name-1", "工程站名")
        assert connection.execute("SELECT node_uid, sort_order FROM rail_infra_node_layout").fetchone() == ("station-1", 3)
        assert connection.execute("SELECT * FROM rail_infra_ac_service").fetchone() == ("device-1", "station-1")
        assert connection.execute("SELECT ap_uuid, ap_name FROM ac_fit_ap_resources").fetchone() == ("ap-1", "现场 AP")
        assert connection.execute("SELECT id, status FROM rail_ap_design_version ORDER BY number").fetchall() == [("v1", "published"), ("v2", "draft")]
        assert connection.execute("SELECT id, point_id, version_id, ap_uuid FROM rail_ap_design_association").fetchone() == ("a", "point", "v1", "ap-1")
        assert connection.execute(
            "SELECT project_id, version_id, confirmed_at FROM rail_ap_design_baseline"
        ).fetchone() == ("p", "v1", "2026-12-15T01:02:03Z")
        assert connection.execute(
            "SELECT project_id, version_id, action, details_json FROM rail_ap_design_baseline_audit"
        ).fetchone() == (
            "p", "v1", "confirm", json.dumps({"source": "fixture", "previous_version_id": None})
        )
        assert connection.execute(
            "SELECT station_id, management_vlan, remark FROM ac_trackside_ap_plan"
        ).fetchone() == ("station-1", 921, "fixture remark")
        assert connection.execute("SELECT COUNT(*) FROM rail_ap_vlan_allocations").fetchone() == (1,)
        assert not connection.execute("PRAGMA foreign_key_check").fetchall()
    assert target_sites.get_site("restored-site")["display_name"] == "恢复轻量局点"
    restored_packages = SitePackageService(target_paths, target_sites)
    assert restored_packages.inspect_package(package, target_site_id="restored-site")["can_import"]
    with sqlite3.connect(target_paths.site_db_path("restored-site")) as connection:
        connection.execute(
            "UPDATE ap_extension_points SET raw_payload_json = COALESCE(raw_payload_json, '') || ' local-change' WHERE id = (SELECT MIN(id) FROM ap_extension_points)"
        )
    assert restored_packages.inspect_package(package, target_site_id="restored-site")["can_import"]
    repeated = restored_packages.import_site(package, site_id="restored-site")
    assert repeated["site_id"] == imported["site_id"]

    other_package = tmp_path / "exports" / "another-lightweight.zip"
    packages.export_site("site-one", other_package, package_type="lightweight")
    preview = restored_packages.inspect_package(other_package, target_site_id="restored-site")
    assert preview["can_import"]
    assert preview["engineering_merge"]["inserts"] == 0
    assert restored_packages.import_site(other_package, site_id="restored-site")["engineering_merge"]["updates"] == 0

    drawing.write_bytes(b"0\nUPDATED\n0\nEOF\n")
    changed = tmp_path / "drawing-changed.zip"
    packages.export_site("site-one", changed, package_type="lightweight")
    changed_preview = restored_packages.inspect_package(changed, target_site_id="restored-site")
    assert not changed_preview["can_import"]
    assert "图纸" in changed_preview["engineering_conflict_reason"]


def test_lightweight_package_import_requires_no_password(tmp_path: Path) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    with sqlite3.connect(source_paths.site_db_path("source-site")) as connection:
        connection.execute(
            "INSERT INTO devices (device_uuid, name, primary_address, username, password, created_at, updated_at) "
            "VALUES ('device-1', 'SW1', '192.0.2.30', 'admin', 'fixture-secret', datetime('now'), datetime('now'))"
        )
    package = tmp_path / "source-lightweight.zip"
    SitePackageService(source_paths, source_sites).export_site(
        "source-site", package, package_type="lightweight"
    )

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    SitePackageService(target_paths, target_sites).import_site(
        package, site_id="restored-site"
    )
    restored = DeviceRepository(Database(target_paths.site_db_path("restored-site"))).get_by_uuid("device-1")
    assert restored is not None
    assert restored.password == "fixture-secret"


def test_lightweight_migration_contract_covers_ap_schema_and_planning_tables(tmp_path: Path) -> None:
    from netconsole.core.ap_design_schema import AP_DESIGN_SCHEMA
    from netconsole.services import lightweight_site_database as migration

    with sqlite3.connect(":memory:") as connection:
        for statement in AP_DESIGN_SCHEMA:
            connection.execute(statement)
        ap_tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
    assert ap_tables <= migration._DESIGN
    assert ap_tables <= migration._MIGRATION_TABLES
    assert migration._LOCAL_EVENT_IDS >= {
        "rail_ap_design_audit", "rail_ap_design_association_history", "rail_ap_design_baseline_audit"
    }

    schema_path = tmp_path / "initialized.db"
    Database(schema_path).initialize()
    with sqlite3.connect(schema_path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
    assert migration._TRACKSIDE_PLANNING_TABLES <= tables
    assert migration._TRACKSIDE_PLANNING_TABLES <= migration._MIGRATION_TABLES


def test_lightweight_migration_accepts_legacy_trackside_snapshot_schema(tmp_path: Path) -> None:
    from netconsole.services.lightweight_site_database import (
        build_site_migration_database,
        _trackside_content,
        validate_migration_database,
    )

    source_path = tmp_path / "source.db"
    database_path = tmp_path / "legacy-snapshot.db"
    Database(source_path).initialize()
    result = build_site_migration_database(
        source_path, database_path, site_id="legacy-site", physical_site="legacy-site"
    )
    with sqlite3.connect(database_path) as connection:
        content = _trackside_content(connection, schema_version=1)
    validate_migration_database(
        database_path,
        {
            "site_id": "legacy-site",
            "ap_design_engineering": {"counts": result["counts"]},
            "trackside_snapshot": {
                "source_site_id": "legacy-site",
                "schema_version": 1,
                "snapshot_id": content,
                "business_revision": content,
                "content_sha256": content,
                "generated_at": "2026-12-15T01:02:03Z",
            },
        },
    )


def test_lightweight_migration_preserves_legacy_local_site_scope(tmp_path: Path) -> None:
    from netconsole.services.lightweight_site_database import build_site_migration_database

    source_path = tmp_path / "source.db"
    database_path = tmp_path / "migration.db"
    Database(source_path).initialize()
    with sqlite3.connect(source_path) as connection:
        connection.execute(
            "INSERT INTO ap_extension_points "
            "(site_id, belong_type, station_id, station_name, raw_payload_json, created_at, updated_at) "
            "VALUES ('site', '__base_station__', 'station-1', '一号站', "
            "'{\"node_uid\":\"station-1\"}', '2026-12-18T00:00:00Z', '2026-12-18T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO device_interfaces "
            "(site_id, device_uuid, interface_name, collected_at, updated_at) "
            "VALUES ('site', 'switch-1', 'GigabitEthernet1/0/1', "
            "'2026-12-18T00:00:00Z', '2026-12-18T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO device_lldp_neighbors "
            "(site_id, device_uuid, local_interface, neighbor_mac, collected_at, updated_at) "
            "VALUES ('site', 'switch-1', 'GigabitEthernet1/0/1', '0011-2233-4455', "
            "'2026-12-18T00:00:00Z', '2026-12-18T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO device_optical_modules "
            "(site_id, device_uuid, interface_name, rx_power, collected_at, updated_at) "
            "VALUES ('site', 'switch-1', 'GigabitEthernet1/0/1', '-12.3', "
            "'2026-12-18T00:00:00Z', '2026-12-18T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO ap_optical_treatment (site_id, ap_identity) "
            "VALUES ('site', 'ap-1')"
        )
        connection.execute(
            "INSERT INTO ap_optical_treatment_events (event_uuid, site_id, ap_identity) "
            "VALUES ('event-1', 'site', 'ap-1')"
        )
        connection.commit()

    result = build_site_migration_database(
        source_path, database_path, site_id="hzl10", physical_site="hzl10"
    )

    assert result["counts"]["ap_extension_points"] == 1
    assert result["counts"]["device_interfaces"] == 1
    assert result["counts"]["device_lldp_neighbors"] == 1
    assert result["counts"]["device_optical_modules"] == 1
    assert result["counts"]["ap_optical_treatment"] == 1
    assert result["counts"]["ap_optical_treatment_events"] == 1
    with sqlite3.connect(database_path) as connection:
        for table in (
            "ap_extension_points",
            "device_interfaces",
            "device_lldp_neighbors",
            "device_optical_modules",
            "ap_optical_treatment",
            "ap_optical_treatment_events",
        ):
            assert connection.execute(
                f'SELECT site_id FROM "{table}"'
            ).fetchone() == ("site",)

    restored_path = tmp_path / "restored-site" / "db" / "devices.db"
    Database(restored_path).initialize()
    from netconsole.services.lightweight_site_database import merge_engineering

    restored = merge_engineering(
        database_path, restored_path, apply=True, package_id="legacy-site-scope", migration=True
    )
    assert restored["conflicts"] == []
    with sqlite3.connect(restored_path) as connection:
        for table in (
            "ap_extension_points",
            "device_interfaces",
            "device_lldp_neighbors",
            "device_optical_modules",
            "ap_optical_treatment",
            "ap_optical_treatment_events",
        ):
            assert connection.execute(
                f'SELECT site_id FROM "{table}"'
            ).fetchone() == ("restored-site",)


def test_lightweight_merge_upgrades_legacy_ap_schema_and_deduplicates_baseline_audit(
    tmp_path: Path,
) -> None:
    from netconsole.core.ap_design_schema import AP_DESIGN_SCHEMA
    from netconsole.services.lightweight_site_database import merge_engineering

    incoming = tmp_path / "incoming.db"
    target = tmp_path / "target.db"
    for database_path in (incoming, target):
        Database(database_path).initialize()
        with sqlite3.connect(database_path) as connection:
            for statement in AP_DESIGN_SCHEMA:
                connection.execute(statement)
            connection.execute("INSERT INTO rail_ap_design_schema VALUES (1)")
            connection.execute("INSERT INTO rail_ap_design_project VALUES ('p', '工程', NULL, '')")
            connection.execute(
                "INSERT INTO rail_ap_design_version VALUES ('v1', 'p', 1, 'published', 1, '{}', '')"
            )
            connection.execute(
                "INSERT INTO rail_ap_design_baseline VALUES ('p', 'v1', '2026-12-15T01:02:03Z')"
            )
            connection.execute(
                "INSERT INTO rail_ap_design_baseline_audit "
                "(id, project_id, version_id, action, details_json, created_at) "
                "VALUES (71, 'p', 'v1', 'confirm', '{}', '2026-12-15T01:02:03Z')"
            )
            connection.commit()
    with sqlite3.connect(target) as connection:
        connection.execute("DROP TABLE rail_ap_design_baseline_audit")
        connection.execute("DROP TABLE rail_ap_design_baseline")
        connection.commit()

    from netconsole.services.lightweight_site_database import build_site_migration_database

    legacy_export = tmp_path / "legacy-export.db"
    legacy_manifest = build_site_migration_database(
        target, legacy_export, site_id="legacy-site", physical_site="legacy-site"
    )
    assert legacy_manifest["counts"]["rail_ap_design_baseline"] == 0
    assert legacy_manifest["counts"]["rail_ap_design_baseline_audit"] == 0
    with sqlite3.connect(legacy_export) as connection:
        assert connection.execute("SELECT COUNT(*) FROM rail_ap_design_baseline").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM rail_ap_design_baseline_audit").fetchone() == (0,)

    preview = merge_engineering(
        incoming, target, apply=False, package_id="legacy-upgrade", migration=True
    )
    assert preview["conflicts"] == []
    assert preview["inserts"] == 2
    applied = merge_engineering(
        incoming,
        target,
        apply=True,
        package_id="legacy-upgrade",
        migration=True,
        expected_preview=preview["preview_token"],
    )
    assert applied["conflicts"] == []
    with sqlite3.connect(target) as connection:
        assert connection.execute(
            "SELECT project_id, version_id, confirmed_at FROM rail_ap_design_baseline"
        ).fetchone() == ("p", "v1", "2026-12-15T01:02:03Z")
        assert connection.execute(
            "SELECT COUNT(*) FROM rail_ap_design_baseline_audit"
        ).fetchone() == (1,)

    repeated = merge_engineering(
        incoming, target, apply=True, package_id="legacy-upgrade-replay", migration=True
    )
    assert repeated["conflicts"] == []
    assert repeated["inserts"] == 0
    with sqlite3.connect(target) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM rail_ap_design_baseline_audit"
        ).fetchone() == (1,)


def test_lightweight_package_restores_ground_configuration_only(tmp_path: Path) -> None:
    paths = _paths(tmp_path / "source")
    sites = SiteApplicationService(paths)
    sites.create_site("source-site", "源局点")
    with sqlite3.connect(paths.site_db_path("source-site")) as connection:
        connection.execute(
            "INSERT INTO devices (device_uuid, name, primary_address, created_at, updated_at) "
            "VALUES ('ac-1', 'AC-1', '192.0.2.10', datetime('now'), datetime('now'))"
        )

    from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository

    ground_db = paths.ground_unattended_db_path("source-site")
    GroundUnattendedRepository(ground_db, site_id="source-site")
    with sqlite3.connect(ground_db) as connection:
        connection.execute(
            "INSERT INTO ground_unattended_profiles(site_id, enabled, created_at, updated_at) "
            "VALUES ('source-site', 1, '2026-12-15T00:00:00Z', '2026-12-15T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO ground_unattended_heartbeat_config(site_id, config_json, updated_at) "
            "VALUES ('source-site', '{\"enabled\":true}', '2026-12-15T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO ground_unattended_ac_basic_controls(device_uuid, enabled, updated_at) "
            "VALUES ('ac-1', 1, '2026-12-15T00:00:00Z')"
        )

    package = tmp_path / "source-lightweight.zip"
    SitePackageService(paths, sites).export_site(
        "source-site", package, package_type="lightweight"
    )
    with zipfile.ZipFile(package) as archive:
        config = json.loads(archive.read("ground-unattended/config.json"))
        assert config["status"] == "included"
        assert set(config["tables"]) == {
            "ground_unattended_profiles",
            "ground_unattended_heartbeat_config",
            "ground_unattended_ac_basic_controls",
            "ground_unattended_priority_trains",
            "ground_unattended_train_inventory",
            "ground_unattended_train_endpoints",
            "ground_unattended_train_policies",
        }
        assert "ground_unattended_runs" not in config["tables"]

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    SitePackageService(target_paths, target_sites).import_site(
        package, site_id="restored-site"
    )
    with sqlite3.connect(target_paths.ground_unattended_db_path("restored-site")) as connection:
        assert connection.execute(
            "SELECT enabled FROM ground_unattended_profiles WHERE site_id='restored-site'"
        ).fetchone() == (1,)
        assert connection.execute(
            "SELECT config_json FROM ground_unattended_heartbeat_config WHERE site_id='restored-site'"
        ).fetchone() == ('{\"enabled\":true}',)
        assert connection.execute(
            "SELECT device_uuid FROM ground_unattended_ac_basic_controls"
        ).fetchone() == ("ac-1",)
        assert connection.execute(
            "SELECT COUNT(*) FROM ground_unattended_runs"
        ).fetchone() == (0,)


def test_engineering_package_previews_version_and_rolls_back_stale_confirmation(tmp_path: Path) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    source = SitePackageService(source_paths, source_sites)
    db = source_paths.site_db_path("source-site")
    with sqlite3.connect(db) as conn:
        from netconsole.core.ap_design_schema import AP_DESIGN_SCHEMA

        for ddl in AP_DESIGN_SCHEMA:
            conn.execute(ddl)
        conn.execute("INSERT INTO rail_ap_design_schema VALUES (1)")
        conn.execute("INSERT INTO rail_ap_design_project VALUES ('p', '工程', 'v1', '')")
        conn.execute("INSERT INTO rail_ap_design_version VALUES ('v1', 'p', 1, 'published', 1, '{}', '')")
        conn.execute("INSERT INTO rail_ap_design_point_identity VALUES ('point', 'p')")
        conn.execute("INSERT INTO rail_ap_design_point VALUES ('v1', 'point', 'p', 0, ?)",
                     (json.dumps({"code": "AP-1", "mileage_m": 100, "direction": "up"}),))
        conn.execute("INSERT INTO rail_ap_design_association VALUES ('a','point','v1','real-uuid','active',0,'','')")
    old = tmp_path / "old.zip"
    source.export_site("source-site", old, package_type="lightweight")
    target_paths = _paths(tmp_path / "target")
    target = SitePackageService(target_paths)
    target.import_site(old, site_id="source-site")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE rail_ap_design_version SET status='archived' WHERE id='v1'")
        conn.execute("INSERT INTO rail_ap_design_version VALUES ('v2', 'p', 2, 'published', 1, '{}', '')")
        conn.execute("UPDATE rail_ap_design_project SET published_version_id='v2' WHERE id='p'")
        conn.execute("INSERT INTO rail_ap_design_point VALUES ('v2', 'point', 'p', 0, ?)",
                     (json.dumps({"code": "AP-1", "mileage_m": 150, "direction": "down"}),))
    new = tmp_path / "new.zip"
    source.export_site("source-site", new, package_type="lightweight")
    preview = target.inspect_package(new, target_site_id="source-site")["engineering_merge"]
    assert preview["updates"] == 2
    assert preview["unmatched_ap_refs"] == ["real-uuid"]
    assert preview["publications"][0]["points"][0]["fields"]["mileage_m"] == [100, 150]
    with pytest.raises(SiteStorageError, match="请先预览"):
        target.import_site(new, site_id="source-site")
    with pytest.raises(SiteStorageError, match="预览后的目标"):
        target.import_site(new, site_id="source-site", engineering_preview_token="stale")
    with sqlite3.connect(target_paths.site_db_path("source-site")) as conn:
        assert conn.execute("SELECT published_version_id FROM rail_ap_design_project").fetchone() == ("v1",)
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(SiteStorageError) as locked:
            target.import_site(new, site_id="source-site", engineering_preview_token=preview["preview_token"])
        assert locked.value.code == "SITE_IMPORT_DATABASE_LOCKED"
        assert conn.execute("SELECT published_version_id FROM rail_ap_design_project").fetchone() == ("v1",)
    target.import_site(new, site_id="source-site", engineering_preview_token=preview["preview_token"])
    with sqlite3.connect(target_paths.site_db_path("source-site")) as conn:
        assert conn.execute("SELECT published_version_id FROM rail_ap_design_project").fetchone() == ("v2",)
        assert conn.execute("SELECT status, version_id, review_required FROM rail_ap_design_association").fetchone() == ("active", "v1", 1)
        assert conn.execute("SELECT COUNT(*) FROM devices").fetchone() == (0,)
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    assert target.import_site(new, site_id="source-site")["engineering_merge"]["updates"] == 0


def test_lightweight_excludes_selected_and_linked_historical_workbooks(tmp_path: Path) -> None:
    from netconsole.core.ap_design_schema import AP_DESIGN_SCHEMA

    paths = _paths(tmp_path / "source")
    sites = SiteApplicationService(paths)
    sites.create_site("source-site", "源局点")
    relative = "files/rail_transit/design/linked.xlsx"
    linked = paths.site_dir("source-site") / relative
    linked.parent.mkdir(parents=True, exist_ok=True)
    linked.write_bytes(b"historical workbook must not be packaged")
    with sqlite3.connect(paths.site_db_path("source-site")) as connection:
        for ddl in AP_DESIGN_SCHEMA:
            connection.execute(ddl)
        connection.execute("INSERT INTO rail_ap_design_schema VALUES (1)")
        connection.execute("INSERT INTO rail_ap_design_project VALUES ('p', '工程', 'v1', '')")
        connection.execute(
            "INSERT INTO rail_ap_design_version VALUES ('v1', 'p', 1, 'published', 1, ?, '')",
            (json.dumps({"project_engineering": {"drawings": [{"id": "xlsx-1", "reference": relative}]}}),),
        )
    service = SitePackageService(paths, sites)
    archive_path = tmp_path / "history.zip"
    service.export_site("source-site", archive_path, package_type="lightweight")
    preview = service.inspect_package(archive_path)
    assert not any(record["kind"] == "historical_workbook" for record in preview["portable_files"])
    destination = _paths(tmp_path / "destination")
    restored = SitePackageService(destination)
    restored.import_site(archive_path)
    restored.import_site(archive_path)
    with zipfile.ZipFile(archive_path) as archive:
        assert "site/files/rail_transit/design/linked.xlsx" not in archive.namelist()
    assert not (destination.site_dir("source-site") / relative).exists()


_LIGHTWEIGHT_KILL_WORKER = """
import os
import shutil
import sys
import time
from pathlib import Path
from netconsole.core.paths import PathResolver
from netconsole.services import lightweight_site_database as database
from netconsole.services import site_storage as storage
from netconsole.services.site_package_staging import SitePackageStagingLifecycle

root, package, phase, token = sys.argv[1:]
paths = PathResolver(app_root=Path(root) / 'app', data_root=Path(root) / 'data-root')
service = storage.SitePackageService(paths)

def barrier():
    print('kill-ready', flush=True)
    while True:
        time.sleep(1)

def wrap(owner, name, *, before=False, condition=lambda args: True):
    original = getattr(owner, name)
    def wrapped(*args, **kwargs):
        applies = condition(args)
        if applies and before:
            barrier()
        result = original(*args, **kwargs)
        if applies and not before:
            barrier()
        return result
    setattr(owner, name, wrapped)

if phase == 'preflight':
    wrap(service, 'inspect_package')
elif phase == 'extracted':
    wrap(storage, '_extract_verified_lightweight_payload')
elif phase == 'staged_database':
    wrap(storage.Database, 'initialize', condition=lambda args: 'site-import-staging' in str(args[0].path))
elif phase == 'writing_database':
    original_configure = database.configure_sqlite_connection
    def configure(connection, **kwargs):
        original_configure(connection, **kwargs)
        def trace(sql):
            if sql.startswith('INSERT INTO main."rail_ap_design_version"'):
                barrier()
        connection.set_trace_callback(trace)
    database.configure_sqlite_connection = configure
elif phase == 'copying_attachment':
    original_copy = shutil.copyfileobj
    def copy(reader, writer, *args, **kwargs):
        if '.nc-import-' in str(writer.name):
            writer.write(reader.read(2))
            writer.flush()
            barrier()
        return original_copy(reader, writer, *args, **kwargs)
    shutil.copyfileobj = copy
elif phase == 'published_assets':
    wrap(SitePackageStagingLifecycle, 'publish_lightweight_files')
elif phase == 'before_db_commit':
    original_configure = database.configure_sqlite_connection
    def configure(connection, **kwargs):
        original_configure(connection, **kwargs)
        marker_inserted = False
        def trace(sql):
            nonlocal marker_inserted
            if 'lightweight_asset_commit' in sql:
                marker_inserted = True
            if marker_inserted and sql == 'COMMIT':
                barrier()
        connection.set_trace_callback(trace)
    database.configure_sqlite_connection = configure
elif phase == 'after_db_commit':
    original_merge = database.merge_engineering
    def merge(*args, **kwargs):
        result = original_merge(*args, **kwargs)
        if kwargs.get('apply') and not result['conflicts']:
            barrier()
        return result
    database.merge_engineering = merge
elif phase == 'before_site_refresh':
    wrap(storage.SiteRegistryRepository, 'register', before=True)
elif phase == 'after_site_commit':
    wrap(SitePackageStagingLifecycle, 'mark_site_replacement', condition=lambda args: args[2]=='APPLICATION_COMMITTED')

service.import_site(Path(package), site_id='source-site', engineering_preview_token=token)
"""


@pytest.mark.parametrize(
    ("phase", "existing", "retained"),
    [
        ("preflight", False, False),
        ("extracted", False, False),
        ("staged_database", False, False),
        ("writing_database", True, False),
        ("copying_attachment", True, False),
        ("published_assets", True, False),
        ("before_db_commit", True, False),
        ("after_db_commit", True, True),
        ("before_site_refresh", False, False),
        ("after_site_commit", False, True),
    ],
)
def test_lightweight_import_process_kill_recovers_database_and_assets(
    tmp_path: Path, phase: str, existing: bool, retained: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from netconsole.core.ap_design_schema import AP_DESIGN_SCHEMA

    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    source = SitePackageService(source_paths, source_sites)
    source_db = source_paths.site_db_path("source-site")
    with sqlite3.connect(source_db) as conn:
        for statement in AP_DESIGN_SCHEMA:
            conn.execute(statement)
        conn.execute("INSERT INTO rail_ap_design_schema VALUES (1)")
        conn.execute("INSERT INTO rail_ap_design_project VALUES ('p', '工程', 'v1', '')")
        conn.execute("INSERT INTO rail_ap_design_version VALUES ('v1', 'p', 1, 'published', 1, '{}', '')")
    target_paths = _paths(tmp_path / "target")
    target = SitePackageService(target_paths)
    if existing:
        baseline = tmp_path / "baseline.zip"
        source.export_site("source-site", baseline, package_type="lightweight")
        target.import_site(baseline, site_id="source-site")
        original = target_paths.site_dir("source-site") / "files/local.txt"
        original.parent.mkdir(parents=True, exist_ok=True)
        original.write_bytes(b"local original")
        with sqlite3.connect(target_paths.site_db_path("source-site")) as connection:
            connection.execute("INSERT INTO rail_infra_node VALUES ('local-station', 'station', '777', '本地车站')")
    relative = "files/rail_transit/design/round3.dxf"
    drawing = source_paths.site_dir("source-site") / relative
    drawing.parent.mkdir(parents=True, exist_ok=True)
    drawing.write_bytes(b"0\nEOF\n")
    with sqlite3.connect(source_db) as conn:
        conn.execute(
            "INSERT INTO rail_ap_design_version VALUES ('v2', 'p', 2, 'draft', 1, ?, '')",
            (json.dumps({"project_engineering": {"drawings": [{"id": "cad-1", "reference": relative}]}}),),
        )
    package = tmp_path / "incoming.zip"
    source.export_site("source-site", package, package_type="lightweight")
    inspection = target.inspect_package(package, target_site_id="source-site")
    token = inspection.get("engineering_merge", {}).get("preview_token", "")
    with (tmp_path / "kill-worker.log").open("w+b") as output:
        process = subprocess.Popen(
            [sys.executable, "-c", _LIGHTWEIGHT_KILL_WORKER, str(tmp_path / "target"), str(package), phase, token],
            stdout=output, stderr=subprocess.STDOUT,
        )
        try:
            import time

            deadline = time.monotonic() + 18
            reached = False
            while time.monotonic() < deadline:
                trace = (tmp_path / "kill-worker.log").read_bytes()
                if b"kill-ready" in trace:
                    reached = True
                    break
                if process.poll() is not None:
                    break
                time.sleep(0.05)
            assert reached, trace.decode(errors="replace")
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)
    assert process.returncode != 0
    if phase == "published_assets":
        interrupted = subprocess.run(
            [sys.executable, "-c", """
import os
import sys
from pathlib import Path
from netconsole.core.paths import PathResolver
from netconsole.services.site_storage import SitePackageService
root = Path(sys.argv[1])
unlink = Path.unlink
def interrupt(path, *args, **kwargs):
    unlink(path, *args, **kwargs)
    if path.name == 'round3.dxf':
        os._exit(79)
Path.unlink = interrupt
SitePackageService(PathResolver(app_root=root/'app', data_root=root/'data-root')).recover_orphaned_staging()
""", str(tmp_path / "target")], timeout=20,
        )
        assert interrupted.returncode == 79
    recovered = subprocess.run(
        [sys.executable, "-c", """
import json
import sys
from pathlib import Path
from netconsole.core.paths import PathResolver
from netconsole.services.site_storage import SitePackageService
root = Path(sys.argv[1])
paths = PathResolver(app_root=root / 'app', data_root=root / 'data-root')
print(json.dumps(SitePackageService(paths).recover_orphaned_staging().to_dict()))
""", str(tmp_path / "target")],
        capture_output=True, check=True, timeout=20,
    )
    recovery = json.loads(recovered.stdout)
    assert recovery["status"] == "PASS", recovery["failures"]
    assert recovery["completed_lightweight_assets"] == int(retained and existing)
    assert recovery["completed_site_imports"] == int(retained and not existing)
    if existing and phase in {"writing_database", "copying_attachment", "published_assets", "before_db_commit"}:
        assert recovery["rolled_back_lightweight_assets"] == 1
    restarted = SitePackageService(target_paths)
    second_recovery = restarted.recover_orphaned_staging()
    assert second_recovery.status == "PASS"
    assert second_recovery.rolled_back_lightweight_assets == second_recovery.completed_lightweight_assets == 0
    site_root = target_paths.site_dir("source-site")
    assert site_root.exists() == (existing or retained)
    if existing:
        assert original.read_bytes() == b"local original"
    if existing or retained:
        assert (site_root / relative).exists() == retained
        with sqlite3.connect(target_paths.site_db_path("source-site")) as connection:
            assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert not connection.execute("PRAGMA foreign_key_check").fetchall()
            assert bool(connection.execute("SELECT id FROM rail_ap_design_version WHERE id='v2'").fetchone()) == retained
    fresh_token = restarted.inspect_package(package, target_site_id="source-site").get("engineering_merge", {}).get("preview_token", "")
    if phase == "published_assets":
        def prevent_publication(*_args):
            raise PermissionError("fixture cannot publish the attachment")

        with monkeypatch.context() as patch:
            patch.setattr(os, "link", prevent_publication)
            with pytest.raises(SiteStorageError) as failed:
                restarted.import_site(package, site_id="source-site", engineering_preview_token=fresh_token)
        assert failed.value.code == "SITE_IMPORT_ASSET_PUBLISH_FAILED"
        assert not (site_root / relative).exists()
        with sqlite3.connect(target_paths.site_db_path("source-site")) as connection:
            assert connection.execute("SELECT id FROM rail_ap_design_version WHERE id='v2'").fetchone() is None
    restarted.import_site(package, site_id="source-site", engineering_preview_token=fresh_token)
    restarted.import_site(package, site_id="source-site")
    assert hashlib.sha256((site_root / relative).read_bytes()).digest() == hashlib.sha256(drawing.read_bytes()).digest()
    assert not list(site_root.rglob(".nc-import-*.tmp"))
    with sqlite3.connect(target_paths.site_db_path("source-site")) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not connection.execute("PRAGMA foreign_key_check").fetchall()
        rows = connection.execute("SELECT data_json FROM rail_ap_design_version WHERE id='v2'").fetchall()
        assert len(rows) == 1
        assert json.loads(rows[0][0])["project_engineering"]["drawings"][0]["reference"] == relative
        if existing:
            assert connection.execute("SELECT official_name FROM rail_infra_node WHERE node_uid='local-station'").fetchone() == ("本地车站",)


@pytest.mark.parametrize("names", [
    ("../escape",), ("/absolute",), ("C:/absolute",), ("a/../b",),
    ("site/data", "site/data"), ("site/data", "SITE/DATA"),
    ("site/data", "site/data/child"), ("site/data:ads",), ("site/CON.txt",),
    ("site/" + "a" * 256,),
])
def test_lightweight_security_rejects_ambiguous_archive_names(tmp_path: Path, names: tuple[str, ...]) -> None:
    package = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("manifest.json", "{}")
        for name in dict.fromkeys(names):
            archive.writestr(name, b"")
        if len(set(names)) != len(names):
            with pytest.warns(UserWarning, match="Duplicate name"):
                archive.writestr(names[0], b"")
    with pytest.raises(SiteStorageError) as error:
        SitePackageService(_paths(tmp_path)).inspect_package(package)
    assert error.value.code == "SITE_IMPORT_INVALID_PACKAGE"
    assert "路径" in str(error.value)


def test_lightweight_security_rejects_excessive_compression(tmp_path: Path) -> None:
    package = tmp_path / "compressed.zip"
    with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        with archive.open("site/data", "w") as stream:
            for _ in range(20):
                stream.write(bytes(1024 * 1024))
    with pytest.raises(SiteStorageError, match="压缩率"):
        SitePackageService(_paths(tmp_path)).inspect_package(package)


def test_lightweight_security_rejects_duplicate_attachment_records() -> None:
    from netconsole.services.lightweight_site_database import MIGRATION_SCHEMA_VERSION
    from netconsole.services.site_storage import _validated_lightweight_business_paths

    name = "site/files/rail_transit/design/drawing.dxf"
    digest = "a" * 64
    drawing = {
        "kind": "drawing", "status": "included", "path": name,
        "original_relative_path": name.removeprefix("site/"), "sha256": digest,
        "size_bytes": 4,
    }
    manifest = {
        "ap_design_engineering": {"schema_version": MIGRATION_SCHEMA_VERSION},
        "manifest_integrity": "sha256-sidecar-v1",
        "file_sizes": {name: 4},
        "portable_files": [drawing, dict(drawing)],
    }
    with pytest.raises(SiteStorageError, match="附件路径冲突"):
        _validated_lightweight_business_paths(manifest, {name: digest})


def test_lightweight_security_rejects_retired_package_format(tmp_path: Path) -> None:
    package = tmp_path / "retired-lightweight.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("manifest.json", json.dumps({
            "format": "netconsole-lightweight-package",
            "format_version": 1,
        }))
    with pytest.raises(SiteStorageError) as error:
        SitePackageService(_paths(tmp_path / "data")).inspect_package(package)
    assert error.value.code == "SITE_IMPORT_VERSION_UNSUPPORTED"


def test_batch_lightweight_bundle_excludes_wps_and_unselected_sites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    for site_id in ("site-one", "site-two", "not-selected"):
        sites.create_site(site_id, site_id)
    wps = WpsSyncRepository(paths, "site-one", protect=_test_wps_protection, unprotect=_test_wps_protection)
    wps.initialize()
    wps.upsert_target(
        business_key=TRACKSIDE_AP_WPS_BUSINESS_KEY,
        target_code="wps_standard_spreadsheet",
        target_type=WpsTargetType.STANDARD_SPREADSHEET,
        target_name="WPS 云文档",
        document_open_url="https://www.kdocs.cn/l/test",
        webhook_url="https://www.kdocs.cn/api/v3/ide/file/test/script/test/sync_task",
        expected_document_id="test",
        enabled=True,
        timeout_seconds=30,
        token="Plaintext-Token-For-Bundle-Test",
    )
    monkeypatch.setattr(WpsSyncRepository, "resolve_token", lambda *args: pytest.fail("lightweight export must not resolve tokens"))
    package = tmp_path / "exports" / "bundle.zip"
    result = SitePackageService(paths, sites).export_lightweight_bundle(
        ["site-one", "site-two"], package,
        table_preferences={"rail.trackside-ap-business.table.main": {"version": 1, "order": ["site"]}},
    )
    assert result["site_count"] == 2
    with zipfile.ZipFile(package) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["format_version"] == 2
        assert manifest["wps_tokens_plaintext"] is False
        assert manifest["contains_credentials"] is True
        assert manifest["encrypted"] is False
        assert set(bundle.namelist()) == {"manifest.json", "README.txt", "sites/site-one.zip", "sites/site-two.zip"}
        assert "app_version" in manifest and "build_commit" in manifest
        for site_id in ("site-one", "site-two"):
            nested = tmp_path / f"{site_id}.zip"
            nested.write_bytes(bundle.read(f"sites/{site_id}.zip"))
            assert SitePackageService(paths, sites).inspect_package(nested)["can_import"] is True
        for path, expected in manifest["checksums"].items():
            assert hashlib.sha256(bundle.read(path)).hexdigest() == expected


def test_lightweight_export_uses_registry_id_and_legacy_directory_database(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    legacy_name = "宁波地铁12号线"
    paths.ensure_site_dirs(legacy_name)
    Database(paths.site_db_path(legacy_name)).initialize()
    (paths.site_dir(legacy_name) / "site_meta.json").write_text(
        json.dumps({"display_name": legacy_name}, ensure_ascii=False),
        encoding="utf-8",
    )
    sites = SiteApplicationService(paths)
    legacy = next(
        item for item in sites.list_sites() if item["display_name"] == legacy_name
    )
    package = tmp_path / "导出目录 with spaces" / "当前局点.zip"
    stages: list[str] = []

    result = SitePackageService(paths, sites).export_site(
        str(legacy["site_id"]),
        package,
        package_type="lightweight",
        progress=lambda stage, _current, _total, _message: stages.append(stage),
    )

    assert result["package_type"] == "lightweight"
    assert stages == [
        "SOURCE_DB_OPEN",
        "SOURCE_DB_OPEN",
        "ZIP_WRITE",
        "ARTIFACT_FINALIZE",
    ]
    with zipfile.ZipFile(package) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        site_metadata = json.loads(archive.read("site/site_meta.json"))
        snapshot = tmp_path / "snapshot.db"
        snapshot.write_bytes(archive.read("site/db/devices.db"))
    assert manifest["site_id"] == legacy["site_id"]
    assert manifest["site_name"] == legacy_name
    assert site_metadata["display_name"] == legacy_name
    with sqlite3.connect(snapshot) as connection:
        assert connection.execute("PRAGMA schema_version").fetchone() is not None


def test_batch_lightweight_export_excludes_wps_from_legacy_directory_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _paths(tmp_path)
    legacy_name = "宁波地铁12号线"
    paths.ensure_site_dirs(legacy_name)
    Database(paths.site_db_path(legacy_name)).initialize()
    (paths.site_dir(legacy_name) / "site_meta.json").write_text(
        json.dumps({"display_name": legacy_name}, ensure_ascii=False),
        encoding="utf-8",
    )
    sites = SiteApplicationService(paths)
    legacy = next(
        item for item in sites.list_sites() if item["display_name"] == legacy_name
    )
    wps = WpsSyncRepository(
        paths,
        legacy_name,
        protect=_test_wps_protection,
        unprotect=_test_wps_protection,
    )
    wps.initialize()
    wps.upsert_target(
        business_key=TRACKSIDE_AP_WPS_BUSINESS_KEY,
        target_code="wps_standard_spreadsheet",
        target_type=WpsTargetType.STANDARD_SPREADSHEET,
        target_name="WPS 云文档",
        document_open_url="https://www.kdocs.cn/l/legacy-test",
        webhook_url="https://www.kdocs.cn/api/v3/ide/file/legacy/sync_task",
        expected_document_id="legacy-test",
        enabled=True,
        timeout_seconds=30,
        token="Legacy-Directory-Token",
    )
    monkeypatch.setattr(
        WpsSyncRepository,
        "resolve_token",
        lambda *args: pytest.fail("lightweight export must not resolve tokens"),
    )

    package = tmp_path / "exports" / "legacy-batch.zip"
    result = SitePackageService(paths, sites).export_lightweight_bundle(
        [legacy["site_id"]], package
    )

    assert result["site_count"] == 1
    with zipfile.ZipFile(package) as bundle:
        assert f"sites/{legacy['site_id']}.zip" in bundle.namelist()
        assert not any(name.startswith("wps-connections/") for name in bundle.namelist())


def test_lightweight_export_missing_source_database_fails_without_autoinit(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("missing-source", "缺失源库局点")
    source = paths.site_db_path("missing-source")
    source.unlink()
    package = tmp_path / "exports" / "missing.zip"

    with pytest.raises(SiteStorageError) as failure:
        SitePackageService(paths, sites).export_site(
            "missing-source", package, package_type="lightweight"
        )

    assert failure.value.code == "SITE_DB_NOT_FOUND"
    assert not source.exists()
    assert not package.exists()


def test_site_export_job_reports_safe_stages_and_destination(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("handler-site", "任务导出局点")
    package = tmp_path / "selected output" / "handler.zip"
    progress: list[tuple[str, object]] = []
    context = JobContext(
        "job-site-export",
        "site_export",
        {
            "site_id": "handler-site",
            "package_type": "lightweight",
            "destination_path": str(package),
        },
        lambda stage, _current, _total, message: progress.append((stage, message)),
        lambda: False,
        paths,
    )

    result = run_site_export(context)

    assert result["package_type"] == "lightweight"
    assert package.is_file()
    stages = [stage for stage, _message in progress]
    assert stages[0] == "SOURCE_DB_OPEN"
    assert stages.index("SOURCE_DB_OPEN") < stages.index("ZIP_WRITE") < stages.index("ARTIFACT_FINALIZE")
    assert "ZIP_WRITE" in stages
    assert "ARTIFACT_FINALIZE" in stages
    assert "DESTINATION_SAVE" in stages
    destination_message = next(
        message for stage, message in progress if stage == "DESTINATION_SAVE"
    )
    assert isinstance(destination_message, dict)
    assert destination_message["destination_path"] == str(package.resolve())


def test_lightweight_package_round_trips_table_preferences_and_keeps_old_layout_optional(
    tmp_path: Path,
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    package = tmp_path / "source-lightweight.zip"
    preferences = {
        "device-detail.interfaces": {
            "version": 1,
            "order": ["name", "status"],
            "columns": [
                {"key": "name", "visible": True, "width": 180, "fixed": "left"},
                {"key": "status", "visible": False},
            ],
        },
    }

    SitePackageService(source_paths, source_sites).export_site(
        "source-site",
        package,
        package_type="lightweight",
        table_preferences=preferences,
    )
    inspected = SitePackageService(source_paths, source_sites).inspect_package(package)
    assert inspected["table_preferences"] == preferences
    with zipfile.ZipFile(package) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["table_preferences_path"] == "table-column-preferences.json"
        assert "table-column-preferences.json" in manifest["checksums"]
        assert json.loads(archive.read("table-column-preferences.json")) == preferences

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    imported = SitePackageService(target_paths, target_sites).import_site(
        package,
        site_id="restored-site",
    )
    assert imported["site_switchable"] is True
    assert imported["table_preferences"] == preferences


def test_lightweight_package_rejects_missing_required_file_and_checksum_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _paths(tmp_path / "source")
    sites = SiteApplicationService(paths)
    sites.create_site("site-one", "一号线")
    package = tmp_path / "site-lightweight.zip"
    packages = SitePackageService(paths, sites)
    packages.export_site("site-one", package, package_type="lightweight")

    missing = tmp_path / "missing-core.zip"
    with zipfile.ZipFile(package) as source, zipfile.ZipFile(
        missing, "w", compression=zipfile.ZIP_DEFLATED
    ) as target:
        for info in source.infolist():
            if info.filename != "site/db/devices.db":
                target.writestr(info, source.read(info.filename))
    with pytest.raises(SiteStorageError) as missing_error:
        packages.inspect_package(missing)
    assert missing_error.value.code == "SITE_IMPORT_INVALID_PACKAGE"

    tampered = tmp_path / "tampered-lightweight.zip"
    with zipfile.ZipFile(package) as source, zipfile.ZipFile(
        tampered, "w", compression=zipfile.ZIP_DEFLATED
    ) as target:
        for info in source.infolist():
            value = (
                b"tampered"
                if info.filename == "site/db/devices.db"
                else source.read(info.filename)
            )
            target.writestr(info, value)
    with pytest.raises(SiteStorageError) as checksum_error:
        packages.inspect_package(tampered)
    assert checksum_error.value.code == "SITE_IMPORT_CHECKSUM_FAILED"

    inspect_package = packages.inspect_package

    def replace_after_inspection(*args, **kwargs):
        result = inspect_package(*args, **kwargs)
        tampered.replace(package)
        return result

    monkeypatch.setattr(packages, "inspect_package", replace_after_inspection)
    with pytest.raises(SiteStorageError) as changed_error:
        packages.import_site(package, site_id="changed-after-inspection")
    assert changed_error.value.code == "SITE_IMPORT_CHECKSUM_FAILED"
    assert not paths.site_dir("changed-after-inspection").exists()


@pytest.mark.parametrize("package_type", ["full_migration", "sanitized_share"])
def test_site_package_excludes_online_mr_transient_and_rollback_files(
    tmp_path: Path,
    package_type: str,
) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("site-one", "一号线")
    session = (
        paths.site_dir("site-one")
        / "files"
        / "rail_transit"
        / "online_mr"
        / "profile-one"
        / "sessions"
        / "session-one"
    )
    current = session / "parsed" / "online_diagnosis.sqlite"
    candidate = session / "parsed" / "online_diagnosis.sqlite.upgrading"
    rollback = (
        session / "parsed" / "retired" / "online_diagnosis.previous.sqlite"
    )
    _create_auxiliary_sqlite(current, "current")
    _create_auxiliary_sqlite(candidate, "candidate")
    _create_auxiliary_sqlite(rollback, "rollback")
    (session / "parsed" / "online_diagnosis.upgrade.json").write_text(
        "{}", encoding="utf-8"
    )
    (session / "view").mkdir(parents=True)
    (session / "view" / "live.json").write_text("{}", encoding="utf-8")
    (session / "raw").mkdir(parents=True)
    (session / "raw" / "mesh.log").write_text("raw", encoding="utf-8")
    (session / "session_meta.json").write_text("{}", encoding="utf-8")
    package = tmp_path / f"{package_type}.ncsite"

    SitePackageService(paths, sites).export_site(
        "site-one", package, package_type=package_type
    )

    prefix = (
        "site/files/rail_transit/online_mr/profile-one/"
        "sessions/session-one/"
    )
    with zipfile.ZipFile(package) as archive:
        names = set(archive.namelist())
    assert prefix + "parsed/online_diagnosis.sqlite" in names
    assert prefix + "raw/mesh.log" in names
    assert prefix + "session_meta.json" in names
    assert prefix + "parsed/online_diagnosis.sqlite.upgrading" not in names
    assert prefix + "parsed/online_diagnosis.upgrade.json" not in names
    assert prefix + "parsed/retired/online_diagnosis.previous.sqlite" not in names
    assert prefix + "view/live.json" not in names


@pytest.mark.parametrize("package_type", ["full_migration", "sanitized_share"])
def test_site_package_round_trips_all_sqlite_suffixes_from_wal_snapshot(
    tmp_path: Path,
    package_type: str,
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    source_root = source_paths.site_dir("source-site")
    wal_database = (
        source_root / "files" / "rail_transit" / "ground_unattended" / "index.sqlite"
    )
    sqlite3_database = source_root / "files" / "analysis" / "result.sqlite3"
    wal_database.parent.mkdir(parents=True, exist_ok=True)
    wal_connection = sqlite3.connect(wal_database)
    try:
        assert wal_connection.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        wal_connection.execute("PRAGMA wal_autocheckpoint=0")
        wal_connection.execute("CREATE TABLE samples (value TEXT NOT NULL)")
        wal_connection.execute(
            "INSERT INTO samples (value) VALUES (?)", ("uncheckpointed",)
        )
        wal_connection.commit()
        assert Path(f"{wal_database}-wal").is_file()
        _create_auxiliary_sqlite(sqlite3_database, "sqlite3-snapshot")

        package = tmp_path / f"{package_type}.ncsite"
        SitePackageService(source_paths, source_sites).export_site(
            "source-site",
            package,
            package_type=package_type,
        )
    finally:
        wal_connection.close()

    wal_entry = "site/files/rail_transit/ground_unattended/index.sqlite"
    sqlite3_entry = "site/files/analysis/result.sqlite3"
    with zipfile.ZipFile(package) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert "site/db/devices.db" in manifest["databases"]
        assert wal_entry in manifest["databases"]
        assert sqlite3_entry in manifest["databases"]
        archive.extract(wal_entry, tmp_path / "inspect")
    with sqlite3.connect(tmp_path / "inspect" / wal_entry) as connection:
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert connection.execute("SELECT value FROM samples").fetchone() == (
            "uncheckpointed",
        )

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    SitePackageService(target_paths, target_sites).import_site(
        package,
        site_id="restored-site",
    )
    restored_wal = target_paths.site_dir("restored-site") / wal_entry.removeprefix(
        "site/"
    )
    restored_sqlite3 = target_paths.site_dir(
        "restored-site"
    ) / sqlite3_entry.removeprefix("site/")
    with sqlite3.connect(restored_wal) as connection:
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert connection.execute("SELECT value FROM samples").fetchone() == (
            "uncheckpointed",
        )
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    with sqlite3.connect(restored_sqlite3) as connection:
        assert connection.execute("SELECT value FROM samples").fetchone() == (
            "sqlite3-snapshot",
        )
    assert not Path(f"{restored_wal}-wal").exists()
    assert not Path(f"{restored_wal}-shm").exists()
    assert not list(source_paths.temp_dir.glob("netconsole-site-export-*"))
    assert not list((target_paths.temp_dir / "site-import-staging").glob("*"))


def test_site_package_rejects_corrupt_sqlite3_and_cleans_import_staging(
    tmp_path: Path,
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    database = source_paths.site_dir("source-site") / "files" / "bad.sqlite3"
    _create_auxiliary_sqlite(database, "before-corruption")
    package = tmp_path / "source.ncsite"
    SitePackageService(source_paths, source_sites).export_site("source-site", package)

    corrupt_name = "site/files/bad.sqlite3"
    corrupt_value = b"not a sqlite database"
    rewritten = tmp_path / "corrupt.ncsite"
    with zipfile.ZipFile(package) as source:
        manifest = json.loads(source.read("manifest.json"))
        checksums = json.loads(source.read("checksums.json"))
        digest = hashlib.sha256(corrupt_value).hexdigest()
        manifest["checksums"][corrupt_name] = digest
        checksums[corrupt_name] = digest
        with zipfile.ZipFile(
            rewritten, "w", compression=zipfile.ZIP_DEFLATED
        ) as target:
            for info in source.infolist():
                value = source.read(info.filename)
                if info.filename == corrupt_name:
                    value = corrupt_value
                elif info.filename == "manifest.json":
                    value = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
                elif info.filename == "checksums.json":
                    value = json.dumps(checksums, ensure_ascii=False).encode("utf-8")
                target.writestr(info, value)

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    with pytest.raises(SiteStorageError) as raised:
        SitePackageService(target_paths, target_sites).import_site(
            rewritten,
            site_id="corrupt-site",
        )

    assert raised.value.code == "SITE_MIGRATION_FAILED"
    assert not target_paths.site_dir("corrupt-site").exists()
    assert not list((target_paths.temp_dir / "site-import-staging").glob("*"))


def test_site_sync_staging_uses_managed_temp_and_cleans_success_and_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from netconsole.services import site_sync as site_sync_module

    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("site-one", "一号线")
    packages = SitePackageService(paths, sites)
    original_temporary_directory = site_sync_module.tempfile.TemporaryDirectory
    temporary_roots: list[Path | None] = []

    def tracked_temporary_directory(*args: object, **kwargs: object):
        directory = kwargs.get("dir")
        temporary_roots.append(Path(directory).resolve() if directory else None)
        return original_temporary_directory(*args, **kwargs)

    monkeypatch.setattr(
        site_sync_module.tempfile,
        "TemporaryDirectory",
        tracked_temporary_directory,
    )
    packages.export_site(
        "site-one",
        tmp_path / "field-success.ncsite",
        package_type="field_collection",
    )

    original_replace = site_sync_module.os.replace
    failed_destination = (tmp_path / "field-failure.ncsite").resolve()

    def fail_destination_publish(source: object, destination: object) -> None:
        if Path(destination).resolve() == failed_destination:
            raise OSError("forced package publish failure")
        original_replace(source, destination)

    monkeypatch.setattr(site_sync_module.os, "replace", fail_destination_publish)
    with pytest.raises(OSError, match="forced package publish failure"):
        packages.export_site(
            "site-one",
            failed_destination,
            package_type="field_collection",
        )

    assert temporary_roots == [paths.temp_dir.resolve(), paths.temp_dir.resolve()]
    assert paths.temp_dir.is_dir()
    assert not list(paths.temp_dir.glob("netconsole-*"))
    assert not failed_destination.exists()
    assert not list(tmp_path.glob(".field-failure.ncsite.*.tmp"))


def test_full_migration_package_plainly_copies_and_restores_credentials(
    tmp_path: Path,
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "完整迁移局点")
    secret = "NetConsole-Test-Password-123"
    community = "private-test-community"
    tunnel_secret = "Tunnel-Test-Password-456"
    with sqlite3.connect(source_paths.site_db_path("source-site")) as connection:
        connection.execute(
            "INSERT INTO devices (device_uuid, name, primary_address, device_vendor, "
            "device_type, username, password, ssh_username, ssh_password, "
            "snmp_ro_community, tunnel1_enabled, tunnel1_host, tunnel1_username, "
            "tunnel1_password, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
            (
                "device-full",
                "H3C-AC",
                "192.0.2.20",
                "H3C",
                "AC",
                "admin",
                secret,
                "admin",
                secret,
                community,
                1,
                "192.0.2.21",
                "tunnel-admin",
                tunnel_secret,
            ),
        )
        connection.commit()
    package = tmp_path / "full.ncsite"
    packages = SitePackageService(source_paths, source_sites)

    exported = packages.export_site("source-site", package)

    assert exported["contains_credentials"] is True
    assert exported["encrypted"] is False
    with zipfile.ZipFile(package) as archive:
        assert "site/db/devices.db" in archive.namelist()
        assert "payload.enc" not in archive.namelist()
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["format_version"] == 4
        assert manifest["encrypted"] is False
        assert manifest["contains_credentials"] is True
        assert "完整迁移包包含设备用户名和密码" in archive.read("README.txt").decode(
            "utf-8"
        )
        archive.extract("site/db/devices.db", tmp_path / "inspect-full")
    with sqlite3.connect(
        tmp_path / "inspect-full" / "site" / "db" / "devices.db"
    ) as connection:
        unpacked = connection.execute(
            "SELECT username, password, ssh_username, ssh_password, "
            "snmp_ro_community, tunnel1_username, tunnel1_password "
            "FROM devices WHERE device_uuid = 'device-full'"
        ).fetchone()
    assert unpacked == (
        "admin",
        secret,
        "admin",
        secret,
        community,
        "tunnel-admin",
        tunnel_secret,
    )

    inspected = packages.inspect_package(package)
    assert inspected["encrypted"] is False
    assert inspected["contains_credentials"] is True

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    imported = SitePackageService(target_paths, target_sites).import_site(
        package,
        site_id="restored-site",
        display_name="恢复局点",
    )
    restored = DeviceRepository(
        Database(target_paths.site_db_path("restored-site"))
    ).get_by_uuid("device-full")
    identity_state = ApIdentityQueryService(
        Database(target_paths.site_db_path("restored-site"))
    ).index_state()

    assert imported["requires_credentials"] is False
    assert imported["credential_reentry_count"] == 0
    assert restored is not None
    assert identity_state is not None
    assert int(identity_state["revision"]) > 0
    assert restored.ssh_password == secret
    assert restored.snmp_ro_community == community
    assert restored.tunnel1_password == tunnel_secret
    assert restored.credential_status == "available"


def test_full_migration_round_trips_sync_authorities_without_plaintext_wps_token(
    tmp_path: Path,
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("site-one", "源局点")
    source_repository = WpsSyncRepository(
        source_paths,
        "site-one",
        protect=_test_wps_protection,
        unprotect=_test_wps_protection,
    )
    secret = "WPS-site-package-secret"
    source_target = source_repository.upsert_target(
        business_key=TRACKSIDE_AP_WPS_BUSINESS_KEY,
        target_code="wps_standard_sheet",
        target_type=WpsTargetType.STANDARD_SPREADSHEET,
        target_name="WPS 普通表格",
        document_open_url="https://example.test/document",
        webhook_url="https://example.test/webhook",
        expected_document_id="document-one",
        token=secret,
    )
    source_sync = source_paths.site_sync_dir("site-one")
    baseline = source_sync / "baselines" / "11111111-1111-1111-1111-111111111111"
    _create_auxiliary_sqlite(baseline / "devices.db", "baseline-device")
    baseline_manifest = baseline / "manifest.json"
    baseline_manifest.write_text(
        json.dumps({"baseline_id": baseline.name, "base_revision": 7}),
        encoding="utf-8",
    )
    import_audit = source_sync / "imports" / "return-one.json"
    import_audit.parent.mkdir(parents=True)
    import_audit.write_text(
        json.dumps({"package_id": "return-one", "applied_revision": 8}),
        encoding="utf-8",
    )
    (source_sync / "imports" / "interrupted.part").write_bytes(b"transient")

    sanitized_package = tmp_path / "sanitized.ncsite"
    SitePackageService(source_paths, source_sites).export_site(
        "site-one",
        sanitized_package,
        package_type="sanitized_share",
    )
    with zipfile.ZipFile(sanitized_package) as archive:
        assert not any(name.startswith("site/sync/") for name in archive.namelist())

    package = tmp_path / "full.ncsite"
    SitePackageService(source_paths, source_sites).export_site("site-one", package)
    with zipfile.ZipFile(package) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("manifest.json"))
        wps_payload = archive.read("site/sync/wps_sync.sqlite")
    assert {
        "site/sync/wps_sync.sqlite",
        "site/sync/baselines/11111111-1111-1111-1111-111111111111/devices.db",
        "site/sync/baselines/11111111-1111-1111-1111-111111111111/manifest.json",
        "site/sync/imports/return-one.json",
    } <= names
    assert "site/sync/imports/interrupted.part" not in names
    assert "site/sync/wps_sync.sqlite" in manifest["databases"]
    assert secret.encode("utf-8") not in wps_payload

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    target_sites.create_site("site-one", "原目标局点")
    SitePackageService(target_paths, target_sites).import_site(
        package,
        replace_site_id="site-one",
        display_name="恢复局点",
    )

    del target_sites
    restarted_sites = SiteApplicationService(target_paths)
    restored_root = restarted_sites.registry.get("site-one").root_path
    restored_repository = WpsSyncRepository(
        target_paths,
        "site-one",
        protect=_test_wps_protection,
        unprotect=_test_wps_protection,
    )
    restored_target = restored_repository.get_target(
        TRACKSIDE_AP_WPS_BUSINESS_KEY,
        "wps_standard_sheet",
    )
    assert restored_target.credential_id == source_target.credential_id
    assert restored_repository.resolve_token(restored_target) == secret
    assert json.loads(
        (restored_root / import_audit.relative_to(source_paths.site_dir("site-one"))).read_text(
            encoding="utf-8"
        )
    ) == {"package_id": "return-one", "applied_revision": 8}
    assert json.loads(
        (
            restored_root
            / baseline_manifest.relative_to(source_paths.site_dir("site-one"))
        ).read_text(encoding="utf-8")
    )["base_revision"] == 7
    with sqlite3.connect(
        restored_root / baseline.relative_to(source_paths.site_dir("site-one")) / "devices.db"
    ) as connection:
        assert connection.execute("SELECT value FROM samples").fetchone() == (
            "baseline-device",
        )
    with sqlite3.connect(restored_repository.path) as connection:
        encrypted_token = connection.execute(
            "SELECT encrypted_token FROM wps_credentials WHERE credential_id = ?",
            (restored_target.credential_id,),
        ).fetchone()[0]
    assert bytes(encrypted_token) != secret.encode("utf-8")


def test_full_migration_round_trip_preserves_device_group_contract(
    tmp_path: Path,
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    source_database = Database(source_paths.site_db_path("source-site"))
    groups = DeviceGroupRepository(source_database, "source-site")
    chinese_group = groups.create("车站通信设备", sort_order=71)
    empty_group = groups.create("暂未投运设备", sort_order=72)
    assert chinese_group.id is not None
    assert empty_group.id is not None
    with sqlite3.connect(source_database.path) as connection:
        connection.executemany(
            "INSERT INTO devices (device_uuid, name, group_id, device_vendor, "
            "device_type, work_scope_status, primary_address, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
            [
                (
                    "device-h3c",
                    "H3C-AC",
                    int(chinese_group.id),
                    "H3C",
                    "AC",
                    "included",
                    "192.0.2.41",
                ),
                (
                    "device-zte",
                    "ZTE-SW",
                    int(chinese_group.id),
                    "ZTE",
                    "SW",
                    "excluded",
                    "192.0.2.42",
                ),
                (
                    "device-other",
                    "OTHER-MR",
                    None,
                    "Other",
                    "MR",
                    "included",
                    "192.0.2.43",
                ),
            ],
        )
        connection.executemany(
            "INSERT INTO rail_device_engineering "
            "(device_uuid, station_id, station_name, project_phase, updated_at) "
            "VALUES (?, '', ?, ?, datetime('now'))",
            [
                ("device-h3c", "同一站点", "phase_2"),
                ("device-zte", "同一站点", "phase_1"),
                ("device-other", "另一站点", "other"),
            ],
        )
        source_groups = connection.execute(
            "SELECT id, name, sort_order FROM device_groups ORDER BY id"
        ).fetchall()
        source_memberships = connection.execute(
            "SELECT device_uuid, group_id FROM devices ORDER BY device_uuid"
        ).fetchall()
        connection.commit()

    package = tmp_path / "group-round-trip.ncsite"
    SitePackageService(source_paths, source_sites).export_site("source-site", package)
    with zipfile.ZipFile(package) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    group_summary = manifest["relation_summary"]["device_groups"]
    assert group_summary["schema_version"] == 1
    assert group_summary["group_count"] == len(source_groups)
    assert group_summary["grouped_device_count"] == 2
    assert group_summary["orphan_group_reference_count"] == 0

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    SitePackageService(target_paths, target_sites).import_site(
        package,
        site_id="restored-site",
        display_name="恢复局点",
    )
    with sqlite3.connect(target_paths.site_db_path("restored-site")) as connection:
        target_groups = connection.execute(
            "SELECT id, name, sort_order FROM device_groups ORDER BY id"
        ).fetchall()
        target_memberships = connection.execute(
            "SELECT device_uuid, group_id FROM devices ORDER BY device_uuid"
        ).fetchall()
        target_scopes = connection.execute(
            "SELECT DISTINCT site_id FROM device_groups ORDER BY site_id"
        ).fetchall()

    assert target_groups == source_groups
    assert target_memberships == source_memberships
    assert target_scopes == [("restored-site",)]
    assert any(row[1] == "暂未投运设备" for row in target_groups)


def test_legacy_v4_package_without_group_metadata_rebinds_unique_scope(
    tmp_path: Path,
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("legacy-source", "旧完整包")
    database = Database(source_paths.site_db_path("legacy-source"))
    group = DeviceGroupRepository(database, "legacy-source").create("旧包中文组")
    assert group.id is not None
    with sqlite3.connect(database.path) as connection:
        connection.execute(
            "INSERT INTO devices (device_uuid, name, group_id, primary_address, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))",
            ("legacy-device", "旧包设备", int(group.id), "192.0.2.51"),
        )
        connection.commit()
    package = tmp_path / "legacy-v4.ncsite"
    SitePackageService(source_paths, source_sites).export_site("legacy-source", package)
    rewritten = tmp_path / "legacy-v4-without-relation-metadata.ncsite"
    with zipfile.ZipFile(package) as source, zipfile.ZipFile(
        rewritten, "w", compression=zipfile.ZIP_DEFLATED
    ) as target:
        for info in source.infolist():
            value = source.read(info.filename)
            if info.filename == "manifest.json":
                manifest = json.loads(value)
                manifest.pop("site_scope", None)
                manifest.pop("relation_summary", None)
                value = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
            target.writestr(info, value)

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    SitePackageService(target_paths, target_sites).import_site(
        rewritten,
        site_id="legacy-target",
    )

    restored_groups = DeviceGroupRepository(
        Database(target_paths.site_db_path("legacy-target")), "legacy-target"
    ).list()
    restored = DeviceRepository(
        Database(target_paths.site_db_path("legacy-target"))
    ).get_by_uuid("legacy-device")
    assert any(item.name == "旧包中文组" for item in restored_groups)
    assert restored is not None
    assert restored.group_id == group.id


def test_full_package_import_rebinds_legacy_blank_group_scope(
    tmp_path: Path,
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("legacy-source", "旧空作用域局点")
    database = Database(source_paths.site_db_path("legacy-source"))
    group = DeviceGroupRepository(database, "legacy-source").create("旧空作用域组")
    assert group.id is not None
    with sqlite3.connect(database.path) as connection:
        connection.execute(
            "UPDATE device_groups SET site_id=''",
        )
        connection.execute(
            "INSERT INTO devices (device_uuid, name, group_id, primary_address, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))",
            ("legacy-blank-device", "旧设备", int(group.id), "192.0.2.52"),
        )
        connection.commit()
    package = tmp_path / "legacy-blank-scope.ncsite"
    SitePackageService(source_paths, source_sites).export_site("legacy-source", package)

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    SitePackageService(target_paths, target_sites).import_site(
        package,
        site_id="legacy-target",
    )

    restored_groups = DeviceGroupRepository(
        Database(target_paths.site_db_path("legacy-target")), "legacy-target"
    ).list()
    assert restored_groups
    assert {item.site_id for item in restored_groups} == {"legacy-target"}
    assert any(item.name == "旧空作用域组" for item in restored_groups)


def test_full_package_import_rejects_mixed_group_scopes(tmp_path: Path) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("mixed-source", "混合作用域局点")
    database = Database(source_paths.site_db_path("mixed-source"))
    groups = DeviceGroupRepository(database, "mixed-source")
    first = groups.create("正常组")
    second = groups.create("空作用域组")
    assert first.id is not None and second.id is not None
    with sqlite3.connect(database.path) as connection:
        connection.execute(
            "UPDATE device_groups SET site_id='' WHERE id=?",
            (int(second.id),),
        )
        connection.commit()
    package = tmp_path / "mixed-scope.ncsite"
    SitePackageService(source_paths, source_sites).export_site("mixed-source", package)

    target_paths = _paths(tmp_path / "target")
    with pytest.raises(SiteStorageError) as raised:
        SitePackageService(
            target_paths,
            SiteApplicationService(target_paths),
        ).import_site(package, site_id="mixed-target")

    assert raised.value.code == "SITE_IMPORT_RELATION_SCOPE_CONFLICT"
    assert not target_paths.site_dir("mixed-target").exists()


@pytest.mark.parametrize("schema_version", [2, True, 1.0])
def test_full_package_import_rejects_unknown_group_relation_schema(
    tmp_path: Path,
    schema_version: object,
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    database = Database(source_paths.site_db_path("source-site"))
    DeviceGroupRepository(database, "source-site").create("分组")
    package = tmp_path / "source.ncsite"
    SitePackageService(source_paths, source_sites).export_site("source-site", package)
    rewritten = tmp_path / "unknown-relation-schema.ncsite"
    with zipfile.ZipFile(package) as source, zipfile.ZipFile(
        rewritten, "w", compression=zipfile.ZIP_DEFLATED
    ) as target:
        for info in source.infolist():
            value = source.read(info.filename)
            if info.filename == "manifest.json":
                manifest = json.loads(value)
                manifest["relation_summary"]["device_groups"][
                    "schema_version"
                ] = schema_version
                value = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
            target.writestr(info, value)

    target_paths = _paths(tmp_path / "target")
    with pytest.raises(SiteStorageError) as raised:
        SitePackageService(
            target_paths,
            SiteApplicationService(target_paths),
        ).import_site(rewritten, site_id="target-site")

    assert raised.value.code == "SITE_IMPORT_RELATION_SCHEMA_UNSUPPORTED"
    assert not target_paths.site_dir("target-site").exists()


def test_import_migrates_database_in_staging_before_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("legacy-source", "旧局点")
    package = tmp_path / "legacy.ncsite"
    SitePackageService(source_paths, source_sites).export_site("legacy-source", package)

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    initialized_staging: list[Path] = []
    original_initialize = Database.initialize

    def fail_staging_initialize(database: Database) -> None:
        if "site-import-staging" in database.path.parts:
            initialized_staging.append(database.path)
            raise sqlite3.OperationalError("forced staging migration failure")
        original_initialize(database)

    monkeypatch.setattr(Database, "initialize", fail_staging_initialize)

    with pytest.raises(SiteStorageError, match="局点导入失败"):
        SitePackageService(target_paths, target_sites).import_site(
            package,
            site_id="legacy-target",
            display_name="迁移失败局点",
        )

    assert initialized_staging
    assert not target_paths.site_dir("legacy-target").exists()
    assert not any(
        record.site_id == "legacy-target" for record in target_sites.registry.list()
    )


def test_full_migration_checksum_tampering_publishes_nothing(
    tmp_path: Path,
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    package = tmp_path / "full.ncsite"
    SitePackageService(source_paths, source_sites).export_site("source-site", package)
    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    target_packages = SitePackageService(target_paths, target_sites)

    tampered = tmp_path / "tampered.ncsite"
    with zipfile.ZipFile(package) as source, zipfile.ZipFile(tampered, "w") as target:
        for info in source.infolist():
            value = source.read(info.filename)
            if info.filename == "site/site_meta.json":
                value = b"tampered"
            target.writestr(info, value)
    with pytest.raises(SiteStorageError) as changed:
        target_packages.import_site(
            tampered,
            site_id="tampered-site",
        )
    assert changed.value.code == "SITE_IMPORT_CHECKSUM_FAILED"
    assert not (target_paths.sites_dir / "tampered-site").exists()
    assert not list((target_paths.temp_dir / "site-import-staging").glob("*"))


def test_v4_full_migration_must_be_plain_and_contain_credentials(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("site-one", "一号线")
    sanitized = tmp_path / "sanitized.ncsite"
    SitePackageService(paths, sites).export_site(
        "site-one", sanitized, package_type="sanitized_share"
    )
    disguised = tmp_path / "disguised-full.ncsite"
    with (
        zipfile.ZipFile(sanitized) as source,
        zipfile.ZipFile(disguised, "w") as target,
    ):
        for info in source.infolist():
            value = source.read(info.filename)
            if info.filename == "manifest.json":
                manifest = json.loads(value)
                manifest["package_type"] = "full_migration"
                value = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
            target.writestr(info, value)

    with pytest.raises(SiteStorageError) as invalid:
        SitePackageService(paths, sites).inspect_package(disguised)

    assert invalid.value.code == "SITE_IMPORT_INVALID_PACKAGE"


def test_full_migration_replace_uses_package_credentials(tmp_path: Path) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    with sqlite3.connect(source_paths.site_db_path("source-site")) as connection:
        connection.execute(
            "INSERT INTO devices (device_uuid, name, primary_address, ssh_username, "
            "password, ssh_password, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
            (
                "shared-device",
                "包内设备",
                "192.0.2.31",
                "package-user",
                "package-secret",
                "package-secret",
            ),
        )
        connection.commit()
    package = tmp_path / "replace.ncsite"
    SitePackageService(source_paths, source_sites).export_site("source-site", package)

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    target_sites.create_site("target-site", "目标局点")
    with sqlite3.connect(target_paths.site_db_path("target-site")) as connection:
        connection.execute(
            "INSERT INTO devices (device_uuid, name, primary_address, ssh_username, "
            "password, ssh_password, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
            (
                "shared-device",
                "本地设备",
                "192.0.2.32",
                "local-user",
                "local-secret",
                "local-secret",
            ),
        )
        connection.commit()
    connection.close()

    SitePackageService(target_paths, target_sites).import_site(
        package,
        replace_site_id="target-site",
    )
    restored = DeviceRepository(
        Database(target_paths.site_db_path("target-site"))
    ).get_by_uuid("shared-device")

    assert restored is not None
    assert restored.ssh_password == "package-secret"


def test_site_package_detects_checksum_tampering(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    sites = SiteApplicationService(paths)
    sites.create_site("site-one", "一号线")
    package = tmp_path / "site.ncsite"
    packages = SitePackageService(paths, sites)
    packages.export_site("site-one", package, package_type="sanitized_share")
    tampered = tmp_path / "tampered.ncsite"
    with zipfile.ZipFile(package) as source, zipfile.ZipFile(tampered, "w") as target:
        for info in source.infolist():
            value = (
                b"tampered"
                if info.filename == "site/site_meta.json"
                else source.read(info.filename)
            )
            target.writestr(info, value)
    package.unlink()
    tampered.replace(package)

    with pytest.raises(SiteStorageError) as error:
        packages.inspect_package(package)

    assert error.value.code == "SITE_IMPORT_CHECKSUM_FAILED"


def test_site_package_rejects_path_traversal(tmp_path: Path) -> None:
    package = tmp_path / "unsafe.ncsite"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("../escape.txt", "bad")

    with pytest.raises(SiteStorageError) as error:
        SitePackageService(_paths(tmp_path / "case")).inspect_package(package)

    assert error.value.code == "SITE_IMPORT_INVALID_PACKAGE"


def test_import_as_new_site_is_staged_and_registered(tmp_path: Path) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    package = tmp_path / "source.ncsite"
    SitePackageService(source_paths, source_sites).export_site("source-site", package)
    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)

    result = SitePackageService(target_paths, target_sites).import_site(
        package,
        site_id="imported-site",
        display_name="导入局点",
    )

    assert result["requires_credentials"] is False
    assert result["credential_reentry_count"] == 0
    assert target_sites.get_site("imported-site")["display_name"] == "导入局点"
    assert target_paths.site_db_path("imported-site").is_file()


def test_imported_site_marks_credentials_for_reentry_and_new_secret_clears_marker(
    tmp_path: Path,
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "宁波地铁1号线")
    with sqlite3.connect(source_paths.site_db_path("source-site")) as connection:
        connection.execute(
            "INSERT INTO devices (device_uuid, name, primary_address, ssh_username, "
            "ssh_password, created_at, updated_at) VALUES (?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
            ("device-imported", "中文设备", "192.0.2.11", "admin", "secret"),
        )
        connection.commit()
    package = tmp_path / "source.ncsite"
    SitePackageService(source_paths, source_sites).export_site(
        "source-site", package, package_type="sanitized_share"
    )
    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)

    result = SitePackageService(target_paths, target_sites).import_site(
        package,
        site_id="imported-site",
        display_name="导入局点",
    )
    repository = DeviceRepository(Database(target_paths.site_db_path("imported-site")))
    imported = repository.get_by_uuid("device-imported")

    assert result["requires_credentials"] is True
    assert result["credential_reentry_count"] == 1
    assert imported is not None
    assert imported.ssh_password is None
    assert imported.credential_status == "needs_reentry"
    assert imported.credential_source == "imported_reference"
    assert imported.credential_error_code == "CREDENTIAL_REENTRY_REQUIRED"

    imported.ssh_password = "new-local-secret"
    saved = repository.update(imported)

    assert saved.ssh_password == "new-local-secret"
    assert saved.credential_status == "available"
    assert saved.credential_source == "local_database"


def test_import_replace_uses_legacy_directory_path(tmp_path: Path) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    source_database = Database(source_paths.site_db_path("source-site"))
    source_group = DeviceGroupRepository(source_database, "source-site").create(
        "保留分组"
    )
    assert source_group.id is not None
    with sqlite3.connect(source_database.path) as connection:
        connection.execute(
            "INSERT INTO devices (device_uuid, name, group_id, primary_address, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))",
            ("legacy-replace-device", "分组设备", int(source_group.id), "192.0.2.61"),
        )
        connection.commit()
    package = tmp_path / "source.ncsite"
    SitePackageService(source_paths, source_sites).export_site("source-site", package)

    target_paths = _paths(tmp_path / "target")
    legacy_name = "宁波地铁12号线"
    target_paths.ensure_site_dirs(legacy_name)
    Database(target_paths.site_db_path(legacy_name)).initialize()
    target_sites = SiteApplicationService(target_paths)
    legacy = next(
        item
        for item in target_sites.list_sites()
        if item["display_name"] == legacy_name
    )

    result = SitePackageService(target_paths, target_sites).import_site(
        package,
        replace_site_id=str(legacy["site_id"]),
        display_name="替换后的局点",
    )

    assert result["backup_created"] is True
    assert target_paths.site_db_path(legacy_name).is_file()
    assert not (target_paths.sites_dir / str(legacy["site_id"])).exists()
    assert (
        target_sites.get_site(str(legacy["site_id"]))["display_name"] == "替换后的局点"
    )
    with sqlite3.connect(target_paths.site_db_path(legacy_name)) as connection:
        scopes = connection.execute(
            "SELECT DISTINCT site_id FROM device_groups ORDER BY site_id"
        ).fetchall()
        restored = connection.execute(
            "SELECT group_id FROM devices WHERE device_uuid='legacy-replace-device'"
        ).fetchone()
    assert scopes == [(legacy_name,)]
    assert restored == (int(source_group.id),)


def test_full_migration_replace_restores_original_site_when_publish_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    source_sync = source_paths.site_sync_dir("source-site")
    _create_auxiliary_sqlite(source_sync / "wps_sync.sqlite", "replacement-sync")
    (source_sync / "baselines" / "replacement").mkdir(parents=True)
    (source_sync / "baselines" / "replacement" / "manifest.json").write_text(
        "replacement-baseline",
        encoding="utf-8",
    )
    (source_sync / "imports").mkdir(parents=True)
    (source_sync / "imports" / "replacement.json").write_text(
        "replacement-import",
        encoding="utf-8",
    )
    package = tmp_path / "source.ncsite"
    SitePackageService(source_paths, source_sites).export_site("source-site", package)

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    target_sites.create_site("target-site", "原局点")
    target_sync = target_paths.site_sync_dir("target-site")
    _create_auxiliary_sqlite(target_sync / "wps_sync.sqlite", "original-sync")
    original_baseline = target_sync / "baselines" / "original" / "manifest.json"
    original_baseline.parent.mkdir(parents=True)
    original_baseline.write_text("original-baseline", encoding="utf-8")
    original_import = target_sync / "imports" / "original.json"
    original_import.parent.mkdir(parents=True)
    original_import.write_text("original-import", encoding="utf-8")
    marker = target_paths.site_files_dir("target-site") / "original.txt"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("original-site-data", encoding="utf-8")

    def fail_register(_record: object) -> None:
        raise RuntimeError("simulated registry failure")

    monkeypatch.setattr(target_sites.registry, "register", fail_register)
    with pytest.raises(SiteStorageError) as failed:
        SitePackageService(target_paths, target_sites).import_site(
            package,
            replace_site_id="target-site",
        )

    assert failed.value.code == "SITE_IMPORT_FAILED"
    assert marker.read_text(encoding="utf-8") == "original-site-data"
    with sqlite3.connect(target_paths.site_db_path("target-site")) as connection:
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
    restarted_sites = SiteApplicationService(target_paths)
    restarted_root = restarted_sites.registry.get("target-site").root_path
    with sqlite3.connect(restarted_root / "sync" / "wps_sync.sqlite") as connection:
        assert connection.execute("SELECT value FROM samples").fetchone() == (
            "original-sync",
        )
    assert original_baseline.read_text(encoding="utf-8") == "original-baseline"
    assert original_import.read_text(encoding="utf-8") == "original-import"


def test_full_migration_replace_failure_restores_chinese_physical_site_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    package = tmp_path / "source.ncsite"
    SitePackageService(source_paths, source_sites).export_site("source-site", package)

    target_paths = _paths(tmp_path / "target")
    physical_name = "宁波地铁12号线"
    target_paths.ensure_site_dirs(physical_name)
    target_database = Database(target_paths.site_db_path(physical_name))
    target_database.initialize()
    target_sites = SiteApplicationService(target_paths)
    target_record = next(
        item for item in target_sites.list_sites() if item["display_name"] == physical_name
    )
    marker = target_paths.site_files_dir(physical_name) / "original.txt"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("original-site-data", encoding="utf-8")

    def fail_register(_record: object) -> None:
        raise RuntimeError("simulated registry failure")

    monkeypatch.setattr(target_sites.registry, "register", fail_register)
    with pytest.raises(SiteStorageError) as failed:
        SitePackageService(target_paths, target_sites).import_site(
            package,
            replace_site_id=str(target_record["site_id"]),
        )

    assert failed.value.code == "SITE_IMPORT_FAILED"
    assert marker.read_text(encoding="utf-8") == "original-site-data"
    assert target_paths.site_db_path(physical_name).is_file()
    assert not list(
        (target_paths.temp_dir / "site-import-replacement-journal").glob("*.json")
    )


def test_full_migration_new_site_failure_removes_unregistered_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    package = tmp_path / "source.ncsite"
    SitePackageService(source_paths, source_sites).export_site("source-site", package)

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)

    def fail_register(_record: object) -> None:
        raise RuntimeError("simulated registry failure")

    monkeypatch.setattr(target_sites.registry, "register", fail_register)
    with pytest.raises(SiteStorageError) as failed:
        SitePackageService(target_paths, target_sites).import_site(
            package,
            site_id="new-site",
        )

    assert failed.value.code == "SITE_IMPORT_FAILED"
    assert not target_paths.site_dir("new-site").exists()
    assert not list(
        (
            target_paths.temp_dir / "site-import-replacement-journal"
        ).glob("*.json")
    )


def test_full_migration_create_preserves_commit_when_register_raises_after_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    package = tmp_path / "source.ncsite"
    SitePackageService(source_paths, source_sites).export_site("source-site", package)

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    original_register = target_sites.registry.register

    def persist_then_fail(record: SiteRecord) -> None:
        original_register(record)
        raise RuntimeError("simulated crash after Registry persistence")

    monkeypatch.setattr(target_sites.registry, "register", persist_then_fail)
    result = SitePackageService(target_paths, target_sites).import_site(
        package,
        site_id="new-site",
        display_name="已提交局点",
    )

    assert result["site_id"] == "new-site"
    assert target_sites.get_site("new-site")["display_name"] == "已提交局点"
    assert target_paths.site_db_path("new-site").is_file()
    assert not list(
        (target_paths.temp_dir / "site-import-replacement-journal").glob("*.json")
    )


def test_full_migration_replace_preserves_commit_when_register_raises_after_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("source-site", "源局点")
    source_marker = source_paths.site_files_dir("source-site") / "new.txt"
    source_marker.parent.mkdir(parents=True, exist_ok=True)
    source_marker.write_text("new", encoding="utf-8")
    package = tmp_path / "source.ncsite"
    SitePackageService(source_paths, source_sites).export_site("source-site", package)

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)
    target_sites.create_site("target-site", "原局点")
    old_marker = target_paths.site_files_dir("target-site") / "old.txt"
    old_marker.parent.mkdir(parents=True, exist_ok=True)
    old_marker.write_text("old", encoding="utf-8")
    original_register = target_sites.registry.register

    def persist_then_fail(record: SiteRecord) -> None:
        original_register(record)
        raise RuntimeError("simulated crash after Registry persistence")

    monkeypatch.setattr(target_sites.registry, "register", persist_then_fail)
    result = SitePackageService(target_paths, target_sites).import_site(
        package,
        replace_site_id="target-site",
        display_name="替换后局点",
    )

    assert result["backup_created"] is True
    assert target_sites.get_site("target-site")["display_name"] == "替换后局点"
    assert (target_paths.site_files_dir("target-site") / "new.txt").is_file()
    assert not old_marker.exists()


def test_field_package_baseline_failure_rolls_back_files_and_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("line-one", "源局点")
    package = tmp_path / "field.ncsite"
    SitePackageService(source_paths, source_sites).export_site(
        "line-one", package, package_type="field_collection"
    )

    target_paths = _paths(tmp_path / "target")
    target_sites = SiteApplicationService(target_paths)

    def fail_baseline(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("simulated baseline failure")

    monkeypatch.setattr(
        "netconsole.services.site_sync.SiteSyncService.record_field_baseline",
        fail_baseline,
    )
    with pytest.raises(SiteStorageError) as failed:
        SitePackageService(target_paths, target_sites).import_site(
            package,
            site_id="line-one",
        )

    assert failed.value.code == "SITE_IMPORT_FAILED"
    assert target_sites.registry.raw_record("line-one") is None
    assert not target_paths.site_dir("line-one").exists()


@pytest.mark.parametrize("mode", ["structured-merge", "raw-failure", "assets-failure", "intent-sync-failure"])
def test_field_return_package_previews_and_applies_three_way_merge(
    tmp_path: Path, monkeypatch, mode: str,
) -> None:
    if mode in {"assets-failure", "intent-sync-failure"} and os.name != "posix":
        pytest.skip("differentiated file-phase journal is POSIX-only")
    source_paths = _paths(tmp_path / "source")
    source_sites = SiteApplicationService(source_paths)
    source_sites.create_site("line-one", "一号线")
    with sqlite3.connect(source_paths.site_db_path("line-one")) as connection:
        connection.execute(
            """
            INSERT INTO devices (
                device_uuid, name, primary_address, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                "device-1",
                "AP-0102",
                "192.0.2.10",
                "2026-07-24T08:00:00",
                "2026-07-24T08:00:00",
            ),
        )
        connection.commit()
    _set_device_station(
        source_paths.site_db_path("line-one"),
        "device-1",
        "东门口站",
        "2026-07-24T08:00:00",
    )
    with sqlite3.connect(source_paths.site_db_path("line-one")) as connection:
        connection.execute(
            "INSERT INTO rail_ap_engineering(ap_uuid,mileage,created_at,updated_at) VALUES (?,?,?,?)",
            ("ap-1", "K1", "2026-07-24", "2026-07-24"),
        )
    config_template = source_paths.config_center_root("line-one") / "templates.json"
    config_template.parent.mkdir(parents=True)
    config_template.write_text('{"template":"现场采集"}', encoding="utf-8")

    field_package = tmp_path / "line-one-field.ncsite"
    source_packages = SitePackageService(source_paths, source_sites)
    field_result = source_packages.export_site(
        "line-one",
        field_package,
        package_type="field_collection",
    )

    assert field_result["package_type"] == "field_collection"
    with zipfile.ZipFile(field_package) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["package_type"] == "field_collection"
        assert manifest["site_uuid"].startswith("site-")
        assert "site/db/tasks.db" not in archive.namelist()
        assert "site/files/config_center/templates.json" in archive.namelist()

    field_paths = _paths(tmp_path / "field")
    field_sites = SiteApplicationService(field_paths)
    field_packages = SitePackageService(field_paths, field_sites)
    imported = field_packages.import_site(field_package, site_id="line-one")
    assert imported["package_type"] == "field_collection"

    with sqlite3.connect(field_paths.site_db_path("line-one")) as connection:
        connection.execute(
            "UPDATE rail_device_engineering SET station_name = ?, updated_at = ? WHERE device_uuid = ?",
            ("东门口站至江厦桥东区间", "2026-07-24T10:00:00", "device-1"),
        )
        connection.commit()
    with sqlite3.connect(field_paths.site_db_path("line-one")) as connection:
        connection.execute("UPDATE rail_ap_engineering SET mileage='K2' WHERE ap_uuid='ap-1'")
    raw_file = (
        field_paths.site_dir("line-one")
        / "files"
        / "rail_transit"
        / "online_mr"
        / "MR-01"
        / "sessions"
        / "task-return-1"
        / "raw"
        / "mesh.log"
    )
    raw_file.parent.mkdir(parents=True)
    raw_file.write_text("mesh sample", encoding="utf-8")

    return_package = tmp_path / "line-one-return.ncresult"
    return_result = field_packages.export_site(
        "line-one",
        return_package,
        package_type="collection_return",
    )
    assert return_result["new_or_changed_files"] == 1

    _set_device_station(
        source_paths.site_db_path("line-one"),
        "device-1",
        "江厦桥东站",
        "2026-07-24T09:00:00",
    )

    preview = source_packages.inspect_package(
        return_package,
        target_site_id="line-one",
    )

    assert preview["package_type"] == "collection_return"
    assert preview["site_identity_match"] is True
    assert preview["new_files"] == 1
    assert preview["conflict_count"] >= 1
    station_conflict = next(
        item for item in preview["conflicts"] if item["field"] == "station_name"
    )
    assert station_conflict["base_value"] == "东门口站"
    assert station_conflict["local_value"] == "江厦桥东站"
    assert station_conflict["returned_value"] == "东门口站至江厦桥东区间"

    if mode != "structured-merge":
        from netconsole.services import site_sync
        from netconsole.services.site_sync import SiteSyncService

        host = source_paths.site_dir("line-one")
        imported = host / raw_file.relative_to(field_paths.site_dir("line-one"))
        devices, tasks = host / "db/devices.db", host / "db/tasks.db"
        metadata = host / "site_meta.json"
        metadata_before = metadata.read_bytes()
        external_metadata = json.loads(metadata_before)
        external_metadata["external_update"] = "retain"
        merge_files = SiteSyncService._merge_return_files

        external_connections = []

        def external_commit_then_fail(self, *args, **kwargs):
            merge_files(self, *args, **kwargs)
            assert imported.read_bytes() == raw_file.read_bytes()
            for path in (devices, tasks):
                connection = sqlite3.connect(path)
                external_connections.append(connection)
                assert connection.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
                connection.execute("PRAGMA wal_autocheckpoint=0")
                connection.execute("CREATE TABLE sync_test_external_commit (value TEXT)")
                connection.execute("INSERT INTO sync_test_external_commit VALUES ('retained')")
                connection.commit()
            if mode != "raw-failure":
                metadata.write_text(json.dumps(external_metadata), encoding="utf-8")
            if mode != "intent-sync-failure":
                raise RuntimeError("synthetic failure after raw publication")

        monkeypatch.setattr(SiteSyncService, "_merge_return_files", external_commit_then_fail)
        if mode == "intent-sync-failure":
            fsync = os.fsync
            journal_dir = source_packages.staging_lifecycle.sync_import_journal_dir

            def fail_after_intent_replace(fd):
                if stat.S_ISDIR(os.fstat(fd).st_mode) and any(
                    json.loads(journal.read_bytes())["state"] == "APPLYING"
                    for journal in journal_dir.glob("*.json")
                ):
                    raise OSError("synthetic directory sync failure after intent replacement")
                return fsync(fd)

            monkeypatch.setattr(os, "fsync", fail_after_intent_replace)
            monkeypatch.setattr(site_sync, "_apply_database_plan", lambda *args: pytest.fail("database entered without durable intent"))
        try:
            with pytest.raises((RuntimeError, OSError), match="synthetic (failure|directory sync failure)"):
                source_packages.import_site(
                    return_package, site_id="line-one", raw_only=mode == "raw-failure",
                    conflict_resolutions=[{"conflict_id": item["conflict_id"], "choice": "returned"} for item in preview["conflicts"]],
                )
            for path in (devices, tasks):
                assert path.with_name(path.name + "-wal").exists()
                assert path.with_name(path.name + "-shm").exists()
                with sqlite3.connect(path) as connection:
                    assert connection.execute("SELECT value FROM sync_test_external_commit").fetchone() == ("retained",)
        finally:
            for connection in external_connections:
                connection.close()
        assert not imported.exists()
        if mode == "raw-failure":
            assert metadata.read_bytes() == metadata_before
        else:
            assert json.loads(metadata.read_bytes()) == external_metadata
        assert not list(source_paths.site_backups_dir("line-one").glob("sync-import-*"))
        assert not list((host / "sync/imports").glob("*.json"))
        return

    with pytest.raises(SiteStorageError) as unresolved:
        source_packages.import_site(return_package, site_id="line-one")
    assert unresolved.value.code == "SITE_IMPORT_CONFLICT"

    resolutions = [
        {"conflict_id": item["conflict_id"], "choice": "returned"}
        for item in preview["conflicts"]
    ]
    merged = source_packages.import_site(
        return_package,
        site_id="line-one",
        conflict_resolutions=resolutions,
    )

    assert merged["backup_created"] is True
    assert merged["new_files"] == 1
    assert raw_file.relative_to(field_paths.site_dir("line-one")).as_posix()
    imported_raw = source_paths.site_dir("line-one") / raw_file.relative_to(
        field_paths.site_dir("line-one")
    )
    assert imported_raw.read_text(encoding="utf-8") == "mesh sample"
    with sqlite3.connect(source_paths.site_db_path("line-one")) as connection:
        row = connection.execute(
            "SELECT station_name FROM rail_device_engineering WHERE device_uuid = ?",
            ("device-1",),
        ).fetchone()
        assert connection.execute(
            "SELECT mileage FROM rail_ap_engineering WHERE ap_uuid='ap-1'"
        ).fetchone() == ("K2",)
        assert connection.execute(
            "SELECT json_extract(payload_json,'$.mileage'),json_extract(response_json,'$.mileage') "
            "FROM rail_infra_relation_audit WHERE operation='rail_ap_engineering_sync'"
        ).fetchall() == [("K1", "K2")]
    assert row == ("东门口站至江厦桥东区间",)
    assert next(
        source_paths.site_backups_dir("line-one").glob("sync-import-*")
    ).is_dir()
    metadata_before_replay = json.loads(
        (source_paths.site_dir("line-one") / "site_meta.json").read_text(
            encoding="utf-8"
        )
    )
    backups_before_replay = sorted(
        source_paths.site_backups_dir("line-one").glob("sync-import-*")
    )

    repeated = source_packages.import_site(
        return_package,
        site_id="line-one",
        conflict_resolutions=resolutions,
    )

    assert repeated["idempotent_replay"] is True
    assert repeated["backup_created"] is False
    assert repeated["import_id"] == merged["import_id"]
    assert json.loads(
        (source_paths.site_dir("line-one") / "site_meta.json").read_text(
            encoding="utf-8"
        )
    )["revision"] == metadata_before_replay["revision"]
    assert sorted(source_paths.site_backups_dir("line-one").glob("sync-import-*")) == backups_before_replay


def test_legacy_site_requires_audit_before_exporting_field_collection_package(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    legacy_name = "宁波地铁1号线"
    paths.ensure_site_dirs(legacy_name)
    Database(paths.site_db_path(legacy_name)).initialize()
    sites = SiteApplicationService(paths)
    legacy = next(
        item for item in sites.list_sites() if item["display_name"] == legacy_name
    )

    with pytest.raises(SiteStorageError) as error:
        SitePackageService(paths, sites).export_site(
            str(legacy["site_id"]),
            tmp_path / "legacy.ncsite",
            package_type="field_collection",
        )

    assert error.value.code == "SITE_SYNC_AUDIT_REQUIRED"


def test_first_run_rollback_preserves_later_cooperating_pointer_writer(tmp_path, monkeypatch):
    import time
    from netconsole.services import site_storage

    paths = _paths(tmp_path)
    service = SiteApplicationService(paths)
    ready = tmp_path / "pointer-child-ready"
    acquired = tmp_path / "pointer-child-acquired"
    child_code = """
import sys
from pathlib import Path
from netconsole.core.paths import PathResolver
from netconsole.services.site_manager import SiteManager
from netconsole.core.interprocess_lock import interprocess_file_lock
paths = PathResolver(app_root=Path(sys.argv[1]), data_root=Path(sys.argv[2]))
Path(sys.argv[3]).touch()
with interprocess_file_lock(paths.runtime_dir / "locks" / "site-pointer.lock"):
    Path(sys.argv[4]).touch()
    paths.site_dir("later").mkdir(parents=True)
    SiteManager(paths).set_current_site_reference("later", site_id="later")
"""
    original_log = site_storage.app_logger.log_info
    child = None
    observed_wait = False

    def fail_after_publication(code, *args, **kwargs):
        nonlocal child, observed_wait
        if code != "FIRST_RUN_INITIALIZED":
            return original_log(code, *args, **kwargs)
        assert service.manager.trackside_publication_scope()[:2] == ("demo", "demo")
        child = subprocess.Popen([
            sys.executable, "-c", child_code, str(paths.app_root), str(paths.data_root), str(ready), str(acquired),
        ])
        deadline = time.monotonic() + 15
        while not ready.exists():
            assert child.poll() is None
            assert time.monotonic() < deadline
            time.sleep(0.02)
        deadline = time.monotonic() + 2
        while not acquired.exists() and time.monotonic() < deadline:
            assert child.poll() is None
            time.sleep(0.02)
        observed_wait = not acquired.exists()
        raise OSError("synthetic failure after first-run publication")

    monkeypatch.setattr(site_storage.app_logger, "log_info", fail_after_publication)
    try:
        with pytest.raises(SiteStorageError) as failed:
            service.initialize_first_run_site(site_id="demo")
        assert failed.value.code == "FIRST_RUN_INITIALIZATION_FAILED"
        assert child is not None and child.wait(timeout=15) == 0
        assert acquired.is_file()
        assert observed_wait, "a competing pointer writer entered before first-run rollback"
        assert service.manager.trackside_publication_scope()[:2] == ("later", "later")
        assert not paths.site_dir("demo").exists()
        assert not service.registry.path.exists()
    finally:
        if child is not None and child.poll() is None:
            child.terminate()
            child.wait(timeout=10)
