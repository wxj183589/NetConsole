import { apiRequest } from './client'
import type { BackendDownloadRequest } from '../../../desktop_electron/src/shared/bridge'
import type {
  ApManagementVlanPlanningMode, ApManagementVlanPreview, TracksideApBusinessPage,
  TracksideApBusinessExportProposal, TracksideApBusinessExportRequest, TracksideApOnlineStatus, TracksideApPlan, TracksideApPlanDraft, TracksideApPlanPreview, TracksideApPlanRow,
  TracksideApScopeExcludedPage, TracksideApUnmatchedOnlinePage,
  TracksideApTask, TracksideApUpdateRequest, TracksideSwitchAdapterCatalog,
  TracksideSwitchSampleRequest, WpsTracksideTarget,
  WpsTracksideTargetCode, WpsTracksideTargetUpdate,
} from '../types/tracksideApBusiness'
import type { TracksideAp } from '../types/railTransitBaseData'

const root = '/api/rail-transit/trackside-ap-business'
const wpsRoot = `${root}/wps`

export type TracksideIssueAction = 'confirm' | 'handle' | 'verify' | 'close'
export type TracksideApScopeOverrideLevel = 'station' | 'device' | 'port' | 'ap'
export type TracksideApScopeOverrideMode = 'include' | 'exclude'
export interface TracksideApMaintenanceScopeOverride {
  level: TracksideApScopeOverrideLevel
  mode: TracksideApScopeOverrideMode
  station_id?: string
  device_uuid?: string
  interface_name?: string
  ap_uuid?: string
  ap_mac?: string
}
export interface TracksideApMaintenanceScope {
  version: number
  project_ids: string[]
  overrides: TracksideApMaintenanceScopeOverride[]
}
export interface TracksideApConcurrency {
  concurrency: number
  options: number[]
}
export interface TracksideIssue {
  event_uuid: string
  ap_uuid: string
  issue_type: string
  first_detected_at: string
  first_ap_rx_dbm: string
  first_switch_rx_dbm: string
  station_name: string
  switch_name: string
  switch_device_id: string
  switch_interface: string
  event_status: 'OPEN' | 'RESOLVED'
  resolved_at: string
  recovered_ap_rx_dbm: string
  recovered_switch_rx_dbm: string
  last_abnormal_at: string
  evidence_quality: string
  source_revision_first: string
  source_revision_last: string
  operations: { action: TracksideIssueAction; at: string; note: string }[]
}

export function listTracksideIssues(site: string, apUuid: string) {
  const params = new URLSearchParams({ expected_site: site, ap_uuid: apUuid })
  return apiRequest<{ history_available: boolean; items: TracksideIssue[] }>(`${root}/issues?${params}`)
}

export function applyTracksideIssueAction(site: string, eventUuid: string, action: TracksideIssueAction, note: string) {
  return apiRequest<TracksideIssue>(`${root}/issues/${encodeURIComponent(eventUuid)}/actions`, {
    method: 'POST', body: JSON.stringify({ expected_site: site, action, note }),
  })
}
const invalidArtifactNamePattern = /[\u0000-\u001f\u007f<>:"/\\|?*]/
const tracksideBusinessArtifactNamePattern = /^.+_轨旁AP业务_\d{8}_\d{6}\.xlsx$/
const switchSampleArtifactNamePattern = /^[a-z0-9._-]+-adapter-sample-[a-z0-9._-]+-\d{8}_\d{6}\.zip$/i

export function getTracksideApMaintenanceScope(): Promise<TracksideApMaintenanceScope> {
  return apiRequest(`${root}/maintenance-scope`)
}

export function updateTracksideApMaintenanceScope(
  expectedSite: string,
  scope: Pick<TracksideApMaintenanceScope, 'project_ids' | 'overrides'>,
): Promise<TracksideApMaintenanceScope> {
  return apiRequest(`${root}/maintenance-scope`, {
    method: 'PUT',
    body: JSON.stringify({ expected_site: expectedSite, ...scope, version: 1 }),
  })
}

export function listTracksideApBusiness(params: {
  project_id?: string; station?: string; stations?: string[]; query?: string; optical_anomaly_only?: boolean; page?: number; page_size?: number; expected_revision?: string; expected_site?: string
} = {}, signal?: AbortSignal): Promise<TracksideApBusinessPage> {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (Array.isArray(value)) value.forEach((entry) => query.append(key, entry))
    else if (value !== undefined && value !== '') query.set(key, String(value))
  }
  return apiRequest(`${root}/rows?${query}`, signal ? { signal } : undefined)
}

