import { afterEach, expect, it, vi } from 'vitest'
import { getCopySyslogHistory, type SyslogReplaySelection, type CopySyslogPage } from './v2CopySyslogHistory'

const selection: SyslogReplaySelection = { siteId: '9007199254740993', launchId: 'e'.repeat(32), kind: 'SYSLOG', deviceId: '9007199254740994', addressId: '17', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
const from = String(BigInt(Date.parse(selection.from)) * 1_000_000n)
const before = String(BigInt(Date.parse(selection.before)) * 1_000_000n)
const cursor = { received_ns: String(BigInt(from) + 123456789n), session_id: 7, raw_stream_id: '9007199254740995', sequence: 3 }
const row = { ...cursor, run_id: 3, segment_id: 5, transport: 'TCP', source_ip: '192.0.2.5', source_port: 514, parse_state: 'PARSED', format: 'RFC5424', priority: 13, message: '真实消息', reported_time_text: '2026-12-20T22:00:00Z', device_time_with_offset: null, device_id: selection.deviceId, address_id: 17, mapping_state: 'MAPPED' } as const
const page: CopySyslogPage = { model: 'netconsole-v2-integer', schema_version: 1, site_id: selection.siteId, launch_id: selection.launchId, device_id: selection.deviceId, address_id: 17, received_from_ns: from, received_before_ns: before, evidence: 'MANIFEST_BOUND_COMMITTED_FACTS', coverage: 'MAPPED_COMMITTED_FACTS_ONLY', items: [row], has_more: true, next_cursor: cursor }
const json = (value: unknown) => new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } })
afterEach(() => vi.unstubAllGlobals())
it('retains native nanosecond time and exact integer seek cursor, and no role is inferred', async () => {
  const fetchMock = vi.fn().mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ ...page, items: [{ ...row, received_ns: String(BigInt(cursor.received_ns) + 1n) }], has_more: false, next_cursor: null }))
  vi.stubGlobal('fetch', fetchMock)
  expect((await getCopySyslogHistory(selection, { limit: 1 })).items[0]).toEqual(row)
  await getCopySyslogHistory(selection, { limit: 1, after: cursor })
  const url = new URL(String(fetchMock.mock.calls[1]?.[0]), 'http://localhost')
  expect(Object.fromEntries(url.searchParams)).toMatchObject({ received_from_ns: from, received_before_ns: before, after_received_ns: cursor.received_ns, after_raw_stream_id: cursor.raw_stream_id })
  expect(url.searchParams.has('role')).toBe(false)
})
it.each([{ ...page, coverage: 'COMPLETE' }, { ...page, items: [{ ...row, mapping_state: 'UNMAPPED' }] }, { ...page, items: [{ ...row, address_id: 19 }] }, { ...page, items: [{ ...row, received_ns: before }] }, { ...page, next_cursor: { ...cursor, received_ns: String(BigInt(cursor.received_ns) + 1n) } }])('rejects wrong mapping or malformed metadata without a legacy fallback', async response => {
  vi.stubGlobal('fetch', vi.fn(async () => json(response)))
  await expect(getCopySyslogHistory(selection, { limit: 1 })).rejects.toThrow('Syslog')
})
