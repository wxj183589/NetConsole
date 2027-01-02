import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ArchiveGroundDataAdapter, ArchiveMeshDataAdapter, defaultHistoryV2Query } from './historyV2'
import { apiRequest } from '../api/client'

vi.mock('../api/client', () => ({ apiRequest: vi.fn() }))

const mockedApiRequest = vi.mocked(apiRequest)

describe('archive ground history adapter', () => {
  beforeEach(() => mockedApiRequest.mockReset())

  it('uses one archive request for a short interval and preserves archive source mode', async () => {
    mockedApiRequest.mockResolvedValue({
      domain: 'ground',
      query: { ...defaultHistoryV2Query('ground'), metric: ['ping_rtt'] },
      points: [],
      events: [],
      full_start_time: '2026-11-20T09:08:10.806Z',
      full_end_time: '2026-11-27T17:10:23.817Z',
      next_cursor: null,
      truncated: false,
      cache: 'miss',
      source_mode: 'archive-read-only',
    })

    const result = await new ArchiveGroundDataAdapter().query({
      ...defaultHistoryV2Query('ground'),
      metric: ['heartbeat_rtt', 'ping_rtt', 'quick_ping_rtt'],
      start_time: '2026-12-10T00:00:00.000Z',
      end_time: '2026-12-10T01:00:00.000Z',
    })

    expect(result.source_mode).toBe('archive-read-only')
    expect(mockedApiRequest).toHaveBeenCalledTimes(1)
    const path = mockedApiRequest.mock.calls[0]![0]
    expect(path).toBe('/api/rail-transit/ground-unattended/history-v2/archive?mr_id=MR-01&start_time=2026-12-10T00%3A00%3A00.000Z&end_time=2026-12-10T01%3A00%3A00.000Z&resolution=1m&limit=4000&metric=ping_rtt&metric=quick_ping_rtt')
  })

  it('segments a 24-hour query with inclusive deduplicated boundaries and ordered output', async () => {
    const query = {
      ...defaultHistoryV2Query('ground'),
      metric: ['ping_rtt'],
      start_time: '2026-12-01T00:00:00.000Z',
      end_time: '2026-12-02T00:00:00.000Z',
      limit: 1_000,
    }
    mockedApiRequest.mockImplementation(async (path) => {
      const params = new URL(path, 'http://localhost').searchParams
      const startTime = params.get('start_time')!
      const endTime = params.get('end_time')!
      const makePoint = (timestamp: string) => ({
        timestamp,
        metric: 'ping_rtt',
        value: Date.parse(timestamp),
        unit: 'ms',
        source_id: 'ground.fleet_ping',
        data_quality: 'aggregated' as const,
        aggregation_type: 'first' as const,
        raw_ref: 'archive://bucket/' + timestamp,
      })
      return {
        domain: 'ground' as const,
        query: { ...query, start_time: startTime, end_time: endTime },
        points: [makePoint(startTime), makePoint(endTime)],
        events: [{
          event_id: 'event-' + endTime,
          timestamp: endTime,
          event_type: 'sample',
          label: 'sample',
          severity: 'info' as const,
          source_id: 'ground.archive.events',
          time_semantic: 'event_time' as const,
        }],
        full_start_time: query.start_time,
        full_end_time: query.end_time,
        next_cursor: null,
        truncated: false,
        cache: 'miss' as const,
        source_mode: 'archive-read-only' as const,
      }
    })

    const result = await new ArchiveGroundDataAdapter().query(query)

    expect(mockedApiRequest).toHaveBeenCalledTimes(4)
    expect(result.points).toHaveLength(5)
    expect(result.events).toHaveLength(4)
    expect(result.points.map((point) => point.timestamp)).toEqual(
      [...result.points].map((point) => point.timestamp).sort(),
    )
    expect(result.query).toEqual(query)
    expect(result.next_cursor).toBeNull()
    expect(result.truncated).toBe(false)
  })

  it('preserves truncation but never exposes an unsupported archive cursor', async () => {
    const query = {
      ...defaultHistoryV2Query('ground'),
      metric: ['ping_rtt'],
      start_time: '2026-12-01T00:00:00.000Z',
      end_time: '2026-12-01T01:00:00.000Z',
    }
    mockedApiRequest.mockResolvedValue({
      domain: 'ground', query, points: [], events: [],
      full_start_time: query.start_time, full_end_time: query.end_time,
      next_cursor: 'not-supported-by-ground-archive', truncated: true,
      cache: 'miss', source_mode: 'archive-read-only',
    })

    const result = await new ArchiveGroundDataAdapter().query(query)

    expect(result.truncated).toBe(true)
    expect(result.next_cursor).toBeNull()
  })

  it.each([
    { label: '7 days', startTime: '2026-12-01T00:00:00.000Z', endTime: '2026-12-08T00:00:00.000Z', expectedCalls: 7 },
    { label: '30 days', startTime: '2026-12-01T00:00:00.000Z', endTime: '2026-12-31T00:00:00.000Z', expectedCalls: 30 },
  ])('bounds $label queries to daily requests', async ({ startTime, endTime, expectedCalls }) => {
    const query = { ...defaultHistoryV2Query('ground'), start_time: startTime, end_time: endTime }
    mockedApiRequest.mockImplementation(async (path) => {
      const params = new URL(path, 'http://localhost').searchParams
      return {
        domain: 'ground', query: { ...query, start_time: params.get('start_time')!, end_time: params.get('end_time')! },
        points: [], events: [], full_start_time: startTime, full_end_time: endTime,
        next_cursor: null, truncated: false, cache: 'miss', source_mode: 'archive-read-only',
      }
    })

    await new ArchiveGroundDataAdapter().query(query)

    expect(mockedApiRequest).toHaveBeenCalledTimes(expectedCalls)
    const ranges = mockedApiRequest.mock.calls.map(([path]) => {
      const params = new URL(path, 'http://localhost').searchParams
      return [params.get('start_time')!, params.get('end_time')!]
    })
    expect(ranges[0]?.[0]).toBe(startTime)
    expect(ranges.at(-1)?.[1]).toBe(endTime)
    for (let index = 1; index < ranges.length; index += 1) {
      expect(ranges[index]?.[0]).toBe(ranges[index - 1]?.[1])
    }
  })

  it('stops before requesting the next segment after cancellation', async () => {
    const controller = new AbortController()
    const query = {
      ...defaultHistoryV2Query('ground'),
      start_time: '2026-12-01T00:00:00.000Z',
      end_time: '2026-12-02T00:00:00.000Z',
    }
    mockedApiRequest.mockImplementation(async () => {
      controller.abort()
      return {
        domain: 'ground', query, points: [], events: [],
        full_start_time: query.start_time, full_end_time: query.end_time,
        next_cursor: null, truncated: false, cache: 'miss', source_mode: 'archive-read-only',
      }
    })

    await expect(new ArchiveGroundDataAdapter().query(query, controller.signal))
      .rejects.toMatchObject({ name: 'AbortError' })
    expect(mockedApiRequest).toHaveBeenCalledTimes(1)
  })
})

