import { describe, expect, it } from 'vitest'
import {
  assertSwitchPortInventoryPage, switchPortInventoryPath,
} from './v2SwitchPortInventoryScope'

const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32), deviceId: '9007199254740994', addressId: '9007199254740995' }

describe('V2 switch port inventory contract', () => {
  it('uses the exact integer Current route scope', () => {
    const url = new URL('http://127.0.0.1' + switchPortInventoryPath(scope))
    expect(url.pathname).toBe('/api/v2/integer/catalog/switch-port-inventory')
    expect([...url.searchParams.entries()]).toEqual([
      ['site_id', scope.siteId], ['requested_launch_id', scope.launchId],
      ['device_id', scope.deviceId], ['address_id', scope.addressId],
    ])
  })

  it('accepts an observed snapshot and rejects cross-scope or malformed evidence', () => {
    const page = {
      site_id: scope.siteId, launch_id: scope.launchId, device_id: scope.deviceId, address_id: scope.addressId,
      status: 'observed' as const, observed_at_ns: '9007199254740996', evidence: 'b'.repeat(64),
      items: [{ interface_name: 'GigabitEthernet1/0/1', link_status: 'UP', rx_power: '-2.10' }],
    }
    expect(() => assertSwitchPortInventoryPage(scope, page)).not.toThrow()
    expect(() => assertSwitchPortInventoryPage({ ...scope, addressId: '8' }, page)).toThrow('范围')
    expect(() => assertSwitchPortInventoryPage(scope, { ...page, evidence: 'bad' })).toThrow('证据')
  })

  it('keeps absent distinct from an observed empty snapshot', () => {
    const absent = {
      site_id: scope.siteId, launch_id: scope.launchId, device_id: scope.deviceId, address_id: scope.addressId,
      status: 'absent' as const, observed_at_ns: null, evidence: null, items: [],
    }
    expect(() => assertSwitchPortInventoryPage(scope, absent)).not.toThrow()
    expect(() => assertSwitchPortInventoryPage(scope, { ...absent, evidence: 'c'.repeat(64) })).toThrow('缺失')
  })
})
