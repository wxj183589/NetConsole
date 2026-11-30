<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { init, use, type EChartsType } from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, MarkLineComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { createNetConsoleAxisStyle, createNetConsoleTooltipStyle, readNetConsoleChartTokens } from '../../src/theme/echarts'

use([LineChart, GridComponent, MarkLineComponent, TooltipComponent, CanvasRenderer])
const props = defineProps<{
  metric: { key: string; unit: string; low: number; high: number; description: string }
  times: string[]
  primary: number[]
  backup: number[]
  sample: number
}>()
const emit = defineEmits<{ sample: [index: number] }>()
const canvas = ref<HTMLDivElement>()
let chart: EChartsType | undefined
let observer: ResizeObserver | undefined

function draw() {
  if (!chart) return
  const theme = readNetConsoleChartTokens()
  const axis = createNetConsoleAxisStyle(theme)
  chart.setOption({
    animation: false,
    color: [theme.primary, theme.warning],
    grid: { top: 8, bottom: 24, left: 49, right: 20 },
    tooltip: { ...createNetConsoleTooltipStyle(theme), trigger: 'axis', valueFormatter: (v: unknown) => `${v} ${props.metric.unit}` },
    xAxis: { ...axis, type: 'category', boundaryGap: false, data: props.times, axisLabel: { ...axis.axisLabel, hideOverlap: true, interval: Math.max(0, Math.ceil(props.times.length / 6) - 1) } },
    yAxis: { ...axis, type: 'value', min: props.metric.low, max: props.metric.high, interval: (props.metric.high - props.metric.low) / 5 },
    series: [
      { type: 'line', name: '主链路', showSymbol: false, data: props.primary, markLine: { silent: true, label: { show: false }, symbol: 'none', lineStyle: { color: theme.textSecondary }, data: [{ xAxis: props.sample }] } },
      { type: 'line', name: '备链路', showSymbol: false, lineStyle: { type: 'dashed' }, data: props.backup },
    ],
  })
}

onMounted(() => {
  if (!canvas.value) return
  chart = init(canvas.value)
  chart.getZr().on('click', event => {
    if (!chart?.containPixel({ gridIndex: 0 }, [event.offsetX, event.offsetY])) return
    const index = chart.convertFromPixel({ xAxisIndex: 0 }, event.offsetX) as number
    if (Number.isInteger(index)) emit('sample', index)
  })
  observer = new ResizeObserver(() => chart?.resize())
  observer.observe(canvas.value)
  draw()
})
watch(() => [props.times, props.primary, props.backup, props.sample], draw)
onUnmounted(() => { observer?.disconnect(); chart?.dispose() })
</script>

<template>
  <figure class="metric">
    <figcaption><span :title="metric.description">{{ metric.key }} <small>{{ metric.unit }}</small></span><strong class="mono">{{ primary[sample] }}</strong></figcaption>
    <div ref="canvas" class="chart" :aria-label="metric.key + ' 主备链路时间图'" role="img"></div>
  </figure>
</template>
