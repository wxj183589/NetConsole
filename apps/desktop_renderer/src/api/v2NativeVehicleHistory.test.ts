import { afterEach, expect, it, vi } from 'vitest'
import { apiRequest } from './client'
import { getNativeVehicleHistory, getVehicleOnlineMrRounds, type VehicleOnlineMrRoundPage } from './v2NativeVehicleHistory'

vi.mock('./client', async original => ({ ...await original<typeof import('./client')>(), apiRequest: vi.fn() }))
const request = vi.mocked(apiRequest)
const context = { siteId: '41', launchId: 'a'.repeat(32), vehicleId: '71', assignmentId: '81',
  kind: 'QUICK_PING' as const, receivedFrom: '2026-12-22T00:00:00.000Z', receivedBefore: '2026-12-23T00:00:00.000Z' }

afterEach(() => vi.resetAllMocks())

const roundQuery = {
  ...context, deviceId: '21', addressId: '23', role: 'PRIMARY' as const,
  admittedFrom: context.receivedFrom, admittedBefore: context.receivedBefore, limit: 1,
}
const roundStamp = (BigInt(Date.parse(roundQuery.admittedFrom)) * 1_000_000n + 41n).toString()
const roundRow: VehicleOnlineMrRoundPage['items'][number] = {
  admitted_ns: roundStamp, task_id: '9007199254740993', session_id: 50, online_session_id: 60,
  round_number: 2, session_state: 'INTERRUPTED', task_state: 'RUNNING',
  outcome: null, raw_receipt_sha256: null,
  vehicle_location: { status: 'MATCHED', vehicle_id: 71, fleet_code: 'T-071', assignment_ids: [81] },
}
const roundPage: VehicleOnlineMrRoundPage = {
  site_id: 41, launch_id: context.launchId, vehicle_id: 71, assignment_id: 81, device_id: 21, address_id: 23,
  role: 'PRIMARY', admitted_from: roundQuery.admittedFrom, admitted_before: roundQuery.admittedBefore,
  items: [roundRow], next_cursor: { admitted_ns: roundStamp, task_id: roundRow.task_id },
}

it('reads admitted Online MR rounds with a precise timestamp and task cursor', async () => {
  request.mockResolvedValue(roundPage)
  const signal = new AbortController().signal
  const result = await getVehicleOnlineMrRounds({
    ...roundQuery, cursor: { admitted_ns: roundStamp, task_id: '9007199254740992' },
  }, signal)
  expect(result.items[0]?.outcome).toBeNull()
  const url = new URL(String(request.mock.calls[0]?.[0]), 'http://localhost')
  expect(url.pathname).toBe('/api/v2/integer/history-index/vehicle-assignment/online-mr-rounds')
  expect(url.searchParams.get('after_admitted_ns')).toBe(roundStamp)
  expect(url.searchParams.get('after_task_id')).toBe('9007199254740992')
  expect(url.searchParams.get('address_id')).toBeNull()
  expect(request.mock.calls[0]?.[1]).toEqual({ signal, coalesce: false })
})

it.each([
  { ...roundPage, address_id: 24 },
  { ...roundPage, items: [{ ...roundRow, outcome: 'OBSERVED' }] },
  { ...roundPage, items: [{ ...roundRow, raw_receipt_sha256: 'a'.repeat(64) }] },
  { ...roundPage, items: [{ ...roundRow, outcome: 'FAILED', task_state: 'FAILED', raw_receipt_sha256: 'bad' }] },
  { ...roundPage, items: [{ ...roundRow, admitted_ns: (BigInt(Date.parse(roundQuery.admittedBefore)) * 1_000_000n).toString() }] },
  { ...roundPage, next_cursor: { admitted_ns: roundStamp, task_id: 5 } },
])('rejects mismatched Online MR scope, proof, or cursor', async invalid => {
  request.mockResolvedValue(invalid)
  await expect(getVehicleOnlineMrRounds(roundQuery, new AbortController().signal)).rejects.toThrow('轮次范围或证据不一致')
})

it('accepts only an optional exact Raw receipt for failed Online MR rounds', async () => {
  const failed = { ...roundRow, task_state: 'FAILED', outcome: 'FAILED', raw_receipt_sha256: 'a'.repeat(64) }
  request.mockResolvedValue({ ...roundPage, items: [failed] })
  const page = await getVehicleOnlineMrRounds(roundQuery, new AbortController().signal)
  expect(page.items).toEqual([failed])
})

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

it.each([{}, { task_id: 52 }, { collection_id: '9007199254740992' }, { sequence: 2 }, { receipt_sha256: 'a'.repeat(64) }])(
  'binds Heartbeat Raw to the exact history task, run and sequence %j', async override => {
    const query = { ...context, kind: 'HEARTBEAT' as const }
    const fact = { kind: query.kind, task_id: 51, run_id: '9007199254740993', sequence: 1,
      outcome: 'NO_REPLY', rtt_ms: null, origin: 'NATIVE_CAPTURE', receipt_sha256: 'b'.repeat(64) }
    const row = { received_at: context.receivedFrom, received_utc: context.receivedFrom, source_id: 31, generation_id: 41,
      device_id: 21, address_id: 23, role: 'PRIMARY',
      vehicle_location: { status: 'MATCHED', vehicle_id: 71, fleet_code: 'T-071', assignment_ids: [81] },
      fact, raw_ref: { kind: query.kind, task_id: '51', collection_id: fact.run_id, sequence: '1',
        receipt_sha256: fact.receipt_sha256, ...override } }
    request.mockResolvedValue({ site_id: 41, launch_id: context.launchId, vehicle_id: 71, assignment_id: 81,
      kind: query.kind, received_from: context.receivedFrom, received_before: context.receivedBefore,
      items: [row], has_more: false, next_cursor: null })
    if (Object.keys(override).length) await expect(getNativeVehicleHistory(query)).rejects.toThrow('Native vehicle History response identity')
    else await expect(getNativeVehicleHistory(query)).resolves.toMatchObject({ items: [row] })
  },
)
