"""Native Job Center adapters for the V2 MESH business.

The public MESH task names are retained for the desktop product, while the
handlers resolve directly to V2 import, storage, identity and rebuild
services.  This module deliberately has no dependency on the retired task dispatcher.
"""

from __future__ import annotations

from pathlib import Path

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.mesh_log_models import MeshMrProfile, dataclass_to_json_dict
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.repositories.mesh_catalog_repository import MeshCatalogRepository
from netconsole.repositories.mesh_mr_repository import MeshMrRepository
from netconsole.services.device_scope import filter_current_debug_devices
from netconsole.services.job_center.job_context import JobContext
from netconsole.services.mesh_import_service import MeshImportService
from netconsole.services.mesh_storage_service import MeshStorageService
from netconsole.services.mr_mesh_identity_shadow import (
    MrMeshIdentityShadowService,
    unavailable_mr_mesh_identity_shadow,
)
from netconsole.services.rail_transit.constants import VEHICLE_MR_GROUP_NAME


def run_mesh_log_import(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    site_name = _required_text(context, "site_name")
    profile_data = dict(context.params.get("profile") or {})
    profile = MeshMrProfile(
        mr_id=str(profile_data.get("mr_id") or ""),
        display_name=str(profile_data.get("display_name") or ""),
        safe_folder_name=str(profile_data.get("safe_folder_name") or ""),
        relative_folder_path=str(profile_data.get("relative_folder_path") or ""),
        linked_device_id=(
            int(profile_data["linked_device_id"])
            if profile_data.get("linked_device_id") is not None
            else None
        ),
        linked_device_uuid=str(profile_data.get("linked_device_uuid") or "") or None,
        notes=str(profile_data.get("notes") or ""),
    )
    files = [Path(str(path)) for path in context.params.get("files") or ()]

    def progress(file_index: int, total: int, lines: int, parsed: int, skipped: int) -> None:
        context.progress(
            f"mesh_log_import:{int(lines)}:{int(parsed)}:{int(skipped)}",
            int(file_index),
            int(total),
            "正在导入 MESH 日志",
        )

    result = MeshImportService(site_name, context.paths).import_files(
        profile,
        files,
        should_cancel=context.should_cancel,
        progress=progress,
        source_type=str(context.params.get("source_type") or "manual_upload"),
        source_device_id=str(context.params.get("source_device_id") or ""),
        parse_task_id=context.job_id,
    )
    # The importer preserves Raw and any already parsed records when a file is
    # cancelled mid-stream.  The Job Center task must still terminate as
    # cancelled instead of reporting that partial import as success.
    context.check_cancelled()
    payload: dict[str, object] = {
        "imported_count": result.imported_count,
        "duplicate_count": result.duplicate_count,
        "parsed_record_count": result.parsed_record_count,
        "issue_count": len(result.issues),
        "file_count": len(result.files),
        "source_results": list(result.source_results),
    }
    try:
        shadow = MrMeshIdentityShadowService()
        candidates = _mr_mesh_shadow_candidates(context, site_name, shadow)
        rows = _offline_mesh_shadow_rows(site_name, context.paths, profile)
        if result.parsed_record_count > 0 and not rows:
            raise RuntimeError(
                "离线 MESH 已有解析记录，但没有可用于 identity shadow 的 observation"
            )
        payload["identity_shadow"] = shadow.shadow_mesh_import_result(
            payload, candidates, rows
        ).to_payload()
    except Exception as exc:
        payload["identity_shadow"] = unavailable_mr_mesh_identity_shadow(
            result.parsed_record_count, exc
        )
    return payload


def run_mesh_derived_rebuild(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    db_path = Path(_required_text(context, "db_path"))
    processed = 0

    def progress(value: int) -> None:
        nonlocal processed
        processed = int(value or 0)
        context.progress(
            "mesh_derived_rebuild",
            processed,
            0,
            f"已重建 {processed} 条派生分析",
        )

    MeshMrRepository(db_path).rebuild_derived_analysis(
        should_cancel=context.should_cancel,
        progress=progress,
    )
    context.check_cancelled()
    return {"processed": processed}


def run_mesh_mr_profiles_refresh(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    site_name = _required_text(context, "site_name")
    db_path = str(context.params.get("db_path") or "")
    if db_path:
        database = Database(Path(db_path))
        group = DeviceGroupRepository(database, site_name).find_by_name(
            VEHICLE_MR_GROUP_NAME
        )
        devices = (
            filter_current_debug_devices(
                DeviceRepository(database).list(group_filter=int(group.id))
            )
            if group and group.id is not None
            else []
        )
        profiles = MeshStorageService(site_name, context.paths).sync_mr_profiles_from_devices(
            devices
        )
    else:
        profiles = MeshCatalogRepository(
            context.paths.mesh_catalog_path(site_name)
        ).list_profiles()
    context.check_cancelled()
    return {"profiles": [dataclass_to_json_dict(profile) for profile in profiles]}


def _required_text(context: JobContext, key: str) -> str:
    value = str(context.params.get(key) or "").strip()
    if not value:
        raise ValueError(f"MESH 任务缺少 {key}")
    return value


def _mr_mesh_shadow_candidates(
    context: JobContext,
    site_name: str,
    service: MrMeshIdentityShadowService,
) -> tuple[object, ...]:
    database = Database(context.paths.site_db_path(site_name))
    repository = AcRepository(database)
    candidates = service.build_candidates(
        repository.list_all_fit_ap_resources_with_metadata(),
        repository.list_ap_entities(),
        repository.list_ap_extension_points(),
    )
    if not candidates:
        raise RuntimeError("没有可用于 MR/MESH identity shadow 的只读 AP 候选")
    return candidates


def _offline_mesh_shadow_rows(
    site_name: str,
    paths: PathResolver,
    profile: MeshMrProfile,
) -> list[dict[str, object]]:
    repository = MeshStorageService(site_name, paths).mr_repository(profile)
    mappings = repository.export_rows("mesh_peer_mapping")
    cache = {
        str(row.get("peer_mac") or "").strip(): dict(row)
        for row in repository.export_rows("mesh_peer_resolve_cache")
        if str(row.get("peer_mac") or "").strip()
    }
    rows: list[dict[str, object]] = []
    for mapping in mappings:
        row = dict(mapping)
        peer_mac = str(row.get("peer_mac_normalized") or "").strip()
        resolved = cache.get(peer_mac) or {}
        row["peer_mac"] = peer_mac
        row["peer_radio_mac"] = resolved.get("peer_radio_mac") or ""
        row["peer_resolve_source"] = resolved.get("source") or row.get("match_rule") or ""
        row["source_ref"] = f"mesh-peer:{peer_mac}"
        rows.append(row)
    return rows


__all__ = [
    "run_mesh_derived_rebuild",
    "run_mesh_log_import",
    "run_mesh_mr_profiles_refresh",
]
