// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import Component from './AcFitApSubresources.vue'
import { listFitApSubresources } from '../../api/v2FitApSubresources'
vi.mock('../../api/v2FitApSubresources', () => ({ listFitApSubresources: vi.fn() }))
const scope = { siteId:'1', acId:'1', launchId:'b'.repeat(32) }
const page = { site_id:1, ac_id:1, fit_ap_id:1, launch_id:scope.launchId, entity_kind:'FIT_AP' as const, resource_kind:'radios' as const, items:[1], next_after_id:null }
const render = () => mount(Component, { props:{scope, fitApId:'1'}, global:{stubs:{ElButton:{template:'<button><slot /></button>'}}} })
beforeEach(() => vi.resetAllMocks())
it('displays Static identities without claiming live observations', async () => {
 vi.mocked(listFitApSubresources).mockResolvedValue(page)
 const wrapper = render(); await flushPromises()
 expect(listFitApSubresources).toHaveBeenCalledTimes(2)
 expect(wrapper.text()).toContain('不代表在线')
 expect(wrapper.find('[data-resource-kind="radios"]').text()).toContain('1')
 wrapper.unmount()
})
it('keeps unavailable distinct from successful empty', async () => {
 vi.mocked(listFitApSubresources).mockRejectedValue(new Error('503'))
 const wrapper = render(); await flushPromises()
 expect(wrapper.findAll('[role="alert"]')).toHaveLength(2)
 expect(wrapper.text()).not.toContain('本页无已登记子资源'); wrapper.unmount()
})
it('uses independent cursors and renders a verified empty page', async () => {
 vi.mocked(listFitApSubresources).mockResolvedValueOnce({...page, next_after_id:1})
   .mockResolvedValueOnce({...page, resource_kind:'wlans', items:[]})
   .mockResolvedValueOnce({...page, items:[2], next_after_id:null})
 const wrapper = render(); await flushPromises()
 expect(wrapper.find('[data-resource-kind="wlans"]').text()).toContain('本页无已登记子资源')
 await wrapper.find('[data-resource-kind="radios"]').findAll('button')[1]!.trigger('click'); await flushPromises()
 expect(listFitApSubresources).toHaveBeenLastCalledWith(scope, '1', 'radios', expect.any(AbortSignal), 1)
 expect(wrapper.find('[data-resource-kind="radios"]').text()).toContain('2')
 wrapper.unmount()
})
it('aborts both old requests and rejects late data when AC/AP changes', async () => {
 let resolve!: (value:typeof page) => void
 vi.mocked(listFitApSubresources).mockImplementation(() => new Promise(done => {resolve=done}))
 const wrapper = render(); const calls = vi.mocked(listFitApSubresources).mock.calls.slice()
 await wrapper.setProps({scope:{...scope, acId:'2'}, fitApId:'2'})
 expect(calls.every(call => call[3].aborted)).toBe(true)
 wrapper.unmount(); resolve(page); await flushPromises()
 expect(vi.mocked(listFitApSubresources).mock.calls.every(call => call[3].aborted)).toBe(true)
})
