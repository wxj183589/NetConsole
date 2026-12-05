import { apiRequest } from './client'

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
  variants: RailDesignRuleVariant[]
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
  code: string
  left_m: number
  right_m: number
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
  points?: RailDesignPoint[]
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
  auxiliary: RailDesignAuxiliaryLine[]
  points: RailDesignPoint[]
}

export interface RailDesignProject {
  id: string
  name: string
  published_version_id: string | null
}

export interface RailDesignVersion {
  id: string
  number: number
  status: RailDesignVersionStatus
  revision: number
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
}

export interface RailDesignIssue {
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

export function listRailDesignProjects(siteId: string, signal?: AbortSignal): Promise<{ items: RailDesignProject[] }> {
  return apiRequest(sitePath(root, siteId), { signal })
}

export function createRailDesignProject(siteId: string, name: string, preset: RailDesignPreset): Promise<RailDesignWorkspace> {
  return apiRequest(sitePath(root, siteId), { method: 'POST', body: JSON.stringify({ name, preset }) })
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
  address: VersionAddress, revision: number, data: RailDesignData,
): Promise<RailDesignGeneratePreview> {
  return apiRequest(versionPath(address, '/generate-preview'), { method: 'POST', body: JSON.stringify({ revision, data }) })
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

export function previewRailDesignWorkbook(siteId: string, projectId: string, file: File): Promise<RailDesignWorkbookPreview> {
  const form = new FormData()
  form.append('file', file, file.name)
  return apiRequest(sitePath(`${projectPath(projectId)}/workbook-preview`, siteId), { method: 'POST', body: form })
}

export function startRailDesignExport(address: VersionAddress): Promise<{ task_id: string }> {
  return apiRequest(versionPath(address, '/export'), { method: 'POST' })
}
