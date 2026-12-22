import { historyItemCursor, type HistoryIndexItem, type HistorySelection } from '../../api/v2IntegerHistoryIndex'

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
