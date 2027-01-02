import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ getRuntimeConfig: vi.fn(), getPlatformAdapter: vi.fn(), collect: vi.fn() }))
vi.mock('../platform/runtime', () => ({
  getRuntimeConfig: mocks.getRuntimeConfig,
  getPlatformAdapter: mocks.getPlatformAdapter,
}))

import {
  canRequestSwitchPortInventory, requestSwitchPortInventoryCollection,
} from './v2SwitchPortInventory'

describe('V2 switch port native collection adapter', () => {
  beforeEach(() => {
    mocks.getRuntimeConfig.mockReset()
    mocks.getPlatformAdapter.mockReset()
    mocks.collect.mockReset()
  })

  it('requires the exact approved operation and integer target pair', async () => {
    mocks.getRuntimeConfig.mockReturnValue({ v2NativeCollectionScopes: [
      { operation: 'switch-port-inventory', deviceId: '9', addressId: '12' },
    ] })
    mocks.collect.mockResolvedValue({ status: 'observed' })
    mocks.getPlatformAdapter.mockReturnValue({ requestV2NativeCollection: mocks.collect })

    expect(canRequestSwitchPortInventory('9', '12')).toBe(true)
    expect(canRequestSwitchPortInventory('9', '13')).toBe(false)
    expect(await requestSwitchPortInventoryCollection('9', '12')).toEqual({ status: 'observed' })
    expect(mocks.collect).toHaveBeenCalledWith({
      operation: 'switch-port-inventory', deviceId: '9', addressId: '12',
    })
  })

  it('uses ordinary runtime exact integer selection without pre-staged fixed scope', async () => {
    mocks.getRuntimeConfig.mockReturnValue({ v2RuntimeCollectionOperations: ['switch-port-inventory'] })
    mocks.collect.mockResolvedValue({status:'observed'})
    mocks.getPlatformAdapter.mockReturnValue({ requestV2NativeCollection: mocks.collect })
    expect(canRequestSwitchPortInventory('9007199254740995','12')).toBe(true)
    expect(canRequestSwitchPortInventory('0','12')).toBe(false)
    expect(canRequestSwitchPortInventory('9','9223372036854775808')).toBe(false)
    await requestSwitchPortInventoryCollection('9007199254740995','12')
    expect(mocks.collect).toHaveBeenCalledExactlyOnceWith({
      operation:'switch-port-inventory',deviceId:'9007199254740995',addressId:'12',
    })
  })

  it('rejects an unapproved target before crossing the Electron adapter', async () => {
    mocks.getRuntimeConfig.mockReturnValue({ v2NativeCollectionScopes: [
      { operation: 'switch-lldp', deviceId: '9', addressId: '12' },
    ] })
    mocks.getPlatformAdapter.mockReturnValue({ requestV2NativeCollection: mocks.collect })

    await expect(requestSwitchPortInventoryCollection('9', '12')).rejects.toThrow('未获批准')
    expect(mocks.collect).not.toHaveBeenCalled()
  })
})
