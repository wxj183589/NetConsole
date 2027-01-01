// @vitest-environment happy-dom

import { defineComponent, h, reactive, useAttrs, type Component } from 'vue'
import { mount, flushPromises, RouterLinkStub, type VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ElMessage, ElMessageBox } from 'element-plus'

const mocks = vi.hoisted(() => ({
  routerPush: vi.fn(),
  store: null as null | Record<string, unknown>,
  taskStore: null as null | Record<string, unknown>,
  confirm: vi.fn(),
  openExternalUrl: vi.fn(),
  hostType: 'electron',
  nativeBinding: undefined as undefined | { siteId: string; launchId: string },
  runtimeCollectionOperations: [] as string[],
  acResourceBatchSupported: false,
  nativeCollectionScopes: [] as Array<{ operation: 'fit-ap' | 'switch-lldp' | 'ac-fit-ap-resources'; deviceId: string; addressId: string }>,
  requestNativeCollection: vi.fn(),
  recoverNativeCollection: vi.fn(),
  startAcResourceBatch: vi.fn(),
  getAcResourceBatch: vi.fn(),
  stopAcResourceBatch: vi.fn(),
  listInventory: vi.fn(),
  getInventoryDetail: vi.fn(),
  getNativeOptical: vi.fn(),
  getLocalOpticalHistory: vi.fn(),
  getNativeAcWebTarget: vi.fn(),
  getNativeAcResourceCurrent: vi.fn(),
  registerDiscoveredFitAp: vi.fn(),
  getNativeFitApResourceDetail: vi.fn(),
  getNativeConnectionHistory: vi.fn(),
  getNativeUnauthenticated:vi.fn(),
  getNativeSwitchAssociation: vi.fn(),
  getNativeLldpPage: vi.fn(),
  getIntegerRuntimeReady: vi.fn(),
  readPersistedTaskHistory: vi.fn(),
  getCollectionHistory: vi.fn(),
  getCollectionTaskStatus: vi.fn(),
  readPersistedCollectionTaskStatus: vi.fn(),
  getCollectionHistoryRaw: vi.fn(),
  getCollectionHistoryRawEvidence: vi.fn(),
  getImportedMrMeshHistory: vi.fn(),
  getImportedResourceHistory: vi.fn(),
  listNativeOrgs: vi.fn(),
  nativeClipboard: vi.fn(),
  download: vi.fn(),
  legacyControllerList: vi.fn(),
  legacyDeployments: vi.fn(),
  createActionPlan: vi.fn(),
  confirmActionPlan: vi.fn(),
  executeActionPlan: vi.fn(),
  getActionPlan: vi.fn(),
  getActionAudit: vi.fn(),
  getExternalTerminalOptions: vi.fn(),
  openExternalTerminal: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ push: mocks.routerPush }),
}))
vi.mock('../../platform/runtime', () => ({
  downloadBackendResource:mocks.download,
  getRuntimeConfig: () => ({ hostType: mocks.hostType, integerPersistentReadOnly: mocks.nativeBinding, v2AcResourceBatch: mocks.acResourceBatchSupported || undefined, v2NativeCollectionScopes: mocks.nativeCollectionScopes, v2RuntimeCollectionOperations: mocks.runtimeCollectionOperations }),
  onPlatformRuntimeStatusChanged: () => () => undefined,
  getPlatformAdapter: () => ({ openExternalUrl: mocks.openExternalUrl, writeClipboardText: mocks.nativeClipboard, recoverV2NativeCollection:mocks.recoverNativeCollection, startV2AcResourceBatch:mocks.startAcResourceBatch }),
}))
vi.mock('../../platform/v2NativeCollection', async importOriginal => ({
  ...await importOriginal<typeof import('../../platform/v2NativeCollection')>(),
  requestV2NativeCollection: mocks.requestNativeCollection,
}))
vi.mock('../../api/v2IntegerCatalog', async (importOriginal) => ({ ...await importOriginal<typeof import('../../api/v2IntegerCatalog')>(),
  getIntegerRuntimeReady: mocks.getIntegerRuntimeReady, listIntegerCatalogOrganizations: mocks.listNativeOrgs,
}))
vi.mock('../../api/v2PersistentTaskHistory', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/v2PersistentTaskHistory')>(), readPersistedTaskHistory: mocks.readPersistedTaskHistory,
}))
vi.mock('../../api/v2FitApOptical', () => ({
  getFitApOpticalPage: mocks.getNativeOptical, getLocalOpticalHistory: mocks.getLocalOpticalHistory,
}))
vi.mock('../../api/v2FitApResources', () => ({
  getFitApAcWebTarget: mocks.getNativeAcWebTarget, getFitApResourceCurrent: mocks.getNativeAcResourceCurrent,
  getFitApResourceDetail: mocks.getNativeFitApResourceDetail, getFitApUnauthenticatedCurrent: mocks.getNativeUnauthenticated,
  registerDiscoveredFitAp: mocks.registerDiscoveredFitAp,
}))
vi.mock('../../api/v2AcFitApConnectionHistory', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/v2AcFitApConnectionHistory')>(),
  getAcFitApConnectionHistoryPage: mocks.getNativeConnectionHistory,
}))
vi.mock('../../api/v2TracksideAp', () => ({ getTracksideApBusinessPage: mocks.getNativeSwitchAssociation }))
vi.mock('../../api/v2SwitchLldp', () => ({ getSwitchLldpPage: mocks.getNativeLldpPage }))
vi.mock('../../api/v2CollectionHistory', () => ({
  getV2CollectionHistory: mocks.getCollectionHistory,
  getV2CollectionTaskStatus: mocks.getCollectionTaskStatus,
  readPersistedCollectionTaskStatus: mocks.readPersistedCollectionTaskStatus,
  getV2CollectionHistoryRaw: mocks.getCollectionHistoryRaw,
  getV2CollectionHistoryRawEvidence: mocks.getCollectionHistoryRawEvidence,
  getV2ImportedMrMeshHistory: mocks.getImportedMrMeshHistory,
  getV2ImportedResourceHistory: mocks.getImportedResourceHistory,
}))
vi.mock('../../api/v2DeviceInventory', () => ({ listIntegerInventory: mocks.listInventory, getIntegerInventoryDetail: mocks.getInventoryDetail }))
vi.mock('../../api/v2AcResourceBatch', () => ({ getAcResourceBatch: mocks.getAcResourceBatch, stopAcResourceBatch: mocks.stopAcResourceBatch }))
vi.mock('../../api/acManagement', async importOriginal => ({ ...await importOriginal<typeof import('../../api/acManagement')>(), listAcControllers: mocks.legacyControllerList, getAcDeployments: mocks.legacyDeployments }))
vi.mock('../../api/acWebParity', () => ({
  createAcActionPlan: mocks.createActionPlan,
  confirmAcActionPlan: mocks.confirmActionPlan,
  executeAcActionPlan: mocks.executeActionPlan,
  getAcActionPlan: mocks.getActionPlan,
  getAcActionAudit: mocks.getActionAudit,
  startAcOmniPeekPreview: vi.fn(),
  getAcOmniPeekPreview: vi.fn(),
  startAcOmniPeekExport: vi.fn(),
  getAcExternalTerminalOptions: mocks.getExternalTerminalOptions,
  openAcFitApExternalTerminal: mocks.openExternalTerminal,
}))
vi.mock('../../components/feedback/useConfirm', () => ({ useConfirm: () => ({ confirm: mocks.confirm }) }))
vi.mock('../../stores/acManagement', () => ({ useAcManagementStore: () => mocks.store }))
vi.mock('../../stores/tasks', () => ({ useTaskStore: () => mocks.taskStore }))

import AcManagementView from './AcManagementView.vue'
import WirelessWorkbenchView from './WirelessWorkbenchView.vue'
import V2CollectionHistoryPanel from '../devices/V2CollectionHistoryPanel.vue'
import NativeApConnectionEvidence from '../rail-transit/NativeApConnectionEvidence.vue'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode, markSiteContextSwitching } from '../../stores/siteContext'
import { resetRendererFeaturesForTest, setRendererFeaturesForTest } from '../../features'

const passthrough = defineComponent({
  inheritAttrs: false,
  setup(_props, { slots }) {
    const attrs = useAttrs()
    return () => h('div', attrs, slots.default?.())
  },
})

const dialogStub = defineComponent({
  inheritAttrs: false,
  setup(_props, { slots }) {
    const attrs = useAttrs()
    return () => h('div', attrs, [slots.default?.(), slots.footer?.()])
  },
})

const buttonStub = defineComponent({
  inheritAttrs: false,
  emits: ['click'],
  setup(_props, { slots, emit }) {
    const attrs = useAttrs()
    return () => h('button', { ...attrs, onClick: () => emit('click') }, slots.default?.())
  },
})

const dropdownStub = defineComponent({
  inheritAttrs: false,
  setup(_props, { slots }) {
    return () => h('div', [slots.default?.(), slots.dropdown?.()])
  },
})

const dropdownItemStub = defineComponent({
  inheritAttrs: false,
  props: { disabled: Boolean },
  emits: ['click'],
  setup(props, { attrs, slots, emit }) {
    return () => h('button', { ...attrs, disabled: props.disabled, onClick: () => emit('click') }, slots.default?.())
  },
})

const descriptionsItemStub = defineComponent({
  props: { label: { type: String, default: '' } },
  setup(props, { slots }) {
    return () => h('div', { class: 'description-item', 'data-label': props.label }, [
      h('span', { class: 'description-label' }, props.label),
      slots.default?.(),
    ])
  },
})

const tagStub = defineComponent({
  inheritAttrs: false,
  props: { type: { type: String, default: 'info' } },
  setup(props, { slots }) {
    const attrs = useAttrs()
    return () => h('span', { ...attrs, class: ['el-tag', attrs.class], 'data-type': props.type }, slots.default?.())
  },
})

const alertStub = defineComponent({
  props: { title: { type: String, default: '' }, type: { type: String, default: 'info' } },
  setup(props, { slots }) {
    return () => h('div', { class: 'el-alert', 'data-type': props.type }, [props.title, slots.default?.()])
  },
})

const optionStub = defineComponent({
  props: { label: { type: String, default: '' }, value: { type: String, default: '' } },
  setup(props) {
    return () => h('option', { value: props.value }, props.label)
  },
})

const dataTableStub = defineComponent({
  name: 'NcDataTable',
  props: { tableId: { type: String, default: '' }, contextMenuItems: { type: Array, default: () => [] }, columns: { type: Array, default: () => [] }, data: { type: Array, default: () => [] } },
  setup(props, { slots }) {
    return () => h('div', { class: 'nc-data-table', 'data-table-id': props.tableId, 'data-menu-count': props.contextMenuItems.length, 'data-row-count': props.data.length },
      mocks.nativeBinding ? props.data.flatMap(row => [h('p', String((row as { name?: string }).name || '')), slots['cell-actions']?.({ row })]) : [])
  },
})

const multiFilterStub = defineComponent({
  name: 'NcMultiValueFilter',
  props: { options: { type: Array, default: () => [] } },
  setup(props) {
    return () => h('div', { class: 'multi-filter-options' }, (props.options as string[]).join(' '))
  },
})

const nativeSelectStub = defineComponent({
  props: { modelValue: String, placeholder: String },
  emits: ['update:modelValue'],
  setup(props, { slots, emit }) {
    return () => h('select', { 'data-native-select': props.placeholder, value: props.modelValue,
      onChange: (event: Event) => emit('update:modelValue', (event.target as HTMLSelectElement).value) }, slots.default?.())
  },
})
const stubs: Record<string, Component> = {
  ElAlert: alertStub,
  ElButton: buttonStub,
  ElCheckbox: passthrough,
  ElDescriptions: passthrough,
  ElDescriptionsItem: descriptionsItemStub,
  NcFloatingWindow: passthrough,
  ElDropdown: dropdownStub,
  ElDropdownItem: dropdownItemStub,
  ElDropdownMenu: passthrough,
  ElDialog: dialogStub,
  ElEmpty: passthrough,
  ElForm: passthrough,
  ElFormItem: passthrough,
  ElInput: passthrough,
  ElInputNumber: passthrough,
  ElOption: optionStub,
  ElPagination: passthrough,
  ElSelect: passthrough,
  ElRadio: passthrough,
  ElRadioGroup: passthrough,
  ElTabPane: passthrough,
  ElTabs: passthrough,
  ElTag: tagStub,
  ElTooltip: passthrough,
  NcDataTable: dataTableStub,
  NcMultiValueFilter: multiFilterStub,
  AcOmniPeekExportDialog: passthrough,
}

function optical(overrides: Record<string, unknown> = {}) {
  return {
    optical_status: 'warning',
    optical_severity: 'warning',
    raw_status: 'alarm',
    ap_rx_status: 'normal',
    switch_rx_status: 'abnormal',
    tx_power_status: 'unknown',
    ap_offline_related: false,
    ap_online_status: 'online',
    data_freshness: 'fresh',
    is_current_anomaly: true,
    anomaly_reason: '检测到交换机侧收光一般告警：-19.75 dBm；AP 侧收光正常：-8.63 dBm。当前 AP 在线。',
    source_switch: '01-小洋江站1',
    source_interface: 'GE2/0/18',
    tx_power: '-6.13',
    rx_power: '-8.63',
    switch_rx_power: '-19.75',
    temperature: '',
    voltage: '',
    bias_current: '',
    threshold_status: '一般告警',
    error_summary: '',
    updated_at: '2026-07-22T08:21:44+08:00',
    ...overrides,
  }
}

function makeStore(selectedOptical = optical()) {
  return reactive({
    summary: {
      site_id: 'demo',
      acs: [{
        id: 'ac-1',
        name: '测试 AC',
        management_ip: '10.0.0.1',
        model: '',
        software_version: '',
        ap_total: 1,
        online_aps: 1,
        offline_aps: 0,
        unauthenticated_aps: 0,
        radio_total: 2,
        optical_anomalies: 1,
        updated_at: '',
        data_source: 'SQLite 已采集数据',
      }],
      ap_total: 1,
      online_aps: 1,
      offline_aps: 0,
      unauthenticated_aps: 0,
      radio_total: 2,
      optical_anomalies: 1,
      updated_at: '',
      message: '',
    },
    activeAc: {
      id: 'ac-1',
      name: '测试 AC',
      management_ip: '10.0.0.1',
      model: '',
      software_version: '',
      ap_total: 1,
      online_aps: 1,
      offline_aps: 0,
      unauthenticated_aps: 0,
      radio_total: 2,
      optical_anomalies: 1,
      updated_at: '',
      data_source: 'SQLite 已采集数据',
    },
    filters: {
      ac_id: 'ac-1',
      page: 1,
      page_size: 50,
      query: '',
      status: '',
      station: '',
      section: '',
      model: '',
      switch: '',
      optical_status: '',
      sort_by: 'topology',
      sort_order: 'asc',
    },
    multiFilters: {
      statuses: [], optical_statuses: [], stations: [], sections: [], models: [], switches: [],
    },
    filterOptions: {
      stations: ['小洋江站'],
      sections: ['小洋江-鄞州大道'],
      models: ['WA6522'],
      switches: ['01-小洋江站1'],
    },
    aps: [],
    total: 0,
    selected: {
      ap: {
        id: 'ap-1',
        ac_id: 'ac-1',
        ac_name: '测试 AC',
        name: 'bc5a-3457-7100',
        ip: '10.0.1.10',
        mac: 'bc5a-3457-7100',
        status: 'online',
        state_display: '运行',
        model: '',
        online_time: '',
        is_unauthenticated: false,
        radio1_status: '',
        radio2_status: '',
        radio1_channel: '',
        radio2_channel: '',
        radio1_power: '',
        radio2_power: '',
        station: '',
        station_source: 'empty',
        section: '',
        mileage: '',
        direction: '',
        location_note: '',
        switch_name: '01-小洋江站1',
        switch_interface: 'GE2/0/18',
        lldp_status: '',
        optical_status: 'warning',
        optical_severity: 'warning',
        optical_data_freshness: 'fresh',
        optical_is_current_anomaly: true,
        optical_rx_power: '-8.63',
        updated_at: '',
      },
      detail: { forwarding_mode: 'local', capwap_data_tunnel_status: 'Up' },
      collection_tasks: [{ id: 'task-1', name: 'AP detail collection', status: 'COMPLETED' }],
      mesh_links: [{ id: 42, mr_name: 'MR-1', peer_radio: '2', rssi: -54 }],
      radios: [],
      lldp: {
        switch_name: '01-小洋江站1',
        switch_ip: '',
        interface_name: 'GE2/0/18',
        lldp_neighbor: '',
        port_status: 'UP',
        vlan: '',
        optical_module_status: '',
        match_status: '',
        source: '',
        updated_at: '',
      },
      optical: selectedOptical,
      connection: { ip_address: '', state: '', connected_at: '', updated_at: '' },
    },
    snapshots: [],
    snapshotTotal: 0,
    snapshotPage: 1,
    snapshotPageSize: 30,
    snapshotType: '',
    configContent: null,
    configDiff: null,
    loading: false,
    detailLoading: false,
    configLoading: false,
    error: '',
    refreshTask: null,
    refreshTasks: {},
    actionTask: null,
    refreshStarting: false,
    isRefreshTaskActive: vi.fn(() => false),
    isRefreshStarting: vi.fn(() => false),
    startPolling: vi.fn(),
    stopPolling: vi.fn(),
    manualRefresh: vi.fn(),
    setAcId: vi.fn(),
    applyFilters: vi.fn(),
    setPage: vi.fn(),
    setPageSize: vi.fn(),
    refreshSnapshots: vi.fn(),
    setSnapshotPage: vi.fn(),
    setSnapshotType: vi.fn(),
    selectAp: vi.fn(),
    loadConfig: vi.fn(),
    loadDiff: vi.fn(),
    loadMoreConfig: vi.fn(),
    startAcInfoRefresh: vi.fn(),
    startFitApRefresh: vi.fn(),
    startFitApDetailRefresh: vi.fn(),
    startOpticalRefresh: vi.fn(),
    startApOpticalRefresh: vi.fn(),
    startFitApDelete: vi.fn(),
    startFitApMetadataImport: vi.fn(),
    startFitApMetadataSave: vi.fn(),
    trackActionTask: vi.fn(),
  })
}

function mountView(selectedOptical = optical(), activeAction = '', component: Component = AcManagementView,
  extraStubs: Record<string, Component> = {}): VueWrapper {
  mocks.store = makeStore(selectedOptical)
  if (activeAction) {
    ;(mocks.store.isRefreshTaskActive as ReturnType<typeof vi.fn>).mockImplementation(
      (action: string) => action === activeAction,
    )
  }
  mocks.taskStore = reactive({ tasks: [], acquirePolling: vi.fn(), releasePolling: vi.fn(), refresh: vi.fn() })
  return mount(component, {
    global: {
      stubs: { ...stubs, ...(mocks.nativeBinding ? { ElSelect: nativeSelectStub } : {}), ...extraStubs },
      directives: { loading: () => undefined },
    },
  })
}

function readyForAcHistory(scope: NonNullable<typeof mocks.nativeBinding>, enrolled = false) {
  return { model: 'netconsole-v2-integer', schema_version: 1, status: 'ready', profile: 'persistent-readonly',
    site_id: scope.siteId, launch_id: scope.launchId, enrolled_history_read: enrolled }
}

beforeEach(() => {
  mocks.getIntegerRuntimeReady.mockReset().mockImplementation(async () => readyForAcHistory(mocks.nativeBinding!))
  mocks.readPersistedTaskHistory.mockReset().mockResolvedValue({ items: [], next_cursor: null, unknown_time_count: 0 })
})

