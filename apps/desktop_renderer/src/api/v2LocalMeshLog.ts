import { apiRequest } from './client'
import { t } from '../i18n/runtime'

export const MAX_LOCAL_MESH_BYTES = 100 * 1024 * 1024
const sha256 = /^[a-f0-9]{64}$/
const previewLimit = 64 * 1024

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
  if (!result || !/^[a-f0-9]{32}$/.test(result.report_id) || !sha256.test(result.report_sha256)
    || (result.report_format !== 'json' && result.report_format !== 'zip')
    || !Number.isSafeInteger(result.report_size) || result.report_size < 1 || result.report_size > MAX_LOCAL_MESH_BYTES
    || !Number.isSafeInteger(result.record_count) || result.record_count < 0
    || !Number.isSafeInteger(result.event_count) || result.event_count < 0
    || !Number.isSafeInteger(result.issue_count) || result.issue_count < 0
    || result.source?.raw_size !== file.size || !sha256.test(result.source.raw_sha256)
    || (expectedSha && result.source.raw_sha256 !== expectedSha)
    || !sha256.test(result.source.content_sha256) || !result.summary || typeof result.summary !== 'object') {
    throw Error(t('mesh_local.invalid_result', '返回的文件范围或摘要无效。'))
  }
  return result
}
