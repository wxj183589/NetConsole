import { apiRequest } from './client'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'
import { getRuntimeConfig, resolveApiUrl } from '../platform/runtime'

export interface IntegerHeartbeatScope {
  siteId: IntegerWireId
  launchId: string
}

interface IntegerHeartbeatBinding {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  run_id: IntegerWireId
}

export type IntegerHeartbeatState = 'READY' | 'RUNNING' | 'STOPPED' | 'COMPLETED' | 'FAILED' | 'DRAIN_UNCONFIRMED'

export interface IntegerHeartbeatStatus extends Omit<IntegerHeartbeatBinding, 'run_id'> {
  run_id: IntegerWireId | null
  runtime_selection_required?: boolean
  runtime_admission?: boolean
  target?: IntegerHeartbeatCurrentTarget & { address: string }
  state: IntegerHeartbeatState
  drained: boolean
  drain_unconfirmed: boolean
}

export interface IntegerHeartbeatFact {
  run_id: IntegerWireId
  sequence: IntegerWireId
  site_id: IntegerWireId
  source_id: IntegerWireId
  generation_id: IntegerWireId
  device_id: IntegerWireId
  address_id: IntegerWireId
  role: 'PRIMARY' | 'BACKUP'
  received_at: string
  probe_sequence: IntegerWireId
  outcome: 'REPLY' | 'NO_REPLY'
  rtt_ms: number | null
  timeout_ms: number
}

export interface IntegerHeartbeatReadback extends IntegerHeartbeatBinding {
  readback: IntegerHeartbeatFact[]
  count: number
}

export interface IntegerHeartbeatFacts extends IntegerHeartbeatBinding {
  facts: IntegerHeartbeatFact[]
  count: number
}

export interface IntegerHeartbeatCurrentTarget {
  device_id: IntegerWireId
  address_id: IntegerWireId
  role: 'PRIMARY' | 'BACKUP'
  source_id: IntegerWireId
  generation_id: IntegerWireId
}

export interface IntegerHeartbeatCurrent extends IntegerHeartbeatCurrentTarget {
  status: 'UNKNOWN' | 'REPLY' | 'NO_REPLY'
  run_id?: IntegerWireId
  sequence?: IntegerWireId
  target?: string
  received_at?: string
  probe_sequence?: IntegerWireId
  rtt_ms?: number | null
  timeout_ms?: number
  receipt_sha256?: string
  fresh_for_ms?: number | null
}

export interface IntegerHeartbeatCurrentReadback extends Omit<IntegerHeartbeatBinding, 'run_id'> {
  current: IntegerHeartbeatCurrent[]
  count: number
}

export type IntegerHeartbeatHistoryItem = {
  sequence: IntegerWireId
  projection: 'FACT' | 'RAW_ONLY'
  fact: IntegerHeartbeatFact | null
}

const RAW_SHA256 = /^[0-9a-f]{64}$/
const DESKTOP_SESSION_HEADER = 'X-NetConsole-Session'

function canonicalHeartbeatHistoryId(value: unknown): string | null {
  if (typeof value === 'number') return Number.isSafeInteger(value) && value > 0 ? String(value) : null
  return typeof value === 'string' && validIntegerId(value) ? value : null
}

