type IntegerWireId = number | string

export interface FitApOpticalScope {
  siteId: IntegerWireId
  launchId: string
  fitApId: IntegerWireId
  addressId: IntegerWireId
}

export interface FitApOpticalPage {
  site_id: IntegerWireId
  launch_id: string
  fit_ap_id: IntegerWireId
  address_id: IntegerWireId
  next_cursor: string | null
  items: {
    interface: string
    ac_id: IntegerWireId
    source_id: IntegerWireId
    generation_id: IntegerWireId
    observed_at_ns: string
    rx_dbm: number | null
    tx_dbm: number | null
  }[]
}

export const FIT_AP_OPTICAL_PAGE_SIZE = 40

export function fitApOpticalPath(scope: FitApOpticalScope, after?: string): string {
  const params = new URLSearchParams({
    site_id: String(scope.siteId),
    requested_launch_id: scope.launchId,
    fit_ap_id: String(scope.fitApId),
    address_id: String(scope.addressId),
    limit: String(FIT_AP_OPTICAL_PAGE_SIZE),
  })
  if (after !== undefined) params.set('after', after)
  return `/api/v2/integer/catalog/fit-ap-optical?${params}`
}

export function assertFitApOpticalPage(scope: FitApOpticalScope, page: FitApOpticalPage, after?: string): void {
  if (
    String(page.site_id) !== String(scope.siteId) || page.launch_id !== scope.launchId
    || String(page.fit_ap_id) !== String(scope.fitApId) || String(page.address_id) !== String(scope.addressId)
    || !Array.isArray(page.items) || page.items.length > FIT_AP_OPTICAL_PAGE_SIZE
    || page.items.some(row => (
      typeof row.interface !== 'string' || !row.interface
      || typeof row.observed_at_ns !== 'string' || !/^\d+$/.test(row.observed_at_ns)
      || (row.rx_dbm !== null && !Number.isFinite(row.rx_dbm))
      || (row.tx_dbm !== null && !Number.isFinite(row.tx_dbm))
    ))
    || (page.next_cursor !== null && (
      typeof page.next_cursor !== 'string' || !page.next_cursor || page.next_cursor.length > 80
      || page.next_cursor === after
    ))
  ) throw new Error('光衰读取范围已变化或响应无效')
}
