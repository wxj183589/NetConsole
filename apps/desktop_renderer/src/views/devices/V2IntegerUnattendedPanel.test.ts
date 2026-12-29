// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { ApiRequestError } from '../../api/client'
import type { IntegerUnattendedStatus } from '../../api/v2IntegerUnattended'

const mocks = vi.hoisted(() => ({ getIntegerUnattendedStatus: vi.fn(), getIntegerUnattendedTasks: vi.fn(), stopIntegerUnattended: vi.fn() }))
vi.mock('../../api/v2IntegerUnattended', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/v2IntegerUnattended')>(), ...mocks,
}))
import Panel from './V2IntegerUnattendedPanel.vue'

const props = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
const absent = { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' } as const
const open: IntegerUnattendedStatus = {
  model: 'netconsole-v2-integer', schema_version: 1, site_id: props.siteId, launch_id: props.launchId,
  state: 'OPEN', availability: 'PARTIAL', terminal_for_launch: false, aggregate_start_available: false,
  owners: {
    syslog: { configured: true, state: 'RUNNING', drain: 'NOT_PROBED' },
    quick_ping: absent, heartbeat: absent, fit_ap_optical: absent, switch_lldp: absent,
    switch_port_inventory: absent, ac_fit_ap_resources: absent, mr_mesh_link: absent, ac_mesh_link: absent, config_snapshot: absent, device_diagnostic: absent,
  },
}
const pending: IntegerUnattendedStatus = {
  ...open, state: 'DRAIN_PENDING', terminal_for_launch: true,
  owners: { ...open.owners, syslog: { configured: true, state: 'RUNNING', drain: 'UNCONFIRMED' } },
}
const drained: IntegerUnattendedStatus = {
  ...pending, state: 'DRAINED',
  owners: { ...open.owners, syslog: { configured: true, state: 'STOPPED', drain: 'DRAINED' } },
}
const failed: IntegerUnattendedStatus = {
  ...pending, state: 'DRAIN_FAILED',
  owners: { ...open.owners, syslog: { configured: true, state: 'UNAVAILABLE', drain: 'FINALIZATION_FAILED' } },
}
afterEach(() => Object.values(mocks).forEach(mock => mock.mockReset()))

it('observes without auto-start, requires confirmation and distinguishes pending from a confirmed drain', async () => {
  mocks.getIntegerUnattendedStatus.mockResolvedValue(open)
  mocks.stopIntegerUnattended.mockResolvedValueOnce(pending).mockResolvedValueOnce(drained)
  const wrapper = mount(Panel, { props })
  await flushPromises()
  expect(mocks.getIntegerUnattendedStatus).toHaveBeenCalledExactlyOnceWith(props, expect.any(AbortSignal))
  expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
  expect(wrapper.get('[data-testid="unattended-state"]').text()).toContain('仅部分所有者已绑定')
  expect(wrapper.get('[data-testid="unattended-owner-heartbeat"]').text()).toContain('未绑定')
  expect(wrapper.get('[data-testid="unattended-owner-syslog"]').text()).toContain('运行中')
  await wrapper.get('[data-testid="unattended-stop"]').trigger('click')
  expect(wrapper.get('[role="group"]').text()).toContain('不能在本会话重新启动')
  await wrapper.get('[data-testid="unattended-cancel"]').trigger('click')
  expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
  await wrapper.get('[data-testid="unattended-stop"]').trigger('click')
  await wrapper.get('[data-testid="unattended-confirm"]').trigger('click')
  await flushPromises()
  expect(mocks.stopIntegerUnattended).toHaveBeenCalledExactlyOnceWith(props, expect.any(AbortSignal))
  expect(wrapper.get('[data-testid="unattended-state"]').text()).toContain('排空尚未确认')
  expect(wrapper.get('[data-testid="unattended-owner-syslog"]').text()).toContain('未确认排空')
  expect(mocks.getIntegerUnattendedStatus).toHaveBeenCalledTimes(1)
  await wrapper.get('[data-testid="unattended-stop"]').trigger('click')
  await wrapper.get('[data-testid="unattended-confirm"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[data-testid="unattended-state"]').text()).toContain('已确认所有已绑定的所有者排空')
  expect(wrapper.get('[data-testid="unattended-stop"]').element).toHaveProperty('disabled', true)
  wrapper.unmount()
})

it('reads status exactly once after terminal HTTP 503, never reissues the mutating POST or reports success', async () => {
  mocks.getIntegerUnattendedStatus.mockResolvedValueOnce(open).mockResolvedValueOnce(failed)
  mocks.stopIntegerUnattended.mockRejectedValueOnce(new ApiRequestError('finalization failed', 503))
  const wrapper = mount(Panel, { props })
  await flushPromises()
  await wrapper.get('[data-testid="unattended-stop"]').trigger('click')
  await wrapper.get('[data-testid="unattended-confirm"]').trigger('click')
  await flushPromises()
  expect(mocks.stopIntegerUnattended).toHaveBeenCalledTimes(1)
  expect(mocks.getIntegerUnattendedStatus).toHaveBeenCalledTimes(2)
  expect(wrapper.get('[role="alert"]').text()).toContain('不得认定为成功归档')
  expect(wrapper.get('[data-testid="unattended-owner-syslog"]').text()).toContain('持久化收尾失败')
  expect(wrapper.get('[data-testid="unattended-stop"]').element).toHaveProperty('disabled', true)
  wrapper.unmount()
})

