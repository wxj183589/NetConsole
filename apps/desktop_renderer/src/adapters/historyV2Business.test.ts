import { beforeEach, describe, expect, it, vi } from 'vitest'
import { getGroundQuickPing, getGroundQuickPingSamples, listGroundPingSamples, listGroundSyslogRecords } from '../api/groundUnattended'
import { getMeshAnalysisSession, listMeshLinks, listMeshSwitchEvents } from '../api/meshAnalysis'
import type { HistoryV2Query } from '../types/historyV2'
import { fleetPingHistoryAdapter, meshSessionHistoryAdapter, quickPingHistoryAdapter, syslogHistoryAdapter } from './historyV2Business'

vi.mock('../api/groundUnattended', () => ({ getGroundQuickPing: vi.fn(), getGroundQuickPingSamples: vi.fn(), listGroundPingSamples: vi.fn(), listGroundSyslogRecords: vi.fn() }))
vi.mock('../api/meshAnalysis', () => ({ getMeshAnalysisSession: vi.fn(), listMeshLinks: vi.fn(), listMeshSwitchEvents: vi.fn() }))

const start = '2026-12-10T00:00:00.000Z'
const end = '2026-12-10T00:01:00.000Z'
const query: HistoryV2Query = { site_id: 'site-a', start_time: start, end_time: end, limit: 500, resolution: 'raw' }
const groundQuery = { ...query, session_id: 'run-a', target_ip: '192.0.2.20', metric: ['quick_ping_rtt', 'quick_ping_loss'] }

beforeEach(() => vi.resetAllMocks())

