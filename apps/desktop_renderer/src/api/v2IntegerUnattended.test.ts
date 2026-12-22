import { afterEach, expect, it, vi } from 'vitest'
import {
  getIntegerUnattendedStatus, stopIntegerUnattended, type IntegerUnattendedStatus,
} from './v2IntegerUnattended'

const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
const absent = { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' } as const
const ready: IntegerUnattendedStatus = {
  model: 'netconsole-v2-integer', schema_version: 1, site_id: scope.siteId, launch_id: scope.launchId,
  state: 'OPEN', availability: 'PARTIAL', terminal_for_launch: false, aggregate_start_available: false,
  owners: {
    quick_ping: absent, heartbeat: absent, fit_ap_optical: absent, switch_lldp: absent,
    syslog: { configured: true, state: 'READY', drain: 'NOT_PROBED' },
  },
}
const pending = {
  ...ready, state: 'DRAIN_PENDING', terminal_for_launch: true,
  owners: { ...ready.owners, syslog: { configured: true, state: 'RUNNING', drain: 'UNCONFIRMED' } },
}
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), {
  status, headers: { 'Content-Type': 'application/json' },
})
afterEach(() => vi.unstubAllGlobals())

it('uses current scope and an explicit empty POST, accepting pending without claiming completion', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) =>
    String(input).includes('/stop?') ? json(pending, 202) : json(ready))
  vi.stubGlobal('fetch', fetchMock)
  const signal = new AbortController().signal
  expect(await getIntegerUnattendedStatus(scope, signal)).toEqual(ready)
  expect(await stopIntegerUnattended(scope, signal)).toEqual(pending)
  const calls = fetchMock.mock.calls as unknown as Array<[RequestInfo | URL, RequestInit?]>
  expect(calls.map(([url]) => String(url))).toEqual(['status', 'stop'].map(
    endpoint => `/api/v2/integer/unattended/${endpoint}?site_id=${scope.siteId}&launch_id=${scope.launchId}`,
  ))
  expect(calls.map(([, init]) => init?.method)).toEqual([undefined, 'POST'])
  expect(calls[1]![1]?.body).toBeUndefined()
})

it.each([
  { ...ready, site_id: '9007199254740994' },
  { ...ready, launch_id: 'b'.repeat(32) },
  { ...ready, aggregate_start_available: true },
  { ...ready, availability: 'ALL_CONFIGURED' },
  { ...ready, state: 'DRAINED', terminal_for_launch: true },
  { ...ready, state: 'DRAIN_FAILED', terminal_for_launch: true },
  { ...ready, owners: { ...ready.owners, syslog: absent } },
  { ...ready, owners: { ...ready.owners, heartbeat: { configured: false, state: 'RUNNING', drain: 'NOT_CONFIGURED' } } },
])('rejects wrong scope or contradictory owner and aggregate states', async value => {
  vi.stubGlobal('fetch', vi.fn(async () => json(value)))
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('Host')
})

it('does not issue malformed identities or a newline-suffixed launch', async () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  await expect(stopIntegerUnattended({ ...scope, siteId: 9007199254740992 })).rejects.toThrow('无效')
  await expect(stopIntegerUnattended({ ...scope, siteId: '1\n' })).rejects.toThrow('无效')
  await expect(stopIntegerUnattended({ ...scope, launchId: scope.launchId + '\n' })).rejects.toThrow('无效')
  expect(fetchMock).not.toHaveBeenCalled()
})
