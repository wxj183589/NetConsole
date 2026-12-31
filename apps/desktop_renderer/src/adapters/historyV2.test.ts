import { describe, expect, it, vi } from 'vitest'
import {
  mergeHistoryV2LiveEvents,
  mergeHistoryV2LivePoints,
  GroundDataAdapter,
  HISTORY_V2_METRICS,
  LatestHistoryV2Request,
  MeshDataAdapter,
  clearHistoryV2Cache,
  createHistoryV2Adapter,
  defaultHistoryV2Query,
  historyV2ResolutionForViewport,
  resolveHistoryV2MetricId,
} from './historyV2'

describe('history V2 read-only adapters', () => {
  it('keeps the old MESH business source exclusive to the ordinary build', () => {
    const ordinaryAdapter = createHistoryV2Adapter('mesh', 'business')
    expect(ordinaryAdapter.domain).toBe('mesh')

    vi.stubEnv('MODE', 'v2-product')
    try {
      expect(() => createHistoryV2Adapter('mesh', 'business')).toThrow('原生 MESH 历史回放')
      expect(createHistoryV2Adapter('ground', 'imported-v1').domain).toBe('ground')
    } finally {
      vi.unstubAllEnvs()
    }
  })

  it('merges repeated, late and backfilled live samples without losing metric identities', () => {
    const point = (timestamp: string, metric: string, value: number) => ({
      timestamp, metric, value, unit: 'ms', source_id: 'online-mr.session.a',
      data_quality: 'raw' as const, aggregation_type: 'raw' as const,
    })
    const merged = mergeHistoryV2LivePoints(
      [point('2026-12-10T00:00:10.000Z', 'ping_rtt', 10), point('2026-12-10T00:00:10.000Z', 'rssi', -60)],
      [point('2026-12-10T00:00:10.000Z', 'ping_rtt', 10), point('2026-12-10T00:00:05.000Z', 'ping_rtt', 7)],
    )
    expect(merged.map(({ timestamp, metric, value }) => [timestamp, metric, value])).toEqual([
      ['2026-12-10T00:00:05.000Z', 'ping_rtt', 7],
      ['2026-12-10T00:00:10.000Z', 'ping_rtt', 10],
      ['2026-12-10T00:00:10.000Z', 'rssi', -60],
    ])
  })

  it('aborts superseded queries and rejects stale results after cancellation', () => {
    const requests = new LatestHistoryV2Request()
    const first = requests.begin()
    const second = requests.begin()

    expect(first.signal.aborted).toBe(true)
    expect(first.isCurrent()).toBe(false)
    expect(second.isCurrent()).toBe(true)

    requests.cancel()

    expect(second.signal.aborted).toBe(true)
    expect(second.isCurrent()).toBe(false)
  })

  it('keeps a newer page result when an older successful request settles last', async () => {
    const requests = new LatestHistoryV2Request()
    const state: { value: string; loading: boolean; error: string } = { value: 'page-0', loading: false, error: '' }
    let finishOld!: (value: string) => void
    const oldResponse = new Promise<string>((resolve) => { finishOld = resolve })
    const oldRequest = requests.begin()
    state.loading = true
    const oldTask = oldResponse.then((value) => {
      if (oldRequest.isCurrent()) {
        state.value = value
        state.error = ''
      }
    }).finally(() => {
      if (oldRequest.isCurrent()) state.loading = false
    })

    const currentRequest = requests.begin()
    state.loading = true
    if (currentRequest.isCurrent()) {
      state.value = 'page-2'
      state.error = ''
      state.loading = false
    }
    finishOld('page-1')
    await oldTask

    expect(state).toEqual({ value: 'page-2', loading: false, error: '' })
  })

  it('does not let an older rejected request replace a newer successful result', async () => {
    const requests = new LatestHistoryV2Request()
    const state: { value: string; loading: boolean; error: string } = { value: 'page-0', loading: false, error: '' }
    let failOld!: (cause: Error) => void
    const oldResponse = new Promise<never>((_resolve, reject) => { failOld = reject })
    const oldRequest = requests.begin()
    state.loading = true
    const oldTask = oldResponse.catch((cause: Error) => {
      if (oldRequest.isCurrent()) state.error = cause.message
    }).finally(() => {
      if (oldRequest.isCurrent()) state.loading = false
    })

    const currentRequest = requests.begin()
    state.loading = true
    if (currentRequest.isCurrent()) {
      state.value = 'page-2'
      state.error = ''
      state.loading = false
    }
    failOld(new Error('stale page failed'))
    await oldTask

    expect(state).toEqual({ value: 'page-2', loading: false, error: '' })
  })

  it('keeps a restarted Live session isolated from the previous session polling response', async () => {
    const requests = new LatestHistoryV2Request()
    const state = { sessionId: 'session-a', value: 'A-latest', loading: false }
    let finishOld!: (value: string) => void
    const oldResponse = new Promise<string>((resolve) => { finishOld = resolve })
    const oldRequest = requests.begin()
    state.loading = true
    const oldTask = oldResponse.finally(() => {
      if (oldRequest.isCurrent()) state.loading = false
    }).then((value) => {
      if (oldRequest.isCurrent()) state.value = value
    })

    state.sessionId = 'session-b'
    const restartedRequest = requests.begin()
    state.loading = true
    if (restartedRequest.isCurrent()) {
      state.value = 'B-current'
      state.loading = false
    }
    finishOld('A-late-response')
    await oldTask

    expect(oldRequest.signal.aborted).toBe(true)
    expect(restartedRequest.isCurrent()).toBe(true)
    expect(state).toEqual({ sessionId: 'session-b', value: 'B-current', loading: false })
  })

  it('keeps the remaining synthetic adapters isolated under the same range contract', async () => {
    clearHistoryV2Cache()
    const adapters = [new GroundDataAdapter(), new MeshDataAdapter()]
    const results = await Promise.all(adapters.map((adapter) => adapter.query({ ...defaultHistoryV2Query(adapter.domain), limit: 120 })))
    expect(results.map((item) => item.domain)).toEqual(['ground', 'mesh'])
    for (const result of results) {
      expect(result.source_mode).toBe('synthetic-isolated')
      expect(result.query.start_time < result.query.end_time).toBe(true)
      expect(result.points.every((point) => point.timestamp >= result.query.start_time && point.timestamp <= result.query.end_time)).toBe(true)
      expect(result.points.some((point) => point.data_quality === 'gap')).toBe(true)
      expect(result.events.every((event) => event.raw_ref?.startsWith('fixture://'))).toBe(true)
    }
  })

  it('uses bounded cache and supports cancellation without mutating source data', async () => {
    const adapter = new MeshDataAdapter()
    const query = { ...defaultHistoryV2Query('mesh'), limit: 90 }
    const first = await adapter.query(query)
    const second = await adapter.query(query)
    expect(first.cache).toBe('miss')
    expect(second.cache).toBe('hit')
    second.points[0]!.value = 999_999
    const controller = new AbortController()
    controller.abort()
    await expect(adapter.query(query, controller.signal)).rejects.toMatchObject({ name: 'AbortError' })
    const third = await adapter.query(query)
    expect(third.points[0]!.value).not.toBe(999_999)
  })

  it('isolates synthetic cache entries by site, DataRoot, source revision and query scope', async () => {
    clearHistoryV2Cache()
    const adapter = new GroundDataAdapter()
    const base = {
      ...defaultHistoryV2Query('ground'),
      start_time: '2026-12-10T00:00:00.000Z',
      end_time: '2026-12-10T00:05:00.000Z',
      site_id: 'site-a',
      data_root_scope: 'isolated-root-a',
      source_revision: 'revision-a',
      query_scope: 'ground:quick-ping:train-01',
      limit: 10,
    }
    expect((await adapter.query(base)).cache).toBe('miss')
    expect((await adapter.query(base)).cache).toBe('hit')
    for (const change of [
      { site_id: 'site-b' },
      { data_root_scope: 'isolated-root-b' },
      { source_revision: 'revision-b' },
      { query_scope: 'ground:quick-ping:train-02' },
    ]) {
      expect((await adapter.query({ ...base, ...change })).cache).toBe('miss')
    }
  })

  it('honors an explicit empty metric selection when all metric tracks are removed', async () => {
    clearHistoryV2Cache()
    const result = await new MeshDataAdapter().query({ ...defaultHistoryV2Query('mesh'), metric: [] })
    expect(result.points).toEqual([])
    expect(result.events.length).toBeGreaterThan(0)
  })

  it('canonicalizes Heartbeat Ping aliases once and keeps Quick Ping on its own source', async () => {
    clearHistoryV2Cache()
    expect(HISTORY_V2_METRICS.ground.some((metric) => metric.key === 'heartbeat_rtt')).toBe(false)
    expect(resolveHistoryV2MetricId('ground', 'heartbeat_rtt')).toBe('ping_rtt')
    expect(resolveHistoryV2MetricId('ground', 'kuaiping_rtt')).toBe('quick_ping_rtt')
    const result = await new GroundDataAdapter().query({
      ...defaultHistoryV2Query('ground'),
      metric: ['heartbeat_rtt', 'ping_rtt', 'kuaiping_rtt', 'quick_ping_rtt'],
    })
    expect(new Set(result.points.map((point) => point.metric))).toEqual(new Set(['ping_rtt', 'quick_ping_rtt']))
    expect(new Set(result.points.map((point) => point.source_id))).toEqual(new Set(['ground.fleet_ping', 'ground.quick_ping']))
  })

  it('selects finer synthetic resolution when the shared viewport narrows', () => {
    expect(historyV2ResolutionForViewport('2026-12-10T00:00:00Z', '2026-12-10T00:30:00Z')).toBe('raw')
    expect(historyV2ResolutionForViewport('2026-12-10T00:00:00Z', '2026-12-10T12:00:00Z')).toBe('1m')
    expect(historyV2ResolutionForViewport('2026-12-01T00:00:00Z', '2026-12-10T00:00:00Z')).toBe('1h')
  })
})
