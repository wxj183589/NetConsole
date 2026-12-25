// @vitest-environment happy-dom

import { defineComponent, h, reactive, useAttrs, type Component, type VNode } from 'vue'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

enableAutoUnmount(afterEach)

const mocks = vi.hoisted(() => ({
  listDevices: vi.fn(),
  listDeviceGroups: vi.fn(),
  getDeviceGroupTotals: vi.fn(),
  getDeviceEditProfile: vi.fn(),
  revealDeviceCredential: vi.fn(),
  getDeviceConnectionTest: vi.fn(),
  getDeviceExportTask: vi.fn(),
  getExternalTerminalSettings: vi.fn(),
  getDeviceTerminalPreflight: vi.fn(),
  launchExternalTerminals: vi.fn(),
  updateDevice: vi.fn(),
  issueDeviceDeleteToken: vi.fn(),
  deleteDevices: vi.fn(),
  previewDeviceImport: vi.fn(),
  confirmDeviceImport: vi.fn(),
  startBatchRefreshDetails: vi.fn(),
  startDeviceConnectionHealthCheck: vi.fn(),
  getDeviceConnectionHealthCheck: vi.fn(),
  cancelDeviceConnectionHealthCheck: vi.fn(),
  getBatchRefresh: vi.fn(),
  startDeviceFormConnectionTest: vi.fn(),
  startDeviceDiagnosticDownload: vi.fn(),
  startDeviceCsvExport: vi.fn(),
  startDeviceTemplateExport: vi.fn(),
  chooseSavePath: vi.fn(),
  downloadBackendResource: vi.fn(),
  openPath: vi.fn(),
  showItemInFolder: vi.fn(),
  routerPush: vi.fn(),
  openDeviceConsoleTab: vi.fn(),
  getActiveSite: vi.fn(),
  deviceQueryStore: {
    activateSite: vi.fn((_siteId?: string): DeviceManagementQueryState => ({
      search: '', group: '', vendor: '', device_type: '', connection_status: '', project_phase: 'all', work_scope_status: 'included', debugging_status: 'all',
      group_values: [], vendor_values: [], device_category_values: [], device_subcategory_values: [],
      device_type_values: [], connection_status_values: [], project_phase_values: [],
      work_scope_status_values: ['included'], debugging_status_values: [], sort_by: 'default',
      sort_order: 'asc', page: 1, page_size: 50,
    })),
    save: vi.fn(),
  },
  openTaskWindow: vi.fn(),
  clipboardWrite: vi.fn(),
  featureEnabled: vi.fn(() => true),
  messages: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
  notifications: vi.fn((_options: Record<string, unknown>) => ({ close: vi.fn() })),
  taskStore: null as null | {
    tasks: Array<Record<string, unknown>>
    refresh: ReturnType<typeof vi.fn>
    acquirePolling: ReturnType<typeof vi.fn>
    releasePolling: ReturnType<typeof vi.fn>
  },
}))

vi.mock('../../api/deviceManagement', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/deviceManagement')>(),
  listDevices: mocks.listDevices,
  listDeviceGroups: mocks.listDeviceGroups,
  getDeviceGroupTotals: mocks.getDeviceGroupTotals,
  getDeviceEditProfile: mocks.getDeviceEditProfile,
  revealDeviceCredential: mocks.revealDeviceCredential,
  getDeviceConnectionTest: mocks.getDeviceConnectionTest,
  getDeviceExportTask: mocks.getDeviceExportTask,
  getExternalTerminalSettings: mocks.getExternalTerminalSettings,
  getDeviceTerminalPreflight: mocks.getDeviceTerminalPreflight,
  launchExternalTerminals: mocks.launchExternalTerminals,
  updateDevice: mocks.updateDevice,
  issueDeviceDeleteToken: mocks.issueDeviceDeleteToken,
  deleteDevices: mocks.deleteDevices,
  previewDeviceImport: mocks.previewDeviceImport,
  confirmDeviceImport: mocks.confirmDeviceImport,
  startBatchRefreshDetails: mocks.startBatchRefreshDetails,
  startDeviceConnectionHealthCheck: mocks.startDeviceConnectionHealthCheck,
  getDeviceConnectionHealthCheck: mocks.getDeviceConnectionHealthCheck,
  cancelDeviceConnectionHealthCheck: mocks.cancelDeviceConnectionHealthCheck,
  getBatchRefresh: mocks.getBatchRefresh,
  startDeviceFormConnectionTest: mocks.startDeviceFormConnectionTest,
  startDeviceDiagnosticDownload: mocks.startDeviceDiagnosticDownload,
  startDeviceCsvExport: mocks.startDeviceCsvExport,
  startDeviceTemplateExport: mocks.startDeviceTemplateExport,
}))

vi.mock('../../features', () => ({ isFeatureEnabled: mocks.featureEnabled }))
vi.mock('../../composables/useDeviceConsoleTab', () => ({ useDeviceConsoleTab: () => ({ openDeviceConsoleTab: mocks.openDeviceConsoleTab }) }))
vi.mock('../../api/siteStorage', () => ({ getActiveSite: mocks.getActiveSite }))
vi.mock('../../stores/deviceManagement', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../stores/deviceManagement')>(),
  useDeviceManagementQueryStore: () => mocks.deviceQueryStore,
}))
vi.mock('../../stores/workspace', () => ({ useWorkspaceStore: () => ({ activeTab: null }) }))
vi.mock('../../stores/tasks', () => ({ useTaskStore: () => mocks.taskStore }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ push: mocks.routerPush }),
}))
vi.mock('../../platform/runtime', () => ({
  downloadBackendResource: mocks.downloadBackendResource,
  getRuntimeConfig: () => ({ hostType: 'electron', apiBaseUrl: '', apiToken: '' }),
  getPlatformAdapter: () => ({
    hostType: 'electron',
    chooseSavePath: mocks.chooseSavePath,
    openPath: mocks.openPath,
    showItemInFolder: mocks.showItemInFolder,
    selectFile: vi.fn(),
    openExternalUrl: vi.fn(),
  }),
}))
vi.mock('element-plus', async (importOriginal) => ({
  ...await importOriginal<typeof import('element-plus')>(),
  ElMessage: mocks.messages,
  ElNotification: mocks.notifications,
  ElMessageBox: { confirm: vi.fn(async () => undefined) },
}))

import DeviceManagementView from './DeviceManagementView.vue'
import { ApiRequestError } from '../../api/client'
import NcDataTable from '../../components/table/NcDataTable.vue'
import NcMultiValueFilter from '../../components/table/NcMultiValueFilter.vue'
import type { NcDataTableContextMenuItem } from '../../components/table/NcDataTableContextMenu'
import type { DeviceManagementQueryState } from '../../types/deviceManagement'
import {
  resetUserSelectedExportForTests,
  saveReadyArtifact,
} from '../../composables/useUserSelectedExport'
import { SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'

const classificationCatalog = {
  version: 'smarthub-device-v1.0.9-r6',
  vendors: [
    {
      code: 'H3C', value: 'H3C', label: '新华三',
      categories: [
        {
          code: 'NETWORK', label: '网络设备',
          subcategories: [
            { code: 'SWITCH', label: '交换机', device_roles: ['SW'] },
            { code: 'WIRELESS', label: '无线', device_roles: ['AC', 'Cloud-AP', 'FAT-AP'] },
          ],
        },
        {
          code: 'SERVER', label: '服务器',
          subcategories: [{ code: 'H3C_SERVER', label: 'H3C 服务器', device_roles: [] }],
        },
      ],
    },
    {
      code: 'HUAWEI', value: 'Huawei', label: '华为',
      categories: [{
        code: 'NETWORK', label: '网络设备',
        subcategories: [{ code: 'SWITCH', label: '交换机', device_roles: ['SW'] }],
      }],
    },
  ],
}

const deviceCategories = [
  {
    code: 'NETWORK', label: '网络设备', subtypes: ['SW', 'AC', 'Cloud-AP', 'FAT-AP'],
    subcategories: [{ code: 'SWITCH', label: '交换机' }, { code: 'WIRELESS', label: '无线' }],
  },
  {
    code: 'SERVER', label: '服务器', subtypes: [],
    subcategories: [{ code: 'H3C_SERVER', label: 'H3C 服务器' }],
  },
]

const listItem = {
  id: 1,
  device_uuid: 'device-1',
  name: 'MR2',
  system_name: 'MR-02',
  station: '车站 A',
  group_id: 1,
  group_name: '车载 MR',
  device_vendor: 'H3C',
  vendor_label: '新华三',
  device_category: 'NETWORK',
  device_category_label: '网络设备',
  device_subcategory: 'WIRELESS',
  device_subcategory_label: '无线',
  device_role: 'AC',
  device_type: 'AC',
  device_model: 'WX5540E',
  model: 'WX5540E',
  project_phase: 'phase_2',
  work_scope_status: 'included',
  work_scope_reason: '当前二期调试范围',
  work_scope_updated_at: '2026-07-30T00:00:00+00:00',
  primary_address: '192.0.2.12',
  backup_address: '',
  updated_at: '2026-07-17T00:00:00+00:00',
  metadata_updated_at: '2026-07-17T00:00:00+00:00',
  last_collected_at: '',
  last_collect_status: '',
  last_collect_task_id: '',
  capabilities: { ssh: true, ssh_port: 22, telnet: false, telnet_port: 23, snmp: true, snmp_versions: ['v2c'], snmp_port: 161 },
  connection_status: 'UNKNOWN',
  last_test_task_id: '',
  last_test_time: '',
  credential_status: 'available',
  credential_message: '',
}

const detail = {
  device: {
    ...listItem,
    location: '',
    mac_address: '',
    https_port: 443,
    web_url: 'https://192.0.2.12:443',
    ssh_username: 'admin',
    telnet_username: '',
    tunnel_enabled: false,
    tunnel1_enabled: false,
    tunnel1_host: '',
    tunnel1_port: 22,
    tunnel1_username: '',
    tunnel2_enabled: false,
    tunnel2_host: '',
    tunnel2_port: 22,
    tunnel2_username: '',
    snmp_v1_enabled: false,
    snmp_v2c_enabled: true,
    snmp_timeout_ms: 2000,
    snmp_retries: 1,
    ssh_secret_configured: true,
    telnet_secret_configured: false,
    tunnel1_secret_configured: false,
    tunnel2_secret_configured: false,
    snmp_ro_secret_configured: true,
    remark: '',
    created_at: '2026-07-17T00:00:00+00:00',
  },
  fact: null,
  recent_tasks: [],
  recent_collection: null,
  recent_errors: [],
  connection_commands: [],
  interfaces: [],
  optical_modules: [],
  lldp_neighbors: [],
  trackside_ap_business: [],
}

const editProfile = {
  device_uuid: 'device-1',
  name: 'MR2', system_name: 'MR-02', station: '车站 A', location: '', group_id: 1,
  device_vendor: 'H3C', device_type: 'AC', device_role: 'AC',
  device_category: 'NETWORK', device_subcategory: 'WIRELESS',
  primary_address: '192.0.2.12', backup_address: '',
  ssh_enabled: true, ssh_port: 22, ssh_username: 'admin', telnet_enabled: false, telnet_port: 23, telnet_username: '',
  tunnel_enabled: false, tunnel1_enabled: false, tunnel1_host: '', tunnel1_port: 22, tunnel1_username: '',
  tunnel2_enabled: false, tunnel2_host: '', tunnel2_port: 22, tunnel2_username: '',
  snmp_enabled: true, snmp_v1_enabled: false, snmp_v2c_enabled: true, snmp_port: 161, snmp_timeout_ms: 2000, snmp_retries: 1,
  https_port: 443, remark: '', ssh_secret_configured: true, telnet_secret_configured: false,
  tunnel1_secret_configured: false, tunnel2_secret_configured: false, snmp_ro_secret_configured: true,
}

function task(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: 'device-task-1',
    type: 'device_connection_test',
    name: '设备连接测试',
    status: 'PENDING',
    progress: 0,
    phase: '',
    stage: '',
    message: '等待执行',
    site_name: 'demo',
    owner: 'web_device_management',
    executor: 'local',
    source: 'local',
    device_id: 'device-1',
    device_name: 'MR2',
    agent: '',
    mr_name: '',
    session_id: '',
    mapping_state: '',
    created_time: '',
    started_time: '',
    finished_time: '',
    updated_time: '',
    duration_seconds: 0,
    error_code: '',
    error_summary: '',
    has_warning: false,
    snapshot_id: null,
    records_count: null,
    parser_version: '',
    module: 'devices',
    artifact_download: null,
    ...overrides,
  }
}

