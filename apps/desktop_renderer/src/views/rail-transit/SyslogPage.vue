<script setup lang="ts">
import { t } from '../../i18n/runtime'
import { computed, defineAsyncComponent, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { apiErrorDetail } from '../../api/client'
import { downloadBackendResource, getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import {
  getIntegerSyslogConfig, getIntegerSyslogHistory, getIntegerSyslogHistoryScope, getIntegerSyslogStatus, integerSyslogHistoryRawDownloadRequest,
  reopenIntegerSyslog, restartIntegerSyslogConfig, retryMissingIntegerSyslog, saveIntegerSyslogConfig, stopIntegerSyslog,
  type IntegerSyslogConfig, type IntegerSyslogHistoryFact, type IntegerSyslogHistoryPage,
  type IntegerSyslogHistoryScope, type IntegerSyslogHistoryScopeDiscovery, type IntegerSyslogStatus, type IntegerSyslogProtocolTraffic,
} from '../../api/v2IntegerSyslog'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import { syslogReceivedAtDate } from '../../utils/syslogReceivedAtDate'
import { useGroundContext } from './useGroundUnattended'
import type { GroundSyslogRecord } from '../../types/groundUnattended'
import type { GroundSyslogTableKey } from './groundSyslogPresentation'
import V2QueryToolbar from '../../components/workspace/V2QueryToolbar.vue'
import V2StatusStrip, { type V2StatusStripItem } from '../../components/workspace/V2StatusStrip.vue'
import V2VirtualDataList from '../../components/workspace/V2VirtualDataList.vue'
import SyslogCommittedPreview from './SyslogCommittedPreview.vue'
const GroundNativeHistoryPlayback = defineAsyncComponent(() => import('../../components/ground-unattended/GroundNativeHistoryPlayback.vue'))
const props = defineProps<{ nativeOnly?: boolean; nativeStartBlocked?: boolean; active?: boolean }>()
const { Delete, Refresh, NcDataTable, NcMultiValueFilter, NcLogWorkspace, groundEventLabel, groundSourceLabel, groundStatusLabel, health, syslogRecords, syslogCategoryPages, syslogCategoryRevision, syslogTotal, syslogLoading, syslogAutoRefresh, syslogDiagnostics, syslogTotalExact, syslogBackendState, syslogRequestId, syslogLastAttemptAt, syslogFailureCount, syslogErrorCode, selectedSyslogRecords, syslogAdvancedFiltersOpen, syslogDeleteDerived, syslogDeleteLoading, syslogTimeRange, syslogFilter, syslogIssue, historicalRun, syslogDeleteBlocked, syslogAdvancedFilterCount, syslogHasActiveFilters, syslogColumns, loadSyslog, resetSyslogCategoryPages, openBackendLogs, showSyslogRecord, syslogRowKey, deleteSyslog } = useGroundContext()
const { syslogStatistics, syslogSortOrder } = useGroundContext()
const syslogViewMode = ref<'table' | 'stream'>('table')
const selectedByTable = new Map<GroundSyslogTableKey, GroundSyslogRecord[]>()

type NativeSyslogScope = { siteId: string; launchId: string }
const nativeRuntimeRevision = ref(0)
const nativeRuntimeAvailable = ref(true)
const nativeAtEntry = Boolean(getRuntimeConfig().integerPersistentReadOnly)
const nativeMode = computed(() => { nativeRuntimeRevision.value; return props.nativeOnly === true || nativeAtEntry || Boolean(getRuntimeConfig().integerPersistentReadOnly) })
const nativeScope = ref<NativeSyslogScope>()
const nativeStatus = ref<IntegerSyslogStatus>()
const nativeConfig = ref<IntegerSyslogConfig>()
const nativeStatusCurrent = ref(false)
const nativeMayNeedStop = ref(false)
const nativeBusy = ref<'status' | 'start' | 'stop' | 'retry' | 'save' | 'restart-config' | ''>('')
const nativeError = ref('')
const nativeConfigError = ref('')
const nativePollError = ref('')
const nativeDraft = ref<{address:string;port:number;tcp_enabled:boolean;udp_enabled:boolean}>()
const nativeConfigEditable = computed(() => nativeStatusCurrent.value && nativeStatus.value?.runtime_owner === true
  && !nativeMayNeedStop.value && !nativeBusy.value && !props.nativeStartBlocked
  && (['READY','STOPPED'].includes(nativeStatus.value.state) || nativeResourcesReleased(nativeStatus.value)))
const nativeHistory = ref<IntegerSyslogHistoryFact[]>([])
const nativeHistoryScope = ref<IntegerSyslogHistoryScope>()
const nativeHistoryState = ref<'idle' | 'loading' | 'ready' | 'unavailable' | 'failed'>('idle')
const nativeHistoryError = ref('')
const nativeRawSaveState = ref<'idle' | 'saving' | 'saved' | 'cancelled' | 'started' | 'failed'>('idle')
const nativeRawSaveError = ref('')
const nativeHistoryHasMore = ref(false)
const nativeHistoryCursor = ref<IntegerWireId | null>(null)
const nativeDeviceId = ref('all')
const fullNativeHistoryOpen = ref(false)
let nativeRequest: AbortController | undefined
let nativeHistoryRequest: AbortController | undefined
let nativeTrafficRequest: AbortController | undefined
let nativeTrafficTimer: ReturnType<typeof setInterval> | undefined
let nativeTrafficVisible = false
// An ambiguous stop only permits readback within the current native generation.
let nativeStopRead: 'pending' | 'blocked' | undefined
let removeNativeRuntimeListener: (() => void) | undefined
let nativeGeneration = 0

const nativeStatusLabel = computed(() => !nativeStatusCurrent.value
  ? (nativeStatus.value || nativeMayNeedStop.value ? '未确认' : '未读取')
  : ({ READY: '就绪', RUNNING: '运行中', PARTIAL: '部分监听', STOPPED: '已停止', UNAVAILABLE: '不可用' } as Record<string, string>)[nativeStatus.value?.state || ''] || '未确认')
const nativeCanStart = computed(() => !props.nativeStartBlocked && !nativeBusy.value && nativeStatusCurrent.value
  && !nativeMayNeedStop.value && !nativeDraft.value && (nativeStatus.value?.runtime_owner === true
    ? nativeStatus.value.runtime_admission === true && (['READY','STOPPED'].includes(nativeStatus.value.state)
      || nativeStatus.value.state === 'UNAVAILABLE' && nativeResourcesReleased(nativeStatus.value))
    : nativeStatus.value?.state === 'READY' || nativeStatus.value?.restart_available === true))
const nativeLiveRestartEditable = computed(() => !props.nativeStartBlocked && nativeStatusCurrent.value
  && !nativeBusy.value && nativeStatus.value?.runtime_owner === true && nativeMayNeedStop.value
  && ['RUNNING','PARTIAL'].includes(nativeStatus.value.state))
const nativeCanEditConfig = computed(() => nativeConfigEditable.value || nativeLiveRestartEditable.value)
const nativeCanStop = computed(() => !nativeBusy.value && nativeMayNeedStop.value)
const nativeCanRetry = computed(() => !props.nativeStartBlocked && !nativeBusy.value && nativeStatusCurrent.value
  && nativeMayNeedStop.value && nativeStatus.value?.runtime_owner === true && nativeStatus.value.state === 'PARTIAL'
  && new Set([...Object.keys(nativeStatus.value.bind_errors || {}), ...Object.keys(nativeStatus.value.receive_errors || {})]).size === 1)
const nativeProtocols = computed(() => [
  { key: 'tcp', label: 'TCP', enabled: nativeStatus.value?.saved_listener.tcp_enabled ?? nativeConfig.value?.saved_listener.tcp_enabled ?? false,
    address: nativeStatusCurrent.value ? nativeStatus.value?.tcp_address ?? null : null },
  { key: 'udp', label: 'UDP', enabled: nativeStatus.value?.saved_listener.udp_enabled ?? nativeConfig.value?.saved_listener.udp_enabled ?? false,
    address: nativeStatusCurrent.value ? nativeStatus.value?.udp_address ?? null : null },
])
const nativeProtocolSummary = computed(() => {
  if (!nativeStatusCurrent.value) return '监听状态未确认'
  const active = nativeProtocols.value.filter((protocol) => protocol.address !== null).map((protocol) => protocol.label)
  const enabledCount = nativeProtocols.value.filter(protocol => protocol.enabled).length
  if (active.length === 2) return 'TCP / UDP 均监听'
  if (!active.length) return '无协议监听'
  return active.length === enabledCount ? `${active.join(' / ')} 正在监听` : `部分协议监听：${active.join(' / ')}`
})
const nativeTraffic = computed(() => {
  const traffic = nativeStatusCurrent.value && nativeStatus.value?.runtime_owner === true ? nativeStatus.value.traffic : undefined
  const valid = (row?: IntegerSyslogProtocolTraffic) => !!row && [row.received_records, row.received_payload_bytes,
    row.raw_confirmed_records, row.raw_confirmed_payload_bytes, row.rejected_before_admission].every(n => Number.isSafeInteger(n) && n >= 0)
    && row.raw_confirmed_records + row.rejected_before_admission <= row.received_records
    && row.raw_confirmed_payload_bytes <= row.received_payload_bytes
  if (!traffic || !traffic.TCP || !traffic.UDP || !valid(traffic.TCP) || !valid(traffic.UDP)) return undefined
  const {active_connections:active, accepted_connections:accepted} = traffic.TCP
  return Number.isSafeInteger(active) && active >= 0 && Number.isSafeInteger(accepted) && accepted >= active ? traffic : undefined
})
const nativeLiveRaw = computed(() => {
  const status = nativeStatusCurrent.value && nativeStatus.value?.runtime_owner === true && nativeMayNeedStop.value
    ? nativeStatus.value : undefined
  const preview = status?.live_raw_preview
  if (!preview || preview.coverage !== 'LATEST_CONFIRMED_RAW_PREVIEW'
    || !Number.isSafeInteger(preview.total_count) || preview.total_count < 0 || !Array.isArray(preview.items)
    || preview.items.length !== Math.min(32, preview.total_count) || preview.has_more !== (preview.total_count > preview.items.length)
    || preview.items.some((row,index) => !row || typeof row.sequence !== 'string' || !/^[1-9][0-9]{0,18}$/.test(row.sequence)
      || (index > 0 && BigInt(row.sequence) <= BigInt(preview.items[index-1]!.sequence))
      || typeof row.received_ns !== 'string' || !/^[0-9]{1,19}$/.test(row.received_ns)
      || !['TCP','UDP'].includes(row.transport) || typeof row.source_ip !== 'string' || !row.source_ip || row.source_ip.length > 64
      || !Number.isInteger(row.source_port) || row.source_port < 1 || row.source_port > 65535
      || !Number.isInteger(row.raw_byte_length) || row.raw_byte_length < 0 || row.raw_byte_length > 65535
      || typeof row.text_preview !== 'string' || row.text_preview.length > 2048
      || row.truncated !== (row.raw_byte_length > 256))) return undefined
  return preview
})
const nativeRunStorage = computed(() => {
  const storage = nativeStatusCurrent.value && nativeStatus.value?.runtime_owner === true ? nativeStatus.value.storage : undefined
  if (!storage || typeof storage.closed !== 'boolean') return undefined
  const counts = [storage.sealed_segments, storage.sealed_records, storage.message_payload_bytes,
    storage.raw_file_bytes, storage.receipt_file_bytes, storage.close_marker_bytes]
  return counts.every(value => Number.isSafeInteger(value) && value >= 0) ? storage : undefined
})
const nativeCommittedPreview = computed(() => {
  const scope = nativeScope.value
  const status = nativeStatus.value
  if (!scope || !isCurrentNativeScope(scope) || !nativeStatusCurrent.value || nativeBusy.value || nativeHistoryScope.value
    || status?.runtime_owner !== true || status.state !== 'STOPPED' || !nativeResourcesReleased(status)
    || nativeRunStorage.value?.closed !== true || !('confirmed_facts' in status)) return undefined
  const total = status.confirmed_facts
  return typeof total === 'number' && Number.isSafeInteger(total) && total > 0 ? { scope, total } : undefined
})
function isCurrentCommittedPreview(siteId: string, launchId: string, total: number): boolean {
  const current = nativeCommittedPreview.value
  return current?.scope.siteId === siteId && current.scope.launchId === launchId && current.total === total
}
const nativeRecoveryMessage = computed(() => {
  const recovery = nativeStatusCurrent.value && nativeStatus.value?.runtime_owner === true
    ? nativeStatus.value.finalization_recovery : undefined
  if (!recovery || !Number.isSafeInteger(recovery.promoted_segments) || recovery.promoted_segments < 0) return ''
  const examined = recovery.examined_runs
  const pending = recovery.unconfirmed_runs
  const bounded = Number.isSafeInteger(examined) && examined! >= 0 && Number.isSafeInteger(pending) && pending! >= 0 && pending! <= examined!
  const scope = bounded ? `本轮核查 ${examined} 个历史运行，仍未确认 ${pending} 个。` : ''
  const checkpoint = recovery.checkpoint_state === 'UNCONFIRMED' ? '恢复续页状态尚未确认；下次重新核查安全范围。'
    : recovery.checkpoint_state === 'RESET' ? '旧恢复进度无效，已从最新候选重新核查。' : ''
  const continuation = recovery.more_candidates === true
    ? recovery.checkpoint_state === 'VERIFIED' || recovery.checkpoint_state === 'RESET'
      ? '还有更早候选，下次启动监听时继续核查；不重算缺失事实。'
      : '还有更早候选，续页进度未经确认；不重算缺失事实。'
    : ''
  if (recovery.state === 'RECOVERED') return `${scope}本轮已恢复 ${recovery.promoted_segments} 段原有事实的任务状态。${checkpoint}${continuation}`
  if (recovery.state === 'PARTIAL') return `${scope}本轮仅恢复 ${recovery.promoted_segments} 段，其他未确认段仍保留原始数据。${checkpoint}${continuation}`
  if (recovery.state === 'UNCONFIRMED') return `${scope}归档尚未确认；保留原始数据，不将缺少证据的记录视为已恢复。${checkpoint}${continuation}`
  return checkpoint
})
const nativeAbandonedRecoveryMessage = computed(() => {
  const recovery = nativeStatusCurrent.value && nativeStatus.value?.runtime_owner === true
    ? nativeStatus.value.finalization_recovery : undefined
  if (recovery?.abandoned_recovery_state !== 'UNCONFIRMED') return ''
  const count = recovery.abandoned_confirmed_segments
  const exact = Number.isSafeInteger(count) && count! >= 0
  const update = !exact ? '本轮新增终态数量未核实。'
    : count! > 0 ? `本轮已有独立 Raw 证据的旧任务封段 ${count} 个，已标记为排空未确认。`
    : '本轮没有确认新增的旧任务终态；已有原始证据仍予保留。'
  const remaining = recovery.abandoned_more_segments === true
    ? '仍有候选未能核查或超过本次处理范围；下次启动按可核实的前缀尝试继续，其他未知。'
    : '仅核查最近的未封存旧运行；其他未核证记录及接收损失仍未知。'
  return `${update}${remaining} 不代表 Facts 已提交、采集完整或旧运行已归档。`
})
const nativeSavedListener = computed(() => nativeStatus.value?.runtime_owner === true ? nativeStatus.value.saved_listener : nativeConfig.value?.saved_listener || nativeStatus.value?.saved_listener)
const nativeDeviceOptions = computed(() => Array.from(new Set(nativeHistory.value
  .map((fact) => fact.device_id === null ? '' : String(fact.device_id)).filter(Boolean))).sort((a, b) => a.localeCompare(b, undefined, { numeric: true })))
const nativeVisibleHistory = computed(() => nativeDeviceId.value === 'all'
  ? nativeHistory.value
  : nativeHistory.value.filter((fact) => String(fact.device_id ?? '') === nativeDeviceId.value))

function nativeAddressLabel(address: { host: string; port: number } | null): string {
  if (!address) return '—'
  return address.host.includes(':') ? `[${address.host}]:${address.port}` : `${address.host}:${address.port}`
}

function nativeSavedAddressLabel(listener: IntegerSyslogStatus['saved_listener']): string {
  return listener.address.includes(':') ? `[${listener.address}]:${listener.port}` : `${listener.address}:${listener.port}`
}

function nativeFormatReceivedTime(value: string): string {
  const date = syslogReceivedAtDate(value)
  return !date ? '—' : new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
  }).format(date)
}

