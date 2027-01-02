// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi, type Mock } from 'vitest'
import type { IntegerSavedUnattendedPlanResponse, ResidentPlanExecution } from '../../api/v2IntegerUnattended'
import { formatTaskDateTime } from '../../utils/dateTime'
import ResidentPlanManager from './ResidentPlanManager.vue'

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn(), confirm: vi.fn(), downloadBackendResource: vi.fn() }))
vi.mock('../../api/client', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/client')>(), apiRequest: mocks.apiRequest,
}))
vi.mock('../../components/feedback/useConfirm', () => ({ useConfirm: () => ({ confirm: mocks.confirm }) }))
vi.mock('../../platform/runtime', () => ({ downloadBackendResource: mocks.downloadBackendResource }))

const launchId = 'a'.repeat(32)
const originLaunch = 'b'.repeat(32)
const siteId = '733'
const scope = { siteId, launchId }
const revision = 'c'.repeat(64)
const receipt = 'd'.repeat(64)
const syslogRevision = 'e'.repeat(64)
const taskId = '9007199254740993'
const sessionId = '9007199254740994'
const generation = '9007199254740995'
const stamp = '1798614000000000000'
const planPath = '/api/v2/integer/unattended/plan?site_id=733&launch_id=' + launchId
const planBody = (token: string) => JSON.stringify({ expected_revision: revision, action_token: token })
const Button = { props: ['loading', 'disabled'], template: '<button :disabled="disabled"><slot /></button>' }
const view = () => mount(ResidentPlanManager, { props: { scope, refreshKey: 0 }, global: { stubs: { 'el-button': Button } } })

let saved: IntegerSavedUnattendedPlanResponse
let execution: ResidentPlanExecution
let executionReads: Mock<(url: URL, request: unknown) => unknown>
let planChanges: Mock<(path: string, request: unknown) => unknown>
let taskRead: Mock<(url: URL, request: unknown) => unknown>

function historyPage(url: URL, latest = execution) {
  return {
    site_id: url.searchParams.get('site_id'), launch_id: url.searchParams.get('launch_id'),
    plan_generation: url.searchParams.get('plan_generation'), items: [execution], next_cursor: null, unindexed_sources: [],
    ...(url.searchParams.has('include_latest') ? { latest_completed: latest } : {}),
  }
}

beforeEach(() => {
  vi.resetAllMocks()
  saved = {
    model: 'netconsole-v2-integer', schema_version: 1, site_id: Number(siteId), launch_id: launchId,
    schema_ready: true, revision,
    plan: { quick_ping_targets: [], heartbeat_targets: [], syslog: true, period_seconds: null },
    management: {
      state: 'ACTIVE', plan_generation: generation, action_token: 'active-exact',
      can_pause: true, can_resume: false, can_delete: false,
      execution: { last_execution_round: 3, last_execution_time_ns: stamp, next_eligible_time_ns: stamp,
        last_execution_results: [{ owner: 'switch_collection', status: 'COMPLETED' }], members: [] },
    },
  }
  execution = {
    execution_key: '1/SYSLOG/18', plan_generation: generation, activation_sequence: '1', origin_launch_id: originLaunch,
    source: 'SYSLOG', round_number: null, run_id: '17', parent_task_id: null, state: 'PARTIAL',
    started_at_ns: null, completed_at_ns: stamp, failure_reason: 'ORIGINAL_OUTCOME',
    tasks: [{
      task_id: taskId, session_id: sessionId, run_id: '17', operation: 'SYSLOG', state: 'COMPLETED', outcome: 'OBSERVED',
      started_at_ns: null, completed_at_ns: stamp, failure_reason: null, history: { fact_count: 4, raw_receipt_sha256: receipt },
    }],
  }
  executionReads = vi.fn((url: URL) => historyPage(url))
  planChanges = vi.fn(() => saved)
  taskRead = vi.fn(() => ({ site_id: siteId, launch_id: launchId, task: { ...execution.tasks[0], fact_count: 4 } }))
  mocks.apiRequest.mockImplementation(async (path, request) => {
    const url = new URL(path, 'http://test.invalid')
    if (url.pathname.endsWith('/plan/executions')) return executionReads(url, request)
    if (url.pathname.endsWith('/syslog/config')) return {
      model: 'netconsole-v2-integer', schema_version: 1, site_id: Number(siteId), launch_id: launchId,
      saved_listener: { revision: syslogRevision },
    }
    if (url.pathname.includes('/api/v2/integer/tasks/')) return taskRead(url, request)
    return request.method ? planChanges(path, request) : saved
  })
})