async function renderView(stubDataTable = false): Promise<VueWrapper> {
  const wrapper = mount(DeviceManagementView, {
    attachTo: document.body,
    global: {
      directives: { loading: () => undefined },
      stubs: stubDataTable ? { ...elementStubs, NcDataTable: tableStub } : elementStubs,
    },
  })
  await flushPromises()
  return wrapper
}

async function openEdit(wrapper: VueWrapper): Promise<void> {
  await wrapper.get('[data-testid="select-first-device"]').trigger('click')
  const button = wrapper.findAll('button').find((item) => item.text() === '编辑' && item.attributes('disabled') === undefined)
  expect(button).toBeTruthy()
  await button!.trigger('click')
  await flushPromises()
  expect(mocks.getDeviceEditProfile).toHaveBeenCalledWith('device-1', expect.any(AbortSignal))
  expect(wrapper.find('[data-testid="device-save"]').exists()).toBe(true)
}

const passthrough = defineComponent({
  inheritAttrs: false,
  setup(_props, { slots }) {
    const attrs = useAttrs()
    return () => h('div', attrs, slots.default?.())
  },
})

const dropdownStub = defineComponent({
  setup(_props, { slots }) {
    return () => h('div', [slots.default?.(), slots.dropdown?.()])
  },
})

const buttonStub = defineComponent({
  inheritAttrs: false,
  props: { disabled: Boolean, loading: Boolean },
  emits: ['click'],
  setup(props, { attrs, emit, slots }) {
    return () => h('button', {
      ...attrs,
      disabled: props.disabled || props.loading,
      onClick: (event: Event) => emit('click', event),
    }, slots.default?.())
  },
})

const dropdownItemStub = defineComponent({
  inheritAttrs: false,
  props: { disabled: Boolean },
  emits: ['click'],
  setup(props, { attrs, emit, slots }) {
    return () => h('button', { ...attrs, disabled: props.disabled, onClick: (event: Event) => emit('click', event) }, slots.default?.())
  },
})

const inputStub = defineComponent({
  inheritAttrs: false,
  props: { modelValue: { type: [String, Number], default: '' }, disabled: Boolean },
  emits: ['update:modelValue'],
  setup(props, { attrs, emit, slots }) {
    return () => h('span', attrs, [h('input', {
      value: props.modelValue,
      disabled: props.disabled,
      onInput: (event: Event) => emit('update:modelValue', (event.target as HTMLInputElement).value),
    }), slots.suffix?.()])
  },
})

const selectStub = defineComponent({
  inheritAttrs: false,
  props: {
    modelValue: { type: [String, Number], default: '' },
    disabled: Boolean,
  },
  emits: ['update:modelValue', 'change'],
  setup(props, { attrs, emit, slots }) {
    return () => h('select', {
      ...attrs,
      value: props.modelValue,
      disabled: props.disabled,
      onChange: (event: Event) => {
        const value = (event.target as HTMLSelectElement).value
        emit('update:modelValue', value)
        emit('change', value)
      },
    }, slots.default?.())
  },
})

const optionStub = defineComponent({
  inheritAttrs: false,
  props: {
    label: { type: String, default: '' },
    value: { type: [String, Number], default: '' },
    disabled: Boolean,
  },
  setup(props, { attrs }) {
    return () => h('option', {
      ...attrs,
      label: props.label,
      value: props.value,
      disabled: props.disabled,
    }, props.label)
  },
})

const cascaderStub = defineComponent({
  name: 'ElCascaderStub',
  inheritAttrs: false,
  props: {
    modelValue: { type: Array, default: () => [] },
    options: { type: Array, default: () => [] },
  },
  emits: ['update:modelValue', 'change'],
  setup(_props, { attrs }) {
    return () => h('div', attrs)
  },
})

const checkboxStub = defineComponent({
  inheritAttrs: false,
  props: { modelValue: Boolean, disabled: Boolean },
  emits: ['update:modelValue', 'change'],
  setup(props, { attrs, emit, slots }) {
    return () => h('label', attrs, [
      h('input', {
        type: 'checkbox',
        checked: props.modelValue,
        disabled: props.disabled,
        onChange: (event: Event) => {
          const checked = (event.target as HTMLInputElement).checked
          emit('update:modelValue', checked)
          emit('change', checked)
        },
      }),
      slots.default?.(),
    ])
  },
})

const tableStub = defineComponent({
  inheritAttrs: false,
  props: { data: { type: Array, default: () => [] } },
  emits: ['selection-change'],
  setup(props, { attrs, emit, expose, slots }) {
    expose({ clearSelection: vi.fn(), toggleRowSelection: vi.fn() })
    return () => h('div', [
      props.data.length
        ? h('button', { 'data-testid': 'select-first-device', onClick: () => emit('selection-change', [props.data[0]]) }, '选择首台设备')
        : null,
      props.data.length > 1
        ? h('button', { 'data-testid': 'select-second-device', onClick: () => emit('selection-change', [props.data[1]]) }, '选择第二台设备')
        : null,
      slots.default?.(),
      attrs['table-id'] === 'device-connection-health-check-results'
        ? h('div', { 'data-testid': 'health-status-cells' }, props.data.flatMap((row) => slots['cell-health_status']?.({ row }) ?? []))
        : null,
      attrs['table-id'] === 'device-batch-refresh-results'
        ? h('div', { 'data-testid': 'batch-refresh-status-cells' }, props.data.flatMap((row) => slots['cell-status']?.({ row }) ?? []))
        : null,
    ])
  },
})

const dialogStub = defineComponent({
  props: { modelValue: Boolean },
  setup(props, { slots }) {
    return () => props.modelValue ? h('section', [slots.default?.(), slots.footer?.()]) : null
  },
})

const elementStubs: Record<string, Component | boolean> = {
  teleport: true,
  ElAlert: passthrough,
  ElButton: buttonStub,
  ElCascader: cascaderStub,
  ElCheckbox: checkboxStub,
  ElDescriptions: passthrough,
  ElDescriptionsItem: passthrough,
  ElDialog: dialogStub,
  ElDrawer: dialogStub,
  ElDropdown: dropdownStub,
  ElDropdownItem: dropdownItemStub,
  ElDropdownMenu: passthrough,
  ElEmpty: passthrough,
  ElForm: passthrough,
  ElFormItem: passthrough,
  ElInput: inputStub,
  ElInputNumber: inputStub,
  ElOption: optionStub,
  ElPagination: passthrough,
  ElSelect: selectStub,
  ElTabPane: passthrough,
  ElTabs: passthrough,
  ElTable: tableStub,
  ElTableColumn: true,
  ElTag: passthrough,
  ElTooltip: passthrough,
}

function notificationOptions(title: string): { message: VNode; [key: string]: unknown } {
  const call = [...mocks.notifications.mock.calls].reverse().find(([options]) => options?.title === title)
  expect(call).toBeTruthy()
  return call![0] as { message: VNode; [key: string]: unknown }
}

function notificationButtons(title: string): VNode[] {
  const message = notificationOptions(title).message
  const children = Array.isArray(message.children) ? message.children as VNode[] : []
  const actions = children.find((child) => child.props?.class === 'device-task-notification-actions')
  return actions && Array.isArray(actions.children) ? actions.children as VNode[] : []
}