describe('archive mesh history adapter', () => {
  beforeEach(() => mockedApiRequest.mockReset())

  it('keeps the active site in source identity and raw evidence semantics', async () => {
    mockedApiRequest.mockResolvedValue({
      items: [{ id: 1, ac_time: '2026-11-20 17:14:43', status: 'Forwarding', rssi: -62, raw_reference: 'sites/site-b/raw/mesh.log' }],
      total: 1,
      next_cursor: null,
    })

    const result = await new ArchiveMeshDataAdapter().query({
      ...defaultHistoryV2Query('mesh'),
      site_id: 'site-b',
      limit: 1,
    })

    expect(result.points[0]?.source_id).toBe('site-b.ac_mesh_link_archive')
    expect(result.points[0]?.raw_ref).toContain('sites/site-b/raw/mesh.log')
    expect(mockedApiRequest).toHaveBeenCalledTimes(1)
  })

  it('follows the archive cursor until the requested range is complete', async () => {
    const firstPage = Array.from({ length: 200 }, (_, index) => ({
      id: index + 1, ac_time: '2026-11-20 17:14:43', status: 'Forwarding', rssi: -62, raw_reference: 'mesh.log',
    }))
    const secondPage = Array.from({ length: 50 }, (_, index) => ({
      id: index + 201, ac_time: '2026-11-20 17:14:44', status: 'Blocking', rssi: -70, raw_reference: 'mesh.log',
    }))
    mockedApiRequest
      .mockResolvedValueOnce({ items: firstPage, total: 250, next_cursor: '200' })
      .mockResolvedValueOnce({ items: secondPage, total: 250, next_cursor: null })

    const result = await new ArchiveMeshDataAdapter().query({
      ...defaultHistoryV2Query('mesh'), site_id: 'site-b', limit: 250,
    })

    expect(mockedApiRequest).toHaveBeenCalledTimes(2)
    expect(String(mockedApiRequest.mock.calls[1]?.[0])).toContain('cursor=200')
    expect(result.points).toHaveLength(250)
    expect(result.events).toHaveLength(50)
    expect(result.next_cursor).toBeNull()
    expect(result.truncated).toBe(false)
  })

  it('stops between archive pages when cancelled', async () => {
    const controller = new AbortController()
    mockedApiRequest.mockImplementation(async () => {
      controller.abort()
      return { items: [{ id: 1, ac_time: '2026-11-20 17:14:43', status: 'Forwarding', rssi: -62, raw_reference: 'mesh.log' }], total: 2, next_cursor: '1' }
    })

    await expect(new ArchiveMeshDataAdapter().query({
      ...defaultHistoryV2Query('mesh'), site_id: 'site-b', limit: 2,
    }, controller.signal)).rejects.toMatchObject({ name: 'AbortError' })
    expect(mockedApiRequest).toHaveBeenCalledTimes(1)
  })
})
