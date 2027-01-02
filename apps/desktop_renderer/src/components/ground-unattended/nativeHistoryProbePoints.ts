import type { IntegerQuickPingFact } from '../../api/v2IntegerCatalog'
import type { CopyHeartbeatFact } from '../../api/v2IntegerHistoryIndex'

export interface NativeProbeChart {
  rows: Array<Record<string, unknown>>
  start: string
  end: string
}
type ProbeFact = Pick<IntegerQuickPingFact, 'received_at' | 'outcome' | 'rtt_ms'>
export type HeartbeatProbeFact = Pick<CopyHeartbeatFact, 'received_at' | 'probe_sequence' | 'outcome' | 'rtt_ms' | 'timeout_ms'> & {
  observed_target: string | null
}

/** Plot persisted outcomes only. No inferred cadence, loss samples, or current-IP identity. */
function actualProbeChart(facts: ProbeFact[], targetLabel: string): NativeProbeChart | undefined {
  const times = facts.map(fact => Date.parse(fact.received_at))
  if (!facts.length || !targetLabel || times.some(time => !Number.isFinite(time)) || new Set(times).size !== times.length
      || facts.some(fact => fact.outcome === 'REPLY'
        ? typeof fact.rtt_ms !== 'number' || !Number.isFinite(fact.rtt_ms) || fact.rtt_ms < 0
        : fact.outcome !== 'NO_REPLY' || fact.rtt_ms !== null)) return undefined
  return {
    rows: facts.map(fact => ({ received_at: fact.received_at, target_ip: targetLabel,
      status: fact.outcome === 'REPLY' ? 'SUCCESS' : 'PACKET_LOSS',
      rtt_display_ms: fact.rtt_ms, loss_percent: fact.outcome === 'REPLY' ? 0 : 100 })),
    start: new Date(Math.min(...times) - 1000).toISOString(),
    end: new Date(Math.max(...times) + 1000).toISOString(),
  }
}

export function completeQuickPingProbeChart(facts: IntegerQuickPingFact[], roleLabel: string, historicalAddress: string | null): NativeProbeChart | undefined {
  // The native finite Quick Ping contract commits sequence 0, 1 and 2. Partial time selections are not complete groups.
  if (facts.length !== 3 || ![0, 1, 2].every(sequence => facts.some(fact => fact.probe_sequence === sequence))) return undefined
  return actualProbeChart(facts, historicalAddress ? `${roleLabel} · ${historicalAddress}` : roleLabel)
}

export function singleHeartbeatProbeChart(fact: HeartbeatProbeFact, roleLabel: string): NativeProbeChart | undefined {
  // A single verified persisted Heartbeat fact is one probe, not the complete run or a continuous trend.
  return actualProbeChart([fact], `${roleLabel} · ${fact.observed_target || '实际探测地址未记录'}`)
}
