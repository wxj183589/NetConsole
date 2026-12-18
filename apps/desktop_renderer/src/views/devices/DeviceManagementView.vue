<script setup lang="ts">
import ContextPanel from '../../components/workspace/ContextPanel.vue'
import { computed, h, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, reactive, ref, watch } from 'vue'
import { ElButton, ElMessage, ElNotification } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'
import { Connection, Edit, Hide, MoreFilled, Plus, Refresh, View } from '@element-plus/icons-vue'
import DeviceGroupPanel from './DeviceGroupPanel.vue'
import { useWorkspaceStore } from '../../stores/workspace'
import DevicePaneDivider from './DevicePaneDivider.vue'
import { loadUiPreference, observeUiPreference, readUiPreference, saveUiPreference } from '../../platform/uiPreferences'
import { deviceLayoutKey, deviceDensityOptions, devicePaneLimits, readDeviceLayout } from './deviceLayout'
import { deviceDeleteResultRows } from './deviceDeletionPresentation'

import { ApiRequestError } from '../../api/client'
import { isFeatureEnabled } from '../../features'
import {
  getDeviceEditProfile,
  getDeviceConnectionTest,
  getBatchRefresh,
  getDeviceConnectionHealthCheck,
  getExternalTerminalSettings,
  listDevices,
  listDeviceGroups,
  getDeviceGroupTotals,
  assignDeviceGroup,
  confirmDeviceImport,
  createDevice,
  createDeviceGroup,
  deleteDevices,
  deleteDeviceGroup,
  duplicateDevice,
  issueDeviceDeleteToken,
  previewDeviceImport,
  renameDeviceGroup,
  revealDeviceCredential,
  startBatchRefreshDetails,
  startDeviceConnectionHealthCheck,
  cancelDeviceConnectionHealthCheck,
  startDeviceCsvExport,
  startDeviceFormConnectionTest,
  startDeviceDiagnosticDownload,
  startDeviceTemplateExport,
  startSecureCrtExport,
  startSecureCrtExportWithTemplate,
  updateDevice,
  updateDeviceClassification,
  updateExternalTerminalSettings,
} from '../../api/deviceManagement'
import {
  useUserSelectedExport,
} from '../../composables/useUserSelectedExport'
import { useDeviceConsoleTab } from '../../composables/useDeviceConsoleTab'
import { useExternalTerminalLauncher } from '../../composables/useExternalTerminalLauncher'
import { downloadBackendResource, getPlatformAdapter, getRuntimeConfig } from '../../platform/runtime'
import { getActiveSite } from '../../api/siteStorage'
import { readDeviceTabState, saveDeviceTabState, useDeviceManagementQueryStore } from '../../stores/deviceManagement'
import { useTaskStore } from '../../stores/tasks'
import { SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'
import { notifyDeviceInventoryChanged, observeDeviceInventoryChanged } from '../../workspace/device-inventory-events'
import { t } from '../../i18n/runtime'
import { useConfirm } from '../../components/feedback/useConfirm'
import NcDataTable from '../../components/table/NcDataTable.vue'
import NcMultiValueFilter from '../../components/table/NcMultiValueFilter.vue'
import type { NcDataTableContextMenuItem } from '../../components/table/NcDataTableContextMenu'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import type {
  DeviceConnectionProtocol,
  DeviceConnectionStatus,
  DeviceConnectionTest,
  DeviceBatchRefreshItem,
  DeviceExportRequest,
  DeviceEditProfileResponse,
  DeviceExternalTerminalSettings,
  DeviceImportPreview,
  DeviceImportMatchStrategy,
  DeviceImportRowAction,
  DeviceImportRowResult,
  DeviceImportWriteMode,
  DeviceListItem,
  DeviceGroup,
  DeviceListSortField,
  ProjectPhase,
  WorkScopeStatus,
  DebuggingStatus,
  DevicePage,
  DeviceSecretField,
  DeviceTaskReference,
  DeviceTaskBatch,
  DeviceConnectionHealthCheckItem,
  DeviceConnectionHealthCheckTask,
  DeviceClassificationBatchResult,
  DeviceClassificationUpdateResponse,
  DeviceDeleteHistoryCounts,
  DeviceDeleteResultItem,
  DeviceDeleteToken,
  DeviceVendor,
  DeviceWriteRequest,
} from '../../types/deviceManagement'
import type { TaskItem, TaskStatus } from '../../types/task'

interface PublicTaskArtifact {
  artifact_id: string
  api_path: string
  query: Record<string, string>
  display_name: string
  size_bytes: number
  sha256?: string
  media_type: string
}

type DevicePublicTask = TaskItem & {
  module?: string
  artifact_download?: PublicTaskArtifact | null
}

type DeviceExportScope = 'selected' | 'filtered_all' | 'template'

type DeviceTaskWindowBridge = {
  openTaskWindow(context: { taskId?: string; module: 'devices'; status?: TaskStatus }): Promise<{ success: boolean; error?: string }>
}

interface TableSelectionController<Row> {
  clearSelection(): void
  toggleRowSelection(row: Row, selected?: boolean): void
}

const emptyPage = (): DevicePage => ({ items: [], groups: [], categories: [], classification_catalog: { version: '', vendors: [] }, site_name: '', total: 0, page: 1, page_size: 50, total_pages: 1 })
const router = useRouter()
const route = useRoute()
const { openDeviceConsoleTab } = useDeviceConsoleTab()
const { confirm } = useConfirm()
const queryStore = useDeviceManagementQueryStore()
const workspaceTabId = useWorkspaceStore().activeTab?.id || ''
const taskStore = useTaskStore()
const userSelectedExport = useUserSelectedExport()
const {
  preflightDeviceTerminalTargets,
  launchDeviceTerminalTargets,
  showPreflightSkipped,
  showLaunchResult,
} = useExternalTerminalLauncher()
const loading = ref(true)
const hasLoaded = ref(false)
const error = ref('')
const pageData = ref<DevicePage>(emptyPage())
const groupCounts = ref<DeviceGroup[]>([])
const groupTotals = ref<{ total: number; ungrouped: number } | null>(null)
let deviceRequestGeneration = 0
const detail = ref<DeviceEditProfileResponse | null>(null)
const editingDeviceUuid = ref('')
const editingProfileLoading = ref(false)
const writeVisible = ref(false)
const writeMode = ref<'create' | 'edit'>('create')
const writeLoading = ref(false)
const writeConnectionLoading = ref(false)
const writeConnectionTest = ref<DeviceConnectionTest | null>(null)
const writeTestProtocol = ref<DeviceConnectionProtocol>('SSH')
const selectedUuids = ref<string[]>([])
const contextDeviceId = ref('')
const contextMode = ref<'open' | 'compact' | 'closed'>('closed')
const contextDevice = computed(() => pageData.value.items.find(row => row.device_uuid === contextDeviceId.value))

const workspaceElement = ref<HTMLElement | null>(null)
const tableHost = ref<HTMLElement | null>(null)
const workspaceWidth = ref(0)
const groupExpandedOverride = ref<boolean | null>(null)
const layout = ref(readDeviceLayout(readUiPreference(deviceLayoutKey, null)))
const groupWidthPreview = ref<number | null>(null)
let layoutEdited = false
let stopObservingLayout: (() => void) | undefined

function setLayout(patch: Partial<typeof layout.value>): void {
  layoutEdited = true
  layout.value = { ...layout.value, ...patch }
  void saveUiPreference(deviceLayoutKey, { ...layout.value }).catch(() => undefined)
}

onMounted(async () => {
  stopObservingLayout = observeUiPreference(deviceLayoutKey, value => {
    layoutEdited = true
    layout.value = readDeviceLayout(value)
  })
  const stored = await loadUiPreference(deviceLayoutKey, layout.value)
  if (!layoutEdited) layout.value = readDeviceLayout(stored)
})
onBeforeUnmount(() => stopObservingLayout?.())
const glassDetails = ref(false)
const narrowWorkspace = computed(() => workspaceWidth.value > 0 && workspaceWidth.value < 1100)
const wideWorkspace = computed(() => workspaceWidth.value >= 2000)
const groupExpanded = computed(() => groupExpandedOverride.value ?? !narrowWorkspace.value)
const groupWidth = computed(() => groupWidthPreview.value ?? layout.value.groupWidth ?? (wideWorkspace.value ? 232 : 200))
const contextWidth = computed(() => layout.value.contextWidth ?? (wideWorkspace.value ? 384 : 320))
let contextTrigger: HTMLElement | undefined

watch(workspaceElement, (element, _, onCleanup) => {
  if (!element || typeof ResizeObserver === 'undefined') return
  let frame = 0
  const observer = new ResizeObserver(([entry]) => {
    if (!entry) return
    const width = Math.round(entry.contentRect.width)
    cancelAnimationFrame(frame)
    frame = requestAnimationFrame(() => {
      if (width > 0 && width !== workspaceWidth.value) workspaceWidth.value = width
    })
  })
  observer.observe(element)
  onCleanup(() => {
    observer.disconnect()
    cancelAnimationFrame(frame)
  })
})

function showDeviceContext(row: DeviceListItem, event?: MouseEvent): void {
  contextTrigger = event?.currentTarget instanceof HTMLElement ? event.currentTarget : undefined
  contextDeviceId.value = row.device_uuid
  contextMode.value = 'open'
}

async function setContextMode(mode: typeof contextMode.value): Promise<void> {
  const restoreFocus = mode === 'closed' && Boolean(
    document.activeElement?.closest('[data-context-kind="device"]'),
  )
  contextMode.value = mode
  if (!restoreFocus) return
  await nextTick()
  if (contextTrigger?.isConnected && !contextTrigger.closest('[inert]')) contextTrigger.focus()
  else tableHost.value?.focus()
}
const selectedDiagnosticHasUnsupportedVendor = computed(() => pageData.value.items.some((item) => (
  selectedUuids.value.includes(item.device_uuid)
  && String(item.device_vendor || '').trim().toLowerCase() !== 'h3c'
)))
const batchRefreshSubmitting = ref(false)
const batchRefreshTargetCount = ref(0)
const batchRefresh = ref<DeviceTaskBatch | null>(null)
const batchRefreshDetailsVisible = ref(false)
const connectionHealthCheck = ref<DeviceConnectionHealthCheckTask | null>(null)
const connectionHealthCheckVisible = ref(false)
const connectionHealthCheckSubmitting = ref(false)
const deviceTable = ref<TableSelectionController<DeviceListItem>>()
const groupVisible = ref(false)
const groupName = ref('')
const groupAssignVisible = ref(false)
const groupAssignId = ref<number | null>(null)
const classificationVisible = ref(false)
const classificationValue = ref<ProjectPhase | WorkScopeStatus>('unspecified')
const classificationReason = ref('')
const classificationTargetUuids = ref<string[]>([])
const classificationLoading = ref(false)
const batchClassificationVisible = ref(false)
const batchClassificationLoading = ref(false)
const batchClassificationTargetUuids = ref<string[]>([])
const batchClassificationResults = ref<DeviceClassificationUpdateResponse | null>(null)
const batchClassificationForm = reactive({ device_vendor: '', device_category: '', device_subcategory: '' })
const deleteSubmitting = ref(false)
const deleteResultsVisible = ref(false)
const deleteResults = ref<DeviceDeleteResultItem[]>([])
const importTaskIds = ref<string[]>([])
const importVisible = ref(false)
const importFile = ref<File | null>(null)
const importFileInput = ref<HTMLInputElement | null>(null)
const importLoading = ref(false)
const importPreview = ref<DeviceImportPreview | null>(null)
const importMatchStrategy = ref<DeviceImportMatchStrategy>('SITE_PRIMARY_IP')
const importWriteMode = ref<DeviceImportWriteMode>('UPSERT')
const importActionFilter = ref<'ALL' | DeviceImportRowAction>('ALL')
const secureCrtVisible = ref(false)
const secureCrtTemplateFile = ref<File | null>(null)
const secureCrtTemplateInput = ref<HTMLInputElement | null>(null)
const lastSubmittedTask = ref<DeviceTaskReference | null>(null)
const savedArtifactCapability = ref('')
let artifactNotificationHandle: { close: () => void } | null = null
const deviceTaskArtifactIds = new Map<string, string>()
let deviceTaskSnapshotInitialized = false
let batchRefreshPollTimer: ReturnType<typeof setTimeout> | null = null
let batchRefreshGeneration = 0
let deviceOperationSiteGeneration = 0
let activeBatchRefreshId = ''
let connectionHealthCheckPollTimer: ReturnType<typeof setTimeout> | null = null
let filterDebounceTimer: ReturnType<typeof setTimeout> | null = null
let suppressFilterReload = false
let stopObservingDeviceInventory: (() => void) | undefined
const csvExportSubmitting = ref(false)
const templateExportSubmitting = ref(false)
const csvExportScopeVisible = ref(false)
const csvExportScope = ref<Exclude<DeviceExportScope, 'template'>>('filtered_all')
const csvExportIncludeCredentials = ref(false)
const terminalSettingsVisible = ref(false)
const terminalSettingsLoading = ref(false)
const terminalLaunchVisible = ref(false)
const terminalTargetUuids = ref<string[]>([])
const terminalSettings = reactive<DeviceExternalTerminalSettings>({
  terminal_type: 'securecrt',
  securecrt_path: '',
  xshell_path: '',
  putty_path: '',
  openssh_path: '',
  pass_password: false,
})
const filters = reactive({
  search: '',
  group: '',
  vendor: '' as DeviceVendor | '',
  device_type: '',
  connection_status: '' as DeviceConnectionStatus | '',
  connection_status_values: [] as string[],
  project_phase: 'all' as ProjectPhase | 'all',
  work_scope_status: 'included' as WorkScopeStatus | 'all',
  debugging_status: 'all' as DebuggingStatus | 'all',
  group_values: [] as string[],
  vendor_values: [] as string[],
  device_type_values: [] as string[],
  device_category_values: [] as string[],
  device_subcategory_values: [] as string[],
  project_phase_values: [] as string[],
  work_scope_status_values: ['included'] as string[],
  debugging_status_values: [] as string[],
  sort_by: 'default' as DeviceListSortField,
  sort_order: 'asc' as 'asc' | 'desc',
  page: 1,
  page_size: 50,
})
const categoryRows = computed(() => pageData.value.categories ?? [])
const categoryLabels = computed(() => Object.fromEntries(categoryRows.value.map((item) => [item.code, item.label])))
const categoryOptions = computed(() => categoryRows.value.map((item) => item.code))
const subcategoryLabels = computed(() => Object.fromEntries(
  categoryRows.value.flatMap((item) => item.subcategories.map((subcategory) => [subcategory.code, subcategory.label])),
))
const subtypeOptions = computed(() => {
  if (!filters.device_category_values.length) return [...new Set(categoryRows.value.flatMap((item) => item.subcategories.map((subcategory) => subcategory.code)))]
  const selected = new Set(filters.device_category_values)
  const values = categoryRows.value
    .filter((item) => selected.has(item.code))
    .flatMap((item) => item.subcategories.map((subcategory) => subcategory.code))
  return [...new Set(values)]
})
const catalogVendors = computed(() => pageData.value.classification_catalog?.vendors ?? [])
const vendorFilterOptions = computed(() => catalogVendors.value.map((vendor) => ({ value: vendor.value, label: vendor.label })))
const activeSiteId = ref('')
let queryStateReady = false
let siteContextGeneration = 0
let deviceListController: AbortController | undefined
let viewDeactivated = false
const deviceColumns = computed<NcTableColumn<DeviceListItem>[]>(() => [
  { key: 'selection', label: '', type: 'selection', valueType: 'selection', fixed: 'left', hideable: false, stretch: 'none' },
  { key: 'name', label: '设备名称', valueType: 'name', fixed: 'left', stretch: 'priority', stretchWeight: 5, minWidth: wideWorkspace.value ? 260 : 220, maxWidth: 680 },
  { key: 'primary_address', label: '管理 IP', valueType: 'ip', minWidth: 160, maxWidth: 280, stretch: 'normal', stretchWeight: 2 },
  { key: 'device_vendor', label: '厂商', valueType: 'text', minWidth: 132, maxWidth: 420, stretch: 'normal', stretchWeight: 2, displayValue: (row) => row.vendor_label || row.device_vendor || '未分类' },
  { key: 'device_subcategory', label: '设备类型', valueType: 'text', minWidth: 156, maxWidth: 520, stretch: 'normal', stretchWeight: 3, displayValue: (row) => row.device_subcategory_label || '未分类' },
  { key: 'debugging_status', label: '参与调试', valueType: 'status', cellKind: 'tag', width: 112, stretch: 'none', displayValue: (row) => row.debugging_status === 'included' ? '参与调试' : row.debugging_status === 'excluded' ? '不参与调试' : '未指定' },
  { key: 'connection_status', label: '连接状态', valueType: 'status', cellKind: 'tag', width: 116, stretch: 'none' },
  { key: 'actions', label: '操作', valueType: 'actions', cellKind: 'actions', actionLabels: ['详情', '编辑', '更多'], width: 184, fixed: 'right', stretch: 'none' },
])
const importErrorColumns: NcTableColumn<DeviceImportPreview['errors'][number]>[] = [
  { key: 'line', label: 'CSV 行', valueType: 'number', stretch: 'none' },
  { key: 'device_name', label: '设备名称', valueType: 'name', stretch: 'normal' },
  { key: 'field', label: '字段', valueType: 'text', stretch: 'none' },
  { key: 'raw_value', label: '原始值', valueType: 'text', stretch: 'normal' },
  { key: 'message', label: '错误信息', valueType: 'text', stretch: 'priority' },
]
const importRowColumns: NcTableColumn<DeviceImportRowResult>[] = [
  { key: 'line', label: 'CSV 行', valueType: 'number', stretch: 'none' },
  { key: 'action', label: '动作', valueType: 'status', cellKind: 'tag', stretch: 'none' },
  { key: 'match_basis', label: '匹配依据', valueType: 'text', stretch: 'priority' },
  { key: 'device_id', label: '设备 ID', valueType: 'number', stretch: 'none' },
  { key: 'device_name', label: '设备名称', valueType: 'name', stretch: 'normal' },
  { key: 'original_primary_address', label: '原主地址', valueType: 'ip', stretch: 'normal' },
  { key: 'new_primary_address', label: '新主地址', valueType: 'ip', stretch: 'normal' },
  { key: 'message', label: '结果', valueType: 'text', stretch: 'priority' },
]
const batchRefreshColumns: NcTableColumn<DeviceBatchRefreshItem>[] = [
  { key: 'device_name', label: '设备', valueType: 'name', stretch: 'priority' },
  { key: 'primary_address', label: '地址', valueType: 'ip', stretch: 'normal' },
  { key: 'vendor', label: '厂商', valueType: 'text', stretch: 'none' },
  { key: 'status', label: '结果', valueType: 'status', cellKind: 'tag', stretch: 'none' },
  { key: 'interfaces_updated', label: '接口', valueType: 'number', stretch: 'none' },
  { key: 'optical_modules_updated', label: '光模块', valueType: 'number', stretch: 'none' },
  { key: 'last_collected_at', label: '采集时间', valueType: 'datetime', stretch: 'none' },
  { key: 'error_message', label: '错误信息', valueType: 'text', stretch: 'priority' },
]
const connectionHealthCheckColumns: NcTableColumn<DeviceConnectionHealthCheckItem>[] = [
  { key: 'device_name', label: '设备', valueType: 'name', stretch: 'priority' },
  { key: 'primary_address', label: '地址', valueType: 'ip', stretch: 'normal' },
  { key: 'connection_status', label: '连接测试', valueType: 'status', cellKind: 'tag', stretch: 'none' },
  { key: 'health_status', label: '健康检查', valueType: 'status', cellKind: 'tag', stretch: 'none' },
  { key: 'health_state', label: '健康判定', valueType: 'status', cellKind: 'tag', stretch: 'none' },
  { key: 'profile_id', label: '只读 Profile', valueType: 'text', stretch: 'normal' },
  { key: 'message', label: '说明', valueType: 'text', stretch: 'priority' },
]
const batchClassificationColumns: NcTableColumn<DeviceClassificationBatchResult>[] = [
  { key: 'device_name', label: '设备', valueType: 'name', stretch: 'priority' },
  { key: 'success', label: '结果', valueType: 'status', cellKind: 'tag', stretch: 'none' },
  { key: 'message', label: '说明', valueType: 'text', stretch: 'priority' },
]
const DEVICE_CREATE_DEFAULTS = { work_scope_status: 'included' as const }
const writeForm = reactive<DeviceWriteRequest>({ name: '', primary_address: '', device_vendor: 'H3C', device_type: 'SW', device_role: 'SW', device_category: 'NETWORK', device_subcategory: 'SWITCH', ...DEVICE_CREATE_DEFAULTS, work_scope_reason: '', ssh_enabled: true, ssh_port: 22, telnet_enabled: false, telnet_port: 23, snmp_enabled: true, snmp_v2c_enabled: true, snmp_port: 161 })
const writeVendor = computed(() => catalogVendors.value.find((vendor) => vendor.value === writeForm.device_vendor))
const writeCategoryOptions = computed(() => writeVendor.value?.categories ?? [])
const writeCategory = computed(() => writeCategoryOptions.value.find((category) => category.code === writeForm.device_category))
const writeSubcategoryOptions = computed(() => writeCategory.value?.subcategories ?? [])
const writeSubcategory = computed(() => writeSubcategoryOptions.value.find((subcategory) => subcategory.code === writeForm.device_subcategory))
const writeRoleOptions = computed(() => writeSubcategory.value?.device_roles ?? [])
const writeCascadeOptions = computed(() => catalogVendors.value.map((vendor) => ({
  value: vendor.value,
  label: vendor.label,
  children: vendor.categories.map((category) => ({
    value: category.code,
    label: category.label,
    children: category.subcategories.map((subcategory) => ({
      value: subcategory.code,
      label: subcategory.label,
      disabled: !subcategory.device_roles.length,
    })),
  })),
})))
const writeClassificationPath = computed<string[]>({
  get: () => {
    if (!writeVendor.value) return []
    const path = [writeVendor.value.value]
    if (!writeCategory.value) return path
    path.push(writeCategory.value.code)
    if (writeSubcategory.value) path.push(writeSubcategory.value.code)
    return path
  },
  set: (value) => {
    const [vendorValue = 'Other', categoryCode = '', subcategoryCode = ''] = Array.isArray(value) ? value : []
    const vendor = catalogVendors.value.find((item) => item.value === vendorValue)
    const category = vendor?.categories.find((item) => item.code === categoryCode)
    const subcategory = category?.subcategories.find((item) => item.code === subcategoryCode)
    writeForm.device_vendor = vendor?.value ?? 'Other'
    writeForm.device_category = category?.code ?? ''
    writeForm.device_subcategory = subcategory?.code ?? ''
    const roles = subcategory?.device_roles ?? []
    const currentRole = String(writeForm.device_role || writeForm.device_type || '')
    const nextRole = roles.includes(currentRole) ? currentRole : (roles[0] ?? 'Other')
    writeForm.device_role = nextRole
    writeForm.device_type = nextRole
  },
})
const filteredImportRows = computed(() => {
  const rows = importPreview.value?.rows || []
  return importActionFilter.value === 'ALL'
    ? rows
    : rows.filter((row) => row.action === importActionFilter.value)
})
const secretClears = reactive<Record<DeviceSecretField, boolean>>({
  ssh_password: false,
  telnet_password: false,
  tunnel1_password: false,
  tunnel2_password: false,
  snmp_ro_community: false,
})
const secretVisible = reactive<Record<DeviceSecretField, boolean>>({
  ssh_password: false,
  telnet_password: false,
  tunnel1_password: false,
  tunnel2_password: false,
  snmp_ro_community: false,
})
const secretRevealLoading = reactive<Record<DeviceSecretField, boolean>>({
  ssh_password: false,
  telnet_password: false,
  tunnel1_password: false,
  tunnel2_password: false,
  snmp_ro_community: false,
})
let editLoadGeneration = 0
let editProfileAbortController: AbortController | null = null
let componentActive = true
const pollingConsumer = 'device-management-view'


const isEmpty = computed(() => !loading.value && !error.value && pageData.value.items.length === 0)
const activeTaskStatuses = new Set<TaskStatus>(['PENDING', 'STARTING', 'RUNNING', 'STOPPING', 'CREATED', 'QUEUED'])
const connectionTestTerminalStatuses = new Set<TaskStatus>(['COMPLETED', 'FAILED', 'CANCELLED', 'ABORTED', 'STOPPED'])
const publicDeviceTasks = computed(() => (taskStore.tasks as DevicePublicTask[]).filter((task) => (
  task.module === 'devices'
  || task.owner === 'web_device_management'
  || task.type.startsWith('device_')
)))
const csvExportActive = computed(() => csvExportSubmitting.value || userSelectedExport.hasActiveExportAction('devices.csv'))
const templateExportActive = computed(() => templateExportSubmitting.value || userSelectedExport.hasActiveExportAction('devices.template'))
const latestDeviceTask = computed(() => {
  const submittedId = lastSubmittedTask.value?.task_id
  return (submittedId && publicDeviceTasks.value.find((task) => task.id === submittedId))
    || publicDeviceTasks.value[0]
    || null
})
const writeTestActive = computed(() => {
  const taskId = writeConnectionTest.value?.task_id
  const task = taskId ? publicDeviceTasks.value.find((item) => item.id === taskId) : null
  if (task) return activeTaskStatuses.has(task.status)
  return Boolean(writeConnectionTest.value && activeTaskStatuses.has(writeConnectionTest.value.task_status as TaskStatus))
})
const availableWriteTestProtocols = computed<DeviceConnectionProtocol[]>(() => {
  const protocols: DeviceConnectionProtocol[] = []
  if (writeForm.ssh_enabled) protocols.push('SSH')
  if (writeForm.telnet_enabled) protocols.push('TELNET')
  if (writeForm.snmp_enabled && (writeForm.snmp_v1_enabled || writeForm.snmp_v2c_enabled)) protocols.push('SNMP')
  return protocols
})
const writeConnectionTask = computed(() => {
  const taskId = writeConnectionTest.value?.task_id
  return taskId ? publicDeviceTasks.value.find((item) => item.id === taskId) || null : null
})
const writeConnectionBusy = computed(() => writeConnectionLoading.value || writeTestActive.value)

function hasUsableWriteSecret(field: DeviceSecretField, configured: boolean): boolean {
  if (String(writeForm[field] || '').length > 0) return true
  return writeMode.value === 'edit' && configured && !secretClears[field]
}

const writeConnectionDisabledReason = computed(() => {
  if (!isFeatureEnabled('capability.devices.form_connection_test')) return '当前版本未启用表单连接测试'
  if (!isFeatureEnabled('capability.devices.write')) return '设备管理写操作未启用'
  if (editingProfileLoading.value) return '编辑信息仍在加载，请稍候'
  if (writeConnectionBusy.value) return '连接测试正在执行'
  const protocol = writeTestProtocol.value
  if (!availableWriteTestProtocols.value.includes(protocol)) return `请先启用 ${protocol}`
  if (!writeForm.primary_address.trim() && !String(writeForm.backup_address || '').trim()) return '请输入主用地址或备用地址'
  const port = protocol === 'SSH' ? writeForm.ssh_port : protocol === 'TELNET' ? writeForm.telnet_port : writeForm.snmp_port
  if (!Number.isInteger(Number(port)) || Number(port) < 1 || Number(port) > 65535) return `请输入有效的 ${protocol} 端口`
  if (protocol === 'SSH') {
    if (!String(writeForm.ssh_username || '').trim()) return '请输入 SSH 用户名'
    if (!hasUsableWriteSecret('ssh_password', Boolean(detail.value?.ssh_secret_configured))) return '请输入 SSH 密码（缺少认证信息）'
  } else if (protocol === 'TELNET') {
    if (!String(writeForm.telnet_username || '').trim()) return '请输入 Telnet 用户名'
    if (!hasUsableWriteSecret('telnet_password', Boolean(detail.value?.telnet_secret_configured))) return '请输入 Telnet 密码（缺少认证信息）'
  } else if (!hasUsableWriteSecret('snmp_ro_community', Boolean(detail.value?.snmp_ro_secret_configured))) {
    return '请输入 SNMP 只读团体字'
  }
  if (protocol === 'SSH' || protocol === 'TELNET') {
    for (const [prefix, label] of [['tunnel1', '第一跳'], ['tunnel2', '第二跳']] as const) {
      if (!String(writeForm[`${prefix}_host`] || '').trim()) continue
      if (!String(writeForm[`${prefix}_username`] || '').trim()) return `请输入 SSH 隧道${label}用户名`
      if (!hasUsableWriteSecret(`${prefix}_password`, Boolean(detail.value?.[`${prefix}_secret_configured`]))) return `请输入 SSH 隧道${label}密码`
    }
  }
  return ''
})

watch(
  () => {
    const task = writeConnectionTask.value
    return task && ['COMPLETED', 'FAILED', 'CANCELLED'].includes(task.status)
      ? `${task.id}:${task.status}:${task.updated_time}`
      : ''
  },
  async (terminalKey) => {
    if (!terminalKey) return
    const taskId = terminalKey.split(':', 1)[0]
    try {
      const result = await getDeviceConnectionTest(taskId)
      if (writeConnectionTest.value?.task_id !== taskId) return
      writeConnectionTest.value = result
      if (result.success === true) ElMessage.success(result.safe_message || 'SSH 连接成功')
      else if (result.task_status === 'CANCELLED') ElMessage.warning('连接测试已取消')
      else ElMessage.error(result.safe_message || result.message || 'SSH 连接失败')
    } catch (cause) {
      if (writeConnectionTest.value?.task_id === taskId) ElMessage.error(errorMessage(cause, '连接测试结果读取失败'))
    }
  },
)
watch(
  () => publicDeviceTasks.value.filter((task) => importTaskIds.value.includes(task.id) && connectionTestTerminalStatuses.has(task.status)).map((task) => task.id).sort().join('|'),
  (terminalKey) => {
    if (!terminalKey) return
    const terminalIds = new Set(terminalKey.split('|'))
    importTaskIds.value = importTaskIds.value.filter((id) => !terminalIds.has(id))
    void loadDevices(false, true)
  },
)
const desktopHost = computed(() => getRuntimeConfig().hostType === 'electron')

watch(
  () => JSON.stringify(publicDeviceTasks.value.map((task) => [
    task.id,
    task.status,
    task.artifact_download?.artifact_id || '',
  ]).sort(([left], [right]) => left.localeCompare(right))),
  () => {
    const currentTasks = publicDeviceTasks.value
    const submittedTaskId = lastSubmittedTask.value?.task_id || ''
    if (!deviceTaskSnapshotInitialized) {
      deviceTaskSnapshotInitialized = true
      currentTasks.forEach((task) => {
        const artifactId = task.artifact_download?.artifact_id || ''
        deviceTaskArtifactIds.set(task.id, artifactId)
        if (task.id === submittedTaskId && artifactId) showDeviceArtifactNotification(task)
      })
      return
    }
    currentTasks.forEach((task) => {
      const artifactId = task.artifact_download?.artifact_id || ''
      const previousArtifactId = deviceTaskArtifactIds.get(task.id) || ''
      if (artifactId && artifactId !== previousArtifactId) {
        showDeviceArtifactNotification(task)
      }
      deviceTaskArtifactIds.set(task.id, artifactId)
    })
    for (const taskId of deviceTaskArtifactIds.keys()) {
      if (!currentTasks.some((task) => task.id === taskId)) deviceTaskArtifactIds.delete(taskId)
    }
  },
)

const batchRefreshProgressText = computed(() => {
  const current = batchRefresh.value
  if (!current) return ''
  const summary = current.summary
  const finished = summary.completed + summary.partial_success + summary.failed + summary.cancelled + summary.rejected + summary.skipped
  if (!current.terminal) {
    return `正在更新 ${finished}/${summary.total} 台设备（运行中 ${summary.running}，成功 ${summary.completed}，部分成功 ${summary.partial_success}，失败 ${summary.failed}，跳过 ${summary.skipped}）`
  }
  return `批量更新完成：成功 ${summary.completed}，部分成功 ${summary.partial_success}，失败 ${summary.failed}，跳过 ${summary.skipped}，取消 ${summary.cancelled}`
})

const filterReloadKey = computed(() => JSON.stringify({
  search: filters.search,
  group_values: filters.group_values,
  vendor_values: filters.vendor_values,
  device_type_values: filters.device_type_values,
  device_category_values: filters.device_category_values,
  device_subcategory_values: filters.device_subcategory_values,
  connection_status_values: filters.connection_status_values,
  project_phase_values: filters.project_phase_values,
  work_scope_status_values: filters.work_scope_status_values,
  debugging_status_values: filters.debugging_status_values,
  sort_by: filters.sort_by,
  sort_order: filters.sort_order,
}))

watch(filters, (state) => {
  if (!queryStateReady || !activeSiteId.value) return
  queryStore.save(activeSiteId.value, state)
}, { deep: true })
watch([filters, selectedUuids, contextDeviceId, contextMode], () => {
  if (!queryStateReady || !activeSiteId.value) return
  saveDeviceTabState(activeSiteId.value, workspaceTabId, {
    filters,
    selectedUuids: selectedUuids.value,
    detailUuid: contextMode.value === 'closed' ? '' : contextDeviceId.value,
  })
}, { deep: true })
watch(filterReloadKey, () => {
  if (!queryStateReady || !activeSiteId.value || suppressFilterReload) return
  scheduleFilterReload()
}, { flush: 'sync' })

function selectSidebarGroups(groups: string[]): void {
  if (filterDebounceTimer !== null) {
    clearTimeout(filterDebounceTimer)
    filterDebounceTimer = null
  }
  suppressFilterReload = true
  filters.group_values = groups
  suppressFilterReload = false
  void loadDevices(true)
}

onMounted(async () => {
  window.addEventListener(SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
  stopObservingDeviceInventory = observeDeviceInventoryChanged(handleDeviceInventoryChanged)
  taskStore.acquirePolling(pollingConsumer)
  await initializeSiteContext()
  if (componentActive && !viewDeactivated && route.query.action === 'create') {
    openCreate()
    const query = { ...route.query }
    delete query.action
    await router.replace({ query })
  }
})

watch(() => route.query.action, async (action) => {
  if (route.name !== 'device-management' || action !== 'manage-groups') return
  if (isFeatureEnabled('capability.devices.write')) groupVisible.value = true
  const query = { ...route.query }
  delete query.action
  await router.replace({ query })
}, { immediate: true })

function cancelDeviceListRequests(): void {
  deviceRequestGeneration++
  deviceListController?.abort()
  deviceListController = undefined
  if (filterDebounceTimer !== null) {
    clearTimeout(filterDebounceTimer)
    filterDebounceTimer = null
  }
}

onActivated(() => {
  if (!viewDeactivated) return
  viewDeactivated = false
  taskStore.acquirePolling(pollingConsumer)
  if (queryStateReady) void loadDevices()
  else void initializeSiteContext()
})

onDeactivated(() => {
  viewDeactivated = true
  siteContextGeneration++
  cancelDeviceListRequests()
  taskStore.releasePolling(pollingConsumer)
})

onBeforeUnmount(() => {
  componentActive = false
  cancelDeviceListRequests()
  artifactNotificationHandle?.close()
  artifactNotificationHandle = null
  stopBatchRefreshPolling(true)
  stopConnectionHealthCheckPolling()
  clearEditingProfileState()
  savedArtifactCapability.value = ''
  taskStore.releasePolling(pollingConsumer)
  window.removeEventListener(SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
  stopObservingDeviceInventory?.()
  stopObservingDeviceInventory = undefined
})

async function initializeSiteContext(committedSiteId = ''): Promise<void> {
  const generation = ++siteContextGeneration
  let nextSiteId = committedSiteId
  if (!nextSiteId) {
    try {
      nextSiteId = String((await getActiveSite()).site_id || '').trim()
    } catch {
      // Older or temporarily unavailable backends still expose the site in the list response.
    }
  }
  if (!componentActive || viewDeactivated || generation !== siteContextGeneration) return
  if (!nextSiteId) {
    await loadDevices()
    nextSiteId = String(pageData.value.site_name || '').trim() || 'active-site'
  }
  if (!componentActive || viewDeactivated || generation !== siteContextGeneration) return
  activeSiteId.value = nextSiteId
  suppressFilterReload = true
  const defaults = queryStore.activateSite(nextSiteId)
  const savedTab = readDeviceTabState(nextSiteId, workspaceTabId)
  Object.assign(filters, savedTab?.filters ?? defaults)
  filters.project_phase_values = []
  filters.work_scope_status_values = ['included']
  filters.debugging_status_values = []
  filters.sort_by = 'default'
  filters.sort_order = 'asc'
  if (savedTab) {
    selectedUuids.value = savedTab.selectedUuids
    contextDeviceId.value = savedTab.detailUuid
    contextMode.value = savedTab.detailUuid ? 'open' : 'closed'
  }
  suppressFilterReload = false
  queryStateReady = true
  await loadDevices(false, Boolean(savedTab))
}

function handleSiteContextChanged(event: Event): void {
  deviceOperationSiteGeneration++
  stopBatchRefreshPolling(true)
  batchRefreshSubmitting.value = false
  batchRefreshTargetCount.value = 0
  batchRefresh.value = null
  batchRefreshDetailsVisible.value = false
  stopConnectionHealthCheckPolling()
  connectionHealthCheck.value = null
  connectionHealthCheckVisible.value = false
  connectionHealthCheckSubmitting.value = false
  batchClassificationResults.value = null
  batchClassificationVisible.value = false
  batchClassificationLoading.value = false
  groupAssignVisible.value = false
  contextDeviceId.value = ''
  contextMode.value = 'closed'
  siteContextGeneration++
  cancelDeviceListRequests()
  hasLoaded.value = false
  error.value = ''
  loading.value = true
  pageData.value = emptyPage()
  groupCounts.value = []
  groupTotals.value = null
  importTaskIds.value = []
  queryStateReady = false
  selectedUuids.value = []
  const context = (event as CustomEvent<{ siteId?: string } | null>).detail
  if (!viewDeactivated) void initializeSiteContext(context?.siteId)
}

function handleDeviceInventoryChanged(detail: { siteId: string; deletedDeviceUuids?: string[]; updatedDeviceUuids?: string[] }): void {
  if (!detail || detail.siteId !== activeSiteId.value) return
  const deleted = new Set(detail.deletedDeviceUuids ?? [])
  const updated = detail.updatedDeviceUuids ?? []
  if (!deleted.size && !updated.length) return
  cancelDeviceListRequests()
  if (deleted.size) {
    pageData.value = {
      ...pageData.value,
      items: pageData.value.items.filter(row => !deleted.has(row.device_uuid)),
      total: Math.max(0, pageData.value.total - pageData.value.items.filter(row => deleted.has(row.device_uuid)).length),
    }
    selectedUuids.value = selectedUuids.value.filter(uuid => !deleted.has(uuid))
    deviceTable.value?.clearSelection()
    if (deleted.has(contextDeviceId.value)) {
      contextDeviceId.value = ''
      contextMode.value = 'closed'
    }
  }
  if (!viewDeactivated) void loadDevices(true, Boolean(updated.length))
}

async function loadDevices(resetPage = false, preserveSelection = false): Promise<void> {
  if (!componentActive || viewDeactivated) return
  if (resetPage) filters.page = 1
  deviceListController?.abort()
  const controller = new AbortController()
  deviceListController = controller
  const generation = ++deviceRequestGeneration
  const preservedUuids = preserveSelection ? new Set(selectedUuids.value) : new Set<string>()
  loading.value = true
  error.value = ''
  try {
    const [nextPage, nextGroups, nextTotals] = await Promise.all([listDevices({
      search: filters.search,
      group_values: filters.group_values,
      device_type_values: filters.device_type_values,
      device_category_values: filters.device_category_values,
      device_subcategory_values: filters.device_subcategory_values,
      vendor_values: filters.vendor_values,
      connection_status_values: filters.connection_status_values,
      project_phase_values: filters.project_phase_values,
      work_scope_status_values: filters.work_scope_status_values,
      debugging_status_values: filters.debugging_status_values,
      project_phase: 'all',
      work_scope_status: 'all',
      page: filters.page,
      page_size: filters.page_size,
      sort_by: filters.sort_by,
      sort_order: filters.sort_order,
    }, controller.signal), listDeviceGroups(controller.signal).catch(() => null), getDeviceGroupTotals(controller.signal).catch(() => null)])
    if (!componentActive || generation !== deviceRequestGeneration) return
    hasLoaded.value = true
    pageData.value = nextPage
    groupCounts.value = nextGroups ?? []
    groupTotals.value = nextTotals
    filters.page = pageData.value.page
    await nextTick()
    if (!componentActive || generation !== deviceRequestGeneration) return
    deviceTable.value?.clearSelection()
    if (preserveSelection) {
      const rows = pageData.value.items.filter((item) => preservedUuids.has(item.device_uuid))
      rows.forEach((row) => deviceTable.value?.toggleRowSelection(row, true))
      selectedUuids.value = rows.map((row) => row.device_uuid)
    } else {
      selectedUuids.value = []
    }
  } catch (cause) {
    if (!componentActive || generation !== deviceRequestGeneration) return
    error.value = deviceListErrorMessage(cause)
    hasLoaded.value = false
    pageData.value = emptyPage()
    groupCounts.value = []
    groupTotals.value = null
  } finally {
    if (generation === deviceRequestGeneration) {
      deviceListController = undefined
      loading.value = false
    }
  }
}

function scheduleFilterReload(resetPage = true): void {
  if (filterDebounceTimer !== null) clearTimeout(filterDebounceTimer)
  filterDebounceTimer = setTimeout(() => {
    filterDebounceTimer = null
    void loadDevices(resetPage)
  }, 280)
}

function openDetail(item: DeviceListItem): void {
  void router.push({ name: 'device-detail', params: { deviceId: item.device_uuid } })
}

function clearEditingProfileState(): void {
  editLoadGeneration += 1
  editProfileAbortController?.abort()
  editProfileAbortController = null
  editingDeviceUuid.value = ''
  editingProfileLoading.value = false
  detail.value = null
}

async function openTaskWindow(
  task: DevicePublicTask | null = latestDeviceTask.value,
  fallbackTaskId = '',
  notifyFailure = true,
): Promise<boolean> {
  const taskId = task?.id || fallbackTaskId
  const context = {
    ...(taskId ? { taskId } : {}),
    module: 'devices' as const,
    ...(task?.status ? { status: task.status } : {}),
  }
  const bridge = window.netconsoleDesktop as (typeof window.netconsoleDesktop & Partial<DeviceTaskWindowBridge>) | undefined
  if (bridge?.openTaskWindow) {
    const result = await bridge.openTaskWindow(context)
    if (!result.success && notifyFailure) ElMessage.error(result.error || '任务中心打开失败')
    return result.success
  }
  await router.push({ name: 'tasks', query: { module: 'devices', ...(taskId ? { task_id: taskId } : {}) } })
  return true
}

async function presentTasks(
  tasks: DeviceTaskReference[],
  message: string,
  openWindow = true,
): Promise<void> {
  const task = tasks[0]
  if (!task) return
  lastSubmittedTask.value = task
  savedArtifactCapability.value = ''
  let taskStoreRefreshed = true
  try {
    await taskStore.refresh()
  } catch {
    taskStoreRefreshed = false
  }
  const publicTask = publicDeviceTasks.value.find((item) => item.id === task.task_id)
  let taskWindowOpened = true
  if (openWindow) {
    try {
      taskWindowOpened = await openTaskWindow(publicTask || null, task.task_id, false)
    } catch {
      taskWindowOpened = false
    }
  }
  if (taskStoreRefreshed && taskWindowOpened) {
    ElMessage.success(message)
    return
  }
  const failedSteps = [
    !taskStoreRefreshed ? '任务状态刷新失败' : '',
    !taskWindowOpened ? '任务中心打开失败' : '',
  ].filter(Boolean).join('；')
  ElMessage.warning(`任务已提交，但${failedSteps}`)
}

function deviceTaskById(taskId = ''): DevicePublicTask | null {
  if (!taskId) return latestDeviceTask.value
  return publicDeviceTasks.value.find((task) => task.id === taskId)
    || (latestDeviceTask.value?.id === taskId ? latestDeviceTask.value : null)
}

function deviceArtifactLabel(task: DevicePublicTask): string {
  const action = userSelectedExport.bindingForTask(task.id)?.action
  if (action === 'devices.template' || task.type.includes('template')) return '设备导入模板'
  if (action === 'devices.csv' || task.type.includes('device_csv')) return '设备表格'
  if (action === 'devices.diagnostics' || task.type.includes('diagnostic')) return '设备诊断信息'
  if (action === 'devices.securecrt' || task.type.includes('securecrt')) return 'SecureCRT 会话'
  return task.name || '设备任务文件'
}

function deviceArtifactNotificationDescription(task: DevicePublicTask): string {
  const label = deviceArtifactLabel(task)
  const siteName = pageData.value.site_name || task.site_name || '当前局点'
  return `${label} · ${siteName} · ${label}生成完成`
}

function deviceArtifactActionLabel(taskId: string): string {
  const state = userSelectedExport.bindingForTask(taskId)?.state
  if (state === 'save_failed') return '重新保存'
  if (state === 'saved') return '再次另存为'
  return '另存 Artifact'
}

function showDeviceArtifactNotification(task: DevicePublicTask): void {
  const artifact = task.artifact_download
  if (!artifact) return
  const description = deviceArtifactNotificationDescription(task)
  artifactNotificationHandle?.close()
  artifactNotificationHandle = ElNotification({
    title: '设备任务文件已生成',
    type: userSelectedExport.bindingForTask(task.id)?.state === 'save_failed' ? 'warning' : 'success',
    duration: 0,
    showClose: true,
    message: h('div', {
      class: 'device-task-notification',
      'data-testid': `device-task-notification-${task.id}`,
      'data-description': description,
      style: { display: 'grid', gap: '8px', minWidth: '240px' },
    }, [
      h('div', description),
      h('div', {
        class: 'device-task-notification-actions',
        style: { display: 'flex', flexWrap: 'wrap', gap: '4px' },
      }, [
        h(ElButton, {
          link: true,
          type: 'primary',
          'data-testid': `device-task-save-${task.id}`,
          onClick: () => {
            artifactNotificationHandle?.close()
            void downloadLatestArtifact(task.id)
          },
        }, { default: () => deviceArtifactActionLabel(task.id) }),
        ...(desktopHost.value
          ? [
              h(ElButton, {
                link: true,
                type: 'primary',
                'data-testid': `device-task-open-${task.id}`,
                onClick: () => void useSavedArtifact(false, task.id),
              }, { default: () => '打开文件' }),
              h(ElButton, {
                link: true,
                type: 'primary',
                'data-testid': `device-task-reveal-${task.id}`,
                onClick: () => void useSavedArtifact(true, task.id),
              }, { default: () => '所在目录' }),
            ]
          : []),
      ]),
    ]),
  })
}

async function downloadLatestArtifact(taskId = ''): Promise<void> {
  const latestTask = deviceTaskById(taskId)
  const artifact = latestTask?.artifact_download
  if (!artifact) return
  const pending = userSelectedExport.bindingForTask(latestTask.id)
  if (pending) {
    if (['save_failed', 'saved', 'browser_started'].includes(pending.state)) {
      await userSelectedExport.retryArtifactSave(pending.taskId)
    } else {
      await userSelectedExport.saveReadyArtifact(pending.taskId, artifact)
    }
    return
  }
  const templateArtifact = latestTask.type.includes('template_csv')
  savedArtifactCapability.value = ''
  const result = await downloadBackendResource({
    apiPath: artifact.api_path,
    query: { ...artifact.query },
    suggestedName: artifact.display_name,
    ...(artifact.size_bytes >= 0 && /^[0-9a-f]{64}$/i.test(artifact.sha256 || '')
      ? {
          expectedSizeBytes: artifact.size_bytes,
          expectedSha256: artifact.sha256,
        }
      : {}),
  })
  if (result.status === 'failed') ElMessage.error(result.error || 'Artifact 下载失败')
  else if (result.status === 'cancelled') ElMessage.warning(
    templateArtifact
      ? '设备导入模板已生成，但尚未保存到本地。'
      : '设备表格已生成，但尚未保存到本地。',
  )
  else if (result.status === 'started') ElMessage.info('文件已交由浏览器下载，请在浏览器下载记录中查看。')
  const capabilityId = result.status === 'saved'
    && 'capabilityId' in result
    && typeof result.capabilityId === 'string'
    ? result.capabilityId
    : ''
  if (capabilityId) {
    savedArtifactCapability.value = capabilityId
    ElMessage.success('Artifact 已保存')
  }
}

async function useSavedArtifact(reveal: boolean, taskId = ''): Promise<void> {
  if (!desktopHost.value) return
  const targetTask = deviceTaskById(taskId)
  const capabilityId = targetTask
    ? userSelectedExport.bindingForTask(targetTask.id)?.capabilityId
      || (targetTask.id === latestDeviceTask.value?.id ? savedArtifactCapability.value : '')
    : ''
  if (!capabilityId) {
    ElMessage.info('文件尚未保存到本地')
    return
  }
  const result = reveal
    ? await getPlatformAdapter().showItemInFolder(capabilityId)
    : await getPlatformAdapter().openPath(capabilityId)
  if (!result.success) {
    ElMessage.error(result.error || (reveal ? '定位文件失败' : '打开文件失败'))
  }
}

function currentDeviceWriteValues(): DeviceWriteRequest | null {
  if (!detail.value) return null
  const profile = detail.value
  return {
    name: profile.name,
    system_name: profile.system_name,
    location: profile.location,
    group_id: profile.group_id,
    device_vendor: profile.device_vendor,
    device_type: profile.device_type,
    device_role: profile.device_role,
    device_category: profile.device_category === 'UNCLASSIFIED' ? '' : profile.device_category,
    device_subcategory: profile.device_subcategory === 'UNCLASSIFIED' ? '' : profile.device_subcategory,
    work_scope_status: profile.work_scope_status,
    work_scope_reason: profile.work_scope_reason,
    primary_address: profile.primary_address,
    backup_address: profile.backup_address,
    ssh_enabled: profile.ssh_enabled ?? false,
    ssh_port: profile.ssh_port ?? 22,
    ssh_username: profile.ssh_username,
    ssh_password: '',
    telnet_enabled: profile.telnet_enabled ?? false,
    telnet_port: profile.telnet_port ?? 23,
    telnet_username: profile.telnet_username,
    telnet_password: '',
    tunnel_enabled: profile.tunnel_enabled,
    tunnel1_enabled: profile.tunnel1_enabled,
    tunnel1_host: profile.tunnel1_host,
    tunnel1_port: profile.tunnel1_port ?? 22,
    tunnel1_username: profile.tunnel1_username,
    tunnel1_password: '',
    tunnel2_enabled: profile.tunnel2_enabled,
    tunnel2_host: profile.tunnel2_host,
    tunnel2_port: profile.tunnel2_port ?? 22,
    tunnel2_username: profile.tunnel2_username,
    tunnel2_password: '',
    snmp_enabled: profile.snmp_enabled ?? false,
    snmp_v1_enabled: profile.snmp_v1_enabled,
    snmp_v2c_enabled: profile.snmp_v2c_enabled,
    snmp_port: profile.snmp_port ?? 161,
    snmp_ro_community: '',
    snmp_timeout_ms: profile.snmp_timeout_ms,
    snmp_retries: profile.snmp_retries,
    https_port: profile.https_port,
    remark: profile.remark,
  }
}

function onWriteRoleChange(): void {
  writeForm.device_type = writeForm.device_role
  if (writeForm.device_role === 'FIT-AP') {
    writeForm.ssh_enabled = false
    writeForm.telnet_enabled = true
  }
}

function onSelectionChange(rows: DeviceListItem[]): void {
  selectedUuids.value = rows.map((row) => row.device_uuid)
}

function clearSelection(): void {
  deviceTable.value?.clearSelection()
}

function invertSelection(): void {
  const selected = new Set(selectedUuids.value)
  for (const row of pageData.value.items) {
    deviceTable.value?.toggleRowSelection(row, !selected.has(row.device_uuid))
  }
}

const deviceContextMenuItems = computed<NcDataTableContextMenuItem<DeviceListItem>[]>(() => [
  { key: 'detail', label: t('nav.device-archives', '设备档案'), action: ({ row }) => openDetail(row) },
  {
    key: 'set-work-scope-status',
    label: '设置当前工作状态',
    action: ({ row }) => openClassificationDialog([row.device_uuid]),
    disabled: !isFeatureEnabled('capability.devices.write'),
  },
  {
    key: 'edit',
    label: '编辑',
    action: ({ row }) => editRow(row),
    disabled: !isFeatureEnabled('capability.devices.write'),
  },
  {
    key: 'duplicate',
    label: '复制设备',
    action: ({ row }) => duplicateRow(row),
    disabled: !isFeatureEnabled('capability.devices.write'),
  },
  {
    key: 'internal-console',
    label: '内置控制台',
    action: ({ row }) => openInternalConsole(row),
    disabled: !isFeatureEnabled('module.console'),
  },
  {
    key: 'file-manager',
    label: '文件管理',
    action: ({ row }) => openDeviceFileManager(row.device_uuid),
    visible: ({ row }) => row.capabilities.ssh && row.work_scope_status === 'included' && isFeatureEnabled('capability.file_management.remote'),
  },
  {
    key: 'external-terminal',
    label: '外部终端',
    action: ({ row }) => requestTerminal(row.device_uuid),
    disabled: !desktopHost.value || !isFeatureEnabled('capability.devices.desktop_actions'),
  },
  {
    key: 'delete-device-check-optics',
    label: '检查光模块历史后删除',
    action: ({ row }) => void deleteDeviceRows([row], true),
    disabled: deleteSubmitting.value || !isFeatureEnabled('capability.devices.write'),
    danger: true,
    separatorBefore: true,
  },
  {
    key: 'delete-device',
    label: '永久删除设备',
    action: ({ row }) => deleteRow(row),
    disabled: deleteSubmitting.value || !isFeatureEnabled('capability.devices.write'),
    danger: true,
  },
])

async function editSelected(): Promise<void> {
  const row = pageData.value.items.find((item) => item.device_uuid === selectedUuids.value[0])
  if (row) await editRow(row)
}

function openInternalConsole(device?: DeviceListItem): void {
  const target = device ?? pageData.value.items.find(row => row.device_uuid === selectedUuids.value[0])
  if (!target) return
  void openDeviceConsoleTab({
    deviceUuid: target.device_uuid,
    deviceName: target.name,
    primaryAddress: target.primary_address,
  })
}

function openDeviceFileManager(deviceUuid: string): void {
  void router.push({ name: 'device-file-manager', query: { device_uuid: deviceUuid, view: 'sftp' } })
}

function openCreate(): void {
  clearEditingProfileState()
  writeMode.value = 'create'
  resetSecretClears()
  Object.assign(writeForm, {
    name: '', system_name: '', location: '', group_id: null, device_vendor: 'H3C', device_type: 'SW', device_role: 'SW', device_category: 'NETWORK', device_subcategory: 'SWITCH', ...DEVICE_CREATE_DEFAULTS, work_scope_reason: '', primary_address: '', backup_address: '',
    ssh_enabled: true, ssh_port: 22, ssh_username: '', ssh_password: '', telnet_enabled: false, telnet_port: 23, telnet_username: '', telnet_password: '',
    tunnel_enabled: false, tunnel1_enabled: false, tunnel1_host: '', tunnel1_port: 22, tunnel1_username: '', tunnel1_password: '', tunnel2_enabled: false, tunnel2_host: '', tunnel2_port: 22, tunnel2_username: '', tunnel2_password: '',
    snmp_enabled: true, snmp_v1_enabled: false, snmp_v2c_enabled: true, snmp_port: 161, snmp_ro_community: '', snmp_timeout_ms: 2000, snmp_retries: 1,
    https_port: null, remark: '',
  })
  resetWriteConnectionTest()
  writeVisible.value = true
}

function openEditForm(): void {
  const values = currentDeviceWriteValues()
  if (!values) return
  writeMode.value = 'edit'
  resetSecretClears()
  Object.assign(writeForm, values)
  resetWriteConnectionTest()
  writeVisible.value = true
}

async function openEdit(deviceUuid: string): Promise<void> {
  if (!deviceUuid) return
  editLoadGeneration += 1
  const generation = editLoadGeneration
  editProfileAbortController?.abort()
  const controller = new AbortController()
  editProfileAbortController = controller
  editingDeviceUuid.value = deviceUuid
  editingProfileLoading.value = true
  detail.value = null
  try {
    const profile = await getDeviceEditProfile(deviceUuid, controller.signal)
    if (generation !== editLoadGeneration || controller.signal.aborted || editingDeviceUuid.value !== deviceUuid) return
    detail.value = profile
    openEditForm()
  } catch (cause) {
    if (generation !== editLoadGeneration || controller.signal.aborted) return
    ElMessage.error(errorMessage(cause, '设备编辑信息加载失败'))
  } finally {
    if (generation === editLoadGeneration && editProfileAbortController === controller) {
      editProfileAbortController = null
      editingProfileLoading.value = false
    }
  }
}

function resetWriteConnectionTest(): void {
  writeConnectionTest.value = null
  writeTestProtocol.value = availableWriteTestProtocols.value[0] || 'SSH'
}

function resetSecretClears(): void {
  for (const field of Object.keys(secretClears) as DeviceSecretField[]) secretClears[field] = false
}

function resetSecretVisibility(): void {
  for (const field of Object.keys(secretVisible) as DeviceSecretField[]) {
    secretVisible[field] = false
    secretRevealLoading[field] = false
  }
}

function savedSecretConfigured(field: DeviceSecretField): boolean {
  if (!detail.value) return false
  return Boolean({
    ssh_password: detail.value.ssh_secret_configured,
    telnet_password: detail.value.telnet_secret_configured,
    tunnel1_password: detail.value.tunnel1_secret_configured,
    tunnel2_password: detail.value.tunnel2_secret_configured,
    snmp_ro_community: detail.value.snmp_ro_secret_configured,
  }[field])
}

async function toggleSecretVisibility(field: DeviceSecretField): Promise<void> {
  if (secretVisible[field]) {
    secretVisible[field] = false
    return
  }
  if (
    writeMode.value === 'edit'
    && !String(writeForm[field] || '')
    && savedSecretConfigured(field)
  ) {
    if (!editingDeviceUuid.value || !desktopHost.value) {
      ElMessage.error('仅本机桌面端可以读取已保存凭据')
      return
    }
    secretRevealLoading[field] = true
    try {
      const revealed = await revealDeviceCredential(editingDeviceUuid.value, field)
      if (revealed.credential_field !== field) throw new Error('凭据字段校验失败')
      writeForm[field] = revealed.value
    } catch (cause) {
      ElMessage.error(errorMessage(cause, '读取已保存凭据失败'))
      return
    } finally {
      secretRevealLoading[field] = false
    }
  }
  secretVisible[field] = true
}

function setSecretCleared(field: DeviceSecretField, cleared: boolean): void {
  secretClears[field] = cleared
  if (cleared) {
    writeForm[field] = ''
    secretVisible[field] = false
  }
}

function clearWriteSecrets(): void {
  Object.assign(writeForm, {
    ssh_password: '',
    telnet_password: '',
    tunnel1_password: '',
    tunnel2_password: '',
    snmp_ro_community: '',
  })
  resetSecretClears()
  resetSecretVisibility()
}

function deviceWritePayload(): DeviceWriteRequest {
  const payload: DeviceWriteRequest = { ...writeForm }
  delete payload.station
  delete payload.project_phase
  const clearSecretFields = (Object.keys(secretClears) as DeviceSecretField[]).filter((field) => secretClears[field])
  for (const field of clearSecretFields) delete payload[field]
  if (clearSecretFields.length) payload.clear_secret_fields = clearSecretFields
  else delete payload.clear_secret_fields
  return payload
}

async function testWriteConnection(): Promise<void> {
  const protocols = availableWriteTestProtocols.value
  if (!protocols.length) {
    ElMessage.warning('请先启用 SSH、Telnet 或 SNMP')
    return
  }
  if (!protocols.includes(writeTestProtocol.value)) writeTestProtocol.value = protocols[0]
  const editTargetUuid = writeMode.value === 'edit' ? editingDeviceUuid.value : ''
  if (writeMode.value === 'edit' && editingProfileLoading.value) {
    ElMessage.warning('编辑信息仍在加载，请稍候')
    return
  }
  if (writeMode.value === 'edit' && !editTargetUuid) {
    ElMessage.error('详情编辑目标已失效，请关闭后重新打开')
    return
  }
  if (writeConnectionDisabledReason.value) {
    ElMessage.warning(writeConnectionDisabledReason.value)
    return
  }
  writeConnectionLoading.value = true
  try {
    const result = await startDeviceFormConnectionTest({
      ...deviceWritePayload(),
      protocol: writeTestProtocol.value,
      device_uuid: editTargetUuid || undefined,
    })
    writeConnectionTest.value = result
    lastSubmittedTask.value = {
      task_id: result.task_id,
      task_status: result.task_status,
      action: 'connection_test',
      artifact_id: '',
      available: false,
      sha256: '',
      size_bytes: 0,
      message: result.message,
    }
    try {
      await taskStore.refresh()
      ElMessage.success(`${writeTestProtocol.value} 表单连接测试任务已提交`)
    } catch {
      ElMessage.warning('连接测试任务已提交，但任务状态刷新失败；可使用“打开任务中心”继续查看')
    }
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '表单连接测试任务提交失败'))
  } finally {
    writeConnectionLoading.value = false
  }
}

async function openWriteConnectionTestTask(): Promise<void> {
  const taskId = writeConnectionTest.value?.task_id
  const task = taskId ? publicDeviceTasks.value.find((item) => item.id === taskId) : null
  await openTaskWindow(task || null, taskId || '')
}

function closeWriteDialog(): void {
  clearWriteSecrets()
  clearEditingProfileState()
}

function cancelWriteDialog(): void {
  writeVisible.value = false
  clearWriteSecrets()
}

async function saveWrite(): Promise<void> {
  const editedUuid = writeMode.value === 'edit' ? editingDeviceUuid.value : ''
  if (writeMode.value === 'edit' && editingProfileLoading.value) {
    ElMessage.warning('编辑信息仍在加载，请稍候')
    return
  }
  if (writeMode.value === 'edit' && !editedUuid) {
    ElMessage.error('详情编辑目标已失效，请关闭后重新打开')
    return
  }
  writeLoading.value = true
  try {
    if (writeMode.value === 'create') await createDevice(deviceWritePayload())
    else await updateDevice(editedUuid, deviceWritePayload())
    writeVisible.value = false
    clearWriteSecrets()
    ElMessage.success(writeMode.value === 'create' ? '设备已创建' : '设备已保存')
    await loadDevices(true)
    if (editedUuid) detail.value = null
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '设备保存失败'))
  } finally {
    writeLoading.value = false
  }
}

