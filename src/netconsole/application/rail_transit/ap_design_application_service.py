"""AP design workspace and explicit published-device link actions."""

import sqlite3
from collections.abc import Callable, Collection

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.core.site_identity import validate_site_name
from netconsole.models.api.rail_ap_design import (
    DesignAssociationRequest,
    DesignBaselineConfirm,
    DesignData,
    DesignGenerateRequest,
    DesignPlanningSummary,
    DesignProjectCreate,
    DesignProjects,
    DesignPublish,
    DesignSave,
    PublishedDesignPoints,
)
from netconsole.repositories.ap_design_repository import ApDesignError, ApDesignRepository
from netconsole.services.rail_transit.ap_design_historical_import import prepare_historical_design
from netconsole.services.rail_transit.base_data_write_guard import BaseDataWriteGuard, BaseDataWriteGuardError
from netconsole.services.site_storage import SiteStorageError

DesignApplicationError = ApDesignError


def run_design_operation(callback):
    try:
        return callback()
    except SiteStorageError as error:
        raise DesignApplicationError("AP_DESIGN_SITE_NOT_FOUND", "局点不可用", 404) from error
    except ValueError as error:
        raise DesignApplicationError("AP_DESIGN_INVALID_REQUEST", "AP 布点设计请求参数无效", 422) from error
    except (OSError, sqlite3.Error) as error:
        raise DesignApplicationError("AP_DESIGN_UNAVAILABLE", "AP 布点设计数据暂时不可用", 503) from error


def _default_data(preset: str) -> DesignData:
    def rule(low: int, target: int, maximum: int, radius: int | None = None):
        value = {"min_spacing_m": low, "target_spacing_m": target, "max_spacing_m": maximum}
        if radius is not None:
            value["radius_max_m"] = radius
        return value

    rules = {**rule(90, 110, 150), "end_clearance_m": 20, "variants": []}
    if preset == "hangzhou_9_15":
        rules["variants"] = [rule(80, 90, 100, 400), rule(90, 100, 120, 800)]
    elif preset == "taizhou_s2":
        rules.update(rule(100, 100, 140), variants=[rule(80, 85, 130, 400), rule(90, 90, 140, 800)])
    alignment = {"start_m": 0, "end_m": 0, "curves": [], "environments": [], "ownership_boundaries": []}
    return DesignData(
        rules=rules,
        left={**alignment, "direction": "down", "prefix": "Z"},
        right={**alignment, "direction": "up", "prefix": "Y"},
    )


