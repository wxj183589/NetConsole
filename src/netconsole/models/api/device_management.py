from __future__ import annotations

from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator

from netconsole.models.api.common import ApiModel
from netconsole.models.device import (
    DEFAULT_PROJECT_PHASE,
    DEFAULT_WORK_SCOPE_STATUS,
    normalize_device_vendor_text,
    normalize_project_phase,
    normalize_work_scope_status,
    normalize_debugging_status,
    validate_device_vendor_type,
)
from netconsole.models.device_classification import (
    normalize_category_code,
    normalize_subcategory_code,
    validate_classification_selection,
)


DeviceConnectionStatus = Literal[
    "UNKNOWN",
    "TESTING",
    "REACHABLE",
    "UNREACHABLE",
    "AUTH_FAILED",
    "ERROR",
]
DeviceConnectionProtocol = Literal["SSH", "TELNET", "SNMP"]
DeviceBatchRefreshStatus = Literal[
    "ACCEPTED",
    "REUSED",
    "REJECTED",
    "SKIPPED",
    "RUNNING",
    "COMPLETED",
    "PARTIAL_SUCCESS",
    "FAILED",
    "CANCELLED",
]
DeviceImportMatchStrategy = Literal[
    "LEGACY_APPEND", "DEVICE_ID", "SITE_PRIMARY_IP", "DEVICE_NAME"
]
DeviceImportWriteMode = Literal["CREATE_ONLY", "UPDATE_ONLY", "UPSERT"]
DeviceSecretField = Literal[
    "ssh_password",
    "telnet_password",
    "tunnel1_password",
    "tunnel2_password",
    "snmp_ro_community",
]
ProjectPhaseValue = Literal[
    "phase_1", "phase_2", "phase_3", "other", "unspecified"
]
WorkScopeStatusValue = Literal["included", "excluded"]
DebuggingStatusValue = Literal["included", "excluded", "unspecified"]


class DeviceCapabilityDTO(ApiModel):
    ssh: bool = False
    ssh_port: int | None = None
    telnet: bool = False
    telnet_port: int | None = None
    snmp: bool = False
    snmp_versions: list[str] = Field(default_factory=list)
    snmp_port: int | None = None


class DeviceGroupOptionDTO(ApiModel):
    id: int
    name: str


class DeviceCategoryOptionDTO(ApiModel):
    code: str
    label: str
    subtypes: list[str] = Field(default_factory=list)
    subcategories: list[dict[str, str]] = Field(default_factory=list)


class DeviceClassificationSubcategoryDTO(ApiModel):
    code: str
    label: str
    device_roles: list[str] = Field(default_factory=list)


class DeviceClassificationCategoryDTO(ApiModel):
    code: str
    label: str
    subcategories: list[DeviceClassificationSubcategoryDTO] = Field(default_factory=list)


class DeviceClassificationVendorDTO(ApiModel):
    code: str
    value: str
    label: str
    categories: list[DeviceClassificationCategoryDTO] = Field(default_factory=list)


class DeviceClassificationCatalogDTO(ApiModel):
    version: str
    vendors: list[DeviceClassificationVendorDTO] = Field(default_factory=list)


class DeviceListItemDTO(ApiModel):
    id: int
    device_uuid: str
    name: str
    system_name: str = ""
    station: str = ""
    group_id: int | None = None
    group_name: str = "未分组"
    device_vendor: str = ""
    vendor_label: str = ""
    vendor_key: str = "unknown"
    collection_support: dict[str, object] = Field(default_factory=dict)
    device_category: str = "UNCLASSIFIED"
    device_category_label: str = "未分类"
    device_subcategory: str = "UNCLASSIFIED"
    device_subcategory_label: str = "未分类"
    device_role: str = ""
    device_type: str = ""
    device_model: str = ""
    model: str = ""
    serial_number: str = ""
    mac_address: str = ""
    login_protocol: str = ""
    remark: str = ""
    project_phase: ProjectPhaseValue = "unspecified"
    work_scope_status: WorkScopeStatusValue = "included"
    debugging_status: DebuggingStatusValue = "included"
    work_scope_reason: str = ""
    work_scope_updated_at: str = ""
    primary_address: str = ""
    backup_address: str = ""
    updated_at: str = ""
    metadata_updated_at: str = ""
    last_collected_at: str = ""
    last_collect_status: str = ""
    last_collect_task_id: str = ""
    capabilities: DeviceCapabilityDTO
    connection_status: DeviceConnectionStatus = "UNKNOWN"
    last_test_task_id: str = ""
    last_test_time: str = ""
    credential_status: str = "missing"
    credential_source: str = "none"
    credential_error_code: str = "CREDENTIAL_MISSING"
    credential_message: str = ""
    engineering_affiliation: str = "未关联轨道交通基础设施"


class DevicePageDTO(ApiModel):
    items: list[DeviceListItemDTO] = Field(default_factory=list)
    groups: list[DeviceGroupOptionDTO] = Field(default_factory=list)
    categories: list[DeviceCategoryOptionDTO] = Field(default_factory=list)
    classification_catalog: DeviceClassificationCatalogDTO = Field(
        default_factory=lambda: DeviceClassificationCatalogDTO(version="")
    )
    site_name: str = ""
    total: int = 0
    page: int = 1
    page_size: int = 50
    total_pages: int = 1


