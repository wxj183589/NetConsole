// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { getAcFitApConnectionHistoryPage, type AcFitApConnectionHistoryPage } from '../../api/v2AcFitApConnectionHistory'
import AcFitApConnectionHistory from './AcFitApConnectionHistory.vue'

vi.mock('../../api/v2AcFitApConnectionHistory', () => ({ getAcFitApConnectionHistoryPage: vi.fn() }))
vi.mock('../../api/v2CollectionHistory', () => ({ getV2CollectionTaskStatus: vi.fn() }))
vi.mock('../../platform/runtime', () => ({ downloadBackendResource: vi.fn() }))

const target = {
  siteId: '1', launchId: 'a'.repeat(32), acId: '2', addressId: '3', role: 'PRIMARY' as const,
  address: '192.0.2.13', apMac: '001122334455',
}
const scope = { site_id: '1', launch_id: target.launchId, ac_id: '2', address_id: '3', role: 'PRIMARY' as const,
  address: target.address, ap_mac: target.apMac, from_ns: '0', before_ns: '100000' }
const observation = (taskId: string, stamp: string, name: string) => ({
  task_id: taskId, session_id: String(Number(taskId) + 100), observed_at_ns: stamp, reason: null,
  raw_receipt_sha256: 'a'.repeat(64), fact_count: 1,
  record: { ap_name: name, apid: '7', state: 'Run', ip: '192.0.2.41', device_time: '12-28 15:00:01' },
})
const page = (rows: ReturnType<typeof observation>[], next_cursor: AcFitApConnectionHistoryPage['next_cursor']): AcFitApConnectionHistoryPage => ({
  ...scope, observations: rows, next_cursor,
})

function mountHistory() {
  return mount(AcFitApConnectionHistory, {
    props: { target, apName: 'AP-01', acName: 'AC-01' },
    global: {
      stubs: {
        'el-dialog': { template: '<div><slot /></div>' },
        'el-button': defineComponent({
          emits: ['click'],
          setup(_, { emit, slots }) { return () => h('button', { onClick: () => emit('click') }, slots.default?.()) },
        }),
        'el-alert': { props: ['title'], template: '<div>{{ title }}</div>' },
      },
    },
  })
}

describe('FIT-AP connection history consumer', () => {
  it('keeps only the active backend page instead of accumulating all history rows', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(86_400_000)
    vi.mocked(getAcFitApConnectionHistoryPage).mockReset()
      .mockResolvedValueOnce(page([observation('10', '1000', 'AP-01')], { observed_at_ns: '1000', task_id: '10' }))
      .mockResolvedValueOnce(page([observation('11', '2000', 'AP-01-next')], null))
    const wrapper = mountHistory()
    try {
      await flushPromises()
      expect(wrapper.findAll('tbody tr')).toHaveLength(1)
      expect(wrapper.text()).toContain('AP-01')
      await wrapper.get('.history-pagination button').trigger('click')
      await flushPromises()
      expect(getAcFitApConnectionHistoryPage).toHaveBeenCalledTimes(2)
      expect(vi.mocked(getAcFitApConnectionHistoryPage).mock.calls[1]?.[1]).toMatchObject({
        after: { observed_at_ns: '1000', task_id: '10' },
      })
      expect(wrapper.findAll('tbody tr')).toHaveLength(1)
      expect(wrapper.text()).toContain('AP-01-next')
      expect(wrapper.text()).not.toContain('AP-01 /')
    } finally {
      wrapper.unmount()
      vi.restoreAllMocks()
    }
  })

  it('retains the last valid page when a continuation request fails', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(86_400_000)
    vi.mocked(getAcFitApConnectionHistoryPage).mockReset()
      .mockResolvedValueOnce(page([observation('10', '1000', 'AP-01')], { observed_at_ns: '1000', task_id: '10' }))
      .mockRejectedValueOnce(new Error('temporary history failure'))
    const wrapper = mountHistory()
    try {
      await flushPromises()
      await wrapper.get('.history-pagination button').trigger('click')
      await flushPromises()
      expect(wrapper.findAll('tbody tr')).toHaveLength(1)
      expect(wrapper.text()).toContain('AP-01')
      expect(wrapper.text()).toContain('读取 FIT-AP 连接记录历史失败')
      expect(wrapper.find('.history-pagination button').exists()).toBe(true)
    } finally {
      wrapper.unmount()
      vi.restoreAllMocks()
    }
  })
})