async function duplicateSelected(): Promise<void> {
  const uuid = selectedUuids.value[0]
  if (!uuid) {
    ElMessage.warning('请先选择设备')
    return
  }
  await duplicateByUuid(uuid)
}

function deleteHistoryCounts(token: DeviceDeleteToken): Partial<DeviceDeleteHistoryCounts> | undefined {
  if (token.history_counts) return token.history_counts
  if (!token.devices?.some(device => device.history_counts)) return undefined
  return token.devices.reduce<Partial<DeviceDeleteHistoryCounts>>((total, device) => {
    for (const key of ['tasks', 'task_logs', 'config_backups', 'config_diffs', 'audit_records', 'other_records', 'shared_tasks', 'shared_task_logs'] as const) {
      total[key] = Number(total[key] || 0) + Number(device.history_counts?.[key] || 0)
    }
    return total
  }, {})
}

function deleteHistoryText(token: DeviceDeleteToken): string {
  const counts = deleteHistoryCounts(token)
  if (!counts) return '关联历史：服务端未返回数量明细；设备专属历史将随设备永久删除。'
  return `将删除：任务 ${counts.tasks || 0}、任务日志 ${counts.task_logs || 0}、配置备份 ${counts.config_backups || 0}、配置差异 ${counts.config_diffs || 0}、审计记录 ${counts.audit_records || 0}、其他关联数据 ${counts.other_records || 0}；共享任务 ${counts.shared_tasks || 0}、共享日志 ${counts.shared_task_logs || 0} 保留`
}

