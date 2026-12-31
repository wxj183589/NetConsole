<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { qualityWindow } from './vehicleQualityWindow'
import { wmeshEventPosition } from './nativeWmeshHistory'
import { nativeVehicleHistoryTimelineResult } from '../../adapters/historyV2NativeVehicle'
import { getNativeVehicleHistory, type NativeVehicleHistoryCursor, type NativeVehicleHistoryItem, type NativeVehicleHistoryPage } from '../../api/v2NativeVehicleHistory'
import { getV2QuickPingHistoryRawEvidence } from '../../api/v2CollectionHistory'
import { vehicleHeartbeatRawReplay } from './vehicleHeartbeatRawReplay'
import { getRailBaseData, type RailBaseData } from '../../api/v2RailBaseData'
import {
  cancelNativeVehicleQualityExport, listNativeVehicleQualityExports, submitNativeVehicleQualityExport,
  vehicleQualityExportBindingId, type NativeVehicleQualityExport, type NativeVehicleQualityExportRecord,
} from '../../api/v2VehicleQualityExports'
import { retryArtifactSave, submitExportAfterDestinationSelected, useUserSelectedExport } from '../../composables/useUserSelectedExport'
import { downloadBackendResource } from '../../platform/runtime'
import { exportDefinition } from '../../platform/exportActionRegistry'
import { getCrossSourceVehicleQuality, type CrossSourceVehicleQualityPage } from '../../api/v2CrossSourceVehicleQuality'
import NcStatusTag from '../../components/NcStatusTag.vue'

const props = defineProps<{ siteId: string; launchId: string }>()
const dayMillis = 86_400_000
const end = Date.now()
const range = ref<[Date, Date] | null>([new Date(end - dayMillis), new Date(end)])
const kind = ref<'QUICK_PING' | 'HEARTBEAT' | 'CROSS_SOURCE'>('QUICK_PING')
const assignmentId = ref('')
const catalog = shallowRef<RailBaseData | null>(null)
const page = shallowRef<NativeVehicleHistoryPage | null>(null)
const compositePage = shallowRef<CrossSourceVehicleQualityPage | null>(null)
const pageNumber = ref(0)
const report = shallowRef<ReturnType<ReturnType<typeof qualityWindow>['finish']>>()
const scanned = ref(0)
const loadingCatalog = ref(false)
const loadingPage = ref(false)
const error = ref('')
let catalogRequest: AbortController | undefined
let pageRequest: AbortController | undefined
let rawRequest: AbortController | undefined
const rawPreview = shallowRef<{ item: NativeVehicleHistoryItem; state: 'loading' | 'ready' | 'failed'; text?: string }>()
const rawPanel = ref<HTMLElement>()
const action = 'rail.native_vehicle_quality_xlsx'
const reportName = '车辆通信质量报告.xlsx'
const exportSaving = ref(false)
const exportError = ref('')
const exportTasks = shallowRef<NativeVehicleQualityExportRecord[]>()
const exportCursor = ref<string>()
const { pending } = useUserSelectedExport()
const activeExport = computed(() => pending.value.filter(binding => binding.action === action
  && binding.context.siteId === props.siteId && binding.context.launchId === props.launchId).at(-1))
const currentScope = () => ({ siteId: props.siteId, launchId: props.launchId })
const isCurrentScope = (scope: ReturnType<typeof currentScope>) => scope.siteId === props.siteId && scope.launchId === props.launchId
const exportStatus = {
  task_running: '正在生成报告', artifact_ready: '报告已生成', saving: '正在保存报告', saved: '报告已保存',
  save_failed: '保存失败', browser_started: '已发起浏览器下载', task_failed: '报告生成失败', task_cancelled: '报告已取消',
}
const historyStatus: Record<NativeVehicleQualityExport['status'], string> = {
  ADMITTED: '等待生成', RUNNING: '正在生成', CANCEL_REQUESTED: '正在取消', COMPLETED: '已生成',
  FAILED: '生成失败', CANCELLED: '已取消', DRAIN_UNCONFIRMED: '生成进程退出未确认',
}

