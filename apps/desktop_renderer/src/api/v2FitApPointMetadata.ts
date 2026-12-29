import { apiRequest } from './client'
import { integerQuickPingIdText, validIntegerId } from './v2IntegerCatalog'
import type { IntegerWireId } from './v2IntegerCatalog'

export interface FitApPointTarget {
  siteId: string
  launchId: string
  deviceId: string
  acId: string
}

export interface FitApPointMetadata {
  site_id: IntegerWireId
  launch_id: string
  fit_ap_id: IntegerWireId
  ac_id: IntegerWireId
  assignment_period: string
  updated_at_ns: string | null
  mileage: string | null
  location_note: string | null
  editable: boolean
}

export type FitApPointPatch = Partial<Pick<FitApPointMetadata, 'mileage' | 'location_note'>>

function path(target: FitApPointTarget): string {
  if (![target.siteId, target.deviceId, target.acId].every(validIntegerId) || !/^[a-f0-9]{32}$/.test(target.launchId)) {
    throw new Error('FIT-AP 布点资料范围无效')
  }
  const query = new URLSearchParams({ site_id: target.siteId, requested_launch_id: target.launchId, ac_id: target.acId })
  return '/api/v2/integer/catalog/devices/' + target.deviceId + '/fit-ap-point-metadata?' + query
}

function checked(target: FitApPointTarget, value: FitApPointMetadata): FitApPointMetadata {
  if (integerQuickPingIdText(value.site_id) !== target.siteId || value.launch_id !== target.launchId
      || integerQuickPingIdText(value.fit_ap_id) !== target.deviceId || integerQuickPingIdText(value.ac_id) !== target.acId
      || typeof value.assignment_period !== 'string'
      || (value.assignment_period !== '0' && !validIntegerId(value.assignment_period))
      || (value.updated_at_ns !== null && (typeof value.updated_at_ns !== 'string' || !validIntegerId(value.updated_at_ns)))
      || (value.mileage !== null && typeof value.mileage !== 'string')
      || (value.location_note !== null && typeof value.location_note !== 'string')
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
  const value = checked(target, await apiRequest<FitApPointMetadata>(path(target), {
    method: 'PATCH', coalesce: false, signal,
    body: JSON.stringify({ expected_assignment_period: before.assignment_period, expected_updated_at_ns: before.updated_at_ns, fields }),
  }))
  if (value.assignment_period !== before.assignment_period || !value.editable
      || (fields.mileage === undefined && value.mileage !== before.mileage)
      || (fields.mileage === null && value.mileage !== null)
      || (fields.location_note === undefined && value.location_note !== before.location_note)
      || (fields.location_note !== undefined && value.location_note !== fields.location_note)) {
    throw new Error('FIT-AP 布点资料写回未核实')
  }
  return value
}
