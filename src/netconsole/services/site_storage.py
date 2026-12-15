from __future__ import annotations

import gc
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import time
import uuid
import zipfile
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from xml.etree import ElementTree
from functools import wraps
from pathlib import Path
from threading import RLock
from typing import Callable, Iterator

from netconsole.core import app_logger
from netconsole.core.build_metadata import current_build_metadata
from netconsole.core.database import Database
from netconsole.core.device_credential_store import (
    DEVICE_SECRET_STORAGE_FIELDS,
    repair_device_credential_states,
    sanitize_device_credentials_for_package,
)
from netconsole.core.interprocess_lock import interprocess_file_lock
from netconsole.core.paths import PathResolver
from netconsole.services.lightweight_site_database import (
    MIGRATION_SCHEMA_VERSION,
    _has_sensitive_json,
)
from netconsole.core.data_root_configuration import (
    describe_data_root_location,
    recommended_data_root,
)
from netconsole.core.runtime_environment import persistent_storage
from netconsole.core.portable_credentials import decrypt_portable_data, encrypt_portable_data
from netconsole.services.site_manager import DEFAULT_SITE, SiteManager
from netconsole.services.terminal_settings import TERMINAL_DISPLAY_FIELDS
from netconsole.core.version import APP_VERSION
from netconsole.models.task_snapshot import TaskSnapshot
from netconsole.models.task_state import TaskState
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.services.ap_identity import ApIdentityQueryService
from netconsole.services.job_center.job_context import BackgroundTaskCancelled
from netconsole.services.job_center.task_result_rollout import (
    TaskResultRolloutService,
)
from netconsole.services.site_sync import (
    COLLECTION_RETURN,
    FIELD_COLLECTION,
    FULL_MIGRATION,
    LIGHTWEIGHT,
    PACKAGE_FORMAT,
    PACKAGE_FORMAT_VERSION,
    PACKAGE_TYPES,
    SANITIZED_SHARE,
    SiteSyncService,
    is_sqlite_database_path,
    package_profile_for_type,
)
from netconsole.services.site_package_staging import (
    LIGHTWEIGHT_ASSET_COMMIT,
    SitePackageStagingLifecycle,
    SitePackageStagingRecovery,
)
from netconsole.services.site_operation_authority import require_site_operation
from netconsole.services.storage_production_authority import StorageAuthorityError