beforeEach(() => {
  resetUserSelectedExportForTests()
  vi.clearAllMocks()
  mocks.chooseSavePath.mockReset()
  mocks.downloadBackendResource.mockReset()
  document.body.innerHTML = ''
  window.sessionStorage.clear()
  mocks.getActiveSite.mockResolvedValue({ site_id: 'test-site', display_name: '测试局点' })
  mocks.deviceQueryStore.activateSite.mockImplementation(() => ({
    search: '', group: '', vendor: '', device_type: '', connection_status: '', project_phase: 'all', work_scope_status: 'included', debugging_status: 'all',
    group_values: [], vendor_values: [], device_type_values: [],
    device_category_values: [], device_subcategory_values: [], connection_status_values: [],
    project_phase_values: [], work_scope_status_values: ['included'], debugging_status_values: [], sort_by: 'default',
    sort_order: 'asc', page: 1, page_size: 50,
  }))
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: mocks.clipboardWrite },
  })
  mocks.getDeviceGroupTotals.mockResolvedValue({ total: 1, ungrouped: 0 })
  mocks.listDeviceGroups.mockResolvedValue([{ id: 1, name: '车载 MR', device_count: 1 }])
  mocks.listDevices.mockResolvedValue({
    items: [listItem], groups: [{ id: 1, name: '车载 MR' }],
    categories: deviceCategories, classification_catalog: classificationCatalog,
    site_name: '测试局点', total: 1, page: 1, page_size: 50, total_pages: 1,
  })
  mocks.getDeviceEditProfile.mockResolvedValue(editProfile)
  mocks.revealDeviceCredential.mockResolvedValue({ device_uuid: 'device-1', credential_field: 'ssh_password', value: 'stored-ssh-password' })
  mocks.updateDevice.mockResolvedValue({ action: 'updated', device: detail.device })
  mocks.issueDeviceDeleteToken.mockResolvedValue({
    confirmation_token: 'delete-token-000000000000', device_uuids: ['device-1'], expires_at: '2026-12-04T03:00:00Z',
    devices: [{ device_uuid: 'device-1', name: listItem.name, primary_address: listItem.primary_address, history_counts: { tasks: 2, task_logs: 8, config_backups: 3, audit_records: 4 } }],
  })
  mocks.deleteDevices.mockResolvedValue({ deleted: 1, device_uuids: ['device-1'] })
  mocks.startBatchRefreshDetails.mockResolvedValue({
    action: 'batch_refresh_details',
    tasks: [],
    batch_id: 'batch-default',
    created_at: '',
    finished_at: '',
    terminal: true,
    summary: { total: 0, accepted: 0, reused: 0, rejected: 0, running: 0, completed: 0, partial_success: 0, failed: 0, cancelled: 0 },
    items: [],
  })
  mocks.startDeviceConnectionHealthCheck.mockResolvedValue({
    task_id: 'device-page-check-1', task_status: 'RUNNING', terminal: false,
    stage: 'connection', current: 0, total: 1, message: '正在测试连接',
    connection_timeout_seconds: 10, command_timeout_seconds: 120,
    summary: { total: 1, connection_success: 0, connection_failed: 0, health_success: 0, health_partial_success: 0, health_failed: 0, health_not_supported: 0, cancelled: 0 },
    items: [{ device_uuid: 'device-1', device_name: 'MR2', primary_address: '192.0.2.12', connection_status: 'RUNNING', connection: null, health_status: 'PENDING', health_state: 'UNKNOWN', profile_id: '', metrics: [], message: '' }],
  })
  mocks.getBatchRefresh.mockReset()
  mocks.startDeviceFormConnectionTest.mockResolvedValue({
    task_id: 'form-test-1', task_status: 'PENDING', device_uuid: 'device-1', protocol: 'SSH', success: null,
    result_status: '', failure_category: '', message: '等待执行', safe_message: '等待执行', method: '', host: '', port: null, latency_ms: null, elapsed_ms: null, tested_at: '', system_name: '',
    model: '', os_family: '', interface_count: null, error_type: '', suggestion: '', created_time: '', updated_time: '',
  })
  mocks.startDeviceDiagnosticDownload.mockResolvedValue({
    task_id: 'diagnostic-1',
    task_status: 'PENDING',
    action: 'device_diagnostic_download',
    artifact_id: '',
    available: false,
    sha256: '',
    size_bytes: 0,
    message: '等待生成诊断包',
  })
  mocks.startDeviceCsvExport.mockResolvedValue({
    task_id: 'device-csv-export-1',
    task_status: 'PENDING',
    action: 'export_csv',
    artifact_id: '',
    available: false,
    sha256: '',
    size_bytes: 0,
    row_count: 0,
    message: '等待导出',
  })
  mocks.startDeviceTemplateExport.mockResolvedValue({
    task_id: 'device-template-export-1',
    task_status: 'PENDING',
    action: 'export_template',
    artifact_id: '',
    available: false,
    sha256: '',
    size_bytes: 0,
    row_count: 0,
    message: '等待生成模板',
  })
  mocks.getDeviceExportTask.mockResolvedValue({
    task_id: 'device-csv-export-1',
    task_status: 'COMPLETED',
    action: 'export_csv',
    artifact_id: 'artifact-csv-1',
    available: true,
    sha256: 'a'.repeat(64),
    size_bytes: 128,
    row_count: 34,
    message: '设备表格完整性校验完成',
  })
  mocks.getDeviceConnectionTest.mockResolvedValue({
    task_id: 'form-test-1', task_status: 'COMPLETED', device_uuid: 'device-1', protocol: 'SSH', success: true,
    result_status: 'ok', failure_category: '', message: 'SSH 连接成功', safe_message: 'SSH 连接成功', method: 'primary_direct', host: '192.0.2.12', port: 22, latency_ms: 3, elapsed_ms: 3, tested_at: '2026-07-22T00:00:00Z', system_name: 'MR-02',
    model: '', os_family: '', interface_count: null, error_type: '', suggestion: '', created_time: '', updated_time: '',
  })
  mocks.getDeviceConnectionHealthCheck.mockResolvedValue({
    task_id: 'device-page-check-1', task_status: 'COMPLETED', terminal: true,
    stage: 'completed', current: 1, total: 1, message: '测试连接与健康检查已完成',
    connection_timeout_seconds: 10, command_timeout_seconds: 120,
    summary: { total: 1, connection_success: 1, connection_failed: 0, health_success: 1, health_partial_success: 0, health_failed: 0, health_not_supported: 0, cancelled: 0 },
    items: [{
      device_uuid: 'device-1', device_name: 'MR2', primary_address: '192.0.2.12', connection_status: 'SUCCESS',
      connection: { task_id: 'device-page-check-1:device-1', task_status: 'SUCCESS', device_uuid: 'device-1', protocol: 'SSH', success: true, result_status: 'ok', failure_category: '', error_code: '', summary: '', retryable: false, suggested_action: '', message: 'SSH 连接成功', safe_message: 'SSH 连接成功', method: 'primary_direct', host: '192.0.2.12', port: 22, latency_ms: 3, elapsed_ms: 3, tested_at: '', system_name: '', model: '', os_family: '', interface_count: null, error_type: '', suggestion: '', created_time: '', updated_time: '' },
      health_status: 'SUCCESS', health_state: 'OBSERVED', profile_id: 'h3c-comware', message: '',
      metrics: [{ code: 'uptime', label: '系统运行时间', status: 'OBSERVED', value: '3 days', message: '' }],
    }],
  })
  mocks.cancelDeviceConnectionHealthCheck.mockResolvedValue({
    task_id: 'device-page-check-1', task_status: 'CANCELLED', terminal: true,
    stage: 'cancelled', current: 0, total: 1, message: '已取消',
    connection_timeout_seconds: 10, command_timeout_seconds: 120,
    summary: { total: 1, connection_success: 0, connection_failed: 0, health_success: 0, health_partial_success: 0, health_failed: 0, health_not_supported: 0, cancelled: 1 },
    items: [{ device_uuid: 'device-1', device_name: 'MR2', primary_address: '192.0.2.12', connection_status: 'CANCELLED', connection: null, health_status: 'CANCELLED', health_state: 'UNKNOWN', profile_id: '', metrics: [], message: '已取消' }],
  })
  mocks.getExternalTerminalSettings.mockResolvedValue({
    terminal_type: 'securecrt',
    securecrt_path: 'C:/Tools/SecureCRT.exe',
    xshell_path: '',
    putty_path: '',
    pass_password: false,
  })
  mocks.getDeviceTerminalPreflight.mockResolvedValue({
    terminal_type: 'securecrt',
    launchable_devices: ['device-1'],
    skipped_devices: [],
  })
  mocks.launchExternalTerminals.mockResolvedValue({ success: 1, failed: 0, failures: [] })
  const store = reactive({
    tasks: [] as Array<Record<string, unknown>>,
    refresh: vi.fn(async () => undefined),
    acquirePolling: vi.fn(),
    releasePolling: vi.fn(),
  })
  mocks.taskStore = store
  mocks.chooseSavePath.mockResolvedValue({ cancelled: false, path: 'D:\\exports\\测试局点-设备表.csv' })
  mocks.downloadBackendResource.mockResolvedValue({ status: 'saved', capabilityId: '8a02d34f-ec8f-4c17-9a8a-b266bdf9e137' })
  mocks.openPath.mockResolvedValue({ success: true })
  mocks.showItemInFolder.mockResolvedValue({ success: true })
  mocks.openTaskWindow.mockResolvedValue({ success: true })
  Object.defineProperty(window, 'netconsoleDesktop', {
    configurable: true,
    value: { openTaskWindow: mocks.openTaskWindow },
  })
})

afterEach(() => {
  vi.useRealTimers()
})

