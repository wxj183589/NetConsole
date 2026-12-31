import type {
  HistoryV2Adapter,
  HistoryV2DataQuality,
  HistoryV2Domain,
  HistoryV2Event,
  HistoryV2MetricDefinition,
  HistoryV2Point,
  HistoryV2Query,
  HistoryV2Resolution,
  HistoryV2Result,
  HistoryV2SourceSelection,
} from '../types/historyV2'
import { fleetPingHistoryAdapter, importedV1QuickPingHistoryAdapter, meshSessionHistoryAdapter, quickPingHistoryAdapter, syslogHistoryAdapter } from './historyV2Business'
import { apiRequest } from '../api/client'
import {
  getCurrentOnlineMrSession,
  getOnlineMrSession,
  queryOnlineMrTimeline,
  queryOnlineMrTimelineMetrics,
} from '../api/onlineMr'

export function mergeHistoryV2LivePoints(
  previous: HistoryV2Point[],
  next: HistoryV2Point[],
): HistoryV2Point[] {
  const points = new Map<string, HistoryV2Point>()
  for (const point of [...previous, ...next]) {
    const identity = [point.source_id, point.metric, point.timestamp, point.aggregation_type, point.value, point.raw_ref || '', point.state].join('|')
    points.set(identity, point)
  }
  return [...points.values()].sort((left, right) => left.timestamp.localeCompare(right.timestamp) || left.metric.localeCompare(right.metric))
}

export function mergeHistoryV2LiveEvents(
  previous: HistoryV2Event[],
  next: HistoryV2Event[],
): HistoryV2Event[] {
  const events = new Map<string, HistoryV2Event>()
  for (const event of [...previous, ...next]) events.set(event.event_id, event)
  return [...events.values()].sort((left, right) => left.timestamp.localeCompare(right.timestamp))
}

const DEFAULT_START = '2026-12-10T00:00:00.000Z'
const DEFAULT_END = '2026-12-10T23:59:00.000Z'
const MAX_CACHE_ENTRIES = 12
const MAX_CACHE_POINTS = 50_000
const HISTORY_QUERY_SEGMENT_MS = 24 * 60 * 60_000
const HISTORY_QUERY_SHORT_SEGMENT_MS = 6 * 60 * 60_000
const HISTORY_QUERY_MAX_SEGMENTS = 90

function defineMetric(
  definition: Omit<HistoryV2MetricDefinition, 'metric_id' | 'display_name' | 'aliases' | 'metric_type'> & {
    aliases?: readonly string[]
  },
): HistoryV2MetricDefinition {
  return {
    ...definition,
    metric_id: definition.key,
    display_name: definition.label,
    aliases: definition.aliases || [],
    metric_type: definition.kind,
  }
}

const COMMON_PING_SOURCE = 'ground.fleet_ping'
const QUICK_PING_SOURCE = 'ground.quick_ping'

