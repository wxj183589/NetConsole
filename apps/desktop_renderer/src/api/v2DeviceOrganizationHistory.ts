import { apiRequest } from './client'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'

export interface DeviceStationAssignment {
  period_id: IntegerWireId
  org_id: IntegerWireId
  org_name: string
  station_org_id: IntegerWireId
  station_name: string
  effective_from_ns: string
  effective_until_ns: string | null
}

interface StationAssignmentPage {
  model: string
  schema_version: number
  site_id: IntegerWireId
  launch_id: string
  device_id: IntegerWireId
  items: DeviceStationAssignment[]
  next_cursor: IntegerWireId | null
}

const pageSize = 20
const validTimestamp = (value: unknown): value is string => typeof value === 'string' && validIntegerId(value)

export async function readDeviceStationAssignments(
  scope: { siteId: string; launchId: string; deviceId: string }, before: string | null, signal: AbortSignal,
) {
  const { siteId, launchId, deviceId } = scope
  if (!validIntegerId(siteId) || !validIntegerId(deviceId) || !/^[a-f0-9]{32}$/.test(launchId)
    || (before !== null && !validIntegerId(before))) throw new Error('设备站点归属请求范围无效')

  const query = new URLSearchParams({ site_id: siteId, requested_launch_id: launchId })
  if (before !== null) query.set('before_period_id', before)
  const page = await apiRequest<StationAssignmentPage>(
    '/api/v2/integer/catalog/devices/' + deviceId + '/station-assignments?' + query, { signal, coalesce: false },
  )
  if (page.model !== 'netconsole-v2-integer' || page.schema_version !== 1 || page.launch_id !== launchId
    || integerQuickPingIdText(page.site_id) !== siteId || integerQuickPingIdText(page.device_id) !== deviceId
    || !Array.isArray(page.items) || page.items.length > pageSize) throw new Error('设备站点归属响应范围无效')

  let previousId = before
  for (const row of page.items) {
    const id = integerQuickPingIdText(row.period_id)
    if (!id || (previousId !== null && BigInt(id) >= BigInt(previousId)) || !integerQuickPingIdText(row.org_id)
      || !integerQuickPingIdText(row.station_org_id) || typeof row.org_name !== 'string' || !row.org_name.trim()
      || typeof row.station_name !== 'string' || !row.station_name.trim() || !validTimestamp(row.effective_from_ns)
      || (row.effective_until_ns !== null && (!validTimestamp(row.effective_until_ns)
        || BigInt(row.effective_until_ns) <= BigInt(row.effective_from_ns)))) {
      throw new Error('设备站点归属记录无效')
    }
    previousId = id
  }
  const next = integerQuickPingIdText(page.next_cursor)
  if (page.next_cursor !== null && (!next || page.items.length !== pageSize || next !== previousId)) {
    throw new Error('设备站点归属分页无效')
  }
  return { items: page.items, next }
}
