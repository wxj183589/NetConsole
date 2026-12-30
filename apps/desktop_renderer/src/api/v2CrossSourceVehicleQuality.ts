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

const SOURCE_ORDER: Record<CrossSourceVehicleQualitySource, number> = {
  MR: 10, MESH: 20, ONLINE_MR: 30, QUICK_PING: 40, HEARTBEAT: 50, AC_FIT_AP: 60, SYSLOG: 70,
}
const SOURCES = Object.keys(SOURCE_ORDER) as CrossSourceVehicleQualitySource[]
const isRecord = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value)
const isCount = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
function validSourceStatus(value: unknown): boolean {
  return isRecord(value) && ['AVAILABLE', 'UNAVAILABLE'].includes(value.state as string)
    && isCount(value.count) && (value.reason === undefined || typeof value.reason === 'string')
}
const eventKey = (event: CrossSourceVehicleQualityEvent): [bigint, number, string] => [
  BigInt(event.timestamp_ns), SOURCE_ORDER[event.source], event.event_id,
]
function compareEvent(a: CrossSourceVehicleQualityEvent, b: CrossSourceVehicleQualityEvent): number {
  const left = eventKey(a)
  const right = eventKey(b)
  return left[0] < right[0] ? -1 : left[0] > right[0] ? 1
    : left[1] - right[1] || (left[2] < right[2] ? -1 : left[2] > right[2] ? 1 : 0)
}
function validStatsRow(value: unknown): value is Partial<CrossSourceVehicleQualityStats> {
  if (!isRecord(value) || !isCount(value.count) || !isCount(value.valid_observations)
    || !isCount(value.replies) || !isCount(value.no_replies) || !isCount(value.unknown)
    || !isCount(value.error) || !isCount(value.coverage_minutes) || !isCount(value.window_minutes)
    || !isRecord(value.position_evidence)
    || !isCount(value.position_evidence.matched) || !isCount(value.position_evidence.ambiguous)
    || !isCount(value.position_evidence.unknown)) return false
  return true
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
    || (page.has_more && page.events.length === 0)
    || !Array.isArray(page.sources) || !page.sources.length
    || page.sources.some(source => !SOURCES.includes(source))
    || new Set(page.sources).size !== page.sources.length
    || !isRecord(page.source_status)
    || page.sources.some(source => !validSourceStatus(page.source_status[source]))
    || Object.entries(page.source_status).some(([source, status]) => !SOURCES.includes(source as CrossSourceVehicleQualitySource)
      || !validSourceStatus(status))
    || typeof page.stats_complete !== 'boolean'
    || (page.stats_complete && !page.stats) || (!page.stats_complete && page.stats !== null)) {
    throw new Error('跨来源车辆通信质量响应身份或分页信息无效')
  }
  if (page.stats !== null && (!isRecord(page.stats)
    || Object.entries(page.stats).some(([source, stats]) => !SOURCES.includes(source as CrossSourceVehicleQualitySource)
      || !validStatsRow(stats)))) {
    throw new Error('跨来源车辆通信质量统计证据无效')
  }
  const eventIds = new Set<string>()
  let previous: CrossSourceVehicleQualityEvent | undefined
  for (const event of page.events) {
    if (!event || typeof event.event_id !== 'string' || !event.event_id || typeof event.timestamp !== 'string'
      || !['MR', 'MESH', 'ONLINE_MR', 'QUICK_PING', 'HEARTBEAT', 'AC_FIT_AP', 'SYSLOG'].includes(event.source)
      || !page.sources.includes(event.source) || !/^\d+$/.test(event.timestamp_ns)
      || !['receive_time', 'admission_time'].includes(event.time_semantic)
      || typeof event.event_type !== 'string' || !event.event_type || typeof event.state !== 'string' || !event.state
      || (event.outcome !== null && typeof event.outcome !== 'string')
      || (event.rtt_ms !== null && (typeof event.rtt_ms !== 'number' || !Number.isFinite(event.rtt_ms) || event.rtt_ms < 0))
      || !isRecord(event.details) || !Array.isArray(event.observations)
      || event.observations.some(item => !isRecord(item))
      || (event.raw_reference !== null && !isRecord(event.raw_reference))
      || eventIds.has(event.event_id)) {
      throw new Error('跨来源车辆通信质量事件证据无效')
    }
    eventIds.add(event.event_id)
    try {
      if (previous && compareEvent(previous, event) >= 0) throw new Error('event order')
      BigInt(event.timestamp_ns)
    } catch {
      throw new Error('跨来源车辆通信质量事件时间或顺序无效')
    }
    previous = event
  }
  return page
}
