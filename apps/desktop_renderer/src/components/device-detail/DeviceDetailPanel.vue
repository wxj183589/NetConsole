<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { CopyDocument, Edit, FolderOpened, Refresh, View } from '@element-plus/icons-vue'
import { useRouter } from 'vue-router'
import { isFeatureEnabled } from '../../features'
import { t } from '../../i18n/runtime'

import { configArtifactDownloadRequest, submitConfigDiffExport, submitSnapshotConfigDiff } from '../../api/configCollection'
import { useUserSelectedExport } from '../../composables/useUserSelectedExport'
import { useDeviceConsoleTab } from '../../composables/useDeviceConsoleTab'
import {
  getDeviceDetailSection,
  getDeviceRecentChanges,
  getDeviceRecentChangeCounts,
  getDeviceInterfaceDetail,
  updateDeviceInterfaceEngineering,
  getDeviceOverview,
  refreshDeviceDetails,
} from '../../api/deviceManagement'
import { downloadBackendResource, getPlatformAdapter } from '../../platform/runtime'
import { useTaskStore } from '../../stores/tasks'
import NcDataTable from '../table/NcDataTable.vue'
import LldpIncidentDialog from './LldpIncidentDialog.vue'
import NcMultiValueFilter from '../table/NcMultiValueFilter.vue'
import type { NcColumnValueType, NcTableColumn } from '../table/NcTableColumn'
import type { TaskStatus } from '../../types/task'
import type {
  DeviceConnectionTest,
  DeviceBusinessAssociationRecord,
  DeviceDataSource,
  DeviceDetailCapabilityInfo,
  DeviceDetailRecord,
  DeviceDetailSource,
  DeviceDetailSectionResponse,
  DeviceDetailSection,
  DeviceDetailSectionPage,
  DeviceDetailHistoryPage,
  DeviceRecentChangeCount,
  DeviceOverviewResponse,
  DeviceTaskReference,
} from '../../types/deviceManagement'
import type { ConfigTaskReference } from '../../types/configCollection'
import { displayInterfaceName } from '../../utils/interfaceName'
import { formatDeviceVendor } from '../../types/deviceManagement'

type DetailMode = 'drawer' | 'page'

interface Props {
  deviceUuid: string
  mode: DetailMode
  opticalHistoryInterface?: string
  overview?: DeviceOverviewResponse | null
  connectionTest?: DeviceConnectionTest | null
}

interface RecentChangesPage extends DeviceDetailHistoryPage {
  kind: 'interface' | 'optical' | 'lldp'
  object_name: string
}

interface DeviceTaskWindowBridge {
  openTaskWindow(context: { taskId?: string; module: 'devices'; status?: TaskStatus }): Promise<{ success: boolean; error?: string }>
}

const props = withDefaults(defineProps<Props>(), {
  overview: null,
  connectionTest: null,
})

const emit = defineEmits<{
  (event: 'full-detail'): void
  (event: 'edit', deviceUuid: string): void
  (event: 'terminal', deviceUuid: string): void
}>()

const router = useRouter()
const { openDeviceConsoleTab } = useDeviceConsoleTab()
const taskStore = useTaskStore()
const overview = ref<DeviceOverviewResponse | null>(props.overview)
const loading = ref(false)
const error = ref('')
const selectedSection = ref<DeviceDetailSection>('overview')

function openConsole(): void {
  if (!overview.value) return
  void openDeviceConsoleTab({
    deviceUuid: overview.value.device_uuid,
    deviceName: overview.value.name,
    primaryAddress: overview.value.primary_address,
  })
}
const connectionTest = ref<DeviceConnectionTest | null>(props.connectionTest)
const sectionLoading = reactive<Record<string, boolean>>({})
const sectionErrors = reactive<Record<string, string>>({})
const sectionPages = ref<Partial<Record<Exclude<DeviceDetailSection, 'overview'>, DeviceDetailSectionPage>>>({})
const sectionCache = new Map<string, DeviceDetailSectionPage>()
const sectionQuery = reactive({
  search: '',
  status: [] as string[],
  severity: [] as string[],
  interface_type: [] as string[],
  admin_status: [] as string[],
  physical_status: [] as string[],
  protocol_status: [] as string[],
  media_type: [] as string[],
  linked_only: false,
  snapshot_type: [] as string[],
  sort_by: '',
  sort_order: 'asc' as 'asc' | 'desc',
  page: 1,
  page_size: 50,
})
const selectedRecord = ref<DeviceDetailRecord | null>(null)
const selectedRecordSection = ref<DeviceDetailSection>('overview')
const lldpIncidentsVisible = ref(false)
const recordDetailVisible = ref(false)
const configurationSelection = ref<number[]>([])
const userSelectedExport = useUserSelectedExport()
const savedArtifactCapability = ref('')
const recentVisible = ref(false)
const recentLoading = ref(false)
const recentError = ref('')
const recentPage = ref<RecentChangesPage | null>(null)
const recentChangeCounts = ref<DeviceRecentChangeCount[]>([])
const recentChangeSummaryLoading = ref(false)
const recentChangeSummaryError = ref('')
const recentChangeSummaryReady = ref(false)
const recentInvariantWarnings = new Set<string>()
const refreshTaskId = ref('')
let loadGeneration = 0
let sectionLoadGeneration = 0
let recentLoadGeneration = 0
let recentChangeSummaryGeneration = 0
let interfaceDetailGeneration = 0
let interfaceDetailAbortController: AbortController | null = null
const interfaceEngineeringVisible = ref(false)
const interfaceEngineeringRow = ref<DeviceDetailRecord | null>(null)
const interfaceEngineeringForm = reactive({
  project_phase_override: null as string | null,
  debugging_status_override: null as 'included' | 'excluded' | 'unspecified' | null,
  collect_enabled_override: null as boolean | null,
  reason: '',
})
const pollingConsumer = 'device-detail-panel'

const detailSectionOrder: DeviceDetailSection[] = [
  'overview', 'interfaces', 'optical', 'lldp', 'configuration', 'tasks', 'business',
]

const sectionLabels: Record<DeviceDetailSection, string> = {
  overview: '概览',
  interfaces: '接口',
  optical: '光模块',
  lldp: 'LLDP',
  configuration: '配置',
  tasks: '任务记录',
  business: '关联业务',
}

function detailColumn(
  label: string,
  key: string,
  valueType: NcColumnValueType = 'text',
  options: Partial<NcTableColumn<DeviceDetailRecord>> = {},
): NcTableColumn<DeviceDetailRecord> {
  return {
    key,
    label,
    valueType,
    ...(valueType === 'description' ? { align: 'left' as const, alignmentReason: 'description' } : {}),
    ...(valueType === 'error' ? { align: 'left' as const, alignmentReason: 'long-text' } : {}),
    displayValue: (row) => formatEnumeratedValue(key, row[key], row),
    ...options,
  }
}

const capabilityColumns: NcTableColumn<DeviceDetailCapabilityInfo>[] = [
  { key: 'capability_id', label: '能力标识', valueType: 'name' },
  { key: 'available', label: '可用', valueType: 'status' },
  { key: 'executable', label: '可执行', valueType: 'status' },
  { key: 'source', label: '来源', valueType: 'text' },
  { key: 'profile_id', label: '画像 ID', valueType: 'text' },
  { key: 'profile_version', label: '画像版本', valueType: 'number' },
  { key: 'compatibility', label: '兼容性', valueType: 'status' },
  { key: 'risk', label: '风险', valueType: 'status' },
  { key: 'real_device_status', label: '设备状态', valueType: 'status' },
  { key: 'reason', label: '原因', valueType: 'error', align: 'left', alignmentReason: 'long-text' },
]

const columnsBySection: Record<Exclude<DeviceDetailSection, 'overview'>, NcTableColumn<DeviceDetailRecord>[]> = {
  interfaces: [
    detailColumn('接口', 'interface_name', 'port', { fixed: 'left', minWidth: 180 }),
    detailColumn('综合状态', 'link_status', 'status'),
    detailColumn('管理状态', 'admin_status', 'status'),
    detailColumn('物理状态', 'physical_status', 'status'),
    detailColumn('协议状态', 'protocol_status', 'status'),
    detailColumn('速率', 'speed', 'rate'),
    detailColumn('双工', 'duplex', 'status'),
    detailColumn('介质', 'media_type', 'status'),
    detailColumn('接口类别', 'category', 'status'),
    detailColumn('工程阶段', 'engineering_project_phase', 'status'),
    detailColumn('调试范围', 'engineering_debugging_status', 'status'),
    detailColumn('收集范围', 'engineering_collect_enabled', 'status'),
    detailColumn('属性来源', 'engineering_scope_source', 'status'),
    detailColumn('端口模式', 'port_mode', 'status', {
      displayValue: (row) => formatEnumeratedValue('port_mode', row.port_mode || row.port_status, row),
    }),
    detailColumn('PVID', 'pvid', 'number'),
    detailColumn('VLAN', 'vlan', 'description'),
    detailColumn('描述', 'description', 'description'),
    detailColumn('采集时间', 'collected_at', 'datetime'),
  ],
  optical: [
    detailColumn('接口', 'interface_name', 'port', { fixed: 'left' }),
    detailColumn('严重性', 'severity', 'status'),
    detailColumn('严重性原因', 'severity_reason', 'error'),
    detailColumn('光衰告警', 'rx_alarm_status', 'status'),
    detailColumn('接收功率', 'rx_power', 'number'),
    detailColumn('发送功率', 'tx_power', 'number'),
    detailColumn('温度', 'temperature', 'number'),
    detailColumn('电压', 'voltage', 'number'),
    detailColumn('偏置电流', 'bias_current', 'number'),
    detailColumn('模块型号', 'module_model', 'name'),
    detailColumn('序列号', 'module_serial_number', 'text'),
    detailColumn('厂商', 'module_vendor'),
    detailColumn('波长', 'wavelength', 'number'),
    detailColumn('传输距离', 'transmission_distance', 'text'),
    detailColumn('连接器', 'connector_type'),
    detailColumn('采集时间', 'collected_at', 'datetime'),
  ],
  lldp: [
    detailColumn('本地接口', 'local_interface', 'port', { fixed: 'left' }),
    detailColumn(t('device_archive.lldp_status', '邻居状态'), 'neighbor_present', 'status', { displayValue: (row) => lldpPresence(row.neighbor_present) }),
    detailColumn('邻居系统名', 'neighbor_sysname', 'name'),
    detailColumn('邻居 MAC', 'neighbor_mac', 'mac'),
    detailColumn('邻居接口', 'neighbor_interface', 'port'),
    detailColumn('邻居 IP', 'neighbor_ip', 'ip'),
    detailColumn('PVID', 'pvid', 'number'),
    detailColumn('TTL', 'ttl', 'number'),
    detailColumn('邻居描述', 'port_description', 'description'),
    detailColumn(t('device_archive.lldp_last_seen', '最后发现时间'), 'last_seen_at', 'datetime'),
    detailColumn(t('device_archive.lldp_first_missing', '首次消失时间'), 'first_missing_at', 'datetime'),
    detailColumn('采集时间', 'collected_at', 'datetime'),
  ],
  configuration: [
    detailColumn('配置类型', 'snapshot_type', 'text', { fixed: 'left' }),
    detailColumn('时间', 'timestamp', 'datetime'),
    detailColumn('文件名', 'filename', 'description'),
    detailColumn('大小', 'size_bytes', 'number'),
    detailColumn('SHA-256', 'sha256', 'description'),
    detailColumn('错误摘要', 'error_summary', 'error'),
  ],
  tasks: [
    detailColumn('任务', 'task_name', 'name', { fixed: 'left' }),
    detailColumn('状态', 'status', 'status'),
    detailColumn('阶段', 'stage'),
    detailColumn('消息', 'message', 'description'),
    detailColumn('耗时', 'duration_seconds', 'duration'),
    detailColumn('更新时间', 'updated_time', 'datetime'),
    detailColumn('错误摘要', 'error_summary', 'error'),
  ],
  business: [
    detailColumn('业务对象', 'name', 'name', { fixed: 'left' }),
    detailColumn('类型', 'association_type'),
    detailColumn('状态', 'status', 'status', { displayValue: (row) => businessStatusText(row) }),
    detailColumn('关联标识', 'association_id', 'text'),
    detailColumn('本地接口', 'local_interface', 'port'),
    detailColumn('邻居地址', 'peer_address', 'ip'),
    detailColumn('链路状态', 'trackside_link_status', 'status'),
    detailColumn('交换机接收功率', 'switch_rx_power', 'number'),
    detailColumn('AP 接收功率', 'ap_rx_power', 'number'),
    detailColumn('更新时间', 'updated_at', 'datetime'),
  ],
}

