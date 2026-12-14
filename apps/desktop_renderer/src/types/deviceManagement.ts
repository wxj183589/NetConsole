export type DeviceConnectionStatus = 'UNKNOWN' | 'TESTING' | 'REACHABLE' | 'UNREACHABLE' | 'AUTH_FAILED' | 'ERROR'
export type DeviceConnectionProtocol = 'SSH' | 'TELNET' | 'SNMP'
export type DeviceVendor = string
export const DEVICE_VENDOR_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: 'H3C', label: '新华三 H3C' },
  { value: 'ZTE', label: '中兴 ZTE' },
  { value: 'Huawei', label: '华为 Huawei' },
  { value: 'Ruijie', label: '锐捷 Ruijie' },
  { value: 'Cisco', label: '思科 Cisco' },
  { value: 'Other', label: '其他' },
]
export function formatDeviceVendor(value: string): string {
  return DEVICE_VENDOR_OPTIONS.find((item) => item.value === value)?.label || value || '—'
}
export type DeviceCredentialStatus = 'available' | 'missing' | 'needs_reentry' | 'key_file_missing'
export type DeviceSecretField =
  | 'ssh_password'
  | 'telnet_password'
  | 'tunnel1_password'
  | 'tunnel2_password'
  | 'snmp_ro_community'

export interface DeviceCredentialReveal {
  device_uuid: string
  credential_field: DeviceSecretField
  value: string
}

export interface DeviceCapability {
  ssh: boolean
  ssh_port: number | null
  telnet: boolean
  telnet_port: number | null
  snmp: boolean
  snmp_versions: string[]
  snmp_port: number | null
}

export interface DeviceGroupOption {
  id: number
  name: string
}

export interface DeviceClassificationSubcategory {
  code: string
  label: string
  device_roles: string[]
}

export interface DeviceClassificationCategory {
  code: string
  label: string
  subcategories: DeviceClassificationSubcategory[]
}

export interface DeviceClassificationVendor {
  code: string
  value: string
  label: string
  categories: DeviceClassificationCategory[]
}

export interface DeviceClassificationCatalog {
  version: string
  vendors: DeviceClassificationVendor[]
}

export type ProjectPhase = 'phase_1' | 'phase_2' | 'phase_3' | 'other' | 'unspecified'
export type WorkScopeStatus = 'included' | 'excluded'
export type DebuggingStatus = 'included' | 'excluded' | 'unspecified'

export interface DeviceListItem {
  id: number
  device_uuid: string
  name: string
  system_name: string
  station: string
  group_id: number | null
  group_name: string
  device_vendor: string
  vendor_label: string
  vendor_key: string
  collection_support: {
    supported: boolean
    driver_key?: string | null
    vendor_key: string
    reason_code?: string | null
    reason_message?: string | null
  }
  device_category: string
  device_category_label: string
  device_subcategory: string
  device_subcategory_label: string
  device_role: string
  device_type: string
  device_model: string
  model?: string
  serial_number: string
  mac_address: string
  login_protocol: string
  remark: string
  project_phase: ProjectPhase
  work_scope_status: WorkScopeStatus
  debugging_status: DebuggingStatus
  work_scope_reason: string
  work_scope_updated_at: string
  primary_address: string
  backup_address: string
  updated_at: string
  metadata_updated_at: string
  last_collected_at: string
  last_collect_status: string
  last_collect_task_id: string
  capabilities: DeviceCapability
  connection_status: DeviceConnectionStatus
  last_test_task_id: string
  last_test_time: string
  credential_status: DeviceCredentialStatus
  credential_source: 'local_database' | 'imported_reference' | 'none'
  credential_error_code: string
  credential_message: string
  engineering_affiliation: string
}

export interface DevicePage {
  items: DeviceListItem[]
  groups: DeviceGroupOption[]
  categories: Array<{ code: string; label: string; subtypes: string[]; subcategories: Array<{ code: string; label: string }> }>
  classification_catalog: DeviceClassificationCatalog
  site_name: string
  total: number
  page: number
  page_size: number
  total_pages: number
}

export type DeviceListSortField =
  | 'default'
  | 'name'
  | 'system_name'
  | 'primary_address'
  | 'station'
  | 'device_type'
  | 'updated_at'
  | 'metadata_updated_at'
  | 'last_collected_at'
  | 'last_collect_status'
  | 'status'

export interface DeviceTaskSummary {
  task_id: string
  task_type: string
  task_name: string
  status: string
  stage: string
  message: string
  created_time: string
  updated_time: string
  error_summary: string
}

