import { describe, expect, it, vi } from 'vitest'
import { getImportedQuickPingHistory } from '../api/v2ImportedQuickPingHistory'
import { importedV1QuickPingHistoryAdapter } from './historyV2Business'
import type { HistoryV2Query } from '../types/historyV2'

vi.mock('../api/v2ImportedQuickPingHistory', () => ({ getImportedQuickPingHistory: vi.fn() }))

const query: HistoryV2Query = {
  site_id: '1', data_root_scope: 'test-root', source_revision: 'r2', query_scope: 'ground:imported-v1',
  metric: ['quick_ping_rtt', 'quick_ping_loss'], start_time: '2026-12-17T00:00:00.000Z',
  end_time: '2026-12-18T00:00:00.000Z', resolution: 'raw', limit: 100,
}

describe('imported V1 Quick Ping adapter', () => {
  it('keeps imported aggregates out of native probe points and labels mapping conflicts', async () => {
    vi.mocked(getImportedQuickPingHistory).mockResolvedValue({
      origin: 'IMPORTED_V1', complete: true, truncated_sources: [], conflict_count: 1, events: [],
      run_totals: [{ source_run_id: 'run-total-1', run_started_at: '2026-12-17T18:39:13.948+08:00',
        run_ended_at: null, run_state: 'INTERRUPTED', raw_samples: 44_543, sent: 44_543,
        received: 34_178, lost: 10_365, rtt_sum_ms: 1_186_294.66, min_rtt_ms: 1.93,
        avg_rtt_ms: 34.71, max_rtt_ms: 930, last_sample_at: '2026-12-17T19:53:36.486+08:00',
        source_index_sha256: 'a'.repeat(64) }],
      facts: [{ fact_id: 'f1', source_run_id: 'run-1', source_device_id: 67, device_id: 741, address_id: 96,
        role: 'PRIMARY', run_started_at: '2026-12-17T18:39:21.827+08:00', run_ended_at: null, run_state: 'INTERRUPTED',
        raw_samples: 12, sent: 12, received: 10, lost: 2, rtt_sum_ms: 100, min_rtt_ms: 5, avg_rtt_ms: 10,
        max_rtt_ms: 20, last_sample_at: '2026-12-17T18:39:59.000+08:00', source_index_sha256: 'a'.repeat(64),
        mapping_status: 'CONFLICT' }],
    })
    const result = await importedV1QuickPingHistoryAdapter.query(query)
    expect(getImportedQuickPingHistory).toHaveBeenCalledWith(
      query.site_id, query.start_time, query.end_time, undefined,
    )
    expect(result.points).toEqual([])
    expect(result.imported_quick_ping_facts?.[0]?.mapping_status).toBe('CONFLICT')
    expect(result.imported_quick_ping_run_totals?.[0]?.raw_samples).toBe(44_543)
    expect(result.source_status).toContain('1 条映射')
    expect(result.source_status).toContain('没有逐包样本')
  })

  it('marks capped imported results as partial in the source status', async () => {
    vi.mocked(getImportedQuickPingHistory).mockResolvedValue({
      origin: 'IMPORTED_V1', complete: false, truncated_sources: ['events'],
      conflict_count: 0, facts: [], run_totals: [], events: [],
    })
    const result = await importedV1QuickPingHistoryAdapter.query(query)
    expect(result.page_info).toEqual({ count: 0, total: null })
    expect(result.source_status).toContain('结果已截断')
  })
})
