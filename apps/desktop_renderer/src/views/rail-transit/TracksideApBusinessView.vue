<script setup lang="ts">
import { OPTICAL_ALARM_THRESHOLD_CHANGED } from '../../types/systemSettings'
import NcFloatingWindow from '../../components/workspace/NcFloatingWindow.vue'
import EngineeringContextPanel from '../../components/rail-transit/EngineeringContextPanel.vue'
import TracksideApEngineeringEditor from './TracksideApEngineeringEditor.vue'
import TracksideApIssuesDialog from './TracksideApIssuesDialog.vue'
import { inject } from 'vue'
import { routeLocationKey } from 'vue-router'
import { computed, h, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox, ElTag } from 'element-plus'
import { ApiRequestError } from '../../api/client'

import {
  getTracksideApBusinessExportProposal,
  getTracksideApConcurrency,
  getTracksideApOnlineStatus,
  getTracksideApTask,
  getTracksideApWpsTask,
  listTracksideWpsTargets,
  listTracksideApBusiness,
  testTracksideWpsTarget,
  startTracksideApBusinessExport,
  saveTracksideApConcurrency,
  startTracksideApUpdate,
  syncTracksideWpsDocument,
} from '../../api/tracksideApBusiness'
import NcOpticalEvidence from '../../components/table/NcOpticalEvidence.vue'
import NcDataTable from '../../components/table/NcDataTable.vue'
import NcStatusTag from '../../components/NcStatusTag.vue'
import NcMultiValueFilter from '../../components/table/NcMultiValueFilter.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import { isFeatureEnabled } from '../../features'
import { t } from '../../i18n/runtime'
import { useUserSelectedExport } from '../../composables/useUserSelectedExport'
import { useExternalTerminalLauncher } from '../../composables/useExternalTerminalLauncher'
import { useDeviceConsoleTab } from '../../composables/useDeviceConsoleTab'
import { currentNativeConsoleScope, openNativeDeviceConsole, type NativeDeviceConsoleTarget } from '../../composables/useNativeDeviceConsole'
import { downloadBackendResource,getPlatformAdapter, getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { canRequestV2NativeCollection, fitApOpticalSelection, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import { activeSiteContext, siteContextMode, siteContextState } from '../../stores/siteContext'
import { getIntegerCatalogDevice, getIntegerRuntimeReady, listIntegerCatalogOrganizations, validIntegerId } from '../../api/v2IntegerCatalog'
import type { IntegerCatalogDeviceDetail, IntegerCatalogOrganization, IntegerWireId } from '../../api/v2IntegerCatalog'
import { getSwitchLldpPage } from '../../api/v2SwitchLldp'
import type { SwitchLldpAssociation, SwitchLldpPage } from '../../api/v2SwitchLldpScope'
import { getFitApOpticalPage } from '../../api/v2FitApOptical'
import type { FitApOpticalPage } from '../../api/v2FitApOpticalScope'
import V2CollectionHistoryPanel from '../devices/V2CollectionHistoryPanel.vue'
import TracksideSiteOpticalHistory from './TracksideSiteOpticalHistory.vue'
import NativeSwitchOpticalHistory from './NativeSwitchOpticalHistory.vue'
import TracksideOpticalParentArchive from './TracksideOpticalParentArchive.vue'
import V2SwitchBatchPanel from '../devices/V2SwitchBatchPanel.vue'
import { getV2PersistedTaskRawEvidence } from '../../api/v2CollectionHistory'
import { decodeV2HistoryRawText } from '../../api/v2HistoryRawText'
import { getOpticalBatch, startOpticalBatch, stopOpticalBatch, type OpticalBatchStatus } from '../../api/v2OpticalBatch'
import { getOpticalParentCurrent, getOpticalParentStatus, newOpticalParentIdempotencyKey, startOpticalParent, stopOpticalParent, type OpticalParentItem, type OpticalParentSelector, type OpticalParentStatus } from '../../api/v2OpticalParent'
import { getTracksideApBusinessPage, getTracksideApInventorySummary, getTracksideApPlacement, getTracksideApSelection } from '../../api/v2TracksideAp'
import { TRACKSIDE_AP_COLUMNS, TRACKSIDE_OPTICAL_EVIDENCE_LABELS, TRACKSIDE_ASSOCIATION_EVIDENCE_LABELS, countTracksidePageEvidence, tracksideApDisplayValue, tracksideApId, tracksideApPageTsv, tracksideApOpticalFactTsv,tracksideApWorkbookQuery } from '../../api/v2TracksideApScope'
import type { TracksideApBusinessPage as NativeTracksidePage, TracksideApBusinessRow as NativeTracksideRow, TracksideApFilters, TracksideApInventorySummary, TracksideApOpticalFactExportRow, TracksideApPlacement, TracksideApOrganization, TracksideApSelection, TracksideApSelectionRole } from '../../api/v2TracksideApScope'
import { getActiveSite } from '../../api/siteStorage'
import type { NcDataTableContextMenuItem } from '../../components/table/NcDataTableContextMenu'
import {
  BEFORE_SITE_SWITCH_EVENT,
  SITE_CONTEXT_CHANGED_EVENT,
  SITE_SWITCH_METADATA_EVENT,
  type SiteContextChangedDetail,
  type SiteSwitchMetadataDetail,
} from '../../workspace/site-switch'
import TracksideApWpsConfigDialog from './TracksideApWpsConfigDialog.vue'
import { openWpsDocumentUrl } from './wpsDocumentLink'
import type {
  TracksideApBusinessPage,
  TracksideApBusinessRow,
  TracksideApOnlineStatus,
  TracksideApOnlineStatusRow,
  TracksideApScopeExcluded,
  TracksideApUnmatchedOnline,
  TracksideApTask,
  TracksideApUpdateRequest,
  WpsTracksideTarget,
} from '../../types/tracksideApBusiness'
import { useTaskStore } from '../../stores/tasks'
import type { TaskItem } from '../../types/task'
import { displayInterfaceName } from '../../utils/interfaceName'
import { TRACKSIDE_AP_BUSINESS_EXPORT_TASK_TYPE } from './tracksideApBusinessArtifact'
import { activeTaskStatuses } from '../../utils/taskStatus'
import {
  displaySwitchVendor,
  displayTracksideSnapshotTime,
  displayTracksideValue,
} from './tracksideApBusinessDisplay'

const userSelectedExport = useUserSelectedExport()
const taskStore = useTaskStore()
const terminalLauncher = useExternalTerminalLauncher()
const { openDeviceConsoleTab } = useDeviceConsoleTab()
const {
  busy: terminalLoading,
  fitApTerminalVisible: terminalVisible,
  fitApTerminalType: terminalType,
  fitApTerminalOptions: terminalOptions,
  launchSelectedFitApTerminal,
} = terminalLauncher
const activeStates = new Set(activeTaskStatuses)
const TRACKSIDE_AP_ONLINE_OPTICAL_PROBLEM_HEADER_LINES = ['已上线AP', '光衰问题数'] as const
const TRACKSIDE_AP_ONLINE_OPTICAL_PROBLEM_HEADER = TRACKSIDE_AP_ONLINE_OPTICAL_PROBLEM_HEADER_LINES.join('\n')
const businessTaskTypes = new Set([
  'trackside_ap_optical_update',
  TRACKSIDE_AP_BUSINESS_EXPORT_TASK_TYPE,
  'trackside_ap_wps_sync',
])
const businessProjectionTaskTypes = new Set([
  'trackside_ap_optical_update',
  'trackside_ap_wps_sync',
  'device_detail_collect',
  'device_optical_refresh',
  'ac_fit_ap_resources_refresh',
  'ac_fit_ap_detail_refresh',
  'ac_fit_ap_verbose_all_refresh',
  'ac_fit_ap_verbose_selected_refresh',
  'ac_fit_ap_optical_refresh',
])
const route = inject(routeLocationKey, undefined)
const initialLoading = ref(false)
const refreshing = ref(false)
const taskSubmitting = ref(false)
const wpsSyncing = ref(false)
const updatingAndSyncing = ref(false)
const selectedConcurrency = ref(20)
const concurrencyOptions = [10, 20, 50, 100, 200, 500]
const wpsTargets = ref<WpsTracksideTarget[]>([])
const wpsSiteId = ref('')
const wpsConfigVisible = ref(false)
const pendingScopeKey = ref('')
const loadError = ref('')
const actionError = ref('')
const page = ref<TracksideApBusinessPage | null>(null)
const onlineStatus = ref<TracksideApOnlineStatus | null>(null)
const onlineStatusLoading = ref(false)
const onlineStatusError = ref('')
const onlineStatusVisible = ref(false)
const diagnosticsExpanded = ref(false)
const excludedVisible = ref(false)
const unmatchedVisible = ref(false)
const currentTaskId = ref('')
const opticalUpdateTaskId = ref('')
const wpsSyncTaskId = ref('')
const selectedRows = ref<TracksideApBusinessRow[]>([])
const engineeringRow = ref<TracksideApBusinessRow>()
const engineeringVisible = ref(false)
const issueTarget = ref<{ site: string; apUuid: string; apName: string }>()
const selectedStationNames = ref<string[]>([])
const filters = reactive({ station: '', query: '', optical_anomaly_only: false, page: 1, page_size: 50 })
const pageActive = ref(true)
const pageDirty = ref(false)
const lastLoadedAt = ref(0)
const pendingRefreshReason = ref('')
const savedTableScroll = reactive({ top: 0, left: 0 })
const businessTableHost = ref<HTMLElement | null>(null)
const desktopHost = computed(() => getPlatformAdapter().hostType === 'electron')
const deviceTerminalFeatureEnabled = computed(() => isFeatureEnabled('capability.devices.desktop_actions'))
const fitApTerminalFeatureEnabled = computed(() => (
  isFeatureEnabled('capability.ac.external_terminal')
  && isFeatureEnabled('capability.desktop_native_integration')
))
const wpsSyncFeatureEnabled = computed(() => isFeatureEnabled('capability.trackside_ap.wps_sync'))
const wpsTaskRunning = computed(() => tracksideTasks.value.some(
  (item) => item.type === 'trackside_ap_wps_sync' && activeStates.has(item.status),
))
const wpsDocumentTarget = computed(() => wpsTargets.value.find(
  (target) => target.target_code === 'wps_standard_spreadsheet',
))
const wpsConfigurationMissing = computed(() => (
  wpsSyncFeatureEnabled.value
  && Boolean(wpsDocumentTarget.value?.enabled)
  && (
    !wpsDocumentTarget.value?.document_open_url
    || !wpsDocumentTarget.value?.webhook_url
    || !wpsDocumentTarget.value?.token_configured
  )
))
const wpsDocumentReady = computed(() => Boolean(
  wpsDocumentTarget.value?.enabled
  && wpsTargetDeploymentReady(wpsDocumentTarget.value),
))

function wpsTargetDeploymentReady(target: WpsTracksideTarget): boolean {
  return Boolean(
    target.runtime_capability === 'VERIFIED'
    && ['BOUND', 'UNBOUND'].includes(target.binding_status || '')
  )
}
let loadGeneration = 0
let onlineStatusGeneration = 0
let rowsController: AbortController | undefined
let onlineStatusController: AbortController | undefined
const siteGeneration = ref(0)
let wpsRequestGeneration = 0
let pageMounted = false
let taskObservationReady = false
let siteSwitchPending = false
const BUSINESS_PAGE_STALE_MS = 5 * 60 * 1000
const terminalTaskRefreshes = new Set<string>()
const businessColumns: NcTableColumn<TracksideApBusinessRow>[] = [
  { key: 'selection', label: '', type: 'selection', valueType: 'selection', width: 48, fixed: 'left', hideable: false },
  { key: 'site', label: '站点', valueType: 'name', fixed: 'left' },
  { key: 'device_name', label: '车站交换机', valueType: 'name' },
  { key: 'switch_vendor', label: '交换机厂商', valueType: 'name', displayValue: (row) => displaySwitchVendor(row.switch_vendor) },
  { key: 'interface_name', label: '接口', valueType: 'port', displayValue: (row) => displayTracksideValue(displayInterfaceName(row.interface_name)) },
  { key: 'link_status', label: '链路', valueType: 'status' },
  { key: 'ap_mac', label: 'AP MAC', valueType: 'mac', stretch: 'priority' },
  { key: 'ap_name', label: 'AP名称', valueType: 'name' },
  { key: 'switch_rx_power', label: t('optical.switch_rx', '交换机侧收光光衰'), valueType: 'number' },
  { key: 'switch_optical_status', label: t('optical.switch_status', '交换机侧光衰状态'), valueType: 'status', cellKind: 'tag' },
  { key: 'ap_rx_power', label: t('optical.ap_rx', 'AP侧收光光衰'), valueType: 'number' },
  { key: 'ap_optical_status', label: t('optical.ap_status', 'AP侧光衰状态'), valueType: 'status', cellKind: 'tag' },
  { key: 'updated_at', label: t('trackside.snapshot.business_time', '业务更新时间'), valueType: 'datetime' },
  { key: 'actions', label: '操作', valueType: 'actions', cellKind: 'actions', actionLabels: [t('trackside.engineering.association', '工程关联'), t('engineering.context', '工程上下文'), '端口光衰历史', '问题记录', '更新站点', '更新 AP'] },
]

// The original mature business route owns both its table layout and the
// native inventory projection. Product scope is sticky across runtime loss;
// a failed or switching V2 session must never fall back to legacy requests.
const nativeProductSeen = ref(Boolean(getRuntimeConfig().integerPersistentReadOnly) || siteContextMode.value === 'v2-product')
const nativeRuntimeRevision = ref(0)
const nativeRuntimeAvailable = ref(true)
const nativeMode = computed(() => nativeProductSeen.value || siteContextMode.value === 'v2-product')
const nativeScope = computed(() => {
  nativeRuntimeRevision.value
  const scope = getRuntimeConfig().integerPersistentReadOnly
  const context = activeSiteContext.value
  if (!nativeMode.value || !nativeRuntimeAvailable.value || !scope || siteContextState.value !== 'ready'
    || !context || context.siteId !== scope.siteId || context.revision !== scope.launchId) return undefined
  return scope
})
function openNativeTracksideConsole(target: NativeDeviceConsoleTarget) {
  if (!nativeScope.value) return
  return openNativeDeviceConsole(nativeScope.value, target).catch(() => { ElMessage.error('无法打开控制台工作区') })
}
const nativeConsoleMenu: NcDataTableContextMenuItem<NativeTracksideRow>[] = [{
  key: 'native-switch-console',
  label: '打开交换机控制台',
  visible: ({ columnKey }) => (columnKey === 'device_name' || columnKey === 'interface_name')
    && isFeatureEnabled('module.console') && Boolean(currentNativeConsoleScope()),
  disabled: ({ row }) => row.switch_device_id == null || row.switch_address_id == null,
  action: ({ row }) => {
    if (row.switch_device_id != null && row.switch_address_id != null) {
      return openNativeTracksideConsole({ deviceId: row.switch_device_id, addressId: row.switch_address_id })
    }
  },
}, {
  key: 'native-ap-console',
  label: '打开 AP 控制台',
  visible: ({ columnKey }) => (columnKey === 'ap_name' || columnKey === 'ap_mac')
    && isFeatureEnabled('module.console') && Boolean(currentNativeConsoleScope()),
  action: ({ row }) => openNativeTracksideConsole({ deviceId: row.fit_ap_id }),
}]
const nativeScopeKey = computed(() => nativeScope.value ? `${nativeScope.value.siteId}:${nativeScope.value.launchId}:${nativeRuntimeRevision.value}` : '')
const nativePage = ref<NativeTracksidePage>()
const nativePlanningFilter = ref<NativeTracksideRow['planning_state'] | ''>('')
const nativeOpticalFilter = ref<NativeTracksideRow['ap_optical_state'] | ''>('')
const nativeOpticalAnomalyOnly = ref(false)
const nativeAssociationFilter = ref<NativeTracksideRow['association_state'] | ''>('')
const nativeEvidenceCounts = computed(() => countTracksidePageEvidence(nativePage.value?.items || []))
const nativeVisibleRows = computed(() => nativePage.value?.items || [])
const nativeEvidenceFiltered = computed(() => !!(nativePlanningFilter.value || nativeOpticalFilter.value || nativeAssociationFilter.value || nativeOpticalAnomalyOnly.value))
// Keep an explicit bounded basket across pages/station filters. The
// normal runtime admission must receive only these exact checked identities;
// selecting a station filter never silently authorizes every matching AP.
const NATIVE_AP_SELECTION_LIMIT = 40
const nativeSelectedApRows = ref<NativeTracksideRow[]>([])
type NativeAssociatedSwitch = { device_id: string; name: string; kind: 'switch'; state: string; associatedAddressId: string }
const nativeSwitchBatchSnapshot = ref<{ rows: NativeAssociatedSwitch[]; excluded: string[]; selectedCount:number }>()
const nativeSwitchBatchBusy = ref(false)
const nativeSwitchBatchAvailable = computed(() => {
  nativeRuntimeRevision.value
  return !!nativeScope.value && getRuntimeConfig().v2SwitchBatch === true
})
function prepareNativeAssociatedSwitches(): void {
  if (!nativeSwitchBatchAvailable.value || nativeSwitchBatchBusy.value || !nativeSelectedApRows.value.length) return
  const groups = new Map<string, { row: NativeAssociatedSwitch; apNames: string[]; conflicting: boolean }>()
  const excluded:string[] = []
  for (const ap of nativeSelectedApRows.value) {
    if (ap.association_state !== 'reported_ip_match' || ap.switch_device_id == null || ap.switch_address_id == null
      || !ap.lldp_observed_at_ns || !ap.device_name) {
      excluded.push(ap.ap_name + '：未确认唯一上联交换机及观测地址')
      continue
    }
    const device_id = tracksideApId(ap.switch_device_id), associatedAddressId = tracksideApId(ap.switch_address_id)
    const present = groups.get(device_id)
    if (present) {
      present.apNames.push(ap.ap_name)
      if (present.row.associatedAddressId !== associatedAddressId) present.conflicting = true
    } else groups.set(device_id, { row: {device_id, associatedAddressId, name:ap.device_name,kind:'switch',state:'已登记'},apNames:[ap.ap_name],conflicting:false })
  }
  const rows:NativeAssociatedSwitch[]=[]
  for (const group of groups.values()) {
    if (group.conflicting) excluded.push(group.apNames.join('、')+'：同一交换机存在不同观测地址，需重新核对 AP 关联')
    else rows.push(group.row)
  }
  nativeSwitchBatchSnapshot.value={rows,excluded,selectedCount:nativeSelectedApRows.value.length}
}
function closeNativeAssociatedSwitches():void {
  if (!nativeSwitchBatchBusy.value) nativeSwitchBatchSnapshot.value=undefined
}

const nativeSelectionRole = ref<'PRIMARY' | 'BACKUP'>('PRIMARY')
type NativeApSelectionTarget = { deviceId: string; addressId: string; acId: string; role: 'PRIMARY' | 'BACKUP'; name: string; address: string }
type NativeApSelectionFailure = { name: string; reason: string }
const nativeSelectionTargets = ref<NativeApSelectionTarget[]>([])
const nativeSelectionFailures = ref<NativeApSelectionFailure[]>([])
const nativeSelectionBusy = ref(false)
const nativeSelectionChecked = ref(false)
const nativeBatchBusy = ref(false)
const nativeBatchUnconfirmed=ref(false)
const nativeBatchStop = ref(false)
const currentNativeParentId = ref<number | string>()
let nativeBatchSource: 'parent' | 'ipc' | undefined
let parentPollController: AbortController | undefined
type NativeBatchState = 'waiting' | 'running' | 'observed' | 'readback_unconfirmed' | 'raw_only' | 'unconfirmed' | 'failed' | 'not_submitted'
type NativeBatchResult = {
  target: NativeApSelectionTarget
  state: NativeBatchState
  status: string
  reason?: string | null
  fact_count: number | null
  task_id: string | null
  session_id: string | null
  raw_receipt_sha256: string | null
}
type NativeParentDependencyResult = {
  key: string
  kind: 'AC_RESOURCES' | 'SWITCH_PORT_INVENTORY' | 'SWITCH_LLDP'
  label: string
  targetId: string
  addressId: string
  address: string
  role: 'PRIMARY' | 'BACKUP'
  state: NativeBatchState
  status: string
  taskId: string | null
  sessionId: string | null
  factCount: number | null
  rawReceipt: string | null
}
const nativeBatchResults = ref<NativeBatchResult[]>([])
const nativeParentDependencyResults = ref<NativeParentDependencyResult[]>([])
const nativeParentHistoryTarget = ref<NativeParentDependencyResult>()
const nativeParentHistoryEvidence = computed(() => {
  const selected = nativeParentHistoryTarget.value
  if (!selected?.taskId || !selected.sessionId || !selected.rawReceipt || nativeBatchBusy.value) return
  return { taskId: selected.taskId, sessionId: selected.sessionId, receipt: selected.rawReceipt }
})
const nativeParentRawPreview = ref<{ text: string; bytes: number; truncated: boolean }>()
const nativeParentRawLoading = ref(false)
const nativeParentRawError = ref(false)
let nativeParentRawRequest: AbortController | undefined
function clearNativeParentRaw() {
  nativeParentRawRequest?.abort()
  nativeParentRawRequest = undefined
  nativeParentRawPreview.value = undefined
  nativeParentRawLoading.value = false
  nativeParentRawError.value = false
}
watch([nativeParentHistoryTarget, nativeScopeKey, pageActive], clearNativeParentRaw, { flush: 'sync' })
watch(nativeParentDependencyResults, rows => {
  const selected = nativeParentHistoryTarget.value
  if (selected && !rows.some(row => row.key === selected.key && row.targetId === selected.targetId
    && row.role === selected.role && row.address === selected.address
    && row.taskId === selected.taskId && row.sessionId === selected.sessionId
    && row.state === selected.state && row.factCount === selected.factCount
    && row.rawReceipt === selected.rawReceipt)) {
    nativeParentHistoryTarget.value = undefined
  }
}, { flush: 'sync' })
onBeforeUnmount(clearNativeParentRaw)
const nativeParentHistoryOperation = computed<'AC_FIT_AP_RESOURCES' | 'SWITCH_PORT_INVENTORY' | 'SWITCH_LLDP' | undefined>(() => nativeParentHistoryTarget.value?.kind === 'AC_RESOURCES'
  ? 'AC_FIT_AP_RESOURCES' : nativeParentHistoryTarget.value?.kind)
async function readNativeParentRaw() {
  const scope = nativeScope.value, selected = nativeParentHistoryEvidence.value
  if (!scope || !selected || !pageActive.value || nativeParentRawLoading.value) return
  clearNativeParentRaw()
  const request = nativeParentRawRequest = new AbortController()
  nativeParentRawLoading.value = true
  try {
    const payload = await getV2PersistedTaskRawEvidence(scope, selected.taskId, selected.sessionId, selected.receipt, request.signal)
    if (nativeParentRawRequest !== request || request.signal.aborted) return
    const preview = payload.subarray(0, 8192)
    nativeParentRawPreview.value = {
      text: decodeV2HistoryRawText(preview), bytes: payload.byteLength, truncated: preview.length !== payload.length,
    }
  } catch {
    if (nativeParentRawRequest === request && !request.signal.aborted) nativeParentRawError.value = true
  } finally {
    if (nativeParentRawRequest === request) {
      nativeParentRawRequest = undefined
      nativeParentRawLoading.value = false
    }
  }
}
const nativeBatchHistoryTarget = ref<NativeApSelectionTarget>()
const nativeBatchHistoryEvidence = computed(() => {
  const target = nativeBatchHistoryTarget.value
  if (!target || nativeBatchBusy.value) return
  const result = nativeBatchResults.value.find((entry) => {
    const row = entry.target
    return canOpenNativeBatchHistory(entry) && row.deviceId === target.deviceId
      && row.addressId === target.addressId && row.acId === target.acId && row.role === target.role
      && row.address === target.address
  })
  if (!result?.task_id || !result.session_id || !result.raw_receipt_sha256) return
  return { taskId: result.task_id, sessionId: result.session_id, receipt: result.raw_receipt_sha256 }
})
const nativeBatchRawPreview = ref<{ text: string; bytes: number; truncated: boolean }>()
const nativeBatchRawLoading = ref(false)
const nativeBatchRawError = ref(false)
let nativeBatchRawRequest: AbortController | undefined
function clearNativeBatchRaw() {
  nativeBatchRawRequest?.abort()
  nativeBatchRawRequest = undefined
  nativeBatchRawPreview.value = undefined
  nativeBatchRawLoading.value = false
  nativeBatchRawError.value = false
}
watch([nativeBatchHistoryEvidence, nativeScopeKey, pageActive], clearNativeBatchRaw, { flush: 'sync' })
onBeforeUnmount(clearNativeBatchRaw)
async function readNativeBatchRaw() {
  const scope = nativeScope.value, selected = nativeBatchHistoryEvidence.value
  if (!scope || !selected || !pageActive.value || nativeBatchRawLoading.value) return
  clearNativeBatchRaw()
  const request = nativeBatchRawRequest = new AbortController()
  nativeBatchRawLoading.value = true
  try {
    const payload = await getV2PersistedTaskRawEvidence(scope, selected.taskId, selected.sessionId, selected.receipt, request.signal)
    if (nativeBatchRawRequest !== request || request.signal.aborted) return
    const preview = payload.subarray(0, 8192)
    nativeBatchRawPreview.value = {
      text: new TextDecoder().decode(preview), bytes: payload.byteLength, truncated: preview.length !== payload.length,
    }
  } catch {
    if (nativeBatchRawRequest === request && !request.signal.aborted) nativeBatchRawError.value = true
  } finally {
    if (nativeBatchRawRequest === request) {
      nativeBatchRawRequest = undefined
      nativeBatchRawLoading.value = false
    }
  }
}
type NativeRawSection = 'parent' | 'batch'
const nativeRawSaving = ref(false)
const nativeRawSaveNotice = ref<{ section: NativeRawSection; message: string; failed: boolean }>()
let nativeRawSaveRevision = 0
function clearNativeRawSaveNotice() {
  nativeRawSaveRevision += 1
  nativeRawSaveNotice.value = undefined
}
watch([nativeParentHistoryEvidence, nativeBatchHistoryEvidence, nativeScopeKey, pageActive], clearNativeRawSaveNotice, { flush: 'sync' })
onBeforeUnmount(clearNativeRawSaveNotice)
async function saveNativeRaw(section: NativeRawSection) {
  const scope = nativeScope.value
  const selected = section === 'parent' ? nativeParentHistoryEvidence.value : nativeBatchHistoryEvidence.value
  if (!scope || !selected || !pageActive.value || nativeRawSaving.value
    || !validIntegerId(selected.taskId) || !validIntegerId(selected.sessionId) || !/^[a-f0-9]{64}$/.test(selected.receipt)) return
  const revision = nativeRawSaveRevision
  nativeRawSaveNotice.value = undefined
  nativeRawSaving.value = true
  try {
    const result = await downloadBackendResource({
      apiPath: `/api/v2/integer/tasks/history/${selected.taskId}/raw`,
      query: {
        site_id: scope.siteId, requested_launch_id: scope.launchId,
        session_id: selected.sessionId, receipt_sha256: selected.receipt,
      },
      suggestedName: `netconsole-v2-task-${selected.taskId}.raw`,
      filters: [{ name: 'V2 Raw 文件', extensions: ['raw'] }],
    })
    if (revision !== nativeRawSaveRevision || result.status === 'cancelled') return
    const message = result.status === 'saved' ? '完整原始回显已保存。'
      : result.status === 'started' ? '浏览器已开始下载原始回显。' : '原始回显保存失败，可重试。'
    nativeRawSaveNotice.value = { section, message, failed: result.status === 'failed' }
  } catch {
    if (revision === nativeRawSaveRevision) nativeRawSaveNotice.value = { section, message: '原始回显保存失败，可重试。', failed: true }
  } finally {
    nativeRawSaving.value = false
  }
}
const nativeBatchNotice = ref('')
const nativeBatchCounts = computed(() => {
  const states = nativeBatchResults.value.map(result => result.state)
  return {
    total: states.length, observed: states.filter(state => state === 'observed').length,
    unconfirmed: states.filter(state => ['raw_only', 'readback_unconfirmed', 'unconfirmed'].includes(state)).length,
    failed: states.filter(state => state === 'failed').length,
    pending: states.filter(state => state === 'waiting' || state === 'running' || state === 'not_submitted').length,
  }
})
let nativeBatchRevision = 0
const nativeRuntimeOptical = computed(() => {
  nativeRuntimeRevision.value
  return Boolean(nativeScope.value && getRuntimeConfig().v2RuntimeCollectionOperations?.includes('fit-ap'))
})
type NativeOpticalReviewState = 'waiting' | 'reading' | 'observed' | 'partial' | 'absent' | 'end' | 'unavailable' | 'not_read'
const nativeOpticalReview = ref<{ target: NativeApSelectionTarget; state: NativeOpticalReviewState; rows: TracksideApOpticalFactExportRow[]; nextCursor: string | null; page: number }[]>([])
const nativeOpticalReviewBusy = ref(false)
const nativeOpticalReviewStopped = ref(false)
let nativeOpticalReviewController: AbortController | undefined
const nativeOpticalReviewFacts = computed(() => nativeOpticalReview.value.flatMap(result => result.rows))
const nativeOpticalReviewCounts = computed(() => ({
  targets: nativeOpticalReview.value.length,
  partial: nativeOpticalReview.value.filter(result => result.state === 'partial').length,
  absent: nativeOpticalReview.value.filter(result => result.state === 'absent').length,
  unavailable: nativeOpticalReview.value.filter(result => result.state === 'unavailable' || result.state === 'not_read').length,
}))
const nativeOpticalReviewLabels: Record<NativeOpticalReviewState, string> = {
  waiting: '待读取', reading: '正在读取', observed: '已读取当前事实', partial: '已读取本页（还有记录）',
  absent: '无当前已核实事实', end: '本页无记录，可返回首页刷新', unavailable: '当前事实不可读取或范围变化', not_read: '未读取',
}
function invalidateNativeOpticalReview(): void {
  nativeOpticalReviewController?.abort()
  nativeOpticalReviewController = undefined
  nativeOpticalReviewBusy.value = false
  nativeOpticalReviewStopped.value = false
  nativeOpticalReview.value = []
}
function stopNativeOpticalReview(): void {
  if (!nativeOpticalReviewController) return
  nativeOpticalReviewStopped.value = true
  nativeOpticalReviewController.abort()
}
async function recheckNativeOpticalTarget(scope: { siteId: string; launchId: string }, target: NativeApSelectionTarget, signal?: AbortSignal): Promise<string> {
  const detail = await getIntegerCatalogDevice(scope.siteId, target.deviceId, signal ? { signal } : {})
  const address = detail.addresses.items.find(item => String(item.address_id) === target.addressId)
  if (String(detail.site_id) !== scope.siteId || detail.launch_id !== scope.launchId
    || String(detail.device.device_id) !== target.deviceId || detail.device.kind !== 'fit_ap' || detail.device.retired
    || String(detail.controller_id) !== target.acId || address?.role !== target.role || address.address !== target.address) {
    throw new Error('当前 AP 管理地址或 AC 关联已变化')
  }
  return detail.device.name
}
async function queryNativeSelectedOptical(deviceId?: string, after?: string): Promise<void> {
  const scope = nativeScope.value
  const key = nativeScopeKey.value
  if (!scope || !nativeSelectionChecked.value || !nativeSelectionTargets.value.length
    || nativeOpticalReviewBusy.value || nativeSelectionBusy.value || nativeBatchBusy.value || nativeCollectionBusy.value) return
  const selected = deviceId === undefined ? undefined : nativeOpticalReview.value.find(entry => entry.target.deviceId === deviceId)
  if (deviceId !== undefined && (!selected || after !== undefined && selected.nextCursor !== after)) return
  const requestedPage = after === undefined ? 1 : selected!.page + 1
  if (!selected) invalidateNativeOpticalReview()
  else nativeOpticalReviewStopped.value = false
  const controller = nativeOpticalReviewController = new AbortController()
  const targets = selected ? [selected.target] : [...nativeSelectionTargets.value]
  const current = () => controller === nativeOpticalReviewController && key === nativeScopeKey.value && pageActive.value
  const isCurrent = () => current() && !controller.signal.aborted
  nativeOpticalReviewBusy.value = true
  if (!selected) nativeOpticalReview.value = targets.map(target => ({ target, state: 'waiting' as const, rows: [], nextCursor: null, page: 1 }))
  try {
    // Native Current pins the whole-site guard. Sequential exact addresses
    // avoid concurrent lease contention. Each explicit continuation replaces
    // that target's page, without joining possibly changing Current snapshots.
    for (const target of targets) {
      if (!isCurrent()) break
      const entry = nativeOpticalReview.value.find(item => item.target.deviceId === target.deviceId)!
      entry.rows = []
      entry.nextCursor = null
      entry.state = 'reading'
      try {
        const verifyTarget = () => recheckNativeOpticalTarget(scope, target, controller.signal)
        const name = await verifyTarget()
        if (!isCurrent()) break
        const page = await getFitApOpticalPage(
          { ...scope, fitApId: target.deviceId, addressId: target.addressId }, { after, signal: controller.signal },
        )
        if (!isCurrent()) break
        if (String(page.site_id) !== scope.siteId || page.launch_id !== scope.launchId
          || String(page.fit_ap_id) !== target.deviceId || String(page.address_id) !== target.addressId
          || !Array.isArray(page.items) || page.items.length > 40 || (page.next_cursor !== null && (
            !page.items.length || typeof page.next_cursor !== 'string' || !page.next_cursor || page.next_cursor.length > 80
            || page.next_cursor === after))) {
          throw new Error('光衰范围已变化')
        }
        const interfaces = new Set<string>()
        const rows = page.items.map(item => {
          if (tracksideApId(item.ac_id) !== target.acId || typeof item.interface !== 'string'
            || !item.interface.trim() || item.interface.length > 80 || interfaces.has(item.interface)
            || typeof item.observed_at_ns !== 'string'
            || (item.rx_dbm !== null && (typeof item.rx_dbm !== 'number' || !Number.isFinite(item.rx_dbm)))
            || (item.tx_dbm !== null && (typeof item.tx_dbm !== 'number' || !Number.isFinite(item.tx_dbm)))) {
            throw new Error('光衰事实无效')
          }
          interfaces.add(item.interface)
          tracksideApId(item.source_id)
          tracksideApId(item.generation_id)
          tracksideApId(item.observed_at_ns)
          return { name, address: target.address, role: target.role, interface: item.interface,
            observed_at_ns: item.observed_at_ns, rx_dbm: item.rx_dbm, tx_dbm: item.tx_dbm }
        })
        // Never label prior-address observations using an unverified address
        // after a concurrent Static edit or AC relation change.
        if (await verifyTarget() !== name) throw new Error('AP 名称已变化')
        if (!isCurrent()) break
        entry.rows = rows
        entry.nextCursor = page.next_cursor
        entry.page = requestedPage
        entry.state = !rows.length ? after === undefined ? 'absent' : 'end' : page.next_cursor === null ? 'observed' : 'partial'
      } catch {
        if (!isCurrent()) break
        entry.state = 'unavailable'
      }
    }
  } finally {
    if (current()) {
      for (const entry of nativeOpticalReview.value) {
        if (entry.state === 'reading' || entry.state === 'waiting') entry.state = 'not_read'
      }
      nativeOpticalReviewBusy.value = false
      nativeOpticalReviewController = undefined
    }
  }
}
async function copyNativeOpticalReview(): Promise<void> {
  if (!nativeScope.value || nativeOpticalReviewBusy.value || !nativeOpticalReviewFacts.value.length || !pageActive.value) return
  await copyText(tracksideApOpticalFactTsv(nativeOpticalReviewFacts.value))
}
let nativeSelectionController: AbortController | undefined
const nativeSelectedApIds = computed(() => new Set(nativeSelectedApRows.value.map(row => String(row.fit_ap_id))))
function invalidateNativeSelectionCheck(): void {
  invalidateNativeOpticalReview()
  nativeSelectionController?.abort()
  nativeSelectionController = undefined
  nativeSelectionBusy.value = false
  nativeSelectionChecked.value = false
  nativeSelectionTargets.value = []
  nativeSelectionFailures.value = []
  if (!nativeCollectionBusy.value && !nativeBatchBusy.value && !nativeBatchUnconfirmed.value) {
    nativeBatchResults.value = []
    nativeParentDependencyResults.value = []
    nativeBatchHistoryTarget.value = undefined
    nativeBatchNotice.value = ''
  }
}
function toggleNativeSelectedAp(row: NativeTracksideRow, checked: boolean): void {
  if (!nativeScope.value || nativeSelectionBusy.value || nativeBatchBusy.value || nativeOpticalReviewBusy.value) return
  const id = tracksideApId(row.fit_ap_id)
  const current = nativeVisibleRows.value.find(item => tracksideApId(item.fit_ap_id) === id)
  if (!current) return
  invalidateNativeSelectionCheck()
  if (!checked) nativeSelectedApRows.value = nativeSelectedApRows.value.filter(item => tracksideApId(item.fit_ap_id) !== id)
  else if (!nativeSelectedApIds.value.has(id) && nativeSelectedApRows.value.length < NATIVE_AP_SELECTION_LIMIT) {
    nativeSelectedApRows.value = [...nativeSelectedApRows.value, current]
  }
}
function selectNativeVisibleAp(): void {
  if (!nativeScope.value || nativeSelectionBusy.value || nativeBatchBusy.value || nativeOpticalReviewBusy.value || nativeLoading.value) return
  const missing = nativeVisibleRows.value.filter(row => !nativeSelectedApIds.value.has(String(row.fit_ap_id)))
  if (nativeSelectedApRows.value.length + missing.length > NATIVE_AP_SELECTION_LIMIT) {
    ElMessage.warning(`当前最多选择 ${NATIVE_AP_SELECTION_LIMIT} 个 AP，请先移除部分目标；未修改选择。`)
    return
  }
  invalidateNativeSelectionCheck()
  nativeSelectedApRows.value = [...nativeSelectedApRows.value, ...missing]
}
function clearNativeSelectedAp(): void {
  if (nativeCollectionBusy.value || nativeBatchBusy.value || nativeBatchUnconfirmed.value) return
  batchAttempt=undefined
  currentNativeBatchId.value=undefined
  batchPollController?.abort()
  nativeBatchRevision += 1
  nativeBatchStop.value = false
  nativeBatchResults.value = []
  nativeParentDependencyResults.value = []
  nativeBatchHistoryTarget.value = undefined
  nativeBatchNotice.value = ''
  invalidateNativeSelectionCheck()
  nativeSelectedApRows.value = []
}
function removeNativeSelectedAp(id: string): void {
  if (nativeBatchBusy.value || nativeOpticalReviewBusy.value) return
  invalidateNativeSelectionCheck()
  nativeSelectedApRows.value = nativeSelectedApRows.value.filter(item => String(item.fit_ap_id) !== id)
}
watch(nativeSelectionRole, invalidateNativeSelectionCheck, { flush: 'sync' })
async function checkNativeSelectedAp(): Promise<void> {
  const scope = nativeScope.value
  const key = nativeScopeKey.value
  if (!scope || nativeSelectionBusy.value || nativeBatchBusy.value || nativeOpticalReviewBusy.value || !nativeSelectedApRows.value.length || !pageActive.value) return
  invalidateNativeSelectionCheck()
  const controller = nativeSelectionController = new AbortController()
  const rows = [...nativeSelectedApRows.value]
  const role = nativeSelectionRole.value
  nativeSelectionBusy.value = true
  const targets: NativeApSelectionTarget[] = []
  const failures: NativeApSelectionFailure[] = []
  const current = () => controller === nativeSelectionController && !controller.signal.aborted && key === nativeScopeKey.value && pageActive.value
  try {
    // Deliberately bounded concurrency; one failed Catalog request cannot
    // convert a missing address or stale AC into permission to collect.
    for (let offset = 0; offset < rows.length; offset += 4) {
      const results = await Promise.all(rows.slice(offset, offset + 4).map(async row => {
        const name = row.ap_name
        const id = tracksideApId(row.fit_ap_id)
        try {
          const detail = await getIntegerCatalogDevice(scope.siteId, id, { signal: controller.signal })
          if (String(detail.site_id) !== scope.siteId || detail.launch_id !== scope.launchId || String(detail.device.device_id) !== id
            || detail.device.kind !== 'fit_ap' || detail.device.retired || row.ac_id === null
            || detail.controller_id === null || String(detail.controller_id) !== String(row.ac_id)) {
            return { failure: { name, reason: '当前设备或 AC 关联未能核实' } }
          }
          const addresses = detail.addresses.items.filter(address => address.role === role && Boolean(address.address))
          if (addresses.length !== 1 || detail.addresses.has_more) return { failure: { name, reason: '未能核实唯一所选管理地址' } }
          const address = addresses[0]
          return { target: { name: detail.device.name, deviceId: id, addressId: tracksideApId(address.address_id),
            acId: tracksideApId(detail.controller_id), role, address: address.address } }
        } catch { return { failure: { name, reason: '当前基础资料不可读取' } } }
      }))
      if (!current()) return
      for (const result of results) {
        if (result.target) targets.push(result.target)
        if (result.failure) failures.push(result.failure)
      }
    }
    if (!current()) return
    nativeSelectionTargets.value = targets
    nativeSelectionFailures.value = failures
    nativeSelectionChecked.value = true
  } finally {
    if (controller === nativeSelectionController) {
      nativeSelectionController = undefined
      nativeSelectionBusy.value = false
    }
  }
}
const nativeOpticalBatchAvailable = computed(() => {
  nativeRuntimeRevision.value
  return Boolean(nativeScope.value && getRuntimeConfig().v2OpticalBatch && getPlatformAdapter().startV2OpticalBatch)
})
const nativeOpticalParentAvailable = computed(() => {
  nativeRuntimeRevision.value
  return Boolean(nativeScope.value && getRuntimeConfig().v2OpticalBatch
    && (['fit-ap', 'ac-fit-ap-resources', 'switch-lldp', 'switch-port-inventory'] as const).every(operation =>
      getRuntimeConfig().v2RuntimeCollectionOperations?.includes(operation)))
})
const priorOpticalReadonly = ref(false)
const priorOpticalParent = ref<OpticalParentStatus>()
const priorOpticalReadPending = ref(false)
const priorOpticalReadFailed = ref(false)
const priorOpticalOffset = ref(0)
const priorOpticalPageSize = 30
const priorOpticalChildren = computed(() => priorOpticalParent.value?.items.slice(
  priorOpticalOffset.value, priorOpticalOffset.value + priorOpticalPageSize,
) ?? [])
const priorOpticalParentLabels: Partial<Record<OpticalParentStatus['status'], string>> = {
  idle: '当前局点没有待核对的轨旁光衰父任务。', drain_unconfirmed: '上次任务排空未确认',
  completed: '已完成', partial: '部分完成', failed: '失败', cancelled: '已停止',
}
const priorOpticalChildLabels: Record<OpticalParentItem['state'], string> = {
  queued: '待处理', preparing: '准备中', running: '执行中', observed: '事实已发布', raw_only: '仅保存原始证据',
  failed: '失败', cancelled: '已停止', drain_unconfirmed: '排空未确认',
}
const opticalChildKindLabels = {
  FIT_AP_OPTICAL: 'AP 光衰', AC_RESOURCES: 'AC 资源采集', SWITCH_PORT_INVENTORY: '交换机端口采集', SWITCH_LLDP: '交换机 LLDP 采集',
} as const
let priorOpticalRead: AbortController | undefined
async function refreshPriorOpticalParent(scope: NonNullable<typeof nativeScope.value>): Promise<void> {
  if (priorOpticalRead) return
  const request = priorOpticalRead = new AbortController()
  const { signal } = request
  const key = nativeScopeKey.value
  const current = () => priorOpticalRead === request && !signal.aborted && pageActive.value && key === nativeScopeKey.value
  priorOpticalReadPending.value = true
  priorOpticalReadFailed.value = false
  try {
    if (!priorOpticalReadonly.value) {
      const ready = await getIntegerRuntimeReady(signal)
      if (!current() || ready.model !== 'netconsole-v2-integer' || ready.schema_version !== 1
        || ready.profile !== 'persistent-readonly' || ready.status !== 'ready'
        || ready.launch_fallback_reason !== 'PRIOR_LAUNCH_CLOSE_PROOF_MISSING'
        || tracksideApId(ready.site_id) !== scope.siteId || ready.launch_id !== scope.launchId) return
      priorOpticalReadonly.value = true
    }
    const parentId = priorOpticalParent.value?.parent_task_id
    const result = parentId == null ? await getOpticalParentCurrent(scope, signal) : await getOpticalParentStatus(scope, parentId, signal)
    if (!current()) return
    if (!Object.hasOwn(priorOpticalParentLabels, result.status)) throw new Error('只读父任务状态无效')
    priorOpticalOffset.value = 0
    priorOpticalParent.value = result
  } catch {
    if (current()) priorOpticalReadFailed.value = true
  } finally {
    if (priorOpticalRead === request) {
      priorOpticalRead = undefined
      priorOpticalReadPending.value = false
    }
  }
}
const currentNativeBatchId = ref<string>()
let batchAttempt: { batchId?:string; targets:NativeApSelectionTarget[] } | undefined
let batchPollController: AbortController | undefined
const batchStatusLabels: Record<OpticalBatchStatus['items'][number]['state'], [NativeBatchState,string]> = {
  waiting:['waiting','等待预检'], ready:['waiting','基础资料及凭据已核对'], blocked:['failed','关系或本机凭据未能核实，整个批次不会开始'],
  queued:['waiting','已排队'], preparing:['running','正在准备原生采集'], running:['running','正在采集'],
  observed:['observed','实际事实及原始数据已经核证'], raw_only:['raw_only','原始数据已保存，事实未发布'],
  failed:['failed','采集失败'], cancelled:['not_submitted','已停止'], not_submitted:['not_submitted','未提交'],
  readback_unconfirmed:['readback_unconfirmed','原生任务读回未确认'], drain_unconfirmed:['unconfirmed','停止排空未确认'],
}
function applyOpticalBatchStatus(result: OpticalBatchStatus, known: NativeApSelectionTarget[] = []) {
  nativeParentDependencyResults.value = []
  currentNativeBatchId.value = result.batch_id || undefined
  nativeBatchResults.value = result.items.map(row => {
    const [state,status] = batchStatusLabels[row.state]
    const name = row.name ?? known.find(t => t.deviceId === row.device_id)?.name ?? row.address
    const displayStatus=row.reason==='target_scope_changed_before_admission' ? '目标资料已变化，未创建采集任务，请重新核对'
      : row.reason==='target_scope_changed_after_admission'
        ? (row.state==='cancelled' ? '目标资料已变化，已取消原任务，未执行采集' : `${status} · 目标资料已变化，请核对原任务`)
        : row.reason==='native_preparation_failed' ? '原生采集准备失败，原任务已结束，未执行采集'
          : row.reason==='admission_terminal_unconfirmed' ? '原生采集准备失败，原任务结束状态未确认'
            : row.state === 'observed' ? `${status} · ${row.fact_count} 条`
              : row.state === 'failed' && row.raw_receipt_sha256 ? `${status} · 原始数据已核证` : status
    return { target:{deviceId:row.device_id,addressId:row.address_id,acId:row.ac_id,role:row.role,address:row.address,name},
      state, status:displayStatus, reason:row.reason,
      fact_count: row.fact_count,
      task_id: row.task_id, session_id: row.session_id, raw_receipt_sha256: row.raw_receipt_sha256 }
  })
  nativeBatchBusy.value = ['preflight','running'].includes(result.status)
  nativeBatchUnconfirmed.value = result.status === 'drain_unconfirmed'
  nativeCollectionBusy.value = nativeBatchBusy.value || nativeBatchUnconfirmed.value
  nativeBatchNotice.value = result.status === 'preflight' ? '正在核对全部所选地址与本机凭据，尚未开始采集。'
    : result.status === 'running' ? '不同 AP 由正式有界 Scheduler 负责跨设备并发；已保存的事实不因停止而丢弃。'
    : result.status === 'completed' ? '本组全部完成，已核证事实与原始数据。'
    : result.status === 'cancelled' ? '已请求并结束批次；请核对各目标的实际记录。'
    : result.status === 'drain_unconfirmed' ? '停止排空未确认，请勿重新发起采集。'
    : result.status === 'idle' ? '' : '本组部分或全部未完成，请核对每项结果。'
}
async function pollNativeOpticalBatch(scope: NonNullable<typeof nativeScope.value>, key: string, revision:number, expected?:string, known:NativeApSelectionTarget[] = []) {
  batchPollController?.abort()
  const controller = batchPollController = new AbortController()
  const current = () => batchPollController === controller && !controller.signal.aborted && revision === nativeBatchRevision
    && key === nativeScopeKey.value && pageActive.value
  try {
    while (current()) {
      const result = await getOpticalBatch(scope,controller.signal,expected)
      if (!current()) return
      if (expected !== undefined && result.batch_id !== expected) throw new Error('批次标识与本次提交不同')
      if (known.length && (result.items.length !== known.length || result.items.some((row,index) =>
        row.device_id !== known[index].deviceId || row.address_id !== known[index].addressId || row.ac_id !== known[index].acId
        || row.address !== known[index].address || row.role !== known[index].role))) throw new Error('批量结果与已选择范围不同')
      // Reopened page may discover the current group once; subsequent polls
      // and manual refreshes stay pinned to that same authenticated group.
      if (expected === undefined && result.batch_id) {
        expected=result.batch_id
        known=result.items.map(row=>({deviceId:row.device_id,addressId:row.address_id,acId:row.ac_id,
          role:row.role,address:row.address,name:row.name??row.address}))
        batchAttempt={batchId:expected,targets:known}
      }
      applyOpticalBatchStatus(result,known)
      if (!nativeBatchBusy.value) {
        if (result.status !== 'idle') await refreshNativeBusinessAfterCollection(result)
        return
      }
      await new Promise(resolve => setTimeout(resolve,500))
    }
  } catch {
    if (current()) {
      nativeBatchNotice.value = '批量状态未能核实；请刷新状态或停止，不要重复启动。'
      nativeBatchBusy.value = true // uncertain is not idle
      nativeCollectionBusy.value = true
    }
  } finally { if (batchPollController === controller) batchPollController = undefined }
}
function applyOpticalParentStatus(result: OpticalParentStatus) {
  currentNativeParentId.value = result.parent_task_id ?? undefined
  const known = nativeGroupPreview.value?.items ?? []
  nativeBatchResults.value = result.items.filter(item => item.kind === 'FIT_AP_OPTICAL').map(item => {
    const state: NativeBatchState = item.state === 'observed' ? 'observed' : item.state === 'raw_only' ? 'raw_only'
      : item.state === 'failed' ? 'failed' : item.state === 'drain_unconfirmed' ? 'unconfirmed'
        : item.state === 'cancelled' ? 'not_submitted' : ['queued', 'preparing', 'running'].includes(item.state) ? 'running' : 'not_submitted'
    const target: NativeApSelectionTarget = {
      deviceId: tracksideApId(item.fit_ap_id!), addressId: tracksideApId(item.address_id), acId: tracksideApId(item.ac_id!), role: item.role, address: item.address,
      name: known.find(row => String(row.device_id) === tracksideApId(item.fit_ap_id!))?.name ?? item.address,
    }
    const status = item.reason_code ? `${item.state} · ${item.reason_code}`
      : item.state === 'observed' ? `实际事实及原始数据已经核证 · ${item.fact_count} 条`
        : item.state === 'raw_only' ? '原始数据已保存，事实未发布' : item.state === 'drain_unconfirmed' ? '停止排空未确认'
          : item.state === 'cancelled' ? '已停止' : item.state === 'failed' ? '采集失败'
            : item.state === 'queued' ? '已排队' : item.state === 'preparing' ? '正在准备原生采集' : '正在采集'
    return { target, state, status, reason: item.reason_code, fact_count: item.fact_count,
      task_id: item.task_id === null ? null : tracksideApId(item.task_id),
      session_id: item.session_id === null ? null : tracksideApId(item.session_id), raw_receipt_sha256: item.raw_receipt_sha256 }
  })
  const childItems = result.items.filter((item): item is OpticalParentItem & { kind: NativeParentDependencyResult['kind'] } => item.kind !== 'FIT_AP_OPTICAL')
  nativeParentDependencyResults.value = childItems.map(item => {
    const state: NativeBatchState = item.state === 'observed' ? 'observed' : item.state === 'raw_only' ? 'raw_only'
      : item.state === 'failed' ? 'failed' : item.state === 'drain_unconfirmed' ? 'unconfirmed'
        : item.state === 'cancelled' ? 'not_submitted' : ['queued', 'preparing', 'running'].includes(item.state) ? 'running' : 'not_submitted'
    const status = item.reason_code ? item.state + ' · ' + item.reason_code
      : item.state === 'observed' ? '实际事实及原始数据已经核证 · ' + item.fact_count + ' 条'
        : item.state === 'raw_only' ? '原始数据已保存，事实未发布' : item.state === 'drain_unconfirmed' ? '停止排空未确认'
          : item.state === 'cancelled' ? '已停止' : item.state === 'failed' ? '采集失败'
            : item.state === 'queued' ? '已排队' : item.state === 'preparing' ? '正在准备原生采集' : '正在采集'
    return {
      key: item.kind + ':' + tracksideApId(item.scope_target_id) + ':' + tracksideApId(item.address_id),
      kind: item.kind, label: opticalChildKindLabels[item.kind], targetId: tracksideApId(item.target_id),
      addressId: tracksideApId(item.address_id), address: item.address, role: item.role, state, status,
      taskId: item.task_id === null ? null : tracksideApId(item.task_id),
      sessionId: item.session_id === null ? null : tracksideApId(item.session_id),
      factCount: item.fact_count, rawReceipt: item.raw_receipt_sha256,
    }
  })
  nativeBatchBusy.value = ['preparing', 'running', 'cancel_requested'].includes(result.status)
  nativeBatchUnconfirmed.value = result.status === 'drain_unconfirmed'
  nativeCollectionBusy.value = nativeBatchBusy.value || nativeBatchUnconfirmed.value
  nativeBatchNotice.value = result.status === 'idle' ? '' : result.status === 'preparing' ? '正在核对服务端冻结范围与本机凭据，尚未开始采集。'
    : result.status === 'running' ? 'Scheduler 正在执行冻结的 AP 光衰及其依赖任务；逐项证据以服务端任务记录为准。'
      : result.status === 'cancel_requested' ? '已请求停止，正在等待子任务排空。'
        : result.status === 'drain_unconfirmed' ? '停止排空未确认，请勿重新发起采集。'
          : result.status === 'completed' ? '父任务已完成；AP 光衰子项和依赖项分别显示。'
            : result.status === 'cancelled' ? '父任务已停止；已保存事实和原始数据仍可核对。'
              : result.status === 'partial' || result.status === 'failed' ? '父任务未全部完成，请逐项核对 AP 光衰结果与依赖项摘要。' : ''
}
async function pollNativeOpticalParent(scope: NonNullable<typeof nativeScope.value>, key: string, revision: number, expected?: number | string, initial?: OpticalParentStatus) {
  parentPollController?.abort()
  const controller = parentPollController = new AbortController()
  const current = () => parentPollController === controller && !controller.signal.aborted && revision === nativeBatchRevision
    && key === nativeScopeKey.value && pageActive.value
  try {
    let result = initial
    while (current()) {
      if (!result) result = expected ? await getOpticalParentStatus(scope, expected, controller.signal) : await getOpticalParentCurrent(scope, controller.signal)
      if (!current()) return
      if (expected && result.parent_task_id !== expected) throw new Error('父任务标识与本次提交不同')
      applyOpticalParentStatus(result)
      if (result.status === 'idle' || !nativeBatchBusy.value) {
        if (result.status !== 'idle') await refreshNativeBusinessAfterCollection()
        return
      }
      expected = result.parent_task_id ?? undefined
      if (!expected) throw new Error('活动父任务缺少整数身份')
      result = undefined
      await new Promise(resolve => setTimeout(resolve, 500))
    }
  } catch {
    if (current()) {
      nativeBatchNotice.value = '父任务状态未能核实；请刷新状态或停止，不要重复启动。'
      nativeBatchBusy.value = true
      nativeCollectionBusy.value = true
    }
  } finally { if (parentPollController === controller) parentPollController = undefined }
}
async function runNativeOpticalBatch(targets: NativeApSelectionTarget[]) {
  const scope = nativeScope.value
  if (!scope || !nativeOpticalBatchAvailable.value || nativeBatchBusy.value || nativeCollectionBusy.value
    || nativeOpticalReviewBusy.value || !targets.length || targets.length > 1000) return
  const key=nativeScopeKey.value,revision=++nativeBatchRevision
  parentPollController?.abort()
  nativeBatchSource = 'ipc'
  invalidateNativeOpticalReview()
  // A completed batch may still have an id in the view. Clear it before a
  // new admission so an unconfirmed start cannot expose the previous batch
  // as the stop/recovery target.
  currentNativeBatchId.value = undefined
  batchAttempt={targets:[...targets]}
  nativeBatchBusy.value = nativeCollectionBusy.value = true
  nativeBatchStop.value = false
  nativeBatchHistoryTarget.value = undefined
  nativeBatchResults.value = targets.map(target => ({target,state:'waiting',status:'等待批量确认',fact_count:null,task_id:null,session_id:null,raw_receipt_sha256:null}))
  nativeParentDependencyResults.value = []
  nativeBatchNotice.value = '请确认所选管理地址及使用本机保存凭据，不再逐台输入。'
  try {
    const result = await startOpticalBatch(targets.map(t => ({device_id:t.deviceId,address_id:t.addressId,ac_id:t.acId,role:t.role,address:t.address})))
    if (revision !== nativeBatchRevision || key !== nativeScopeKey.value || !pageActive.value) return
    if (result.status === 'accepted' || (result.status === 'unconfirmed' && result.batchId)) {
      batchAttempt={batchId:result.batchId,targets:[...targets]}
      // Only the authenticated matching status may expose the stop target
      // for an uncertain private acknowledgement.
      if (result.status === 'accepted') currentNativeBatchId.value = result.batchId
      else nativeBatchNotice.value = '启动结果未确认，正在核对本次提交的准确批次。'
      await pollNativeOpticalBatch(scope,key,revision,result.batchId,targets)
    } else if (result.status === 'unconfirmed') {
      nativeBatchNotice.value = '本次启动标识未能核实，请关闭并重新打开本局点确认；不会认领此前批次。'
    } else {
      batchAttempt=undefined
      nativeBatchNotice.value = result.status === 'cancelled' ? '已取消，没有开始采集。' : '批次未获准，未开始采集。'
      nativeBatchResults.value = nativeBatchResults.value.map(row => ({...row,state:'not_submitted',status:'未提交'}))
      nativeBatchBusy.value = nativeCollectionBusy.value = false
    }
  } catch { if (key === nativeScopeKey.value && revision === nativeBatchRevision) nativeBatchNotice.value = '启动结果未确认，请刷新当前批次状态。' }
}
async function runNativeSelectedAp() {
  if (!nativeSelectionChecked.value || nativeSelectionFailures.value.length) return
  const targets = [...nativeSelectionTargets.value]
  nativeSelectionChecked.value = false
  await runNativeOpticalBatch(targets)
}
async function runNativeWholeGroup() {
  const preview = nativeGroupPreview.value
  const scope = nativeScope.value
  if (!scope || !nativeOpticalParentAvailable.value || !preview || preview.ready_count !== preview.target_count
    || !preview.items.length || preview.items.length > 1000 || nativeBatchBusy.value || nativeCollectionBusy.value) return
  const key = nativeScopeKey.value, revision = ++nativeBatchRevision
  const selector: OpticalParentSelector = {
    organization_id: tracksideApId(preview.organization_id),
    include_descendants: preview.include_descendants,
    ap_name: nativeApplied.value.apName?.trim() || null, role: preview.role,
    preview_fingerprint: preview.preview_fingerprint,
  }
  parentPollController?.abort()
  batchPollController?.abort()
  nativeBatchSource = 'parent'
  currentNativeParentId.value = undefined
  currentNativeBatchId.value = undefined
  nativeBatchBusy.value = nativeCollectionBusy.value = true
  nativeBatchUnconfirmed.value = false
  nativeBatchStop.value = false
  nativeBatchHistoryTarget.value = undefined
  nativeParentHistoryTarget.value = undefined
  nativeBatchResults.value = []
  nativeParentDependencyResults.value = []
  nativeBatchNotice.value = '已提交正式组织范围父任务，目标由 V2 Static enrollment 冻结；页面不发送设备清单。'
  invalidateNativeOpticalReview()
  try {
    const result = await startOpticalParent(scope, selector, newOpticalParentIdempotencyKey())
    if (revision !== nativeBatchRevision || key !== nativeScopeKey.value || !pageActive.value) return
    currentNativeParentId.value = result.parent_task_id ?? undefined
    await pollNativeOpticalParent(scope, key, revision, result.parent_task_id ?? undefined, result)
  } catch (error) {
    if (key === nativeScopeKey.value && revision === nativeBatchRevision) {
      if (error instanceof ApiRequestError && ['OPTICAL_AP_SCOPE_CHANGED', 'STATIC_SCOPE_DRIFT'].includes(error.code)) {
        clearNativeGroupPreview()
        nativeBatchNotice.value = 'AP 目标或管理地址已变化或不可用，请重新预览采集范围。'
        nativeBatchBusy.value = nativeCollectionBusy.value = false
        return
      }
      if (error instanceof ApiRequestError && error.code === 'SWITCH_OPTICAL_SCOPE_INCOMPLETE') {
        const switches = Array.isArray(error.details.switches) ? error.details.switches : []
        nativeBatchNotice.value = '整站范围内有 ' + (switches.length || '部分') + ' 台交换机缺少唯一的所选管理地址，未创建采集任务。请核对 Static 中的交换机地址后重新预览。'
        nativeBatchBusy.value = nativeCollectionBusy.value = false
        return
      }
      if (error instanceof ApiRequestError && error.code === 'AC_OPTICAL_ADDRESS_AMBIGUOUS') {
        clearNativeGroupPreview()
        nativeBatchNotice.value = error.message
        nativeBatchBusy.value = nativeCollectionBusy.value = false
        return
      }
      if (error instanceof ApiRequestError && error.status === 409 && error.code === 'TRACKSIDE_TARGET_DRAIN_UNCONFIRMED') {
        nativeBatchNotice.value = error.message
        nativeBatchBusy.value = nativeCollectionBusy.value = false
        return
      }
      nativeBatchNotice.value = '启动结果未确认；请刷新父任务状态，不要再次提交。'
      nativeBatchBusy.value = nativeCollectionBusy.value = true
    }
  }
}
function refreshNativeOpticalBatch() {
  const scope = nativeScope.value
  if (!scope || !pageActive.value) return
  if (!nativeOpticalBatchAvailable.value && !nativeOpticalParentAvailable.value) {
    void refreshPriorOpticalParent(scope)
    return
  }
  if (nativeBatchSource === 'parent' || currentNativeParentId.value) {
    void pollNativeOpticalParent(scope, nativeScopeKey.value, ++nativeBatchRevision, currentNativeParentId.value)
    return
  }
  if (batchAttempt && !batchAttempt.batchId) {
    nativeBatchNotice.value = '本次启动标识未能核实，无法认领任何批次；请关闭并重新打开本局点确认。'
    return
  }
  const key = nativeScopeKey.value, revision = ++nativeBatchRevision
  if (nativeOpticalParentAvailable.value) {
    getOpticalParentCurrent(scope).then(result => {
      if (revision !== nativeBatchRevision || key !== nativeScopeKey.value || !pageActive.value) return
      if (result.status !== 'idle') {
        nativeBatchSource = 'parent'
        void pollNativeOpticalParent(scope, key, revision, result.parent_task_id ?? undefined, result)
        return
      }
      nativeBatchSource = 'ipc'
      const expected = batchAttempt?.batchId ?? currentNativeBatchId.value
      const known = batchAttempt?.targets ?? (expected ? nativeBatchResults.value.map(row => row.target) : [])
      void pollNativeOpticalBatch(scope, key, revision, expected, known)
    }).catch(reason => {
      if (revision !== nativeBatchRevision || key !== nativeScopeKey.value || !pageActive.value) return
      if (reason instanceof ApiRequestError && reason.status === 404 && nativeOpticalBatchAvailable.value) {
        nativeBatchSource = 'ipc'
        const expected = batchAttempt?.batchId ?? currentNativeBatchId.value
        const known = batchAttempt?.targets ?? (expected ? nativeBatchResults.value.map(row => row.target) : [])
        void pollNativeOpticalBatch(scope, key, revision, expected, known)
      } else {
        nativeBatchNotice.value = '当前任务状态未能核实；请检查连接后刷新，不要重复启动。'
        nativeBatchBusy.value = nativeCollectionBusy.value = true
      }
    })
    return
  }
  nativeBatchSource = 'ipc'
  const expected=batchAttempt?.batchId ?? currentNativeBatchId.value
  const known=batchAttempt?.targets ?? (expected ? nativeBatchResults.value.map(row=>row.target) : [])
  void pollNativeOpticalBatch(scope,key,revision,expected,known)
}
async function stopNativeSelectedAp() {
  const scope = nativeScope.value
  if (!scope || (!nativeBatchBusy.value && !nativeBatchUnconfirmed.value) || (!currentNativeBatchId.value && !currentNativeParentId.value)) return
  if (nativeBatchSource === 'parent' && currentNativeParentId.value) {
    const parentId = currentNativeParentId.value, key = nativeScopeKey.value
    nativeBatchStop.value = true
    nativeBatchNotice.value = '已向固定父任务请求停止，等待所有子任务排空与证据回读。'
    try {
      const result = await stopOpticalParent(scope, parentId)
      if (nativeScopeKey.value !== key || currentNativeParentId.value !== parentId) return
      applyOpticalParentStatus(result)
      if (nativeBatchBusy.value) refreshNativeOpticalBatch()
    } catch {
      if (nativeScopeKey.value === key && currentNativeParentId.value === parentId) nativeBatchNotice.value = '停止未确认，请刷新固定父任务状态。'
    } finally { if (nativeScopeKey.value === key) nativeBatchStop.value = false }
    return
  }
  const batchId = currentNativeBatchId.value, key=nativeScopeKey.value
  if (!batchId) return
  const wasUnconfirmed=nativeBatchUnconfirmed.value
  nativeBatchStop.value = true
  nativeBatchNotice.value = '已请求停止，等待当前原生任务排空与持久证据确认。'
  try {
    const status=await stopOpticalBatch(scope,batchId)
    if (wasUnconfirmed && nativeScopeKey.value===key && currentNativeBatchId.value===batchId) {
      const known=batchAttempt?.targets ?? nativeBatchResults.value.map(row=>row.target)
      if(status.batch_id!==batchId || status.items.length!==known.length || status.items.some((row,index)=>
        row.device_id!==known[index].deviceId || row.address_id!==known[index].addressId || row.ac_id!==known[index].acId
        || row.address!==known[index].address || row.role!==known[index].role)) throw new Error('停止范围与原批次不同')
      applyOpticalBatchStatus(status,known)
      if(nativeBatchBusy.value) refreshNativeOpticalBatch()
    }
  }
  catch { if (nativeScopeKey.value===key && currentNativeBatchId.value===batchId) nativeBatchNotice.value = '停止未确认，请刷新批次状态。' }
  finally { if(nativeScopeKey.value===key) nativeBatchStop.value = false }
}
function canOpenNativeBatchHistory(result: NativeBatchResult):boolean {
  if(result.reason==='admission_terminal_unconfirmed') return false
  return ['observed','raw_only','readback_unconfirmed','unconfirmed'].includes(result.state)
    || (result.state==='failed' && Boolean(result.task_id && result.session_id && result.raw_receipt_sha256))
}
function openNativeBatchHistory(target: NativeApSelectionTarget): void {
  if (nativeBatchBusy.value || !nativeScope.value || !nativeBatchResults.value.some(result =>
    result.target.deviceId === target.deviceId && result.target.addressId === target.addressId
    && canOpenNativeBatchHistory(result))) return
  nativeBatchHistoryTarget.value = target
}
const nativeLoading = ref(false)
const nativeError = ref('')
const nativeDraft = reactive({ apName: '', station: '', includeDescendants: false })
const nativeApplied = ref<TracksideApFilters>({ apName: '', station: '' })
const nativeQueryDraft = ref('')
const nativeAppliedQuery = ref('')
const nativeWorkbookBusy=ref(false)
const nativeWorkbookAvailable=computed(()=>!!nativeScope.value&&getRuntimeConfig().v2LocalSshConfiguration===true)
const nativeWorkbookFiltered = computed(() => nativeOpticalAnomalyOnly.value
  ? Boolean(nativePage.value?.optical_settings_version)
  : Boolean(nativePlanningFilter.value || nativeAppliedQuery.value || nativeApplied.value.apName || nativeApplied.value.station
      || nativeApplied.value.stationId !== undefined || nativeApplied.value.organizationId !== undefined))
async function exportNativeCurrentWorkbook(mode:'visible'|'selected'|'filtered'){
  const scope=nativeScope.value,key=nativeScopeKey.value
  const page = nativePage.value
  if(!scope||!page||!nativeWorkbookAvailable.value||nativeWorkbookBusy.value||nativeLoading.value)return
  try{
    const query=tracksideApWorkbookQuery(scope,mode==='filtered'?{filters:{...nativeApplied.value},query:nativeAppliedQuery.value, opticalState:nativeOpticalFilter.value||undefined,
      associationState:nativeAssociationFilter.value||undefined,planningState:nativePlanningFilter.value||undefined,
      opticalAnomalyOnly:nativeOpticalAnomalyOnly.value}:
      {ids:(mode==='visible'?nativeVisibleRows.value:nativeSelectedApRows.value).map(row=>row.fit_ap_id)}, page.optical_settings_version)
    nativeWorkbookBusy.value=true
    const result=await downloadBackendResource({apiPath:'/api/v2/integer/catalog/trackside-ap/export',query,
      suggestedName:'NetConsole-V2-轨旁AP-'+exportTimestamp()+'.xlsx',filters:[{name:'Excel 工作簿',extensions:['xlsx']}]})
    if(key!==nativeScopeKey.value)return
    if(result.status==='saved')ElMessage.success('已保存所选范围的当前轨旁 AP 事实；未核验字段保持未知。')
    else if(result.status==='started')ElMessage.info('已请求下载轨旁 AP 工作簿。')
    else if(result.status==='failed')ElMessage.error('未确认工作簿保存。请刷新轨旁 AP 页面后重试。若正在采集，请等待任务结束。')
  }catch{if(key===nativeScopeKey.value)ElMessage.error('未能导出明确范围；请核对选择与当前采集状态。')}
  finally{nativeWorkbookBusy.value=false}
}

const nativeGroupRole = ref<TracksideApSelectionRole>('PRIMARY')
const nativeGroupPreview = ref<TracksideApSelection>()
const nativeGroupBusy = ref(false)
const nativeGroupError = ref('')
const nativeGroupPage = ref(1)
const nativeExactGroup = computed(() => nativeApplied.value.organizationId !== undefined || nativeApplied.value.stationId !== undefined)
const nativeGroupPanel = ref<HTMLElement>()
const nativeWholeGroupCanPreview = computed(() => Boolean(nativeScope.value && nativeOpticalParentAvailable.value
  && nativeExactGroup.value && pageActive.value && !nativeLoading.value && !nativeGroupBusy.value
  && !nativeBatchBusy.value && !nativeCollectionBusy.value && !nativeOpticalReviewBusy.value))
const nativeGroupPageRows = computed(() => nativeGroupPreview.value?.items.slice((nativeGroupPage.value - 1) * 40, nativeGroupPage.value * 40) || [])
const nativeGroupStateNames = { ready: '基础资料齐备', missing_ac: 'AC 关系未登记', missing_address: '未登记所选管理地址', ambiguous_address: '所选地址不唯一' }
let nativeGroupRequest: AbortController | undefined
function clearNativeGroupPreview() {
  nativeGroupRequest?.abort()
  nativeGroupRequest = undefined
  nativeGroupPreview.value = undefined
  nativeGroupBusy.value = false
  nativeGroupError.value = ''
  nativeGroupPage.value = 1
}
watch([nativeScopeKey, nativeApplied, nativeGroupRole, pageActive], clearNativeGroupPreview, { flush: 'sync' })
async function previewNativeGroup() {
  const scope = nativeScope.value
  if (!scope || !nativeExactGroup.value || nativeGroupBusy.value || !pageActive.value || nativeLoading.value) return
  clearNativeGroupPreview()
  const key = nativeScopeKey.value
  const request = nativeGroupRequest = new AbortController()
  nativeGroupBusy.value = true
  try {
    const result = await getTracksideApSelection(scope, { ...nativeApplied.value, role: nativeGroupRole.value, signal: request.signal })
    if (!request.signal.aborted && nativeGroupRequest === request && key === nativeScopeKey.value && pageActive.value) nativeGroupPreview.value = result
  } catch {
    if (!request.signal.aborted && nativeGroupRequest === request && key === nativeScopeKey.value) nativeGroupError.value = '整站范围暂不可核实；超过 5000 台时请缩小已登记组织范围。'
  } finally { if (nativeGroupRequest === request) { nativeGroupRequest = undefined; nativeGroupBusy.value = false } }
}
// The mature toolbar is an entry into the existing exact organization
// preflight. It never starts collection before the separate confirmation.
async function openNativeWholeGroupPreview() {
  if (!nativeWholeGroupCanPreview.value) return
  nativeGroupPanel.value?.scrollIntoView?.({ block: 'nearest' })
  nativeGroupPanel.value?.focus({ preventScroll: true })
  await previewNativeGroup()
}
const nativeCursors = ref<(number | string | undefined)[]>([undefined])
const nativeSummary = ref<TracksideApInventorySummary>()
const nativeSummaryError = ref(false)
let nativeSummaryController: AbortController | undefined
const nativeStationOptions = ref<{ value: string; label: string; id: string; kind: string }[]>([])
const nativeChosenOrganization = computed(() => nativeStationOptions.value.find(option => option.value === nativeDraft.station))
const nativeOrganizationNavigationError = ref('')
const nativeStationsIncomplete = ref(false)
let nativeRowsController: AbortController | undefined
let nativeStationsController: AbortController | undefined
let removeNativeRuntimeListener: (() => void) | undefined
let nativeRevision = 0
const nativeColumns: NcTableColumn<NativeTracksideRow>[] = TRACKSIDE_AP_COLUMNS.map(([key, label]) => {
  const mature = businessColumns.find((column) => column.key === key)
  return {
    key, label: mature?.label || label, valueType: mature?.valueType,
    fixed: mature?.fixed, stretch: mature?.stretch,
    displayValue: (row) => {
      if (key === 'updated_at' && row.updated_at !== null) {
        const stamp = new Date(Number(BigInt(row.updated_at) / 1000000n))
        return Number.isNaN(stamp.getTime()) ? '未知' : stamp.toLocaleString()
      }
      return tracksideApDisplayValue(row, key)
    },
  }
})
const nativeRowKey = (row: NativeTracksideRow) => String(row.fit_ap_id)
const nativeDetailVisible = ref(false)
const nativeDetailRow = ref<NativeTracksideRow>()
let nativeDetailGeneration = 0
const nativeLldpHistoryTarget = ref<{ deviceId: IntegerWireId; addressId: IntegerWireId; name: string }>()
watch(nativeDetailRow, row => {
  if (!row) nativeLldpHistoryTarget.value = undefined
  else if (row.association_state === 'reported_ip_match' && row.switch_device_id != null && row.switch_address_id != null) {
    nativeLldpHistoryTarget.value = { deviceId: row.switch_device_id,
      addressId: row.switch_address_id, name: row.device_name || '' }
  }
}, { flush: 'sync' })
const nativeDetail = ref<IntegerCatalogDeviceDetail>()
const nativeDetailLoading = ref(false)
const nativeDetailError = ref('')
const nativePlacement = ref<TracksideApPlacement>()
const nativePlacementLoading = ref(false)
const nativePlacementError = ref('')
let nativePlacementController: AbortController | undefined
const nativeOrganizationKindLabels: Record<string, string> = { line: '线路', station: '车站', depot: '车辆段', parking_yard: '停车场', other: '其他组织' }
const nativeOrganizationLabel = (org: TracksideApOrganization): string => `${org.name} · ${nativeOrganizationKindLabels[org.kind] || '组织'}`
const nativePlacementRelationLabel = {
  unassigned: 'AP 未登记直属组织；不推断归属',
  endpoint: '直属组织是该区间已登记端点',
  not_endpoint: '直属组织不是该区间端点；不推断异常',
}
function invalidateNativePlacement(): void {
  nativePlacementController?.abort()
  nativePlacementController = undefined
  nativePlacement.value = undefined
  nativePlacementLoading.value = false
  nativePlacementError.value = ''
}
async function loadNativePlacement(after?: number | string): Promise<void> {
  const scope = nativeScope.value
  const row = nativeDetailRow.value
  const detail = nativeDetail.value
  const key = nativeScopeKey.value
  invalidateNativePlacement()
  if (!scope || !row || !detail || !nativeDetailVisible.value) return
  const controller = nativePlacementController = new AbortController()
  nativePlacementLoading.value = true
  try {
    const result = await getTracksideApPlacement(scope, row.fit_ap_id, { after, signal: controller.signal })
    if (controller.signal.aborted || nativePlacementController !== controller || key !== nativeScopeKey.value) return
    if (String(result.site_id) !== scope.siteId || result.launch_id !== scope.launchId
      || String(result.fit_ap_id) !== String(row.fit_ap_id) || result.ap_name !== detail.device.name
      || String(result.organization?.org_id ?? null) !== String(detail.device.org_id)) throw new Error('AP 组织资料已变化')
    nativePlacement.value = result
  } catch {
    if (!controller.signal.aborted && nativePlacementController === controller && key === nativeScopeKey.value) {
      nativePlacementError.value = 'AP 规划和组织归属不可核实，未显示推断结果。'
    }
  } finally {
    if (nativePlacementController === controller) {
      nativePlacementController = undefined
      nativePlacementLoading.value = false
    }
  }
}

const nativeAcDetail = ref<IntegerCatalogDeviceDetail>()
const nativeAcLoading = ref(false)
const nativeAcError = ref('')
let nativeAcController: AbortController | undefined
const nativeOpticalAddress = ref('')
const nativeOpticalHistoryTarget = ref<{ addressId: string; address: string; primary: boolean; role: 'PRIMARY' | 'BACKUP' }>()
const nativeOpticalPage = ref<FitApOpticalPage>()
const nativeOpticalLoading = ref(false)
const nativeOpticalError = ref('')
const nativeLldpPage = ref<SwitchLldpPage>()
const nativeLldpLoading = ref(false)
const nativeLldpError = ref('')
const nativeCollectionBusy = ref(false)
const nativeCollectionError = ref('')
const nativeCollectionStatus = ref('')
const nativeFitApOpticalUnconfirmedKeys = ref<ReadonlySet<string>>(new Set())
type NativeSwitchOperation = 'switch-lldp' | 'switch-port-inventory'
type NativeSwitchCollectionRequest = { operation: NativeSwitchOperation; deviceId: string; addressId: string }
const nativeSwitchCollections = reactive(new Map<string, NativeSwitchCollectionRequest & {
  status: 'pending' | 'unconfirmed' | 'recovering'
}>())
function nativeSwitchCollectionKey(scope: NonNullable<typeof nativeScope.value>, deviceId: string): string {
  return [scope.siteId, scope.launchId, deviceId].join(':')
}
const nativeDetailSwitchCollection = computed(() => {
  const scope = nativeScope.value
  const deviceId = nativeDetailRow.value?.switch_device_id
  return scope && deviceId != null ? nativeSwitchCollections.get(nativeSwitchCollectionKey(scope, String(deviceId))) : undefined
})
const nativeDetailSwitchRecovery = computed(() => {
  nativeRuntimeRevision.value
  const collection = nativeDetailSwitchCollection.value
  if (!collection || collection.status === 'pending' || collection.addressId !== String(nativeDetailRow.value?.switch_address_id)) return
  return getRuntimeConfig().v2RuntimeCollectionOperations?.includes(collection.operation) && getPlatformAdapter().recoverV2NativeCollection
    ? collection : undefined
})
const nativeFitApOpticalUnconfirmed = computed(() => {
  const scope = nativeScope.value
  const row = nativeDetailRow.value
  const addressId = nativeOpticalAddress.value
  return !!scope && !!row && !!addressId
    && nativeFitApOpticalUnconfirmedKeys.value.has([scope.siteId, scope.launchId, row.fit_ap_id, addressId].join(':'))
})
const nativeOpticalHistoryRevision = ref(0)
function nativeFitApOpticalKey(siteId: string, launchId: string, deviceId: string, addressId: string): string {
  return [siteId, launchId, deviceId, addressId].join(':')
}
function markNativeFitApOpticalUnconfirmed(key: string): void {
  nativeFitApOpticalUnconfirmedKeys.value = new Set([...nativeFitApOpticalUnconfirmedKeys.value, key])
}
function clearNativeFitApOpticalUnconfirmed(key: string): void {
  const next = new Set(nativeFitApOpticalUnconfirmedKeys.value)
  next.delete(key)
  nativeFitApOpticalUnconfirmedKeys.value = next
}
async function requestNativeDetailSwitchCollection(scope: NonNullable<typeof nativeScope.value>, request: NativeSwitchCollectionRequest) {
  if (getRuntimeConfig().v2RuntimeCollectionOperations?.includes(request.operation) !== true) {
    return requestV2NativeCollection(request)
  }
  // Main fences the entire device. Keep the original address and operation for its proof request.
  const key = nativeSwitchCollectionKey(scope, request.deviceId)
  nativeSwitchCollections.set(key, { ...request, status: 'pending' })
  try {
    const result = await requestV2NativeCollection(request)
    if (result.status === 'unconfirmed') nativeSwitchCollections.set(key, { ...request, status: 'unconfirmed' })
    else nativeSwitchCollections.delete(key)
    return result
  } catch (cause) {
    nativeSwitchCollections.set(key, { ...request, status: 'unconfirmed' })
    throw cause
  }
}
const nativeApprovedOpticalTargets = computed(() => {
  nativeRuntimeRevision.value
  if (!nativeScope.value) return []
  const scopes = getRuntimeConfig().v2NativeCollectionScopes || []
  return nativeVisibleRows.value.flatMap(row => scopes
    .filter(scope => scope.operation === 'fit-ap' && scope.deviceId === String(row.fit_ap_id))
    .map(scope => ({ row, addressId: scope.addressId })))
})
function openApprovedOpticalTarget(): void {
  const targets = nativeApprovedOpticalTargets.value
  if (nativeCollectionBusy.value || targets.length !== 1) return
  const { row, addressId } = targets[0]
  if (!canRequestV2NativeCollection('fit-ap', String(row.fit_ap_id), addressId)) return
  openNativeDetail(row, addressId)
}
const nativeLldpHistoryRevision = ref(0)
const nativeSwitchPortHistoryRevision = ref(0)
const nativeHistorySiteId = computed(() => nativeScope.value?.siteId || '')
const nativeHistoryLaunchId = computed(() => nativeScope.value?.launchId || '')
const nativeLldpOpened = ref(false)
const nativeNeighborDetail = ref<{ name: string; address: string; role: 'PRIMARY' | 'BACKUP' }>()
const nativeNeighborBusy = ref(false)
const nativeNeighborError = ref('')
let nativeNeighborController: AbortController | undefined
type NativeLldpDisplayRow = SwitchLldpPage['items'][number] & { rowIndex: number; association?: SwitchLldpAssociation }
const nativeLldpRows = computed<NativeLldpDisplayRow[]>(() =>
  (nativeLldpPage.value?.items || []).map((item, rowIndex) => ({
    ...item, rowIndex,
    association: nativeLldpPage.value?.association_basis === 'CURRENT_STATIC_MANAGEMENT_ADDRESS'
      ? nativeLldpPage.value.neighbor_associations?.[rowIndex] : undefined,
  })))
let nativeLldpController: AbortController | undefined
let nativeDetailController: AbortController | undefined
let nativeOpticalController: AbortController | undefined
const nativeOpticalAddresses = computed(() => (nativeDetail.value?.addresses.items || []).filter((address) =>
  ['PRIMARY', 'BACKUP'].includes(address.role) && Boolean(address.address)))
const nativeTime = (value: string | null): string => {
  if (value === null || !/^[1-9][0-9]{0,18}$/.test(value)) return '未知'
  const stamp = new Date(Number(BigInt(value) / 1000000n))
  return Number.isNaN(stamp.getTime()) ? '未知' : stamp.toLocaleString()
}
const nativeObservationHint = (label: string, stamp: string | null): string =>
  stamp === null ? `${label}：无已核实时间` : `${label}：${nativeTime(stamp)} · ${stamp} ns`
const opticalPower = (value: number | null): string =>
  typeof value === 'number' && Number.isFinite(value) ? String(value) : '未知'
const nativeOpticalColumns: NcTableColumn<FitApOpticalPage['items'][number]>[] = [
  { key: 'interface', label: '接口', valueType: 'port' },
  { key: 'rx_dbm', label: '接收 (dBm)', valueType: 'number', displayValue: (row) => opticalPower(row.rx_dbm) },
  { key: 'tx_dbm', label: '发送 (dBm)', valueType: 'number', displayValue: (row) => opticalPower(row.tx_dbm) },
  { key: 'observed_at_ns', label: '观测时间', valueType: 'datetime', displayValue: (row) => nativeTime(row.observed_at_ns) },
]
const nativeOpticalRowKey = (row: FitApOpticalPage['items'][number]) => row.interface
function invalidateNativeAcDetail(): void {
  nativeAcController?.abort()
  nativeAcController = undefined
  nativeAcDetail.value = undefined
  nativeAcLoading.value = false
  nativeAcError.value = ''
}
async function readNativeAc(): Promise<void> {
  const scope = nativeScope.value
  const row = nativeDetailRow.value
  const detail = nativeDetail.value
  if (!scope || !row || !detail || row.ac_id === null || detail.controller_id === null
    || String(row.ac_id) !== String(detail.controller_id)) return
  invalidateNativeAcDetail()
  const current = nativeAcController = new AbortController()
  const key = nativeScopeKey.value
  nativeAcLoading.value = true
  try {
    const ac = await getIntegerCatalogDevice(scope.siteId, tracksideApId(row.ac_id), { signal: current.signal })
    if (current.signal.aborted || nativeAcController !== current || key !== nativeScopeKey.value) return
    if (String(ac.site_id) !== scope.siteId || ac.launch_id !== scope.launchId
      || String(ac.device.device_id) !== String(row.ac_id) || ac.device.kind !== 'ac' || ac.device.retired) {
      throw new Error('AC 基础身份已变化')
    }
    nativeAcDetail.value = ac
  } catch {
    if (!current.signal.aborted && nativeAcController === current && key === nativeScopeKey.value) {
      nativeAcError.value = '当前关联 AC 资料不可读取，可能已发生变更。'
    }
  } finally {
    if (nativeAcController === current) { nativeAcController = undefined; nativeAcLoading.value = false }
  }
}
function invalidateNativeOptical(): void {
  nativeOpticalController?.abort()
  nativeOpticalController = undefined
  nativeOpticalPage.value = undefined
  nativeOpticalLoading.value = false
  nativeOpticalError.value = ''
}
function invalidateNativeNeighbor(): void {
  nativeNeighborController?.abort()
  nativeNeighborController = undefined
  nativeNeighborDetail.value = undefined
  nativeNeighborBusy.value = false
  nativeNeighborError.value = ''
}
function nativeAssociationLabel(association?: SwitchLldpAssociation): string {
  switch (association?.state) {
    case 'MAPPED': return association.role === 'PRIMARY' ? '已关联 · 主管理' : '已关联 · 备用'
    case 'UNMAPPED': return '未匹配当前登记地址'
    case 'AMBIGUOUS': return '地址冲突，不能唯一关联'
    case 'MISSING_IP': return '未报告邻居 IP'
    case 'INVALID_IP': return '报告 IP 无效'
    default: return '当前登记关联不可用'
  }
}
function sameReportedAddress(reported: string, current: string): boolean {
  if (reported === current) return true
  // Python's native IP parser may canonicalize IPv6 literals. The standard
  // URL parser normalizes bracketed IPv6; never use DNS or infer an address.
  if (!reported.includes(':') || !current.includes(':') || reported.includes('%') || current.includes('%')) return false
  try { return new URL(`http://[${reported}]/`).hostname === new URL(`http://[${current}]/`).hostname } catch { return false }
}
async function openNativeNeighbor(row: NativeLldpDisplayRow): Promise<void> {
  const scope = nativeScope.value
  const page = nativeLldpPage.value
  const association = row.association
  if (!scope || !page || association?.state !== 'MAPPED' || !row.neighbor_ip
    || page.neighbor_associations?.[row.rowIndex] !== association) return
  invalidateNativeNeighbor()
  const request = nativeNeighborController = new AbortController()
  const key = nativeScopeKey.value
  nativeNeighborBusy.value = true
  try {
    const deviceId = tracksideApId(association.device_id)
    const addressId = tracksideApId(association.address_id)
    // Read the exact management address using its stable keyset boundary;
    // don't enumerate every address or perform N+1 detail reads for the page.
    const after = BigInt(addressId) - 1n
    const result = await getIntegerCatalogDevice(scope.siteId, deviceId, {
      afterAddressId: after > 0n ? String(after) : undefined, signal: request.signal,
    })
    if (request !== nativeNeighborController || request.signal.aborted || key !== nativeScopeKey.value) return
    const address = result.addresses.items.find(item => tracksideApId(item.address_id) === addressId)
    if (String(result.site_id) !== scope.siteId || result.launch_id !== scope.launchId || tracksideApId(result.device.device_id) !== deviceId
      || result.device.retired || !address || address.role !== association.role || !sameReportedAddress(row.neighbor_ip, address.address)) {
      throw new Error('当前登记关联已变化')
    }
    nativeNeighborDetail.value = { name: result.device.name, address: address.address, role: association.role }
  } catch {
    if (request === nativeNeighborController && !request.signal.aborted && key === nativeScopeKey.value) {
      nativeNeighborError.value = '当前登记关联已变化或不可读取，请重新读取 LLDP。'
    }
  } finally { if (request === nativeNeighborController) { nativeNeighborController = undefined; nativeNeighborBusy.value = false } }
}
function invalidateNativeLldp(): void {
  invalidateNativeNeighbor()
  nativeLldpController?.abort()
  nativeLldpController = undefined
  nativeLldpPage.value = undefined
  nativeLldpLoading.value = false
  nativeLldpError.value = ''
}
async function loadNativeLldp(cursor?: string): Promise<void> {
  const scope = nativeScope.value
  const row = nativeDetailRow.value
  const key = nativeScopeKey.value
  invalidateNativeLldp()
  if (!scope || !nativeDetailVisible.value || row?.switch_device_id == null || row.switch_address_id == null) return
  nativeLldpOpened.value = true
  const current = nativeLldpController = new AbortController()
  nativeLldpLoading.value = true
  try {
    const result = await getSwitchLldpPage({ ...scope, deviceId: row.switch_device_id, addressId: row.switch_address_id }, { cursor, signal: current.signal })
    if (current.signal.aborted || nativeLldpController !== current || key !== nativeScopeKey.value) return
    nativeLldpPage.value = result
  } catch {
    if (!current.signal.aborted && nativeLldpController === current && key === nativeScopeKey.value) {
      nativeLldpError.value = '当前交换机 LLDP 不可读取，请刷新。'
    }
  } finally {
    if (nativeLldpController === current) {
      nativeLldpController = undefined
      nativeLldpLoading.value = false
    }
  }
}
const nativeLldpColumns: NcTableColumn<NativeLldpDisplayRow>[] = [
  { key: 'local_interface', label: '本地接口' },
  { key: 'neighbor_interface', label: '邻居接口' },
  { key: 'neighbor_mac', label: '邻居 MAC' },
  { key: 'neighbor_ip', label: '邻居 IP' },
  { key: 'neighbor_sysname', label: '邻居名称' },
  { key: 'association', label: '当前登记地址关联', displayValue: row => nativeAssociationLabel(row.association) },
]
function nativeLldpRowKey(row: NativeLldpDisplayRow): string {
  return String(row.rowIndex)
}
function closeNativeDetail(): void {
  nativeDetailGeneration += 1
  invalidateNativePlacement()
  nativeCollectionStatus.value = ''
  nativeCollectionError.value = ''
  nativeLldpOpened.value = false
  invalidateNativeLldp()
  nativeDetailController?.abort()
  nativeDetailController = undefined
  invalidateNativeAcDetail()
  nativeDetailRow.value = undefined
  nativeDetail.value = undefined
  nativeDetailVisible.value = false
  nativeDetailLoading.value = false
  nativeDetailError.value = ''
  nativeOpticalAddress.value = ''
  nativeOpticalHistoryTarget.value = undefined
  invalidateNativeOptical()
}
async function loadNativeOptical(after?: string): Promise<void> {
  const scope = nativeScope.value
  const row = nativeDetailRow.value
  const key = nativeScopeKey.value
  const address = nativeOpticalAddresses.value.find((item) => String(item.address_id) === nativeOpticalAddress.value)
  const detail = nativeDetail.value
  if (!scope || !row || !address || !nativeDetailVisible.value || !detail) return
  invalidateNativeOptical()
  if (row.ac_id === null || detail.controller_id === null || String(detail.controller_id) !== String(row.ac_id)) {
    nativeOpticalError.value = '当前 AP 没有已核实 AC 关联，无法确认当前光衰。'
    return
  }
  const expectedAc = tracksideApId(row.ac_id)
  nativeOpticalHistoryTarget.value = { addressId: String(address.address_id), address: address.address,
    primary: address.role === 'PRIMARY', role: address.role === 'BACKUP' ? 'BACKUP' : 'PRIMARY' }
  const current = nativeOpticalController = new AbortController()
  nativeOpticalLoading.value = true
  try {
    const result = await getFitApOpticalPage({ ...scope, fitApId: row.fit_ap_id, addressId: address.address_id }, { after, signal: current.signal })
    if (current.signal.aborted || nativeOpticalController !== current || key !== nativeScopeKey.value) return
    if (String(result.site_id) !== scope.siteId || result.launch_id !== scope.launchId
      || String(result.fit_ap_id) !== String(row.fit_ap_id) || String(result.address_id) !== String(address.address_id)
      || result.items.some(item => tracksideApId(item.ac_id) !== expectedAc)) {
      throw new Error('当前 AP 光衰的 AC 关联已变化')
    }
    nativeOpticalPage.value = result
  } catch {
    if (!current.signal.aborted && nativeOpticalController === current && key === nativeScopeKey.value) {
      nativeOpticalError.value = '当前光衰数据不可读取或 AC 关联已变化；无法确认是否存在有效观测。'
    }
  } finally {
    if (nativeOpticalController === current) {
      nativeOpticalController = undefined
      nativeOpticalLoading.value = false
    }
  }
}
async function recoverNativeFitApOptical() {
  const recovery=getPlatformAdapter().recoverV2NativeCollection
  const row=nativeDetailRow.value, addressId=nativeOpticalAddress.value, key=nativeScopeKey.value
  const revision = nativeRevision
  const scope=nativeScope.value
  if(!recovery||!scope||!row||!addressId||!key||nativeCollectionBusy.value||nativeBatchBusy.value||nativeBatchUnconfirmed.value) return
  const deviceId=tracksideApId(row.fit_ap_id)
  const operationKey=nativeFitApOpticalKey(scope.siteId,scope.launchId,deviceId,addressId)
  const current=()=>revision===nativeRevision&&pageActive.value&&nativeDetailVisible.value&&key===nativeScopeKey.value
    &&String(nativeDetailRow.value?.fit_ap_id)===deviceId&&nativeOpticalAddress.value===addressId
  nativeCollectionBusy.value=true
  try {
    const result=await recovery({operation:"fit-ap",deviceId,addressId})
    if (!current()) return
    if(result.status==='drained'){
      clearNativeFitApOpticalUnconfirmed(operationKey)
      nativeCollectionError.value=''
      nativeCollectionStatus.value='原任务资源已确认关闭；原失败记录及原始数据保留，未重新采集。'
      nativeOpticalHistoryRevision.value++
      await loadNativeOptical()
    }else nativeCollectionError.value='没有可核实的待排空原任务，或原资源关闭仍未确认。'
  }catch{if(current()) nativeCollectionError.value='原任务排空未能确认，请勿重复采集。'}
  finally{if(revision===nativeRevision) nativeCollectionBusy.value=false}
}
async function collectNativeFitApOptical(): Promise<void> {
  const row = nativeDetailRow.value
  const scope = nativeScope.value
  const key = nativeScopeKey.value
  const revision = nativeRevision
  const generation = nativeDetailGeneration
  const addressId = nativeOpticalAddress.value
  const address = nativeOpticalAddresses.value.find(item => String(item.address_id) === addressId)
  if (nativeCollectionBusy.value || nativeOpticalReviewBusy.value || !scope || !key || !row || !addressId || !nativeDetail.value
    || !address
    || nativeDetail.value.controller_id === null || String(nativeDetail.value.controller_id) !== String(row.ac_id)) return
  const isCurrent = () => revision === nativeRevision && generation === nativeDetailGeneration
    && key === nativeScopeKey.value && pageActive.value && nativeDetailVisible.value
    && String(nativeDetailRow.value?.fit_ap_id) === String(row.fit_ap_id) && nativeOpticalAddress.value === addressId
  const deviceId = String(row.fit_ap_id)
  const operationKey = nativeFitApOpticalKey(scope.siteId, scope.launchId, deviceId, addressId)
  if (nativeFitApOpticalUnconfirmedKeys.value.has(operationKey)) {
    nativeCollectionError.value = '原任务尚未确认排空，请先核对原任务；不要重复采集。'
    return
  }
  if (!canRequestV2NativeCollection('fit-ap', deviceId, addressId)) {
    nativeCollectionError.value = '当前 AP/地址不在已批准的一次采集范围内。'
    return
  }
  const ordinary = getRuntimeConfig().v2RuntimeCollectionOperations?.includes('fit-ap') === true
  const selection = ordinary ? fitApOpticalSelection(nativeDetail.value.controller_id, nativeDetail.value.controller_assignment_period, address) : undefined
  if (ordinary && !selection) {
    nativeCollectionError.value = '无法核实已选 AP 的 AC 归属或地址，请重新打开详情。'
    return
  }
  nativeCollectionBusy.value = true
  nativeCollectionError.value = ''
  nativeCollectionStatus.value = '正在采集已批准的 AP 地址…'
  let responseReceived = false
  try {
    const result = await requestV2NativeCollection({ operation: 'fit-ap', deviceId, addressId,
      ...(selection ? { opticalSelection: selection } : {}) })
    responseReceived = true
    if (result.status === 'unconfirmed') markNativeFitApOpticalUnconfirmed(operationKey)
    if (!isCurrent()) return
    nativeOpticalHistoryRevision.value += 1
    nativeCollectionStatus.value = result.status === 'observed' ? '原始数据已保存，当前事实已发布；正在重新读取。'
      : result.status === 'raw_only' ? '仅原始数据已保存，当前事实尚未发布。' : ''

    if (result.status === 'raw_only') ElMessage.warning('AP 光衰原始数据已保存，但当前事实尚未发布。')
    else if (result.status !== 'observed') throw new Error(result.status === 'unconfirmed' ? '采集结果尚未确认，请勿重复操作。' : 'AP 光衰采集未完成验收，请核对原任务与持久状态，必要时确认排空。')
    await loadNativeOptical()
    if (!isCurrent()) return
    const readback = nativeOpticalPage.value
    nativeCollectionStatus.value = result.status === 'observed'
      ? (readback?.items.length ? '已重新读取当前光衰事实；历史记录可独立核对。' : '当前光衰事实未能读回，请核对历史记录；不要重复采集。')
      : '仅原始数据已保存，当前事实尚未发布。'
    if (result.status === 'observed') {
      if (readback?.items.length) ElMessage.success('AP 光衰已采集并发布到 V2 当前事实；原始数据已保存。')
      else ElMessage.warning('AP 光衰采集已返回，但当前事实未能读回；请核对历史记录，不要重复采集。')
    }
    await refreshNativeBusinessAfterCollection()
  } catch (cause) {
    if (!responseReceived) markNativeFitApOpticalUnconfirmed(operationKey)
    if (isCurrent()) {
      nativeCollectionStatus.value = ''
      nativeCollectionError.value = nativeFitApOpticalUnconfirmedKeys.value.has(operationKey)
        ? '采集结果尚未确认，请先核对原任务并确认排空；不要重复采集。'
        : cause instanceof Error ? cause.message : 'AP 光衰采集失败。'
    }
  } finally {
    if (revision === nativeRevision) nativeCollectionBusy.value = false
  }
}
async function collectNativeSwitchLldp(): Promise<void> {
  const row = nativeDetailRow.value
  const scope = nativeScope.value
  const key = nativeScopeKey.value
  const revision = nativeRevision
  const generation = nativeDetailGeneration
  const previous = nativeLldpPage.value?.observed_at_ns ?? row?.lldp_observed_at_ns ?? null
  if (nativeCollectionBusy.value || nativeOpticalReviewBusy.value || nativeDetailSwitchCollection.value
    || !scope || !key || !pageActive.value || !nativeDetailVisible.value || row?.switch_device_id == null || row.switch_address_id == null) return
  const deviceId = String(row.switch_device_id)
  const addressId = String(row.switch_address_id)
  const isCurrent = () => revision === nativeRevision && generation === nativeDetailGeneration
    && key === nativeScopeKey.value && pageActive.value && nativeDetailVisible.value
    && String(nativeDetailRow.value?.switch_device_id) === deviceId && String(nativeDetailRow.value?.switch_address_id) === addressId
  if (!canRequestV2NativeCollection('switch-lldp', deviceId, addressId)) {
    nativeCollectionError.value = '当前交换机/地址不在已批准的一次采集范围内。'
    return
  }
  nativeCollectionBusy.value = true
  nativeCollectionError.value = ''
  nativeCollectionStatus.value = ''
  try {
    const result = await requestNativeDetailSwitchCollection(scope, { operation: 'switch-lldp', deviceId, addressId })
    if (!isCurrent()) return
    if (result.status === 'raw_only') ElMessage.warning('交换机 LLDP 原始数据已保存，但当前事实尚未发布。')
    else if (result.status !== 'observed') throw new Error(result.status === 'unconfirmed' ? '采集结果尚未确认，请勿重复操作。' : '交换机 LLDP 采集失败，未发布当前事实。')
    nativeLldpHistoryRevision.value += 1
    await loadNativeLldp()
    if (!isCurrent()) return
    if (result.status === 'observed') {
      const readback = nativeLldpPage.value
      if (readback?.status === 'observed' && readback.observed_at_ns !== null
        && (previous === null || BigInt(readback.observed_at_ns) > BigInt(previous))) {
        ElMessage.success('交换机 LLDP 已采集并发布到 V2 当前事实；原始数据已保存。')
      } else ElMessage.warning('交换机 LLDP 采集已返回，但当前事实未能读回；请核对历史记录，不要重复采集。')
    }
    await refreshNativeBusinessAfterCollection()
  } catch (cause) {
    if (isCurrent() && !nativeDetailSwitchCollection.value) {
      nativeCollectionError.value = cause instanceof Error ? cause.message : '交换机 LLDP 采集失败。'
    }
  } finally {
    if (revision === nativeRevision) nativeCollectionBusy.value = false
  }
}
async function recoverNativeSwitchCollection(): Promise<void> {
  const collection = nativeDetailSwitchRecovery.value
  const scope = nativeScope.value
  const key = nativeScopeKey.value
  const revision = nativeRevision
  const generation = nativeDetailGeneration
  const recover = getPlatformAdapter().recoverV2NativeCollection
  if (!scope || !key || !pageActive.value || !nativeDetailVisible.value || nativeCollectionBusy.value
    || nativeOpticalReviewBusy.value || collection?.status !== 'unconfirmed' || !recover) return
  const { operation, deviceId, addressId } = collection
  const collectionKey = nativeSwitchCollectionKey(scope, deviceId)
  const isCurrent = () => revision === nativeRevision && generation === nativeDetailGeneration
    && key === nativeScopeKey.value && pageActive.value && nativeDetailVisible.value
    && String(nativeDetailRow.value?.switch_device_id) === deviceId
    && String(nativeDetailRow.value?.switch_address_id) === addressId
  nativeCollectionBusy.value = true
  nativeCollectionError.value = ''
  nativeCollectionStatus.value = ''
  collection.status = 'recovering'
  try {
    const result = await recover({ operation, deviceId, addressId })
    if (result.status === 'drained') {
      nativeSwitchCollections.delete(collectionKey)
      if (!isCurrent()) return
      nativeCollectionStatus.value = '原交换机任务资源已确认关闭；原始数据保留，未重新采集。'
      if (operation === 'switch-lldp') nativeLldpHistoryRevision.value++
      else nativeSwitchPortHistoryRevision.value++
    } else if (isCurrent()) nativeCollectionError.value = '原任务排空仍未确认，请勿重复采集。'
  } catch {
    if (isCurrent()) nativeCollectionError.value = '原任务排空未能确认，请勿重复采集。'
  } finally {
    if (nativeSwitchCollections.get(collectionKey) === collection) collection.status = 'unconfirmed'
    if (revision === nativeRevision) nativeCollectionBusy.value = false
  }
}
async function collectNativeSwitchPort(): Promise<void> {
  const row = nativeDetailRow.value
  const scope = nativeScope.value
  const key = nativeScopeKey.value
  const revision = nativeRevision
  const detailGeneration = nativeDetailGeneration
  if (nativeCollectionBusy.value || nativeOpticalReviewBusy.value || nativeDetailSwitchCollection.value
    || !scope || !key || !pageActive.value || !nativeDetailVisible.value
    || row?.switch_device_id == null || row.switch_address_id == null) return
  const deviceId = tracksideApId(row.switch_device_id)
  const addressId = tracksideApId(row.switch_address_id)
  const previous = row.switch_port_observed_at_ns ?? null
  const isCurrent = () => revision === nativeRevision && key === nativeScopeKey.value && pageActive.value && nativeDetailVisible.value
    && detailGeneration === nativeDetailGeneration
    && String(nativeDetailRow.value?.switch_device_id) === deviceId
    && String(nativeDetailRow.value?.switch_address_id) === addressId
  if (!canRequestV2NativeCollection('switch-port-inventory', deviceId, addressId)) {
    nativeCollectionError.value = '当前交换机端口不在已批准的一次采集范围内。'
    return
  }
  nativeCollectionBusy.value = true
  nativeCollectionError.value = ''
  nativeCollectionStatus.value = ''
  try {
    const result = await requestNativeDetailSwitchCollection(scope, { operation: 'switch-port-inventory', deviceId, addressId })
    if (!isCurrent()) return
    if (result.status === 'raw_only') ElMessage.warning('交换机端口原始数据已保存，但当前事实尚未发布。')
    else if (result.status !== 'observed') throw new Error(result.status === 'unconfirmed' ? '采集结果尚未确认，请勿重复操作。' : '交换机端口采集失败，未发布当前事实。')
    nativeSwitchPortHistoryRevision.value += 1
    await refreshNativeBusinessAfterCollection()
    if (!isCurrent()) return
    if (result.status === 'observed') {
      const observedAt = nativeDetailRow.value?.switch_port_observed_at_ns ?? null
      if (observedAt !== null && (previous === null || BigInt(observedAt) > BigInt(previous))) {
        ElMessage.success('交换机端口已采集并发布到 V2 当前事实；原始数据已保存。')
      } else ElMessage.warning('交换机端口采集已返回，但当前事实未能读回；请核对历史记录，不要重复采集。')
    }
  } catch (cause) {
    if (isCurrent() && !nativeDetailSwitchCollection.value) {
      nativeCollectionError.value = cause instanceof Error ? cause.message : '交换机端口采集失败。'
    }
  } finally {
    if (revision === nativeRevision) nativeCollectionBusy.value = false
  }
}
async function readNativeDetail(preferredAddress = ''): Promise<void> {
  const scope = nativeScope.value
  const row = nativeDetailRow.value
  const key = nativeScopeKey.value
  if (!scope || !row || !nativeDetailVisible.value) return
  nativeDetailController?.abort()
  invalidateNativePlacement()
  invalidateNativeAcDetail()
  invalidateNativeOptical()
  nativeDetail.value = undefined
  nativeDetailError.value = ''
  const current = nativeDetailController = new AbortController()
  nativeDetailLoading.value = true
  try {
    const detail = await getIntegerCatalogDevice(scope.siteId, String(row.fit_ap_id), { inventory: true, signal: current.signal })
    if (current.signal.aborted || nativeDetailController !== current || key !== nativeScopeKey.value) return
    if (String(detail.site_id) !== scope.siteId || detail.launch_id !== scope.launchId
      || String(detail.device.device_id) !== String(row.fit_ap_id) || detail.device.kind !== 'fit_ap' || detail.device.retired) {
      throw new Error('AP 资料范围已变化')
    }
    if (String(detail.controller_id) !== String(row.ac_id)) {
      nativeDetailError.value = 'AP 与 AC 关联已变化，请刷新当前业务表，不读取旧关联光衰。'
      return
    }
    nativeDetail.value = detail
    void loadNativePlacement()
    const addresses = nativeOpticalAddresses.value
    const selected = preferredAddress
      ? addresses.find((address) => String(address.address_id) === preferredAddress)
      : (addresses.length === 1 ? addresses[0] : undefined)
    nativeOpticalAddress.value = selected ? String(selected.address_id) : ''
    if (preferredAddress && !selected) nativeOpticalError.value = '指定管理地址不在当前已核实资料中，请核对目标；未自动改用其他地址。'
    if (selected && detail.controller_id !== null) void loadNativeOptical()
  } catch {
    if (!current.signal.aborted && nativeDetailController === current && key === nativeScopeKey.value) {
      nativeOpticalAddress.value = ''
      nativeDetailError.value = '当前 AP 基础资料不可读取。'
    }
  } finally {
    if (nativeDetailController === current) {
      nativeDetailController = undefined
      nativeDetailLoading.value = false
    }
  }
}
function openNativeDetail(row: NativeTracksideRow, preferredAddress = ''): void {
  if (!nativeScope.value || !nativeVisibleRows.value.some((item) => String(item.fit_ap_id) === String(row.fit_ap_id))) return
  closeNativeDetail()
  nativeDetailRow.value = row
  nativeDetailVisible.value = true
  void readNativeDetail(preferredAddress)
}
function selectNativeOpticalAddress(): void {
  nativeCollectionStatus.value = ''
  nativeCollectionError.value = ''
  nativeOpticalHistoryTarget.value = undefined
  invalidateNativeOptical()
  if (nativeOpticalAddress.value) void loadNativeOptical()
}
watch(nativeDetailVisible, (visible) => { if (!visible) closeNativeDetail() }, { flush: 'sync' })
function queryNativeEvidence():void {
  closeNativeDetail()
  void loadNativeRows()
}
function refreshNativeAfterMenu(): void {
  if (!nativeMode.value || !nativeScope.value || !pageActive.value || nativeLoading.value) return
  // Existing native menus own credentials, collection and export. Returning
  // focus re-reads durable evidence rather than inferring task success.
  void loadNativeRows(nativeCursors.value)
  if (nativeCursors.value.length > 1) void loadNativeSummary()
}

async function refreshNativeBusinessAfterCollection(batch?: OpticalBatchStatus): Promise<void> {
  if (!nativeMode.value || !nativeScope.value || !pageActive.value) return
  // Native collection commits Raw and Current outside this page request.
  // Re-read the business projection before reporting the operation finished.
  await loadNativeRows(nativeCursors.value)
  await loadNativeSummary()
  const row = nativeDetailRow.value
  const addressId = nativeOpticalAddress.value
  if (batch && nativeDetailVisible.value && row && addressId
    && batch.items.some(item => String(item.device_id) === String(row.fit_ap_id) && String(item.address_id) === addressId)) {
    await loadNativeOptical()
  }
}

function invalidateNative(clearFilters = false): void {
  batchPollController?.abort()
  parentPollController?.abort()
  priorOpticalRead?.abort()
  priorOpticalRead = undefined
  priorOpticalReadonly.value = priorOpticalReadPending.value = priorOpticalReadFailed.value = false
  priorOpticalParent.value = undefined
  currentNativeBatchId.value = undefined
  currentNativeParentId.value = undefined
  nativeBatchSource = undefined
  nativeBatchResults.value = []
  nativeParentDependencyResults.value = []
  nativeBatchNotice.value = ''
  batchAttempt = undefined
  nativeBatchBusy.value = nativeBatchUnconfirmed.value = nativeCollectionBusy.value = false
  nativeSwitchBatchBusy.value = false
  nativeSwitchBatchSnapshot.value = undefined
  clearNativeGroupPreview()
  clearNativeSelectedAp()
  closeNativeDetail()
  nativeRevision += 1
  nativeRowsController?.abort()
  nativeStationsController?.abort()
  nativeSummaryController?.abort()
  nativeSummaryController = undefined
  nativeSummary.value = undefined
  nativeSummaryError.value = false
  nativeRowsController = nativeStationsController = undefined
  nativePage.value = undefined
  nativeLoading.value = false
  nativeError.value = ''
  nativeCursors.value = [undefined]
  if (clearFilters) {
    nativeDraft.apName = nativeDraft.station = ''
    nativeQueryDraft.value = nativeAppliedQuery.value = ''
    nativeDraft.includeDescendants = false
    nativeOrganizationNavigationError.value = ''
    nativePlanningFilter.value = nativeOpticalFilter.value = nativeAssociationFilter.value = ''
    nativeOpticalAnomalyOnly.value = false
    nativeApplied.value = { apName: '', station: '' }
    nativeStationOptions.value = []
    nativeStationsIncomplete.value = false
  }
}
async function loadNativeSummary(): Promise<void> {
  const scope = nativeScope.value
  const key = nativeScopeKey.value
  if (!scope || !pageActive.value) return
  nativeSummaryController?.abort()
  const current = nativeSummaryController = new AbortController()
  nativeSummary.value = undefined
  nativeSummaryError.value = false
  try {
    const result = await getTracksideApInventorySummary(scope, { ...nativeApplied.value, signal: current.signal })
    if (current.signal.aborted || nativeSummaryController !== current || key !== nativeScopeKey.value) return
    nativeSummary.value = result
  } catch {
    if (!current.signal.aborted && nativeSummaryController === current && key === nativeScopeKey.value) nativeSummaryError.value = true
  } finally { if (nativeSummaryController === current) nativeSummaryController = undefined }
}
async function loadNativeRows(cursors: (number | string | undefined)[] = [undefined]): Promise<void> {
  const scope = nativeScope.value
  const key = nativeScopeKey.value
  if (!scope || !pageActive.value) return
  if (cursors.length === 1) void loadNativeSummary()
  nativeRowsController?.abort()
  const current = nativeRowsController = new AbortController()
  nativePage.value = undefined
  nativeError.value = ''
  nativeLoading.value = true
  if (nativeDetailVisible.value) {
    nativeDetailController?.abort()
    nativeDetailController = undefined
    nativeDetail.value = undefined
    invalidateNativePlacement()
    nativeDetailLoading.value = true
    invalidateNativeAcDetail()
    invalidateNativeOptical()
    invalidateNativeLldp()
  }
  try {
    const result = await getTracksideApBusinessPage(scope, {
      after: cursors[cursors.length - 1], ...nativeApplied.value,
      query: nativeAppliedQuery.value || undefined,
      opticalState:nativeOpticalFilter.value||undefined,associationState:nativeAssociationFilter.value||undefined,planningState:nativePlanningFilter.value||undefined,
      opticalAnomalyOnly: nativeOpticalAnomalyOnly.value || undefined,
      signal: current.signal,
    })
    if (current.signal.aborted || nativeRowsController !== current || key !== nativeScopeKey.value) return
    nativePage.value = result
    nativeCursors.value = cursors
    if (nativeDetailRow.value) {
      const currentRow = nativeVisibleRows.value.find((item) => String(item.fit_ap_id) === String(nativeDetailRow.value?.fit_ap_id))
      if (currentRow) {
        nativeDetailRow.value = currentRow
        if (nativeLldpOpened.value) void loadNativeLldp()
        if (nativeDetailVisible.value) void readNativeDetail(nativeOpticalAddress.value)
      } else closeNativeDetail()
    }
  } catch {
    if (!current.signal.aborted && nativeRowsController === current && key === nativeScopeKey.value) {
      nativeError.value = nativeEvidenceFiltered.value ? '观测筛选未能核实，请缩小范围、取消筛选或稍后刷新。' : '轨旁 AP 资料暂不可用，请刷新。'
      closeNativeDetail()
    }
  } finally {
    if (nativeRowsController === current) {
      nativeRowsController = undefined
      nativeLoading.value = false
    }
  }
}
function stationChoices(organizations: IntegerCatalogOrganization[]): { value: string; label: string; id: string; kind: string }[] {
  const names = new Map(organizations.map((org) => [tracksideApId(org.org_id), org.name]))
  const kinds: Record<string, string> = { line: '线路', station: '车站', depot: '车辆段', parking_yard: '停车场', other: '其他组织' }
  const options = organizations.filter((org) => kinds[org.kind]).map((org) => {
    const id = tracksideApId(org.org_id)
    const parent = org.parent_org_id === null ? '' : names.get(tracksideApId(org.parent_org_id)) || ''
    return { id, kind: org.kind, value: `org:${id}`, label: `${org.name} · ${kinds[org.kind]}${parent ? ` / ${parent}` : ''}` }
  })
  const counts = new Map<string, number>()
  for (const option of options) counts.set(option.label, (counts.get(option.label) || 0) + 1)
  const ordinal = new Map<string, number>()
  return options.map((option) => {
    if ((counts.get(option.label) || 0) < 2) return option
    const position = (ordinal.get(option.label) || 0) + 1
    ordinal.set(option.label, position)
    return { ...option, label: `${option.label}（同名条目 ${position}，请核对组织）` }
  })
}
function applyNativeOrganizationRoute(): boolean {
  const query = route?.query
  const scope = nativeScope.value
  if (!scope || !query || query.org_id === undefined) return false
  const value = query.org_id
  if (typeof value !== 'string' || query.org_site !== scope.siteId || query.org_launch !== scope.launchId) {
    nativeOrganizationNavigationError.value = '组织导航范围已变化，请在当前局点选择组织。'
    return false
  }
  const choice = nativeStationOptions.value.find(option => option.id === value)
  if (!choice) {
    nativeOrganizationNavigationError.value = '当前局点未核实所请求的组织，请选择已有组织。'
    return false
  }
  nativeOrganizationNavigationError.value = ''
  nativeDraft.station = choice.value
  nativeDraft.includeDescendants = query.org_children === '1'
  queryNative()
  return true
}

async function loadNativeStations(): Promise<void> {
  const scope = nativeScope.value
  const key = nativeScopeKey.value
  if (!scope || !pageActive.value) return
  nativeStationsController?.abort()
  const current = nativeStationsController = new AbortController()
  const organizations: IntegerCatalogOrganization[] = []
  let after: string | undefined
  let last = 0n
  let incomplete = true
  try {
    // Bounded Static metadata pages, not a load of the AP/device inventory.
    for (let index = 0; index < 10; index += 1) {
      const result = await listIntegerCatalogOrganizations(scope.siteId, { afterId: after, signal: current.signal })
      if (current.signal.aborted || nativeStationsController !== current || key !== nativeScopeKey.value) return
      if (String(result.site_id) !== scope.siteId || result.launch_id !== scope.launchId || !Array.isArray(result.items) || result.items.length > 100) throw new Error('组织范围不匹配')
      for (const org of result.items) {
        const id = BigInt(tracksideApId(org.org_id))
        if (id <= last || typeof org.name !== 'string' || !org.name) throw new Error('组织记录或游标无效')
        last = id
        organizations.push(org)
      }
      if (!result.has_more) { incomplete = false; break }
      after = tracksideApId(result.next_cursor)
      if (!result.items.length || BigInt(after) !== last) throw new Error('组织分页游标无效')
    }
    nativeStationOptions.value = stationChoices(organizations)
    nativeStationsIncomplete.value = incomplete
    applyNativeOrganizationRoute()
  } catch {
    if (!current.signal.aborted && nativeStationsController === current) {
      nativeStationOptions.value = []
      nativeStationsIncomplete.value = true
    }
  } finally { if (nativeStationsController === current) nativeStationsController = undefined }
}
watch(() => [route?.query.org_id, route?.query.org_site, route?.query.org_launch, route?.query.org_children], () => {
  if (nativeMode.value && pageActive.value && route?.query.org_id !== undefined) applyNativeOrganizationRoute()
}, { flush: 'post' })
function queryNative(): void {
  closeNativeDetail()
  const station = (nativeDraft.station || '').trim()
  const choice = nativeStationOptions.value.find((option) => option.value === station)
  const apName = (nativeDraft.apName || '').trim()
  nativeAppliedQuery.value = nativeQueryDraft.value.trim()
  nativeApplied.value = choice
    ? (nativeDraft.includeDescendants || !['station', 'depot', 'parking_yard'].includes(choice.kind)
      ? { apName, organizationId: choice.id, includeDescendants: nativeDraft.includeDescendants }
      : { apName, station: '', stationId: choice.id })
    : { apName, station }
  void loadNativeRows()
}
function reloadNativeScope(clearFilters = true): void {
  invalidateNative(clearFilters)
  const revision = nativeRevision
  void nextTick(() => {
    if (revision !== nativeRevision || !pageMounted || !pageActive.value || !nativeScope.value) return
    void loadNativeStations()
    void loadNativeRows()
    refreshNativeOpticalBatch()
  })
}
watch(nativeScopeKey, () => { if (nativeMode.value) reloadNativeScope() }, { flush: 'sync' })
watch(nativeMode, (isNative) => {
  if (!isNative) return
  cancelProjectionReads()
  siteGeneration.value += 1
  wpsRequestGeneration += 1
  taskObservationReady = false
}, { flush: 'sync' })

const excludedColumns: NcTableColumn<TracksideApScopeExcluded>[] = [
  { key: 'device_name', label: '设备名称', valueType: 'name', minWidth: 170 },
  { key: 'station_name', label: '归属站点', valueType: 'name', minWidth: 150 },
  { key: 'operation_status', label: '当前工作状态', valueType: 'status', width: 130 },
  { key: 'project_phase', label: '建设批次', valueType: 'status', width: 120 },
  { key: 'reason', label: '排除原因', valueType: 'description', minWidth: 280, align: 'left', alignmentReason: 'long-text' },
]
const unmatchedColumns: NcTableColumn<TracksideApUnmatchedOnline>[] = [
  { key: 'observed_association_status', label: 'LLDP 观测状态', valueType: 'status', width: 140 },
  { key: 'observed_switch_device_name', label: '观测交换机', valueType: 'name', minWidth: 160 },
  { key: 'observed_port', label: '观测端口', valueType: 'port', minWidth: 130 },
  { key: 'planning_status', label: '规划状态', valueType: 'status', width: 120 },
  { key: 'planned_switch_device_name', label: '规划交换机', valueType: 'name', minWidth: 160 },
  { key: 'planned_port', label: '规划端口', valueType: 'port', minWidth: 130 },
  { key: 'ap_name', label: 'AP名称', valueType: 'name', minWidth: 170 },
  { key: 'mac', label: 'AP MAC', valueType: 'mac', width: 170 },
  { key: 'ac_status', label: 'AC状态', valueType: 'status', width: 130 },
  { key: 'association_status', label: '当前关联状态', valueType: 'status', width: 150 },
  { key: 'reason_code', label: '原因码', valueType: 'status', minWidth: 190 },
  { key: 'planning_record_id', label: '规划记录', valueType: 'name', minWidth: 120 },
  { key: 'planning_station_name', label: '规划站点', valueType: 'name', minWidth: 160 },
  { key: 'lldp_exists', label: 'LLDP', valueType: 'status', width: 90, displayValue: (row) => row.lldp_exists ? '已存在' : '未发现' },
  { key: 'lldp_system_name', label: 'LLDP System Name', valueType: 'name', minWidth: 180 },
  { key: 'lldp_management_ip', label: 'LLDP 管理地址', valueType: 'ip', minWidth: 150 },
  { key: 'lldp_chassis_id', label: 'Chassis ID', valueType: 'mac', minWidth: 170 },
  { key: 'switch_candidate_count', label: '交换机候选', valueType: 'number', width: 110 },
  { key: 'matched_switch_device_id', label: '匹配设备 ID', valueType: 'name', minWidth: 180 },
  { key: 'switch_match_method', label: '交换机匹配方式', valueType: 'status', minWidth: 150 },
  { key: 'failure_stage', label: '失败阶段', valueType: 'status', width: 120 },
  { key: 'reason', label: '诊断原因', valueType: 'description', minWidth: 320, align: 'left', alignmentReason: 'long-text' },
  { key: 'suggested_action', label: '建议处理', valueType: 'description', minWidth: 300, align: 'left', alignmentReason: 'long-text' },
]
const onlineStatusColumns: NcTableColumn<TracksideApOnlineStatusRow>[] = [
  { key: 'station_name', label: '归属站点', valueType: 'name', minWidth: 180 },
  { key: 'planned_ap_count', label: '规划 AP 总数量', valueType: 'number', width: 130 },
  { key: 'actual_online_count', label: '上线', valueType: 'number', width: 90 },
  { key: 'offline_count', label: '未上线', valueType: 'number', width: 100 },
  { key: 'online_rate', label: '上线率', valueType: 'number', width: 100, displayValue: (row) => formatOnlineRate(row.online_rate) },
  { key: 'optical_problem_count', label: TRACKSIDE_AP_ONLINE_OPTICAL_PROBLEM_HEADER, valueType: 'number', width: 120, displayValue: (row) => String(row.optical_problem_count ?? 0) },
  { key: 'status', label: '状态', valueType: 'status', width: 140, displayValue: (row) => onlineStatusLabel(row) },
  { key: 'warning', label: '备注', valueType: 'description', minWidth: 320, align: 'left', alignmentReason: 'long-text', showOverflowTooltip: true },
]
const tracksideTasks = computed(() => taskStore.tasks.filter(
  (item) => Boolean(wpsSiteId.value) && item.site_name === wpsSiteId.value,
))
const currentTask = computed<TaskItem | null>(() => (
  tracksideTasks.value.find((item) => item.id === currentTaskId.value) || null
))
const updateTaskRunning = computed(() => tracksideTasks.value.some(
  (item) => item.type === 'trackside_ap_optical_update' && activeStates.has(item.status),
))
const updateActionsDisabled = computed(() => updateTaskRunning.value || updatingAndSyncing.value)
const exportTaskRunning = computed(() => tracksideTasks.value.some(
  (item) => item.type === TRACKSIDE_AP_BUSINESS_EXPORT_TASK_TYPE && activeStates.has(item.status),
))
const updateFeatureEnabled = computed(() => isFeatureEnabled('capability.trackside_ap.update') && isFeatureEnabled('capability.rail_transit.task_control'))
const lldpPendingCount = computed(() => (
  (page.value?.fit_ap_lldp_snapshot_stale_count || 0)
  + (page.value?.fit_ap_lldp_exact_match_pending_count || 0)
))
const lldpConflictCount = computed(() => (
  (page.value?.fit_ap_current_conflict_count || 0)
  + (page.value?.fit_ap_ambiguous_online_count || 0)
))
const switchNotFoundCount = computed(() => page.value?.fit_ap_switch_not_found_count || 0)
const switchIdentityConflictCount = computed(() => page.value?.fit_ap_switch_identity_ambiguous_count || 0)
const switchDataIncompleteCount = computed(() => page.value?.fit_ap_switch_data_incomplete_count || 0)
const apPlanMissingCount = computed(() => page.value?.fit_ap_plan_not_found_count || 0)
const planStationInvalidCount = computed(() => (
  (page.value?.fit_ap_plan_station_missing_count || 0)
  + (page.value?.fit_ap_plan_station_invalid_count || 0)
))
const structuredAssociationCountsAvailable = computed(() => (
  page.value?.fit_ap_switch_not_found_count !== undefined
  || page.value?.fit_ap_plan_not_found_count !== undefined
))
const planningMissingCount = computed(() => {
  const explicit = page.value?.fit_ap_planning_missing_count
  if (explicit !== undefined) return explicit + (page.value?.fit_ap_station_master_missing_count || 0)
  if (structuredAssociationCountsAvailable.value) return page.value?.fit_ap_station_master_missing_count || 0
  return lldpPendingCount.value ? 0 : (page.value?.fit_ap_unmatched_online_count || 0)
})
const otherUnmatchedCount = computed(() => Math.max(
  0,
  (page.value?.fit_ap_unmatched_online_count || 0)
  - lldpPendingCount.value
  - lldpConflictCount.value
  - planningMissingCount.value
  - switchNotFoundCount.value
  - switchIdentityConflictCount.value
  - switchDataIncompleteCount.value
  - apPlanMissingCount.value
  - planStationInvalidCount.value,
))
const onlineOverviewValues = computed(() => ({
  fitTotal: onlineStatus.value?.fit_ap_resource_total_count ?? page.value?.fit_ap_resource_total_count,
  actualOnline: onlineStatus.value?.fit_ap_online_total_count ?? page.value?.fit_ap_online_total_count,
  matchedOnline: onlineStatus.value?.fit_ap_matched_online_count ?? page.value?.fit_ap_matched_online_count,
  unmatchedOnline: onlineStatus.value?.fit_ap_unmatched_online_count ?? page.value?.fit_ap_unmatched_online_count,
  offline: onlineStatus.value?.fit_ap_offline_total_count ?? page.value?.fit_ap_offline_total_count,
  unknown: onlineStatus.value?.fit_ap_unknown_total_count ?? page.value?.fit_ap_unknown_total_count,
  opticalProblem: onlineStatus.value?.optical_problem_count ?? 0,
}))
const onlineOverviewRate = computed(() => {
  const rate = onlineStatus.value?.online_rate
  if (rate !== null && rate !== undefined) return formatOnlineRate(rate)
  if (dataAvailability(['fit_ap_resources']) === 'failed') return '加载失败'
  return '—'
})
const onlinePlanningMissing = computed(() => onlineStatus.value?.planning_missing === true)
const onlinePlanningMissingMessage = '正式 AP 规划缺失，来源可用时仍显示实际在线数量；规划数量、计划离线及上线率待补充。'
function actualOnlineMetric(value: number | undefined): string | number {
  return metricValue(value, ['fit_ap_resources'])
}
function onlinePlanningMetric(value: number): string | number {
  return onlinePlanningMissing.value ? '待补充' : value
}
type DiagnosticSeverity = 'muted' | 'warning' | 'danger'
interface DiagnosticItem { key: string; label: string; value: string | number; severity: DiagnosticSeverity; action?: () => void }
function diagnosticSeverity(value: number, kind: 'warning' | 'danger' = 'warning'): DiagnosticSeverity {
  return value > 0 ? kind : 'muted'
}
const diagnosticItems = computed<DiagnosticItem[]>(() => [
  { key: 'switch-not-found', label: '交换机未匹配', value: switchNotFoundCount.value, severity: diagnosticSeverity(switchNotFoundCount.value), action: () => { unmatchedVisible.value = true } },
  { key: 'lldp-pending', label: 'LLDP 待同步', value: lldpPendingCount.value, severity: diagnosticSeverity(lldpPendingCount.value), action: () => { unmatchedVisible.value = true } },
  { key: 'lldp-conflict', label: 'LLDP 冲突', value: lldpConflictCount.value, severity: diagnosticSeverity(lldpConflictCount.value, 'danger'), action: () => { unmatchedVisible.value = true } },
  { key: 'ap-plan-missing', label: 'AP 规划缺失', value: apPlanMissingCount.value, severity: diagnosticSeverity(apPlanMissingCount.value), action: () => { unmatchedVisible.value = true } },
  { key: 'base-data-missing', label: '基础资料待补充', value: planningMissingCount.value + switchDataIncompleteCount.value, severity: diagnosticSeverity(planningMissingCount.value + switchDataIncompleteCount.value), action: () => { unmatchedVisible.value = true } },
  { key: 'switch-identity-conflict', label: '交换机身份冲突', value: switchIdentityConflictCount.value, severity: diagnosticSeverity(switchIdentityConflictCount.value, 'danger'), action: () => { unmatchedVisible.value = true } },
  { key: 'plan-station-invalid', label: '规划站点无效', value: planStationInvalidCount.value, severity: diagnosticSeverity(planStationInvalidCount.value), action: () => { unmatchedVisible.value = true } },
  { key: 'other-unmatched', label: '其他待关联', value: otherUnmatchedCount.value, severity: diagnosticSeverity(otherUnmatchedCount.value), action: () => { unmatchedVisible.value = true } },
  { key: 'snapshot-status', label: '快照状态', value: snapshotStatusLabel.value, severity: snapshotStatusLabel.value === '最新' ? 'muted' : 'warning' },
])
const visibleDiagnosticItems = computed(() => diagnosticsExpanded.value ? diagnosticItems.value : diagnosticItems.value.slice(0, 5))
const onlineStatusRows = computed(() => onlineStatus.value?.items || [])
const onlineStatusSummary = computed(() => {
  const status = onlineStatus.value
  if (!status) return null
  return {
    plannedApCount: status.planned_ap_count,
    actualOnlineCount: status.actual_online_count,
    offlineCount: status.offline_count,
    onlineRate: status.online_rate,
    opticalProblemCount: status.optical_problem_count ?? 0,
    stationCount: status.scope_station_count ?? status.items.length,
  }
})
function onlineStatusOverallPresentation(status: TracksideApOnlineStatus): { label: string; tagType: 'success' | 'warning' } {
  if (status.status === 'anomaly' || status.warning || (status.optical_problem_count ?? 0) > 0) return { label: '存在告警', tagType: 'warning' }
  if (status.offline_count > 0) return { label: '存在离线', tagType: 'warning' }
  return { label: '正常', tagType: 'success' }
}
function onlineStatusSummaryMethod({ columns }: { columns: Array<{ property: string }> }) {
  const status = onlineStatus.value
  return columns.map((column) => {
    if (column.property === 'station_name') return '合计'
    if (!status) return '—'
    if (column.property === 'planned_ap_count') return onlinePlanningMissing.value ? '待补充' : String(status.planned_ap_count)
    if (column.property === 'actual_online_count') return String(actualOnlineMetric(status.actual_online_count))
    if (column.property === 'offline_count') return onlinePlanningMissing.value ? '待补充' : String(status.offline_count)
    if (column.property === 'online_rate') return formatOnlineRate(status.online_rate)
    if (column.property === 'optical_problem_count') return String(status.optical_problem_count ?? 0)
    if (column.property === 'status') {
      const presentation = onlineStatusOverallPresentation(status)
      return h(ElTag, { type: presentation.tagType }, presentation.label)
    }
    if (column.property === 'warning') return status.warning || '—'
    return '—'
  })
}
const snapshotStatusLabel = computed(() => {
  if (refreshing.value) return '更新中'
  if (!page.value) return initialLoading.value ? '更新中' : '暂无'
  if (page.value.partial_data) return '部分数据'
  return '最新'
})
const freshnessTooltip = computed(() => {
  const snapshot = page.value?.runtime_snapshot || {}
  const fitAp = displayTracksideSnapshotTime(snapshot.fit_ap_collected_at, 'current')
  const lldp = displayTracksideSnapshotTime(snapshot.switch_lldp_collected_at, 'current')
  const warning = snapshot.snapshot_status === 'lldp_stale'
    ? 'LLDP 快照较旧，站点关联结果可能暂时不完整。'
    : ''
  return [`FIT-AP：${fitAp}`, `交换机 LLDP：${lldp}`, warning].filter(Boolean).join('；')
})
const unmatchedLabel = computed(() => {
  if (!page.value?.runtime_snapshot && !structuredAssociationCountsAvailable.value && page.value?.fit_ap_planning_missing_count === undefined) return '基础资料待补充'
  if (lldpPendingCount.value && !planningMissingCount.value && !lldpConflictCount.value) return '等待 LLDP 同步'
  if (planningMissingCount.value && !lldpPendingCount.value && !lldpConflictCount.value) return '基础资料待补充'
  return '未完成关联在线 AP'
})

const businessContextMenuItems = computed<NcDataTableContextMenuItem<TracksideApBusinessRow>[]>(() => [
  {
    key: 'switch-external-terminal',
    label: t('ac.context.external_terminal', '打开外部终端'),
    visible: ({ columnKey }) => columnKey === 'device_name' || columnKey === 'interface_name',
    disabled: ({ row }) => !desktopHost.value || !deviceTerminalFeatureEnabled.value || !row.switch_terminal_available,
    disabledReason: ({ row }) => !desktopHost.value
      ? '仅 Electron Desktop 可用'
      : !deviceTerminalFeatureEnabled.value
        ? '外部终端功能未启用'
        : row.switch_terminal_unavailable_reason || '未找到可启动终端的交换机设备记录',
    action: ({ row }) => openDeviceExternalTerminal(row.switch_device_uuid || ''),
  },
  {
    key: 'switch-internal-console',
    label: '打开内部控制台',
    visible: ({ columnKey }) => columnKey === 'device_name' || columnKey === 'interface_name',
    disabled: ({ row }) => !isFeatureEnabled('module.console')
      || !row.switch_device_uuid
      || !validIpAddress(row.switch_primary_address),
    disabledReason: ({ row }) => !isFeatureEnabled('module.console')
      ? '内部控制台功能未启用'
      : !validIpAddress(row.switch_primary_address)
        ? '缺少有效的交换机管理地址'
        : '未找到可连接的交换机设备记录',
    action: ({ row }) => {
      const deviceUuid = cleanIdentity(row.switch_device_uuid)
      const switchIp = cleanIdentity(row.switch_primary_address)
      if (!deviceUuid || !validIpAddress(switchIp)) {
        ElMessage.warning('当前行未确定有效交换机管理地址，无法打开内部控制台')
        return
      }
      void openDeviceConsoleTab({
        deviceUuid,
        deviceName: row.device_name,
        primaryAddress: switchIp,
      })
    },
  },
  {
    key: 'ap-internal-console',
    label: '打开内部控制台',
    visible: ({ columnKey }) => columnKey === 'ap_mac' || columnKey === 'ap_name',
    disabled: ({ row }) => !isFeatureEnabled('module.console')
      || !row.ap_terminal_available
      || !validIpAddress(row.ap_ip),
    disabledReason: ({ row }) => !isFeatureEnabled('module.console')
      ? '内部控制台功能未启用'
      : !validIpAddress(row.ap_ip)
        ? '缺少有效的 FIT-AP 管理地址'
        : row.ap_terminal_unavailable_reason || '未找到可连接的 FIT-AP 资源',
    action: ({ row }) => {
      const apId = cleanIdentity(row.ap_terminal_ap_id)
      const acId = cleanIdentity(row.ap_terminal_ac_id)
      const apIp = cleanIdentity(row.ap_ip)
      if (!apId || !acId || !row.ap_terminal_available || !validIpAddress(apIp)) {
        ElMessage.warning(row.ap_terminal_unavailable_reason || '当前行未确定有效 FIT-AP 管理地址，无法打开内部控制台')
        return
      }
      void openDeviceConsoleTab({
        deviceUuid: `terminal-fit-ap-${apId}`,
        deviceName: row.ap_name || row.device_name,
        primaryAddress: apIp,
        temporaryFitAp: { acDeviceUuid: acId, apUuid: apId },
      })
    },
  },
  {
    key: 'ap-external-terminal',
    label: t('ac.context.external_terminal', '打开外部终端'),
    visible: ({ columnKey }) => columnKey === 'ap_mac' || columnKey === 'ap_name',
    disabled: ({ row }) => !desktopHost.value || !fitApTerminalFeatureEnabled.value || !row.ap_terminal_available,
    disabledReason: ({ row }) => !desktopHost.value
      ? '仅 Electron Desktop 可用'
      : !fitApTerminalFeatureEnabled.value
        ? '外部终端功能未启用'
        : row.ap_terminal_unavailable_reason || '未关联到 FIT-AP 资源',
    action: ({ row }) => openFitApExternalTerminal(row),
  },
  {
    key: 'copy-cell',
    label: t('ac.context.copy_cell', '复制单元格'),
    action: ({ cellValue }) => copyText(String(cellValue ?? '')),
  },
  {
    key: 'copy-row',
    label: t('ac.context.copy_row', '复制整行'),
    action: ({ row }) => copyBusinessRow(row),
  },
])

function failure(reason: unknown, fallback: string): string { return reason instanceof Error ? reason.message : fallback }
function showExportError(message: string): void {
  actionError.value = message
  ElMessage.error(message)
}
function exportStageFailure(reason: unknown, stage: string): string {
  if (
    reason instanceof ApiRequestError
    && (
      ['CONNECTION_RESET', 'BACKEND_CONNECTION_INTERRUPTED', 'BACKEND_RESTARTED'].includes(reason.code)
      || [502, 503, 504].includes(reason.status)
    )
  ) return `${stage}：Backend 当前不可用，请稍后重试。`
  return `${stage}：${failure(reason, '请稍后重试。')}`
}
function cleanIdentity(value: unknown): string { return String(value || '').trim() }
function validIpAddress(value: unknown): boolean {
  const parts = cleanIdentity(value).split('.')
  return parts.length === 4 && parts.every((part) => /^\d{1,3}$/.test(part) && Number(part) <= 255)
}
function businessRowKey(row: TracksideApBusinessRow): string {
  if (cleanIdentity(row.row_id)) return cleanIdentity(row.row_id)
  return [
    row.effective_station_id || row.station_id || row.site,
    row.device_name,
    row.interface_name,
    row.ap_mac || row.ap_uuid,
  ].map(cleanIdentity).join('|')
}
function excludedRowKey(row: TracksideApScopeExcluded): string { return cleanIdentity(row.item_id) }
function onlineResourceRowKey(row: TracksideApUnmatchedOnline): string { return cleanIdentity(row.item_id) }
function handleStationChange(): void { filters.page = 1; void loadRows() }
function stationPreferenceKey(siteId: string): string {
  return `netconsole:rail:trackside:export-stations:v1:${encodeURIComponent(siteId)}`
}
function readStationPreference(siteId: string): string[] {
  if (!siteId || typeof localStorage === 'undefined') return []
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(stationPreferenceKey(siteId)) || '[]')
    return Array.isArray(parsed) ? parsed.filter((item): item is string => typeof item === 'string').slice(0, 100) : []
  } catch { return [] }
}
function handleMultiStationChange(values: string[]): void {
  selectedStationNames.value = values
  selectedRows.value = []
  try { if (wpsSiteId.value) localStorage.setItem(stationPreferenceKey(wpsSiteId.value), JSON.stringify(values)) } catch { /* Selection remains active for this session. */ }
  handleStationChange()
}
function singleApUpdatePayload(row: TracksideApBusinessRow): TracksideApUpdateRequest | null {
  const apUuid = cleanIdentity(row.ap_uuid)
  if (apUuid) return { ap_uuid: apUuid }
  const apMac = cleanIdentity(row.ap_mac)
  if (apMac) return { ap_mac: apMac }
  return null
}
function hasApIdentity(row: TracksideApBusinessRow): boolean { return singleApUpdatePayload(row) !== null }
function emptyReasonLabel(value: string): string {
  const labels: Record<string, string> = {
    'trackside.empty.no_devices': '当前工作范围内没有可用的车站交换机。',
    'trackside.empty.no_interfaces': '当前车站交换机没有接口事实。',
    'trackside.empty.no_ap_interfaces': '已找到车站交换机，但未识别到候选 AP 端口。',
    'trackside.empty.no_optical_or_fit': '已找到候选 AP 端口，但暂未采集光衰或 FIT-AP 运行态。',
    'trackside.empty.no_lldp_or_fit': '已找到候选 AP 端口，但暂未采集 LLDP 或 FIT-AP 运行态。',
    'trackside.empty.no_fit_ap_optical': '已发现候选 AP 端口，暂未关联 AP 光衰资料。',
    'trackside.empty.no_fit_ap_resource': '已发现候选 AP 端口，部分端口尚未关联 AP 运行态资料。',
    'trackside.empty.no_rows': '已发现候选 AP 端口，部分端口尚未关联 AP 运行态资料。',
  }
  if (labels[value]) return labels[value]
  if (value.startsWith('trackside.')) return '暂无轨旁 AP 业务数据'
  return value || '暂无轨旁 AP 业务数据'
}
type DataAvailability = 'loaded' | 'partial' | 'failed' | 'unloaded'
function dataAvailability(sources: string[]): DataAvailability {
  if (!page.value) return 'unloaded'
  const statuses = page.value.source_statuses
  if (!statuses) return 'loaded'
  const values = sources.map((source) => statuses[source]).filter(Boolean)
  if (values.includes('failed')) return 'failed'
  if (values.includes('partial')) return 'partial'
  return 'loaded'
}
function metricValue(value: number | undefined, sources: string[]): string | number {
  const availability = dataAvailability(sources)
  if (availability === 'unloaded') return '—'
  if (availability === 'failed') return '加载失败'
  if (availability === 'partial') return '部分可用'
  return Number(value ?? 0)
}
function formatOnlineRate(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : `${Number(value).toFixed(1)}%`
}
function onlineStatusLabel(row: TracksideApOnlineStatusRow): string {
  if (row.status === 'over_planned') return '超出规划'
  if (row.status === 'unplanned_online') return '存在未关联'
  if (row.status === 'planning_missing') return '规划缺失'
  if (row.offline_count > 0) return '存在离线'
  if ((row.optical_problem_count ?? 0) > 0) return '存在光衰问题'
  if (row.warning || row.count_anomaly) return '存在告警'
  return '正常'
}
function onlineStatusRowKey(row: TracksideApOnlineStatusRow): string {
  return row.station_id || row.station_name
}
function onlineStatusTagType(row: TracksideApOnlineStatusRow): 'success' | 'warning' | 'danger' | 'info' {
  if (row.status === 'over_planned' || row.status === 'unplanned_online') return 'danger'
  if (row.status === 'planning_missing' || row.warning || row.offline_count > 0 || row.count_anomaly || (row.optical_problem_count ?? 0) > 0) return 'warning'
  return 'success'
}
function onlineStatusRowClass({ row }: { row: TracksideApOnlineStatusRow }): string {
  if (row.offline_count > 0 || row.status === 'over_planned' || row.status === 'unplanned_online') return 'online-status-row-alert'
  if (row.warning || row.count_anomaly) return 'online-status-row-warning'
  if ((row.optical_problem_count ?? 0) > 0) return 'online-status-row-optical'
  return row.planned_ap_count > 0 && row.actual_online_count >= row.planned_ap_count
    ? 'online-status-row-normal'
    : ''
}
function cancelProjectionReads(): void {
  loadGeneration += 1
  onlineStatusGeneration += 1
  rowsController?.abort()
  onlineStatusController?.abort()
  rowsController = onlineStatusController = undefined
  initialLoading.value = refreshing.value = onlineStatusLoading.value = false
}