const sortableKeysBySection: Partial<Record<DeviceDetailSection, ReadonlySet<string>>> = {
  interfaces: new Set([
    'interface_name', 'link_status', 'admin_status', 'physical_status', 'protocol_status',
    'speed', 'duplex', 'media_type', 'category', 'port_mode', 'pvid', 'description', 'collected_at',
  ]),
  optical: new Set([
    'interface_name', 'rx_power', 'tx_power', 'temperature', 'voltage', 'bias_current',
    'module_model', 'module_serial_number', 'module_vendor', 'wavelength',
    'transmission_distance', 'connector_type', 'collected_at',
  ]),
  lldp: new Set([
    'local_interface', 'neighbor_sysname', 'neighbor_mac', 'neighbor_interface',
    'neighbor_ip', 'pvid', 'ttl', 'port_description', 'collected_at',
  ]),
}

const visibleSections = computed<DeviceDetailSection[]>(() => {
  const response = overview.value
  if (!response) return ['overview']
  return detailSectionOrder.filter((section) => response.visible_sections.includes(section))
})

const currentPage = computed(() => {
  if (selectedSection.value === 'overview') return null
  return sectionPages.value[selectedSection.value]
})

const currentColumns = computed(() => {
  if (selectedSection.value === 'overview') return []
  const sortableKeys = sortableKeysBySection[selectedSection.value]
  return columnsBySection[selectedSection.value].map((column) => (
    sortableKeys?.has(column.key) ? { ...column, sortable: 'custom' as const } : column
  ))
})
const currentRows = computed(() => currentPage.value?.items ?? [])

function openInterfaceEngineering(row: DeviceDetailRecord): void {
  const scope = (row.engineering_scope || {}) as Record<string, unknown>
  interfaceEngineeringRow.value = row
  interfaceEngineeringForm.project_phase_override = scope.project_phase_source === 'custom' ? String(scope.project_phase || '') : null
  interfaceEngineeringForm.debugging_status_override = scope.debugging_status_source === 'custom' ? (String(scope.debugging_status || '') as 'included' | 'excluded' | 'unspecified') : null
  interfaceEngineeringForm.collect_enabled_override = scope.collect_enabled_source === 'custom' ? Boolean(scope.collect_enabled) : null
  interfaceEngineeringForm.reason = String(scope.reason || '')
  interfaceEngineeringVisible.value = true
}

async function saveInterfaceEngineering(): Promise<void> {
  const row = interfaceEngineeringRow.value
  if (!row) return
  const name = String(row.interface_name || row.name || '').trim()
  if (!name) return
  try {
    await updateDeviceInterfaceEngineering(props.deviceUuid, name, { ...interfaceEngineeringForm })
    interfaceEngineeringVisible.value = false
    await loadSection('interfaces', true)
    ElMessage.success('接口工程属性已保存')
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '接口工程属性保存失败')
  }
}
const actionSections: DeviceDetailSection[] = ['interfaces', 'optical', 'lldp', 'configuration', 'tasks', 'business']
const currentTableColumns = computed<NcTableColumn<DeviceDetailRecord>[]>(() => [
  ...(selectedSection.value === 'configuration' ? [{
    key: 'selection', label: '', valueType: 'selection' as const, fixed: 'left' as const, hideable: false,
  }] : []),
  ...currentColumns.value,
  ...(actionSections.includes(selectedSection.value) ? [{
    key: 'actions',
    label: '操作',
    valueType: 'actions' as const,
    cellKind: 'actions' as const,
    actionLabels: ['最近变化', '详情', '任务中心', '下载'],
  }] : []),
])
const recentRows = computed(() => (recentPage.value?.items ?? []) as unknown as DeviceDetailRecord[])
const recentColumns = computed<NcTableColumn<DeviceDetailRecord>[]>(() => {
  const kind = recentPage.value?.kind
  if (kind === 'interface') return [
    detailColumn('采集时间', 'collected_at', 'datetime'), detailColumn('接口', 'interface_name', 'port'),
    detailColumn('综合状态', 'link_status', 'status'), detailColumn('管理状态', 'admin_status', 'status'),
    detailColumn('物理状态', 'physical_status', 'status'), detailColumn('协议状态', 'protocol_status', 'status'),
    detailColumn('速率', 'speed', 'rate'), detailColumn('双工', 'duplex', 'status'),
    detailColumn('介质', 'media_type', 'status'), detailColumn('接口类别', 'category', 'status'),
    detailColumn('端口模式', 'port_mode', 'status', {
      displayValue: (row) => formatEnumeratedValue('port_mode', row.port_mode || row.port_status, row),
    }),
    detailColumn('PVID', 'pvid', 'number'), detailColumn('VLAN', 'vlan', 'description'),
    detailColumn('描述', 'description', 'description'),
  ]
  if (kind === 'optical') return [
    detailColumn('采集时间', 'collected_at', 'datetime'), detailColumn('接口', 'interface_name', 'port'),
    detailColumn('严重性', 'severity', 'status'), detailColumn('严重性原因', 'severity_reason', 'error'),
    detailColumn('光衰告警', 'rx_alarm_status', 'status'),
    detailColumn('接收功率', 'rx_power', 'number'), detailColumn('发送功率', 'tx_power', 'number'),
    detailColumn('温度', 'temperature', 'number'), detailColumn('电压', 'voltage', 'number'),
    detailColumn('偏置电流', 'bias_current', 'number'), detailColumn('模块型号', 'module_model', 'name'),
    detailColumn('序列号', 'module_serial_number'), detailColumn('厂商', 'module_vendor'),
    detailColumn('波长', 'wavelength', 'number'), detailColumn('传输距离', 'transmission_distance'),
    detailColumn('连接器', 'connector_type'),
  ]
  return [
    detailColumn('采集时间', 'collected_at', 'datetime'), detailColumn('本地接口', 'local_interface', 'port'),
    detailColumn('邻居系统名', 'neighbor_sysname', 'name'), detailColumn('邻居 MAC', 'neighbor_mac', 'mac'),
    detailColumn('邻居接口', 'neighbor_interface', 'port'), detailColumn('邻居 IP', 'neighbor_ip', 'ip'),
    detailColumn('PVID', 'pvid', 'number'), detailColumn('TTL', 'ttl', 'number'),
    detailColumn('邻居描述', 'port_description', 'description'),
    detailColumn('关联状态', 'association_status', 'status'),
  ]
})
const publicDeviceTasks = computed(() => taskStore.tasks.filter((task) => task.module === 'devices' || task.owner === 'web_device_management' || task.type.startsWith('device_')))
const sectionFilterOptions: Partial<Record<DeviceDetailSection, Array<{ label: string; value: string }>>> = {
  interfaces: [
    { label: '链路 UP', value: 'UP' },
    { label: '管理关闭', value: 'ADMIN_DOWN' },
    { label: '物理 Down', value: 'PHYSICAL_DOWN' },
    { label: '协议 Down', value: 'PROTOCOL_DOWN' },
    { label: '未知', value: 'UNKNOWN' },
  ],
  optical: [
    { label: '正常', value: 'normal' },
    { label: '提示', value: 'notice' },
    { label: '警告', value: 'warning' },
    { label: '告警', value: 'alarm' },
    { label: '链路异常', value: 'link_abnormal' },
    { label: '无光', value: 'no_light' },
    { label: '无光模块', value: 'no_module' },
    { label: '未知', value: 'unknown' },
  ],
  tasks: [
    { label: '等待中', value: 'PENDING' },
    { label: '启动中', value: 'STARTING' },
    { label: '运行中', value: 'RUNNING' },
    { label: '停止中', value: 'STOPPING' },
    { label: '已完成', value: 'COMPLETED' },
    { label: '失败', value: 'FAILED' },
    { label: '已取消', value: 'CANCELLED' },
  ],
  configuration: [
    { label: '运行配置', value: 'running' },
    { label: '保存配置', value: 'saved' },
    { label: '差异配置', value: 'diff' },
  ],
}

function getSectionFilterOptions(section: DeviceDetailSection): Array<{ label: string; value: string }> {
  return sectionFilterOptions[section] ?? []
}

function filterValues(options: Array<{ label: string; value: string }>): string[] {
  return options.map((option) => option.value)
}

function filterLabels(options: Array<{ label: string; value: string }>): Record<string, string> {
  return Object.fromEntries(options.map((option) => [option.value, option.label]))
}

const binaryInterfaceStatusOptions = [
  { label: 'Up', value: 'up' },
  { label: 'Down', value: 'down' },
]
const interfaceMediaOptions = [
  { label: '光口', value: 'optical' },
  { label: '电口', value: 'electric' },
]

const terminalRefreshStatuses = new Set(['COMPLETED', 'FAILED', 'CANCELLED'])
watch(
  () => refreshTaskId.value ? taskStore.tasks.find((task) => task.id === refreshTaskId.value)?.status || '' : '',
  async (status, previousStatus) => {
    if (!status || status === previousStatus || !terminalRefreshStatuses.has(status)) return
    refreshTaskId.value = ''
    await reloadAfterRefresh()
  },
)

