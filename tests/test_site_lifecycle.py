from __future__ import annotations

import json
import hashlib
from pathlib import Path

import pytest

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.services.site_manager import SiteManager
from netconsole.core.runtime_environment import write_data_environment
from netconsole.core.runtime_mode import DataEnvironmentInfo, DataEnvironmentMode
from netconsole.services import site_lifecycle as site_lifecycle_module
from netconsole.services.site_lifecycle import DEMO_MAX_BYTES, DEMO_SEED_VERSION, DemoSiteSeedService, SiteAuditService, SiteCleanupApplicationService
from netconsole.services.site_storage import SiteApplicationService, SiteRecord, SiteRegistryRepository, SiteStorageError


def _paths(tmp_path: Path) -> PathResolver:
    return PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data-root")


def test_demo_move_retries_a_transient_windows_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    (source / "devices.db").write_bytes(b"fixture")
    real_move = site_lifecycle_module.os.rename
    calls = 0

    def flaky_move(source_path, target_path):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise PermissionError(32, "The process cannot access the file")
        return real_move(source_path, target_path)

    monkeypatch.setattr(site_lifecycle_module.os, "rename", flaky_move)
    site_lifecycle_module._move_with_windows_lock_retry(source, target)

    assert calls == 2
    assert (target / "devices.db").read_bytes() == b"fixture"


