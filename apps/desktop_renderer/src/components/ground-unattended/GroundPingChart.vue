<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { EChartsType } from 'echarts/core'
import type { IntegerLiveBucket } from '../../api/v2IntegerUnattended'

import type { GroundApTransition, GroundPingSample, GroundPingSeries } from '../../types/groundUnattended'
import { readNetConsoleChartTokens, subscribeNetConsoleChartTheme } from '../../theme/echarts'
import { groundStatusLabel, groundTransitionContextLabel } from '../../views/rail-transit/groundUnattendedLabels'
import { PING_CHART_COLORS, isPingFailureStatus, isPingUncertainStatus, pingStatusLabel } from './pingChartStatus'

const props = withDefaults(defineProps<{
  series: GroundPingSeries | null
  summary?: {buckets:IntegerLiveBucket[];start_ms:number;end_ms:number}
  followLatest?: boolean
}>(), {
  followLatest: true,
})
const emit = defineEmits<{ 'user-zoom': [] }>()
const rttContainer = ref<HTMLDivElement | null>(null)
const resultContainer = ref<HTMLDivElement | null>(null)
let rttChart: EChartsType | null = null
let resultChart: EChartsType | null = null
let resizeObserver: ResizeObserver | null = null
let unsubscribeTheme: (() => void) | null = null
let disposed = false
let renderFrame: number | null = null
let resizeFrame: number | null = null
let optionsInitialized = false
let programmaticZoom = false

onMounted(async () => {
  const [core, charts, components, renderers] = await Promise.all([
    import('echarts/core'), import('echarts/charts'), import('echarts/components'), import('echarts/renderers'),
  ])
  if (disposed) return
  core.use([
    charts.LineChart, charts.ScatterChart, components.GridComponent, components.TooltipComponent,
    components.DataZoomComponent, components.MarkLineComponent, components.MarkAreaComponent,
    components.LegendComponent, renderers.CanvasRenderer,
  ])
  await nextTick()
  if (disposed) return
  if (rttContainer.value) rttChart = core.init(rttContainer.value)
  if (resultContainer.value) resultChart = core.init(resultContainer.value)
  rttChart?.on?.('datazoom', handleUserZoom)
  resultChart?.on?.('datazoom', handleUserZoom)
  unsubscribeTheme = subscribeNetConsoleChartTheme(scheduleRender)
  resizeObserver = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(scheduleResize)
  if (rttContainer.value) resizeObserver?.observe(rttContainer.value)
  if (resultContainer.value) resizeObserver?.observe(resultContainer.value)
  window.addEventListener('resize', scheduleResize)
  document.addEventListener('visibilitychange', handleVisibilityChange)
  render()
  await nextTick()
  scheduleResize()
})

onBeforeUnmount(() => {
  disposed = true
  if (renderFrame !== null) cancelAnimationFrame(renderFrame)
  if (resizeFrame !== null) cancelAnimationFrame(resizeFrame)
  window.removeEventListener('resize', scheduleResize)
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  resizeObserver?.disconnect()
  unsubscribeTheme?.()
  rttChart?.off?.('datazoom', handleUserZoom)
  resultChart?.off?.('datazoom', handleUserZoom)
  rttChart?.dispose()
  resultChart?.dispose()
})

watch(() => props.series, scheduleRender, { deep: true })
watch(() => props.summary, scheduleRender)
watch(() => props.followLatest, (follow) => {
  if (follow) scheduleRender()
})

function resize(): void {
  rttChart?.resize()
  resultChart?.resize()
}

function scheduleResize(): void {
  if (disposed) return
  if (resizeFrame !== null) cancelAnimationFrame(resizeFrame)
  resizeFrame = requestAnimationFrame(() => {
    resizeFrame = null
    resize()
  })
}

function handleVisibilityChange(): void {
  if (!document.hidden) {
    scheduleRender()
    scheduleResize()
  }
}