class DeviceFactDTO(ApiModel):
    system_name: str = ""
    model: str = ""
    serial_number: str = ""
    mac_address: str = ""
    software_version: str = ""
    bootrom_version: str = ""
    vendor: str = ""
    uptime: str = ""
    collected_at: str = ""


class DeviceTaskSummaryDTO(ApiModel):
    task_id: str
    task_type: str
    task_name: str
    status: str
    stage: str = ""
    message: str = ""
    created_time: str = ""
    updated_time: str = ""
    error_summary: str = ""


class DeviceCollectionSummaryDTO(ApiModel):
    collect_run_uuid: str
    collect_type: str
    status: str
    started_at: str
    ended_at: str = ""
    error_summary: str = ""


class DeviceErrorSummaryDTO(ApiModel):
    source: Literal["task", "collection"]
    time: str
    message: str


class DeviceConnectionCommandDTO(ApiModel):
    protocol: Literal["SSH", "TELNET"]
    command: str


class DeviceDetailItemDTO(DeviceListItemDTO):
    location: str = ""
    https_port: int | None = None
    web_url: str = ""
    ssh_username: str = ""
    telnet_username: str = ""
    tunnel_enabled: bool = False
    tunnel1_enabled: bool = False
    tunnel1_host: str = ""
    tunnel1_port: int | None = None
    tunnel1_username: str = ""
    tunnel2_enabled: bool = False
    tunnel2_host: str = ""
    tunnel2_port: int | None = None
    tunnel2_username: str = ""
    snmp_v1_enabled: bool = False
    snmp_v2c_enabled: bool = False
    snmp_timeout_ms: int = 2000
    snmp_retries: int = 1
    ssh_secret_configured: bool = False
    telnet_secret_configured: bool = False
    tunnel1_secret_configured: bool = False
    tunnel2_secret_configured: bool = False
    snmp_ro_secret_configured: bool = False
    remark: str = ""
    created_at: str = ""


class DeviceEditProfileDTO(DeviceDetailItemDTO):
    """设备编辑所需的非敏感事实；秘密只返回是否已配置。"""

    protocol: str | None = None
    port: int | None = None
    ssh_enabled: bool = False
    ssh_port: int = 22
    telnet_enabled: bool = False
    telnet_port: int = 23
    snmp_enabled: bool = False
    snmp_port: int = 161
    base_revision: str = ""
    line_uid: str = ""
    station_uid: str = ""
    section_uid: str = ""
    engineering_node_uid: str = ""
    construction_project_uid: str = ""
    service_station_uids: list[str] = Field(default_factory=list)


class DeviceCredentialRevealDTO(ApiModel):
    """仅供受保护的本机桌面会话按用户动作读取。"""

    device_uuid: str
    credential_field: DeviceSecretField
    value: str = ""


class DeviceDetailDTO(ApiModel):
    device: DeviceDetailItemDTO
    fact: DeviceFactDTO | None = None
    recent_tasks: list[DeviceTaskSummaryDTO] = Field(default_factory=list)
    recent_collection: DeviceCollectionSummaryDTO | None = None
    recent_errors: list[DeviceErrorSummaryDTO] = Field(default_factory=list)
    connection_commands: list[DeviceConnectionCommandDTO] = Field(default_factory=list)
    interfaces: list[dict[str, object | None]] = Field(default_factory=list)
    optical_modules: list[dict[str, object | None]] = Field(default_factory=list)
    lldp_neighbors: list[dict[str, object | None]] = Field(default_factory=list)
    trackside_ap_business: list[dict[str, object | None]] = Field(default_factory=list)


class DeviceInterfaceEngineeringOverrideRequest(ApiModel):
    project_phase_override: str | None = None
    debugging_status_override: Literal["included", "excluded", "unspecified"] | None = None
    collect_enabled_override: bool | None = None
    reason: str = Field(default="", max_length=1000)
    updated_by: str = Field(default="local_user", max_length=120)


class DeviceInterfaceEngineeringScopeDTO(ApiModel):
    device_uuid: str
    interface_name: str
    project_phase: str
    debugging_status: Literal["included", "excluded", "unspecified"]
    collect_enabled: bool
    project_phase_source: Literal["inherited", "custom"]
    debugging_status_source: Literal["inherited", "custom"]
    collect_enabled_source: Literal["inherited", "custom"]
    reason: str = ""
    updated_by: str = ""
    updated_at: str = ""