async function loadOnlineStatus(force = false): Promise<void> {
  if (!pageActive.value || siteSwitchPending || (!force && (onlineStatusLoading.value || onlineStatus.value))) return
  const generation = ++onlineStatusGeneration
  onlineStatusController?.abort()
  const controller = onlineStatusController = new AbortController()
  onlineStatusLoading.value = true
  onlineStatusError.value = ''
  try {
    const requestSite = wpsSiteId.value || (await getActiveSite(controller.signal)).site_id
    if (!requestSite || controller.signal.aborted || generation !== onlineStatusGeneration) return
    const result = await getTracksideApOnlineStatus('', requestSite, controller.signal)
    if (!controller.signal.aborted && generation === onlineStatusGeneration) {
      onlineStatus.value = result
    }
  } catch (reason) {
    if (!controller.signal.aborted && generation === onlineStatusGeneration) {
      if (reason instanceof ApiRequestError && reason.code === 'TRACKSIDE_AP_SITE_CHANGED') {
        showUnconfirmedTracksideSite()
      } else {
        onlineStatusError.value = failure(reason, 'AP 上线情况加载失败')
      }
    }
  } finally {
    if (onlineStatusController === controller) {
      onlineStatusController = undefined
      onlineStatusLoading.value = false
    }
  }
}
function openOnlineStatusDialog(): void {
  onlineStatusVisible.value = true
  void loadOnlineStatus()
}
async function loadRows(reset = false, forceNewRevision = false): Promise<boolean> {
  if (!pageActive.value || siteSwitchPending) return false
  if (reset) filters.page = 1
  const generation = ++loadGeneration
  rowsController?.abort()
  const controller = rowsController = new AbortController()
  const selectedStation = cleanIdentity(filters.station)
  const firstLoad = page.value === null
  if (firstLoad) initialLoading.value = true
  else refreshing.value = true
  loadError.value = ''
  let succeeded = false
  let restoredSavedStations = false
  try {
    const requestSiteId = wpsSiteId.value || page.value?.site_id || (await getActiveSite(controller.signal)).site_id
    if (!requestSiteId || controller.signal.aborted || generation !== loadGeneration) return false
    const expectedRevision = !forceNewRevision ? cleanIdentity(page.value?.business_revision || '') : ''
    const nextPage = await listTracksideApBusiness({
      ...filters,
      ...(selectedStationNames.value.length ? { stations: selectedStationNames.value } : {}),
      ...(expectedRevision ? { expected_revision: expectedRevision } : {}),
      expected_site: requestSiteId,
    }, controller.signal)
    if (!controller.signal.aborted && generation === loadGeneration && nextPage.site_id === requestSiteId) {
      if (page.value?.business_revision && page.value.business_revision !== nextPage.business_revision) {
        selectedRows.value = []
      }
      page.value = nextPage
      if (wpsSiteId.value !== nextPage.site_id) {
        wpsSiteId.value = nextPage.site_id
        selectedStationNames.value = readStationPreference(nextPage.site_id)
        restoredSavedStations = selectedStationNames.value.length > 0
        wpsTargets.value = []
        wpsConfigVisible.value = false
        void loadWpsTargets(nextPage.site_id)
      }
      pageDirty.value = false
      pendingRefreshReason.value = ''
      lastLoadedAt.value = Date.now()
      succeeded = true
    }
  } catch (reason) {
    if (!controller.signal.aborted && generation === loadGeneration) {
      if (reason instanceof ApiRequestError && reason.code === 'TRACKSIDE_AP_SITE_CHANGED') {
        showUnconfirmedTracksideSite()
      } else if (reason instanceof ApiRequestError && reason.code === 'TRACKSIDE_AP_SNAPSHOT_STALE') {
        selectedRows.value = []
        filters.page = 1
        ElMessage.warning('轨旁 AP 数据已更新，正在重新加载第一页。')
        void loadRows(true, true)
      } else if (reason instanceof ApiRequestError && reason.code === 'TRACKSIDE_AP_SNAPSHOT_UNSTABLE') {
        loadError.value = '轨旁 AP 数据正在刷新，已保留当前表格，请稍后重试。'
      } else {
        loadError.value = page.value
          ? '部分数据不可用，已保留最后成功数据。'
          : failure(reason, '轨旁 AP 业务加载失败')
      }
    }
  } finally {
    if (rowsController === controller) {
      rowsController = undefined
      initialLoading.value = false
      refreshing.value = false
    }
  }
  if (succeeded && selectedStation && !(page.value?.station_options || []).includes(selectedStation)) {
    filters.station = ''
    filters.page = 1
    void loadRows(true)
  }
  if (succeeded && restoredSavedStations) {
    void loadRows(true)
  }
  if (succeeded && selectedStationNames.value.some((station) => !(page.value?.station_options || []).includes(station))) {
    handleMultiStationChange(selectedStationNames.value.filter((station) => (page.value?.station_options || []).includes(station)))
  }
  return succeeded
}

