import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }))
vi.mock('./client', () => ({ apiRequest: mocks.apiRequest }))

import { readPersistedTaskHistory, taskHistoryOperations } from './v2PersistentTaskHistory'

afterEach(() => mocks.apiRequest.mockReset())

describe('v2 persistent task history operations', () => {
  it('accepts persisted MR switch history tasks', async () => {
    const mr = {
      task_id: 17, session_id: 18, operation: 'MR_MESH_SWITCH_HISTORY', state: 'COMPLETED',
      device_id: 11, address_id: 22, role: 'BACKUP', device_name: 'MR', current_address: '192.0.2.1',
      admitted_at_ns: '10000000000000100', completed_at_ns: '10000000000000200', outcome: 'OBSERVED', fact_count: 1,
      quick_ping_fact_evidence: null, first_probe_received_at: null, last_probe_received_at: null,
    }
    const existing = { ...mr, task_id: 15, session_id: 16, operation: 'MR_MESH_LINK' }
    mocks.apiRequest.mockResolvedValue({
      site_id: '8', launch_id: 'a'.repeat(32), next_cursor: null, unknown_time_count: 0,
      items: [mr, existing],
    })

    const result = await readPersistedTaskHistory(
      { siteId: '8', launchId: 'a'.repeat(32) },
      { operation: '', state: '', cursor: null, signal: new AbortController().signal },
    )

    expect(result.items).toEqual([mr, existing])
    expect(taskHistoryOperations.MR_MESH_SWITCH_HISTORY).toBe('MR 主链路切换记录')
  })
})
