import { apiRequest } from './client'
import type { IntegerWireId } from './v2IntegerCatalog'
import type { IntegerSyslogRadioEvent } from './v2SyslogRadioEvent'

export interface IntegerSyslogAddress {
  host: string
  port: number
}

export interface IntegerSyslogSavedListener {
  address: string
  port: number
  tcp_enabled: boolean
  udp_enabled: boolean
  revision: string
}

/** Verified logical file lengths for this runtime's sealed prefix only. */
export interface IntegerSyslogRunStorage {
  sealed_segments: number
  sealed_records: number
  message_payload_bytes: number
  raw_file_bytes: number
  receipt_file_bytes: number
  close_marker_bytes: number
  closed: boolean
}

export interface IntegerSyslogProtocolTraffic {
  received_records: number
  received_payload_bytes: number
  raw_confirmed_records: number
  raw_confirmed_payload_bytes: number
  rejected_before_admission: number
}

export interface IntegerSyslogTraffic {
  TCP: IntegerSyslogProtocolTraffic & { active_connections:number; accepted_connections:number }
  UDP: IntegerSyslogProtocolTraffic
}

export interface IntegerSyslogLiveRawPreview {
  coverage: 'LATEST_CONFIRMED_RAW_PREVIEW'
  total_count: number
  has_more: boolean
  items: Array<{
    sequence: string
    received_ns: string
    transport: 'TCP' | 'UDP'
    source_ip: string
    source_port: number
    raw_byte_length: number
    text_preview: string
    truncated: boolean
  }>
}

export interface IntegerSyslogStatus {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  state: string
  saved_listener: IntegerSyslogSavedListener
  address: IntegerSyslogAddress | null
  tcp_address: IntegerSyslogAddress | null
  udp_address: IntegerSyslogAddress | null
  loss: Record<string, number | string>
  bind_errors?: Partial<Record<'TCP' | 'UDP', number | null>>
  receive_errors?: Partial<Record<'TCP' | 'UDP', number | null>>
  resources_released?: boolean
  restart_available?: boolean
  previous_stop_failure?: Record<string, number | string>
  storage?: IntegerSyslogRunStorage | Record<string, never>
  traffic?: IntegerSyslogTraffic | Record<string, never>
  live_raw_preview?: IntegerSyslogLiveRawPreview
  confirmed_facts?: number
  finalization_recovery?: {
    state: 'NOT_CHECKED' | 'NONE' | 'RECOVERED' | 'PARTIAL' | 'UNCONFIRMED'
    promoted_segments: number
    missing_facts_segments?: number
    examined_runs?: number
    unconfirmed_runs?: number
    more_candidates?: boolean
    checkpoint_state?: 'VERIFIED' | 'RESET' | 'UNCONFIRMED'
    abandoned_recovery_state?: 'NONE' | 'UNCONFIRMED'
    abandoned_confirmed_segments?: number
    abandoned_more_segments?: boolean
  }
  runtime_owner?: boolean
  runtime_admission?: boolean
}

export interface IntegerSyslogConfig {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  saved_listener: IntegerSyslogSavedListener
}

export interface IntegerSyslogReadback {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  readback: Array<Record<string, unknown>>
  count: number
  total_count?: number
  has_more?: boolean
  coverage?: 'LATEST_COMMITTED_PREVIEW'
}

export interface IntegerSyslogHistoryScope {
  captureLaunchId: string
  runId: IntegerWireId
  sessionId: IntegerWireId
  rawStreamId: IntegerWireId
  segmentId: IntegerWireId
  rawSha256?: string
}

export interface IntegerSyslogHistoryScopeDiscovery {
  site_id?: IntegerWireId
  launch_id?: string
  capture_launch_id?: string
  run_id?: IntegerWireId
  session_id?: IntegerWireId
  raw_stream_id?: IntegerWireId
  segment_id?: IntegerWireId
  raw_sha256?: string
}

export interface IntegerSyslogHistoryFact {
  sequence: IntegerWireId
  transport: string
  source_ip: string
  source_port: number
  received_ns: string
  device_id: IntegerWireId | null
  address_id: IntegerWireId | null
  mapping_state: string
  parse_state: string
  format: string | null
  priority: number | null
  message: string | null
  reported_time_text: string | null
  device_time_with_offset: string | null
  radio_event?: IntegerSyslogRadioEvent | null
}

export interface IntegerSyslogHistoryPage {
  site_id: IntegerWireId
  launch_id: string
  capture_launch_id: string
  run_id: IntegerWireId
  session_id: IntegerWireId
  raw_stream_id: IntegerWireId
  segment_id: IntegerWireId
  items: IntegerSyslogHistoryFact[]
  has_more: boolean
  next_cursor: IntegerWireId | null
}

const MAX_SYSLOG_RECEIVED_NS = 9223372036854775807n

function validSyslogReceivedNs(value: unknown): value is string {
  return typeof value === 'string'
    && /^(0|[1-9][0-9]{0,18})$/.test(value)
    && BigInt(value) <= MAX_SYSLOG_RECEIVED_NS
}

