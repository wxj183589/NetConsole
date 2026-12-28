<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { nativeVehicleHistoryTimelineResult } from '../../adapters/historyV2NativeVehicle'
import { getNativeVehicleHistory, startNativeVehicleQualityHistoryExport, type NativeVehicleHistoryCursor, type NativeVehicleHistoryPage } from '../../api/v2NativeVehicleHistory'
import { getRailBaseData, type RailBaseData } from '../../api/v2RailBaseData'
import { useUserSelectedExport } from '../../composables/useUserSelectedExport'

const props = defineProps<{ siteId: string; launchId: string }>()
const EXPORT_ACTION = 'rail.native_vehicle_quality_history' as const
const { submitExportAfterDestinationSelected, hasActiveExportAction } = useUserSelectedExport()
const dayMillis = 86_400_000
const end = Date.now()
const range = ref<[Date, Date] | null>([new Date(end - dayMillis), new Date(end)])
const kind = ref<'QUICK_PING' | 'HEARTBEAT'>('QUICK_PING')
const assignmentId = ref('')
const catalog = shallowRef<RailBaseData | null>(null)
const page = shallowRef<NativeVehicleHistoryPage | null>(null)
const pageNumber = ref(0)
const loadingCatalog = ref(false)
const loadingPage = ref(false)
const error = ref('')
let catalogRequest: AbortController | undefined
let pageRequest: AbortController | undefined

const assignments = computed(() => catalog.value?.vehicle_assignments ?? [])
const assignment = computed(() => assignments.value.find(row => String(row.assignment_id) === assignmentId.value))
const matched = computed(() => (page.value?.items ?? []).filter(item => item.vehicle_location.status === 'MATCHED'))
const ambiguous = computed(() => page.value?.items.filter(item => item.vehicle_location.status === 'AMBIGUOUS').length ?? 0)
const unassigned = computed(() => page.value?.items.filter(item => item.vehicle_location.status === 'UNASSIGNED').length ?? 0)
const sources = [
  { id: 'NATIVE_CAPTURE', label: '本机采集' },
  { id: 'MACHINE_RETURN', label: '其他电脑回传' },
]
const summaryColumns = [
  { key: 'label', label: '采集来源', minWidth: 140 },
  { key: 'count', label: '本页匹配探测数', width: 130 },
  { key: 'noReplies', label: '未回复次数', width: 105 },
  { key: 'lossRate', label: '未回复率', width: 100 },
  { key: 'rttCount', label: 'RTT 样本数', width: 110 },
  { key: 'averageRtt', label: '平均 RTT', width: 110 },
  { key: 'p95Rtt', label: 'P95 RTT', width: 110 },
]
const summaries = computed(() => sources.flatMap(source => {
  const sourceProbes = matched.value.filter(({ fact }) => fact.origin === source.id)
  const identities = new Map<string, { sourceId: string; generationId: string; probes: typeof sourceProbes }>()
  for (const probe of sourceProbes) {
    const identity = JSON.stringify([probe.source_id, probe.generation_id])
    const lane = identities.get(identity) ?? { sourceId: String(probe.source_id), generationId: String(probe.generation_id), probes: [] }
    lane.probes.push(probe)
    identities.set(identity, lane)
  }
  return [...identities.values()].map(({ sourceId, generationId, probes }) => {
    const noReplies = probes.filter(({ fact }) => fact.outcome === 'NO_REPLY').length
    const rtts = probes.flatMap(({ fact }) => ('rtt_ms' in fact && fact.outcome === 'REPLY'
      && typeof fact.rtt_ms === 'number' && Number.isFinite(fact.rtt_ms) && fact.rtt_ms >= 0 ? [fact.rtt_ms] : []))
      .sort((a, b) => a - b)
    return { ...source, id: source.id + ':' + sourceId + ':' + generationId,
      label: source.label + ' · Source ' + sourceId + ' · Generation ' + generationId,
      count: probes.length, noReplies, lossRate: noReplies / probes.length, rttCount: rtts.length,
      averageRtt: rtts.length ? rtts.reduce((sum, rtt) => sum + rtt, 0) / rtts.length : null,
      p95Rtt: rtts[Math.ceil(rtts.length * 0.95) - 1] ?? null }
  })
}))

function resetPage(): void {
  pageRequest?.abort()
  pageRequest = undefined
  page.value = null
  pageNumber.value = 0
  loadingPage.value = false
  error.value = ''
}