class SiteStorageError(RuntimeError):
    """可安全返回给 Desktop API 的局点/数据存储错误。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, object] | None = None,
    ) -> None:
        self.code = code
        self.details = dict(details or {})
        super().__init__(message)


def _ephemeral_read_only_site_switch_enabled() -> bool:
    """Return whether the process was explicitly launched for read-only replay."""

    return (
        os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
        and os.environ.get("NETCONSOLE_SITE_DATA_MODE", "").strip().casefold()
        == "read_only"
        and os.environ.get("NETCONSOLE_COLLECTION_MODE", "").strip().casefold()
        == "disabled"
        and os.environ.get("NETCONSOLE_SITE_SWITCH_MODE", "").strip().casefold()
        == "ephemeral_read_only"
    )


@dataclass(frozen=True)
class SiteRecord:
    site_id: str
    display_name: str
    root_path: Path
    created_at: str = ""
    updated_at: str = ""
    remark: str = ""
    line_name: str | None = None
    project_type: str | None = None

    def to_public(self, *, include_path: bool = True) -> dict[str, object]:
        value: dict[str, object] = {
            "site_id": self.site_id,
            "display_name": self.display_name,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "remark": self.remark,
            "line_name": self.line_name,
            "project_type": self.project_type,
        }
        if include_path:
            value["path"] = str(self.root_path)
        return value


@dataclass(frozen=True)
class DataRootSnapshot:
    data_root: Path
    default_data_root: Path
    site_count: int
    active_site_id: str
    storage_mode: str
    data_root_kind: str
    persistent: bool
    disk: dict[str, object] | None = None
    recommended_data_root: Path | None = None

    def to_public(self) -> dict[str, object]:
        value = {
            "data_root": str(self.data_root) if self.persistent else "<temporary>",
            "default_data_root": str(self.default_data_root)
            if self.persistent
            else "<unavailable>",
            "site_count": self.site_count,
            "active_site_id": self.active_site_id,
            "storage_mode": self.storage_mode,
            "data_root_kind": self.data_root_kind,
            "persistent": self.persistent,
        }
        # Isolated test storage is deliberately a stable, redacted contract;
        # disk probing and installation suggestions belong only to persistent
        # desktop storage.
        if self.persistent:
            value.update(
                {
                    "disk": self.disk or {},
                    "recommended_data_root": str(self.recommended_data_root)
                    if self.recommended_data_root is not None
                    else "<unavailable>",
                }
            )
        return value


_REGISTRY_NAME = "site_registry.json"
_BOOTSTRAP_NAME = "bootstrap.json"
_INVALID_NAME_RE = re.compile(r'[<>:"/\\|?*]')
_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_SITE_ID_RE = re.compile(r"^[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?$")
_SENSITIVE_PARTS = {
    "token",
    "password",
    "passwd",
    "secret",
    "credentials",
    "bootstrap",
    "locks",
    "cache",
    "sync",
    "temp",
}
_MAX_PACKAGE_FILES = 50_000
_MAX_PACKAGE_BYTES = 20 * 1024 * 1024 * 1024
_MAX_SINGLE_FILE_BYTES = 4 * 1024 * 1024 * 1024
_LIGHTWEIGHT_COMPONENTS = (
    "device_management",
    "device_archive",
    "rail_transit_base_data",
    "organization",
    "trackside_ap_business",
    "ground_unattended",
)
_LIGHTWEIGHT_COMPONENT_PREFIXES = {
    "device_management": "device-management/",
    "device_archive": "device-archive/",
    "rail_transit_base_data": "rail-transit-base-data/",
    "organization": "organization/",
    "trackside_ap_business": "trackside-ap-business/",
    "ground_unattended": "ground-unattended/",
}
_LIGHTWEIGHT_COMPONENT_TABLES = {
    "device_management": ("devices", "device_groups"),
    "device_archive": (
        "device_facts",
        "device_interfaces",
        "device_optical_modules",
        "device_lldp_neighbors",
    ),
    "rail_transit_base_data": (
        "rail_infra_project",
        "rail_infra_node",
        "rail_infra_node_name",
        "rail_infra_node_layout",
    ),
    "organization": (
        "rail_infra_node_project",
        "rail_infra_device_project",
        "rail_infra_device_link",
        "rail_infra_device_section",
        "rail_infra_ac_service",
        "rail_infra_ap_assignment",
    ),
    "trackside_ap_business": (
        "ac_fit_ap_resources",
        "ac_fit_ap_optical",
        "ap_extension_points",
        "ap_optical_treatment",
        "ap_optical_treatment_events",
        "trackside_ap_optical_lifecycle",
        "rail_ap_design_project",
        "rail_ap_design_version",
        "rail_ap_design_point_identity",
        "rail_ap_design_point",
        "rail_ap_design_association",
    ),
}
_GROUND_CONFIG_TABLES = (
    "ground_unattended_profiles",
    "ground_unattended_heartbeat_config",
    "ground_unattended_ac_basic_controls",
    "ground_unattended_priority_trains",
    "ground_unattended_train_inventory",
    "ground_unattended_train_endpoints",
    "ground_unattended_train_policies",
)
_LIGHTWEIGHT_CREDENTIALS_PATH = "security/device-credentials.enc"
_LIGHTWEIGHT_FORBIDDEN_PARTS = {
    "logs",
    "history",
    "raw",
    "artifact",
    "artifacts",
    "backup",
    "backups",
    "cache",
    "runtime",
    "staging",
    "temp",
    "temporary",
    "credentials",
    "token",
}
_LIGHTWEIGHT_REQUIRED_FILES = (
    "site/site_meta.json",
    "site/db/devices.db",
)
_LIGHTWEIGHT_TABLE_PREFERENCES = "table-column-preferences.json"
_KNOWN_LAYOUT_PREFERENCE_KEYS = frozenset({
    "device-management.device-list",
    "device-detail.interfaces",
    "device-detail.optical-modules",
    "device-detail.lldp",
    "device-detail.task-records",
    "device-detail.related-businesses",
    "mesh-analysis.table.sessions:v2",
    "mesh-analysis.table.active-build-order:v2",
    "mesh-analysis.table.link-details:v2",
    "mesh-analysis.table.link-details:v3",
    "mesh-analysis.table.switch-events:v2",
    "mesh-analysis.table.switch-events:v3",
    "mesh-analysis.table.artifacts:v2",
    "mesh-analysis.table.sources:v2",
    "rail.trackside-ap-business.table.main",
    "rail.trackside-ap-business.table.scope-excluded",
    "rail.trackside-ap-business.table.unmatched-online",
})
_LOCKS: dict[str, RLock] = {}
_LOCKS_GUARD = RLock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _lightweight_credential_entropy(package_id: str) -> bytes:
    return f"netconsole-site-package:{package_id}:device-credentials:v1".encode(
        "utf-8"
    )


def _stage_lightweight_credentials(
    source_database: Path, root: Path, *, package_id: str, password: str
) -> dict[str, object]:
    """Store device secrets in a portable password-protected envelope."""

    try:
        with closing(sqlite3.connect(source_database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            columns = {
                str(row[1]) for row in connection.execute("PRAGMA table_info(devices)")
            }
            selected = [
                field for field in ("device_uuid", *DEVICE_SECRET_STORAGE_FIELDS)
                if field in columns
            ]
            devices: list[dict[str, object]] = []
            if "device_uuid" in selected:
                quoted_fields = ", ".join(f'"{field}"' for field in selected)
                for row in connection.execute(
                    f"SELECT {quoted_fields} FROM devices"
                ):
                    values = {
                        field: row[field]
                        for field in selected
                        if field != "device_uuid" and row[field] not in (None, "")
                    }
                    if values:
                        devices.append({"device_uuid": str(row["device_uuid"]), **values})
    except (OSError, sqlite3.Error) as exc:
        raise SiteStorageError(
            "SITE_EXPORT_CREDENTIALS_READ_FAILED", "设备凭据读取失败，轻量包未生成"
        ) from exc

    payload = json.dumps(
        {"schema_version": 1, "devices": devices},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    try:
        encrypted = encrypt_portable_data(
            payload, password, _lightweight_credential_entropy(package_id)
        )
    except (OSError, TypeError, ValueError) as exc:
        raise SiteStorageError(
            "SITE_EXPORT_CREDENTIAL_PASSWORD_INVALID",
            str(exc) or "包密码无效，轻量包未生成",
        ) from exc
    destination = root / _LIGHTWEIGHT_CREDENTIALS_PATH
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(encrypted)
    return {
        "path": _LIGHTWEIGHT_CREDENTIALS_PATH,
        "scheme": "password-aesgcm-scrypt-v1",
        "device_count": len(devices),
        "sha256": _sha256(destination),
        "size_bytes": destination.stat().st_size,
    }


def _json_safe_value(value: object) -> object:
    if isinstance(value, bytes):
        return value.hex()
    return value


def _stage_ground_unattended_config(
    source: Path, root: Path, *, site_id: str
) -> dict[str, object]:
    """Export only Ground configuration tables, never runs, history or raw."""

    database = source / "files" / "rail_transit" / "ground_unattended" / "index.sqlite"
    result: dict[str, object] = {
        "schema_version": 1,
        "site_id": site_id,
        "status": "not_configured",
        "tables": {},
    }
    if database.is_file():
        try:
            with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
                connection.row_factory = sqlite3.Row
                tables: dict[str, list[dict[str, object]]] = {}
                for table in _GROUND_CONFIG_TABLES:
                    exists = connection.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        (table,),
                    ).fetchone()
                    if not exists:
                        continue
                    rows = []
                    for row in connection.execute(f'SELECT * FROM "{table}"'):
                        values = {key: _json_safe_value(row[key]) for key in row.keys()}
                        for key, value in list(values.items()):
                            if key.endswith("_json") and value:
                                try:
                                    parsed = json.loads(str(value))
                                except json.JSONDecodeError:
                                    raise SiteStorageError(
                                        "SITE_EXPORT_GROUND_CONFIG_INVALID",
                                        "无人值守配置 JSON 无效",
                                    )
                                if _has_sensitive_json(parsed):
                                    raise SiteStorageError(
                                        "SITE_EXPORT_GROUND_CONFIG_INVALID",
                                        "无人值守配置包含未允许的凭据字段",
                                    )
                        rows.append(values)
                    tables[table] = rows
                result.update(status="included", tables=tables)
        except (OSError, sqlite3.Error) as exc:
            raise SiteStorageError(
                "SITE_EXPORT_GROUND_CONFIG_READ_FAILED", "无人值守配置读取失败"
            ) from exc
    destination = root / "ground-unattended" / "config.json"
    _atomic_json(destination, result)
    return {
        "path": "ground-unattended/config.json",
        "status": str(result["status"]),
        "table_count": len(result["tables"]),
        "record_count": sum(len(rows) for rows in result["tables"].values()),
        "sha256": _sha256(destination),
        "size_bytes": destination.stat().st_size,
    }


def _stage_lightweight_component_inventories(
    root: Path, *, ground_config: dict[str, object]
) -> dict[str, str]:
    database = root / "site" / "db" / "devices.db"
    paths: dict[str, str] = {}
    with closing(sqlite3.connect(database)) as connection:
        for component in _LIGHTWEIGHT_COMPONENTS:
            relative = (
                "ground-unattended/config.json"
                if component == "ground_unattended"
                else f"{_LIGHTWEIGHT_COMPONENT_PREFIXES[component]}component.json"
            )
            destination = root / relative
            if component == "ground_unattended":
                if not destination.is_file():
                    _atomic_json(destination, ground_config)
                paths[component] = relative
                continue
            else:
                tables: dict[str, dict[str, object]] = {}
                for table in _LIGHTWEIGHT_COMPONENT_TABLES[component]:
                    exists = connection.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        (table,),
                    ).fetchone()
                    if not exists:
                        continue
                    columns = [
                        str(row[1])
                        for row in connection.execute(f'PRAGMA table_info("{table}")')
                    ]
                    count = int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
                    tables[table] = {"record_count": count, "columns": columns}
                payload = {
                    "schema_version": 1,
                    "module": component,
                    "status": "included",
                    "source": "site/db/devices.db",
                    "tables": tables,
                }
            _atomic_json(destination, payload)
            paths[component] = relative
    return paths


def _restore_lightweight_credentials(
    database: Path, envelope: Path, *, package_id: str, password: str
) -> int:
    try:
        payload = decrypt_portable_data(
            envelope.read_bytes(), password, _lightweight_credential_entropy(package_id)
        )
        value = json.loads(payload.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise SiteStorageError(
            "SITE_IMPORT_CREDENTIALS_UNAVAILABLE", "包密码错误或设备凭据封装无法解封"
        ) from exc
    if not isinstance(value, dict) or value.get("schema_version") != 1 or not isinstance(value.get("devices"), list):
        raise SiteStorageError("SITE_IMPORT_CREDENTIALS_INVALID", "轻量包设备凭据封装格式无效")
    allowed = set(DEVICE_SECRET_STORAGE_FIELDS)
    with sqlite3.connect(database) as connection:
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(devices)")}
        device_ids = {
            str(row[0]) for row in connection.execute("SELECT device_uuid FROM devices")
        }
        restored = 0
        seen: set[str] = set()
        for item in value["devices"]:
            if not isinstance(item, dict):
                raise SiteStorageError("SITE_IMPORT_CREDENTIALS_INVALID", "设备凭据记录格式无效")
            device_uuid = str(item.get("device_uuid") or "")
            fields = set(item) - {"device_uuid"}
            if not device_uuid or device_uuid in seen or not fields <= allowed or not fields <= columns:
                raise SiteStorageError("SITE_IMPORT_CREDENTIALS_INVALID", "设备凭据记录身份或字段无效")
            if device_uuid not in device_ids:
                raise SiteStorageError("SITE_IMPORT_CREDENTIALS_INVALID", "设备凭据引用了不存在的设备")
            for field in fields:
                if item[field] is not None and not isinstance(item[field], str):
                    raise SiteStorageError("SITE_IMPORT_CREDENTIALS_INVALID", "设备凭据字段类型无效")
            assignments = ", ".join(f'"{field}"=?' for field in sorted(fields))
            connection.execute(
                f'UPDATE devices SET {assignments} WHERE device_uuid=?',
                [item[field] for field in sorted(fields)] + [device_uuid],
            )
            seen.add(device_uuid)
            restored += 1
        return restored


def _restore_ground_unattended_config(
    root: Path, config_path: Path, *, site_id: str, device_ids: set[str]
) -> None:
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SiteStorageError("SITE_IMPORT_GROUND_CONFIG_INVALID", "无人值守配置文件无效") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise SiteStorageError("SITE_IMPORT_GROUND_CONFIG_INVALID", "无人值守配置版本无效")
    if payload.get("status") != "included":
        return
    tables = payload.get("tables")
    if not isinstance(tables, dict) or set(tables) - set(_GROUND_CONFIG_TABLES):
        raise SiteStorageError("SITE_IMPORT_GROUND_CONFIG_INVALID", "无人值守配置包含未允许的数据表")
    database = root / "files" / "rail_transit" / "ground_unattended" / "index.sqlite"
    from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository

    GroundUnattendedRepository(database, site_id=site_id)
    with sqlite3.connect(database) as connection:
        for table, rows in tables.items():
            if not isinstance(rows, list):
                raise SiteStorageError("SITE_IMPORT_GROUND_CONFIG_INVALID", "无人值守配置记录格式无效")
            columns = {
                str(row[1]) for row in connection.execute(f'PRAGMA table_info("{table}")')
            }
            for item in rows:
                if not isinstance(item, dict) or not set(item) <= columns:
                    raise SiteStorageError("SITE_IMPORT_GROUND_CONFIG_INVALID", "无人值守配置字段无效")
                if table == "ground_unattended_ac_basic_controls" and str(item.get("device_uuid") or "") not in device_ids:
                    raise SiteStorageError("SITE_IMPORT_GROUND_CONFIG_INVALID", "无人值守配置引用了不存在的设备")
                values = dict(item)
                if "site_id" in columns:
                    values["site_id"] = site_id
                fields = sorted(values)
                quoted = ", ".join(f'"{field}"' for field in fields)
                placeholders = ", ".join("?" for _ in fields)
                connection.execute(
                    f'INSERT OR REPLACE INTO "{table}" ({quoted}) VALUES ({placeholders})',
                    [values[field] for field in fields],
                )


def _lightweight_should_cancel(
    check_cancel: Callable[[], None] | None,
) -> Callable[[], bool] | None:
    if check_cancel is None:
        return None

    def callback() -> bool:
        result = check_cancel()
        return bool(result)

    return callback


def _normalize_table_preferences(value: object) -> dict[str, object]:
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 64:
        raise SiteStorageError("SITE_EXPORT_PREFERENCES_INVALID", "列设置数量超出限制")
    normalized: dict[str, object] = {}
    for raw_key, preference in value.items():
        key = str(raw_key)
        if not (
            key in _KNOWN_LAYOUT_PREFERENCE_KEYS
            or key.startswith("netconsole.table-preferences.v2:")
        ):
            raise SiteStorageError("SITE_EXPORT_PREFERENCES_INVALID", "包含未识别的列设置键")
        if len(key) > 512:
            raise SiteStorageError("SITE_EXPORT_PREFERENCES_INVALID", "列设置键过长")
        normalized[key] = preference
    try:
        encoded = json.dumps(normalized, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise SiteStorageError("SITE_EXPORT_PREFERENCES_INVALID", "列设置不是有效 JSON") from exc
    if len(encoded) > 256 * 1024:
        raise SiteStorageError("SITE_EXPORT_PREFERENCES_INVALID", "列设置超过大小限制")
    return normalized


def _portable_table_preferences(value: object) -> dict[str, object]:
    layouts = _normalize_table_preferences(value)
    portable = {}
    for key, layout in layouts.items():
        if not isinstance(layout, dict):
            continue
        def identifier(value: object) -> bool:
            return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", value) is not None

        clean: dict[str, object] = {}
        if layout.get("version") == 1:
            clean["version"] = 1
        if isinstance(layout.get("order"), list):
            clean["order"] = [column for column in layout["order"] if identifier(column)]
        if isinstance(layout.get("columns"), list):
            clean["columns"] = [
                {
                    key: value for key, value in column.items()
                    if key == "key"
                    or key == "visible" and type(value) is bool
                    or key == "width" and type(value) is int and 0 < value <= 10000
                    or key == "fixed" and (value is False or value in ("left", "right"))
                }
                for column in layout["columns"]
                if isinstance(column, dict) and identifier(column.get("key"))
            ]
        portable[key] = clean
    return portable


def _atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _atomic_bytes(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("wb") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _relative_inside(root: Path, child: Path) -> bool:
    try:
        child.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _is_reparse_or_symlink(path: Path) -> bool:
    if path.is_symlink():
        return True
    try:
        attributes = os.lstat(path).st_file_attributes
    except (AttributeError, FileNotFoundError, OSError):
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _has_reparse_ancestor(path: Path, *, stop: Path) -> bool:
    current = path
    stop_resolved = stop.resolve()
    while True:
        if _is_reparse_or_symlink(current):
            return True
        if current == stop_resolved:
            return False
        if current.parent == current:
            return False
        current = current.parent


def _remove_owned_first_run_site(
    site_root: Path,
    *,
    sites_dir: Path,
    ownership_marker: Path,
    ownership_token: str,
) -> None:
    """Remove only a site directory proven to be created by this attempt.

    First-run initialization is allowed to create ``sites/demo`` directly for
    compatibility with the existing SiteManager API.  The marker is created
    before that call and is required before cleanup; an existing site directory
    or a reparse-point path is never removed by this rollback path.
    """

    if not site_root.exists():
        return
    if (
        site_root.parent.resolve() != sites_dir.resolve()
        or site_root.name != DEFAULT_SITE
        or ownership_marker.parent != site_root
        or not ownership_marker.is_file()
    ):
        raise OSError("首次初始化局点缺少可验证的归属标记")
    if _has_reparse_ancestor(site_root, stop=sites_dir):
        raise OSError("首次初始化局点路径包含 Reparse Point")
    for entry in site_root.rglob("*"):
        if _is_reparse_or_symlink(entry):
            raise OSError("首次初始化局点内容包含 Reparse Point")
    if ownership_marker.read_text(encoding="utf-8") != ownership_token:
        raise OSError("首次初始化局点归属标记不匹配")
    shutil.rmtree(site_root)
    if site_root.exists():
        raise OSError("首次初始化局点目录清理后仍存在")


def validate_site_id(value: str) -> str:
    site_id = str(value or "").strip().casefold()
    if not _SITE_ID_RE.fullmatch(site_id) or site_id in {".", ".."}:
        raise SiteStorageError(
            "SITE_ID_INVALID", "局点标识只能包含小写字母、数字、短横线和下划线"
        )
    return site_id


def validate_display_name(value: str) -> str:
    raw = str(value or "")
    if raw != raw.strip() or raw.endswith((".", " ")):
        raise SiteStorageError("SITE_NAME_INVALID", "局点名称不能以空格或点结尾")
    name = raw.strip()
    if (
        not name
        or name in {".", ".."}
        or _INVALID_NAME_RE.search(name)
        or any(ord(c) < 32 for c in name)
    ):
        raise SiteStorageError("SITE_NAME_INVALID", "局点名称包含 Windows 不允许的字符")
    if name.split(".", 1)[0].upper() in _RESERVED_NAMES:
        raise SiteStorageError("SITE_NAME_INVALID", "局点名称不能使用 Windows 保留名称")
    if len(name) > 128:
        raise SiteStorageError("SITE_NAME_INVALID", "局点名称不能超过 128 个字符")
    return name


def normalize_site_display_name(value: str) -> str:
    name = validate_display_name(str(value or "").strip())
    if len(name) > 64:
        raise SiteStorageError("SITE_NAME_INVALID", "局点名称不能超过 64 个字符")
    return name


def normalize_optional_site_info(
    value: object,
    *,
    field_name: str,
    max_length: int = 128,
) -> str | None:
    normalized = str(value or "").strip()
    if any(ord(char) < 32 or ord(char) == 127 for char in normalized):
        raise SiteStorageError("SITE_INFO_INVALID", f"{field_name}不能包含控制字符")
    if len(normalized) > max_length:
        raise SiteStorageError(
            "SITE_INFO_INVALID", f"{field_name}不能超过 {max_length} 个字符"
        )
    return normalized or None


def _read_optional_site_info(value: object) -> str | None:
    normalized = str(value or "").strip()
    return normalized or None


def _lock_for(paths: PathResolver, name: str) -> RLock:
    key = f"{paths.data_root.resolve()}:{name}"
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, RLock())


@contextmanager
def storage_lock(paths: PathResolver, name: str) -> Iterator[None]:
    lock = _lock_for(paths, name)
    with lock:
        lock_dir = paths.runtime_dir / "locks"
        with interprocess_file_lock(lock_dir / f"{name}.lock"):
            yield


def _with_site_package_operation_lease(
    method: Callable[..., dict[str, object]],
) -> Callable[..., dict[str, object]]:
    @wraps(method)
    def wrapped(self, *args: object, **kwargs: object) -> dict[str, object]:
        with self.staging_lifecycle.operation_lease():
            return method(self, *args, **kwargs)

    return wrapped


class SiteRegistryRepository:
    """全局唯一的局点 Registry；历史目录会被惰性补录。"""

    def __init__(self, paths: PathResolver) -> None:
        self.paths = paths
        self.path = paths.config_dir / _REGISTRY_NAME

    def list(self, *, legacy_roots: set[Path] | None = None) -> list[SiteRecord]:
        registry_exists = self.path.exists() or self.path.is_symlink()
        raw = self._load()
        records: dict[str, SiteRecord] = {}
        manager = SiteManager(self.paths)
        for item in raw.get("sites", []):
            if not isinstance(item, dict):
                continue
            try:
                site_id = validate_site_id(str(item.get("site_id") or ""))
                root = self._resolve_root(
                    str(item.get("relative_path") or f"sites/{site_id}")
                )
                if root.is_dir():
                    metadata = manager.load_site_metadata(root.name)
                    records[site_id] = SiteRecord(
                        site_id=site_id,
                        display_name=validate_display_name(
                            str(item.get("display_name") or site_id)
                        ),
                        root_path=root,
                        created_at=str(item.get("created_at") or ""),
                        updated_at=str(item.get("updated_at") or ""),
                        remark=str(item.get("remark") or ""),
                        line_name=_read_optional_site_info(
                            item.get("line_name")
                            if "line_name" in item
                            else metadata.get("line_name")
                        ),
                        project_type=_read_optional_site_info(
                            item.get("project_type")
                            if "project_type" in item
                            else metadata.get("system_type")
                        ),
                    )
            except SiteStorageError:
                continue
        discovered = False
        self.paths.sites_dir.mkdir(parents=True, exist_ok=True)
        used_names = {item.display_name.casefold() for item in records.values()}
        candidates = () if registry_exists else self.paths.sites_dir.iterdir()
        for root in candidates:
            if (
                (legacy_roots is not None and root not in legacy_roots)
                or _is_reparse_or_symlink(root)
                or not root.is_dir()
                or root.name.startswith(".")
            ):
                continue
            resolved_root = root.resolve()
            if resolved_root.parent != self.paths.sites_dir.resolve():
                continue
            database = resolved_root / "db" / "devices.db"
            if _has_reparse_ancestor(database, stop=root) or not database.is_file():
                continue
            try:
                site_id = self._legacy_site_id(root.name, records)
                metadata = manager.load_site_metadata(root.name)
                display_name = self._legacy_display_name(
                    root.name, metadata, used_names
                )
            except SiteStorageError:
                continue
            if any(
                item.root_path.resolve() == resolved_root for item in records.values()
            ):
                continue
            records[site_id] = SiteRecord(
                site_id=site_id,
                display_name=display_name,
                root_path=resolved_root,
                created_at=str(metadata.get("created_at") or ""),
                updated_at=str(metadata.get("updated_at") or ""),
                remark=str(metadata.get("remark") or ""),
                line_name=_read_optional_site_info(metadata.get("line_name")),
                project_type=_read_optional_site_info(metadata.get("system_type")),
            )
            used_names.add(display_name.casefold())
            discovered = True
        if discovered and self._can_persist_discovery():
            now = _now()
            _atomic_json(
                self.path,
                {
                    "schema_version": 2,
                    "updated_at": now,
                    "sites": [self._serialize(item) for item in records.values()],
                },
            )
        return sorted(
            records.values(),
            key=lambda item: (
                item.site_id != DEFAULT_SITE,
                item.display_name.casefold(),
            ),
        )

    def refresh(self) -> list[SiteRecord]:
        """重新扫描 Registry 与受控局点目录，避免依赖进程级列表缓存。"""

        return self.list()

    def persisted_records(self) -> list[SiteRecord]:
        """严格读取已持久化的 Registry，不发现或写入历史目录。

        Production 启动必须使用这个只读边界。普通的 ``list`` API 为了兼容
        旧数据会惰性发现目录；启动阶段不能把未知目录静默变成业务权威。
        """

        if _has_reparse_ancestor(self.path, stop=self.paths.data_root):
            raise SiteStorageError(
                "SITE_REGISTRY_INVALID", "局点 Registry 路径不得经过符号链接或 Reparse Point"
            )
        if not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError) as exc:
            raise SiteStorageError(
                "SITE_REGISTRY_INVALID", "局点 Registry 无法读取或不是有效 JSON"
            ) from exc
        if not isinstance(raw, dict) or not isinstance(raw.get("sites"), list):
            raise SiteStorageError("SITE_REGISTRY_INVALID", "局点 Registry 结构无效")

        records: list[SiteRecord] = []
        seen_ids: set[str] = set()
        seen_roots: set[Path] = set()
        for item in raw["sites"]:
            if not isinstance(item, dict):
                raise SiteStorageError("SITE_REGISTRY_INVALID", "局点 Registry 包含无效记录")
            try:
                site_id = validate_site_id(str(item.get("site_id") or ""))
                display_name = validate_display_name(
                    str(item.get("display_name") or site_id)
                )
                root = self._resolve_persisted_root(
                    str(item.get("relative_path") or f"sites/{site_id}")
                )
            except SiteStorageError:
                raise
            if site_id in seen_ids or root in seen_roots:
                raise SiteStorageError("SITE_REGISTRY_INVALID", "局点 Registry 存在重复记录")
            seen_ids.add(site_id)
            seen_roots.add(root)
            records.append(
                SiteRecord(
                    site_id=site_id,
                    display_name=display_name,
                    root_path=root,
                    created_at=str(item.get("created_at") or ""),
                    updated_at=str(item.get("updated_at") or ""),
                    remark=str(item.get("remark") or ""),
                    line_name=_read_optional_site_info(item.get("line_name")),
                    project_type=_read_optional_site_info(item.get("project_type")),
                )
            )
        return sorted(
            records,
            key=lambda item: (item.site_id != DEFAULT_SITE, item.display_name.casefold()),
        )

    def revision(self) -> str:
        """返回当前 Registry 内容版本，供 API/Renderer 判断缓存是否过期。"""

        self.refresh()
        try:
            payload = self.path.read_bytes()
        except OSError:
            payload = b"{}"
        return hashlib.sha256(payload).hexdigest()

    def read_only_revision(self) -> str:
        """Return the Registry revision without discovery or persistence.

        The ordinary ``revision`` method intentionally refreshes legacy site
        discovery for the settings workflow.  A real-data playback process
        must not use that compatibility path because even a harmless-looking
        refresh may create or rewrite Registry state.
        """

        if _has_reparse_ancestor(self.path, stop=self.paths.data_root):
            raise SiteStorageError(
                "SITE_REGISTRY_INVALID",
                "局点 Registry 路径不得经过符号链接或 Reparse Point",
            )
        try:
            payload = self.path.read_bytes()
        except OSError as exc:
            raise SiteStorageError(
                "SITE_REGISTRY_INVALID", "局点 Registry 无法读取"
            ) from exc
        return hashlib.sha256(payload).hexdigest()

    def get(self, site_id: str) -> SiteRecord:
        wanted = validate_site_id(site_id)
        for record in self.list():
            if record.site_id == wanted:
                return record
        raise SiteStorageError("SITE_NOT_FOUND", "局点不存在")

    def get_by_directory_name(self, directory_name: str) -> SiteRecord:
        wanted = str(directory_name or "").strip().casefold()
        for record in self.list():
            if record.root_path.name.casefold() == wanted:
                return record
        raise SiteStorageError("SITE_NOT_FOUND", "局点不存在")

    def directory_name(self, site_id: str) -> str:
        return self.get(site_id).root_path.name

    def resolve_directory_name(self, site_ref: str) -> str:
        try:
            return self.directory_name(site_ref)
        except SiteStorageError:
            return self.get_by_directory_name(site_ref).root_path.name

    def register(self, record: SiteRecord) -> SiteRecord:
        site_id = validate_site_id(record.site_id)
        display_name = validate_display_name(record.display_name)
        records = {item.site_id: item for item in self.list()}
        if (
            site_id in records
            and records[site_id].root_path.resolve() != record.root_path.resolve()
        ):
            raise SiteStorageError("SITE_ALREADY_EXISTS", "局点标识已存在")
        for item in records.values():
            if (
                item.site_id != site_id
                and item.display_name.casefold() == display_name.casefold()
            ):
                raise SiteStorageError("SITE_ALREADY_EXISTS", "局点名称已存在")
        now = _now()
        value = SiteRecord(
            site_id,
            display_name,
            record.root_path.resolve(),
            record.created_at or now,
            now,
            record.remark,
            record.line_name,
            record.project_type,
        )
        records[site_id] = value
        _atomic_json(
            self.path,
            {
                "schema_version": 2,
                "updated_at": now,
                "sites": [self._serialize(item) for item in records.values()],
            },
        )
        return value

    def update_metadata(
        self,
        site_id: str,
        *,
        display_name: str,
        line_name: str | None,
        project_type: str | None,
    ) -> SiteRecord:
        wanted = validate_site_id(site_id)
        name = normalize_site_display_name(display_name)
        records = {item.site_id: item for item in self.list()}
        current = records.get(wanted)
        if current is None:
            raise SiteStorageError("SITE_NOT_FOUND", "局点不存在")
        if any(
            item.site_id != wanted
            and item.display_name.casefold() == name.casefold()
            for item in records.values()
        ):
            raise SiteStorageError("SITE_NAME_CONFLICT", "局点名称已存在")
        updated = SiteRecord(
            site_id=current.site_id,
            display_name=name,
            root_path=current.root_path,
            created_at=current.created_at,
            updated_at=_now(),
            remark=current.remark,
            line_name=line_name,
            project_type=project_type,
        )
        records[wanted] = updated
        _atomic_json(
            self.path,
            {
                "schema_version": 2,
                "updated_at": updated.updated_at,
                "sites": [self._serialize(item) for item in records.values()],
            },
        )
        return updated

    def unregister(self, site_id: str, expected_root: Path) -> None:
        """Remove one exact registry record without discovering or touching other sites."""
        wanted = validate_site_id(site_id)
        expected = Path(expected_root).resolve()
        raw = self._load()
        retained: list[dict[str, object]] = []
        removed = False
        for item in raw.get("sites", []):
            if not isinstance(item, dict):
                continue
            if str(item.get("site_id") or "").casefold() != wanted:
                retained.append(item)
                continue
            resolved = self._resolve_root(
                str(item.get("relative_path") or f"sites/{wanted}")
            )
            if resolved != expected:
                raise SiteStorageError(
                    "SITE_REGISTRY_CONFLICT", "Registry 局点路径与清理目标不一致"
                )
            removed = True
        if not removed:
            raise SiteStorageError("SITE_NOT_FOUND", "局点不存在")
        _atomic_json(
            self.path, {"schema_version": 2, "updated_at": _now(), "sites": retained}
        )

    def registered_root_path(self, site_id: str) -> Path:
        """Return the Registry path without resolving links for mutation checks."""
        wanted = validate_site_id(site_id)
        for item in self._load().get("sites", []):
            if not isinstance(item, dict):
                continue
            if str(item.get("site_id") or "").casefold() != wanted:
                continue
            relative = str(item.get("relative_path") or f"sites/{wanted}")
            relative_path = Path(relative)
            if relative_path.is_absolute() or ".." in relative_path.parts:
                raise SiteStorageError(
                    "SITE_REGISTRY_CONFLICT", "Registry 局点路径必须是受控相对路径"
                )
            return self.paths.data_root / relative_path
        raise SiteStorageError("SITE_NOT_FOUND", "局点不存在")

    def raw_record(self, site_id: str) -> dict[str, object] | None:
        """Return one exact persisted record without lazy site discovery."""
        wanted = validate_site_id(site_id)
        matches = [
            dict(item)
            for item in self._load().get("sites", [])
            if isinstance(item, dict)
            and str(item.get("site_id") or "").casefold() == wanted
        ]
        if len(matches) > 1:
            raise SiteStorageError(
                "SITE_REGISTRY_CONFLICT", "Registry 存在重复局点记录"
            )
        return matches[0] if matches else None

    def _load(self) -> dict[str, object]:
        if not self.path.exists():
            return {"schema_version": 1, "sites": []}
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"schema_version": 1, "sites": []}
        return value if isinstance(value, dict) else {"schema_version": 1, "sites": []}

    def _can_persist_discovery(self) -> bool:
        if not self.path.exists():
            return True
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        return isinstance(value, dict)

    def _legacy_site_id(
        self, directory_name: str, records: dict[str, SiteRecord]
    ) -> str:
        try:
            candidate = validate_site_id(directory_name.casefold())
        except SiteStorageError:
            digest = hashlib.sha256(directory_name.encode("utf-8")).hexdigest()
            candidate = f"legacy-{digest[:12]}"
        if candidate not in records:
            return candidate
        digest = hashlib.sha256(directory_name.encode("utf-8")).hexdigest()
        for length in (16, 24, 32, 40, 64):
            candidate = f"legacy-{digest[:length]}"
            if candidate not in records:
                return candidate
        raise SiteStorageError("SITE_REGISTRY_CONFLICT", "历史局点标识发生冲突")

    @staticmethod
    def _legacy_display_name(
        directory_name: str, metadata: dict[str, object], used_names: set[str]
    ) -> str:
        candidate = str(metadata.get("display_name") or directory_name)
        try:
            display_name = validate_display_name(candidate)
        except SiteStorageError:
            display_name = validate_display_name(directory_name)
        if display_name.casefold() not in used_names:
            return display_name
        suffix = f"（{directory_name}）"
        return validate_display_name(
            f"{display_name[: max(1, 128 - len(suffix))]}{suffix}"
        )

    def _serialize(self, item: SiteRecord) -> dict[str, object]:
        try:
            relative = (
                item.root_path.resolve()
                .relative_to(self.paths.data_root.resolve())
                .as_posix()
            )
        except ValueError as exc:
            raise SiteStorageError(
                "SITE_REGISTRY_CONFLICT", "局点必须位于当前数据根内"
            ) from exc
        value: dict[str, object] = {
            "site_id": item.site_id,
            "display_name": item.display_name,
            "relative_path": relative,
            "created_at": item.created_at,
            "updated_at": item.updated_at,
            "remark": item.remark,
        }
        if item.line_name is not None:
            value["line_name"] = item.line_name
        if item.project_type is not None:
            value["project_type"] = item.project_type
        return value

    def _resolve_root(self, relative: str) -> Path:
        candidate = (self.paths.data_root / relative).resolve()
        if (
            not _relative_inside(self.paths.data_root, candidate)
            or candidate == self.paths.data_root
        ):
            raise SiteStorageError("SITE_REGISTRY_CONFLICT", "Registry 局点路径越界")
        return candidate

    def _resolve_persisted_root(self, relative: str) -> Path:
        relative_path = Path(relative)
        if (
            relative_path.is_absolute()
            or any(part in {"", ".", ".."} for part in relative_path.parts)
            or len(relative_path.parts) != 2
            or relative_path.parts[0].casefold() != "sites"
        ):
            raise SiteStorageError(
                "SITE_REGISTRY_INVALID", "Registry 局点路径必须是 sites 下的直接子目录"
            )
        candidate = self.paths.data_root / relative_path
        if _has_reparse_ancestor(candidate, stop=self.paths.data_root):
            raise SiteStorageError(
                "SITE_REGISTRY_INVALID", "Registry 局点路径不得经过符号链接或 Reparse Point"
            )
        resolved = candidate.resolve()
        sites_root = self.paths.sites_dir.resolve()
        if resolved.parent != sites_root or not _relative_inside(self.paths.data_root, resolved):
            raise SiteStorageError("SITE_REGISTRY_INVALID", "Registry 局点路径越界")
        return resolved


class SiteApplicationService:
    def __init__(self, paths: PathResolver, task_service: object | None = None) -> None:
        self.paths = paths
        self.registry = SiteRegistryRepository(paths)
        self.manager = SiteManager(paths)
        self.task_service = task_service
        self._runtime_rebind_handler: Callable[[str], None] | None = None
        self._ephemeral_active_site_id = ""

    def set_runtime_rebind_handler(
        self, handler: Callable[[str], None] | None
    ) -> None:
        """绑定宿主运行时的 SiteContext 热重绑定回调。"""

        self._runtime_rebind_handler = handler

    def initialize_first_run_site(
        self,
        *,
        allow_unrelated_root_entries: bool = False,
        site_id: str = DEFAULT_SITE,
        display_name: str = "默认局点",
    ) -> SiteRecord | None:
        """为真正空的数据根创建一个没有业务设备的首个局点。

        这是安装器/首启专用的内部路径，不替代带有 Production 操作授权的
        ``create_site``。任何已有 Registry、局点目录或应用配置都会保留并
        交由启动恢复逻辑处理，避免覆盖升级把未知数据误判为新安装。
        """

        selected_site_id = validate_site_id(site_id)
        selected_display_name = str(display_name or "默认局点").strip() or selected_site_id

        with storage_lock(self.paths, "first-run-initialization"):
            records = self.registry.persisted_records()
            if records:
                return None
            allowed_root_entries = {
                "agents",
                "backups",
                "config",
                "migrations",
                "runtime",
                "sites",
                "staging",
                "runtime_mode.json",
            }
            if not allow_unrelated_root_entries and any(
                entry.name not in allowed_root_entries
                for entry in self.paths.data_root.iterdir()
            ):
                return None
            self.paths.sites_dir.mkdir(parents=True, exist_ok=True)
            existing_entries = list(self.paths.sites_dir.iterdir())
            site_root = self.paths.site_dir(selected_site_id)
            if site_root.exists() and not self.paths.app_config_path.exists() and not self.paths.legacy_app_config_path.exists():
                raise SiteStorageError(
                    "FIRST_RUN_INCOMPLETE_SITE",
                    "首个局点目录已存在但缺少可验证的应用配置；不会静默发布或覆盖该目录",
                )
            if existing_entries or self.paths.app_config_path.exists() or self.paths.legacy_app_config_path.exists():
                return None

            registry_before = self.registry.path.read_bytes() if self.registry.path.exists() else None
            application_before = (
                self.paths.app_config_path.read_bytes()
                if self.paths.app_config_path.exists()
                else None
            )
            ownership_token = uuid.uuid4().hex
            ownership_marker = site_root / f".netconsole-first-run-owned-{ownership_token}.marker"
            try:
                site_root.mkdir(parents=False, exist_ok=False)
                ownership_marker.write_text(ownership_token, encoding="ascii")
                self.manager.init_site_database(selected_site_id, with_demo_data=False)
                self.manager.save_site_metadata(
                    selected_site_id,
                    {
                        "display_name": selected_display_name,
                        "remark": "安装初始化的空局点，不包含示例设备",
                    },
                )
                record = self.registry.register(
                    SiteRecord(selected_site_id, selected_display_name, site_root)
                )
                self.manager.set_current_site_reference(
                    site_root.name, site_id=record.site_id
                )
                app_logger.log_info(
                    "FIRST_RUN_INITIALIZED",
                    f"site_id={record.site_id} data_root={self.paths.data_root}",
                )
                ownership_marker.unlink()
                return record
            except Exception as exc:
                try:
                    _remove_owned_first_run_site(
                        site_root,
                        sites_dir=self.paths.sites_dir,
                        ownership_marker=ownership_marker,
                        ownership_token=ownership_token,
                    )
                except OSError as cleanup_error:
                    app_logger.log_error(
                        "FIRST_RUN_INITIALIZATION_SITE_CLEANUP_FAILED",
                        f"data_root={self.paths.data_root} error_type={cleanup_error.__class__.__name__}",
                    )
                try:
                    if registry_before is None:
                        self.registry.path.unlink(missing_ok=True)
                    else:
                        _atomic_bytes(self.registry.path, registry_before)
                    if application_before is None:
                        self.paths.app_config_path.unlink(missing_ok=True)
                    else:
                        _atomic_bytes(self.paths.app_config_path, application_before)
                except OSError as rollback_error:
                    app_logger.log_error(
                        "FIRST_RUN_INITIALIZATION_ROLLBACK_FAILED",
                        f"data_root={self.paths.data_root} error_type={rollback_error.__class__.__name__}",
                    )
                app_logger.log_error(
                    "FIRST_RUN_INITIALIZATION_FAILED",
                    f"data_root={self.paths.data_root} error_type={exc.__class__.__name__}",
                )
                raise SiteStorageError(
                    "FIRST_RUN_INITIALIZATION_FAILED",
                    "首次启动初始化失败，未覆盖现有业务数据",
                ) from exc

    def list_sites(self) -> list[dict[str, object]]:
        active = self.active_site_id()
        read_only = _ephemeral_read_only_site_switch_enabled()
        records = (
            self.registry.persisted_records()
            if read_only
            else self.registry.refresh()
        )
        registry_revision = (
            self.registry.read_only_revision()
            if read_only
            else self.registry.revision()
        )
        from netconsole.services.site_lifecycle import SiteAuditService

        latest = SiteAuditService(self.paths).latest() or {}
        audits = {
            str(item.get("site_id") or ""): item
            for item in latest.get("sites", [])
            if isinstance(item, dict)
        }
        result = [
            {
                **item.to_public(include_path=persistent_storage()),
                "active": item.site_id == active,
                "size_bytes": _directory_size(item.root_path),
                "registry_revision": registry_revision,
                **self._lifecycle_summary(
                    item,
                    audits.get(item.site_id),
                    str(latest.get("generated_at") or ""),
                ),
            }
            for item in records
        ]
        return result

    def get_runtime_context(self) -> dict[str, object]:
        """Return the active site and tray summaries without scanning site data."""

        active = self.active_site_id()
        read_only = _ephemeral_read_only_site_switch_enabled()
        sites = self.registry.persisted_records() if read_only else self.registry.refresh()
        return {
            "active_site_id": active,
            "registry_revision": (
                self.registry.read_only_revision()
                if read_only
                else self.registry.revision()
            ),
            "sites": [
                {
                    "site_id": item.site_id,
                    "display_name": item.display_name,
                    "active": item.site_id == active,
                }
                for item in sites
            ],
        }

    def get_site(self, site_id: str) -> dict[str, object]:
        item = self.registry.get(site_id)
        from netconsole.services.site_lifecycle import SiteAuditService

        latest = SiteAuditService(self.paths).latest() or {}
        audit = next(
            (
                value
                for value in latest.get("sites", [])
                if isinstance(value, dict) and value.get("site_id") == item.site_id
            ),
            None,
        )
        return {
            **item.to_public(include_path=persistent_storage()),
            "active": item.site_id == self.active_site_id(),
            "size_bytes": _directory_size(item.root_path),
            "registry_revision": self.registry.revision(),
            **self._lifecycle_summary(
                item, audit, str(latest.get("generated_at") or "")
            ),
        }

    def task_result_storage_status(self, site_id: str) -> dict[str, object]:
        site = self.registry.get(site_id)
        return TaskResultRolloutService(site.root_path / "db" / "tasks.db").status()

    def _lifecycle_summary(
        self, item: SiteRecord, audit: dict[str, object] | None, audited_at: str
    ) -> dict[str, object]:
        metadata = self.manager.load_site_metadata(item.root_path.name)
        managed_demo = bool(metadata.get("managed_demo") is True)
        if audit:
            database_files = audit.get("database_files") or []
            integrity = (
                "ok"
                if database_files
                and all(
                    value.get("quick_check") == "ok"
                    for value in database_files
                    if isinstance(value, dict)
                )
                else "unknown"
            )
            classification = str(audit.get("classification") or "unknown")
            migration_status = str(audit.get("migration_status") or "unknown")
            recommended_action = str(
                audit.get("recommended_action") or "keep_and_review"
            )
        else:
            integrity = "unknown"
            classification = (
                "managed_demo"
                if managed_demo
                else "legacy_demo"
                if item.site_id == DEFAULT_SITE
                else "legacy_valid"
                if item.site_id.startswith("legacy-")
                else "normal_site"
            )
            migration_status = str(
                metadata.get("migration_status")
                or ("managed" if managed_demo else "not_audited")
            )
            recommended_action = "audit_required"
        return {
            "site_kind": "demo"
            if item.site_id == DEFAULT_SITE
            else "legacy"
            if item.site_id.startswith("legacy-")
            else "formal",
            "classification": classification,
            "managed_demo": managed_demo,
            "demo_seed_version": str(metadata.get("seed_version") or ""),
            "migration_status": migration_status,
            "data_integrity": integrity,
            "recommended_action": recommended_action,
            "audited_at": audited_at if audit else "",
        }

    def active_site_id(self) -> str:
        if self._ephemeral_active_site_id:
            return self._ephemeral_active_site_id
        if _ephemeral_read_only_site_switch_enabled():
            records = self.registry.persisted_records()
            stable_reference = self.manager.get_current_site_id()
            for record in records:
                if record.site_id == stable_reference:
                    return record.site_id
            selected = self.manager.get_current_site()
            for record in records:
                if record.root_path.name.casefold() == selected.casefold():
                    return record.site_id
            if records:
                raise SiteStorageError(
                    "SITE_NOT_FOUND", "只读数据根没有有效的当前局点"
                )
            return selected
        stable_reference = self.manager.get_current_site_id()
        if stable_reference:
            try:
                return self.registry.get(stable_reference).site_id
            except SiteStorageError:
                # A legacy installation may contain a stale optional field;
                # fall back to the validated physical compatibility pointer.
                pass
        selected = self.manager.get_current_site()
        try:
            return self.registry.get_by_directory_name(selected).site_id
        except SiteStorageError:
            return selected

    def get_active_site(self) -> dict[str, object]:
        return self.get_site(self.active_site_id())

    def active_site_directory_name(self) -> str:
        if _ephemeral_read_only_site_switch_enabled():
            wanted = self.active_site_id()
            for record in self.registry.persisted_records():
                if record.site_id == wanted:
                    return record.root_path.name
            raise SiteStorageError("SITE_NOT_FOUND", "局点不存在")
        return self.registry.directory_name(self.active_site_id())

    def update_site_info(
        self,
        site_id: str,
        *,
        display_name: str,
        line_name: object = None,
        project_type: object = None,
        authorization_token: str = "",
    ) -> dict[str, object]:
        try:
            require_site_operation(
                self.paths.data_root, "SITE_UPDATE", authorization_token
            )
        except StorageAuthorityError as exc:
            raise SiteStorageError(
                "SITE_OPERATION_AUTHORIZATION_REQUIRED", str(exc)
            ) from exc
        wanted = validate_site_id(site_id)
        name = normalize_site_display_name(display_name)
        normalized_line = normalize_optional_site_info(
            line_name, field_name="线路名称"
        )
        normalized_project = normalize_optional_site_info(
            project_type, field_name="项目类型"
        )
        with storage_lock(self.paths, "site-mutation"):
            current = self.registry.get(wanted)
            metadata_path = current.root_path / "site_meta.json"
            metadata_existed = metadata_path.is_file()
            metadata_backup = metadata_path.read_bytes() if metadata_existed else b""
            try:
                self.manager.save_site_metadata(
                    current.root_path.name,
                    {
                        "display_name": name,
                        "line_name": normalized_line or "",
                        "system_type": normalized_project or "",
                    },
                )
                self.registry.update_metadata(
                    wanted,
                    display_name=name,
                    line_name=normalized_line,
                    project_type=normalized_project,
                )
            except Exception as exc:
                try:
                    if metadata_existed:
                        _atomic_bytes(metadata_path, metadata_backup)
                    else:
                        metadata_path.unlink(missing_ok=True)
                except OSError:
                    app_logger.log_error(
                        "SITE_INFO_ROLLBACK_FAILED",
                        f"site_id={wanted} stage=site_metadata",
                    )
                if isinstance(exc, SiteStorageError):
                    raise
                raise SiteStorageError(
                    "SITE_INFO_UPDATE_FAILED", "局点信息保存失败，原信息已恢复"
                ) from exc
        app_logger.log_info("SITE_INFO_UPDATED", f"site_id={wanted}")
        return self.get_site(wanted)

    def create_site(
        self,
        site_id: str,
        display_name: str,
        *,
        remark: str = "",
        activate: bool = False,
        authorization_token: str = "",
    ) -> dict[str, object]:
        try:
            require_site_operation(
                self.paths.data_root, "SITE_CREATE", authorization_token
            )
        except StorageAuthorityError as exc:
            raise SiteStorageError(
                "SITE_OPERATION_AUTHORIZATION_REQUIRED", str(exc)
            ) from exc
        site_id = validate_site_id(site_id)
        display_name = validate_display_name(display_name)
        with storage_lock(self.paths, "site-mutation"):
            if any(item.site_id == site_id for item in self.registry.list()):
                raise SiteStorageError("SITE_ALREADY_EXISTS", "局点标识已存在")
            if any(
                item.display_name.casefold() == display_name.casefold()
                for item in self.registry.list()
            ):
                raise SiteStorageError("SITE_ALREADY_EXISTS", "局点名称已存在")
            final = self.paths.sites_dir / site_id
            staging = self.paths.temp_dir / "site-staging" / uuid.uuid4().hex
            try:
                staging.mkdir(parents=True)
                db_path = staging / "db" / "devices.db"
                db_path.parent.mkdir(parents=True)
                database = Database(db_path)
                database.initialize()
                DeviceGroupRepository(database, site_id).ensure_default_groups()
                _atomic_json(
                    staging / "site_meta.json",
                    {
                        "site_id": site_id,
                        "site_uuid": f"site-{uuid.uuid4()}",
                        "display_name": display_name,
                        "remark": remark,
                        "schema_version": 1,
                        "sync_schema_version": 1,
                        "revision": 1,
                        "created_at": _now(),
                    },
                )
                _quick_check_site(staging)
                _finalize_site_databases(staging)
                if final.exists():
                    raise SiteStorageError("SITE_ALREADY_EXISTS", "局点目录已存在")
                final.parent.mkdir(parents=True, exist_ok=True)
                _publish_directory(staging, final)
                record = self.registry.register(
                    SiteRecord(site_id, display_name, final, remark=remark)
                )
                if activate:
                    self.switch_site(site_id, authorization_token=authorization_token)
                return self.get_site(record.site_id)
            except SiteStorageError:
                shutil.rmtree(staging, ignore_errors=True)
                raise
            except Exception as exc:
                shutil.rmtree(staging, ignore_errors=True)
                raise SiteStorageError("SITE_CREATE_FAILED", "局点创建失败") from exc

    def switch_site(self, site_id: str, *, authorization_token: str = "") -> dict[str, object]:
        try:
            require_site_operation(
                self.paths.data_root, "SITE_ACTIVATE", authorization_token
            )
        except StorageAuthorityError as exc:
            raise SiteStorageError(
                "SITE_OPERATION_AUTHORIZATION_REQUIRED", str(exc)
            ) from exc
        site_id = validate_site_id(site_id)
        with storage_lock(self.paths, "site-switch"):
            record = self.registry.get(site_id)
            previous = self.active_site_id()
            previous_directory = self.registry.resolve_directory_name(previous)
            app_logger.log_info(
                "SITE_SWITCH_STARTED",
                f"previous_site_id={previous} target_site_id={site_id}",
            )
            self.ensure_no_active_tasks_anywhere()
            try:
                from netconsole.services.site_ssh_relay import close_site_jump_sessions

                close_site_jump_sessions(previous, self.paths)
            except Exception:
                # Site switching must not be blocked by best-effort cleanup of
                # an optional SSH relay session.
                pass
            try:
                self.manager.switch_site(
                    record.root_path.name, site_id=record.site_id
                )
                if self._runtime_rebind_handler is not None:
                    self._runtime_rebind_handler(record.root_path.name)
                switch_revision = uuid.uuid4().hex
                return {
                    **record.to_public(),
                    "site_name": record.display_name,
                    "site_root": str(record.root_path),
                    "active": True,
                    "previous_site_id": previous,
                    "registry_revision": self.registry.revision(),
                    "switch_revision": switch_revision,
                    "revision": switch_revision,
                    "runtime_revision": uuid.uuid4().hex,
                    "restart_required": False,
                }
            except Exception as exc:
                try:
                    self.manager.switch_site(
                        previous_directory, site_id=previous
                    )
                    if self._runtime_rebind_handler is not None:
                        self._runtime_rebind_handler(previous_directory)
                except Exception:
                    pass
                app_logger.log_error(
                    "SITE_SWITCH_FAILED",
                    f"stage=activate previous_site_id={previous} target_site_id={site_id} error_type={exc.__class__.__name__}",
                )
                raise SiteStorageError(
                    "SITE_SWITCH_BLOCKED", "局点切换失败，已恢复原局点"
                ) from exc

    def switch_site_read_only(self, site_id: str) -> dict[str, object]:
        """Switch only the in-process SiteContext for real-data playback.

        This path is intentionally separate from ``switch_site``.  It never
        calls ``SiteManager.switch_site`` (which initializes a site database
        and persists the current-site pointer), never acquires the write
        storage lock, and only accepts records already present in Registry.
        """

        if not _ephemeral_read_only_site_switch_enabled():
            raise SiteStorageError(
                "SITE_SWITCH_READ_ONLY_DISABLED",
                "只读局点切换仅允许显式真实数据回放模式",
            )
        wanted = validate_site_id(site_id)
        records = self.registry.persisted_records()
        record = next((item for item in records if item.site_id == wanted), None)
        if record is None:
            raise SiteStorageError("SITE_NOT_FOUND", "局点不存在")
        if not record.root_path.is_dir() or _has_reparse_ancestor(
            record.root_path, stop=self.paths.data_root
        ):
            raise SiteStorageError(
                "SITE_REGISTRY_INVALID", "只读局点目录不存在或包含 Reparse Point"
            )
        previous = self.active_site_id()
        if wanted == previous:
            raise SiteStorageError("SITE_ALREADY_ACTIVE", "目标局点已经是当前局点")
        self._ephemeral_active_site_id = wanted
        try:
            if self._runtime_rebind_handler is not None:
                self._runtime_rebind_handler(record.root_path.name)
        except Exception as exc:
            self._ephemeral_active_site_id = previous
            app_logger.log_error(
                "SITE_SWITCH_READ_ONLY_FAILED",
                f"previous_site_id={previous} target_site_id={wanted} "
                f"error_type={exc.__class__.__name__}",
            )
            raise SiteStorageError(
                "SITE_SWITCH_BLOCKED", "只读局点运行时切换失败，已恢复原局点"
            ) from exc
        switch_revision = uuid.uuid4().hex
        return {
            **record.to_public(include_path=False),
            "site_name": record.display_name,
            "site_root": str(record.root_path),
            "active": True,
            "previous_site_id": previous,
            "registry_revision": self.registry.read_only_revision(),
            "switch_revision": switch_revision,
            "revision": switch_revision,
            "runtime_revision": uuid.uuid4().hex,
            "restart_required": False,
            "read_only": True,
        }

    def preflight_site_switch(self, site_id: str) -> dict[str, object]:
        site_id = validate_site_id(site_id)
        if _ephemeral_read_only_site_switch_enabled():
            record = next(
                (
                    item
                    for item in self.registry.persisted_records()
                    if item.site_id == site_id
                ),
                None,
            )
            if record is None:
                raise SiteStorageError("SITE_NOT_FOUND", "局点不存在")
        else:
            record = self.registry.get(site_id)
        previous = self.active_site_id()
        if site_id == previous:
            raise SiteStorageError("SITE_ALREADY_ACTIVE", "目标局点已经是当前局点")
        self.ensure_no_active_tasks_anywhere()
        return {
            "ready": True,
            "target_site_id": record.site_id,
            "previous_site_id": previous,
            "registry_revision": (
                self.registry.read_only_revision()
                if _ephemeral_read_only_site_switch_enabled()
                else self.registry.revision()
            ),
        }

    def migrate_site(
        self,
        site_id: str,
        destination_root: Path,
        *,
        check_cancel: Callable[[], None] | None = None,
        authorization_token: str = "",
    ) -> dict[str, object]:
        """把单个局点复制到另一个受控数据根；源目录始终保留。"""
        try:
            require_site_operation(
                self.paths.data_root, "SITE_MIGRATE", authorization_token
            )
        except StorageAuthorityError as exc:
            raise SiteStorageError(
                "SITE_OPERATION_AUTHORIZATION_REQUIRED", str(exc)
            ) from exc
        record = self.registry.get(site_id)
        destination_root = Path(destination_root).expanduser().resolve()
        if destination_root == self.paths.data_root.resolve():
            raise SiteStorageError(
                "SITE_MIGRATION_CONFLICT", "目标数据根与当前数据根相同"
            )
        if _relative_inside(self.paths.data_root, destination_root) or _relative_inside(
            destination_root, self.paths.data_root
        ):
            raise SiteStorageError(
                "DATA_ROOT_NESTED_PATH", "单局点迁移目标不能与当前数据根嵌套"
            )
        destination = destination_root / "data" / "sites" / record.site_id
        staging = destination_root / "temp" / "site-migration" / uuid.uuid4().hex
        with storage_lock(self.paths, "site-migration"):
            try:
                if self.task_service is not None:
                    self._ensure_no_active_tasks(record.site_id)
                staging.mkdir(parents=True, exist_ok=True)
                if check_cancel:
                    check_cancel()
                _copy_tree_snapshot(
                    record.root_path, staging, check_cancel=check_cancel
                )
                _quick_check_site(staging)
                if destination.exists():
                    raise SiteStorageError("SITE_MIGRATION_CONFLICT", "目标局点已存在")
                destination.parent.mkdir(parents=True, exist_ok=True)
                _publish_directory(staging, destination)
                return {
                    "site_id": record.site_id,
                    "destination_root": str(destination_root),
                    "old_data_retained": True,
                    "restart_required": True,
                }
            except SiteStorageError:
                shutil.rmtree(staging, ignore_errors=True)
                raise
            except Exception as exc:
                shutil.rmtree(staging, ignore_errors=True)
                raise SiteStorageError(
                    "SITE_MIGRATION_FAILED", "单局点迁移失败，源数据未改变"
                ) from exc

    def _ensure_no_active_tasks(self, site_id: str) -> None:
        active = self._list_blocking_tasks(site_id)
        if active:
            app_logger.log_warning(
                "SITE_SWITCH_BLOCKED_BY_ACTIVE_TASK",
                f"site_id={site_id} task_count={len(active)} task_ids={','.join(str(item['task_id']) for item in active)}",
            )
            raise SiteStorageError(
                "SITE_HAS_ACTIVE_TASKS",
                "局点存在仍在运行的任务，无法切换",
                details={"blocking_tasks": active},
            )

    def _list_blocking_tasks(self, site_id: str) -> list[dict[str, object]]:
        service = self.task_service
        if service is None:
            return []
        directory_name = self.registry.directory_name(site_id)
        # A pristine managed Demo does not ship a task database.  The global
        # site-mutation preflight is read-only and must not create one merely
        # to prove that no active tasks exist; doing so changes the Demo seed
        # manifest before the rebuild worker can consume it.
        if not self.paths.site_tasks_db_path(directory_name).is_file():
            return []
        list_blocking = getattr(service, "list_site_blocking_tasks", None)
        if callable(list_blocking):
            snapshots, reconciled = list_blocking(directory_name)
        else:
            repository = getattr(service, "repository", lambda _site: None)(
                directory_name
            )
            if repository is None:
                return []
            snapshots = repository.list(
                statuses={
                    TaskState.PENDING,
                    TaskState.STARTING,
                    TaskState.RUNNING,
                    TaskState.STOPPING,
                },
                limit=1000,
            )
            reconciled = []
        for task in reconciled:
            app_logger.log_warning(
                "SITE_SWITCH_STALE_TASK_RECONCILED",
                f"site_id={site_id} task_id={task.task_id} previous_status=active new_status={task.status.value}",
            )
        return [self._blocking_task_detail(snapshot) for snapshot in snapshots]

    @staticmethod
    def _blocking_task_detail(snapshot: TaskSnapshot) -> dict[str, object]:
        status = snapshot.status.value
        return {
            "task_id": snapshot.task_id,
            "task_type": snapshot.task_type,
            "task_name": snapshot.task_name,
            "status": status,
            "created_at": snapshot.created_time,
            "updated_at": snapshot.updated_time,
            "blocking_reason": f"任务状态为 {status}，任务宿主仍可能继续执行",
            "recoverable": False,
            "stale": False,
        }

    def ensure_no_active_tasks(self, site_id: str) -> None:
        self._ensure_no_active_tasks(validate_site_id(site_id))

    def ensure_no_active_tasks_anywhere(self) -> None:
        blocking: list[dict[str, object]] = []
        for site in self.registry.list():
            blocking.extend(self._list_blocking_tasks(site.site_id))
        if blocking:
            app_logger.log_warning(
                "SITE_SWITCH_BLOCKED_BY_ACTIVE_TASK",
                f"scope=all_sites task_count={len(blocking)} task_ids={','.join(str(item['task_id']) for item in blocking)}",
            )
            raise SiteStorageError(
                "SITE_HAS_ACTIVE_TASKS",
                "存在仍在运行的任务，无法切换局点",
                details={"blocking_tasks": blocking},
            )


class DataRootApplicationService:
    def __init__(
        self, paths: PathResolver, sites: SiteApplicationService | None = None
    ) -> None:
        self.paths = paths
        self.sites = sites or SiteApplicationService(paths)

    def snapshot(self) -> DataRootSnapshot:
        from netconsole.core.runtime_environment import (
            desktop_storage_mode,
            persistent_storage,
        )

        mode = desktop_storage_mode()
        disk = None if not persistent_storage() else describe_data_root_location(self.paths.data_root).to_public()
        return DataRootSnapshot(
            self.paths.data_root,
            _default_data_root(self.paths),
            len(self.sites.registry.list()),
            self.sites.active_site_id(),
            mode,
            "temporary" if mode == "isolated_test" else "persistent",
            persistent_storage(),
            disk,
            recommended_data_root(),
        )

    def validate(self, target: Path) -> dict[str, object]:
        candidate = self._validate_target(target)
        disk = describe_data_root_location(candidate).to_public()
        return {
            "valid": True,
            "path": str(candidate),
            "free_bytes": shutil.disk_usage(
                candidate if candidate.exists() else candidate.parent
            ).free,
            "disk": disk,
            "recommended_data_root": str(recommended_data_root()),
        }

    def migrate(
        self,
        target: Path,
        *,
        check_cancel: Callable[[], None] | None = None,
        authorization_token: str = "",
    ) -> dict[str, object]:
        try:
            require_site_operation(
                self.paths.data_root,
                "DATA_ROOT_HTTP_MIGRATION",
                authorization_token,
            )
        except StorageAuthorityError as exc:
            raise SiteStorageError(
                "SITE_OPERATION_AUTHORIZATION_REQUIRED", str(exc)
            ) from exc
        destination = self._validate_target(target)
        if destination == self.paths.data_root.resolve():
            raise SiteStorageError("DATA_ROOT_INVALID", "目标数据根与当前路径相同")
        with storage_lock(self.paths, "global-data-migration"):
            operation_id = uuid.uuid4().hex
            migration_started_at = _now()
            staging = destination.with_name(
                f"{destination.name}.staging-{operation_id}"
            )
            payload = staging / "payload"
            published = False
            try:
                if staging.exists():
                    raise SiteStorageError(
                        "DATA_ROOT_INVALID", "数据根迁移暂存目录已存在"
                    )
                occupied = list(destination.iterdir())
                if occupied:
                    raise SiteStorageError("DATA_ROOT_INVALID", "目标数据根必须为空")
                _write_migration_operation(
                    staging, "created", self.paths.data_root, destination
                )
                for source in self.paths.data_root.iterdir():
                    if source.name in {"runtime", "staging"}:
                        continue
                    if check_cancel:
                        check_cancel()
                    _write_migration_operation(
                        staging, "copying", self.paths.data_root, destination
                    )
                    target_path = payload / source.name
                    if source.is_dir():
                        _copy_tree_snapshot(
                            source, target_path, check_cancel=check_cancel
                        )
                    else:
                        if _is_reparse_or_symlink(source):
                            raise SiteStorageError(
                                "DATA_ROOT_MIGRATION_REPARSE_POINT",
                                "数据根包含符号链接或 Reparse Point，无法安全迁移",
                                details={"path": str(source)},
                            )
                        target_path.parent.mkdir(parents=True, exist_ok=True)
                        _copy_stable_data_root_file(source, target_path)
                _write_migration_operation(
                    staging, "verifying", self.paths.data_root, destination
                )
                _quick_check_site_tree(payload / "sites")
                _rewrite_migrated_storage_manifest(payload, destination)
                manifest = _build_data_root_migration_manifest(
                    payload,
                    operation_id=operation_id,
                    source=self.paths.data_root,
                    destination=destination,
                    started_at=migration_started_at,
                )
                _atomic_json(
                    payload / "migrations" / f"migration-{operation_id}.json", manifest
                )
                _write_migration_operation(
                    staging, "committing", self.paths.data_root, destination
                )
                destination.rmdir()
                _publish_data_root(payload, destination)
                published = True
                _write_migration_operation(
                    staging, "completed", self.paths.data_root, destination
                )
                shutil.rmtree(staging, ignore_errors=True)
                return {
                    "data_root": str(destination),
                    "restart_required": True,
                    "old_data_root_retained": True,
                    "migration_id": operation_id,
                    "manifest_path": str(
                        destination / "migrations" / f"migration-{operation_id}.json"
                    ),
                    "file_count": manifest["file_count"],
                    "total_bytes": manifest["total_bytes"],
                }
            except SiteStorageError:
                _write_migration_operation(
                    staging, "failed", self.paths.data_root, destination
                )
                raise
            except Exception as exc:
                _write_migration_operation(
                    staging, "failed", self.paths.data_root, destination
                )
                raise SiteStorageError(
                    "DATA_ROOT_MIGRATION_FAILED", "数据根迁移失败，旧数据未改变"
                ) from exc
            finally:
                if published:
                    shutil.rmtree(staging, ignore_errors=True)

    def _validate_target(self, target: Path) -> Path:
        candidate = Path(target).expanduser().resolve()
        if not candidate.is_absolute():
            raise SiteStorageError("DATA_ROOT_INVALID", "数据根必须是绝对路径")
        app_root = self.paths.app_root.resolve()
        current = self.paths.data_root.resolve()
        temporary = Path(tempfile.gettempdir()).resolve()
        if _relative_inside(app_root, candidate) or (
            _relative_inside(temporary, candidate)
            and not _relative_inside(temporary, current)
        ):
            raise SiteStorageError(
                "DATA_ROOT_UNSAFE_LOCATION", "不能使用源码、安装目录或系统临时目录"
            )
        if _relative_inside(current, candidate) or _relative_inside(candidate, current):
            raise SiteStorageError(
                "DATA_ROOT_NESTED_PATH", "目标数据根不能与当前数据根嵌套"
            )
        candidate.mkdir(parents=True, exist_ok=True)
        marker = candidate / f".write-test-{uuid.uuid4().hex}"
        try:
            marker.write_text("ok", encoding="ascii")
        except OSError as exc:
            raise SiteStorageError(
                "DATA_ROOT_NOT_WRITABLE", "目标数据根不可写"
            ) from exc
        finally:
            marker.unlink(missing_ok=True)
        return candidate


class SitePackageService:
    def __init__(
        self, paths: PathResolver, sites: SiteApplicationService | None = None
    ) -> None:
        self.paths = paths
        self.sites = sites or SiteApplicationService(paths)
        self.staging_lifecycle = SitePackageStagingLifecycle(paths)

    def recover_orphaned_staging(self) -> SitePackageStagingRecovery:
        return self.staging_lifecycle.recover_orphans()

    @_with_site_package_operation_lease
    def export_site(
        self,
        site_id: str,
        destination: Path,
        *,
        package_type: str = FULL_MIGRATION,
        credential_password: str = "",
        table_preferences: dict[str, object] | None = None,
        historical_workbooks: tuple[Path, ...] = (),
        check_cancel: Callable[[], None] | None = None,
        progress: Callable[[str, int, int, str], None] | None = None,
    ) -> dict[str, object]:
        normalized_type = str(package_type or FULL_MIGRATION).strip().casefold()
        if normalized_type not in PACKAGE_TYPES:
            raise SiteStorageError("SITE_EXPORT_TYPE_INVALID", "不支持的局点数据包类型")
        sync = SiteSyncService(self.paths, self.sites)
        if normalized_type == FIELD_COLLECTION:
            return sync.export_field_package(
                site_id, destination, check_cancel=check_cancel
            )
        if normalized_type == COLLECTION_RETURN:
            return sync.export_return_package(
                site_id, destination, check_cancel=check_cancel
            )
        if normalized_type == FULL_MIGRATION:
            return self._export_full_site(
                site_id,
                destination,
                check_cancel=check_cancel,
            )
        if normalized_type == LIGHTWEIGHT:
            return self._export_lightweight_site(
                site_id,
                destination,
                table_preferences=table_preferences,
                historical_workbooks=historical_workbooks,
                credential_password=credential_password,
                check_cancel=check_cancel,
                progress=progress,
            )
        if normalized_type != SANITIZED_SHARE:
            raise SiteStorageError("SITE_EXPORT_TYPE_INVALID", "不支持的局点数据包类型")
        site = self.sites.registry.get(site_id)
        identity = sync.ensure_sync_identity(site, require_legacy_audit=False)
        destination = Path(destination).expanduser().resolve()
        if destination.suffix.casefold() != ".ncsite":
            destination = destination.with_suffix(".ncsite")
        destination.parent.mkdir(parents=True, exist_ok=True)
        staging, staging_journal = self.staging_lifecycle.begin_publish_path(
            destination
        )
        try:
            manifest_files: dict[str, str] = {}
            reentry_count = 0
            self.paths.temp_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(
                prefix="netconsole-site-export-", dir=self.paths.temp_dir
            ) as temp:
                root = Path(temp) / "site"
                for source in _safe_site_files(site.root_path):
                    if check_cancel:
                        check_cancel()
                    relative = source.relative_to(site.root_path).as_posix()
                    target = root / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if is_sqlite_database_path(source):
                        reentry_count = max(
                            reentry_count,
                            _copy_sanitized_database(source, target),
                        )
                    else:
                        shutil.copy2(source, target)
                    manifest_files[f"site/{relative}"] = _sha256(target)
                manifest = {
                    "format": PACKAGE_FORMAT,
                    "format_version": PACKAGE_FORMAT_VERSION,
                    "package_id": str(uuid.uuid4()),
                    "package_type": SANITIZED_SHARE,
                    "package_profile": package_profile_for_type(SANITIZED_SHARE),
                    "app_version": APP_VERSION.removeprefix("v"),
                    "site_id": site.site_id,
                    "site_uuid": identity["site_uuid"],
                    "site_name": site.display_name,
                    "line_name": site.line_name,
                    "project_type": site.project_type,
                    "site_revision": identity["revision"],
                    "base_revision": identity["revision"],
                    "created_at": _now(),
                    "source_platform": "windows" if os.name == "nt" else os.name,
                    "databases": [
                        name for name in manifest_files if is_sqlite_database_path(name)
                    ],
                    "artifacts": [],
                    "checksums": manifest_files,
                    "contains_credentials": False,
                    "credential_reentry_count": reentry_count,
                    "site_scope": {
                        "schema_version": 1,
                        "source_directory_name": site.root_path.name,
                    },
                    "relation_summary": {
                        "device_groups": _device_group_contract(
                            root / "db" / "devices.db"
                        )
                    },
                }
                (Path(temp) / "manifest.json").write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                (Path(temp) / "checksums.json").write_text(
                    json.dumps(manifest_files, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                (Path(temp) / "README.txt").write_text(
                    "NetConsole 脱敏分享包；导入后需要重新录入设备凭据。\n",
                    encoding="utf-8",
                )
                with zipfile.ZipFile(
                    staging, "w", compression=zipfile.ZIP_DEFLATED
                ) as archive:
                    for item in Path(temp).rglob("*"):
                        if item.is_file():
                            archive.write(item, item.relative_to(temp).as_posix())
            self.inspect_package(staging, validate_extension=False)
            os.replace(staging, destination)
            return {
                "package_name": destination.name,
                "package_type": SANITIZED_SHARE,
                "site_uuid": identity["site_uuid"],
                "base_revision": identity["revision"],
                "size_bytes": destination.stat().st_size,
                "contains_credentials": False,
                "credential_reentry_count": reentry_count,
            }
        finally:
            self.staging_lifecycle.finish_publish_path(staging, staging_journal)

    def _export_full_site(
        self,
        site_id: str,
        destination: Path,
        *,
        check_cancel: Callable[[], None] | None,
    ) -> dict[str, object]:
        site = self.sites.registry.get(site_id)
        identity = SiteSyncService(self.paths, self.sites).ensure_sync_identity(
            site, require_legacy_audit=False
        )
        destination = Path(destination).expanduser().resolve()
        if destination.suffix.casefold() != ".ncsite":
            destination = destination.with_suffix(".ncsite")
        destination.parent.mkdir(parents=True, exist_ok=True)
        staging, staging_journal = self.staging_lifecycle.begin_publish_path(
            destination
        )
        try:
            self.paths.temp_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(
                prefix="netconsole-site-export-", dir=self.paths.temp_dir
            ) as temp:
                temp_root = Path(temp)
                site_root = temp_root / "site"
                manifest_files: dict[str, str] = {}
                for source in _safe_site_files(
                    site.root_path,
                    include_full_sync_authority=True,
                ):
                    if check_cancel:
                        check_cancel()
                    relative = source.relative_to(site.root_path).as_posix()
                    target = site_root / relative
                    if is_sqlite_database_path(source):
                        _copy_database_snapshot(source, target)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(source, target)
                    manifest_files[f"site/{relative}"] = _sha256(target)
                manifest: dict[str, object] = {
                    "format": PACKAGE_FORMAT,
                    "format_version": PACKAGE_FORMAT_VERSION,
                    "package_id": str(uuid.uuid4()),
                    "package_type": FULL_MIGRATION,
                    "package_profile": package_profile_for_type(FULL_MIGRATION),
                    "app_version": APP_VERSION.removeprefix("v"),
                    "site_id": site.site_id,
                    "site_uuid": identity["site_uuid"],
                    "site_name": site.display_name,
                    "line_name": site.line_name,
                    "project_type": site.project_type,
                    "site_revision": identity["revision"],
                    "base_revision": identity["revision"],
                    "created_at": _now(),
                    "source_platform": "windows" if os.name == "nt" else os.name,
                    "databases": [
                        name for name in manifest_files if is_sqlite_database_path(name)
                    ],
                    "artifacts": [],
                    "required_files": [
                        "site/site_meta.json",
                        "site/db/devices.db",
                    ],
                    "checksums": manifest_files,
                    "contains_credentials": True,
                    "credential_reentry_count": 0,
                    "encrypted": False,
                    "site_scope": {
                        "schema_version": 1,
                        "source_directory_name": site.root_path.name,
                    },
                    "relation_summary": {
                        "device_groups": _device_group_contract(
                            site_root / "db" / "devices.db"
                        )
                    },
                }
                _atomic_json(temp_root / "manifest.json", manifest)
                _atomic_json(temp_root / "checksums.json", manifest_files)
                (temp_root / "README.txt").write_text(
                    "NetConsole 完整迁移包包含设备用户名和密码，请妥善保管。\n",
                    encoding="utf-8",
                )
                with zipfile.ZipFile(
                    staging, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True
                ) as archive:
                    for item in temp_root.rglob("*"):
                        if item.is_file():
                            archive.write(item, item.relative_to(temp_root).as_posix())
            self.inspect_package(staging, validate_extension=False)
            os.replace(staging, destination)
            return {
                "package_name": destination.name,
                "package_type": FULL_MIGRATION,
                "site_uuid": identity["site_uuid"],
                "base_revision": identity["revision"],
                "size_bytes": destination.stat().st_size,
                "contains_credentials": True,
                "credential_reentry_count": 0,
                "encrypted": False,
            }
        finally:
            self.staging_lifecycle.finish_publish_path(staging, staging_journal)

    def export_lightweight_bundle(
        self,
        site_ids: list[str],
        destination: Path,
        *,
        table_preferences: dict[str, object] | None = None,
        credential_password: str = "",
        check_cancel: Callable[[], None] | None = None,
        progress: Callable[[str, int, int, str], None] | None = None,
    ) -> dict[str, object]:
        """Publish selected, independently restorable packages without WPS data."""
        selected = list(dict.fromkeys(site_ids))
        if not selected or len(selected) > 100 or len(selected) != len(site_ids):
            raise SiteStorageError("SITE_EXPORT_SCOPE_INVALID", "请选择 1 至 100 个不重复局点")
        selected = [validate_site_id(site_id) for site_id in selected]
        if len(str(credential_password or "")) < 8:
            raise SiteStorageError(
                "SITE_EXPORT_CREDENTIAL_PASSWORD_INVALID",
                "AP 工程轻量包密码至少需要 8 个字符",
            )
        site_records = {site_id: self.sites.registry.get(site_id) for site_id in selected}
        preferences = _portable_table_preferences(table_preferences)
        build = current_build_metadata(self.paths.app_root)

        destination = Path(destination).expanduser().resolve()
        if destination.suffix.casefold() != ".zip":
            destination = destination.with_suffix(".zip")
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.paths.temp_dir.mkdir(parents=True, exist_ok=True)

        staging, journal = self.staging_lifecycle.begin_publish_path(destination)
        try:
            with tempfile.TemporaryDirectory(prefix="netconsole-batch-lightweight-", dir=self.paths.temp_dir) as temp:
                temporary = Path(temp)
                checksums: dict[str, str] = {}
                site_packages: list[dict[str, object]] = []
                with zipfile.ZipFile(staging, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as bundle:
                    for index, site_id in enumerate(selected, start=1):
                        if check_cancel is not None:
                            check_cancel()
                        if progress is not None:
                            progress("BATCH_EXPORT", index - 1, len(selected), f"正在导出第 {index} 个局点")
                        original_package = temporary / f"{site_id}.zip"
                        self.export_site(
                            site_id,
                            original_package,
                            package_type=LIGHTWEIGHT,
                            credential_password=credential_password,
                            table_preferences=preferences,
                            check_cancel=check_cancel,
                        )
                        package_member = f"sites/{site_id}.zip"
                        bundle.write(original_package, package_member, compress_type=zipfile.ZIP_STORED)
                        checksums[package_member] = _sha256(original_package)

                        site_packages.append({
                            "site_id": site_id,
                            "site_name": site_records[site_id].display_name,
                            "package": package_member,
                            "size_bytes": original_package.stat().st_size,
                            "sha256": checksums[package_member],
                        })

                    manifest = {
                        "format": "netconsole-lightweight-bundle",
                        "format_version": 2,
                        "app_version": APP_VERSION.removeprefix("v"),
                        "build_commit": build.get("backend_commit") or build.get("git_commit_full") or "unknown",
                        "build_dirty": build.get("build_dirty"),
                        "created_at": _now(),
                        "site_count": len(selected),
                        "sites": site_packages,
                        "contains_credentials": False,
                        "wps_tokens_plaintext": False,
                        "encrypted": False,
                        "checksums": checksums,
                    }
                    bundle.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
                    bundle.writestr("README.txt", (
                        "NetConsole 多局点轻量包汇总（仅导出）。\n"
                        "sites/ 下的局点包可以逐个预检与恢复。\n"
                        "WPS 配置及令牌需在目标环境重新配置。\n"
                    ))
            if check_cancel is not None:
                check_cancel()
            with zipfile.ZipFile(staging) as archive:
                for name, expected in checksums.items():
                    checksum = hashlib.sha256()
                    with archive.open(name) as source:
                        for chunk in iter(lambda: source.read(1024 * 1024), b""):
                            checksum.update(chunk)
                    if checksum.hexdigest() != expected:
                        raise SiteStorageError("SITE_EXPORT_CHECKSUM_FAILED", "批量导出包完整性验证失败")
            os.replace(staging, destination)
            if progress is not None:
                progress("BATCH_EXPORT", len(selected), len(selected), "多局点轻量包导出完成")
            return {"package_type": "lightweight_bundle", "site_count": len(selected), "size_bytes": destination.stat().st_size, "contains_credentials": False, "wps_tokens_plaintext": False}
        finally:
            self.staging_lifecycle.finish_publish_path(staging, journal)

    def _export_lightweight_site(
        self,
        site_id: str,
        destination: Path,
        *,
        table_preferences: dict[str, object] | None,
        historical_workbooks: tuple[Path, ...],
        credential_password: str,
        check_cancel: Callable[[], None] | None,
        progress: Callable[[str, int, int, str], None] | None,
    ) -> dict[str, object]:
        """Publish the AP engineering projection and safe site metadata."""
        site = self.sites.registry.get(site_id)
        source_db = site.root_path / "db" / "devices.db"
        if progress:
            progress("SOURCE_DB_OPEN", 0, 4, "正在打开当前局点数据库")
        _validate_export_source_database(source_db)
        if len(str(credential_password or "")) < 8:
            raise SiteStorageError(
                "SITE_EXPORT_CREDENTIAL_PASSWORD_INVALID",
                "AP 工程轻量包密码至少需要 8 个字符",
            )
        metadata = self.sites.manager.load_site_metadata(site.root_path.name)
        identity = {
            "site_uuid": metadata.get("site_uuid") or f"site-{uuid.uuid5(uuid.NAMESPACE_URL, 'netconsole:legacy-site:' + site.site_id)}",
            "revision": int(metadata.get("revision") or 1),
        }
        metadata.update(identity)
        destination = Path(destination).expanduser().resolve()
        if destination.suffix.casefold() != ".zip":
            destination = destination.with_suffix(".zip")
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise SiteStorageError(
                "EXPORT_DESTINATION_FAILED",
                "轻量包导出目标目录不可用",
                details={
                    "destination_parent": str(destination.parent),
                },
            ) from exc
        staging, staging_journal = self.staging_lifecycle.begin_publish_path(destination)
        try:
            if progress:
                progress("SOURCE_DB_OPEN", 1, 4, "当前局点数据库已就绪")
            self.paths.temp_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(
                prefix="netconsole-lightweight-export-", dir=self.paths.temp_dir
            ) as temp:
                root = Path(temp) / "package"
                package_id = str(uuid.uuid4())
                from netconsole.services.lightweight_site_database import build_site_migration_database

                site_root = root / "site"
                safe_keys = (
                    "site_id", "site_uuid", "display_name", "schema_version",
                    "sync_schema_version", "revision", "line_name", "system_type",
                    "network_domain", "created_at", "updated_at",
                )
                _atomic_json(site_root / "site_meta.json", {key: metadata[key] for key in safe_keys if key in metadata})
                if check_cancel:
                    check_cancel()
                engineering = build_site_migration_database(
                    source_db, site_root / "db" / "devices.db", site_id=site.site_id, physical_site=site.root_path.name,
                )
                if check_cancel:
                    check_cancel()

                preferences = _portable_table_preferences(table_preferences)
                _atomic_json(root / _LIGHTWEIGHT_TABLE_PREFERENCES, preferences)
                snapshot = engineering.pop("trackside_snapshot")
                portable_files = _stage_lightweight_business_files(
                    root, site.root_path, site.site_id, site.display_name, metadata,
                    snapshot, historical_workbooks=historical_workbooks, check_cancel=check_cancel,
                )
                if terminal_profile := _stage_lightweight_terminal_profile(self.paths, root):
                    portable_files.append(terminal_profile)
                credential_envelope = _stage_lightweight_credentials(
                    source_db, root, package_id=package_id, password=credential_password
                )
                _stage_ground_unattended_config(
                    site.root_path, root, site_id=site.site_id
                )
                ground_config = json.loads(
                    (root / "ground-unattended" / "config.json").read_text(
                        encoding="utf-8"
                    )
                )
                component_paths = _stage_lightweight_component_inventories(
                    root, ground_config=ground_config
                )
                manifest_files = {
                    item.relative_to(root).as_posix(): _sha256(item)
                    for item in root.rglob("*")
                    if item.is_file()
                }
                build = current_build_metadata(self.paths.app_root)
                manifest = {
                    "format": PACKAGE_FORMAT,
                    "format_version": PACKAGE_FORMAT_VERSION,
                    "package_id": package_id,
                    "package_type": LIGHTWEIGHT,
                    "ap_design_engineering": engineering,
                    "trackside_snapshot": snapshot,
                    "portable_files": portable_files,
                    "historical_workbooks_schema": 1,
                    "manifest_integrity": "sha256-sidecar-v1",
                    "included_domains": list(_LIGHTWEIGHT_COMPONENTS),
                    "excluded_domains": ["raw_collection", "task_history", "config_backup_history", "runtime_cache", "wps"],
                    "integrity_status": "verified",
                    "security_scan": {"policy": "projection-allowlist-v2", "credential_columns_excluded": True, "credential_envelope_encrypted": True, "wps_excluded": True},
                    "package_profile": package_profile_for_type(LIGHTWEIGHT),
                    "app_version": APP_VERSION.removeprefix("v"),
                    "build_commit": build.get("backend_commit") or build.get("git_commit_full") or "unknown",
                    "build_dirty": build.get("build_dirty"),
                    "file_sizes": {name: (root / name).stat().st_size for name in manifest_files},
                    "site_id": site.site_id,
                    "site_uuid": identity["site_uuid"],
                    "site_name": site.display_name,
                    "line_name": site.line_name,
                    "project_type": site.project_type,
                    "base_revision": identity["revision"],
                    "created_at": _now(),
                    "source_platform": "windows" if os.name == "nt" else os.name,
                    "databases": ["site/db/devices.db"],
                    "artifacts": [],
                    "required_files": list(_LIGHTWEIGHT_REQUIRED_FILES),
                    "components": {
                        component: {"path": path}
                        for component, path in component_paths.items()
                    },
                    "component_paths": component_paths,
                    "table_preferences_path": _LIGHTWEIGHT_TABLE_PREFERENCES,
                    "checksums": manifest_files,
                    "contains_credentials": True,
                    "contains_sensitive_credentials": True,
                    "device_passwords_included": True,
                    "credentials_encrypted": True,
                    "credential_envelope": credential_envelope,
                    "credential_reentry_count": 0,
                    "encrypted": False,
                }
                _atomic_json(root / "manifest.json", manifest)
                (root / "manifest.sha256").write_bytes((_sha256(root / "manifest.json") + "\n").encode("ascii"))
                _atomic_json(root / "checksums.json", manifest_files)
                (root / "README.txt").write_text(
                    "NetConsole 局点轻量迁移包。包含设备档案、轨道工程及轨旁 AP 业务数据。\n",
                    encoding="utf-8",
                )
                with zipfile.ZipFile(
                    staging, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True
                ) as archive:
                    if progress:
                        progress("ZIP_WRITE", 2, 4, "正在写入轻量包 ZIP")
                    for item in root.rglob("*"):
                        if item.is_file():
                            archive.write(item, item.relative_to(root).as_posix())
            self.inspect_package(staging, validate_extension=False)
            os.replace(staging, destination)
            if progress:
                progress("ARTIFACT_FINALIZE", 4, 4, "轻量包 Artifact 已完成")
            return {
                "package_name": destination.name,
                "package_type": LIGHTWEIGHT,
                "site_uuid": identity["site_uuid"],
                "base_revision": identity["revision"],
                "size_bytes": destination.stat().st_size,
                "contains_credentials": True,
                "device_passwords_included": True,
                "credentials_encrypted": True,
                "encrypted": False,
            }
        finally:
            self.staging_lifecycle.finish_publish_path(staging, staging_journal)

    def inspect_package(
        self,
        package: Path,
        *,
        target_site_id: str | None = None,
        validate_extension: bool = True,
        _verified_lightweight_manifest: dict[str, object] | None = None,
    ) -> dict[str, object]:
        package = Path(package).resolve()
        try:
            with zipfile.ZipFile(package) as archive:
                infos = archive.infolist()
                if len(infos) > _MAX_PACKAGE_FILES:
                    raise SiteStorageError(
                        "SITE_IMPORT_INVALID_PACKAGE", "局点包文件数量超限"
                    )
                total = 0
                member_names: dict[str, bool] = {}
                for info in infos:
                    name = _validate_archive_name(info.orig_filename).rstrip("/").casefold()
                    if name in member_names:
                        raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "局点包包含重复或大小写冲突的路径")
                    member_names[name] = info.is_dir()
                    if _is_symlink(info):
                        raise SiteStorageError(
                            "SITE_IMPORT_INVALID_PACKAGE", "局点包不允许符号链接"
                        )
                    if info.file_size > _MAX_SINGLE_FILE_BYTES:
                        raise SiteStorageError(
                            "SITE_IMPORT_INVALID_PACKAGE", "局点包单文件过大"
                        )
                    if info.file_size > 16 * 1024 * 1024 and info.file_size > 1000 * max(1, info.compress_size):
                        raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "局点包文件压缩率异常")
                    total += info.file_size
                    if total > _MAX_PACKAGE_BYTES:
                        raise SiteStorageError(
                            "SITE_IMPORT_INVALID_PACKAGE", "局点包解压总大小超限"
                        )
                for name in member_names:
                    parent = name.rpartition("/")[0]
                    while parent:
                        if member_names.get(parent) is False:
                            raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "局点包文件与目录路径冲突")
                        parent = parent.rpartition("/")[0]
                try:
                    if archive.getinfo("manifest.json").file_size > 16 * 1024 * 1024:
                        raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "局点包清单体积超限")
                    manifest_bytes = archive.read("manifest.json")
                    manifest = json.loads(manifest_bytes, object_pairs_hook=_unique_manifest_object)
                except (KeyError, ValueError) as exc:
                    raise SiteStorageError(
                        "SITE_IMPORT_INVALID_PACKAGE", "局点包缺少有效 manifest"
                    ) from exc
                if not isinstance(manifest, dict):
                    raise SiteStorageError(
                        "SITE_IMPORT_INVALID_PACKAGE", "局点包 manifest 格式无效"
                    )
                if manifest.get("manifest_integrity") or "manifest.sha256" in archive.namelist():
                    if (manifest.get("manifest_integrity") != "sha256-sidecar-v1"
                            or "manifest.sha256" not in archive.namelist()
                            or archive.getinfo("manifest.sha256").file_size > 65
                            or archive.read("manifest.sha256").strip() != hashlib.sha256(manifest_bytes).hexdigest().encode("ascii")):
                        raise SiteStorageError("SITE_IMPORT_CHECKSUM_FAILED", "局点包清单发生变化")
                if manifest.get("format") == "netconsole-lightweight-package":
                    return self._inspect_lightweight_package(
                        archive,
                        manifest,
                        infos,
                        total,
                        package,
                        validate_extension=validate_extension,
                    )
                try:
                    version = int(manifest.get("format_version") or 0)
                except (TypeError, ValueError) as exc:
                    raise SiteStorageError(
                        "SITE_IMPORT_INVALID_PACKAGE", "局点包版本格式无效"
                    ) from exc
                if manifest.get("format") != PACKAGE_FORMAT or version not in {
                    1,
                    2,
                    PACKAGE_FORMAT_VERSION,
                }:
                    raise SiteStorageError(
                        "SITE_IMPORT_VERSION_UNSUPPORTED", "不支持的局点包版本"
                    )
                package_type = (
                    FULL_MIGRATION
                    if version == 1
                    else str(manifest.get("package_type") or "")
                )
                if package_type not in PACKAGE_TYPES:
                    raise SiteStorageError(
                        "SITE_IMPORT_VERSION_UNSUPPORTED", "数据包类型不受支持"
                    )
                expected_profile = package_profile_for_type(package_type)
                declared_profile = manifest.get("package_profile")
                if declared_profile is not None and str(declared_profile) != expected_profile:
                    raise SiteStorageError(
                        "SITE_IMPORT_INVALID_PACKAGE", "局点包 profile 与类型不一致"
                    )
                expected_suffix = (
                    ".ncresult"
                    if package_type == COLLECTION_RETURN
                    else ".zip"
                    if package_type == LIGHTWEIGHT
                    else ".ncsite"
                )
                if validate_extension and package.suffix.casefold() != expected_suffix:
                    raise SiteStorageError(
                        "SITE_IMPORT_INVALID_PACKAGE",
                        f"{package_type} 数据包扩展名应为 {expected_suffix}",
                    )
                plain_full = (
                    package_type == FULL_MIGRATION
                    and version == PACKAGE_FORMAT_VERSION
                    and manifest.get("encrypted") is False
                    and manifest.get("contains_credentials") is True
                )
                secure_lightweight = (
                    package_type == LIGHTWEIGHT
                    and version == PACKAGE_FORMAT_VERSION
                    and manifest.get("package_profile")
                    == package_profile_for_type(LIGHTWEIGHT)
                    and manifest.get("encrypted") is False
                    and manifest.get("contains_credentials") is True
                    and manifest.get("device_passwords_included") is True
                    and manifest.get("credentials_encrypted") is True
                    and isinstance(manifest.get("credential_envelope"), dict)
                    and manifest["credential_envelope"].get("path") == _LIGHTWEIGHT_CREDENTIALS_PATH
                    and manifest["credential_envelope"].get("scheme") == "password-aesgcm-scrypt-v1"
                )
                engineering = manifest.get("ap_design_engineering")
                engineering_lightweight = (
                    package_type == LIGHTWEIGHT and version == PACKAGE_FORMAT_VERSION
                    and manifest.get("package_profile") == package_profile_for_type(LIGHTWEIGHT)
                    and manifest.get("encrypted") is False
                    and manifest.get("contains_credentials") is False
                    and manifest.get("device_passwords_included") is False
                    and isinstance(engineering, dict) and engineering.get("schema_version") in (2, MIGRATION_SCHEMA_VERSION)
                )
                engineering_package = engineering_lightweight or secure_lightweight
                if (
                    version == PACKAGE_FORMAT_VERSION
                    and package_type == FULL_MIGRATION
                    and not plain_full
                ):
                    raise SiteStorageError(
                        "SITE_IMPORT_INVALID_PACKAGE",
                        "v4 完整迁移包必须原样包含凭据且不得加密",
                    )
                if package_type == LIGHTWEIGHT and not (secure_lightweight or engineering_lightweight):
                    raise SiteStorageError(
                        "SITE_IMPORT_INVALID_PACKAGE",
                        "不支持的轻量迁移包结构、版本或凭据声明",
                    )
                if not plain_full and not secure_lightweight:
                    if manifest.get("contains_credentials") is not False:
                        raise SiteStorageError(
                            "SITE_IMPORT_INVALID_PACKAGE",
                            "只有 v4 完整迁移包可以包含凭据",
                        )
                payload_summary = {
                    "file_count": len(infos),
                    "total_bytes": total,
                }
                checksums = manifest.get("checksums")
                if not isinstance(checksums, dict):
                    raise SiteStorageError(
                        "SITE_IMPORT_INVALID_PACKAGE", "局点包缺少 checksum"
                    )
                if package_type == LIGHTWEIGHT:
                    self._validate_current_lightweight_package(
                        archive,
                        manifest,
                        infos,
                        checksums,
                        engineering_only=engineering_lightweight,
                    )
                    if not all(isinstance(manifest.get(key), str) and manifest[key].strip()
                               for key in ("site_id", "site_uuid", "site_name", "package_id")):
                        raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "轻量包缺少局点或迁移包身份")
                for name, expected in checksums.items():
                    _validate_archive_name(str(name))
                    try:
                        with archive.open(str(name)) as member:
                            actual = hashlib.file_digest(member, "sha256").hexdigest()
                    except KeyError as exc:
                        raise SiteStorageError(
                            "SITE_IMPORT_CHECKSUM_FAILED", "局点包文件缺失"
                        ) from exc
                    if actual != str(expected):
                        raise SiteStorageError(
                            "SITE_IMPORT_CHECKSUM_FAILED", "局点包完整性校验失败"
                        )
                if engineering_package and _TERMINAL_PROFILE in checksums:
                    _validate_lightweight_terminal_profile(archive)
                for record in manifest.get("portable_files", []) if engineering_package else ():
                    if record["status"] == "included" and record["kind"] in {"trackside_workbook", "historical_workbook"}:
                        try:
                            with archive.open(record["path"]) as stream:
                                _check_xlsx_archive(stream)
                        except (OSError, KeyError, ValueError, zipfile.BadZipFile, RuntimeError) as exc:
                            raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "轻量包内的 Excel 工作簿格式无效") from exc
                if engineering_package and engineering.get("schema_version") == MIGRATION_SCHEMA_VERSION:
                    from netconsole.services.lightweight_site_database import validate_migration_database

                    self.paths.temp_dir.mkdir(parents=True, exist_ok=True)
                    try:
                        with tempfile.TemporaryDirectory(prefix="lightweight-verify-", dir=self.paths.temp_dir) as temporary:
                            candidate = Path(temporary) / "devices.db"
                            with archive.open("site/db/devices.db") as src, candidate.open("wb") as dst:
                                shutil.copyfileobj(src, dst)
                            validate_migration_database(candidate, manifest)
                            _validate_lightweight_asset_references(candidate, manifest)
                        if manifest.get("file_sizes") != {name: archive.getinfo(name).file_size for name in checksums}:
                            raise ValueError("文件大小与清单不一致")
                    except (ValueError, KeyError, TypeError, AttributeError, sqlite3.Error) as exc:
                        raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "轻量包白名单、快照或数据完整性校验失败") from exc
                table_preferences: dict[str, object] = {}
                if manifest.get("table_preferences_path") == _LIGHTWEIGHT_TABLE_PREFERENCES:
                    try:
                        table_preferences = _normalize_table_preferences(
                            json.loads(archive.read(_LIGHTWEIGHT_TABLE_PREFERENCES))
                        )
                    except (KeyError, json.JSONDecodeError) as exc:
                        raise SiteStorageError(
                            "SITE_IMPORT_INVALID_PACKAGE", "轻量包列设置文件无效"
                        ) from exc
                public = {
                    "site_id": str(manifest.get("site_id") or ""),
                    "site_uuid": str(manifest.get("site_uuid") or ""),
                    "site_name": str(manifest.get("site_name") or ""),
                    "line_name": _read_optional_site_info(
                        manifest.get("line_name")
                    ),
                    "project_type": _read_optional_site_info(
                        manifest.get("project_type")
                    ),
                    "package_type": package_type,
                    "package_id": str(manifest.get("package_id") or ""),
                    "base_revision": int(
                        manifest.get("base_revision")
                        or manifest.get("site_revision")
                        or 1
                    ),
                    "package_profile": str(
                        manifest.get("package_profile")
                        or package_profile_for_type(package_type)
                    ),
                    "file_count": int(payload_summary["file_count"]),
                    "contains_credentials": bool(plain_full or secure_lightweight),
                    "credentials_encrypted": bool(secure_lightweight),
                    "credential_envelope": manifest.get("credential_envelope"),
                    "legacy_lightweight_credentials_excluded": engineering_lightweight,
                    "lightweight_missing_domains": (
                        ["organization", "ap_design"] if engineering_lightweight and not engineering else []
                    ),
                    "encrypted": False,
                    "credential_reentry_count": max(
                        0, int(manifest.get("credential_reentry_count") or 0)
                    ),
                    "conflict_count": 0,
                    "conflicts": [],
                    "invalid_count": 0,
                    "estimated_additional_bytes": int(payload_summary["total_bytes"]),
                    "can_import": True,
                    "table_preferences": table_preferences,
                    "app_version": str(manifest.get("app_version") or ""),
                    "included_domains": manifest.get("included_domains", []),
                    "trackside_snapshot": manifest.get("trackside_snapshot"),
                    "portable_files": manifest.get("portable_files", []),
                }
                if (secure_lightweight or engineering_lightweight) and "ap_design_engineering" in manifest:
                    engineering = manifest["ap_design_engineering"]
                    accepted_engineering_versions = (
                        (2, MIGRATION_SCHEMA_VERSION)
                        if engineering_lightweight
                        else (MIGRATION_SCHEMA_VERSION,)
                    )
                    if not isinstance(engineering, dict) or engineering.get("schema_version") not in accepted_engineering_versions:
                        raise SiteStorageError("SITE_IMPORT_UNSUPPORTED", "不支持的 AP 工程轻量包版本")
                    public["ap_design_engineering"] = engineering
                    if target_site_id:
                        target = self.paths.sites_dir / validate_site_id(target_site_id)
                        if target.exists():
                            metadata = self.sites.manager.load_site_metadata(target.name)
                            reason = ""
                            if metadata.get("site_uuid") != public["site_uuid"]:
                                reason = "目标局点稳定 ID 与迁移包不一致"
                            elif engineering_package:
                                already_applied = (
                                    secure_lightweight
                                    and metadata.get("last_lightweight_package_id") == public["package_id"]
                                )
                                if already_applied:
                                    public["engineering_merge"] = {
                                        "inserts": 0,
                                        "updates": 0,
                                        "conflicts": [],
                                        "unmatched_ap_refs": [],
                                        "publications": [],
                                        "new_files": 0,
                                        "preview_token": "already-applied",
                                    }
                                else:
                                    from netconsole.services.lightweight_site_database import merge_engineering

                                    try:
                                        new_files = _check_existing_lightweight_business_files(target, manifest)
                                    except SiteStorageError as exc:
                                        public.update(can_import=False, conflict_count=1, engineering_conflict_reason=str(exc))
                                        return public
                                    with tempfile.TemporaryDirectory(prefix="engineering-preview-", dir=self.paths.temp_dir) as temporary:
                                        incoming = Path(temporary) / "engineering.db"
                                        with archive.open("site/db/devices.db") as src, incoming.open("wb") as dst:
                                            shutil.copyfileobj(src, dst)
                                        preview = merge_engineering(
                                            incoming, target / "db" / "devices.db", apply=False,
                                            package_id=str(public["package_id"]),
                                            migration=engineering.get("schema_version") == MIGRATION_SCHEMA_VERSION,
                                        )
                                    if manifest.get("portable_files"):
                                        preview["database_preview_token"] = preview["preview_token"]
                                        preview["preview_token"] = _lightweight_file_preview_token(
                                            preview["preview_token"], manifest, new_files,
                                        )
                                    public.update(engineering_merge={**preview, "new_files": len(new_files)},
                                                  conflict_count=len(preview["conflicts"]))
                                    if preview["conflicts"]:
                                        reason = str(preview["conflicts"][0])
                            elif metadata.get("last_lightweight_package_id") != public["package_id"]:
                                reason = "目标局点已有资料，需核对不同迁移包的工程关系"
                            if reason:
                                public.update(can_import=False, conflict_count=1, engineering_conflict_reason=reason)
                if package_type == COLLECTION_RETURN:
                    return {
                        **public,
                        **SiteSyncService(
                            self.paths, self.sites
                        ).inspect_return_package(
                            package,
                            manifest,
                            target_site_id=target_site_id,
                        ),
                    }
                if package_type == LIGHTWEIGHT and _verified_lightweight_manifest is not None:
                    _verified_lightweight_manifest.update(manifest)
                return public
        except zipfile.BadZipFile as exc:
            raise SiteStorageError(
                "SITE_IMPORT_INVALID_PACKAGE", "局点包不是有效 ZIP"
            ) from exc

    @staticmethod
    def _validate_current_lightweight_package(
        archive: zipfile.ZipFile,
        manifest: dict[str, object],
        infos: list[zipfile.ZipInfo],
        checksums: dict[object, object],
        *,
        engineering_only: bool = False,
    ) -> None:
        names = {
            info.filename
            for info in infos
            if not info.is_dir()
        }
        required_files = manifest.get("required_files")
        if not isinstance(required_files, list) or {
            str(value) for value in required_files
        } != set(_LIGHTWEIGHT_REQUIRED_FILES):
            raise SiteStorageError(
                "SITE_IMPORT_INVALID_PACKAGE", "轻量包缺少可恢复核心文件声明"
            )
        for required in _LIGHTWEIGHT_REQUIRED_FILES:
            if required not in names:
                raise SiteStorageError(
                    "SITE_IMPORT_INVALID_PACKAGE", "轻量包缺少可恢复核心文件"
                )

        structural = {"manifest.json", "checksums.json", "README.txt", "manifest.sha256"}
        optional_payload = {_LIGHTWEIGHT_TABLE_PREFERENCES}
        payload_names = names - structural
        allowed_prefixes = ("site/", *(_LIGHTWEIGHT_COMPONENT_PREFIXES.values()))
        for name in payload_names:
            if _LIGHTWEIGHT_FORBIDDEN_PARTS.intersection(
                part.casefold() for part in name.split("/")
            ):
                raise SiteStorageError(
                    "SITE_IMPORT_INVALID_PACKAGE",
                    "轻量包包含禁止的日志、历史或运行时数据",
                )
            if (
                name not in optional_payload
                and name != _LIGHTWEIGHT_CREDENTIALS_PATH
                and not name.startswith(allowed_prefixes)
            ):
                raise SiteStorageError(
                    "SITE_IMPORT_INVALID_PACKAGE", "轻量包包含未声明的文件"
                )

        table_preferences_path = manifest.get("table_preferences_path")
        if table_preferences_path not in {None, _LIGHTWEIGHT_TABLE_PREFERENCES}:
            raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "轻量包列设置路径无效")
        if table_preferences_path == _LIGHTWEIGHT_TABLE_PREFERENCES and _LIGHTWEIGHT_TABLE_PREFERENCES not in payload_names:
            raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "轻量包列设置文件缺失")
        if _LIGHTWEIGHT_TABLE_PREFERENCES in payload_names:
            try:
                _normalize_table_preferences(json.loads(archive.read(_LIGHTWEIGHT_TABLE_PREFERENCES)))
            except (KeyError, json.JSONDecodeError) as exc:
                raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "轻量包列设置文件无效") from exc

        expected_components = () if engineering_only else _LIGHTWEIGHT_COMPONENTS
        component_paths = manifest.get("component_paths")
        if not isinstance(component_paths, dict) or set(component_paths) != set(
            expected_components
        ):
            raise SiteStorageError(
                "SITE_IMPORT_INVALID_PACKAGE", "轻量包缺少完整业务模块声明"
            )
        if len({str(path) for path in component_paths.values()}) != len(
            expected_components
        ):
            raise SiteStorageError(
                "SITE_IMPORT_INVALID_PACKAGE", "轻量包业务模块不能共用同一文件"
            )
        for component in expected_components:
            path = component_paths.get(component)
            prefix = _LIGHTWEIGHT_COMPONENT_PREFIXES[component]
            if not isinstance(path, str) or not path.startswith(prefix):
                raise SiteStorageError(
                    "SITE_IMPORT_INVALID_PACKAGE", "轻量包业务模块路径无效"
                )
            _validate_archive_name(path)
            if path not in payload_names:
                raise SiteStorageError(
                    "SITE_IMPORT_INVALID_PACKAGE", "轻量包业务模块文件缺失"
                )
            try:
                inventory = json.loads(archive.read(path))
            except (KeyError, json.JSONDecodeError) as exc:
                raise SiteStorageError(
                    "SITE_IMPORT_INVALID_PACKAGE", "轻量包业务模块清单无效"
                ) from exc
            if component == "ground_unattended":
                valid_inventory = (
                    isinstance(inventory, dict)
                    and inventory.get("schema_version") == 1
                    and inventory.get("status") in {"included", "not_configured"}
                    and isinstance(inventory.get("tables"), dict)
                    and not set(inventory["tables"]) - set(_GROUND_CONFIG_TABLES)
                )
            else:
                valid_inventory = (
                    isinstance(inventory, dict)
                    and inventory.get("schema_version") == 1
                    and inventory.get("module") == component
                    and inventory.get("status") == "included"
                    and isinstance(inventory.get("tables"), dict)
                )
            if not valid_inventory:
                raise SiteStorageError(
                    "SITE_IMPORT_INVALID_PACKAGE", "轻量包业务模块清单与声明不一致"
                )

        if not engineering_only:
            envelope = manifest.get("credential_envelope")
            if (
                not isinstance(envelope, dict)
                or envelope.get("path") != _LIGHTWEIGHT_CREDENTIALS_PATH
                or envelope.get("scheme") != "password-aesgcm-scrypt-v1"
                or not isinstance(envelope.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", envelope["sha256"])
                or not isinstance(envelope.get("size_bytes"), int)
                or envelope["size_bytes"] <= 0
                or _LIGHTWEIGHT_CREDENTIALS_PATH not in payload_names
                or envelope["sha256"] != checksums.get(_LIGHTWEIGHT_CREDENTIALS_PATH)
                or envelope["size_bytes"] != archive.getinfo(_LIGHTWEIGHT_CREDENTIALS_PATH).file_size
            ):
                raise SiteStorageError(
                    "SITE_IMPORT_INVALID_PACKAGE", "轻量包缺少有效的设备凭据安全封装"
                )

        expected_payload_names = set(_LIGHTWEIGHT_REQUIRED_FILES) | {
            str(path) for path in component_paths.values()
        }
        if not engineering_only:
            expected_payload_names.add(_LIGHTWEIGHT_CREDENTIALS_PATH)
        if _LIGHTWEIGHT_TABLE_PREFERENCES in payload_names:
            expected_payload_names.add(_LIGHTWEIGHT_TABLE_PREFERENCES)
        expected_payload_names.update(_validated_lightweight_business_paths(manifest, checksums))
        if payload_names != expected_payload_names:
            raise SiteStorageError(
                "SITE_IMPORT_INVALID_PACKAGE", "轻量包包含未声明的文件"
            )

        if set(str(name) for name in checksums) != payload_names:
            raise SiteStorageError(
                "SITE_IMPORT_CHECKSUM_FAILED", "轻量包 checksum 清单与内容不一致"
            )
        try:
            checksum_file = json.loads(archive.read("checksums.json"))
        except (KeyError, json.JSONDecodeError) as exc:
            raise SiteStorageError(
                "SITE_IMPORT_INVALID_PACKAGE", "轻量包缺少有效 checksum 清单"
            ) from exc
        if checksum_file != checksums:
            raise SiteStorageError(
                "SITE_IMPORT_CHECKSUM_FAILED", "轻量包 checksum 清单不一致"
            )

    @staticmethod
    def _inspect_lightweight_package(
        archive: zipfile.ZipFile,
        manifest: dict[str, object],
        infos: list[zipfile.ZipInfo],
        total: int,
        package: Path,
        *,
        validate_extension: bool,
    ) -> dict[str, object]:
        package_type = str(manifest.get("package_type") or "")
        if package_type != LIGHTWEIGHT or (
            validate_extension and package.suffix.casefold() != ".zip"
        ):
            raise SiteStorageError(
                "SITE_IMPORT_INVALID_PACKAGE", "轻量包类型或扩展名无效"
            )
        required_prefixes = (
            "device-management/",
            "ac-management/",
            "trackside-ap-business/",
            "rail-transit-base-data/",
        )
        names = {info.filename.rstrip("/") for info in infos}
        for prefix in required_prefixes:
            if not any(name.startswith(prefix) for name in names):
                raise SiteStorageError(
                    "SITE_IMPORT_INVALID_PACKAGE", "轻量包缺少业务模块导出"
                )
        forbidden_parts = {
            "logs",
            "history",
            "raw",
            "backup",
            "backups",
            "cache",
            "runtime",
            "credentials",
            "token",
        }
        for name in names:
            if name == "manifest.json":
                continue
            if forbidden_parts.intersection(part.casefold() for part in name.split("/")):
                raise SiteStorageError(
                    "SITE_IMPORT_INVALID_PACKAGE", "轻量包包含禁止的日志、历史或运行时数据"
                )
        checksums = manifest.get("checksums")
        if not isinstance(checksums, dict) or not checksums:
            raise SiteStorageError(
                "SITE_IMPORT_INVALID_PACKAGE", "轻量包缺少 checksum"
            )
        for name, expected in checksums.items():
            _validate_archive_name(str(name))
            try:
                actual = hashlib.sha256(archive.read(str(name))).hexdigest()
            except KeyError as exc:
                raise SiteStorageError(
                    "SITE_IMPORT_CHECKSUM_FAILED", "轻量包文件缺失"
                ) from exc
            if actual != str(expected):
                raise SiteStorageError(
                    "SITE_IMPORT_CHECKSUM_FAILED", "轻量包完整性校验失败"
                )
        if manifest.get("contains_credentials") is not True or manifest.get("device_passwords_included") is not True:
            raise SiteStorageError(
                "SITE_IMPORT_INVALID_PACKAGE", "轻量包必须明确标记设备连接凭据"
            )
        return {
            "site_id": str(manifest.get("site_id") or ""),
            "site_uuid": str(manifest.get("site_uuid") or ""),
            "site_name": str(manifest.get("site_name") or ""),
            "line_name": _read_optional_site_info(manifest.get("line_name")),
            "project_type": _read_optional_site_info(manifest.get("project_type")),
            "package_type": LIGHTWEIGHT,
            "package_id": str(manifest.get("package_id") or ""),
            "base_revision": int(manifest.get("base_revision") or 1),
            "file_count": len(infos),
            "contains_credentials": True,
            "device_passwords_included": True,
            "encrypted": False,
            "credential_reentry_count": 0,
            "conflict_count": 0,
            "conflicts": [],
            "invalid_count": 0,
            "estimated_additional_bytes": total,
            "can_import": False,
        }

    @_with_site_package_operation_lease
    def import_site(
        self,
        package: Path,
        *,
        site_id: str | None = None,
        display_name: str | None = None,
        replace_site_id: str | None = None,
        credential_password: str = "",
        raw_only: bool = False,
        conflict_resolutions: list[dict[str, object]] | None = None,
        authorization_token: str = "",
        engineering_preview_token: str = "",
        check_cancel: Callable[[], None] | None = None,
    ) -> dict[str, object]:
        try:
            require_site_operation(
                self.paths.data_root, "SITE_IMPORT", authorization_token
            )
        except StorageAuthorityError as exc:
            raise SiteStorageError(
                "SITE_OPERATION_AUTHORIZATION_REQUIRED", str(exc)
            ) from exc
        verified_lightweight_manifest: dict[str, object] = {}
        info = self.inspect_package(
            package,
            target_site_id=site_id or replace_site_id,
            _verified_lightweight_manifest=verified_lightweight_manifest,
        )
        if not bool(info.get("can_import")):
            if info.get("engineering_conflict_reason"):
                raise SiteStorageError("SITE_IMPORT_CONFLICT", str(info["engineering_conflict_reason"]))
            raise SiteStorageError(
                "SITE_IMPORT_UNSUPPORTED", "该数据包仅支持检查，不能直接恢复为局点"
            )
        manifest = verified_lightweight_manifest or self._read_manifest(package)
        package_type = str(info.get("package_type") or FULL_MIGRATION)
        table_preferences = info.get("table_preferences")
        if not isinstance(table_preferences, dict):
            table_preferences = {}
        if package_type == COLLECTION_RETURN:
            return SiteSyncService(self.paths, self.sites).import_return_package(
                Path(package).resolve(),
                manifest,
                target_site_id=site_id or replace_site_id,
                raw_only=raw_only,
                conflict_resolutions=conflict_resolutions or [],
            )
        original_id = validate_site_id(str(info["site_id"]))
        wanted_id = validate_site_id(site_id or replace_site_id or original_id)
        name = validate_display_name(
            display_name or str(info["site_name"]) or wanted_id
        )
        registry_preimage = self.sites.registry.raw_record(wanted_id)
        replacement = (
            self.sites.registry.get(replace_site_id) if replace_site_id else None
        )
        target = (
            replacement.root_path
            if replacement is not None
            else self.paths.sites_dir / wanted_id
        )
        if target.exists() and info.get("credentials_encrypted"):
            metadata = self.sites.manager.load_site_metadata(target.name)
            if metadata.get("last_lightweight_package_id") == manifest["package_id"]:
                return self._site_import_result(
                    wanted_id,
                    name,
                    package_type,
                    False,
                    0,
                    table_preferences=table_preferences,
                )
        if (
            not (site_id or replace_site_id)
            and target.exists()
            and info.get("ap_design_engineering")
            and not info.get("credentials_encrypted")
        ):
            confirmed_manifest: dict[str, object] = {}
            info = self.inspect_package(package, target_site_id=wanted_id, _verified_lightweight_manifest=confirmed_manifest)
            if confirmed_manifest != verified_lightweight_manifest:
                raise SiteStorageError("SITE_IMPORT_CHECKSUM_FAILED", "轻量包文件在预检后发生变化")
            if not info.get("can_import"):
                raise SiteStorageError("SITE_IMPORT_CONFLICT", str(info.get("engineering_conflict_reason") or "目标局点无法合并"))
        backup: Path | None = None
        replacement_journal: Path | None = None
        staging = self.paths.temp_dir / "site-import-staging" / uuid.uuid4().hex
        with storage_lock(self.paths, "site-import"):
            try:
                if check_cancel and package_type == LIGHTWEIGHT:
                    check_cancel()
                staging.mkdir(parents=True)
                if package_type == LIGHTWEIGHT:
                    _extract_verified_lightweight_payload(Path(package).resolve(), staging, manifest, check_cancel=check_cancel)
                else:
                    _extract_outer_package(Path(package).resolve(), staging)
                imported_root = staging / "site"
                imported_database = imported_root / "db" / "devices.db"
                reentry_count = 0
                engineering = info.get("ap_design_engineering") or {}
                if check_cancel and package_type == LIGHTWEIGHT:
                    check_cancel()
                if engineering.get("schema_version") in (2, MIGRATION_SCHEMA_VERSION):
                    from netconsole.services.lightweight_site_database import merge_engineering

                    if target.exists():
                        metadata = self.sites.manager.load_site_metadata(target.name)
                        if metadata.get("site_uuid") != info["site_uuid"]:
                            raise SiteStorageError("SITE_IMPORT_CONFLICT", "目标局点稳定 ID 与迁移包不一致")
                        new_files = _check_existing_lightweight_business_files(target, manifest)
                        inspected_merge = info.get("engineering_merge", {})
                        if not engineering_preview_token and (inspected_merge.get("inserts") or inspected_merge.get("updates") or new_files):
                            raise SiteStorageError("SITE_IMPORT_CONFLICT", "请先预览并确认工程资料变更")
                        expected_preview = engineering_preview_token or str(inspected_merge.get("preview_token") or "")
                        if manifest.get("portable_files"):
                            database_preview = str(inspected_merge.get("database_preview_token") or "")
                            if expected_preview != _lightweight_file_preview_token(database_preview, manifest, new_files):
                                raise SiteStorageError("SITE_IMPORT_CONFLICT", "预览后的目标工程数据或文件已变化，请重新检查")
                            expected_preview = database_preview
                        journal = self.staging_lifecycle.begin_lightweight_merge(target, new_files) if new_files else None

                        def publish_assets(connection: sqlite3.Connection) -> None:
                            if check_cancel:
                                check_cancel()
                            try:
                                self.staging_lifecycle.publish_lightweight_files(journal, imported_root)
                            except (OSError, ValueError) as exc:
                                raise SiteStorageError(
                                    "SITE_IMPORT_ASSET_PUBLISH_FAILED", "新增迁移文件无法发布，数据库变更未提交",
                                ) from exc
                            connection.execute(
                                "INSERT INTO rail_infra_relation_audit(audit_id,site_id,operation,payload_json,created_at) "
                                "VALUES (?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
                                (journal.stem, target.name, LIGHTWEIGHT_ASSET_COMMIT, json.dumps({"package_id": manifest["package_id"]})),
                            )

                        try:
                            preview = merge_engineering(
                                imported_database, target / "db" / "devices.db", apply=True,
                                package_id=str(manifest["package_id"]),
                                expected_preview=expected_preview,
                                migration=engineering.get("schema_version") == MIGRATION_SCHEMA_VERSION,
                                before_commit=publish_assets if journal else None,
                            )
                        finally:
                            if journal is not None:
                                self.staging_lifecycle.reconcile_lightweight_merge(journal)
                        if preview["conflicts"]:
                            raise SiteStorageError("SITE_IMPORT_CONFLICT", str(preview["conflicts"][0]))
                        _remove_temporary_directory(staging)
                        return {
                            **self._site_import_result(wanted_id, name, package_type, False, 0, table_preferences=table_preferences),
                            "engineering_merge": preview,
                        }
                    # Build a local database, importing only the engineering tables.
                    incoming = staging / "engineering.db"
                    imported_database.replace(incoming)
                    Database(imported_database).initialize()
                    preview = merge_engineering(
                        incoming, imported_database, apply=True, package_id=str(manifest["package_id"]),
                        migration=engineering.get("schema_version") == MIGRATION_SCHEMA_VERSION,
                    )
                    if preview["conflicts"]:
                        raise SiteStorageError("SITE_IMPORT_CONFLICT", str(preview["conflicts"][0]))
                if target.exists() and info.get("ap_design_engineering"):
                    from netconsole.services.lightweight_site_database import engineering_difference

                    metadata = self.sites.manager.load_site_metadata(target.name)
                    if metadata.get("last_lightweight_package_id") != manifest["package_id"]:
                        raise SiteStorageError("SITE_IMPORT_CONFLICT", "目标局点已存在，请核对工程关系后合并")
                    difference = engineering_difference(imported_database, target / "db" / "devices.db")
                    if difference:
                        raise SiteStorageError("SITE_IMPORT_CONFLICT", f"目标局点工程数据已变化：{difference}")
                    _remove_temporary_directory(staging)
                    return self._site_import_result(wanted_id, name, package_type, False, 0, table_preferences=table_preferences)
                if imported_database.is_file():
                    if package_type == LIGHTWEIGHT and bool(info.get("credentials_encrypted")):
                        if len(str(credential_password or "")) < 8:
                            raise SiteStorageError(
                                "SITE_IMPORT_CREDENTIAL_PASSWORD_REQUIRED",
                                "请输入 AP 工程轻量包密码",
                            )
                        _restore_lightweight_credentials(
                            imported_database,
                            staging / _LIGHTWEIGHT_CREDENTIALS_PATH,
                            package_id=str(manifest["package_id"]),
                            password=credential_password,
                        )
                    connection = sqlite3.connect(imported_database)
                    try:
                        if (
                            package_type == FULL_MIGRATION
                            and bool(info.get("contains_credentials"))
                        ) or (
                            package_type == LIGHTWEIGHT
                            and bool(info.get("credentials_encrypted"))
                        ):
                            repair_device_credential_states(connection)
                        else:
                            if info.get("legacy_lightweight_credentials_excluded"):
                                connection.execute("PRAGMA secure_delete=ON")
                            reentry_count = sanitize_device_credentials_for_package(
                                connection,
                                infer_missing=(
                                    (package_type == LIGHTWEIGHT and bool(info.get("contains_credentials")))
                                    or "credential_reentry_count" not in manifest
                                    or int(
                                        manifest.get("credential_reentry_count") or 0
                                    )
                                    > 0
                                ),
                            )
                        connection.commit()
                        if info.get("legacy_lightweight_credentials_excluded"):
                            connection.execute("VACUUM")
                    finally:
                        connection.close()
                    Database(imported_database).initialize()
                    connection = sqlite3.connect(imported_database)
                    try:
                        _rebind_device_group_scope(
                            connection,
                            target_scope=target.name,
                            manifest=manifest,
                        )
                        connection.commit()
                    finally:
                        connection.close()
                    ApIdentityQueryService(Database(imported_database)).rebuild_index(
                        "site_package_import_staging"
                    )
                    if package_type == LIGHTWEIGHT and bool(info.get("credentials_encrypted")):
                        with sqlite3.connect(imported_database) as connection:
                            device_ids = {
                                str(row[0])
                                for row in connection.execute(
                                    "SELECT device_uuid FROM devices"
                                )
                            }
                        ground_path = (
                            manifest.get("component_paths", {})
                            .get("ground_unattended")
                        )
                        if isinstance(ground_path, str):
                            _restore_ground_unattended_config(
                                imported_root,
                                staging / ground_path,
                                site_id=wanted_id,
                                device_ids=device_ids,
                            )
                    # Legacy repository context managers finish transactions but
                    # can leave unreachable SQLite handles in a reference cycle.
                    # Release them before Windows atomically publishes staging.
                    gc.collect()
                _quick_check_site(imported_root)
                _finalize_site_databases(imported_root)
                if check_cancel and package_type == LIGHTWEIGHT:
                    check_cancel()
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    if replace_site_id is None:
                        raise SiteStorageError("SITE_IMPORT_CONFLICT", "目标局点已存在")
                    backup = (
                        self.paths.archive_dir
                        / f"site-import-{target.name}-{uuid.uuid4().hex}"
                    )
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    replacement_journal = (
                        self.staging_lifecycle.begin_site_replacement(
                            target, backup
                        )
                    )
                    _finalize_site_databases(target)
                    _publish_directory(target, backup)
                    self.staging_lifecycle.mark_site_replacement(
                        replacement_journal, "BACKUP_PUBLISHED"
                    )
                    _remove_directory_after_backup(target)
                else:
                    replacement_journal = (
                        self.staging_lifecycle.begin_site_replacement(target, None)
                    )
                _publish_directory(imported_root, target)
                if replacement_journal is not None:
                    self.staging_lifecycle.mark_site_replacement(
                        replacement_journal, "TARGET_PUBLISHED"
                    )
                imported_metadata = self.sites.manager.load_site_metadata(target.name)
                line_name = normalize_optional_site_info(
                    manifest.get("line_name")
                    if "line_name" in manifest
                    else imported_metadata.get("line_name"),
                    field_name="线路名称",
                )
                project_type = normalize_optional_site_info(
                    manifest.get("project_type")
                    if "project_type" in manifest
                    else imported_metadata.get("system_type"),
                    field_name="项目类型",
                )
                self.sites.manager.save_site_metadata(
                    target.name,
                    {
                        "display_name": name,
                        "line_name": line_name or "",
                        "system_type": project_type or "",
                        **({"last_lightweight_package_id": manifest["package_id"]} if info.get("ap_design_engineering") else {}),
                    },
                )
                if package_type == FIELD_COLLECTION:
                    SiteSyncService(self.paths, self.sites).record_field_baseline(
                        target, manifest
                    )
                registry_expected: dict[str, object] = {
                    "site_id": wanted_id,
                    "display_name": name,
                    "relative_path": target.resolve()
                    .relative_to(self.paths.data_root.resolve())
                    .as_posix(),
                    "remark": "imported",
                }
                if line_name is not None:
                    registry_expected["line_name"] = line_name
                if project_type is not None:
                    registry_expected["project_type"] = project_type
                if replacement_journal is not None:
                    self.staging_lifecycle.bind_site_replacement_registry(
                        replacement_journal,
                        site_id=wanted_id,
                        preimage=registry_preimage,
                        expected=registry_expected,
                    )
                self.sites.registry.register(
                    SiteRecord(
                        wanted_id,
                        name,
                        target,
                        remark="imported",
                        line_name=line_name,
                        project_type=project_type,
                    )
                )
                if replacement_journal is not None:
                    self.staging_lifecycle.mark_site_replacement(
                        replacement_journal, "APPLICATION_COMMITTED"
                    )
                self.staging_lifecycle.finish_site_replacement(
                    replacement_journal
                )
                return self._site_import_result(
                    wanted_id,
                    name,
                    package_type,
                    backup is not None,
                    reentry_count,
                    table_preferences=table_preferences,
                )
            except (SiteStorageError, BackgroundTaskCancelled):
                if replacement_journal is not None and replacement_journal.exists():
                    self.staging_lifecycle.promote_persisted_registry_commit(
                        replacement_journal
                    )
                    outcome = self.staging_lifecycle.reconcile_site_replacement(
                        replacement_journal
                    )
                    if outcome == "COMMITTED":
                        return self._site_import_result(
                            wanted_id,
                            name,
                            package_type,
                            backup is not None,
                            reentry_count,
                            table_preferences=table_preferences,
                        )
                _remove_temporary_directory(staging)
                raise
            except Exception as exc:
                _remove_temporary_directory(staging)
                if replacement_journal is not None and replacement_journal.exists():
                    self.staging_lifecycle.promote_persisted_registry_commit(
                        replacement_journal
                    )
                    outcome = self.staging_lifecycle.reconcile_site_replacement(
                        replacement_journal
                    )
                    if outcome == "COMMITTED":
                        return self._site_import_result(
                            wanted_id,
                            name,
                            package_type,
                            backup is not None,
                            reentry_count,
                            table_preferences=table_preferences,
                        )
                if isinstance(exc, sqlite3.OperationalError) and (
                    getattr(exc, "sqlite_errorcode", 0) & 0xFF
                ) in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                    raise SiteStorageError("SITE_IMPORT_DATABASE_LOCKED", "目标局点数据库正在写入，请等待其他任务结束后重试") from exc
                raise SiteStorageError(
                    "SITE_IMPORT_FAILED", "局点导入失败，已保留原数据"
                ) from exc
            finally:
                _remove_temporary_directory(staging)

    def _site_import_result(
        self,
        site_id: str,
        display_name: str,
        package_type: str,
        backup_created: bool,
        reentry_count: int,
        table_preferences: dict[str, object] | None = None,
    ) -> dict[str, object]:
        """在导入任务完成前确认 Registry 已刷新且目标可切换。"""

        self.sites.registry.refresh()
        record = self.sites.registry.get(site_id)
        switchable = record.root_path.is_dir() and (
            record.root_path / "db" / "devices.db"
        ).is_file()
        if not switchable:
            raise SiteStorageError(
                "SITE_IMPORT_RUNTIME_REFRESH_FAILED",
                "局点已写入，但运行时 Registry 刷新后目标不可切换",
            )
        return {
            "site_id": site_id,
            "display_name": display_name,
            "package_type": package_type,
            "backup_created": backup_created,
            "requires_credentials": reentry_count > 0,
            "credential_reentry_count": reentry_count,
            "site_registry_refreshed": True,
            "site_switchable": True,
            "registry_revision": self.sites.registry.revision(),
            "table_preferences": table_preferences or {},
        }

    @staticmethod
    def _read_manifest(package: Path) -> dict[str, object]:
        try:
            with zipfile.ZipFile(Path(package).resolve()) as archive:
                value = json.loads(archive.read("manifest.json"))
        except (OSError, KeyError, json.JSONDecodeError, zipfile.BadZipFile) as exc:
            raise SiteStorageError(
                "SITE_IMPORT_INVALID_PACKAGE", "数据包缺少有效 manifest"
            ) from exc
        if not isinstance(value, dict):
            raise SiteStorageError(
                "SITE_IMPORT_INVALID_PACKAGE", "数据包 manifest 格式无效"
            )
        return value


def _default_data_root(paths: PathResolver) -> Path:
    from netconsole.core.runtime_environment import data_root

    return data_root()


def _write_migration_operation(
    staging: Path, status: str, source: Path, destination: Path
) -> None:
    staging.mkdir(parents=True, exist_ok=True)
    common = {"schema_version": 1, "updated_at": _now()}
    _atomic_json(
        staging / "manifest.json",
        {**common, "operation_id": staging.name, "status": status},
    )
    _atomic_json(staging / "source.json", {**common, "data_root": str(source)})
    _atomic_json(staging / "target.json", {**common, "data_root": str(destination)})
    _atomic_json(staging / "status.json", {**common, "status": status})
    lock_path = staging / "operation.lock"
    if not lock_path.exists():
        lock_path.write_text(str(os.getpid()), encoding="ascii")


def _publish_directory(source: Path, destination: Path) -> None:
    """Windows 不允许 os.replace 目录时，使用同卷 rename，再退回 move。"""
    try:
        os.replace(source, destination)
        return
    except (OSError, PermissionError):
        pass
    try:
        os.rename(source, destination)
        return
    except (OSError, PermissionError):
        pass
    if destination.exists():
        raise SiteStorageError("SITE_STORAGE_UNAVAILABLE", "目标目录无法原子发布")
    # Windows may keep a SQLite WAL handle open briefly. Registry publication
    # still happens only after the complete copy; the staging cleanup is best effort.
    shutil.copytree(source, destination, copy_function=shutil.copyfile)
    shutil.rmtree(source, ignore_errors=True)


def _remove_directory_after_backup(path: Path) -> None:
    for _attempt in range(20):
        if not path.exists():
            return
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return
        time.sleep(0.05)
    raise SiteStorageError(
        "SITE_STORAGE_UNAVAILABLE",
        "原局点已完成备份，但目录仍被占用，未发布导入数据",
    )


def _remove_temporary_directory(path: Path) -> None:
    for _attempt in range(20):
        if not path.exists():
            return
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return
        time.sleep(0.05)


def _publish_data_root(source: Path, destination: Path) -> None:
    """Publish a complete data root by same-volume rename only.

    The caller creates `<data-root>.staging-<id>` beside the selected root, so
    no partially copied tree can become the configured root.  A fallback copy
    would violate that invariant and is intentionally refused.
    """

    last_error: OSError | None = None
    for _attempt in range(20):
        for publish in (os.replace, os.rename):
            try:
                publish(source, destination)
                return
            except (OSError, PermissionError) as exc:
                last_error = exc
        # SQLite connections opened for the final integrity check can retain a
        # Windows directory handle briefly after close.  Retrying preserves the
        # atomic same-volume publish invariant without falling back to copying.
        time.sleep(0.05)
    raise SiteStorageError(
        "DATA_ROOT_MIGRATION_FAILED", "无法原子发布新的数据根"
    ) from last_error


def _rewrite_migrated_storage_manifest(payload: Path, destination: Path) -> None:
    """Keep the copied manifest bound to the root that will be published.

    Updating the manifest while it is still in sibling staging prevents a
    successfully published migration from being rejected on its first startup
    because it still names the source root.
    """

    manifest_path = payload / "config" / "storage-manifest.json"
    if not manifest_path.is_file():
        return
    try:
        value = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("manifest must be an object")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise SiteStorageError(
            "DATA_ROOT_MIGRATION_FAILED", "storage-manifest.json 无效，无法迁移"
        ) from exc
    value["data_root"] = str(destination)
    _atomic_json(manifest_path, value)


def _directory_size(root: Path) -> int:
    total = 0
    for item in root.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
            except OSError:
                continue
    return total


def _quick_check_site(root: Path) -> None:
    for database in _site_database_paths(root):
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(database)
            result = connection.execute("PRAGMA quick_check").fetchone()
        except sqlite3.DatabaseError as exc:
            raise SiteStorageError(
                "SITE_MIGRATION_FAILED", "SQLite 完整性检查失败"
            ) from exc
        finally:
            if connection is not None:
                connection.close()
        if not result or str(result[0]).lower() != "ok":
            raise SiteStorageError("SITE_MIGRATION_FAILED", "SQLite 完整性检查失败")


def _quick_check_site_tree(root: Path) -> None:
    if root.exists():
        _quick_check_site(root)


def _finalize_site_databases(root: Path) -> None:
    """Checkpoint WAL files before a Windows directory publish."""
    for database in _site_database_paths(root):
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(database, timeout=5)
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            connection.execute("PRAGMA journal_mode=DELETE")
        except sqlite3.DatabaseError:
            continue
        finally:
            if connection is not None:
                connection.close()
        for suffix in ("-wal", "-shm"):
            try:
                (database.parent / f"{database.name}{suffix}").unlink(missing_ok=True)
            except OSError:
                pass
    time.sleep(0.02)


def _site_database_paths(root: Path) -> Iterator[Path]:
    for item in root.rglob("*"):
        if item.is_file() and is_sqlite_database_path(item):
            yield item


def _safe_site_files(
    root: Path,
    *,
    include_full_sync_authority: bool = False,
) -> Iterator[Path]:
    for item in root.rglob("*"):
        if not item.is_file():
            continue
        relative_path = item.relative_to(root)
        relative_parts = {part.casefold() for part in relative_path.parts}
        sensitive_parts = relative_parts & _SENSITIVE_PARTS
        if include_full_sync_authority and _is_full_migration_sync_authority(
            relative_path
        ):
            sensitive_parts.discard("sync")
        if (
            sensitive_parts
            or item.name.endswith((".tmp", ".lock", ".part", "-wal", "-shm"))
            or ".db-" in item.name
            or _is_excluded_online_mr_package_file(relative_path)
        ):
            continue
        yield item


def _is_full_migration_sync_authority(relative_path: Path) -> bool:
    parts = tuple(part.casefold() for part in relative_path.parts)
    return parts == ("sync", "wps_sync.sqlite") or (
        len(parts) >= 3
        and parts[:2] in {
            ("sync", "baselines"),
            ("sync", "imports"),
        }
    )


def _is_excluded_online_mr_package_file(relative_path: Path) -> bool:
    parts = tuple(part.casefold() for part in relative_path.parts)
    if (
        len(parts) < 7
        or parts[:3] != ("files", "rail_transit", "online_mr")
        or parts[4] != "sessions"
    ):
        return False
    session_relative = parts[6:]
    return (
        session_relative[:1] == ("view",)
        or session_relative == ("parsed", "online_diagnosis.sqlite.upgrading")
        or session_relative == ("parsed", "online_diagnosis.upgrade.json")
        or session_relative
        == ("parsed", "retired", "online_diagnosis.previous.sqlite")
    )


def _copy_sanitized_database(source: Path, target: Path) -> int:
    target.parent.mkdir(parents=True, exist_ok=True)
    source_connection = _open_export_source_database(source)
    target_connection = sqlite3.connect(target)
    try:
        source_connection.backup(target_connection)
        count = sanitize_device_credentials_for_package(target_connection)
        target_connection.commit()
        return count
    finally:
        target_connection.close()
        source_connection.close()


def _device_group_contract(database: Path) -> dict[str, object]:
    if not database.is_file():
        return {
            "schema_version": 1,
            "scope_ids": [],
            "group_count": 0,
            "grouped_device_count": 0,
            "orphan_group_reference_count": 0,
            "definitions_sha256": _relation_digest([]),
            "membership_sha256": _relation_digest([]),
        }
    connection = sqlite3.connect(database)
    try:
        connection.row_factory = sqlite3.Row
        return _device_group_contract_from_connection(connection)
    finally:
        connection.close()


def _device_group_contract_from_connection(
    connection: sqlite3.Connection,
) -> dict[str, object]:
    tables = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    if not {"devices", "device_groups"} <= tables:
        return {
            "schema_version": 1,
            "scope_ids": [],
            "group_count": 0,
            "grouped_device_count": 0,
            "orphan_group_reference_count": 0,
            "definitions_sha256": _relation_digest([]),
            "membership_sha256": _relation_digest([]),
        }
    group_rows = connection.execute(
        "SELECT id, site_id, name, sort_order, created_at, updated_at "
        "FROM device_groups ORDER BY id"
    ).fetchall()
    membership_rows = connection.execute(
        "SELECT device_uuid, group_id FROM devices "
        "WHERE group_id IS NOT NULL ORDER BY device_uuid"
    ).fetchall()
    orphan_count = int(
        connection.execute(
            "SELECT COUNT(*) FROM devices d LEFT JOIN device_groups g ON g.id=d.group_id "
            "WHERE d.group_id IS NOT NULL AND g.id IS NULL"
        ).fetchone()[0]
    )
    definitions = [
        [
            int(row["id"]),
            str(row["name"] or ""),
            int(row["sort_order"] or 0),
            str(row["created_at"] or ""),
            str(row["updated_at"] or ""),
        ]
        for row in group_rows
    ]
    memberships = [
        [str(row["device_uuid"] or ""), int(row["group_id"])]
        for row in membership_rows
    ]
    return {
        "schema_version": 1,
        "scope_ids": sorted(
            {
                str(row["site_id"] or "")
                for row in group_rows
            }
        ),
        "group_count": len(group_rows),
        "grouped_device_count": len(membership_rows),
        "orphan_group_reference_count": orphan_count,
        "definitions_sha256": _relation_digest(definitions),
        "membership_sha256": _relation_digest(memberships),
    }


def _relation_digest(rows: list[object]) -> str:
    payload = json.dumps(
        rows,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _rebind_device_group_scope(
    connection: sqlite3.Connection,
    *,
    target_scope: str,
    manifest: dict[str, object],
) -> dict[str, object]:
    connection.row_factory = sqlite3.Row
    before = _device_group_contract_from_connection(connection)
    relation_summary = manifest.get("relation_summary")
    has_site_scope = "site_scope" in manifest
    has_relation_summary = "relation_summary" in manifest
    if has_site_scope != has_relation_summary:
        raise SiteStorageError(
            "SITE_IMPORT_RELATION_MANIFEST_INVALID",
            "局点包中的来源作用域与关系摘要必须同时存在",
            details={"relation": "device_groups"},
        )
    if relation_summary is not None and not isinstance(relation_summary, dict):
        raise SiteStorageError(
            "SITE_IMPORT_RELATION_MANIFEST_INVALID",
            "局点包中的关系摘要格式无效",
            details={"relation": "device_groups", "field": "relation_summary"},
        )
    expected_value = (
        relation_summary.get("device_groups")
        if isinstance(relation_summary, dict)
        else None
    )
    if has_relation_summary and expected_value is None:
        raise SiteStorageError(
            "SITE_IMPORT_RELATION_MANIFEST_INVALID",
            "局点包缺少设备分组关系摘要",
            details={"relation": "device_groups", "field": "device_groups"},
        )
    if expected_value is not None and not isinstance(expected_value, dict):
        raise SiteStorageError(
            "SITE_IMPORT_RELATION_MANIFEST_INVALID",
            "局点包中的设备分组关系摘要格式无效",
            details={"relation": "device_groups", "field": "device_groups"},
        )
    expected = dict(expected_value or {})
    if expected:
        if not (
            type(expected.get("schema_version")) is int
            and expected["schema_version"] == 1
        ):
            raise SiteStorageError(
                "SITE_IMPORT_RELATION_SCHEMA_UNSUPPORTED",
                "局点包中的设备分组关系版本不受支持",
                details={
                    "relation": "device_groups",
                    "schema_version": expected.get("schema_version"),
                },
            )
        if not (
            isinstance(expected.get("scope_ids"), list)
            and all(isinstance(value, str) for value in expected["scope_ids"])
            and all(
                type(expected.get(field)) is int
                and int(expected[field]) >= 0
                for field in (
                    "group_count",
                    "grouped_device_count",
                    "orphan_group_reference_count",
                )
            )
            and all(
                isinstance(expected.get(field), str)
                and re.fullmatch(r"[0-9a-f]{64}", str(expected[field])) is not None
                for field in ("definitions_sha256", "membership_sha256")
            )
        ):
            raise SiteStorageError(
                "SITE_IMPORT_RELATION_MANIFEST_INVALID",
                "局点包中的设备分组关系摘要字段无效",
                details={"relation": "device_groups"},
            )
        for field in (
            "scope_ids",
            "group_count",
            "grouped_device_count",
            "orphan_group_reference_count",
            "definitions_sha256",
            "membership_sha256",
        ):
            if before.get(field) != expected.get(field):
                raise SiteStorageError(
                    "SITE_IMPORT_RELATION_MISMATCH",
                    "局点包中的设备分组关系与 manifest 不一致",
                    details={"relation": "device_groups", "field": field},
                )
    site_scope = manifest.get("site_scope")
    if site_scope is not None:
        if not (
            isinstance(site_scope, dict)
            and type(site_scope.get("schema_version")) is int
            and site_scope["schema_version"] == 1
        ):
            raise SiteStorageError(
                "SITE_IMPORT_SITE_SCOPE_UNSUPPORTED",
                "局点包中的来源作用域版本不受支持",
                details={"field": "site_scope"},
            )
        source_scope = site_scope.get("source_directory_name")
        if not isinstance(source_scope, str) or not source_scope:
            raise SiteStorageError(
                "SITE_IMPORT_SITE_SCOPE_INVALID",
                "局点包中的来源物理目录名无效",
                details={"field": "source_directory_name"},
            )
        before_scope_ids = [str(value) for value in before["scope_ids"]]
        if (
            len(before_scope_ids) == 1
            and before_scope_ids[0]
            and before_scope_ids[0] != source_scope
        ):
            raise SiteStorageError(
                "SITE_IMPORT_SITE_SCOPE_MISMATCH",
                "设备分组作用域与局点包来源物理目录不一致",
                details={
                    "source_directory_name": source_scope,
                    "group_scope": before_scope_ids[0],
                },
            )
    if int(before["orphan_group_reference_count"]) > 0:
        raise SiteStorageError(
            "SITE_IMPORT_RELATION_INVALID",
            "局点包存在找不到分组定义的设备关系，已停止导入",
            details={
                "relation": "device_groups",
                "orphan_count": int(before["orphan_group_reference_count"]),
            },
        )
    scope_ids = [str(value) for value in before["scope_ids"]]
    if len(scope_ids) > 1:
        raise SiteStorageError(
            "SITE_IMPORT_RELATION_SCOPE_CONFLICT",
            "局点包包含多个设备分组作用域，无法安全重绑定",
            details={"relation": "device_groups", "scope_ids": scope_ids},
        )
    if scope_ids and scope_ids[0] != target_scope:
        connection.execute(
            "UPDATE device_groups SET site_id=? WHERE COALESCE(site_id, '')=?",
            (target_scope, scope_ids[0]),
        )
    after = _device_group_contract_from_connection(connection)
    for field in (
        "group_count",
        "grouped_device_count",
        "orphan_group_reference_count",
        "definitions_sha256",
        "membership_sha256",
    ):
        if before[field] != after[field]:
            raise SiteStorageError(
                "SITE_IMPORT_RELATION_REBIND_FAILED",
                "设备分组作用域重绑定未通过无损校验",
                details={"relation": "device_groups", "field": field},
            )
    if int(after["group_count"]) and after["scope_ids"] != [target_scope]:
        raise SiteStorageError(
            "SITE_IMPORT_RELATION_REBIND_FAILED",
            "设备分组作用域未绑定到目标局点",
            details={"relation": "device_groups"},
        )
    return after


def _copy_database_snapshot(source: Path, target: Path) -> None:
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SiteStorageError(
            "SITE_DB_SNAPSHOT_FAILED",
            "SQLite 快照目录创建失败",
            details={"target_parent": str(target.parent)},
        ) from exc
    source_connection = _open_export_source_database(source)
    try:
        target_connection = sqlite3.connect(target)
    except (OSError, sqlite3.Error) as exc:
        source_connection.close()
        raise SiteStorageError(
            "SITE_DB_SNAPSHOT_FAILED",
            "SQLite 快照数据库创建失败",
            details={"target_path": str(target.resolve())},
        ) from exc
    try:
        source_connection.backup(target_connection)
        target_connection.commit()
    finally:
        target_connection.close()
        source_connection.close()


def _validate_export_source_database(source: Path) -> None:
    connection = _open_export_source_database(source)
    try:
        connection.execute("PRAGMA schema_version").fetchone()
    except sqlite3.Error as exc:
        raise SiteStorageError(
            "SITE_DB_OPEN_FAILED",
            "当前局点数据库无法读取",
            details=_export_source_details(source),
        ) from exc
    finally:
        connection.close()


def _open_export_source_database(source: Path) -> sqlite3.Connection:
    candidate = Path(source).expanduser()
    details = _export_source_details(candidate)
    if candidate.is_symlink() or not candidate.is_file():
        raise SiteStorageError(
            "SITE_DB_NOT_FOUND",
            "当前局点设备数据库不存在",
            details=details,
        )
    resolved = candidate.resolve()
    try:
        connection = sqlite3.connect(
            f"{resolved.as_uri()}?mode=ro",
            uri=True,
            timeout=30,
        )
    except (OSError, sqlite3.Error) as exc:
        raise SiteStorageError(
            "SITE_DB_OPEN_FAILED",
            "当前局点数据库无法打开",
            details=details,
        ) from exc
    return connection


def _export_source_details(source: Path) -> dict[str, object]:
    resolved = Path(source).expanduser().resolve()
    return {
        "source_db": str(resolved),
        "source_parent": str(resolved.parent),
        "source_exists": resolved.is_file(),
        "source_parent_exists": resolved.parent.is_dir(),
    }


_TRACKSIDE_WORKBOOK_DIR = "site/files/rail_transit/trackside_ap/migration"
_HISTORICAL_WORKBOOK_DIR = "site/files/rail_transit/trackside_ap/history-workbooks"
_TERMINAL_PROFILE = "site/files/terminal/migration-display-profile.json"
_DRAWING_EXTENSIONS = {".dwg", ".dxf", ".pdf", ".png", ".jpg", ".jpeg"}


def _validate_lightweight_terminal_profile(archive: zipfile.ZipFile) -> None:
    try:
        if archive.getinfo(_TERMINAL_PROFILE).file_size > 16 * 1024:
            raise ValueError("terminal profile too large")
        settings = json.loads(archive.read(_TERMINAL_PROFILE))
        if not isinstance(settings, dict) or set(settings) != set(TERMINAL_DISPLAY_FIELDS):
            raise ValueError("unexpected terminal profile fields")
        for field in ("foreground", "background", "cursor_color"):
            if not re.fullmatch(r"#[a-fA-F0-9]{6}", str(settings[field])):
                raise ValueError("invalid terminal color")
        if settings["schema_version"] != 1 or type(settings["font_size"]) is not int:
            raise ValueError("invalid terminal profile version")
        if not isinstance(settings["font_family"], str) or not re.fullmatch(r"[\w\s.-]{1,120}", settings["font_family"]):
            raise ValueError("invalid terminal font")
        if settings["encoding"] not in {"utf-8", "gbk", "ansi", "big5", "gb2312", "gb18030"}:
            raise ValueError("invalid terminal encoding")
    except (TypeError, ValueError) as exc:
        raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "终端显示配置包含不支持的字段或格式") from exc


def _lightweight_drawing_references(database: Path) -> set[tuple[str, str, str, str]]:
    references = set()
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        if not conn.execute("SELECT 1 FROM sqlite_schema WHERE name='rail_ap_design_version' AND type='table'").fetchone():
            return references
        for project_id, version_id, data in conn.execute(
            "SELECT project_id, id, data_json FROM rail_ap_design_version"
        ):
            for drawing in json.loads(data).get("project_engineering", {}).get("drawings", []):
                reference = str(drawing.get("reference") or "").strip().replace("\\", "/")
                if Path(reference).suffix.lower() in _DRAWING_EXTENSIONS | {".xlsx"}:
                    references.add((project_id, version_id, str(drawing.get("id") or ""), reference))
    return references


def _validate_lightweight_asset_references(database: Path, manifest: dict) -> None:
    if "portable_files" not in manifest:
        return
    expected = {
        (project, version, attachment, reference if reference.startswith("files/") else None)
        for project, version, attachment, reference in _lightweight_drawing_references(database)
        if Path(reference).suffix.lower() != ".xlsx" or manifest.get("historical_workbooks_schema") == 1
    }
    recorded = {
        (item.get("project_id"), item.get("version_id"), item.get("attachment_id"), item.get("original_relative_path"))
        for item in manifest["portable_files"] if item.get("kind") == "drawing"
        or (item.get("kind") == "historical_workbook" and item.get("origin") == "design_reference")
    }
    if recorded != expected or sum(item["kind"] == "trackside_workbook" for item in manifest["portable_files"]) != 1:
        raise ValueError("迁移文件清单与业务引用不一致")


def _stage_lightweight_terminal_profile(paths: PathResolver, root: Path) -> dict | None:
    from netconsole.services.terminal_settings import TerminalSettingsService

    terminal = TerminalSettingsService(paths)
    if not terminal.settings_path.is_file() or _has_reparse_ancestor(terminal.settings_path, stop=paths.data_root):
        return None
    settings = terminal.settings()
    destination = root / _TERMINAL_PROFILE
    _atomic_json(destination, {field: settings[field] for field in TERMINAL_DISPLAY_FIELDS})
    return {"kind": "terminal_display", "status": "included", "path": _TERMINAL_PROFILE,
            "file_name": destination.name, "sha256": _sha256(destination), "size_bytes": destination.stat().st_size}


def _stage_lightweight_business_files(
    root: Path, source: Path, site_id: str, display_name: str, metadata: dict, snapshot: dict,
    *, historical_workbooks: tuple[Path, ...] = (), check_cancel: Callable[[], None] | None = None,
) -> list[dict]:
    from netconsole.services.trackside_ap_export_service import export_trackside_ap_business_from_database

    records: list[dict] = []
    database = root / "site/db/devices.db"
    for project_id, version_id, attachment_id, reference in sorted(_lightweight_drawing_references(database)):
        kind = "historical_workbook" if Path(reference).suffix.lower() == ".xlsx" else "drawing"
        record = {"kind": kind, "status": "external", "project_id": project_id,
                  "version_id": version_id, "attachment_id": attachment_id}
        if kind == "historical_workbook":
            record.update(origin="design_reference", source_site_id=site_id)
        if reference.startswith("files/"):
            name = _validate_archive_name("site/" + reference)
            _validate_lightweight_asset_name(name, kind)
            original = source / reference
            record.update(status="missing", original_relative_path=reference, file_name=original.name)
            if not _has_reparse_ancestor(original, stop=source) and original.is_file():
                destination = root / name
                if not destination.exists():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    _copy_stable_data_root_file(original, destination)
                if kind == "historical_workbook":
                    _validate_historical_workbook(destination)
                record.update(status="included", path=name, sha256=_sha256(destination),
                              size_bytes=destination.stat().st_size)
                if kind == "historical_workbook":
                    record["file_version"] = record["sha256"]
        records.append(record)
    if len(historical_workbooks) > 12:
        raise SiteStorageError("SITE_EXPORT_WORKBOOK_INVALID", "一次最多选择十二个历史工作簿")
    for selected in dict.fromkeys(historical_workbooks):
        if check_cancel:
            check_cancel()
        if (not selected.is_absolute() or str(selected).startswith(("\\\\", "//"))
                or _has_reparse_ancestor(selected, stop=Path(selected.anchor))):
            raise SiteStorageError("SITE_EXPORT_WORKBOOK_INVALID", "历史工作簿必须是明确选择的本地文件")
        digest = _validate_historical_workbook(selected)
        name = f"{_HISTORICAL_WORKBOOK_DIR}/{digest}/{selected.name}"
        _validate_lightweight_asset_name(name, "historical_workbook")
        destination = root / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            _copy_stable_data_root_file(selected, destination)
        if _sha256(destination) != digest:
            raise SiteStorageError("SITE_EXPORT_WORKBOOK_INVALID", "历史工作簿在打包期间发生变化")
        records.append({"kind": "historical_workbook", "status": "included", "origin": "user_selected",
                        "source_site_id": site_id, "file_version": digest, "file_name": selected.name,
                        "path": name, "sha256": digest, "size_bytes": destination.stat().st_size})
    if check_cancel:
        check_cancel()
    # The canonical renderer can initialize derived indexes. Give it a copy
    # of the projection, keeping the packaged SQLite snapshot byte-stable.
    projected_copy = root.parent / "workbook-projection.db"
    shutil.copyfile(database, projected_copy)
    revision = snapshot["business_revision"]
    name = f"{_TRACKSIDE_WORKBOOK_DIR}/{revision}.xlsx"
    output = root / name
    try:
        result = export_trackside_ap_business_from_database(
            database_path=projected_copy, site_name=site_id, output_path=output,
            tmp_path=root.parent / "workbook.xlsx.tmp",
            scope_context={**metadata, "site_name": display_name},
        )
    finally:
        # Some legacy readers leave SQLite handles in unreachable cycles.
        gc.collect()
    records.append({
        "kind": "trackside_workbook", "status": "included", "path": name,
        "file_name": output.name, "size_bytes": output.stat().st_size, "sha256": _sha256(output),
        "source_site_id": site_id, "database_revision": revision,
        "workbook_revision": result["export_revision"], "row_count": result["row_count"],
        "business_content_sha256": result["content_sha256"],
    })
    return records


def _validate_historical_workbook(path: Path) -> str:
    try:
        if path.suffix.casefold() != ".xlsx" or not path.is_file() or path.stat().st_size > 256 * 1024 * 1024:
            raise ValueError("invalid historical workbook file")
        _check_xlsx_archive(path)
        return _sha256(path)
    except (SiteStorageError, OSError, KeyError, ValueError, zipfile.BadZipFile, RuntimeError) as exc:
        raise SiteStorageError("SITE_EXPORT_WORKBOOK_INVALID", "历史工作簿必须是可读取的普通 XLSX 文件") from exc


def _check_xlsx_archive(source) -> None:
    with zipfile.ZipFile(source) as workbook:
        entries = workbook.infolist()
        names = {_validate_archive_name(item.orig_filename).rstrip("/").casefold() for item in entries}
        if (len(entries) > 10_000 or len(names) != len(entries)
                or not {"[content_types].xml", "xl/workbook.xml"} <= names
                or any("vbaproject" in name or name.startswith("xl/macrosheets/") for name in names)
                or sum(item.file_size for item in entries) > 512 * 1024 * 1024
                or any(_is_symlink(item) or item.flag_bits & 1
                       or (item.file_size > 16 * 1024 * 1024 and item.file_size > 1000 * max(1, item.compress_size))
                       for item in entries)
                or any(workbook.getinfo(name).file_size > 1024 * 1024
                       for name in ("[Content_Types].xml", "xl/workbook.xml"))):
            raise ValueError("unsupported workbook contents")
        types = workbook.read("[Content_Types].xml").lower()
        if b"macroenabled" in types or b"spreadsheetml.sheet.main+xml" not in types:
            raise ValueError("unsupported workbook content type")
        for name, tag in (("[Content_Types].xml", "Types"), ("xl/workbook.xml", "workbook")):
            data = workbook.read(name)
            if b"<!doctype" in data.replace(b"\x00", b"").lower():
                raise ValueError("XLSX metadata contains a document type")
            try:
                if ElementTree.fromstring(data).tag.rsplit("}", 1)[-1] != tag:
                    raise ValueError("invalid XLSX metadata root")
            except ElementTree.ParseError as exc:
                raise ValueError("invalid XLSX metadata XML") from exc
        if workbook.testzip() is not None:
            raise ValueError("XLSX zip member CRC check failed")


def _validate_lightweight_asset_name(name: str, kind: str) -> None:
    parts = name.split("/")
    if (name != _validate_archive_name(name) or not name.startswith("site/files/")
            or any(_INVALID_NAME_RE.search(part) or part.endswith((".", " "))
                   or part.split(".")[0].upper() in _RESERVED_NAMES for part in parts)
            or _LIGHTWEIGHT_FORBIDDEN_PARTS.intersection(part.lower() for part in parts)
            or (kind == "drawing" and Path(name).suffix.lower() not in _DRAWING_EXTENSIONS)
            or (kind == "historical_workbook" and Path(name).suffix.lower() != ".xlsx")):
        raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "轻量包附件路径或文件类型不受支持")


def _validated_lightweight_business_paths(manifest: dict, checksums: dict) -> set[str]:
    records = manifest.get("portable_files", [])
    if "portable_files" in manifest and (
        (manifest.get("ap_design_engineering") or {}).get("schema_version") != MIGRATION_SCHEMA_VERSION
        or manifest.get("manifest_integrity") != "sha256-sidecar-v1"
    ):
        raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "轻量包附件格式与迁移版本不一致")
    if not isinstance(records, list) or len(records) > _MAX_PACKAGE_FILES:
        raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "轻量包附件清单无效")
    paths = set()
    normalized_paths = set()
    for record in records:
        if not isinstance(record, dict) or record.get("kind") not in {"drawing", "trackside_workbook", "terminal_display", "historical_workbook"}:
            raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "轻量包附件清单无效")
        kind = record["kind"]
        if (kind == "drawing" or kind == "historical_workbook" and record.get("origin") == "design_reference") and record.get("status") in {"external", "missing"} and "path" not in record:
            continue
        name = record.get("path")
        if record.get("status") != "included" or not isinstance(name, str):
            raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "轻量包附件缺少文件路径")
        _validate_lightweight_asset_name(name, kind)
        if name.casefold() in normalized_paths:
            raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "轻量包附件路径冲突")
        normalized_paths.add(name.casefold())
        if kind == "trackside_workbook":
            revision = record.get("database_revision")
            snapshot = manifest.get("trackside_snapshot") or {}
            if (not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{64}", revision)
                    or revision != snapshot.get("business_revision")
                    or record.get("source_site_id") != manifest.get("site_id")
                    or not re.fullmatch(r"[a-f0-9]{64}", str(record.get("workbook_revision")))
                    or name != f"{_TRACKSIDE_WORKBOOK_DIR}/{revision}.xlsx"):
                raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "轨旁 AP 工作簿与数据库快照版本不一致")
        elif kind == "terminal_display":
            if name != _TERMINAL_PROFILE:
                raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "终端显示配置位置无效")
        elif kind == "historical_workbook":
            origin = record.get("origin")
            digest = record.get("sha256")
            if (record.get("source_site_id") != manifest.get("site_id")
                    or record.get("file_version") != digest
                    or record.get("file_name") != Path(name).name
                    or origin not in {"design_reference", "user_selected"}
                    or (origin == "design_reference" and name != f"site/{record.get('original_relative_path')}")
                    or (origin == "user_selected" and name != f"{_HISTORICAL_WORKBOOK_DIR}/{digest}/{Path(name).name}")):
                raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "历史工作簿的局点、路径或版本不一致")
        elif name != f"site/{record.get('original_relative_path')}":
            raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "图纸文件与原始路径不一致")
        if (not re.fullmatch(r"[a-f0-9]{64}", str(record.get("sha256")))
                or checksums.get(name) != record["sha256"]
                or (manifest.get("file_sizes") or {}).get(name) != record.get("size_bytes")):
            raise SiteStorageError("SITE_IMPORT_CHECKSUM_FAILED", "轻量包附件完整性校验失败")
        paths.add(name)
    return paths


def _lightweight_file_preview_token(database_token: str, manifest: dict, new_files: dict) -> str:
    payload = (database_token, manifest["checksums"], new_files)
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _check_existing_lightweight_business_files(target: Path, manifest: dict) -> dict[str, str]:
    additions = {}
    for record in manifest.get("portable_files", []):
        if record["status"] != "included":
            continue
        relative = record["path"].removeprefix("site/")
        existing = target / relative
        if _has_reparse_ancestor(existing, stop=target) or (existing.exists() and not existing.is_file()):
            raise SiteStorageError("SITE_IMPORT_CONFLICT", "目标局点的工作簿或图纸路径不可用")
        if not existing.exists():
            additions[relative] = record["sha256"]
            if record["kind"] == "trackside_workbook":
                checksum = existing.with_suffix(".sha256")
                if _has_reparse_ancestor(checksum, stop=target) or checksum.exists():
                    raise SiteStorageError("SITE_IMPORT_CONFLICT", "目标局点的轨旁 AP 工作簿校验文件已存在")
                additions[str(Path(relative).with_suffix(".sha256").as_posix())] = hashlib.sha256(
                    (record["sha256"] + "\n").encode("ascii")
                ).hexdigest()
            continue
        if record["kind"] == "trackside_workbook":
            checksum = existing.with_suffix(".sha256")
            if (_has_reparse_ancestor(checksum, stop=target) or not checksum.is_file()
                    or checksum.stat().st_size > 65 or checksum.read_bytes().strip() != _sha256(existing).encode("ascii")):
                raise SiteStorageError("SITE_IMPORT_CONFLICT", "目标局点的轨旁 AP 工作簿校验失败")
        elif _sha256(existing) != record["sha256"]:
            raise SiteStorageError("SITE_IMPORT_CONFLICT", "目标局点的图纸或终端显示配置有差异，请先核对文件")
    return additions


def _extract_verified_lightweight_payload(
    package: Path, target: Path, manifest: dict, *, check_cancel: Callable[[], None] | None = None,
) -> None:
    """Publish only site files that match the original inspection."""
    try:
        with zipfile.ZipFile(package) as archive:
            business_files = _validated_lightweight_business_paths(manifest, manifest["checksums"])
            component_paths = manifest.get("component_paths") or {}
            extra_files = {
                str(path) for path in component_paths.values()
            }
            if manifest.get("credentials_encrypted") is True:
                extra_files.add(_LIGHTWEIGHT_CREDENTIALS_PATH)
            for name in (*_LIGHTWEIGHT_REQUIRED_FILES, *sorted(extra_files), *sorted(business_files)):
                member = archive.getinfo(name)
                if member.file_size > _MAX_SINGLE_FILE_BYTES:
                    raise ValueError("package member too large")
                destination = target / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, destination.open("w+b") as output:
                    digest = hashlib.sha256()
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        if check_cancel:
                            check_cancel()
                        output.write(chunk)
                        digest.update(chunk)
                    if digest.hexdigest() != manifest["checksums"][name]:
                        raise ValueError("package member changed")
                if name.startswith(f"{_TRACKSIDE_WORKBOOK_DIR}/"):
                    destination.with_suffix(".sha256").write_bytes((manifest["checksums"][name] + "\n").encode("ascii"))
    except OSError as exc:
        raise SiteStorageError("SITE_IMPORT_STAGE_IO_FAILED", "轻量包文件读取或暂存写入失败，未发布局点") from exc
    except (KeyError, ValueError, zipfile.BadZipFile) as exc:
        raise SiteStorageError("SITE_IMPORT_CHECKSUM_FAILED", "轻量包文件在预检后发生变化") from exc


def _extract_outer_package(package: Path, target: Path) -> None:
    with zipfile.ZipFile(package) as archive:
        for info in archive.infolist():
            name = _validate_archive_name(info.filename)
            destination = (target / name).resolve()
            if not _relative_inside(target, destination):
                raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "局点包路径越界")
            if info.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, destination.open("wb") as output:
                    shutil.copyfileobj(source, output)


def _copy_tree_snapshot(
    source: Path, destination: Path, *, check_cancel: Callable[[], None] | None = None
) -> None:
    if _is_reparse_or_symlink(source):
        raise SiteStorageError(
            "DATA_ROOT_MIGRATION_REPARSE_POINT",
            "数据根包含符号链接或 Reparse Point，无法安全迁移",
            details={"path": str(source)},
        )
    destination.mkdir(parents=True, exist_ok=True)
    for item in _iter_data_root_snapshot_entries(source):
        if check_cancel:
            check_cancel()
        relative = item.relative_to(source)
        target = destination / relative
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if item.suffix.casefold() in {".db", ".sqlite", ".sqlite3"}:
            source_connection = sqlite3.connect(
                f"{item.resolve().as_uri()}?mode=ro", uri=True, timeout=30
            )
            target_connection = sqlite3.connect(target)
            try:
                source_connection.backup(target_connection)
            finally:
                target_connection.close()
                source_connection.close()
        else:
            _copy_stable_data_root_file(item, target)


def _copy_stable_data_root_file(source: Path, destination: Path) -> None:
    source_before = source.stat()
    shutil.copy2(source, destination)
    source_after = source.stat()
    if (
        source_before.st_size != source_after.st_size
        or source_before.st_mtime_ns != source_after.st_mtime_ns
        or source_before.st_ino != source_after.st_ino
    ):
        raise SiteStorageError(
            "DATA_ROOT_MIGRATION_SOURCE_CHANGED",
            "迁移期间源文件发生变化，请停止写入后重试",
            details={"path": str(source)},
        )


def _raise_data_root_walk_error(error: OSError) -> None:
    raise SiteStorageError(
        "DATA_ROOT_MIGRATION_SOURCE_UNREADABLE",
        "数据根包含无法读取的目录，迁移已停止",
        details={"path": str(error.filename or "")},
    ) from error


def _iter_data_root_snapshot_entries(root: Path) -> Iterator[Path]:
    if _is_reparse_or_symlink(root):
        raise SiteStorageError(
            "DATA_ROOT_MIGRATION_REPARSE_POINT",
            "数据根包含符号链接或 Reparse Point，无法安全迁移",
            details={"path": str(root)},
        )
    for current, directories, filenames in os.walk(
        root, followlinks=False, onerror=_raise_data_root_walk_error
    ):
        current_path = Path(current)
        directories.sort()
        filenames.sort()
        retained_directories: list[str] = []
        for name in directories:
            path = current_path / name
            if _is_reparse_or_symlink(path):
                raise SiteStorageError(
                    "DATA_ROOT_MIGRATION_REPARSE_POINT",
                    "数据根包含符号链接或 Reparse Point，无法安全迁移",
                    details={"path": str(path)},
                )
            if name.casefold() in {"cache", "locks", "temp"}:
                continue
            retained_directories.append(name)
            yield path
        directories[:] = retained_directories
        for name in filenames:
            path = current_path / name
            if _is_reparse_or_symlink(path):
                raise SiteStorageError(
                    "DATA_ROOT_MIGRATION_REPARSE_POINT",
                    "数据根包含符号链接或 Reparse Point，无法安全迁移",
                    details={"path": str(path)},
                )
            if (
                name.endswith((".tmp", ".lock", ".part", "-wal", "-shm"))
                or ".db-" in name
            ):
                continue
            yield path


def _build_data_root_migration_manifest(
    payload: Path,
    *,
    operation_id: str,
    source: Path,
    destination: Path,
    started_at: str,
) -> dict[str, object]:
    files: dict[str, dict[str, object]] = {}
    total_bytes = 0
    database_checks: list[dict[str, object]] = []
    sites_root = payload / "sites"
    site_count = sum(1 for item in sites_root.iterdir() if item.is_dir()) if sites_root.is_dir() else 0

    for item in _iter_data_root_snapshot_entries(payload):
        if not item.is_file():
            continue
        relative = item.relative_to(payload).as_posix()
        size = item.stat().st_size
        total_bytes += size
        files[relative] = {"size_bytes": size, "sha256": _sha256(item)}
        if item.suffix.casefold() in {".db", ".sqlite", ".sqlite3"}:
            database_checks.append(_inspect_migrated_database(item, relative))

    return {
        "format": "netconsole-data-root-migration",
        "version": 3,
        "migration_id": operation_id,
        "started_at": started_at,
        "completed_at": _now(),
        "source": str(source),
        "destination": str(destination),
        "application_version": APP_VERSION.removeprefix("v"),
        "site_count": site_count,
        "file_count": len(files),
        "total_bytes": total_bytes,
        "files": files,
        "databases": database_checks,
        "credential_migration": {
            "device_database_credentials": "copied_with_database",
            "dpapi_credentials": "requires_origin_windows_user_context_or_reentry",
        },
    }


def _inspect_migrated_database(path: Path, relative_path: str) -> dict[str, object]:
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(path, timeout=30)
        integrity = connection.execute("PRAGMA quick_check").fetchone()
        if not integrity or str(integrity[0]).casefold() != "ok":
            raise SiteStorageError(
                "DATA_ROOT_MIGRATION_DATABASE_INVALID",
                "迁移后的 SQLite 完整性检查失败",
                details={"path": relative_path},
            )
        tables = [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        row_counts: dict[str, int] = {}
        for table in tables:
            quoted_table = table.replace('"', '""')
            row_counts[table] = int(
                connection.execute(
                    f'SELECT COUNT(*) FROM "{quoted_table}"'
                ).fetchone()[0]
            )
        schema_version = ""
        if "schema_metadata" in tables:
            row = connection.execute(
                "SELECT value FROM schema_metadata WHERE key='schema_version'"
            ).fetchone()
            schema_version = str(row[0]) if row and row[0] is not None else ""
        return {
            "path": relative_path,
            "integrity_check": "ok",
            "user_version": int(connection.execute("PRAGMA user_version").fetchone()[0]),
            "schema_version": schema_version,
            "tables": row_counts,
        }
    except sqlite3.DatabaseError as exc:
        raise SiteStorageError(
            "DATA_ROOT_MIGRATION_DATABASE_INVALID",
            "迁移后的 SQLite 无法读取",
            details={"path": relative_path},
        ) from exc
    finally:
        if connection is not None:
            connection.close()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_archive_name(value: str) -> str:
    name = str(value or "")
    normalized = name.replace("\\", "/")
    directory_entry = normalized.endswith("/")
    logical_name = normalized.rstrip("/") if directory_entry else normalized
    path = Path(logical_name)
    if (
        not logical_name
        or len(logical_name) > 1024
        or logical_name.startswith("/")
        or re.match(r"^[A-Za-z]:", logical_name)
        or logical_name.startswith("//")
        or any(part in {"", ".", ".."} or len(part.encode("utf-16-le")) > 510
               or _INVALID_NAME_RE.search(part) or any(ord(char) < 32 for char in part)
               or part.endswith((".", " ")) or part.split(".")[0].upper() in _RESERVED_NAMES
               for part in logical_name.split("/"))
        or path.is_absolute()
    ):
        raise SiteStorageError("SITE_IMPORT_INVALID_PACKAGE", "局点包包含不安全路径")
    return f"{logical_name}/" if directory_entry else logical_name


def _unique_manifest_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate manifest key")
        result[key] = value
    return result


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    return (info.external_attr >> 16) & 0o170000 == 0o120000


__all__ = [
    "DataRootApplicationService",
    "DataRootSnapshot",
    "SiteApplicationService",
    "SitePackageService",
    "SiteRecord",
    "SiteRegistryRepository",
    "SiteStorageError",
    "storage_lock",
    "validate_display_name",
    "validate_site_id",
]