watch(() => props.connectionTest, (value) => { connectionTest.value = value ?? null })
watch(() => props.overview, (value) => {
  overview.value = value ?? null
  selectedSection.value = 'overview'
  clearSectionState()
})
watch(() => props.deviceUuid, (deviceUuid, previousDeviceUuid) => {
  if (deviceUuid !== previousDeviceUuid) {
    recentChangeCounts.value = []
    recentChangeSummaryReady.value = false
    recentChangeSummaryError.value = ''
  }
  interfaceDetailGeneration += 1
  interfaceDetailAbortController?.abort()
  interfaceDetailAbortController = null
  void initialize()
})

onMounted(() => {
  taskStore.acquirePolling(pollingConsumer)
  void initialize()
})

onBeforeUnmount(() => {
  loadGeneration += 1
  interfaceDetailGeneration += 1
  interfaceDetailAbortController?.abort()
  interfaceDetailAbortController = null
  refreshTaskId.value = ''
  sectionLoadGeneration += 1
  recentLoadGeneration += 1
  recentChangeSummaryGeneration += 1
  taskStore.releasePolling(pollingConsumer)
})

async function initialize(): Promise<void> {
  const generation = ++loadGeneration
  clearSectionState()
  selectedSection.value = 'overview'
  error.value = ''
  connectionTest.value = props.connectionTest ?? null
  void loadRecentChangeCounts()
  if (props.overview) {
    overview.value = props.overview
    return
  }
  overview.value = null
  loading.value = true
  try {
    const result = await getDeviceOverview(props.deviceUuid)
    if (generation === loadGeneration) {
      overview.value = result
      const interfaceName = props.opticalHistoryInterface
      if (interfaceName && visibleSections.value.includes('optical')) {
        void activateSection('optical', interfaceName)
        void loadRecentChanges('optical', interfaceName)
      }
    }
  } catch (cause) {
    if (generation === loadGeneration) error.value = errorMessage(cause, '设备详情加载失败')
  } finally {
    if (generation === loadGeneration) loading.value = false
  }
}

function clearSectionState(): void {
  sectionLoadGeneration += 1
  recentLoadGeneration += 1
  recentVisible.value = false
  recentPage.value = null
  recentError.value = ''
  sectionPages.value = {}
  configurationSelection.value = []
  sectionCache.clear()
  for (const key of Object.keys(sectionLoading)) delete sectionLoading[key]
  for (const key of Object.keys(sectionErrors)) delete sectionErrors[key]
}

async function activateSection(name: string | number, search = ''): Promise<void> {
  const section = String(name) as DeviceDetailSection
  if (section === 'overview' || !visibleSections.value.includes(section)) return
  selectedSection.value = section
  sectionQuery.search = search
  sectionQuery.status = []
  sectionQuery.severity = []
  sectionQuery.interface_type = []
  sectionQuery.admin_status = []
  sectionQuery.physical_status = []
  sectionQuery.protocol_status = []
  sectionQuery.media_type = []
  sectionQuery.linked_only = false
  sectionQuery.snapshot_type = []
  sectionQuery.sort_by = ''
  sectionQuery.sort_order = 'asc'
  sectionQuery.page = 1
  await loadSection(section, false)
}

async function loadSection(section = selectedSection.value as Exclude<DeviceDetailSection, 'overview'>, resetPage = false): Promise<void> {
  if (!overview.value) return
  const generation = ++sectionLoadGeneration
  if (section === 'configuration') configurationSelection.value = []
  if (resetPage) sectionQuery.page = 1
  const query = {
    page: sectionQuery.page,
    page_size: sectionQuery.page_size,
    search: ['interfaces', 'optical', 'lldp'].includes(section) ? sectionQuery.search.trim() : undefined,
    status: ['interfaces', 'tasks'].includes(section) ? sectionQuery.status : undefined,
    severity: section === 'optical' ? sectionQuery.severity : undefined,
    interface_type: section === 'interfaces' ? sectionQuery.interface_type : undefined,
    admin_status: section === 'interfaces' ? sectionQuery.admin_status : undefined,
    physical_status: section === 'interfaces' ? sectionQuery.physical_status : undefined,
    protocol_status: section === 'interfaces' ? sectionQuery.protocol_status : undefined,
    media_type: section === 'interfaces' ? sectionQuery.media_type : undefined,
    linked_only: section === 'lldp' ? sectionQuery.linked_only : undefined,
    snapshot_type: section === 'configuration' ? sectionQuery.snapshot_type : undefined,
    sort_by: ['interfaces', 'optical', 'lldp'].includes(section) ? sectionQuery.sort_by || undefined : undefined,
    sort_order: ['interfaces', 'optical', 'lldp'].includes(section) && sectionQuery.sort_by ? sectionQuery.sort_order : undefined,
  }
  const cacheKey = [
    section,
    query.page,
    query.page_size,
    query.search,
    Array.isArray(query.status) ? query.status.join(',') : String(query.status || ''),
    Array.isArray(query.severity) ? query.severity.join(',') : String(query.severity || ''),
    Array.isArray(query.interface_type) ? query.interface_type.join(',') : String(query.interface_type || ''),
    Array.isArray(query.admin_status) ? query.admin_status.join(',') : String(query.admin_status || ''),
    Array.isArray(query.physical_status) ? query.physical_status.join(',') : String(query.physical_status || ''),
    Array.isArray(query.protocol_status) ? query.protocol_status.join(',') : String(query.protocol_status || ''),
    Array.isArray(query.media_type) ? query.media_type.join(',') : String(query.media_type || ''),
    query.linked_only ? '1' : '0',
    Array.isArray(query.snapshot_type) ? query.snapshot_type.join(',') : String(query.snapshot_type || ''),
    query.sort_by || '',
    query.sort_order || '',
  ].join('|')
  const cached = sectionCache.get(cacheKey)
  if (cached) {
    sectionPages.value[section] = cached
    return
  }
  sectionLoading[section] = true
  sectionErrors[section] = ''
  try {
    const result = normalizeSectionResponse(section, await getDeviceDetailSection(props.deviceUuid, section, query))
    if (generation !== sectionLoadGeneration) return
    sectionCache.set(cacheKey, result)
    sectionPages.value[section] = result
  } catch (cause) {
    if (generation === sectionLoadGeneration) sectionErrors[section] = errorMessage(cause, `${sectionLabels[section]}加载失败`)
  } finally {
    if (generation === sectionLoadGeneration) sectionLoading[section] = false
  }
}

function handleSectionSortChange(sort: { prop?: string; order?: 'ascending' | 'descending' | null }): void {
  const section = selectedSection.value
  if (!['interfaces', 'optical', 'lldp'].includes(section)) return
  const prop = String(sort.prop || '')
  if (sort.order && !sortableKeysBySection[section]?.has(prop)) return
  sectionQuery.sort_by = sort.order ? prop : ''
  sectionQuery.sort_order = sort.order === 'descending' ? 'desc' : 'asc'
  sectionQuery.page = 1
  void loadSection(section as Exclude<DeviceDetailSection, 'overview'>)
}

function mapBusinessAssociation(item: DeviceBusinessAssociationRecord): DeviceDetailRecord {
  const base: DeviceDetailRecord = {
    association_type: item.association_type,
    association_id: item.association_id,
    name: item.name,
    status: item.status,
    local_interface: item.local_interface,
    peer_address: item.peer_address,
    updated_at: item.updated_at,
  }
  if (item.association_type === 'trackside_ap') {
    return {
      ...base,
      trackside_link_status: item.trackside_ap?.link_status,
      switch_rx_power: item.trackside_ap?.switch_rx_power,
      ap_rx_power: item.trackside_ap?.ap_rx_power,
    }
  }
  if (item.association_type === 'fit_ap') {
    return {
      ...base,
      ac_mac: item.fit_ap?.mac_address,
      optical_status: item.fit_ap?.optical_status,
      optical_rx_power: item.fit_ap?.optical_rx_power,
    }
  }
  if (item.association_type === 'online_mr_session') {
    return {
      ...base,
      mr_session_id: item.association_id.startsWith('online-mr-session:')
        ? item.association_id.slice('online-mr-session:'.length)
        : undefined,
      mr_site_id: item.online_mr_session?.site_id,
      mr_started_at: item.online_mr_session?.started_at,
      mr_stopped_at: item.online_mr_session?.stopped_at,
      mr_executor_kind: item.online_mr_session?.executor_kind,
      mr_has_raw_data: item.online_mr_session?.has_raw_data,
      mr_has_parsed_data: item.online_mr_session?.has_parsed_data,
      mr_has_package: item.online_mr_session?.has_package,
      mr_mesh_available: item.online_mr_session?.mesh_available,
      mr_rssi_available: item.online_mr_session?.rssi_available,
      mr_fping_available: item.online_mr_session?.fping_available,
      mr_iperf_available: item.online_mr_session?.iperf_available,
    }
  }
  return base
}

function normalizeSectionResponse(
  section: Exclude<DeviceDetailSection, 'overview'>,
  response: DeviceDetailSectionResponse,
): DeviceDetailSectionPage {
  const rawItems = response.items ?? []
  const items = rawItems.map((item) => {
    if (section === 'business') return mapBusinessAssociation(item as unknown as DeviceBusinessAssociationRecord)
    if (section === 'interfaces' && item.name !== undefined && item.interface_name === undefined) return { ...item, interface_name: item.name }
    if (section === 'lldp' && item.neighbor_system_name !== undefined && item.neighbor_sysname === undefined) return { ...item, neighbor_sysname: item.neighbor_system_name }
    if (section === 'configuration' && item.snapshot_type !== undefined && item.key === undefined) return { ...item, key: item.snapshot_type }
    if (section === 'tasks' && item.updated_time === undefined && item.updated_at !== undefined) return { ...item, updated_time: item.updated_at }
    return item
  })
  return {
    section,
    items,
    total: response.total ?? items.length,
    page: response.page ?? 1,
    page_size: response.page_size ?? 50,
    total_pages: response.total_pages ?? 1,
    fetched_at: response.source.collected_at ?? undefined,
    source: response.source,
    task_id: response.source.task_id ?? response.task_id ?? '',
    truncated: response.truncated ?? false,
  }
}

async function refreshCurrentSection(): Promise<void> {
  if (selectedSection.value === 'overview') {
    await initialize()
    return
  }
  for (const key of [...sectionCache.keys()]) if (key.startsWith(`${selectedSection.value}|`)) sectionCache.delete(key)
  await loadSection(selectedSection.value, false)
}