export const HISTORY_V2_METRICS: Record<HistoryV2Domain, readonly HistoryV2MetricDefinition[]> = {
  syslog: [],
  ground: [
    defineMetric({ key: 'mr_online', label: 'MR 在线', unit: '状态', category: 'Heartbeat / MR', kind: 'state', source_id: 'ground.heartbeat_state', data_adapter: 'heartbeat_state', aggregation_type: 'latest', authoritative_source: 'ground_unattended_heartbeat_states / HeartbeatStateEngine', timestamp_semantics: 'event_time' }),
    defineMetric({ key: 'ping_rtt', label: 'Ping RTT', aliases: ['heartbeat_rtt', 'rtt_display_ms'], unit: 'ms', category: 'Ping / Heartbeat', kind: 'continuous', source_id: COMMON_PING_SOURCE, data_adapter: 'fleet_ping_history', aggregation_type: 'min_max', authoritative_source: 'FleetPingSupervisor -> ground_unattended_ping_summaries and Fleet Ping raw', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'ping_loss', label: 'Ping 丢包率', aliases: ['heartbeat_loss', 'loss_percent'], unit: '%', category: 'Ping / Heartbeat', kind: 'continuous', source_id: COMMON_PING_SOURCE, data_adapter: 'fleet_ping_history', aggregation_type: 'min_max', authoritative_source: 'FleetPingSupervisor -> ground_unattended_ping_summaries and Fleet Ping raw', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'quick_ping_rtt', label: 'Quick Ping RTT', aliases: ['kuaiping_rtt', 'quick_ping.rtt_ms'], unit: 'ms', category: 'Quick Ping / kuaiping', kind: 'continuous', source_id: QUICK_PING_SOURCE, data_adapter: 'quick_ping_samples', aggregation_type: 'min_max', authoritative_source: 'QuickPingService.query_samples -> quick_ping/*.ndjson sample.rtt_ms', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'quick_ping_loss', label: 'Quick Ping 丢包率', aliases: ['kuaiping_loss', 'quick_ping.loss_rate_percent'], unit: '%', category: 'Quick Ping / kuaiping', kind: 'continuous', source_id: QUICK_PING_SOURCE, data_adapter: 'quick_ping_samples', aggregation_type: 'min_max', authoritative_source: 'QuickPingService.query_samples -> sample.ok / point_values loss_percent', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'mesh_state', label: 'MESH 状态', unit: '状态', category: 'MESH', kind: 'state', source_id: 'ground.mesh_state', data_adapter: 'synthetic_events', aggregation_type: 'latest', authoritative_source: 'ground_unattended_wmesh_events', timestamp_semantics: 'event_time' }),
  ],
  mesh: [
    defineMetric({ key: 'rssi', label: 'RSSI', unit: 'dBm', category: '射频质量', kind: 'continuous', source_id: 'mesh.history', data_adapter: 'mesh_history', aggregation_type: 'min_max', authoritative_source: 'Mesh parsed history', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'cpu', label: 'CPU', unit: '%', category: '设备资源', kind: 'continuous', source_id: 'mesh.history', data_adapter: 'mesh_history', aggregation_type: 'min_max', authoritative_source: 'Mesh parsed history', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'memory', label: 'Memory', unit: '%', category: '设备资源', kind: 'continuous', source_id: 'mesh.history', data_adapter: 'mesh_history', aggregation_type: 'min_max', authoritative_source: 'Mesh parsed history', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'tx_busy', label: 'TxBusy', unit: '%', category: '空口负载', kind: 'continuous', source_id: 'mesh.history', data_adapter: 'mesh_history', aggregation_type: 'min_max', authoritative_source: 'Mesh parsed history', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'rx_busy', label: 'RxBusy', unit: '%', category: '空口负载', kind: 'continuous', source_id: 'mesh.history', data_adapter: 'mesh_history', aggregation_type: 'min_max', authoritative_source: 'Mesh parsed history', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'rate', label: 'Rate', unit: 'Mbps', category: '链路速率', kind: 'continuous', source_id: 'mesh.history', data_adapter: 'mesh_history', aggregation_type: 'min_max', authoritative_source: 'Mesh parsed history', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'noise', label: 'Noise', unit: 'dBm', category: '射频质量', kind: 'continuous', source_id: 'mesh.history', data_adapter: 'mesh_history', aggregation_type: 'min_max', authoritative_source: 'Mesh parsed history', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'tx_des_free_cnt', label: 'TxDesFreeCnt', unit: 'count', category: 'Counter', kind: 'continuous', source_id: 'mesh.history', data_adapter: 'mesh_history', aggregation_type: 'min_max', authoritative_source: 'Mesh parsed history', timestamp_semantics: 'sample_time' }),
  ],
  'online-mr': [
    defineMetric({ key: 'rssi', label: '主链路 RSSI', unit: 'dBm', category: '信号质量', kind: 'continuous', source_id: 'online-mr.history', data_adapter: 'online_mr_history', aggregation_type: 'min_max', authoritative_source: 'OnlineMrDiagnosisRepository session history', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'ping_rtt', label: 'Ping RTT', unit: 'ms', category: 'RTT / 丢包', kind: 'continuous', source_id: 'online-mr.fping', data_adapter: 'online_mr_history', aggregation_type: 'min_max', authoritative_source: 'Online MR fping_samples', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'ping_loss', label: 'Ping 丢包率', unit: '%', category: 'RTT / 丢包', kind: 'continuous', source_id: 'online-mr.fping', data_adapter: 'online_mr_history', aggregation_type: 'min_max', authoritative_source: 'Online MR fping_samples', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'throughput', label: '吞吐率', unit: 'Mbps', category: '业务流量', kind: 'continuous', source_id: 'online-mr.history', data_adapter: 'online_mr_history', aggregation_type: 'min_max', authoritative_source: 'OnlineMrDiagnosisRepository session history', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'tx_busy', label: 'TxBusy', unit: '%', category: '信道负载', kind: 'continuous', source_id: 'online-mr.history', data_adapter: 'online_mr_history', aggregation_type: 'min_max', authoritative_source: 'OnlineMrDiagnosisRepository session history', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'mr_online', label: 'MR 在线', unit: '状态', category: '采集状态', kind: 'state', source_id: 'online-mr.state', data_adapter: 'online_mr_history', aggregation_type: 'latest', authoritative_source: 'Online MR session state', timestamp_semantics: 'event_time' }),
  ],
  'mr-archive': [
    defineMetric({ key: 'rssi', label: 'RSSI', unit: 'dBm', category: '信号质量', kind: 'continuous', source_id: 'mr-archive.history', data_adapter: 'archive_history', aggregation_type: 'min_max', authoritative_source: 'Online MR archive parsed history', timestamp_semantics: 'archive_time' }),
    defineMetric({ key: 'ping_rtt', label: 'Ping RTT', unit: 'ms', category: 'RTT / 丢包', kind: 'continuous', source_id: 'mr-archive.fping', data_adapter: 'archive_history', aggregation_type: 'min_max', authoritative_source: 'Online MR archive fping_samples', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'ping_loss', label: 'Ping 丢包率', unit: '%', category: 'RTT / 丢包', kind: 'continuous', source_id: 'mr-archive.fping', data_adapter: 'archive_history', aggregation_type: 'min_max', authoritative_source: 'Online MR archive fping_samples', timestamp_semantics: 'sample_time' }),
    defineMetric({ key: 'throughput', label: '吞吐率', unit: 'Mbps', category: '业务流量', kind: 'continuous', source_id: 'mr-archive.history', data_adapter: 'archive_history', aggregation_type: 'min_max', authoritative_source: 'Online MR archive parsed history', timestamp_semantics: 'archive_time' }),
    defineMetric({ key: 'session_state', label: 'Session 状态', unit: '状态', category: 'Session', kind: 'state', source_id: 'mr-archive.session', data_adapter: 'archive_history', aggregation_type: 'latest', authoritative_source: 'Online MR session manifest', timestamp_semantics: 'archive_time' }),
  ],
}

interface CacheEntry {
  result: HistoryV2Result
  points: number
}

class BoundedHistoryCache {
  private readonly entries = new Map<string, CacheEntry>()
  private pointCount = 0

