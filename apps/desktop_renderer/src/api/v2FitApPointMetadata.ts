import { apiRequest } from './client'
import { integerQuickPingIdText, validIntegerId } from './v2IntegerCatalog'
import type { IntegerWireId } from './v2IntegerCatalog'

export interface FitApPointTarget {
  siteId: string
  launchId: string
  deviceId: string
  acId: string
}

export interface FitApPointStation {
  org_id: IntegerWireId
  name: string
}

export type FitApPointDirection = 'UP' | 'DOWN'

export interface FitApPointMetadata {
  site_id: IntegerWireId
  launch_id: string
  fit_ap_id: IntegerWireId
  ac_id: IntegerWireId
  assignment_period: string
  updated_at_ns: string | null
  mileage: string | null
  location_note: string | null
  direction: FitApPointDirection | null
  station_override: FitApPointStation | null
  effective_station: FitApPointStation | null
  editable: boolean
}

export type FitApPointPatch = Partial<Pick<FitApPointMetadata, 'mileage' | 'location_note' | 'direction'>> & { station_org_id?: string | null }

function path(target: FitApPointTarget): string {
  if (![target.siteId, target.deviceId, target.acId].every(validIntegerId) || !/^[a-f0-9]{32}$/.test(target.launchId)) {
    throw new Error('FIT-AP 布点资料范围无效')
  }
  const query = new URLSearchParams({ site_id: target.siteId, requested_launch_id: target.launchId, ac_id: target.acId })
  return '/api/v2/integer/catalog/devices/' + target.deviceId + '/fit-ap-point-metadata?' + query
}

function validStation(value: FitApPointStation | null): boolean {
  return value === null || Boolean(value && integerQuickPingIdText(value.org_id) && typeof value.name === 'string' && value.name.trim())
}

function checked(target: FitApPointTarget, value: FitApPointMetadata): FitApPointMetadata {
  if (!value || integerQuickPingIdText(value.site_id) !== target.siteId || value.launch_id !== target.launchId
      || integerQuickPingIdText(value.fit_ap_id) !== target.deviceId || integerQuickPingIdText(value.ac_id) !== target.acId
      || typeof value.assignment_period !== 'string'
      || (value.assignment_period !== '0' && !validIntegerId(value.assignment_period))
      || (value.updated_at_ns !== null && (typeof value.updated_at_ns !== 'string' || !validIntegerId(value.updated_at_ns)))
      || (value.mileage !== null && typeof value.mileage !== 'string')
      || (value.location_note !== null && typeof value.location_note !== 'string')
      || (value.direction !== null && value.direction !== 'UP' && value.direction !== 'DOWN')
      || !validStation(value.station_override) || !validStation(value.effective_station)
      || (value.station_override !== null && (value.effective_station === null
        || integerQuickPingIdText(value.effective_station.org_id) !== integerQuickPingIdText(value.station_override.org_id)
        || value.effective_station.name !== value.station_override.name))
      || typeof value.editable !== 'boolean') {
    throw new Error('FIT-AP 布点资料范围已变化')
  }
  return value
}

export async function getFitApPointMetadata(target: FitApPointTarget, signal: AbortSignal): Promise<FitApPointMetadata> {
  return checked(target, await apiRequest<FitApPointMetadata>(path(target), { signal, coalesce: false }))
}

export async function patchFitApPointMetadata(
  target: FitApPointTarget, before: FitApPointMetadata, fields: FitApPointPatch, signal: AbortSignal,
): Promise<FitApPointMetadata> {
  checked(target, before)
  if (fields.station_org_id != null && !validIntegerId(fields.station_org_id)) throw new Error('FIT-AP 车站范围无效')
  const value = checked(target, await apiRequest<FitApPointMetadata>(path(target), {
    method: 'PATCH', coalesce: false, signal,
    body: JSON.stringify({ expected_assignment_period: before.assignment_period, expected_updated_at_ns: before.updated_at_ns, fields }),
  }))
  const expectedDirection = fields.direction === undefined ? before.direction : fields.direction
  const beforeStation = before.station_override ? integerQuickPingIdText(before.station_override.org_id) : null
  const expectedStation = fields.station_org_id === undefined ? beforeStation : fields.station_org_id
  const observedStation = value.station_override ? integerQuickPingIdText(value.station_override.org_id) : null
  if (value.assignment_period !== before.assignment_period || !value.editable || observedStation !== expectedStation
      || value.direction !== expectedDirection
      || (fields.mileage === undefined && value.mileage !== before.mileage)
      || (fields.mileage === null && value.mileage !== null)
      || (fields.location_note === undefined && value.location_note !== before.location_note)
      || (fields.location_note !== undefined && value.location_note !== fields.location_note)) {
    throw new Error('FIT-AP 布点资料写回未核实')
  }
  return value
}
