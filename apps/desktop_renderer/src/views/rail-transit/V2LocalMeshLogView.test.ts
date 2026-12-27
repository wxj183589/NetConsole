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
  preview_search: 'INITIAL', next_preview_offset: null, raw_sha256: 'a'.repeat(64), content_sha256: 'b'.repeat(64),
  preview_observation_count: 0, preview_issue_count: 0, preview_events: [], observations: [],
  scan: { complete_clock_blocks: 0, invalid_active_snapshots: 0, zero_count_rows: 0, oversize_clock_blocks: 0 },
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
    expect(wrapper.text()).toContain('本次未能检查完整采样时间块，无法判断是否有有效链路')
    wrapper.unmount()
  })

  it('reports zero-link evidence separately from a readable block with no usable link rows', async () => {
    const wrapper = mount(V2LocalMeshLogView)
    await choose(wrapper, new File(['test'], 'mr.log'))
    mocks.inspect.mockResolvedValueOnce({ ...readable, scan: { ...readable.scan, complete_clock_blocks: 1 } })
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('已检查 1 个完整采样时间块')
    expect(wrapper.text()).toContain('已检查的采样块中没有可用的链路记录')
    expect(wrapper.text()).not.toContain('LinkCnt=0')

    mocks.inspect.mockResolvedValueOnce({ ...readable, preview: 'Active … LinkCnt=0',
      scan: { ...readable.scan, complete_clock_blocks: 2, invalid_active_snapshots: 1, zero_count_rows: 1 } })
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('pre').text()).toContain('LinkCnt=0')
    expect(wrapper.text()).toContain('主链 LinkCnt=0，排除 1 个快照')
    expect(wrapper.text()).toContain('另有 1 条 LinkCnt=0 槽位未计入观测')
    expect(wrapper.find('tbody').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows only source-bound events returned for the checked preview blocks', async () => {
    const wrapper = mount(V2LocalMeshLogView)
    await choose(wrapper, new File(['test'], 'mr.log'))
    mocks.inspect.mockResolvedValueOnce({
      ...readable, preview_observation_count: 2,
      preview_events: [{ event_type: 'ACTIVE_SWITCH', radio: 1, previous_sample_time: '2025-12-03T10:12:33',
        current_sample_time: '2025-12-03T10:12:34', observed_window_ms: 1000, from_peer_mac: '30f5-277a-5a2f',
        to_peer_mac: '30f5-277a-5a30', source_line_number: 9 }],
    })
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[data-testid="mesh-preview-events"]').text()).toContain('主链切换')
    expect(wrapper.get('[data-testid="mesh-preview-events"]').text()).toContain('30f5-277a-5a30')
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

  it('searches only on demand using the selected File and keeps its previous preview at EOF', async () => {
    const wrapper = mount(V2LocalMeshLogView)
    const file = new File(['test'], 'mr.log.gz')
    const first = { ...readable, next_preview_offset: 0, preview_truncated: true }
    mocks.inspect.mockResolvedValueOnce(first)
    await choose(wrapper, file)
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(mocks.inspect).toHaveBeenCalledTimes(1)

    mocks.inspect.mockResolvedValueOnce({
      ...readable, next_preview_offset: 200,
      verification: 'MATCHED_EXPECTED_RAW_SHA256', preview_search: 'FOUND', preview: '后续采样块',
      preview_observation_count: 1,
      scan: { ...readable.scan, complete_clock_blocks: 2, invalid_active_snapshots: 1 },
      observations: [{ line: 5, sample_time: '2025-12-03T10:12:34', radio: 1, peer_mac: '30f5-277a-5a2f' }],
    })
    await wrapper.get('button[type="button"]').trigger('click')
    await flushPromises()
    expect(mocks.inspect).toHaveBeenNthCalledWith(2, mocks.runtime.integerPersistentReadOnly, file,
      first.raw_sha256, expect.any(AbortSignal), 0)
    expect(wrapper.get('pre').text()).toBe('后续采样块')
    expect(wrapper.get('tbody tr').text()).toContain('30f5-277a-5a2f')
    expect(wrapper.text()).toContain('主链 LinkCnt=0，排除 1 个快照')

    mocks.inspect.mockResolvedValueOnce({ ...readable, preview: '', preview_search: 'EOF_WITHOUT_OBSERVATIONS',
      scan: { ...readable.scan, complete_clock_blocks: 1, zero_count_rows: 1, oversize_clock_blocks: 2 } })
    await wrapper.get('button[type="button"]').trigger('click')
    await flushPromises()
    expect(mocks.inspect).toHaveBeenNthCalledWith(3, mocks.runtime.integerPersistentReadOnly, file,
      first.raw_sha256, expect.any(AbortSignal), 200)
    expect(wrapper.get('[role="status"]').text()).toContain('查找已到文件末尾')
    expect(wrapper.get('[role="status"]').text()).toContain('另有 1 条 LinkCnt=0 槽位未计入观测')
    expect(wrapper.get('[role="status"]').text()).toContain('跳过 2 个超过预览上限的采样块')
    expect(wrapper.get('pre').text()).toBe('后续采样块')
    expect(wrapper.find('button[type="button"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
