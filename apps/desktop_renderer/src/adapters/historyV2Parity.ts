import type { HistoryV2Point, HistoryV2Result } from '../types/historyV2'

export interface HistoryV2ParitySnapshot {
  source_ids: string[]
  start_time: string
  end_time: string
  points: Array<Pick<HistoryV2Point, 'timestamp' | 'metric' | 'value' | 'state' | 'unit' | 'source_id'>>
  extrema: Record<string, { min: number | null; max: number | null }>
  event_count: number
  gap_count: number
  archive_status: string
}

export interface HistoryV2ParityResult {
  status: 'PASS' | 'FAIL'
  differences: string[]
}

export function snapshotHistoryV2(result: HistoryV2Result, archiveStatus = 'fixture-ready'): HistoryV2ParitySnapshot {
  const extrema: HistoryV2ParitySnapshot['extrema'] = {}
  for (const metric of new Set(result.points.map((point) => point.metric))) {
    const values = result.points.filter((point) => point.metric === metric).flatMap((point) => point.value == null ? [] : [point.value])
    extrema[metric] = { min: values.length ? Math.min(...values) : null, max: values.length ? Math.max(...values) : null }
  }
  return {
    source_ids: [...new Set(result.points.map((point) => point.source_id))].sort(),
    start_time: result.query.start_time,
    end_time: result.query.end_time,
    points: result.points.map(({ timestamp, metric, value, state, unit, source_id }) => ({ timestamp, metric, value, state, unit, source_id })),
    extrema,
    event_count: result.events.length,
    gap_count: result.points.filter((point) => point.state
      ? point.state === 'GAP'
      : point.value === null || point.data_quality === 'gap').length,
    archive_status: archiveStatus,
  }
}

export function compareHistoryV2Parity(
  legacy: HistoryV2ParitySnapshot,
  v2: HistoryV2ParitySnapshot,
  valueTolerance = 0,
): HistoryV2ParityResult {
  const differences: string[] = []
  if (JSON.stringify(legacy.source_ids) !== JSON.stringify(v2.source_ids)) differences.push('source_ids')
  if (legacy.start_time !== v2.start_time || legacy.end_time !== v2.end_time) differences.push('time_range')
  if (legacy.points.length !== v2.points.length) differences.push('point_count')
  const count = Math.min(legacy.points.length, v2.points.length)
  for (let index = 0; index < count; index += 1) {
    const left = legacy.points[index]
    const right = v2.points[index]
    if (left.timestamp !== right.timestamp || left.metric !== right.metric || left.unit !== right.unit || left.source_id !== right.source_id) {
      differences.push(`point_identity:${index}`)
      break
    }
    if (left.value == null ? right.value != null : right.value == null || Math.abs(left.value - right.value) > valueTolerance) {
      differences.push(`point_value:${index}`)
      break
    }
    if (left.state !== right.state) {
      differences.push(`point_state:${index}`)
      break
    }
  }
  if (JSON.stringify(legacy.extrema) !== JSON.stringify(v2.extrema)) differences.push('extrema')
  if (legacy.event_count !== v2.event_count) differences.push('event_count')
  if (legacy.gap_count !== v2.gap_count) differences.push('gap_count')
  if (legacy.archive_status !== v2.archive_status) differences.push('archive_status')
  return { status: differences.length ? 'FAIL' : 'PASS', differences }
}
