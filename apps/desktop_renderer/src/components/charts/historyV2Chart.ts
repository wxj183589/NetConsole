import type { NetConsoleChartTokens } from '../../theme/echarts'
import {
  createMultiSeriesTimeChartBaseOption,
  createTimeChartLinePresentation,
  stableTimeChartSeriesColor,
} from './multiSeriesTimeChart'
import type { HistoryV2Event, HistoryV2MetricDefinition, HistoryV2Point, HistoryV2Result, HistoryV2State, HistoryV2Track, HistoryV2Viewport } from '../../types/historyV2'

const STATE_LABELS: Record<HistoryV2State, string> = {
  ONLINE: '在线', OFFLINE: '离线', UNKNOWN: '未知', GAP: '缺口',
}

export function formatHistoryV2PointValue(point?: Pick<HistoryV2Point, 'state' | 'value' | 'unit'> | null): string {
  if (point?.state) return STATE_LABELS[point.state] || '未知'
  return point?.value == null ? '无数据' : `${point.value} ${point.unit}`.trim()
}

export interface HistoryV2ChartDatum {
  value: [string, number | null]
  state?: HistoryV2State
  data_quality?: string
  aggregation_type?: string
  raw_ref?: string
}

export interface HistoryV2ChartSeriesData {
  id: string
  data: HistoryV2ChartDatum[]
}

export interface HistoryV2AppendChunk {
  series_index: number
  data: HistoryV2ChartDatum[]
}

export function findHistoryV2AppendChunks(
  previous: readonly HistoryV2ChartSeriesData[],
  next: readonly HistoryV2ChartSeriesData[],
): HistoryV2AppendChunk[] | null {
  if (!previous.length || previous.length !== next.length) return null
  const chunks: HistoryV2AppendChunk[] = []
  for (let seriesIndex = 0; seriesIndex < previous.length; seriesIndex += 1) {
    const previousSeries = previous[seriesIndex]!
    const nextSeries = next[seriesIndex]!
    if (previousSeries.id !== nextSeries.id || previousSeries.data.length > nextSeries.data.length) return null
    for (let pointIndex = 0; pointIndex < previousSeries.data.length; pointIndex += 1) {
      if (!sameHistoryV2ChartDatum(previousSeries.data[pointIndex]!, nextSeries.data[pointIndex]!)) return null
    }
    const appended = nextSeries.data.slice(previousSeries.data.length)
    let tail = Date.parse(previousSeries.data.at(-1)?.value[0] || '')
    for (const datum of appended) {
      const timestamp = Date.parse(datum.value[0])
      if (!Number.isFinite(tail) || !Number.isFinite(timestamp) || timestamp <= tail) return null
      tail = timestamp
    }
    if (appended.length) chunks.push({ series_index: seriesIndex, data: appended })
  }
  return chunks.length ? chunks : null
}

export function sampleHistoryV2Viewport(
  points: readonly HistoryV2Point[],
  viewport: HistoryV2Viewport,
  width: number,
  eventTimes: ReadonlySet<number>,
): readonly HistoryV2Point[] {
  const start = Date.parse(viewport.start_time)
  const end = Date.parse(viewport.end_time)
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start || width < 1) return points
  // Four representatives per four CSS pixels, with exceptions for gaps and event anchors.
  const bucketCount = Math.max(1, Math.floor(width / 4))
  const bucketSize = (end - start) / bucketCount
  const visible: HistoryV2Point[] = []
  let before: HistoryV2Point | undefined
  let after: HistoryV2Point | undefined
  // These series are ordered by timestamp. Keep the last point before the
  // window for line continuity without walking the entire preceding history.
  let low = 0
  let high = points.length
  while (low < high) {
    const middle = Math.floor((low + high) / 2)
    const time = Date.parse(points[middle]!.timestamp)
    if (!Number.isFinite(time)) {
      low = 0
      break
    }
    if (time < start) low = middle + 1
    else high = middle
  }
  for (let index = low - 1; index >= 0; index--) {
    if (Number.isFinite(Date.parse(points[index]!.timestamp))) {
      before = points[index]
      break
    }
  }
  let bucket = -1
  let first = -1
  let min = -1
  let max = -1
  const keep = new Set<number>()
  const flush = (last: number): void => {
    if (first < 0) return
    for (const index of [first, min, max, last]) if (index >= 0) keep.add(index)
  }
  for (let pointIndex = low; pointIndex < points.length; pointIndex++) {
    const point = points[pointIndex]!
    const time = Date.parse(point.timestamp)
    if (!Number.isFinite(time)) continue
    if (time < start) { before = point; continue }
    if (time > end) { after = point; break }
    const index = visible.length
    visible.push(point)
    const nextBucket = Math.min(bucketCount - 1, Math.floor((time - start) / bucketSize))
    if (nextBucket !== bucket) {
      flush(index - 1)
      bucket = nextBucket
      first = index
      min = max = -1
    }
    if (point.value === null) {
      keep.add(index)
      if (index > 0) keep.add(index - 1)
      keep.add(index + 1)
    } else {
      if (min < 0 || point.value < visible[min]!.value!) min = index
      if (max < 0 || point.value > visible[max]!.value!) max = index
    }
    if (eventTimes.has(time)) keep.add(index)
  }
  flush(visible.length - 1)
  return [
    ...(before ? [before] : []),
    ...visible.filter((_, index) => visible.length <= bucketCount * 4 || keep.has(index)),
    ...(after ? [after] : []),
  ]
}