const assignments = computed(() => catalog.value?.vehicle_assignments ?? [])
const assignment = computed(() => assignments.value.find(row => String(row.assignment_id) === assignmentId.value))
const compositeSummaryRows = computed(() => compositePage.value
  ? Object.entries(compositePage.value.stats ?? {}).map(([source, row]) => ({
    source, ...row, status: compositePage.value?.source_status[source]?.state ?? row.status,
    positionEvidence: `${row.position_evidence.matched} / ${row.position_evidence.ambiguous} / ${row.position_evidence.unknown}`,
  })) : [])
const compositeEventRows = computed(() => compositePage.value
  ? compositePage.value.events.map(event => {
    const position = wmeshEventPosition(event.details?.position_evidence)
    return {
      ...event,
      raw: event.raw_reference ? '可追溯' : '—',
      position: position?.status ?? 'UNKNOWN',
      reportedPosition: position?.location ?? '—',
      reportedPositionTime: position?.eventTime ?? '—',
      reportedPositionMacPeriod: position?.macPeriod ?? '—',
      positionReason: position?.reason ?? '缺少事件时刻 Radio/BSSID 与 AP 身份有效期证据',
    }
  }) : [])
const ambiguous = computed(() => page.value?.items.filter(item => item.vehicle_location.status === 'AMBIGUOUS').length ?? 0)
const unassigned = computed(() => page.value?.items.filter(item => item.vehicle_location.status === 'UNASSIGNED').length ?? 0)
const sources = [
  { id: 'NATIVE_CAPTURE', label: '本机采集' },
  { id: 'MACHINE_RETURN', label: '其他电脑回传' },
]
const summaryColumns = [
  { key: 'label', label: '采集来源', minWidth: 140 },
  { key: 'count', label: '窗口匹配探测数', width: 130 },
  { key: 'replies', label: '回复次数', width: 100 },
  { key: 'noReplies', label: '未回复次数', width: 105 },
  { key: 'lossRate', label: '未回复率', width: 100 },
  { key: 'rttCount', label: 'RTT 样本数', width: 110 },
  { key: 'averageRtt', label: '平均 RTT', width: 110 },
  { key: 'p95Rtt', label: 'P95 RTT', width: 110 },
  { key: 'coveredMinutes', label: '有探测的 UTC 分钟', width: 145 },
  { key: 'firstReceived', label: '首条探测 UTC', minWidth: 210 },
  { key: 'lastReceived', label: '末条探测 UTC', minWidth: 210 },
]
const observationColumns = [
  { key: 'received', label: '接收时间 UTC', minWidth: 210 },
  { key: 'source', label: '采集来源', minWidth: 220 },
  { key: 'vehicle', label: '车辆归属', minWidth: 115 },
  { key: 'outcome', label: '探测结果', width: 100 },
  { key: 'rtt', label: 'RTT', width: 105 },
  { key: 'taskId', label: '任务 ID', minWidth: 120 },
  { key: 'sequence', label: '序号', minWidth: 100 },
  { key: 'raw', label: '原始证据', width: 125 },
]

type CrossStatusPresentation = { status: string; label: string }

const crossStatusLabels: Record<string, string> = {
  AVAILABLE: '可用', UNAVAILABLE: '不可用', MATCHED: '已核证', AMBIGUOUS: '有冲突',
  UNKNOWN: '未确认', UNLOCATED: '未定位', UNASSIGNED: '未归属',
  OBSERVED: '已观测', REPLY: '已回复', NO_REPLY: '未回复', PARSED: '已解析',
  RUNNING: '运行中', FAILED: '失败', ERROR: '错误',
}

const crossStatusTypes: Record<string, string> = {
  AVAILABLE: 'ONLINE', UNAVAILABLE: 'FAILED', MATCHED: 'COMPLETED', AMBIGUOUS: 'WARNING',
  UNKNOWN: 'UNKNOWN', UNLOCATED: 'WARNING', UNASSIGNED: 'WARNING',
  OBSERVED: 'COMPLETED', REPLY: 'COMPLETED', NO_REPLY: 'FAILED', PARSED: 'COMPLETED',
  RUNNING: 'RUNNING', FAILED: 'FAILED', ERROR: 'FAILED',
}

function crossStatusPresentation(value: unknown, fallback = '未确认'): CrossStatusPresentation {
  const key = String(value ?? '').trim().toUpperCase()
  return { status: crossStatusTypes[key] ?? 'UNKNOWN', label: crossStatusLabels[key] ?? (key || fallback) }
}