function scheduleRender(): void {
  if (disposed || document.hidden) return
  if (renderFrame !== null) cancelAnimationFrame(renderFrame)
  renderFrame = requestAnimationFrame(() => {
    renderFrame = null
    render()
  })
}

function handleUserZoom(): void {
  if (!programmaticZoom) emit('user-zoom')
}

function followLatestWindow(pointCount: number): void {
  if (!props.followLatest || !pointCount) return
  const visibleCount = Math.min(300, pointCount)
  const start = Math.max(0, 100 - visibleCount / pointCount * 100)
  programmaticZoom = true
  const action = { type: 'dataZoom', start, end: 100 }
  rttChart?.dispatchAction?.(action)
  resultChart?.dispatchAction?.(action)
  queueMicrotask(() => { programmaticZoom = false })
}

function render(): void {
  if (!rttChart || !resultChart) return
  const theme = readNetConsoleChartTokens()
  if (props.summary) {
    const summary=props.summary
    const tooltip=(raw:unknown)=>{
      const point=(raw as {data?:{bucket?:IntegerLiveBucket}})?.data?.bucket
      if (!point) return '暂无已提交观察'
      return [new Date(point.start_ms).toLocaleString(),`已观测：${point.observed}`,`未收到回复：${point.lost}`,
        `平均 RTT：${point.mean_rtt_ms===null?'—':point.mean_rtt_ms+' ms'}`,
        `丢包率：${point.loss_percent===null?'未观察':point.loss_percent+'%'}`].join('<br/>')
    }
    const common={animation:false,grid:{left:54,right:24,top:32,bottom:54},tooltip:{trigger:'item',formatter:tooltip},
      ...(!optionsInitialized?{dataZoom:[{type:'inside'},{type:'slider',height:18,bottom:8}]}:{}),
      xAxis:{type:'time',min:summary.start_ms,max:summary.end_ms,axisLabel:{color:theme.textSecondary}}}
    const points=(metric:'mean_rtt_ms'|'loss_percent')=>summary.buckets.map(bucket=>({value:[bucket.start_ms,bucket[metric]],bucket}))
    rttChart.setOption({...common,yAxis:{type:'value',name:'平均 RTT (ms)',min:0,axisLabel:{color:theme.textSecondary},
      splitLine:{lineStyle:{color:theme.border}}},series:[{name:'平均 RTT',type:'line',showSymbol:false,connectNulls:false,
      data:points('mean_rtt_ms'),lineStyle:{color:PING_CHART_COLORS.rtt}}]}, {replaceMerge:['series','yAxis'],lazyUpdate:true})
    resultChart.setOption({...common,yAxis:{type:'value',name:'已观测丢包率 (%)',min:0,max:100,axisLabel:{color:theme.textSecondary},
      splitLine:{lineStyle:{color:theme.border}}},series:[{name:'桶内丢包率',type:'line',showSymbol:false,connectNulls:false,
      data:points('loss_percent'),lineStyle:{color:PING_CHART_COLORS.failure}}]}, {replaceMerge:['series','yAxis'],lazyUpdate:true})
    optionsInitialized=true
    followLatestWindow(summary.buckets.length)
    return
  }
  const points = props.series?.points || []
  const successes: GroundPingSample[] = []
  const losses: GroundPingSample[] = []
  const warmup: GroundPingSample[] = []
  const uncertain: GroundPingSample[] = []
  const unknownPosition: GroundPingSample[] = []
  for (const point of points) {
    if (point.warmup_ignored) warmup.push(point)
    else if (point.status === 'SUCCESS') successes.push(point)
    else if (isPingFailureStatus(point.status)) losses.push(point)
    else if (isPingUncertainStatus(point.status)) uncertain.push(point)
    if (point.position_quality === 'UNKNOWN') unknownPosition.push(point)
  }
  const transitions = props.series?.ap_transitions || []
  const transitionGroups = groupTransitions(transitions)
  const positionSegments = props.series?.position_segments || []
  const lastTimestamp = String(points.at(-1)?.ts || '')
  const markAreas = positionSegments.flatMap((segment, index) => {
    const startedAt = String(segment.started_at || '')
    const endedAt = String(positionSegments[index + 1]?.started_at || lastTimestamp)
    if (!startedAt || !endedAt) return []
    const label = [
      String(segment.current_ap_name || ''),
      String(segment.station || ''),
      String(segment.section || ''),
    ].filter(Boolean).join(' · ') || '位置未知'
    return [[
      { name: label, xAxis: startedAt },
      { xAxis: endedAt },
    ]]
  })
  const common = {
    animation: points.length < 1500,
    grid: { left: 54, right: 24, top: 38, bottom: 54 },
    tooltip: { trigger: 'item', formatter: tooltip },
    ...(!optionsInitialized ? { dataZoom: [{ type: 'inside' }, { type: 'slider', height: 18, bottom: 8 }] } : {}),
    xAxis: { type: 'time', axisLabel: { color: theme.textSecondary } },
  }
  rttChart.setOption({
    ...common,
    yAxis: { type: 'value', name: 'RTT (ms)', min: 0, axisLabel: { color: theme.textSecondary }, splitLine: { lineStyle: { color: theme.border } } },
    series: [
      {
        name: 'RTT', type: 'line', showSymbol: false, connectNulls: false,
        data: rttSeriesData(points),
        lineStyle: { color: PING_CHART_COLORS.rtt, width: 1.5 },
        itemStyle: { color: PING_CHART_COLORS.rtt },
        markLine: {
          symbol: 'none',
          label: {
            formatter: (params: { data?: { transitions?: GroundApTransition[] } }) => {
              const count = params.data?.transitions?.length ?? 1
              return count > 1 ? `AP 切换 ×${count}` : 'AP 切换'
            },
            color: theme.warning,
          },
          lineStyle: { color: theme.warning, type: 'dashed' },
          data: transitionGroups.map((group) => ({
            xAxis: group.ts,
            transition: group.events[0],
            transitions: group.events,
          })),
        },
        markArea: {
          silent: true,
          label: { show: true, color: theme.textSecondary, fontSize: 10 },
          itemStyle: { color: PING_CHART_COLORS.rtt, opacity: 0.05 },
          data: markAreas,
        },
      },
      {
        name: '丢包', type: 'scatter', symbol: 'diamond', symbolSize: 10,
        data: losses.map((point) => ({ value: [point.ts, 0], sample: point })),
        itemStyle: { color: PING_CHART_COLORS.failure },
      },
    ],
  }, { replaceMerge: ['series'], lazyUpdate: true })
  resultChart.setOption({
    ...common,
    grid: { ...common.grid, top: 22 },
    yAxis: {
      type: 'category', data: ['状态未知', '位置未知', '预热忽略', '丢包', '成功'],
      axisLabel: { color: theme.textSecondary }, splitLine: { show: true, lineStyle: { color: theme.border } },
    },
    series: [
      packetSeries('成功', successes, 4, PING_CHART_COLORS.success),
      packetSeries('丢包/超时', losses, 3, PING_CHART_COLORS.failure),
      packetSeries('预热忽略', warmup, 2, theme.textSecondary),
      packetSeries('位置未知', unknownPosition, 1, theme.warning),
      packetSeries('状态未知', uncertain, 0, theme.warning),
    ],
  }, { replaceMerge: ['series'], lazyUpdate: true })
  optionsInitialized = true
  followLatestWindow(points.length)
}

