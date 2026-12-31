// @vitest-environment happy-dom

import { flushPromises } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { effectScope } from 'vue'
import { useDeviceInventory } from './useDeviceInventory'

const api = vi.hoisted(() => ({
  list: vi.fn(), detail: vi.fn(), organizations: vi.fn(),
}))

vi.mock('../../api/v2DeviceInventory', () => ({
  listIntegerInventory: api.list,
  getIntegerInventoryDetail: api.detail,
}))
vi.mock('../../api/v2IntegerCatalog', () => ({
  listIntegerCatalogOrganizations: api.organizations,
}))

const launchId = 'a'.repeat(32)
const page = (name: string) => ({
  site_id: '8', launch_id: launchId, items: [{ device_id: '17', name, kind: 'switch', retired: false, org_id: null }],
  has_more: false, next_cursor: null,
})

afterEach(() => vi.resetAllMocks())

describe('useDeviceInventory refresh failure handling', () => {
  it('rejects AP rows before ordinary display, counts or batch selection can consume them', async () => {
    api.organizations.mockResolvedValue({ site_id: '8', launch_id: launchId, items: [], has_more: false, next_cursor: null })
    api.list.mockResolvedValue({ ...page('AP'), items: [{ ...page('AP').items[0], kind: 'fit_ap' }] })
    const scope = effectScope()
    let inventory!: ReturnType<typeof useDeviceInventory>
    scope.run(() => { inventory = useDeviceInventory({ expectedSiteId: '8', expectedLaunchId: launchId }) })
    await flushPromises()
    expect(inventory.rows.value).toEqual([])
    expect(inventory.error.value).toContain('已拒绝混用')
    expect(api.detail).not.toHaveBeenCalled()
    scope.stop()
  })
  it('keeps the last verified device page when a reset refresh fails', async () => {
    api.organizations.mockResolvedValue({ site_id: '8', launch_id: launchId, items: [], has_more: false, next_cursor: null })
    api.list.mockResolvedValue(page('verified-device'))
    const scope = effectScope()
    let inventory!: ReturnType<typeof useDeviceInventory>
    scope.run(() => { inventory = useDeviceInventory({ expectedSiteId: '8', expectedLaunchId: launchId }) })
    await flushPromises()
    expect(inventory.rows.value).toEqual(page('verified-device').items)

    api.list.mockRejectedValueOnce(new Error('temporary inventory failure'))
    await inventory.load(true)
    await flushPromises()

    expect(inventory.rows.value).toEqual(page('verified-device').items)
    expect(inventory.error.value).toBe('temporary inventory failure')
    scope.stop()
  })
})
