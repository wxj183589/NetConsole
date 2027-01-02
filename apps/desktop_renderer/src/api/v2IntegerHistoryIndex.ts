import { apiRequest } from './client'
import { getVerifiedRawEvidence } from './v2CollectionHistory'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'

export type HistoryKind = 'QUICK_PING' | 'HEARTBEAT'
export type HistoryRole = 'PRIMARY' | 'BACKUP'
export interface HistorySelection {
  siteId: string
  launchId: string
  kind: HistoryKind
  deviceId: string
  addressId: string
  role: HistoryRole
  from: string
  before: string
  collectionId?: string
}
export interface HistoryCursor {
  received_utc: string
  collection_id: IntegerWireId
  sequence: IntegerWireId
}
export interface VehicleHistoryLocation {
  status: 'MATCHED' | 'UNLOCATED'
  vehicle_id: IntegerWireId | null
  fleet_code: string | null
}
export interface HistoryIndexItem {
  session_id: IntegerWireId | null
  run_id: IntegerWireId | null
  sequence: IntegerWireId
  task_id: IntegerWireId | null
  capture_launch_id: string | null
  source_id: IntegerWireId
  generation_id: IntegerWireId
  device_id: IntegerWireId
  address_id: IntegerWireId
  role: HistoryRole
  received_at: string
  received_utc: string
  vehicle_location: VehicleHistoryLocation
}
export interface HistoryIndexPage {
  site_id: IntegerWireId
  launch_id: string
  kind: HistoryKind
  device_id: IntegerWireId
  address_id: IntegerWireId
  role: HistoryRole
  received_from: string
  received_before: string
  collection_id: IntegerWireId | null
  evidence: 'COMMITTED_FACT_METADATA_ONLY'
  coverage: 'RAW_ONLY_OR_MISSING_NOT_ENUMERATED'
  items: HistoryIndexItem[]
  has_more: boolean
  next_cursor: HistoryCursor | null
}
/** Exact native site and launch wire identity, never infer a replacement scope. */
export function historyScopeMatches(value: { site_id: IntegerWireId; launch_id: string }, expected: Pick<HistorySelection, 'siteId' | 'launchId'>): boolean {
  return integerQuickPingIdText(value.site_id) === expected.siteId && value.launch_id === expected.launchId
}
const launchPattern = /^[0-9a-f]{32}$/
function canonicalUtc(value: unknown): value is string {
  return typeof value === 'string' && !value.startsWith('0000-') && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(value)
    && Number.isFinite(Date.parse(value)) && new Date(value).toISOString() === value
}
/** Match the native History contract exactly: valid calendar date, explicit
 * offset, at most millisecond resolution, and no normalization of invalid
 * local calendar text or truncation of extra precision by Date.parse. */
export function historyReceiptUtc(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined
  const match = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,3}))?(Z|[+-]\d{2}:\d{2})$/.exec(value)
  if (!match || match[3] === '-00:00') return undefined
  const local = `${match[1]}.${(match[2] ?? '').padEnd(3, '0')}Z`
  if (!canonicalUtc(local)) return undefined
  const zone = match[3]!
  let offsetMinutes = 0
  if (zone !== 'Z') {
    const hours = Number(zone.slice(1, 3)), minutes = Number(zone.slice(4, 6))
    if (hours > 23 || minutes > 59) return undefined
    offsetMinutes = (zone[0] === '+' ? 1 : -1) * (hours * 60 + minutes)
  }
  const utc = new Date(Date.parse(local) - offsetMinutes * 60_000).toISOString()
  return canonicalUtc(utc) ? utc : undefined
}
export function exactHistoryReceiptTime(value: unknown, utc: unknown): boolean {
  return canonicalUtc(utc) && historyReceiptUtc(value) === utc
}
/** Existing independently approved scope only; never creates approval. */
export async function getIntegerHistoryIndexScope(binding: Pick<HistorySelection, 'siteId' | 'launchId'>, signal?: AbortSignal): Promise<HistorySelection | undefined> {
  if (!validIntegerId(binding.siteId) || !launchPattern.test(binding.launchId)) throw new Error('历史查询局点无效')
  const query = new URLSearchParams({ site_id: binding.siteId, requested_launch_id: binding.launchId })
  signal?.throwIfAborted()
  const result = await apiRequest<Record<string, unknown>>(`/api/v2/integer/history-index/scope?${query}`, { signal, coalesce: false })
  signal?.throwIfAborted()
  if (result && !Array.isArray(result) && typeof result === 'object' && Object.keys(result).length === 0) return undefined
  const deviceId = integerQuickPingIdText(result?.device_id), addressId = integerQuickPingIdText(result?.address_id)
  const { kind, role, received_from: from, received_before: before } = result || {}
  if (!result || integerQuickPingIdText(result.site_id) !== binding.siteId || result.launch_id !== binding.launchId
    || !deviceId || !addressId || (kind !== 'QUICK_PING' && kind !== 'HEARTBEAT') || (role !== 'PRIMARY' && role !== 'BACKUP')
    || !canonicalUtc(from) || !canonicalUtc(before) || Date.parse(before) <= Date.parse(from)
    || Date.parse(before) - Date.parse(from) > 31 * 86_400_000) throw new Error('已登记历史范围无效')
  return { ...binding, kind, deviceId, addressId, role, from, before }
}

