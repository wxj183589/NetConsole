<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue'
import type { RailDesignAuxiliaryLine, RailDesignAxisProjection, RailDesignData, RailDesignEngineeringPreview, RailDesignPoint, RailDesignSide, RailDesignStatisticRow } from '../../api/railApDesign'
import { formatRailChainage, formatRailDesignChainage } from '../../utils/railChainage'
import RailApDesignAxis from './RailApDesignAxis.vue'
import RailApDesignCadDrawing from './RailApDesignCadDrawing.vue'
import RailApDesignEngineeringSummary from './RailApDesignEngineeringSummary.vue'
import RailApDesignRecordTable from './RailApDesignRecordTable.vue'
import NcFloatingWindow from '../workspace/NcFloatingWindow.vue'
import { designLabel as label, displayPreviousApDistance, engineeringPointFields } from './railApDesignFields'
import { accessLineTypes } from './railApDesignWorkflow'
import type { ActualCadMarker } from './railApCadGeometry'

const props = withDefaults(defineProps<{
  data: RailDesignData; engineering?: RailDesignEngineeringPreview; intervalLabels?: Record<string, string>
  projectName?: string; versionLabel?: string
  organization?: boolean
  stationId?: string
  actualMarkers?: readonly ActualCadMarker[]
  showDesign?: boolean
}>(), { showDesign: true })
const emit = defineEmits<{
  scope: [scope: { kind: 'all' | 'station' | 'interval' | 'conditions' | 'facilities'; id?: string }]
  actual: [id: string]
  design: [point: RailDesignPoint]
}>()
const layerList = [
  ['left', '下行'], ['right', '上行'], ['points', 'AP 点位'], ['stations', '车站'], ['curve', '曲线'],
  ['chainage', '长短链'], ['environment', '环境区段'], ['stabling', '存车线'], ['turnback', '折返线'],
  ['auxiliary', '辅助线路'], ['access', '出入线 AP'], ['spacing', 'AP 间距'], ['labels', 'AP 编号'],
  ['mileage', '工程公里标'], ['ownership', '车站归属'], ['intervals', '设计区间'],
] as const
const layers = reactive({
  left: true, right: true, points: true, stations: true, curve: true, chainage: true,
  environment: true, stabling: true, turnback: false, auxiliary: false, access: false, spacing: false,
  labels: true, mileage: true, ownership: true, intervals: true,
})
const layersOpen = ref(false)
const filters = reactive({ station: '', interval: '', direction: '', type: '', region: '' })
const zoom = ref(1)
const viewport = ref<HTMLElement>()
const directionCenterX = ref<number>()
let viewportObserver: ResizeObserver | undefined
function updateDirectionCenter(): void {
  const el = viewport.value
  directionCenterX.value = el ? el.scrollLeft + el.clientWidth / 2 : undefined
}
watch(viewport, el => {
  viewportObserver?.disconnect()
  if (el && typeof ResizeObserver !== 'undefined') {
    viewportObserver = new ResizeObserver(updateDirectionCenter)
    viewportObserver.observe(el)
  }
  updateDirectionCenter()
}, { flush: 'post' })
onBeforeUnmount(() => viewportObserver?.disconnect())
const selectedPoint = ref<RailDesignPoint>()
const selectedStation = ref('')
const selectedInterval = ref('')
const selectedCurve = ref<{ side: RailDesignSide; range: RailDesignAxisProjection['ranges'][number]; intervalName: string }>()
const selectedRegion = ref('')
const showDetails = ref(!props.organization)
const drilldown = ref<RailDesignStatisticRow>()
const displayMode = ref<'drawing' | 'conditions' | 'facilities' | 'summary'>('drawing')
let drag: { pointer: number; x: number; y: number; scrollLeft: number; scrollTop: number; moved: boolean } | undefined
const dragging = ref(false)
let suppressClick = false
let clickResetTimer: ReturnType<typeof setTimeout> | undefined

const sides = ['left', 'right'] as const
const summary = computed(() => props.engineering?.engineering_summary)
const stations = computed(() => props.data.stations.map(station => ({ value: station.id, label: station.name })))
const stationById = computed(() => new Map(props.data.stations.map(station => [station.id, station])))
const lineById = computed(() => new Map(props.data.auxiliary.map(line => [line.id, line])))
const sourceTracks = computed(() => props.engineering?.source_auxiliary_tracks || [])
const sourceTrackForPoint = (point: RailDesignPoint) => sourceTracks.value.find(track => track.point_ids.includes(point.id))
const regionById = computed(() => new Map(props.data.regions?.map(region => [region.id, region])))
const intervalById = computed(() => new Map(sides.flatMap(side => props.engineering?.alignments[side]?.intervals || []).map(item => [item.id, item])))
const projectionIntervals = computed(() => new Map(sides.flatMap(side => props.engineering?.alignments[side]?.points || []).map(item => [item.id, item.interval_id])))
const stationDetails = computed(() => stationById.value.get(selectedStation.value))
const stationStats = computed(() => summary.value?.stations.find(item => item.id === selectedStation.value))
const stationIntervals = computed(() => [...intervalById.value.values()].filter(item => item.from_id === selectedStation.value || item.to_id === selectedStation.value))
const stationLines = computed(() => props.data.auxiliary.filter(line => selectedStation.value && line.station_id === selectedStation.value))
const intervalDetails = computed(() => intervalById.value.get(selectedInterval.value))
const regionDetails = computed(() => regionById.value.get(selectedRegion.value))
const regionCount = computed(() => summary.value?.facilities.find(row => row.id === selectedRegion.value))
const regionPoints = computed(() => props.data.points.filter(point => point.active !== false
  && selectedRegion.value && lineById.value.get(point.auxiliary_id || '')?.region_id === selectedRegion.value))
