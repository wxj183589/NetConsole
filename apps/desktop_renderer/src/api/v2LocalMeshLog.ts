import { apiRequest } from './client'
import { t } from '../i18n/runtime'

export const MAX_LOCAL_MESH_BYTES = 100 * 1024 * 1024
const sha256 = /^[a-f0-9]{64}$/
const previewLimit = 64 * 1024
const meshPath = '/api/v2/integer/local-mesh-log/inspect'
const reportId = /^[a-f0-9]{32}$/
const integerId = /^[1-9][0-9]{0,18}$/
type MeshScope = { siteId: string; launchId: string }

function scopeQuery(scope: MeshScope) {
  return new URLSearchParams({ site_id: scope.siteId, requested_launch_id: scope.launchId })
}

export interface LocalMeshInspection {
  site_id: string
  launch_id: string
  scope: 'LOCAL_FILE_PREVIEW_ONLY'
  verification: 'MATCHED_EXPECTED_RAW_SHA256' | 'COMPUTED_RAW_SHA256'
  raw_size: number
  expanded_size: number
  raw_sha256: string
  content_sha256: string
  preview: string
  preview_bytes: number
  preview_truncated: boolean
  preview_search: 'INITIAL' | 'FOUND' | 'EOF_WITHOUT_OBSERVATIONS'
  next_preview_offset: number | null
  preview_first_log_time: string | null
  preview_last_log_time: string | null
  preview_observation_count: number
  preview_issue_count: number
  preview_events: Array<{
    event_type: string
    radio: number
    previous_sample_time: string | null
    current_sample_time: string | null
    observed_window_ms: number | null
    from_peer_mac: string | null
    to_peer_mac: string | null
    source_line_number: number
  }>
  scan: {
    complete_clock_blocks: number
    invalid_active_snapshots: number
    zero_count_rows: number
    oversize_clock_blocks: number
  }
  observations: Array<{
    line: number
    radio: number
    sample_time: string
    reported_link_state: string
    peer_mac: string
    local_rssi: number | null
    peer_rssi: number | null
  }>
}

