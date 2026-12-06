<script setup lang="ts">
import { computed } from 'vue'
import type { RailDesignAxisProjection, RailDesignEngineeringPreview, RailDesignPoint } from '../../api/railApDesign'
import { formatRailChainage, formatRailDesignChainage } from '../../utils/railChainage'
import { cadPoints, cadX, type CadSide } from './railApCadGeometry'
import type { ActualCadMarker } from './railApCadGeometry'

const props = withDefaults(defineProps<{
  axes: Partial<Record<CadSide, RailDesignAxisProjection | undefined>>
  points: readonly RailDesignPoint[]
  prefixes: Partial<Record<CadSide, string | undefined>>
  directions: Record<CadSide, 'up' | 'down'>
  width: number
  directionCenterX?: number
  focusedStationId?: string
  selectedId?: string
  showPoints?: boolean
  showLabels?: boolean
  showStations?: boolean
  showOwnership?: boolean
  showCurves?: boolean
  showChainage?: boolean
  showIntervals?: boolean
  showSpacing?: boolean
  spacing?: Readonly<Record<string, string>>
  spacingStatus?: Readonly<Record<string, 'pending' | 'compliant' | 'exceeded'>>
  connectedAuxiliaryTracks?: NonNullable<RailDesignEngineeringPreview['connected_auxiliary_tracks']>
  actualMarkers?: readonly ActualCadMarker[]
  fitHeight?: boolean
}>(), { showPoints: true, showLabels: true, showStations: true, showOwnership: true,
  showCurves: true, showChainage: true, showIntervals: true, showSpacing: false })
const emit = defineEmits<{
  point: [point: RailDesignPoint]
  actual: [id: string]
  station: [id: string]
  interval: [id: string]
  curve: [side: CadSide, range: RailDesignAxisProjection['ranges'][number], intervalName: string]
}>()
const auxiliaryGap = 120
const mainlineAuxiliaryGap = 210
const auxiliaryExtra = computed(() => props.connectedAuxiliaryTracks?.length
  ? 2 * mainlineAuxiliaryGap + (props.connectedAuxiliaryTracks.length - 1) * auxiliaryGap - 480 : 0)
const lanes = computed(() => {
  const all = [
    { side: (props.directions.left === 'down' ? 'left' : 'right') as CadSide, y: 170, sign: 1, name: '下行', color: '#f87171' },
    { side: (props.directions.left === 'up' ? 'left' : 'right') as CadSide, y: 650 + auxiliaryExtra.value, sign: -1, name: '上行', color: '#34d399' },
  ]
  const visible = all.filter(lane => props.axes[lane.side])
  return visible.length === 1 ? [{ ...visible[0]!, y: 170, sign: 1 }] : visible
})
const plotHeight = computed(() => lanes.value.length === 1 ? 430 : 815 + auxiliaryExtra.value)
const middleY = computed(() => 410 + auxiliaryExtra.value / 2)
const auxiliaryY = (index: number) => middleY.value + (index - (connectedTracks.value.length - 1) / 2) * auxiliaryGap
const longest = computed(() => Math.max(1, ...lanes.value.map(lane => props.axes[lane.side]?.length_m || 0)))
const plotWidth = computed(() => Math.max(props.width, 760))
const directionX = computed(() => Math.min(plotWidth.value - 80, Math.max(80, props.directionCenterX ?? plotWidth.value / 2)))
const x = (position: number) => cadX(position, longest.value, plotWidth.value)
const plotted = (side: CadSide) => cadPoints(props.axes[side], props.points.filter(point => point.side === side), longest.value, plotWidth.value)
const pointById = computed(() => new Map(props.points.map(point => [point.id, point])))
const mileage = (value: number, side: CadSide) => formatRailChainage(value, { side, prefix: props.prefixes[side] })
const laneY = (side: CadSide) => lanes.value.find(lane => lane.side === side)?.y
const actualMarkers = computed(() => (props.actualMarkers || []).flatMap(marker => {
  const y = laneY(marker.side)
  if (y === undefined) return []
  const point = props.axes[marker.side]?.points.find(row => row.id === marker.pointId)
  return [{ ...marker, y, x: x(marker.position), target: point && x(point.position_m) }]
}))
const connectedTracks = computed(() => lanes.value.length === 2 ? (props.connectedAuxiliaryTracks || [])
  .filter(track => laneY(track.start_side) != null && (!track.end_side || laneY(track.end_side) != null)) : [])
