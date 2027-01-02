import { apiRequest } from './client'
import { validIntegerId, type IntegerWireId } from './v2IntegerCatalog'

export type CrossSourceVehicleQualitySource = 'MR' | 'MESH' | 'ONLINE_MR' | 'QUICK_PING' | 'HEARTBEAT' | 'AC_FIT_AP' | 'SYSLOG'
export interface CrossSourceVehicleQualityEvent {
  event_id: string
  source: CrossSourceVehicleQualitySource
  timestamp_ns: string
  timestamp: string
  time_semantic: 'receive_time' | 'admission_time'
  event_type: string
  state: string
  outcome: string | null
  rtt_ms: number | null
  details: Record<string, unknown>
  observations: Record<string, unknown>[]
  raw_reference: Record<string, string> | null
}
export interface CrossSourceVehicleQualityStats {
  count: number
  valid_observations: number
  replies: number
  no_replies: number
  unknown: number
  error: number
  rtt_count: number
  rtt_min_ms: number | null
  rtt_avg_ms: number | null
  rtt_p95_ms: number | null
  rtt_max_ms: number | null
  metrics: Record<string, { count: number; min: number; avg: number; max: number }>
  coverage_minutes: number
  window_minutes: number
  first_timestamp: string | null
  last_timestamp: string | null
  position_evidence: { matched: number; ambiguous: number; unknown: number }
  status: 'AVAILABLE' | 'UNAVAILABLE'
}
export interface CrossSourceVehicleQualityPage {
  model: 'netconsole-v2-cross-source-vehicle-quality'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  vehicle_id: IntegerWireId
  assignment_id: IntegerWireId
  received_from: string
  received_before: string
  sources: CrossSourceVehicleQualitySource[]
  source_status: Record<string, { state: 'AVAILABLE' | 'UNAVAILABLE'; count: number; reason?: string }>
  stats: Record<CrossSourceVehicleQualitySource, CrossSourceVehicleQualityStats> | null
  stats_complete: boolean
  time_basis: string
  snapshot: string
  events: CrossSourceVehicleQualityEvent[]
  has_more: boolean
  next_cursor: string | null
}

export interface CrossSourceVehicleQualityQuery {
  siteId: string
  launchId: string
  vehicleId: string
  assignmentId: string
  receivedFrom: string
  receivedBefore: string
  limit?: number
  cursor?: string
  includeStats?: boolean
  sources?: CrossSourceVehicleQualitySource[]
}

function isId(value: unknown): value is IntegerWireId {
  return typeof value === 'string' && validIntegerId(value)
}

export async function getCrossSourceVehicleQuality(query: CrossSourceVehicleQualityQuery, signal?: AbortSignal) {
  const params = new URLSearchParams({
    site_id: query.siteId, requested_launch_id: query.launchId, vehicle_id: query.vehicleId,
    assignment_id: query.assignmentId, received_from: query.receivedFrom, received_before: query.receivedBefore,
    limit: String(query.limit ?? 32),
  })
  if (query.cursor) params.set('after', query.cursor)
  if (query.includeStats !== undefined) params.set('include_stats', query.includeStats ? 'true' : 'false')
  if (query.sources?.length) params.set('sources', query.sources.join(','))
  const page = await apiRequest<CrossSourceVehicleQualityPage>(
    '/api/v2/integer/vehicle-quality/cross-source?' + params, signal ? { signal, coalesce: false } : { coalesce: false },
  )
  if (!page || page.model !== 'netconsole-v2-cross-source-vehicle-quality' || page.schema_version !== 1
    || !isId(page.site_id) || String(page.site_id) !== query.siteId || page.launch_id !== query.launchId
    || !isId(page.vehicle_id) || String(page.vehicle_id) !== query.vehicleId
    || !isId(page.assignment_id) || String(page.assignment_id) !== query.assignmentId
    || page.received_from !== query.receivedFrom || page.received_before !== query.receivedBefore
    || !Array.isArray(page.events) || page.events.length > (query.limit ?? 32)
    || typeof page.has_more !== 'boolean' || (page.has_more !== Boolean(page.next_cursor))
    || typeof page.stats_complete !== 'boolean'
    || (page.stats_complete && !page.stats) || (!page.stats_complete && page.stats !== null)) {
    throw new Error('跨来源车辆通信质量响应身份或分页信息无效')
  }
  for (const event of page.events) {
    if (!event || typeof event.event_id !== 'string' || !event.event_id || typeof event.timestamp !== 'string'
      || !['MR', 'MESH', 'ONLINE_MR', 'QUICK_PING', 'HEARTBEAT', 'AC_FIT_AP', 'SYSLOG'].includes(event.source)
      || typeof event.event_type !== 'string' || typeof event.state !== 'string'
      || (event.raw_reference !== null && typeof event.raw_reference !== 'object')) {
      throw new Error('跨来源车辆通信质量事件证据无效')
    }
  }
  return page
}
