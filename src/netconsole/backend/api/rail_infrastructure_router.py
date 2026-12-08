from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status

from netconsole.application.ac.web_application_service import AcWebActionError
from netconsole.application.rail_transit.ap_engineering_service import RailApEngineeringError
from netconsole.models.api.ac_management import AcFitApMetadataSaveRequestDTO, AcWebTaskDTO

from netconsole.backend.api.feature_access import require_feature
from netconsole.models.api.rail_infrastructure import (
    ApAssignmentBatchRequest,
    ApAssignmentBatchResultDTO,
    InfrastructureDTO,
    InfrastructureSwitchApContextPageDTO,
    OrganizationBatchRequest,
    OrganizationBatchResultDTO,
    OrganizationCatalogDTO,
    OrganizationDeviceReassignmentRequest,
    OrganizationDeviceReassignmentResultDTO,
    OrganizationNodeOperationRequest,
    OrganizationNodeOperationResultDTO,
    OrganizationNodePreflightDTO,
    OrganizationNodeRequest,
    StationWorkspaceDTO,
)
from netconsole.models.api.trackside_ap_business import TracksideApBusinessPageDTO
from netconsole.application.rail_transit.infrastructure_application_service import RelationshipApplicationError
from netconsole.services.site_storage import SiteStorageError

router = APIRouter(
    prefix="/rail-transit/infrastructure", tags=["rail-transit-infrastructure"]
)
_write = [Depends(require_feature("capability.rail_infrastructure.write"))]


def _call(callback):
    try:
        return callback()
    except RelationshipApplicationError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    except SiteStorageError as exc:
        raise HTTPException(status_code=404, detail="局点不可用") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="组织结构查询参数无效") from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail="组织结构查询暂时不可用") from exc


@router.get("", response_model=InfrastructureDTO)
def infrastructure(request: Request, site_id: str = Query(default="", max_length=100)):
    return _call(
        lambda: (
            request.app.state.rail_infrastructure_application_service.infrastructure(
                site_id
            )
        )
    )


@router.post(
    "/initialize",
    response_model=InfrastructureDTO,
    dependencies=_write,
)
def initialize(request: Request, site_id: str = Query(min_length=1, max_length=100)):
    return _call(lambda: request.app.state.rail_infrastructure_application_service.initialize(site_id))


@router.get("/organization-catalog", response_model=OrganizationCatalogDTO, dependencies=_write)
def organization_catalog(request: Request, site_id: str = Query(min_length=1, max_length=100)):
    return _call(lambda: request.app.state.rail_infrastructure_application_service.organization_catalog(site_id))


@router.post("/organization-assets/preview", response_model=OrganizationBatchResultDTO, dependencies=_write)
def preview_organization_assets(
    request: Request, payload: OrganizationBatchRequest, site_id: str = Query(min_length=1, max_length=100)
):
    return _call(lambda: request.app.state.rail_infrastructure_application_service.change_organization_assets(
        site_id, payload, preview=True
    ))


@router.post("/organization-assets/apply", response_model=OrganizationBatchResultDTO, dependencies=_write)
def apply_organization_assets(
    request: Request, payload: OrganizationBatchRequest, site_id: str = Query(min_length=1, max_length=100)
):
    return _call(lambda: request.app.state.rail_infrastructure_application_service.change_organization_assets(
        site_id, payload, preview=False
    ))


@router.post("/organization-nodes", dependencies=_write)
def save_organization_node(
    request: Request, payload: OrganizationNodeRequest, site_id: str = Query(min_length=1, max_length=100)
):
    return {"node_uid": _call(lambda: request.app.state.rail_infrastructure_application_service.save_organization_node(
        site_id, payload
    ))}


@router.get(
    "/organization-nodes/{node_uid}/deletion-preflight",
    response_model=OrganizationNodePreflightDTO,
    dependencies=_write,
)
def organization_node_deletion_preflight(
    request: Request, node_uid: str, site_id: str = Query(min_length=1, max_length=100),
):
    return _call(lambda: request.app.state.rail_infrastructure_application_service.organization_node_preflight(
        site_id, node_uid
    ))


@router.post(
    "/organization-nodes/{node_uid}/delete",
    response_model=OrganizationNodeOperationResultDTO,
    dependencies=_write,
)
def delete_organization_node(
    request: Request, node_uid: str, payload: OrganizationNodeOperationRequest,
    site_id: str = Query(min_length=1, max_length=100),
):
    return _call(lambda: request.app.state.rail_infrastructure_application_service.delete_organization_node(
        site_id, node_uid, payload
    ))


@router.post(
    "/organization-nodes/{node_uid}/merge",
    response_model=OrganizationNodeOperationResultDTO,
    dependencies=_write,
)
def merge_organization_node(
    request: Request, node_uid: str, payload: OrganizationNodeOperationRequest,
    site_id: str = Query(min_length=1, max_length=100),
):
    return _call(lambda: request.app.state.rail_infrastructure_application_service.merge_organization_node(
        site_id, node_uid, payload
    ))


@router.post(
    "/organization-nodes/{node_uid}/device-reassignment",
    response_model=OrganizationDeviceReassignmentResultDTO,
    dependencies=_write,
)
def reassign_organization_devices(
    request: Request,
    node_uid: str,
    payload: OrganizationDeviceReassignmentRequest,
    site_id: str = Query(min_length=1, max_length=100),
):
    return _call(
        lambda: request.app.state.rail_infrastructure_application_service.reassign_organization_devices(
            site_id, node_uid, payload
        )
    )


