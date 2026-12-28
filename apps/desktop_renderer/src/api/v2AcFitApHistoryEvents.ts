import { apiRequest } from './client'
import { integerQuickPingIdText, type IntegerWireId } from './v2IntegerCatalog'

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
  ap_mac: string | null
  ap_name: string | null
  previous_state: 'online' | 'offline'
  state: 'online' | 'offline'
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
  unresolved: { task_id: IntegerWireId; apid?: IntegerWireId; reason: string; row_number?: number }[]
  has_more: boolean
  next_cursor: { observed_at_ns: string; task_id: IntegerWireId } | null
}

const path = '/api/v2/integer/catalog/ac-fit-ap-resources/history-events'
const id = (value: unknown): boolean => integerQuickPingIdText(value) !== null
const digest = (value: unknown): boolean => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value)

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
    && (event.ap_mac === null || typeof event.ap_mac === 'string')
    && (event.ap_name === null || typeof event.ap_name === 'string')
    && ['online', 'offline'].includes(event.previous_state) && ['online', 'offline'].includes(event.state)
    && event.previous_state !== event.state
    && event.event_kind === (event.state === 'online' ? 'AP_ONLINE' : 'AP_OFFLINE')
    && /^(0|[1-9][0-9]{0,18})$/.test(event.observed_at_ns)
    && BigInt(event.observed_at_ns) >= from && BigInt(event.observed_at_ns) < before
    && digest(event.previous_raw_sha256) && digest(event.raw_sha256)
    && digest(event.previous_raw_receipt_sha256) && digest(event.raw_receipt_sha256)
}

export async function getAcFitApHistoryEventPage(
  target: AcFitApHistoryEventTarget, options: { fromNs: number | string; beforeNs: number | string; after?: { observed_at_ns: string; task_id: IntegerWireId }; signal?: AbortSignal },
): Promise<AcFitApHistoryEventPage> {
  if (!/^[a-f0-9]{32}$/.test(target.launchId) || ![target.siteId, target.acId, target.addressId].every(id)) {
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
  if (page.unresolved.some(item => !item || !id(item.task_id) || typeof item.reason !== 'string' || !item.reason
    || item.apid !== undefined && !id(item.apid) || item.row_number !== undefined && (!Number.isSafeInteger(item.row_number) || item.row_number < 0))) {
    throw new Error('AC FIT-AP 历史未确认记录无效')
  }
  if (page.has_more) {
    if (!page.next_cursor || !id(page.next_cursor.task_id) || BigInt(ns(page.next_cursor.observed_at_ns)) < from
      || BigInt(ns(page.next_cursor.observed_at_ns)) >= before || options.after && (BigInt(page.next_cursor.observed_at_ns) < BigInt(options.after.observed_at_ns)
        || BigInt(page.next_cursor.observed_at_ns) === BigInt(options.after.observed_at_ns) && BigInt(page.next_cursor.task_id) <= BigInt(options.after.task_id))) {
      throw new Error('AC FIT-AP 历史事件游标无效')
    }
  } else if (page.next_cursor !== null) throw new Error('AC FIT-AP 历史事件游标无效')
  return page
}