interface BusinessProjectionRefreshOptions {
  reset?: boolean
  forceNewRevision?: boolean
}

async function refreshBusinessProjection(options: BusinessProjectionRefreshOptions = {}): Promise<void> {
  const { reset = false, forceNewRevision = true } = options
  if (!pageActive.value || siteSwitchPending) return
  await Promise.all([
    loadRows(reset, forceNewRevision),
    loadOnlineStatus(true),
  ])
}

function tableScrollElement(): HTMLElement | null {
  const host = businessTableHost.value
  return host?.querySelector<HTMLElement>('.el-table__body-wrapper .el-scrollbar__wrap')
    || host?.querySelector<HTMLElement>('.el-table__body-wrapper')
    || host?.querySelector<HTMLElement>('.nc-data-table__scroll')
    || null
}

function saveTableScroll(): void {
  const element = tableScrollElement()
  if (!element) return
  savedTableScroll.top = element.scrollTop
  savedTableScroll.left = element.scrollLeft
}

async function restoreTableScroll(): Promise<void> {
  await nextTick()
  const element = tableScrollElement()
  if (!element) return
  element.scrollTop = savedTableScroll.top
  element.scrollLeft = savedTableScroll.left
}

function markPageDirty(reason: string): void {
  pageDirty.value = true
  pendingRefreshReason.value = reason
}

