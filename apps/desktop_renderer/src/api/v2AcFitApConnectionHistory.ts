import { apiRequest } from './client'
import { integerQuickPingIdText, type IntegerWireId } from './v2IntegerCatalog'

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
  record: { ap_name: string; apid: string; state: string; ip: string | null; device_time: string } | null
}

interface HistoryCursor { observed_at_ns: string; task_id: IntegerWireId }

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
  next_cursor: HistoryCursor | null
}

export function connectionHistoryMac(value: string): string | null {
  const fullMac = /^(?:[0-9a-f]{12}|(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}|(?:[0-9a-f]{4}-){2}[0-9a-f]{4}|(?:[0-9a-f]{4}[.]){2}[0-9a-f]{4})$/i
  return fullMac.test(value) ? value.replace(/[-:.]/g, '').toLowerCase() : null
}

export async function getAcFitApConnectionHistoryPage(
  target: AcFitApConnectionHistoryTarget,
  range: { fromNs: string; beforeNs: string; after?: HistoryCursor | null; signal: AbortSignal },
): Promise<AcFitApConnectionHistoryPage> {
  const params = new URLSearchParams({
    site_id: target.siteId, requested_launch_id: target.launchId, ac_id: target.acId,
    address_id: target.addressId, role: target.role, address: target.address, ap_mac: target.apMac,
    from_ns: range.fromNs, before_ns: range.beforeNs,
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
    || page.from_ns !== range.fromNs || page.before_ns !== range.beforeNs) {
    throw new Error('AC connection history scope is invalid')
  }
  return page
}
