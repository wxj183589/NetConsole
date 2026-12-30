// @vitest-environment happy-dom

import { createPinia } from 'pinia'
import { defineComponent, h, nextTick } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const trainApi = vi.hoisted(() => ({
  getTrainCommunicationSummary: vi.fn(),
  listTrainCommunications: vi.fn(),
}))
const onlineMrApi = vi.hoisted(() => ({
  getCurrentOnlineMrSession: vi.fn(),
  getOnlineMrPreview: vi.fn(),
  getOnlineMrRawTail: vi.fn(),
  listOnlineMrCollectors: vi.fn(),
  listOnlineMrRawFiles: vi.fn(),
  listRecentOnlineMrSessions: vi.fn(),
}))
const routeState = vi.hoisted(() => ({ query: {} as Record<string, string> }))

vi.mock('vue-router', () => ({ useRoute: () => routeState }))
vi.mock('../../api/trainCommunication', () => trainApi)
vi.mock('../../api/onlineMr', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/onlineMr')>(),
  ...onlineMrApi,
}))

import source from './OnlineMrRealtimeView.vue?raw'
import OnlineMrRealtimeView from './OnlineMrRealtimeView.vue'

describe('Online MR realtime collection view', () => {
  it('shows only the current collection session and moves history to analysis', () => {
    expect(source).toContain('车载 MR 实时采集')
    expect(source).toContain('listTrainCommunications')
    expect(source).toContain('<OnlineMrLocalControl')
    expect(source).not.toContain('<OnlineMrAgentControlPanel')
    expect(source).toContain('实时核心状态')
    expect(source).toContain('当前采集状态')
    expect(source).toContain('原始日志动态查看')
    expect(source.indexOf('实时核心状态')).toBeLessThan(source.indexOf('当前采集状态'))
    expect(source.indexOf('原始日志动态查看')).toBeLessThan(source.indexOf('当前采集状态'))
    expect(source).toContain("rawSource = ref('terminal_monitor')")
    expect(source).toContain('data-testid="raw-source"')
    expect(source).not.toContain('table-id="online-mr-raw-growth"')
    expect(source).toContain('当前无实时采集任务，请选择列车启动采集')
    expect(source).not.toContain('listRecentOnlineMrSessions')
    expect(source).not.toContain('route.query.session_id')
    expect(source).not.toContain('addOnlineMrNote')
    expect(source).not.toContain('parseOnlineMrSession')
    expect(source).not.toContain('最近会话')
    expect(source).not.toMatch(/READ ONLY|只读|仍由 Qt|迁移/)
    expect(source).toContain('const collectorColumns: NcTableColumn<OnlineMrRuntimeStatusRow>[]')
    expect(source).toContain('table-id="online-mr-collectors"')
    expect(source).toContain(':preference-scope="store.current.session_id"')
    expect(source).toContain('iperfRateLimit')
    expect(source).toContain('不限速')
    expect(source).not.toContain('TCP 总限速')
    expect(source).not.toContain('<el-table')
    expect(source).not.toContain('<el-table-column')
    expect(source.indexOf("row.status.startsWith('failed')")).toBeLessThan(source.indexOf("row.health_status === 'stale'"))
  })
})

const CollapseStub = defineComponent({
  name: 'ElCollapse',
  props: { modelValue: { type: Array, default: () => [] } },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () => h('div', { class: 'collapse-stub', 'data-expanded': JSON.stringify(props.modelValue) }, slots.default?.())
  },
})
const CollapseItemStub = defineComponent({
  name: 'ElCollapseItem',
  props: { title: String, name: String },
  setup(props, { slots }) {
    return () => h('section', { class: 'collapse-item-stub', 'data-name': props.name }, [h('span', props.title), slots.default?.()])
  },
})
const OptionStub = defineComponent({
  name: 'ElOption',
  props: { label: String, value: [String, Number] },
  setup(props) {
    return () => h('span', { class: 'option-stub', 'data-value': props.value }, props.label)
  },
})
const SlotStub = defineComponent({
  inheritAttrs: false,
  setup(_props, { attrs, slots }) {
    return () => h('div', attrs, slots.default?.())
  },
})
const DataTableStub = defineComponent({
  name: 'NcDataTable',
  inheritAttrs: false,
  props: { tableId: String },
  setup(props) {
    return () => h('div', { class: 'data-table-stub', 'data-table-id': props.tableId })
  },
})