function sequenceText(value: unknown, kind: HistoryKind): string | null {
  return kind === 'QUICK_PING' ? (value === 0 || value === 1 || value === 2 ? String(value) : null) : integerQuickPingIdText(value)
}
function checkedCursor(cursor: HistoryCursor, selection: HistorySelection): [string, bigint, bigint] {
  const id = integerQuickPingIdText(cursor?.collection_id)
  const sequence = sequenceText(cursor?.sequence, selection.kind)
  if (!canonicalUtc(cursor?.received_utc) || cursor.received_utc < selection.from || cursor.received_utc >= selection.before || !id || sequence === null
    || (selection.collectionId !== undefined && id !== selection.collectionId)) {
    throw new Error('历史查询游标或范围无效')
  }
  return [cursor.received_utc, BigInt(id), BigInt(sequence)]
}
function compare(a: [string, bigint, bigint], b: [string, bigint, bigint]): number {
  return a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : a[2] < b[2] ? -1 : a[2] > b[2] ? 1 : 0
}
export function historyItemCursor(item: HistoryIndexItem, kind: HistoryKind): HistoryCursor {
  const collection = kind === 'QUICK_PING' ? item.session_id : item.run_id
  if (collection === null) throw new Error('历史记录缺少所属采集')
  return { received_utc: item.received_utc, collection_id: collection, sequence: item.sequence }
}

export async function getIntegerHistoryIndex(selection: HistorySelection, options: { after?: HistoryCursor; limit?: number; signal?: AbortSignal } = {}): Promise<HistoryIndexPage> {
  const { after, limit = 32, signal } = options
  if (![selection.siteId, selection.deviceId, selection.addressId].every(validIntegerId) || !launchPattern.test(selection.launchId)
    || (selection.kind !== 'QUICK_PING' && selection.kind !== 'HEARTBEAT') || (selection.role !== 'PRIMARY' && selection.role !== 'BACKUP')
    || !canonicalUtc(selection.from) || !canonicalUtc(selection.before) || Date.parse(selection.before) <= Date.parse(selection.from)
    || Date.parse(selection.before) - Date.parse(selection.from) > 31 * 86_400_000 || !Number.isInteger(limit) || limit < 1 || limit > 100) {
    throw new Error('历史查询范围无效')
  }
  const params = new URLSearchParams({ site_id: selection.siteId, requested_launch_id: selection.launchId, kind: selection.kind,
    device_id: selection.deviceId, address_id: selection.addressId, role: selection.role, received_from: selection.from, received_before: selection.before, limit: String(limit) })
  if (selection.collectionId !== undefined) {
    if (!validIntegerId(selection.collectionId)) throw new Error('历史运行或会话筛选无效')
    params.set('collection_id', selection.collectionId)
  }
  let previous = after ? checkedCursor(after, selection) : undefined
  if (after) {
    params.set('after_received_utc', after.received_utc)
    params.set('after_collection_id', String(after.collection_id))
    params.set('after_sequence', String(after.sequence))
  }
  signal?.throwIfAborted()
  const page = await apiRequest<HistoryIndexPage>(`/api/v2/integer/history-index?${params}`, { signal, coalesce: false })
  signal?.throwIfAborted()
  if (!page || integerQuickPingIdText(page.site_id) !== selection.siteId || page.launch_id !== selection.launchId
    || page.kind !== selection.kind || integerQuickPingIdText(page.device_id) !== selection.deviceId || integerQuickPingIdText(page.address_id) !== selection.addressId
    || page.role !== selection.role || page.received_from !== selection.from || page.received_before !== selection.before
    || (selection.collectionId === undefined ? page.collection_id !== null : integerQuickPingIdText(page.collection_id) !== selection.collectionId)
    || page.evidence !== 'COMMITTED_FACT_METADATA_ONLY' || page.coverage !== 'RAW_ONLY_OR_MISSING_NOT_ENUMERATED'
    || !Array.isArray(page.items) || page.items.length > limit || typeof page.has_more !== 'boolean') throw new Error('历史响应与所选范围不匹配')
  for (const item of page.items) {
    if (!item || integerQuickPingIdText(item.device_id) !== selection.deviceId || integerQuickPingIdText(item.address_id) !== selection.addressId
      || item.role !== selection.role || !integerQuickPingIdText(item.source_id) || !integerQuickPingIdText(item.generation_id)
      || !item.vehicle_location || (item.vehicle_location.status === 'MATCHED'
        ? !integerQuickPingIdText(item.vehicle_location.vehicle_id) || typeof item.vehicle_location.fleet_code !== 'string' || !item.vehicle_location.fleet_code.trim()
        : item.vehicle_location.status !== 'UNLOCATED' || item.vehicle_location.vehicle_id !== null || item.vehicle_location.fleet_code !== null)
      || (selection.kind === 'QUICK_PING' ? item.run_id !== null || !integerQuickPingIdText(item.task_id) || typeof item.capture_launch_id !== 'string' || !launchPattern.test(item.capture_launch_id) : item.session_id !== null || item.task_id !== null || item.capture_launch_id !== null)
      || !exactHistoryReceiptTime(item.received_at, item.received_utc)) throw new Error('历史记录身份或时间无效')
    const current = checkedCursor(historyItemCursor(item, selection.kind), selection)
    if (previous && compare(previous, current) >= 0) throw new Error('历史记录顺序无效')
    previous = current
  }
  if (page.has_more ? page.items.length !== limit || !page.next_cursor || !previous || compare(previous, checkedCursor(page.next_cursor, selection)) !== 0 : page.next_cursor !== null) {
    throw new Error('历史响应分页无效')
  }
  return page
}

