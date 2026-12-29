import { describe, expect, it, vi } from 'vitest'
import { createIntegerCatalogOrganization, updateIntegerCatalogOrganization } from './v2OrganizationInventory'

const request = vi.hoisted(() => vi.fn())
vi.mock('./client', () => ({ apiRequest: request }))

describe('native organization creation', () => {
  it('dispatches one exact integer organization POST without coalescing', async () => {
    const payload = {
      name: 'Station', kind: 'station' as const, parent_id: '9007199254740993',
      expected_parent: { name: 'West', kind: 'other', parent_id: '9007199254740994' },
    }
    const receipt = { site_id: 7, launch_id: 'a'.repeat(32), org_id: 9 }
    request.mockResolvedValue(receipt)
    expect(await createIntegerCatalogOrganization('7', receipt.launch_id, payload)).toEqual(receipt)
    expect(request).toHaveBeenCalledTimes(1)
    expect(request).toHaveBeenCalledWith('/api/v2/integer/catalog/organizations?site_id=7&requested_launch_id=' + receipt.launch_id,
      { method: 'POST', body: JSON.stringify(payload), coalesce: false })
  })
  it('dispatches one exact existing-organization PUT preserving full integer precision and nullable parent', async () => {
    request.mockClear()
    const id = '9007199254740999'
    const receipt = { site_id: '9007199254740997', launch_id: 'a'.repeat(32), org_id: id }
    const payload = { name: 'Moved station', parent_id: null, expected_name: 'Station', expected_kind: 'station', expected_parent_id: '7' }
    request.mockResolvedValue(receipt)
    expect(await updateIntegerCatalogOrganization(receipt.site_id, id, payload)).toEqual(receipt)
    expect(request).toHaveBeenCalledTimes(1)
    expect(request).toHaveBeenCalledWith('/api/v2/integer/catalog/organizations/9007199254740999?site_id=9007199254740997',
      { method: 'PUT', body: JSON.stringify(payload), coalesce: false })
  })

})