class DeviceWriteRequestDTO(ApiModel):
    """设备写入字段；普通详情不读秘密，清除必须显式声明。"""

    name: str = Field(min_length=1, max_length=120)
    system_name: str = Field(default="", max_length=120)
    station: str = Field(default="", max_length=120)
    location: str = Field(default="", max_length=200)
    group_id: int | None = Field(default=None, ge=1)
    device_vendor: str = Field(default="H3C", max_length=40)
    device_type: str = Field(default="SW", max_length=40)
    device_role: str = Field(default="", max_length=40)
    device_category: str = Field(default="", max_length=40)
    device_subcategory: str = Field(default="", max_length=40)
    project_phase: ProjectPhaseValue = DEFAULT_PROJECT_PHASE
    work_scope_status: WorkScopeStatusValue = DEFAULT_WORK_SCOPE_STATUS
    debugging_status: DebuggingStatusValue = "included"
    work_scope_reason: str = Field(default="", max_length=1000)
    primary_address: str = Field(default="", max_length=255)
    backup_address: str = Field(default="", max_length=255)
    ssh_enabled: bool = True
    ssh_port: int = Field(default=22, ge=1, le=65535)
    telnet_enabled: bool = False
    telnet_port: int = Field(default=23, ge=1, le=65535)
    snmp_enabled: bool = True
    snmp_v1_enabled: bool = False
    snmp_v2c_enabled: bool = True
    snmp_port: int = Field(default=161, ge=1, le=65535)
    https_port: int | None = Field(default=None, ge=1, le=65535)
    remark: str = Field(default="", max_length=1000)
    ssh_username: str = Field(default="", max_length=255)
    ssh_password: SecretStr | None = Field(default=None, repr=False)
    telnet_username: str = Field(default="", max_length=255)
    telnet_password: SecretStr | None = Field(default=None, repr=False)
    tunnel_enabled: bool = False
    tunnel1_enabled: bool = False
    tunnel1_host: str = Field(default="", max_length=255)
    tunnel1_port: int | None = Field(default=22, ge=1, le=65535)
    tunnel1_username: str = Field(default="", max_length=255)
    tunnel1_password: SecretStr | None = Field(default=None, repr=False)
    tunnel2_enabled: bool = False
    tunnel2_host: str = Field(default="", max_length=255)
    tunnel2_port: int | None = Field(default=22, ge=1, le=65535)
    tunnel2_username: str = Field(default="", max_length=255)
    tunnel2_password: SecretStr | None = Field(default=None, repr=False)
    snmp_ro_community: SecretStr | None = Field(default=None, repr=False)
    snmp_timeout_ms: int = Field(default=2000, ge=100, le=60000)
    snmp_retries: int = Field(default=1, ge=0, le=10)
    clear_secret_fields: list[DeviceSecretField] = Field(
        default_factory=list, max_length=5
    )

    @field_validator("device_vendor", mode="before")
    @classmethod
    def normalize_vendor(cls, value: object) -> str:
        return normalize_device_vendor_text(value)

    @field_validator("project_phase", mode="before")
    @classmethod
    def normalize_phase(cls, value: object) -> str:
        return normalize_project_phase(value)

    @field_validator("work_scope_status", mode="before")
    @classmethod
    def normalize_status(cls, value: object) -> str:
        return normalize_work_scope_status(value)

    @model_validator(mode="after")
    def validate_supported_vendor_type(self) -> "DeviceWriteRequestDTO":
        if self.device_role:
            if "device_type" in self.model_fields_set and self.device_type != self.device_role:
                raise ValueError("device_type 与 device_role 不一致")
            self.device_type = self.device_role
        self.device_vendor, self.device_type = validate_device_vendor_type(
            self.device_vendor, self.device_type
        )
        self.device_role = self.device_type
        self.device_category = normalize_category_code(self.device_category)
        self.device_subcategory = normalize_subcategory_code(
            self.device_subcategory
        )
        validate_classification_selection(
            self.device_vendor,
            self.device_category,
            self.device_subcategory,
            self.device_role,
        )
        return self


class DeviceFormConnectionTestRequestDTO(DeviceWriteRequestDTO):
    protocol: DeviceConnectionProtocol
    device_uuid: str = Field(default="", max_length=64)


class DeviceWriteDTO(ApiModel):
    action: Literal["created", "updated", "duplicated"]
    device: DeviceDetailItemDTO


class DevicePatchRequestDTO(ApiModel):
    expected_revision: str = Field(min_length=1, max_length=128)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    system_name: str | None = Field(default=None, max_length=120)
    location: str | None = Field(default=None, max_length=200)
    group_id: int | None = Field(default=None, ge=1)
    device_vendor: str | None = Field(default=None, max_length=40)
    device_type: str | None = Field(default=None, max_length=40)
    project_phase: ProjectPhaseValue | None = None
    work_scope_status: WorkScopeStatusValue | None = None
    work_scope_reason: str | None = Field(default=None, max_length=1000)
    primary_address: str | None = Field(default=None, max_length=255)
    backup_address: str | None = Field(default=None, max_length=255)
    protocol: str | None = Field(default=None, max_length=20)
    remark: str | None = Field(default=None, max_length=1000)
    model: str | None = Field(default=None, max_length=120)
    serial_number: str | None = Field(default=None, max_length=160)


class DeviceBatchFieldDTO(ApiModel):
    enabled: bool = False
    value: str | int | bool | None = None


