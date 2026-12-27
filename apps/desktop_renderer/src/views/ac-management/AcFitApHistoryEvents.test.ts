// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { getAcFitApHistoryEventPage, type AcFitApHistoryEventPage } from '../../api/v2AcFitApHistoryEvents'
import AcFitApHistoryEvents from './AcFitApHistoryEvents.vue'

vi.mock('../../api/v2AcFitApHistoryEvents', () => ({ getAcFitApHistoryEventPage: vi.fn() }))
vi.mock('element-plus', async (importOriginal) => {
  const actual = await importOriginal<typeof import('element-plus')>()
  return { ...actual, ElMessage: { error: vi.fn() } }
})

const first: AcFitApHistoryEventPage = {
  model: 'netconsole-v2-ac-fit-ap-history-events', schema_version: 1, site_id: '1', launch_id: 'a'.repeat(32),
  ac_id: '2', address_id: '3', from_ns: '1780000000000', before_ns: '1780086400000',
  coverage: 'COMMITTED_COMPLETE_AC_RESOURCE_FACTS_WITH_RAW_RECEIPTS',
  projection: 'EXPLICIT_APID_STATE_CHANGES_ONLY_ABSENCE_IS_NOT_OFFLINE', scanned_snapshots: 2,
  events: [], unresolved: [{ task_id: '30', apid: '8', reason: 'SOURCE_GENERATION_OR_TARGET_CHANGED' }],
  has_more: true, next_cursor: { observed_at_ns: '1780040000000', task_id: '31' },
}
const second = { ...first, scanned_snapshots: 1, unresolved: [], has_more: false, next_cursor: null }

describe('AC FIT-AP history events consumer', () => {
  it('retains the page window, accumulates pagination, and shows unresolved lineage', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(1780086400000)
    vi.mocked(getAcFitApHistoryEventPage).mockResolvedValueOnce(first).mockResolvedValueOnce(second)
    const wrapper = mount(AcFitApHistoryEvents, {
      props: { siteId: 1, launchId: 'a'.repeat(32), acId: 2, addressId: 3 },
      global: { stubs: { 'el-button': defineComponent({ emits: ['click'], setup(_, { emit }) { return () => h('button', { onClick: () => emit('click') }) } }), 'el-dialog': { template: '<div><slot /></div>' }, 'el-table': { template: '<div><slot /></div>' }, 'el-table-column': true, 'el-alert': true }, directives: { loading: () => undefined } },
    })
    await wrapper.get('[data-testid=ac-fit-ap-history-events-open]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('SOURCE_GENERATION_OR_TARGET_CHANGED')
    await wrapper.get('.event-actions button').trigger('click')
    await flushPromises()
    expect(getAcFitApHistoryEventPage).toHaveBeenCalledTimes(2)
    expect(vi.mocked(getAcFitApHistoryEventPage).mock.calls[1]?.[1]).toMatchObject({ fromNs: 1780000000000, beforeNs: 1780086400000, after: first.next_cursor })
    expect(wrapper.text()).toContain('已读取 3 个完整快照')
    wrapper.unmount()
    vi.restoreAllMocks()
  })

  it('aborts an in-flight request when AC target changes', async () => {
    let signal: AbortSignal | undefined
    vi.mocked(getAcFitApHistoryEventPage).mockImplementation((_target, options) => {
      signal = options?.signal
      return new Promise(() => undefined)
    })
    const wrapper = mount(AcFitApHistoryEvents, {
      props: { siteId: 1, launchId: 'a'.repeat(32), acId: 2, addressId: 3 },
      global: { stubs: { 'el-button': defineComponent({ emits: ['click'], setup(_, { emit }) { return () => h('button', { onClick: () => emit('click') }) } }), 'el-dialog': true }, directives: { loading: () => undefined } },
    })
    await wrapper.get('[data-testid=ac-fit-ap-history-events-open]').trigger('click')
    await flushPromises()
    await wrapper.setProps({ acId: '4' })
    expect(signal?.aborted).toBe(true)
    wrapper.unmount()
  })

  it('shows a readable failure and clears loading after a failed request', async () => {
    vi.mocked(getAcFitApHistoryEventPage).mockRejectedValue(new Error('unavailable'))
    const wrapper = mount(AcFitApHistoryEvents, {
      props: { siteId: 1, launchId: 'a'.repeat(32), acId: 2, addressId: 3 },
      global: { stubs: { 'el-button': defineComponent({ emits: ['click'], setup(_, { emit }) { return () => h('button', { onClick: () => emit('click') }) } }), 'el-dialog': { template: '<div><slot /></div>' }, 'el-alert': { props: ['title'], template: '<div>{{ title }}</div>' } }, directives: { loading: () => undefined } },
    })
    await wrapper.get('[data-testid=ac-fit-ap-history-events-open]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('AC FIT-AP 状态历史读取失败')
    expect(wrapper.find('[data-testid=ac-fit-ap-history-events-open]').exists()).toBe(true)
    wrapper.unmount()
  })
})
