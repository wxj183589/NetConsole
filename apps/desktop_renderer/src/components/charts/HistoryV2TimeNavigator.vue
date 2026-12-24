<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { HistoryV2Event, HistoryV2SourceMode, HistoryV2Viewport } from '../../types/historyV2'
import { formatBusinessDateTime } from '../../utils/dateTime'

const props = withDefaults(defineProps<{
  fullStart: string
  fullEnd: string
  viewport: HistoryV2Viewport | null
  selectedTime?: string | null
  events?: HistoryV2Event[]
  mode?: 'history' | 'live'
  paused?: boolean
  sourceMode?: HistoryV2SourceMode
  replayPlaying?: boolean
  playbackSpeed?: 0.5 | 1 | 2 | 5
  markersOnly?: boolean
  selectMarkerById?: boolean
}>(), {
  selectedTime: null,
  events: () => [],
  mode: 'history',
  paused: false,
  sourceMode: 'synthetic-isolated',
  replayPlaying: false,
  playbackSpeed: 1,
  markersOnly: false,
  selectMarkerById: false,
})

const emit = defineEmits<{
  'update:viewport': [value: HistoryV2Viewport]
  'select-time': [time: string]
  'select-event': [eventId: string]
  'jump-latest': []
  'toggle-pause': []
  'update:mode': [mode: 'history' | 'live']
  'toggle-replay': []
  'reset-replay': []
  'update:playback-speed': [speed: 0.5 | 1 | 2 | 5]
}>()

const rangePercent = ref<[number, number]>([0, 100])
const rangeLabel = computed(() => `${formatDate(props.viewport?.start_time || props.fullStart)} — ${formatDate(props.viewport?.end_time || props.fullEnd)}`)
const navigatorEvents = computed(() => props.events.slice(0, 300))
const selectedPercent = computed(() => {
  if (!props.selectedTime) return null
  const start = Date.parse(props.fullStart)
  const end = Date.parse(props.fullEnd)
  const selected = Date.parse(props.selectedTime)
  return Number.isFinite(start) && Number.isFinite(end) && Number.isFinite(selected) && end > start ? toPercent(selected, start, end) : null
})
let stopOverviewDrag: (() => void) | null = null

watch(() => [props.fullStart, props.fullEnd, props.viewport?.start_time, props.viewport?.end_time], syncPercent, { immediate: true })
onBeforeUnmount(() => stopOverviewDrag?.())

function syncPercent(): void {
  const start = Date.parse(props.fullStart)
  const end = Date.parse(props.fullEnd)
  const viewStart = Date.parse(props.viewport?.start_time || props.fullStart)
  const viewEnd = Date.parse(props.viewport?.end_time || props.fullEnd)
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return
  rangePercent.value = [toPercent(viewStart, start, end), toPercent(viewEnd, start, end)]
}

function toPercent(value: number, start: number, end: number): number {
  return Math.min(100, Math.max(0, ((value - start) / (end - start)) * 100))
}

function toTime(percent: number): string {
  const start = Date.parse(props.fullStart)
  const end = Date.parse(props.fullEnd)
  return new Date(start + (end - start) * percent / 100).toISOString()
}

function updateRange(value: number | number[]): void {
  if (!Array.isArray(value) || value.length < 2) return
  const start = toTime(Number(value[0]))
  const end = toTime(Number(value[1]))
  emit('update:viewport', { start_time: start, end_time: end })
}

function resetFullRange(): void {
  if (props.markersOnly) return
  rangePercent.value = [0, 100]
  emit('update:viewport', { start_time: props.fullStart, end_time: props.fullEnd })
}

function startOverviewDrag(event: PointerEvent): void {
  if (props.markersOnly || event.button !== 0) return
  event.preventDefault()
  const startX = event.clientX
  const initial = [...rangePercent.value] as [number, number]
  const width = (event.currentTarget as HTMLElement).getBoundingClientRect().width || 1
  const move = (current: PointerEvent): void => {
    const delta = (current.clientX - startX) / width * 100
    const span = initial[1] - initial[0]
    const nextStart = Math.min(100 - span, Math.max(0, initial[0] + delta))
    rangePercent.value = [nextStart, nextStart + span]
    updateRange(rangePercent.value)
  }
  const end = (): void => {
    window.removeEventListener('pointermove', move)
    window.removeEventListener('pointerup', end)
    stopOverviewDrag = null
  }
  stopOverviewDrag?.()
  stopOverviewDrag = end
  window.addEventListener('pointermove', move)
  window.addEventListener('pointerup', end, { once: true })
}

function zoomOverview(event: WheelEvent): void {
  if (props.markersOnly) return
  event.preventDefault()
  const direction = event.deltaY > 0 ? 1.2 : 0.8
  const center = (rangePercent.value[0] + rangePercent.value[1]) / 2
  const span = Math.min(100, Math.max(1, (rangePercent.value[1] - rangePercent.value[0]) * direction))
  rangePercent.value = [Math.max(0, center - span / 2), Math.min(100, center + span / 2)]
  if (rangePercent.value[0] === 0) rangePercent.value[1] = span
  if (rangePercent.value[1] === 100) rangePercent.value[0] = 100 - span
  updateRange(rangePercent.value)
}