export interface DeviceDetail extends DeviceListItem {
  location: string
  mac_address: string
  https_port: number | null
  web_url: string
  ssh_username: string
  telnet_username: string
  tunnel_enabled: boolean
  tunnel1_enabled: boolean
  tunnel1_host: string
  tunnel1_port: number | null
  tunnel1_username: string
  tunnel2_enabled: boolean
  tunnel2_host: string
  tunnel2_port: number | null
  tunnel2_username: string
  snmp_v1_enabled: boolean
  snmp_v2c_enabled: boolean
  snmp_timeout_ms: number
  snmp_retries: number
  ssh_secret_configured: boolean
  telnet_secret_configured: boolean
  tunnel1_secret_configured: boolean
  tunnel2_secret_configured: boolean
  snmp_ro_secret_configured: boolean
  remark: string
  created_at: string
}

export interface DeviceDetailResponse {
  device: DeviceDetail
  fact: null | {
    system_name: string
    model: string
    serial_number: string
    mac_address: string
    software_version: string
    bootrom_version: string
    vendor: string
    uptime: string
    collected_at: string
  }
  recent_tasks: DeviceTaskSummary[]
  recent_collection: null | {
    collect_run_uuid: string
    collect_type: string
    status: string
    started_at: string
    ended_at: string
    error_summary: string
  }
  recent_errors: Array<{ source: 'task' | 'collection'; time: string; message: string }>
  connection_commands: Array<{ protocol: 'SSH' | 'TELNET'; command: string }>
  interfaces: Array<Record<string, unknown>>
  optical_modules: Array<Record<string, unknown>>
  lldp_neighbors: Array<Record<string, unknown>>
  trackside_ap_business: Array<Record<string, unknown>>
  /** 后端根据设备实际能力返回；前端不自行推断分区。 */
  capabilities?: DeviceDetailCapabilities
  visible_sections?: DeviceDetailSection[]
  fetched_at?: string
  source?: DeviceDataSource
  task_id?: string
}

export interface DeviceDetailSource {
  available: boolean
  source: string
  collected_at: string | null
  task_id?: string | null
  reason: string | null
}

export interface DevicePlatformFacts {
  vendor: string
  role: string
  platform: string
  software_version: string | null
  software_major: string | null
  source: string
  confidence: 'high' | 'medium' | 'low' | 'unknown'
  collected_at: string | null
}

export interface DeviceDetailCapabilityInfo {
  capability_id: string
  available: boolean
  executable: boolean
  source: string
  reason: string | null
  profile_id: string | null
  profile_version: number | null
  compatibility?: string | null
  risk?: string | null
  real_device_status?: string | null
}

export interface DeviceOverviewTaskFact {
  task_id: string
  task_type: string
  status: string
  updated_at: string
  finished_at: string | null
  message: string | null
}

export interface DeviceOverviewTaskFacts {
  recent_task_count: number | null
  active_task_count: number | null
  latest_running_task: DeviceOverviewTaskFact | null
  latest_successful_task: DeviceOverviewTaskFact | null
  latest_failed_task: DeviceOverviewTaskFact | null
  latest_error: string | null
  truncated: boolean
}

export interface DeviceOverviewCounts {
  interfaces: number | null
  transceivers: number | null
  lldp_neighbors: number | null
  recent_tasks: number | null
  config_snapshots: number | null
}

export interface DeviceOverviewResponse {
  device_uuid: string
  name: string
  system_name: string | null
  device_type: string | null
  project_phase?: ProjectPhase
  work_scope_status?: WorkScopeStatus
  debugging_status?: DebuggingStatus
  work_scope_reason?: string | null
  work_scope_updated_at?: string | null
  station: string | null
  location: string | null
  primary_address: string | null
  backup_address: string | null
  model: string | null
  serial_number: string | null
  mac_address: string | null
  bootrom_version: string | null
  uptime: string | null
  connection_status: string
  platform_facts: DevicePlatformFacts
  capabilities: DeviceDetailCapabilityInfo[]
  command_profile: DeviceDetailCapabilityInfo
  visible_sections: DeviceDetailSection[]
  task_facts: DeviceOverviewTaskFacts
  counts: DeviceOverviewCounts
  snapshot: DeviceDetailSource
  engineering_context?: DeviceEngineeringContext
}

