import { describe, expect, it } from 'vitest'
import {
  assertSwitchLldpCollectionResult, assertSwitchLldpCollectionStatus, switchLldpCollectionPath, switchLldpPath,
} from './v2SwitchLldpScope'
import type { SwitchLldpCollectionResult } from './v2SwitchLldpScope'

const scope = {
  siteId: '9007199254740993', launchId: 'a'.repeat(32),
  deviceId: '9007199254740995', addressId: '9007199254740997',
}
const identity = {
  site_id: scope.siteId, launch_id: scope.launchId, device_id: scope.deviceId, address_id: scope.addressId,
}

describe('switch LLDP exact collection wire contract', () => {
  it('uses exact wide integer IDs, no address/credential or page query on POST', () => {
    const url = new URL(switchLldpCollectionPath(scope), 'http://127.0.0.1')
    expect(url.pathname).toBe('/api/v2/integer/catalog/switch-lldp/collect')
    expect(Object.fromEntries(url.searchParams)).toEqual({
      site_id: scope.siteId, requested_launch_id: scope.launchId, device_id: scope.deviceId, address_id: scope.addressId,
    })
    expect(switchLldpCollectionPath(scope, true)).toContain('/collect/status?')
    expect(switchLldpPath(scope)).toContain('limit=40')
    expect(() => switchLldpCollectionPath({ ...scope, deviceId: Number(scope.deviceId) })).toThrow()
  })

  it('rejects scope drift, unsafe IDs and nonboolean status', () => {
    const valid = { ...identity, collection_available: true }
    expect(() => assertSwitchLldpCollectionStatus(scope, valid)).not.toThrow()
    expect(() => assertSwitchLldpCollectionStatus(scope, { ...valid, address_id: Number(scope.addressId) })).toThrow()
    expect(() => assertSwitchLldpCollectionStatus(scope, { ...valid, launch_id: 'b'.repeat(32) })).toThrow()
    expect(() => assertSwitchLldpCollectionStatus(scope, { ...valid, collection_available: 1 as unknown as boolean })).toThrow()
  })

  it('distinguishes verified zero from raw-only failure, and rejects count or session mismatch', () => {
    const zero: SwitchLldpCollectionResult = { ...identity, session_id: '9007199254740999', status: 'observed', count: 0 }
    const raw: SwitchLldpCollectionResult = { ...identity, session_id: 12, status: 'raw_only', count: null, reason: 'parse_failed' }
    expect(() => assertSwitchLldpCollectionResult(scope, zero)).not.toThrow()
    expect(() => assertSwitchLldpCollectionResult(scope, raw)).not.toThrow()
    for (const invalid of [
      { ...raw, count: 0 }, { ...zero, count: -1 }, { ...zero, count: 1001 },
      { ...zero, session_id: Number(zero.session_id) }, { ...raw, reason: 'unknown' },
      { ...zero, device_id: '9007199254740996' },
    ]) expect(() => assertSwitchLldpCollectionResult(scope, invalid as SwitchLldpCollectionResult)).toThrow()
  })
})