function observationKey(item: NativeVehicleHistoryItem): string {
  const raw = item.raw_ref
  return [item.received_utc, raw.kind, raw.task_id, raw.collection_id, raw.sequence, raw.receipt_sha256].join(':')
}
const observations = computed(() => (page.value?.items ?? []).flatMap(item => {
  const { fact, raw_ref: raw, vehicle_location: location } = item
  if (!('rtt_ms' in fact)) return []
  const replied = fact.outcome === 'REPLY'
  const source = sources.find(entry => entry.id === fact.origin)?.label ?? fact.origin
  const vehicle = location.status === 'AMBIGUOUS' ? '归属冲突'
    : location.status === 'UNASSIGNED' ? '未归属' : location.fleet_code || String(location.vehicle_id)
  return [{
    id: observationKey(item),
    received: item.received_utc, source: `${source} · Source ${item.source_id} · Generation ${item.generation_id}`,
    vehicle, outcome: replied ? '回复' : '未回复',
    rtt: replied && fact.rtt_ms !== null && fact.rtt_ms >= 0 ? `${fact.rtt_ms} ms` : '—',
    taskId: String(raw.task_id), sequence: String(raw.sequence), canReplay: fact.origin === 'NATIVE_CAPTURE',
  }]
}))

function closeRaw(): void {
  rawRequest?.abort()
  rawRequest = undefined
  rawPreview.value = undefined
}

async function readRaw(id: string): Promise<void> {
  const visiblePage = page.value
  if (loadingPage.value || !visiblePage) return
  const item = visiblePage.items.find(row => observationKey(row) === id)
  if (!item || item.fact.origin !== 'NATIVE_CAPTURE') return
  closeRaw()
  const request = new AbortController()
  rawRequest = request
  rawPreview.value = { item, state: 'loading' }
  const scope = currentScope()
  const { raw_ref: raw, fact } = item
  const readHeartbeatRaw = vehicleHeartbeatRawReplay(scope, visiblePage, item)
  try {
    let bytes: Uint8Array
    if (fact.kind === 'QUICK_PING') {
      bytes = await getV2QuickPingHistoryRawEvidence(scope, {
        task_id: String(raw.task_id), collection_id: String(raw.collection_id), sequence: raw.sequence,
        capture_launch_id: raw.capture_launch_id, receipt_sha256: raw.receipt_sha256,
      }, request.signal)
    } else if (readHeartbeatRaw) {
      bytes = await readHeartbeatRaw(request.signal)
    } else {
      throw new Error('该探测缺少可回放的原始证据。')
    }
    if (request.signal.aborted) return
    rawPreview.value = { item, state: 'ready', text: new TextDecoder('utf-8', { fatal: true }).decode(bytes) }
  } catch (cause) {
    if (!request.signal.aborted) {
      rawPreview.value = { item, state: 'failed', text: cause instanceof Error ? cause.message : 'Raw 证据读取失败。' }
    }
  } finally {
    if (rawRequest === request) rawRequest = undefined
  }
}

function resetPage(): void {
  closeRaw()
  pageRequest?.abort()
  pageRequest = undefined
  page.value = null
  compositePage.value = null
  report.value = undefined
  scanned.value = 0
  pageNumber.value = 0
  loadingPage.value = false
  error.value = ''
}

async function loadCatalog(): Promise<void> {
  catalogRequest?.abort()
  catalogRequest = undefined
  loadingCatalog.value = false
  resetPage()
  catalog.value = null
  assignmentId.value = ''
  const scope = { siteId: props.siteId, launchId: props.launchId }
  if (!scope.siteId || !scope.launchId) return
  const request = new AbortController()
  catalogRequest = request
  loadingCatalog.value = true
  try {
    const result = await getRailBaseData(scope, request.signal)
    if (request.signal.aborted) return
    if (String(result.site_id) !== scope.siteId || result.launch_id !== scope.launchId) {
      throw new Error('车辆地址目录与当前局点运行身份不一致。')
    }
    catalog.value = result
    assignmentId.value = String(result.vehicle_assignments[0]?.assignment_id ?? '')
  } catch (cause) {
    if (!request.signal.aborted) error.value = cause instanceof Error ? cause.message : '车辆地址目录读取失败。'
  } finally {
    if (catalogRequest === request) {
      catalogRequest = undefined
      loadingCatalog.value = false
    }
  }
}

