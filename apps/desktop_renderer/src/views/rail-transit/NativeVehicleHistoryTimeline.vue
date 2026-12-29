<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import {
  getNativeVehicleHistory, getVehicleOnlineMrRounds, type NativeVehicleHistoryCursor, type NativeVehicleHistoryKind,
  type VehicleOnlineMrRound, type VehicleOnlineMrRoundCursor, type VehicleOnlineMrRoundPage,
} from '../../api/v2NativeVehicleHistory'
import { getV2PersistedTaskRawEvidence, getV2QuickPingHistoryRawEvidence } from '../../api/v2CollectionHistory'
import { vehicleHeartbeatRawReplay } from './vehicleHeartbeatRawReplay'
import { getNativeMrArchiveRawEvidence, nativeMrArchiveRawDownloadRequest, type NativeMrArchiveRawTarget } from '../../api/v2NativeMrHistory'
import { downloadBackendResource } from '../../platform/runtime'
import { decodeV2HistoryRawText } from '../../api/v2HistoryRawText'
import { getRailBaseData, type RailBaseData } from '../../api/v2RailBaseData'
import HistoryV2TimeNavigator from '../../components/charts/HistoryV2TimeNavigator.vue'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { HistoryV2Viewport } from '../../types/historyV2'
import { nativeVehicleHistoryTimelineResult, type NativeVehicleHistoryTimelineEvent } from '../../adapters/historyV2NativeVehicle'

const props = defineProps<{ siteId: string; launchId: string }>()
type VehicleTimelineEvent = Omit<NativeVehicleHistoryTimelineEvent, 'raw_reference'> & {
  raw_reference?: NativeVehicleHistoryTimelineEvent['raw_reference']
  readHeartbeatRaw?: ReturnType<typeof vehicleHeartbeatRawReplay>
}
type VehicleTimelineCursor = NativeVehicleHistoryCursor | VehicleOnlineMrRoundCursor
const catalog = ref<RailBaseData | null>(null)
const assignmentId = ref('')
const kind = ref<NativeVehicleHistoryKind | 'ONLINE_MR_ROUNDS'>('QUICK_PING')
const range = ref<[Date, Date] | null>([new Date(Date.now() - 86_400_000), new Date()])
const eventPages = ref<VehicleTimelineEvent[][]>([])
const markerPageIndex = ref(0)
const cursor = ref<VehicleTimelineCursor | null>(null)
const selectedEventId = ref('')
const switchDetailsOpen = ref(false)
const loading = ref(false)
const loadingMore = ref(false)
const catalogError = ref('')
const pageError = ref('')
const rawOpen = ref(false)
const rawLoading = ref(false)
const rawText = ref('')
const rawError = ref('')
const verifiedMrDownload = shallowRef<Parameters<typeof downloadBackendResource>[0]>()
const rawSaving = ref(false)
const rawSaveNotice = ref('')
const rawSaveError = ref('')
let catalogRequest: AbortController | null = null
let pageRequest: AbortController | null = null
let rawRequest: AbortController | null = null