export function getTracksideApConcurrency(): Promise<TracksideApConcurrency> {
  return apiRequest(`${root}/concurrency`)
}

export function saveTracksideApConcurrency(concurrency: number): Promise<TracksideApConcurrency> {
  return apiRequest(`${root}/concurrency`, {
    method: 'PUT',
    body: JSON.stringify({ concurrency }),
  })
}

export function startTracksideApUpdate(payload: TracksideApUpdateRequest = {}): Promise<TracksideApTask> {
  return apiRequest(`${root}/update`, { method: 'POST', body: JSON.stringify(payload) })
}

export function getTracksideApBusinessExportProposal(): Promise<TracksideApBusinessExportProposal> {
  return apiRequest(`${root}/export/proposal`)
}

export function startTracksideApBusinessExport(
  request?: TracksideApBusinessExportRequest,
): Promise<TracksideApTask> {
  const payload = request
    ? {
        generated_at: request.generated_at,
        suggested_name: request.suggested_name,
        expected_revision: request.expected_revision,
        project_id: request.project_id,
        station: request.station,
        stations: request.stations,
        query: request.query,
        selected_row_ids: request.selected_row_ids,
      }
    : undefined
  return apiRequest(`${root}/export`, {
    method: 'POST',
    ...(payload
      ? {
          body: JSON.stringify(payload),
        }
      : {}),
  })
}

export function listTracksideWpsTargets(siteId = ''): Promise<WpsTracksideTarget[]> {
  const query = siteId ? `?site_id=${encodeURIComponent(siteId)}` : ''
  return apiRequest(`${wpsRoot}/targets${query}`)
}

