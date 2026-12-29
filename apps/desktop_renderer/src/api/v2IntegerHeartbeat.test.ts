import { afterEach, expect, it, vi } from 'vitest'

import {
  getIntegerHeartbeatCurrent, getIntegerHeartbeatFacts, getIntegerHeartbeatHistory, getIntegerHeartbeatHistoryRaw, getIntegerHeartbeatHistoryScope, getIntegerHeartbeatReadback, getIntegerHeartbeatStatus,
  startIntegerHeartbeat, stopIntegerHeartbeat, type IntegerHeartbeatFact,
} from './v2IntegerHeartbeat'

const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
const binding = {
  model: 'netconsole-v2-integer', schema_version: 1, site_id: scope.siteId,
  launch_id: scope.launchId, run_id: '9223372036854775807',
} as const
const status = { ...binding, state: 'READY', drained: true, drain_unconfirmed: false }
const fact: IntegerHeartbeatFact = {
  run_id: binding.run_id, sequence: 1, site_id: scope.siteId, source_id: 2, generation_id: 3,
  device_id: '9007199254740995', address_id: 4, role: 'BACKUP', received_at: '2026-12-22T00:00:00.123+08:00',
  probe_sequence: 0, outcome: 'REPLY', rtt_ms: 12.25, timeout_ms: 100,
}
const readback = { ...binding, readback: [fact], count: 1 }
const json = (payload: unknown, statusCode = 200) => new Response(JSON.stringify(payload), {
  status: statusCode, headers: { 'Content-Type': 'application/json' },
})
vi.mock('../platform/runtime', () => ({
  getRuntimeConfig: () => ({ hostType: 'browser', apiBaseUrl: '', apiToken: '' }),
  resolveApiUrl: (path: string) => path,
}))

afterEach(() => vi.unstubAllGlobals())

it('uses only site and launch on the formal Heartbeat endpoints, with empty one-shot POSTs', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/readback?')) return json(readback)
    if (url.includes('/facts?')) return json({ ...binding, facts: [fact], count: 1 })
    return json(status, url.includes('/start?') ? 202 : 200)
  })
  vi.stubGlobal('fetch', fetchMock)
  const signal = new AbortController().signal
  await getIntegerHeartbeatStatus(scope, signal)
  await startIntegerHeartbeat(scope, signal)
  expect((await getIntegerHeartbeatReadback(scope, signal)).readback).toEqual([fact])
  expect((await getIntegerHeartbeatFacts(scope, signal)).facts).toEqual([fact])
  await stopIntegerHeartbeat(scope, signal)
  const calls = fetchMock.mock.calls as unknown as Array<[RequestInfo | URL, RequestInit?]>
  expect(calls.map(([url]) => String(url))).toEqual(['status', 'start', 'readback', 'facts', 'stop'].map(
    endpoint => `/api/v2/integer/heartbeat/${endpoint}?site_id=${scope.siteId}&launch_id=${scope.launchId}`,
  ))
  expect(calls.map(([, init]) => init?.method)).toEqual([undefined, 'POST', undefined, undefined, 'POST'])
  for (const [, init] of calls) expect(init?.body).toBeUndefined()
})

it.each([
  { ...status, site_id: '9007199254740994' },
  { ...status, launch_id: 'b'.repeat(32) },
  { ...status, run_id: 9007199254740992 },
  { ...status, run_id: binding.run_id + '\n' },
  { ...status, state: 'FAKE' },
  { ...status, drain_unconfirmed: true },
])('rejects wrong binding, malformed IDs or contradictory drain flags', async payload => {
  vi.stubGlobal('fetch', vi.fn(async () => json(payload)))
  await expect(getIntegerHeartbeatStatus(scope)).rejects.toThrow('Heartbeat')
})

it.each([
  { ...readback, readback: [{ ...fact, run_id: 9 }] },
  { ...readback, readback: [{ ...fact, site_id: 7 }] },
  { ...readback, readback: [{ ...fact, target: 'not-a-fact' }] },
  { ...readback, readback: [fact, fact], count: 2 },
  { ...readback, readback: [{ ...fact, outcome: 'NO_REPLY' }] },
  { ...readback, count: 0 },
])('rejects malformed or out-of-scope Facts without exposing them', async payload => {
  vi.stubGlobal('fetch', vi.fn(async () => json(payload)))
  await expect(getIntegerHeartbeatReadback(scope)).rejects.toThrow('Heartbeat Facts')
})