const assignments = computed(() => catalog.value?.vehicle_assignments ?? [])
const roundMode = computed(() => kind.value === 'ONLINE_MR_ROUNDS')
const selectedAssignment = computed(() => assignments.value.find(row => String(row.assignment_id) === assignmentId.value))
const events = computed(() => eventPages.value.flat())
const markerEvents = computed(() => eventPages.value[markerPageIndex.value] ?? [])
const markerTime = computed(() => markerEvents.value.find(row => row.event_id === selectedEventId.value)?.timestamp)
const selectedEvent = computed(() => events.value.find(row => row.event_id === selectedEventId.value) ?? null)
const selectedReference = computed(() => selectedEvent.value?.raw_reference)
const roundOutcomes = { OBSERVED: '已观察', RAW_ONLY: '仅 Raw', FAILED: '失败', CANCELLED: '已取消' }
const onlineMrSessionStates = {
  RUNNING: '运行中', STOPPED: '已停止', PARTIAL: '部分完成', FAILED: '失败', DRAIN_UNCONFIRMED: '停止待确认',
  ROUND_LIMIT: '达到轮次上限', INTERRUPTED: '已中断',
}
const switchColumns = [
  { key: 'ordinal', label: '序号', width: 65 },
  { key: 'reported_switched_at', label: '设备报告时间（无年份/时区）', minWidth: 205 },
  { key: 'peer_name', label: '对端名称', minWidth: 130 },
  { key: 'peer_mac', label: '对端 MAC', minWidth: 145 },
  { key: 'reported_role', label: '报告角色', minWidth: 100 },
  { key: 'reported_reason', label: '报告原因', minWidth: 125 },
  { key: 'in_rssi', label: 'In RSSI', width: 85 },
  { key: 'out_rssi', label: 'Out RSSI', width: 90 },
  { key: 'reported_active_time', label: '报告持续时间', minWidth: 145 },
]
const error = computed(() => catalogError.value || pageError.value)
const viewport = computed<HistoryV2Viewport | null>(() => {
  const [start, end] = range.value || []
  return start && end ? { start_time: start.toISOString(), end_time: end.toISOString() } : null
})

function assignmentLabel(item: RailBaseData['vehicle_assignments'][number]): string {
  const endpoint = item.role === 'PRIMARY' ? '主用' : '备用'
  const effectivePeriod = item.effective_until
    ? item.effective_from + ' 至 ' + item.effective_until
    : item.effective_from + ' 起'
  return [item.fleet_code, item.device_name, item.address, endpoint, effectivePeriod, '#' + item.assignment_id].join(' · ')
}

async function loadCatalog(): Promise<void> {
  catalogRequest?.abort()
  resetQuery()
  const controller = new AbortController()
  catalogRequest = controller
  catalog.value = null
  assignmentId.value = ''
  catalogError.value = ''
  const scope = { siteId: props.siteId, launchId: props.launchId }
  try {
    const result = await getRailBaseData(scope, controller.signal)
    if (controller.signal.aborted) return
    if (String(result.site_id) !== scope.siteId || result.launch_id !== scope.launchId) {
      throw new Error('车辆地址目录与当前局点运行身份不一致。')
    }
    catalog.value = result
    assignmentId.value = result.vehicle_assignments[0] ? String(result.vehicle_assignments[0].assignment_id) : ''
  } catch (cause) {
    if (!controller.signal.aborted) catalogError.value = cause instanceof Error ? cause.message : String(cause)
  } finally {
    if (catalogRequest === controller) catalogRequest = null
  }
}

function onlineMrRoundEvent(row: VehicleOnlineMrRound, page: VehicleOnlineMrRoundPage): VehicleTimelineEvent {
  const admitted = BigInt(row.admitted_ns)
  const timestamp = new Date(Number(admitted / 1_000_000n)).toISOString().replace(/\.\d{3}Z$/, '')
    + '.' + (admitted % 1_000_000_000n).toString().padStart(9, '0') + 'Z'
  const { device_id, address_id, role } = page
  const location = row.vehicle_location
  const assignment = location.status === 'MATCHED' ? location.fleet_code
    : location.status === 'AMBIGUOUS' ? '归属冲突' : '未归属'
  const outcome = row.outcome ? roundOutcomes[row.outcome] : '终态未确认'
  return {
    event_id: ['online-mr-round', row.online_session_id, row.round_number, row.task_id].join(':'),
    timestamp, event_type: 'native_vehicle_online_mr_round', time_semantic: 'event_time',
    label: ['MR 会话 ' + row.online_session_id, '第 ' + row.round_number + ' 轮', outcome,
      '会话' + onlineMrSessionStates[row.session_state], assignment].filter(Boolean).join(' · '),
    severity: row.outcome === 'OBSERVED' ? 'info' : 'warning',
    source_id: [device_id, address_id, role].join('/'),
    details: { device_id: String(device_id), address_id: String(address_id), role,
      task_id: String(row.task_id), collection_id: String(row.session_id), outcome: row.outcome,
      assignment_ids: location.assignment_ids.join(', ') },
    ...(row.raw_receipt_sha256 ? { raw_reference: {
      kind: 'MR_MESH_LINK', task_id: String(row.task_id), collection_id: String(row.session_id),
      receipt_sha256: row.raw_receipt_sha256,
    } } : {}),
  }
}

