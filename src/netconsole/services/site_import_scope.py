"""Bind an admitted site-import job to its actual storage and lock authority."""

from __future__ import annotations

import stat
from pathlib import Path
from typing import Any, Mapping

from netconsole.core.paths import PathResolver
from netconsole.services.storage_production_authority import (
    StorageAuthorityError,
    resolve_storage_root_authority,
)


def _failure() -> StorageAuthorityError:
    return StorageAuthorityError("SITE_IMPORT_SCOPE_CONFLICT：导入目标数据根或锁目录已变化，请重新预检并提交。")


def _directory_identity(path: Path) -> list[int]:
    info = path.lstat()
    if (
        not path.is_absolute()
        or path.resolve(strict=True) != path
        or not stat.S_ISDIR(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & 0x400
        or not info.st_ino
    ):
        raise _failure()
    return [info.st_dev, info.st_ino]


def freeze_site_import_scope(paths: PathResolver) -> dict[str, Any]:
    """Only the application assembly (never the package) supplies these roots."""
    try:
        return {
            "version": 1,
            "app_root": str(paths.app_root),
            "data_root": str(paths.data_root),
            "runtime_root": str(paths.runtime_dir),
            "data_identity": _directory_identity(paths.data_root),
            "runtime_identity": _directory_identity(paths.runtime_dir),
            "lock_namespace_identity": _directory_identity(paths.locks_dir),
            "registry_namespace_identity": _directory_identity(paths.config_dir),
            "site_namespace_identity": _directory_identity(paths.sites_dir),
            "storage_authority": resolve_storage_root_authority(paths.data_root).identity,
        }
    except (OSError, ValueError, RuntimeError) as exc:
        raise _failure() from exc


def verify_site_import_scope(paths: PathResolver, pin: object) -> None:
    if type(pin) is not dict or freeze_site_import_scope(paths) != pin:
        raise _failure()


def site_import_worker_paths(params: Mapping[str, Any]) -> PathResolver:
    """Reject an unbound queued job before PathResolver can choose defaults."""
    app_root, data_root = params.get("app_root"), params.get("data_root")
    if not all(isinstance(value, str) and Path(value).is_absolute() for value in (app_root, data_root)):
        raise _failure()
    data = Path(data_root)
    try:
        _directory_identity(data)
        if "site_import_scope" not in params:
            # Direct legacy callers (including F01) supply both explicit roots.
            # Old HTTP jobs that supplied neither are not safe to resume.
            return PathResolver(app_root=Path(app_root), data_root=data)
        pin = params["site_import_scope"]
        if (
            type(pin) is not dict
            or pin.get("app_root") != app_root
            or pin.get("data_root") != data_root
            or not isinstance(pin.get("runtime_root"), str)
        ):
            raise _failure()
        runtime = Path(pin["runtime_root"])
        _directory_identity(runtime)
        paths = PathResolver(
            app_root=Path(app_root),
            data_root=data,
            # PathResolver only accepts an explicit runtime outside the data root.
            # A different inherited runtime for the implicit inside case will
            # fail comparison, not move the job to a different lock directory.
            runtime_root=None if runtime == data / "runtime" else runtime,
        )
        verify_site_import_scope(paths, pin)
        return paths
    except (OSError, ValueError, RuntimeError) as exc:
        raise _failure() from exc
