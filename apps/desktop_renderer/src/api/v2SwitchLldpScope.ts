type IntegerWireId = number | string

export interface SwitchLldpScope {
  siteId: IntegerWireId
  launchId: string
  deviceId: IntegerWireId
  addressId: IntegerWireId
}

export interface SwitchLldpPage {
  site_id: IntegerWireId
  launch_id: string
  device_id: IntegerWireId
  address_id: IntegerWireId
  status: 'absent' | 'observed'
  observed_at_ns: string | null
  next_cursor: string | null
  items: {
    local_interface: string
    neighbor_interface?: string | null
    neighbor_mac?: string | null
    neighbor_ip?: string | null
    neighbor_sysname?: string | null
  }[]
}

const LIMIT = 40
const CURSOR = /^[a-f0-9]{64}:[1-9][0-9]{0,2}$/

export function switchLldpPath(scope: SwitchLldpScope, cursor?: string): string {
  const params = new URLSearchParams({
    site_id: String(scope.siteId),
    requested_launch_id: scope.launchId,
    device_id: String(scope.deviceId),
    address_id: String(scope.addressId),
    limit: String(LIMIT),
  })
  if (cursor !== undefined) params.set('cursor', cursor)
  return `/api/v2/integer/catalog/switch-lldp?${params}`
}

export function assertSwitchLldpPage(scope: SwitchLldpScope, page: SwitchLldpPage, cursor?: string): void {
  if (
    String(page.site_id) !== String(scope.siteId) || page.launch_id !== scope.launchId
    || String(page.device_id) !== String(scope.deviceId) || String(page.address_id) !== String(scope.addressId)
    || !Array.isArray(page.items) || page.items.length > LIMIT
    || page.items.some(item => !item || typeof item.local_interface !== 'string' || !item.local_interface)
    || (page.next_cursor !== null && (
      typeof page.next_cursor !== 'string' || !CURSOR.test(page.next_cursor) || page.next_cursor === cursor
    ))
    || (page.status === 'absent'
      ? page.observed_at_ns !== null || page.next_cursor !== null || page.items.length !== 0 || cursor !== undefined
      : page.status !== 'observed' || typeof page.observed_at_ns !== 'string' || !/^[1-9][0-9]{0,18}$/.test(page.observed_at_ns))
  ) throw new Error('交换机 LLDP 读取范围已变化或响应无效')
}
