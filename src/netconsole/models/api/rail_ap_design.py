"""API contracts for the versioned engineering design workspace."""

from typing import Any, Literal

from pydantic import Field

from netconsole.models.api.common import ApiModel
from netconsole.models.api.rail_transit_base_data import SectionDTO

DesignRow = dict[str, Any]
VersionStatus = Literal["draft", "published", "archived"]
DesignBaselineStatus = Literal["CURRENT", "CONFIRMED", "PENDING_CONFIRMATION"]


class DesignData(ApiModel):
    project_engineering: DesignRow = Field(default_factory=dict)
    facility_counts: list[DesignRow] = Field(default_factory=list, max_length=10000)
    rules: DesignRow = Field(default_factory=dict)
    stations: list[DesignRow] = Field(default_factory=list, max_length=4000)
    left: DesignRow = Field(default_factory=dict)
    right: DesignRow = Field(default_factory=dict)
    chainages: list[DesignRow] = Field(default_factory=list, max_length=10000)
    chainage_segments: list[DesignRow] = Field(default_factory=list, max_length=10000)
    regions: list[DesignRow] = Field(default_factory=list, max_length=10000)
    auxiliary: list[DesignRow] = Field(default_factory=list, max_length=10000)
    points: list[DesignRow] = Field(default_factory=list, max_length=50000)


class DesignProject(ApiModel):
    id: str
    name: str
    published_version_id: str | None = None
    baseline_version_id: str | None = None
    baseline_status: DesignBaselineStatus = "PENDING_CONFIRMATION"


class DesignProjects(ApiModel):
    items: list[DesignProject]


class DesignStationPlanningSummary(ApiModel):
    station_id: str = ""
    station_uid: str = ""
    station_name: str = ""
    location_class: Literal["station", "auxiliary", "unassigned"] = "unassigned"
    baseline_count: int = 0
    current_count: int = 0
    added_count: int = 0
    removed_count: int = 0
    moved_in_count: int = 0
    moved_out_count: int = 0
    associated_count: int = 0
    pending_count: int = 0
    review_required_count: int = 0
    management_vlans: list[str] = Field(default_factory=list)
    remark: str = ""
    point_ids: list[str] = Field(default_factory=list)


class DesignPlanningSummary(ApiModel):
    project_id: str
    baseline_version_id: str | None = None
    current_version_id: str | None = None
    baseline_status: DesignBaselineStatus = "PENDING_CONFIRMATION"
    baseline_total: int = 0
    current_total: int = 0
    associated_total: int = 0
    pending_total: int = 0
    items: list[DesignStationPlanningSummary] = Field(default_factory=list)


class DesignVersion(ApiModel):
    id: str
    number: int
    status: VersionStatus
    revision: int
    created_at: str = ""


class DesignVersionDetail(DesignVersion):
    data: DesignData


class DesignWorkspace(ApiModel):
    project: DesignProject
    versions: list[DesignVersion]
    version: DesignVersionDetail
    point_interval_labels: dict[str, str] = Field(default_factory=dict)


class DesignProjectCreate(ApiModel):
    name: str = Field(min_length=1, max_length=120)
    preset: Literal["custom", "hangzhou_9_15", "taizhou_s2"] = "custom"


class DesignVersionCreate(ApiModel):
    base_version_id: str = Field(default="", max_length=80)


class DesignRevision(ApiModel):
    revision: int = Field(ge=0)


class DesignSave(DesignRevision):
    data: DesignData


class DesignEngineeringPreview(ApiModel):
    data: DesignData


class DesignGenerateRequest(DesignSave):
    auxiliary_id: str = Field(default="", max_length=80)


class DesignPublish(DesignRevision):
    explicit_confirmation: Literal[True]
    expected_published_version_id: str | None = Field(max_length=80)


class DesignBaselineConfirm(ApiModel):
    version_id: str = Field(min_length=1, max_length=80)
    explicit_confirmation: Literal[True]


class DesignPublishPreview(ApiModel):
    expected_published_version_id: str | None
    added: list[DesignRow]
    changed: list[DesignRow]
    removed: list[DesignRow]
    engineering_changes: list[str] = Field(default_factory=list)
    review_point_ids: list[str] = Field(default_factory=list)


class PublishedDesignPoint(ApiModel):
    association_device_missing: bool = False
    formal_interval_status: Literal["CONFIRMED", "RESOLVED", "MISSING_SOURCE", "AMBIGUOUS", "UNLINKED", "REVIEW_REQUIRED"] = "UNLINKED"
    formal_interval_candidates: list[SectionDTO] = Field(default_factory=list)
    formal_interval_uid: str = ""
    formal_section_uid: str = ""
    formal_section_name: str = ""
    formal_start_station: str = ""
    formal_end_station: str = ""
    confirmed_formal_interval_uid: str = ""
    project_id: str
    version_id: str
    version_number: int
    point: DesignRow
    from_station_uid: str = ""
    to_station_uid: str = ""
    owner_station_uid: str = ""
    owner_station_name: str = ""
    physical_interval_label: str = ""
    association: "DesignAssociation | None" = None


class PublishedDesignPoints(ApiModel):
    items: list[PublishedDesignPoint]


class DesignAssociationRequest(ApiModel):
    action: Literal["link", "replace", "close", "unlink"]
    explicit_confirmation: Literal[True]
    point_id: str = Field(default="", max_length=80)
    expected_association_id: str = Field(default="", max_length=80)
    expected_published_version_id: str = Field(default="", max_length=80)
    expected_replaced_association_id: str = Field(default="", max_length=80)
    reason: str = Field(default="", max_length=500)
    station_uid: str = Field(default="", max_length=160)
    migration_from_uid: str = Field(default="", max_length=200)
    migration_to_uid: str = Field(default="", max_length=200)
    migration_evidence: str = Field(default="", max_length=500)


class DesignAssociationBatchItem(DesignAssociationRequest):
    ap_uuid: str = Field(min_length=1, max_length=80)


class DesignAssociationBatchRequest(ApiModel):
    station_uid: str = Field(min_length=1, max_length=160)
    items: list[DesignAssociationBatchItem] = Field(min_length=1, max_length=100)


class DesignAssociation(ApiModel):
    id: str
    ap_uuid: str
    point_id: str
    version_id: str
    status: Literal["active", "replaced", "closed", "unlinked"]
    review_required: bool
    created_at: str
    updated_at: str


class DesignAssociationEvent(ApiModel):
    action: Literal["link", "replace", "close", "unlink"]
    before: DesignAssociation | None = None
    after: DesignAssociation | None = None
    created_at: str
    actor: str = ""
    reason: str = ""
    design_snapshot: DesignRow | None = None
    before_design_snapshot: DesignRow | None = None


class DesignAssociationHistory(ApiModel):
    current: DesignAssociation | None = None
    history: list[DesignAssociationEvent]