describe('AC Management optical detail behavior', () => {
  it('binds FIT-AP detail to collected WLAN, MESH, and task evidence', () => {
    const wrapper = mountView()
    expect(wrapper.find('[data-label="转发模式"]').text()).toContain('local')
    expect(wrapper.find('[data-label="CAPWAP 数据隧道"]').text()).toContain('Up')
    expect(wrapper.find('[data-table-id="ac-fit-ap-mesh"]').attributes('data-row-count')).toBe('1')
    expect(wrapper.text()).toContain('AP detail collection')
    expect(wrapper.text()).toContain('COMPLETED')
    wrapper.unmount()
  })

  beforeEach(() => {
    setRendererFeaturesForTest({
      'capability.ac.dangerous_actions': { visible: true, enabled: true },
      'capability.ac.external_terminal': { visible: true, enabled: true },
      'ac.omnipeek_name_table_export': { visible: true, enabled: true },
      'capability.desktop_native_integration': { visible: true, enabled: true },
    })
    mocks.routerPush.mockReset()
    mocks.confirm.mockReset()
    mocks.openExternalUrl.mockReset()
    mocks.hostType = 'electron'
    mocks.nativeBinding = undefined
    mocks.acResourceBatchSupported = false
    mocks.nativeCollectionScopes = []
    mocks.runtimeCollectionOperations = []
    mocks.requestNativeCollection.mockReset()
    mocks.startAcResourceBatch.mockReset()
    mocks.getAcResourceBatch.mockReset()
    mocks.stopAcResourceBatch.mockReset()
    mocks.getNativeAcResourceCurrent.mockReset().mockResolvedValue({
      site_id: '9007199254740993', launch_id: 'a'.repeat(32), ac_id: '9007199254740994', address_id: '1',
      status: 'absent', source_id: null, generation_id: null, observed_at_ns: null, evidence: null, items: [], group_names: [], total_count: 0, filtered_total_count: 0, reported_states:null, next_cursor: null,
    })
    mocks.getCollectionHistory.mockReset().mockResolvedValue({ items: [], next_cursor: null })
    mocks.getCollectionHistoryRaw.mockReset().mockResolvedValue(new Uint8Array())
    mocks.getCollectionHistoryRawEvidence.mockReset().mockResolvedValue(new Uint8Array())
    mocks.getImportedMrMeshHistory.mockReset().mockResolvedValue({ items: [], next_cursor: null, evidence: 'MACHINE_RETURN_RECONCILED' })
    mocks.getImportedResourceHistory.mockReset().mockResolvedValue({ items: [], next_cursor: null, evidence: 'MACHINE_RESOURCE_RETURN_RECONCILED', sources: [] })
    setSiteContextMode('legacy')
    clearSiteContext()
    mocks.createActionPlan.mockReset()
    mocks.confirmActionPlan.mockReset()
    mocks.executeActionPlan.mockReset()
    mocks.getActionPlan.mockReset()
    mocks.getActionAudit.mockReset().mockResolvedValue({})
    mocks.getExternalTerminalOptions.mockReset()
    mocks.openExternalTerminal.mockReset()
  })

  it('renders formal AC actions and OmniPeek with explicit production feature states', () => {
    const wrapper = mountView()

    expect(wrapper.text()).toContain('一键固化新上线 AP')
    expect(wrapper.text()).toContain('一键开启 AP 远程登入')
    expect(wrapper.text()).toContain('导出 OmniPeek 名称表')
    expect(wrapper.find('[data-table-id="ac-fit-ap-resources"]').attributes('data-menu-count')).toBe('4')
    wrapper.unmount()
  })

  it('renders AC content without the legacy task banner and keeps refresh submission actions', async () => {
    const wrapper = mountView()

    expect(wrapper.text()).not.toContain('AC 任务 · 运行中')
    expect(wrapper.text()).not.toContain('打开任务中心')
    expect(wrapper.find('.task-summary').exists()).toBe(false)
    expect(wrapper.find('[data-table-id="ac-fit-ap-resources"]').exists()).toBe(true)

    await wrapper.findAll('button').find((button) => button.text().includes('更新 AC 信息'))!.trigger('click')
    await wrapper.findAll('button').find((button) => button.text().includes('更新 FIT-AP 资源'))!.trigger('click')

    expect(mocks.store!.startAcInfoRefresh).toHaveBeenCalledOnce()
    expect(mocks.store!.startFitApRefresh).toHaveBeenCalledOnce()
    wrapper.unmount()
  })

  it('keeps unrelated AC operations enabled while one operation is active', async () => {
    const wrapper = mountView(optical(), 'ac_info_refresh')

    const info = wrapper.findAll('button').find((button) => button.text().includes('更新 AC 信息'))!
    const fitAp = wrapper.findAll('button').find((button) => button.text().includes('更新 FIT-AP 资源'))!
    expect(info.attributes('disabled')).toBe('')
    expect(fitAp.attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('renders generated FIT-AP resource filter options', async () => {
    const wrapper = mountView()

    await wrapper.findAll('button').find((button) => button.text().includes('更多筛选'))?.trigger('click')

    expect(wrapper.find('[placeholder="全部归属站点"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('小洋江-鄞州大道')
    expect(wrapper.text()).toContain('WA6522')
    expect(wrapper.text()).toContain('01-小洋江站1')
    wrapper.unmount()
  })

  it('shows a preserved AP MAC independently from an offline AP address', async () => {
    const wrapper = mountView()
    Object.assign((mocks.store!.selected as Record<string, Record<string, unknown>>).ap, {
      ip: '',
      mac: 'bc5a-3457-b5e0',
      status: 'offline',
    })
    await wrapper.vm.$nextTick()

    expect(wrapper.find('.detail-heading p').text()).toBe('-- · bc5a-3457-b5e0')
    expect(wrapper.find('.detail-heading .el-tag').text()).toBe('离线')
    wrapper.unmount()
  })

  it('keeps external terminal enabled in Electron and disabled with a reason in Browser mode', () => {
    const wrapper = mountView()
    const menu = wrapper.findComponent(dataTableStub).props('contextMenuItems') as Array<Record<string, unknown>>
    const external = menu.find((item) => item.key === 'external-terminal')!
    const row = { id: 'ap-1', name: 'AP-1', ip: '10.0.0.2', status: 'online' }

    expect((external.disabled as (context: unknown) => boolean)({ row })).toBe(false)
    mocks.hostType = 'browser'
    const browserWrapper = mountView()
    const browserMenu = browserWrapper.findComponent(dataTableStub).props('contextMenuItems') as Array<Record<string, unknown>>
    const browserExternal = browserMenu.find((item) => item.key === 'external-terminal')!
    expect((browserExternal.disabled as (context: unknown) => boolean)({ row })).toBe(true)
    expect((browserExternal.disabledReason as (context: unknown) => string)({ row })).toContain('仅桌面版')
    wrapper.unmount()
    browserWrapper.unmount()
    resetRendererFeaturesForTest()
  })

  it('does not render or call the removed FIT-AP remote login profile flow', async () => {
    mocks.getExternalTerminalOptions.mockResolvedValue({
      default_terminal_type: 'securecrt',
      options: [{ terminal_type: 'securecrt', label: 'SecureCRT' }],
    })
    const legacyMissingCode = ['AP', 'CREDENTIALS', 'MISSING'].join('_')
    mocks.openExternalTerminal.mockRejectedValue(Object.assign(new Error('legacy missing credentials'), { code: legacyMissingCode }))
    const wrapper = mountView()
    const menu = wrapper.findComponent(dataTableStub).props('contextMenuItems') as Array<Record<string, unknown>>
    const external = menu.find((item) => item.key === 'external-terminal')!

    await (external.action as (context: unknown) => Promise<void>)({
      row: { id: 'ap-1', name: 'AP-1', ip: '10.0.0.2', status: 'online' },
    })
    await vi.waitFor(() => expect(mocks.openExternalTerminal).toHaveBeenCalledWith('ap-1', 'ac-1', 'securecrt'))

    expect(wrapper.text()).not.toContain(['配置 FIT-AP', '远程登录'].join(' '))
    expect(wrapper.text()).not.toContain(['保存并', '打开终端'].join(''))
    expect(wrapper.text()).not.toContain(['远程登录', '密码'].join(''))
    wrapper.unmount()
  })

  it('renders independent optical samples in switch-first order and marks only the stale side', () => {
    const wrapper = mountView(optical({
      switch_optical: { rx_power: '-19.75', status: 'critical', collected_at: '2026-12-09T01:02:03+08:00', freshness: 'stale' },
      ap_optical: { rx_power: '-8.63', status: 'normal', collected_at: '2026-12-09T02:03:04+08:00', freshness: 'fresh' },
    }))
    const sw = wrapper.get('[data-label="交换机侧收光光衰"]')
    const ap = wrapper.get('[data-label="AP侧收光光衰"]')
    expect(sw.text()).toContain('-19.75 dBm')
    expect(sw.text()).toContain('2026-12-09 01:02:03')
    expect(sw.text()).toContain('已过期')
    expect(sw.find('.optical-value-danger').exists()).toBe(true)
    expect(ap.text()).toContain('-8.63 dBm')
    expect(ap.text()).toContain('2026-12-09 02:03:04')
    expect(ap.text()).not.toContain('已过期')
    expect(wrapper.text().indexOf('交换机侧收光光衰')).toBeLessThan(wrapper.text().indexOf('AP侧收光光衰'))
    wrapper.unmount()
  })

  it('shows the last valid sample and its status separately from failed collection', () => {
    const wrapper = mountView(optical({
      switch_optical: { rx_power: '', status: 'link_down', collected_at: '', freshness: 'unknown', last_known_rx_power: '-12.45', last_known_collected_at: '2026-12-09T01:02:03Z', last_known_status: 'normal' },
    }))
    const sw = wrapper.get('[data-label="交换机侧收光光衰"]')
    expect(sw.text()).toContain('-12.45 dBm')
    expect(sw.text()).toContain('2026-12-09 09:02:03')
    expect(sw.text()).toContain('已过期')
    expect(wrapper.get('[data-label="交换机侧光衰状态"]').text()).toContain('正常')
    wrapper.unmount()
  })

  it('previews fixed commands and never executes before explicit confirmation', async () => {
    const plan = {
      plan_id: 'plan-1', target_id: 'ac-1', action_id: 'persist_auto_ap', action_label: '固化新 AP',
      plan_digest: 'digest', confirm_token: 'secret-token', expires_at: Date.now() + 60_000,
      status: 'PREVIEW', command_summary: ['system-view', 'wlan auto-ap persistent all', 'save force', 'return', 'quit'], task_id: '',
    }
    mocks.createActionPlan.mockResolvedValue(plan)
    mocks.confirmActionPlan.mockResolvedValue({ ...plan, status: 'CONFIRMED' })
    mocks.executeActionPlan.mockResolvedValue({ ...plan, status: 'EXECUTING', task_id: 'action-task-1' })
    const wrapper = mountView()

    await wrapper.findAll('button').find((button) => button.text().includes('一键固化新上线 AP'))!.trigger('click')
    await wrapper.vm.$nextTick()

    expect(mocks.createActionPlan).toHaveBeenCalledWith('ac-1', 'persist_auto_ap')
    expect(wrapper.text()).toContain('wlan auto-ap persistent all')
    expect(wrapper.text()).not.toContain('secret-token')
    expect(mocks.executeActionPlan).not.toHaveBeenCalled()

    await wrapper.findAll('button').find((button) => button.text().includes('确认并执行真实配置'))!.trigger('click')
    await vi.waitFor(() => expect(mocks.executeActionPlan).toHaveBeenCalledWith('plan-1'))
    expect((mocks.store!.trackActionTask as ReturnType<typeof vi.fn>)).toHaveBeenCalledWith('action-task-1')
    wrapper.unmount()
  })
})

it('uses the mature AC route against exact native Catalog pages, with association details and no legacy polling', async () => {
  const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
  const ac = { device_id: '9007199254740994', name: 'TEST AC', kind: 'ac', org_id: null, retired: false, primary_address: '192.0.2.1', backup_address: '192.0.2.9' }
  const ap = { device_id: '9007199254740995', name: 'TEST AP', kind: 'fit_ap', org_id: 3, retired: false, primary_address: '192.0.2.2', backup_address: '192.0.2.3' }
  const nextAp = { ...ap, device_id: '9007199254740996', name: '=TEST AP next', org_id: null, retired: true, primary_address: null, backup_address: '192.0.2.5' }
  const empty = { items: [], next_cursor: null, has_more: false }
  const wired = { site_id: scope.siteId, launch_id: scope.launchId }
  mocks.nativeBinding = scope
  mocks.nativeCollectionScopes = [
    { operation: 'fit-ap', deviceId: ap.device_id, addressId: '2' },
  ]
  mocks.runtimeCollectionOperations = ['ac-fit-ap-resources']
  mocks.requestNativeCollection.mockReset().mockResolvedValue({ status: 'observed' })
  mocks.getNativeAcResourceCurrent.mockReset().mockResolvedValue({
    ...wired, ac_id: ac.device_id, address_id: '99', status: 'absent',
    source_id: null, generation_id: null, observed_at_ns: null, evidence: null, items: [],
    group_names: [], total_count: 0, filtered_total_count: 0, reported_states:null, next_cursor: null,
  })
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId, display_name: 'TEST 局点' })
  mocks.listInventory.mockReset().mockResolvedValue({ ...wired, items: [ac], next_cursor: null, has_more: false })
  mocks.listNativeOrgs.mockReset().mockImplementation(async (site: string, options: { afterId?: number }) => ({
    site_id: site, launch_id: mocks.nativeBinding?.launchId,
    items: options.afterId ? [{ org_id: 3, parent_org_id: 1, name: 'Same station', kind: 'station' },
      { org_id: 4, parent_org_id: 2, name: 'Same station', kind: 'station' }]
      : [{ org_id: 1, parent_org_id: null, name: 'Line A', kind: 'line' }, { org_id: 2, parent_org_id: null, name: 'Line B', kind: 'line' }],
    has_more: !options.afterId, next_cursor: options.afterId ? null : 2,
  }))
  mocks.getInventoryDetail.mockReset().mockImplementation(async (_site: string, id: string, options: { afterFitApId?: string; fitApOrganization?: string; fitApSearch?: string }) => id === ac.device_id
    ? { ...wired, device: ac, controller_id: null, controller_name: null,
        addresses: { ...empty, items: [
          { address_id: 1, role: 'PRIMARY', address: '192.0.2.1' },
          { address_id: 99, role: 'BACKUP', address: '192.0.2.9' },
        ] }, ports: empty,
        fit_ap_summary: options.fitApOrganization === '4' ? { total: 0, retired: 0, unassigned: 0, segment_unrecorded: 0 } : { total: 2, retired: 1, unassigned: 0, segment_unrecorded: 1 },
        fit_aps: options.fitApOrganization === '4' ? empty : options.afterFitApId ? { items: [nextAp], next_cursor: null, has_more: false } : { items: [ap], next_cursor: ap.device_id, has_more: true } }
    : { ...wired, device: ap, controller_id: ac.device_id, controller_name: ac.name, ports: empty, fit_aps: empty,
        addresses: { ...empty, items: [
          { address_id: 1, role: 'PRIMARY', address: '192.0.2.2' },
          { address_id: 2, role: 'BACKUP', address: '192.0.2.3' },
        ] } })
  const observed = { interface: 'GE1/0/1', ac_id: ac.device_id, source_id: 1, generation_id: 1, observed_at_ns: '100', rx_dbm: 0, tx_dbm: null }
  mocks.nativeClipboard.mockReset().mockResolvedValue({ success: true })
  mocks.getNativeOptical.mockReset().mockResolvedValue({ ...wired, fit_ap_id: ap.device_id, address_id: 2, next_cursor: null, items: [observed] })
  const wrapper = mountView()
  try {
    await flushPromises()
    expect(mocks.listInventory).toHaveBeenCalledWith(scope.siteId, { search: '', organization: '', kind: 'ac' }, expect.objectContaining({ signal: expect.anything() }))
    expect(mocks.store?.startPolling).not.toHaveBeenCalled()
    expect(mocks.taskStore?.acquirePolling).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('更新 FIT-AP 资源')
    await wrapper.find('.ac-controller-entry').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('主管理地址 192.0.2.1')
    expect(wrapper.text()).toContain('TEST AP')
    const findButton = (label: string) => wrapper.findAll('button').find(button => button.text() === label)!
    const apTable = wrapper.findAllComponents(dataTableStub).find(table => table.props('tableId') === 'ac-fit-ap-resources')!
    expect(apTable.props('data')).toEqual([ap])
    await findButton('复制本页 FIT-AP 资源').trigger('click')
    await flushPromises()
    expect(mocks.nativeClipboard).toHaveBeenCalledWith(expect.stringContaining('TEST AC\tTEST AP\t192.0.2.2\t192.0.2.3\tSame station · 车站 / Line A\t已登记\t未知'))
    expect(mocks.nativeClipboard.mock.calls[0][0]).not.toContain(ap.device_id)
    mocks.download.mockResolvedValue({status:'saved'})
    await findButton('导出当前筛选 Excel').trigger('click');await flushPromises()
    expect(mocks.download).toHaveBeenCalledWith(expect.objectContaining({apiPath:'/api/v2/integer/catalog/fit-ap-inventory/export',query:expect.objectContaining({ac_id:String(ac.device_id),mode:'filtered'})}))
    apTable.vm.$emit('selection-change',[ap]);await flushPromises()
    await findButton('导出本页勾选（1）').trigger('click');await flushPromises()
    expect(mocks.download).toHaveBeenCalledWith(expect.objectContaining({query:expect.objectContaining({ac_id:String(ac.device_id),mode:'selected',selected_ids:String(ap.device_id)})}))
    await findButton('导出当前 AC 全部 Excel').trigger('click');await flushPromises()
    expect(mocks.download).toHaveBeenCalledWith(expect.objectContaining({query:expect.objectContaining({ac_id:String(ac.device_id),mode:'all'})}))

    await findButton('AC 详情').trigger('click')
    const selectedNativeAddress = wrapper.find('select[data-native-select="选择 AC 资源管理地址"]')
    expect((selectedNativeAddress.element as HTMLSelectElement).value).toBe('1')
    await selectedNativeAddress.setValue('99')
    await flushPromises()
    const refreshedResourceCurrent = {
      ...wired,
      ac_id: ac.device_id,
      address_id: '99',
      status: 'observed',
      source_id: '1',
      generation_id: '1',
      observed_at_ns: '101',
      evidence: 'a'.repeat(64),
      items: [{ ap_name: 'TEST AP', ap_mac: '00:11:22:33:44:55', ap_ip:'192.0.2.41',model:'WA6624X',serial_number:'SN-01',group_name:'default',
        state_raw:'R/M',state_display:'运行(主)',online_time:'1:00:00',
        rid1_status:'Up',rid1_channel:'149',rid1_bandwidth:'40',rid1_usage:'27',rid1_tx_power:'17',rid1_clients:'0',
        rid2_status:'Down',rid2_channel:'36',rid2_bandwidth:'20',rid2_usage:'0',rid2_tx_power:'12',rid2_clients:'0',
        rid3_status:'Up',rid3_channel:'52',rid3_bandwidth:'80',rid3_usage:'11',rid3_tx_power:'18',rid3_clients:'4' }], group_names:['default'], total_count: 1, filtered_total_count: 1, reported_states:{running:1,offline:0,other_known:0,unknown:0}, next_cursor: null,
    }
    const resourceReadsBeforeCollect = mocks.getNativeAcResourceCurrent.mock.calls.length
    mocks.getNativeAcResourceCurrent.mockResolvedValueOnce(refreshedResourceCurrent)
    await findButton('采集 AC/FIT-AP 资源').trigger('click')
    await flushPromises()
    expect(mocks.requestNativeCollection).toHaveBeenCalledWith({
      operation: 'ac-fit-ap-resources', deviceId: ac.device_id, addressId: '99',
    })
    expect(mocks.getNativeAcResourceCurrent).toHaveBeenCalledTimes(resourceReadsBeforeCollect + 1)
    expect(mocks.getNativeAcResourceCurrent).toHaveBeenLastCalledWith(
      expect.objectContaining({ ...scope, acId: ac.device_id, addressId: 99 }),
      expect.any(AbortSignal), undefined, undefined, '',
    )
    expect(wrapper.get('[data-testid="native-ac-resource-current"]').text()).toContain('最近完整 AC/FIT-AP 资源快照：1 条')
    mocks.getNativeAcResourceCurrent.mockResolvedValueOnce(refreshedResourceCurrent)
    await wrapper.get('select[aria-label="筛选 AC 报告 AP 分组"]').setValue('group:default')
    await flushPromises()
    expect(mocks.getNativeAcResourceCurrent).toHaveBeenLastCalledWith(
      expect.objectContaining({ ...scope, acId: ac.device_id, addressId: 99 }), expect.any(AbortSignal), undefined, { groupName: 'default' }, '',
    )
    expect(wrapper.get('[data-testid="native-ac-resource-current"]').text()).toContain('当前分组匹配 1 / 1 条')
    mocks.getNativeAcResourceCurrent.mockResolvedValueOnce(refreshedResourceCurrent)
    const resourceSearch = wrapper.get('#native-ac-resource-search')
    await resourceSearch.setValue('  00:11:22:33:44:55  ')
    await wrapper.get('form.native-ac-resource-search').trigger('submit')
    await flushPromises()
    expect(mocks.getNativeAcResourceCurrent).toHaveBeenLastCalledWith(
      expect.objectContaining({ ...scope, acId: ac.device_id, addressId: 99 }), expect.any(AbortSignal), undefined, { groupName: 'default' }, '00:11:22:33:44:55',
    )
    expect(wrapper.get('[data-testid="native-ac-resource-current"]').text()).toContain('当前筛选匹配 1 / 1 条')
    expect(wrapper.get('[data-testid="native-ac-resource-snapshot"]').text()).toContain('TEST AP')
    expect(wrapper.get('[data-testid="native-ac-resource-snapshot"]').text()).toContain('00:11:22:33:44:55')
    const observation=wrapper.get('[data-testid="native-ac-resource-snapshot"]')
    for(const value of ['WA6624X','SN-01','default','R/M','运行(主)','1:00:00','状态 Up · 信道 149 · 带宽 40 · 利用率 27 · 发送功率 17 · 客户端 0',
      '状态 Down · 信道 36 · 带宽 20 · 利用率 0 · 发送功率 12 · 客户端 0','状态 Up · 信道 52 · 带宽 80 · 利用率 11 · 发送功率 18 · 客户端 4']) {
      expect(observation.text()).toContain(value)
    }
    const register = wrapper.get('[data-testid="native-ac-fit-ap-register"]')
    const registrationMessage = vi.spyOn(ElMessage, 'success').mockImplementation(() => ({ close: () => undefined }))
    const retiredSelection = vi.spyOn(ElMessageBox, 'prompt')
    try {
      mocks.registerDiscoveredFitAp.mockReset()
      mocks.confirm.mockReset().mockResolvedValueOnce(false).mockResolvedValueOnce(true)
      await register.trigger('click'); await flushPromises()
      expect(mocks.confirm).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('192.0.2.9。登记 AP「TEST AP」，管理地址 192.0.2.41，物理 MAC 00:11:22:33:44:55，序列号 SN-01。'),
      }))
      expect(mocks.registerDiscoveredFitAp).not.toHaveBeenCalled()
      expect(registrationMessage).not.toHaveBeenCalled()

      let confirmReadback!: (result: { status: string; device_id: string; address_id: string }) => void
      mocks.registerDiscoveredFitAp.mockReturnValueOnce(new Promise(resolve => { confirmReadback = resolve }))
      const inventoryReads = mocks.getInventoryDetail.mock.calls.length
      await register.trigger('click'); await flushPromises()
      await register.trigger('click'); await flushPromises()
      expect(mocks.registerDiscoveredFitAp).toHaveBeenCalledExactlyOnceWith(
        { ...scope, acId: ac.device_id, addressId: 99 }, refreshedResourceCurrent,
        { role: 'BACKUP', address: '192.0.2.9' },
        expect.objectContaining({ name: 'TEST AP', address: '192.0.2.41', mac: '00:11:22:33:44:55', serial: 'SN-01' }),
      )
      expect(registrationMessage).not.toHaveBeenCalled()
      expect(mocks.getInventoryDetail).toHaveBeenCalledTimes(inventoryReads)
      mocks.getNativeAcResourceCurrent.mockResolvedValueOnce(refreshedResourceCurrent)
      confirmReadback({ status: 'registered', device_id: '9007199254740998', address_id: '101' })
      await flushPromises()
      expect(registrationMessage).toHaveBeenCalledWith('FIT-AP 已登记')
      expect(mocks.getInventoryDetail).toHaveBeenCalledTimes(inventoryReads + 1)

      const originalSelection = mocks.registerDiscoveredFitAp.mock.calls[0]
      const preview = {
        status: 'replacement_confirmation_required', retired_device_id: '9007199254740996',
        retired_address_id: '98', retired_mac: '001122334499', retired_serial_number: 'SN-OLD',
      }
      const replace = wrapper.get('[data-testid="native-ac-fit-ap-replace"]')
      registrationMessage.mockClear()
      retiredSelection.mockRejectedValueOnce('cancel')
      mocks.registerDiscoveredFitAp.mockReset()
      await replace.trigger('click'); await flushPromises()
      expect(mocks.registerDiscoveredFitAp).not.toHaveBeenCalled()

      retiredSelection.mockResolvedValue({ value: preview.retired_device_id, action: 'confirm' } as
        Parameters<typeof retiredSelection.mockResolvedValue>[0])
      mocks.confirm.mockReset().mockResolvedValueOnce(false)
      mocks.registerDiscoveredFitAp.mockReset().mockResolvedValueOnce(preview)
      await replace.trigger('click'); await flushPromises()
      expect(mocks.confirm).toHaveBeenCalledTimes(1)
      expect(mocks.confirm).toHaveBeenLastCalledWith(expect.objectContaining({
        title: '登记替换后的 FIT-AP', message: expect.stringContaining(
          '报告地址为 192.0.2.41。退役设备 ID 9007199254740996，物理 MAC 001122334499，序列号 SN-OLD。新设备物理 MAC 00:11:22:33:44:55，序列号 SN-01。',
        ),
      }))
      expect(mocks.registerDiscoveredFitAp).toHaveBeenCalledExactlyOnceWith(...originalSelection, preview.retired_device_id)
      expect(registrationMessage).not.toHaveBeenCalled()

      mocks.confirm.mockReset().mockResolvedValueOnce(true)
      mocks.getNativeAcResourceCurrent.mockResolvedValueOnce(refreshedResourceCurrent)
      mocks.registerDiscoveredFitAp.mockReset().mockResolvedValueOnce(preview).mockResolvedValueOnce({
        status: 'registered', device_id: '9007199254740998', address_id: '101',
      })
      await replace.trigger('click'); await flushPromises()
      expect(mocks.registerDiscoveredFitAp).toHaveBeenCalledTimes(2)
      expect(mocks.registerDiscoveredFitAp).toHaveBeenLastCalledWith(...originalSelection, preview)
      expect(registrationMessage).toHaveBeenCalledExactlyOnceWith('FIT-AP 已登记')
    } finally {
      retiredSelection.mockRestore()
      registrationMessage.mockRestore()
      mocks.confirm.mockReset()
    }
    expect(wrapper.get('[data-testid="native-ac-resource-current"]').text()).toContain('备用 192.0.2.9')
    expect(wrapper.get('[data-testid="native-ac-reported-states"]').text()).toContain('运行 1')
    expect(wrapper.get('[data-testid="native-ac-reported-states"]').text()).toContain('未认证 AP 请单独读取')
    const unauthSelection={role:'BACKUP',address:'192.0.2.9',sourceId:'1',generationId:'1',observedAtNs:'101',evidence:'a'.repeat(64)}
    const unauthPage={...wired,ac_id:ac.device_id,address_id:'99',role:'BACKUP',address:'192.0.2.9',source_id:'1',generation_id:'1',
      observed_at_ns:'101',evidence:'a'.repeat(64),status:'observed',reason:null,total_count:2,next_offset:1,
      items:[{ap_name:'0011-2233-4466',apid:'7',ap_mac:'001122334466',state_raw:'J',model:'WA6624X',serial_number:'SN-07',dev_type:'Common',work_mode:'Normal'}]}
    mocks.getNativeUnauthenticated.mockReset().mockResolvedValueOnce(unauthPage)
    expect(mocks.getNativeUnauthenticated).not.toHaveBeenCalled()
    await findButton('查看本次未认证 AP').trigger('click');await flushPromises()
    expect(mocks.getNativeUnauthenticated).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({...scope,acId:ac.device_id,addressId:99}),
      unauthSelection,0,expect.any(AbortSignal))
    expect(wrapper.get('[data-testid="native-ac-unauthenticated"]').text()).toContain('0011-2233-4466')
    expect(wrapper.get('[data-testid="native-ac-unauthenticated"]').text()).toContain('原始报告未认证 AP：2 条')
    expect(wrapper.get('[data-testid="native-ac-resource-snapshot"]').text()).not.toContain('0011-2233-4466')
    mocks.getNativeUnauthenticated.mockResolvedValueOnce({...unauthPage,next_offset:null,items:[{...unauthPage.items[0],ap_name:'Second report AP'}]})
    await findButton('下一页未认证 AP').trigger('click');await flushPromises()
    expect(mocks.getNativeUnauthenticated).toHaveBeenLastCalledWith(expect.objectContaining({...scope,acId:ac.device_id,addressId:99}),
      unauthSelection,1,expect.any(AbortSignal))
    expect(wrapper.get('[data-testid="native-ac-unauthenticated"]').text()).toContain('Second report AP')
    mocks.getNativeUnauthenticated.mockResolvedValueOnce({...unauthPage,status:'unknown',reason:'unsupported_or_rejected',items:[],total_count:null,next_offset:null})
    await findButton('返回未认证首页').trigger('click');await flushPromises()
    expect(wrapper.get('[data-testid="native-ac-unauthenticated"]').text()).toContain('数量未知')
    expect(wrapper.get('[data-testid="native-ac-unauthenticated"]').text()).not.toContain('未认证 AP：0')
    await findButton('导出本次完整采集快照 Excel').trigger('click');await flushPromises()
    expect(mocks.download).toHaveBeenCalledWith(expect.objectContaining({apiPath:'/api/v2/integer/catalog/ac-fit-ap-resources/export',
      query:{site_id:scope.siteId,requested_launch_id:scope.launchId,ac_id:String(ac.device_id),address_id:'99',
        role:'BACKUP',address:'192.0.2.9',source_id:'1',generation_id:'1',observed_at_ns:'101',evidence:'a'.repeat(64)}}))

    const acAddressSelect = wrapper.find('select[data-native-select="选择 AC 资源管理地址"]')
    expect((acAddressSelect.element as HTMLSelectElement).value).toBe('99')
    const historyReadsBeforeFailedResult = mocks.getCollectionHistory.mock.calls.length
    mocks.requestNativeCollection.mockResolvedValueOnce({ status: 'failed' })
    await findButton('采集 AC/FIT-AP 资源').trigger('click')
    await flushPromises()
    expect(mocks.getCollectionHistory.mock.calls.length).toBeGreaterThan(historyReadsBeforeFailedResult)
    expect(mocks.getCollectionHistory).toHaveBeenLastCalledWith(expect.objectContaining({
      siteId: scope.siteId, launchId: scope.launchId, operation: 'AC_FIT_AP_RESOURCES', deviceId: ac.device_id, addressId: '99',
    }), expect.objectContaining({ limit: 20 }))

    mocks.requestNativeCollection.mockResolvedValueOnce({status:'unconfirmed'})
    mocks.recoverNativeCollection.mockReset().mockResolvedValueOnce({status:'unconfirmed'}).mockResolvedValueOnce({status:'drained'})
    await findButton('采集 AC/FIT-AP 资源').trigger('click')
    await flushPromises()
    expect(findButton('采集 AC/FIT-AP 资源')).toBeUndefined()
    await acAddressSelect.setValue('1')
    await flushPromises()
    expect(wrapper.find('[data-testid="native-ac-unauthenticated"]').exists()).toBe(false)
    expect(findButton('确认上次 AC 采集退出')).toBeUndefined()
    expect(findButton('采集 AC/FIT-AP 资源')).toBeUndefined()
    await acAddressSelect.setValue('99')
    await flushPromises()
    await findButton('确认上次 AC 采集退出').trigger('click')
    await flushPromises()
    expect(findButton('采集 AC/FIT-AP 资源')).toBeUndefined()
    await findButton('确认上次 AC 采集退出').trigger('click')
    await flushPromises()
    expect(mocks.recoverNativeCollection).toHaveBeenCalledTimes(2)
    expect(mocks.recoverNativeCollection).toHaveBeenCalledWith({operation:'ac-fit-ap-resources',deviceId:ac.device_id,addressId:'99'})
    expect(wrapper.text()).toContain('原失败结果保持不变')
    expect(findButton('采集 AC/FIT-AP 资源')).toBeDefined()
    mocks.getNativeAcResourceCurrent.mockRejectedValueOnce(new Error('primary scope not approved'))
    await acAddressSelect.setValue('1')
    await flushPromises()
    expect(mocks.getNativeAcResourceCurrent).toHaveBeenLastCalledWith(
      expect.objectContaining({ ...scope, acId: ac.device_id, addressId: 1 }), expect.any(AbortSignal), undefined, undefined, '',
    )
    expect(wrapper.findAll('button').some(button => button.text() === '采集 AC/FIT-AP 资源')).toBe(true)
    expect(wrapper.find('[data-testid="native-ac-resource-snapshot"]').exists()).toBe(false)
    const continuation = 'c'.repeat(64) + ':1'
    mocks.getNativeAcResourceCurrent.mockResolvedValueOnce({
      ...refreshedResourceCurrent, total_count: 2, reported_states:{running:1,offline:0,other_known:0,unknown:1}, next_cursor: continuation,
    })
    await acAddressSelect.setValue('99')
    await flushPromises()
    expect(wrapper.get('[data-testid="native-ac-resource-current"]').text()).toContain('本页 1 / 2 条')
    expect(wrapper.get('[data-testid="native-ac-resource-current"]').text()).not.toContain('最近完整')
    mocks.getNativeAcResourceCurrent.mockResolvedValueOnce({
      ...refreshedResourceCurrent, total_count: 2, reported_states:{running:1,offline:0,other_known:0,unknown:1}, next_cursor: null,
      items: [{ ap_name: 'Page two' }],
    })
    await findButton('下一页资源').trigger('click')
    await flushPromises()
    expect(mocks.getNativeAcResourceCurrent).toHaveBeenLastCalledWith(
      expect.objectContaining({ ...scope, acId: ac.device_id, addressId: 99 }), expect.any(AbortSignal), continuation, undefined, '',
    )
    expect(wrapper.get('[data-testid="native-ac-resource-current"]').text()).toContain('第 2 页')
    expect(wrapper.get('[data-testid="native-ac-reported-states"]').text()).toContain('运行 1')
    expect(wrapper.get('[data-testid="native-ac-reported-states"]').text()).toContain('状态未知 1')
    expect(wrapper.get('[data-testid="native-ac-resource-snapshot"]').text()).toContain('Page two')
    const unknownRow=wrapper.get('[data-testid="native-ac-resource-snapshot"]').get('tbody tr')
    expect(unknownRow.findAll('td').slice(1).every(cell=>cell.text()==='—')).toBe(true)

    await findButton('详情').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('所属 AC：TEST AC')
    expect(wrapper.text()).toContain('备用 · 192.0.2.3')
    expect(wrapper.text()).toContain('在线状态：未知')
    await findButton('采集当前光衰').trigger('click')
    await flushPromises()
    expect(mocks.requestNativeCollection).toHaveBeenCalledWith({ operation: 'fit-ap', deviceId: ap.device_id, addressId: '2' })
    expect(mocks.getCollectionHistory).toHaveBeenLastCalledWith(expect.objectContaining({
      siteId: scope.siteId, launchId: scope.launchId, operation: 'FIT_AP_OPTICAL', deviceId: ap.device_id, addressId: '2',
    }), expect.objectContaining({ limit: 20 }))
    expect(mocks.getNativeOptical).toHaveBeenCalledWith(
      expect.objectContaining({ ...scope, fitApId: ap.device_id, addressId: 2 }),
      expect.objectContaining({ signal: expect.anything() }),
    )
    mocks.getNativeOptical.mockReset().mockResolvedValue({ ...wired, fit_ap_id: ap.device_id, address_id: 2, next_cursor: null, items: [observed] })
    // Read only the selected AP's existing trackside fact through its exact
    // keyset predecessor; same-name neighbors cannot become this AP.
    const association = {
      fit_ap_id: ap.device_id, ac_id: ac.device_id, switch_device_id: 99, switch_address_id: 100,
      planning_state: 'segment_recorded', association_state: 'reported_ip_match', ap_optical_state: 'observed',
      lldp_observed_at_ns: '1766400000000000000', ap_optical_observed_at_ns: '1766400000001000000',
      site: 'Same station', device_name: 'TEST SWITCH', switch_vendor: null,
      interface_name: 'GE1/0/23', link_status: null, ap_mac: 'aa:bb:cc:dd:ee:ff', ap_name: ap.name,
      switch_rx_power: null, switch_optical_status: null, ap_rx_power: 0, ap_optical_status: null,
      updated_at: '1766400000001000000',
    }
    const associationPage = { ...wired, items: [association], next_cursor: null, facts_status: 'available', verified_zero_switch_observations: 0 }
    mocks.getNativeSwitchAssociation.mockReset().mockResolvedValueOnce(associationPage)
    const associationButton = () => findButton('查看已保存交换机关联')
    await associationButton().trigger('click')
    await flushPromises()
    expect(mocks.getNativeSwitchAssociation).toHaveBeenLastCalledWith(scope, expect.objectContaining({ after: ac.device_id, signal: expect.anything() }))
    const associationPanel = () => wrapper.find('[data-testid="native-switch-association"]')
    expect(associationPanel().text()).toContain('TEST SWITCH · 端口：GE1/0/23')
    expect(associationPanel().text()).toContain('aa:bb:cc:dd:ee:ff')
    expect(associationPanel().text()).toContain('LLDP 观测时间')
    expect(associationPanel().text()).toContain('非在线状态')
    expect(associationPanel().text()).toContain('AP 已保存收光观测：0 dBm')
    expect(associationPanel().text()).toContain('业务汇总，未指定主备地址')

    const proofButton = () => findButton('核对该 AP 的 LLDP 邻居')
    const proofPanel = () => wrapper.find('[data-testid="native-neighbor-proof"]')
    const neighbor = { local_interface: 'GE1/0/23', neighbor_interface: 'GE1/0/2',
      neighbor_mac: 'aa:bb:cc:dd:ee:ff', neighbor_ip: '192.0.2.3', neighbor_sysname: 'TEST reported AP' }
    const mapped = { state: 'MAPPED', device_id: ap.device_id, address_id: 2, role: 'BACKUP' }
    const unmapped = { state: 'UNMAPPED', device_id: null, address_id: null, role: null }
    const digest = 'c'.repeat(64)
    const pageBase = { ...wired, device_id: 99, address_id: 100, status: 'observed',
      observed_at_ns: association.lldp_observed_at_ns, association_basis: 'CURRENT_STATIC_MANAGEMENT_ADDRESS' }
    const unrelated = Array.from({ length: 40 }, (_, index) => ({
      local_interface: 'GE1/0/' + (index + 40), neighbor_ip: '192.0.2.99',
      neighbor_sysname: 'Do not show unrelated neighbor ' + index,
    }))
    const first = { ...pageBase, items: unrelated, neighbor_associations: unrelated.map(() => unmapped), next_cursor: digest + ':40' }
    const second = { ...pageBase, items: [neighbor], neighbor_associations: [mapped], next_cursor: null }
    mocks.getNativeLldpPage.mockReset().mockResolvedValueOnce(first).mockResolvedValueOnce(second)
    mocks.getNativeSwitchAssociation.mockResolvedValueOnce(associationPage)
    await proofButton().trigger('click')
    await flushPromises()
    expect(mocks.getNativeLldpPage).toHaveBeenNthCalledWith(1, { ...scope, deviceId: '99', addressId: '100' },
      expect.objectContaining({ cursor: undefined, signal: expect.anything() }))
    expect(mocks.getNativeLldpPage).toHaveBeenNthCalledWith(2, { ...scope, deviceId: '99', addressId: '100' },
      expect.objectContaining({ cursor: digest + ':40' }))
    expect(mocks.getInventoryDetail).toHaveBeenLastCalledWith(scope.siteId, ap.device_id,
      expect.objectContaining({ afterAddressId: '1' }))
    expect(proofPanel().text()).toContain('已确认唯一登记邻居 · 备用')
    expect(proofPanel().text()).toContain('邻居报告 IP：192.0.2.3 · 邻居接口：GE1/0/2')
    expect(proofPanel().text()).toContain('TEST reported AP')
    expect(wrapper.text()).not.toContain('Do not show unrelated neighbor')

    // Observations changing across pages are never combined.
    mocks.getNativeLldpPage.mockResolvedValueOnce(first).mockResolvedValueOnce({ ...second, observed_at_ns: '1766400000001000000' })
    await proofButton().trigger('click')
    await flushPromises()
    expect(proofPanel().exists()).toBe(false)
    expect(wrapper.text()).toContain('当前 LLDP 快照或登记关联已变化')

    // More than one exact matching neighbor is ambiguous; no preferred row.
    mocks.getNativeLldpPage.mockResolvedValueOnce({ ...second, items: [neighbor, neighbor], neighbor_associations: [mapped, mapped] })
    await proofButton().trigger('click')
    await flushPromises()
    expect(proofPanel().exists()).toBe(false)
    expect(wrapper.text()).toContain('邻居记录不唯一')

    // A complete read with no unique match cannot establish no neighbor.
    mocks.getNativeLldpPage.mockResolvedValueOnce({ ...second, items: [neighbor], neighbor_associations: [unmapped] })
    await proofButton().trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('未确认唯一对应当前登记 AP 地址的邻居')
    expect(proofPanel().exists()).toBe(false)

    // Reaching the explicit bounded page cap also cannot establish absence.
    mocks.getNativeLldpPage.mockImplementation(async (_scope, options) => {
      const start = options.cursor ? Number(String(options.cursor).split(':')[1]) : 0
      return { ...first, next_cursor: digest + ':' + String(start + 40) }
    })
    const beforeLimitCalls = mocks.getNativeLldpPage.mock.calls.length
    await proofButton().trigger('click')
    await flushPromises()
    expect(mocks.getNativeLldpPage.mock.calls.length - beforeLimitCalls).toBe(25)
    expect(wrapper.text()).toContain('快照核对上限（1000 条），剩余未覆盖')
    expect(proofPanel().exists()).toBe(false)

    // Explicit cancellation keeps the saved association but no inferred proof.
    let resolveProof!: (response: unknown) => void
    mocks.getNativeLldpPage.mockImplementationOnce(() => new Promise(resolve => { resolveProof = resolve }))
    await proofButton().trigger('click')
    await flushPromises()
    const proofSignal = mocks.getNativeLldpPage.mock.lastCall?.[1].signal as AbortSignal
    await findButton('取消 LLDP 核对').trigger('click')
    await flushPromises()
    expect(proofSignal.aborted).toBe(true)
    resolveProof(second)
    await flushPromises()
    expect(wrapper.text()).toContain('读取已取消；剩余快照未核对')
    expect(associationPanel().text()).toContain('TEST SWITCH')
    expect(proofPanel().exists()).toBe(false)

    // A same-name row for a different AP is not a match.
    mocks.getNativeSwitchAssociation.mockResolvedValueOnce({ ...associationPage, items: [{ ...association, fit_ap_id: nextAp.device_id }] })
    await associationButton().trigger('click')
    await flushPromises()
    expect(associationPanel().exists()).toBe(false)
    expect(wrapper.text()).toContain('暂无可核对的轨旁关联记录')
    // Same AP integer, but from a changed AC relationship, is also rejected.
    mocks.getNativeSwitchAssociation.mockResolvedValueOnce({ ...associationPage, items: [{ ...association, ac_id: 8 }] })
    await associationButton().trigger('click')
    await flushPromises()
    expect(associationPanel().exists()).toBe(false)
    expect(wrapper.text()).toContain('已保存交换机关联无法核对')

    const unproven = { ...association, switch_device_id: null, switch_address_id: null, device_name: null,
      interface_name: null, lldp_observed_at_ns: null, ap_mac: null,
      ap_optical_state: 'not_observed', ap_rx_power: null, ap_optical_observed_at_ns: null, updated_at: null }
    for (const [state, text] of [
      ['ambiguous', '关联存在歧义'], ['not_observed', '尚无已验证的当前 LLDP 关联'], ['unavailable', 'LLDP 事实不可用'],
    ]) {
      mocks.getNativeSwitchAssociation.mockResolvedValueOnce({
        ...associationPage, items: [{ ...unproven, association_state: state,
          ap_optical_state: state === 'unavailable' ? 'unavailable' : 'not_observed' }],
        facts_status: state === 'unavailable' ? 'unavailable' : 'available',
        verified_zero_switch_observations: state === 'unavailable' ? null : 0,
      })
      await associationButton().trigger('click')
      await flushPromises()
      expect(associationPanel().text()).toContain(text)
      expect(associationPanel().text()).not.toContain('TEST SWITCH')
    }
    // Wrong launch can never be presented as the selected AP.
    mocks.getNativeSwitchAssociation.mockResolvedValueOnce({ ...associationPage, launch_id: 'e'.repeat(32) })
    await associationButton().trigger('click')
    await flushPromises()
    expect(associationPanel().exists()).toBe(false)
    expect(wrapper.text()).not.toContain('TEST SWITCH')
    let resolveAssociation!: (response: unknown) => void
    mocks.getNativeSwitchAssociation.mockImplementationOnce(() => new Promise(resolve => { resolveAssociation = resolve }))
    await associationButton().trigger('click')
    await flushPromises()
    const associationSignal = mocks.getNativeSwitchAssociation.mock.lastCall?.[1].signal as AbortSignal
    expect(wrapper.text()).toContain('筛选关联记录总数')
    expect(wrapper.text()).toContain('Same station · 车站 / Line A')
    expect(wrapper.text()).toContain('Same station · 车站 / Line B')
    expect(mocks.getNativeOptical).not.toHaveBeenCalled()
    const opticalButtons = wrapper.findAll('button').filter(button => button.text() === '查看已保存光衰')
    expect(opticalButtons).toHaveLength(2)
    await opticalButtons[1].trigger('click')
    await flushPromises()
    expect(mocks.getNativeOptical).toHaveBeenCalledWith({ ...scope, fitApId: ap.device_id, addressId: 2 }, expect.objectContaining({ signal: expect.anything() }))
    expect(wrapper.text()).toContain('当前 AP 光衰 · 192.0.2.3')
    expect(wrapper.text()).toContain('统一采集历史')
    const opticalTable = wrapper.findAllComponents(dataTableStub).find(table => table.props('tableId') === 'ac-fit-ap-native-optical')!
    expect(opticalTable.props('data')).toEqual([observed])
    const opticalColumns = opticalTable.props('columns') as { key: string; displayValue?: (row: typeof observed) => unknown }[]
    expect(opticalColumns.find(column => column.key === 'rx_dbm')?.displayValue?.(observed)).toBe('0')
    expect(opticalColumns.find(column => column.key === 'tx_dbm')?.displayValue?.(observed)).toBe('未知')
    expect(wrapper.text()).not.toContain(ap.device_id)
    await findButton('下一页 AP').trigger('click')
    await flushPromises()
    expect(associationSignal.aborted).toBe(true)
    resolveAssociation(associationPage)
    await flushPromises()
    expect(wrapper.text()).not.toContain('TEST SWITCH')
    expect(associationPanel().exists()).toBe(false)
    expect(mocks.getInventoryDetail).toHaveBeenLastCalledWith(scope.siteId, ac.device_id, expect.objectContaining({ afterFitApId: ap.device_id }))
    expect(wrapper.text()).toContain('TEST AP next')
    await findButton('复制本页 FIT-AP 资源').trigger('click')
    await flushPromises()
    expect(mocks.nativeClipboard).toHaveBeenCalledWith(expect.stringContaining("TEST AC\t'=TEST AP next\t未登记\t192.0.2.5\t未归属组织"))
    expect(wrapper.text()).not.toContain('当前 AP 光衰')
    const orgSelect = wrapper.find('select[data-native-select="全部组织（非 AC 配置分组）"]')
    await orgSelect.setValue('4')
    await flushPromises()
    await findButton('应用筛选').trigger('click')
    await flushPromises()
    expect(mocks.getInventoryDetail).toHaveBeenLastCalledWith(scope.siteId, ac.device_id, expect.objectContaining({ fitApOrganization: '4', afterFitApId: undefined }))
    expect(wrapper.find('[data-table-id="ac-fit-ap-resources"]').attributes('data-row-count')).toBe('0')
    await findButton('复制本页 FIT-AP 资源').trigger('click')
    await flushPromises()
    expect(mocks.nativeClipboard).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).not.toContain('TEST AP next')
    let returnOldPage!: (response: unknown) => void
    mocks.listInventory.mockImplementationOnce(() => new Promise(resolve => { returnOldPage = resolve }))
    await findButton('刷新已有数据').trigger('click')
    await flushPromises()
    const oldSignal = mocks.listInventory.mock.calls.at(-1)?.[2].signal as AbortSignal
    markSiteContextSwitching()
    await flushPromises()
    expect(oldSignal.aborted).toBe(true)
    expect(wrapper.text()).toContain('当前局点尚未就绪')
    expect(wrapper.text()).not.toContain('TEST AP next')
    const secondScope = { siteId: '9007199254741000', launchId: 'b'.repeat(32) }
    const secondAc = { ...ac, name: 'Different site AC' }
    mocks.nativeBinding = secondScope
    mocks.listInventory.mockResolvedValueOnce({ site_id: secondScope.siteId, launch_id: secondScope.launchId, items: [secondAc], has_more: false, next_cursor: null })
    setActiveSiteContext({ site_id: secondScope.siteId, revision: secondScope.launchId, display_name: 'Second TEST' })
    await flushPromises()
    returnOldPage({ ...wired, items: [ac], has_more: false, next_cursor: null })
    await flushPromises()
    expect(wrapper.text()).toContain('Different site AC')
    expect(wrapper.text()).not.toContain('TEST AC')
    expect(mocks.store?.startPolling).not.toHaveBeenCalled()
  } finally {
    wrapper.unmount()
    setSiteContextMode('legacy')
    clearSiteContext()
    mocks.nativeBinding = undefined
  }
})