function receiveWindow(target: RailBaseData['vehicle_assignments'][number]):
  { error: string } | { from: Date; before: Date; effectiveFrom: string; effectiveBefore: string } {
  const [from, before] = range.value ?? []
  const duration = (before?.getTime() ?? NaN) - (from?.getTime() ?? NaN)
  if (!from || !before || !Number.isFinite(duration) || duration <= 0 || duration > 31 * dayMillis) {
    return { error: '请选择不超过 31 天且开始早于结束的接收时间。' }
  }
  const assignmentFrom = Date.parse(target.effective_from)
  const assignmentBefore = target.effective_until === null ? Infinity : Date.parse(target.effective_until)
  if (!Number.isFinite(assignmentFrom) || !(assignmentBefore > assignmentFrom)) {
    return { error: '车辆地址分配的有效时段不可用，请重新选择。' }
  }
  const effectiveFrom = Math.max(from.getTime(), assignmentFrom)
  const effectiveBefore = Math.min(before.getTime(), assignmentBefore)
  if (effectiveFrom >= effectiveBefore) {
    return { error: '所选接收时间与车辆地址分配的有效时段没有交集。' }
  }
  return { from, before, effectiveFrom: new Date(effectiveFrom).toISOString(),
    effectiveBefore: new Date(effectiveBefore).toISOString() }
}

async function loadPage(cursor?: NativeVehicleHistoryCursor, first = false): Promise<void> {
  const target = assignment.value
  if (!target || loadingPage.value) return
  const selection = receiveWindow(target)
  if ('error' in selection) {
    error.value = selection.error
    return
  }
  const { from, before } = selection
  if (kind.value === 'CROSS_SOURCE') {
    if (cursor || first) return
    const request = new AbortController()
    pageRequest = request
    loadingPage.value = true
    error.value = ''
    try {
      const result = await getCrossSourceVehicleQuality({
        siteId: props.siteId, launchId: props.launchId, vehicleId: String(target.vehicle_id),
        assignmentId: String(target.assignment_id), receivedFrom: from.toISOString(),
        receivedBefore: before.toISOString(), limit: 32, includeStats: true,
      }, request.signal)
      if (!request.signal.aborted) compositePage.value = result
    } catch (cause) {
      if (!request.signal.aborted) error.value = cause instanceof Error ? cause.message : '跨来源车辆通信质量读取失败。'
    } finally {
      if (pageRequest === request) {
        pageRequest = undefined
        loadingPage.value = false
      }
    }
    return
  }
  const scan = !cursor && !first
  if (scan) resetPage()
  else closeRaw()
  const query = { siteId: props.siteId, launchId: props.launchId, vehicleId: String(target.vehicle_id),
    assignmentId: String(target.assignment_id), kind: kind.value, receivedFrom: from.toISOString(),
    receivedBefore: before.toISOString(), cursor, limit: 32 }
  const request = new AbortController()
  pageRequest = request
  loadingPage.value = true
  error.value = ''
  try {
    const aggregate = qualityWindow(selection.effectiveFrom, selection.effectiveBefore)
    let initial: NativeVehicleHistoryPage | undefined
    do {
      const result = await getNativeVehicleHistory({ ...query }, request.signal)
      if (request.signal.aborted) return
      nativeVehicleHistoryTimelineResult(result, query)
      initial ??= result
      if (result.received_from !== selection.effectiveFrom || result.received_before !== selection.effectiveBefore
        || result.items.some(item => String(item.device_id) !== String(target.device_id)
          || String(item.address_id) !== String(target.address_id) || item.role !== target.role
          || !sources.some(source => source.id === item.fact.origin))) {
        throw new Error('车辆探测证据与选择的设备、地址、角色、窗口或已知来源不一致。')
      }
      if (!scan) break
      aggregate.add(result)
      scanned.value += result.items.length
      query.cursor = result.next_cursor ?? undefined
    } while (query.cursor)
    if (scan) report.value = aggregate.finish()
    page.value = initial
    pageNumber.value = cursor ? pageNumber.value + 1 : 1
  } catch (cause) {
    if (!request.signal.aborted) error.value = cause instanceof Error ? cause.message : '车辆探测证据读取失败。'
  } finally {
    if (pageRequest === request) {
      pageRequest = undefined
      loadingPage.value = false
    }
  }
}

