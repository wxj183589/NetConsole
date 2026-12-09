"""Read-only infrastructure workbench contracts."""

from typing import Literal

from pydantic import Field

from netconsole.models.api.common import ApiModel
from netconsole.models.api.rail_transit_base_data import MileageDTO, SectionDTO, StationDTO

ConstructionStage = Literal["phase_1", "phase_2", "phase_3", "other", "unspecified"]
DebuggingStatus = Literal["included", "excluded", "unspecified"]
ApDirection = Literal["up", "down", "not_applicable", "unspecified"]
ApAreaType = Literal[
    "section",
    "stabling",
    "access_line",
    "turnback_track",
    "crossover",
    "tail_track",
    "loop",
    "siding",
    "other",
    "unspecified",
]


class OrganizationEngineeringPropertyDTO(ApiModel):
    project_id: str
    project_name: str = ""
    construction_stage: ConstructionStage = "unspecified"
    debugging_status: DebuggingStatus = "unspecified"


class InfrastructureDeviceDTO(ApiModel):
    device_uuid: str
    name: str
    vendor: str = ""
    platform: str = ""
    primary_address: str = ""
    model: str = ""
    project_phase: str | None = None
    work_scope_status: Literal["included", "excluded"] | None = None
    debugging_status: Literal["included", "excluded", "unspecified"] | None = None
    device_type: str
    device_role: str = ''
    role: str = ""
    engineering_properties: list[OrganizationEngineeringPropertyDTO] = Field(default_factory=list)
    service_stations: list[str] = Field(default_factory=list)
    section_uid: str | None = None
    source: Literal["engineering", "legacy_station"]


class InfrastructureNameDTO(ApiModel):
    name: str
    name_type: str
    source: str
    valid_from: str | None = None
    valid_to: str | None = None


class InfrastructureProjectDTO(ApiModel):
    project_id: str
    name: str
    stage: str


class InfrastructureNodeDTO(ApiModel):
    operational_status: Literal["operating", "construction", "trial", "accepted", "awaiting_opening", "planned", "unverified"] = "unverified"
    status_source: str = ""
    verified_on: str = ""
    center_mileage_m: float | None = None
    transfer_lines: list[str] | None = None
    district: str = ""
    engineering_name: str = ""
    formal_name: str = ""
    formal_name_source: str = ""
    uid: str
    kind: Literal["station", "depot", "parking_yard", "cocc", "bocc", "train", "section"]
    code: str = ""
    name: str
    source: Literal["engineering", "legacy_station", "legacy_train"]
    station: StationDTO | None = None
    aliases: list[InfrastructureNameDTO] = Field(default_factory=list)
    projects: list[InfrastructureProjectDTO] = Field(default_factory=list)
    devices: list[InfrastructureDeviceDTO] = Field(default_factory=list)
    sections: list[SectionDTO] = Field(default_factory=list)
    ac_service_stations: list[str] = Field(default_factory=list)
    parent_uid: str = ""
    sort_order: int = 0
    custom: bool = False
    construction_stage: ConstructionStage = "unspecified"
    debugging_status: DebuggingStatus = "unspecified"
    remark: str = ""
    small_mileage_interval_uid: str = ""
    large_mileage_interval_uid: str = ""


class InfrastructureDTO(ApiModel):
    site_id: str
    site_name: str
    line_name: str
    schema_available: bool = False
    organization_initialized: bool = False
    organization_writable: bool = False
    device_count: int
    unassociated_device_count: int
    unresolved_binding_count: int
    nodes: list[InfrastructureNodeDTO] = Field(default_factory=list)
    unassociated_devices: list[InfrastructureDeviceDTO] = Field(default_factory=list)


class OrganizationAssetDTO(ApiModel):
    device_uuid: str
    name: str
    address: str = ""
    mac: str = ""
    serial: str = ""
    device_type: str = ""
    group_name: str = ""
    node_uids: list[str] = Field(default_factory=list)
    project_ids: list[str] = Field(default_factory=list)
    engineering_properties: list[OrganizationEngineeringPropertyDTO] = Field(default_factory=list)
    legacy_project_phase: str | None = None
    legacy_work_scope_status: Literal["included", "excluded"] | None = None
    legacy_debugging_status: Literal["included", "excluded", "unspecified"] | None = None


