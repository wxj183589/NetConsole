// @vitest-environment happy-dom

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, onMounted, ref } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'

import { ApiRequestError } from '../../api/client'
import { resetRendererFeaturesForTest, setRendererFeaturesForTest } from '../../features'
import { setAppLocale } from '../../i18n/runtime'
import { resetUserSelectedExportForTests } from '../../composables/useUserSelectedExport'
import { useTaskStore } from '../../stores/tasks'
import { BEFORE_SITE_SWITCH_EVENT, SITE_CONTEXT_CHANGED_EVENT, coordinateSiteSwitch, notifyBeforeSiteSwitch } from '../../workspace/site-switch'
import { clearSiteContext, markSiteContextSwitching, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import type { TracksideApBusinessPage as NativePage, TracksideApBusinessRow as NativeRow } from '../../api/v2TracksideApScope'
import { TRACKSIDE_AP_COLUMNS } from '../../api/v2TracksideApScope'
import type { SwitchLldpPage } from '../../api/v2SwitchLldpScope'
import type {
  TracksideApBusinessPage,
  TracksideApBusinessRow,
  TracksideApTask,
  WpsTracksideTarget,
} from '../../types/tracksideApBusiness'
import type { TaskItem } from '../../types/task'

const api = vi.hoisted(() => ({
  listTracksideApBusiness: vi.fn(),
  listTracksideWpsTargets: vi.fn(),
  getTracksideApOnlineStatus: vi.fn(),
  getTracksideApTask: vi.fn(),
  getTracksideApWpsTask: vi.fn(),
  getTracksideApBusinessExportProposal: vi.fn(),
  getTracksideApConcurrency: vi.fn(),
  startTracksideApBusinessExport: vi.fn(),
  startTracksideApUpdate: vi.fn(),
  saveTracksideApConcurrency: vi.fn(),
  syncTracksideWpsDocument: vi.fn(),
  testTracksideWpsTarget: vi.fn(),
  migrateTracksideWpsLegacyBinding: vi.fn(),
  probeTracksideWpsColumnWidth: vi.fn(),
  probeTracksideWpsSheetTabColor: vi.fn(),
  revalidateTracksideWpsDeployment: vi.fn(),
  updateTracksideWpsTarget: vi.fn(),
  tracksideApBusinessDownloadRequest: vi.fn(),
}))
const nativeApi = vi.hoisted(() => ({ getTracksideApBusinessPage: vi.fn(), getTracksideApInventorySummary: vi.fn(), getTracksideApPlacement: vi.fn(), getTracksideApSelection: vi.fn(), listIntegerCatalogOrganizations: vi.fn(), getIntegerCatalogDevice: vi.fn(), getFitApOpticalPage: vi.fn(), getSwitchLldpPage: vi.fn() }))
const opticalRaw = vi.hoisted(() => vi.fn())
const runtimeReady = vi.hoisted(() => vi.fn())
const parentApi = vi.hoisted(() => ({ current: vi.fn(), status: vi.fn(), start: vi.fn(), stop: vi.fn(), key: vi.fn(), archive: vi.fn() }))
vi.mock('../../api/v2OpticalParent', () => ({
  getOpticalParentCurrent: parentApi.current, getOpticalParentStatus: parentApi.status,
  startOpticalParent: parentApi.start, stopOpticalParent: parentApi.stop, newOpticalParentIdempotencyKey: parentApi.key,
  listOpticalParentArchive: parentApi.archive,
}))
vi.mock('../../api/v2CollectionHistory', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/v2CollectionHistory')>(),
  getV2PersistedTaskRawEvidence: opticalRaw,
}))
const taskApi = vi.hoisted(() => ({
  acknowledgeAllTaskAlerts: vi.fn(),
  acknowledgeTask: vi.fn(),
  cancelTask: vi.fn(),
  cleanupTasks: vi.fn(),
  dismissTask: vi.fn(),
  getTask: vi.fn(),
  getTaskLogs: vi.fn(),
  listTasks: vi.fn(),
}))
const siteApi = vi.hoisted(() => ({ getActiveSite: vi.fn() }))
const platformMocks = vi.hoisted(() => ({
  chooseSavePath: vi.fn(),
  downloadBackendResource: vi.fn(),
  openExternalUrl: vi.fn(),
  writeClipboardText: vi.fn(),
  hostType: 'browser' as 'browser' | 'electron',
  runtimeBinding: undefined as { siteId: string; launchId: string } | undefined,
  v2NativeCollectionScopes: [] as { operation: 'fit-ap' | 'switch-lldp' | 'switch-port-inventory' | 'ac-fit-ap-resources'; deviceId: string; addressId: string }[],
  v2RuntimeCollectionOperations: [] as Array<'fit-ap' | 'ac-fit-ap-resources' | 'switch-lldp' | 'switch-port-inventory'>,
  v2LocalSshConfiguration:false,
  requestV2NativeCollection: vi.fn(),
  recoverV2NativeCollection: vi.fn(),
  v2SwitchBatch: false, startV2SwitchBatch: vi.fn(),
  v2OpticalBatch: false, startV2OpticalBatch: vi.fn(), startOpticalBatch: vi.fn(), getOpticalBatch: vi.fn(), stopOpticalBatch: vi.fn(),
}))
const confirmMocks = vi.hoisted(() => ({
  confirm: vi.fn(async () => true),
  confirmChoice: vi.fn(),
}))
const terminalMocks = vi.hoisted(() => ({
  busy: { __v_isRef: true, value: false },
  fitApTerminalVisible: { __v_isRef: true, value: false },
  fitApTerminalType: { __v_isRef: true, value: 'securecrt' },
  fitApTerminalOptions: { __v_isRef: true, value: [] },
  preflightDeviceTerminalTargets: vi.fn(),
  launchDeviceTerminalTargets: vi.fn(),
  requestFitApTerminal: vi.fn(),
  launchSelectedFitApTerminal: vi.fn(),
  showPreflightSkipped: vi.fn(),
  showLaunchResult: vi.fn(),
}))
const consoleMocks = vi.hoisted(() => ({
  openDeviceConsoleTab: vi.fn(),
}))

vi.mock('../../api/tracksideApBusiness', () => api)
vi.mock('../../api/v2TracksideAp', () => ({ getTracksideApBusinessPage: nativeApi.getTracksideApBusinessPage, getTracksideApInventorySummary: nativeApi.getTracksideApInventorySummary, getTracksideApPlacement: nativeApi.getTracksideApPlacement, getTracksideApSelection: nativeApi.getTracksideApSelection }))
vi.mock('../../api/v2OpticalBatch', () => ({getOpticalBatch:platformMocks.getOpticalBatch,startOpticalBatch:platformMocks.startOpticalBatch,stopOpticalBatch:platformMocks.stopOpticalBatch}))
vi.mock('../../api/v2SwitchLldp', () => ({ getSwitchLldpPage: nativeApi.getSwitchLldpPage }))
vi.mock('../../api/v2FitApOptical', () => ({ getFitApOpticalPage: nativeApi.getFitApOpticalPage }))
vi.mock('../../api/v2IntegerCatalog', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/v2IntegerCatalog')>(),
  getIntegerRuntimeReady: runtimeReady,
  listIntegerCatalogOrganizations: nativeApi.listIntegerCatalogOrganizations,
  getIntegerCatalogDevice: nativeApi.getIntegerCatalogDevice,
}))
vi.mock('../../api/tasks', () => taskApi)
vi.mock('../../api/siteStorage', () => siteApi)
vi.mock('../../platform/runtime', () => ({
  downloadBackendResource: platformMocks.downloadBackendResource,
  getRuntimeConfig: () => ({
    hostType: platformMocks.hostType,
    integerPersistentReadOnly: platformMocks.runtimeBinding,
    v2NativeCollectionScopes: platformMocks.v2NativeCollectionScopes,
    v2RuntimeCollectionOperations: platformMocks.v2RuntimeCollectionOperations,
    v2LocalSshConfiguration:platformMocks.v2LocalSshConfiguration,
    v2OpticalBatch: platformMocks.v2OpticalBatch,
    v2SwitchBatch: platformMocks.v2SwitchBatch,
  }),
  onPlatformRuntimeStatusChanged: () => () => undefined,
  getPlatformAdapter: () => ({
    hostType: platformMocks.hostType,
    chooseSavePath: platformMocks.chooseSavePath,
    openExternalUrl: platformMocks.openExternalUrl,
    writeClipboardText: platformMocks.writeClipboardText,
    requestV2NativeCollection: platformMocks.requestV2NativeCollection,
    recoverV2NativeCollection: platformMocks.recoverV2NativeCollection,
    startV2OpticalBatch: platformMocks.startV2OpticalBatch,
    startV2SwitchBatch: platformMocks.startV2SwitchBatch,
  }),
}))
vi.mock('../../components/feedback/useConfirm', () => ({
  useConfirm: () => confirmMocks,
}))
vi.mock('../../composables/useExternalTerminalLauncher', () => ({
  useExternalTerminalLauncher: () => terminalMocks,
}))
vi.mock('../../composables/useDeviceConsoleTab', () => ({
  useDeviceConsoleTab: () => consoleMocks,
}))

import TracksideApBusinessView from './TracksideApBusinessView.vue'
import TracksideApWpsConfigDialog from './TracksideApWpsConfigDialog.vue'

const TEST_DOCUMENT_ID = '549847228994'

const extendedRowDefaults = {
  switch_vendor: 'H3C',
  switch_tx_power: '',
  switch_rx_low_alarm: '',
  switch_rx_high_alarm: '',
  switch_tx_low_alarm: '',
  switch_tx_high_alarm: '',
  switch_interface_updated_at: '',
  switch_optical_updated_at: '',
  switch_interface_data_status: 'current' as const,
  switch_optical_data_status: 'current' as const,
  ap_optical_data_freshness: 'fresh',
  ap_tx_power: '',
  ap_match_source: '',
  ap_match_confidence: 0,
  lldp_match_status: '',
  local_rx_power_dbm: null,
  local_tx_power_dbm: null,
  remote_rx_power_dbm: null,
  remote_tx_power_dbm: null,
  forward_loss_db: null,
  reverse_loss_db: null,
  calculation_status: '',
  calculation_reason: '',
  planned_management_vlan: null,
  vlan_group_id: '',
  vlan_group_code: '',
  vlan_group_name: '',
  pvid_plan_status: 'unresolved' as const,
  local_sample_time: '',
  remote_sample_time: '',
  sample_time_delta_seconds: null,
}

const rows: TracksideApBusinessRow[] = [
  {
    ...extendedRowDefaults,
    site: '站点A',
    device_name: 'SW-A',
    interface_name: 'XGE1/0/1',
    link_status: 'UP',
    port_type: 'access',
    description: '',
    pvid: 921,
    vlan: '921',
    switch_rx_power: '-10.1',
    switch_optical_status: 'normal',
    ap_uuid: 'ap-1',
    ap_mac: 'bc5a-3457-8cc0',
    ap_name: 'AP-A',
    ap_ip: '10.82.41.25',
    ap_rx_power: '-11.2',
    ap_device_optical_status: 'normal',
    ap_business_optical_status: 'normal',
    ap_business_threshold_dbm: -13.99,
    ap_business_reason: 'AP接收光功率 -11.20 dBm 达到业务门限 -13.99 dBm',
    ap_optical_status: 'normal',
    updated_at: '2026-07-21T10:00:00+08:00',
    optical_severity: 'normal',
    switch_device_uuid: 'switch-device-1',
    switch_primary_address: '192.0.2.10',
    switch_terminal_available: true,
    switch_terminal_unavailable_reason: '',
    ap_terminal_ac_id: 'ac-1',
    ap_terminal_ap_id: 'ap-1',
    ap_terminal_available: true,
    ap_terminal_unavailable_reason: '',
  },
  {
    ...extendedRowDefaults,
    site: '站点B',
    device_name: 'SW-B',
    interface_name: 'XGE1/0/2',
    link_status: 'UP',
    port_type: 'access',
    description: '',
    pvid: 922,
    vlan: '922',
    switch_rx_power: '-12.1',
    switch_optical_status: 'warning',
    ap_uuid: '',
    ap_mac: '305f-277a-1880',
    ap_name: '',
    ap_rx_power: '',
    ap_device_optical_status: 'not_collected',
    ap_business_optical_status: 'unknown',
    ap_business_threshold_dbm: -13.99,
    ap_business_reason: 'AP接收光功率无有效值，业务状态未知',
    ap_optical_status: 'unknown',
    updated_at: '',
    optical_severity: 'warning',
    switch_device_uuid: 'switch-device-2',
    switch_primary_address: '',
    switch_terminal_available: false,
    switch_terminal_unavailable_reason: '缺少管理地址',
    ap_terminal_ac_id: '',
    ap_terminal_ap_id: '',
    ap_terminal_available: false,
    ap_terminal_unavailable_reason: '未关联到 FIT-AP 资源',
  },
]

function stationOptionsFor(items: TracksideApBusinessRow[]): string[] {
  return [...new Set(items.map((item) => item.site.trim()).filter(Boolean))]
}

function page(items = rows, pageNo = 1, stationOptions = stationOptionsFor(items)): TracksideApBusinessPage {
  return {
    items,
    total: items.length,
    page: pageNo,
    page_size: 50,
    site_id: 'demo',
    station_options: stationOptions,
    device_count: 2,
    candidate_interface_count: 2,
    configured_ap_port_total: 2,
    planned_ap_total: 2,
    identified_ap_port_total: 1,
    unidentified_ap_port_total: 1,
    physical_ap_total: 1,
    unidentified_reason_counts: { EMPTY_CONFIGURED_PORT: 1 },
    optical_abnormal_count: 1,
    link_down_count: items.filter((item) => item.link_status === 'DOWN').length,
    fit_ap_resource_count: 2,
    query_ms: 1,
    build_ms: 1,
    empty_reason: '',
    identity_shadow: {},
  }
}

function onlineStatus() {
  return {
    items: [
      {
        station_id: 'station-a', station_name: '站点A', planned_ap_count: 24,
        actual_online_count: 24, offline_count: 0, online_rate: 100,
        optical_problem_count: 2,
        remark: '', planning_missing: false, count_anomaly: false, status: 'normal', warning: '',
      },
      {
        station_id: 'station-b', station_name: '站点B', planned_ap_count: 28,
        actual_online_count: 27, offline_count: 1, online_rate: 96.4,
        optical_problem_count: 1,
        remark: '存在离线 AP', planning_missing: false, count_anomaly: true, status: 'normal', warning: '存在离线 AP',
      },
    ],
    planned_ap_count: 992,
    actual_online_count: 978,
    offline_count: 14,
    online_rate: 98.6,
    unassigned_count: 0,
    unassigned_items: [],
    updated_at: '2026-08-06T01:02:03+08:00',
    warning: '',
    status: 'normal',
    scope_description: '当前统计范围',
    scope_station_count: 11,
    fit_ap_resource_total_count: 992,
    fit_ap_online_total_count: 978,
    fit_ap_matched_online_count: 932,
    fit_ap_unmatched_online_count: 46,
    fit_ap_offline_total_count: 14,
    fit_ap_unknown_total_count: 0,
    optical_problem_count: 3,
  }
}

function onlineStatusColumnsForTest(): Array<{ property: string }> {
  return [
    'station_name',
    'planned_ap_count',
    'actual_online_count',
    'offline_count',
    'online_rate',
    'optical_problem_count',
    'status',
    'warning',
  ].map((property) => ({ property }))
}

function snapshotPage(revision = 'a'.repeat(64), pageNo = 1): TracksideApBusinessPage {
  return {
    ...page(rows.map((row, index) => ({ ...row, row_id: `row-${index + 1}` })), pageNo),
    snapshot_id: `snapshot-${revision[0]}`,
    business_revision: revision,
    source_revisions: { base_data_revision: revision[0] },
    identity_revision: 7,
    created_at: '2026-08-06T01:02:03+08:00',
    content_sha256: 'c'.repeat(64),
    row_count: rows.length,
    abnormal_count: 1,
    unresolved_count: 0,
    ambiguous_count: 0,
    snapshot_retry_count: 0,
    identity_distinct_count: rows.length,
  }
}

function wpsTargets(configured = false): WpsTracksideTarget[] {
  return [
    {
      target_id: 'target-standard',
      site_id: 'demo',
      business_key: 'rail_transit.trackside_ap_business',
      target_code: 'wps_standard_spreadsheet',
      target_type: 'WPS_STANDARD_SPREADSHEET',
      target_name: 'WPS 云文档',
      document_open_url: 'https://www.kdocs.cn/l/standard',
      webhook_url: 'https://www.kdocs.cn/api/v3/ide/file/standard/script/test/sync_task',
      expected_document_id: 'standard',
      enabled: true,
      protocol_version: 2,
      timeout_seconds: 30,
      token_configured: configured,
      token_suffix: configured ? '1111' : '',
      last_test_at: '',
      last_test_status: '',
      last_test_message: '',
      last_sync_at: '',
      last_sync_status: '',
      last_sync_revision: '',
    },
  ]
}

function task(
  taskId: string,
  status = 'RUNNING',
  action = 'trackside_ap_optical_update',
  resultSummary: Record<string, unknown> = {},
): TracksideApTask {
  return {
    task_id: taskId,
    status,
    action,
    artifact_id: '',
    artifact_name: '',
    available: false,
    sha256: '',
    size_bytes: 0,
    message: '',
    error_message: '',
    result_summary: resultSummary,
  }
}

function globalTask(
  id: string,
  status: TaskItem['status'],
  type = 'trackside_ap_optical_update',
): TaskItem {
  return {
    id,
    type,
    name: type,
    status,
    progress: status === 'COMPLETED' ? 100 : 50,
    phase: '',
    stage: '',
    message: '',
    site_name: 'demo',
    owner: 'web_rail_transit',
    executor: 'LOCAL',
    source: 'local',
    device_id: '',
    device_name: '',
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
  }
}

const NcDataTableStub = defineComponent({
  name: 'NcDataTable',
  props: {
    data: { type: Array, default: () => [] },
    columns: { type: Array, default: () => [] },
    emptyText: String,
    height: String,
    showSummary: Boolean,
    summaryMethod: Function,
    tableId: String,
    rowKey: [String, Function],
    contextMenuItems: { type: Array, default: () => [] },
  },
  emits: ['selection-change'],
  template: `
    <div class="nc-data-table nc-data-table__scroll" :data-table-id="tableId" :data-height="height">
      <div class="table-header"><slot name="header-optical_problem_count" /></div>
      <div v-for="(row, index) in data" :key="index" class="table-row">
        <slot name="cell-switch_rx_power" :row="row" />
        <slot name="cell-switch_tx_power" :row="row" />
        <slot name="cell-recognition_status" :row="row" />
        <slot name="cell-primary_reason_code" :row="row" />
        <slot name="cell-switch_optical_status" :row="row" />
        <slot name="cell-ap_rx_power" :row="row" />
        <slot name="cell-updated_at" :row="row" />
        <slot name="cell-ap_tx_power" :row="row" />
        <slot name="cell-ap_device_optical_status" :row="row" />
        <slot name="cell-ap_optical_status" :row="row" />
        <slot name="cell-optical_severity" :row="row" />
        <slot name="cell-ap_name" :row="row" />
        <slot name="cell-association" :row="row" />
        <slot name="cell-actions" :row="row" />
      </div>
      <div v-if="showSummary" class="table-summary" data-testid="nc-data-table-summary" />
    </div>
  `,
})

const ElementStubs = {
  ElForm: defineComponent({ template: '<form><slot /></form>' }),
  ElFormItem: defineComponent({ props: { label: String }, template: '<label>{{ label }}<slot /></label>' }),
  ElAlert: defineComponent({
    props: { title: String, type: String },
    template: '<div class="el-alert" :data-type="type"><span>{{ title }}</span><slot /></div>',
  }),
  ElButton: defineComponent({
    props: { disabled: Boolean, loading: Boolean },
    emits: ['click'],
    template: '<button :disabled="disabled || loading" @click="$emit(\'click\')"><slot /></button>',
  }),
  ElSelect: defineComponent({
    props: { modelValue: [String, Number, Array], placeholder: String, clearable: Boolean, filterable: Boolean, multiple: Boolean },
    emits: ['update:modelValue', 'change'],
    template: `
      <select :multiple="multiple" :value="modelValue || ''" @change="$emit('update:modelValue', multiple ? Array.from($event.target.selectedOptions).map((option) => option.value) : $event.target.value); $emit('change', multiple ? Array.from($event.target.selectedOptions).map((option) => option.value) : $event.target.value)">
        <option value="">{{ placeholder || '全部站点' }}</option>
        <slot />
      </select>
    `,
  }),
  ElCheckbox: defineComponent({
    props: { modelValue: Boolean },
    emits: ['update:modelValue'],
    template: '<label><input type="checkbox" :checked="modelValue" @change="$emit(\'update:modelValue\', $event.target.checked)" /><slot /></label>',
  }),
  ElSwitch: defineComponent({
    props: { modelValue: Boolean },
    emits: ['update:modelValue'],
    template: '<input type="checkbox" :checked="modelValue" @change="$emit(\'update:modelValue\', $event.target.checked)" />',
  }),
  ElInputNumber: defineComponent({
    props: { modelValue: Number },
    emits: ['update:modelValue'],
    template: '<input type="number" :value="modelValue" @input="$emit(\'update:modelValue\', Number($event.target.value))" />',
  }),
  ElOption: defineComponent({
    props: { label: String, value: [String, Number], title: String },
    template: '<option :value="value" :title="title">{{ label }}</option>',
  }),
  ElInput: defineComponent({
    props: { modelValue: String, placeholder: String },
    emits: ['update:modelValue'],
    template: '<input :placeholder="placeholder" :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />',
  }),
  ElPagination: defineComponent({
    props: { currentPage: Number, pageSize: Number, pageSizes: { type: Array, default: () => [] } },
    emits: ['current-change', 'size-change'],
    template: `
      <div class="el-pagination-stub" :data-current-page="currentPage" :data-page-size="pageSize" :data-page-sizes="JSON.stringify(pageSizes)">
        <button class="pagination-next" @click="$emit('current-change', Number(currentPage || 1) + 1)">下一页</button>
        <select class="pagination-size" @change="$emit('size-change', Number($event.target.value))">
          <option v-for="size in pageSizes" :key="size" :value="size">{{ size }}</option>
        </select>
      </div>
    `,
  }),
  ElTag: defineComponent({ template: '<span class="el-tag"><slot /></span>' }),
  ElTooltip: defineComponent({ props: { content: String }, template: '<span class="el-tooltip" :data-content="content"><slot /></span>' }),
  ElDropdown: defineComponent({ template: '<div class="el-dropdown"><slot /><slot name="dropdown" /></div>' }),
  ElDropdownMenu: defineComponent({ template: '<div class="el-dropdown-menu"><slot /></div>' }),
  ElDropdownItem: defineComponent({
    props: { disabled: Boolean, command: String },
    emits: ['click'],
    template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
  }),
  ElDialog: defineComponent({
    props: { modelValue: Boolean, title: String, draggable: Boolean, width: String, bodyClass: String, alignCenter: Boolean },
    emits: ['update:modelValue'],
    template: '<div v-if="modelValue" class="el-dialog" :data-draggable="draggable" :data-width="width" :data-align-center="alignCenter"><h2>{{ title }}</h2><div :class="[\'el-dialog__body\', bodyClass]"><slot /></div><slot name="footer" /></div>',
  }),
}

const NcMultiValueFilterStub = defineComponent({
  props: { modelValue: { type: Array, default: () => [] }, options: { type: Array, default: () => [] } },
  emits: ['update:modelValue', 'change'],
  methods: {
    select(event: Event) {
      const values = Array.from((event.target as HTMLSelectElement).selectedOptions).map((option) => option.value).filter(Boolean)
      this.$emit('update:modelValue', values)
      this.$emit('change', values)
    },
  },
  template: '<select multiple :value="modelValue.length ? modelValue : [\'\']" @change="select"><option value="">全部站点</option><option v-for="option in options" :key="option" :value="option">{{ option }}</option></select>',
})

const fullPackagedFeatureSnapshot = {
  'capability.trackside_ap.update': { visible: true, enabled: true },
  'capability.trackside_ap.export': { visible: true, enabled: true },
  'capability.rail_transit.task_control': { visible: true, enabled: true },
  'capability.devices.desktop_actions': { visible: true, enabled: true },
  'capability.ac.external_terminal': { visible: true, enabled: true },
  'capability.desktop_native_integration': { visible: true, enabled: true },
  'rail.zte_trackside_switch_adapter': { visible: true, enabled: true },
  'capability.trackside_ap.wps_sync': { visible: true, enabled: true },
}

const customerPackagedFeatureSnapshot = {
  ...fullPackagedFeatureSnapshot,
  'capability.trackside_ap.wps_sync': { visible: false, enabled: false },
}

