<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Connection } from '@element-plus/icons-vue'
import PageFrame from './PageFrame.vue'
import GridTable from './GridTable.vue'
import MetricChart from './MetricChart.vue'
import NcStatusTag from '../../src/components/NcStatusTag.vue'
import { metrics } from './fixtures'

defineProps<{ section: string; panel: string; active: boolean }>()
const emit = defineEmits<{ panel: [value: string] }>()
const sections = [
  { name:'云桥 → 星港', aps:['AP-YQ-01','AP-XG-07'] },
  { name:'星港 → 松源', aps:['AP-XG-08','AP-SY-01'] },
] as const
const segment = ref(0)
const ap = ref<string>(sections[0].aps[0])
const train = ref('0701')
const minutes = ref(15)
const sample = ref(0)
const times = computed(() => Array.from({ length:minutes.value + 1 }, (_,i) => {
  const minute = 585 - minutes.value + i
  return `${String(Math.floor(minute / 60)).padStart(2, '0')}:${String(minute % 60).padStart(2, '0')}`
}))
watch(segment, value => { ap.value = sections[value]!.aps[0] })
watch([times, ap, train], () => { sample.value = times.value.length - 1 }, { immediate:true })
const backupAp = computed(() => sections[segment.value]!.aps.find(id => id !== ap.value))
const series = computed(() => metrics.map((metric, index) => {
  const offset = segment.value * 2 + (train.value === '0702' ? 4 : 0) + (sections[segment.value]!.aps[0] === ap.value ? 0 : 3)
  const samples = (backup: boolean) => times.value.map((_,i) => {
    const shift = backup ? 1.35 : 0
    const value = metric.base + Math.sin(i * .64 + index + offset + shift) * metric.scale + Math.cos(i * 1.18 + offset) * metric.scale * .48
      + (backup ? (index === 0 || index === 5 ? -.9 : .65) * metric.scale : 0)
    return Math.round(Math.max(metric.low, Math.min(metric.high, value)))
  })
  return { metric, primary: samples(false), backup: samples(true) }
}))
const rows = computed(() => times.value.map((time,i) => ({ id:String(i),cells:[time,...series.value.map(s => s.primary[i] ?? '—')] })).reverse())
function select(index: number) {
  sample.value = index
  emit('panel','open')
}
</script>

<template>
  <PageFrame :panel="panel" context="链路上下文" @panel="emit('panel',$event)">
    <header class="page-heading"><div><h1>MESH 分析</h1><p>区间无线链路与主备信号时间轴</p></div><NcStatusTag status="ONLINE" label="样本可用" /></header>
    <div class="filters">
      <label>区间<select v-model.number="segment" aria-label="区间"><option v-for="(item,i) in sections" :key="item.name" :value="i">{{ item.name }}</option></select></label>
      <label>AP<select v-model="ap" aria-label="AP"><option v-for="item in sections[segment]?.aps" :key="item">{{ item }}</option></select></label>
      <label>列车<select v-model="train" aria-label="列车"><option>0701</option><option>0702</option></select></label>
      <label>时间范围<select v-model.number="minutes" aria-label="时间范围"><option :value="5">最近 5 分钟</option><option :value="15">最近 15 分钟</option><option :value="30">最近 30 分钟</option></select></label>
    </div>
    <template v-if="section === '链路时间轴'">
      <div class="timeline-controls">
        <span class="legend"><i></i>主链路 <i></i>备链路</span>
        <label>采样时间 <input v-model.number="sample" aria-label="采样时间" type="range" min="0" :max="times.length - 1"><output class="mono">{{ times[sample] }}</output></label>
      </div>
      <div class="metric-grid">
        <MetricChart v-for="item in series" :key="item.metric.key" v-bind="item" :times="times" :sample="sample" @sample="select" />
      </div>
    </template>
    <section v-else-if="section === '样本明细'" class="surface">
      <div class="surface-head"><h2>主链路样本</h2><span class="muted">{{ times.length }} 条</span></div>
      <GridTable :columns="['时刻',...metrics.map(m => m.key + ' (' + m.unit + ')')]" :rows="rows" :selected="String(sample)" @select="id => select(Number(id))" />
    </section>
    <section v-else class="surface">
      <div class="surface-head"><h2>指标说明</h2></div>
      <dl class="definitions"><template v-for="metric in metrics" :key="metric.key"><dt>{{ metric.key }} ({{ metric.unit }})</dt><dd>{{ metric.description }}</dd></template></dl>
    </section>
    <template #detail>
      <div class="entity-icon"><Connection /></div><h2>{{ sections[segment]?.name }}</h2><p class="mono muted">{{ train }} 编组 · {{ times[sample] }} UTC+08:00</p>
      <dl class="details"><dt>主链路</dt><dd>{{ ap }}</dd><dt>备链路</dt><dd>{{ backupAp }}</dd><dt>信道频段</dt><dd>5 GHz</dd></dl>
      <section class="detail-section">
        <h3>样本详情 <small>{{ times[sample] }}</small></h3>
        <table><thead><tr><th scope="col">指标</th><th scope="col">主链路</th><th scope="col">备链路</th></tr></thead>
          <tbody><tr v-for="item in series" :key="item.metric.key"><td :title="item.metric.description">{{ item.metric.key }}</td><td class="mono">{{ item.primary[sample] }} {{ item.metric.unit }}</td><td class="mono">{{ item.backup[sample] }} {{ item.metric.unit }}</td></tr></tbody>
        </table>
      </section>
    </template>
  </PageFrame>
</template>