class DeviceBatchEngineeringRelationDTO(ApiModel):
    enabled: bool = False
    relationship_type: Literal["device_node", "device_section", "ac_service", "train_mr"] = "device_node"
    action: Literal["create", "update", "terminate"] = "create"
    stable_target_id: str = Field(default="", max_length=160)
    relationship_id: str = Field(default="", max_length=240)
    values: dict[str, str] = Field(default_factory=dict)


class DeviceBatchMaintenanceFieldsDTO(ApiModel):
    system_name: DeviceBatchFieldDTO = Field(default_factory=DeviceBatchFieldDTO)
    location: DeviceBatchFieldDTO = Field(default_factory=DeviceBatchFieldDTO)
    group_id: DeviceBatchFieldDTO = Field(default_factory=DeviceBatchFieldDTO)
    device_vendor: DeviceBatchFieldDTO = Field(default_factory=DeviceBatchFieldDTO)
    device_type: DeviceBatchFieldDTO = Field(default_factory=DeviceBatchFieldDTO)
    device_category: DeviceBatchFieldDTO = Field(default_factory=DeviceBatchFieldDTO)
    device_subcategory: DeviceBatchFieldDTO = Field(default_factory=DeviceBatchFieldDTO)
    project_phase: DeviceBatchFieldDTO = Field(default_factory=DeviceBatchFieldDTO)
    work_scope_status: DeviceBatchFieldDTO = Field(default_factory=DeviceBatchFieldDTO)
    work_scope_reason: DeviceBatchFieldDTO = Field(default_factory=DeviceBatchFieldDTO)
    collection_enabled: DeviceBatchFieldDTO = Field(default_factory=DeviceBatchFieldDTO)
    backup_address: DeviceBatchFieldDTO = Field(default_factory=DeviceBatchFieldDTO)
    protocol: DeviceBatchFieldDTO = Field(default_factory=DeviceBatchFieldDTO)
    remark: DeviceBatchFieldDTO = Field(default_factory=DeviceBatchFieldDTO)
    engineering_relation: DeviceBatchEngineeringRelationDTO = Field(
        default_factory=DeviceBatchEngineeringRelationDTO
    )


class DeviceBatchMaintenancePreviewRequestDTO(ApiModel):
    device_uuids: list[str] = Field(min_length=1, max_length=500)
    expected_revision: str = Field(min_length=1, max_length=128)
    idempotency_key: str = Field(min_length=8, max_length=160)
    fields: DeviceBatchMaintenanceFieldsDTO


class DeviceBatchMaintenanceExecuteRequestDTO(ApiModel):
    batch_id: str = Field(min_length=8, max_length=160)
    idempotency_key: str = Field(min_length=8, max_length=160)


class DeviceBatchMaintenanceRetryRequestDTO(ApiModel):
    device_uuids: list[str] = Field(default_factory=list, max_length=500)
    idempotency_key: str = Field(min_length=8, max_length=160)


class DeviceBatchMaintenanceItemDTO(ApiModel):
    device_uuid: str
    device_name: str = ""
    status: Literal["pending", "success", "failed", "skipped", "not_supported"]
    before: dict[str, object | None] = Field(default_factory=dict)
    after: dict[str, object | None] = Field(default_factory=dict)
    changed_fields: list[str] = Field(default_factory=list)
    error_code: str = ""
    message: str = ""


class DeviceBatchMaintenanceDTO(ApiModel):
    batch_id: str
    site_id: str
    status: Literal["preview", "running", "completed", "partial", "failed"]
    base_revision: str
    created_at: str
    updated_at: str
    total: int
    success: int = 0
    failed: int = 0
    skipped: int = 0
    items: list[DeviceBatchMaintenanceItemDTO] = Field(default_factory=list)


class DeviceMaintenanceOptionDTO(ApiModel):
    value: str
    label: str
    parent_value: str | None = None


class DeviceMaintenanceUnsupportedFieldDTO(ApiModel):
    field: str
    reason_code: str = "NOT_SUPPORTED"
    message: str


class DeviceMaintenanceOptionsDTO(ApiModel):
    revision: str
    writable_fields: list[str] = Field(default_factory=list)
    unsupported_fields: list[DeviceMaintenanceUnsupportedFieldDTO] = Field(
        default_factory=list
    )
    lines: list[DeviceMaintenanceOptionDTO] = Field(default_factory=list)
    stations: list[DeviceMaintenanceOptionDTO] = Field(default_factory=list)
    sections: list[DeviceMaintenanceOptionDTO] = Field(default_factory=list)
    engineering_nodes: list[DeviceMaintenanceOptionDTO] = Field(default_factory=list)
    construction_projects: list[DeviceMaintenanceOptionDTO] = Field(default_factory=list)
    service_stations: list[DeviceMaintenanceOptionDTO] = Field(default_factory=list)
    work_statuses: list[DeviceMaintenanceOptionDTO] = Field(default_factory=list)


class DeviceMaintenancePatchRequestDTO(ApiModel):
    base_revision: str = Field(min_length=1, max_length=128)
    fields: dict[str, object | None] = Field(min_length=1, max_length=40)
    reason: str = Field(default="", max_length=1000)