async function loadCompositePage(after?: string): Promise<void> {
  const target = assignment.value
  const selection = target && receiveWindow(target)
  if (!target || !selection || 'error' in selection || loadingPage.value) return
  const request = new AbortController()
  pageRequest = request
  loadingPage.value = true
  error.value = ''
  try {
    const result = await getCrossSourceVehicleQuality({
      siteId: props.siteId, launchId: props.launchId, vehicleId: String(target.vehicle_id),
      assignmentId: String(target.assignment_id), receivedFrom: selection.from.toISOString(),
      receivedBefore: selection.before.toISOString(), limit: 32, cursor: after, includeStats: false,
    }, request.signal)
    if (!request.signal.aborted) {
      compositePage.value = after && compositePage.value
        ? {
          ...result,
          stats: result.stats ?? compositePage.value.stats,
          stats_complete: result.stats_complete || compositePage.value.stats_complete,
          events: [...compositePage.value.events, ...result.events],
        }
        : result
    }
  } catch (cause) {
    if (!request.signal.aborted) error.value = cause instanceof Error ? cause.message : '跨来源车辆通信质量翻页失败。'
  } finally {
    if (pageRequest === request) {
      pageRequest = undefined
      loadingPage.value = false
    }
  }
}

function milliseconds(value: number | null): string {
  return value === null ? '—' : `${value.toFixed(1)} ms`
}

async function startQualityExport(): Promise<void> {
  const target = assignment.value
  if (!target || exportSaving.value) return
  const selection = receiveWindow(target)
  if ('error' in selection) {
    exportError.value = selection.error
    return
  }
  const { from, before } = selection
  const scope = currentScope()
  const selectedKind = kind.value
  exportSaving.value = true
  exportError.value = ''
  try {
    await submitExportAfterDestinationSelected({
      action, suggestedName: reportName, context: scope,
      submit: () => {
        if (!isCurrentScope(scope)) throw new Error('局点或运行身份已变化，请重新选择。')
        return submitNativeVehicleQualityExport(scope, target, selectedKind, from, before)
      },
      taskId: task => vehicleQualityExportBindingId(scope, task.task_id),
    })
  } catch (cause) {
    if (isCurrentScope(scope)) exportError.value = cause instanceof Error ? cause.message : '车辆探测报告提交失败。'
  } finally {
    exportSaving.value = false
  }
}

async function cancelQualityExport(): Promise<void> {
  const task = activeExport.value
  if (!task || task.state !== 'task_running') return
  try {
    await cancelNativeVehicleQualityExport(currentScope(), task.taskId.split('-').at(-1) || '')
  } catch (cause) {
    exportError.value = cause instanceof Error ? cause.message : '取消车辆探测报告失败。'
  }
}

async function retryQualityExport(): Promise<void> {
  const task = activeExport.value
  if (!task || exportSaving.value) return
  exportSaving.value = true
  exportError.value = ''
  try {
    await retryArtifactSave(task.taskId)
  } catch (cause) {
    exportError.value = cause instanceof Error ? cause.message : '重新保存车辆探测报告失败。'
  } finally {
    exportSaving.value = false
  }
}

async function loadQualityExports(cursor?: string): Promise<void> {
  const scope = currentScope()
  exportError.value = ''
  try {
    const result = await listNativeVehicleQualityExports(scope, cursor)
    if (isCurrentScope(scope)) {
      exportTasks.value = result.items
      exportCursor.value = result.cursor ?? undefined
    }
  } catch (cause) {
    if (isCurrentScope(scope)) exportError.value = cause instanceof Error ? cause.message : '车辆探测报告记录读取失败。'
  }
}