function deletePreviewText(rows: DeviceListItem[], token: DeviceDeleteToken): string {
  if (rows.length === 1) {
    const row = rows[0]!
    return `设备：${row.name || '未命名设备'}\n管理 IP：${row.primary_address || '—'}\n${deleteHistoryText(token)}`
  }
  const names = rows.slice(0, 5).map(row => `${row.name || '未命名设备'}（${row.primary_address || '—'}）`).join('、')
  const remainder = rows.length > 5 ? ` 等 ${rows.length} 台设备` : ''
  return `将永久删除 ${rows.length} 台设备：${names}${remainder}\n${deleteHistoryText(token)}`
}

async function deleteDeviceRows(rows: DeviceListItem[], requireOpticalHistoryRetention = false): Promise<void> {
  if (!rows.length || deleteSubmitting.value) return
  deleteSubmitting.value = true
  try {
    const deviceUuids = rows.map(row => row.device_uuid)
    const token = requireOpticalHistoryRetention
      ? await issueDeviceDeleteToken(deviceUuids, true)
      : await issueDeviceDeleteToken(deviceUuids)
    const accepted = await confirm({
      type: 'DESTRUCTIVE',
      title: requireOpticalHistoryRetention ? '检查光模块历史后删除设备' : rows.length === 1 ? '永久删除设备' : `永久删除 ${rows.length} 台设备`,
      message: deletePreviewText(rows, token),
      detail: requireOpticalHistoryRetention
        ? '如设备档案仍有光模块历史，服务端会阻止删除，不会自动归档。此检查不保护 AC/FIT-AP、配置、任务等其他专属历史；确认后的删除不可撤回。'
        : '设备主体、当前凭据、当前分组关系、运行状态、实时关联及设备专属历史将永久删除；其他设备和共享任务数据保留。',
      notice: '此操作不可恢复；活动任务或删除确认期间关联数据发生变化时，服务端会阻止删除。',
      confirmText: '确认永久删除',
      requireAcknowledgement: true,
      acknowledgementText: '我已了解设备及其专属历史数据将永久删除',
      width: 'min(720px, calc(100vw - 32px))',
    })
    if (!accepted) return
    cancelDeviceListRequests()
    const response = requireOpticalHistoryRetention
      ? await deleteDevices(deviceUuids, token.confirmation_token, true)
      : await deleteDevices(deviceUuids, token.confirmation_token)
    deleteResults.value = deviceDeleteResultRows(rows, response)
    deleteResultsVisible.value = rows.length > 1 || deleteResults.value.some(item => item.status === 'failed')
    notifyDeviceInventoryChanged({ siteId: activeSiteId.value, deletedDeviceUuids: response.device_uuids.length ? response.device_uuids : deviceUuids })
    const failed = deleteResults.value.filter(item => item.status === 'failed').length
    if (failed) ElMessage.warning(`删除完成：成功 ${deleteResults.value.length - failed}，失败 ${failed}`)
    else ElMessage.success(rows.length === 1 ? '设备已永久删除' : `已删除 ${response.deleted} 台设备`)
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '设备删除失败'))
  } finally {
    deleteSubmitting.value = false
  }
}

