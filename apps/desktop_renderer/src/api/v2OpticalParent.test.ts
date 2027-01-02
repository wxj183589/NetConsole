import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const request = vi.hoisted(() => vi.fn())
vi.mock('./client', () => ({ apiRequest: request }))

import { getOpticalParentCurrent, getOpticalParentStatus, listOpticalParentArchive, newOpticalParentIdempotencyKey, startOpticalParent, stopOpticalParent, type OpticalParentStatus } from './v2OpticalParent'

const scope = { siteId: '9', launchId: 'c'.repeat(32) }
const emptyCounts = { total: 0, completed: 0, failed: 0, cancelled: 0, active: 0 }
const idle: OpticalParentStatus = {
  site_id: '9', launch_id: scope.launchId, parent_task_id: null, status: 'idle',
  summary: { ...emptyCounts, by_kind: { FIT_AP_OPTICAL: { ...emptyCounts }, AC_RESOURCES: { ...emptyCounts }, SWITCH_PORT_INVENTORY: { ...emptyCounts }, SWITCH_LLDP: { ...emptyCounts } } }, items: [],
}
const active: OpticalParentStatus = {
  site_id: '9', launch_id: scope.launchId, parent_task_id: 71, status: 'running',
  summary: { total: 2, completed: 0, failed: 0, cancelled: 0, active: 2, by_kind: {
    FIT_AP_OPTICAL: { total: 1, completed: 0, failed: 0, cancelled: 0, active: 1 },
    AC_RESOURCES: { total: 1, completed: 0, failed: 0, cancelled: 0, active: 1 },
    SWITCH_PORT_INVENTORY: { ...emptyCounts }, SWITCH_LLDP: { ...emptyCounts },
  } },
  items: [{ kind: 'FIT_AP_OPTICAL', scope_target_id: 11, target_id: 11, resource_id: 21, address_id: 31, role: 'PRIMARY', address: '192.0.2.11',
    state: 'running', reason_code: null, task_id: null, session_id: null, fact_count: null, raw_receipt_sha256: null, fit_ap_id: 11, ac_id: 41 }],
}

beforeEach(() => request.mockReset())
afterEach(() => vi.restoreAllMocks())

it('loads the durable current parent for the exact site lease', async () => {
  request.mockResolvedValueOnce(idle)
  await expect(getOpticalParentCurrent(scope)).resolves.toEqual(idle)
  expect(request).toHaveBeenCalledWith(`/api/v2/integer/catalog/fit-ap-optical/parent/current?site_id=9&requested_launch_id=${scope.launchId}`, { coalesce: false })
})

it('starts from a selector and carries an idempotency key without target IDs', async () => {
  request.mockResolvedValueOnce(active)
  const selector = { organization_id: '51', include_descendants: true, ap_name: null, role: 'BACKUP' as const }
  await expect(startOpticalParent(scope, selector, '12345678123441238123123456789abc')).resolves.toEqual(active)
  expect(request).toHaveBeenCalledExactlyOnceWith(`/api/v2/integer/catalog/fit-ap-optical/parent/start?site_id=9&requested_launch_id=${scope.launchId}`, {
    method: 'POST', headers: { 'Idempotency-Key': '12345678123441238123123456789abc' }, body: JSON.stringify(selector), coalesce: false,
  })
  expect(JSON.stringify(request.mock.lastCall?.[1]?.body)).not.toContain('11')
})

it('pins status and stop calls to the parent integer ID', async () => {
  request.mockResolvedValueOnce({ ...active, site_id: 9 }).mockResolvedValueOnce({ ...active, status: 'cancel_requested' })
  await expect(getOpticalParentStatus(scope, 71)).resolves.toEqual(active)
  expect(request.mock.calls[0][0]).toContain('&parent_task_id=71')
  await stopOpticalParent(scope, 71)
  expect(request.mock.calls[1][0]).toContain('&parent_task_id=71')
  expect(request.mock.calls[1][1]).toMatchObject({ method: 'POST', coalesce: false })
})