function rttSeriesData(points: GroundPingSample[]): Array<{ value: [string, number | null]; sample?: GroundPingSample }> {
  const ordered = orderedPingPoints(points)
  const data: Array<{ value: [string, number | null]; sample?: GroundPingSample }> = []
  let previousTime: number | null = null

  for (const point of ordered) {
    const time = Date.parse(point.ts)
    if (!Number.isFinite(time)) continue
    if (previousTime !== null && time - previousTime > 2_000) {
      data.push({ value: [new Date(previousTime + 1).toISOString(), null] })
    }
    const success = point.status === 'SUCCESS' && !point.warmup_ignored
    data.push({ value: [point.ts, success ? point.rtt_ms : null], sample: point })
    previousTime = time
  }

  return data
}

function orderedPingPoints(points: GroundPingSample[]): GroundPingSample[] {
  let previous = Number.NEGATIVE_INFINITY
  for (const point of points) {
    const timestamp = Date.parse(point.ts)
    if (!Number.isFinite(timestamp) || timestamp < previous) {
      return [...points].sort((left, right) => Date.parse(left.ts) - Date.parse(right.ts))
    }
    previous = timestamp
  }
  return points
}

function packetSeries(name: string, points: GroundPingSample[], y: number, color: string) {
  return {
    name, type: 'scatter', symbolSize: 7,
    data: points.map((point) => ({ value: [point.ts, y], sample: point })),
    itemStyle: { color },
  }
}