class DeviceMaintenancePreviewRequestDTO(ApiModel):
    device_uuids: list[str] = Field(min_length=1, max_length=500)
    fields: dict[str, object | None] = Field(min_length=1, max_length=40)
    reason: str = Field(default="", max_length=1000)
    base_revision: str | None = Field(default=None, max_length=128)


class DeviceMaintenanceExecuteRequestDTO(ApiModel):
    preview_id: str = Field(min_length=8, max_length=160)
    base_revision: str = Field(min_length=1, max_length=128)
    explicit_confirmation: bool


class DeviceMaintenanceChangeDTO(ApiModel):
    field: str
    label: str
    before: object | None = None
    after: object | None = None
    changed: bool


class DeviceMaintenancePreviewItemDTO(ApiModel):
    device_uuid: str
    device_name: str = ""
    primary_address: str = ""
    project_phase: ProjectPhaseValue = "unspecified"
    work_scope_status: WorkScopeStatusValue = "included"
    changes: list[DeviceMaintenanceChangeDTO] = Field(default_factory=list)
    status: Literal["pending", "skipped", "invalid"] = "pending"
    message: str = ""


class DeviceMaintenancePreviewDTO(ApiModel):
    preview_id: str
    batch_id: str
    base_revision: str
    selected_count: int
    changed_count: int
    skipped_count: int
    items: list[DeviceMaintenancePreviewItemDTO] = Field(default_factory=list)


class DeviceMaintenanceResultItemDTO(ApiModel):
    device_uuid: str
    device_name: str = ""
    primary_address: str = ""
    status: Literal["success", "failed", "skipped"]
    message: str = ""
    changes: list[DeviceMaintenanceChangeDTO] = Field(default_factory=list)


class DeviceMaintenanceBatchResultDTO(ApiModel):
    batch_id: str
    audit_batch_id: str
    status: Literal["completed", "partial_failure", "failed"]
    success: int = 0
    failed: int = 0
    skipped: int = 0
    items: list[DeviceMaintenanceResultItemDTO] = Field(default_factory=list)
    created_at: str
    finished_at: str


class DeviceGroupDTO(DeviceGroupOptionDTO):
    device_count: int = 0


class DeviceGroupTotalsDTO(ApiModel):
    total: int = 0
    ungrouped: int = 0


class DeviceConnectionOverviewDTO(ApiModel):
    site_id: str
    total: int
    reachable: int
    unreachable: int
    error: int
    testing: int
    unknown: int


class DeviceGroupRequestDTO(ApiModel):
    name: str = Field(min_length=1, max_length=64)


class DeviceGroupAssignmentRequestDTO(ApiModel):
    device_uuids: list[str] = Field(min_length=1, max_length=500)
    group_id: int | None = Field(default=None, ge=1)


class DeviceGroupAssignmentDTO(ApiModel):
    success: int
    failed: int
    group_id: int | None = None


class DeviceClassificationUpdateRequestDTO(ApiModel):
    device_uuids: list[str] = Field(min_length=1, max_length=500)
    project_phase: ProjectPhaseValue | None = None
    work_scope_status: WorkScopeStatusValue | None = None
    debugging_status: DebuggingStatusValue | None = None
    device_vendor: str | None = Field(default=None, max_length=40)
    device_category: str | None = Field(default=None, max_length=40)
    device_subcategory: str | None = Field(default=None, max_length=40)
    reason: str = Field(default="", max_length=1000)

    @field_validator("project_phase", mode="before")
    @classmethod
    def normalize_phase(cls, value: object) -> str | None:
        return None if value is None else normalize_project_phase(value)

    @field_validator("work_scope_status", mode="before")
    @classmethod
    def normalize_status(cls, value: object) -> str | None:
        return None if value is None else normalize_work_scope_status(value)

    @field_validator("debugging_status", mode="before")
    @classmethod
    def normalize_debugging(cls, value: object) -> str | None:
        return None if value is None else normalize_debugging_status(value)

    @field_validator("device_vendor", mode="before")
    @classmethod
    def normalize_vendor(cls, value: object) -> str | None:
        return None if value is None else normalize_device_vendor_text(value)

    @field_validator("device_category", mode="before")
    @classmethod
    def normalize_category(cls, value: object) -> str | None:
        return None if value is None else normalize_category_code(value)

    @field_validator("device_subcategory", mode="before")
    @classmethod
    def normalize_subcategory(cls, value: object) -> str | None:
        return None if value is None else normalize_subcategory_code(value)

    @model_validator(mode="after")
    def validate_change(self) -> "DeviceClassificationUpdateRequestDTO":
        if all(
            value is None
            for value in (
                self.project_phase,
                self.work_scope_status,
                self.debugging_status,
                self.device_vendor,
                self.device_category,
                self.device_subcategory,
            )
        ):
            raise ValueError("至少提供一个要修改的分类或设备状态字段")
        return self


class DeviceClassificationBatchResultDTO(ApiModel):
    device_uuid: str
    device_name: str = ""
    success: bool = False
    message: str = ""
    device_vendor: str = ""
    device_category: str = ""
    device_subcategory: str = ""