  get(key: string): HistoryV2Result | undefined {
    const entry = this.entries.get(key)
    if (!entry) return undefined
    this.entries.delete(key)
    this.entries.set(key, entry)
    return {
      ...entry.result,
      points: entry.result.points.map((point) => ({ ...point })),
      events: entry.result.events.map((event) => ({ ...event, details: event.details ? { ...event.details } : undefined })),
      cache: 'hit',
    }
  }

  set(key: string, result: HistoryV2Result): void {
    const points = result.points.length
    const previous = this.entries.get(key)
    if (previous) this.pointCount -= previous.points
    this.entries.delete(key)
    this.entries.set(key, { result, points })
    this.pointCount += points
    while (this.entries.size > MAX_CACHE_ENTRIES || this.pointCount > MAX_CACHE_POINTS) {
      const oldestKey = this.entries.keys().next().value
      if (!oldestKey) break
      const oldest = this.entries.get(oldestKey)
      if (oldest) this.pointCount -= oldest.points
      this.entries.delete(oldestKey)
    }
  }

  clear(): void {
    this.entries.clear()
    this.pointCount = 0
  }
}

const cache = new BoundedHistoryCache()

export function clearHistoryV2Cache(): void {
  cache.clear()
}

export function resolveHistoryV2MetricId(domain: HistoryV2Domain, value: string): string | null {
  const token = value.trim()
  if (!token) return null
  return HISTORY_V2_METRICS[domain].find((metric) => metric.key === token || metric.aliases.includes(token))?.key || null
}

export function canonicalizeHistoryV2Metrics(domain: HistoryV2Domain, values: readonly string[]): string[] {
  return [...new Set(values.map((value) => resolveHistoryV2MetricId(domain, value)).filter((value): value is string => Boolean(value)))]
}

export function historyV2ResolutionForViewport(startTime: string, endTime: string): HistoryV2Resolution {
  const span = Date.parse(endTime) - Date.parse(startTime)
  if (!Number.isFinite(span) || span <= 0) return '1m'
  if (span <= 60 * 60_000) return 'raw'
  if (span <= 24 * 60 * 60_000) return '1m'
  if (span <= 7 * 24 * 60 * 60_000) return '5m'
  return '1h'
}

export function defaultHistoryV2Query(domain: HistoryV2Domain): HistoryV2Query {
  return {
    source_id: `${domain}-fixture`,
    site_id: 'site-fixture',
    mr_id: 'MR-01',
    session_id: domain === 'mr-archive' ? 'session-fixture-01' : undefined,
    metric: HISTORY_V2_METRICS[domain].slice(0, domain === 'mesh' ? 4 : 3).map((metric) => metric.key),
    start_time: DEFAULT_START,
    end_time: DEFAULT_END,
    resolution: domain === 'mr-archive' ? '5m' : '1m',
    limit: 4_000,
  }
}

export class SyntheticHistoryDataAdapter implements HistoryV2Adapter {
  constructor(public readonly domain: HistoryV2Domain) {}

  async query(query: HistoryV2Query, signal?: AbortSignal): Promise<HistoryV2Result> {
    if (signal?.aborted) throw new DOMException('History V2 query cancelled', 'AbortError')
    const normalized = normalizeQuery(this.domain, query)
    const key = JSON.stringify([
      this.domain,
      normalized.site_id,
      normalized.data_root_scope || 'unscoped-data-root',
      normalized.source_revision || 'unversioned-source',
      normalized.query_scope || 'default-query-scope',
      normalized,
    ])
    const cached = cache.get(key)
    if (cached) return cached
    const result = generateResult(this.domain, normalized, signal)
    await Promise.resolve()
    if (signal?.aborted) throw new DOMException('History V2 query cancelled', 'AbortError')
    cache.set(key, result)
    return { ...result, cache: 'miss' }
  }
}

export class GroundDataAdapter extends SyntheticHistoryDataAdapter {
  constructor() { super('ground') }
}

export class ArchiveGroundDataAdapter implements HistoryV2Adapter {
  readonly domain: HistoryV2Domain = 'ground'

  async query(query: HistoryV2Query, signal?: AbortSignal): Promise<HistoryV2Result> {
    if (signal?.aborted) throw new DOMException('History V2 query cancelled', 'AbortError')
    const clockEvidence = query.archive_clock_evidence === true
    if (clockEvidence && (!query.site_id || query.target_ip)) throw new Error('时间证据仅支持已指定局点的归档总览')
    const segments = splitHistoryQuery(query.start_time, query.end_time)
    const segmentLimit = Math.max(100, Math.ceil(query.limit / segments.length))
    const results: HistoryV2Result[] = []
    for (const segment of segments) {
      if (signal?.aborted) throw new DOMException('History V2 query cancelled', 'AbortError')
      const params = new URLSearchParams({
        mr_id: query.mr_id || '',
        start_time: segment.start_time,
        end_time: segment.end_time,
        resolution: query.resolution,
        limit: String(segmentLimit),
      })
      if (clockEvidence && query.site_id) {
        params.set('archive_clock_evidence', 'true')
        params.set('expected_site_id', query.site_id)
      }
      if (query.target_ip) {
        if (!query.site_id) throw new Error('未选择局点，无法按目标 IP 查询')
        params.set('target_ip', query.target_ip)
        params.set('expected_site_id', query.site_id)
      }
      for (const metric of canonicalizeHistoryV2Metrics('ground', query.metric || [])) params.append('metric', metric)
      const result = await apiRequest<HistoryV2Result>(
        `/api/rail-transit/ground-unattended/history-v2/archive?${params.toString()}`,
        { signal, queryTimeoutMs: 60_000, ...(clockEvidence ? { cache: 'no-store' } : {}) },
      )
      if (signal?.aborted) throw new DOMException('History V2 query cancelled', 'AbortError')
      if (query.target_ip && (result.query.target_ip !== query.target_ip || result.query.site_id !== query.site_id)) {
        throw new Error('归档未确认所选局点和目标 IP，未显示未筛选的数据')
      }
      // Check actual response before merging: merge retains the requested query.
      if (clockEvidence && (result.domain !== 'ground' || result.source_mode !== 'archive-read-only' ||
        result.query?.site_id !== query.site_id || result.query.target_ip ||
        result.query.archive_clock_evidence !== true || result.query.mr_id !== (query.mr_id || ''))) {
        throw new Error('归档未确认本次局点、MR 范围或时间证据，未显示证据；可退出重试')
      }
      results.push(result)
    }
    const merged = mergeHistoryQuerySegments(query, results)
    if (clockEvidence) merged.verifiedOverviewSite = query.site_id
    return merged
  }
}

