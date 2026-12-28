<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowDown, ArrowUp, Refresh, Plus } from '@element-plus/icons-vue'
import HistoryV2TimeNavigator from '../../components/charts/HistoryV2TimeNavigator.vue'
import ArchiveMeshApEvidence from './ArchiveMeshApEvidence.vue'
import GroundArchiveWmeshSwitches from './GroundArchiveWmeshSwitches.vue'
import NativeMrArchiveWorkspace from './NativeMrArchiveWorkspace.vue'
import GroundNativeHistoryPlayback from '../../components/ground-unattended/GroundNativeHistoryPlayback.vue'
import NativeVehicleHistory from './NativeVehicleHistory.vue'
import NativeVehicleHistoryTimeline from './NativeVehicleHistoryTimeline.vue'
import VehicleQualityHistoryReport from './VehicleQualityHistoryReport.vue'
import GroundLossEventContext from './GroundLossEventContext.vue'
import HistoryV2TrackCard from '../../components/charts/HistoryV2Track.vue'
import V2PageHeader from '../../components/workspace/V2PageHeader.vue'
import V2QueryToolbar from '../../components/workspace/V2QueryToolbar.vue'
import V2StatusStrip, { type V2StatusStripItem } from '../../components/workspace/V2StatusStrip.vue'
import {
  HISTORY_V2_METRICS,
  LatestHistoryV2Request,
  createHistoryV2Adapter,
  defaultHistoryV2Query,
  downsampleHistoryV2Points,
  historyV2ResolutionForViewport,
  mergeHistoryV2LiveEvents,
  mergeHistoryV2LivePoints,
} from '../../adapters/historyV2'
import {
  createHistoryV2EventTrack,
  createHistoryV2Track,
  findNearestHistoryV2Point,
  formatHistoryV2PointValue,
  selectHistoryV2TrackPoints,
} from '../../components/charts/historyV2Chart'
import type {
  HistoryV2Domain,
  HistoryV2Event,
  HistoryV2MetricDefinition,
  HistoryV2Query,
  HistoryV2Result,
  HistoryV2Resolution,
  HistoryV2SourceMode,
  HistoryV2SourceSelection,
  HistoryV2Track,
  HistoryV2Viewport,
} from '../../types/historyV2'
import { activeSiteContext, siteContextMode, siteContextState } from '../../stores/siteContext'
import { getRuntimeConfig, getPlatformRuntimeStatus, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { getHealth } from '../../api/client'
import { getWorkspaceWindowTitleContext } from '../../workspace/runtime'
import { listRecentOnlineMrSessions } from '../../api/onlineMr'
import type { OnlineMrSessionSummary } from '../../types/onlineMr'
import { listGroundPingTargets, listGroundQuickPing, listGroundRuns, startGroundHistoryExport } from '../../api/groundUnattended'
import { submitExportAfterDestinationSelected } from '../../composables/useUserSelectedExport'
import { listMeshAnalysisSessions } from '../../api/meshAnalysis'
import type { GroundPingTarget, GroundQuickPingRun, GroundRun } from '../../types/groundUnattended'
import type { MeshAnalysisSession } from '../../types/meshAnalysis'
import { meshTimestampMillis } from '../../components/mesh-analysis/meshChartViewport'
import { parseUtcDateTime } from '../../utils/dateTime'
import { SingleFlightPoller } from './singleFlightPoller'

type TabKey = HistoryV2Domain
type RangeKey = '5m' | '15m' | '1h' | '6h' | '12h' | '24h' | '7d' | '30d' | 'custom'

const tabs: Array<{ key: TabKey; label: string; description: string }> = [
  { key: 'ground', label: '地面无人值守 V2', description: 'Heartbeat、Quick Ping、MR、Syslog 与 MESH 共用时间导航；事实来源保持分离。' },
  { key: 'mesh', label: 'MR 原始 MESH V2', description: 'RSSI、CPU、Memory、Tx/RxBusy、Rate、Noise、TxDesFreeCnt 与原始证据分轨联动。' },
  { key: 'online-mr', label: '车载 MR 实时采集 V2', description: '读取当前车载 MR 会话指标和事件，并保留会话工程归属。' },
  { key: 'mr-archive', label: '车载 MR 归档回放 V2', description: '按真实会话读取指标与事件，保留采集时的工程关联。' },
  { key: 'syslog', label: 'Syslog', description: '按接收时间定位原始日志和设备。' },
]

const quickRanges: Array<{ key: Exclude<RangeKey, 'custom'>; label: string }> = [
  { key: '5m', label: '5 分钟' }, { key: '15m', label: '15 分钟' }, { key: '1h', label: '1 小时' },
  { key: '6h', label: '6 小时' }, { key: '12h', label: '12 小时' }, { key: '24h', label: '24 小时' },
  { key: '7d', label: '7 天' }, { key: '30d', label: '30 天' },
]

// Existing workspace's first native historical feature uses the original WMESH
// evidence component. During a runtime rebind never fall back to legacy APIs.
const nativeRuntime = ref(getRuntimeConfig().integerPersistentReadOnly)
const nativeRuntimeReady = ref(getPlatformRuntimeStatus().state === 'ready')
const nativeProduct = computed(() => siteContextMode.value === 'v2-product' || Boolean(nativeRuntime.value))
const nativeScope = computed(() => {
  const scope = nativeRuntime.value; const site = activeSiteContext.value
  return nativeRuntimeReady.value && scope && siteContextState.value === 'ready'
    && site?.siteId === scope.siteId && site.revision === scope.launchId ? scope : undefined
})
const initialEnd = new Date()
const nativeWindow = ref<[Date, Date] | null>([new Date(initialEnd.getTime() - 86_400_000), initialEnd])
function setNativeRange(value: Exclude<RangeKey, 'custom'>) {
  const end = new Date()
  nativeWindow.value = [new Date(end.getTime() - rangeToMilliseconds(value)), end]
}
function setNativeWindow(value: [Date, Date] | null) { nativeWindow.value = value }
function nativeTime(index: 0 | 1): string {
  const date = nativeWindow.value?.[index]
  return date instanceof Date && Number.isFinite(date.getTime()) ? date.toISOString() : ''
}
async function loadNativeImportedQuickPing(): Promise<void> {
  const scope = nativeScope.value
  const startTime = nativeTime(0)
  const endTime = nativeTime(1)
  nativeImportedQuickPingRequest?.abort()
  nativeImportedQuickPing.value = null
  nativeImportedQuickPingError.value = ''
  if (!scope || !startTime || !endTime) {
    nativeImportedQuickPingError.value = '等待当前 V2 局点只读绑定和有效时间范围'
    return
  }

  const controller = new AbortController()
  nativeImportedQuickPingRequest = controller
  nativeImportedQuickPingLoading.value = true
  const query: HistoryV2Query = {
    ...defaultHistoryV2Query('ground'),
    site_id: scope.siteId,
    source_revision: scope.launchId,
    query_scope: 'ground:imported-v1',
    metric: ['quick_ping_rtt', 'quick_ping_loss'],
    start_time: startTime,
    end_time: endTime,
    resolution: 'raw',
    limit: 1_000,
  }
  try {
    const imported = await createHistoryV2Adapter('ground', 'imported-v1').query(query, controller.signal)
    if (controller.signal.aborted || nativeScope.value !== scope) return
    nativeImportedQuickPing.value = imported
  } catch (cause) {
    if (!controller.signal.aborted) nativeImportedQuickPingError.value = cause instanceof Error ? cause.message : String(cause)
  } finally {
    if (nativeImportedQuickPingRequest === controller) {
      nativeImportedQuickPingRequest = null
      nativeImportedQuickPingLoading.value = false
    }
  }
}
let removeNativeStatusListener: (() => void) | undefined
// Native navigation stays independent of legacy session IDs and queries.
const nativeHistoryTab = ref<'ground' | 'mr-archive' | 'syslog' | 'vehicle-quality' | 'vehicle-history'>('ground')
const nativeGroundSource = ref<'native' | 'native-probes' | 'imported-v1'>('native')
const nativeImportedQuickPing = ref<HistoryV2Result | null>(null)
const nativeImportedQuickPingLoading = ref(false)
const nativeImportedQuickPingError = ref('')
let nativeImportedQuickPingRequest: AbortController | null = null
const activeTab = ref<TabKey>('ground')
const overlaySyslog = ref(false)
const result = ref<HistoryV2Result | null>(null)
const pageIndex = ref(0)
const pageCursors = ref<(string | undefined)[]>([undefined])
const tracks = ref<HistoryV2Track[]>([])
const selectedTime = ref<string | null>(null)
const selectedEvent = ref<HistoryV2Event | null>(null)
const viewport = ref<HistoryV2Viewport | null>(null)
const loading = ref(false)
const error = ref('')
const dataRootScope = ref('')
const resolution = ref<HistoryV2Resolution>('1m')
const range = ref<RangeKey>('24h')
const customRange = ref<[string, string] | null>(null)
const mrId = ref('MR-01')
const mrSessions = ref<OnlineMrSessionSummary[]>([])
const selectedMrSessionId = ref('')
const quickRuns = ref<GroundQuickPingRun[]>([])
const fleetRuns = ref<GroundRun[]>([])
const fleetTargets = ref<GroundPingTarget[]>([])
const fleetTargetIdentity = ref('')
const fleetTargetKey = (target: GroundPingTarget): string => JSON.stringify([target.mr_id, target.target_ip, target.query_identity])
const fleetTarget = computed(() => fleetTargets.value.find((target) => fleetTargetKey(target) === fleetTargetIdentity.value))
const meshSessions = ref<MeshAnalysisSession[]>([])
const meshSessionPageSize = 100
const meshSessionPage = ref(1)
const meshSessionTotal = ref(0)
const meshSessionsLoadingMore = ref(false)
const businessSessionId = ref('')
const targetIp = ref('')
const archiveTargetIp = ref('')
const archiveTargetDraft = ref('')
const archiveEvidenceSelected = ref(false)
const peerApMac = ref('')
const meshRadio = ref<number | undefined>()
const quickTargets = computed(() => quickRuns.value.find((run) => run.run_id === businessSessionId.value)?.targets || [])
const metricSearch = ref('')
const trackPanelOpen = ref(false)
const metricCategory = ref('all')
const eventPanelOpen = ref(false)
const eventSearch = ref('')
const eventSeverity = ref<'all' | HistoryV2Event['severity']>('all')
const eventPage = ref(1)
const trackDragSource = ref<HistoryV2Track | null>(null)
const timeRangeOpen = ref(false)
const mode = ref<'history' | 'live'>('history')
const sourceMode = ref<HistoryV2SourceSelection>('business')
const canSelectArchiveEvidence = computed(() => activeTab.value === 'ground' && sourceMode.value === 'archive' &&
  !archiveTargetIp.value && siteContextState.value === 'ready' && !!activeSiteContext.value?.siteId)
const paused = ref(false)
const replayPlaying = ref(false)
const replaySpeed = ref<0.5 | 1 | 2 | 5>(1)
let replayTimer: ReturnType<typeof setInterval> | null = null
const livePoller = new SingleFlightPoller((signal) => pollLiveMetrics(signal))
let pageDisposed = false
let mrSessionRequest: AbortController | null = null
let fleetTargetsRequest: AbortController | null = null
const queryRequest = new LatestHistoryV2Request()
const unavailableArchiveMetrics = new Set(['quick_ping_rtt', 'quick_ping_loss'])
const onlineMrAvailableMetrics = new Set(['rssi', 'ping_rtt', 'ping_loss', 'tx_busy', 'throughput'])

const tab = computed(() => tabs.find((item) => item.key === activeTab.value) || tabs[0])
const metricDefinitions = computed(() => HISTORY_V2_METRICS[activeTab.value])
const metricCategories = computed(() => ['all', ...new Set(metricDefinitions.value.map((metric) => metric.category))])
const metricGroups = computed<Record<string, HistoryV2MetricDefinition[]>>(() => {
  const groups: Record<string, HistoryV2MetricDefinition[]> = {}
  for (const metric of metricDefinitions.value) {
    if (metricCategory.value !== 'all' && metric.category !== metricCategory.value) continue
    if (metricSearch.value && !`${metric.label} ${metric.key} ${metric.category}`.toLowerCase().includes(metricSearch.value.toLowerCase())) continue
    groups[metric.category] = [...(groups[metric.category] || []), metric]
  }
  return groups
})
const metricKeys = computed(() => new Set(tracks.value.filter((track) => track.kind !== 'event').map((track) => track.metric)))
const availableMetricKeys = computed(() => new Set(result.value?.points.map((point) => point.metric) || []))
const visibleTrackCount = computed(() => tracks.value.filter((track) => track.visible).length)
const chartPointCount = computed(() => result.value?.points.length || 0)
const gapCount = computed(() => result.value?.points.filter((point) => point.data_quality === 'gap').length || 0)
const unknownStateCount = computed(() => result.value?.points.filter((point) => point.state === 'UNKNOWN').length || 0)
const queryLabel = computed(() => result.value ? `${formatTime(result.value.query.start_time)} — ${formatTime(result.value.query.end_time)}` : '—')
const activeRangeLabel = computed(() => {
  if (range.value === 'custom') return '自定义'
  return quickRanges.find((item) => item.key === range.value)?.label || '24 小时'
})
const resultSourceMode = computed<HistoryV2SourceMode>(() => result.value?.source_mode || ((activeTab.value === 'ground' || activeTab.value === 'mesh') && sourceMode.value === 'synthetic' ? 'synthetic-isolated' : 'archive-read-only'))
const filteredEvents = computed(() => {
  const search = eventSearch.value.trim().toLowerCase()
  return (result.value?.events || []).filter((event) => {
    if (eventSeverity.value !== 'all' && event.severity !== eventSeverity.value) return false
    return !search || `${event.label} ${event.event_type} ${event.source_id} ${event.raw_ref || ''}`.toLowerCase().includes(search)
  })
})
const visibleEvents = computed(() => filteredEvents.value.slice((eventPage.value - 1) * 200, eventPage.value * 200))
watch([eventSearch, eventSeverity], () => { eventPage.value = 1 })
const cursorReadings = computed(() => {
  if (!result.value || !selectedTime.value) return []
  const target = Date.parse(selectedTime.value)
  return tracks.value.filter((track) => track.visible && track.kind !== 'event').map((track) => {
    const points = selectHistoryV2TrackPoints(result.value!, track)
    return { track, point: findNearestHistoryV2Point(points, target) }
  })
})
const qualityItems = computed<V2StatusStripItem[]>(() => result.value ? [
  { label: '窗口', value: activeRangeLabel.value },
  { label: '分辨率', value: result.value.query.resolution },
  { label: '样本', value: chartPointCount.value.toLocaleString() },
  { label: '缺口', value: gapCount.value, tone: gapCount.value ? 'warning' : 'success', title: '缺失值保持为空，不填充为 0' },
  ...(unknownStateCount.value ? [{ label: '未知状态', value: unknownStateCount.value }] : []),
  { label: '缓存', value: result.value.cache === 'hit' ? 'Hit' : 'Miss', tone: result.value.cache === 'hit' ? 'success' : 'default' },
  { label: '插值', value: '无' },
] : [])

onMounted(() => {
  removeNativeStatusListener = onPlatformRuntimeStatusChanged(status => {
    nativeRuntimeReady.value = status.state === 'ready'
    nativeRuntime.value = getRuntimeConfig().integerPersistentReadOnly
  })
  if (nativeProduct.value) return
  void loadSessions()
  void initializeQueryContext()
})
onBeforeUnmount(() => removeNativeStatusListener?.())
watch([nativeGroundSource, nativeWindow, nativeScope], ([source]) => {
  if (source === 'imported-v1') void loadNativeImportedQuickPing()
  else {
    nativeImportedQuickPingRequest?.abort()
    nativeImportedQuickPingLoading.value = false
  }
}, { deep: true })
onBeforeUnmount(() => {
  pageDisposed = true
  nativeImportedQuickPingRequest?.abort()
  queryRequest.cancel()
  mrSessionRequest?.abort()
  fleetTargetsRequest?.abort()
  stopLivePolling()
  stopReplay()
})
watch(activeTab, () => {
  if (nativeProduct.value) return
  result.value = null
  businessSessionId.value = ''
  targetIp.value = ''
  archiveTargetDraft.value = archiveTargetIp.value = ''
  peerApMac.value = ''
  meshRadio.value = undefined
  tracks.value = []
  selectedTime.value = null
  selectedEvent.value = null
  viewport.value = null
  trackPanelOpen.value = false
  metricCategory.value = 'all'
  eventPanelOpen.value = false
  eventSearch.value = ''
  timeRangeOpen.value = false
  stopReplay()
  if (activeTab.value !== 'online-mr' && mode.value === 'live') mode.value = 'history'
  if (activeTab.value !== 'ground' && sourceMode.value === 'fleet') sourceMode.value = 'business'
  void loadSessions()
  void load()
})
watch(mode, () => {
  if (nativeProduct.value) return
  timeRangeOpen.value = false
  stopLivePolling()
  queryRequest.cancel()
  loading.value = false
  if (mode.value === 'live' && activeTab.value === 'online-mr') {
    paused.value = false
    selectedMrSessionId.value = ''
    livePoller.start()
  }
  if (activeTab.value === 'online-mr') void load()
})
watch(paused, (isPaused) => {
  if (nativeProduct.value) return
  if (mode.value !== 'live' || activeTab.value !== 'online-mr') return
  if (isPaused) {
    livePoller.pause()
    queryRequest.cancel()
    loading.value = false
  } else {
    livePoller.resume()
  }
})
watch(sourceMode, () => {
  if (nativeProduct.value) return
  archiveTargetDraft.value = archiveTargetIp.value = ''
  stopReplay()
  if (activeTab.value === 'ground' || activeTab.value === 'mesh') {
    businessSessionId.value = ''
    result.value = null
    tracks.value = []
    selectedTime.value = null
    selectedEvent.value = null
    viewport.value = null
    void loadSessions()
    void load()
  }
})
watch([() => activeSiteContext.value?.siteId, () => activeSiteContext.value?.revision, siteContextState], ([siteId, revision, state], [previousSiteId, previousRevision, previousState]) => {
  if (nativeProduct.value) return
  if (siteId === previousSiteId && revision === previousRevision && state === previousState) return
  archiveEvidenceSelected.value = false
  stopLivePolling()
  queryRequest.cancel()
  mrSessionRequest?.abort()
  fleetTargetsRequest?.abort()
  if (state === 'switching') {
    result.value = null
    selectedTime.value = null
    selectedEvent.value = null
    loading.value = false
    stopReplay()
    return
  }
  selectedMrSessionId.value = ''
  businessSessionId.value = ''
  targetIp.value = ''
  archiveTargetDraft.value = archiveTargetIp.value = ''
  peerApMac.value = ''
  meshRadio.value = undefined
  void loadSessions()
  result.value = null
  tracks.value = []
  selectedTime.value = null
  selectedEvent.value = null
  viewport.value = null
  if (!siteId && sourceMode.value === 'archive' && (activeTab.value === 'ground' || activeTab.value === 'mesh')) {
    loading.value = false
    error.value = '未选择局点，无法读取归档数据'
    return
  }
  void load()
  if (mode.value === 'live' && activeTab.value === 'online-mr') livePoller.start()
})

watch(selectedMrSessionId, () => {
  if (nativeProduct.value) return
  if (selectedMrSessionId.value && mode.value === 'live') mode.value = 'history'
  if (activeTab.value === 'online-mr' || activeTab.value === 'mr-archive') reloadObject()
})

watch([businessSessionId, sourceMode], () => {
  if (nativeProduct.value) return
  fleetTargetsRequest?.abort()
  fleetTargets.value = []
  fleetTargetIdentity.value = ''
  targetIp.value = quickTargets.value.length === 1 ? quickTargets.value[0]!.target_ip : ''
  peerApMac.value = ''
  meshRadio.value = undefined
  const run = quickRuns.value.find((row) => row.run_id === businessSessionId.value)
  const fleetRun = fleetRuns.value.find((row) => row.run_id === businessSessionId.value && row.site_id === activeSiteContext.value?.siteId)
  const session = meshSessions.value.find((row) => row.session_id === businessSessionId.value)
  const start = run ? parseUtcDateTime(run.started_at)?.getTime() : fleetRun ? parseUtcDateTime(fleetRun.actual_started_at)?.getTime() : meshTimestampMillis(session?.first_sample_time)
  const end = run || fleetRun ? parseUtcDateTime(run?.ended_at || fleetRun?.actual_ended_at)?.getTime() ?? Date.now() : meshTimestampMillis(session?.last_sample_time)
  if (start != null && end != null && end >= start) {
    customRange.value = [new Date(start).toISOString(), new Date(Math.max(start + 1, end)).toISOString()]
    range.value = 'custom'
  }
  if (sourceMode.value === 'fleet' && fleetRun) void loadFleetTargets(fleetRun.run_id)
  // Archive loading belongs to the source watcher, not the business session.
  if (sourceMode.value === 'archive' && (activeTab.value === 'ground' || activeTab.value === 'mesh')) return
  reloadObject()
})
watch([targetIp, fleetTargetIdentity], reloadObject)

async function loadFleetTargets(runId: string): Promise<void> {
  const controller = new AbortController()
  fleetTargetsRequest = controller
  try {
    const targets = await listGroundPingTargets(runId, { signal: controller.signal })
    if (!controller.signal.aborted) fleetTargets.value = targets.items.filter((target) => target.run_id === runId)
  } catch (cause) {
    if (!controller.signal.aborted) error.value = cause instanceof Error ? cause.message : String(cause)
  } finally {
    if (fleetTargetsRequest === controller) fleetTargetsRequest = null
  }
}

function selectArchiveTarget(value: string): void {
  const address = value.trim()
  archiveTargetDraft.value = address
  if (address === archiveTargetIp.value) return
  archiveTargetIp.value = address
  tracks.value = []
  reloadObject()
}

function reloadObject(): void {
  if (nativeProduct.value) return
  queryRequest.cancel()
  stopReplay()
  result.value = null
  selectedTime.value = null
  selectedEvent.value = null
  viewport.value = null
  void load()
}

async function initializeQueryContext(): Promise<void> {
  if (nativeProduct.value) return
  const appContext = getWorkspaceWindowTitleContext()
  if (appContext.dataRoot) {
    dataRootScope.value = appContext.dataRoot
    await load()
    return
  }
  try {
    const health = await getHealth()
    dataRootScope.value = health.data_root || 'unresolved-data-root'
  } catch {
    dataRootScope.value = 'unresolved-data-root'
  }
  if (pageDisposed) return
  await load()
}

async function loadSessions(): Promise<void> {
  if (nativeProduct.value) return
  mrSessionRequest?.abort()
  mrSessions.value = []
  quickRuns.value = []
  fleetRuns.value = []
  meshSessions.value = []
  meshSessionPage.value = 1
  meshSessionTotal.value = 0
  const siteId = activeSiteContext.value?.siteId
  if (!siteId) return
  const controller = new AbortController()
  mrSessionRequest = controller
  try {
    const { signal } = controller
    if (activeTab.value === 'ground' && sourceMode.value === 'fleet') {
      const runs = await listGroundRuns({ signal })
      if (!signal.aborted) fleetRuns.value = runs.items.filter((run) => run.site_id === siteId)
    } else if (activeTab.value === 'ground' && sourceMode.value === 'business') {
      const runs = await listGroundQuickPing(100, { signal })
      if (!signal.aborted) quickRuns.value = runs.items.filter((run) => run.site_id === siteId)
    } else if (activeTab.value === 'mesh' && sourceMode.value === 'business') {
      const sessions = await listMeshAnalysisSessions({ site_id: siteId, page: 1, page_size: meshSessionPageSize }, signal)
      if (!signal.aborted) {
        meshSessions.value = sessions.items.filter((session) => session.site_id === siteId)
        meshSessionTotal.value = sessions.total
      }
    } else if (activeTab.value === 'online-mr' || activeTab.value === 'mr-archive') {
      const sessions = await listRecentOnlineMrSessions(100, signal)
      if (!signal.aborted) mrSessions.value = sessions.filter((session) => session.site_id === siteId)
    }
  } catch (cause) {
    if (!controller.signal.aborted) {
      mrSessions.value = []
      error.value = cause instanceof Error ? cause.message : String(cause)
    }
  } finally {
    if (mrSessionRequest === controller) mrSessionRequest = null
  }
}

async function loadMoreMeshSessions(): Promise<void> {
  const siteId = activeSiteContext.value?.siteId
  if (
    !siteId
    || activeTab.value !== 'mesh'
    || sourceMode.value !== 'business'
    || meshSessionsLoadingMore.value
    || mrSessionRequest
    || meshSessionPage.value * meshSessionPageSize >= meshSessionTotal.value
  ) return

  const page = meshSessionPage.value + 1
  const controller = new AbortController()
  mrSessionRequest = controller
  meshSessionsLoadingMore.value = true
  try {
    const result = await listMeshAnalysisSessions(
      { site_id: siteId, page, page_size: meshSessionPageSize },
      controller.signal,
    )
    if (controller.signal.aborted || activeSiteContext.value?.siteId !== siteId) return
    const knownIds = new Set(meshSessions.value.map((session) => session.session_id))
    meshSessions.value.push(
      ...result.items.filter((session) => session.site_id === siteId && !knownIds.has(session.session_id)),
    )
    meshSessionPage.value = page
    meshSessionTotal.value = result.total
  } catch (cause) {
    if (!controller.signal.aborted) error.value = cause instanceof Error ? cause.message : String(cause)
  } finally {
    if (mrSessionRequest === controller) mrSessionRequest = null
    meshSessionsLoadingMore.value = false
  }
}

function navigatePage(direction: -1 | 1): void {
  if (loading.value || !result.value?.page_info) return
  const index = pageIndex.value + direction
  if (index < 0) return
  const cursor = direction === 1 ? result.value.next_cursor : pageCursors.value[index]
  if (direction === 1 && !cursor) return
  void load(true, false, { index, cursor: cursor || undefined })
}

function readArchiveEvidence(): void {
  if (canSelectArchiveEvidence.value && !loading.value) void load(true, false, undefined, true)
}

async function load(preserveViewport = false, more = false, page?: { index: number; cursor?: string }, readEvidence = false): Promise<void> {
  if (nativeProduct.value) return
  if (siteContextState.value === 'switching') return
  if (readEvidence && !canSelectArchiveEvidence.value) return
  archiveEvidenceSelected.value = readEvidence
  const previousViewport = viewport.value
  const currentPage = page ? result.value : null
  const previous = more ? result.value : null
  if (!more) eventPage.value = 1
  const currentRequest = queryRequest.begin()
  loading.value = true
  error.value = ''
  const query = readEvidence ? { ...buildQuery(), archive_clock_evidence: true }
    : currentPage ? { ...currentPage.query, cursor: page?.cursor }
    : previous ? { ...previous.query, cursor: previous.next_cursor || undefined } : buildQuery()
  try {
    const next = await createHistoryV2Adapter(activeTab.value, sourceMode.value).query(query, currentRequest.signal)
    if (!currentRequest.isCurrent()) return
    const device = next.business_context?.device_id
    if (!more && overlaySyslog.value && (activeTab.value === 'ground' || activeTab.value === 'mesh') && typeof device === 'string' && device) {
      try {
        const logs = await createHistoryV2Adapter('syslog').query({ ...query, cursor: undefined, mr_id: device }, currentRequest.signal)
        next.events = mergeHistoryV2LiveEvents(next.events, logs.events.filter((event) => event.details?.device_id === device))
        next.source_status = [
          next.source_status,
          logs.source_status && `Syslog：${logs.source_status}`,
          logs.truncated && '叠加当前窗口首 200 条 Syslog，完整记录见 Syslog 页',
        ].filter(Boolean).join(' · ')
      } catch (cause) {
        if (!currentRequest.isCurrent()) return
        const message = cause instanceof Error ? cause.message : String(cause)
        next.source_status = [next.source_status, 'Syslog 读取失败', message].filter(Boolean).join(' · ')
      }
    }
    if (!currentRequest.isCurrent()) return
    if (previous) {
      next.points = mergeHistoryV2LivePoints(previous.points, next.points)
      next.events = mergeHistoryV2LiveEvents(previous.events, next.events)
    }
    if (page) {
      pageIndex.value = page.index
      pageCursors.value[page.index] = page.cursor
      if (next.page_info && next.page_info.total == null) {
        next.page_info.total = currentPage?.page_info?.total
      }
      selectedEvent.value = null
    } else if (!more) {
      pageIndex.value = 0
      pageCursors.value = [undefined]
    }
    result.value = next
    if (!tracks.value.some((track) => track.kind !== 'event')) tracks.value = createInitialTracks(next)
    else syncTracksWithResult(next)
    viewport.value = preserveViewport && previousViewport
      ? previousViewport
      : { start_time: next.query.start_time, end_time: next.query.end_time }
  } catch (cause) {
    if (currentRequest.isCurrent() && (cause as Error).name !== 'AbortError') error.value = cause instanceof Error ? cause.message : String(cause)
  } finally {
    if (currentRequest.isCurrent()) loading.value = false
  }
}

function cancelLoad(): void {
  queryRequest.cancel()
  loading.value = false
  error.value = '查询已取消'
}

function stopLivePolling(): void {
  livePoller.stop()
  queryRequest.cancel()
}

async function pollLiveMetrics(signal: AbortSignal): Promise<void> {
  if (nativeProduct.value) return
  const previous = result.value
  if (mode.value !== 'live' || activeTab.value !== 'online-mr' || paused.value || loading.value || !previous || signal.aborted) return
  const latestTimestamp = previous.points.reduce((latest, point) => Math.max(latest, Date.parse(point.timestamp)), 0)
  const now = Date.now()
  const start = latestTimestamp > 0 ? Math.max(Date.parse(previous.query.start_time), latestTimestamp - 15_000) : now - 60_000
  const query: HistoryV2Query = {
    ...previous.query,
    session_id: undefined,
    start_time: new Date(start).toISOString(),
    end_time: new Date(now).toISOString(),
    resolution: 'raw',
    metric: tracks.value.filter((track) => track.kind !== 'event').map((track) => track.metric),
    limit: 2_000,
  }
  const currentRequest = queryRequest.begin()
  loading.value = true
  error.value = ''
  try {
    const next = await createHistoryV2Adapter('online-mr').query(query, signal)
    if (signal.aborted || !currentRequest.isCurrent()) return
    if (!next.business_context?.session_id) {
      error.value = '当前没有活动车载 MR 会话，保留最近一次会话数据并继续检查'
      return
    }
    const sameSession = previous.business_context?.session_id === next.business_context?.session_id
    const combinedPoints = sameSession ? mergeHistoryV2LivePoints(previous.points, next.points) : next.points
    const points = combinedPoints.length > query.limit ? downsampleHistoryV2Points(combinedPoints, query.limit) : combinedPoints
    const supersededEventIds = new Set(next.unplaced_switch_events?.map(event => event.event_id))
    const combinedEvents = sameSession
      ? mergeHistoryV2LiveEvents(previous.events.filter(event => !supersededEventIds.has(event.event_id)), next.events)
      : next.events
    result.value = {
      ...next,
      query: { ...previous.query, end_time: next.query.end_time, session_id: next.query.session_id },
      points, events: combinedEvents.slice(-1_000),
      full_start_time: sameSession ? previous.full_start_time : next.full_start_time,
      truncated: next.truncated || points.length < combinedPoints.length || combinedEvents.length > 1_000,
    }
    if (!tracks.value.length) tracks.value = createInitialTracks(result.value)
    else syncTracksWithResult(result.value)
    const end = Date.parse(result.value.full_end_time)
    const oldStart = Date.parse(viewport.value?.start_time || previous.query.start_time)
    const oldEnd = Date.parse(viewport.value?.end_time || previous.query.end_time)
    const span = Math.max(60_000, oldEnd - oldStart)
    if (Number.isFinite(end)) viewport.value = { start_time: new Date(end - span).toISOString(), end_time: result.value.full_end_time }
    selectedTime.value = result.value.full_end_time
  } catch (cause) {
    if (!signal.aborted && currentRequest.isCurrent() && (cause as Error).name !== 'AbortError') error.value = cause instanceof Error ? cause.message : String(cause)
  } finally {
    if (currentRequest.isCurrent()) loading.value = false
  }
}

function createInitialTracks(value: HistoryV2Result): HistoryV2Track[] {
  const pointMetrics = new Set(value.points.map((point) => point.metric))
  return [
    ...metricDefinitions.value.filter((metric) => pointMetrics.has(metric.key)).map((metric) => createHistoryV2Track(metric)),
    createHistoryV2EventTrack(value.domain),
  ]
}

function syncTracksWithResult(value: HistoryV2Result): void {
  const available = new Set(value.points.map((point) => point.metric))
  tracks.value = tracks.value.filter((track) => track.kind === 'event' || available.has(track.metric))
  if (!tracks.value.some((track) => track.kind === 'event')) tracks.value.push(createHistoryV2EventTrack(value.domain))
}

function buildQuery(): HistoryV2Query {
  const base = defaultHistoryV2Query(activeTab.value)
  const end = new Date()
  const duration: Record<Exclude<RangeKey, 'custom'>, number> = {
    '5m': 5 * 60_000, '15m': 15 * 60_000, '1h': 60 * 60_000, '6h': 6 * 60 * 60_000,
    '12h': 12 * 60 * 60_000, '24h': 24 * 60 * 60_000, '7d': 7 * 24 * 60 * 60_000, '30d': 30 * 24 * 60 * 60_000,
  }
  let start = new Date(end.getTime() - duration[range.value === 'custom' ? '24h' : range.value])
  let queryEnd = end
  if (range.value === 'custom' && customRange.value) {
    const customStart = new Date(customRange.value[0])
    const customEnd = new Date(customRange.value[1])
    if (Number.isFinite(customStart.getTime()) && Number.isFinite(customEnd.getTime()) && customEnd > customStart) {
      start = customStart
      queryEnd = customEnd
    }
  }
  const metric = tracks.value.filter((track) => track.kind !== 'event').map((track) => track.metric)
  const business = sourceMode.value === 'business' && (activeTab.value === 'ground' || activeTab.value === 'mesh')
  const importedV1 = sourceMode.value === 'imported-v1' && activeTab.value === 'ground'
  const fleet = sourceMode.value === 'fleet' && activeTab.value === 'ground'
  const siteId = activeSiteContext.value?.siteId
  const archiveAddress = sourceMode.value === 'archive' && activeTab.value === 'ground' ? archiveTargetIp.value : ''
  const defaults = fleet || archiveAddress ? ['ping_rtt', 'ping_loss'] : (business || importedV1) && activeTab.value === 'ground' ? ['quick_ping_rtt', 'quick_ping_loss'] : base.metric
  return {
    ...base,
    source_id: sourceMode.value === 'archive' && (activeTab.value === 'ground' || activeTab.value === 'mesh')
      ? `${activeSiteContext.value?.siteId || base.site_id}.${activeTab.value}.archive`
      : base.source_id,
    site_id: archiveAddress ? siteId : siteId || base.site_id,
    data_root_scope: dataRootScope.value || 'unresolved-data-root',
    source_revision: activeSiteContext.value?.revision || 'unversioned-source',
    query_scope: [activeTab.value, sourceMode.value, businessSessionId.value || selectedMrSessionId.value || mrId.value, archiveAddress || targetIp.value, peerApMac.value, meshRadio.value ?? 'all'].join(':'),
    mr_id: fleet ? fleetTarget.value?.mr_id : mrId.value === 'MR-01' && resultSourceMode.value === 'archive-read-only' ? '' : mrId.value,
    session_id: (business || fleet ? businessSessionId.value : selectedMrSessionId.value) || undefined,
    target_ip: fleet ? fleetTarget.value?.target_ip : business && activeTab.value === 'ground' ? targetIp.value : archiveAddress || undefined,
    query_identity: fleet ? fleetTarget.value?.query_identity : undefined,
    peer_ap_mac: business && activeTab.value === 'mesh' ? peerApMac.value.trim() : undefined,
    radio: business && activeTab.value === 'mesh' ? meshRadio.value : undefined,
    resolution: business || fleet || importedV1 || activeTab.value === 'syslog' ? 'raw' : resolution.value,
    metric: metric.length ? metric : defaults,
    start_time: start.toISOString(),
    end_time: queryEnd.toISOString(),
    limit: range.value === '30d' ? 10_000 : 6_000,
  }
}

async function exportGroundFacts(format: 'csv' | 'json'): Promise<void> {
  if (activeTab.value !== 'ground' || (sourceMode.value !== 'business' && sourceMode.value !== 'fleet')) return
  const siteId = activeSiteContext.value?.siteId
  const runId = businessSessionId.value
  const selectedTargetIp = sourceMode.value === 'fleet' ? fleetTarget.value?.target_ip : targetIp.value
  if (!siteId || !runId || !selectedTargetIp) return

  const query = buildQuery()
  const filters: Record<string, string> = {
    run_id: runId,
    data_type: sourceMode.value === 'fleet' ? 'heartbeat' : 'quick_ping',
    start_at: query.start_time,
    end_at: query.end_time,
    sort_order: 'asc',
  }
  await submitExportAfterDestinationSelected({
    action: format === 'json' ? 'rail.history_v2_facts_json' : 'rail.history_v2_facts',
    suggestedName: `${runId}_history_facts.${format}`,
    context: { siteId, runId, targetIp: selectedTargetIp, dataType: filters.data_type },
    submit: () => startGroundHistoryExport(filters, siteId, format, { targetIp: selectedTargetIp }),
  })
}

function setQuickRange(value: Exclude<RangeKey, 'custom'>): void {
  range.value = value
  timeRangeOpen.value = false
  void load()
}

function setCustomRange(value: [string, string] | null): void {
  customRange.value = value
  if (value?.length === 2) {
    range.value = 'custom'
    timeRangeOpen.value = false
    void load()
  }
}

function handleViewportChange(value: HistoryV2Viewport): void {
  viewport.value = value
  if (activeTab.value === 'syslog' || mode.value === 'live' || sourceMode.value === 'fleet' || (sourceMode.value === 'business' && (activeTab.value === 'ground' || activeTab.value === 'mesh'))) return
  const nextResolution = historyV2ResolutionForViewport(value.start_time, value.end_time)
  if (nextResolution !== resolution.value) {
    resolution.value = nextResolution
    void load(true)
  }
}

function jumpToLatest(): void {
  if (!result.value) return
  const end = Date.parse(result.value.full_end_time)
  const fullStart = Date.parse(result.value.full_start_time)
  const duration = range.value === 'custom' || range.value === '24h' ? 24 * 60 * 60_000 : rangeToMilliseconds(range.value)
  selectedTime.value = result.value.full_end_time
  viewport.value = { start_time: new Date(Math.max(fullStart, end - duration)).toISOString(), end_time: result.value.full_end_time }
}

function stopReplay(): void {
  replayPlaying.value = false
  if (replayTimer) {
    clearInterval(replayTimer)
    replayTimer = null
  }
}

function toggleReplay(): void {
  if (result.value?.source_mode !== 'archive-read-only') return
  if (replayPlaying.value) {
    stopReplay()
    return
  }
  const start = Date.parse(viewport.value?.start_time || result.value.query.start_time)
  const end = Date.parse(viewport.value?.end_time || result.value.query.end_time)
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return
  const current = Date.parse(selectedTime.value || '')
  if (!Number.isFinite(current) || current >= end) selectedTime.value = new Date(start).toISOString()
  replayPlaying.value = true
  replayTimer = setInterval(() => {
    const currentTime = Date.parse(selectedTime.value || new Date(start).toISOString())
    const next = Math.min(end, currentTime + 15_000 * replaySpeed.value)
    selectedTime.value = new Date(next).toISOString()
    if (next >= end) stopReplay()
  }, 250)
}

function resetReplay(): void {
  stopReplay()
  if (!result.value) return
  selectedTime.value = viewport.value?.start_time || result.value.query.start_time
}

function setReplaySpeed(value: 0.5 | 1 | 2 | 5): void {
  replaySpeed.value = value
}

function rangeToMilliseconds(value: RangeKey): number {
  return ({ '5m': 5, '15m': 15, '1h': 60, '6h': 360, '12h': 720, '24h': 1_440, '7d': 10_080, '30d': 43_200, custom: 1_440 }[value] || 1_440) * 60_000
}

function selectTime(time: string): void { selectedTime.value = time }

function selectEvent(event: HistoryV2Event): void {
  selectedEvent.value = event
  selectedTime.value = event.timestamp
  if (!viewport.value || !result.value) return
  const time = Date.parse(event.timestamp)
  const start = Date.parse(viewport.value.start_time)
  const end = Date.parse(viewport.value.end_time)
  const fullStart = Date.parse(result.value.full_start_time)
  const fullEnd = Date.parse(result.value.full_end_time)
  if (![time, start, end, fullStart, fullEnd].every(Number.isFinite) || (time >= start && time <= end) || time < fullStart || time > fullEnd) return
  const span = Math.min(end - start, fullEnd - fullStart)
  if (span <= 0) return
  const left = Math.max(fullStart, Math.min(fullEnd - span, time - span / 2))
  viewport.value = { start_time: new Date(left).toISOString(), end_time: new Date(left + span).toISOString() }
}

function toggleTrack(track: HistoryV2Track): void { track.visible = !track.visible }

function toggleTrackCollapse(track: HistoryV2Track): void { track.collapsed = !track.collapsed }

function toggleTrackExpand(track: HistoryV2Track): void {
  track.expanded = !track.expanded
  if (track.expanded) track.collapsed = false
}

function resizeTrack(track: HistoryV2Track, height: number): void { track.height_px = height }

async function addMetric(metric: HistoryV2MetricDefinition): Promise<void> {
  if (metricUnavailable(metric)) return
  const existing = tracks.value.find((track) => track.metric === metric.key)
  if (existing) existing.visible = true
  else {
    const eventIndex = tracks.value.findIndex((track) => track.kind === 'event')
    tracks.value.splice(eventIndex < 0 ? tracks.value.length : eventIndex, 0, createHistoryV2Track(metric))
    await load()
  }
  trackPanelOpen.value = false
}

async function removeTrack(track: HistoryV2Track): Promise<void> {
  tracks.value = tracks.value.filter((item) => item.id !== track.id)
  if (track.kind !== 'event') await load()
}

function moveTrack(track: HistoryV2Track, direction: -1 | 1): void {
  const index = tracks.value.findIndex((item) => item.id === track.id)
  const target = index + direction
  if (index < 0 || target < 0 || target >= tracks.value.length) return
  const next = [...tracks.value]
  const [item] = next.splice(index, 1)
  next.splice(target, 0, item)
  tracks.value = next
}

function reorderTrack(source: HistoryV2Track, target: HistoryV2Track): void {
  if (source.id === target.id) return
  const next = [...tracks.value]
  const sourceIndex = next.findIndex((item) => item.id === source.id)
  const targetIndex = next.findIndex((item) => item.id === target.id)
  if (sourceIndex < 0 || targetIndex < 0) return
  const [item] = next.splice(sourceIndex, 1)
  next.splice(targetIndex, 0, item)
  tracks.value = next
}

function dropTrack(target: HistoryV2Track): void {
  if (trackDragSource.value) reorderTrack(trackDragSource.value, target)
  trackDragSource.value = null
}

function metricUnavailable(metric: HistoryV2MetricDefinition): boolean {
  if ((sourceMode.value === 'fleet' || (sourceMode.value === 'archive' && archiveTargetIp.value)) && activeTab.value === 'ground') return metric.key !== 'ping_rtt' && metric.key !== 'ping_loss'
  if (sourceMode.value === 'business' && activeTab.value === 'ground') return !unavailableArchiveMetrics.has(metric.key)
  if (sourceMode.value === 'business' && activeTab.value === 'mesh') return metric.key === 'rate'
  if ((activeTab.value === 'online-mr' || activeTab.value === 'mr-archive') && !onlineMrAvailableMetrics.has(metric.key)) return true
  return activeTab.value === 'ground' && sourceMode.value === 'archive' && unavailableArchiveMetrics.has(metric.key)
}

function metricAvailabilityLabel(metric: HistoryV2MetricDefinition): string {
  if ((activeTab.value === 'online-mr' || activeTab.value === 'mr-archive') && !onlineMrAvailableMetrics.has(metric.key)) return '会话源无此指标'
  if (metricUnavailable(metric)) return '源无数据'
  if (metricKeys.value.has(metric.key)) return '已添加'
  if (activeTab.value === 'ground' && sourceMode.value === 'archive' && availableMetricKeys.value.has(metric.key)) return '当前范围有数据'
  return '可查询'
}

function formatTime(value: string): string {
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return '—'
  return date.toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}
</script>

<template>
  <main class="history-v2-page">
    <V2PageHeader title="历史数据分析" :mode="nativeProduct || resultSourceMode === 'archive-read-only' ? 'BUSINESS DATA / READ ONLY' : 'SYNTHETIC / READ ONLY'" :mode-type="nativeProduct || resultSourceMode === 'archive-read-only' ? 'success' : 'warning'">
      <template #actions><el-button v-if="!nativeProduct" size="small" :icon="Refresh" :loading="loading" @click="load">刷新</el-button></template>
    </V2PageHeader>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <el-tabs v-if="nativeProduct" v-model="nativeHistoryTab" class="history-v2-tabs">
      <el-tab-pane v-for="item in tabs" :key="item.key" :name="item.key" :label="item.label" :disabled="item.key !== 'ground' && item.key !== 'mr-archive' && item.key !== 'syslog'" lazy>
        <template v-if="item.key === 'ground' && nativeHistoryTab === 'ground'">
          <V2QueryToolbar label="历史查询工具栏">
            <strong class="module-context">MR 日志与 WMESH 链路事件</strong>
            <el-button v-for="quick in quickRanges.filter(row => row.key !== '7d' && row.key !== '30d')" :key="quick.key" size="small" @click="setNativeRange(quick.key)">{{ quick.label }}</el-button>
            <el-date-picker :model-value="nativeWindow" type="datetimerange" :editable="false" range-separator="至" start-placeholder="接收时间起点" end-placeholder="接收时间终点" size="small" @update:model-value="setNativeWindow" />
          </V2QueryToolbar>
          <V2QueryToolbar label="数据来源" :busy="nativeImportedQuickPingLoading">
            <el-select v-model="nativeGroundSource" aria-label="数据来源">
              <el-option label="原生 MR / WMESH" value="native" />
              <el-option label="Quick Ping / Heartbeat" value="native-probes" />
              <el-option label="Quick Ping 导入汇总" value="imported-v1" />
            </el-select>
          </V2QueryToolbar>
          <GroundArchiveWmeshSwitches v-if="nativeGroundSource === 'native'" native-mode :native-scope="nativeScope" :site-id="nativeScope?.siteId || ''" mr-id="" :start-time="nativeTime(0)" :end-time="nativeTime(1)" />
          <GroundNativeHistoryPlayback v-else-if="nativeGroundSource === 'native-probes'" />
          <div v-else class="native-imported-history">
            <el-alert v-if="nativeImportedQuickPingError" :title="nativeImportedQuickPingError" type="error" :closable="false" show-icon />
            <el-alert v-else-if="nativeImportedQuickPing?.source_status" :title="nativeImportedQuickPing.source_status" :type="nativeImportedQuickPing.page_info?.total == null ? 'warning' : 'info'" :closable="false" show-icon />
            <p v-else-if="nativeImportedQuickPingLoading" role="status">正在读取导入汇总…</p>
            <p v-else role="status">当前时间范围没有 Quick Ping 导入汇总</p>
            <section v-if="nativeImportedQuickPing?.imported_quick_ping_run_totals?.length" aria-label="Imported Quick Ping run summaries">
              <el-table :data="nativeImportedQuickPing.imported_quick_ping_run_totals" size="small" max-height="220">
                <el-table-column prop="source_run_id" label="来源任务" min-width="220" />
                <el-table-column prop="run_started_at" label="开始时间" min-width="190" />
                <el-table-column prop="last_sample_at" label="最后采样" min-width="190" />
                <el-table-column prop="run_state" label="任务状态" width="120" />
                <el-table-column label="收发 / 丢失" min-width="180"><template #default="{ row }">{{ row.received }} / {{ row.sent }} / {{ row.lost }}</template></el-table-column>
              </el-table>
            </section>
            <section v-if="nativeImportedQuickPing?.imported_quick_ping_facts?.length" aria-label="Imported Quick Ping target summaries">
              <el-table :data="nativeImportedQuickPing.imported_quick_ping_facts" size="small" max-height="280">
                <el-table-column prop="source_run_id" label="来源任务" min-width="220" />
                <el-table-column prop="source_device_id" label="来源设备 ID" width="120" />
                <el-table-column prop="last_sample_at" label="最后采样" min-width="190" />
                <el-table-column prop="role" label="地址角色" width="120" />
                <el-table-column prop="run_state" label="任务状态" width="120" />
                <el-table-column label="收发 / 丢失" min-width="180"><template #default="{ row }">{{ row.received }} / {{ row.sent }} / {{ row.lost }}</template></el-table-column>
                <el-table-column label="RTT min / avg / max ms" min-width="190"><template #default="{ row }">{{ row.min_rtt_ms ?? '—' }} / {{ row.avg_rtt_ms ?? '—' }} / {{ row.max_rtt_ms ?? '—' }}</template></el-table-column>
                <el-table-column prop="mapping_status" label="身份复核" width="130" />
              </el-table>
            </section>
            <section v-if="nativeImportedQuickPing?.events.length" aria-label="Imported Quick Ping events">
              <el-table :data="nativeImportedQuickPing.events" size="small" max-height="220">
                <el-table-column prop="timestamp" label="时间" min-width="190" />
                <el-table-column prop="label" label="事件" min-width="180" />
                <el-table-column prop="source_id" label="来源" min-width="220" />
              </el-table>
            </section>
          </div>
          <p class="muted">当前只读原生 MR 日志内容与 WMESH 链路事件证据；车载 MR 实时会话、MESH 原始指标及跨源轨迹尚未接入此工作区，未显示推断值。</p>
        </template>
        <NativeMrArchiveWorkspace v-else-if="item.key === 'mr-archive' && nativeHistoryTab === 'mr-archive'" />
        <GroundNativeHistoryPlayback v-else-if="item.key === 'syslog' && nativeHistoryTab === 'syslog'" syslog-only />
      </el-tab-pane>
      <el-tab-pane name="vehicle-history" label="车辆通信历史" lazy>
        <NativeVehicleHistory v-if="nativeHistoryTab === 'vehicle-history' && nativeScope"
          :site-id="nativeScope.siteId" :launch-id="nativeScope.launchId" />
        <NativeVehicleHistoryTimeline v-if="nativeHistoryTab === 'vehicle-history' && nativeScope"
          :site-id="nativeScope.siteId" :launch-id="nativeScope.launchId" />
        <p v-else-if="nativeHistoryTab === 'vehicle-history'" role="status">等待当前局点只读绑定</p>
      </el-tab-pane>
      <el-tab-pane name="vehicle-quality" label="车辆质量历史" lazy>
        <VehicleQualityHistoryReport v-if="nativeHistoryTab === 'vehicle-quality' && nativeScope" :site-id="nativeScope.siteId" />
        <p v-else-if="nativeHistoryTab === 'vehicle-quality'" role="status">等待当前局点只读绑定</p>
      </el-tab-pane>
    </el-tabs>
    <el-tabs v-else v-model="activeTab" class="history-v2-tabs">
      <el-tab-pane v-for="item in tabs" :key="item.key" :name="item.key" :label="item.label" lazy>
        <V2QueryToolbar label="历史查询工具栏" :busy="loading" @submit="load">
          <el-select v-if="activeTab === 'online-mr' || activeTab === 'mr-archive'" v-model="selectedMrSessionId" class="mr-session-select" clearable filterable :placeholder="activeTab === 'online-mr' ? '当前 MR 会话' : '选择 MR 归档会话'" aria-label="MR 会话"><el-option v-for="session in mrSessions" :key="session.session_id" :label="`${session.mr_name} · ${session.device_name} · ${session.started_at || session.created_at || session.session_id}`" :value="session.session_id" /></el-select>
                              <el-select v-if="sourceMode === 'fleet' && activeTab === 'ground'" v-model="businessSessionId" class="mr-session-select" clearable filterable placeholder="选择 Heartbeat 采集批次" aria-label="Heartbeat 采集批次">
            <el-option v-for="run in fleetRuns" :key="run.run_id" :label="run.run_date + ' · ' + run.state" :value="run.run_id" />
          </el-select>
          <el-select v-if="sourceMode === 'fleet' && activeTab === 'ground' && businessSessionId" v-model="fleetTargetIdentity" class="mr-session-select" filterable placeholder="选择 Heartbeat 目标" aria-label="Heartbeat 目标">
            <el-option v-for="target in fleetTargets" :key="fleetTargetKey(target)" :label="[target.train_no, target.mr_position_code, target.mr_name, target.target_ip].filter(Boolean).join(' · ')" :value="fleetTargetKey(target)" />
          </el-select>
          <el-select v-if="sourceMode === 'business' && activeTab === 'ground'" v-model="businessSessionId" class="mr-session-select" clearable filterable placeholder="选择 Quick Ping 任务" aria-label="Quick Ping 任务">
            <el-option v-for="run in quickRuns" :key="run.run_id" :label="formatTime(run.started_at) + ' · ' + run.state" :value="run.run_id" />
          </el-select>
          <el-select v-if="sourceMode === 'business' && activeTab === 'ground' && businessSessionId" v-model="targetIp" class="mr-session-select" filterable placeholder="选择目标地址" aria-label="Quick Ping 目标地址">
            <el-option v-for="target in quickTargets" :key="target.target_ip" :label="[target.train_no, target.mr_role, target.address_role === 'PRIMARY' ? '主用' : '备用', target.target_ip].filter(Boolean).join(' · ')" :value="target.target_ip" />
          </el-select>
          <el-select v-if="sourceMode === 'business' && activeTab === 'mesh'" v-model="businessSessionId" class="mr-session-select" clearable filterable placeholder="选择 MESH 会话" aria-label="MESH 会话">
            <el-option v-for="session in meshSessions" :key="session.session_id" :label="[session.train_name, session.mr_role, session.mr_name, session.original_filename].filter(Boolean).join(' · ')" :value="session.session_id" />
          </el-select>
          <el-button v-if="sourceMode === 'business' && activeTab === 'mesh' && meshSessionPage * meshSessionPageSize < meshSessionTotal" size="small" :loading="meshSessionsLoadingMore" @click="loadMoreMeshSessions">加载更早会话</el-button>
          <el-input v-if="sourceMode === 'business' && activeTab === 'mesh' && businessSessionId" v-model="peerApMac" class="compact-mr" aria-label="MESH 对端 AP MAC" placeholder="对端 AP MAC" @change="reloadObject" /><el-input-number v-if="sourceMode === 'business' && activeTab === 'mesh' && businessSessionId" v-model="meshRadio" :min="1" :max="64" :precision="0" aria-label="本端 Radio" placeholder="Radio" @change="reloadObject" />
          <el-input v-if="activeTab === 'ground' && sourceMode === 'archive'" v-model="archiveTargetDraft" class="archive-target-ip" aria-label="归档 Ping 目标 IP" placeholder="目标 IP（留空看总览）" clearable maxlength="64" @keydown.enter.prevent="selectArchiveTarget(archiveTargetDraft)" @change="selectArchiveTarget" @clear="selectArchiveTarget('')" />
          <strong class="module-context">{{ item.label }}</strong><el-select v-if="activeTab === 'ground' || activeTab === 'mesh'" v-model="sourceMode" class="compact-resolution" aria-label="数据源"><el-option :label="activeTab === 'ground' ? 'Quick Ping' : 'MESH 会话'" value="business" /><el-option v-if="activeTab === 'ground'" label="V1 导入历史" value="imported-v1" /><el-option v-if="activeTab === 'ground'" label="Heartbeat / Fleet Ping" value="fleet" /><el-option label="合成只读" value="synthetic" /><el-option :label="activeTab === 'ground' ? 'Ground 归档' : 'AC Mesh-Link 归档'" value="archive" /></el-select><el-popover :visible="timeRangeOpen && activeTab === item.key" placement="bottom-start" :width="360" trigger="click" @update:visible="timeRangeOpen = $event"><template #reference><el-button size="small" class="time-range-trigger">时间：{{ activeRangeLabel }}</el-button></template><div class="time-range-popover"><div class="time-range-options"><el-button v-for="quick in quickRanges" :key="quick.key" size="small" :type="range === quick.key ? 'primary' : 'default'" @click="setQuickRange(quick.key)">{{ quick.label }}</el-button></div><el-date-picker :model-value="customRange" type="datetimerange" value-format="YYYY-MM-DDTHH:mm:ss.SSS" range-separator="至" start-placeholder="自定义开始" end-placeholder="自定义结束" size="small" class="custom-range-picker" @update:model-value="setCustomRange" /></div></el-popover><el-input v-if="activeTab === 'syslog' || ((activeTab === 'ground' || activeTab === 'mesh') && (sourceMode === 'archive' || sourceMode === 'synthetic'))" v-model="mrId" class="compact-mr" aria-label="MR" placeholder="设备 UUID" @change="reloadObject"><template #prepend>MR</template></el-input><el-select v-if="activeTab !== 'syslog' && (!(activeTab === 'ground' || activeTab === 'mesh') || (sourceMode !== 'business' && sourceMode !== 'fleet'))" v-model="resolution" class="compact-resolution" aria-label="分辨率" @change="load"><el-option label="原始" value="raw" /><el-option label="1 分钟" value="1m" /><el-option label="5 分钟" value="5m" /><el-option label="1 小时" value="1h" /></el-select>
          <template #actions><el-dropdown v-if="activeTab === 'ground' && (sourceMode === 'business' || sourceMode === 'fleet') && businessSessionId && (sourceMode === 'fleet' ? !!fleetTarget?.target_ip : !!targetIp)" @command="(format: 'csv' | 'json') => exportGroundFacts(format)"><el-button size="small">导出事实</el-button><template #dropdown><el-dropdown-menu><el-dropdown-item command="csv">CSV 事实明细</el-dropdown-item><el-dropdown-item command="json">JSON 事实明细</el-dropdown-item></el-dropdown-menu></template></el-dropdown><el-checkbox v-if="(sourceMode === 'business' || sourceMode === 'fleet') && (activeTab === 'ground' || activeTab === 'mesh')" v-model="overlaySyslog" @change="load(true)">叠加设备 Syslog</el-checkbox><el-button type="primary" size="small" :loading="loading" @click="load()">查询</el-button><el-button v-if="loading" size="small" @click="cancelLoad">取消</el-button><el-button v-if="result?.next_cursor && !result.page_info && (sourceMode === 'fleet' || activeTab === 'syslog')" size="small" :disabled="loading" @click="load(true, true)">继续读取</el-button><el-button size="small" :icon="Refresh" @click="jumpToLatest">最新</el-button><el-radio-group v-if="activeTab === 'online-mr'" v-model="mode" size="small"><el-radio-button value="history">历史</el-radio-button><el-radio-button value="live">Live</el-radio-button></el-radio-group></template>
        </V2QueryToolbar>
        <V2StatusStrip v-if="result" :items="qualityItems" aria-label="历史数据质量状态" />
        <div v-if="result?.business_context" class="history-business-context" aria-label="轨道交通业务上下文">
          <span>{{ result.business_context.line_name || result.business_context.line_id || '线路未关联' }}</span>
          <span>{{ result.business_context.station_name || result.business_context.station_id || '站点未关联' }}</span>
          <span v-if="result.business_context.controller_name">AC {{ result.business_context.controller_name }}</span>
          <span v-if="result.business_context.section_name">区间 {{ result.business_context.section_name }}</span>
                    <span>{{ result.business_context.site_id }}</span>
          <span v-if="result.business_context.train_no || result.business_context.train_id">列车 {{ result.business_context.train_no || result.business_context.train_id }}</span>
          <span v-if="result.business_context.device_role">{{ result.business_context.device_role }}</span>
          <span v-if="result.business_context.target_ip">{{ result.business_context.target_ip }}</span>
          <span v-if="result.business_context.peer_ap_mac">对端 AP {{ result.business_context.peer_ap_mac }}</span>
          <span v-if="result.business_context.mr_name || result.business_context.device_id">{{ [result.business_context.mr_name || result.business_context.device_id, result.business_context.device_name].filter(Boolean).join(' · ') }}</span>
          <span v-if="result.business_context.session_id">{{ result.business_context.session_id }}</span>
          <span>关系 {{ result.business_context.affiliation_status || '不可用' }} · {{ result.business_context.context_source }}</span>
        </div>
        <p v-if="activeTab === 'ground' && sourceMode === 'archive' && archiveTargetIp" role="status">仅看目标 {{ archiveTargetIp }} 的 Ping 汇总，按时桶绘制，不是逐包采样时间。无匹配不代表离线。不叠加未关联事件，不推断设备或主备角色。</p>
        <p v-if="result?.source_status" role="status">{{ result.source_status }}</p>
        <section class="track-toolbar"><div class="track-toolbar-main"><strong>指标轨道</strong><el-popover v-if="activeTab === item.key" v-model:visible="trackPanelOpen" placement="bottom-start" :width="650" trigger="click"><template #reference><el-button type="primary" plain size="small" :icon="Plus">添加 Track</el-button></template><div class="track-picker"><div class="track-picker-heading"><div><b>添加指标轨道</b><span>{{ metricKeys.size }} 个指标已添加 · Ping / Heartbeat 共用来源，Quick Ping 保持独立。</span></div><el-input v-model="metricSearch" size="small" clearable placeholder="搜索指标、来源或类别" /></div><div class="metric-picker-body"><nav class="metric-categories" aria-label="指标分类"><button v-for="category in metricCategories" :key="category" type="button" :class="{ 'is-active': metricCategory === category }" @click="metricCategory = category">{{ category === 'all' ? '全部' : category }}</button></nav><div class="metric-results"><div v-for="(metrics, category) in metricGroups" :key="category" class="metric-group"><span class="metric-group-title">{{ category }}</span><el-button v-for="metric in metrics" :key="metric.key" size="small" :title="`${metric.source_id} · ${metric.authoritative_source}`" :type="metricKeys.has(metric.key) ? 'success' : 'default'" :plain="!metricKeys.has(metric.key)" :disabled="metricKeys.has(metric.key) || metricUnavailable(metric)" @click="addMetric(metric)">{{ metric.label }} · {{ metric.unit }}<small>{{ metricAvailabilityLabel(metric) }}</small></el-button></div><el-empty v-if="!Object.keys(metricGroups).length" description="没有匹配指标" :image-size="40" /></div></div></div></el-popover><span>{{ visibleTrackCount }} / {{ tracks.length }} 条轨道</span><span>{{ metricKeys.size }} 个指标</span><span class="toolbar-hint">拖动 Track 标题可排序</span></div><div class="track-toolbar-actions"><el-button v-if="activeTab !== 'syslog'" text size="small" :icon="eventPanelOpen ? ArrowUp : ArrowDown" @click="eventPanelOpen = !eventPanelOpen">事件 {{ result?.events.length || 0 }}</el-button></div></section>
        <section v-if="cursorReadings.length" class="cursor-strip" aria-label="共享时间光标读数"><span class="cursor-time">{{ formatTime(selectedTime || '') }}</span><span v-for="reading in cursorReadings" :key="reading.track.id" class="cursor-reading"><b>{{ reading.track.label }}</b><span>{{ formatHistoryV2PointValue(reading.point) }}</span><small>{{ reading.point?.state ? `样本：${formatTime(reading.point.timestamp)}` : reading.point?.data_quality || 'gap' }}</small></span></section>
        <div v-if="canSelectArchiveEvidence" role="group" aria-label="归档时间证据">
          <button type="button" :disabled="loading" aria-label="读取邻近事件时间证据" @click="readArchiveEvidence">
            {{ archiveEvidenceSelected ? '刷新邻近事件时间证据' : '读取邻近事件时间证据' }}
          </button>
          <button v-if="archiveEvidenceSelected" type="button" @click="load(true)">退出证据模式</button>
          <span v-if="archiveEvidenceSelected && result?.verifiedOverviewSite && !loading && !error" role="status">
            已读取时间证据；在丢包率轨道定位一个有丢包的汇总桶。
          </span>
        </div>
        <GroundArchiveWmeshSwitches
          v-if="canSelectArchiveEvidence && result?.source_mode === 'archive-read-only' && viewport && !loading && !error"
          :key="activeSiteContext?.revision" :site-id="activeSiteContext?.siteId || ''"
          :mr-id="mrId === result.query.mr_id && mrId !== 'MR-01' ? mrId : ''"
          :start-time="viewport.start_time" :end-time="viewport.end_time"
        />
        <GroundLossEventContext
          v-if="archiveEvidenceSelected && canSelectArchiveEvidence && !loading && !error && result?.verifiedOverviewSite && result.verifiedOverviewSite === activeSiteContext?.siteId"
          :result="result" :point="cursorReadings.find(row => row.track.metric === 'ping_loss')?.point || null"
        />
        <section class="track-list"><template v-for="(track, index) in tracks" :key="track.id"><HistoryV2TrackCard v-if="result" :result="result" :track="track" :viewport="viewport" :selected-time="selectedTime" :active="!paused" :can-move-up="index > 0" :can-move-down="index < tracks.length - 1" @toggle="toggleTrack" @toggle-collapse="toggleTrackCollapse" @toggle-expand="toggleTrackExpand" @resize="resizeTrack" @remove="removeTrack" @move-up="moveTrack($event, -1)" @move-down="moveTrack($event, 1)" @select-time="selectTime" @viewport-change="handleViewportChange" @pointer-change="(time) => time && selectTime(time)" @drag-start="trackDragSource = $event" @drop-track="dropTrack" /></template><el-empty v-if="!tracks.length && !loading" description="尚未添加 Track；从上方添加指标或事件轨道" :image-size="60" /></section>
        <section v-if="activeTab === 'ground' && sourceMode === 'imported-v1' && result?.imported_quick_ping_run_totals?.length" aria-label="V1 Quick Ping 运行汇总">
          <el-table :data="result.imported_quick_ping_run_totals" size="small" max-height="220">
            <el-table-column prop="run_started_at" label="任务开始" min-width="190" />
            <el-table-column prop="run_state" label="任务状态" width="120" />
            <el-table-column label="收发/丢失" width="130"><template #default="{ row }">{{ row.received }}/{{ row.sent }} · {{ row.lost }}</template></el-table-column>
            <el-table-column label="总 RTT min/avg/max ms" min-width="200"><template #default="{ row }">{{ row.min_rtt_ms ?? '—' }} / {{ row.avg_rtt_ms ?? '—' }} / {{ row.max_rtt_ms ?? '—' }}</template></el-table-column>
          </el-table>
        </section>
        <section v-if="activeTab === 'ground' && sourceMode === 'imported-v1' && result?.imported_quick_ping_facts?.length" aria-label="V1 Quick Ping 目标摘要">
          <el-table :data="result.imported_quick_ping_facts" size="small" max-height="280">
            <el-table-column prop="source_run_id" label="V1 运行" min-width="230" />
            <el-table-column prop="source_device_id" label="V1 设备 ID" width="110" />
            <el-table-column prop="last_sample_at" label="最后样本时间" min-width="190" />
            <el-table-column prop="role" label="主备" width="90" />
            <el-table-column prop="run_state" label="任务状态" width="120" />
            <el-table-column label="收发/丢失" width="130"><template #default="{ row }">{{ row.received }}/{{ row.sent }} · {{ row.lost }}</template></el-table-column>
            <el-table-column label="RTT min/avg/max ms" min-width="180"><template #default="{ row }">{{ row.min_rtt_ms ?? '—' }} / {{ row.avg_rtt_ms ?? '—' }} / {{ row.max_rtt_ms ?? '—' }}</template></el-table-column>
            <el-table-column label="身份复核" width="120"><template #default="{ row }">{{ row.mapping_status === 'MATCH' ? '匹配当前快照' : '映射冲突' }}</template></el-table-column>
          </el-table>
        </section>
        <section v-if="result?.page_info" aria-label="历史数据分页">
          <div class="section-heading">
            <h3 v-if="result.mesh_links">MESH 链路</h3>
            <span class="muted" aria-live="polite">第 {{ pageIndex + 1 }} 页 · 本页 {{ result.page_info.count }} 条 · {{ result.page_info.total == null ? '范围总数未确定' : '范围共 ' + result.page_info.total + ' 条' }}</span>
            <div class="heading-actions">
              <el-button size="small" :disabled="loading || pageIndex === 0" @click="navigatePage(-1)">上一页</el-button>
              <el-button size="small" :disabled="loading || !result.next_cursor" @click="navigatePage(1)">下一页</el-button>
            </div>
          </div>
          <el-table v-if="result.mesh_links" :data="result.mesh_links" size="small" max-height="240" aria-label="MESH 链路" @row-click="(row: import('../../types/meshAnalysis').MeshLinkDetail) => selectTime(row.timestamp)">
            <el-table-column prop="timestamp" label="采样时间" min-width="190" />
            <el-table-column label="本端 MR" min-width="170"><template #default="{ row }">{{ row.mr_name || '未知' }} · {{ row.mr_role || '未知' }} · Radio {{ row.local_radio ?? '未知' }}</template></el-table-column>
            <el-table-column label="对端 AP" min-width="180"><template #default="{ row }">{{ row.peer_ap_name || '未关联' }} · {{ row.peer_ap_mac || row.peer_mac || '未知' }}</template></el-table-column>
            <el-table-column prop="link_status" label="链路状态" min-width="110" />
            <el-table-column prop="station" label="站点" min-width="120" />
            <el-table-column label="Raw 证据" min-width="200"><template #default="{ row }">{{ row.source_file || '未知' }}<template v-if="row.source_line_number"> · 第 {{ row.source_line_number }} 行</template></template></el-table-column>
          </el-table>
        </section>
        <section v-if="result && (eventPanelOpen || activeTab === 'syslog')" class="events-panel"><div class="section-heading"><div><h3>事件列表</h3><span class="muted">{{ filteredEvents.length }} 个匹配事件 · 每页 200 条；点击事件定位所有轨道。</span></div><div class="event-filters"><el-input v-model="eventSearch" size="small" clearable placeholder="搜索事件 / 来源" /><el-select v-model="eventSeverity" size="small" aria-label="事件级别"><el-option label="全部级别" value="all" /><el-option label="信息" value="info" /><el-option label="警告" value="warning" /><el-option label="错误" value="error" /></el-select></div></div><el-table :data="visibleEvents" size="small" max-height="220" @row-click="selectEvent"><el-table-column prop="timestamp" label="时间" min-width="190" /><el-table-column prop="label" label="事件" min-width="160" /><el-table-column prop="source_id" label="来源" min-width="150" /><el-table-column prop="time_semantic" label="时间语义" width="120" /><el-table-column prop="severity" label="级别" width="90" /><el-table-column prop="raw_ref" label="Raw 证据" min-width="280" /></el-table><el-pagination v-if="filteredEvents.length > 200" v-model:current-page="eventPage" :page-size="200" :total="filteredEvents.length" layout="prev, pager, next" small /><div v-if="selectedEvent" class="event-detail"><b>{{ selectedEvent.label }}</b><span>{{ selectedEvent.timestamp }} · {{ selectedEvent.time_semantic }} · {{ selectedEvent.severity }}</span><code>{{ selectedEvent.raw_ref || '—' }}</code><dl v-if="selectedEvent.details"><template v-for="(value, key) in selectedEvent.details" :key="key"><template v-if="value != null && value !== ''"><dt>{{ key }}</dt><dd>{{ value }}</dd></template></template></dl><ArchiveMeshApEvidence v-if="activeTab === 'mesh' && sourceMode === 'archive' && selectedEvent.event_type === 'mesh_link_status'" :event="selectedEvent" :site-id="activeSiteContext?.siteId || ''" /></div></section>
        <details v-if="result?.unplaced_switch_events?.length" class="events-panel">
          <summary>本次返回 {{ result.unplaced_switch_events.length }} 条切换记录的时间无法确认，未放入时间轴</summary>
          <p v-if="result.unplaced_switch_events.length > 20" class="muted">下方显示前 20 条，其余可按会话原始记录核对。</p>
          <ul>
            <li v-for="event in result.unplaced_switch_events.slice(0, 20)" :key="event.event_id">
              {{ event.label }} · {{ event.reason === 'clock_disagreement' ? '时钟不一致' : '缺少明确时区或时间无效' }} · 归档时间：{{ event.local_time || '—' }} · 设备时间：{{ event.device_time || '—' }}
              <code>{{ event.raw_ref }}</code>
            </li>
          </ul>
        </details>
        <HistoryV2TimeNavigator v-if="result" :full-start="result.full_start_time" :full-end="result.full_end_time" :viewport="viewport" :selected-time="selectedTime" :events="result.events" :mode="mode" :paused="paused" :source-mode="resultSourceMode" :replay-playing="replayPlaying" :playback-speed="replaySpeed" @update:viewport="handleViewportChange" @select-time="selectTime" @jump-latest="jumpToLatest" @toggle-pause="paused = !paused" @update:mode="mode = $event" @toggle-replay="toggleReplay" @reset-replay="resetReplay" @update:playback-speed="setReplaySpeed" />
      </el-tab-pane>
    </el-tabs>
  </main>
</template>

<style scoped>
.history-v2-page{display:flex;min-width:0;min-height:0;height:100%;flex-direction:column;gap:8px;overflow-x:hidden;overflow-y:auto}.page-heading,.heading-actions,.query-toolbar,.query-toolbar-main,.query-toolbar-side,.track-toolbar,.track-toolbar-main,.track-picker-heading,.quality-band,.section-heading{display:flex;align-items:center;gap:8px}.page-heading,.query-toolbar,.track-toolbar,.track-picker-heading,.quality-band,.section-heading{justify-content:space-between}.page-heading{min-height:30px}.page-heading h1{margin:0;font-size:18px;line-height:24px}.heading-actions{flex:0 0 auto}.heading-actions .el-tag{font-size:11px}.history-v2-tabs{min-height:0}.history-v2-tabs :deep(.el-tabs__header){margin:0 0 4px}.history-v2-tabs :deep(.el-tabs__nav-wrap::after){height:1px}.history-v2-tabs :deep(.el-tabs__item){height:32px;padding:0 12px;font-size:13px;line-height:32px}.history-v2-tabs :deep(.el-tabs__content){overflow:visible}.query-toolbar{min-width:0;padding:5px 8px;border:1px solid var(--el-border-color-light);border-radius:6px;background:var(--el-bg-color)}.query-toolbar-main{min-width:0;flex:1 1 auto;flex-wrap:wrap}.query-toolbar-side{flex:0 0 auto}.module-context{max-width:190px;overflow:hidden;color:var(--el-text-color-primary);font-size:13px;text-overflow:ellipsis;white-space:nowrap}.time-range-trigger{min-width:104px}.archive-target-ip{width:220px}.compact-mr{width:136px}.compact-resolution{width:100px}.time-range-popover{display:grid;gap:10px}.time-range-options{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px}.time-range-options .el-button{width:100%;margin:0}.custom-range-picker{width:100%}.quality-band{min-height:28px;padding:4px 8px;background:var(--el-fill-color-light);color:var(--el-text-color-secondary);font-size:12px;white-space:nowrap}.quality-band span+span::before{margin-right:8px;color:var(--el-border-color);content:'·'}.track-toolbar{min-height:34px;padding:2px 0}.track-toolbar-main{color:var(--el-text-color-secondary);font-size:12px}.track-toolbar-main strong{margin-right:2px;color:var(--el-text-color-primary);font-size:13px}.track-picker{padding:10px;border:1px solid var(--el-color-primary-light-5);border-radius:6px;background:var(--el-color-primary-light-9)}.track-picker-heading{align-items:flex-start;margin-bottom:8px}.track-picker-heading b{display:block;color:var(--el-text-color-primary)}.track-picker-heading span{color:var(--el-text-color-secondary);font-size:12px}.metric-group{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-top:6px}.metric-group-title{width:92px;color:var(--el-text-color-secondary);font-size:12px}.metric-group small{margin-left:4px}.track-list{display:flex;flex-direction:column;gap:8px}.events-panel{margin-top:2px}.section-heading{margin-bottom:8px}.section-heading h3{margin:0}.event-detail{display:flex;align-items:center;gap:12px;padding:8px 10px;border:1px solid var(--el-border-color-light);border-top:0;color:var(--el-text-color-secondary)}.event-detail b{color:var(--el-text-color-primary)}.event-detail code{overflow:auto}.muted{color:var(--el-text-color-secondary)}@media(max-width:1100px){.query-toolbar{align-items:flex-start;flex-wrap:wrap}.query-toolbar-main{width:100%}.query-toolbar-side{margin-left:auto}}@media(max-width:700px){.module-context{max-width:none;width:100%}.compact-mr{width:calc(100% - 8px)}.compact-resolution{width:120px}.time-range-options{grid-template-columns:repeat(2,minmax(0,1fr))}.quality-band{white-space:normal}.track-toolbar-main{align-items:flex-start;flex-wrap:wrap}.track-picker-heading{flex-direction:column}.track-picker-heading .el-input{width:100%!important}.event-detail{align-items:flex-start;flex-direction:column}}
.track-toolbar-actions{display:flex;align-items:center;margin-left:auto}.toolbar-hint{color:var(--el-text-color-placeholder);font-size:11px}.metric-picker-body{display:grid;grid-template-columns:128px minmax(0,1fr);gap:12px;min-height:180px}.metric-categories{display:flex;flex-direction:column;gap:2px;border-right:1px solid var(--el-border-color-lighter);padding-right:8px}.metric-categories button{padding:6px 8px;border:0;border-radius:4px;background:transparent;color:var(--el-text-color-secondary);text-align:left;cursor:pointer}.metric-categories button:hover,.metric-categories button.is-active{background:var(--el-color-primary-light-8);color:var(--el-color-primary);font-weight:600}.metric-results{min-width:0}.metric-results .metric-group{margin-top:0;margin-bottom:8px}.metric-results .metric-group-title{display:block;width:auto;margin-bottom:5px;color:var(--el-text-color-primary);font-weight:600}.metric-results .el-button{margin:0 6px 6px 0}.metric-results .el-button.is-disabled{opacity:.72}.metric-results small{margin-left:5px;color:var(--el-text-color-secondary)}.cursor-strip{display:flex;align-items:center;gap:10px;min-height:32px;padding:4px 8px;overflow:auto;border:1px solid var(--el-color-primary-light-7);border-radius:6px;background:var(--el-color-primary-light-9);white-space:nowrap}.cursor-time{font-weight:700;color:var(--el-color-primary)}.cursor-reading{display:inline-flex;align-items:center;gap:5px;padding-left:10px;border-left:1px solid var(--el-color-primary-light-5);font-size:12px}.cursor-reading b{color:var(--el-text-color-primary)}.cursor-reading small{color:var(--el-text-color-secondary)}.event-filters{display:flex;align-items:center;gap:6px}.event-filters .el-input{width:180px}.event-filters .el-select{width:110px}
.history-business-context{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:6px 10px;border:1px solid var(--el-border-color-lighter);border-radius:6px;color:var(--el-text-color-secondary);font-size:12px}.history-business-context span+span{padding-left:8px;border-left:1px solid var(--el-border-color-lighter)}.mr-session-select{width:280px}
</style>
