<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref, watch } from 'vue'
import type { EChartsType } from 'echarts/core'
import type { MeshPairedLink } from '../../api/meshAnalysis'
import { createTimeChartInitOptions } from '../charts/multiSeriesTimeChart'
import { createNetConsoleAxisStyle, createNetConsoleTooltipStyle, readNetConsoleChartTokens, subscribeNetConsoleChartTheme } from '../../theme/echarts'
import { meshTimestampMillis } from './meshChartViewport'

const props = defineProps<{ rows: MeshPairedLink[] }>()
const container = ref<HTMLElement>()
const error = ref('')
const sides = ['a', 'b'] as const
const roles = ['未知', '主链', '备链']
let chart: EChartsType | undefined
let observer: ResizeObserver | undefined
let unsubscribe: (() => void) | undefined
let disposed = false

function render() {
  if (!chart) return
  const theme = readNetConsoleChartTokens()
  const axis = createNetConsoleAxisStyle(theme)
  const samples = sides.map(side => props.rows.flatMap(row => {
    const sample = row[side]
    const time = meshTimestampMillis(sample?.timestamp)
    return sample && time !== null ? [{ time, sample }] : []
  }))
  const times = samples.flat().map(({ time }) => time)
  const min = times.length ? Math.min(...times) : 0
  const max = times.length ? Math.max(...times) : 1
  const start = min === max ? min - 500 : min
  const end = min === max ? max + 500 : max
  const names = samples.map((points, index) => points[0]?.sample.mr_name || ['MR A', 'MR B'][index])
  const series = samples.flatMap((points, index) => {
    const style = { type: 'scatter' as const, connectNulls: false, itemStyle: { color: theme.series[index] }, symbolSize: 7 }
    return [
      {
        ...style, id: `rssi-${index}`, name: names[index], xAxisIndex: 0, yAxisIndex: 0,
        data: points.flatMap(({ time, sample }) => sample.rssi === null ? [] : [[time, sample.rssi]]),
      },
      {
        ...style, id: `role-${index}`, name: names[index], xAxisIndex: 1, yAxisIndex: 1,
        symbol: index === 0 ? 'circle' : 'diamond',
        data: points.map(({ time, sample }) => [time, sample.link_role === 'ACTIVE' ? 1 : sample.link_role === 'STANDBY' ? 2 : 0]),
      },
    ]
  })
  chart.setOption({
    animation: false,
    legend: { data: names, textStyle: { color: theme.text } },
    tooltip: { ...createNetConsoleTooltipStyle(theme), trigger: 'axis', confine: true },
    axisPointer: { link: [{ xAxisIndex: [0, 1] }] },
    grid: [{ top: 43, bottom: 186, left: 65, right: 24 }, { height: 78, bottom: 59, left: 65, right: 24 }],
    xAxis: [0, 1].map(gridIndex => ({
      ...axis, type: 'time' as const, gridIndex, min: start, max: end,
      axisPointer: { show: true },
    })),
    yAxis: [
      { ...axis, type: 'value', name: 'RSSI', scale: true },
      { ...axis, type: 'category', gridIndex: 1, data: roles, name: '链路状态' },
    ],
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1], filterMode: 'none' },
      { type: 'slider', xAxisIndex: [0, 1], filterMode: 'none', bottom: 7, height: 18 },
    ],
    series,
  }, { replaceMerge: ['series'] })
}

onMounted(async () => {
  try {
    const [core, charts, components, renderers] = await Promise.all([
      import('echarts/core'), import('echarts/charts'), import('echarts/components'), import('echarts/renderers'),
    ])
    if (disposed || !container.value) return
    core.use([charts.ScatterChart, components.GridComponent, components.AxisPointerComponent, components.DataZoomComponent, components.LegendComponent, components.TooltipComponent, renderers.CanvasRenderer])
    chart = core.init(container.value, undefined, createTimeChartInitOptions(props.rows.length, { useDirtyRect: false }))
    render()
    observer = new ResizeObserver(() => chart?.resize())
    observer.observe(container.value)
    unsubscribe = subscribeNetConsoleChartTheme(render)
  } catch {
    if (!disposed) error.value = '双 MR 时间轴加载失败'
  }
})

watch(() => props.rows, render)
onBeforeUnmount(() => {
  disposed = true
  unsubscribe?.()
  observer?.disconnect()
  chart?.dispose()
  chart = undefined
})
</script>

<template>
  <div v-if="error" role="alert">{{ error }}</div>
  <div v-else ref="container" class="mesh-pairing-charts" aria-label="双 MR RSSI 和链路状态时间轴"></div>
</template>

<style scoped>
.mesh-pairing-charts { width: 100%; height: 340px; }
</style>
