<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import {
  getAcFitApConnectionHistoryPage, type AcFitApConnectionHistoryPage, type AcFitApConnectionHistoryTarget,
} from '../../api/v2AcFitApConnectionHistory'

const props = defineProps<{ target: AcFitApConnectionHistoryTarget; apName: string; acName: string }>()
const emit = defineEmits<{ close: [] }>()

const visible = ref(true)
const page = ref<AcFitApConnectionHistoryPage>()
const observations = ref<AcFitApConnectionHistoryPage['observations']>([])
const loading = ref(false)
const error = ref('')
const days = ref(1)
let beforeNs = ''
let request: AbortController | undefined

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

async function load(next = false) {
  request?.abort()
  const active = request = new AbortController()
  if (!next) {
    beforeNs = String(BigInt(Date.now()) * 1_000_000n)
    page.value = undefined
    observations.value = []
  }
  const fromNs = String(BigInt(beforeNs) - BigInt(days.value) * 86_400_000_000_000n)
  loading.value = true
  error.value = ''
  try {
    const result = await getAcFitApConnectionHistoryPage(props.target, {
      fromNs, beforeNs, after: next ? page.value?.next_cursor : undefined, signal: active.signal,
    })
    if (!active.signal.aborted) {
      page.value = result
      observations.value = [...observations.value, ...result.observations]
    }
  } catch {
    if (!active.signal.aborted) error.value = '读取 FIT-AP 连接记录历史失败'
  } finally {
    if (!active.signal.aborted) loading.value = false
  }
}

watch(() => [props.target, days.value], () => void load(), { immediate: true })
watch(visible, (value) => {
  if (!value) {
    request?.abort()
    emit('close')
  }
})
onBeforeUnmount(() => request?.abort())
</script>

<template>
  <el-dialog v-model="visible" title="FIT-AP 连接记录历史" width="min(960px, 92vw)">
    <p>{{ apName }} · {{ target.apMac }}</p>
    <p>{{ acName }} · {{ target.role === 'PRIMARY' ? '主管理' : '备用' }} {{ target.address }}</p>
    <label>
      采集时间
      <select v-model.number="days">
        <option :value="1">近 24 小时</option>
        <option :value="7">近 7 天</option>
        <option :value="31">近 31 天</option>
      </select>
    </label>
    <p v-if="loading" role="status">正在核实采集证据…</p>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <div v-if="page" class="connection-history-table" data-testid="ac-fit-ap-connection-history">
      <table v-if="observations.length">
        <thead><tr><th>采集时间</th><th>当次 AP / APID</th><th>连接记录状态</th><th>记录 IP</th><th>设备记录时间</th><th>任务 / 会话</th></tr></thead>
        <tbody>
          <tr v-for="row in observations" :key="row.task_id">
            <td>{{ observationTime(row.observed_at_ns) }}</td>
            <template v-if="row.record">
              <td>{{ row.record.ap_name }} / {{ row.record.apid }}</td>
              <td>{{ row.record.state }}</td>
              <td>{{ row.record.ip || '—' }}</td>
              <td>{{ row.record.device_time }}</td>
            </template>
            <td v-else colspan="4">{{ reasons[row.reason || ''] || '证据不可用' }}</td>
            <td>{{ row.task_id }} / {{ row.session_id }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else>该采集时间范围无完整 AC 资源历史。</p>
      <el-button v-if="page.next_cursor" :disabled="loading" @click="load(true)">下一页</el-button>
    </div>
  </el-dialog>
</template>

<style scoped>
.connection-history-table { overflow-x: auto; }
table { border-collapse: collapse; margin: 12px 0; width: 100%; }
th, td { border-bottom: 1px solid var(--el-border-color-light); padding: 8px; text-align: left; }
</style>