class DeviceClassificationUpdateDTO(ApiModel):
    updated: int = 0
    failed: int | None = None
    results: list[DeviceClassificationBatchResultDTO] | None = None


class DeviceGroupDeleteDTO(ApiModel):
    deleted: bool = True


class DeviceDeletionTokenRequestDTO(ApiModel):
    device_uuids: list[str] = Field(min_length=1, max_length=500)
    require_optical_history_retention: bool = Field(
        default=False,
        strict=True,
        description="拒绝会清除设备光模块历史的删除；不保护其他专属数据，也不创建归档。",
    )


class DeviceDeleteHistoryCountsDTO(ApiModel):
    tasks: int = 0
    task_logs: int = 0
    config_backups: int = 0
    config_diffs: int = 0
    audit_records: int = 0
    other_records: int = 0
    shared_tasks: int = 0
    shared_task_logs: int = 0


class DeviceDeletePreviewDTO(ApiModel):
    device_uuid: str
    name: str = ""
    primary_address: str = ""
    history_counts: DeviceDeleteHistoryCountsDTO


class DeviceDeletionTokenDTO(ApiModel):
    confirmation_token: str
    device_uuids: list[str]
    expires_at: str
    devices: list[DeviceDeletePreviewDTO] = Field(default_factory=list)
    history_counts: DeviceDeleteHistoryCountsDTO = Field(
        default_factory=DeviceDeleteHistoryCountsDTO
    )


class DeviceDeleteRequestDTO(DeviceDeletionTokenRequestDTO):
    confirmation_token: str = Field(min_length=16, max_length=256)


class DeviceDeleteResultItemDTO(ApiModel):
    device_uuid: str
    name: str = ""
    primary_address: str = ""
    status: Literal["deleted", "already_deleted", "failed"]
    message: str = ""


class DeviceDeleteDTO(ApiModel):
    deleted: int
    device_uuids: list[str]
    results: list[DeviceDeleteResultItemDTO] = Field(default_factory=list)


class DeviceTaskReferenceDTO(ApiModel):
    task_id: str
    task_status: str
    action: str
    artifact_id: str = ""
    available: bool = False
    sha256: str = ""
    size_bytes: int = 0
    row_count: int = 0
    message: str = ""


class DeviceBatchRefreshItemDTO(ApiModel):
    device_uuid: str
    device_name: str = ""
    primary_address: str = ""
    vendor: str = ""
    device_type: str = ""
    profile_id: str = ""
    profile_version: int | None = None
    submission_status: Literal["ACCEPTED", "REUSED", "REJECTED", "SKIPPED"]
    status: DeviceBatchRefreshStatus
    task_id: str = ""
    task_status: str = ""
    collect_run_uuid: str = ""
    facts_updated: bool = False
    interfaces_updated: int = 0
    optical_modules_updated: int = 0
    lldp_neighbors_updated: int = 0
    started_at: str = ""
    finished_at: str = ""
    last_collected_at: str = ""
    error_message: str = ""
    reason_code: str = ""


class DeviceBatchRefreshSummaryDTO(ApiModel):
    total: int = 0
    accepted: int = 0
    reused: int = 0
    rejected: int = 0
    skipped: int = 0
    running: int = 0
    completed: int = 0
    partial_success: int = 0
    failed: int = 0
    cancelled: int = 0


class DeviceTaskBatchDTO(ApiModel):
    action: str
    tasks: list[DeviceTaskReferenceDTO] = Field(default_factory=list)
    batch_id: str = ""
    created_at: str = ""
    finished_at: str = ""
    terminal: bool = False
    summary: DeviceBatchRefreshSummaryDTO = Field(
        default_factory=DeviceBatchRefreshSummaryDTO
    )
    items: list[DeviceBatchRefreshItemDTO] = Field(default_factory=list)


class DeviceBatchRefreshRequestDTO(ApiModel):
    device_uuids: list[str] = Field(min_length=1, max_length=200)


class DeviceBatchConnectionRequestDTO(ApiModel):
    device_uuids: list[str] = Field(min_length=1, max_length=200)


class DeviceHealthCheckRequestDTO(ApiModel):
    device_uuids: list[str] = Field(min_length=1, max_length=200)
    concurrency_limit: int = Field(default=4, ge=1, le=8)


class DeviceHealthMetricDTO(ApiModel):
    code: str
    label: str
    status: Literal["PASS", "FAIL", "OBSERVED", "NOT_SUPPORTED"]
    value: str = ""
    message: str = ""


class DeviceHealthCheckItemDTO(ApiModel):
    device_uuid: str
    device_name: str = ""
    primary_address: str = ""
    target_address: str = ""
    target_role: str = ""
    target_protocol: str = ""
    target_port: int = 0
    status: Literal[
        "PENDING", "RUNNING", "SUCCESS", "PARTIAL_SUCCESS", "FAILED", "NOT_SUPPORTED", "CANCELLED"
    ] = "PENDING"
    health_state: Literal["OBSERVED", "UNKNOWN"] = "UNKNOWN"
    profile_id: str = ""
    metrics: list[DeviceHealthMetricDTO] = Field(default_factory=list)
    message: str = ""