/** Fetches the Raw evidence for one explicitly selected, approved prior-run slot. */
export async function getIntegerHeartbeatHistoryRaw(
  scope: IntegerHeartbeatScope, priorLaunchId: string, runId: string, item: IntegerHeartbeatHistoryItem,
  signal?: AbortSignal,
): Promise<Uint8Array> {
  if (
    (item?.projection !== 'RAW_ONLY' && item?.projection !== 'FACT')
    || (item.projection === 'RAW_ONLY' ? item.fact !== null : (
      item.fact === null
      || canonicalHeartbeatHistoryId(item.fact.sequence) !== canonicalHeartbeatHistoryId(item.sequence)
      || canonicalHeartbeatHistoryId(item.fact.run_id) !== runId
      || canonicalHeartbeatHistoryId(item.fact.site_id) !== String(scope.siteId)
    ))
    || !integerHeartbeatIdText(item.sequence)
    || priorLaunchId.length !== 32 || !/^[0-9a-f]{32}$/.test(priorLaunchId) || priorLaunchId === scope.launchId
    || !validIntegerId(runId) || runId !== runId.trim()
  ) throw new Error('Heartbeat Raw 历史槽位范围无效')
  const params = new URLSearchParams({
    site_id: String(scope.siteId), launch_id: scope.launchId, prior_launch_id: priorLaunchId,
    run_id: runId, sequence: String(item.sequence),
  })
  const runtime = getRuntimeConfig()
  const response = await fetch(resolveApiUrl(`/api/v2/integer/heartbeat/history?${params}`), {
    signal, redirect: 'error',
    credentials: runtime.hostType === 'electron' ? 'include' : 'same-origin',
    headers: runtime.apiToken ? { [DESKTOP_SESSION_HEADER]: runtime.apiToken } : undefined,
  })
  if (!response.ok) throw new Error(`Heartbeat Raw 历史证据读取失败 (${response.status})`)
  const contentType = response.headers.get('content-type')?.split(';', 1)[0].trim().toLowerCase()
  const receiptSha256 = response.headers.get('x-netconsole-raw-receipt-sha256')
  const payloadSha256 = response.headers.get('x-netconsole-raw-payload-sha256')
  if (contentType !== 'application/octet-stream' || response.headers.get('cache-control') !== 'no-store'
    || !receiptSha256 || !RAW_SHA256.test(receiptSha256) || !payloadSha256 || !RAW_SHA256.test(payloadSha256)) {
    throw new Error('Heartbeat Raw 收据绑定或响应摘要无效，未显示证据。')
  }
  const payload = await response.arrayBuffer()
  if (payload.byteLength < 1 || payload.byteLength > 4 * 1024 * 1024) throw new Error('Heartbeat Raw 历史证据长度无效。')
  const digest = await crypto.subtle.digest('SHA-256', payload)
  const actual = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')
  if (actual !== payloadSha256) throw new Error('Heartbeat Raw SHA-256 校验不匹配，未显示证据。')
  return new Uint8Array(payload)
}

export interface IntegerHeartbeatHistoryPage extends IntegerHeartbeatBinding {
  prior_launch_id: string
  items: IntegerHeartbeatHistoryItem[]
  count: number
  has_more: boolean
  next_cursor: IntegerWireId | null
}

export interface IntegerHeartbeatHistoryScope {
  priorLaunchId: string
  runId: IntegerWireId
}

export interface IntegerHeartbeatHistoryScopeDiscovery {
  site_id?: IntegerWireId
  launch_id?: string
  prior_launch_id?: string
  run_id?: IntegerWireId
}

const STATES: ReadonlyArray<IntegerHeartbeatState> = [
  'READY', 'RUNNING', 'STOPPED', 'COMPLETED', 'FAILED', 'DRAIN_UNCONFIRMED',
]
const FACT_FIELDS = new Set<keyof IntegerHeartbeatFact>([
  'run_id', 'sequence', 'site_id', 'source_id', 'generation_id', 'device_id', 'address_id',
  'role', 'received_at', 'probe_sequence', 'outcome', 'rtt_ms', 'timeout_ms',
])

export function integerHeartbeatIdText(value: unknown): string | null {
  const text = integerQuickPingIdText(value)
  return text !== null && text === text.trim() ? text : null
}

function heartbeatPath(
  scope: IntegerHeartbeatScope,
  endpoint: 'status' | 'start' | 'stop' | 'readback' | 'facts' | 'current' | 'history' | 'history-scope',
): string {
  const siteId = String(scope.siteId)
  if (
    (typeof scope.siteId === 'number' && !Number.isSafeInteger(scope.siteId))
    || !validIntegerId(siteId) || siteId !== siteId.trim()
    || scope.launchId.length !== 32 || !/^[0-9a-f]{32}$/.test(scope.launchId)
  ) throw new Error('Heartbeat 当前局点或 Launch ID 无效')
  const path = endpoint === 'history-scope' ? 'history/scope' : endpoint
  return `/api/v2/integer/heartbeat/${path}?${new URLSearchParams({ site_id: siteId, launch_id: scope.launchId })}`
}

function assertBinding(scope: IntegerHeartbeatScope, response: Omit<IntegerHeartbeatBinding, "run_id"> & { run_id: IntegerWireId | null }, allowIdle = false): void {
  if (
    !response || response.model !== 'netconsole-v2-integer' || response.schema_version !== 1
    || integerHeartbeatIdText(response.site_id) !== String(scope.siteId) || response.launch_id !== scope.launchId
    || (!allowIdle && integerHeartbeatIdText(response.run_id) === null)
  ) throw new Error('Host 返回的 Heartbeat 范围不匹配')
}

