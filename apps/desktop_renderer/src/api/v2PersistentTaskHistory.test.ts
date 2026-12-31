import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }))
vi.mock('./client', () => ({ apiRequest: mocks.apiRequest }))

import { readExactSwitchHistory, readPersistedTaskHistory, taskHistoryOperations, type PersistedTaskRow } from './v2PersistentTaskHistory'

afterEach(() => mocks.apiRequest.mockReset())

describe('v2 persistent task history operations', () => {
  it('accepts persisted MR switch history tasks', async () => {
    const mr = {
      task_id: 17, session_id: 18, operation: 'MR_MESH_SWITCH_HISTORY', state: 'COMPLETED',
      source_id: 31, generation_id: 32,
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

const scope = { siteId: '11', launchId: 'a'.repeat(32) }
const row: PersistedTaskRow = {
  task_id: '9007199254741031', session_id: '9007199254741032', operation: 'SWITCH_PORT_INVENTORY', state: 'COMPLETED',
  source_id: '9007199254741033', generation_id: '9007199254741034',
  device_id: '9007199254741021', address_id: '9007199254741022', role: 'PRIMARY', device_name: 'SW-1', current_address: '192.0.2.1',
  admitted_at_ns: '100', completed_at_ns: '101', outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: 'b'.repeat(64),
  quick_ping_fact_evidence: null, first_probe_received_at: null, last_probe_received_at: null,
}
const unconfirmedSave = { ...row, operation: 'CONFIG_SAVE_FORCE', state: 'UNCONFIRMED',
  outcome: 'UNCONFIRMED', fact_count: null, admitted_at_ns: 100, completed_at_ns: 101 } as const

it.each(['SWITCH_PORT_INVENTORY', 'SWITCH_LLDP'] as const)('reads exact %s address history across capture roles', async operation => {
  const smallTarget = operation === 'SWITCH_LLDP' ? { device_id: 21, address_id: 22 } : {}
  const first = { ...row, ...smallTarget, operation, admitted_at_ns: 100, completed_at_ns: 101 }
  const second = { ...first, task_id: 41, session_id: 42, role: 'BACKUP' }
  const page = { site_id: scope.siteId, launch_id: scope.launchId, next_cursor: 42, unknown_time_count: 0, items: [first, second] }
  const target = { deviceId: first.device_id!, addressId: first.address_id! }
  const query = { operation, state: '' as const, cursor: null, signal: new AbortController().signal, target }
  mocks.apiRequest.mockResolvedValueOnce(page)
  await expect(readPersistedTaskHistory(scope, query)).resolves.toEqual(page)
  const params = new URLSearchParams(String(mocks.apiRequest.mock.lastCall?.[0]).split('?')[1])
  expect(params.get('operation')).toBe(operation)
  expect(params.get('device_id')).toBe(String(target.deviceId))
  expect(params.get('address_id')).toBe(String(target.addressId))
  expect(params.has('role')).toBe(false)

  for (const invalid of [{ address_id: 43 }, { device_id: 44 }, { role: null }]) {
    mocks.apiRequest.mockResolvedValueOnce({ ...page, items: [{ ...first, ...invalid }] })
    await expect(readPersistedTaskHistory(scope, query)).rejects.toThrow('历史任务证据无效')
  }
  mocks.apiRequest.mockResolvedValueOnce(page)
  await expect(readPersistedTaskHistory(scope, { ...query, target: { ...target, role: 'PRIMARY' } })).rejects.toThrow('历史任务证据无效')
  expect(mocks.apiRequest.mock.lastCall?.[0]).toContain('&role=PRIMARY')
  await expect(readPersistedTaskHistory(scope, { ...query, operation: 'QUICK_PING' })).rejects.toThrow('设备或地址范围无效')
  expect(mocks.apiRequest).toHaveBeenCalledTimes(5)
})

it('preserves Raw evidence for a configuration save with an unconfirmed outcome', async () => {
  mocks.apiRequest.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId,
    next_cursor: null, unknown_time_count: 0, items: [unconfirmedSave, { ...row, session_id: 50, admitted_at_ns: 90, completed_at_ns: 91 }] })
  const result = await readPersistedTaskHistory(scope, {
    operation: '', state: '', cursor: null, signal: new AbortController().signal,
  })
  expect(result.items[0]).toEqual(unconfirmedSave)
})

it.each([{ raw_receipt_sha256: null }, { operation: 'HEARTBEAT' }, { fact_count: 0 }, { outcome: 'FAILED' }])(
  'rejects an unconfirmed configuration save with inconsistent evidence %o', async invalid => {
    mocks.apiRequest.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId,
      next_cursor: null, unknown_time_count: 0, items: [{ ...unconfirmedSave, ...invalid }] })
    await expect(readPersistedTaskHistory(scope, {
      operation: '', state: '', cursor: null, signal: new AbortController().signal,
    })).rejects.toThrow('保存配置任务的原始尝试证据无效')
  },
)

const unconfirmedHeartbeat = { ...row, operation: 'HEARTBEAT', state: 'DRAIN_UNCONFIRMED',
  outcome: 'DRAIN_UNCONFIRMED', fact_count: null, admitted_at_ns: 100, completed_at_ns: 101 } as const

it('preserves the verified Raw receipt of an unconfirmed Heartbeat task', async () => {
  mocks.apiRequest.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId,
    next_cursor: null, unknown_time_count: 0, items: [unconfirmedHeartbeat] })
  const result = await readPersistedTaskHistory(scope, {
    operation: 'HEARTBEAT', state: 'DRAIN_UNCONFIRMED', cursor: null, signal: new AbortController().signal,
  })
  expect(result.items).toEqual([unconfirmedHeartbeat])
})