it('rejects invalid request scope before any HTTP call', async () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  await expect(startIntegerHeartbeat({ ...scope, siteId: 9007199254740992 })).rejects.toThrow('Heartbeat')
  await expect(startIntegerHeartbeat({ ...scope, launchId: 'a'.repeat(32) + '\n' })).rejects.toThrow('Heartbeat')
  expect(fetchMock).not.toHaveBeenCalled()
})

it('sends exact Current selectors as strings and preserves sample freshness and outcome', async () => {
  const { device_id, address_id, source_id, generation_id, role } = fact
  const target = { device_id, address_id, source_id, generation_id, role }
  const current = { ...target, status: 'NO_REPLY', target: '192.0.2.1', run_id: fact.run_id,
    sequence: fact.sequence, received_at: fact.received_at, probe_sequence: 0,
    rtt_ms: null, timeout_ms: 1000, receipt_sha256: 'a'.repeat(64), fresh_for_ms: 0 }
  const fetchMock = vi.fn(async (_url: RequestInfo | URL, _init: RequestInit) => json({ ...binding, current: [current], count: 1 }))
  vi.stubGlobal('fetch', fetchMock)
  await expect(getIntegerHeartbeatCurrent(scope, [target])).resolves.toMatchObject({ current: [current] })
  expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1].body))).toEqual({ targets: [{
    device_id, address_id: '4', source_id: '2', generation_id: '3', role,
  }] })
  fetchMock.mockResolvedValueOnce(json({ ...binding, current: [{ ...current, fresh_for_ms: -1 }], count: 1 }))
  await expect(getIntegerHeartbeatCurrent(scope, [target])).rejects.toThrow('invalid Heartbeat Current fact')
})

it('requires the exact source generation on a runtime-selected Heartbeat window', async () => {
  const { device_id, address_id, source_id, generation_id, role } = fact
  const target = { device_id, address_id, source_id, generation_id, role, address: '192.0.2.1' }
  const failedWindow = { ...status, state: 'FAILED', runtime_selection_required: true, runtime_admission: true, target }
  const fetchMock = vi.fn(async () => json(failedWindow))
  vi.stubGlobal('fetch', fetchMock)
  await expect(getIntegerHeartbeatStatus(scope)).resolves.toMatchObject({ target })
  fetchMock.mockResolvedValueOnce(json({ ...failedWindow, target: { ...target, generation_id: undefined } }))
  await expect(getIntegerHeartbeatStatus(scope)).rejects.toThrow('Heartbeat')
})

const priorLaunchId = 'b'.repeat(32)
const priorPage = {
  ...binding, prior_launch_id: priorLaunchId, items: [{ sequence: 1, projection: 'FACT', fact }],
  count: 1, has_more: true, next_cursor: 1,
}

it('reads an independently scoped prior-run page with an exact slot cursor and no body', async () => {
  const fetchMock = vi.fn(async () => json({
    ...priorPage, items: [{ sequence: 2, projection: 'RAW_ONLY', fact: null }], has_more: false, next_cursor: null,
  }))
  vi.stubGlobal('fetch', fetchMock)
  const history = await getIntegerHeartbeatHistory(scope, priorLaunchId, binding.run_id, {
    afterSequence: 1, limit: 1, signal: new AbortController().signal,
  })
  expect(history.items).toEqual([{ sequence: 2, projection: 'RAW_ONLY', fact: null }])
  const calls = fetchMock.mock.calls as unknown as Array<[RequestInfo | URL, RequestInit?]>
  const [url, init] = calls[0]!
  expect(String(url)).toBe(`/api/v2/integer/heartbeat/history?site_id=${scope.siteId}&launch_id=${scope.launchId}&prior_launch_id=${priorLaunchId}&run_id=${binding.run_id}&limit=1&after_sequence=1`)
  expect(init?.body).toBeUndefined()
  expect(init?.method).toBeUndefined()
})