function eventPosition(event: HistoryV2Event): number {
  const start = Date.parse(props.fullStart)
  const end = Date.parse(props.fullEnd)
  const value = Date.parse(event.timestamp)
  return Number.isFinite(start) && Number.isFinite(end) && Number.isFinite(value) && end > start ? toPercent(value, start, end) : 0
}

function selectMarker(event: HistoryV2Event): void {
  if (props.markersOnly || props.selectMarkerById) emit('select-event', event.event_id)
  else emit('select-time', event.timestamp)
}

function formatDate(value: string): string {
  if (props.markersOnly && Number.isFinite(Date.parse(value))) {
    return `${formatBusinessDateTime(value)}.${String(new Date(value).getUTCMilliseconds()).padStart(3, '0')} (UTC+8)`
  }
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return '—'
  const pad = (item: number): string => String(item).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}
</script>

<template>
  <section :class="['history-v2-navigator', { 'markers-only': markersOnly }]" :aria-label="markersOnly ? '本页接收时间导航' : '共享时间导航'">
    <div class="navigator-heading"><div><b>{{ markersOnly ? '本页接收时间导航' : '时间导航' }}</b><span>{{ rangeLabel }}</span></div><div v-if="!markersOnly" class="navigator-actions"><template v-if="sourceMode === 'archive-read-only' && mode !== 'live'"><el-button size="small" type="primary" @click="emit('toggle-replay')">{{ replayPlaying ? '暂停回放' : '播放回放' }}</el-button><el-button size="small" @click="emit('reset-replay')">回到起点</el-button><el-select :model-value="playbackSpeed" size="small" class="replay-speed" aria-label="回放速度" @change="emit('update:playback-speed', Number($event) as 0.5 | 1 | 2 | 5)"><el-option :value="0.5" label="0.5x" /><el-option :value="1" label="1x" /><el-option :value="2" label="2x" /><el-option :value="5" label="5x" /></el-select></template><template v-else><el-radio-group :model-value="mode" size="small" @change="emit('update:mode', $event as 'history' | 'live')"><el-radio-button value="history">历史</el-radio-button><el-radio-button value="live">Live</el-radio-button></el-radio-group><el-button size="small" @click="emit('jump-latest')">回到最新</el-button><el-button v-if="mode === 'live'" size="small" @click="emit('toggle-pause')">{{ paused ? '继续' : '暂停' }}</el-button></template></div></div>
    <div class="navigator-overview" @pointerdown="startOverviewDrag" @wheel="zoomOverview" @dblclick="resetFullRange"><div class="navigator-line" /><button v-for="(event, index) in navigatorEvents" :key="event.event_id" class="navigator-event" :style="{ left: `${eventPosition(event)}%` }" type="button" :title="markersOnly ? `第 ${index + 1} 条 · ${formatDate(event.timestamp)} · ${event.label}` : event.label" :aria-label="markersOnly ? `定位第 ${index + 1} 条已提交记录` : event.label" @pointerdown.stop @click.stop="selectMarker(event)" /><span v-if="selectedPercent != null" class="navigator-cursor" :style="{ left: `${selectedPercent}%` }" aria-hidden="true" /></div>
    <el-slider v-if="!markersOnly" v-model="rangePercent" range :show-tooltip="false" :min="0" :max="100" :step="0.1" aria-label="可视时间范围" @change="updateRange" />
    <div class="navigator-endpoints"><span>{{ formatDate(fullStart) }}</span><span>{{ formatDate(fullEnd) }}</span></div>
  </section>
</template>

<style scoped>
.history-v2-navigator{position:sticky;bottom:0;z-index:20;margin-top:4px;padding:8px 10px 5px;border:1px solid var(--el-border-color-light);border-radius:6px;background:color-mix(in srgb,var(--el-bg-color) 96%,transparent);box-shadow:var(--nc-shadow-floating);backdrop-filter:blur(8px)}.navigator-heading{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:6px}.navigator-heading>div:first-child{display:flex;align-items:baseline;gap:10px}.navigator-heading span{color:var(--el-text-color-secondary);font-size:11px}.navigator-actions{display:flex;align-items:center;gap:6px}.replay-speed{width:82px}.navigator-overview{position:relative;height:18px;margin:0 8px;cursor:grab;touch-action:none}.navigator-overview:active{cursor:grabbing}.markers-only{position:static}.markers-only .navigator-overview{cursor:default}.navigator-line{position:absolute;top:50%;left:0;right:0;border-top:3px solid var(--el-fill-color-dark);border-radius:99px}.navigator-event{position:absolute;top:50%;width:7px;height:7px;padding:0;border:0;border-radius:50%;transform:translate(-50%,-50%);background:var(--el-color-warning);cursor:pointer}.navigator-event:hover{transform:translate(-50%,-50%) scale(1.5)}.navigator-cursor{position:absolute;top:0;bottom:0;width:2px;transform:translateX(-50%);background:var(--el-color-primary);box-shadow:0 0 0 2px color-mix(in srgb,var(--el-color-primary) 20%,transparent);pointer-events:none}.navigator-endpoints{display:flex;justify-content:space-between;color:var(--el-text-color-secondary);font-size:10px}@media(max-width:900px){.navigator-heading{align-items:flex-start;flex-direction:column}.navigator-actions{width:100%;justify-content:space-between;flex-wrap:wrap}.navigator-heading>div:first-child{align-items:flex-start;flex-direction:column;gap:2px}}
</style>