export interface CopyHeartbeatFact {
  received_at: string
  probe_sequence: IntegerWireId
  outcome: 'REPLY' | 'NO_REPLY'
  rtt_ms: number | null
  timeout_ms: number
  observed_target: string
  origin_run_id?: IntegerWireId
  origin_slot_sequence?: IntegerWireId
  machine_return?: true
  raw_receipt_sha256?: string
}
interface CopyHeartbeatFactResponse {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  run_id: IntegerWireId
  sequence: IntegerWireId
  source_id: IntegerWireId
  generation_id: IntegerWireId
  device_id: IntegerWireId
  address_id: IntegerWireId
  role: HistoryRole
  received_utc: string
  evidence: 'MANIFEST_BOUND_COMMITTED_FACTS' | 'ENROLLED_TASKS_RAW_FACTS_RECONCILED' | 'ENROLLED_MACHINE_RETURN_RAW_FACTS_RECONCILED'
  fact: CopyHeartbeatFact
  raw_receipt_sha256?: string
}
const heartbeatFactKeys = ['received_at', 'probe_sequence', 'outcome', 'rtt_ms', 'timeout_ms', 'observed_target'] as const
const heartbeatFactPath = '/api/v2/integer/history-index/heartbeat-fact'
const heartbeatRawMaxBytes = 64 * 1024

/** This reader is only for a separately opened immutable, verified stopped-copy scope. */
export function getCopyHeartbeatFact(selection: HistorySelection, row: HistoryIndexItem, signal?: AbortSignal): Promise<CopyHeartbeatFact> {
  return getVerifiedHeartbeatFact(selection, row, 'MANIFEST_BOUND_COMMITTED_FACTS', signal)
}

export function getEnrolledHeartbeatFact(selection: HistorySelection, row: HistoryIndexItem, signal?: AbortSignal): Promise<CopyHeartbeatFact> {
  return getVerifiedHeartbeatFact(selection, row, 'ENROLLED_TASKS_RAW_FACTS_RECONCILED', signal)
}

export async function getEnrolledHeartbeatRawEvidence(
  selection: HistorySelection, row: HistoryIndexItem, receiptDigest: string, signal?: AbortSignal,
): Promise<Uint8Array> {
  const { params } = heartbeatFactQuery(selection, row)
  params.set('receipt_sha256', receiptDigest)
  return getVerifiedRawEvidence(`${heartbeatFactPath}/raw?${params}`, receiptDigest, signal, heartbeatRawMaxBytes)
}