function nativeLossLabel(loss: Record<string, number | string>): string {
  const entries = Object.entries(loss)
  const labels: Record<string, string> = {
    tcp_framing_rejections: 'TCP 已观测分帧拒绝',
    tcp_truncated_octet_frames: '其中明确截断的计数字节帧',
    tcp_receive_errors: 'TCP 接收异常（未知消息数）',
    tcp_listener_errors: 'TCP 监听接收故障（未知丢失数量）',
    udp_truncated_datagrams: 'UDP 已检测截断数据报（未作为完整 Raw 保存）',
    udp_invalid_source_datagrams: 'UDP 来源无效拒绝数据报',
    udp_receive_errors: 'UDP 接收故障（未知丢失数量）',
  }
  return entries.length ? entries.map(([key, value]) => key === 'tcp_connections_rejected_at_capacity'
    ? `TCP 容量拒绝连接 ${value} 个（非日志丢失计数）`
    : `${labels[key] || key}=${value}`).join(' · ') : '无已报告丢失'
}

function currentNativeScope(): NativeSyslogScope | undefined {
  const scope = getRuntimeConfig().integerPersistentReadOnly
  const site = activeSiteContext.value
  if (!nativeRuntimeAvailable.value || !scope || siteContextState.value === 'switching'
    || (props.nativeOnly && (!site || siteContextState.value !== 'ready' || site.revision !== scope.launchId)) || (site && site.siteId !== scope.siteId)) return undefined
  return scope
}

function isCurrentNativeScope(scope: NativeSyslogScope): boolean {
  const current = currentNativeScope()
  return current?.siteId === scope.siteId && current.launchId === scope.launchId
    && nativeScope.value?.siteId === scope.siteId && nativeScope.value?.launchId === scope.launchId
}

function requireNativeBinding<T extends { site_id: IntegerWireId; launch_id: string }>(payload: T, scope: NativeSyslogScope): T {
  if (String(payload.site_id) !== scope.siteId || payload.launch_id !== scope.launchId) {
    throw new Error('Syslog 返回结果与当前局点或 launch 不匹配，未显示结果')
  }
  return payload
}

function nativeResourcesReleased(status: IntegerSyslogStatus): boolean {
  return status.resources_released === true && ['UNAVAILABLE', 'STOPPED', 'READY'].includes(status.state)
    && status.address === null && status.tcp_address === null && status.udp_address === null
}

function isTransientNativeRequestFailure(cause: unknown): boolean {
  const { status, code } = apiErrorDetail(cause)
  return [502, 503, 504].includes(status) || status === 0 && ['CONNECTION_RESET', 'BACKEND_CONNECTION_INTERRUPTED',
    'BACKEND_RESTARTED', 'REQUEST_TIMEOUT', 'RAW_QUERY_TIMEOUT'].includes(code)
}

function reconcileNativeStopRead(status: IntegerSyslogStatus): boolean {
  if (nativeStopRead !== 'pending') return false
  if (!nativeResourcesReleased(status)) {
    nativeMayNeedStop.value = true
    return false
  }
  nativeStopRead = undefined
  nativeError.value = '监听已停止，持久化收尾未确认。'
  return true
}

