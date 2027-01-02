"""Feature-gated AP design and explicit actual AP association endpoints."""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from netconsole.application.rail_transit.ap_design_application_service import (
    DesignApplicationError,
    RailApDesignApplicationService,
    run_design_operation,
)
from netconsole.backend.api.feature_access import require_feature
from netconsole.core.ap_design_geometry import geometry_interval_names, geometry_name
from netconsole.models.api.common import ApiModel
from netconsole.models.api.rail_infrastructure import ApEngineeringAssignmentDTO
from netconsole.models.api.rail_ap_design import (
    DesignAssociationHistory,
    DesignAssociationBatchRequest,
    DesignAssociationRequest,
    DesignBaselineConfirm,
    DesignEngineeringPreview,
    DesignGenerateRequest,
    DesignPlanningSummary,
    DesignProjectCreate,
    DesignProjects,
    DesignPublish,
    DesignPublishPreview,
    DesignRevision,
    DesignSave,
    DesignVersionCreate,
    DesignWorkspace,
    PublishedDesignPoints,
)
from netconsole.services.rail_transit.ap_design_interval_labels import DesignIntervalLabels

router = APIRouter(
    prefix="/rail-transit/ap-design",
    tags=["rail-ap-design"],
    dependencies=[Depends(require_feature("module.rail_ap_design"))],
)
_write = [Depends(require_feature("capability.rail_ap_design.write"))]
_version = "/projects/{project_id}/versions/{version_id}"
SiteId = Annotated[str, Query(min_length=1, max_length=100)]
_LOG = logging.getLogger(__name__)


def _service(request: Request) -> RailApDesignApplicationService:
    return request.app.state.rail_ap_design_application_service


def _call(callback):
    try:
        return run_design_operation(callback)
    except DesignApplicationError as error:
        raise HTTPException(error.status, detail={"code": error.code, "message": str(error)}) from error


def _interval_labels(request: Request, site_id: str) -> DesignIntervalLabels:
    infrastructure = request.app.state.rail_infrastructure_application_service.infrastructure(site_id)
    return DesignIntervalLabels(infrastructure.nodes)


def _named_workspace(
    request: Request, site_id: str, workspace: DesignWorkspace, *, after_write: bool = False,
) -> DesignWorkspace:
    if any(point.get("interval_id") for point in workspace.version.data.points):
        try:
            workspace.point_interval_labels = run_design_operation(
                lambda: _named_points(workspace, _interval_labels(request, site_id))
            )
        except DesignApplicationError:
            if not after_write:
                raise
            _LOG.exception("Could not load interval labels for committed design version %s", workspace.version.id)
    return workspace


def _named_points(workspace: DesignWorkspace, labels: DesignIntervalLabels) -> dict[str, str]:
    data = workspace.version.data
    result = labels.workspace(data)
    if any(point.get("interval_source") == "design_geometry" for point in data.points):
        names = geometry_interval_names(data.model_dump(exclude={"points"}), workspace.project.id)
        station_by_id = {row.get("id"): row for row in data.stations}
        for point in data.points:
            name = geometry_name(point, names)
            if name and result.get(point["id"]) == "待确定":
                result[point["id"]] = labels.design_geometry(point, station_by_id.get(point.get("owner_station_id"), {}), name)
    return result


@router.get("/projects", response_model=DesignProjects)
def list_projects(
    request: Request,
    site_id: SiteId,
    station_uid: str = Query(default="", max_length=160),
):
    return _call(lambda: _service(request).list_projects(site_id, station_uid))


@router.post("/projects", response_model=DesignWorkspace, dependencies=_write)
def create_project(request: Request, payload: DesignProjectCreate, site_id: SiteId):
    return _call(lambda: _service(request).create_project(site_id, payload))


@router.get("/projects/{project_id}/planning-summary", response_model=DesignPlanningSummary)
def planning_summary(request: Request, project_id: str, site_id: SiteId):
    return _call(lambda: _service(request).planning_summary(site_id, project_id))


@router.post("/projects/{project_id}/baseline", response_model=DesignWorkspace, dependencies=_write)
def confirm_baseline(request: Request, project_id: str, payload: DesignBaselineConfirm, site_id: SiteId):
    workspace = _call(lambda: _service(request).confirm_baseline(site_id, project_id, payload))
    return _named_workspace(request, site_id, workspace, after_write=True)


@router.get("/projects/{project_id}", response_model=DesignWorkspace)
def get_project(request: Request, project_id: str, site_id: SiteId, version_id: str = ""):
    return _call(lambda: _named_workspace(request, site_id, _service(request).workspace(site_id, project_id, version_id)))


