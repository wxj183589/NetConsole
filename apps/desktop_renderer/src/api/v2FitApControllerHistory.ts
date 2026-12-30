import { apiRequest } from './client'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'

export interface FitApControllerAssignment {
  assignment_period: string
  ac_id: IntegerWireId
  ac_name: string
}

export interface FitApControllerTransition extends FitApControllerAssignment {
  previous_ac_id: IntegerWireId | null
  previous_ac_name: string | null
  effective_from_ns: string
  effective_until_ns: string | null
}

interface HistoryPage {
  model: string
  schema_version: number
  site_id: IntegerWireId
  launch_id: string
  device_id: IntegerWireId
  items: FitApControllerTransition[]
  next_cursor: string | null
  unwitnessed_assignment: FitApControllerAssignment | null
}

const pageSize = 20
const validTimestamp = (value: unknown): value is string => typeof value === 'string' && validIntegerId(value)

export async function readFitApControllerHistory(
  scope: { siteId: string; launchId: string; deviceId: string }, before: string | null, signal: AbortSignal,
) {
  const { siteId, launchId, deviceId } = scope
  if (!validIntegerId(siteId) || !validIntegerId(deviceId) || !/^[a-f0-9]{32}$/.test(launchId)
    || (before !== null && !validIntegerId(before))) throw new Error('AC 归属历史请求范围无效')
  const query = new URLSearchParams({ site_id: siteId, requested_launch_id: launchId })
  if (before !== null) query.set('before_assignment_period', before)
  const page = await apiRequest<HistoryPage>(
    '/api/v2/integer/catalog/devices/' + deviceId + '/fit-ap-controller-history?' + query, { signal, coalesce: false },
  )
  if (page.model !== 'netconsole-v2-integer' || page.schema_version !== 1 || page.launch_id !== launchId
    || integerQuickPingIdText(page.site_id) !== siteId || integerQuickPingIdText(page.device_id) !== deviceId
    || !Array.isArray(page.items) || page.items.length > pageSize) throw new Error('AC 归属历史响应范围无效')

  let previousPeriod = before
  for (const row of page.items) {
    const period = row.assignment_period
    const ac = integerQuickPingIdText(row.ac_id)
    const oldAc = integerQuickPingIdText(row.previous_ac_id)
    if ((period !== '0' && !validTimestamp(period)) || (previousPeriod !== null && BigInt(period) + 1n !== BigInt(previousPeriod))
      || !ac || oldAc === ac || typeof row.ac_name !== 'string' || !row.ac_name.trim()
      || (period === '0' ? (row.previous_ac_id !== null || row.previous_ac_name !== null)
        : (!oldAc || typeof row.previous_ac_name !== 'string' || !row.previous_ac_name.trim()))
      || !validTimestamp(row.effective_from_ns) || (row.effective_until_ns !== null
        && (!validTimestamp(row.effective_until_ns) || BigInt(row.effective_until_ns) <= BigInt(row.effective_from_ns)))) {
      throw new Error('AC 归属历史记录无效')
    }
    previousPeriod = period
  }
  if (page.next_cursor !== null && (page.items.length !== pageSize || !validTimestamp(page.next_cursor)
    || page.next_cursor !== previousPeriod)) throw new Error('AC 归属历史分页无效')
  const unwitnessed = page.unwitnessed_assignment
  if (unwitnessed !== null && (!unwitnessed || before !== null || page.items.length || page.next_cursor !== null
    || unwitnessed.assignment_period !== '0' || !integerQuickPingIdText(unwitnessed.ac_id)
    || typeof unwitnessed.ac_name !== 'string' || !unwitnessed.ac_name.trim())) {
    throw new Error('AC 档案归属记录无效')
  }
  return { items: page.items, next: page.next_cursor, unwitnessed }
}
