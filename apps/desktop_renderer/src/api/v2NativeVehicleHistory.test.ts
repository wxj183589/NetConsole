import { afterEach, expect, it, vi } from 'vitest'
import { apiRequest } from './client'
import { getNativeVehicleHistory, startNativeVehicleQualityHistoryExport } from './v2NativeVehicleHistory'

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

it('submits a native vehicle History Export Task with the exact selected scope', async () => {
  request.mockResolvedValue({ task_id: 'task-1', status: 'RUNNING', action: 'export' })

  const task = await startNativeVehicleQualityHistoryExport(context)

  expect(task.task_id).toBe('task-1')
  expect(request).toHaveBeenCalledWith(
    `/api/v2/integer/history-index/vehicle-assignment/export?site_id=41&requested_launch_id=${context.launchId}`,
    { method: 'POST', body: JSON.stringify({
      vehicle_id: context.vehicleId, assignment_id: context.assignmentId, kind: context.kind,
      received_from: context.receivedFrom, received_before: context.receivedBefore,
    }) },
  )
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

it('accepts MR Channel Busy as an exact native vehicle History kind', async () => {
  request.mockResolvedValue({ site_id: '41', launch_id: context.launchId, vehicle_id: '71', assignment_id: '81',
    kind: 'MR_CHANNEL_BUSY', received_from: context.receivedFrom, received_before: context.receivedBefore,
    items: [{ received_at: context.receivedFrom, received_utc: context.receivedFrom, source_id: '31', generation_id: '41',
      device_id: '21', address_id: '23', role: 'PRIMARY',
      vehicle_location: { status: 'MATCHED', vehicle_id: '71', fleet_code: 'T-071', assignment_ids: ['81'] },
      fact: { kind: 'MR_CHANNEL_BUSY', outcome: 'OBSERVED', receipt_sha256: 'a'.repeat(64), origin: 'NATIVE_CAPTURE',
        observation_semantics: 'OBSERVATION_ONLY', task_id: '51', session_id: '61', source_id: '31', generation_id: '41',
        observations: [{ radio: 1, ctl_busy: 36 }] },
      raw_ref: { kind: 'MR_CHANNEL_BUSY', task_id: '51', collection_id: '61', receipt_sha256: 'a'.repeat(64),
        raw_locator: 'mr_channel_busy/session-61/1.raw' } }], has_more: false, next_cursor: null })

  const page = await getNativeVehicleHistory({ ...context, kind: 'MR_CHANNEL_BUSY' })

  expect(page.items[0]?.fact.kind).toBe('MR_CHANNEL_BUSY')
  expect(String(request.mock.calls[0]?.[0])).toContain('kind=MR_CHANNEL_BUSY')
})

it.each([
  { task_id: 52 }, { session_id: 62 }, { source_id: 32 }, { generation_id: 42 }, { origin: 'MACHINE_RETURN' },
])('rejects MR vehicle rows without matching original capture proof %j', async override => {
  const kind = 'MR_MESH_LINK' as const
  const receipt = 'a'.repeat(64)
  request.mockResolvedValue({ site_id: 41, launch_id: context.launchId, vehicle_id: 71, assignment_id: 81,
    kind, received_from: context.receivedFrom, received_before: context.receivedBefore, has_more: false, next_cursor: null,
    items: [{ received_at: context.receivedFrom, received_utc: context.receivedFrom, source_id: 31, generation_id: 41,
      device_id: 21, address_id: 23, role: 'PRIMARY',
      vehicle_location: { status: 'MATCHED', vehicle_id: 71, fleet_code: 'T-071', assignment_ids: [81] },
      fact: { kind, outcome: 'OBSERVED', receipt_sha256: receipt, origin: 'NATIVE_CAPTURE',
        observation_semantics: 'OBSERVATION_ONLY', task_id: 51, session_id: 61, source_id: 31, generation_id: 41,
        observations: [], ...override },
      raw_ref: { kind, task_id: 51, collection_id: 61, receipt_sha256: receipt, raw_locator: 'mr_mesh_link/session-61/1.raw' },
    }],
  })
  await expect(getNativeVehicleHistory({ ...context, kind })).rejects.toThrow('Native vehicle History response identity')
})

it('rejects a response for another assignment or a contradictory ambiguity', async () => {
  request.mockResolvedValue({ site_id: '41', launch_id: context.launchId, vehicle_id: '71', assignment_id: '82',
    kind: 'QUICK_PING', received_from: context.receivedFrom, received_before: context.receivedBefore,
    items: [], has_more: false, next_cursor: null })
  await expect(getNativeVehicleHistory(context)).rejects.toThrow('Native vehicle History response identity')
})

it.each([
  { status: 'MATCHED', vehicle_id: '72', fleet_code: 'T-072', assignment_ids: ['81'] },
  { status: 'MATCHED', vehicle_id: '71', fleet_code: 'T-071', assignment_ids: ['82'] },
  { status: 'AMBIGUOUS', vehicle_id: '71', fleet_code: 'T-071', assignment_ids: ['81', '82'] },
  { status: 'UNASSIGNED', vehicle_id: null, fleet_code: null, assignment_ids: ['81'] },
])('rejects a History row with inconsistent exact assignment evidence %j', async vehicleLocation => {
  const item = { received_at: context.receivedFrom, received_utc: context.receivedFrom,
    source_id: '31', generation_id: '41', device_id: '21', address_id: '23', role: 'PRIMARY',
    vehicle_location: vehicleLocation,
    fact: { kind: 'MR_MESH_LINK', outcome: 'OBSERVED', receipt_sha256: 'a'.repeat(64), origin: 'NATIVE_CAPTURE',
      observation_semantics: 'OBSERVATION_ONLY', task_id: '51', session_id: '61', source_id: '31', generation_id: '41',
      observations: [] },
    raw_ref: { kind: 'MR_MESH_LINK', task_id: '51', collection_id: '61', receipt_sha256: 'a'.repeat(64),
      raw_locator: 'mr_mesh_link/session-61/1.raw' } }
  request.mockResolvedValue({ site_id: '41', launch_id: context.launchId, vehicle_id: '71', assignment_id: '81',
    kind: 'MR_MESH_LINK', received_from: context.receivedFrom, received_before: context.receivedBefore,
    items: [item], has_more: false, next_cursor: null })
  await expect(getNativeVehicleHistory({ ...context, kind: 'MR_MESH_LINK' }))
    .rejects.toThrow('Native vehicle History response identity')
})

it('accepts an ambiguous assignment conflict only when its selected vehicle identity is withheld', async () => {
  const item = { received_at: context.receivedFrom, received_utc: context.receivedFrom,
    source_id: '31', generation_id: '41', device_id: '21', address_id: '23', role: 'PRIMARY',
    vehicle_location: { status: 'AMBIGUOUS', vehicle_id: null, fleet_code: null, assignment_ids: ['81', '82'] },
    fact: { kind: 'MR_MESH_LINK', outcome: 'OBSERVED', receipt_sha256: 'a'.repeat(64), origin: 'NATIVE_CAPTURE',
      observation_semantics: 'OBSERVATION_ONLY', task_id: '51', session_id: '61', source_id: '31', generation_id: '41',
      observations: [] },
    raw_ref: { kind: 'MR_MESH_LINK', task_id: '51', collection_id: '61', receipt_sha256: 'a'.repeat(64),
      raw_locator: 'mr_mesh_link/session-61/1.raw' } }
  request.mockResolvedValue({ site_id: '41', launch_id: context.launchId, vehicle_id: '71', assignment_id: '81',
    kind: 'MR_MESH_LINK', received_from: context.receivedFrom, received_before: context.receivedBefore,
    items: [item], has_more: false, next_cursor: null })
  await expect(getNativeVehicleHistory({ ...context, kind: 'MR_MESH_LINK' })).resolves.toMatchObject({ items: [item] })
})

const probe = { kind: 'QUICK_PING', task_id: 51, session_id: 61, sequence: 0, capture_launch_id: 'c'.repeat(32),
  outcome: 'REPLY', rtt_ms: 3, origin: 'NATIVE_CAPTURE', receipt_sha256: 'b'.repeat(64) }
const probeRaw = { kind: 'QUICK_PING', task_id: 51, collection_id: 61, sequence: 0,
  capture_launch_id: probe.capture_launch_id, receipt_sha256: probe.receipt_sha256 }

it.each([{}, { task_id: 52 }, { collection_id: 62 }, { sequence: 1 }, { capture_launch_id: undefined }])(
  'validates the exact Quick Ping Fact and Raw reference binding with %j', async override => {
    const row = { received_at: context.receivedFrom, received_utc: context.receivedFrom, source_id: 31, generation_id: 41,
      device_id: 21, address_id: 23, role: 'PRIMARY',
      vehicle_location: { status: 'MATCHED', vehicle_id: 71, fleet_code: 'T-071', assignment_ids: [81] },
      fact: probe, raw_ref: { ...probeRaw, ...override } }
    request.mockResolvedValue({ site_id: 41, launch_id: context.launchId, vehicle_id: 71, assignment_id: 81,
      kind: 'QUICK_PING', received_from: context.receivedFrom, received_before: context.receivedBefore,
      items: [row], has_more: false, next_cursor: null })
    if (Object.keys(override).length) await expect(getNativeVehicleHistory(context)).rejects.toThrow('Native vehicle History response identity')
    else await expect(getNativeVehicleHistory(context)).resolves.toMatchObject({ items: [row] })
  },
)