async function refreshAll(): Promise<void> {
  if (!overview.value?.command_profile?.executable) {
    ElMessage.warning(`设备详情刷新不可用：${formatValue(overview.value?.command_profile?.reason)}`)
    return
  }
  try {
    const result = await refreshDeviceDetails(props.deviceUuid)
    refreshTaskId.value = result.task_id
    await presentTasks([{
      task_id: result.task_id,
      task_status: result.status,
      action: result.operation_id,
      artifact_id: '',
      available: false,
      sha256: '',
      size_bytes: 0,
      message: result.message ?? '',
    }], result.reused ? '设备详情刷新任务已复用' : '设备详情刷新任务已提交')
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '设备详情刷新失败'))
  }
}

async function presentTasks(tasks: DeviceTaskReference[], message: string): Promise<void> {
  const task = tasks[0]
  if (!task) return
  let taskStoreRefreshed = true
  try {
    await taskStore.refresh()
  } catch {
    taskStoreRefreshed = false
  }
  const publicTask = publicDeviceTasks.value.find((item) => item.id === task.task_id)
  let taskWindowOpened = true
  try {
    taskWindowOpened = await openTaskWindow(publicTask?.id || task.task_id, publicTask?.status)
  } catch {
    taskWindowOpened = false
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

async function reloadAfterRefresh(): Promise<void> {
  const loadedSections = [...new Set([...sectionCache.keys()].map((key) => key.split('|')[0] as Exclude<DeviceDetailSection, 'overview'>))]
  const activeSection = selectedSection.value
  await initialize()
  const sectionsToReload = loadedSections.includes(activeSection as Exclude<DeviceDetailSection, 'overview'>)
    ? loadedSections
    : [...loadedSections, ...(activeSection === 'overview' ? [] : [activeSection as Exclude<DeviceDetailSection, 'overview'>])]
  for (const section of sectionsToReload) {
    if (!visibleSections.value.includes(section)) continue
    selectedSection.value = section
    await loadSection(section, false)
  }
  selectedSection.value = visibleSections.value.includes(activeSection) ? activeSection : 'overview'
}

async function openTaskWindow(taskId = '', status?: TaskStatus): Promise<boolean> {
  const context = {
    ...(taskId ? { taskId } : {}),
    module: 'devices' as const,
    ...(status ? { status } : {}),
  }
  const bridge = window.netconsoleDesktop as (typeof window.netconsoleDesktop & Partial<DeviceTaskWindowBridge>) | undefined
  if (bridge?.openTaskWindow) {
    const result = await bridge.openTaskWindow(context)
    if (!result.success) ElMessage.error(result.error || '任务中心打开失败')
    return result.success
  }
  await router.push({ name: 'tasks', query: { module: 'devices', ...(taskId ? { task_id: taskId } : {}) } })
  return true
}

function recentKindForSection(section: DeviceDetailSection): 'interface' | 'optical' | 'lldp' | null {
  return section === 'interfaces' ? 'interface' : section === 'optical' ? 'optical' : section === 'lldp' ? 'lldp' : null
}

function recentObjectName(section: DeviceDetailSection, row: DeviceDetailRecord): string {
  return recordText(row, section === 'lldp' ? 'local_interface' : 'interface_name')
}

const recentChangeCountMap = computed(() => new Map(
  recentChangeCounts.value.map((item) => [
    `${item.kind}:${item.object_name.trim().toLowerCase()}`,
    Number(item.recent_count) || 0,
  ]),
))

function recentCount(section: DeviceDetailSection, row: DeviceDetailRecord): number {
  const kind = recentKindForSection(section)
  const objectName = recentObjectName(section, row)
  if (!kind || !objectName) return 0
  const count = recentChangeCountMap.value.get(`${kind}:${objectName.trim().toLowerCase()}`) || 0
  if (count > 10) {
    const warningKey = `${kind}:${objectName.trim().toLowerCase()}`
    if (!recentInvariantWarnings.has(warningKey)) {
      recentInvariantWarnings.add(warningKey)
      console.warn(`[RECENT_CHANGE_UI_INVARIANT] ${warningKey} has ${count} recent changes; expected <=10`)
    }
  }
  return count
}

function recentSummaryText(): string {
  if (recentChangeSummaryError.value) return '加载最近变化失败'
  if (recentChangeSummaryLoading.value || !recentChangeSummaryReady.value) return '最近变化加载中'
  return '最近变化：暂无'
}

async function loadRecentChangeCounts(): Promise<void> {
  const generation = ++recentChangeSummaryGeneration
  const previousCounts = recentChangeCounts.value
  const previousReady = recentChangeSummaryReady.value
  recentChangeSummaryLoading.value = true
  recentChangeSummaryError.value = ''
  recentChangeSummaryReady.value = false
  try {
    const result = await getDeviceRecentChangeCounts(props.deviceUuid)
    if (generation === recentChangeSummaryGeneration) {
      recentChangeCounts.value = result.items || []
      recentChangeSummaryReady.value = true
    }
  } catch (cause) {
    if (generation === recentChangeSummaryGeneration) {
      recentChangeCounts.value = previousCounts
      recentChangeSummaryReady.value = previousReady
      recentChangeSummaryError.value = errorMessage(cause, '加载最近变化失败')
    }
  } finally {
    if (generation === recentChangeSummaryGeneration) recentChangeSummaryLoading.value = false
  }
}

async function openRecentChanges(section: DeviceDetailSection, row: DeviceDetailRecord): Promise<void> {
  const kind = recentKindForSection(section)
  const objectName = recentObjectName(section, row)
  if (!kind || !objectName) return
  if (recentCount(section, row) <= 0) return
  await loadRecentChanges(kind, objectName)
}

async function loadRecentChanges(kind: RecentChangesPage['kind'], objectName: string): Promise<void> {
  recentVisible.value = true
  recentLoading.value = true
  recentError.value = ''
  const previousPage = recentPage.value?.kind === kind && recentPage.value.object_name === objectName
    ? recentPage.value : null
  recentPage.value = previousPage
  const generation = ++recentLoadGeneration
  try {
    const result = await getDeviceRecentChanges(props.deviceUuid, kind, objectName, 1, 10)
    if (generation === recentLoadGeneration) recentPage.value = flattenRecentPage(result, kind, objectName)
  } catch (cause) {
    if (generation === recentLoadGeneration) {
      recentPage.value = previousPage
      recentError.value = errorMessage(cause, '加载最近变化失败')
    }
  } finally {
    if (generation === recentLoadGeneration) recentLoading.value = false
  }
}

function flattenRecentPage(page: DeviceDetailHistoryPage, kind: RecentChangesPage['kind'], objectName: string): RecentChangesPage {
  return {
    ...page,
    kind,
    object_name: objectName,
    items: page.items.map((item) => ({ ...item, ...item.values })),
  }
}

function recordText(row: DeviceDetailRecord, key: string): string {
  const value = row[key]
  return value === null || value === undefined ? '' : String(value)
}

function openRecordDetail(section: DeviceDetailSection, row: DeviceDetailRecord): void {
  selectedRecordSection.value = section
  selectedRecord.value = row
  recordDetailVisible.value = true
}

async function openRowDetail(section: DeviceDetailSection, row: DeviceDetailRecord): Promise<void> {
  const generation = ++interfaceDetailGeneration
  interfaceDetailAbortController?.abort()
  interfaceDetailAbortController = null
  if (section !== 'interfaces') {
    openRecordDetail(section, row)
    return
  }
  const name = recordText(row, 'name') || recordText(row, 'interface_name')
  if (!name) {
    openRecordDetail(section, row)
    return
  }
  const controller = new AbortController()
  interfaceDetailAbortController = controller
  try {
    const detail = await getDeviceInterfaceDetail(props.deviceUuid, name, controller.signal)
    if (generation !== interfaceDetailGeneration || controller.signal.aborted) return
    selectedRecordSection.value = section
    selectedRecord.value = detail as unknown as DeviceDetailRecord
    recordDetailVisible.value = true
  } catch (cause) {
    if (generation === interfaceDetailGeneration && !controller.signal.aborted) ElMessage.error(errorMessage(cause, '接口详情加载失败'))
  } finally {
    if (interfaceDetailAbortController === controller) interfaceDetailAbortController = null
  }
}

interface DetailField {
  label: string
  key: string
  value: unknown
  context: DeviceDetailRecord
}

const detailFieldsBySection: Partial<Record<DeviceDetailSection, Array<[string, string]>>> = {
  interfaces: [
    ['接口', 'name'], ['归一化接口', 'normalized_name'], ['接口类别', 'category'], ['综合状态', 'link_status'],
    ['管理状态', 'admin_status'], ['物理状态', 'physical_status'], ['协议状态', 'protocol_status'],
    ['速率', 'speed'], ['双工', 'duplex'], ['介质属性', 'media_attribute'], ['介质', 'media_type'],
    ['接口类型', 'interface_type'], ['端口模式', 'port_mode'], ['PVID', 'pvid'], ['Native VLAN', 'native_vlan'],
    ['Tagged VLAN', 'tagged_vlans'], ['Untagged VLAN', 'untagged_vlans'], ['VLAN', 'vlan'],
    ['PVID 来源', 'pvid_source'], ['PVID 已交叉验证', 'pvid_verified'], ['VLAN 配置状态', 'vlan_config_status'],
    ['VLAN 配置采集时间', 'vlan_config_collected_at'], ['VLAN 解析告警', 'vlan_warnings'],
    ['描述', 'description'], ['接口 IP', 'ip_address'], ['MAC', 'mac_address'], ['采集时间', 'collected_at'],
  ],
  optical: [
    ['接口', 'interface_name'], ['严重性', 'severity'], ['严重性原因', 'severity_reason'],
    ['接收功率', 'rx_power'], ['接收低告警阈值', 'rx_low_alarm'], ['接收高告警阈值', 'rx_high_alarm'],
    ['发送功率', 'tx_power'], ['发送低告警阈值', 'tx_low_alarm'], ['发送高告警阈值', 'tx_high_alarm'],
    ['温度', 'temperature'], ['电压', 'voltage'], ['偏置电流', 'bias_current'],
    ['模块型号', 'module_model'], ['模块厂商', 'module_vendor'], ['厂商 PN', 'vendor_part_number'],
    ['厂商版本', 'vendor_revision'], ['厂商 SN', 'vendor_serial_number'], ['波长', 'wavelength'],
    ['模式', 'transceiver_mode'], ['连接器', 'connector_type'], ['传输距离', 'transmission_distance'],
    ['设备原始状态', 'device_reported_status'], ['阈值来源', 'threshold_source'], ['采集时间', 'collected_at'],
  ],
  lldp: [
    ['本地接口', 'local_interface'], ['邻居系统名', 'neighbor_system_name'], ['邻居 MAC', 'neighbor_mac'], ['邻居接口', 'neighbor_interface'],
    ['邻居 IP', 'neighbor_ip'], ['PVID', 'pvid'], ['TTL', 'ttl'], ['邻居描述', 'port_description'],
    ['系统描述', 'system_description'], ['系统能力', 'system_capabilities'], ['Chassis ID 类型', 'chassis_type'], ['Chassis ID', 'chassis_id'],
    ['关联状态', 'association_status'], ['关联设备', 'neighbor_device_uuid'], ['端口 ID 类型', 'port_id_type'],
    ['保持时间', 'holdtime'], ['工作 MAU', 'operational_mau'], ['最大帧长', 'max_frame_size'], ['范围', 'scope'], ['采集时间', 'collected_at'],
  ],
  configuration: [
    ['快照 ID', 'snapshot_id'], ['配置类型', 'snapshot_type'], ['时间', 'timestamp'], ['大小', 'size_bytes'], ['文件名', 'filename'],
    ['SHA-256', 'sha256'], ['Artifact', 'artifact_id'], ['错误摘要', 'error_summary'], ['创建时间', 'created_at'],
  ],
  tasks: [
    ['任务 ID', 'task_id'], ['任务类型', 'task_type'], ['任务', 'task_name'], ['状态', 'status'], ['阶段', 'stage'], ['消息', 'message'],
    ['耗时（秒）', 'duration_seconds'], ['创建时间', 'created_at'], ['开始时间', 'started_at'], ['完成时间', 'finished_at'], ['错误摘要', 'error_summary'],
  ],
  business: [
    ['业务类型', 'association_type'], ['关联标识', 'association_id'], ['业务对象', 'name'], ['状态', 'status'], ['本地接口', 'local_interface'],
    ['邻居地址', 'peer_address'], ['链路状态', 'trackside_link_status'], ['交换机接收功率', 'switch_rx_power'], ['AP 接收功率', 'ap_rx_power'],
    ['AC MAC', 'ac_mac'], ['光模块状态', 'optical_status'], ['光模块接收功率', 'optical_rx_power'],
    ['MR 站点', 'mr_site_id'], ['更新时间', 'updated_at'],
  ],
}

const selectedDetailFields = computed<DetailField[]>(() => {
  const record = selectedRecord.value
  if (!record) return []
  if (selectedRecordSection.value === 'interfaces' && record.interface) {
    const interfaceRecord = record.interface as DeviceDetailRecord
    const transceiver = record.transceiver as DeviceDetailRecord | null
    const neighbors = Array.isArray(record.lldp_neighbors) ? record.lldp_neighbors : []
    return [
      ...((detailFieldsBySection.interfaces ?? []).map(([label, key]) => ({ label, key, value: interfaceRecord[key], context: interfaceRecord }))),
      { label: '光模块型号', key: 'module_model', value: transceiver?.module_model, context: transceiver ?? {} },
      { label: '光模块严重性', key: 'severity', value: transceiver?.severity, context: transceiver ?? {} },
      { label: 'LLDP 邻居数', key: 'lldp_neighbor_count', value: neighbors.length, context: record },
      { label: 'LLDP 结果截断', key: 'lldp_truncated', value: record.lldp_truncated, context: record },
      { label: '来源', key: 'source', value: (record.source as DeviceDetailSource | undefined)?.source, context: record },
    ]
  }
  const fields = detailFieldsBySection[selectedRecordSection.value] ?? []
  return fields.map(([label, key]) => ({ label, key, value: record[key], context: record }))
})

function lldpPresence(value: unknown): string {
  return value === false ? t('device_archive.lldp_missing', '已消失') : t('device_archive.lldp_present', '当前存在')
}

function formatDetailValue(key: string, value: unknown, context: DeviceDetailRecord): string {
  if (Array.isArray(value)) return value.length ? value.map((item) => formatEnumeratedValue(key, item, context)).join(', ') : '—'
  if (value && typeof value === 'object') return '—'
  if (selectedRecordSection.value === 'interfaces' && ['name', 'normalized_name'].includes(key)) {
    return formatValue(displayInterfaceName(value))
  }
  if (selectedRecordSection.value === 'optical') {
    const unit = opticalMeasurementUnits[key]
    if (unit && value !== null && value !== undefined && value !== '') return `${formatValue(value)} ${unit}`
  }
  return formatEnumeratedValue(key, value, context)
}

const opticalMeasurementUnits: Record<string, string> = {
  rx_power: 'dBm',
  rx_low_alarm: 'dBm',
  rx_high_alarm: 'dBm',
  tx_power: 'dBm',
  tx_low_alarm: 'dBm',
  tx_high_alarm: 'dBm',
  temperature: '°C',
  voltage: 'V',
  bias_current: 'mA',
  wavelength: 'nm',
}

function toggleConfigurationSelection(snapshotId: number, checked: boolean): void {
  if (sectionLoading.configuration) return
  if (checked) {
    configurationSelection.value = [...configurationSelection.value.filter((id) => id !== snapshotId), snapshotId].slice(-2)
  } else {
    configurationSelection.value = configurationSelection.value.filter((id) => id !== snapshotId)
  }
}

function toDeviceTaskReference(task: ConfigTaskReference): DeviceTaskReference {
  return {
    task_id: task.id,
    task_status: task.status,
    action: task.type,
    artifact_id: '',
    available: false,
    sha256: '',
    size_bytes: 0,
    message: task.message,
  }
}

async function compareConfigurationSnapshots(): Promise<void> {
  if (configurationSelection.value.length !== 2) {
    ElMessage.warning('请选择两个配置快照进行比较')
    return
  }
  try {
    const [leftSnapshotId, rightSnapshotId] = configurationSelection.value
    const task = await submitSnapshotConfigDiff(leftSnapshotId, rightSnapshotId)
    await presentTasks([toDeviceTaskReference(task)], '配置快照比较任务已提交')
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '配置快照比较任务提交失败'))
  }
}

