from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from netconsole.models.api.common import ApiModel


class DeviceDetailSourceDTO(ApiModel):
    available: bool = True
    source: str
    collected_at: str | None = None
    task_id: str | None = None
    reason: str | None = None


class DevicePlatformFactsDTO(ApiModel):
    vendor: str
    role: str
    platform: str
    software_version: str | None = None
    software_major: str | None = None
    software_release: str | None = None
    source: str
    confidence: Literal["high", "medium", "low", "unknown"]
    collected_at: str | None = None


class DeviceDetailCapabilityDTO(ApiModel):
    capability_id: str
    available: bool
    executable: bool = False
    source: str
    reason: str | None = None
    profile_id: str | None = None
    profile_version: int | None = None
    compatibility: str | None = None
    risk: str | None = None
    real_device_status: str | None = None


class DeviceOverviewCountsDTO(ApiModel):
    interfaces: int | None = None
    transceivers: int | None = None
    lldp_neighbors: int | None = None
    recent_tasks: int | None = None
    config_snapshots: int | None = None


class DeviceOverviewTaskFactDTO(ApiModel):
    task_id: str
    task_type: str
    status: str
    updated_at: str
    finished_at: str | None = None
    message: str | None = None


class DeviceOverviewTaskFactsDTO(ApiModel):
    recent_task_count: int | None = None
    active_task_count: int | None = None
    latest_running_task: DeviceOverviewTaskFactDTO | None = None
    latest_successful_task: DeviceOverviewTaskFactDTO | None = None
    latest_failed_task: DeviceOverviewTaskFactDTO | None = None
    latest_error: str | None = None
    truncated: bool = False


class DeviceEngineeringContextDTO(ApiModel):
    """Read-only projection from the rail infrastructure authority."""

    point_id: str = ""
    identity_entity_id: str = ""
    device_uuid: str = ""
    device_name: str = ""
    device_type: str = ""
    line_id: str = ""
    station_id: str = ""
    station_name: str = ""
    section_ids: list[str] = Field(default_factory=list)
    project_ids: list[str] = Field(default_factory=list)
    physical_location: str = ""
    service_scope: list[dict[str, str]] = Field(default_factory=list)
    relationship_revision: str = ""
    context_updated_at: str = ""
    temporal_scope: Literal["current", "historical"] = "current"
    effective_at: str = ""
    identity_status: str = "unconfirmed"
    reason_code: str = ""
    available: bool = False
    affiliation_status: Literal["associated", "unassociated", "unavailable", "conflict", "stale", "historical", "not_found", "unconfirmed"] = "unavailable"
    line_name: str = ""
    node_uid: str = ""
    node_type: str = ""
    node_code: str = ""
    node_name: str = ""
    role: str = ""
    project_names: list[str] = Field(default_factory=list)
    construction_stages: list[str] = Field(default_factory=list)
    debugging_statuses: list[Literal["included", "excluded", "unspecified"]] = Field(default_factory=list)
    service_stations: list[str] = Field(default_factory=list)
    service_sections: list[str] = Field(default_factory=list)
    source: str = "rail_infrastructure_query"


class DeviceOverviewDTO(ApiModel):
    device_uuid: str
    name: str
    system_name: str | None = None
    device_type: str | None = None
    project_phase: str = "unspecified"
    work_scope_status: str = "included"
    debugging_status: str = "included"
    work_scope_reason: str | None = None
    work_scope_updated_at: str | None = None
    station: str | None = None
    location: str | None = None
    primary_address: str | None = None
    backup_address: str | None = None
    protocol: str | None = None
    port: int | None = None
    group_id: int | None = None
    group_name: str | None = None
    cpu_usage: float | None = None
    memory_usage: float | None = None
    model: str | None = None
    serial_number: str | None = None
    mac_address: str | None = None
    bootrom_version: str | None = None
    uptime: str | None = None
    connection_status: str = "UNKNOWN"
    platform_facts: DevicePlatformFactsDTO
    capabilities: list[DeviceDetailCapabilityDTO] = Field(default_factory=list)
    command_profile: DeviceDetailCapabilityDTO
    visible_sections: list[
        Literal[
            "overview",
            "interfaces",
            "optical",
            "lldp",
            "configuration",
            "tasks",
            "business",
        ]
    ]
    task_facts: DeviceOverviewTaskFactsDTO
    counts: DeviceOverviewCountsDTO = Field(default_factory=DeviceOverviewCountsDTO)
    snapshot: DeviceDetailSourceDTO
    engineering_context: DeviceEngineeringContextDTO = Field(
        default_factory=DeviceEngineeringContextDTO
    )


