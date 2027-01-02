import { apiRequest } from './client'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'
import type { FitApCatalogScope } from './v2FitApCatalog'
export type FitApResourceKind = 'radios' | 'wlans'
export interface FitApSubresourcePage {
  site_id: IntegerWireId; launch_id: string; entity_kind: 'FIT_AP'; ac_id: IntegerWireId
  fit_ap_id: IntegerWireId; resource_kind: FitApResourceKind; items: IntegerWireId[]; next_after_id: IntegerWireId | null
}
export async function listFitApSubresources(requested: FitApCatalogScope, fitApId: string, kind: FitApResourceKind, signal: AbortSignal, after?: IntegerWireId) {
  const scope = { ...requested }
  if (![scope.siteId, scope.acId, fitApId].every(value => typeof value === 'string' && validIntegerId(value))
    || !/^[a-f0-9]{32}$/.test(scope.launchId) || !['radios', 'wlans'].includes(kind)
    || (after !== undefined && !integerQuickPingIdText(after))) throw new Error('FIT-AP 子资源范围无效')
  const query = new URLSearchParams({ site_id: scope.siteId, requested_launch_id: scope.launchId })
  if (after !== undefined) query.set('after_id', String(after))
  const page = await apiRequest<FitApSubresourcePage>(
    `/api/v2/integer/catalog/acs/${scope.acId}/fit-aps/${fitApId}/subresources/${kind}?${query}`, { signal, coalesce: false })
  if (!page || page.entity_kind !== 'FIT_AP' || page.resource_kind !== kind
    || integerQuickPingIdText(page.site_id) !== scope.siteId || page.launch_id !== scope.launchId
    || integerQuickPingIdText(page.ac_id) !== scope.acId || integerQuickPingIdText(page.fit_ap_id) !== fitApId
    || 'device_id' in page || !Array.isArray(page.items) || page.items.length > 100) throw new Error('FIT-AP 子资源响应身份无效')
  let prior = after === undefined ? 0n : BigInt(after)
  for (const value of page.items) {
    const id = integerQuickPingIdText(value)
    if (!id || BigInt(id) <= prior) throw new Error('FIT-AP 子资源顺序无效')
    prior = BigInt(id)
  }
  if (page.next_after_id !== null && (!page.items.length || integerQuickPingIdText(page.next_after_id) !== integerQuickPingIdText(page.items.at(-1)!))) throw new Error('FIT-AP 子资源游标无效')
  return page
}