async function compareLatestRunningVersions(): Promise<void> {
  const deviceUuid = props.deviceUuid
  try {
    const result = normalizeSectionResponse('configuration', await getDeviceDetailSection(deviceUuid, 'configuration', {
      snapshot_type: 'running', page: 1, page_size: 2,
    }))
    if (deviceUuid !== props.deviceUuid) return
    const [newer, older] = result.items
    if (!newer || !older) {
      ElMessage.info('至少需要两个运行配置版本')
      return
    }
    const task = await submitSnapshotConfigDiff(Number(older.snapshot_id), Number(newer.snapshot_id))
    await presentTasks([toDeviceTaskReference(task)], '配置快照比较任务已提交')
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '配置快照比较任务提交失败'))
  }
}

async function exportConfigurationSnapshots(format: 'txt' | 'json' | 'versions'): Promise<void> {
  if (configurationSelection.value.length !== 2) return
  const [leftSnapshotId, rightSnapshotId] = configurationSelection.value
  const action = { txt: 'config.diff_txt', json: 'config.diff_json', versions: 'config.versions_json' } as const
  try {
    const result = await userSelectedExport.submitExportAfterDestinationSelected({
      action: action[format],
      suggestedName: `配置-${leftSnapshotId}-${rightSnapshotId}.${format === 'txt' ? 'txt' : 'json'}`,
      context: { leftSnapshotId, rightSnapshotId },
      submit: () => submitConfigDiffExport(leftSnapshotId, rightSnapshotId, format),
    })
    if (result.status !== 'cancelled') await presentTasks([toDeviceTaskReference(result.task)], '配置导出任务已提交')
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '配置导出失败'))
  }
}

async function downloadConfigurationArtifact(row: DeviceDetailRecord): Promise<void> {
  const artifactId = recordText(row, 'artifact_id')
  if (!artifactId) {
    ElMessage.warning('该快照暂无可下载 Artifact')
    return
  }
  const result = await downloadBackendResource(configArtifactDownloadRequest(artifactId, recordText(row, 'filename') || `snapshot-${recordText(row, 'snapshot_id')}.cfg`))
  if (result.status === 'failed') ElMessage.error(result.error || '配置 Artifact 下载失败')
  else if (result.status === 'saved' && 'capabilityId' in result && typeof result.capabilityId === 'string') {
    savedArtifactCapability.value = result.capabilityId
    ElMessage.success('配置 Artifact 已保存')
  }
}

async function openSavedArtifact(reveal: boolean): Promise<void> {
  if (!savedArtifactCapability.value) return
  const result = reveal
    ? await getPlatformAdapter().showItemInFolder(savedArtifactCapability.value)
    : await getPlatformAdapter().openPath(savedArtifactCapability.value)
  if (!result.success) ElMessage.error(result.error || (reveal ? '定位文件失败' : '打开文件失败'))
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (Array.isArray(value)) {
    if (!value.length) return '—'
    return value.map((item) => {
      if (typeof item !== 'object' || item === null) return String(item)
      const warning = item as Record<string, unknown>
      return String(warning.code || warning.reason || '解析告警')
    }).join('、')
  }
  if (typeof value === 'object') return '—'
  return String(value)
}

const displayEnumLabels: Record<string, Record<string, string>> = {
  project_phase: {
    phase_1: '一期',
    phase_2: '二期',
    phase_3: '三期',
    other: '其他',
    unspecified: '未指定',
  },
  work_scope_status: {
    included: '参与当前调试',
    excluded: '暂不参与',
  },
  engineering_project_phase: {
    phase_1: '一期', phase_2: '二期', phase_3: '三期', other: '其他', unspecified: '未指定',
  },
  engineering_debugging_status: {
    included: '参与调试', excluded: '不参与调试', unspecified: '未指定',
  },
  engineering_collect_enabled: {
    true: '参与收集', false: '不参与收集',
  },
  engineering_scope_source: {
    inherited: '继承设备', custom: '接口自定义',
  },
  severity: {
    normal: '正常',
    notice: '注意',
    warning: '警告',
    alarm: '告警',
    critical: '严重告警',
    unknown: '未知',
    no_light: '无光',
    no_module: '无光模块',
    link_abnormal: '链路异常',
    link_down: '链路中断',
    offline: '离线',
    not_collected: '未采集',
    skipped: '已跳过',
  },
  association_status: {
    matched: '已关联',
    unresolved: '未关联',
  },
  link_status: {
    up: '已连接',
    down: '已断开',
    admin_down: '管理关闭',
    physical_down: '物理 Down',
    protocol_down: '协议 Down',
    unknown: '未知',
  },
  admin_status: {
    up: 'Up',
    down: 'Down',
  },
  physical_status: {
    up: 'Up',
    down: 'Down',
  },
  protocol_status: {
    up: 'Up',
    down: 'Down',
  },
  media_type: {
    optical: '光口',
    electric: '电口',
  },
  media_attribute: {
    optical: '光口',
    electric: '电口',
  },
  port_mode: {
    access: 'Access',
    trunk: 'Trunk',
    hybrid: 'Hybrid',
  },
  port_status: {
    access: 'Access',
    trunk: 'Trunk',
    hybrid: 'Hybrid',
  },
  pvid_source: {
    show_running_config_switchvlan: 'show running-config switchvlan',
    show_vlan_pvid_ports: 'show vlan / PvidPorts',
    previous_snapshot: '上一次有效快照',
  },
  vlan_config_status: {
    current: '本次已采集',
    current_with_inherited_fields: '本次部分采集，缺失字段沿用上次快照',
    inherited: '沿用上一次有效快照，本次 VLAN 命令未成功',
    unavailable: '暂无有效 VLAN 配置',
  },
  category: {
    physical: '物理接口',
    logical: '逻辑接口',
    management: '管理接口',
    unknown: '未知',
  },
  status: {
    pending: '等待中',
    queued: '已排队',
    starting: '启动中',
    running: '运行中',
    stopping: '停止中',
    succeeded: '已成功',
    completed: '已完成',
    failed: '失败',
    cancelled: '已取消',
    aborted: '已中止',
  },
  task_status: {},
}
displayEnumLabels.task_status = displayEnumLabels.status