function scopedParams(siteId: string, launchId: string): URLSearchParams {
  return new URLSearchParams({ site_id: siteId, launch_id: launchId })
}

function readOptions(signal?: AbortSignal) {
  return signal ? { signal, coalesce: false } : { coalesce: false as const }
}

export function getIntegerSyslogConfig(siteId: string, launchId: string, signal?: AbortSignal): Promise<IntegerSyslogConfig> {
  return apiRequest<IntegerSyslogConfig>(
    `/api/v2/integer/syslog/config?${scopedParams(siteId, launchId)}`,
    readOptions(signal),
  )
}

function validateListenerConfig(config: Omit<IntegerSyslogSavedListener, 'revision'>, expectedRevision: string): void {
  if (!/^[0-9a-f]{64}$/.test(expectedRevision) || typeof config.address !== 'string'
    || !Number.isInteger(config.port) || config.port < 1 || config.port > 65535
    || typeof config.tcp_enabled !== 'boolean' || typeof config.udp_enabled !== 'boolean'
    || !(config.tcp_enabled || config.udp_enabled)) throw new Error('请输入有效地址、端口及至少一种协议')
}

export function saveIntegerSyslogConfig(
  siteId: string, launchId: string, config: Omit<IntegerSyslogSavedListener, 'revision'>, expectedRevision: string, signal?: AbortSignal,
): Promise<IntegerSyslogConfig> {
  validateListenerConfig(config, expectedRevision)
  return apiRequest<IntegerSyslogConfig>(
    `/api/v2/integer/syslog/config?${scopedParams(siteId, launchId)}`,
    { method:'PUT', body:JSON.stringify({...config, expected_revision:expectedRevision}), ...(signal ? {signal}:{}), coalesce:false },
  )
}

export function getIntegerSyslogStatus(siteId: string, launchId: string, signal?: AbortSignal): Promise<IntegerSyslogStatus> {
  return apiRequest<IntegerSyslogStatus>(
    `/api/v2/integer/syslog/status?${scopedParams(siteId, launchId)}`,
    readOptions(signal),
  )
}

export function getIntegerSyslogReadback(siteId: string, launchId: string, signal?: AbortSignal): Promise<IntegerSyslogReadback> {
  return apiRequest<IntegerSyslogReadback>(
    `/api/v2/integer/syslog/readback?${scopedParams(siteId, launchId)}`,
    readOptions(signal),
  )
}

export function reopenIntegerSyslog(siteId: string, launchId: string, signal?: AbortSignal): Promise<IntegerSyslogStatus & { reopened: true }> {
  return apiRequest<IntegerSyslogStatus & { reopened: true }>(
    `/api/v2/integer/syslog/reopen?${scopedParams(siteId, launchId)}`,
    { method: 'POST', ...(signal ? { signal } : {}), coalesce: false },
  )
}

export type IntegerSyslogRestartStage = 'RESTARTED' | 'RESTARTED_PARTIAL' | 'DRAIN_UNCONFIRMED'
  | 'STOPPED_INTERRUPTED' | 'SAVE_UNCONFIRMED' | 'SAVED_INTERRUPTED' | 'START_UNCONFIRMED'

export function restartIntegerSyslogConfig(
  siteId:string, launchId:string, config:Omit<IntegerSyslogSavedListener,'revision'>,
  expectedRevision:string, signal?:AbortSignal,
): Promise<IntegerSyslogStatus & {restart_stage:IntegerSyslogRestartStage}> {
  validateListenerConfig(config, expectedRevision)
  return apiRequest<IntegerSyslogStatus & {restart_stage:IntegerSyslogRestartStage}>(
    `/api/v2/integer/syslog/config/restart?${scopedParams(siteId, launchId)}`,
    { method:'POST', body:JSON.stringify({...config,expected_revision:expectedRevision,confirm_restart:true}),
      ...(signal ? {signal} : {}), coalesce:false },
  )
}

export function retryMissingIntegerSyslog(siteId: string, launchId: string, signal?: AbortSignal): Promise<IntegerSyslogStatus & { recovered: boolean }> {
  return apiRequest<IntegerSyslogStatus & { recovered: boolean }>(
    `/api/v2/integer/syslog/retry-missing?${scopedParams(siteId, launchId)}`,
    { method: 'POST', ...(signal ? { signal } : {}), coalesce: false },
  )
}

export function stopIntegerSyslog(siteId: string, launchId: string, signal?: AbortSignal): Promise<IntegerSyslogStatus> {
  return apiRequest<IntegerSyslogStatus>(
    `/api/v2/integer/syslog/stop?${scopedParams(siteId, launchId)}`,
    { method: 'POST', ...(signal ? { signal } : {}), coalesce: false },
  )
}

export function getIntegerSyslogHistoryScope(
  siteId: string, launchId: string, signal?: AbortSignal,
): Promise<IntegerSyslogHistoryScopeDiscovery> {
  const params = new URLSearchParams({ site_id: siteId, requested_launch_id: launchId })
  return apiRequest<IntegerSyslogHistoryScopeDiscovery>(
    `/api/v2/integer/syslog/history/scope?${params}`,
    readOptions(signal),
  )
}