@router.get(
    "/ap-resources",
    response_model=TracksideApBusinessPageDTO,
    dependencies=[Depends(require_feature("module.trackside_ap"))],
)
def ap_resources(
    request: Request,
    site_id: str = Query(default="", max_length=100),
    station: str = Query(default="", max_length=160),
    query: str = Query(default="", max_length=200),
    ac_device_uuid: str = Query(default="", max_length=64),
    ap_group: str = Query(default="", max_length=200),
    recognition_status: str = Query(default="", pattern="^(|identified|unidentified)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    return _call(lambda: request.app.state.rail_infrastructure_application_service.ap_resources(
        site_id, station=station, query=query, page=page, page_size=page_size,
        ac_device_uuid=ac_device_uuid, ap_group=ap_group,
        recognition_status=recognition_status,
    ))


@router.get(
    "/switch-aps",
    response_model=InfrastructureSwitchApContextPageDTO,
    dependencies=[Depends(require_feature("module.trackside_ap"))],
)
def switch_aps(
    request: Request,
    device_uuid: str = Query(min_length=1, max_length=64),
    site_id: str = Query(default="", max_length=100),
    page: int = Query(default=1, ge=1),
):
    return _call(
        lambda: request.app.state.rail_infrastructure_application_service.switch_aps(
            site_id, device_uuid, page
        )
    )


@router.get(
    "/stations/{station_uid}/workspace",
    response_model=StationWorkspaceDTO,
    dependencies=[Depends(require_feature("module.trackside_ap"))],
)
def station_workspace(
    request: Request,
    station_uid: str,
    site_id: str = Query(default="", max_length=100),
    include_interval_aps: bool = Query(default=False),
):
    return _call(
        lambda: request.app.state.rail_infrastructure_application_service.station_workspace(
            site_id, station_uid, include_interval_aps=include_interval_aps
        )
    )


@router.post(
    "/ap-assignments/preview",
    response_model=ApAssignmentBatchResultDTO,
    dependencies=_write,
)
def preview_ap_assignments(
    request: Request,
    payload: ApAssignmentBatchRequest,
    site_id: str = Query(min_length=1, max_length=100),
):
    return _call(
        lambda: request.app.state.rail_infrastructure_application_service.change_ap_assignments(
            site_id, payload, preview=True
        )
    )


@router.post(
    "/ap-assignments/apply",
    response_model=ApAssignmentBatchResultDTO,
    dependencies=_write,
)
def apply_ap_assignments(
    request: Request,
    payload: ApAssignmentBatchRequest,
    site_id: str = Query(min_length=1, max_length=100),
):
    return _call(
        lambda: request.app.state.rail_infrastructure_application_service.change_ap_assignments(
            site_id, payload, preview=False
        )
    )


@router.post(
    "/fit-aps/metadata/import",
    response_model=AcWebTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(require_feature("capability.ac.fit_ap.metadata_import")),
        Depends(require_feature("capability.rail_infrastructure.write")),
    ],
)
async def import_fit_ap_metadata(request: Request, file: UploadFile = File(...)) -> AcWebTaskDTO:
    try:
        content = await file.read(20 * 1024 * 1024 + 1)
        service = request.app.state.ac_web_application_service
        return service.rail_ap_engineering().start_fit_ap_metadata_import(
            service.current_site_id(),
            file_name=file.filename or "",
            content=content,
        )
    except (AcWebActionError, RailApEngineeringError) as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)}) from exc
    finally:
        await file.close()


@router.post(
    "/aps/{ap_id}/metadata",
    response_model=AcWebTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(require_feature("capability.ac.fit_ap.metadata_write")),
        Depends(require_feature("capability.rail_infrastructure.write")),
    ],
)
def save_fit_ap_metadata(request: Request, ap_id: str, payload: AcFitApMetadataSaveRequestDTO) -> AcWebTaskDTO:
    try:
        service = request.app.state.ac_web_application_service
        return service.rail_ap_engineering().start_fit_ap_metadata_save(
            service.current_site_id(),
            ac_id=payload.ac_id,
            ap_id=ap_id,
            metadata=payload.model_dump(exclude={"ac_id"}, exclude_unset=True),
        )
    except (AcWebActionError, RailApEngineeringError) as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)}) from exc


@router.get("/ap-runtime-context")
def ap_runtime_context(request: Request, mac: list[str] = Query(max_length=1000), site_id: str = ""):
    service = request.app.state.rail_infrastructure_application_service
    snapshot = _call(lambda: service.ap_runtime_snapshot(site_id, mac))
    return {"revision": snapshot.revision, "status": snapshot.status, "contexts": dict(snapshot.contexts)}


@router.get("/ap-runtime-context/exact")
def ap_exact_runtime_context(
    request: Request,
    kind: Literal["serial", "ap_id", "ac_name"],
    value: list[str] = Query(max_length=1000),
    ac_uuid: str = "",
    site_id: str = "",
):
    service = request.app.state.rail_infrastructure_application_service
    if kind == "ac_name" and not ac_uuid.strip():
        raise HTTPException(status_code=422, detail="ac_uuid is required for ac_name")
    snapshot = _call(lambda: service.runtime_context(service.site_id(site_id)).lookup_exact(
        kind, value, ac_uuid=ac_uuid
    ))
    return {"revision": snapshot.revision, "status": snapshot.status, "contexts": dict(snapshot.contexts)}
