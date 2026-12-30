// @vitest-environment happy-dom

import { createHash } from 'node:crypto'
import { defineComponent } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { ElMessage } from 'element-plus'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { IntegerUnattendedTasks } from '../../api/v2IntegerUnattended'

const scope = { siteId: '41', launchId: 'a'.repeat(32) }
const mocks = vi.hoisted(() => ({
  getRuntimeConfig: vi.fn(),
  getIntegerUnattendedTasks: vi.fn(),
  getIntegerUnattendedStatus:vi.fn(),
  getIntegerRuntimeReady: vi.fn(),
  getOpticalParentCurrent: vi.fn(),
  stopIntegerUnattended: vi.fn(),
  cancelIntegerFiniteTask: vi.fn(),
  stopIntegerHeartbeatWindow: vi.fn(),
  stopIntegerSyslogRun: vi.fn(),
  stopOpticalBatch: vi.fn(),
  downloadBackendResource: vi.fn(),
  apiRequest: vi.fn(),
  confirm: vi.fn(),
}))

vi.mock('../../router/v2ProductGuard', () => ({ isV2ProductMode: () => true }))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: mocks.getRuntimeConfig,
  downloadBackendResource: mocks.downloadBackendResource,
  resolveApiUrl: (path: string) => new URL(path, 'http://localhost').href,
}))
vi.mock('../../api/v2IntegerUnattended', async original => ({
  ...await original<typeof import('../../api/v2IntegerUnattended')>(),
  getIntegerUnattendedTasks: mocks.getIntegerUnattendedTasks,
  getIntegerUnattendedStatus:mocks.getIntegerUnattendedStatus,
  stopIntegerUnattended: mocks.stopIntegerUnattended,
  cancelIntegerFiniteTask: mocks.cancelIntegerFiniteTask,
  stopIntegerHeartbeatWindow: mocks.stopIntegerHeartbeatWindow,
  stopIntegerSyslogRun: mocks.stopIntegerSyslogRun,
}))
vi.mock('../../api/v2OpticalBatch', async original => ({
  ...await original<typeof import('../../api/v2OpticalBatch')>(), stopOpticalBatch: mocks.stopOpticalBatch,
}))
vi.mock('../../api/v2OpticalParent', () => ({ getOpticalParentCurrent: mocks.getOpticalParentCurrent }))
vi.mock('../../api/v2IntegerCatalog', async original => ({ ...await original<typeof import('../../api/v2IntegerCatalog')>(), getIntegerRuntimeReady: mocks.getIntegerRuntimeReady }))
vi.mock('../../api/client', () => ({
  apiRequest: (...args: unknown[]) => Promise.resolve(mocks.apiRequest(...args)).then((value: {items?: Record<string, unknown>[]}) => {
    if (!String(args[0]).includes('/api/v2/integer/tasks/history?') || !Array.isArray(value?.items)) return value
    const mapped = { ...value, items: value.items.map(row => ({
      ...row,
      source_id: row.source_id ?? (row.operation === 'SYSLOG' ? null : 901),
      generation_id: row.generation_id ?? (row.operation === 'SYSLOG' ? null : 902),
    })) }
    return mapped
  }),
  apiErrorDetail: () => ({ message: '' }),
}))
vi.mock('../../components/feedback/useConfirm', () => ({ useConfirm: () => ({ confirm: mocks.confirm }) }))
vi.mock('../../components/NcStatusTag.vue', () => ({ default: { props: ['status', 'label'], template: '<span>{{ label }}</span>' } }))
vi.mock('../../features', () => ({ isFeatureEnabled: () => true }))
vi.mock('../../task-center/components/TaskDetailDrawer.vue', () => ({ default: { template: '<div />' } }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }) }))

import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import JobCenterView from './JobCenterView.vue'
import PersistentTaskHistory from './PersistentTaskHistory.vue'

const ButtonStub = defineComponent({
  props: { disabled: Boolean, loading: Boolean },
  emits: ['click'],
  template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
})
const AlertStub = defineComponent({
  props: { title: String },
  template: '<div role="alert">{{ title }}</div>',
})

function snapshot(): IntegerUnattendedTasks {
  return {
    model: 'netconsole-v2-integer', schema_version: 1, site_id: scope.siteId, launch_id: scope.launchId,
    state: 'OPEN', availability: 'PARTIAL', terminal_for_launch: false, aggregate_start_available: false,
    owners: {
      quick_ping: { configured: true, state: 'COMPLETED', drain: 'NOT_PROBED' },
      heartbeat: { configured: true, state: 'RUNNING', drain: 'UNCONFIRMED' },
      syslog: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      fit_ap_optical: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      switch_lldp: { configured: true, state: 'ATTEMPTED', drain: 'NOT_PROBED' },
      switch_port_inventory: { configured: true, state: 'READY', drain: 'UNCONFIRMED' },
      ac_fit_ap_resources: { configured: true, state: 'READY', drain: 'UNCONFIRMED' },
      mr_mesh_link: { configured: true, state: 'ATTEMPTED', drain: 'NOT_PROBED' },
      ac_mesh_link: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      config_snapshot: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      device_diagnostic: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
    },
    coverage: 'CURRENT_HOST_BOUND_ONLY',
    quick_ping_task: {
      status: 'READ',
      task: { task_id: '9', session_id: '10', persisted_state: 'COMPLETED', fact_evidence: 'VERIFIED', verified_facts: 3 },
    },
    other_runs: [{ owner: 'heartbeat', identity_origin: 'HOST_BOUND_RUN', run_id: '11', session_id: null, tasks_binding: 'READ', tasks: [
      { task_id: '12', session_id: '13', operation: 'HEARTBEAT', state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: 'd'.repeat(64) },
    ] }, { owner: 'mr_mesh_link', identity_origin: 'HOST_BOUND_SESSION', run_id: null, session_id: '15', tasks_binding: 'READ', tasks: [
      { task_id: '14', session_id: '15', operation: 'MR_MESH_LINK', state: 'RAW_ONLY', outcome: 'RAW_ONLY', fact_count: null },
    ] }, { owner: 'ac_fit_ap_resources', identity_origin: 'HOST_BOUND_SESSION', run_id: null, session_id: '17', tasks_binding: 'READ', tasks: [
      { task_id: '16', session_id: '17', operation: 'AC_FIT_AP_RESOURCES', state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 1 },
    ] }, { owner: 'switch_lldp', identity_origin: 'HOST_BOUND_SESSION', run_id: null, session_id: '19', tasks_binding: 'READ', tasks: [
      { task_id: '18', session_id: '19', operation: 'SWITCH_LLDP', state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 1 },
    ] }, { owner: 'switch_port_inventory', identity_origin: 'HOST_BOUND_SESSION', run_id: null, session_id: '21', tasks_binding: 'READ', tasks: [
      { task_id: '20', session_id: '21', operation: 'SWITCH_PORT_INVENTORY', state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 2 },
    ] }],
  }
}

