import { apiRequest } from './client'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'

export interface AcFitApHistoryEventTarget {
  siteId: IntegerWireId
  launchId: string
  acId: IntegerWireId
  addressId: IntegerWireId
}

export interface AcFitApHistoryEvent {
  event_kind: 'AP_ONLINE' | 'AP_OFFLINE'
  ac_id: IntegerWireId
  address_id: IntegerWireId
  source_id: IntegerWireId
  generation_id: IntegerWireId
  role?: 'PRIMARY' | 'BACKUP'
  address?: string
  apid: IntegerWireId
  fit_ap_id?: IntegerWireId
  fit_ap_assignment_period?: IntegerWireId
  ap_mac: string | null
  ap_name: string | null
  previous_state: 'online' | 'offline'
  state: 'online' | 'offline'
  previous_observed_at_ns?: string
  observed_at_ns: string
  previous_task_id: IntegerWireId
  task_id: IntegerWireId
  previous_session_id?: IntegerWireId
  session_id?: IntegerWireId
  previous_raw_sha256: string
  raw_sha256: string
  previous_raw_receipt_sha256: string
  raw_receipt_sha256: string
}

export type AcFitApHistoryRawPair = Pick<AcFitApHistoryEvent,
  'previous_task_id' | 'task_id' | 'previous_session_id' | 'session_id'
  | 'previous_raw_sha256' | 'raw_sha256' | 'previous_raw_receipt_sha256' | 'raw_receipt_sha256'>

export interface AcFitApCapwapEstablishmentUpdate extends Required<AcFitApHistoryRawPair> {
  ac_id: IntegerWireId
  address_id: IntegerWireId
  source_id: IntegerWireId
  generation_id: IntegerWireId
  role: 'PRIMARY' | 'BACKUP'
  address: string
  apid: IntegerWireId
  fit_ap_id?: IntegerWireId
  fit_ap_assignment_period?: IntegerWireId
  ap_mac: string
  ap_name: string
  device_time_source: 'AC_CONNECTION_RECORD'
  observed_at_source: 'AC_RESOURCE_CAPTURE'
  previous_device_time: string
  device_time: string
  previous_observed_at_ns: string
  observed_at_ns: string
}

export interface AcFitApHistoryEventPage {
  model: 'netconsole-v2-ac-fit-ap-history-events'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  ac_id: IntegerWireId
  address_id: IntegerWireId
  from_ns: string
  before_ns: string
  coverage: 'COMMITTED_COMPLETE_AC_RESOURCE_FACTS_WITH_RAW_RECEIPTS'
  projection: 'EXPLICIT_APID_STATE_CHANGES_ONLY_ABSENCE_IS_NOT_OFFLINE'
  scanned_snapshots: number
  events: AcFitApHistoryEvent[]
  capwap_establishment_updates?: AcFitApCapwapEstablishmentUpdate[]
  unresolved: { task_id: IntegerWireId; apid?: IntegerWireId; reason: string; row_number?: number }[]
  has_more: boolean
  next_cursor: { observed_at_ns: string; task_id: IntegerWireId } | null
}

const path = '/api/v2/integer/catalog/ac-fit-ap-resources/history-events'
const id = (value: unknown): boolean => integerQuickPingIdText(value) !== null
const period = (value: unknown): boolean => value === '0' || id(value)
const digest = (value: unknown): boolean => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value)
const physicalMac = (value: unknown): value is string => typeof value === 'string'
  && /^[a-f0-9]{12}$/.test(value) && value !== '000000000000'
  && (Number.parseInt(value.slice(0, 2), 16) & 1) === 0
