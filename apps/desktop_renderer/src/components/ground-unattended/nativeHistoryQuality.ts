import type { VerifiedPageProbe } from './nativeHistoryPageProbeEvidence'

export type QualityTarget = VerifiedPageProbe['target'] & { address: string }
const laneKey = (t: VerifiedPageProbe['target']) => JSON.stringify([t.siteId, t.launchId, t.deviceId, t.addressId, t.role, t.kind])
export const qualityProbeKey = (p: VerifiedPageProbe) => JSON.stringify([
  p.source, p.generation, p.collection, p.task ?? null, p.sequence.toString(), p.observedAddress, p.returned,
])

const rttCutoffs = [10, 50, 100, 250, Infinity] as const

function rttDistribution(rtts: readonly number[]) {
  if (!rtts.length) return []
  const bins = rttCutoffs.map((upper, index) => ({ lower: rttCutoffs[index - 1] ?? 0, upper, count: 0 }))
  for (const rtt of rtts) bins[bins.findIndex(bin => rtt < bin.upper)]!.count++
  return bins
}

/** Page-local statistics, not an estimate of vehicle availability or schedule coverage. */
export function summarizeHistoryQuality(targets: readonly QualityTarget[], probes: readonly VerifiedPageProbe[]) {
  const byLane = new Map<string, VerifiedPageProbe[]>()
  for (const probe of probes) {
    const key = laneKey(probe.target)
    const lane = byLane.get(key) ?? []
    lane.push(probe)
    byLane.set(key, lane)
  }
  const lanes = [...new Map(targets.map(target => [laneKey(target), target] as const))]
  lanes.sort(([, a], [, b]) => a.deviceId.localeCompare(b.deviceId) || a.kind.localeCompare(b.kind)
    || Number(a.role === 'BACKUP') - Number(b.role === 'BACKUP'))
  return lanes.flatMap(([key, target]) => {
    const lane = byLane.get(key) ?? []
    if (!lane.length) return [summarizeLane(key, target, null, null, lane)]
    return [false, true].flatMap(returned => {
      const byAddress = new Map<string | null, VerifiedPageProbe[]>()
      for (const probe of lane) {
        if (probe.returned !== returned) continue
        const samples = byAddress.get(probe.observedAddress) ?? []
        samples.push(probe)
        byAddress.set(probe.observedAddress, samples)
      }
      return [...byAddress].map(([observedAddress, samples]) => summarizeLane(key, target, returned, observedAddress, samples))
    })
  })
}

function summarizeLane(key: string, target: QualityTarget, returned: boolean | null, observedAddress: string | null, lane: VerifiedPageProbe[]) {
  const rtts = lane.flatMap(probe => probe.rttMs === null ? [] : [probe.rttMs]).sort((a, b) => a - b)
  const percentile = (fraction: number) => rtts[Math.ceil(fraction * rtts.length) - 1] ?? null
  const lossEvents = lane.filter(probe => probe.outcome === 'NO_REPLY').sort((a, b) => a.receivedAt.localeCompare(b.receivedAt))
  const missingReplies = lossEvents.length
  const streams = new Map<string, { probe: VerifiedPageProbe; sequence: bigint }[]>()
  let sequenceIdentityKnown = observedAddress !== null
  for (const probe of lane) {
    const needsOrigin = probe.returned && probe.target.kind === 'HEARTBEAT'
    const identity = needsOrigin ? probe.originSlot : { run: probe.collection, sequence: probe.sequence }
    if (!identity) {
      sequenceIdentityKnown = false
      break
    }
    const stream = JSON.stringify([probe.source, probe.generation, identity.run, probe.target.kind === 'QUICK_PING' ? probe.task ?? null : null, probe.observedAddress])
    const entries = streams.get(stream) ?? []
    if (needsOrigin && entries.some(entry => entry.sequence === identity.sequence)) {
      sequenceIdentityKnown = false
      break
    }
    entries.push({ probe, sequence: identity.sequence })
    streams.set(stream, entries)
  }
  const comparableStreams = sequenceIdentityKnown ? [...streams.values()].filter(entries => entries.length > 1) : []
  const comparableProbeCount = comparableStreams.reduce((count, entries) => count + entries.length, 0)
  const continuityKnown = comparableProbeCount > 0
  let missingSequences = 0n
  const runs: { first: VerifiedPageProbe; last: VerifiedPageProbe; count: number }[] = []
  for (const entries of comparableStreams) {
    entries.sort((a, b) => a.sequence < b.sequence ? -1 : a.sequence > b.sequence ? 1 : 0)
    let previous: typeof entries[number] | undefined
    let streak: typeof runs[number] | undefined
    for (const entry of entries) {
      const { probe, sequence } = entry
      if (previous && sequence > previous.sequence + 1n) missingSequences += sequence - previous.sequence - 1n
      if (!previous || sequence !== previous.sequence + 1n || probe.receivedAt < previous.probe.receivedAt) streak = undefined
      if (probe.outcome === 'REPLY') streak = undefined
      else if (streak) {
        streak.last = probe
        if (++streak.count === 2) runs.push(streak)
      } else streak = { first: probe, last: probe, count: 1 }
      previous = entry
    }
  }
  return { key: JSON.stringify([key, returned, observedAddress]), target, returned, observedAddress, total: lane.length, missingReplies, rttCount: rtts.length,
    min: rtts[0] ?? null, p50: percentile(0.5), p95: percentile(0.95), max: rtts.at(-1) ?? null,
    continuityKnown, comparableProbeCount, missingSequences: continuityKnown ? missingSequences : null, runs, lossEvents, rttBins: rttDistribution(rtts) }
}
