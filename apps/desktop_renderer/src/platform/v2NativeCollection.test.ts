import { describe, expect, it } from 'vitest'
import { hasV2NativeCollectionScope } from './v2NativeCollection'

describe('V2 native collection scope', () => {
  const scopes = [
    { operation: 'fit-ap' as const, deviceId: '41', addressId: '43' },
    { operation: 'switch-lldp' as const, deviceId: '51', addressId: '53' },
  ]

  it('requires the exact approved operation and integer target pair', () => {
    expect(hasV2NativeCollectionScope(scopes, { operation: 'fit-ap', deviceId: '41', addressId: '43' })).toBe(true)
    expect(hasV2NativeCollectionScope(scopes, { operation: 'fit-ap', deviceId: '41', addressId: '53' })).toBe(false)
    expect(hasV2NativeCollectionScope(scopes, { operation: 'switch-lldp', deviceId: '41', addressId: '43' })).toBe(false)
    expect(hasV2NativeCollectionScope(undefined, { operation: 'fit-ap', deviceId: '41', addressId: '43' })).toBe(false)
  })
})
