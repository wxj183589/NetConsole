/** Pre-activation consumer for the A202 split-v4 typed routes. Mounting requires the split lease; 404 stays unknown, never ordinary-device fallback. */
import { apiRequest } from './client'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'

export interface FitApCatalogScope { siteId: string; launchId: string; acId: string }
export interface FitApCatalogRow {
  entity_kind: 'FIT_AP'
  fit_ap_id: IntegerWireId
  ac_id: IntegerWireId
  name: string
  retired: boolean
}
export interface FitApCatalogPage {
  site_id: IntegerWireId
  launch_id: string
  items: FitApCatalogRow[]
  next_after_fit_ap_id: IntegerWireId | null
}
export interface FitApCatalogDetail extends FitApCatalogRow { site_id: IntegerWireId; launch_id: string }

function path(scope: FitApCatalogScope) {
  if (typeof scope.siteId !== 'string' || typeof scope.acId !== 'string' || typeof scope.launchId !== 'string' || !validIntegerId(scope.siteId) || !validIntegerId(scope.acId) || !/^[a-f0-9]{32}$/.test(scope.launchId)) {
    throw new Error('FIT-AP 请求范围无效')
  }
  return `/api/v2/integer/catalog/acs/${scope.acId}/fit-aps`
}
function binding(value: { site_id: IntegerWireId; launch_id: string }, scope: FitApCatalogScope) {
  if (!value || typeof value !== 'object' || integerQuickPingIdText(value.site_id) !== scope.siteId || value.launch_id !== scope.launchId) {
    throw new Error('FIT-AP 响应局点或启动范围无效')
  }
}
function row(value: FitApCatalogRow, scope: FitApCatalogScope) {
  if (!value || typeof value !== 'object' || value.entity_kind !== 'FIT_AP' || !integerQuickPingIdText(value.fit_ap_id)
    || integerQuickPingIdText(value.ac_id) !== scope.acId || typeof value.name !== 'string' || !value.name.trim()
    || typeof value.retired !== 'boolean' || 'device_id' in value || 'address_id' in value) {
    throw new Error('FIT-AP 实体或 AC 归属无效')
  }
}
export async function listFitApCatalog(requestedScope: FitApCatalogScope, signal: AbortSignal, after?: IntegerWireId): Promise<FitApCatalogPage> {
  const scope = { ...requestedScope }
  const endpoint = path(scope)
  if (after !== undefined && !integerQuickPingIdText(after)) throw new Error('FIT-AP 游标无效')
  const query = new URLSearchParams({ site_id: scope.siteId, requested_launch_id: scope.launchId })
  if (after !== undefined) query.set('after_fit_ap_id', String(after))
  const page = await apiRequest<FitApCatalogPage>(`${endpoint}?${query}`, { signal, coalesce: false })
  binding(page, scope)
  if (!Array.isArray(page.items) || page.items.length > 100) throw new Error('FIT-AP 分页无效')
  let prior = after === undefined ? 0n : BigInt(after)
  for (const item of page.items) {
    row(item, scope)
    const id = BigInt(integerQuickPingIdText(item.fit_ap_id)!)
    if (id <= prior) throw new Error('FIT-AP 分页顺序无效')
    prior = id
  }
  if (page.next_after_fit_ap_id !== null && (!page.items.length
    || integerQuickPingIdText(page.next_after_fit_ap_id) !== integerQuickPingIdText(page.items.at(-1)!.fit_ap_id))) {
    throw new Error('FIT-AP 后继游标无效')
  }
  return page
}
export async function getFitApCatalogDetail(requestedScope: FitApCatalogScope, fitApId: string, signal: AbortSignal) {
  const scope = { ...requestedScope }
  const endpoint = path(scope)
  if (!validIntegerId(fitApId)) throw new Error('FIT-AP ID 无效')
  const query = new URLSearchParams({ site_id: scope.siteId, requested_launch_id: scope.launchId })
  const detail = await apiRequest<FitApCatalogDetail>(`${endpoint}/${fitApId}?${query}`, { signal, coalesce: false })
  binding(detail, scope)
  row(detail, scope)
  if (integerQuickPingIdText(detail.fit_ap_id) !== fitApId) throw new Error('FIT-AP 详情身份无效')
  return detail
}