describe('Product Resident Plan management', () => {
  it('waits for confirmed drain and uses the current action token on retry', async () => {
    planChanges.mockImplementationOnce(() => ({ ...saved, management: {
      ...saved.management, state: 'PAUSE_PENDING', action_token: 'drain-exact',
    } })).mockImplementationOnce(() => ({ ...saved, management: {
      ...saved.management, state: 'PAUSED', action_token: 'paused-exact', can_pause: false, can_resume: true, can_delete: true,
    } }))
    const wrapper = view()
    try {
      await flushPromises()
      expect(wrapper.text()).toContain('下次可执行')
      expect(wrapper.text()).toContain(formatTaskDateTime(new Date('2026-12-30T07:00:00Z')))
      expect(wrapper.text()).toContain('交换机采集 · 成功')
      expect(wrapper.find('[data-testid="resident-plan-delete"]').exists()).toBe(false)
      await wrapper.get('[data-testid="resident-plan-pause"]').trigger('click')
      await flushPromises()
      expect(wrapper.get('[data-testid="resident-plan-state"]').text()).toBe('等待排空')
      expect(wrapper.find('[data-testid="resident-plan-delete"]').exists()).toBe(false)
      expect(wrapper.get('[data-testid="resident-plan-pause"]').text()).toBe('继续确认排空')
      await wrapper.get('[data-testid="resident-plan-pause"]').trigger('click')
      await flushPromises()
      expect(planChanges).toHaveBeenNthCalledWith(1, planPath.replace('/plan?', '/plan/pause?'), expect.objectContaining({ method: 'POST', body: planBody('active-exact') }))
      expect(planChanges).toHaveBeenNthCalledWith(2, planPath.replace('/plan?', '/plan/pause?'), expect.objectContaining({ method: 'POST', body: planBody('drain-exact') }))
      expect(wrapper.get('[data-testid="resident-plan-state"]').text()).toBe('已暂停')
    } finally { wrapper.unmount() }
  })

  it('shows exact native member timing without inventing an aggregate recent round', async () => {
    saved.management!.execution = {
      last_execution_round: null, last_execution_time_ns: null, next_eligible_time_ns: null, last_execution_results: [],
      members: [{ owner: 'mr_mesh_link', target: { device_id: '14', address_id: '15', role: 'PRIMARY', address: '192.0.2.8' },
        last_execution_round: 4, last_execution_time_ns: stamp, next_eligible_time_ns: stamp, last: { outcome: 'RAW_ONLY' } }],
    }
    const wrapper = view()
    try {
      await flushPromises()
      const member = wrapper.get('table[aria-label="常驻计划目标执行状态"] tbody tr')
      expect(member.text()).toContain('MR Mesh · 192.0.2.8')
      expect(member.findAll('td')[1]?.text()).toBe('4')
      expect(member.text()).toContain('仅原始数据')
    } finally { wrapper.unmount() }
  })

  it('allows deletion with a closed Quick Ping address and preserves exact execution evidence', async () => {
    const token = 'f'.repeat(64)
    saved.plan = { quick_ping_targets: [{ device_id: 4, address_id: 5, state: 'UNAVAILABLE',
      device_name: 'former Quick Ping endpoint', role: 'BACKUP', address: '192.0.2.10', reason: 'ADDRESS_CLOSED' }],
      heartbeat_targets: [], syslog: false, period_seconds: null }
    saved.management = { state: 'PAUSED', action_token: token, plan_generation: generation,
      can_pause: false, can_resume: false, can_delete: true }
    execution = { ...execution, execution_key: '1/QUICK_PING/18', source: 'QUICK_PING',
      tasks: [{ ...execution.tasks[0]!, operation: 'QUICK_PING' }] }
    planChanges.mockResolvedValue({ ...saved, revision: null, plan: null, management: {
      state: 'ABSENT', plan_generation: null, action_token: null, can_pause: false, can_resume: false, can_delete: false,
    } })
    mocks.confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true)
    mocks.downloadBackendResource.mockResolvedValue({ status: 'saved' })
    const wrapper = view()
    try {
      await flushPromises()
      expect(wrapper.get('[data-testid="resident-plan-state"]').text()).toBe('已暂停')
      expect(wrapper.find('[data-testid="resident-plan-resume"]').exists()).toBe(false)
      await wrapper.get('[data-testid="resident-plan-delete"]').trigger('click')
      await flushPromises()
      expect(planChanges).not.toHaveBeenCalled()
      await wrapper.get('[data-testid="resident-plan-current-history"]').setValue(true)
      await flushPromises()
      await wrapper.get('[data-testid="resident-plan-delete"]').trigger('click')
      await flushPromises()
      expect(planChanges).toHaveBeenCalledExactlyOnceWith(planPath, expect.objectContaining({ method: 'DELETE', body: planBody(token) }))
      expect(wrapper.get('[data-testid="resident-plan-state"]').text()).toBe('暂无计划')
      const latest = wrapper.get('[data-testid="resident-plan-latest-completed"]')
      expect(latest.text()).toContain('Quick Ping · 部分成功')
      expect(latest.text()).toContain(generation)
      expect(latest.text()).toContain(originLaunch)
      expect(wrapper.text()).toContain('ORIGINAL_OUTCOME')
      expect(executionReads.mock.calls.at(-1)?.[0].searchParams.has('plan_generation')).toBe(false)
      await wrapper.get('[data-testid="resident-plan-task-detail"]').trigger('click')
      await flushPromises()
      expect(taskRead.mock.calls[0]?.[0].pathname).toBe('/api/v2/integer/tasks/' + taskId)
      expect(taskRead.mock.calls[0]?.[0].searchParams.get('requested_launch_id')).toBe(launchId)
      await wrapper.get('[data-testid="resident-plan-task-raw"]').trigger('click')
      await flushPromises()
      expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({
        apiPath: '/api/v2/integer/tasks/history/' + taskId + '/raw',
        query: { site_id: siteId, requested_launch_id: launchId, session_id: sessionId, receipt_sha256: receipt },
        suggestedName: 'NetConsole-V2-Task-' + taskId + '.raw',
      })
    } finally { wrapper.unmount() }
  })

  it('resumes the exact paused plan with the reviewed Syslog configuration', async () => {
    saved.management = { ...saved.management!, state: 'PAUSED', can_pause: false, can_resume: true, can_delete: true }
    planChanges.mockResolvedValue({ ...saved, management: { ...saved.management, state: 'ACTIVE', can_pause: true, can_resume: false, can_delete: false } })
    const wrapper = view()
    try {
      await flushPromises()
      await wrapper.get('[data-testid="resident-plan-resume"]').trigger('click')
      await flushPromises()
      expect(planChanges).toHaveBeenCalledExactlyOnceWith(planPath.replace('/plan?', '/plan/resume?'), expect.objectContaining({
        method: 'POST', body: JSON.stringify({ expected_revision: revision, action_token: 'active-exact', syslog_revision: syslogRevision }),
      }))
      expect(wrapper.get('[data-testid="resident-plan-state"]').text()).toBe('运行中')
    } finally { wrapper.unmount() }
  })

  it('follows server cursors and reads and saves exact task evidence', async () => {
    const verified = { ...execution, source: 'HEARTBEAT', state: 'CANCELLED' }
    executionReads.mockImplementation((url: URL) => ({
      ...historyPage(url, verified), next_cursor: url.searchParams.has('cursor') ? null : 'opaque+cursor/2',
      unindexed_sources: ['QUICK_PING'],
    }))
    mocks.downloadBackendResource.mockResolvedValue({ status: 'saved' })
    const wrapper = view()
    try {
      await flushPromises()
      expect(executionReads.mock.calls[0]?.[0].searchParams.get('include_latest')).toBe('1')
      expect(wrapper.get('[data-testid="resident-plan-state"]').text()).toBe('运行中')
      expect(wrapper.text()).toContain('下次可执行')
      expect(wrapper.get('[data-testid="resident-plan-latest-completed"]').text()).toContain('Heartbeat · 取消')
      await wrapper.get('[data-testid="resident-plan-next"]').trigger('click')
      await flushPromises()
      expect(executionReads.mock.calls.at(-1)?.[0].searchParams.get('cursor')).toBe('opaque+cursor/2')
      expect(executionReads.mock.calls.at(-1)?.[0].searchParams.has('include_latest')).toBe(false)
      expect(wrapper.get('[data-testid="resident-plan-latest-completed"]').text()).toContain('Heartbeat · 取消')
      expect(wrapper.get('[data-testid="resident-plan-previous"]').attributes('disabled')).toBeUndefined()
      await wrapper.get('[data-testid="resident-plan-task-detail"]').trigger('click')
      await flushPromises()
      expect(taskRead.mock.calls[0]?.[0].searchParams.get('requested_launch_id')).toBe(launchId)
      expect(wrapper.text()).toContain('已完成')
      await wrapper.get('[data-testid="resident-plan-task-raw"]').trigger('click')
      await flushPromises()
      expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({
        apiPath: '/api/v2/integer/tasks/history/' + taskId + '/raw',
        query: { site_id: siteId, requested_launch_id: launchId, session_id: sessionId, receipt_sha256: receipt },
        suggestedName: 'NetConsole-V2-Task-' + taskId + '.raw',
      })
      expect(wrapper.text()).toContain('已校验并保存 Raw。')
      await wrapper.get('[data-testid="resident-plan-previous"]').trigger('click')
      await flushPromises()
      expect(executionReads.mock.calls.at(-1)?.[0].searchParams.has('include_latest')).toBe(false)
      expect(wrapper.get('[data-testid="resident-plan-latest-completed"]').text()).toContain('Heartbeat · 取消')
    } finally { wrapper.unmount() }
  })

  it.each(['refresh', 'site', 'launch', 'pause', 'resume', 'delete', 'unmount'])('discards a pending latest read on %s', async change => {
    let respond: (() => void) | undefined
    const refreshed = { ...execution, source: 'HEARTBEAT', state: 'CANCELLED' }
    if (change === 'resume' || change === 'delete') {
      saved.management = { ...saved.management!, state: 'PAUSED', can_pause: false, can_resume: true, can_delete: true }
    }
    if (change === 'delete') {
      mocks.confirm.mockResolvedValueOnce(true)
      planChanges.mockResolvedValueOnce({ ...saved, revision: null, plan: null, management: {
        state: 'ABSENT', plan_generation: null, action_token: null, can_pause: false, can_resume: false, can_delete: false,
      } })
    }
    executionReads.mockImplementationOnce((url: URL) => new Promise(resolve => {
      respond = () => resolve(historyPage(url))
    })).mockImplementation((url: URL) => historyPage(url, refreshed))
    const wrapper = view()
    try {
      await flushPromises()
      const pending = executionReads.mock.calls[0]?.[1] as { signal: AbortSignal }
      if (change === 'site') {
        await wrapper.setProps({ scope: { ...scope, siteId: '734' } })
      } else if (change === 'launch') {
        await wrapper.setProps({ scope: { ...scope, launchId: 'd'.repeat(32) } })
      } else if (change === 'unmount') {
        wrapper.unmount()
      } else {
        await wrapper.get('[data-testid="resident-plan-' + change + '"]').trigger('click')
      }
      expect(pending.signal.aborted).toBe(true)
      respond!()
      await flushPromises()
      if (change !== 'unmount') {
        expect(wrapper.get('[data-testid="resident-plan-latest-completed"]').text()).toContain('Heartbeat · 取消')
      }
    } finally {
      if (change !== 'unmount') wrapper.unmount()
    }
  })

  it('keeps ordinary execution history visible when the latest completion read fails', async () => {
    executionReads.mockRejectedValueOnce(new Error('latest completion evidence unavailable'))
    const wrapper = view()
    try {
      await flushPromises()
      expect(executionReads.mock.calls.map(([url]) => url.searchParams.get('include_latest'))).toEqual(['1', null])
      expect(wrapper.text()).toContain('最近已完成结果读取失败')
      expect(wrapper.find('[data-testid="resident-plan-latest-completed"]').exists()).toBe(false)
      expect(wrapper.get('table[aria-label="常驻计划执行记录"]').text()).toContain('ORIGINAL_OUTCOME')
    } finally { wrapper.unmount() }
  })

  it('keeps parent execution state and partial business result distinct', async () => {
    execution.parent_task_id = '30'
    execution.source = 'FIT_AP_OPTICAL'
    execution.tasks[0].operation = 'FIT_AP_OPTICAL'
    const counts = { total: 2, finished: 2, pending: 0, running: 0, observed: 1, raw_only: 0, failed: 1, cancelled: 0, drain_unconfirmed: 0 }
    const byOperation = {
      FIT_AP_OPTICAL: { ...counts, total: 1, finished: 1, failed: 0 },
      AC_FIT_AP_RESOURCES: { ...counts, total: 1, finished: 1, observed: 0 },
    }
    taskRead.mockImplementation(() => ({ site_id: siteId, launch_id: launchId, task: {
      task_id: 30, session_id: null, completed_at_ns: null, operation: 'FIT_AP_OPTICAL_PARENT',
      state: 'FAILED', business_status: 'PARTIAL_SUCCESS', created_at_ns: stamp,
      batch: { cancel_requested: false, counts, by_operation: byOperation },
    } }))
    const wrapper = view()
    try {
      await flushPromises()
      await wrapper.get('[data-testid="resident-plan-parent-detail"]').trigger('click')
      await flushPromises()
      expect(taskRead.mock.calls[0]?.[0].pathname).toBe('/api/v2/integer/tasks/30')
      const summary = wrapper.get('[data-testid="resident-plan-parent-result"]')
      expect(summary.findAll('span').map(line => line.text())).toEqual([
        '调度状态 失败', '业务结果 部分成功', '已结算 2/2 · 成功 1 · 失败 1 · 取消 0', '轨旁 AP 光衰 1/1', 'AC / FIT-AP 1/1',
      ])
    } finally { wrapper.unmount() }
  })

  it.each([
    {
      state: 'FAILED', businessStatus: 'PARTIAL_SUCCESS', executionState: 'PARTIAL',
      counts: { total: 2, finished: 2, pending: 0, running: 0, observed: 1, raw_only: 1, failed: 0, cancelled: 0, drain_unconfirmed: 0 },
      detail: ['调度状态 失败', '业务结果 部分成功', '已结算 2/2 · 成功 1 · 失败 0 · 取消 0 · 仅原始数据 1', '轨旁 AP 光衰 2/2'],
    },
    {
      state: 'RUNNING', businessStatus: 'DRAIN_UNCONFIRMED', executionState: 'UNCONFIRMED',
      counts: { total: 4, finished: 1, pending: 1, running: 1, observed: 1, raw_only: 0, failed: 0, cancelled: 0, drain_unconfirmed: 1 },
      detail: ['调度状态 记录为运行中', '业务结果 排空未确认', '已结算 1/4 · 成功 1 · 失败 0 · 取消 0', '待执行 1', '运行中 1', '排空未确认 1', '轨旁 AP 光衰 1/4'],
    },
    {
      state: 'ADMITTED', businessStatus: null, executionState: 'RUNNING',
      counts: { total: 2, finished: 0, pending: 2, running: 0, observed: 0, raw_only: 0, failed: 0, cancelled: 0, drain_unconfirmed: 0 },
      detail: ['调度状态 已接纳', '已结算 0/2 · 成功 0 · 失败 0 · 取消 0', '待执行 2', '轨旁 AP 光衰 0/2'],
    },
  ])('shows the authoritative parent counts when state is $state', async ({ state, businessStatus, executionState, counts, detail }) => {
    execution.parent_task_id = '30'
    execution.source = 'FIT_AP_OPTICAL'
    execution.state = executionState
    const child = { ...execution.tasks[0], run_id: null, operation: 'FIT_AP_OPTICAL' }
    execution.tasks = state === 'ADMITTED' ? [] : [child]
    if (counts.raw_only) execution.tasks.push({
      ...child, task_id: '38', session_id: '39', state: 'RAW_ONLY', outcome: 'RAW_ONLY',
      history: { fact_count: null, raw_receipt_sha256: receipt },
    })
    if (counts.drain_unconfirmed) execution.tasks.push({
      ...child, task_id: '38', session_id: '39', state: 'DRAIN_UNCONFIRMED', outcome: 'DRAIN_UNCONFIRMED',
      completed_at_ns: null, history: null,
    })
    if (state !== 'FAILED') {
      execution.completed_at_ns = null
      executionReads.mockImplementation(url => ({ ...historyPage(url), latest_completed: null }))
    }
    taskRead.mockImplementation(() => ({ site_id: siteId, launch_id: launchId, task: {
      task_id: 30, session_id: null, completed_at_ns: null, operation: 'FIT_AP_OPTICAL_PARENT',
      state, business_status: businessStatus, created_at_ns: stamp,
      batch: { cancel_requested: false, counts, by_operation: { FIT_AP_OPTICAL: counts } },
    } }))
    const wrapper = view()
    try {
      await flushPromises()
      await wrapper.get('[data-testid="resident-plan-parent-detail"]').trigger('click')
      await flushPromises()
      const summary = wrapper.get('[data-testid="resident-plan-parent-result"]')
      expect(summary.findAll('span').map(line => line.text())).toEqual(detail)
    } finally { wrapper.unmount() }
  })

  it('rejects a conflicting task Session returned by the detail reader', async () => {
    taskRead.mockImplementation(() => ({
      site_id: siteId, launch_id: launchId, task: { ...execution.tasks[0], session_id: '22', fact_count: 4 },
    }))
    const wrapper = view()
    try {
      await flushPromises()
      await wrapper.get('[data-testid="resident-plan-task-detail"]').trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('原任务身份不匹配')
      expect(wrapper.text()).not.toContain('已完成 · 完成时间')
    } finally { wrapper.unmount() }
  })
})
