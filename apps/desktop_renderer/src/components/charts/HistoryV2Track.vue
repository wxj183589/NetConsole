<script setup lang="ts">
import { computed, onBeforeUnmount } from 'vue'
import { ArrowDown, ArrowUp, Delete, Expand, Fold, Hide, MoreFilled, View } from '@element-plus/icons-vue'
import HistoryV2Chart from './HistoryV2Chart.vue'
import {
  calculateHistoryV2Coverage,
  HISTORY_V2_TRACK_MAX_HEIGHT,
  HISTORY_V2_TRACK_MIN_HEIGHT,
  selectHistoryV2TrackPoints,
  summarizeHistoryV2Points,
} from './historyV2Chart'
import type { HistoryV2Event, HistoryV2Result, HistoryV2Track, HistoryV2Viewport } from '../../types/historyV2'

const props = defineProps<{
  result: HistoryV2Result
  track: HistoryV2Track
  selectedTime: string | null
  viewport: HistoryV2Viewport | null
  active?: boolean
  canMoveUp?: boolean
  canMoveDown?: boolean
}>()

const emit = defineEmits<{
  toggle: [track: HistoryV2Track]
  remove: [track: HistoryV2Track]
  'move-up': [track: HistoryV2Track]
  'move-down': [track: HistoryV2Track]
  'toggle-collapse': [track: HistoryV2Track]
  'toggle-expand': [track: HistoryV2Track]
  resize: [track: HistoryV2Track, height: number]
  'select-time': [time: string]
  'pointer-change': [time: string | null]
  'viewport-change': [value: HistoryV2Viewport]
  'drag-start': [track: HistoryV2Track]
  'drop-track': [track: HistoryV2Track]
}>()

const points = computed(() => selectHistoryV2TrackPoints(props.result, props.track))
const summary = computed(() => summarizeHistoryV2Points(points.value)[0] || {
  metric: props.track.metric, unit: props.track.unit, count: 0, min: null, max: null, average: null, quality: '暂无数据',
})
const coverage = computed(() => props.track.kind === 'event'
  ? 100
  : calculateHistoryV2Coverage(points.value, props.result.full_start_time, props.result.full_end_time, props.result.query.resolution))
const currentValue = computed(() => {
  const point = [...points.value].reverse().find((item) => item.value !== null)
  if (!point) return '—'
  if (props.track.kind === 'state') return point.value === 1 ? '在线 / 正常' : '离线 / 异常'
  return `${formatNumber(point.value)} ${props.track.unit}`
})
const events = computed(() => props.result.events)
let stopResize: (() => void) | null = null

onBeforeUnmount(() => stopResize?.())

// Dot positions depend on the observations and full domain, not the cursor.
const positionedEvents = computed(() => {
  const start = Date.parse(props.result.full_start_time)
  const end = Date.parse(props.result.full_end_time)
  const hasDomain = Number.isFinite(start) && Number.isFinite(end) && end > start
  return events.value.map((event) => {
    const value = hasDomain ? Date.parse(event.timestamp) : Number.NaN
    const left = Number.isFinite(value) ? Math.min(100, Math.max(0, ((value - start) / (end - start)) * 100)) : 0
    return { event, left }
  })
})

function formatNumber(value: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return Math.abs(value) >= 100 ? value.toFixed(0) : value.toFixed(2)
}

function eventSelected(event: HistoryV2Event): boolean {
  return props.selectedTime === event.timestamp
}

function startResize(event: PointerEvent): void {
  if (props.track.collapsed || props.track.expanded) return
  event.preventDefault()
  const startY = event.clientY
  const startHeight = props.track.height_px
  const move = (current: PointerEvent): void => {
    const height = Math.min(HISTORY_V2_TRACK_MAX_HEIGHT, Math.max(HISTORY_V2_TRACK_MIN_HEIGHT, startHeight + current.clientY - startY))
    emit('resize', props.track, height)
  }
  const end = (): void => {
    window.removeEventListener('pointermove', move)
    window.removeEventListener('pointerup', end)
    stopResize = null
  }
  stopResize?.()
  stopResize = end
  window.addEventListener('pointermove', move)
  window.addEventListener('pointerup', end, { once: true })
}

