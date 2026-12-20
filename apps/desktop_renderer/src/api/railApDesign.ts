import { ApiRequestError, apiRequest } from './client'

export type RailDesignSide = 'left' | 'right'
export type RailDesignDirection = 'up' | 'down'
export type RailDesignVersionStatus = 'draft' | 'published' | 'archived'
export type RailDesignPreset = 'custom' | 'hangzhou_9_15' | 'taizhou_s2'

export interface RailDesignSpacing {
  min_spacing_m: number
  target_spacing_m: number
  max_spacing_m: number
}

export interface RailDesignRuleVariant extends RailDesignSpacing {
  environment?: string
  radius_max_m?: number
}

export interface RailDesignBusinessAllocation {
  id?: string
  from_station_uid: string
  to_station_uid: string
  quantity: number
  source?: string
  basis?: string
  source_group?: string
}

export interface RailDesignWorkbookIdentity {
  filename?: string
  sha256?: string
  source_version?: string
  source_date?: string
  source_status?: string
  full_name?: string
  imported_at?: string
  imported_by?: string
}

export interface RailDesignRules extends Partial<RailDesignSpacing> {
  end_clearance_m?: number
  variants?: RailDesignRuleVariant[]
  trackside_ap_business_allocations?: RailDesignBusinessAllocation[]
  line_name?: string
  phase?: string
  source_workbook_identity?: RailDesignWorkbookIdentity
  source_spacing_rules?: RailDesignSourceSpacing[]
}

export interface RailDesignSourceSpacing {
  source_label: string
  min_spacing_m: number
  best_max_m: number
  max_spacing_m: number
}

export interface RailDesignStation {
  id: string
  name: string
  engineering_name?: string
  official_name?: string
  operating_name_status?: 'verified' | 'pending'
  name_history?: string[]
  code: string
  left_m?: number
  right_m?: number
  platform_length_m: number
  left_clearance_m?: number
  right_clearance_m?: number
  left_low_offset_m?: number
  left_high_offset_m?: number
  right_low_offset_m?: number
  right_high_offset_m?: number
  left_segment?: number
  right_segment?: number
  station_uid?: string
  environment?: string
  platform_type?: string
  equipment_before?: string[]
  equipment_after?: string[]
  equipment_other?: string[]
  location?: string
  transfer_lines?: string
  sequence?: number
  station_type?: string
  shared_center_m?: number
  remark?: string
}

interface RailDesignRange {
  start_m: number
  end_m: number
  start_segment?: number
  end_segment?: number
}

export interface RailDesignCurve extends RailDesignRange {
  radius_m: number
  code?: string
  transition_length_m?: number
  remark?: string
  length_m?: number
  curve_direction?: string
}

export interface RailDesignEnvironment extends RailDesignRange {
  environment: string
}

export interface RailDesignOwnershipBoundary {
  from_station_id: string
  to_station_id: string
  mileage_m: number
  segment?: number
}

export interface RailDesignAlignment {
  start_m?: number
  end_m?: number
  start_segment?: number
  end_segment?: number
  direction: RailDesignDirection
  prefix: string
  chainage_prefix?: string
  low_endpoint_name?: string
  high_endpoint_name?: string
  curves: RailDesignCurve[]
  environments: RailDesignEnvironment[]
  ownership_boundaries: RailDesignOwnershipBoundary[]
}

export interface RailDesignChainage {
  side: RailDesignSide
  before_m: number
  after_m: number
  before_prefix?: string
  after_prefix?: string
  remark?: string
}

export interface RailDesignAuxiliaryLine {
  id: string
  name: string
  type: string
  station_id?: string
  points?: RailDesignPoint[]
  region_id?: string
  start_name?: string
  end_name?: string
  connection_uid?: string
  length_m?: number
  positioning?: string
  direction?: 'up' | 'down'
  chainage_prefix?: string
  start_m?: number
  end_m?: number
  connection_mode?: 'single' | 'double'
  start_connection_side?: RailDesignSide
  end_connection_side?: RailDesignSide
  start_connection_m?: number
  end_connection_m?: number
  active?: boolean
  rules?: Partial<RailDesignSpacing>
  remark?: string
}

export interface RailDesignRegion {
  id: string
  name: string
  type: string
  station_uid?: string
  remark?: string
}

export interface RailDesignChainageSegment extends RailDesignRange {
  id: string
  side: RailDesignSide
  number: number
  remark?: string
}