function sameHistoryV2ChartDatum(left: HistoryV2ChartDatum, right: HistoryV2ChartDatum): boolean {
  return left.value[0] === right.value[0]
    && left.value[1] === right.value[1]
    && left.state === right.state
    && left.data_quality === right.data_quality
    && left.aggregation_type === right.aggregation_type
    && left.raw_ref === right.raw_ref
}

export const HISTORY_V2_TRACK_MIN_HEIGHT = 160
export const HISTORY_V2_TRACK_DEFAULT_HEIGHT = 210
export const HISTORY_V2_TRACK_MAX_HEIGHT = 520

export interface HistoryV2SeriesSummary {
  metric: string
  unit: string
  count: number
  min: number | null
  max: number | null
  average: number | null
  quality: string
}

const pointsByMetricCache = new WeakMap<HistoryV2Result, Map<string, HistoryV2Point[]>>()

function getPointsByMetric(result: HistoryV2Result): Map<string, HistoryV2Point[]> {
  const cached = pointsByMetricCache.get(result)
  if (cached) return cached
  const grouped = new Map<string, HistoryV2Point[]>()
  for (const point of result.points) {
    const rows = grouped.get(point.metric) || []
    rows.push(point)
    grouped.set(point.metric, rows)
  }
  pointsByMetricCache.set(result, grouped)
  return grouped
}

export function createHistoryV2Track(
  metric: Pick<HistoryV2MetricDefinition, 'key' | 'label' | 'unit' | 'category' | 'kind'> & Partial<HistoryV2MetricDefinition>,
  visible = true,
): HistoryV2Track {
  return {
    id: `metric:${metric.key}`,
    metric: metric.key,
    label: metric.label,
    unit: metric.unit,
    category: metric.category,
    kind: metric.kind,
    source_id: metric.source_id || `${metric.key}.fixture`,
    data_adapter: metric.data_adapter || 'mesh_history',
    visible,
    height_px: HISTORY_V2_TRACK_DEFAULT_HEIGHT,
    collapsed: false,
    expanded: false,
  }
}

export function createHistoryV2EventTrack(domain: HistoryV2Result['domain']): HistoryV2Track {
  return {
    id: `events:${domain}`,
    metric: 'events',
    label: '事件时间线',
    unit: '事件',
    category: '事件',
    kind: 'event',
    source_id: `${domain}.events`,
    data_adapter: 'synthetic_events',
    visible: true,
    height_px: 80,
    collapsed: false,
    expanded: false,
  }
}

export function selectHistoryV2TrackPoints(result: HistoryV2Result, track: HistoryV2Track): HistoryV2Point[] {
  return track.kind === 'event' ? [] : (getPointsByMetric(result).get(track.metric) || [])
}

export function findNearestHistoryV2Point(points: readonly HistoryV2Point[], targetTime: number): HistoryV2Point | null {
  if (!points.length || !Number.isFinite(targetTime)) return null
  let low = 0
  let high = points.length - 1
  while (low < high) {
    const middle = Math.floor((low + high) / 2)
    const value = Date.parse(points[middle]?.timestamp || '')
    if (!Number.isFinite(value) || value < targetTime) low = middle + 1
    else high = middle
  }
  const next = points[low]
  const previous = points[Math.max(0, low - 1)]
  if (!next) return previous || null
  if (!previous) return next
  return Math.abs(Date.parse(next.timestamp) - targetTime) < Math.abs(Date.parse(previous.timestamp) - targetTime)
    ? next
    : previous
}

