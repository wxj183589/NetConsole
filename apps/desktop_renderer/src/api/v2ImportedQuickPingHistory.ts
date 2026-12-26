import { apiRequest } from './client'

export interface ImportedQuickPingFact {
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
}

export interface ImportedQuickPingHistoryResponse {
  origin: 'IMPORTED_V1'
  complete: boolean
  truncated_sources: Array<'facts' | 'run_totals' | 'events'>
  facts: ImportedQuickPingFact[]
  run_totals: Array<{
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
  events: Array<{ event_id: string; source_run_id: string; event_type: string; state: string; occurred_at: string }>
  conflict_count: number
}

export function getImportedQuickPingHistory(
  siteId: string,
  startTime: string,
  endTime: string,
  signal?: AbortSignal,
): Promise<ImportedQuickPingHistoryResponse> {
  const params = new URLSearchParams({ site_id: siteId, start_time: startTime, end_time: endTime })
  return apiRequest('/api/v2/integer/quick-ping/imported-history?' + params, { signal })
}
