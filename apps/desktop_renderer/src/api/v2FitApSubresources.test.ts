import { beforeEach, expect, it, vi } from 'vitest'
import { apiRequest } from './client'
import { listFitApSubresources } from './v2FitApSubresources'
vi.mock('./client', () => ({ apiRequest: vi.fn() }))
const scope = { siteId: '1', acId: '1', launchId: 'b'.repeat(32) }
const page = { site_id: 1, ac_id: 1, fit_ap_id: 1, launch_id: scope.launchId, entity_kind: 'FIT_AP', resource_kind: 'radios', items: [1, '9007199254740993'], next_after_id: null }
beforeEach(() => vi.resetAllMocks())
it('uses exact AC/AP and preserves large integer IDs', async () => {
 vi.mocked(apiRequest).mockResolvedValue(page)
 expect(await listFitApSubresources(scope, '1', 'radios', new AbortController().signal)).toEqual(page)
 expect(vi.mocked(apiRequest).mock.calls[0]![0]).toContain('/acs/1/fit-aps/1/subresources/radios?')
})
it.each([{ ac_id:2 }, { fit_ap_id:2 }, { site_id:2 }, { launch_id:'c'.repeat(32) }, { entity_kind:'DEVICE' }, { resource_kind:'wlans' }, { items:[1,1] }, { items:[2,1] }, { items:[0] }, { next_after_id:99 }, { device_id:1 }])('rejects mismatched identity/order %j', async change => {
 vi.mocked(apiRequest).mockResolvedValue({ ...page, ...change })
 await expect(listFitApSubresources(scope, '1', 'radios', new AbortController().signal)).rejects.toThrow()
})
it('does not fall back when capability is missing', async () => {
 vi.mocked(apiRequest).mockRejectedValue(new Error('503'))
 await expect(listFitApSubresources(scope, '1', 'radios', new AbortController().signal)).rejects.toThrow('503')
 expect(apiRequest).toHaveBeenCalledTimes(1)
})