export interface DeviceEngineeringContext {
  available: boolean
  affiliation_status: 'associated' | 'unassociated' | 'unavailable' | 'conflict' | 'stale' | 'historical' | 'not_found' | 'unconfirmed'
  device_uuid?: string
  device_name?: string
  device_type?: string
  point_id?: string
  identity_entity_id?: string
  line_id?: string
  station_id?: string
  station_name?: string
  section_ids?: string[]
  project_ids?: string[]
  physical_location?: string
  service_scope?: Record<string, string>[]
  relationship_revision?: string
  context_updated_at?: string
  temporal_scope?: 'current' | 'historical'
  effective_at?: string
  identity_status?: string
  reason_code?: string
  line_name: string
  node_uid: string
  node_type: string
  node_code: string
  node_name: string
  role: string
  project_names: string[]
  construction_stages?: string[]
  debugging_statuses?: ('included' | 'excluded' | 'unspecified')[]
  service_stations: string[]
  service_sections?: string[]
  source: string
}

export interface DeviceInterfaceRecord {
  name: string
  normalized_name: string
  category: string
  link_status: string | null
  admin_status: string | null
  physical_status: string | null
  protocol_status: string | null
  media_attribute: string | null
  media_type: string | null
  speed: string | null
  duplex: string | null
  interface_type: string | null
  port_status: string | null
  port_mode: string | null
  pvid: string | null
  native_vlan: string | null
  tagged_vlans: string[]
  untagged_vlans: string[]
  pvid_source: string | null
  pvid_verified: boolean | null
  vlan_config_status: string | null
  vlan_config_collected_at: string | null
  vlan_warnings: Array<Record<string, unknown>>
  description: string | null
  ip_address: string | null
  mac_address: string | null
  vlan: string | null
  collected_at: string | null
  engineering_scope: {
    project_phase: string
    debugging_status: 'included' | 'excluded' | 'unspecified'
    collect_enabled: boolean
    project_phase_source: 'inherited' | 'custom'
    debugging_status_source: 'inherited' | 'custom'
    collect_enabled_source: 'inherited' | 'custom'
    reason: string
    updated_by: string
    updated_at: string
  }
  engineering_project_phase: string
  engineering_debugging_status: 'included' | 'excluded' | 'unspecified'
  engineering_collect_enabled: boolean
  engineering_scope_source: 'inherited' | 'custom'
}

export interface DeviceInterfaceEngineeringScope {
  device_uuid: string
  interface_name: string
  project_phase: string
  debugging_status: 'included' | 'excluded' | 'unspecified'
  collect_enabled: boolean
  project_phase_source: 'inherited' | 'custom'
  debugging_status_source: 'inherited' | 'custom'
  collect_enabled_source: 'inherited' | 'custom'
  reason: string
  updated_by: string
  updated_at: string
}

export interface DeviceInterfaceEngineeringOverride {
  project_phase_override?: string | null
  debugging_status_override?: 'included' | 'excluded' | 'unspecified' | null
  collect_enabled_override?: boolean | null
  reason?: string
  updated_by?: string
}

export interface DeviceTransceiverRecord {
  interface_name: string
  normalized_interface_name: string
  rx_power: number | null
  tx_power: number | null
  temperature: number | null
  voltage: number | null
  bias_current: number | null
  module_model: string | null
  module_serial_number: string | null
  module_vendor: string | null
  wavelength: string | null
  transmission_distance: string | null
  connector_type: string | null
  device_vendor?: DeviceVendor | null
  device_reported_status?: string | null
  threshold_source?: string | null
  transceiver_mode?: string | null
  vendor_part_number?: string | null
  vendor_revision?: string | null
  vendor_serial_number?: string | null
  rx_low_alarm: number | null
  rx_high_alarm: number | null
  rx_low_warning: number | null
  rx_high_warning: number | null
  tx_low_alarm: number | null
  tx_high_alarm: number | null
  tx_low_warning: number | null
  tx_high_warning: number | null
  severity: string
  severity_reason: string | null
  collected_at: string | null
}

