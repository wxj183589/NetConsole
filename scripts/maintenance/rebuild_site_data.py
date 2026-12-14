"""安全地发现旧局点资产，并在隔离 DataRoot 重建当前 Schema。

discover 和 validate 只读来源。rebuild 只允许把来源导入
Workspace 的 test-data/NetConsole 隔离运行目录。正式 DataRoot、带有
生产标记的目标和带有未核验 SQLite WAL/SHM 的来源都会 fail closed。
对于整站被其他数据库阻断但某个域数据库独立通过的历史来源，
可通过显式 ``database_paths`` 生成带排除清单的部分迁移；这不等同于整站迁移。
已登记的版本化历史快照可通过显式只读开关导入；当前生产根和 D1211 永不允许。
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from netconsole.core.paths import PathResolver  # noqa: E402
from netconsole.core.database import Database  # noqa: E402
from netconsole.core.site_identity import save_site_metadata  # noqa: E402
from netconsole.core.storage_manifest import prepare_storage_manifest  # noqa: E402
from netconsole.core.ap_design_schema import (  # noqa: E402
    AP_DESIGN_SCHEMA,
    AP_DESIGN_SCHEMA_VERSION,
)
from netconsole.repositories.ground_unattended_repository import (  # noqa: E402
    GroundUnattendedRepository,
)
from netconsole.repositories.ground_arp_repository import GroundArpRepository  # noqa: E402
from netconsole.repositories.history_store import HistoryStore  # noqa: E402
from netconsole.repositories.mesh_catalog_repository import (  # noqa: E402
    MeshCatalogRepository,
)
from netconsole.repositories.mesh_mr_repository import MeshMrRepository  # noqa: E402
from netconsole.repositories.online_mr_diagnosis_repository import (  # noqa: E402
    OnlineMrDiagnosisRepository,
)
from netconsole.repositories.online_mr_task_session_repository import (  # noqa: E402
    OnlineMrTaskSessionRepository,
)
from netconsole.repositories.task_repository import TaskRepository  # noqa: E402
from netconsole.repositories.traffic_run_repository import TrafficRunRepository  # noqa: E402
from netconsole.services.site_storage import SiteApplicationService  # noqa: E402
from netconsole.services.vehicle_mr_online import VehicleMrOnlineStore  # noqa: E402
from netconsole.services.database_upgrade.sqlite_consistency import (  # noqa: E402
    diagnose_sqlite,
)
from scripts.maintenance.legacy_schema_evidence import (  # noqa: E402
    ARCHIVE_ONLY_TABLES,
    audit_database,
)
from scripts.maintenance.raw_registry_migration import (  # noqa: E402
    migrate_registered_raw,
)
from scripts.maintenance.device_inventory_migration import (  # noqa: E402
    DeviceMigrationError,
    migrate_device_database,
)
from scripts.maintenance.rail_infrastructure_migration import (  # noqa: E402
    RailInfrastructureMigrationError,
    migrate_rail_infrastructure,
)


CANONICAL_TEST_ROOT = (REPO_ROOT.parent / "test-data" / "NetConsole").resolve()
HISTORICAL_READONLY_ROOT_NAMES = frozenset(
    {
        "netconsoledata-124",
        "netconsoledata-backup-1.5.23-20261208-2220",
        "netconsoledata.pre-1.5.24-20261209",
    }
)
DATABASE_SUFFIXES = frozenset({".db", ".sqlite", ".sqlite3"})
SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")
RAW_SUFFIXES = frozenset(
    {
        ".bin",
        ".csv",
        ".dat",
        ".gz",
        ".htm",
        ".html",
        ".jpeg",
        ".jpg",
        ".json",
        ".jsonl",
        ".log",
        ".mesh",
        ".ndjson",
        ".pcap",
        ".pcapng",
        ".pdf",
        ".png",
        ".txt",
        ".xml",
        ".xls",
        ".xlsx",
        ".yaml",
        ".yml",
        ".zip",
    }
)
SUPPORTED_DATABASES = {
    "db/devices.db": "device",
    "db/tasks.db": "task",
    "files/rail_transit/ground_unattended/index.sqlite": "ground",
    "files/network_tools/traffic/parsed/traffic_runs.sqlite": "traffic",
}
DOMAIN_PATH_PATTERNS = (
    (re.compile(r"^db/history/catalog\.db$", re.IGNORECASE), "history_catalog"),
    (re.compile(r"^db/history/devices-[^/]+\.db$", re.IGNORECASE), "history_shard"),
    (
        re.compile(r"^files/rail_transit/mr_raw_mesh/catalog\.sqlite$", re.IGNORECASE),
        "mesh_catalog",
    ),
    (
        re.compile(
            r"^files/rail_transit/mr_raw_mesh/[^/]+/(?:parsed/[^/]+\.mesh\.sqlite|mesh\.sqlite)$",
            re.IGNORECASE,
        ),
        "mesh_parsed",
    ),
    (
        re.compile(r"^files/rail_transit/online_mr/parsed/vehicle_mr_online\.sqlite$", re.IGNORECASE),
        "vehicle_mr_online",
    ),
    (
        re.compile(
            r"^files/rail_transit/online_mr/[^/]+/sessions/[^/]+/parsed/online_diagnosis\.sqlite$",
            re.IGNORECASE,
        ),
        "online_mr_parsed",
    ),
)
SOURCE_TABLE_TARGETS = {"ac_fit_ap_metadata": "rail_ap_engineering"}
UPSERT_TABLES = {
    "schema_meta",
    "mesh_catalog_index_state",
    # Each History shard is initialized with the same version metadata.
    "history_storage_metadata",
}
SKIP_METADATA_TABLES = {
    "schema_meta",
    "schema_metadata",
    "task_schema_meta",
    "online_schema_meta",
    "online_mr_task_session_schema",
    "traffic_schema_meta",
    "ground_unattended_schema",
    "rail_ap_design_schema",
    # The latest application rebuilds these projections from AP base data;
    # copying legacy index rows can duplicate entity IDs during startup.
    "ap_identity_entities",
    "ap_identity_mac_aliases",
    "ap_identity_h3c_prefixes",
    "ap_identity_conflicts",
    "ap_identity_index_state",
    "ap_identity_source_state",
}
UPSERT_TABLES.update(
    {
        "device_groups",
        "meta",
        "task_result_storage_rollout",
        "ap_identity_index_state",
        "ap_identity_source_state",
        "device_fact_retention_meta",
        "device_interface_retention_meta",
        "device_lldp_retention_meta",
        "device_optical_retention_meta",
        "fit_ap_lldp_retention_meta",
        "fit_ap_radio_retention_meta",
        "fit_ap_resource_retention_meta",
        "fit_ap_unauthenticated_retention_meta",
        "optical_retention_meta",
        "station_online_summary_retention_meta",
    }
)


class RebuildError(RuntimeError):
    """Raised when a rebuild cannot be proven safe."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _is_reparse(path: Path) -> bool:
    if path.is_symlink():
        return True
    try:
        return bool(path.lstat().st_file_attributes & 0x400)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return False