function heartbeatFactQuery(selection: HistorySelection, row: HistoryIndexItem) {
  const ids = { run_id: integerQuickPingIdText(row.run_id), sequence: integerQuickPingIdText(row.sequence),
    source_id: integerQuickPingIdText(row.source_id), generation_id: integerQuickPingIdText(row.generation_id),
    device_id: integerQuickPingIdText(row.device_id), address_id: integerQuickPingIdText(row.address_id) }
  if (selection.kind !== 'HEARTBEAT' || !validIntegerId(selection.siteId) || !launchPattern.test(selection.launchId) || Object.values(ids).some(id => id === null)
    || ids.device_id !== selection.deviceId || ids.address_id !== selection.addressId || row.role !== selection.role || row.capture_launch_id !== null
    || (selection.collectionId !== undefined && ids.run_id !== selection.collectionId)
    || row.session_id !== null || row.task_id !== null || !exactHistoryReceiptTime(row.received_at, row.received_utc) || row.received_utc < selection.from || row.received_utc >= selection.before) throw new Error('副本 Heartbeat 历史范围无效')
  const params = new URLSearchParams({ site_id: selection.siteId, requested_launch_id: selection.launchId,
    ...(ids as Record<string, string>), role: row.role, received_utc: row.received_utc })
  return { ids, params }
}

async function getVerifiedHeartbeatFact(selection: HistorySelection, row: HistoryIndexItem, evidence: CopyHeartbeatFactResponse['evidence'], signal?: AbortSignal): Promise<CopyHeartbeatFact> {
  const { ids, params } = heartbeatFactQuery(selection, row)
  signal?.throwIfAborted()
  const result = await apiRequest<CopyHeartbeatFactResponse>(`${heartbeatFactPath}?${params}`, { signal, coalesce: false })
  signal?.throwIfAborted()
  const fact = result?.fact
  const imported = evidence === 'ENROLLED_TASKS_RAW_FACTS_RECONCILED' && result?.evidence === 'ENROLLED_MACHINE_RETURN_RAW_FACTS_RECONCILED'
  if (!fact || typeof fact !== 'object' || Array.isArray(fact)) throw new Error('副本 Heartbeat 事实身份或证据无效')
  const hasOrigin = Object.hasOwn(fact, 'origin_run_id') || Object.hasOwn(fact, 'origin_slot_sequence')
  if (!heartbeatFactKeys.every(key => Object.hasOwn(fact, key))
    || Object.keys(fact).length !== heartbeatFactKeys.length + (hasOrigin ? 2 : 0)
    || (hasOrigin && (!imported || !Object.hasOwn(fact, 'origin_run_id') || !Object.hasOwn(fact, 'origin_slot_sequence')
      || !integerQuickPingIdText(fact.origin_run_id) || !integerQuickPingIdText(fact.origin_slot_sequence)))) {
    throw new Error('副本 Heartbeat 事实身份或证据无效')
  }
  if (!result || result.model !== 'netconsole-v2-integer' || result.schema_version !== 1 || (result.evidence !== evidence && !imported)
    || integerQuickPingIdText(result.site_id) !== selection.siteId || result.launch_id !== selection.launchId
    || Object.entries(ids).some(([key, value]) => integerQuickPingIdText(result[key as keyof typeof ids]) !== value)
    || result.role !== row.role || result.received_utc !== row.received_utc
    || fact.received_at !== row.received_at || !exactHistoryReceiptTime(fact.received_at, row.received_utc)
    || (fact.probe_sequence !== 0 && !integerQuickPingIdText(fact.probe_sequence))
    || !Number.isInteger(fact.timeout_ms) || fact.timeout_ms < 1 || fact.timeout_ms > 60_000
    || typeof fact.observed_target !== 'string' || !fact.observed_target.length || fact.observed_target.length > 64 || /\s|[\x00-\x1f]/.test(fact.observed_target)
    || (fact.outcome === 'REPLY' ? typeof fact.rtt_ms !== 'number' || !Number.isFinite(fact.rtt_ms) || fact.rtt_ms < 0 || fact.rtt_ms > 60_000 : fact.outcome !== 'NO_REPLY' || fact.rtt_ms !== null)) throw new Error('副本 Heartbeat 事实身份或证据无效')
  const receipt = result.raw_receipt_sha256
  if (receipt !== undefined) {
    if (result.evidence !== 'ENROLLED_TASKS_RAW_FACTS_RECONCILED' || typeof receipt !== 'string' || !/^[a-f0-9]{64}$/.test(receipt)) {
      throw new Error('Heartbeat 原始报文回执无效')
    }
    return { ...fact, raw_receipt_sha256: receipt }
  }
  return imported ? { ...fact, machine_return: true } : fact
}
