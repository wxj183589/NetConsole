<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { HistoryV2Point, HistoryV2Result } from '../../types/historyV2'

const props = defineProps<{ result: HistoryV2Result; point: HistoryV2Point | null }>()
const anchor = ref<HistoryV2Point | null>(null)
watch(() => props.result, () => { anchor.value = null }, { flush: 'sync' })
// A projected Z alone is not evidence of the original zone. Preserve the
// original fractional precision for inclusive window comparisons, not chart pixels.
function clock(projected: string, original?: string) {
  const match = original?.match(/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})$/i)
  if (!match || match[2] === '-00:00' || !/(Z|[+-]\d{2}:\d{2})$/i.test(projected)) return null
  const ms = Date.parse(original!.replace(' ', 'T'))
  if (!Number.isFinite(ms) || ms !== Date.parse(projected)) return null
  return { ms, tail: Number((match[1] || '').padEnd(9, '0').slice(3)) }
}
const eligible = computed(() => {
  const p = props.point
  return p?.metric === 'ping_loss' && p.source_id === 'ground.fleet_ping' &&
    p.data_quality === 'aggregated' && p.unit === '%' && p.value !== null &&
    p.value > 0 && p.value <= 100 && clock(p.timestamp, p.archive_timestamp) &&
    p.raw_ref?.startsWith('archive://index.sqlite#ground_unattended_ping_summaries/bucket_start=')
})
const nearby = computed(() => {
  if (!anchor.value) return []
  const start = clock(anchor.value.timestamp, anchor.value.archive_timestamp)
  if (!start) return []
  return props.result.events.flatMap(event => {
    if (event.source_id !== 'ground.archive.events' || event.time_semantic !== 'event_time') return []
    const time = clock(event.timestamp, event.archive_timestamp)
    if (!time || Math.abs(time.ms - start.ms) > 5001) return []
    const ns = (time.ms - start.ms) * 1_000_000 + time.tail - start.tail
    return Math.abs(ns) <= 5_000_000_000 ? [{ event, delta: ns / 1_000_000 }] : []
  }).sort((a, b) => a.delta - b.delta || a.event.event_id.localeCompare(b.event.event_id))
})
</script>

<template>
  <aside v-if="eligible || anchor" aria-label="丢包时间桶附近事件">
    <button v-if="eligible" type="button" @click="anchor = point">查看邻近事件：{{ point?.timestamp }} 丢包桶</button>
    <template v-if="anchor">
      <p>局点 {{ result.verifiedOverviewSite }} · {{ result.query.mr_id || '局点总览' }} · 桶起点 {{ anchor.archive_timestamp }} · 丢包率 {{ anchor.value }}%。这是汇总桶，不是单包丢失时刻。</p>
      <p>汇总索引：<code>{{ anchor.raw_ref }}</code></p>
      <p>仅比较本次查询已返回的归档事件时间与桶起点（含前后 5 秒），仅纳入原记录明确给出时区偏移的时间；按默认时区换算及来源不明的时间不参与。未经跨源时钟校准，不代表设备归属或因果关系。</p>
      <p v-if="result.events_truncated" role="status">归档事件已达到读取上限，本次比较未涵盖全部事件。缩小查询范围后可重新读取证据。</p>
      <p v-if="!nearby.length">已返回事件中没有匹配项，不代表没有事件。</p>
      <template v-else>
        <p>匹配 {{ nearby.length }} 条，按事件时间显示前 {{ Math.min(nearby.length, 20) }} 条。</p>
        <ul><li v-for="{ event, delta } in nearby.slice(0, 20)" :key="event.event_id">
          {{ event.archive_timestamp }}（{{ delta > 0 ? '+' : '' }}{{ delta }} ms） · {{ event.label }} ·
          归档索引：<code>{{ event.raw_ref || '未提供' }}</code>
        </li></ul>
      </template>
      <button type="button" @click="anchor = null">收起邻近事件</button>
    </template>
  </aside>
</template>