export interface DeviceLldpRecord {
  local_interface: string
  normalized_local_interface: string
  scope: string | null
  chassis_type: string | null
  chassis_id: string | null
  neighbor_system_name: string | null
  neighbor_mac: string | null
  port_id_type: string | null
  neighbor_interface: string | null
  neighbor_ip: string | null
  holdtime: number | null
  ttl: number | null
  port_description: string | null
  system_description: string | null
  system_capabilities: string | null
  pvid: number | null
  operational_mau: string | null
  max_frame_size: number | null
  neighbor_device_uuid: string | null
  association_status: 'matched' | 'unresolved'
  collected_at: string | null
  neighbor_present: boolean
  first_seen_at: string | null
  last_seen_at: string | null
  last_poll_at: string | null
  first_missing_at: string | null
  recovered_at: string | null
  previous_chassis_type: string | null
  previous_chassis_id: string | null
  previous_neighbor_system_name: string | null
  previous_neighbor_mac: string | null
  previous_neighbor_interface: string | null
  previous_neighbor_ip: string | null
  previous_port_id_type: string | null
  previous_holdtime: number | null
  previous_ttl: number | null
  previous_port_description: string | null
  previous_system_description: string | null
  previous_system_capabilities: string | null
  previous_pvid: number | null
  previous_operational_mau: string | null
  previous_max_frame_size: number | null
  previous_neighbor_device_uuid: string | null
  previous_scope: string | null
  previous_collected_at: string | null
}

export type LldpIncidentAction = 'processing' | 'measure' | 'close'

export interface LldpIncident {
  id: number
  local_interface: string
  neighbor_sysname: string | null
  neighbor_interface: string | null
  neighbor_mac: string | null
  opened_at: string
  recovered_at: string | null
  status: 'open' | 'processing' | 'recovered' | 'closed'
  actions: {
    id: number
    action: LldpIncidentAction
    note: string
    created_at: string
    actor: string | null
    actor_source: 'local_desktop_account' | 'unavailable'
  }[]
}

export interface LldpIncidentPage {
  items: LldpIncident[]
  total: number
  page: number
  page_size: number
}

export interface DeviceConfigSnapshotRecord {
  snapshot_id: number
  snapshot_type: string
  timestamp: string
  size_bytes: number | null
  artifact_id: string | null
  filename: string | null
  sha256: string | null
  created_at: string | null
  error_summary: string | null
}

export interface DeviceDetailTaskRecord {
  task_id: string
  task_type: string
  task_name: string
  status: string
  progress: number
  stage: string | null
  message: string | null
  error_summary: string | null
  created_at: string
  updated_at: string
  started_at: string | null
  finished_at: string | null
  duration_seconds?: number | null
  duration_ms?: number | null
}

export interface DeviceTracksideApAssociationFacts {
  link_status: string | null
  switch_rx_power: number | null
  ap_rx_power: number | null
}

export interface DeviceAcApAssociationFacts {
  mac_address: string | null
  radio1_status: string | null
  radio1_channel: string | null
  radio1_power: string | null
  radio2_status: string | null
  radio2_channel: string | null
  radio2_power: string | null
  lldp_status: string | null
  optical_status: string | null
  optical_rx_power: number | null
}

export interface DeviceMrSessionAssociationFacts {
  site_id: string
  started_at: string | null
  stopped_at: string | null
  executor_kind: string | null
  has_raw_data: boolean
  has_parsed_data: boolean
  has_package: boolean
  mesh_available: boolean
  rssi_available: boolean
  fping_available: boolean
  iperf_available: boolean
}

export type DeviceBusinessAssociationType = 'trackside_ap' | 'fit_ap' | 'online_mr_session'

export interface DeviceBusinessAssociationRecord {
  association_type: DeviceBusinessAssociationType
  association_id: string
  name: string | null
  status: string | null
  local_interface: string | null
  peer_address: string | null
  trackside_ap: DeviceTracksideApAssociationFacts | null
  fit_ap: DeviceAcApAssociationFacts | null
  online_mr_session: DeviceMrSessionAssociationFacts | null
  updated_at: string | null
}

export interface DeviceInterfaceDetailResponse {
  interface: DeviceInterfaceRecord
  transceiver: DeviceTransceiverRecord | null
  lldp_neighbors: DeviceLldpRecord[]
  lldp_truncated: boolean
  source: DeviceDetailSource
}

export interface DeviceDetailPageSource {
  source: DeviceDetailSource
  truncated?: boolean
}

export interface DeviceDetailSectionResponse {
  items?: DeviceDetailRecord[]
  total?: number
  page?: number
  page_size?: number
  total_pages?: number
  source: DeviceDetailSource
  task_id?: string | null
  truncated?: boolean
}

export interface DeviceDetailRefreshTask {
  task_id: string
  operation_id: string
  status: string
  reused: boolean
  message: string | null
  profile_id?: string | null
  profile_version?: number | null
}

export interface DeviceDetailHistoryRecord {
  kind: 'interface' | 'optical' | 'lldp'
  object_name: string
  collected_at: string | null
  id?: number | null
  collect_run_uuid?: string | null
  values: Record<string, unknown>
}