class DeviceHealthCheckSummaryDTO(ApiModel):
    total: int = 0
    success: int = 0
    partial_success: int = 0
    failed: int = 0
    not_supported: int = 0
    cancelled: int = 0


class DeviceHealthCheckTaskDTO(ApiModel):
    task_id: str
    task_status: str
    terminal: bool = False
    stage: str = ""
    current: int = 0
    total: int = 0
    message: str = ""
    connection_timeout_seconds: int = 10
    command_timeout_seconds: int = 120
    summary: DeviceHealthCheckSummaryDTO = Field(default_factory=DeviceHealthCheckSummaryDTO)
    items: list[DeviceHealthCheckItemDTO] = Field(default_factory=list)


class DeviceImportPreviewRequestDTO(ApiModel):
    """CSV preview is multipart upload; browser paths are not accepted."""


class DeviceImportErrorDTO(ApiModel):
    line: int = 0
    device_name: str = ""
    field: str = ""
    raw_value: str = ""
    message: str
    code: str = ""


class DeviceImportRowResultDTO(ApiModel):
    line: int
    action: Literal[
        "CREATE", "UPDATE", "UNCHANGED", "NOT_FOUND", "CONFLICT", "INVALID"
    ]
    match_strategy: DeviceImportMatchStrategy
    match_basis: str = ""
    device_id: int | None = None
    device_name: str = ""
    original_primary_address: str = ""
    new_primary_address: str = ""
    message: str = ""
    error_code: str = ""
    warnings: list[str] = Field(default_factory=list)


class DeviceImportPreviewDTO(ApiModel):
    preview_token: str
    source_name: str
    source_sha256: str
    row_count: int
    total_rows: int = 0
    valid_rows: int = 0
    invalid_rows: int = 0
    collection_supported_rows: int = 0
    collection_unsupported_rows: int = 0
    vendor_summary: dict[str, int] = Field(default_factory=dict)
    device_type_summary: dict[str, int] = Field(default_factory=dict)
    create_count: int = 0
    update_count: int = 0
    conflict_count: int = 0
    unchanged_count: int = 0
    not_found_count: int = 0
    detected_encoding: str = ""
    match_strategy: DeviceImportMatchStrategy = "LEGACY_APPEND"
    write_mode: DeviceImportWriteMode = "CREATE_ONLY"
    columns: list[str] = Field(default_factory=list)
    errors: list[DeviceImportErrorDTO] = Field(default_factory=list)
    rows: list[DeviceImportRowResultDTO] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    duplicate_rows: list[int] = Field(default_factory=list)
    has_hard_errors: bool = False
    persistence: Literal["preview_only"] = "preview_only"


class DeviceImportConfirmRequestDTO(ApiModel):
    preview_token: str = Field(min_length=16, max_length=256)
    duplicate_strategy: Literal["reject", "skip", "create_new"] = "reject"


class DeviceExportRequestDTO(ApiModel):
    device_uuids: list[str] = Field(default_factory=list, max_length=500)
    export_scope: Literal["selected", "filtered_all"] | None = None
    search: str = Field(default="", max_length=200)
    vendor: str = Field(default="", max_length=40)
    device_type: str = Field(default="", max_length=40)
    group_filter: int | Literal["__ungrouped__"] | None = None
    project_phase: Literal[
        "all", "phase_1", "phase_2", "phase_3", "other", "unspecified"
    ] = "all"
    work_scope_status: Literal["all", "included", "excluded"] = "included"
    debugging_status: Literal["all", "included", "excluded", "unspecified"] = "all"
    group_values: list[str] = Field(default_factory=list, max_length=100)
    vendor_values: list[str] = Field(default_factory=list, max_length=100)
    device_type_values: list[str] = Field(default_factory=list, max_length=100)
    device_category_values: list[str] = Field(default_factory=list, max_length=100)
    device_subcategory_values: list[str] = Field(default_factory=list, max_length=100)
    project_phase_values: list[str] = Field(default_factory=list, max_length=100)
    work_scope_status_values: list[str] = Field(default_factory=list, max_length=100)
    debugging_status_values: list[str] = Field(default_factory=list, max_length=100)
    connection_status_values: list[str] = Field(default_factory=list, max_length=6)
    include_credentials: bool = False


class DeviceSecureCrtExportRequestDTO(DeviceExportRequestDTO):
    pass


class DeviceExternalTerminalRequestDTO(ApiModel):
    terminal_type: Literal["securecrt", "putty", "xshell", "openssh"] = "securecrt"


class DeviceExternalTerminalActionDTO(ApiModel):
    native_action: Literal["launchTerminal"] = "launchTerminal"
    device_uuid: str
    terminal_type: Literal["securecrt", "putty", "xshell", "openssh"]
    success: Literal[True] = True
    code: str
    message: str = ""


