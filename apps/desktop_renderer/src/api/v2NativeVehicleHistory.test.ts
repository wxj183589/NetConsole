import { afterEach, expect, it, vi } from 'vitest'
import { apiRequest } from './client'
import { getNativeVehicleHistory } from './v2NativeVehicleHistory'

vi.mock('./client', async original => ({ ...await original<typeof import('./client')>(), apiRequest: vi.fn() }))
const request = vi.mocked(apiRequest)
const context = { siteId: '41', launchId: 'a'.repeat(32), vehicleId: '71', assignmentId: '81',
  kind: 'QUICK_PING' as const, receivedFrom: '2026-12-22T00:00:00.000Z', receivedBefore: '2026-12-23T00:00:00.000Z' }

afterEach(() => vi.resetAllMocks())

it('reads an exact bounded assignment slice and carries its stable History cursor', async () => {
  request.mockResolvedValue({ site_id: '41', launch_id: context.launchId, vehicle_id: '71', assignment_id: '81',
    kind: 'QUICK_PING', received_from: context.receivedFrom, received_before: context.receivedBefore,
    items: [], has_more: true, next_cursor: { received_utc: context.receivedFrom, collection_id: '61', sequence: 0 } })

  const page = await getNativeVehicleHistory({ ...context, cursor: {
    received_utc: context.receivedFrom, collection_id: '60', sequence: 2,
  } })

  expect(page.has_more).toBe(true)
  expect(String(request.mock.calls[0]?.[0])).toContain('/api/v2/integer/history-index/vehicle-assignment?')
  expect(String(request.mock.calls[0]?.[0])).toContain('vehicle_id=71')
  expect(String(request.mock.calls[0]?.[0])).toContain('after_collection_id=60')
})

it('reads exact native MR observations with a task-ordered cursor', async () => {
  request.mockResolvedValue({ site_id: '41', launch_id: context.launchId, vehicle_id: '71', assignment_id: '81',
    kind: 'MR_MESH_LINK', received_from: context.receivedFrom, received_before: context.receivedBefore,
    items: [], has_more: true, next_cursor: { received_ns: '1796126400123456789', task_id: '51' } })

  const page = await getNativeVehicleHistory({ ...context, kind: 'MR_MESH_LINK', cursor: {
    received_ns: '1796126300000000000', task_id: '50',
  } })

  expect(page.has_more).toBe(true)
  expect(String(request.mock.calls[0]?.[0])).toContain('after_received_ns=1796126300000000000')
  expect(String(request.mock.calls[0]?.[0])).toContain('after_task_id=50')
})

it('rejects a response for another assignment or a contradictory ambiguity', async () => {
  request.mockResolvedValue({ site_id: '41', launch_id: context.launchId, vehicle_id: '71', assignment_id: '82',
    kind: 'QUICK_PING', received_from: context.receivedFrom, received_before: context.receivedBefore,
    items: [], has_more: false, next_cursor: null })
  await expect(getNativeVehicleHistory(context)).rejects.toThrow('Native vehicle History response identity')
})