const regions = computed(() => [...regionById.value.values()])
const engineeringFacilities = computed(() => regions.value.filter(region => region.type === 'depot' || region.type === 'parking_yard'))

function pointInterval(point: RailDesignPoint): string {
  return projectionIntervals.value.get(point.id) || point.interval_id
}

function typeOf(point: RailDesignPoint): 'mainline' | 'stabling' | 'turnback' | 'auxiliary' | 'access' {
  if (!point.auxiliary_id) return point.side === 'shared' ? 'auxiliary' : 'mainline'
  const type = lineById.value.get(point.auxiliary_id)?.type || ''
  if (type === 'stabling' || type === 'turnback') return type
  return accessLineTypes.has(type) ? 'access' : 'auxiliary'
}

function matchingPoint(point: RailDesignPoint): boolean {
  const type = typeOf(point)
  const line = lineById.value.get(point.auxiliary_id || '')
  const projection = point.side === 'shared' ? undefined : props.engineering?.alignments[point.side]
  const focus = projection && focusRange(projection)
  const position = projection?.points.find(item => item.id === point.id)?.position_m
  const inFocus = focus && position != null && position >= focus.start && position <= focus.end
  return displayMode.value !== 'conditions' && layers.points && point.active !== false && (type === 'mainline' ? point.side !== 'shared' && layers[point.side] : layers[type])
    && (!filters.station || (type === 'mainline' ? Boolean(inFocus)
      : line?.station_id === filters.station || sourceTrackForPoint(point)?.station_id === filters.station))
    && (!filters.interval || pointInterval(point) === filters.interval)
    && (!filters.direction || point.direction === filters.direction)
    && (!filters.type || type === filters.type)
    && (!filters.region || line?.region_id === filters.region)
}

const points = computed(() => props.showDesign === false ? [] : props.data.points.filter(matchingPoint))
const visibleIds = computed(() => new Set(points.value.map(point => point.id)))
const spacing = computed(() => Object.fromEntries(points.value.map(point => [
  point.id, displayPreviousApDistance(point) || String(props.engineering?.point_spacing?.[point.id]?.distance_m ?? ''),
])))
const spacingStatus = computed(() => Object.fromEntries(Object.entries(props.engineering?.point_spacing || {})
  .map(([id, value]) => [id, value.status])))
const focusMode = computed(() => Boolean(filters.station) && !filters.interval)
const defaultWidth = computed(() => focusMode.value
  ? Math.max(2200, Math.min(7800, 400 + points.value.length * 60))
  : Math.max(2400, Math.min(9000, 400 + points.value.length * 36)))
const axisWidth = computed(() => zoom.value === 0 ? Math.max(900, viewport.value?.clientWidth || 1200) : Math.round(defaultWidth.value * zoom.value))
const matchingAuxiliary = computed(() => props.data.auxiliary.filter(line => {
  const type = line.type === 'stabling' || line.type === 'turnback' ? line.type : accessLineTypes.has(line.type) ? 'access' : 'auxiliary'
  return displayMode.value !== 'conditions' && layers[type] && (!filters.type || filters.type === type) && (!filters.region || filters.region === line.region_id)
    && (!filters.station || filters.station === line.station_id
      || sourceTracks.value.some(track => track.parent_id === line.id && track.station_id === filters.station)
      || points.value.some(point => point.auxiliary_id === line.id))
    && !filters.interval && (!filters.direction || filters.direction === line.direction || filters.direction === 'not_applicable')
}))
type SourceTrack = NonNullable<RailDesignEngineeringPreview['source_auxiliary_tracks']>[number]
type AccessPair = { id: string; down: RailDesignAuxiliaryLine; up: RailDesignAuxiliaryLine }
const accessPairs = computed<AccessPair[]>(() => {
  const grouped = new Map<string, RailDesignAuxiliaryLine[]>()
  for (const line of matchingAuxiliary.value) {
    if (!accessLineTypes.has(line.type) || line.positioning !== 'chainage' || !line.connection_uid
      || !line.region_id || !line.start_name || !line.end_name || !line.chainage_prefix
      || typeof line.start_m !== 'number' || typeof line.end_m !== 'number' || line.start_m >= line.end_m
      || !props.engineering?.aux_alignments?.[line.id] || !['up', 'down'].includes(line.direction || '')) continue
    const key = JSON.stringify([line.connection_uid, line.region_id, line.start_name, line.end_name])
    grouped.set(key, [...(grouped.get(key) || []), line])
  }
  return [...grouped].flatMap(([id, lines]) => {
    const down = lines.filter(line => line.direction === 'down')
    const up = lines.filter(line => line.direction === 'up')
    return down.length === 1 && up.length === 1 ? [{ id, down: down[0]!, up: up[0]! }] : []
  })
})
const pairedAccessIds = computed(() => new Set(accessPairs.value.flatMap(pair => [pair.down.id, pair.up.id])))
const displayAuxiliary = computed(() => matchingAuxiliary.value.flatMap<{ line: RailDesignAuxiliaryLine; track?: SourceTrack }>(line => {
  if (pairedAccessIds.value.has(line.id)) return []
  const projectedIds = new Set(props.engineering?.connected_auxiliary_tracks?.map(track => track.id))
  const tracks = sourceTracks.value.filter(track => track.parent_id === line.id && !projectedIds.has(track.id))
  if (line.type === 'stabling' && sourceTracks.value.some(track => track.parent_id === line.id) && !tracks.length) return []
  return tracks.length ? tracks.map(track => ({ line: track, track })) : [{ line, track: undefined }]
}))
function accessAxes(pair: AccessPair): Partial<Record<'left' | 'right', RailDesignAxisProjection>> {
  const make = (line: RailDesignAuxiliaryLine) => {
    const projection = props.engineering?.aux_alignments?.[line.id]
    if (!projection) return undefined
    return { ...projection, direction: line.direction!, anchors: [
      { id: `access:${pair.id}:start`, name: line.start_name!, kind: 'endpoint' as const,
        mileage_m: line.start_m!, position_m: 0 },
      { id: `access:${pair.id}:end`, name: line.end_name!, kind: 'endpoint' as const,
        mileage_m: line.end_m!, position_m: projection.length_m },
    ], points: projection.points.filter(item => points.value.some(point => point.id === item.id)) }
  }
  return { left: make(pair.down), right: make(pair.up) }
}
function accessPoints(pair: AccessPair): RailDesignPoint[] {
  return points.value.filter(point => point.auxiliary_id === pair.down.id || point.auxiliary_id === pair.up.id)
    .map(point => ({ ...point, side: point.auxiliary_id === pair.down.id ? 'left' : 'right',
      direction: point.auxiliary_id === pair.down.id ? 'down' : 'up',
      chainage_prefix: point.chainage_prefix || (point.auxiliary_id === pair.down.id
        ? pair.down.chainage_prefix : pair.up.chainage_prefix) }))
}