export async function inspectLocalMeshLog(
  scope: { siteId: string; launchId: string }, file: File, expected: string, signal: AbortSignal,
  searchFrom?: number,
): Promise<LocalMeshInspection> {
  const name = file.name.toLowerCase()
  if (!/\.(log|txt|gz)$/.test(name) || file.size < 1 || file.size > MAX_LOCAL_MESH_BYTES) {
    throw Error(t('mesh_local.file_limit', '请选择不超过 100 MiB 的 LOG、TXT 或 GZIP 文件。'))
  }
  const expectedSha = expected.trim().toLowerCase()
  if (expectedSha && !sha256.test(expectedSha)) {
    throw Error(t('mesh_local.invalid_digest', '原始文件 SHA-256 必须为 64 位十六进制。'))
  }
  if (searchFrom !== undefined && (!expectedSha || !Number.isSafeInteger(searchFrom)
    || searchFrom < 0 || searchFrom >= MAX_LOCAL_MESH_BYTES)) {
    throw Error(t('mesh_local.invalid_result', '返回的文件范围或摘要无效。'))
  }
  const query = new URLSearchParams({
    site_id: scope.siteId, requested_launch_id: scope.launchId, format: name.endsWith('.gz') ? 'gzip' : 'text',
  })
  if (expectedSha) query.set('expected_sha256', expectedSha)
  if (searchFrom !== undefined) query.set('search_from', String(searchFrom))
  const result = await apiRequest<LocalMeshInspection>('/api/v2/integer/local-mesh-log/inspect?' + query, {
    method: 'POST', body: file, signal, redirect: 'error', headers: { 'Content-Type': 'application/octet-stream' },
  })
  signal.throwIfAborted()
  const next = result?.next_preview_offset
  const scan = result?.scan
  if (!result || result.site_id !== scope.siteId || result.launch_id !== scope.launchId
    || result.scope !== 'LOCAL_FILE_PREVIEW_ONLY' || result.raw_size !== file.size
    || !Number.isSafeInteger(result.expanded_size) || result.expanded_size < 1 || result.expanded_size > MAX_LOCAL_MESH_BYTES
    || !sha256.test(result.raw_sha256) || !sha256.test(result.content_sha256)
    || result.verification !== (expectedSha ? 'MATCHED_EXPECTED_RAW_SHA256' : 'COMPUTED_RAW_SHA256')
    || (expectedSha && result.raw_sha256 !== expectedSha)
    || typeof result.preview !== 'string' || result.preview.length > previewLimit
    || !Number.isSafeInteger(result.preview_bytes) || result.preview_bytes < 0 || result.preview_bytes > previewLimit
    || !Array.isArray(result.observations) || result.observations.length > 100
    || !Array.isArray(result.preview_events) || result.preview_events.length > result.preview_observation_count
    || result.preview_events.some(event => !event || !['ACTIVE_SWITCH', 'NO_ACTIVE', 'MULTI_ACTIVE'].includes(event.event_type)
      || !Number.isSafeInteger(event.radio) || event.radio < 1
      || !Number.isSafeInteger(event.source_line_number) || event.source_line_number < 1
      || event.previous_sample_time !== null && typeof event.previous_sample_time !== 'string'
      || event.current_sample_time !== null && typeof event.current_sample_time !== 'string'
      || event.observed_window_ms !== null && (!Number.isSafeInteger(event.observed_window_ms) || event.observed_window_ms < 0)
      || event.from_peer_mac !== null && typeof event.from_peer_mac !== 'string'
      || event.to_peer_mac !== null && typeof event.to_peer_mac !== 'string')
    || !scan || [scan.complete_clock_blocks, scan.invalid_active_snapshots, scan.zero_count_rows,
      scan.oversize_clock_blocks, result.preview_observation_count, result.preview_issue_count]
      .some(count => !Number.isSafeInteger(count) || count < 0 || count > result.expanded_size)
    || (scan.complete_clock_blocks === 0 && (scan.invalid_active_snapshots > 0 || scan.zero_count_rows > 0
      || result.preview_observation_count > 0))
    || result.preview_observation_count < result.observations.length
    || (next !== null && (next === undefined || !Number.isSafeInteger(next) || next < 0
      || next >= result.expanded_size || (searchFrom !== undefined && next <= searchFrom)))
    || result.preview_truncated !== (next !== null)
    || (searchFrom === undefined ? result.preview_search !== 'INITIAL'
      : result.preview_search !== 'FOUND' && result.preview_search !== 'EOF_WITHOUT_OBSERVATIONS')
    || (result.preview_search === 'FOUND' && !result.observations.length)
    || (result.preview_search === 'EOF_WITHOUT_OBSERVATIONS' && (next !== null || result.preview_bytes || result.observations.length))) {
    throw Error(t('mesh_local.invalid_result', '返回的文件范围或摘要无效。'))
  }
  return result
}

export interface LocalMeshAnalysisResult {
  site_id?: string
  launch_id?: string
  task_id?: string
  session_id?: string
  origin_launch_id?: string
  report_id: string
  report_sha256: string
  report_size: number
  report_format: 'json' | 'zip'
  record_count: number
  event_count: number
  issue_count: number
  source: { name: string; raw_size: number; expanded_size: number; raw_sha256: string; content_sha256: string }
  summary: Record<string, unknown>
}

function validAnalysis(result: LocalMeshAnalysisResult | undefined): result is LocalMeshAnalysisResult {
  return Boolean(result && reportId.test(result.report_id) && sha256.test(result.report_sha256)
    && ['json', 'zip'].includes(result.report_format)
    && Number.isSafeInteger(result.report_size) && result.report_size > 0 && result.report_size <= MAX_LOCAL_MESH_BYTES
    && [result.record_count, result.event_count, result.issue_count].every(count => Number.isSafeInteger(count) && count >= 0)
    && result.source && typeof result.source.name === 'string' && sha256.test(result.source.raw_sha256)
    && sha256.test(result.source.content_sha256) && result.summary && typeof result.summary === 'object')
}