it('submits multiple AC resource targets once and stops the owned batch through status API', async () => {
  const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
  const wired = { site_id: scope.siteId, launch_id: scope.launchId }
  const ac1 = { device_id: '9007199254740994', name: 'AC-1', kind: 'ac', org_id: null, retired: false, primary_address: '192.0.2.1', backup_address: null } as const
  const ac2 = { device_id: '9007199254740995', name: 'AC-2', kind: 'ac', org_id: null, retired: false, primary_address: '192.0.2.2', backup_address: '192.0.2.9' } as const
  const detail = (ac: typeof ac1 | typeof ac2) => ({ ...wired, device: ac, controller_id: null, controller_name: null,
    addresses: { items: ac.device_id === ac1.device_id
      ? [{ address_id: '11', role: 'PRIMARY', address: ac.primary_address }]
      : [{ address_id: '12', role: 'PRIMARY', address: ac.primary_address }, { address_id: '99', role: 'BACKUP', address: ac.backup_address! }], has_more: false, next_cursor: null },
    ports: { items: [], has_more: false, next_cursor: null }, fit_aps: { items: [], has_more: false, next_cursor: null },
    fit_ap_summary: { total: 0, retired: 0, unassigned: 0, segment_unrecorded: 0 } })
  const idle = { ...wired, batch_id: null, status: 'idle', items: [] }
  const running = { ...wired, batch_id: 'b'.repeat(32), status: 'running', items: [
    { ac_id: ac1.device_id, address_id: '11', role: 'PRIMARY', address: ac1.primary_address, name: ac1.name, state: 'observed', reason: null, task_id: '51', session_id: '61', fact_count: 4, raw_receipt_sha256: 'c'.repeat(64) },
    { ac_id: ac2.device_id, address_id: '12', role: 'PRIMARY', address: ac2.primary_address, name: ac2.name, state: 'readback_unconfirmed', reason: 'capture_or_verified_readback_failed', task_id: '52', session_id: '62', fact_count: null, raw_receipt_sha256: null },
  ] }
  const cancelled = { ...running, status: 'cancelled', items: [
    running.items[0]!, { ...running.items[1]!, state: 'cancelled' as const },
  ] }
  mocks.nativeBinding = scope
  mocks.acResourceBatchSupported = true
  mocks.runtimeCollectionOperations = ['ac-fit-ap-resources']
  mocks.listInventory.mockReset().mockResolvedValue({ ...wired, items: [ac1, ac2], next_cursor: null, has_more: false })
  mocks.listNativeOrgs.mockReset().mockResolvedValue({ ...wired, items: [], next_cursor: null, has_more: false })
  mocks.getInventoryDetail.mockReset().mockImplementation(async (_site: string, id: string) => id === ac1.device_id ? detail(ac1) : detail(ac2))
  mocks.getAcResourceBatch.mockReset().mockResolvedValueOnce(idle).mockResolvedValueOnce(running).mockResolvedValue(cancelled)
  mocks.startAcResourceBatch.mockReset().mockResolvedValue({ status: 'accepted', batchId: 'b'.repeat(32) })
  mocks.stopAcResourceBatch.mockReset().mockResolvedValue(cancelled)
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId, display_name: '批量局点' })
  const wrapper = mountView()
  try {
    await flushPromises()
    const selectors = wrapper.findAll('input[type="checkbox"]')
    expect(selectors).toHaveLength(2)
    await wrapper.findAll('.ac-controller-entry')[0]!.trigger('click')
    await flushPromises()
    const currentReadsBeforeBatch = mocks.getNativeAcResourceCurrent.mock.calls.length
    await selectors[0]!.setValue(true)
    await selectors[1]!.setValue(true)
    await flushPromises()
    expect(wrapper.text()).toContain('已选 2 个 AC')
    expect((wrapper.get(`[data-testid="native-ac-batch-address-${ac2.device_id}"]`).element as HTMLSelectElement).value).toBe('12')
    await wrapper.get(`[data-testid="native-ac-batch-address-${ac2.device_id}"]`).setValue('99')
    const nativeRequestCallsBeforeBatch = mocks.requestNativeCollection.mock.calls.length
    await wrapper.get('[data-testid="native-ac-resource-batch-start"]').trigger('click')
    await flushPromises()
    expect(mocks.startAcResourceBatch).toHaveBeenCalledExactlyOnceWith([
      { ac_id: ac1.device_id, address_id: '11', role: 'PRIMARY', address: ac1.primary_address },
      { ac_id: ac2.device_id, address_id: '99', role: 'BACKUP', address: ac2.backup_address },
    ])
    expect(mocks.requestNativeCollection).toHaveBeenCalledTimes(nativeRequestCallsBeforeBatch)
    expect(wrapper.get('[data-testid="native-ac-resource-batch-results"]').text()).toContain('AC-1')
    expect(wrapper.get('[data-testid="native-ac-resource-batch-results"]').text()).toContain('51')
    expect(wrapper.get('[data-testid="native-ac-resource-batch-results"]').text()).toContain('61')
    expect(wrapper.get('[data-testid="native-ac-resource-batch-results"]').text()).toContain('c'.repeat(64))
    await wrapper.findAll('[data-testid="native-ac-resource-batch-history"]')[0]!.trigger('click')
    const batchHistory = wrapper.findAllComponents(V2CollectionHistoryPanel).find(panel =>
      panel.props('operation') === 'AC_FIT_AP_RESOURCES' && String(panel.props('deviceId')) === ac1.device_id,
    )
    expect(batchHistory?.props()).toMatchObject({
      siteId: scope.siteId, launchId: scope.launchId, operation: 'AC_FIT_AP_RESOURCES',
      deviceId: ac1.device_id, addressId: '11', addressRole: 'PRIMARY',
    })
    await wrapper.findAll('[data-testid="native-ac-resource-batch-history"]')[1]!.trigger('click')
    const unconfirmedHistory = wrapper.findAllComponents(V2CollectionHistoryPanel).find(panel =>
      String(panel.props('deviceId')) === ac2.device_id,
    )
    expect(unconfirmedHistory?.props()).toMatchObject({ deviceId: ac2.device_id, addressId: '12', addressRole: 'PRIMARY' })
    await wrapper.get('[data-testid="native-ac-resource-batch-stop"]').trigger('click')
    await flushPromises()
    expect(mocks.stopAcResourceBatch).toHaveBeenCalledExactlyOnceWith(scope, 'b'.repeat(32), expect.any(AbortSignal))
    const stoppedResults = wrapper.get('[data-testid="native-ac-resource-batch-results"]').text()
    expect(stoppedResults).toContain('已取消')
    expect(stoppedResults).toContain('51')
    expect(stoppedResults).toContain('61')
    expect(stoppedResults).toContain('4')
    expect(stoppedResults).toContain('c'.repeat(64))
    const selectedHistory = wrapper.findAllComponents(V2CollectionHistoryPanel).find(panel =>
      panel.props('operation') === 'AC_FIT_AP_RESOURCES',
    )
    expect(selectedHistory?.props()).toMatchObject({ deviceId: ac2.device_id, addressId: '12', addressRole: 'PRIMARY' })
    expect(mocks.getNativeAcResourceCurrent.mock.calls.length).toBeGreaterThan(currentReadsBeforeBatch)
  } finally {
    wrapper.unmount()
    setSiteContextMode('legacy')
    clearSiteContext()
    mocks.nativeBinding = undefined
  }
})