interface HistoryQuerySegment {
  start_time: string
  end_time: string
}

function splitHistoryQuery(startTime: string, endTime: string): HistoryQuerySegment[] {
  const start = Date.parse(startTime)
  const end = Date.parse(endTime)
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) {
    return [{ start_time: startTime, end_time: endTime }]
  }
  const span = end - start
  // Keep interactive ranges finely bounded, but avoid multiplying HTTP
  // round-trips for week/month views. Long ranges use at most one request/day.
  const preferredSize = span <= HISTORY_QUERY_SEGMENT_MS
    ? HISTORY_QUERY_SHORT_SEGMENT_MS
    : HISTORY_QUERY_SEGMENT_MS
  const segmentSize = Math.max(preferredSize, Math.ceil(span / HISTORY_QUERY_MAX_SEGMENTS))
  const segments: HistoryQuerySegment[] = []
  let cursor = start
  while (cursor < end) {
    const next = Math.min(end, cursor + segmentSize)
    segments.push({
      start_time: segments.length === 0 ? startTime : new Date(cursor).toISOString(),
      end_time: next === end ? endTime : new Date(next).toISOString(),
    })
    cursor = next
  }
  return segments.length ? segments : [{ start_time: startTime, end_time: endTime }]
}

function mergeHistoryQuerySegments(query: HistoryV2Query, results: HistoryV2Result[]): HistoryV2Result {
  const pointByIdentity = new Map<string, HistoryV2Point>()
  const eventById = new Map<string, HistoryV2Event>()
  for (const result of results) {
    for (const point of result.points) {
      const identity = JSON.stringify([
        point.source_id, point.metric, point.timestamp, point.aggregation_type,
        point.raw_ref || '', point.value, point.state,
      ])
      if (!pointByIdentity.has(identity)) pointByIdentity.set(identity, point)
    }
    for (const event of result.events) {
      if (!eventById.has(event.event_id)) eventById.set(event.event_id, event)
    }
  }
  const mergedPoints = [...pointByIdentity.values()].sort((left, right) =>
    left.timestamp.localeCompare(right.timestamp)
      || left.metric.localeCompare(right.metric)
      || left.aggregation_type.localeCompare(right.aggregation_type),
  )
  const points = downsampleHistoryV2Points(mergedPoints, query.limit)
  const mergedEvents = [...eventById.values()].sort((left, right) =>
    left.timestamp.localeCompare(right.timestamp) || left.event_id.localeCompare(right.event_id),
  )
  const eventLimit = Math.min(1_000, Math.max(100, query.limit))
  const first = results[0]
  return {
    domain: 'ground',
    query,
    points,
    events: mergedEvents.slice(0, eventLimit),
    ...(query.archive_clock_evidence && (mergedEvents.length > eventLimit
      || results.some(result => result.events_truncated === true)) ? { events_truncated: true } : {}),
    full_start_time: first?.full_start_time || query.start_time,
    full_end_time: first?.full_end_time || query.end_time,
    // Ground archive is split by time at this layer; its endpoint has no cursor contract.
    next_cursor: null,
    truncated: results.some((result) => result.truncated)
      || mergedPoints.length > points.length
      || mergedEvents.length > eventLimit,
    cache: results.length > 0 && results.every((result) => result.cache === 'hit') ? 'hit' : 'miss',
    source_mode: first?.source_mode || 'archive-read-only',
  }
}

interface AcMeshArchiveLinkPage {
  site_id?: string
  items: Array<{ id: number; snapshot_id?: number; session_id?: string; train_id?: string; ac_time: string; status: string; rssi: number | null; raw_reference: string }>
  total: number
  next_cursor: string | null
}

export class ArchiveMeshDataAdapter implements HistoryV2Adapter {
  readonly domain: HistoryV2Domain = 'mesh'

