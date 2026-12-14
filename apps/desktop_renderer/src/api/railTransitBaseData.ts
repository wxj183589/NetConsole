import { apiRequest } from './client'
import type { BackendDownloadRequest } from '../../../desktop_electron/src/shared/bridge'
import type {
  BaseDataChange,
  BaseDataClearPreview,
  BaseDataClearResult,
  BaseDataEditSession,
  BaseDataEditScope,
  BaseDataEditSnapshot,
  BaseDataSaveResult,
  BaseDataValidationResult,
  DataQualityIssue,
  DataQualityEntityGroupPage,
  ImportApplyResult,
  ImportChange,
  ImportOperation,
  ImportPolicyStatus,
  ImportPreviewResult,
  MergeFieldDecision,
  Page,
  PageQuery,
  RailTransitSummary,
  Relation,
  Section,
  SectionGenerationPreview,
  Station,
  StationConflictPreview,
  StationDeletePreflight,
  StationSourcePreview,
  StationTemplatePreview,
  TracksideAp,
  Train,
  VehicleMr,
  RailRelationshipAction,
  RailRelationshipHistoryRecord,
  RailRelationshipRecord,
  RailRelationshipType,
} from '../types/railTransitBaseData'

const root = '/api/rail-transit/base-data'
export const BASE_DATA_ROLLBACK_AUTHORIZATION = 'BASE_DATA_ROLLBACK_AUTHORIZED'

function queryString(values: PageQuery = {}): string {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(values)) {
    if (Array.isArray(value)) {
      for (const item of value) if (item !== '') query.append(key, String(item))
    } else if (value !== undefined && value !== '') {
      query.set(key, String(value))
    }
  }
  const text = query.toString()
  return text ? `?${text}` : ''
}

export const getRailTransitSummary = (signal?: AbortSignal): Promise<RailTransitSummary> => apiRequest(`${root}/summary`, signal ? { signal } : undefined)
export const getRailTransitBaseDataEditSession = (signal?: AbortSignal): Promise<BaseDataEditSession> => apiRequest(`${root}/revision`, signal ? { signal } : undefined)
export const getRailTransitBaseDataEditSnapshot = (scope: BaseDataEditScope = 'all', signal?: AbortSignal): Promise<BaseDataEditSnapshot> => apiRequest(`${root}/edit-snapshot${queryString({ scope })}`, signal ? { signal } : undefined)
export const getRailTransitBaseDataClearPreview = (): Promise<BaseDataClearPreview> => apiRequest(`${root}/clear-preview`)
export const clearRailTransitBaseData = (payload: { site_id: string; base_revision: string; explicit_confirmation: boolean }): Promise<BaseDataClearResult> => apiRequest(`${root}/clear-all`, { method: 'POST', body: JSON.stringify(payload) })
export const validateRailTransitBaseDataChanges = (payload: { site_id: string; base_revision: string; scope?: BaseDataEditScope; changes: BaseDataChange[] }): Promise<BaseDataValidationResult> => apiRequest(`${root}/validate`, { method: 'POST', body: JSON.stringify(payload) })
export const saveRailTransitBaseDataChanges = (payload: { site_id: string; base_revision: string; scope?: BaseDataEditScope; changes: BaseDataChange[]; explicit_confirmation: boolean }): Promise<BaseDataSaveResult> => apiRequest(`${root}/changes`, { method: 'POST', body: JSON.stringify(payload) })
export const listStations = (values: PageQuery = {}, signal?: AbortSignal): Promise<Page<Station>> => apiRequest(`${root}/stations${queryString(values)}`, signal ? { signal } : undefined)
export const getStationSourcePreview = (): Promise<StationSourcePreview> => apiRequest(`${root}/station-source-preview`)
export const preflightStationDeletion = (payload: { site_id: string; base_revision: string; station_ids: string[] }): Promise<StationDeletePreflight> => apiRequest(`${root}/stations/delete-preflight`, { method: 'POST', body: JSON.stringify(payload) })
export const getStationConflictPreview = (baseRevision: string): Promise<StationConflictPreview> => apiRequest(`${root}/stations/conflicts${queryString({ base_revision: baseRevision })}`)
export const listSections = (values: PageQuery = {}, signal?: AbortSignal): Promise<Page<Section>> => apiRequest(`${root}/sections${queryString(values)}`, signal ? { signal } : undefined)
export const listTracksideAps = (values: PageQuery = {}, signal?: AbortSignal): Promise<Page<TracksideAp>> => apiRequest(`${root}/aps${queryString(values)}`, signal ? { signal } : undefined)
export const listTrains = (values: PageQuery = {}, signal?: AbortSignal): Promise<Page<Train>> => apiRequest(`${root}/trains${queryString(values)}`, signal ? { signal } : undefined)
export const listVehicleMrs = (values: PageQuery = {}, signal?: AbortSignal): Promise<Page<VehicleMr>> => apiRequest(`${root}/mrs${queryString(values)}`, signal ? { signal } : undefined)
export const listDataQualityIssues = (values: PageQuery = {}, signal?: AbortSignal): Promise<Page<DataQualityIssue>> => apiRequest(`${root}/issues${queryString(values)}`, signal ? { signal } : undefined)
export const listDataQualityIssueGroups = (values: PageQuery = {}, signal?: AbortSignal): Promise<DataQualityEntityGroupPage> => apiRequest(`${root}/issues/groups${queryString(values)}`, signal ? { signal } : undefined)
export const listRelations = (values: PageQuery = {}, signal?: AbortSignal): Promise<Page<Relation>> => apiRequest(`${root}/relations${queryString(values)}`, signal ? { signal } : undefined)
export const listEngineeringRelationships = (values: { relationship_type?: RailRelationshipType; entity_uid?: string } = {}): Promise<{ items: RailRelationshipRecord[]; total: number; revision: string }> => apiRequest(`/api/rail-transit/relationships${queryString(values)}`)
export const listEngineeringRelationshipHistory = (values: { relationship_type?: RailRelationshipType; entity_uid?: string } = {}): Promise<{ items: RailRelationshipHistoryRecord[]; total: number }> => apiRequest(`/api/rail-transit/relationships/history${queryString(values)}`)
export const mutateEngineeringRelationship = (payload: {
  relationship_type: RailRelationshipType
  action: RailRelationshipAction
  relationship_id?: string
  source_uid?: string
  target_uid?: string
  values?: Record<string, unknown>
  effective_from?: string
  effective_to?: string
  reason?: string
  actor?: string
  base_revision: string
  explicit_confirmation: boolean
}): Promise<{ relationship: RailRelationshipRecord | null; revision: string; history_event_id: string }> => apiRequest('/api/rail-transit/relationships', { method: 'POST', body: JSON.stringify(payload) })

