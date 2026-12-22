import { apiRequest } from './client'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'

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

export interface IntegerHeartbeatStatus extends IntegerHeartbeatBinding {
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

function heartbeatPath(scope: IntegerHeartbeatScope, endpoint: 'status' | 'start' | 'stop' | 'readback' | 'facts'): string {
  const siteId = String(scope.siteId)
  if (
    (typeof scope.siteId === 'number' && !Number.isSafeInteger(scope.siteId))
    || !validIntegerId(siteId) || siteId !== siteId.trim()
    || scope.launchId.length !== 32 || !/^[0-9a-f]{32}$/.test(scope.launchId)
  ) throw new Error('Heartbeat 当前局点或 Launch ID 无效')
  return `/api/v2/integer/heartbeat/${endpoint}?${new URLSearchParams({ site_id: siteId, launch_id: scope.launchId })}`
}

function assertBinding(scope: IntegerHeartbeatScope, response: IntegerHeartbeatBinding): void {
  if (
    !response || response.model !== 'netconsole-v2-integer' || response.schema_version !== 1
    || integerHeartbeatIdText(response.site_id) !== String(scope.siteId) || response.launch_id !== scope.launchId
    || integerHeartbeatIdText(response.run_id) === null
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
  scope: IntegerHeartbeatScope, endpoint: 'status' | 'start' | 'stop', signal?: AbortSignal,
): Promise<IntegerHeartbeatStatus> {
  const result = await apiRequest<IntegerHeartbeatStatus>(heartbeatPath(scope, endpoint), {
    ...(endpoint === 'status' ? {} : { method: 'POST' }), signal, coalesce: false,
  })
  assertBinding(scope, result)
  if (!STATES.includes(result.state) || typeof result.drained !== 'boolean'
    || typeof result.drain_unconfirmed !== 'boolean' || (result.drained && result.drain_unconfirmed)
  ) throw new Error('Host 返回的 Heartbeat 状态无效')
  return result
}

export function getIntegerHeartbeatStatus(scope: IntegerHeartbeatScope, signal?: AbortSignal): Promise<IntegerHeartbeatStatus> {
  return requestStatus(scope, 'status', signal)
}

export function startIntegerHeartbeat(scope: IntegerHeartbeatScope, signal?: AbortSignal): Promise<IntegerHeartbeatStatus> {
  return requestStatus(scope, 'start', signal)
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