async function openDeviceExternalTerminal(deviceUuid: string): Promise<void> {
  const target = cleanIdentity(deviceUuid)
  if (!target || !desktopHost.value || !deviceTerminalFeatureEnabled.value) return
  try {
    const preflight = await terminalLauncher.preflightDeviceTerminalTargets([target])
    if (!preflight) return
    if (!preflight.launchableDevices.length) {
      terminalLauncher.showPreflightSkipped(preflight.skippedDevices)
      return
    }
    const result = await terminalLauncher.launchDeviceTerminalTargets(
      preflight.launchableDevices,
      preflight.terminalType,
    )
    if (result) {
      terminalLauncher.showLaunchResult(result)
    }
  } catch (reason) {
    ElMessage.error(failure(reason, '打开外部终端失败'))
  }
}

async function openFitApExternalTerminal(row: TracksideApBusinessRow): Promise<void> {
  if (!desktopHost.value || !fitApTerminalFeatureEnabled.value || !row.ap_terminal_available) return
  await terminalLauncher.requestFitApTerminal({
    acId: row.ap_terminal_ac_id || '',
    apId: row.ap_terminal_ap_id || '',
  })
}

async function copyText(value: string): Promise<void> {
  const result = await getPlatformAdapter().writeClipboardText(value)
  if (!result.success) {
    ElMessage.error(result.error || t('common.copy_failed', '复制失败'))
    return
  }
  ElMessage.success(t('common.copied', '已复制'))
}

