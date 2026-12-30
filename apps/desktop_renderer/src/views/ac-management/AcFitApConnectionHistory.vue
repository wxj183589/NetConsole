<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import {
  getAcFitApConnectionHistoryPage, getFitApAssignmentConnectionHistoryPage, hasAcFitApConnectionRaw,
  type AcFitApConnectionHistoryPage, type AcFitApConnectionHistoryTarget, type AcFitApConnectionObservation,
  type FitApAssignmentConnectionHistoryPage, type FitApAssignmentConnectionHistoryTarget, type FitApAssignmentConnectionObservation,
} from '../../api/v2AcFitApConnectionHistory'
import { readPersistedCollectionTaskStatus } from '../../api/v2CollectionHistory'
import { validIntegerId } from '../../api/v2IntegerCatalog'
import { downloadBackendResource } from '../../platform/runtime'
import AcFitApClosedHistoryEnd from './AcFitApClosedHistoryEnd.vue'

const props = defineProps<{
  target: AcFitApConnectionHistoryTarget | FitApAssignmentConnectionHistoryTarget
  apName?: string
  acName: string
  closedAtNs?: string
}>()
const emit = defineEmits<{ close: [] }>()

const visible = ref(true)
const page = ref<AcFitApConnectionHistoryPage | FitApAssignmentConnectionHistoryPage>()
const observations = computed(() => page.value?.observations ?? [])
const currentEndNs = String(BigInt(Date.now()) * 1_000_000n)
const loading = ref(false)
const error = ref('')
const days = ref(1)
const closedHistoryEnd = ref<string>()
const pageNumber = ref(0)
const saving = ref<string>()
const saveNotice = ref('')
let beforeNs = ''
let request: AbortController | undefined
let saveCheck: AbortController | undefined

const reasons: Record<string, string> = {
  RAW_EVIDENCE_UNAVAILABLE: '原始证据缺失或核验失败',
  AC_ENDPOINT_UNPROVEN: '无法核实当次 AC 采集地址或角色',
  AP_IDENTITY_UNPROVEN: '无法核实当次 AP 身份',
  CONNECTION_RECORD_NOT_CAPTURED: '当次未采集连接记录',
  CONNECTION_RECORD_UNAVAILABLE: '当次连接记录回显不可用',
  CONNECTION_RECORD_ABSENT: '当次未报告该 AP 的连接记录',
  CONNECTION_RECORD_IDENTITY_UNPROVEN: '无法唯一核实连接记录中的 AP 身份',
}

function observationTime(value: string) {
  return new Date(Number(BigInt(value) / 1_000_000n)).toLocaleString()
}

function hasCapturedEndpoint(row: AcFitApConnectionObservation): row is FitApAssignmentConnectionObservation {
  return 'address' in row
}

function canSaveRaw(row: AcFitApConnectionObservation): row is AcFitApConnectionObservation & { raw_receipt_sha256: string } {
  return validIntegerId(row.task_id) && validIntegerId(row.session_id) && hasAcFitApConnectionRaw(row)
}

function resetSave() {
  saveCheck?.abort()
  saveCheck = undefined
  saving.value = undefined
  saveNotice.value = ''
}

async function saveRaw(row: AcFitApConnectionObservation) {
  if (saving.value || !visible.value || !observations.value.includes(row) || !canSaveRaw(row)) return
  const target = props.target
  const active = saveCheck = new AbortController()
  const isCurrent = () => !active.signal.aborted && visible.value && props.target === target && observations.value.includes(row)
  const { siteId, launchId } = target
  saving.value = row.task_id
  saveNotice.value = ''
  error.value = ''
  try {
    const status = await readPersistedCollectionTaskStatus({ siteId, launchId }, row.task_id, active.signal)
    if (!isCurrent()) return
    if (status?.site_id !== siteId || status.launch_id !== launchId || status.operation !== 'AC_FIT_AP_RESOURCES'
      || status.task_id !== row.task_id || status.session_id !== row.session_id || status.state !== 'COMPLETED'
      || status.outcome !== 'OBSERVED' || status.fact_count !== row.fact_count || status.completed_at_ns !== row.observed_at_ns) {
      error.value = '任务回读与该条 AC/FIT-AP 历史不一致，未保存 Raw。'
      return
    }
    const result = await downloadBackendResource({
      apiPath: '/api/v2/integer/tasks/history/' + row.task_id + '/raw',
      query: { site_id: siteId, requested_launch_id: launchId, session_id: row.session_id, receipt_sha256: row.raw_receipt_sha256 },
      suggestedName: 'netconsole-v2-task-' + row.task_id + '.raw',
      filters: [{ name: 'V2 Raw 文件', extensions: ['raw'] }],
    })
    if (!isCurrent()) return
    if (result.status === 'saved') saveNotice.value = 'Raw 已保存。'
    else if (result.status === 'started') saveNotice.value = '浏览器已开始下载。'
    else if (result.status === 'failed') error.value = result.error || 'Raw 保存失败，可重试。'
  } catch (cause) {
    if (isCurrent()) error.value = cause instanceof Error ? cause.message : 'Raw 保存失败，可重试。'
  } finally {
    if (saveCheck === active) {
      saveCheck = undefined
      saving.value = undefined
    }
  }
}