@router.post("/projects/{project_id}/versions", response_model=DesignWorkspace, dependencies=_write)
def create_version(request: Request, project_id: str, payload: DesignVersionCreate, site_id: SiteId):
    workspace = _call(lambda: _service(request).create_version(site_id, project_id, payload.base_version_id))
    return _named_workspace(request, site_id, workspace, after_write=True)


@router.put(_version, response_model=DesignWorkspace, dependencies=_write)
def save_version(request: Request, project_id: str, version_id: str, payload: DesignSave, site_id: SiteId):
    workspace = _call(lambda: _service(request).save(site_id, project_id, version_id, payload))
    return _named_workspace(request, site_id, workspace, after_write=True)


@router.post(f"{_version}/generate-preview")
def generate_preview(request: Request, project_id: str, version_id: str, payload: DesignGenerateRequest, site_id: SiteId):
    return _call(lambda: _service(request).generate_preview(site_id, project_id, version_id, payload))


@router.post(f"{_version}/engineering-draft-preview")
def engineering_preview(request: Request, project_id: str, version_id: str, payload: DesignEngineeringPreview, site_id: SiteId):
    return _call(lambda: _service(request).engineering_preview(
        site_id, project_id, version_id, payload.data,
        interval_labels=(lambda: _interval_labels(request, site_id))
        if any(point.get("interval_id") for point in payload.data.points) else None,
    ))


@router.get(f"{_version}/engineering-preview")
def saved_engineering_preview(
    request: Request, project_id: str, version_id: str, site_id: SiteId, revision: Annotated[int | None, Query(ge=0)] = None,
    station_uid: Annotated[str, Query(max_length=100)] = "",
):
    workspace = get_project(request, project_id, site_id, version_id)
    if revision is not None and revision != workspace.version.revision:
        raise HTTPException(409, detail={"code": "AP_DESIGN_STALE_REVISION", "message": "设计版本已更新，请刷新"})
    actual_aps = ()
    if station_uid and workspace.project.published_version_id == version_id:
        infrastructure = request.app.state.rail_infrastructure_application_service
        station = infrastructure.station_workspace(site_id, station_uid, include_interval_aps=True)
        resources = {ap.ap_uuid: ap for ap in (*station.aps, *station.interval_aps) if ap.ap_uuid}
        labels = _interval_labels(request, site_id)
        for item in _service(request).published_points(site_id, station_uid).items:
            link = item.association
            if not link or link.ap_uuid not in resources or link.review_required:
                continue
            if item.version_id != version_id:
                del resources[link.ap_uuid]
                continue
            section = labels.published_formal_section(item)
            if item.confirmed_formal_interval_uid and (not section or item.confirmed_formal_interval_uid != section.interval_uid):
                continue
            ap = resources[link.ap_uuid]
            resources[link.ap_uuid] = ap.model_copy(update={"assignment": ApEngineeringAssignmentDTO(
                ap_identity_entity_id=ap.ap_identity_entity_id, station_uid=item.owner_station_uid,
                direction=item.point["direction"], section_uid=section.id, section_name=section.name, area_type="section",
            ) if section else None})
        actual_aps = tuple(resources.values())
    return _call(lambda: _service(request).engineering_preview(
        site_id, project_id, version_id, workspace.version.data,
        interval_labels=(lambda: _interval_labels(request, site_id))
        if workspace.point_interval_labels else None,
        actual_aps=actual_aps,
    ))


@router.post(f"{_version}/publish-preview", response_model=DesignPublishPreview)
def publish_preview(request: Request, project_id: str, version_id: str, payload: DesignRevision, site_id: SiteId):
    return _call(lambda: _service(request).publish_preview(site_id, project_id, version_id, payload.revision))


@router.post(f"{_version}/publish", response_model=DesignWorkspace, dependencies=_write)
def publish_version(request: Request, project_id: str, version_id: str, payload: DesignPublish, site_id: SiteId):
    workspace = _call(lambda: _service(request).publish(site_id, project_id, version_id, payload))
    return _named_workspace(request, site_id, workspace, after_write=True)