async function copyNativePage(): Promise<void> {
  const page = nativePage.value
  const scope = nativeScope.value
  if (!scope || nativeLoading.value || !page || !nativeVisibleRows.value.length
    || String(page.site_id) !== scope.siteId || page.launch_id !== scope.launchId) return
  await copyText(tracksideApPageTsv(nativeVisibleRows.value))
}

async function copyBusinessRow(row: TracksideApBusinessRow): Promise<void> {
  await copyText([
    row.site,
    row.device_name,
    row.interface_name,
    row.ap_mac,
    row.ap_name,
    displayTracksideValue(row.switch_rx_power),
    displayTracksideValue(row.ap_rx_power),
    row.updated_at,
  ].join('\t'))
}

async function startTask(factory: () => Promise<TracksideApTask>, fallback: string, scopeKey: string): Promise<void> {
  if (siteSwitchPending || pendingScopeKey.value === scopeKey) return
  const generation = siteGeneration.value
  pendingScopeKey.value = scopeKey
  taskSubmitting.value = true
  actionError.value = ''
  try {
    const started = await factory()
    if (generation !== siteGeneration.value) return
    currentTaskId.value = started.task_id
    terminalTaskRefreshes.delete(started.task_id)
    await taskStore.refresh()
  } catch (reason) {
    if (generation === siteGeneration.value) actionError.value = failure(reason, fallback)
  } finally {
    if (generation === siteGeneration.value) {
      taskSubmitting.value = false
      pendingScopeKey.value = ''
    }
  }
}

function selectedUpdateConcurrency(): number {
  const value = Number(selectedConcurrency.value)
  return concurrencyOptions.includes(value) ? value : 20
}

async function loadConcurrency(): Promise<void> {
  const generation = siteGeneration.value
  try {
    const result = await getTracksideApConcurrency()
    const value = Number(result.concurrency)
    if (generation === siteGeneration.value && concurrencyOptions.includes(value)) selectedConcurrency.value = value
  } catch {
    if (generation === siteGeneration.value) selectedConcurrency.value = 20
  }
}

async function saveConcurrency(value: unknown): Promise<void> {
  const next = Number(value)
  if (!concurrencyOptions.includes(next)) {
    selectedConcurrency.value = 20
    return
  }
  const previous = selectedConcurrency.value
  selectedConcurrency.value = next
  try {
    const result = await saveTracksideApConcurrency(next)
    const saved = Number(result.concurrency)
    selectedConcurrency.value = concurrencyOptions.includes(saved) ? saved : next
  } catch (reason) {
    selectedConcurrency.value = previous
    actionError.value = failure(reason, '轨旁 AP 并发配置保存失败')
  }
}

function updatePayload(payload: TracksideApUpdateRequest = {}): TracksideApUpdateRequest {
  return { ...payload, concurrency: selectedUpdateConcurrency() }
}