export interface RailDesignPoint {
  id: string
  code: string
  side: RailDesignSide | 'shared'
  direction: RailDesignDirection | 'not_applicable'
  mileage_m: number | null
  chainage_prefix?: string
  continuous_m: number | null
  chainage_segment?: number
  station_id: string
  owner_station_id: string
  interval_id: string
  interval_source?: string
  from_station_id?: string
  to_station_id?: string
  source: 'generated' | 'manual' | 'import'
  locked: boolean
  active: boolean
  remark: string
  quantity?: number
  location?: string
  auxiliary_id?: string
  auxiliary_type?: string
  curve_radius_m?: number
  curve_start_m?: number
  curve_end_m?: number
  distance_to_prev_m?: number | null
  distance_to_prev_display_m?: string
  uncertain?: boolean
  uncertainty_reasons?: string[]
  source_sheet?: string
  source_row?: number
}

export interface RailDesignData {
  rules: RailDesignRules
  stations: RailDesignStation[]
  left: RailDesignAlignment
  right: RailDesignAlignment
  chainages: RailDesignChainage[]
  chainage_segments?: RailDesignChainageSegment[]
  regions?: RailDesignRegion[]
  project_engineering?: RailDesignProjectEngineering
  facility_counts?: RailDesignFacilityCount[]
  auxiliary: RailDesignAuxiliaryLine[]
  points: RailDesignPoint[]
}

export interface RailDesignProjectEngineering {
  line_name?: string
  design_version?: string
  description?: string
  cad_origin?: { x?: number; y?: number; unit?: string; crs?: string }
  drawings?: RailDesignDrawing[]
}

export interface RailDesignDrawing {
  id: string
  name: string
  version?: string
  reference?: string
  remark?: string
}

export interface RailDesignFacilityCount {
  id: string
  region_id: string
  indoor_count: number
  yard_count: number
  other_count: number
  remark?: string
}

export interface RailDesignAxisProjection {
  start_m: number
  end_m: number
  length_m: number
  direction: RailDesignDirection | 'not_applicable'
  anchors: { id: string; name: string; kind: 'endpoint' | 'station'; mileage_m: number; position_m: number }[]
  intervals: { id: string; name: string; from_id: string; to_id: string; direction: RailDesignDirection; start_m: number; end_m: number; terminal?: boolean; boundary_source?: 'station_boundary' | 'station_center_reference' }[]
  points: { id: string; position_m: number; interval_id: string }[]
  ranges: { id: string; source_id?: string; kind: 'curve' | 'environment' | 'chainage'; start_m: number; end_m: number; label: string; source_start_m?: number; source_end_m?: number }[]
  ownership_segments?: { start_m: number; end_m: number; owner_station_id: string; source: 'explicit' | 'terminal_adjacent' | 'pending' | 'observed_points'; tone?: 'green' | 'orange' | 'pending' }[]
  auxiliary_links?: { station_id: string; name: string; position_m: number; lines: { id: string; name: string; type: string }[] }[]
}

export interface RailDesignAxisFeature {
  title: string
  kind: string
  from?: string
  to?: string
  lines?: { id: string; name: string; type: string }[]
}

export interface RailDesignStatisticRow {
  id: string
  name: string
  count: number
  point_ids: string[]
  length_m?: number | null
  average_spacing_m?: number | null
  min_spacing_m?: number | null
  max_spacing_m?: number | null
  compliant?: number
  exceeded?: number
  pending?: number
}

export interface RailDesignEngineeringPreview {
  actual_positions?: Record<string, { side: 'left' | 'right'; position_m: number }>
  success?: boolean
  code?: string
  message?: string
  issues: RailDesignIssue[]
  engineering_summary?: RailDesignEngineeringSummary
  review?: { affected_point_ids: string[]; changed_sections: string[] }
  point_spacing?: Record<string, { distance_m: number; source: 'source' | 'geometry'; status: 'pending' | 'compliant' | 'exceeded' }>
  alignments: Partial<Record<RailDesignSide, RailDesignAxisProjection | null>>
  aux_alignments?: Record<string, RailDesignAxisProjection>
  connected_auxiliary_tracks?: {
    id: string; name: string; type: string; start_side: RailDesignSide; end_side?: RailDesignSide
    station_id?: string; bounds_source?: 'observed_points'
    start_m: number; end_m: number; start_position_m: number; end_position_m: number
    start_connection_position_m?: number; end_connection_position_m?: number
    points: { id: string; position_m: number }[]
  }[]
  source_auxiliary_tracks?: (RailDesignAuxiliaryLine & {
    parent_id: string
    side: RailDesignSide | 'shared'
    bounds_source: 'engineering' | 'observed_points'
    point_ids: string[]
  })[]
  statistics: {
    total: number
    left: number
    right: number
    auxiliary: number
    station_count: number
    region_count: number
    auxiliary_count: number
    pending: number
    by_owner: RailDesignStatisticRow[]
    by_interval: RailDesignStatisticRow[]
    by_direction: RailDesignStatisticRow[]
    by_region: RailDesignStatisticRow[]
    by_auxiliary: RailDesignStatisticRow[]
    by_line?: RailDesignStatisticRow[]
  }
}