function sourceTrackRange(track: SourceTrack): string {
  const side = track.side === 'shared' ? undefined : track.side
  const options = { side, prefix: track.chainage_prefix }
  const start = formatRailChainage(track.start_m, options)
  const end = formatRailChainage(track.end_m, options)
  return start && end ? `${start} – ${end}` : ''
}
function accessPairIssue(line: RailDesignAuxiliaryLine): string {
  if (!accessLineTypes.has(line.type) || pairedAccessIds.value.has(line.id)) return ''
  const missing = [
    !line.direction && '上下行方向', !line.connection_uid && '接轨对象',
    !line.region_id && '工程区域', !line.start_name && '站端名称', !line.end_name && '场段端名称',
    (line.positioning !== 'chainage' || typeof line.start_m !== 'number' || typeof line.end_m !== 'number') && '工程起止里程',
    !line.chainage_prefix && '公里标前缀',
  ].filter(Boolean)
  return missing.length ? `双线图待完善：缺少${missing.join('、')}` : '双线图待完善：缺少同一连接关系的另一方向工程线路'
}

function axis(projection?: RailDesignAxisProjection | null): RailDesignAxisProjection | undefined {
  if (!projection) return
  const interval = projection.intervals.find(item => item.id === filters.interval)
  if (filters.interval && !interval) return
  const focus = focusRange(projection)
  const start = interval?.start_m ?? focus?.start ?? 0
  const end = interval?.end_m ?? focus?.end ?? projection.length_m
  return {
    ...projection, length_m: end - start,
    anchors: projection.anchors.filter(item => (!layers.stations ? item.kind === 'endpoint' : true)
      && (item.position_m >= start && item.position_m <= end || Boolean(interval && [interval.from_id, interval.to_id].includes(item.id))))
      .map(item => ({ ...item, position_m: Math.max(0, Math.min(end - start, item.position_m - start)) })),
    points: projection.points.filter(item => visibleIds.value.has(item.id)
      && item.position_m >= start && item.position_m <= end).map(item => ({ ...item, position_m: item.position_m - start })),
    intervals: projection.intervals.filter(item => (interval ? item.id === interval.id : item.start_m < end && item.end_m > start))
      .map(item => ({ ...item, start_m: Math.max(start, item.start_m) - start, end_m: Math.min(end, item.end_m) - start })),
    ranges: projection.ranges.filter(item => layers[item.kind] && item.start_m < end && item.end_m > start)
      .map(item => ({ ...item, start_m: Math.max(start, item.start_m) - start, end_m: Math.min(end, item.end_m) - start })),
    ownership_segments: projection.ownership_segments?.filter(item => item.start_m < end && item.end_m > start)
      .map(item => ({ ...item, start_m: Math.max(start, item.start_m) - start, end_m: Math.min(end, item.end_m) - start })),
  }
}

const visibleActualMarkers = computed(() => (props.actualMarkers || []).flatMap(marker => {
  if (!layers.points || filters.type && filters.type !== 'mainline') return []
  const projection = props.engineering?.alignments[marker.side]
  if (!projection || filters.direction && projection.direction !== filters.direction) return []
  const interval = projection.intervals.find(item => item.id === filters.interval)
  if (filters.interval && !interval) return []
  const focus = focusRange(projection)
  const start = interval?.start_m ?? focus?.start ?? 0
  const end = interval?.end_m ?? focus?.end ?? projection.length_m
  return marker.position >= start && marker.position <= end
    ? [{ ...marker, position: marker.position - start }] : []
}))

const visibleConnectedTracks = computed(() => (props.engineering?.connected_auxiliary_tracks || []).flatMap(track => {
  const layer = track.type === 'stabling' ? 'stabling' : track.type === 'turnback' ? 'turnback' : 'auxiliary'
  if (!layers[layer] || filters.type && filters.type !== layer || filters.region) return []
  if (filters.station && track.station_id && track.station_id !== filters.station) return []
  const source = props.engineering?.alignments[track.start_side]
  if (!source) return []
  const interval = source.intervals.find(item => item.id === filters.interval)
  const focus = focusRange(source)
  const start = interval?.start_m ?? focus?.start ?? 0
  const end = interval?.end_m ?? focus?.end ?? source.length_m
  if (track.start_position_m < start || track.end_position_m > end) return []
  const endSource = track.end_side && props.engineering?.alignments[track.end_side]
  const endFocus = endSource && focusRange(endSource)
  const endInterval = endSource?.intervals.find(item => item.id === filters.interval)
  const endStart = endInterval?.start_m ?? endFocus?.start ?? 0
  return [{ ...track, start_position_m: track.start_position_m - start,
    end_position_m: track.end_position_m - start,
    start_connection_position_m: track.start_connection_position_m == null ? undefined : track.start_connection_position_m - start,
    end_connection_position_m: track.end_connection_position_m == null ? undefined : track.end_connection_position_m - endStart,
    points: track.points.filter(item => item.position_m >= start && item.position_m <= end)
      .map(item => ({ ...item, position_m: item.position_m - start })) }]
}))

