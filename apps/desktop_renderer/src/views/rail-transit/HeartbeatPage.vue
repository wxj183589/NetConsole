<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { t } from '../../i18n/runtime'
import { apiErrorDetail } from '../../api/client'
import { isFeatureEnabled, isFeatureVisible } from '../../features'
import { applyGroundHeartbeatInventory, getGroundHeartbeat, previewGroundHeartbeatInventory, requestGroundSyslogControl } from '../../api/groundUnattended'
import { useExternalTerminalLauncher } from '../../composables/useExternalTerminalLauncher'
import { useDeviceConsoleTab } from '../../composables/useDeviceConsoleTab'
import { downloadBackendResource, getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { exportDefinition } from '../../platform/exportActionRegistry'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import {
  getIntegerHeartbeatCurrent, getIntegerHeartbeatHistory, getIntegerHeartbeatHistoryRaw, getIntegerHeartbeatHistoryScope, getIntegerHeartbeatReadback, getIntegerHeartbeatStatus,
  integerHeartbeatIdText, startIntegerHeartbeat, stopIntegerHeartbeat,
  type IntegerHeartbeatCurrent, type IntegerHeartbeatFact, type IntegerHeartbeatHistoryItem, type IntegerHeartbeatHistoryScope,
  type IntegerHeartbeatHistoryScopeDiscovery, type IntegerHeartbeatScope, type IntegerHeartbeatStatus,
} from '../../api/v2IntegerHeartbeat'
import { listIntegerCatalogDevices, getIntegerCatalogDevice, type IntegerWireId, type IntegerCatalogDevice, type IntegerCatalogDeviceDetail } from '../../api/v2IntegerCatalog'
import type { NcTableColumn } from '../../components/table'
import type { GroundEndpoint, GroundPingTarget, GroundTrain, GroundHeartbeatPage, GroundHeartbeatMr, GroundHeartbeatTrain, GroundHeartbeatInventoryAction, GroundHeartbeatInventoryPreview } from '../../types/groundUnattended'
import MrMonitoringDrawer from '../../components/ground-unattended/MrMonitoringDrawer.vue'
import NcContextMenu from '../../components/NcContextMenu.vue'
import { useGroundContext } from './useGroundUnattended'
const props = defineProps<{
  nativeOnly?: boolean; nativeStartBlocked?: boolean
  trains: GroundTrain[]; pingTargets: GroundPingTarget[]; trainColumns: NcTableColumn<GroundTrain>[]; pingColumns: NcTableColumn<GroundPingTarget>[]
  trainTableMaxHeight?: string | number; pingTableMaxHeight?: string | number; trainFilter: string
  pingFilter: { query: string; endpoint: string; station: string; section: string; minLoss: number }
  locationStats: { ap: number; station: number; unmatched: number; excluded: number }
  statusLabel: (value: unknown) => string; statusType: (value: string) => string
  endpoint: (row: GroundTrain, role: 'CT' | 'CW') => GroundEndpoint | undefined
  endpointRadioTooltip: (row: GroundTrain, role: 'CT' | 'CW') => string; controlSourceLabel: (value: unknown) => string
}>()
const emit = defineEmits<{
  (event: 'update:trainFilter', value: string): void; (event: 'update:pingFilter', value: typeof props.pingFilter): void
  (event: 'refresh'): void; (event: 'show-train', row: GroundTrain): void; (event: 'toggle-priority', row: GroundTrain): void
  (event: 'toggle-enabled', row: GroundTrain): void; (event: 'show-ping-series', row: GroundPingTarget): void; (event: 'quick-ping', mrUuid: string): void
}>()
const { activeTab, pageVisible, pageActivated, selectedRunId, quickContextRevision, profile } = useGroundContext()
const heartbeat = ref<GroundHeartbeatPage | null>(null), heartbeatError = ref(''), loading = ref(false)
const search = ref(props.trainFilter), statusFilter = ref(''), station = ref(''), role = ref(''), abnormalOnly = ref(false), page = ref(1), pageSize = ref(50)
const onlineOnly = ref(true), selectedSyslogMrs = ref<string[]>([]), syslogBusy = ref(false)
const paused = ref(false), managementBusy = ref(false), managementPreview = ref<GroundHeartbeatInventoryPreview | null>(null), managementError = ref('')
const managementEnabled = computed(() => isFeatureEnabled('capability.ground_unattended.heartbeat_inventory_manage'))
const selectedMr = ref<GroundHeartbeatMr | null>(null), selectedSection = ref('all')
const menu = ref<{ mr: GroundHeartbeatMr; x: number; y: number } | null>(null)
const viewMode = ref<'vehicles' | 'aps'>('vehicles')
const mounted = ref(false), active = computed(() => mounted.value && pageVisible.value && pageActivated.value && activeTab.value === 'heartbeat')
const heartbeatMrs = computed(() => heartbeat.value?.mrs || [])
const nativeRuntimeRevision = ref(0)
const nativeRuntimeAvailable = ref(true)
const nativeAtEntry = Boolean(getRuntimeConfig().integerPersistentReadOnly)
const nativeMode = computed(() => { nativeRuntimeRevision.value; return props.nativeOnly === true || nativeAtEntry || Boolean(getRuntimeConfig().integerPersistentReadOnly) })
const nativeScope = ref<IntegerHeartbeatScope>()
const nativeStatus = ref<IntegerHeartbeatStatus>()
const nativeStatusCurrent = ref(false)
const nativeDevices = ref<IntegerCatalogDevice[]>([])
const nativeDeviceNext = ref<IntegerWireId | null>(null)
const nativeDeviceDetail = ref<IntegerCatalogDeviceDetail>()
const nativeDeviceId = ref('')
const nativeAddressId = ref('')
const nativeTargetBusy = ref(false)
let nativeTargetRequest: AbortController | undefined
const nativeRuntimeSelection = computed(() => nativeStatus.value?.runtime_selection_required === true)
const nativeSelectedAddress = computed(() => nativeDeviceDetail.value?.addresses.items.find(row => String(row.address_id) === nativeAddressId.value))
const nativeSelectionAllowed = computed(() => nativeRuntimeSelection.value && nativeStatusCurrent.value
  && nativeStatus.value?.runtime_admission === true && nativeStatus.value.drained && !nativeBusy.value && !nativeTargetBusy.value)
const nativeBusy = ref<'status' | 'start' | 'stop' | 'readback' | ''>('')
const nativeMayNeedStop = ref(false)
const nativeError = ref('')
const nativeFacts = ref<IntegerHeartbeatFact[]>([])
const nativeCurrent = ref<IntegerHeartbeatCurrent>()
const nativeHistoryScope = ref<IntegerHeartbeatHistoryScope>()
const nativeHistory = ref<IntegerHeartbeatHistoryItem[]>([])
const nativeHistoryState = ref<'idle' | 'loading' | 'ready' | 'unavailable' | 'failed'>('idle')
const nativeHistoryError = ref('')
type NativeRawHistoryPreview = { sequence: string; text: string }
const nativeRawHistory = ref<NativeRawHistoryPreview | null>(null)
const nativeRawHistorySequence = ref<string | null>(null)
const nativeRawHistoryError = ref('')
const nativeRawHistorySaving = ref<NativeRawHistoryPreview | null>(null)
const nativeHistoryRange = ref<Date[] | null>([])
const nativeHistoryHasMore = ref(false)
const nativeHistoryCursor = ref<IntegerWireId | null>(null)
let nativeRequest: AbortController | undefined
let nativeHistoryRequest: AbortController | undefined
let nativeRawHistoryRequest: AbortController | undefined
let removeNativeRuntimeListener: (() => void) | undefined
let nativeGeneration = 0
let nativeStatusTimer: ReturnType<typeof setTimeout> | undefined
let nativeCurrentTimer: ReturnType<typeof setTimeout> | undefined
const quickPingVisible = computed(() => isFeatureVisible('ground_unattended.quick_ping') && isFeatureVisible('capability.ground_unattended.quick_ping'))
const quickPingEnabled = computed(() => isFeatureEnabled('ground_unattended.quick_ping') && isFeatureEnabled('capability.ground_unattended.quick_ping'))
const terminalEnabled = computed(() => isFeatureEnabled('capability.desktop_native_integration'))
const terminal = useExternalTerminalLauncher()
const { openDeviceConsoleTab } = useDeviceConsoleTab()
const internalTerminalEnabled = computed(() => isFeatureEnabled('module.console'))
let generation = 0, controller: AbortController | null = null, timer: ReturnType<typeof setTimeout> | undefined, debounce: ReturnType<typeof setTimeout> | undefined
let pollDelayMs = 3000
const labels: Record<string, string> = { ONLINE: '在线', OFFLINE: '离线', OFFLINE_PENDING: '待确认', RECOVERING: '恢复中', UNKNOWN: '待检测', STALE: '数据过期', PAUSED: '已暂停', STOPPED: '已停止', BOTH_ONLINE: '双端在线', CT_ONLY: '仅 CT 可达', CW_ONLY: '仅 CW 可达', BOTH_UNREACHABLE_PENDING: '双端待确认', TRAIN_OFFLINE: '整车离线', SINGLE_ONLINE: '单端在线', SINGLE_OFFLINE: '单端离线', SINGLE_UNREACHABLE_PENDING: '单端待确认' }
const dataStateLabels: Record<string, string> = { NO_INVENTORY: '暂无监测设备', DISABLED: '心跳监测已停用', STOPPED: '心跳监测已停止', NOT_STARTED: '监测任务未启动', INITIALIZING: '心跳任务初始化中', RUNNING: '正在实时检测', PAUSED: '心跳任务已暂停', STALE: '数据已过期', WAITING_FOR_SAMPLES: '设备已生成，等待首个采样', HEARTBEAT_DEGRADED: '心跳检测异常，正在重试', ERROR: '心跳任务异常' }
function stateLabel(value: string): string { return t(`ground.monitor.state_${value}`, labels[value] || value) }
function stateType(value: string): 'success' | 'danger' | 'warning' | 'info' { return ['ONLINE', 'BOTH_ONLINE', 'SINGLE_ONLINE'].includes(value) ? 'success' : ['OFFLINE', 'TRAIN_OFFLINE', 'SINGLE_OFFLINE'].includes(value) ? 'danger' : ['UNKNOWN', 'STOPPED'].includes(value) ? 'info' : 'warning' }
function mrFor(trainId: string, role: string): GroundHeartbeatMr | undefined { return heartbeatMrs.value.find((mr) => mr.train_id === trainId && mr.role === role) }
function statusText(value: string | undefined): string { return value ? t(`ground.monitor.data_${value}`, dataStateLabels[value] || value) : '加载中' }
function displayMrStatus(mr: GroundHeartbeatMr): string { return dataState.value === 'PAUSED' ? 'PAUSED' : ['DISABLED', 'STOPPED'].includes(dataState.value) ? 'STOPPED' : dataState.value === 'STALE' ? 'STALE' : mr.status }
function displayTrainStatus(train: GroundTrain | GroundHeartbeatTrain): string { return dataState.value === 'PAUSED' ? 'PAUSED' : ['DISABLED', 'STOPPED'].includes(dataState.value) ? 'STOPPED' : dataState.value === 'STALE' ? 'STALE' : ('status' in train ? train.status : 'UNKNOWN') }
function endpointName(mr: GroundHeartbeatMr): string { return mr.mr_name || mr.mr_uuid }
function associatedAps(mr: GroundHeartbeatMr) { return mr.associated_aps || [] }
function visibleAps(mr: GroundHeartbeatMr) { return associatedAps(mr).slice(0, 3) }
function hiddenApCount(mr: GroundHeartbeatMr) { return Math.max(0, associatedAps(mr).length - visibleAps(mr).length) }
function stationNames(mr: GroundHeartbeatMr): string[] { return Array.from(new Set([...(mr.associated_stations || []), ...(mr.station ? [mr.station] : [])])) }
function apSummary(mr: GroundHeartbeatMr): string { return associatedAps(mr).map((ap) => ap.name || ap.bssid || ap.mac).filter(Boolean).join('、') }
const apRows = computed(() => heartbeatMrs.value.slice().sort((a, b) => `${a.train_no}-${a.role}`.localeCompare(`${b.train_no}-${b.role}`, undefined, { numeric: true })))
const syslogRows = computed(() => apRows.value.filter((mr) => (!onlineOnly.value || mr.status === 'ONLINE') && (!role.value || mr.role === role.value)))
const selectableSyslogRows = computed(() => syslogRows.value.filter((mr) => !!mr.management_ip?.trim()))
const dataState = computed(() => heartbeat.value?.data_state || '')
const joinAllowed = computed(() => dataState.value === 'RUNNING' && selectedSyslogMrs.value.some((id) => selectableSyslogRows.value.some((mr) => mr.mr_uuid === id && mr.status === 'ONLINE')))
const exitAllowed = computed(() => selectedSyslogMrs.value.some((id) => selectableSyslogRows.value.some((mr) => mr.mr_uuid === id && ['CONFIGURED', 'FAILED', 'UNKNOWN'].includes(mr.syslog_status || ''))))
const dataStateMessage = computed(() => heartbeat.value?.data_state_message || '')
const heartbeatStats = computed(() => heartbeat.value?.heartbeat_statistics)
const nativeStatusLabel = computed(() => !nativeStatusCurrent.value
  ? (nativeStatus.value || nativeMayNeedStop.value ? '未确认' : '未读取') : ({
  READY: '就绪', RUNNING: '运行中', STOPPED: '已停止', COMPLETED: '已完成', FAILED: '失败', DRAIN_UNCONFIRMED: '停止未确认',
} as Record<string, string>)[nativeStatus.value?.state || ''] || '未读取')
const nativeCurrentLabel = computed(() => {
  const current = nativeCurrent.value
  if (current?.status === 'UNKNOWN' || current?.fresh_for_ms == null) return '未能确认当前状态'
  if (current.fresh_for_ms === 0) return '观测已过期'
  return current.status === 'REPLY' ? '最新收到回复' : '最新未收到回复'
})
const nativeCanStart = computed(() => !props.nativeStartBlocked && !nativeBusy.value && nativeStatusCurrent.value
  && nativeStatus.value?.drained && (nativeRuntimeSelection.value
    ? nativeSelectionAllowed.value && ['READY','COMPLETED','STOPPED','FAILED'].includes(nativeStatus.value.state)
      && !!nativeDeviceDetail.value && !nativeDeviceDetail.value.device.retired && !!nativeSelectedAddress.value
    : nativeStatus.value.state === 'READY'))
const nativeCanStop = computed(() => nativeBusy.value !== 'stop' && nativeMayNeedStop.value)
const nativeCanReadback = computed(() => !nativeBusy.value && nativeStatusCurrent.value && Boolean(nativeStatus.value)
  && nativeStatus.value!.state !== 'RUNNING' && nativeStatus.value!.run_id !== null)
const nativeVisibleHistory = computed(() => {
  const [start, end] = nativeHistoryRange.value ?? []
  if (!start || !end) return nativeHistory.value
  const lower = start.getTime(), upper = end.getTime()
  return nativeHistory.value.filter((item) => {
    if (!item.fact) return false
    const timestamp = Date.parse(item.fact.received_at)
    return Number.isFinite(timestamp) && timestamp >= lower && timestamp < upper
  })
})
const nativeHistoryUnfilterableRawCount = computed(() => {
  const [start, end] = nativeHistoryRange.value ?? []
  if (!start || !end) return 0
  return nativeHistory.value.filter(item => item.projection === 'RAW_ONLY').length
})
function nativeErrorText(cause: unknown, operation: 'status' | 'start' | 'stop' | 'readback'): string {
  const detail = apiErrorDetail(cause)
  if (detail.status === 401) return '当前会话未认证，未取得 Heartbeat 数据。'
  if (detail.status === 403) return '当前工作区暂未授权 Heartbeat。'
  if (detail.status === 409 && operation === 'stop' && detail.message.includes('Heartbeat belongs to unattended capture or an existing stop')) return '当前 Heartbeat 由无人值守任务管理或停止正在进行，请在任务中心或无人值守中确认。'
  if (detail.status === 409) return 'Heartbeat 当前范围已变化，请刷新局点后重试。'
  if (detail.status === 503) return operation === 'stop' ? '停止尚未确认完成，请刷新状态或再次停止。' : 'Heartbeat 当前不可用，请稍后重试。'
  return operation === 'readback' ? 'Heartbeat 数据暂时不可用，请稍后重试。' : 'Heartbeat 请求失败，请稍后重试。'
}
function formatUserDateTime(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
  }).format(date)
}
function currentNativeScope(): IntegerHeartbeatScope | undefined {
  const scope = getRuntimeConfig().integerPersistentReadOnly
  const site = activeSiteContext.value
  if (!nativeRuntimeAvailable.value || !scope || siteContextState.value === 'switching'
    || (props.nativeOnly && (!site || siteContextState.value !== 'ready' || site.revision !== scope.launchId)) || (site && site.siteId !== scope.siteId)) return undefined
  return scope
}
function isCurrentNativeScope(scope: IntegerHeartbeatScope): boolean {
  const current = currentNativeScope()
  return current?.siteId === scope.siteId && current.launchId === scope.launchId
    && nativeScope.value?.siteId === scope.siteId && nativeScope.value?.launchId === scope.launchId
}
function clearNativeHistoryRows(): void {
  nativeRawHistoryRequest?.abort(); nativeRawHistoryRequest = undefined
  nativeRawHistory.value = null; nativeRawHistorySequence.value = null; nativeRawHistoryError.value = ''
  nativeHistory.value = []; nativeHistoryHasMore.value = false; nativeHistoryCursor.value = null
}
function setNativeCurrent(row?: IntegerHeartbeatCurrent): void {
  if (nativeCurrentTimer) clearTimeout(nativeCurrentTimer)
  nativeCurrentTimer = undefined
  nativeCurrent.value = row
  if (row?.fresh_for_ms && row.fresh_for_ms > 0) {
    nativeCurrentTimer = setTimeout(() => {
      nativeCurrentTimer = undefined
      nativeCurrent.value = { ...row, fresh_for_ms: 0 }
    }, row.fresh_for_ms)
  }
}
function resetNative(message = ''): void {
  nativeGeneration += 1
  nativeRequest?.abort(); nativeHistoryRequest?.abort(); resetNativeTarget()
  clearNativeHistoryRows()
  if (nativeStatusTimer) clearTimeout(nativeStatusTimer)
  nativeStatusTimer = undefined
  nativeRequest = undefined; nativeHistoryRequest = undefined
  nativeScope.value = undefined; nativeStatus.value = undefined; nativeStatusCurrent.value = false
  nativeBusy.value = ''; nativeMayNeedStop.value = false; nativeError.value = message; nativeFacts.value = []; setNativeCurrent()
  nativeHistoryScope.value = undefined; nativeHistoryState.value = message ? 'failed' : 'idle'
  nativeHistoryError.value = ''; nativeHistoryRange.value = []
}
function discoverNativeHistoryScope(result: IntegerHeartbeatHistoryScopeDiscovery, scope: IntegerHeartbeatScope): IntegerHeartbeatHistoryScope | undefined {
  if (result.site_id === undefined || result.launch_id === undefined) return undefined
  if (String(result.site_id) !== String(scope.siteId) || result.launch_id !== scope.launchId) throw new Error('Heartbeat 历史范围与当前局点不匹配')
  if (result.prior_launch_id === undefined && result.run_id === undefined) return undefined
  if (result.prior_launch_id === undefined || result.run_id === undefined
    || result.prior_launch_id === scope.launchId || integerHeartbeatIdText(result.run_id) === null) throw new Error('Heartbeat 历史范围不完整')
  return { priorLaunchId: result.prior_launch_id, runId: result.run_id }
}
async function loadNativeHistory(afterSequence?: IntegerWireId): Promise<void> {
  const scope = nativeScope.value, historyScope = nativeHistoryScope.value
  if (!scope || !isCurrentNativeScope(scope) || !historyScope) { nativeHistoryState.value = 'unavailable'; return }
  nativeHistoryRequest?.abort()
  if (afterSequence === undefined) clearNativeHistoryRows()
  const request = nativeHistoryRequest = new AbortController()
  nativeHistoryState.value = 'loading'; nativeHistoryError.value = ''
  try {
    const result = await getIntegerHeartbeatHistory(scope, historyScope.priorLaunchId, String(historyScope.runId), {
      afterSequence, limit: 32, signal: request.signal,
    })
    if (request.signal.aborted || !isCurrentNativeScope(scope)) return
    nativeHistory.value = afterSequence === undefined ? result.items : [...nativeHistory.value, ...result.items]
    nativeHistoryHasMore.value = result.has_more; nativeHistoryCursor.value = result.next_cursor; nativeHistoryState.value = 'ready'
  } catch (cause) {
    if (request.signal.aborted || !isCurrentNativeScope(scope)) return
    const { status } = apiErrorDetail(cause)
    const canRetryPage = afterSequence !== undefined && (status === 0 || status >= 500)
    if (!canRetryPage) clearNativeHistoryRows()
    nativeHistoryState.value = 'failed'
    nativeHistoryError.value = canRetryPage
      ? t('ground.heartbeat.history_continue_failed', '继续加载失败，已读取记录保持不变。')
      : cause instanceof Error ? cause.message : '历史记录暂时不可用，请稍后重试。'
  } finally { if (nativeHistoryRequest === request) nativeHistoryRequest = undefined }
}
async function loadNativeHistoryRaw(item: IntegerHeartbeatHistoryItem): Promise<void> {
  const scope = nativeScope.value, historyScope = nativeHistoryScope.value
  const selected = nativeHistory.value.find(row => String(row.sequence) === String(item.sequence) && row.projection === item.projection)
  if (!scope || !historyScope || !selected || !isCurrentNativeScope(scope) || nativeRawHistorySequence.value !== null) return
  nativeRawHistoryRequest?.abort()
  const request = nativeRawHistoryRequest = new AbortController()
  const sequence = String(selected.sequence)
  nativeRawHistory.value = null; nativeRawHistoryError.value = ''; nativeRawHistorySequence.value = sequence
  try {
    const bytes = await getIntegerHeartbeatHistoryRaw(scope, historyScope.priorLaunchId, String(historyScope.runId), selected, request.signal)
    if (request.signal.aborted || nativeRawHistoryRequest !== request || !isCurrentNativeScope(scope)) return
    nativeRawHistory.value = { sequence, text: new TextDecoder('utf-8').decode(bytes) }
  } catch (cause) {
    if (request.signal.aborted || nativeRawHistoryRequest !== request || !isCurrentNativeScope(scope)) return
    nativeRawHistoryError.value = cause instanceof Error ? cause.message : 'Heartbeat Raw 历史证据暂不可用。'
  } finally {
    if (nativeRawHistoryRequest === request) {
      nativeRawHistoryRequest = undefined
      nativeRawHistorySequence.value = null
    }
  }
}
async function saveNativeHistoryRaw(item: IntegerHeartbeatHistoryItem): Promise<void> {
  const scope = nativeScope.value, historyScope = nativeHistoryScope.value
  const preview = nativeRawHistory.value
  const sequence = String(item.sequence)
  const selected = nativeHistory.value.find(row => String(row.sequence) === sequence && row.projection === item.projection)
  if (!scope || !historyScope || !selected || preview?.sequence !== sequence
    || !isCurrentNativeScope(scope) || nativeRawHistorySaving.value !== null) return
  nativeRawHistorySaving.value = preview
  nativeRawHistoryError.value = ''
  try {
    const definition = exportDefinition('rail.heartbeat_history_raw')
    const result = await downloadBackendResource({
      apiPath: '/api/v2/integer/heartbeat/history',
      query: {
        site_id: String(scope.siteId), launch_id: scope.launchId,
        prior_launch_id: historyScope.priorLaunchId, run_id: String(historyScope.runId), sequence,
      },
      suggestedName: 'heartbeat-' + historyScope.runId + '-' + sequence + '.raw', filters: definition.filters,
    })
    if (!isCurrentNativeScope(scope) || nativeRawHistory.value !== preview) return
    nativeRawHistoryError.value = result.status === 'saved' ? 'Heartbeat 历史 Raw 已保存。'
      : result.status === 'cancelled' ? '已取消 Heartbeat Raw 保存。'
        : result.status === 'started' ? '已发起 Heartbeat Raw 保存，尚未确认完成。'
          : result.error || 'Heartbeat Raw 保存未完成。'
  } catch {
    if (isCurrentNativeScope(scope) && nativeRawHistory.value === preview) nativeRawHistoryError.value = 'Heartbeat Raw 保存失败，可重试。'
  } finally {
    nativeRawHistorySaving.value = null
  }
}
async function readNativeFacts(scope: IntegerHeartbeatScope, request: AbortController): Promise<void> {
  const result = await getIntegerHeartbeatReadback(scope, request.signal)
  if (request.signal.aborted || !isCurrentNativeScope(scope)) return
  if (integerHeartbeatIdText(result.run_id) !== integerHeartbeatIdText(nativeStatus.value?.run_id)) throw new Error('Heartbeat 数据与当前运行不匹配')
  const target = nativeStatus.value?.target
  if (nativeRuntimeSelection.value && (!target || result.readback.some(row => String(row.device_id) !== String(target.device_id)
    || String(row.address_id) !== String(target.address_id) || row.role !== target.role
    || String(row.source_id) !== String(target.source_id) || String(row.generation_id) !== String(target.generation_id))))
    throw new Error('Heartbeat 数据与实际接纳目标不匹配')
  nativeFacts.value = result.readback
}
async function readNativeCurrent(scope: IntegerHeartbeatScope, request: AbortController): Promise<void> {
  const target = nativeStatus.value?.target
  if (!nativeRuntimeSelection.value || !target) return
  const { device_id, address_id, role, source_id, generation_id } = target
  const requestedAt = performance.now()
  const current = await getIntegerHeartbeatCurrent(scope, [{ device_id, address_id, role, source_id, generation_id }], request.signal)
    .catch(cause => {
      const { status } = apiErrorDetail(cause)
      if ([401, 403, 409].includes(status) && !request.signal.aborted && isCurrentNativeScope(scope)) setNativeCurrent()
      throw cause
    })
  if (request.signal.aborted || !isCurrentNativeScope(scope)) return
  const row = current.current[0]
  const elapsedMs = Math.ceil(performance.now() - requestedAt)
  setNativeCurrent(row?.fresh_for_ms == null ? row : { ...row, fresh_for_ms: Math.max(0, row.fresh_for_ms - elapsedMs) })
}
async function readNativeWindowEvidence(scope: IntegerHeartbeatScope, request: AbortController): Promise<void> {
  nativeFacts.value = []
  const results = await Promise.allSettled([readNativeFacts(scope, request), readNativeCurrent(scope, request)])
  const failed = results.find(result => result.status === 'rejected')
  if (failed && !request.signal.aborted && isCurrentNativeScope(scope)) {
    nativeError.value = nativeErrorText(failed.reason, 'readback')
  }
}
async function loadNativeTargets(append = false): Promise<void> {
  const scope = nativeScope.value
  if (!scope || !isCurrentNativeScope(scope) || !nativeRuntimeSelection.value || nativeTargetBusy.value) return
  const cursor = append ? nativeDeviceNext.value : undefined
  if (append && cursor === null) return
  const request = nativeTargetRequest = new AbortController(), generation = nativeGeneration
  nativeTargetBusy.value = true
  try {
    const result = await listIntegerCatalogDevices(String(scope.siteId), { limit: 500, ...(cursor ? {afterId:cursor} : {}), signal: request.signal })
    if (request.signal.aborted || generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
    if (String(result.site_id) !== String(scope.siteId) || result.launch_id !== scope.launchId
      || result.items.length > 500 || result.has_more && (integerHeartbeatIdText(result.next_cursor) === null || String(result.next_cursor) === String(cursor)))
      throw new Error('设备目录与当前局点不匹配')
    const fresh = result.items.filter(row => !row.retired)
    nativeDevices.value = append ? [...nativeDevices.value, ...fresh.filter(row => !nativeDevices.value.some(old => String(old.device_id) === String(row.device_id)))] : fresh
    nativeDeviceNext.value = result.next_cursor
  } catch {
    if (generation === nativeGeneration && !request.signal.aborted) nativeError.value = '当前设备目录暂不可读取。'
  } finally { if (nativeTargetRequest === request) { nativeTargetRequest = undefined; nativeTargetBusy.value = false } }
}
async function selectNativeDevice(id: unknown): Promise<void> {
  const scope = nativeScope.value
  if (typeof id !== 'string' || !scope || !isCurrentNativeScope(scope) || !nativeSelectionAllowed.value
    || !nativeDevices.value.some(row => String(row.device_id) === id)) return
  const generation = nativeGeneration, request = nativeTargetRequest = new AbortController()
  nativeDeviceId.value = id; nativeAddressId.value = ''; nativeDeviceDetail.value = undefined
  nativeTargetBusy.value = true
  try {
    const detail = await getIntegerCatalogDevice(String(scope.siteId), id, { signal: request.signal })
    if (request.signal.aborted || generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
    if (String(detail.site_id) !== String(scope.siteId) || detail.launch_id !== scope.launchId || String(detail.device.device_id) !== id || detail.device.retired)
      throw new Error('设备详情与当前局点不匹配')
    nativeDeviceDetail.value = detail
  } catch {
    if (generation === nativeGeneration && !request.signal.aborted) nativeError.value = '当前设备管理地址暂不可读取。'
  } finally { if (nativeTargetRequest === request) { nativeTargetRequest = undefined; nativeTargetBusy.value = false } }
}
function selectNativeAddress(id: unknown): void {
  if (typeof id === 'string' && nativeSelectionAllowed.value && nativeDeviceDetail.value?.addresses.items.some(row => String(row.address_id) === id))
    nativeAddressId.value = id
}
function resetNativeTarget(): void {
  nativeTargetRequest?.abort(); nativeTargetRequest = undefined; nativeTargetBusy.value = false
  nativeDevices.value = []; nativeDeviceNext.value = null; nativeDeviceDetail.value = undefined
  nativeDeviceId.value = ''; nativeAddressId.value = ''
}
function scheduleNativeStatus(): void {
  if (nativeStatusTimer) clearTimeout(nativeStatusTimer)
  nativeStatusTimer = undefined
  if (!active.value || !nativeMode.value || nativeStatus.value?.state !== 'RUNNING') return
  nativeStatusTimer = setTimeout(() => { nativeStatusTimer = undefined; void performNative('status') }, 1000)
}
async function performNative(operation: 'status' | 'start' | 'stop' | 'readback'): Promise<void> {
  const scope = nativeScope.value
  if (!scope || !isCurrentNativeScope(scope) || (nativeBusy.value && operation !== 'stop')) return
  if (operation === 'start' && !nativeCanStart.value) return
  if (operation === 'stop' && !nativeCanStop.value) return
  if (operation === 'readback' && !nativeCanReadback.value) return
  nativeRequest?.abort()
  const request = nativeRequest = new AbortController()
  const generation = nativeGeneration
  nativeBusy.value = operation; nativeError.value = ''
  if (operation === 'start' || operation === 'stop') nativeStatusCurrent.value = false
  if (operation === 'start') { nativeMayNeedStop.value = true; nativeFacts.value = []; setNativeCurrent() }
  try {
    if (operation === 'readback') {
      await readNativeWindowEvidence(scope, request)
    } else {
      const result = operation === 'start'
        ? nativeRuntimeSelection.value
          ? await startIntegerHeartbeat(scope, request.signal, {deviceId:nativeDeviceId.value, addressId:nativeAddressId.value})
          : await startIntegerHeartbeat(scope, request.signal)
        : operation === 'stop'
          ? await stopIntegerHeartbeat(scope, request.signal)
          : await getIntegerHeartbeatStatus(scope, request.signal)
      if (request.signal.aborted || generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
      if (operation === 'start' && nativeRuntimeSelection.value && (!result.target
        || String(result.target.device_id) !== nativeDeviceId.value || String(result.target.address_id) !== nativeAddressId.value
        || result.target.role !== nativeSelectedAddress.value?.role || result.target.address !== nativeSelectedAddress.value?.address)) {
        throw new Error('Heartbeat 实际接纳目标与所选地址不匹配')
      }
      const current = nativeCurrent.value
      const { target } = result
      if (current && (!target || current.role !== target.role || (['device_id', 'address_id', 'source_id', 'generation_id'] as const).some(
        key => String(current[key]) !== String(target[key]),
      ))) setNativeCurrent()
      nativeStatus.value = result; nativeStatusCurrent.value = true; nativeMayNeedStop.value = !result.drained
      if (result.state === 'COMPLETED' || (result.drained && target)) await readNativeWindowEvidence(scope, request)
      scheduleNativeStatus()
    }
  } catch (cause) {
    if (!request.signal.aborted && generation === nativeGeneration && isCurrentNativeScope(scope)) {
      nativeStatusCurrent.value = false; nativeError.value = nativeErrorText(cause, operation)
      const code = apiErrorDetail(cause).status
      if (operation === 'start' && (code === 401 || code === 403)) nativeMayNeedStop.value = false
    }
  } finally { if (nativeRequest === request) { nativeRequest = undefined; nativeBusy.value = '' } }
}
async function initializeNative(): Promise<void> {
  if (!nativeMode.value) { resetNative(); return }
  if (props.nativeOnly && !active.value) { resetNative(); return }
  const scope = currentNativeScope()
  if (!scope) { resetNative(siteContextState.value === 'switching' ? '正在切换局点，请稍候。' : '当前局点暂时无法进行 Heartbeat。'); return }
  const generation = ++nativeGeneration
  nativeRequest?.abort(); nativeHistoryRequest?.abort(); resetNativeTarget()
  clearNativeHistoryRows()
  setNativeCurrent()
  if (nativeStatusTimer) clearTimeout(nativeStatusTimer)
  nativeStatusTimer = undefined
  const request = nativeRequest = new AbortController()
  // A different site/launch never inherits stop authority or pagination
  // evidence from the previous admitted owner.
  if (nativeScope.value?.siteId !== scope.siteId || nativeScope.value?.launchId !== scope.launchId) {
    nativeMayNeedStop.value = false; nativeHistoryRange.value = []
  }
  nativeScope.value = scope; nativeStatus.value = undefined; nativeStatusCurrent.value = false; nativeBusy.value = 'status'; nativeError.value = ''
  nativeFacts.value = []; nativeHistoryScope.value = undefined; nativeHistoryState.value = 'idle'; nativeHistoryError.value = ''
  // History is optional evidence, not a prerequisite for the current
  // lifecycle. Do not hold start/stop Busy while its independent lookup runs.
  const discovery = nativeHistoryRequest = new AbortController()
  nativeHistoryState.value = 'loading'
  void (async () => {
    try {
      const result = await getIntegerHeartbeatHistoryScope(scope, discovery.signal)
      if (discovery.signal.aborted || generation !== nativeGeneration
        || nativeHistoryRequest !== discovery || !isCurrentNativeScope(scope)) return
      nativeHistoryScope.value = discoverNativeHistoryScope(result, scope)
      nativeHistoryState.value = nativeHistoryScope.value ? 'idle' : 'unavailable'
    } catch (cause) {
      if (discovery.signal.aborted || generation !== nativeGeneration
        || nativeHistoryRequest !== discovery || !isCurrentNativeScope(scope)) return
      nativeHistoryState.value = apiErrorDetail(cause).status === 403 ? 'unavailable' : 'failed'
      nativeHistoryError.value = 'Heartbeat 历史范围暂不可读取，请稍后重试。'
    } finally { if (nativeHistoryRequest === discovery) nativeHistoryRequest = undefined }
  })()
  try {
    const status = await getIntegerHeartbeatStatus(scope, request.signal)
    if (request.signal.aborted || generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
    nativeStatus.value = status; nativeStatusCurrent.value = true; nativeMayNeedStop.value = !status.drained
    if (status.runtime_selection_required === true) await loadNativeTargets()
    if (status.state === 'COMPLETED' || (status.drained && status.target)) await readNativeWindowEvidence(scope, request)
    scheduleNativeStatus()
  } catch (cause) {
    if (!request.signal.aborted && generation === nativeGeneration && isCurrentNativeScope(scope)) {
      nativeError.value = nativeErrorText(cause, 'status')
    }
  } finally { if (nativeRequest === request) { nativeRequest = undefined; nativeBusy.value = '' } }
}
async function loadHeartbeat(): Promise<void> {
  if (!active.value || nativeMode.value || controller) return
  const current = generation, request = new AbortController(); controller = request; loading.value = true
  try {
    const data = await getGroundHeartbeat('', { signal: request.signal }, { data_mode: 'LIVE_COLLECTION', query: search.value.trim(), status: statusFilter.value, station: station.value, role: role.value, abnormal_only: abnormalOnly.value, page: page.value, page_size: pageSize.value })
    if (current !== generation || !active.value) return
    heartbeat.value = data; heartbeatError.value = ''; pollDelayMs = 3000
  } catch (error) {
    if (current === generation && !request.signal.aborted) {
      heartbeatError.value = error instanceof Error ? error.message : t('ground.v2.dynamic_66', '心跳状态读取失败')
      pollDelayMs = Math.min(pollDelayMs * 2, 30_000)
    }
  } finally {
    if (current === generation) {
      controller = null; loading.value = false
      scheduleNextPoll()
    }
  }
}
function scheduleNextPoll(): void {
  if (timer) clearTimeout(timer)
  timer = undefined
  if (!active.value || paused.value) return
  timer = setTimeout(() => { timer = undefined; void loadHeartbeat() }, pollDelayMs)
}
function stopPolling(): void { generation++; controller?.abort(); controller = null; if (timer) clearTimeout(timer); timer = undefined; if (debounce) clearTimeout(debounce); loading.value = false }
function restart(clear = false): void {
  stopPolling()
  if (clear) { heartbeat.value = null; heartbeatError.value = ''; selectedMr.value = null; menu.value = null }
  if (active.value && !nativeMode.value) void loadHeartbeat()
}
watch(active, (visible) => {
  if (!visible) { selectedMr.value = null; closeMenu(); if (props.nativeOnly) resetNative() }
  restart()
  if (visible && nativeMode.value) void initializeNative()
})
watch([nativeMode, () => activeSiteContext.value?.siteId, () => activeSiteContext.value?.revision, siteContextState], () => {
  if (nativeMode.value) void initializeNative()
  else resetNative()
  restart(true)
})
watch([selectedRunId, quickContextRevision], () => restart(true))
watch(search, () => { if (debounce) clearTimeout(debounce); debounce = setTimeout(() => { page.value = 1; restart() }, 250) })
watch([statusFilter, station, role, abnormalOnly, pageSize], () => { if (page.value !== 1) page.value = 1; else restart() })
watch(page, () => restart())
onMounted(() => {
  removeNativeRuntimeListener = onPlatformRuntimeStatusChanged((status) => {
    nativeRuntimeRevision.value += 1
    nativeRuntimeAvailable.value = !status || status.state === 'ready'
    if (props.nativeOnly && !nativeRuntimeAvailable.value) { resetNative('当前 Heartbeat 运行时暂不可用。'); return }
    void initializeNative()
  })
  mounted.value = true
  if (!props.nativeOnly) void initializeNative()
})
onBeforeUnmount(() => { stopPolling(); resetNative(); removeNativeRuntimeListener?.() })
function refresh(): void { if (nativeMode.value) void initializeNative(); else { restart(); emit('refresh') } }
function toggleRefresh(): void { paused.value = !paused.value; restart() }
async function previewManagement(action: GroundHeartbeatInventoryAction): Promise<void> {
  managementBusy.value = true; managementError.value = ''; managementPreview.value = null
  try { managementPreview.value = await previewGroundHeartbeatInventory(action) }
  catch (error) { managementError.value = error instanceof Error ? error.message : String(error) }
  finally { managementBusy.value = false }
}
async function applyManagement(): Promise<void> {
  const preview = managementPreview.value
  if (!preview || preview.conflict_count || managementBusy.value) return
  managementBusy.value = true; managementError.value = ''
  try {
    await applyGroundHeartbeatInventory(preview.action, preview.revision)
    managementPreview.value = null; ElMessage.success(t('ground.monitor.management_done', '心跳管理操作已完成')); refresh()
  } catch (error) { managementError.value = error instanceof Error ? error.message : String(error); managementPreview.value = null }
  finally { managementBusy.value = false }
}
function closeMenu(): void { menu.value = null }
function openMenu(event: MouseEvent, mr: GroundHeartbeatMr): void {
  event.preventDefault()
  event.stopPropagation()
  const anchor = event.detail === 0 && event.type === 'click' ? (event.currentTarget as HTMLElement).getBoundingClientRect() : null
  menu.value = { mr, x: anchor?.left ?? event.clientX, y: anchor?.bottom ?? event.clientY }
}
function openMonitor(mr: GroundHeartbeatMr, section = 'all'): void { selectedMr.value = mr; selectedSection.value = section; closeMenu() }
function openTrainDetail(train: GroundHeartbeatTrain): void {
  const inventoryTrain = props.trains.find((item) => item.train_id === train.train_id)
  if (inventoryTrain) emit('show-train', inventoryTrain)
  else {
    const mr = mrFor(train.train_id, 'CT') || mrFor(train.train_id, 'CW')
    if (mr) openMonitor(mr)
  }
}
async function openTerminal(mr: GroundHeartbeatMr): Promise<void> {
  closeMenu(); if (!terminalEnabled.value) return
  try {
    const preflight = await terminal.preflightDeviceTerminalTargets([mr.mr_uuid])
    if (!preflight) return
    terminal.showPreflightSkipped(preflight.skippedDevices)
    if (preflight.launchableDevices.length) { const result = await terminal.launchDeviceTerminalTargets(preflight.launchableDevices, preflight.terminalType); if (result) terminal.showLaunchResult(result) }
  } catch (error) { ElMessage.error(error instanceof Error ? error.message : String(error)) }
}
function openInternalTerminal(mr: GroundHeartbeatMr): void {
  closeMenu()
  if (!internalTerminalEnabled.value || !mr.management_ip?.trim()) return
  void Promise.resolve(openDeviceConsoleTab({
    deviceUuid: mr.mr_uuid,
    deviceName: endpointName(mr),
    primaryAddress: mr.management_ip,
  })).catch((error) => ElMessage.error(error instanceof Error ? error.message : '内部终端打开失败'))
}
function toggleSyslogMr(id: string, checked: boolean): void {
  selectedSyslogMrs.value = checked ? Array.from(new Set([...selectedSyslogMrs.value, id])) : selectedSyslogMrs.value.filter((item) => item !== id)
}
function toggleFilteredSyslogMrs(checked: boolean): void {
  const visible = selectableSyslogRows.value.map((mr) => mr.mr_uuid)
  selectedSyslogMrs.value = checked
    ? Array.from(new Set([...selectedSyslogMrs.value, ...visible]))
    : selectedSyslogMrs.value.filter((id) => !visible.includes(id))
}
function canQuickSyslog(mr: GroundHeartbeatMr, mode: 'JOIN' | 'EXIT'): boolean {
  if (!mr.management_ip?.trim() || syslogBusy.value) return false
  if (mode === 'JOIN') return dataState.value === 'RUNNING' && mr.status === 'ONLINE'
  return ['CONFIGURED', 'FAILED', 'UNKNOWN'].includes(mr.syslog_status || '')
}
async function controlSyslog(mode: 'JOIN' | 'EXIT', quickMr?: GroundHeartbeatMr): Promise<void> {
  const eligible = quickMr
    ? (canQuickSyslog(quickMr, mode) ? [quickMr] : [])
    : selectableSyslogRows.value.filter((mr) => selectedSyslogMrs.value.includes(mr.mr_uuid) && (mode === 'JOIN' ? mr.status === 'ONLINE' : true))
  if (!eligible.length) return
  if (quickMr) closeMenu()
  const transport = profile.value?.syslog_transport || 'UDP'
  const target = mode === 'JOIN'
    ? `${profile.value?.syslog_server_ip || '未配置'}:${profile.value?.syslog_server_port || 514}`
    : '各 MR 最近一次由 NetConsole 成功加入的历史目标'
  const commands = mode === 'JOIN'
    ? `system-view\ninfo-center enable\ninfo-center loghost ${target.replace(':', ' port ')}${transport === 'TCP' ? ' tcp' : ''}\nreturn\nquit`
    : 'system-view\nundo info-center loghost <历史 IP> port <历史端口>\nreturn\nquit'
  try {
    await ElMessageBox.confirm(
      `设备：${eligible.map(endpointName).join('、')}\n目标：${target}\n命令：\n${commands}`,
      mode === 'JOIN' ? '确认加入 Syslog 上报' : '确认退出 Syslog 上报',
      { confirmButtonText: '确认执行', cancelButtonText: '取消', type: 'warning' },
    )
  } catch { return }
  syslogBusy.value = true
  try {
    const result = await requestGroundSyslogControl(eligible.map((mr) => mr.mr_uuid), mode)
    ElMessage.success(result.message || (mode === 'JOIN' ? '已提交加入请求' : '已提交退出请求'))
    if (!quickMr) selectedSyslogMrs.value = []
    restart()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : String(error))
  } finally {
    syslogBusy.value = false
  }
}
const metrics = computed(() => {
  const counts = heartbeat.value?.train_counts || {}
  const hasSamples = (heartbeatStats.value?.sent_count || 0) > 0 || heartbeatMrs.value.some((mr) => mr.ip_states.some((ip) => ip.sent_count > 0))
  return [
    { label: t('ground.monitor.trains', '列车总数'), value: Object.values(counts).reduce((sum, value) => sum + value, 0) },
    { label: t('ground.monitor.both_online', '双端在线'), value: hasSamples ? counts.BOTH_ONLINE || 0 : '—' },
    { label: t('ground.monitor.one_online', '单端可达'), value: hasSamples ? (counts.CT_ONLY || 0) + (counts.CW_ONLY || 0) + (counts.SINGLE_ONLINE || 0) : '—' },
    { label: t('ground.monitor.train_offline', '整车离线'), value: hasSamples ? (counts.TRAIN_OFFLINE || 0) + (counts.SINGLE_OFFLINE || 0) : '—' },
    { label: t('ground.monitor.mr_total', '监测 MR'), value: heartbeat.value?.total_mrs ?? heartbeat.value?.mrs.length ?? 0 },
    { label: t('ground.monitor.mr_online', '在线 MR'), value: hasSamples ? heartbeat.value?.mr_counts?.ONLINE || 0 : '—' },
    { label: t('ground.monitor.mr_pending', '待检测 MR'), value: heartbeat.value?.mr_counts?.UNKNOWN || 0 },
  ]
})
</script>
<template>
  <section v-if="nativeMode" class="heartbeat-page native-heartbeat-page" aria-label="Heartbeat">
    <header class="heading">
      <div><h2>Heartbeat</h2><span class="subtitle">设备心跳检测 · 实时状态与已验证数据</span></div>
      <el-tag :type="!nativeStatusCurrent ? 'warning' : nativeStatus?.state === 'RUNNING' ? 'success' : nativeStatus?.state === 'FAILED' ? 'danger' : 'info'">{{ nativeStatusLabel }}</el-tag>
    </header>
    <div class="native-heartbeat-actions">
      <template v-if="nativeRuntimeSelection">
        <el-select :model-value="nativeDeviceId" placeholder="选择设备" filterable :disabled="!nativeSelectionAllowed" @update:model-value="selectNativeDevice">
          <el-option v-for="device in nativeDevices" :key="String(device.device_id)" :label="device.name" :value="String(device.device_id)" />
        </el-select>
        <el-button v-if="nativeDeviceNext !== null" :disabled="!nativeSelectionAllowed" @click="loadNativeTargets(true)">更多设备</el-button>
        <el-select :model-value="nativeAddressId" placeholder="选择管理地址" :disabled="!nativeSelectionAllowed || !nativeDeviceDetail" @update:model-value="selectNativeAddress">
          <el-option v-for="address in nativeDeviceDetail?.addresses.items || []" :key="String(address.address_id)" :label="`${address.role === 'PRIMARY' ? '主用' : '备用'} · ${address.address}`" :value="String(address.address_id)" />
        </el-select>
        <span v-if="!nativeStatus?.runtime_admission && nativeStatus?.drained">当前采集来源尚未就绪，请在快速 Ping 完成本机采集身份初始化或稍后刷新。</span>
        <span>单地址有限检测窗口（最多16个原始样本或16秒）</span>
      </template>
      <el-button type="primary" :loading="nativeBusy === 'start'" :disabled="!nativeCanStart" @click="performNative('start')">开始检测</el-button>
      <el-button type="danger" plain :loading="nativeBusy === 'stop'" :disabled="!nativeCanStop" @click="performNative('stop')">停止检测</el-button>
      <el-button :loading="nativeBusy === 'status'" :disabled="Boolean(nativeBusy)" @click="performNative('status')">刷新状态</el-button>
      <el-button :loading="nativeBusy === 'readback'" :disabled="!nativeCanReadback" @click="performNative('readback')">读取当前数据</el-button>
    </div>
    <el-alert v-if="nativeError" :title="nativeError" type="error" :closable="false" />
    <div class="state-banner" :class="`state-${(nativeStatusCurrent && nativeStatus?.state || 'unknown').toLowerCase()}`">
      <strong>当前状态：{{ nativeStatusLabel }}</strong>
      <span v-if="nativeStatus?.target">当前已接纳目标：{{ nativeStatus.target.role === 'PRIMARY' ? '主用' : '备用' }} · {{ nativeStatus.target.address }}</span>
      <span v-if="nativeStatusCurrent && nativeStatus">停止状态：{{ nativeStatus.state === 'READY' ? '尚未启动' : nativeStatus.drained ? '已确认完成' : '尚未确认' }}</span>
      <span v-else-if="nativeStatus || nativeMayNeedStop">停止状态：尚未确认</span>
      <span v-else>等待读取状态</span>
    </div>
    <div class="metrics native-heartbeat-metrics">
      <div><span>有效样本</span><b>{{ nativeFacts.length }}</b></div>
      <div><span>成功</span><b>{{ nativeFacts.filter((fact) => fact.outcome === 'REPLY').length }}</b></div>
      <div><span>未收到回复</span><b>{{ nativeFacts.filter((fact) => fact.outcome === 'NO_REPLY').length }}</b></div>
      <div><span>最新 RTT</span><b>{{ nativeFacts.at(-1)?.rtt_ms ?? '—' }}<small v-if="nativeFacts.length"> ms</small></b></div>
    </div>
    <p v-if="nativeCurrent" class="native-current-summary" data-testid="heartbeat-current">
      Current · {{ nativeCurrentLabel }}
      <template v-if="nativeCurrent.received_at"> · {{ formatUserDateTime(nativeCurrent.received_at) }} · RTT {{ nativeCurrent.rtt_ms ?? '—' }} ms</template>
    </p>
    <table v-if="nativeFacts.length" class="native-heartbeat-table" data-testid="mature-heartbeat-facts">
      <thead><tr><th>探测次数</th><th>管理角色</th><th>接收时间</th><th>结果</th><th>RTT (ms)</th><th>超时 (ms)</th></tr></thead>
      <tbody><tr v-for="fact in nativeFacts" :key="String(fact.sequence)">
        <td>第 {{ Number(fact.probe_sequence) + 1 }} 次</td><td>{{ fact.role === 'PRIMARY' ? '主用' : '备用' }}</td>
        <td>{{ formatUserDateTime(fact.received_at) }}</td><td>{{ fact.outcome === 'REPLY' ? '成功' : '未收到回复' }}</td>
        <td>{{ fact.rtt_ms ?? '—' }}</td><td>{{ fact.timeout_ms }}</td>
      </tr></tbody>
    </table>
    <p v-else class="empty">完成检测后显示已验证样本。</p>
    <section class="native-heartbeat-history" aria-label="Heartbeat 历史记录">
      <header><h3>历史记录</h3><span class="muted">只读</span></header>
      <template v-if="nativeHistoryScope">
        <div class="native-heartbeat-history-toolbar">
          <el-date-picker v-model="nativeHistoryRange" type="datetimerange" start-placeholder="历史开始时间" end-placeholder="历史结束时间" />
          <el-button :loading="nativeHistoryState === 'loading'" @click="loadNativeHistory()">读取历史记录</el-button>
          <el-button v-if="nativeHistoryHasMore && nativeHistoryCursor !== null" :loading="nativeHistoryState === 'loading'" @click="loadNativeHistory(nativeHistoryCursor)">{{ nativeHistoryState === 'failed' ? t('ground.heartbeat.history_continue_retry', '重试继续加载') : '继续加载' }}</el-button>
        </div>
        <el-alert v-if="nativeHistoryError" :title="nativeHistoryError" type="error" :closable="false" />
        <table v-if="nativeVisibleHistory.length" class="native-heartbeat-table" data-testid="mature-heartbeat-history">
          <thead><tr><th>管理角色</th><th>接收时间</th><th>结果</th><th>RTT (ms)</th><th>超时 (ms)</th><th>Raw</th></tr></thead>
          <tbody><tr v-for="item in nativeVisibleHistory" :key="String(item.sequence)">
            <template v-if="item.fact"><td>{{ item.fact.role === 'PRIMARY' ? '主用' : '备用' }}</td><td>{{ formatUserDateTime(item.fact.received_at) }}</td><td>{{ item.fact.outcome === 'REPLY' ? '成功' : '未收到回复' }}</td><td>{{ item.fact.rtt_ms ?? '—' }}</td><td>{{ item.fact.timeout_ms }}</td><td>
              <el-button size="small" :data-testid="'heartbeat-history-raw-' + item.sequence" :loading="nativeRawHistorySequence === String(item.sequence)" :disabled="nativeRawHistorySequence !== null" @click="loadNativeHistoryRaw(item)">查看 Raw</el-button>
              <el-button v-if="nativeRawHistory?.sequence === String(item.sequence)" size="small" :data-testid="'heartbeat-history-save-raw-' + item.sequence" :loading="nativeRawHistorySaving === nativeRawHistory" :disabled="nativeRawHistorySaving !== null" @click="saveNativeHistoryRaw(item)">保存 Raw</el-button>
              <pre v-if="nativeRawHistory?.sequence === String(item.sequence)" class="native-heartbeat-raw" :data-testid="'heartbeat-raw-' + item.sequence">{{ nativeRawHistory.text }}</pre>
            </td></template>
            <template v-else><td colspan="6">
              <span>已保留原始证据，暂无可显示事实</span>
              <el-button size="small" :data-testid="'heartbeat-history-raw-' + item.sequence" :loading="nativeRawHistorySequence === String(item.sequence)" :disabled="nativeRawHistorySequence !== null" @click="loadNativeHistoryRaw(item)">查看 Raw</el-button>
                <el-button v-if="nativeRawHistory?.sequence === String(item.sequence)" size="small" :data-testid="'heartbeat-history-save-raw-' + item.sequence" :loading="nativeRawHistorySaving === nativeRawHistory" :disabled="nativeRawHistorySaving !== null" @click="saveNativeHistoryRaw(item)">保存 Raw</el-button>
              <pre v-if="nativeRawHistory?.sequence === String(item.sequence)" class="native-heartbeat-raw" :data-testid="`heartbeat-raw-${item.sequence}`">{{ nativeRawHistory.text }}</pre>
            </td></template>
          </tr></tbody>
        </table>
        <p v-if="nativeHistoryUnfilterableRawCount" class="muted" data-testid="heartbeat-raw-time-filter-note">{{ nativeHistoryUnfilterableRawCount }} 条已加载的 Raw-only 记录没有可核证接收时间，未纳入当前时间筛选。</p>
        <el-alert v-if="nativeRawHistoryError" :title="nativeRawHistoryError" type="error" :closable="false" />
        <p v-else-if="nativeHistoryState === 'ready' && !nativeVisibleHistory.length" class="empty">{{ nativeHistoryHasMore
          ? t('ground.heartbeat.history_no_match_yet', '当前已读取的记录中没有匹配项，可继续加载。')
          : t('ground.heartbeat.history_no_match', '已读取的记录中没有匹配的已验证事实。') }}</p>
      </template>
      <p v-else class="muted">当前没有可读取的已授权历史记录。</p>
    </section>
  </section>
  <section v-else class="heartbeat-page">
    <header class="heading"><div><h2>{{ t('ground.monitor.title', '心跳检测') }}</h2><span class="subtitle">{{ t('ground.monitor.subtitle', '车载 AP 心跳监测 · 实时在线状态') }}</span><span class="muted">{{ t('ground.resident.title', '常驻 Heartbeat') }} · {{ heartbeat?.run_state || t('ground.monitor.not_started', '未启动') }}</span></div><div class="heading-actions"><el-button :loading="managementBusy" :disabled="!managementEnabled" @click="previewManagement('SYNC')">{{ t('ground.monitor.sync_devices', '重新同步设备') }}</el-button><el-button :disabled="!managementEnabled || managementBusy" @click="previewManagement('CLEAR_DATA')">{{ t('ground.monitor.clear_data', '清空心跳数据') }}</el-button><el-button @click="toggleRefresh">{{ paused ? t('ground.monitor.resume_refresh', '恢复刷新') : t('ground.monitor.pause_refresh', '暂停刷新') }}</el-button><el-button :loading="loading" @click="refresh">{{ t('common.refresh', '刷新') }}</el-button></div></header>
    <el-alert v-if="heartbeatError" :title="heartbeatError" type="error" :closable="false" />
    <el-alert v-if="managementError" :title="managementError" type="error" closable @close="managementError = ''" />
    <template v-if="heartbeat">
      <div class="state-banner" :class="`state-${dataState.toLowerCase()}`"><strong>{{ statusText(dataState) }}</strong><span>{{ dataStateMessage }}</span><small v-if="heartbeat.data_state === 'STALE'">最近采样 {{ heartbeatStats?.latest_sample_at || '无数据' }}</small></div>
      <div class="metrics"><div v-for="item in metrics" :key="item.label"><span>{{ item.label }}</span><b>{{ item.value }}</b></div></div>
      <div class="view-tabs"><el-button :type="viewMode === 'vehicles' ? 'primary' : 'default'" @click="viewMode = 'vehicles'">{{ t('ground.monitor.vehicle_view', '车辆视图') }}</el-button><el-button :type="viewMode === 'aps' ? 'primary' : 'default'" @click="viewMode = 'aps'">{{ t('ground.monitor.ap_view', 'AP 列表') }}</el-button></div>
      <div class="filters"><el-input v-model="search" clearable :placeholder="t('ground.monitor.search', '搜索列车 / 接入区间 AP / UUID')" /><el-select v-model="role" clearable :placeholder="t('ground.monitor.role', '端别')"><el-option label="CT" value="CT" /><el-option label="CW" value="CW" /></el-select><el-select v-model="statusFilter" clearable :placeholder="t('ground.monitor.train_state', '全部状态')"><el-option v-for="value in ['BOTH_ONLINE','CT_ONLY','CW_ONLY','TRAIN_OFFLINE','BOTH_UNREACHABLE_PENDING','SINGLE_ONLINE','SINGLE_OFFLINE','UNKNOWN']" :key="value" :value="value" :label="stateLabel(value)" /></el-select><el-select v-model="station" clearable :placeholder="t('ground.station', '全部站点')"><el-option v-for="item in heartbeat.stations || []" :key="item" :value="item" :label="item" /></el-select><el-checkbox v-model="abnormalOnly">{{ t('ground.monitor.abnormal', '仅异常') }}</el-checkbox></div>
      <section class="syslog-control" aria-label="Syslog 人工控制">
        <div class="syslog-toolbar"><strong>MR Syslog 控制</strong><el-checkbox v-model="onlineOnly">仅显示在线 MR</el-checkbox><el-checkbox :model-value="selectableSyslogRows.length > 0 && selectableSyslogRows.every((mr) => selectedSyslogMrs.includes(mr.mr_uuid))" @change="toggleFilteredSyslogMrs(Boolean($event))">选择当前筛选 {{ selectableSyslogRows.length }} 台</el-checkbox><span class="muted">已选 {{ selectedSyslogMrs.length }} 台</span><el-button :loading="syslogBusy" :disabled="!joinAllowed || syslogBusy" type="primary" @click="controlSyslog('JOIN')">加入 Syslog 上报</el-button><el-button :loading="syslogBusy" :disabled="!exitAllowed || syslogBusy" @click="controlSyslog('EXIT')">退出 Syslog 上报</el-button></div>
        <div class="syslog-table"><div v-for="mr in syslogRows" :key="mr.mr_uuid" class="syslog-row"><el-checkbox :model-value="selectedSyslogMrs.includes(mr.mr_uuid)" :disabled="!mr.management_ip" :aria-label="`选择 ${endpointName(mr)}`" @change="toggleSyslogMr(mr.mr_uuid, Boolean($event))" /><strong>{{ endpointName(mr) }}</strong><span>{{ mr.train_no || mr.train_id }} · {{ mr.role }}</span><span>管理 {{ mr.management_ip || '无有效地址' }}</span><span>备用 {{ mr.backup_management_ip || '—' }}</span><el-tag size="small" :type="stateType(mr.status)">{{ stateLabel(mr.status) }}</el-tag><el-tag size="small" effect="plain">Syslog {{ mr.syslog_status || 'UNKNOWN' }}</el-tag></div><div v-if="!syslogRows.length" class="syslog-empty">当前筛选没有 MR</div></div>
      </section>
    </template>
    <div v-if="!heartbeat" class="empty" role="status"><span v-if="!heartbeatError">{{ t('common.loading', '加载中') }}</span></div>
    <div v-else-if="!heartbeat.trains.length" class="empty">{{ dataState === 'NO_INVENTORY' ? t('ground.monitor.sync_hint', '当前没有监测设备，请先同步设备') : t('ground.monitor.no_match', '当前筛选条件没有匹配结果') }}</div>
    <div v-else-if="viewMode === 'vehicles'" class="train-list"><article v-for="train in heartbeat.trains" :key="train.train_id" class="train-row" tabindex="0" @click="openMonitor(mrFor(train.train_id, 'CT') || mrFor(train.train_id, 'CW')!)">
      <div class="train-ident"><span class="eyebrow">{{ t('ground.monitor.train', '列车') }}</span><strong>{{ train.train_no || train.train_id }}</strong><small>{{ train.train_id }}</small></div>
      <template v-for="role in ['CT', 'CW']" :key="role"><div v-if="mrFor(train.train_id, role)" class="mr-card" tabindex="0" role="button" :aria-label="`${role} ${t('ground.monitor.open', '打开综合监测')}`" @click.stop="openMonitor(mrFor(train.train_id, role)!)" @keydown.enter.stop="openMonitor(mrFor(train.train_id, role)!)" @contextmenu="openMenu($event, mrFor(train.train_id, role)!)">
        <div class="mr-card-heading"><strong>{{ role }}</strong><el-tag size="small" :type="stateType(displayMrStatus(mrFor(train.train_id, role)!))">{{ stateLabel(displayMrStatus(mrFor(train.train_id, role)!)) }}</el-tag><button class="more" :aria-label="t('ground.monitor.actions', '操作菜单')" @click.stop="openMenu($event, mrFor(train.train_id, role)!)">⋮</button></div>
        <div class="mr-name"><strong>{{ endpointName(mrFor(train.train_id, role)!) }}</strong><span>{{ mrFor(train.train_id, role)!.station || mrFor(train.train_id, role)!.section || '—' }}</span></div>
        <div class="connection-context"><div class="context-label">{{ t('ground.monitor.section_ap', '接入区间 AP') }}</div><div v-if="visibleAps(mrFor(train.train_id, role)!).length" class="tag-list"><el-tag v-for="ap in visibleAps(mrFor(train.train_id, role)!)" :key="`${ap.name}-${ap.bssid}-${ap.mac}`" size="small" effect="plain">{{ ap.name || ap.bssid || ap.mac }}</el-tag><el-tag v-if="hiddenApCount(mrFor(train.train_id, role)!)" size="small" effect="plain" class="more-tag">+{{ hiddenApCount(mrFor(train.train_id, role)!) }}</el-tag></div><span v-else class="muted-value">{{ t('ground.monitor.no_ap', '暂无关联 AP') }}</span></div>
        <div class="connection-context"><div class="context-label">{{ t('ground.monitor.access_station', '接入站点') }}</div><div v-if="stationNames(mrFor(train.train_id, role)!).length" class="tag-list"><el-tag v-for="name in stationNames(mrFor(train.train_id, role)!)" :key="name" size="small" effect="plain">{{ name }}</el-tag></div><span v-else class="muted-value">{{ t('ground.monitor.no_station', '未关联站点') }}</span><small>来源 {{ mrFor(train.train_id, role)!.association_source || 'NO_DATA' }} · {{ mrFor(train.train_id, role)!.association_last_updated_at || '—' }}</small><small v-if="mrFor(train.train_id, role)!.association_stale_reason">{{ mrFor(train.train_id, role)!.association_stale_reason }}</small></div>
        <div class="mr-meta"><span>{{ t('ground.monitor.last_success', '最近成功') }} {{ mrFor(train.train_id, role)!.last_success_at || '无数据' }}</span><span v-if="mrFor(train.train_id, role)!.unreachable_since">失败开始 {{ mrFor(train.train_id, role)!.unreachable_since }}</span><span v-else>当前状态持续至今</span></div>
      </div><div v-else class="mr-card absent"><strong>{{ role }}</strong><span>{{ t('ground.monitor.no_endpoint', '无端点快照') }}</span></div></template>
      <div class="train-summary"><span class="context-label">{{ t('ground.monitor.vehicle_status', '整车状态') }}</span><el-tag size="small" :type="stateType(displayTrainStatus(train))">{{ stateLabel(displayTrainStatus(train)) }}</el-tag><button @click.stop="openTrainDetail(train)">{{ t('ground.monitor.detail', '整车详情') }}</button></div>
    </article></div>
    <div v-else class="ap-list"><article v-for="mr in apRows" :key="mr.mr_uuid" class="ap-row" tabindex="0" @click="openMonitor(mr)" @contextmenu="openMenu($event, mr)"><div class="ap-main"><strong>{{ endpointName(mr) }}</strong><span>{{ mr.train_no || mr.train_id }} · {{ mr.role }}</span></div><el-tag size="small" :type="stateType(displayMrStatus(mr))">{{ stateLabel(displayMrStatus(mr)) }}</el-tag><span class="ap-cell"><span class="context-label">{{ t('ground.monitor.section_ap', '接入区间 AP') }}</span>{{ apSummary(mr) || t('ground.monitor.no_ap', '暂无关联 AP') }}</span><span class="ap-cell"><span class="context-label">{{ t('ground.monitor.access_station', '接入站点') }}</span>{{ stationNames(mr).join('、') || t('ground.monitor.no_station', '未关联站点') }}</span><span>{{ mr.unreachable_since ? `失败开始 ${mr.unreachable_since}` : '当前状态持续至今' }}</span><button @click.stop="openMonitor(mr)">{{ t('ground.monitor.detail', '详情') }}</button></article></div>
    <el-pagination v-if="heartbeat" v-model:current-page="page" v-model:page-size="pageSize" :page-sizes="[25, 50, 100, 200]" :total="heartbeat.total ?? heartbeat.trains.length" layout="total, sizes, prev, pager, next" />
    <el-dialog :model-value="!!managementPreview" :title="managementPreview?.action === 'SYNC' ? t('ground.monitor.sync_preview', '同步设备预览') : managementPreview?.action === 'CLEAR_DEVICES' ? t('ground.monitor.clear_devices', '清空监测设备') : t('ground.monitor.clear_data', '清空心跳数据')" width="min(600px, 94vw)" @close="managementPreview = null">
      <template v-if="managementPreview"><p>{{ t('ground.monitor.site', '当前 Site') }}: {{ managementPreview.site_id }}</p><p v-if="managementPreview.action === 'SYNC'">{{ t('ground.monitor.preview_counts', '新增 / 更新 / 停用 / 冲突') }}: {{ managementPreview.added_count }} / {{ managementPreview.updated_count }} / {{ managementPreview.disabled_count }} / {{ managementPreview.conflict_count }}</p><p v-else>{{ t('ground.monitor.affected', '涉及车辆 / 监测设备 / 心跳记录') }}: {{ managementPreview.train_count }} / {{ managementPreview.device_count }} / {{ managementPreview.affected_history_count }}</p><p>{{ t('ground.monitor.retained', '保留历史记录') }}: {{ managementPreview.retained_history_count }}</p><p v-if="managementPreview.action === 'CLEAR_DEVICES'">{{ t('ground.monitor.clear_devices_scope', '仅停用心跳监测对象，不删除设备管理资产；可重新同步。') }}</p><p v-if="managementPreview.action === 'CLEAR_DATA'">{{ t('ground.monitor.clear_data_scope', '清理心跳状态和心跳事件，历史采样在心跳视图中按清理时间隔离；共享 Ping 汇总、原始文件及其他业务数据保留。') }}</p><el-alert v-if="managementPreview.conflict_count" type="error" :closable="false" :title="t('ground.monitor.conflicts', '设备身份或端别冲突，请先修复设备资料')" /><ul v-if="managementPreview.conflicts.length"><li v-for="conflict in managementPreview.conflicts" :key="conflict">{{ conflict }}</li></ul></template>
      <template #footer><el-button @click="managementPreview = null">{{ t('common.cancel', '取消') }}</el-button><el-button type="primary" :loading="managementBusy" :disabled="!!managementPreview?.conflict_count" @click="applyManagement">{{ t('common.confirm', '确认') }}</el-button></template>
    </el-dialog>
    <NcContextMenu v-if="menu" class="mr-context-menu" :x="menu.x" :y="menu.y" :label="t('ground.monitor.actions', '操作菜单')" @dismiss="closeMenu">
      <button type="button" role="menuitem" :disabled="!internalTerminalEnabled || !menu.mr.management_ip?.trim()" @click="openInternalTerminal(menu.mr)">打开内部终端</button>
      <button type="button" role="menuitem" :disabled="!terminalEnabled" @click="openTerminal(menu.mr)">{{ t('ground.monitor.terminal', '外部终端') }}</button>
      <button type="button" role="menuitem" @click="openMonitor(menu.mr)">{{ t('ground.monitor.all', '综合监测') }}</button>
      <button type="button" role="menuitem" @click="openMonitor(menu.mr, 'ping')">通断状态</button>
      <button type="button" role="menuitem" @click="openMonitor(menu.mr, 'ap')">{{ t('ground.monitor.ap_history', '连接 AP 历史') }}</button>
      <button type="button" role="menuitem" @click="openMonitor(menu.mr, 'mesh')">{{ t('ground.monitor.mesh_syslog', 'Mesh 切换日志') }}</button>
      <button type="button" role="menuitem" @click="openMonitor(menu.mr, 'timeline')">{{ t('ground.monitor.timeline', '事件时间轴') }}</button>
      <button type="button" role="menuitem" :disabled="!canQuickSyslog(menu.mr, 'JOIN')" @click="controlSyslog('JOIN', menu.mr)">加入 Syslog 上报</button>
      <button type="button" role="menuitem" :disabled="!canQuickSyslog(menu.mr, 'EXIT')" @click="controlSyslog('EXIT', menu.mr)">退出 Syslog 上报</button>
      <button v-if="quickPingVisible" type="button" role="menuitem" :disabled="!quickPingEnabled" @click="emit('quick-ping', menu.mr.mr_uuid); closeMenu()">{{ t('ground.quick_ping', '快速 Ping') }}</button>
    </NcContextMenu>
    <MrMonitoringDrawer v-if="selectedMr" :mr="selectedMr" :run-id="heartbeat?.run_id || selectedRunId" :active="active" :section="selectedSection" :monitor-state="dataState" :terminal-enabled="terminalEnabled" :quick-enabled="quickPingVisible && quickPingEnabled" @close="selectedMr = null" @terminal="openTerminal(selectedMr!)" @quick-ping="emit('quick-ping', selectedMr!.mr_uuid)" />
  </section>
</template>
<style scoped>
.heartbeat-page{display:flex;flex-direction:column;gap:12px;min-width:0}.heading{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}.heading h2{font-size:22px;margin:0 0 4px}.subtitle{display:block;color:var(--el-text-color-regular);font-size:13px;margin-bottom:4px}.heading-actions{display:flex;justify-content:flex-end;gap:6px;flex-wrap:wrap}.muted{display:block;color:var(--el-text-color-secondary);font-size:12px}.state-banner{display:flex;align-items:center;gap:10px;padding:8px 12px;border-left:3px solid var(--el-color-info);background:var(--el-fill-color-light);font-size:13px}.state-banner span{color:var(--el-text-color-secondary)}.state-banner small{margin-left:auto;color:var(--el-text-color-secondary)}.state-running{border-color:var(--el-color-success)}.state-stale,.state-error{border-color:var(--el-color-warning)}.state-no_inventory,.state-disabled{border-color:var(--el-color-info)}.metrics{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:8px}.metrics>div{display:flex;flex-direction:column;gap:5px;padding:10px 12px;border:1px solid var(--el-border-color-lighter);background:var(--el-fill-color-light)}.metrics span{font-size:12px;color:var(--el-text-color-secondary)}.metrics b{font-size:22px}.view-tabs{display:flex;gap:6px}.filters{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:9px;border:1px solid var(--el-border-color-lighter);background:var(--el-bg-color)}.filters .el-input{width:280px}.filters .el-select{width:150px}.train-list,.ap-list{display:flex;flex-direction:column;gap:6px}.train-row{display:grid;grid-template-columns:88px minmax(280px,1fr) minmax(280px,1fr) 150px;gap:8px;align-items:stretch;border-bottom:1px solid var(--el-border-color-lighter);padding:4px 0 10px}.train-row:focus-visible{outline:2px solid var(--el-color-primary);outline-offset:2px}.train-ident{display:flex;align-items:flex-start;justify-content:center;flex-direction:column;gap:4px;padding:6px}.train-ident strong{font-size:16px;overflow-wrap:anywhere}.train-ident small,.eyebrow{font-size:11px;color:var(--el-text-color-secondary)}.mr-card{min-width:0;padding:9px 10px;border:1px solid var(--el-border-color-light);border-radius:4px;cursor:pointer;background:var(--el-bg-color)}.mr-card:hover,.mr-card:focus-visible{border-color:var(--el-color-primary)}.mr-card-heading{display:flex;align-items:center;gap:8px}.mr-card-heading strong{font-size:14px}.more{margin-left:auto;border:0;background:transparent;color:var(--el-text-color-secondary);font-size:18px;cursor:pointer;padding:0 4px}.mr-name{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;overflow-wrap:anywhere}.mr-name span,.mr-meta,.absent span,.muted-value{color:var(--el-text-color-secondary);font-size:12px}.connection-context{margin-top:8px}.context-label{display:block;color:var(--el-text-color-secondary);font-size:11px;margin-bottom:4px}.tag-list{display:flex;gap:5px;flex-wrap:wrap}.more-tag{cursor:pointer}.mr-meta{display:flex;gap:10px;flex-wrap:wrap;margin-top:8px;font-size:11px}.absent{display:flex;align-items:center;gap:10px;cursor:default;background:var(--el-fill-color-light)}.train-summary{display:flex;flex-direction:column;justify-content:center;align-items:flex-start;gap:7px;font-size:12px;color:var(--el-text-color-secondary);padding:6px}.train-summary button,.train-actions button,.ap-row button{border:0;background:transparent;color:var(--el-color-primary);cursor:pointer;text-align:left;padding:0}.ap-row{display:grid;grid-template-columns:minmax(180px,1.4fr) 90px minmax(180px,1fr) minmax(150px,1fr) minmax(190px,1.2fr) 54px;gap:10px;align-items:center;padding:10px 8px;border-bottom:1px solid var(--el-border-color-lighter);font-size:12px}.ap-row:hover,.ap-row:focus-visible{background:var(--el-fill-color-light);outline:none}.ap-main{display:flex;flex-direction:column;gap:4px}.ap-main span,.ap-row>span{color:var(--el-text-color-secondary)}.ap-cell{display:flex;flex-direction:column;gap:3px}.empty{padding:32px;text-align:center;color:var(--el-text-color-secondary)}@media(max-width:1450px){.metrics{grid-template-columns:repeat(4,minmax(0,1fr))}.train-row{grid-template-columns:76px minmax(240px,1fr) minmax(240px,1fr) 132px}}@media(max-width:1200px){.metrics{grid-template-columns:repeat(3,minmax(0,1fr))}.train-row{grid-template-columns:72px minmax(210px,1fr) minmax(210px,1fr) 120px}}@media(max-width:800px){.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.heading-actions{width:100%;justify-content:flex-start}.train-row{grid-template-columns:1fr 1fr}.train-ident{grid-column:1/-1;flex-direction:row;justify-content:flex-start}.train-summary{grid-column:1/-1;flex-direction:row;align-items:center}.ap-row{grid-template-columns:1fr 1fr}.filters .el-input{width:100%}}@media(max-width:480px){.train-row{grid-template-columns:1fr}.train-ident{grid-column:auto}.train-summary{grid-column:auto;align-items:flex-start}.metrics{grid-template-columns:1fr}.ap-row{grid-template-columns:1fr}}
</style>
<style scoped>.train-row{grid-template-columns:88px minmax(280px,1fr) minmax(280px,1fr) 124px}.train-summary{align-items:center;text-align:center}.train-summary button{white-space:nowrap}@media(max-width:1450px){.train-row{grid-template-columns:76px minmax(240px,1fr) minmax(240px,1fr) 116px}}@media(max-width:1200px){.train-row{grid-template-columns:72px minmax(210px,1fr) minmax(210px,1fr) 108px}}</style>
<style scoped>
.native-heartbeat-page { padding: 4px 0; }
.native-heartbeat-actions, .native-heartbeat-history-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.native-heartbeat-metrics { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.native-heartbeat-metrics small { font-size: 12px; font-weight: 400; }
.native-heartbeat-table { width: 100%; border-collapse: collapse; }
.native-heartbeat-table th, .native-heartbeat-table td { padding: 8px; border-bottom: 1px solid var(--el-border-color-lighter); text-align: left; }
.native-heartbeat-raw { max-height: 320px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; margin: 8px 0 0; padding: 8px; background: var(--el-fill-color-light); }
.native-heartbeat-history { display: flex; flex-direction: column; gap: 8px; padding-top: 8px; border-top: 1px solid var(--el-border-color-light); }
.native-heartbeat-history header { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.native-heartbeat-history h3 { margin: 0; font-size: 16px; }
@media(max-width: 800px) { .native-heartbeat-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); } .native-heartbeat-table { display: block; overflow-x: auto; } }
</style>
