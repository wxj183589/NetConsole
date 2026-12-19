import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defaultHistoryV2Query, mergeHistoryV2LiveEvents, mergeHistoryV2LivePoints, MrArchiveDataAdapter, OnlineMrDataAdapter } from './historyV2'
import { getCurrentOnlineMrSession, getOnlineMrSession, queryOnlineMrTimeline, queryOnlineMrTimelineMetrics } from '../api/onlineMr'
import type { OnlineMrSessionDetail } from '../types/onlineMr'

vi.mock('../api/onlineMr', () => ({
  getCurrentOnlineMrSession: vi.fn(),
  getOnlineMrSession: vi.fn(),
  queryOnlineMrTimeline: vi.fn(),
  queryOnlineMrTimelineMetrics: vi.fn(),
}))

const currentSession = vi.mocked(getCurrentOnlineMrSession)
const getSession = vi.mocked(getOnlineMrSession)
const queryTimeline = vi.mocked(queryOnlineMrTimeline)
const queryMetrics = vi.mocked(queryOnlineMrTimelineMetrics)

function makeSession(): OnlineMrSessionDetail {
  return {
    session_id: 'session-42', site_id: 'hzl10', mr_name: 'MR-CT-01', device_id: 'device-1',
    device_name: '列车 0101 CT', status: 'completed', phase: 'completed', created_at: '2026-12-10T00:00:00Z',
    started_at: '2026-12-10T00:00:00Z', stopped_at: '2026-12-10T01:00:00Z', duration_seconds: 3600,
    duration_minutes: 60, controller_task_id: null, executor_kind: 'local', agent_id: null, has_raw_data: true,
    has_parsed_data: true, has_package: false, package_name: null, package_reference: null, force_stopped: false,
    finalization_complete: true, stop_reason: null, task_status: 'completed', mapping_state: 'mapped', error_code: null,
    error_message: null, session_path_reference: 'sites/hzl10/online_mr/session-42', connection_summary: {},
    collection_config: {}, enabled_collectors: [], traffic_summary: {}, file_summary: {},
    database_summary: {} as OnlineMrSessionDetail['database_summary'], notes_count: 0,
    latest_metric_time: '2026-12-10T01:00:00Z', data_integrity: 'complete',
    historical_engineering_context: {
      available: true, affiliation_status: 'historical', line_id: 'line-1',
      station_id: 'station-2', station_name: '西湖站', section_ids: ['section-3'], role: 'CT',
      line_name: '1 号线', node_uid: 'train-0101', node_type: 'train', node_code: '0101', node_name: '0101',
      project_names: [], service_stations: [], source: 'session-snapshot',
    },
  }
}

