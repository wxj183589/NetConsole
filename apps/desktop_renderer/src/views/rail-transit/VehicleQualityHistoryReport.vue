<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { getVehicleQualityHistoryReport, startVehicleQualityHistoryExport, type VehicleQualityGrain, type VehicleQualityHistoryReport } from '../../api/vehicleQualityHistory'
import { useUserSelectedExport } from '../../composables/useUserSelectedExport'
import { isFeatureEnabled, isFeatureVisible } from '../../features'
import { t } from '../../i18n/runtime'

const props = defineProps<{ siteId: string }>()
const MINUTE_MS = 60_000
const end = reportMinute(Date.now())
const range = ref<[Date, Date] | null>([new Date(end - 86_400_000), new Date(end)])
const grain = ref<VehicleQualityGrain>('hour')
const trainId = ref('')
const mrId = ref('')
const mrRole = ref('')
const sectionId = ref('')
const loading = ref(false)
const error = ref('')
const report = ref<VehicleQualityHistoryReport | null>(null)
const exporting = ref(false)
const { submitExportAfterDestinationSelected, hasActiveExportAction } = useUserSelectedExport()
let generation = 0
let controller: AbortController | null = null

function rate(value: number | null): string {
  return value === null || !Number.isFinite(value) ? '—' : (value * 100).toFixed(1) + '%'
}
function milliseconds(value: number | null): string {
  return value === null || !Number.isFinite(value) ? '—' : value.toFixed(1) + ' ms'
}
function reportMinute(time: number): number {
  return Math.floor(time / MINUTE_MS) * MINUTE_MS
}
function reportQuery() {
  const start = reportMinute(range.value?.[0]?.getTime() ?? NaN)
  const end = reportMinute(range.value?.[1]?.getTime() ?? NaN)
  if (!Number.isFinite(start) || !Number.isFinite(end) || start >= end) {
    error.value = t('ground.vehicle_quality.invalid_range', '请选择开始时间早于结束时间的分钟范围。')
    return null
  }
  return {
    siteId: props.siteId,
    start: new Date(start).toISOString(), end: new Date(end).toISOString(),
    grain: grain.value, timeZone: 'UTC',
    filters: { train_id: trainId.value.trim(), mr_id: mrId.value.trim(), mr_role: mrRole.value, section_id: sectionId.value.trim() },
  }
}
async function exportHistory(): Promise<void> {
  if (!props.siteId || !isFeatureEnabled('capability.ground_unattended.history_export')) return
  error.value = ''
  const query = reportQuery()
  if (!query) return
  exporting.value = true
  try {
    await submitExportAfterDestinationSelected({
      action: 'rail.vehicle_quality_history',
      suggestedName: 'vehicle_quality_history.csv',
      context: { siteId: query.siteId, start: query.start, end: query.end, grain: query.grain },
      submit: () => startVehicleQualityHistoryExport(query),
      taskId: task => task.task_id,
    })
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : String(cause))
  } finally {
    exporting.value = false
  }
}
async function load(page = 1): Promise<void> {
  if (!props.siteId) return
  controller?.abort()
  const requestGeneration = ++generation
  error.value = ''
  const query = reportQuery()
  if (!query) {
    loading.value = false
    report.value = null
    return
  }
  const active = new AbortController()
  controller = active
  loading.value = true
  try {
    const result = await getVehicleQualityHistoryReport({ ...query, page, pageSize: 100 }, active.signal)
    if (requestGeneration === generation && props.siteId === result.site_id) report.value = result
  } catch (cause) {
    if (requestGeneration === generation && !active.signal.aborted) {
      report.value = null
      error.value = cause instanceof Error ? cause.message : '车辆质量 History 查询失败'
    }
  } finally {
    if (requestGeneration === generation) loading.value = false
  }
}
watch(() => props.siteId, () => {
  generation++
  controller?.abort()
  controller = null
  report.value = null
  error.value = ''
  if (props.siteId) void load()
}, { immediate: true })
onBeforeUnmount(() => { generation++; controller?.abort() })
</script>

