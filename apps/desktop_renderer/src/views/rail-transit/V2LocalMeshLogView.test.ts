// @vitest-environment happy-dom

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  inspect: vi.fn(),
  runtime: { hostType: 'electron', integerPersistentReadOnly: { siteId: '41', launchId: 'a'.repeat(32) } },
}))
vi.mock('../../api/v2LocalMeshLog', () => ({ inspectLocalMeshLog: mocks.inspect }))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: () => mocks.runtime }))

import { setActiveSiteContext } from '../../stores/siteContext'
import V2LocalMeshLogView from './V2LocalMeshLogView.vue'

const readable = {
  preview: '日志内容', verification: 'COMPUTED_RAW_SHA256', preview_truncated: false,
  preview_observation_count: 0, preview_issue_count: 0, observations: [],
}

async function choose(wrapper: VueWrapper, file?: File) {
  const field = wrapper.get('input[type="file"]')
  Object.defineProperty(field.element, 'files', { value: file ? [file] : [], configurable: true })
  await field.trigger('change')
}

describe('V2 local MR log preview', () => {
  beforeEach(() => {
    mocks.inspect.mockReset()
    setActiveSiteContext({ site_id: '41' })
  })

  it('does not read on chooser cancel and displays a readable preview without making observations', async () => {
    const wrapper = mount(V2LocalMeshLogView)
    await choose(wrapper)
    expect(mocks.inspect).not.toHaveBeenCalled()
    const file = new File(['test'], 'mr.log')
    await choose(wrapper, file)
    expect(mocks.inspect).not.toHaveBeenCalled()
    mocks.inspect.mockResolvedValue(readable)
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(mocks.inspect).toHaveBeenCalledWith(mocks.runtime.integerPersistentReadOnly, file, '', expect.any(AbortSignal))
    expect(wrapper.text()).toContain('mr.log')
    expect(wrapper.get('pre').text()).toBe('日志内容')
    expect(wrapper.text()).toContain('预览内未识别到链路观测')
    wrapper.unmount()
  })

  it('aborts a cancelled read and drops a late result before showing the next file', async () => {
    const wrapper = mount(V2LocalMeshLogView)
    let finish!: (value: typeof readable) => void
    mocks.inspect.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    await choose(wrapper, new File(['old'], 'mr.log'))
    await wrapper.get('form').trigger('submit')
    const signal: AbortSignal = mocks.inspect.mock.calls[0][3]
    await wrapper.get('button[type="button"]').trigger('click')
    expect(signal.aborted).toBe(true)
    await choose(wrapper, new File(['new'], 'mr.log'))
    finish(readable)
    await flushPromises()
    expect(wrapper.find('pre').exists()).toBe(false)
    mocks.inspect.mockRejectedValueOnce(new Error('损坏的 GZIP'))
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toBe('损坏的 GZIP')
    expect(wrapper.find('pre').exists()).toBe(false)
    wrapper.unmount()
  })
})