export function calculateHistoryV2Coverage(
  points: HistoryV2Point[],
  fullStartTime: string,
  fullEndTime: string,
  resolution: HistoryV2Result['query']['resolution'],
): number {
  const start = Date.parse(fullStartTime)
  const end = Date.parse(fullEndTime)
  const step = resolution === 'raw' ? 15_000 : resolution === '1m' ? 60_000 : resolution === '5m' ? 300_000 : 3_600_000
  const expected = Number.isFinite(start) && Number.isFinite(end) && end >= start ? Math.floor((end - start) / step) + 1 : 0
  const validTimestamps = new Set(points.filter((point) => point.value !== null).map((point) => point.timestamp)).size
  return expected ? Math.min(100, (validTimestamps / expected) * 100) : 0
}

export function summarizeHistoryV2Points(points: HistoryV2Point[]): HistoryV2SeriesSummary[] {
  const groups = new Map<string, {
    unit: string
    count: number
    sum: number
    min: number | null
    max: number | null
    hasGap: boolean
    quality: string
  }>()
  for (const point of points) {
    const current = groups.get(point.metric) || {
      unit: point.unit,
      count: 0,
      sum: 0,
      min: null,
      max: null,
      hasGap: false,
      quality: point.data_quality || 'not_ready',
    }
    if (point.value !== null && Number.isFinite(point.value)) {
      current.count += 1
      current.sum += point.value
      current.min = current.min === null ? point.value : Math.min(current.min, point.value)
      current.max = current.max === null ? point.value : Math.max(current.max, point.value)
    }
    current.hasGap ||= point.data_quality === 'gap'
    groups.set(point.metric, current)
  }
  return [...groups.entries()].map(([metric, values]) => ({
    metric,
    unit: values.unit,
    count: values.count,
    min: values.min,
    max: values.max,
    average: values.count ? values.sum / values.count : null,
    quality: values.hasGap ? '含缺口' : values.quality,
  }))
}

export function buildHistoryV2ChartOption(
  theme: NetConsoleChartTokens,
  result: HistoryV2Result,
  title: string,
  selectedTime?: string | null,
  track?: HistoryV2Track | null,
  viewport?: HistoryV2Viewport | null,
  viewportWidth?: number,
): Record<string, unknown> {
  const points = track ? selectHistoryV2TrackPoints(result, track) : result.points
  const pointCount = points.length
  const pointsByMetric = new Map<string, HistoryV2Point[]>()
  const pointsByUnit = new Map<string, HistoryV2Point[]>()
  for (const point of points) {
    const metricRows = pointsByMetric.get(point.metric) || []
    metricRows.push(point)
    pointsByMetric.set(point.metric, metricRows)
    const unitRows = pointsByUnit.get(point.unit) || []
    unitRows.push(point)
    pointsByUnit.set(point.unit, unitRows)
  }
  const units = [...pointsByUnit.keys()]
  const base = createMultiSeriesTimeChartBaseOption(theme, {
    title,
    unit: units.length === 1 ? units[0] : '',
    pointCount,
    fullDomain: { full_start_time: result.full_start_time, full_end_time: result.full_end_time },
    viewport: viewport || { start_time: result.query.start_time, end_time: result.query.end_time },
    showDataZoomSlider: false,
  })
  const axis = units.map((unit, index) => {
    const rows = pointsByUnit.get(unit) || []
    const bounds = calculateHistoryV2AxisBounds(unit, rows, track?.kind)
    return {
      type: 'value',
      name: unit,
      position: index % 2 === 0 ? 'left' : 'right',
      offset: Math.floor(index / 2) * 46,
      ...bounds,
      axisLabel: { color: theme.textSecondary, fontSize: 12 },
      nameTextStyle: { color: theme.textSecondary, fontSize: 12 },
      axisLine: { lineStyle: { color: theme.splitLine } },
      splitLine: { show: index === 0, lineStyle: { color: theme.splitLine, type: 'dashed' } },
    }
  })
  const markLine = buildHistoryV2MarkLineOption(theme, result, selectedTime, track)
  const eventTimes = viewportWidth ? new Set(result.events.map((event) => Date.parse(event.timestamp))) : undefined
  const series = [...pointsByMetric.entries()].map(([metric, rows], index) => {
    const unitIndex = Math.max(0, units.indexOf(rows[0]?.unit || ''))
    const hasExplicitState = rows.some((point) => point.state != null)
    return {
      id: metric,
      name: metric,
      type: 'line',
      yAxisIndex: unitIndex,
      itemStyle: { color: stableTimeChartSeriesColor(metric, theme.series) },
      ...createTimeChartLinePresentation(pointCount),
      connectNulls: false,
      // Archive state rows are evidence at an instant, not proof of a state interval.
      ...(hasExplicitState
        ? { lineStyle: { opacity: 0 }, showSymbol: true, symbolSize: 5 }
        : track?.kind === 'state' ? { step: 'end' } : {}),
      data: (eventTimes && track?.kind !== 'state' && !hasExplicitState
        ? sampleHistoryV2Viewport(rows, viewport || result.query, viewportWidth!, eventTimes)
        : rows).map((point) => ({
        value: [point.timestamp, point.value],
        state: point.state,
        data_quality: point.data_quality,
        aggregation_type: point.aggregation_type,
        raw_ref: point.raw_ref,
      })),
      markLine: (index === 0 ? markLine : undefined) ?? { data: [] },
    }
  })
  return {
    ...base,
    yAxis: track?.kind === 'state'
      ? [{ ...(axis[0] || {}), min: 0, max: 1, interval: 1 }]
      : axis.length ? axis : base.yAxis,
    tooltip: {
      ...(base.tooltip as Record<string, unknown>),
      renderMode: 'html',
      formatter: (raw: unknown) => formatHistoryV2Tooltip(raw),
    },
    series,
  }
}

