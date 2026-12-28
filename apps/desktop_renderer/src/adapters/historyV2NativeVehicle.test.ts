import { describe, expect, it } from 'vitest'
import type { NativeVehicleHistoryItem, NativeVehicleHistoryPage, NativeVehicleHistoryQuery } from '../api/v2NativeVehicleHistory'
import { nativeVehicleHistoryTimelineEvent, nativeVehicleHistoryTimelineResult } from './historyV2NativeVehicle'

const query: NativeVehicleHistoryQuery = {
  siteId: '41',
  launchId: 'a'.repeat(32),
  vehicleId: '71',
  assignmentId: '81',
  kind: 'QUICK_PING',
  receivedFrom: '2026-12-22T00:00:00.000Z',
  receivedBefore: '2026-12-23T00:00:00.000Z',
  limit: 32,
}

function item(receivedUtc: string): NativeVehicleHistoryItem {
  return {
    received_at: receivedUtc,
    received_utc: receivedUtc,
    source_id: '5',
    generation_id: '6',
    device_id: '21',
    address_id: '23',
    role: 'PRIMARY',
    vehicle_location: { status: 'MATCHED', vehicle_id: '71', fleet_code: 'T-071', assignment_ids: ['81'] },
    fact: { kind: 'QUICK_PING', outcome: 'REPLY', rtt_ms: 4.5, receipt_sha256: 'b'.repeat(64), origin: 'NATIVE_CAPTURE', task_id: '31', sequence: 0 },
    raw_ref: { kind: 'QUICK_PING', task_id: '31', collection_id: '32', sequence: 0, receipt_sha256: 'b'.repeat(64) },
  }
}

function page(items: NativeVehicleHistoryItem[], overrides: Partial<NativeVehicleHistoryPage> = {}): NativeVehicleHistoryPage {
  return {
    site_id: '41',
    launch_id: query.launchId,
    vehicle_id: '71',
    assignment_id: '81',
    kind: 'QUICK_PING',
    received_from: '2026-12-22T06:00:00.000Z',
    received_before: '2026-12-22T18:00:00.000Z',
    items,
    has_more: false,
    next_cursor: null,
    ...overrides,
  }
}

describe('native vehicle History V2 timeline adapter', () => {
  it('preserves sub-millisecond UTC timestamps and accepts the assignment-clipped response window', () => {
    const receivedUtc = '2026-12-22T12:34:56.123456789Z'
    const result = nativeVehicleHistoryTimelineResult(page([item(receivedUtc)]), query)

    expect(result.events).toHaveLength(1)
    expect(result.events[0]).toMatchObject({ timestamp: receivedUtc, source_id: '21/23/PRIMARY', raw_reference: { task_id: '31' } })
    expect(result.events[0].details).toMatchObject({ outcome: 'REPLY', rtt_ms: 4.5, fact_count: 1 })
    expect(result.source_mode).toBe('archive-read-only')
  })

  it('accepts MR facts without RTT and preserves their exact Raw receipt identity', () => {
    const mrItem = {
      ...item('2026-12-22T12:34:56.123456789Z'),
      fact: { kind: 'MR_MESH_LINK', outcome: 'OBSERVED', receipt_sha256: 'c'.repeat(64), origin: 'NATIVE_CAPTURE',
        observation_semantics: 'OBSERVATION_ONLY', task_id: '33', session_id: '34', source_id: '5', generation_id: '6', observations: [{}] },
      raw_ref: { kind: 'MR_MESH_LINK', task_id: '33', collection_id: '35', receipt_sha256: 'c'.repeat(64), raw_locator: 'mr/session-34/1.raw' },
    } as NativeVehicleHistoryItem
    const event = nativeVehicleHistoryTimelineEvent(mrItem)

    expect(event.raw_reference).toMatchObject({ kind: 'MR_MESH_LINK', task_id: '33', receipt_sha256: 'c'.repeat(64), raw_locator: 'mr/session-34/1.raw' })
    expect(event.details).not.toHaveProperty('rtt_ms')
  })

  it('rejects invalid UTC timestamps and page intervals outside the query', () => {
    expect(() => nativeVehicleHistoryTimelineEvent(item('2026-02-30T12:34:56Z'))).toThrow('receive time is invalid')
    expect(() => nativeVehicleHistoryTimelineEvent(item('2026-12-22T12:34:56.1234567890Z'))).toThrow('receive time is invalid')
    expect(() => nativeVehicleHistoryTimelineResult(page([], { received_before: '2026-12-23T00:00:01.000Z' }), query))
      .toThrow('scope differs from its query')
    expect(() => nativeVehicleHistoryTimelineResult(page([item('2026-12-23T00:00:00.000000001Z')]), query))
      .toThrow('outside the selected receive-time window')
  })
})
