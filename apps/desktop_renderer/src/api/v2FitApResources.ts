import { apiRequest } from './client'
import type { IntegerWireId } from './v2IntegerCatalog'

export interface FitApResourceScope {
  siteId: IntegerWireId
  launchId: string
  acId: IntegerWireId
  addressId: IntegerWireId
}

export interface FitApResourceCurrent {
  site_id: IntegerWireId
  launch_id: string
  ac_id: IntegerWireId
  address_id: IntegerWireId
  status: 'absent' | 'observed'
  source_id: IntegerWireId | null
  generation_id: IntegerWireId | null
  observed_at_ns: string | null
  evidence: string | null
  items: Record<string, unknown>[]
}

function exactId(value: unknown): string {
  if (typeof value === 'number' && Number.isSafeInteger(value) && value > 0) return String(value)
  if (typeof value === 'string' && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n) return value
  throw new Error('AC FIT-AP 资源整数身份无效')
}

function scopeParams(scope: FitApResourceScope): URLSearchParams {
  if (!/^[a-f0-9]{32}$/.test(scope.launchId)) throw new Error('AC FIT-AP 资源启动范围无效')
  return new URLSearchParams({
    site_id: exactId(scope.siteId), requested_launch_id: scope.launchId,
    ac_id: exactId(scope.acId), address_id: exactId(scope.addressId), limit: '1000',
  })
}

export function fitApResourceCurrentPath(scope: FitApResourceScope): string {
  return `/api/v2/integer/catalog/ac-fit-ap-resources?${scopeParams(scope)}`
}

export function assertFitApResourceCurrent(scope: FitApResourceScope, value: FitApResourceCurrent): void {
  if (
    String(value?.site_id) !== exactId(scope.siteId) || value.launch_id !== scope.launchId
    || String(value.ac_id) !== exactId(scope.acId) || String(value.address_id) !== exactId(scope.addressId)
    || !['absent', 'observed'].includes(value.status) || !Array.isArray(value.items) || value.items.length > 1000
    || (value.status === 'absent'
      ? value.source_id !== null || value.generation_id !== null || value.observed_at_ns !== null || value.evidence !== null || value.items.length !== 0
      : !exactId(value.source_id) || !exactId(value.generation_id)
        || typeof value.observed_at_ns !== 'string' || !/^[1-9][0-9]{0,18}$/.test(value.observed_at_ns)
        || typeof value.evidence !== 'string' || !/^[a-f0-9]{64}$/.test(value.evidence)
        || value.items.some(item => !item || typeof item !== 'object' || Array.isArray(item)))
  ) throw new Error('AC FIT-AP 资源当前事实范围无效')
}

export async function getFitApResourceCurrent(scope: FitApResourceScope, signal?: AbortSignal): Promise<FitApResourceCurrent> {
  const value = await apiRequest<FitApResourceCurrent>(fitApResourceCurrentPath(scope), { signal })
  assertFitApResourceCurrent(scope, value)
  return value
}