async function loadPage(after?: VehicleTimelineCursor): Promise<void> {
  const assignment = selectedAssignment.value
  const queryViewport = viewport.value
  if (!assignment || !queryViewport || !props.siteId || !props.launchId) return
  if (after) {
    pageRequest?.abort()
    switchDetailsOpen.value = false
  } else resetQuery()
  const controller = new AbortController()
  pageRequest = controller
  loading.value = !after
  loadingMore.value = !!after
  pageError.value = ''
  const query = {
    siteId: props.siteId,
    launchId: props.launchId,
    vehicleId: String(assignment.vehicle_id),
    assignmentId: String(assignment.assignment_id),
    limit: 32,
  }
  try {
    const selectedKind = kind.value
    let rows: VehicleTimelineEvent[]
    let nextCursor: VehicleTimelineCursor | null
    if (selectedKind === 'ONLINE_MR_ROUNDS') {
      const page = await getVehicleOnlineMrRounds({
        ...query, deviceId: String(assignment.device_id), addressId: String(assignment.address_id), role: assignment.role,
        admittedFrom: queryViewport.start_time, admittedBefore: queryViewport.end_time,
        cursor: after && 'admitted_ns' in after ? after : undefined,
      }, controller.signal)
      if (controller.signal.aborted) return
      rows = page.items.map(row => onlineMrRoundEvent(row, page))
      nextCursor = page.next_cursor
    } else {
      const factsQuery = {
        ...query, kind: selectedKind, receivedFrom: queryViewport.start_time, receivedBefore: queryViewport.end_time,
        cursor: after && !('admitted_ns' in after) ? after : undefined,
      }
      const page = await getNativeVehicleHistory(factsQuery, controller.signal)
      if (controller.signal.aborted) return
      const result = nativeVehicleHistoryTimelineResult(page, factsQuery)
      rows = result.events
      if (selectedKind === 'HEARTBEAT') {
        rows.forEach((event, index) => {
          event.readHeartbeatRaw = vehicleHeartbeatRawReplay(query, page, page.items[index]!)
        })
      }
      nextCursor = page.next_cursor
    }
    if (rows.length) {
      eventPages.value.push(rows)
      markerPageIndex.value = eventPages.value.length - 1
    }
    cursor.value = nextCursor
  } catch (cause) {
    if (!controller.signal.aborted) pageError.value = cause instanceof Error ? cause.message : String(cause)
  } finally {
    if (pageRequest === controller) {
      pageRequest = null
      loading.value = false
      loadingMore.value = false
    }
  }
}

function selectEvent(eventId: string): void {
  if (selectedEventId.value !== eventId) {
    closeRaw()
    switchDetailsOpen.value = false
  }
  selectedEventId.value = eventId
  const pageIndex = eventPages.value.findIndex(page => page.some(row => row.event_id === eventId))
  if (pageIndex >= 0) markerPageIndex.value = pageIndex
}

function toggleSwitchDetails(event: VehicleTimelineEvent): void {
  selectEvent(event.event_id)
  switchDetailsOpen.value = !switchDetailsOpen.value
}

function selectRow(event: VehicleTimelineEvent): void {
  selectEvent(event.event_id)
}

function closeRaw(): void {
  rawRequest?.abort()
  rawRequest = null
  rawOpen.value = false
  rawLoading.value = false
  rawText.value = ''
  rawError.value = ''
  verifiedMrDownload.value = undefined
  rawSaveNotice.value = ''
  rawSaveError.value = ''
}

function dismissRaw(done: () => void): void {
  closeRaw()
  done()
}