describe('Online MR realtime mounted behavior', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    routeState.query = {}
    trainApi.getTrainCommunicationSummary.mockResolvedValue({ site_id: 'site-a' })
    trainApi.listTrainCommunications.mockResolvedValue({ items: [] })
    onlineMrApi.getCurrentOnlineMrSession.mockResolvedValue({
      session_id: 'session-1', site_id: 'site-a', mr_name: 'MR-01', device_id: 1, device_name: '列车01',
      status: 'COLLECTING', phase: 'COLLECTING', created_at: null, started_at: '2026-07-21 10:00:00', stopped_at: null,
      duration_seconds: 30, duration_minutes: 0.5, controller_task_id: 'task-1', executor_kind: 'LOCAL', agent_id: null,
      has_raw_data: true, has_parsed_data: false, has_package: false, package_name: null, package_reference: null,
      force_stopped: false, finalization_complete: false, stop_reason: null, task_status: 'RUNNING', mapping_state: 'LINKED',
      error_code: null, error_message: null, session_path_reference: 'MR-01/sessions/session-1', connection_summary: {},
      collection_config: {}, enabled_collectors: ['terminal_monitor'], traffic_summary: {}, file_summary: {},
      database_summary: { status: 'missing', available: false, compatible: false, size_bytes: 0, modified_at: null, schema_version: null, parser_version: null, tables: [], row_counts: {}, available_capabilities: [], missing_capabilities: [], missing_tables: [], error_code: null, message: '尚未解析', recoverable: true, action: 'parse_session' },
      notes_count: 0, latest_metric_time: null, data_integrity: 'unknown',
    })
    onlineMrApi.listOnlineMrCollectors.mockResolvedValue([])
    onlineMrApi.getOnlineMrPreview.mockResolvedValue({ session_id: 'session-1', available: false, updated_at: null, message: '', display_context: {}, link: {}, fping: {}, iperf: {} })
    onlineMrApi.listOnlineMrRawFiles.mockResolvedValue([])
    onlineMrApi.getOnlineMrRawTail.mockResolvedValue({ success: true, name: 'mesh_link', exists: true, lines: ['tail'], message: '', size_bytes: 4, modified_at: null, summary: {} })
  })

  it('lays out status and collapsed log growth side by side, then enables raw polling from an array collapse model', async () => {
    const wrapper = mount(OnlineMrRealtimeView, {
      global: {
        plugins: [createPinia()],
        directives: { loading: () => undefined },
        stubs: {
          NcDataTable: DataTableStub,
          NcStatusTag: SlotStub,
          OnlineMrLocalControl: SlotStub,
          OnlineMrAgentControlPanel: SlotStub,
          ElAlert: SlotStub,
          ElButton: SlotStub,
          ElCollapse: CollapseStub,
          ElCollapseItem: CollapseItemStub,
          ElDescriptions: SlotStub,
          ElDescriptionsItem: SlotStub,
          ElEmpty: SlotStub,
          ElOption: OptionStub,
          ElSelect: SlotStub,
          ElTabPane: SlotStub,
          ElTabs: SlotStub,
        },
      },
    })
    await flushPromises()

    expect(wrapper.find('.current-session').exists()).toBe(true)
    expect(wrapper.find('.runtime-status').exists()).toBe(true)
    expect(wrapper.find('.runtime-log-viewer').exists()).toBe(true)
    const collapse = wrapper.findComponent(CollapseStub)
    expect(collapse.props('modelValue')).toEqual([])

    collapse.vm.$emit('update:modelValue', ['logs'])
    await nextTick()
    await flushPromises()

    expect(collapse.props('modelValue')).toEqual(['logs'])
    const rawCalls = onlineMrApi.getOnlineMrRawTail.mock.calls.map(([sessionId, name]) => [sessionId, name])
    expect(rawCalls).toEqual(expect.arrayContaining([
      ['session-1', 'mesh_link'],
      ['session-1', 'fping_raw'],
      ['session-1', 'terminal_monitor'],
    ]))
    expect(onlineMrApi.listRecentOnlineMrSessions).not.toHaveBeenCalled()
    const rawValues = wrapper.findAll('.option-stub').map((item) => item.attributes('data-value'))
    expect(rawValues).toEqual(expect.arrayContaining(['terminal_monitor', 'wireless_status', 'channel_busy', 'switch_history', 'iperf_client', 'fping_samples', 'fping_summary', 'collector_output']))
    wrapper.unmount()
  })

  function controlMr(id: string, deviceId: number, name: string) {
    return {
      mr_id: id, device_id: deviceId, mr_name: name, train_id: `train-${deviceId}`,
      train_name: `列车${deviceId}`, mr_role: 'CT', management_ip: `192.0.2.${deviceId}`,
    }
  }

  function configureMrs() {
    trainApi.listTrainCommunications.mockResolvedValue({
      items: [{ mrs: [controlMr('mr-01', 1, '列车01-MR-CT'), controlMr('mr-02', 2, '列车02-MR-CT'), controlMr('mr-03', 3, '列车03-MR-CT')] }],
    })
  }

  function mountOptions() {
    const localControl = defineComponent({
      name: 'OnlineMrLocalControl',
      props: { mr: { type: Object, default: null } },
      setup(props) {
        return () => h('div', { 'data-testid': 'local-control-mr', 'data-mr-id': props.mr?.mr_id || '' })
      },
    })
    const select = defineComponent({
      name: 'ElSelect',
      inheritAttrs: false,
      props: { modelValue: { type: String, default: '' } },
      setup(props, { slots }) {
        return () => h('div', { 'data-testid': 'control-mr-select', 'data-selected': props.modelValue }, slots.default?.())
      },
    })
    return {
      global: {
        plugins: [createPinia()],
        directives: { loading: () => undefined },
        stubs: {
          NcDataTable: DataTableStub,
          NcStatusTag: SlotStub,
          OnlineMrLocalControl: localControl,
          OnlineMrAgentControlPanel: SlotStub,
          ElAlert: SlotStub,
          ElButton: SlotStub,
          ElCollapse: CollapseStub,
          ElCollapseItem: CollapseItemStub,
          ElDescriptions: SlotStub,
          ElDescriptionsItem: SlotStub,
          ElEmpty: SlotStub,
          ElOption: OptionStub,
          ElSelect: select,
          ElTabPane: SlotStub,
          ElTabs: SlotStub,
        },
      },
    }
  }

  it('aligns the control MR with the active session instead of the first list item', async () => {
    configureMrs()
    onlineMrApi.getCurrentOnlineMrSession.mockResolvedValue({
      session_id: 'session-2', site_id: 'site-a', mr_name: '列车02-MR-CT', device_id: 2, device_name: '列车02',
      status: 'COLLECTING', phase: 'COLLECTING', task_status: 'RUNNING',
    })
    const wrapper = mount(OnlineMrRealtimeView, mountOptions())
    await flushPromises()

    expect(wrapper.get('[data-testid="control-mr-select"]').attributes('data-selected')).toBe('mr-02')
    expect(wrapper.get('[data-testid="local-control-mr"]').attributes('data-mr-id')).toBe('mr-02')
    wrapper.unmount()
  })

  it('lets an active session win over route query and preserves it after the session ends', async () => {
    configureMrs()
    routeState.query = { mr_id: 'mr-01' }
    const activeSession = {
      session_id: 'session-2', site_id: 'site-a', mr_name: '列车02-MR-CT', device_id: 2, device_name: '列车02',
      status: 'COLLECTING', phase: 'COLLECTING', created_at: null, started_at: null, stopped_at: null,
      duration_seconds: 0, duration_minutes: 0, controller_task_id: null, executor_kind: 'LOCAL', agent_id: null,
      has_raw_data: true, has_parsed_data: false, has_package: false, package_name: null, package_reference: null,
      force_stopped: false, finalization_complete: false, stop_reason: null, task_status: 'RUNNING', mapping_state: 'LINKED',
      error_code: null, error_message: null, session_path_reference: '', connection_summary: {}, collection_config: {},
      enabled_collectors: [], traffic_summary: {}, file_summary: {}, database_summary: { status: 'missing', available: false,
        compatible: false, size_bytes: 0, modified_at: null, schema_version: null, parser_version: null, tables: [], row_counts: {},
        available_capabilities: [], missing_capabilities: [], missing_tables: [], error_code: null, message: '', recoverable: true, action: 'parse_session' },
      notes_count: 0, latest_metric_time: null, data_integrity: 'unknown',
    }
    onlineMrApi.getCurrentOnlineMrSession.mockResolvedValue(activeSession)
    const pinia = createPinia()
    const wrapper = mount(OnlineMrRealtimeView, { ...mountOptions(), global: { ...mountOptions().global, plugins: [pinia] } })
    await flushPromises()
    expect(wrapper.get('[data-testid="control-mr-select"]').attributes('data-selected')).toBe('mr-02')

    onlineMrApi.getCurrentOnlineMrSession.mockResolvedValue(null)
    const store = (await import('../../stores/onlineMr')).useOnlineMrStore(pinia)
    await store.refreshOverview()
    await store.refreshOverview()
    await store.refreshOverview()
    await nextTick()
    expect(wrapper.get('[data-testid="control-mr-select"]').attributes('data-selected')).toBe('mr-02')
    wrapper.unmount()
  })

  it('uses route query and persisted selection only when there is no active session', async () => {
    configureMrs()
    onlineMrApi.getCurrentOnlineMrSession.mockResolvedValue(null)
    routeState.query = { mr_id: 'mr-03' }
    const wrapper = mount(OnlineMrRealtimeView, mountOptions())
    await flushPromises()
    expect(wrapper.get('[data-testid="control-mr-select"]').attributes('data-selected')).toBe('mr-03')
    wrapper.unmount()

    routeState.query = {}
    const pinia = createPinia()
    const store = (await import('../../stores/onlineMr')).useOnlineMrStore(pinia)
    store.setSelectedControlMrId('mr-02')
    const persistedWrapper = mount(OnlineMrRealtimeView, { ...mountOptions(), global: { ...mountOptions().global, plugins: [pinia] } })
    await flushPromises()
    expect(persistedWrapper.get('[data-testid="control-mr-select"]').attributes('data-selected')).toBe('mr-02')
    persistedWrapper.unmount()
  })

  it('does not select a different MR when a stable route ID is missing or unlinked', async () => {
    configureMrs()
    onlineMrApi.getCurrentOnlineMrSession.mockResolvedValue(null)
    routeState.query = { mr_id: 'removed-uuid' }
    const wrapper = mount(OnlineMrRealtimeView, mountOptions())
    await flushPromises()
    expect(wrapper.get('[data-testid="control-mr-select"]').attributes('data-selected')).toBe('')
    expect(wrapper.find('[data-testid="local-control-mr"]').exists()).toBe(false)
    expect(wrapper.find('[title="目标 MR 不在当前有效工程库存中，请检查对象或关系状态"]').exists()).toBe(true)
    wrapper.unmount()
  })
})