export interface DeviceDetailHistoryPage {
  items: DeviceDetailHistoryRecord[]
  total: number
  page: number
  page_size: number
  total_pages: number
  source: DeviceDetailSource
}

export interface DeviceRecentChangeCount {
  kind: 'interface' | 'optical' | 'lldp'
  object_name: string
  recent_count: number
}

export interface DeviceRecentChangeCounts {
  items: DeviceRecentChangeCount[]
}

export type DeviceDetailSection =
  | 'overview'
  | 'interfaces'
  | 'optical'
  | 'lldp'
  | 'configuration'
  | 'tasks'
  | 'business'

export interface DeviceDetailCapabilities {
  sections: Partial<Record<DeviceDetailSection, boolean>>
  actions?: Partial<Record<'refresh' | 'connection_test' | 'edit' | 'terminal', boolean>>
}

export type DeviceDataSource = 'live' | 'snapshot' | 'cache' | 'unknown'

export type DeviceDetailRecord = Record<string, unknown>

export interface DeviceDetailSectionPage {
  section: Exclude<DeviceDetailSection, 'overview'>
  items: DeviceDetailRecord[]
  total: number
  page: number
  page_size: number
  total_pages: number
  fetched_at?: string
  source: DeviceDataSource | DeviceDetailSource
  task_id?: string
  truncated?: boolean
}

export interface DeviceDetailSectionQuery {
  page?: number
  page_size?: number
  search?: string
  status?: string | string[]
  interface_type?: string | string[]
  admin_status?: string | string[]
  physical_status?: string | string[]
  protocol_status?: string | string[]
  media_type?: string | string[]
  severity?: string | string[]
  linked_only?: boolean
  snapshot_type?: string | string[]
  sort_by?: string
  sort_order?: 'asc' | 'desc'
}

export interface DeviceWriteRequest {
  name: string
  system_name?: string
  station?: string
  location?: string
  group_id?: number | null
  device_vendor?: DeviceVendor
  device_type?: string
  device_role?: string
  device_category?: string
  device_subcategory?: string
  project_phase?: ProjectPhase
  work_scope_status?: WorkScopeStatus
  work_scope_reason?: string
  primary_address: string
  backup_address?: string
  ssh_enabled?: boolean
  ssh_port?: number
  telnet_enabled?: boolean
  telnet_port?: number
  snmp_enabled?: boolean
  snmp_v1_enabled?: boolean
  snmp_v2c_enabled?: boolean
  snmp_port?: number
  https_port?: number | null
  remark?: string
  ssh_username?: string
  ssh_password?: string
  telnet_username?: string
  telnet_password?: string
  tunnel_enabled?: boolean
  tunnel1_enabled?: boolean
  tunnel1_host?: string
  tunnel1_port?: number | null
  tunnel1_username?: string
  tunnel1_password?: string
  tunnel2_enabled?: boolean
  tunnel2_host?: string
  tunnel2_port?: number | null
  tunnel2_username?: string
  tunnel2_password?: string
  snmp_ro_community?: string
  snmp_timeout_ms?: number
  snmp_retries?: number
  clear_secret_fields?: DeviceSecretField[]
}

export interface DeviceEditProfileResponse extends DeviceWriteRequest {
  device_uuid: string
  ssh_secret_configured: boolean
  telnet_secret_configured: boolean
  tunnel1_secret_configured: boolean
  tunnel2_secret_configured: boolean
  snmp_ro_secret_configured: boolean
  credential_status: DeviceCredentialStatus
  credential_source: 'local_database' | 'imported_reference' | 'none'
  credential_error_code: string
  credential_message: string
  base_revision?: string
  line_uid?: string
  station_uid?: string
  section_uid?: string
  engineering_node_uid?: string
  construction_project_uid?: string
  service_station_uids?: string[]
}

export type DeviceMaintenanceField =
  | 'name'
  | 'system_name'
  | 'primary_address'
  | 'backup_address'
  | 'mac_address'
  | 'device_vendor'
  | 'device_category'
  | 'device_subcategory'
  | 'login_protocol'
  | 'remark'
  | 'project_phase'
  | 'work_scope_status'
  | 'debugging_status'
  | 'work_scope_reason'
  | 'line_uid'
  | 'station_uid'
  | 'section_uid'
  | 'engineering_node_uid'
  | 'construction_project_uid'
  | 'service_station_uids'
  | 'location'

export interface DeviceMaintenanceOption {
  value: string
  label: string
  parent_value?: string
}

