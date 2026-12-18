<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ rows: Record<string, unknown>[] }>()
type End = 'TC1' | 'TC2' | '未明确端'
const ends: End[] = ['TC1', 'TC2', '未明确端']
function recordedEnd(row: Record<string, unknown>): End {
  const label = String(row.car_end_label ?? '').trim().toUpperCase()
  const raw = String(row.car_end ?? '').trim().toUpperCase()
  const fromRaw = raw === 'CT' ? 'TC1' : raw === 'CW' ? 'TC2' : ''
  if ((raw && !fromRaw) || (label && fromRaw && label !== fromRaw)) return '未明确端'
  const end = label || fromRaw
  return end === 'TC1' || end === 'TC2' ? end : '未明确端'
}
const groups = computed(() => {
  const counts = { TC1: [0, 0], TC2: [0, 0], 未明确端: [0, 0] }
  for (const row of props.rows) {
    const pair = counts[recordedEnd(row)]
    pair[1]++
    if (typeof row.rssi === 'number' && Number.isFinite(row.rssi)) pair[0]++
  }
  return ends.map(end => ({ end, observed: counts[end][0], total: counts[end][1] }))
})
</script>

<template>
  <section aria-label="状态变化记录的信号证据">
    <strong>本次返回 {{ rows.length }} 条状态变化记录</strong>
    <p>有 RSSI 的记录数 / 该端返回记录数：</p>
    <ul><li v-for="g in groups" :key="g.end">{{ g.end }}：{{ g.total ? `${g.observed} / ${g.total}` : '无记录' }}</li></ul>
    <small>仅统计下表，不代表全部采样或丢包率；缺少 RSSI 不代表离线。</small>
  </section>
</template>

<style scoped>
section{margin:8px 0;color:var(--el-text-color-regular)}p,ul{margin:4px 0}ul{display:flex;flex-wrap:wrap;gap:18px;padding:0;list-style:none}
</style>