function invalidResult() {
  return Error(t('mesh_local.invalid_result', '返回的文件范围或摘要无效。'))
}

function validTask(value: unknown): value is string {
  return typeof value === 'string' && integerId.test(value) && BigInt(value) <= 9223372036854775807n
}

export interface LocalMeshHistoryItem {
  task_id: string
  session_id: string
  origin_launch_id: string
  source_name: string
  input_format: 'text' | 'gzip'
  raw_size: number
  raw_sha256: string
  report_id: string | null
  failure_code?: 'INTERRUPTED' | 'PARSE_FAILED' | 'REPORT_FAILED' | 'RAW_UNCONFIRMED' | null
  state: 'STAGING_RAW' | 'RAW_READY' | 'COMPLETED' | 'RAW_ONLY' | 'CANCELLED' | 'UNCONFIRMED'
  stop_attempt_id?: string
}

export interface LocalMeshHistoryPage {
  site_id: string
  launch_id: string
  available: boolean
  items: LocalMeshHistoryItem[]
  next_before_task: string | null
}

export async function localMeshHistory(scope: MeshScope, signal: AbortSignal, before?: string): Promise<LocalMeshHistoryPage> {
  const query = scopeQuery(scope)
  if (before !== undefined) {
    if (!validTask(before)) throw invalidResult()
    query.set('before_task', before)
  }
  const result = await apiRequest<LocalMeshHistoryPage>(meshPath + '/history?' + query, { signal })
  signal.throwIfAborted()
  if (result?.site_id !== scope.siteId || result.launch_id !== scope.launchId || typeof result.available !== 'boolean'
    || !Array.isArray(result.items) || result.items.length > 20
    || result.items.some(item => !item || !validTask(item.task_id) || !validTask(item.session_id)
      || !reportId.test(item.origin_launch_id) || !sha256.test(item.raw_sha256) || typeof item.source_name !== 'string'
      || (item.input_format !== 'text' && item.input_format !== 'gzip')
      || !Number.isSafeInteger(item.raw_size) || item.raw_size < 1 || item.raw_size > MAX_LOCAL_MESH_BYTES
      || !['STAGING_RAW', 'RAW_READY', 'COMPLETED', 'RAW_ONLY', 'CANCELLED', 'UNCONFIRMED'].includes(item.state)
      || (item.stop_attempt_id !== undefined && !canStopLocalMeshHistory(item))
      || !(item.state === 'COMPLETED' ? item.report_id && reportId.test(item.report_id) : item.report_id === null))
    || (result.next_before_task !== null && (!validTask(result.next_before_task)
      || result.next_before_task !== result.items.at(-1)?.task_id))) throw invalidResult()
  return result
}

function matchesHistoryAnalysis(result: LocalMeshAnalysisResult, scope: MeshScope, item: LocalMeshHistoryItem) {
  return validAnalysis(result) && result.site_id === scope.siteId && result.launch_id === scope.launchId
    && result.task_id === item.task_id && result.session_id === item.session_id && result.origin_launch_id === item.origin_launch_id
    && result.source.raw_size === item.raw_size && result.source.raw_sha256 === item.raw_sha256
}

export async function replayLocalMeshHistory(scope: MeshScope, item: LocalMeshHistoryItem, signal: AbortSignal): Promise<LocalMeshAnalysisResult> {
  if (!validTask(item.task_id) || item.state !== 'COMPLETED') throw invalidResult()
  const result = await apiRequest<LocalMeshAnalysisResult & { site_id: string; launch_id: string }>(
    meshPath + '/history/' + item.task_id + '?' + scopeQuery(scope), { signal },
  )
  signal.throwIfAborted()
  if (!matchesHistoryAnalysis(result, scope, item) || result.report_id !== item.report_id) throw invalidResult()
  return result
}

export function canRetryLocalMeshHistory(item: LocalMeshHistoryItem): boolean {
  return item.state === 'RAW_ONLY' && (item.failure_code === 'INTERRUPTED' || item.failure_code === 'REPORT_FAILED')
}

