import { apiRequest } from './client'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'

export interface AcFitApConnectionHistoryTarget {
  siteId: string
  launchId: string
  acId: string
  addressId: string
  role: 'PRIMARY' | 'BACKUP'
  address: string
  apMac: string
}

export interface AcFitApConnectionObservation {
  task_id: string
  session_id: string
  observed_at_ns: string
  reason: string | null
  raw_receipt_sha256: string | null
  fact_count: number | null
  fit_ap_id?: IntegerWireId
  fit_ap_assignment_period?: IntegerWireId
  record: { ap_name: string; apid: string; state: string; ip: string | null; device_time: string } | null
}

export interface AcFitApConnectionHistoryCursor { observed_at_ns: string; task_id: IntegerWireId }

export interface AcFitApConnectionHistoryPage {
  site_id: IntegerWireId
  launch_id: string
  ac_id: IntegerWireId
  address_id: IntegerWireId
  role: 'PRIMARY' | 'BACKUP'
  address: string
  ap_mac: string
  from_ns: string
  before_ns: string
  observations: AcFitApConnectionObservation[]
  next_cursor: AcFitApConnectionHistoryCursor | null
}

const HISTORY_PAGE_LIMIT = 16
const MAX_HISTORY_NS = 9223372036854775807n
const HISTORY_REASON = /^[A-Z][A-Z0-9_]{2,127}$/
const SHA256 = /^[a-f0-9]{64}$/

export function hasAcFitApConnectionRaw(
  row: Partial<AcFitApConnectionObservation>,
): row is typeof row & { raw_receipt_sha256: string; fact_count: number } {
  const captureAllowsRaw = row.record ? row.reason === null
    : row.record === null && (row.reason === 'CONNECTION_RECORD_NOT_CAPTURED'
      || row.reason === 'CONNECTION_RECORD_UNAVAILABLE' || row.reason === 'CONNECTION_RECORD_ABSENT')
  return captureAllowsRaw && typeof row.raw_receipt_sha256 === 'string' && SHA256.test(row.raw_receipt_sha256)
    && typeof row.fact_count === 'number' && Number.isSafeInteger(row.fact_count) && row.fact_count > 0
}

function validHistoryNs(value: unknown): value is string {
  return typeof value === 'string' && /^(0|[1-9][0-9]{0,18})$/.test(value) && BigInt(value) <= MAX_HISTORY_NS
}

function validHistoryCursor(value: unknown): value is AcFitApConnectionHistoryCursor {
  if (!value || typeof value !== 'object') return false
  const cursor = value as Partial<AcFitApConnectionHistoryCursor>
  return validHistoryNs(cursor.observed_at_ns) && integerQuickPingIdText(cursor.task_id) !== null
}

function compareHistoryCursor(left: AcFitApConnectionHistoryCursor, right: AcFitApConnectionHistoryCursor): number {
  const leftNs = BigInt(left.observed_at_ns)
  const rightNs = BigInt(right.observed_at_ns)
  if (leftNs !== rightNs) return leftNs < rightNs ? -1 : 1
  const leftTask = BigInt(String(left.task_id))
  const rightTask = BigInt(String(right.task_id))
  return leftTask === rightTask ? 0 : leftTask < rightTask ? -1 : 1
}

function validConnectionObservation(value: unknown, from: bigint, before: bigint): value is AcFitApConnectionObservation {
  if (!value || typeof value !== 'object') return false
  const row = value as Partial<AcFitApConnectionObservation>
  if (typeof row.task_id !== 'string' || !validIntegerId(row.task_id)
    || typeof row.session_id !== 'string' || !validIntegerId(row.session_id)
    || !validHistoryNs(row.observed_at_ns) || BigInt(row.observed_at_ns) < from || BigInt(row.observed_at_ns) >= before
    || !(row.reason === null || typeof row.reason === 'string' && HISTORY_REASON.test(row.reason))) return false
  const record = row.record
  if (record === null) {
    return row.fit_ap_id === undefined && row.fit_ap_assignment_period === undefined && row.reason !== null && (
      row.raw_receipt_sha256 === null && row.fact_count === null || hasAcFitApConnectionRaw(row)
    )
  }
  return !!record && typeof record === 'object'
    && typeof record.ap_name === 'string' && !!record.ap_name
    && typeof record.apid === 'string' && validIntegerId(record.apid)
    && typeof record.state === 'string' && !!record.state
    && (record.ip === null || typeof record.ip === 'string')
    && typeof record.device_time === 'string' && hasAcFitApConnectionRaw(row)
    && (row.fit_ap_id === undefined || integerQuickPingIdText(row.fit_ap_id) !== null)
    && (row.fit_ap_assignment_period === undefined || (integerQuickPingIdText(row.fit_ap_id) !== null
      && integerQuickPingIdText(row.fit_ap_assignment_period) !== null))
}

