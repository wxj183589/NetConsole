import { afterEach, expect, it, vi } from 'vitest'
import { getLiveSyslogReplay } from './v2LiveSyslogReplay'
import type { SyslogReplaySelection } from './v2CopySyslogHistory'

const mocks = vi.hoisted(() => ({ scope: vi.fn(), read: vi.fn() }))
vi.mock('./v2IntegerSyslog', () => ({ getIntegerSyslogHistoryScope: mocks.scope, getIntegerSyslogHistory: mocks.read }))
const selection: SyslogReplaySelection = { siteId: '19', launchId: 'a'.repeat(32), kind: 'SYSLOG', deviceId: '7', addressId: '9', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
const scope = { site_id: 19, launch_id: selection.launchId, capture_launch_id: 'b'.repeat(32), run_id: 1, session_id: 2, raw_stream_id: 3, segment_id: 4 }
const ns = String(BigInt(Date.parse(selection.from)) * 1_000_000n + 100n)
const row = { received_ns: ns, sequence: 1, transport: 'UDP', source_ip: '192.0.2.10', source_port: 514, parse_state: 'PARSED', format: 'RFC5424', priority: 13, message: '实际消息', reported_time_text: null, device_time_with_offset: null, device_id: 7, address_id: 9, mapping_state: 'MAPPED' }
const page = { ...scope, has_more: false, next_cursor: null, items: [row, { ...row, sequence: 2, address_id: 10 }, { ...row, sequence: 3, received_ns: String(BigInt(Date.parse(selection.before)) * 1_000_000n) }] }
afterEach(() => vi.resetAllMocks())
it('reads one independently approved closed segment and filters by saved identity and exact received window', async () => {
  mocks.scope.mockResolvedValue(scope); mocks.read.mockResolvedValue(page)
  const result = await getLiveSyslogReplay(selection)
  expect(result).toMatchObject({ coverage: 'APPROVED_SEGMENT_MAPPED_ONLY', evidence: 'INDEPENDENTLY_VERIFIED_CLOSED_SEGMENT', items: [{ ...row, run_id: 1, session_id: 2, raw_stream_id: 3, segment_id: 4 }] })
  expect(result.items).toHaveLength(1)
  expect(mocks.read).toHaveBeenCalledWith('19', selection.launchId, { captureLaunchId: scope.capture_launch_id, runId: 1, sessionId: 2, rawStreamId: 3, segmentId: 4 }, expect.objectContaining({ limit: 64 }))
})
it('does not invent a read scope or read legacy history when independent permission is unavailable', async () => {
  mocks.scope.mockResolvedValue({})
  await expect(getLiveSyslogReplay(selection)).rejects.toThrow('独立批准'); expect(mocks.read).not.toHaveBeenCalled()
})
it.each([{ ...page, capture_launch_id: 'c'.repeat(32) }, { ...page, has_more: true, next_cursor: 3 }, { ...page, items: [...page.items, row] }])('refuses wrong capture identity, oversized scope or invalid record ordering', async response => {
  mocks.scope.mockResolvedValue(scope); mocks.read.mockResolvedValue(response)
  await expect(getLiveSyslogReplay(selection)).rejects.toThrow('Syslog')
})