export interface DeviceMaintenanceOptions {
  revision: string
  writable_fields: DeviceMaintenanceField[]
  unsupported_fields: Array<{
    field: DeviceMaintenanceField
    reason_code: string
    message: string
  }>
  lines: DeviceMaintenanceOption[]
  stations: DeviceMaintenanceOption[]
  sections: DeviceMaintenanceOption[]
  engineering_nodes: DeviceMaintenanceOption[]
  construction_projects: DeviceMaintenanceOption[]
  service_stations: DeviceMaintenanceOption[]
  work_statuses: DeviceMaintenanceOption[]
}

export interface DeviceMaintenancePatchRequest {
  base_revision: string
  fields: Partial<Record<DeviceMaintenanceField, unknown>>
  reason?: string
}

export interface DeviceMaintenanceRequest {
  device_uuids: string[]
  fields: Partial<Record<DeviceMaintenanceField, unknown>>
  reason?: string
  base_revision?: string
}

export interface DeviceMaintenanceChange {
  field: DeviceMaintenanceField
  label: string
  before: unknown
  after: unknown
  changed: boolean
}

export interface DeviceMaintenancePreviewItem {
  device_uuid: string
  device_name: string
  primary_address: string
  project_phase: ProjectPhase
  work_scope_status: WorkScopeStatus
  debugging_status?: DebuggingStatus
  changes: DeviceMaintenanceChange[]
  status: 'pending' | 'skipped' | 'invalid'
  message: string
}

export interface DeviceMaintenancePreview {
  preview_id: string
  batch_id: string
  base_revision: string
  selected_count: number
  changed_count: number
  skipped_count: number
  items: DeviceMaintenancePreviewItem[]
}

export interface DeviceMaintenanceResultItem {
  device_uuid: string
  device_name: string
  primary_address: string
  status: 'success' | 'failed' | 'skipped'
  message: string
  changes: DeviceMaintenanceChange[]
}

export interface DeviceMaintenanceBatchResult {
  batch_id: string
  audit_batch_id: string
  status: 'completed' | 'partial_failure' | 'failed'
  success: number
  failed: number
  skipped: number
  items: DeviceMaintenanceResultItem[]
  created_at: string
  finished_at: string
}

export interface DeviceMaintenanceExecuteRequest {
  preview_id: string
  base_revision: string
  explicit_confirmation: true
}

export interface DeviceFormConnectionTestRequest extends DeviceWriteRequest {
  protocol: DeviceConnectionProtocol
  device_uuid?: string
}

export interface DeviceConnectionTest {
  task_id: string
  task_status: string
  device_uuid: string
  protocol: DeviceConnectionProtocol | null
  success: boolean | null
  result_status: string
  failure_category: string
  error_code: string
  summary: string
  retryable: boolean
  suggested_action: string
  message: string
  safe_message: string
  method: string
  host: string
  port: number | null
  latency_ms: number | null
  elapsed_ms: number | null
  tested_at: string
  system_name: string
  model: string
  os_family: string
  interface_count: number | null
  error_type: string
  suggestion: string
  created_time: string
  updated_time: string
}

export interface DeviceListQuery {
  search?: string
  group_id?: number
  ungrouped?: boolean
  device_type?: string
  vendor?: DeviceVendor | ''
  group_filter?: number | '__ungrouped__'
  connection_status?: DeviceConnectionStatus | ''
  connection_status_values?: string[]
  project_phase?: ProjectPhase | 'all'
  work_scope_status?: WorkScopeStatus | 'all'
  debugging_status?: DebuggingStatus | 'all'
  group_values?: string[]
  vendor_values?: string[]
  device_type_values?: string[]
  device_category_values?: string[]
  device_subcategory_values?: string[]
  project_phase_values?: string[]
  work_scope_status_values?: string[]
  debugging_status_values?: string[]
  page?: number
  page_size?: number
  sort_by?: DeviceListSortField
  sort_order?: 'asc' | 'desc'
}

export interface DeviceManagementQueryState {
  search: string
  group: string
  vendor: DeviceVendor | ''
  device_type: string
  connection_status: DeviceConnectionStatus | ''
  connection_status_values: string[]
  project_phase: ProjectPhase | 'all'
  work_scope_status: WorkScopeStatus | 'all'
  debugging_status: DebuggingStatus | 'all'
  group_values: string[]
  vendor_values: string[]
  device_type_values: string[]
  device_category_values: string[]
  device_subcategory_values: string[]
  project_phase_values: string[]
  work_scope_status_values: string[]
  debugging_status_values: string[]
  sort_by: DeviceListSortField
  sort_order: 'asc' | 'desc'
  page: number
  page_size: number
}

