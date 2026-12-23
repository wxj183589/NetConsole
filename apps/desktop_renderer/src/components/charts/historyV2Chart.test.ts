import { describe, expect, it } from 'vitest'
import { buildHistoryV2ChartOption, calculateHistoryV2Coverage, createHistoryV2EventTrack, createHistoryV2Track, findHistoryV2AppendChunks, findNearestHistoryV2Point, formatHistoryV2PointValue, sampleHistoryV2Viewport, selectHistoryV2TrackPoints, summarizeHistoryV2Points } from './historyV2Chart'
import { downsampleHistoryV2Points } from '../../adapters/historyV2'
import type { HistoryV2Result } from '../../types/historyV2'
import type { NetConsoleChartTokens } from '../../theme/echarts'

const theme: NetConsoleChartTokens = {
  series: ['#1', '#2', '#3'], text: '#text', textSecondary: '#secondary', background: '#background',
  backgroundMuted: '#muted', border: '#border', splitLine: '#split', active: '#active', primary: '#primary',
  warning: '#warning', danger: '#danger', info: '#info',
}

const result: HistoryV2Result = {
  domain: 'mesh',
  query: { start_time: '2026-12-10T00:00:00.000Z', end_time: '2026-12-10T01:00:00.000Z', resolution: '1m', limit: 100 },
  points: [
    { timestamp: '2026-12-10T00:00:00.000Z', metric: 'rssi', value: -50, unit: 'dBm', source_id: 'fixture', data_quality: 'raw', aggregation_type: 'raw' },
    { timestamp: '2026-12-10T00:00:00.000Z', metric: 'rate', value: 80, unit: 'Mbps', source_id: 'fixture', data_quality: 'downsampled', aggregation_type: 'min_max' },
    { timestamp: '2026-12-10T00:01:00.000Z', metric: 'rssi', value: null, unit: 'dBm', source_id: 'fixture', data_quality: 'gap', aggregation_type: 'raw' },
  ],
  events: [{ event_id: 'e1', timestamp: '2026-12-10T00:30:00.000Z', event_type: 'link_state', label: '切换', severity: 'warning', source_id: 'fixture', time_semantic: 'event_time' }],
  full_start_time: '2026-12-10T00:00:00.000Z', full_end_time: '2026-12-10T01:00:00.000Z', next_cursor: null, truncated: false, cache: 'miss', source_mode: 'synthetic-isolated',
}

