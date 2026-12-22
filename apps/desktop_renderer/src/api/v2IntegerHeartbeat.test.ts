import { afterEach, expect, it, vi } from 'vitest'

import {
  getIntegerHeartbeatFacts, getIntegerHeartbeatReadback, getIntegerHeartbeatStatus,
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
