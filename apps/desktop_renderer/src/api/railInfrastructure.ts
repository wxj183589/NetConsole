import { apiRequest } from './client'
import type { Mileage, Section, Station } from '../types/railTransitBaseData'
import type { TracksideApBusinessPage, TracksideApBusinessRow } from '../types/tracksideApBusiness'
import type { ProjectPhase, WorkScopeStatus } from '../types/deviceManagement'

export type EngineeringDebuggingStatus = 'included' | 'excluded' | 'unspecified'
export interface OrganizationEngineeringProperty {
  project_id: string
  project_name: string
  construction_stage: ProjectPhase
  debugging_status: EngineeringDebuggingStatus
}

export interface InfrastructureDevice {
  device_uuid: string
  name: string
  vendor?: string
  platform?: string
  primary_address?: string
  model?: string
  project_phase?: ProjectPhase | null
  work_scope_status?: WorkScopeStatus | null
  debugging_status?: EngineeringDebuggingStatus | null
  engineering_properties?: OrganizationEngineeringProperty[]
  service_stations?: string[]
  device_type: string
  device_role: string
  role: string
  section_uid: string | null
  source: 'engineering' | 'legacy_station'
}

export interface InfrastructureNode {
  operational_status?: 'operating' | 'construction' | 'trial' | 'accepted' | 'awaiting_opening' | 'planned' | 'unverified'
  status_source?: string
  verified_on?: string
  center_mileage_m?: number | null
  transfer_lines?: string[] | null
  district?: string
  engineering_name?: string
  formal_name?: string
  formal_name_source?: string
  uid: string
  kind: 'station' | 'depot' | 'parking_yard' | 'cocc' | 'bocc' | 'train' | 'section'
  code: string
  name: string
  source: 'engineering' | 'legacy_station' | 'legacy_train'
  station: Station | null
  aliases: { name: string; name_type: string; source: string; valid_from: string | null; valid_to: string | null }[]
  projects: { project_id: string; name: string; stage: string }[]
  devices: InfrastructureDevice[]
  sections: Section[]
  ac_service_stations: string[]
  parent_uid?: string
  sort_order?: number
  custom?: boolean
  construction_stage?: ProjectPhase
  debugging_status?: EngineeringDebuggingStatus
  remark?: string
  small_mileage_interval_uid?: string
  large_mileage_interval_uid?: string
}

export interface Infrastructure {
  site_id: string
  site_name: string
  line_name: string
  schema_available: boolean
  organization_initialized?: boolean
  organization_writable?: boolean
  device_count: number
  unassociated_device_count: number
  unresolved_binding_count: number
  nodes: InfrastructureNode[]
  unassociated_devices: InfrastructureDevice[]
}

export interface InfrastructureSwitchAps {
  items: (Pick<TracksideApBusinessRow, 'row_id' | 'ap_uuid' | 'ap_name' | 'interface_name' | 'link_status'> & {
    identity_match_status?: string
    recognition_status?: string
    primary_reason_label?: string
    section_ids?: string[]
  })[]
  total: number
  page: number
  page_size: number
  partial_data?: boolean
  unavailable_sources?: string[]
}

const root = '/api/rail-transit/infrastructure'

export function getInfrastructure(siteId: string, signal: AbortSignal): Promise<Infrastructure> {
  return apiRequest(`${root}?${new URLSearchParams({ site_id: siteId })}`, { signal })
}

export function initializeInfrastructure(siteId: string, signal: AbortSignal): Promise<Infrastructure> {
  return apiRequest(`${root}/initialize?${new URLSearchParams({ site_id: siteId })}`, { method: 'POST', signal })
}

export interface OrganizationAsset {
  device_uuid: string
  name: string
  address: string
  mac: string
  serial: string
  device_type: string
  group_name: string
  node_uids: string[]
  project_ids: string[]
  engineering_properties: OrganizationEngineeringProperty[]
  legacy_project_phase?: ProjectPhase | null
  legacy_work_scope_status?: WorkScopeStatus | null
  legacy_debugging_status?: EngineeringDebuggingStatus | null
}

export interface OrganizationCatalog {
  revision: string
  devices: OrganizationAsset[]
  projects: InfrastructureNode['projects']
}