function handleCommand(command: string): void {
  if (command === 'toggle') emit('toggle', props.track)
  if (command === 'remove') emit('remove', props.track)
  if (command === 'move-up') emit('move-up', props.track)
  if (command === 'move-down') emit('move-down', props.track)
}
</script>

<template>
  <article :class="['history-v2-track', { 'is-hidden': !track.visible, 'is-event-track': track.kind === 'event', 'is-collapsed': track.collapsed, 'is-expanded': track.expanded }]" :style="{ '--history-v2-track-height': `${track.height_px}px` }">
    <header class="track-header" draggable="true" @dragstart="emit('drag-start', track)" @dragover.prevent @drop="emit('drop-track', track)">
      <div class="track-title">
        <span class="track-swatch" :class="`track-swatch--${track.kind}`" aria-hidden="true" />
        <div><h3>{{ track.label }}</h3><span>{{ track.category }} · {{ track.unit }} · {{ track.kind === 'state' ? '状态轨道' : track.kind === 'event' ? '事件轨道' : '连续数值' }} · {{ track.source_id }}</span></div>
      </div>
      <div class="track-actions">
        <el-button text circle :icon="track.collapsed ? Expand : Fold" :aria-label="track.collapsed ? '展开轨道' : '折叠轨道'" @click="emit('toggle-collapse', track)" />
        <el-button text circle :aria-label="track.expanded ? '还原轨道' : '放大轨道'" @click="emit('toggle-expand', track)">{{ track.expanded ? '还原' : '放大' }}</el-button>
        <el-dropdown trigger="click" @command="handleCommand">
          <el-button text circle :icon="MoreFilled" aria-label="轨道更多操作" />
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="toggle"><el-icon><component :is="track.visible ? Hide : View" /></el-icon>{{ track.visible ? '隐藏轨道' : '显示轨道' }}</el-dropdown-item>
              <el-dropdown-item command="move-up" :disabled="!canMoveUp"><el-icon><ArrowUp /></el-icon>轨道上移</el-dropdown-item>
              <el-dropdown-item command="move-down" :disabled="!canMoveDown"><el-icon><ArrowDown /></el-icon>轨道下移</el-dropdown-item>
              <el-dropdown-item command="remove" divided class="danger-item"><el-icon><Delete /></el-icon>删除轨道</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </header>
    <div class="track-stats">
      <div class="track-current"><small>当前值</small><strong>{{ currentValue }}</strong></div>
      <span><b>coverage</b> {{ coverage.toFixed(0) }}%</span>
      <el-tag size="small" :type="summary.quality === '含缺口' ? 'warning' : 'info'">{{ summary.quality }}</el-tag>
      <el-popover placement="bottom-start" :width="280" trigger="click">
        <template #reference><button type="button" class="stats-detail-trigger">统计详情</button></template>
        <div class="stats-detail"><span><b>平均</b>{{ summary.average == null ? '—' : formatNumber(summary.average) }}</span><span><b>最小</b>{{ summary.min == null ? '—' : formatNumber(summary.min) }}</span><span><b>最大</b>{{ summary.max == null ? '—' : formatNumber(summary.max) }}</span><span><b>样本</b>{{ props.track.kind === 'event' ? events.length : summary.count }}</span></div>
      </el-popover>
    </div>
    <div v-if="track.visible && !track.collapsed && track.kind !== 'event'" class="track-chart"><HistoryV2Chart :result="result" :track="track" :title="track.label" :viewport="viewport" :selected-time="selectedTime" :active="active !== false" compact @select-time="emit('select-time', $event)" @pointer-change="emit('pointer-change', $event)" @viewport-change="emit('viewport-change', $event)" /></div>
    <div v-else-if="track.visible && !track.collapsed" class="event-track" role="list" aria-label="事件时间线">
      <div class="event-track__line" />
      <button v-for="{ event, left } in positionedEvents" :key="event.event_id" :class="['event-dot', `event-dot--${event.severity}`, { 'is-selected': eventSelected(event) }]" :style="{ left: `${left}%` }" type="button" :title="`${event.label} · ${event.timestamp}`" @click="emit('select-time', event.timestamp)"><span>{{ event.label }}</span></button>
    </div>
    <div v-else-if="track.collapsed" class="track-collapsed-note">轨道已折叠；当前值和统计仍保留。</div>
    <div v-else class="track-hidden-note">轨道已隐藏；保留查询结果和时间联动状态。</div>
    <div v-if="track.visible && !track.collapsed && !track.expanded" class="track-resize-handle" role="separator" aria-label="调整轨道高度" @pointerdown="startResize" />
  </article>