@router.post("/projects/{project_id}/workbook-preview")
async def workbook_preview(
    request: Request, project_id: str, site_id: SiteId, file: UploadFile = File(...),
    engineering_plan: UploadFile | None = File(default=None),
    version_id: Annotated[str | None, Query(min_length=1, max_length=160)] = None,
):
    from netconsole.services.rail_transit.ap_design_workbook import read_design_workbook

    target = await run_in_threadpool(_call, lambda: _service(request).workspace(site_id, project_id, version_id or ""))
    if version_id is not None and target.version.status != "draft":
        raise HTTPException(409, detail="请在设计草稿中预览导入工作簿")
    limit = 16 * 1024 * 1024
    content = await file.read(limit + 1)
    if len(content) > limit:
        raise HTTPException(413, detail="AP 布点设计工作簿超过 16 MiB")
    try:
        if engineering_plan is None:
            result = await run_in_threadpool(read_design_workbook, content, identity_scope=project_id)
        else:
            from netconsole.services.rail_transit.ap_design_line9_phase1 import prepare_line9_phase1

            current = target.version.data
            if (target.project.published_version_id or current.points) and (
                current.rules.get("source_workbook_identity", {}).get("source_version") != "V1.7 + 一期编号表"
            ):
                raise HTTPException(409, detail="请使用独立的一期设计项目，已有其他工程项目不能导入一期双表")
            plan = await engineering_plan.read(limit + 1)
            if len(plan) > limit:
                raise HTTPException(413, detail="AP 工程方案工作簿超过 16 MiB")
            labels = await run_in_threadpool(_interval_labels, request, site_id)
            result = await run_in_threadpool(prepare_line9_phase1, content, plan, nodes=labels.stations.values())
    except ValueError as error:
        raise HTTPException(422, detail=str(error)) from error
    result["data"]["rules"]["workbook_source"] = result["layout"]
    if version_id is not None:
        result["target"] = {
            "site_id": site_id,
            "project_id": target.project.id,
            "version_id": target.version.id,
            "revision": target.version.revision,
        }
    return result


@router.post(f"{_version}/export")
def export_workbook(request: Request, project_id: str, version_id: str, site_id: SiteId):
    workspace = get_project(request, project_id, site_id, version_id)
    data = workspace.version.data.model_dump(mode="json")
    data["point_interval_labels"] = workspace.point_interval_labels
    data["engineering_summary_project_id"] = project_id
    return _call(lambda: request.app.state.rail_transit_web_application_service.start_ap_design_export(
        site_id, workspace.project.name, workspace.version.number, data,
    ))


class DesignPdfSelection(ApiModel):
    scope: Literal["all", "station", "interval", "conditions", "facilities"]
    station_id: str = Field(default="", max_length=160)
    interval_id: str = Field(default="", max_length=160)
    region_id: str = Field(default="", max_length=160)
    revision: int | None = Field(default=None, ge=0)


@router.post(f"{_version}/export-pdf")
def export_pdf(request: Request, project_id: str, version_id: str, site_id: SiteId, selection: DesignPdfSelection):
    workspace = get_project(request, project_id, site_id, version_id)
    if selection.revision is not None and selection.revision != workspace.version.revision:
        raise HTTPException(409, detail={"code": "AP_DESIGN_STALE_REVISION", "message": "设计版本已更新，请刷新"})
    data = workspace.version.data.model_dump(mode="json")
    data["rules"].pop("workbook_source", None)
    if selection.scope == "station" and not any(row.get("id") == selection.station_id for row in data["stations"]):
        raise HTTPException(422, detail="请选择当前版本的设计车站")
    if selection.scope == "interval" and (not selection.interval_id or not any(
        point.get("interval_id") == selection.interval_id for point in data["points"]
    )):
        if not RailApDesignApplicationService.has_preview_interval(data, project_id, selection.interval_id):
            raise HTTPException(422, detail="请选择当前版本的物理区间")
    if selection.scope == "facilities" and selection.region_id and not any(
        row.get("id") == selection.region_id and row.get("type") in {"depot", "parking_yard"} for row in data["regions"]
    ):
        raise HTTPException(422, detail="请选择当前版本的车辆段或停车场")
    return _call(lambda: request.app.state.rail_transit_web_application_service.start_ap_design_export(
        site_id, workspace.project.name, workspace.version.number, data,
        pdf={"selection": selection.model_dump(), "project_id": project_id, "version_status": workspace.version.status,
             "interval_labels": workspace.point_interval_labels, "revision": workspace.version.revision},
    ))


