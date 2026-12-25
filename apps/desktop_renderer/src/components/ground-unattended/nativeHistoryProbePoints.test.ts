import { expect, it } from 'vitest'
import { completeQuickPingProbeChart, singleHeartbeatProbeChart } from './nativeHistoryProbePoints'
import type { IntegerQuickPingFact } from '../../api/v2IntegerCatalog'

const facts: IntegerQuickPingFact[] = [
  { probe_sequence: 0, received_at: '2026-12-21T00:00:00.000Z', outcome: 'REPLY', rtt_ms: 8 },
  { probe_sequence: 1, received_at: '2026-12-21T00:00:00.100Z', outcome: 'NO_REPLY', rtt_ms: null },
  { probe_sequence: 2, received_at: '2026-12-21T00:00:00.200Z', outcome: 'REPLY', rtt_ms: 0 },
]
it('requires all three actual native Quick Ping sequences and preserves observed RTT and per-probe results', () => {
  expect(completeQuickPingProbeChart(facts.slice(0, 2), '备用管理地址', null)).toBeUndefined()
  expect(completeQuickPingProbeChart([facts[0]!, facts[1]!, facts[1]!], '备用管理地址', null)).toBeUndefined()
  const chart = completeQuickPingProbeChart(facts, '备用管理地址', null)!
  expect(chart.rows.map(row => [row.received_at, row.status, row.rtt_display_ms, row.loss_percent])).toEqual([
    [facts[0]!.received_at, 'SUCCESS', 8, 0], [facts[1]!.received_at, 'PACKET_LOSS', null, 100], [facts[2]!.received_at, 'SUCCESS', 0, 0],
  ])
  expect(chart.rows.every(row => row.target_ip === '备用管理地址')).toBe(true)
})

it('plots all three verified probe identities when the collector recorded the same receive millisecond', () => {
  const received = '2026-12-21T08:00:00.000+08:00'
  const chart = completeQuickPingProbeChart(facts.map(fact => ({ ...fact, received_at: received })), '主管理地址', '10.0.0.2')
  expect(chart?.rows.map(row => [row.received_at, row.status, row.rtt_display_ms])).toEqual([
    [received, 'SUCCESS', 8], [received, 'PACKET_LOSS', null], [received, 'SUCCESS', 0],
  ])
  expect(chart?.start).toBe('2026-12-20T23:59:59.000Z')
  expect(chart?.end).toBe('2026-12-21T00:00:01.000Z')
})

it('uses exactly the persisted copied Heartbeat probe and literal observed IP, not an inferred run', () => {
  const chart = singleHeartbeatProbeChart({ ...facts[1]!, timeout_ms: 100, observed_target: '10.0.0.2' }, '主管理地址')!
  expect(chart.rows).toEqual([{ received_at: facts[1]!.received_at, target_ip: '主管理地址 · 10.0.0.2', status: 'PACKET_LOSS', rtt_display_ms: null, loss_percent: 100 }])
  expect(Date.parse(chart.end) - Date.parse(chart.start)).toBe(2000)
})
