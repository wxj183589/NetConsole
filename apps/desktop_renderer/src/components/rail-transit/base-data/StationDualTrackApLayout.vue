<script setup lang="ts">
import { computed, nextTick, reactive, ref, useId, watch } from 'vue'
import type { StationApResource } from '../../../api/railInfrastructure'
import type { PublishedDesignPoint } from '../../../api/railApDesignAssociation'
import { t } from '../../../i18n/runtime'
import { stationDualTrackApLayoutZh, type StationDualTrackLabel } from '../../../i18n/stationDualTrackApLayout'
import type { StationDualTrackLayout } from './stationDualTrackApPresentation'
import { formatRailDesignChainage } from '../../../utils/railChainage'
import { engineeringX } from '../railEngineeringCoordinates'

const props = defineProps<{ model: StationDualTrackLayout; selectedApId?: string }>()
const emit = defineEmits<{ station: [uid: string]; ap: [ap: StationApResource]; design: [point: PublishedDesignPoint] }>()

type Interval = StationDualTrackLayout['intervals'][number]
type Point = Interval['tracks']['up'][number]['points'][number]
type Pending = StationDualTrackLayout['pending'][number]

const directions = ['down', 'up'] as const
const pixelsPerMeter = .4
const fields = ['name', 'mileage', 'owner', 'status'] as const
const visible = reactive({ name: true, mileage: true, owner: true, status: true, design: true, actual: true })
const pendingLabels = {
  mileage: 'missingMileage',
  direction: 'missingDirection',
  interval: 'missingInterval',
  owner: 'missingOwner',
  special: 'specialArea',
} as const satisfies Record<Pending['reason'], StationDualTrackLabel>

const scroll = ref<HTMLElement>()
const detailsId = useId()
const selectedIntervalUid = ref('')
const ownerTones = computed(() => {
  const owners = new Set(props.model.anchors.filter(anchor => anchor.kind === 'station').map(anchor => anchor.uid))
  for (const interval of props.model.intervals) {
    for (const direction of directions) {
      for (const run of interval.tracks[direction]) owners.add(run.ownerUid)
    }
  }
  return new Map([...owners].map((uid, index) => [uid, index % 4]))
})
const pending = computed(() => {
  const rows = [...props.model.pending, ...props.model.intervals.flatMap(interval => interval.pending)]
  return [...new Map(rows.map(row => [row.ap.row_id, row])).values()]
})

function label(key: StationDualTrackLabel): string {
  return t(`station_dual_track.${key}`, stationDualTrackApLayoutZh[key])
}

function apName(ap: StationApResource): string {
  return ap.ap_name || label('unrecognized')
}

function pointName(point: Point): string {
  return point.ap ? apName(point.ap) : point.design.point.code
}

function pointId(point: Point): string {
  return point.ap?.row_id || `design-${point.design!.point.id}`
}

function openPoint(point: Point): void {
  if (point.ap) emit('ap', point.ap)
  else emit('design', point.design)
}

const hasDesign = computed(() => Boolean(props.model.designPending?.length || props.model.intervals.some(interval => directions.some(
  direction => interval.tracks[direction].some(run => run.points.some(point => point.design)),
))))

function displayed(point: Point): boolean {
  return point.design ? visible.design : visible.actual
}

function placeInterval(interval: Interval) {
  const allPoints = directions.flatMap(direction => interval.tracks[direction]
    .flatMap(run => run.points.filter(displayed)))
  const mileage = allPoints.map(point => point.mileageM)
  const lower = Math.min(...mileage, interval.mileageBounds?.[0] ?? Infinity)
  const upper = Math.max(...mileage, interval.mileageBounds?.[1] ?? -Infinity)
  const span = Number.isFinite(lower) && Number.isFinite(upper) ? Math.max(upper - lower, 1) : 1
  const width = Math.max(320, Math.ceil(span * pixelsPerMeter) + 112)
  const position = (point: Point) => `${Number.isFinite(lower) ? engineeringX(point.mileageM, lower, pixelsPerMeter, 56) / width * 100 : 50}%`
  function placeRuns(direction: typeof directions[number]) {
    const lastPosition = [-Infinity, -Infinity, -Infinity, -Infinity]
    return interval.tracks[direction].map(run => {
      const points = run.points.filter(displayed).map(point => {
        const x = engineeringX(point.mileageM, lower, pixelsPerMeter, 56)
        const lane = lastPosition.findIndex(previous => x - previous >= 96)
        const selectedLane = lane < 0 ? lastPosition.indexOf(Math.min(...lastPosition)) : lane
        lastPosition[selectedLane] = x
        return { ...point, position: position(point), lane: selectedLane }
      })
      return { ...run, points, start: points[0]?.position || '0%', end: points.at(-1)?.position || '0%' }
    }).filter(run => run.points.length)
  }
  return { interval, width, down: placeRuns('down'), up: placeRuns('up') }
}