export interface OrganizationBatch {
  revision: string
  device_uuids: string[]
  node_uid: string
  add_projects: string[]
  remove_projects: string[]
  property_project_ids: string[]
  construction_stage: ProjectPhase | null
  debugging_status: EngineeringDebuggingStatus | null
  explicit_confirmation?: boolean
}

export interface OrganizationBatchResult {
  revision: string
  changes: { before: OrganizationAsset; after: OrganizationAsset }[]
  failures: { device_uuid: string; code: string; message: string }[]
}

export function getOrganizationCatalog(siteId: string): Promise<OrganizationCatalog> {
  return apiRequest(`${root}/organization-catalog?${new URLSearchParams({ site_id: siteId })}`)
}

export function changeOrganizationAssets(siteId: string, batch: OrganizationBatch, action: 'preview' | 'apply'): Promise<OrganizationBatchResult> {
  return apiRequest(`${root}/organization-assets/${action}?${new URLSearchParams({ site_id: siteId })}`, {
    method: 'POST', body: JSON.stringify(batch),
  })
}

export type OrganizationNodeKind = Exclude<InfrastructureNode['kind'], 'train' | 'section'>

export interface OrganizationNodeEdit {
  historical_names?: string[]
  engineering_name?: string
  formal_name?: string
  formal_name_source?: string
  node_uid: string
  parent_uid: string
  kind: OrganizationNodeKind
  name: string
  code: string
  sort_order: number
  construction_stage?: ProjectPhase
  debugging_status?: EngineeringDebuggingStatus
  remark?: string
}

export function saveOrganizationNode(siteId: string, draft: OrganizationNodeEdit, revision: string): Promise<{ node_uid: string }> {
  return apiRequest(`${root}/organization-nodes?${new URLSearchParams({ site_id: siteId })}`, {
    method: 'POST', body: JSON.stringify({ ...draft, revision, explicit_confirmation: true }),
  })
}

export function getInfrastructureSwitchAps(siteId: string, deviceUuid: string, page: number, signal: AbortSignal): Promise<InfrastructureSwitchAps> {
  const query = new URLSearchParams({ site_id: siteId, device_uuid: deviceUuid, page: String(page) })
  return apiRequest(`${root}/switch-aps?${query}`, { signal })
}

export interface OrganizationNodeDependencyItem {
  item_id: string; label: string; source: string
  device_uuid: string; device_name: string; archive_path: string
}
export interface OrganizationNodeDependency {
  kind: string; label: string; count: number; items: string[]
  details: OrganizationNodeDependencyItem[]
}
export interface OrganizationNodePreflight {
  node_uid: string; node_name: string; node_code: string; node_type: OrganizationNodeKind
  station_id: string; source_kind: string; revision: string
  status: 'CAN_DELETE' | 'REQUIRES_MERGE' | 'BLOCKED'
  can_delete: boolean; dependencies: OrganizationNodeDependency[]
}

export function preflightOrganizationNode(siteId: string, nodeUid: string): Promise<OrganizationNodePreflight> {
  const query = new URLSearchParams({ site_id: siteId })
  return apiRequest(`${root}/organization-nodes/${encodeURIComponent(nodeUid)}/deletion-preflight?${query}`)
}

export function deleteOrganizationNode(siteId: string, nodeUid: string, revision: string): Promise<{ status: 'DELETED'; revision: string }> {
  const query = new URLSearchParams({ site_id: siteId })
  return apiRequest(`${root}/organization-nodes/${encodeURIComponent(nodeUid)}/delete?${query}`, {
    method: 'POST', body: JSON.stringify({ revision, explicit_confirmation: true }),
  })
}

export function consolidateOrganizationNode(siteId: string, nodeUid: string, targetUid: string, revision: string): Promise<{ status: 'MERGED'; revision: string }> {
  const query = new URLSearchParams({ site_id: siteId })
  return apiRequest(`${root}/organization-nodes/${encodeURIComponent(nodeUid)}/merge?${query}`, {
    method: 'POST', body: JSON.stringify({ revision, target_uid: targetUid, explicit_confirmation: true }),
  })
}