function focusRange(projection: RailDesignAxisProjection): { start: number; end: number } | undefined {
  if (!focusMode.value) return
  const anchors = projection.anchors.filter(item => item.kind === 'station').sort((a, b) => a.position_m - b.position_m)
  const index = anchors.findIndex(item => item.id === filters.station)
  if (index < 0) return
  return {
    start: index ? anchors[index - 1]!.position_m : 0,
    end: index < anchors.length - 1 ? anchors[index + 1]!.position_m : projection.length_m,
  }
}

function resetDetails() {
  selectedPoint.value = undefined
  selectedStation.value = ''
  selectedInterval.value = ''
  selectedCurve.value = undefined
  selectedRegion.value = ''
  drilldown.value = undefined
  showDetails.value = true
}

function openPoint(point: RailDesignPoint) {
  if (props.organization) { emit('design', point); return }
  resetDetails(); selectedPoint.value = point
}
function openCurve(side: RailDesignSide, range: RailDesignAxisProjection['ranges'][number], intervalName: string) {
  resetDetails(); selectedCurve.value = { side, range, intervalName }
}
function centerStation(): void {
  void nextTick(() => {
    const el = viewport.value
    const projection = [props.engineering?.alignments.left, props.engineering?.alignments.right]
      .find(item => item?.anchors.some(anchor => anchor.id === filters.station))
    const range = projection && focusRange(projection)
    const position = projection?.anchors.find(item => item.id === filters.station)?.position_m
    if (el && range && position != null && range.end > range.start) {
      el.scrollLeft = Math.max(0, (position - range.start) / (range.end - range.start) * el.scrollWidth - el.clientWidth / 2)
    }
  })
}
function openStation(id: string) {
  resetDetails(); filters.station = id; filters.interval = ''; selectedStation.value = id; zoom.value = 1; displayMode.value = 'drawing'
  if (props.organization) showDetails.value = false
  centerStation(); emit('scope', { kind: 'station', id })
}
function openInterval(id: string) {
  resetDetails(); selectedInterval.value = id; filters.station = ''; filters.interval = id; displayMode.value = 'drawing'
  emit('scope', { kind: 'interval', id })
}
function closeIntervalFilter(): void {
  filters.interval = ''
  resetDetails()
  emit('scope', { kind: 'all' })
}
function changeIntervalFilter(): void {
  if (filters.interval) openInterval(filters.interval)
  else closeIntervalFilter()
}
function openRegion(id: string) {
  resetDetails(); selectedRegion.value = id; filters.region = id
  if (displayMode.value !== 'summary') displayMode.value = 'facilities'
  emit('scope', { kind: 'facilities', id })
}
function openDrilldown(row: RailDesignStatisticRow) { resetDetails(); drilldown.value = row }
function clearFilters() {
  Object.assign(filters, { station: '', interval: '', direction: '', type: '', region: '' })
  resetDetails()
  zoom.value = 1
  void nextTick(() => { if (viewport.value) viewport.value.scrollLeft = 0 })
  emit('scope', { kind: 'all' })
}

function show(mode: typeof displayMode.value) {
  displayMode.value = mode
  if (mode === 'conditions' || mode === 'facilities') emit('scope', { kind: mode, id: mode === 'facilities' ? filters.region || undefined : undefined })
  else if (mode === 'drawing') {
    if (filters.interval) emit('scope', { kind: 'interval', id: filters.interval })
    else if (filters.station) emit('scope', { kind: 'station', id: filters.station })
    else if (filters.region) emit('scope', { kind: 'facilities', id: filters.region })
    else emit('scope', { kind: 'all' })
  }
}

function applyZoom(value: number) {
  const el = viewport.value
  const position = el && el.scrollWidth > el.clientWidth ? el.scrollLeft / (el.scrollWidth - el.clientWidth) : 0
  zoom.value = value
  void nextTick(() => { if (el) el.scrollLeft = position * (el.scrollWidth - el.clientWidth) })
}
function resetView(): void {
  zoom.value = 1
  if (focusMode.value) centerStation()
  else if (viewport.value) viewport.value.scrollLeft = 0
}

function beginPan(event: PointerEvent) {
  if (event.button !== 0 || event.pointerType && event.pointerType !== 'mouse' || !viewport.value
    || (event.target as Element).closest('button, input, select, textarea, a')) return
  drag = { pointer: event.pointerId, x: event.clientX, y: event.clientY,
    scrollLeft: viewport.value.scrollLeft, scrollTop: viewport.value.scrollTop, moved: false }
}
function pan(event: PointerEvent) {
  if (drag?.pointer !== event.pointerId || !viewport.value || event.buttons === 0) return
  if (!drag.moved && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 5) return
  if (!drag.moved) {
    drag.moved = true
    dragging.value = true
    viewport.value.setPointerCapture?.(event.pointerId)
  }
  event.preventDefault()
  viewport.value.scrollLeft = drag.scrollLeft + drag.x - event.clientX
  viewport.value.scrollTop = drag.scrollTop + drag.y - event.clientY
}
function endPan(event?: PointerEvent) {
  if (!drag || event && drag.pointer !== event.pointerId) return
  const finished = drag
  drag = undefined
  dragging.value = false
  if (finished.moved) {
    suppressClick = true
    if (clickResetTimer) clearTimeout(clickResetTimer)
    clickResetTimer = setTimeout(() => { suppressClick = false; clickResetTimer = undefined }, 0)
  }
  if (viewport.value?.hasPointerCapture?.(finished.pointer)) viewport.value.releasePointerCapture(finished.pointer)
}
function preventClickAfterPan(event: MouseEvent) {
  if (!suppressClick) return
  event.preventDefault()
  event.stopPropagation()
  suppressClick = false
}
function cancelPanOnBlur() { endPan() }
window.addEventListener('blur', cancelPanOnBlur)
onBeforeUnmount(() => {
  window.removeEventListener('blur', cancelPanOnBlur)
  if (clickResetTimer) clearTimeout(clickResetTimer)
})