  async query(query: HistoryV2Query, signal?: AbortSignal): Promise<HistoryV2Result> {
    if (signal?.aborted) throw new DOMException('History V2 query cancelled', 'AbortError')
    const limit = Math.max(1, Math.min(10_000, Math.floor(query.limit || 1)))
    const items: Array<AcMeshArchiveLinkPage['items'][number] & { verifiedSite?: string }> = []
    let cursor = ''
    let nextCursor: string | null = null
    let total = 0
    do {
      if (signal?.aborted) throw new DOMException('History V2 query cancelled', 'AbortError')
      const remaining = limit - items.length
      const params = new URLSearchParams({
        start_time: archiveSqlTime(query.start_time),
        end_time: archiveSqlTime(query.end_time),
        page: '1',
        page_size: String(Math.min(200, remaining)),
      })
      if (cursor) params.set('cursor', cursor)
      const page = await apiRequest<AcMeshArchiveLinkPage>(
        `/api/ac-management/mesh-links/archive/links?${params.toString()}`,
        { signal, queryTimeoutMs: 60_000 },
      )
      if (signal?.aborted) throw new DOMException('History V2 query cancelled', 'AbortError')
      if (page.site_id && page.site_id !== query.site_id) throw new Error('AC 链路归档局点已切换，请重新查询')
      items.push(...page.items.slice(0, remaining).map(item => ({...item, verifiedSite: page.site_id || undefined})))
      total = page.total
      nextCursor = items.length < total ? page.next_cursor : null
      if (!nextCursor || page.items.length === 0 || nextCursor === cursor) break
      cursor = nextCursor
    } while (items.length < limit)

    const points: HistoryV2Point[] = items.filter((item) => item.rssi !== null).map((item) => ({
      timestamp: item.ac_time.replace(' ', 'T') + '+08:00', metric: 'rssi', value: item.rssi, unit: 'dBm',
      source_id: `${query.site_id || 'unknown-site'}.ac_mesh_link_archive`, data_quality: 'raw', aggregation_type: 'raw', raw_ref: `${item.raw_reference}#link=${item.id}`,
    }))
    const eventItems = items.filter((item) => item.status && item.status.toLowerCase() !== 'forwarding')
    const events: HistoryV2Event[] = eventItems.slice(0, 1_000).map((item) => ({
      event_id: `ac-mesh-link-${item.id}`, timestamp: item.ac_time.replace(' ', 'T') + '+08:00', event_type: 'mesh_link_status', metric_id: 'rssi',
      label: `Mesh-Link ${item.status}`, severity: item.status.toLowerCase() === 'blocking' ? 'warning' : 'info', source_id: `${query.site_id || 'unknown-site'}.ac_mesh_link_archive`,
      time_semantic: 'sample_time', raw_ref: `${item.raw_reference}#link=${item.id}`, details: { status: item.status, link_id: item.id,
        ...(item.verifiedSite && item.session_id && Number.isSafeInteger(item.snapshot_id) ? {
          archive_site: item.verifiedSite, session_id: item.session_id, snapshot_id: item.snapshot_id!,
          observed_train_id: item.train_id || '', ac_time_as_stored: item.ac_time,
        } : {}),
      },
    }))
    return {
      domain: this.domain, query, points, events, full_start_time: query.start_time, full_end_time: query.end_time,
      next_cursor: nextCursor, truncated: Boolean(nextCursor) || eventItems.length > events.length,
      cache: 'miss', source_mode: 'archive-read-only',
      source_status: 'AC Mesh-Link 归档：时间按 AC 原样钟值以 UTC+08:00 展示，未经跨源校准。与 MR、Syslog 或 Ping 的时间接近，不表示事件已对齐，也不能据此判断切换或丢包原因。',
    }
  }
}

export interface ActiveHistoryV2Request {
  signal: AbortSignal
  isCurrent(): boolean
}

export class LatestHistoryV2Request {
  private activeController: AbortController | null = null

  begin(): ActiveHistoryV2Request {
    this.cancel()
    const controller = new AbortController()
    this.activeController = controller
    return {
      signal: controller.signal,
      isCurrent: () => this.activeController === controller && !controller.signal.aborted,
    }
  }

  cancel(): void {
    this.activeController?.abort()
    this.activeController = null
  }
}

export class MeshDataAdapter extends SyntheticHistoryDataAdapter {
  constructor() { super('mesh') }
}

export class OnlineMrDataAdapter extends SyntheticHistoryDataAdapter {
  constructor() { super('online-mr') }

  override async query(query: HistoryV2Query, signal?: AbortSignal): Promise<HistoryV2Result> {
    return queryOnlineMrSessionHistory('online-mr', query, signal, true)
  }
}

export class MrArchiveDataAdapter implements HistoryV2Adapter {
  readonly domain: HistoryV2Domain = 'mr-archive'

  query(query: HistoryV2Query, signal?: AbortSignal): Promise<HistoryV2Result> {
    return queryOnlineMrSessionHistory('mr-archive', query, signal, false)
  }
}

export function createHistoryV2Adapter(domain: HistoryV2Domain, sourceMode: HistoryV2SourceSelection = 'synthetic'): HistoryV2Adapter {
  if (domain === 'syslog') return syslogHistoryAdapter
  if (domain === 'ground' && sourceMode === 'fleet') return fleetPingHistoryAdapter
  if (domain === 'ground' && sourceMode === 'business') return quickPingHistoryAdapter
  if (domain === 'ground' && sourceMode === 'imported-v1') return importedV1QuickPingHistoryAdapter
  if (domain === 'mesh' && sourceMode === 'business') {
    if (import.meta.env.MODE !== 'v2-product') return meshSessionHistoryAdapter
    throw new Error('NetConsole V2 产品使用原生 MESH 历史回放')
  }
  if (domain === 'ground' && sourceMode === 'archive') return new ArchiveGroundDataAdapter()
  if (domain === 'mesh' && sourceMode === 'archive') return new ArchiveMeshDataAdapter()
  if (domain === 'ground') return new GroundDataAdapter()
  if (domain === 'mesh') return new MeshDataAdapter()
  if (domain === 'online-mr') return new OnlineMrDataAdapter()
  return new MrArchiveDataAdapter()
}

const ONLINE_MR_METRIC_TYPES: Record<string, string> = {
  rssi: 'rssi',
  ping_rtt: 'ping_rtt',
  ping_loss: 'ping_loss',
  tx_busy: 'tx_busy',
  throughput: 'iperf_bitrate',
}