class OrganizationCatalogDTO(ApiModel):
    revision: str
    devices: list[OrganizationAssetDTO]
    projects: list[InfrastructureProjectDTO]


class OrganizationBatchRequest(ApiModel):
    revision: str = Field(min_length=1, max_length=40)
    device_uuids: list[str] = Field(min_length=1, max_length=500)
    node_uid: str = Field(default="", max_length=160)
    add_projects: list[str] = Field(default_factory=list, max_length=50)
    remove_projects: list[str] = Field(default_factory=list, max_length=50)
    property_project_ids: list[str] = Field(default_factory=list, max_length=50)
    construction_stage: ConstructionStage | None = None
    debugging_status: DebuggingStatus | None = None
    explicit_confirmation: bool = False


class OrganizationAssetChangeDTO(ApiModel):
    before: OrganizationAssetDTO
    after: OrganizationAssetDTO


class OrganizationBatchFailureDTO(ApiModel):
    device_uuid: str
    code: str
    message: str


class OrganizationBatchResultDTO(ApiModel):
    revision: str
    changes: list[OrganizationAssetChangeDTO]
    failures: list[OrganizationBatchFailureDTO] = Field(default_factory=list)


class OrganizationNodeRequest(ApiModel):
    historical_names: list[str] = Field(default_factory=list, max_length=50)
    engineering_name: str | None = Field(default=None, max_length=120)
    formal_name: str | None = Field(default=None, max_length=120)
    formal_name_source: str | None = Field(default=None, max_length=500)
    revision: str = Field(min_length=1, max_length=40)
    node_uid: str = Field(default="", max_length=160)
    parent_uid: str = Field(default="", max_length=160)
    kind: Literal["station", "depot", "parking_yard", "cocc", "bocc"]
    name: str = Field(default="", max_length=120)
    code: str = Field(default="", max_length=50)
    sort_order: int = Field(default=0, ge=-10000, le=10000)
    construction_stage: ConstructionStage = "unspecified"
    debugging_status: DebuggingStatus = "unspecified"
    remark: str = Field(default="", max_length=1000)
    explicit_confirmation: bool = False


class OrganizationNodeOperationRequest(ApiModel):
    revision: str = Field(min_length=1, max_length=40)
    target_uid: str = Field(default="", max_length=160)
    explicit_confirmation: bool = False


class OrganizationDeviceReassignmentRequest(ApiModel):
    revision: str = Field(min_length=1, max_length=40)
    device_uuids: list[str] = Field(default_factory=list, min_length=1, max_length=200)
    target_uid: str = Field(min_length=1, max_length=160)
    explicit_confirmation: bool = False


class OrganizationNodeDependencyItemDTO(ApiModel):
    item_id: str = ""
    label: str
    source: str = ""
    device_uuid: str = ""
    device_name: str = ""
    archive_path: str = ""


class OrganizationNodeDependencyDTO(ApiModel):
    kind: str
    label: str
    count: int = Field(ge=0)
    items: list[str] = Field(default_factory=list)
    details: list[OrganizationNodeDependencyItemDTO] = Field(default_factory=list)


class OrganizationNodePreflightDTO(ApiModel):
    node_uid: str
    node_name: str
    node_code: str = ""
    node_type: Literal["station", "depot", "parking_yard", "cocc", "bocc"]
    station_id: str = ""
    source_kind: str = ""
    revision: str
    status: Literal["CAN_DELETE", "REQUIRES_MERGE", "BLOCKED"]
    can_delete: bool = False
    dependencies: list[OrganizationNodeDependencyDTO] = Field(default_factory=list)


class OrganizationNodeOperationResultDTO(ApiModel):
    node_uid: str
    target_uid: str = ""
    revision: str
    status: Literal["DELETED", "MERGED"]


class OrganizationDeviceReassignmentResultDTO(ApiModel):
    revision: str
    moved_count: int = 0
    preflight: OrganizationNodePreflightDTO


