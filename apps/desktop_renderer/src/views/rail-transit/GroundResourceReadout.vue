<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { getGroundExecutionResources } from '../../api/groundUnattended'
import type { GroundModeResources, GroundResourceAction } from '../../types/groundUnattended'

const props = defineProps<{ siteId: string }>()
const sample = ref<GroundModeResources | null>(null)
const pending = ref(false)
const error = ref('')
let enabled = false
let request: AbortController | null = null

const actionText: Record<GroundResourceAction, string> = {
  NORMAL: '允许启动采集及分析',
  DEFER_ANALYSIS: '暂缓新分析',
  HOLD_NEW_CAPTURE: '暂缓新采集',
  STOP_CAPTURE: '停止接纳新采集',
}
const reasonText: Record<string, string> = {
  WRITE_FAILED: '写入失败', DISK_RESERVE: '触及磁盘预留空间',
  CONNECTION_LIMIT: '连接数达到上限', DURABLE_BACKLOG_LIMIT: '待处理原始定位符达到上限',
  PERSISTENCE_SLOW: '持久化延迟偏高', DISK_SOFT: '磁盘剩余空间偏低',
  RSS_SOFT: '进程内存偏高', CPU_SOFT: '宿主 CPU 偏高', SQLITE_SLOW: 'SQLite 锁等待偏高',
}

function cancel() {
  request?.abort()
  request = null
  pending.value = false
}
async function refresh() {
  if (!enabled || !props.siteId || request) return
  const site = props.siteId
  const controller = new AbortController()
  request = controller
  pending.value = true
  sample.value = null
  error.value = ''
  try {
    const value = await getGroundExecutionResources(site, controller.signal)
    if (request !== controller || props.siteId !== site) return
    if (value.site_id !== site) throw new Error('快照局点不匹配，已丢弃')
    sample.value = value
  } catch (e) {
    if (request === controller) error.value = e instanceof Error ? e.message : '资源快照不可用'
  } finally {
    if (request === controller) {
      request = null
      pending.value = false
    }
  }
}
function activate() {
  if (enabled) return
  enabled = true
  void refresh()
}
function deactivate() {
  enabled = false
  cancel()
}
onMounted(activate)
onActivated(activate)
onDeactivated(deactivate)
onBeforeUnmount(deactivate)
watch(() => props.siteId, () => {
  cancel()
  sample.value = null
  error.value = ''
  void refresh()
})

function format(value: number, unit = '') {
  const rendered = value > 0 && value < .01 ? '< 0.01' : new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value)
  return `${rendered}${unit ? ` ${unit}` : ''}`
}
function bytes(value: number, rate = false) {
  const index = value >= 2 ** 30 ? 3 : value >= 2 ** 20 ? 2 : value >= 2 ** 10 ? 1 : 0
  const units = ['B', 'KiB', 'MiB', 'GiB']
  return format(value / (1024 ** index), units[index] + (rate ? '/s' : ''))
}
function measured(value: number | null | undefined, render: (n: number) => string = format) {
  return value === null || value === undefined ? '未测量' : render(value)
}
const rows = computed(() => {
  const s = sample.value
  return [
    ['宿主 CPU', measured(s?.cpu_percent, n => format(n, '%'))],
    ['后端进程 RSS', measured(s?.rss_bytes, n => bytes(n))],
    ['采集文件系统剩余空间', measured(s?.disk_free_bytes, n => bytes(n))],
    ['待处理原始数据定位符', measured(s?.queue_depth)],
    ['已确认写入速率', measured(s?.raw_write_bytes_per_second, n => bytes(n, true))],
    ['持久化延迟', measured(s?.raw_write_latency_ms, n => format(n, 'ms'))],
    ['网络连接数', measured(s?.network_connections)],
    ['SQLite 锁等待', measured(s?.sqlite_lock_wait_ms, n => format(n, 'ms'))],
    ['采集延迟', measured(s?.collection_delay_ms, n => format(n, 'ms'))],
  ]
})
</script>

<template>
  <section class="resource-readout" aria-label="隔离运行资源">
    <header>
      <h2>隔离运行资源</h2>
      <el-button data-test="refresh-resources" :disabled="pending" :loading="pending" @click="refresh">刷新快照</el-button>
    </header>
    <p v-if="sample">观测时间：<time :datetime="sample.sampled_at">{{ new Date(sample.sampled_at).toLocaleString() }}</time>。不定时查询。</p>
    <p v-else-if="pending" role="status">正在读取资源快照</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="sample?.pressure_action">
      本次采样判断：{{ actionText[sample.pressure_action] }}
      <span v-if="sample.pressure_reasons.length">（{{ sample.pressure_reasons.map(reason => reasonText[reason] || reason).join('、') }}）</span>
    </p>
    <dl v-if="sample">
      <template v-for="[metric, value] in rows" :key="metric">
        <dt>{{ metric }}</dt><dd>{{ value }}</dd>
      </template>
    </dl>
  </section>
</template>

<style scoped>
.resource-readout { margin-block-start: 1.25rem; padding-block-start: .75rem; border-block-start: 1px solid var(--el-border-color); }
header { display: flex; flex-wrap: wrap; align-items: center; gap: 1rem; }
h2 { font-size: 1.05rem; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: .3rem 1rem; }
dd { margin: 0; font-variant-numeric: tabular-nums; }
</style>