def test_demo_seed_is_managed_small_and_idempotent(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    first = DemoSiteSeedService(paths).seed()
    second = DemoSiteSeedService(paths).seed()
    metadata = json.loads((paths.site_dir("demo") / "site_meta.json").read_text(encoding="utf-8"))
    audit = SiteAuditService(paths).audit_all(site_id="demo")

    assert first["status"] == "created"
    assert second["status"] == "already_current"
    assert metadata["managed_demo"] is True
    assert metadata["seed_version"] == DEMO_SEED_VERSION
    assert first["size_bytes"] < DEMO_MAX_BYTES
    assert audit["sites"][0]["classification"] == "managed_demo"
    assert audit["sites"][0]["task_count"] == 0


def test_demo_seed_uses_current_schema_without_legacy_credentials(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    DemoSiteSeedService(paths).seed()

    with Database(paths.site_db_path("demo")).connect() as connection:
        rows = connection.execute("SELECT name, device_type, snmp_v1_enabled, snmp_v2c_enabled, ssh_password, telnet_password FROM devices ORDER BY name").fetchall()

    assert [str(row["name"]) for row in rows] == ["AC", "SW01", "SW02", "列车01-MR-CT", "列车01-MR-CW"]
    assert [str(row["device_type"]) for row in rows[-2:]] == ["MR", "MR"]
    assert all(int(row["snmp_v1_enabled"] or 0) == 0 and int(row["snmp_v2c_enabled"] or 0) == 0 for row in rows)
    assert all(not row["ssh_password"] and not row["telnet_password"] for row in rows)


def test_demo_rebuild_allows_production_marker_after_site_switch(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    write_data_environment(
        paths.data_root,
        DataEnvironmentInfo(DataEnvironmentMode.PRODUCTION, readonly_warning=True),
    )
    DemoSiteSeedService(paths).seed()
    SiteManager(paths).create_site("line-a", display_name="一号线")

    audited = SiteAuditService(paths).audit_all(site_id="demo")["sites"][0]
    assert audited["safe_to_replace"] is True, audited

    rebuilt = DemoSiteSeedService(paths).seed(replace=True)

    assert rebuilt["status"] == "rebuilt"
    assert paths.site_dir("demo").is_dir()


def test_demo_rebuild_failure_restores_old_demo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = _paths(tmp_path)
    DemoSiteSeedService(paths).seed()
    database = paths.site_db_path("demo")
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    audited = SiteAuditService(paths).audit_all(site_id="demo")["sites"][0]
    assert audited["safe_to_replace"] is True, audited

    def fail_register(*args, **kwargs):
        raise SiteStorageError("SITE_REGISTRY_CONFLICT", "测试注册失败")

    monkeypatch.setattr(SiteRegistryRepository, "register", fail_register)
    with pytest.raises(SiteStorageError, match="重建失败"):
        DemoSiteSeedService(paths).seed(replace=True, allow_user_data=True)

    assert database.is_file()
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before
    rollback_files = list((paths.archive_dir / "demo-recycle").glob("*/rollback.json"))
    assert rollback_files


def test_audit_classifies_legacy_empty_shell_and_demo_data(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    manager = SiteManager(paths)
    manager.ensure_demo_site()
    manager.create_site("line-a", display_name="一号线")
    target = paths.ensure_site_dirs("宁波地铁10号线")
    SiteRegistryRepository(paths).register(SiteRecord("legacy-784dcd2b63e3", "宁波地铁10号线", target))
    Database(target / "db" / "devices.db").initialize()
    shell = paths.ensure_site_dirs("legacy-784dcd2b63e3")
    Database(shell / "db" / "devices.db").initialize()
    manager.switch_site("line-a")

    report = SiteAuditService(paths).audit_all()
    by_name = {item["site_id"]: item for item in report["sites"]}

    assert by_name["demo"]["classification"] == "legacy_demo"
    shell_item = next(item for item in report["sites"] if item["physical_path"].endswith("legacy-784dcd2b63e3"))
    assert shell_item["classification"] == "empty_shell"
    assert shell_item["can_delete"] is True
    assert shell_item["unique_business_data"] is False
    assert shell_item["duplicate_candidates"] == ["legacy-784dcd2b63e3"]


def test_audit_external_output_does_not_persist_inside_data_root(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    DemoSiteSeedService(paths).seed()
    output = tmp_path / "diagnostics" / "site-audit.json"

    report = SiteAuditService(paths).audit_all(site_id="demo", output=output)

    assert output.is_file()
    assert report["manifest_path"] == str(output.resolve())
    assert not (paths.migrations_dir / "site-audits").exists()


def test_cleanup_moves_empty_shell_and_updates_registry(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    manager = SiteManager(paths)
    manager.create_site("line-a", display_name="一号线")
    target = paths.ensure_site_dirs("宁波地铁10号线")
    SiteRegistryRepository(paths).register(SiteRecord("legacy-784dcd2b63e3", "宁波地铁10号线", target))
    Database(target / "db" / "devices.db").initialize()
    shell = paths.ensure_site_dirs("legacy-784dcd2b63e3")
    Database(shell / "db" / "devices.db").initialize()
    SiteRegistryRepository(paths).register(
        SiteRecord("legacy-d6f5fe256cadb4e1", "Legacy shell", shell)
    )
    manager.switch_site("line-a")
    sites = SiteApplicationService(paths)
    sites.list_sites()
    SiteAuditService(paths).audit_all()

    cleanup = SiteCleanupApplicationService(paths)
    plan = cleanup.prepare_cleanup("legacy-d6f5fe256cadb4e1")
    result = cleanup.apply_cleanup(str(plan["cleanup_token"]))

    assert result["recoverable"] is True
    assert not shell.exists()
    assert not any(item["site_id"] == "legacy-d6f5fe256cadb4e1" for item in sites.list_sites())
    assert (paths.data_root / str(result["recycle_path"])).parent.joinpath("tombstone.json").is_file()

    restored = cleanup.restore_cleanup(str(plan["cleanup_token"]))
    assert restored["restored"] is True
    assert shell.is_dir()
    assert any(item["site_id"] == "legacy-d6f5fe256cadb4e1" for item in sites.list_sites())


@pytest.mark.parametrize("rollback_case", ["own-publication", "later-activation", "source-occupied"])
def test_cleanup_worker_rollback_only_undoes_its_own_pointer_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rollback_case: str,
) -> None:
    import subprocess
    import sys

    from netconsole.services.job_center.job_context import JobContext
    from netconsole.services.job_center.job_registry import get_handler

    paths = _paths(tmp_path)
    assert paths.data_environment.mode is DataEnvironmentMode.TEST
    manager = SiteManager(paths)
    manager.create_site("line-a", display_name="一号线")
    manager.create_site("line-b", display_name="二号线")
    registry = SiteRegistryRepository(paths)
    shell_id = "legacy-d6f5fe256cadb4e1"
    shell = paths.ensure_site_dirs(shell_id)
    Database(paths.site_db_path(shell_id)).initialize()
    registry.register(SiteRecord(shell_id, "Legacy shell", shell))
    manager.set_current_site_reference(shell_id, site_id=shell_id)
    manager.set_current_site_reference("line-a", site_id="line-a")
    before = paths.app_config_path.read_bytes()
    previous_scope = manager.trackside_publication_scope()
    assert shell_id in json.loads(before)["recent_sites"]

    SiteAuditService(paths).audit_all()
    clean = SiteCleanupApplicationService(paths)
    plan = clean.prepare_cleanup(shell_id)
    assert plan["can_delete"], plan["blocking_reasons"]
    token = str(plan["cleanup_token"])
    original_copy = site_lifecycle_module.shutil.copy2
    latest = None

    def fail_late(source, destination, *args, **kwargs):
        nonlocal latest
        if Path(destination).name != "cleanup-manifest.json":
            return original_copy(source, destination, *args, **kwargs)
        assert shell_id not in json.loads(paths.app_config_path.read_bytes())["recent_sites"]
        assert manager.trackside_publication_scope() == previous_scope
        if rollback_case == "later-activation":
            command = (
                "import sys; from pathlib import Path; "
                "from netconsole.core.paths import PathResolver; "
                "from netconsole.services.site_manager import SiteManager; "
                "p = PathResolver(app_root=Path(sys.argv[1]), data_root=Path(sys.argv[2])); "
                "SiteManager(p).set_current_site_reference('line-b', site_id='line-b')"
            )
            subprocess.run([sys.executable, "-c", command, str(paths.app_root), str(paths.data_root)],
                           check=True, capture_output=True, timeout=30)
            latest = paths.app_config_path.read_bytes()
            after = manager.trackside_publication_scope()
            assert after[:2] == ("line-b", "line-b") and after[2] != previous_scope[2]
        if rollback_case == "source-occupied":
            shell.mkdir()
            (shell / "independent.txt").write_bytes(b"other operation owns this directory")
        raise OSError("controlled TEST failure after recent-sites publication")

    monkeypatch.setattr(site_lifecycle_module.shutil, "copy2", fail_late)
    with pytest.raises(SiteStorageError) as caught:
        get_handler("site_cleanup_apply")(JobContext(
            token, "site_cleanup_apply", {"cleanup_token": token}, None, None, paths,
        ))
    assert caught.value.code == "SITE_CLEANUP_FAILED"
    assert isinstance(caught.value.__cause__, OSError)
    assert str(caught.value.__cause__) == "controlled TEST failure after recent-sites publication"
    assert shell.is_dir() and registry.get(shell_id).root_path == shell
    recycle = paths.archive_dir / "site-recycle" / f"{shell_id}-{token}"
    transaction = json.loads((recycle / "transaction.json").read_text(encoding="utf-8"))
    assert (recycle / "app.json").read_bytes() == before
    assert (recycle / "registry.json").is_file()
    if rollback_case == "source-occupied":
        assert "回滚尚未确认" in str(caught.value)
        assert clean.load_plan(token)["status"] == "rollback_required"
        assert transaction["stage"] == "registry_updated" and (recycle / "site" / "db/devices.db").is_file()
        assert (shell / "independent.txt").read_bytes() == b"other operation owns this directory"
        return
    assert clean.load_plan(token)["status"] == "rolled_back"
    assert transaction["stage"] == "rolled_back" and not (recycle / "site").exists()
    assert (latest is not None) == (rollback_case == "later-activation")
    expected_config = latest if latest is not None else before
    assert paths.app_config_path.read_bytes() == expected_config
    # Enter the actual constructor's cold recovery: the handled failure's old
    # app.json evidence must not be replayed over a newer activation.
    SiteCleanupApplicationService(paths)
    assert paths.app_config_path.read_bytes() == expected_config


def test_cleanup_blocks_external_database_reference(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    manager = SiteManager(paths)
    manager.create_site("line-a", display_name="一号线")
    shell = paths.ensure_site_dirs("legacy-shell")
    Database(shell / "db" / "devices.db").initialize()
    SiteRegistryRepository(paths).register(SiteRecord("legacy-shell-id", "迁移空壳", shell))
    with Database(paths.site_db_path("line-a")).connect() as connection:
        connection.execute("CREATE TABLE site_reference (site_id TEXT NOT NULL)")
        connection.execute("INSERT INTO site_reference(site_id) VALUES (?)", ("legacy-shell-id",))
        connection.commit()
    manager.switch_site("line-a")
    SiteAuditService(paths).audit_all()

    plan = SiteCleanupApplicationService(paths).prepare_cleanup("legacy-shell-id")
    assert plan["can_delete"] is False
    assert "其他局点数据库仍有引用" in plan["blocking_reasons"]


def test_cleanup_blocks_unknown_file_in_empty_legacy_site(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    manager = SiteManager(paths)
    manager.create_site("line-a", display_name="一号线")
    shell = paths.ensure_site_dirs("legacy-shell")
    Database(shell / "db" / "devices.db").initialize()
    (shell / "unique-config.json").write_text('{"owner":"user"}', encoding="utf-8")
    SiteRegistryRepository(paths).register(SiteRecord("legacy-shell-id", "迁移空壳", shell))
    manager.switch_site("line-a")

    report = SiteAuditService(paths).audit_all(site_id="legacy-shell-id")["sites"][0]
    plan = SiteCleanupApplicationService(paths).prepare_cleanup("legacy-shell-id")

    assert report["unknown_file_count"] == 1
    assert plan["can_delete"] is False
    assert "存在业务数据或原始文件" in plan["blocking_reasons"]


def test_cleanup_rejects_current_site_and_business_data(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    manager = SiteManager(paths)
    manager.create_site("line-a", display_name="一号线")
    SiteAuditService(paths).audit_all()
    plan = SiteCleanupApplicationService(paths).prepare_cleanup("line-a")
    assert plan["can_delete"] is False
    assert "当前局点" in plan["blocking_reasons"]