function resetQuery(): void {
  pageRequest?.abort()
  pageRequest = null
  loading.value = false
  loadingMore.value = false
  pageError.value = ''
  eventPages.value = []
  markerPageIndex.value = 0
  cursor.value = null
  selectedEventId.value = ''
  switchDetailsOpen.value = false
  closeRaw()
}

async function readRaw(event: VehicleTimelineEvent): Promise<void> {
  const reference = event.raw_reference
  if (!reference || !events.value.includes(event) || (reference.kind === 'HEARTBEAT' && !event.readHeartbeatRaw)) return
  if (selectedEventId.value === event.event_id) closeRaw()
  else selectEvent(event.event_id)
  const controller = new AbortController()
  rawRequest = controller
  rawOpen.value = true
  rawLoading.value = true
  const operation = reference.kind
  const scope = { siteId: props.siteId, launchId: props.launchId }
  try {
    const isMr = operation !== 'QUICK_PING' && operation !== 'HEARTBEAT'
    let payload: Uint8Array
    let mrDownload: Parameters<typeof downloadBackendResource>[0] | undefined
    if (event.readHeartbeatRaw) {
      payload = await event.readHeartbeatRaw(controller.signal)
    } else if (event.event_type === 'native_vehicle_online_mr_round' && event.details?.outcome === 'FAILED') {
      const { task_id, collection_id, receipt_sha256 } = reference
      payload = await getV2PersistedTaskRawEvidence(scope, task_id, collection_id, receipt_sha256, controller.signal)
      mrDownload = {
        apiPath: '/api/v2/integer/tasks/history/' + task_id + '/raw',
        query: { site_id: scope.siteId, requested_launch_id: scope.launchId, session_id: collection_id, receipt_sha256 },
        suggestedName: 'netconsole-v2-mr-mesh-link-' + task_id + '.raw',
        filters: [{ name: 'V2 MR Raw 原始证据', extensions: ['raw'] }],
      }
    } else if (isMr) {
      const { device_id, address_id, role } = event.details ?? {}
      if (typeof device_id !== 'string' || typeof address_id !== 'string' || (role !== 'PRIMARY' && role !== 'BACKUP')) {
        throw new Error('车辆 MR Raw 证据缺少设备、地址或历史角色。')
      }
      const mrTarget: NativeMrArchiveRawTarget = {
        ...scope, deviceId: device_id, addressId: address_id, role, operation,
        taskId: reference.task_id, sessionId: reference.collection_id, receiptSha256: reference.receipt_sha256,
      }
      payload = await getNativeMrArchiveRawEvidence(mrTarget, controller.signal)
      mrDownload = nativeMrArchiveRawDownloadRequest(mrTarget)
    } else {
      payload = await getV2QuickPingHistoryRawEvidence(scope, reference, controller.signal)
    }
    if (controller.signal.aborted) return
    rawText.value = isMr ? decodeV2HistoryRawText(payload) : new TextDecoder('utf-8', { fatal: true }).decode(payload)
    verifiedMrDownload.value = mrDownload
  } catch (cause) {
    if (!controller.signal.aborted) rawError.value = cause instanceof Error ? cause.message : String(cause)
  } finally {
    if (rawRequest === controller) {
      rawRequest = null
      rawLoading.value = false
    }
  }
}

async function saveMrRaw(): Promise<void> {
  const download = verifiedMrDownload.value
  if (!download || rawSaving.value) return
  rawSaving.value = true
  rawSaveNotice.value = ''
  rawSaveError.value = ''
  try {
    const result = await downloadBackendResource(download)
    if (verifiedMrDownload.value !== download) return
    if (result.status === 'saved') rawSaveNotice.value = '已保存原始证据。'
    else if (result.status === 'started') rawSaveNotice.value = '浏览器已开始下载。'
    else if (result.status === 'failed') rawSaveError.value = result.error || '原始证据保存失败，可重试。'
  } catch (cause) {
    if (verifiedMrDownload.value === download) rawSaveError.value = cause instanceof Error ? cause.message : '原始证据保存失败，可重试。'
  } finally {
    rawSaving.value = false
  }
}