function scrollWithKeyboard(event: KeyboardEvent): void {
  const el = viewport.value
  if (!el || event.target !== el) return
  const distance = Math.max(100, el.clientWidth / 3)
  if (event.key === 'ArrowLeft') el.scrollLeft -= distance
  else if (event.key === 'ArrowRight') el.scrollLeft += distance
  else if (event.key === 'Home') el.scrollLeft = 0
  else if (event.key === 'End') el.scrollLeft = el.scrollWidth - el.clientWidth
  else return
  event.preventDefault()
}

const drilled = computed(() => {
  const ids = new Set(drilldown.value?.point_ids)
  return props.data.points.filter(point => ids.has(point.id))
})
const intervalPoints = computed(() => props.data.points.filter(point => point.active !== false && selectedInterval.value && pointInterval(point) === selectedInterval.value))
const fields = computed(() => engineeringPointFields(stations.value, false, [], item => (
  props.intervalLabels?.[item.id] || intervalById.value.get(pointInterval(item))?.name || label('待确定')
)))
const ownerPosition = computed(() => {
  const point = selectedPoint.value
  if (!point || point.side === 'shared' || point.auxiliary_id) return ''
  const station = stationById.value.get(point.owner_station_id)
  const projected = props.engineering?.alignments[point.side]
  const located = projected?.points.find(item => item.id === point.id)?.position_m
  const anchor = projected?.anchors.find(item => item.id === station?.id)?.position_m
  return located == null || anchor == null || located === anchor ? label('待确定') : label(located < anchor ? '小里程' : '大里程')
})
watch(() => props.versionLabel, () => { clearFilters(); zoom.value = 1 })
watch(() => [props.stationId, props.versionLabel] as const, ([station]) => {
  if (station) openStation(station)
}, { immediate: true })
watch(() => props.engineering, () => { if (focusMode.value && displayMode.value === 'drawing') centerStation() })
watch(() => props.data, next => {
  if (selectedPoint.value) selectedPoint.value = next.points.find(point => point.id === selectedPoint.value?.id)
})
</script>

