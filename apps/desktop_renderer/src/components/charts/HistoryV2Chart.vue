<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { EChartsType } from 'echarts/core'
import { readNetConsoleChartTokens, subscribeNetConsoleChartTheme } from '../../theme/echarts'
import { buildHistoryV2ChartOption, buildHistoryV2MarkLineOption, findHistoryV2AppendChunks, type HistoryV2ChartSeriesData } from './historyV2Chart'
import { createTimeChartInitOptions } from './multiSeriesTimeChart'
import type { HistoryV2Result, HistoryV2Track, HistoryV2Viewport } from '../../types/historyV2'

const props = withDefaults(defineProps<{
  result: HistoryV2Result | null
  title: string
  track?: HistoryV2Track | null
  viewport?: HistoryV2Viewport | null
  compact?: boolean
  active?: boolean
  selectedTime?: string | null
}>(), { track: null, viewport: null, compact: false, active: true, selectedTime: null })

const emit = defineEmits<{
  'select-time': [time: string]
  'pointer-change': [time: string | null]
  'viewport-change': [value: { start_time: string; end_time: string }]
}>()

const container = ref<HTMLDivElement | null>(null)
let chart: EChartsType | null = null
let resizeObserver: ResizeObserver | null = null
let unsubscribeTheme: (() => void) | null = null
let applyingViewport = false
let previousSeriesData: HistoryV2ChartSeriesData[] = []
let lastWidth = 0

onMounted(async () => {
  const [core, charts, components, renderers] = await Promise.all([
    import('echarts/core'), import('echarts/charts'), import('echarts/components'), import('echarts/renderers'),
  ])
  core.use([
    charts.LineChart,
    components.GridComponent,
    components.LegendComponent,
    components.TooltipComponent,
    components.DataZoomComponent,
    components.MarkLineComponent,
    components.ToolboxComponent,
    components.TitleComponent,
    renderers.CanvasRenderer,
  ])
  await nextTick()
  if (!container.value) return
  chart = core.init(container.value, undefined, createTimeChartInitOptions(props.result?.points.length || 0, { useDirtyRect: false }))
  chart.on('datazoom', handleDataZoom)
  chart.on('click', handleClick)
  chart.on('updateAxisPointer', handleAxisPointer)
  unsubscribeTheme = subscribeNetConsoleChartTheme(() => render(true))
  resizeObserver = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(resize)
  resizeObserver?.observe(container.value)
  window.addEventListener('resize', resize)
  render()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', resize)
  resizeObserver?.disconnect()
  unsubscribeTheme?.()
  chart?.off('datazoom', handleDataZoom)
  chart?.off('click', handleClick)
  chart?.off('updateAxisPointer', handleAxisPointer)
  chart?.dispose()
  chart = null
  previousSeriesData = []
})

watch(() => [
  props.result?.points,
  props.result?.events,
  props.result?.full_start_time,
  props.result?.full_end_time,
  props.result?.query.start_time,
  props.result?.query.end_time,
  props.result?.query.resolution,
  props.track?.metric,
  props.track?.kind,
  props.track?.source_id,
  props.title,
  props.viewport?.start_time,
  props.viewport?.end_time,
], () => render())
watch(() => props.selectedTime, updateSelectedTime)

function render(force = false): void {
  if (!chart) return
  if (!props.result) {
    previousSeriesData = []
    chart.clear()
    return
  }
  lastWidth = container.value?.clientWidth || 0
  const option = buildHistoryV2ChartOption(readNetConsoleChartTokens(), props.result, props.title, props.selectedTime, props.track, props.viewport, lastWidth) as Record<string, unknown> & { series: (HistoryV2ChartSeriesData & { markLine?: unknown })[] }
  const appendChunks = force ? null : findHistoryV2AppendChunks(previousSeriesData, option.series)
  if (appendChunks) {
    // ECharts' ordinary line updates through setOption. Stable IDs preserve the existing series.
    const changed = new Set(appendChunks.map((chunk) => chunk.series_index))
    const series = option.series.map((item, index) => ({
      id: item.id, connectNulls: false, markLine: item.markLine, ...(changed.has(index) ? { data: item.data } : {}),
    }))
    const { series: _series, ...baseOption } = option
    chart.setOption({ ...baseOption, series }, { lazyUpdate: true })
  } else {
    chart.setOption(option, { replaceMerge: ['series', 'yAxis', 'dataZoom'] })
  }
  previousSeriesData = option.series
}

function updateSelectedTime(): void {
  const seriesId = previousSeriesData[0]?.id
  if (!chart || !props.result || seriesId === undefined) return
  chart.setOption({
    series: [{ id: seriesId, markLine: buildHistoryV2MarkLineOption(readNetConsoleChartTokens(), props.result, props.selectedTime, props.track) || { data: [] } }],
  }, { lazyUpdate: true })
}

function resize(): void {
  if (!chart || !container.value?.clientWidth) return
  chart.resize()
  if (container.value.clientWidth !== lastWidth) render()
}

function handleClick(raw: unknown): void {
  if (!props.active) return
  const value = (raw as { value?: [string | number, number | null]; data?: { value?: [string | number, number | null] } }).value
    || (raw as { data?: { value?: [string | number, number | null] } }).data?.value
  if (typeof value?.[0] === 'string') emit('select-time', value[0])
  if (typeof value?.[0] === 'number') emit('select-time', new Date(value[0]).toISOString())
}

function handleDataZoom(raw: unknown): void {
  if (!props.result || applyingViewport || !props.active) return
  type Zoom = { startValue?: string | number; endValue?: string | number; start?: number; end?: number }
  const event = raw as Zoom & { batch?: Zoom[] }
  const value = event.batch?.[0] || event
  const fullStart = Date.parse(props.result.full_start_time)
  const fullEnd = Date.parse(props.result.full_end_time)
  const fromPercent = (percent: number): number => fullStart + (fullEnd - fullStart) * percent / 100
  const start = value.startValue ?? fromPercent(value.start ?? NaN)
  const end = value.endValue ?? fromPercent(value.end ?? NaN)
  const toMillis = (item: string | number): number => typeof item === 'string' ? Date.parse(item) : item
  const startMillis = toMillis(start)
  const endMillis = toMillis(end)
  if (!Number.isFinite(startMillis) || !Number.isFinite(endMillis) || endMillis <= startMillis) return
  applyingViewport = true
  emit('viewport-change', { start_time: new Date(startMillis).toISOString(), end_time: new Date(endMillis).toISOString() })
  applyingViewport = false
}

function handleAxisPointer(raw: unknown): void {
  if (!props.active) return
  const value = (raw as { axesInfo?: Array<{ value?: string | number }> }).axesInfo?.[0]?.value
  if (typeof value === 'string') emit('pointer-change', value)
  else if (typeof value === 'number') emit('pointer-change', new Date(value).toISOString())
}
</script>

<template>
  <div :class="['history-v2-chart', { 'history-v2-chart--compact': compact }]"><div ref="container" class="history-v2-chart__canvas" /><el-empty v-if="!result?.points.length" description="暂无可用数据" :image-size="56" /></div>
</template>

<style scoped>
.history-v2-chart{position:relative;width:100%;height:100%;min-height:360px}.history-v2-chart__canvas{width:100%;height:100%;min-height:360px}.history-v2-chart--compact,.history-v2-chart--compact .history-v2-chart__canvas{min-height:120px}.history-v2-chart :deep(.el-empty){position:absolute;inset:0;pointer-events:none}
</style>
