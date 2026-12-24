<script lang="ts">
import type { DeviceListSortField } from '../../types/deviceManagement'

interface ArchiveQuery {
  group: string
  search: string
  vendorValues: string[]
  categoryValues: string[]
  subcategoryValues: string[]
  connectionValues: string[]
  workScopeValues: string[]
  page: number
  pageSize: number
  sortBy: DeviceListSortField
  sortOrder: 'asc' | 'desc'
}

const defaultQuery = (): ArchiveQuery => ({
  group: '', search: '', vendorValues: [], categoryValues: [], subcategoryValues: [], connectionValues: [],
  workScopeValues: [], page: 1, pageSize: 50, sortBy: 'default', sortOrder: 'asc',
})

let savedQuery: { site: string; query: ArchiveQuery } | undefined
</script>

<script setup lang="ts">
import { computed, nextTick, onActivated, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { Connection, Edit, Refresh, Search, View } from '@element-plus/icons-vue'
import { useRouter } from 'vue-router'

import { getDevice, getDeviceGroupTotals, listDeviceGroups, listDevices } from '../../api/deviceManagement'
import { apiErrorDetail } from '../../api/client'
import ContextPanel from '../../components/workspace/ContextPanel.vue'
import NcDataTable from '../../components/table/NcDataTable.vue'
import NcMultiValueFilter from '../../components/table/NcMultiValueFilter.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import { usePageLoad } from '../../composables/usePageLoad'
import { useDeviceConsoleTab } from '../../composables/useDeviceConsoleTab'
import { isFeatureEnabled } from '../../features'
import { t } from '../../i18n/runtime'
import { readUiPreference } from '../../platform/uiPreferences'
import { activeSiteContext, siteContextMode, siteContextState } from '../../stores/siteContext'
import { getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { getIntegerRuntimeReady, getIntegerCatalogSiteProfile } from '../../api/v2IntegerCatalog'
import { identity } from './deviceInventoryIdentity'
import DeviceArchiveNativeWorkspace from './DeviceArchiveNativeWorkspace.vue'
import type { DeviceDetailResponse, DeviceGroup, DeviceListItem, DevicePage, WorkScopeStatus } from '../../types/deviceManagement'
import { SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'
import { notifyDeviceInventoryChanged, observeDeviceInventoryChanged } from '../../workspace/device-inventory-events'
import DeviceGroupPanel from './DeviceGroupPanel.vue'
import DeviceArchiveMaintenanceDialog from './DeviceArchiveMaintenanceDialog.vue'

interface TableSelectionController<Row> {
  clearSelection?(): void
  toggleRowSelection?(row: Row, selected?: boolean): void
}

const props=defineProps<{focusedDeviceId?:string;focusedSiteId?:string}>()
const nativeArchiveMode = ref(Boolean(props.focusedDeviceId) || Boolean(getRuntimeConfig().integerPersistentReadOnly) || siteContextMode.value === 'v2-product')
const nativeArchiveScope = ref<{ siteId: string; launchId: string; siteName: string; copyReadonly: boolean; archiveEditable: boolean; peerSourceEnabled: boolean; portCreateEnabled:boolean;fitApControllerCreateEnabled:boolean }>()
const nativeArchiveError = ref('')
let nativeArchiveRequest: AbortController | undefined
let archiveRuntimeListener: (() => void) | undefined
function clearNativeArchiveScope() {
  nativeArchiveRequest?.abort()
  nativeArchiveRequest = undefined
  nativeArchiveScope.value = undefined
}
async function loadNativeArchiveScope() {
  clearNativeArchiveScope()
  nativeArchiveError.value = ''
  const runtime = getRuntimeConfig()
  const binding = runtime.hostType === 'electron' ? runtime.integerPersistentReadOnly : undefined
  if (!binding) {
    nativeArchiveError.value = '当前 V2 局点未就绪，设备档案不会回退到旧数据。'
    return
  }
  if(props.focusedDeviceId && binding.siteId!==props.focusedSiteId){
    nativeArchiveError.value='设备档案所属局点与当前局点不一致，请返回档案列表。'
    return
  }
  const context = activeSiteContext.value
  if (siteContextState.value !== 'ready' || !context || context.siteId !== binding.siteId || context.revision !== binding.launchId) return
  const request = nativeArchiveRequest = new AbortController()
  try {
    const ready = await getIntegerRuntimeReady(request.signal)
    if (request.signal.aborted || nativeArchiveRequest !== request) return
    if (ready.model !== 'netconsole-v2-integer' || ready.schema_version !== 1 || ready.status !== 'ready'
      || ready.profile !== 'persistent-readonly' || identity(ready.site_id) !== binding.siteId || ready.launch_id !== binding.launchId) throw new Error('V2 档案局点范围不匹配')
    const profile = await getIntegerCatalogSiteProfile(binding.siteId, { signal: request.signal })
    if (request.signal.aborted || nativeArchiveRequest !== request) return
    const current = getRuntimeConfig().integerPersistentReadOnly
    const currentContext = activeSiteContext.value
    if (siteContextState.value !== 'ready' || currentContext?.siteId !== binding.siteId || currentContext.revision !== binding.launchId
      || current?.siteId !== binding.siteId || current?.launchId !== binding.launchId
      || identity(profile.site_id) !== binding.siteId || profile.launch_id !== binding.launchId
      || identity(profile.site_profile.site_id) !== binding.siteId) throw new Error('V2 档案局点已变化')
    nativeArchiveScope.value = { ...binding, siteName: profile.site_profile.display_name, copyReadonly:ready.stopped_copy_readonly===true,
      archiveEditable: ready.stopped_copy_readonly!==true&&ready.device_archive_metadata_edit_enabled === true,
      peerSourceEnabled: ready.stopped_copy_readonly!==true&&ready.enrolled_history_read === true,
      portCreateEnabled:ready.stopped_copy_readonly!==true&&ready.device_port_create_enabled===true,
      fitApControllerCreateEnabled:ready.stopped_copy_readonly!==true&&ready.fit_ap_controller_create_enabled===true }
  } catch {
    if (!request.signal.aborted && nativeArchiveRequest === request) nativeArchiveError.value = 'V2 设备档案局点范围无法核实。'
  }
}
function enterNativeArchiveMode() {
  if (!nativeArchiveMode.value) {
    nativeArchiveMode.value = true
    loadVersion++; detailGeneration++
    clear(); stats.clear(); setDetailMode('closed')
    stopObservingDeviceInventory?.()
    stopObservingDeviceInventory = undefined
  }
  void loadNativeArchiveScope()
}
const router = useRouter()
const { openDeviceConsoleTab } = useDeviceConsoleTab()
const siteKey = () => activeSiteContext.value?.siteId || ''
let site = siteKey()
const query = reactive<ArchiveQuery>(savedQuery?.site === site ? { ...savedQuery.query } : defaultQuery())
const searchInput = ref(query.search)
const { data: result, state, error, showSkeleton, load: requestPage, clear } = usePageLoad<DevicePage>(page => !page.items.length)
const stats = usePageLoad<{ groups: DeviceGroup[]; totals: Awaited<ReturnType<typeof getDeviceGroupTotals>> }>(() => false)
const { data: groupData, state: groupState } = stats
const detailMode = ref<'open' | 'compact' | 'closed'>('closed')
const detailDeviceUuid = ref('')
const archiveDetail = ref<DeviceDetailResponse | null>(null)
const detailLoading = ref(false)
const detailError = ref('')
const archiveTable = ref<TableSelectionController<DeviceListItem> | null>(null)
const selectedDeviceUuids = ref<string[]>([])
const selectedDeviceRows = ref<Record<string, DeviceListItem>>({})
let restoringSelection = false
const maintenanceVisible = ref(false)
const maintenanceMode = ref<'single' | 'batch'>('single')
const maintenanceGroup = ref<'basic' | 'engineering'>('basic')
const sharedLayoutKey = 'device-management.layout:v1' as const
const storedLayout = readUiPreference<{ contextWidth?: number }>(sharedLayoutKey, {})
const detailPanelWidth = storedLayout.contextWidth ?? 384
let detailGeneration = 0
let loadVersion = 0
let stopObservingDeviceInventory: (() => void) | undefined

const selection = computed(() => query.group ? [query.group] : [])
const categoryRows = computed(() => result.value?.categories ?? [])
const categoryOptions = computed(() => categoryRows.value.map(item => item.code))
const categoryLabels = computed(() => Object.fromEntries(categoryRows.value.map(item => [item.code, item.label])))
const subcategoryLabels = computed(() => Object.fromEntries(categoryRows.value.flatMap(item => item.subcategories.map(subcategory => [subcategory.code, subcategory.label]))))
const subcategoryOptions = computed(() => {
  const selected = new Set(query.categoryValues)
  const rows = selected.size ? categoryRows.value.filter(item => selected.has(item.code)) : categoryRows.value
  return [...new Set(rows.flatMap(item => item.subcategories.map(subcategory => subcategory.code)))]
})
const vendorOptions = computed(() => (result.value?.classification_catalog?.vendors ?? []).map(vendor => vendor.value))
const vendorLabels = computed(() => Object.fromEntries((result.value?.classification_catalog?.vendors ?? []).map(vendor => [vendor.value, vendor.label])))
const selectedRow = computed(() => result.value?.items.find(item => item.device_uuid === detailDeviceUuid.value) ?? null)
const selectedDevices = computed(() => selectedDeviceUuids.value.map(uuid => selectedDeviceRows.value[uuid]).filter(Boolean))
const loadErrorTitle = computed(() => {
  const detail = apiErrorDetail(error.value)
  if (detail.status === 401 || detail.status === 403) return t('device_archive.load_denied', '当前账号无权读取设备档案')
  if (['REQUEST_TIMEOUT', 'RAW_QUERY_TIMEOUT'].includes(detail.code)) return t('device_archive.load_timeout', '读取设备档案超时')
  if (['BACKEND_CONNECTION_INTERRUPTED', 'BACKEND_RESTARTED', 'CONNECTION_RESET'].includes(detail.code)) return t('device_archive.load_offline', '无法连接设备档案服务')
  return t('device_archive.load_failed', '设备档案列表加载失败')
})

const archiveColumns = computed<NcTableColumn<DeviceListItem>[]>(() => [
  { key: 'selection', label: '', type: 'selection', valueType: 'selection', fixed: 'left', hideable: false, stretch: 'none' },
  { key: 'name', label: '设备名称', valueType: 'name', fixed: 'left', minWidth: 196, stretch: 'priority', stretchWeight: 4 },
  { key: 'primary_address', label: '管理 IP', valueType: 'ip', minWidth: 142, stretch: 'normal', stretchWeight: 2 },
  { key: 'device_vendor', label: '厂商', valueType: 'text', minWidth: 126, stretch: 'normal', displayValue: row => row.vendor_label || row.device_vendor || '—' },
  { key: 'device_category', label: '设备大类', valueType: 'text', minWidth: 126, stretch: 'normal', displayValue: row => row.device_category_label || '—' },
  { key: 'device_subcategory', label: '设备子类', valueType: 'text', minWidth: 136, stretch: 'normal', displayValue: row => row.device_subcategory_label || '—' },
  { key: 'device_model', label: '型号', valueType: 'text', minWidth: 144, stretch: 'normal', displayValue: row => row.device_model || row.model || '—' },
  { key: 'mac_address', label: 'MAC 地址', valueType: 'mac', minWidth: 152, stretch: 'normal', visible: false },
  { key: 'serial_number', label: '序列号', valueType: 'text', minWidth: 152, stretch: 'normal', visible: false },
  { key: 'login_protocol', label: '登录协议', valueType: 'text', width: 104, stretch: 'none', visible: false },
  { key: 'site_name', label: '所属局点', valueType: 'text', minWidth: 152, stretch: 'normal', visible: false, displayValue: () => result.value?.site_name || '—' },
  { key: 'work_scope_status', label: '参与收集', valueType: 'status', cellKind: 'tag', width: 126, stretch: 'none' },
  { key: 'connection_status', label: '连接状态', valueType: 'status', cellKind: 'tag', width: 112, stretch: 'none' },
  { key: 'metadata_updated_at', label: '资料更新时间', valueType: 'datetime', minWidth: 168, stretch: 'none' },
  { key: 'system_name', label: '系统名', valueType: 'name', minWidth: 150, stretch: 'normal', visible: false },
  { key: 'group_name', label: '设备分组', valueType: 'text', minWidth: 132, stretch: 'normal', visible: false, displayValue: row => row.group_name || '未分组' },
  { key: 'backup_address', label: '备用地址', valueType: 'ip', minWidth: 142, stretch: 'normal', visible: false },
  { key: 'collection_support', label: '采集适配', valueType: 'status', minWidth: 118, stretch: 'none', visible: false, displayValue: row => row.collection_support?.supported ? '已支持' : '暂未适配' },
  { key: 'remark', label: '备注', valueType: 'description', minWidth: 180, stretch: 'priority', visible: false },
  { key: 'last_collected_at', label: '最后采集时间', valueType: 'datetime', minWidth: 168, stretch: 'none', visible: false },
  { key: 'last_collect_status', label: '采集状态', valueType: 'status', cellKind: 'tag', minWidth: 112, stretch: 'none', visible: false },
  { key: 'actions', label: '操作', valueType: 'actions', cellKind: 'actions', actionLabels: ['查看档案'], width: 108, fixed: 'right', stretch: 'none' },
])

watch(query, () => {
  savedQuery = { site: siteKey(), query: JSON.parse(JSON.stringify(query)) as ArchiveQuery }
}, { deep: true })

async function load(page = query.page): Promise<void> {
  if (nativeArchiveMode.value) return
  const version = ++loadVersion
  query.page = page
  const params = {
    search: query.search, page, page_size: query.pageSize, work_scope_status: 'all' as const,
    group_values: selection.value, vendor_values: query.vendorValues,
    device_category_values: query.categoryValues, device_subcategory_values: query.subcategoryValues,
    connection_status_values: query.connectionValues,
    work_scope_status_values: query.workScopeValues, sort_by: query.sortBy, sort_order: query.sortOrder,
  }
  await requestPage(JSON.stringify([site, params]), signal => listDevices(params, signal))
  if (!['SUCCESS', 'EMPTY'].includes(state.value)) return
  const current = result.value
  if (!current || version !== loadVersion) return
  if (query.group && query.group !== '__ungrouped__' && !current.groups.some(group => String(group.id) === query.group)) selectGroup([])
  else query.page = current.page
  await nextTick()
  if (version !== loadVersion) return
  restoringSelection = true
  archiveTable.value?.clearSelection?.()
  const selected = new Set(selectedDeviceUuids.value)
  current.items.filter(row => selected.has(row.device_uuid)).forEach(row => archiveTable.value?.toggleRowSelection?.(row, true))
  await nextTick()
  restoringSelection = false
}

function loadGroups(): Promise<void> {
  if (nativeArchiveMode.value) return Promise.resolve()
  return stats.load(site, async signal => {
    const [groups, totals] = await Promise.all([listDeviceGroups(signal), getDeviceGroupTotals(signal)])
    return { groups, totals }
  })
}

function refresh(): void { void loadGroups(); void load() }

function selectGroup(groups: string[]): void {
  const group = groups[0] || ''
  if (query.group === group) return
  query.group = group
  clear()
  void load(1)
}

function submitSearch(): void {
  const search = searchInput.value.trim()
  if (query.search === search) return
  query.search = search
  clear()
  void load(1)
}

function changeFilters(): void {
  query.subcategoryValues = query.subcategoryValues.filter(value => subcategoryOptions.value.includes(value))
  clear()
  void load(1)
}

function changePageSize(): void { clear(); void load(1) }

function onSelectionChange(rows: DeviceListItem[]): void {
  if (restoringSelection) return
  const currentPageIds = new Set(result.value?.items.map(row => row.device_uuid) ?? [])
  const selected = new Set(selectedDeviceUuids.value.filter(uuid => !currentPageIds.has(uuid)))
  const snapshots = { ...selectedDeviceRows.value }
  for (const uuid of currentPageIds) delete snapshots[uuid]
  for (const row of rows) {
    selected.add(row.device_uuid)
    snapshots[row.device_uuid] = row
  }
  selectedDeviceUuids.value = [...selected]
  selectedDeviceRows.value = snapshots
}

function clearArchiveSelection(): void {
  selectedDeviceUuids.value = []
  selectedDeviceRows.value = {}
  archiveTable.value?.clearSelection?.()
}

function openBatchMaintenance(): void {
  if (!selectedDeviceUuids.value.length) return
  maintenanceMode.value = 'batch'
  maintenanceGroup.value = 'basic'
  maintenanceVisible.value = true
}

function openBatchEngineeringMaintenance(): void {
  if (!selectedDeviceUuids.value.length) return
  maintenanceMode.value = 'batch'
  maintenanceGroup.value = 'engineering'
  maintenanceVisible.value = true
}

function openSingleMaintenance(): void {
  if (!selectedRow.value) return
  maintenanceMode.value = 'single'
  maintenanceGroup.value = 'basic'
  maintenanceVisible.value = true
}

function openSingleEngineeringMaintenance(): void {
  if (!selectedRow.value) return
  maintenanceMode.value = 'single'
  maintenanceGroup.value = 'engineering'
  maintenanceVisible.value = true
}

function handleMaintenanceSaved(deviceUuids: string[]): void {
  notifyDeviceInventoryChanged({ siteId: site, updatedDeviceUuids: deviceUuids })
}

async function openArchive(row: DeviceListItem): Promise<void> {
  await loadArchive(row, false)
}

async function loadArchive(row: DeviceListItem, refresh: boolean): Promise<void> {
  if (nativeArchiveMode.value) return
  detailMode.value = 'open'
  if (!refresh && detailDeviceUuid.value === row.device_uuid && (archiveDetail.value || detailLoading.value)) return
  detailDeviceUuid.value = row.device_uuid
  archiveDetail.value = null
  detailError.value = ''
  detailLoading.value = true
  const generation = ++detailGeneration
  try {
    const response = await getDevice(row.device_uuid)
    if (generation === detailGeneration && detailDeviceUuid.value === row.device_uuid) archiveDetail.value = response
  } catch {
    if (generation === detailGeneration) detailError.value = '设备档案详情加载失败'
  } finally {
    if (generation === detailGeneration) detailLoading.value = false
  }
}

function setDetailMode(mode: typeof detailMode.value): void {
  detailMode.value = mode
  if (mode === 'closed') {
    detailGeneration++
    detailDeviceUuid.value = ''
    archiveDetail.value = null
    detailError.value = ''
  }
}

function openFullDetail(): void {
  if (detailDeviceUuid.value) void router.push({ name: 'device-detail', params: { deviceId: detailDeviceUuid.value } })
}

function openConsole(): void {
  const device = archiveDetail.value?.device ?? selectedRow.value
  if (!device) return
  void openDeviceConsoleTab({
    deviceUuid: device.device_uuid,
    deviceName: device.name,
    primaryAddress: device.primary_address,
  })
}

function formatValue(value: unknown): string { return value === null || value === undefined || value === '' ? '—' : String(value) }
function workScopeLabel(value: WorkScopeStatus | undefined): string { return value === 'included' ? '参与收集' : value === 'excluded' ? '不参与收集' : '—' }
function connectionLabel(value: string): string { return ({ UNKNOWN: '未测试', TESTING: '测试中', REACHABLE: '可达', UNREACHABLE: '不可达', AUTH_FAILED: '认证失败', ERROR: '任务异常' } as Record<string, string>)[value] || value || '—' }

function reloadSite(): void {
  if (nativeArchiveMode.value) { void loadNativeArchiveScope(); return }
  site = siteKey()
  Object.assign(query, defaultQuery())
  searchInput.value = ''
  clear()
  stats.clear()
  clearArchiveSelection()
  setDetailMode('closed')
  refresh()
}

function handleDeviceInventoryChanged(detail: { siteId: string; deletedDeviceUuids?: string[]; updatedDeviceUuids?: string[] }): void {
  if (nativeArchiveMode.value) return
  const deletedDeviceUuids = detail?.deletedDeviceUuids ?? []
  const updatedDeviceUuids = detail?.updatedDeviceUuids ?? []
  if (!detail || detail.siteId !== site || (!deletedDeviceUuids.length && !updatedDeviceUuids.length)) return
  const deleted = new Set(deletedDeviceUuids)
  loadVersion++
  clear()
  selectedDeviceUuids.value = selectedDeviceUuids.value.filter(uuid => !deleted.has(uuid))
  selectedDeviceRows.value = Object.fromEntries(Object.entries(selectedDeviceRows.value).filter(([uuid]) => !deleted.has(uuid)))
  if (deleted.has(detailDeviceUuid.value)) setDetailMode('closed')
  else if (updatedDeviceUuids.includes(detailDeviceUuid.value) && selectedRow.value) void loadArchive(selectedRow.value, true)
  void loadGroups()
  void load(query.page)
}

watch(siteContextMode, mode => { if (mode === 'v2-product' && !nativeArchiveMode.value) enterNativeArchiveMode() })
watch(() => [siteContextState.value, activeSiteContext.value?.siteId, activeSiteContext.value?.revision], () => {
  if (!nativeArchiveMode.value) return
  clearNativeArchiveScope()
  if (siteContextState.value === 'ready') void loadNativeArchiveScope()
}, { flush: 'sync' })
onActivated(() => {
  if (nativeArchiveMode.value) { if (!nativeArchiveScope.value) void loadNativeArchiveScope() }
  else if (state.value !== 'LOADING') refresh()
})
onMounted(() => {
  window.addEventListener(SITE_CONTEXT_CHANGED_EVENT, reloadSite)
  archiveRuntimeListener = onPlatformRuntimeStatusChanged(status => {
    if (status.state === 'ready' && (nativeArchiveMode.value || getRuntimeConfig().integerPersistentReadOnly)) enterNativeArchiveMode()
    else if (nativeArchiveMode.value) clearNativeArchiveScope()
  })
  if (nativeArchiveMode.value) { void loadNativeArchiveScope(); return }
  stopObservingDeviceInventory = observeDeviceInventoryChanged(handleDeviceInventoryChanged)
  refresh()
})
onBeforeUnmount(() => {
  loadVersion++; detailGeneration++
  clearNativeArchiveScope()
  archiveRuntimeListener?.(); stopObservingDeviceInventory?.()
  window.removeEventListener(SITE_CONTEXT_CHANGED_EVENT, reloadSite)
})
</script>

<template>
  <section class="device-archive-list" aria-label="设备档案">
    <template v-if="nativeArchiveMode">
      <DeviceArchiveNativeWorkspace v-if="nativeArchiveScope" :key="`${nativeArchiveScope.siteId}:${nativeArchiveScope.launchId}`"
        :focused-device-id="props.focusedDeviceId" :expected-site-id="nativeArchiveScope.siteId" :expected-launch-id="nativeArchiveScope.launchId" :site-name="nativeArchiveScope.siteName" :copy-readonly="nativeArchiveScope.copyReadonly" :archive-editable="nativeArchiveScope.archiveEditable" :port-create-enabled="nativeArchiveScope.portCreateEnabled" :fit-ap-controller-create-enabled="nativeArchiveScope.fitApControllerCreateEnabled" :peer-source-enabled="nativeArchiveScope.peerSourceEnabled" />
      <div v-else-if="nativeArchiveError" class="archive-main">
        <el-alert type="error" :title="nativeArchiveError" :closable="false" />
        <el-button @click="loadNativeArchiveScope">重试</el-button>
      </div>
      <el-skeleton v-else :rows="8" animated />
    </template>
    <template v-else>
    <div class="archive-workspace">
      <DeviceGroupPanel
        :groups="groupData?.groups ?? result?.groups ?? []" :counts="groupData?.groups ?? []" :totals="groupData?.totals" :selection="selection"
        :manage-disabled="!isFeatureEnabled('capability.devices.write')" @select="selectGroup"
        @manage="router.push({ name: 'device-management', query: { action: 'manage-groups' } })"
      >
        <el-alert v-if="groupState === 'ERROR'" type="error" :closable="false" :title="t('device_groups.load_failed', '分组加载失败')">
          <el-button link @click="loadGroups">{{ t('common.retry', '重试') }}</el-button>
        </el-alert>
      </DeviceGroupPanel>

      <main class="archive-main" :data-state="state.toLowerCase()" :aria-busy="state === 'LOADING' || state === 'REFRESHING'">
        <header class="content-card archive-heading">
          <div><h1>{{ t('nav.device-archives', '设备档案') }}</h1><small v-if="result">{{ result.total }} 台设备 · 完整属性与采集档案</small></div>
          <el-button :icon="Refresh" :loading="state === 'REFRESHING'" @click="refresh">{{ t('common.refresh', '刷新') }}</el-button>
        </header>

        <div v-if="selectedDeviceUuids.length" class="content-card archive-batch-bar" role="group" aria-label="设备档案批量操作">
          <strong>已选 {{ selectedDeviceUuids.length }} 台</strong>
          <el-button type="primary" plain :icon="Edit" :disabled="!isFeatureEnabled('capability.devices.write')" @click="openBatchMaintenance">批量设置</el-button>
          <el-button plain :icon="Edit" :disabled="!isFeatureEnabled('capability.devices.write')" @click="openBatchEngineeringMaintenance">批量设置工程属性</el-button>
          <el-button link @click="clearArchiveSelection">清空选择</el-button>
          <small>跨分页选择会保留，仅修改批量表单中明确启用的字段</small>
        </div>

        <div class="content-card archive-filters">
          <form class="archive-filter-row archive-filter-row--core" @submit.prevent="submitSearch">
            <el-input v-model="searchInput" :prefix-icon="Search" clearable :aria-label="t('device_groups.search_inventory', '搜索设备名称或管理 IP')" :placeholder="t('device_groups.search_inventory', '搜索设备名称或管理 IP')" @clear="submitSearch" />
            <NcMultiValueFilter v-model="query.categoryValues" :options="categoryOptions" :labels="categoryLabels" placeholder="全部大类" @change="changeFilters" />
            <NcMultiValueFilter v-model="query.subcategoryValues" :options="subcategoryOptions" :labels="subcategoryLabels" placeholder="全部子类" @change="changeFilters" />
            <NcMultiValueFilter v-model="query.connectionValues" :options="['UNKNOWN', 'TESTING', 'REACHABLE', 'UNREACHABLE', 'AUTH_FAILED', 'ERROR']" :labels="{ UNKNOWN: '未测试', TESTING: '测试中', REACHABLE: '可达', UNREACHABLE: '不可达', AUTH_FAILED: '认证失败', ERROR: '任务异常' }" placeholder="全部连接状态" @change="changeFilters" />
            <NcMultiValueFilter v-model="query.vendorValues" :options="vendorOptions" :labels="vendorLabels" allow-custom placeholder="全部厂商" @change="changeFilters" />
            <el-button native-type="submit">{{ t('device_archive.search_action', '搜索') }}</el-button>
          </form>
          <div class="archive-filter-row archive-filter-row--advanced">
            <NcMultiValueFilter v-model="query.workScopeValues" :options="['included', 'excluded']" :labels="{ included: '参与收集', excluded: '不参与收集' }" placeholder="全部参与范围" @change="changeFilters" />
            <el-select v-model="query.sortBy" aria-label="档案排序字段" @change="changeFilters">
              <el-option label="默认排序" value="default" /><el-option label="按名称" value="name" /><el-option label="按管理 IP" value="primary_address" />
              <el-option label="按资料更新时间" value="metadata_updated_at" /><el-option label="按最后采集时间" value="last_collected_at" />
              <el-option label="按采集状态" value="last_collect_status" /><el-option label="按连接状态" value="status" />
            </el-select>
            <el-select v-model="query.sortOrder" aria-label="档案排序方向" @change="changeFilters"><el-option label="升序" value="asc" /><el-option label="降序" value="desc" /></el-select>
          </div>
        </div>

        <el-alert v-if="state === 'ERROR'" type="error" :closable="false" :title="loadErrorTitle" class="archive-alert"><el-button size="small" @click="load()">{{ t('common.retry', '重试') }}</el-button></el-alert>

        <section class="content-card archive-table-card">
          <el-skeleton v-if="showSkeleton" :rows="6" aria-busy="true" />
          <NcDataTable v-else-if="result" ref="archiveTable" v-loading="state === 'REFRESHING'" compact table-id="device-archive-list-v2" route-key="/devices/archive"
            :data="result.items" :columns="archiveColumns" row-key="device_uuid" height="100%" :empty-text="t('device_archive.empty', '没有匹配的设备')" @selection-change="onSelectionChange" @row-dblclick="openArchive">
            <template #cell-work_scope_status="{ row }"><el-tag :type="row.work_scope_status === 'included' ? 'success' : 'info'">{{ workScopeLabel(row.work_scope_status) }}</el-tag></template>
            <template #cell-connection_status="{ row }"><el-tag :type="row.connection_status === 'REACHABLE' ? 'success' : row.connection_status === 'AUTH_FAILED' || row.connection_status === 'ERROR' ? 'danger' : 'info'">{{ connectionLabel(row.connection_status) }}</el-tag></template>
            <template #cell-actions="{ row }"><el-button link type="primary" :icon="View" @click="openArchive(row)">查看</el-button></template>
          </NcDataTable>
          <el-pagination v-if="result && result.total" v-model:current-page="query.page" v-model:page-size="query.pageSize" :total="result.total" :page-sizes="[20, 50, 100, 200]"
            layout="total, sizes, prev, pager, next" @current-change="load" @size-change="changePageSize" />
        </section>
      </main>

      <div v-if="detailMode !== 'closed'" class="archive-detail-drawer">
        <ContextPanel :preferred-width="detailPanelWidth" id="archive-detail-panel" title="设备档案详情" :mode="detailMode" kind="device" @update:mode="setDetailMode">
          <div class="archive-detail-body">
            <el-skeleton v-if="detailLoading" :rows="9" animated />
            <el-alert v-else-if="detailError" :title="detailError" type="error" :closable="false" />
            <template v-else-if="archiveDetail">
              <div class="archive-detail-title"><div><h2>{{ archiveDetail.device.name || selectedRow?.name || '—' }}</h2><small>{{ archiveDetail.device.device_uuid }}</small></div><el-tag :type="archiveDetail.device.connection_status === 'REACHABLE' ? 'success' : 'info'">{{ connectionLabel(archiveDetail.device.connection_status) }}</el-tag></div>
              <section><h3>设备身份</h3><dl>
                <dt>名称</dt><dd>{{ formatValue(archiveDetail.device.name) }}</dd><dt>管理 IP</dt><dd>{{ formatValue(archiveDetail.device.primary_address) }}</dd>
                <dt>备用地址</dt><dd>{{ formatValue(archiveDetail.device.backup_address) }}</dd><dt>MAC</dt><dd>{{ formatValue(archiveDetail.fact?.mac_address || archiveDetail.device.mac_address) }}</dd>
                <dt>序列号</dt><dd>{{ formatValue(archiveDetail.fact?.serial_number) }}</dd>
              </dl></section>
              <section><h3>设备属性</h3><dl>
                <dt>厂商</dt><dd>{{ formatValue(archiveDetail.device.vendor_label || archiveDetail.device.device_vendor) }}</dd><dt>大类</dt><dd>{{ formatValue(archiveDetail.device.device_category_label) }}</dd>
                <dt>子类</dt><dd>{{ formatValue(archiveDetail.device.device_subcategory_label) }}</dd><dt>型号</dt><dd>{{ formatValue(archiveDetail.fact?.model || archiveDetail.device.device_model) }}</dd>
              </dl></section>
              <section><h3>设备运行</h3><dl>
                <dt>物理位置</dt><dd>{{ formatValue(archiveDetail.device.location) }}</dd>
                <dt>参与收集</dt><dd>{{ workScopeLabel(archiveDetail.device.work_scope_status) }}</dd>
                <dt>连接状态</dt><dd>{{ connectionLabel(archiveDetail.device.connection_status) }}</dd><dt>系统版本</dt><dd>{{ formatValue(archiveDetail.fact?.software_version) }}</dd>
              </dl></section>
              <section><h3>采集与扩展</h3><dl>
                <dt>资料更新时间</dt><dd>{{ formatValue(archiveDetail.device.metadata_updated_at) }}</dd><dt>最后采集时间</dt><dd>{{ formatValue(archiveDetail.device.last_collected_at) }}</dd>
                <dt>采集状态</dt><dd>{{ formatValue(archiveDetail.device.last_collect_status) }}</dd>
                <dt>最近测试时间</dt><dd>{{ formatValue(archiveDetail.device.last_test_time) }}</dd><dt>备注</dt><dd>{{ formatValue(archiveDetail.device.remark) }}</dd>
              </dl></section>
              <div class="archive-detail-actions">
                <el-button :icon="Edit" :disabled="!isFeatureEnabled('capability.devices.write')" @click="openSingleMaintenance()">编辑基本资料</el-button>
                <el-button :icon="Edit" :disabled="!isFeatureEnabled('capability.devices.write')" @click="openSingleEngineeringMaintenance()">编辑工程属性</el-button>
                <el-button :icon="Connection" @click="openConsole">控制台</el-button>
                <el-button type="primary" plain @click="openFullDetail">打开完整技术档案</el-button>
              </div>
            </template>
          </div>
        </ContextPanel>
      </div>
    </div>
    <DeviceArchiveMaintenanceDialog v-model="maintenanceVisible" :mode="maintenanceMode" :group="maintenanceGroup" :basic-only="maintenanceGroup === 'basic'" :engineering-only="maintenanceGroup === 'engineering'" :device="selectedRow"
      :device-uuids="maintenanceMode === 'single' && selectedRow ? [selectedRow.device_uuid] : selectedDeviceUuids"
      :selected-devices="maintenanceMode === 'single' && selectedRow ? [selectedRow] : selectedDevices"
      :categories="categoryRows" :vendors="(result?.classification_catalog?.vendors ?? []).map(item => ({ value: item.value, label: item.label }))"
      @saved="handleMaintenanceSaved" />
    </template>
  </section>
</template>

<style scoped src="./deviceArchiveWorkspace.css"></style>
