import { describe, expect, it } from 'vitest'
import {
  assertSwitchLldpCollectionResult, assertSwitchLldpCollectionStatus, assertSwitchLldpPage, switchLldpCollectionPath, switchLldpPath,
} from './v2SwitchLldpScope'
import type { SwitchLldpCollectionResult, SwitchLldpPage } from './v2SwitchLldpScope'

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

it('validates independent current Static association projection beside unchanged reported LLDP rows', () => {
  const page: SwitchLldpPage = {
    ...identity, status: 'observed', observed_at_ns: '100', evidence: 'a'.repeat(64), next_cursor: null,
    items: [{ local_interface: 'GE1', neighbor_ip: '192.0.2.10', neighbor_sysname: 'reported name' }, { local_interface: 'GE2' }],
    association_basis: 'CURRENT_STATIC_MANAGEMENT_ADDRESS',
    neighbor_associations: [
      { state: 'MAPPED', device_id: '9007199254740999', address_id: '9007199254741000', role: 'BACKUP' },
      { state: 'MISSING_IP', device_id: null, address_id: null, role: null },
    ],
  }
  expect(() => assertSwitchLldpPage(scope, page)).not.toThrow()
  expect(page.items[0].neighbor_sysname).toBe('reported name')
  const absent: SwitchLldpPage = { ...identity, status: 'absent', observed_at_ns: null, evidence: null, next_cursor: null, items: [],
    association_basis: 'CURRENT_STATIC_MANAGEMENT_ADDRESS', neighbor_associations: [] }
  expect(() => assertSwitchLldpPage(scope, absent)).not.toThrow()
  expect(() => assertSwitchLldpPage(scope, { ...page, neighbor_associations: [] })).toThrow()
  expect(() => assertSwitchLldpPage(scope, { ...page, association_basis: undefined })).toThrow()
  expect(() => assertSwitchLldpPage(scope, { ...page, evidence: null })).toThrow()
  expect(() => assertSwitchLldpPage(scope, { ...page, evidence: 'invalid' })).toThrow()
  for (const association of [
    { state: 'MAPPED', device_id: 9007199254740999, address_id: 2, role: 'PRIMARY' },
    { state: 'AMBIGUOUS', device_id: 1, address_id: null, role: null },
    { state: 'MAPPED', device_id: 1, address_id: 2, role: null },
  ]) expect(() => assertSwitchLldpPage(scope, { ...page,
    neighbor_associations: [association, page.neighbor_associations![1]] } as SwitchLldpPage)).toThrow()
})