it('clears stale scope and aborts a pending stop without letting its late response update the new site', async () => {
  let resolveStop!: (value: IntegerUnattendedStatus) => void
  mocks.getIntegerUnattendedStatus.mockResolvedValueOnce(open).mockResolvedValueOnce({
    ...open, site_id: '9007199254740994', launch_id: 'b'.repeat(32),
    state: 'EMPTY', availability: 'EMPTY', owners: { ...open.owners, syslog: absent },
  })
  mocks.stopIntegerUnattended.mockImplementationOnce(() => new Promise(resolve => { resolveStop = resolve }))
  const wrapper = mount(Panel, { props })
  await flushPromises()
  await wrapper.get('[data-testid="unattended-stop"]').trigger('click')
  await wrapper.get('[data-testid="unattended-confirm"]').trigger('click')
  const signal = mocks.stopIntegerUnattended.mock.calls[0]![1] as AbortSignal
  await wrapper.setProps({ siteId: '9007199254740994', launchId: 'b'.repeat(32) })
  await flushPromises()
  expect(signal.aborted).toBe(true)
  resolveStop(drained)
  await flushPromises()
  expect(wrapper.get('[data-testid="unattended-state"]').text()).toContain('没有已绑定')
  expect(wrapper.get('[data-testid="unattended-stop"]').element).toHaveProperty('disabled', true)
  wrapper.unmount()
})

it('only reads Tasks on demand and never equates an unverified persisted state or Host-bound run with completion', async () => {
  mocks.getIntegerUnattendedStatus.mockResolvedValue(open)
  mocks.getIntegerUnattendedTasks.mockResolvedValue({
    ...open, coverage: 'CURRENT_HOST_BOUND_ONLY',
    quick_ping_task: { status: 'READ', task: {
      task_id: 1, session_id: 2, persisted_state: 'COMPLETED',
      fact_evidence: 'UNCONFIRMED', verified_facts: null,
    } },
    other_runs: [{ owner: 'syslog', identity_origin: 'HOST_BOUND_RUN', run_id: 3, session_id: 4, tasks_binding: 'READ', tasks: [
      { task_id: 5, session_id: 6, operation: 'SYSLOG', state: 'RAW_ONLY', outcome: 'RAW_ONLY', fact_count: 1 },
    ] }],
  })
  const wrapper = mount(Panel, { props })
  await flushPromises()
  expect(mocks.getIntegerUnattendedTasks).not.toHaveBeenCalled()
  await wrapper.get('[data-testid="unattended-tasks"]').trigger('click')
  await flushPromises()
  expect(mocks.getIntegerUnattendedTasks).toHaveBeenCalledExactlyOnceWith(props, expect.any(AbortSignal))
  expect(wrapper.get('[data-testid="unattended-task-evidence"]').text()).toContain('Tasks 库状态：COMPLETED')
  expect(wrapper.get('[role="alert"]').text()).toContain('不得视为完成')
  expect(wrapper.get('[data-testid="unattended-task-evidence"]').text()).toContain('已关联实际 Tasks 记录')
  expect(wrapper.get('[data-testid="unattended-task-evidence"]').text()).toContain('Task 5')
  expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
  await wrapper.get('[data-testid="unattended-refresh"]').trigger('click')
  await flushPromises()
  expect(wrapper.find('[data-testid="unattended-task-evidence"]').exists()).toBe(false)
  wrapper.unmount()
})

it('keeps verified status and task evidence when a later read fails', async () => {
  const tasks = {
    ...open, coverage: 'CURRENT_HOST_BOUND_ONLY' as const,
    quick_ping_task: { status: 'READ' as const, task: {
      task_id: 11, session_id: 12, persisted_state: 'COMPLETED' as const,
      fact_evidence: 'VERIFIED' as const, verified_facts: 3 as const,
    } },
    other_runs: [],
  }
  mocks.getIntegerUnattendedStatus.mockResolvedValue(open)
  mocks.getIntegerUnattendedTasks.mockResolvedValueOnce(tasks).mockRejectedValueOnce(new Error('temporary task read failure'))
  const wrapper = mount(Panel, { props })
  await flushPromises()

  await wrapper.get('[data-testid="unattended-tasks"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[data-testid="unattended-task-evidence"]').text()).toContain('Task ID：11')

  await wrapper.get('[data-testid="unattended-tasks"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('当前状态不可用')
  expect(wrapper.get('[data-testid="unattended-task-evidence"]').text()).toContain('Task ID：11')
  expect(wrapper.get('[data-testid="unattended-state"]').text()).toContain('仅部分所有者已绑定')
  wrapper.unmount()
})

it('shows a finite queued owner as waiting and never as a running collection', async () => {
  mocks.getIntegerUnattendedStatus.mockResolvedValue({
    ...open, owners: { ...open.owners, switch_lldp: { configured: true, state: 'QUEUED', drain: 'NOT_PROBED' } },
  })
  const wrapper = mount(Panel, { props })
  await flushPromises()
  const owner = wrapper.get('[data-testid="unattended-owner-switch_lldp"]')
  expect(owner.text()).toContain('等待调度（未启动）')
  expect(owner.text()).not.toContain('运行中')
  wrapper.unmount()
})