const exactDisplayValueLabels: Record<string, Record<string, string>> = {
  severity_reason: {
    'optical module is not present': '未检测到光模块',
    'rx power is missing or <= -35 dbm': '接收功率缺失或不高于 -35 dBm',
    'port is down': '端口已断开',
    'rx threshold is missing': '接收功率阈值缺失',
    'rx power is above maintenance normal line': '接收功率高于维护正常线',
    'rx power is below maintenance normal line': '接收功率低于维护正常线',
    'rx power is between alarm low and warning low threshold': '接收功率介于告警低阈值和警告低阈值之间',
    'rx power below alarm low threshold': '接收功率低于告警低阈值',
  },
}

function formatEnumeratedValue(key: string, value: unknown, context?: DeviceDetailRecord): string {
  if (key === 'rx_alarm_status') return ({ abnormal: '光衰告警', normal: '正常' } as Record<string, string>)[String(value)] || '未知'
  if (key === 'severity_reason' && isNormalSeverity(context?.severity)) return '—'
  if (typeof value !== 'string') return formatValue(value)
  if (['interface_name', 'local_interface', 'switch_interface'].includes(key)) {
    return formatValue(displayInterfaceName(value))
  }
  const normalizedValue = value.trim().toLowerCase()
  const exactLabel = exactDisplayValueLabels[key]?.[normalizedValue]
  if (exactLabel) return exactLabel
  const label = displayEnumLabels[key]?.[normalizedValue]
  return label ?? formatValue(value)
}

function isNormalSeverity(value: unknown): boolean {
  const normalizedValue = String(value ?? '').trim().toLowerCase()
  return normalizedValue === 'normal' || normalizedValue === '正常'
}

function opticalToneClass(value: unknown): string {
  const severity = String(value ?? '').trim().toLowerCase()
  if (['alarm', 'critical', 'no_light', 'link_abnormal', 'link_down'].includes(severity)) return 'optical-tone-danger'
  if (['warning', 'notice'].includes(severity)) return 'optical-tone-warning'
  if (severity === 'normal' || severity === '正常') return 'optical-tone-normal'
  return 'optical-tone-neutral'
}

function businessStatusText(row: DeviceDetailRecord): string {
  return formatEnumeratedValue(row.association_type === 'trackside_ap' ? 'severity' : 'status', row.status, row)
}

function businessStatusClass(section: DeviceDetailSection, row: DeviceDetailRecord): string[] {
  if (section !== 'business' || row.association_type !== 'trackside_ap') return []
  return ['business-optical-status', opticalToneClass(row.status)]
}

function opticalRxPowerClass(section: DeviceDetailSection, key: string, row: DeviceDetailRecord): string[] {
  if (section !== 'optical' || key !== 'rx_power') return []
  return ['optical-rx-power', opticalToneClass(row.severity)]
}

function formatTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false })
}

function sourceLabel(source: DeviceDataSource | DeviceDetailSource | undefined): string {
  const value = typeof source === 'string' ? source : source?.source
  return { live: '实时', snapshot: '快照', cache: '缓存', unknown: '未知' }[value || 'unknown'] || value || '未知'
}

function sourceReason(source: DeviceDataSource | DeviceDetailSource | undefined): string {
  return typeof source === 'string' ? '—' : formatValue(source?.reason)
}

function statusType(status: DeviceConnectionTest['success']): 'success' | 'danger' | 'info' {
  if (status === true) return 'success'
  if (status === false) return 'danger'
  return 'info'
}

async function copyText(value: unknown): Promise<void> {
  const text = formatValue(value)
  if (text === '—') return
  try {
    await navigator.clipboard.writeText(text)
    ElMessage.success('已复制')
  } catch {
    ElMessage.error('复制失败，请手工选择文本')
  }
}

function errorMessage(cause: unknown, fallback: string): string {
  return cause instanceof Error ? cause.message : fallback
}

</script>