export function buildHistoryV2MarkLineOption(
  theme: NetConsoleChartTokens,
  result: HistoryV2Result,
  selectedTime?: string | null,
  track?: HistoryV2Track | null,
): Record<string, unknown> | undefined {
  const data = [
    ...(selectedTime ? [{ xAxis: selectedTime, name: '当前时刻', lineStyle: { color: theme.primary, width: 2 } }] : []),
    ...result.events
      .filter((event) => !track || track.kind === 'event' || event.metric_id === track.metric || event.source_id === track.source_id
        || (event.source_id === 'ground.syslog' && Boolean(event.details?.device_id) && event.details?.device_id === result.business_context?.device_id))
      .map((event) => ({
        xAxis: event.timestamp,
        name: event.label,
        lineStyle: { color: event.severity === 'error' ? theme.danger : theme.warning, type: 'dashed' },
      })),
  ]
  return data.length ? { symbol: 'none', label: { show: false }, data } : undefined
}

function calculateHistoryV2AxisBounds(
  unit: string,
  points: HistoryV2Point[],
  kind?: HistoryV2Track['kind'],
): { min?: number; max?: number; interval?: number } {
  if (kind === 'state' || unit === '状态') return { min: 0, max: 1, interval: 1 }
  if (unit === '%') return { min: 0, max: 100 }
  let count = 0
  let minValue: number | null = null
  let maxValue: number | null = null
  for (const point of points) {
    if (point.value == null || !Number.isFinite(point.value)) continue
    count += 1
    minValue = minValue === null ? point.value : Math.min(minValue, point.value)
    maxValue = maxValue === null ? point.value : Math.max(maxValue, point.value)
  }
  if (!count || minValue === null || maxValue === null) return {}
  if (unit === 'ms' || unit === 'Mbps' || unit === 'count') return { min: 0 }
  if (unit === 'dBm') {
    const min = minValue
    const max = maxValue
    const padding = Math.max(1, (max - min) * 0.08)
    return { min: Math.floor(min - padding), max: Math.ceil(max + padding) }
  }
  return {}
}

export function historyV2EventMark(event: HistoryV2Event): { value: string; label: string } {
  return { value: event.timestamp, label: `${event.label} · ${event.time_semantic}` }
}

function formatHistoryV2Tooltip(raw: unknown): string {
  const rows = Array.isArray(raw) ? raw : [raw]
  const body = rows.map((item) => {
    const row = item as { seriesName?: string; data?: HistoryV2ChartDatum }
    const value = row.data?.state
      ? formatHistoryV2PointValue({ state: row.data.state, value: null, unit: '' })
      : row.data?.value?.[1] == null ? '—' : String(row.data.value[1])
    return `<div><b>${escapeHtml(row.seriesName || '指标')}</b>：${escapeHtml(value)} <small>${escapeHtml(row.data?.data_quality || '')}</small></div>`
  }).join('')
  return `<div>${body}</div>`
}

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[character] || character))
}