<template>
  <section class="construction-preview" :class="{ 'organization-preview': organization }" :aria-label="label('施工图预览')">
    <header v-if="!organization" class="preview-toolbar">
      <strong>{{ projectName }} <small v-if="versionLabel">{{ versionLabel }}</small></strong>
      <button type="button" :aria-pressed="displayMode === 'drawing'" @click="show('drawing')">{{ label('工程线路示意') }}</button>
      <button type="button" :aria-pressed="displayMode === 'conditions'" @click="show('conditions')">{{ label('正线工程条件') }}</button>
      <button type="button" :aria-pressed="displayMode === 'facilities'" @click="show('facilities')">{{ label('车辆段与停车场') }}</button>
      <button type="button" :aria-pressed="displayMode === 'summary'" @click="show('summary')">{{ label('统计') }}</button>
      <button type="button" :aria-pressed="showDetails" @click="showDetails = !showDetails">{{ label('工程属性') }}</button>
    </header>
    <div class="preview-filters">
      <label v-if="!stationId">{{ label('车站') }} <select v-model="filters.station" @change="filters.station ? openStation(filters.station) : clearFilters()">
        <option value="">{{ label('全部') }}</option><option v-for="station in stations" :key="station.value" :value="station.value">{{ station.label }}</option>
      </select></label>
      <label>工程区间 <select v-model="filters.interval" @change="changeIntervalFilter">
        <option value="">{{ label('全部') }}</option><option v-for="item in intervalById.values()" :key="item.id" :value="item.id">{{ item.name }}</option>
      </select></label>
      <label>{{ label('线路方向') }} <select v-model="filters.direction">
        <option value="">{{ label('全部') }}</option><option value="up">{{ label('上行') }}</option><option value="down">{{ label('下行') }}</option>
        <option value="not_applicable">{{ label('不适用') }}</option>
      </select></label>
      <details class="preview-filter-more" :open="!organization">
        <summary v-if="organization">更多筛选</summary>
        <label>{{ label('线路类型') }} <select v-model="filters.type">
          <option value="">{{ label('全部') }}</option><option value="mainline">{{ label('正线 AP 布点') }}</option>
          <option v-for="[key, title] in layerList.slice(7, 11)" :key="key" :value="key">{{ label(title) }}</option>
        </select></label>
        <label>{{ label('区域') }} <select v-model="filters.region" @change="filters.region ? openRegion(filters.region) : emit('scope', { kind: 'all' })">
          <option value="">{{ label('全部') }}</option><option v-for="region in regionById.values()" :key="region.id" :value="region.id">{{ region.name }}</option>
        </select></label>
      </details>
      <button type="button" @click="clearFilters">{{ label('清空筛选') }}</button>
    </div>
    <div class="preview-workspace">
      <div v-if="organization" class="preview-layer-control">
        <button type="button" :aria-expanded="layersOpen" @click="layersOpen = !layersOpen">图层</button>
        <div v-if="layersOpen" class="preview-layers preview-layers-float">
          <strong>图层</strong>
          <label v-for="[key, name] in layerList" :key="key"><input v-model="layers[key]" type="checkbox">{{ label(name) }}</label>
        </div>
      </div>
      <details v-else class="preview-layers" :open="!organization">
        <summary>图层</summary>
        <label v-for="[key, name] in layerList" :key="key"><input v-model="layers[key]" type="checkbox">{{ label(name) }}</label>
      </details>
      <main class="preview-body">
        <template v-if="displayMode === 'summary'">
          <RailApDesignEngineeringSummary v-if="summary" :summary="summary" @drill="openDrilldown" @manual="openRegion" />
          <p v-else>{{ label('工程计算暂不可用') }}</p>
        </template>
        <section v-else-if="displayMode === 'facilities'" class="preview-facilities">
          <h3>{{ label('车辆段与停车场') }}</h3>
          <button v-for="region in engineeringFacilities" :key="region.id" type="button"
            :aria-pressed="selectedRegion === region.id" @click="openRegion(region.id)">{{ region.name }}</button>
        </section>
        <template v-else>
          <div class="preview-zoom">
            <button type="button" :disabled="zoom <= .5 && zoom !== 0" @click="applyZoom(Math.max(.5, (zoom || 1) - .25))">{{ label('缩小') }}</button>
            <button type="button" :disabled="zoom >= 3" @click="applyZoom(Math.min(3, (zoom || 1) + .25))">{{ label('放大') }}</button>
            <button type="button" @click="applyZoom(0)">{{ label('适应宽度') }}</button>
            <button type="button" @click="resetView">{{ label('重置视图') }}</button>
          </div>
          <div ref="viewport" class="preview-viewport" :class="{ 'station-focus': focusMode, 'auxiliary-only': Boolean(filters.type && filters.type !== 'mainline' && !visibleConnectedTracks.length), 'is-panning': dragging }" tabindex="0" :aria-label="label('工程线路示意')" @scroll="updateDirectionCenter"
            @pointerdown="beginPan" @pointermove="pan" @pointerup="endPan" @pointercancel="endPan" @lostpointercapture="endPan" @click.capture="preventClickAfterPan" @keydown="scrollWithKeyboard">
            <RailApDesignCadDrawing v-if="(!filters.type || filters.type === 'mainline' || visibleConnectedTracks.length > 0) && !filters.region && engineering"
              :axes="{
                left: layers.left && (!filters.direction || engineering.alignments.left?.direction === filters.direction)
                  && (!filters.interval || engineering.alignments.left?.intervals.some(item => item.id === filters.interval))
                  ? axis(engineering.alignments.left) : undefined,
                right: layers.right && (!filters.direction || engineering.alignments.right?.direction === filters.direction)
                  && (!filters.interval || engineering.alignments.right?.intervals.some(item => item.id === filters.interval))
                  ? axis(engineering.alignments.right) : undefined,
              }"
              :prefixes="{ left: data.left.chainage_prefix, right: data.right.chainage_prefix }"
              :directions="{ left: data.left.direction, right: data.right.direction }"
              :points="points" :width="axisWidth" :direction-center-x="directionCenterX" :selected-id="selectedPoint?.id" :focused-station-id="filters.station"
              :show-points="layers.points" :show-labels="layers.labels" :show-stations="layers.stations"
              :show-ownership="layers.ownership" :show-curves="layers.curve" :show-chainage="layers.mileage"
              :show-intervals="layers.intervals" :show-spacing="layers.spacing" :spacing="spacing" :spacing-status="spacingStatus"
              :connected-auxiliary-tracks="visibleConnectedTracks"
              :actual-markers="visibleActualMarkers" :fit-height="organization" @actual="emit('actual', $event)"
              @point="openPoint" @station="openStation" @interval="openInterval" @curve="openCurve" />
            <section v-for="pair in accessPairs" :key="pair.id" class="preview-access-pair" :data-access-pair="pair.id">
              <h3>{{ regionById.get(pair.down.region_id || '')?.name || pair.down.name }}</h3>
              <RailApDesignCadDrawing :axes="accessAxes(pair)" :points="accessPoints(pair)" :width="axisWidth" :direction-center-x="directionCenterX"
                :prefixes="{ left: pair.down.chainage_prefix, right: pair.up.chainage_prefix }"
                :directions="{ left: 'down', right: 'up' }" :selected-id="selectedPoint?.id"
                :show-points="layers.points" :show-labels="layers.labels" :show-chainage="layers.mileage"
                :show-stations="layers.stations" :show-curves="false" :show-intervals="false" :show-ownership="false"
                @point="openPoint" />
            </section>
            <section v-for="{ line, track } in displayAuxiliary" :key="line.id" class="preview-auxiliary" :data-aux-track="line.id">
              <h3>{{ line.name }}</h3>
              <p v-if="accessPairIssue(line)" class="preview-endpoint-pending">{{ accessPairIssue(line) }}</p>
              <p v-if="track?.bounds_source === 'observed_points'" class="preview-source-bounds">
                <span>{{ label('源表点位范围') }} {{ sourceTrackRange(track) }}</span>
                <span v-if="line.type !== 'stabling'" class="preview-endpoint-pending">{{ label('端点资料待补充') }}</span>
              </p>
              <RailApDesignAxis :side="track?.side === 'shared' ? undefined : track?.side" :prefix="line.chainage_prefix" :local="line.positioning === 'local'" :projection="axis(engineering?.aux_alignments?.[line.id])"
                :points="points" :selected-id="selectedPoint?.id" :viewport-width="axisWidth" shared-viewport readable :show-spacing="layers.spacing"
                :spacing-labels="spacing" show-point-chainage :edge-endpoint-labels="line.type !== 'stabling'"
                :hide-endpoint-labels="line.type === 'stabling'" preview-ap-colors @point="openPoint" />
              <div v-if="!engineering?.aux_alignments?.[line.id]" class="preview-point-links">
                <button v-for="point in points.filter(item => item.auxiliary_id === line.id)" :key="point.id" type="button" @click="openPoint(point)">{{ point.code }}</button>
              </div>
            </section>
          </div>
          <RailApDesignRecordTable v-if="filters.type && filters.type !== 'mainline' && points.length"
            table-id="ap-design-auxiliary-preview" :title="label('AP 点位')" :rows="points"
            :fields="fields" :editable="false" :max-height="420" @select="openPoint" />
        </template>
        <RailApDesignRecordTable v-if="drilldown" table-id="ap-design-construction-drilldown" :title="drilldown.name"
          :rows="drilled" :fields="fields" :editable="false" @select="openPoint" />
      </main>
      <NcFloatingWindow v-if="selectedPoint || selectedCurve || stationDetails || intervalDetails || regionDetails"
        v-model="showDetails" :title="label('工程属性')" route-key="/rail-transit/ap-design" window-id="engineering-properties"
        :min-width="320" :min-height="300" :preferred-width="380" :preferred-height="640" initial-position="right">
      <aside class="preview-properties" :aria-label="label('工程属性')">
        <template v-if="selectedPoint">
          <strong>{{ selectedPoint.code }}</strong>
          <dl>
            <dt>{{ label('归属车站') }}</dt><dd>{{ stationById.get(selectedPoint.owner_station_id)?.name || '—' }}</dd>
            <dt>区间类型</dt><dd>{{ selectedPoint.interval_source === 'design_geometry' || selectedPoint.interval_source === 'workbook_station_chainage' ? '设计派生区间' : selectedPoint.interval_id ? '正式或人工区间' : '未关联' }}</dd>
            <dt>工程区间</dt><dd>{{ intervalLabels?.[selectedPoint.id] || intervalById.get(pointInterval(selectedPoint))?.name || '—' }}</dd>
            <dt>关联来源</dt><dd>{{ selectedPoint.interval_source || '待确认' }}{{ selectedPoint.locked ? ' · 已锁定' : '' }}</dd>
            <dt>{{ label('所属线路') }}</dt><dd>{{ lineById.get(selectedPoint.auxiliary_id || '')?.name || label(selectedPoint.side === 'left' ? '左线' : selectedPoint.side === 'right' ? '右线' : '共用') }}</dd>
            <dt>行车方向</dt><dd>{{ selectedPoint.direction === 'up' ? '上行' : selectedPoint.direction === 'down' ? '下行' : '不适用' }}</dd>
            <dt>{{ label('工程公里标（m）') }}</dt><dd>{{ formatRailDesignChainage(selectedPoint) || selectedPoint.location || '—' }}</dd>
            <dt>曲线半径</dt><dd>{{ selectedPoint.curve_radius_m == null ? '—' : `R ${selectedPoint.curve_radius_m} m` }}</dd>
            <dt v-if="ownerPosition">{{ label('归属里程侧') }}</dt><dd v-if="ownerPosition">{{ ownerPosition }}</dd>
            <dt>{{ label('辅助线路') }}</dt><dd>{{ lineById.get(selectedPoint.auxiliary_id || '')?.name || '—' }}</dd>
            <dt>{{ label('距上个 AP（m）') }}</dt><dd>{{ spacing[selectedPoint.id] || displayPreviousApDistance(selectedPoint) || '—' }}</dd>
            <dt>{{ label('备注') }}</dt><dd>{{ selectedPoint.remark || '—' }}</dd>
            <dt>{{ label('点位来源') }}</dt><dd>{{ label(selectedPoint.source === 'import' ? '导入' : selectedPoint.source === 'manual' ? '人工编辑' : '自动生成') }} {{ selectedPoint.source_sheet }} {{ selectedPoint.source_row }}</dd>
          </dl>
        </template>
        <template v-else-if="selectedCurve">
          <strong>{{ selectedCurve.range.label }}</strong>
          <dl>
            <dt>行车方向</dt><dd>{{ selectedCurve.side === 'left' ? data.left.direction === 'down' ? '下行' : '上行' : data.right.direction === 'down' ? '下行' : '上行' }}</dd>
            <dt>原始曲线起点</dt><dd>{{ selectedCurve.range.source_start_m == null ? '资料缺失' : formatRailChainage(selectedCurve.range.source_start_m, { side: selectedCurve.side, prefix: data[selectedCurve.side].chainage_prefix }) }}</dd>
            <dt>原始曲线终点</dt><dd>{{ selectedCurve.range.source_end_m == null ? '资料缺失' : formatRailChainage(selectedCurve.range.source_end_m, { side: selectedCurve.side, prefix: data[selectedCurve.side].chainage_prefix }) }}</dd>
            <dt>所属设计区间</dt><dd>{{ selectedCurve.intervalName }}</dd>
          </dl>
        </template>
        <template v-else-if="stationDetails">
          <strong>{{ stationDetails.name }}</strong>
          <p>{{ label('归属站 AP') }} {{ stationStats?.count ?? '—' }}</p>
          <p>{{ label('左线') }} {{ stationStats?.left ?? '—' }} · {{ label('右线') }} {{ stationStats?.right ?? '—' }}</p>
          <h4>{{ label('相邻区间') }}</h4>
          <button v-for="item in stationIntervals" :key="item.id" type="button" @click="openInterval(item.id)">{{ item.name }}</button>
          <h4 v-if="stationLines.length">{{ label('辅助线路') }}</h4>
          <span v-for="line in stationLines" :key="line.id" class="preview-line">{{ line.name }}</span>
        </template>
        <template v-else-if="intervalDetails">
          <strong>{{ intervalDetails.name }}</strong>
          <p>{{ label('设计点位') }} {{ intervalPoints.reduce((total, item) => total + (item.quantity ?? 1), 0) }}</p>
          <div class="preview-point-links"><button v-for="point in intervalPoints" :key="point.id" type="button" @click="openPoint(point)">{{ point.code }}</button></div>
        </template>
        <template v-else-if="regionDetails">
          <strong>{{ regionDetails.name }}</strong>
          <p>{{ label('人工数量') }} {{ regionCount?.count ?? '—' }}</p>
          <p>{{ label('库内 AP') }} {{ regionCount?.indoor_count ?? '—' }} · {{ label('场站内 AP') }} {{ regionCount?.yard_count ?? '—' }}</p>
          <p>{{ label('设计点位') }} {{ regionPoints.reduce((total, item) => total + (item.quantity ?? 1), 0) }}</p>
          <div class="preview-point-links"><button v-for="point in regionPoints" :key="point.id" type="button" @click="openPoint(point)">{{ point.code }}</button></div>
        </template>
      </aside>
      </NcFloatingWindow>
    </div>
  </section>