class DeviceExternalTerminalBatchRequestDTO(ApiModel):
    device_uuids: list[str] = Field(min_length=1, max_length=200)
    terminal_type: Literal["securecrt", "putty", "xshell", "openssh"] = "securecrt"
    confirmation_token: str = Field(default="", max_length=256)


class DeviceExternalTerminalConfirmationRequestDTO(ApiModel):
    device_uuids: list[str] = Field(min_length=21, max_length=200)
    terminal_type: Literal["securecrt", "putty", "xshell", "openssh"] = "securecrt"


class DeviceExternalTerminalConfirmationDTO(ApiModel):
    confirmation_token: str
    device_uuids: list[str]
    terminal_type: Literal["securecrt", "putty", "xshell", "openssh"]
    expires_at: str


class DeviceExternalTerminalBatchDTO(ApiModel):
    terminal_type: Literal["securecrt", "putty", "xshell", "openssh"]
    success: int = 0
    failed: int = 0
    failures: list[str] = Field(default_factory=list)


class DeviceExternalTerminalPreflightRequestDTO(ApiModel):
    device_uuids: list[str] = Field(min_length=1, max_length=200)
    terminal_type: Literal["securecrt", "putty", "xshell", "openssh"] = "securecrt"


class DeviceExternalTerminalPreflightItemDTO(ApiModel):
    device_uuid: str
    available: bool = False
    reason: str = ""


class DeviceExternalTerminalPreflightDTO(ApiModel):
    terminal_type: Literal["securecrt", "putty", "xshell", "openssh"]
    launchable_devices: list[str] = Field(default_factory=list)
    skipped_devices: list[DeviceExternalTerminalPreflightItemDTO] = Field(default_factory=list)


class DeviceExternalTerminalSettingsDTO(ApiModel):
    terminal_type: Literal["securecrt", "putty", "xshell", "openssh"] = "securecrt"
    securecrt_path: str = ""
    xshell_path: str = ""
    putty_path: str = ""
    openssh_path: str = ""
    pass_password: bool = False


class DeviceExternalTerminalSettingsUpdateDTO(DeviceExternalTerminalSettingsDTO):
    securecrt_path: str = Field(default="", max_length=1024)
    xshell_path: str = Field(default="", max_length=1024)
    putty_path: str = Field(default="", max_length=1024)
    openssh_path: str = Field(default="", max_length=1024)


class DeviceConnectionTestRequestDTO(ApiModel):
    protocol: DeviceConnectionProtocol


class DeviceConnectionTestDTO(ApiModel):
    task_id: str
    task_status: str
    device_uuid: str
    protocol: DeviceConnectionProtocol | None = None
    success: bool | None = None
    result_status: str = ""
    failure_category: str = ""
    error_code: str = ""
    summary: str = ""
    retryable: bool = False
    suggested_action: str = ""
    message: str = ""
    safe_message: str = ""
    method: str = ""
    host: str = ""
    port: int | None = None
    latency_ms: int | None = None
    elapsed_ms: int | None = None
    tested_at: str = ""
    system_name: str = ""
    model: str = ""
    os_family: str = ""
    interface_count: int | None = None
    error_type: str = ""
    suggestion: str = ""
    created_time: str = ""
    updated_time: str = ""


class DeviceConnectionHealthCheckRequestDTO(ApiModel):
    device_uuids: list[str] = Field(min_length=1, max_length=200)
    concurrency_limit: int = Field(default=4, ge=1, le=8)


class DeviceConnectionHealthCheckItemDTO(ApiModel):
    device_uuid: str
    device_name: str = ""
    primary_address: str = ""
    connection_status: Literal["PENDING", "RUNNING", "SUCCESS", "FAILED", "CANCELLED"] = "PENDING"
    connection: DeviceConnectionTestDTO | None = None
    health_status: Literal[
        "PENDING", "RUNNING", "SUCCESS", "PARTIAL_SUCCESS", "FAILED", "NOT_SUPPORTED", "SKIPPED", "CANCELLED"
    ] = "PENDING"
    health_state: Literal["OBSERVED", "UNKNOWN"] = "UNKNOWN"
    profile_id: str = ""
    metrics: list[DeviceHealthMetricDTO] = Field(default_factory=list)
    message: str = ""


class DeviceConnectionHealthCheckSummaryDTO(ApiModel):
    total: int = 0
    connection_success: int = 0
    connection_failed: int = 0
    health_success: int = 0
    health_partial_success: int = 0
    health_failed: int = 0
    health_not_supported: int = 0
    cancelled: int = 0


class DeviceConnectionHealthCheckTaskDTO(ApiModel):
    task_id: str
    task_status: str
    terminal: bool = False
    stage: str = ""
    current: int = 0
    total: int = 0
    message: str = ""
    connection_timeout_seconds: int = 10
    command_timeout_seconds: int = 120
    summary: DeviceConnectionHealthCheckSummaryDTO = Field(
        default_factory=DeviceConnectionHealthCheckSummaryDTO
    )
    items: list[DeviceConnectionHealthCheckItemDTO] = Field(default_factory=list)


__all__ = [name for name in globals() if name.endswith("DTO")]
