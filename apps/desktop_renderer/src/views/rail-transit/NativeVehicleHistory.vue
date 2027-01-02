<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { getRailBaseData, type RailBaseData } from '../../api/v2RailBaseData'
import { getNativeVehicleHistory, type NativeVehicleHistoryCursor, type NativeVehicleHistoryItem, type NativeVehicleHistoryKind } from '../../api/v2NativeVehicleHistory'

const props = defineProps<{ siteId: string; launchId: string }>()
const catalog = ref<RailBaseData | null>(null)
const assignmentId = ref('')
const kind = ref<NativeVehicleHistoryKind>('QUICK_PING')
const range = ref<[Date, Date]>([new Date(Date.now() - 86_400_000), new Date()])
const rows = ref<NativeVehicleHistoryItem[]>([])
const cursor = ref<NativeVehicleHistoryCursor | null>(null)
const loading = ref(false)
const loadingMore = ref(false)
const error = ref('')
let controller: AbortController | null = null
let generation = 0

const assignments = computed(() => catalog.value?.vehicle_assignments ?? [])
const selectedAssignment = computed(() => assignments.value.find((item) => String(item.assignment_id) === assignmentId.value))

function apiTime(value: Date): string { return value.toISOString() }
function selectedRange(): [Date, Date] { return range.value }
function abort(): void { controller?.abort(); controller = null }

async function loadCatalog(): Promise<void> {
  abort()
  const request = new AbortController()
  controller = request
  const active = ++generation
  catalog.value = null
  rows.value = []
  cursor.value = null
  error.value = ''
  try {
    const result = await getRailBaseData({ siteId: props.siteId, launchId: props.launchId }, request.signal)
    if (active !== generation || request.signal.aborted) return
    catalog.value = result
    assignmentId.value = result.vehicle_assignments[0] ? String(result.vehicle_assignments[0].assignment_id) : ''
  } catch (cause) {
    if (active === generation && !request.signal.aborted) error.value = cause instanceof Error ? cause.message : String(cause)
  }
}

async function loadPage(after?: NativeVehicleHistoryCursor): Promise<void> {
  const assignment = selectedAssignment.value
  if (!assignment || !props.siteId || !props.launchId) return
  abort()
  const request = new AbortController()
  controller = request
  const active = ++generation
  if (after) loadingMore.value = true
  else { loading.value = true; rows.value = []; cursor.value = null }
  error.value = ''
  const [start, finish] = selectedRange()
  try {
    const page = await getNativeVehicleHistory({
      siteId: props.siteId, launchId: props.launchId, vehicleId: String(assignment.vehicle_id),
      assignmentId: String(assignment.assignment_id), kind: kind.value, receivedFrom: apiTime(start),
      receivedBefore: apiTime(finish), cursor: after, limit: 32,
    }, request.signal)
    if (active !== generation || request.signal.aborted) return
    rows.value = after ? [...rows.value, ...page.items] : page.items
    cursor.value = page.next_cursor
  } catch (cause) {
    if (active === generation && !request.signal.aborted) {
      error.value = cause instanceof Error ? cause.message : String(cause)
      if (!after) rows.value = []
    }
  } finally {
    if (active === generation) { loading.value = false; loadingMore.value = false }
  }
}

function selectAssignment(value: string): void {
  assignmentId.value = value
  rows.value = []
  cursor.value = null
}
function locationLabel(item: NativeVehicleHistoryItem): string {
  if (item.vehicle_location.status === 'MATCHED') return item.vehicle_location.fleet_code ?? String(item.vehicle_location.vehicle_id ?? '已匹配')
  if (item.vehicle_location.status === 'AMBIGUOUS') return '归属冲突'
  return '未归属'
}
function nextPage(): void { if (cursor.value) void loadPage(cursor.value) }

watch(() => [props.siteId, props.launchId], () => { void loadCatalog() }, { immediate: true })
onBeforeUnmount(() => { generation++; abort() })
</script>

<template>
  <section class="native-vehicle-history" aria-label="车辆通信 History" data-testid="native-vehicle-history">
    <form class="history-toolbar" @submit.prevent="loadPage()">
      <el-select :model-value="assignmentId" placeholder="选择车辆与 MR 地址" :disabled="!assignments.length" @update:model-value="selectAssignment">
        <el-option v-for="item in assignments" :key="item.assignment_id"
          :label="`${item.fleet_code} · ${item.device_name} · ${item.role} · ${item.effective_from}`" :value="String(item.assignment_id)" />
      </el-select>
      <el-select v-model="kind" aria-label="History Facts 类型">
        <el-option label="Quick Ping" value="QUICK_PING" />
        <el-option label="Heartbeat" value="HEARTBEAT" />
        <el-option label="MR Mesh-Link" value="MR_MESH_LINK" />
        <el-option label="MR 主链路切换记录" value="MR_MESH_SWITCH_HISTORY" />
        <el-option label="MR Channel Busy" value="MR_CHANNEL_BUSY" />
      </el-select>
      <el-date-picker v-model="range" type="datetimerange"
        range-separator="至" start-placeholder="接收时间起点" end-placeholder="接收时间终点" />
      <el-button type="primary" native-type="submit" :loading="loading">查询</el-button>
    </form>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <p v-else-if="!catalog?.vehicle_assignment_schema_enabled" role="status">当前 Static Catalog 没有车辆地址分配记录。</p>
    <p v-else-if="!assignments.length" role="status">当前没有可查询的车辆 MR 地址分配。</p>
    <p v-else-if="loading" role="status">正在读取已提交的 {{ kind }} Facts。</p>
    <el-table v-else :data="rows" size="small" max-height="560" empty-text="所选分配与时间范围内没有对应 History Facts">
      <el-table-column prop="received_at" label="接收时间" min-width="190" />
      <el-table-column label="车辆归属" min-width="130"><template #default="{ row }">{{ locationLabel(row) }}</template></el-table-column>
      <el-table-column prop="fact.outcome" label="结果" width="110" />
      <el-table-column v-if="kind === 'QUICK_PING' || kind === 'HEARTBEAT'" prop="fact.rtt_ms" label="RTT ms" width="100" />
      <el-table-column v-else label="MR 观测" min-width="300"><template #default="{ row }">{{ JSON.stringify(row.fact.observations) }}</template></el-table-column>
      <el-table-column prop="fact.task_id" label="Source Task" width="145" />
      <el-table-column prop="raw_ref.receipt_sha256" label="Raw receipt SHA-256" min-width="300" />
    </el-table>
    <div v-if="cursor" class="history-more">
      <el-button :loading="loadingMore" @click="nextPage">继续读取</el-button>
    </div>
  </section>
</template>

<style scoped>
.native-vehicle-history{display:flex;flex-direction:column;gap:12px;min-width:0}.history-toolbar{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.history-toolbar .el-date-editor{min-width:330px}.history-more{display:flex;justify-content:center}
</style>