watch([assignmentId, kind, range], resetQuery, { flush: 'sync' })
watch(() => [props.siteId, props.launchId], () => { void loadCatalog() }, { immediate: true })
onBeforeUnmount(() => {
  catalogRequest?.abort()
  pageRequest?.abort()
  closeRaw()
})
</script>

<template>
  <section class="native-vehicle-history-timeline" aria-label="车辆通信 History V2 时间线">
    <form class="query" @submit.prevent="loadPage()">
      <el-select v-model="assignmentId" aria-label="车辆与 MR 地址" placeholder="选择车辆与 MR 地址" :disabled="!assignments.length">
        <el-option v-for="item in assignments" :key="item.assignment_id" :label="assignmentLabel(item)" :value="String(item.assignment_id)" />
      </el-select>
      <el-select v-model="kind" aria-label="History Facts 类型">
        <el-option label="Quick Ping" value="QUICK_PING" />
        <el-option label="Heartbeat" value="HEARTBEAT" />
        <el-option label="MR Mesh-Link" value="MR_MESH_LINK" />
        <el-option label="MR 主链路切换记录" value="MR_MESH_SWITCH_HISTORY" />
        <el-option label="MR Channel Busy" value="MR_CHANNEL_BUSY" />
        <el-option label="Online MR 周期轮次" value="ONLINE_MR_ROUNDS" />
      </el-select>
      <el-date-picker v-model="range" type="datetimerange" range-separator="至"
        :start-placeholder="roundMode ? '轮次准入时间起点' : '接收时间起点'" :end-placeholder="roundMode ? '轮次准入时间终点' : '接收时间终点'" />
      <el-button native-type="submit" type="primary" :loading="loading">查询</el-button>
    </form>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <p v-else-if="!assignments.length" role="status">当前没有可查询的车辆 MR 地址分配。</p>
    <HistoryV2TimeNavigator v-if="!roundMode && eventPages.length" :full-start="viewport?.start_time || ''" :full-end="viewport?.end_time || ''"
      :viewport="viewport" :events="markerEvents" :selected-time="markerTime" markers-only select-marker-by-id @select-event="selectEvent" />
    <div v-if="!roundMode && eventPages.length > 1" class="marker-pages" aria-label="已读取的时间标记页">
      <el-button data-testid="vehicle-history-marker-previous" :disabled="markerPageIndex === 0"
        @click="markerPageIndex--">上一标记页</el-button>
      <span data-testid="vehicle-history-marker-page">{{ markerPageIndex + 1 }} / {{ eventPages.length }}</span>
      <el-button data-testid="vehicle-history-marker-next" :disabled="markerPageIndex >= eventPages.length - 1"
        @click="markerPageIndex++">下一标记页</el-button>
    </div>
    <el-table v-if="events.length" :data="events" size="small" max-height="360" @row-click="selectRow">
      <el-table-column prop="timestamp" :label="roundMode ? '轮次准入时间 UTC' : '接收时间 UTC'" min-width="240" />
      <el-table-column v-if="!roundMode" prop="time_semantic" label="时间语义" width="120" />
      <el-table-column prop="label" :label="roundMode ? '周期轮次' : '事实'" min-width="180" />
      <el-table-column prop="source_id" label="设备 / 地址 / 角色" min-width="190" />
      <el-table-column label="证据" min-width="280">
        <template #default="{ row }">
          <el-button v-if="row.raw_reference?.kind === 'MR_MESH_SWITCH_HISTORY'" data-testid="native-vehicle-history-switch-details"
            link type="primary" :aria-expanded="switchDetailsOpen && selectedEventId === row.event_id" @click.stop="toggleSwitchDetails(row)">
            {{ switchDetailsOpen && selectedEventId === row.event_id ? '收起切换详情' : '查看切换详情' }}
          </el-button>
          <template v-if="row.raw_reference">
            <el-button v-if="row.raw_reference.kind !== 'HEARTBEAT' || row.readHeartbeatRaw"
              data-testid="native-vehicle-history-read-raw" link type="primary" @click.stop="readRaw(row)">读取核验 Raw</el-button>
            <span class="muted">{{ row.raw_reference.task_id }} · {{ row.raw_reference.receipt_sha256.slice(0, 12) }}</span>
          </template>
          <span v-else class="muted">Task {{ row.details.task_id }} · Session {{ row.details.collection_id }}</span>
        </template>
      </el-table-column>
    </el-table>
    <el-empty v-else-if="!loading && !error && assignments.length"
      :description="roundMode ? '所选分配与时间范围内没有 Online MR 周期轮次' : '所选分配与时间范围内没有 History 事实'" :image-size="56" />
    <section v-if="selectedEvent && selectedReference && switchDetailsOpen" class="switch-details"
      data-testid="native-vehicle-history-switch-details-panel" aria-label="MR 设备报告切换观测">
      <p class="switch-context">采集接收时间 UTC {{ selectedEvent.timestamp }} · Task {{ selectedReference.task_id }}
        · Session {{ selectedReference.collection_id }} · Receipt {{ selectedReference.receipt_sha256 }}</p>
      <p class="switch-context">设备 / 地址 / 角色 {{ selectedEvent.source_id }} · 归属 {{ selectedEvent.details?.assignment_status }}
        <template v-if="selectedEvent.details?.assignment_ids"> · Assignment {{ selectedEvent.details.assignment_ids }}</template>
      </p>
      <NcDataTable v-if="selectedEvent.switch_observations?.length" table-id="native-vehicle-mr-switch-history" route-key="vehicle-history"
        :data="selectedEvent.switch_observations" :columns="switchColumns" row-key="ordinal" :max-height="280" compact />
      <p v-else role="status">{{ selectedEvent.details?.outcome === 'RAW_ONLY' ? '仅原始响应，未解析为核验切换观测' : '没有核验的切换观测。' }}</p>
    </section>
    <div v-if="cursor" class="more"><el-button :loading="loadingMore" @click="loadPage(cursor!)">继续读取</el-button></div>
    <el-dialog :model-value="rawOpen" title="已核验 Raw 证据" width="min(900px, 92vw)" :before-close="dismissRaw">
      <p v-if="selectedReference" class="raw-context">{{ selectedReference.kind }} · task {{ selectedReference.task_id }} · {{ selectedReference.receipt_sha256 }}</p>
      <p v-if="rawLoading" role="status">正在读取并核验 Raw…</p>
      <el-alert v-else-if="rawError" :title="rawError" type="error" :closable="false" />
      <pre v-else class="raw-payload">{{ rawText }}</pre>
      <template v-if="verifiedMrDownload" #footer>
        <p v-if="rawSaveNotice" role="status">{{ rawSaveNotice }}</p>
        <el-alert v-if="rawSaveError" :title="rawSaveError" type="error" :closable="false" />
        <el-button data-testid="native-vehicle-history-save-raw" :loading="rawSaving" @click="saveMrRaw">另存原始证据</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.native-vehicle-history-timeline{display:flex;min-width:0;flex-direction:column;gap:10px}.query{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.query .el-date-editor{min-width:330px}.more{display:flex;justify-content:center}.muted,.raw-context{margin-left:8px;color:var(--el-text-color-secondary);font-size:12px}.raw-payload{max-height:60vh;overflow:auto;margin:0;padding:10px;border:1px solid var(--el-border-color-light);border-radius:4px;background:var(--el-fill-color-lighter);font:12px/1.5 var(--el-font-family);white-space:pre-wrap;overflow-wrap:anywhere}
.switch-details{min-width:0;border:1px solid var(--el-border-color-light);border-radius:4px;padding:10px}.switch-context{margin:0 0 8px;color:var(--el-text-color-secondary);font-size:12px;overflow-wrap:anywhere}
.marker-pages{display:flex;align-items:center;justify-content:center;gap:8px}
</style>
