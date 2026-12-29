// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getV2CollectionHistory: vi.fn(),
  getV2CollectionHistoryRawEvidence: vi.fn(),
  getV2CollectionTaskStatus: vi.fn(),
}))
vi.mock('../../api/v2CollectionHistory', () => api)
import AcResourceBatchEvidence from './AcResourceBatchEvidence.vue'

const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
const item = {
  ac_id: '9007199254740994', address_id: '9007199254740995', role: 'BACKUP' as const, address: '192.0.2.9', name: 'AC backup',
  state: 'observed' as const, reason: null, task_id: '71', session_id: '81', fact_count: 3, raw_receipt_sha256: 'b'.repeat(64),
}
const historyItem = {
  task_id: item.task_id, session_id: item.session_id, site_id: scope.siteId, operation: 'AC_FIT_AP_RESOURCES' as const,
  source_id: '2', generation_id: '3', device_id: item.ac_id, address_id: item.address_id, role: item.role,
  observed_at_ns: '91', outcome: 'OBSERVED' as const, fact_count: item.fact_count, raw_receipt_sha256: item.raw_receipt_sha256,
  raw_file_id: 'c'.repeat(32), receipt_file_id: 'd'.repeat(32), raw_locator: 'ac_fit_ap_resources/session-81/1.raw',
}
const status = { site_id: scope.siteId, launch_id: scope.launchId, task_id: item.task_id, session_id: item.session_id, operation: 'AC_FIT_AP_RESOURCES' as const,
  state: 'COMPLETED' as const, outcome: 'OBSERVED' as const, fact_count: item.fact_count, completed_at_ns: '91' }
const history = () => ({ site_id: scope.siteId, launch_id: scope.launchId, operation: 'AC_FIT_AP_RESOURCES' as const, device_id: item.ac_id, address_id: item.address_id,
  evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX' as const, items: [historyItem] })

afterEach(() => Object.values(api).forEach(mock => mock.mockReset()))

it('checks the exact AC, address, role, task, session and receipt in History before reading batch Raw', async () => {
  api.getV2CollectionTaskStatus.mockResolvedValue(status)
  api.getV2CollectionHistory.mockResolvedValue(history())
  api.getV2CollectionHistoryRawEvidence.mockResolvedValue(new TextEncoder().encode('{"display wlan ap all":"verified"}'))
  const wrapper = mount(AcResourceBatchEvidence, { props: { ...scope, batchId: 'e'.repeat(32), item, stateLabel: '已确认' } })
  await flushPromises()

  expect(api.getV2CollectionTaskStatus).toHaveBeenCalledOnce()
  expect(api.getV2CollectionHistory).toHaveBeenCalledWith({
    ...scope, operation: 'AC_FIT_AP_RESOURCES', deviceId: item.ac_id, addressId: item.address_id,
    collectionId: item.session_id, taskId: item.task_id, role: 'BACKUP',
  }, { limit: 20, signal: expect.any(AbortSignal) })
  expect(api.getV2CollectionHistoryRawEvidence).toHaveBeenCalledWith(
    scope, item.task_id, item.raw_receipt_sha256, expect.any(AbortSignal),
  )
  expect(wrapper.get('[data-testid="native-ac-batch-evidence-output"]').text()).toBe('verified')
  wrapper.unmount()
})

it('does not read Raw when the exact History row has another role', async () => {
  api.getV2CollectionTaskStatus.mockResolvedValue(status)
  api.getV2CollectionHistory.mockResolvedValue({ ...history(), items: [{ ...historyItem, role: 'PRIMARY' }] })
  const wrapper = mount(AcResourceBatchEvidence, { props: { ...scope, batchId: 'e'.repeat(32), item, stateLabel: '已确认' } })
  await flushPromises()

  expect(wrapper.get('[role="alert"]').text()).toContain('与本次批次记录不一致')
  expect(api.getV2CollectionHistoryRawEvidence).not.toHaveBeenCalled()
  wrapper.unmount()
})

it.each(['confirmed', 'pending', 'wrong task', 'wrong receipt', 'missing receipt'] as const)(
  'uses the original failed batch Raw only after exact drain readback (%s)', async scenario => {
    const failed = { ...item, state: 'failed' as const, fact_count: null,
      raw_receipt_sha256: scenario === 'missing receipt' ? null : item.raw_receipt_sha256 }
    api.getV2CollectionTaskStatus.mockResolvedValue({ ...status, fact_count: null,
      state: scenario === 'pending' ? 'DRAIN_UNCONFIRMED' : 'FAILED',
      outcome: scenario === 'pending' ? 'DRAIN_UNCONFIRMED' : 'FAILED' })
    api.getV2CollectionHistory.mockResolvedValue({ ...history(), items: [{ ...historyItem, outcome: 'FAILED', fact_count: null,
      task_id: scenario === 'wrong task' ? '72' : item.task_id,
      raw_receipt_sha256: scenario === 'wrong receipt' ? 'd'.repeat(64) : item.raw_receipt_sha256 }] })
    api.getV2CollectionHistoryRawEvidence.mockResolvedValue(new TextEncoder().encode('{"display wlan ap all":"original failed Raw"}'))
    const wrapper = mount(AcResourceBatchEvidence, { props: { ...scope, batchId: 'e'.repeat(32), item: failed, stateLabel: '失败' } })
    try {
      await flushPromises()
      if (scenario === 'confirmed') {
        expect(api.getV2CollectionHistoryRawEvidence).toHaveBeenCalledWith(scope, item.task_id, item.raw_receipt_sha256, expect.any(AbortSignal))
        expect(wrapper.get('[data-testid="native-ac-batch-evidence-output"]').text()).toBe('original failed Raw')
      } else {
        expect(api.getV2CollectionHistoryRawEvidence).not.toHaveBeenCalled()
      }
    } finally {
      wrapper.unmount()
    }
  },
)