export interface RailDesignEngineeringSummary {
  totals: (RailDesignStatisticRow & { source: 'points' | 'manual' })[]
  stations: (RailDesignStatisticRow & {
    left: number; left_low: number; left_high: number; left_pending: number
    right: number; right_low: number; right_high: number; right_pending: number
    stabling: number; auxiliary: number; access: number; remark?: string
  })[]
  facilities: {
    id: string; name: string; type: string; indoor_count: number; yard_count: number; other_count: number
    count: number; remark?: string; source: 'manual'
  }[]
  access: (RailDesignStatisticRow & { type: string })[]
  total: number
  point_total: number
  fiber?: { rows: unknown[]; two_spare_odf: number | null; one_spare_odf: number | null }
  manual_total: number
}

export interface RailDesignProject {
  id: string
  name: string
  published_version_id: string | null
  baseline_version_id?: string | null
  baseline_status?: 'CURRENT' | 'CONFIRMED' | 'PENDING_CONFIRMATION'
}

export interface RailDesignPlanningSummaryItem {
  station_id: string
  station_uid: string
  station_name: string
  location_class: 'station' | 'auxiliary' | 'unassigned'
  baseline_count: number
  current_count: number
  added_count: number
  removed_count: number
  moved_in_count: number
  moved_out_count: number
  associated_count: number
  pending_count: number
  review_required_count: number
  management_vlans: string[]
  remark: string
  point_ids: string[]
}

export interface RailDesignPlanningSummary {
  project_id: string
  baseline_version_id: string | null
  current_version_id: string | null
  baseline_status: 'CURRENT' | 'CONFIRMED' | 'PENDING_CONFIRMATION'
  baseline_total: number
  current_total: number
  associated_total: number
  pending_total: number
  items: RailDesignPlanningSummaryItem[]
}

export interface RailDesignVersion {
  id: string
  number: number
  status: RailDesignVersionStatus
  revision: number
  created_at?: string
}

export interface RailDesignWorkspace {
  project: RailDesignProject
  versions: RailDesignVersion[]
  version: RailDesignVersion & { data: RailDesignData }
  point_interval_labels?: Record<string, string>
}

export interface RailDesignPublishPreview {
  expected_published_version_id: string
  added: RailDesignPoint[]
  changed: RailDesignPoint[]
  removed: RailDesignPoint[]
  engineering_changes?: string[]
  review_point_ids?: string[]
}

export interface RailDesignIssue {
  point_id?: string
  code: string
  message: string
  side?: RailDesignSide
  sheet?: string
  row?: number | null
  field?: string
}

export interface RailDesignGeneratePreview {
  points: RailDesignPoint[]
  issues: RailDesignIssue[]
}

export interface RailDesignWorkbookPreview {
  target: { site_id: string; project_id: string; version_id: string; revision: number }
  data: RailDesignData
  issues: RailDesignIssue[]
  layout: { schema: string; sheets: unknown[] }
}

interface VersionAddress {
  siteId: string
  projectId: string
  versionId: string
}

const root = '/api/rail-transit/ap-design/projects'

function sitePath(path: string, siteId: string, versionId?: string): string {
  const query = new URLSearchParams({ site_id: siteId })
  if (versionId) query.set('version_id', versionId)
  return `${path}?${query}`
}

function projectPath(projectId: string): string {
  return `${root}/${encodeURIComponent(projectId)}`
}

function versionPath({ siteId, projectId, versionId }: VersionAddress, suffix = ''): string {
  return sitePath(`${projectPath(projectId)}/versions/${encodeURIComponent(versionId)}${suffix}`, siteId)
}

export function listRailDesignProjects(
  siteId: string, signal?: AbortSignal, stationUid = '',
): Promise<{ items: RailDesignProject[] }> {
  const query = new URLSearchParams({ site_id: siteId })
  if (stationUid) query.set('station_uid', stationUid)
  return apiRequest(`${root}?${query}`, { signal })
}

export function createRailDesignProject(siteId: string, name: string, preset: RailDesignPreset): Promise<RailDesignWorkspace> {
  return apiRequest(sitePath(root, siteId), { method: 'POST', body: JSON.stringify({ name, preset }) })
}

export function getRailDesignPlanningSummary(
  siteId: string, projectId: string, signal?: AbortSignal,
): Promise<RailDesignPlanningSummary> {
  return apiRequest(sitePath(`${projectPath(projectId)}/planning-summary`, siteId), { signal })
}

