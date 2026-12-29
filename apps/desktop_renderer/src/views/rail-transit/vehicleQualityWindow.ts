import type { NativeVehicleHistoryPage } from '../../api/v2NativeVehicleHistory'

type Lane = {
  id: string; label: string; count: number; noReplies: number; rttCount: number; sum: number
  frequencies: Map<number, number>
  coveredMinutes: number; firstReceived: string; lastReceived: string
}

const minuteMillis = 60_000

// Keep frequencies for exact nearest-rank p95, never an array of historical rows.
export function qualityWindow(effectiveFrom: string, effectiveBefore: string) {
  const lanes = new Map<string, Lane>()
  const windowMinutes = Math.ceil(Date.parse(effectiveBefore) / minuteMillis)
    - Math.floor(Date.parse(effectiveFrom) / minuteMillis)
  let total = 0, ambiguous = 0, unassigned = 0
  let last: [number, bigint, bigint] | undefined
  let coveredMinutes = 0, lastCoveredMinute: number | undefined

  function add(page: NativeVehicleHistoryPage) {
    for (const item of page.items) {
      const { fact, raw_ref: ref, vehicle_location: location } = item
      if (!('rtt_ms' in fact) || ref.sequence === undefined) throw new Error('探测样本缺少序号或结果。')
      const time = Date.parse(item.received_utc), run = BigInt(ref.collection_id), sequence = BigInt(ref.sequence)
      if (!Number.isFinite(time) || (last && (time < last[0] || (time === last[0]
          && (run < last[1] || (run === last[1] && sequence <= last[2])))))) {
        throw new Error('车辆探测历史顺序异常或出现重复样本。')
      }
      last = [time, run, sequence]
      total++
      if (location.status === 'AMBIGUOUS') { ambiguous++; continue }
      if (location.status === 'UNASSIGNED') { unassigned++; continue }
      const minute = Math.floor(time / minuteMillis)
      if (minute !== lastCoveredMinute) {
        coveredMinutes++
        lastCoveredMinute = minute
      }
      const id = [fact.origin, item.source_id, item.generation_id].join(':')
      const label = (fact.origin === 'NATIVE_CAPTURE' ? '本机采集' : '其他电脑回传')
        + ' · Source ' + item.source_id + ' · Generation ' + item.generation_id
      let lane = lanes.get(id)
      if (!lane) {
        lane = { id, label, count: 0, noReplies: 0, rttCount: 0, sum: 0, frequencies: new Map(),
          coveredMinutes: 1, firstReceived: item.received_utc, lastReceived: item.received_utc }
        lanes.set(id, lane)
      } else {
        if (minute !== Math.floor(Date.parse(lane.lastReceived) / minuteMillis)) lane.coveredMinutes++
        lane.lastReceived = item.received_utc
      }
      lane.count++
      if (fact.outcome === 'NO_REPLY') lane.noReplies++
      else if (fact.rtt_ms !== null && Number.isFinite(fact.rtt_ms) && fact.rtt_ms >= 0) {
        const rtt = fact.rtt_ms
        lane.sum += rtt
        lane.rttCount++
        lane.frequencies.set(rtt, (lane.frequencies.get(rtt) ?? 0) + 1)
      }
    }
    const cursor = page.next_cursor
    if (cursor && (!page.items.length || !last || !('received_utc' in cursor)
        || Date.parse(cursor.received_utc) !== last[0] || BigInt(cursor.collection_id) !== last[1]
        || BigInt(cursor.sequence) !== last[2])) throw new Error('车辆探测历史游标未指向本页末条样本。')
  }

  function finish() {
    const summaries = Array.from(lanes.values(), ({ frequencies, sum, ...lane }) => {
      let rank = Math.ceil(lane.rttCount * 0.95)
      const p95Rtt = [...frequencies.keys()].sort((a, b) => a - b).find(rtt => {
        rank -= frequencies.get(rtt)!
        return rank <= 0
      }) ?? null
      return { ...lane, replies: lane.count - lane.noReplies, lossRate: lane.noReplies / lane.count,
        averageRtt: lane.rttCount ? sum / lane.rttCount : null, p95Rtt }
    })
    return { total, ambiguous, unassigned, coveredMinutes, windowMinutes, summaries }
  }
  return { add, finish }
}
