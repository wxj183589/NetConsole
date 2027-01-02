// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { getAcFitApConnectionHistoryPage, type AcFitApConnectionHistoryPage } from '../../api/v2AcFitApConnectionHistory'
import { apiRequest } from '../../api/client'
import type { V2CollectionTaskStatus } from '../../api/v2CollectionHistory'
import { downloadBackendResource } from '../../platform/runtime'
import AcFitApConnectionHistory from './AcFitApConnectionHistory.vue'

vi.mock('../../api/v2AcFitApConnectionHistory', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/v2AcFitApConnectionHistory')>(),
  getAcFitApConnectionHistoryPage: vi.fn(),
}))
vi.mock('../../api/client', () => ({ apiRequest: vi.fn() }))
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
const page = (rows: AcFitApConnectionHistoryPage['observations'], next_cursor: AcFitApConnectionHistoryPage['next_cursor']): AcFitApConnectionHistoryPage => ({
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
      .mockResolvedValueOnce(page([{ ...observation('10', '1000', 'AP-01'), fit_ap_id: '9223372036854775807' }],
        { observed_at_ns: '1000', task_id: '10' }))
      .mockResolvedValueOnce(page([observation('11', '2000', 'AP-01-next')], null))
    const wrapper = mountHistory()
    try {
      await flushPromises()
      expect(wrapper.findAll('tbody tr')).toHaveLength(1)
      expect(wrapper.get('tbody tr').text()).toContain('AP-01 / 7 · FIT-AP ID 9223372036854775807')
      expect(wrapper.get('tbody tr').text()).toContain('12-28 15:00:01')
      await wrapper.get('.history-pagination button').trigger('click')
      await flushPromises()
      expect(getAcFitApConnectionHistoryPage).toHaveBeenCalledTimes(2)
      expect(vi.mocked(getAcFitApConnectionHistoryPage).mock.calls[1]?.[1]).toMatchObject({
        after: { observed_at_ns: '1000', task_id: '10' },
      })
      expect(wrapper.findAll('tbody tr')).toHaveLength(1)
      expect(wrapper.text()).toContain('AP-01-next')
      expect(wrapper.text()).not.toContain('AP-01 /')
      expect(wrapper.get('tbody tr').text()).not.toContain('FIT-AP ID')
    } finally {
      wrapper.unmount()
      vi.restoreAllMocks()
    }
  })

  it('checks persisted Tasks without a live collection owner and cancels the stale Raw check on page changes', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(86_400_000)
    const first = observation('10', '1000', 'AP-01')
    const next = { ...observation('11', '2000', 'AP-01'), reason: 'CONNECTION_RECORD_NOT_CAPTURED',
      record: null, raw_receipt_sha256: 'b'.repeat(64) }
    const cursor = { observed_at_ns: '1000', task_id: '10' }
    const firstStatus: V2CollectionTaskStatus = { site_id: target.siteId, launch_id: target.launchId,
      task_id: first.task_id, session_id: first.session_id, operation: 'AC_FIT_AP_RESOURCES', state: 'COMPLETED',
      outcome: 'OBSERVED', fact_count: first.fact_count, completed_at_ns: first.observed_at_ns }
    const persistedTask = ({ site_id, launch_id, ...task }: V2CollectionTaskStatus) => ({
      site_id: Number(site_id), launch_id, task: { ...task, task_id: Number(task.task_id),
        session_id: Number(task.session_id), completed_at_ns: Number(task.completed_at_ns) },
    })
    let completeFirstCheck!: (reply: ReturnType<typeof persistedTask>) => void
    const load = vi.mocked(getAcFitApConnectionHistoryPage).mockReset().mockResolvedValueOnce(page([first], cursor))
      .mockRejectedValueOnce(new Error('temporary history failure')).mockResolvedValueOnce(page([next], null))
    const readTask = vi.mocked(apiRequest).mockReset().mockImplementation(path => {
      if (path.startsWith('/api/v2/integer/tasks/10?')) {
        return new Promise(resolve => { completeFirstCheck = resolve })
      }
      if (path.startsWith('/api/v2/integer/tasks/11?')) {
        return Promise.resolve(persistedTask({ ...firstStatus, task_id: next.task_id, session_id: next.session_id,
          completed_at_ns: next.observed_at_ns }))
      }
      return Promise.reject(new Error('finite collection Tasks readback not approved'))
    })
    const download = vi.mocked(downloadBackendResource).mockReset().mockResolvedValue({ status: 'saved' })
    const wrapper = mountHistory()
    try {
      await flushPromises()
      await wrapper.get('tbody button').trigger('click')
      expect(readTask).toHaveBeenCalledWith(
        '/api/v2/integer/tasks/10?site_id=1&requested_launch_id=' + target.launchId,
        { signal: expect.any(AbortSignal), coalesce: false },
      )
      const firstCheck = readTask.mock.calls[0]?.[1]?.signal
      await wrapper.get('.history-pagination button').trigger('click')
      await flushPromises()
      expect(wrapper.get('tbody tr').text()).toContain('10 / 110')
      expect(wrapper.text()).toContain('第 1 页')
      expect(wrapper.text()).toContain('读取 FIT-AP 连接记录历史失败')
      expect(firstCheck?.aborted).toBe(false)
      expect(download).not.toHaveBeenCalled()

      await wrapper.get('.history-pagination button').trigger('click')
      await flushPromises()
      expect(load.mock.calls.slice(1).map(([, range]) => range.after)).toEqual([cursor, cursor])
      expect(firstCheck?.aborted).toBe(true)
      expect(wrapper.text()).toContain('第 2 页')
      expect(wrapper.get('tbody tr').text()).toContain('当次未采集连接记录')
      expect(download).not.toHaveBeenCalled()

      await wrapper.get('tbody button').trigger('click')
      await flushPromises()
      completeFirstCheck(persistedTask(firstStatus))
      await flushPromises()
      expect(download).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
        apiPath: '/api/v2/integer/tasks/history/11/raw',
        query: { site_id: target.siteId, requested_launch_id: target.launchId, session_id: '111',
          receipt_sha256: next.raw_receipt_sha256 },
      }))
      expect(wrapper.text()).toContain('Raw 已保存。')
    } finally {
      wrapper.unmount()
      vi.restoreAllMocks()
    }
  })
})
