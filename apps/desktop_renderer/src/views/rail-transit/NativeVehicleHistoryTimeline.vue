<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { getNativeVehicleHistory, type NativeVehicleHistoryCursor, type NativeVehicleHistoryKind } from '../../api/v2NativeVehicleHistory'
import { getV2CollectionHistoryRawEvidence, getV2QuickPingHistoryRawEvidence } from '../../api/v2CollectionHistory'
import { getNativeMrArchiveRawEvidence } from '../../api/v2NativeMrHistory'
import { decodeV2HistoryRawText } from '../../api/v2HistoryRawText'
import { getRailBaseData, type RailBaseData } from '../../api/v2RailBaseData'
import HistoryV2TimeNavigator from '../../components/charts/HistoryV2TimeNavigator.vue'
import type { HistoryV2Viewport } from '../../types/historyV2'
import { nativeVehicleHistoryTimelineResult, type NativeVehicleHistoryTimelineEvent } from '../../adapters/historyV2NativeVehicle'

const props = defineProps<{ siteId: string; launchId: string }>()
const catalog = ref<RailBaseData | null>(null)
const assignmentId = ref('')
const kind = ref<NativeVehicleHistoryKind>('QUICK_PING')
const range = ref<[Date, Date]>([new Date(Date.now() - 86_400_000), new Date()])
const events = ref<NativeVehicleHistoryTimelineEvent[]>([])
const cursor = ref<NativeVehicleHistoryCursor | null>(null)
const selectedEventId = ref('')
const loading = ref(false)
const loadingMore = ref(false)
const error = ref('')
const rawOpen = ref(false)
const rawLoading = ref(false)
const rawText = ref('')
const rawError = ref('')
let request: AbortController | null = null
let rawRequest: AbortController | null = null
let generation = 0

const assignments = computed(() => catalog.value?.vehicle_assignments ?? [])
const selectedAssignment = computed(() => assignments.value.find(row => String(row.assignment_id) === assignmentId.value))
const selectedEvent = computed(() => events.value.find(row => row.event_id === selectedEventId.value) ?? null)
const viewport = computed<HistoryV2Viewport | null>(() => ({
  start_time: range.value[0].toISOString(),
  end_time: range.value[1].toISOString(),
}))

function assignmentLabel(item: NonNullable<RailBaseData['vehicle_assignments']>[number]): string {
  return [item.fleet_code, item.device_name, item.role].join(' · ')
}

function abortRequests(): void {
  request?.abort()
  request = null
  rawRequest?.abort()
  rawRequest = null
}

async function loadCatalog(): Promise<void> {
  abortRequests()
  const active = ++generation
  const controller = new AbortController()
  request = controller
  catalog.value = null
  assignmentId.value = ''
  events.value = []
  cursor.value = null
  error.value = ''
  try {
    const result = await getRailBaseData({ siteId: props.siteId, launchId: props.launchId }, controller.signal)
    if (active !== generation || controller.signal.aborted) return
    catalog.value = result
    assignmentId.value = result.vehicle_assignments[0] ? String(result.vehicle_assignments[0].assignment_id) : ''
  } catch (cause) {
    if (active === generation && !controller.signal.aborted) error.value = cause instanceof Error ? cause.message : String(cause)
  }
}

async function loadPage(after?: NativeVehicleHistoryCursor): Promise<void> {
  const assignment = selectedAssignment.value
  if (!assignment || !props.siteId || !props.launchId) return
  request?.abort()
  const active = ++generation
  const controller = new AbortController()
  request = controller
  if (after) loadingMore.value = true
  else {
    loading.value = true
    events.value = []
    cursor.value = null
    selectedEventId.value = ''
  }
  error.value = ''
  const query = {
    siteId: props.siteId,
    launchId: props.launchId,
    vehicleId: String(assignment.vehicle_id),
    assignmentId: String(assignment.assignment_id),
    kind: kind.value,
    receivedFrom: range.value[0].toISOString(),
    receivedBefore: range.value[1].toISOString(),
    cursor: after,
    limit: 32,
  }
  try {
    const page = await getNativeVehicleHistory(query, controller.signal)
    if (active !== generation || controller.signal.aborted) return
    const result = nativeVehicleHistoryTimelineResult(page, query)
    events.value = after ? [...events.value, ...result.events] : result.events
    cursor.value = page.next_cursor
  } catch (cause) {
    if (active === generation && !controller.signal.aborted) {
      error.value = cause instanceof Error ? cause.message : String(cause)
      if (!after) events.value = []
    }
  } finally {
    if (active === generation) {
      loading.value = false
      loadingMore.value = false
    }
  }
}

function selectEvent(eventId: string): void {
  selectedEventId.value = eventId
}

function selectRow(event: NativeVehicleHistoryTimelineEvent): void {
  selectEvent(event.event_id)
}

function closeRaw(): void {
  rawRequest?.abort()
}

function selectAssignment(value: string): void {
  assignmentId.value = value
  resetQuery()
}

function resetQuery(): void {
  events.value = []
  cursor.value = null
  selectedEventId.value = ''
}