export function confirmRailDesignBaseline(
  siteId: string, projectId: string, versionId: string,
): Promise<RailDesignWorkspace> {
  return apiRequest(sitePath(`${projectPath(projectId)}/baseline`, siteId), {
    method: 'POST', body: JSON.stringify({ version_id: versionId, explicit_confirmation: true }),
  })
}

export function getRailDesignProject(
  siteId: string, projectId: string, versionId?: string, signal?: AbortSignal,
): Promise<RailDesignWorkspace> {
  return apiRequest(sitePath(projectPath(projectId), siteId, versionId), { signal })
}

export function cloneRailDesignVersion(address: VersionAddress): Promise<RailDesignWorkspace> {
  return apiRequest(sitePath(`${projectPath(address.projectId)}/versions`, address.siteId), {
    method: 'POST', body: JSON.stringify({ base_version_id: address.versionId }),
  })
}

export function saveRailDesignVersion(address: VersionAddress, revision: number, data: RailDesignData): Promise<RailDesignWorkspace> {
  return apiRequest(versionPath(address), { method: 'PUT', body: JSON.stringify({ revision, data }) })
}

export function previewRailDesignGeneration(
  address: VersionAddress, revision: number, data: RailDesignData, auxiliaryId?: string,
): Promise<RailDesignGeneratePreview> {
  return apiRequest(versionPath(address, '/generate-preview'), {
    method: 'POST', body: JSON.stringify({ revision, data, auxiliary_id: auxiliaryId }),
  })
}

export function previewRailDesignPublication(address: VersionAddress, revision: number): Promise<RailDesignPublishPreview> {
  return apiRequest(versionPath(address, '/publish-preview'), { method: 'POST', body: JSON.stringify({ revision }) })
}

export function publishRailDesignVersion(
  address: VersionAddress, revision: number, expectedPublishedVersionId: string | null,
): Promise<RailDesignWorkspace> {
  return apiRequest(versionPath(address, '/publish'), {
    method: 'POST',
    body: JSON.stringify({ revision, explicit_confirmation: true, expected_published_version_id: expectedPublishedVersionId || '' }),
  })
}

export function previewRailDesignWorkbook(
  { siteId, projectId, versionId }: VersionAddress, file: File, engineeringPlan?: File,
): Promise<RailDesignWorkbookPreview> {
  const form = new FormData()
  form.append('file', file, file.name)
  if (engineeringPlan) form.append('engineering_plan', engineeringPlan, engineeringPlan.name)
  return apiRequest(sitePath(`${projectPath(projectId)}/workbook-preview`, siteId, versionId), { method: 'POST', body: form })
}

export function startRailDesignExport(address: VersionAddress): Promise<{ task_id: string }> {
  return apiRequest(versionPath(address, '/export'), { method: 'POST' })
}

export interface RailDesignPdfSelection {
  scope: 'all' | 'station' | 'interval' | 'conditions' | 'facilities'
  station_id?: string
  interval_id?: string
  region_id?: string
  revision?: number
}

export function startRailDesignPdfExport(address: VersionAddress, selection: RailDesignPdfSelection): Promise<{ task_id: string }> {
  return apiRequest(versionPath(address, '/export-pdf'), { method: 'POST', body: JSON.stringify(selection) })
}

async function engineeringResponse(path: string, options: RequestInit): Promise<RailDesignEngineeringPreview> {
  const result = await apiRequest<RailDesignEngineeringPreview>(path, options)
  if (!result || typeof result.success !== 'boolean' || !result.alignments || !result.statistics || !Array.isArray(result.issues)) {
    throw new ApiRequestError('后端未返回工程计算结果，请重新启动 NetConsole 后重试。', 0, 'INVALID_ENGINEERING_RESPONSE')
  }
  return result
}

export function previewRailDesignEngineering(
  address: VersionAddress, data: RailDesignData, signal?: AbortSignal,
): Promise<RailDesignEngineeringPreview> {
  return engineeringResponse(versionPath(address, '/engineering-draft-preview'), {
    method: 'POST', body: JSON.stringify({ data }), signal,
  })
}

export function getSavedRailDesignEngineering(
  address: VersionAddress, revision: number, signal?: AbortSignal, stationUid?: string,
): Promise<RailDesignEngineeringPreview> {
  const query = new URLSearchParams({ revision: String(revision) })
  if (stationUid) query.set('station_uid', stationUid)
  return engineeringResponse(`${versionPath(address, '/engineering-preview')}&${query}`, { method: 'GET', signal })
}