function deleteRow(row: DeviceListItem): void {
  void deleteDeviceRows([row])
}

function deleteSelected(): void {
  const selected = new Set(selectedUuids.value)
  void deleteDeviceRows(pageData.value.items.filter(row => selected.has(row.device_uuid)))
}

async function duplicateRow(row: DeviceListItem): Promise<void> {
  await duplicateByUuid(row.device_uuid)
}

async function duplicateByUuid(deviceUuid: string): Promise<void> {
  try {
    if (!await confirm({ type: 'WARNING', title: '复制设备', message: '将复制当前设备及其已配置凭据，并清空主地址。复制后请编辑副本填写当前局点内唯一的主地址。', confirmText: '确认复制' })) return
    const result = await duplicateDevice(deviceUuid)
    ElMessage.success('设备已复制，副本主地址已清空')
    await loadDevices(true)
    await openEdit(result.device.device_uuid)
  } catch (cause) {
    if (cause === 'cancel' || cause === 'close') return
    ElMessage.error(errorMessage(cause, '复制设备失败'))
  }
}

async function editRow(row: DeviceListItem): Promise<void> {
  await openEdit(row.device_uuid)
}

function stopConnectionHealthCheckPolling(): void {
  if (connectionHealthCheckPollTimer !== null) {
    clearTimeout(connectionHealthCheckPollTimer)
    connectionHealthCheckPollTimer = null
  }
}

function scheduleConnectionHealthCheckPoll(taskId: string): void {
  stopConnectionHealthCheckPolling()
  connectionHealthCheckPollTimer = setTimeout(() => {
    connectionHealthCheckPollTimer = null
    void pollConnectionHealthCheck(taskId)
  }, 800)
}

async function pollConnectionHealthCheck(taskId: string): Promise<void> {
  if (!componentActive || connectionHealthCheck.value?.task_id !== taskId) return
  try {
    const result = await getDeviceConnectionHealthCheck(taskId)
    if (!componentActive || connectionHealthCheck.value?.task_id !== taskId) return
    connectionHealthCheck.value = result
    connectionHealthCheckSubmitting.value = !result.terminal
    if (result.terminal) {
      stopConnectionHealthCheckPolling()
      await loadDevices(false, true)
    } else {
      scheduleConnectionHealthCheckPoll(taskId)
    }
  } catch (cause) {
    if (!componentActive || connectionHealthCheck.value?.task_id !== taskId) return
    connectionHealthCheckSubmitting.value = false
    stopConnectionHealthCheckPolling()
    ElMessage.error(errorMessage(cause, '测试连接状态读取失败'))
  }
}

async function startSelectedConnectionTests(): Promise<void> {
  if (!selectedUuids.value.length || connectionHealthCheckSubmitting.value) return
  const selected = pageData.value.items.filter((item) => selectedUuids.value.includes(item.device_uuid))
  const blocked = selected.filter((item) => item.credential_status !== 'available')
  if (blocked.length) {
    const first = blocked[0]
    ElMessage.warning(first.credential_message || `${blocked.length} 台设备缺少可用凭据，请先编辑设备重新录入`)
    if (blocked.length === 1) await editRow(first)
    return
  }
  connectionHealthCheckSubmitting.value = true
  connectionHealthCheckVisible.value = true
  connectionHealthCheck.value = null
  stopConnectionHealthCheckPolling()
  const siteGeneration = deviceOperationSiteGeneration
  try {
    const result = await startDeviceConnectionHealthCheck(selectedUuids.value)
    if (!componentActive || siteGeneration !== deviceOperationSiteGeneration) return
    connectionHealthCheck.value = result
    if (result.terminal) connectionHealthCheckSubmitting.value = false
    else scheduleConnectionHealthCheckPoll(result.task_id)
  } catch (cause) {
    if (!componentActive || siteGeneration !== deviceOperationSiteGeneration) return
    connectionHealthCheckSubmitting.value = false
    ElMessage.error(errorMessage(cause, '测试连接任务提交失败'))
  }
}

async function cancelActiveConnectionHealthCheck(): Promise<void> {
  const taskId = connectionHealthCheck.value?.task_id
  if (!taskId || connectionHealthCheck.value?.terminal) return
  try {
    const result = await cancelDeviceConnectionHealthCheck(taskId)
    if (!componentActive || connectionHealthCheck.value?.task_id !== taskId) return
    connectionHealthCheck.value = result
    connectionHealthCheckSubmitting.value = !connectionHealthCheck.value.terminal
    if (!connectionHealthCheck.value.terminal) scheduleConnectionHealthCheckPoll(taskId)
    else stopConnectionHealthCheckPolling()
  } catch (cause) {
    if (!componentActive || connectionHealthCheck.value?.task_id !== taskId) return
    ElMessage.error(errorMessage(cause, '测试连接取消失败'))
  }
}

async function saveGroup(): Promise<void> {
  if (!groupName.value.trim()) return
  try {
    await createDeviceGroup(groupName.value.trim())
    groupName.value = ''
    groupVisible.value = false
    await loadDevices(true)
    ElMessage.success('分组已创建')
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '分组创建失败'))
  }
}

async function renameGroup(groupId: number, currentName: string): Promise<void> {
  const name = window.prompt('请输入新分组名称', currentName)?.trim() || ''
  if (!name || name === currentName) return
  try {
    await renameDeviceGroup(groupId, name)
    await loadDevices(true)
    ElMessage.success('分组已重命名')
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '分组重命名失败'))
  }
}

async function removeGroup(groupId: number, name: string): Promise<void> {
  if (!await confirm({
    type: 'DESTRUCTIVE',
    title: '确认删除设备分组',
    message: `删除分组“${name}”后，组内设备将变为未分组。`,
    confirmText: '确认删除分组',
  })) return
  try {
    await deleteDeviceGroup(groupId)
    filters.group_values = filters.group_values.filter((value) => value !== String(groupId))
    await loadDevices(true)
    ElMessage.success('分组已删除')
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '分组删除失败'))
  }
}

async function saveGroupAssignment(): Promise<void> {
  if (!selectedUuids.value.length) return
  const siteGeneration = deviceOperationSiteGeneration
  try {
    const result = await assignDeviceGroup(selectedUuids.value, groupAssignId.value)
    if (!componentActive || siteGeneration !== deviceOperationSiteGeneration) return
    groupAssignVisible.value = false
    ElMessage.success(`设置分组完成：成功 ${result.success}，失败 ${result.failed}`)
    await loadDevices(true)
  } catch (cause) {
    if (componentActive && siteGeneration === deviceOperationSiteGeneration) {
      ElMessage.error(errorMessage(cause, '设置分组失败'))
    }
  }
}

function openClassificationDialog(targets: string[]): void {
  if (!targets.length) return
  classificationTargetUuids.value = [...targets]
  classificationValue.value = 'included'
  classificationReason.value = ''
  classificationVisible.value = true
}

async function saveClassification(): Promise<void> {
  if (!classificationTargetUuids.value.length) return
  classificationLoading.value = true
  try {
    const payload = { device_uuids: classificationTargetUuids.value, work_scope_status: classificationValue.value as WorkScopeStatus, reason: classificationReason.value }
    const result = await updateDeviceClassification(payload)
    classificationVisible.value = false
    ElMessage.success(`已更新 ${result.updated} 台设备`)
    await loadDevices(true)
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '设备状态设置失败'))
  } finally {
    classificationLoading.value = false
  }
}

const batchClassificationVendorOptions = computed(() => catalogVendors.value.map((vendor) => ({ value: vendor.value, label: vendor.label })))
const batchClassificationCategoryOptions = computed(() => {
  const values = new Map<string, string>()
  catalogVendors.value.forEach((vendor) => vendor.categories.forEach((category) => values.set(category.code, category.label)))
  return [...values.entries()].map(([value, label]) => ({ value, label }))
})
const batchClassificationSubcategoryOptions = computed(() => {
  const values = new Map<string, string>()
  catalogVendors.value.forEach((vendor) => vendor.categories
    .filter((category) => !batchClassificationForm.device_category || category.code === batchClassificationForm.device_category)
    .forEach((category) => category.subcategories.forEach((subcategory) => values.set(subcategory.code, subcategory.label))))
  return [...values.entries()].map(([value, label]) => ({ value, label }))
})

function selectedClassificationValue(field: 'device_vendor' | 'device_category' | 'device_subcategory'): string {
  const values = [...new Set(pageData.value.items
    .filter((item) => batchClassificationTargetUuids.value.includes(item.device_uuid))
    .map((item) => field === 'device_vendor' ? item.device_vendor : field === 'device_category' ? item.device_category : item.device_subcategory)
    .filter(Boolean))]
  return values.length === 1 ? String(values[0]) : values.length > 1 ? '多个值' : '未分类'
}

function openBatchClassificationDialog(targets = selectedUuids.value): void {
  if (!targets.length) return
  batchClassificationTargetUuids.value = [...targets]
  batchClassificationForm.device_vendor = ''
  batchClassificationForm.device_category = ''
  batchClassificationForm.device_subcategory = ''
  batchClassificationResults.value = null
  batchClassificationVisible.value = true
}