<template>
  <section class="vehicle-quality-history" aria-label="车辆通信质量历史事实" data-testid="vehicle-quality-history">
    <form class="query-toolbar" @submit.prevent="load()">
      <el-date-picker v-model="range" type="datetimerange" format="YYYY-MM-DD HH:mm" range-separator="至" start-placeholder="开始时间" end-placeholder="结束时间" />
      <el-select v-model="grain" aria-label="时间粒度"><el-option label="总计" value="total" /><el-option label="小时" value="hour" /><el-option label="天" value="day" /></el-select>
      <el-input v-model="trainId" clearable placeholder="列车" />
      <el-input v-model="mrId" clearable placeholder="MR" />
      <el-select v-model="mrRole" clearable placeholder="全部端别"><el-option label="CT" value="CT" /><el-option label="CW" value="CW" /></el-select>
      <el-input v-model="sectionId" clearable placeholder="区间" />
      <el-button type="primary" native-type="submit" :loading="loading">查询</el-button>
      <el-button v-if="isFeatureVisible('capability.ground_unattended.history_export')" :loading="exporting"
        :disabled="!isFeatureEnabled('capability.ground_unattended.history_export') || hasActiveExportAction('rail.vehicle_quality_history')"
        data-testid="vehicle-quality-history-export" @click="exportHistory">导出全部事实</el-button>
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else-if="loading" role="status">正在查询车辆通信观测</p>
    <template v-else-if="report">
      <p class="evidence-note">数值来自当前局点已记录的车辆/MR 探测事实，不构成车辆质量评分。</p>
      <dl class="summary-grid">
        <div><dt>探测数</dt><dd>{{ report.totals.probe_total }}</dd></div>
        <div><dt>丢失占比</dt><dd>{{ rate(report.totals.loss_rate) }}</dd></div>
        <div><dt>平均 RTT</dt><dd>{{ milliseconds(report.totals.rtt_avg_ms) }}</dd></div>
        <div><dt>未定位探测</dt><dd>{{ report.location_evidence.unlocated_probes }}</dd></div>
        <div><dt>采集错误</dt><dd>{{ report.totals.collector_error }}</dd></div>
        <div><dt>预热忽略</dt><dd>{{ report.totals.warmup }}</dd></div>
        <div><dt>未执行</dt><dd>{{ report.totals.not_run }}</dd></div>
        <div><dt>未知状态</dt><dd>{{ report.totals.unknown }}</dd></div>
      </dl>
      <el-table :data="report.rows" size="small" max-height="560" empty-text="所选范围没有车辆探测事实">
        <el-table-column prop="bucket" label="时间" min-width="155" /><el-table-column prop="train_id" label="列车" min-width="130" />
        <el-table-column prop="mr_id" label="MR" min-width="130" /><el-table-column prop="mr_role" label="端别" width="75" />
        <el-table-column prop="target_ip" label="目标地址" min-width="135" /><el-table-column prop="station_id" label="站点" min-width="110" />
        <el-table-column prop="section_id" label="区间" min-width="110" /><el-table-column prop="position_quality" label="位置证据" min-width="120" />
        <el-table-column prop="source" label="来源" min-width="110" /><el-table-column prop="probe_total" label="探测数" width="95" />
        <el-table-column label="丢失占比" width="100"><template #default="{ row }">{{ rate(row.loss_rate) }}</template></el-table-column>
        <el-table-column label="P95 RTT" width="110"><template #default="{ row }">{{ milliseconds(row.rtt_p95_ms) }}</template></el-table-column>
      </el-table>
      <nav v-if="report.total_rows > report.page_size" class="history-pages" aria-label="车辆质量历史分页">
        <el-button size="small" :disabled="loading || report.page <= 1" @click="load(report.page - 1)">上一页</el-button>
        <span>第 {{ report.page }} / {{ Math.ceil(report.total_rows / report.page_size) }} 页，共 {{ report.total_rows }} 组</span>
        <el-button size="small" :disabled="loading || !report.has_more" @click="load(report.page + 1)">下一页</el-button>
      </nav>
    </template>
  </section>
</template>

<style scoped>
.vehicle-quality-history{display:flex;flex-direction:column;gap:12px;min-width:0}.query-toolbar{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.query-toolbar .el-date-editor{min-width:330px}.query-toolbar .el-input{width:125px}.query-toolbar .el-select{width:115px}.evidence-note{margin:0;color:var(--el-text-color-secondary)}.history-pages{display:flex;align-items:center;justify-content:center;gap:12px}.summary-grid{display:grid;grid-template-columns:repeat(4,minmax(120px,1fr));gap:10px;margin:0}.summary-grid div{padding:12px;border:1px solid var(--el-border-color-lighter);border-radius:6px}.summary-grid dt{color:var(--el-text-color-secondary);font-size:12px}.summary-grid dd{margin:4px 0 0;font-size:20px}@media(max-width:760px){.summary-grid{grid-template-columns:repeat(2,minmax(120px,1fr))}}
</style>
