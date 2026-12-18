// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import GroundExecutionModes from './GroundExecutionModes.vue'
import GroundUnattendedEntry from './GroundUnattendedEntry.vue'
import { SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'

const api = vi.hoisted(() => ({ modes: vi.fn(), start: vi.fn() }))
vi.mock('../../api/groundUnattended', () => ({ getGroundExecutionModes: api.modes, startGroundMode: api.start }))
const options = { global: { stubs: {
  RouterLink: { template: '<a><slot /></a>' },
  ElButton: { props: ['disabled'], template: '<button :disabled="disabled"><slot /></button>' },
} } }
const modes = { site_id: 'test-site', modes: [
  { mode: 'STANDARD', available: false, reason: '传统调度已关闭' },
  { mode: 'COLLECT_ONLY', available: false, reason: '未接入' },
  { mode: 'OFFLINE_REPLAY', available: true, reason: '' },
] }

describe('existing Ground route mode selection', () => {
  beforeEach(() => { api.modes.mockResolvedValue(modes); api.start.mockResolvedValue({ state: 'COMPLETED', message: '离线完成' }) })
  afterEach(() => { vi.resetAllMocks() })
  it('mounts only the light mode panel on the execution route', async () => {
    const wrapper = mount(GroundUnattendedEntry, { ...options, props: { initialTab: 'execution' } })
    await vi.waitFor(() => expect(wrapper.text()).toContain('test-site'))
    expect(wrapper.findComponent(GroundExecutionModes).exists()).toBe(true)
    // Entire legacy controls workspace (and therefore its polling lifecycle) is absent.
    expect(wrapper.find('.ground-page').exists()).toBe(false)
    wrapper.unmount()
  })
  it('never downgrades unsupported raw-only to standard; sends selected replay with its site', async () => {
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    const select = wrapper.get('select')
    await select.setValue('COLLECT_ONLY')
    expect(wrapper.text()).toContain('未接入')
    expect(wrapper.get('button').element.disabled).toBe(true)
    api.start.mockResolvedValueOnce({
      state: 'COMPLETED', message: '离线完成', mode: 'OFFLINE_REPLAY',
      progress: { received: 3, persisted: 3, parsed: 3, projected: 3, failed: 0, duplicate_raw_receipts: 0, last_issue: null },
    })
    await select.setValue('OFFLINE_REPLAY')
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(api.start).toHaveBeenCalledTimes(1)
    expect(api.start).toHaveBeenCalledWith('OFFLINE_REPLAY', 'test-site')
    expect(wrapper.text()).toContain('离线完成')
    expect(wrapper.text()).toContain('已核验原始回执3')
    expect(wrapper.text()).not.toContain('已确认持久化')
    wrapper.unmount()
  })
  it('invalidates old-site capability on site switch even when discovery fails', async () => {
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    await wrapper.get('select').setValue('OFFLINE_REPLAY')
    api.modes.mockRejectedValueOnce(new Error('局点不可用'))
    window.dispatchEvent(new Event(SITE_CONTEXT_CHANGED_EVENT))
    await flushPromises()
    expect(wrapper.text()).toContain('局点不可用')
    expect(wrapper.get('button').element.disabled).toBe(true)
    expect(api.start).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