class DeviceInterfaceEngineeringScopeDTO(ApiModel):
    project_phase: str = "unspecified"
    debugging_status: Literal["included", "excluded", "unspecified"] = "unspecified"
    collect_enabled: bool = True
    project_phase_source: Literal["inherited", "custom"] = "inherited"
    debugging_status_source: Literal["inherited", "custom"] = "inherited"
    collect_enabled_source: Literal["inherited", "custom"] = "inherited"
    reason: str = ""
    updated_by: str = ""
    updated_at: str = ""


class DeviceInterfaceDTO(ApiModel):
    name: str
    normalized_name: str
    category: str
    link_status: str | None = None
    admin_status: str | None = None
    physical_status: str | None = None
    protocol_status: str | None = None
    media_attribute: str | None = None
    media_type: str | None = None
    speed: str | None = None
    duplex: str | None = None
    interface_type: str | None = None
    port_status: str | None = None
    port_mode: str | None = None
    pvid: str | None = None
    native_vlan: str | None = None
    tagged_vlans: list[str] = Field(default_factory=list)
    untagged_vlans: list[str] = Field(default_factory=list)
    pvid_source: str | None = None
    pvid_verified: bool | None = None
    vlan_config_status: str | None = None
    vlan_config_collected_at: str | None = None
    vlan_warnings: list[dict[str, object]] = Field(default_factory=list)
    description: str | None = None
    ip_address: str | None = None
    mac_address: str | None = None
    vlan: str | None = None
    optical_status: str | None = None
    lldp_summary: str | None = None
    collected_at: str | None = None
    engineering_scope: DeviceInterfaceEngineeringScopeDTO = Field(
        default_factory=DeviceInterfaceEngineeringScopeDTO
    )
    engineering_project_phase: str = "unspecified"
    engineering_debugging_status: Literal["included", "excluded", "unspecified"] = "unspecified"
    engineering_collect_enabled: bool = True
    engineering_scope_source: Literal["inherited", "custom"] = "inherited"


class DeviceInterfacePageDTO(ApiModel):
    items: list[DeviceInterfaceDTO] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 50
    total_pages: int = 1
    source: DeviceDetailSourceDTO


class DeviceTransceiverDTO(ApiModel):
    rx_alarm_status: str = "unknown"
    interface_name: str
    normalized_interface_name: str
    rx_power: float | None = None
    tx_power: float | None = None
    temperature: float | None = None
    voltage: float | None = None
    bias_current: float | None = None
    module_model: str | None = None
    module_serial_number: str | None = None
    module_vendor: str | None = None
    wavelength: str | None = None
    transmission_distance: str | None = None
    connector_type: str | None = None
    device_vendor: str | None = Field(default=None, exclude_if=lambda value: value is None)
    device_reported_status: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    threshold_source: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    transceiver_mode: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    vendor_part_number: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    vendor_revision: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    vendor_serial_number: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    rx_low_alarm: float | None = None
    rx_high_alarm: float | None = None
    rx_low_warning: float | None = None
    rx_high_warning: float | None = None
    tx_low_alarm: float | None = None
    tx_high_alarm: float | None = None
    tx_low_warning: float | None = None
    tx_high_warning: float | None = None
    severity: str
    severity_reason: str | None = None
    collected_at: str | None = None


class DeviceTransceiverPageDTO(ApiModel):
    items: list[DeviceTransceiverDTO] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 50
    total_pages: int = 1
    truncated: bool = False
    source: DeviceDetailSourceDTO


class DeviceLldpNeighborDTO(ApiModel):
    local_interface: str
    normalized_local_interface: str
    scope: str | None = None
    chassis_type: str | None = None
    chassis_id: str | None = None
    neighbor_system_name: str | None = None
    neighbor_mac: str | None = None
    port_id_type: str | None = None
    neighbor_interface: str | None = None
    neighbor_ip: str | None = None
    holdtime: int | None = None
    ttl: int | None = None
    port_description: str | None = None
    system_description: str | None = None
    system_capabilities: str | None = None
    pvid: int | None = None
    operational_mau: str | None = None
    max_frame_size: int | None = None
    neighbor_device_uuid: str | None = None
    association_status: Literal["matched", "unresolved"] = "unresolved"
    association_source: str = ""
    collected_at: str | None = None
    neighbor_present: bool = True
    first_seen_at: str | None = None
    last_seen_at: str | None = None
    last_poll_at: str | None = None
    first_missing_at: str | None = None
    recovered_at: str | None = None
    previous_chassis_type: str | None = None
    previous_chassis_id: str | None = None
    previous_neighbor_system_name: str | None = None
    previous_neighbor_mac: str | None = None
    previous_neighbor_interface: str | None = None
    previous_neighbor_ip: str | None = None
    previous_port_id_type: str | None = None
    previous_holdtime: int | None = None
    previous_ttl: int | None = None
    previous_port_description: str | None = None
    previous_system_description: str | None = None
    previous_system_capabilities: str | None = None
    previous_pvid: int | None = None
    previous_operational_mau: str | None = None
    previous_max_frame_size: int | None = None
    previous_neighbor_device_uuid: str | None = None
    previous_scope: str | None = None
    previous_collected_at: str | None = None


