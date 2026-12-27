import { describe, expect, it } from 'vitest'
import type { IntegerQuickPingFact } from '../../api/v2IntegerCatalog'
import { quickPingHistoryChart, validateQuickPingHistoryFacts } from './v2QuickPingHistoryChart'

const rows: IntegerQuickPingFact[] = [
  { probe_sequence: 0, received_at: '2026-12-21T08:00:00+08:00', outcome: 'REPLY', rtt_ms: 0 },
  { probe_sequence: 1, received_at: '2026-12-21T00:00:02Z', outcome: 'NO_REPLY', rtt_ms: null },
  { probe_sequence: 2, received_at: '2026-12-21T00:00:00Z', outcome: 'REPLY', rtt_ms: 12 },
]
describe('bounded approved Quick Ping Facts timeline', () => {
  it('retains true receive timestamps and duplicates in absolute time despite clock rollback', () => {
    const result = quickPingHistoryChart(rows)
    expect(result.points.map(p => p.sequence)).toEqual([0, 2, 1])
    expect(result.points[0]!.x).toBe(result.points[1]!.x)
    expect(result.points[2]!.x).toBeGreaterThan(result.points[1]!.x)
    expect(result.points[2]!.y).toBeNull()
    expect(result.start).toBe(rows[0]!.received_at)
    expect(result.end).toBe(rows[1]!.received_at)
    expect(result.minimumRtt).toBe(0)
    expect(result.maximumRtt).toBe(12)
    expect(result.lossPercent).toBeCloseTo(100 / 3)
    expect(result.lost.map(p => p.sequence)).toEqual([1])
  })
  it('distinguishes meaningful zero, total loss and no samples', () => {
    expect(quickPingHistoryChart([rows[0]!]).lossPercent).toBe(0)
    expect(quickPingHistoryChart([rows[0]!]).minimumRtt).toBe(0)
    expect(quickPingHistoryChart([rows[1]!]).lossPercent).toBe(100)
    expect(quickPingHistoryChart([rows[1]!]).minimumRtt).toBeNull()
    expect(quickPingHistoryChart([]).lossPercent).toBeNull()
  })
  it('refuses malformed or mixed pages, never treats unknown or missing RTT as loss', () => {
    expect(validateQuickPingHistoryFacts([rows[1]], 1)).toBe(false)
    expect(validateQuickPingHistoryFacts([rows[0], rows[0]])).toBe(false)
    expect(validateQuickPingHistoryFacts([{ ...rows[0], outcome: 'NO_REPLY' }])).toBe(false)
    expect(validateQuickPingHistoryFacts([{ ...rows[0], rtt_ms: null }])).toBe(false)
    expect(validateQuickPingHistoryFacts([{ ...rows[0], received_at: '2026-12-21T00:00:00' }])).toBe(false)
    expect(validateQuickPingHistoryFacts([rows[0], rows[1], rows[2], rows[0]])).toBe(false)
  })
  it('requires a valid Raw receipt for consumers that expose replayable evidence', () => {
    expect(validateQuickPingHistoryFacts([rows[0]], -1, true)).toBe(false)
    expect(validateQuickPingHistoryFacts([{ ...rows[0], raw_receipt_sha256: 'a'.repeat(64) }], -1, true)).toBe(true)
    expect(validateQuickPingHistoryFacts([{ ...rows[0], raw_receipt_sha256: 'invalid' }], -1, true)).toBe(false)
  })
})