<template>
  <section class="device-detail-panel" :data-mode="mode">
    <div v-loading="loading" class="device-detail-content">
      <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
      <template v-else-if="overview">
        <header class="detail-heading">
          <div>
            <h2>{{ formatValue(overview.name) }}</h2>
            <p>{{ formatValue(overview.device_uuid) }}</p>
          </div>
          <div class="heading-actions">
            <el-button v-if="isFeatureEnabled('capability.file_management.remote') && (!overview.work_scope_status || overview.work_scope_status === 'included')" :icon="FolderOpened" @click="router.push({ name: 'device-file-manager', query: { device_uuid: overview.device_uuid, view: 'sftp' } })">文件管理</el-button>
            <el-button v-if="mode === 'page' && isFeatureEnabled('module.task_center') && (!overview.work_scope_status || overview.work_scope_status === 'included')" @click="router.push({ name: 'tasks', query: { create_for_device: overview.device_uuid } })">创建设备任务</el-button>
            <el-button v-if="mode === 'page' && isFeatureEnabled('module.console')" @click="openConsole">控制台</el-button>
            <el-button v-if="mode === 'drawer'" :icon="FolderOpened" @click="emit('terminal', overview.device_uuid)">外部终端</el-button>
            <el-button v-if="mode === 'drawer'" type="primary" :icon="Edit" @click="emit('edit', overview.device_uuid)">编辑</el-button>
            <el-button v-if="mode === 'drawer'" type="primary" plain @click="emit('full-detail')">完整详情</el-button>
          </div>
        </header>

        <el-tabs v-model="selectedSection" class="device-detail-tabs" @tab-change="activateSection">
          <el-tab-pane v-for="section in mode === 'page' ? detailSectionOrder : visibleSections" :key="section" :label="sectionLabels[section]" :name="section">
            <template v-if="section === 'overview'">
              <div class="device-detail-overview-pane">
                <div class="section-actions">
                  <el-button :icon="Refresh" :disabled="!overview.command_profile?.executable" :title="!overview.command_profile?.executable ? `刷新不可用：${formatValue(overview.command_profile?.reason)}` : undefined" @click="refreshAll">刷新全部</el-button>
                  <el-button :icon="Refresh" plain @click="refreshCurrentSection">刷新概览</el-button>
                </div>
                <el-alert v-if="!overview.command_profile?.executable" :title="`刷新不可用：${formatValue(overview.command_profile?.reason)}`" type="warning" show-icon :closable="false" />
                <el-descriptions :column="2" border>
                  <el-descriptions-item label="名称">{{ formatValue(overview.name) }}</el-descriptions-item>
                  <el-descriptions-item label="系统名">{{ formatValue(overview.system_name) }}</el-descriptions-item>
                  <el-descriptions-item label="主地址">{{ formatValue(overview.primary_address) }}</el-descriptions-item>
                  <el-descriptions-item label="备用地址">{{ formatValue(overview.backup_address) }}</el-descriptions-item>
                  <el-descriptions-item label="MAC">{{ formatValue(overview.mac_address) }}</el-descriptions-item>
                  <el-descriptions-item label="类型">{{ formatValue(overview.device_type) }}</el-descriptions-item>
                  <el-descriptions-item label="当前工作状态">{{ formatEnumeratedValue('work_scope_status', overview.work_scope_status) }}</el-descriptions-item>
                  <el-descriptions-item label="当前工作状态说明">{{ formatValue(overview.work_scope_reason) }}</el-descriptions-item>
                  <el-descriptions-item label="工作状态更新时间">{{ formatTime(overview.work_scope_updated_at) }}</el-descriptions-item>
                  <el-descriptions-item label="位置">{{ formatValue(overview.location) }}</el-descriptions-item>
                  <el-descriptions-item label="连接状态">{{ formatValue(overview.connection_status) }}</el-descriptions-item>
                  <el-descriptions-item label="型号">{{ formatValue(overview.model) }}</el-descriptions-item>
                  <el-descriptions-item label="序列号">{{ formatValue(overview.serial_number) }}</el-descriptions-item>
                  <el-descriptions-item label="BootROM">{{ formatValue(overview.bootrom_version) }}</el-descriptions-item>
                  <el-descriptions-item label="运行时间">{{ formatValue(overview.uptime) }}</el-descriptions-item>
                </el-descriptions>

              <section class="detail-section">
                <h3>平台事实</h3>
                <el-descriptions :column="2" border>
                  <el-descriptions-item label="厂商">{{ formatDeviceVendor(overview.platform_facts.vendor) }}</el-descriptions-item>
                  <el-descriptions-item label="角色">{{ formatValue(overview.platform_facts.role) }}</el-descriptions-item>
                  <el-descriptions-item label="平台">{{ formatValue(overview.platform_facts.platform) }}</el-descriptions-item>
                  <el-descriptions-item label="软件版本">{{ formatValue(overview.platform_facts.software_version) }}</el-descriptions-item>
                  <el-descriptions-item label="软件主版本">{{ formatValue(overview.platform_facts.software_major) }}</el-descriptions-item>
                  <el-descriptions-item label="事实来源">{{ formatValue(overview.platform_facts.source) }}</el-descriptions-item>
                  <el-descriptions-item label="置信度">{{ formatValue(overview.platform_facts.confidence) }}</el-descriptions-item>
                  <el-descriptions-item label="采集时间">{{ formatTime(overview.platform_facts.collected_at) }}</el-descriptions-item>
                </el-descriptions>
              </section>

              <section class="detail-section">
                <h3>计数与任务事实</h3>
                <el-descriptions :column="2" border>
                  <el-descriptions-item label="接口数">{{ formatValue(overview.counts.interfaces) }}</el-descriptions-item>
                  <el-descriptions-item label="光模块数">{{ formatValue(overview.counts.transceivers) }}</el-descriptions-item>
                  <el-descriptions-item label="LLDP 邻居数">{{ formatValue(overview.counts.lldp_neighbors) }}</el-descriptions-item>
                  <el-descriptions-item label="配置快照数">{{ formatValue(overview.counts.config_snapshots) }}</el-descriptions-item>
                  <el-descriptions-item label="最近任务数">{{ formatValue(overview.task_facts.recent_task_count) }}</el-descriptions-item>
                  <el-descriptions-item label="活跃任务数">{{ formatValue(overview.task_facts.active_task_count) }}</el-descriptions-item>
                  <el-descriptions-item label="最近运行任务">{{ formatValue(overview.task_facts.latest_running_task?.task_id) }}</el-descriptions-item>
                  <el-descriptions-item label="最近成功任务">{{ formatValue(overview.task_facts.latest_successful_task?.task_id) }}</el-descriptions-item>
                  <el-descriptions-item label="最近失败任务">{{ formatValue(overview.task_facts.latest_failed_task?.task_id) }}</el-descriptions-item>
                  <el-descriptions-item label="最新错误">{{ formatValue(overview.task_facts.latest_error) }}</el-descriptions-item>
                  <el-descriptions-item label="数据截断">{{ formatValue(overview.task_facts.truncated) }}</el-descriptions-item>
                </el-descriptions>
              </section>

              <details class="detail-section technical-facts">
                <summary>采集与能力详情</summary>
                <div class="metadata-row"><span>刷新时间：{{ formatTime(overview.snapshot.collected_at) }}</span><span>来源：{{ sourceLabel(overview.snapshot) }}</span><span>可用：{{ formatValue(overview.snapshot.available) }}</span><span>原因：{{ formatValue(overview.snapshot.reason) }}</span></div>
                <h3>命令画像</h3>
                <el-descriptions :column="2" border>
                  <el-descriptions-item label="画像标识">{{ formatValue(overview.command_profile.capability_id) }}</el-descriptions-item>
                  <el-descriptions-item label="可用">{{ formatValue(overview.command_profile.available) }}</el-descriptions-item>
                  <el-descriptions-item label="可执行">{{ formatValue(overview.command_profile.executable) }}</el-descriptions-item>
                  <el-descriptions-item label="来源">{{ formatValue(overview.command_profile.source) }}</el-descriptions-item>
                  <el-descriptions-item label="画像 ID">{{ formatValue(overview.command_profile.profile_id) }}</el-descriptions-item>
                  <el-descriptions-item label="画像版本">{{ formatValue(overview.command_profile.profile_version) }}</el-descriptions-item>
                  <el-descriptions-item label="兼容性">{{ formatValue(overview.command_profile.compatibility) }}</el-descriptions-item>
                  <el-descriptions-item label="风险">{{ formatValue(overview.command_profile.risk) }}</el-descriptions-item>
                  <el-descriptions-item label="设备状态">{{ formatValue(overview.command_profile.real_device_status) }}</el-descriptions-item>
                  <el-descriptions-item label="原因">{{ formatValue(overview.command_profile.reason) }}</el-descriptions-item>
                </el-descriptions>
                <h3>能力事实</h3>
                <NcDataTable
                  table-id="device-detail-capabilities"
                  route-key="/devices/:deviceId"
                  :data="overview.capabilities"
                  :columns="capabilityColumns"
                  :show-column-settings="false"
                  empty-text="暂无能力事实"
                />
              </details>

              <section v-if="connectionTest" class="detail-section">
                <h3>连接测试</h3>
                <div class="section-actions"><el-button link @click="openTaskWindow(connectionTest?.task_id || '')">打开任务中心</el-button></div>
                <el-alert v-if="connectionTest" :title="`${formatValue(connectionTest.protocol)} · ${formatValue(connectionTest.task_status)} · ${formatValue(connectionTest.message)}`" :type="statusType(connectionTest.success)" :description="`Task ID: ${formatValue(connectionTest.task_id)}${connectionTest.suggestion ? `；建议：${connectionTest.suggestion}` : ''}`" show-icon :closable="false" />
              </section>
              </div>
            </template>

            <p v-else-if="!visibleSections.includes(section)" role="status" class="empty">{{ t('device_archive.section_unavailable', '当前设备没有可用的分区数据源') }}</p>
            <template v-else>
              <div class="device-detail-section-pane">
                <div class="section-toolbar">
                  <el-input v-if="['interfaces', 'optical', 'lldp'].includes(section)" v-model="sectionQuery.search" clearable placeholder="搜索当前分区" @keyup.enter="loadSection(section, true)" />
                  <NcMultiValueFilter v-if="section === 'optical'" v-model="sectionQuery.severity" :options="filterValues(getSectionFilterOptions(section))" :labels="filterLabels(getSectionFilterOptions(section))" placeholder="全部严重性" @change="loadSection(section, true)" />
                  <NcMultiValueFilter v-else-if="['interfaces', 'tasks'].includes(section) && getSectionFilterOptions(section).length" v-model="sectionQuery.status" :options="filterValues(getSectionFilterOptions(section))" :labels="filterLabels(getSectionFilterOptions(section))" placeholder="全部状态" @change="loadSection(section, true)" />
                  <NcMultiValueFilter v-if="section === 'interfaces'" v-model="sectionQuery.admin_status" :options="filterValues(binaryInterfaceStatusOptions)" :labels="filterLabels(binaryInterfaceStatusOptions)" placeholder="全部管理状态" @change="loadSection(section, true)" />
                  <NcMultiValueFilter v-if="section === 'interfaces'" v-model="sectionQuery.physical_status" :options="filterValues(binaryInterfaceStatusOptions)" :labels="filterLabels(binaryInterfaceStatusOptions)" placeholder="全部物理状态" @change="loadSection(section, true)" />
                  <NcMultiValueFilter v-if="section === 'interfaces'" v-model="sectionQuery.protocol_status" :options="filterValues(binaryInterfaceStatusOptions)" :labels="filterLabels(binaryInterfaceStatusOptions)" placeholder="全部协议状态" @change="loadSection(section, true)" />
                  <NcMultiValueFilter v-if="section === 'interfaces'" v-model="sectionQuery.media_type" :options="filterValues(interfaceMediaOptions)" :labels="filterLabels(interfaceMediaOptions)" placeholder="全部介质类型" @change="loadSection(section, true)" />
                  <el-checkbox v-if="section === 'lldp'" v-model="sectionQuery.linked_only" @change="loadSection(section, true)">仅已关联</el-checkbox>
                  <el-button v-if="section === 'lldp'" @click="lldpIncidentsVisible = true">{{ t('device_archive.lldp_incidents', '历史故障') }}</el-button>
                  <NcMultiValueFilter v-if="section === 'configuration'" v-model="sectionQuery.snapshot_type" :options="filterValues(getSectionFilterOptions(section))" :labels="filterLabels(getSectionFilterOptions(section))" placeholder="全部快照" @change="loadSection(section, true)" />
                  <el-button v-if="section === 'configuration'" :disabled="configurationSelection.length !== 2" @click="compareConfigurationSnapshots">比较选中</el-button>
                  <el-button v-if="section === 'configuration' && isFeatureEnabled('capability.config_collection.diff')" @click="compareLatestRunningVersions">比较最近运行版本</el-button>
                  <el-dropdown v-if="section === 'configuration' && isFeatureEnabled('capability.config_collection.export')" :disabled="configurationSelection.length !== 2">
                    <el-button :disabled="configurationSelection.length !== 2">导出配置</el-button>
                    <template #dropdown><el-dropdown-menu>
                      <el-dropdown-item @click="exportConfigurationSnapshots('txt')">差异 TXT</el-dropdown-item>
                      <el-dropdown-item @click="exportConfigurationSnapshots('json')">差异 JSON</el-dropdown-item>
                      <el-dropdown-item @click="exportConfigurationSnapshots('versions')">版本信息 JSON</el-dropdown-item>
                    </el-dropdown-menu></template>
                  </el-dropdown>
                  <el-button v-if="section === 'configuration' && savedArtifactCapability" @click="openSavedArtifact(false)">打开 Artifact</el-button>
                  <el-button v-if="section === 'configuration' && savedArtifactCapability" @click="openSavedArtifact(true)">所在目录</el-button>
                  <el-button :icon="Refresh" :loading="sectionLoading[section]" @click="refreshCurrentSection">刷新</el-button>
                </div>
                <el-alert v-if="sectionErrors[section]" :title="sectionErrors[section]" type="error" show-icon :closable="false" />
                <div class="section-metadata"><span>刷新时间：{{ formatTime(currentPage?.fetched_at) }}</span><span>来源：{{ sourceLabel(currentPage?.source) }}</span><span>任务：{{ formatValue(currentPage?.task_id) }}</span><span v-if="currentPage?.truncated">结果已截断：{{ sourceReason(currentPage?.source) }}</span></div>
                <div class="device-detail-table-host">
                  <NcDataTable
                    v-loading="sectionLoading[section]"
                    table-id="device-detail-sections"
                    route-key="/devices/:deviceId"
                    :preference-scope="section"
                    :data="currentRows"
                    :columns="currentTableColumns"
                    height="100%"
                    empty-text="暂无数据"
                    @sort-change="handleSectionSortChange"
                  >
                    <template #cell-selection="{ row }"><el-checkbox :model-value="configurationSelection.includes(Number(row.snapshot_id))" @change="(checked: boolean) => toggleConfigurationSelection(Number(row.snapshot_id), checked)" /></template>
                    <template #cell-severity="{ row, columnDefinition }"><span :class="['optical-severity', opticalToneClass(row.severity)]">{{ formatEnumeratedValue(columnDefinition.key, row[columnDefinition.key], row) }}</span></template>
                    <template #cell-status="{ row, columnDefinition }"><span :class="businessStatusClass(section, row)">{{ section === 'business' ? businessStatusText(row) : formatEnumeratedValue(columnDefinition.key, row[columnDefinition.key], row) }}</span></template>
                    <template #cell-rx_power="{ row, columnDefinition }"><span :class="opticalRxPowerClass(section, columnDefinition.key, row)">{{ formatEnumeratedValue(columnDefinition.key, row[columnDefinition.key], row) }}</span></template>
                    <template #cell-actions="{ row }">
                      <template v-if="['interfaces', 'optical', 'lldp'].includes(section)">
                        <el-button v-if="recentChangeSummaryError && !recentChangeSummaryReady" link disabled :icon="View">加载最近变化失败</el-button>
                        <el-button v-else-if="!recentChangeSummaryReady" link disabled :icon="View">最近变化加载中</el-button>
                        <el-button v-else-if="recentCount(section, row) > 0" link :icon="View" @click="openRecentChanges(section, row)">最近变化 ({{ recentCount(section, row) }})</el-button>
                        <span v-else class="recent-change-empty">{{ recentSummaryText() }}</span>
                      </template>
                      <el-button v-if="section === 'interfaces' && isFeatureEnabled('capability.devices.write')" link :icon="Edit" @click="openInterfaceEngineering(row)">工程属性</el-button>
                      <el-button v-if="section !== 'tasks'" link :icon="CopyDocument" @click="openRowDetail(section, row)">详情</el-button>
                      <el-button v-if="section === 'tasks'" link @click="openTaskWindow(recordText(row, 'task_id'))">任务中心</el-button>
                      <RouterLink v-if="section === 'lldp' && row.neighbor_device_uuid" :to="{ name: 'device-detail', params: { deviceId: String(row.neighbor_device_uuid) } }">对端设备档案</RouterLink>
                      <el-button v-if="section === 'lldp' && row.local_interface && visibleSections.includes('interfaces')" link @click="activateSection('interfaces', String(row.local_interface))">定位本端接口</el-button>
                      <el-button v-if="section === 'interfaces' && row.interface_name && visibleSections.includes('optical')" link @click="activateSection('optical', String(row.interface_name))">查找光模块</el-button>
                      <el-button v-if="section === 'optical' && row.interface_name && visibleSections.includes('interfaces')" link @click="activateSection('interfaces', String(row.interface_name))">查找接口</el-button>
                      <el-button v-if="section === 'business' && row.mr_session_id && isFeatureEnabled('module.online_mr_analysis')" link @click="router.push({ name: 'online-mr-analysis', query: { session_id: String(row.mr_session_id) } })">打开归档</el-button>
                      <el-button v-if="section === 'configuration'" link @click="downloadConfigurationArtifact(row)">下载</el-button>
                    </template>
                  </NcDataTable>
                </div>
                <el-pagination v-if="currentPage?.total" :current-page="currentPage.page" :page-size="currentPage.page_size" :total="currentPage.total" :page-sizes="[20, 50, 100, 200]" layout="total, sizes, prev, pager, next" @current-change="(page: number) => { sectionQuery.page = page; loadSection(section) }" @size-change="(size: number) => { sectionQuery.page_size = size; sectionQuery.page = 1; loadSection(section) }" />
              </div>
            </template>
          </el-tab-pane>
        </el-tabs>
      </template>
    </div>

    <el-dialog v-model="recentVisible" :title="`${props.opticalHistoryInterface && selectedSection === 'optical' ? '交换机端口光模块历史' : '最近变化'} · ${formatValue(recentPage?.object_name || props.opticalHistoryInterface)}`" width="min(1180px, 96vw)">
      <div v-loading="recentLoading">
        <el-alert v-if="recentError" :title="recentError" type="error" show-icon :closable="false" />
        <NcDataTable
          table-id="device-detail-recent-changes"
          route-key="/devices/:deviceId"
          :preference-scope="recentPage?.kind || 'unknown'"
          :data="recentRows"
          :columns="recentColumns"
          :max-height="620"
          empty-text="暂无变化记录"
        />
        <span v-if="recentPage">共 {{ recentPage.total }} 条最近变化</span>
      </div>
      <template #footer><el-button @click="recentVisible = false">关闭</el-button></template>
    </el-dialog>

    <el-dialog v-model="interfaceEngineeringVisible" title="接口工程属性" width="min(560px, 94vw)">
      <template v-if="interfaceEngineeringRow">
        <p class="dialog-hint">{{ interfaceEngineeringRow.interface_name || interfaceEngineeringRow.name }} · 留空表示继承设备属性</p>
        <el-form label-width="120px">
          <el-form-item label="建设阶段">
            <el-select v-model="interfaceEngineeringForm.project_phase_override" clearable placeholder="继承设备">
              <el-option label="一期" value="phase_1" /><el-option label="二期" value="phase_2" /><el-option label="三期" value="phase_3" /><el-option label="其他" value="other" /><el-option label="未指定" value="unspecified" />
            </el-select>
          </el-form-item>
          <el-form-item label="参与调试">
            <el-select v-model="interfaceEngineeringForm.debugging_status_override" clearable placeholder="继承设备">
              <el-option label="参与调试" value="included" /><el-option label="不参与调试" value="excluded" /><el-option label="未指定" value="unspecified" />
            </el-select>
          </el-form-item>
          <el-form-item label="参与收集">
            <el-select v-model="interfaceEngineeringForm.collect_enabled_override" clearable placeholder="继承设备">
              <el-option label="参与收集" :value="true" /><el-option label="不参与收集" :value="false" />
            </el-select>
          </el-form-item>
          <el-form-item label="修改原因"><el-input v-model="interfaceEngineeringForm.reason" type="textarea" :rows="3" maxlength="1000" show-word-limit /></el-form-item>
        </el-form>
      </template>
      <template #footer><el-button @click="interfaceEngineeringVisible = false">取消</el-button><el-button type="primary" @click="saveInterfaceEngineering">保存</el-button></template>
    </el-dialog>

    <LldpIncidentDialog v-if="lldpIncidentsVisible" :key="props.deviceUuid" :device-uuid="props.deviceUuid" @close="lldpIncidentsVisible = false" />

    <el-dialog v-model="recordDetailVisible" title="详情" width="min(760px, 94vw)">
      <div v-if="selectedRecordSection === 'lldp' && selectedRecord" class="lldp-neighbor-detail">
        <el-descriptions :column="2" border>
          <el-descriptions-item :label="t('device_archive.lldp_status', '邻居状态')">{{ lldpPresence(selectedRecord.neighbor_present) }}</el-descriptions-item>
          <el-descriptions-item :label="t('device_archive.lldp_first_seen', '首次发现时间')">{{ formatValue(selectedRecord.first_seen_at) }}</el-descriptions-item>
          <el-descriptions-item :label="t('device_archive.lldp_last_seen', '最后发现时间')">{{ formatValue(selectedRecord.last_seen_at) }}</el-descriptions-item>
          <el-descriptions-item :label="t('device_archive.lldp_last_poll', '最近成功采集时间')">{{ formatValue(selectedRecord.last_poll_at) }}</el-descriptions-item>
          <el-descriptions-item :label="t('device_archive.lldp_first_missing', '首次消失时间')">{{ formatValue(selectedRecord.first_missing_at) }}</el-descriptions-item>
          <el-descriptions-item :label="t('device_archive.lldp_recovery_time', '恢复时间')">{{ formatValue(selectedRecord.recovered_at) }}</el-descriptions-item>
        </el-descriptions>
        <el-descriptions :title="selectedRecord.neighbor_present === false ? t('device_archive.lldp_last_neighbor_snapshot', '最后一次邻居快照') : t('device_archive.lldp_current_neighbor', '当前邻居')" :column="1" border>
          <el-descriptions-item v-for="field in selectedDetailFields" :key="field.key" :label="field.label">
            {{ formatDetailValue(field.key, field.value, field.context) }}
          </el-descriptions-item>
        </el-descriptions>
        <el-descriptions v-if="selectedRecord.previous_collected_at" :title="t('device_archive.lldp_previous_neighbor', '上一次邻居')" :column="1" border>
          <template v-for="field in selectedDetailFields" :key="field.key">
            <el-descriptions-item v-if="selectedRecord['previous_' + field.key] != null" :label="field.label">
              {{ formatDetailValue(field.key, selectedRecord['previous_' + field.key], selectedRecord) }}
            </el-descriptions-item>
          </template>
        </el-descriptions>
      </div>
      <el-descriptions v-else :column="1" border>
        <el-descriptions-item v-for="field in selectedDetailFields" :key="field.label" :label="field.label">{{ formatDetailValue(field.key, field.value, field.context) }}</el-descriptions-item>
      </el-descriptions>
    </el-dialog>
  </section>