describe('DeviceManagementView mounted interactions', () => {
  it('uses the SmartHub vendor, category and subcategory cascade', async () => {
    const wrapper = await renderView()
    await wrapper.findAll('button').find((button) => button.text() === '新建设备')!.trigger('click')
    await flushPromises()

    const cascade = wrapper.findComponent({ name: 'ElCascaderStub' })
    const options = cascade.props('options') as Array<{
      label: string
      children: Array<{ label: string; children: Array<{ label: string; disabled: boolean }> }>
    }>
    expect(options.map((vendor) => vendor.label)).toEqual(['新华三', '华为'])
    expect(options[0].children.map((category) => category.label)).toEqual(['网络设备', '服务器'])
    expect(options[0].children[1].children[0]).toEqual(expect.objectContaining({ label: 'H3C 服务器', disabled: true }))
    expect(cascade.props('modelValue')).toEqual(['H3C', 'NETWORK', 'SWITCH'])
    expect((wrapper.get('select[data-testid="device-role"]').element as HTMLSelectElement).value).toBe('SW')

    cascade.vm.$emit('update:modelValue', ['Huawei'])
    await flushPromises()
    expect(cascade.props('modelValue')).toEqual(['Huawei'])
    expect((wrapper.get('[data-testid="device-role"] input').element as HTMLInputElement).value).toBe('Other')

    cascade.vm.$emit('update:modelValue', ['H3C', 'NETWORK'])
    await flushPromises()
    expect(cascade.props('modelValue')).toEqual(['H3C', 'NETWORK'])
    expect((wrapper.get('[data-testid="device-role"] input').element as HTMLInputElement).value).toBe('Other')

    cascade.vm.$emit('update:modelValue', ['H3C', 'NETWORK', 'WIRELESS'])
    await flushPromises()
    const role = wrapper.get('select[data-testid="device-role"]')
    expect(role.text()).toContain('AC')
    expect(role.text()).toContain('Cloud-AP')
    expect(role.text()).toContain('FAT-AP')
  })

  it('rehydrates the existing classification when editing a device', async () => {
    const wrapper = await renderView()
    await openEdit(wrapper)

    expect(wrapper.findComponent({ name: 'ElCascaderStub' }).props('modelValue')).toEqual(['H3C', 'NETWORK', 'WIRELESS'])
    expect((wrapper.get('select[data-testid="device-role"]').element as HTMLSelectElement).value).toBe('AC')
  })

  it('shows server group totals independently of the current page', async () => {
    mocks.listDeviceGroups.mockResolvedValue([{ id: 1, name: '车载 MR', device_count: 42 }])
    const wrapper = await renderView()
    expect(wrapper.get('.device-groups').text()).toContain('车载 MR (42)')
    expect(mocks.listDeviceGroups).toHaveBeenCalled()
  })

  it('reloads server totals when the active site changes', async () => {
    const wrapper = await renderView()
    expect(wrapper.get('.device-groups').text()).toContain('全部设备 (1)')
    mocks.getActiveSite.mockResolvedValue({ site_id: 'other-site', display_name: '其他局点' })
    mocks.getDeviceGroupTotals.mockResolvedValue({ total: 7, ungrouped: 3 })
    window.dispatchEvent(new CustomEvent('netconsole:current-site-changed'))
    await flushPromises()
    expect(wrapper.get('.device-groups').text()).toContain('全部设备 (7)')
    expect(wrapper.get('.device-groups').text()).toContain('未分组 (3)')
  })

  it('restores classification filters from the newly active Site only', async () => {
    mocks.deviceQueryStore.activateSite.mockImplementation((siteId?: string): DeviceManagementQueryState => ({
      search: '', group: '', vendor: '', device_type: '', connection_status: '', project_phase: 'all', work_scope_status: 'included', debugging_status: 'all',
      group_values: [], vendor_values: [], device_type_values: [],
      device_category_values: siteId === 'other-site' ? ['NETWORK'] : ['SERVER'],
      device_subcategory_values: siteId === 'other-site' ? ['SWITCH'] : ['H3C_SERVER'],
      connection_status_values: [], project_phase_values: [], work_scope_status_values: ['included'], debugging_status_values: [],
      sort_by: 'default', sort_order: 'asc', page: 1, page_size: 50,
    }))
    const wrapper = await renderView()
    expect(mocks.listDevices).toHaveBeenLastCalledWith(expect.objectContaining({
      device_category_values: ['SERVER'],
      device_subcategory_values: ['H3C_SERVER'],
    }), expect.any(AbortSignal))

    mocks.getActiveSite.mockResolvedValue({ site_id: 'other-site', display_name: '其他局点' })
    window.dispatchEvent(new CustomEvent('netconsole:current-site-changed'))
    await flushPromises()

    expect(mocks.listDevices).toHaveBeenLastCalledWith(expect.objectContaining({
      device_category_values: ['NETWORK'],
      device_subcategory_values: ['SWITCH'],
    }), expect.any(AbortSignal))
  })

  it('clears the old inventory on site switch and ignores its late response', async () => {
    const wrapper = await renderView()
    let resolveOld!: (value: unknown) => void
    let resolveNew!: (value: unknown) => void
    mocks.listDevices
      .mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
      .mockImplementationOnce(() => new Promise(resolve => { resolveNew = resolve }))
    await wrapper.findAll('.device-groups > button').find(button => button.text().startsWith('车载 MR'))!.trigger('click')
    const oldSignal = mocks.listDevices.mock.calls.at(-1)?.[1] as AbortSignal

    window.dispatchEvent(new CustomEvent('netconsole:current-site-changed', { detail: { siteId: 'site-b' } }))
    await flushPromises()
    expect(oldSignal.aborted).toBe(true)
    expect(wrapper.find('[data-testid="select-first-device"]').exists()).toBe(false)

    const page = { groups: [], total: 1, page: 1, page_size: 50, total_pages: 1 }
    resolveNew({ ...page, items: [{ ...listItem, device_uuid: 'device-b', name: 'Site B' }] })
    await flushPromises()
    resolveOld({ ...page, items: [listItem] })
    await flushPromises()
    expect(wrapper.findComponent(tableStub).props('data')).toEqual([
      expect.objectContaining({ device_uuid: 'device-b', name: 'Site B' }),
    ])
  })

  it('ignores a stale response after switching group', async () => {
    const wrapper = await renderView()
    let resolveOld!: (value: unknown) => void
    const old = new Promise((resolve) => { resolveOld = resolve })
    mocks.listDevices.mockImplementationOnce(() => old)
    const buttons = wrapper.findAll('.device-groups > button')
    await buttons.find((button) => button.text().startsWith('车载 MR'))!.trigger('click')
    const previous = mocks.listDevices.mock.calls.at(-1)?.[1] as AbortSignal
    await buttons.find((button) => button.text().startsWith('全部设备'))!.trigger('click')
    expect(previous.aborted).toBe(true)
    await flushPromises()
    resolveOld({ items: [], groups: [], site_name: '旧结果', total: 0, page: 1, page_size: 50, total_pages: 1 })
    await flushPromises()
    expect(wrapper.get('.device-groups').text()).toContain('车载 MR')
    expect(wrapper.find('[data-testid="select-first-device"]').exists()).toBe(true)
  })

  it('queries the selected group and returns to all devices', async () => {
    const wrapper = await renderView()
    const buttons = wrapper.findAll('.device-groups > button')
    await buttons.find((button) => button.text().startsWith('车载 MR'))!.trigger('click')
    await flushPromises()
    expect(mocks.listDevices).toHaveBeenLastCalledWith(expect.objectContaining({ group_values: ['1'], page: 1 }), expect.any(AbortSignal))
    const calls = mocks.listDevices.mock.calls.length
    await wrapper.get('.device-groups [aria-expanded="true"]').trigger('click')
    expect(wrapper.get('.device-groups').classes()).toContain('is-collapsed')
    expect(wrapper.findAll('.device-groups > button')).toHaveLength(0)
    await wrapper.get('.device-groups [aria-expanded="false"]').trigger('click')
    expect(wrapper.get('.device-groups > button[aria-pressed="true"]').text()).toContain('车载 MR')
    expect(mocks.listDevices).toHaveBeenCalledTimes(calls)
    await wrapper.findAll('.device-groups > button').find((button) => button.text().startsWith('全部设备'))!.trigger('click')
    await flushPromises()
    expect(mocks.listDevices).toHaveBeenLastCalledWith(expect.objectContaining({ group_values: [], page: 1 }), expect.any(AbortSignal))
  })

  it('submits the merged connection gate, polls health after connection and renders observed metrics', async () => {
    vi.useFakeTimers()
    const wrapper = await renderView()
    await wrapper.get('[data-testid="select-first-device"]').trigger('click')
    const testButton = wrapper.findAll('button').find((button) => button.text() === '测试连接')
    expect(testButton).toBeTruthy()

    await testButton!.trigger('click')
    await flushPromises()
    expect(mocks.startDeviceConnectionHealthCheck).toHaveBeenCalledWith(['device-1'])

    await vi.advanceTimersByTimeAsync(800)
    await flushPromises()
    expect(mocks.getDeviceConnectionHealthCheck).toHaveBeenCalledWith('device-page-check-1')
    expect(wrapper.text()).toContain('连接成功 1')
    expect(wrapper.text()).toContain('系统运行时间')
    expect(wrapper.text()).toContain('3 days')
    expect(testButton!.attributes('disabled')).toBeUndefined()
  })

  it('shows a failed health check separately from a successful connection', async () => {
    vi.useFakeTimers()
    const completed = await mocks.getDeviceConnectionHealthCheck()
    mocks.getDeviceConnectionHealthCheck.mockResolvedValueOnce({
      ...completed,
      summary: { ...completed.summary, health_success: 0, health_failed: 1 },
      items: [{ ...completed.items[0], health_status: 'FAILED' }],
    })
    const wrapper = await renderView(true)
    await wrapper.get('[data-testid="select-first-device"]').trigger('click')
    const testButton = wrapper.findAll('button').find((button) => button.text() === '测试连接')
    await testButton!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="health-status-cells"]').text()).toBe('等待中')

    await vi.advanceTimersByTimeAsync(800)
    await flushPromises()
    expect(wrapper.text()).toContain('连接成功 1')
    expect(wrapper.text()).toContain('健康失败 1')
    expect(wrapper.get('[data-testid="health-status-cells"]').text()).toBe('失败')
  })

  it('discards a pending connection check response when the active site changes', async () => {
    vi.useFakeTimers()
    const response = await mocks.startDeviceConnectionHealthCheck()
    let finish!: (value: typeof response) => void
    mocks.startDeviceConnectionHealthCheck.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = await renderView()
    await wrapper.get('[data-testid="select-first-device"]').trigger('click')
    const button = wrapper.findAll('button').find(candidate => candidate.text() === '测试连接')!
    await button.trigger('click')
    window.dispatchEvent(new CustomEvent('netconsole:current-site-changed', { detail: { siteId: 'site-b' } }))
    await flushPromises()
    finish(response)
    await flushPromises()
    await vi.advanceTimersByTimeAsync(800)
    expect(mocks.getDeviceConnectionHealthCheck).not.toHaveBeenCalled()
  })

  it('cancels an active merged check and clears the submitting state on a terminal response', async () => {
    const wrapper = await renderView()
    await wrapper.get('[data-testid="select-first-device"]').trigger('click')
    const testButton = wrapper.findAll('button').find((button) => button.text() === '测试连接')
    await testButton!.trigger('click')
    await flushPromises()

    const cancelButton = wrapper.findAll('button').find((button) => button.text() === '取消')
    expect(cancelButton).toBeTruthy()
    await cancelButton!.trigger('click')
    await flushPromises()

    expect(mocks.cancelDeviceConnectionHealthCheck).toHaveBeenCalledWith('device-page-check-1')
    expect(wrapper.text()).toContain('已取消')
    expect(wrapper.findAll('button').find((button) => button.text() === '取消')).toBeUndefined()
    expect(testButton!.attributes('disabled')).toBeUndefined()
  })

  it('queries and exports the same left-tree group and connection-status filters', async () => {
    vi.useFakeTimers()
    const wrapper = await renderView()
    const pick = async (placeholder: string, values: string[]) => {
      const control = wrapper.findAllComponents(NcMultiValueFilter).find((candidate) => candidate.props('placeholder') === placeholder)
      expect(control).toBeTruthy()
      control!.vm.$emit('update:modelValue', values)
      control!.vm.$emit('change', values)
      await flushPromises()
    }

    await wrapper.findAll('.device-groups > button').find((button) => button.text().startsWith('车载 MR'))!.trigger('click')
    await flushPromises()
    await pick('全部连接状态', ['REACHABLE', 'UNREACHABLE'])
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(mocks.listDevices).toHaveBeenLastCalledWith(expect.objectContaining({
      group_values: ['1'],
      connection_status_values: ['REACHABLE', 'UNREACHABLE'],
      work_scope_status_values: ['included'],
    }), expect.any(AbortSignal))

    mocks.chooseSavePath.mockResolvedValueOnce({ cancelled: false, path: 'D:\\exports\\filtered.csv' })
    await wrapper.get('[data-testid="device-export-csv-no-credentials"]').trigger('click')
    await wrapper.get('[data-testid="confirm-device-export-scope"]').trigger('click')
    await flushPromises()
    expect(mocks.startDeviceCsvExport).toHaveBeenCalledWith(expect.objectContaining({
      group_values: ['1'],
      connection_status_values: ['REACHABLE', 'UNREACHABLE'],
      work_scope_status_values: ['included'],
      export_scope: 'filtered_all',
    }))
  })

  it('keeps engineering work scope out of the device asset maintenance menu', async () => {
    const wrapper = await renderView()
    await wrapper.get('[data-testid="select-first-device"]').trigger('click')
    const button = wrapper.findAll('button').find(
      (item) => item.text() === '设置当前工作状态' && item.attributes('disabled') === undefined,
    )
    expect(button).toBeUndefined()
    expect(wrapper.text()).not.toContain('投运状态')
    expect(wrapper.text()).not.toContain('暂停使用')
  })

  it('shows the structured database message without rendering an empty result', async () => {
    mocks.listDevices.mockRejectedValueOnce(
      new Error('设备数据库升级未完成，请重启后端或查看数据库迁移日志。'),
    )

    const wrapper = await renderView()

    expect(wrapper.get('.state-alert').attributes('title')).toBe(
      '设备数据库升级未完成，请重启后端或查看数据库迁移日志。',
    )
    expect(wrapper.find('.device-table-host .el-empty').exists()).toBe(false)
  })

  it.each([
    {
      name: 'transport interruption',
      error: new ApiRequestError('Backend 连接中断，请重试。', 0, 'BACKEND_CONNECTION_INTERRUPTED'),
      message: 'Backend 连接中断，请重试。',
    },
    {
      name: 'device database unavailable',
      error: new ApiRequestError('Backend 连接中断，请重试。', 503, 'DEVICE_DATABASE_UNAVAILABLE'),
      message: '设备数据暂时不可读，请查看日志后重试。',
    },
    {
      name: 'other HTTP 503',
      error: new ApiRequestError('Backend 连接中断，请重试。', 503, 'DEVICE_QUERY_UNAVAILABLE'),
      message: 'Backend 已连接，但当前业务服务暂不可用。',
    },
  ])('classifies $name device list failures', async ({ error, message }) => {
    mocks.listDevices.mockRejectedValueOnce(error)

    const wrapper = await renderView()

    expect(wrapper.get('.state-alert').attributes('title')).toBe(message)
    expect(wrapper.find('.device-table-host .el-empty').exists()).toBe(false)
  })

  it('provides permanent deletion through the shared typed context menu and refreshes the inventory', async () => {
    const wrapper = await renderView()
    const deviceTable = wrapper.findComponent(NcDataTable) as unknown as VueWrapper
    const items = (deviceTable.vm.$props as unknown as { contextMenuItems: Array<{
      key: string
      label: string
      action: (context: { row: typeof listItem; rowIndex: number; columnKey: string; cellValue: unknown }) => void | Promise<void>
      disabled?: boolean
      danger?: boolean
    }> }).contextMenuItems

    expect(items.map((item) => item.label)).toEqual([
      '设备档案',
      '设置当前工作状态',
      '编辑',
      '复制设备',
      '内置控制台',
      '文件管理',
      '外部终端',
      '检查光模块历史后删除',
      '永久删除设备',
    ])
    expect(items.find((item) => item.key === 'edit')?.disabled).toBe(false)
    expect(items.find((item) => item.key === 'internal-console')?.disabled).toBe(false)
    expect(items.find((item) => item.key === 'external-terminal')?.disabled).toBe(false)
    const deletion = items.find((item) => item.key === 'delete-device')!
    expect(deletion.danger).toBe(true)
    await deletion.action({ row: listItem, rowIndex: 0, columnKey: 'actions', cellValue: undefined })
    await flushPromises()
    expect(mocks.issueDeviceDeleteToken).toHaveBeenCalledWith(['device-1'])
    expect(mocks.deleteDevices).toHaveBeenCalledWith(['device-1'], 'delete-token-000000000000')
    expect(mocks.messages.success).toHaveBeenCalledWith('设备已永久删除')

    expect(items.some((item) => item.key.startsWith('copy-'))).toBe(false)
  })

  it('cancels a pending deletion when the site context changes', async () => {
    let releaseToken!: (value: unknown) => void
    mocks.issueDeviceDeleteToken.mockReturnValueOnce(new Promise(resolve => { releaseToken = resolve }))
    const wrapper = await renderView()
    const table = wrapper.findComponent(NcDataTable) as unknown as VueWrapper
    const items = (table.vm.$props as unknown as { contextMenuItems: Array<{
      key: string
      action: (context: { row: typeof listItem; rowIndex: number; columnKey: string; cellValue: unknown }) => void | Promise<void>
    }> }).contextMenuItems
    void items.find(item => item.key === 'delete-device')!.action({ row: listItem, rowIndex: 0, columnKey: 'actions', cellValue: undefined })
    await flushPromises()
    window.dispatchEvent(new CustomEvent(SITE_CONTEXT_CHANGED_EVENT, { detail: { siteId: 'other-site' } }))
    releaseToken({ confirmation_token: 'stale-delete-token', device_uuids: ['device-1'], expires_at: '2026-12-04T03:00:00Z' })
    await flushPromises()
    expect(mocks.deleteDevices).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('closes an open import preview and ignores its late response after a site switch', async () => {
    let releasePreview!: (value: unknown) => void
    mocks.previewDeviceImport.mockReturnValueOnce(new Promise(resolve => { releasePreview = resolve }))
    const wrapper = await renderView()
    await wrapper.findAll('button').find(button => button.text() === '导入')!.trigger('click')
    const fileInput = wrapper.find<HTMLInputElement>('input[type="file"]')
    Object.defineProperty(fileInput.element, 'files', { configurable: true, value: [new File(['name'], 'devices.csv', { type: 'text/csv' })] })
    await fileInput.element.dispatchEvent(new Event('change'))
    await flushPromises()
    expect(mocks.previewDeviceImport).toHaveBeenCalledOnce()
    window.dispatchEvent(new CustomEvent(SITE_CONTEXT_CHANGED_EVENT, { detail: { siteId: 'other-site' } }))
    releasePreview({ source_name: 'stale.csv', detected_encoding: 'utf-8', source_sha256: 'a'.repeat(64), total_rows: 1, valid_rows: 1, invalid_rows: 0, vendor_summary: {}, collection_supported_rows: 1, collection_unsupported_rows: 0, create_count: 1, update_count: 0, unchanged_count: 0, not_found_count: 0, conflict_count: 0, has_hard_errors: false, warnings: [], errors: [], rows: [] })
    await flushPromises()
    expect(wrapper.text()).not.toContain('stale.csv')
    expect(wrapper.find('input[type="file"]').exists()).toBe(false)
    expect(mocks.confirmDeviceImport).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('checks optical history explicitly without falling back to permanent deletion', async () => {
    const wrapper = await renderView()
    const table = wrapper.findComponent(NcDataTable) as unknown as VueWrapper
    const { contextMenuItems: menu } = table.vm.$props as {
      contextMenuItems: readonly NcDataTableContextMenuItem<typeof listItem>[]
    }
    const guarded = menu.find((item) => item.key === 'delete-device-check-optics')!
    const ctx = { row: listItem, rowIndex: 0, columnKey: 'actions', cellValue: undefined }
    mocks.issueDeviceDeleteToken.mockRejectedValueOnce(new ApiRequestError(
      '发现现存设备光模块历史，已阻止删除', 409, 'DEVICE_DELETE_OPTICAL_HISTORY_AT_RISK',
    ))
    await guarded.action?.(ctx)
    await flushPromises()
    expect(mocks.issueDeviceDeleteToken).toHaveBeenCalledExactlyOnceWith(['device-1'], true)
    expect(mocks.deleteDevices).not.toHaveBeenCalled()
    expect(mocks.messages.error).toHaveBeenCalledWith('发现现存设备光模块历史，已阻止删除')
    await guarded.action?.(ctx)
    await flushPromises()
    expect(mocks.deleteDevices).toHaveBeenCalledExactlyOnceWith(['device-1'], 'delete-token-000000000000', true)
  })

  it('deletes a multi-selection and presents per-device results', async () => {
    const secondRow = { ...listItem, device_uuid: 'device-2', name: 'MR3', primary_address: '10.0.0.2' }
    mocks.listDevices.mockResolvedValue({
      items: [listItem, secondRow], groups: [{ id: 1, name: '车载 MR' }],
      categories: deviceCategories, classification_catalog: classificationCatalog,
      site_name: '测试局点', total: 2, page: 1, page_size: 50, total_pages: 1,
    })
    mocks.issueDeviceDeleteToken.mockResolvedValueOnce({
      confirmation_token: 'batch-delete-token-000000', device_uuids: ['device-1', secondRow.device_uuid], expires_at: '2026-12-04T03:00:00Z',
      history_counts: { tasks: 4, task_logs: 20, config_backups: 3, audit_records: 8 },
    })
    mocks.deleteDevices.mockResolvedValueOnce({
      deleted: 1,
      device_uuids: ['device-1'],
      results: [
        { device_uuid: 'device-1', name: listItem.name, primary_address: listItem.primary_address, status: 'deleted', message: '设备主体已删除' },
        { device_uuid: secondRow.device_uuid, name: secondRow.name, primary_address: secondRow.primary_address, status: 'failed', message: '并发修改，请重试' },
      ],
    })
    const wrapper = await renderView()
    wrapper.findComponent(tableStub).vm.$emit('selection-change', [listItem, secondRow])
    await flushPromises()
    const button = wrapper.findAll('button').find(candidate => candidate.text() === '永久删除' && candidate.attributes('disabled') === undefined)
    expect(button).toBeTruthy()
    await button!.trigger('click')
    await flushPromises()

    expect(mocks.issueDeviceDeleteToken).toHaveBeenCalledWith(['device-1', secondRow.device_uuid])
    expect(mocks.deleteDevices).toHaveBeenCalledWith(['device-1', secondRow.device_uuid], 'batch-delete-token-000000')
    expect(wrapper.text()).toContain('设备名称管理 IP结果说明')
    expect(wrapper.text()).toContain('并发修改，请重试')
    expect(mocks.messages.warning).toHaveBeenCalledWith('删除完成：成功 1，失败 1')
  })

  it('preflights and launches a context-menu terminal target once through the shared launcher', async () => {
    const wrapper = await renderView()
    const deviceTable = wrapper.findComponent(NcDataTable) as unknown as VueWrapper
    const items = (deviceTable.vm.$props as unknown as { contextMenuItems: Array<{
      key: string
      action: (context: { row: typeof listItem; rowIndex: number; columnKey: string; cellValue: unknown }) => void | Promise<void>
    }> }).contextMenuItems

    await items.find((item) => item.key === 'external-terminal')!.action({
      row: listItem,
      rowIndex: 0,
      columnKey: 'name',
      cellValue: listItem.name,
    })
    await flushPromises()

    expect(mocks.getExternalTerminalSettings).toHaveBeenCalledTimes(1)
    expect(mocks.getDeviceTerminalPreflight).toHaveBeenCalledTimes(1)
    expect(mocks.getDeviceTerminalPreflight).toHaveBeenCalledWith(['device-1'], 'securecrt')

    await (wrapper.vm as unknown as { launchTerminalTargets: () => Promise<void> }).launchTerminalTargets()
    expect(mocks.launchExternalTerminals).toHaveBeenCalledTimes(1)
    expect(mocks.launchExternalTerminals).toHaveBeenCalledWith(['device-1'], 'securecrt', '')
    expect(mocks.messages.success).toHaveBeenCalledWith('已启动 1 个外部终端')
  })

  it('ignores stale edit profile responses and keeps save/test bound to the editing UUID', async () => {
    let resolveFirst!: (value: typeof editProfile) => void
    let resolveSecond!: (value: typeof editProfile) => void
    const firstProfile = new Promise<typeof editProfile>((resolve) => { resolveFirst = resolve })
    const secondProfile = new Promise<typeof editProfile>((resolve) => { resolveSecond = resolve })
    const secondRow = { ...listItem, device_uuid: 'device-2', name: 'MR3' }
    mocks.listDevices.mockResolvedValue({ items: [listItem, secondRow], groups: [{ id: 1, name: '车载 MR' }], total: 2, page: 1, page_size: 50, total_pages: 1 })
    mocks.getDeviceEditProfile
      .mockImplementationOnce(() => firstProfile)
      .mockImplementationOnce(() => secondProfile)

    const wrapper = await renderView()
    await wrapper.get('[data-testid="select-first-device"]').trigger('click')
    await wrapper.findAll('button').find((item) => item.text() === '编辑' && item.attributes('disabled') === undefined)!.trigger('click')
    await wrapper.get('[data-testid="select-second-device"]').trigger('click')
    await wrapper.findAll('button').find((item) => item.text() === '编辑' && item.attributes('disabled') === undefined)!.trigger('click')

    expect(mocks.getDeviceEditProfile).toHaveBeenCalledTimes(2)
    expect(mocks.getDeviceEditProfile.mock.calls[0][1].aborted).toBe(true)
    resolveSecond({ ...editProfile, device_uuid: 'device-2', name: 'MR3' })
    await flushPromises()
    expect((wrapper.get('[data-testid="device-name"] input').element as HTMLInputElement).value).toBe('MR3')

    await wrapper.get('[data-testid="device-save"]').trigger('click')
    await flushPromises()
    expect(mocks.updateDevice).toHaveBeenCalledWith('device-2', expect.objectContaining({ name: 'MR3' }))

    resolveFirst({ ...editProfile, device_uuid: 'device-1', name: '旧设备' })
    await flushPromises()
    expect(mocks.updateDevice).toHaveBeenCalledWith('device-2', expect.objectContaining({ name: 'MR3' }))
  })

  it('saves an edit and reports backend validation and write failures', async () => {
    const wrapper = await renderView()
    await openEdit(wrapper)
    await wrapper.get('[data-testid="device-name"] input').setValue('MR2-已保存')
    await wrapper.get('[data-testid="device-save"]').trigger('click')
    await flushPromises()

    expect(mocks.updateDevice).toHaveBeenCalledWith('device-1', expect.objectContaining({ name: 'MR2-已保存' }))
    expect(mocks.messages.success).toHaveBeenCalledWith('设备已保存')

    mocks.updateDevice.mockRejectedValueOnce(new Error('主地址格式无效'))
    const failed = await renderView()
    await openEdit(failed)
    await failed.get('[data-testid="device-address"] input').setValue('not-an-address')
    await failed.get('[data-testid="device-save"]').trigger('click')
    await flushPromises()

    expect(mocks.updateDevice).toHaveBeenCalledWith('device-1', expect.objectContaining({ primary_address: 'not-an-address' }))
    expect(mocks.messages.error).toHaveBeenCalledWith('主地址格式无效')
    failed.unmount()

    mocks.updateDevice.mockRejectedValueOnce(new Error('设备数据库写入失败'))
    const writeFailed = await renderView()
    await openEdit(writeFailed)
    await writeFailed.get('[data-testid="device-save"]').trigger('click')
    await flushPromises()

    expect(mocks.messages.error).toHaveBeenCalledWith('设备数据库写入失败')
    writeFailed.unmount()
  })

  it('closes an open device editor when the active site changes', async () => {
    const wrapper = await renderView()
    await openEdit(wrapper)
    expect(wrapper.find('[data-testid="device-save"]').exists()).toBe(true)

    window.dispatchEvent(new CustomEvent(SITE_CONTEXT_CHANGED_EVENT, {
      detail: { siteId: 'site-2' },
    }))
    await flushPromises()

    expect(wrapper.find('[data-testid="device-save"]').exists()).toBe(false)
    expect(mocks.updateDevice).not.toHaveBeenCalled()
  })

  it.each([
    ['unchanged', '', false, ''],
    ['replaced', 'replacement-secret', false, 'replacement-secret'],
    ['cleared', '', true, undefined],
  ])('submits credential state %s without echoing an existing secret', async (_state, input, clear, expected) => {
    const wrapper = await renderView()
    await openEdit(wrapper)
    if (input) await wrapper.get('[data-testid="ssh-password"] input').setValue(input)
    if (clear) await wrapper.get('[data-testid="ssh-clear"] input').setValue(true)
    await wrapper.get('[data-testid="device-save"]').trigger('click')
    await flushPromises()

    const payload = mocks.updateDevice.mock.calls[0][1]
    expect(payload.ssh_password).toBe(expected)
    expect(payload.clear_secret_fields || []).toEqual(clear ? ['ssh_password'] : [])
    expect(JSON.stringify(payload)).not.toContain('secret-password')
  })

  it('reveals one saved credential on explicit desktop action and clears it from memory on close', async () => {
    const wrapper = await renderView()
    await openEdit(wrapper)

    expect((wrapper.get('[data-testid="ssh-password"] input').element as HTMLInputElement).value).toBe('')
    await wrapper.get('[data-testid="ssh-reveal"]').trigger('click')
    await flushPromises()

    expect(mocks.revealDeviceCredential).toHaveBeenCalledWith('device-1', 'ssh_password')
    expect((wrapper.get('[data-testid="ssh-password"] input').element as HTMLInputElement).value).toBe('stored-ssh-password')

    await wrapper.get('[data-testid="device-form-cancel"]').trigger('click')
    await flushPromises()
    await openEdit(wrapper)
    expect((wrapper.get('[data-testid="ssh-password"] input').element as HTMLInputElement).value).toBe('')

    await wrapper.get('[data-testid="ssh-reveal"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="ssh-password"] input').setValue('replacement-password')
    await wrapper.get('[data-testid="device-save"]').trigger('click')
    await flushPromises()
    expect(mocks.updateDevice).toHaveBeenCalledWith('device-1', expect.objectContaining({ ssh_password: 'replacement-password' }))
  })

  it('submits form testing without saving, tracks its result, and keeps a task-window entry', async () => {
    const wrapper = await renderView()
    await openEdit(wrapper)
    await wrapper.get('[data-testid="ssh-password"] input').setValue('ephemeral-form-secret')
    mocks.taskStore!.refresh.mockImplementation(async () => {
      mocks.taskStore!.tasks = [task({ id: 'form-test-1' })]
    })

    await wrapper.get('[data-testid="form-connection-test"]').trigger('click')
    await flushPromises()

    expect(mocks.startDeviceFormConnectionTest).toHaveBeenCalledWith(expect.objectContaining({
      device_uuid: 'device-1', protocol: 'SSH', ssh_password: 'ephemeral-form-secret',
    }))
    expect(mocks.updateDevice).not.toHaveBeenCalled()
    expect(mocks.openTaskWindow).not.toHaveBeenCalled()
    expect((wrapper.get('[data-testid="form-connection-test"]').element as HTMLButtonElement).disabled).toBe(true)

    mocks.taskStore!.tasks = [task({ id: 'form-test-1', status: 'COMPLETED', updated_time: 'done' })]
    await flushPromises()
    expect(mocks.getDeviceConnectionTest).toHaveBeenCalledWith('form-test-1')
    expect(mocks.messages.success).toHaveBeenCalledWith('SSH 连接成功')
    await wrapper.get('[data-testid="form-connection-task"]').trigger('click')
    expect(mocks.openTaskWindow).toHaveBeenCalledWith(expect.objectContaining({ taskId: 'form-test-1', module: 'devices' }))

    await wrapper.get('[data-testid="device-form-cancel"]').trigger('click')
    await flushPromises()
    await openEdit(wrapper)
    expect((wrapper.get('[data-testid="ssh-password"] input').element as HTMLInputElement).value).toBe('')
  })

  it('enables SSH form testing only when the current form has usable authentication', async () => {
    const edited = await renderView()
    await openEdit(edited)
    expect((edited.get('[data-testid="form-connection-test"]').element as HTMLButtonElement).disabled).toBe(false)

    await edited.get('[data-testid="ssh-clear"] input').setValue(true)
    await flushPromises()
    expect((edited.get('[data-testid="form-connection-test"]').element as HTMLButtonElement).disabled).toBe(true)
    expect(edited.get('[data-testid="form-connection-disabled-reason"]').text()).toContain('请输入 SSH 密码')
    edited.unmount()

    const created = await renderView()
    await created.findAll('button').find((button) => button.text() === '新建设备')!.trigger('click')
    await created.get('[data-testid="device-address"] input').setValue('192.0.2.88')
    await created.get('[data-testid="ssh-username"] input').setValue('admin')
    await flushPromises()
    expect(created.get('[data-testid="form-connection-disabled-reason"]').text()).toContain('缺少认证信息')

    await created.get('[data-testid="ssh-password"] input').setValue('temporary-secret')
    await flushPromises()
    expect((created.get('[data-testid="form-connection-test"]').element as HTMLButtonElement).disabled).toBe(false)

    await created.get('[data-testid="ssh-port"] input').setValue('0')
    await flushPromises()
    expect(created.get('[data-testid="form-connection-disabled-reason"]').text()).toContain('有效的 SSH 端口')

    await created.get('[data-testid="ssh-enabled"] input').setValue(false)
    await flushPromises()
    expect((created.get('[data-testid="form-connection-test"]').element as HTMLButtonElement).disabled).toBe(true)
    created.unmount()
  })

  it('keeps task submission successful when task refresh fails', async () => {
    const wrapper = await renderView()
    await openEdit(wrapper)
    mocks.taskStore!.refresh.mockRejectedValueOnce(new Error('task store unavailable'))

    await wrapper.get('[data-testid="form-connection-test"]').trigger('click')
    await flushPromises()

    expect(mocks.startDeviceFormConnectionTest).toHaveBeenCalled()
    expect(mocks.messages.warning).toHaveBeenCalledWith('连接测试任务已提交，但任务状态刷新失败；可使用“打开任务中心”继续查看')
    expect(mocks.messages.error).not.toHaveBeenCalledWith('表单连接测试任务提交失败')
    expect(mocks.messages.success).not.toHaveBeenCalledWith('SSH 表单连接测试任务已提交')
    expect(mocks.openTaskWindow).not.toHaveBeenCalled()
  })

  it('opens the merged connection/health result without creating task-center rows', async () => {
    const testableListItem = { ...listItem, credential_status: 'available', credential_message: '' }
    const reachableListItem = {
      ...testableListItem,
      connection_status: 'REACHABLE',
      last_test_task_id: 'connection-test-1',
      last_test_time: '2026-08-03T00:00:00Z',
    }
    const page = (item: Record<string, unknown>) => ({
      items: [item],
      groups: [{ id: 1, name: '车载 MR' }],
      site_name: '测试局点',
      total: 1,
      page: 1,
      page_size: 50,
      total_pages: 1,
    })
    mocks.listDevices
      .mockResolvedValueOnce(page(testableListItem))
      .mockResolvedValue(page(reachableListItem))
    const wrapper = await renderView()
    await wrapper.get('[data-testid="select-first-device"]').trigger('click')
    await flushPromises()

    const testButton = wrapper.findAll('button').find((button) => button.text() === '测试连接')
    expect(testButton).toBeTruthy()
    await testButton!.trigger('click')
    await flushPromises()

    expect(mocks.startDeviceConnectionHealthCheck).toHaveBeenCalledWith(['device-1'])
    expect(mocks.taskStore!.tasks).toEqual([])
    expect(mocks.listDevices).toHaveBeenCalledTimes(1)
    expect((testButton!.element as HTMLButtonElement).disabled).toBe(true)
  })

  it('confirms batch refresh, locks the button and uses the selected snapshot', async () => {
    vi.useFakeTimers()
    let resolveBatch!: (value: Record<string, unknown>) => void
    const batchPromise = new Promise<Record<string, unknown>>((resolve) => {
      resolveBatch = resolve
    })
    mocks.startBatchRefreshDetails.mockReturnValue(batchPromise)
    mocks.getBatchRefresh.mockResolvedValue({
      action: 'batch_refresh_details',
      tasks: [{ task_id: 'task-batch-1', task_status: 'COMPLETED', action: 'device.inventory.collect', message: '' }],
      batch_id: 'batch-1',
      created_at: '2026-07-28T00:00:00Z',
      finished_at: '2026-07-28T00:00:01Z',
      terminal: true,
      summary: { total: 1, accepted: 1, reused: 0, rejected: 0, skipped: 0, running: 0, completed: 1, partial_success: 0, failed: 0, cancelled: 0 },
      items: [{ device_uuid: 'device-1', device_name: 'MR2', primary_address: '192.0.2.12', vendor: 'H3C', device_type: 'AC', profile_id: 'h3c', profile_version: 1, submission_status: 'ACCEPTED', status: 'COMPLETED', task_id: 'task-batch-1', task_status: 'COMPLETED', collect_run_uuid: 'run-1', facts_updated: true, interfaces_updated: 2, optical_modules_updated: 1, lldp_neighbors_updated: 0, started_at: '', finished_at: '', last_collected_at: '2026-07-28T00:00:01Z', error_message: '' }],
    })
    const secondRow = { ...listItem, device_uuid: 'device-2', name: 'MR3' }
    mocks.listDevices.mockResolvedValue({ items: [listItem, secondRow], groups: [{ id: 1, name: '车载 MR' }], total: 2, page: 1, page_size: 50, total_pages: 1 })
    const wrapper = await renderView(true)

    await wrapper.get('[data-testid="select-first-device"]').trigger('click')
    const batchButton = wrapper.get('[data-testid="batch-refresh-details"]')
    expect((batchButton.element as HTMLButtonElement).disabled).toBe(false)
    await batchButton.trigger('click')
    await flushPromises()

    expect(mocks.startBatchRefreshDetails).toHaveBeenCalledWith(['device-1'])
    expect((batchButton.element as HTMLButtonElement).disabled).toBe(true)

    wrapper.findComponent(tableStub).vm.$emit('selection-change', [listItem, secondRow])
    await flushPromises()
    resolveBatch({
      action: 'batch_refresh_details',
      tasks: [{ task_id: 'task-batch-1', task_status: 'PENDING', action: 'device.inventory.collect', message: '' }],
      batch_id: 'batch-1',
      created_at: '2026-07-28T00:00:00Z',
      finished_at: '',
      terminal: false,
      summary: { total: 1, accepted: 1, reused: 0, rejected: 0, running: 1, completed: 0, partial_success: 0, failed: 0, cancelled: 0 },
      items: [{ device_uuid: 'device-1', device_name: 'MR2', primary_address: '192.0.2.12', vendor: 'H3C', device_type: 'AC', profile_id: 'h3c', profile_version: 1, submission_status: 'ACCEPTED', status: 'ACCEPTED', task_id: 'task-batch-1', task_status: 'PENDING', collect_run_uuid: '', facts_updated: false, interfaces_updated: 0, optical_modules_updated: 0, lldp_neighbors_updated: 0, started_at: '', finished_at: '', last_collected_at: '', error_message: '' }],
    })
    await flushPromises()

    expect(mocks.startBatchRefreshDetails).toHaveBeenCalledTimes(1)
    expect(mocks.openTaskWindow).not.toHaveBeenCalled()
    expect(mocks.messages.info).toHaveBeenCalledWith('正在更新 0/1 台设备')
    expect((batchButton.element as HTMLButtonElement).disabled).toBe(true)

    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()

    expect(mocks.getBatchRefresh).toHaveBeenCalledWith('batch-1')
    expect(mocks.messages.success).toHaveBeenCalledWith('批量更新完成：成功 1，部分成功 0，失败 0，跳过 0，取消 0')
    expect(mocks.messages.success).toHaveBeenCalledTimes(1)
    expect(mocks.notifications.mock.calls.some(([options]) => options?.title === '批量更新详情已结束')).toBe(false)
    expect(mocks.listDevices).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    expect(mocks.getBatchRefresh).toHaveBeenCalledTimes(1)
    expect(mocks.messages.success).toHaveBeenCalledTimes(1)
    expect((batchButton.element as HTMLButtonElement).disabled).toBe(false)
    expect(wrapper.text()).toContain('已选 2 台')
    expect(wrapper.find('[data-testid="batch-refresh-status-cells"]').exists()).toBe(false)
    await wrapper.get('[data-testid="batch-refresh-results"]').trigger('click')
    expect(wrapper.get('.batch-refresh-summary').text()).toBe('批量更新完成：成功 1，部分成功 0，失败 0，跳过 0，取消 0')
    expect(wrapper.get('[data-testid="batch-refresh-status-cells"]').text()).toBe('成功')
  })

  it('stops batch refresh polling after the view is unmounted', async () => {
    vi.useFakeTimers()
    mocks.startBatchRefreshDetails.mockResolvedValue({
      action: 'batch_refresh_details',
      tasks: [{ task_id: 'task-batch-1', task_status: 'PENDING', action: 'device.inventory.collect', message: '' }],
      batch_id: 'batch-1',
      created_at: '2026-07-28T00:00:00Z',
      finished_at: '',
      terminal: false,
      summary: { total: 1, accepted: 1, reused: 0, rejected: 0, skipped: 0, running: 1, completed: 0, partial_success: 0, failed: 0, cancelled: 0 },
      items: [{ device_uuid: 'device-1', device_name: 'MR2', primary_address: '192.0.2.12', vendor: 'H3C', device_type: 'AC', profile_id: 'h3c', profile_version: 1, submission_status: 'ACCEPTED', status: 'ACCEPTED', task_id: 'task-batch-1', task_status: 'PENDING', collect_run_uuid: '', facts_updated: false, interfaces_updated: 0, optical_modules_updated: 0, lldp_neighbors_updated: 0, started_at: '', finished_at: '', last_collected_at: '', error_message: '' }],
    })
    const wrapper = await renderView()

    await wrapper.get('[data-testid="select-first-device"]').trigger('click')
    await wrapper.get('[data-testid="batch-refresh-details"]').trigger('click')
    await flushPromises()
    expect(mocks.startBatchRefreshDetails).toHaveBeenCalledOnce()

    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()

    expect(mocks.getBatchRefresh).not.toHaveBeenCalled()
  })

  it('consumes the public diagnostic artifact capability for save, open and reveal', async () => {
    const wrapper = await renderView()
    await wrapper.get('[data-testid="select-first-device"]').trigger('click')
    const downloadButton = wrapper.findAll('button').find((button) => button.text() === '下载诊断')
    expect(downloadButton).toBeTruthy()
    mocks.chooseSavePath.mockResolvedValueOnce({
      cancelled: false,
      path: 'D:\\exports\\设备诊断信息.zip',
    })
    await downloadButton!.trigger('click')
    await flushPromises()
    expect(mocks.startDeviceDiagnosticDownload).toHaveBeenCalledWith(['device-1'])

    mocks.taskStore!.tasks = [task({
      id: 'diagnostic-1',
      type: 'device_diagnostic_download',
      name: '设备诊断',
      status: 'COMPLETED',
      artifact_download: {
        artifact_id: 'artifact-1',
        api_path: '/api/device-management/diagnostics/diagnostic-1/download',
        query: { artifact_id: 'artifact-1' },
        display_name: '设备诊断信息.zip',
        size_bytes: 512,
        sha256: 'b'.repeat(64),
        media_type: 'application/zip',
      },
    })]
    await flushPromises()
    const notification = notificationOptions('设备任务文件已生成')
    expect(notification.message.props?.['data-description']).toBe('设备诊断信息 · 测试局点 · 设备诊断信息生成完成')
    const buttons = notificationButtons('设备任务文件已生成')
    expect(buttons).toHaveLength(3)
    await buttons[0].props?.onClick?.()
    await flushPromises()

    expect(mocks.downloadBackendResource).toHaveBeenCalledWith({
      apiPath: '/api/device-management/diagnostics/diagnostic-1/download',
      query: { artifact_id: 'artifact-1' },
      suggestedName: '设备诊断信息.zip',
      destinationPath: 'D:\\exports\\设备诊断信息.zip',
      expectedSizeBytes: 512,
      expectedSha256: 'b'.repeat(64),
    })
    await buttons[1].props?.onClick?.()
    await buttons[2].props?.onClick?.()
    expect(mocks.openPath).toHaveBeenCalledWith('8a02d34f-ec8f-4c17-9a8a-b266bdf9e137')
    expect(mocks.showItemInFolder).toHaveBeenCalledWith('8a02d34f-ec8f-4c17-9a8a-b266bdf9e137')
    expect(wrapper.find('[title="设备任务文件已生成"]').exists()).toBe(false)
  })

  it('does not repeat a historical artifact notification when opening device management', async () => {
    mocks.taskStore!.tasks = [task({
      id: 'historical-1',
      type: 'device_diagnostic_download',
      status: 'COMPLETED',
      artifact_download: {
        artifact_id: 'historical-artifact',
        api_path: '/api/device-management/diagnostics/historical-1/download',
        query: { artifact_id: 'historical-artifact' },
        display_name: '历史设备诊断信息.zip',
        size_bytes: 512,
        sha256: 'c'.repeat(64),
        media_type: 'application/zip',
      },
    })]
    const wrapper = await renderView()
    expect(mocks.notifications).not.toHaveBeenCalled()
  })

  it('chooses a save path before creating a filtered-all CSV task and writes to that exact target', async () => {
    mocks.chooseSavePath.mockResolvedValueOnce({ cancelled: false, path: 'D:\\exports\\全部设备.csv' })
    mocks.downloadBackendResource.mockImplementation(async (request: unknown) => {
      structuredClone(request)
      return { status: 'saved', capabilityId: '8a02d34f-ec8f-4c17-9a8a-b266bdf9e137' }
    })
    const wrapper = await renderView()

    await wrapper.get('[data-testid="device-export-csv-no-credentials"]').trigger('click')
    expect(mocks.chooseSavePath).not.toHaveBeenCalled()
    expect(mocks.startDeviceCsvExport).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('当前筛选结果全部 1 台')

    await wrapper.get('[data-testid="confirm-device-export-scope"]').trigger('click')
    await flushPromises()

    expect(mocks.chooseSavePath).toHaveBeenCalledWith(expect.objectContaining({
      suggestedName: expect.stringMatching(/^测试局点-设备表-\d{8}_\d{6}\.csv$/),
    }))
    expect(mocks.startDeviceCsvExport).toHaveBeenCalledWith(expect.objectContaining({
      device_uuids: [],
      export_scope: 'filtered_all',
    }))
    expect(mocks.chooseSavePath.mock.invocationCallOrder[0]).toBeLessThan(mocks.startDeviceCsvExport.mock.invocationCallOrder[0])
    expect(mocks.openTaskWindow).not.toHaveBeenCalled()

    mocks.taskStore!.tasks = [task({
      id: 'device-csv-export-1',
      type: 'web_export_device_csv',
      status: 'COMPLETED',
      updated_time: '2026-07-27T12:00:00Z',
      records_count: 34,
      artifact_download: {
        artifact_id: 'artifact-csv-1',
        api_path: '/api/device-management/exports/device-csv-export-1/download',
        query: { artifact_id: 'artifact-csv-1' },
        display_name: '后端设备表.csv',
        size_bytes: 128,
        sha256: 'a'.repeat(64),
        media_type: 'text/csv',
      },
    })]
    await saveReadyArtifact(
      'device-csv-export-1',
      mocks.taskStore!.tasks[0].artifact_download as never,
    )
    await flushPromises()

    expect(mocks.downloadBackendResource).toHaveBeenCalledWith({
      apiPath: '/api/device-management/exports/device-csv-export-1/download',
      query: { artifact_id: 'artifact-csv-1' },
      suggestedName: '全部设备.csv',
      destinationPath: 'D:\\exports\\全部设备.csv',
      expectedSizeBytes: 128,
      expectedSha256: 'a'.repeat(64),
    })
    const notification = notificationOptions('设备任务文件已生成')
    expect(notification.message.props?.['data-description']).toBe('设备表格 · 测试局点 · 设备表格生成完成')
  })

  it('does not create CSV or template tasks when Save As is cancelled', async () => {
    mocks.chooseSavePath.mockResolvedValue({ cancelled: true })
    const wrapper = await renderView()

    await wrapper.get('[data-testid="device-export-csv-no-credentials"]').trigger('click')
    await wrapper.get('[data-testid="confirm-device-export-scope"]').trigger('click')
    await wrapper.get('[data-testid="device-export-template"]').trigger('click')
    await flushPromises()

    expect(mocks.chooseSavePath).toHaveBeenCalledTimes(2)
    expect(mocks.startDeviceCsvExport).not.toHaveBeenCalled()
    expect(mocks.startDeviceTemplateExport).not.toHaveBeenCalled()
    expect(mocks.messages.error).not.toHaveBeenCalled()
  })

  it('restores a running task-to-target binding after the page is remounted', async () => {
    mocks.chooseSavePath.mockResolvedValueOnce({ cancelled: false, path: 'D:\\exports\\跨页面设备表.csv' })
    const first = await renderView()
    await first.get('[data-testid="device-export-csv-no-credentials"]').trigger('click')
    await first.get('[data-testid="confirm-device-export-scope"]').trigger('click')
    await flushPromises()
    expect(window.sessionStorage.getItem('netconsole.user-selected-exports.v1')).toContain('device-csv-export-1')
    first.unmount()

    mocks.downloadBackendResource.mockClear()
    mocks.taskStore!.tasks = [task({
      id: 'device-csv-export-1',
      type: 'web_export_device_csv',
      status: 'COMPLETED',
      updated_time: '2026-07-27T12:00:00Z',
      records_count: 34,
      artifact_download: {
        artifact_id: 'artifact-csv-1',
        api_path: '/api/device-management/exports/device-csv-export-1/download',
        query: { artifact_id: 'artifact-csv-1' },
        display_name: '设备表.csv',
        size_bytes: 128,
        sha256: 'a'.repeat(64),
        media_type: 'text/csv',
      },
    })]
    const second = await renderView()
    await saveReadyArtifact(
      'device-csv-export-1',
      mocks.taskStore!.tasks[0].artifact_download as never,
    )
    await flushPromises()

    expect(mocks.downloadBackendResource).toHaveBeenCalledWith(expect.objectContaining({
      destinationPath: 'D:\\exports\\跨页面设备表.csv',
    }))
    second.unmount()
  })

  it('keeps the preselected target while Artifact registration finishes later', async () => {
    mocks.chooseSavePath.mockResolvedValueOnce({ cancelled: false, path: 'D:\\exports\\延迟设备表.csv' })
    const wrapper = await renderView()
    await wrapper.get('[data-testid="device-export-csv-no-credentials"]').trigger('click')
    await wrapper.get('[data-testid="confirm-device-export-scope"]').trigger('click')
    await flushPromises()

    mocks.taskStore!.tasks = [task({
      id: 'device-csv-export-1',
      type: 'web_export_device_csv',
      status: 'COMPLETED',
      updated_time: '2026-07-27T12:00:00Z',
      records_count: 1,
      artifact_download: {
        artifact_id: 'artifact-csv-1',
        api_path: '/api/device-management/exports/device-csv-export-1/download',
        query: { artifact_id: 'artifact-csv-1' },
        display_name: '设备表.csv',
        size_bytes: 128,
        sha256: 'a'.repeat(64),
        media_type: 'text/csv',
      },
    })]
    await flushPromises()
    expect(mocks.downloadBackendResource).not.toHaveBeenCalled()

    await saveReadyArtifact(
      'device-csv-export-1',
      mocks.taskStore!.tasks[0].artifact_download as never,
    )
    await flushPromises()

    expect(mocks.downloadBackendResource).toHaveBeenCalledWith(expect.objectContaining({
      destinationPath: 'D:\\exports\\延迟设备表.csv',
    }))
  })

  it('defaults to selected scope and retries the existing Artifact without creating another task', async () => {
    mocks.chooseSavePath
      .mockResolvedValueOnce({ cancelled: false, path: 'D:\\exports\\已选设备.csv' })
      .mockResolvedValueOnce({ cancelled: false, path: 'E:\\retry\\已选设备.csv' })
    mocks.downloadBackendResource
      .mockResolvedValueOnce({ status: 'failed', error: '无法写入所选目录。' })
      .mockResolvedValueOnce({ status: 'saved', capabilityId: '8a02d34f-ec8f-4c17-9a8a-b266bdf9e137' })
    mocks.getDeviceExportTask.mockResolvedValue({
      task_id: 'device-csv-export-1',
      task_status: 'COMPLETED',
      action: 'export_csv',
      artifact_id: 'artifact-csv-1',
      available: true,
      sha256: 'a'.repeat(64),
      size_bytes: 128,
      row_count: 1,
      message: '设备表格完整性校验完成',
    })
    const wrapper = await renderView()
    await wrapper.get('[data-testid="select-first-device"]').trigger('click')
    await wrapper.get('[data-testid="device-export-csv-no-credentials"]').trigger('click')

    expect(wrapper.get('[data-testid="device-export-scope-selected"]').attributes('aria-checked')).toBe('true')
    await wrapper.get('[data-testid="confirm-device-export-scope"]').trigger('click')
    await flushPromises()
    expect(mocks.startDeviceCsvExport).toHaveBeenCalledWith(expect.objectContaining({
      device_uuids: ['device-1'],
      export_scope: 'selected',
    }))

    mocks.taskStore!.tasks = [task({
      id: 'device-csv-export-1',
      type: 'web_export_device_csv',
      status: 'COMPLETED',
      updated_time: '2026-07-27T12:00:00Z',
      records_count: 1,
      artifact_download: {
        artifact_id: 'artifact-csv-1',
        api_path: '/api/device-management/exports/device-csv-export-1/download',
        query: { artifact_id: 'artifact-csv-1' },
        display_name: '设备表.csv',
        size_bytes: 128,
        sha256: 'a'.repeat(64),
        media_type: 'text/csv',
      },
    })]
    await saveReadyArtifact(
      'device-csv-export-1',
      mocks.taskStore!.tasks[0].artifact_download as never,
    )
    await flushPromises()
    expect(mocks.messages.error).toHaveBeenCalledWith(expect.stringContaining('无法写入所选目录。'))
    const retryButtons = notificationButtons('设备任务文件已生成')
    expect(retryButtons[0].props?.['data-testid']).toBe('device-task-save-device-csv-export-1')
    await retryButtons[0].props?.onClick?.()
    await flushPromises()
    expect(mocks.startDeviceCsvExport).toHaveBeenCalledOnce()
    expect(mocks.downloadBackendResource).toHaveBeenCalledTimes(2)
    expect(mocks.downloadBackendResource).toHaveBeenLastCalledWith(expect.objectContaining({
      destinationPath: 'E:\\retry\\已选设备.csv',
    }))
  })

  it('binds concurrent CSV and template tasks to their own preselected targets', async () => {
    mocks.chooseSavePath
      .mockResolvedValueOnce({ cancelled: false, path: 'D:\\exports\\设备表.csv' })
      .mockResolvedValueOnce({ cancelled: false, path: 'D:\\exports\\导入模板.csv' })
    mocks.getDeviceExportTask.mockImplementation(async (taskId: string) => taskId === 'device-template-export-1'
      ? {
          task_id: taskId, task_status: 'COMPLETED', action: 'export_template',
          artifact_id: 'artifact-template-1', available: true, sha256: 'c'.repeat(64),
          size_bytes: 256, row_count: 0, message: '完成',
        }
      : {
          task_id: taskId, task_status: 'COMPLETED', action: 'export_csv',
          artifact_id: 'artifact-csv-1', available: true, sha256: 'a'.repeat(64),
          size_bytes: 128, row_count: 1, message: '完成',
        })
    const wrapper = await renderView()

    await wrapper.get('[data-testid="device-export-csv-no-credentials"]').trigger('click')
    await wrapper.get('[data-testid="confirm-device-export-scope"]').trigger('click')
    await wrapper.get('[data-testid="device-export-template"]').trigger('click')
    await flushPromises()

    mocks.taskStore!.tasks = [
      task({
        id: 'device-csv-export-1', type: 'web_export_device_csv', status: 'COMPLETED',
        updated_time: '2026-07-27T12:00:00Z',
        artifact_download: {
          artifact_id: 'artifact-csv-1', api_path: '/api/device-management/exports/device-csv-export-1/download',
          query: { artifact_id: 'artifact-csv-1' }, display_name: '设备表.csv', size_bytes: 128,
          sha256: 'a'.repeat(64), media_type: 'text/csv',
        },
      }),
      task({
        id: 'device-template-export-1', type: 'web_export_device_template_csv', status: 'COMPLETED',
        updated_time: '2026-07-27T12:00:00Z',
        artifact_download: {
          artifact_id: 'artifact-template-1', api_path: '/api/device-management/exports/device-template-export-1/download',
          query: { artifact_id: 'artifact-template-1' }, display_name: '导入模板.csv', size_bytes: 256,
          sha256: 'c'.repeat(64), media_type: 'text/csv',
        },
      }),
    ]
    await saveReadyArtifact(
      'device-csv-export-1',
      mocks.taskStore!.tasks[0].artifact_download as never,
    )
    await saveReadyArtifact(
      'device-template-export-1',
      mocks.taskStore!.tasks[1].artifact_download as never,
    )
    await flushPromises()

    expect(mocks.downloadBackendResource).toHaveBeenCalledWith(expect.objectContaining({
      apiPath: '/api/device-management/exports/device-csv-export-1/download',
      destinationPath: 'D:\\exports\\设备表.csv',
    }))
    expect(mocks.downloadBackendResource).toHaveBeenCalledWith(expect.objectContaining({
      apiPath: '/api/device-management/exports/device-template-export-1/download',
      destinationPath: 'D:\\exports\\导入模板.csv',
    }))
  })
})