const sides = computed(() => props.model.intervals.map((interval, index) => ({ interval, index }))
  .filter(({ interval, index }) => interval.uid || props.model.anchors[index === 0 ? 0 : 2].kind === 'station'))
const renderedSides = computed(() => sides.value.length ? sides.value : props.model.intervals.map((interval, index) => ({ interval, index })))
const displayedAnchors = computed(() => renderedSides.value.length === 2 ? props.model.anchors
  : renderedSides.value[0]?.index === 0 ? props.model.anchors.slice(0, 2) : props.model.anchors.slice(1))
const intervals = computed(() => renderedSides.value.map(({ interval }) => placeInterval(interval)))
const intervalWidth = computed(() => Math.max(320, ...intervals.value.map(item => item.width)))
const selectedInterval = computed(() => props.model.intervals.find(interval => interval.uid && interval.uid === selectedIntervalUid.value))
const intervalCounts = computed(() => directions.map(direction => {
  const points = selectedInterval.value?.tracks[direction].flatMap(run => run.points) || []
  return {
    direction, actual: points.filter(point => point.ap).length, design: points.filter(point => point.design).length,
    linked: points.filter(point => point.design?.association).length,
    difference: points.filter(point => point.ap).length - points.filter(point => point.design).length,
  }
}))

function toggleInterval(uid: string): void {
  selectedIntervalUid.value = selectedIntervalUid.value === uid ? '' : uid
}

function isSelected(ap: StationApResource): boolean {
  return Boolean(props.selectedApId && (props.selectedApId === ap.row_id || props.selectedApId === ap.ap_identity_entity_id))
}

watch(() => props.model.anchors[1].uid, () => {
  selectedIntervalUid.value = ''
})
watch([() => props.model.anchors[1].uid, intervalWidth, scroll], async () => {
  await nextTick()
  const viewport = scroll.value
  const active = viewport?.querySelector('.dual-track-anchor.is-active')
  if (viewport && active) {
    const viewportRect = viewport.getBoundingClientRect()
    const activeRect = active.getBoundingClientRect()
    viewport.scrollLeft += activeRect.left + activeRect.width / 2 - viewportRect.left - viewport.clientWidth * .55
  }
}, { flush: 'post' })
</script>

