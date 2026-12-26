import { describe, expect, it, vi } from 'vitest'
import { apiRequest } from './client'
import { getImportedQuickPingHistory } from './v2ImportedQuickPingHistory'

vi.mock('./client', () => ({ apiRequest: vi.fn() }))

describe('imported V1 Quick Ping History API', () => {
  it('binds site and time range to a separate imported-origin route', async () => {
    vi.mocked(apiRequest).mockResolvedValue({ origin: 'IMPORTED_V1', complete: true, truncated_sources: [], facts: [], run_totals: [], events: [], conflict_count: 0 })
    const signal = new AbortController().signal
    await getImportedQuickPingHistory('1', '2026-12-17T00:00:00.000Z', '2026-12-18T00:00:00.000Z', signal)
    expect(apiRequest).toHaveBeenCalledWith(
      '/api/v2/integer/quick-ping/imported-history?site_id=1&start_time=2026-12-17T00%3A00%3A00.000Z&end_time=2026-12-18T00%3A00%3A00.000Z',
      { signal },
    )
  })
})