function explicitMrSwitchInstant(value: string | null): string | undefined {
  if (!value) return undefined
  const clock = value.trim()
  const date = /^([1-9]\d{3})-(\d{2})-(\d{2})[T ](?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})$/i.exec(clock)
  if (!date || /-00:?00$/.test(clock)) return undefined
  const year = Number(date[1])
  const month = Number(date[2])
  const day = Number(date[3])
  const calendar = new Date(Date.UTC(year, month - 1, day))
  if (calendar.getUTCMonth() !== month - 1 || calendar.getUTCDate() !== day) return undefined
  const timestamp = Date.parse(clock.replace(' ', 'T'))
  return Number.isFinite(timestamp) ? new Date(timestamp).toISOString() : undefined
}

async function queryOnlineMrSessionHistory(
  domain: 'online-mr' | 'mr-archive',
  query: HistoryV2Query,
  signal: AbortSignal | undefined,
  useCurrentSession: boolean,
): Promise<HistoryV2Result> {
  if (signal?.aborted) throw new DOMException('History V2 query cancelled', 'AbortError')
  const session = query.session_id
    ? await getOnlineMrSession(query.session_id, signal)
    : useCurrentSession ? await getCurrentOnlineMrSession(signal) : null
  if (signal?.aborted) throw new DOMException('History V2 query cancelled', 'AbortError')
  if (session && query.site_id && session.site_id !== query.site_id) {
    if (domain === 'mr-archive') throw new Error('所选 MR 会话不属于当前局点')
    return {
      domain, query, points: [], events: [], full_start_time: query.start_time, full_end_time: query.end_time,
      next_cursor: null, truncated: false, cache: 'miss', source_mode: 'archive-read-only',
    }
  }
  if (!session) {
    if (domain === 'mr-archive') throw new Error('请选择一个车载 MR 归档会话')
    return {
      domain, query, points: [], events: [], full_start_time: query.start_time, full_end_time: query.end_time,
      next_cursor: null, truncated: false, cache: 'miss', source_mode: 'archive-read-only',
    }
  }

  const metricIds = canonicalizeHistoryV2Metrics(domain, query.metric || [])
  const apiMetricTypes = [...new Set(metricIds.map((metric) => ONLINE_MR_METRIC_TYPES[metric]).filter(Boolean))]
  const spanSeconds = Math.max(1, (Date.parse(query.end_time) - Date.parse(query.start_time)) / 1_000)
  const bucketSeconds = Math.max(1, Math.ceil(spanSeconds / Math.max(1, query.limit)))
  const [metricSeries, timeline] = await Promise.all([
    apiMetricTypes.length ? queryOnlineMrTimelineMetrics(session.session_id, apiMetricTypes, {
      startTime: query.start_time, endTime: query.end_time, limit: query.limit,
      downsample: query.resolution === 'raw' ? 'NONE' : 'MIN_MAX', bucketSeconds, signal,
    }) : Promise.resolve([]),
    queryOnlineMrTimeline(session.session_id, 1_000, 0, signal),
  ])
  if (signal?.aborted) throw new DOMException('History V2 query cancelled', 'AbortError')

  const sourceId = `online-mr.session.${session.session_id}`
  const points: HistoryV2Point[] = metricSeries.flatMap((series) => {
    const metric = Object.entries(ONLINE_MR_METRIC_TYPES).find(([, apiMetric]) => apiMetric === series.metric_type)?.[0]
    if (!metric || !metricIds.includes(metric)) return []
    return series.points.flatMap((point) => {
      const timestamp = point.normalized_timestamp || point.timestamp
      if (!timestamp || !Number.isFinite(Date.parse(timestamp))) return []
      return [{
        timestamp: new Date(timestamp).toISOString(), metric, value: point.value, unit: series.unit, source_id: sourceId,
        data_quality: point.value === null ? 'gap' as const : 'raw' as const, aggregation_type: 'raw' as const,
        raw_ref: `${session.session_path_reference}#${series.metric_type}:${series.series_key}:${timestamp}`,
      }]
    })
  }).sort((left, right) => left.timestamp.localeCompare(right.timestamp) || left.metric.localeCompare(right.metric))

  const start = Date.parse(query.start_time)
  const end = Date.parse(query.end_time)
  const unplacedSwitchEvents: NonNullable<HistoryV2Result['unplaced_switch_events']> = []
  const events: HistoryV2Event[] = timeline.flatMap((event) => {
    const switchEvidence = event.source === 'switch_history' || event.source === 'switch_realtime'
    const archiveInstant = switchEvidence ? explicitMrSwitchInstant(event.local_time) : undefined
    const deviceInstant = switchEvidence ? explicitMrSwitchInstant(event.device_time) : undefined
    const clockDisagreement = archiveInstant && deviceInstant && archiveInstant !== deviceInstant
    const timestampValue = switchEvidence
      ? clockDisagreement ? undefined : archiveInstant || deviceInstant
      : event.local_time || event.device_time
    const rawRef = session.session_path_reference + '#event=' + event.event_id
    if (!timestampValue) {
      if (switchEvidence) unplacedSwitchEvents.push({
        event_id: event.event_id, label: event.title || event.event_type,
        local_time: event.local_time, device_time: event.device_time, raw_ref: rawRef,
        reason: clockDisagreement ? 'clock_disagreement' : 'offset_unverified',
      })
      return []
    }
    const timestamp = new Date(timestampValue).getTime()
    if (!Number.isFinite(timestamp) || timestamp < start || timestamp > end) return []
    const severity = event.severity?.toLowerCase()
    return [{
      event_id: event.event_id, timestamp: new Date(timestamp).toISOString(), event_type: event.event_type,
      label: event.title || event.event_type,
      severity: severity === 'error' || severity === 'critical' ? 'error' as const : severity === 'warning' || severity === 'warn' ? 'warning' as const : 'info' as const,
      source_id: sourceId,
      time_semantic: switchEvidence || !event.local_time ? 'event_time' as const : 'receive_time' as const,
      raw_ref: rawRef,
      details: {
        source: event.source, session_id: session.session_id,
        ...(switchEvidence ? { archive_timestamp: event.local_time || '', device_timestamp: event.device_time || '' } : {}),
      },
    }]
  }).sort((left, right) => left.timestamp.localeCompare(right.timestamp))

  const context = session.historical_engineering_context || session.current_engineering_context
  return {
    domain, query: { ...query, session_id: session.session_id, source_id: sourceId, site_id: session.site_id },
    points, events,
    ...(unplacedSwitchEvents.length ? { unplaced_switch_events: unplacedSwitchEvents } : {}),
    full_start_time: session.started_at || query.start_time,
    full_end_time: domain === 'online-mr' ? query.end_time : session.latest_metric_time || session.stopped_at || query.end_time, next_cursor: null,
    truncated: metricSeries.some((series) => series.points.length >= query.limit) || timeline.length >= 1_000,
    cache: 'miss', source_mode: 'archive-read-only',
    business_context: {
      site_id: session.site_id, session_id: session.session_id, device_id: session.device_id,
      device_name: session.device_name, mr_name: session.mr_name,
      ...(context?.line_id ? { line_id: context.line_id } : {}),
      ...(context?.line_name ? { line_name: context.line_name } : {}),
      ...(context?.station_id ? { station_id: context.station_id } : {}),
      ...(context?.station_name ? { station_name: context.station_name } : {}),
      ...(context?.section_ids?.length ? { section_ids: context.section_ids } : {}),
      ...(context?.role ? { device_role: context.role } : {}),
      ...(context?.affiliation_status ? { affiliation_status: context.affiliation_status } : {}),
      context_source: session.historical_engineering_context ? 'historical' : session.current_engineering_context ? 'current' : 'unavailable',
    },
  }
}