function groupTransitions(events: GroundApTransition[]): Array<{ ts: string; events: GroundApTransition[] }> {
  const groups: Array<{ bucket: number | string; ts: string; events: GroundApTransition[] }> = []
  for (const event of events) {
    const parsed = Date.parse(event.event_time || event.ts)
    const bucket: number | string = Number.isFinite(parsed)
      ? Math.floor(parsed / 1000)
      : event.event_time || event.ts
    const current = groups.at(-1)
    if (current?.bucket === bucket) current.events.push(event)
    else groups.push({ bucket, ts: event.event_time || event.ts, events: [event] })
  }
  return groups.map(({ ts, events }) => ({ ts, events }))
}

function tooltip(raw: unknown): string {
  const item = raw as { data?: { sample?: GroundPingSample; transition?: GroundApTransition; transitions?: GroundApTransition[] } }
  const grouped = item.data?.transitions || []
  if (grouped.length > 1) return groupedTransitionTooltip(grouped)
  const transition = item.data?.transition
  if (transition) return transitionTooltip(transition)
  const point = item.data?.sample
  if (!point) return '暂无数据'
  return [
    `时间：${escapeHtml(point.ts)}`,
    `列车：${escapeHtml(point.train_no || point.train_id || '未知')}`,
    `MR：${escapeHtml(point.mr_name || point.mr_position_code || '未知')}`,
    `管理 IP：${escapeHtml(point.target_ip)}`,
    `结果：${point.warmup_ignored ? '预热忽略' : pingStatusLabel(point.status)}`,
    `RTT：${escapeHtml(point.rtt_display_ms == null ? '无' : `${point.rtt_display_ms} ms`)}`,
    `AC 参考 AP：${escapeHtml(point.current_ap_name || '未知')}`,
    `AP MAC：${escapeHtml(point.current_ap_mac || '未知')}`,
    `站点 / 区间：${escapeHtml(point.station || '未知')} / ${escapeHtml(point.section || '未知')}`,
    `里程 / RSSI：${escapeHtml(point.mileage || '未知')} / ${escapeHtml(point.rssi ?? '未知')}`,
    `AC 参考时间：${escapeHtml(point.ac_received_at || '未知')}`,
    `切换窗口：${escapeHtml(groundTransitionContextLabel(point.ap_transition_context))}`,
  ].join('<br/>')
}

function groupedTransitionTooltip(events: GroundApTransition[]): string {
  const rows = events.map((event) => {
    const oldAp = transitionEndpointLabel(event, 'old')
    const newAp = transitionEndpointLabel(event, 'new')
    return `${escapeHtml(event.event_time || event.ts)}　${escapeHtml(oldAp)} → ${escapeHtml(newAp)}　${escapeHtml(groundStatusLabel(event.identity_status))}`
  })
  return [`AP 主链路切换 ×${events.length}`, ...rows].join('<br/>')
}