async function saveHistoryExport(task: NativeVehicleQualityExport): Promise<void> {
  const artifact = task.artifact_download
  const scope = currentScope()
  if (!artifact || task.site_id !== scope.siteId || task.launch_id !== scope.launchId) return
  exportSaving.value = true
  exportError.value = ''
  try {
    const result = await downloadBackendResource({
      apiPath: artifact.api_path, query: artifact.query, suggestedName: artifact.display_name,
      filters: exportDefinition(action).filters, expectedSizeBytes: artifact.size_bytes, expectedSha256: artifact.sha256,
    })
    if (result.status === 'failed') exportError.value = result.error || '车辆探测报告另存失败。'
  } catch (cause) {
    if (isCurrentScope(scope)) exportError.value = cause instanceof Error ? cause.message : '车辆探测报告另存失败。'
  } finally {
    exportSaving.value = false
  }
}

watch([assignmentId, kind, range], resetPage, { flush: 'sync' })
watch(() => rawPreview.value?.item, item => { if (item) rawPanel.value?.focus() }, { flush: 'post' })
watch(() => [props.siteId, props.launchId], () => {
  exportTasks.value = undefined
  exportCursor.value = undefined
  exportError.value = ''
  void loadCatalog()
}, { immediate: true, flush: 'sync' })
onBeforeUnmount(() => { catalogRequest?.abort(); pageRequest?.abort(); closeRaw() })
</script>