@router.get("/published-points", response_model=PublishedDesignPoints)
def published_points(
    request: Request,
    site_id: SiteId,
    station_uid: str = Query(default="", max_length=160),
    point_id: str = Query(default="", max_length=80),
    interval_id: Annotated[list[str] | None, Query(max_length=8)] = None,
):
    def published_with_labels():
        result = _service(request).published_points(site_id, station_uid, tuple(interval_id or ()), point_id)
        if any(item.point.get("interval_id") for item in result.items):
            labels = _interval_labels(request, site_id)
            for item in result.items:
                candidates = labels.published_formal_candidates(item)
                item.formal_interval_candidates = candidates
                formal = candidates[0] if len(candidates) == 1 else None
                confirmed = item.confirmed_formal_interval_uid
                if item.association and confirmed and (
                    not formal or confirmed != formal.interval_uid
                ):
                    item.association.review_required = True
                if item.association and item.association.review_required:
                    item.formal_interval_status = "REVIEW_REQUIRED"
                elif len(candidates) > 1:
                    item.formal_interval_status = "AMBIGUOUS"
                elif formal:
                    item.formal_interval_status = (
                        "CONFIRMED" if confirmed else "RESOLVED"
                    )
                elif item.point.get("interval_id"):
                    item.formal_interval_status = "MISSING_SOURCE"
                if formal:
                    item.formal_interval_uid = formal.interval_uid
                    item.formal_section_uid = formal.id
                    item.formal_section_name = formal.name
                    item.formal_start_station = formal.start_station
                    item.formal_end_station = formal.end_station
                resolved = labels.published(item)
                if formal:
                    resolved = formal.name
                if resolved == "待确定" and item.physical_interval_label:
                    resolved = " · ".join(filter(None, (item.owner_station_name, {
                        "up": "上行", "down": "下行",
                    }.get(item.point.get("direction")), item.physical_interval_label)))
                if resolved == "待确定" and item.point.get("original_interval_label"):
                    resolved = f'{item.point["original_interval_label"]} · 原始工程资料'
                item.physical_interval_label = resolved
        return result

    return _call(published_with_labels)


@router.get("/associations/{ap_uuid}", response_model=DesignAssociationHistory)
def association_history(request: Request, ap_uuid: str, site_id: SiteId):
    return _call(lambda: _service(request).association_history(site_id, ap_uuid))


@router.post("/associations/{ap_uuid}", response_model=DesignAssociationHistory, dependencies=_write)
def change_association(request: Request, ap_uuid: str, payload: DesignAssociationRequest, site_id: SiteId):
    if payload.station_uid:
        return _call(lambda: _change_station_associations(request, site_id, payload.station_uid, [(ap_uuid, payload)])[0])
    if payload.action in {"link", "replace"}:
        raise HTTPException(422, detail={"code": "AP_DESIGN_STATION_REQUIRED", "message": "建立或更新设计关联需要车站身份"})
    return _call(lambda: _service(request).change_association(site_id, ap_uuid, payload))


def _change_station_associations(request, site_id, station_uid, items):
    service = request.app.state.rail_infrastructure_application_service
    from netconsole.application.rail_transit.infrastructure_application_service import RelationshipApplicationError

    try:
        station = service.station_workspace(site_id, station_uid)
    except RelationshipApplicationError as error:
        raise DesignApplicationError(error.code, str(error), 409) from error
    design_service = _service(request)
    target_ids = {item.point_id for _, item in items if item.action in {"link", "replace"}}
    intervals = {}
    if target_ids:
        labels = _interval_labels(request, site_id)
        for design in design_service.published_points(site_id, station_uid).items:
            if design.point["id"] in target_ids:
                section = labels.published_formal_section(design)
                intervals[(design.version_id, design.point["id"])] = {
                    "formal_interval_uid": section.interval_uid if section else "",
                    "formal_interval_name": section.name if section else "",
                    "formal_start_station": section.start_station if section else "",
                    "formal_end_station": section.end_station if section else "",
                    "formal_endpoint_uids": sorted([section.start_node_uid, section.end_node_uid]) if section else [],
                }
    return design_service.change_station_associations(site_id, station_uid, items, {
        ap.ap_uuid for ap in station.aps if ap.ap_uuid and ap.recognition_status == "identified"
        and ap.physical_station_uid == station_uid and ap.station_affiliation_status == "confirmed"
    }, intervals)


@router.post("/association-batches", response_model=list[DesignAssociationHistory], dependencies=_write)
def change_association_batch(request: Request, payload: DesignAssociationBatchRequest, site_id: SiteId):
    return _call(lambda: _change_station_associations(
        request, site_id, payload.station_uid, [(item.ap_uuid, item) for item in payload.items],
    ))