function assertFactRows(response: IntegerHeartbeatBinding, rows: IntegerHeartbeatFact[], count: number): void {
  const identities = new Set<string>()
  if (!Array.isArray(rows) || rows.length > 32 || count !== rows.length || rows.some(row => {
    if (!row || Object.keys(row).length !== FACT_FIELDS.size
      || Object.keys(row).some(key => !FACT_FIELDS.has(key as keyof IntegerHeartbeatFact))) return true
    const sequence = integerHeartbeatIdText(row.sequence)
    if (sequence === null || identities.has(sequence)) return true
    identities.add(sequence)
    return integerHeartbeatIdText(row.run_id) !== integerHeartbeatIdText(response.run_id)
      || integerHeartbeatIdText(row.site_id) !== integerHeartbeatIdText(response.site_id)
      || [row.source_id, row.generation_id, row.device_id, row.address_id].some(id => integerHeartbeatIdText(id) === null)
      || (row.probe_sequence !== 0 && integerHeartbeatIdText(row.probe_sequence) === null)
      || (row.role !== 'PRIMARY' && row.role !== 'BACKUP')
      || typeof row.received_at !== 'string' || !row.received_at || row.received_at.length > 40
      || !Number.isInteger(row.timeout_ms) || row.timeout_ms < 1 || row.timeout_ms > 60_000
      || (row.outcome === 'REPLY'
        ? typeof row.rtt_ms !== 'number' || !Number.isFinite(row.rtt_ms) || row.rtt_ms < 0 || row.rtt_ms > 60_000
        : row.outcome !== 'NO_REPLY' || row.rtt_ms !== null)
  })) throw new Error('Host 返回的 Heartbeat Facts 不匹配或格式无效')
}

async function requestStatus(
  scope: IntegerHeartbeatScope, endpoint: 'status' | 'start' | 'stop', signal?: AbortSignal, selection?: {deviceId: string; addressId: string},
): Promise<IntegerHeartbeatStatus> {
  // Renderer selections are canonical decimal text, regardless of whether a
  // compact returned wire ID was numeric or a large ID was a string.
  const selectedId = (id: unknown): id is string => typeof id === 'string' && id === id.trim() && validIntegerId(id)
  if (selection && (!selectedId(selection.deviceId) || !selectedId(selection.addressId) || endpoint !== 'start'))
    throw new Error('请选择有效的设备及管理地址')
  const result = await apiRequest<IntegerHeartbeatStatus>(heartbeatPath(scope, endpoint), {
    ...(endpoint === 'status' ? {} : { method: 'POST' }),
    ...(selection ? { body: JSON.stringify({device_id: selection.deviceId, address_id: selection.addressId}) } : {}),
    signal, coalesce: false,
  })
  assertBinding(scope, result, result?.runtime_selection_required === true && result.state === 'READY' && result.run_id === null)
  if (!STATES.includes(result.state) || typeof result.drained !== 'boolean'
    || typeof result.drain_unconfirmed !== 'boolean' || (result.drained && result.drain_unconfirmed)
    || result.runtime_selection_required === true && (
      typeof result.runtime_admission !== 'boolean' || (result.run_id !== null && (!result.target
        || [result.target.device_id, result.target.address_id, result.target.source_id, result.target.generation_id]
          .some(id => integerHeartbeatIdText(id) === null)
        || !['PRIMARY','BACKUP'].includes(result.target.role) || !result.target.address)))
  ) throw new Error('Host 返回的 Heartbeat 状态无效')
  return result
}

export function getIntegerHeartbeatStatus(scope: IntegerHeartbeatScope, signal?: AbortSignal): Promise<IntegerHeartbeatStatus> {
  return requestStatus(scope, 'status', signal)
}

export function startIntegerHeartbeat(scope: IntegerHeartbeatScope, signal?: AbortSignal, selection?: {deviceId:string; addressId:string}): Promise<IntegerHeartbeatStatus> {
  return requestStatus(scope, 'start', signal, selection)
}

