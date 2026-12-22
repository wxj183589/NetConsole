import type { HistoryV2Event } from '../../types/historyV2'
import { historyItemCursor, type HistoryKind, type HistoryIndexItem } from '../../api/v2IntegerHistoryIndex'
import { syslogHistoryNs, type MappedSyslogFact } from '../../api/v2CopySyslogHistory'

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
    return { event_id:syslogObservationKey(row),timestamp:new Date(Number(ns/1_000_000n)).toISOString(),event_type:'COMMITTED_MAPPED_SYSLOG',
      label:`已提交日志 · ${row.transport} · ${row.source_ip}`,severity:'info',source_id:String(row.raw_stream_id),time_semantic:'receive_time' }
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