export function getIntegerSyslogHistory(
  siteId: string,
  launchId: string,
  scope: IntegerSyslogHistoryScope,
  options: { afterSequence?: IntegerWireId; limit?: number; signal?: AbortSignal } = {},
): Promise<IntegerSyslogHistoryPage> {
  const limit = options.limit ?? 32
  const after = options.afterSequence === undefined ? null : String(options.afterSequence)
  if (!/^[0-9a-f]{32}$/.test(launchId) || !/^[0-9a-f]{32}$/.test(scope.captureLaunchId)
    || !/^[0-9]+$/.test(String(scope.runId)) || !/^[0-9]+$/.test(String(scope.sessionId))
    || !/^[0-9]+$/.test(String(scope.rawStreamId)) || !/^[0-9]+$/.test(String(scope.segmentId))
    || (after !== null && !/^[0-9]+$/.test(after)) || !Number.isInteger(limit) || limit < 1 || limit > 64) {
    throw new Error('Syslog History 范围或游标无效')
  }
  const params = new URLSearchParams({
    site_id: siteId,
    requested_launch_id: launchId,
    capture_launch_id: scope.captureLaunchId,
    run_id: String(scope.runId),
    session_id: String(scope.sessionId),
    raw_stream_id: String(scope.rawStreamId),
    segment_id: String(scope.segmentId),
  })
  if (options.afterSequence !== undefined) params.set('after_sequence', after!)
  if (options.limit !== undefined) params.set('limit', String(limit))
  return apiRequest<IntegerSyslogHistoryPage>(
    `/api/v2/integer/syslog/history?${params}`,
    readOptions(options.signal),
  ).then(page => {
    if (String(page.site_id) !== String(siteId) || page.launch_id !== launchId
      || page.capture_launch_id !== scope.captureLaunchId
      || String(page.run_id) !== String(scope.runId) || String(page.session_id) !== String(scope.sessionId)
      || String(page.raw_stream_id) !== String(scope.rawStreamId) || String(page.segment_id) !== String(scope.segmentId)
      || !Array.isArray(page.items) || page.items.length > limit || typeof page.has_more !== 'boolean') {
      throw new Error('Host 返回的 Syslog History 范围不匹配')
    }
    let last = BigInt(after ?? '-1')
    for (const item of page.items) {
      if (!item || !/^[0-9]+$/.test(String(item.sequence)) || BigInt(String(item.sequence)) <= last
        || typeof item.transport !== 'string'
        || typeof item.source_ip !== 'string' || !Number.isInteger(item.source_port)
        || !validSyslogReceivedNs(item.received_ns)
        || (item.parse_state === 'UNINTERPRETED'
          ? item.format !== null || item.priority !== null || item.message !== null
          : item.parse_state !== 'PARSED' || (item.format !== 'rfc3164' && item.format !== 'rfc5424' && item.format !== 'unstructured')
            || typeof item.message !== 'string'
            || (item.priority !== null && (!Number.isInteger(item.priority) || item.priority < 0 || item.priority > 191)))) {
        throw new Error('Host 返回的 Syslog History 记录无效')
      }
      last = BigInt(String(item.sequence))
    }
    if (page.has_more ? page.items.length !== limit || String(page.next_cursor) !== String(last) : page.next_cursor !== null) {
      throw new Error('Host 返回的 Syslog History 游标不匹配')
    }
    return page
  })
}

export function integerSyslogHistoryRawDownloadRequest(
  siteId: string, launchId: string, scope: IntegerSyslogHistoryScope,
): { apiPath: string; query: Record<string, string>; suggestedName: string } {
  const rawSha256 = scope.rawSha256
  if (!/^[0-9a-f]{32}$/.test(launchId) || !/^[0-9a-f]{32}$/.test(scope.captureLaunchId)
    || !/^[0-9]+$/.test(String(scope.runId)) || !/^[0-9]+$/.test(String(scope.sessionId))
    || !/^[0-9]+$/.test(String(scope.rawStreamId)) || !/^[0-9]+$/.test(String(scope.segmentId))
    || typeof rawSha256 !== 'string' || !/^[a-f0-9]{64}$/.test(rawSha256)) {
    throw new Error('Syslog Raw History 鑼冨洿鎴栨牎楠屽€兼棤鏁?')
  }
  return {
    apiPath: '/api/v2/integer/syslog/history/raw',
    query: {
      site_id: siteId, requested_launch_id: launchId, capture_launch_id: scope.captureLaunchId,
      run_id: String(scope.runId), session_id: String(scope.sessionId),
      raw_stream_id: String(scope.rawStreamId), segment_id: String(scope.segmentId), raw_sha256: rawSha256,
    },
    suggestedName: `NetConsole-V2-Syslog-${scope.runId}-segment-${scope.segmentId}.raw`,
  }
}
