import type { IntegerWireId } from './v2IntegerCatalog'

export interface SwitchPortInventoryScope {
  siteId: IntegerWireId
  launchId: string
  deviceId: IntegerWireId
  addressId: IntegerWireId
}

export interface SwitchPortInventoryItem {
  interface_name: string
  link_status?: string | null
  protocol_status?: string | null
  description?: string | null
  speed?: string | null
  duplex?: string | null
  interface_type?: string | null
  port_status?: string | null
  pvid?: string | null
  vlan?: string | null
  ip_address?: string | null
  mac_address?: string | null
  status?: string | null
  module_model?: string | null
  module_serial_number?: string | null
  module_vendor?: string | null
  wavelength?: string | null
  transmission_distance?: string | null
  connector_type?: string | null
  temperature?: string | null
  voltage?: string | null
  bias_current?: string | null
  rx_power?: string | null
  tx_power?: string | null
  rx_low_alarm?: string | null
  rx_high_alarm?: string | null
  rx_low_warning?: string | null
  rx_high_warning?: string | null
  tx_low_alarm?: string | null
  tx_high_alarm?: string | null
  tx_low_warning?: string | null
  tx_high_warning?: string | null
  neighbor_sysname?: string | null
  neighbor_interface?: string | null
  neighbor_mac?: string | null
  neighbor_ip?: string | null
}

export interface SwitchPortInventoryPage {
  site_id: IntegerWireId
  launch_id: string
  device_id: IntegerWireId
  address_id: IntegerWireId
  status: 'absent' | 'observed'
  observed_at_ns: string | null
  evidence: string | null
  items: SwitchPortInventoryItem[]
}

const ID_RE = /^[1-9][0-9]{0,18}$/
const SHA256_RE = /^[0-9a-f]{64}$/
const PORT_FIELDS = new Set([
  'interface_name', 'link_status', 'protocol_status', 'description', 'speed', 'duplex',
  'interface_type', 'port_status', 'pvid', 'vlan', 'ip_address', 'mac_address', 'status',
  'module_model', 'module_serial_number', 'module_vendor', 'wavelength', 'transmission_distance',
  'connector_type', 'temperature', 'voltage', 'bias_current', 'rx_power', 'tx_power',
  'rx_low_alarm', 'rx_high_alarm', 'rx_low_warning', 'rx_high_warning', 'tx_low_alarm',
  'tx_high_alarm', 'tx_low_warning', 'tx_high_warning', 'neighbor_sysname', 'neighbor_interface',
  'neighbor_mac', 'neighbor_ip',
])

function exactId(value: unknown): string {
  if (typeof value === 'number' && Number.isSafeInteger(value) && value > 0) return String(value)
  if (typeof value === 'string' && ID_RE.test(value) && BigInt(value) <= 9223372036854775807n) return value
  throw new Error('交换机端口整数身份无效')
}

function scopeParams(scope: SwitchPortInventoryScope): URLSearchParams {
  if (!/^[a-f0-9]{32}$/.test(scope.launchId)) throw new Error('交换机端口启动范围无效')
  return new URLSearchParams({
    site_id: exactId(scope.siteId), requested_launch_id: scope.launchId,
    device_id: exactId(scope.deviceId), address_id: exactId(scope.addressId),
  })
}

export function switchPortInventoryPath(scope: SwitchPortInventoryScope): string {
  return `/api/v2/integer/catalog/switch-port-inventory?${scopeParams(scope)}`
}

function assertScope(scope: SwitchPortInventoryScope, value: SwitchPortInventoryPage): void {
  if (!value || exactId(value.site_id) !== exactId(scope.siteId) || value.launch_id !== scope.launchId
    || exactId(value.device_id) !== exactId(scope.deviceId) || exactId(value.address_id) !== exactId(scope.addressId)) {
    throw new Error('交换机端口读取范围已变化或响应无效')
  }
}

export function assertSwitchPortInventoryPage(
  scope: SwitchPortInventoryScope, value: SwitchPortInventoryPage,
): void {
  assertScope(scope, value)
  if (!['absent', 'observed'].includes(value.status) || !Array.isArray(value.items) || value.items.length > 1000) {
    throw new Error('交换机端口 Current 快照无效')
  }
  if (value.status === 'absent') {
    if (value.observed_at_ns !== null || value.evidence !== null || value.items.length !== 0) {
      throw new Error('缺失的交换机端口 Current 快照包含事实')
    }
    return
  }
  if (typeof value.observed_at_ns !== 'string' || typeof value.evidence !== 'string' || !SHA256_RE.test(value.evidence)) {
    throw new Error('交换机端口 Current 快照证据无效')
  }
  try { exactId(value.observed_at_ns) } catch { throw new Error('交换机端口 Current 快照证据无效') }
  for (const item of value.items) {
    if (!item || typeof item !== 'object' || typeof item.interface_name !== 'string'
      || !item.interface_name || item.interface_name.length > 80) {
      throw new Error('交换机端口事实缺少有效接口名')
    }
    for (const [key, field] of Object.entries(item)) {
      if (!PORT_FIELDS.has(key) || (field !== null && typeof field !== 'string')
        || (typeof field === 'string' && field.length > 1024)) {
        throw new Error('交换机端口事实包含无效属性')
      }
    }
  }
}