async function saveBatchClassification(): Promise<void> {
  if (batchClassificationLoading.value) return
  const siteGeneration = deviceOperationSiteGeneration
  const targetUuids = batchClassificationTargetUuids.value
  const payload: Record<string, unknown> = { device_uuids: targetUuids }
  for (const field of ['device_vendor', 'device_category', 'device_subcategory'] as const) {
    if (batchClassificationForm[field]) payload[field] = batchClassificationForm[field]
  }
  if (Object.keys(payload).length === 1) {
    ElMessage.warning('至少选择一个要修改的分类字段')
    return
  }
  batchClassificationLoading.value = true
  try {
    const result = await updateDeviceClassification(payload as unknown as Parameters<typeof updateDeviceClassification>[0])
    if (!componentActive || siteGeneration !== deviceOperationSiteGeneration) return
    batchClassificationResults.value = result
    await loadDevices(true)
    if (!componentActive || siteGeneration !== deviceOperationSiteGeneration) return
    if (!result.failed) {
      batchClassificationVisible.value = false
      ElMessage.success(`已更新 ${result.updated} 台设备`)
    } else {
      ElMessage.warning(`已更新 ${result.updated} 台，失败 ${result.failed} 台；失败原因已列出`)
    }
  } catch (cause) {
    if (componentActive && siteGeneration === deviceOperationSiteGeneration) {
      ElMessage.error(errorMessage(cause, '批量分类设置失败'))
    }
  } finally {
    if (siteGeneration === deviceOperationSiteGeneration) batchClassificationLoading.value = false
  }
}

async function runImportPreview(): Promise<void> {
  if (!importFile.value) return
  importLoading.value = true
  try {
    importPreview.value = await previewDeviceImport(
      importFile.value,
      importMatchStrategy.value,
      importWriteMode.value,
    )
  } catch (cause) {
    ElMessage.error(errorMessage(cause, 'CSV 预览失败'))
  } finally {
    importLoading.value = false
  }
}

async function confirmImport(): Promise<void> {
  if (!importPreview.value || importPreview.value.has_hard_errors) return
  try {
    const task = await confirmDeviceImport(importPreview.value.preview_token, 'reject')
    importTaskIds.value = [...importTaskIds.value, task.task_id]
    await presentTasks(
      [task],
      importWriteMode.value === 'UPDATE_ONLY' ? '设备批量更新任务已提交' : 'CSV 导入任务已提交',
    )
    closeImportDialog()
  } catch (cause) {
    ElMessage.error(errorMessage(cause, 'CSV 导入失败'))
  }
}

function chooseImportFile(): void {
  if (!importFileInput.value) return
  importFileInput.value.value = ''
  importFileInput.value.click()
}

function openImportDialog(writeMode: DeviceImportWriteMode): void {
  importWriteMode.value = writeMode
  importMatchStrategy.value = 'SITE_PRIMARY_IP'
  importActionFilter.value = 'ALL'
  importPreview.value = null
  importVisible.value = true
}

function invalidateImportPreview(): void {
  importPreview.value = null
}

function onImportFileChange(event: Event): void {
  const input = event.target as HTMLInputElement
  importFile.value = input.files?.[0] ?? null
  input.value = ''
  importPreview.value = null
  if (importFile.value) void runImportPreview()
}

function closeImportDialog(): void {
  importVisible.value = false
  importFile.value = null
  importPreview.value = null
  importMatchStrategy.value = 'SITE_PRIMARY_IP'
  importWriteMode.value = 'UPSERT'
  importActionFilter.value = 'ALL'
  if (importFileInput.value) importFileInput.value.value = ''
}

function currentExportFilters(
  scope: Exclude<DeviceExportScope, 'template'> = selectedUuids.value.length ? 'selected' : 'filtered_all',
  includeCredentials = false,
): DeviceExportRequest {
  return {
    device_uuids: scope === 'selected' ? [...selectedUuids.value] : [],
    export_scope: scope,
    search: filters.search,
    vendor: '',
    device_type: '',
    group_values: [...filters.group_values],
    vendor_values: [...filters.vendor_values],
    device_type_values: [...filters.device_type_values],
    device_category_values: [...filters.device_category_values],
    device_subcategory_values: [...filters.device_subcategory_values],
    project_phase_values: [...filters.project_phase_values],
    work_scope_status_values: [...filters.work_scope_status_values],
    debugging_status_values: [...filters.debugging_status_values],
    connection_status_values: [...filters.connection_status_values],
    project_phase: 'all',
    work_scope_status: 'all',
    include_credentials: includeCredentials,
  }
}

async function exportCsv(includeCredentials = false): Promise<void> {
  if (csvExportActive.value) return
  try {
    if (includeCredentials) {
      if (!await confirm({ type: 'SECURITY', title: '导出含凭据的 CSV', message: '导出文件将包含设备登录凭据。请仅保存到受控目录并妥善保管，是否继续？', confirmText: '确认导出', acknowledgementText: '我已确认导出目录受控并会妥善保管文件', requireAcknowledgement: true })) return
    }
    csvExportIncludeCredentials.value = includeCredentials
    csvExportScope.value = selectedUuids.value.length ? 'selected' : 'filtered_all'
    csvExportScopeVisible.value = true
  } catch (cause) {
    if (cause === 'cancel' || cause === 'close') return
    ElMessage.error(errorMessage(cause, 'CSV 导出失败'))
  }
}

async function confirmCsvExportScope(): Promise<void> {
  if (csvExportScope.value === 'selected' && !selectedUuids.value.length) {
    ElMessage.warning('请先选择要导出的设备')
    return
  }
  const scope = csvExportScope.value
  const requestedRowCount = scope === 'selected' ? selectedUuids.value.length : pageData.value.total
  csvExportScopeVisible.value = false
  csvExportSubmitting.value = true
  try {
    const submitted = await userSelectedExport.submitExportAfterDestinationSelected({
      action: 'devices.csv',
      suggestedName: deviceCsvSuggestedName(),
      context: {
        scope,
        requestedRowCount,
        includeCredentials: csvExportIncludeCredentials.value,
      },
      submit: () => startDeviceCsvExport(currentExportFilters(scope, csvExportIncludeCredentials.value)),
    })
    if (submitted.status === 'cancelled') return
    await presentTasks([submitted.task], 'CSV 导出任务已提交，完成后将写入所选位置', false)
  } catch (cause) {
    ElMessage.error(errorMessage(cause, 'CSV 导出失败'))
  } finally {
    csvExportSubmitting.value = false
  }
}

async function exportTemplate(): Promise<void> {
  if (templateExportActive.value) return
  templateExportSubmitting.value = true
  try {
    const submitted = await userSelectedExport.submitExportAfterDestinationSelected({
      action: 'devices.template',
      suggestedName: deviceTemplateSuggestedName(),
      context: { scope: 'template', requestedRowCount: 0 },
      submit: () => startDeviceTemplateExport(),
    })
    if (submitted.status === 'cancelled') return
    await presentTasks([submitted.task], '模板导出任务已提交，完成后将写入所选位置', false)
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '模板导出失败'))
  } finally {
    templateExportSubmitting.value = false
  }
}

function deviceCsvSuggestedName(): string {
  return `${safeExportFilePart(pageData.value.site_name || '当前局点')}-设备表-${localTimestamp()}.csv`
}

function deviceTemplateSuggestedName(): string {
  return `${safeExportFilePart(pageData.value.site_name || '当前局点')}-设备导入模板.csv`
}

function safeExportFilePart(value: string): string {
  // Windows filenames cannot contain ASCII control characters.
  // eslint-disable-next-line no-control-regex
  return value.replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').trim() || '当前局点'
}

function localTimestamp(now = new Date()): string {
  const value = (number: number) => String(number).padStart(2, '0')
  return `${now.getFullYear()}${value(now.getMonth() + 1)}${value(now.getDate())}_${value(now.getHours())}${value(now.getMinutes())}${value(now.getSeconds())}`
}

function openSecureCrtExport(): void {
  secureCrtTemplateFile.value = null
  if (secureCrtTemplateInput.value) secureCrtTemplateInput.value.value = ''
  secureCrtVisible.value = true
}

function chooseSecureCrtTemplate(): void {
  if (!secureCrtTemplateInput.value) return
  secureCrtTemplateInput.value.value = ''
  secureCrtTemplateInput.value.click()
}

function onSecureCrtTemplateChange(event: Event): void {
  const input = event.target as HTMLInputElement
  secureCrtTemplateFile.value = input.files?.[0] ?? null
  input.value = ''
}

async function exportSecureCrt(): Promise<void> {
  try {
    const payload = currentExportFilters()
    const selectedTemplate = secureCrtTemplateFile.value
    const submitted = await userSelectedExport.submitExportAfterDestinationSelected({
      action: 'devices.securecrt',
      suggestedName: `${safeExportFilePart(pageData.value.site_name || '当前局点')}-SecureCRT会话-${localTimestamp()}.zip`,
      context: {
        scope: selectedUuids.value.length ? 'selected' : 'filtered_all',
        requestedRowCount: selectedUuids.value.length || pageData.value.total,
        customTemplate: Boolean(selectedTemplate),
      },
      submit: () => selectedTemplate
        ? startSecureCrtExportWithTemplate(payload, selectedTemplate)
        : startSecureCrtExport(payload),
    })
    if (submitted.status === 'cancelled') return
    await presentTasks([submitted.task], 'SecureCRT 会话任务已提交，完成后将写入所选位置')
    secureCrtVisible.value = false
  } catch (cause) {
    ElMessage.error(errorMessage(cause, 'SecureCRT 会话生成失败'))
  }
}

async function refreshSelectedDetails(): Promise<void> {
  const siteGeneration = deviceOperationSiteGeneration
  const targets = [...selectedUuids.value]
  if (!targets.length) {
    ElMessage.warning('请先选择设备')
    return
  }
  if (batchRefreshSubmitting.value) return
  const accepted = await confirm({
    type: 'WARNING',
    title: '批量更新详情',
    message: `确定更新选中的 ${targets.length} 台设备详情吗？`,
    confirmText: '确认更新',
  })
  if (!accepted || !componentActive || siteGeneration !== deviceOperationSiteGeneration || batchRefreshSubmitting.value) return
  batchRefreshSubmitting.value = true
  batchRefreshTargetCount.value = targets.length
  batchRefresh.value = null
  stopBatchRefreshPolling(true)
  const generation = batchRefreshGeneration
  ElMessage.info(`正在更新 0/${targets.length} 台设备`)
  try {
    const result = await startBatchRefreshDetails(targets)
    if (!componentActive || generation !== batchRefreshGeneration) return
    batchRefresh.value = result
    activeBatchRefreshId = result.batch_id
    if (result.terminal) {
      await finishBatchRefresh(result, generation)
    } else {
      scheduleBatchRefreshPoll(result.batch_id, generation)
    }
  } catch (cause) {
    if (!componentActive || generation !== batchRefreshGeneration) return
    ElMessage.error(errorMessage(cause, '批量刷新失败'))
    batchRefreshSubmitting.value = false
    batchRefreshTargetCount.value = 0
  }
}

function stopBatchRefreshPolling(invalidate = false): void {
  if (batchRefreshPollTimer !== null) {
    clearTimeout(batchRefreshPollTimer)
    batchRefreshPollTimer = null
  }
  activeBatchRefreshId = ''
  if (invalidate) batchRefreshGeneration += 1
}

function scheduleBatchRefreshPoll(batchId: string, generation: number): void {
  if (!componentActive || generation !== batchRefreshGeneration || activeBatchRefreshId !== batchId) return
  batchRefreshPollTimer = setTimeout(() => {
    batchRefreshPollTimer = null
    void pollBatchRefresh(batchId, generation)
  }, 1000)
}

async function pollBatchRefresh(batchId: string, generation: number): Promise<void> {
  if (!componentActive || generation !== batchRefreshGeneration || activeBatchRefreshId !== batchId) return
  try {
    const result = await getBatchRefresh(batchId)
    if (!componentActive || generation !== batchRefreshGeneration || activeBatchRefreshId !== batchId) return
    batchRefresh.value = result
    if (result.terminal) {
      await finishBatchRefresh(result, generation)
    } else {
      scheduleBatchRefreshPoll(batchId, generation)
    }
  } catch (cause) {
    if (!componentActive || generation !== batchRefreshGeneration) return
    stopBatchRefreshPolling()
    batchRefreshSubmitting.value = false
    batchRefreshTargetCount.value = 0
    ElMessage.error(errorMessage(cause, '批量刷新状态查询失败'))
  }
}

async function finishBatchRefresh(result: DeviceTaskBatch, generation: number): Promise<void> {
  if (!componentActive || generation !== batchRefreshGeneration || activeBatchRefreshId !== result.batch_id) return
  stopBatchRefreshPolling()
  batchRefreshSubmitting.value = false
  batchRefreshTargetCount.value = 0
  await loadDevices(false, true)
  if (!componentActive || generation !== batchRefreshGeneration) return
  const summary = result.summary
  const problemCount = summary.partial_success + summary.failed + summary.cancelled + summary.rejected
  const message = `批量更新完成：成功 ${summary.completed}，部分成功 ${summary.partial_success}，失败 ${summary.failed}，跳过 ${summary.skipped}，取消 ${summary.cancelled}`
  if (problemCount) ElMessage.warning(message)
  else ElMessage.success(message)
}

async function downloadDiagnostics(): Promise<void> {
  if (!selectedUuids.value.length) {
    ElMessage.warning('请先选择设备')
    return
  }
  if (selectedDiagnosticHasUnsupportedVendor.value) {
    ElMessage.warning('设备诊断当前仅支持 H3C 设备')
    return
  }
  try {
    const selectedCount = selectedUuids.value.length
    const submitted = await userSelectedExport.submitExportAfterDestinationSelected({
      action: 'devices.diagnostics',
      suggestedName: `${safeExportFilePart(pageData.value.site_name || '当前局点')}-设备诊断-${localTimestamp()}.zip`,
      context: { scope: 'selected', requestedRowCount: selectedCount },
      submit: () => startDeviceDiagnosticDownload(selectedUuids.value),
    })
    if (submitted.status === 'cancelled') return
    await presentTasks([submitted.task], '诊断信息下载任务已提交，完成后将写入所选位置')
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '诊断信息下载失败'))
  }
}

async function openTerminalSettings(): Promise<void> {
  if (!desktopHost.value) {
    ElMessage.warning('外部终端配置仅在 Electron Desktop 中可用')
    return
  }
  terminalSettingsVisible.value = true
  terminalSettingsLoading.value = true
  try {
    Object.assign(terminalSettings, await getExternalTerminalSettings())
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '外部终端配置加载失败'))
  } finally {
    terminalSettingsLoading.value = false
  }
}

async function chooseTerminalExecutable(terminalType: 'securecrt' | 'putty' | 'xshell' | 'openssh'): Promise<void> {
  const result = await getPlatformAdapter().selectFile({
    filters: [{ name: `${terminalType} executable`, extensions: ['exe'] }],
  })
  const path = result.paths[0]
  if (!result.cancelled && path) terminalSettings[`${terminalType}_path`] = path
}

async function saveTerminalSettings(): Promise<void> {
  terminalSettingsLoading.value = true
  const previousPassPassword = terminalSettings.pass_password
  try {
    if (terminalSettings.pass_password) {
      const accepted = await confirm({
        type: 'SECURITY',
        title: '启用终端密码传递？',
        message: '启用后，NetConsole 可能会将设备登录密码作为外部终端启动参数传递。',
        detail: '该参数可能被本机进程查看，仅建议在受控电脑中使用。设置不会写入任务、日志或 API 响应。',
        confirmText: '确认启用',
        acknowledgementText: '我已了解密码可能出现在外部程序启动参数中',
        requireAcknowledgement: true,
      })
      if (!accepted) {
        terminalSettings.pass_password = previousPassPassword
        return
      }
    }
    Object.assign(terminalSettings, await updateExternalTerminalSettings({ ...terminalSettings }))
    terminalSettingsVisible.value = false
    ElMessage.success('外部终端配置已保存')
  } catch (cause) {
    terminalSettings.pass_password = previousPassPassword
    if (cause === 'cancel' || cause === 'close') return
    ElMessage.error(errorMessage(cause, '外部终端配置保存失败'))
  } finally {
    terminalSettingsLoading.value = false
  }
}

async function requestTerminal(deviceUuid?: string): Promise<void> {
  const targetUuids = deviceUuid ? [deviceUuid] : [...selectedUuids.value]
  if (!targetUuids.length) {
    ElMessage.warning('请先选择设备')
    return
  }
  try {
    Object.assign(terminalSettings, await getExternalTerminalSettings())
    const configured = (['securecrt', 'xshell', 'putty', 'openssh'] as const).filter((type) => Boolean(terminalSettings[`${type}_path`]))
    if (!configured.length) {
      ElMessage.warning('尚未配置外部终端程序路径')
      await openTerminalSettings()
      return
    }
    if (!configured.includes(terminalSettings.terminal_type)) terminalSettings.terminal_type = configured[0]
    const preflight = await preflightDeviceTerminalTargets(
      targetUuids,
      terminalSettings.terminal_type,
      terminalSettings,
    )
    if (!preflight) return
    if (preflight.skippedDevices.length) showPreflightSkipped(preflight.skippedDevices)
    if (!preflight.launchableDevices.length) return
    terminalTargetUuids.value = preflight.launchableDevices
    terminalLaunchVisible.value = true
  } catch (cause) {
    if (cause === 'cancel' || cause === 'close') return
    ElMessage.error(errorMessage(cause, '外部终端请求失败'))
  }
}

async function launchTerminalTargets(): Promise<void> {
  try {
    const result = await launchDeviceTerminalTargets(
      terminalTargetUuids.value,
      terminalSettings.terminal_type,
      () => confirm({ type: 'WARNING', title: '批量打开外部终端', message: `将打开 ${terminalTargetUuids.value.length} 台设备的外部终端，是否继续？`, confirmText: '确认打开终端' }),
    )
    if (!result) return
    terminalLaunchVisible.value = false
    showLaunchResult(result)
  } catch (cause) {
    if (cause === 'cancel' || cause === 'close') return
    ElMessage.error(errorMessage(cause, '外部终端启动失败'))
  }
}

function statusType(status: DeviceConnectionStatus): 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'REACHABLE') return 'success'
  if (status === 'TESTING') return 'warning'
  if (['UNREACHABLE', 'AUTH_FAILED', 'ERROR'].includes(status)) return 'danger'
  return 'info'
}

function statusLabel(status: DeviceConnectionStatus): string {
  return { UNKNOWN: '未测试', TESTING: '测试中', REACHABLE: '可达', UNREACHABLE: '不可达', AUTH_FAILED: '认证失败', ERROR: '任务异常' }[status]
}

function collectStatusType(status: string): 'success' | 'warning' | 'danger' | 'info' {
  const normalized = String(status || '').toUpperCase()
  if (normalized === 'COMPLETED' || normalized === 'SUCCESS') return 'success'
  if (['ACCEPTED', 'REUSED', 'RUNNING', 'PARTIAL_SUCCESS'].includes(normalized)) return 'warning'
  if (normalized === 'SKIPPED') return 'warning'
  if (['FAILED', 'REJECTED', 'CANCELLED'].includes(normalized)) return 'danger'
  return 'info'
}

function collectStatusLabel(status: string): string {
  const normalized = String(status || '').toUpperCase()
  return {
    ACCEPTED: '已受理',
    REUSED: '复用任务',
    REJECTED: '已拒绝',
    SKIPPED: '暂未适配采集',
    RUNNING: '运行中',
    COMPLETED: '成功',
    SUCCESS: '成功',
    PARTIAL_SUCCESS: '部分成功',
    FAILED: '失败',
    CANCELLED: '已取消',
  }[normalized] || '未采集'
}

function errorMessage(cause: unknown, fallback: string): string {
  return cause instanceof Error ? cause.message : fallback
}

