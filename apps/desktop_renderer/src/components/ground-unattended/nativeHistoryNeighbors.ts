import { historyItemCursor, type HistoryIndexItem, type HistorySelection } from '../../api/v2IntegerHistoryIndex'
import { syslogHistoryNs, type SyslogReplaySelection } from '../../api/v2CopySyslogHistory'

export type SyslogContextSide = 'before' | 'after'

/** Narrow, never widen, the already selected and independently approved interval. */
export function nearbyHistorySelection(selection: HistorySelection, anchor: HistoryIndexItem): HistorySelection {
  const time = Date.parse(anchor.received_utc), start = Date.parse(selection.from), end = Date.parse(selection.before)
  if (!Number.isFinite(time) || !Number.isFinite(start) || !Number.isFinite(end) || time < start || time >= end
    || String(anchor.device_id) !== selection.deviceId || String(anchor.address_id) !== selection.addressId || anchor.role !== selection.role) throw new Error('索引锚点超出当前范围')
  return { ...selection, from: new Date(Math.max(start, time - 5000)).toISOString(), before: new Date(Math.min(end, time + 5001)).toISOString() }
}

export function nearbyHistoryDisplay(selection: HistorySelection, anchor: HistoryIndexItem, row: HistoryIndexItem) {
  const chosen = historyItemCursor(anchor, selection.kind), other = historyItemCursor(row, selection.kind)
  const selected = chosen.received_utc === other.received_utc && String(chosen.collection_id) === String(other.collection_id) && String(chosen.sequence) === String(other.sequence)
  const deltaMs = Date.parse(row.received_utc) - Date.parse(anchor.received_utc)
  return { selected, deltaMs }
}

/** Only a shared persisted device/address key and real receive-time proximity, not a role or event determination. */
export function nearbySyslogSelection(selection: HistorySelection, anchor: HistoryIndexItem): SyslogReplaySelection {
  const near = nearbyHistorySelection(selection, anchor)
  return {siteId:near.siteId,launchId:near.launchId,kind:'SYSLOG',deviceId:near.deviceId,addressId:near.addressId,from:near.from,
    before:new Date(Math.min(Date.parse(selection.before), Date.parse(anchor.received_utc)+5000)).toISOString()}
}
export function lossSideSyslogSelection(selection: HistorySelection, receivedUtc: string, side: SyslogContextSide): SyslogReplaySelection | undefined {
  const time = Date.parse(receivedUtc), start = Date.parse(selection.from), end = Date.parse(selection.before)
  if (!Number.isFinite(time) || !Number.isFinite(start) || !Number.isFinite(end) || time < start || time >= end) return
  const from = side === 'before' ? Math.max(start, time - 5000) : time
  const before = side === 'before' ? time : Math.min(end, time + 5000)
  if (from >= before) return
  return {siteId:selection.siteId,launchId:selection.launchId,kind:'SYSLOG',deviceId:selection.deviceId,addressId:selection.addressId,
    from:new Date(from).toISOString(),before:new Date(before).toISOString()}
}

export function nearbySyslogDelta(anchor: Pick<HistoryIndexItem, 'received_utc'>, receivedNs: string): string {
  const received = syslogHistoryNs(receivedNs), anchorMs = Date.parse(anchor.received_utc)
  if (received === null || !Number.isFinite(anchorMs)) return '未知'
  const delta = received - BigInt(anchorMs) * 1_000_000n
  const absolute = delta < 0n ? -delta : delta
  const fraction = String(absolute % 1_000_000n).padStart(6,'0').replace(/0+$/, '')
  return `${delta < 0n ? '-' : delta > 0n ? '+' : ''}${absolute / 1_000_000n}${fraction ? '.' + fraction : ''} ms`
}
