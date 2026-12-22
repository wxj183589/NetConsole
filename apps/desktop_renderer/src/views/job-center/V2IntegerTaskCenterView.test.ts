// @vitest-environment happy-dom

import { ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getIntegerUnattendedTasks: vi.fn(),
  stopIntegerUnattended: vi.fn(),
  getRuntimeConfig: vi.fn(),
  confirm: vi.fn(),
}))

vi.mock('../../api/v2IntegerUnattended', () => ({
  getIntegerUnattendedTasks: mocks.getIntegerUnattendedTasks,
  stopIntegerUnattended: mocks.stopIntegerUnattended,
}))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: mocks.getRuntimeConfig }))
vi.mock('../../components/feedback/useConfirm', () => ({ useConfirm: () => ({ confirm: mocks.confirm }) }))
vi.mock('../../api/client', () => ({ apiErrorDetail: (cause: unknown) => ({ message: cause instanceof Error ? cause.message : '' }) }))
vi.mock('../../components/NcStatusTag.vue', () => ({ default: { props: ['status', 'label'], template: '<span>{{ label }}</span>' } }))
vi.mock('../../views/settings/DailyRestartPanel.vue', () => ({ default: { template: '<div />' } }))

import V2IntegerTaskCenterView from './V2IntegerTaskCenterView.vue'

const scope = { siteId: '41', launchId: 'a'.repeat(32) }

describe('V2IntegerTaskCenterView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getRuntimeConfig.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: scope })
    mocks.getIntegerUnattendedTasks.mockResolvedValue({
      model: 'netconsole-v2-integer', schema_version: 1, site_id: scope.siteId, launch_id: scope.launchId,
      state: 'OPEN', availability: 'PARTIAL', terminal_for_launch: false, aggregate_start_available: false,
      owners: {
        quick_ping: { configured: true, state: 'COMPLETED', drain: 'NOT_PROBED' },
        heartbeat: { configured: true, state: 'RUNNING', drain: 'UNCONFIRMED' },
        syslog: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
        fit_ap_optical: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
        switch_lldp: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      },
      coverage: 'CURRENT_HOST_BOUND_ONLY',
      quick_ping_task: {
        status: 'READ',
        task: { task_id: '9', session_id: '10', persisted_state: 'COMPLETED', fact_evidence: 'VERIFIED', verified_facts: 3 },
      },
      other_runs: [{ owner: 'heartbeat', identity_origin: 'HOST_BOUND_RUN', run_id: '11', session_id: null, tasks_binding: 'NOT_LINKED' }],
    })
    mocks.confirm.mockResolvedValue(true)
  })

  it('loads the trusted integer scope and shows only real Quick Ping task evidence', async () => {
    const wrapper = mount(V2IntegerTaskCenterView, {
      global: {
        stubs: {
          'el-button': true,
          'el-alert': true,
        },
        provide: {},
      },
    })
    await flushPromises()

    expect(mocks.getIntegerUnattendedTasks).toHaveBeenCalledWith(scope)
    expect(wrapper.text()).toContain('Quick Ping')
    expect(wrapper.text()).toContain('结果已验证')
    expect(wrapper.text()).not.toContain('任务 ID')
    expect(wrapper.text()).not.toContain(scope.launchId)
    expect(wrapper.text()).toContain('Heartbeat')
    wrapper.unmount()
  })
})