function updateAll(): void { void startTask(() => startTracksideApUpdate(updatePayload()), '轨旁 AP 光衰更新启动失败', 'update:all') }
function updateStation(row: TracksideApBusinessRow): void { void startTask(() => startTracksideApUpdate(updatePayload({ station: row.site })), '站点更新启动失败', `update:station:${row.site}`) }
function updateAp(row: TracksideApBusinessRow): void {
  const payload = singleApUpdatePayload(row)
  if (!payload) { actionError.value = '缺少 AP 身份，无法定向更新'; return }
  const target = cleanIdentity(row.ap_mac) || cleanIdentity(row.ap_uuid)
  const scopeValue = payload.ap_uuid || payload.ap_mac || target
  void startTask(
    () => startTracksideApUpdate(updatePayload(payload)),
    'AP 更新启动失败',
    `update:ap:${scopeValue}`,
  )
}
async function exportBusiness(): Promise<void> {
  const scopeKey = 'export:business'
  if (pendingScopeKey.value === scopeKey) return
  pendingScopeKey.value = scopeKey
  taskSubmitting.value = true
  actionError.value = ''
  let exportSubmissionStarted = false
  try {
    let proposal
    try {
      proposal = await getTracksideApBusinessExportProposal()
    } catch (reason) {
      showExportError(exportStageFailure(reason, '导出准备失败'))
      return
    }
    const result = await userSelectedExport.submitExportAfterDestinationSelected({
      action: 'rail.trackside_business',
      suggestedName: proposal.suggested_name,
      submit: () => {
        exportSubmissionStarted = true
        return startTracksideApBusinessExport({
          generated_at: proposal.generated_at,
          suggested_name: proposal.suggested_name,
          expected_revision: page.value?.business_revision || '',
          station: filters.station,
          ...(selectedStationNames.value.length ? { stations: selectedStationNames.value } : {}),
          query: filters.query,
          selected_row_ids: selectedRows.value
            .map((row) => row.row_id)
            .filter((value): value is string => Boolean(value)),
        })
      },
    })
    if (result.status === 'cancelled') return
    currentTaskId.value = result.task.task_id
    await taskStore.refresh()
  } catch (reason) {
    if (reason instanceof ApiRequestError && reason.code === 'TRACKSIDE_AP_SNAPSHOT_STALE') {
      showExportError('轨旁 AP 数据已更新，请在刷新后重新导出。')
      selectedRows.value = []
      filters.page = 1
      void loadRows(true, true)
    } else if (reason instanceof ApiRequestError && reason.code === 'TRACKSIDE_AP_EXPORT_SELECTION_STALE') {
      showExportError('所选轨旁 AP 行已变化，请刷新后重新选择。')
      selectedRows.value = []
    } else if (reason instanceof ApiRequestError && reason.code === 'TRACKSIDE_AP_SNAPSHOT_UNSTABLE') {
      showExportError('轨旁 AP 数据正在刷新，请稍后重试导出。')
    } else {
      showExportError(exportStageFailure(
        reason,
        exportSubmissionStarted ? '创建导出任务失败' : '选择保存位置失败',
      ))
    }
  } finally {
    taskSubmitting.value = false
    pendingScopeKey.value = ''
  }
}

async function loadWpsTargets(siteId = wpsSiteId.value): Promise<void> {
  if (!wpsSyncFeatureEnabled.value) return
  const requestGeneration = ++wpsRequestGeneration
  const requestSiteId = siteId
  if (!requestSiteId) {
    wpsTargets.value = []
    return
  }
  try {
    const targets = await listTracksideWpsTargets(requestSiteId)
    if (
      requestGeneration !== wpsRequestGeneration
      || wpsSiteId.value !== requestSiteId
      || targets.some((target) => target.site_id !== requestSiteId)
    ) return
    wpsTargets.value = targets
  } catch {
    if (requestGeneration === wpsRequestGeneration && wpsSiteId.value === requestSiteId) {
      wpsTargets.value = []
    }
  }
}

async function prepareWpsSync(): Promise<{ expectedRevision: string; initializeBinding: boolean } | null> {
  if (!wpsSyncFeatureEnabled.value || !page.value?.business_revision) return null
  let target = wpsDocumentTarget.value
  if (!target) {
    actionError.value = 'WPS 云文档连接尚未初始化，请打开“配置云文档”'
    wpsConfigVisible.value = true
    return null
  }
  if (!target.enabled) {
    actionError.value = '云文档同步未启用，请先在“配置云文档”中启用'
    wpsConfigVisible.value = true
    return null
  }
  if (target.binding_status === 'UNKNOWN') {
    try {
      await testTracksideWpsTarget(target.target_code)
      await loadWpsTargets()
      target = wpsDocumentTarget.value
    } catch (reason) {
      actionError.value = failure(reason, 'WPS 文档连接状态未知，请先完成连接测试')
      wpsConfigVisible.value = true
      return null
    }
  }
  if (!target || target.runtime_capability !== 'VERIFIED') {
    actionError.value = 'WPS 运行时写入能力尚未验证；请先在“配置云文档”执行测试写入能力。'
    wpsConfigVisible.value = true
    return null
  }
  if (!target.enabled) {
    actionError.value = '云文档同步未启用，请先在“配置云文档”中启用'
    wpsConfigVisible.value = true
    return null
  }
  if (!target.document_open_url || !target.webhook_url) {
    actionError.value = 'WPS 在线文档连接或 webhook 尚未配置，请先完成连接配置'
    wpsConfigVisible.value = true
    return null
  }
  if (!target.token_configured) {
    actionError.value = 'WPS 脚本令牌尚未配置，请先在“配置云文档”中保存令牌'
    wpsConfigVisible.value = true
    return null
  }
  if (target.binding_status === 'LEGACY_BINDING_ID_MISMATCH') {
    actionError.value = 'WPS 文档仍使用旧版绑定标识，请先在“配置云文档”中升级绑定标识。'
    wpsConfigVisible.value = true
    return null
  }
  try {
    await ElMessageBox.confirm(
      `当前局点：${page.value.site_id}\n业务：轨旁 AP 业务\n车站：${selectedStationNames.value.length ? selectedStationNames.value.join('、') : '全部车站'}\nrevision：${page.value.business_revision}\n云文档：${target.target_name}\nAP 上线情况概览将新增历史批次，旧历史不会删除。`,
      '确认同步云文档',
      { type: 'warning', confirmButtonText: '开始同步', cancelButtonText: '取消' },
    )
  } catch {
    return null
  }
  let initializeBinding = false
  if (target.binding_status === 'UNBOUND') {
    try {
      await ElMessageBox.confirm(
        `当前云文档尚未绑定，将绑定到局点 ${page.value.site_id} 的轨旁 AP 业务。绑定后其他局点请求将被拒绝。`,
        '确认首次绑定',
        { type: 'warning', confirmButtonText: '确认绑定并同步', cancelButtonText: '取消' },
      )
      initializeBinding = true
    } catch {
      return null
    }
  }
  if (target.binding_status === 'UNKNOWN') {
    actionError.value = 'WPS 文档绑定状态仍然未知，请在“配置云文档”中检查连接测试结果。'
    wpsConfigVisible.value = true
    return null
  }
  if (target.binding_status === 'MISMATCH') {
    actionError.value = 'WPS 文档已绑定到其他局点或业务，当前同步已阻止。'
    wpsConfigVisible.value = true
    return null
  }
  return { expectedRevision: page.value.business_revision, initializeBinding }
}

async function submitWpsSyncTask(prepared: { expectedRevision: string; initializeBinding: boolean }): Promise<TracksideApTask> {
  const generation = siteGeneration.value
  const task = await syncTracksideWpsDocument({
    expected_revision: prepared.expectedRevision,
    initialize_binding: prepared.initializeBinding,
    ...(selectedStationNames.value.length ? { stations: selectedStationNames.value } : {}),
  })
  if (generation !== siteGeneration.value) return task
  wpsSyncTaskId.value = task.task_id
  currentTaskId.value = task.task_id
  terminalTaskRefreshes.delete(task.task_id)
  await taskStore.refresh()
  return task
}

function isTerminalTaskStatus(status: string): boolean {
  return ['SUCCESS', 'COMPLETED', 'FAILED', 'CANCELLED'].includes(String(status || '').toUpperCase())
}

function isSuccessfulTask(task: TracksideApTask): boolean {
  const taskStatus = String(task.status || '').toUpperCase()
  const resultStatus = String(task.result_summary?.status || '').toUpperCase()
  return ['SUCCESS', 'COMPLETED'].includes(taskStatus)
    && !['FAILED', 'CANCELLED'].includes(resultStatus)
}

function taskFailureDetail(task: TracksideApTask): string {
  return String(
    task.error_message
    || task.result_summary?.error_message
    || task.message
    || task.result_summary?.message
    || `任务状态：${task.status}`,
  )
}

type TracksideTaskLookup = (taskId: string) => Promise<TracksideApTask>

async function waitForTracksideTask(
  started: TracksideApTask,
  lookup: TracksideTaskLookup,
  expectedAction: string,
  phase: string,
  signal: AbortSignal,
): Promise<TracksideApTask> {
  const validateTask = (task: TracksideApTask): TracksideApTask => {
    if (task.task_id !== started.task_id || (task.action && task.action !== expectedAction)) {
      throw new Error(`${phase}任务标识不匹配：请求 ${started.task_id}，返回 ${task.task_id}/${task.action}`)
    }
    return task
  }
  if (isTerminalTaskStatus(started.status)) return validateTask(started)
  try {
    await taskStore.waitForTaskTerminal(started.task_id, expectedAction, signal)
    return validateTask(await lookup(started.task_id))
  } catch (reason) {
    console.error('TRACKSIDE_TASK_LOOKUP_FAILED', {
      phase,
      requested_task_id: started.task_id,
      requested_task_type: expectedAction,
      lookup_endpoint: '/api/rail-transit/trackside-ap-business/tasks/{task_id}',
      known_task_ids: taskStore.tasks.map((item) => `${item.id}:${item.type}`),
      error: reason instanceof Error ? reason.message : String(reason || '未知错误'),
    })
    throw reason
  }
}

function waitForOpticalTask(task: TracksideApTask, signal: AbortSignal): Promise<TracksideApTask> {
  return waitForTracksideTask(task, getTracksideApTask, 'trackside_ap_optical_update', 'OPTICAL_UPDATE', signal)
}

function waitForWpsSyncTask(task: TracksideApTask, signal: AbortSignal): Promise<TracksideApTask> {
  return waitForTracksideTask(task, getTracksideApWpsTask, 'trackside_ap_wps_sync', 'WPS_SYNC', signal)
}

async function syncWpsDocument(): Promise<void> {
  if (wpsSyncing.value || wpsTaskRunning.value || updatingAndSyncing.value) return
  const generation = siteGeneration.value
  const prepared = await prepareWpsSync()
  if (!prepared || generation !== siteGeneration.value) return
  wpsSyncing.value = true
  actionError.value = ''
  try {
    await submitWpsSyncTask(prepared)
    if (generation !== siteGeneration.value) return
    ElMessage.info('WPS 云文档同步任务已提交，可在任务中心查看结果')
    await loadWpsTargets()
  } catch (reason) {
    if (generation === siteGeneration.value) actionError.value = failure(reason, 'WPS 云文档同步失败')
  } finally {
    if (generation === siteGeneration.value) wpsSyncing.value = false
  }
}

async function updateAndSync(): Promise<void> {
  if (
    updatingAndSyncing.value
    || updateTaskRunning.value
    || wpsTaskRunning.value
    || !updateFeatureEnabled.value
  ) return
  const generation = siteGeneration.value
  const isCurrentSite = () => generation === siteGeneration.value
  const waitController = new AbortController()
  const stopWaitOnSiteChange = watch(siteGeneration, () => waitController.abort(), { flush: 'sync' })
  updatingAndSyncing.value = true
  actionError.value = ''
  try {
    const opticalTask = await startTracksideApUpdate(updatePayload())
    if (!isCurrentSite()) return
    opticalUpdateTaskId.value = opticalTask.task_id
    currentTaskId.value = opticalTask.task_id
    console.info('TRACKSIDE_UPDATE_AND_SYNC', {
      phase: 'OPTICAL_UPDATE',
      task_id: opticalTask.task_id,
      status: opticalTask.status,
    })
    terminalTaskRefreshes.delete(opticalTask.task_id)
    await taskStore.refresh()
    if (!isCurrentSite()) return
    const updateDone = await waitForOpticalTask(opticalTask, waitController.signal)
    if (!isCurrentSite()) return
    await taskStore.refresh()
    if (!isCurrentSite()) return
    console.info('TRACKSIDE_UPDATE_AND_SYNC', {
      phase: 'OPTICAL_UPDATE',
      task_id: opticalTask.task_id,
      status: updateDone.status,
    })
    const updateStatus = String(updateDone.status || '').toUpperCase()
    const updateResultStatus = String(updateDone.result_summary?.status || '').toUpperCase()
    if (updateStatus === 'CANCELLED' || updateResultStatus === 'CANCELLED') {
      actionError.value = '光衰更新已取消，未执行云文档同步'
      return
    }
    if (updateResultStatus === 'NO_TARGET') {
      actionError.value = '未找到光衰采集目标，未执行云文档同步'
      return
    }
    if (!isSuccessfulTask(updateDone)) {
      actionError.value = `光衰更新失败，未执行云文档同步：${taskFailureDetail(updateDone)}`
      return
    }
    const previousRevision = page.value?.business_revision || ''
    await refreshBusinessProjection({ forceNewRevision: true })
    if (!isCurrentSite()) return
    console.info('TRACKSIDE_UPDATE_AND_SYNC', {
      phase: 'BUSINESS_REFRESH',
      previous_revision: previousRevision,
      latest_revision: page.value?.business_revision || '',
    })
    const prepared = await prepareWpsSync()
    if (!prepared || !isCurrentSite()) return
    wpsSyncing.value = true
    const wpsTask = await submitWpsSyncTask(prepared)
    if (!isCurrentSite()) return
    console.info('TRACKSIDE_UPDATE_AND_SYNC', {
      phase: 'WPS_SYNC',
      task_id: wpsTask.task_id,
      expected_revision: prepared.expectedRevision,
      status: wpsTask.status,
    })
    const syncDone = await waitForWpsSyncTask(wpsTask, waitController.signal)
    if (!isCurrentSite()) return
    await taskStore.refresh()
    if (!isCurrentSite()) return
    if (!isSuccessfulTask(syncDone)) {
      actionError.value = `光衰更新成功，但云文档同步失败：${taskFailureDetail(syncDone)}`
      return
    }
    await loadWpsTargets()
    if (!isCurrentSite()) return
    ElMessage.success(
      updateResultStatus === 'PARTIAL_SUCCESS'
        ? '光衰更新部分成功，云文档同步完成'
        : '光衰更新并同步完成',
    )
  } catch (reason) {
    if (isCurrentSite()) actionError.value = failure(reason, '更新光衰并同步失败')
  } finally {
    stopWaitOnSiteChange()
    if (isCurrentSite()) {
      wpsSyncing.value = false
      updatingAndSyncing.value = false
    }
  }
}

async function openWpsDocument(): Promise<void> {
  const target = wpsDocumentTarget.value
  if (target?.document_open_url) {
    const result = await openWpsDocumentUrl(target.document_open_url)
    if (!result.success) actionError.value = result.error || '系统浏览器打开失败'
    return
  }
  actionError.value = '在线文档连接尚未配置，请先打开“配置云文档”'
  wpsConfigVisible.value = true
}

async function openWpsConfiguration(): Promise<void> {
  await loadWpsTargets()
  wpsConfigVisible.value = true
}

type TracksideMoreAction = 'update-and-sync' | 'export' | 'sync-wps' | 'open-wps' | 'configure-wps'

function handleMoreAction(command: TracksideMoreAction): void {
  if (command === 'update-and-sync') void updateAndSync()
  else if (command === 'export') void exportBusiness()
  else if (command === 'sync-wps') void syncWpsDocument()
  else if (command === 'open-wps') void openWpsDocument()
  else if (command === 'configure-wps') void openWpsConfiguration()
}

function handleWpsTargetsUpdated(targets: WpsTracksideTarget[]): void {
  if (targets.every((target) => target.site_id === wpsSiteId.value)) {
    wpsTargets.value = targets
  }
}

function exportTimestamp(now = new Date()): string {
  const part = (value: number) => String(value).padStart(2, '0')
  return `${now.getFullYear()}${part(now.getMonth() + 1)}${part(now.getDate())}_${part(now.getHours())}${part(now.getMinutes())}${part(now.getSeconds())}`
}

watch(
  () => tracksideTasks.value.map((item) => `${item.id}:${item.type}:${item.status}`),
  () => {
    if (nativeMode.value || !taskObservationReady) return
    const newlyCompleted = tracksideTasks.value.filter((item) => (
      businessProjectionTaskTypes.has(item.type)
      && !activeStates.has(item.status)
      && !terminalTaskRefreshes.has(item.id)
    ))
    if (!newlyCompleted.length) return
    for (const item of newlyCompleted) terminalTaskRefreshes.add(item.id)
    if (newlyCompleted.some((item) => item.type === 'trackside_ap_wps_sync')) void loadWpsTargets()
    if (pageActive.value) void refreshBusinessProjection({ forceNewRevision: true })
    else markPageDirty('轨旁 AP 业务相关任务已完成')
  },
)

function resetTracksideSite(committedSite = ''): void {
  cancelProjectionReads()
  siteGeneration.value += 1
  wpsRequestGeneration += 1
  wpsSiteId.value = committedSite
  wpsTargets.value = []
  wpsConfigVisible.value = false
  page.value = null
  onlineStatus.value = null
  onlineStatusError.value = ''
  onlineStatusVisible.value = false
  loadError.value = ''
  actionError.value = ''
  pageDirty.value = false
  pendingRefreshReason.value = ''
  lastLoadedAt.value = 0
  filters.station = ''
  selectedStationNames.value = readStationPreference(committedSite)
  filters.page = 1
  savedTableScroll.top = 0
  savedTableScroll.left = 0
  selectedRows.value = []
  engineeringRow.value = undefined
  engineeringVisible.value = false
  issueTarget.value = undefined
  currentTaskId.value = opticalUpdateTaskId.value = wpsSyncTaskId.value = ''
  taskSubmitting.value = false
  wpsSyncing.value = updatingAndSyncing.value = false
  pendingScopeKey.value = ''
  terminalTaskRefreshes.clear()
  taskObservationReady = false
}

function showUnconfirmedTracksideSite(): void {
  resetTracksideSite()
  taskObservationReady = true
  loadError.value = '当前局点已切换，请重新刷新轨旁 AP。'
}

function handleBeforeSiteSwitch(): void {
  if (nativeMode.value) { invalidateNative(true); return }
  siteSwitchPending = true
  resetTracksideSite()
}

function handleOpticalThresholdChanged(): void {
  if (nativeMode.value) return
  if (pageActive.value) void refreshBusinessProjection({ forceNewRevision: true })
  else markPageDirty('光衰告警阈值已更新')
}

function resumeTracksideSite(committedSite = ''): void {
  siteSwitchPending = false
  resetTracksideSite(committedSite)
  if (!pageActive.value) return
  const generation = siteGeneration.value
  void Promise.all([refreshBusinessProjection({ forceNewRevision: true }), taskStore.refresh(), loadConcurrency()])
    .then(() => observeCurrentTasks(generation))
  if (committedSite) void loadWpsTargets(committedSite)
}

function handleSiteContextChanged(event: Event): void {
  if (nativeMode.value) return
  resumeTracksideSite((event as CustomEvent<SiteContextChangedDetail | undefined>).detail?.siteId || '')
}

function handleSiteSwitchMetadata(event: Event): void {
  if (nativeMode.value) return
  if ((event as CustomEvent<SiteSwitchMetadataDetail>).detail?.state !== 'rollback' || !siteSwitchPending) return
  // The proposed target was never authoritative. Reload whichever site the
  // Backend reports after rollback, even if this KeepAlive component survived.
  resumeTracksideSite()
}

onActivated(() => {
  pageActive.value = true
  if (!pageMounted) return
  if (nativeMode.value) {
    if (!nativePage.value && !nativeRowsController) reloadNativeScope(false)
    return
  }
  void restoreTableScroll()
  if (initialLoading.value) return
  if (!page.value) {
    void refreshBusinessProjection({ forceNewRevision: true })
    return
  }
  if (pageDirty.value || Date.now() - lastLoadedAt.value > BUSINESS_PAGE_STALE_MS) {
    void refreshBusinessProjection({ forceNewRevision: true })
  }
})

onDeactivated(() => {
  pageActive.value = false
  if (nativeMode.value) { invalidateNative(); return }
  if (rowsController || onlineStatusController) markPageDirty('轨旁 AP 查询已取消')
  cancelProjectionReads()
  saveTableScroll()
})

function observeCurrentTasks(generation: number): void {
  if (generation !== siteGeneration.value || !pageMounted) return
  currentTaskId.value = tracksideTasks.value.find(
    (item) => businessTaskTypes.has(item.type) && activeStates.has(item.status),
  )?.id || ''
  for (const item of tracksideTasks.value) {
    if (businessProjectionTaskTypes.has(item.type) && !activeStates.has(item.status)) {
      terminalTaskRefreshes.add(item.id)
    }
  }
  taskObservationReady = true
}