function handleNativeStopReadFailure(cause: unknown): void {
  if (nativeStopRead === 'pending' && !isTransientNativeRequestFailure(cause)) {
    nativeStopRead = 'blocked'
    nativePollError.value = nativeErrorText(cause, 'status')
  }
}

function applyNativeStatus(result: IntegerSyslogStatus, scope: NativeSyslogScope): void {
  const status = requireNativeBinding(result, scope)
  nativeStatus.value = status; nativeStatusCurrent.value = true; nativePollError.value = ''
  // UNAVAILABLE requires explicit release evidence from the current owner.
  nativeMayNeedStop.value = !nativeResourcesReleased(status) && (!['READY', 'STOPPED'].includes(status.state)
    || status.address !== null || status.tcp_address !== null || status.udp_address !== null)
}

function nativeErrorText(cause: unknown, operation: 'status' | 'start' | 'stop' | 'retry' | 'history'): string {
  const detail = apiErrorDetail(cause)
  if (detail.status === 401) return '当前会话未认证，未读取 Syslog 数据。'
  if (detail.status === 403) return operation === 'history' ? '当前工作区暂未授权 Syslog History。' : '当前工作区暂未授权 Syslog。'
  if (detail.status === 409) return 'Syslog 当前范围已变化，请刷新局点后重试。'
  if (operation === 'retry') return '故障协议重试状态未确认，请刷新当前监听状态。'
  if (operation === 'start') return '监听启动状态未确认，请刷新状态或停止确认。'
  if (operation === 'stop') return '停止尚未确认完成，请刷新状态后重试。'
  if (detail.status === 503) return 'Syslog 当前不可用，请稍后重试。'
  return operation === 'history' ? 'Syslog History 暂时不可用，请稍后重试。' : 'Syslog 请求失败，请稍后重试。'
}

function discoverNativeHistoryScope(result: IntegerSyslogHistoryScopeDiscovery, scope: NativeSyslogScope): IntegerSyslogHistoryScope | undefined {
  const values = [result.capture_launch_id, result.run_id, result.session_id, result.raw_stream_id, result.segment_id]
  if (values.every((value) => value === undefined)) return undefined
  if (result.site_id === undefined || result.launch_id === undefined
    || String(result.site_id) !== scope.siteId || result.launch_id !== scope.launchId) {
    throw new Error('Syslog History scope 与当前局点或 launch 不匹配，未启用历史')
  }
  if (values.some((value) => value === undefined || (typeof value !== 'string' && typeof value !== 'number'))
    || typeof result.raw_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(result.raw_sha256)) {
    throw new Error('Syslog History scope 不完整，未启用历史')
  }
  return {
    captureLaunchId: result.capture_launch_id!, runId: result.run_id!, sessionId: result.session_id!,
    rawStreamId: result.raw_stream_id!, segmentId: result.segment_id!, rawSha256: result.raw_sha256,
  }
}

function validateNativeHistory(result: IntegerSyslogHistoryPage, scope: NativeSyslogScope, historyScope: IntegerSyslogHistoryScope, limit: number): IntegerSyslogHistoryPage {
  requireNativeBinding(result, scope)
  if (
    result.capture_launch_id !== historyScope.captureLaunchId
    || String(result.run_id) !== String(historyScope.runId)
    || String(result.session_id) !== String(historyScope.sessionId)
    || String(result.raw_stream_id) !== String(historyScope.rawStreamId)
    || String(result.segment_id) !== String(historyScope.segmentId)
    || !Array.isArray(result.items) || result.items.length > limit
    || result.has_more !== (result.next_cursor !== null)
  ) throw new Error('已批准 Syslog History scope 或分页元数据不匹配，未显示结果')
  return result
}

function cancelNativeTrafficPoll(): void {
  nativeTrafficRequest?.abort()
  nativeTrafficRequest = undefined
}