export function previewRailTransitImport(file: File): Promise<ImportPreviewResult> {
  const form = new FormData()
  form.append('file', file, file.name)
  return apiRequest(`${root}/import-preview`, { method: 'POST', body: form })
}

export function previewStationTemplate(file: File): Promise<StationTemplatePreview> {
  const form = new FormData()
  form.append('file', file, file.name)
  return apiRequest(`${root}/station-template-preview`, { method: 'POST', body: form })
}

export const stationTemplateDownloadRequest = (): BackendDownloadRequest => ({
  apiPath: `${root}/station-template`,
  suggestedName: '线路站点与区间基础资料模板.xlsx',
})

export const stationTemplateExportDownloadRequest = (): BackendDownloadRequest => ({
  apiPath: `${root}/station-template-export`,
  suggestedName: '线路站点与区间基础资料.xlsx',
})

export function previewSectionGeneration(payload: {
  site_id: string
  base_revision: string
  line_metadata: {
    main_path_code: string
    increasing_direction_name: string
    decreasing_direction_name: string
    increasing_direction_line_side: string
    decreasing_direction_line_side: string
  }
  stations: Station[]
  current_sections: Section[]
}): Promise<SectionGenerationPreview> {
  return apiRequest(`${root}/section-generation-preview`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export const getRailTransitImportPolicies = (signal?: AbortSignal): Promise<ImportPolicyStatus> => apiRequest(`${root}/import-policies`, signal ? { signal } : undefined)

export function applyRailTransitImport(payload: {
  preview_id: string
  site_id: string
  explicit_confirmation: boolean
  decisions: MergeFieldDecision[]
  expected_database_sha256: string
}): Promise<ImportApplyResult> {
  return apiRequest(`${root}/import-apply`, { method: 'POST', body: JSON.stringify(payload) })
}

export async function listRailTransitImportOperations(signal?: AbortSignal): Promise<ImportOperation[]> {
  const page = await apiRequest<Page<ImportOperation>>(`${root}/import-operations`, signal ? { signal } : undefined)
  return page.items
}

export async function listRailTransitImportChanges(operationId: string, signal?: AbortSignal): Promise<ImportChange[]> {
  const page = await apiRequest<Page<ImportChange>>(`${root}/import-operations/${encodeURIComponent(operationId)}/changes`, signal ? { signal } : undefined)
  return page.items
}

export function rollbackRailTransitImport(operationId: string, authorizationToken = BASE_DATA_ROLLBACK_AUTHORIZATION): Promise<{ operation_id: string; status: string; rolled_back_at: string }> {
  return apiRequest(`${root}/import-operations/${encodeURIComponent(operationId)}/rollback`, {
    method: 'POST',
    body: JSON.stringify({ explicit_confirmation: true, authorization_token: authorizationToken }),
  })
}