it('allows explicit evidence retry after a terminal partial batch without starting collection', async () => {
  const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
  const wired = { site_id: scope.siteId, launch_id: scope.launchId }
  const batchId = 'b'.repeat(32)
  const item = { ac_id: '9007199254740994', address_id: '11', role: 'PRIMARY', address: '192.0.2.1',
    name: 'AC', state: 'readback_unconfirmed', reason: 'observed_readback_retry_pending',
    task_id: '51', session_id: '61', fact_count: null, raw_receipt_sha256: null }
  const partial = { ...wired, batch_id: batchId, status: 'partial', items: [item] }
  const recovered = { ...partial, items: [{ ...item, state: 'observed', reason: null, fact_count: 1, raw_receipt_sha256: 'c'.repeat(64) }] }
  mocks.nativeBinding = scope
  mocks.acResourceBatchSupported = true
  mocks.runtimeCollectionOperations = ['ac-fit-ap-resources']
  mocks.listInventory.mockReset().mockResolvedValue({ ...wired, items: [], next_cursor: null, has_more: false })
  mocks.listNativeOrgs.mockReset().mockResolvedValue({ ...wired, items: [], next_cursor: null, has_more: false })
  mocks.getAcResourceBatch.mockReset().mockResolvedValueOnce(partial).mockResolvedValue(recovered)
  mocks.startAcResourceBatch.mockReset()
  mocks.stopAcResourceBatch.mockReset().mockResolvedValue(recovered)
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId, display_name: '补核局点' })
  const wrapper = mountView()
  try {
    await flushPromises()
    expect(wrapper.find('[data-testid="native-ac-resource-batch-stop"]').exists()).toBe(false)
    await wrapper.get('[data-testid="native-ac-resource-batch-retry-evidence"]').trigger('click')
    await flushPromises()
    expect(mocks.stopAcResourceBatch).toHaveBeenCalledExactlyOnceWith(scope, batchId, expect.any(AbortSignal))
    expect(mocks.startAcResourceBatch).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="native-ac-resource-batch-retry-evidence"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="native-ac-resource-batch-results"]').text()).toContain('c'.repeat(64))
  } finally {
    wrapper.unmount()
    setSiteContextMode('legacy')
    clearSiteContext()
    mocks.nativeBinding = undefined
  }
})