it('discovers the approved prior-run scope without accepting user-entered IDs', async () => {
  const fetchMock = vi.fn(async (_input: RequestInfo | URL) => json({
    site_id: scope.siteId, launch_id: scope.launchId, prior_launch_id: priorLaunchId, run_id: binding.run_id,
  }))
  vi.stubGlobal('fetch', fetchMock)
  await expect(getIntegerHeartbeatHistoryScope(scope)).resolves.toEqual({
    site_id: scope.siteId, launch_id: scope.launchId, prior_launch_id: priorLaunchId, run_id: binding.run_id,
  })
  expect(String(fetchMock.mock.calls[0]![0])).toBe(
    `/api/v2/integer/heartbeat/history/scope?site_id=${scope.siteId}&launch_id=${scope.launchId}`,
  )
})

it('rejects malformed or mismatched History scope discovery before exposing the grant', async () => {
  const valid = { site_id: scope.siteId, launch_id: scope.launchId, prior_launch_id: priorLaunchId, run_id: binding.run_id }
  const malformed = [
    null, [],
    { ...valid, site_id: '41' },
    { ...valid, launch_id: 'c'.repeat(32) },
    { ...valid, prior_launch_id: 'C'.repeat(32) },
    { ...valid, prior_launch_id: scope.launchId },
    { ...valid, run_id: '01' },
    { ...valid, run_id: undefined },
  ]
  for (const payload of malformed) {
    vi.stubGlobal('fetch', vi.fn(async () => json(payload)))
    await expect(getIntegerHeartbeatHistoryScope(scope)).rejects.toThrow('Heartbeat')
  }
})

it('treats the empty discovery object as no approved History scope', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({})))
  await expect(getIntegerHeartbeatHistoryScope(scope)).resolves.toEqual({})
})

it.each([
  { ...priorPage, prior_launch_id: 'c'.repeat(32) },
  { ...priorPage, run_id: 22 },
  { ...priorPage, next_cursor: 2 },
  { ...priorPage, items: [{ sequence: 1, projection: 'RAW_ONLY', fact }] },
  { ...priorPage, items: [{ sequence: 2, projection: 'FACT', fact }] },
  { ...priorPage, items: [{ sequence: 1, projection: 'FACT', fact: { ...fact, run_id: 7 } }] },
  { ...priorPage, items: [{ sequence: 1, projection: 'FACT', fact: { ...fact, target: 'unexpected' } }] },
])('rejects malformed prior provenance, projection or pagination', async payload => {
  vi.stubGlobal('fetch', vi.fn(async () => json(payload)))
  await expect(getIntegerHeartbeatHistory(scope, priorLaunchId, binding.run_id, { limit: 1 })).rejects.toThrow('Heartbeat')
})

it('rejects noncanonical or current-run history input without querying', async () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  await expect(getIntegerHeartbeatHistory(scope, scope.launchId, binding.run_id)).rejects.toThrow('Heartbeat')
  await expect(getIntegerHeartbeatHistory(scope, priorLaunchId, '01')).rejects.toThrow('Heartbeat')
  expect(fetchMock).not.toHaveBeenCalled()
})

it('reads exact approved prior Heartbeat Raw slot bytes and verifies response binding and payload digest', async () => {
  const bytes = new TextEncoder().encode('raw heartbeat output\r\n')
  const digest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), byte => byte.toString(16).padStart(2, '0')).join('')
  const fetchMock = vi.fn(async () => new Response(bytes, { status: 200, headers: {
    'Content-Type': 'application/octet-stream', 'Cache-Control': 'no-store',
    'X-NetConsole-Raw-Receipt-SHA256': 'c'.repeat(64), 'X-NetConsole-Raw-Payload-SHA256': digest,
  } }))
  vi.stubGlobal('fetch', fetchMock)
  const item = { sequence: '9223372036854775807', projection: 'RAW_ONLY' as const, fact: null }
  await expect(getIntegerHeartbeatHistoryRaw(scope, priorLaunchId, binding.run_id, item)).resolves.toEqual(bytes)
  const [url, init] = fetchMock.mock.calls[0] as unknown as [RequestInfo | URL, RequestInit]
  expect(String(url)).toBe(`/api/v2/integer/heartbeat/history?site_id=${scope.siteId}&launch_id=${scope.launchId}&prior_launch_id=${priorLaunchId}&run_id=${binding.run_id}&sequence=${item.sequence}`)
  expect(init.redirect).toBe('error')
  expect(init.body).toBeUndefined()
})