async function pollNativeTraffic(): Promise<void> {
  const scope = nativeScope.value
  if (!nativeTrafficVisible || !nativeMode.value || (props.nativeOnly && props.active === false) || !scope || !isCurrentNativeScope(scope)
    || nativeBusy.value || nativeTrafficRequest || nativeStopRead === 'blocked'
    || (nativeStopRead !== 'pending' && (nativeStatus.value?.runtime_owner !== true || !nativeMayNeedStop.value))) return
  const request = nativeTrafficRequest = new AbortController()
  const generation = nativeGeneration
  try {
    const result = await getIntegerSyslogStatus(scope.siteId,scope.launchId,request.signal)
    if (nativeTrafficRequest !== request || request.signal.aborted || generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
    const wasRunning = nativeMayNeedStop.value
    applyNativeStatus(result,scope)
    if (reconcileNativeStopRead(result) || wasRunning && result.state === 'STOPPED' && !nativeMayNeedStop.value) {
      await refreshNativeHistoryScope(scope,request.signal,generation)
    }
  } catch (cause) {
    if (nativeTrafficRequest === request && !request.signal.aborted && generation === nativeGeneration && isCurrentNativeScope(scope)) {
      nativeStatusCurrent.value = false
      nativePollError.value = nativeErrorText(cause,'status')
      handleNativeStopReadFailure(cause)
    }
  } finally { if (nativeTrafficRequest === request) nativeTrafficRequest = undefined }
}

function resetNative(message = ''): void {
  nativeGeneration += 1
  nativeStopRead = undefined
  cancelNativeTrafficPoll()
  nativeRequest?.abort(); nativeHistoryRequest?.abort()
  nativeRequest = undefined; nativeHistoryRequest = undefined
  fullNativeHistoryOpen.value = false
  nativeScope.value = undefined; nativeStatus.value = undefined; nativeConfig.value = undefined
  nativeStatusCurrent.value = false; nativeMayNeedStop.value = false; nativeBusy.value = ''; nativeError.value = message; nativeConfigError.value = ''; nativePollError.value = ''
  nativeHistory.value = []; nativeHistoryScope.value = undefined; nativeHistoryState.value = message ? 'failed' : 'idle'
  nativeRawSaveState.value = 'idle'; nativeRawSaveError.value = ''
  nativeHistoryError.value = ''; nativeHistoryHasMore.value = false; nativeHistoryCursor.value = null; nativeDeviceId.value = 'all'
}

function discardNativeHistory(): void {
  nativeHistoryRequest?.abort(); nativeHistoryRequest = undefined
  nativeHistory.value = []; nativeHistoryHasMore.value = false; nativeHistoryCursor.value = null; nativeDeviceId.value = 'all'
}
async function refreshNativeHistoryScope(scope: NativeSyslogScope, signal: AbortSignal, generation: number): Promise<void> {
  try {
    const result = discoverNativeHistoryScope(await getIntegerSyslogHistoryScope(scope.siteId, scope.launchId, signal), scope)
    if (signal.aborted || generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
    // A successful stop can issue a different closed segment approval. Do
    // not leave rows or pagination from an older segment beneath its scope.
    const previous = nativeHistoryScope.value
    if (!previous || !result || (['captureLaunchId', 'runId', 'sessionId', 'rawStreamId', 'segmentId', 'rawSha256'] as const)
      .some(key => String(previous[key]) !== String(result[key]))) {
      discardNativeHistory()
      nativeRawSaveState.value = 'idle'; nativeRawSaveError.value = ''
    }
    nativeHistoryScope.value = result
    nativeHistoryState.value = nativeHistory.value.length ? 'ready' : result ? 'idle' : 'unavailable'
    nativeHistoryError.value = ''
  } catch (cause) {
    if (signal.aborted || generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
    discardNativeHistory(); nativeHistoryScope.value = undefined
    nativeHistoryState.value = apiErrorDetail(cause).status === 403 ? 'unavailable' : 'failed'
    nativeHistoryError.value = apiErrorDetail(cause).status === 403 ? '当前没有可读取的已授权 History。' : nativeErrorText(cause, 'history')
  }
}

async function initializeNative(): Promise<void> {
  if (!nativeMode.value) { resetNative(); return }
  if (props.nativeOnly && props.active === false) { resetNative(); return }
  const scope = currentNativeScope()
  if (!scope) { resetNative(siteContextState.value === 'switching' ? '正在切换局点，请稍候。' : '当前局点暂时无法进行 Syslog。'); return }
  const generation = ++nativeGeneration
  nativeStopRead = undefined
  fullNativeHistoryOpen.value = false
  cancelNativeTrafficPoll()
  nativeRequest?.abort(); nativeHistoryRequest?.abort()
  const request = nativeRequest = new AbortController()
  if (nativeScope.value?.siteId !== scope.siteId || nativeScope.value?.launchId !== scope.launchId) nativeMayNeedStop.value = false
  nativeScope.value = scope; nativeStatus.value = undefined; nativeConfig.value = undefined; nativeDraft.value = undefined; nativeStatusCurrent.value = false
  nativeBusy.value = 'status'; nativeError.value = ''; nativeConfigError.value = ''; nativePollError.value = ''; nativeHistory.value = []; nativeHistoryScope.value = undefined
  nativeHistoryState.value = 'idle'; nativeHistoryError.value = ''; nativeHistoryHasMore.value = false; nativeHistoryCursor.value = null; nativeDeviceId.value = 'all'
  try {
    const [statusResult, configResult, historyResult] = await Promise.allSettled([
      getIntegerSyslogStatus(scope.siteId, scope.launchId, request.signal),
      getIntegerSyslogConfig(scope.siteId, scope.launchId, request.signal),
      getIntegerSyslogHistoryScope(scope.siteId, scope.launchId, request.signal),
    ])
    if (request.signal.aborted || generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
    if (statusResult.status === 'fulfilled') {
      applyNativeStatus(statusResult.value, scope)
    } else nativeError.value = nativeErrorText(statusResult.reason, 'status')
    if (configResult.status === 'fulfilled') nativeConfig.value = requireNativeBinding(configResult.value, scope)
    else nativeConfigError.value = nativeErrorText(configResult.reason, 'status')
    if (historyResult.status === 'fulfilled') {
      nativeHistoryScope.value = discoverNativeHistoryScope(historyResult.value, scope)
      nativeHistoryState.value = nativeHistoryScope.value ? 'idle' : 'unavailable'
    } else {
      nativeHistoryState.value = apiErrorDetail(historyResult.reason).status === 403 ? 'unavailable' : 'failed'
      nativeHistoryError.value = apiErrorDetail(historyResult.reason).status === 403 ? '当前没有可读取的已授权 History。' : nativeErrorText(historyResult.reason, 'history')
    }
  } catch (cause) {
    if (!request.signal.aborted && generation === nativeGeneration) nativeError.value = nativeErrorText(cause, 'status')
  } finally {
    if (nativeRequest === request) { nativeRequest = undefined; nativeBusy.value = '' }
  }
}

function editNativeConfig(): void {
  const saved = nativeSavedListener.value
  if (!nativeCanEditConfig.value || !saved) return
  nativeDraft.value = {address:saved.address,port:saved.port,tcp_enabled:saved.tcp_enabled,udp_enabled:saved.udp_enabled}
}
async function saveNativeConfig(): Promise<void> {
  const scope = nativeScope.value, saved = nativeSavedListener.value, draft = nativeDraft.value
  if (!scope || !saved || !draft || !nativeConfigEditable.value || !isCurrentNativeScope(scope)) return
  const config = {...draft}
  if (!config.address.trim() || !Number.isInteger(config.port) || config.port < 1 || config.port > 65535 || !(config.tcp_enabled || config.udp_enabled)) {
    nativeConfigError.value = '请输入有效监听地址、1～65535 端口及至少一种协议。'; return
  }
  const generation = nativeGeneration
  cancelNativeTrafficPoll()
  nativeRequest?.abort()
  const request = nativeRequest = new AbortController()
  nativeBusy.value = 'save'; nativeConfigError.value = ''
  try {
    const result = requireNativeBinding(await saveIntegerSyslogConfig(scope.siteId, scope.launchId, config, saved.revision, request.signal), scope)
    if (request.signal.aborted || generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
    if (result.model !== 'netconsole-v2-integer' || result.schema_version !== 1
      || result.saved_listener.address !== config.address || result.saved_listener.port !== config.port
      || result.saved_listener.tcp_enabled !== config.tcp_enabled || result.saved_listener.udp_enabled !== config.udp_enabled
      || !/^[0-9a-f]{64}$/.test(result.saved_listener.revision)) throw new Error('监听配置保存结果不匹配')
    nativeConfig.value = result
    nativeStatusCurrent.value = false
    const status = await getIntegerSyslogStatus(scope.siteId, scope.launchId, request.signal)
    if (request.signal.aborted || generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
    if (status.saved_listener.revision !== result.saved_listener.revision || status.runtime_owner !== true)
      throw new Error('当前监听配置尚未重新确认')
    applyNativeStatus(status, scope)
    nativeDraft.value = undefined
  } catch {
    if (generation === nativeGeneration && !request.signal.aborted && isCurrentNativeScope(scope)) {
      nativeStatusCurrent.value = false
      nativeConfigError.value = '监听配置保存尚未确认，请刷新状态后核对。不会自动启动监听。'
    }
  } finally { if (nativeRequest === request) { nativeRequest = undefined; nativeBusy.value = '' } }
}

async function restartNativeConfig(): Promise<void> {
  const scope = nativeScope.value, saved = nativeSavedListener.value, draft = nativeDraft.value
  if (!scope || !saved || !draft || !nativeLiveRestartEditable.value || !isCurrentNativeScope(scope)) return
  const config = {...draft}
  if (!config.address.trim() || !Number.isInteger(config.port) || config.port < 1 || config.port > 65535 || !(config.tcp_enabled || config.udp_enabled)) {
    nativeConfigError.value = '请输入有效监听地址、1～65535 端口及至少一种协议。'; return
  }
  if (saved.address === config.address && saved.port === config.port && saved.tcp_enabled === config.tcp_enabled
    && saved.udp_enabled === config.udp_enabled) {
    nativeConfigError.value = '监听配置未变更，无需停止正在运行的任务。'; return
  }
  const generation = nativeGeneration
  cancelNativeTrafficPoll()
  nativeRequest?.abort()
  const request = nativeRequest = new AbortController()
  nativeBusy.value = 'restart-config'; nativeConfigError.value = ''; nativeStatusCurrent.value = false
  try {
    const result = requireNativeBinding(await restartIntegerSyslogConfig(scope.siteId,scope.launchId,config,saved.revision,request.signal),scope)
    if (request.signal.aborted || generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
    const stage = result.restart_stage
    if (stage === 'RESTARTED' || stage === 'RESTARTED_PARTIAL') {
      if (result.runtime_owner !== true || result.state !== (stage === 'RESTARTED' ? 'RUNNING' : 'PARTIAL')
        || result.saved_listener.address !== config.address || result.saved_listener.port !== config.port
        || result.saved_listener.tcp_enabled !== config.tcp_enabled || result.saved_listener.udp_enabled !== config.udp_enabled
        || !/^[0-9a-f]{64}$/.test(result.saved_listener.revision)) throw new Error('重新监听结果不匹配')
      applyNativeStatus(result, scope)
      nativeDraft.value = undefined
      if (stage === 'RESTARTED_PARTIAL') nativeConfigError.value = '已应用配置并重新监听，但部分协议绑定失败；可单独重试故障协议。'
      await refreshNativeHistoryScope(scope,request.signal,generation)
      return
    }
    const messages:Record<string,string> = {
      DRAIN_UNCONFIRMED:'原监听停止/归档未确认；未应用新配置，也未重新启动。请刷新状态或停止确认。',
      STOPPED_INTERRUPTED:'原监听已停止并归档；任务关闭过程中未保存新配置，也未重新启动。',
      SAVE_UNCONFIRMED:'原监听已停止并归档；新配置保存尚未确认，未重新启动。请刷新配置。',
      SAVED_INTERRUPTED:'原监听已停止并归档，新配置已保存；任务关闭过程中未重新启动。',
      START_UNCONFIRMED:'原监听已停止并归档，新配置已保存；重新启动尚未确认，请刷新状态或停止确认，不会自动再试。',
    }
    nativeConfigError.value = messages[stage] || '监听配置切换状态未确认，请刷新后核对。'
    if (stage === 'STOPPED_INTERRUPTED' || stage === 'SAVED_INTERRUPTED') {
      applyNativeStatus(result, scope)
      nativeDraft.value = undefined
    } else {
      // The first unknown side effect determines the next permitted action.
      // Do not expose a second start/save button until a fresh status read.
      nativeStatusCurrent.value = false
      nativeMayNeedStop.value = stage !== 'SAVE_UNCONFIRMED'
    }
  } catch {
    if (!request.signal.aborted && generation === nativeGeneration && isCurrentNativeScope(scope)) {
      nativeStatusCurrent.value = false
      nativeMayNeedStop.value = true
      nativeConfigError.value = '监听配置切换状态未确认，请刷新或停止确认；不会自动再次启动。'
    }
  } finally {
    if (nativeRequest === request) { nativeRequest = undefined; nativeBusy.value = '' }
  }
}

async function performNative(operation: 'status' | 'start' | 'stop' | 'retry'): Promise<void> {
  const scope = nativeScope.value
  if (!scope || !isCurrentNativeScope(scope) || nativeBusy.value) return
  if (operation === 'start' && !nativeCanStart.value) return
  if (operation === 'stop' && !nativeCanStop.value) return
  if (operation === 'retry' && !nativeCanRetry.value) return
  cancelNativeTrafficPoll()
  nativeRequest?.abort()
  const request = nativeRequest = new AbortController()
  const generation = nativeGeneration
  nativeBusy.value = operation
  if (operation === 'status' && nativeStopRead) nativeStopRead = 'pending'
  else { nativeStopRead = undefined; nativeError.value = '' }
  if (operation !== 'status') nativeStatusCurrent.value = false
  if (operation === 'start') nativeMayNeedStop.value = true
  try {
    const result = operation === 'start'
      ? await reopenIntegerSyslog(scope.siteId, scope.launchId, request.signal)
      : operation === 'stop'
        ? await stopIntegerSyslog(scope.siteId, scope.launchId, request.signal)
        : operation === 'retry'
          ? await retryMissingIntegerSyslog(scope.siteId, scope.launchId, request.signal)
          : await getIntegerSyslogStatus(scope.siteId, scope.launchId, request.signal)
    if (request.signal.aborted || generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
    applyNativeStatus(result, scope)
    if (operation === 'stop' || operation === 'status' && reconcileNativeStopRead(result)) {
      await refreshNativeHistoryScope(scope, request.signal, generation)
    }
  } catch (cause) {
    if (!request.signal.aborted && generation === nativeGeneration && isCurrentNativeScope(scope)) {
      const code = apiErrorDetail(cause).status
      nativeStatusCurrent.value = false
      if (operation === 'start' && (code === 401 || code === 403)) nativeMayNeedStop.value = false
      nativeError.value = nativeErrorText(cause, operation)
      if (operation === 'status') handleNativeStopReadFailure(cause)
      if (operation === 'stop' && isTransientNativeRequestFailure(cause)) {
        nativeStopRead = 'pending'
        try {
          const status = await getIntegerSyslogStatus(scope.siteId, scope.launchId, request.signal)
          if (request.signal.aborted || generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
          applyNativeStatus(status, scope)
          if (reconcileNativeStopRead(status)) await refreshNativeHistoryScope(scope, request.signal, generation)
        } catch (readError) {
          if (!request.signal.aborted && generation === nativeGeneration && isCurrentNativeScope(scope)) {
            handleNativeStopReadFailure(readError)
          }
        }
      } else if (operation === 'stop') nativeStopRead = 'blocked'
    }
  } finally {
    if (nativeRequest === request) { nativeRequest = undefined; nativeBusy.value = '' }
  }
}

async function loadNativeHistory(afterSequence?: IntegerWireId): Promise<void> {
  const scope = nativeScope.value, historyScope = nativeHistoryScope.value
  if (!scope || !isCurrentNativeScope(scope) || !historyScope) { nativeHistoryState.value = 'unavailable'; nativeHistoryError.value = '当前没有可读取的已授权 History。'; return }
  nativeHistoryRequest?.abort()
  const request = nativeHistoryRequest = new AbortController()
  const generation = nativeGeneration
  const limit = 32
  nativeHistoryState.value = 'loading'; nativeHistoryError.value = ''
  try {
    const page = validateNativeHistory(await getIntegerSyslogHistory(scope.siteId, scope.launchId, historyScope, {
      afterSequence, limit, signal: request.signal,
    }), scope, historyScope, limit)
    if (request.signal.aborted || generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
    nativeHistory.value = afterSequence === undefined ? page.items : [...nativeHistory.value, ...page.items]
    nativeHistoryHasMore.value = page.has_more; nativeHistoryCursor.value = page.next_cursor; nativeHistoryState.value = 'ready'
    if (nativeDeviceId.value !== 'all' && !nativeDeviceOptions.value.includes(nativeDeviceId.value)) nativeDeviceId.value = 'all'
  } catch (cause) {
    if (request.signal.aborted || generation !== nativeGeneration) return
    nativeHistory.value = []; nativeHistoryHasMore.value = false; nativeHistoryCursor.value = null
    nativeHistoryState.value = 'failed'; nativeHistoryError.value = nativeErrorText(cause, 'history')
  } finally {
    if (nativeHistoryRequest === request) nativeHistoryRequest = undefined
  }
}

async function saveNativeHistoryRaw(): Promise<void> {
  const scope = nativeScope.value, historyScope = nativeHistoryScope.value
  if (!scope || !historyScope || !isCurrentNativeScope(scope) || nativeRawSaveState.value === 'saving') return
  const generation = nativeGeneration
  nativeRawSaveState.value = 'saving'; nativeRawSaveError.value = ''
  try {
    const result = await downloadBackendResource(integerSyslogHistoryRawDownloadRequest(scope.siteId, scope.launchId, historyScope))
    if (generation !== nativeGeneration || !isCurrentNativeScope(scope)
      || nativeHistoryScope.value?.rawSha256 !== historyScope.rawSha256) return
    nativeRawSaveState.value = result.status === 'saved' ? 'saved' : result.status === 'cancelled' ? 'cancelled'
      : result.status === 'started' ? 'started' : 'failed'
    nativeRawSaveError.value = result.status === 'failed' ? result.error || 'Syslog Raw 保存未确认' : ''
  } catch (cause) {
    if (generation !== nativeGeneration || !isCurrentNativeScope(scope)) return
    nativeRawSaveState.value = 'failed'
    nativeRawSaveError.value = cause instanceof Error ? cause.message : 'Syslog Raw 保存未确认'
  }
}

watch([nativeMode, () => activeSiteContext.value?.siteId, () => activeSiteContext.value?.revision, siteContextState], () => {
  if (nativeMode.value) void initializeNative()
  else resetNative()
})
watch(() => props.active, () => { if (props.nativeOnly) void initializeNative() })
onMounted(() => {
  nativeTrafficVisible = true
  nativeTrafficTimer = setInterval(() => { void pollNativeTraffic() }, 2000)
  removeNativeRuntimeListener = onPlatformRuntimeStatusChanged((status) => {
    nativeRuntimeRevision.value += 1
    nativeRuntimeAvailable.value = !status || status.state === 'ready'
    if (props.nativeOnly && !nativeRuntimeAvailable.value) { resetNative('当前 Syslog 运行时暂不可用。'); return }
    void initializeNative()
  })
  void initializeNative()
})
onActivated(() => { nativeTrafficVisible = true })
onDeactivated(() => { nativeTrafficVisible = false; cancelNativeTrafficPoll() })
onBeforeUnmount(() => {
  nativeTrafficVisible = false
  if (nativeTrafficTimer !== undefined) clearInterval(nativeTrafficTimer)
  resetNative(); removeNativeRuntimeListener?.()
})

const syslogTableDefinitions: Array<{ key: GroundSyslogTableKey; title: string; fields: string[] }> = [
  { key: 'active-link-switch', title: 'WMESH 主链路切换', fields: ['receive_time', 'device_time', 'train_no', 'mr_name', 'source_ip', 'system_name', 'previous_peer_name', 'previous_rssi', 'peer_name', 'rssi', 'parsed_details', 'reason_text', 'identity_status'] },
  { key: 'link-down', title: 'WMESH Link Down', fields: ['receive_time', 'device_time', 'train_no', 'mr_name', 'source_ip', 'system_name', 'peer_name', 'rssi', 'reason_text', 'identity_status'] },
  { key: 'link-up', title: 'WMESH Link Up', fields: ['receive_time', 'device_time', 'train_no', 'mr_name', 'source_ip', 'system_name', 'peer_name', 'rssi', 'identity_status'] },
  { key: 'other', title: '其他 Syslog', fields: ['receive_time', 'device_time', 'train_no', 'mr_name', 'source_ip', 'system_name', 'event_type', 'identity_status'] },
]
const columnsForTable = (fields: string[]) => syslogColumns.filter((column) => ['selection', 'actions'].includes(String(column.key)) || fields.includes(String(column.key))).map((column) => fields.includes(String(column.key)) ? { ...column, visible: true } : column)
const syslogTables = computed(() => syslogTableDefinitions.map((definition) => ({
  ...definition,
  page: syslogCategoryPages[definition.key],
  columns: columnsForTable(definition.fields),
})))
function handleTableSelection(key: GroundSyslogTableKey, rows: GroundSyslogRecord[]): void {
  selectedByTable.set(key, rows)
  selectedSyslogRecords.value = [...selectedByTable.values()].flat()
}
watch(syslogCategoryRevision, () => {
  selectedByTable.clear()
  selectedSyslogRecords.value = []
})
const cards = computed(() => [
  ['today_received', '今日接收日志（登记）'], ['active_files', '活动文件'],
  ['parse_failed_files', '解析失败文件'], ['raw_missing_files', '原始数据缺失（登记）'],
  ['wmesh_events', 'WMESH 事件'], ['data_status', '数据状态'],
].map(([key, label]) => ({ key, label: t(`ground.syslog.stat_${key}`, label), value: syslogStatistics?.value?.[key] ?? '—' })))
const statusItems = computed<V2StatusStripItem[]>(() => cards.value.map((card) => ({
  label: card.label,
  value: card.key === 'data_status' ? groundStatusLabel(String(card.value)) : card.value,
  tone: ['parse_failed_files', 'raw_missing_files'].includes(card.key) && Number(card.value) > 0 ? 'danger' : 'default',
})))
function sortChanged({ order }: { order: string | null }) {
  syslogSortOrder.value = order === 'ascending' ? 'asc' : 'desc'
  syslogFilter.page = 1
  resetSyslogCategoryPages()
  void loadSyslog()
}

function changeCategoryPage(): void {
  void loadSyslog()
}

function changeCategoryPageSize(page: { page: number }): void {
  page.page = 1
  void loadSyslog()
}
</script>

<template>
<section v-if="nativeMode" class="ground-subpage native-syslog-page" data-testid="mature-syslog">
  <header class="native-syslog-heading">
    <div><h2>Syslog</h2><span class="subtitle">受信设备日志 · TCP / UDP 原生监听与已授权 History</span></div>
    <el-tag :type="!nativeStatusCurrent ? 'warning' : nativeStatus?.state === 'RUNNING' ? 'success' : nativeStatus?.state === 'PARTIAL' ? 'warning' : nativeStatus?.state === 'UNAVAILABLE' ? 'danger' : 'info'">{{ nativeStatusLabel }}</el-tag>
  </header>
  <div class="native-syslog-actions">
    <el-button type="primary" :loading="nativeBusy === 'start'" :disabled="!nativeCanStart" data-testid="mature-syslog-start" @click="performNative('start')">启动监听</el-button>
    <el-button type="danger" plain :loading="nativeBusy === 'stop'" :disabled="!nativeCanStop" data-testid="mature-syslog-stop" @click="performNative('stop')">停止监听</el-button>
    <el-button v-if="nativeStatus?.runtime_owner && nativeStatus.state === 'PARTIAL'" type="warning" plain
      :loading="nativeBusy === 'retry'" :disabled="!nativeCanRetry" data-testid="mature-syslog-retry-missing"
      @click="performNative('retry')">恢复故障协议（不中断正常监听）</el-button>
    <el-button :loading="nativeBusy === 'status'" :disabled="Boolean(nativeBusy)" data-testid="mature-syslog-status" @click="performNative('status')">刷新状态</el-button>
  </div>
  <el-alert v-if="nativeError" :title="nativeError" type="error" :closable="false" />
  <el-alert v-if="nativePollError" :title="nativePollError" type="warning" :closable="false" />
  <el-alert v-if="nativeConfigError" :title="nativeConfigError" type="warning" :closable="false" />
  <div class="native-syslog-state" :class="`state-${(nativeStatusCurrent && nativeStatus?.state || 'unknown').toLowerCase()}`">
    <strong>当前状态：{{ nativeStatusLabel }}</strong>
    <span v-if="nativeStatus">停止状态由 Host 确认后才可读取已授权 History</span>
    <span v-else>等待读取状态</span>
  </div>
  <section v-if="nativeConfig || nativeStatus" class="native-syslog-card" aria-label="Syslog 监听配置">
    <header><h3>监听配置</h3><span class="muted">{{ nativeStatus?.runtime_owner ? "停止排空后可配置" : "Host 只读配置" }}</span></header>
    <div class="native-syslog-config">
      <span>地址 / 端口 <b>{{ nativeSavedListener ? nativeSavedAddressLabel(nativeSavedListener) : '—' }}</b></span>
      <span>TCP <b>{{ nativeProtocols[0].enabled ? '已启用' : '已禁用' }}</b></span>
      <span>UDP <b>{{ nativeProtocols[1].enabled ? '已启用' : '已禁用' }}</b></span>
    </div>
    <template v-if="nativeStatus?.runtime_owner === true">
      <el-button v-if="!nativeDraft" :disabled="!nativeCanEditConfig" data-testid="mature-syslog-edit-config" @click="editNativeConfig">编辑监听配置</el-button>
      <div v-else class="native-syslog-config" data-testid="mature-syslog-config-editor">
        <el-input v-model="nativeDraft.address" placeholder="监听地址" :disabled="Boolean(nativeBusy)" />
        <el-input-number v-model="nativeDraft.port" :min="1" :max="65535" controls-position="right" :disabled="Boolean(nativeBusy)" />
        <el-checkbox v-model="nativeDraft.tcp_enabled" :disabled="Boolean(nativeBusy)">TCP 接收</el-checkbox>
        <el-checkbox v-model="nativeDraft.udp_enabled" :disabled="Boolean(nativeBusy)">UDP 接收</el-checkbox>
        <template v-if="nativeMayNeedStop">
          <p>变更监听需要停止并排空原任务，确认归档后保存新配置并重新监听；期间可能有短暂接收间断。</p>
          <el-button type="warning" :disabled="!nativeLiveRestartEditable" :loading="nativeBusy === 'restart-config'"
            data-testid="mature-syslog-restart-config" @click="restartNativeConfig">确认停止、归档并重新监听</el-button>
        </template>
        <el-button v-else type="primary" :disabled="!nativeConfigEditable" :loading="nativeBusy === 'save'" data-testid="mature-syslog-save-config" @click="saveNativeConfig">保存配置</el-button>
        <el-button :disabled="Boolean(nativeBusy)" @click="nativeDraft = undefined">取消</el-button>
      </div>
    </template>
    <table class="native-syslog-table" data-testid="mature-syslog-protocols">
      <thead><tr><th>协议</th><th>配置</th><th>实际状态</th><th>实际地址</th></tr></thead>
      <tbody><tr v-for="protocol in nativeProtocols" :key="protocol.key">
        <th>{{ protocol.label }}</th><td>{{ protocol.enabled ? '已启用' : '已禁用' }}</td>
        <td>{{ !nativeStatusCurrent ? '未确认' : protocol.address ? '正在监听' : '未监听' }}
          <span v-if="nativeStatusCurrent && Object.prototype.hasOwnProperty.call(nativeStatus?.bind_errors || {}, protocol.label)">
            （绑定失败，错误码 {{ nativeStatus?.bind_errors?.[protocol.label as 'TCP' | 'UDP'] ?? '未知' }}）
          </span>
          <span v-if="nativeStatusCurrent && Object.prototype.hasOwnProperty.call(nativeStatus?.receive_errors || {}, protocol.label)">
            （接收故障，错误码 {{ nativeStatus?.receive_errors?.[protocol.label as 'TCP' | 'UDP'] ?? '未知' }}）
          </span></td><td>{{ nativeAddressLabel(protocol.address) }}</td>
      </tr></tbody>
    </table>
    <p class="muted">{{ nativeProtocolSummary }} · 丢失/容量证据：{{ nativeStatusCurrent ? nativeLossLabel(nativeStatus?.loss || {}) : '未确认' }} · 未观测链路/系统丢失未知</p>
    <div v-if="nativeTraffic" data-testid="mature-syslog-traffic">
      <p><strong>本次监听应用层统计</strong> · TCP 活动接收连接 {{ nativeTraffic.TCP.active_connections }} / 累计接纳 {{ nativeTraffic.TCP.accepted_connections }}</p>
      <table class="native-syslog-table">
        <thead><tr><th>协议</th><th>已接收完整载荷</th><th>已确认 Raw 回执</th><th>准入前拒绝</th></tr></thead>
        <tbody><tr v-for="protocol in (['TCP','UDP'] as const)" :key="protocol">
          <th>{{ protocol }}</th><td>{{ nativeTraffic[protocol].received_records }} 条 / {{ nativeTraffic[protocol].received_payload_bytes }} B</td>
          <td>{{ nativeTraffic[protocol].raw_confirmed_records }} 条 / {{ nativeTraffic[protocol].raw_confirmed_payload_bytes }} B</td>
          <td>{{ nativeTraffic[protocol].rejected_before_admission }} 条</td>
        </tr></tbody>
      </table>
      <p class="muted">TCP 完整消息与 UDP 数据报统计应用层载荷，不含分帧及网络头。Raw 回执未确认不等于丢失；活动连接包括正在排空的接收处理。</p>
    </div>
    <p v-if="nativeStatusCurrent && nativeStatus?.previous_stop_failure && !nativeStatus.loss.failure_code" class="muted">
      上次停止的持久化收尾未确认（{{ nativeLossLabel(nativeStatus.previous_stop_failure) }}）
    </p>
    <p v-if="nativeRecoveryMessage" data-testid="mature-syslog-finalization-recovery">{{ nativeRecoveryMessage }}</p>
    <div v-if="nativeAbandonedRecoveryMessage" data-testid="mature-syslog-abandoned-recovery" role="status">
      <p><strong>异常退出的旧 Syslog 运行（未封存）</strong> · {{ nativeAbandonedRecoveryMessage }}</p>
      <p class="muted">在任务中心的历史任务中选择 Syslog、排空未确认，核查已记录的任务；不要把它们当作正常历史归档。</p>
    </div>
    <div v-if="nativeRunStorage" data-testid="mature-syslog-sealed-storage">
      <p><strong>本次采集已确认落盘</strong> · {{ nativeRunStorage.closed ? 'Raw 已封存' : 'Raw 已验证前缀' }}</p>
      <p>日志 {{ nativeRunStorage.sealed_records }} 条 / {{ nativeRunStorage.sealed_segments }} 段 · 消息 {{ nativeRunStorage.message_payload_bytes }} B<span v-if="Number.isSafeInteger(nativeStatus?.confirmed_facts) && (nativeStatus?.confirmed_facts ?? -1) >= 0"> · 已确认结构化事实 {{ nativeStatus?.confirmed_facts }} 条</span></p>
      <p>Raw 文件 {{ nativeRunStorage.raw_file_bytes }} B · 回执 {{ nativeRunStorage.receipt_file_bytes }} B · 封存标记 {{ nativeRunStorage.close_marker_bytes }} B</p>
      <p v-if="nativeRunStorage.closed && (Number(nativeStatus?.loss?.udp_receive_errors || 0) + Number(nativeStatus?.loss?.tcp_listener_errors || 0)) > 0" class="muted">本次存在接收故障，仅封存已确认的 Raw；故障期间未知丢失无法由归档证明。</p>
      <p class="muted">仅统计本次已验证的逻辑文件字节，非局点总空间、物理磁盘占用或完整历史。</p>
    </div>

    <div v-if="nativeLiveRaw" class="native-syslog-live-raw" data-testid="mature-syslog-live-raw">
      <p><strong>实时已确认原始日志</strong> · 本次共 {{ nativeLiveRaw.total_count }} 条<span v-if="nativeLiveRaw.has_more">，仅展示最近 32 条</span></p>
      <p class="muted">只显示 Raw 和独立回执已确认的日志文本预览（UTF-8 显示，最多 256 字节）；未识别设备身份，未确认 Facts 或历史归档。完整原文保留于 Raw。</p>
      <table v-if="nativeLiveRaw.items.length" class="native-syslog-table">
        <thead><tr><th>协议</th><th>来源</th><th>接收时间</th><th>原始字节</th><th>消息预览</th></tr></thead>
        <tbody><tr v-for="row in nativeLiveRaw.items" :key="row.sequence">
          <td>{{ row.transport }}</td><td>{{ nativeAddressLabel({ host: row.source_ip, port: row.source_port }) }}</td>
          <td>{{ nativeFormatReceivedTime(row.received_ns) }}</td><td>{{ row.raw_byte_length }}</td>
          <td class="native-syslog-raw-preview-text">{{ row.text_preview }}<span v-if="row.truncated">…（截断）</span></td>
        </tr></tbody>
      </table>
      <p v-else class="muted">当前尚无已确认 Raw 消息。</p>
    </div>
  </section>
  <section class="native-syslog-card native-syslog-history" aria-label="Syslog History">
    <header><h3>{{ nativeStatus?.runtime_owner === true ? '最近已封存日志' : '已授权 History' }}</h3><span class="muted">只读；当前封段的读取范围由 Host 自动提供</span></header>
    <div v-if="nativeStatusCurrent && nativeStatus?.runtime_owner === true" class="native-syslog-history-toolbar">
      <el-button data-testid="mature-syslog-full-history-toggle" @click="fullNativeHistoryOpen = !fullNativeHistoryOpen">{{ fullNativeHistoryOpen ? '收起完整历史查询' : '完整历史查询' }}</el-button>
      <span class="muted">最近封段不是完整历史；按设备、主备管理地址和时间跨运行查询。</span>
    </div>
    <GroundNativeHistoryPlayback v-if="fullNativeHistoryOpen && nativeStatusCurrent && nativeStatus?.runtime_owner === true" syslog-only />

    <template v-if="nativeHistoryScope">
      <div class="native-syslog-history-toolbar">
        <el-select v-model="nativeDeviceId" clearable placeholder="全部设备" data-testid="mature-syslog-device-filter">
          <el-option label="全部设备" value="all" />
          <el-option v-for="deviceId in nativeDeviceOptions" :key="deviceId" :label="`设备 ${deviceId}`" :value="deviceId" />
        </el-select>
        <el-button :loading="nativeHistoryState === 'loading'" data-testid="mature-syslog-history-query" @click="loadNativeHistory()">读取 History</el-button>
        <el-button :disabled="nativeRawSaveState === 'saving'" :loading="nativeRawSaveState === 'saving'" data-testid="mature-syslog-history-raw-save" @click="saveNativeHistoryRaw()">{{ nativeRawSaveState === 'saving' ? '保存中…' : '保存封段 Raw' }}</el-button>
        <el-button v-if="nativeHistoryHasMore && nativeHistoryCursor !== null" :loading="nativeHistoryState === 'loading'" @click="loadNativeHistory(nativeHistoryCursor)">继续加载</el-button>
      </div>
      <p v-if="nativeRawSaveState !== 'idle'" role="status" data-testid="mature-syslog-history-raw-status">{{ nativeRawSaveState === 'saved' ? '已保存已授权封段 Raw' : nativeRawSaveState === 'cancelled' ? '已取消保存 Syslog Raw' : nativeRawSaveState === 'started' ? '已开始保存 Syslog Raw' : nativeRawSaveState === 'failed' ? nativeRawSaveError : '正在保存 Syslog Raw' }}</p>
      <el-alert v-if="nativeHistoryError" :title="nativeHistoryError" type="error" :closable="false" />
      <p v-if="nativeHistoryState === 'loading'" class="muted">正在读取已授权 History…</p>
      <table v-if="nativeVisibleHistory.length" class="native-syslog-table" data-testid="mature-syslog-history">
        <thead><tr><th>协议</th><th>设备</th><th>来源</th><th>接收时间</th><th>映射 / 解析</th><th>消息</th></tr></thead>
        <tbody><tr v-for="fact in nativeVisibleHistory" :key="String(fact.sequence)">
          <td>{{ fact.transport }}</td><td>{{ fact.device_id === null ? '未识别设备' : `设备 ${fact.device_id}` }}</td>
          <td>{{ fact.source_ip }}:{{ fact.source_port }}</td><td>{{ nativeFormatReceivedTime(fact.received_ns) }}</td>
          <td>{{ fact.mapping_state }} / {{ fact.parse_state }}</td><td>{{ fact.message }}</td>
        </tr></tbody>
      </table>
      <p v-else-if="nativeHistoryState === 'ready'" class="muted">没有可显示的 History。</p>
    </template>
    <SyslogCommittedPreview v-else-if="nativeCommittedPreview"
      :key="`${nativeCommittedPreview.scope.siteId}:${nativeCommittedPreview.scope.launchId}`"
      :site-id="nativeCommittedPreview.scope.siteId" :launch-id="nativeCommittedPreview.scope.launchId"
      :total="nativeCommittedPreview.total" :is-current="isCurrentCommittedPreview" />
    <p v-else class="muted">当前没有可读取的已授权 History；停止并完成 Host 归档后再查询。</p>
  </section>
</section>
<section v-else class="ground-subpage">
        <V2StatusStrip :items="statusItems" aria-label="Syslog 统计" />
        <p class="statistics-note">{{ t('ground.syslog.index_scope', '统计范围：所选运行的登记索引，不受列表筛选影响；跨日文件的今日条数显示为空。文件缺失统计不代替磁盘完整性校验。') }}</p>
        <NcLogWorkspace :loading="syslogLoading">
          <template #header>
            <V2QueryToolbar label="Syslog 查询工具栏" :busy="syslogLoading" class="syslog-common-filters" @submit="syslogFilter.page = 1; resetSyslogCategoryPages(); loadSyslog()">
              <el-input v-model="syslogFilter.trainId" clearable :placeholder="t('ground.train_id', '列车 ID')" />
              <el-input v-model="syslogFilter.mrName" clearable :placeholder="t('ground.v2.mr_name', 'MR 设备名称')" />
              <NcMultiValueFilter v-model="syslogFilter.mrRole" :options="['CT', 'CW']" placeholder="CT/CW" />
              <el-input v-model="syslogFilter.sourceIp" clearable :placeholder="t('ground.v2.source_ip', '来源 IP')" />
              <NcMultiValueFilter v-model="syslogFilter.eventType" :options="['MESH_LINKUP', 'MESH_LINKDOWN', 'MESH_ACTIVELINK_SWITCH', 'IFNET_PHY_UPDOWN', 'CFGMAN_CFGCHANGED']" :labels="Object.fromEntries(['MESH_LINKUP', 'MESH_LINKDOWN', 'MESH_ACTIVELINK_SWITCH', 'IFNET_PHY_UPDOWN', 'CFGMAN_CFGCHANGED'].map((value) => [value, groundEventLabel(value)]))" :placeholder="t('ground.v2.raw_event', '原始事件')" />
              <el-input v-model="syslogFilter.peerName" clearable :placeholder="t('ground.v2.ap_name_mac', 'AP 名称或 MAC')" />
              <el-date-picker v-model="syslogTimeRange" type="datetimerange" :start-placeholder="t('ground.v2.syslog_start_time', '开始时间')" :end-placeholder="t('ground.v2.syslog_end_time', '结束时间')" />
              <template #actions>
                <el-button @click="syslogAdvancedFiltersOpen = !syslogAdvancedFiltersOpen">{{ t('ground.v2.syslog_advanced_count', '高级筛选（{count} 个条件）').replace('{count}', String(syslogAdvancedFilterCount)) }}</el-button>
                <el-checkbox v-model="syslogAutoRefresh">{{ t('ground.v2.auto_refresh', '自动刷新') }}{{ historicalRun ? t('ground.syslog.auto_refresh_30', '（30 秒）') : '' }}</el-checkbox>
                <el-button-group size="small"><el-button :type="syslogViewMode === 'table' ? 'primary' : 'default'" @click="syslogViewMode = 'table'">表格</el-button><el-button :type="syslogViewMode === 'stream' ? 'primary' : 'default'" @click="syslogViewMode = 'stream'">流式列表</el-button></el-button-group>
                <el-button type="primary" :icon="Refresh" :loading="syslogLoading" native-type="submit">{{ t('ground.v2.query', '查询') }}</el-button>
              </template>
            </V2QueryToolbar>
            <el-collapse-transition>
              <div v-show="syslogAdvancedFiltersOpen" class="toolbar log-filter-grid syslog-advanced-filters">
                <el-input v-model="syslogFilter.systemName" clearable placeholder="system_name" />
                <el-input v-model="syslogFilter.facility" clearable placeholder="Facility" />
                <NcMultiValueFilter v-model="syslogFilter.severity" :options="['info', 'warning', 'error']" :labels="{ info: t('ground.v2.syslog_info', '提示'), warning: t('ground.v2.syslog_warning', '警告'), error: t('ground.v2.syslog_error', '错误') }" :placeholder="t('ground.v2.severity', '严重级别')" />
                <NcMultiValueFilter v-model="syslogFilter.identityStatus" :options="['VERIFIED', 'UNIDENTIFIED', 'IDENTITY_CONFLICT']" :labels="{ VERIFIED: t('ground.v2.syslog_verified', '身份已确认'), UNIDENTIFIED: t('ground.v2.syslog_unidentified', '来源未识别'), IDENTITY_CONFLICT: t('ground.v2.syslog_identity_conflict', '身份冲突') }" :placeholder="t('ground.v2.identity_state', '身份状态')" />
                <NcMultiValueFilter v-model="syslogFilter.eventFamily" :options="['WMESH', 'IFNET', 'CFGMAN']" :placeholder="t('ground.v2.event_family', '事件族')" />
                <NcMultiValueFilter v-model="syslogFilter.commandSource" :options="['snmp', 'cli', 'netconf']" :labels="{ snmp: 'SNMP', cli: 'CLI', netconf: 'NETCONF' }" :placeholder="t('ground.v2.control_source', '控制来源')" />
                <NcMultiValueFilter v-model="syslogFilter.physicalState" :options="['UP', 'DOWN']" :labels="{ UP: t('ground.v2.syslog_up', '开启'), DOWN: t('ground.v2.syslog_down', '关闭') }" :placeholder="t('ground.v2.radio_state', '射频状态')" />
                <NcMultiValueFilter v-model="syslogFilter.correlationStatus" :options="['CORRELATED', 'UNCORRELATED']" :labels="{ CORRELATED: t('ground.v2.syslog_correlated', '已关联'), UNCORRELATED: t('ground.v2.syslog_uncorrelated', '未关联') }" :placeholder="t('ground.v2.association_state', '关联状态')" />
                <NcMultiValueFilter v-model="syslogFilter.correlationConfidence" :options="['HIGH', 'MEDIUM']" :labels="{ HIGH: t('ground.v2.syslog_confidence_high', '高置信度'), MEDIUM: t('ground.v2.syslog_confidence_medium', '中置信度') }" :placeholder="t('ground.v2.association_confidence', '关联置信度')" />
                <NcMultiValueFilter v-model="syslogFilter.dataSource" :options="['ACTIVE', 'ARCHIVE']" :labels="{ ACTIVE: t('ground.v2.syslog_active_raw', '活动原始文件'), ARCHIVE: t('ground.v2.syslog_ready_archive', 'READY 归档') }" :placeholder="t('ground.v2.source', '数据来源')" />
                <el-input v-model="syslogFilter.keyword" clearable :placeholder="t('ground.v2.raw_keyword', '原始内容关键字')" />
              </div>
            </el-collapse-transition>
          </template>
          <template #summary>
            <section v-if="syslogIssue" class="syslog-failure">
          <el-alert
            :title="t('ground.syslog.failure_title', 'Syslog 日志暂时无法加载')"
            :description="syslogIssue.message"
            type="error"
            :closable="false"
            show-icon
          />
          <div class="coverage-strip">
            <span>{{ t('ground.syslog.backend_status', 'Backend 状态') }} <b>{{ groundStatusLabel(syslogBackendState) }}</b></span>
            <span>{{ t('ground.syslog.error_type', '错误类型') }} <b>{{ syslogErrorCode || 'UNKNOWN_ERROR' }}</b></span>
            <span>{{ t('ground.syslog.failure_count', '失败次数') }} <b>{{ syslogFailureCount }}</b></span>
            <span>{{ t('ground.syslog.last_attempt', '最近尝试') }} <b>{{ syslogLastAttemptAt || '—' }}</b></span>
            <span v-if="syslogRequestId">{{ t('ground.syslog.request_id', '请求编号') }} <b>{{ syslogRequestId }}</b></span>
          </div>
          <div class="row-actions">
            <el-button :icon="Refresh" :loading="syslogLoading" type="primary" @click="loadSyslog()">{{ t('ground.syslog.retry', '重新查询') }}</el-button>
            <el-button @click="openBackendLogs">{{ t('ground.syslog.open_backend_logs', '查看 Backend 日志') }}</el-button>
          </div>
            </section>
            <el-alert
              v-else-if="syslogDiagnostics?.truncated"
              :title="t('ground.syslog.truncated', '日志量较大，本次已返回最近的数据。请设置时间范围或增加筛选条件。')"
              type="warning"
              :closable="false"
              show-icon
            />
            <div v-if="syslogDiagnostics" class="coverage-strip">
              <span>{{ t('ground.v2.source', '数据来源') }} <b>{{ groundSourceLabel(syslogDiagnostics.source_kind) }}</b></span>
              <span>{{ t('ground.v2.availability', '可用性') }} <b>{{ groundStatusLabel(syslogDiagnostics.data_availability) }}</b></span>
              <span>{{ t('ground.v2.scanned_files', '扫描文件') }} <b>{{ syslogDiagnostics.files_scanned }}</b></span>
              <span>{{ t('ground.v2.scanned_records', '扫描记录') }} <b>{{ syslogDiagnostics.records_scanned }}</b></span>
              <span>{{ t('ground.v2.matching_records', '匹配记录') }} <b>{{ syslogTotal }}{{ syslogTotalExact ? '' : '+' }}</b></span>
              <span>{{ t('ground.v2.receiver', '接收器') }} <b>{{ health?.udp_running ? t('ground.v2.syslog_listening', '正在监听') : t('ground.v2.syslog_not_listening', '未监听') }}</b></span>
              <span v-if="syslogDiagnostics.no_data_reason">{{ groundStatusLabel(syslogDiagnostics.no_data_reason) }}</span>
            </div>
          </template>
          <template #actions>
            <div class="syslog-bulk-actions">
              <span>{{ t('ground.v2.syslog_selected_count', '已选择 {count} 条（表头复选框可全选当前页）').replace('{count}', String(selectedSyslogRecords.length)) }}</span>
              <el-checkbox v-model="syslogDeleteDerived">{{ t('ground.v2.also_delete_derived', '同时删除派生 WMESH/时间轴事件') }}</el-checkbox>
              <el-button :icon="Delete" :loading="syslogDeleteLoading" :disabled="syslogDeleteBlocked || !selectedSyslogRecords.length" @click="deleteSyslog('SELECTED')">{{ t('ground.v2.delete_selected', '删除选中日志') }}</el-button>
              <el-button :icon="Delete" :loading="syslogDeleteLoading" :disabled="syslogDeleteBlocked || !syslogHasActiveFilters" @click="deleteSyslog('FILTERED')">{{ t('ground.v2.delete_filtered', '删除当前筛选范围') }}</el-button>
              <el-button type="danger" plain :icon="Delete" :loading="syslogDeleteLoading" :disabled="syslogDeleteBlocked" @click="deleteSyslog('RUN_ALL')">{{ t('ground.v2.delete_run_syslog', '删除当前运行全部 Syslog') }}</el-button>
              <span v-if="syslogDeleteBlocked" class="muted">{{ t('ground.v2.delete_prohibited', '活动运行、ERROR 状态、OPEN 文件与最终化阶段禁止删除') }}</span>
            </div>
          </template>
          <template v-if="syslogViewMode === 'table'">
            <section v-for="table in syslogTables" :key="table.key" class="syslog-category-table">
              <header><h3>{{ table.title }}</h3><span>{{ table.page.total }}{{ table.page.totalExact ? '' : '+' }} 条</span></header>
              <NcDataTable
                :data="table.page.items"
                :columns="table.columns"
                :table-id="`ground-syslog:v2:${table.key}`"
                route-key="rail-ground-unattended"
                :row-key="syslogRowKey"
                max-height="300"
                compact
                @selection-change="(rows) => handleTableSelection(table.key, rows)"
                @row-click="showSyslogRecord"
                @sort-change="sortChanged"
              >
                <template #cell-actions="{ row }"><el-button size="small" text type="primary" @click="showSyslogRecord(row)">{{ t('ground.details', '详情') }}</el-button></template>
              </NcDataTable>
              <el-pagination
                v-model:current-page="table.page.page"
                v-model:page-size="table.page.pageSize"
                :total="table.page.total"
                :page-sizes="[50, 100, 200, 500]"
                layout="total, sizes, prev, pager, next"
                @current-change="changeCategoryPage"
                @size-change="changeCategoryPageSize(table.page)"
              />
            </section>
          </template>
          <V2VirtualDataList
            v-else
            :items="syslogRecords"
            row-key="record_id"
            :row-height="72"
            height="100%"
            empty-text="当前筛选没有 Syslog 记录"
            @row-click="(row) => showSyslogRecord(row)"
          >
            <template #default="{ row }">
              <div class="syslog-stream-row">
                <time>{{ row.receive_time || '—' }}</time>
                <el-tag size="small" :type="row.severity === 'error' ? 'danger' : row.severity === 'warning' ? 'warning' : 'info'">{{ groundStatusLabel(row.severity) }}</el-tag>
                <strong>{{ row.mr_name || row.source_ip || '未识别设备' }}</strong>
                <span>{{ groundEventLabel(row.event_type) }}</span>
                <small>{{ row.raw_text || '—' }}</small>
              </div>
            </template>
          </V2VirtualDataList>
          <template v-if="syslogViewMode === 'stream'" #pagination>
            <el-pagination
              v-model:current-page="syslogFilter.page"
              v-model:page-size="syslogFilter.pageSize"
              :total="syslogTotal"
              :page-sizes="[50, 100, 200, 500]"
              layout="total, sizes, prev, pager, next"
              @current-change="loadSyslog"
              @size-change="syslogFilter.page = 1; loadSyslog()"
            />
          </template>
        </NcLogWorkspace>

</section>
</template>

<style scoped src="./groundUnattended.css"></style>
<style scoped>
.native-syslog-raw-preview-text { white-space: pre-wrap; overflow-wrap: anywhere; }
.statistics-note { color: var(--el-text-color-secondary); font-size: 12px; }
.statistics-note { margin: 2px 0 8px; }
.syslog-category-table{display:flex;flex-direction:column;gap:4px;margin-bottom:10px}.syslog-category-table>header{display:flex;align-items:center;justify-content:space-between;padding:4px 2px;color:var(--el-text-color-secondary)}.syslog-category-table h3{margin:0;font-size:13px;color:var(--el-text-color-primary)}
.syslog-common-filters :deep(.v2-query-toolbar__fields){display:grid;grid-template-columns:repeat(6,minmax(0,1fr));align-items:center;gap:8px}.syslog-common-filters :deep(.el-date-editor){grid-column:span 2}.syslog-common-filters :deep(.el-button){min-width:0}.syslog-advanced-filters{padding:8px 0;border-top:1px solid var(--el-border-color-lighter)}.syslog-bulk-actions{display:flex;align-items:center;flex-wrap:wrap;gap:6px}.syslog-bulk-actions :deep(.el-button+.el-button){margin-left:0}.syslog-stream-row{display:grid;grid-template-columns:165px 84px minmax(120px,1fr) minmax(150px,1fr) minmax(0,2fr);align-items:center;gap:10px;width:100%;padding:0 12px;font-size:12px}.syslog-stream-row time,.syslog-stream-row small{color:var(--el-text-color-secondary)}.syslog-stream-row small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.syslog-stream-row strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
@media (max-width: 1350px) { .syslog-common-filters :deep(.v2-query-toolbar__fields){grid-template-columns:repeat(4,minmax(0,1fr))} }
@media (max-width: 800px) { .syslog-common-filters :deep(.v2-query-toolbar__fields){grid-template-columns:repeat(2,minmax(0,1fr))}.syslog-stream-row{grid-template-columns:1fr 72px 1fr}.syslog-stream-row span,.syslog-stream-row small{grid-column:1/-1} }
</style>
<style scoped>
.native-syslog-page { gap: 12px; }
.native-syslog-heading, .native-syslog-card > header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.native-syslog-heading h2, .native-syslog-card h3 { margin: 0 0 4px; }
.native-syslog-heading .subtitle { display: block; color: var(--el-text-color-regular); font-size: 13px; }
.native-syslog-actions, .native-syslog-history-toolbar, .native-syslog-config { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.native-syslog-state { display: flex; align-items: center; gap: 10px; padding: 8px 12px; border-left: 3px solid var(--el-color-info); background: var(--el-fill-color-light); font-size: 13px; }
.native-syslog-state span { color: var(--el-text-color-secondary); }
.native-syslog-state.state-running, .native-syslog-state.state-partial { border-color: var(--el-color-success); }
.native-syslog-state.state-unavailable { border-color: var(--el-color-danger); }
.native-syslog-card { display: flex; flex-direction: column; gap: 10px; padding: 12px; border: 1px solid var(--el-border-color-lighter); background: var(--el-bg-color); }
.native-syslog-config { color: var(--el-text-color-secondary); font-size: 12px; }
.native-syslog-config b { color: var(--el-text-color-primary); }
.native-syslog-table { width: 100%; border-collapse: collapse; }
.native-syslog-table th, .native-syslog-table td { padding: 8px; border-bottom: 1px solid var(--el-border-color-lighter); text-align: left; vertical-align: top; }
.native-syslog-table td:last-child { white-space: pre-wrap; overflow-wrap: anywhere; }
.native-syslog-history .el-select { min-width: 160px; }
@media (max-width: 800px) { .native-syslog-table { display: block; overflow-x: auto; } }
</style>