function archiveSqlTime(value: string): string {
  return value.replace('T', ' ').replace(/\.\d{3}Z$/, '').replace(/Z$/, '')
}

function normalizeQuery(domain: HistoryV2Domain, query: HistoryV2Query): HistoryV2Query {
  const start = new Date(query.start_time)
  const end = new Date(query.end_time)
  const safeStart = Number.isFinite(start.getTime()) ? start : new Date(DEFAULT_START)
  const safeEnd = Number.isFinite(end.getTime()) && end > safeStart ? end : new Date(DEFAULT_END)
  return {
    ...query,
    source_id: query.source_id || `${domain}-fixture`,
    site_id: query.site_id || 'site-fixture',
    metric: query.metric === undefined
      ? HISTORY_V2_METRICS[domain].slice(0, 3).map((item) => item.key)
      : canonicalizeHistoryV2Metrics(domain, query.metric),
    start_time: safeStart.toISOString(),
    end_time: safeEnd.toISOString(),
    limit: Math.max(1, Math.min(10_000, Math.floor(query.limit || 4_000))),
  }
}

function generateResult(domain: HistoryV2Domain, query: HistoryV2Query, signal?: AbortSignal): HistoryV2Result {
  const metrics = new Map(HISTORY_V2_METRICS[domain].map((item) => [item.key, item]))
  const selected = (query.metric || []).map((metric) => metrics.get(metric)).filter((metric): metric is HistoryV2MetricDefinition => Boolean(metric))
  const start = new Date(query.start_time).getTime()
  const end = new Date(query.end_time).getTime()
  const step = resolutionStep(query.resolution)
  const allPoints: HistoryV2Point[] = []
  for (let timestamp = start, index = 0; timestamp <= end; timestamp += step, index += 1) {
    if (signal?.aborted) throw new DOMException('History V2 query cancelled', 'AbortError')
    for (const definition of selected) {
      const metric = definition.key
      const missing = (index + metric.length) % 37 === 0
      allPoints.push({
        timestamp: new Date(timestamp).toISOString(),
        metric,
        value: missing ? null : syntheticValue(domain, metric, index),
        unit: definition.unit,
        source_id: definition.source_id,
        data_quality: missing ? 'gap' : query.resolution === 'raw' ? 'raw' : 'downsampled',
        aggregation_type: query.resolution === 'raw' ? 'raw' : definition.aggregation_type,
        raw_ref: `fixture://${definition.source_id}/${metric}/${timestamp}`,
      })
    }
  }
  const points = downsampleHistoryV2Points(allPoints, query.limit)
  const events = createEvents(domain, start, end)
  return {
    domain,
    query,
    points,
    events,
    full_start_time: query.start_time,
    full_end_time: query.end_time,
    next_cursor: points.length >= query.limit ? `${points.length}` : null,
    truncated: points.length >= query.limit,
    cache: 'miss',
    source_mode: 'synthetic-isolated',
  }
}

function resolutionStep(resolution: HistoryV2Resolution): number {
  if (resolution === 'raw') return 15_000
  if (resolution === '1m') return 60_000
  if (resolution === '5m') return 300_000
  return 3_600_000
}