def _iter_files(root: Path) -> Iterable[Path]:
    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        kept: list[str] = []
        for name in directories:
            child = current_path / name
            if _is_reparse(child):
                raise RebuildError(f"source contains a reparse point: {child}")
            kept.append(name)
        directories[:] = kept
        for name in files:
            path = current_path / name
            if _is_reparse(path):
                raise RebuildError(f"source contains a reparse point: {path}")
            if path.is_file():
                yield path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _hash_for(path: Path, mode: str, kind: str) -> str | None:
    if mode == "none":
        return None
    if mode == "databases" and kind not in {"database", "sidecar"}:
        return None
    return _sha256(path)


def _classify(path: Path) -> str:
    name = path.name.casefold()
    if name.endswith(SIDECAR_SUFFIXES):
        return "sidecar"
    if path.suffix.casefold() in DATABASE_SUFFIXES:
        return "database"
    if path.suffix.casefold() in RAW_SUFFIXES:
        return "raw"
    return "file"


def _source_sites(root: Path) -> list[tuple[str, Path]]:
    resolved = root.resolve(strict=True)
    sites_root = resolved / "sites"
    if sites_root.is_dir():
        sites = [
            (entry.name, entry)
            for entry in sorted(sites_root.iterdir(), key=lambda item: item.name.casefold())
            if entry.is_dir() and not _is_reparse(entry)
        ]
        return sites
    if (resolved / "db").is_dir() or (resolved / "files").is_dir():
        return [(resolved.name, resolved)]
    raise RebuildError(f"source is neither a DataRoot nor a site directory: {resolved}")


def _provenance_root(root: Path) -> Path:
    """Resolve the DataRoot marker when discovery starts at one site."""

    resolved = root.resolve(strict=True)
    if (resolved / "runtime_mode.json").is_file():
        return resolved
    if resolved.parent.name.casefold() == "sites":
        candidate = resolved.parent.parent
        if (candidate / "runtime_mode.json").is_file():
            return candidate
    return resolved


def _source_safety(runtime_marker: Any) -> tuple[str, str]:
    """Return a conservative provenance decision without touching the source."""

    if not isinstance(runtime_marker, dict):
        return "BLOCKED_UNKNOWN_PROVENANCE", "runtime_mode.json is absent or invalid"
    mode = str(runtime_marker.get("mode") or "").strip().casefold()
    if mode == "production":
        return "BLOCKED_PRODUCTION_SOURCE", "production data root is never a migration source"
    if mode not in {"development", "test"}:
        return "BLOCKED_UNKNOWN_PROVENANCE", f"unsupported runtime mode: {mode or '<empty>'}"
    return "PASS", f"explicit runtime mode: {mode}"


def _historical_readonly_source_allowed(source_root: object) -> bool:
    """Allow only named versioned snapshots for an explicit read-only import."""

    try:
        root = Path(str(source_root)).expanduser().resolve()
    except (OSError, ValueError):
        return False
    name = root.name.casefold()
    return (
        name in HISTORICAL_READONLY_ROOT_NAMES
        and name != "netconsoledata-1211"
        and root.drive.casefold() == "d:"
    )


def _sidecars_for(database: Path) -> list[Path]:
    return [
        candidate
        for suffix in SIDECAR_SUFFIXES
        if (candidate := database.with_name(database.name + suffix)).exists()
    ]


