<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { qualityWindow } from './vehicleQualityWindow'
import { nativeVehicleHistoryTimelineResult } from '../../adapters/historyV2NativeVehicle'
import { getNativeVehicleHistory, type NativeVehicleHistoryCursor, type NativeVehicleHistoryPage } from '../../api/v2NativeVehicleHistory'
import { getRailBaseData, type RailBaseData } from '../../api/v2RailBaseData'

const props = defineProps<{ siteId: string; launchId: string }>()
const dayMillis = 86_400_000
const end = Date.now()
const range = ref<[Date, Date] | null>([new Date(end - dayMillis), new Date(end)])
const kind = ref<'QUICK_PING' | 'HEARTBEAT'>('QUICK_PING')
const assignmentId = ref('')
const catalog = shallowRef<RailBaseData | null>(null)
const page = shallowRef<NativeVehicleHistoryPage | null>(null)
const pageNumber = ref(0)
const report = shallowRef<ReturnType<ReturnType<typeof qualityWindow>['finish']>>()
const scanned = ref(0)
const loadingCatalog = ref(false)
const loadingPage = ref(false)
const error = ref('')
let catalogRequest: AbortController | undefined
let pageRequest: AbortController | undefined

const assignments = computed(() => catalog.value?.vehicle_assignments ?? [])
const assignment = computed(() => assignments.value.find(row => String(row.assignment_id) === assignmentId.value))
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
]
function resetPage(): void {
  pageRequest?.abort()
  pageRequest = undefined
  page.value = null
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

async function loadPage(cursor?: NativeVehicleHistoryCursor, first = false): Promise<void> {
  const target = assignment.value
  if (!target || loadingPage.value) return
  const scan = !cursor && !first
  if (scan) scanned.value = 0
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
    const aggregate = qualityWindow()
    let initial: NativeVehicleHistoryPage | undefined
    do {
      const result = await getNativeVehicleHistory({ ...query }, request.signal)
      if (request.signal.aborted) return
      nativeVehicleHistoryTimelineResult(result, query)
      initial ??= result
      const window = scan ? initial : page.value
      if (!window || result.received_from !== window.received_from || result.received_before !== window.received_before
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
    <p v-if="loadingPage" role="status">正在核验车辆历史，窗口已读取 {{ scanned }} 条。
      <el-button @click="pageRequest?.abort(); loadingPage = false">取消读取</el-button>
    </p>
    <template v-if="page && report">
      <p class="scope">接收时间 UTC {{ page.received_from }} 至 {{ page.received_before }}（不含结束）</p>
      <p role="status">第 {{ pageNumber }} 页 · 本页核验证据 {{ page.items.length }} 条 · 归属冲突 {{ ambiguous }} 条 · 未归属 {{ unassigned }} 条</p>
      <p>完整窗口核验证据 {{ report.total }} 条 · 归属冲突 {{ report.ambiguous }} 条 · 未归属 {{ report.unassigned }} 条。仅统计明确归属的样本，缺失记录不计为未回复。</p>
      <NcDataTable v-if="report.summaries.length" table-id="vehicle-probe-quality-history" route-key="vehicle-history"
        :data="report.summaries" :columns="summaryColumns" row-key="id" :show-column-settings="false" compact>
        <template #cell-lossRate="{ row }">{{ (row.lossRate * 100).toFixed(1) }}%</template>
        <template #cell-averageRtt="{ row }">{{ milliseconds(row.averageRtt) }}</template>
        <template #cell-p95Rtt="{ row }">{{ milliseconds(row.p95Rtt) }}</template>
      </NcDataTable>
      <p v-else>所选窗口没有归属明确的探测样本。</p>
      <nav class="pages" aria-label="车辆质量历史分页">
        <el-button v-if="pageNumber > 1" :disabled="loadingPage" @click="loadPage(undefined, true)">返回第一页</el-button>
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