<template>
  <section class="station-dual-track-ap-layout" :aria-label="label('title')">
    <header class="dual-track-header">
      <h3>{{ label('title') }}</h3>
      <div class="dual-track-fields">
        <label v-for="field in fields" :key="field">
          <input v-model="visible[field]" type="checkbox">
          {{ label(field) }}
        </label>
        <template v-if="hasDesign">
          <label><input v-model="visible.design" type="checkbox">{{ t('railApDesign.track.design', '设计点位') }}</label>
          <label><input v-model="visible.actual" type="checkbox">{{ t('railApDesign.track.actual', '实际 AP') }}</label>
        </template>
      </div>
    </header>

    <p v-if="model.orderPending" class="dual-track-order" role="status">{{ label('orderPending') }}</p>
    <div ref="scroll" class="dual-track-scroll" tabindex="0" :aria-label="label('scroll')">
      <div class="dual-track-canvas" :class="{ 'is-single-interval': intervals.length === 1, 'is-terminal-right': intervals.length === 1 && renderedSides[0]?.index === 0, 'is-terminal-left': intervals.length === 1 && renderedSides[0]?.index === 1 }" :style="{ '--span-left': `${intervals[0]?.width || intervalWidth}px`, '--span-right': `${intervals[1]?.width || intervalWidth}px` }">
        <div class="dual-track-axis" aria-hidden="true">
          <span>{{ label('small') }}</span><i></i><span>{{ label('large') }}</span>
        </div>

        <div class="dual-track-anchors">
          <div
            v-for="(anchor, index) in displayedAnchors"
            :key="index"
            class="dual-track-anchor"
            :class="{ 'is-active': anchor.active }"
            :style="{ gridColumn: 1 + index * 2 }"
          >
            <button
              v-if="anchor.kind === 'station'"
              type="button"
              :aria-current="anchor.active ? 'location' : undefined"
              :title="anchor.label"
              @click="!anchor.active && emit('station', anchor.uid)"
            >
              {{ anchor.label }}
            </button>
            <span v-else>{{ anchor.label }}</span>
            <small v-if="anchor.mileage">{{ anchor.mileage }}</small>
          </div>
          <div
            v-for="({ interval }, index) in intervals"
            :key="index"
            class="dual-track-interval-heading"
            :style="{ gridColumn: 2 + index * 2 }"
          >
            <button
              v-if="interval.uid"
              type="button"
              :data-interval-uid="interval.uid"
              :data-interval-source="interval.source"
              :title="interval.source === 'workbook_station_chainage' ? label('derivedIntervalSource') : undefined"
              :aria-expanded="selectedIntervalUid === interval.uid"
              :aria-controls="selectedIntervalUid === interval.uid ? detailsId : undefined"
              @click="toggleInterval(interval.uid)"
            >
              {{ interval.label }}
              <span v-if="interval.source === 'workbook_station_chainage'" class="dual-track-interval-source">{{ label('derivedInterval') }}</span>
              <span aria-hidden="true">⌄</span>
            </button>
            <span v-else>{{ interval.label || label('intervalPending') }}</span>
          </div>
        </div>

        <div v-for="direction in directions" :key="direction" class="dual-track-row" :data-track="direction">
          <div
            v-for="(anchor, index) in displayedAnchors"
            :key="index"
            class="dual-track-axis-point"
            :class="{ 'is-active': anchor.active, 'is-endpoint': anchor.kind === 'endpoint', 'is-pending': anchor.kind === 'pending' }"
            :style="{ gridColumn: 1 + index * 2 }"
          >
            <i aria-hidden="true"></i>
            <strong
              v-if="anchor.active"
              class="dual-track-direction"
              :aria-label="label(direction === 'down' ? 'downDirection' : 'upDirection')"
            >
              <span v-if="direction === 'down'" aria-hidden="true">←</span>
              {{ label(direction) }}
              <span v-if="direction === 'up'" aria-hidden="true">→</span>
            </strong>
          </div>
          <div
            v-for="(segment, index) in intervals"
            :key="index"
            class="dual-track-segment"
            :class="{ 'is-unconfigured': !segment.interval.uid, 'is-derived': segment.interval.source === 'workbook_station_chainage' }"
            :style="{ gridColumn: 2 + index * 2 }"
          >
            <template v-for="(run, runIndex) in segment[direction]" :key="runIndex">
              <div
                v-if="visible.owner"
                class="dual-track-owner-run"
                :data-owner-uid="run.ownerUid"
                :data-separated="runIndex > 0"
                :data-tone="ownerTones.get(run.ownerUid)"
                :style="{ '--run-start': run.start, '--run-end': run.end }"
                :title="run.ownerLabel"
                aria-hidden="true"
              ></div>
              <button
                v-for="point in run.points"
                :key="pointId(point)"
                type="button"
                class="dual-track-ap"
                :class="{ 'is-selected': point.ap && isSelected(point.ap), 'is-design': point.design }"
                :style="{ left: point.position, '--point-lane': point.lane }"
                :data-tone="ownerTones.get(run.ownerUid)"
                :aria-label="[pointName(point), point.mileage, run.ownerLabel, point.statusLabel].join(' · ')"
                :title="[pointName(point), point.mileage, run.ownerLabel, point.statusLabel].join(' · ')"
                @click="openPoint(point)"
              >
                <span v-if="visible.mileage" class="dual-track-chainage">{{ point.mileage }}</span>
                <span class="dual-track-ap-id">
                  <i v-if="visible.status" :class="{ online: point.online }" aria-hidden="true"></i>
                  <span v-if="visible.name">{{ pointName(point) }}</span>
                  <span v-else class="dual-track-ap-symbol" aria-hidden="true"></span>
                </span>
                <small v-if="visible.owner" class="dual-track-ap-owner">{{ run.ownerLabel }}</small>
                <small v-if="visible.status" class="dual-track-status" :class="{ online: point.online }">{{ point.statusLabel }}</small>
              </button>
            </template>
          </div>
        </div>
      </div>
    </div>

    <section v-if="selectedInterval" :id="detailsId" class="dual-track-detail" :aria-label="selectedInterval.label">
      <header>
        <h4>{{ selectedInterval.label }}</h4>
        <div class="dual-track-counts">
          <span v-for="{ direction, actual, design, linked, difference } in intervalCounts" :key="direction">
            {{ label(direction) }}
            <template v-if="hasDesign"> · {{ t('railApDesign.track.actual', '实际 AP') }} {{ actual }} ·
              {{ t('railApDesign.track.design', '设计点位') }} {{ design }} · {{ t('railApDesign.track.linked', '已关联') }} {{ linked }} · 差异 {{ difference > 0 ? '+' : '' }}{{ difference }}
            </template>
            <template v-else>{{ actual }}</template>
          </span>
          <span v-if="selectedInterval.pending.length">{{ label('offTrack') }} {{ selectedInterval.pending.length }}</span>
        </div>
        <button type="button" :aria-label="label('close')" @click="selectedIntervalUid = ''">×</button>
      </header>
      <p v-if="!selectedInterval.tracks.down.length && !selectedInterval.tracks.up.length && !selectedInterval.pending.length">{{ label('empty') }}</p>
      <ul v-else>
        <template v-for="direction in directions" :key="direction">
          <template v-for="(run, index) in selectedInterval.tracks[direction]" :key="index">
            <li v-for="point in run.points.filter(displayed)" :key="pointId(point)">
              <button type="button" @click="openPoint(point)">{{ pointName(point) }}</button>
              <span>{{ label(direction) }}</span><span>{{ run.ownerLabel }}</span><span>{{ point.mileage }}</span>
              <span v-if="point.design">{{ point.design.association_device_missing ? '实际 AP 待匹配' : point.design.association?.review_required ? '关联待复核' : point.design.association ? '已关联实际 AP' : '设计点位待关联' }}</span>
            </li>
          </template>
        </template>
        <li v-for="row in selectedInterval.pending" :key="row.ap.row_id">
          <button type="button" @click="emit('ap', row.ap)">{{ apName(row.ap) }}</button>
          <span>{{ row.ownerLabel || label('unspecified') }}</span><span>{{ label(pendingLabels[row.reason]) }}</span>
        </li>
      </ul>
    </section>

    <details v-if="pending.length" class="dual-track-detail dual-track-pending">
      <summary>{{ label('offTrack') }} <strong>{{ pending.length }}</strong></summary>
      <ul>
        <li v-for="row in pending" :key="row.ap.row_id">
          <button type="button" @click="emit('ap', row.ap)">{{ apName(row.ap) }}</button>
          <span>{{ row.ownerLabel || label('unspecified') }}</span><span>{{ label(pendingLabels[row.reason]) }}</span>
        </li>
      </ul>
    </details>
    <details v-if="visible.design && model.designPending?.length" class="dual-track-detail dual-track-pending">
      <summary>{{ t('railApDesign.track.pending', '设计点位待配置') }} <strong>{{ model.designPending.length }}</strong></summary>
      <ul><li v-for="design in model.designPending" :key="design.point.id">
        <button type="button" @click="emit('design', design)">{{ design.point.code }}</button>
        <span>{{ design.owner_station_name }}</span><span>{{ formatRailDesignChainage(design.point) || design.point.location || '—' }}</span>
      </li></ul>
    </details>
  </section>