it.each([{ operation: 'SWITCH_PORT_INVENTORY' }, { fact_count: 1 }, { completed_at_ns: null }])(
  'rejects a drain-unconfirmed raw receipt outside the exact Heartbeat scope %o', async invalid => {
    mocks.apiRequest.mockResolvedValueOnce({ site_id: scope.siteId, launch_id: scope.launchId,
      next_cursor: null, unknown_time_count: 0, items: [{ ...unconfirmedHeartbeat, ...invalid }] })
    await expect(readPersistedTaskHistory(scope, {
      operation: '', state: '', cursor: null, signal: new AbortController().signal,
    })).rejects.toThrow()
  },
)

function response(items: Record<string, string | null>[]) { return {
  site_id: scope.siteId, launch_id: scope.launchId, task_id: row.task_id, session_id: row.session_id,
  device_id: row.device_id, address_id: row.address_id, role: row.role, observed_at_ns: row.completed_at_ns,
  receipt_sha256: row.raw_receipt_sha256, captured_address: '192.0.2.1', vendor: 'H3C',
  evidence: 'NATIVE_RAW_REPARSED_COMMITTED_FACTS', items,
} }

it('accepts nullable fields in receipt-bound switch port history', async () => {
  const result = response([{ interface_name: 'GE1/0/1', link_status: 'UP', rx_power: null, neighbor_sysname: null }])
  mocks.apiRequest.mockResolvedValueOnce(result)
  await expect(readExactSwitchHistory(scope, row, new AbortController().signal)).resolves.toEqual(result)
})

it('rejects unrecognized or non-text switch port evidence fields', async () => {
  mocks.apiRequest.mockResolvedValueOnce(response([{ interface_name: 'GE1/0/1', inferred_online: 'yes' }]))
  await expect(readExactSwitchHistory(scope, row, new AbortController().signal)).rejects.toThrow('交换机历史 Facts 与所选任务不一致')
  mocks.apiRequest.mockResolvedValueOnce(response([{ interface_name: 'GE1/0/1', rx_power: 2 as unknown as string }]))
  await expect(readExactSwitchHistory(scope, row, new AbortController().signal)).rejects.toThrow('交换机历史 Facts 与所选任务不一致')
})

it('accepts the site-level Syslog source identity as null', async () => {
  mocks.apiRequest.mockResolvedValueOnce({
    site_id: scope.siteId, launch_id: scope.launchId, next_cursor: null, unknown_time_count: 0,
    items: [{
      task_id: 30, session_id: 31, operation: 'SYSLOG', state: 'RUNNING',
      source_id: null, generation_id: null, device_id: null, address_id: null, role: null,
      device_name: null, current_address: null, admitted_at_ns: 100, completed_at_ns: null,
      outcome: null, fact_count: null, raw_receipt_sha256: null, quick_ping_fact_evidence: null,
      first_probe_received_at: null, last_probe_received_at: null,
    }],
  })
  const result = await readPersistedTaskHistory(scope, {
    operation: '', state: '', cursor: null, signal: new AbortController().signal,
  })
  expect(result.items[0]?.source_id).toBeNull()
  expect(result.items[0]?.generation_id).toBeNull()
})

it.each([
  { operation: 'HEARTBEAT', source_id: null, generation_id: null },
  { operation: 'HEARTBEAT', source_id: 'not-an-id', generation_id: '32' },
  { operation: 'SYSLOG', source_id: '31', generation_id: '32' },
 ] as const)('rejects invalid persisted source identity $operation', async invalidIdentity => {
  const task = {
    ...invalidIdentity,
    task_id: '30', session_id: '31', operation: invalidIdentity.operation, state: 'COMPLETED',
    device_id: null, address_id: null, role: null,
    device_name: null, current_address: null, admitted_at_ns: '100', completed_at_ns: '200',
    outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: null,
    quick_ping_fact_evidence: null, first_probe_received_at: null, last_probe_received_at: null,
  }
  mocks.apiRequest.mockResolvedValueOnce({
    site_id: scope.siteId, launch_id: scope.launchId, items: [task], next_cursor: null, unknown_time_count: 0,
  })
  await expect(readPersistedTaskHistory(scope, {
    operation: '', state: '', cursor: null, signal: new AbortController().signal,
  })).rejects.toThrow('历史任务证据无效')
})