describe('TracksideApBusinessView mounted behavior', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    resetUserSelectedExportForTests()
    resetRendererFeaturesForTest()
    for (const method of Object.values(api)) method.mockReset()
    setRendererFeaturesForTest(fullPackagedFeatureSnapshot)
    api.listTracksideApBusiness.mockResolvedValue(page())
    api.getTracksideApConcurrency.mockResolvedValue({ concurrency: 20, options: [10, 20, 50, 100, 200, 500] })
    api.saveTracksideApConcurrency.mockImplementation(async (concurrency: number) => ({
      concurrency,
      options: [10, 20, 50, 100, 200, 500],
    }))
    api.listTracksideWpsTargets.mockResolvedValue([])
    api.updateTracksideWpsTarget.mockResolvedValue({})
    api.testTracksideWpsTarget.mockResolvedValue({ target_code: 'wps_standard_spreadsheet', result: {} })
    api.migrateTracksideWpsLegacyBinding.mockResolvedValue({
      target_code: 'wps_standard_spreadsheet',
      result: { binding_status: 'BOUND', migrated: true },
    })
    api.probeTracksideWpsSheetTabColor.mockResolvedValue({
      target_code: 'wps_standard_spreadsheet',
      result: { sheet_tab_color_verified: true },
    })
    api.probeTracksideWpsColumnWidth.mockResolvedValue({
      target_code: 'wps_standard_spreadsheet',
      result: { column_width_verified: true },
    })
    confirmMocks.confirm.mockReset()
    confirmMocks.confirm.mockResolvedValue(true)
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue(undefined as never)
    api.syncTracksideWpsDocument.mockResolvedValue(task('wps-task', 'RUNNING', 'trackside_ap_wps_sync'))
    api.getTracksideApTask.mockResolvedValue(task('polled-task', 'COMPLETED', 'trackside_ap_optical_update', { status: 'SUCCESS' }))
    api.getTracksideApWpsTask.mockResolvedValue(task('wps-task', 'COMPLETED', 'trackside_ap_wps_sync', { status: 'SUCCESS' }))
    api.getTracksideApOnlineStatus.mockResolvedValue(onlineStatus())
    api.getTracksideApBusinessExportProposal.mockResolvedValue({
      site_id: 'demo',
      site_display_name: '宁波地铁12号线',
      generated_at: '2026-07-21T23:45:01+08:00',
      suggested_name: '宁波地铁12号线_轨旁AP业务_20260721_234501.xlsx',
    })
    for (const method of Object.values(taskApi)) method.mockReset()
    taskApi.listTasks.mockResolvedValue([])
    api.startTracksideApBusinessExport.mockResolvedValue(task('export-task', 'RUNNING', 'trackside_ap_business_export'))
    api.startTracksideApUpdate.mockResolvedValue(task('update-task', 'COMPLETED', 'trackside_ap_optical_update', { status: 'DONE', target_count: 1, success_count: 1 }))
    api.tracksideApBusinessDownloadRequest.mockImplementation((artifactId: string, artifactName: string) => ({
      apiPath: `/api/rail-transit/trackside-ap-business/artifacts/${encodeURIComponent(artifactId)}/download`,
      suggestedName: artifactName,
    }))
    platformMocks.downloadBackendResource.mockReset()
    platformMocks.downloadBackendResource.mockResolvedValue({ status: 'saved', capabilityId: 'cap-1' })
    platformMocks.openExternalUrl.mockReset()
    platformMocks.openExternalUrl.mockResolvedValue({ success: true })
    platformMocks.writeClipboardText.mockReset()
    platformMocks.writeClipboardText.mockResolvedValue({ success: true })
    platformMocks.chooseSavePath.mockReset()
    platformMocks.chooseSavePath.mockResolvedValue({
      cancelled: false,
      path: 'D:\\operator\\宁波地铁12号线_轨旁AP业务_20260721_234501.xlsx',
    })
    platformMocks.hostType = 'browser'
    platformMocks.runtimeBinding = undefined
    platformMocks.v2NativeCollectionScopes = []
    platformMocks.v2RuntimeCollectionOperations = []
    platformMocks.v2LocalSshConfiguration=false
    platformMocks.v2OpticalBatch = false
    platformMocks.v2SwitchBatch = false
    platformMocks.startV2SwitchBatch.mockReset()
    platformMocks.startV2OpticalBatch.mockReset()
    platformMocks.startOpticalBatch.mockReset()
    platformMocks.getOpticalBatch.mockReset()
    platformMocks.stopOpticalBatch.mockReset()
    runtimeReady.mockReset().mockResolvedValue({ model: 'netconsole-v2-integer', schema_version: 1, status: 'ready' })
    parentApi.current.mockReset()
    parentApi.current.mockImplementation(async (scope: { siteId: string; launchId: string }) => ({ site_id: scope.siteId, launch_id: scope.launchId, parent_task_id: null, status: 'idle', items: [] }))
    parentApi.status.mockReset()
    parentApi.archive.mockReset()
    parentApi.start.mockReset()
    parentApi.stop.mockReset()
    parentApi.key.mockReset()
    parentApi.key.mockReturnValue('12345678-1234-4123-8123-123456789abc')
    platformMocks.requestV2NativeCollection.mockReset()
    ;(platformMocks as { recoverV2NativeCollection: unknown }).recoverV2NativeCollection = undefined
    nativeApi.getTracksideApBusinessPage.mockReset()
    nativeApi.getTracksideApInventorySummary.mockReset()
    nativeApi.getTracksideApInventorySummary.mockImplementation(async (scope: { siteId: string; launchId: string }) => ({
      site_id: scope.siteId, launch_id: scope.launchId, inventory_count: 2, planned_count: 1, assigned_station_count: 1, linked_ac_count: 0,
    }))
    nativeApi.getTracksideApSelection.mockReset()
    nativeApi.getTracksideApPlacement.mockReset()
    nativeApi.getTracksideApPlacement.mockRejectedValue(new Error('fixture unavailable'))
    nativeApi.listIntegerCatalogOrganizations.mockReset()
    nativeApi.getIntegerCatalogDevice.mockReset()
    nativeApi.getFitApOpticalPage.mockReset()
    nativeApi.getSwitchLldpPage.mockReset()
    setSiteContextMode('legacy')
    clearSiteContext()
    siteApi.getActiveSite.mockReset()
    siteApi.getActiveSite.mockResolvedValue({ site_id: 'demo', display_name: '宁波地铁12号线' })
    terminalMocks.preflightDeviceTerminalTargets.mockReset()
    terminalMocks.launchDeviceTerminalTargets.mockReset()
    terminalMocks.requestFitApTerminal.mockReset()
    terminalMocks.launchSelectedFitApTerminal.mockReset()
    terminalMocks.showPreflightSkipped.mockReset()
    terminalMocks.showLaunchResult.mockReset()
    terminalMocks.preflightDeviceTerminalTargets.mockResolvedValue({
      terminalType: 'securecrt',
      launchableDevices: ['device-1'],
      skippedDevices: [],
    })
    terminalMocks.launchDeviceTerminalTargets.mockResolvedValue({ success: 1, failed: 0, failures: [] })
    terminalMocks.requestFitApTerminal.mockResolvedValue(null)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn().mockResolvedValue(undefined) },
    })
    localStorage.clear()
    delete (window as Window & { netconsoleDesktop?: unknown }).netconsoleDesktop
  })

  afterEach(() => {
    setSiteContextMode('legacy')
    clearSiteContext()
    resetRendererFeaturesForTest()
    setAppLocale('zh_CN')
    vi.mocked(ElMessageBox.confirm).mockRestore()
    vi.useRealTimers()
  })

  it('shows and refreshes the pinned prior optical parent after a read-only restart', async () => {
    const scope = { siteId: '9', launchId: 'b'.repeat(32) }
    const parentId = '9007199254740993'
    const taskId = '9007199254740994'
    const sessionId = '9007199254740995'
    const digest = 'c'.repeat(64)
    const result = { site_id: scope.siteId, launch_id: scope.launchId, parent_task_id: parentId, status: 'drain_unconfirmed', items: [
      { kind: 'FIT_AP_OPTICAL', scope_target_id: '31', target_id: '31', address_id: '41', role: 'BACKUP', address: '192.0.2.12',
        state: 'drain_unconfirmed', task_id: taskId, session_id: sessionId, fact_count: null, raw_receipt_sha256: digest },
      { kind: 'AC_RESOURCES', scope_target_id: '31', target_id: '51', address_id: '61', role: 'PRIMARY', address: '',
        state: 'queued', task_id: null, session_id: null, fact_count: null, raw_receipt_sha256: null },
    ] }
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    nativeApi.getTracksideApBusinessPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], next_cursor: null })
    runtimeReady.mockResolvedValueOnce({ model: 'netconsole-v2-integer', schema_version: 1, status: 'ready', profile: 'persistent-readonly',
      site_id: scope.siteId, launch_id: scope.launchId, launch_fallback_reason: 'PRIOR_LAUNCH_CLOSE_PROOF_MISSING' })
    parentApi.current.mockResolvedValueOnce(result)
    parentApi.status.mockRejectedValueOnce(new Error('Parent scope could not be verified'))
    const wrapper = await mountView()
    try {
      const panel = wrapper.get('[aria-label="只读轨旁光衰任务"]')
      expect(parentApi.current).toHaveBeenCalledExactlyOnceWith(scope, expect.any(AbortSignal))
      expect(panel.get('[role="status"]').text().replace(/\s+/g, ' ')).toBe(`父任务 Task ${parentId} · 上次任务排空未确认`)
      expect(panel.text()).toContain(`Task ${taskId} · Session ${sessionId} · Facts — · Raw ${digest}`)
      expect(panel.text()).toContain('AC 资源采集 · 设备 51 · 地址 待核对')
      expect(panel.findAll('button').map(item => item.text())).toEqual(['刷新上次轨旁光衰任务'])
      expect(wrapper.find('[aria-label="轨旁光衰批次归档"]').exists()).toBe(false)
      expect(button(wrapper, '更新全部光衰').attributes('disabled')).toBeDefined()
      await button(panel, '刷新上次轨旁光衰任务').trigger('click')
      await flushPromises()
      expect(parentApi.status).toHaveBeenCalledExactlyOnceWith(scope, parentId, expect.any(AbortSignal))
      expect(panel.get('[role="alert"]').text()).toContain('本次未能核对')
      let finishRead!: (value: typeof result) => void
      parentApi.status.mockImplementationOnce(() => new Promise(resolve => { finishRead = resolve }))
      await button(panel, '刷新上次轨旁光衰任务').trigger('click')
      const signal = parentApi.status.mock.lastCall?.[2] as AbortSignal
      markSiteContextSwitching()
      finishRead({ ...result, parent_task_id: '999' })
      await flushPromises()
      expect(signal.aborted).toBe(true)
      expect(wrapper.find('[aria-label="只读轨旁光衰任务"]').exists()).toBe(false)
      expect(parentApi.current).toHaveBeenCalledTimes(1)
      expect(parentApi.start).not.toHaveBeenCalled()
      expect(parentApi.stop).not.toHaveBeenCalled()
      expect(platformMocks.getOpticalBatch).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  })

  it.each([{ site_id: '8' }, { launch_id: 'a'.repeat(32) }])('ignores a prior launch diagnostic outside the desktop scope %o', async (mismatch) => {
    const scope = { siteId: '9', launchId: 'b'.repeat(32) }
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    runtimeReady.mockResolvedValueOnce({ model: 'netconsole-v2-integer', schema_version: 1, status: 'ready', profile: 'persistent-readonly',
      site_id: scope.siteId, launch_id: scope.launchId, launch_fallback_reason: 'PRIOR_LAUNCH_CLOSE_PROOF_MISSING', ...mismatch })
    const wrapper = await mountView()
    try {
      expect(wrapper.find('[aria-label="只读轨旁光衰任务"]').exists()).toBe(false)
      expect(parentApi.current).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  })

  it('reopens the original archived parent and child Raw from the Trackside AP workspace', async () => {
    const scope = { siteId: '9', launchId: 'b'.repeat(32) }
    const parentId = '9007199254740993'
    const taskId = '9007199254740994'
    const sessionId = '9007199254740995'
    const digest = 'c'.repeat(64)
    const item = {
      kind: 'FIT_AP_OPTICAL', scope_target_id: '31', target_id: '31', address_id: '41', ac_id: '51',
      role: 'BACKUP', address: '192.0.2.12', state: 'observed', task_id: taskId, session_id: sessionId,
      fact_count: 1, raw_receipt_sha256: digest,
    }
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    platformMocks.v2OpticalBatch = true
    platformMocks.v2RuntimeCollectionOperations = ['fit-ap', 'ac-fit-ap-resources', 'switch-lldp', 'switch-port-inventory']
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    nativeApi.getTracksideApBusinessPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], next_cursor: null })
    parentApi.archive.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId, next_cursor: null,
      items: [{ parent_task_id: parentId, status: 'partial', role: 'BACKUP', created_at_ns: '1798583123000000000' }] })
    parentApi.status.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId,
      parent_task_id: parentId, status: 'partial', items: [item, { ...item, kind: 'AC_RESOURCES', target_id: '51',
        state: 'failed', task_id: null, session_id: null, raw_receipt_sha256: null, fact_count: null }] })
    opticalRaw.mockReset().mockRejectedValueOnce(new Error('History proof no longer matches'))
      .mockResolvedValueOnce(new TextEncoder().encode('archived transceiver response'))
    const wrapper = await mountView()
    try {
      const archive = wrapper.get('[aria-label="轨旁光衰批次归档"]')
      expect(runtimeReady).not.toHaveBeenCalled()
      expect(parentApi.archive).not.toHaveBeenCalled()
      await button(archive, '查看批次归档').trigger('click')
      await flushPromises()
      expect(parentApi.archive).toHaveBeenCalledExactlyOnceWith(scope, null, expect.any(AbortSignal))
      await button(archive, parentId).trigger('click')
      await flushPromises()
      expect(parentApi.status).toHaveBeenCalledExactlyOnceWith(scope, parentId, expect.any(AbortSignal))
      expect(archive.text()).toContain(taskId + ' / ' + sessionId)
      expect(archive.text()).toContain('192.0.2.12 / 41')
      expect(buttons(archive, '回放 Raw')).toHaveLength(1)
      await button(archive, '回放 Raw').trigger('click')
      await flushPromises()
      expect(archive.get('[role="alert"]').text()).toContain('原始回显无法核对')
      expect(archive.find('pre').exists()).toBe(false)
      await button(archive, '回放 Raw').trigger('click')
      await flushPromises()
      expect(opticalRaw).toHaveBeenNthCalledWith(2, scope, taskId, sessionId, digest, expect.any(AbortSignal))
      expect(archive.get('pre').text()).toBe('archived transceiver response')
      let finishRaw!: (payload: Uint8Array) => void
      opticalRaw.mockImplementationOnce(() => new Promise<Uint8Array>(resolve => { finishRaw = resolve }))
      await button(archive, '回放 Raw').trigger('click')
      const signal = opticalRaw.mock.lastCall?.[4] as AbortSignal
      await button(archive, '收起批次归档').trigger('click')
      finishRaw(new TextEncoder().encode('stale transceiver response'))
      await flushPromises()
      expect(signal.aborted).toBe(true)
      expect(archive.find('pre').exists()).toBe(false)
      expect(parentApi.start).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  })

  it('opens precise organization navigation, filters registered descendants and displays actual Static rail assignments', async () => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const orgId = '9007199254740994'
    const child = { org_id: 4, name: 'Same group', kind: 'other', parent_org_id: orgId }
    const station = { org_id: orgId, name: 'TEST station', kind: 'station', parent_org_id: 1 }
    const row: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: null, planning_state: 'segment_recorded', planning_count: 1,
      organization: { org_id: child.org_id, name: child.name, kind: 'other' },
      association_state: 'reported_ip_match', ap_optical_state: 'unavailable', lldp_observed_at_ns: '100', ap_optical_observed_at_ns: null,
      site: 'TEST station', device_name: 'TEST switch', switch_device_id: '83', switch_address_id: '203',
      switch_vendor: null, interface_name: 'GE1/0/1', link_status: null,
      ap_mac: null, ap_name: 'Planned AP', switch_rx_power: null, switch_optical_status: null,
      ap_rx_power: null, ap_optical_status: null, updated_at: '100',
    }
    const page: NativePage = { site_id: scope.siteId, launch_id: scope.launchId, items: [row],
      next_cursor: null, facts_status: 'available', verified_zero_switch_observations: 0 }
    nativeApi.getTracksideApBusinessPage.mockResolvedValue(page)
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      items: [{ org_id: 1, name: 'Line', kind: 'line', parent_org_id: null }, child, { ...child, org_id: 5, parent_org_id: null }, station],
      has_more: false, next_cursor: null })
    nativeApi.getIntegerCatalogDevice.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: row.fit_ap_id, name: row.ap_name, kind: 'fit_ap', retired: false, org_id: child.org_id },
      controller_id: null, addresses: { items: [], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } })
    nativeApi.getTracksideApPlacement.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, fit_ap_id: row.fit_ap_id,
      ap_name: row.ap_name, organization: row.organization, planning_count: 1, items: [
        { segment_id: 9, from_organization: station, to_organization: { org_id: 6, name: 'End station', kind: 'station' },
          direction: 'up', organization_relation: 'not_endpoint' },
      ], next_cursor: null })
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    platformMocks.v2OpticalBatch = true
    platformMocks.v2RuntimeCollectionOperations = ['fit-ap']
    platformMocks.getOpticalBatch.mockResolvedValue({site_id:scope.siteId,launch_id:scope.launchId,batch_id:null,status:'idle',items:[]})
    const parentResult = {site_id:scope.siteId,launch_id:scope.launchId,parent_task_id:71,status:'partial',items:[
      {kind:'FIT_AP_OPTICAL',scope_target_id:'101',target_id:'101',resource_id:null,address_id:'201',role:'BACKUP',address:'192.0.2.21',state:'observed',reason_code:null,task_id:'301',session_id:'401',fact_count:2,raw_receipt_sha256:'a'.repeat(64),fit_ap_id:'101',ac_id:'82'},
      {kind:'AC_RESOURCES',scope_target_id:'101',target_id:'82',resource_id:null,address_id:'202',role:'PRIMARY',address:'192.0.2.82',state:'failed',reason_code:'credential_unavailable',task_id:null,session_id:null,fact_count:null,raw_receipt_sha256:null,fit_ap_id:null,ac_id:null},
      {kind:'SWITCH_PORT_INVENTORY',scope_target_id:'101',target_id:'83',resource_id:null,address_id:'203',role:'PRIMARY',address:'192.0.2.83',state:'observed',reason_code:null,task_id:'303',session_id:'403',fact_count:4,raw_receipt_sha256:'b'.repeat(64),fit_ap_id:null,ac_id:null},
      {kind:'SWITCH_LLDP',scope_target_id:'101',target_id:'83',resource_id:null,address_id:'203',role:'PRIMARY',address:'192.0.2.83',state:'raw_only',reason_code:null,task_id:'304',session_id:'404',fact_count:null,raw_receipt_sha256:'c'.repeat(64),fit_ap_id:null,ac_id:null},
    ]}
    parentApi.start.mockResolvedValue(parentResult)
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/rail-transit/trackside-ap-business', name: 'rail-trackside-ap-business', component: TracksideApBusinessView },
      { path: '/rail-transit/infrastructure', name: 'rail-transit-infrastructure', component: { template: '<div />' } },
    ] })
    await router.push({ name: 'rail-trackside-ap-business', query: { org_id: orgId, org_site: scope.siteId, org_launch: scope.launchId, org_children: '1' } })
    await router.isReady()
    let wrapper = mount(TracksideApBusinessView, { global: { plugins: [router], directives: { loading: () => undefined }, stubs: {
      ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub,
      NcFloatingWindow: defineComponent({ props: { modelValue: Boolean, title: String }, template: '<div v-if="modelValue"><h2>{{ title }}</h2><slot /></div>' }),
    } } })
    await flushPromises()
    expect(button(wrapper, '更新全部光衰').attributes('disabled')).toBeDefined()
    wrapper.unmount()
    platformMocks.v2RuntimeCollectionOperations = ['fit-ap', 'ac-fit-ap-resources', 'switch-lldp', 'switch-port-inventory']
    const ParentHistoryStub = defineComponent({
      props: { operation: String, deviceId: String, addressId: String, addressRole: String, autoLoad: Boolean },
      template: '<section data-testid="parent-history-stub">{{ operation }} {{ deviceId }} {{ addressId }} {{ addressRole }} {{ autoLoad }}</section>',
    })
    const SwitchOpticalHistoryStub = defineComponent({
      props: { deviceId: String, addressId: String, observedAtNs: String },
      template: '<section />',
    })
    wrapper = mount(TracksideApBusinessView, { global: { plugins: [router], directives: { loading: () => undefined }, stubs: {
      ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub,
      V2CollectionHistoryPanel: ParentHistoryStub, NativeSwitchOpticalHistory: SwitchOpticalHistoryStub,
      NcFloatingWindow: defineComponent({ props: { modelValue: Boolean, title: String }, template: '<div v-if="modelValue"><h2>{{ title }}</h2><slot /></div>' }),
    } } })
    await flushPromises()
    expect(nativeApi.getTracksideApBusinessPage.mock.lastCall?.[1]).toMatchObject({ organizationId: orgId, includeDescendants: true })
    expect(nativeApi.getTracksideApInventorySummary.mock.lastCall?.[1]).toMatchObject({ organizationId: orgId, includeDescendants: true })
    expect(wrapper.text()).toContain('直属组织：Same group · 其他组织')
    expect(wrapper.text()).toContain('已登记区间 1 条')
    await buttons(wrapper, 'Planned AP')[0].trigger('click')
    await flushPromises()
    expect(wrapper.getComponent(SwitchOpticalHistoryStub).props()).toMatchObject({ deviceId: '83', addressId: '203', observedAtNs: undefined })
    const placement = wrapper.get('[aria-label="AP 实际规划及组织归属"]')
    expect(placement.text()).toContain('TEST station · 车站 → End station · 车站')
    expect(placement.text()).toContain('方向 up')
    expect(placement.text()).toContain('直属组织不是该区间端点；不推断异常')
    expect(placement.get('a').attributes('href')).toContain('org_id=4')
    expect(placement.get('a').attributes('href')).toContain(`org_launch=${scope.launchId}`)
    expect(nativeApi.getTracksideApPlacement).toHaveBeenCalledWith(scope, row.fit_ap_id, expect.objectContaining({ signal: expect.anything() }))
    nativeApi.getTracksideApSelection.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, organization_id: orgId,
      organization_name: station.name, include_descendants: true, role: 'PRIMARY', target_count: 41, ready_count: 40, preview_fingerprint: 'a'.repeat(64),
      items: Array.from({length:41}, (_, index) => ({device_id: String(index+1), name: '全站 AP '+(index+1),
        organization_name: child.name, ac_id: index===40 ? null : '82', address_id:'83', address:'192.0.2.8',
        state: index===40 ? 'missing_ac' : 'ready'})) })
    const top = buttons(wrapper, '更新全部光衰')[0]
    expect(top.attributes('disabled')).toBeUndefined()
    await top.trigger('click')
    await flushPromises()
    expect(nativeApi.getTracksideApSelection.mock.lastCall?.[1]).toMatchObject({ organizationId: orgId, includeDescendants: true, role: 'PRIMARY' })
    const preview = wrapper.get('[aria-label="整站 AP 采集范围"]')
    expect(preview.text()).toContain('全部 41 个 AP，基础资料齐备 40 个，待核对 1 个')
    expect(preview.text()).not.toContain('全站 AP 41')
    await buttons(wrapper, '下一组')[0].trigger('click')
    expect(preview.text()).toContain('全站 AP 41')
    expect(preview.text()).toContain('AC 关系未登记')
    expect(platformMocks.requestV2NativeCollection).not.toHaveBeenCalled()
    expect(platformMocks.startOpticalBatch).not.toHaveBeenCalled()
    expect(buttons(wrapper, '采集当前组织全部 AP 光衰')[0].attributes('disabled')).toBeDefined()
    // Changing the exact address role invalidates the previous review. The
    // toolbar starts a fresh review and only the separate confirmation admits
    // the two verified BACKUP targets, never a prior PRIMARY or page subset.
    await preview.get('select').setValue('BACKUP')
    expect(preview.text()).not.toContain('全部 41 个 AP')
    const readyItems = ['101','102'].map((device_id,index)=>({device_id,name:'Backup AP '+device_id,
      organization_name:child.name,ac_id:'82',address_id:String(201+index),address:`192.0.2.${21+index}`,state:'ready'}))
    nativeApi.getTracksideApSelection.mockResolvedValue({site_id:scope.siteId,launch_id:scope.launchId,organization_id:orgId,
      organization_name:station.name,include_descendants:true,role:'BACKUP',target_count:2,ready_count:2,items:readyItems,preview_fingerprint:'b'.repeat(64)})
    await top.trigger('click')
    await flushPromises()
    expect(nativeApi.getTracksideApSelection.mock.lastCall?.[1]).toMatchObject({organizationId:orgId,includeDescendants:true,role:'BACKUP'})
    expect(platformMocks.startOpticalBatch).not.toHaveBeenCalled()
    expect(buttons(wrapper, '采集当前组织全部 AP 光衰')[0].attributes('disabled')).toBeUndefined()
    parentApi.start.mockRejectedValueOnce(new ApiRequestError('范围已变化', 409, 'OPTICAL_AP_SCOPE_CHANGED'))
    await buttons(wrapper, '采集当前组织全部 AP 光衰')[0].trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('请重新预览采集范围')
    expect(buttons(wrapper, '采集当前组织全部 AP 光衰')).toHaveLength(0)
    await top.trigger('click')
    await flushPromises()
    parentApi.start.mockRejectedValueOnce(new ApiRequestError('AC 有多个当前管理地址，请核对设备档案', 422, 'AC_OPTICAL_ADDRESS_AMBIGUOUS'))
    await buttons(wrapper, '采集当前组织全部 AP 光衰')[0].trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('AC 有多个当前管理地址，请核对设备档案')
    expect(buttons(wrapper, '采集当前组织全部 AP 光衰')).toHaveLength(0)
    expect(top.attributes('disabled')).toBeUndefined()
    await top.trigger('click')
    await flushPromises()
    const drainConflict = '所选目标的原采集任务尚未确认排空，本次未创建采集任务。'
    const currentReads = parentApi.current.mock.calls.length
    parentApi.start.mockRejectedValueOnce(new ApiRequestError(drainConflict, 409, 'TRACKSIDE_TARGET_DRAIN_UNCONFIRMED'))
    await buttons(wrapper, '采集当前组织全部 AP 光衰')[0].trigger('click')
    await flushPromises()
    expect(wrapper.get('[aria-label="AP 原生批量任务"] [role="status"]').text()).toBe(drainConflict)
    expect(buttons(wrapper, '采集当前组织全部 AP 光衰')[0].attributes('disabled')).toBeUndefined()
    expect(button(wrapper, '停止批量采集并排空').attributes('disabled')).toBeDefined()
    expect(parentApi.current).toHaveBeenCalledTimes(currentReads)
    parentApi.start.mockClear()
    nativeApi.getTracksideApBusinessPage.mockResolvedValueOnce({ ...page, items: [
      { ...row, link_status: 'UP', switch_rx_power: -3.4, switch_port_observed_at_ns: '110', updated_at: '110' },
    ] })
    await buttons(wrapper, '采集当前组织全部 AP 光衰')[0].trigger('click')
    await flushPromises()
    expect(parentApi.start).toHaveBeenCalledExactlyOnceWith(scope, {
      organization_id:orgId, include_descendants:true, ap_name:null, role:'BACKUP', preview_fingerprint:'b'.repeat(64),
    }, '12345678-1234-4123-8123-123456789abc')
    expect(wrapper.getComponent(SwitchOpticalHistoryStub).props()).toMatchObject({ deviceId: '83', addressId: '203', observedAtNs: '110' })
    expect(wrapper.text()).toContain('AC 资源采集 · 设备 82 · 192.0.2.82（主地址）')
    expect(wrapper.text()).toContain('交换机端口采集 · 设备 83 · 192.0.2.83')
    expect(wrapper.text()).toContain('交换机 LLDP 采集 · 设备 83 · 192.0.2.83')
    expect(wrapper.text()).toContain('Task 303 · Session 403 · Facts 4')
    expect(wrapper.text()).toContain('Raw ' + 'b'.repeat(64))
    const parentHistoryButtons = wrapper.findAll('[data-testid="native-parent-dependency-history"]')
    expect(parentHistoryButtons).toHaveLength(2)
    await parentHistoryButtons[0]!.trigger('click')
    await flushPromises()
    expect(wrapper.findComponent(ParentHistoryStub).props()).toMatchObject({
      operation: 'SWITCH_PORT_INVENTORY', deviceId: '83', addressId: '203', addressRole: 'PRIMARY', autoLoad: true,
    })
    opticalRaw.mockReset()
    expect(platformMocks.downloadBackendResource).not.toHaveBeenCalled()
    platformMocks.downloadBackendResource.mockResolvedValueOnce({ status: 'cancelled' })
    await wrapper.get('[data-testid="native-parent-dependency-raw-save"]').trigger('click')
    await flushPromises()
    expect(platformMocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({
      apiPath: '/api/v2/integer/tasks/history/303/raw',
      query: { site_id: scope.siteId, requested_launch_id: scope.launchId, session_id: '403', receipt_sha256: 'b'.repeat(64) },
      suggestedName: 'netconsole-v2-task-303.raw', filters: [{ name: 'V2 Raw 文件', extensions: ['raw'] }],
    })
    expect(opticalRaw).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('完整原始回显已保存')
    expect(parentApi.start).toHaveBeenCalledTimes(1)
    expect(api.startTracksideApBusinessExport).not.toHaveBeenCalled()
    let finishPortRaw!: (value: Uint8Array) => void
    opticalRaw.mockImplementationOnce(() => new Promise<Uint8Array>(resolve => { finishPortRaw = resolve }))
    const parentRawButtons = wrapper.findAll('[data-testid="native-parent-dependency-raw-read"]')
    await parentRawButtons[0]!.trigger('click')
    const previousSignal = opticalRaw.mock.calls[0]![4] as AbortSignal
    expect(opticalRaw).toHaveBeenNthCalledWith(1, scope, '303', '403', 'b'.repeat(64), previousSignal)
    await parentHistoryButtons[1]!.trigger('click')
    expect(previousSignal.aborted).toBe(true)
    opticalRaw.mockRejectedValueOnce(new Error('persisted evidence unavailable'))
    await parentRawButtons[1]!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('本次采集的原始回显不可用或校验失败')
    expect(wrapper.find('[data-testid="native-parent-dependency-raw-preview"]').exists()).toBe(false)
    opticalRaw.mockResolvedValueOnce(new TextEncoder().encode('verified parent failed LLDP Raw' + 'x'.repeat(8192) + 'full Raw tail'))
    await parentRawButtons[1]!.trigger('click')
    finishPortRaw(new TextEncoder().encode('stale parent port Raw'))
    await flushPromises()
    expect(opticalRaw).toHaveBeenNthCalledWith(2, scope, '304', '404', 'c'.repeat(64), expect.any(AbortSignal))
    expect(opticalRaw).toHaveBeenNthCalledWith(3, scope, '304', '404', 'c'.repeat(64), expect.any(AbortSignal))
    const verifiedRaw = wrapper.get('[data-testid="native-parent-dependency-raw-preview"]').text()
    expect(verifiedRaw).toContain('Task 304 · Session 404')
    expect(verifiedRaw).toContain('verified parent failed LLDP Raw')
    expect(verifiedRaw).toContain('前 8192 字节')
    expect(verifiedRaw).not.toContain('full Raw tail')
    expect(wrapper.text()).not.toContain('stale parent port Raw')
    await wrapper.get('[data-testid="native-parent-dependency-raw-save"]').trigger('click')
    await flushPromises()
    expect(platformMocks.downloadBackendResource).toHaveBeenLastCalledWith({
      apiPath: '/api/v2/integer/tasks/history/304/raw',
      query: { site_id: scope.siteId, requested_launch_id: scope.launchId, session_id: '404', receipt_sha256: 'c'.repeat(64) },
      suggestedName: 'netconsole-v2-task-304.raw', filters: [{ name: 'V2 Raw 文件', extensions: ['raw'] }],
    })
    expect(wrapper.text()).toContain('完整原始回显已保存。')
    expect(opticalRaw).toHaveBeenCalledTimes(3)
    opticalRaw.mockImplementationOnce(async (_scope, _taskId, _sessionId, _receipt, signal: AbortSignal) => {
      await new Promise<void>(resolve => signal.addEventListener('abort', () => resolve(), { once: true }))
      return new TextEncoder().encode('stale parent result after status refresh')
    })
    await parentRawButtons[1]!.trigger('click')
    const refreshSignal = opticalRaw.mock.calls[3]![4] as AbortSignal
    let finishSave!: (result: { status: 'saved' }) => void
    platformMocks.downloadBackendResource.mockImplementationOnce(() => new Promise(resolve => { finishSave = resolve }))
    const parentSave = wrapper.get('[data-testid="native-parent-dependency-raw-save"]')
    await parentSave.trigger('click')
    expect(parentSave.attributes('disabled')).toBeDefined()
    await parentSave.trigger('click')
    expect(platformMocks.downloadBackendResource).toHaveBeenCalledTimes(3)
    parentApi.status.mockResolvedValueOnce({ ...parentResult, items: parentResult.items.map(item => item.kind === 'SWITCH_LLDP'
      ? { ...item, task_id: '305', session_id: '405', raw_receipt_sha256: 'd'.repeat(64) } : item) })
    await buttons(wrapper, '刷新批次状态')[0]!.trigger('click')
    await flushPromises()
    expect(parentApi.status).toHaveBeenCalledWith(scope, 71, expect.any(AbortSignal))
    expect(refreshSignal.aborted).toBe(true)
    expect(wrapper.find('[aria-label="所选 AC 或交换机依赖项采集历史"]').exists()).toBe(false)
    await wrapper.findAll('[data-testid="native-parent-dependency-history"]')[1]!.trigger('click')
    finishSave({ status: 'saved' })
    await flushPromises()
    expect(wrapper.text()).not.toContain('完整原始回显已保存。')
    expect(wrapper.get('[data-testid="native-parent-dependency-raw-save"]').attributes('disabled')).toBeUndefined()
    expect(platformMocks.startOpticalBatch).not.toHaveBeenCalled()
    // Selecting the same-named unrelated organization by exact identity
    // neither includes the prior station nor infers a shared plan.
    await wrapper.findAll('select')[0].setValue('org:5')
    await buttons(wrapper, '查询')[0].trigger('click')
    await flushPromises()
    expect(nativeApi.getTracksideApBusinessPage.mock.lastCall?.[1]).toMatchObject({ organizationId: '5', includeDescendants: true })
    expect(wrapper.text()).not.toContain('全部 41 个 AP')
    expect(api.listTracksideApBusiness).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('shows verified last collection states and real sample time without inferring planning or live reachability', async () => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    nativeApi.getTracksideApBusinessPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      items: [], next_cursor: null, facts_status: 'available', verified_zero_switch_observations: 0 })
    nativeApi.getTracksideApInventorySummary.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      inventory_count: 3, planned_count: 0, assigned_station_count: 3, linked_ac_count: 3,
      status_basis: 'last_verified_observation', status_facts: 'available',
      last_reported_online_count: 1, last_reported_offline_count: 1, unknown_count: 1,
      oldest_status_observed_at_ns: '100', newest_status_observed_at_ns: '110',
      planning_target_count: null, completion_rate: null })
    const wrapper = await mountView()
    const summary = wrapper.get('[data-testid="native-trackside-inventory-summary"]')
    expect(summary.text()).toContain('最近采集在线1')
    expect(summary.text()).toContain('最近采集离线1')
    expect(summary.text()).toContain('状态未知1')
    expect(summary.text()).toContain('最近一次采集状态')
    expect(summary.find('small[title]').attributes('title')).toContain('110 ns')
    expect(summary.text()).toContain('规划目标及完成率未知')
    expect(api.listTracksideApBusiness).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('queries and exports the exact unplanned AP scope across pages without changing the whole-group scope', async () => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const row: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: null, planning_state: 'not_recorded',
      association_state: 'not_observed', ap_optical_state: 'not_observed',
      lldp_observed_at_ns: null, ap_optical_observed_at_ns: null, site: null, device_name: null,
      switch_vendor: null, interface_name: null, link_status: null, ap_mac: null, ap_name: 'Unplanned AP',
      switch_rx_power: null, switch_optical_status: null, ap_rx_power: null, ap_optical_status: null, updated_at: null,
    }
    nativeApi.getTracksideApBusinessPage.mockImplementation(async (_scope, options) => ({
      site_id: scope.siteId, launch_id: scope.launchId, items: [row],
      next_cursor: options.after ? null : row.fit_ap_id, scanned_count: 44,
      facts_status: 'available', verified_zero_switch_observations: 0,
      optical_threshold_dbm: null, optical_settings_version: null,
    }))
    platformMocks.hostType = 'electron'
    platformMocks.v2LocalSshConfiguration = true
    platformMocks.runtimeBinding = scope
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const wrapper = await mountView()
    try {
      await flushPromises()
      await wrapper.get('select[aria-label="区间资料筛选"]').setValue('not_recorded')
      await flushPromises()
      expect(nativeApi.getTracksideApBusinessPage.mock.lastCall?.[1]).toMatchObject({planningState:'not_recorded',after:undefined})
      expect(wrapper.text()).toContain('基础资料范围总数（非观测匹配数）')
      expect(wrapper.text()).toContain('本页资料与观测筛选结果')
      await buttons(wrapper, '下一页')[0].trigger('click')
      await flushPromises()
      expect(nativeApi.getTracksideApBusinessPage.mock.lastCall?.[1]).toMatchObject({planningState:'not_recorded',after:row.fit_ap_id})
      await buttons(wrapper, '导出当前范围与观测筛选 Excel（跨页）')[0].trigger('click')
      await flushPromises()
      expect(platformMocks.downloadBackendResource).toHaveBeenLastCalledWith(expect.objectContaining({
        query:{site_id:scope.siteId,requested_launch_id:scope.launchId,mode:'filtered',planning_state:'not_recorded',
          expected_optical_settings_version: 'none'},
      }))
      expect(nativeApi.getTracksideApInventorySummary.mock.lastCall?.[1]).not.toHaveProperty('planningState')
      expect(platformMocks.startOpticalBatch).not.toHaveBeenCalled()
      expect(api.listTracksideApBusiness).not.toHaveBeenCalled()
      markSiteContextSwitching()
      await flushPromises()
      setActiveSiteContext({site_id:scope.siteId,revision:scope.launchId})
      await flushPromises()
      expect(wrapper.get('select[aria-label="区间资料筛选"]').element).toHaveProperty('value','')
    } finally {
      wrapper.unmount()
    }
  })

  it('uses the same pinned business optical anomaly filter for the page and cross-page workbook', async () => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const row: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: null, planning_state: 'not_recorded',
      association_state: 'reported_ip_match', ap_optical_state: 'observed', optical_abnormal: true,
      lldp_observed_at_ns: '100', ap_optical_observed_at_ns: '101', site: 'TEST station', device_name: 'switch',
      switch_vendor: null, interface_name: 'GE1/0/1', link_status: 'UP', ap_mac: 'aa:bb:cc:dd:ee:ff', ap_name: 'AP',
      switch_rx_power: null, switch_optical_status: null, ap_rx_power: -8, ap_optical_status: null, updated_at: '101',
    }
    const page: NativePage = { site_id: scope.siteId, launch_id: scope.launchId,
      items: [row], next_cursor: null, scanned_count: 8, facts_status: 'available', verified_zero_switch_observations: 0,
      optical_threshold_dbm: -7.5, optical_settings_version: 'd'.repeat(64) }
    nativeApi.getTracksideApBusinessPage.mockResolvedValue(page)
    platformMocks.hostType = 'electron'
    platformMocks.v2LocalSshConfiguration = true
    platformMocks.runtimeBinding = scope
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const wrapper = await mountView()
    const downloadError = vi.spyOn(ElMessage, 'error').mockImplementation(() => '' as never)
    try {
      await wrapper.findAll('.toolbar input[type="checkbox"]')[0].setValue(true)
      await flushPromises()
      expect(nativeApi.getTracksideApBusinessPage.mock.lastCall?.[1]).toMatchObject({ opticalAnomalyOnly: true, after: undefined })
      expect(wrapper.text()).toContain('本页观测筛选结果')
      platformMocks.downloadBackendResource.mockResolvedValueOnce({ status: 'failed' })
      await buttons(wrapper, '导出当前范围与观测筛选 Excel（跨页）')[0].trigger('click')
      await flushPromises()
      expect(platformMocks.downloadBackendResource.mock.lastCall?.[0].query).toMatchObject({
        site_id: scope.siteId, requested_launch_id: scope.launchId, mode: 'filtered', optical_anomaly_only: '1',
        expected_optical_settings_version: page.optical_settings_version,
      })
      expect(downloadError).toHaveBeenCalledWith(expect.stringContaining('请刷新轨旁 AP 页面后重试'))

      nativeApi.getTracksideApBusinessPage.mockResolvedValue({ ...page, optical_threshold_dbm: -7.4, optical_settings_version: 'e'.repeat(64) })
      await buttons(wrapper, '刷新')[0].trigger('click')
      await flushPromises()
      await buttons(wrapper, '导出本页显示 Excel')[0].trigger('click')
      await flushPromises()
      expect(platformMocks.downloadBackendResource.mock.lastCall?.[0].query).toMatchObject({
        mode: 'selected', selected_ids: row.fit_ap_id, expected_optical_settings_version: 'e'.repeat(64),
      })
      expect(platformMocks.downloadBackendResource.mock.lastCall?.[0].query).not.toHaveProperty('optical_anomaly_only')
    } finally {
      downloadError.mockRestore()
      wrapper.unmount()
    }
  })

  it('runs the original mature workspace on scoped integer inventory, real global filters and no legacy calls', async () => {
    const a = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const b = { siteId: '9007199254740994', launchId: 'b'.repeat(32) }
    platformMocks.hostType = 'electron'
    platformMocks.v2LocalSshConfiguration=true
    platformMocks.runtimeBinding = a
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: a.siteId, revision: a.launchId })
    const row: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: null, planning_state: 'not_recorded',
      association_state: 'not_observed', ap_optical_state: 'observed',
      lldp_observed_at_ns: null, ap_optical_observed_at_ns: '101',
      site: 'TEST station', device_name: null, switch_vendor: null, interface_name: null,
      link_status: null, ap_mac: null, ap_name: 'TEST unplanned AP', switch_rx_power: null,
      switch_optical_status: null, ap_rx_power: 0, ap_optical_status: null, updated_at: '101',
    }
    const first: NativePage = {
      site_id: a.siteId, launch_id: a.launchId, items: [row], next_cursor: row.fit_ap_id,
      facts_status: 'available', verified_zero_switch_observations: 1,
    }
    let completeLate!: (page: NativePage) => void
    nativeApi.getTracksideApBusinessPage.mockResolvedValueOnce(first)
      .mockResolvedValueOnce(first)
      .mockResolvedValueOnce({...first,scanned_count:1,next_cursor:null})
      .mockResolvedValueOnce({...first,scanned_count:1,next_cursor:null})
      .mockResolvedValueOnce({...first,scanned_count:1,next_cursor:null})
      .mockResolvedValueOnce(first)
      .mockReturnValueOnce(new Promise<NativePage>((resolve) => { completeLate = resolve }))
      .mockResolvedValueOnce({ ...first, site_id: b.siteId, launch_id: b.launchId, items: [], next_cursor: null })
    nativeApi.listIntegerCatalogOrganizations.mockImplementation(async (siteId: string, options: { afterId?: string }) => ({
      site_id: siteId, launch_id: platformMocks.runtimeBinding?.launchId,
      items: options.afterId ? [{ org_id: 2, name: 'TEST station', kind: 'depot', parent_org_id: null }]
        : [{ org_id: 1, name: 'TEST station', kind: 'station', parent_org_id: null }],
      has_more: !options.afterId, next_cursor: options.afterId ? null : 1,
    }))
    const wrapper = await mountView()
    expect(wrapper.find('[data-testid="native-trackside-workspace"]').exists()).toBe(true)
    const table = wrapper.getComponent(NcDataTableStub)
    const columns = table.props('columns') as Array<{ key: string; displayValue: (value: NativeRow) => string }>
    expect(columns.map((column) => column.key)).toEqual(TRACKSIDE_AP_COLUMNS.map(([key]) => key))
    expect(table.props('data')).toEqual([row])
    expect(columns.find((column) => column.key === 'ap_rx_power')?.displayValue(row)).toBe('0')
    expect(columns.find((column) => column.key === 'switch_rx_power')?.displayValue(row)).toBe('未知')
    expect(wrapper.text()).toContain('不要求区间规划')
    expect(wrapper.text()).toContain('不是 AP 离线数量')
    expect(wrapper.get('[data-testid="native-trackside-inventory-summary"]').text()).toContain('筛选资源总数2')
    expect(wrapper.text()).toContain('基础资料统计，不代表在线率')
    expect(wrapper.text()).not.toContain(String(row.fit_ap_id))
    await wrapper.get('input[placeholder="AP 名称（全局）"]').setValue('unplanned')
    await wrapper.get('input[placeholder="交换机、接口、MAC、AP 全局检索"]').setValue('GE1/0/1')
    expect(wrapper.get('select').text()).toContain('TEST station · 车站')
    expect(wrapper.get('select').text()).toContain('TEST station · 车辆段')
    await wrapper.get('select').setValue('org:1')
    await buttons(wrapper, '查询')[0].trigger('click')
    await flushPromises()
    expect(nativeApi.getTracksideApBusinessPage.mock.calls[1][1]).toMatchObject({ apName: 'unplanned', station: '', stationId: '1', query: 'GE1/0/1' })
    expect(nativeApi.getTracksideApInventorySummary.mock.calls[1][1]).toMatchObject({ apName: 'unplanned', station: '', stationId: '1' })
    await wrapper.findAll('select')[1].setValue('observed')
    await flushPromises()
    await wrapper.findAll('select')[2].setValue('not_observed')
    await flushPromises()
    expect(nativeApi.getTracksideApBusinessPage.mock.lastCall?.[1]).toMatchObject({apName:'unplanned',stationId:'1',query:'GE1/0/1',
      opticalState:'observed',associationState:'not_observed',after:undefined})
    await buttons(wrapper, '导出当前范围与观测筛选 Excel（跨页）')[0].trigger('click')
    await flushPromises()
    expect(platformMocks.downloadBackendResource).toHaveBeenLastCalledWith(expect.objectContaining({
      apiPath:'/api/v2/integer/catalog/trackside-ap/export',
      query:{site_id:a.siteId,requested_launch_id:a.launchId,mode:'filtered',ap_name:'unplanned',station_id:'1',query:'GE1/0/1',
        optical_state:'observed',association_state:'not_observed'}}))
    await wrapper.findAll('select')[1].setValue('')
    await flushPromises()
    await wrapper.findAll('select')[2].setValue('')
    await flushPromises()

    await buttons(wrapper, '下一页')[0].trigger('click')
    const late = nativeApi.getTracksideApBusinessPage.mock.calls[6][1]
    expect(late.after).toBe(row.fit_ap_id)
    markSiteContextSwitching()
    expect(late.signal.aborted).toBe(true)
    platformMocks.runtimeBinding = b
    setActiveSiteContext({ site_id: b.siteId, revision: b.launchId })
    completeLate(first)
    await flushPromises()
    expect(wrapper.getComponent(NcDataTableStub).props('data')).toEqual([])
    expect(nativeApi.getTracksideApBusinessPage.mock.calls[7][0]).toEqual(b)
    expect(nativeApi.getTracksideApBusinessPage.mock.calls[7][1]).toMatchObject({ apName: '', station: '' })
    expect(api.listTracksideApBusiness).not.toHaveBeenCalled()
    expect(api.getTracksideApConcurrency).not.toHaveBeenCalled()
    expect(siteApi.getActiveSite).not.toHaveBeenCalled()
    expect(taskApi.listTasks).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('filters actual optical and association evidence across native pages without fabricating global counts or exporting other rows', async () => {
    const a = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const b = { siteId: '9007199254740994', launchId: 'b'.repeat(32) }
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = a
    platformMocks.v2LocalSshConfiguration=true
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: a.siteId, revision: a.launchId })
    const base: NativeRow = {
      fit_ap_id: 10, ac_id: 3, planning_state: 'not_recorded',
      association_state: 'not_observed', ap_optical_state: 'observed',
      lldp_observed_at_ns: null, ap_optical_observed_at_ns: '101',
      site: 'TEST station', device_name: null, switch_vendor: null, interface_name: null,
      link_status: null, ap_mac: null, ap_name: 'Measured zero AP', switch_rx_power: null,
      switch_optical_status: null, ap_rx_power: 0, ap_optical_status: null, updated_at: '101',
    }
    const ambiguous: NativeRow = { ...base, fit_ap_id: 11, ap_name: 'Ambiguous AP', association_state: 'ambiguous',
      ap_optical_state: 'ambiguous', ap_rx_power: null, ap_optical_observed_at_ns: null, updated_at: null }
    const noRx: NativeRow = { ...base, fit_ap_id: 12, ap_name: 'No RX AP', ap_optical_state: 'rx_unavailable', ap_rx_power: null }
    const unavailable: NativeRow = { ...base, fit_ap_id: 13, ap_name: 'Unavailable AP', association_state: 'unavailable',
      ap_optical_state: 'unavailable', ap_rx_power: null, ap_optical_observed_at_ns: null, updated_at: null }
    const lateAmbiguous={...ambiguous,fit_ap_id:57,ap_name:'Later AP'}
    nativeApi.getTracksideApBusinessPage.mockImplementation(async (scope, options) => {
      if (scope.siteId===b.siteId) return {...scope,site_id:b.siteId,launch_id:b.launchId,items:[base],next_cursor:null,
        facts_status:'available',verified_zero_switch_observations:0}
      const page={site_id:a.siteId,launch_id:a.launchId,facts_status:'available' as const,verified_zero_switch_observations:1}
      if (options.opticalState==='unavailable') return {...page,items:[unavailable],next_cursor:null,
        facts_status:'unavailable',verified_zero_switch_observations:null,scanned_count:1}
      if (options.opticalState==='rx_unavailable') throw new Error('scope limit')
      if (options.opticalState==='ambiguous') {
        if (options.associationState==='not_observed') return {...page,items:[],next_cursor:null,scanned_count:57}
        if (options.after===11) return {...page,items:[lateAmbiguous],next_cursor:null,scanned_count:46}
        return {...page,items:[ambiguous],next_cursor:11,scanned_count:57}
      }
      return {...page,items:[base,ambiguous,noRx],next_cursor:12}
    })
    nativeApi.getTracksideApInventorySummary.mockResolvedValue({ site_id: a.siteId, launch_id: a.launchId,
      inventory_count: 4, planned_count: 0, assigned_station_count: 4, linked_ac_count: 4 })
    nativeApi.listIntegerCatalogOrganizations.mockImplementation(async (siteId: string) => ({
      site_id: siteId, launch_id: platformMocks.runtimeBinding?.launchId, items: [], has_more: false, next_cursor: null,
    }))
    const wrapper = await mountView()
    const evidence = () => wrapper.get('[data-testid="native-trackside-page-evidence"]').text()
    expect(evidence()).toContain('本页事实覆盖（其余页未核查）')
    expect(evidence()).toContain('已观测收光 1')
    expect(evidence()).toContain('观测无收光值 1')
    expect(evidence()).toContain('光衰观测歧义 1')
    expect(wrapper.get('[data-testid="native-trackside-inventory-summary"]').text()).toContain('筛选资源总数4')
    const filters = wrapper.findAll('select')
    expect(filters.length).toBe(4)
    await filters[1].setValue('ambiguous')
    await flushPromises()
    expect(nativeApi.getTracksideApBusinessPage.mock.lastCall?.[1]).toMatchObject({after:undefined,opticalState:'ambiguous'})
    expect(wrapper.getComponent(NcDataTableStub).props('data')).toEqual([ambiguous])
    expect(evidence()).toContain('本次核查 57 个基础资料 AP，返回 1 条匹配')
    expect(wrapper.get('[data-testid="native-trackside-inventory-summary"]').text()).toContain('基础资料范围总数（非观测匹配数）4')
    await buttons(wrapper, '复制本页筛选结果')[0].trigger('click')
    await flushPromises()
    const copied = platformMocks.writeClipboardText.mock.calls[0][0] as string
    expect(copied).toContain('Ambiguous AP')
    expect(copied).not.toContain('Measured zero AP')
    expect(copied).not.toContain('No RX AP')
    await buttons(wrapper,'导出本页显示 Excel')[0].trigger('click')
    await flushPromises()
    expect(platformMocks.downloadBackendResource).toHaveBeenLastCalledWith(expect.objectContaining({
      apiPath:'/api/v2/integer/catalog/trackside-ap/export',query:{site_id:a.siteId,requested_launch_id:a.launchId,mode:'selected',selected_ids:'11'}}))
    await buttons(wrapper,'选择本页 AP')[0].trigger('click')
    await buttons(wrapper,'导出已选 AP Excel（最多64）')[0].trigger('click')
    await flushPromises()
    expect(platformMocks.downloadBackendResource).toHaveBeenLastCalledWith(expect.objectContaining({
      apiPath:'/api/v2/integer/catalog/trackside-ap/export',query:{site_id:a.siteId,requested_launch_id:a.launchId,mode:'selected',selected_ids:'11'}}))

    await filters[2].setValue('not_observed')
    await flushPromises()
    expect(nativeApi.getTracksideApBusinessPage.mock.lastCall?.[1]).toMatchObject({after:undefined,opticalState:'ambiguous',associationState:'not_observed'})
    expect(wrapper.getComponent(NcDataTableStub).props('data')).toEqual([])
    await filters[2].setValue('')
    await flushPromises()
    await buttons(wrapper, '下一页')[0].trigger('click')
    await flushPromises()
    expect(nativeApi.getTracksideApBusinessPage.mock.lastCall?.[1]).toMatchObject({ after: 11,opticalState:'ambiguous' })
    expect(wrapper.getComponent(NcDataTableStub).props('data')).toEqual([lateAmbiguous])
    expect(evidence()).toContain('本次核查 46 个基础资料 AP，返回 1 条匹配')
    expect(wrapper.get('[aria-label="待采集 AP"]').text()).toContain('Ambiguous AP')
    await wrapper.findAll('select')[1].setValue('rx_unavailable')
    await flushPromises()
    expect(wrapper.text()).toContain('观测筛选未能核实')
    expect(wrapper.getComponent(NcDataTableStub).props('emptyText')).toBe('未读取已核实结果')
    await wrapper.findAll('select')[1].setValue('unavailable')
    await flushPromises()
    expect(nativeApi.getTracksideApBusinessPage.mock.lastCall?.[1]).toMatchObject({after:undefined,opticalState:'unavailable'})
    expect(wrapper.getComponent(NcDataTableStub).props('data')).toEqual([unavailable])
    expect(wrapper.text()).toContain('当前动态事实不可用')
    markSiteContextSwitching()
    platformMocks.runtimeBinding = b
    nativeApi.getTracksideApInventorySummary.mockResolvedValue({ site_id: b.siteId, launch_id: b.launchId,
      inventory_count: 1, planned_count: 0, assigned_station_count: 1, linked_ac_count: 1 })
    setActiveSiteContext({ site_id: b.siteId, revision: b.launchId })
    await flushPromises()
    expect(wrapper.getComponent(NcDataTableStub).props('data')).toEqual([base])
    expect(evidence()).toContain('光衰事实不可用 0')
    expect(api.listTracksideApBusiness).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('checks a bounded explicit cross-page AP selection with exact fresh Catalog addresses, never dispatching during selection', async () => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const first: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: 3, planning_state: 'not_recorded', association_state: 'unavailable',
      ap_optical_state: 'unavailable', lldp_observed_at_ns: null, ap_optical_observed_at_ns: null,
      site: 'TEST station A', device_name: null, switch_vendor: null, interface_name: null, link_status: null,
      ap_mac: null, ap_name: 'First AP', switch_rx_power: null, switch_optical_status: null,
      ap_rx_power: null, ap_optical_status: null, updated_at: null,
    }
    const second = { ...first, fit_ap_id: '9007199254740997', ap_name: 'Second AP', site: 'TEST station B' }
    const unselected = { ...second, fit_ap_id: '9007199254740998', ap_name: 'Unselected AP' }
    const page = { site_id: scope.siteId, launch_id: scope.launchId, items: [first], next_cursor: first.fit_ap_id,
      facts_status: 'unavailable' as const, verified_zero_switch_observations: null }
    nativeApi.getTracksideApBusinessPage.mockResolvedValueOnce(page)
      .mockResolvedValue({ ...page, items: [second, unselected], next_cursor: null })
    nativeApi.getIntegerCatalogDevice.mockImplementation(async (_site: string, id: string) => ({
      site_id: scope.siteId, launch_id: scope.launchId, device: { device_id: id, name: id === first.fit_ap_id ? first.ap_name : second.ap_name, kind: 'fit_ap', retired: false, org_id: 1 },
      controller_id: 3, addresses: { items: [
        { address_id: id === first.fit_ap_id ? 41 : 42, role: 'PRIMARY', address: '192.0.2.11' },
        ...(id === first.fit_ap_id ? [{ address_id: 43, role: 'BACKUP', address: '192.0.2.12' }] : []),
      ], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null },
    }))
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], has_more: false })
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const wrapper = await mountView()
    await wrapper.get('.table-row input[type="checkbox"]').setValue(true)
    await buttons(wrapper, '下一页')[0].trigger('click')
    await flushPromises()
    await wrapper.findAll('.table-row input[type="checkbox"]')[0].setValue(true)
    const basket = wrapper.get('[aria-label="待采集 AP"]')
    expect(basket.text()).toContain('已选择 2 个 AP')
    expect(basket.text()).toContain('TEST station A')
    expect(basket.text()).toContain('TEST station B')
    await basket.get('select').setValue('BACKUP')
    await buttons(wrapper, '核对采集目标')[0].trigger('click')
    await flushPromises()
    expect(basket.text()).toContain('已核实 1 个目标，1 个目标待核查')
    expect(basket.text()).toContain('First AP · 192.0.2.12')
    expect(basket.text()).toContain('Second AP：未能核实唯一所选管理地址')
    expect(nativeApi.getIntegerCatalogDevice.mock.calls.map(call => call[1])).toEqual([first.fit_ap_id, second.fit_ap_id])
    expect(platformMocks.requestV2NativeCollection).not.toHaveBeenCalled()
    expect(api.startTracksideApUpdate).not.toHaveBeenCalled()
    markSiteContextSwitching()
    await flushPromises()
    expect(wrapper.find('[aria-label="待采集 AP"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('collects only deduplicated exact linked switches from selected trackside APs via the mature native batch panel',async()=>{
    const scope={siteId:'9007199254740993',launchId:'a'.repeat(32)}
    const base:NativeRow={fit_ap_id:31,ac_id:3,planning_state:'not_recorded',association_state:'reported_ip_match',
      ap_optical_state:'not_observed',lldp_observed_at_ns:'1000000000',ap_optical_observed_at_ns:null,site:'TEST station',
      device_name:'Switch A',switch_device_id:11,switch_address_id:25,switch_vendor:null,interface_name:'GE1/0/1',link_status:null,
      ap_mac:null,ap_name:'AP A',switch_rx_power:null,switch_optical_status:null,ap_rx_power:null,ap_optical_status:null,updated_at:null}
    const rows=[base,{...base,fit_ap_id:32,ap_name:'AP A duplicate'},
      {...base,fit_ap_id:33,ap_name:'AP B',device_name:'Switch B',switch_device_id:12,switch_address_id:22},
      {...base,fit_ap_id:34,ap_name:'AP unknown',association_state:'ambiguous',switch_device_id:null,switch_address_id:null},
      {...base,fit_ap_id:35,ap_name:'AP conflict A',device_name:'Switch C',switch_device_id:13,switch_address_id:23},
      {...base,fit_ap_id:36,ap_name:'AP conflict B',device_name:'Switch C',switch_device_id:13,switch_address_id:24}]
    nativeApi.getTracksideApBusinessPage.mockResolvedValue({site_id:scope.siteId,launch_id:scope.launchId,items:rows,next_cursor:null,facts_status:'observed',verified_zero_switch_observations:false})
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({site_id:scope.siteId,launch_id:scope.launchId,items:[],has_more:false,next_cursor:null})
    nativeApi.getIntegerCatalogDevice.mockImplementation(async(_site:string,id:string)=>({
      site_id:scope.siteId,launch_id:scope.launchId,device:{device_id:id,kind:'switch',retired:false},
      addresses:{items:id==='11'?[{address_id:21,role:'PRIMARY',address:'192.0.2.21'},{address_id:25,role:'BACKUP',address:'192.0.2.25'}]:
        [{address_id:22,role:'PRIMARY',address:'192.0.2.22'}],has_more:false,next_cursor:null},
    }))
    platformMocks.hostType='electron'
    platformMocks.runtimeBinding=scope
    platformMocks.v2SwitchBatch=true
    platformMocks.startV2SwitchBatch.mockResolvedValue({status:'completed',items:[
      {device_id:'11',address_id:'25',role:'BACKUP',address:'192.0.2.25',status:'observed',task_id:'101',session_id:'201',fact_count:2,raw_receipt_sha256:'b'.repeat(64)},
      {device_id:'12',address_id:'22',role:'PRIMARY',address:'192.0.2.22',status:'observed',task_id:'102',session_id:'202',fact_count:0,raw_receipt_sha256:'c'.repeat(64)},
    ]})
    setSiteContextMode('v2-product')
    setActiveSiteContext({site_id:scope.siteId,revision:scope.launchId})
    const wrapper=mount(TracksideApBusinessView,{global:{directives:{loading:()=>undefined},stubs:{...ElementStubs,NcDataTable:NcDataTableStub,NcMultiValueFilter:NcMultiValueFilterStub,V2CollectionHistoryPanel:true}}})
    await flushPromises()
    await button(wrapper,'选择本页 AP').trigger('click')
    await button(wrapper,'核对所选 AP 上联交换机').trigger('click')
    const basket=wrapper.get('[aria-label="所选 AP 上联交换机采集"]')
    expect(basket.text()).toContain('6 个 AP，2 台已核实上联交换机')
    expect(basket.text()).toContain('AP unknown：未确认')
    expect(basket.text()).toContain('AP conflict A、AP conflict B：同一交换机存在不同观测地址')
    const choices=basket.get('select[aria-label="选择交换机"]')
    expect(choices.findAll('option').map(item=>item.attributes('value'))).toEqual(['11','12'])
    await choices.setValue(['11','12'])
    await flushPromises()
    expect(basket.get('select[aria-label="Switch A 管理地址"]').findAll('option').map(item=>item.attributes('value'))).toEqual(['','25'])
    const start=()=>basket.findAll('button').find(item=>item.text()==='开始交换机批量采集')!
    expect(start().attributes('disabled')).toBeDefined()
    await basket.get('select[aria-label="Switch A 管理地址"]').setValue('25')
    await basket.get('select[aria-label="Switch B 管理地址"]').setValue('22')
    await basket.get('select[aria-label="交换机批量采集类型"]').setValue('switch-lldp')
    expect(platformMocks.startV2SwitchBatch).not.toHaveBeenCalled()
    await start().trigger('click')
    await flushPromises()
    expect(platformMocks.startV2SwitchBatch).toHaveBeenCalledExactlyOnceWith({request_id:expect.stringMatching(/^[a-f0-9]{32}$/),operation:'switch-lldp',targets:[
      {device_id:'11',address_id:'25',role:'BACKUP',address:'192.0.2.25'},
      {device_id:'12',address_id:'22',role:'PRIMARY',address:'192.0.2.22'}]})
    expect(basket.text()).toContain('已完成 2 台交换机采集')
    expect(nativeApi.getTracksideApBusinessPage).toHaveBeenCalledTimes(2)
    expect(api.startTracksideApUpdate).not.toHaveBeenCalled()
    markSiteContextSwitching()
    await flushPromises()
    expect(wrapper.find('[aria-label="所选 AP 上联交换机采集"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it.each(['full', 'stop'] as const)('reads selected registered optical addresses and copies only actual facts (%s)', async scenario => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const base: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: 3, planning_state: 'not_recorded', association_state: 'unavailable',
      ap_optical_state: 'unavailable', lldp_observed_at_ns: null, ap_optical_observed_at_ns: null,
      site: 'TEST station A', device_name: null, switch_vendor: null, interface_name: null, link_status: null,
      ap_mac: null, ap_name: '=Read AP', switch_rx_power: null, switch_optical_status: null,
      ap_rx_power: null, ap_optical_status: null, updated_at: null,
    }
    const rows = [base, { ...base, fit_ap_id: '9007199254740997', ap_name: 'Absent AP' },
      { ...base, fit_ap_id: '9007199254740998', ap_name: 'Unavailable AP' }]
    const addresses = new Map(rows.map((row, index) => [String(row.fit_ap_id), { address_id: String(41 + index), role: 'BACKUP', address: `192.0.2.${11 + index}` }]))
    nativeApi.getTracksideApBusinessPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      items: rows, next_cursor: null, facts_status: 'unavailable', verified_zero_switch_observations: null })
    nativeApi.getIntegerCatalogDevice.mockImplementation(async (_site: string, id: string) => ({
      site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: id, name: rows.find(row => String(row.fit_ap_id) === id)?.ap_name, kind: 'fit_ap', retired: false, org_id: 1 },
      controller_id: 3, addresses: { items: [addresses.get(id)], has_more: false, next_cursor: null },
      ports: { items: [], has_more: false, next_cursor: null },
    }))
    const stamp = '1797990123456789012'
    const observed = { interface: 'GE1/0/1', ac_id: 3, source_id: 4, generation_id: 1, observed_at_ns: stamp, rx_dbm: 0, tx_dbm: null }
    let finishSecond!: () => void
    nativeApi.getFitApOpticalPage.mockImplementation(async (target: { fitApId: string; addressId: string }) => {
      if (scenario === 'stop' && target.fitApId === rows[1].fit_ap_id) await new Promise<void>(resolve => { finishSecond = resolve })
      return {
        site_id: scope.siteId, launch_id: scope.launchId,
        fit_ap_id: target.fitApId, address_id: target.fitApId === rows[2].fit_ap_id ? '999' : target.addressId,
        next_cursor: target.fitApId === base.fit_ap_id ? 'GE1/0/2' : null,
        items: target.fitApId === base.fit_ap_id ? [observed, { ...observed, interface: '@port', rx_dbm: null, tx_dbm: -7.5 }] : [],
      }
    })
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], has_more: false })
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    platformMocks.v2RuntimeCollectionOperations = ['fit-ap']
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const wrapper = await mountView()
    await buttons(wrapper, '选择本页 AP')[0].trigger('click')
    await wrapper.get('[aria-label="待采集 AP"] select').setValue('BACKUP')
    await buttons(wrapper, '核对采集目标')[0].trigger('click')
    await flushPromises()
    await buttons(wrapper, '查询已核实地址当前光衰')[0].trigger('click')
    await flushPromises()
    if (scenario === 'stop') {
      await buttons(wrapper, '停止查询')[0].trigger('click')
      expect(nativeApi.getFitApOpticalPage.mock.calls[1][1].signal.aborted).toBe(true)
      finishSecond()
      await flushPromises()
    }
    expect(nativeApi.getFitApOpticalPage.mock.calls.map(call => call[0])).toEqual((scenario === 'stop' ? rows.slice(0, 2) : rows).map(row => ({
      ...scope, fitApId: row.fit_ap_id, addressId: addresses.get(String(row.fit_ap_id))?.address_id,
    })))
    expect(platformMocks.requestV2NativeCollection).not.toHaveBeenCalled()
    const review = wrapper.get('[aria-label="已选地址光衰查询"]')
    expect(review.text()).toContain('实际返回 2 条观测')
    expect(review.text()).toContain('1 个地址还有记录')
    if (scenario === 'full') {
      expect(review.text()).toContain('1 个无观测')
      expect(review.text()).toContain('1 个未读或不可读取')
      expect(review.text()).toContain('Absent AP · 192.0.2.12：无当前已核实事实')
      expect(review.text()).toContain('Unavailable AP · 192.0.2.13：当前事实不可读取')
    } else {
      expect(review.text()).toContain('查询已停止')
      expect(review.text()).toContain('0 个无观测')
      expect(review.text()).toContain('2 个未读或不可读取')
      expect(review.text()).toContain('Absent AP · 192.0.2.12：未读取')
      expect(review.text()).toContain('Unavailable AP · 192.0.2.13：未读取')
    }
    await buttons(wrapper, '复制已读取光衰事实')[0].trigger('click')
    await flushPromises()
    const output = platformMocks.writeClipboardText.mock.calls[0][0] as string
    const lines = output.split('\r\n')
    expect(lines).toHaveLength(3)
    expect(lines[1]).toContain("'=Read AP\t备用\t192.0.2.11\tGE1/0/1\t0\t未知")
    expect(lines[2]).toContain("'@port\t未知\t-7.5")
    expect(lines[1]).toContain(`'${stamp}`)
    expect(output).not.toContain('Absent AP')
    expect(output).not.toContain('Unavailable AP')
    // Site switch clears all previous queried content and export affordance.
    markSiteContextSwitching()
    await flushPromises()
    expect(wrapper.find('[aria-label="已选地址光衰查询"]').exists()).toBe(false)
    expect(buttons(wrapper, '复制已读取光衰事实')).toHaveLength(0)
    wrapper.unmount()
  })

  it.each(['next', 'list-pages', 'empty-tail', 'ac-drift', 'failure', 'site-switch', 'stop'] as const)('continues one exact optical address across multiple ACs without mixing pages (%s)', async scenario => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const base: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: 3, planning_state: 'not_recorded', association_state: 'unavailable',
      ap_optical_state: 'unavailable', lldp_observed_at_ns: null, ap_optical_observed_at_ns: null,
      site: 'TEST station', device_name: null, switch_vendor: null, interface_name: null, link_status: null,
      ap_mac: null, ap_name: 'AP from AC 3', switch_rx_power: null, switch_optical_status: null,
      ap_rx_power: null, ap_optical_status: null, updated_at: null,
    }
    const rows = [base, { ...base, fit_ap_id: '9007199254740997', ac_id: 4, ap_name: 'AP from AC 4' }]
    nativeApi.getTracksideApBusinessPage.mockImplementation(async (_scope, options) => ({ site_id: scope.siteId, launch_id: scope.launchId,
      items: scenario === 'list-pages' ? [options.after ? rows[1] : rows[0]] : rows,
      next_cursor: scenario === 'list-pages' && !options.after ? base.fit_ap_id : null,
      facts_status: 'unavailable', verified_zero_switch_observations: null }))
    let drift = false
    nativeApi.getIntegerCatalogDevice.mockImplementation(async (_site: string, id: string) => {
      const row = rows.find(item => item.fit_ap_id === id)!
      return { site_id: scope.siteId, launch_id: scope.launchId,
        device: { device_id: id, name: row.ap_name, kind: 'fit_ap', retired: false, org_id: 1 },
        controller_id: drift && id === base.fit_ap_id ? 8 : row.ac_id,
        addresses: { items: [{ address_id: id, role: 'PRIMARY', address: id === base.fit_ap_id ? '192.0.2.11' : '192.0.2.12' }], has_more: false, next_cursor: null },
        ports: { items: [], has_more: false, next_cursor: null } }
    })
    let release!: () => void
    nativeApi.getFitApOpticalPage.mockImplementation(async (target: { fitApId: string; addressId: string }, options: { after?: string }) => {
      if (options.after) {
        if (scenario === 'failure') throw new Error('read failed')
        if (scenario === 'site-switch' || scenario === 'stop') await new Promise<void>(resolve => { release = resolve })
      }
      const row = rows.find(item => item.fit_ap_id === target.fitApId)!
      if (scenario === 'empty-tail' && options.after) return { site_id: scope.siteId, launch_id: scope.launchId,
        fit_ap_id: target.fitApId, address_id: target.addressId, next_cursor: null, items: [] }
      return { site_id: scope.siteId, launch_id: scope.launchId, fit_ap_id: target.fitApId, address_id: target.addressId,
        next_cursor: row === base && !options.after ? 'GE1/0/1' : null, items: [{
          interface: options.after ? 'GE1/0/2' : 'GE1/0/1', ac_id: row.ac_id, source_id: row.ac_id, generation_id: 1,
          observed_at_ns: '1797990123456789012', rx_dbm: options.after ? -8 : row === base ? -3 : -4, tx_dbm: null,
        }] }
    })
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], has_more: false })
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    platformMocks.v2LocalSshConfiguration = true
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const wrapper = await mountView()
    await buttons(wrapper, '选择本页 AP')[0].trigger('click')
    if (scenario === 'list-pages') {
      await buttons(wrapper, '下一页')[0].trigger('click')
      await flushPromises()
      expect(nativeApi.getTracksideApBusinessPage.mock.lastCall?.[1].after).toBe(base.fit_ap_id)
      await buttons(wrapper, '选择本页 AP')[0].trigger('click')
      await buttons(wrapper, '导出已选 AP Excel（最多64）')[0].trigger('click')
      await flushPromises()
      expect(platformMocks.downloadBackendResource).toHaveBeenLastCalledWith(expect.objectContaining({
        query: { site_id: scope.siteId, requested_launch_id: scope.launchId, mode: 'selected',
          selected_ids: rows.map(row => row.fit_ap_id).join(',') },
      }))
      await buttons(wrapper, '导出本页显示 Excel')[0].trigger('click')
      await flushPromises()
      expect(platformMocks.downloadBackendResource).toHaveBeenLastCalledWith(expect.objectContaining({
        query: { site_id: scope.siteId, requested_launch_id: scope.launchId, mode: 'selected', selected_ids: rows[1].fit_ap_id },
      }))
    }
    await buttons(wrapper, '核对采集目标')[0].trigger('click')
    await flushPromises()
    await buttons(wrapper, '查询已核实地址当前光衰')[0].trigger('click')
    await flushPromises()
    expect(buttons(wrapper, '下一页光衰')).toHaveLength(1)
    drift = scenario === 'ac-drift'
    await buttons(wrapper, '下一页光衰')[0].trigger('click')
    await flushPromises()
    if (scenario === 'site-switch' || scenario === 'stop') {
      if (scenario === 'site-switch') markSiteContextSwitching()
      else await buttons(wrapper, '停止查询')[0].trigger('click')
      release()
      await flushPromises()
    }
    if (scenario === 'site-switch') {
      expect(wrapper.find('[aria-label="已选地址光衰查询"]').exists()).toBe(false)
    } else {
      const review = wrapper.get('[aria-label="已选地址光衰查询"]')
      expect(review.text()).toContain('AP from AC 4')
      expect(review.text()).toContain('-4')
      if (scenario === 'next' || scenario === 'list-pages') {
        expect(nativeApi.getFitApOpticalPage.mock.lastCall?.[0]).toEqual({ ...scope, fitApId: base.fit_ap_id, addressId: base.fit_ap_id })
        expect(nativeApi.getFitApOpticalPage.mock.lastCall?.[1]).toMatchObject({ after: 'GE1/0/1' })
        expect(review.text()).toContain('第 2 页')
        expect(review.text()).toContain('GE1/0/2')
        expect(buttons(wrapper, '下一页光衰')).toHaveLength(0)
      } else {
        expect(review.text()).not.toContain('GE1/0/2')
        expect(review.text()).toContain(scenario === 'stop' ? '未读取' : scenario === 'empty-tail' ? '本页无记录' : '当前事实不可读取')
        if (scenario === 'empty-tail') expect(review.text()).toContain('0 个无观测')
        if (scenario === 'ac-drift') expect(nativeApi.getFitApOpticalPage).toHaveBeenCalledTimes(2)
      }
      await buttons(wrapper, '复制已读取光衰事实')[0].trigger('click')
      await flushPromises()
      const output = platformMocks.writeClipboardText.mock.lastCall?.[0] as string
      expect(output).toContain('AP from AC 4')
      if (scenario === 'next' || scenario === 'list-pages') {
        expect(output).toContain('AP from AC 3')
        expect(output).toContain('GE1/0/2')
        expect(output).not.toContain('\t-3\t')
        await buttons(wrapper, '返回光衰首页')[0].trigger('click')
        await flushPromises()
        expect(nativeApi.getFitApOpticalPage.mock.lastCall?.[1].after).toBeUndefined()
        expect(wrapper.get('[aria-label="已选地址光衰查询"]').text()).not.toContain('GE1/0/2')
      } else expect(output).not.toContain('AP from AC 3')
    }
    expect(platformMocks.requestV2NativeCollection).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['raw-only', 'operator-stop', 'site-change','drain-unconfirmed','start-unconfirmed','start-old-batch','reopen-active','target-drift','prepare-unconfirmed'] as const)('uses ordinary runtime selected AP collection, exact readback and safe queue stop (%s)', async scenario => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const base: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: 3, planning_state: 'not_recorded', association_state: 'unavailable',
      ap_optical_state: 'unavailable', lldp_observed_at_ns: null, ap_optical_observed_at_ns: null,
      site: 'TEST station A', device_name: null, switch_vendor: null, interface_name: null, link_status: null,
      ap_mac: null, ap_name: 'First AP', switch_rx_power: null, switch_optical_status: null,
      ap_rx_power: null, ap_optical_status: null, updated_at: null,
    }
    const rows = [base, { ...base, fit_ap_id: '9007199254740997', ap_name: 'Second AP' },
      { ...base, fit_ap_id: '9007199254740998', ap_name: 'Third AP' }]
    const addresses = new Map(rows.map((row, index) => [String(row.fit_ap_id), { address_id: String(41 + index), role: 'PRIMARY', address: `192.0.2.${11 + index}` }]))
    nativeApi.getTracksideApBusinessPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      items: rows, next_cursor: null, facts_status: 'unavailable', verified_zero_switch_observations: null })
    nativeApi.getIntegerCatalogDevice.mockImplementation(async (_site: string, id: string) => ({
      site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: id, name: rows.find(row => String(row.fit_ap_id) === id)?.ap_name, kind: 'fit_ap', retired: false, org_id: 1 },
      controller_id: 3, addresses: { items: [addresses.get(id)], has_more: false, next_cursor: null },
      ports: { items: [], has_more: false, next_cursor: null },
    }))
    nativeApi.getFitApOpticalPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      fit_ap_id: base.fit_ap_id, address_id: '41', next_cursor: null, items: [
        { interface: 'GE1/0/1', ac_id: 3, source_id: 4, generation_id: 1, observed_at_ns: '101', rx_dbm: -7, tx_dbm: null },
      ] })
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], has_more: false })
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    platformMocks.v2RuntimeCollectionOperations = ['fit-ap']
    platformMocks.v2OpticalBatch = true
    const batchId = 'e'.repeat(32)
    const targets = rows.map((row,index) => ({device_id:String(row.fit_ap_id),address_id:String(41+index),
      ac_id:'3',role:'PRIMARY',address:`192.0.2.${11+index}`}))
    let finish!: (result: unknown) => void
    const unconfirmedReadback = {site_id:scope.siteId,launch_id:scope.launchId,batch_id:batchId,status:'completed' as const,
      items:targets.map((target,index)=>({...target,name:rows[index].ap_name,state:index===0?'observed' as const:'not_submitted' as const,
        task_id:index===0?'11':null,session_id:index===0?'21':null,raw_receipt_sha256:index===0?'a'.repeat(64):null,
        fact_count:index===0?1:null,reason:null}))}
    platformMocks.startOpticalBatch.mockResolvedValue({status:scenario==='start-unconfirmed'||scenario==='start-old-batch'?'unconfirmed':'accepted',batchId})
    if (scenario==='reopen-active') platformMocks.getOpticalBatch.mockResolvedValueOnce({
      ...unconfirmedReadback,status:'running',
      items:targets.map((target,index)=>({...target,name:rows[index].ap_name,state:'running',task_id:null,session_id:null,raw_receipt_sha256:null,fact_count:null,reason:null})),
    })
    else platformMocks.getOpticalBatch.mockResolvedValueOnce({site_id:scope.siteId,launch_id:scope.launchId,batch_id:null,status:'idle',items:[]})
    if (scenario === 'start-unconfirmed') platformMocks.getOpticalBatch.mockResolvedValueOnce(unconfirmedReadback)
    else if (scenario === 'start-old-batch') platformMocks.getOpticalBatch.mockResolvedValueOnce({
      ...unconfirmedReadback,batch_id:'f'.repeat(32),
      items:unconfirmedReadback.items.map(item=>({...item,name:'PREVIOUS BATCH',role:'BACKUP',address:'192.0.2.99'})),
    })
    else platformMocks.getOpticalBatch.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    platformMocks.stopOpticalBatch.mockResolvedValue({status:'running'})
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const HistoryStub = defineComponent({ props: { siteId: [String, Number], launchId: String, operation: String, deviceId: [String, Number], addressId: [String, Number] },
      template: '<div data-testid="batch-history-stub">{{ siteId }} {{ launchId }} {{ operation }} {{ deviceId }} {{ addressId }}</div>' })
    const wrapper = mount(TracksideApBusinessView, { global: { directives: { loading: () => undefined }, stubs: {
      ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub, V2CollectionHistoryPanel: HistoryStub,
    } } })
    await flushPromises()
    if (scenario==='reopen-active') {
      const stop=buttons(wrapper,'停止批量采集并排空')[0]
      expect(stop.attributes('disabled')).toBeUndefined()
      await stop.trigger('click')
      await flushPromises()
      expect(platformMocks.stopOpticalBatch).toHaveBeenCalledExactlyOnceWith(scope,batchId)
      expect(platformMocks.startOpticalBatch).not.toHaveBeenCalled()
      wrapper.unmount()
      return
    }
    await buttons(wrapper, '选择本页 AP')[0].trigger('click')
    await buttons(wrapper, '核对采集目标')[0].trigger('click')
    await flushPromises()
    expect(platformMocks.requestV2NativeCollection).not.toHaveBeenCalled()
    await button(wrapper, 'First AP').trigger('click')
    await flushPromises()
    const opticalReadsBeforeBatch = nativeApi.getFitApOpticalPage.mock.calls.length
    await buttons(wrapper, '采集所选光衰')[0].trigger('click')
    await flushPromises()
    expect(platformMocks.startOpticalBatch).toHaveBeenCalledExactlyOnceWith(targets)
    expect(platformMocks.requestV2NativeCollection).not.toHaveBeenCalled()
    if (scenario === 'start-old-batch') {
      const basket = wrapper.get('[aria-label="AP 原生批量任务"]')
      expect(basket.text()).not.toContain('PREVIOUS BATCH')
      expect(basket.text()).toContain('未能核实')
      expect(buttons(wrapper,'停止批量采集并排空')[0].attributes('disabled')).toBeDefined()
      expect(platformMocks.stopOpticalBatch).not.toHaveBeenCalled()
      platformMocks.getOpticalBatch.mockResolvedValueOnce(unconfirmedReadback)
      await buttons(wrapper,'刷新批次状态')[0].trigger('click')
      await flushPromises()
      expect(basket.text()).toContain('First AP · 192.0.2.11：实际事实及原始数据已经核证')
      wrapper.unmount()
      return
    }
    if (scenario === 'start-unconfirmed') {
      const basket = wrapper.get('[aria-label="AP 原生批量任务"]')
      expect(platformMocks.getOpticalBatch).toHaveBeenCalledTimes(2)
      expect(basket.text()).toContain('First AP · 192.0.2.11：实际事实及原始数据已经核证 · 1 条')
      expect(basket.text()).toContain('Task 11 · Session 21')
      expect(basket.text()).toContain(`Raw ${'a'.repeat(64)}`)
      expect(nativeApi.getFitApOpticalPage.mock.calls.length).toBeGreaterThan(opticalReadsBeforeBatch)
      expect(basket.text()).not.toContain('启动结果未确认，请刷新当前批次状态。')
      wrapper.unmount()
      return
    }
    if (scenario === 'operator-stop') {
      await buttons(wrapper, '停止批量采集并排空')[0].trigger('click')
      expect(platformMocks.stopOpticalBatch).toHaveBeenCalledWith(scope,batchId)
    } else if (scenario === 'site-change') {
      markSiteContextSwitching()
      await flushPromises()
    }
    if (scenario==='prepare-unconfirmed') {
      const unresolved={site_id:scope.siteId,launch_id:scope.launchId,batch_id:batchId,status:'drain_unconfirmed',
        items:targets.map((target,index)=>({...target,name:rows[index].ap_name,state:index===0?'drain_unconfirmed':'not_submitted',
          task_id:index===0?'11':null,session_id:index===0?'21':null,raw_receipt_sha256:null,fact_count:null,
          reason:index===0?'admission_terminal_unconfirmed':null}))}
      finish(unresolved)
      await flushPromises()
      const basket=wrapper.get('[aria-label="AP 原生批量任务"]')
      expect(basket.text()).toContain('原生采集准备失败，原任务结束状态未确认')
      expect(buttons(wrapper,'查看该地址采集历史')).toHaveLength(0)
      platformMocks.stopOpticalBatch.mockResolvedValueOnce({...unresolved,status:'partial',items:unresolved.items.map((item,index)=>
        index===0?{...item,state:'failed',reason:'native_preparation_failed'}:item)})
      await buttons(wrapper,'重新确认原任务排空')[0].trigger('click')
      await flushPromises()
      expect(basket.text()).toContain('原生采集准备失败，原任务已结束，未执行采集')
      expect(basket.text()).toContain('Task 11 · Session 21')
      expect(buttons(wrapper,'查看该地址采集历史')).toHaveLength(0)
      expect(platformMocks.startOpticalBatch).toHaveBeenCalledTimes(1)
      wrapper.unmount()
      return
    }
    if (scenario==='target-drift') {
      finish({site_id:scope.siteId,launch_id:scope.launchId,batch_id:batchId,status:'partial',
        items:targets.map((target,index)=>({...target,name:rows[index].ap_name,state:index===0?'failed':index===1?'cancelled':'not_submitted',
          task_id:index===1?'12':null,session_id:index===1?'22':null,raw_receipt_sha256:null,fact_count:null,
          reason:index===0?'target_scope_changed_before_admission':index===1?'target_scope_changed_after_admission':null}))})
      await flushPromises()
      const basket=wrapper.get('[aria-label="AP 原生批量任务"]')
      expect(basket.text()).toContain('目标资料已变化，未创建采集任务，请重新核对')
      expect(basket.text()).toContain('目标资料已变化，已取消原任务，未执行采集')
      expect(basket.text()).toContain('Task 12 · Session 22')
      expect(buttons(wrapper,'查看该地址采集历史')).toHaveLength(0)
      expect(platformMocks.startOpticalBatch).toHaveBeenCalledTimes(1)
      wrapper.unmount()
      return
    }
    finish({site_id:scope.siteId,launch_id:scope.launchId,batch_id:batchId,status:scenario==='drain-unconfirmed'?'drain_unconfirmed':scenario==='raw-only'?'partial':'cancelled',
      items:targets.map((target,index)=>({...target,name:rows[index].ap_name,
        state:index===0?'observed':index===1&&scenario==='raw-only'?'raw_only':index===1&&scenario==='drain-unconfirmed'?'drain_unconfirmed':'not_submitted',
        task_id:index===0?'11':index===1&&scenario==='raw-only'?'12':null,session_id:index===0?'21':index===1&&scenario==='raw-only'?'22':null,
        raw_receipt_sha256:index===0?'a'.repeat(64):index===1&&scenario==='raw-only'?'b'.repeat(64):null,fact_count:index===0?1:null,reason:null}))})
    await flushPromises()
    expect(platformMocks.requestV2NativeCollection).not.toHaveBeenCalled()
    if (scenario === 'site-change') {
      expect(wrapper.find('[aria-label="AP 原生批量任务"]').exists()).toBe(false)
      wrapper.unmount()
      return
    }
    if (scenario==='drain-unconfirmed') {
      expect(wrapper.text()).toContain('停止排空未确认')
      platformMocks.stopOpticalBatch.mockResolvedValueOnce({site_id:scope.siteId,launch_id:scope.launchId,batch_id:batchId,status:'partial',
        items:targets.map((target,index)=>({...target,name:rows[index].ap_name,state:index===0?'observed':index===1?'failed':'not_submitted',
          task_id:index===0?'11':index===1?'12':null,session_id:index===0?'21':index===1?'22':null,
          raw_receipt_sha256:index===0?'a'.repeat(64):index===1?'b'.repeat(64):null,fact_count:index===0?1:null,reason:null}))})
      await buttons(wrapper,'重新确认原任务排空')[0].trigger('click'); await flushPromises()
      expect(platformMocks.stopOpticalBatch).toHaveBeenCalledWith(scope,batchId)
      expect(wrapper.text()).toContain('Second AP · 192.0.2.12：采集失败 · 原始数据已核证')
      expect(wrapper.text()).toContain('Facts 1')
      await buttons(wrapper,'查看该地址采集历史')[1].trigger('click')
      await flushPromises()
      expect(wrapper.get('[data-testid="batch-history-stub"]').text()).toContain('FIT_AP_OPTICAL 9007199254740997 42')
      expect(platformMocks.startOpticalBatch).toHaveBeenCalledTimes(1)
      expect(platformMocks.requestV2NativeCollection).not.toHaveBeenCalled()
      wrapper.unmount()
      return
    }
    const basket = wrapper.get('[aria-label="AP 原生批量任务"]')
    expect(basket.text()).toContain('First AP · 192.0.2.11：实际事实及原始数据已经核证 · 1 条')
    expect(basket.text()).toContain(scenario === 'raw-only'
      ? 'Second AP · 192.0.2.12：原始数据已保存，事实未发布'
      : 'Second AP · 192.0.2.12：未提交')
    expect(basket.text()).toContain('Third AP · 192.0.2.13：未提交')
    expect(basket.text()).toContain('Task 11 · Session 21')
    expect(basket.text()).toContain('Facts 1')
    expect(basket.text()).toContain(`Raw ${'a'.repeat(64)}`)
    expect(nativeApi.getFitApOpticalPage.mock.calls.length).toBeGreaterThan(opticalReadsBeforeBatch)
    const counts = basket.get('[data-testid="native-ap-batch-counts"]').text()
    expect(counts).toContain('已完成读回 1')
    expect(counts).toContain(scenario === 'raw-only' ? '待核对结果 1' : '待核对结果 0')
    expect(counts).toContain(scenario === 'raw-only' ? '待处理或未提交 1' : '待处理或未提交 2')
    const historyButtons = buttons(wrapper, '查看该地址采集历史')
    expect(historyButtons).toHaveLength(scenario === 'raw-only' ? 2 : 1)
    if (scenario === 'raw-only') {
      opticalRaw.mockReset()
      let finishFirstRaw!: (value: Uint8Array) => void
      opticalRaw.mockImplementationOnce(() => new Promise<Uint8Array>(resolve => { finishFirstRaw = resolve }))
      opticalRaw.mockResolvedValueOnce(new TextEncoder().encode('Second AP optical raw'))
      await historyButtons[0].trigger('click')
      await wrapper.get('[data-testid="native-optical-batch-raw-read"]').trigger('click')
      const previousSignal = opticalRaw.mock.calls[0]![4] as AbortSignal
      expect(opticalRaw).toHaveBeenNthCalledWith(1, scope, '11', '21', 'a'.repeat(64), previousSignal)
      await historyButtons[1].trigger('click')
      expect(previousSignal.aborted).toBe(true)
      await wrapper.get('[data-testid="native-optical-batch-raw-read"]').trigger('click')
      await flushPromises()
      expect(opticalRaw).toHaveBeenNthCalledWith(2, scope, '12', '22', 'b'.repeat(64), expect.any(AbortSignal))
      finishFirstRaw(new TextEncoder().encode('First AP stale optical raw'))
      await flushPromises()
      const preview = wrapper.get('[data-testid="native-optical-batch-raw-preview"]')
      expect(preview.text()).toContain('Task 12 · Session 22')
      expect(preview.text()).toContain('Second AP optical raw')
      expect(wrapper.text()).not.toContain('First AP stale optical raw')
      const save = wrapper.get('[data-testid="native-optical-batch-raw-save"]')
      platformMocks.downloadBackendResource.mockResolvedValueOnce({ status: 'failed' })
      await save.trigger('click')
      await flushPromises()
      expect(wrapper.get('[aria-label="所选 AP 地址采集历史"] [role="alert"]').text()).toBe('原始回显保存失败，可重试。')
      platformMocks.downloadBackendResource.mockResolvedValueOnce({ status: 'started' })
      await save.trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('浏览器已开始下载原始回显。')
      expect(wrapper.text()).not.toContain('完整原始回显已保存。')
      expect(platformMocks.downloadBackendResource).toHaveBeenCalledTimes(2)
      expect(platformMocks.downloadBackendResource).toHaveBeenLastCalledWith({
        apiPath: '/api/v2/integer/tasks/history/12/raw',
        query: { site_id: scope.siteId, requested_launch_id: scope.launchId, session_id: '22', receipt_sha256: 'b'.repeat(64) },
        suggestedName: 'netconsole-v2-task-12.raw', filters: [{ name: 'V2 Raw 文件', extensions: ['raw'] }],
      })
      expect(opticalRaw).toHaveBeenCalledTimes(2)
    } else await historyButtons[0].trigger('click')
    const history = wrapper.get('[data-testid="batch-history-stub"]').text()
    expect(history).toContain(`${scope.siteId} ${scope.launchId} FIT_AP_OPTICAL ${rows[scenario === 'raw-only' ? 1 : 0].fit_ap_id} ${scenario === 'raw-only' ? '42' : '41'}`)
    expect(api.startTracksideApUpdate).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['next', 'list-pages', 'empty-tail', 'ac-drift', 'failure', 'site-switch', 'stop'] as const)('continues one exact optical address across multiple ACs without mixing pages (%s)', async scenario => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const base: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: 3, planning_state: 'not_recorded', association_state: 'unavailable',
      ap_optical_state: 'unavailable', lldp_observed_at_ns: null, ap_optical_observed_at_ns: null,
      site: 'TEST station', device_name: null, switch_vendor: null, interface_name: null, link_status: null,
      ap_mac: null, ap_name: 'AP from AC 3', switch_rx_power: null, switch_optical_status: null,
      ap_rx_power: null, ap_optical_status: null, updated_at: null,
    }
    const rows = [base, { ...base, fit_ap_id: '9007199254740997', ac_id: 4, ap_name: 'AP from AC 4' }]
    nativeApi.getTracksideApBusinessPage.mockImplementation(async (_scope, options) => ({ site_id: scope.siteId, launch_id: scope.launchId,
      items: scenario === 'list-pages' ? [options.after ? rows[1] : rows[0]] : rows,
      next_cursor: scenario === 'list-pages' && !options.after ? base.fit_ap_id : null,
      facts_status: 'unavailable', verified_zero_switch_observations: null }))
    let drift = false
    nativeApi.getIntegerCatalogDevice.mockImplementation(async (_site: string, id: string) => {
      const row = rows.find(item => item.fit_ap_id === id)!
      return { site_id: scope.siteId, launch_id: scope.launchId,
        device: { device_id: id, name: row.ap_name, kind: 'fit_ap', retired: false, org_id: 1 },
        controller_id: drift && id === base.fit_ap_id ? 8 : row.ac_id,
        addresses: { items: [{ address_id: id, role: 'PRIMARY', address: id === base.fit_ap_id ? '192.0.2.11' : '192.0.2.12' }], has_more: false, next_cursor: null },
        ports: { items: [], has_more: false, next_cursor: null } }
    })
    let release!: () => void
    nativeApi.getFitApOpticalPage.mockImplementation(async (target: { fitApId: string; addressId: string }, options: { after?: string }) => {
      if (options.after) {
        if (scenario === 'failure') throw new Error('read failed')
        if (scenario === 'site-switch' || scenario === 'stop') await new Promise<void>(resolve => { release = resolve })
      }
      const row = rows.find(item => item.fit_ap_id === target.fitApId)!
      if (scenario === 'empty-tail' && options.after) return { site_id: scope.siteId, launch_id: scope.launchId,
        fit_ap_id: target.fitApId, address_id: target.addressId, next_cursor: null, items: [] }
      return { site_id: scope.siteId, launch_id: scope.launchId, fit_ap_id: target.fitApId, address_id: target.addressId,
        next_cursor: row === base && !options.after ? 'GE1/0/1' : null, items: [{
          interface: options.after ? 'GE1/0/2' : 'GE1/0/1', ac_id: row.ac_id, source_id: row.ac_id, generation_id: 1,
          observed_at_ns: '1797990123456789012', rx_dbm: options.after ? -8 : row === base ? -3 : -4, tx_dbm: null,
        }] }
    })
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], has_more: false })
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    platformMocks.v2LocalSshConfiguration = true
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const wrapper = await mountView()
    await buttons(wrapper, '选择本页 AP')[0].trigger('click')
    if (scenario === 'list-pages') {
      await buttons(wrapper, '下一页')[0].trigger('click')
      await flushPromises()
      expect(nativeApi.getTracksideApBusinessPage.mock.lastCall?.[1].after).toBe(base.fit_ap_id)
      await buttons(wrapper, '选择本页 AP')[0].trigger('click')
      await buttons(wrapper, '导出已选 AP Excel（最多64）')[0].trigger('click')
      await flushPromises()
      expect(platformMocks.downloadBackendResource).toHaveBeenLastCalledWith(expect.objectContaining({
        query: { site_id: scope.siteId, requested_launch_id: scope.launchId, mode: 'selected',
          selected_ids: rows.map(row => row.fit_ap_id).join(',') },
      }))
      await buttons(wrapper, '导出本页显示 Excel')[0].trigger('click')
      await flushPromises()
      expect(platformMocks.downloadBackendResource).toHaveBeenLastCalledWith(expect.objectContaining({
        query: { site_id: scope.siteId, requested_launch_id: scope.launchId, mode: 'selected', selected_ids: rows[1].fit_ap_id },
      }))
    }
    await buttons(wrapper, '核对采集目标')[0].trigger('click')
    await flushPromises()
    await buttons(wrapper, '查询已核实地址当前光衰')[0].trigger('click')
    await flushPromises()
    expect(buttons(wrapper, '下一页光衰')).toHaveLength(1)
    drift = scenario === 'ac-drift'
    await buttons(wrapper, '下一页光衰')[0].trigger('click')
    await flushPromises()
    if (scenario === 'site-switch' || scenario === 'stop') {
      if (scenario === 'site-switch') markSiteContextSwitching()
      else await buttons(wrapper, '停止查询')[0].trigger('click')
      release()
      await flushPromises()
    }
    if (scenario === 'site-switch') {
      expect(wrapper.find('[aria-label="已选地址光衰查询"]').exists()).toBe(false)
    } else {
      const review = wrapper.get('[aria-label="已选地址光衰查询"]')
      expect(review.text()).toContain('AP from AC 4')
      expect(review.text()).toContain('-4')
      if (scenario === 'next' || scenario === 'list-pages') {
        expect(nativeApi.getFitApOpticalPage.mock.lastCall?.[0]).toEqual({ ...scope, fitApId: base.fit_ap_id, addressId: base.fit_ap_id })
        expect(nativeApi.getFitApOpticalPage.mock.lastCall?.[1]).toMatchObject({ after: 'GE1/0/1' })
        expect(review.text()).toContain('第 2 页')
        expect(review.text()).toContain('GE1/0/2')
        expect(buttons(wrapper, '下一页光衰')).toHaveLength(0)
      } else {
        expect(review.text()).not.toContain('GE1/0/2')
        expect(review.text()).toContain(scenario === 'stop' ? '未读取' : scenario === 'empty-tail' ? '本页无记录' : '当前事实不可读取')
        if (scenario === 'empty-tail') expect(review.text()).toContain('0 个无观测')
        if (scenario === 'ac-drift') expect(nativeApi.getFitApOpticalPage).toHaveBeenCalledTimes(2)
      }
      await buttons(wrapper, '复制已读取光衰事实')[0].trigger('click')
      await flushPromises()
      const output = platformMocks.writeClipboardText.mock.lastCall?.[0] as string
      expect(output).toContain('AP from AC 4')
      if (scenario === 'next' || scenario === 'list-pages') {
        expect(output).toContain('AP from AC 3')
        expect(output).toContain('GE1/0/2')
        expect(output).not.toContain('\t-3\t')
        await buttons(wrapper, '返回光衰首页')[0].trigger('click')
        await flushPromises()
        expect(nativeApi.getFitApOpticalPage.mock.lastCall?.[1].after).toBeUndefined()
        expect(wrapper.get('[aria-label="已选地址光衰查询"]').text()).not.toContain('GE1/0/2')
      } else expect(output).not.toContain('AP from AC 3')
    }
    expect(platformMocks.requestV2NativeCollection).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['advanced', 'unchanged'] as const)('collects only the approved exact switch-port target and verifies current readback ($readback)', async readback => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const row: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: 3, planning_state: 'not_recorded',
      switch_device_id: '9007199254740997', switch_address_id: '9007199254740998',
      association_state: 'reported_ip_match', ap_optical_state: 'observed',
      lldp_observed_at_ns: '100', ap_optical_observed_at_ns: '99',
      site: 'TEST station', device_name: 'TEST switch', switch_vendor: 'Verified Vendor',
      switch_vendor_source: 'USER_CONFIRMED', switch_vendor_updated_at_ns: '5000000000', interface_name: 'GE1/0/1',
      link_status: null, ap_mac: 'aa:bb:cc:dd:ee:ff', ap_name: 'TEST AP', switch_rx_power: null,
      switch_optical_status: null, ap_rx_power: -7.5, ap_optical_status: null, updated_at: '100',
    }
    const page: NativePage = { site_id: scope.siteId, launch_id: scope.launchId, items: [row], next_cursor: null,
      facts_status: 'available', verified_zero_switch_observations: 0 }
    const afterRow: NativeRow = readback === 'advanced'
      ? { ...row, link_status: 'UP', switch_rx_power: 0, switch_port_observed_at_ns: '102', updated_at: '102' }
      : row
    nativeApi.getTracksideApBusinessPage.mockResolvedValueOnce(page).mockResolvedValue({ ...page, items: [afterRow] })
    nativeApi.getIntegerCatalogDevice.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: row.fit_ap_id, name: row.ap_name, kind: 'fit_ap', retired: false, org_id: 1 },
      controller_id: 3, addresses: { items: [], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } })
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], has_more: false })
    platformMocks.v2NativeCollectionScopes = [{ operation: 'switch-port-inventory', deviceId: String(row.switch_device_id), addressId: String(row.switch_address_id) }]
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    platformMocks.requestV2NativeCollection.mockResolvedValue({ status: 'observed' })
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const wrapper = mount(TracksideApBusinessView, { global: { directives: { loading: () => undefined }, stubs: {
      ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub,
      V2CollectionHistoryPanel: defineComponent({ props: { operation: String }, template: '<div>{{ operation }}</div>' }),
      NcFloatingWindow: defineComponent({ props: { modelValue: Boolean, title: String }, template: '<div v-if="modelValue"><h2>{{ title }}</h2><slot /></div>' }),
    } } })
    await flushPromises()
    await buttons(wrapper, 'TEST AP')[0].trigger('click')
    await flushPromises()
    expect(buttons(wrapper, '采集当前 LLDP')).toHaveLength(0)
    expect(wrapper.text()).toContain('交换机厂商：Verified Vendor')
    expect(wrapper.text()).toContain('档案确认时间，非采集时间')
    expect(wrapper.text()).toContain('AP 业务表收光：-7.5 dBm')
    expect(wrapper.text()).toContain('99 ns，与交换机端口独立')
    expect(wrapper.get('span[title^="AP 光衰观测："]').attributes('title')).toContain('99 ns')

    expect(wrapper.text()).not.toContain('已核实交换机端口观测：链路 UP')
    const success = vi.spyOn(ElMessage, 'success').mockImplementation(() => '' as never)
    const warning = vi.spyOn(ElMessage, 'warning').mockImplementation(() => '' as never)
    await buttons(wrapper, '采集交换机端口')[0].trigger('click')
    await flushPromises()
    expect(platformMocks.requestV2NativeCollection).toHaveBeenCalledExactlyOnceWith({
      operation: 'switch-port-inventory', deviceId: String(row.switch_device_id), addressId: String(row.switch_address_id),
    })
    expect(nativeApi.getTracksideApBusinessPage).toHaveBeenCalledTimes(2)
    if (readback === 'advanced') {
      expect(success).toHaveBeenCalledWith('交换机端口已采集并发布到 V2 当前事实；原始数据已保存。')
      expect(warning).not.toHaveBeenCalled()
      expect(wrapper.text()).toContain('已核实交换机端口观测：链路 UP · 收光 0 dBm')
      expect(wrapper.get('span[title^="交换机端口观测："]').attributes('title')).toContain('102 ns')
    } else {
      expect(success).not.toHaveBeenCalled()
      expect(warning).toHaveBeenCalledWith('交换机端口采集已返回，但当前事实未能读回；请核对历史记录，不要重复采集。')
      expect(wrapper.text()).not.toContain('已核实交换机端口观测：链路 UP')
    }
    expect(wrapper.get('span[title^="AP 光衰观测："]').attributes('title')).toContain('99 ns')
    expect(wrapper.get('span[title^="已显示观测中最新时间"]').attributes('title')).toContain('100 ns')
    expect(wrapper.get('span[title^="已显示观测中最新时间"]').attributes('title')).not.toContain('5000000000')

    expect(wrapper.text()).toContain('SWITCH_PORT_INVENTORY')
    expect(api.startTracksideApUpdate).not.toHaveBeenCalled()
    expect(api.listTracksideApBusiness).not.toHaveBeenCalled()
    success.mockRestore()
    warning.mockRestore()
    wrapper.unmount()
  })

  it('explains unresolved switch conflicts without offering an inferred switch target', async () => {
    const scope={siteId:'8',launchId:'a'.repeat(32)}
    const row: NativeRow={fit_ap_id:5,ac_id:null,planning_state:'not_recorded',
      association_state:'ambiguous',ap_optical_state:'unavailable',lldp_observed_at_ns:null,ap_optical_observed_at_ns:null,
      switch_device_id:null,switch_address_id:null,site:'Same station name',device_name:null,switch_vendor:null,
      interface_name:null,link_status:null,ap_mac:null,ap_name:'Conflicting AP',switch_rx_power:null,switch_optical_status:null,
      ap_rx_power:null,ap_optical_status:null,updated_at:null}
    nativeApi.getTracksideApBusinessPage.mockResolvedValue({site_id:scope.siteId,launch_id:scope.launchId,items:[row],
      next_cursor:null,facts_status:'available',verified_zero_switch_observations:0})
    platformMocks.hostType='electron'
    platformMocks.runtimeBinding=scope
    platformMocks.v2RuntimeCollectionOperations=['fit-ap']
    setSiteContextMode('v2-product')
    setActiveSiteContext({site_id:scope.siteId,revision:scope.launchId})
    const historyStub=defineComponent({props:{operation:String},template:'<div>{{ operation }}</div>'})
    const wrapper=mount(TracksideApBusinessView,{global:{directives:{loading:()=>undefined},stubs:{
      ...ElementStubs,NcDataTable:NcDataTableStub,NcMultiValueFilter:NcMultiValueFilterStub,RouterLink:true,
      V2CollectionHistoryPanel:historyStub,NativeSwitchOpticalHistory:true,
      NcFloatingWindow:defineComponent({props:{modelValue:Boolean},template:'<div v-if="modelValue"><slot /></div>'}),
    }}})
    try {
      await flushPromises()
      await buttons(wrapper,'Conflicting AP')[0].trigger('click')
      await flushPromises()
      expect(wrapper.get('p[role="alert"]').text()).toContain('正式站点归属冲突，不能唯一定位交换机')
      expect(wrapper.text()).toContain('原始报告保留，不推断设备离线')
      expect(buttons(wrapper,'查看交换机 LLDP')).toHaveLength(0)
      expect(buttons(wrapper,'采集当前 LLDP')).toHaveLength(0)
      expect(buttons(wrapper,'采集交换机端口')).toHaveLength(0)
      expect(wrapper.findAllComponents(historyStub)).toHaveLength(0)
      expect(nativeApi.getSwitchLldpPage).not.toHaveBeenCalled()
      expect(platformMocks.requestV2NativeCollection).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it.each(
    (['unchanged', 'other-target', 'reopened-target', 'closed'] as const).flatMap(navigation =>
      (['observed', 'raw_only', 'failed', 'unconfirmed', 'rejected'] as const).map(outcome => ({ navigation, outcome }))),
  )('binds switch-port receipts to the opened detail ($navigation, $outcome)', async ({ navigation, outcome }) => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const first: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: 3, planning_state: 'not_recorded',
      switch_device_id: '9007199254740997', switch_address_id: '9007199254740998',
      association_state: 'reported_ip_match', ap_optical_state: 'unavailable',
      lldp_observed_at_ns: '100', ap_optical_observed_at_ns: null, site: 'TEST station',
      device_name: 'First switch', switch_vendor: 'H3C', interface_name: 'GE1/0/1',
      link_status: null, ap_mac: null, ap_name: 'First AP', switch_rx_power: null,
      switch_optical_status: null, ap_rx_power: null, ap_optical_status: null, updated_at: '100',
    }
    const second: NativeRow = { ...first, fit_ap_id: '9007199254740996', ap_name: 'Second AP',
      switch_device_id: '9007199254740999', switch_address_id: '9007199254741000', device_name: 'Second switch' }
    nativeApi.getTracksideApBusinessPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      items: [first, second], next_cursor: null, facts_status: 'available', verified_zero_switch_observations: 0 })
    nativeApi.getIntegerCatalogDevice.mockImplementation(async (_site: string, id: string) => ({
      site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: id, name: id === first.fit_ap_id ? first.ap_name : second.ap_name, kind: 'fit_ap', retired: false, org_id: 1 },
      controller_id: 3, addresses: { items: [], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null },
    }))
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], has_more: false })
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    platformMocks.v2NativeCollectionScopes = [{ operation: 'switch-port-inventory',
      deviceId: String(first.switch_device_id), addressId: String(first.switch_address_id) }]
    let finish!: (result: { status: string }) => void
    let reject!: (cause: Error) => void
    platformMocks.requestV2NativeCollection.mockReturnValue(new Promise((resolve, fail) => { finish = resolve; reject = fail }))
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const historyStub = defineComponent({ props: { operation: String, deviceId: String, addressId: String },
      template: '<div>{{ operation }} {{ deviceId }} {{ addressId }}</div>' })
    const floatingStub = defineComponent({ props: { modelValue: Boolean, title: String }, emits: ['update:modelValue'],
      template: '<div v-if="modelValue"><h2>{{ title }}</h2><slot /></div>' })
    const wrapper = mount(TracksideApBusinessView, { global: { directives: { loading: () => undefined }, stubs: {
      ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub,
      V2CollectionHistoryPanel: historyStub, NcFloatingWindow: floatingStub, NativeSwitchOpticalHistory: true, RouterLink: true,
    } } })
    await flushPromises()
    await buttons(wrapper, 'First AP')[0].trigger('click')
    await flushPromises()
    await buttons(wrapper, '采集交换机端口')[0].trigger('click')
    expect(platformMocks.requestV2NativeCollection).toHaveBeenCalledExactlyOnceWith({
      operation: 'switch-port-inventory', deviceId: String(first.switch_device_id), addressId: String(first.switch_address_id),
    })
    if (navigation !== 'unchanged') {
      wrapper.getComponent(floatingStub).vm.$emit('update:modelValue', false)
      await flushPromises()
    }
    if (navigation !== 'closed' && navigation !== 'unchanged') {
      await buttons(wrapper, navigation === 'other-target' ? 'Second AP' : 'First AP')[0].trigger('click')
      await flushPromises()
    }
    const historyKeys = () => wrapper.findAllComponents(historyStub).map(component => component.vm.$.vnode.key)
    const keysBefore = historyKeys()
    const businessReads = nativeApi.getTracksideApBusinessPage.mock.calls.length
    const summaryReads = nativeApi.getTracksideApInventorySummary.mock.calls.length
    const success = vi.spyOn(ElMessage, 'success').mockImplementation(() => '' as never)
    const warning = vi.spyOn(ElMessage, 'warning').mockImplementation(() => '' as never)
    try {
      if (outcome === 'rejected') reject(new Error('Old target transport failed'))
      else finish({ status: outcome })
      await flushPromises()
      if (navigation === 'unchanged') {
        const published = outcome === 'observed' || outcome === 'raw_only'
        expect(success).not.toHaveBeenCalled()
        expect(warning).toHaveBeenCalledTimes(outcome === 'observed' || outcome === 'raw_only' ? 1 : 0)
        if (outcome === 'observed') {
          expect(warning).toHaveBeenCalledWith('交换机端口采集已返回，但当前事实未能读回；请核对历史记录，不要重复采集。')
        }
        expect(nativeApi.getTracksideApBusinessPage).toHaveBeenCalledTimes(businessReads + Number(published))
        expect(nativeApi.getTracksideApInventorySummary).toHaveBeenCalledTimes(summaryReads + (published ? 2 : 0))
        if (published) expect(historyKeys()).not.toEqual(keysBefore)
        else {
          expect(historyKeys()).toEqual(keysBefore)
          expect(wrapper.text()).toContain(outcome === 'rejected' ? 'Old target transport failed'
            : outcome === 'unconfirmed' ? '采集结果尚未确认，请勿重复操作。' : '交换机端口采集失败，未发布当前事实。')
        }
        expect(buttons(wrapper, '采集交换机端口')[0].attributes('disabled')).toBeUndefined()
        return
      }
      expect(success).not.toHaveBeenCalled()
      expect(warning).not.toHaveBeenCalled()
      expect(nativeApi.getTracksideApBusinessPage).toHaveBeenCalledTimes(businessReads)
      expect(nativeApi.getTracksideApInventorySummary).toHaveBeenCalledTimes(summaryReads)
      expect(historyKeys()).toEqual(keysBefore)
      expect(wrapper.text()).not.toContain('Old target transport failed')
      expect(wrapper.text()).not.toContain('交换机端口采集失败，未发布当前事实。')
      expect(wrapper.text()).not.toContain('采集结果尚未确认，请勿重复操作。')
    } finally {
      success.mockRestore()
      warning.mockRestore()
      wrapper.unmount()
    }
  })

  it.each(
    (['unchanged', 'other-target', 'same-switch-target', 'reopened-target', 'closed'] as const).flatMap(navigation =>
      (['observed', 'raw_only', 'failed', 'unconfirmed', 'rejected'] as const).map(outcome => ({ navigation, outcome }))),
  )('binds switch-lldp receipts to the opened detail ($navigation, $outcome)', async ({ navigation, outcome }) => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const first: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: 3, planning_state: 'not_recorded',
      switch_device_id: '9007199254740997', switch_address_id: '9007199254740998',
      association_state: 'reported_ip_match', ap_optical_state: 'unavailable',
      lldp_observed_at_ns: '100', ap_optical_observed_at_ns: null, site: 'TEST station',
      device_name: 'First switch', switch_vendor: 'H3C', interface_name: 'GE1/0/1',
      link_status: null, ap_mac: null, ap_name: 'First AP', switch_rx_power: null,
      switch_optical_status: null, ap_rx_power: null, ap_optical_status: null, updated_at: '100',
    }
    const second: NativeRow = { ...first, fit_ap_id: '9007199254740996', ap_name: 'Second AP',
      ...(navigation === 'same-switch-target' ? {} : { switch_device_id: '9007199254740999', switch_address_id: '9007199254741000', device_name: 'Second switch' }) }
    nativeApi.getTracksideApBusinessPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      items: [first, second], next_cursor: null, facts_status: 'available', verified_zero_switch_observations: 0 })
    nativeApi.getIntegerCatalogDevice.mockImplementation(async (_site: string, id: string) => ({
      site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: id, name: id === first.fit_ap_id ? first.ap_name : second.ap_name, kind: 'fit_ap', retired: false, org_id: 1 },
      controller_id: 3, addresses: { items: [], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null },
    }))
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], has_more: false })
    nativeApi.getSwitchLldpPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      device_id: first.switch_device_id, address_id: first.switch_address_id, status: 'observed', observed_at_ns: '101',
      next_cursor: null, items: [], association_basis: 'CURRENT_STATIC_MANAGEMENT_ADDRESS', neighbor_associations: [] })
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    platformMocks.v2NativeCollectionScopes = [{ operation: 'switch-lldp',
      deviceId: String(first.switch_device_id), addressId: String(first.switch_address_id) }]
    let finish!: (result: { status: string }) => void
    let reject!: (cause: Error) => void
    platformMocks.requestV2NativeCollection.mockReturnValue(new Promise((resolve, fail) => { finish = resolve; reject = fail }))
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const historyStub = defineComponent({ props: { operation: String, deviceId: String, addressId: String },
      template: '<div>{{ operation }} {{ deviceId }} {{ addressId }}</div>' })
    const floatingStub = defineComponent({ props: { modelValue: Boolean, title: String }, emits: ['update:modelValue'],
      template: '<div v-if="modelValue"><h2>{{ title }}</h2><slot /></div>' })
    const wrapper = mount(TracksideApBusinessView, { global: { directives: { loading: () => undefined }, stubs: {
      ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub,
      V2CollectionHistoryPanel: historyStub, NcFloatingWindow: floatingStub, NativeSwitchOpticalHistory: true, RouterLink: true,
    } } })
    await flushPromises()
    await buttons(wrapper, 'First AP')[0].trigger('click')
    await flushPromises()
    await buttons(wrapper, '采集当前 LLDP')[0].trigger('click')
    expect(platformMocks.requestV2NativeCollection).toHaveBeenCalledExactlyOnceWith({
      operation: 'switch-lldp', deviceId: String(first.switch_device_id), addressId: String(first.switch_address_id),
    })
    if (navigation !== 'unchanged') {
      wrapper.getComponent(floatingStub).vm.$emit('update:modelValue', false)
      await flushPromises()
    }
    if (navigation !== 'closed' && navigation !== 'unchanged') {
      await buttons(wrapper, navigation === 'other-target' || navigation === 'same-switch-target' ? 'Second AP' : 'First AP')[0].trigger('click')
      await flushPromises()
    }
    const historyKeys = () => wrapper.findAllComponents(historyStub).map(component => component.vm.$.vnode.key)
    const keysBefore = historyKeys()
    const businessReads = nativeApi.getTracksideApBusinessPage.mock.calls.length
    const lldpReads = nativeApi.getSwitchLldpPage.mock.calls.length
    const summaryReads = nativeApi.getTracksideApInventorySummary.mock.calls.length
    const success = vi.spyOn(ElMessage, 'success').mockImplementation(() => '' as never)
    const warning = vi.spyOn(ElMessage, 'warning').mockImplementation(() => '' as never)
    try {
      if (outcome === 'rejected') reject(new Error('Old target transport failed'))
      else finish({ status: outcome })
      await flushPromises()
      if (navigation === 'unchanged') {
        const published = outcome === 'observed' || outcome === 'raw_only'
        expect(success).toHaveBeenCalledTimes(outcome === 'observed' ? 1 : 0)
        expect(warning).toHaveBeenCalledTimes(outcome === 'raw_only' ? 1 : 0)
        expect(nativeApi.getTracksideApBusinessPage).toHaveBeenCalledTimes(businessReads + Number(published))
        expect(nativeApi.getTracksideApInventorySummary).toHaveBeenCalledTimes(summaryReads + (published ? 2 : 0))
        if (published) expect(historyKeys()).not.toEqual(keysBefore)
        else {
          expect(historyKeys()).toEqual(keysBefore)
          expect(wrapper.text()).toContain(outcome === 'rejected' ? 'Old target transport failed'
            : outcome === 'unconfirmed' ? '采集结果尚未确认，请勿重复操作。' : '交换机 LLDP 采集失败，未发布当前事实。')
        }
        expect(buttons(wrapper, '采集当前 LLDP')[0].attributes('disabled')).toBeUndefined()
        return
      }
      expect(success).not.toHaveBeenCalled()
      expect(warning).not.toHaveBeenCalled()
      expect(nativeApi.getTracksideApBusinessPage).toHaveBeenCalledTimes(businessReads)
      expect(nativeApi.getTracksideApInventorySummary).toHaveBeenCalledTimes(summaryReads)
      expect(historyKeys()).toEqual(keysBefore)
      expect(nativeApi.getSwitchLldpPage).toHaveBeenCalledTimes(lldpReads)
      expect(wrapper.text()).not.toContain('Old target transport failed')
      expect(wrapper.text()).not.toContain('交换机 LLDP 采集失败，未发布当前事实。')
      expect(wrapper.text()).not.toContain('采集结果尚未确认，请勿重复操作。')
    } finally {
      success.mockRestore()
      warning.mockRestore()
      wrapper.unmount()
    }
  })

  it.each(
    (['switch-lldp', 'switch-port-inventory'] as const).flatMap(operation =>
      (['unconfirmed', 'rejected'] as const).map(outcome => ({ operation, outcome }))),
  )('drains the original switch address after $operation returns $outcome with the detail closed', async ({ operation, outcome }) => {
    const scope = { siteId: '8', launchId: 'a'.repeat(32) }
    const first: NativeRow = {
      fit_ap_id: 5, ac_id: 3, planning_state: 'not_recorded', switch_device_id: '9007199254740997',
      switch_address_id: '9007199254740998', association_state: 'reported_ip_match', ap_optical_state: 'unavailable',
      lldp_observed_at_ns: '100', ap_optical_observed_at_ns: null, site: 'TEST station', device_name: 'TEST switch',
      switch_vendor: 'H3C', interface_name: 'GE1/0/1', link_status: null, ap_mac: null, ap_name: 'First AP',
      switch_rx_power: null, switch_optical_status: null, ap_rx_power: null, ap_optical_status: null, updated_at: '100',
    }
    const second: NativeRow = { ...first, fit_ap_id: 6, ap_name: 'Other address AP', switch_address_id: '9007199254740999' }
    nativeApi.getTracksideApBusinessPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      items: [first, second], next_cursor: null, facts_status: 'available', verified_zero_switch_observations: 0 })
    nativeApi.getIntegerCatalogDevice.mockRejectedValue(new Error('AP catalog unavailable'))
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], has_more: false })
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    platformMocks.v2RuntimeCollectionOperations = ['switch-lldp', 'switch-port-inventory']
    let finish!: (result: { status: string }) => void
    let reject!: (cause: Error) => void
    platformMocks.requestV2NativeCollection.mockReturnValue(new Promise((resolve, fail) => { finish = resolve; reject = fail }))
    platformMocks.recoverV2NativeCollection = vi.fn().mockResolvedValueOnce({ status: 'unconfirmed' })
      .mockRejectedValueOnce(new Error('Electron response interrupted')).mockResolvedValue({ status: 'drained' })
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const historyStub = defineComponent({ props: { operation: String }, template: '<span>{{ operation }}</span>' })
    const floatingStub = defineComponent({ props: { modelValue: Boolean }, emits: ['update:modelValue'],
      template: '<div v-if="modelValue"><slot /></div>' })
    const wrapper = mount(TracksideApBusinessView, { global: { directives: { loading: () => undefined }, stubs: {
      ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub,
      V2CollectionHistoryPanel: historyStub, NcFloatingWindow: floatingStub, NativeSwitchOpticalHistory: true, RouterLink: true,
    } } })
    const lldp = () => buttons(wrapper, '采集当前 LLDP')[0]
    const ports = () => buttons(wrapper, '采集交换机端口')[0]
    const recoverLldp = () => buttons(wrapper, '确认原 LLDP 任务排空')
    const recoverPorts = () => buttons(wrapper, '确认原交换机端口任务排空')
    const collect = operation === 'switch-lldp' ? lldp : ports
    const recover = operation === 'switch-lldp' ? recoverLldp : recoverPorts
    const otherRecovery = operation === 'switch-lldp' ? recoverPorts : recoverLldp
    const request = { operation, deviceId: String(first.switch_device_id), addressId: String(first.switch_address_id) }
    const openDetail = async (label: string) => {
      await buttons(wrapper, label)[0].trigger('click')
      await flushPromises()
    }
    const closeDetail = async () => {
      wrapper.getComponent(floatingStub).vm.$emit('update:modelValue', false)
      await flushPromises()
    }
    const historyKeys = () => Object.fromEntries(wrapper.findAllComponents(historyStub)
      .map(panel => [panel.props('operation'), panel.vm.$.vnode.key]))
    try {
      await flushPromises()
      await openDetail('First AP')
      await collect().trigger('click')
      expect(platformMocks.requestV2NativeCollection).toHaveBeenCalledExactlyOnceWith(request)
      await closeDetail()
      if (outcome === 'unconfirmed') finish({ status: outcome })
      else reject(new Error('Electron response interrupted'))
      await flushPromises()
      await openDetail('Other address AP')
      expect(lldp().attributes('disabled')).toBeDefined()
      expect(ports().attributes('disabled')).toBeDefined()
      expect(recover()).toHaveLength(0)
      expect(wrapper.text()).toContain('请在原管理地址核对原任务')
      await closeDetail()
      await openDetail('First AP')
      const before = historyKeys()
      expect(wrapper.text()).toContain('交换机采集结果尚未确认')
      expect(otherRecovery()).toHaveLength(0)
      await lldp().trigger('click')
      await ports().trigger('click')
      await recover()[0].trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('原任务排空仍未确认')
      expect(historyKeys()).toEqual(before)
      await recover()[0].trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('原任务排空未能确认')
      expect(historyKeys()).toEqual(before)
      expect(lldp().attributes('disabled')).toBeDefined()
      expect(ports().attributes('disabled')).toBeDefined()
      await recover()[0].trigger('click')
      await flushPromises()
      expect(platformMocks.recoverV2NativeCollection.mock.calls).toEqual([[request], [request], [request]])
      expect(platformMocks.requestV2NativeCollection).toHaveBeenCalledTimes(1)
      expect(recover()).toHaveLength(0)
      expect(lldp().attributes('disabled')).toBeUndefined()
      expect(ports().attributes('disabled')).toBeUndefined()
      expect(wrapper.text()).toContain('原交换机任务资源已确认关闭')
      const operationKey = operation === 'switch-lldp' ? 'SWITCH_LLDP' : 'SWITCH_PORT_INVENTORY'
      const otherKey = operation === 'switch-lldp' ? 'SWITCH_PORT_INVENTORY' : 'SWITCH_LLDP'
      expect(before[operationKey]).toBeDefined()
      expect(historyKeys()[operationKey]).not.toEqual(before[operationKey])
      expect(historyKeys()[otherKey]).toEqual(before[otherKey])
    } finally {
      wrapper.unmount()
    }
  })

  it.each(
    (['fit-ap', 'switch-lldp', 'switch-port-inventory', 'recover', 'recover-switch'] as const).flatMap(operation =>
      (['other-scope', 'returned-scope'] as const).flatMap(navigation =>
        (['resolved', 'rejected'] as const).map(outcome => ({ operation, navigation, outcome })))),
  )('keeps a new collection busy when an old scope settles ($operation, $navigation, $outcome)', async ({ operation, navigation, outcome }) => {
    const firstScope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const otherScope = { siteId: '9007199254740994', launchId: 'b'.repeat(32) }
    const row: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: 3, planning_state: 'not_recorded',
      switch_device_id: '9007199254740997', switch_address_id: '9007199254740998',
      association_state: 'reported_ip_match', ap_optical_state: 'not_observed',
      lldp_observed_at_ns: '100', ap_optical_observed_at_ns: null, site: 'TEST station',
      device_name: 'TEST switch', switch_vendor: 'H3C', interface_name: 'GE1/0/1',
      link_status: null, ap_mac: null, ap_name: 'TEST AP', switch_rx_power: null,
      switch_optical_status: null, ap_rx_power: null, ap_optical_status: null, updated_at: '100',
    }
    let pageRow = row
    nativeApi.getTracksideApBusinessPage.mockImplementation(async scope => ({
      site_id: scope.siteId, launch_id: scope.launchId, items: [pageRow], next_cursor: null,
      facts_status: 'available', verified_zero_switch_observations: 0,
    }))
    nativeApi.listIntegerCatalogOrganizations.mockImplementation(async siteId => ({
      site_id: siteId, launch_id: platformMocks.runtimeBinding!.launchId, items: [], has_more: false, next_cursor: null,
    }))
    nativeApi.getIntegerCatalogDevice.mockImplementation(async (siteId, id) => ({
      site_id: siteId, launch_id: platformMocks.runtimeBinding!.launchId,
      device: { device_id: id, name: row.ap_name, kind: 'fit_ap', retired: false, org_id: 1 }, controller_id: 3,
      controller_assignment_period: '0',
      addresses: { items: [{ address_id: '41', role: 'PRIMARY', address: '192.0.2.41' }], has_more: false, next_cursor: null },
      ports: { items: [], has_more: false, next_cursor: null },
    }))
    nativeApi.getFitApOpticalPage.mockImplementation(async scope => ({
      site_id: scope.siteId, launch_id: scope.launchId, fit_ap_id: row.fit_ap_id, address_id: '41',
      status: 'absent', items: [], next_cursor: null,
    }))
    nativeApi.getSwitchLldpPage.mockImplementation(async scope => ({
      site_id: scope.siteId, launch_id: scope.launchId, switch_device_id: row.switch_device_id,
      address_id: row.switch_address_id, status: 'absent', items: [], next_cursor: null, observed_at_ns: null,
    }))
    const pending: Array<{ resolve: (result: { status: string }) => void; reject: (cause: Error) => void }> = []
    const enqueue = () => new Promise<{ status: string }>((resolve, reject) => { pending.push({ resolve, reject }) })
    platformMocks.requestV2NativeCollection.mockImplementation(enqueue)
    platformMocks.recoverV2NativeCollection = vi.fn(enqueue)
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = firstScope
    platformMocks.v2RuntimeCollectionOperations = operation === 'recover-switch' ? ['fit-ap', 'switch-lldp', 'switch-port-inventory'] : ['fit-ap']
    platformMocks.v2NativeCollectionScopes = [
      { operation: 'switch-port-inventory', deviceId: String(row.switch_device_id), addressId: String(row.switch_address_id) },
      { operation: 'switch-lldp', deviceId: String(row.switch_device_id), addressId: String(row.switch_address_id) },
    ]
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: firstScope.siteId, revision: firstScope.launchId })
    const wrapper = mount(TracksideApBusinessView, { global: { directives: { loading: () => undefined }, stubs: {
      ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub,
      V2CollectionHistoryPanel: true, NativeSwitchOpticalHistory: true, RouterLink: true,
      NcFloatingWindow: defineComponent({ props: { modelValue: Boolean, title: String },
        template: '<div v-if="modelValue"><h2>{{ title }}</h2><slot /></div>' }),
    } } })
    const success = vi.spyOn(ElMessage, 'success').mockImplementation(() => '' as never)
    const warning = vi.spyOn(ElMessage, 'warning').mockImplementation(() => '' as never)
    try {
      await flushPromises()
      await buttons(wrapper, 'TEST AP')[0].trigger('click')
      await flushPromises()
      const labels = { 'fit-ap': '采集当前光衰', 'switch-lldp': '采集当前 LLDP',
        'switch-port-inventory': '采集交换机端口', recover: '确认原任务排空', 'recover-switch': '确认原 LLDP 任务排空' }
      if (operation === 'recover-switch') {
        platformMocks.requestV2NativeCollection.mockResolvedValueOnce({ status: 'unconfirmed' })
        await buttons(wrapper, labels['switch-lldp'])[0].trigger('click')
        await flushPromises()
      }
      await buttons(wrapper, labels[operation])[0].trigger('click')
      expect(pending).toHaveLength(1)
      const switchScope = async (scope: typeof firstScope) => {
        markSiteContextSwitching()
        await flushPromises()
        platformMocks.runtimeBinding = scope
        setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
        await flushPromises()
      }
      await switchScope(otherScope)
      if (operation === 'recover-switch' && navigation === 'returned-scope') {
        pageRow = { ...row, switch_device_id: '9007199254740999', switch_address_id: '9007199254741000' }
      }
      if (navigation === 'returned-scope') await switchScope(firstScope)
      await buttons(wrapper, 'TEST AP')[0].trigger('click')
      await flushPromises()
      const start = () => buttons(wrapper, '采集交换机端口')[0]
      await start().trigger('click')
      expect(pending).toHaveLength(2)
      expect(start().attributes('disabled')).toBeDefined()
      const businessReads = nativeApi.getTracksideApBusinessPage.mock.calls.length
      const opticalReads = nativeApi.getFitApOpticalPage.mock.calls.length
      const lldpReads = nativeApi.getSwitchLldpPage.mock.calls.length
      if (outcome === 'rejected') pending[0].reject(new Error('Old scope transport failed'))
      else pending[0].resolve({ status: operation.startsWith('recover') ? 'drained' : 'observed' })
      await flushPromises()
      expect(start().attributes('disabled')).toBeDefined()
      expect(buttons(wrapper, '采集当前光衰')[0].attributes('disabled')).toBeDefined()
      expect(buttons(wrapper, '采集当前 LLDP')[0].attributes('disabled')).toBeDefined()
      expect(buttons(wrapper, '确认原任务排空')[0].attributes('disabled')).toBeDefined()
      await start().trigger('click')
      expect(pending).toHaveLength(2)
      expect(success).not.toHaveBeenCalled()
      expect(warning).not.toHaveBeenCalled()
      expect(nativeApi.getTracksideApBusinessPage).toHaveBeenCalledTimes(businessReads)
      expect(nativeApi.getFitApOpticalPage).toHaveBeenCalledTimes(opticalReads)
      expect(nativeApi.getSwitchLldpPage).toHaveBeenCalledTimes(lldpReads)
      expect(wrapper.text()).not.toContain('Old scope transport failed')
      expect(wrapper.text()).not.toContain('原任务资源已确认关闭')
      expect(wrapper.text()).not.toContain('原交换机任务资源已确认关闭')
      expect(wrapper.text()).not.toContain('原任务排空未能确认')
      pending[1].resolve({ status: 'raw_only' })
      await flushPromises()
      expect(warning).toHaveBeenCalledExactlyOnceWith('交换机端口原始数据已保存，但当前事实尚未发布。')
      expect(start().attributes('disabled')).toBeUndefined()
    } finally {
      pending.forEach(request => request.resolve({ status: 'failed' }))
      await flushPromises()
      success.mockRestore()
      warning.mockRestore()
      wrapper.unmount()
    }
  })

  it.each(['observed', 'zero', 'read-failed', 'stale', 'absent', 'closed', 'reopened', 'same-switch-target'] as const)('confirms LLDP Current before collection success (%s)', async scenario => {
    const scope = { siteId: '8', launchId: 'a'.repeat(32) }
    const row: NativeRow = {
      fit_ap_id: 5, ac_id: 3, planning_state: 'not_recorded', switch_device_id: 7, switch_address_id: 9,
      association_state: 'reported_ip_match', ap_optical_state: 'unavailable',
      lldp_observed_at_ns: '100', ap_optical_observed_at_ns: null, site: null, device_name: 'Synthetic switch',
      switch_vendor: null, interface_name: 'GE1/0/1', link_status: null, ap_mac: null, ap_name: 'Synthetic AP',
      switch_rx_power: null, switch_optical_status: null, ap_rx_power: null, ap_optical_status: null, updated_at: '100',
    }
    const other = { ...row, fit_ap_id: 6, ap_name: 'Other AP' }
    const lldp: SwitchLldpPage = { site_id: scope.siteId, launch_id: scope.launchId, device_id: 7, address_id: 9,
      status: 'observed', observed_at_ns: '101', evidence: 'a'.repeat(64), next_cursor: null,
      items: scenario === 'zero' ? [] : [{ local_interface: 'GE1/0/1', neighbor_ip: '192.0.2.1' }],
      association_basis: 'CURRENT_STATIC_MANAGEMENT_ADDRESS', neighbor_associations: [] }
    nativeApi.getTracksideApBusinessPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      items: [row, other], next_cursor: null, facts_status: 'available', verified_zero_switch_observations: 0 })
    nativeApi.getIntegerCatalogDevice.mockImplementation(async (_site, id) => ({ site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: id, name: 'Synthetic AP', kind: 'fit_ap', retired: false, org_id: 1 },
      controller_id: 3, addresses: { items: [], has_more: false, next_cursor: null },
      ports: { items: [], has_more: false, next_cursor: null } }))
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], has_more: false })
    nativeApi.getSwitchLldpPage.mockResolvedValue(lldp)
    platformMocks.v2NativeCollectionScopes = [{ operation: 'switch-lldp', deviceId: '7', addressId: '9' }]
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    platformMocks.requestV2NativeCollection.mockResolvedValue({ status: 'observed' })
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const floatingStub = defineComponent({ props: { modelValue: Boolean, title: String }, emits: ['update:modelValue'],
      template: '<div v-if="modelValue"><h2>{{ title }}</h2><slot /></div>' })
    const wrapper = mount(TracksideApBusinessView, { global: { directives: { loading: () => undefined }, stubs: {
      ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub,
      V2CollectionHistoryPanel: true, NativeSwitchOpticalHistory: true, RouterLink: true, NcFloatingWindow: floatingStub,
    } } })
    const success = vi.spyOn(ElMessage, 'success').mockImplementation(() => '' as never)
    const warning = vi.spyOn(ElMessage, 'warning').mockImplementation(() => '' as never)
    let resolveRead!: (value: typeof lldp) => void
    let rejectRead!: (reason: Error) => void
    try {
      await flushPromises()
      await buttons(wrapper, 'Synthetic AP')[0].trigger('click')
      await flushPromises()
      nativeApi.getSwitchLldpPage.mockImplementationOnce(() => new Promise((resolve, reject) => { resolveRead = resolve; rejectRead = reject }))
      await buttons(wrapper, '采集当前 LLDP')[0].trigger('click')
      await flushPromises()
      expect(success).not.toHaveBeenCalled()
      expect(warning).not.toHaveBeenCalled()
      const businessReads = nativeApi.getTracksideApBusinessPage.mock.calls.length
      if (scenario === 'closed' || scenario === 'reopened' || scenario === 'same-switch-target') {
        wrapper.getComponent(floatingStub).vm.$emit('update:modelValue', false)
        await flushPromises()
        if (scenario !== 'closed') {
          await buttons(wrapper, scenario === 'same-switch-target' ? 'Other AP' : 'Synthetic AP')[0].trigger('click')
          await flushPromises()
        }
        resolveRead(lldp)
        await flushPromises()
        expect(success).not.toHaveBeenCalled()
        expect(warning).not.toHaveBeenCalled()
        expect(nativeApi.getTracksideApBusinessPage).toHaveBeenCalledTimes(businessReads)
        return
      }
      if (scenario === 'read-failed') rejectRead(new Error('Synthetic LLDP Current unavailable'))
      else resolveRead(scenario === 'stale' ? { ...lldp, observed_at_ns: '100' }
        : scenario === 'absent' ? { ...lldp, status: 'absent', observed_at_ns: null, items: [] } : lldp)
      await flushPromises()
      if (scenario === 'observed' || scenario === 'zero') {
        expect(success).toHaveBeenCalledExactlyOnceWith('交换机 LLDP 已采集并发布到 V2 当前事实；原始数据已保存。')
        expect(warning).not.toHaveBeenCalled()
      } else {
        expect(success).not.toHaveBeenCalled()
        expect(warning).toHaveBeenCalledExactlyOnceWith('交换机 LLDP 采集已返回，但当前事实未能读回；请核对历史记录，不要重复采集。')
      }
      expect(buttons(wrapper, '采集当前 LLDP')[0].attributes('disabled')).toBeUndefined()
    } finally {
      success.mockRestore()
      warning.mockRestore()
      wrapper.unmount()
    }
  })

  it.each(['observed', 'read-failed', 'ac-drift', 'empty', 'closed', 'reopened'] as const)('confirms optical Current before collection success (%s)', async scenario => {
    const scope = { siteId: '8', launchId: 'a'.repeat(32) }
    const row: NativeRow = {
      fit_ap_id: 5, ac_id: 3, planning_state: 'not_recorded',
      switch_device_id: null, switch_address_id: null, association_state: 'unavailable', ap_optical_state: 'unavailable',
      lldp_observed_at_ns: null, ap_optical_observed_at_ns: null, site: null, device_name: null,
      switch_vendor: null, interface_name: null, link_status: null, ap_mac: null, ap_name: 'Synthetic AP',
      switch_rx_power: null, switch_optical_status: null, ap_rx_power: null, ap_optical_status: null, updated_at: null,
    }
    const address = { address_id: 9, role: 'BACKUP', address: '192.0.2.13' }
    const optical = { site_id: scope.siteId, launch_id: scope.launchId, fit_ap_id: row.fit_ap_id,
      address_id: address.address_id, next_cursor: null, items: [{ interface: 'GE1/0/1', ac_id: 3,
        source_id: 4, generation_id: 1, observed_at_ns: '101', rx_dbm: -7.55, tx_dbm: null }] }
    nativeApi.getTracksideApBusinessPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      items: [row], next_cursor: null, facts_status: 'unavailable', verified_zero_switch_observations: 0 })
    nativeApi.getIntegerCatalogDevice.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: row.fit_ap_id, name: row.ap_name, kind: 'fit_ap', retired: false, org_id: 1 },
      controller_id: 3, addresses: { items: [address], has_more: false, next_cursor: null },
      ports: { items: [], has_more: false, next_cursor: null } })
    nativeApi.getFitApOpticalPage.mockResolvedValue(optical)
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], has_more: false })
    platformMocks.v2NativeCollectionScopes = [{ operation: 'fit-ap', deviceId: '5', addressId: '9' }]
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    platformMocks.requestV2NativeCollection.mockResolvedValue({ status: 'observed' })
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const wrapper = mount(TracksideApBusinessView, { global: { directives: { loading: () => undefined }, stubs: {
      ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub,
      V2CollectionHistoryPanel: defineComponent({ template: '<div>History</div>' }),
      NcFloatingWindow: defineComponent({ name: 'OpticalDetailStub', props: { modelValue: Boolean, title: String },
        emits: ['update:modelValue'], template: '<div v-if="modelValue"><h2>{{ title }}</h2><slot /></div>' }),
    } } })
    const success = vi.spyOn(ElMessage, 'success').mockImplementation(() => '' as never)
    const warning = vi.spyOn(ElMessage, 'warning').mockImplementation(() => '' as never)
    let resolveRead!: (value: typeof optical) => void
    let rejectRead!: (reason: Error) => void
    try {
      await flushPromises()
      await buttons(wrapper, '定位本页已批准光衰目标')[0].trigger('click')
      await flushPromises()
      nativeApi.getFitApOpticalPage.mockImplementationOnce(() => new Promise((resolve, reject) => { resolveRead = resolve; rejectRead = reject }))
      await buttons(wrapper, '采集当前光衰')[0].trigger('click')
      await flushPromises()
      expect(success).not.toHaveBeenCalled()
      expect(wrapper.text()).toContain('正在重新读取')
      if (scenario === 'closed' || scenario === 'reopened') {
        wrapper.findComponent({ name: 'OpticalDetailStub' }).vm.$emit('update:modelValue', false)
        await flushPromises()
        if (scenario === 'reopened') {
          await buttons(wrapper, 'Synthetic AP')[0].trigger('click')
          await flushPromises()
          expect(wrapper.text()).toContain('Synthetic AP · AP 业务详情')
        }
        resolveRead(optical)
        await flushPromises()
        expect(success).not.toHaveBeenCalled()
        expect(warning).not.toHaveBeenCalled()
        expect(wrapper.text()).not.toContain('已重新读取当前光衰事实')
        return
      }
      if (scenario === 'read-failed') {
        nativeApi.getFitApOpticalPage.mockRejectedValue(new Error('synthetic Current evidence unavailable'))
        rejectRead(new Error('synthetic Current evidence unavailable'))
      } else {
        const result = scenario === 'empty' ? { ...optical, items: [] } : scenario === 'ac-drift'
          ? { ...optical, items: [{ ...optical.items[0], ac_id: 4 }] } : optical
        nativeApi.getFitApOpticalPage.mockResolvedValue(result)
        resolveRead(result)
      }
      await flushPromises()
      if (scenario === 'observed') {
        expect(success).toHaveBeenCalledExactlyOnceWith('AP 光衰已采集并发布到 V2 当前事实；原始数据已保存。')
        expect(warning).not.toHaveBeenCalled()
        expect(wrapper.text()).toContain('已重新读取当前光衰事实')
      } else {
        expect(success).not.toHaveBeenCalled()
        expect(warning).toHaveBeenCalledExactlyOnceWith('AP 光衰采集已返回，但当前事实未能读回；请核对历史记录，不要重复采集。')
        expect(wrapper.text()).toContain('当前光衰事实未能读回')
        expect(wrapper.text()).not.toContain('已重新读取当前光衰事实')
        if (scenario !== 'empty') expect(wrapper.text()).toContain('当前光衰数据不可读取')
      }
    } finally {
      resolveRead?.(optical)
      await flushPromises()
      success.mockRestore()
      warning.mockRestore()
      wrapper.unmount()
    }
  })

  it('locates only the visible approved AP address and reads persisted facts after explicit collection', async () => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const row: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: 3, planning_state: 'not_recorded',
      switch_device_id: null, switch_address_id: null, association_state: 'unavailable', ap_optical_state: 'unavailable',
      lldp_observed_at_ns: null, ap_optical_observed_at_ns: null, site: 'TEST station', device_name: null,
      switch_vendor: null, interface_name: null, link_status: null, ap_mac: null, ap_name: 'Approved AP',
      switch_rx_power: null, switch_optical_status: null, ap_rx_power: null, ap_optical_status: null, updated_at: null,
    }
    const other = { ...row, fit_ap_id: '9007199254740997', ap_name: 'Other AP' }
    nativeApi.getTracksideApBusinessPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      items: [row, other], next_cursor: null, facts_status: 'unavailable', verified_zero_switch_observations: 0 })
    const primary = { address_id: '9007199254740998', role: 'PRIMARY', address: '192.0.2.12' }
    const backup = { address_id: '9007199254740999', role: 'BACKUP', address: '192.0.2.13' }
    nativeApi.getIntegerCatalogDevice.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: row.fit_ap_id, name: row.ap_name, kind: 'fit_ap', retired: false, org_id: 1 },
      controller_id: 3, addresses: { items: [primary, backup], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } })
    nativeApi.getFitApOpticalPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      fit_ap_id: row.fit_ap_id, address_id: backup.address_id, next_cursor: null,
      items: [{ interface: 'GE1/0/1', ac_id: 3, source_id: 4, generation_id: 1, observed_at_ns: '101', rx_dbm: 0, tx_dbm: null }] })
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], has_more: false })
    platformMocks.v2NativeCollectionScopes = [{ operation: 'fit-ap', deviceId: String(row.fit_ap_id), addressId: backup.address_id }]
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    platformMocks.requestV2NativeCollection.mockResolvedValue({ status: 'observed' })
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const wrapper = mount(TracksideApBusinessView, { global: { directives: { loading: () => undefined }, stubs: {
      ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub,
      V2CollectionHistoryPanel: defineComponent({ template: '<div>History</div>' }),
      NcFloatingWindow: defineComponent({ props: { modelValue: Boolean, title: String }, template: '<div v-if="modelValue"><h2>{{ title }}</h2><slot /></div>' }),
    } } })
    await flushPromises()
    expect(buttons(wrapper, '更新全部光衰')[0].attributes('disabled')).toBeDefined()
    nativeApi.getIntegerCatalogDevice.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: row.fit_ap_id, name: row.ap_name, kind: 'fit_ap', retired: false, org_id: 1 },
      controller_id: 3, addresses: { items: [primary], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } })
    await buttons(wrapper, '定位本页已批准光衰目标')[0].trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('未自动改用其他地址')
    expect(buttons(wrapper, '采集当前光衰')).toHaveLength(0)
    expect(nativeApi.getFitApOpticalPage).not.toHaveBeenCalled()
    await buttons(wrapper, '定位本页已批准光衰目标')[0].trigger('click')
    await flushPromises()
    expect(platformMocks.requestV2NativeCollection).not.toHaveBeenCalled()
    expect(nativeApi.getFitApOpticalPage.mock.calls[0][0]).toEqual({ ...scope, fitApId: row.fit_ap_id, addressId: backup.address_id })
    expect(buttons(wrapper, '采集当前光衰')).toHaveLength(1)
    await buttons(wrapper, '采集当前光衰')[0].trigger('click')
    await flushPromises()
    expect(platformMocks.requestV2NativeCollection).toHaveBeenCalledExactlyOnceWith({
      operation: 'fit-ap', deviceId: row.fit_ap_id, addressId: backup.address_id,
    })
    expect(wrapper.text()).toContain('已重新读取当前光衰事实')
    expect(nativeApi.getTracksideApBusinessPage).toHaveBeenCalledTimes(2)
    expect(api.startTracksideApUpdate).not.toHaveBeenCalled()
    // A pending response from the prior launch must not produce readback or
    // success state in the next site.
    let finish!: (value: { status: string }) => void
    platformMocks.requestV2NativeCollection.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    await buttons(wrapper, '采集当前光衰')[0].trigger('click')
    await flushPromises()
    markSiteContextSwitching()
    await flushPromises()
    const beforeRows = nativeApi.getTracksideApBusinessPage.mock.calls.length
    const beforeOptical = nativeApi.getFitApOpticalPage.mock.calls.length
    finish({ status: 'observed' })
    await flushPromises()
    expect(nativeApi.getTracksideApBusinessPage.mock.calls.length).toBe(beforeRows)
    expect(nativeApi.getFitApOpticalPage.mock.calls.length).toBe(beforeOptical)
    expect(wrapper.text()).not.toContain('已重新读取当前光衰事实')
    wrapper.unmount()
  })

  it.each(['unconfirmed', 'rejected'] as const)('blocks retry of a single AP optical task after an %s outcome until exact drain is confirmed', async outcome => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const row: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: 3, planning_state: 'not_recorded',
      switch_device_id: null, switch_address_id: null, association_state: 'unavailable', ap_optical_state: 'unavailable',
      lldp_observed_at_ns: null, ap_optical_observed_at_ns: null, site: 'TEST station', device_name: null,
      switch_vendor: null, interface_name: null, link_status: null, ap_mac: null, ap_name: 'Uncertain AP',
      switch_rx_power: null, switch_optical_status: null, ap_rx_power: null, ap_optical_status: null, updated_at: null,
    }
    const address = { address_id: '9007199254740998', role: 'PRIMARY', address: '192.0.2.12' }
    nativeApi.getTracksideApBusinessPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      items: [row], next_cursor: null, facts_status: 'unavailable', verified_zero_switch_observations: 0 })
    nativeApi.getIntegerCatalogDevice.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: row.fit_ap_id, name: row.ap_name, kind: 'fit_ap', retired: false, org_id: 1 },
      controller_id: 3, controller_assignment_period: '2', addresses: { items: [address], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } })
    nativeApi.getFitApOpticalPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      fit_ap_id: row.fit_ap_id, address_id: address.address_id, next_cursor: null, items: [] })
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], has_more: false })
    platformMocks.v2NativeCollectionScopes = [{ operation: 'fit-ap', deviceId: String(row.fit_ap_id), addressId: String(address.address_id) }]
    platformMocks.v2RuntimeCollectionOperations = ['fit-ap']
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    platformMocks.requestV2NativeCollection.mockReset()
    if (outcome === 'unconfirmed') platformMocks.requestV2NativeCollection.mockResolvedValueOnce({ status: 'unconfirmed' })
    else platformMocks.requestV2NativeCollection.mockRejectedValueOnce(new Error('Electron response interrupted'))
    platformMocks.requestV2NativeCollection.mockResolvedValue({ status: 'observed' })
    platformMocks.recoverV2NativeCollection = vi.fn().mockResolvedValueOnce({ status: 'unconfirmed' }).mockResolvedValue({ status: 'drained' })
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const wrapper = mount(TracksideApBusinessView, { global: { directives: { loading: () => undefined }, stubs: {
      ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub,
      V2CollectionHistoryPanel: defineComponent({ template: '<div>History</div>' }),
      NcFloatingWindow: defineComponent({ props: { modelValue: Boolean, title: String }, template: '<div v-if="modelValue"><h2>{{ title }}</h2><slot /></div>' }),
    } } })
    await flushPromises()
    await buttons(wrapper, '定位本页已批准光衰目标')[0].trigger('click')
    await flushPromises()
    const collect = () => buttons(wrapper, '采集当前光衰')[0]!
    const recover = () => buttons(wrapper, '确认原任务排空')[0]!
    expect(collect().attributes('disabled')).toBeUndefined()
    await collect().trigger('click')
    await flushPromises()
    expect(platformMocks.requestV2NativeCollection).toHaveBeenCalledExactlyOnceWith({
      operation: 'fit-ap', deviceId: row.fit_ap_id, addressId: address.address_id,
      opticalSelection: { ac_id: '3', assignment_period: '2', role: 'PRIMARY', address: address.address },
    })
    expect(collect().attributes('disabled')).toBeDefined()
    expect(recover().attributes('disabled')).toBeUndefined()
    expect(wrapper.text()).toContain('不要重复采集')
    await collect().trigger('click')
    expect(platformMocks.requestV2NativeCollection).toHaveBeenCalledTimes(1)
    await recover().trigger('click')
    await flushPromises()
    expect(platformMocks.recoverV2NativeCollection).toHaveBeenCalledExactlyOnceWith({
      operation: 'fit-ap', deviceId: row.fit_ap_id, addressId: address.address_id,
    })
    expect(collect().attributes('disabled')).toBeDefined()
    await recover().trigger('click')
    await flushPromises()
    expect(platformMocks.recoverV2NativeCollection).toHaveBeenCalledTimes(2)
    expect(collect().attributes('disabled')).toBeUndefined()
    await collect().trigger('click')
    await flushPromises()
    expect(platformMocks.requestV2NativeCollection).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('opens native AP business detail and re-reads persisted optical and LLDP evidence when returning from the native menus', async () => {
    const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
    const row: NativeRow = {
      fit_ap_id: '9007199254740995', ac_id: 3, planning_state: 'not_recorded',
      switch_device_id: 81727, switch_address_id: 81728,
      association_state: 'reported_ip_match', ap_optical_state: 'observed',
      lldp_observed_at_ns: '100', ap_optical_observed_at_ns: '101',
      site: 'TEST station', device_name: 'TEST switch', switch_vendor: null, interface_name: 'GE1/0/1',
      link_status: null, ap_mac: 'aa:bb:cc:dd:ee:ff', ap_name: 'TEST AP', switch_rx_power: null,
      switch_optical_status: null, ap_rx_power: 0, ap_optical_status: null, updated_at: '101',
    }
    const page = { site_id: scope.siteId, launch_id: scope.launchId, items: [row], next_cursor: null,
      facts_status: 'available', verified_zero_switch_observations: 1 } satisfies NativePage
    const afterRow: NativeRow = { ...row, association_state: 'not_observed', device_name: null, interface_name: null,
      switch_device_id: null, switch_address_id: null,
      ap_mac: null, lldp_observed_at_ns: null, ap_rx_power: -2.5, ap_optical_observed_at_ns: '102', updated_at: '102' }
    const address = { address_id: '9007199254740996', role: 'PRIMARY', address: '192.0.2.11' }
    nativeApi.getTracksideApBusinessPage
      .mockResolvedValueOnce(page)
      .mockResolvedValueOnce(page)
      .mockResolvedValue({ ...page, items: [afterRow] })
    nativeApi.getIntegerCatalogDevice.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: row.fit_ap_id, name: row.ap_name, kind: 'fit_ap', retired: false, org_id: 1 },
      controller_id: 3, addresses: { items: [address], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } })
    const optical = { site_id: scope.siteId, launch_id: scope.launchId, fit_ap_id: row.fit_ap_id, address_id: address.address_id,
      next_cursor: null, items: [{ interface: 'GE1/0/1', ac_id: 3, source_id: 4, generation_id: 1, observed_at_ns: '101', rx_dbm: 0, tx_dbm: null }] }
    nativeApi.getFitApOpticalPage.mockResolvedValueOnce(optical).mockResolvedValue({ ...optical, items: [{ ...optical.items[0], rx_dbm: -2.5 }] })
    nativeApi.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, items: [], has_more: false })
    platformMocks.v2NativeCollectionScopes = [{ operation: 'switch-lldp', deviceId: String(row.switch_device_id), addressId: String(row.switch_address_id) }]
    platformMocks.requestV2NativeCollection.mockResolvedValue({ status: 'observed' })
    const historyMounts: string[] = []
    const HistoryStub = defineComponent({
      props: { operation: String, addressRole: String, deviceId: [Number, String], addressId: [Number, String] },
      setup(props) { onMounted(() => historyMounts.push(props.operation || '')) },
      template: '<section data-testid="trackside-history-stub">统一采集历史 / Raw · {{ operation }}</section>',
    })
    platformMocks.hostType = 'electron'
    platformMocks.runtimeBinding = scope
    setSiteContextMode('v2-product')
    setActiveSiteContext({ site_id: scope.siteId, revision: scope.launchId })
    const wrapper = mount(TracksideApBusinessView, { global: { directives: { loading: () => undefined }, stubs: {
      ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub,
      V2CollectionHistoryPanel: HistoryStub,
      NcFloatingWindow: defineComponent({ props: { modelValue: Boolean, title: String }, template: '<div v-if="modelValue"><h2>{{ title }}</h2><slot /></div>' }),
    } } })
    await flushPromises()
    await buttons(wrapper, 'TEST AP')[0].trigger('click')
    await flushPromises()
    expect(nativeApi.getIntegerCatalogDevice).toHaveBeenCalledWith(scope.siteId, row.fit_ap_id, expect.objectContaining({ signal: expect.anything() }))
    expect(nativeApi.getFitApOpticalPage.mock.calls[0][0]).toEqual({ ...scope, fitApId: row.fit_ap_id, addressId: address.address_id })
    expect(wrapper.text()).toContain('主管理 · 192.0.2.11')
    expect(wrapper.text()).toContain('统一采集历史')
    expect(wrapper.findAllComponents(HistoryStub).find(panel => panel.props('operation') === 'FIT_AP_OPTICAL')?.props('addressRole')).toBe('PRIMARY')
    nativeApi.getIntegerCatalogDevice.mockResolvedValueOnce({
      site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: 3, name: 'Registered AC', kind: 'ac', retired: false, org_id: 1 },
      controller_id: null, addresses: { items: [
        { address_id: 41, role: 'PRIMARY', address: '192.0.2.80' },
        { address_id: 42, role: 'BACKUP', address: '192.0.2.81' },
      ], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null },
    })
    await buttons(wrapper, '查看所属 AC')[0].trigger('click')
    await flushPromises()
    expect(nativeApi.getIntegerCatalogDevice).toHaveBeenLastCalledWith(scope.siteId, '3', expect.objectContaining({ signal: expect.anything() }))
    expect(wrapper.text()).toContain('当前所属 AC：Registered AC')
    expect(wrapper.text()).toContain('AC 备用 · 192.0.2.81')
    expect(wrapper.text()).toContain('已验证 LLDP 关联：TEST switch / GE1/0/1')
    const initialPortHistory = wrapper.findAllComponents(HistoryStub).filter(panel => panel.props('operation') === 'SWITCH_PORT_INVENTORY')
    expect(initialPortHistory).toHaveLength(1)
    expect(initialPortHistory[0].props('deviceId')).toBe(row.switch_device_id)
    expect(initialPortHistory[0].props('addressId')).toBe(row.switch_address_id)
    expect(initialPortHistory[0].attributes('persisted-switch-ports')).toBe('')
    expect(initialPortHistory[0].attributes('switch-address-history-across-roles')).toBe('')
    const initialLldpHistory = wrapper.findAllComponents(HistoryStub).find(panel => panel.props('operation') === 'SWITCH_LLDP')!
    expect(initialLldpHistory.props('deviceId')).toBe(row.switch_device_id)
    expect(initialLldpHistory.props('addressId')).toBe(row.switch_address_id)
    expect(initialLldpHistory.attributes('persisted-switch-lldp')).toBe('')
    expect(initialLldpHistory.attributes('switch-address-history-across-roles')).toBe('')
    expect(buttons(wrapper, '采集交换机端口')).toHaveLength(0)
    expect(wrapper.text()).toContain('单任务采集')
    await buttons(wrapper, '复制本页表格')[0].trigger('click')
    await flushPromises()
    expect(platformMocks.writeClipboardText).toHaveBeenCalledTimes(1)
    const copied = platformMocks.writeClipboardText.mock.calls[0][0] as string
    expect(copied.split('\r\n').map((line) => line.split('\t').length)).toEqual([13, 13])
    expect(copied).toContain('TEST AP')
    expect(copied).not.toContain(row.fit_ap_id)
    nativeApi.getSwitchLldpPage.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId,
      device_id: row.switch_device_id, address_id: row.switch_address_id, status: 'observed', observed_at_ns: '102',
      next_cursor: null, items: [], association_basis: 'CURRENT_STATIC_MANAGEMENT_ADDRESS', neighbor_associations: [] })
    await buttons(wrapper, '查看交换机 LLDP')[0].trigger('click')
    await flushPromises()
    expect(nativeApi.getSwitchLldpPage.mock.calls[0][0]).toEqual({ ...scope, deviceId: row.switch_device_id, addressId: row.switch_address_id })
    expect(wrapper.text()).toContain('已验证本次观测为零邻居')
    expect(wrapper.text()).toContain('当前邻居观测已变化')
    expect(wrapper.text()).not.toContain(String(row.switch_device_id))
    expect(historyMounts.filter((operation) => operation === 'SWITCH_LLDP')).toHaveLength(1)
    await buttons(wrapper, '采集当前 LLDP')[0].trigger('click')
    await flushPromises()
    expect(platformMocks.requestV2NativeCollection).toHaveBeenCalledWith({
      operation: 'switch-lldp', deviceId: String(row.switch_device_id), addressId: String(row.switch_address_id),
    })
    expect(nativeApi.getSwitchLldpPage).toHaveBeenCalledTimes(3)
    expect(nativeApi.getTracksideApBusinessPage).toHaveBeenCalledTimes(2)
    expect(historyMounts.filter((operation) => operation === 'SWITCH_LLDP')).toHaveLength(2)
    expect(wrapper.findAllComponents(HistoryStub).find(panel => panel.props('operation') === 'SWITCH_LLDP')!.text()).toContain('SWITCH_LLDP')
    const neighborDeviceId = '9007199254741010'
    const neighborAddressId = '9007199254741011'
    const rawNeighbors = [
      { local_interface: 'GE1/0/1', neighbor_ip: '192.0.2.50', neighbor_sysname: 'reported name' },
      { local_interface: 'GE1/0/2', neighbor_ip: '192.0.2.51' },
      { local_interface: 'GE1/0/3', neighbor_ip: '192.0.2.52' },
      { local_interface: 'GE1/0/4' }, { local_interface: 'GE1/0/5', neighbor_ip: 'invalid' },
    ]
    nativeApi.getSwitchLldpPage.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId,
      device_id: row.switch_device_id, address_id: row.switch_address_id, status: 'observed', observed_at_ns: '102',
      next_cursor: null, items: rawNeighbors, association_basis: 'CURRENT_STATIC_MANAGEMENT_ADDRESS',
      neighbor_associations: [
        { state: 'MAPPED', device_id: neighborDeviceId, address_id: neighborAddressId, role: 'BACKUP' },
        ...['AMBIGUOUS', 'UNMAPPED', 'MISSING_IP', 'INVALID_IP'].map(state => ({ state, device_id: null, address_id: null, role: null })),
      ] })
    await buttons(wrapper, '查看交换机 LLDP')[0].trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('地址冲突，不能唯一关联')
    expect(wrapper.text()).toContain('未匹配当前登记地址')
    expect(wrapper.text()).toContain('未报告邻居 IP')
    expect(wrapper.text()).toContain('报告 IP 无效')
    expect(wrapper.text()).toContain('不代表采集时身份或设备在线')
    expect(rawNeighbors[0]).toEqual({ local_interface: 'GE1/0/1', neighbor_ip: '192.0.2.50', neighbor_sysname: 'reported name' })
    nativeApi.getIntegerCatalogDevice.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: neighborDeviceId, name: 'Registered TEST neighbor', kind: 'switch', retired: false, org_id: null },
      controller_id: null, addresses: { items: [{ address_id: neighborAddressId, role: 'BACKUP', address: '192.0.2.50' }], has_more: false, next_cursor: null },
      ports: { items: [], has_more: false, next_cursor: null } })
    await buttons(wrapper, '已关联 · 备用')[0].trigger('click')
    await flushPromises()
    expect(nativeApi.getIntegerCatalogDevice).toHaveBeenLastCalledWith(scope.siteId, neighborDeviceId, expect.objectContaining({ afterAddressId: '9007199254741010', signal: expect.anything() }))
    expect(wrapper.text()).toContain('当前登记设备：Registered TEST neighbor · 备用 192.0.2.50')
    expect(wrapper.text()).not.toContain(neighborDeviceId)
    expect(wrapper.text()).not.toContain(neighborAddressId)
    const detailTable = () => wrapper.findAllComponents(NcDataTableStub).find((item) => item.props('tableId') === 'trackside-native-ap-optical')!
    expect(detailTable().props('data')).toEqual([{ ...optical.items[0], rx_dbm: -2.5 }])
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    expect(nativeApi.getTracksideApBusinessPage).toHaveBeenCalledTimes(3)
    expect(nativeApi.getFitApOpticalPage).toHaveBeenCalledTimes(3)
    expect(detailTable().props('data')).toEqual([{ ...optical.items[0], rx_dbm: -2.5 }])
    expect(wrapper.text()).toContain('没有可确认的当前 LLDP 关联')
    const lldpHistory = wrapper.findAllComponents(HistoryStub).filter(panel => panel.props('operation') === 'SWITCH_LLDP')
    expect(lldpHistory).toHaveLength(1)
    expect(lldpHistory[0].props('deviceId')).toBe(row.switch_device_id)
    expect(lldpHistory[0].props('addressId')).toBe(row.switch_address_id)
    expect(wrapper.text()).toContain('此前已核实的 LLDP 历史目标：TEST switch')
    const previousPortHistory = wrapper.findAllComponents(HistoryStub).filter(panel => panel.props('operation') === 'SWITCH_PORT_INVENTORY')
    expect(previousPortHistory).toHaveLength(1)
    expect(previousPortHistory[0].props('deviceId')).toBe(row.switch_device_id)
    expect(previousPortHistory[0].props('addressId')).toBe(row.switch_address_id)
    expect(wrapper.text()).not.toContain('已验证本次观测为零邻居')
    expect(wrapper.text()).not.toContain('Registered TEST neighbor')
    expect(wrapper.text()).not.toContain(String(row.fit_ap_id))
    expect(wrapper.text()).not.toContain('当前所属 AC：Registered AC')
    nativeApi.getFitApOpticalPage.mockResolvedValueOnce({ ...optical, items: [{ ...optical.items[0], ac_id: 4, rx_dbm: -5 }] })
    await buttons(wrapper, '刷新光衰')[0].trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('AC 关联已变化；无法确认是否存在有效观测')
    expect(detailTable()).toBeUndefined()
    const opticalReads = nativeApi.getFitApOpticalPage.mock.calls.length
    nativeApi.getIntegerCatalogDevice.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId,
      device: { device_id: row.fit_ap_id, name: row.ap_name, kind: 'fit_ap', retired: false, org_id: 1 },
      controller_id: 4, addresses: { items: [address], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } })
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    expect(wrapper.text()).toContain('AP 与 AC 关联已变化，请刷新当前业务表')
    const opticalHistory = wrapper.findAllComponents(HistoryStub).filter(panel => panel.props('operation') === 'FIT_AP_OPTICAL')
    expect(opticalHistory).toHaveLength(1)
    expect(opticalHistory[0].props('deviceId')).toBe(row.fit_ap_id)
    expect(opticalHistory[0].props('addressId')).toBe(address.address_id)
    expect(opticalHistory[0].props('addressRole')).toBe('PRIMARY')
    expect(wrapper.text()).toContain('历史核对地址：主管理 · 192.0.2.11')
    expect(nativeApi.getFitApOpticalPage).toHaveBeenCalledTimes(opticalReads)
    expect(detailTable()).toBeUndefined()
    nativeApi.getIntegerCatalogDevice.mockRejectedValueOnce(new Error('Static unavailable'))
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    expect(wrapper.text()).toContain('当前 AP 基础资料不可读取')
    expect(wrapper.findAllComponents(HistoryStub).filter(panel => panel.props('operation') === 'FIT_AP_OPTICAL')).toHaveLength(1)
    expect(nativeApi.getFitApOpticalPage).toHaveBeenCalledTimes(opticalReads)
    nativeApi.getTracksideApBusinessPage.mockRejectedValueOnce(new Error('read failed'))
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    expect(wrapper.text()).toContain('轨旁 AP 资料暂不可用')
    expect(wrapper.text()).not.toContain('AP 业务详情')
    expect(wrapper.findAllComponents(HistoryStub)).toHaveLength(0)
    await buttons(wrapper, '复制本页表格')[0].trigger('click')
    expect(platformMocks.writeClipboardText).toHaveBeenCalledTimes(1)
    expect(api.startTracksideApUpdate).not.toHaveBeenCalled()
    expect(api.startTracksideApBusinessExport).not.toHaveBeenCalled()
    await buttons(wrapper, '刷新')[0].trigger('click')
    await flushPromises()
    await buttons(wrapper, 'TEST AP')[0].trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('没有可确认的当前 LLDP 关联')
    expect(wrapper.findAllComponents(HistoryStub).filter(panel => panel.props('operation') === 'SWITCH_LLDP')).toHaveLength(0)
    expect(wrapper.findAllComponents(HistoryStub).filter(panel => panel.props('operation') === 'SWITCH_PORT_INVENTORY')).toHaveLength(0)
    wrapper.unmount()
  })

  it('renders the business table without the removed task card', async () => {
    const wrapper = await mountView()

    expect(wrapper.text()).not.toContain('轨旁 AP 任务')
    expect(wrapper.text()).not.toContain('停止、日志和恢复统一在任务窗口处理')
    expect(wrapper.text()).not.toContain('保存导出表格')
    expect(wrapper.text()).not.toContain('结果项')
    expect(buttons(wrapper, '打开任务中心')).toHaveLength(0)
    expect(wrapper.find('.business-table-host').exists()).toBe(true)
    expect(wrapper.find('[data-testid="trackside-core-summary"]').findAll('.kpi-item')).toHaveLength(8)
    expect(wrapper.find('[data-testid="trackside-online-overview"]').text()).toContain('在线978')
    expect(wrapper.find('[data-testid="trackside-online-overview"]').text()).toContain('98.6%')
    expect(wrapper.find('[data-testid="trackside-diagnostic-summary"]').findAll('.diagnostic-item')).toHaveLength(5)
    expect(wrapper.find('[data-table-id="trackside-ap-business"]').attributes('data-height')).toBe('100%')
    const mainTable = wrapper.getComponent(NcDataTableStub)
    const mainRowKey = mainTable.props('rowKey') as (row: TracksideApBusinessRow) => string
    expect(mainRowKey(rows[0])).toContain(`${rows[0].device_name}|${rows[0].interface_name}`)
    const tableColumns = wrapper.getComponent(NcDataTableStub).props('columns') as Array<Record<string, unknown>>
    expect(tableColumns.map((column) => column.key)).toEqual([
      'selection', 'site', 'device_name', 'switch_vendor', 'interface_name', 'link_status',
      'ap_mac', 'ap_name', 'switch_rx_power', 'switch_optical_status', 'ap_rx_power',
      'ap_optical_status', 'updated_at', 'actions',
    ])
    expect(tableColumns.find((column) => column.key === 'ap_mac')).toMatchObject({ stretch: 'priority' })
    expect(wrapper.find('[data-table-id="trackside-ap-business-task-result"]').exists()).toBe(false)
    expect(wrapper.find('input[placeholder="站点"]').exists()).toBe(false)
    expect(wrapper.find('select').exists()).toBe(true)
    wrapper.unmount()
  })

  it('loads the configured line-level maintenance scope without a daily project selector', async () => {
    const wrapper = await mountView()

    expect(wrapper.find('[data-testid="trackside-formal-project"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('请选择已发布建设项目')
    expect(api.listTracksideApBusiness).toHaveBeenCalledWith(
      expect.not.objectContaining({ project_id: expect.anything() }),
      expect.any(AbortSignal),
    )
    expect(api.getTracksideApOnlineStatus).toHaveBeenCalledWith('', 'demo', expect.any(AbortSignal))
    wrapper.unmount()
  })

  it('shows switch link down without substituting a historical Rx sample', async () => {
    const downRow: TracksideApBusinessRow = {
      ...rows[0],
      link_status: 'DOWN',
      switch_rx_power: null,
      switch_optical_status: 'link_down',
      switch_optical_data_status: 'stale',
      switch_optical_valid: false,
      switch_optical: { rx_power: '', status: 'link_down', freshness: 'unknown', collected_at: '', collection_status: '', error: '' },
      switch_last_known_rx_power: '-36.96',
      switch_last_known_optical_updated_at: '2026-09-14T16:18:26+08:00',
    }
    api.listTracksideApBusiness.mockResolvedValueOnce(page([downRow]))

    const wrapper = await mountView()

    expect(wrapper.find('[data-metric="port-down"]').text()).toContain('端口 DOWN1')
    const table = wrapper.get('[data-table-id="trackside-ap-business"]')
    expect(table.text()).toContain('暂无有效采样')
    expect(table.text()).toContain('链路断开')
    expect(table.text()).not.toContain('-36.96')
    wrapper.unmount()
  })

  it('keeps planning and physical AP counts while omitting identification metrics', async () => {
    const items = rows.map((row, index) => index === 0
      ? {
          ...row,
          recognition_status: 'identified' as const,
          primary_reason_code: '',
          ap_identity_entity_id: 'ac:ap-1',
          identity_match_status: 'matched',
        }
      : {
          ...row,
          recognition_status: 'unidentified' as const,
          primary_reason_code: 'EMPTY_CONFIGURED_PORT',
          primary_reason_label: '空闲/未接 AP',
          identity_match_status: 'unresolved',
        })
    api.listTracksideApBusiness.mockResolvedValueOnce({
      ...page(items),
      configured_ap_port_total: 956,
      planned_ap_total: 673,
      identified_ap_port_total: 621,
      unidentified_ap_port_total: 335,
      physical_ap_total: 621,
      unidentified_reason_counts: { EMPTY_CONFIGURED_PORT: 334, LLDP_STALE: 1 },
    })

    const wrapper = await mountView()

    expect(wrapper.text()).not.toContain('端口识别621 / 956')
    expect(wrapper.text()).toContain('规划 AP673')
    expect(wrapper.text()).toContain('物理 AP621')
    expect(wrapper.text()).not.toContain('未识别端口 335')
    expect(wrapper.text()).not.toContain('空闲/未接 AP')
    expect(wrapper.find('.recognition-reason-neutral').exists()).toBe(false)
    const columns = wrapper.getComponent(NcDataTableStub).props('columns') as Array<Record<string, unknown>>
    expect(columns.find((column) => column.key === 'recognition_status')).toBeUndefined()
    expect(columns.find((column) => column.key === 'primary_reason_code')).toBeUndefined()
    wrapper.unmount()
  })

  it('renders WPS controls for the Full packaged snapshot and hides them for Customer', async () => {
    const fullWrapper = await mountView()

    expect(buttons(fullWrapper, '同步云文档')).toHaveLength(1)
    expect(buttons(fullWrapper, '打开云文档')).toHaveLength(1)
    expect(buttons(fullWrapper, '配置云文档')).toHaveLength(1)
    expect(fullWrapper.findComponent(TracksideApWpsConfigDialog).exists()).toBe(true)
    expect(api.listTracksideWpsTargets).toHaveBeenCalled()
    fullWrapper.unmount()

    api.listTracksideWpsTargets.mockClear()
    setRendererFeaturesForTest(customerPackagedFeatureSnapshot)
    const customerWrapper = await mountView()

    expect(buttons(customerWrapper, '同步云文档')).toHaveLength(0)
    expect(buttons(customerWrapper, '打开云文档')).toHaveLength(0)
    expect(buttons(customerWrapper, '配置云文档')).toHaveLength(0)
    expect(customerWrapper.findComponent(TracksideApWpsConfigDialog).exists()).toBe(false)
    expect(api.listTracksideWpsTargets).not.toHaveBeenCalled()
    customerWrapper.unmount()
  })

  it('opens the single WPS cloud document configuration and saves its connection', async () => {
    const initialTargets = wpsTargets(false)
    api.listTracksideWpsTargets.mockResolvedValue(initialTargets)
    const wrapper = await mountView()

    expect(wrapper.text()).toContain('在线文档连接、webhook 或脚本令牌尚未完整配置')
    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('令牌未配置')

    const dialog = wrapper.getComponent(TracksideApWpsConfigDialog)
    const vm = dialog.vm as unknown as {
      drafts: Array<{ target_code: string; token: string; document_open_url: string; webhook_url: string }>
      saveTargetConfiguration: (code: 'wps_standard_spreadsheet') => Promise<boolean>
    }
    vm.drafts[0].token = 'standard-test-token'
    vm.drafts[0].document_open_url = 'https://www.kdocs.cn/l/standard-updated'
    vm.drafts[0].webhook_url = 'https://www.kdocs.cn/api/v3/ide/file/standard-updated/script/test/sync_task'
    api.listTracksideWpsTargets.mockResolvedValue(wpsTargets(true))

    await vm.saveTargetConfiguration('wps_standard_spreadsheet')
    expect(api.updateTracksideWpsTarget).toHaveBeenNthCalledWith(1, 'wps_standard_spreadsheet', expect.objectContaining({
      token: 'standard-test-token',
      document_open_url: 'https://www.kdocs.cn/l/standard-updated',
      webhook_url: 'https://www.kdocs.cn/api/v3/ide/file/standard-updated/script/test/sync_task',
    }))
    expect(vm.drafts[0].token).toBe('')
    wrapper.unmount()
  })

  it('saves an empty disabled WPS target without requiring connection URLs', async () => {
    const initialTargets = wpsTargets(false).map((target) => ({
      ...target,
      document_open_url: '',
      webhook_url: '',
    }))
    api.listTracksideWpsTargets.mockResolvedValue(initialTargets)
    const wrapper = await mountView()
    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()

    const dialog = wrapper.getComponent(TracksideApWpsConfigDialog)
    const vm = dialog.vm as unknown as {
      drafts: Array<{ enabled: boolean; timeout_seconds: number; document_open_url: string; webhook_url: string; token: string }>
      saveTargetConfiguration: (code: 'wps_standard_spreadsheet') => Promise<boolean>
    }
    vm.drafts[0].enabled = false
    vm.drafts[0].document_open_url = ''
    vm.drafts[0].webhook_url = ''
    vm.drafts[0].token = ''
    api.listTracksideWpsTargets.mockResolvedValue(initialTargets.map((target) => ({ ...target, enabled: false })))

    await expect(vm.saveTargetConfiguration('wps_standard_spreadsheet')).resolves.toBe(true)
    expect(api.updateTracksideWpsTarget).toHaveBeenCalledWith('wps_standard_spreadsheet', {
      enabled: false,
      timeout_seconds: 30,
    })
    wrapper.unmount()
  })

  it('saves dirty WPS edits before closing and keeps the dialog open on save failure', async () => {
    const initialTargets = wpsTargets(false)
    api.listTracksideWpsTargets.mockResolvedValue(initialTargets)
    const wrapper = await mountView()
    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()
    const dialog = wrapper.getComponent(TracksideApWpsConfigDialog)
    const vm = dialog.vm as unknown as {
      drafts: Array<{ enabled: boolean; timeout_seconds: number; document_open_url: string; webhook_url: string; token: string }>
      saveAndClose: () => Promise<void>
      errorMessage: string
    }
    vm.drafts[0].enabled = true
    vm.drafts[0].timeout_seconds = 45
    vm.drafts[0].token = 'test-only-token'
    api.listTracksideWpsTargets.mockResolvedValue([{ ...wpsTargets(true)[0], timeout_seconds: 45 }])
    await vm.saveAndClose()
    expect(api.updateTracksideWpsTarget).toHaveBeenCalledWith('wps_standard_spreadsheet', expect.objectContaining({
      enabled: true,
      timeout_seconds: 45,
      token: 'test-only-token',
    }))
    expect(dialog.emitted('update:modelValue')?.at(-1)?.[0]).toBe(false)

    api.updateTracksideWpsTarget.mockRejectedValueOnce(new Error('测试凭据失败'))
    vm.drafts[0].timeout_seconds = 50
    const closeEventsBeforeFailure = dialog.emitted('update:modelValue')?.length || 0
    await vm.saveAndClose()
    expect(dialog.emitted('update:modelValue')?.length || 0).toBe(closeEventsBeforeFailure)
    expect(vm.errorMessage).toBe('测试凭据失败')
    wrapper.unmount()
  })

  it('localizes the unsaved WPS close confirmation in English', async () => {
    setAppLocale('en_US')
    const initialTargets = wpsTargets(false)
    api.listTracksideWpsTargets.mockResolvedValue(initialTargets)
    const wrapper = await mountView()
    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()

    const dialog = wrapper.getComponent(TracksideApWpsConfigDialog)
    const vm = dialog.vm as unknown as {
      drafts: Array<{ timeout_seconds: number }>
      saveAndClose: () => Promise<void>
    }
    vm.drafts[0].timeout_seconds = 45
    api.listTracksideWpsTargets.mockResolvedValue([{ ...initialTargets[0], timeout_seconds: 45 }])

    expect(dialog.text()).toContain('Save and close')
    expect(dialog.text()).toContain('Script and remote identity details (expand as needed)')
    expect(dialog.text()).toContain('Connection, probe, and sync diagnostics (expand as needed)')
    await vm.saveAndClose()
    expect(confirmMocks.confirm).toHaveBeenCalledWith(expect.objectContaining({
      title: 'Unsaved WPS configuration',
      message: 'This site has unsaved WPS configuration. It will close after successful save; cancel keeps editing.',
      confirmText: 'Save and close',
      cancelText: 'Keep editing',
    }))
    wrapper.unmount()
  })

  it('discards a slow previous-site WPS response after a site switch', async () => {
    let resolvePreviousSite: ((value: WpsTracksideTarget[]) => void) | undefined
    const previousSiteResponse = new Promise<WpsTracksideTarget[]>((resolve) => {
      resolvePreviousSite = resolve
    })
    const currentSiteTargets = wpsTargets(true).map((target) => ({
      ...target,
      site_id: 'site-b',
      document_open_url: 'https://www.kdocs.cn/l/site-b-document',
    }))
    api.listTracksideWpsTargets.mockImplementation((siteId: string) => (
      siteId === 'demo' ? previousSiteResponse : Promise.resolve(currentSiteTargets)
    ))

    const wrapper = await mountView()
    window.dispatchEvent(new CustomEvent(BEFORE_SITE_SWITCH_EVENT, {
      detail: { targetSiteId: 'site-b' },
    }))
    window.dispatchEvent(new CustomEvent(SITE_CONTEXT_CHANGED_EVENT, { detail: { siteId: 'site-b' } }))
    await flushPromises()
    resolvePreviousSite?.(wpsTargets(true))
    await flushPromises()

    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()
    const dialog = wrapper.getComponent(TracksideApWpsConfigDialog)
    expect(dialog.props('targets')).toEqual(currentSiteTargets)
    expect((dialog.props('targets') as WpsTracksideTarget[])[0].document_open_url)
      .toBe('https://www.kdocs.cn/l/site-b-document')
    wrapper.unmount()
  })

  it('tests an unchanged WPS target without submitting the same configuration again', async () => {
    const configuredTargets = wpsTargets(true)
    api.listTracksideWpsTargets.mockResolvedValue(configuredTargets)
    api.testTracksideWpsTarget.mockResolvedValue({
      target_code: 'wps_standard_spreadsheet',
      result: {
        document_name: 'WPS 云文档',
        script_version: '2.3.0-standard',
        deployment_id: 'trackside-ap-standard-2.3.0',
      },
    })
    const wrapper = await mountView()
    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()
    const dialog = wrapper.getComponent(TracksideApWpsConfigDialog)
    const vm = dialog.vm as unknown as {
      saveTargetConfiguration: (code: 'wps_standard_spreadsheet') => Promise<boolean>
      testConnection: (code: 'wps_standard_spreadsheet') => Promise<void>
    }

    await vm.saveTargetConfiguration('wps_standard_spreadsheet')
    expect(api.updateTracksideWpsTarget).not.toHaveBeenCalled()
    await vm.testConnection('wps_standard_spreadsheet')
    expect(api.updateTracksideWpsTarget).not.toHaveBeenCalled()
    expect(api.testTracksideWpsTarget).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('revalidates the current ordinary spreadsheet deployment as one workflow', async () => {
    api.listTracksideWpsTargets.mockResolvedValue(wpsTargets(true))
    api.revalidateTracksideWpsDeployment.mockResolvedValue({
      target_code: 'wps_standard_spreadsheet',
      result: { runtime_capability: 'VERIFIED' },
    })
    const wrapper = await mountView()
    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()
    const dialog = wrapper.getComponent(TracksideApWpsConfigDialog)
    const vm = dialog.vm as unknown as {
      revalidateDeployment: (code: 'wps_standard_spreadsheet') => Promise<void>
    }

    await vm.revalidateDeployment('wps_standard_spreadsheet')
    expect(api.revalidateTracksideWpsDeployment).toHaveBeenCalledWith('wps_standard_spreadsheet')
    wrapper.unmount()
  })

  it('runs Sheet tab color as an independent ordinary spreadsheet probe', async () => {
    const targets = wpsTargets(true)
    targets[0].sheet_tab_color_probe_diagnostic = {
      status: 'SUCCESS',
      sheet_tab_color_verified: true,
      expected_tab_color: '#C6EFCE',
      actual_tab_color: 13561798,
    }
    api.listTracksideWpsTargets.mockResolvedValue(targets)
    const wrapper = await mountView()
    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()
    const dialog = wrapper.getComponent(TracksideApWpsConfigDialog)
    const vm = dialog.vm as unknown as {
      sheetTabColorProbe: (code: 'wps_standard_spreadsheet') => Promise<void>
    }

    await vm.sheetTabColorProbe('wps_standard_spreadsheet')

    expect(api.probeTracksideWpsSheetTabColor).toHaveBeenCalledWith('wps_standard_spreadsheet')
    expect(api.revalidateTracksideWpsDeployment).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Sheet 标签颜色')
    wrapper.unmount()
  })

  it('runs column width as an independent ordinary spreadsheet probe', async () => {
    const targets = wpsTargets(true)
    targets[0].column_width_probe_diagnostic = {
      status: 'SUCCESS',
      column_width_verified: true,
      expected_column_widths: { A: 8, B: 15, C: 25, D: 40 },
      actual_column_widths: { A: 8, B: 15, C: 25, D: 40 },
    }
    api.listTracksideWpsTargets.mockResolvedValue(targets)
    const wrapper = await mountView()
    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()
    const dialog = wrapper.getComponent(TracksideApWpsConfigDialog)
    const vm = dialog.vm as unknown as {
      columnWidthProbe: (code: 'wps_standard_spreadsheet') => Promise<void>
    }

    await vm.columnWidthProbe('wps_standard_spreadsheet')

    expect(api.probeTracksideWpsColumnWidth).toHaveBeenCalledWith('wps_standard_spreadsheet')
    expect(api.revalidateTracksideWpsDeployment).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('列宽写后读回：已验证')
    expect(wrapper.text()).toContain('A=8，B=15，C=25，D=40')
    wrapper.unmount()
  })

  it('shows binding identity diagnostics and explicitly upgrades only a legacy binding id', async () => {
    const legacyTargets = wpsTargets(true)
    legacyTargets[0] = {
      ...legacyTargets[0],
      binding_status: 'LEGACY_BINDING_ID_MISMATCH',
      binding_id: 'wpsbind_v1_local',
      remote_binding_id: `wst_${'a'.repeat(32)}`,
      remote_site_id: 'hzl10',
      remote_site_name: '杭州地铁10号线',
      remote_business_key: 'rail_transit.trackside_ap_business',
      connection_diagnostic: {
        status: 'SUCCESS',
        binding_status: 'LEGACY_BINDING_ID_MISMATCH',
        binding_id_match: false,
        remote_document_id: TEST_DOCUMENT_ID,
        remote_site_id: 'hzl10',
        remote_site_name: '杭州地铁10号线',
        remote_business_key: 'rail_transit.trackside_ap_business',
        remote_target_code: 'wps_standard_spreadsheet',
        remote_target_type: 'WPS_STANDARD_SPREADSHEET',
        document_identity_match: true,
        site_identity_match: true,
        business_identity_match: true,
        document_match: true,
        site_match: true,
        business_match: true,
        target_code_match: true,
        target_type_match: true,
      },
    }
    const upgradedTargets = wpsTargets(true)
    upgradedTargets[0] = {
      ...legacyTargets[0],
      binding_status: 'BOUND',
      remote_binding_id: 'wpsbind_v1_local',
      connection_diagnostic: {
        ...legacyTargets[0].connection_diagnostic,
        binding_status: 'BOUND',
        binding_id_match: true,
      },
    }
    api.listTracksideWpsTargets.mockResolvedValue(legacyTargets)
    const wrapper = await mountView()
    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('当前 WPS 文档仍使用 NetConsole 旧版绑定标识')
    expect(wrapper.text()).toContain('本地 Binding ID')
    expect(wrapper.text()).toContain('wpsbind_v1_local')
    expect(wrapper.text()).toContain(`wst_${'a'.repeat(32)}`)
    expect(wrapper.text()).toContain(TEST_DOCUMENT_ID)
    expect(wrapper.text()).toContain('rail_transit.trackside_ap_business')
    expect(wrapper.text()).toContain('WPS_STANDARD_SPREADSHEET')
    expect(wrapper.text()).toContain('目标类型匹配')

    const dialog = wrapper.getComponent(TracksideApWpsConfigDialog)
    const vm = dialog.vm as unknown as {
      migrateLegacyBinding: (code: 'wps_standard_spreadsheet') => Promise<void>
    }
    api.listTracksideWpsTargets.mockResolvedValue(upgradedTargets)
    await vm.migrateLegacyBinding('wps_standard_spreadsheet')

    expect(confirmMocks.confirm).toHaveBeenCalledWith(expect.objectContaining({
      title: '升级旧版绑定标识',
      confirmText: '确认升级绑定标识',
      detail: expect.stringContaining('不会创建、清空、移动或写入任何业务 Sheet'),
    }))
    expect(api.migrateTracksideWpsLegacyBinding).toHaveBeenCalledWith('wps_standard_spreadsheet')
    expect(wrapper.text()).toContain('已绑定')
    wrapper.unmount()
  })

  it('does not migrate a legacy binding when the explicit confirmation is cancelled', async () => {
    const legacyTargets = wpsTargets(true)
    legacyTargets[0] = {
      ...legacyTargets[0],
      binding_status: 'LEGACY_BINDING_ID_MISMATCH',
      binding_id: 'wpsbind_v1_local',
      remote_binding_id: `wst_${'a'.repeat(32)}`,
      remote_site_name: '杭州地铁10号线',
    }
    api.listTracksideWpsTargets.mockResolvedValue(legacyTargets)
    confirmMocks.confirm.mockResolvedValue(false)
    const wrapper = await mountView()
    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()
    const dialog = wrapper.getComponent(TracksideApWpsConfigDialog)
    const vm = dialog.vm as unknown as {
      migrateLegacyBinding: (code: 'wps_standard_spreadsheet') => Promise<void>
    }

    await vm.migrateLegacyBinding('wps_standard_spreadsheet')

    expect(api.migrateTracksideWpsLegacyBinding).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('shows each runtime capability and treats sheet visibility as a warning', async () => {
    const configuredTargets = wpsTargets(true)
    configuredTargets[0].runtime_probe_diagnostic = {
      executed_at: '2026-08-07T18:00:00+08:00',
      status: 'SUCCESS_WITH_WARNINGS',
      operation: 'runtime_write_probe',
      message: '运行时核心能力探针通过，存在可选能力告警',
      core_verified: true,
      full_replace_ready: true,
      prepend_snapshot_ready: true,
      core_capabilities: {
        worksheet_enum: true,
        worksheet_item: true,
        worksheet_create: true,
        scalar_value2: true,
        matrix_value2: true,
        used_range: true,
        clear_contents: true,
        entire_row_insert: true,
      },
      optional_capabilities: { sheet_visibility: false },
      warnings: [{ capability: 'sheet_visibility', message: 'WPS 当前运行时无法确认系统 Sheet 隐藏状态' }],
    }
    api.listTracksideWpsTargets.mockResolvedValue(configuredTargets)
    const wrapper = await mountView()

    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('写入核心能力')
    expect(wrapper.text()).toContain('通过（有警告）')
    expect(wrapper.text()).toContain('二维数据写入与读回')
    expect(wrapper.text()).toContain('顶部整行插入')
    expect(wrapper.text()).toContain('系统 Sheet 隐藏')
    expect(wrapper.text()).toContain('全量替换：就绪')
    expect(wrapper.text()).toContain('顶部追加快照：就绪')
    expect(wrapper.text()).toContain('WPS 当前运行时无法确认系统 Sheet 隐藏状态')
    wrapper.unmount()
  })

  it('opens the WPS cloud document through the platform adapter without window.open in Electron', async () => {
    platformMocks.hostType = 'electron'
    api.listTracksideWpsTargets.mockResolvedValue(wpsTargets(true))
    const nativeOpen = vi.spyOn(window, 'open').mockImplementation(() => null)
    const wrapper = await mountView()
    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()

    const dialog = wrapper.getComponent(TracksideApWpsConfigDialog)
    const vm = dialog.vm as unknown as {
      openDocument: (target: WpsTracksideTarget) => Promise<void>
    }
    const targets = wpsTargets(true)
    await vm.openDocument(targets[0])

    expect(platformMocks.openExternalUrl).toHaveBeenCalledWith(targets[0].document_open_url)
    expect(nativeOpen).not.toHaveBeenCalled()
    nativeOpen.mockRestore()
    wrapper.unmount()
  })

  it('copies WPS deployment scripts through the controlled platform clipboard', async () => {
    platformMocks.hostType = 'electron'
    api.listTracksideWpsTargets.mockResolvedValue(wpsTargets(true))
    const wrapper = await mountView()
    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()

    const dialog = wrapper.getComponent(TracksideApWpsConfigDialog)
    const vm = dialog.vm as unknown as {
      copyAirScript: (
        target: WpsTracksideTarget,
        kind: 'probe' | 'sync',
      ) => Promise<void>
    }
    const [target] = wpsTargets(true)
    await vm.copyAirScript(target, 'probe')
    await vm.copyAirScript(target, 'sync')

    expect(platformMocks.writeClipboardText).toHaveBeenNthCalledWith(
      1,
      expect.stringContaining('trackside-ap-standard-2.8.4'),
    )
    expect(platformMocks.writeClipboardText).toHaveBeenNthCalledWith(
      2,
      expect.stringContaining('trackside-ap-standard-2.8.4'),
    )
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('enables cloud document sync only after runtime and binding gates pass', async () => {
    const targets = wpsTargets(true)
    targets[0].runtime_capability = 'VERIFIED'
    targets[0].binding_status = 'UNBOUND'
    api.listTracksideWpsTargets.mockResolvedValue(targets)
    const wrapper = await mountView()
    await flushPromises()

    expect(button(wrapper, '同步云文档').attributes('disabled')).toBeUndefined()
    expect(wrapper.text()).not.toContain('同步全部目标')
    wrapper.unmount()
  })

  it('opens the page-level WPS cloud document', async () => {
    platformMocks.hostType = 'electron'
    api.listTracksideWpsTargets.mockResolvedValue(wpsTargets(true))
    const wrapper = await mountView()

    await button(wrapper, '打开云文档').trigger('click')
    await flushPromises()

    expect(platformMocks.openExternalUrl).toHaveBeenCalledWith(wpsTargets(true)[0].document_open_url)
    wrapper.unmount()
  })

  it('shows a failure when the desktop external link capability rejects the WPS document', async () => {
    platformMocks.hostType = 'electron'
    platformMocks.openExternalUrl.mockResolvedValue({ success: false, error: '系统浏览器不可用' })
    api.listTracksideWpsTargets.mockResolvedValue(wpsTargets(true))
    const wrapper = await mountView()
    await button(wrapper, '配置云文档').trigger('click')
    await flushPromises()

    const dialog = wrapper.getComponent(TracksideApWpsConfigDialog)
    const vm = dialog.vm as unknown as { openDocument: (target: WpsTracksideTarget) => Promise<void> }
    await vm.openDocument(wpsTargets(true)[0])

    expect(wrapper.text()).toContain('系统浏览器不可用')
    wrapper.unmount()
  })

  it('shows the shared AP online overview and station detail rows', async () => {
    const wrapper = await mountView()

    expect(api.getTracksideApOnlineStatus).toHaveBeenCalledOnce()
    const overview = wrapper.get('[data-testid="trackside-online-overview"]')
    for (const expected of ['AC 资源992', '在线978', '98.6%', '已上线AP光衰问题数3', '已关联上线 932', '未关联在线 46', '离线14', '状态未知 0']) {
      expect(overview.text()).toContain(expected)
    }
    expect(overview.get('.online-overview-optical-problem').findAll('small').map((item) => item.text())).toEqual(['已上线AP', '光衰问题数'])
    expect(onlineStatus().items.reduce((total, row) => total + (row.optical_problem_count ?? 0), 0)).toBe(onlineStatus().optical_problem_count)

    await button(wrapper, '站点明细').trigger('click')
    await flushPromises()
    const dialog = wrapper.get('.el-dialog.online-status-dialog')
    expect(dialog.attributes('data-draggable')).toBe('true')
    expect(dialog.attributes('data-width')).toBe('min(1100px, 94vw)')
    expect(dialog.attributes('data-align-center')).toBe('true')
    expect(dialog.find('.online-status-dialog-body').exists()).toBe(true)
    const summary = wrapper.get('[data-testid="trackside-online-status-summary"]')
    for (const expected of ['总计', '规划 AP992', '实际在线978', '离线14', '上线率98.6%', '已上线AP光衰问题数3', '站点11']) {
      expect(summary.text()).toContain(expected)
    }
    expect(summary.get('.online-status-summary-optical-problem').findAll('small').map((item) => item.text())).toEqual(['已上线AP', '光衰问题数'])
    expect(summary.text()).not.toContain('再上线')
    const detailTable = wrapper.findAllComponents(NcDataTableStub).find(
      (table) => table.props('tableId') === 'trackside-ap-business-online-status',
    )
    expect(detailTable?.props('data')).toEqual(onlineStatus().items)
    expect(detailTable?.props('height')).toBe('100%')
    expect(detailTable?.props('showSummary')).toBe(true)
    expect(wrapper.find('[data-table-id="trackside-ap-business-online-status"] [data-testid="nc-data-table-summary"]').exists()).toBe(true)
    const detailColumns = detailTable?.props('columns') as Array<{ key: string; label?: string }>
    expect(detailColumns).toEqual(expect.arrayContaining([
      expect.objectContaining({ key: 'station_name' }),
      expect.objectContaining({ key: 'planned_ap_count' }),
      expect.objectContaining({ key: 'actual_online_count' }),
      expect.objectContaining({ key: 'offline_count' }),
      expect.objectContaining({ key: 'online_rate' }),
      expect.objectContaining({ key: 'optical_problem_count' }),
      expect.objectContaining({ key: 'status' }),
      expect.objectContaining({ key: 'warning' }),
    ]))
    const opticalColumn = detailColumns.find((column) => column.key === 'optical_problem_count')
    expect(opticalColumn?.label).toBe('已上线AP\n光衰问题数')
    const opticalHeader = wrapper.get('[data-testid="trackside-optical-problem-header"]')
    expect(opticalHeader.findAll('span').map((item) => item.text())).toEqual(['已上线AP', '光衰问题数'])
    expect(opticalHeader.text()).toBe('已上线AP光衰问题数')
    expect(summary.text()).toContain('光衰问题数3')
    wrapper.unmount()
  })

  it('uses API global totals for the fixed station detail footer', async () => {
    api.getTracksideApOnlineStatus.mockResolvedValue({
      ...onlineStatus(),
      planned_ap_count: 945,
      actual_online_count: 932,
      offline_count: 13,
      online_rate: 98.6,
    })
    const wrapper = await mountView()

    await button(wrapper, '站点明细').trigger('click')
    await flushPromises()
    const detailTable = wrapper.findAllComponents(NcDataTableStub).find(
      (table) => table.props('tableId') === 'trackside-ap-business-online-status',
    )
    const summaryMethod = detailTable?.props('summaryMethod') as (input: {
      columns: Array<{ property: string }>
      data: unknown[]
    }) => Array<string | { props?: { type?: string }; children?: string }>
    const footer = summaryMethod({
      columns: onlineStatusColumnsForTest(),
      data: onlineStatus().items,
    })

    expect(footer.slice(0, 5)).toEqual(['合计', '945', '932', '13', '98.6%'])
    expect(footer[5]).toBe('3')
    expect(footer[6]).toMatchObject({ props: { type: 'warning' }, children: '存在告警' })
    expect(summaryMethod({
      columns: onlineStatusColumnsForTest().filter((column) => column.property !== 'warning'),
      data: onlineStatus().items,
    })).toHaveLength(7)
    wrapper.unmount()
  })

  it('marks the station detail footer as normal when the global offline count is zero', async () => {
    api.getTracksideApOnlineStatus.mockResolvedValue({
      ...onlineStatus(),
      actual_online_count: 992,
      offline_count: 0,
      online_rate: 100,
      optical_problem_count: 0,
    })
    const wrapper = await mountView()

    await button(wrapper, '站点明细').trigger('click')
    await flushPromises()
    const detailTable = wrapper.findAllComponents(NcDataTableStub).find(
      (table) => table.props('tableId') === 'trackside-ap-business-online-status',
    )
    const summaryMethod = detailTable?.props('summaryMethod') as (input: {
      columns: Array<{ property: string }>
      data: unknown[]
    }) => Array<string | { props?: { type?: string }; children?: string }>
    const footer = summaryMethod({ columns: onlineStatusColumnsForTest(), data: onlineStatus().items })

    expect(footer[6]).toMatchObject({ props: { type: 'success' }, children: '正常' })
    expect(wrapper.get('[data-testid="trackside-online-overview"]').text()).toContain('已上线AP光衰问题数0')
    wrapper.unmount()
  })

  it('marks a station with optical problems even when it has no offline AP', async () => {
    const status = onlineStatus()
    api.getTracksideApOnlineStatus.mockResolvedValue({
      ...status,
      offline_count: 0,
      optical_problem_count: 2,
      items: [{
        ...status.items[0],
        offline_count: 0,
        optical_problem_count: 2,
        warning: '',
        count_anomaly: false,
      }],
    })
    const wrapper = await mountView()

    await button(wrapper, '站点明细').trigger('click')
    await flushPromises()
    const detailTable = wrapper.findAllComponents(NcDataTableStub).find(
      (table) => table.props('tableId') === 'trackside-ap-business-online-status',
    )
    const statusColumn = (detailTable?.props('columns') as Array<{
      key: string
      displayValue?: (row: typeof status.items[number]) => string
    }>).find((column) => column.key === 'status')

    expect(statusColumn?.displayValue?.(status.items[0])).toBe('存在光衰问题')
    wrapper.unmount()
  })

  it('uses station detail count only when the online status omits scope_station_count', async () => {
    api.getTracksideApOnlineStatus.mockResolvedValue({ ...onlineStatus(), scope_station_count: undefined })
    const wrapper = await mountView()

    await button(wrapper, '站点明细').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="trackside-online-status-summary"]').text()).toContain('站点2')
    expect(wrapper.get('[data-testid="trackside-online-status-summary"]').text()).toContain('规划 AP992')
    wrapper.unmount()
  })

  it('keeps the station detail dialog usable for empty and failed online status responses', async () => {
    api.getTracksideApOnlineStatus.mockResolvedValue({ ...onlineStatus(), items: [], scope_station_count: undefined })
    const emptyWrapper = await mountView()

    await button(emptyWrapper, '站点明细').trigger('click')
    await flushPromises()
    const emptyTable = emptyWrapper.findAllComponents(NcDataTableStub).find(
      (table) => table.props('tableId') === 'trackside-ap-business-online-status',
    )
    expect(emptyTable?.props('data')).toEqual([])
    expect(emptyWrapper.get('[data-testid="trackside-online-status-summary"]').text()).toContain('站点0')
    emptyWrapper.unmount()

    api.getTracksideApOnlineStatus.mockRejectedValue(new Error('online status unavailable'))
    const errorWrapper = await mountView()
    await button(errorWrapper, '站点明细').trigger('click')
    await flushPromises()

    expect(errorWrapper.get('.el-dialog .el-alert').text()).toContain('online status unavailable')
    const errorTable = errorWrapper.findAllComponents(NcDataTableStub).find(
      (table) => table.props('tableId') === 'trackside-ap-business-online-status',
    )
    expect(errorTable?.props('data')).toEqual([])
    errorWrapper.unmount()
  })

  it.each(['loaded', 'failed'] as const)('keeps unplanned online counts distinct with %s FIT-AP data', async (source) => {
    api.listTracksideApBusiness.mockResolvedValue({
      ...page(),
      source_statuses: { fit_ap_resources: source },
    })
    api.getTracksideApOnlineStatus.mockResolvedValue({
      ...onlineStatus(),
      items: [{ ...onlineStatus().items[0]!, actual_online_count: 7, planning_missing: true }],
      planned_ap_count: 0,
      actual_online_count: 7,
      fit_ap_online_total_count: 11,
      offline_count: 0,
      online_rate: null,
      planning_missing: true,
      status: 'anomaly',
    })
    const wrapper = await mountView()

    const warning = wrapper.get('[data-testid="trackside-online-planning-missing"]').text()
    expect(warning).toContain('正式 AP 规划缺失')
    expect(warning).not.toContain('规划/上线数量暂不可用')
    expect(wrapper.get('[data-metric="planned-ap"]').text()).toContain('待补充')
    expect(wrapper.get('[data-metric="offline-ap"]').text()).toContain('待补充')
    expect(wrapper.get('.kpi-online strong').text()).toBe(source === 'failed' ? '加载失败' : '11')

    await button(wrapper, '站点明细').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="trackside-online-dialog-planning-missing"]').text()).toContain('正式 AP 规划缺失')
    const summary = wrapper.get('[data-testid="trackside-online-status-summary"]').text()
    expect(summary).toContain('规划 AP待补充')
    expect(summary).toContain(source === 'failed' ? '实际在线加载失败' : '实际在线7')
    const table = wrapper.findAllComponents(NcDataTableStub).find(
      (candidate) => candidate.props('tableId') === 'trackside-ap-business-online-status',
    )
    expect(table?.props('data')).toHaveLength(1)
    const summarize = table?.props('summaryMethod') as (input: {
      columns: Array<{ property: string }>
    }) => string[]
    expect(summarize({ columns: onlineStatusColumnsForTest() }).slice(0, 5)).toEqual(
      ['合计', '待补充', source === 'failed' ? '加载失败' : '7', '待补充', '—'],
    )
    wrapper.unmount()
  })

  it('keeps the optical anomaly checkbox on row queries but excludes it from exports', async () => {
    platformMocks.hostType = 'electron'
    const wrapper = await mountView()
    api.listTracksideApBusiness.mockClear()

    await wrapper.get('input[type="checkbox"]').setValue(true)
    await button(wrapper, '查询').trigger('click')
    await flushPromises()
    expect(api.listTracksideApBusiness).toHaveBeenLastCalledWith({
      expected_site: 'demo',
      station: '',
      query: '',
      optical_anomaly_only: true,
      page: 1,
      page_size: 50,
    }, expect.any(AbortSignal))

    await button(wrapper, '导出表格').trigger('click')
    await flushPromises()
    const exportRequest = api.startTracksideApBusinessExport.mock.calls[0][0]
    expect(exportRequest).toMatchObject({ station: '', query: '', selected_row_ids: [] })
    expect(exportRequest).not.toHaveProperty('optical_anomaly_only')
    wrapper.unmount()
  })

  it('keeps filters, successful rows and scroll offsets across KeepAlive navigation', async () => {
    const host = await mountCachedView()
    expect(api.listTracksideApBusiness).toHaveBeenCalledTimes(1)
    let view = host.getComponent(TracksideApBusinessView)
    const vm = view.vm as unknown as {
      filters: { query: string; station: string; optical_anomaly_only: boolean; page: number; page_size: number }
      excludedVisible: boolean
      unmatchedVisible: boolean
      currentTaskId: string
    }
    vm.filters.query = '0011-2233-4455'
    vm.filters.station = '站点A'
    vm.filters.optical_anomaly_only = true
    vm.filters.page = 2
    vm.filters.page_size = 100
    vm.excludedVisible = true
    vm.unmatchedVisible = true
    vm.currentTaskId = 'task-observed'
    const scroll = view.get('.nc-data-table__scroll').element as HTMLElement
    scroll.scrollTop = 240
    scroll.scrollLeft = 360

    ;(host.vm as unknown as { active: boolean }).active = false
    await host.vm.$nextTick()
    scroll.scrollTop = 0
    scroll.scrollLeft = 0
    ;(host.vm as unknown as { active: boolean }).active = true
    await flushPromises()
    view = host.getComponent(TracksideApBusinessView)
    const restored = view.vm as unknown as typeof vm

    expect(restored.filters).toMatchObject({
      query: '0011-2233-4455',
      station: '站点A',
      optical_anomaly_only: true,
      page: 2,
      page_size: 100,
    })
    expect(restored.excludedVisible).toBe(true)
    expect(restored.unmatchedVisible).toBe(true)
    expect(restored.currentTaskId).toBe('task-observed')
    expect(view.getComponent(NcDataTableStub).props('data')).toEqual(rows)
    expect(scroll.scrollTop).toBe(240)
    expect(scroll.scrollLeft).toBe(360)
    expect(api.listTracksideApBusiness).toHaveBeenCalledTimes(1)
    host.unmount()
  })

  it('keeps old rows visible while a stale background refresh fails', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-08-05T10:00:00+08:00'))
    const host = await mountCachedView()
    const view = host.getComponent(TracksideApBusinessView)
    api.listTracksideApBusiness.mockClear()
    api.listTracksideApBusiness.mockRejectedValueOnce(new Error('刷新失败'))

    ;(host.vm as unknown as { active: boolean }).active = false
    await host.vm.$nextTick()
    vi.advanceTimersByTime(5 * 60 * 1000 + 1)
    ;(host.vm as unknown as { active: boolean }).active = true
    await flushPromises()

    expect(api.listTracksideApBusiness).toHaveBeenCalledTimes(1)
    expect(view.getComponent(NcDataTableStub).props('data')).toEqual(rows)
    expect(view.text()).toContain('部分数据不可用，已保留最后成功数据。')
    host.unmount()
  })

  it('refreshes the business page and online overview from the manual refresh button', async () => {
    const wrapper = await mountView()
    const nextStatus = {
      ...onlineStatus(),
      actual_online_count: 104,
      offline_count: 1,
      online_rate: 99,
      fit_ap_online_total_count: 104,
      fit_ap_offline_total_count: 1,
      optical_problem_count: 3,
    }
    api.listTracksideApBusiness.mockClear()
    api.getTracksideApOnlineStatus.mockClear()
    api.listTracksideApBusiness.mockResolvedValue(page(rows))
    api.getTracksideApOnlineStatus.mockResolvedValue(nextStatus)

    await button(wrapper, '刷新').trigger('click')
    await flushPromises()

    expect(api.listTracksideApBusiness).toHaveBeenCalledOnce()
    expect(api.getTracksideApOnlineStatus).toHaveBeenCalledOnce()
    const overview = wrapper.get('[data-testid="trackside-online-overview"]')
    expect(overview.text()).toContain('在线104')
    expect(overview.text()).toContain('离线1')
    expect(overview.text()).toContain('已上线AP光衰问题数3')
    wrapper.unmount()
  })

  it('refreshes once after a related task completes while the page is inactive', async () => {
    const host = await mountCachedView()
    api.listTracksideApBusiness.mockClear()
    api.getTracksideApOnlineStatus.mockClear()
    api.listTracksideApBusiness.mockResolvedValue(page(rows))
    api.getTracksideApOnlineStatus.mockResolvedValue({
      ...onlineStatus(),
      actual_online_count: 104,
      offline_count: 1,
      online_rate: 99,
      fit_ap_online_total_count: 104,
      fit_ap_offline_total_count: 1,
      optical_problem_count: 3,
    })

    ;(host.vm as unknown as { active: boolean }).active = false
    await host.vm.$nextTick()
    taskApi.listTasks.mockResolvedValueOnce([
      globalTask('lldp-refresh', 'COMPLETED', 'device_detail_collect'),
    ])
    await useTaskStore().refresh()
    await flushPromises()
    expect(api.listTracksideApBusiness).not.toHaveBeenCalled()

    ;(host.vm as unknown as { active: boolean }).active = true
    await flushPromises()
    expect(api.listTracksideApBusiness).toHaveBeenCalledTimes(1)
    expect(api.getTracksideApOnlineStatus).toHaveBeenCalledTimes(1)
    expect(host.getComponent(TracksideApBusinessView).text()).toContain('在线104')
    expect(host.getComponent(TracksideApBusinessView).text()).toContain('已上线AP光衰问题数3')

    ;(host.vm as unknown as { active: boolean }).active = false
    await host.vm.$nextTick()
    ;(host.vm as unknown as { active: boolean }).active = true
    await flushPromises()
    expect(api.listTracksideApBusiness).toHaveBeenCalledTimes(1)
    expect(api.getTracksideApOnlineStatus).toHaveBeenCalledTimes(1)
    host.unmount()
  })

  it('refreshes the online overview after a failed terminal projection task', async () => {
    const wrapper = await mountView()
    api.listTracksideApBusiness.mockClear()
    api.getTracksideApOnlineStatus.mockClear()
    api.listTracksideApBusiness.mockResolvedValue(page(rows))
    api.getTracksideApOnlineStatus.mockResolvedValue({
      ...onlineStatus(),
      actual_online_count: 103,
      offline_count: 2,
      online_rate: 98.1,
      fit_ap_online_total_count: 103,
      fit_ap_offline_total_count: 2,
      optical_problem_count: 4,
    })
    taskApi.listTasks.mockResolvedValueOnce([
      globalTask('failed-optical-refresh', 'FAILED', 'ac_fit_ap_optical_refresh'),
    ])

    await useTaskStore().refresh()
    await flushPromises()

    expect(api.listTracksideApBusiness).toHaveBeenCalledOnce()
    expect(api.getTracksideApOnlineStatus).toHaveBeenCalledOnce()
    const overview = wrapper.get('[data-testid="trackside-online-overview"]')
    expect(overview.text()).toContain('在线103')
    expect(overview.text()).toContain('离线2')
    expect(overview.text()).toContain('已上线AP光衰问题数4')
    wrapper.unmount()
  })

  it('discards the current site page and ignores a request that finishes after site switch', async () => {
    let resolveRows!: (value: TracksideApBusinessPage) => void
    api.listTracksideApBusiness.mockReset()
    api.listTracksideApBusiness.mockReturnValueOnce(new Promise((resolve) => { resolveRows = resolve }))
    const wrapper = mount(TracksideApBusinessView, {
      global: {
        directives: { loading: () => undefined },
        stubs: { ...ElementStubs, NcDataTable: NcDataTableStub },
      },
    })
    await wrapper.vm.$nextTick()
    const vm = wrapper.vm as unknown as { filters: { station: string; page: number } }
    vm.filters.station = '旧站点'
    vm.filters.page = 3

    window.dispatchEvent(new CustomEvent('netconsole:before-site-switch', { detail: { targetSiteId: 'new-site' } }))
    resolveRows(page())
    await flushPromises()

    expect(vm.filters.station).toBe('')
    expect(vm.filters.page).toBe(1)
    expect(wrapper.getComponent(NcDataTableStub).props('data')).toEqual([])
    wrapper.unmount()
  })

  it('cancels real projection reads across A→B→A and reloads the committed site on rollback', async () => {
    let site = 'demo'
    let label = 'Alpha first'
    let planned = 11
    const visitPage = (siteId: string, name: string) => ({
      ...snapshotPage(), site_id: siteId,
      items: [{ ...rows[0], row_id: 'same-device-port', device_name: name }],
    })
    const online = (count: number) => ({
      items: [], planned_ap_count: count, actual_online_count: count,
      offline_count: 0, unassigned_count: 0, unassigned_items: [], warning: '',
      online_rate: 100, updated_at: '', fit_ap_online_total_count: count,
    })
    siteApi.getActiveSite.mockImplementation(async () => ({ site_id: site }))
    api.listTracksideApBusiness.mockImplementation(async ({ expected_site }) => {
      expect(expected_site).toBe(site)
      return visitPage(site, label)
    })
    api.getTracksideApOnlineStatus.mockImplementation(async (_project, expectedSite) => {
      expect(expectedSite).toBe(site)
      return online(planned)
    })
    const wrapper = await mountView()
    const row = () => wrapper.getComponent(NcDataTableStub).props('data')?.[0] as TracksideApBusinessRow | undefined
    const vm = wrapper.vm as unknown as {
      selectedRows: TracksideApBusinessRow[]
      currentTaskId: string
    }
    const hold = () => {
      let resolveRows!: (value: TracksideApBusinessPage) => void
      let resolveStatus!: (value: ReturnType<typeof online>) => void
      let rowsSignal!: AbortSignal
      let statusSignal!: AbortSignal
      api.listTracksideApBusiness.mockImplementationOnce((_params, signal) => {
        rowsSignal = signal
        return new Promise((resolve) => { resolveRows = resolve })
      })
      api.getTracksideApOnlineStatus.mockImplementationOnce((_project, _site, signal) => {
        statusSignal = signal
        return new Promise((resolve) => { resolveStatus = resolve })
      })
      return {
        signals: () => [rowsSignal, statusSignal],
        resolve: (siteId: string, name: string, count: number) => {
          resolveRows(visitPage(siteId, name))
          resolveStatus(online(count))
        },
      }
    }
    const switchTo = async (target: string, nextLabel: string, count: number, fail = false) => (
      coordinateSiteSwitch({ siteId: target, displayName: target }, {
        isBlocked: () => false,
        confirm: async () => true,
        prepareWorkspace: async (id) => {
          expect(await notifyBeforeSiteSwitch(id)).toBe(true)
          return { before: site }
        },
        preflight: async () => undefined,
        activate: async () => {
          if (fail) throw Error('simulated activation refusal')
          site = target
          label = nextLabel
          planned = count
          return { site_id: site, revision: nameFor(target, nextLabel), restart_required: false }
        },
        restoreWorkspace: async () => undefined,
        restart: async () => { throw Error('no restart needed') },
      })
    )
    const nameFor = (siteId: string, name: string) => `${siteId}-${name}`

    try {
      expect(row()?.device_name).toBe('Alpha first')
      vm.selectedRows = [row()!]
      vm.currentTaskId = 'alpha-task'
      let finishOldUpdate!: (value: TracksideApTask) => void
      api.startTracksideApUpdate.mockImplementationOnce(
        () => new Promise((resolve) => { finishOldUpdate = resolve }),
      )
      await button(wrapper, '更新全部光衰').trigger('click')
      await flushPromises()
      expect(api.startTracksideApUpdate).toHaveBeenCalledOnce()
      const first = hold()
      await button(wrapper, '刷新').trigger('click')
      await flushPromises()
      expect(first.signals().map((signal) => signal.aborted)).toEqual([false, false])

      await expect(switchTo('site-b', 'Bravo current', 23)).resolves.toBe('completed')
      await flushPromises()
      expect(first.signals().every((signal) => signal.aborted)).toBe(true)
      expect(row()?.device_name).toBe('Bravo current')
      expect(row()?.row_id).toBe('same-device-port')
      expect(vm.selectedRows).toEqual([])
      expect(vm.currentTaskId).not.toBe('alpha-task')
      finishOldUpdate(task('alpha-late-task', 'RUNNING'))
      await flushPromises()
      expect(vm.currentTaskId).not.toBe('alpha-late-task')

      const previousB = hold()
      await button(wrapper, '刷新').trigger('click')
      await flushPromises()
      await expect(switchTo('demo', 'Alpha returned', 37)).resolves.toBe('completed')
      await flushPromises()
      expect(previousB.signals().every((signal) => signal.aborted)).toBe(true)
      expect(row()?.device_name).toBe('Alpha returned')
      first.resolve('demo', 'Alpha obsolete same ID', 101)
      previousB.resolve('site-b', 'Bravo obsolete', 102)
      await flushPromises()
      expect(row()?.device_name).toBe('Alpha returned')
      expect(wrapper.get('[data-testid="trackside-online-overview"]').text()).toContain('在线37')

      await expect(switchTo('site-b', 'Never committed', 99, true)).rejects.toThrow('activation refusal')
      await flushPromises()
      expect(row()?.device_name).toBe('Alpha returned')
      expect(api.listTracksideApBusiness.mock.lastCall?.[0].expected_site).toBe('demo')

      // The HTTP pin also protects a renderer that missed a cross-window event.
      api.listTracksideApBusiness.mockRejectedValueOnce(
        new ApiRequestError('changed', 409, 'TRACKSIDE_AP_SITE_CHANGED'),
      )
      await button(wrapper, '刷新').trigger('click')
      await flushPromises()
      expect(row()).toBeUndefined()
      expect(wrapper.text()).toContain('当前局点已切换，请重新刷新轨旁 AP。')
      await button(wrapper, '刷新').trigger('click')
      await flushPromises()
      expect(row()?.device_name).toBe('Alpha returned')

      const unmounted = hold()
      await button(wrapper, '刷新').trigger('click')
      await flushPromises()
      wrapper.unmount()
      expect(unmounted.signals().every((signal) => signal.aborted)).toBe(true)
      unmounted.resolve('demo', 'Ignored after unmount', 123)
    } finally {
      if (wrapper.exists()) wrapper.unmount()
      clearSiteContext()
    }
  })

  it('shows the shared terminal label only on target columns and uses exact switch or FIT-AP targets', async () => {
    platformMocks.hostType = 'electron'
    setRendererFeaturesForTest({
      ...fullPackagedFeatureSnapshot,
      'module.console': { visible: true, enabled: true },
    })
    consoleMocks.openDeviceConsoleTab.mockResolvedValue({ id: 'console-tab' })
    terminalMocks.preflightDeviceTerminalTargets
      .mockResolvedValueOnce({ terminalType: 'securecrt', launchableDevices: ['switch-device-1'], skippedDevices: [] })
    const wrapper = await mountView()
    const items = wrapper.getComponent(NcDataTableStub).props('contextMenuItems') as Array<{
      key: string
      label: string
      visible: (context: { row: TracksideApBusinessRow; columnKey: string }) => boolean
      disabled: (context: { row: TracksideApBusinessRow; columnKey: string }) => boolean
      disabledReason: (context: { row: TracksideApBusinessRow; columnKey: string }) => string
      action: (context: { row: TracksideApBusinessRow; columnKey: string; cellValue?: unknown }) => Promise<void>
    }>
    const switchAction = items.find((item) => item.key === 'switch-external-terminal')!
    const switchInternalConsoleAction = items.find((item) => item.key === 'switch-internal-console')!
    const apInternalConsoleAction = items.find((item) => item.key === 'ap-internal-console')!
    const apAction = items.find((item) => item.key === 'ap-external-terminal')!
    const copyCell = items.find((item) => item.key === 'copy-cell')!
    const copyRow = items.find((item) => item.key === 'copy-row')!
    const context = (row: TracksideApBusinessRow, columnKey: string) => ({ row, columnKey })

    expect(switchAction.visible(context(rows[0], 'device_name'))).toBe(true)
    expect(switchAction.visible(context(rows[0], 'interface_name'))).toBe(true)
    expect(switchAction.visible(context(rows[0], 'ap_mac'))).toBe(false)
    expect(apAction.visible(context(rows[0], 'ap_mac'))).toBe(true)
    expect(apAction.visible(context(rows[0], 'ap_name'))).toBe(true)
    expect(apAction.visible(context(rows[0], 'interface_name'))).toBe(false)
    expect(switchAction.label).toBe('打开外部终端')
    expect(switchInternalConsoleAction.label).toBe('打开内部控制台')
    expect(switchInternalConsoleAction.visible(context(rows[0], 'interface_name'))).toBe(true)
    expect(switchInternalConsoleAction.visible(context(rows[0], 'ap_mac'))).toBe(false)
    expect(switchInternalConsoleAction.disabled(context(rows[0], 'device_name'))).toBe(false)
    expect(switchInternalConsoleAction.disabled(context(rows[1], 'device_name'))).toBe(true)
    expect(switchInternalConsoleAction.disabledReason(context(rows[1], 'device_name'))).toBe('缺少有效的交换机管理地址')
    expect(apInternalConsoleAction.visible(context(rows[0], 'ap_mac'))).toBe(true)
    expect(apInternalConsoleAction.visible(context(rows[0], 'device_name'))).toBe(false)
    expect(apAction.label).toBe('打开外部终端')
    expect(switchAction.disabled(context(rows[1], 'device_name'))).toBe(true)
    expect(switchAction.disabledReason(context(rows[1], 'device_name'))).toBe('缺少管理地址')
    expect(apAction.disabledReason(context(rows[1], 'ap_mac'))).toBe('未关联到 FIT-AP 资源')

    await switchAction.action(context(rows[0], 'device_name'))
    await switchInternalConsoleAction.action(context(rows[0], 'interface_name'))
    await apInternalConsoleAction.action(context(rows[0], 'ap_mac'))
    await apAction.action(context(rows[0], 'ap_mac'))
    await apAction.action(context(rows[0], 'ap_name'))
    await copyCell.action({ ...context(rows[0], 'ap_mac'), cellValue: rows[0].ap_mac })
    await copyRow.action(context(rows[0], 'ap_name'))

    expect(terminalMocks.preflightDeviceTerminalTargets).toHaveBeenCalledWith(['switch-device-1'])
    expect(consoleMocks.openDeviceConsoleTab).toHaveBeenNthCalledWith(1, {
      deviceUuid: 'switch-device-1',
      deviceName: 'SW-A',
      primaryAddress: '192.0.2.10',
    })
    expect(consoleMocks.openDeviceConsoleTab).toHaveBeenNthCalledWith(2, {
      deviceUuid: 'terminal-fit-ap-ap-1',
      deviceName: 'AP-A',
      primaryAddress: '10.82.41.25',
      temporaryFitAp: { acDeviceUuid: 'ac-1', apUuid: 'ap-1' },
    })
    expect(terminalMocks.preflightDeviceTerminalTargets).not.toHaveBeenCalledWith(['ap-1'])
    expect(terminalMocks.preflightDeviceTerminalTargets).not.toHaveBeenCalledWith(['bc5a-3457-8cc0'])
    expect(terminalMocks.launchDeviceTerminalTargets).toHaveBeenCalledTimes(1)
    expect(terminalMocks.requestFitApTerminal).toHaveBeenNthCalledWith(1, { acId: 'ac-1', apId: 'ap-1' })
    expect(terminalMocks.requestFitApTerminal).toHaveBeenNthCalledWith(2, { acId: 'ac-1', apId: 'ap-1' })
    expect(platformMocks.writeClipboardText).toHaveBeenCalledWith('bc5a-3457-8cc0')
    expect(platformMocks.writeClipboardText).toHaveBeenCalledWith(expect.stringContaining('SW-A\tXGE1/0/1'))
    wrapper.unmount()
  })

  it('shows unavailable source status without hiding successful business rows', async () => {
    api.listTracksideApBusiness.mockResolvedValueOnce({
      ...page(),
      partial_data: true,
      source_statuses: {
        switch_devices: 'loaded',
        interfaces: 'loaded',
        switch_optical: 'loaded',
        lldp: 'loaded',
        fit_ap_resources: 'failed',
        fit_ap_optical: 'loaded',
      },
      unavailable_sources: [{
        source: 'fit_ap_resources',
        label: 'FIT-AP 资源',
        code: 'FIT_AP_RESOURCES_UNAVAILABLE',
        message: 'FIT-AP 资源暂时不可用。',
      }],
    })
    const wrapper = await mountView()

    expect(wrapper.text()).toContain('部分数据不可用，已展示成功构建的交换机/AP 端口行。')
    expect(wrapper.text()).toContain('FIT-AP 资源：FIT_AP_RESOURCES_UNAVAILABLE')
    expect(wrapper.getComponent(NcDataTableStub).props('data')).toHaveLength(2)
    const overview = wrapper.find('[data-testid="trackside-online-overview"]').text()
    expect(overview).toContain('AC 资源加载失败')
    expect(overview).not.toContain('端口识别1 / 2')
    wrapper.unmount()
  })

  it('retains the last successful table when a refresh request fails', async () => {
    const wrapper = await mountView()
    api.listTracksideApBusiness.mockRejectedValueOnce(new Error('connection reset'))

    await button(wrapper, '刷新').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('部分数据不可用，已保留最后成功数据。')
    expect(wrapper.getComponent(NcDataTableStub).props('data')).toHaveLength(2)
    expect(wrapper.text()).not.toContain('Backend 连接中断，请重试。')
    wrapper.unmount()
  })

  it('does not render unloaded statistics as zero', async () => {
    let resolvePage: ((value: TracksideApBusinessPage) => void) | undefined
    api.listTracksideApBusiness.mockImplementationOnce(() => new Promise((resolve) => {
      resolvePage = resolve
    }))
    const wrapper = mount(TracksideApBusinessView, {
      global: {
        directives: { loading: () => undefined },
        stubs: { ...ElementStubs, NcDataTable: NcDataTableStub },
      },
    })

    expect(wrapper.findAll('[data-testid="trackside-core-summary"] strong').map((item) => item.text())).toEqual([
      '—',
      '—',
      '—',
      '—',
      '—',
      '—',
      '—',
      '—',
    ])
    resolvePage?.(page())
    await flushPromises()
    wrapper.unmount()
  })

  it('localizes empty reasons and exposes unmatched online counts', async () => {
    api.listTracksideApBusiness.mockResolvedValueOnce({
      ...page([], 1, []),
      device_count: 15,
      candidate_interface_count: 756,
      fit_ap_resource_count: 188,
      fit_ap_matched_count: 0,
      fit_ap_unmatched_online_count: 188,
      empty_reason: 'trackside.empty.no_fit_ap_resource',
      unmatched_online_items: [{
        source: 'fit_ap_online',
        item_id: 'ap-unmatched',
        ap_name: 'AP-UNMATCHED',
        mac: '0011-2233-4455',
        ac_status: 'R',
        runtime_station_text: '站点A',
        reason: '在线 AP 尚未匹配轨旁 AP 基础资料；基础资料仅作补充，不影响业务生成。',
        suggested_action: '补充基础资料',
      }],
    })
    const wrapper = await mountView()

    expect(wrapper.getComponent(NcDataTableStub).props('emptyText')).toBe(
      '已发现候选 AP 端口，部分端口尚未关联 AP 运行态资料。',
    )
    expect(wrapper.text()).not.toContain('trackside.empty.no_fit_ap_resource')
    expect(wrapper.text()).toContain('AC 资源992')
    expect(wrapper.text()).toContain('基础资料待补充 188')
    expect(wrapper.text()).toContain('数据范围说明')
    wrapper.unmount()
  })

  it('separates switch and planning failures and exposes structured diagnostics', async () => {
    api.listTracksideApBusiness.mockResolvedValueOnce({
      ...page(),
      fit_ap_unmatched_online_count: 5,
      fit_ap_switch_not_found_count: 2,
      fit_ap_switch_identity_ambiguous_count: 1,
      fit_ap_plan_not_found_count: 1,
      fit_ap_plan_station_invalid_count: 1,
      unmatched_online_items: [{
        source: 'fit_ap_online',
        item_id: 'ap-unmatched',
        ap_name: 'AP-UNMATCHED',
        mac: '0011-2233-4455',
        ac_status: 'R',
        runtime_station_text: '',
        association_status: 'switch_not_found',
        reason_code: 'SWITCH_NOT_FOUND',
        reason: '上联交换机未匹配设备管理记录',
        suggested_action: '核对交换机身份',
        lldp_exists: true,
        lldp_system_name: 'HZDT-SC',
        switch_candidate_count: 0,
        failure_stage: 'switch_identity',
      }],
    })
    const wrapper = await mountView()

    await button(wrapper, '展开全部').trigger('click')
    expect(wrapper.text()).toContain('交换机未匹配 2')
    expect(wrapper.text()).toContain('交换机身份冲突 1')
    expect(wrapper.text()).toContain('AP 规划缺失 1')
    expect(wrapper.text()).toContain('规划站点无效 1')
    expect(wrapper.text()).toContain('状态：最新')
    await button(wrapper, '交换机未匹配').trigger('click')
    await flushPromises()
    const tables = wrapper.findAllComponents(NcDataTableStub)
    const diagnosticColumns = tables
      .flatMap((table) => table.props('columns') as Array<{ key: string }>)
      .map((column) => column.key)
    expect(diagnosticColumns).toContain('reason_code')
    expect(diagnosticColumns).toContain('lldp_system_name')
    expect(diagnosticColumns).toContain('matched_switch_device_id')
    wrapper.unmount()
  })

  it('keeps station update enabled while disabling AP update without identity', async () => {
    const candidate: TracksideApBusinessRow = {
      ...rows[1],
      site: '站点C',
      device_name: 'SW-C',
      interface_name: 'XGE1/0/3',
      ap_uuid: '',
      ap_mac: '',
      ap_name: '',
    }
    api.listTracksideApBusiness.mockResolvedValueOnce(page([candidate]))
    const wrapper = await mountView()

    expect(buttons(wrapper, '更新站点')[0].attributes('disabled')).toBeUndefined()
    expect(buttons(wrapper, '更新 AP')[0].attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('keeps vendor and side-specific optical columns', async () => {
    const wrapper = await mountView()
    const columns = wrapper.getComponent(NcDataTableStub).props('columns') as Array<{
      key: string
      label: string
      displayValue?: (row: TracksideApBusinessRow) => unknown
    }>
    const byKey = new Map(columns.map((column) => [column.key, column]))
    const zteRow = {
      ...rows[0],
      switch_vendor: 'ZTE',
      lldp_match_status: 'SAMPLE_REQUIRED',
    }

    expect(byKey.get('switch_vendor')?.displayValue?.(zteRow)).toBe('中兴 ZTE')
    for (const removed of ['lldp_match_status', 'ap_business_threshold_dbm', 'ap_business_reason', 'calculation_status']) {
      expect(byKey.has(removed)).toBe(false)
    }
    expect(columns.map(column => column.label)).toContain('交换机侧光衰状态')
    wrapper.unmount()
  })

  it('renders canonical AP optical states without exposing raw warning levels', async () => {
    api.listTracksideApBusiness.mockResolvedValueOnce(page([{
      ...rows[0],
      ap_optical: { rx_power: '-8.00', status: 'abnormal', collected_at: '', freshness: 'fresh', collection_status: '', error: '' },
      switch_optical: { rx_power: '-12.73', status: 'normal', collected_at: '', freshness: 'fresh', collection_status: '', error: '' },
      ap_rx_power: '-8.00',
      ap_device_optical_status: 'warning',
      ap_business_optical_status: 'abnormal',
      ap_optical_status: 'abnormal',
      ap_business_reason: '后端业务状态为光衰大',
      optical_severity: 'abnormal',
    }]))

    const wrapper = await mountView()
    const table = wrapper.get('[data-table-id="trackside-ap-business"]')

    expect(table.text()).toContain('正常')
    expect(table.text()).toContain('光衰大')
    expect(table.text()).not.toContain('提示告警')
    wrapper.unmount()
  })

  it('renders switch-first paired optical columns and sample evidence', async () => {
    api.listTracksideApBusiness.mockResolvedValueOnce(page([{
      ...rows[0],
      switch_optical: { rx_power: '-19.10', status: 'normal', collected_at: '2026-12-09T01:02:03Z', freshness: 'fresh', collection_status: '', error: '' },
      ap_optical: { rx_power: '-20.00', status: 'critical', collected_at: '2026-12-09T00:02:03Z', freshness: 'stale', collection_status: '', error: '' },
    }]))
    const wrapper = await mountView()
    const table = wrapper.get('[data-table-id="trackside-ap-business"]')
    const columns = wrapper.getComponent(NcDataTableStub).props('columns') as Array<Record<string, unknown>>
    const index = columns.findIndex(column => column.key === 'switch_rx_power')
    expect(columns.slice(index, index + 4).map(column => column.key)).toEqual([
      'switch_rx_power', 'switch_optical_status', 'ap_rx_power', 'ap_optical_status',
    ])
    expect(table.text()).toContain('-19.10 dBm')
    expect(table.text()).toContain('-20.00 dBm')
    const switchTime = table.get('time[datetime="2026-12-09T01:02:03Z"]').text()
    const apTime = table.get('time[datetime="2026-12-09T00:02:03Z"]').text()
    expect(switchTime).toContain(':02:03')
    expect(apTime).toContain(':02:03')
    expect(switchTime).not.toBe(apTime)
    expect(table.text()).toContain('已过期')
    wrapper.unmount()
  })

  it('does not substitute an interface timestamp or switch time for missing AP DOM evidence', async () => {
    api.listTracksideApBusiness.mockResolvedValueOnce(page([{
      ...rows[0],
      switch_interface_updated_at: '2026-12-09T02:02:03Z',
      switch_optical: { rx_power: '-19.10', status: 'normal', collected_at: '2026-12-09T01:02:03Z', freshness: 'fresh', collection_status: '', error: '' },
      ap_optical: { rx_power: '', status: 'unknown', collected_at: '', freshness: 'unknown', collection_status: '', error: '' },
    }]))
    const wrapper = await mountView()
    const table = wrapper.get('[data-table-id="trackside-ap-business"]')
    const evidence = table.findAll('.optical-evidence')
    expect(evidence).toHaveLength(2)
    expect(evidence[0].get('time').attributes('datetime')).toBe('2026-12-09T01:02:03Z')
    expect(evidence[1].find('time').exists()).toBe(false)
    expect(evidence[1].text()).toContain('暂无有效采样')
    wrapper.unmount()
  })

  it('does not load or render the vendor adapter development area', async () => {
    const wrapper = await mountView()

    for (const removed of [
      '中兴 ZTE',
      'C89E-4 Release 已验证',
      'ZXR10 5960X-ES',
      '接口（可选）',
      '启动厂商采样',
      '查看 Profile',
      '下载原始输出 ZIP',
    ]) expect(wrapper.text()).not.toContain(removed)
    expect(wrapper.find('.adapter-section').exists()).toBe(false)
    expect(wrapper.text()).toContain('数据范围说明')
    wrapper.unmount()
  })

  it('renders ZTE unknown and unavailable DOM module states without calling them faults', async () => {
    api.listTracksideApBusiness.mockResolvedValueOnce(page([
      { ...rows[0], switch_optical: { rx_power: '', status: 'unverified', collected_at: '', freshness: 'unknown', collection_status: '', error: '' } },
      { ...rows[1], switch_optical: { rx_power: '', status: 'dom_unavailable', collected_at: '', freshness: 'unknown', collection_status: '', error: '' } },
    ]))

    const wrapper = await mountView()

    expect(wrapper.text()).toContain('状态未知/第三方模块')
    expect(wrapper.text()).toContain('不支持 DOM')
    expect(wrapper.text()).not.toContain('光模块故障')
    wrapper.unmount()
  })

  it('shows station options from the backend page and queries immediately when changed', async () => {
    api.listTracksideApBusiness.mockResolvedValueOnce(page(rows.slice(0, 1), 1, ['01-小洋江站', '02-云龙火车站']))
    const wrapper = await mountView()
    const stationSelect = wrapper.find('.station-select')
    expect(stationSelect.attributes('allow-create')).toBeUndefined()

    expect(wrapper.findAll('option').map((item) => item.text())).toEqual(expect.arrayContaining([
      '全部站点',
      '01-小洋江站',
      '02-云龙火车站',
    ]))

    api.listTracksideApBusiness.mockResolvedValue(page(rows, 1, ['01-小洋江站', '02-云龙火车站']))
    api.listTracksideApBusiness.mockClear()
    ;(wrapper.vm as unknown as { filters: { page: number } }).filters.page = 3
    await stationSelect.setValue(['02-云龙火车站'])
    await flushPromises()

    expect(api.listTracksideApBusiness).toHaveBeenLastCalledWith({
      expected_site: 'demo',
      station: '',
      stations: ['02-云龙火车站'],
      query: '',
      optical_anomaly_only: false,
      page: 1,
      page_size: 50,
    }, expect.any(AbortSignal))
    expect((wrapper.find('.station-select').element as HTMLSelectElement).selectedOptions[0]?.value).toBe('02-云龙火车站')

    api.listTracksideApBusiness.mockClear()
    ;(wrapper.vm as unknown as { handleMultiStationChange: (values: string[]) => void }).handleMultiStationChange([])
    await flushPromises()
    expect(api.listTracksideApBusiness).toHaveBeenLastCalledWith({
      expected_site: 'demo',
      station: '',
      query: '',
      optical_anomaly_only: false,
      page: 1,
      page_size: 50,
    }, expect.any(AbortSignal))
    wrapper.unmount()
  })

  it('renders page size options and reloads from the first page when changed', async () => {
    const wrapper = await mountView()
    const pagination = wrapper.get('.el-pagination-stub')

    expect(pagination.attributes('data-page-sizes')).toBe('[20,50,100,200]')
    api.listTracksideApBusiness.mockClear()
    ;(wrapper.vm as unknown as { filters: { page: number } }).filters.page = 4

    await wrapper.get('.pagination-size').setValue('100')
    await flushPromises()

    expect(api.listTracksideApBusiness).toHaveBeenLastCalledWith({
      expected_site: 'demo',
      station: '',
      query: '',
      optical_anomaly_only: false,
      page: 1,
      page_size: 100,
    }, expect.any(AbortSignal))
    wrapper.unmount()
  })

  it('clears a station that disappears after reload and retries from the full dataset', async () => {
    api.listTracksideApBusiness.mockResolvedValueOnce(page(rows, 1, ['01-小洋江站', '02-云龙火车站']))
    const wrapper = await mountView()
    const stationSelect = wrapper.find('.station-select')

    api.listTracksideApBusiness.mockResolvedValue(page(rows, 1, ['01-小洋江站', '02-云龙火车站']))
    await stationSelect.setValue(['02-云龙火车站'])
    await flushPromises()

    api.listTracksideApBusiness.mockClear()
    api.listTracksideApBusiness.mockResolvedValueOnce(page(rows.slice(0, 1), 1, ['01-小洋江站']))
    api.listTracksideApBusiness.mockResolvedValueOnce(page(rows, 1, ['01-小洋江站']))

    await button(wrapper, '刷新').trigger('click')
    await flushPromises()
    await flushPromises()

    expect(api.listTracksideApBusiness).toHaveBeenNthCalledWith(1, {
      expected_site: 'demo',
      station: '',
      stations: ['02-云龙火车站'],
      query: '',
      optical_anomaly_only: false,
      page: 1,
      page_size: 50,
    }, expect.any(AbortSignal))
    expect(api.listTracksideApBusiness).toHaveBeenNthCalledWith(2, {
      expected_site: 'demo',
      station: '',
      query: '',
      optical_anomaly_only: false,
      page: 1,
      page_size: 50,
    }, expect.any(AbortSignal))
    expect((wrapper.vm as unknown as { selectedStationNames: string[] }).selectedStationNames).toEqual([])
    wrapper.unmount()
  })

  it('restores the selected station scope after a renderer remount', async () => {
    api.listTracksideApBusiness.mockResolvedValue(page(rows, 1, ['01-小洋江站', '02-云龙火车站']))
    const wrapper = await mountView()
    const stationSelect = wrapper.find('.station-select')

    await stationSelect.setValue(['02-云龙火车站'])
    await flushPromises()
    expect(localStorage.getItem('netconsole:rail:trackside:export-stations:v1:demo')).toBe(JSON.stringify(['02-云龙火车站']))
    wrapper.unmount()

    api.listTracksideApBusiness.mockClear()
    const restarted = await mountView()
    await flushPromises()

    expect((restarted.vm as unknown as { selectedStationNames: string[] }).selectedStationNames).toEqual(['02-云龙火车站'])
    expect(api.listTracksideApBusiness).toHaveBeenCalledWith(expect.objectContaining({ stations: ['02-云龙火车站'] }), expect.any(AbortSignal))
    restarted.unmount()
  })

  it('submits an update task without opening or routing to the task center', async () => {
    api.startTracksideApUpdate.mockResolvedValueOnce(task('update-running', 'RUNNING', 'trackside_ap_optical_update'))
    const openTaskWindow = vi.fn()
    ;(window as unknown as { netconsoleDesktop?: { openTaskWindow: typeof openTaskWindow } }).netconsoleDesktop = { openTaskWindow }
    const wrapper = await mountView()

    await button(wrapper, '更新全部光衰').trigger('click')
    await flushPromises()

    expect(api.startTracksideApUpdate).toHaveBeenLastCalledWith({ concurrency: 20 })
    expect(openTaskWindow).not.toHaveBeenCalled()
    expect(taskApi.listTasks).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).not.toContain('轨旁 AP 任务')
    expect(wrapper.text()).not.toContain('停止、日志和恢复统一在任务窗口处理')
    expect(buttons(wrapper, '打开任务中心')).toHaveLength(0)
    wrapper.unmount()
  })

  it('submits station and AP update requests with stable scope payloads', async () => {
    const wrapper = await mountView()

    await buttons(wrapper, '更新站点')[0].trigger('click')
    await flushPromises()
    expect(api.startTracksideApUpdate).toHaveBeenLastCalledWith({ station: '站点A', concurrency: 20 })

    await buttons(wrapper, '更新 AP')[0].trigger('click')
    await flushPromises()
    expect(api.startTracksideApUpdate).toHaveBeenLastCalledWith({
      ap_uuid: 'ap-1',
      concurrency: 20,
    })

    expect(buttons(wrapper, '更新 AP')[1].attributes('disabled')).toBeUndefined()
    await buttons(wrapper, '更新 AP')[1].trigger('click')
    await flushPromises()
    expect(api.startTracksideApUpdate).toHaveBeenLastCalledWith({
      ap_mac: '305f-277a-1880',
      concurrency: 20,
    })
    wrapper.unmount()
  })

  it('offers the six supported concurrency values, persists the selection, and sends it', async () => {
    const wrapper = await mountView()
    const concurrency = wrapper.get('[data-testid="trackside-concurrency"]')

    expect(concurrency.findAll('option').map((option) => option.attributes('value'))).toEqual(['', '10', '20', '50', '100', '200', '500'])
    await concurrency.setValue('500')
    await flushPromises()
    expect(api.saveTracksideApConcurrency).toHaveBeenLastCalledWith(500)
    await button(wrapper, '更新全部光衰').trigger('click')
    await flushPromises()

    expect(api.startTracksideApUpdate).toHaveBeenLastCalledWith({ concurrency: 500 })
    wrapper.unmount()
  })

  it('runs update then WPS sync exactly once and reports one completion message', async () => {
    const targets = wpsTargets(true)
    targets[0].runtime_capability = 'VERIFIED'
    targets[0].binding_status = 'BOUND'
    api.listTracksideWpsTargets.mockResolvedValue(targets)
    api.listTracksideApBusiness
      .mockResolvedValueOnce(snapshotPage('rev-100'))
      .mockResolvedValue(snapshotPage('rev-101'))
    api.startTracksideApUpdate.mockResolvedValueOnce(task('update-1', 'RUNNING'))
    api.syncTracksideWpsDocument.mockResolvedValueOnce(task('sync-1', 'RUNNING', 'trackside_ap_wps_sync'))
    api.getTracksideApTask.mockResolvedValueOnce(task('update-1', 'COMPLETED', 'trackside_ap_optical_update', { status: 'SUCCESS' }))
    api.getTracksideApWpsTask.mockResolvedValueOnce(task('sync-1', 'COMPLETED', 'trackside_ap_wps_sync', { status: 'SUCCESS' }))
    taskApi.listTasks.mockResolvedValue([
      globalTask('update-1', 'COMPLETED'),
      globalTask('sync-1', 'COMPLETED', 'trackside_ap_wps_sync'),
    ])
    const wrapper = await mountView()

    await button(wrapper, '更新光衰并同步').trigger('click')
    await flushPromises()

    expect(api.startTracksideApUpdate).toHaveBeenCalledOnce()
    expect(api.startTracksideApUpdate).toHaveBeenCalledWith({ concurrency: 20 })
    expect(api.syncTracksideWpsDocument).toHaveBeenCalledOnce()
    expect(api.syncTracksideWpsDocument).toHaveBeenCalledWith({ expected_revision: 'rev-101', initialize_binding: false })
    expect(api.getTracksideApTask).toHaveBeenCalledWith('update-1')
    expect(api.getTracksideApTask).not.toHaveBeenCalledWith('sync-1')
    expect(api.getTracksideApWpsTask).toHaveBeenCalledWith('sync-1')
    expect(wrapper.text()).not.toContain('结果为部分成功')
    wrapper.unmount()
  })

  it('syncs once after an optical PARTIAL_SUCCESS and reports the partial outcome', async () => {
    const targets = wpsTargets(true)
    targets[0].runtime_capability = 'VERIFIED'
    targets[0].binding_status = 'BOUND'
    api.listTracksideWpsTargets.mockResolvedValue(targets)
    api.listTracksideApBusiness
      .mockResolvedValueOnce(snapshotPage('rev-100'))
      .mockResolvedValue(snapshotPage('rev-101'))
    api.startTracksideApUpdate.mockResolvedValueOnce(task('update-1', 'RUNNING'))
    api.syncTracksideWpsDocument.mockResolvedValueOnce(task('sync-1', 'RUNNING', 'trackside_ap_wps_sync'))
    api.getTracksideApTask.mockResolvedValueOnce(task('update-1', 'COMPLETED', 'trackside_ap_optical_update', {
      status: 'PARTIAL_SUCCESS',
      success_count: 630,
      failed_count: 2,
      skipped_count: 249,
      ignored_skipped_count: 14,
    }))
    api.getTracksideApWpsTask.mockResolvedValueOnce(task('sync-1', 'COMPLETED', 'trackside_ap_wps_sync', { status: 'SUCCESS' }))
    taskApi.listTasks.mockResolvedValue([
      globalTask('update-1', 'COMPLETED'),
      globalTask('sync-1', 'COMPLETED', 'trackside_ap_wps_sync'),
    ])
    const successMessage = vi.spyOn(ElMessage, 'success').mockImplementation(() => '' as never)
    const wrapper = await mountView()

    await button(wrapper, '更新光衰并同步').trigger('click')
    await flushPromises()

    expect(api.syncTracksideWpsDocument).toHaveBeenCalledTimes(1)
    expect(api.syncTracksideWpsDocument).toHaveBeenCalledWith({ expected_revision: 'rev-101', initialize_binding: false })
    expect(successMessage).toHaveBeenCalledWith('光衰更新部分成功，云文档同步完成')
    successMessage.mockRestore()
    wrapper.unmount()
  })

  it.each([
    ['FAILED', '光衰更新失败，未执行云文档同步'],
    ['CANCELLED', '光衰更新已取消，未执行云文档同步'],
  ])('does not sync after an optical update is %s', async (status, message) => {
    const targets = wpsTargets(true)
    targets[0].runtime_capability = 'VERIFIED'
    targets[0].binding_status = 'BOUND'
    api.listTracksideWpsTargets.mockResolvedValue(targets)
    api.listTracksideApBusiness.mockResolvedValue(snapshotPage())
    api.startTracksideApUpdate.mockResolvedValueOnce(task('update-1', 'RUNNING'))
    api.getTracksideApTask.mockResolvedValueOnce(task('update-1', status, 'trackside_ap_optical_update', { status }))
    taskApi.listTasks.mockResolvedValue([globalTask('update-1', status as TaskItem['status'])])
    const wrapper = await mountView()

    await button(wrapper, '更新光衰并同步').trigger('click')
    await flushPromises()

    expect(api.syncTracksideWpsDocument).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain(message)
    wrapper.unmount()
  })

  it('does not sync an old workbook when the completed optical update found no targets', async () => {
    const targets = wpsTargets(true)
    targets[0].runtime_capability = 'VERIFIED'
    targets[0].binding_status = 'BOUND'
    api.listTracksideWpsTargets.mockResolvedValue(targets)
    api.listTracksideApBusiness.mockResolvedValue(snapshotPage('rev-original'))
    api.startTracksideApUpdate.mockResolvedValueOnce(task('update-1', 'RUNNING'))
    api.getTracksideApTask.mockResolvedValueOnce(task('update-1', 'COMPLETED', 'trackside_ap_optical_update', {
      status: 'NO_TARGET', success_count: 0, failed_count: 0, skipped_count: 0,
    }))
    api.syncTracksideWpsDocument.mockResolvedValueOnce(task('sync-1', 'COMPLETED', 'trackside_ap_wps_sync', { status: 'SUCCESS' }))
    taskApi.listTasks.mockResolvedValue([globalTask('update-1', 'COMPLETED')])
    const successMessage = vi.spyOn(ElMessage, 'success').mockImplementation(() => '' as never)
    const wrapper = await mountView()
    try {
      await button(wrapper, '更新光衰并同步').trigger('click')
      await flushPromises()

      expect(api.getTracksideApTask).toHaveBeenCalledWith('update-1')
      expect(api.syncTracksideWpsDocument).not.toHaveBeenCalled()
      expect(successMessage).not.toHaveBeenCalled()
      expect(wrapper.text()).toContain('未找到光衰采集目标，未执行云文档同步')
    } finally {
      successMessage.mockRestore()
      wrapper.unmount()
    }
  })

  it('keeps a WPS failure as partial success after the optical update succeeds', async () => {
    const targets = wpsTargets(true)
    targets[0].runtime_capability = 'VERIFIED'
    targets[0].binding_status = 'BOUND'
    api.listTracksideWpsTargets.mockResolvedValue(targets)
    api.listTracksideApBusiness.mockResolvedValue(snapshotPage())
    api.startTracksideApUpdate.mockResolvedValueOnce(task('update-1', 'RUNNING'))
    api.syncTracksideWpsDocument.mockResolvedValueOnce(task('sync-1', 'RUNNING', 'trackside_ap_wps_sync'))
    api.getTracksideApTask.mockResolvedValueOnce(task('update-1', 'COMPLETED', 'trackside_ap_optical_update', { status: 'SUCCESS' }))
    api.getTracksideApWpsTask.mockResolvedValueOnce(task('sync-1', 'FAILED', 'trackside_ap_wps_sync', { status: 'FAILED', error_message: 'webhook rejected' }))
    taskApi.listTasks.mockResolvedValue([
      globalTask('update-1', 'COMPLETED'),
      globalTask('sync-1', 'FAILED', 'trackside_ap_wps_sync'),
    ])
    const wrapper = await mountView()

    await button(wrapper, '更新光衰并同步').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('光衰更新成功，但云文档同步失败')
    expect(wrapper.text()).toContain('webhook rejected')
    wrapper.unmount()
  })

  it('ignores a second click while the combined workflow is running', async () => {
    const targets = wpsTargets(true)
    targets[0].runtime_capability = 'VERIFIED'
    targets[0].binding_status = 'BOUND'
    api.listTracksideWpsTargets.mockResolvedValue(targets)
    api.listTracksideApBusiness.mockResolvedValue(snapshotPage())
    let resolveUpdate: ((value: TracksideApTask) => void) | undefined
    api.startTracksideApUpdate.mockReturnValueOnce(new Promise((resolve) => { resolveUpdate = resolve }))
    const wrapper = await mountView()

    const first = button(wrapper, '更新光衰并同步').trigger('click')
    await button(wrapper, '更新光衰并同步').trigger('click')
    expect(api.startTracksideApUpdate).toHaveBeenCalledOnce()
    resolveUpdate?.(task('update-1', 'FAILED', 'trackside_ap_optical_update', { status: 'FAILED' }))
    await first
    await flushPromises()
    wrapper.unmount()
  })

  it('shows backend failures on the current page', async () => {
    api.startTracksideApUpdate.mockRejectedValueOnce(new Error('后端拒绝：任务资源繁忙'))
    const wrapper = await mountView()

    await button(wrapper, '更新全部光衰').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('后端拒绝：任务资源繁忙')
    expect(wrapper.text()).not.toContain('轨旁 AP 任务')
    wrapper.unmount()
  })

  it('recovers active tasks without adding a page-level task-center entry', async () => {
    taskApi.listTasks.mockResolvedValueOnce([
      globalTask('update-running', 'RUNNING'),
    ])
    const activeWrapper = await mountView()

    expect(button(activeWrapper, '更新全部光衰').attributes('disabled')).toBeDefined()
    expect(activeWrapper.text()).not.toContain('检测到正在运行的轨旁 AP 任务')
    expect(activeWrapper.text()).not.toContain('停止、日志和恢复统一在任务窗口处理')
    expect(buttons(activeWrapper, '打开任务中心')).toHaveLength(0)
    activeWrapper.unmount()
  })

  it('does not let a globally tracked export task lock update buttons', async () => {
    taskApi.listTasks.mockResolvedValueOnce([
      globalTask('export-running', 'RUNNING', 'web_export_trackside_ap_business'),
    ])
    const exportWrapper = await mountView()

    expect(button(exportWrapper, '更新全部光衰').attributes('disabled')).toBeUndefined()
    expect(button(exportWrapper, '导出表格').attributes('disabled')).toBeDefined()
    expect(buttons(exportWrapper, '打开任务中心')).toHaveLength(0)
    expect(exportWrapper.text()).not.toContain('停止、日志和恢复统一在任务窗口处理')
    exportWrapper.unmount()
  })

  it('keeps export available while a trackside update is running', async () => {
    taskApi.listTasks.mockResolvedValueOnce([
      globalTask('update-running', 'RUNNING'),
    ])
    const wrapper = await mountView()

    expect(button(wrapper, '导出表格').attributes('disabled')).toBeUndefined()
    expect(api.getTracksideApBusinessExportProposal).not.toHaveBeenCalled()
    expect(api.startTracksideApBusinessExport).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('refreshes completed update tasks without resetting filters or page', async () => {
    api.listTracksideApBusiness.mockResolvedValueOnce(page(rows, 1, ['01-小洋江站', '02-云龙火车站']))
    api.startTracksideApUpdate.mockResolvedValueOnce(task('update-running', 'RUNNING', 'trackside_ap_optical_update'))
    taskApi.listTasks
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([globalTask('update-running', 'RUNNING')])
    const wrapper = await mountView()
    api.listTracksideApBusiness.mockResolvedValue(page(rows, 1, ['01-小洋江站', '02-云龙火车站']))
    await wrapper.find('.station-select').setValue('02-云龙火车站')
    await flushPromises()
    ;(wrapper.vm as unknown as { filters: { query: string; page: number } }).filters.query = 'AP-A'
    ;(wrapper.vm as unknown as { filters: { page: number } }).filters.page = 2
    api.listTracksideApBusiness.mockClear()
    api.getTracksideApOnlineStatus.mockClear()
    api.getTracksideApOnlineStatus.mockResolvedValue({
      ...onlineStatus(),
      actual_online_count: 104,
      offline_count: 1,
      online_rate: 99,
      fit_ap_online_total_count: 104,
      fit_ap_offline_total_count: 1,
      optical_problem_count: 3,
    })

    await button(wrapper, '更新全部光衰').trigger('click')
    await flushPromises()
    taskApi.listTasks.mockResolvedValue([
      globalTask('update-running', 'COMPLETED'),
    ])
    await useTaskStore().refresh()
    await flushPromises()

    expect(api.listTracksideApBusiness).toHaveBeenLastCalledWith({
      expected_site: 'demo',
      station: '',
      stations: ['02-云龙火车站'],
      query: 'AP-A',
      optical_anomaly_only: false,
      page: 2,
      page_size: 50,
    }, expect.any(AbortSignal))
    expect(api.listTracksideApBusiness).toHaveBeenCalledTimes(1)
    expect(api.getTracksideApOnlineStatus).toHaveBeenCalledOnce()
    expect(wrapper.get('[data-testid="trackside-online-overview"]').text()).toContain('在线104')
    expect(wrapper.get('[data-testid="trackside-online-overview"]').text()).toContain('已上线AP光衰问题数3')
    expect(wrapper.text()).not.toContain('轨旁 AP 光衰数据已刷新')
    expect((wrapper.find('.station-select').element as HTMLSelectElement).value).toBe('02-云龙火车站')
    wrapper.unmount()
  })

  it('does not open a delayed Save As when a business export completes', async () => {
    api.startTracksideApBusinessExport.mockResolvedValueOnce(task('export-running', 'RUNNING', 'trackside_ap_business_export'))
    const wrapper = await mountView()

    await button(wrapper, '导出表格').trigger('click')
    await flushPromises()

    expect(platformMocks.downloadBackendResource).not.toHaveBeenCalled()
    expect(sessionStorage.getItem('netconsole.user-selected-exports.v1')).toContain('export-running')
    expect(wrapper.text()).not.toContain('保存导出表格')
    expect(wrapper.text()).not.toContain('轨旁 AP 任务')
    expect(buttons(wrapper, '打开任务中心')).toHaveLength(0)
    wrapper.unmount()
  })

  it('shows snapshot time and sends expected revision for pagination', async () => {
    const revision = 'a'.repeat(64)
    api.listTracksideApBusiness.mockResolvedValue(snapshotPage(revision))
    const wrapper = await mountView()
    expect(wrapper.text()).toContain(`快照 ${revision.slice(0, 12)}`)
    api.listTracksideApBusiness.mockClear()

    await wrapper.get('.pagination-next').trigger('click')
    await flushPromises()

    expect(api.listTracksideApBusiness).toHaveBeenLastCalledWith({
      expected_site: 'demo',
      station: '',
      query: '',
      optical_anomaly_only: false,
      page: 2,
      page_size: 50,
      expected_revision: revision,
    }, expect.any(AbortSignal))
    wrapper.unmount()
  })

  it('exports the current filter and stable selected row ids', async () => {
    const revision = 'a'.repeat(64)
    platformMocks.hostType = 'electron'
    api.listTracksideApBusiness.mockResolvedValue(snapshotPage(revision))
    const wrapper = await mountView()
    const firstTable = wrapper.findAllComponents(NcDataTableStub)[0]
    firstTable.vm.$emit('selection-change', [snapshotPage(revision).items[0]])
    await flushPromises()

    await button(wrapper, '导出表格').trigger('click')
    await flushPromises()

    expect(api.startTracksideApBusinessExport).toHaveBeenCalledWith({
      generated_at: '2026-07-21T23:45:01+08:00',
      suggested_name: '宁波地铁12号线_轨旁AP业务_20260721_234501.xlsx',
      expected_revision: revision,
      station: '',
      query: '',
      selected_row_ids: ['row-1'],
    })
    expect(api.getTracksideApBusinessExportProposal).toHaveBeenCalledOnce()
    expect(platformMocks.chooseSavePath).toHaveBeenCalledOnce()
    expect(api.startTracksideApBusinessExport).toHaveBeenCalledOnce()
    wrapper.unmount()
  })

  it('does not create an export task when the user cancels Save As', async () => {
    platformMocks.hostType = 'electron'
    platformMocks.chooseSavePath.mockResolvedValueOnce({ cancelled: true })
    const wrapper = await mountView()

    await button(wrapper, '导出表格').trigger('click')
    await flushPromises()

    expect(api.getTracksideApBusinessExportProposal).toHaveBeenCalledOnce()
    expect(platformMocks.chooseSavePath).toHaveBeenCalledOnce()
    expect(api.startTracksideApBusinessExport).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('reports a proposal outage as an export preparation failure without opening Save As', async () => {
    platformMocks.hostType = 'electron'
    api.getTracksideApBusinessExportProposal.mockRejectedValueOnce(
      new ApiRequestError('Backend 连接中断，请重试。', 0, 'BACKEND_CONNECTION_INTERRUPTED'),
    )
    const wrapper = await mountView()

    await button(wrapper, '导出表格').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('导出准备失败：Backend 当前不可用，请稍后重试。')
    expect(platformMocks.chooseSavePath).not.toHaveBeenCalled()
    expect(api.startTracksideApBusinessExport).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('clears the selection and reloads page one when export snapshot validation is stale', async () => {
    const oldRevision = 'a'.repeat(64)
    const newRevision = 'b'.repeat(64)
    api.listTracksideApBusiness
      .mockResolvedValueOnce(snapshotPage(oldRevision))
      .mockResolvedValueOnce(snapshotPage(newRevision))
    api.startTracksideApBusinessExport.mockRejectedValueOnce(
      new ApiRequestError('数据已更新', 409, 'TRACKSIDE_AP_SNAPSHOT_STALE'),
    )
    const wrapper = await mountView()
    wrapper.findAllComponents(NcDataTableStub)[0].vm.$emit('selection-change', [snapshotPage(oldRevision).items[0]])
    await flushPromises()

    await button(wrapper, '导出表格').trigger('click')
    await flushPromises()
    await flushPromises()

    expect(wrapper.text()).toContain('轨旁 AP 数据已更新，请在刷新后重新导出。')
    expect(api.startTracksideApBusinessExport).toHaveBeenCalledOnce()
    expect(api.listTracksideApBusiness).toHaveBeenLastCalledWith({
      expected_site: 'demo',
      station: '',
      query: '',
      optical_anomaly_only: false,
      page: 1,
      page_size: 50,
    }, expect.any(AbortSignal))
    wrapper.unmount()
  })

  it('reloads the first page without an expected revision after stale conflict', async () => {
    const oldRevision = 'a'.repeat(64)
    const newRevision = 'b'.repeat(64)
    api.listTracksideApBusiness.mockResolvedValueOnce(snapshotPage(oldRevision))
    const wrapper = await mountView()
    api.listTracksideApBusiness.mockReset()
    api.listTracksideApBusiness
      .mockRejectedValueOnce(new ApiRequestError('数据已更新', 409, 'TRACKSIDE_AP_SNAPSHOT_STALE'))
      .mockResolvedValueOnce(snapshotPage(newRevision))

    await wrapper.get('.pagination-next').trigger('click')
    await flushPromises()
    await flushPromises()

    expect(api.listTracksideApBusiness).toHaveBeenNthCalledWith(1, {
      expected_site: 'demo',
      station: '',
      query: '',
      optical_anomaly_only: false,
      page: 2,
      page_size: 50,
      expected_revision: oldRevision,
    }, expect.any(AbortSignal))
    expect(api.listTracksideApBusiness).toHaveBeenNthCalledWith(2, {
      expected_site: 'demo',
      station: '',
      query: '',
      optical_anomaly_only: false,
      page: 1,
      page_size: 50,
    }, expect.any(AbortSignal))
    expect(wrapper.text()).toContain(newRevision.slice(0, 12))
    wrapper.unmount()
  })

  it('keeps the current table when snapshot creation is temporarily unstable', async () => {
    api.listTracksideApBusiness.mockResolvedValueOnce(snapshotPage())
    const wrapper = await mountView()
    api.listTracksideApBusiness.mockRejectedValueOnce(
      new ApiRequestError('数据刷新中', 503, 'TRACKSIDE_AP_SNAPSHOT_UNSTABLE'),
    )

    await button(wrapper, '查询').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('已保留当前表格')
    expect(wrapper.findAll('[data-table-id="trackside-ap-business"] .table-row')).toHaveLength(rows.length)
    wrapper.unmount()
  })
})

async function mountView(): Promise<VueWrapper> {
  const wrapper = mount(TracksideApBusinessView, {
    global: {
      directives: { loading: () => undefined },
      stubs: { ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub },
    },
  })
  await flushPromises()
  return wrapper
}

async function mountCachedView(): Promise<VueWrapper> {
  const CachedHost = defineComponent({
    components: { TracksideApBusinessView },
    setup() {
      const active = ref(true)
      return { active }
    },
    template: '<KeepAlive><TracksideApBusinessView v-if="active" /></KeepAlive>',
  })
  const wrapper = mount(CachedHost, {
    attachTo: document.body,
    global: {
      directives: { loading: () => undefined },
      stubs: { ...ElementStubs, NcDataTable: NcDataTableStub, NcMultiValueFilter: NcMultiValueFilterStub },
    },
  })
  await flushPromises()
  return wrapper
}

function button(wrapper: Pick<VueWrapper, 'findAll'>, label: string) {
  const match = buttons(wrapper, label)[0]
  if (!match) throw new Error(`按钮不存在：${label}`)
  return match
}

function buttons(wrapper: Pick<VueWrapper, 'findAll'>, label: string) {
  return wrapper.findAll('button').filter((item) => item.text().includes(label))
}