class DeviceLldpPageDTO(ApiModel):
    items: list[DeviceLldpNeighborDTO] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 50
    total_pages: int = 1
    source: DeviceDetailSourceDTO


class DeviceInterfaceDetailDTO(ApiModel):
    interface: DeviceInterfaceDTO
    transceiver: DeviceTransceiverDTO | None = None
    lldp_neighbors: list[DeviceLldpNeighborDTO] = Field(default_factory=list)
    lldp_truncated: bool = False
    source: DeviceDetailSourceDTO


class DeviceConfigSnapshotDTO(ApiModel):
    snapshot_id: int
    snapshot_type: str
    timestamp: str
    size_bytes: int | None = None
    artifact_id: str | None = None
    filename: str | None = None
    sha256: str | None = None
    created_at: str | None = None
    error_summary: str | None = None


class DeviceConfigSnapshotPageDTO(ApiModel):
    items: list[DeviceConfigSnapshotDTO] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 50
    total_pages: int = 1
    source: DeviceDetailSourceDTO


class DeviceDetailTaskDTO(ApiModel):
    task_id: str
    task_type: str
    task_name: str
    status: str
    progress: int = 0
    stage: str | None = None
    message: str | None = None
    error_summary: str | None = None
    created_at: str
    updated_at: str
    started_at: str | None = None
    finished_at: str | None = None


class DeviceDetailTaskPageDTO(ApiModel):
    items: list[DeviceDetailTaskDTO] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 50
    total_pages: int = 1
    truncated: bool = False
    source: DeviceDetailSourceDTO


class DeviceTracksideApAssociationFactsDTO(ApiModel):
    link_status: str | None = None
    switch_rx_power: float | None = None
    ap_rx_power: float | None = None


class DeviceAcApAssociationFactsDTO(ApiModel):
    mac_address: str | None = None
    radio1_status: str | None = None
    radio1_channel: str | None = None
    radio1_power: str | None = None
    radio2_status: str | None = None
    radio2_channel: str | None = None
    radio2_power: str | None = None
    lldp_status: str | None = None
    optical_status: str | None = None
    optical_rx_power: float | None = None


class DeviceMrSessionAssociationFactsDTO(ApiModel):
    site_id: str
    started_at: str | None = None
    stopped_at: str | None = None
    executor_kind: str | None = None
    has_raw_data: bool = False
    has_parsed_data: bool = False
    has_package: bool = False
    mesh_available: bool = False
    rssi_available: bool = False
    fping_available: bool = False
    iperf_available: bool = False


class DeviceBusinessAssociationDTO(ApiModel):
    association_type: Literal["trackside_ap", "fit_ap", "online_mr_session"]
    association_id: str
    name: str | None = None
    status: str | None = None
    local_interface: str | None = None
    peer_address: str | None = None
    trackside_ap: DeviceTracksideApAssociationFactsDTO | None = None
    fit_ap: DeviceAcApAssociationFactsDTO | None = None
    online_mr_session: DeviceMrSessionAssociationFactsDTO | None = None
    updated_at: str | None = None


class DeviceBusinessAssociationPageDTO(ApiModel):
    items: list[DeviceBusinessAssociationDTO] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 50
    total_pages: int = 1
    truncated: bool = False
    source: DeviceDetailSourceDTO


class DeviceHistoryRecordDTO(ApiModel):
    kind: Literal["interface", "optical", "lldp"]
    object_name: str
    id: int | None = None
    collected_at: str | None = None
    collect_run_uuid: str | None = None
    values: dict[str, Any] = Field(default_factory=dict)


class DeviceRecentChangeCountDTO(ApiModel):
    kind: Literal["interface", "optical", "lldp"]
    object_name: str
    recent_count: int = Field(default=0, ge=0)


class DeviceRecentChangeCountsDTO(ApiModel):
    items: list[DeviceRecentChangeCountDTO] = Field(default_factory=list)


class DeviceHistoryPageDTO(ApiModel):
    items: list[DeviceHistoryRecordDTO] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 10
    total_pages: int = 1
    source: DeviceDetailSourceDTO


class DeviceRefreshRequestDTO(ApiModel):
    operation_id: Literal["device.inventory.collect"] = "device.inventory.collect"
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)


class DeviceRefreshTaskDTO(ApiModel):
    task_id: str
    operation_id: str
    status: str
    reused: bool = False
    message: str | None = None
    profile_id: str | None = None
    profile_version: int | None = None
    reason_code: str | None = None


__all__ = [name for name in globals() if name.endswith("DTO")]
