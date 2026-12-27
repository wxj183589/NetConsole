from __future__ import annotations

from fastapi import APIRouter, Depends

from netconsole.backend.api.ac_mesh_link_router import router as ac_mesh_link_router
from netconsole.backend.api.ac_management_router import router as ac_management_router
from netconsole.backend.api.config_collection_router import router as config_collection_router
from netconsole.backend.api.command_reference_router import router as command_reference_router
from netconsole.backend.api.device_compatibility_router import router as device_compatibility_router
from netconsole.backend.api.device_management_router import router as device_management_router
from netconsole.backend.api.device_batch_import_export_router import router as device_batch_import_export_router
from netconsole.backend.api.device_operations_router import router as device_operations_router
from netconsole.backend.api.database_upgrade_router import router as database_upgrade_router
from netconsole.backend.api.file_management_router import router as file_management_router
from netconsole.backend.api.feature_access import require_feature
from netconsole.backend.api.feature_router import router as feature_router
from netconsole.backend.api.health import router as health_router
from netconsole.backend.api.job_center_router import router as job_center_router
from netconsole.backend.api.local_network_services_router import router as local_network_services_router
from netconsole.backend.api.mesh_analysis_router import router as mesh_analysis_router
from netconsole.backend.api.network_tools_router import router as network_tools_router
from netconsole.backend.api.online_mr_router import router as online_mr_router
from netconsole.backend.api.online_mr_control_router import router as online_mr_control_router
from netconsole.backend.api.rail_transit_base_data_router import router as rail_transit_base_data_router
from netconsole.backend.api.rail_relationship_router import router as rail_relationship_router
from netconsole.backend.api.rail_infrastructure_router import router as rail_infrastructure_router
from netconsole.backend.api.rail_ap_design_router import router as rail_ap_design_router
from netconsole.backend.api.task_router import router as task_router
from netconsole.backend.api.task_router import ws_router as task_ws_router
from netconsole.backend.api.terminal_router import router as terminal_router
from netconsole.backend.api.terminal_router import ws_router as terminal_ws_router
from netconsole.backend.api.system_maintenance_router import router as system_maintenance_router
from netconsole.backend.api.online_mr_inventory_router import router as online_mr_inventory_router
from netconsole.backend.api.trackside_ap_business_router import router as trackside_ap_business_router
from netconsole.backend.api.wps_sync_router import router as wps_sync_router
from netconsole.backend.api.vehicle_mr_online_router import router as vehicle_mr_online_router
from netconsole.backend.api.ground_unattended_router import router as ground_unattended_router
from netconsole.backend.api.traffic_router import router as traffic_router
from netconsole.backend.api.system_settings_router import router as system_settings_router
from netconsole.backend.api.system_network_router import router as system_network_router
from netconsole.backend.api.site_storage_router import router as site_storage_router
from netconsole.backend.api.storage_audit_router import router as storage_audit_router
from netconsole.backend.api.raw_capture_router import router as raw_capture_router
from netconsole.backend.api.traffic_router import ws_router as traffic_ws_router


api_router = APIRouter(prefix="/api")
api_router.include_router(health_router)
api_router.include_router(feature_router)
api_router.include_router(system_settings_router)
api_router.include_router(
    database_upgrade_router,
    dependencies=[Depends(require_feature("module.database_upgrade"))],
)
api_router.include_router(
    system_network_router,
    dependencies=[Depends(require_feature("module.ground_unattended"))],
)
api_router.include_router(site_storage_router)
api_router.include_router(storage_audit_router)
api_router.include_router(raw_capture_router)
api_router.include_router(
    command_reference_router,
    dependencies=[Depends(require_feature("module.command_reference"))],
)
api_router.include_router(device_compatibility_router)
api_router.include_router(
    device_batch_import_export_router,
    dependencies=[Depends(require_feature("module.devices"))],
)
api_router.include_router(
    ac_management_router,
    dependencies=[Depends(require_feature("module.ac"))],
)
api_router.include_router(
    ac_mesh_link_router,
    dependencies=[Depends(require_feature("module.train_online"))],
)
api_router.include_router(
    job_center_router,
    dependencies=[Depends(require_feature("module.task_center"))],
)
api_router.include_router(task_router)
api_router.include_router(
    device_operations_router,
    dependencies=[Depends(require_feature("module.task_center"))],
)
api_router.include_router(
    local_network_services_router,
    dependencies=[Depends(require_feature("capability.network_tools.local_services"))],
)
api_router.include_router(
    traffic_router,
    dependencies=[Depends(require_feature("network_tools.traffic"))],
)
api_router.include_router(
    device_management_router,
    dependencies=[Depends(require_feature("module.devices"))],
)
api_router.include_router(
    terminal_router,
    dependencies=[Depends(require_feature("module.console"))],
)
api_router.include_router(
    network_tools_router,
    dependencies=[Depends(require_feature("capability.network_tools.toolbox"))],
)
api_router.include_router(
    config_collection_router,
    dependencies=[Depends(require_feature("module.config_collection"))],
)
api_router.include_router(
    file_management_router,
    dependencies=[Depends(require_feature("module.file_management"))],
)
api_router.include_router(
    online_mr_router,
    dependencies=[Depends(require_feature("module.online_mr"))],
)
api_router.include_router(online_mr_control_router)
api_router.include_router(
    rail_transit_base_data_router,
    dependencies=[Depends(require_feature("module.rail_base_data"))],
)
api_router.include_router(
    rail_relationship_router,
    dependencies=[Depends(require_feature("module.rail_infrastructure"))],
)
api_router.include_router(
    rail_infrastructure_router,
    dependencies=[Depends(require_feature("module.rail_infrastructure"))],
)
api_router.include_router(rail_ap_design_router)
api_router.include_router(
    online_mr_inventory_router,
    dependencies=[Depends(require_feature("module.online_mr"))],
)
api_router.include_router(
    trackside_ap_business_router,
    dependencies=[Depends(require_feature("module.trackside_ap"))],
)
api_router.include_router(wps_sync_router)
api_router.include_router(
    vehicle_mr_online_router,
    dependencies=[Depends(require_feature("module.train_online"))],
)
api_router.include_router(ground_unattended_router)
api_router.include_router(
    mesh_analysis_router,
    dependencies=[Depends(require_feature("module.mesh_analysis"))],
)
api_router.include_router(
    system_maintenance_router,
    dependencies=[Depends(require_feature("module.logs"))],
)
ws_router = APIRouter()
ws_router.include_router(task_ws_router)
ws_router.include_router(
    terminal_ws_router,
    dependencies=[Depends(require_feature("module.console"))],
)
ws_router.include_router(
    traffic_ws_router,
    dependencies=[Depends(require_feature("network_tools.traffic"))],
)

__all__ = ["api_router", "ws_router"]