export function canStopLocalMeshHistory(item: LocalMeshHistoryItem): item is LocalMeshHistoryItem & { stop_attempt_id: string } {
  return item.state === 'RAW_READY' && typeof item.stop_attempt_id === 'string' && reportId.test(item.stop_attempt_id)
}

export async function stopLocalMeshHistory(scope: MeshScope, item: LocalMeshHistoryItem, signal: AbortSignal): Promise<void> {
  if (!canStopLocalMeshHistory(item) || !validTask(item.task_id) || !validTask(item.session_id)
    || !reportId.test(item.origin_launch_id) || !sha256.test(item.raw_sha256)) throw invalidResult()
  const query = scopeQuery(scope)
  query.set('session_id', item.session_id)
  query.set('origin_launch_id', item.origin_launch_id)
  query.set('raw_sha256', item.raw_sha256)
  query.set('attempt_id', item.stop_attempt_id)
  const result = await apiRequest<Record<string, unknown>>(
    meshPath + '/history/' + item.task_id + '/stop?' + query, { method: 'POST', signal, redirect: 'error' },
  )
  signal.throwIfAborted()
  if (result?.site_id !== scope.siteId || result.launch_id !== scope.launchId || result.task_id !== item.task_id
    || result.session_id !== item.session_id || result.attempt_id !== item.stop_attempt_id
    || result.status !== 'STOP_REQUESTED') throw invalidResult()
}

export async function retryLocalMeshHistory(scope: MeshScope, item: LocalMeshHistoryItem, signal: AbortSignal): Promise<LocalMeshAnalysisResult> {
  if (!canRetryLocalMeshHistory(item) || !validTask(item.task_id) || !validTask(item.session_id)
    || !reportId.test(item.origin_launch_id) || !sha256.test(item.raw_sha256)) throw invalidResult()
  const query = scopeQuery(scope)
  query.set('session_id', item.session_id)
  query.set('origin_launch_id', item.origin_launch_id)
  query.set('raw_sha256', item.raw_sha256)
  const result = await apiRequest<LocalMeshAnalysisResult>(
    meshPath + '/history/' + item.task_id + '/retry?' + query, { method: 'POST', signal, redirect: 'error' },
  )
  signal.throwIfAborted()
  if (!matchesHistoryAnalysis(result, scope, item)) throw invalidResult()
  return result
}

export async function analyzeLocalMeshLog(
  scope: { siteId: string; launchId: string }, file: File, expected: string, signal: AbortSignal,
): Promise<LocalMeshAnalysisResult> {
  if (file.size < 1 || file.size > MAX_LOCAL_MESH_BYTES) throw Error(t('mesh_local.file_limit', '文件超过 100 MiB 限制。'))
  const query = new URLSearchParams({ site_id: scope.siteId, requested_launch_id: scope.launchId,
    format: file.name.toLowerCase().endsWith('.gz') ? 'gzip' : 'text', source_name: file.name })
  const expectedSha = expected.trim().toLowerCase()
  if (expectedSha && !sha256.test(expectedSha)) throw Error(t('mesh_local.invalid_digest', '原始文件 SHA-256 必须为 64 位十六进制。'))
  if (expectedSha) query.set('expected_sha256', expectedSha)
  const result = await apiRequest<LocalMeshAnalysisResult>('/api/v2/integer/local-mesh-log/inspect/analyze?' + query, {
    method: 'POST', body: file, signal, redirect: 'error', headers: { 'Content-Type': 'application/octet-stream' },
  })
  signal.throwIfAborted()
  if (!validAnalysis(result) || result.source.raw_size !== file.size
    || (expectedSha && result.source.raw_sha256 !== expectedSha)
    || (result.task_id !== undefined && (result.site_id !== scope.siteId || result.launch_id !== scope.launchId
      || !validTask(result.task_id) || !validTask(result.session_id)
      || typeof result.origin_launch_id !== 'string' || !reportId.test(result.origin_launch_id)))) {
    throw invalidResult()
  }
  return result
}