const observationNs = /^(0|[1-9][0-9]{0,18})$/
const deviceClock = /^(\d{2}-\d{2})\s+((?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d)$/

function ns(value: number | string): string {
  if (typeof value === 'number') {
    if (!Number.isSafeInteger(value) || value < 0) throw new Error('AC FIT-AP 历史时间范围无效')
    return String(BigInt(value) * 1_000_000n)
  }
  if (!/^(0|[1-9][0-9]{0,18})$/.test(value) || BigInt(value) > 9223372036854775807n) {
    throw new Error('AC FIT-AP 历史时间范围无效')
  }
  return value
}

function validEvent(event: AcFitApHistoryEvent, target: AcFitApHistoryEventTarget, from: bigint, before: bigint): boolean {
  return !!event && ['AP_ONLINE', 'AP_OFFLINE'].includes(event.event_kind)
    && integerQuickPingIdText(event.ac_id) === String(target.acId)
    && integerQuickPingIdText(event.address_id) === String(target.addressId)
    && [event.source_id, event.generation_id, event.apid, event.previous_task_id, event.task_id].every(id)
    && ((event.previous_session_id === undefined && event.session_id === undefined)
      || [event.previous_session_id, event.session_id].every(id))
    && ((event.role === undefined && event.address === undefined)
      || (id(event.session_id) && (event.role === 'PRIMARY' || event.role === 'BACKUP')
        && typeof event.address === 'string' && event.address.length > 0 && event.address.length <= 253
        && !event.address.includes('%')))
    && (event.ap_mac === null || physicalMac(event.ap_mac))
    && (event.ap_name === null || typeof event.ap_name === 'string')
    && ['online', 'offline'].includes(event.previous_state) && ['online', 'offline'].includes(event.state)
    && event.previous_state !== event.state
    && event.event_kind === (event.state === 'online' ? 'AP_ONLINE' : 'AP_OFFLINE')
    && observationNs.test(event.observed_at_ns)
    && BigInt(event.observed_at_ns) >= from && BigInt(event.observed_at_ns) < before
    && (event.previous_observed_at_ns === undefined || (typeof event.previous_observed_at_ns === 'string'
      && observationNs.test(event.previous_observed_at_ns) && BigInt(event.previous_observed_at_ns) <= BigInt(event.observed_at_ns)))
    && (event.fit_ap_id === undefined || (id(event.fit_ap_id) && event.previous_observed_at_ns !== undefined
      && id(event.session_id) && event.address !== undefined))
    && (event.fit_ap_assignment_period === undefined || (id(event.fit_ap_id) && period(event.fit_ap_assignment_period)))
    && digest(event.previous_raw_sha256) && digest(event.raw_sha256)
    && digest(event.previous_raw_receipt_sha256) && digest(event.raw_receipt_sha256)
}

function validCapwapUpdate(
  update: AcFitApCapwapEstablishmentUpdate, target: AcFitApHistoryEventTarget, from: bigint, before: bigint,
): boolean {
  if (!update || typeof update.device_time !== 'string' || typeof update.previous_device_time !== 'string') return false
  const priorClock = deviceClock.exec(update.previous_device_time)
  const clock = deviceClock.exec(update.device_time)
  return priorClock !== null && clock !== null && priorClock[1] === clock[1] && priorClock[2]! < clock[2]!
    && update.device_time_source === 'AC_CONNECTION_RECORD' && update.observed_at_source === 'AC_RESOURCE_CAPTURE'
    && integerQuickPingIdText(update.ac_id) === String(target.acId)
    && integerQuickPingIdText(update.address_id) === String(target.addressId)
    && [update.source_id, update.generation_id, update.apid, update.previous_task_id, update.task_id,
      update.previous_session_id, update.session_id].every(id)
    && (update.fit_ap_id === undefined || id(update.fit_ap_id))
    && (update.fit_ap_assignment_period === undefined || (id(update.fit_ap_id) && period(update.fit_ap_assignment_period)))
    && String(update.previous_task_id) !== String(update.task_id)
    && (update.role === 'PRIMARY' || update.role === 'BACKUP') && typeof update.address === 'string'
    && update.address.length > 0 && update.address.length <= 253 && !update.address.includes('%')
    && typeof update.ap_mac === 'string' && /^[a-f0-9]{12}$/.test(update.ap_mac) && update.ap_mac !== '000000000000'
    && (Number.parseInt(update.ap_mac.slice(0, 2), 16) & 1) === 0
    && typeof update.ap_name === 'string' && update.ap_name.length > 0
    && typeof update.previous_observed_at_ns === 'string' && observationNs.test(update.previous_observed_at_ns)
    && typeof update.observed_at_ns === 'string' && observationNs.test(update.observed_at_ns)
    && BigInt(update.previous_observed_at_ns) < BigInt(update.observed_at_ns)
    && BigInt(update.observed_at_ns) >= from && BigInt(update.observed_at_ns) < before
    && [update.previous_raw_sha256, update.raw_sha256, update.previous_raw_receipt_sha256, update.raw_receipt_sha256].every(digest)
}

function compareEventCursor(
  left: { observed_at_ns: string; task_id: IntegerWireId },
  right: { observed_at_ns: string; task_id: IntegerWireId },
): number {
  const leftNs = BigInt(left.observed_at_ns)
  const rightNs = BigInt(right.observed_at_ns)
  if (leftNs !== rightNs) return leftNs < rightNs ? -1 : 1
  const leftTask = BigInt(String(left.task_id))
  const rightTask = BigInt(String(right.task_id))
  return leftTask === rightTask ? 0 : leftTask < rightTask ? -1 : 1
}

function sameSnapshotEvidence(left: AcFitApHistoryEvent, right: AcFitApHistoryEvent): boolean {
  return left.source_id === right.source_id && left.generation_id === right.generation_id
    && left.role === right.role && left.address === right.address
    && left.previous_task_id === right.previous_task_id
    && left.previous_observed_at_ns === right.previous_observed_at_ns
    && left.previous_session_id === right.previous_session_id && left.session_id === right.session_id
    && left.previous_raw_sha256 === right.previous_raw_sha256 && left.raw_sha256 === right.raw_sha256
    && left.previous_raw_receipt_sha256 === right.previous_raw_receipt_sha256
    && left.raw_receipt_sha256 === right.raw_receipt_sha256
}

export async function getAcFitApHistoryEventPage(
  target: AcFitApHistoryEventTarget, options: { fromNs: number | string; beforeNs: number | string; after?: { observed_at_ns: string; task_id: IntegerWireId }; signal?: AbortSignal },
): Promise<AcFitApHistoryEventPage> {
  if (!/^[a-f0-9]{32}$/.test(target.launchId)
    || ![target.siteId, target.acId, target.addressId].every(value => typeof value === 'string' ? validIntegerId(value) : id(value))) {
    throw new Error('AC FIT-AP 历史目标无效')
  }
  const from = BigInt(ns(options.fromNs))
  const before = BigInt(ns(options.beforeNs))
  if (from >= before || before - from > 31n * 86400n * 1_000_000_000n) throw new Error('AC FIT-AP 历史时间范围无效')
  const query = new URLSearchParams({
    site_id: String(target.siteId), requested_launch_id: target.launchId, ac_id: String(target.acId),
    address_id: String(target.addressId), from_ns: String(from), before_ns: String(before), limit: '100',
  })
  if (options.after) {
    if (!id(options.after.task_id) || BigInt(ns(options.after.observed_at_ns)) < from || BigInt(ns(options.after.observed_at_ns)) >= before) {
      throw new Error('AC FIT-AP 历史游标无效')
    }
    query.set('after_ns', options.after.observed_at_ns)
    query.set('after_task_id', String(options.after.task_id))
  }
  const page = await apiRequest<AcFitApHistoryEventPage>(`${path}?${query}`, { signal: options.signal, coalesce: false })
  if (!page || page.model !== 'netconsole-v2-ac-fit-ap-history-events' || page.schema_version !== 1
    || integerQuickPingIdText(page.site_id) !== String(target.siteId) || page.launch_id !== target.launchId
    || integerQuickPingIdText(page.ac_id) !== String(target.acId) || integerQuickPingIdText(page.address_id) !== String(target.addressId)
    || page.from_ns !== String(from) || page.before_ns !== String(before)
    || page.coverage !== 'COMMITTED_COMPLETE_AC_RESOURCE_FACTS_WITH_RAW_RECEIPTS'
    || page.projection !== 'EXPLICIT_APID_STATE_CHANGES_ONLY_ABSENCE_IS_NOT_OFFLINE'
    || !Number.isSafeInteger(page.scanned_snapshots) || page.scanned_snapshots < 0 || page.scanned_snapshots > 100
    || !Array.isArray(page.events) || !Array.isArray(page.unresolved) || typeof page.has_more !== 'boolean') {
    throw new Error('AC FIT-AP 历史事件页范围无效')
  }
  if (page.events.some(event => !validEvent(event, target, from, before))) throw new Error('AC FIT-AP 历史事件证据无效')
  if (page.capwap_establishment_updates !== undefined && (!Array.isArray(page.capwap_establishment_updates)
    || page.capwap_establishment_updates.some(update => !validCapwapUpdate(update, target, from, before)))) {
    throw new Error('AC FIT-AP 最近接入时刻证据无效')
  }
  if (page.unresolved.some(item => !item || !id(item.task_id) || typeof item.reason !== 'string' || !item.reason
    || item.apid !== undefined && !id(item.apid) || item.row_number !== undefined && (!Number.isSafeInteger(item.row_number) || item.row_number < 0))) {
    throw new Error('AC FIT-AP 历史未确认记录无效')
  }
  let previousEvent: AcFitApHistoryEvent | undefined
  const snapshotApids = new Set<IntegerWireId>()
  for (const event of page.events) {
    const previousCursor = previousEvent ?? options.after
    const order = previousCursor ? compareEventCursor(event, previousCursor) : 1
    if (order < 0 || (order === 0 && (!previousEvent || snapshotApids.has(event.apid) || !sameSnapshotEvidence(event, previousEvent)))) {
      throw new Error('AC FIT-AP 历史事件页顺序无效')
    }
    // One snapshot can report independent transitions for several APIDs.
    if (order > 0) snapshotApids.clear()
    snapshotApids.add(event.apid)
    previousEvent = event
  }
  if (page.has_more) {
    if (!page.next_cursor || !id(page.next_cursor.task_id) || BigInt(ns(page.next_cursor.observed_at_ns)) < from
      || BigInt(ns(page.next_cursor.observed_at_ns)) >= before || options.after && (BigInt(page.next_cursor.observed_at_ns) < BigInt(options.after.observed_at_ns)
        || BigInt(page.next_cursor.observed_at_ns) === BigInt(options.after.observed_at_ns) && BigInt(page.next_cursor.task_id) <= BigInt(options.after.task_id))
      || previousEvent && compareEventCursor(page.next_cursor, previousEvent) < 0) {
      throw new Error('AC FIT-AP 历史事件游标无效')
    }
  } else if (page.next_cursor !== null) throw new Error('AC FIT-AP 历史事件游标无效')
  return page
}
