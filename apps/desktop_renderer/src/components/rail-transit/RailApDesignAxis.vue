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
  focusedStationId?: string
  readable?: boolean
  viewportWidth?: number
  sharedViewport?: boolean
  showStationLabels?: boolean
  showPointLabels?: boolean
  showPointChainage?: boolean
  showSpacing?: boolean
  spacingLabels?: Readonly<Record<string, string>>
  edgeEndpointLabels?: boolean
  hideEndpointLabels?: boolean
  previewApColors?: boolean
}>()
const emit = defineEmits<{
  point: [point: RailDesignPoint]
  feature: [feature: RailDesignAxisFeature]
  anchor: [anchor: RailDesignAxisProjection['anchors'][number]]
  interval: [interval: RailDesignAxisProjection['intervals'][number]]
}>()

const pointsById = computed(() => new Map(props.points.map(point => [point.id, point])))
const plotted = computed(() => props.projection?.points.flatMap(({ id, position_m }) => {
  const point = pointsById.value.get(id)
  return point ? [{ point, position: position_m }] : []
}) || [])
const displayWidth = computed(() => props.viewportWidth ?? Math.max(860, Math.min(7800, 100 + plotted.value.length * 22)))
const options = computed(() => ({ side: props.side, prefix: props.prefix }))
const stationLinks = computed(() => new Map(props.projection?.auxiliary_links?.map(link => [link.station_id, link.lines])))

function openAnchor(anchor: RailDesignAxisProjection['anchors'][number]): void {
  emit('anchor', anchor)
  emit('feature', { title: anchor.name, kind: label(anchor.kind === 'station' ? '车站' : '线路端点'),
    from: anchorPosition(anchor.mileage_m), lines: stationLinks.value.get(anchor.id) })
}

function openInterval(interval: RailDesignAxisProjection['intervals'][number]): void {
  emit('interval', interval)
  emit('feature', { title: interval.name, kind: interval.boundary_source === 'station_boundary'
    ? interval.terminal ? '设计端接区间' : '设计派生区间' : '站中心参考范围 · 站界待补充' })
}

function intervalKind(interval: RailDesignAxisProjection['intervals'][number]): string {
  return interval.boundary_source === 'station_boundary'
    ? interval.terminal ? '设计端接区间' : '设计派生区间' : '站中心参考范围 · 站界待补充'
}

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
  <section class="engineering-axis" :class="{ 'has-projection': projection && projection.length_m > 0, 'is-readable': readable, 'preview-ap-colors': previewApColors }"
    :style="sharedViewport && projection ? { minWidth: `${displayWidth + 2}px` } : undefined" :aria-label="label('工程线路示意')">
    <header>
      <h3>{{ label('工程线路示意') }}</h3>
      <span>{{ label('小里程') }} → {{ label('大里程') }}</span>
      <strong v-if="projection?.direction === 'down'">← {{ label('下行') }}</strong>
      <strong v-else-if="projection?.direction === 'up'">{{ label('上行') }} →</strong>
    </header>
    <div v-if="projection && projection.length_m > 0" class="engineering-axis-scroll"
      :class="{ 'axis-shared-viewport': sharedViewport }" :tabindex="sharedViewport ? undefined : 0" :aria-label="label('工程线路示意')">
      <div class="engineering-axis-canvas" :style="{ minWidth: `${displayWidth}px` }">
        <div v-for="(segment, index) in projection.ownership_segments" :key="index" class="axis-owner-band"
          :data-owner-source="segment.source" :data-tone="segment.tone || 'pending'"
          :style="spanStyle(segment.start_m, segment.end_m)" :title="segment.source === 'observed_points' ? '现有 AP 归属点位覆盖范围，非区间边界' : segment.owner_station_id ? '车站归属区段' : '归属待确认'"></div>
        <div class="axis-line"></div>
        <button v-for="range in projection.ranges" :key="range.id" class="axis-range" type="button"
          :data-axis-range="range.kind" :style="spanStyle(range.start_m, range.end_m)"
          :title="range.label" :aria-label="range.label"
          @click="emit('feature', { title: range.label, kind: label(range.kind === 'curve' ? '曲线' : range.kind === 'environment' ? '环境区段' : '长短链') })"
        >{{ range.label }}</button>
        <button v-for="interval in projection.intervals" :key="interval.id" class="axis-interval" type="button"
          :data-axis-interval="interval.id" :style="spanStyle(interval.start_m, interval.end_m)"
          :title="`${intervalKind(interval)} · ${interval.name}`"
          @click="openInterval(interval)"
        >{{ interval.name }}</button>
        <button v-for="anchor in projection.anchors.filter(item => !hideEndpointLabels || item.kind !== 'endpoint')" :key="anchor.id" class="axis-anchor" type="button"
          :class="{
            'axis-anchor-edge-start': edgeEndpointLabels && anchor.kind === 'endpoint' && anchor.position_m === 0,
            'axis-anchor-edge-end': edgeEndpointLabels && anchor.kind === 'endpoint' && anchor.position_m === projection.length_m,
            'is-focused': anchor.id === focusedStationId,
          }"
          :data-axis-anchor="anchor.kind" :style="{ left: percentage(anchor.position_m) }"
          :aria-label="anchor.name"
          :title="[anchor.name, anchorPosition(anchor.mileage_m)].filter(Boolean).join(' · ')"
          @click="openAnchor(anchor)"
        >
          <strong v-if="showStationLabels !== false || anchor.kind === 'endpoint'">{{ anchor.name }}</strong>
          <small v-if="showStationLabels !== false || anchor.kind === 'endpoint'">{{ anchorPosition(anchor.mileage_m) }}</small>
        </button>
        <button v-for="{ point, position } in plotted" :key="point.id" class="axis-point" type="button"
          :data-point-id="point.id" :class="{ 'is-uncertain': point.uncertain, 'is-selected': selectedId === point.id }"
          :style="{ left: percentage(position) }" :aria-pressed="selectedId === point.id"
          :aria-label="point.code"
          :title="[point.code, pointPosition(point), showSpacing && spacingLabels?.[point.id] ? spacingLabels[point.id] + ' m' : ''].filter(Boolean).join(' · ')"
          @click="emit('point', point)"
        ><span v-if="showPointLabels !== false">{{ point.code }}</span>
          <span v-if="showPointChainage && pointPosition(point)" class="axis-point-chainage">{{ pointPosition(point) }}</span>
          <small v-if="showSpacing && spacingLabels?.[point.id]" class="axis-spacing">{{ spacingLabels[point.id] }}</small>
        </button>
      </div>
    </div>
    <p v-else class="axis-empty">{{ label('线路示意待配置') }}</p>
  </section>