it('reads Raw for a FACT slot when the exact Fact binding matches the approved prior run', async () => {
  const bytes = new TextEncoder().encode('fact slot raw output\r\n')
  const digest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), byte => byte.toString(16).padStart(2, '0')).join('')
  const fetchMock = vi.fn(async () => new Response(bytes, { status: 200, headers: {
    'Content-Type': 'application/octet-stream', 'Cache-Control': 'no-store',
    'X-NetConsole-Raw-Receipt-SHA256': 'c'.repeat(64), 'X-NetConsole-Raw-Payload-SHA256': digest,
  } }))
  vi.stubGlobal('fetch', fetchMock)
  const item = { sequence: 1, projection: 'FACT' as const, fact: { ...fact, sequence: 1 } }
  await expect(getIntegerHeartbeatHistoryRaw(scope, priorLaunchId, binding.run_id, item)).resolves.toEqual(bytes)
  expect(fetchMock).toHaveBeenCalledOnce()
  const [url] = fetchMock.mock.calls[0] as unknown as [RequestInfo | URL]
  expect(String(url)).toContain('&sequence=1')
})

it.each([
  { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'X-NetConsole-Raw-Receipt-SHA256': 'c'.repeat(64), 'X-NetConsole-Raw-Payload-SHA256': 'd'.repeat(64) },
  { 'Content-Type': 'application/octet-stream', 'Cache-Control': 'public', 'X-NetConsole-Raw-Receipt-SHA256': 'c'.repeat(64), 'X-NetConsole-Raw-Payload-SHA256': 'd'.repeat(64) },
  { 'Content-Type': 'application/octet-stream', 'Cache-Control': 'no-store', 'X-NetConsole-Raw-Receipt-SHA256': 'bad', 'X-NetConsole-Raw-Payload-SHA256': 'd'.repeat(64) },
  { 'Content-Type': 'application/octet-stream', 'Cache-Control': 'no-store', 'X-NetConsole-Raw-Receipt-SHA256': 'c'.repeat(64), 'X-NetConsole-Raw-Payload-SHA256': 'd'.repeat(64) },
])('rejects Raw response headers or payload digest that do not match the approved byte contract', async headers => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(new TextEncoder().encode('raw'), { status: 200, headers })))
  await expect(getIntegerHeartbeatHistoryRaw(scope, priorLaunchId, binding.run_id, { sequence: '2', projection: 'RAW_ONLY', fact: null })).rejects.toThrow()
})

it('rejects a FACT whose sequence or prior-run binding differs before transport', async () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  await expect(getIntegerHeartbeatHistoryRaw(scope, priorLaunchId, binding.run_id, {
    sequence: 2, projection: 'FACT', fact,
  })).rejects.toThrow('Heartbeat Raw')
  await expect(getIntegerHeartbeatHistoryRaw(scope, priorLaunchId, binding.run_id, {
    sequence: 1, projection: 'FACT', fact: { ...fact, sequence: 1, run_id: '8' },
  })).rejects.toThrow('Heartbeat Raw')
  expect(fetchMock).not.toHaveBeenCalled()
})


it.each([{deviceId:'4',addressId:'5'},{deviceId:'9007199254740995',addressId:'9223372036854775807'}])(
  'sends exact decimal selections for both compact and large native integer IDs',async selection=>{
    const fetchMock=vi.fn(async()=>json({...status,state:'RUNNING',drained:false},202))
    vi.stubGlobal('fetch',fetchMock)
    await startIntegerHeartbeat(scope,undefined,selection)
    const calls=fetchMock.mock.calls as unknown as Array<[RequestInfo|URL,RequestInit]>
    expect(JSON.parse(String(calls[0]![1].body))).toEqual({device_id:selection.deviceId,address_id:selection.addressId})
  },
)
it.each(['04','4\n',' 4','0','9223372036854775808','4.0','4e0'])('rejects invalid outbound decimal selection %s before transport',async deviceId=>{
  const fetchMock=vi.fn(async()=>json(status))
  vi.stubGlobal('fetch',fetchMock)
  await expect(startIntegerHeartbeat(scope,undefined,{deviceId,addressId:'5'})).rejects.toThrow('请选择有效')
  expect(fetchMock).not.toHaveBeenCalled()
})