</template>

<style scoped>
.technical-facts > summary { cursor: pointer; font-weight: 600; padding-block: 8px; }
.technical-facts > h3 { margin-block: 12px 6px; }
.device-detail-panel { display: flex; min-width: 0; min-height: 0; height: 100%; flex-direction: column; overflow: hidden; }
.device-detail-content { display: flex; min-height: 0; flex: 1; flex-direction: column; overflow: hidden; }
.detail-heading { position: sticky; z-index: 5; top: 0; display: flex; align-items: center; justify-content: space-between; gap: 16px; margin: -1px 0 16px; padding: 10px 0; background: var(--nc-bg-card); border-bottom: 1px solid var(--nc-border-light); }
.device-detail-tabs { display: flex; min-height: 0; flex: 1; flex-direction: column; overflow: hidden; }
.device-detail-tabs :deep(.el-tabs__header) { flex: none; }
.device-detail-tabs :deep(.el-tabs__content) { min-height: 0; flex: 1; overflow: hidden; }
.device-detail-tabs :deep(.el-tab-pane) { height: 100%; min-height: 0; }
.device-detail-overview-pane { height: 100%; min-height: 0; padding-right: 4px; overflow: auto; }
.device-detail-section-pane { display: flex; height: 100%; min-height: 0; flex-direction: column; overflow: hidden; }
.device-detail-table-host { display: flex; min-height: 0; flex: 1; flex-direction: column; overflow: hidden; }
.detail-heading h2, .detail-section h3 { margin: 0; }
.recent-change-empty { color: var(--el-text-color-secondary); font-size: 12px; }
.detail-heading p { margin: 5px 0 0; color: var(--el-text-color-secondary); font-size: 12px; }
.heading-actions, .section-actions, .section-toolbar, .metadata-row, .section-metadata { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.section-actions { margin-bottom: 14px; }
.detail-section { margin-top: 22px; }
.detail-section h3 { margin-bottom: 11px; font-size: 15px; }
.section-toolbar { flex: none; margin-bottom: 12px; }
.section-toolbar .el-input { width: min(320px, 100%); }
.section-toolbar .el-select { width: 150px; }
.metadata-row, .section-metadata { flex: none; margin: 10px 0; color: var(--el-text-color-secondary); font-size: 12px; }
.optical-tone-danger { color: var(--nc-danger); font-weight: 600; }
.optical-tone-warning { color: var(--nc-warning); font-weight: 600; }
.optical-tone-normal { color: var(--nc-success); }
.optical-tone-neutral { color: var(--el-text-color-secondary); font-weight: 400; }
.device-detail-section-pane > :deep(.el-pagination) { flex: none; justify-content: flex-end; padding: 14px 0 0; }
.record-detail { max-height: 60vh; margin: 0; padding: 12px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; background: var(--el-fill-color-light); border-radius: 6px; font: 12px/1.5 Consolas, "Microsoft YaHei", monospace; }
.lldp-neighbor-detail { max-height: 72vh; overflow: auto; overflow-wrap: anywhere; }
.lldp-neighbor-detail :deep(.el-descriptions + .el-descriptions) { margin-top: 16px; }
@media (max-width: 760px) {
  .detail-heading { align-items: flex-start; flex-direction: column; }
  .heading-actions { width: 100%; }
  .section-toolbar .el-input, .section-toolbar .el-select { width: 100%; }
}
</style>
