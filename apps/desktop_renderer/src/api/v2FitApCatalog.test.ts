import { beforeEach, expect, it, vi } from 'vitest'
import { getFitApCatalogDetail, listFitApCatalog } from './v2FitApCatalog'
const request = vi.hoisted(() => vi.fn())
vi.mock('./client', () => ({ apiRequest: request }))
const scope = { siteId: '8', launchId: 'a'.repeat(32), acId: '1' }
const ap = { entity_kind: 'FIT_AP' as const, fit_ap_id: 1, ac_id: 1, name: 'AP 同号', retired: false }
beforeEach(() => { request.mockReset() })
it('keeps same-number AC/AP identity separate and sends only the typed path', async () => {
  request.mockResolvedValue({ site_id: 8, launch_id: scope.launchId, items: [ap], next_after_fit_ap_id: 1 })
  await listFitApCatalog(scope, new AbortController().signal)
  expect(request.mock.calls[0][0]).toBe(`/api/v2/integer/catalog/acs/1/fit-aps?site_id=8&requested_launch_id=${scope.launchId}`)
  request.mockResolvedValue({ site_id: 8, launch_id: scope.launchId, ...ap })
  await getFitApCatalogDetail(scope, '1', new AbortController().signal)
  expect(request.mock.calls[1][0]).toContain('/acs/1/fit-aps/1?')
  expect(request.mock.calls.every(([url]) => !url.includes('/devices/'))).toBe(true)
})
it.each([{ ac_id: 2 }, { entity_kind: 'DEVICE' }, { device_id: 1 }, { address_id: 2 }, { fit_ap_id: 2 }])(
  'rejects wrong ownership/type/identity %j', async patch => {
    request.mockResolvedValue({ site_id: 8, launch_id: scope.launchId, ...ap, ...patch })
    await expect(getFitApCatalogDetail(scope, '1', new AbortController().signal)).rejects.toThrow()
  },
)
it('rejects duplicate or backward pages, wrong scope and cursor', async () => {
  for (const patch of [{ items: [ap, ap] }, { next_after_fit_ap_id: 2 }, { launch_id: 'b'.repeat(32) }, { site_id: 9 }]) {
    request.mockResolvedValue({ site_id: 8, launch_id: scope.launchId, items: [ap], next_after_fit_ap_id: null, ...patch })
    await expect(listFitApCatalog(scope, new AbortController().signal)).rejects.toThrow()
  }
  request.mockResolvedValue({ site_id: 8, launch_id: scope.launchId, items: [ap], next_after_fit_ap_id: null })
  await expect(listFitApCatalog(scope, new AbortController().signal, 1)).rejects.toThrow()
})

it('preserves 404 as unknown without ordinary-device fallback', async () => {
 const missing = Object.assign(new Error('missing'), { status: 404 }); request.mockRejectedValue(missing)
 await expect(listFitApCatalog(scope, new AbortController().signal)).rejects.toBe(missing)
 await expect(getFitApCatalogDetail(scope, '1', new AbortController().signal)).rejects.toBe(missing)
 expect(request).toHaveBeenCalledTimes(2)
 expect(request.mock.calls.every(([url]) => url.includes('/catalog/acs/1/fit-aps'))).toBe(true)
})
it('freezes scope while awaiting the response', async () => {
 let resolve!: (value: unknown) => void
 request.mockImplementation(() => new Promise(done => { resolve = done }))
 const mutable = { ...scope }; const pending = listFitApCatalog(mutable, new AbortController().signal)
 mutable.acId = '2'; resolve({ site_id: 8, launch_id: scope.launchId, items: [ap], next_after_fit_ap_id: null })
 await expect(pending).resolves.toMatchObject({ items: [ap] })
})
it('rejects invalid input before requesting', async () => {
 for (const change of [{ siteId: '0' }, { acId: '01' }, { launchId: 'x' }]) {
  await expect(listFitApCatalog({ ...scope, ...change }, new AbortController().signal)).rejects.toThrow()
 }
 expect(request).not.toHaveBeenCalled()
})

it.each([401, 404, 409, 503])('preserves A202 HTTP %s without an empty-page success', async status => {
 const reason = Object.assign(new Error('A202 contract rejection'), { status })
 request.mockRejectedValue(reason)
 await expect(listFitApCatalog(scope, new AbortController().signal)).rejects.toBe(reason)
 await expect(getFitApCatalogDetail(scope, '1', new AbortController().signal)).rejects.toBe(reason)
 expect(request).toHaveBeenCalledTimes(2)
})
it('accepts the A202 retired and large integer page without changing entity identity', async () => {
 const big = '9007199254740993'
 const rows = [{ ...ap, fit_ap_id: 3, retired: true }, { ...ap, fit_ap_id: big, name: 'big' }]
 request.mockResolvedValue({ site_id: 8, launch_id: scope.launchId, items: rows, next_after_fit_ap_id: null })
 await expect(listFitApCatalog(scope, new AbortController().signal, 1)).resolves.toMatchObject({ items: rows })
 expect(request.mock.calls[0][0]).toContain('after_fit_ap_id=1')
})
it('freezes detail identity scope while awaiting the original response', async () => {
 let resolve!: (value: unknown) => void
 request.mockImplementation(() => new Promise(done => { resolve = done }))
 const mutable = { ...scope }; const pending = getFitApCatalogDetail(mutable, '1', new AbortController().signal)
 mutable.siteId = '9'; mutable.acId = '2'; mutable.launchId = 'b'.repeat(32)
 resolve({ site_id: 8, launch_id: scope.launchId, ...ap })
 await expect(pending).resolves.toMatchObject(ap)
})