export function stopIntegerHeartbeat(scope: IntegerHeartbeatScope, signal?: AbortSignal): Promise<IntegerHeartbeatStatus> {
  return requestStatus(scope, 'stop', signal)
}

export async function getIntegerHeartbeatReadback(
  scope: IntegerHeartbeatScope, signal?: AbortSignal,
): Promise<IntegerHeartbeatReadback> {
  const response = await apiRequest<IntegerHeartbeatReadback>(heartbeatPath(scope, 'readback'), { signal, coalesce: false })
  assertBinding(scope, response)
  assertFactRows(response, response.readback, response.count)
  return response
}

export async function getIntegerHeartbeatFacts(
  scope: IntegerHeartbeatScope, signal?: AbortSignal,
): Promise<IntegerHeartbeatFacts> {
  const response = await apiRequest<IntegerHeartbeatFacts>(heartbeatPath(scope, 'facts'), { signal, coalesce: false })
  assertBinding(scope, response)
  assertFactRows(response, response.facts, response.count)
  return response
}

export async function getIntegerHeartbeatCurrent(
  scope: IntegerHeartbeatScope, targets: IntegerHeartbeatCurrentTarget[], signal?: AbortSignal,
): Promise<IntegerHeartbeatCurrentReadback> {
  if (!Array.isArray(targets) || targets.length < 1 || targets.length > 256 || targets.some(target =>
    !target || [target.device_id, target.address_id, target.source_id, target.generation_id]
      .some(id => integerHeartbeatIdText(id) === null)
    || (target.role !== 'PRIMARY' && target.role !== 'BACKUP')
  )) throw new Error('Heartbeat Current target selection is invalid')
  const wireTargets = targets.map(target => ({
    device_id: integerHeartbeatIdText(target.device_id), address_id: integerHeartbeatIdText(target.address_id),
    source_id: integerHeartbeatIdText(target.source_id), generation_id: integerHeartbeatIdText(target.generation_id), role: target.role,
  }))
  const response = await apiRequest<IntegerHeartbeatCurrentReadback>(heartbeatPath(scope, 'current'), {
    method: 'POST', body: JSON.stringify({ targets: wireTargets }), signal, coalesce: false,
  })
  assertBinding(scope, { ...response, run_id: null }, true)
  if (!Array.isArray(response.current) || response.current.length !== targets.length || response.count !== targets.length) {
    throw new Error('Host returned an invalid Heartbeat Current selection')
  }
  const keyFor = (target: IntegerHeartbeatCurrentTarget) =>
    [target.device_id, target.address_id, target.role, target.source_id, target.generation_id]
      .map(value => value === 'PRIMARY' || value === 'BACKUP' ? value : integerHeartbeatIdText(value))
      .join(':')
  const expected = new Set(targets.map(keyFor))
  const seen = new Set<string>()
  const currentFields = new Set([
    'device_id', 'address_id', 'role', 'source_id', 'generation_id', 'status', 'run_id', 'sequence',
    'target', 'received_at', 'probe_sequence', 'rtt_ms', 'timeout_ms', 'receipt_sha256', 'fresh_for_ms',
  ])
  for (const row of response.current) {
    if (!row || typeof row !== 'object') throw new Error('Host returned an invalid Heartbeat Current row')
    const key = keyFor(row)
    if (Object.keys(row).some(field => !currentFields.has(field))
      || !expected.has(key) || seen.has(key) || !['UNKNOWN', 'REPLY', 'NO_REPLY'].includes(row.status)) {
      throw new Error('Host returned a Heartbeat Current target outside the exact selection')
    }
    seen.add(key)
    if (row.status === 'UNKNOWN') {
      if (Object.keys(row).length !== 6) throw new Error('Host returned an invalid unknown Heartbeat Current row')
    } else if (!integerHeartbeatIdText(row.run_id) || !integerHeartbeatIdText(row.sequence)
      || typeof row.target !== 'string' || !row.target || typeof row.received_at !== 'string' || !Number.isFinite(Date.parse(row.received_at))
      || integerHeartbeatIdText(row.probe_sequence) === null && row.probe_sequence !== 0
      || !Number.isInteger(row.timeout_ms) || row.timeout_ms! < 1 || row.timeout_ms! > 60_000
      || (row.fresh_for_ms !== null && (!Number.isInteger(row.fresh_for_ms) || row.fresh_for_ms! < 0 || row.fresh_for_ms! > 0x7fffffff))
      || (row.status === 'REPLY'
        ? typeof row.rtt_ms !== 'number' || !Number.isFinite(row.rtt_ms) || row.rtt_ms < 0
        : row.rtt_ms !== null)
      || typeof row.receipt_sha256 !== 'string' || !RAW_SHA256.test(row.receipt_sha256)) {
      throw new Error('Host returned an invalid Heartbeat Current fact')
    }
  }
  return response
}