describe('History V2 Online MR adapters', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    queryTimeline.mockResolvedValue([
      { event_id: 'event-1', session_id: 'session-42', local_time: '2026-12-10T00:30:00Z', device_time: null, source: 'switch', event_type: 'link_switch', severity: 'warning', title: '主链路切换', payload: { radio: 1 } },
      { event_id: 'event-outside', session_id: 'session-42', local_time: '2026-12-10T02:00:00Z', device_time: null, source: 'switch', event_type: 'link_switch', severity: 'warning', title: '窗口外事件', payload: {} },
    ])
    queryMetrics.mockResolvedValue([{
      metric_type: 'rssi', series_key: 'radio=1', unit: 'dBm',
      points: [{ timestamp: '2026-12-10 00:15:00', normalized_timestamp: '2026-12-10T00:15:00Z', value: -61, text_value: null, dimensions: {} }],
      summary: { count: 1, minimum: -61, maximum: -61, average: -61 },
    }])
  })

  it('uses the active session APIs and retains historical rail context', async () => {
    currentSession.mockResolvedValue(makeSession())
    const query = { ...defaultHistoryV2Query('online-mr'), site_id: 'hzl10', metric: ['rssi'], start_time: '2026-12-10T00:00:00Z', end_time: '2026-12-10T01:00:00Z', limit: 100 }

    const result = await new OnlineMrDataAdapter().query(query)

    expect(currentSession).toHaveBeenCalledOnce()
    expect(queryMetrics).toHaveBeenCalledWith('session-42', ['rssi'], expect.objectContaining({ downsample: 'MIN_MAX' }))
    expect(result.source_mode).toBe('archive-read-only')
    expect(result.query.session_id).toBe('session-42')
    expect(result.full_end_time).toBe(query.end_time)
    expect(result.points).toMatchObject([{ metric: 'rssi', value: -61, source_id: 'online-mr.session.session-42' }])
    expect(result.events.map((event) => event.event_id)).toEqual(['event-1'])
    expect(result.business_context).toMatchObject({
      site_id: 'hzl10', device_name: '列车 0101 CT', device_role: 'CT', line_name: '1 号线',
      station_name: '西湖站', context_source: 'historical',
    })
  })

  it('forwards cancellation into the active-session lookup and metric reads', async () => {
    currentSession.mockResolvedValue(makeSession())
    const controller = new AbortController()

    await new OnlineMrDataAdapter().query({ ...defaultHistoryV2Query('online-mr'), site_id: 'hzl10', metric: ['rssi'] }, controller.signal)

    expect(currentSession).toHaveBeenCalledWith(controller.signal)
    expect(queryMetrics.mock.calls[0]?.[2]?.signal).toBe(controller.signal)
  })

  it('requires a selected session for archive queries and does not fall back to synthetic points', async () => {
    const query = { ...defaultHistoryV2Query('mr-archive'), metric: ['rssi'] }

    await expect(new MrArchiveDataAdapter().query(query)).rejects.toThrow('请选择一个车载 MR 归档会话')
    expect(queryMetrics).not.toHaveBeenCalled()
  })

  it('returns an explicit empty result when no active MR session exists', async () => {
    currentSession.mockResolvedValue(null)

    const result = await new OnlineMrDataAdapter().query(defaultHistoryV2Query('online-mr'))

    expect(result.points).toEqual([])
    expect(result.events).toEqual([])
    expect(result.source_mode).toBe('archive-read-only')
    expect(queryMetrics).not.toHaveBeenCalled()
  })

  it('deduplicates repeated live samples while preserving same-time extrema', async () => {
    currentSession.mockResolvedValue(makeSession())
    const result = await new OnlineMrDataAdapter().query({ ...defaultHistoryV2Query('online-mr'), site_id: 'hzl10', metric: ['rssi'] })
    const first = result.points[0]!
    const corrected = { ...first, value: -58 }
    const later = { ...first, timestamp: '2026-12-10T00:16:00.000Z', raw_ref: 'later-sample' }

    expect(mergeHistoryV2LivePoints([first], [first, corrected, later])).toEqual([first, corrected, later])

    const event = result.events[0]!
    const revisedEvent = { ...event, label: '主链路切换（修订）' }
    expect(mergeHistoryV2LiveEvents([event], [revisedEvent])).toEqual([revisedEvent])
  })

  it('does not return a current MR session from another site', async () => {
    currentSession.mockResolvedValue(makeSession())

    const result = await new OnlineMrDataAdapter().query({
      ...defaultHistoryV2Query('online-mr'), site_id: 'site-other', metric: ['rssi'],
    })

    expect(result.points).toEqual([])
    expect(result.business_context).toBeUndefined()
    expect(queryMetrics).not.toHaveBeenCalled()
  })

  it('uses the selected archive session rather than the current session', async () => {
    getSession.mockResolvedValue(makeSession())
    const query = { ...defaultHistoryV2Query('mr-archive'), site_id: 'hzl10', session_id: 'session-42', metric: ['rssi'] }

    const result = await new MrArchiveDataAdapter().query(query)

    expect(getSession).toHaveBeenCalledWith('session-42', undefined)
    expect(currentSession).not.toHaveBeenCalled()
    expect(result.business_context?.session_id).toBe('session-42')
  })

  it('rejects an archive session that belongs to another site', async () => {
    getSession.mockResolvedValue(makeSession())

    await expect(new MrArchiveDataAdapter().query({
      ...defaultHistoryV2Query('mr-archive'), site_id: 'site-other', session_id: 'session-42', metric: ['rssi'],
    })).rejects.toThrow('所选 MR 会话不属于当前局点')
    expect(queryMetrics).not.toHaveBeenCalled()
  })
})

it.each(['online-mr', 'mr-archive'] as const)('keeps unverified switch clocks outside the %s timeline', async (domain) => {
  getSession.mockResolvedValue(makeSession())
  queryMetrics.mockResolvedValue([])
  const event = (event_id: string, source: string, local_time: string | null, device_time: string | null = null) => ({
    event_id, session_id: 'session-42', local_time, device_time, source, event_type: 'link_switch',
    severity: 'warning', title: event_id, payload: {},
  })
  queryTimeline.mockResolvedValue([
    event('wall-clock', 'switch_history', '2026-12-10 00:10:00', '2026-12-10 08:10:00'),
    event('unknown-offset', 'switch_realtime', '2026-12-10T00:20:00-00:00'),
    event('invalid-date', 'switch_realtime', '2026-02-30T08:25:00+08:00'),
    event('different-clocks', 'switch_history', '2026-12-10T00:25:00Z', '2026-12-10T00:27:00Z'),
    event('offset', 'switch_history', '2026-12-10 08:30:00+08:00', '2026-12-10T00:30:00Z'),
    event('device-utc', 'switch_realtime', '2026-12-10 08:40:00', '2026-12-10T00:40:00Z'),
    event('outside-window', 'switch_history', '2026-12-10T02:00:00Z'),
  ])
  const adapter = domain === 'online-mr' ? new OnlineMrDataAdapter() : new MrArchiveDataAdapter()
  const result = await adapter.query({
    ...defaultHistoryV2Query(domain), session_id: 'session-42', site_id: 'hzl10', metric: [],
    start_time: '2026-12-10T00:00:00Z', end_time: '2026-12-10T01:00:00Z',
  })
  expect(result.events.map((item) => [item.event_id, item.timestamp, item.time_semantic])).toEqual([
    ['offset', '2026-12-10T00:30:00.000Z', 'event_time'],
    ['device-utc', '2026-12-10T00:40:00.000Z', 'event_time'],
  ])
  expect(result.unplaced_switch_events?.map((item) => [item.event_id, item.reason])).toEqual([
    ['wall-clock', 'offset_unverified'], ['unknown-offset', 'offset_unverified'],
    ['invalid-date', 'offset_unverified'], ['different-clocks', 'clock_disagreement'],
  ])
  expect(result.unplaced_switch_events?.[0]).toMatchObject({
    local_time: '2026-12-10 00:10:00', device_time: '2026-12-10 08:10:00',
    raw_ref: 'sites/hzl10/online_mr/session-42#event=wall-clock',
  })
})