export function connectionHistoryMac(value: string): string | null {
  const fullMac = /^(?:[0-9a-f]{12}|(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}|(?:[0-9a-f]{4}-){2}[0-9a-f]{4}|(?:[0-9a-f]{4}[.]){2}[0-9a-f]{4})$/i
  return fullMac.test(value) ? value.replace(/[-:.]/g, '').toLowerCase() : null
}

export async function getAcFitApConnectionHistoryPage(
  target: AcFitApConnectionHistoryTarget,
  range: { fromNs: string; beforeNs: string; after?: AcFitApConnectionHistoryCursor | null; signal: AbortSignal },
): Promise<AcFitApConnectionHistoryPage> {
  if (![target.siteId, target.acId, target.addressId].every(validIntegerId)
    || !/^[a-f0-9]{32}$/.test(target.launchId) || !['PRIMARY', 'BACKUP'].includes(target.role)
    || !target.address || target.address.length > 253 || connectionHistoryMac(target.apMac) !== target.apMac
    || !validHistoryNs(range.fromNs) || !validHistoryNs(range.beforeNs)) {
    throw new Error('AC connection history scope is invalid')
  }
  const from = BigInt(range.fromNs)
  const before = BigInt(range.beforeNs)
  if (from >= before || before - from > 31n * 86400n * 1_000_000_000n
    || range.after && (!validHistoryCursor(range.after)
      || BigInt(range.after.observed_at_ns) < from || BigInt(range.after.observed_at_ns) >= before)) {
    throw new Error('AC connection history window or cursor is invalid')
  }
  const params = new URLSearchParams({
    site_id: target.siteId, requested_launch_id: target.launchId, ac_id: target.acId,
    address_id: target.addressId, role: target.role, address: target.address, ap_mac: target.apMac,
    from_ns: range.fromNs, before_ns: range.beforeNs, limit: String(HISTORY_PAGE_LIMIT),
  })
  if (range.after) {
    params.set('after_ns', range.after.observed_at_ns)
    params.set('after_task_id', String(range.after.task_id))
  }
  const page = await apiRequest<AcFitApConnectionHistoryPage>(
    '/api/v2/integer/catalog/ac-fit-ap-resources/connection-history?' + params,
    { signal: range.signal, coalesce: false },
  )
  if (integerQuickPingIdText(page.site_id) !== target.siteId || page.launch_id !== target.launchId
    || integerQuickPingIdText(page.ac_id) !== target.acId || integerQuickPingIdText(page.address_id) !== target.addressId
    || page.role !== target.role || page.address !== target.address || page.ap_mac !== target.apMac
    || page.from_ns !== range.fromNs || page.before_ns !== range.beforeNs
    || !Array.isArray(page.observations) || page.observations.length > HISTORY_PAGE_LIMIT
    || page.next_cursor !== null && !validHistoryCursor(page.next_cursor)) {
    throw new Error('AC connection history scope is invalid')
  }
  let previous = range.after ?? null
  for (const observation of page.observations) {
    const cursor = { observed_at_ns: observation?.observed_at_ns, task_id: observation?.task_id }
    if (!validConnectionObservation(observation, from, before) || previous && compareHistoryCursor(cursor, previous) <= 0) {
      throw new Error('AC connection history page is not ordered or contains invalid evidence')
    }
    previous = cursor
  }
  if (page.next_cursor !== null && (!previous || compareHistoryCursor(page.next_cursor, previous) !== 0)) {
    throw new Error('AC connection history cursor is invalid')
  }
  return page
}
