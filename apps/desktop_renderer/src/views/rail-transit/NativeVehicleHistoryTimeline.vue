<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { getNativeVehicleHistory, type NativeVehicleHistoryCursor, type NativeVehicleHistoryKind } from '../../api/v2NativeVehicleHistory'
import { getV2CollectionHistoryRawEvidence, getV2QuickPingHistoryRawEvidence } from '../../api/v2CollectionHistory'
import { getNativeMrArchiveRawEvidence, nativeMrArchiveRawDownloadRequest, type NativeMrArchiveRawTarget } from '../../api/v2NativeMrHistory'
import { downloadBackendResource } from '../../platform/runtime'
import { decodeV2HistoryRawText } from '../../api/v2HistoryRawText'
import { getRailBaseData, type RailBaseData } from '../../api/v2RailBaseData'
import HistoryV2TimeNavigator from '../../components/charts/HistoryV2TimeNavigator.vue'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { HistoryV2Viewport } from '../../types/historyV2'
import { nativeVehicleHistoryTimelineResult, type NativeVehicleHistoryTimelineEvent } from '../../adapters/historyV2NativeVehicle'

const props = defineProps<{ siteId: string; launchId: string }>()
const catalog = ref<RailBaseData | null>(null)
const assignmentId = ref('')
const kind = ref<NativeVehicleHistoryKind>('QUICK_PING')
const range = ref<[Date, Date] | null>([new Date(Date.now() - 86_400_000), new Date()])
const events = ref<NativeVehicleHistoryTimelineEvent[]>([])
const cursor = ref<NativeVehicleHistoryCursor | null>(null)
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
const verifiedMrRaw = shallowRef<NativeMrArchiveRawTarget>()
const rawSaving = ref(false)
const rawSaveNotice = ref('')
const rawSaveError = ref('')
let catalogRequest: AbortController | null = null
let pageRequest: AbortController | null = null
let rawRequest: AbortController | null = null

const assignments = computed(() => catalog.value?.vehicle_assignments ?? [])
const selectedAssignment = computed(() => assignments.value.find(row => String(row.assignment_id) === assignmentId.value))
const selectedEvent = computed(() => events.value.find(row => row.event_id === selectedEventId.value) ?? null)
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

function assignmentLabel(item: NonNullable<RailBaseData['vehicle_assignments']>[number]): string {
  return [item.fleet_code, item.device_name, item.role].join(' · ')
}

async function loadCatalog(): Promise<void> {
  catalogRequest?.abort()
  resetQuery()
  const controller = new AbortController()
  catalogRequest = controller
  catalog.value = null
  assignmentId.value = ''
  catalogError.value = ''
  try {
    const result = await getRailBaseData({ siteId: props.siteId, launchId: props.launchId }, controller.signal)
    if (controller.signal.aborted) return
    catalog.value = result
    assignmentId.value = result.vehicle_assignments[0] ? String(result.vehicle_assignments[0].assignment_id) : ''
  } catch (cause) {
    if (!controller.signal.aborted) catalogError.value = cause instanceof Error ? cause.message : String(cause)
  } finally {
    if (catalogRequest === controller) catalogRequest = null
  }
}

async function loadPage(after?: NativeVehicleHistoryCursor): Promise<void> {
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
    kind: kind.value,
    receivedFrom: queryViewport.start_time,
    receivedBefore: queryViewport.end_time,
    cursor: after,
    limit: 32,
  }
  try {
    const page = await getNativeVehicleHistory(query, controller.signal)
    if (controller.signal.aborted) return
    const result = nativeVehicleHistoryTimelineResult(page, query)
    events.value = after ? [...events.value, ...result.events] : result.events
    cursor.value = page.next_cursor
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
}

function toggleSwitchDetails(event: NativeVehicleHistoryTimelineEvent): void {
  selectEvent(event.event_id)
  switchDetailsOpen.value = !switchDetailsOpen.value
}

function selectRow(event: NativeVehicleHistoryTimelineEvent): void {
  selectEvent(event.event_id)
}

function closeRaw(): void {
  rawRequest?.abort()
  rawRequest = null
  rawOpen.value = false
  rawLoading.value = false
  rawText.value = ''
  rawError.value = ''
  verifiedMrRaw.value = undefined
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
  events.value = []
  cursor.value = null
  selectedEventId.value = ''
  switchDetailsOpen.value = false
  closeRaw()
}