export function reassignOrganizationDevices(
  siteId: string,
  nodeUid: string,
  deviceUuids: string[],
  targetUid: string,
  revision: string,
): Promise<{ revision: string; moved_count: number; preflight: OrganizationNodePreflight }> {
  const query = new URLSearchParams({ site_id: siteId })
  return apiRequest(`${root}/organization-nodes/${encodeURIComponent(nodeUid)}/device-reassignment?${query}`, {
    method: 'POST',
    body: JSON.stringify({ revision, device_uuids: deviceUuids, target_uid: targetUid, explicit_confirmation: true }),
  })
}

export interface InfrastructureApResourceFilters {
  station?: string; query?: string; ac_device_uuid?: string; ap_group?: string; recognition_status?: 'identified' | 'unidentified'; page?: number; page_size?: number
}
export function getInfrastructureApResources(siteId: string, filters: InfrastructureApResourceFilters, signal: AbortSignal): Promise<TracksideApBusinessPage> {
  const query = new URLSearchParams({ site_id: siteId })
  for (const [key, value] of Object.entries(filters)) if (value !== undefined && value !== '') query.set(key, String(value))
  return apiRequest(`${root}/ap-resources?${query}`, { signal })
}

export type ApDirection = 'up' | 'down' | 'not_applicable' | 'unspecified'
export type ApAreaType = 'section' | 'stabling' | 'access_line' | 'turnback_track' | 'crossover' | 'tail_track' | 'loop' | 'siding' | 'other' | 'unspecified'
export interface ApEngineeringAssignment {
  ap_identity_entity_id: string
  station_uid: string
  station_name: string
  direction: ApDirection
  section_uid: string
  section_name: string
  area_type: ApAreaType
  updated_at: string
}
export interface StationApResource {
  row_id: string
  mileage?: Mileage | null
  ap_identity_entity_id: string
  ap_uuid: string
  ap_name: string
  ap_mac: string
  serial_number: string
  model: string
  switch_device_uuid: string
  switch_name: string
  interface_name: string
  link_status: string
  recognition_status: 'identified' | 'unidentified'
  physical_station_uid: string
  physical_station_id: string
  physical_station_name: string
  physical_station_source: string
  station_affiliation_status: 'confirmed' | 'conflict' | 'unresolved'
  station_affiliation_reason: string
  assignment: ApEngineeringAssignment | null
  assignment_candidate?: ApEngineeringAssignment | null
}
export interface StationWorkspace {
  revision: string
  station_uid: string
  station_name: string
  station_code: string
  line_name: string
  construction_stage: ProjectPhase
  work_scope_status: WorkScopeStatus | null
  platform_layout: string
  direction_rule: string
  direction_configured: boolean
  writable: boolean
  switches: { device_uuid: string; name: string; ap_count: number }[]
  aps: StationApResource[]
  interval_aps?: StationApResource[]
  sections: Section[]
  area_groups: { key: string; label: string; area_type: ApAreaType; direction: ApDirection; section_uids: string[]; ap_count: number }[]
}
export interface ApAssignmentBatch {
  revision: string
  ap_identity_entity_ids: string[]
  station_uid: string
  direction: ApDirection
  section_uid: string
  area_type: ApAreaType
  explicit_confirmation?: boolean
}
export interface ApAssignmentBatchResult {
  revision: string
  changes: { before: ApEngineeringAssignment | null; after: ApEngineeringAssignment | null }[]
  failures: { device_uuid: string; code: string; message: string }[]
}
export function getStationWorkspace(siteId: string, stationUid: string, signal: AbortSignal, includeIntervalAps = false): Promise<StationWorkspace> {
  const query = new URLSearchParams({ site_id: siteId })
  if (includeIntervalAps) query.set('include_interval_aps', 'true')
  return apiRequest(`${root}/stations/${encodeURIComponent(stationUid)}/workspace?${query}`, { signal })
}
export function changeApAssignments(siteId: string, payload: ApAssignmentBatch, action: 'preview' | 'apply'): Promise<ApAssignmentBatchResult> {
  const query = new URLSearchParams({ site_id: siteId })
  return apiRequest(`${root}/ap-assignments/${action}?${query}`, {
    method: 'POST', body: JSON.stringify(payload),
  })
}