</template>

<style scoped>
.engineering-axis { min-width: 0; border: 1px solid var(--nc-border); border-radius: 6px; background: var(--nc-bg-panel); overflow: hidden; }
.engineering-axis.has-projection { min-height: 232px; }
header { display: flex; flex-wrap: wrap; align-items: center; gap: 7px 18px; padding: 8px 11px; }
h3, .axis-empty { margin: 0; font-size: 13px; }
header span, .axis-empty { color: var(--nc-text-secondary); font-size: 12px; }
header strong { margin-inline-start: auto; font-size: 12px; }
.axis-empty { padding: 16px 11px; }
.engineering-axis-scroll { overflow-x: auto; background: var(--nc-bg-page); }
.engineering-axis-scroll.axis-shared-viewport { overflow-x: visible; }
.engineering-axis-canvas { position: relative; min-height: 198px; }
.axis-owner-band { position: absolute; top: 72px; bottom: 30px; pointer-events: none; }
.axis-owner-band[data-tone='green'] { background: color-mix(in srgb, var(--el-color-success) 9%, transparent); }
.axis-owner-band[data-tone='orange'] { background: color-mix(in srgb, var(--el-color-warning) 10%, transparent); }
.axis-owner-band[data-tone='pending'] { background: repeating-linear-gradient(45deg, color-mix(in srgb, var(--nc-text-secondary) 5%, transparent) 0 6px, transparent 6px 12px); }
.axis-owner-band[data-owner-source='observed_points'][data-tone='green'] { background: color-mix(in srgb, var(--el-color-success) 14%, transparent); }
.axis-owner-band[data-owner-source='observed_points'][data-tone='orange'] { background: color-mix(in srgb, var(--el-color-warning) 15%, transparent); }
.axis-line { position: absolute; inset: 78px 3% auto; border-top: 2px solid var(--el-color-primary); }
button { position: absolute; border: 0; color: var(--nc-text-primary); background: transparent; padding: 2px 3px; cursor: pointer; }
button:focus-visible { z-index: 3; outline: 2px solid var(--el-color-primary); }
.axis-anchor { top: 33px; transform: translateX(-50%); display: grid; justify-items: center; white-space: nowrap; font-size: 11px; }
.axis-anchor::after, .axis-point::before { position: absolute; width: 7px; height: 7px; border-radius: 50%; left: calc(50% - 3px); content: ''; background: var(--el-color-primary); }
.axis-anchor::after { top: 43px; }
.axis-anchor small { color: var(--nc-text-secondary); }
.axis-anchor-edge-start, .axis-anchor-edge-end { top: 23px; width: max-content; max-width: 42%; min-height: 55px; white-space: normal; gap: 2px; align-content: end; padding-bottom: 12px; }
.axis-anchor-edge-start { transform: none; justify-items: start; text-align: left; }
.axis-anchor-edge-end { transform: translateX(-100%); justify-items: end; text-align: right; }
.axis-anchor-edge-start strong, .axis-anchor-edge-end strong { min-width: 0; overflow-wrap: anywhere; line-height: 1.15; }
.axis-anchor-edge-start::after, .axis-anchor-edge-end::after { top: 52px; }
.axis-anchor-edge-start::after { left: -3px; }
.axis-anchor-edge-end::after { left: auto; right: -3px; }
.axis-point { top: 78px; height: 60px; transform: translateX(-50%); color: var(--nc-text-secondary); }
.axis-point::before { top: -2px; width: 5px; height: 5px; }
.axis-point span { display: block; writing-mode: vertical-rl; white-space: nowrap; font-size: 10px; }
.axis-point:has(.axis-point-chainage) { display: flex; gap: 1px; align-items: flex-start; }
.axis-point .axis-point-chainage { font-size: 9px; color: var(--nc-text-primary); }
.axis-spacing { position: absolute; inset: 5px auto auto 100%; color: var(--nc-text-secondary); font-size: 9px; white-space: nowrap; }
.axis-point.is-uncertain { color: var(--el-color-danger); }
.axis-point.is-selected { color: var(--el-color-primary); font-weight: 700; background: var(--el-color-primary-light-9); }
.preview-ap-colors .axis-point { color: var(--nc-rail-ap-green); }
.preview-ap-colors .axis-point::before { background: var(--nc-rail-ap-green); }
.preview-ap-colors .axis-point.is-selected { color: var(--nc-rail-ap-green-strong); background: color-mix(in srgb, var(--nc-rail-ap-highlight) 14%, transparent); }
.preview-ap-colors .axis-point.is-uncertain { color: var(--nc-rail-ap-green); }
.axis-interval, .axis-range { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; font-size: 11px; }
.axis-interval { top: 13px; border-bottom: 1px dashed var(--nc-divider); }
.axis-range { top: 143px; min-width: 6px; border-radius: 3px; background: var(--el-color-primary-light-9); }
.axis-range[data-axis-range='environment'] { top: 161px; background: var(--el-color-success-light-9); }
.axis-range[data-axis-range='chainage'] { top: 179px; background: var(--el-color-warning-light-9); }
.engineering-axis.is-readable.has-projection { min-height: 292px; }
.is-readable .engineering-axis-canvas { min-height: 252px; }
.is-readable .axis-line { top: 101px; border-top-width: 3px; }
.is-readable .axis-anchor { top: 43px; font-size: 13px; }
.is-readable .axis-anchor::after { top: 54px; width: 9px; height: 9px; left: calc(50% - 4px); }
.is-readable .axis-anchor-edge-start, .is-readable .axis-anchor-edge-end { top: 32px; min-height: 65px; }
.is-readable .axis-anchor-edge-start::after, .is-readable .axis-anchor-edge-end::after { top: 63px; }
.is-readable .axis-anchor.is-focused { color: var(--el-color-primary); font-size: 16px; font-weight: 700; }
.is-readable .axis-anchor.is-focused::after { width: 14px; height: 14px; left: calc(50% - 7px); top: 51px; box-shadow: 0 0 0 4px var(--el-color-primary-light-9); }
.is-readable .axis-point { top: 101px; height: 70px; min-width: 82px; }
.is-readable .axis-point::before { top: -3px; width: 7px; height: 7px; }
.is-readable .axis-point:has(.axis-point-chainage) { flex-direction: column; align-items: center; gap: 3px; }
.is-readable .axis-point span { writing-mode: horizontal-tb; font-size: 12px; font-weight: 650; }
.is-readable .axis-point .axis-point-chainage { font-size: 11px; font-weight: 400; }
.is-readable .axis-interval, .is-readable .axis-range { font-size: 13px; }
.is-readable .axis-interval { top: 16px; }
.is-readable .axis-range { top: 193px; }
.is-readable .axis-range[data-axis-range='environment'] { top: 215px; }
.is-readable .axis-range[data-axis-range='chainage'] { top: 237px; }
</style>