function transitionTooltip(event: GroundApTransition): string {
  const oldAp = transitionEndpointLabel(event, 'old')
  const newAp = transitionEndpointLabel(event, 'new')
  return [
    'AP 主链路切换',
    `时间：${escapeHtml(event.event_time || event.ts)}`,
    `列车 / MR：${escapeHtml(event.train_id || '未知')} / ${escapeHtml(event.mr_role || event.mr_id || '未知')}`,
    `切换：${escapeHtml(oldAp)} → ${escapeHtml(newAp)}`,
    `AP 解析：${escapeHtml(groundStatusLabel(event.identity_status))}`,
    `原 AP 物理 MAC：${escapeHtml(event.old_ap_mac || '未解析')}`,
    `当前 AP 物理 MAC：${escapeHtml(event.new_ap_mac || '未解析')}`,
    `站点 / 区间：${escapeHtml(event.old_station || '未知')} / ${escapeHtml(event.old_section || '未知')} → ${escapeHtml(event.new_station || '未知')} / ${escapeHtml(event.new_section || '未知')}`,
    `切换前 RSSI：${formatRssiEvidence(event.rssi_before, event.rssi_before_delta_ms, event.rssi_before_reason)}`,
    `切换后 RSSI：${formatRssiEvidence(event.rssi_after, event.rssi_after_delta_ms, event.rssi_after_reason)}`,
    `来源：${escapeHtml(event.source || 'MR Syslog / WMESH')}`,
  ].join('<br/>')
}

function transitionEndpointLabel(event: GroundApTransition, side: 'old' | 'new'): string {
  const status = side === 'old' ? event.old_ap_identity_status : event.new_ap_identity_status
  if (status === 'NO_AP_ENDPOINT') return '无主链路'
  return side === 'old'
    ? event.old_ap_name || event.old_ap_raw || event.old_ap_radio_mac || event.old_ap_mac || '未解析 AP'
    : event.new_ap_name || event.new_ap_raw || event.new_ap_radio_mac || event.new_ap_mac || '未解析 AP'
}

function formatRssiEvidence(value: number | null, deltaMs: number | null, reason: string): string {
  if (value == null) return escapeHtml(reason === 'AP_IDENTITY_UNAVAILABLE' ? 'AP 身份未解析，无法关联采样' : '无对应采样')
  const delta = deltaMs == null ? '' : ` (${deltaMs >= 0 ? '+' : ''}${deltaMs} ms)`
  return `${escapeHtml(value)}${escapeHtml(delta)}`
}

function escapeHtml(value: unknown): string {
  return String(value ?? '—').replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char] || char)
}
</script>

<template>
  <section class="ping-charts" :aria-label="summary ? '已提交采集分桶趋势' : '长 Ping 逐包图表'">
    <div>
      <h3>{{ summary ? '已观测 RTT 均值（5 秒桶）' : 'RTT 与丢包时间曲线' }}</h3>
      <div ref="rttContainer" class="chart"></div>
    </div>
    <div>
      <h3>{{ summary ? '已观测丢包率（5 秒桶）' : 'Ping 包结果时间轴' }}</h3>
      <div ref="resultContainer" class="chart result-chart"></div>
    </div>
  </section>
</template>

<style scoped>
.ping-charts { display: grid; grid-template-rows: minmax(210px, 1fr) minmax(145px, .55fr); grid-template-columns: minmax(0, 1fr); gap: 14px; width: 100%; height: 100%; min-height: 0; }
.ping-charts>div { display:flex;min-height:0;flex-direction:column; }
.ping-charts h3 { margin: 0 0 6px; font-size: 14px; letter-spacing: 0; }
.chart { width: 100%; height:auto; min-width: 0; min-height:0; flex:1; }
</style>