class InfrastructureSwitchApDTO(ApiModel):
    row_id: str
    ap_uuid: str
    ap_name: str
    interface_name: str
    link_status: str


class InfrastructureSwitchApsDTO(ApiModel):
    items: list[InfrastructureSwitchApDTO] = Field(default_factory=list)
    total: int
    page: int
    page_size: int


class InfrastructureSwitchApContextDTO(InfrastructureSwitchApDTO):
    identity_match_status: str = "unresolved"
    recognition_status: str = "unidentified"
    primary_reason_label: str = ""
    section_ids: list[str] = Field(default_factory=list)


class InfrastructureSwitchApContextPageDTO(ApiModel):
    items: list[InfrastructureSwitchApContextDTO] = Field(default_factory=list)
    total: int
    page: int
    page_size: int
    partial_data: bool = False
    unavailable_sources: list[str] = Field(default_factory=list)


class ApEngineeringAssignmentDTO(ApiModel):
    ap_identity_entity_id: str
    station_uid: str = ""
    station_name: str = ""
    direction: ApDirection = "unspecified"
    section_uid: str = ""
    section_name: str = ""
    area_type: ApAreaType = "unspecified"
    updated_at: str = ""


class StationApResourceDTO(ApiModel):
    row_id: str
    ap_identity_entity_id: str = ""
    ap_uuid: str = ""
    ap_name: str = ""
    ap_mac: str = ""
    serial_number: str = ""
    model: str = ""
    mileage: MileageDTO | None = None
    switch_device_uuid: str = ""
    switch_name: str = ""
    interface_name: str = ""
    link_status: str = ""
    recognition_status: Literal["identified", "unidentified"] = "unidentified"
    physical_station_uid: str = ""
    physical_station_id: str = ""
    physical_station_name: str = ""
    physical_station_source: str = ""
    station_affiliation_status: Literal["confirmed", "conflict", "unresolved"] = (
        "unresolved"
    )
    station_affiliation_reason: str = ""
    assignment: ApEngineeringAssignmentDTO | None = None
    assignment_candidate: ApEngineeringAssignmentDTO | None = None


class StationSwitchDTO(ApiModel):
    device_uuid: str
    name: str
    ap_count: int = 0


class StationAreaGroupDTO(ApiModel):
    key: str
    label: str
    area_type: ApAreaType
    direction: ApDirection = "not_applicable"
    section_uids: list[str] = Field(default_factory=list)
    ap_count: int = 0


class StationWorkspaceDTO(ApiModel):
    revision: str
    station_uid: str
    station_name: str
    station_code: str = ""
    line_name: str = ""
    construction_stage: ConstructionStage = "unspecified"
    work_scope_status: Literal["included", "excluded"] | None = None
    platform_layout: str = "unknown"
    direction_rule: str = "小里程 → 大里程 = 上行；大里程 → 小里程 = 下行"
    direction_configured: bool = False
    writable: bool = False
    switches: list[StationSwitchDTO] = Field(default_factory=list)
    aps: list[StationApResourceDTO] = Field(default_factory=list)
    interval_aps: list[StationApResourceDTO] = Field(default_factory=list)
    sections: list[SectionDTO] = Field(default_factory=list)
    area_groups: list[StationAreaGroupDTO] = Field(default_factory=list)


class ApAssignmentBatchRequest(ApiModel):
    revision: str = Field(min_length=1, max_length=40)
    ap_identity_entity_ids: list[str] = Field(min_length=1, max_length=500)
    station_uid: str = Field(min_length=1, max_length=160)
    direction: ApDirection
    section_uid: str = Field(default="", max_length=200)
    area_type: ApAreaType
    explicit_confirmation: bool = False


class ApAssignmentChangeDTO(ApiModel):
    before: ApEngineeringAssignmentDTO | None = None
    after: ApEngineeringAssignmentDTO | None = None


class ApAssignmentBatchResultDTO(ApiModel):
    revision: str
    changes: list[ApAssignmentChangeDTO] = Field(default_factory=list)
    failures: list[OrganizationBatchFailureDTO] = Field(default_factory=list)