describe('History V2 business sources', () => {
  it('keeps target, train, CT role, failure gap, cursor and recorded loss interval together', async () => {
    vi.mocked(getGroundQuickPing).mockResolvedValue({
      run_id: 'run-a', site_id: 'site-a', state: 'RUNNING',
      targets: [{ target_ip: '192.0.2.20', mr_id: 'mr-ct', train_id: 'train-a', train_no: '101', mr_name: 'MR-A', mr_role: 'CT', address_role: 'PRIMARY' }],
      loss_events: [{ interval_id: 'loss-1', target_ip: '192.0.2.20', started_at: end }],
    } as unknown as Awaited<ReturnType<typeof getGroundQuickPing>>)
    vi.mocked(getGroundQuickPingSamples).mockResolvedValue({
      run_id: 'run-a', has_more: true, next_cursor: 'next', total: 3, scanned_bytes: 32, scan_budget_exhausted: false,
      items: [
        { site_id: 'site-a', target_ip: '192.0.2.20', quick_ping_run_id: 'run-a', received_at: start, sample: { ok: true, rtt_ms: 5, seq: 1 } },
        { site_id: 'site-a', target_ip: '192.0.2.20', quick_ping_run_id: 'run-a', received_at: end, sample: { ok: false, rtt_ms: 0, seq: 2 } },
      ],
    })
    const signal = new AbortController().signal
    const result = await quickPingHistoryAdapter.query(groundQuery, signal)
    expect(result.business_context).toMatchObject({ train_id: 'train-a', device_role: 'CT', device_id: 'mr-ct' })
    expect(result.points.map((entry) => entry.value)).toEqual([5, 0, null, 100])
    expect(result.events).toHaveLength(1)
    expect(result.next_cursor).toBe('next')
    expect(result.page_info).toEqual({ count: 2, total: 3 })
    expect(getGroundQuickPing).toHaveBeenCalledWith('run-a', { signal }, 'site-a')
    expect(getGroundQuickPingSamples).toHaveBeenCalledWith('run-a', expect.objectContaining({ expected_site_id: 'site-a', target_ip: '192.0.2.20', start_time: start, include_total: true }), { signal })
  })

  it('rejects a Quick Ping run from the old site before querying any samples', async () => {
    vi.mocked(getGroundQuickPing).mockResolvedValue({ site_id: 'old-site' } as Awaited<ReturnType<typeof getGroundQuickPing>>)
    await expect(quickPingHistoryAdapter.query(groundQuery)).rejects.toThrow('当前局点')
    expect(getGroundQuickPingSamples).not.toHaveBeenCalled()
  })

  it('uses the Fleet Ping query identity and keeps probe state separate from RTT and device role', async () => {
    vi.mocked(listGroundPingSamples).mockResolvedValue({ items: [
      { sample_id: 'p1', mr_id: 'mr-cw', train_id: 'train-b', train_no: '102', mr_position_code: 'CW', target_ip: '192.0.2.21', ts: start, ok: false, rtt_display_ms: null, loss_percent: 100, connection_state: 'OFFLINE', state_effective_at: '2026-12-10T00:00:05.000Z' },
    ], total: 1, total_exact: true, page: 1, page_size: 200 } as unknown as Awaited<ReturnType<typeof listGroundPingSamples>>)
    const result = await fleetPingHistoryAdapter.query({
      ...query, session_id: 'fleet-run', mr_id: 'mr-cw', target_ip: '192.0.2.21', query_identity: 'source-key', metric: ['ping_rtt', 'ping_loss'],
    })
    expect(listGroundPingSamples).toHaveBeenCalledWith(expect.objectContaining({ expected_site_id: 'site-a', mr_id: 'mr-cw', query_identity: 'source-key' }), expect.anything())
    expect(result.points.map((entry) => entry.value)).toEqual([null, 100])
    expect(result.events[0]).toMatchObject({
      event_type: 'OFFLINE',
      timestamp: '2026-12-10T00:00:05.000Z',
      time_semantic: 'event_time',
      raw_ref: 'p1',
    })
    expect(result.business_context?.device_role).toBe('CW')
  })

  it('queries the selected MESH session, AP and radio and keeps record identity and a monitor gap', async () => {
    const localStart = new Date(2026, 11, 10, 8).toISOString()
    const localEnd = new Date(2026, 11, 10, 8, 1).toISOString()
    vi.mocked(getMeshAnalysisSession).mockResolvedValue({
      session: { site_id: 'site-a', session_id: 'mesh-a', mr_name: 'MR-B', mr_role: 'CW', train_name: '102', parsed_status: 'ready' },
    } as Awaited<ReturnType<typeof getMeshAnalysisSession>>)
    vi.mocked(listMeshLinks).mockResolvedValue({ items: [
      { record_id: 42, rssi: -91, timestamp: '2026-12-10 08:01:00.000', monitor_gap_before: true, link_status: 'UP', peer_mac: '00:01:02:03:04:05', source_file_id: 3 },
    ], page: 1, total: 250, page_size: 200 } as Awaited<ReturnType<typeof listMeshLinks>>)
    vi.mocked(listMeshSwitchEvents).mockResolvedValue({ items: [], total: 0, page: 1, page_size: 200 })
    const signal = new AbortController().signal
    const next = await meshSessionHistoryAdapter.query({ ...query, start_time: localStart, end_time: localEnd, session_id: 'mesh-a', peer_ap_mac: '00:01:02:03:04:05', radio: 2, metric: ['rssi'] }, signal)
    expect(next.points.map((entry) => entry.value)).toEqual([null, -91])
    expect(next.events[0]?.details?.link_id).toBe(42)
    expect(next.business_context).toMatchObject({ device_role: 'CW', train_no: '102' })
    expect(next.next_cursor).toBe('2')
    expect(next.page_info).toEqual({ count: 1, total: 250 })
    expect(next.mesh_links?.[0]).toMatchObject({ record_id: 42, timestamp: localEnd })
    expect(getMeshAnalysisSession).toHaveBeenCalledWith('mesh-a', signal, 'site-a')
    const window = { site_id: 'site-a', radio: 2, time_from: '2026-12-10 08:00:00.000', time_to: '2026-12-10 08:01:00.000' }
    expect(listMeshLinks).toHaveBeenCalledWith('mesh-a', expect.objectContaining({ ...window, exact_ap: true }), signal)
    expect(listMeshSwitchEvents).toHaveBeenCalledWith('mesh-a', expect.objectContaining(window), signal)
  })

  it('returns the selected MESH local negotiated rate as a numeric history point', async () => {
    const localStart = new Date(2026, 11, 10, 8).toISOString()
    const localEnd = new Date(2026, 11, 10, 8, 1).toISOString()
    vi.mocked(getMeshAnalysisSession).mockResolvedValue({
      session: { site_id: 'site-a', session_id: 'mesh-a', mr_name: 'MR-B', mr_role: 'CW', train_name: '102', parsed_status: 'ready' },
    } as Awaited<ReturnType<typeof getMeshAnalysisSession>>)
    vi.mocked(listMeshLinks).mockResolvedValue({ items: [
      { record_id: 43, timestamp: '2026-12-10 08:00:30.000', local_rate_raw: '120', source_file_id: 3 },
      { record_id: 44, timestamp: '2026-12-10 08:00:45.000', local_rate_raw: 'unknown', source_file_id: 3 },
    ], page: 1, total: 2, page_size: 200 } as Awaited<ReturnType<typeof listMeshLinks>>)
    vi.mocked(listMeshSwitchEvents).mockResolvedValue({ items: [], total: 0, page: 1, page_size: 200 })

    const result = await meshSessionHistoryAdapter.query({
      ...query, start_time: localStart, end_time: localEnd, session_id: 'mesh-a',
      peer_ap_mac: '00:01:02:03:04:05', metric: ['rate'],
    })

    expect(result.points.map(({ metric, value, unit }) => [metric, value, unit])).toEqual([
      ['rate', 120, 'Mbps'], ['rate', null, 'Mbps'],
    ])
    expect(result.points[0]?.raw_ref).toContain('["mesh-a",3,43,')
  })

  it('distinguishes missing Syslog Raw from cancellation and passes the expected site to the service', async () => {
    const controller = new AbortController()
    const page = { items: [], page: 1, page_size: 200, total: 0, diagnostics: { no_data_reason: 'RAW_FILE_MISSING' } } as unknown as Awaited<ReturnType<typeof listGroundSyslogRecords>>
    vi.mocked(listGroundSyslogRecords).mockResolvedValueOnce(page).mockImplementationOnce(async () => {
      controller.abort()
      return page
    })
    const result = await syslogHistoryAdapter.query({ ...query, mr_id: 'mr-ct' })
    expect(result.source_status).toBe('原始日志文件缺失')
    expect(listGroundSyslogRecords).toHaveBeenCalledWith(expect.objectContaining({ expected_site_id: 'site-a', mr_id: 'mr-ct' }), expect.anything())
    await expect(syslogHistoryAdapter.query(query, controller.signal)).rejects.toMatchObject({ name: 'AbortError' })
  })

  it('exposes Syslog page totals and the next cursor to the shared History paginator', async () => {
    vi.mocked(listGroundSyslogRecords).mockResolvedValue({
      items: [{ receive_time: end, severity: 'info', raw_text: 'page-one', event_type: 'message', raw_file_id: 'raw-1', raw_line_number: 8 }],
      page: 1, page_size: 200, total: 400, total_exact: true,
    } as unknown as Awaited<ReturnType<typeof listGroundSyslogRecords>>)

    const result = await syslogHistoryAdapter.query(query)

    expect(result.page_info).toEqual({ count: 1, total: 400 })
    expect(result.next_cursor).toBe('2')
    expect(result.events[0]?.raw_ref).toContain('raw-1')
  })

  it('reports unread Syslog records when the final supported page is reached', async () => {
    vi.mocked(listGroundSyslogRecords).mockResolvedValue({
      items: Array.from({ length: 200 }, (_, index) => ({
        receive_time: end, severity: 'info', raw_text: `page-200-${index}`, event_type: 'message',
      })),
      page: 200, page_size: 200, total: 40_001, total_exact: true,
    } as unknown as Awaited<ReturnType<typeof listGroundSyslogRecords>>)

    const result = await syslogHistoryAdapter.query({ ...query, cursor: '200' })

    expect(result.truncated).toBe(true)
    expect(result.next_cursor).toBeNull()
    expect(result.source_status).toContain('已达到 Syslog 分页读取上限')
  })
})