it.each(['finite', 'persisted'] as const)('reads Current and %s History in AC batch and controller detail', async history => {
  const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
  const wired = { site_id: scope.siteId, launch_id: scope.launchId }
  const ac1 = { device_id: '9007199254740994', name: 'AC-1', kind: 'ac', org_id: null, retired: false, primary_address: '192.0.2.1', backup_address: '192.0.2.9' }
  const ac2 = { ...ac1, device_id: '9007199254740995', name: 'AC-2', primary_address: '192.0.2.2' }
  const detail = (ac: typeof ac1, addressId: string) => ({ ...wired, device: ac,
    addresses: { items: [
      { address_id: addressId, role: 'PRIMARY' as const, address: ac.primary_address },
      { address_id: '99', role: 'BACKUP' as const, address: ac.backup_address },
    ], has_more: false, next_cursor: null },
    ports: { items: [], has_more: false, next_cursor: null }, fit_aps: { items: [], has_more: false, next_cursor: null },
    fit_ap_summary: { total: 0, retired: 0, unassigned: 0, segment_unrecorded: 0 } })
  const idle = { ...wired, batch_id: null, status: 'idle' as const, items: [] }
  const terminal = { ...wired, batch_id: 'b'.repeat(32), status: 'partial' as const, items: [
    { ac_id: ac1.device_id, address_id: '11', role: 'PRIMARY' as const, address: ac1.primary_address, name: ac1.name, state: 'observed' as const, reason: null, task_id: '51', session_id: '61', fact_count: 4, raw_receipt_sha256: 'c'.repeat(64) },
    { ac_id: ac2.device_id, address_id: '12', role: 'PRIMARY' as const, address: ac2.primary_address, name: ac2.name, state: 'failed' as const, reason: 'timeout', task_id: null, session_id: null, fact_count: null, raw_receipt_sha256: null },
  ] }
  mocks.nativeBinding = scope
  mocks.acResourceBatchSupported = true
  mocks.runtimeCollectionOperations = ['ac-fit-ap-resources']
  mocks.listInventory.mockReset().mockResolvedValue({ ...wired, items: [ac1, ac2], next_cursor: null, has_more: false })
  mocks.listNativeOrgs.mockReset().mockResolvedValue({ ...wired, items: [], next_cursor: null, has_more: false })
  mocks.getInventoryDetail.mockReset().mockImplementation(async (_site: string, id: string) => id === ac1.device_id ? detail(ac1, '11') : detail(ac2, '12'))
  mocks.getAcResourceBatch.mockReset().mockResolvedValueOnce(idle).mockResolvedValueOnce(terminal)
  mocks.startAcResourceBatch.mockReset().mockResolvedValue({ status: 'accepted', batchId: 'b'.repeat(32) })
  const persisted = history === 'persisted'
  let resolveReady!: (ready: ReturnType<typeof readyForAcHistory>) => void
  if (persisted) mocks.getIntegerRuntimeReady.mockImplementationOnce(() => new Promise(resolve => { resolveReady = resolve }))
  mocks.getCollectionHistory.mockClear()
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId, display_name: '批量局点' })
  const wrapper = mountView()
  try {
    await flushPromises()
    await wrapper.findAll('.ac-controller-entry')[0]!.trigger('click')
    await flushPromises()
    const before = mocks.getNativeAcResourceCurrent.mock.calls.length
    await wrapper.findAll('input[type="checkbox"]')[0]!.setValue(true)
    await wrapper.findAll('input[type="checkbox"]')[1]!.setValue(true)
    await flushPromises()
    await wrapper.get('[data-testid="native-ac-resource-batch-start"]').trigger('click')
    await flushPromises()
    expect(mocks.getNativeAcResourceCurrent.mock.calls.length).toBeGreaterThan(before)
    if (persisted) {
      expect(mocks.getCollectionHistory).not.toHaveBeenCalled()
      expect(mocks.readPersistedTaskHistory).not.toHaveBeenCalled()
      resolveReady(readyForAcHistory(scope, true))
      await flushPromises()
      expect(mocks.readPersistedTaskHistory).toHaveBeenCalledWith(scope, expect.objectContaining({
        operation: 'AC_FIT_AP_RESOURCES', target: { deviceId: ac1.device_id, addressId: '11', role: 'PRIMARY' }, cursor: null,
      }))
    } else {
      expect(mocks.getCollectionHistory).toHaveBeenCalledWith({
        ...scope, operation: 'AC_FIT_AP_RESOURCES', deviceId: ac1.device_id, addressId: '11', role: 'PRIMARY',
      }, expect.objectContaining({ limit: 20 }))
    }
    const batchPanel = wrapper.findAllComponents(V2CollectionHistoryPanel).find(panel =>
      String(panel.props('deviceId')) === ac1.device_id && panel.props('operation') === 'AC_FIT_AP_RESOURCES',
    )
    expect(batchPanel?.props()).toMatchObject({ deviceId: ac1.device_id, addressId: '11', autoLoad: true, persistedAcResources: persisted })
    await wrapper.findAll('button').find(button => button.text() === 'AC 详情')!.trigger('click')
    await wrapper.get('select[data-native-select="选择 AC 资源管理地址"]').setValue('99')
    await flushPromises()
    const detailPanel = wrapper.findAllComponents(V2CollectionHistoryPanel).find(panel =>
      panel.props('operation') === 'AC_FIT_AP_RESOURCES' && panel.props('addressId') === '99',
    )
    expect(detailPanel?.props()).toMatchObject({ deviceId: ac1.device_id, addressRole: 'BACKUP', persistedAcResources: persisted })
    await detailPanel!.get('button').trigger('click')
    await flushPromises()
    if (persisted) {
      expect(mocks.readPersistedTaskHistory).toHaveBeenLastCalledWith(scope, expect.objectContaining({
        operation: 'AC_FIT_AP_RESOURCES', target: { deviceId: ac1.device_id, addressId: '99', role: 'BACKUP' }, cursor: null,
      }))
      expect(mocks.getCollectionHistory).not.toHaveBeenCalled()
    } else {
      expect(mocks.getCollectionHistory).toHaveBeenLastCalledWith({
        ...scope, operation: 'AC_FIT_AP_RESOURCES', deviceId: ac1.device_id, addressId: '99', role: 'BACKUP',
      }, expect.objectContaining({ limit: 20 }))
      expect(mocks.readPersistedTaskHistory).not.toHaveBeenCalled()
    }
  } finally {
    wrapper.unmount()
    setSiteContextMode('legacy')
    clearSiteContext()
    mocks.nativeBinding = undefined
  }
})


it.each(['partial', 'cancelled'] as const)('binds %s AC batch evidence to the exact target and receipt', async batchStatus => {
  const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
  const wired = { site_id: scope.siteId, launch_id: scope.launchId }
  const first = { ac_id: '9007199254740994', address_id: '9007199254740995', role: 'BACKUP', address: '192.0.2.9', name: 'AC backup',
    state: 'observed', reason: null, task_id: '9007199254740996', session_id: '9007199254740997', fact_count: 4, raw_receipt_sha256: 'c'.repeat(64) }
  const second = { ac_id: '2', address_id: '12', role: 'PRIMARY', address: '192.0.2.2', name: 'AC failed',
    state: 'failed', reason: 'capture_or_verified_readback_failed', task_id: '52', session_id: '62', fact_count: null, raw_receipt_sha256: null }
  const third = { ...second, ac_id: '3', address_id: '13', address: '192.0.2.3', name: 'AC cancelled',
    state: 'cancelled', reason: 'individual_task_stopped', task_id: '53', session_id: '63' }
  const fourth = { ...second, ac_id: '4', address_id: '14', address: '192.0.2.4', name: 'AC raw only',
    state: 'raw_only', reason: null, task_id: '54', session_id: '64', raw_receipt_sha256: 'd'.repeat(64) }
  const fifth = { ...second, ac_id: '5', address_id: '15', address: '192.0.2.5', name: 'AC queued',
    state: 'not_submitted', reason: 'stopped_before_admission', task_id: null, session_id: null }
  const task = (item: { task_id: string; session_id: string; fact_count: number | null }, state: string, outcome: string) => ({ ...wired,
    task_id: item.task_id, session_id: item.session_id, operation: 'AC_FIT_AP_RESOURCES',
    state, outcome, fact_count: item.fact_count, completed_at_ns: '55' })
  const bytes = (outputs: Record<string, string>) => new TextEncoder().encode(JSON.stringify(outputs))
  let returnOldRaw!: (value: Uint8Array) => void
  const view = '[data-testid="native-ac-batch-evidence"]'
  const output = '[data-testid="native-ac-batch-evidence-output"]'
  mocks.nativeBinding = scope
  mocks.acResourceBatchSupported = true
  mocks.runtimeCollectionOperations = ['ac-fit-ap-resources']
  mocks.listInventory.mockResolvedValue({ ...wired, items: [], next_cursor: null, has_more: false })
  mocks.listNativeOrgs.mockResolvedValue({ ...wired, items: [], next_cursor: null, has_more: false })
  mocks.getAcResourceBatch.mockResolvedValue({ ...wired, batch_id: 'b'.repeat(32), status: batchStatus, items: [first, second, third, fourth, fifth] })
  mocks.getCollectionTaskStatus.mockReset().mockImplementation(async (_scope, id) => {
    if (id === first.task_id) return task(first, 'COMPLETED', 'OBSERVED')
    if (id === second.task_id) return task(second, 'FAILED', 'FAILED')
    if (id === fourth.task_id) return task(fourth, 'RAW_ONLY', 'RAW_ONLY')
    throw new Error('HTTP 403')
  })
  mocks.getCollectionHistory.mockReset().mockImplementation(async (historyScope) => {
    const item = [first, fourth].find(target => target.ac_id === historyScope.deviceId && target.address_id === historyScope.addressId
      && target.session_id === historyScope.collectionId && target.task_id === historyScope.taskId && target.role === historyScope.role)
    if (!item) return { items: [], next_cursor: null }
    return {
      site_id: scope.siteId, launch_id: scope.launchId, operation: 'AC_FIT_AP_RESOURCES',
      device_id: item.ac_id, address_id: item.address_id, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX',
      items: [{ task_id: item.task_id, session_id: item.session_id, site_id: scope.siteId, operation: 'AC_FIT_AP_RESOURCES',
        source_id: '2', generation_id: '3', device_id: item.ac_id, address_id: item.address_id, role: item.role,
        observed_at_ns: '55', outcome: item.state === 'observed' ? 'OBSERVED' : 'RAW_ONLY', fact_count: item.fact_count,
        raw_receipt_sha256: item.raw_receipt_sha256, raw_file_id: 'e'.repeat(32), receipt_file_id: 'f'.repeat(32),
        raw_locator: 'ac_fit_ap_resources/session/1.raw' }],
    }
  })
  mocks.getCollectionHistoryRaw.mockClear()
  mocks.getCollectionHistoryRawEvidence.mockReset().mockResolvedValueOnce(bytes({
    'display wlan ap all': 'Backup actual output\n<raw text>',
    'display wlan ap all address': 'Backup address output',
    'display wlan ap all radio': 'Backup radio output',
  })).mockImplementationOnce(() => new Promise<Uint8Array>(resolve => { returnOldRaw = resolve }))
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId, display_name: '批量局点' })
  const wrapper = mountView()
  try {
    await flushPromises()
    const rows = wrapper.findAll('[data-testid="native-ac-resource-batch-evidence"]')
    expect(rows).toHaveLength(5)
    const historyReads = mocks.getCollectionHistory.mock.calls.length
    await rows[0]!.trigger('click')
    await flushPromises()
    expect(wrapper.get(view).text()).toContain('192.0.2.9 · 备用管理地址')
    expect(mocks.getCollectionHistory).toHaveBeenCalledWith(expect.objectContaining({
      operation: 'AC_FIT_AP_RESOURCES', deviceId: first.ac_id, addressId: first.address_id,
      collectionId: first.session_id, taskId: first.task_id, role: first.role,
    }), expect.anything())
    expect(wrapper.get(output).text()).toContain('Backup actual output\n<raw text>')
    await wrapper.get('[data-testid="native-ac-batch-evidence-command"]').setValue('display wlan ap all address')
    expect(wrapper.get(output).text()).toBe('Backup address output')
    expect(mocks.getCollectionTaskStatus).toHaveBeenCalledWith(scope, first.task_id, expect.any(AbortSignal))
    expect(mocks.getCollectionHistoryRawEvidence).toHaveBeenCalledWith(scope, first.task_id, first.raw_receipt_sha256, expect.any(AbortSignal))

    await rows[3]!.trigger('click')
    await flushPromises()
    expect(wrapper.find(output).exists()).toBe(false)
    expect(mocks.getCollectionHistoryRawEvidence).toHaveBeenLastCalledWith(scope, fourth.task_id, fourth.raw_receipt_sha256, expect.any(AbortSignal))
    const obsoleteSignal = mocks.getCollectionHistoryRawEvidence.mock.calls.at(-1)?.[3] as AbortSignal
    await rows[1]!.trigger('click')
    await flushPromises()
    expect(obsoleteSignal.aborted).toBe(true)
    returnOldRaw(bytes({ 'display wlan ap all': 'Obsolete command output' }))
    await flushPromises()
    expect(wrapper.get(view).text()).toContain('192.0.2.2')
    expect(wrapper.get(view).text()).toContain('采集或证据回读失败')
    expect(wrapper.get(view).text()).toContain('FAILED')
    expect(wrapper.get(view).text()).toContain('没有可核证的原始回显')
    expect(wrapper.find(output).exists()).toBe(false)
    await rows[2]!.trigger('click')
    await flushPromises()
    expect(wrapper.get(view).text()).toContain('本次任务已停止')
    expect(wrapper.get(view).text()).toContain('任务状态无法回读')
    expect(wrapper.find(output).exists()).toBe(false)
    await rows[4]!.trigger('click')
    await flushPromises()
    expect(wrapper.get(view).text()).toContain('准入前已停止')
    expect(mocks.getCollectionTaskStatus).toHaveBeenCalledTimes(4)

    mocks.getCollectionTaskStatus.mockResolvedValueOnce({ ...task(first, 'COMPLETED', 'OBSERVED'), session_id: '999' })
    await rows[0]!.trigger('click')
    await flushPromises()
    expect(wrapper.get(view).text()).toContain('与本次批次记录不一致')
    expect(mocks.getCollectionHistoryRawEvidence).toHaveBeenCalledTimes(2)
    expect(mocks.getCollectionHistory).toHaveBeenCalledTimes(historyReads + 2)
    expect(mocks.getCollectionHistoryRaw).not.toHaveBeenCalled()

    const rawOnly = '部分采集回显'.repeat(1400)
    mocks.getCollectionHistoryRawEvidence.mockResolvedValueOnce(bytes({ 'display wlan ap all': rawOnly }))
    await rows[3]!.trigger('click')
    await flushPromises()
    expect(wrapper.get(view).text()).toContain('RAW_ONLY')
    expect(wrapper.get(view).text()).toContain('前 8192 个字符')
    expect(wrapper.get(output).text()).toBe(rawOnly.slice(0, 8192))

    mocks.getCollectionHistoryRawEvidence.mockImplementationOnce(() => new Promise<Uint8Array>(resolve => { returnOldRaw = resolve }))
    await rows[0]!.trigger('click')
    await flushPromises()
    const siteSignal = mocks.getCollectionHistoryRawEvidence.mock.calls.at(-1)?.[3] as AbortSignal
    markSiteContextSwitching()
    await flushPromises()
    expect(siteSignal.aborted).toBe(true)
    returnOldRaw(bytes({ 'display wlan ap all': 'Old site output' }))
    await flushPromises()
    expect(wrapper.find(view).exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Old site output')
  } finally {
    wrapper.unmount()
    setSiteContextMode('legacy')
    clearSiteContext()
    mocks.nativeBinding = undefined
  }
})