function deviceListErrorMessage(cause: unknown): string {
  if (!(cause instanceof ApiRequestError)) return errorMessage(cause, '设备列表加载失败')
  if (cause.code === 'DEVICE_DATABASE_UNAVAILABLE') {
    return '设备数据暂时不可读，请查看日志后重试。'
  }
  if (cause.status === 503) {
    return 'Backend 已连接，但当前业务服务暂不可用。'
  }
  return cause.message
}
</script>

<template>
  <section class="device-management" :data-density="layout.density" aria-label="设备管理">
    <div ref="workspaceElement" class="device-workspace" :class="{ 'is-narrow': narrowWorkspace }" :style="{ '--device-group-width': groupWidth + 'px', '--device-context-width': contextWidth + 'px' }">
      <DeviceGroupPanel
        id="device-group-pane"
        :groups="pageData.groups" :counts="groupCounts" :totals="groupTotals" :selection="filters.group_values"
        :expanded="groupExpanded"
        :manage-disabled="!isFeatureEnabled('capability.devices.write')"
        @select="selectSidebarGroups" @manage="groupVisible = true"
        @toggle="groupExpandedOverride = !groupExpanded"
      />
      <DevicePaneDivider v-if="groupExpanded && !narrowWorkspace" label="调整设备分组宽度" controls="device-group-pane" side="left"
        :width="groupWidth" v-bind="devicePaneLimits.group"
        @preview="groupWidthPreview = $event" @resize="setLayout({ groupWidth: $event })" />
      <div class="device-main">
        <div class="content-card device-list-heading">
          <div class="device-heading-title">
          <h1>{{ t('devices.title', '设备管理') }}</h1>
          <small v-if="hasLoaded">{{ pageData.total }} {{ t('devices.count_unit', '台设备') }}</small>
          </div>
    <div class="action-bar">
      <div class="device-action-group" role="group" :aria-label="t('devices.actions.primary', '主要操作')">
      <el-button type="primary" :icon="Plus" :disabled="!isFeatureEnabled('capability.devices.write')" @click="openCreate">新建设备</el-button>
      <el-button :icon="Refresh" :loading="loading" @click="loadDevices()">刷新</el-button>
      </div>
      <div class="device-action-group" role="group" :aria-label="t('devices.actions.common', '常用操作')">
      <el-button :disabled="!isFeatureEnabled('capability.devices.import')" @click="openImportDialog('UPSERT')">导入</el-button>
      <el-button data-testid="device-export-csv-no-credentials" :disabled="csvExportActive || !isFeatureEnabled('capability.devices.export')" @click="exportCsv(false)">导出</el-button>
      </div>
      <el-dropdown trigger="click">
        <el-button :icon="MoreFilled">更多操作</el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item v-for="option in deviceDensityOptions" :key="option.value"
              :disabled="layout.density === option.value" @click="setLayout({ density: option.value })">{{ option.label }}</el-dropdown-item>
            <el-dropdown-item @click="glassDetails = !glassDetails">{{ glassDetails ? '使用实色详情' : '使用半透明详情' }}</el-dropdown-item>
            <el-dropdown-item :disabled="!desktopHost || !isFeatureEnabled('capability.devices.desktop_actions')" @click="openTerminalSettings">外部终端配置</el-dropdown-item>
            <el-dropdown-item v-if="!groupExpanded" :disabled="!isFeatureEnabled('capability.devices.write')" @click="groupVisible = true">分组管理</el-dropdown-item>
            <el-dropdown-item :disabled="!isFeatureEnabled('capability.devices.import')" @click="openImportDialog('UPDATE_ONLY')">批量更新设备</el-dropdown-item>
            <el-dropdown-item :disabled="!selectedUuids.length || selectedDiagnosticHasUnsupportedVendor || !isFeatureEnabled('capability.devices.export')" @click="downloadDiagnostics">下载诊断</el-dropdown-item>
            <el-dropdown-item data-testid="device-export-template" :disabled="templateExportActive || !isFeatureEnabled('capability.devices.export')" @click="exportTemplate">下载模板</el-dropdown-item>
            <el-dropdown-item :disabled="csvExportActive || !isFeatureEnabled('capability.devices.export')" @click="exportCsv(true)">CSV 导出（含凭据）</el-dropdown-item>
            <el-dropdown-item :disabled="!isFeatureEnabled('capability.devices.export')" @click="openSecureCrtExport">SecureCRT 会话</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <span v-if="batchRefreshSubmitting">{{ batchRefreshProgressText || `正在更新 0/${batchRefreshTargetCount} 台设备` }}</span>
      <el-button
        v-if="batchRefresh && isFeatureEnabled('capability.devices.collect')"
        data-testid="batch-refresh-results"
        @click="batchRefreshDetailsVisible = true"
      >批量更新结果</el-button>
    </div>
        </div>
    <div v-if="selectedUuids.length" class="content-card device-batch-bar" role="group" :aria-label="t('devices.actions.batch', '批量操作')">
      <span aria-live="polite">已选 {{ selectedUuids.length }} 台</span>
      <el-button class="device-action-secondary" type="primary" plain :icon="Connection" :disabled="!selectedUuids.length || connectionHealthCheckSubmitting || !isFeatureEnabled('capability.devices.connection_test') || !isFeatureEnabled('capability.devices.collect')" @click="startSelectedConnectionTests">测试连接</el-button>
      <el-button :icon="Edit" :disabled="selectedUuids.length !== 1 || !isFeatureEnabled('capability.devices.write')" @click="editSelected">编辑</el-button>
      <el-button :disabled="!selectedUuids.length || !isFeatureEnabled('capability.devices.write')" @click="groupAssignVisible = true">批量移动</el-button>
      <el-button :disabled="!selectedUuids.length || !isFeatureEnabled('capability.devices.write')" @click="openBatchClassificationDialog()">批量设置分类</el-button>
      <el-button class="device-action-secondary" type="primary" plain data-testid="batch-refresh-details" :icon="Refresh" :loading="batchRefreshSubmitting" :disabled="!selectedUuids.length || batchRefreshSubmitting || !isFeatureEnabled('capability.devices.collect')" @click="refreshSelectedDetails">批量更新详情</el-button>
      <el-button type="danger" plain :loading="deleteSubmitting" :disabled="!selectedUuids.length || !isFeatureEnabled('capability.devices.write')" @click="deleteSelected">永久删除</el-button>
      <el-button link @click="clearSelection">清空选择</el-button>
      <small v-if="!isFeatureEnabled('capability.devices.write') || !isFeatureEnabled('capability.devices.collect') || !isFeatureEnabled('capability.devices.connection_test')">
        当前权限限制：{{ [!isFeatureEnabled('capability.devices.write') && '编辑和分组', !isFeatureEnabled('capability.devices.collect') && '采集', !isFeatureEnabled('capability.devices.connection_test') && '连接测试'].filter(Boolean).join('、') }}
      </small>
    </div>
    <div class="content-card filters filters--compact">
      <div class="filter-core-row">
        <el-input v-model="filters.search" clearable aria-label="搜索名称或地址" placeholder="搜索名称或地址" />
      <NcMultiValueFilter v-model="filters.device_category_values" :options="categoryOptions" :labels="categoryLabels" placeholder="全部大类" @change="filters.device_subcategory_values = filters.device_subcategory_values.filter((value) => subtypeOptions.includes(value))" />
      <NcMultiValueFilter v-model="filters.device_subcategory_values" :options="subtypeOptions" :labels="subcategoryLabels" placeholder="全部子类" />
      <NcMultiValueFilter v-model="filters.connection_status_values" :options="['UNKNOWN', 'TESTING', 'REACHABLE', 'UNREACHABLE', 'AUTH_FAILED', 'ERROR']" :labels="{ UNKNOWN: '未测试', TESTING: '测试中', REACHABLE: '可达', UNREACHABLE: '不可达', AUTH_FAILED: '认证失败', ERROR: '任务异常' }" placeholder="全部连接状态" />
      <NcMultiValueFilter v-model="filters.vendor_values" :options="vendorFilterOptions.map((vendor) => vendor.value)" :labels="Object.fromEntries(vendorFilterOptions.map((vendor) => [vendor.value, vendor.label]))" allow-custom placeholder="全部厂商" />
      <NcMultiValueFilter v-model="filters.debugging_status_values" :options="['included', 'excluded', 'unspecified']" :labels="{ included: '参与调试', excluded: '不参与调试', unspecified: '未指定' }" placeholder="全部调试状态" />
      </div>
    </div>

    <el-alert
      v-if="!(filters.work_scope_status_values.length === 1 && filters.work_scope_status_values[0] === 'included')"
      title="当前正在查看包含不参与收集的设备。这些设备默认不参与自动任务，但仍可筛选查看并执行明确的手动操作。"
      type="info"
      :closable="false"
      show-icon
      class="task-summary"
    />

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" class="state-alert">
      <el-button link @click="loadDevices()">重试</el-button>
    </el-alert>
    <div v-loading="loading && hasLoaded" class="content-card table-card" :aria-busy="loading" :data-state="error ? 'error' : loading ? (hasLoaded ? 'refreshing' : 'loading') : isEmpty ? 'empty' : 'success'">
      <div ref="tableHost" class="device-table-host" tabindex="-1">
        <el-skeleton v-if="loading && !hasLoaded" :rows="6" />
        <el-empty v-else-if="isEmpty" description="没有符合条件的设备" />
        <NcDataTable
          v-else
          ref="deviceTable"
          :stripe="false"
          compact
          table-id="device-list-stage5"
          route-key="/devices"
          :data="pageData.items"
          :columns="deviceColumns"
          :context-menu-items="deviceContextMenuItems"
          row-key="device_uuid"
          height="100%"
          empty-text="暂无设备"
          @selection-change="onSelectionChange"
          @row-dblclick="openDetail"
        >
          <template #cell-connection_status="{ row }"><span class="device-status-pill" :data-tone="statusType(row.connection_status)">{{ statusLabel(row.connection_status) }}</span></template>
          <template #cell-actions="{ row }">
            <div class="device-row-actions">
              <el-button link type="primary" :icon="View" @click="showDeviceContext(row, $event)">详情</el-button>
              <el-button link :disabled="!isFeatureEnabled('capability.devices.write')" @click="editRow(row)">编辑</el-button>
              <el-dropdown trigger="click">
                <el-button link :icon="MoreFilled">更多</el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item @click="openDetail(row)">设备档案</el-dropdown-item>
                    <el-dropdown-item :disabled="!isFeatureEnabled('capability.devices.write')" @click="duplicateRow(row)">复制设备</el-dropdown-item>
                    <el-dropdown-item :disabled="!isFeatureEnabled('module.console')" @click="openInternalConsole(row)">内置控制台</el-dropdown-item>
                    <el-dropdown-item :disabled="!row.capabilities.ssh || row.work_scope_status !== 'included' || !isFeatureEnabled('capability.file_management.remote')" @click="openDeviceFileManager(row.device_uuid)">文件管理</el-dropdown-item>
                    <el-dropdown-item :disabled="!desktopHost || !isFeatureEnabled('capability.devices.desktop_actions')" @click="requestTerminal(row.device_uuid)">外部终端</el-dropdown-item>
                    <el-dropdown-item divided class="device-delete-menu-item" :disabled="deleteSubmitting || !isFeatureEnabled('capability.devices.write')" @click="deleteDeviceRows([row], true)">检查光模块历史后删除</el-dropdown-item>
                    <el-dropdown-item class="device-delete-menu-item" :disabled="deleteSubmitting || !isFeatureEnabled('capability.devices.write')" @click="deleteRow(row)">永久删除设备</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
          </template>
        </NcDataTable>
      </div>
      <el-pagination
        v-if="pageData.total"
        v-model:current-page="filters.page"
        v-model:page-size="filters.page_size"
        :total="pageData.total"
        :page-sizes="[20, 50, 100, 200]"
        layout="total, sizes, prev, pager, next"
        @current-change="loadDevices()"
        @size-change="loadDevices(true)"
      />
    </div>

      </div>
    <div v-if="contextDevice && contextMode !== 'closed'" class="device-detail-drawer"
      :class="{ 'is-compact': contextMode === 'compact' }" @keydown.esc.stop="setContextMode('closed')">
    <ContextPanel :preferred-width="contextWidth" id="device-context-pane" :mode="contextMode" kind="device"
      title="设备详情" class="device-context" :class="{ 'device-context-glass': glassDetails }" @update:mode="setContextMode">
      <div class="device-context-body">
        <div class="device-detail-summary">
          <h2>{{ contextDevice.name || contextDevice.system_name }}</h2>
          <span class="device-status-pill" :data-tone="statusType(contextDevice.connection_status)">{{ statusLabel(contextDevice.connection_status) }}</span>
        </div>
        <section class="device-detail-section">
          <h3>基本信息</h3>
          <dl>
            <dt>分组</dt><dd>{{ contextDevice.group_name || '未分组' }}</dd>
            <template v-if="contextDevice.vendor_label"><dt>厂商</dt><dd>{{ contextDevice.vendor_label }}</dd></template>
            <template v-if="contextDevice.device_subcategory_label"><dt>类型</dt><dd>{{ contextDevice.device_subcategory_label }}</dd></template>
            <template v-if="contextDevice.device_model"><dt>型号</dt><dd>{{ contextDevice.device_model }}</dd></template>
          </dl>
        </section>
        <section class="device-detail-section">
          <h3>连接与运行</h3>
          <dl>
            <dt>管理地址</dt><dd class="device-address">{{ contextDevice.primary_address || '—' }}</dd>
            <template v-if="contextDevice.backup_address"><dt>备用地址</dt><dd class="device-address">{{ contextDevice.backup_address }}</dd></template>
            <template v-if="contextDevice.last_test_time"><dt>最近测试</dt><dd>{{ contextDevice.last_test_time }}</dd></template>
            <template v-if="contextDevice.last_collected_at"><dt>最近采集</dt><dd>{{ contextDevice.last_collected_at }}</dd></template>
          </dl>
        </section>
        <div class="device-detail-actions">
          <el-button plain type="primary" @click="openDetail(contextDevice)">{{ t('nav.device-archives', '设备档案') }}</el-button>
          <el-button :disabled="!isFeatureEnabled('capability.devices.write')" @click="editRow(contextDevice)">编辑</el-button>
          <el-button :disabled="!isFeatureEnabled('module.console')" @click="openInternalConsole(contextDevice)">控制台</el-button>
        </div>
        <el-button v-if="contextDevice.last_collect_task_id && isFeatureEnabled('module.task_center')" link type="primary"
          @click="router.push({ name: 'tasks', query: { task_id: contextDevice.last_collect_task_id } })">最近采集任务</el-button>
      </div>
    </ContextPanel>
    </div>
    </div>
    <el-dialog v-model="batchRefreshDetailsVisible" title="批量更新详情结果" width="min(1080px, 94vw)">
      <p v-if="batchRefresh" class="batch-refresh-summary">{{ batchRefreshProgressText }}</p>
      <NcDataTable
        v-if="batchRefresh"
        table-id="device-batch-refresh-results"
        route-key="/devices/batch-refresh-results"
        :data="batchRefresh.items"
        :columns="batchRefreshColumns"
        row-key="device_uuid"
        height="420px"
        empty-text="暂无批次结果"
      >
        <template #cell-status="{ row }"><el-tag :type="collectStatusType(row.status)">{{ collectStatusLabel(row.status) }}</el-tag></template>
      </NcDataTable>
    </el-dialog>

    <el-dialog v-model="connectionHealthCheckVisible" title="测试连接与健康检查" width="min(1120px, 94vw)">
      <div v-if="connectionHealthCheck" class="health-check-summary">
        <span>进度 {{ connectionHealthCheck.current }}/{{ connectionHealthCheck.total || connectionHealthCheck.summary.total }}</span>
        <span>连接成功 {{ connectionHealthCheck.summary.connection_success }}</span>
        <span>连接失败 {{ connectionHealthCheck.summary.connection_failed }}</span>
        <span>健康成功 {{ connectionHealthCheck.summary.health_success }}</span>
        <span>健康失败 {{ connectionHealthCheck.summary.health_failed }}</span>
        <span>健康不支持 {{ connectionHealthCheck.summary.health_not_supported }}</span>
        <span v-if="connectionHealthCheck.message">{{ connectionHealthCheck.message }}</span>
      </div>
      <NcDataTable
        v-if="connectionHealthCheck"
        table-id="device-connection-health-check-results"
        route-key="/devices/connection-health-check-results"
        :data="connectionHealthCheck.items"
        :columns="connectionHealthCheckColumns"
        row-key="device_uuid"
        height="360px"
        empty-text="检查进行中"
      >
        <template #cell-connection_status="{ row }"><el-tag :type="row.connection_status === 'SUCCESS' ? 'success' : row.connection_status === 'FAILED' ? 'danger' : 'warning'">{{ row.connection_status === 'SUCCESS' ? '成功' : row.connection_status === 'FAILED' ? '失败' : row.connection_status === 'CANCELLED' ? '已取消' : row.connection_status === 'RUNNING' ? '测试中' : '等待中' }}</el-tag></template>
        <template #cell-health_status="{ row }"><el-tag :type="row.health_status === 'SUCCESS' ? 'success' : row.health_status === 'FAILED' ? 'danger' : row.health_status === 'NOT_SUPPORTED' ? 'info' : 'warning'">{{ row.health_status === 'SUCCESS' ? '成功' : row.health_status === 'FAILED' ? '失败' : row.health_status === 'PARTIAL_SUCCESS' ? '部分成功' : row.health_status === 'NOT_SUPPORTED' ? '不支持' : row.health_status === 'SKIPPED' ? '未执行' : row.health_status === 'CANCELLED' ? '已取消' : row.health_status === 'RUNNING' ? '检查中' : '等待中' }}</el-tag></template>
        <template #cell-health_state="{ row }"><el-tag :type="row.health_state === 'OBSERVED' ? 'success' : 'info'">{{ row.health_state === 'OBSERVED' ? '已观测' : '未知' }}</el-tag></template>
      </NcDataTable>
      <div v-if="connectionHealthCheck?.items.length" class="health-metrics">
        <section v-for="item in connectionHealthCheck.items" :key="item.device_uuid">
          <strong>{{ item.device_name }}</strong>
          <span v-for="metric in item.metrics" :key="metric.code">
            {{ metric.label }}：{{ metric.value || metric.status }}<small v-if="metric.message">（{{ metric.message }}）</small>
          </span>
        </section>
      </div>
      <template #footer>
        <el-button v-if="connectionHealthCheck && !connectionHealthCheck.terminal" type="danger" plain @click="cancelActiveConnectionHealthCheck">取消</el-button>
        <el-button @click="connectionHealthCheckVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="batchClassificationVisible" title="批量设置设备分类" width="min(620px, 94vw)">
      <p>已选择 {{ batchClassificationTargetUuids.length }} 台设备；空值保持各设备原值，混合值显示为“多个值”。</p>
      <el-form label-position="top" class="batch-classification-form">
        <el-form-item label="厂商">
          <el-select v-model="batchClassificationForm.device_vendor" clearable style="width:100%" :placeholder="`当前：${selectedClassificationValue('device_vendor')}`">
            <el-option v-for="item in batchClassificationVendorOptions" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
        </el-form-item>
        <el-form-item label="产品大类">
          <el-select v-model="batchClassificationForm.device_category" clearable style="width:100%" :placeholder="`当前：${selectedClassificationValue('device_category')}`" @change="batchClassificationForm.device_subcategory = ''">
            <el-option v-for="item in batchClassificationCategoryOptions" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
        </el-form-item>
        <el-form-item label="设备子类">
          <el-select v-model="batchClassificationForm.device_subcategory" clearable style="width:100%" :placeholder="`当前：${selectedClassificationValue('device_subcategory')}`">
            <el-option v-for="item in batchClassificationSubcategoryOptions" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
        </el-form-item>
      </el-form>
      <el-alert v-if="batchClassificationResults?.failed" type="warning" :closable="false" title="部分设备未更新，请按设备查看失败原因。" />
      <NcDataTable v-if="batchClassificationResults?.results.length" table-id="device-batch-classification-results" route-key="/devices/batch-classification-results" :data="batchClassificationResults.results" :columns="batchClassificationColumns" row-key="device_uuid" :max-height="240" class="batch-classification-results">
        <template #cell-success="{ row }"><el-tag :type="row.success ? 'success' : 'danger'">{{ row.success ? '成功' : '失败' }}</el-tag></template>
      </NcDataTable>
      <template #footer><el-button @click="batchClassificationVisible = false">关闭</el-button><el-button type="primary" :loading="batchClassificationLoading" @click="saveBatchClassification">应用</el-button></template>
    </el-dialog>

    <el-dialog v-model="csvExportScopeVisible" title="确认设备导出范围" width="min(560px, 94vw)">
      <div class="export-scope-summary">
        <span>当前局点<strong>{{ pageData.site_name || '当前局点' }}</strong></span>
        <span>当前筛选结果<strong>{{ pageData.total }} 台</strong></span>
        <span>当前已选择<strong>{{ selectedUuids.length }} 台</strong></span>
      </div>
      <div class="export-scope-options" role="radiogroup" aria-label="导出范围">
        <button
          v-if="selectedUuids.length"
          data-testid="device-export-scope-selected"
          type="button"
          role="radio"
          :aria-checked="csvExportScope === 'selected'"
          :class="{ active: csvExportScope === 'selected' }"
          @click="csvExportScope = 'selected'"
        >
          <strong>已选择的 {{ selectedUuids.length }} 台</strong>
          <span>仅导出当前明确勾选的设备</span>
        </button>
        <button
          data-testid="device-export-scope-filtered-all"
          type="button"
          role="radio"
          :aria-checked="csvExportScope === 'filtered_all'"
          :class="{ active: csvExportScope === 'filtered_all' }"
          @click="csvExportScope = 'filtered_all'"
        >
          <strong>当前筛选结果全部 {{ pageData.total }} 台</strong>
          <span>跨页导出，不受当前页分页限制</span>
        </button>
      </div>
      <template #footer>
        <el-button @click="csvExportScopeVisible = false">取消</el-button>
        <el-button data-testid="confirm-device-export-scope" type="primary" :loading="csvExportSubmitting" @click="confirmCsvExportScope">选择保存位置</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="terminalLaunchVisible" title="选择外部终端" width="440px">
      <el-radio-group v-model="terminalSettings.terminal_type">
        <el-radio value="securecrt" :disabled="!terminalSettings.securecrt_path">SecureCRT</el-radio>
        <el-radio value="xshell" :disabled="!terminalSettings.xshell_path">Xshell</el-radio>
        <el-radio value="putty" :disabled="!terminalSettings.putty_path">PuTTY</el-radio>
        <el-radio value="openssh" :disabled="!terminalSettings.openssh_path">OpenSSH</el-radio>
      </el-radio-group>
      <p>将为 {{ terminalTargetUuids.length }} 台设备启动外部终端。</p>
      <template #footer><el-button @click="terminalLaunchVisible = false">取消</el-button><el-button type="primary" @click="launchTerminalTargets">启动</el-button></template>
    </el-dialog>

    <el-dialog v-model="terminalSettingsVisible" title="外部终端配置" width="min(760px, 94vw)">
      <div v-loading="terminalSettingsLoading">
        <el-alert title="程序路径只能通过 Electron 原生文件选择器设置；后端仅接受已存在的 SecureCRT.exe、Xshell.exe、putty.exe 或 ssh.exe。" type="info" show-icon :closable="false" />
        <el-form label-width="140px" class="terminal-settings-form">
          <el-form-item label="默认终端"><el-select v-model="terminalSettings.terminal_type" style="width:100%"><el-option label="SecureCRT" value="securecrt" /><el-option label="Xshell" value="xshell" /><el-option label="PuTTY" value="putty" /><el-option label="OpenSSH" value="openssh" /></el-select></el-form-item>
          <el-form-item label="SecureCRT.exe"><el-input v-model="terminalSettings.securecrt_path" readonly><template #append><el-button @click="chooseTerminalExecutable('securecrt')">选择</el-button><el-button @click="terminalSettings.securecrt_path = ''">清空</el-button></template></el-input></el-form-item>
          <el-form-item label="Xshell.exe"><el-input v-model="terminalSettings.xshell_path" readonly><template #append><el-button @click="chooseTerminalExecutable('xshell')">选择</el-button><el-button @click="terminalSettings.xshell_path = ''">清空</el-button></template></el-input></el-form-item>
          <el-form-item label="putty.exe"><el-input v-model="terminalSettings.putty_path" readonly><template #append><el-button @click="chooseTerminalExecutable('putty')">选择</el-button><el-button @click="terminalSettings.putty_path = ''">清空</el-button></template></el-input></el-form-item>
          <el-form-item label="ssh.exe"><el-input v-model="terminalSettings.openssh_path" readonly><template #append><el-button @click="chooseTerminalExecutable('openssh')">选择</el-button><el-button @click="terminalSettings.openssh_path = ''">清空</el-button></template></el-input></el-form-item>
          <el-form-item label="传递密码"><el-switch v-model="terminalSettings.pass_password" /><span class="field-warning">默认关闭；启用后密码可能进入外部程序进程参数。</span></el-form-item>
        </el-form>
      </div>
      <template #footer><el-button @click="terminalSettingsVisible = false">取消</el-button><el-button type="primary" :loading="terminalSettingsLoading" @click="saveTerminalSettings">保存</el-button></template>
    </el-dialog>

    <el-dialog v-model="writeVisible" :title="writeMode === 'create' ? '新建设备' : '编辑设备'" width="min(1120px, 96vw)" top="4vh" @closed="closeWriteDialog">
      <el-alert :title="writeMode === 'edit' ? '秘密字段留空会保留原值；点击眼睛可在本机桌面端查看已保存值；输入新值会替换；勾选清除才会删除。' : '秘密字段只用于当前设备保存和后续连接。'" type="info" show-icon :closable="false" />
      <el-alert
        v-if="writeMode === 'edit' && detail?.credential_status === 'needs_reentry'"
        title="该设备凭据来自局点包，请在当前电脑重新录入用户名和密码后保存。"
        type="warning"
        show-icon
        :closable="false"
        class="state-alert"
      />
      <el-alert v-if="writeConnectionTest" :title="`${writeConnectionTest.protocol || writeTestProtocol} · ${writeConnectionTest.task_status} · ${writeConnectionTest.safe_message || writeConnectionTest.message || '等待结果'}`" :type="writeConnectionTest.success === true ? 'success' : writeConnectionTest.success === false || writeConnectionTest.task_status === 'FAILED' ? 'error' : 'info'" :description="`Task ID: ${writeConnectionTest.task_id}${writeConnectionTest.failure_category ? `；分类：${writeConnectionTest.failure_category}` : ''}${writeConnectionTest.elapsed_ms != null ? `；耗时：${writeConnectionTest.elapsed_ms} ms` : ''}${writeConnectionTest.suggestion ? `；建议：${writeConnectionTest.suggestion}` : ''}`" show-icon :closable="false" />
      <el-form label-width="118px" class="device-write-form">
        <div class="form-grid">
          <section class="form-section"><h3>基础信息</h3>
            <el-form-item label="设备名称 *"><el-input v-model="writeForm.name" data-testid="device-name" /></el-form-item>
            <el-form-item label="系统名"><el-input v-model="writeForm.system_name" /></el-form-item>
            <el-form-item label="分组"><el-select v-model="writeForm.group_id" clearable style="width:100%"><el-option v-for="group in pageData.groups" :key="group.id" :label="group.name" :value="group.id" /></el-select></el-form-item>
            <el-form-item label="设备类型"><el-cascader v-model="writeClassificationPath" :options="writeCascadeOptions" :props="{ expandTrigger: 'hover' }" filterable clearable style="width:100%" data-testid="device-classification-cascade" /></el-form-item>
            <el-form-item label="设备角色"><el-select v-if="writeRoleOptions.length" v-model="writeForm.device_role" style="width:100%" data-testid="device-role" @change="onWriteRoleChange"><el-option v-for="role in writeRoleOptions" :key="role" :label="role" :value="role" /></el-select><el-input v-else :model-value="writeForm.device_role || writeForm.device_type || 'Other'" disabled data-testid="device-role" /></el-form-item>
            <el-form-item label="备注"><el-input v-model="writeForm.remark" type="textarea" :rows="3" /></el-form-item>
          </section>
          <section class="form-section"><h3>连接</h3>
            <el-form-item label="主地址 *"><el-input v-model="writeForm.primary_address" data-testid="device-address" /></el-form-item>
            <el-form-item label="备用地址"><el-input v-model="writeForm.backup_address" /></el-form-item>
            <el-form-item label="SSH"><el-checkbox v-model="writeForm.ssh_enabled" data-testid="ssh-enabled">启用</el-checkbox><el-input-number v-model="writeForm.ssh_port" data-testid="ssh-port" :min="1" :max="65535" controls-position="right" /></el-form-item>
            <el-form-item label="Telnet"><el-checkbox v-model="writeForm.telnet_enabled">启用</el-checkbox><el-input-number v-model="writeForm.telnet_port" :min="1" :max="65535" controls-position="right" /></el-form-item>
          </section>
          <section class="form-section"><h3>SSH 认证</h3>
            <el-form-item label="用户名"><el-input v-model="writeForm.ssh_username" data-testid="ssh-username" autocomplete="off" /></el-form-item>
            <el-form-item label="密码"><el-input v-model="writeForm.ssh_password" data-testid="ssh-password" :type="secretVisible.ssh_password ? 'text' : 'password'" autocomplete="new-password" :disabled="secretClears.ssh_password" :placeholder="writeMode === 'edit' && detail?.ssh_secret_configured ? '已配置；留空保留' : ''"><template #suffix><el-button data-testid="ssh-reveal" link :icon="secretVisible.ssh_password ? Hide : View" :loading="secretRevealLoading.ssh_password" aria-label="查看或隐藏 SSH 密码" @click="toggleSecretVisibility('ssh_password')" /></template></el-input><el-checkbox v-if="writeMode === 'edit' && detail?.ssh_secret_configured" data-testid="ssh-clear" :model-value="secretClears.ssh_password" @change="setSecretCleared('ssh_password', Boolean($event))">清除已保存值</el-checkbox></el-form-item>
          </section>
          <section class="form-section"><h3>Telnet 认证</h3>
            <el-form-item label="用户名"><el-input v-model="writeForm.telnet_username" autocomplete="off" /></el-form-item>
            <el-form-item label="密码"><el-input v-model="writeForm.telnet_password" :type="secretVisible.telnet_password ? 'text' : 'password'" autocomplete="new-password" :disabled="secretClears.telnet_password" :placeholder="writeMode === 'edit' && detail?.telnet_secret_configured ? '已配置；留空保留' : ''"><template #suffix><el-button link :icon="secretVisible.telnet_password ? Hide : View" :loading="secretRevealLoading.telnet_password" aria-label="查看或隐藏 Telnet 密码" @click="toggleSecretVisibility('telnet_password')" /></template></el-input><el-checkbox v-if="writeMode === 'edit' && detail?.telnet_secret_configured" :model-value="secretClears.telnet_password" @change="setSecretCleared('telnet_password', Boolean($event))">清除已保存值</el-checkbox></el-form-item>
          </section>
        </div>

        <details class="form-section full-width"><summary>SSH 隧道</summary><div class="form-grid two-columns">
          <div><h4>第一跳</h4><el-form-item label="主机"><el-input v-model="writeForm.tunnel1_host" /></el-form-item><el-form-item label="端口"><el-input-number v-model="writeForm.tunnel1_port" :min="1" :max="65535" /></el-form-item><el-form-item label="用户名"><el-input v-model="writeForm.tunnel1_username" /></el-form-item><el-form-item label="密码"><el-input v-model="writeForm.tunnel1_password" :type="secretVisible.tunnel1_password ? 'text' : 'password'" autocomplete="new-password" :disabled="secretClears.tunnel1_password" :placeholder="writeMode === 'edit' && detail?.tunnel1_secret_configured ? '已配置；留空保留' : ''"><template #suffix><el-button link :icon="secretVisible.tunnel1_password ? Hide : View" :loading="secretRevealLoading.tunnel1_password" aria-label="查看或隐藏第一跳密码" @click="toggleSecretVisibility('tunnel1_password')" /></template></el-input><el-checkbox v-if="writeMode === 'edit' && detail?.tunnel1_secret_configured" :model-value="secretClears.tunnel1_password" @change="setSecretCleared('tunnel1_password', Boolean($event))">清除已保存值</el-checkbox></el-form-item></div>
          <div><h4>第二跳</h4><el-form-item label="主机"><el-input v-model="writeForm.tunnel2_host" /></el-form-item><el-form-item label="端口"><el-input-number v-model="writeForm.tunnel2_port" :min="1" :max="65535" /></el-form-item><el-form-item label="用户名"><el-input v-model="writeForm.tunnel2_username" /></el-form-item><el-form-item label="密码"><el-input v-model="writeForm.tunnel2_password" :type="secretVisible.tunnel2_password ? 'text' : 'password'" autocomplete="new-password" :disabled="secretClears.tunnel2_password" :placeholder="writeMode === 'edit' && detail?.tunnel2_secret_configured ? '已配置；留空保留' : ''"><template #suffix><el-button link :icon="secretVisible.tunnel2_password ? Hide : View" :loading="secretRevealLoading.tunnel2_password" aria-label="查看或隐藏第二跳密码" @click="toggleSecretVisibility('tunnel2_password')" /></template></el-input><el-checkbox v-if="writeMode === 'edit' && detail?.tunnel2_secret_configured" :model-value="secretClears.tunnel2_password" @change="setSecretCleared('tunnel2_password', Boolean($event))">清除已保存值</el-checkbox></el-form-item></div>
        </div></details>

        <details class="form-section full-width"><summary>SNMP</summary><div class="form-grid two-columns">
          <div>
            <el-form-item label="启用"><el-checkbox v-model="writeForm.snmp_enabled">SNMP</el-checkbox><el-checkbox v-model="writeForm.snmp_v1_enabled">v1</el-checkbox><el-checkbox v-model="writeForm.snmp_v2c_enabled">v2c</el-checkbox></el-form-item>
            <el-form-item label="端口"><el-input-number v-model="writeForm.snmp_port" :min="1" :max="65535" /></el-form-item>
            <el-form-item label="超时(ms)"><el-input-number v-model="writeForm.snmp_timeout_ms" :min="100" :max="60000" /></el-form-item>
            <el-form-item label="重试"><el-input-number v-model="writeForm.snmp_retries" :min="0" :max="10" /></el-form-item>
            <el-form-item label="只读团体字"><el-input v-model="writeForm.snmp_ro_community" :type="secretVisible.snmp_ro_community ? 'text' : 'password'" autocomplete="new-password" :disabled="secretClears.snmp_ro_community" :placeholder="writeMode === 'edit' && detail?.snmp_ro_secret_configured ? '已配置；留空保留' : ''"><template #suffix><el-button link :icon="secretVisible.snmp_ro_community ? Hide : View" :loading="secretRevealLoading.snmp_ro_community" aria-label="查看或隐藏 SNMP 团体字" @click="toggleSecretVisibility('snmp_ro_community')" /></template></el-input><el-checkbox v-if="writeMode === 'edit' && detail?.snmp_ro_secret_configured" :model-value="secretClears.snmp_ro_community" @change="setSecretCleared('snmp_ro_community', Boolean($event))">清除已保存值</el-checkbox></el-form-item>
          </div>
        </div></details>
      </el-form>
      <template #footer><div class="write-footer"><div class="write-test-actions"><el-select v-model="writeTestProtocol" style="width:120px"><el-option v-for="protocol in availableWriteTestProtocols" :key="protocol" :label="protocol" :value="protocol" /></el-select><el-tooltip :content="writeConnectionDisabledReason" :disabled="!writeConnectionDisabledReason"><span><el-button data-testid="form-connection-test" :icon="Connection" :loading="writeConnectionBusy" :disabled="!!writeConnectionDisabledReason" @click="testWriteConnection">测试表单连接</el-button></span></el-tooltip><span v-if="writeConnectionDisabledReason && !writeConnectionBusy" data-testid="form-connection-disabled-reason" class="field-warning">{{ writeConnectionDisabledReason }}</span><el-button v-if="writeConnectionTest" data-testid="form-connection-task" plain @click="openWriteConnectionTestTask">打开任务中心</el-button></div><div><el-button data-testid="device-form-cancel" @click="cancelWriteDialog">取消</el-button><el-button data-testid="device-save" type="primary" :loading="writeLoading" :disabled="editingProfileLoading || !isFeatureEnabled('capability.devices.write')" @click="saveWrite">保存</el-button></div></div></template>
    </el-dialog>

    <el-dialog v-model="groupVisible" title="分组管理" width="420px">
      <el-input v-model="groupName" placeholder="新分组名称" @keyup.enter="saveGroup" />
      <div class="group-list">
        <div v-for="group in pageData.groups" :key="group.id" class="group-row">
          <span>{{ group.name }}</span>
          <span>
            <el-button link type="primary" :disabled="!isFeatureEnabled('capability.devices.write')" @click="renameGroup(group.id, group.name)">重命名</el-button>
            <el-button link type="danger" :disabled="!isFeatureEnabled('capability.devices.write')" @click="removeGroup(group.id, group.name)">删除</el-button>
          </span>
        </div>
        <el-empty v-if="!pageData.groups.length" description="暂无分组" :image-size="56" />
      </div>
      <template #footer><el-button @click="groupVisible = false">取消</el-button><el-button type="primary" :disabled="!isFeatureEnabled('capability.devices.write')" @click="saveGroup">新增分组</el-button></template>
    </el-dialog>

    <el-dialog v-model="groupAssignVisible" title="设置分组" width="420px">
      <el-select v-model="groupAssignId" clearable placeholder="选择分组（清空为未分组）" style="width: 100%"><el-option v-for="group in pageData.groups" :key="group.id" :label="group.name" :value="group.id" /></el-select>
      <template #footer><el-button @click="groupAssignVisible = false">取消</el-button><el-button type="primary" :disabled="!isFeatureEnabled('capability.devices.write')" @click="saveGroupAssignment">确认</el-button></template>
    </el-dialog>

    <el-dialog v-model="classificationVisible" title="设置当前工作状态" width="480px">
      <p>已选择 {{ classificationTargetUuids.length }} 台设备</p>
        <el-select v-model="classificationValue" style="width:100%">
          <el-option label="参与当前调试" value="included" />
          <el-option label="暂不参与" value="excluded" />
        </el-select>
        <el-input v-model="classificationReason" type="textarea" :rows="3" maxlength="1000" show-word-limit placeholder="调整原因（可选）" class="classification-reason" />
        <el-alert :title="classificationValue === 'included' ? '设备将进入默认设备列表，并参与当前自动调试和采集任务候选。' : '设备将退出默认设备列表和自动任务候选范围，但不会被删除，历史数据、凭据和设备关联均会保留。'" type="info" :closable="false" show-icon />
      <template #footer><el-button @click="classificationVisible = false">取消</el-button><el-button type="primary" :loading="classificationLoading" @click="saveClassification">确认设置</el-button></template>
    </el-dialog>

    <el-dialog v-model="deleteResultsVisible" title="设备删除结果" width="min(760px, 94vw)">
      <div class="delete-results-table" role="table" aria-label="设备删除逐项结果">
        <div class="delete-results-row delete-results-head" role="row">
          <span role="columnheader">设备名称</span><span role="columnheader">管理 IP</span><span role="columnheader">结果</span><span role="columnheader">说明</span>
        </div>
        <div v-for="row in deleteResults" :key="row.device_uuid" class="delete-results-row" role="row">
          <span role="cell">{{ row.name || row.device_uuid }}</span>
          <span role="cell" class="device-address">{{ row.primary_address || '—' }}</span>
          <span role="cell"><el-tag :type="row.status === 'failed' ? 'danger' : 'success'">{{ row.status === 'failed' ? '失败' : row.status === 'already_deleted' ? '已不存在' : '已删除' }}</el-tag></span>
          <span role="cell">{{ row.message || '—' }}</span>
        </div>
      </div>
      <template #footer><el-button type="primary" @click="deleteResultsVisible = false">关闭</el-button></template>
    </el-dialog>

    <el-dialog v-model="importVisible" :title="importWriteMode === 'UPDATE_ONLY' ? '批量更新设备预检' : 'CSV 导入预检'" width="min(1180px, 96vw)" @close="closeImportDialog">
      <el-alert title="主地址在当前局点内必须唯一，不同局点可以使用相同地址。确认前会重新预检并以单事务提交。" type="info" show-icon :closable="false" />
      <el-form label-position="top" class="import-options">
        <el-form-item label="匹配方式">
          <el-select v-model="importMatchStrategy" style="width: 100%" @change="invalidateImportPreview">
            <el-option label="按主 IP 更新（当前局点内唯一）" value="SITE_PRIMARY_IP" />
            <el-option label="按设备 ID 更新" value="DEVICE_ID" />
            <el-option label="按设备名称更新" value="DEVICE_NAME" />
          </el-select>
        </el-form-item>
        <el-form-item label="写入模式">
          <el-radio-group v-model="importWriteMode" @change="invalidateImportPreview">
            <el-radio-button value="UPDATE_ONLY">仅更新</el-radio-button>
            <el-radio-button value="UPSERT">更新或新增</el-radio-button>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <input ref="importFileInput" class="visually-hidden" type="file" accept=".csv,text/csv" @change="onImportFileChange" />
      <div class="import-file-picker"><el-button :disabled="!isFeatureEnabled('capability.devices.import')" @click="chooseImportFile">选择 CSV 文件</el-button><span>{{ importFile?.name || '尚未选择文件' }}</span></div>
      <div v-if="importPreview" class="import-summary">
        <p>{{ importPreview.source_name }} · 编码 {{ importPreview.detected_encoding }} · SHA-256 {{ importPreview.source_sha256 }}</p>
        <el-descriptions :column="3" border size="small">
          <el-descriptions-item label="总行数">{{ importPreview.total_rows }}</el-descriptions-item>
          <el-descriptions-item label="有效">{{ importPreview.valid_rows }}</el-descriptions-item>
          <el-descriptions-item label="无效">{{ importPreview.invalid_rows }}</el-descriptions-item>
          <el-descriptions-item v-for="(count, vendor) in importPreview.vendor_summary" :key="vendor" :label="`厂商：${vendor}`">{{ count }}</el-descriptions-item>
          <el-descriptions-item label="可采集设备">{{ importPreview.collection_supported_rows }}</el-descriptions-item>
          <el-descriptions-item label="暂未适配采集">{{ importPreview.collection_unsupported_rows }}</el-descriptions-item>
          <el-descriptions-item label="新增">{{ importPreview.create_count }}</el-descriptions-item>
          <el-descriptions-item label="更新">{{ importPreview.update_count }}</el-descriptions-item>
          <el-descriptions-item label="无变化">{{ importPreview.unchanged_count }}</el-descriptions-item>
          <el-descriptions-item label="未匹配">{{ importPreview.not_found_count }}</el-descriptions-item>
          <el-descriptions-item label="冲突">{{ importPreview.conflict_count }}</el-descriptions-item>
          <el-descriptions-item label="失败">{{ importPreview.invalid_rows }}</el-descriptions-item>
        </el-descriptions>
        <NcDataTable
          v-if="importPreview.errors.length"
          table-id="device-import-errors"
          route-key="/devices/import-preview"
          :data="importPreview.errors"
          :columns="importErrorColumns"
          row-key="line"
          :max-height="240"
          empty-text="没有导入错误"
        />
        <el-alert v-for="item in importPreview.warnings" :key="item" :title="item" type="warning" :closable="false" />
        <div class="import-result-toolbar">
          <span>逐行结果</span>
          <el-select v-model="importActionFilter" style="width: 180px">
            <el-option label="全部" value="ALL" />
            <el-option label="新增" value="CREATE" />
            <el-option label="更新" value="UPDATE" />
            <el-option label="无变化" value="UNCHANGED" />
            <el-option label="未匹配" value="NOT_FOUND" />
            <el-option label="冲突" value="CONFLICT" />
            <el-option label="失败" value="INVALID" />
          </el-select>
        </div>
        <NcDataTable
          table-id="device-import-row-results"
          route-key="/devices/import-row-results"
          :data="filteredImportRows"
          :columns="importRowColumns"
          row-key="line"
          :max-height="360"
          empty-text="没有逐行结果"
        />
      </div>
      <template #footer><el-button @click="closeImportDialog">关闭</el-button><el-button :loading="importLoading" :disabled="!importFile || !isFeatureEnabled('capability.devices.import')" @click="runImportPreview">预览</el-button><el-button type="primary" :disabled="!importPreview || importPreview.has_hard_errors || !isFeatureEnabled('capability.devices.import')" @click="confirmImport">{{ importWriteMode === 'UPDATE_ONLY' ? '确认更新' : '确认导入' }}</el-button></template>
    </el-dialog>

    <el-dialog v-model="secureCrtVisible" title="生成 SecureCRT 会话" width="min(560px, 94vw)">
      <el-alert title="默认使用内置会话配置；也可以选择现有 SecureCRT .ini 作为模板。" type="info" show-icon :closable="false" />
      <input ref="secureCrtTemplateInput" class="visually-hidden" type="file" accept=".ini" @change="onSecureCrtTemplateChange" />
      <div class="import-file-picker"><el-button @click="chooseSecureCrtTemplate">选择可选模板</el-button><span>{{ secureCrtTemplateFile?.name || '使用内置模板' }}</span><el-button v-if="secureCrtTemplateFile" link @click="secureCrtTemplateFile = null">清除</el-button></div>
      <template #footer><el-button @click="secureCrtVisible = false">取消</el-button><el-button type="primary" @click="exportSecureCrt">生成会话</el-button></template>
    </el-dialog>
  </section>
