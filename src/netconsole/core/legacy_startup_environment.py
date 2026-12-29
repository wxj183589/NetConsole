"""Storage admission and metadata recovery for the legacy source runtime."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import uuid
from dataclasses import asdict
from pathlib import Path

from netconsole.core.legacy_device_schema_version import CURRENT_SCHEMA_VERSION
from netconsole.core.runtime_environment import (
    RUNTIME_MODE_FILE_NAME,
    data_environment,
    runtime_mode,
    validate_data_root,
    write_data_environment,
)
from netconsole.core.runtime_mode import DataEnvironmentInfo, DataEnvironmentMode, RuntimeMode


def prepare_startup_environment(data_root: Path) -> DataEnvironmentInfo:
    """Validate or recover startup metadata for an explicitly configured root.

    Source Electron/PyCharm runs may point at a root created before the
    runtime marker contract.  When the process explicitly selected
    ``desktop-development`` and supplied ``NETCONSOLE_DATA_ROOT``, missing
    metadata can be reconstructed after checking the root contents and every
    existing site database.  Production and packaged roots remain fail closed;
    this helper never selects a different root and never creates a site.
    """

    root = validate_data_root(Path(data_root), mode=runtime_mode())
    if runtime_mode() is RuntimeMode.TEST:
        return DataEnvironmentInfo(DataEnvironmentMode.TEST)
    marker = root / RUNTIME_MODE_FILE_NAME
    manifest = root / "config" / "storage-manifest.json"
    if marker.is_file() or manifest.is_file():
        return data_environment(root)
    if _portable_runtime_is_explicitly_selected():
        _recover_portable_metadata(root)
        return data_environment(root)
    if not _source_development_root_is_explicitly_selected():
        return data_environment(root)
    _recover_source_development_metadata(root)
    return data_environment(root)


def _source_development_root_is_explicitly_selected() -> bool:
    return (
        str(os.environ.get("NETCONSOLE_RUNTIME_MODE") or "").strip().casefold()
        == "desktop-development"
        and bool(str(os.environ.get("NETCONSOLE_DATA_ROOT") or "").strip())
    )


def _portable_runtime_is_explicitly_selected() -> bool:
    return (
        str(os.environ.get('NETCONSOLE_PORTABLE_MODE') or '').strip() == '1'
        and bool(str(os.environ.get('NETCONSOLE_PORTABLE_APP_ROOT') or '').strip())
    )


def _recover_portable_metadata(root: Path) -> None:
    """Initialize only a truly empty portable root; never guess over old data."""

    allowed_directories = {
        'agents',
        'backups',
        'config',
        'migrations',
        'runtime',
        'sites',
        'staging',
    }
    try:
        entries = tuple(root.iterdir()) if root.exists() else ()
    except OSError as exc:
        raise RuntimeError(f'便携版数据根无法读取，拒绝初始化：{root}') from exc
    for entry in entries:
        if entry.name not in allowed_directories or not entry.is_dir() or entry.is_symlink():
            raise RuntimeError(
                f'便携版数据根包含未识别内容，拒绝创建替代数据库：{entry.name}'
            )
        if entry.name in {'config', 'sites', 'agents', 'backups', 'migrations', 'staging'}:
            try:
                if any(entry.iterdir()):
                    raise RuntimeError(
                        f'便携版数据根已有业务内容，缺少可验证存储元数据：{entry.name}'
                    )
            except OSError as exc:
                raise RuntimeError(f'便携版数据根无法检查目录：{entry}') from exc
    write_data_environment(
        root,
        DataEnvironmentInfo(
            DataEnvironmentMode.PRODUCTION,
            created_from='portable-first-run',
            created_time='',
            readonly_warning=True,
        ),
    )
    from netconsole.core.paths import PathResolver
    from netconsole.core.storage_manifest import prepare_storage_manifest

    prepare_storage_manifest(PathResolver(data_root=root))


def _recover_source_development_metadata(root: Path) -> None:
    """Atomically restore only metadata for a verified source development root."""

    allowed_entries = {
        "agents",
        "backups",
        "config",
        "migrations",
        "runtime",
        "sites",
        "staging",
        ".trash",
    }
    try:
        entries = tuple(root.iterdir()) if root.exists() else ()
    except OSError as exc:
        raise RuntimeError(f"开发数据根无法读取，拒绝恢复启动元数据：{root}") from exc
    unknown = [entry.name for entry in entries if entry.name.casefold() not in allowed_entries]
    if unknown:
        raise RuntimeError(
            "开发数据根包含未识别内容，拒绝猜测数据环境：" + ", ".join(sorted(unknown))
        )
    registered = _validate_existing_development_metadata(root)
    _validate_existing_development_sites(root, registered)
    root.mkdir(parents=True, exist_ok=True)
    marker = root / RUNTIME_MODE_FILE_NAME
    temporary = root / f".{RUNTIME_MODE_FILE_NAME}.{uuid.uuid4().hex}.tmp"
    payload = asdict(
        DataEnvironmentInfo(
            DataEnvironmentMode.DEVELOPMENT,
            created_from="source-development-startup-recovery",
            created_time="",
            readonly_warning=False,
        )
    )
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, marker)
    finally:
        temporary.unlink(missing_ok=True)

    # A source-development recovery must leave the same metadata contract as
    # a normal startup.  The manifest is created only after the existing
    # registry/sites have been validated above; it never discovers a site or
    # copies business data.  If this fails, startup remains fail-closed.
    from netconsole.core.paths import PathResolver
    from netconsole.core.storage_manifest import prepare_storage_manifest

    prepare_storage_manifest(PathResolver(data_root=root))


def _startup_metadata_path_is_link(metadata: os.stat_result) -> bool:
    return stat.S_ISLNK(metadata.st_mode) or bool(
        getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _validate_existing_development_sites(root: Path, registered: set[Path] | None) -> None:
    sites = root / "sites"
    try:
        sites_metadata = sites.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(sites_metadata.st_mode) or _startup_metadata_path_is_link(sites_metadata):
        raise RuntimeError("开发数据根 sites 目录不可安全读取")
    for site in sites.iterdir():
        metadata = site.lstat()
        if _startup_metadata_path_is_link(metadata):
            raise RuntimeError(f"开发数据根存在不可验证的局点项：{site.name}")
        if stat.S_ISREG(metadata.st_mode):
            continue
        if not stat.S_ISDIR(metadata.st_mode):
            raise RuntimeError(f"开发数据根存在不可验证的局点项：{site.name}")
        if registered is not None and site not in registered:
            continue
        db_dir = site / "db"
        database = db_dir / "devices.db"
        try:
            directory_metadata = db_dir.lstat()
            if _startup_metadata_path_is_link(directory_metadata):
                raise RuntimeError(f"既有局点数据库目录不可安全读取：{site.name}")
            database_metadata = database.lstat()
        except FileNotFoundError as exc:
            if registered is None:
                continue
            raise RuntimeError(f"既有局点缺少 devices.db，拒绝恢复元数据：{site.name}") from exc
        if (
            _startup_metadata_path_is_link(database_metadata)
            or not stat.S_ISREG(database_metadata.st_mode)
            or database_metadata.st_size == 0
        ):
            raise RuntimeError(f"既有局点 devices.db 不可安全读取：{site.name}")
        try:
            with sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True) as connection:
                result = connection.execute("PRAGMA quick_check").fetchone()
                schema = connection.execute(
                    "SELECT 1 FROM sqlite_master "
                    "WHERE type = 'table' AND name = 'schema_metadata'"
                ).fetchone()
                schema_version = connection.execute(
                    "SELECT value FROM schema_metadata WHERE key = 'schema_version'"
                ).fetchone() if schema is not None else None
        except sqlite3.Error as exc:
            raise RuntimeError(f"既有局点 schema/完整性无法验证：{site.name}") from exc
        if not result or str(result[0]).casefold() != "ok":
            raise RuntimeError(f"既有局点 schema/完整性检查失败：{site.name}")
        if schema is None or not schema_version or str(schema_version[0]) != CURRENT_SCHEMA_VERSION:
            raise RuntimeError(f"既有局点 schema 不兼容，拒绝恢复元数据：{site.name}")


def _validate_existing_development_metadata(root: Path) -> set[Path] | None:
    """Check existing JSON authorities without discovering or writing sites."""

    config = root / "config"
    if config.exists() and (config.is_symlink() or not config.is_dir()):
        raise RuntimeError("开发数据根 config 目录不可安全读取")
    if not config.is_dir():
        return None

    registry = config / "site_registry.json"
    registered: set[Path] | None = None
    if registry.exists():
        if registry.is_symlink() or not registry.is_file():
            raise RuntimeError("既有 SiteRegistry 路径不可安全读取")
        try:
            value = json.loads(registry.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError) as exc:
            raise RuntimeError("既有 SiteRegistry 无法读取或不是有效 JSON") from exc
        if not isinstance(value, dict) or not isinstance(value.get("sites"), list):
            raise RuntimeError("既有 SiteRegistry 结构无效，拒绝恢复元数据")
        seen_ids: set[str] = set()
        registered = set()
        sites_root = (root / "sites").resolve()
        for item in value["sites"]:
            if not isinstance(item, dict):
                raise RuntimeError("既有 SiteRegistry 包含无效记录")
            site_id = str(item.get("site_id") or "").strip()
            relative = Path(str(item.get("relative_path") or ""))
            if (
                not site_id
                or site_id.casefold() in seen_ids
                or relative.is_absolute()
                or len(relative.parts) != 2
                or relative.parts[0].casefold() != "sites"
                or any(part in {"", ".", ".."} for part in relative.parts)
            ):
                raise RuntimeError("既有 SiteRegistry 包含越界或重复局点记录")
            site_path = root / relative
            if not site_path.is_dir() or _startup_metadata_path_is_link(site_path.lstat()):
                raise RuntimeError(f"既有 SiteRegistry 局点目录不可验证：{site_id}")
            candidate = site_path.resolve()
            if candidate.parent != sites_root or candidate in registered:
                raise RuntimeError("既有 SiteRegistry 包含越界或重复局点记录")
            seen_ids.add(site_id.casefold())
            registered.add(candidate)

    for application in (config / "application.json", config / "app.json"):
        if not application.exists():
            continue
        if application.is_symlink() or not application.is_file():
            raise RuntimeError(f"既有应用配置路径不可安全读取：{application.name}")
        try:
            value = json.loads(application.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError) as exc:
            raise RuntimeError(f"既有应用配置无效：{application.name}") from exc
        if not isinstance(value, dict):
            raise RuntimeError(f"既有应用配置结构无效：{application.name}")
    return registered