</template>

<style scoped>
.station-dual-track-ap-layout {
  min-width: 0;
  min-height: 0;
  flex: 1;
  overflow: auto;
  color: var(--nc-text-primary);
  background: var(--nc-bg-panel);
  border: 1px solid var(--nc-border);
  border-radius: 8px;
}
.dual-track-header, .dual-track-detail > header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 18px;
  padding: 11px 15px;
  border-bottom: 1px solid var(--nc-divider);
}
.dual-track-header h3, .dual-track-detail h4 {
  margin: 0;
  font-size: 14px;
}
.dual-track-fields {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 13px;
  color: var(--nc-text-secondary);
  font-size: 12px;
}
.dual-track-fields label {
  display: flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
}
.dual-track-fields input {
  margin: 0;
  accent-color: var(--el-color-primary);
}
.dual-track-order { margin: 0; padding: 24px; color: var(--nc-text-secondary); }
.dual-track-scroll {
  overflow-x: auto;
  background: var(--nc-bg-page);
}
.dual-track-scroll:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: -2px;
}
.dual-track-canvas {
  --columns: 114px var(--span-left) 146px var(--span-right) 114px;
  box-sizing: border-box;
  min-width: max(100%, calc(402px + var(--span-left) + var(--span-right)));
  padding: 13px 14px 20px;
  background-image: linear-gradient(to right, color-mix(in srgb, var(--nc-border) 28%, transparent) 1px, transparent 1px),
    linear-gradient(to bottom, color-mix(in srgb, var(--nc-border) 28%, transparent) 1px, transparent 1px);
  background-size: 20px 20px;
}
.dual-track-canvas.is-single-interval {
  --columns: 146px var(--span-left) 146px;
  min-width: max(100%, calc(292px + var(--span-left)));
}
.dual-track-canvas.is-terminal-right, .dual-track-canvas.is-terminal-left {
  width: calc(292px + var(--span-left) + 50vw);
}
.dual-track-canvas.is-terminal-right { padding-right: 50vw; }
.dual-track-canvas.is-terminal-left { padding-left: 50vw; }
.dual-track-axis {
  display: grid;
  grid-template-columns: auto 1fr auto;
  align-items: center;
  gap: 12px;
  padding: 0 42px 12px;
  color: var(--nc-text-secondary);
  font-size: 11px;
}
.dual-track-axis i {
  position: relative;
  height: 1px;
  background: var(--nc-border);
}
.dual-track-axis i::after {
  position: absolute;
  top: -3px;
  right: 0;
  width: 6px;
  height: 6px;
  border-top: 1px solid var(--nc-text-secondary);
  border-right: 1px solid var(--nc-text-secondary);
  transform: rotate(45deg);
  content: '';
}
.dual-track-anchors, .dual-track-row {
  display: grid;
  grid-template-columns: var(--columns);
}
.dual-track-anchors > *, .dual-track-row > * { grid-row: 1; }
.dual-track-anchor {
  display: grid;
  align-content: start;
  justify-items: center;
  gap: 4px;
  min-width: 0;
  min-height: 45px;
  font-size: 12px;
  text-align: center;
}
.dual-track-anchor button, .dual-track-interval-heading button {
  width: fit-content;
  max-width: 100%;
  padding: 4px 8px;
  overflow: hidden;
  border: 1px solid var(--nc-border);
  border-radius: 4px;
  color: inherit;
  background: var(--nc-bg-panel);
  cursor: pointer;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.dual-track-anchor button { font-weight: 650; }
.dual-track-anchor button:hover, .dual-track-interval-heading button:hover, .dual-track-interval-heading button[aria-expanded="true"] {
  color: var(--el-color-primary);
  border-color: var(--el-color-primary);
}
.dual-track-anchor.is-active button {
  color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
  border-color: var(--el-color-primary);
}
.dual-track-anchor > span, .dual-track-anchor small { color: var(--nc-text-secondary); }
.dual-track-anchor > span { padding-top: 4px; }
.dual-track-interval-heading {
  position: relative;
  display: grid;
  grid-template-columns: 1fr auto 1fr;
  align-items: center;
  align-content: start;
  gap: 8px;
  padding-top: 4px;
  color: var(--nc-text-secondary);
  font-size: 12px;
  text-align: center;
}
.dual-track-interval-heading::before, .dual-track-interval-heading::after {
  height: 5px;
  border-bottom: 1px solid var(--nc-border);
  content: '';
}
.dual-track-interval-heading::before { border-left: 1px solid var(--nc-border); }
.dual-track-interval-heading::after { border-right: 1px solid var(--nc-border); }
.dual-track-interval-heading button[data-interval-source='workbook_station_chainage'] { border-style: dashed; }
.dual-track-interval-source { margin-inline-start: 4px; color: var(--nc-text-secondary); font-size: 10px; }
.dual-track-row {
  --rail: var(--el-color-primary);
  --track-y: 410px;
  min-height: 447px;
}
.dual-track-row + .dual-track-row { border-top: 1px dashed var(--nc-divider); }
.dual-track-row[data-track='up'] { --rail: var(--nc-text-secondary); }
.dual-track-axis-point, .dual-track-segment {
  position: relative;
  min-width: 0;
}
.dual-track-axis-point::before, .dual-track-segment::before {
  position: absolute;
  top: var(--track-y);
  left: 0;
  right: 0;
  border-top: 2px solid var(--rail);
  opacity: .8;
  content: '';
}
.dual-track-axis-point:first-child::before { left: 50%; }
.dual-track-axis-point:last-child::before { right: 50%; }
.dual-track-axis-point::after {
  position: absolute;
  inset: 0 auto 0 50%;
  border-left: 1px dashed color-mix(in srgb, var(--rail) 35%, transparent);
  content: '';
}
.dual-track-axis-point > i {
  position: absolute;
  z-index: 1;
  top: calc(var(--track-y) + 1px);
  left: 50%;
  box-sizing: border-box;
  width: 12px;
  height: 12px;
  border: 2px solid var(--rail);
  border-radius: 50%;
  background: var(--nc-bg-panel);
  transform: translate(-50%, -50%);
}
.dual-track-axis-point.is-active > i {
  width: 14px;
  height: 14px;
  border-color: var(--el-color-primary);
  background: var(--el-color-primary);
  box-shadow: inset 0 0 0 2px var(--nc-bg-panel);
}
.dual-track-axis-point.is-endpoint > i { width: 4px; height: 16px; border-radius: 1px; }
.dual-track-axis-point.is-pending > i { border-style: dashed; }
.dual-track-direction {
  position: absolute;
  z-index: 2;
  top: calc(var(--track-y) - 33px);
  left: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 1px 9px;
  border: 1px solid color-mix(in srgb, var(--rail) 60%, var(--nc-border));
  border-radius: 4px;
  color: var(--rail);
  background: var(--nc-bg-panel);
  transform: translateX(-50%);
  font-size: 12px;
  line-height: 20px;
  white-space: nowrap;
}
.dual-track-direction span { font-size: 18px; line-height: 1; }
.dual-track-segment {
  position: relative;
}
.dual-track-segment.is-unconfigured::before { border-top-style: dashed; opacity: .4; }
.dual-track-segment.is-derived::before { border-top-style: dashed; }
.dual-track-owner-run {
  position: absolute;
  top: calc(var(--track-y) + 9px);
  left: var(--run-start);
  width: calc(var(--run-end) - var(--run-start));
  border-top: 4px solid color-mix(in srgb, var(--owner) 63%, var(--nc-bg-page));
}
.dual-track-owner-run[data-separated='true']::before {
  position: absolute;
  top: -22px;
  left: 0;
  height: 30px;
  border-left: 1px dashed var(--nc-text-secondary);
  content: '';
}
.dual-track-ap, .dual-track-owner-run { --owner: #7799b3; }
[data-tone='1'] { --owner: #b08ec8; }
[data-tone='2'] { --owner: #b59c76; }
[data-tone='3'] { --owner: #7d9fa1; }
.dual-track-ap {
  position: absolute;
  display: grid;
  z-index: 1;
  grid-template-rows: 18px 26px 18px 16px;
  align-content: end;
  justify-items: center;
  align-items: center;
  width: 96px;
  --point-top: calc(20px + var(--point-lane) * 95px);
  top: var(--point-top);
  height: 82px;
  margin: 0;
  padding: 4px 2px 3px;
  border: 1px solid transparent;
  border-radius: 5px;
  color: inherit;
  background: transparent;
  cursor: pointer;
  transform: translateX(-50%);
}
.dual-track-ap::before, .dual-track-ap::after {
  position: absolute;
  left: 50%;
  content: '';
}
.dual-track-ap::before {
  top: 100%;
  height: calc(var(--track-y) - var(--point-top) - 82px);
  border-left: 1px solid var(--rail);
}
.dual-track-ap::after {
  top: calc(var(--track-y) - var(--point-top) - 4px);
  width: 7px;
  height: 7px;
  border: 1px solid var(--nc-bg-panel);
  border-radius: 50%;
  background: var(--rail);
  transform: translateX(-50%);
}
.dual-track-ap:hover, .dual-track-ap.is-selected {
  border-color: color-mix(in srgb, var(--el-color-primary) 60%, transparent);
  background: var(--el-color-primary-light-9);
}
.dual-track-ap.is-design .dual-track-ap-id { border-style: dashed; color: var(--el-color-primary-light-3); }
.dual-track-ap.is-design::after { border: 1px solid var(--rail); background: var(--nc-bg-panel); border-radius: 0; transform: translateX(-50%) rotate(45deg); }
.dual-track-chainage, .dual-track-ap-id, .dual-track-ap-owner, .dual-track-status {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dual-track-chainage {
  grid-row: 1;
  color: var(--nc-text-secondary);
  font-family: var(--nc-font-mono, monospace);
  font-size: 13px;
}
.dual-track-ap-id {
  display: flex;
  grid-row: 2;
  align-items: center;
  gap: 4px;
  padding: 3px 5px;
  border: 1px solid var(--nc-border);
  border-radius: 4px;
  background: var(--nc-bg-panel);
  font-size: 14px;
  font-weight: 650;
}
.dual-track-ap-id > span { overflow: hidden; text-overflow: ellipsis; }
.dual-track-ap-id i, .dual-track-ap-symbol {
  flex: 0 0 auto;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--nc-text-secondary);
}
.dual-track-ap-id i.online { background: var(--el-color-success); }
.dual-track-ap-symbol { background: var(--rail); }
.dual-track-ap-owner {
  grid-row: 3;
  padding: 0 5px;
  border: 1px solid color-mix(in srgb, var(--owner) 65%, var(--nc-border));
  border-radius: 3px;
  background: color-mix(in srgb, var(--owner) 16%, var(--nc-bg-panel));
  font-size: 10px;
}
.dual-track-status { grid-row: 4; color: var(--nc-text-secondary); font-size: 10px; }
.dual-track-status.online { color: var(--el-color-success); }
.dual-track-detail { border-top: 1px solid var(--nc-divider); }
.dual-track-counts { display: flex; flex: 1; flex-wrap: wrap; gap: 5px 12px; color: var(--nc-text-secondary); font-size: 12px; }
.dual-track-detail > p { margin: 0; padding: 10px 15px; color: var(--nc-text-secondary); }
.dual-track-detail summary {
  padding: 10px 15px;
  cursor: pointer;
  color: var(--nc-text-secondary);
  font-size: 12px;
}
.dual-track-detail summary strong { margin-inline-start: 4px; color: var(--nc-text-primary); }
.dual-track-detail ul {
  margin: 0;
  padding: 0 15px 10px;
  list-style: none;
}
.dual-track-detail li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 12px;
  min-height: 31px;
  border-bottom: 1px solid var(--nc-divider);
  color: var(--nc-text-secondary);
  font-size: 12px;
}
.dual-track-detail button {
  border: 0;
  color: var(--el-color-primary);
  background: transparent;
  cursor: pointer;
}
.dual-track-detail button:hover { text-decoration: underline; }
button:focus-visible, summary:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 1px;
}
</style>