async function readRaw(event: NativeVehicleHistoryTimelineEvent): Promise<void> {
  rawRequest?.abort()
  selectedEventId.value = event.event_id
  const controller = new AbortController()
  rawRequest = controller
  rawOpen.value = true
  rawLoading.value = true
  rawText.value = ''
  rawError.value = ''
  const reference = event.raw_reference
  const operation = reference.kind
  const scope = { siteId: props.siteId, launchId: props.launchId }
  try {
    const isMr = operation !== 'QUICK_PING' && operation !== 'HEARTBEAT'
    let payload: Uint8Array
    if (isMr) {
      const { device_id, address_id, role } = event.details ?? {}
      if (typeof device_id !== 'string' || typeof address_id !== 'string' || (role !== 'PRIMARY' && role !== 'BACKUP')) {
        throw new Error('车辆 MR Raw 证据缺少设备、地址或历史角色。')
      }
      payload = await getNativeMrArchiveRawEvidence({
        ...scope, deviceId: device_id, addressId: address_id, role, operation,
        taskId: reference.task_id, sessionId: reference.collection_id, receiptSha256: reference.receipt_sha256,
      }, controller.signal)
    } else if (operation === 'QUICK_PING') {
      payload = await getV2QuickPingHistoryRawEvidence(scope, reference, controller.signal)
    } else {
      payload = await getV2CollectionHistoryRawEvidence(scope, reference.task_id, reference.receipt_sha256, controller.signal)
    }
    if (controller.signal.aborted) return
    rawText.value = isMr ? decodeV2HistoryRawText(payload) : new TextDecoder('utf-8', { fatal: true }).decode(payload)
  } catch (cause) {
    if (!controller.signal.aborted) rawError.value = cause instanceof Error ? cause.message : String(cause)
  } finally {
    if (rawRequest === controller) {
      rawRequest = null
      rawLoading.value = false
    }
  }
}

watch(() => [props.siteId, props.launchId], () => { void loadCatalog() }, { immediate: true })
onBeforeUnmount(() => { generation++; abortRequests() })
</script>

<template>
  <section class="native-vehicle-history-timeline" aria-label="车辆通信 History V2 时间线">
    <form class="query" @submit.prevent="loadPage()">
      <el-select :model-value="assignmentId" aria-label="车辆与 MR 地址" placeholder="选择车辆与 MR 地址" :disabled="!assignments.length" @update:model-value="selectAssignment">
        <el-option v-for="item in assignments" :key="item.assignment_id" :label="assignmentLabel(item)" :value="String(item.assignment_id)" />
      </el-select>
      <el-select v-model="kind" aria-label="History Facts 类型" @change="resetQuery">
        <el-option label="Quick Ping" value="QUICK_PING" />
        <el-option label="Heartbeat" value="HEARTBEAT" />
        <el-option label="MR Mesh-Link" value="MR_MESH_LINK" />
        <el-option label="MR 主链路切换记录" value="MR_MESH_SWITCH_HISTORY" />
        <el-option label="MR Channel Busy" value="MR_CHANNEL_BUSY" />
      </el-select>
      <el-date-picker v-model="range" type="datetimerange" range-separator="至" start-placeholder="接收时间起点" end-placeholder="接收时间终点" @change="resetQuery" />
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
      <el-table-column label="Raw" min-width="250">
        <template #default="{ row }">
          <el-button data-testid="native-vehicle-history-read-raw" link type="primary" @click.stop="readRaw(row)">读取核验 Raw</el-button>
          <span class="muted">{{ row.raw_reference.task_id }} · {{ row.raw_reference.receipt_sha256.slice(0, 12) }}</span>
        </template>
      </el-table-column>
    </el-table>
    <el-empty v-else-if="!loading && !error && assignments.length" description="所选分配与时间范围内没有 History 事实" :image-size="56" />
    <div v-if="cursor" class="more"><el-button :loading="loadingMore" @click="loadPage(cursor!)">继续读取</el-button></div>
    <el-dialog v-model="rawOpen" title="已核验 Raw 证据" width="min(900px, 92vw)" @closed="closeRaw">
      <p v-if="selectedEvent" class="raw-context">{{ selectedEvent.raw_reference.kind }} · task {{ selectedEvent.raw_reference.task_id }} · {{ selectedEvent.raw_reference.receipt_sha256 }}</p>
      <p v-if="rawLoading" role="status">正在读取并核验 Raw…</p>
      <el-alert v-else-if="rawError" :title="rawError" type="error" :closable="false" />
      <pre v-else class="raw-payload">{{ rawText }}</pre>
    </el-dialog>
  </section>
</template>

<style scoped>
.native-vehicle-history-timeline{display:flex;min-width:0;flex-direction:column;gap:10px}.query{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.query .el-date-editor{min-width:330px}.more{display:flex;justify-content:center}.muted,.raw-context{margin-left:8px;color:var(--el-text-color-secondary);font-size:12px}.raw-payload{max-height:60vh;overflow:auto;margin:0;padding:10px;border:1px solid var(--el-border-color-light);border-radius:4px;background:var(--el-fill-color-lighter);font:12px/1.5 var(--el-font-family);white-space:pre-wrap;overflow-wrap:anywhere}
</style>