export function updateTracksideWpsTarget(
  targetCode: WpsTracksideTargetCode,
  payload: WpsTracksideTargetUpdate,
): Promise<WpsTracksideTarget> {
  return apiRequest(`${wpsRoot}/targets/${encodeURIComponent(targetCode)}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function testTracksideWpsTarget(targetCode: WpsTracksideTargetCode): Promise<{
  target_code: WpsTracksideTargetCode
  result: Record<string, unknown>
}> {
  return apiRequest(`${wpsRoot}/targets/${encodeURIComponent(targetCode)}/connection-test`, {
    method: 'POST',
  })
}

export function migrateTracksideWpsLegacyBinding(targetCode: WpsTracksideTargetCode): Promise<{
  target_code: WpsTracksideTargetCode
  result: Record<string, unknown>
}> {
  return apiRequest(`${wpsRoot}/targets/${encodeURIComponent(targetCode)}/migrate-legacy-binding`, {
    method: 'POST',
  })
}

export function probeTracksideWpsTarget(targetCode: WpsTracksideTargetCode): Promise<{
  target_code: WpsTracksideTargetCode
  result: Record<string, unknown>
}> {
  return apiRequest(`${wpsRoot}/targets/${encodeURIComponent(targetCode)}/runtime-write-probe`, {
    method: 'POST',
  })
}

export function syncTestTracksideWpsTarget(targetCode: WpsTracksideTargetCode): Promise<{
  target_code: WpsTracksideTargetCode
  result: Record<string, unknown>
}> {
  return apiRequest(`${wpsRoot}/targets/${encodeURIComponent(targetCode)}/sync-test-sheet`, {
    method: 'POST',
  })
}

export function probeTracksideWpsSheetTabColor(targetCode: WpsTracksideTargetCode): Promise<{
  target_code: WpsTracksideTargetCode
  result: Record<string, unknown>
}> {
  return apiRequest(`${wpsRoot}/targets/${encodeURIComponent(targetCode)}/sheet-tab-color-probe`, {
    method: 'POST',
  })
}

export function probeTracksideWpsColumnWidth(targetCode: WpsTracksideTargetCode): Promise<{
  target_code: WpsTracksideTargetCode
  result: Record<string, unknown>
}> {
  return apiRequest(`${wpsRoot}/targets/${encodeURIComponent(targetCode)}/column-width-probe`, {
    method: 'POST',
  })
}

export function revalidateTracksideWpsDeployment(targetCode: WpsTracksideTargetCode): Promise<{
  target_code: WpsTracksideTargetCode
  result: Record<string, unknown>
}> {
  return apiRequest(`${wpsRoot}/targets/${encodeURIComponent(targetCode)}/revalidate-deployment`, {
    method: 'POST',
  })
}

export function syncTracksideWpsDocument(payload: {
  expected_revision?: string
  project_id?: string
  initialize_binding?: boolean
  stations?: string[]
} = {}): Promise<TracksideApTask> {
  return apiRequest(`${wpsRoot}/sync`, {
    method: 'POST',
    body: JSON.stringify({
      ...payload,
      target_codes: ['wps_standard_spreadsheet'],
    }),
  })
}

export function listTracksideSwitchAdapters(): Promise<TracksideSwitchAdapterCatalog> {
  return apiRequest(`${root}/switch-adapters`)
}

export function startTracksideSwitchSample(payload: TracksideSwitchSampleRequest): Promise<TracksideApTask> {
  return apiRequest(`${root}/switch-adapters/sample`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function getTracksideApTask(taskId: string): Promise<TracksideApTask> {
  return apiRequest(`${root}/tasks/${encodeURIComponent(taskId)}`)
}

export function getTracksideApWpsTask(taskId: string): Promise<TracksideApTask> {
  return apiRequest(`${root}/tasks/${encodeURIComponent(taskId)}`)
}

export function cancelTracksideApTask(taskId: string): Promise<TracksideApTask> {
  return apiRequest(`${root}/tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' })
}

export function recoverTracksideApTasks(): Promise<TracksideApTask[]> {
  return apiRequest(`${root}/tasks/recover`, { method: 'POST' })
}

export function getTracksideApPlan(signal?: AbortSignal): Promise<TracksideApPlan> {
  return apiRequest(`${root}/plan`, signal ? { signal } : undefined)
}

export function getTracksideApOnlineStatus(projectId = '', expectedSite = '', signal?: AbortSignal): Promise<TracksideApOnlineStatus> {
  const params = new URLSearchParams()
  if (projectId) params.set('project_id', projectId)
  if (expectedSite) params.set('expected_site', expectedSite)
  const query = params.toString()
  return apiRequest(`${root}/plan/online-status${query ? `?${query}` : ''}`, signal ? { signal } : undefined)
}

export function listTracksideApOnlineExcluded(page = 1, pageSize = 50, projectId = ''): Promise<TracksideApScopeExcludedPage> {
  const query = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  if (projectId) query.set('project_id', projectId)
  return apiRequest(`${root}/plan/online-status/excluded?${query}`)
}

export function listTracksideApOnlineUnmatched(page = 1, pageSize = 50, projectId = ''): Promise<TracksideApUnmatchedOnlinePage> {
  const query = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  if (projectId) query.set('project_id', projectId)
  return apiRequest(`${root}/plan/online-status/unmatched?${query}`)
}

export function previewTracksideApPlan(file: File, duplicateStrategy: 'replace' | 'skip' | 'error'): Promise<TracksideApPlanPreview> {
  const form = new FormData()
  form.append('file', file)
  form.append('duplicate_strategy', duplicateStrategy)
  return apiRequest(`${root}/plan/import/preview`, { method: 'POST', body: form })
}

export function previewTracksideApVlanAutoGroup(payload: {
  planning_mode: ApManagementVlanPlanningMode
  auto_group_station_count: number
  current: TracksideApPlanDraft
}): Promise<ApManagementVlanPreview> {
  return apiRequest(`${root}/plan/auto-group-preview`, { method: 'POST', body: JSON.stringify(payload) })
}

export function previewTracksideApVlanChange(
  proposed: TracksideApPlanDraft,
): Promise<ApManagementVlanPreview> {
  return apiRequest(`${root}/plan/adjustment-preview`, {
    method: 'POST',
    body: JSON.stringify({ proposed }),
  })
}

export function saveTracksideApPlan(draft: TracksideApPlanDraft | TracksideApPlanRow[]): Promise<TracksideApTask> {
  const payload = Array.isArray(draft)
    ? { rows: draft }
    : { draft, expected_revision: draft.planning.revision }
  return apiRequest(`${root}/plan/save`, {
    method: 'POST',
    body: JSON.stringify({
      ...payload,
      explicit_confirmation: true,
      audit: { source: 'electron-trackside-plan' },
    }),
  })
}

export function exportTracksideApPlan(template = false): Promise<TracksideApTask> {
  return apiRequest(`${root}/plan/export`, {
    method: 'POST',
    body: JSON.stringify({ template }),
  })
}

export const tracksideApPlanDownloadRequest = (artifactId: string, suggestedName = '轨旁AP规划及上线概览.xlsx'): BackendDownloadRequest => ({
  apiPath: `${root}/plan/artifacts/${encodeURIComponent(artifactId)}/download`,
  suggestedName,
})

export function exportTracksideApBase(template = false, rows?: TracksideAp[]): Promise<TracksideApTask> {
  return apiRequest(`${root}/base/export`, { method: 'POST', body: JSON.stringify({ template, ...(rows ? { rows } : {}) }) })
}

export interface TracksideApImportIssueExportRow {
  row_number: number
  result: string
  severity: string
  code: string
  field_name: string
  original_value: string
  message: string
  suggested_action: string
  ap_name: string
  point_code: string
  ap_mac: string
}

export function exportTracksideApImportIssues(
  issues: TracksideApImportIssueExportRow[],
): Promise<TracksideApTask> {
  return apiRequest(`${root}/base/export`, {
    method: 'POST',
    body: JSON.stringify({ issues }),
  })
}

export function exportTracksideApRenameCommands(rows?: TracksideAp[]): Promise<TracksideApTask> {
  return apiRequest(`${root}/base/rename-commands/export`, { method: 'POST', body: JSON.stringify(rows ? { rows } : {}) })
}

export const tracksideApBaseDownloadRequest = (artifactId: string, suggestedName: string): BackendDownloadRequest => ({
  apiPath: `${root}/base/artifacts/${encodeURIComponent(artifactId)}/download`,
  suggestedName,
})

export const tracksideApRenameCommandDownloadRequest = (artifactId: string, suggestedName: string): BackendDownloadRequest => ({
  apiPath: `${root}/base/rename-commands/artifacts/${encodeURIComponent(artifactId)}/download`,
  suggestedName,
})

function normalizeTracksideApBusinessArtifactName(value: string): string {
  const suggestedName = value.trim()
  if (
    !suggestedName
    || suggestedName.length > 180
    || suggestedName === '.'
    || suggestedName === '..'
    || suggestedName.endsWith('.')
    || invalidArtifactNamePattern.test(suggestedName)
    || !tracksideBusinessArtifactNamePattern.test(suggestedName)
  ) {
    throw new TypeError('artifactName must be a safe file name')
  }
  return suggestedName
}

export const tracksideApBusinessDownloadRequest = (artifactId: string, artifactName: string): BackendDownloadRequest => ({
  apiPath: `${root}/artifacts/${encodeURIComponent(artifactId)}/download`,
  suggestedName: normalizeTracksideApBusinessArtifactName(artifactName),
})

export const tracksideSwitchSampleDownloadRequest = (
  artifactId: string,
  artifactName: string,
): BackendDownloadRequest => {
  const suggestedName = artifactName.trim()
  if (
    !suggestedName
    || suggestedName.length > 180
    || invalidArtifactNamePattern.test(suggestedName)
    || !switchSampleArtifactNamePattern.test(suggestedName)
  ) {
    throw new TypeError('artifactName must be a safe switch sample file name')
  }
  return {
    apiPath: `${root}/switch-adapters/artifacts/${encodeURIComponent(artifactId)}/download`,
    suggestedName,
  }
}