it('reads archive pages with exact numeric cursors and rejects a repeated record or stale launch', async () => {
  const before = '9007199254740995'
  const signal = new AbortController().signal
  const entry = { parent_task_id: '9007199254740994', status: 'partial', role: 'BACKUP', created_at_ns: '1798583123000000000' }
  const page = { site_id: scope.siteId, launch_id: scope.launchId, items: [entry], next_cursor: null }
  request.mockResolvedValueOnce(page)
  await expect(listOpticalParentArchive(scope, before, signal)).resolves.toEqual(page)
  expect(request).toHaveBeenCalledExactlyOnceWith(
    `/api/v2/integer/catalog/fit-ap-optical/parent/archive?site_id=9&requested_launch_id=${scope.launchId}&before_parent_task_id=${before}`,
    { signal, coalesce: false },
  )
  request.mockResolvedValueOnce({ ...page, items: [entry, entry] })
  await expect(listOpticalParentArchive(scope, before)).rejects.toThrow('批次归档顺序无效')
  request.mockResolvedValueOnce({ ...page, launch_id: 'd'.repeat(32) })
  await expect(listOpticalParentArchive(scope, before)).rejects.toThrow('批次归档范围无效')
})

it('preserves canonical decimal strings for IDs above the JavaScript safe integer range', async () => {
  const largeId = '9007199254740993'
  const largeParent = { ...active, parent_task_id: largeId, items: [{ ...active.items[0], scope_target_id: largeId, target_id: largeId,
    address_id: largeId, fit_ap_id: largeId, ac_id: largeId, task_id: largeId, session_id: largeId }] }
  request.mockResolvedValueOnce(largeParent)
  await expect(getOpticalParentCurrent(scope)).resolves.toEqual(largeParent)
  request.mockResolvedValueOnce(largeParent)
  await expect(getOpticalParentStatus(scope, largeId)).resolves.toEqual(largeParent)
  expect(request.mock.calls[1][0]).toContain(`&parent_task_id=${largeId}`)
})

it('accepts an unavailable address as an empty string and rejects UUID identities', async () => {
  const emptyAddress = { ...active, items: [{ ...active.items[0], address: '' }] }
  request.mockResolvedValueOnce(emptyAddress)
  await expect(getOpticalParentCurrent(scope)).resolves.toEqual(emptyAddress)
  request.mockResolvedValueOnce({ ...active, parent_task_id: '550e8400-e29b-41d4-a716-446655440000' })
  await expect(getOpticalParentCurrent(scope)).rejects.toThrow('轨旁 AP 整数身份无效')
})

it('rejects a parent response from another site lease or malformed active identity', async () => {
  request.mockResolvedValueOnce({ ...active, launch_id: 'd'.repeat(32) })
  await expect(getOpticalParentCurrent(scope)).rejects.toThrow('AP 父任务范围无效')
  request.mockResolvedValueOnce({ ...active, parent_task_id: 0 })
  await expect(getOpticalParentCurrent(scope)).rejects.toThrow('轨旁 AP 整数身份无效')
})

it('rejects incomplete durable evidence and selector ambiguity', async () => {
  request.mockResolvedValueOnce({ ...active, items: [{ ...active.items[0], state: 'observed', task_id: null, session_id: '52', fact_count: 1, raw_receipt_sha256: 'a'.repeat(64) }] })
  await expect(getOpticalParentCurrent(scope)).rejects.toThrow('AP 父任务持久证据无效')
  request.mockResolvedValueOnce(idle)
  await startOpticalParent(scope, { organization_id: null, include_descendants: true, ap_name: null, role: 'PRIMARY' }, '12345678123441238123123456789abc')
  expect(request.mock.lastCall?.[1]?.body).toBe(JSON.stringify({ organization_id: null, include_descendants: true, ap_name: null, role: 'PRIMARY' }))
})

it('creates a fresh idempotency key for a new launch', () => {
  const key = newOpticalParentIdempotencyKey()
  expect(key).toMatch(/^[0-9a-f]{32}$/)
})