const trackY = (track: (typeof connectedTracks.value)[number]) => auxiliaryY(connectedTracks.value.indexOf(track))
const trackSign = (track: (typeof connectedTracks.value)[number]) => connectedTracks.value.indexOf(track) % 2 === 0 ? 1 : -1
const auxiliaryLabelSign = (track: (typeof connectedTracks.value)[number], slot: number) =>
  slot === 0 ? trackSign(track) : -trackSign(track)
const auxiliaryLeaderLength = (slot: number) => 30 + Math.max(0, slot - 1) * 35
function storageRail(track: (typeof connectedTracks.value)[number]) {
  const anchor = props.axes[track.start_side]?.anchors.find(item => item.kind === 'station' && item.id === track.station_id)
  if (!anchor || !Number.isFinite(anchor.position_m) || !Number.isFinite(anchor.mileage_m)) return
  const positions = track.points.flatMap(item => {
    const point = pointById.value.get(item.id)
    return point && point.active !== false && point.side === track.start_side
      && Number.isFinite(point.mileage_m) && Number.isFinite(item.position_m) ? [item.position_m] : []
  })
  if (!positions.length) return
  const first = Math.min(...positions)
  const last = Math.max(...positions)
  const start = last < anchor.position_m ? first : Math.min(anchor.position_m, first)
  const end = first > anchor.position_m ? last : Math.max(anchor.position_m, last)
  return { startX: x(start), endX: x(end), observedStartX: x(first), observedEndX: x(last) }
}
function auxiliaryPoints(track: NonNullable<RailDesignEngineeringPreview['connected_auxiliary_tracks']>[number]) {
  const occupied = [-Infinity, -Infinity, -Infinity, -Infinity]
  return [...track.points].sort((a, b) => a.position_m - b.position_m).map(item => {
    const position = x(item.position_m)
    let slot = occupied.findIndex(previous => position - previous >= 100)
    if (slot < 0) slot = occupied.indexOf(Math.min(...occupied))
    occupied[slot] = position
    return { ...item, slot }
  })
}
const stations = computed(() => {
  const anchors = lanes.value.flatMap(lane => (props.axes[lane.side]?.anchors || [])
    .map(anchor => ({ ...anchor, key: anchor.kind === 'endpoint' ? `endpoint:${anchor.position_m === 0 ? 'low' : 'high'}` : anchor.id,
      side: lane.side, x: x(anchor.position_m) })))
  return [...new Set(anchors.map(anchor => anchor.key))].map(key => {
    const pair = anchors.filter(anchor => anchor.key === key)
    return { id: key, name: pair[0]?.name || '', x: pair.reduce((total, anchor) => total + anchor.x, 0) / pair.length,
      top: pair.find(anchor => anchor.side === lanes.value[0]?.side),
      bottom: pair.find(anchor => anchor.side === lanes.value[1]?.side) }
  })
})
function color(point: RailDesignPoint): string {
  return point.active === false || props.spacingStatus?.[point.id] === 'exceeded' ? '#f87171' : '#34d399'
}
function intervalKind(interval: RailDesignAxisProjection['intervals'][number]): string {
  if (interval.boundary_source !== 'station_boundary') return '站中心参考区间 · 站界待补充'
  return interval.terminal ? '设计端接区间' : '设计派生区间'
}
</script>