async function readRaw(event: NativeVehicleHistoryTimelineEvent): Promise<void> {
  if (!events.value.includes(event)) return
  if (selectedEventId.value === event.event_id) closeRaw()
  else selectEvent(event.event_id)
  const controller = new AbortController()
  rawRequest = controller
  rawOpen.value = true
  rawLoading.value = true
  const reference = event.raw_reference
  const operation = reference.kind
  const scope = { siteId: props.siteId, launchId: props.launchId }
  try {
    const isMr = operation !== 'QUICK_PING' && operation !== 'HEARTBEAT'
    let payload: Uint8Array
    let mrTarget: NativeMrArchiveRawTarget | undefined
    if (isMr) {
      const { device_id, address_id, role } = event.details ?? {}
      if (typeof device_id !== 'string' || typeof address_id !== 'string' || (role !== 'PRIMARY' && role !== 'BACKUP')) {
        throw new Error('车辆 MR Raw 证据缺少设备、地址或历史角色。')
      }
      mrTarget = {
        ...scope, deviceId: device_id, addressId: address_id, role, operation,
        taskId: reference.task_id, sessionId: reference.collection_id, receiptSha256: reference.receipt_sha256,
      }
      payload = await getNativeMrArchiveRawEvidence(mrTarget, controller.signal)
    } else if (operation === 'QUICK_PING') {
      payload = await getV2QuickPingHistoryRawEvidence(scope, reference, controller.signal)
    } else {
      payload = await getV2CollectionHistoryRawEvidence(scope, reference.task_id, reference.receipt_sha256, controller.signal)
    }
    if (controller.signal.aborted) return
    rawText.value = isMr ? decodeV2HistoryRawText(payload) : new TextDecoder('utf-8', { fatal: true }).decode(payload)
    verifiedMrRaw.value = mrTarget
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
  const target = verifiedMrRaw.value
  if (!target || rawSaving.value) return
  rawSaving.value = true
  rawSaveNotice.value = ''
  rawSaveError.value = ''
  try {
    const result = await downloadBackendResource(nativeMrArchiveRawDownloadRequest(target))
    if (verifiedMrRaw.value !== target) return
    if (result.status === 'saved') rawSaveNotice.value = '已保存原始证据。'
    else if (result.status === 'started') rawSaveNotice.value = '浏览器已开始下载。'
    else if (result.status === 'failed') rawSaveError.value = result.error || '原始证据保存失败，可重试。'
  } catch (cause) {
    if (verifiedMrRaw.value === target) rawSaveError.value = cause instanceof Error ? cause.message : '原始证据保存失败，可重试。'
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
      </el-select>
      <el-date-picker v-model="range" type="datetimerange" range-separator="至" start-placeholder="接收时间起点" end-placeholder="接收时间终点" />
      <el-button native-type="submit" type="primary" :loading="loading">查询</el-button>
    </form>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <p v-else-if="!assignments.length" role="status">当前没有可查询的车辆 MR 地址分配。</p>
    <HistoryV2TimeNavigator v-else :full-start="viewport?.start_time || ''" :full-end="viewport?.end_time || ''"
      :viewport="viewport" :events="events" markers-only select-marker-by-id @select-event="selectEvent" />
    <el-table v-if="events.length" :data="events" size="small" max-height="360" @row-click="selectRow">
      <el-table-column prop="timestamp" label="接收时间 UTC" min-width="205" />
      <el-table-column prop="time_semantic" label="时间语义" width="120" />
      <el-table-column prop="label" label="事实" min-width="180" />
      <el-table-column prop="source_id" label="设备 / 地址 / 角色" min-width="190" />
      <el-table-column label="证据" min-width="280">
        <template #default="{ row }">
          <el-button v-if="row.raw_reference.kind === 'MR_MESH_SWITCH_HISTORY'" data-testid="native-vehicle-history-switch-details"
            link type="primary" :aria-expanded="switchDetailsOpen && selectedEventId === row.event_id" @click.stop="toggleSwitchDetails(row)">
            {{ switchDetailsOpen && selectedEventId === row.event_id ? '收起切换详情' : '查看切换详情' }}
          </el-button>
          <el-button data-testid="native-vehicle-history-read-raw" link type="primary" @click.stop="readRaw(row)">读取核验 Raw</el-button>
          <span class="muted">{{ row.raw_reference.task_id }} · {{ row.raw_reference.receipt_sha256.slice(0, 12) }}</span>
        </template>
      </el-table-column>
    </el-table>
    <el-empty v-else-if="!loading && !error && assignments.length" description="所选分配与时间范围内没有 History 事实" :image-size="56" />
    <section v-if="selectedEvent && switchDetailsOpen" class="switch-details" data-testid="native-vehicle-history-switch-details-panel" aria-label="MR 设备报告切换观测">
      <p class="switch-context">采集接收时间 UTC {{ selectedEvent.timestamp }} · Task {{ selectedEvent.raw_reference.task_id }}
        · Session {{ selectedEvent.raw_reference.collection_id }} · Receipt {{ selectedEvent.raw_reference.receipt_sha256 }}</p>
      <p class="switch-context">设备 / 地址 / 角色 {{ selectedEvent.source_id }} · 归属 {{ selectedEvent.details?.assignment_status }}
        <template v-if="selectedEvent.details?.assignment_ids"> · Assignment {{ selectedEvent.details.assignment_ids }}</template>
      </p>
      <NcDataTable v-if="selectedEvent.switch_observations?.length" table-id="native-vehicle-mr-switch-history" route-key="vehicle-history"
        :data="selectedEvent.switch_observations" :columns="switchColumns" row-key="ordinal" :max-height="280" compact />
      <p v-else role="status">{{ selectedEvent.details?.outcome === 'RAW_ONLY' ? '仅原始响应，未解析为核验切换观测' : '没有核验的切换观测。' }}</p>
    </section>
    <div v-if="cursor" class="more"><el-button :loading="loadingMore" @click="loadPage(cursor!)">继续读取</el-button></div>
    <el-dialog :model-value="rawOpen" title="已核验 Raw 证据" width="min(900px, 92vw)" :before-close="dismissRaw">
      <p v-if="selectedEvent" class="raw-context">{{ selectedEvent.raw_reference.kind }} · task {{ selectedEvent.raw_reference.task_id }} · {{ selectedEvent.raw_reference.receipt_sha256 }}</p>
      <p v-if="rawLoading" role="status">正在读取并核验 Raw…</p>
      <el-alert v-else-if="rawError" :title="rawError" type="error" :closable="false" />
      <pre v-else class="raw-payload">{{ rawText }}</pre>
      <template v-if="verifiedMrRaw" #footer>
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
</style>