export interface DeviceClassificationUpdateRequest {
  device_uuids: string[]
  project_phase?: ProjectPhase
  work_scope_status?: WorkScopeStatus
  debugging_status?: DebuggingStatus
  device_vendor?: string
  device_category?: string
  device_subcategory?: string
  reason?: string
}

export interface DeviceClassificationBatchResult {
  device_uuid: string
  device_name: string
  success: boolean
  message: string
  device_vendor: string
  device_category: string
  device_subcategory: string
}

export interface DeviceClassificationUpdateResponse {
  updated: number
  failed: number
  results: DeviceClassificationBatchResult[]
}

export interface DeviceWriteResponse {
  action: 'created' | 'updated' | 'duplicated'
  device: DeviceDetail
}

export interface DeviceGroup {
  id: number
  name: string
  device_count: number
}

export interface DeviceTaskReference {
  task_id: string
  task_status: string
  action: string
  artifact_id: string
  available: boolean
  sha256: string
  size_bytes: number
  row_count?: number
  message: string
}

export interface DeviceTaskBatch {
  action: string
  tasks: DeviceTaskReference[]
  batch_id: string
  created_at: string
  finished_at: string
  terminal: boolean
  summary: DeviceBatchRefreshSummary
  items: DeviceBatchRefreshItem[]
}

export interface DeviceHealthMetric {
  code: string
  label: string
  status: 'PASS' | 'FAIL' | 'OBSERVED' | 'NOT_SUPPORTED'
  value: string
  message: string
}

export interface DeviceHealthCheckItem {
  device_uuid: string
  device_name: string
  primary_address: string
  status: 'PENDING' | 'RUNNING' | 'SUCCESS' | 'PARTIAL_SUCCESS' | 'FAILED' | 'NOT_SUPPORTED' | 'CANCELLED'
  health_state: 'OBSERVED' | 'UNKNOWN'
  profile_id: string
  metrics: DeviceHealthMetric[]
  message: string
}

export interface DeviceHealthCheckTask {
  task_id: string
  task_status: string
  terminal: boolean
  stage: string
  current: number
  total: number
  message: string
  connection_timeout_seconds: number
  command_timeout_seconds: number
  summary: {
    total: number
    success: number
    partial_success: number
    failed: number
    not_supported: number
    cancelled: number
  }
  items: DeviceHealthCheckItem[]
}

export interface DeviceConnectionHealthCheckItem {
  device_uuid: string
  device_name: string
  primary_address: string
  connection_status: 'PENDING' | 'RUNNING' | 'SUCCESS' | 'FAILED' | 'CANCELLED'
  connection: DeviceConnectionTest | null
  health_status: 'PENDING' | 'RUNNING' | 'SUCCESS' | 'PARTIAL_SUCCESS' | 'FAILED' | 'NOT_SUPPORTED' | 'SKIPPED' | 'CANCELLED'
  health_state: 'OBSERVED' | 'UNKNOWN'
  profile_id: string
  metrics: DeviceHealthMetric[]
  message: string
}

export interface DeviceConnectionHealthCheckTask {
  task_id: string
  task_status: string
  terminal: boolean
  stage: string
  current: number
  total: number
  message: string
  connection_timeout_seconds: number
  command_timeout_seconds: number
  summary: {
    total: number
    connection_success: number
    connection_failed: number
    health_success: number
    health_partial_success: number
    health_failed: number
    health_not_supported: number
    cancelled: number
  }
  items: DeviceConnectionHealthCheckItem[]
}

export type DeviceBatchRefreshStatus =
  | 'ACCEPTED'
  | 'REUSED'
  | 'REJECTED'
  | 'SKIPPED'
  | 'RUNNING'
  | 'COMPLETED'
  | 'PARTIAL_SUCCESS'
  | 'FAILED'
  | 'CANCELLED'

export interface DeviceBatchRefreshItem {
  device_uuid: string
  device_name: string
  primary_address: string
  vendor: string
  device_type: string
  profile_id: string
  profile_version: number | null
  submission_status: 'ACCEPTED' | 'REUSED' | 'REJECTED' | 'SKIPPED'
  status: DeviceBatchRefreshStatus
  task_id: string
  task_status: string
  collect_run_uuid: string
  facts_updated: boolean
  interfaces_updated: number
  optical_modules_updated: number
  lldp_neighbors_updated: number
  started_at: string
  finished_at: string
  last_collected_at: string
  error_message: string
  reason_code: string
}