describe('JobCenterView V2 product integration', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getRuntimeConfig.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: scope })
    mocks.getIntegerUnattendedTasks.mockResolvedValue(snapshot())
    mocks.getIntegerUnattendedStatus.mockResolvedValue(snapshot())
    mocks.getOpticalParentCurrent.mockResolvedValue(undefined)
    mocks.getIntegerRuntimeReady.mockResolvedValue({
      model:'netconsole-v2-integer',schema_version:1,site_id:scope.siteId,launch_id:scope.launchId,status:'ready',
      collection_finite_budget:{dispatched_slots:2,pending_tickets:1,max_active_slots:2,max_admitted_tickets:4,
        reserved_raw_bytes:12*1024**2,raw_budget_bytes:16*1024**2,admission_closed:false},
      collection_disk_resources:{free_bytes:2*1024**3,finite_raw_headroom_bytes:16*1024**2,minimum_remaining_bytes:128*1024**2,
        host_cpu_percent:12,backend_rss_bytes:150*1024**2,action:'NORMAL',reasons:[]},
    })
    mocks.stopIntegerUnattended.mockResolvedValue({ ...snapshot(), state: 'DRAIN_PENDING', terminal_for_launch: true })
    mocks.confirm.mockResolvedValue(true)
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, display_name: 'V2 局点', revision: scope.launchId })
  })

  afterEach(() => clearSiteContext())

  it.each([
    ['ALL_CONFIGURED', '全部已配置'],
    ['PARTIAL', '部分已配置'],
  ])('reports %s as configuration when the Tasks lease is denied', async (availability, label) => {
    const configured = snapshot()
    if (availability === 'ALL_CONFIGURED') {
      for (const owner of Object.values(configured.owners)) {
        if (!owner.configured) Object.assign(owner, { configured: true, state: 'UNAVAILABLE', drain: 'NOT_PROBED' })
      }
    }
    mocks.getIntegerUnattendedTasks.mockResolvedValue({
      ...configured, availability, aggregate_start_available: false,
      quick_ping_task: { status: 'UNAVAILABLE', task: null }, other_runs: [],
    })
    mocks.apiRequest.mockRejectedValueOnce(Object.assign(new Error('persisted Tasks unavailable or invalid scope'), { status: 409 }))
    const AlertStub = defineComponent({ props: ['title'], template: '<div>{{ title }}</div>' })
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': AlertStub, 'el-skeleton': true, RouterLink: true } } })
    try {
      await flushPromises()
      const history = wrapper.get('[data-testid="v2-task-history"]')
      await history.get('[data-testid="v2-task-history-query"]').trigger('click')
      await flushPromises()
      expect(history.text()).toContain('persisted Tasks unavailable or invalid scope')
      const metrics = wrapper.get('[data-testid="v2-job-metrics"]').text()
      expect(metrics).toContain('采集配置')
      expect(metrics).toContain(label)
      expect(metrics).not.toContain('可用')
      expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('uses the mature layout with real host-bound task evidence and no legacy task API', async () => {
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': true, 'el-skeleton': true } } })
    await flushPromises()

    expect(mocks.getIntegerUnattendedTasks).toHaveBeenCalledWith(scope)
    expect(mocks.apiRequest).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="v2-task-prior-launch-notice"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="v2-job-metrics"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Quick Ping')
    expect(wrapper.text()).toContain('结果已验证')
    expect(wrapper.text()).toContain('Heartbeat')
    expect(wrapper.text()).toContain('MR Mesh-Link')
    expect(wrapper.text()).toContain('交换机端口')
    expect(wrapper.text()).toContain('AC/FIT-AP 资源')
    expect(wrapper.text()).toContain('Task 12')
    expect(wrapper.text()).toContain('Session 13')
    expect(wrapper.text()).toContain('Facts 1')
    expect(wrapper.text()).toContain(`Raw receipt SHA-256 ${'d'.repeat(64)}`)
    expect(wrapper.text()).toContain('回放 Raw')
    expect(wrapper.get('[data-testid="v2-task-outcome-summary"]').text()).toContain('当前后端已返回 6 个任务')
    expect(wrapper.get('[data-testid="v2-task-outcome-summary"]').text()).toContain('成功 5')
    expect(wrapper.get('[data-testid="v2-task-outcome-summary"]').text()).toContain('未确认 1')
    expect(wrapper.text()).not.toContain(scope.launchId)
    const resources = wrapper.get('[data-testid="v2-collection-resource-budget"]').text()
    expect(resources).toContain('调度槽位 2/2')
    expect(resources).toContain('等待 1')
    expect(resources).toContain('Raw 预留 12.0 MiB/16.0 MiB')
    expect(resources).toContain('后端常驻内存 150.0 MiB')
    expect(resources).toContain('不是已持久化任务')
    wrapper.unmount()
  })

  it('exposes the existing native task and periodic-plan entry from the V2 Job Center', async () => {
    mocks.getIntegerUnattendedTasks.mockResolvedValue({ ...snapshot(), aggregate_start_available: true })
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': true, 'el-skeleton': true } } })
    try {
      await flushPromises()
      const entry = wrapper.get('[aria-label="V2任务创建与周期计划"]')
      expect(entry.text()).toContain('统一采集配置')
      expect(wrapper.text()).not.toContain('定时计划和创建设备任务尚未接通')
    } finally { wrapper.unmount() }
  })

  it('opens a cold-start offline MESH task and saves its exact persisted report and Raw', async () => {
    const prefix = '/api/v2/integer/local-mesh-log/inspect'
    const item = {
      task_id: '9007199254740995', session_id: '9007199254740996', origin_launch_id: 'b'.repeat(32),
      source_name: 'captured-mesh.gz', input_format: 'gzip', state: 'COMPLETED', raw_size: 341,
      raw_sha256: 'a'.repeat(64), report_id: 'c'.repeat(32),
    }
    const pending = { ...item, task_id: '9007199254740997', session_id: '9007199254740998', source_name: 'pending.gz',
      state: 'UNCONFIRMED', failure_code: 'RAW_UNCONFIRMED', report_id: null }
    const history = { site_id: scope.siteId, launch_id: scope.launchId, available: true }
    const report = { ...history, task_id: item.task_id, session_id: item.session_id, origin_launch_id: item.origin_launch_id,
      report_id: item.report_id, report_format: 'json', report_size: 512, report_sha256: 'd'.repeat(64),
      record_count: 5, event_count: 1, issue_count: 0, summary: { record_count: 5 },
      source: { name: item.source_name, raw_size: item.raw_size, expanded_size: 600,
        raw_sha256: item.raw_sha256, content_sha256: 'e'.repeat(64) } }
    const { siteId, launchId } = scope
    const params = new URLSearchParams({ site_id: siteId, requested_launch_id: launchId })
    mocks.apiRequest.mockResolvedValueOnce({ ...history, items: [pending], next_before_task: pending.task_id })
      .mockResolvedValueOnce({ ...history, items: [item], next_before_task: null })
      .mockResolvedValueOnce({ ...report, session_id: pending.session_id })
      .mockResolvedValueOnce(report)
    mocks.downloadBackendResource.mockResolvedValue({ status: 'saved' })
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': true, 'el-skeleton': true, RouterLink: true } } })
    try {
      await flushPromises()
      await wrapper.get('[data-testid="v2-local-mesh-tasks"]').trigger('click')
      await vi.dynamicImportSettled()
      await flushPromises()
      const section = wrapper.get('section[aria-label="离线 MESH 分析任务"]')
      expect(section.find('input[type="file"]').exists()).toBe(false)
      expect(section.get('tbody tr').text()).toContain('结果待确认')
      expect(section.get('tbody tr').find('button').exists()).toBe(false)
      expect(mocks.apiRequest).toHaveBeenNthCalledWith(1, prefix + '/history?' + params, expect.anything())

      await section.findAll('button').find(button => button.text() === '更早记录')!.trigger('click')
      await flushPromises()
      const row = section.get('tbody tr')
      expect(row.text()).toContain(item.task_id)
      expect(row.text()).toContain(item.session_id)
      expect(mocks.apiRequest).toHaveBeenNthCalledWith(2, prefix + '/history?' + params + '&before_task=' + pending.task_id,
        expect.anything())
      const open = row.findAll('button').find(button => button.text() === '回放分析')!
      await open.trigger('click')
      await flushPromises()
      expect(section.find('[data-testid="mesh-full-analysis"]').exists()).toBe(false)
      expect(section.get('[role="alert"]').text()).toContain('摘要无效')
      await open.trigger('click')
      await flushPromises()
      expect(mocks.apiRequest).toHaveBeenNthCalledWith(4, prefix + '/history/' + item.task_id + '?' + params, expect.anything())
      const details = section.get('[data-testid="mesh-full-analysis"]')
      expect(details.text()).toContain('任务 ' + item.task_id + ' · 会话 ' + item.session_id)
      expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
      await details.get('button').trigger('click')
      await flushPromises()
      expect(mocks.downloadBackendResource).toHaveBeenNthCalledWith(1, expect.objectContaining({
        apiPath: prefix + '/reports/' + report.report_id, query: { site_id: siteId, requested_launch_id: launchId },
        expectedSizeBytes: report.report_size, expectedSha256: report.report_sha256,
      }))
      await row.findAll('button').find(button => button.text() === '保存原始日志')!.trigger('click')
      await flushPromises()
      expect(mocks.downloadBackendResource).toHaveBeenNthCalledWith(2, expect.objectContaining({
        apiPath: prefix + '/history/' + item.task_id + '/raw',
        query: { site_id: siteId, requested_launch_id: launchId, session_id: item.session_id,
          origin_launch_id: item.origin_launch_id, raw_sha256: item.raw_sha256 },
        expectedSizeBytes: item.raw_size, expectedSha256: item.raw_sha256,
      }))
    } finally { wrapper.unmount() }
  })

  it('aborts in-flight offline MESH task reads when the active site changes', async () => {
    let deliver!: (value: unknown) => void
    mocks.apiRequest.mockImplementationOnce(() => new Promise(resolve => { deliver = resolve }))
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': true, 'el-skeleton': true, RouterLink: true } } })
    const selector = '[data-testid="v2-local-mesh-tasks"]'
    try {
      await flushPromises()
      await wrapper.get(selector).trigger('click')
      await vi.dynamicImportSettled()
      await flushPromises()
      const signal = mocks.apiRequest.mock.calls[0][1].signal as AbortSignal
      expect(signal.aborted).toBe(false)
      setActiveSiteContext({ site_id: '42', display_name: '其他局点', revision: 'b'.repeat(32) })
      await flushPromises()
      expect(signal.aborted).toBe(true)
      deliver({ site_id: scope.siteId, launch_id: scope.launchId, available: true, items: [], next_before_task: null })
      await flushPromises()
      expect(wrapper.find(selector).exists()).toBe(false)
      expect(wrapper.find('[data-testid="mesh-full-analysis"]').exists()).toBe(false)
      expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
    } finally { deliver?.({}); wrapper.unmount() }
  })

  const priorLaunchFallback = {
    model: 'netconsole-v2-integer', schema_version: 1, status: 'ready', profile: 'persistent-readonly',
    site_id: scope.siteId, launch_id: scope.launchId, launch_fallback_reason: 'PRIOR_LAUNCH_CLOSE_PROOF_MISSING',
  }
  const priorLaunchNotice = '[data-testid="v2-task-prior-launch-notice"]'

  it('reads scoped resident history, follows its generation cursor and rejects mismatched evidence',async()=>{
    const record={execution_key:'5.AC_FIT_AP_RESOURCES.9',source:'AC_FIT_AP_RESOURCES',activation_sequence:'5',
      origin_launch_id:'e'.repeat(32),plan_generation:'2',round_number:null,parent_task_id:null,run_id:'d'.repeat(32),
      state:'UNCONFIRMED',tasks:[{operation:'AC_FIT_AP_RESOURCES',task_id:'9007199254740995',session_id:'17',
        state:'FAILED',outcome:'RAW_ONLY',failure_reason:'STOPPED_BEFORE_DISPATCH',history:{fact_count:0,raw_receipt_sha256:'a'.repeat(64)}}]}
    const page={site_id:'41',launch_id:scope.launchId,plan_generation:'2',items:[record],next_cursor:'v1.41.2.5.4.9',unindexed_sources:['SYSLOG']}
    mocks.apiRequest.mockResolvedValueOnce(page).mockResolvedValueOnce({...page,launch_id:'b'.repeat(32),next_cursor:null})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':AlertStub,'el-skeleton':true,RouterLink:true}}})
    try{
      await flushPromises()
      const panel=wrapper.get('[data-testid="resident-history"]')
      await panel.get('input').setValue('2')
      await panel.get('form').trigger('submit')
      await flushPromises()
      expect(mocks.apiRequest.mock.lastCall?.[0]).toBe('/api/v2/integer/unattended/plan/executions?site_id=41&launch_id='+scope.launchId+'&limit=20&plan_generation=2')
      expect(panel.text()).toContain('Task 9007199254740995 / Session 17')
      expect(panel.text()).toContain('RAW_ONLY')
      expect(panel.text()).toContain('缺少执行索引')
      await panel.findAll('button').find(b=>b.text()==='下一页')!.trigger('click')
      await flushPromises()
      expect(mocks.apiRequest.mock.lastCall?.[0]).toContain('cursor=v1.41.2.5.4.9')
      expect(panel.text()).toContain('当前仍显示上次读取的记录')
      await panel.get('input').setValue('3')
      expect(panel.text()).not.toContain('9007199254740995')
    }finally{wrapper.unmount()}
  })

  it('reads exact parent counts without a child session and rejects cross-site or inconsistent summaries', async () => {
    const id='9007199254740995'
    mocks.getIntegerRuntimeReady.mockResolvedValue(priorLaunchFallback)
    mocks.getOpticalParentCurrent.mockResolvedValue({status:'drain_unconfirmed',parent_task_id:id})
    const counts={total:2,finished:1,observed:0,raw_only:1,pending:0,running:0,failed:0,cancelled:0,drain_unconfirmed:1}
    const batch={counts,by_operation:{SWITCH_LLDP:counts},cancel_requested:true}
    const record={site_id:41,launch_id:scope.launchId,task:{task_id:id,session_id:null,operation:'FIT_AP_OPTICAL_PARENT',
      state:'RUNNING',business_status:'DRAIN_UNCONFIRMED',batch}}
    mocks.apiRequest.mockResolvedValueOnce(record).mockResolvedValueOnce({...record,site_id:42})
      .mockResolvedValueOnce({...record,task:{...record.task,batch:{...batch,by_operation:{}}}})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':AlertStub,'el-skeleton':true,RouterLink:true}}})
    try {
      await flushPromises()
      const form=wrapper.get('details form')
      expect((form.get('input').element as HTMLInputElement).value).toBe(id)
      await form.trigger('submit')
      await flushPromises()
      expect(mocks.apiRequest.mock.lastCall?.[0]).toBe('/api/v2/integer/tasks/'+id+'?site_id=41&requested_launch_id='+scope.launchId)
      expect(wrapper.get('details').text()).toContain('排空未确认')
      expect(wrapper.get('details').text()).toContain('仅 Raw')
      expect(wrapper.get('details').text()).not.toContain('成功')
      for(let i=0;i<2;i++){
        await form.trigger('submit')
        await flushPromises()
        expect(wrapper.get('details').text()).toContain('无法核验')
        expect(wrapper.find('details table').exists()).toBe(false)
      }
    } finally { wrapper.unmount() }
  })

  it('explains read-only task summaries when the matching launch has no prior shutdown proof', async () => {
    mocks.getIntegerRuntimeReady.mockResolvedValue(priorLaunchFallback)
    mocks.getOpticalParentCurrent.mockResolvedValue({ status: 'drain_unconfirmed', parent_task_id: '9007199254740995' })
    mocks.getIntegerUnattendedTasks.mockImplementation(() => new Promise(() => {}))
    mocks.getIntegerUnattendedStatus.mockImplementation(() => new Promise(() => {}))
    mocks.apiRequest.mockResolvedValueOnce({
      site_id: scope.siteId, launch_id: scope.launchId, next_cursor: null, unknown_time_count: 0,
      items: [{
        task_id: 12, session_id: 13, operation: 'HEARTBEAT', state: 'COMPLETED',
        device_id: 11, address_id: 22, device_name: '测试设备', current_address: '127.0.0.1', role: 'BACKUP',
        outcome: 'OBSERVED', completed_at_ns: 21, admitted_at_ns: 20, fact_count: 1, raw_receipt_sha256: 'a'.repeat(64),
        quick_ping_fact_evidence: null, first_probe_received_at: null, last_probe_received_at: null,
      }],
    })
    const AlertStub = defineComponent({ props: ['title', 'description'], template: '<div>{{ title }} {{ description }}</div>' })
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': AlertStub, 'el-skeleton': true, RouterLink: true } } })
    try {
      await flushPromises()
      expect(wrapper.get(priorLaunchNotice).text()).toContain('缺少上一次正式运行的停机证明')
      expect(wrapper.get(priorLaunchNotice).text()).toContain('可查询已保存的任务摘要')
      expect(wrapper.get(priorLaunchNotice).text()).toContain('轨旁光衰父任务 9007199254740995 等待排空确认')
      expect(mocks.getOpticalParentCurrent).toHaveBeenCalledWith(scope)
      expect(mocks.getIntegerUnattendedTasks).not.toHaveBeenCalled()
      expect(mocks.getIntegerUnattendedStatus).not.toHaveBeenCalled()
      expect(wrapper.find('[data-testid="v2-task-stop"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="v2-local-mesh-tasks"]').exists()).toBe(false)
      const history = wrapper.get('[data-testid="v2-task-history"]')
      await history.get('[data-testid="v2-task-history-query"]').trigger('click')
      await flushPromises()
      const row = history.get('tbody tr').text()
      expect(row).toContain('已完成')
      expect(row).toContain('Facts 1')
      expect(history.find('[data-testid="v2-persisted-task-raw"]').exists()).toBe(true)
      expect(history.find('[data-testid="v2-task-config-facts"]').exists()).toBe(false)
      expect(history.find('[data-testid="v2-task-switch-port-facts"]').exists()).toBe(false)
      await history.get('[data-testid="v2-persisted-task-raw"]').trigger('click')
      await flushPromises()
      expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({
        apiPath: '/api/v2/integer/tasks/history/12/raw',
        query: { site_id: scope.siteId, requested_launch_id: scope.launchId, session_id: '13', receipt_sha256: 'a'.repeat(64) },
        suggestedName: 'NetConsole-V2-HEARTBEAT-12.raw',
      })
      expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
      expect(mocks.downloadBackendResource).toHaveBeenCalledTimes(1)
      mocks.getIntegerRuntimeReady.mockRejectedValueOnce(new Error('ready temporarily unavailable'))
      await wrapper.get('[data-testid="v2-task-refresh"]').trigger('click')
      await flushPromises()
      expect(wrapper.find(priorLaunchNotice).exists()).toBe(true)
      expect(mocks.getIntegerUnattendedTasks).not.toHaveBeenCalled()
      expect(mocks.getIntegerUnattendedStatus).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it.each([{ site_id: '42' }, { launch_id: 'b'.repeat(32) }])('ignores a fallback reason from another scope (%j)', async (mismatch) => {
    mocks.getIntegerRuntimeReady.mockResolvedValue({ ...priorLaunchFallback, ...mismatch })
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': true, 'el-skeleton': true } } })
    try {
      await flushPromises()
      expect(wrapper.find(priorLaunchNotice).exists()).toBe(false)
      expect(wrapper.text()).toContain('结果已验证')
    } finally { wrapper.unmount() }
  })

  it('ignores a pending fallback response after the active site changes', async () => {
    let deliver!: (ready: typeof priorLaunchFallback) => void
    mocks.getIntegerRuntimeReady.mockReturnValueOnce(new Promise(resolve => { deliver = resolve }))
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': true, 'el-skeleton': true } } })
    try {
      setActiveSiteContext({ site_id: '42', display_name: '其他局点', revision: 'b'.repeat(32) })
      deliver(priorLaunchFallback)
      await flushPromises()
      expect(wrapper.find(priorLaunchNotice).exists()).toBe(false)
      expect(wrapper.find('[data-testid="v2-task-history"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('keeps MR and AC Mesh Raw replay and state refresh semantics separate', async () => {
    const live = snapshot()
    live.owners.ac_mesh_link = { configured: true, state: 'COMPLETED', drain: 'NOT_PROBED' }
    const acTask: IntegerUnattendedTasks['other_runs'][number]['tasks'][number] = { task_id: '24', session_id: '25', operation: 'AC_MESH_LINK', state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 2, raw_receipt_sha256: 'e'.repeat(64) }
    const mrTask = live.other_runs.find(run => run.owner === 'mr_mesh_link')!.tasks[0]!
    Object.assign(mrTask, { raw_receipt_sha256: 'f'.repeat(64) })
    live.other_runs.push({ owner: 'ac_mesh_link', identity_origin: 'HOST_BOUND_SESSION', run_id: null, session_id: '25', tasks_binding: 'READ', tasks: [acTask] })
    const refreshed = { ...live, other_runs: live.other_runs.map(run => run.owner === 'ac_mesh_link'
      ? { ...run, tasks: [{ ...acTask, state: 'FAILED', outcome: 'FAILED', raw_receipt_sha256: null }] }
      : run) }
    mocks.getIntegerUnattendedTasks.mockResolvedValueOnce(live).mockResolvedValueOnce(refreshed)
    mocks.downloadBackendResource.mockResolvedValue({ status: 'saved' })
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': true, 'el-skeleton': true } } })
    await flushPromises()

    const mrRow = wrapper.findAll('tr').find(row => row.text().includes('MR Mesh-Link'))!
    const acRow = wrapper.findAll('tr').find(row => row.text().includes('AC Mesh-Link'))!
    await mrRow.get('button').trigger('click')
    await flushPromises()
    await acRow.get('button').trigger('click')
    await flushPromises()
    expect(mocks.downloadBackendResource).toHaveBeenNthCalledWith(1, {
      apiPath: '/api/v2/integer/tasks/history/14/raw', query: { site_id: scope.siteId, requested_launch_id: scope.launchId, session_id:'15',receipt_sha256:'f'.repeat(64) },
      suggestedName: 'NetConsole-V2-MR_MESH_LINK-14.raw',
    })
    expect(mocks.downloadBackendResource).toHaveBeenNthCalledWith(2, {
      apiPath: '/api/v2/integer/tasks/history/24/raw', query: { site_id: scope.siteId, requested_launch_id: scope.launchId, session_id:'25',receipt_sha256:'e'.repeat(64) },
      suggestedName: 'NetConsole-V2-AC_MESH_LINK-24.raw',
    })

    await wrapper.get('[data-testid="v2-task-refresh"]').trigger('click')
    await flushPromises()
    const refreshedAcRow = wrapper.findAll('tr').find(row => row.text().includes('AC Mesh-Link'))!
    expect(refreshedAcRow.text()).toContain('FAILED')
    expect(refreshedAcRow.text()).toContain('Session 25')
    expect(wrapper.findAll('tr').find(row => row.text().includes('MR Mesh-Link'))!.text()).toContain('Raw receipt SHA-256')
    wrapper.unmount()
  })

  it('uses safe native Save name for AC resources, suppresses unavailable Raw and distinguishes started from saved',async()=>{
    const live=snapshot()
    const ac=live.other_runs.find(run=>run.owner==='ac_fit_ap_resources')!.tasks[0]!
    Object.assign(ac,{raw_receipt_sha256:'a'.repeat(64)})
    const lldp=live.other_runs.find(run=>run.owner==='switch_lldp')!.tasks[0]!
    Object.assign(lldp,{state:'RUNNING',outcome:null,fact_count:null,raw_receipt_sha256:null})
    mocks.getIntegerUnattendedTasks.mockResolvedValue(live)
    mocks.downloadBackendResource.mockResolvedValueOnce({status:'started'}).mockResolvedValueOnce({status:'cancelled'}).mockResolvedValueOnce({status:'saved'}).mockResolvedValueOnce({status:'failed',errorCode:'FILE_INTEGRITY_MISMATCH'})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    try{
      await flushPromises()
      const running=wrapper.findAll('tr').find(row=>row.text().includes('Task 18'))!
      expect(running.text()).not.toContain('回放 Raw')
      expect(running.text()).toContain('未登记可核证 Raw')
      const row=wrapper.findAll('tr').find(row=>row.text().includes('Task 16'))!
      const button=row.findAll('button').find(item=>item.text()==='回放 Raw')!
      await button.trigger('click');await flushPromises()
      const request=mocks.downloadBackendResource.mock.calls.at(-1)![0]
      expect(request).toEqual({apiPath:'/api/v2/integer/tasks/history/16/raw',query:{site_id:scope.siteId,requested_launch_id:scope.launchId,session_id:'17',receipt_sha256:'a'.repeat(64)},suggestedName:'NetConsole-V2-AC_FIT_AP_RESOURCES-16.raw'})
      expect(wrapper.get('[data-testid="v2-current-raw-notice"]').text()).toContain('保存未确认')
      await button.trigger('click');await flushPromises()
      expect(wrapper.get('[data-testid="v2-current-raw-notice"]').text()).toContain('已取消')
      await button.trigger('click');await flushPromises()
      expect(wrapper.get('[data-testid="v2-current-raw-notice"]').text()).toContain('已校验并保存')
      await button.trigger('click');await flushPromises()
      expect(wrapper.get('[data-testid="v2-current-raw-notice"]').text()).toContain('保存未确认')
    }finally{wrapper.unmount()}
  })

  it('retains task evidence when the independent resource scope is unconfirmed', async () => {
    mocks.getIntegerRuntimeReady.mockResolvedValue({
      model:'netconsole-v2-integer',schema_version:1,site_id:scope.siteId,launch_id:'b'.repeat(32),status:'ready',
      collection_finite_budget:{dispatched_slots:1,pending_tickets:1,max_active_slots:2,max_admitted_tickets:4,
        reserved_raw_bytes:4,raw_budget_bytes:16,admission_closed:false},
    })
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': true, 'el-skeleton': true } } })
    await flushPromises()
    expect(wrapper.find('[data-testid="v2-collection-resource-budget"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('结果已验证')
    wrapper.unmount()
  })

  it('shows a queued finite owner but not a fabricated durable task or running aggregate', async () => {
    const ready = snapshot()
    mocks.getIntegerUnattendedTasks.mockResolvedValue({
      ...ready, owners: { ...ready.owners, switch_lldp: { configured: true, state: 'QUEUED', drain: 'NOT_PROBED' } },
      quick_ping_task: { status: 'NOT_BOUND', task: null }, other_runs: [],
    })
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': true, 'el-skeleton': true } } })
    await flushPromises()
    expect(wrapper.text()).toContain('等待调度（未启动）')
    expect(wrapper.text()).toContain('采集会话开放（不代表运行中）')
    expect(wrapper.text()).toContain('当前范围没有可展示的持久任务证据。')
    wrapper.unmount()
  })

  it('replays Raw through the trusted platform download adapter', async () => {
    mocks.downloadBackendResource.mockResolvedValue({ status: 'saved' })
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': true, 'el-skeleton': true } } })
    await flushPromises()

    await wrapper.findAll('button').find(button => button.text() === '回放 Raw')!.trigger('click')
    await flushPromises()

    expect(mocks.downloadBackendResource).toHaveBeenCalledWith({
      apiPath: '/api/v2/integer/tasks/history/12/raw',
      query: { site_id: scope.siteId, requested_launch_id: scope.launchId,session_id:'13',receipt_sha256:'d'.repeat(64) },
      suggestedName: 'NetConsole-V2-HEARTBEAT-12.raw',
    })
    wrapper.unmount()
  })

  it('only cancels the selected persisted finite task and retains unrelated owner state',async()=>{
    const live=snapshot()
    const port=live.other_runs.find(run=>run.owner==='switch_port_inventory')!
    Object.assign(port.tasks[0],{state:'RUNNING',outcome:null,fact_count:null,individual_cancel_available:true})
    mocks.getIntegerUnattendedTasks.mockResolvedValue(live)
    mocks.cancelIntegerFiniteTask.mockResolvedValue({drain:'DRAIN_PENDING',state:'RUNNING'})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    expect(wrapper.findAll('[data-testid="v2-finite-task-stop"]')).toHaveLength(1)
    await wrapper.get('[data-testid="v2-finite-task-stop"]').trigger('click')
    await flushPromises()
    expect(mocks.cancelIntegerFiniteTask).toHaveBeenCalledExactlyOnceWith(scope,{taskId:'20',sessionId:'21',operation:'SWITCH_PORT_INVENTORY'})
    expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Heartbeat')
    wrapper.unmount()
  })

  it.each([
    ['DISPATCH_CLAIMED','FAILED_UNCONFIRMED'],
    ['DISPATCH_CLAIMED','CANCELLED'],
    ['CANCELLED','CANCELLED'],
  ])('reports exact Quick Ping stop with persisted state %s and native outcome %s',async(state,native_outcome)=>{
    const active={task_id:'22',session_id:'23',operation:'QUICK_PING',state:'DISPATCH_CLAIMED',native_outcome:'RUNNING',individual_cancel_available:true}
    const completed={task_id:'24',session_id:'25',operation:'QUICK_PING',state:'COMPLETED',native_outcome:'COMPLETED',individual_cancel_available:false}
    mocks.getIntegerUnattendedTasks.mockResolvedValueOnce({...snapshot(),quick_ping_batch_tasks:[active,completed]})
      .mockResolvedValue({...snapshot(),quick_ping_batch_tasks:[{...active,state,native_outcome,individual_cancel_available:false},completed]})
    mocks.cancelIntegerFiniteTask.mockResolvedValue({drain:'DRAINED',state})
    const warning=vi.spyOn(ElMessage,'warning')
    const success=vi.spyOn(ElMessage,'success')
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    try {
      await flushPromises()
      expect(wrapper.findAll('[data-testid="v2-finite-task-stop"]')).toHaveLength(1)
      await wrapper.get('[data-testid="v2-finite-task-stop"]').trigger('click')
      await flushPromises()
      expect(mocks.cancelIntegerFiniteTask).toHaveBeenCalledExactlyOnceWith(scope,{taskId:'22',sessionId:'23',operation:'QUICK_PING'})
      expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
      if (state === 'CANCELLED') {
        expect(success).toHaveBeenCalledExactlyOnceWith('已确认此任务退出，其他任务未停止。')
        expect(warning).not.toHaveBeenCalled()
        const cancelled = wrapper.findAll('.v2-task-table tbody tr').find(row => row.text().includes('Task 22'))!
        expect(cancelled.findAll('td').slice(3).map(cell => cell.text()))
          .toEqual(['CANCELLED','Facts —','Raw receipt SHA-256 —','已取消','—'])
      } else {
        expect(warning).toHaveBeenCalledExactlyOnceWith('已确认此任务退出，取消结果未确认。其他任务未停止。')
        expect(success).not.toHaveBeenCalled()
        expect(wrapper.text()).toContain('结果未确认')
        expect(wrapper.text()).not.toContain(native_outcome)
      }
    } finally {
      wrapper.unmount()
      warning.mockRestore()
      success.mockRestore()
    }
  })

  it('stops one actual Heartbeat address window, not its sample task or aggregate',async()=>{
    const live=snapshot()
    const run=live.other_runs.find(item=>item.owner==='heartbeat')!
    Object.assign(run,{individual_stop_available:true,target:{address:'192.0.2.1',role:'BACKUP'}})
    mocks.getIntegerUnattendedTasks.mockResolvedValue(live)
    mocks.stopIntegerHeartbeatWindow.mockResolvedValue({drain:'DRAIN_PENDING',native_state:'DRAIN_UNCONFIRMED'})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    expect(wrapper.text()).toContain('192.0.2.1 · 备用地址')
    await wrapper.get('[data-testid="v2-heartbeat-window-stop"]').trigger('click')
    await flushPromises()
    expect(mocks.stopIntegerHeartbeatWindow).toHaveBeenCalledExactlyOnceWith(scope,String(run.run_id))
    expect(mocks.cancelIntegerFiniteTask).not.toHaveBeenCalled()
    expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keeps exact individual stop retry available despite slow evidence and prevents duplicate confirmation',async()=>{
    const live=snapshot()
    Object.assign(live.other_runs.find(item=>item.owner==='heartbeat')!,{individual_stop_available:true,target:{address:'192.0.2.1',role:'PRIMARY'}})
    mocks.getIntegerUnattendedTasks.mockResolvedValue(live)
    mocks.stopIntegerHeartbeatWindow.mockResolvedValue({drain:'DRAIN_PENDING',native_state:'DRAIN_UNCONFIRMED'})
    let confirmRelease!:(value:boolean)=>void
    let evidenceRelease!:(value:ReturnType<typeof snapshot>)=>void
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    try{
      await flushPromises()
      mocks.confirm.mockReturnValueOnce(new Promise(resolve=>confirmRelease=resolve))
      mocks.getIntegerUnattendedTasks.mockReturnValueOnce(new Promise(resolve=>evidenceRelease=resolve))
      const button=wrapper.get('[data-testid="v2-heartbeat-window-stop"]')
      await button.trigger('click')
      await button.trigger('click')
      expect(mocks.confirm).toHaveBeenCalledTimes(1)
      expect(mocks.stopIntegerHeartbeatWindow).not.toHaveBeenCalled()
      confirmRelease(true);await flushPromises()
      expect(button.attributes('disabled')).toBeUndefined()
      await button.trigger('click');await flushPromises()
      expect(mocks.stopIntegerHeartbeatWindow).toHaveBeenCalledTimes(2)
      expect(mocks.stopIntegerHeartbeatWindow).toHaveBeenLastCalledWith(scope,'11')
      expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
      evidenceRelease(live);await flushPromises()
    }finally{confirmRelease?.(false);evidenceRelease?.(live);wrapper.unmount()}
  })

  it('does not let delayed task evidence re-enable a verified stopped target or disable its sibling',async()=>{
    const live={...snapshot(),heartbeat_batch_windows:[
      {run_id:'55',address:'192.0.2.55',role:'PRIMARY',state:'RUNNING',individual_stop_available:true},
      {run_id:'56',address:'192.0.2.56',role:'BACKUP',state:'RUNNING',individual_stop_available:true},
    ]}
    mocks.getIntegerUnattendedTasks.mockResolvedValue(live)
    mocks.stopIntegerHeartbeatWindow.mockResolvedValue({drain:'DRAINED',native_state:'STOPPED'})
    let release!:(value:typeof live)=>void
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    try{
      await flushPromises()
      mocks.getIntegerUnattendedTasks.mockReturnValueOnce(new Promise(resolve=>release=resolve))
      const controls=wrapper.findAll('[data-testid="v2-heartbeat-batch-window-stop"]')
      await controls[0]!.trigger('click');await flushPromises()
      expect(controls[0]!.attributes('disabled')).toBeDefined()
      expect(controls[0]!.text()).toBe('退出已确认')
      expect(controls[1]!.attributes('disabled')).toBeUndefined()
      release(live);await flushPromises()
      expect(controls[0]!.attributes('disabled')).toBeDefined()
      await controls[0]!.trigger('click');await controls[1]!.trigger('click');await flushPromises()
      expect(mocks.stopIntegerHeartbeatWindow).toHaveBeenCalledTimes(2)
      expect(mocks.stopIntegerHeartbeatWindow).toHaveBeenLastCalledWith(scope,'56')
    }finally{release?.(live);wrapper.unmount()}
  })

  it('stops unified TCP/UDP Syslog run, not a segment or unrelated owner',async()=>{
    const live=snapshot()
    live.other_runs.push({owner:'syslog',identity_origin:'HOST_BOUND_RUN',run_id:'30',session_id:'31',tasks_binding:'READ',tasks:[{task_id:'32',session_id:'31',operation:'SYSLOG',state:'RUNNING',outcome:null,fact_count:null}]} as any)
    Object.assign(live.other_runs.at(-1)!,{individual_stop_available:true,tasks_total_count:160,tasks_has_more:true,
      tasks:Array.from({length:128},(_,i)=>({task_id:String(33+i),session_id:'31',operation:'SYSLOG',state:'RUNNING',outcome:null,fact_count:null}))})
    mocks.getIntegerUnattendedTasks.mockResolvedValue(live)
    mocks.stopIntegerSyslogRun.mockResolvedValue({drain:'DRAIN_PENDING',archive_confirmed:false})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    expect(wrapper.get('[data-testid="v2-syslog-task-preview"]').text()).toContain('160 条')
    expect(wrapper.get('[data-testid="v2-syslog-task-preview"]').text()).toContain('最近 128 条')
    await wrapper.get('[data-testid="v2-syslog-run-stop"]').trigger('click')
    await flushPromises()
    expect(mocks.stopIntegerSyslogRun).toHaveBeenCalledExactlyOnceWith(scope,'30','31')
    expect(mocks.cancelIntegerFiniteTask).not.toHaveBeenCalled()
    expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('shows each actual FIT-AP task once and cancels only its exact identity',async()=>{
    const live=snapshot()
    const selected={task_id:'40',session_id:'41',operation:'FIT_AP_OPTICAL',state:'RUNNING',outcome:null,fact_count:null,individual_cancel_available:true}
    const sibling={...selected,task_id:'42',session_id:'43'}
    live.other_runs.push({owner:'fit_ap_optical',identity_origin:'HOST_BOUND_SESSION',run_id:null,session_id:'41',tasks_binding:'READ',tasks:[selected]} as any)
    mocks.getIntegerUnattendedTasks.mockResolvedValue({...live,optical_tasks:[selected,sibling]})
    mocks.cancelIntegerFiniteTask.mockResolvedValue({drain:'DRAIN_PENDING',state:'RUNNING'})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    const controls=wrapper.findAll('[data-testid="v2-finite-task-stop"]')
    expect(controls).toHaveLength(2)
    await controls[0]!.trigger('click')
    await flushPromises()
    expect(mocks.cancelIntegerFiniteTask).toHaveBeenCalledExactlyOnceWith(scope,{taskId:'40',sessionId:'41',operation:'FIT_AP_OPTICAL'})
    expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('retains FAILED optical status and replays only exactly sealed Raw',async()=>{
    const live=snapshot()
    const sealed={task_id:'51',session_id:'52',operation:'FIT_AP_OPTICAL',state:'FAILED',outcome:'FAILED',fact_count:null,raw_receipt_sha256:'a'.repeat(64),individual_cancel_available:false}
    const absent={...sealed,task_id:'53',session_id:'54',raw_receipt_sha256:null}
    mocks.getIntegerUnattendedTasks.mockResolvedValue({...live,optical_tasks:[sealed,absent]})
    mocks.downloadBackendResource.mockResolvedValue({status:'saved'})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    const first=wrapper.findAll('tbody tr').find(row=>row.text().includes('Task 51'))!
    const second=wrapper.findAll('tbody tr').find(row=>row.text().includes('Task 53'))!
    expect(first.text()).toContain('FAILED')
    expect(second.text()).toContain('FAILED')
    expect(second.text()).not.toContain('回放 Raw')
    expect(first.find('[data-testid="v2-finite-task-stop"]').exists()).toBe(false)
    await first.findAll('button').find(button=>button.text()==='回放 Raw')!.trigger('click')
    await flushPromises()
    expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({apiPath:'/api/v2/integer/tasks/history/51/raw',query:{site_id:scope.siteId,requested_launch_id:scope.launchId,session_id:'52',receipt_sha256:'a'.repeat(64)},suggestedName:'NetConsole-V2-FIT_AP_OPTICAL-51.raw'})
    expect(mocks.cancelIntegerFiniteTask).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('replays exactly sealed failed configuration Raw from the live Tasks consumer',async()=>{
    const live=snapshot()
    const sealed={task_id:'55',session_id:'56',operation:'CONFIG_SNAPSHOT',state:'FAILED',outcome:'FAILED',fact_count:null,raw_receipt_sha256:'b'.repeat(64),individual_cancel_available:false}
    const absent={...sealed,task_id:'57',session_id:'58',raw_receipt_sha256:null}
    live.other_runs.push({owner:'config_snapshot',identity_origin:'HOST_BOUND_SESSION',run_id:null,session_id:'56',tasks_binding:'READ',tasks:[sealed,absent]} as any)
    mocks.getIntegerUnattendedTasks.mockResolvedValue(live)
    mocks.downloadBackendResource.mockResolvedValue({status:'saved'})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    const first=wrapper.findAll('tbody tr').find(row=>row.text().includes('Task 55'))!
    const second=wrapper.findAll('tbody tr').find(row=>row.text().includes('Task 57'))!
    expect(first.text()).toContain('FAILED')
    expect(first.text()).toContain('回放 Raw')
    expect(second.text()).toContain('FAILED')
    expect(second.text()).not.toContain('回放 Raw')
    await first.findAll('button').find(button=>button.text()==='回放 Raw')!.trigger('click')
    await flushPromises()
    expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({apiPath:'/api/v2/integer/tasks/history/55/raw',query:{site_id:scope.siteId,requested_launch_id:scope.launchId,session_id:'56',receipt_sha256:'b'.repeat(64)},suggestedName:'NetConsole-V2-CONFIG_SNAPSHOT-55.raw'})
    wrapper.unmount()
  })

  it('shows exact optical preparation tasks read-only and only recovers the original unresolved group',async()=>{
    const live=snapshot(),batchId='d'.repeat(32)
    const preparation={batch_id:batchId,address:'192.0.2.81',role:'BACKUP',terminal_unconfirmed:true,recovery_available:true}
    const admission={task_id:'51',session_id:'52',operation:'FIT_AP_OPTICAL',state:'ADMITTED',outcome:null,fact_count:null,raw_receipt_sha256:null,individual_cancel_available:false,preparation}
    const prior={...admission,task_id:'53',session_id:'54',state:'FAILED',outcome:'FAILED',preparation:{...preparation,address:'192.0.2.82',terminal_unconfirmed:false,recovery_available:false}}
    const terminal={...admission,state:'FAILED',outcome:'FAILED',preparation:{...preparation,terminal_unconfirmed:false,recovery_available:false}}
    mocks.getIntegerUnattendedTasks.mockResolvedValueOnce({...live,optical_tasks:[admission,prior]})
      .mockResolvedValue({...live,optical_tasks:[terminal,prior]})
    mocks.stopOpticalBatch.mockResolvedValue({batch_id:batchId,status:'partial',items:[{task_id:'51',session_id:'52',state:'failed',reason:'native_preparation_failed',raw_receipt_sha256:null,fact_count:null}]})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    const pending=wrapper.findAll('tbody tr').find(row=>row.text().includes('Task 51'))!
    expect(pending.text()).toContain('192.0.2.81（备用）')
    expect(pending.text()).toContain('准备失败，原任务结束待确认')
    expect(pending.text()).toContain('未采集（无 Raw / Facts）')
    expect(pending.find('[data-testid="v2-finite-task-stop"]').exists()).toBe(false)
    expect(pending.text()).not.toContain('回放 Raw')
    const previous=wrapper.findAll('tbody tr').find(row=>row.text().includes('Task 53'))!
    expect(previous.find('[data-testid="v2-optical-preparation-recover"]').exists()).toBe(false)
    expect(previous.text()).toContain('准备失败，未执行采集')
    expect(wrapper.findAll('[data-testid="v2-optical-preparation-recover"]')).toHaveLength(1)
    await pending.get('[data-testid="v2-optical-preparation-recover"]').trigger('click')
    await flushPromises()
    expect(mocks.stopOpticalBatch).toHaveBeenCalledExactlyOnceWith(scope,batchId)
    expect(mocks.cancelIntegerFiniteTask).not.toHaveBeenCalled()
    expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
    expect(wrapper.findAll('[data-testid="v2-optical-preparation-recover"]')).toHaveLength(0)
    expect(wrapper.findAll('tbody tr').find(row=>row.text().includes('Task 51'))!.text()).toContain('准备失败，未执行采集')
    wrapper.unmount()
  })

  it('stops only one selected Heartbeat batch address window',async()=>{
    mocks.getIntegerUnattendedTasks.mockResolvedValue({...snapshot(),heartbeat_batch_windows:[
      {run_id:'55',address:'192.0.2.55',role:'PRIMARY',state:'RUNNING',individual_stop_available:true},
      {run_id:'56',address:'192.0.2.56',role:'BACKUP',state:'RUNNING',individual_stop_available:true},
    ]})
    mocks.stopIntegerHeartbeatWindow.mockResolvedValue({drain:'DRAIN_PENDING',native_state:'DRAIN_UNCONFIRMED'})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    const controls=wrapper.findAll('[data-testid="v2-heartbeat-batch-window-stop"]')
    expect(controls).toHaveLength(2)
    await controls[1]!.trigger('click')
    await flushPromises()
    expect(mocks.stopIntegerHeartbeatWindow).toHaveBeenCalledExactlyOnceWith(scope,'56')
    expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('reads persisted history independently, filters and advances empty pages without stop authority', async () => {
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    const page={site_id:scope.siteId,launch_id:scope.launchId,items:[],next_cursor:30,unknown_time_count:0}
    mocks.apiRequest.mockResolvedValueOnce(page).mockResolvedValueOnce({...page,next_cursor:null,items:[{
      session_id:29,task_id:28,operation:'QUICK_PING',state:'COMPLETED',device_id:11,address_id:22,role:'BACKUP',
      source_id:31,generation_id:32,
      device_name:'测试设备',current_address:'127.0.0.1',admitted_at_ns:null,completed_at_ns:null,outcome:null,fact_count:3,
      quick_ping_fact_evidence:'COMMITTED_HISTORY',quick_ping_capture_launch_id:scope.launchId,
      quick_ping_source_id:31,quick_ping_generation_id:32,first_probe_received_at:'2026-12-21T00:01:00.123+08:00',
      last_probe_received_at:'2026-12-21T00:01:00.123+08:00',
    },{
      session_id:27,task_id:26,operation:'QUICK_PING',state:'COMPLETED',device_id:11,address_id:22,role:'BACKUP',
      source_id:33,generation_id:34,
      device_name:'证据缺失设备',current_address:'127.0.0.1',admitted_at_ns:null,completed_at_ns:null,outcome:null,fact_count:null,
      quick_ping_fact_evidence:'UNAVAILABLE',first_probe_received_at:null,last_probe_received_at:null,
    }]})
    const history=wrapper.get('[data-testid="v2-task-history"]')
    await history.find('select').setValue('QUICK_PING')
    await history.get('[data-testid="v2-task-history-query"]').trigger('click')
    await flushPromises()
    expect(history.text()).toContain('可继续查询下一页')
    await history.get('[data-testid="v2-task-history-next"]').trigger('click')
    await flushPromises()
    expect(mocks.apiRequest.mock.calls[1][0]).toContain('before_session_id=30')
    expect(history.text()).toContain('测试设备')
    expect(history.text()).toContain('127.0.0.1')
    expect(history.text()).toContain('Facts 3')
    expect(history.text()).toContain('Source 31 · Generation 32')
    expect(history.text()).toContain('首条探测：2026-12-21T00:01:00.123+08:00')
    expect(history.text()).toContain('Facts 证据缺失或不一致')
    expect(history.text()).not.toContain('Facts 0')
    expect(history.text()).not.toContain('停止此任务')
    expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('selects exact persisted device/address from a row, rejects mismatched role and clears the filter',async()=>{
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    const row={session_id:29,task_id:28,operation:'HEARTBEAT',state:'COMPLETED',device_id:11,address_id:22,role:'BACKUP',
      device_name:'历史设备',current_address:'127.0.0.1',admitted_at_ns:null,completed_at_ns:null,outcome:'OBSERVED',fact_count:1,
      quick_ping_fact_evidence:null,first_probe_received_at:null,last_probe_received_at:null}
    const result={site_id:scope.siteId,launch_id:scope.launchId,items:[row],next_cursor:null,unknown_time_count:0}
    mocks.apiRequest.mockResolvedValueOnce(result).mockResolvedValueOnce(result).mockResolvedValueOnce({...result,items:[{...row,role:'PRIMARY'}]}).mockResolvedValueOnce(result)
    const history=wrapper.get('[data-testid="v2-task-history"]')
    await history.get('[data-testid="v2-task-history-query"]').trigger('click');await flushPromises()
    expect(history.get('tbody').text()).toContain('当前登记地址 127.0.0.1')
    expect(history.get('tbody').text()).toContain('采集时备用')
    await history.get('[data-testid="v2-task-history-filter-device"]').trigger('click');await flushPromises()
    const selected=new URL(mocks.apiRequest.mock.calls[1][0],'http://localhost').searchParams
    expect(selected.get('device_id')).toBe('11');expect(selected.has('address_id')).toBe(false)
    await history.get('[data-testid="v2-task-history-filter-address"]').trigger('click');await flushPromises()
    const exact=new URL(mocks.apiRequest.mock.calls[2][0],'http://localhost').searchParams
    expect(exact.get('device_id')).toBe('11');expect(exact.get('address_id')).toBe('22');expect(exact.get('role')).toBe('BACKUP')
    expect(history.find('[data-testid="v2-task-history-filter-address"]').exists()).toBe(false)
    expect(history.get('[data-testid="v2-task-history-target"]').text()).toContain('当前登记地址 127.0.0.1')
    expect(history.get('[data-testid="v2-task-history-target"]').text()).toContain('采集时备用')
    await history.get('[data-testid="v2-task-history-clear-target"]').trigger('click');await flushPromises()
    expect(new URL(mocks.apiRequest.mock.calls[3][0],'http://localhost').searchParams.has('device_id')).toBe(false)
    expect(history.find('[data-testid="v2-task-history-filter-address"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it.each([
    { operation: 'AC_FIT_AP_RESOURCES', route: 'ac-fit-ap-resources', kind: 'ac', heading: 'AC/FIT-AP 历史批次' },
    { operation: 'FIT_AP_OPTICAL', route: 'fit-ap-optical', kind: 'optical', heading: 'FIT-AP 光功率历史批次' },
  ])('finds the original $operation batch from a historical task and keeps unsettled rows read-only', async ({ operation, route, kind, heading }) => {
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': AlertStub, 'el-skeleton': true, RouterLink: true } } })
    const task = { task_id: 30, session_id: 31, operation, state: 'DISPATCH_CLAIMED',
      device_id: 11, address_id: 22, role: 'BACKUP', device_name: null, current_address: '192.0.2.50',
      admitted_at_ns: 100, completed_at_ns: null, outcome: null, fact_count: null, raw_receipt_sha256: null,
      quick_ping_fact_evidence: null, first_probe_received_at: null, last_probe_received_at: null }
    const historyPage = { site_id: scope.siteId, launch_id: scope.launchId, items: [task], next_cursor: null, unknown_time_count: 0 }
    const batch = { site_id: scope.siteId, launch_id: scope.launchId, batch_launch_id: 'b'.repeat(32), batch_id: 'c'.repeat(32),
      status: 'drain_unconfirmed', selected_count: 2, items: [{
        task_id: '30', session_id: '31', address_id: '22', role: 'BACKUP', name: null, address: '192.0.2.23',
        ...(kind === 'optical' ? { device_id: '11', ac_id: '12' } : { ac_id: '11' }),
        state: 'drain_unconfirmed', reason: 'prior_launch_drain_unconfirmed', fact_count: null, raw_receipt_sha256: null,
      }] }
    try {
      await flushPromises()
      const history = wrapper.get('[data-testid="v2-task-history"]')
      const query = history.get('[data-testid="v2-task-history-query"]')
      mocks.apiRequest.mockResolvedValueOnce(historyPage).mockResolvedValueOnce(batch)
      await query.trigger('click')
      await flushPromises()
      const action = () => history.get('[data-testid="v2-task-' + kind + '-prior-batch"]')
      await action().trigger('click')
      await flushPromises()
      const [path, options] = mocks.apiRequest.mock.lastCall!
      const url = new URL(path, 'http://localhost')
      expect(url.pathname).toBe('/api/v2/integer/catalog/' + route + '/batch/status')
      expect(Object.fromEntries(url.searchParams)).toEqual({ site_id: scope.siteId, requested_launch_id: scope.launchId, task_id: '30', session_id: '31' })
      expect(options.method).toBeUndefined()
      const detail = () => history.find('[data-testid="v2-task-' + kind + '-prior-batch-detail"]')
      expect(detail().get('h4').text()).toBe(heading)
      if (kind === 'optical') expect(detail().findAll('td').slice(0, 2).map(cell => cell.text())).toEqual(['11', '12'])
      expect(detail().text()).toContain('排空未确认 · 已登记 1 / 2 个选中目标')
      expect(detail().text()).toContain('192.0.2.23 · 备用')
      expect(detail().text()).not.toContain('192.0.2.50')
      expect(detail().findAll('button').map(button => button.text())).toEqual(['关闭批次'])

      let finishBatch!: (value: typeof batch) => void
      mocks.apiRequest.mockImplementationOnce(() => new Promise(resolve => { finishBatch = resolve }))
        .mockResolvedValueOnce({ ...historyPage, items: [] })
      await action().trigger('click')
      const request = mocks.apiRequest.mock.lastCall?.[1].signal
      await query.trigger('click')
      expect(request?.aborted).toBe(true)
      finishBatch(batch)
      await flushPromises()
      expect(detail().exists()).toBe(false)
    } finally {
      wrapper.unmount()
      mocks.apiRequest.mockReset()
    }
  })

  it('keeps exact historical address filtering when the current address is gone', async () => {
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    const row={session_id:31,task_id:30,operation:'SWITCH_LLDP',state:'COMPLETED',device_id:11,address_id:22,role:'BACKUP',
      device_name:null,current_address:null,admitted_at_ns:100,completed_at_ns:200,outcome:'OBSERVED',fact_count:1,
      raw_receipt_sha256:'b'.repeat(64),quick_ping_fact_evidence:null,first_probe_received_at:null,last_probe_received_at:null}
    const result={site_id:scope.siteId,launch_id:scope.launchId,items:[row],next_cursor:null,unknown_time_count:0}
    mocks.apiRequest.mockResolvedValue(result)
    const history=wrapper.get('[data-testid="v2-task-history"]')
    await history.get('[data-testid="v2-task-history-query"]').trigger('click');await flushPromises()
    expect(history.text()).toContain('无当前设备登记')
    expect(history.get('tbody').text()).toContain('采集时备用')
    expect(history.get('tbody').text()).not.toContain('当前登记地址')
    await history.get('[data-testid="v2-task-history-filter-address"]').trigger('click');await flushPromises()
    const sent=new URL(mocks.apiRequest.mock.calls[1][0],'http://localhost').searchParams
    expect(sent.get('device_id')).toBe('11');expect(sent.get('address_id')).toBe('22');expect(sent.get('role')).toBe('BACKUP')
    expect(history.get('[data-testid="v2-task-history-target"]').text()).toContain('历史管理地址')
    expect(history.get('[data-testid="v2-task-history-target"]').text()).toContain('采集时备用')
    expect(history.find('[data-testid="v2-task-switch-lldp-neighbors"]').exists()).toBe(true)
    expect(history.find('[data-testid="v2-persisted-task-raw"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it.each([true, false])('replays the selected AC address and discards late Raw (resource clock present: %s)', async (withResourceClock) => {
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': AlertStub, 'el-skeleton': true, RouterLink: true } } })
    const receipt = 'b'.repeat(64)
    const primaryReceipt = 'c'.repeat(64)
    const command = 'display wlan ap all connection-record'
    const reportCommand = 'display wlan ap statistics switch-over-record'
    const resourceObservation = new Date('2026-12-23T04:56:07Z')
    const older = { session_id: 31, task_id: 30, operation: 'AC_FIT_AP_RESOURCES', state: 'COMPLETED',
      device_id: 11, address_id: 22, role: 'BACKUP', device_name: null, current_address: null,
      admitted_at_ns: 100, completed_at_ns: 200, outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: receipt,
      quick_ping_fact_evidence: null, first_probe_received_at: null, last_probe_received_at: null }
    const newer = { ...older, session_id: 33, task_id: 32, address_id: 23, role: 'PRIMARY', raw_receipt_sha256: primaryReceipt }
    mocks.apiRequest.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [newer, older], next_cursor: null, unknown_time_count: 0 })
    function rawResponse(body: string, receiptDigest: string) {
      return new Response(body, { headers: { 'cache-control': 'no-store', 'content-type': 'application/octet-stream',
        'x-netconsole-raw-payload-sha256': createHash('sha256').update(body).digest('hex'),
        'x-netconsole-raw-receipt-sha256': receiptDigest } })
    }
    let finishOlder!: (response: Response) => void
    const fetchRaw = vi.fn().mockImplementationOnce(() => new Promise<Response>(resolve => { finishOlder = resolve }))
      .mockResolvedValueOnce(rawResponse(JSON.stringify({ [command]: '', [reportCommand]: 'device report bytes' }), primaryReceipt))
      .mockResolvedValueOnce(rawResponse(JSON.stringify({ [command]: 'AP-OLD Run\n'.repeat(900) }), receipt))
      .mockResolvedValueOnce(rawResponse(JSON.stringify({ 'display wlan ap all': 'AP ledger' }), receipt))
      .mockResolvedValueOnce(rawResponse(JSON.stringify({ [command]: 'wrong receipt' }), primaryReceipt))
    vi.stubGlobal('fetch', fetchRaw)
    try {
      await flushPromises()
      const history = wrapper.get('[data-testid="v2-task-history"]')
      const preview = () => history.get('[data-testid="v2-task-ac-connection-preview"]')
      const action = (index: number) => history.findAll('[data-testid="v2-task-ac-connection-raw"]')[index]!
      await history.get('[data-testid="v2-task-history-query"]').trigger('click')
      await flushPromises()
      expect(history.get('tbody').text()).toContain('无当前设备登记')
      await action(1).trigger('click')
      expect(fetchRaw).toHaveBeenCalledTimes(1)
      const [olderUrl, olderRequest] = fetchRaw.mock.calls[0]!
      const target = new URL(olderUrl)
      expect(target.pathname).toBe('/api/v2/integer/tasks/history/30/raw')
      expect(Object.fromEntries(target.searchParams)).toEqual({ site_id: scope.siteId, requested_launch_id: scope.launchId,
        session_id: '31', receipt_sha256: receipt })
      mocks.apiRequest.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId, task_id: '32', session_id: '33',
        ac_id: '11', address_id: '23', role: 'PRIMARY', raw_receipt_sha256: primaryReceipt, captured_address: '192.0.2.45',
        ...(withResourceClock ? { observed_at_ns: String(BigInt(resourceObservation.getTime()) * 1000000n) } : {}),
        status: 'observed', records: [{ reported_ap_name: 'AP-01', ap_mac: '001122334455', device_time: '01-10/15:51:27',
          reason: 'VSRP', result: 'Success', tunnel_down_reason: 'No reason' }] })
      await action(0).trigger('click')
      expect(olderRequest.signal.aborted).toBe(true)
      await vi.waitFor(() => expect(preview().text()).toContain('Task 32 · Session 33 · AC 11 · 地址 ID 23 · 采集时主用'))
      expect(preview().text()).toContain('此命令的原始回显为空。')
      await vi.waitFor(() => expect(preview().text()).toContain('AP-0100112233445501-10/15:51:27VSRPSuccessNo reason'))
      expect(preview().text()).toContain('设备原报时间')
      expect(preview().text()).toContain('AC 基础资源观测时间（本机时区） ' + (withResourceClock ? resourceObservation.toLocaleString() : '—'))
      expect(preview().get('details pre').text()).toBe('device report bytes')
      const reportRequest = new URL(mocks.apiRequest.mock.calls.at(-1)![0], 'http://localhost')
      expect(reportRequest.pathname).toBe('/api/v2/integer/catalog/ac-fit-ap-resources/switch-over-report')
      expect(Object.fromEntries(reportRequest.searchParams)).toEqual({ site_id: scope.siteId, requested_launch_id: scope.launchId,
        task_id: '32', session_id: '33', receipt_sha256: primaryReceipt })
      finishOlder(rawResponse(JSON.stringify({ [command]: 'stale command' }), receipt))
      await flushPromises()
      expect(preview().text()).not.toContain('stale command')

      await action(1).trigger('click')
      await vi.waitFor(() => expect(preview().text()).toContain('Task 30 · Session 31 · AC 11 · 地址 ID 22 · 采集时备用'))
      expect(preview().get('pre').text()).toContain('AP-OLD Run')
      expect(preview().get('pre').text().length).toBeLessThanOrEqual(8192)
      expect(preview().text()).toContain('回显预览已截断')
      await action(1).trigger('click')
      await vi.waitFor(() => expect(preview().text()).toContain('未保留此命令回显'))
      await action(1).trigger('click')
      await flushPromises()
      expect(history.get('[role="alert"]').text()).toContain('原始回显无法核实')
      expect(history.find('[data-testid="v2-task-ac-connection-preview"]').exists()).toBe(false)
      expect(history.findAll('[data-testid="v2-persisted-task-raw"]')).toHaveLength(2)
    } finally {
      wrapper.unmount()
      vi.unstubAllGlobals()
    }
  })

  it('opens the exact selected historical switch port Facts, never Current, and removes stale detail',async()=>{
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    const row={session_id:29,task_id:28,operation:'SWITCH_PORT_INVENTORY',state:'COMPLETED',device_id:11,address_id:22,role:'BACKUP',
      device_name:'历史交换机',current_address:'127.0.0.1',admitted_at_ns:100,completed_at_ns:200,outcome:'OBSERVED',fact_count:1,raw_receipt_sha256:'a'.repeat(64),
      quick_ping_fact_evidence:null,first_probe_received_at:null,last_probe_received_at:null}
    const list={site_id:scope.siteId,launch_id:scope.launchId,items:[row],next_cursor:null,unknown_time_count:0}
    const exact={site_id:scope.siteId,launch_id:scope.launchId,task_id:28,session_id:29,device_id:11,address_id:22,role:'BACKUP',observed_at_ns:200,
      receipt_sha256:row.raw_receipt_sha256,captured_address:'192.0.2.82',vendor:'H3C',evidence:'NATIVE_RAW_REPARSED_COMMITTED_FACTS',items:[{interface_name:'GigabitEthernet1/0/1',rx_power:'-2.10'}]}
    mocks.apiRequest.mockResolvedValueOnce(list).mockResolvedValueOnce(exact).mockResolvedValueOnce({...exact,role:'PRIMARY'})
    const history=wrapper.get('[data-testid="v2-task-history"]')
    await history.get('[data-testid="v2-task-history-query"]').trigger('click');await flushPromises()
    await history.get('[data-testid="v2-task-switch-port-facts"]').trigger('click');await flushPromises()
    const sent=new URL(mocks.apiRequest.mock.calls[1][0],'http://localhost')
    expect(sent.pathname).toBe('/api/v2/integer/tasks/history/28/switch-port-facts')
    expect(sent.searchParams.get('session_id')).toBe('29')
    expect(history.get('[data-testid="v2-task-switch-port-detail"]').text()).toContain('192.0.2.82')
    expect(history.get('[data-testid="v2-task-switch-port-detail"]').text()).toContain('-2.10')
    await history.get('[data-testid="v2-task-switch-port-facts"]').trigger('click');await flushPromises()
    expect(history.find('[data-testid="v2-task-switch-port-detail"]').exists()).toBe(false)
    expect(history.text()).toContain('端口 Facts 无法核实')
    wrapper.unmount()
  })

  it.each(['copy', 'mismatched-ready', 'unavailable-ready'] as const)('keeps formal task history actions closed for %s runtime readiness', async readiness => {
    if (readiness === 'unavailable-ready') mocks.getIntegerRuntimeReady.mockRejectedValue(new Error('unavailable'))
    else mocks.getIntegerRuntimeReady.mockResolvedValue({
      model: 'netconsole-v2-integer', schema_version: 1, site_id: readiness === 'copy' ? scope.siteId : '42',
      launch_id: scope.launchId, status: 'ready', profile: 'persistent-readonly', stopped_copy_readonly: readiness === 'copy',
    })
    mocks.getIntegerUnattendedTasks.mockRejectedValue(new Error('no live owner'))
    const row = { session_id: 29, task_id: 28, operation: 'SWITCH_PORT_INVENTORY', state: 'COMPLETED',
      device_id: 11, address_id: 22, role: 'BACKUP', device_name: '副本交换机', current_address: '192.0.2.82',
      admitted_at_ns: 100, completed_at_ns: 200, outcome: 'OBSERVED', fact_count: 1,
      raw_receipt_sha256: 'a'.repeat(64), quick_ping_fact_evidence: null, first_probe_received_at: null, last_probe_received_at: null }
    mocks.apiRequest.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId, next_cursor: null, unknown_time_count: 0,
      items: [row, { ...row, session_id: 27, task_id: 26, operation: 'SWITCH_LLDP' }] })
    const wrapper = mount(JobCenterView, {global: {stubs: {'el-button': ButtonStub, 'el-alert': true, 'el-skeleton': true, RouterLink: true}}})
    try {
      await flushPromises()
      const history = wrapper.get('[data-testid="v2-task-history"]')
      await history.get('[data-testid="v2-task-history-query"]').trigger('click'); await flushPromises()
      expect(history.findAll('tbody tr')).toHaveLength(2)
      for (const action of ['v2-persisted-task-raw', 'v2-task-switch-port-facts', 'v2-task-switch-lldp-neighbors'])
        expect(history.find(`[data-testid="${action}"]`).exists()).toBe(false)
      expect(mocks.apiRequest).toHaveBeenCalledTimes(1)
      expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('discards in-flight exact history when a refreshed runtime is identified as a copy', async () => {
    const row = { session_id: 29, task_id: 28, operation: 'SWITCH_LLDP', state: 'COMPLETED',
      device_id: 11, address_id: 22, role: 'BACKUP', device_name: '原站交换机', current_address: '192.0.2.82',
      admitted_at_ns: 100, completed_at_ns: 200, outcome: 'OBSERVED', fact_count: 1,
      raw_receipt_sha256: 'a'.repeat(64), quick_ping_fact_evidence: null, first_probe_received_at: null, last_probe_received_at: null }
    let release!: (value: unknown) => void
    mocks.apiRequest.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId, next_cursor: null, unknown_time_count: 0, items: [row] })
      .mockImplementationOnce(() => new Promise(resolve => { release = resolve }))
    const wrapper = mount(JobCenterView, {global: {stubs: {'el-button': ButtonStub, 'el-alert': true, 'el-skeleton': true, RouterLink: true}}})
    try {
      await flushPromises()
      const history = wrapper.get('[data-testid="v2-task-history"]')
      await history.get('[data-testid="v2-task-history-query"]').trigger('click'); await flushPromises()
      await history.get('[data-testid="v2-task-switch-lldp-neighbors"]').trigger('click'); await flushPromises()
      const signal = mocks.apiRequest.mock.calls[1][1].signal as AbortSignal
      expect(signal.aborted).toBe(false)
      mocks.getIntegerRuntimeReady.mockResolvedValue({model: 'netconsole-v2-integer', schema_version: 1,
        site_id: scope.siteId, launch_id: scope.launchId, status: 'ready', profile: 'persistent-readonly', stopped_copy_readonly: true})
      await wrapper.get('[data-testid="v2-task-refresh"]').trigger('click'); await flushPromises()
      expect(signal.aborted).toBe(true)
      release({}); await flushPromises()
      expect(wrapper.find('[data-testid="v2-task-switch-lldp-detail"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="v2-persisted-task-raw"]').exists()).toBe(false)
      expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
    } finally { release?.({}); wrapper.unmount() }
  })

  it('shows copy history without exposing original Raw or exact switch history actions', async () => {
    const row = {
      session_id: 29, task_id: 28, operation: 'SWITCH_PORT_INVENTORY', state: 'COMPLETED',
      device_id: 11, address_id: 22, role: 'BACKUP', device_name: '副本交换机', current_address: '192.0.2.82',
      admitted_at_ns: 100, completed_at_ns: 200, outcome: 'OBSERVED', fact_count: 1,
      raw_receipt_sha256: 'a'.repeat(64), quick_ping_fact_evidence: null,
      first_probe_received_at: null, last_probe_received_at: null,
    }
    mocks.apiRequest.mockResolvedValueOnce({
      site_id: scope.siteId, launch_id: scope.launchId, next_cursor: null, unknown_time_count: 0,
      items: [row, { ...row, session_id: 27, task_id: 26, operation: 'SWITCH_LLDP' }],
    })
    const wrapper = mount(PersistentTaskHistory, {
      props: { ...scope, copyReadonly: true },
      global: { stubs: { 'el-button': ButtonStub, RouterLink: true } },
    })
    try {
      await wrapper.get('[data-testid="v2-task-history-query"]').trigger('click')
      await flushPromises()
      const rows = wrapper.findAll('tbody tr')
      expect(rows).toHaveLength(2)
      expect(rows[0].text()).toContain('交换机端口')
      expect(rows[1].text()).toContain('交换机 LLDP')
      expect(wrapper.text()).not.toContain('原始证据')
      for (const action of ['v2-persisted-task-raw', 'v2-task-switch-port-facts', 'v2-task-switch-lldp-neighbors']) {
        expect(wrapper.find(`[data-testid="${action}"]`).exists()).toBe(false)
      }
      expect(mocks.apiRequest).toHaveBeenCalledTimes(1)
      expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  })

  it('preserves the current task history page and cursor when loading the next page fails', async () => {
    const row = {
      session_id: 29, task_id: 28, operation: 'HEARTBEAT', state: 'COMPLETED',
      device_id: 11, address_id: 22, role: 'BACKUP', device_name: '历史设备', current_address: '192.0.2.82',
      admitted_at_ns: 100, completed_at_ns: 200, outcome: 'OBSERVED', fact_count: 1,
      raw_receipt_sha256: 'a'.repeat(64), quick_ping_fact_evidence: null,
      first_probe_received_at: null, last_probe_received_at: null,
    }
    mocks.apiRequest
      .mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId, next_cursor: 10, unknown_time_count: 0, items: [row] })
      .mockRejectedValueOnce(new Error('下一页暂时不可用'))
      .mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId, next_cursor: null, unknown_time_count: 0, items: [{ ...row, session_id: 9, task_id: 8 }] })
    const wrapper = mount(PersistentTaskHistory, {
      props: scope,
      global: { stubs: { 'el-button': ButtonStub, 'el-alert': AlertStub, RouterLink: true } },
    })
    try {
      await wrapper.get('[data-testid="v2-task-history-query"]').trigger('click')
      await flushPromises()
      expect(wrapper.findAll('tbody tr')).toHaveLength(1)
      expect(wrapper.text()).toContain('Task 28')

      const nextPage = wrapper.get('[data-testid="v2-task-history-next"]')
      await nextPage.trigger('click')
      await flushPromises()

      expect(wrapper.findAll('tbody tr')).toHaveLength(1)
      expect(wrapper.text()).toContain('Task 28')
      expect(wrapper.get('[role="alert"]').text()).toContain('下一页暂时不可用')
      expect((nextPage.element as HTMLButtonElement).disabled).toBe(false)
      expect(new URL(mocks.apiRequest.mock.calls[1][0], 'http://localhost').searchParams.get('before_session_id')).toBe('10')

      await nextPage.trigger('click')
      await flushPromises()

      expect(new URL(mocks.apiRequest.mock.calls[2][0], 'http://localhost').searchParams.get('before_session_id')).toBe('10')
      expect(wrapper.text()).toContain('Task 8')
      expect(wrapper.text()).not.toContain('Task 28')
    } finally {
      wrapper.unmount()
    }
  })

  it('reads exact completed configuration Facts from the selected persisted task',async()=>{
    const row={session_id:29,task_id:28,operation:'CONFIG_SNAPSHOT',state:'COMPLETED',device_id:11,address_id:22,role:'BACKUP',
      device_name:'历史交换机',current_address:'127.0.0.1',admitted_at_ns:100,completed_at_ns:200,outcome:'OBSERVED',fact_count:2,
      raw_receipt_sha256:'a'.repeat(64),quick_ping_fact_evidence:null,first_probe_received_at:null,last_probe_received_at:null}
    const list={site_id:scope.siteId,launch_id:scope.launchId,items:[row],next_cursor:null,unknown_time_count:0}
    const content={site_id:scope.siteId,launch_id:scope.launchId,device_id:'11',address_id:'22',task_id:'28',observed_at_ns:'200',
      running:'system-view\ninterface X',saved:'system-view\nsave',comparison:null}
    mocks.apiRequest.mockResolvedValueOnce(list).mockResolvedValueOnce(content)
    const wrapper=mount(PersistentTaskHistory,{props:scope,global:{stubs:{'el-button':ButtonStub,RouterLink:true}}})
    try{
      await wrapper.get('[data-testid="v2-task-history-query"]').trigger('click');await flushPromises()
      await wrapper.get('[data-testid="v2-task-config-facts"]').trigger('click');await flushPromises()
      const request=new URL(mocks.apiRequest.mock.calls[1][0],'http://localhost')
      expect(request.pathname).toBe('/api/v2/integer/catalog/config-snapshot/28')
      expect(request.searchParams.get('device_id')).toBe('11')
      expect(request.searchParams.get('address_id')).toBe('22')
      expect(wrapper.get('[data-testid="v2-task-config-running"]').text()).toContain('interface X')
      expect(wrapper.get('[data-testid="v2-task-config-saved"]').text()).toContain('save')
    }finally{wrapper.unmount()}
  })

  it('hides configuration Facts without a complete receipt and reports exact-reader failures',async()=>{
    const base={session_id:29,task_id:28,operation:'CONFIG_SNAPSHOT',state:'COMPLETED',device_id:11,address_id:22,role:'BACKUP',
      device_name:'历史交换机',current_address:'127.0.0.1',admitted_at_ns:100,completed_at_ns:200,outcome:'OBSERVED',fact_count:2,
      raw_receipt_sha256:'a'.repeat(64),quick_ping_fact_evidence:null,first_probe_received_at:null,last_probe_received_at:null}
    mocks.apiRequest.mockResolvedValueOnce({site_id:scope.siteId,launch_id:scope.launchId,items:[{...base,fact_count:null,raw_receipt_sha256:null}],next_cursor:null,unknown_time_count:0})
      .mockResolvedValueOnce({site_id:scope.siteId,launch_id:scope.launchId,items:[base],next_cursor:null,unknown_time_count:0})
      .mockRejectedValueOnce(new Error('snapshot unavailable'))
    const wrapper=mount(PersistentTaskHistory,{props:scope,global:{stubs:{'el-button':ButtonStub,RouterLink:true}}})
    try{
      const query=wrapper.get('[data-testid="v2-task-history-query"]')
      await query.trigger('click');await flushPromises()
      expect(wrapper.find('[data-testid="v2-task-config-facts"]').exists()).toBe(false)
      await query.trigger('click');await flushPromises()
      await wrapper.get('[data-testid="v2-task-config-facts"]').trigger('click');await flushPromises()
      expect(wrapper.find('[data-testid="v2-task-config-detail"]').exists()).toBe(false)
      expect(wrapper.get('[role="alert"]').text()).toContain('配置 Facts 无法核实')
    }finally{wrapper.unmount()}
  })

  it('aborts and discards an outdated configuration Facts response after re-query',async()=>{
    const row={session_id:29,task_id:28,operation:'CONFIG_SNAPSHOT',state:'COMPLETED',device_id:11,address_id:22,role:'BACKUP',
      device_name:'历史交换机',current_address:'127.0.0.1',admitted_at_ns:100,completed_at_ns:200,outcome:'OBSERVED',fact_count:2,
      raw_receipt_sha256:'a'.repeat(64),quick_ping_fact_evidence:null,first_probe_received_at:null,last_probe_received_at:null}
    const list={site_id:scope.siteId,launch_id:scope.launchId,items:[row],next_cursor:null,unknown_time_count:0}
    let release!:(value:unknown)=>void
    mocks.apiRequest.mockResolvedValueOnce(list).mockImplementationOnce(()=>new Promise(resolve=>{release=resolve})).mockResolvedValueOnce(list)
    const wrapper=mount(PersistentTaskHistory,{props:scope,global:{stubs:{'el-button':ButtonStub,RouterLink:true}}})
    try{
      const query=wrapper.get('[data-testid="v2-task-history-query"]')
      await query.trigger('click');await flushPromises()
      await wrapper.get('[data-testid="v2-task-config-facts"]').trigger('click');await flushPromises()
      const signal=mocks.apiRequest.mock.calls[1][1].signal as AbortSignal
      expect(signal.aborted).toBe(false)
      await query.trigger('click');await flushPromises()
      expect(signal.aborted).toBe(true)
      release({site_id:scope.siteId,launch_id:scope.launchId,device_id:'11',address_id:'22',task_id:'28',observed_at_ns:'200',running:'old',saved:'old',comparison:null})
      await flushPromises()
      expect(wrapper.find('[data-testid="v2-task-config-detail"]').exists()).toBe(false)
    }finally{release?.({});wrapper.unmount()}
  })

  it('shows verified original LLDP neighbors with no historical Static association inference',async()=>{
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    const row={session_id:29,task_id:28,operation:'SWITCH_LLDP',state:'COMPLETED',device_id:11,address_id:22,role:'BACKUP',
      device_name:'历史交换机',current_address:'127.0.0.1',admitted_at_ns:100,completed_at_ns:200,outcome:'OBSERVED',fact_count:1,raw_receipt_sha256:'a'.repeat(64),
      quick_ping_fact_evidence:null,first_probe_received_at:null,last_probe_received_at:null}
    const list={site_id:scope.siteId,launch_id:scope.launchId,items:[row],next_cursor:null,unknown_time_count:0}
    const exact={site_id:scope.siteId,launch_id:scope.launchId,task_id:28,session_id:29,device_id:11,address_id:22,role:'BACKUP',observed_at_ns:200,
      receipt_sha256:row.raw_receipt_sha256,captured_address:'192.0.2.82',vendor:'ZTE',evidence:'NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS',
      items:[{local_interface:'xgei-0/1/1/2',neighbor_sysname:'REPORTED-NEIGHBOR',neighbor_interface:null,neighbor_ip:'192.0.2.27'}]}
    mocks.apiRequest.mockResolvedValueOnce(list).mockResolvedValueOnce(exact).mockResolvedValueOnce({...exact,evidence:'NATIVE_RAW_REPARSED_COMMITTED_FACTS'})
    const history=wrapper.get('[data-testid="v2-task-history"]')
    await history.get('[data-testid="v2-task-history-query"]').trigger('click');await flushPromises()
    await history.get('[data-testid="v2-task-switch-lldp-neighbors"]').trigger('click');await flushPromises()
    const sent=new URL(mocks.apiRequest.mock.calls[1][0],'http://localhost')
    expect(sent.pathname).toBe('/api/v2/integer/tasks/history/28/switch-lldp-neighbors')
    expect(sent.searchParams.get('session_id')).toBe('29')
    const details=history.get('[data-testid="v2-task-switch-lldp-detail"]')
    expect(details.text()).toContain('REPORTED-NEIGHBOR')
    expect(details.text()).toContain('192.0.2.27')
    expect(details.text()).toContain('未报告')
    expect(details.text()).toContain('不使用当前邻居')
    await history.get('[data-testid="v2-task-switch-lldp-neighbors"]').trigger('click');await flushPromises()
    expect(history.find('[data-testid="v2-task-switch-lldp-detail"]').exists()).toBe(false)
    expect(history.text()).toContain('LLDP 原始邻居无法核实')
    wrapper.unmount()
  })

  it('accepts local calendar time with explicit task/probe semantics and preserves unknown counts', async () => {
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    const history=wrapper.get('[data-testid="v2-task-history"]')
    await history.get('[data-testid="v2-task-history-time-kind"]').setValue('QUICK_PING_PROBE')
    await history.get('[data-testid="v2-task-history-query"]').trigger('click')
    await flushPromises()
    expect(mocks.apiRequest).not.toHaveBeenCalled()
    const from='2026-12-21T08:00',before='2026-12-21T09:00'
    await history.get('[data-testid="v2-task-history-from"]').setValue(from)
    await history.get('[data-testid="v2-task-history-before"]').setValue(before)
    const empty={site_id:scope.siteId,launch_id:scope.launchId,items:[],next_cursor:30,unknown_time_count:2}
    mocks.apiRequest.mockResolvedValueOnce(empty).mockResolvedValueOnce({...empty,next_cursor:null})
    await history.get('[data-testid="v2-task-history-query"]').trigger('click')
    await flushPromises()
    const sent=new URL(mocks.apiRequest.mock.calls[0][0],'http://localhost').searchParams
    expect(sent.get('time_kind')).toBe('QUICK_PING_PROBE')
    expect(sent.get('from_at')).toBe(new Date(from).toISOString())
    expect(sent.get('before_at')).toBe(new Date(before).toISOString())
    expect(history.get('[data-testid="v2-task-history-unknown-time"]').text()).toContain('2 条记录')
    await history.get('[data-testid="v2-task-history-next"]').trigger('click')
    await flushPromises()
    const next=new URL(mocks.apiRequest.mock.calls[1][0],'http://localhost').searchParams
    expect(next.get('time_kind')).toBe('QUICK_PING_PROBE')
    expect(next.get('from_at')).toBe(sent.get('from_at'))
    expect(next.get('before_session_id')).toBe('30')
    await history.get('[data-testid="v2-task-history-time-kind"]').setValue('ADMITTED')
    expect(history.find('[data-testid="v2-task-history-unknown-time"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows two exact switch port device jobs and cancels only the selected address',async()=>{
    const snap=snapshot()
    const latest=snap.other_runs.find(run=>run.owner==='switch_port_inventory')!
    Object.assign(latest.tasks[0],{state:'RUNNING',outcome:null,fact_count:null})
    mocks.getIntegerUnattendedTasks.mockResolvedValue({...snap,switch_port_tasks:[
      {task_id:20,session_id:21,operation:'SWITCH_PORT_INVENTORY',state:'RUNNING',outcome:null,fact_count:null,individual_cancel_available:true,target:{address:'192.0.2.81',role:'PRIMARY'}},
      {task_id:22,session_id:23,operation:'SWITCH_PORT_INVENTORY',state:'RUNNING',outcome:null,fact_count:null,individual_cancel_available:true,target:{address:'192.0.2.83',role:'BACKUP'}},
    ]})
    mocks.cancelIntegerFiniteTask.mockResolvedValue({drain:'DRAIN_PENDING',state:'RUNNING'})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    const rows=wrapper.findAll('tr').filter(row=>row.text().includes('交换机端口 · '))
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('192.0.2.81')
    expect(rows[1].text()).toContain('192.0.2.83')
    await rows[1].get('[data-testid="v2-finite-task-stop"]').trigger('click')
    await flushPromises()
    expect(mocks.cancelIntegerFiniteTask).toHaveBeenCalledExactlyOnceWith(scope,{taskId:'22',sessionId:'23',operation:'SWITCH_PORT_INVENTORY'})
    wrapper.unmount()
  })

  it('never sends the previous launch stop after the operator changes site during confirmation',async()=>{
    let release!:(value:boolean)=>void
    mocks.confirm.mockReturnValueOnce(new Promise<boolean>(resolve=>release=resolve))
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    try{
      await flushPromises()
      await wrapper.get('[data-testid="v2-task-stop"]').trigger('click')
      expect(mocks.confirm).toHaveBeenCalledTimes(1)
      await wrapper.get('[data-testid="v2-task-stop"]').trigger('click')
      expect(mocks.confirm).toHaveBeenCalledTimes(1)
      setActiveSiteContext({site_id:'42',display_name:'新局点',revision:'b'.repeat(32)})
      mocks.getRuntimeConfig.mockReturnValue({hostType:'electron',integerPersistentReadOnly:{siteId:'42',launchId:'b'.repeat(32)}})
      release(true);await flushPromises()
      expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
    }finally{wrapper.unmount()}
  })

  it('uses confirmed terminal stop immediately and rejects an older OPEN task read',async()=>{
    const stopped={...snapshot(),state:'DRAINED',terminal_for_launch:true}
    // Host receipt and task evidence are separate; an old task query cannot
    // revoke the exact terminal stop response.
    let release!:(value:ReturnType<typeof snapshot>)=>void
    mocks.stopIntegerUnattended.mockResolvedValueOnce(stopped)
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    try{
      await flushPromises()
      mocks.getIntegerUnattendedTasks.mockReturnValueOnce(new Promise(resolve=>release=resolve))
      await wrapper.get('[data-testid="v2-task-refresh"]').trigger('click')
      await wrapper.get('[data-testid="v2-task-stop"]').trigger('click')
      await flushPromises()
      expect(wrapper.get('[data-testid="v2-job-metrics"]').text()).toContain('已停止')
      expect(wrapper.get('[data-testid="v2-task-stop"]').attributes('disabled')).toBeDefined()
      release(snapshot());await flushPromises()
      expect(wrapper.get('[data-testid="v2-job-metrics"]').text()).toContain('已停止')
      expect(wrapper.get('[data-testid="v2-task-stop"]').attributes('disabled')).toBeDefined()
      expect(mocks.stopIntegerUnattended).toHaveBeenCalledTimes(1)
    }finally{release?.(snapshot());wrapper.unmount()}
  })

  it('rechecks the exact launch even when the integer site stays the same during stop confirmation',async()=>{
    let release!:(value:boolean)=>void
    mocks.confirm.mockReturnValueOnce(new Promise<boolean>(resolve=>release=resolve))
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    try{
      await flushPromises()
      await wrapper.get('[data-testid="v2-task-stop"]').trigger('click')
      setActiveSiteContext({site_id:scope.siteId,display_name:'同局点新启动',revision:'b'.repeat(32)})
      mocks.getRuntimeConfig.mockReturnValue({hostType:'electron',integerPersistentReadOnly:{siteId:scope.siteId,launchId:'b'.repeat(32)}})
      release(true);await flushPromises()
      expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
    }finally{wrapper.unmount()}
  })

  it('allows a confirmed pending drain to be retried without waiting for task or resource evidence',async()=>{
    const pending={...snapshot(),state:'DRAIN_PENDING',terminal_for_launch:true}
    const drained={...snapshot(),state:'DRAINED',terminal_for_launch:true}
    mocks.stopIntegerUnattended.mockResolvedValueOnce(pending).mockResolvedValueOnce(drained)
    let release!:(value:ReturnType<typeof snapshot>)=>void
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    try{
      await flushPromises()
      mocks.getIntegerUnattendedTasks.mockReturnValueOnce(new Promise(resolve=>release=resolve))
      const stop=wrapper.get('[data-testid="v2-task-stop"]')
      await stop.trigger('click');await flushPromises()
      expect(stop.text()).toBe('继续确认排空')
      expect(stop.attributes('disabled')).toBeUndefined()
      await stop.trigger('click');await flushPromises()
      expect(wrapper.get('[data-testid="v2-job-metrics"]').text()).toContain('已停止')
      expect(stop.attributes('disabled')).toBeDefined()
      expect(mocks.stopIntegerUnattended).toHaveBeenCalledTimes(2)
      release(snapshot());await flushPromises()
      expect(wrapper.get('[data-testid="v2-job-metrics"]').text()).toContain('已停止')
    }finally{release?.(snapshot());wrapper.unmount()}
  })

  it('retains independently confirmed finalization failure instead of reporting a clean archive or re-enabling Stop',async()=>{
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    try{
      await flushPromises()
      mocks.stopIntegerUnattended.mockRejectedValueOnce(new Error('finalization failed'))
      mocks.getIntegerUnattendedStatus.mockResolvedValueOnce({...snapshot(),state:'DRAIN_FAILED',terminal_for_launch:true})
      mocks.getIntegerUnattendedTasks.mockRejectedValueOnce(new Error('task history unavailable'))
      await wrapper.get('[data-testid="v2-task-stop"]').trigger('click');await flushPromises()
      expect(wrapper.get('[data-testid="v2-job-metrics"]').text()).toContain('停止未确认')
      expect(wrapper.get('[data-testid="v2-task-stop"]').attributes('disabled')).toBeDefined()
      expect(wrapper.get('[data-testid="v2-job-metrics"]').text()).not.toContain('已停止')
      expect(mocks.stopIntegerUnattended).toHaveBeenCalledTimes(1)
    }finally{wrapper.unmount()}
  })

  it('shows two exact MESH device owners and cancels only the selected address',async()=>{
    const snap=snapshot()
    const latest=snap.other_runs.find(run=>run.owner==='mr_mesh_link')!
    Object.assign(latest.tasks[0],{task_id:14,session_id:15,state:'RUNNING',outcome:null,fact_count:null})
    mocks.getIntegerUnattendedTasks.mockResolvedValue({...snap,mesh_tasks:[
      {task_id:14,session_id:15,operation:'MR_MESH_LINK',state:'RUNNING',outcome:null,fact_count:null,individual_cancel_available:true,target:{device_id:11,address_id:21,address:'192.0.2.81',role:'PRIMARY'}},
      {task_id:22,session_id:23,operation:'MR_MESH_LINK',state:'RUNNING',outcome:null,fact_count:null,individual_cancel_available:true,target:{device_id:12,address_id:22,address:'192.0.2.83',role:'BACKUP'}},
    ]})
    mocks.cancelIntegerFiniteTask.mockResolvedValue({drain:'DRAIN_PENDING',state:'RUNNING'})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    const rows=wrapper.findAll('tr').filter(row=>row.text().includes('MR Mesh-Link · '))
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('192.0.2.81')
    expect(rows[1].text()).toContain('192.0.2.83')
    await rows[1].get('[data-testid="v2-finite-task-stop"]').trigger('click')
    await flushPromises()
    expect(mocks.cancelIntegerFiniteTask).toHaveBeenCalledExactlyOnceWith(scope,{taskId:'22',sessionId:'23',operation:'MR_MESH_LINK'})
    wrapper.unmount()
  })

  it('shows and cancels the exact MR Channel Busy task in Product JobCenter',async()=>{
    const snap=snapshot()
    mocks.getIntegerUnattendedTasks.mockResolvedValue({...snap,other_runs:[...snap.other_runs,{
      owner:'mr_channel_busy',identity_origin:'HOST_BOUND_SESSION',run_id:null,session_id:'9007199254740999',tasks_binding:'READ',
      tasks:[{task_id:'9007199254740998',session_id:'9007199254740999',operation:'MR_CHANNEL_BUSY',state:'RUNNING',
        outcome:null,fact_count:null,individual_cancel_available:true}],
    }]})
    mocks.cancelIntegerFiniteTask.mockResolvedValue({drain:'DRAIN_PENDING',state:'RUNNING'})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    await flushPromises()
    const row=wrapper.findAll('tr').find(item=>item.text().includes('MR 信道忙闲'))
    expect(row).toBeDefined()
    await row!.get('[data-testid="v2-finite-task-stop"]').trigger('click')
    await flushPromises()
    expect(mocks.cancelIntegerFiniteTask).toHaveBeenCalledExactlyOnceWith(scope,{
      taskId:'9007199254740998',sessionId:'9007199254740999',operation:'MR_CHANNEL_BUSY',
    })
    wrapper.unmount()
  })

  it('can stop safely while the first persisted task and resource reads are still pending',async()=>{
    let release!:(value:ReturnType<typeof snapshot>)=>void
    mocks.getIntegerUnattendedTasks.mockReturnValueOnce(new Promise(resolve=>release=resolve))
    mocks.stopIntegerUnattended.mockResolvedValueOnce({...snapshot(),state:'DRAINED',terminal_for_launch:true})
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    try{
      await flushPromises()
      const stop=wrapper.get('[data-testid="v2-task-stop"]')
      expect(stop.attributes('disabled')).toBeUndefined()
      expect(wrapper.text()).toContain('持久任务证据读取中')
      expect(wrapper.text()).toContain('后台采集状态')
      await stop.trigger('click');await flushPromises()
      expect(wrapper.get('[data-testid="v2-job-metrics"]').text()).toContain('已停止')
      expect(stop.attributes('disabled')).toBeDefined()
      expect(mocks.stopIntegerUnattended).toHaveBeenCalledWith(scope)
      release(snapshot());await flushPromises()
      expect(wrapper.get('[data-testid="v2-job-metrics"]').text()).toContain('已停止')
    }finally{release?.(snapshot());wrapper.unmount()}
  })

  it('keeps externally confirmed drain failure when the initial persisted task snapshot arrives late',async()=>{
    let release!:(value:ReturnType<typeof snapshot>)=>void
    const failed=snapshot()
    failed.state='DRAIN_FAILED'
    failed.terminal_for_launch=true
    failed.owners.heartbeat.drain='FINALIZATION_FAILED'
    mocks.getIntegerUnattendedStatus.mockResolvedValueOnce(failed)
    mocks.getIntegerUnattendedTasks.mockReturnValueOnce(new Promise(resolve=>release=resolve))
    const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
    try{
      await flushPromises()
      expect(wrapper.get('[data-testid="v2-task-stop"]').attributes('disabled')).toBeDefined()
      expect(wrapper.text()).toContain('归档未确认')
      release(snapshot());await flushPromises()
      expect(wrapper.get('[data-testid="v2-task-stop"]').attributes('disabled')).toBeDefined()
      expect(wrapper.get('[data-testid="v2-job-metrics"]').text()).toContain('停止未确认')
      expect(wrapper.text()).not.toContain('Task 12')
      expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
    }finally{release?.(snapshot());wrapper.unmount()}
  })

  it('recovers the exact retained Syslog archive without enabling aggregate stop or admission', async () => {
    const marker = { run_id: 10, session_id: 11, previous_drain: 'FINALIZATION_FAILED' } as const
    const failed = { ...snapshot(), state: 'DRAIN_FAILED', terminal_for_launch: true,
      ground_syslog_terminal_recovery: { ...marker, state: 'RETRY_AVAILABLE' } }
    const recovered = { ...failed, state: 'DRAINED',
      ground_syslog_terminal_recovery: { ...marker, state: 'RECOVERED' } }
    mocks.getIntegerUnattendedStatus.mockResolvedValue(failed)
    mocks.getIntegerUnattendedTasks.mockResolvedValue(failed)
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': true, 'el-skeleton': true } } })
    try {
      await flushPromises()
      const retry=wrapper.get('[data-testid="v2-task-syslog-terminal-retry"]')
      mocks.stopIntegerSyslogRun.mockResolvedValueOnce({ drain: 'DRAINED', archive_confirmed: true })
      mocks.getIntegerUnattendedStatus.mockResolvedValue(recovered)
      mocks.getIntegerUnattendedTasks.mockResolvedValue(recovered)
      await retry.trigger('click');await flushPromises()
      expect(mocks.stopIntegerSyslogRun).toHaveBeenCalledExactlyOnceWith(scope,'10','11')
      expect(wrapper.text()).toContain('上次 Syslog 归档失败，本次复核已确认。')
      expect(wrapper.get('[data-testid="v2-task-stop"]').attributes('disabled')).toBeDefined()
      expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('stops through the trusted V2 drain contract without falling back to legacy tasks', async () => {
    const wrapper = mount(JobCenterView, { global: { stubs: { 'el-button': ButtonStub, 'el-alert': true, 'el-skeleton': true } } })
    await flushPromises()

    await wrapper.get('[data-testid="v2-task-stop"]').trigger('click')
    await flushPromises()

    expect(mocks.stopIntegerUnattended).toHaveBeenCalledWith(scope)
    expect(mocks.apiRequest).not.toHaveBeenCalled()
    wrapper.unmount()
  })
it('saves after-restart task Raw with exact historical session and receipt rather than a mounted owner',async()=>{
  const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
  try{
    await flushPromises()
    const row={session_id:29,task_id:28,operation:'HEARTBEAT',state:'COMPLETED',device_id:11,address_id:22,role:'BACKUP',
      device_name:'历史设备',current_address:'192.0.2.9',admitted_at_ns:null,completed_at_ns:null,outcome:'OBSERVED',fact_count:1,
      raw_receipt_sha256:'b'.repeat(64),quick_ping_fact_evidence:null,first_probe_received_at:null,last_probe_received_at:null}
    mocks.apiRequest.mockResolvedValueOnce({site_id:scope.siteId,launch_id:scope.launchId,items:[row],next_cursor:null,unknown_time_count:0})
    const history=wrapper.get('[data-testid="v2-task-history"]')
    await history.get('[data-testid="v2-task-history-query"]').trigger('click');await flushPromises()
    expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
    mocks.downloadBackendResource.mockResolvedValueOnce({status:'cancelled'}).mockResolvedValueOnce({status:'saved'})
    await history.get('[data-testid="v2-persisted-task-raw"]').trigger('click');await flushPromises()
    expect(history.text()).toContain('已取消保存历史 Raw')
    await history.get('[data-testid="v2-persisted-task-raw"]').trigger('click');await flushPromises()
    expect(mocks.downloadBackendResource).toHaveBeenLastCalledWith({apiPath:'/api/v2/integer/tasks/history/28/raw',
      query:{site_id:scope.siteId,requested_launch_id:scope.launchId,session_id:'29',receipt_sha256:'b'.repeat(64)},suggestedName:'NetConsole-V2-HEARTBEAT-28.raw'})
    expect(history.text()).toContain('已校验并保存所选历史 Raw')
    expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
  }finally{wrapper.unmount()}
})

it('loads committed Quick Ping probe receipts on click and uses the existing Main Save As flow per probe',async()=>{
  const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
  try{
    await flushPromises()
    const row={session_id:29,task_id:28,operation:'QUICK_PING',state:'COMPLETED',device_id:11,address_id:22,role:'PRIMARY',
      device_name:'历史设备',current_address:'192.0.2.9',admitted_at_ns:100,completed_at_ns:200,outcome:'COMPLETED',fact_count:3,
      raw_receipt_sha256:null,quick_ping_fact_evidence:'COMMITTED_HISTORY',quick_ping_capture_launch_id:'c'.repeat(32),
      quick_ping_source_id:31,quick_ping_generation_id:32,first_probe_received_at:'2026-12-21T00:00:00Z',
      last_probe_received_at:'2026-12-21T00:00:02Z'}
    const receipts=['a','b','c'].map(value=>value.repeat(64))
    const result={model:'netconsole-v2-integer',schema_version:1,site_id:scope.siteId,launch_id:scope.launchId,
      task_id:28,session_id:29,prior_launch_id:'c'.repeat(32),source_id:31,generation_id:32,
      target:{device_id:11,address_id:22,role:'PRIMARY',approved_address:'192.0.2.9'},facts:receipts.map((raw_receipt_sha256,probe_sequence)=>({probe_sequence,
        received_at:'2026-12-21T00:00:0'+probe_sequence+'Z',outcome:'NO_REPLY',rtt_ms:null,raw_receipt_sha256}))}
    mocks.apiRequest.mockResolvedValueOnce({site_id:scope.siteId,launch_id:scope.launchId,items:[row],next_cursor:null,unknown_time_count:0})
      .mockResolvedValueOnce({...result,generation_id:33}).mockResolvedValueOnce(result)
    const history=wrapper.get('[data-testid="v2-task-history"]')
    await history.get('[data-testid="v2-task-history-query"]').trigger('click');await flushPromises()
    expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
    await history.get('[data-testid="v2-quick-ping-raw-receipts"]').trigger('click');await flushPromises()
    expect(mocks.apiRequest).toHaveBeenCalledTimes(2)
    expect(String(mocks.apiRequest.mock.calls[1]?.[0])).toBe('/api/v2/integer/quick-ping/history?site_id='+scope.siteId+'&launch_id='+scope.launchId+'&task_id=28&session_id=29&prior_launch_id='+'c'.repeat(32))
    expect(history.find('[data-testid="v2-quick-ping-raw-0"]').exists()).toBe(false)
    await history.get('[data-testid="v2-quick-ping-raw-receipts"]').trigger('click');await flushPromises()
    expect(history.findAll('[data-testid^="v2-quick-ping-raw-"]')).toHaveLength(3)
    mocks.downloadBackendResource.mockResolvedValueOnce({status:'cancelled'}).mockResolvedValueOnce({status:'failed',errorCode:'FILE_INTEGRITY_MISMATCH'}).mockResolvedValueOnce({status:'saved'})
    await history.get('[data-testid="v2-quick-ping-raw-0"]').trigger('click');await flushPromises()
    expect(history.text()).toContain('已取消保存探测 Raw')
    await history.get('[data-testid="v2-quick-ping-raw-0"]').trigger('click');await flushPromises()
    expect(mocks.downloadBackendResource).toHaveBeenLastCalledWith({apiPath:'/api/v2/integer/quick-ping/history/28/raw',
      query:{site_id:scope.siteId,launch_id:scope.launchId,session_id:'29',probe_sequence:'0',receipt_sha256:'a'.repeat(64),prior_launch_id:'c'.repeat(32)},
      suggestedName:'NetConsole-V2-Quick-Ping-28-probe-1.raw'})
    expect(history.text()).toContain('探测 Raw 保存未确认')
    await history.get('[data-testid="v2-quick-ping-raw-0"]').trigger('click');await flushPromises()
    expect(history.text()).toContain('已校验并保存所选探测 Raw')
  }finally{wrapper.unmount()}
})

it('downloads only receipted probes from an interrupted Quick Ping task', async () => {
  const wrapper = mount(PersistentTaskHistory, { props: scope })
  const captureLaunchId = 'c'.repeat(32)
  const receiptSha256 = 'a'.repeat(64)
  const empty = { session_id: 29, task_id: 28, operation: 'QUICK_PING', state: 'CANCELLED',
    source_id: 31, generation_id: 32, device_id: 11, address_id: 22, role: 'PRIMARY',
    device_name: '历史设备', current_address: '192.0.2.9', admitted_at_ns: 100, completed_at_ns: 200,
    outcome: 'CANCELLED', fact_count: null, raw_receipt_sha256: null, quick_ping_fact_evidence: null,
    first_probe_received_at: null, last_probe_received_at: null }
  const captured = { ...empty, session_id: 31, task_id: 30, quick_ping_interrupted_raw: {
    capture_launch_id: captureLaunchId, probes: [{ sequence: 0, receipt_sha256: receiptSha256 }],
  } }
  mocks.apiRequest.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId,
    items: [captured, empty], next_cursor: null, unknown_time_count: 0 })
  mocks.downloadBackendResource.mockResolvedValueOnce({ status: 'saved' })
  try {
    await wrapper.get('[data-testid="v2-task-history-query"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="v2-quick-ping-raw-receipts"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid^="v2-quick-ping-raw-"]')).toHaveLength(1)
    await wrapper.get('[data-testid="v2-quick-ping-raw-0"]').trigger('click')
    await flushPromises()
    expect(mocks.apiRequest).toHaveBeenCalledTimes(1)
    expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({
      apiPath: '/api/v2/integer/quick-ping/history/30/raw',
      query: { site_id: scope.siteId, launch_id: scope.launchId, session_id: '31', probe_sequence: '0',
        receipt_sha256: receiptSha256, prior_launch_id: captureLaunchId },
      suggestedName: 'NetConsole-V2-Quick-Ping-30-probe-1.raw',
    })
  } finally {
    wrapper.unmount()
  }
})

it('replays deadline Raw with the original Quick Ping launch and generation', async () => {
  const wrapper = mount(PersistentTaskHistory, { props: scope })
  const captureLaunch = 'c'.repeat(32)
  const digest = 'a'.repeat(64)
  const row = { session_id: 29, task_id: 28, operation: 'QUICK_PING', state: 'FAILED',
    source_id: 31, generation_id: 32, device_id: 11, address_id: 22, role: 'PRIMARY', device_name: '历史设备',
    current_address: '192.0.2.9', admitted_at_ns: 100, completed_at_ns: 200, outcome: 'FAILED', fact_count: null,
    raw_receipt_sha256: null, quick_ping_fact_evidence: null, first_probe_received_at: null, last_probe_received_at: null,
    quick_ping_deadline_capture_launch_id: captureLaunch }
  const result = { model: 'netconsole-v2-integer', schema_version: 1, site_id: scope.siteId, launch_id: scope.launchId,
    task_id: row.task_id, session_id: row.session_id, prior_launch_id: captureLaunch, source_id: 31, generation_id: 32,
    evidence: 'ENROLLED_TASKS_RAW_DEADLINE_RECONCILED', reason: 'QUICK_PING_NATIVE_DEADLINE',
    target: { device_id: 11, address_id: 22, role: 'PRIMARY', approved_address: '192.0.2.9' }, facts: [],
    raw_receipts: [{ sequence: 0, received_at: '2026-12-21T00:00:00Z', receipt_sha256: digest }] }
  mocks.apiRequest.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId,
    items: [row], next_cursor: null, unknown_time_count: 0 })
    .mockResolvedValueOnce({ ...result, generation_id: 33 }).mockResolvedValueOnce(result)
  mocks.downloadBackendResource.mockResolvedValueOnce({ status: 'cancelled' })
  try {
    await wrapper.get('[data-testid="v2-task-history-query"]').trigger('click')
    await flushPromises()
    const read = '[data-testid="v2-quick-ping-raw-receipts"]'
    const save = '[data-testid="v2-quick-ping-raw-0"]'
    await wrapper.get(read).trigger('click')
    await flushPromises()
    expect(wrapper.find(save).exists()).toBe(false)
    await wrapper.get(read).trigger('click')
    await flushPromises()
    expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
    await wrapper.get(save).trigger('click')
    await flushPromises()
    expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({
      apiPath: '/api/v2/integer/quick-ping/history/28/raw',
      query: { site_id: scope.siteId, launch_id: scope.launchId, session_id: '29', probe_sequence: '0',
        receipt_sha256: digest, prior_launch_id: captureLaunch },
      suggestedName: 'NetConsole-V2-Quick-Ping-28-probe-1.raw',
    })
  } finally {
    wrapper.unmount()
  }
})

it('rejects malformed Quick Ping Raw receipts before exposing probe downloads',async()=>{
  const wrapper=mount(PersistentTaskHistory,{props:scope})
  const row={session_id:29,task_id:28,operation:'QUICK_PING',state:'COMPLETED',device_id:11,address_id:22,role:'PRIMARY',
    device_name:'历史设备',current_address:'192.0.2.9',admitted_at_ns:100,completed_at_ns:200,outcome:'COMPLETED',fact_count:3,
    raw_receipt_sha256:null,quick_ping_fact_evidence:'COMMITTED_HISTORY',quick_ping_capture_launch_id:'c'.repeat(32),
    quick_ping_source_id:31,quick_ping_generation_id:32,first_probe_received_at:'2026-12-21T00:00:00Z',
    last_probe_received_at:'2026-12-21T00:00:02Z'}
  const result={model:'netconsole-v2-integer',schema_version:1,site_id:scope.siteId,launch_id:scope.launchId,
    task_id:28,session_id:29,prior_launch_id:'c'.repeat(32),source_id:31,generation_id:32,
    target:{device_id:11,address_id:22,role:'PRIMARY',approved_address:'192.0.2.9'},
    facts:[0,1,2].map(probe_sequence=>({probe_sequence,received_at:'2026-12-21T00:00:0'+probe_sequence+'Z',outcome:'NO_REPLY',rtt_ms:null,raw_receipt_sha256:probe_sequence===0?'invalid':'a'.repeat(64)}))}
  mocks.apiRequest.mockResolvedValueOnce({site_id:scope.siteId,launch_id:scope.launchId,items:[row],next_cursor:null,unknown_time_count:0})
    .mockResolvedValueOnce(result)
  try{
    await wrapper.get('[data-testid="v2-task-history-query"]').trigger('click');await flushPromises()
    await wrapper.get('[data-testid="v2-quick-ping-raw-receipts"]').trigger('click');await flushPromises()
    expect(wrapper.find('[data-testid="v2-quick-ping-raw-0"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Quick Ping 探测 Raw 收据无法核实')
  }finally{wrapper.unmount()}
})

it('re-enables Quick Ping Raw receipts after a new history query supersedes a pending request',async()=>{
  const wrapper=mount(PersistentTaskHistory,{props:scope})
  let resolveReceipts!:(value:unknown)=>void
  const pendingReceipts=new Promise(resolve=>{resolveReceipts=resolve})
  const row={session_id:29,task_id:28,operation:'QUICK_PING',state:'COMPLETED',device_id:11,address_id:22,role:'PRIMARY',
    device_name:'历史设备',current_address:'192.0.2.9',admitted_at_ns:100,completed_at_ns:200,outcome:'COMPLETED',fact_count:3,
    raw_receipt_sha256:null,quick_ping_fact_evidence:'COMMITTED_HISTORY',quick_ping_capture_launch_id:'c'.repeat(32),
    quick_ping_source_id:31,quick_ping_generation_id:32,first_probe_received_at:'2026-12-21T00:00:00Z',last_probe_received_at:'2026-12-21T00:00:02Z'}
  const list={site_id:scope.siteId,launch_id:scope.launchId,items:[row],next_cursor:null,unknown_time_count:0}
  const receipts={model:'netconsole-v2-integer',schema_version:1,site_id:scope.siteId,launch_id:scope.launchId,task_id:28,session_id:29,
    prior_launch_id:'c'.repeat(32),source_id:31,generation_id:32,
    target:{device_id:11,address_id:22,role:'PRIMARY',approved_address:'192.0.2.9'},
    facts:['a','b','c'].map((value,probe_sequence)=>({probe_sequence,received_at:'2026-12-21T00:00:0'+probe_sequence+'Z',
      outcome:'NO_REPLY',rtt_ms:null,raw_receipt_sha256:value.repeat(64)}))}
  mocks.apiRequest.mockResolvedValueOnce(list).mockImplementationOnce(()=>pendingReceipts).mockResolvedValueOnce(list)
  try{
    await wrapper.get('[data-testid="v2-task-history-query"]').trigger('click');await flushPromises()
    await wrapper.get('[data-testid="v2-quick-ping-raw-receipts"]').trigger('click')
    expect(wrapper.get('[data-testid="v2-quick-ping-raw-receipts"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-testid="v2-task-history-query"]').trigger('click');await flushPromises()
    expect(wrapper.get('[data-testid="v2-quick-ping-raw-receipts"]').attributes('disabled')).toBeUndefined()
    resolveReceipts(receipts);await flushPromises()
    expect(wrapper.get('[data-testid="v2-quick-ping-raw-receipts"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="v2-quick-ping-raw-0"]').exists()).toBe(false)
  }finally{wrapper.unmount()}
})

it('uses the independently sealed Syslog task exact historical endpoint and never calls a generic Raw fallback',async()=>{
  const live=snapshot()
  live.other_runs.push({owner:'syslog',identity_origin:'HOST_BOUND_SESSION',run_id:'40',session_id:'41',tasks_binding:'READ',tasks:[
    {task_id:'42',session_id:'41',operation:'SYSLOG',state:'RAW_ONLY',outcome:'RAW_ONLY',fact_count:2,raw_receipt_sha256:'e'.repeat(64)},
    {task_id:'43',session_id:'41',operation:'SYSLOG',state:'RUNNING',outcome:null,fact_count:null,raw_receipt_sha256:null},
    {task_id:'44',session_id:'45',operation:'SYSLOG',state:'DRAIN_UNCONFIRMED',outcome:'DRAIN_UNCONFIRMED',fact_count:3,raw_receipt_sha256:'a'.repeat(64)},
  ]})
  mocks.getIntegerUnattendedTasks.mockResolvedValue(live)
  mocks.downloadBackendResource.mockResolvedValue({status:'saved'})
  const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
  try{
    await flushPromises()
    const raw=wrapper.findAll('tr').find(row=>row.text().includes('Task 42'))!
    const pending=wrapper.findAll('tr').find(row=>row.text().includes('Task 43'))!
    expect(raw.text()).toContain('Raw 封段记录（Facts 未确认） 2')
    expect(pending.text()).not.toContain('校验并保存完整原始封段')
    const abandoned=wrapper.findAll('tr').find(row=>row.text().includes('Task 44'))!
    expect(abandoned.text()).toContain('已记录 Raw 条目（未封存 / Facts 未确认） 3')
    expect(abandoned.text()).not.toContain('校验并保存完整原始封段')
    await raw.findAll('button').find(btn=>btn.text()==='校验并保存完整原始封段')!.trigger('click');await flushPromises()
    expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({apiPath:'/api/v2/integer/tasks/history/42/raw',
      query:{site_id:scope.siteId,requested_launch_id:scope.launchId,session_id:'41',receipt_sha256:'e'.repeat(64)},suggestedName:'NetConsole-V2-SYSLOG-42.raw'})
  }finally{wrapper.unmount()}
})

it('offers an interrupted Syslog download only for a verified persisted receipt',async()=>{
  const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
  try{
    await flushPromises()
    const row={session_id:29,task_id:28,operation:'SYSLOG',state:'DRAIN_UNCONFIRMED',device_id:null,address_id:null,role:null,
      device_name:null,current_address:null,admitted_at_ns:null,completed_at_ns:null,outcome:'DRAIN_UNCONFIRMED',fact_count:3,
      raw_receipt_sha256:null,quick_ping_fact_evidence:null,first_probe_received_at:null,last_probe_received_at:null}
    const verified = { ...row, session_id: 31, task_id: 30, completed_at_ns: 200, raw_receipt_sha256: 'e'.repeat(64) }
    mocks.apiRequest.mockResolvedValueOnce({site_id:scope.siteId,launch_id:scope.launchId,items:[verified,row],next_cursor:null,unknown_time_count:0})
    const table=wrapper.get('[data-testid="v2-task-history"]')
    await table.get('[data-testid="v2-task-history-query"]').trigger('click');await flushPromises()
    expect(table.text()).toContain('已记录 Raw 条目数（未封存 / Facts 未确认） 3')
    expect(table.findAll('[data-testid="v2-persisted-task-raw"]')).toHaveLength(1)
    expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
    mocks.downloadBackendResource.mockResolvedValueOnce({ status: 'saved' })
    const button = table.get('[data-testid="v2-persisted-task-raw"]')
    expect(button.text()).toBe('校验并保存中断封段 Raw')
    await button.trigger('click');await flushPromises()
    expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({
      apiPath: '/api/v2/integer/tasks/history/30/raw',
      query: { site_id: scope.siteId, requested_launch_id: scope.launchId, session_id: '31', receipt_sha256: 'e'.repeat(64) },
      suggestedName: 'NetConsole-V2-SYSLOG-30.raw',
    })
  }finally{wrapper.unmount()}
})

it.each(['MR_MESH_SWITCH_HISTORY', 'MR_CHANNEL_BUSY'] as const)(
  'saves the original verified Raw of a failed %s task', async operation => {
    mocks.apiRequest.mockReset()
    mocks.downloadBackendResource.mockReset()
    const history = mount(PersistentTaskHistory, { props: scope, global: { stubs: { 'el-button': ButtonStub, RouterLink: true } } })
    try {
      const failed = {
        task_id: 28, session_id: 29, operation, state: 'FAILED', outcome: 'FAILED',
        device_id: 11, address_id: 22, role: 'BACKUP', device_name: 'MR-1', current_address: '192.0.2.9',
        admitted_at_ns: 100, completed_at_ns: 101, fact_count: null, raw_receipt_sha256: 'b'.repeat(64),
        quick_ping_fact_evidence: null, first_probe_received_at: null, last_probe_received_at: null,
      }
      mocks.apiRequest.mockResolvedValueOnce({
        site_id: scope.siteId, launch_id: scope.launchId, next_cursor: null, unknown_time_count: 0,
        items: [failed, { ...failed, task_id: 26, session_id: 27, raw_receipt_sha256: null }],
      })
      await history.get('[data-testid="v2-task-history-query"]').trigger('click')
      await flushPromises()
      expect(history.find('[role="alert"]').exists(), history.text()).toBe(false)
      expect(history.findAll('[data-testid="v2-persisted-task-raw"]')).toHaveLength(1)
      mocks.downloadBackendResource.mockResolvedValueOnce({ status: 'saved' })
      await history.get('[data-testid="v2-persisted-task-raw"]').trigger('click')
      await flushPromises()
      expect(mocks.downloadBackendResource).toHaveBeenLastCalledWith({
        apiPath: '/api/v2/integer/tasks/history/28/raw',
        query: { site_id: scope.siteId, requested_launch_id: scope.launchId, session_id: '29', receipt_sha256: failed.raw_receipt_sha256 },
        suggestedName: 'NetConsole-V2-' + operation + '-28.raw',
      })
    } finally {
      history.unmount()
    }
  },
)

it('displays cancelled Raw evidence without changing the task outcome or offering data for a task with no retained Raw',async()=>{
  const wrapper=mount(JobCenterView,{global:{stubs:{'el-button':ButtonStub,'el-alert':true,'el-skeleton':true}}})
  try{
    await flushPromises()
    const row={session_id:29,task_id:28,operation:'SWITCH_LLDP',state:'CANCELLED',device_id:11,address_id:22,role:'BACKUP',
      device_name:'已取消采集',current_address:'192.0.2.9',admitted_at_ns:null,completed_at_ns:null,outcome:'CANCELLED',fact_count:null,
      raw_receipt_sha256:'b'.repeat(64),quick_ping_fact_evidence:null,first_probe_received_at:null,last_probe_received_at:null}
    mocks.apiRequest.mockResolvedValueOnce({site_id:scope.siteId,launch_id:scope.launchId,items:[row,{...row,task_id:26,session_id:27,device_name:'未保存Raw',raw_receipt_sha256:null}],next_cursor:null,unknown_time_count:0})
    const history=wrapper.get('[data-testid="v2-task-history"]')
    await history.get('[data-testid="v2-task-history-query"]').trigger('click');await flushPromises()
    expect(history.text()).toContain('已取消')
    expect(history.text()).not.toContain('Facts 0')
    expect(history.findAll('[data-testid="v2-persisted-task-raw"]')).toHaveLength(1)
    expect(history.text()).toContain('未登记可核证 Raw')
    mocks.downloadBackendResource.mockResolvedValueOnce({status:'saved'})
    await history.get('[data-testid="v2-persisted-task-raw"]').trigger('click');await flushPromises()
    expect(mocks.downloadBackendResource).toHaveBeenLastCalledWith({apiPath:'/api/v2/integer/tasks/history/28/raw',
      query:{site_id:scope.siteId,requested_launch_id:scope.launchId,session_id:'29',receipt_sha256:'b'.repeat(64)},suggestedName:'NetConsole-V2-SWITCH_LLDP-28.raw'})
    expect(history.text()).toContain('已取消')
    expect(mocks.stopIntegerUnattended).not.toHaveBeenCalled()
  }finally{wrapper.unmount()}
})

})