export function getIntegerHeartbeatHistoryScope(
  scope: IntegerHeartbeatScope, signal?: AbortSignal,
): Promise<IntegerHeartbeatHistoryScopeDiscovery> {
  return apiRequest<unknown>(heartbeatPath(scope, 'history-scope'), {
    signal, coalesce: false,
  }).then(result => {
    if (!result || typeof result !== 'object' || Array.isArray(result)) {
      throw new Error('Host 返回的 Heartbeat 历史范围无效')
    }
    if (Object.keys(result).length === 0) return {}
    const discovery = result as IntegerHeartbeatHistoryScopeDiscovery
    if (integerHeartbeatIdText(discovery.site_id) !== String(scope.siteId) || discovery.launch_id !== scope.launchId) {
      throw new Error('Host 返回的 Heartbeat 历史范围与当前工作区不匹配')
    }
    if (discovery.prior_launch_id === undefined && discovery.run_id === undefined) return discovery
    if (typeof discovery.prior_launch_id !== 'string'
      || !/^[0-9a-f]{32}$/.test(discovery.prior_launch_id) || discovery.prior_launch_id === scope.launchId
      || integerHeartbeatIdText(discovery.run_id) === null) {
      throw new Error('Host 返回的 Heartbeat 历史授权范围无效')
    }
    return discovery
  })
}

export async function getIntegerHeartbeatHistory(
  scope: IntegerHeartbeatScope, priorLaunchId: string, runId: string,
  options: { afterSequence?: IntegerWireId; limit?: number; signal?: AbortSignal } = {},
): Promise<IntegerHeartbeatHistoryPage> {
  const { afterSequence, limit = 16, signal } = options
  const after = afterSequence === undefined ? null : integerHeartbeatIdText(afterSequence)
  if (
    priorLaunchId.length !== 32 || !/^[0-9a-f]{32}$/.test(priorLaunchId) || priorLaunchId === scope.launchId
    || !validIntegerId(runId) || runId !== runId.trim() || (afterSequence !== undefined && after === null)
    || !Number.isInteger(limit) || limit < 1 || limit > 32
  ) throw new Error('Heartbeat 历史范围或游标无效')
  const params = new URLSearchParams({ prior_launch_id: priorLaunchId, run_id: runId, limit: String(limit) })
  if (after !== null) params.set('after_sequence', after)
  const response = await apiRequest<IntegerHeartbeatHistoryPage>(`${heartbeatPath(scope, 'history')}&${params}`, {
    signal, coalesce: false,
  })
  assertBinding(scope, response)
  if (
    response.prior_launch_id !== priorLaunchId || integerHeartbeatIdText(response.run_id) !== runId
    || !Array.isArray(response.items) || response.items.length > limit || response.count !== response.items.length
    || typeof response.has_more !== 'boolean'
  ) throw new Error('Host 返回的 Heartbeat 历史范围不匹配')
  let last = BigInt(after ?? '0')
  const facts: IntegerHeartbeatFact[] = []
  for (const item of response.items) {
    const sequence = integerHeartbeatIdText(item?.sequence)
    if (
      !item || Object.keys(item).length !== 3 || sequence === null || BigInt(sequence) <= last
      || (item.projection === 'RAW_ONLY' ? item.fact !== null : (
        item.projection !== 'FACT' || !item.fact || integerHeartbeatIdText(item.fact.sequence) !== sequence
      ))
    ) throw new Error('Host 返回的 Heartbeat 历史槽位无效')
    last = BigInt(sequence)
    if (item.fact !== null) facts.push(item.fact)
  }
  if (response.has_more
    ? response.items.length !== limit || integerHeartbeatIdText(response.next_cursor) !== String(last)
    : response.next_cursor !== null
  ) throw new Error('Host 返回的 Heartbeat 历史游标不匹配')
  assertFactRows(response, facts, facts.length)
  return response
}
