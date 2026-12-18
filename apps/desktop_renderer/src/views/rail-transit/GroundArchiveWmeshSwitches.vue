<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { apiRequest } from '../../api/client'

interface WmeshSwitch {
  id: number; event_type: 'MESH_ACTIVELINK_SWITCH'; device_uuid: string
  run_id: string; train_id: string; mr_role: string; section: string
  receive_time: string; device_time: string; event_time: string; event_time_source: string
  previous_peer_mac: string; peer_mac: string; data_quality: string
  raw_file_id: string | null; raw_line_number: number | null
  direction_status: 'reported' | 'undetermined'; evidence_flags: string[]
}
interface SwitchPage {
  site_id: string; mr_id: string; start_time: string; end_time: string
  clock_basis: 'RECEIVE_TIME'; source_mode: 'archive-read-only'; source_type: 'WMESH_SYSLOG'
  truncated: boolean; items: WmeshSwitch[]
}
const props = defineProps<{ siteId: string; mrId: string; startTime: string; endTime: string }>()
const scope = computed(() => {
  const { siteId, mrId, startTime, endTime } = props
  const span = Date.parse(endTime) - Date.parse(startTime)
  if (!siteId || !mrId || ['all', '*'].includes(mrId.toLowerCase()) || !Number.isFinite(span) || span <= 0 || span > 86_400_000) return null
  return { siteId, mrId, startTime, endTime }
})
const state = ref<SwitchPage | null>(null)
const error = ref('')
const loading = ref(false)
let controller: AbortController | null = null
watch(scope, () => { controller?.abort(); state.value = null; error.value = ''; loading.value = false }, { flush: 'sync' })
onBeforeUnmount(() => controller?.abort())
const flagLabel: Record<string, string> = {
  RAW_LOCATOR_MISSING: '缺原记录位置',
  SOURCE_QUALITY_NOT_COMPLETE: '原记录质量未确认',
  PEER_CONFLICT: '切出与切入 Peer 相同',
  PEER_MISSING_OR_INVALID: '切出或切入 Peer 缺失或无效',
  RECEIVE_CLOCK_OVERLAP: '同一接收时刻有多条记录，次序未定',
}

async function readSwitches() {
  const key = scope.value
  if (!key || loading.value) return
  controller?.abort()
  const signal = (controller = new AbortController()).signal
  loading.value = true
  error.value = ''
  state.value = null
  try {
    const query = new URLSearchParams({
      expected_site_id: key.siteId, mr_id: key.mrId, start_time: key.startTime, end_time: key.endTime,
    })
    const data = await apiRequest<SwitchPage>(
      `/api/rail-transit/ground-unattended/history-v2/archive/wmesh-switches?${query}`,
      { signal, cache: 'no-store' },
    )
    if (signal.aborted || scope.value !== key) return
    if (data.source_mode !== 'archive-read-only' || data.source_type !== 'WMESH_SYSLOG'
        || data.site_id !== key.siteId || data.mr_id !== key.mrId || data.start_time !== key.startTime
        || data.end_time !== key.endTime || data.clock_basis !== 'RECEIVE_TIME' || !Array.isArray(data.items)
        || data.items.length > 100 || data.items.some(row => row.device_uuid !== key.mrId
          || row.event_type !== 'MESH_ACTIVELINK_SWITCH')) {
      throw new Error('归档切换证据来源或查询范围不一致，未显示数据')
    }
    state.value = data
  } catch (cause) {
    if (!signal.aborted) error.value = cause instanceof Error ? cause.message : '归档切换证据不可读'
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
</script>

<template>
  <section aria-label="归档 WMESH 切换证据">
    <h3>WMESH 主链路切换证据</h3>
    <p>只读原 WMESH 明确报告的切换记录，按接收时间筛选；缺少明确接收时区的记录不定位。不用快照变化推断切换，不推断行车方向、连接时长或丢包因果。</p>
    <button v-if="scope" type="button" :disabled="loading" @click="readSwitches">读取可视窗口的 WMESH 切换</button>
    <p v-else>请先输入一个归档 MR 设备标识，并将可视窗口缩到 24 小时内。</p>
    <p v-if="loading" role="status">正在读取切换证据…</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <template v-if="state">
      <p v-if="state.truncated">最多显示前 100 条。缩小接收时间窗口可查看其他记录。</p>
      <p v-if="!state.items.length">此接收窗口没有可定位的明确切换记录，不代表没有切换。</p>
      <details v-for="row in state.items" :key="row.id">
        <summary>
          #{{ row.id }} · 接收 {{ row.receive_time }} · {{ row.train_id || '车辆未记载' }}
          · {{ row.direction_status === 'reported' ? `${row.previous_peer_mac} → ${row.peer_mac}` : '切出/切入关系未定' }}
        </summary>
        <p>采集任务：{{ row.run_id || '未记载' }} · MR：{{ row.device_uuid }} · 角色原值：{{ row.mr_role || '未记载' }}</p>
        <p>切出 Peer：{{ row.previous_peer_mac || '未记载' }} · 切入 Peer：{{ row.peer_mac || '未记载' }} · 区间标签：{{ row.section || '未记载' }}</p>
        <p>设备钟（归档原样）：{{ row.device_time || '未记载' }} · 投影时间（归档原样）：{{ row.event_time || '未记载' }} · 投影时钟来源：{{ row.event_time_source || '未记载' }}</p>
        <p>原记录位置：{{ row.raw_file_id && row.raw_line_number !== null ? `${row.raw_file_id}#${row.raw_line_number}` : '未记载' }} · 数据质量：{{ row.data_quality || '未记载' }}</p>
        <p v-if="row.evidence_flags.length">{{ row.evidence_flags.map(flag => flagLabel[flag] || '证据未定').join('；') }}</p>
      </details>
    </template>
  </section>
</template>