class RailApDesignApplicationService:
    def __init__(
        self,
        paths: PathResolver,
        *,
        guard: BaseDataWriteGuard,
        resolve_site: Callable[[str], str] | None = None,
    ):
        self.paths = paths
        self.guard = guard
        self.resolve_site = resolve_site

    def _repository(self, site_id: str, *, write: bool = False) -> ApDesignRepository:
        site = validate_site_name(site_id)
        if self.resolve_site is not None:
            site = validate_site_name(self.resolve_site(site))
        database = Database(self.paths.site_db_path(site))
        if not database.exists():
            raise ApDesignError("AP_DESIGN_SITE_NOT_FOUND", "局点数据库不存在", 404)
        if write:
            try:
                self.guard.authorize_apply(site, explicit_confirmation=True)
            except BaseDataWriteGuardError as error:
                raise ApDesignError(error.code, str(error), 403) from error
        return ApDesignRepository(database)

    def list_projects(self, site_id: str, station_uid: str = "") -> DesignProjects:
        return DesignProjects(items=self._repository(site_id).list_projects(station_uid))

    def planning_summary(self, site_id: str, project_id: str) -> DesignPlanningSummary:
        return self._repository(site_id).planning_summary(project_id)

    def confirm_baseline(self, site_id: str, project_id: str, payload: DesignBaselineConfirm):
        return self._repository(site_id, write=True).confirm_baseline(project_id, payload)

    def ingest_historical_workbook(
        self, site_id: str, name: str, content: bytes, *, identity: dict, nodes: list,
        aliases: dict[str, str], evidence: list[str], apply: bool, backfill_distance: bool = False,
        backfill_chainage_prefix: bool = False, backfill_distance_display: bool = False,
        geometry_version_ids: list[str] | None = None, geometry_fingerprint: str = "",
    ) -> tuple[DesignData, dict]:
        data, audit = prepare_historical_design(content, identity=identity, nodes=nodes, aliases=aliases, evidence=evidence)
        repo = self._repository(site_id, write=apply)
        if geometry_version_ids:
            result = repo.backfill_workbook_geometry(
                name, data, version_ids=geometry_version_ids, apply=apply, expected_fingerprint=geometry_fingerprint,
            )
            return data, {**result, **audit}
        result = repo.ingest_published_workbook(
            name, data, apply=apply, backfill_distance=backfill_distance, backfill_chainage_prefix=backfill_chainage_prefix,
            backfill_distance_display=backfill_distance_display,
        )
        return data, {**result, **audit}

    def create_project(self, site_id: str, payload: DesignProjectCreate):
        return self._repository(site_id, write=True).create_project(payload.name, _default_data(payload.preset))

    def workspace(self, site_id: str, project_id: str, version_id: str = ""):
        return self._repository(site_id).workspace(project_id, version_id)

    def create_version(self, site_id: str, project_id: str, base_version_id: str):
        return self._repository(site_id, write=True).create_version(project_id, base_version_id)

    def save(self, site_id: str, project_id: str, version_id: str, payload: DesignSave):
        return self._repository(site_id, write=True).save(project_id, version_id, payload.revision, payload.data)

    def generate_preview(self, site_id: str, project_id: str, version_id: str, payload: DesignGenerateRequest):
        from netconsole.services.rail_transit.ap_design_calculation import calculate_design

        self._repository(site_id).check_draft(project_id, version_id, payload.revision)
        return calculate_design(payload.data.model_dump(), scope=project_id, auxiliary_id=payload.auxiliary_id)

    def engineering_preview(
        self, site_id: str, project_id: str, version_id: str, data: DesignData, interval_labels=None, *, actual_aps=(),
    ):
        from netconsole.core.ap_design_workflow import engineering_impact
        from netconsole.services.rail_transit.ap_design_engineering import engineering_preview

        stored, review = self._repository(site_id).engineering_context(project_id, version_id)
        point_labels = interval_labels().workspace(data) if interval_labels else None
        payload = data.model_dump()
        current = engineering_impact(stored.model_dump(), payload)
        active = {point.get("id") for point in data.points if point.get("active") is not False}
        result = engineering_preview(payload, project_id, point_labels, actual_aps=actual_aps)
        result["review"] = {
            "changed_sections": sorted(set(review["changed_sections"]) | set(current["changed_sections"])),
            "affected_point_ids": sorted((set(review["affected_point_ids"]) | set(current["affected_point_ids"])) & active),
        }
        return result

    def publish_preview(self, site_id: str, project_id: str, version_id: str, revision: int):
        return self._repository(site_id).publish_preview(project_id, version_id, revision)

    @staticmethod
    def has_preview_interval(data: dict, project_id: str, interval_id: str) -> bool:
        from netconsole.services.rail_transit.ap_design_engineering import engineering_preview

        projection = engineering_preview(data, project_id)
        return any(interval["id"] == interval_id for axis in projection["alignments"].values()
                   for interval in axis["intervals"])

    def publish(self, site_id: str, project_id: str, version_id: str, payload: DesignPublish):
        return self._repository(site_id, write=True).publish(project_id, version_id, payload)

    def published_points(
        self, site_id: str, station_uid: str = "", interval_ids: tuple[str, ...] = (), point_id: str = "",
    ) -> PublishedDesignPoints:
        return PublishedDesignPoints(items=self._repository(site_id).published_points(station_uid, interval_ids, point_id))

    def association_history(self, site_id: str, ap_uuid: str):
        return self._repository(site_id).association_history(ap_uuid)

    def change_association(self, site_id: str, ap_uuid: str, payload: DesignAssociationRequest):
        return self._repository(site_id, write=True).change_association(ap_uuid, payload)

    def change_station_associations(
        self, site_id: str, station_uid: str, requests: list[tuple[str, DesignAssociationRequest]],
        actual_ap_ids: Collection[str], formal_intervals: dict | None = None,
    ):
        identities = [ap_uuid for ap_uuid, _ in requests]
        if len(set(identities)) != len(identities):
            raise ApDesignError("AP_DESIGN_DUPLICATE_ACTUAL", "同一批次存在重复实际 AP", 422)
        if not set(identities) <= set(actual_ap_ids):
            invalid = "、".join(sorted(set(identities) - set(actual_ap_ids)))
            raise ApDesignError("AP_DESIGN_WRONG_STATION", f"实际 AP 未在当前车站通过精确 LLDP 确认：{invalid}", 409)
        scoped = [(ap_uuid, item.model_copy(update={"station_uid": station_uid})) for ap_uuid, item in requests]
        return self._repository(site_id, write=True).change_associations(scoped, formal_intervals=formal_intervals)