onMounted(() => {
  pageMounted = true
  window.addEventListener('focus', refreshNativeAfterMenu)
  removeNativeRuntimeListener = onPlatformRuntimeStatusChanged((status) => {
    if (getRuntimeConfig().integerPersistentReadOnly || siteContextMode.value === 'v2-product') nativeProductSeen.value = true
    nativeRuntimeAvailable.value = status.state === 'ready'
    nativeRuntimeRevision.value += 1
  })
  if (nativeMode.value) { reloadNativeScope(); return }
  window.addEventListener(BEFORE_SITE_SWITCH_EVENT, handleBeforeSiteSwitch)
  window.addEventListener(SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
  window.addEventListener(SITE_SWITCH_METADATA_EVENT, handleSiteSwitchMetadata)
  window.addEventListener(OPTICAL_ALARM_THRESHOLD_CHANGED, handleOpticalThresholdChanged)
  const generation = siteGeneration.value
  void Promise.all([
    refreshBusinessProjection({ forceNewRevision: true }),
    loadConcurrency(),
    taskStore.refresh(),
  ]).then(() => observeCurrentTasks(generation))
})

onBeforeUnmount(() => {
  removeNativeRuntimeListener?.()
  window.removeEventListener('focus', refreshNativeAfterMenu)
  invalidateNative()
  window.removeEventListener(BEFORE_SITE_SWITCH_EVENT, handleBeforeSiteSwitch)
  window.removeEventListener(SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
  window.removeEventListener(SITE_SWITCH_METADATA_EVENT, handleSiteSwitchMetadata)
  window.removeEventListener(OPTICAL_ALARM_THRESHOLD_CHANGED, handleOpticalThresholdChanged)
  pageMounted = false
  siteGeneration.value += 1
  wpsRequestGeneration += 1
  cancelProjectionReads()
})
</script>

<template>
  <section v-if="nativeMode" class="trackside-page" data-testid="native-trackside-workspace">
    <header class="page-heading">
      <h1>轨旁 AP 业务</h1>
      <div class="actions">
        <el-button :loading="nativeLoading" :disabled="!nativeScope" @click="refreshNativeAfterMenu">刷新</el-button>
        <el-button type="primary" :loading="nativeGroupBusy" :disabled="!nativeWholeGroupCanPreview"
          :title="!nativeOpticalParentAvailable ? '当前运行时未开放 V2 统一采集' : !nativeExactGroup ? '请先选择并查询已登记组织或车站' : '核对已应用组织及管理地址角色，确认后才开始采集'"
          @click="openNativeWholeGroupPreview">更新全部光衰</el-button>
        <el-button v-if="nativeApprovedOpticalTargets.length === 1" type="primary"
          :disabled="nativeLoading || nativeCollectionBusy" @click="openApprovedOpticalTarget">定位本页已批准光衰目标</el-button>
      </div>
    </header>
    <section class="scope-summary">
      <span>包含已登记 FIT-AP 及已验证事实，不要求区间规划。交换机端口链路及收光为独立观测，不代表 AP 在线率。交换机厂商仅来自已确认设备档案，并非本次采集推断。</span>
      <span v-if="nativeRuntimeOptical">正常运行时可核对所选或整站 AP，统一使用各地址已保存的本机凭据；每个目标独立保存原始数据与事实。本次最多1000台。全新局点若尚未初始化本机采集身份，可在 Quick Ping 完成一次初始化；无需为每次采集准备外部文件。Excel 导出使用「文件」菜单。</span>
      <span v-else>在 AP 详情页对已批准目标执行单任务采集，Excel 导出使用「文件」菜单。返回后读取实际发布的数据；全站批量更新、工程编辑、实时在线统计和 WPS 同步仍不可用。</span>
    </section>
    <section class="kpi-strip" data-testid="native-trackside-inventory-summary">
      <div class="kpi-primary">
        <span class="kpi-item"><small>{{ nativeEvidenceFiltered ? '基础资料范围总数（非观测匹配数）' : '筛选资源总数' }}</small><strong>{{ nativeSummary?.inventory_count ?? '—' }}</strong></span>
        <span class="kpi-item"><small>已登记区间</small><strong>{{ nativeSummary?.planned_count ?? '—' }}</strong></span>
        <span class="kpi-item"><small>直属站点/场段</small><strong>{{ nativeSummary?.assigned_station_count ?? '—' }}</strong></span>
        <span class="kpi-item"><small>有 AC 关联</small><strong>{{ nativeSummary?.linked_ac_count ?? '—' }}</strong></span>
        <span class="kpi-item" title="完整 MAC 与当前来源代次核验后的 AC 最近一次状态，非实时在线率"><small>最近采集在线</small><strong>{{ nativeSummary?.last_reported_online_count ?? '—' }}</strong></span>
        <span class="kpi-item" title="仅计 AC 明确报告离线，未采集、失败或来源失效保留未知"><small>最近采集离线</small><strong>{{ nativeSummary?.last_reported_offline_count ?? '—' }}</strong></span>
        <span class="kpi-item"><small>状态未知</small><strong>{{ nativeSummary?.unknown_count ?? '—' }}</strong></span>
      </div>
      <small v-if="nativeSummaryError">资源统计暂不可读</small>
      <small v-else-if="nativeSummary?.status_facts === 'unavailable'">基础资料可读，状态事实暂不可读</small>
      <small v-else-if="nativeSummary?.newest_status_observed_at_ns"
        :title="nativeObservationHint('最早状态采样', nativeSummary.oldest_status_observed_at_ns ?? null) + '；' + nativeObservationHint('最新状态采样', nativeSummary.newest_status_observed_at_ns)">
        最近一次采集状态 · 最新采样 {{ nativeTime(nativeSummary.newest_status_observed_at_ns) }} · 规划目标及完成率未知
      </small>
      <small v-else>基础资料统计，不代表在线率</small>
    </section>
    <el-alert v-if="!nativeScope" title="当前局点尚未就绪，暂不能查询轨旁 AP。" type="warning" :closable="false" show-icon />
    <el-alert v-else-if="nativeError" :title="nativeError" type="error" :closable="false" show-icon />
    <el-alert v-if="nativePage?.facts_status === 'unavailable'" title="当前动态事实不可用，仅显示基础资料；未知值不代表设备离线或光衰正常。" type="warning" :closable="false" show-icon />
    <section v-else-if="nativePage" class="diagnostic-summary">
      <strong class="diagnostic-title">关联诊断</strong>
      <span>已验证零邻居的交换机地址观测 {{ nativePage.verified_zero_switch_observations }} 条，不是 AP 离线数量。</span>
    </section>
    <section v-if="nativePage" class="diagnostic-summary" data-testid="native-trackside-page-evidence">
      <strong class="diagnostic-title">{{ nativePlanningFilter ? '本页资料与观测筛选结果（非全范围统计）' : nativeEvidenceFiltered ? '本页观测筛选结果（非全范围统计）' : '本页事实覆盖（其余页未核查）' }}</strong>
      <span v-if="nativeEvidenceFiltered && nativePage.scanned_count !== undefined">本次核查 {{ nativePage.scanned_count }} 个基础资料 AP，返回 {{ nativePage.items.length }} 条匹配；各页为当前独立快照。</span>
      <span v-for="(count, state) in nativeEvidenceCounts.optical" :key="`optical-${state}`">{{ TRACKSIDE_OPTICAL_EVIDENCE_LABELS[state] }} {{ count }}</span>
      <span v-for="(count, state) in nativeEvidenceCounts.association" :key="`association-${state}`">{{ TRACKSIDE_ASSOCIATION_EVIDENCE_LABELS[state] }} {{ count }}</span>
      <small>仅已返回资源的事实状态，不代表在线或光衰正常率。</small>
    </section>
    <div class="content-card">
      <div class="toolbar">
        <el-input v-model="nativeDraft.apName" maxlength="200" clearable placeholder="AP 名称（全局）" :disabled="!nativeScope" @keyup.enter="queryNative" />
        <el-select v-model="nativeDraft.station" filterable allow-create clearable default-first-option class="station-select" placeholder="全部站点" :disabled="!nativeScope">
          <el-option v-for="option in nativeStationOptions" :key="option.value" :label="option.label" :value="option.value" />
        </el-select>
        <el-checkbox v-if="nativeChosenOrganization" v-model="nativeDraft.includeDescendants">包含已登记子组织</el-checkbox>
        <el-button type="primary" :loading="nativeLoading" :disabled="!nativeScope" @click="queryNative">查询</el-button>
        <TracksideSiteOpticalHistory v-if="nativeScope" :site-id="nativeScope.siteId" :launch-id="nativeScope.launchId" />
        <el-alert v-if="nativeOrganizationNavigationError" :title="nativeOrganizationNavigationError" type="warning" :closable="false" />
        <span class="work-scope-filter-hint">按已登记直属组织筛选；包含子组织仅使用已登记父子关系，不按区间端点推断归属。</span>
        <span v-if="nativeStationsIncomplete" class="work-scope-filter-hint">组织列表可能未完整加载，也可输入站点完整名称（同名将全部匹配）。</span>
        <el-input v-model="nativeQueryDraft" maxlength="200" clearable placeholder="交换机、接口、MAC、AP 全局检索" :disabled="!nativeScope" @keyup.enter="queryNative" />
        <span class="work-scope-filter-hint">全局检索覆盖当前 V2 可核实的交换机、接口、MAC、AP 和站点字段。</span>
        <el-checkbox v-model="nativeOpticalAnomalyOnly" :disabled="!nativeScope || nativeLoading" @change="queryNativeEvidence">仅业务异常</el-checkbox>
        <el-select v-model="nativeOpticalFilter" clearable placeholder="AP 光衰观测（跨页）" :disabled="!nativeScope || nativeLoading" @change="queryNativeEvidence">
          <el-option v-for="(label, state) in TRACKSIDE_OPTICAL_EVIDENCE_LABELS" :key="state" :label="label" :value="state" />
        </el-select>
        <el-select v-model="nativeAssociationFilter" clearable placeholder="LLDP 关联（跨页）" :disabled="!nativeScope || nativeLoading" @change="queryNativeEvidence">
          <el-option v-for="(label, state) in TRACKSIDE_ASSOCIATION_EVIDENCE_LABELS" :key="state" :label="label" :value="state" />
        </el-select>
        <el-select v-model="nativePlanningFilter" clearable placeholder="区间资料（跨页）" aria-label="区间资料筛选" :disabled="!nativeScope || nativeLoading" @change="queryNativeEvidence">
          <el-option label="未登记区间" value="not_recorded" /><el-option label="已登记区间" value="segment_recorded" />
        </el-select>
      </div>
      <div class="business-table-host">
        <NcDataTable v-loading="nativeLoading" :key="nativeScopeKey" table-id="trackside-ap-business" route-key="/rail-transit/trackside-ap-business"
          :data="nativeVisibleRows" :columns="nativeColumns" :context-menu-items="nativeConsoleMenu" :row-key="nativeRowKey" class="business-table" height="100%" :empty-text="nativeLoading ? '正在查询…' : nativeError ? '未读取已核实结果' : nativePlanningFilter && nativePage ? '已核查范围无匹配资料状态' : nativeEvidenceFiltered && nativePage ? '已核查范围无匹配观测状态' : '当前范围暂无 AP 资源'">
          <template #cell-switch_rx_power="{ row }">
            <span :title="nativeObservationHint('交换机端口观测', row.switch_port_observed_at_ns ?? null)">{{ tracksideApDisplayValue(row, 'switch_rx_power') }}</span>
          </template>
          <template #cell-ap_rx_power="{ row }">
            <span :title="nativeObservationHint('AP 光衰观测', row.ap_optical_observed_at_ns)">{{ tracksideApDisplayValue(row, 'ap_rx_power') }}</span>
          </template>
          <template #cell-updated_at="{ row }">
            <span :title="'已显示观测中最新时间，不代表各项同时采集。' + nativeObservationHint('LLDP', row.lldp_observed_at_ns) + '；' + nativeObservationHint('交换机端口', row.switch_port_observed_at_ns ?? null) + '；' + nativeObservationHint('AP 光衰', row.ap_optical_observed_at_ns)">{{ nativeTime(row.updated_at) }}</span>
          </template>
          <template #cell-ap_name="{ row }">
            <el-checkbox :model-value="nativeSelectedApIds.has(String(row.fit_ap_id))"
              :aria-label="`选择 ${row.ap_name}`"
              :disabled="nativeSelectionBusy || nativeBatchBusy || nativeOpticalReviewBusy || (!nativeSelectedApIds.has(String(row.fit_ap_id)) && nativeSelectedApRows.length >= NATIVE_AP_SELECTION_LIMIT)"
              @update:model-value="toggleNativeSelectedAp(row, $event === true)" />
            <el-button link type="primary" @click="openNativeDetail(row)">{{ row.ap_name }}</el-button>
            <small v-if="row.organization" class="native-placement-detail">直属组织：{{ nativeOrganizationLabel(row.organization) }}</small>
            <small v-else-if="row.organization === null" class="native-placement-detail">未登记直属组织</small>
            <small v-if="row.planning_count !== undefined" class="native-placement-detail">{{ row.planning_count ? `已登记区间 ${row.planning_count} 条` : '未登记区间' }}</small>
          </template>
        </NcDataTable>
      </div>
      <section v-if="nativeExactGroup" ref="nativeGroupPanel" tabindex="-1" class="content-card" aria-label="整站 AP 采集范围">
        <div class="actions">
          <strong>整站范围核对</strong>
          <el-select v-model="nativeGroupRole" aria-label="整站管理地址角色" :disabled="nativeGroupBusy">
            <el-option label="主管理地址" value="PRIMARY" /><el-option label="备用管理地址" value="BACKUP" />
          </el-select>
          <el-button :loading="nativeGroupBusy" :disabled="nativeLoading || nativeBatchBusy || nativeOpticalReviewBusy" @click="previewNativeGroup">核对当前组织全部 AP</el-button>
        </div>
        <small>仅核对已应用组织（含所选子级范围及 AP 名称筛选），不以本页或当前光衰状态筛选代替整站。仅基础资料核对，不启动采集或生成授权。</small>
        <p v-if="nativeGroupError" role="alert">{{ nativeGroupError }}</p>
        <template v-if="nativeGroupPreview">
          <p role="status">{{ nativeGroupPreview.organization_name }} · {{ nativeGroupPreview.include_descendants ? '包含子级' : '直接归属' }} · 全部 {{ nativeGroupPreview.target_count }} 个 AP，基础资料齐备 {{ nativeGroupPreview.ready_count }} 个，待核对 {{ nativeGroupPreview.target_count - nativeGroupPreview.ready_count }} 个。</p>
          <div v-for="item in nativeGroupPageRows" :key="String(item.device_id)">
            {{ item.name }} · {{ item.organization_name }} · {{ item.address || '—' }} · {{ nativeGroupStateNames[item.state] }}
          </div>
          <el-button v-if="nativeOpticalParentAvailable" type="primary"
            :disabled="nativeBatchBusy || nativeCollectionBusy || !nativeGroupPreview.target_count || nativeGroupPreview.target_count !== nativeGroupPreview.ready_count || nativeGroupPreview.target_count > 1000"
            @click="runNativeWholeGroup">采集当前组织全部 AP 光衰</el-button>
          <small v-if="nativeGroupPreview.target_count > 1000">本次最多采集1000台，请缩小组织范围；不会静默截断。</small>
          <el-button :disabled="nativeGroupPage <= 1" @click="nativeGroupPage--">上一组</el-button>
          <el-button :disabled="nativeGroupPage * 40 >= nativeGroupPreview.target_count" @click="nativeGroupPage++">下一组</el-button>
        </template>
      </section>
      <section v-if="nativeSelectedApRows.length" class="content-card" aria-label="待采集 AP">
        <div class="actions">
          <strong>已选择 {{ nativeSelectedApRows.length }} 个 AP（最多 {{ NATIVE_AP_SELECTION_LIMIT }} 个，可跨页及站点筛选选择）</strong>
          <el-select v-model="nativeSelectionRole" placeholder="选择管理地址角色" :disabled="nativeSelectionBusy || nativeCollectionBusy || nativeBatchBusy || nativeOpticalReviewBusy">
            <el-option label="主管理地址" value="PRIMARY" />
            <el-option label="备用管理地址" value="BACKUP" />
          </el-select>
          <el-button :loading="nativeSelectionBusy" :disabled="nativeLoading || nativeBatchBusy || nativeOpticalReviewBusy" @click="checkNativeSelectedAp">核对采集目标</el-button>
          <el-button :disabled="nativeCollectionBusy || nativeBatchBusy || nativeOpticalReviewBusy" @click="clearNativeSelectedAp">清空选择</el-button>
          <el-button v-if="nativeSwitchBatchAvailable" :disabled="nativeSwitchBatchBusy || nativeCollectionBusy || nativeOpticalReviewBusy"
            @click="prepareNativeAssociatedSwitches">核对所选 AP 上联交换机</el-button>
        </div>
        <div v-for="row in nativeSelectedApRows" :key="String(row.fit_ap_id)">
          {{ row.ap_name }} · {{ row.site || '未确认站点' }}
          <el-button link :disabled="nativeSelectionBusy || nativeCollectionBusy || nativeBatchBusy || nativeOpticalReviewBusy" @click="removeNativeSelectedAp(String(row.fit_ap_id))">移除</el-button>
        </div>
        <template v-if="nativeSelectionChecked">
          <p role="status">已核实 {{ nativeSelectionTargets.length }} 个目标，{{ nativeSelectionFailures.length }} 个目标待核查。核对基础资料不代表已经批准采集。</p>
          <p v-for="target in nativeSelectionTargets" :key="target.deviceId">{{ target.name }} · {{ target.address }}</p>
          <p v-for="failure in nativeSelectionFailures" :key="`${failure.name}:${failure.reason}`">{{ failure.name }}：{{ failure.reason }}</p>
          <el-button :loading="nativeOpticalReviewBusy" :disabled="nativeBatchBusy || nativeCollectionBusy || !nativeSelectionTargets.length"
            @click="queryNativeSelectedOptical()">查询已核实地址当前光衰</el-button>
          <el-button v-if="nativeOpticalBatchAvailable" type="primary"
            :disabled="nativeCollectionBusy || nativeOpticalReviewBusy || nativeSelectionFailures.length > 0 || !nativeSelectionTargets.length" @click="runNativeSelectedAp">采集所选光衰</el-button>
        </template>
        <section v-if="nativeOpticalReview.length" aria-label="已选地址光衰查询">
          <strong>已选地址当前光衰（只读）</strong>
          <p>查询 {{ nativeOpticalReviewCounts.targets }} 个已核实地址；实际返回 {{ nativeOpticalReviewFacts.length }} 条观测。
            {{ nativeOpticalReviewCounts.partial }} 个地址还有记录；{{ nativeOpticalReviewCounts.absent }} 个无观测；
            {{ nativeOpticalReviewCounts.unavailable }} 个未读或不可读取。仅含各地址当前页，不代表完整快照，不推断缺失光衰或在线状态。</p>
          <p v-if="nativeOpticalReviewStopped" role="status">查询已停止，仅保留已核实返回事实。</p>
          <el-button v-if="nativeOpticalReviewBusy" @click="stopNativeOpticalReview">停止查询</el-button>
          <el-button :disabled="nativeOpticalReviewBusy || !nativeOpticalReviewFacts.length" @click="copyNativeOpticalReview">复制已读取光衰事实</el-button>
          <div v-for="entry in nativeOpticalReview" :key="entry.target.deviceId">
            <p>{{ entry.target.name }} · {{ entry.target.address }}：{{ nativeOpticalReviewLabels[entry.state] }} · 第 {{ entry.page }} 页</p>
            <table v-if="entry.rows.length" class="optical-review-table">
              <thead><tr><th>接口</th><th>收光(dBm)</th><th>发光(dBm)</th><th>观测时间</th></tr></thead>
              <tbody><tr v-for="row in entry.rows" :key="row.interface">
                <td>{{ row.interface }}</td><td>{{ opticalPower(row.rx_dbm) }}</td><td>{{ opticalPower(row.tx_dbm) }}</td>
                <td>{{ nativeTime(row.observed_at_ns) }}</td>
              </tr></tbody>
            </table>
            <el-button v-if="entry.page > 1 || entry.state === 'unavailable' || entry.state === 'not_read'" :disabled="nativeOpticalReviewBusy" @click="queryNativeSelectedOptical(entry.target.deviceId)">返回光衰首页</el-button>
            <el-button v-if="entry.nextCursor !== null" :disabled="nativeOpticalReviewBusy" @click="queryNativeSelectedOptical(entry.target.deviceId, entry.nextCursor)">下一页光衰</el-button>
          </div>
        </section>
      </section>
      <section v-if="nativeSwitchBatchAvailable && nativeSwitchBatchSnapshot && nativeScope" class="content-card" aria-label="所选 AP 上联交换机采集">
        <p>本次选择快照：{{ nativeSwitchBatchSnapshot.selectedCount }} 个 AP，{{ nativeSwitchBatchSnapshot.rows.length }} 台已核实上联交换机。
          依据已保存 LLDP 关联去重，不代表在线状态；仅允许选择原观测管理地址，不自动替换主备地址。</p>
        <p v-for="(reason,index) in nativeSwitchBatchSnapshot.excluded" :key="index">{{ reason }}（未纳入采集）</p>
        <p v-if="nativeSwitchBatchSnapshot.rows.length > 64">已确认交换机超过每批 64 台，请明确选择不超过 64 台；不自动截断。</p>
        <el-button :disabled="nativeSwitchBatchBusy" @click="closeNativeAssociatedSwitches">关闭上联交换机采集</el-button>
        <V2SwitchBatchPanel v-if="nativeSwitchBatchSnapshot.rows.length"
          :key="nativeSwitchBatchSnapshot.rows.map(row=>row.device_id+':'+row.associatedAddressId).join(',')"
          :site-id="nativeScope.siteId" :launch-id="nativeScope.launchId" :rows="nativeSwitchBatchSnapshot.rows"
          :blocked="nativeCollectionBusy || nativeOpticalReviewBusy"
          @busy-changed="nativeSwitchBatchBusy=$event" @finished="refreshNativeBusinessAfterCollection()" />
      </section>
      <TracksideOpticalParentArchive v-if="pageActive && nativeScope && nativeOpticalParentAvailable" :scope="nativeScope" />
      <section v-if="pageActive && nativeScope && priorOpticalReadonly" class="content-card" aria-label="只读轨旁光衰任务">
        <el-button :disabled="priorOpticalReadPending" @click="refreshNativeOpticalBatch">刷新上次轨旁光衰任务</el-button>
        <p v-if="priorOpticalReadPending" role="status">正在核对上次轨旁光衰任务…</p>
        <p v-if="priorOpticalReadFailed" role="alert">本次未能核对上次轨旁光衰任务，可重新刷新。</p>
        <template v-if="priorOpticalParent">
          <p role="status">
            <template v-if="priorOpticalParent.parent_task_id">父任务 Task {{ priorOpticalParent.parent_task_id }} · </template>
            {{ priorOpticalParentLabels[priorOpticalParent.status] }}
          </p>
          <div v-for="item in priorOpticalChildren" :key="`${item.kind}:${item.scope_target_id}:${item.address_id}`">
            {{ opticalChildKindLabels[item.kind] }} · 设备 {{ item.target_id }} · 地址 {{ item.address || '待核对' }}（{{ item.role === 'PRIMARY' ? '主用' : '备用' }} · ID {{ item.address_id }}）
            · {{ priorOpticalChildLabels[item.state] }} · Task {{ item.task_id ?? '—' }} · Session {{ item.session_id ?? '—' }}
            · Facts {{ item.fact_count ?? '—' }} · Raw {{ item.raw_receipt_sha256 ?? '—' }}
          </div>
          <el-button v-if="priorOpticalOffset > 0" @click="priorOpticalOffset -= priorOpticalPageSize">上一页子任务</el-button>
          <el-button v-if="priorOpticalOffset + priorOpticalPageSize < priorOpticalParent.items.length"
            @click="priorOpticalOffset += priorOpticalPageSize">下一页子任务</el-button>
        </template>
      </section>
      <section v-if="(nativeOpticalBatchAvailable || nativeOpticalParentAvailable) && (nativeBatchBusy || nativeBatchNotice || nativeBatchResults.length)" class="content-card" aria-label="AP 原生批量任务">
        <el-button :disabled="(!nativeBatchBusy && !nativeBatchUnconfirmed) || nativeBatchStop || !(currentNativeBatchId || currentNativeParentId)" @click="stopNativeSelectedAp">{{ nativeBatchUnconfirmed ? '重新确认原任务排空' : '停止批量采集并排空' }}</el-button>
        <el-button @click="refreshNativeOpticalBatch">刷新批次状态</el-button>
        <p v-if="nativeBatchNotice" role="status">{{ nativeBatchNotice }}</p>
        <p v-if="nativeBatchResults.length" role="status" data-testid="native-ap-batch-counts">
          AP 光衰共 {{ nativeBatchCounts.total }} 个 · 已完成读回 {{ nativeBatchCounts.observed }} · 待核对结果 {{ nativeBatchCounts.unconfirmed }}
          · 未完成或未授权 {{ nativeBatchCounts.failed }} · 待处理或未提交 {{ nativeBatchCounts.pending }}
        </p>
        <div v-for="entry in nativeBatchResults" :key="entry.target.deviceId">
          <span>{{ entry.target.name }} · {{ entry.target.address }}：<NcStatusTag :status="String(entry.status).toUpperCase()" /> · Task {{ entry.task_id || '—' }} · Session {{ entry.session_id || '—' }} · Facts {{ entry.fact_count ?? '—' }} · Raw {{ entry.raw_receipt_sha256 || '—' }}</span>
          <el-button v-if="canOpenNativeBatchHistory(entry)"
            link :disabled="nativeBatchBusy" @click="openNativeBatchHistory(entry.target)">查看该地址采集历史</el-button>
        </div>
        <p v-if="nativeParentDependencyResults.length" role="status" data-testid="native-parent-dependency-counts">
          AC 与交换机依赖项 {{ nativeParentDependencyResults.length }} 个，逐项显示任务状态及证据。
        </p>
        <div v-for="entry in nativeParentDependencyResults" :key="entry.key" data-testid="native-parent-dependency-result">
          <span>{{ entry.label }} · 设备 {{ entry.targetId }} · {{ entry.address }}（{{ entry.role === 'PRIMARY' ? '主地址' : '备用地址' }}）：<NcStatusTag :status="String(entry.status).toUpperCase()" /> · Task {{ entry.taskId || '—' }} · Session {{ entry.sessionId || '—' }} · Facts {{ entry.factCount ?? '—' }} · Raw {{ entry.rawReceipt || '—' }}</span>
          <el-button v-if="entry.taskId" link data-testid="native-parent-dependency-history" :disabled="nativeBatchBusy"
            @click="nativeParentHistoryTarget = entry">查看该地址采集历史</el-button>
          <el-button v-if="entry.taskId && entry.sessionId && entry.rawReceipt" link data-testid="native-parent-dependency-raw-read"
            :disabled="nativeParentRawLoading || nativeBatchBusy" @click="nativeParentHistoryTarget = entry; readNativeParentRaw()">读取本次原始回显</el-button>
        </div>
        <section v-if="nativeParentHistoryTarget && nativeScope && nativeParentHistoryOperation" aria-label="所选 AC 或交换机依赖项采集历史">
          <p>{{ nativeParentHistoryTarget.label }} · 设备 {{ nativeParentHistoryTarget.targetId }} · {{ nativeParentHistoryTarget.address }} · Task {{ nativeParentHistoryTarget.taskId || '—' }}</p>
          <el-button link @click="nativeParentHistoryTarget = undefined">关闭历史</el-button>
          <el-button v-if="nativeParentHistoryEvidence" link data-testid="native-parent-dependency-raw-save" :disabled="nativeRawSaving"
            @click="saveNativeRaw('parent')">保存完整原始回显</el-button>
          <p v-if="nativeRawSaveNotice?.section === 'parent'" :role="nativeRawSaveNotice.failed ? 'alert' : 'status'">{{ nativeRawSaveNotice.message }}</p>
          <p v-if="nativeParentRawLoading" role="status">正在核对本次采集的原始回显…</p>
          <p v-if="nativeParentRawError" role="alert">本次采集的原始回显不可用或校验失败，可重试。</p>
          <div v-if="nativeParentRawPreview" data-testid="native-parent-dependency-raw-preview">
            <p>Task {{ nativeParentHistoryTarget.taskId }} · Session {{ nativeParentHistoryTarget.sessionId }} · 原始数据 {{ nativeParentRawPreview.bytes }} 字节 · 回显预览<span v-if="nativeParentRawPreview.truncated">（前 8192 字节）</span></p>
            <pre class="native-optical-batch-raw">{{ nativeParentRawPreview.text }}</pre>
          </div>
          <V2CollectionHistoryPanel :key="'parent-history-' + nativeParentHistoryTarget.kind + '-' + nativeParentHistoryTarget.targetId + '-' + nativeParentHistoryTarget.addressId"
            :site-id="nativeHistorySiteId" :launch-id="nativeHistoryLaunchId" :operation="nativeParentHistoryOperation"
            :device-id="nativeParentHistoryTarget.targetId" :address-id="nativeParentHistoryTarget.addressId"
            :address-role="nativeParentHistoryTarget.role" :auto-load="true" />
        </section>
        <section v-if="nativeBatchHistoryTarget && nativeScope" aria-label="所选 AP 地址采集历史">
          <p>{{ nativeBatchHistoryTarget.name }} · {{ nativeBatchHistoryTarget.address }}（此地址已有历史，包含此前采集；按实际任务证据核对）</p>
          <el-button link @click="nativeBatchHistoryTarget = undefined">关闭历史</el-button>
          <div v-if="nativeBatchHistoryEvidence">
            <el-button link data-testid="native-optical-batch-raw-read" :disabled="nativeBatchRawLoading"
              @click="readNativeBatchRaw">读取本次采集原始回显</el-button>
            <el-button link data-testid="native-optical-batch-raw-save" :disabled="nativeRawSaving"
              @click="saveNativeRaw('batch')">保存完整原始回显</el-button>
            <p v-if="nativeRawSaveNotice?.section === 'batch'" :role="nativeRawSaveNotice.failed ? 'alert' : 'status'">{{ nativeRawSaveNotice.message }}</p>
            <p v-if="nativeBatchRawLoading" role="status">正在核对本次采集的原始回显…</p>
            <p v-if="nativeBatchRawError" role="alert">本次采集的原始回显不可用或校验失败，可重试。</p>
            <div v-if="nativeBatchRawPreview" data-testid="native-optical-batch-raw-preview">
              <p>Task {{ nativeBatchHistoryEvidence.taskId }} · Session {{ nativeBatchHistoryEvidence.sessionId }} · 原始数据 {{ nativeBatchRawPreview.bytes }} 字节 · UTF-8 预览<span v-if="nativeBatchRawPreview.truncated">（前 8192 字节）</span></p>
              <pre class="native-optical-batch-raw">{{ nativeBatchRawPreview.text }}</pre>
            </div>
          </div>
          <V2CollectionHistoryPanel :key="`batch-history-${nativeBatchHistoryTarget.deviceId}-${nativeBatchHistoryTarget.addressId}`"
            :site-id="nativeHistorySiteId" :launch-id="nativeHistoryLaunchId" operation="FIT_AP_OPTICAL"
            :device-id="nativeBatchHistoryTarget.deviceId" :address-id="nativeBatchHistoryTarget.addressId" :address-role="nativeBatchHistoryTarget.role" />
        </section>
      </section>
      <div class="pagination">
        <span>第 {{ nativeCursors.length }} 页 · 本页显示 {{ nativePage ? nativeVisibleRows.length : '—' }} / {{ nativePage?.items.length ?? '—' }} 条</span>
        <div class="actions">
          <el-button :disabled="nativeLoading || nativeSelectionBusy || nativeBatchBusy || nativeOpticalReviewBusy || !nativeScope || !nativeVisibleRows.length" @click="selectNativeVisibleAp">选择本页 AP</el-button>
          <el-button :disabled="nativeLoading || !nativeScope || !nativeVisibleRows.length" @click="copyNativePage">{{ nativeEvidenceFiltered ? '复制本页筛选结果' : '复制本页表格' }}</el-button>
          <template v-if="nativeWorkbookAvailable">
            <el-button :disabled="nativeLoading||nativeWorkbookBusy||!nativeVisibleRows.length" @click="exportNativeCurrentWorkbook('visible')">导出本页显示 Excel</el-button>
            <el-button :disabled="nativeLoading||nativeWorkbookBusy||!nativePage||!nativeSelectedApRows.length||nativeSelectedApRows.length>64" @click="exportNativeCurrentWorkbook('selected')">导出已选 AP Excel（最多64）</el-button>
            <el-button :disabled="nativeLoading||nativeWorkbookBusy||!nativePage||!nativeWorkbookFiltered" @click="exportNativeCurrentWorkbook('filtered')">导出当前范围与观测筛选 Excel（跨页）</el-button>
          </template>

          <el-button :disabled="nativeLoading || !nativeScope || nativeCursors.length <= 1" @click="loadNativeRows(nativeCursors.slice(0, -1))">上一页</el-button>
          <el-button :disabled="nativeLoading || !nativeScope || nativePage?.next_cursor == null" @click="nativePage?.next_cursor != null && loadNativeRows([...nativeCursors, nativePage.next_cursor])">下一页</el-button>
        </div>
      </div>
    </div>
    <NcFloatingWindow v-if="nativeDetailRow" v-model="nativeDetailVisible" :title="`${nativeDetailRow.ap_name} · AP 业务详情`" initial-position="right" window-id="trackside-native-ap-detail" route-key="/rail-transit/trackside-ap-business" :preferred-width="760" :min-width="520">
      <div class="content-card" style="width: 100%; min-width: 0; overflow: auto; padding: 12px">
        <p>站点：{{ nativeDetailRow.site || '未知' }} · {{ nativeDetailRow.planning_state === 'segment_recorded' ? '已登记区间资料' : '未登记区间资料' }}</p>
        <p v-if="nativeDetailRow.association_state === 'reported_ip_match'">已验证 LLDP 关联：{{ nativeDetailRow.device_name }} / {{ nativeDetailRow.interface_name }} · MAC {{ nativeDetailRow.ap_mac || '未知' }}</p>
        <p v-else-if="nativeDetailRow.association_state === 'ambiguous'" role="alert">当前 LLDP 关联存在多个候选、管理地址或正式站点归属冲突，不能唯一定位交换机。请核对完整 LLDP、已登记管理地址与站点归属；原始报告保留，不推断设备离线。</p>
        <p v-else>没有可确认的当前 LLDP 关联，不推断设备离线。</p>
        <p v-if="nativeDetailRow.association_state === 'reported_ip_match'">
          交换机厂商：{{ nativeDetailRow.switch_vendor ?? '未知' }}
          <template v-if="nativeDetailRow.switch_vendor_source === 'USER_CONFIRMED' && nativeDetailRow.switch_vendor_updated_at_ns">
            · 已确认设备档案 · {{ nativeTime(nativeDetailRow.switch_vendor_updated_at_ns) }}（档案确认时间，非采集时间）
          </template>
        </p>
        <p v-if="nativeDetailRow.switch_port_observed_at_ns">已核实交换机端口观测：链路 {{ nativeDetailRow.link_status ?? '未知' }} · 收光 {{ opticalPower(nativeDetailRow.switch_rx_power) }} dBm · {{ nativeTime(nativeDetailRow.switch_port_observed_at_ns) }}。不代表 AP 在线。</p>
        <p v-if="nativeDetailRow.ap_optical_observed_at_ns">
          AP 业务表收光：{{ opticalPower(nativeDetailRow.ap_rx_power) }}<template v-if="nativeDetailRow.ap_rx_power !== null"> dBm</template>
          · {{ nativeObservationHint('AP 光衰观测', nativeDetailRow.ap_optical_observed_at_ns) }}，与交换机端口独立。
        </p>

        <el-button v-if="nativeDetailRow.switch_device_id != null && nativeDetailRow.switch_address_id != null && canRequestV2NativeCollection('switch-port-inventory', String(nativeDetailRow.switch_device_id), String(nativeDetailRow.switch_address_id))" type="primary" :loading="nativeCollectionBusy" :disabled="nativeCollectionBusy || nativeOpticalReviewBusy || !!nativeDetailSwitchCollection" @click="collectNativeSwitchPort">采集交换机端口</el-button>
        <p v-if="nativeHistorySiteId && nativeLldpHistoryTarget && nativeDetailRow.association_state !== 'reported_ip_match'">{{ t('trackside_ap.lldp.prior_history_target', '此前已核实的 LLDP 历史目标：') }}{{ nativeLldpHistoryTarget.name || t('trackside_ap.history.unknown_name', '未知名称') }}</p>
        <V2CollectionHistoryPanel
          v-if="nativeHistorySiteId && nativeLldpHistoryTarget"
          :key="`trackside-switch-port-${nativeLldpHistoryTarget.deviceId}-${nativeLldpHistoryTarget.addressId}-${nativeSwitchPortHistoryRevision}-${nativeDetailRow.switch_port_observed_at_ns ?? ''}`"
          :site-id="nativeHistorySiteId" :launch-id="nativeHistoryLaunchId" operation="SWITCH_PORT_INVENTORY"
          persisted-switch-ports switch-address-history-across-roles
          :device-id="nativeLldpHistoryTarget.deviceId" :address-id="nativeLldpHistoryTarget.addressId" />
        <NativeSwitchOpticalHistory v-if="nativeHistorySiteId && nativeDetailRow.association_state === 'reported_ip_match' && nativeDetailRow.switch_device_id != null && nativeDetailRow.switch_address_id != null && nativeDetailRow.interface_name"
          :site-id="nativeHistorySiteId" :launch-id="nativeHistoryLaunchId" :device-id="nativeDetailRow.switch_device_id"
          :address-id="nativeDetailRow.switch_address_id" :interface-name="nativeDetailRow.interface_name"
          :observed-at-ns="nativeDetailRow.switch_port_observed_at_ns" />
        <el-button v-if="nativeDetailRow.switch_address_id != null" :disabled="nativeLldpLoading" @click="loadNativeLldp()">查看交换机 LLDP</el-button>
        <p v-else-if="nativeDetailRow.association_state === 'reported_ip_match'">有已验证关联，但未确认唯一观测地址，不能打开交换机邻居。</p>
        <el-button v-if="nativeDetailRow.switch_device_id != null && nativeDetailRow.switch_address_id != null && canRequestV2NativeCollection('switch-lldp', String(nativeDetailRow.switch_device_id), String(nativeDetailRow.switch_address_id))" type="primary" :loading="nativeCollectionBusy" :disabled="nativeCollectionBusy || nativeOpticalReviewBusy || !!nativeDetailSwitchCollection" @click="collectNativeSwitchLldp">采集当前 LLDP</el-button>
        <el-alert v-if="nativeCollectionError" :title="nativeCollectionError" type="warning" :closable="false" />
        <p v-if="nativeCollectionStatus" role="status">{{ nativeCollectionStatus }}</p>
        <template v-if="nativeDetailSwitchCollection && nativeDetailSwitchCollection.status !== 'pending'">
          <p v-if="!nativeCollectionError" role="alert">
            交换机采集结果尚未确认，请勿重复采集。
            <template v-if="nativeDetailSwitchCollection.addressId !== String(nativeDetailRow.switch_address_id)">请在原管理地址核对原任务。</template>
            <template v-else-if="!nativeDetailSwitchRecovery">请在任务中心核对原任务。</template>
          </p>
          <el-button v-if="nativeDetailSwitchRecovery" :disabled="nativeCollectionBusy || nativeOpticalReviewBusy || nativeDetailSwitchRecovery.status === 'recovering'" @click="recoverNativeSwitchCollection">
            {{ nativeDetailSwitchRecovery.operation === 'switch-lldp' ? '确认原 LLDP 任务排空' : '确认原交换机端口任务排空' }}
          </el-button>
        </template>
        <el-alert v-if="nativeLldpError" :title="nativeLldpError" type="warning" :closable="false" />
        <template v-if="nativeLldpPage">
          <p>交换机 LLDP · {{ nativeLldpPage.status === 'absent' ? '没有当前已验证记录' : nativeTime(nativeLldpPage.observed_at_ns) }}</p>
          <p v-if="nativeLldpPage.observed_at_ns !== nativeDetailRow.lldp_observed_at_ns">当前邻居观测已变化，请刷新 AP 关联；不推断设备离线。</p>
          <p v-if="nativeLldpPage.status === 'observed' && !nativeLldpPage.items.length">已验证本次观测为零邻居。</p>
          <p v-if="nativeLldpPage.status === 'observed'">当前 Static 地址关联是当前登记信息，不代表采集时身份或设备在线。</p>
          <NcDataTable v-if="nativeLldpPage.status === 'observed'" table-id="trackside-native-switch-lldp" route-key="/rail-transit/trackside-ap-business" :data="nativeLldpRows" :columns="nativeLldpColumns" :row-key="nativeLldpRowKey" :show-column-settings="false" :height="240" empty-text="本页无邻居">
            <template #cell-association="{ row }">
              <el-button v-if="row.association?.state === 'MAPPED'" link type="primary" :disabled="nativeNeighborBusy" @click="openNativeNeighbor(row)">{{ nativeAssociationLabel(row.association) }}</el-button>
              <span v-else>{{ nativeAssociationLabel(row.association) }}</span>
            </template>
          </NcDataTable>
          <el-alert v-if="nativeNeighborError" :title="nativeNeighborError" type="warning" :closable="false" />
          <p v-if="nativeNeighborBusy">正在核对当前登记设备…</p>
          <p v-if="nativeNeighborDetail">当前登记设备：{{ nativeNeighborDetail.name }} · {{ nativeNeighborDetail.role === 'PRIMARY' ? '主管理' : '备用' }} {{ nativeNeighborDetail.address }}</p>
          <el-button @click="loadNativeLldp()">返回首页</el-button>
          <el-button :disabled="nativeLldpPage.next_cursor === null" @click="nativeLldpPage.next_cursor !== null && loadNativeLldp(nativeLldpPage.next_cursor)">下一页</el-button>
        </template>
        <template v-if="nativeHistorySiteId && nativeLldpHistoryTarget">
          <V2CollectionHistoryPanel
            :key="`trackside-switch-lldp-${nativeLldpHistoryTarget.deviceId}-${nativeLldpHistoryTarget.addressId}-${nativeLldpHistoryRevision}-${nativeDetailRow.lldp_observed_at_ns ?? ''}`"
            :site-id="nativeHistorySiteId" :launch-id="nativeHistoryLaunchId" operation="SWITCH_LLDP"
            persisted-switch-lldp switch-address-history-across-roles
            :device-id="nativeLldpHistoryTarget.deviceId" :address-id="nativeLldpHistoryTarget.addressId" />
        </template>
        <el-alert v-if="nativeDetailError" :title="nativeDetailError" type="warning" :closable="false" />
        <p v-if="nativeDetailLoading">正在读取 AP 资料…</p>
        <template v-else-if="nativeDetail">
          <section aria-label="AP 实际规划及组织归属">
            <h3>实际规划与组织归属</h3>
            <p v-if="nativePlacementLoading">正在读取已登记规划…</p>
            <el-alert v-else-if="nativePlacementError" :title="nativePlacementError" type="warning" :closable="false" />
            <template v-else-if="nativePlacement">
              <p v-if="nativePlacement.organization">直属组织：{{ nativeOrganizationLabel(nativePlacement.organization) }}
                <RouterLink :to="{ name: 'rail-transit-infrastructure', query: {
                  org_id: String(nativePlacement.organization.org_id), org_site: nativeScope?.siteId, org_launch: nativeScope?.launchId
                } }">查看所属组织</RouterLink>
              </p>
              <p v-else>未登记直属组织；不会按区间端点自动推断。</p>
              <p v-if="!nativePlacement.planning_count">未登记区间，不代表 AP 离线或异常。</p>
              <template v-else>
                <p>实际登记区间 {{ nativePlacement.planning_count }} 条；下方仅显示本页，不推断未登记关系。</p>
                <ul>
                  <li v-for="segment in nativePlacement.items" :key="String(segment.segment_id)">
                    {{ nativeOrganizationLabel(segment.from_organization) }} → {{ nativeOrganizationLabel(segment.to_organization) }}
                    · 方向 {{ segment.direction }} · {{ nativePlacementRelationLabel[segment.organization_relation] }}
                  </li>
                </ul>
                <el-button @click="loadNativePlacement()">返回区间首页</el-button>
                <el-button :disabled="nativePlacement.next_cursor === null" @click="nativePlacement.next_cursor !== null && loadNativePlacement(nativePlacement.next_cursor)">下一页区间</el-button>
              </template>
            </template>
            <el-button :disabled="nativePlacementLoading" @click="loadNativePlacement()">刷新实际规划</el-button>
          </section>
          <p v-if="nativeDetail.controller_id === null">当前 AP 未登记有效 AC 关联，光衰不可确认。</p>
          <el-button v-else link type="primary" :disabled="nativeAcLoading" @click="readNativeAc()">查看所属 AC</el-button>
          <el-alert v-if="nativeAcError" :title="nativeAcError" type="warning" :closable="false" />
          <template v-if="nativeAcDetail">
            <p>当前所属 AC：{{ nativeAcDetail.device.name }}</p>
            <p v-for="address in nativeAcDetail.addresses.items" :key="String(address.address_id)">{{ address.role === 'PRIMARY' ? 'AC 主管理' : 'AC 备用' }} · {{ address.address }}</p>
            <p v-if="!nativeAcDetail.addresses.items.length">AC 无已登记管理地址。</p>
            <p v-if="nativeAcDetail.addresses.has_more">AC 仅显示首批管理地址。</p>
          </template>
          <div class="toolbar">
            <el-select v-model="nativeOpticalAddress" placeholder="选择管理地址" :disabled="!nativeOpticalAddresses.length" @change="selectNativeOpticalAddress">
              <el-option v-for="address in nativeOpticalAddresses" :key="String(address.address_id)" :value="String(address.address_id)" :label="`${address.role === 'PRIMARY' ? '主管理' : '备用'} · ${address.address}`" />
            </el-select>
            <el-button :disabled="!nativeOpticalAddress || nativeOpticalLoading || nativeDetail.controller_id === null" @click="loadNativeOptical()">刷新光衰</el-button>
            <el-button v-if="nativeOpticalAddress && canRequestV2NativeCollection('fit-ap', String(nativeDetailRow.fit_ap_id), nativeOpticalAddress)" type="primary" :loading="nativeCollectionBusy" :disabled="nativeCollectionBusy || nativeOpticalReviewBusy || nativeFitApOpticalUnconfirmed" @click="collectNativeFitApOptical">采集当前光衰</el-button>
            <el-button v-if="nativeRuntimeOptical && nativeOpticalAddress && getPlatformAdapter().recoverV2NativeCollection"
              :disabled="nativeCollectionBusy || nativeBatchBusy || nativeBatchUnconfirmed" @click="recoverNativeFitApOptical">确认原任务排空</el-button>
            <span v-if="nativeDetail.addresses.has_more">当前仅显示首批管理地址。</span>
          </div>
          <p v-if="!nativeOpticalAddresses.length">没有可用管理地址。</p>
          <el-alert v-if="nativeOpticalError" :title="nativeOpticalError" type="warning" :closable="false" />
          <p v-if="nativeFitApOpticalUnconfirmed" role="status">原 AP 与管理地址已锁定。确认原任务排空后，才可再次采集。</p>
          <p v-if="nativeOpticalLoading">正在读取已保存的当前光衰…</p>
          <NcDataTable v-if="nativeOpticalPage" table-id="trackside-native-ap-optical" route-key="/rail-transit/trackside-ap-business" :data="nativeOpticalPage.items" :columns="nativeOpticalColumns" :row-key="nativeOpticalRowKey" :show-column-settings="false" :height="240" empty-text="本页无已验证的当前光衰记录" />
          <div v-if="nativeOpticalPage" class="actions">
            <el-button @click="loadNativeOptical()">返回首页</el-button>
            <el-button :disabled="nativeOpticalPage.next_cursor === null" @click="nativeOpticalPage.next_cursor !== null && loadNativeOptical(nativeOpticalPage.next_cursor)">下一页</el-button>
          </div>
        </template>
        <template v-if="nativeHistorySiteId && nativeOpticalHistoryTarget">
          <p>{{ t('trackside_ap.optical.history_address', '历史核对地址：') }}{{ nativeOpticalHistoryTarget.primary ? t('trackside_ap.optical.primary', '主管理') : t('trackside_ap.optical.backup', '备用') }} · {{ nativeOpticalHistoryTarget.address }}</p>
          <V2CollectionHistoryPanel
            :key="`trackside-optical-${nativeOpticalHistoryTarget.addressId}-${nativeOpticalHistoryRevision}`"
            :site-id="nativeHistorySiteId" :launch-id="nativeHistoryLaunchId" operation="FIT_AP_OPTICAL"
            :device-id="nativeDetailRow.fit_ap_id" :address-id="nativeOpticalHistoryTarget.addressId"
            :address-role="nativeOpticalHistoryTarget.role" />
        </template>
      </div>
    </NcFloatingWindow>
  </section>
  <section v-else class="trackside-page">
    <TracksideApEngineeringEditor v-if="typeof route?.query.engineering_ap === 'string'" :key="route.query.engineering_ap" :ap-id="route.query.engineering_ap" @saved="refreshBusinessProjection({ forceNewRevision: true })" />
    <header class="page-heading">
      <h1>轨旁 AP 业务</h1>
      <div class="actions">
        <el-button :loading="refreshing" :disabled="initialLoading" @click="refreshBusinessProjection({ forceNewRevision: true })">刷新</el-button>
        <el-button
          type="primary"
          :loading="taskSubmitting"
          :disabled="updateActionsDisabled || !updateFeatureEnabled"
          @click="updateAll"
        >更新全部光衰</el-button>
        <el-select
          v-model="selectedConcurrency"
          class="trackside-concurrency-select"
          size="small"
          aria-label="光衰并发数"
          data-testid="trackside-concurrency"
          :disabled="updateActionsDisabled"
          @change="saveConcurrency"
        >
          <el-option v-for="value in concurrencyOptions" :key="value" :label="`${value} 并发`" :value="value" />
        </el-select>
        <el-dropdown trigger="click" placement="bottom-end" data-testid="trackside-more-actions">
          <el-button>更多</el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="update-and-sync" :disabled="updateActionsDisabled || wpsTaskRunning || !updateFeatureEnabled || !wpsDocumentReady" @click="handleMoreAction('update-and-sync')">更新光衰并同步</el-dropdown-item>
              <el-dropdown-item command="export" :disabled="exportTaskRunning || !isFeatureEnabled('capability.trackside_ap.export') || !isFeatureEnabled('capability.rail_transit.task_control')" @click="handleMoreAction('export')">导出表格</el-dropdown-item>
              <template v-if="wpsSyncFeatureEnabled">
                <el-dropdown-item command="sync-wps" :disabled="wpsSyncing || wpsTaskRunning || updatingAndSyncing || !wpsDocumentReady" @click="handleMoreAction('sync-wps')">同步云文档</el-dropdown-item>
                <el-dropdown-item command="open-wps" :disabled="wpsSyncing || wpsTaskRunning || updatingAndSyncing" @click="handleMoreAction('open-wps')">打开云文档</el-dropdown-item>
                <el-dropdown-item command="configure-wps" :disabled="wpsSyncing || wpsTaskRunning || updatingAndSyncing" @click="handleMoreAction('configure-wps')">配置云文档</el-dropdown-item>
              </template>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </header>
    <el-alert v-if="loadError" :title="loadError" type="warning" show-icon :closable="true" @close="loadError = ''" />
    <el-alert
      v-if="page?.partial_data"
      title="部分数据不可用，已展示成功构建的交换机/AP 端口行。"
      type="warning"
      show-icon
      :closable="false"
      class="source-warning"
    >
      <details v-if="page.unavailable_sources?.length">
        <summary>查看不可用来源</summary>
        <span v-for="issue in page.unavailable_sources" :key="`${issue.source}:${issue.device_id || ''}`">
          {{ issue.label }}：{{ issue.code }}<template v-if="issue.device_id">（设备 {{ issue.device_id }}）</template>
        </span>
      </details>
    </el-alert>
    <el-alert v-if="actionError" :title="actionError" type="error" show-icon closable @close="actionError = ''" />
    <el-alert
      v-if="wpsConfigurationMissing"
      title="WPS 云文档同步已启用，但在线文档连接、webhook 或脚本令牌尚未完整配置。"
      type="warning"
      show-icon
      :closable="false"
    />
    <div v-if="page" class="scope-summary">
      <strong>统计范围：{{ page.scope_description || '当前线路 · 当前工作范围轨旁 AP' }}</strong>
      <span>纳入站点 {{ page.scope_station_count || 0 }}</span>
      <span>基础 AP 资料 {{ page.scope_ap_reference_count ?? page.scope_device_count ?? 0 }}</span>
      <span>排除设备 {{ page.excluded_device_count || 0 }}</span>
      <span>快照 {{ (page.business_revision || '').slice(0, 12) }} · 状态：{{ snapshotStatusLabel }} · {{ displayTracksideSnapshotTime(page.created_at || '', 'current') }}</span>
      <span class="freshness-line" :class="{ 'freshness-warning': page.runtime_snapshot?.snapshot_status === 'lldp_stale' }" :title="freshnessTooltip">
        FIT-AP {{ displayTracksideSnapshotTime(page.runtime_snapshot?.fit_ap_collected_at, 'current') }} ·
        LLDP {{ displayTracksideSnapshotTime(page.runtime_snapshot?.switch_lldp_collected_at, 'current') }}
        <b v-if="page.runtime_snapshot?.snapshot_status === 'lldp_stale'">⚠ 已过期</b>
      </span>
      <el-button v-if="switchNotFoundCount" link type="warning" @click="unmatchedVisible = true">交换机未匹配 {{ switchNotFoundCount }}</el-button>
      <el-button v-if="switchIdentityConflictCount" link type="danger" @click="unmatchedVisible = true">交换机身份冲突 {{ switchIdentityConflictCount }}</el-button>
      <el-button v-if="apPlanMissingCount" link type="warning" @click="unmatchedVisible = true">AP 规划缺失 {{ apPlanMissingCount }}</el-button>
      <el-button v-if="planStationInvalidCount" link type="warning" @click="unmatchedVisible = true">规划站点无效 {{ planStationInvalidCount }}</el-button>
      <el-button v-if="planningMissingCount" link type="warning" @click="unmatchedVisible = true">基础资料待补充 {{ planningMissingCount }}</el-button>
      <el-button v-if="otherUnmatchedCount" link type="warning" @click="unmatchedVisible = true">其他待关联 {{ otherUnmatchedCount }}</el-button>
      <el-button v-if="page.excluded_device_count" link type="warning" @click="excludedVisible = true">查看排除项</el-button>
    </div>
    <section class="kpi-strip" data-testid="trackside-online-overview">
      <div class="kpi-primary" data-testid="trackside-core-summary">
        <span class="kpi-item" data-metric="switch-devices"><small>交换机</small><strong>{{ metricValue(page?.device_count, ['switch_devices']) }}</strong></span>
        <span class="kpi-item" data-metric="planned-ap"><small>规划 AP</small><strong>{{ onlinePlanningMissing ? '待补充' : metricValue(page?.planned_ap_total, ['planning']) }}</strong></span>
        <span class="kpi-item" data-metric="fit-ap-resources"><small>AC 资源</small><strong>{{ metricValue(onlineOverviewValues.fitTotal, ['fit_ap_resources']) }}</strong></span>
        <span class="kpi-item" data-metric="physical-ap"><small>物理 AP</small><strong>{{ metricValue(page?.physical_ap_total, ['fit_ap_resources']) }}</strong></span>
        <span class="kpi-item kpi-online"><small>在线</small><strong>{{ actualOnlineMetric(onlineOverviewValues.actualOnline) }}</strong><em>/ {{ onlineOverviewRate }}</em></span>
        <span class="kpi-item" data-metric="offline-ap"><small>离线</small><strong>{{ onlinePlanningMissing ? '待补充' : metricValue(onlineOverviewValues.offline, ['fit_ap_resources']) }}</strong></span>
        <span class="kpi-item" data-metric="port-down"><small>端口 DOWN</small><strong>{{ metricValue(page?.link_down_count, ['interfaces']) }}</strong></span>
        <span class="kpi-item online-overview-optical-problem"><small v-for="line in TRACKSIDE_AP_ONLINE_OPTICAL_PROBLEM_HEADER_LINES" :key="line">{{ line }}</small><strong>{{ metricValue(onlineOverviewValues.opticalProblem, ['fit_ap_resources']) }}</strong></span>
      </div>
      <div class="kpi-secondary">
        <span v-if="onlineStatusLoading" class="refresh-indicator">正在加载</span>
        <span v-if="onlineStatusError" class="online-status-error">{{ onlineStatusError }}</span>
        <span class="kpi-badge">已关联上线 {{ metricValue(onlineOverviewValues.matchedOnline, ['fit_ap_resources']) }}</span>
        <span class="kpi-badge">未关联在线 {{ metricValue(onlineOverviewValues.unmatchedOnline, ['fit_ap_resources']) }}</span>
        <span class="kpi-badge">状态未知 {{ metricValue(onlineOverviewValues.unknown, ['fit_ap_resources']) }}</span>
        <el-button link type="primary" @click="openOnlineStatusDialog">站点明细</el-button>
      </div>
    </section>
    <el-alert
      v-if="onlinePlanningMissing"
      :title="onlinePlanningMissingMessage"
      type="warning"
      :closable="false"
      show-icon
      data-testid="trackside-online-planning-missing"
    />
    <section class="diagnostic-summary" data-testid="trackside-diagnostic-summary">
      <strong class="diagnostic-title">关联诊断</strong>
      <div class="diagnostic-items">
        <button
          v-for="item in visibleDiagnosticItems"
          :key="item.key"
          type="button"
          class="diagnostic-item"
          :class="`diagnostic-${item.severity}`"
          @click="item.action?.()"
        >{{ item.label }} <b>{{ item.value }}</b></button>
      </div>
      <el-button link type="primary" class="diagnostic-toggle" @click="diagnosticsExpanded = !diagnosticsExpanded">{{ diagnosticsExpanded ? '收起' : '展开全部' }}</el-button>
    </section>
    <div class="content-card">
      <div class="toolbar">
        <el-input v-model="filters.query" clearable placeholder="交换机、接口、AP、MAC" @keyup.enter="loadRows(true)" />
        <NcMultiValueFilter
          :model-value="selectedStationNames"
          :options="page?.station_options || []"
          class="station-select"
          placeholder="全部站点"
          @change="handleMultiStationChange"
        />
        <el-checkbox v-model="filters.optical_anomaly_only">仅业务异常</el-checkbox>
        <el-button type="primary" :loading="refreshing" :disabled="initialLoading" @click="loadRows(true)">查询</el-button>
        <span v-if="refreshing" class="refresh-indicator">正在刷新，当前数据保持显示</span>
        <span class="work-scope-filter-hint" title="设备管理与 AC 生成业务行；基础资料仅补充站点和工程属性">数据范围说明</span>
      </div>
      <div ref="businessTableHost" class="business-table-host">
        <NcDataTable
          v-loading="initialLoading"
          :key="siteGeneration"
          table-id="trackside-ap-business"
          route-key="/rail-transit/trackside-ap-business"
          :data="page?.items || []"
          :columns="businessColumns"
          :row-key="businessRowKey"
          :context-menu-items="businessContextMenuItems"
          class="business-table"
          height="100%"
          :empty-text="emptyReasonLabel(page?.empty_reason || '')"
          @selection-change="(rows: TracksideApBusinessRow[]) => selectedRows = rows"
        >
          <template #cell-switch_rx_power="{ row }"><NcOpticalEvidence :evidence="row.switch_optical" /></template>
          <template #cell-switch_optical_status="{ row }"><NcOpticalEvidence :evidence="row.switch_optical" status-only /></template>
          <template #cell-ap_rx_power="{ row }"><NcOpticalEvidence :evidence="row.ap_optical" /></template>
          <template #cell-ap_optical_status="{ row }"><NcOpticalEvidence :evidence="row.ap_optical" status-only /></template>
          <template #cell-actions="{ row }">
            <RouterLink v-if="row.ap_terminal_ap_id" class="el-button el-button--primary is-link"
              :to="{ name: 'rail-trackside-ap-business', query: { ...route?.query, engineering_ap: row.ap_terminal_ap_id } }">{{ t('trackside.engineering.association', '工程关联') }}</RouterLink>
            <el-button link type="primary" @click="engineeringRow = row; engineeringVisible = true">{{ t('engineering.context', '工程上下文') }}</el-button>
            <RouterLink
              v-if="row.switch_device_uuid && row.interface_name && isFeatureEnabled('module.devices')"
              class="el-button el-button--primary is-link"
              :to="{ name: 'device-detail', params: { deviceId: row.switch_device_uuid }, query: { optical_history_interface: row.interface_name } }"
            >端口光衰历史</RouterLink>
            <el-button v-if="page?.site_id && row.ap_uuid" link type="primary" @click="issueTarget = { site: page.site_id, apUuid: row.ap_uuid, apName: row.ap_name }">问题记录</el-button>
            <el-button link type="primary" :disabled="updateActionsDisabled || !row.site || !updateFeatureEnabled" @click="updateStation(row)">更新站点</el-button>
            <el-button link type="primary" :title="hasApIdentity(row) ? '' : '缺少 AP 身份，无法定向更新'" :disabled="updateActionsDisabled || !hasApIdentity(row) || !updateFeatureEnabled" @click="updateAp(row)">更新 AP</el-button>
          </template>
        </NcDataTable>
      </div>
      <div class="pagination"><span>共 {{ page ? page.total : '—' }} 条</span><el-pagination :current-page="page?.page || filters.page" :page-size="filters.page_size" :page-sizes="[20, 50, 100, 200]" layout="sizes, prev, pager, next" :total="page?.total || 0" @current-change="(value: number) => { filters.page = value; loadRows() }" @size-change="(value: number) => { filters.page_size = value; filters.page = 1; loadRows() }" /></div>
    </div>
    <NcFloatingWindow v-if="engineeringRow" v-model="engineeringVisible" :title="t('engineering.context', '工程上下文')" initial-position="right" window-id="trackside-engineering-context" route-key="/rail-transit/trackside-ap-business" :preferred-width="620" :min-width="420">
      <div style="width: 100%; min-width: 0; overflow: auto">
        <EngineeringContextPanel :context="engineeringRow?.point_engineering_context" />
        <EngineeringContextPanel :context="engineeringRow?.switch_engineering_context" />
      </div>
    </NcFloatingWindow>
    <TracksideApIssuesDialog v-if="issueTarget" v-bind="issueTarget" @close="issueTarget = undefined" />
    <el-dialog
      v-model="onlineStatusVisible"
      title="AP 上线情况概览"
      class="online-status-dialog"
      body-class="online-status-dialog-body"
      width="min(1100px, 94vw)"
      draggable
      align-center
    >
      <div class="online-status-dialog-content">
        <div class="online-status-dialog-meta">
          <span>{{ onlineStatus?.scope_description || page?.scope_description || '当前统计范围' }}</span>
          <span v-if="onlineStatus?.updated_at">更新时间：{{ displayTracksideSnapshotTime(onlineStatus.updated_at, 'current') }}</span>
        </div>
        <div v-if="onlineStatusSummary" class="online-status-summary" data-testid="trackside-online-status-summary">
          <strong class="online-status-summary-title">总计</strong>
          <span><small>规划 AP</small><b>{{ onlinePlanningMetric(onlineStatusSummary.plannedApCount) }}</b></span>
          <span><small>实际在线</small><b>{{ actualOnlineMetric(onlineStatusSummary.actualOnlineCount) }}</b></span>
          <span :class="{ 'online-status-summary-offline': onlineStatusSummary.offlineCount > 0 }"><small>离线</small><b>{{ onlinePlanningMetric(onlineStatusSummary.offlineCount) }}</b></span>
          <span><small>上线率</small><b>{{ formatOnlineRate(onlineStatusSummary.onlineRate) }}</b></span>
          <span class="online-status-summary-optical-problem">
            <small v-for="line in TRACKSIDE_AP_ONLINE_OPTICAL_PROBLEM_HEADER_LINES" :key="line">{{ line }}</small>
            <b>{{ onlineStatusSummary.opticalProblemCount }}</b>
          </span>
          <span><small>站点</small><b>{{ onlineStatusSummary.stationCount }}</b></span>
        </div>
        <el-alert
          v-if="onlinePlanningMissing"
          :title="onlinePlanningMissingMessage"
          type="warning"
          :closable="false"
          show-icon
          data-testid="trackside-online-dialog-planning-missing"
        />
        <el-alert v-if="onlineStatusError" :title="onlineStatusError" type="warning" show-icon :closable="false" />
        <div v-loading="onlineStatusLoading" class="online-status-table-host">
          <NcDataTable
            table-id="trackside-ap-business-online-status"
            route-key="/rail-transit/trackside-ap-business"
            :data="onlineStatusRows"
            :columns="onlineStatusColumns"
            :row-key="onlineStatusRowKey"
            :row-class-name="onlineStatusRowClass"
            :border="true"
            :stripe="false"
            height="100%"
            :show-summary="Boolean(onlineStatus)"
            :summary-method="onlineStatusSummaryMethod"
            empty-text="暂无站点上线数据"
          >
            <template #header-optical_problem_count>
              <span class="online-status-optical-problem-header" data-testid="trackside-optical-problem-header">
                <span v-for="line in TRACKSIDE_AP_ONLINE_OPTICAL_PROBLEM_HEADER_LINES" :key="line">{{ line }}</span>
              </span>
            </template>
            <template #cell-online_rate="{ row }">{{ formatOnlineRate(row.online_rate) }}</template>
            <template #cell-status="{ row }"><el-tag :type="onlineStatusTagType(row)">{{ onlineStatusLabel(row) }}</el-tag></template>
            <template #cell-warning="{ row }"><span>{{ row.warning || row.remark || '—' }}</span></template>
          </NcDataTable>
        </div>
      </div>
    </el-dialog>
    <el-dialog v-model="terminalVisible" :title="t('ac.terminal.select', '选择外部终端')" width="420px">
      <el-select v-model="terminalType" style="width: 100%"><el-option v-for="option in terminalOptions" :key="option.terminal_type" :label="option.label" :value="option.terminal_type" /></el-select>
      <template #footer><el-button @click="terminalVisible = false">{{ t('common.cancel', '取消') }}</el-button><el-button type="primary" :loading="terminalLoading" @click="launchSelectedFitApTerminal">{{ t('ac.terminal.open', '打开终端') }}</el-button></template>
    </el-dialog>
    <el-dialog v-model="excludedVisible" title="当前统计范围排除项" width="min(1040px, 94vw)">
      <NcDataTable
        table-id="trackside-ap-business-scope-excluded"
        route-key="/rail-transit/trackside-ap-business"
        :data="page?.excluded_items || []"
        :columns="excludedColumns"
        :row-key="excludedRowKey"
        height="460"
        empty-text="没有排除项"
      />
    </el-dialog>
    <el-dialog v-model="unmatchedVisible" :title="`${unmatchedLabel}的在线 AP`" width="min(1480px, 96vw)">
      <NcDataTable
        table-id="trackside-ap-business-unmatched-online"
        route-key="/rail-transit/trackside-ap-business"
        :data="page?.unmatched_online_items || []"
        :columns="unmatchedColumns"
        :row-key="onlineResourceRowKey"
        height="460"
        empty-text="没有未完成关联的在线 AP"
      />
    </el-dialog>
    <TracksideApWpsConfigDialog
      v-if="wpsSyncFeatureEnabled"
      v-model="wpsConfigVisible"
      :targets="wpsTargets"
      :site-id="wpsSiteId"
      @targets-updated="handleWpsTargetsUpdated"
    />
  </section>
