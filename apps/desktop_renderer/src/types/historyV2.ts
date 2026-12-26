import type { MeshLinkDetail } from './meshAnalysis'

export type HistoryV2Domain = 'ground' | 'mesh' | 'online-mr' | 'mr-archive' | 'syslog'
export type HistoryV2SourceSelection = 'business' | 'fleet' | 'synthetic' | 'archive' | 'imported-v1'

export type HistoryV2Resolution = 'raw' | '1m' | '5m' | '1h'

export type HistoryV2DataQuality =
  | 'raw'
  | 'aggregated'
  | 'downsampled'
  | 'gap'
  | 'parse_failed'
  | 'archive_missing'
  | 'not_ready'

export type HistoryV2TimeSemantic = 'event_time' | 'sample_time' | 'receive_time' | 'archive_time'

export type HistoryV2TrackKind = 'continuous' | 'state' | 'event'

export type HistoryV2State = 'ONLINE' | 'OFFLINE' | 'UNKNOWN' | 'GAP'

export type HistoryV2MetricAdapter =
  | 'fleet_ping_history'
  | 'heartbeat_state'
  | 'quick_ping_samples'
  | 'mesh_history'
  | 'online_mr_history'
  | 'archive_history'
  | 'synthetic_events'
  | 'ac_device_history'
  | 'ap_radio_history'

export type HistoryV2AggregationType = 'raw' | 'first' | 'min_max' | 'latest'

export type HistoryV2SourceMode = 'synthetic-isolated' | 'archive-read-only'

export interface HistoryV2MetricDefinition {
  key: string
  label: string
  metric_id: string
  display_name: string
  aliases: readonly string[]
  source_id: string
  data_adapter: HistoryV2MetricAdapter
  unit: string
  metric_type: HistoryV2TrackKind
  aggregation_type: HistoryV2AggregationType
  authoritative_source: string
  timestamp_semantics: HistoryV2TimeSemantic
  category: string
  kind: HistoryV2TrackKind
}

export interface HistoryV2Track {
  id: string
  metric: string
  label: string
  unit: string
  category: string
  kind: HistoryV2TrackKind
  source_id: string
  data_adapter: HistoryV2MetricAdapter
  visible: boolean
  height_px: number
  collapsed: boolean
  expanded: boolean
}

export interface HistoryV2Viewport {
  start_time: string
  end_time: string
}

export interface HistoryV2Query {
  archive_clock_evidence?: boolean
  source_id?: string
  site_id?: string
  data_root_scope?: string
  source_revision?: string
  query_scope?: string
  mr_id?: string
  session_id?: string
  target_ip?: string
  peer_ap_mac?: string
  device_uuid?: string
  ap_id?: string
  history_kind?: 'interface' | 'optical' | 'lldp' | 'radio'
  object_name?: string
  radio?: number
  query_identity?: string
  metric?: readonly string[]
  start_time: string
  end_time: string
  resolution: HistoryV2Resolution
  cursor?: string
  limit: number
}

export interface HistoryV2Point {
  archive_timestamp?: string
  timestamp: string
  metric: string
  value: number | null
  state?: HistoryV2State
  unit: string
  source_id: string
  data_quality: HistoryV2DataQuality
  aggregation_type: HistoryV2AggregationType
  raw_ref?: string
}

export interface HistoryV2Event {
  archive_timestamp?: string
  event_id: string
  timestamp: string
  event_type: string
  metric_id?: string
  label: string
  severity: 'info' | 'warning' | 'error'
  source_id: string
  time_semantic: HistoryV2TimeSemantic
  raw_ref?: string
  details?: Record<string, string | number | boolean | null>
}

export interface HistoryV2Result {
  domain: HistoryV2Domain
  query: HistoryV2Query
  points: HistoryV2Point[]
  events: HistoryV2Event[]
  /** Switch evidence returned by the source with no unambiguous timeline instant. */
  unplaced_switch_events?: Array<{
    event_id: string
    label: string
    local_time: string | null
    device_time: string | null
    reason: 'offset_unverified' | 'clock_disagreement'
    raw_ref: string
  }>
  full_start_time: string
  full_end_time: string
  next_cursor: string | null
  truncated: boolean
  events_truncated?: boolean
  cache: 'hit' | 'miss'
  source_mode: HistoryV2SourceMode
  business_context?: HistoryV2BusinessContext
  /** Only set after each Ground archive segment confirms its actual overview scope. */
  verifiedOverviewSite?: string
  source_status?: string
  page_info?: { count: number; total?: number | null }
  mesh_links?: MeshLinkDetail[]
  identity?: { id: string; label: string; role: 'AC' | 'AP'; relation_status: 'known' | 'unknown' }
  imported_quick_ping_facts?: Array<{
    fact_id: string
    source_run_id: string
    source_device_id: number
    device_id: number
    address_id: number
    role: 'PRIMARY' | 'BACKUP'
    run_started_at: string
    run_ended_at: string | null
    run_state: string
    raw_samples: number
    sent: number
    received: number
    lost: number
    rtt_sum_ms: number
    min_rtt_ms: number | null
    avg_rtt_ms: number | null
    max_rtt_ms: number | null
    last_sample_at: string | null
    source_index_sha256: string
    mapping_status: 'MATCH' | 'CONFLICT'
  }>
  imported_quick_ping_run_totals?: Array<{
    source_run_id: string
    run_started_at: string
    run_ended_at: string | null
    run_state: string
    raw_samples: number
    sent: number
    received: number
    lost: number
    rtt_sum_ms: number
    min_rtt_ms: number | null
    avg_rtt_ms: number | null
    max_rtt_ms: number | null
    last_sample_at: string | null
    source_index_sha256: string
  }>
}

export interface HistoryV2BusinessContext {
  site_id: string
  session_id?: string
  device_id?: string | number | null
  device_name?: string
  mr_name?: string
  train_id?: string
  train_no?: string
  source_id?: string
  target_ip?: string
  peer_ap_mac?: string
  line_id?: string
  line_name?: string
  station_id?: string
  station_name?: string
  section_name?: string
  controller_name?: string
  section_ids?: string[]
  device_role?: string
  affiliation_status?: string
  context_source: 'historical' | 'current' | 'unavailable'
}

export interface HistoryV2Adapter {
  readonly domain: HistoryV2Domain
  query(query: HistoryV2Query, signal?: AbortSignal): Promise<HistoryV2Result>
}
