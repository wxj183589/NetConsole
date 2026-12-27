import { afterEach, expect, it, vi } from 'vitest'
import { getIntegerSyslogHistory } from './v2IntegerSyslog'
import { syslogReceivedAtDate } from '../utils/syslogReceivedAtDate'

const scope = { captureLaunchId: 'c'.repeat(32), runId: '1', sessionId: '2', rawStreamId: '3', segmentId: '4' }
const base = { site_id: '41', launch_id: 'b'.repeat(32), capture_launch_id: scope.captureLaunchId, run_id: '1', session_id: '2', raw_stream_id: '3', segment_id: '4' }
const item = { sequence: 5, transport: 'UDP', source_ip: '192.0.2.1', source_port: 514, received_ns: '1766275199999999999', device_id: null, address_id: null, mapping_state: 'UNMAPPED', parse_state: 'PARSED', format: 'rfc3164', priority: 13, message: 'ok', reported_time_text: null, device_time_with_offset: null }

afterEach(() => vi.unstubAllGlobals())

it('keeps nanosecond receipts on the correct side of a second boundary', () => {
  expect(syslogReceivedAtDate('1766275199999999999')?.getTime()).toBe(1766275199999)
  expect(syslogReceivedAtDate('1766275200000000000')?.getTime()).toBe(1766275200000)
  expect(syslogReceivedAtDate('')).toBeNull()
})

it('rejects a malformed formal Syslog History page', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ ...base, items: [{ ...item, received_ns: 'bad' }], has_more: false, next_cursor: null }), { status: 200 })))
  await expect(getIntegerSyslogHistory('41', 'b'.repeat(32), scope)).rejects.toThrow('Syslog History')
})

it.each(['00', '01766275199999999999', '9223372036854775808'])('rejects a Syslog receipt outside the canonical int64 nanosecond contract (%s)', async received_ns => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({
    ...base, items: [{ ...item, received_ns }], has_more: false, next_cursor: null,
  }), { status: 200 })))
  await expect(getIntegerSyslogHistory('41', 'b'.repeat(32), scope)).rejects.toThrow('Syslog History')
})

it.each([
  { format: 'unknown' },
  { format: null },
  { priority: 192 },
  { parse_state: 'UNINTERPRETED', priority: null, message: null },
])('rejects a history row outside the formal parsing contract (%o)', async overrides => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({
    ...base, items: [{ ...item, ...overrides }], has_more: false, next_cursor: null,
  }), { status: 200 })))
  await expect(getIntegerSyslogHistory('41', 'b'.repeat(32), scope)).rejects.toThrow('Syslog History')
})

it('accepts a bounded page and verifies its continuation cursor', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ ...base, items: [item], has_more: true, next_cursor: 5 }), { status: 200 })))
  await expect(getIntegerSyslogHistory('41', 'b'.repeat(32), scope, { limit: 1 })).resolves.toMatchObject({ has_more: true })
})

it('reads uninterpreted and priority-free observations without fabricating fields or rounding nanoseconds', async () => {
  const raw = { ...item, sequence: 7, parse_state: 'UNINTERPRETED', format: null, priority: null, message: null }
  const plain = { ...item, sequence: 9, format: 'unstructured', priority: null }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ ...base, items: [raw, plain], has_more: false, next_cursor: null }), { status: 200 })))
  await expect(getIntegerSyslogHistory('41', 'b'.repeat(32), scope, { afterSequence: 5, limit: 2 }))
    .resolves.toMatchObject({ items: [raw, plain], has_more: false, next_cursor: null })
})