</template>

<style scoped>
.history-v2-track{--track-height:210px;border:1px solid var(--el-border-color-light);border-radius:8px;background:var(--el-bg-color);box-shadow:var(--nc-shadow-card);overflow:hidden}.track-header{display:flex;align-items:center;justify-content:space-between;min-height:42px;padding:6px 10px 6px 14px;border-bottom:1px solid var(--el-border-color-lighter);cursor:grab}.track-header:active{cursor:grabbing}.track-title{display:flex;align-items:center;gap:10px;min-width:0}.track-title h3{margin:0 0 2px;font-size:15px;color:var(--el-text-color-primary)}.track-title span:not(.track-swatch){font-size:12px;color:var(--el-text-color-secondary)}.track-swatch{width:4px;height:30px;border-radius:99px;background:var(--el-color-primary);flex:0 0 auto}.track-swatch--state{background:var(--el-color-success)}.track-swatch--event{background:var(--el-color-warning)}.track-actions{display:flex;align-items:center;gap:0}.track-stats{display:flex;align-items:center;gap:12px;min-height:34px;padding:2px 14px;flex-wrap:wrap;color:var(--el-text-color-secondary);font-size:12px}.track-stats b{color:var(--el-text-color-primary);font-weight:600}.track-current{display:flex;align-items:baseline;gap:8px;min-width:170px}.track-current small{color:var(--el-text-color-secondary)}.track-current strong{font-size:20px;color:var(--el-text-color-primary)}.stats-detail-trigger{padding:0;border:0;background:none;color:var(--el-color-primary);font-size:12px;cursor:pointer}.stats-detail{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;color:var(--el-text-color-secondary);font-size:12px}.stats-detail span{display:flex;justify-content:space-between;gap:8px}.stats-detail b{color:var(--el-text-color-primary)}.track-chart{height:var(--history-v2-track-height);min-height:160px;padding:0 6px 4px}.event-track{position:relative;height:var(--history-v2-track-height);min-height:80px;margin:0 18px 10px}.event-track__line{position:absolute;top:50%;left:0;right:0;border-top:2px solid var(--el-border-color)}.event-dot{position:absolute;top:calc(50% - 9px);width:18px;height:18px;padding:0;border:2px solid var(--el-bg-color);border-radius:50%;transform:translateX(-50%);background:var(--el-color-warning);box-shadow:0 0 0 1px var(--el-color-warning);cursor:pointer}.event-dot--error{background:var(--el-color-danger);box-shadow:0 0 0 1px var(--el-color-danger)}.event-dot--info{background:var(--el-color-primary);box-shadow:0 0 0 1px var(--el-color-primary)}.event-dot.is-selected{width:22px;height:22px;top:calc(50% - 11px);box-shadow:0 0 0 3px color-mix(in srgb,var(--el-color-primary) 25%,transparent)}.event-dot span{display:none;position:absolute;top:24px;left:50%;max-width:120px;overflow:hidden;color:var(--el-text-color-secondary);font-size:11px;line-height:16px;white-space:nowrap;text-overflow:ellipsis;transform:translateX(-50%)}.event-dot.is-selected span{display:block}.track-hidden-note,.track-collapsed-note{padding:12px 14px;color:var(--el-text-color-secondary);font-size:12px;background:var(--el-fill-color-lighter)}.track-resize-handle{height:8px;border-top:1px solid var(--el-border-color-lighter);background:linear-gradient(90deg,transparent 0 45%,var(--el-border-color) 45% 55%,transparent 55%);cursor:ns-resize}.track-resize-handle:hover{background-color:var(--el-fill-color-light)}.is-hidden .track-header{border-bottom:0}.is-event-track .track-stats{background:var(--el-fill-color-lighter)}.is-expanded .track-chart,.is-expanded .event-track{height:min(520px,60vh);min-height:420px}.is-expanded .track-resize-handle{display:none}@media(max-width:900px){.track-header{align-items:flex-start}.track-actions{flex-wrap:wrap;justify-content:flex-end}.track-stats{gap:8px}.track-current{min-width:140px}.event-dot span{display:none}}
</style>
