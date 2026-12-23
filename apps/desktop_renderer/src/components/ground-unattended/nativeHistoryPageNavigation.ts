import type { HistoryV2Event } from '../../types/historyV2'
import { historyItemCursor, type HistoryKind, type HistoryIndexItem, type HistorySelection } from '../../api/v2IntegerHistoryIndex'
import { syslogHistoryNs, type MappedSyslogFact, type SyslogReplaySelection } from '../../api/v2CopySyslogHistory'

/** Pure display adapter: marker keys are the existing cursor identity, never a new business identity. */
export function historyObservationKey(row: HistoryIndexItem, kind: HistoryKind): string {
  const cursor = historyItemCursor(row, kind)
  return `${cursor.received_utc}:${cursor.collection_id}:${cursor.sequence}`
}
export function syslogObservationKey(row: MappedSyslogFact): string {
  return `${row.received_ns}:${row.session_id}:${row.raw_stream_id}:${row.sequence}`
}
export function observationPageMarkers(kind: HistoryKind | 'SYSLOG', metadata: readonly HistoryIndexItem[], logs: readonly MappedSyslogFact[]): HistoryV2Event[] {
  if (kind === 'SYSLOG') return logs.map<HistoryV2Event>(row => {
    const ns = syslogHistoryNs(row.received_ns)
    if (ns === null) throw new Error('日志接收时间无效')
    const radio=row.radio_event, reported=radio && (radio.state==='PARSED'||radio.state==='PARTIAL') && radio.event_type
    return { event_id:syslogObservationKey(row),timestamp:new Date(Number(ns/1_000_000n)).toISOString(),event_type:reported ? radio.event_type! : 'COMMITTED_MAPPED_SYSLOG',
      label:`${reported ? '日志报告 '+radio.event_type : '已提交日志'} · ${row.transport} · ${row.source_ip}`,severity:'info',source_id:String(row.raw_stream_id),time_semantic:'receive_time' }
  })
  return metadata.map<HistoryV2Event>(row => ({
    event_id:historyObservationKey(row,kind), timestamp:row.received_utc,event_type:'COMMITTED_OBSERVATION_INDEX',
    label:kind==='QUICK_PING'?'快速 Ping 已提交索引':'Heartbeat 已提交索引',severity:'info',source_id:String(row.source_id),time_semantic:'receive_time',
  }))
}

export function observationMarkerDomain(events: readonly HistoryV2Event[]): {start:string;end:string} | undefined {
  if (!events.length) return undefined
  const times = events.map(event => Date.parse(event.timestamp))
  if (times.some(time => !Number.isFinite(time))) return undefined
  const first = Math.min(...times), last = Math.max(...times)
  // Only axis padding when a single timestamp is visible; never an extra event.
  return {start:new Date(first===last?first-1000:first).toISOString(),end:new Date(first===last?last+1000:last).toISOString()}
}

type ReplaySelection = HistorySelection | SyslogReplaySelection
export type ReplayTimeWindow = {from:string;before:string}

/** Only for retaining a prior UI selection in the same held scope; not an authorization. */
export function sameReplayTarget(left: ReplaySelection, right: ReplaySelection): boolean {
  return left.siteId === right.siteId && left.launchId === right.launchId && left.kind === right.kind
    && left.deviceId === right.deviceId && left.addressId === right.addressId
    && (left.kind === 'SYSLOG' || (right.kind !== 'SYSLOG' && left.role === right.role))
}

function narrowReplayWindow(selection: ReplaySelection, start: number, end: number): ReplayTimeWindow | undefined {
  const from = Date.parse(selection.from), before = Date.parse(selection.before)
  const boundedStart = Math.max(start,from), boundedEnd = Math.min(end,before)
  if (![from,before,boundedStart,boundedEnd].every(Number.isFinite) || boundedStart >= boundedEnd
    || (boundedStart === from && boundedEnd === before)) return undefined
  return {from:new Date(boundedStart).toISOString(),before:new Date(boundedEnd).toISOString()}
}

/** Use actual first and last displayed receipt times, with an exclusive millisecond end. */
export function observedPageWindow(selection: ReplaySelection, events: readonly HistoryV2Event[]): ReplayTimeWindow | undefined {
  if (!events.length) return undefined
  const times=events.map(event=>Date.parse(event.timestamp))
  if (times.some(time=>!Number.isFinite(time) || time<Date.parse(selection.from) || time>=Date.parse(selection.before))) return undefined
  return narrowReplayWindow(selection,Math.min(...times),Math.max(...times)+1)
}

/** The anchor must be an actual observation in the currently queried range. */
export function aroundObservedTime(selection: ReplaySelection, timestamp: string, radiusMs: 30_000|300_000): ReplayTimeWindow | undefined {
  const center=Date.parse(timestamp)
  if (!Number.isFinite(center) || center<Date.parse(selection.from) || center>=Date.parse(selection.before) || (radiusMs!==30_000 && radiusMs!==300_000)) return undefined
  return narrowReplayWindow(selection,center-radiusMs,center+radiusMs)
}
