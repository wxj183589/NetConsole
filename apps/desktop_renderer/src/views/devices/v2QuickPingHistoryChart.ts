import type { IntegerQuickPingFact } from '../../api/v2IntegerCatalog'

interface VerifiedProbe {
  sequence: number
  receivedAt: string
  epoch: number
  rtt: number | null
  outcome: 'REPLY' | 'NO_REPLY'
}

const OFFSET_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/

/** This UI accepts only the bounded, ordered, already-approved Fact DTOs. */
export function validateQuickPingHistoryFacts(facts: unknown, after = -1, requireRawReceipt = false): facts is IntegerQuickPingFact[] {
  if (!Array.isArray(facts) || facts.length > 3) return false
  let prior = after
  for (const fact of facts) {
    if (!fact || typeof fact !== 'object') return false
    const seq = fact.probe_sequence
    if (!(typeof seq === 'number' || typeof seq === 'string' && /^[012]$/.test(seq))) return false
    const sequence = Number(seq)
    if (!Number.isInteger(sequence) || sequence <= prior || sequence < 0 || sequence > 2
      || typeof fact.received_at !== 'string' || !OFFSET_TIME.test(fact.received_at)
      || requireRawReceipt && (typeof fact.raw_receipt_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(fact.raw_receipt_sha256))
      || fact.raw_receipt_sha256 !== undefined && (typeof fact.raw_receipt_sha256 !== 'string'
        || !/^[a-f0-9]{64}$/.test(fact.raw_receipt_sha256))
      || !Number.isFinite(Date.parse(fact.received_at))
      || !(fact.outcome === 'REPLY' && typeof fact.rtt_ms === 'number' && Number.isFinite(fact.rtt_ms)
        && fact.rtt_ms >= 0 && fact.rtt_ms <= 60_000
        || fact.outcome === 'NO_REPLY' && fact.rtt_ms === null)) return false
    prior = sequence
  }
  return true
}

/** Real receive time determines x; no fabricated interval, interpolated values or zero-for-loss. */
export function quickPingHistoryChart(facts: readonly IntegerQuickPingFact[]) {
  if (!validateQuickPingHistoryFacts(facts)) throw new Error('无效的 Quick Ping 历史样本')
  const probes: VerifiedProbe[] = facts.map(fact => ({
    sequence: Number(fact.probe_sequence), receivedAt: fact.received_at, epoch: Date.parse(fact.received_at),
    outcome: fact.outcome, rtt: fact.rtt_ms,
  }))
  const chronological = [...probes].sort((a, b) => a.epoch - b.epoch || a.sequence - b.sequence)
  const replies = probes.filter(probe => probe.rtt !== null)
  const lost = probes.filter(probe => probe.outcome === 'NO_REPLY')
  const start = chronological[0]
  const end = chronological.at(-1)
  const maximumRtt = replies.length ? Math.max(...replies.map(probe => probe.rtt!)) : null
  const minimumRtt = replies.length ? Math.min(...replies.map(probe => probe.rtt!)) : null
  const scale = Math.max(1, maximumRtt ?? 0)
  const points = chronological.map(probe => ({
    ...probe,
    x: start && end && end.epoch !== start.epoch ? 42 + 546 * (probe.epoch - start.epoch) / (end.epoch - start.epoch) : 315,
    y: probe.rtt === null ? null : 118 - 92 * probe.rtt / scale,
  }))
  // A single observed instant can have multiple probes. Preserve their exact
  // shared x-axis position; never shift timestamps to separate overlapping dots.
  return {
    points, lost, count: probes.length, replyCount: replies.length, lossCount: lost.length,
    lossPercent: probes.length ? 100 * lost.length / probes.length : null,
    minimumRtt, maximumRtt, scale, start: start?.receivedAt, end: end?.receivedAt,
  }
}