<template>
  <section class="vehicle-quality" aria-label="车辆通信质量历史">
    <form class="query" @submit.prevent="loadPage()">
      <el-select v-model="assignmentId" aria-label="车辆与 MR 地址分配" placeholder="选择车辆与 MR 地址分配" :disabled="!assignments.length">
        <el-option v-for="item in assignments" :key="item.assignment_id" :value="String(item.assignment_id)"
          :label="`${item.fleet_code} · ${item.device_name} · ${item.address} · ${item.role} · #${item.assignment_id}`" />
      </el-select>
      <el-select v-model="kind" aria-label="探测类型">
        <el-option label="Quick Ping" value="QUICK_PING" />
        <el-option label="Heartbeat" value="HEARTBEAT" />
        <el-option label="综合车辆通信质量" value="CROSS_SOURCE" />
      </el-select>
      <el-date-picker v-model="range" type="datetimerange" range-separator="至" start-placeholder="接收时间起点" end-placeholder="接收时间终点（不含）" />
      <el-button native-type="submit" type="primary" :loading="loadingPage" :disabled="!assignment">查询</el-button>
      <el-button :loading="exportSaving" :disabled="!assignment || ['task_running', 'saving', 'artifact_ready'].includes(activeExport?.state ?? '')"
        @click="startQualityExport">导出 XLSX</el-button>
      <el-button @click="loadQualityExports()">导出记录</el-button>
    </form>
    <p v-if="activeExport" role="status">
      {{ exportStatus[activeExport.state] }}{{ activeExport.error ? ' · ' + activeExport.error : '' }}
      <el-button v-if="activeExport.state === 'task_running'" @click="cancelQualityExport">取消生成</el-button>
      <el-button v-if="activeExport.state === 'save_failed'" :disabled="exportSaving" @click="retryQualityExport">重新选择保存位置</el-button>
    </p>
    <el-alert v-if="exportError" :title="exportError" type="error" :closable="false" />
    <section v-if="exportTasks" aria-label="车辆探测报告导出记录">
      <p v-if="!exportTasks.length" role="status">暂无车辆探测报告导出记录</p>
      <ul v-else>
        <li v-for="task in exportTasks" :key="task.task_id">
          任务 {{ task.task_id }} · {{ historyStatus[task.status] }}
          <el-button v-if="task.artifact_download" :disabled="exportSaving" @click="saveHistoryExport(task)">另存原报告</el-button>
          <p>车辆 #{{ task.selection.vehicle_id }} · 地址分配 #{{ task.selection.assignment_id }} ·
            {{ task.selection.kind === 'QUICK_PING' ? 'Quick Ping' : task.selection.kind === 'HEARTBEAT' ? 'Heartbeat' : '综合车辆通信质量' }}</p>
          <p>请求接收时间 UTC {{ task.selection.received_from }} 至 {{ task.selection.received_before }}（不含结束）</p>
          <template v-if="task.artifact_evidence">
            <p v-if="task.artifact_evidence.received_from !== task.selection.received_from
              || task.artifact_evidence.received_before !== task.selection.received_before">
              实际接收时间 UTC {{ task.artifact_evidence.received_from }} 至 {{ task.artifact_evidence.received_before }}（不含结束）
              · 已核验观测 {{ task.artifact_evidence.observation_count }} 条
            </p>
            <p v-else>实际接收时间同请求范围 · 已核验观测 {{ task.artifact_evidence.observation_count }} 条</p>
          </template>
          <p v-else-if="task.status === 'COMPLETED'">实际接收时间与观测数未知</p>
        </li>
      </ul>
      <el-button v-if="exportCursor" @click="loadQualityExports(exportCursor)">更早的记录</el-button>
    </section>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <p v-if="loadingCatalog" role="status">正在读取车辆地址目录</p>
    <p v-else-if="catalog && !assignments.length" role="status">当前没有已登记的车辆 MR 地址分配。</p>
    <p v-if="loadingPage" role="status">正在核验车辆历史，窗口已读取 {{ scanned }} 条。
      <el-button @click="pageRequest?.abort(); loadingPage = false">取消读取</el-button>
    </p>
    <template v-if="page && report">
      <p class="scope">接收时间 UTC {{ page.received_from }} 至 {{ page.received_before }}（不含结束）</p>
      <p>完整窗口核验证据 {{ report.total }} 条 · 归属冲突 {{ report.ambiguous }} 条 · 未归属 {{ report.unassigned }} 条。仅统计明确归属的样本，缺失记录不计为未回复。</p>
      <p>有明确归属探测的 UTC 分钟 {{ report.coveredMinutes }} / {{ report.windowMinutes }}。同一分钟内多次探测计为 1 分钟。</p>
      <NcDataTable v-if="report.summaries.length" table-id="vehicle-probe-quality-history" route-key="vehicle-history"
        :data="report.summaries" :columns="summaryColumns" row-key="id" :show-column-settings="false" compact>
        <template #cell-lossRate="{ row }">{{ (row.lossRate * 100).toFixed(1) }}%</template>
        <template #cell-averageRtt="{ row }">{{ milliseconds(row.averageRtt) }}</template>
        <template #cell-p95Rtt="{ row }">{{ milliseconds(row.p95Rtt) }}</template>
      </NcDataTable>
      <p v-else>所选窗口没有归属明确的探测样本。</p>
      <p role="status">第 {{ pageNumber }} 页 · 本页核验证据 {{ page.items.length }} 条 · 归属冲突 {{ ambiguous }} 条 · 未归属 {{ unassigned }} 条</p>
      <NcDataTable v-if="observations.length" table-id="vehicle-probe-quality-observations" route-key="vehicle-history"
        aria-label="本页探测明细" :data="observations" :columns="observationColumns" row-key="id" compact>
        <template #cell-raw="{ row }">
          <el-button v-if="row.canReplay" link type="primary" :disabled="loadingPage"
            :aria-label="'回放任务 ' + row.taskId + ' 序号 ' + row.sequence + ' 的 Raw'"
            :aria-expanded="rawPreview ? observationKey(rawPreview.item) === row.id : false" @click="readRaw(row.id)">回放 Raw</el-button>
          <span v-else>—</span>
        </template>
      </NcDataTable>
      <section v-if="rawPreview" ref="rawPanel" aria-label="车辆探测 Raw" tabindex="-1">
        <p>{{ rawPreview.item.fact.kind === 'QUICK_PING' ? 'Quick Ping' : 'Heartbeat' }} ·
          {{ rawPreview.item.received_utc }} · 任务 {{ rawPreview.item.raw_ref.task_id }} · 序号 {{ rawPreview.item.raw_ref.sequence }}
          <el-button link @click="closeRaw">关闭</el-button>
        </p>
        <p v-if="rawPreview.state === 'loading'" role="status">正在读取并核验 Raw…</p>
        <el-alert v-else-if="rawPreview.state === 'failed'" :title="rawPreview.text" type="error" :closable="false" />
        <pre v-else class="raw-payload" tabindex="0">{{ rawPreview.text }}</pre>
      </section>
      <nav class="pages" aria-label="车辆质量历史分页">
        <el-button v-if="pageNumber > 1" :disabled="loadingPage" @click="loadPage(undefined, true)">返回第一页</el-button>
        <el-button v-if="page.next_cursor" :loading="loadingPage" @click="loadPage(page.next_cursor)">下一页</el-button>
      </nav>
    </template>
    <template v-if="compositePage">
      <p class="scope">跨来源时间窗口 UTC {{ compositePage.received_from }} 至 {{ compositePage.received_before }}（不含结束）</p>
      <p>服务端按完整时间范围统计；页面只加载当前有界时间轴页。各来源保留独立分母，不生成综合评分。</p>
      <el-alert v-for="(status, source) in compositePage.source_status" :key="source"
        v-show="status.state === 'UNAVAILABLE'" :title="source + '：不可用' + (status.reason ? ' · ' + status.reason : '')"
        type="warning" :closable="false" />
      <NcDataTable table-id="vehicle-cross-source-quality-summary" route-key="vehicle-history"
        :data="compositeSummaryRows" :columns="[
          { key: 'source', label: '来源', width: 130 }, { key: 'status', label: '状态', width: 110 },
          { key: 'count', label: '事件数', width: 90 }, { key: 'valid_observations', label: '有效观测', width: 100 },
          { key: 'replies', label: '回复', width: 80 }, { key: 'no_replies', label: '未回复', width: 90 },
          { key: 'unknown', label: '未知', width: 80 }, { key: 'coverage_minutes', label: '覆盖分钟', width: 100 },
          { key: 'rtt_avg_ms', label: '平均 RTT', width: 100 }, { key: 'rtt_p95_ms', label: 'P95 RTT', width: 100 },
          { key: 'positionEvidence', label: '位置证据（已核证/冲突/未知）', width: 190 },
        ]" row-key="source" compact>
        <template #cell-status="{ row }">
          <NcStatusTag :status="crossStatusPresentation(row.status).status" :label="crossStatusPresentation(row.status).label" />
        </template>
      </NcDataTable>
      <NcDataTable v-if="compositeEventRows.length" table-id="vehicle-cross-source-quality-events" route-key="vehicle-history"
        :data="compositeEventRows" :columns="[
          { key: 'timestamp', label: '事件时间 UTC', minWidth: 210 }, { key: 'source', label: '来源', width: 130 },
          { key: 'event_type', label: '事件类型', minWidth: 170 }, { key: 'state', label: '状态', width: 120 },
          { key: 'outcome', label: '结果', width: 110 }, { key: 'rtt_ms', label: 'RTT', width: 90 },
          { key: 'position', label: '位置状态', width: 110 }, { key: 'reportedPosition', label: '实际位置', minWidth: 255 },
          { key: 'reportedPositionTime', label: '报告事件时间 UTC', minWidth: 245 },
          { key: 'positionReason', label: '位置证据说明', minWidth: 300 },
          { key: 'reportedPositionMacPeriod', label: 'MAC 有效期 ID', width: 145 },
          { key: 'raw', label: '原始证据', width: 100 },
        ]" row-key="event_id" compact>
        <template #cell-state="{ row }">
          <NcStatusTag :status="crossStatusPresentation(row.state).status" :label="crossStatusPresentation(row.state).label" />
        </template>
        <template #cell-outcome="{ row }">
          <NcStatusTag :status="crossStatusPresentation(row.outcome).status" :label="crossStatusPresentation(row.outcome).label" />
        </template>
        <template #cell-position="{ row }">
          <NcStatusTag :status="crossStatusPresentation(row.position).status" :label="crossStatusPresentation(row.position).label" />
        </template>
      </NcDataTable>
      <p v-else>所选窗口没有已核证跨来源事件。</p>
      <nav class="pages" aria-label="跨来源车辆通信质量分页">
        <el-button v-if="compositePage.next_cursor" :loading="loadingPage"
          @click="loadCompositePage(compositePage.next_cursor)">下一页</el-button>
      </nav>
    </template>
  </section>
</template>

<style scoped>
.vehicle-quality{display:flex;min-width:0;flex-direction:column;gap:10px}
.query,.pages{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.query .el-select:first-child{width:min(100%,480px)}
.query .el-select{width:140px}
.query .el-date-editor{min-width:330px}
.scope{color:var(--el-text-color-secondary)}
.raw-payload{max-height:18rem;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere}
.vehicle-quality p{margin:0}
</style>
