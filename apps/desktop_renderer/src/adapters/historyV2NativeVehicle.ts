import type { NativeVehicleHistoryFact, NativeVehicleHistoryItem, NativeVehicleHistoryPage, NativeVehicleHistoryQuery } from '../api/v2NativeVehicleHistory'
import type { HistoryV2Event, HistoryV2Query, HistoryV2Result } from '../types/historyV2'
import { t } from '../i18n/runtime'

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
  switch_observations?: readonly Record<string, unknown>[]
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

export function nativeVehicleHistoryTimestampNs(value: string): bigint {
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
  nativeVehicleHistoryTimestampNs(item.received_utc)
  return item.received_utc
}

function assignmentLabel(location: NativeVehicleHistoryItem['vehicle_location']): string {
  if (location.status === 'AMBIGUOUS') return t('ground.vehicle_history.assignment_conflict', '归属冲突')
  if (location.status === 'UNASSIGNED') return t('ground.vehicle_history.unassigned', '未归属')
  return location.fleet_code || String(location.vehicle_id ?? t('ground.acv.matched', '已匹配'))
}

function valuesOf(observations: Record<string, unknown>[], key: string): number[] {
  return observations.map(row => row?.[key]).filter((value): value is number => typeof value === 'number' && Number.isFinite(value))
}

function evidenceLabel(fact: NativeVehicleHistoryFact): string {
  if (!('observations' in fact)) {
    return fact.outcome === 'REPLY' && typeof fact.rtt_ms === 'number'
      ? `RTT ${fact.rtt_ms} ms` : ''
  }
  if (fact.outcome === 'RAW_ONLY') return t('ground.vehicle_history.raw_only', '仅 Raw')
  const rows = fact.observations
  if (fact.kind === 'MR_MESH_LINK') {
    const active = rows.filter(row => typeof row?.reported_link_state === 'string'
      && /^ACTIVE(?:\([^)]+\))?$/i.test(row.reported_link_state.trim()))
    const rssi = valuesOf(active, 'rssi')
    if (!rssi.length) {
      return t('ground.vehicle_history.rssi_unreported', '{count} 条观测 · 主链路 RSSI 未报告')
        .replace('{count}', String(rows.length))
    }
    const average = rssi.reduce((sum, value) => sum + value, 0) / rssi.length
    return t('ground.vehicle_history.active_rssi', '主链路 RSSI {valid}/{total} 条 · 平均 {average} · 最低 {min}')
      .replace('{valid}', String(rssi.length)).replace('{total}', String(active.length))
      .replace('{average}', String(Number(average.toFixed(2)))).replace('{min}', String(Math.min(...rssi)))
  }
  if (fact.kind === 'MR_MESH_SWITCH_HISTORY') {
    const first = rows[0]
    const deviceTime = typeof first?.reported_switched_at === 'string' && first.reported_switched_at.trim()
    const peer = typeof first?.peer_mac === 'string' && first.peer_mac.trim()
    const parts = [
      deviceTime ? t('ground.vehicle_history.device_reported_time', '设备报告时间') + ' ' + deviceTime : '',
      peer ? t('ground.vehicle_history.peer', '对端') + ' ' + peer : '',
      typeof first?.in_rssi === 'number' ? `In RSSI ${first.in_rssi}` : '',
      typeof first?.out_rssi === 'number' ? `Out RSSI ${first.out_rssi}` : '',
    ].filter(Boolean)
    const count = t('ground.vehicle_history.switch_count', '{count} 条切换观测').replace('{count}', String(rows.length))
    return parts.length ? [count, t('ground.vehicle_history.first_observation', '首条') + ' ' + parts.join(' / ')].join(' · ') : count
  }
  const tx = valuesOf(rows, 'tx_busy')
  const rx = valuesOf(rows, 'rx_busy')
  const peak = (values: number[]) => values.length ? `${Math.max(...values)}%` : t('ground.vehicle_history.unreported', '未报告')
  return t('ground.vehicle_history.channel_busy', '{count} 条信道观测 · TxBusy 最大 {tx} · RxBusy 最大 {rx}')
    .replace('{count}', String(rows.length)).replace('{tx}', peak(tx)).replace('{rx}', peak(rx))
}

export function nativeVehicleHistoryTimelineEvent(item: NativeVehicleHistoryItem): NativeVehicleHistoryTimelineEvent {
  const reference = rawReference(item)
  const outcome = item.fact.outcome
  const identity = String(item.device_id) + '/' + String(item.address_id) + '/' + item.role
  return {
    event_id: [item.fact.kind, item.fact.task_id, item.raw_ref.collection_id, item.raw_ref.sequence ?? '', reference.receipt_sha256].join(':'),
    timestamp: timeOf(item),
    event_type: 'native_vehicle_' + item.fact.kind.toLowerCase(),
    get label() {
      return [item.fact.kind, outcome, assignmentLabel(item.vehicle_location), evidenceLabel(item.fact)].filter(Boolean).join(' · ')
    },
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
      assignment_ids: item.vehicle_location.assignment_ids.join(', '),
      ...(item.vehicle_location.fleet_code ? { fleet_code: item.vehicle_location.fleet_code } : {}),
      outcome,
      ...('rtt_ms' in item.fact && item.fact.rtt_ms !== undefined ? { rtt_ms: item.fact.rtt_ms } : {}),
      fact_count: 'observations' in item.fact ? item.fact.observations.length : 1,
    },
    ...(item.fact.kind === 'MR_MESH_SWITCH_HISTORY' && item.fact.outcome === 'OBSERVED'
      ? { switch_observations: item.fact.observations }
      : {}),
  }
}

export function nativeVehicleHistoryTimelineResult(
  page: NativeVehicleHistoryPage,
  query: NativeVehicleHistoryQuery,
): HistoryV2Result & { events: NativeVehicleHistoryTimelineEvent[] } {
  const start = nativeVehicleHistoryTimestampNs(query.receivedFrom)
  const end = nativeVehicleHistoryTimestampNs(query.receivedBefore)
  const pageStart = nativeVehicleHistoryTimestampNs(page.received_from)
  const pageEnd = nativeVehicleHistoryTimestampNs(page.received_before)
  if (start >= end || pageStart < start || pageEnd > end || pageStart >= pageEnd
    || page.site_id.toString() !== query.siteId || page.launch_id !== query.launchId
    || page.vehicle_id.toString() !== query.vehicleId || page.assignment_id.toString() !== query.assignmentId
    || page.kind !== query.kind) {
    throw new Error('Native vehicle History timeline scope differs from its query')
  }
  const events = page.items.map(nativeVehicleHistoryTimelineEvent)
  if (events.some(event => {
    const timestamp = nativeVehicleHistoryTimestampNs(event.timestamp)
    return timestamp < pageStart || timestamp >= pageEnd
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
