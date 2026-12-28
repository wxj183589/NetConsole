import type { NativeVehicleHistoryItem, NativeVehicleHistoryPage, NativeVehicleHistoryQuery } from '../api/v2NativeVehicleHistory'
import type { HistoryV2Event, HistoryV2Query, HistoryV2Result } from '../types/historyV2'

export type NativeVehicleHistoryRawReference = {
  kind: NativeVehicleHistoryItem['raw_ref']['kind']
  task_id: string
  collection_id: string
  receipt_sha256: string
  sequence?: NativeVehicleHistoryItem['raw_ref']['sequence']
  capture_launch_id?: string
  raw_locator?: string
}

export type NativeVehicleHistoryTimelineEvent = HistoryV2Event & {
  raw_reference: NativeVehicleHistoryRawReference
}

function rawReference(item: NativeVehicleHistoryItem): NativeVehicleHistoryRawReference {
  return {
    kind: item.raw_ref.kind,
    task_id: String(item.raw_ref.task_id),
    collection_id: String(item.raw_ref.collection_id),
    receipt_sha256: item.raw_ref.receipt_sha256,
    ...(item.raw_ref.sequence !== undefined ? { sequence: item.raw_ref.sequence } : {}),
    ...(item.raw_ref.capture_launch_id ? { capture_launch_id: item.raw_ref.capture_launch_id } : {}),
    ...(item.raw_ref.raw_locator ? { raw_locator: item.raw_ref.raw_locator } : {}),
  }
}

function timeNanos(value: string): bigint {
  const match = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?Z$/.exec(value)
  if (!match) throw new Error('Native vehicle History receive time is invalid')
  const milliseconds = Date.parse(`${match[1]}T${match[2]}Z`)
  if (!Number.isFinite(milliseconds) || new Date(milliseconds).toISOString().slice(0, 19) !== `${match[1]}T${match[2]}`) {
    throw new Error('Native vehicle History receive time is invalid')
  }
  const fraction = (match[3] ?? '').padEnd(9, '0')
  return BigInt(milliseconds) * 1_000_000n + BigInt(fraction || '0')
}

function timeOf(item: NativeVehicleHistoryItem): string {
  timeNanos(item.received_utc)
  return item.received_utc
}

export function nativeVehicleHistoryTimelineEvent(item: NativeVehicleHistoryItem): NativeVehicleHistoryTimelineEvent {
  const reference = rawReference(item)
  const outcome = item.fact.outcome
  const identity = String(item.device_id) + '/' + String(item.address_id) + '/' + item.role
  return {
    event_id: [item.fact.kind, item.fact.task_id, item.raw_ref.collection_id, item.raw_ref.sequence ?? '', reference.receipt_sha256].join(':'),
    timestamp: timeOf(item),
    event_type: 'native_vehicle_' + item.fact.kind.toLowerCase(),
    label: item.fact.kind + ' · ' + outcome,
    severity: outcome === 'NO_REPLY' || outcome === 'RAW_ONLY' ? 'warning' : 'info',
    source_id: identity,
    time_semantic: 'receive_time',
    raw_ref: reference.kind + ' task ' + reference.task_id + ' · ' + reference.receipt_sha256,
    raw_reference: reference,
    details: {
      device_id: String(item.device_id),
      address_id: String(item.address_id),
      role: item.role,
      assignment_status: item.vehicle_location.status,
      ...(item.vehicle_location.fleet_code ? { fleet_code: item.vehicle_location.fleet_code } : {}),
      outcome,
      ...('rtt_ms' in item.fact && item.fact.rtt_ms !== undefined ? { rtt_ms: item.fact.rtt_ms } : {}),
      fact_count: 'observations' in item.fact ? item.fact.observations.length : 1,
    },
  }
}

export function nativeVehicleHistoryTimelineResult(
  page: NativeVehicleHistoryPage,
  query: NativeVehicleHistoryQuery,
): HistoryV2Result & { events: NativeVehicleHistoryTimelineEvent[] } {
  const start = timeNanos(query.receivedFrom)
  const end = timeNanos(query.receivedBefore)
  const pageStart = timeNanos(page.received_from)
  const pageEnd = timeNanos(page.received_before)
  if (start >= end || pageStart < start || pageEnd > end || pageStart >= pageEnd
    || page.site_id.toString() !== query.siteId || page.launch_id !== query.launchId
    || page.vehicle_id.toString() !== query.vehicleId || page.assignment_id.toString() !== query.assignmentId
    || page.kind !== query.kind) {
    throw new Error('Native vehicle History timeline scope differs from its query')
  }
  const events = page.items.map(nativeVehicleHistoryTimelineEvent)
  if (events.some(event => {
    const timestamp = timeNanos(event.timestamp)
    return timestamp < start || timestamp >= end
  })) {
    throw new Error('Native vehicle History timeline item is outside the selected receive-time window')
  }
  const historyQuery: HistoryV2Query = {
    site_id: query.siteId,
    source_revision: query.launchId,
    query_scope: 'vehicle:' + query.vehicleId + ':assignment:' + query.assignmentId + ':' + query.kind,
    start_time: query.receivedFrom,
    end_time: query.receivedBefore,
    resolution: 'raw',
    limit: query.limit ?? 32,
  }
  return {
    domain: 'ground',
    query: historyQuery,
    points: [],
    events,
    full_start_time: query.receivedFrom,
    full_end_time: query.receivedBefore,
    next_cursor: page.next_cursor ? JSON.stringify(page.next_cursor) : null,
    truncated: page.has_more,
    cache: 'miss',
    source_mode: 'archive-read-only',
    source_status: 'NATIVE_VEHICLE_HISTORY_RECEIVE_TIME',
    page_info: { count: events.length },
  }
}
