// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import AcFitApCatalog from './AcFitApCatalog.vue'
import { getFitApManagementAddresses } from '../../api/v2FitApManagementAddresses'
vi.mock('../../api/v2FitApManagementAddresses', () => ({ getFitApManagementAddresses: vi.fn() }))
import { getFitApCatalogDetail, listFitApCatalog } from '../../api/v2FitApCatalog'
vi.mock('../../api/v2FitApSubresources', () => ({ listFitApSubresources: vi.fn().mockRejectedValue(new Error('unavailable')) }))
vi.mock('../../api/v2FitApCatalog', () => ({ getFitApCatalogDetail: vi.fn(), listFitApCatalog: vi.fn() }))
const scope = { siteId: '8', launchId: 'a'.repeat(32), acId: '1' }
const ap = { entity_kind: 'FIT_AP' as const, fit_ap_id: 1, ac_id: 1, name: 'AP 同号', retired: false }
function render() {
  return mount(AcFitApCatalog, { props: { scope }, global: { stubs: {
    ElButton: { props: ['disabled'], template: '<button :disabled="disabled"><slot /></button>' },
    NcDataTable: { props: ['data'], template: '<div><div v-for="row in data"><slot name="cell-name" :row="row" /></div></div>' },
    NcFloatingWindow: { template: '<section><slot /></section>' },
  } } })
}
beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(getFitApManagementAddresses).mockResolvedValue({ site_id:8, ac_id:1, fit_ap_id:1, launch_id:scope.launchId, entity_kind:'FIT_AP', items:[] })
  vi.mocked(listFitApCatalog).mockResolvedValue({ site_id: 8, launch_id: scope.launchId, items: [ap], next_after_fit_ap_id: null })
})
it('opens AP by AC plus AP, never by ordinary device identity', async () => {
  vi.mocked(getFitApCatalogDetail).mockResolvedValue({ site_id: 8, launch_id: scope.launchId, ...ap })
  const wrapper = render(); await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === ap.name)!.trigger('click'); await flushPromises()
  expect(getFitApCatalogDetail).toHaveBeenCalledWith(scope, '1', expect.any(AbortSignal))
  expect(getFitApManagementAddresses).toHaveBeenCalledWith(scope, '1', expect.any(AbortSignal))
  expect(wrapper.get('[data-testid="fit-ap-management-addresses"]').text()).toContain('尚未登记独立')
  expect(wrapper.get('[data-testid="fit-ap-entity-detail"]').text()).toContain('FIT_AP')
  expect(wrapper.text()).toContain('等待对应的类型化业务接口')
  wrapper.unmount()
})
it('aborts stale AP detail on AC switch and does not display prior AC data', async () => {
  let resolve!: (value: any) => void
  vi.mocked(getFitApCatalogDetail).mockReturnValue(new Promise(done => { resolve = done }))
  const wrapper = render(); await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === ap.name)!.trigger('click')
  const signal = vi.mocked(getFitApCatalogDetail).mock.calls[0]![2]
  await wrapper.setProps({ scope: { ...scope, acId: '2' } }); await flushPromises()
  expect(signal.aborted).toBe(true)
  resolve({ site_id: 8, launch_id: scope.launchId, ...ap }); await flushPromises()
  expect(wrapper.find('[data-testid="fit-ap-entity-detail"]').exists()).toBe(false)
  wrapper.unmount()
})
it('pages with AP cursor only and clears old results on a failed page', async () => {
  vi.mocked(listFitApCatalog).mockResolvedValueOnce({ site_id: 8, launch_id: scope.launchId, items: [ap], next_after_fit_ap_id: 1 })
    .mockRejectedValueOnce(new Error('unavailable'))
  const wrapper = render(); await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '下一页 AP')!.trigger('click'); await flushPromises()
  expect(listFitApCatalog).toHaveBeenLastCalledWith(scope, expect.any(AbortSignal), 1)
  expect(wrapper.text()).toContain('未知不代表没有 AP')
  expect(wrapper.findAll('button').some(button => button.text() === ap.name)).toBe(false)
  expect(getFitApCatalogDetail).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('keeps missing capability unknown rather than a successful empty page', async () => {
 vi.mocked(listFitApCatalog).mockRejectedValue(Object.assign(new Error('missing'), { status: 404 }))
 const wrapper = render(); await flushPromises()
 expect(wrapper.get('[role="alert"]').text()).toContain('未知不代表没有 AP')
 expect(wrapper.text()).not.toContain('本页暂无已登记 FIT-AP')
 expect(getFitApCatalogDetail).not.toHaveBeenCalled(); wrapper.unmount()
})

it.each([401, 409, 503])('keeps A202 status %s unknown and clears prior results', async status => {
 vi.mocked(listFitApCatalog).mockRejectedValue(Object.assign(new Error('A202 unavailable'), { status }))
 const wrapper = render(); await flushPromises()
 expect(wrapper.get('[role="alert"]').text()).toContain('未知不代表没有 AP')
 expect(wrapper.find('[data-testid="fit-ap-entity-detail"]').exists()).toBe(false)
 expect(getFitApCatalogDetail).not.toHaveBeenCalled(); wrapper.unmount()
})