function syntheticValue(domain: HistoryV2Domain, metric: string, index: number): number {
  const phase = index / 7
  if (metric === 'rssi') return -58 - Math.round(Math.sin(phase) * 12) - (index % 83 === 0 ? 22 : 0)
  if (metric === 'noise') return -96 + Math.round(Math.sin(phase / 2) * 5)
  if (metric === 'cpu' || metric === 'memory' || metric === 'tx_busy' || metric === 'rx_busy') return Math.max(0, Math.min(100, 35 + Math.sin(phase) * 25 + (index % 83 === 0 ? 35 : 0)))
  if (metric === 'ping_loss' || metric === 'quick_ping_loss') return index % 29 === 0 ? 18 : index % 11 === 0 ? 1.5 : 0
  if (metric === 'ping_rtt' || metric === 'quick_ping_rtt') return 12 + Math.abs(Math.sin(phase)) * 18 + (index % 29 === 0 ? 70 : 0)
  if (metric === 'throughput' || metric === 'rate') return Math.max(0, 80 + Math.sin(phase / 2) * 35 - (index % 83 === 0 ? 65 : 0))
  if (metric === 'tx_des_free_cnt') return Math.max(0, Math.round(800 - Math.abs(Math.sin(phase)) * 260))
  if (metric === 'mr_online' || metric === 'mesh_state' || metric === 'session_state') return index % 83 === 0 ? 0 : 1
  return domain === 'mesh' ? index : 0
}

export function downsampleHistoryV2Points(points: HistoryV2Point[], limit: number): HistoryV2Point[] {
  if (points.length <= limit) return points
  const groups = new Map<string, HistoryV2Point[]>()
  for (const point of points) groups.set(point.metric, [...(groups.get(point.metric) || []), point])
  const metricBudget = Math.max(1, Math.floor(limit / Math.max(1, groups.size)))
  const result: HistoryV2Point[] = []
  for (const metricPoints of groups.values()) {
    const hasExplicitState = metricPoints.some((point) => point.state != null)
    const bucketCount = Math.max(1, Math.floor(metricBudget / (hasExplicitState ? 6 : 4)))
    const bucketSize = Math.max(1, Math.ceil(metricPoints.length / bucketCount))
    for (let cursor = 0; cursor < metricPoints.length; cursor += bucketSize) {
      const bucket = metricPoints.slice(cursor, cursor + bucketSize)
      const bucketValid = bucket.filter((point) => point.value !== null)
      const first = bucket[0]
      const last = bucket[bucket.length - 1]
      const min = bucketValid.reduce((left, right) => (left.value! <= right.value! ? left : right), bucketValid[0] || first)
      const max = bucketValid.reduce((left, right) => (left.value! >= right.value! ? left : right), bucketValid[0] || first)
      if (hasExplicitState) {
        const unknown = bucket.find((point) => point.state === 'UNKNOWN')
        const gap = bucket.find((point) => point.state === 'GAP')
        const representatives = new Set([unknown, gap, first, min, max, last].filter(Boolean))
        const selected = new Set([...representatives].slice(0, metricBudget))
        result.push(...bucket.filter((point) => selected.has(point)))
        continue
      }
      const selected = metricBudget >= 4
        ? [[first, 'first'], [min, 'min_max'], [max, 'min_max'], [last, 'latest']] as const
        : metricBudget === 3
          ? [[first, 'first'], [min, 'min_max'], [max, 'min_max']] as const
          : metricBudget === 2
            ? [[min, 'min_max'], [max, 'min_max']] as const
            : [[max, 'min_max']] as const
      for (const [point, aggregationType] of selected) {
        if (!point) continue
        if (!result.some((item) => item.metric === point.metric && item.timestamp === point.timestamp)) {
          result.push({ ...point, data_quality: point.value === null ? 'gap' : 'downsampled', aggregation_type: aggregationType })
        }
      }
    }
  }
  return result.sort((left, right) => left.timestamp.localeCompare(right.timestamp) || left.metric.localeCompare(right.metric))
}

function createEvents(domain: HistoryV2Domain, start: number, end: number): HistoryV2Event[] {
  const span = Math.max(1, end - start)
  const bindings = domain === 'ground'
    ? [
        { metric_id: 'mesh_state', source_id: 'ground.mesh_state' },
        { metric_id: 'quick_ping_loss', source_id: QUICK_PING_SOURCE },
        { metric_id: 'mr_online', source_id: 'ground.heartbeat_state' },
      ]
    : [
        { metric_id: 'ping_loss', source_id: `${domain}.fping` },
        { metric_id: 'rssi', source_id: `${domain}.history` },
        { metric_id: 'mr_online', source_id: `${domain}.history` },
      ]
  return [0.22, 0.51, 0.78].map((ratio, index) => ({
    event_id: `${domain}-event-${index + 1}`,
    timestamp: new Date(start + span * ratio).toISOString(),
    event_type: ['link_state', 'packet_loss', 'collector'][index],
    metric_id: bindings[index].metric_id,
    label: ['MESH 链路切换', 'Ping 丢包尖峰', '采集短暂缺口'][index],
    severity: index === 1 ? 'error' : 'warning',
    source_id: bindings[index].source_id,
    time_semantic: index === 2 ? 'receive_time' : 'event_time',
    raw_ref: `fixture://${domain}/events/${index + 1}`,
    details: { fixture: true, ordinal: index + 1 },
  }))
}

export function pointQualityLabel(quality: HistoryV2DataQuality): string {
  return {
    raw: '原始',
    aggregated: '聚合',
    downsampled: '降采样',
    gap: '数据缺口',
    parse_failed: '解析失败',
    archive_missing: '归档缺失',
    not_ready: '尚未就绪',
  }[quality]
}
