type IntegerWireId = number | string

export interface SwitchLldpScope {
  siteId: IntegerWireId
  launchId: string
  deviceId: IntegerWireId
  addressId: IntegerWireId
}

export type SwitchLldpAssociation = {
  state: 'MAPPED'
  device_id: IntegerWireId
  address_id: IntegerWireId
  role: 'PRIMARY' | 'BACKUP'
} | {
  state: 'UNMAPPED' | 'AMBIGUOUS' | 'MISSING_IP' | 'INVALID_IP'
  device_id: null
  address_id: null
  role: null
}

export interface SwitchLldpPage {
  site_id: IntegerWireId
  launch_id: string
  device_id: IntegerWireId
  address_id: IntegerWireId
  status: 'absent' | 'observed'
  observed_at_ns: string | null
  evidence: string | null
  next_cursor: string | null
  association_basis?: 'CURRENT_STATIC_MANAGEMENT_ADDRESS'
  neighbor_associations?: SwitchLldpAssociation[]
  items: {
    local_interface: string
    neighbor_interface?: string | null
    neighbor_mac?: string | null
    neighbor_ip?: string | null
    neighbor_sysname?: string | null
  }[]
}

export interface SwitchLldpCollectionStatus {
  site_id: IntegerWireId
  launch_id: string
  device_id: IntegerWireId
  address_id: IntegerWireId
  collection_available: boolean
}

type SwitchCollectionIdentity = Omit<SwitchLldpCollectionStatus, 'collection_available'> & {
  session_id: IntegerWireId
}
export type SwitchLldpCollectionResult = SwitchCollectionIdentity & (
  { status: 'observed'; count: number }
  | { status: 'raw_only'; count: null; reason: 'cancelled' | 'parse_failed' | 'not_published' }
)

function exactId(value: unknown): string {
  if (typeof value === 'number' && Number.isSafeInteger(value) && value > 0) return String(value)
  if (typeof value === 'string' && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n) {
    return value
  }
  throw new Error('交换机 LLDP 整数身份无效')
}

function scopeParams(scope: SwitchLldpScope): URLSearchParams {
  if (!/^[a-f0-9]{32}$/.test(scope.launchId)) throw new Error('交换机 LLDP 启动范围无效')
  return new URLSearchParams({
    site_id: exactId(scope.siteId), requested_launch_id: scope.launchId,
    device_id: exactId(scope.deviceId), address_id: exactId(scope.addressId),
  })
}

function assertScope(scope: SwitchLldpScope, response: Omit<SwitchLldpCollectionStatus, 'collection_available'>): void {
  if (!response || exactId(response.site_id) !== exactId(scope.siteId) || response.launch_id !== scope.launchId
    || exactId(response.device_id) !== exactId(scope.deviceId) || exactId(response.address_id) !== exactId(scope.addressId)) {
    throw new Error('交换机 LLDP 范围已变化或响应无效')
  }
}

export function switchLldpCollectionPath(scope: SwitchLldpScope, status = false): string {
  return `/api/v2/integer/catalog/switch-lldp/collect${status ? '/status' : ''}?${scopeParams(scope)}`
}

export function assertSwitchLldpCollectionStatus(scope: SwitchLldpScope, value: SwitchLldpCollectionStatus): void {
  assertScope(scope, value)
  if (typeof value.collection_available !== 'boolean') throw new Error('交换机 LLDP 采集授权状态无效')
}

export function assertSwitchLldpCollectionResult(scope: SwitchLldpScope, value: SwitchLldpCollectionResult): void {
  assertScope(scope, value)
  exactId(value.session_id)
  if (
    value.status === 'observed'
      ? !Number.isSafeInteger(value.count) || value.count < 0 || value.count > 1000
      : value.status !== 'raw_only' || value.count !== null
        || !['cancelled', 'parse_failed', 'not_published'].includes(value.reason)
  ) throw new Error('交换机 LLDP 采集结果无效')
}

const LIMIT = 40
const CURSOR = /^[a-f0-9]{64}:[1-9][0-9]{0,2}$/

export function switchLldpPath(scope: SwitchLldpScope, cursor?: string): string {
  const params = scopeParams(scope)
  params.set('limit', String(LIMIT))
  if (cursor !== undefined) params.set('cursor', cursor)
  return `/api/v2/integer/catalog/switch-lldp?${params}`
}

export function assertSwitchLldpPage(scope: SwitchLldpScope, page: SwitchLldpPage, cursor?: string): void {
  assertScope(scope, page)
  if (
    !Array.isArray(page.items) || page.items.length > LIMIT
    || page.items.some(item => !item || typeof item.local_interface !== 'string' || !item.local_interface)
    || (page.next_cursor !== null && (
      typeof page.next_cursor !== 'string' || !CURSOR.test(page.next_cursor) || page.next_cursor === cursor
    ))
    || (page.status === 'absent'
      ? page.observed_at_ns !== null || page.evidence !== null || page.next_cursor !== null || page.items.length !== 0 || cursor !== undefined
      : page.status !== 'observed' || typeof page.observed_at_ns !== 'string' || !/^[1-9][0-9]{0,18}$/.test(page.observed_at_ns)
        || typeof page.evidence !== 'string' || !/^[a-f0-9]{64}$/.test(page.evidence))
  ) throw new Error('交换机 LLDP 读取范围已变化或响应无效')
  // Older/test-only read results may omit the independent projection. Never
  // manufacture associations from the raw report; reject partially formed data.
  if (page.association_basis === undefined && page.neighbor_associations === undefined) return
  if (page.association_basis !== 'CURRENT_STATIC_MANAGEMENT_ADDRESS'
    || !Array.isArray(page.neighbor_associations) || page.neighbor_associations.length !== page.items.length) {
    throw new Error('交换机 LLDP 当前登记关联范围无效')
  }
  for (const [index, association] of page.neighbor_associations.entries()) {
    if (!association) throw new Error('交换机 LLDP 当前登记关联无效')
    if (association.state === 'MAPPED') {
      exactId(association.device_id)
      exactId(association.address_id)
      if (!['PRIMARY', 'BACKUP'].includes(association.role) || !page.items[index]?.neighbor_ip) {
        throw new Error('交换机 LLDP 当前管理地址关联无效')
      }
    } else if (!['UNMAPPED', 'AMBIGUOUS', 'MISSING_IP', 'INVALID_IP'].includes(association.state)
      || association.device_id !== null || association.address_id !== null || association.role !== null) {
      throw new Error('交换机 LLDP 当前登记关联无效')
    }
  }
}