it.each(['accepted', 'unconfirmed with ID', 'unconfirmed without ID', 'rejected'] as const)('retries the batch readback after %s start and a failed status read', async startStatus => {
  const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
  const wired = { site_id: scope.siteId, launch_id: scope.launchId }
  const ac1 = { device_id: '9007199254740994', name: 'AC-1', kind: 'ac', org_id: null, retired: false, primary_address: '192.0.2.1', backup_address: null }
  const ac2 = { device_id: '9007199254740995', name: 'AC-2', kind: 'ac', org_id: null, retired: false, primary_address: '192.0.2.2', backup_address: null }
  const detail = (ac: typeof ac1, addressId: string) => ({ ...wired, device: ac, controller_id: null, controller_name: null,
    addresses: { items: [{ address_id: addressId, role: 'PRIMARY' as const, address: ac.primary_address }], has_more: false, next_cursor: null },
    ports: { items: [], has_more: false, next_cursor: null }, fit_aps: { items: [], has_more: false, next_cursor: null } })
  const batchId = 'b'.repeat(32)
  const expectedBatchId = startStatus === 'accepted' || startStatus === 'unconfirmed with ID' ? batchId : undefined
  const previous = { ...wired, batch_id: 'd'.repeat(32), status: 'completed' as const, items: [] }
  const running = { ...wired, batch_id: batchId, status: 'running' as const, items: [
    { ac_id: ac1.device_id, address_id: '11', role: 'PRIMARY' as const, address: ac1.primary_address, name: ac1.name, state: 'observed' as const, reason: null, task_id: '51', session_id: '61', fact_count: 1, raw_receipt_sha256: 'c'.repeat(64) },
    { ac_id: ac2.device_id, address_id: '12', role: 'PRIMARY' as const, address: ac2.primary_address, name: ac2.name, state: 'raw_only' as const, reason: null, task_id: '52', session_id: '62', fact_count: null, raw_receipt_sha256: 'd'.repeat(64) },
  ] }
  const cancelled = { ...running, status: 'cancelled' as const, items: running.items.map(item => ({ ...item, state: 'cancelled' as const })) }
  mocks.nativeBinding = scope
  mocks.acResourceBatchSupported = true
  mocks.runtimeCollectionOperations = ['ac-fit-ap-resources']
  mocks.listInventory.mockReset().mockResolvedValue({ ...wired, items: [ac1, ac2], next_cursor: null, has_more: false })
  mocks.listNativeOrgs.mockReset().mockResolvedValue({ ...wired, items: [], next_cursor: null, has_more: false })
  mocks.getInventoryDetail.mockReset().mockImplementation(async (_site: string, id: string) => id === ac1.device_id ? detail(ac1, '11') : detail(ac2, '12'))
  mocks.getAcResourceBatch.mockReset().mockResolvedValueOnce(previous).mockRejectedValueOnce(new Error('批次状态暂不可读'))
    .mockResolvedValueOnce(running).mockResolvedValueOnce(cancelled)
  mocks.startAcResourceBatch.mockReset()
  if (startStatus === 'rejected') mocks.startAcResourceBatch.mockRejectedValue(new Error('Electron 调用中断'))
  else mocks.startAcResourceBatch.mockResolvedValue({ status: startStatus === 'accepted' ? 'accepted' : 'unconfirmed', batchId: expectedBatchId })
  mocks.stopAcResourceBatch.mockReset().mockResolvedValue(cancelled)
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId, display_name: '批量局点' })
  const wrapper = mountView()
  try {
    await flushPromises()
    const selectors = wrapper.findAll('input[type="checkbox"]')
    await selectors[0]!.setValue(true)
    await selectors[1]!.setValue(true)
    await flushPromises()
    const start = () => wrapper.get('[data-testid="native-ac-resource-batch-start"]')
    await start().trigger('click')
    await flushPromises()
    expect(mocks.getAcResourceBatch).toHaveBeenCalledTimes(2)
    expect(mocks.getAcResourceBatch).toHaveBeenLastCalledWith(scope, expect.any(AbortSignal), expectedBatchId)
    expect(wrapper.text()).toContain('批次状态未确认，暂不能开始新采集')
    expect(start().attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="native-ac-resource-batch-stop"]').exists()).toBe(false)
    await start().trigger('click')
    expect(mocks.startAcResourceBatch).toHaveBeenCalledTimes(1)
    await wrapper.get('[data-testid="native-ac-resource-batch-retry-status"]').trigger('click')
    await flushPromises()
    expect(mocks.getAcResourceBatch).toHaveBeenCalledTimes(3)
    expect(mocks.getAcResourceBatch).toHaveBeenLastCalledWith(scope, expect.any(AbortSignal), expectedBatchId)
    expect(wrapper.find('[data-testid="native-ac-resource-batch-retry-status"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('状态：采集中')
    const rows = wrapper.get('[data-testid="native-ac-resource-batch-results"]').findAll('tbody tr')
    expect(rows).toHaveLength(2)
    expect(rows[0]!.text()).toContain('c'.repeat(64))
    expect(rows[1]!.text()).toContain('d'.repeat(64))
    expect(wrapper.find('[data-testid="native-ac-resource-batch-stop"]').exists()).toBe(true)
    await wrapper.get('[data-testid="native-ac-resource-batch-stop"]').trigger('click')
    await flushPromises()
    expect(mocks.stopAcResourceBatch).toHaveBeenCalledExactlyOnceWith(scope, batchId, expect.any(AbortSignal))
    expect(mocks.getAcResourceBatch).toHaveBeenCalledTimes(4)
    expect(wrapper.text()).toContain('状态：已停止')
  } finally {
    wrapper.unmount()
    setSiteContextMode('legacy')
    clearSiteContext()
    mocks.nativeBinding = undefined
  }
})

it('mounts the actual WirelessWorkbench route in V2 without legacy feature loading or controller polling', async () => {
  resetRendererFeaturesForTest()
  setSiteContextMode('v2-product')
  const binding = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
  mocks.nativeBinding = binding
  const ac = { device_id: '9007199254740994', name: 'Native AC route', kind: 'ac', org_id: null, retired: false, primary_address: '192.0.2.1', backup_address: null }
  setActiveSiteContext({ site_id: binding.siteId, revision: binding.launchId, display_name: 'TEST site' })
  mocks.listInventory.mockReset().mockResolvedValue({ site_id: binding.siteId, launch_id: binding.launchId, items: [ac], next_cursor: null, has_more: false })
  mocks.listNativeOrgs.mockReset().mockResolvedValue({ site_id: binding.siteId, launch_id: binding.launchId, items: [], next_cursor: null, has_more: false })
  mocks.legacyControllerList.mockReset()
  mocks.legacyDeployments.mockReset()
  const wrapper = mountView(optical(), '', WirelessWorkbenchView)
  try {
    await vi.dynamicImportSettled()
    await flushPromises()
    expect(wrapper.findComponent(AcManagementView).exists()).toBe(true)
    expect(wrapper.text()).toContain('Native AC route')
    expect(wrapper.text()).not.toContain('登记部署关系')
    expect(mocks.listInventory).toHaveBeenCalledTimes(1)
    expect(mocks.store?.startPolling).not.toHaveBeenCalled()
    expect(mocks.taskStore?.acquirePolling).not.toHaveBeenCalled()
    mocks.nativeBinding = undefined
    markSiteContextSwitching()
    // Even a temporary mode reset must never select the legacy route in this window.
    setSiteContextMode('legacy')
    await flushPromises()
    expect(wrapper.findComponent(AcManagementView).exists()).toBe(true)
    expect(wrapper.text()).toContain('当前局点尚未就绪')
    expect(wrapper.text()).not.toContain('Native AC route')
    expect(mocks.legacyControllerList).not.toHaveBeenCalled()
    expect(mocks.legacyDeployments).not.toHaveBeenCalled()
    expect(mocks.store?.startPolling).not.toHaveBeenCalled()
  } finally {
    wrapper.unmount()
    clearSiteContext()
    mocks.nativeBinding = undefined
  }
})

it.each(['missing', 'changed-ip', 'changed-role', 'wrong-launch'] as const)(
  'refuses an AC batch when the selected backup is %s and preserves other confirmed targets', async mode => {
  const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
  const wired = { site_id: scope.siteId, launch_id: scope.launchId }
  const ac1 = { device_id: '9007199254740994', name: 'AC-1', kind: 'ac', org_id: null, retired: false, primary_address: '192.0.2.1', backup_address: null }
  const ac2 = { device_id: '9007199254740995', name: 'AC-2', kind: 'ac', org_id: null, retired: false, primary_address: '192.0.2.2', backup_address: '192.0.2.99' }
  const empty = { items: [], has_more: false, next_cursor: null }
  let changed = false
  const detail = (id: string) => {
    if(id===ac1.device_id)return {...wired,device:ac1,addresses:{...empty,items:[{address_id:'11',role:'PRIMARY',address:ac1.primary_address}]},ports:empty,fit_aps:empty}
    const primary={address_id:'12',role:'PRIMARY',address:ac2.primary_address}
    const backup={address_id:'99',role:'BACKUP',address:ac2.backup_address}
    const addresses=changed&&mode==='missing'?[primary]:
      [primary,{...backup,...(changed&&mode==='changed-ip'?{address:'192.0.2.100'}:{}),...(changed&&mode==='changed-role'?{role:'PRIMARY'}:{})}]
    return {...wired,...(changed&&mode==='wrong-launch'?{launch_id:'d'.repeat(32)}:{}),device:ac2,addresses:{...empty,items:addresses},ports:empty,fit_aps:empty}
  }
  mocks.nativeBinding=scope
  mocks.acResourceBatchSupported=true
  mocks.runtimeCollectionOperations=['ac-fit-ap-resources']
  mocks.listInventory.mockReset().mockResolvedValue({...wired,...empty,items:[ac1,ac2]})
  mocks.listNativeOrgs.mockReset().mockResolvedValue({...wired,...empty})
  mocks.getInventoryDetail.mockReset().mockImplementation(async (_site:string,id:string)=>detail(id))
  mocks.startAcResourceBatch.mockReset().mockResolvedValue({status:'cancelled'})
  mocks.getAcResourceBatch.mockReset().mockResolvedValue({...wired,batch_id:null,status:'idle',items:[]})
  setSiteContextMode('v2-product')
  setActiveSiteContext({site_id:scope.siteId,revision:scope.launchId,display_name:'批量局点'})
  const wrapper=mountView()
  try {
    await flushPromises()
    const checks=wrapper.findAll('input[type="checkbox"]')
    await checks[0]!.setValue(true);await checks[1]!.setValue(true);await flushPromises()
    const selected=(ac:typeof ac1|typeof ac2)=>wrapper.get(`[data-testid="native-ac-batch-address-${ac.device_id}"]`)
    const start=()=>wrapper.get('[data-testid="native-ac-resource-batch-start"]')
    await selected(ac2).setValue('99')
    expect(wrapper.text()).toContain(ac2.backup_address)
    changed=true
    await start().trigger('click');await flushPromises()
    expect(mocks.startAcResourceBatch).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('管理地址或设备范围已变化，请重新选择冲突目标')
    expect((selected(ac1).element as HTMLSelectElement).value).toBe('11')
    expect((selected(ac2).element as HTMLSelectElement).value).toBe('')
    expect(start().attributes('disabled')).toBeDefined()
    if(mode==='missing'||mode==='changed-ip'){
      // The operator may explicitly choose a fresh address (never a hidden fallback).
      await selected(ac2).setValue('12')
      await start().trigger('click');await flushPromises()
      expect(mocks.startAcResourceBatch).toHaveBeenCalledExactlyOnceWith([
        {ac_id:ac1.device_id,address_id:'11',role:'PRIMARY',address:ac1.primary_address},
        {ac_id:ac2.device_id,address_id:'12',role:'PRIMARY',address:ac2.primary_address},
      ])
    }
  }finally{wrapper.unmount();setSiteContextMode('legacy');clearSiteContext();mocks.nativeBinding=undefined}
})

it.each(['primary', 'backup', 'disabled', 'browser', 'bridge failure', 'stale'] as const)(
  'opens only the authorized native AC Web target for %s', async (mode) => {
    const scope = { siteId: '12', launchId: 'a'.repeat(32) }
    const wire = { site_id: scope.siteId, launch_id: scope.launchId }
    const ac = { device_id: 21, name: 'Example AC', kind: 'ac', org_id: null, retired: false, primary_address: '192.0.2.1', backup_address: '192.0.2.2' }
    const empty = { items: [], next_cursor: null, has_more: false }
    const addresses = [{ address_id: 31, role: 'PRIMARY', address: ac.primary_address },
      { address_id: 32, role: 'BACKUP', address: ac.backup_address }]
    mocks.hostType = mode === 'browser' ? 'browser' : 'electron'
    mocks.nativeBinding = scope
    setSiteContextMode('v2-product')
    setActiveSiteContext({ ...wire, revision: scope.launchId, display_name: 'Fixture' })
    mocks.listInventory.mockReset().mockResolvedValue({ ...wire, ...empty, items: [ac] })
    mocks.listNativeOrgs.mockReset().mockResolvedValue({ ...wire, ...empty })
    mocks.getInventoryDetail.mockReset().mockResolvedValue({ ...wire, device: ac, ports: empty,
      addresses: { ...empty, items: addresses }, fit_aps: empty,
      fit_ap_summary: { total: 0, retired: 0, unassigned: 0, segment_unrecorded: 0 } })
    mocks.getNativeAcResourceCurrent.mockReset().mockResolvedValue(undefined)
    mocks.getNativeAcWebTarget.mockReset().mockImplementation(async ({ address }) => {
      if (mode === 'disabled') throw new Error('AC Web unavailable')
      return 'https://' + address + ':443'
    })
    mocks.openExternalUrl.mockReset().mockResolvedValue({ success: mode !== 'bridge failure' })
    const error = vi.spyOn(ElMessage, 'error').mockImplementation(() => ({ close: () => undefined }))
    const wrapper = mountView(optical(), '', WirelessWorkbenchView, { RouterLink: passthrough })
    const webAction = '[data-testid="native-ac-open-web"]'
    const button = (label: string) => wrapper.findAll('button').find(candidate => candidate.text() === label)!
    try {
      await vi.dynamicImportSettled(); await flushPromises()
      await button(ac.name).trigger('click'); await flushPromises()
      expect(mocks.getNativeAcWebTarget).not.toHaveBeenCalled()
      await button('AC 详情').trigger('click'); await flushPromises()
      expect(mocks.openExternalUrl).not.toHaveBeenCalled()
      if (mode === 'disabled' || mode === 'browser') {
        expect(wrapper.find(webAction).exists()).toBe(false)
        if (mode === 'browser') expect(mocks.getNativeAcWebTarget).not.toHaveBeenCalled()
        return
      }
      const selector = wrapper.get('select[data-native-select="选择 AC 资源管理地址"]')
      if (mode === 'backup') { await selector.setValue('32'); await flushPromises() }
      if (mode === 'stale') {
        let finish!: (url: string) => void
        mocks.getNativeAcWebTarget.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
        await wrapper.get(webAction).trigger('click')
        await selector.setValue('32'); await flushPromises()
        finish('https://192.0.2.1:443'); await flushPromises()
        expect(mocks.openExternalUrl).not.toHaveBeenCalled()
        expect(error).not.toHaveBeenCalled()
        return
      }
      await wrapper.get(webAction).trigger('click'); await flushPromises()
      const selected = mode === 'backup' ? addresses[1] : addresses[0]
      expect(mocks.getNativeAcWebTarget).toHaveBeenLastCalledWith({ ...scope, acId: ac.device_id,
        addressId: selected.address_id, role: selected.role, address: selected.address }, expect.any(AbortSignal))
      expect(mocks.openExternalUrl).toHaveBeenCalledExactlyOnceWith('https://' + selected.address + ':443')
      if (mode === 'bridge failure') expect(error).toHaveBeenCalledExactlyOnceWith('无法打开 AC Web 管理地址')
      else expect(error).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
      error.mockRestore()
      mocks.hostType = 'electron'
      mocks.nativeBinding = undefined
      mocks.getNativeAcWebTarget.mockReset()
      clearSiteContext()
      setSiteContextMode('legacy')
      await flushPromises()
    }
  },
)

it('clears the snapshot filter and discards a late result when switching AC', async () => {
  const scope = { siteId: '12', launchId: 'a'.repeat(32) }
  const wire = { site_id: scope.siteId, launch_id: scope.launchId }
  const acA = { device_id: 21, name: 'Controller A', kind: 'ac', org_id: null, retired: false, primary_address: '192.0.2.1', backup_address: null }
  const acB = { ...acA, device_id: 22, name: 'Controller B', primary_address: '192.0.2.2' }
  const empty = { items: [], next_cursor: null, has_more: false }
  const snapshot = (acId: number, addressId: number, apName: string) => ({
    ...wire, ac_id: acId, address_id: addressId, status: 'observed', source_id: 1, generation_id: 2,
    observed_at_ns: '100', evidence: 'a'.repeat(64), items: [{ ap_name: apName }], group_names: [],
    total_count: 1, filtered_total_count: 1, next_cursor: null,
  })
  mocks.nativeBinding = scope
  setSiteContextMode('v2-product')
  setActiveSiteContext({ ...wire, revision: scope.launchId, display_name: 'Fixture' })
  mocks.listInventory.mockReset().mockResolvedValue({ ...wire, ...empty, items: [acA, acB] })
  mocks.listNativeOrgs.mockReset().mockResolvedValue({ ...wire, ...empty })
  mocks.getInventoryDetail.mockReset().mockImplementation(async (_site, id) => {
    const device = String(acA.device_id) === id ? acA : acB
    return { ...wire, device, ports: empty, fit_aps: empty,
      addresses: { ...empty, items: [{ address_id: device.device_id + 10, role: 'PRIMARY', address: device.primary_address }] },
      fit_ap_summary: { total: 0, retired: 0, unassigned: 0, segment_unrecorded: 0 } }
  })
  let finishSearch!: (result: ReturnType<typeof snapshot>) => void
  mocks.getNativeAcResourceCurrent.mockReset()
    .mockResolvedValueOnce(snapshot(21, 31, 'Observed A'))
    .mockImplementationOnce(() => new Promise(resolve => { finishSearch = resolve }))
    .mockResolvedValueOnce(snapshot(22, 32, 'Observed B'))
  const wrapper = mountView()
  const selectAc = (name: string) => wrapper.findAll('.ac-controller-entry').find(entry => entry.text().includes(name))!.trigger('click')
  try {
    await flushPromises()
    await selectAc(acA.name); await flushPromises()
    await wrapper.get('#native-ac-resource-search').setValue('Observed A')
    await wrapper.get('form.native-ac-resource-search').trigger('submit')
    const searchSignal = mocks.getNativeAcResourceCurrent.mock.lastCall?.[1] as AbortSignal
    await selectAc(acB.name); await flushPromises()
    expect(searchSignal.aborted).toBe(true)
    expect(mocks.getNativeAcResourceCurrent).toHaveBeenLastCalledWith(
      expect.objectContaining({ acId: 22, addressId: 32 }), expect.any(AbortSignal), undefined, undefined, '',
    )
    finishSearch(snapshot(21, 31, 'Late result from A'))
    await flushPromises()
    expect(wrapper.get('[data-testid="native-ac-resource-snapshot"]').text()).toContain('Observed B')
    expect(wrapper.text()).not.toContain('Late result from A')
  } finally {
    finishSearch?.(snapshot(21, 31, 'Late result from A'))
    wrapper.unmount()
    mocks.nativeBinding = undefined
    clearSiteContext()
    setSiteContextMode('legacy')
  }
})

