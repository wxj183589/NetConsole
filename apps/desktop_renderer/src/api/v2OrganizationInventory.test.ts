import { describe, expect, it, vi } from 'vitest'
import { createIntegerCatalogOrganization } from './v2OrganizationInventory'

const request = vi.hoisted(() => vi.fn())
vi.mock('./client', () => ({ apiRequest: request }))

describe('native organization creation', () => {
  it('dispatches one exact integer organization POST without coalescing', async () => {
    const payload = { name: 'Station', kind: 'station' as const, parent_org_id: '9007199254740993' }
    const receipt = { site_id: 7, launch_id: 'a'.repeat(32), org_id: 9 }
    request.mockResolvedValue(receipt)
    expect(await createIntegerCatalogOrganization('7', payload)).toEqual(receipt)
    expect(request).toHaveBeenCalledTimes(1)
    expect(request).toHaveBeenCalledWith('/api/v2/integer/catalog/organizations?site_id=7',
      { method: 'POST', body: JSON.stringify(payload), coalesce: false })
  })
})