<template>
  <section class="cad-drawing" aria-label="CAD 风格双线 AP 工程布置图" :style="{ width: `${plotWidth}px` }">
    <svg :width="plotWidth" :height="plotHeight" :viewBox="`0 0 ${plotWidth} ${plotHeight}`"
      :class="{ 'cad-fit-height': fitHeight }" :preserveAspectRatio="fitHeight ? 'none' : undefined"
      role="img" aria-label="下行与上行双线工程布置图">
      <defs>
        <pattern id="cad-grid" width="20" height="20" patternUnits="userSpaceOnUse"><path d="M 20 0 L 0 0 0 20" fill="none" stroke="#334155" stroke-width=".45" /></pattern>
      </defs>
      <rect :width="plotWidth" :height="plotHeight" fill="#101b2a" />
      <rect :width="plotWidth" :height="plotHeight" fill="url(#cad-grid)" />
      <g v-for="lane in lanes" :key="lane.side" :data-cad-track="lane.side">
        <template v-if="axes[lane.side]">
          <g v-if="showOwnership !== false">
            <rect v-for="(segment, index) in axes[lane.side]?.ownership_segments || []" :key="index"
              :data-cad-owner="segment.source" :x="x(segment.start_m)" :y="lane.sign === 1 ? lane.y - 35 : lane.y - 215"
              :width="Math.max(0, x(segment.end_m) - x(segment.start_m))" height="250"
              :fill="segment.tone === 'green' ? '#22c55e' : segment.tone === 'orange' ? '#fb923c' : '#64748b'"
              :opacity="segment.source === 'pending' ? .035 : .09">
              <title>{{ segment.source === 'observed_points' ? '既有 AP 归属观测范围，非工程边界' : segment.owner_station_id || '归属待确认' }}</title>
            </rect>
          </g>
          <g v-if="showIntervals !== false">
            <g v-for="interval in axes[lane.side]?.intervals || []" :key="interval.id" :data-cad-interval="interval.id"
              class="cad-clickable" role="button" tabindex="0" :aria-label="`${intervalKind(interval)} ${interval.name}`"
              @click="emit('interval', interval.id)" @keydown.enter="emit('interval', interval.id)">
              <line :x1="x(interval.start_m)" :x2="x(interval.start_m)" :y1="lane.y - 220" :y2="lane.y + 220" stroke="#94a3b8" stroke-dasharray="4 5" opacity=".4" />
              <line :x1="x(interval.end_m)" :x2="x(interval.end_m)" :y1="lane.y - 220" :y2="lane.y + 220" stroke="#94a3b8" stroke-dasharray="4 5" opacity=".4" />
              <text :x="(x(interval.start_m) + x(interval.end_m)) / 2" :y="lane.y - lane.sign * 102" text-anchor="middle" fill="#dbeafe" font-size="13">{{ interval.name }}</text>
              <title>{{ intervalKind(interval) }}</title>
            </g>
          </g>
          <line x1="120" :x2="x(axes[lane.side]?.length_m || 0)" :y1="lane.y" :y2="lane.y" :stroke="lane.color" stroke-width="3" />
          <text x="24" :y="lane.y - 10" :fill="lane.color" font-size="17" font-weight="700">{{ lane.name }}轨道</text>
          <g v-if="showPoints !== false" v-for="item in plotted(lane.side)" :key="item.point.id"
            :data-cad-ap="item.point.id" class="cad-clickable" role="button" tabindex="0"
            :aria-label="`${item.point.code} ${formatRailDesignChainage(item.point)}`"
            @click="emit('point', item.point)" @keydown.enter="emit('point', item.point)">
            <circle :cx="item.x" :cy="lane.y" r="4" :fill="color(item.point)" />
            <line :x1="item.x" :x2="item.x" :y1="lane.y + lane.sign * 5" :y2="lane.y + lane.sign * (45 + item.slot * 50)" :stroke="color(item.point)" stroke-width="1.5" />
            <text v-if="showChainage !== false" :x="item.x" :y="lane.y - lane.sign * 9 + (lane.name === '上行' ? 10 : 0)" text-anchor="middle" fill="#e2e8f0" font-size="11">{{ formatRailDesignChainage(item.point) }}</text>
            <rect :x="item.x - 31" :y="lane.y + lane.sign * (45 + item.slot * 50) - (lane.sign < 0 ? 27 : 0)" width="62" height="27" rx="2" fill="#101b2a"
              :stroke="color(item.point)" :stroke-width="selectedId === item.point.id ? 2.5 : 1.5" />
            <text v-if="showLabels !== false" :x="item.x" :y="lane.y + lane.sign * (45 + item.slot * 50) + (lane.sign < 0 ? -8 : 19)" text-anchor="middle"
              :fill="color(item.point)" font-size="11" font-weight="700">{{ item.point.code }}</text>
            <text v-if="showSpacing && spacing?.[item.point.id]" :x="item.x" :y="lane.y + lane.sign * (80 + item.slot * 50)"
              text-anchor="middle" fill="#cbd5e1" font-size="10">{{ spacing[item.point.id] }} m</text>
            <title>{{ item.point.code }} · {{ formatRailDesignChainage(item.point) }}{{ showSpacing && spacing?.[item.point.id] ? ` · 前序 ${spacing[item.point.id]} m` : '' }}</title>
          </g>
          <g v-if="showCurves !== false" v-for="range in axes[lane.side]?.ranges.filter(item => item.kind === 'curve') || []" :key="range.id"
            class="cad-clickable" role="button" tabindex="0" :aria-label="range.label"
            @click.stop="emit('curve', lane.side, range, axes[lane.side]?.intervals.find(item => item.start_m <= range.start_m && item.end_m >= range.end_m)?.name || '区间待确认')"
            @keydown.enter="emit('curve', lane.side, range, axes[lane.side]?.intervals.find(item => item.start_m <= range.start_m && item.end_m >= range.end_m)?.name || '区间待确认')">
            <rect :x="x(range.start_m)" :y="lane.y - lane.sign * 82 - 18" :width="Math.max(20, x(range.end_m) - x(range.start_m))" height="36" fill="transparent" pointer-events="all" />
            <line :x1="x(range.start_m)" :x2="x(range.end_m)" :y1="lane.y - lane.sign * 82" :y2="lane.y - lane.sign * 82" stroke="#60a5fa" stroke-width="4" />
            <line :x1="x(range.start_m)" :x2="x(range.start_m)" :y1="lane.y - lane.sign * 89" :y2="lane.y - lane.sign * 75" stroke="#60a5fa" />
            <line :x1="x(range.end_m)" :x2="x(range.end_m)" :y1="lane.y - lane.sign * 89" :y2="lane.y - lane.sign * 75" stroke="#60a5fa" />
            <text :x="(x(range.start_m) + x(range.end_m)) / 2" :y="lane.y - lane.sign * 57" text-anchor="middle" fill="#93c5fd" font-size="11">{{ range.label }}</text>
            <title>{{ range.source_start_m == null ? '起点待确认' : mileage(range.source_start_m, lane.side) }} — {{ range.source_end_m == null ? '终点待确认' : mileage(range.source_end_m, lane.side) }} · {{ range.label }}</title>
          </g>
        </template>
      </g>
      <g v-for="marker in actualMarkers" :key="marker.id" :data-cad-actual-ap="marker.id"
        class="cad-clickable" role="button" tabindex="0" :aria-label="marker.label"
        @click="emit('actual', marker.id)" @keydown.enter="emit('actual', marker.id)">
        <path v-if="marker.target !== undefined" :d="`M ${marker.x} ${marker.y + 10} Q ${(marker.x + marker.target) / 2} ${marker.y + 36} ${marker.target} ${marker.y}`"
          fill="none" stroke="#34d399" stroke-dasharray="4 3" pointer-events="none" />
        <rect :x="marker.x - 5" :y="marker.y + 5" width="10" height="10" rx="2"
          stroke="#34d399" stroke-width="2" :fill="marker.pointId ? '#34d399' : '#101b2a'" />
        <title>{{ marker.label }}</title>
      </g>
      <g v-for="track in connectedTracks" :key="track.id" :data-cad-aux-track="track.id"
        :data-cad-bounds-source="track.bounds_source || 'engineering'" :data-cad-station-id="track.station_id">
        <line v-if="track.bounds_source === 'observed_points' && storageRail(track)" data-cad-rail
          :x1="storageRail(track)?.startX" :x2="storageRail(track)?.endX" :y1="trackY(track)" :y2="trackY(track)"
          stroke="#93c5fd" stroke-width="2" />
        <line v-if="track.bounds_source !== 'observed_points' || storageRail(track)"
          :data-cad-observed-span="track.bounds_source === 'observed_points' ? '' : undefined"
          :x1="track.bounds_source === 'observed_points' ? storageRail(track)?.observedStartX : x(track.start_position_m)"
          :x2="track.bounds_source === 'observed_points' ? storageRail(track)?.observedEndX : x(track.end_position_m)"
          :y1="trackY(track)" :y2="trackY(track)"
          :stroke="track.type === 'turnback' ? '#c4b5fd' : '#93c5fd'" stroke-width="3" />
        <line v-if="track.start_connection_position_m != null"
          :x1="x(track.start_connection_position_m)" :x2="x(track.start_position_m)" :y1="laneY(track.start_side)" :y2="trackY(track)"
          stroke="#93c5fd" stroke-width="2" />
        <line v-if="track.end_side && track.end_connection_position_m != null"
          :x1="x(track.end_position_m)" :x2="x(track.end_connection_position_m)" :y1="trackY(track)" :y2="laneY(track.end_side)"
          stroke="#93c5fd" stroke-width="2" />
        <text :x="track.bounds_source === 'observed_points' ? (storageRail(track)?.startX ?? x(track.start_position_m)) + 8 : x(track.start_position_m)" :y="trackY(track) - 14"
          text-anchor="start" fill="#dbeafe" font-size="12">{{ track.name }}</text>
        <g v-if="showPoints !== false" v-for="item in auxiliaryPoints(track)" :key="item.id" :data-cad-aux-ap="item.id" class="cad-clickable" role="button" tabindex="0"
          @click="pointById.get(item.id) && emit('point', pointById.get(item.id)!)"
          @keydown.enter="pointById.get(item.id) && emit('point', pointById.get(item.id)!)">
          <circle :cx="x(item.position_m)" :cy="trackY(track)" r="4" :fill="pointById.get(item.id) ? color(pointById.get(item.id)!) : '#34d399'" />
          <template v-if="track.type === 'stabling'">
            <line :x1="x(item.position_m)" :x2="x(item.position_m)" :y1="trackY(track) + auxiliaryLabelSign(track, item.slot) * 5"
              :y2="trackY(track) + auxiliaryLabelSign(track, item.slot) * auxiliaryLeaderLength(item.slot)" stroke="#34d399" stroke-width="1.5" />
            <text v-if="showChainage !== false && pointById.get(item.id)" :x="x(item.position_m)"
              :y="trackY(track) - auxiliaryLabelSign(track, item.slot) * 9 + (auxiliaryLabelSign(track, item.slot) < 0 ? 10 : 0)"
              text-anchor="middle" fill="#e2e8f0" font-size="11">{{ formatRailDesignChainage(pointById.get(item.id)!) }}</text>
            <rect :x="x(item.position_m) - 48" :y="trackY(track) + auxiliaryLabelSign(track, item.slot) * auxiliaryLeaderLength(item.slot) - (auxiliaryLabelSign(track, item.slot) < 0 ? 27 : 0)"
              width="96" height="27" rx="2" fill="#101b2a" :stroke="pointById.get(item.id) ? color(pointById.get(item.id)!) : '#34d399'"
              :stroke-width="selectedId === item.id ? 2.5 : 1.5" />
            <text v-if="showLabels !== false" :x="x(item.position_m)"
              :y="trackY(track) + auxiliaryLabelSign(track, item.slot) * auxiliaryLeaderLength(item.slot) + (auxiliaryLabelSign(track, item.slot) < 0 ? -8 : 19)"
              text-anchor="middle" :fill="pointById.get(item.id) ? color(pointById.get(item.id)!) : '#34d399'"
              font-size="11" font-weight="700">{{ pointById.get(item.id)?.code }}</text>
          </template>
          <text v-else-if="showLabels !== false" :x="x(item.position_m)" :y="trackY(track) + 22 + item.slot * 14" text-anchor="middle"
            :fill="pointById.get(item.id) ? color(pointById.get(item.id)!) : '#34d399'" font-size="10">{{ pointById.get(item.id)?.code }}</text>
          <title>{{ pointById.get(item.id)?.code }} · {{ pointById.get(item.id) ? formatRailDesignChainage(pointById.get(item.id)!) : '里程待确认' }}</title>
        </g>
        <title>{{ mileage(track.start_m, track.start_side) }} — {{ mileage(track.end_m, track.start_side) }}{{ track.bounds_source === 'observed_points' ? ' · 源表 AP 范围' : '' }}</title>
      </g>
      <g v-if="showStations !== false" v-for="station in stations" :key="station.id" :data-cad-station="station.id"
        class="cad-clickable" role="button" tabindex="0" :aria-label="station.name"
        @click="!station.id.startsWith('endpoint:') && emit('station', station.id)"
        @keydown.enter="!station.id.startsWith('endpoint:') && emit('station', station.id)">
        <line v-if="station.top" :x1="station.x" :x2="station.top.x" y1="170" y2="170" stroke="#e2e8f0" />
        <line v-if="station.bottom && lanes.length === 2" :x1="station.x" :x2="station.bottom.x" :y1="650 + auxiliaryExtra" :y2="650 + auxiliaryExtra" stroke="#e2e8f0" />
        <rect :x="station.x - 25" y="55" width="50" :height="lanes.length === 1 ? 340 : 710 + auxiliaryExtra" fill="#101b2a" fill-opacity=".96"
          :stroke="station.id === focusedStationId ? '#38bdf8' : '#e2e8f0'" stroke-width="2" />
        <text :x="station.x" y="74" text-anchor="middle" fill="#e2e8f0" font-size="11">{{ station.top ? mileage(station.top.mileage_m, station.top.side) : '—' }}</text>
        <text v-if="lanes.length === 2" :x="station.x" :y="750 + auxiliaryExtra" text-anchor="middle" fill="#e2e8f0" font-size="11">{{ station.bottom ? mileage(station.bottom.mileage_m, station.bottom.side) : '—' }}</text>
        <text :x="station.x" :y="lanes.length === 1 ? 150 : 365 + auxiliaryExtra / 2" text-anchor="middle" fill="#f8fafc" font-size="16" writing-mode="tb">{{ station.name }}</text>
      </g>
      <text v-if="lanes.length === 2" v-for="lane in lanes" :key="`direction:${lane.side}`"
        :data-cad-direction="lane.name === '下行' ? 'down' : 'up'" :x="directionX"
        :y="lane.name === '下行' ? 40 : lane.y + 145"
        text-anchor="middle" fill="#cbd5e1" font-size="16" pointer-events="none">{{ lane.name === '下行' ? '← 下行' : '上行 →' }}</text>
    </svg>
  </section>
</template>

<style scoped>
.cad-drawing { flex: 0 0 auto; border: 1px solid var(--nc-border); border-radius: 6px; overflow: hidden; }
.cad-fit-height { display: block; height: clamp(300px, calc(100dvh - 580px), 815px); }
.cad-clickable { cursor: pointer; }
.cad-clickable:focus-visible { outline: 2px solid #38bdf8; }
</style>