async function loadCatalog(): Promise<void> {
  catalogRequest?.abort()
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

async function loadPage(cursor?: NativeVehicleHistoryCursor): Promise<void> {
  const target = assignment.value
  if (!target || loadingPage.value) return
  if (!cursor) resetPage()
  const [from, before] = range.value ?? []
  const duration = (before?.getTime() ?? NaN) - (from?.getTime() ?? NaN)
  if (!from || !before || !Number.isFinite(duration) || duration <= 0 || duration > 31 * dayMillis) {
    error.value = '请选择不超过 31 天且开始早于结束的接收时间。'
    return
  }
  const query = { siteId: props.siteId, launchId: props.launchId, vehicleId: String(target.vehicle_id),
    assignmentId: String(target.assignment_id), kind: kind.value, receivedFrom: from.toISOString(),
    receivedBefore: before.toISOString(), cursor, limit: 32 }
  const request = new AbortController()
  pageRequest = request
  loadingPage.value = true
  error.value = ''
  try {
    const result = await getNativeVehicleHistory(query, request.signal)
    if (request.signal.aborted) return
    // Use the same assignment-bound and nanosecond receive-window checks as the vehicle timeline.
    nativeVehicleHistoryTimelineResult(result, query)
    if (result.items.some(item => String(item.device_id) !== String(target.device_id)
      || String(item.address_id) !== String(target.address_id) || item.role !== target.role
      || !sources.some(source => source.id === item.fact.origin))) {
      throw new Error('车辆探测证据与选择的设备、地址、角色或已知来源不一致。')
    }
    page.value = result
    pageNumber.value++
  } catch (cause) {
    if (!request.signal.aborted) error.value = cause instanceof Error ? cause.message : '车辆探测证据读取失败。'
  } finally {
    if (pageRequest === request) {
      pageRequest = undefined
      loadingPage.value = false
    }
  }
}

async function exportHistory(): Promise<void> {
  const result = page.value
  if (!result || loadingPage.value || hasActiveExportAction(EXPORT_ACTION)) return
  await submitExportAfterDestinationSelected({
    action: EXPORT_ACTION,
    suggestedName: 'V2_native_vehicle_quality_history.csv',
    context: {
      siteId: result.site_id, launchId: result.launch_id, vehicleId: String(result.vehicle_id),
      assignmentId: String(result.assignment_id), kind: result.kind,
      receivedFrom: result.received_from, receivedBefore: result.received_before,
    },
    submit: () => startNativeVehicleQualityHistoryExport({
      siteId: String(result.site_id), launchId: result.launch_id, vehicleId: String(result.vehicle_id),
      assignmentId: String(result.assignment_id), kind: result.kind,
      receivedFrom: result.received_from, receivedBefore: result.received_before,
    }),
    taskId: task => task.task_id,
  })
}

function milliseconds(value: number | null): string {
  return value === null ? '—' : `${value.toFixed(1)} ms`
}

watch([assignmentId, kind, range], resetPage, { flush: 'sync' })
watch(() => [props.siteId, props.launchId], () => { void loadCatalog() }, { immediate: true, flush: 'sync' })
onBeforeUnmount(() => { catalogRequest?.abort(); pageRequest?.abort() })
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
      </el-select>
      <el-date-picker v-model="range" type="datetimerange" range-separator="至" start-placeholder="接收时间起点" end-placeholder="接收时间终点（不含）" />
      <el-button native-type="submit" type="primary" :loading="loadingPage" :disabled="!assignment">查询</el-button>
    </form>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <p v-if="loadingCatalog" role="status">正在读取车辆地址目录</p>
    <p v-else-if="catalog && !assignments.length" role="status">当前没有已登记的车辆 MR 地址分配。</p>
    <template v-if="page">
      <p class="scope">接收时间 UTC {{ page.received_from }} 至 {{ page.received_before }}（不含结束）</p>
      <p role="status">第 {{ pageNumber }} 页 · 本页核验证据 {{ page.items.length }} 条 · 归属冲突 {{ ambiguous }} 条 · 未归属 {{ unassigned }} 条</p>
      <el-button data-testid="native-vehicle-quality-history-export" :disabled="loadingPage || hasActiveExportAction(EXPORT_ACTION)" @click="exportHistory">导出所选范围 CSV</el-button>
      <NcDataTable v-if="summaries.length" table-id="vehicle-probe-quality-history" route-key="vehicle-history"
        :data="summaries" :columns="summaryColumns" row-key="id" :show-column-settings="false" compact>
        <template #cell-lossRate="{ row }">{{ (row.lossRate * 100).toFixed(1) }}%</template>
        <template #cell-averageRtt="{ row }">{{ milliseconds(row.averageRtt) }}</template>
        <template #cell-p95Rtt="{ row }">{{ milliseconds(row.p95Rtt) }}</template>
      </NcDataTable>
      <p v-else>本页没有归属明确的探测样本。</p>
      <nav class="pages" aria-label="车辆质量历史分页">
        <el-button v-if="pageNumber > 1" :disabled="loadingPage" @click="loadPage()">返回第一页</el-button>
        <el-button v-if="page.next_cursor" :loading="loadingPage" @click="loadPage(page.next_cursor)">下一页</el-button>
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
.vehicle-quality p{margin:0}
</style>