</template>

<style scoped>
.native-optical-batch-raw { max-height: 16rem; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
.native-placement-detail { display: block; color: var(--nc-text-muted); }
.trackside-page{display:flex;height:100%;min-height:0;min-width:0;overflow:hidden;flex-direction:column;gap:7px}
.page-heading,.actions,.toolbar,.pagination,.scope-summary{display:flex;align-items:center;gap:10px}
.page-heading,.pagination{flex:none;justify-content:space-between}
.page-heading h1{margin:0 0 2px}.page-heading p{margin:0;color:var(--el-text-color-secondary)}
.eyebrow{color:var(--el-color-primary)!important;font-size:12px;font-weight:700;letter-spacing:0}
.actions,.toolbar,.scope-summary{flex-wrap:wrap}.scope-summary{min-height:22px;overflow:hidden;color:var(--el-text-color-secondary);font-size:12px;line-height:20px;white-space:nowrap}.scope-summary strong{color:var(--el-text-color-primary)}.scope-summary>span{flex:none}.scope-summary .el-button{padding:0;font-size:12px}.freshness-line{overflow:hidden;text-overflow:ellipsis}.freshness-line b{color:var(--el-color-warning);font-weight:600}.freshness-warning{color:var(--el-color-warning)}
.kpi-strip,.content-card,.diagnostic-summary{background:var(--el-bg-color);border:1px solid var(--el-border-color-lighter);border-radius:8px}
.kpi-strip{display:flex;min-width:0;flex:none;align-items:center;gap:10px;padding:6px 10px}.kpi-primary{display:flex;min-width:0;flex:1;align-items:center;justify-content:space-between;gap:12px;overflow:hidden}.kpi-item{display:flex;min-width:0;align-items:baseline;gap:4px;white-space:nowrap}.kpi-item small{color:var(--el-text-color-secondary);font-size:12px}.kpi-item strong{font-size:16px;line-height:1.15}.kpi-item em{color:var(--el-text-color-secondary);font-size:12px;font-style:normal}.kpi-online strong{color:var(--el-color-success)}.online-overview-optical-problem{align-items:center!important;flex-direction:column;gap:0!important;line-height:1.05}.kpi-secondary{display:flex;flex:none;align-items:center;gap:5px;white-space:nowrap}.kpi-badge{border:1px solid var(--el-border-color);border-radius:10px;color:var(--el-text-color-secondary);font-size:11px;line-height:19px;padding:0 6px}.kpi-secondary .el-button{padding:0}.online-status-error{max-width:180px;overflow:hidden;color:var(--el-color-danger);font-size:12px;text-overflow:ellipsis;white-space:nowrap}
.online-status-optical-problem-header{display:inline-flex;align-items:center;justify-content:center;vertical-align:middle;flex-direction:column;line-height:1.15;white-space:nowrap}
.online-status-summary-optical-problem{align-items:center;display:inline-flex;flex-direction:column;gap:0;line-height:1.15;white-space:nowrap}
.online-status-dialog-content :deep(.el-table__header th.el-table__cell){background:var(--el-color-primary-light-9)!important;color:var(--el-text-color-primary);font-weight:700;text-align:center}
.online-status-dialog-content :deep(.el-table__body td.el-table__cell){border-color:var(--el-border-color-lighter);font-variant-numeric:tabular-nums}
.online-status-dialog-content :deep(.online-status-row-normal td.el-table__cell){background:color-mix(in srgb,var(--el-color-success) 12%,var(--el-bg-color))}
.online-status-dialog-content :deep(.online-status-row-warning td.el-table__cell),.online-status-dialog-content :deep(.online-status-row-alert td.el-table__cell){background:color-mix(in srgb,var(--el-color-warning) 16%,var(--el-bg-color))}
.online-status-dialog-content :deep(.online-status-row-optical td.el-table__cell){background:color-mix(in srgb,var(--el-color-danger) 11%,var(--el-bg-color))}
.online-status-dialog-content :deep(.el-table__footer-wrapper td.el-table__cell){background:color-mix(in srgb,var(--el-color-primary) 9%,var(--el-bg-color));font-weight:700}
.online-status-dialog-content :deep(.el-table__body tr:hover > td.el-table__cell){filter:brightness(.97)}
.diagnostic-summary{display:flex;min-width:0;flex:none;align-items:center;gap:10px;padding:6px 10px}.diagnostic-title{flex:none;font-size:13px}.diagnostic-items{display:flex;min-width:0;flex:1;align-items:center;gap:4px;overflow:hidden}.diagnostic-item{border:0;background:transparent;color:var(--el-text-color-secondary);cursor:pointer;font:inherit;font-size:12px;line-height:22px;padding:0 6px;white-space:nowrap}.diagnostic-item:not(:last-child)::after{content:'|';margin-left:10px;color:var(--el-border-color)}.diagnostic-item b{font-weight:600}.diagnostic-warning{color:var(--el-color-warning)}.diagnostic-danger{color:var(--el-color-danger)}.diagnostic-toggle{flex:none;padding:0;white-space:nowrap}
.content-card{display:flex;min-height:0;min-width:0;flex:1;flex-direction:column;padding:8px 10px;overflow:hidden}.business-table-host{min-height:0;min-width:0;flex:1;overflow:hidden}.toolbar{position:relative;z-index:1;flex:none;margin-bottom:5px}.toolbar .el-input{width:230px}.station-select{width:260px}.refresh-indicator{color:var(--el-color-primary);font-size:13px}.work-scope-filter-hint{color:var(--el-text-color-secondary);font-size:12px}.pagination{flex-wrap:wrap;padding-top:6px}.optical-normal{color:var(--el-color-success)}.optical-notice,.optical-warning{color:var(--el-color-warning)}.optical-alarm,.optical-link-abnormal,.optical-link-down,.optical-no-light,.optical-offline{color:var(--el-color-danger);font-weight:600}.optical-no-module,.optical-missing,.optical-skipped,.optical-not-collected,.optical-unknown{color:var(--el-text-color-secondary)}
.scope-rule-hint{margin:0 0 10px;color:var(--el-text-color-secondary);font-size:12px;line-height:1.6}
.trackside-concurrency-select{width:112px}
@media(max-height:850px) and (min-width:1001px){.trackside-page{gap:5px}.page-heading h1{font-size:20px}.page-heading>div:first-child>p:last-child{display:none}.scope-summary{min-height:19px;line-height:18px}.kpi-strip{padding:4px 8px}.kpi-primary{gap:8px}.kpi-item small{font-size:11px}.kpi-item strong{font-size:14px}.kpi-secondary{gap:3px}.kpi-badge{line-height:17px;padding:0 5px}.diagnostic-summary{padding:3px 8px}.diagnostic-item{line-height:20px}.content-card{padding:6px 8px}.toolbar{margin-bottom:4px}.pagination{padding-top:4px}}
@media(max-height:700px) and (min-width:1001px){.page-heading .eyebrow{display:none}.scope-summary{font-size:11px}.kpi-strip{padding:3px 6px}.kpi-primary{gap:6px}.kpi-item small{font-size:10px}.kpi-item strong{font-size:13px}.kpi-badge{font-size:10px}.diagnostic-title,.diagnostic-item{font-size:11px}.toolbar .el-input{width:200px}.station-select{width:220px}}
@media(max-width:1300px){.kpi-strip{align-items:flex-start;flex-direction:column;gap:4px}.kpi-primary{width:100%;justify-content:flex-start;overflow-x:auto}.kpi-secondary{width:100%;overflow-x:auto}.diagnostic-items{overflow-x:auto}}
@media(max-width:1000px){.page-heading{align-items:flex-start;flex-direction:column}.kpi-primary{flex-wrap:wrap}.content-card{padding:8px}.online-status-dialog-meta{align-items:flex-start;flex-direction:column;gap:4px}}
</style>