describe('history V2 chart foundation', () => {
  it('accepts strict append-only series updates and rejects backfill or replacement', () => {
    const first = { id: 'rssi', data: [{ value: ['2026-12-10T00:00:00Z', -60] as [string, number], data_quality: 'raw' }] }
    const next = { id: 'rssi', data: [first.data[0]!, { value: ['2026-12-10T00:00:01Z', -61] as [string, number], data_quality: 'raw' }] }
    expect(findHistoryV2AppendChunks([first], [next])).toEqual([{ series_index: 0, data: [next.data[1]] }])
    expect(findHistoryV2AppendChunks([first], [{ ...next, data: [{ value: ['2026-12-10T00:00:00Z', -62] as [string, number], data_quality: 'raw' }, next.data[1]!] }])).toBeNull()
    expect(findHistoryV2AppendChunks([first], [{ id: 'other', data: next.data }])).toBeNull()
    expect(findHistoryV2AppendChunks([first], [{ ...next, data: [first.data[0]!, first.data[0]!] }])).toBeNull()
    expect(findHistoryV2AppendChunks([first], [{ ...next, data: [...next.data, first.data[0]!] }])).toBeNull()
  })

  it('appends only series with a strictly newer tail after an overlapping recovery window', () => {
    const firstRssi = { id: 'rssi', data: [
      { value: ['2026-12-10T00:00:00Z', -60] as [string, number] },
      { value: ['2026-12-10T00:00:10Z', -61] as [string, number] },
    ] }
    const firstRate = { id: 'rate', data: [
      { value: ['2026-12-10T00:00:00Z', 80] as [string, number] },
    ] }
    const recoveredRssi = { ...firstRssi, data: [...firstRssi.data, { value: ['2026-12-10T00:00:20Z', -62] as [string, number] }] }
    const recoveredRate = { ...firstRate, data: [...firstRate.data, { value: ['2026-12-10T00:00:10Z', 82] as [string, number] }] }

    expect(findHistoryV2AppendChunks([firstRssi, firstRate], [recoveredRssi, recoveredRate])).toEqual([
      { series_index: 0, data: [recoveredRssi.data[2]] },
      { series_index: 1, data: [recoveredRate.data[1]] },
    ])
    expect(findHistoryV2AppendChunks([firstRssi, firstRate], [
      { ...recoveredRssi, data: [firstRssi.data[0]!, { value: ['2026-12-10T00:00:05Z', -59] as [string, number] }, ...recoveredRssi.data.slice(1)] },
      recoveredRate,
    ])).toBeNull()
  })

  it('resamples at viewport width and retains extrema, gap boundaries and exact event anchors', () => {
    const points = Array.from({ length: 100 }, (_, index) => ({
      ...result.points[0]!,
      timestamp: new Date(Date.UTC(2026, 11, 10, 0, 0, index)).toISOString(),
      value: index === 22 ? 120 : index === 36 ? -100 : index === 51 ? null : index,
    }))
    const eventTimes = new Set([Date.parse(points[64]!.timestamp)])
    const overview = sampleHistoryV2Viewport(points, { start_time: points[0]!.timestamp, end_time: points[99]!.timestamp }, 8, eventTimes)
    expect(overview).toEqual([0, 22, 36, 49, 50, 51, 52, 64, 99].map((index) => points[index]))
    const zoom = sampleHistoryV2Viewport(points, { start_time: points[50]!.timestamp, end_time: points[54]!.timestamp }, 8, eventTimes)
    expect(zoom).toEqual(points.slice(49, 56))
  })

  it('seeks into a long sorted history and excludes gaps before the selected window', () => {
    const points = Array.from({ length: 100_001 }, (_, index) => ({
      ...result.points[0]!,
      timestamp: new Date(Date.UTC(2026, 11, 10) + index).toISOString(),
      value: index === 14_221 ? null : index === 95_001 ? 3_000 : index % 23,
    }))
    const window = {
      start_time: points[80_000]!.timestamp,
      end_time: points.at(-1)!.timestamp,
    }
    const visible = sampleHistoryV2Viewport(points, window, 1_200, new Set())
    expect(visible).toContain(points[95_001])
    expect(visible).not.toContain(points[14_221])
    expect(visible).toContain(points[80_000 - 1])

    const durations: number[] = []
    const heapBefore = process.memoryUsage().heapUsed
    for (let sample = 0; sample < 30; sample += 1) {
      const started = performance.now()
      const sampled = sampleHistoryV2Viewport(points, window, 1_200, new Set())
      durations.push(performance.now() - started)
      expect(sampled.length).toBeGreaterThan(0)
    }
    const heapDeltaMb = (process.memoryUsage().heapUsed - heapBefore) / (1024 * 1024)
    durations.sort((left, right) => left - right)
    const percentile = (value: number): number => durations[Math.ceil(value * durations.length) - 1] || 0
    console.info('HISTORY_V2_VIEWPORT_100K_BENCH', JSON.stringify({
      inputPoints: points.length,
      outputPoints: visible.length,
      samples: durations.length,
      p50Ms: Number(percentile(0.5).toFixed(3)),
      p95Ms: Number(percentile(0.95).toFixed(3)),
      heapDeltaMb: Number(heapDeltaMb.toFixed(3)),
      scope: 'renderer viewport sampler only; excludes API, SQLite, ECharts canvas and GC stabilization',
    }))
  })

  it('keeps null gaps and assigns separate axes per unit', () => {
    const option = buildHistoryV2ChartOption(theme, result, 'MESH') as { yAxis: unknown[]; series: Array<{ yAxisIndex: number; connectNulls: boolean; data: Array<{ value: [string, number | null] }> }> }
    expect(option.yAxis).toHaveLength(2)
    expect(option.series.map((item) => item.yAxisIndex)).toEqual([0, 1])
    expect(option.series[0].connectNulls).toBe(false)
    expect(option.series[0].data[1].value[1]).toBeNull()
  })

  it('leaves time-range zoom ownership to the single global navigator', () => {
    const option = buildHistoryV2ChartOption(theme, result, 'MESH') as { dataZoom: Array<{ type: string }> }
    expect(option.dataZoom).toHaveLength(1)
    expect(option.dataZoom[0].type).toBe('inside')
  })

  it('explicitly clears event and cursor marks when a replacement has neither', () => {
    const active = buildHistoryV2ChartOption(theme, result, 'MESH', result.query.start_time)
    const replacement = buildHistoryV2ChartOption(theme, { ...result, events: [] }, 'MESH')
    expect(active.series).toEqual(expect.arrayContaining([
      expect.objectContaining({ id: 'rssi', markLine: expect.objectContaining({ data: expect.any(Array) }) }),
    ]))
    expect(replacement.series).toEqual(expect.arrayContaining([
      expect.objectContaining({ id: 'rssi', markLine: { data: [] } }),
    ]))
  })

  it('reports min/max/average without treating gaps as zero', () => {
    expect(summarizeHistoryV2Points(result.points)).toEqual([
      { metric: 'rssi', unit: 'dBm', count: 1, min: -50, max: -50, average: -50, quality: '含缺口' },
      { metric: 'rate', unit: 'Mbps', count: 1, min: 80, max: 80, average: 80, quality: 'downsampled' },
    ])
  })

  it('builds independent state/event tracks and keeps coverage bounded', () => {
    const stateTrack = createHistoryV2Track({ key: 'mr_online', label: 'MR 在线', unit: '状态', category: '状态', kind: 'state' })
    const stateResult = { ...result, points: [{ ...result.points[0], metric: 'mr_online', value: 1, unit: '状态' }] }
    const option = buildHistoryV2ChartOption(theme, stateResult, 'MR 在线', null, stateTrack) as { yAxis: Array<{ min?: number; max?: number }>; series: Array<{ step?: string }> }
    expect(option.yAxis[0]).toMatchObject({ min: 0, max: 1 })
    expect(option.series[0].step).toBe('end')
    expect(createHistoryV2EventTrack('ground').kind).toBe('event')
    expect(calculateHistoryV2Coverage(result.points.filter((point) => point.metric === 'rssi'), result.full_start_time, result.full_end_time, '1m')).toBeGreaterThanOrEqual(0)
    expect(calculateHistoryV2Coverage(result.points, result.full_start_time, result.full_end_time, '1m')).toBeLessThanOrEqual(100)
  })

  it('keeps archive state observations discrete and labels unknown separately from gap', () => {
    const track = createHistoryV2Track({ key: 'mr_online', label: 'MR 在线', unit: '状态', category: '状态', kind: 'state' })
    const points: HistoryV2Result['points'] = Array.from({ length: 20 }, (_, i) => ({
      timestamp: new Date(Date.UTC(2026, 11, 10, 0, i)).toISOString(),
      metric: 'mr_online', unit: '状态', source_id: 'ground.archive',
      value: i === 7 || i === 8 ? null : i % 2,
      state: i === 7 ? 'UNKNOWN' : i === 8 ? 'GAP' : i % 2 ? 'ONLINE' : 'OFFLINE',
      data_quality: i === 8 ? 'gap' : 'aggregated', aggregation_type: 'latest',
    }))
    const selected = downsampleHistoryV2Points(points, 6)
    expect(selected.length).toBeLessThanOrEqual(6)
    expect(selected.map((point) => point.state)).toEqual(expect.arrayContaining(['ONLINE', 'OFFLINE', 'UNKNOWN', 'GAP']))
    expect(selected.find((point) => point.state === 'UNKNOWN')?.data_quality).toBe('aggregated')
    expect(formatHistoryV2PointValue(points[0])).toBe('离线')
    expect(formatHistoryV2PointValue(points[7])).toBe('未知')
    expect(formatHistoryV2PointValue(points[8])).toBe('缺口')
    const option = buildHistoryV2ChartOption(theme, { ...result, points: selected }, 'MR 在线', null, track) as {
      series: Array<{ connectNulls: boolean; step?: string; data: Array<{ state: string; value: [string, number | null] }> }>
      tooltip: { formatter: (item: unknown) => string }
    }
    expect(option.series[0]).toMatchObject({ connectNulls: false, showSymbol: true, lineStyle: { opacity: 0 } })
    expect(option.series[0].step).toBeUndefined()
    const unknown = option.series[0].data.find((datum) => datum.state === 'UNKNOWN')
    expect(unknown?.value[1]).toBeNull()
    expect(option.tooltip.formatter({ data: unknown })).toContain('未知')
  })

  it('keeps first/min/max/last representatives and preserves short anomaly peaks', () => {
    const points = Array.from({ length: 100 }, (_, index) => ({
      timestamp: new Date(Date.parse('2026-12-10T00:00:00Z') + index * 60_000).toISOString(),
      metric: 'ping_rtt', value: index === 37 ? 999 : index === 61 ? 1 : 20 + index,
      unit: 'ms' as const, source_id: 'ground.fleet_ping', data_quality: 'raw' as const, aggregation_type: 'raw' as const,
    }))
    const sampled = downsampleHistoryV2Points(points, 12)
    expect(sampled.length).toBeLessThanOrEqual(12)
    expect(sampled.some((point) => point.value === 999)).toBe(true)
    expect(sampled.some((point) => point.value === 1)).toBe(true)
    expect(sampled.some((point) => point.aggregation_type === 'first')).toBe(true)
    expect(sampled.some((point) => point.aggregation_type === 'latest')).toBe(true)
  })

  it('creates resizable and expandable tracks without changing the query identity', () => {
    const track = createHistoryV2Track({ key: 'ping_rtt', label: 'Ping RTT', unit: 'ms', category: 'Ping / Heartbeat', kind: 'continuous' })
    expect(track).toMatchObject({ height_px: 210, collapsed: false, expanded: false, id: 'metric:ping_rtt' })
    expect(createHistoryV2EventTrack('ground')).toMatchObject({ height_px: 80, kind: 'event', data_adapter: 'synthetic_events' })
  })

  it('reuses grouped track points and finds the nearest cursor point without a full scan', () => {
    const track = createHistoryV2Track({ key: 'rssi', label: 'RSSI', unit: 'dBm', category: '射频质量', kind: 'continuous' })
    const points = selectHistoryV2TrackPoints(result, track)
    const first = points[0]!
    expect(points).toHaveLength(2)
    expect(findNearestHistoryV2Point([
      first,
      { ...first, timestamp: '2026-12-10T00:02:00.000Z', value: -40 },
    ], Date.parse('2026-12-10T00:01:40.000Z'))?.value).toBe(-40)
    expect(findNearestHistoryV2Point(points, Number.NaN)).toBeNull()
  })
})