def _read_database(database: Path, *, hash_mode: str) -> dict[str, Any]:
    sidecars = _sidecars_for(database)
    result: dict[str, Any] = {
        "path": database.as_posix(),
        "relative_path": "",
        "bytes": database.stat().st_size,
        "sidecars": [
            {
                "path": path.as_posix(),
                "bytes": path.stat().st_size,
            }
            for path in sidecars
        ],
        "sidecar_status": "present_unknown" if sidecars else "none",
    }
    database_hash = _hash_for(database, hash_mode, "database")
    if database_hash is not None:
        result["sha256"] = database_hash
    for sidecar, metadata in zip(sidecars, result["sidecars"]):
        sidecar_hash = _hash_for(sidecar, hash_mode, "sidecar")
        if sidecar_hash is not None:
            metadata["sha256"] = sidecar_hash
    diagnostic = diagnose_sqlite(database)
    result.update(
        {
            key: value
            for key, value in diagnostic.items()
            if key not in {"path", "sidecars"}
        }
    )
    result["consistency_diagnostic"] = diagnostic
    if result.get("migration_status") != "PASS":
        result.setdefault("error", result.get("reason", "SQLite consistency proof failed"))
    return result


def discover(root: Path, *, hash_mode: str = "databases") -> dict[str, Any]:
    resolved = root.resolve(strict=True)
    provenance_root = _provenance_root(resolved)
    source_manifest = provenance_root / "config" / "storage-manifest.json"
    runtime_marker = provenance_root / "runtime_mode.json"
    runtime_mode = (
        json.loads(runtime_marker.read_text(encoding="utf-8"))
        if runtime_marker.is_file()
        else None
    )
    source_safety_status, source_safety_reason = _source_safety(runtime_mode)
    sites: list[dict[str, Any]] = []
    for site_id, site_root in _source_sites(resolved):
        assets: list[dict[str, Any]] = []
        databases: list[dict[str, Any]] = []
        for path in _iter_files(site_root):
            relative = path.relative_to(site_root).as_posix()
            kind = _classify(path)
            asset = {
                "relative_path": relative,
                "kind": kind,
                "bytes": path.stat().st_size,
                "mtime": datetime.fromtimestamp(
                    path.stat().st_mtime, timezone.utc
                ).isoformat(timespec="seconds"),
            }
            digest = _hash_for(path, hash_mode, kind)
            if digest is not None:
                asset["sha256"] = digest
            assets.append(asset)
            if kind == "database":
                database = _read_database(path, hash_mode=hash_mode)
                database["relative_path"] = relative
                database["domain"] = _database_domain(relative)
                if database["domain"] is None and database.get("migration_status") == "PASS":
                    database["migration_status"] = "BLOCKED_UNSUPPORTED_DATABASE"
                databases.append(database)
        source_instance_id = hashlib.sha256(
            json.dumps(
                {
                    "root": str(provenance_root),
                    "site_id": site_id,
                    "manifest_sha256": _sha256(source_manifest)
                    if source_manifest.is_file()
                    else "",
                    "assets": len(assets),
                    "latest_mtime": max(
                        (item["mtime"] for item in assets), default=""
                    ),
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()[:24]
        sites.append(
            {
                "site_id": site_id,
                "source_instance_id": source_instance_id,
                "source_root": str(site_root),
                "source_data_root": str(provenance_root),
                "assets": assets,
                "databases": databases,
                "raw_file_count": sum(item["kind"] == "raw" for item in assets),
                "database_count": len(databases),
                "migration_status": (
                    "BLOCKED"
                    if source_safety_status != "PASS"
                    or any(
                        item.get("migration_status") != "PASS"
                        for item in databases
                    )
                    else "READY_FOR_ISOLATED_PLAN"
                ),
                "source_safety_status": source_safety_status,
                "source_safety_reason": source_safety_reason,
            }
        )
    return {
        "format": "netconsole-d223-source-manifest-v1",
        "generated_at": _now(),
        "hash_mode": hash_mode,
        "source_root": str(provenance_root),
        "source_manifest": json.loads(source_manifest.read_text(encoding="utf-8"))
        if source_manifest.is_file()
        else None,
        "runtime_mode": runtime_mode,
        "source_safety_status": source_safety_status,
        "source_safety_reason": source_safety_reason,
        "site_count": len(sites),
        "sites": sites,
    }


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _safe_relative_path(value: object) -> Path:
    candidate = Path(str(value or ""))
    if (
        not str(value or "").strip()
        or candidate.is_absolute()
        or any(part in {"", ".", ".."} for part in candidate.parts)
    ):
        raise RebuildError(f"unsafe site-relative path: {value!r}")
    return candidate


def _database_domain(relative: str) -> str | None:
    normalized = relative.replace("\\", "/").strip("/")
    if normalized in SUPPORTED_DATABASES:
        return SUPPORTED_DATABASES[normalized]
    for pattern, domain in DOMAIN_PATH_PATTERNS:
        if pattern.fullmatch(normalized):
            return domain
    return None


SITE_IDENTITY_METADATA_KEYS = frozenset(
    {
        "site_id",
        "site_uuid",
        "display_name",
        "line_name",
        "system_type",
        "network_domain",
        "remark",
        "schema_version",
        "sync_schema_version",
        "revision",
        "created_at",
        "ssh_relay_enabled",
        "ssh_relay_host",
        "ssh_relay_port",
        "ssh_relay_username",
        "ssh_relay_credential_ref",
        "ssh_relay_revision",
    }
)


def _source_site_metadata(source_site_root: Path) -> dict[str, object]:
    metadata_path = source_site_root / "site_meta.json"
    if not metadata_path.is_file():
        return {}
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RebuildError(f"source site metadata is unreadable: {metadata_path}") from exc
    if not isinstance(metadata, dict):
        raise RebuildError(f"source site metadata is not an object: {metadata_path}")
    return {
        key: value
        for key, value in metadata.items()
        if key in SITE_IDENTITY_METADATA_KEYS and value is not None
    }


def _initialize_target(
    target: Path,
    site_id: str,
    display_name: str,
    site_metadata: dict[str, object] | None = None,
) -> PathResolver:
    target.mkdir(parents=True, exist_ok=False)
    paths = PathResolver(data_root=target)
    previous_root = os.environ.get("NETCONSOLE_DATA_ROOT")
    previous_mode = os.environ.get("NETCONSOLE_RUNTIME_MODE")
    os.environ["NETCONSOLE_DATA_ROOT"] = str(target)
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "test"
    try:
        prepare_storage_manifest(paths)
        paths.runtime_mode_path.write_text(
            json.dumps(
                {
                    "mode": "development",
                    "created_from": "d223-r1-isolated-rebuild",
                    "created_time": _now(),
                    "readonly_warning": False,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        SiteApplicationService(paths).initialize_first_run_site(
            site_id=site_id,
            display_name=str(
                (site_metadata or {}).get("display_name") or display_name or site_id
            ),
        )
        identity = dict(site_metadata or {})
        identity["site_id"] = site_id
        identity["display_name"] = str(
            identity.get("display_name") or display_name or site_id
        )
        save_site_metadata(paths, site_id, identity)
        TaskRepository(paths.site_tasks_db_path(site_id))
        OnlineMrTaskSessionRepository(paths.site_tasks_db_path(site_id), site_id=site_id)
        GroundUnattendedRepository(paths.ground_unattended_db_path(site_id), site_id=site_id)
        GroundArpRepository(paths.ground_unattended_db_path(site_id), site_id=site_id)
        TrafficRunRepository(paths.traffic_runs_db_path(site_id))
        with closing(Database(paths.site_db_path(site_id)).connect()) as connection:
            for statement in AP_DESIGN_SCHEMA:
                connection.execute(statement)
            connection.execute(
                "INSERT OR IGNORE INTO rail_ap_design_schema(version) VALUES (?)",
                (AP_DESIGN_SCHEMA_VERSION,),
            )
            connection.commit()
    finally:
        if previous_root is None:
            os.environ.pop("NETCONSOLE_DATA_ROOT", None)
        else:
            os.environ["NETCONSOLE_DATA_ROOT"] = previous_root
        if previous_mode is None:
            os.environ.pop("NETCONSOLE_RUNTIME_MODE", None)
        else:
            os.environ["NETCONSOLE_RUNTIME_MODE"] = previous_mode
    # A few legacy repository initializers use sqlite3's context manager
    # (which commits but does not close the connection).  Force their local
    # objects out before the staging directory is published on Windows.
    gc.collect()
    return paths


def _rebind_target_manifest(target: Path) -> None:
    manifest_path = target / "config" / "storage-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["data_root"] = str(target)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _initialize_domain_database(
    paths: PathResolver,
    *,
    site_id: str,
    target_db: Path,
    domain: str,
) -> None:
    """Create one current-schema domain store without copying an old file."""

    if domain in {"device", "task", "ground", "traffic"}:
        if not target_db.is_file():
            raise RebuildError(f"base schema initializer did not create {target_db}")
        return
    target_db.parent.mkdir(parents=True, exist_ok=True)
    if domain == "mesh_catalog":
        MeshCatalogRepository(target_db)
    elif domain == "mesh_parsed":
        MeshMrRepository(target_db)
    elif domain == "vehicle_mr_online":
        VehicleMrOnlineStore(paths, site_id)
    elif domain == "online_mr_parsed":
        OnlineMrDiagnosisRepository(target_db).initialize()
    elif domain == "history_catalog":
        with closing(sqlite3.connect(target_db)) as connection:
            HistoryStore._ensure_catalog(connection)
            connection.commit()
    elif domain == "history_shard":
        with closing(sqlite3.connect(target_db)) as connection:
            HistoryStore._ensure_shard(connection)
            connection.commit()
    else:
        raise RebuildError(f"no current-schema initializer registered for {domain}")


def _copy_rows(
    source: Path,
    target: Path,
    *,
    source_site_id: str,
    target_site_id: str,
    site_id_mapping: dict[str, str],
    immutable: bool = False,
    skip_tables: frozenset[str] = frozenset(),
    identity_map: dict[str, str] | None = None,
    allow_unique_conflicts: bool = False,
) -> dict[str, Any]:
    if not source.is_file() or not target.is_file():
        raise RebuildError(f"database mapping is missing: {source} -> {target}")
    source_uri = source.resolve().as_uri() + "?mode=ro"
    if immutable:
        source_uri += "&immutable=1"
    with closing(sqlite3.connect(source_uri, uri=True, timeout=2)) as source_db:
        with closing(Database(target).connect()) as target_db:
            source_db.execute("PRAGMA query_only=ON")
            # Copy order follows the legacy schema, so validate the complete
            # rebuilt graph after insertion instead of accepting partial rows.
            target_db.execute("PRAGMA foreign_keys=OFF")
            source_tables = [
                str(row[0])
                for row in source_db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )
            ]
            target_tables = {
                str(row[0])
                for row in target_db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            target_names = {
                SOURCE_TABLE_TARGETS.get(table, table)
                for table in source_tables
                if table not in ARCHIVE_ONLY_TABLES
            }
            missing_tables = sorted(target_names - target_tables)
            if missing_tables:
                raise RebuildError(
                    f"current schema has no tables for {source.name}: {missing_tables}"
                )
            counts: dict[str, dict[str, Any]] = {}
            target_db.execute("BEGIN")
            try:
                for table in source_tables:
                    if table in skip_tables:
                        continue
                    target_table = SOURCE_TABLE_TARGETS.get(table, table)
                    if table in ARCHIVE_ONLY_TABLES:
                        counts[table] = {
                            "source_rows": int(
                                source_db.execute(
                                    f"SELECT COUNT(*) FROM {_quote(table)}"
                                ).fetchone()[0]
                            ),
                            "target_table": None,
                            "skipped": "archived_only",
                        }
                        continue
                    if table in SKIP_METADATA_TABLES:
                        counts[table] = {
                            "source_rows": int(
                                source_db.execute(
                                    f"SELECT COUNT(*) FROM {_quote(table)}"
                                ).fetchone()[0]
                            ),
                            "target_rows": int(
                                target_db.execute(
                                    f"SELECT COUNT(*) FROM {_quote(target_table)}"
                                ).fetchone()[0]
                            ),
                            "target_table": target_table,
                            "skipped": "current_schema_initialized",
                        }
                        continue
                    source_columns = [
                        str(row[1])
                        for row in source_db.execute(f"PRAGMA table_info({_quote(table)})")
                    ]
                    target_columns = {
                        str(row[1])
                        for row in target_db.execute(f"PRAGMA table_info({_quote(target_table)})")
                    }
                    columns = [column for column in source_columns if column in target_columns]
                    if not columns:
                        raise RebuildError(f"no compatible columns for {table}")
                    quoted = ", ".join(_quote(column) for column in columns)
                    rows = source_db.execute(
                        f"SELECT {quoted} FROM {_quote(table)}"
                    ).fetchall()
                    remapped_site_rows = 0
                    if source_site_id and "site_id" in columns:
                        site_index = columns.index("site_id")
                        # Prefer rows already bearing the declared source site;
                        # legacy aliases remain recoverable only when their
                        # business key is not already represented.
                        rows.sort(
                            key=lambda row: 0
                            if str(row[site_index] or "") == source_site_id
                            else 1
                        )
                    if site_id_mapping and "site_id" in columns:
                        site_index = columns.index("site_id")
                        unexpected_site_ids = {
                            str(row[site_index])
                            for row in rows
                            if row[site_index] not in (None, "", *site_id_mapping)
                        }
                        if unexpected_site_ids:
                            raise RebuildError(
                                f"site id mapping is ambiguous in {table}: "
                                f"{sorted(unexpected_site_ids)[:10]}"
                            )
                        rewritten = []
                        for row in rows:
                            values = list(row)
                            mapped = site_id_mapping.get(str(values[site_index]))
                            if mapped is not None:
                                values[site_index] = mapped
                                remapped_site_rows += 1
                            rewritten.append(tuple(values))
                        rows = rewritten
                    remapped_identity_rows = 0
                    if identity_map:
                        rewritten = []
                        identity_columns = [
                            column for column in columns
                            if column in {
                                "device_uuid",
                                "ac_device_uuid",
                                "neighbor_device_uuid",
                                "switch_device_id",
                            }
                        ]
                        for row in rows:
                            values = list(row)
                            skip_row = False
                            for column in identity_columns:
                                column_index = columns.index(column)
                                value = values[column_index]
                                mapped = identity_map.get(str(value))
                                if mapped is not None:
                                    values[column_index] = mapped
                                    remapped_identity_rows += 1
                                elif str(value or "").strip() and column in {
                                    "device_uuid",
                                    "ac_device_uuid",
                                    "neighbor_device_uuid",
                                }:
                                    skip_row = True
                                    break
                            if not skip_row:
                                rewritten.append(tuple(values))
                        rows = rewritten
                    placeholders = ", ".join("?" for _ in columns)
                    insert = "INSERT OR REPLACE" if target_table in UPSERT_TABLES else "INSERT"
                    conflict_rows: list[dict[str, Any]] = []
                    statement = (
                        f"{insert} INTO {_quote(target_table)} ({quoted}) "
                        f"VALUES ({placeholders})"
                    )
                    if allow_unique_conflicts:
                        for row in rows:
                            try:
                                target_db.execute(statement, row)
                            except sqlite3.IntegrityError as exc:
                                if "unique" not in str(exc).casefold() and "primary key" not in str(exc).casefold():
                                    raise
                                conflict_rows.append({
                                    "reason": "UNIQUE_CONFLICT",
                                    "error": str(exc),
                                    "source_row": {
                                        column: row[index]
                                        for index, column in enumerate(columns)
                                        if column in {"id", "site_id", "ap_identity", "device_uuid", "ap_uuid"}
                                    },
                                })
                    else:
                        target_db.executemany(statement, rows)
                    counts[table] = {
                        "source_rows": len(rows),
                        "target_rows": int(
                            target_db.execute(
                                f"SELECT COUNT(*) FROM {_quote(target_table)}"
                            ).fetchone()[0]
                        ),
                        "target_table": target_table,
                        "site_id_rows_remapped": remapped_site_rows,
                        "identity_rows_remapped": remapped_identity_rows,
                        "conflicts": conflict_rows,
                    }
                violations = target_db.execute("PRAGMA foreign_key_check").fetchall()
                if violations:
                    raise RebuildError(
                        f"foreign key check failed for {target.name}: "
                        f"{[tuple(row) for row in violations[:20]]}"
                    )
                target_db.commit()
                target_db.execute("PRAGMA foreign_keys=ON")
            except Exception:
                violations = target_db.execute("PRAGMA foreign_key_check").fetchall()
                target_db.rollback()
                if violations:
                    raise RebuildError(
                        f"foreign key check failed for {target.name}: "
                        f"{[tuple(row) for row in violations[:20]]}"
                    ) from None
                raise
    return {"source": str(source), "target": str(target), "tables": counts}


def _validate_target_database(target: Path) -> dict[str, Any]:
    uri = target.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as connection:
        integrity = [str(row[0]) for row in connection.execute("PRAGMA integrity_check")]
        foreign_keys = [tuple(row) for row in connection.execute("PRAGMA foreign_key_check")]
        indexes: dict[str, list[str]] = {}
        for (table,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ):
            indexes[str(table)] = [
                str(row[1])
                for row in connection.execute(f"PRAGMA index_list({_quote(table)})")
            ]
    return {
        "status": "PASS" if integrity == ["ok"] and not foreign_keys else "FAIL",
        "integrity_check": integrity,
        "foreign_key_check": foreign_keys,
        "indexes": indexes,
    }


def _copy_raw_files(
    site_root: Path, target_site_root: Path, assets: Iterable[dict[str, Any]]
) -> list[dict[str, Any]]:
    copied: list[dict[str, Any]] = []
    for asset in assets:
        if asset.get("kind") != "raw":
            continue
        relative = _safe_relative_path(asset.get("relative_path"))
        source = site_root / relative
        target = target_site_root / relative
        if not source.resolve().is_relative_to(site_root.resolve()) or not target.resolve().is_relative_to(
            target_site_root.resolve()
        ):
            raise RebuildError(f"asset path escapes site root: {relative}")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.part")
        try:
            with source.open("rb") as source_handle, temporary.open("xb") as target_handle:
                shutil.copyfileobj(source_handle, target_handle, length=8 * 1024 * 1024)
                target_handle.flush()
                os.fsync(target_handle.fileno())
            expected = asset.get("sha256") or _sha256(source)
            if _sha256(temporary) != expected:
                raise RebuildError(f"raw hash mismatch: {relative}")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        copied.append(
            {
                "source_relative_path": relative.as_posix(),
                "target_relative_path": relative.as_posix(),
                "bytes": target.stat().st_size,
                "sha256": _sha256(target),
            }
        )
    return copied


def rebuild(
    manifest: dict[str, Any],
    *,
    site_id: str,
    target: Path,
    target_site_id: str | None = None,
    target_display_name: str = "",
    database_paths: Iterable[str] | None = None,
    raw_prefixes: Iterable[str] | None = None,
    site_id_aliases: dict[str, str] | None = None,
    allow_historical_readonly_source: bool = False,
) -> dict[str, Any]:
    selected = next(
        (item for item in manifest.get("sites", []) if item.get("site_id") == site_id),
        None,
    )
    if not isinstance(selected, dict):
        raise RebuildError(f"site is absent from manifest: {site_id}")
    historical_readonly_source = (
        allow_historical_readonly_source
        and manifest.get("source_safety_status") == "BLOCKED_PRODUCTION_SOURCE"
        and selected.get("source_safety_status") == "BLOCKED_PRODUCTION_SOURCE"
        and _historical_readonly_source_allowed(manifest.get("source_root"))
    )
    if (
        not historical_readonly_source
        and (
            manifest.get("source_safety_status") != "PASS"
            or selected.get("source_safety_status") != "PASS"
        )
    ):
        raise RebuildError(
            "source is not migration-ready: "
            f"safety={manifest.get('source_safety_status')}/"
            f"{selected.get('source_safety_status')}; "
            f"status={selected.get('migration_status')}"
        )
    all_databases = list(selected.get("databases") or [])
    requested_paths = None if database_paths is None else {
        _safe_relative_path(value).as_posix() for value in database_paths
    }
    if requested_paths is None:
        if selected.get("migration_status") != "READY_FOR_ISOLATED_PLAN":
            raise RebuildError(
                f"source is not migration-ready: {selected.get('migration_status')}"
            )
        selected_databases = all_databases
        migration_scope = "FULL"
    else:
        by_path = {
            str(item.get("relative_path")): item for item in all_databases
        }
        missing_paths = sorted(requested_paths - by_path.keys())
        if missing_paths:
            raise RebuildError(f"requested database is absent from manifest: {missing_paths}")
        selected_databases = [by_path[path] for path in sorted(requested_paths)]
        blocked_paths = [
            str(item.get("relative_path"))
            for item in selected_databases
            if item.get("migration_status") != "PASS"
        ]
        if blocked_paths:
            raise RebuildError(f"requested database is blocked: {blocked_paths}")
        migration_scope = "PARTIAL_EXPLICIT_DATABASES"
    destination = target.expanduser().resolve()
    if destination == CANONICAL_TEST_ROOT or not destination.is_relative_to(
        CANONICAL_TEST_ROOT
    ):
        raise RebuildError("rebuild target must be inside test-data/NetConsole")
    if destination.exists():
        raise RebuildError(f"rebuild target already exists: {destination}")
    target_site = target_site_id or site_id
    site_id_mapping = {site_id: target_site}
    site_id_mapping.update(site_id_aliases or {})
    staging = destination.with_name(f".{destination.name}.staging-{uuid.uuid4().hex}")
    if staging.exists():
        raise RebuildError(f"staging collision: {staging}")
    declared_source_root = Path(str(manifest.get("source_root") or "")).resolve(strict=True)
    source_site_root = Path(str(selected["source_root"])).resolve(strict=True)
    if source_site_root != declared_source_root and not source_site_root.is_relative_to(
        declared_source_root / "sites"
    ):
        raise RebuildError("manifest site root escapes declared source root")
    started = _now()
    try:
        source_site_metadata = _source_site_metadata(source_site_root)
        target_paths = _initialize_target(
            staging,
            target_site,
            target_display_name or site_id,
            source_site_metadata,
        )
        database_results: list[dict[str, Any]] = []
        device_source_path: Path | None = None
        device_target_path: Path | None = None
        for database in selected_databases:
            relative_path = _safe_relative_path(database.get("relative_path"))
            relative = relative_path.as_posix()
            domain = _database_domain(relative)
            if domain is None:
                raise RebuildError(
                    f"no current-schema rebuilder registered for {relative}"
                )
            source = source_site_root / relative_path
            target_db = staging / "sites" / target_site / relative_path
            if not source.resolve().is_relative_to(source_site_root) or not target_db.resolve().is_relative_to(
                (staging / "sites" / target_site).resolve()
            ):
                raise RebuildError(f"database path escapes site root: {relative}")
            before = diagnose_sqlite(source)
            if before.get("migration_status") != "PASS":
                raise RebuildError(
                    f"source consistency proof failed for {relative}: {before.get('reason', before.get('consistency_status'))}"
                )
            _initialize_domain_database(
                target_paths,
                site_id=target_site,
                target_db=target_db,
                domain=domain,
            )
            legacy_evidence = audit_database(
                source,
                archive_root=staging / "migrations" / "legacy-evidence",
                site_id=site_id,
                relative_path=relative,
            )
            if legacy_evidence.get("status") != "PASS":
                raise RebuildError(
                    f"legacy table evidence failed for {relative}: "
                    f"{legacy_evidence.get('reason', legacy_evidence)}"
                )
            device_result: dict[str, Any] | None = None
            if domain == "device":
                device_source_path = source
                device_target_path = target_db
                try:
                    device_result = migrate_device_database(
                        source,
                        target_db,
                        site_id=site_id,
                        target_site_id=target_site,
                        site_id_mapping=site_id_mapping,
                        immutable=not bool((before.get("wal") or {}).get("frame_count")),
                    )
                except DeviceMigrationError as exc:
                    raise RebuildError(str(exc)) from exc
            result = _copy_rows(
                source,
                target_db,
                source_site_id=site_id,
                target_site_id=target_site,
                site_id_mapping=site_id_mapping if target_site != site_id or site_id_aliases else {},
                immutable=not bool((before.get("wal") or {}).get("frame_count")),
                skip_tables=frozenset({"devices"}) if domain == "device" else frozenset(),
                identity_map=(device_result or {}).get("identity_map") if domain == "device" else None,
                allow_unique_conflicts=domain == "device",
            )
            if device_result is not None:
                result["device_migration"] = device_result
            result["target_validation"] = _validate_target_database(target_db)
            if result["target_validation"]["status"] != "PASS":
                raise RebuildError(
                    f"target validation failed for {relative}: "
                    f"{result['target_validation']}"
                )
            result["legacy_evidence"] = legacy_evidence
            after = diagnose_sqlite(source)
            if (
                after.get("migration_status") != "PASS"
                or before.get("consistency_fingerprint") != after.get("consistency_fingerprint")
            ):
                raise RebuildError(
                    f"source changed during migration for {relative}: {after.get('reason', after.get('consistency_status'))}"
                )
            result["domain"] = domain
            result["source_consistency"] = {
                "status": "PASS",
                "source_state": before.get("source_state"),
                "fingerprint": before.get("consistency_fingerprint"),
                "migration_strategy": before.get("migration_strategy"),
            }
            database_results.append(result)
        rail_infrastructure: dict[str, Any] | None = None
        if device_source_path is not None and device_target_path is not None:
            try:
                rail_infrastructure = migrate_rail_infrastructure(
                    device_source_path,
                    device_target_path,
                    site_id=target_site,
                )
            except (RailInfrastructureMigrationError, sqlite3.Error) as exc:
                status = "NOT_APPLICABLE" if str(exc) == "SOURCE_BASE_DATA_TABLE_MISSING" else "BLOCKED"
                rail_infrastructure = {
                    "status": status,
                    "reason": str(exc),
                    "source_db": str(device_source_path),
                    "target_db": str(device_target_path),
                }
            device_validation = _validate_target_database(device_target_path)
            if device_validation["status"] != "PASS":
                raise RebuildError(
                    f"target validation failed after rail organization migration: {device_validation}"
                )
        if raw_prefixes is None:
            selected_assets = selected["assets"] if migration_scope == "FULL" else []
        else:
            prefixes = {
                _safe_relative_path(value).as_posix().rstrip("/")
                for value in raw_prefixes
            }
            selected_assets = [
                asset
                for asset in selected["assets"]
                if any(
                    str(asset.get("relative_path", "")).startswith(prefix + "/")
                    or str(asset.get("relative_path", "")) == prefix
                    for prefix in prefixes
                )
            ]
        raw_results = _copy_raw_files(
            source_site_root,
            staging / "sites" / target_site,
            selected_assets,
        )
        raw_registry = migrate_registered_raw(
            source_site_root,
            staging / "sites" / target_site,
            database_paths=[str(item.get("relative_path")) for item in selected_databases],
        )
        if raw_registry["status"] == "BLOCKED":
            raise RebuildError(
                "Raw registry migration is blocked: "
                f"{raw_registry.get('blocked_count')} conflict(s)"
            )
        relation_conflicts = [
            {
                "table": table_name,
                "conflicts": table_result.get("conflicts", []),
            }
            for result in database_results
            for table_name, table_result in result.get("tables", {}).items()
            if table_result.get("conflicts")
        ]
        device_mapping_partial = any(
            result.get("device_migration", {}).get("conflicts")
            or result.get("device_migration", {}).get("skipped")
            for result in database_results
        )
        (staging / "migrations").mkdir(parents=True, exist_ok=True)
        report = {
            "format": "netconsole-d223-rebuild-report-v1",
            "migration_id": uuid.uuid4().hex,
            "status": "PARTIAL"
            if relation_conflicts
            or device_mapping_partial
            or (
                rail_infrastructure is not None
                and rail_infrastructure.get("status") not in {"PASS", "NOT_APPLICABLE"}
            )
            else "PASS",
            "started_at": started,
            "completed_at": _now(),
            "source_instance_id": selected["source_instance_id"],
            "source_data_root": selected["source_data_root"],
            "source_site_id": site_id,
            "historical_readonly_source": historical_readonly_source,
            "target_site_id": target_site,
            "site_id_mapping": site_id_mapping if target_site != site_id or site_id_aliases else {},
            "target_root": str(destination),
            "migration_scope": migration_scope,
            "selected_database_paths": [
                str(item.get("relative_path")) for item in selected_databases
            ],
            "excluded_database_paths": [
                str(item.get("relative_path"))
                for item in all_databases
                if item not in selected_databases
            ],
            "database_results": database_results,
            "raw_results": raw_results,
            "raw_registry": raw_registry,
            "rail_infrastructure": rail_infrastructure,
            "relation_conflicts": relation_conflicts,
            "idempotence_key": hashlib.sha256(
                json.dumps(
                    {
                        "source_instance_id": selected["source_instance_id"],
                        "target_site_id": target_site,
                        "databases": database_results,
                        "raw": raw_results,
                        "raw_registry": raw_registry,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest(),
        }
        report_path = staging / "migrations" / f"{report['migration_id']}.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        gc.collect()
        os.replace(staging, destination)
        _rebind_target_manifest(destination)
        return report
    except Exception:
        if staging.exists() and staging.is_relative_to(CANONICAL_TEST_ROOT):
            gc.collect()
            shutil.rmtree(staging)
        raise


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    discover_parser = sub.add_parser("discover")
    discover_parser.add_argument("--source", type=Path, required=True)
    discover_parser.add_argument("--output", type=Path, required=True)
    discover_parser.add_argument(
        "--hash-mode", choices=("all", "databases", "none"), default="databases"
    )
    validate_parser = sub.add_parser("validate")
    validate_parser.add_argument("--manifest", type=Path, required=True)
    rebuild_parser = sub.add_parser("rebuild")
    rebuild_parser.add_argument("--manifest", type=Path, required=True)
    rebuild_parser.add_argument("--site-id", required=True)
    rebuild_parser.add_argument("--target", type=Path, required=True)
    rebuild_parser.add_argument("--target-site-id")
    rebuild_parser.add_argument("--target-display-name", default="")
    rebuild_parser.add_argument(
        "--database",
        dest="database_paths",
        action="append",
        help="partial migration: explicitly select a PASS database relative path",
    )
    rebuild_parser.add_argument(
        "--raw-prefix",
        dest="raw_prefixes",
        action="append",
        help="partial migration: copy Raw assets below this site-relative prefix",
    )
    rebuild_parser.add_argument(
        "--site-id-alias",
        action="append",
        default=[],
        help="explicitly map a legacy site_id value: old=value",
    )
    rebuild_parser.add_argument(
        "--allow-historical-readonly-source",
        action="store_true",
        help="allow only a named versioned historical snapshot; never current production or D1211",
    )
    return parser


def _parse_site_id_aliases(values: Iterable[str]) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for value in values:
        old, separator, new = str(value).partition("=")
        if not separator or not old.strip() or not new.strip():
            raise RebuildError(f"invalid site id alias: {value!r}")
        aliases[old.strip()] = new.strip()
    return aliases


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "discover":
            result = discover(args.source, hash_mode=args.hash_mode)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(json.dumps({"status": "PASS", "site_count": result["site_count"]}))
            return 0
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        if args.command == "validate":
            blocked = [
                item["site_id"]
                for item in manifest.get("sites", [])
                if item.get("migration_status") != "READY_FOR_ISOLATED_PLAN"
            ]
            status = "PASS" if not blocked else "BLOCKED"
            print(json.dumps({"status": status, "blocked_sites": blocked}))
            return 0 if status == "PASS" else 2
        report = rebuild(
            manifest,
            site_id=args.site_id,
            target=args.target,
            target_site_id=args.target_site_id,
            target_display_name=args.target_display_name,
            database_paths=args.database_paths,
            raw_prefixes=args.raw_prefixes,
            site_id_aliases=_parse_site_id_aliases(args.site_id_alias),
            allow_historical_readonly_source=args.allow_historical_readonly_source,
        )
        print(json.dumps({"status": report["status"], "migration_id": report["migration_id"]}))
        return 0
    except (OSError, RebuildError, sqlite3.Error, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "BLOCKED", "error": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
