<script setup lang="ts">
import { computed } from 'vue'
import type { RailDesignAxisFeature, RailDesignAxisProjection, RailDesignPoint, RailDesignSide } from '../../api/railApDesign'
import { formatRailChainage, formatRailDesignChainage } from '../../utils/railChainage'
import { designLabel as label } from './railApDesignFields'

const props = defineProps<{
  side?: RailDesignSide
  prefix?: string
  local?: boolean
  projection?: RailDesignAxisProjection | null
  points: readonly RailDesignPoint[]
  selectedId?: string
}>()
const emit = defineEmits<{
  point: [point: RailDesignPoint]
  feature: [feature: RailDesignAxisFeature]
}>()

const pointsById = computed(() => new Map(props.points.map(point => [point.id, point])))
const plotted = computed(() => props.projection?.points.flatMap(({ id, position_m }) => {
  const point = pointsById.value.get(id)
  return point ? [{ point, position: position_m }] : []
}) || [])
const displayWidth = computed(() => Math.max(860, Math.min(7800, 100 + plotted.value.length * 22)))
const options = computed(() => ({ side: props.side, prefix: props.prefix }))
const stationLinks = computed(() => new Map(props.projection?.auxiliary_links?.map(link => [link.station_id, link.lines])))

function anchorPosition(meters: number): string {
  return props.local ? `${meters} m` : formatRailChainage(meters, options.value)
}

function pointPosition(point: RailDesignPoint): string {
  return props.local && point.mileage_m != null ? `${point.mileage_m} m` : formatRailDesignChainage(point)
}

function percentage(position: number): string {
  const length = props.projection?.length_m || 1
  return `${3 + 94 * Math.max(0, Math.min(1, position / length))}%`
}

function spanStyle(start: number, end: number) {
  return { left: percentage(start), right: `calc(100% - ${percentage(end)})` }
}
</script>

<template>
  <section class="engineering-axis" :aria-label="label('工程线路示意')">
    <header>
      <h3>{{ label('工程线路示意') }}</h3>
      <span>{{ label('小里程') }} → {{ label('大里程') }}</span>
      <strong v-if="projection?.direction === 'down'">← {{ label('下行') }}</strong>
      <strong v-else-if="projection?.direction === 'up'">{{ label('上行') }} →</strong>
    </header>
    <div v-if="projection && projection.length_m > 0" class="engineering-axis-scroll" tabindex="0" :aria-label="label('工程线路示意')">
      <div class="engineering-axis-canvas" :style="{ minWidth: `${displayWidth}px` }">
        <div class="axis-line"></div>
        <button v-for="range in projection.ranges" :key="range.id" class="axis-range" type="button"
          :data-axis-range="range.kind" :style="spanStyle(range.start_m, range.end_m)"
          :title="range.label" :aria-label="range.label"
          @click="emit('feature', { title: range.label, kind: label(range.kind === 'curve' ? '曲线' : range.kind === 'environment' ? '环境区段' : '长短链') })"
        >{{ range.label }}</button>
        <button v-for="interval in projection.intervals" :key="interval.id" class="axis-interval" type="button"
          :data-axis-interval="interval.id" :style="spanStyle(interval.start_m, interval.end_m)"
          :title="interval.name"
          @click="emit('feature', { title: interval.name, kind: label('物理区间') })"
        >{{ interval.name }}</button>
        <button v-for="anchor in projection.anchors" :key="anchor.id" class="axis-anchor" type="button"
          :data-axis-anchor="anchor.kind" :style="{ left: percentage(anchor.position_m) }"
          @click="emit('feature', { title: anchor.name, kind: label(anchor.kind === 'station' ? '车站' : '线路端点'), from: anchorPosition(anchor.mileage_m), lines: stationLinks.get(anchor.id) })"
        >
          <strong>{{ anchor.name }}</strong>
          <small>{{ anchorPosition(anchor.mileage_m) }}</small>
        </button>
        <button v-for="{ point, position } in plotted" :key="point.id" class="axis-point" type="button"
          :data-point-id="point.id" :class="{ 'is-uncertain': point.uncertain, 'is-selected': selectedId === point.id }"
          :style="{ left: percentage(position) }" :aria-pressed="selectedId === point.id"
          :title="[point.code, pointPosition(point)].join(' · ')"
          @click="emit('point', point)"
        ><span>{{ point.code }}</span></button>
      </div>
    </div>
    <p v-else class="axis-empty">{{ label('线路示意待配置') }}</p>
  </section>
</template>

<style scoped>
.engineering-axis { min-width: 0; border: 1px solid var(--nc-border); border-radius: 6px; background: var(--nc-bg-panel); overflow: hidden; }
header { display: flex; flex-wrap: wrap; align-items: center; gap: 7px 18px; padding: 8px 11px; }
h3, .axis-empty { margin: 0; font-size: 13px; }
header span, .axis-empty { color: var(--nc-text-secondary); font-size: 12px; }
header strong { margin-inline-start: auto; font-size: 12px; }
.axis-empty { padding: 16px 11px; }
.engineering-axis-scroll { overflow-x: auto; background: var(--nc-bg-page); }
.engineering-axis-canvas { position: relative; min-height: 198px; }
.axis-line { position: absolute; inset: 78px 3% auto; border-top: 2px solid var(--el-color-primary); }
button { position: absolute; border: 0; color: var(--nc-text-primary); background: transparent; padding: 2px 3px; cursor: pointer; }
button:focus-visible { z-index: 3; outline: 2px solid var(--el-color-primary); }
.axis-anchor { top: 33px; transform: translateX(-50%); display: grid; justify-items: center; white-space: nowrap; font-size: 11px; }
.axis-anchor::after, .axis-point::before { position: absolute; width: 7px; height: 7px; border-radius: 50%; left: calc(50% - 3px); content: ''; background: var(--el-color-primary); }
.axis-anchor::after { top: 43px; }
.axis-anchor small { color: var(--nc-text-secondary); }
.axis-point { top: 78px; height: 60px; transform: translateX(-50%); color: var(--nc-text-secondary); }
.axis-point::before { top: -2px; width: 5px; height: 5px; }
.axis-point span { display: block; writing-mode: vertical-rl; white-space: nowrap; font-size: 10px; }
.axis-point.is-uncertain { color: var(--el-color-danger); }
.axis-point.is-selected { color: var(--el-color-primary); font-weight: 700; background: var(--el-color-primary-light-9); }
.axis-interval, .axis-range { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; font-size: 11px; }
.axis-interval { top: 13px; border-bottom: 1px solid var(--nc-divider); }
.axis-range { top: 143px; min-width: 6px; border-radius: 3px; background: var(--el-color-primary-light-9); }
.axis-range[data-axis-range='environment'] { top: 161px; background: var(--el-color-success-light-9); }
.axis-range[data-axis-range='chainage'] { top: 179px; background: var(--el-color-warning-light-9); }
</style>