</template>

<style scoped>
.construction-preview { display: flex; flex-direction: column; min-height: 0; gap: 8px; flex: 1; }
.organization-preview { min-height: 0; }
.preview-toolbar, .preview-filters, .preview-zoom { display: flex; flex-wrap: wrap; align-items: center; gap: 5px 10px; }
.preview-toolbar strong { margin-inline-end: auto; }
.preview-toolbar small { color: var(--nc-text-secondary); }
.preview-filters { padding-block: 4px; }
.preview-filters label, .preview-layers label { display: flex; gap: 4px; align-items: center; font-size: 12px; }
.preview-filters select, button { color: inherit; background: var(--nc-bg-panel); border: 1px solid var(--nc-border); border-radius: 4px; padding: 3px 6px; font-size: 12px; }
button, select { cursor: pointer; }
button[aria-pressed='true'] { color: var(--el-color-primary); border-color: var(--el-color-primary); }
.preview-workspace { display: grid; grid-template-columns: 113px minmax(0, 1fr); gap: 8px; flex: 1; min-height: 0; }
.preview-layers, .preview-properties { display: grid; align-content: start; gap: 6px; overflow: auto; min-height: 0; border: 1px solid var(--nc-border); padding: 8px; border-radius: 5px; background: var(--nc-bg-panel); }
.preview-layers summary { cursor: pointer; font-size: 12px; font-weight: 650; }
.preview-properties { width: 100%; box-sizing: border-box; }
h3, h4, p, dl, dd { margin: 0; }
h3, h4 { font-size: 13px; }
.preview-properties dl { display: grid; gap: 4px; overflow-wrap: anywhere; }
.preview-properties dt { color: var(--nc-text-secondary); font-size: 11px; }
.preview-properties p, .preview-properties dd, .preview-line { font-size: 12px; }
.preview-body { min-width: 0; min-height: 0; overflow: auto; display: flex; flex-direction: column; gap: 8px; }
.preview-viewport { display: flex; flex-direction: column; flex: 1 1 0; min-width: 0; min-height: 0; gap: 18px; overflow: auto; background: var(--nc-rail-cad-canvas); cursor: grab; user-select: none; -webkit-user-select: none; }
.preview-viewport :deep(*) { user-select: none; -webkit-user-select: none; }
.preview-viewport.station-focus { gap: 24px; }
.preview-viewport.auxiliary-only { flex: 0 1 auto; min-height: 340px; max-height: min(58vh, 540px); }
.preview-viewport > * { flex: 0 0 auto; }
.preview-viewport > .cad-drawing { margin-block: auto; }
.preview-viewport.is-panning, .preview-viewport.is-panning :deep(*) { cursor: grabbing; }
.preview-viewport:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
.preview-auxiliary { display: grid; gap: 4px; min-width: 0; }
.preview-access-pair { display: grid; gap: 4px; min-width: 0; }
.preview-source-bounds { display: flex; flex-wrap: wrap; align-items: baseline; gap: 3px 12px; color: var(--nc-text-secondary); font-size: 12px; }
.preview-endpoint-pending { color: var(--el-color-warning); }
.preview-point-links { display: flex; flex-wrap: wrap; gap: 4px; }
.preview-facilities { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
@media (max-width: 1100px) {
  .preview-workspace { grid-template-columns: 95px minmax(0, 1fr); position: relative; }
}

.organization-preview { gap: 4px; }
.organization-preview .preview-filters { gap: 4px 8px; padding: 3px 6px; border: 1px solid var(--nc-border); border-radius: 5px; background: var(--nc-bg-panel); }
.organization-preview .preview-filters label { font-size: 11px; }
.preview-filter-more { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; }
.organization-preview .preview-filter-more summary { cursor: pointer; color: var(--nc-text-secondary); font-size: 11px; }
.organization-preview .preview-workspace { position: relative; grid-template-columns: minmax(0, 1fr); gap: 6px; }
.organization-preview .preview-layers { gap: 4px; padding: 6px; }
.organization-preview .preview-body { gap: 4px; }
.organization-preview .preview-viewport { gap: 8px; }
.organization-preview .preview-viewport.station-focus { gap: 12px; }
.organization-preview .preview-layer-control { position: absolute; z-index: 2; top: 6px; left: 6px; }
.organization-preview .preview-layer-control > button { box-shadow: 0 2px 8px rgb(0 0 0 / 18%); }
.organization-preview .preview-layers-float { position: absolute; top: calc(100% + 4px); left: 0; width: min(220px, 38vw); max-height: min(60vh, 520px); box-sizing: border-box; box-shadow: 0 6px 18px rgb(0 0 0 / 22%); }
.organization-preview :deep(.cad-drawing), .organization-preview :deep(.cad-fit-height) { height: 100%; min-height: 0; max-height: none; }
</style>