export interface DeviceBatchRefreshSummary {
  total: number
  accepted: number
  reused: number
  rejected: number
  skipped: number
  running: number
  completed: number
  partial_success: number
  failed: number
  cancelled: number
}

export interface DeviceHistoryPage {
  kind: 'interface' | 'optical' | 'lldp'
  object_name: string
  items: Array<Record<string, unknown>>
  total: number
  page: number
  page_size: number
  total_pages: number
}

export interface DeviceImportPreview {
  preview_token: string
  source_name: string
  source_sha256: string
  row_count: number
  total_rows: number
  valid_rows: number
  invalid_rows: number
  collection_supported_rows: number
  collection_unsupported_rows: number
  vendor_summary: Record<string, number>
  device_type_summary: Record<string, number>
  create_count: number
  update_count: number
  conflict_count: number
  unchanged_count: number
  not_found_count: number
  detected_encoding: string
  match_strategy: DeviceImportMatchStrategy
  write_mode: DeviceImportWriteMode
  columns: string[]
  errors: Array<{
    line: number
    device_name: string
    field: string
    raw_value: string
    message: string
    code: string
  }>
  rows: DeviceImportRowResult[]
  warnings: string[]
  duplicate_rows: number[]
  has_hard_errors: boolean
  persistence: 'preview_only'
}

export type DeviceImportMatchStrategy = 'DEVICE_ID' | 'SITE_PRIMARY_IP' | 'DEVICE_NAME'
export type DeviceImportWriteMode = 'UPDATE_ONLY' | 'UPSERT'
export type DeviceImportRowAction = 'CREATE' | 'UPDATE' | 'UNCHANGED' | 'NOT_FOUND' | 'CONFLICT' | 'INVALID'

export interface DeviceImportRowResult {
  line: number
  action: DeviceImportRowAction
  match_strategy: DeviceImportMatchStrategy
  match_basis: string
  device_id: number | null
  device_name: string
  original_primary_address: string
  new_primary_address: string
  message: string
  error_code: string
  warnings: string[]
}

export interface DeviceDeleteToken {
  confirmation_token: string
  device_uuids: string[]
  expires_at: string
  devices?: DeviceDeletePreview[]
  history_counts?: DeviceDeleteHistoryCounts
}

export interface DeviceDeleteHistoryCounts {
  tasks: number
  task_logs: number
  config_backups: number
  config_diffs?: number
  audit_records: number
  other_records?: number
  shared_tasks?: number
  shared_task_logs?: number
}

export interface DeviceDeletePreview {
  device_uuid: string
  name: string
  primary_address: string
  history_counts?: Partial<DeviceDeleteHistoryCounts>
}

export interface DeviceDeleteResultItem {
  device_uuid: string
  name?: string
  primary_address?: string
  status: 'deleted' | 'already_deleted' | 'failed'
  message?: string
}

export interface DeviceDeleteResult {
  deleted: number
  device_uuids: string[]
  results?: DeviceDeleteResultItem[]
}

export interface DeviceExternalTerminalAction {
  native_action: 'launchTerminal'
  device_uuid: string
  terminal_type: 'securecrt' | 'putty' | 'xshell' | 'openssh'
  success: true
  code: string
  message: string
}

export interface DeviceExternalTerminalBatch {
  terminal_type: 'securecrt' | 'putty' | 'xshell' | 'openssh'
  success: number
  failed: number
  failures: string[]
}

export interface DeviceExternalTerminalPreflightItem {
  device_uuid: string
  available: boolean
  reason: string
}

export interface DeviceExternalTerminalPreflight {
  terminal_type: 'securecrt' | 'putty' | 'xshell' | 'openssh'
  launchable_devices: string[]
  skipped_devices: DeviceExternalTerminalPreflightItem[]
}

export interface DeviceExternalTerminalConfirmation {
  confirmation_token: string
  device_uuids: string[]
  terminal_type: 'securecrt' | 'putty' | 'xshell' | 'openssh'
  expires_at: string
}

export interface DeviceExternalTerminalSettings {
  terminal_type: 'securecrt' | 'putty' | 'xshell' | 'openssh'
  securecrt_path: string
  xshell_path: string
  putty_path: string
  openssh_path: string
  pass_password: boolean
}

export interface DeviceExportRequest extends DeviceListQuery {
  device_uuids?: string[]
  export_scope?: 'selected' | 'filtered_all'
  include_credentials?: boolean
}