it.each(['unchanged', 'address', 'return', 'new observation'] as const)('keeps AC snapshot export feedback scoped after %s', async (transition) => {
  const scope = { siteId: '12', launchId: 'a'.repeat(32) }
  const wire = { site_id: scope.siteId, launch_id: scope.launchId }
  const ac = { device_id: 21, name: 'Controller A', kind: 'ac', org_id: null, retired: false, primary_address: '192.0.2.1', backup_address: '192.0.2.2' }
  const empty = { items: [], next_cursor: null, has_more: false }
  const addresses = [
    { address_id: 31, role: 'PRIMARY', address: ac.primary_address },
    { address_id: 32, role: 'BACKUP', address: ac.backup_address },
  ]
  let observedAt = '100'
  mocks.nativeBinding = scope
  setSiteContextMode('v2-product')
  setActiveSiteContext({ ...wire, revision: scope.launchId, display_name: 'Fixture' })
  mocks.listInventory.mockReset().mockResolvedValue({ ...wire, ...empty, items: [ac] })
  mocks.listNativeOrgs.mockReset().mockResolvedValue({ ...wire, ...empty })
  mocks.getInventoryDetail.mockReset().mockResolvedValue({ ...wire, device: ac, ports: empty,
    addresses: { ...empty, items: addresses }, fit_aps: empty,
    fit_ap_summary: { total: 0, retired: 0, unassigned: 0, segment_unrecorded: 0 } })
  mocks.getNativeAcResourceCurrent.mockReset().mockImplementation(async (target: { addressId: number }) => ({
    ...wire, ac_id: ac.device_id, address_id: target.addressId, status: 'observed', source_id: 1,
    generation_id: 2, observed_at_ns: observedAt, evidence: observedAt === '100' ? 'a'.repeat(64) : 'b'.repeat(64),
    items: [{ ap_name: 'Sample AP' }], group_names: ['default'], total_count: 1, filtered_total_count: 1, next_cursor: null,
  }))
  let finishDownload!: (value: { status: 'saved' }) => void
  mocks.download.mockReset().mockImplementationOnce(() => new Promise(resolve => { finishDownload = resolve }))
  const message = vi.spyOn(ElMessage, 'success').mockImplementation(() => ({ close: () => undefined }))
  const wrapper = mountView(optical(), '', WirelessWorkbenchView, { RouterLink: passthrough })
  const button = (label: string) => wrapper.findAll('button').find(candidate => candidate.text() === label)!
  try {
    await vi.dynamicImportSettled(); await flushPromises()
    await button(ac.name).trigger('click'); await flushPromises()
    await button('AC 详情').trigger('click'); await flushPromises()
    await button('查询近 24 小时 AP 连接事件').trigger('click'); await flushPromises()
    expect(wrapper.findComponent(NativeApConnectionEvidence).props('target')).toMatchObject({
      siteId: scope.siteId, launchId: scope.launchId, deviceId: '21', addressId: '31', role: 'PRIMARY',
    })
    const exportButton = () => button('导出本次完整采集快照 Excel')
    await exportButton().trigger('click'); await flushPromises()
    expect(mocks.download).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      apiPath: '/api/v2/integer/catalog/ac-fit-ap-resources/export',
      query: { site_id: scope.siteId, requested_launch_id: scope.launchId, ac_id: '21', address_id: '31',
        role: 'PRIMARY', address: ac.primary_address, source_id: '1', generation_id: '2',
        observed_at_ns: '100', evidence: 'a'.repeat(64) },
    }))
    if (transition === 'address' || transition === 'return') {
      const address = wrapper.get('select[data-native-select="选择 AC 资源管理地址"]')
      await address.setValue('32'); await flushPromises()
      expect(wrapper.findComponent(NativeApConnectionEvidence).exists()).toBe(false)
      if (transition === 'return') { await address.setValue('31'); await flushPromises() }
      expect(mocks.getNativeAcResourceCurrent).toHaveBeenLastCalledWith(
        expect.objectContaining({ addressId: transition === 'return' ? 31 : 32 }), expect.any(AbortSignal), undefined, undefined, '',
      )
    } else if (transition === 'new observation') {
      observedAt = '101'
      await button('重新读取 AC 资源首页').trigger('click'); await flushPromises()
      expect(mocks.getNativeAcResourceCurrent).toHaveBeenCalledTimes(2)
    }
    expect(exportButton().attributes('disabled')).toBeDefined()
    finishDownload({ status: 'saved' }); await flushPromises()
    if (transition === 'unchanged') expect(message).toHaveBeenCalledOnce()
    else expect(message).not.toHaveBeenCalled()
    expect(exportButton().attributes('disabled')).toBeUndefined()
  } finally {
    finishDownload?.({ status: 'saved' })
    wrapper.unmount()
    message.mockRestore()
    mocks.download.mockReset()
    mocks.nativeBinding = undefined
    clearSiteContext()
    setSiteContextMode('legacy')
    await flushPromises()
  }
})

it.each(['retry', 'AC switch', 'address switch', 'batch address reads', 'connection history', 'history by MAC'] as const)('keeps FIT-AP resource details usable during %s', async scenario => {
  const scope = { siteId: '12', launchId: 'a'.repeat(32) }
  const wire = { site_id: scope.siteId, launch_id: scope.launchId }
  const empty = { items: [], next_cursor: null, has_more: false }
  const acA = { device_id: 21, name: 'Resource AC A', kind: 'ac', org_id: null, retired: false, primary_address: '192.0.2.21', backup_address: '192.0.2.25' }
  const acB = { ...acA, device_id: 22, name: 'Resource AC B', primary_address: '192.0.2.22', backup_address: null }
  const apA = { ...acA, device_id: 31, name: 'Resource AP A', kind: 'fit_ap', primary_address: '192.0.2.31', backup_address: null }
  const apB = { ...apA, device_id: 32, name: 'Resource AP B', primary_address: '192.0.2.32' }
  function inventoryDetail(id: number) {
    const device = [acA, acB, apA, apB].find(row => row.device_id === id)!
    const controller = device === apA ? acA : acB
    return { ...wire, device, ports: empty, addresses: { ...empty, items: [
      { role: 'PRIMARY', address_id: id + 100, address: device.primary_address },
      ...(device === acA ? [{ role: 'BACKUP', address_id: 125, address: acA.backup_address }] : []),
    ] }, fit_aps: { ...empty, items: device === acA ? [apA] : device === acB ? [apB] : [] },
    fit_ap_summary: { total: 1, retired: 0, unassigned: 1, segment_unrecorded: 1 },
    controller_id: device.kind === 'fit_ap' ? controller.device_id : null, controller_name: controller.name }
  }
  function currentFor(acId: number, addressId: number) {
    return { ...wire, ac_id: acId, address_id: addressId, status: 'observed', source_id: 1, generation_id: 2,
      observed_at_ns: '100', evidence: 'c'.repeat(64), items: [], group_names: [], total_count: 0,
      filtered_total_count: 0, reported_states: { running: 0, offline: 0, other_known: 0, unknown: 0 }, next_cursor: null }
  }
  function resourceFor(acId: number, addressId: number, fitApId: number) {
    return { ...currentFor(acId, addressId), fit_ap_id: fitApId, resource: {
      model: 'AP model ' + acId + '/' + addressId + '/' + fitApId,
      connection_record_status: 'observed',
      ...(addressId === 121 ? { connection_record_observed: true, connection_state: 'Run' } : {}),
    } }
  }
  mocks.nativeBinding = scope
  mocks.acResourceBatchSupported = scenario === 'batch address reads'
  mocks.runtimeCollectionOperations = mocks.acResourceBatchSupported ? ['ac-fit-ap-resources'] : []
  mocks.getAcResourceBatch.mockReset().mockResolvedValue({ ...wire, batch_id: null, status: 'idle', items: [] })
  mocks.listInventory.mockReset().mockResolvedValue({ ...wire, ...empty, items: [acA, acB] })
  mocks.listNativeOrgs.mockReset().mockResolvedValue({ ...wire, ...empty })
  mocks.getInventoryDetail.mockReset().mockImplementation(async (_site, id) => inventoryDetail(Number(id)))
  mocks.getNativeAcResourceCurrent.mockReset().mockImplementation(async ({ acId, addressId }) => currentFor(acId, addressId))
  let finishDetail!: (value: ReturnType<typeof resourceFor>) => void
  mocks.getNativeFitApResourceDetail.mockReset().mockImplementationOnce(() => new Promise(resolve => { finishDetail = resolve }))
    .mockImplementation(async ({ acId, addressId, fitApId }) => resourceFor(acId, addressId, fitApId))
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId, display_name: 'Fixture' })
  const wrapper = mountView(optical(), '', AcManagementView, { RouterLink: passthrough })
  const panel = () => wrapper.get('[data-testid="native-fit-ap-resource-detail"]')
  const readDetail = () => panel().findAll('button').find(button => button.text() === '读取当前 AC 资源详情')!
  const click = async (label: string) => {
    await wrapper.findAll('button').find(button => button.text() === label)!.trigger('click')
    await flushPromises()
  }
  try {
    await flushPromises()
    if (scenario === 'history by MAC') {
      const priorObservation = String(BigInt(Date.now() - 8 * 86_400_000) * 1_000_000n)
      const read = mocks.getNativeConnectionHistory.mockReset()
        .mockResolvedValueOnce({ next_cursor: null, observations: [] })
        .mockResolvedValueOnce({ next_cursor: null, observations: [{
          task_id: '51', session_id: '61', observed_at_ns: priorObservation,
          record: { ap_name: 'Former AP', apid: '7', state: 'Run', ip: '192.0.2.31', device_time: '12-28 15:00:01' },
          reason: null, raw_receipt_sha256: 'a'.repeat(64), fact_count: 1,
        }] })
        .mockResolvedValueOnce({ next_cursor: null, observations: [] })
      await click(acA.name)
      await click('AC 详情')
      expect(wrapper.find('[data-testid="native-ac-fit-ap-connection-history-open"]').exists()).toBe(false)
      const query = wrapper.get('[data-testid="native-ac-connection-history-query"]')
      await query.get('input').setValue('0011-2233')
      await query.trigger('submit')
      await flushPromises()
      expect(read).not.toHaveBeenCalled()
      await query.get('input').setValue('00:11:22:33:44:55')
      await query.trigger('submit')
      await flushPromises()
      const primary = { ...scope, acId: '21', addressId: '121', role: 'PRIMARY',
        address: acA.primary_address, apMac: '001122334455' }
      expect(read.mock.calls[0]?.[0]).toEqual(primary)
      const history = () => wrapper.get('[data-testid="ac-fit-ap-connection-history"]')
      expect(history().text()).toContain('该采集时间范围无完整 AC 资源历史')
      const window = wrapper.findAll('select').find(select => select.text().includes('近 31 天'))!
      await window.setValue('31')
      await flushPromises()
      expect(read.mock.calls[1]?.[0]).toEqual(primary)
      expect(BigInt(read.mock.calls[0]![1].fromNs)).toBeGreaterThan(BigInt(priorObservation))
      expect(BigInt(read.mock.calls[1]![1].fromNs)).toBeLessThan(BigInt(priorObservation))
      expect(history().text()).toContain('Former AP / 7')
      expect(history().text()).toContain('12-28 15:00:01')
      expect(history().text()).toContain('另存当次 AC Raw')

      await wrapper.get('select[data-native-select="选择 AC 资源管理地址"]').setValue('125')
      await flushPromises()
      expect(read.mock.calls[1]?.[1].signal.aborted).toBe(true)
      expect(wrapper.find('[data-testid="ac-fit-ap-connection-history"]').exists()).toBe(false)
      expect(query.get('input').element.value).toBe('')
      await query.get('input').setValue('0011-2233-4455')
      await query.trigger('submit')
      await flushPromises()
      expect(read.mock.calls[2]?.[0]).toEqual({
        ...primary, addressId: '125', role: 'BACKUP', address: acA.backup_address,
      })
      expect(history().text()).toContain('该采集时间范围无完整 AC 资源历史')
      return
    }
    if (scenario === 'connection history') {
      mocks.getNativeAcResourceCurrent.mockImplementation(async ({ acId, addressId }) => ({
        ...currentFor(acId, addressId), total_count: 1, filtered_total_count: 1,
        items: [{ ap_name: apA.name, ap_mac: '0011-2233-4455' }],
      }))
      mocks.getNativeConnectionHistory.mockReset().mockResolvedValueOnce({ next_cursor: null, observations: [
        { task_id: '51', session_id: '61', observed_at_ns: '1000', record: {
          ap_name: apA.name, apid: '7', state: 'Run', ip: '192.0.2.31', device_time: '12-28 15:00:01',
        }, reason: null, raw_receipt_sha256: 'a'.repeat(64), fact_count: 1 },
        { task_id: '52', session_id: '62', observed_at_ns: '2000', record: {
          ap_name: apA.name, apid: '7', state: 'Run', ip: '192.0.2.31', device_time: '12-28 15:00:02',
        }, reason: null, raw_receipt_sha256: 'b'.repeat(64), fact_count: 1 },
        { task_id: '53', session_id: '63', observed_at_ns: '3000', record: null, reason: 'AP_IDENTITY_UNPROVEN',
          raw_receipt_sha256: 'c'.repeat(64), fact_count: 1 },
        { task_id: '54', session_id: '64', observed_at_ns: '4000', record: null, reason: 'CONNECTION_RECORD_NOT_CAPTURED',
          raw_receipt_sha256: 'd'.repeat(64), fact_count: 1 },
      ] }).mockResolvedValueOnce({ next_cursor: null, observations: [] })
      await click(acA.name)
      await click('连接记录历史')
      const history = wrapper.get('[data-testid="ac-fit-ap-connection-history"]')
      expect(history.text()).toContain('12-28 15:00:01')
      expect(history.text()).toContain('12-28 15:00:02')
      expect(history.text()).toContain('无法核实当次 AP 身份')
      expect(history.text()).toContain('当次未采集连接记录')
      expect(mocks.getNativeConnectionHistory.mock.calls[0]?.[0]).toEqual({
        ...scope, acId: '21', addressId: '121', role: 'PRIMARY', address: acA.primary_address, apMac: '001122334455',
      })
      const terminal = { site_id: scope.siteId, launch_id: scope.launchId,
        operation: 'AC_FIT_AP_RESOURCES', task_id: '51', session_id: '61', state: 'COMPLETED', outcome: 'OBSERVED',
        fact_count: 1, completed_at_ns: '1000' }
      mocks.readPersistedCollectionTaskStatus.mockReset().mockResolvedValue(terminal)
      mocks.download.mockReset().mockResolvedValueOnce({ status: 'cancelled' }).mockResolvedValueOnce({ status: 'saved' })
      const save = history.findAll('button').find(button => button.text() === '另存当次 AC Raw')!
      expect(history.findAll('button').filter(button => button.text() === '另存当次 AC Raw')).toHaveLength(3)
      expect(history.findAll('tbody tr')[2]?.find('button').exists()).toBe(false)
      await save.trigger('click')
      await flushPromises()
      expect(mocks.readPersistedCollectionTaskStatus).toHaveBeenCalledExactlyOnceWith(
        { siteId: scope.siteId, launchId: scope.launchId }, '51', expect.any(AbortSignal),
      )
      expect(mocks.download).toHaveBeenCalledExactlyOnceWith({
        apiPath: '/api/v2/integer/tasks/history/51/raw',
        query: { site_id: scope.siteId, requested_launch_id: scope.launchId, session_id: '61', receipt_sha256: 'a'.repeat(64) },
        suggestedName: 'netconsole-v2-task-51.raw', filters: [{ name: 'V2 Raw 文件', extensions: ['raw'] }],
      })
      expect(wrapper.text()).not.toContain('Raw 已保存。')
      await save.trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('Raw 已保存。')
      const secondSave = history.findAll('button').filter(button => button.text() === '另存当次 AC Raw')[1]!
      await secondSave.trigger('click')
      await flushPromises()
      expect(mocks.download).toHaveBeenCalledTimes(2)
      expect(wrapper.text()).toContain('任务回读与该条 AC/FIT-AP 历史不一致')

      mocks.readPersistedCollectionTaskStatus.mockResolvedValueOnce({
        ...terminal, task_id: '54', session_id: '64', completed_at_ns: '4000',
      })
      mocks.download.mockResolvedValueOnce({ status: 'saved' })
      await history.findAll('tbody tr')[3]!.get('button').trigger('click')
      await flushPromises()
      expect(mocks.download).toHaveBeenLastCalledWith({
        apiPath: '/api/v2/integer/tasks/history/54/raw',
        query: { site_id: scope.siteId, requested_launch_id: scope.launchId, session_id: '64', receipt_sha256: 'd'.repeat(64) },
        suggestedName: 'netconsole-v2-task-54.raw', filters: [{ name: 'V2 Raw 文件', extensions: ['raw'] }],
      })

      let finishTaskCheck!: (value: typeof terminal) => void
      mocks.readPersistedCollectionTaskStatus.mockImplementationOnce(() => new Promise(resolve => { finishTaskCheck = resolve }))
      await save.trigger('click')
      await flushPromises()
      const saveSignal = mocks.readPersistedCollectionTaskStatus.mock.calls.at(-1)?.[2] as AbortSignal
      await wrapper.get('select[data-native-select="选择 AC 资源管理地址"]').setValue('125')
      await flushPromises()
      finishTaskCheck(terminal)
      await flushPromises()
      expect(saveSignal.aborted).toBe(true)
      expect(mocks.download).toHaveBeenCalledTimes(3)
      expect(mocks.getNativeConnectionHistory.mock.calls[0]?.[1].signal.aborted).toBe(true)
      expect(wrapper.find('[data-testid="ac-fit-ap-connection-history"]').exists()).toBe(false)
      await click('连接记录历史')
      expect(mocks.getNativeConnectionHistory.mock.calls[1]?.[0]).toEqual({
        ...scope, acId: '21', addressId: '125', role: 'BACKUP', address: acA.backup_address, apMac: '001122334455',
      })
      return
    }
    await click(acA.name)
    await click('详情')
    expect(panel().text()).toContain('正在读取本次 AC 资源详情')
    expect(readDetail().attributes('disabled')).toBeDefined()
    expect(mocks.getNativeFitApResourceDetail).toHaveBeenCalledExactlyOnceWith(
      { ...scope, acId: 21, addressId: 121, fitApId: 31 }, currentFor(21, 121), expect.any(AbortSignal),
    )
    const originalSignal = mocks.getNativeFitApResourceDetail.mock.calls[0]![2] as AbortSignal
    if (scenario === 'AC switch') {
      await click(acB.name)
      await click('详情')
      expect(originalSignal.aborted).toBe(true)
      expect(panel().text()).toContain('AP model 22/122/32')
    } else if (scenario === 'address switch') {
      let finishCurrent!: (value: ReturnType<typeof currentFor>) => void
      mocks.getNativeAcResourceCurrent.mockImplementationOnce(() => new Promise(resolve => { finishCurrent = resolve }))
      await wrapper.get('select[data-native-select="选择 AC 资源管理地址"]').setValue('125')
      expect(originalSignal.aborted).toBe(true)
      finishDetail(resourceFor(21, 121, 31)); await flushPromises()
      expect(panel().text()).not.toContain('AP model 21/121/31')
      finishCurrent(currentFor(21, 125)); await flushPromises()
      expect(panel().text()).toContain('AP model 21/125/31')
      expect(panel().text()).toContain('备用 · 192.0.2.25')
      expect(panel().get('[data-testid="native-fit-ap-connection-status"]').text()).toBe('本次回显未匹配到该 AP 的连接记录')
      expect(panel().text()).not.toContain('Run')
    } else if (scenario === 'batch address reads') {
      const finishBatchAddresses: ((value: ReturnType<typeof inventoryDetail>) => void)[] = []
      for (let index = 0; index < 2; index++) {
        mocks.getInventoryDetail.mockImplementationOnce(() => new Promise(resolve => { finishBatchAddresses.push(resolve) }))
      }
      const selectors = wrapper.findAll('input[type="checkbox"]')
      await selectors[0]!.setValue(true)
      await selectors[1]!.setValue(true)
      const batchSignals = mocks.getInventoryDetail.mock.calls.slice(-2).map(call => call[2].signal as AbortSignal)
      expect(batchSignals.map(signal => signal.aborted)).toEqual([false, false])
      expect(originalSignal.aborted).toBe(false)
      finishBatchAddresses[1]!(inventoryDetail(22))
      finishBatchAddresses[0]!(inventoryDetail(21))
      await flushPromises()
      expect(wrapper.get('[data-testid="native-ac-batch-address-21"]').text()).toContain(acA.primary_address)
      expect(wrapper.get('[data-testid="native-ac-batch-address-22"]').text()).toContain(acB.primary_address)
    }
    finishDetail(resourceFor(21, 121, 31)); await flushPromises()
    expect(panel().text()).not.toContain('正在读取本次 AC 资源详情')
    if (scenario === 'retry' || scenario === 'batch address reads') expect(panel().text()).toContain('AP model 21/121/31')
    else expect(panel().text()).not.toContain('AP model 21/121/31')
    expect(readDetail().attributes('disabled')).toBeUndefined()

    if (scenario === 'retry') {
      const connectionStatus = () => panel().get('[data-testid="native-fit-ap-connection-status"]').text()
      expect(panel().text()).toContain('主管理 · 192.0.2.21')
      expect(connectionStatus()).toBe('本次回显已匹配连接记录')
      expect(panel().text()).toContain('Run')
      const result = resourceFor(21, 121, 31)
      for (const [fields, label] of [
        [{}, '本次未采集连接记录'],
        [{ connection_record_status: 'unsupported_or_rejected' }, '连接记录命令不受支持或被拒绝'],
        [{ connection_record_status: 'unparseable' }, '连接记录回显无法解析'],
      ] as const) {
        mocks.getNativeFitApResourceDetail.mockResolvedValueOnce({ ...result, resource: { model: result.resource.model, ...fields } })
        await click('读取当前 AC 资源详情')
        expect(connectionStatus()).toBe(label)
        expect(panel().text()).not.toContain('Run')
      }
      mocks.getNativeFitApResourceDetail.mockRejectedValueOnce(new Error('Selected observation unavailable'))
      await click('读取当前 AC 资源详情')
      expect(panel().text()).toContain('详情暂不可读')
      expect(panel().text()).not.toContain('AP model 21/121/31')
      expect(readDetail().attributes('disabled')).toBeUndefined()
      await click('读取当前 AC 资源详情')
      expect(panel().text()).toContain('AP model 21/121/31')
      expect(panel().text()).not.toContain('详情暂不可读')
    }
  } finally {
    wrapper.unmount()
    mocks.getNativeFitApResourceDetail.mockReset()
    mocks.nativeBinding = undefined
    mocks.acResourceBatchSupported = false
    mocks.runtimeCollectionOperations = []
    clearSiteContext()
    setSiteContextMode('legacy')
  }
})