async function load(next = false) {
  request?.abort()
  const active = request = new AbortController()
  if (!next) {
    resetSave()
    beforeNs = closedHistoryEnd.value ?? props.closedAtNs ?? currentEndNs
    page.value = undefined
    pageNumber.value = 0
  }
  const start = BigInt(beforeNs) - BigInt(days.value) * 86_400_000_000_000n
  const fromNs = String(start > 0n ? start : 0n)
  loading.value = true
  error.value = ''
  try {
    const range = {
      fromNs, beforeNs, after: next ? page.value?.next_cursor : undefined, signal: active.signal,
    }
    const target = props.target
    const result = await ('fitApId' in target
      ? getFitApAssignmentConnectionHistoryPage(target, range) : getAcFitApConnectionHistoryPage(target, range))
    if (!active.signal.aborted) {
      if (next) resetSave()
      error.value = ''
      page.value = result
      pageNumber.value = next ? pageNumber.value + 1 : 1
    }
  } catch {
    if (!active.signal.aborted) error.value = '读取 FIT-AP 连接记录历史失败'
  } finally {
    if (!active.signal.aborted) loading.value = false
  }
}

watch(() => [props.target, days.value, closedHistoryEnd.value], () => void load(), { immediate: true })
watch(visible, (value) => {
  if (!value) {
    request?.abort()
    resetSave()
    emit('close')
  }
})
onBeforeUnmount(() => {
  request?.abort()
  resetSave()
})
</script>

<template>
  <el-dialog v-model="visible" title="FIT-AP 连接记录历史" width="min(960px, 92vw)">
    <template v-if="'fitApId' in target">
      <p>FIT-AP #{{ target.fitApId }} · {{ acName }} #{{ target.acId }} · 归属期 {{ target.assignmentPeriod }}</p>
    </template>
    <template v-else>
      <p><template v-if="apName">{{ apName }} · </template>{{ target.apMac }}</p>
      <p>{{ acName }} · {{ target.role === 'PRIMARY' ? '主管理' : '备用' }} {{ target.address }}</p>
    </template>
    <AcFitApClosedHistoryEnd v-if="closedAtNs || 'fitApId' in target" v-model="closedHistoryEnd"
      :closed-at-ns="closedAtNs ?? currentEndNs" />
    <label>
      采集时间
      <select v-model.number="days">
        <option :value="1">近 24 小时</option>
        <option :value="7">近 7 天</option>
        <option :value="31">近 31 天</option>
      </select>
    </label>
    <p v-if="loading" role="status">正在核实采集证据…</p>
    <p v-if="saveNotice" role="status">{{ saveNotice }}</p>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <div v-if="page" class="connection-history-table" data-testid="ac-fit-ap-connection-history">
      <table v-if="observations.length">
        <thead><tr><th>采集时间</th><th v-if="'fitApId' in target">当次 AC 地址</th><th>当次 AP / APID</th><th>连接记录状态</th><th>记录 IP</th><th>设备记录时间</th><th>任务 / 会话</th><th>证据</th></tr></thead>
        <tbody>
          <tr v-for="row in observations" :key="`${row.observed_at_ns}:${row.task_id}`">
            <td>{{ observationTime(row.observed_at_ns) }}</td>
            <td v-if="hasCapturedEndpoint(row)">{{ row.role === 'PRIMARY' ? '主管理' : '备用' }} {{ row.address }} #{{ row.address_id }}</td>
            <template v-if="row.record">
              <td>
                {{ row.record.ap_name }} / {{ row.record.apid }}<template v-if="row.fit_ap_id !== undefined"> · FIT-AP ID {{ row.fit_ap_id }}</template>
                <template v-if="row.fit_ap_assignment_period !== undefined"> · 归属期 {{ row.fit_ap_assignment_period }}</template>
              </td>
              <td>{{ row.record.state }}</td>
              <td>{{ row.record.ip || '—' }}</td>
              <td>{{ row.record.device_time }}</td>
            </template>
            <td v-else colspan="4">{{ reasons[row.reason || ''] || '证据不可用' }}</td>
            <td>{{ row.task_id }} / {{ row.session_id }}</td>
            <td><el-button v-if="canSaveRaw(row)" type="primary" link :disabled="saving !== undefined"
              @click="saveRaw(row)">{{ saving === row.task_id ? '保存中…' : '另存当次 AC Raw' }}</el-button></td>
          </tr>
        </tbody>
      </table>
      <p v-else-if="'fitApId' in target">本页暂无符合该归属期的已核实记录。</p>
      <p v-else>该采集时间范围无完整 AC 资源历史。</p>
      <div class="history-pagination">
        <span>第 {{ pageNumber }} 页（每页最多 16 条）</span>
        <el-button v-if="page.next_cursor" :disabled="loading" @click="load(true)">下一页</el-button>
      </div>
    </div>
  </el-dialog>
</template>

<style scoped>
.connection-history-table { overflow-x: auto; }
.history-pagination { align-items: center; display: flex; justify-content: space-between; margin-top: 8px; }
table { border-collapse: collapse; margin: 12px 0; width: 100%; }
th, td { border-bottom: 1px solid var(--el-border-color-light); padding: 8px; text-align: left; }
</style>
