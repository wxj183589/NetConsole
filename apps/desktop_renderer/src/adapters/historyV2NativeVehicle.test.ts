import { afterEach, describe, expect, it } from 'vitest'
import { setAppLocale } from '../i18n/runtime'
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
  afterEach(() => setAppLocale('zh_CN'))

  it('preserves sub-millisecond UTC timestamps and accepts the assignment-clipped response window', () => {
    const receivedUtc = '2026-12-22T12:34:56.123456789Z'
    const result = nativeVehicleHistoryTimelineResult(page([item(receivedUtc)]), query)

    expect(result.events).toHaveLength(1)
    expect(result.events[0]).toMatchObject({ timestamp: receivedUtc, source_id: '21/23/PRIMARY', raw_reference: { task_id: '31' } })
    expect(result.events[0].details).toMatchObject({ outcome: 'REPLY', rtt_ms: 4.5, fact_count: 1 })
    expect(result.source_mode).toBe('archive-read-only')
  })

  it('uses the clipped assignment window and its exclusive end at nanosecond precision', () => {
    const start = '2026-12-22T06:00:00.000000000Z'
    const last = '2026-12-22T17:59:59.999999999Z'
    expect(nativeVehicleHistoryTimelineResult(page([item(start), item(last)]), query).events).toHaveLength(2)
    for (const outside of ['2026-12-22T05:59:59.999999999Z', '2026-12-22T18:00:00.000000000Z']) {
      expect(() => nativeVehicleHistoryTimelineResult(page([item(outside)]), query))
        .toThrow('outside the selected receive-time window')
    }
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

  it('shows matched fleet and Heartbeat RTT, including zero', () => {
    const heartbeat = item('2026-12-22T12:34:56.123Z')
    heartbeat.fact = { kind: 'HEARTBEAT', outcome: 'REPLY', rtt_ms: 0, receipt_sha256: 'b'.repeat(64),
      origin: 'NATIVE_CAPTURE', task_id: '31', sequence: '1', run_id: '32' }
    heartbeat.raw_ref = { ...heartbeat.raw_ref, kind: 'HEARTBEAT', sequence: '1' }

    expect(nativeVehicleHistoryTimelineEvent(heartbeat).label).toBe('HEARTBEAT · REPLY · T-071 · RTT 0 ms')
    heartbeat.fact = { ...heartbeat.fact, outcome: 'NO_REPLY', rtt_ms: null }
    expect(nativeVehicleHistoryTimelineEvent(heartbeat).label).toBe('HEARTBEAT · NO_REPLY · T-071')
  })

  function mrItem(kind: 'MR_MESH_LINK' | 'MR_MESH_SWITCH_HISTORY' | 'MR_CHANNEL_BUSY', observations: Record<string, unknown>[]): NativeVehicleHistoryItem {
    const base = item('2026-12-22T12:34:56.123456789Z')
    return {
      ...base,
      fact: { kind, outcome: 'OBSERVED', receipt_sha256: 'c'.repeat(64), origin: 'NATIVE_CAPTURE',
        observation_semantics: 'OBSERVATION_ONLY', task_id: '33', session_id: '34', source_id: '5', generation_id: '6', observations },
      raw_ref: { kind, task_id: '33', collection_id: '34', receipt_sha256: 'c'.repeat(64), raw_locator: 'mr/session-34/1.raw' },
    }
  }

  it('keeps assignment conflicts visible and summarizes only reported active link RSSI', () => {
    const mesh = mrItem('MR_MESH_LINK', [
      { reported_link_state: 'Active(ax)', rssi: -60 }, { reported_link_state: 'ACTIVE', rssi: 0 },
      { reported_link_state: 'ACTIVE', rssi: null }, { reported_link_state: 'STANDBY', rssi: -99 },
      { reported_link_state: 'ACTIVE_UNKNOWN', rssi: -101 },
    ])
    mesh.vehicle_location = { status: 'AMBIGUOUS', fleet_code: null, vehicle_id: null, assignment_ids: ['81', '82'] }
    const event = nativeVehicleHistoryTimelineEvent(mesh)

    expect(event.label).toBe('MR_MESH_LINK · OBSERVED · 归属冲突 · 主链路 RSSI 2/3 条 · 平均 -30 · 最低 -60')
    expect(event.details?.assignment_status).toBe('AMBIGUOUS')
    expect(event.raw_reference).toMatchObject({ task_id: '33', collection_id: '34', receipt_sha256: 'c'.repeat(64) })
    if (!('observations' in mesh.fact)) throw new Error('expected MR observation')
    mesh.fact = { ...mesh.fact, outcome: 'RAW_ONLY', observations: [] }
    expect(nativeVehicleHistoryTimelineEvent(mesh).label).toBe('MR_MESH_LINK · RAW_ONLY · 归属冲突 · 仅 Raw')
  })

  it('shows switch evidence with device-reported time and keeps the receive-time marker', () => {
    const observations = [
      { ordinal: 1, reported_switched_at: '12-31 23:59:59', peer_mac: 'abcd-ef01-2345', in_rssi: 54, out_rssi: 0 },
      { ordinal: 2, reported_switched_at: '01-01 00:00:00', in_rssi: 56, out_rssi: 51 },
    ]
    const result = mrItem('MR_MESH_SWITCH_HISTORY', observations)
    const event = nativeVehicleHistoryTimelineEvent(result)

    expect(event.label).toContain('2 条切换观测 · 首条 设备报告时间 12-31 23:59:59 / 对端 abcd-ef01-2345 / In RSSI 54 / Out RSSI 0')
    expect(event.timestamp).toBe('2026-12-22T12:34:56.123456789Z')
    expect(event.time_semantic).toBe('receive_time')
    expect(event.switch_observations).toEqual(observations)
    expect(event.raw_reference).toMatchObject({ task_id: '33', collection_id: '34', receipt_sha256: 'c'.repeat(64) })
    expect(event.details).toMatchObject({ assignment_status: 'MATCHED', assignment_ids: '81' })

    if (!('observations' in result.fact)) throw new Error('expected MR fact')
    result.fact = { ...result.fact, outcome: 'RAW_ONLY' }
    expect(nativeVehicleHistoryTimelineEvent(result).switch_observations).toBeUndefined()
  })

  it('reports channel utilization peaks while distinguishing zero and missing data', () => {
    const busy = mrItem('MR_CHANNEL_BUSY', [{ tx_busy: 0, rx_busy: null }, { tx_busy: 15 }])
    busy.vehicle_location = { status: 'UNASSIGNED', fleet_code: null, vehicle_id: null, assignment_ids: [] }
    expect(nativeVehicleHistoryTimelineEvent(busy).label).toContain('未归属 · 2 条信道观测 · TxBusy 最大 15% · RxBusy 最大 未报告')
    expect(nativeVehicleHistoryTimelineEvent(mrItem('MR_CHANNEL_BUSY', [{ tx_busy: 0, rx_busy: 0 }])).label)
      .toContain('TxBusy 最大 0% · RxBusy 最大 0%')
  })

  it('uses the active locale for existing event labels without changing their evidence identity', () => {
    const mesh = mrItem('MR_MESH_LINK', [{ reported_link_state: 'ACTIVE', rssi: -60 }])
    mesh.vehicle_location = { status: 'AMBIGUOUS', fleet_code: null, vehicle_id: null, assignment_ids: ['81', '82'] }
    const event = nativeVehicleHistoryTimelineEvent(mesh)
    const id = event.event_id
    expect(event.label).toContain('归属冲突 · 主链路 RSSI')
    setAppLocale('en_US')
    expect(event.label).toContain('Assignment conflict · Active-link RSSI 1/1 observations · average -60 · minimum -60')
    expect(event.event_id).toBe(id)
    expect(event.raw_reference.task_id).toBe('33')
    expect(nativeVehicleHistoryTimelineEvent(mrItem('MR_MESH_SWITCH_HISTORY', [
      { reported_switched_at: '12-31 23:59:59', peer_mac: 'abcd-ef01-2345' },
    ])).label).toContain('1 switch observations · First Device-reported time 12-31 23:59:59 / Peer abcd-ef01-2345')
    expect(nativeVehicleHistoryTimelineEvent(mrItem('MR_CHANNEL_BUSY', [{ tx_busy: 0 }])).label)
      .toContain('maximum TxBusy 0% · maximum RxBusy Not reported')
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