it('opens the exact native FIT-AP archive and placement only within the confirmed scope', async () => {
  const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
  const wire = { site_id: scope.siteId, launch_id: scope.launchId }
  const empty = { items: [], next_cursor: null, has_more: false }
  const ac = { device_id: '9007199254740994', name: 'Controller', kind: 'ac', org_id: null, retired: false }
  const ap = { ...ac, device_id: '9007199254740995', name: 'Registered FIT-AP', kind: 'fit_ap' }
  const detail = { ...wire, device: ap, controller_id: ac.device_id, controller_name: ac.name,
    ports: empty, addresses: empty, fit_aps: empty }
  mocks.nativeBinding = scope
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId, display_name: 'Fixture' })
  mocks.listInventory.mockReset().mockResolvedValue({ ...wire, ...empty, items: [ac] })
  mocks.listNativeOrgs.mockReset().mockResolvedValue({ ...wire, ...empty })
  mocks.getInventoryDetail.mockReset().mockResolvedValueOnce({ ...detail, device: ac,
    controller_id: null, fit_aps: { ...empty, items: [ap] },
    fit_ap_summary: { total: 1, retired: 0, unassigned: 1, segment_unrecorded: 1 },
  }).mockResolvedValueOnce({ ...detail, controller_id: '7' })
    .mockResolvedValueOnce({ ...detail, site_id: '7' })
    .mockResolvedValueOnce({ ...detail, launch_id: 'b'.repeat(32) })
    .mockResolvedValueOnce({ ...detail, device: { ...ap, kind: 'switch' } })
    .mockResolvedValueOnce({ ...detail, device: { ...ap, retired: true } })
    .mockResolvedValue(detail)
  const wrapper = mountView(optical(), '', AcManagementView, { RouterLink: RouterLinkStub })
  try {
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === ac.name)!.trigger('click')
    await flushPromises()
    for (const count of [0, 0, 0, 0, 1, 2]) {
      await wrapper.findAll('button').find(button => button.text() === '详情')!.trigger('click')
      await flushPromises()
      const links = wrapper.findAllComponents(RouterLinkStub)
      expect(links).toHaveLength(count)
      if (count) expect(links[0]!.props('to')).toEqual({ name: 'device-detail',
        params: { deviceId: ap.device_id }, query: { site_id: scope.siteId },
      })
      if (count === 2) expect(links[1]!.props('to')).toEqual({ name: 'rail-transit-ap-design',
        query: { site_id: scope.siteId, requested_launch_id: scope.launchId, fit_ap_id: ap.device_id },
      })
    }
    markSiteContextSwitching()
    await flushPromises()
    expect(wrapper.findComponent(RouterLinkStub).exists()).toBe(false)
  } finally {
    wrapper.unmount()
    mocks.nativeBinding = undefined
    clearSiteContext()
    setSiteContextMode('legacy')
  }
})

const opticalLifecycleCases = ['switch', 'return', 'reopen', 'leave', 'address', 'address-unconfirmed', 'prompt-cancel', 'ipc-rejected'] as const
it.each(opticalLifecycleCases)('keeps FIT-AP optical collection and recovery scoped on %s', async transition => {
  const scope = { siteId: '12', launchId: String(opticalLifecycleCases.indexOf(transition) + 1).repeat(32) }
  const acA = { device_id: 21, name: 'Controller A', kind: 'ac', org_id: null, retired: false, primary_address: null, backup_address: null }
  const acB = { ...acA, device_id: 22, name: 'Controller B' }
  const apA = { ...acA, device_id: 31, name: 'AP A', kind: 'fit_ap', primary_address: '192.0.2.31' }
  const apB = { ...apA, device_id: 32, name: 'AP B', primary_address: '192.0.2.32' }
  const wire = { site_id: scope.siteId, launch_id: scope.launchId }
  const empty = { items: [], next_cursor: null, has_more: false }
  const page = (items: unknown[]) => ({ ...empty, items })
  mocks.nativeBinding = scope
  mocks.nativeCollectionScopes = []
  mocks.runtimeCollectionOperations = ['fit-ap']
  mocks.acResourceBatchSupported = false
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId, display_name: 'Fixture' })
  mocks.listInventory.mockReset().mockResolvedValue({ ...wire, ...page([acA, acB]) })
  mocks.listNativeOrgs.mockReset().mockResolvedValue({ ...wire, ...empty })
  mocks.getInventoryDetail.mockReset().mockImplementation(async (_site: string, id: string) => {
    const device = [acA, acB, apA, apB].find(row => row.device_id === Number(id))!
    const ac = device === apA ? acA : acB
    return { ...wire, device, ports: empty,
      addresses: device.kind === 'ac' ? empty : page([
        { address_id: device.device_id + 100, role: 'PRIMARY', address: device.primary_address },
        ...(device === apA ? [{ address_id: 231, role: 'BACKUP', address: '192.0.2.131' }] : []),
      ]),
      fit_aps: device.kind === 'ac' ? page([device === acA ? apA : apB]) : empty,
      fit_ap_summary: { total: 1, retired: 0, unassigned: 1, segment_unrecorded: 1 },
      controller_id: device.kind === 'fit_ap' ? ac.device_id : null,
      controller_assignment_period: device.kind === 'fit_ap' ? '2' : undefined,
      controller_name: device.kind === 'fit_ap' ? ac.name : null }
  })
  mocks.getNativeOptical.mockReset().mockImplementation(async (target: { fitApId: number; addressId: number }) => ({
    ...wire, fit_ap_id: target.fitApId, address_id: target.addressId, next_cursor: null, items: [],
  }))
  let resolveHistory!: (result: unknown) => void
  mocks.getCollectionHistory.mockReset().mockImplementationOnce(() => new Promise(resolve => { resolveHistory = resolve }))
  let resolveCollection!: (result: unknown) => void
  let rejectCollection!: (reason: Error) => void
  mocks.requestNativeCollection.mockReset().mockImplementationOnce(() => new Promise((resolve, reject) => {
    resolveCollection = resolve
    rejectCollection = reject
  }))
    .mockResolvedValue({ status: 'failed' })
  let resolveRecovery!: (result: unknown) => void
  mocks.recoverNativeCollection.mockReset().mockResolvedValueOnce({ status: 'unconfirmed' })
    .mockImplementationOnce(() => new Promise(resolve => { resolveRecovery = resolve }))
  const closeableWindow = defineComponent({
    inheritAttrs: false, emits: ['update:modelValue'],
    setup(_props, { attrs, emit, slots }) {
      return () => h('section', attrs, [slots.default?.(), h('button', {
        'data-close-window': attrs['window-id'], onClick: () => emit('update:modelValue', false),
      }, '关闭测试详情')])
    },
  })
  const mountRoute = () => mountView(optical(), '', WirelessWorkbenchView, {
    NcFloatingWindow: closeableWindow, RouterLink: passthrough,
  })
  let wrapper = mountRoute()
  const button = (label: string, index = 0) => wrapper.findAll('button').filter(candidate => candidate.text() === label)[index]!
  const recoveryLabel = '确认上次光衰采集退出'
  const unresolved = '上次 AP 光衰采集退出尚未确认。'
  const history = () => wrapper.findAllComponents(V2CollectionHistoryPanel).find(panel => panel.props('operation') === 'FIT_AP_OPTICAL')
  const switchAddress = transition === 'address' || transition === 'address-unconfirmed'
  const waitingInDetail = transition === 'prompt-cancel' || transition === 'ipc-rejected'
  async function open(ac: typeof acA) {
    await button(ac.name).trigger('click'); await flushPromises()
    await button('详情').trigger('click'); await flushPromises()
  }
  try {
    await vi.dynamicImportSettled(); await flushPromises()
    await open(acA)
    await button('查看已保存光衰').trigger('click'); await flushPromises()
    await button('读取 Tasks / History').trigger('click'); await flushPromises()
    expect(history()?.props()).toMatchObject({ deviceId: 31, addressId: 131, addressRole: 'PRIMARY' })
    expect(mocks.getCollectionHistory).toHaveBeenCalledWith(expect.objectContaining({
      deviceId: '31', addressId: '131', operation: 'FIT_AP_OPTICAL',
    }), expect.anything())
    await button('采集当前光衰').trigger('click'); await flushPromises()
    expect(mocks.requestNativeCollection).toHaveBeenCalledWith({ operation: 'fit-ap', deviceId: '31', addressId: '131',
      opticalSelection: { ac_id: String(acA.device_id), assignment_period: '2', role: 'PRIMARY', address: apA.primary_address } })
    if (switchAddress) {
      await button('查看已保存光衰', 1).trigger('click'); await flushPromises()
      expect(history()?.props()).toMatchObject({ deviceId: 31, addressId: 231, addressRole: 'BACKUP' })
    } else if (!waitingInDetail) {
      if (transition === 'switch' || transition === 'return') {
        await open(acB)
        expect(wrapper.text()).toContain('所属 AC：Controller B')
        expect(history()).toBeUndefined()
        expect(button('采集当前光衰').attributes('disabled')).toBeUndefined()
      } else if (transition === 'reopen') {
        await wrapper.get('[data-close-window="fit-ap-detail"]').trigger('click'); await flushPromises()
        expect(wrapper.find('section[window-id="fit-ap-detail"]').exists()).toBe(false)
      } else {
        wrapper.unmount()
        wrapper = mountRoute()
        await vi.dynamicImportSettled(); await flushPromises()
      }
      if (transition !== 'switch') await open(acA)
      expect(history()).toBeUndefined()
    }
    if (transition !== 'switch') {
      expect(button('采集当前光衰').attributes('disabled')).toBeDefined()
      expect(button('采集当前光衰', 1).attributes('disabled')).toBeDefined()
      await button('采集当前光衰', 1).trigger('click'); await flushPromises()
      expect(mocks.requestNativeCollection).toHaveBeenCalledTimes(1)
    }
    const opticalReads = mocks.getNativeOptical.mock.calls.length
    resolveHistory({ ...wire, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', operation: 'FIT_AP_OPTICAL',
      device_id: 31, address_id: 131, items: [{ site_id: scope.siteId, operation: 'FIT_AP_OPTICAL',
        device_id: 31, address_id: 131, task_id: 7001, observed_at_ns: '100' }], next_cursor: null })
    if (transition === 'ipc-rejected') rejectCollection(new Error('已有设备采集正在执行'))
    else resolveCollection({ status: transition === 'address' ? 'observed' : transition === 'prompt-cancel' ? 'failed' : 'unconfirmed' })
    await flushPromises()
    if (!waitingInDetail) expect(wrapper.text()).not.toContain('7001')
    expect(mocks.getNativeOptical).toHaveBeenCalledTimes(opticalReads)
    if (switchAddress) expect(history()?.props()).toMatchObject({ deviceId: 31, addressId: 231, addressRole: 'BACKUP' })
    if (transition === 'switch' || waitingInDetail || transition === 'address') {
      expect(wrapper.text()).not.toContain(unresolved)
      expect(button(recoveryLabel)).toBeUndefined()
      expect(button('采集当前光衰').attributes('disabled')).toBeUndefined()
    }
    if (waitingInDetail || transition === 'address') return
    if (transition === 'switch') await open(acA)

    expect(wrapper.text()).toContain(unresolved)
    expect(button('采集当前光衰').attributes('disabled')).toBeDefined()
    expect(button('采集当前光衰', 1).attributes('disabled')).toBeDefined()
    await button('采集当前光衰', 1).trigger('click'); await flushPromises()
    expect(mocks.requestNativeCollection).toHaveBeenCalledTimes(1)

    const original = { operation: 'fit-ap', deviceId: '31', addressId: '131' }
    await button(recoveryLabel).trigger('click'); await flushPromises()
    expect(mocks.recoverNativeCollection).toHaveBeenCalledExactlyOnceWith(original)
    expect(wrapper.text()).toContain(unresolved)
    expect(button('采集当前光衰').attributes('disabled')).toBeDefined()

    await button(recoveryLabel).trigger('click'); await flushPromises()
    expect(button(recoveryLabel).attributes('disabled')).toBeDefined()
    await button(recoveryLabel).trigger('click'); await flushPromises()
    expect(mocks.recoverNativeCollection.mock.calls).toEqual([[original], [original]])
    if (transition === 'switch') await open(acB)
    resolveRecovery({ status: 'drained' }); await flushPromises()
    expect(wrapper.text()).not.toContain(unresolved)
    expect(button(recoveryLabel)).toBeUndefined()
    if (transition === 'switch') {
      expect(history()).toBeUndefined()
      await open(acA)
    }
    expect(button('采集当前光衰').attributes('disabled')).toBeUndefined()
    expect(button('采集当前光衰', 1).attributes('disabled')).toBeUndefined()
    expect(mocks.getNativeOptical).toHaveBeenCalledTimes(opticalReads)
    expect(mocks.requestNativeCollection).toHaveBeenCalledTimes(1)
    if (switchAddress) expect(history()?.props()).toMatchObject({ deviceId: 31, addressId: 231, addressRole: 'BACKUP' })
  } finally {
    resolveCollection?.({ status: 'failed' })
    resolveHistory?.({})
    resolveRecovery?.({ status: 'drained' })
    wrapper.unmount()
    clearSiteContext()
    setSiteContextMode('legacy')
    mocks.nativeBinding = undefined
    mocks.runtimeCollectionOperations = []
    await flushPromises()
  }
})

it.each(['reassigned', 'retired AP', 'retired AC'] as const)('opens exact FIT-AP optical History in the %s case without reading Current or collecting', async state => {
  const scope = { siteId: '12', launchId: 'a'.repeat(32) }
  const wire = { site_id: scope.siteId, launch_id: scope.launchId }
  const ac = { device_id: 21, name: 'Current AC', kind: 'ac', org_id: null, retired: state === 'retired AC', primary_address: null, backup_address: null }
  const ap = { device_id: 31, name: 'AP A', kind: 'fit_ap', org_id: null, retired: state === 'retired AP', primary_address: '192.0.2.31', backup_address: '192.0.2.131' }
  const empty = { items: [], next_cursor: null, has_more: false }
  const addresses = [{ address_id: 131, role: 'PRIMARY', address: ap.primary_address },
    { address_id: 231, role: 'BACKUP', address: ap.backup_address }]
  mocks.nativeBinding = scope
  mocks.runtimeCollectionOperations = ['fit-ap']
  mocks.listInventory.mockReset().mockResolvedValue({ ...wire, ...empty, items: [ac] })
  mocks.listNativeOrgs.mockReset().mockResolvedValue({ ...wire, ...empty })
  mocks.getInventoryDetail.mockReset().mockImplementation(async (_site: string, id: string) => {
    const device = id === String(ac.device_id) ? ac : ap
    return { ...wire, device, ports: empty, addresses: device === ap ? { ...empty, items: addresses } : empty,
      fit_aps: device === ac ? { ...empty, items: [ap] } : empty,
      fit_ap_summary: { total: 1, retired: Number(ap.retired), unassigned: 1, segment_unrecorded: 1 },
      controller_id: device === ap ? ac.device_id : null, controller_name: device === ap ? ac.name : null }
  })
  mocks.getCollectionHistory.mockReset().mockImplementation(async ({ addressId }: { addressId: string }) => ({
    ...wire, operation: 'FIT_AP_OPTICAL', device_id: ap.device_id, address_id: addressId,
    evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [], next_cursor: null,
  }))
  const capturedAcId = '9007199254740997'
  mocks.getLocalOpticalHistory.mockReset().mockResolvedValue({
    items: [{ task_id: '12', role: 'BACKUP', address: ap.backup_address, ac_id: capturedAcId,
      captured_at_ns: '100', completed_at_ns: '200',
      observations: [{ interface: 'GE1/0/2', rx_dbm: -7.55, tx_dbm: 0 }] }], scanned_count: 1, next_cursor: null,
  })
  mocks.getNativeOptical.mockReset()
  mocks.requestNativeCollection.mockReset()
  setSiteContextMode('v2-product')
  setActiveSiteContext({ ...wire, revision: scope.launchId, display_name: 'Fixture' })
  const wrapper = mountView(optical(), '', WirelessWorkbenchView, { RouterLink: passthrough })
  const buttons = (label: string) => wrapper.findAll('button').filter(candidate => candidate.text() === label)
  try {
    await vi.dynamicImportSettled(); await flushPromises()
    const acLabel = ac.name + (ac.retired ? '（已退役）' : '')
    await buttons(acLabel)[0]!.trigger('click'); await flushPromises()
    await buttons('详情')[0]!.trigger('click'); await flushPromises()
    expect(buttons('查看光衰历史')).toHaveLength(2)
    expect(buttons('查看已保存光衰')).toHaveLength(ac.retired || ap.retired ? 0 : 2)
    expect(buttons('采集当前光衰')).toHaveLength(ac.retired || ap.retired ? 0 : 2)
    for (const [index, address] of addresses.entries()) {
      await buttons('查看光衰历史')[index]!.trigger('click'); await flushPromises()
      const history = wrapper.findAllComponents(V2CollectionHistoryPanel).find(panel => panel.props('operation') === 'FIT_AP_OPTICAL')
      expect(history?.props()).toMatchObject({ siteId: scope.siteId, launchId: scope.launchId,
        deviceId: ap.device_id, addressId: address.address_id, addressRole: address.role, autoLoad: true })
      expect(mocks.getCollectionHistory).toHaveBeenLastCalledWith({ ...scope, operation: 'FIT_AP_OPTICAL',
        deviceId: String(ap.device_id), addressId: String(address.address_id), role: address.role }, expect.anything())
    }
    await wrapper.get('[data-testid=local-optical-history]').trigger('click'); await flushPromises()
    expect(mocks.getLocalOpticalHistory).toHaveBeenCalledExactlyOnceWith({ ...scope, fitApId: ap.device_id,
      addressId: addresses[1].address_id }, expect.anything(), expect.any(AbortSignal))
    expect(wrapper.get('[aria-label="本机光衰历史"] tbody tr td:nth-child(2)').text()).toBe(capturedAcId)
    expect(mocks.getNativeOptical).not.toHaveBeenCalled()
    expect(mocks.requestNativeCollection).not.toHaveBeenCalled()
  } finally {
    wrapper.unmount()
    mocks.getLocalOpticalHistory.mockReset()
    clearSiteContext()
    setSiteContextMode('legacy')
    mocks.nativeBinding = undefined
    mocks.runtimeCollectionOperations = []
    await flushPromises()
  }
})