</template>

<style scoped>
.device-management {
  --device-row-height: var(--nc-table-row-height);
  --device-cell-padding: 0px;
  --device-table-font: inherit;
  --device-toolbar-gap: var(--nc-space-2);
  --device-toolbar-padding: var(--nc-space-2);
  --device-action-gap: 6px;
  --device-glass-surface: color-mix(in srgb, var(--nc-bg-elevated) 90%, transparent);
  --device-focus: var(--nc-text-active);
}
.device-management { display: flex; width: 100%; height: 100%; max-width: 2240px; min-width: 0; min-height: 0; flex-direction: column; margin: 0 auto; overflow: hidden; }
.device-management[data-density="compact"] {
  --device-row-height: var(--nc-table-row-height-compact);
  --device-table-font: 13px;
  --device-toolbar-gap: 6px;
  --device-toolbar-padding: 5px;
  --device-action-gap: 3px;
}
.device-management[data-density="comfortable"] {
  --device-row-height: var(--nc-table-row-height-comfortable);
  --device-cell-padding: 4px;
  --device-table-font: 15px;
  --device-toolbar-gap: 12px;
  --device-toolbar-padding: 10px;
  --device-action-gap: 8px;
}
.device-management :deep(:focus-visible) { outline: 2px solid var(--device-focus); outline-offset: -2px; }
.device-workspace { display: flex; flex: 1; min-height: 0; gap: var(--nc-space-2); position: relative; container-type: inline-size; }
.device-management { position: relative; }
.device-detail-drawer { position: absolute; inset-block: 0; inset-inline-end: 0; z-index: 4; display: flex; min-width: 0; width: min(calc(var(--device-context-width) + 8px), calc(100% - 56px)); transition: width .18s ease; filter: drop-shadow(-10px 0 18px rgb(0 0 0 / 24%)); }
.device-detail-drawer.is-compact { width: 48px; }
.device-context { flex: 1; min-width: 0; width: auto; background: var(--nc-bg-elevated); box-shadow: var(--nc-shadow-floating); }
.device-context-body { padding: var(--nc-space-4); overflow-wrap: anywhere; }
.device-detail-section { padding-block: var(--nc-space-3); border-block-start: 1px solid var(--nc-divider); }
.device-detail-section h3 { margin: 0 0 var(--nc-space-2); font-size: var(--nc-font-size-sm); }
.device-detail-section dl { display: grid; grid-template-columns: minmax(64px, max-content) minmax(0, 1fr); gap: var(--nc-space-1) var(--nc-space-3); margin: 0; font-size: var(--nc-font-size-sm); }
.device-detail-section dt { color: var(--nc-text-secondary); }
.device-detail-section dd { margin: 0; }
.device-address { font-family: var(--nc-font-family-mono); }
.device-detail-actions { display: flex; flex-wrap: wrap; gap: var(--nc-space-2); margin-block: var(--nc-space-2); }
.device-detail-actions :deep(.el-button) { margin: 0; }
.device-context-glass:not(.compact) { background: var(--nc-bg-elevated); }
@supports (backdrop-filter: blur(12px)) {
  .device-context-glass:not(.compact) {
    background: var(--device-glass-surface);
    backdrop-filter: blur(12px);
  }
}
@media (prefers-reduced-transparency: reduce), (forced-colors: active) {
  .device-context-glass:not(.compact) { background: var(--nc-bg-elevated); backdrop-filter: none; }
}
.device-detail-summary { display: flex; align-items: start; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
.device-detail-summary h2 { flex: 1 1 140px; margin: 0; font-size: 18px; }
.device-status-pill {
  --pill-dot: var(--nc-text-secondary);
  --pill-surface: var(--nc-status-info-bg);
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--pill-surface);
  color: var(--nc-text-primary);
  font-size: 12px;
  line-height: 18px;
  white-space: nowrap;
}
.device-status-pill::before { content: ''; width: 6px; height: 6px; border-radius: 50%; background: var(--pill-dot); }
.device-status-pill[data-tone="success"] { --pill-surface: var(--nc-status-success-bg); --pill-dot: var(--nc-success); }
.device-status-pill[data-tone="warning"] { --pill-surface: var(--nc-status-warning-bg); --pill-dot: var(--nc-warning); }
.device-status-pill[data-tone="danger"] { --pill-surface: var(--nc-status-danger-bg); --pill-dot: var(--nc-danger); }
.device-workspace.is-narrow :deep(.device-groups) { flex-basis: min(var(--device-group-width), 25vw); min-width: 0; max-height: 65dvh; }
.device-workspace.is-narrow :deep(.device-groups.is-collapsed) { flex-basis: 44px; }
.device-list-heading { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--nc-space-2); padding: var(--nc-space-2) var(--nc-space-3); margin-bottom: var(--nc-space-2); }
.device-heading-title { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--nc-space-2); min-width: 0; }
.action-bar { display: flex; flex-wrap: wrap; align-items: center; gap: var(--device-toolbar-gap); }
.action-bar :deep(.el-button), .filter-core-row :deep(.el-input__wrapper) { min-height: var(--nc-control-height); }
.device-list-heading h1 { margin: 0; font-size: var(--nc-font-size-title); }
.device-list-heading small { color: var(--nc-text-secondary); }
.device-main { display: flex; flex: 1; min-width: 0; min-height: 0; flex-direction: column; }
.page-heading, .detail-heading { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 16px; }
.group-list { margin-top: 16px; max-height: 260px; overflow-y: auto; }
.group-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 8px 0; border-bottom: 1px solid var(--el-border-color-lighter); }
.page-heading h1, .detail-heading h2, .detail-section h3 { margin: 0; }
.page-heading p, .detail-heading p { margin: 5px 0 0; color: var(--nc-text-secondary); font-size: 13px; }
.filters { display: grid; gap: 10px; padding: 14px; margin-bottom: 14px; }
.filters--compact { padding: var(--nc-space-2) var(--nc-space-3); margin-bottom: var(--nc-space-2); }
.filter-core-row { display: grid; min-width: 0; grid-template-columns: minmax(220px, 2fr) repeat(4, minmax(140px, 1fr)); align-items: center; gap: 8px; }
.filter-core-row > * { min-width: 0; }
.state-alert { margin-bottom: 14px; }
.device-batch-bar { display: flex; flex-wrap: wrap; align-items: center; gap: var(--device-toolbar-gap); padding: var(--device-toolbar-padding) 12px; margin-bottom: 8px; }
.device-batch-bar { background: var(--el-color-primary-light-9); }
.device-batch-bar > span { font-weight: 600; }
.device-batch-bar > small { color: var(--nc-text-secondary); }
.device-batch-bar :deep(.el-button + .el-button) { margin-inline-start: 0; }
.device-action-group { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; padding-inline-end: 8px; border-inline-end: 1px solid var(--el-border-color); }
.device-action-group :deep(.el-button + .el-button) { margin-inline-start: 0; }
.action-bar > span { margin-right: 4px; color: var(--nc-text-secondary); font-size: 13px; }
.task-summary { margin-bottom: 14px; }
.classification-reason { margin: 14px 0; }
.batch-classification-form { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin: 12px 0; }
.batch-classification-results { margin-top: 12px; }
.delete-results-table { max-height: 420px; overflow: auto; border: 1px solid var(--nc-border); border-radius: 6px; }
.delete-results-row { display: grid; grid-template-columns: minmax(140px, 1fr) minmax(120px, .8fr) 104px minmax(180px, 1.4fr); align-items: center; min-width: 640px; border-bottom: 1px solid var(--nc-divider); }
.delete-results-row:last-child { border-bottom: 0; }
.delete-results-row > span { min-width: 0; padding: 9px 12px; overflow-wrap: anywhere; }
.delete-results-head { position: sticky; top: 0; z-index: 1; background: var(--nc-bg-muted); color: var(--nc-text-secondary); font-size: var(--nc-font-size-sm); font-weight: 600; }
.export-scope-summary { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; margin-bottom: 16px; }
.export-scope-summary span { display: grid; gap: 4px; color: var(--nc-text-secondary); font-size: 13px; }
.export-scope-summary strong { color: var(--nc-text-primary); font-size: 15px; }
.health-check-summary { display: flex; flex-wrap: wrap; gap: 16px; margin-bottom: 12px; color: var(--nc-text-secondary); }
.health-metrics { display: grid; gap: 8px; max-height: 180px; margin-top: 12px; overflow: auto; }
.health-metrics section { display: flex; flex-wrap: wrap; gap: 8px 16px; padding: 8px 0; border-top: 1px solid var(--nc-divider); }
.health-metrics section > strong { flex: 0 0 150px; }
.health-metrics section > span { color: var(--nc-text-secondary); }
.export-scope-options { display: grid; gap: 8px; }
.export-scope-options button { display: grid; gap: 4px; width: 100%; min-height: 62px; padding: 10px 12px; border: 1px solid var(--nc-border); border-radius: 6px; background: var(--nc-surface); color: var(--nc-text-primary); text-align: left; cursor: pointer; }
.export-scope-options button.active { border-color: var(--el-color-primary); background: var(--el-color-primary-light-9); box-shadow: inset 3px 0 0 var(--el-color-primary); }
.export-scope-options button span { color: var(--nc-text-secondary); font-size: 13px; }
.table-card { display: flex; min-height: 0; flex: 1; flex-direction: column; padding: 0 0 12px; overflow: hidden; }
.device-table-host { display: flex; min-height: 0; flex: 1; flex-direction: column; overflow: hidden; }
.device-table-host > .el-empty { flex: 1; }
.device-table-host :deep(.el-table__header th.el-table__cell) { height: 36px; }
.device-table-host :deep(.el-table__body td.el-table__cell) { height: var(--device-row-height); padding-block: var(--device-cell-padding); font-size: var(--device-table-font); }
.device-row-actions { display: flex; align-items: center; justify-content: center; gap: var(--device-action-gap); }
.device-row-actions :deep(.el-button + .el-button) { margin-inline-start: 0; }
.table-card :deep(.el-pagination) { justify-content: flex-end; flex-wrap: wrap; gap: var(--nc-space-1); padding: var(--nc-space-2) var(--nc-space-3) 0; }
.table-card strong, .table-card small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.table-card small { margin-top: 4px; color: var(--nc-text-tertiary); }
.detail-body { min-height: 240px; }
.detail-section { margin-top: 22px; }
.detail-section h3 { margin-bottom: 11px; font-size: 15px; }
.action-row { display: flex; flex-wrap: wrap; gap: 9px; margin-bottom: 12px; }
.command-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 9px 12px; background: var(--nc-bg-muted); border-radius: 7px; }
.command-row + .command-row { margin-top: 8px; }
.command-row code { overflow-wrap: anywhere; }
.device-write-form { max-height: 70vh; padding: 18px 4px 0; overflow-y: auto; }
.write-footer, .write-test-actions { display: flex; align-items: center; gap: 8px; }
.write-footer { justify-content: space-between; flex-wrap: wrap; }
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.form-grid.two-columns { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.form-section { padding: 14px; border: 1px solid var(--el-border-color-lighter); border-radius: 8px; }
.form-section.full-width { margin-top: 14px; }
.form-section summary { cursor: pointer; font-weight: 600; }
.form-section[open] summary { margin-bottom: 14px; }
.form-section h3, .form-section h4 { margin: 0 0 14px; }
.terminal-settings-form { margin-top: 18px; }
.field-warning { margin-left: 10px; color: var(--el-color-warning); font-size: 12px; }
.import-summary { margin-top: 16px; overflow-wrap: anywhere; }
.import-file-picker { display: flex; align-items: center; gap: 12px; margin-top: 18px; }
.import-options { display: grid; grid-template-columns: minmax(260px, 1fr) minmax(260px, 1fr); gap: 16px; margin-top: 16px; }
.import-result-toolbar { display: flex; align-items: center; justify-content: space-between; margin: 12px 0 8px; }
@media (max-width: 760px) { .import-options { grid-template-columns: 1fr; } }
.visually-hidden { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }
@media (max-width: 1500px) { .filter-core-row { grid-template-columns: minmax(220px, 2fr) repeat(2, minmax(150px, 1fr)); } }
@media (max-width: 760px) {  .table-card { min-height: 55dvh; flex: none; } .filters, .form-grid, .form-grid.two-columns, .export-scope-summary, .batch-classification-form { grid-template-columns: 1fr; } .page-heading { align-items: flex-start; } }
.device-detail-drawer { display: contents; }
</style>
