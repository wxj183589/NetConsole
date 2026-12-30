import { describe, expect, it } from 'vitest'
import { approvedWmeshScope, nativeWmeshEvidenceCsv, nativeWmeshMac, selectNativeWmeshHistory, wmeshEventPosition, type NativeWmeshSelection } from './nativeWmeshHistory'
import type { IntegerSyslogHistoryFact, IntegerSyslogHistoryPage } from '../../api/v2IntegerSyslog'

const binding = { siteId: '41', launchId: 'a'.repeat(32) }
const discovery = { site_id: 41, launch_id: binding.launchId, capture_launch_id: 'b'.repeat(32), run_id: 2, session_id: 3, raw_stream_id: 4, segment_id: 5 }
const scope = approvedWmeshScope(binding, discovery)
const selection: NativeWmeshSelection = { deviceId: '9007199254740993', addressId: '23', address: '192.0.2.2', role: 'BACKUP',
  startTime: '2026-12-22T00:00:00Z', endTime: '2026-12-22T00:01:00Z' }
const lower = BigInt(Date.parse(selection.startTime)) * 1_000_000n
const upper = BigInt(Date.parse(selection.endTime)) * 1_000_000n
const row: IntegerSyslogHistoryFact = {
  sequence: 1, transport: 'TCP', source_ip: selection.address, source_port: 514,
  received_ns: String(lower), device_id: selection.deviceId, address_id: 23, mapping_state: 'MAPPED', parse_state: 'OK', format: 'RFC3164', priority: 13,
  message: 'switch original', reported_time_text: 'Dec 21 21:12:01', device_time_with_offset: null,
  radio_event: { state: 'PARTIAL', family: 'WMESH', event_type: 'MESH_ACTIVELINK_SWITCH', peer_mac: '02:00:00:00:00:01',
    previous_peer_mac: null, reported_rssi: 0, previous_reported_rssi: null, interface_name: null, physical_state: null, reason_code: null,
    switch_reason_code: 0, old_active_link_missing: null },
}
const page = (items: IntegerSyslogHistoryFact[]): IntegerSyslogHistoryPage => ({ ...discovery, items, has_more: false, next_cursor: null })

it('keeps location unknown when a match lacks its MAC period or timestamp proof', () => {
  const matched = { status: 'MATCHED', reason: 'EVENT_TIME_FIT_AP_AND_RAIL_SEGMENT_VERIFIED',
    ap_device_id: 7, segment_id: 8, from_station_id: 9, to_station_id: 10, event_time_ns: String(lower) }
  expect(wmeshEventPosition(matched)).toMatchObject({ status: 'UNKNOWN', location: null, eventTime: null })
  expect(wmeshEventPosition({ ...matched, mac_evidence: { period_id: 11 }, event_time_ns: '9223372036854775808' }))
    .toMatchObject({ status: 'UNKNOWN', location: null, macPeriod: null })
})

describe('native bounded WMESH history', () => {
  it('preserves exact selected address and receive time; does not infer role, direction or device time', () => {
    const other = { ...row, sequence: 2, source_ip: '192.0.2.1', address_id: 22 }
    const unmapped = { ...row, sequence: 3, mapping_state: 'AMBIGUOUS', address_id: null }
    const before = { ...row, sequence: 4, received_ns: String(lower - 1n) }
    const end = { ...row, sequence: 5, received_ns: String(upper) }
    const last = { ...row, sequence: 6, received_ns: String(upper - 1n) }
    const selected = selectNativeWmeshHistory(binding, scope, selection, page([row, other, unmapped, before, end, last]))
    expect(selected).toEqual([row, last])
    expect(selected[0]?.reported_time_text).toBe('Dec 21 21:12:01')
    expect(selected[0]?.radio_event?.previous_peer_mac).toBeNull()
    expect(selected[0]?.radio_event?.reported_rssi).toBe(0)
  })
  it('fails closed on missing approval, wrong launch, mismatched segment, truncated or stale facts', () => {
    expect(() => approvedWmeshScope(binding, {})).toThrow()
    expect(() => approvedWmeshScope(binding, { ...discovery, launch_id: 'x' })).toThrow()
    expect(() => selectNativeWmeshHistory(binding, scope, selection, { ...page([row]), segment_id: 6 })).toThrow()
    expect(() => selectNativeWmeshHistory(binding, scope, selection, { ...page([row]), has_more: true, next_cursor: 1 })).toThrow()
    expect(() => selectNativeWmeshHistory(binding, scope, selection, page([row, row]))).toThrow()
    expect(() => selectNativeWmeshHistory(binding, scope, selection, page([{ ...row, received_ns: 'bad' }]))).toThrow()
  })
})

it('keeps link establishment, link disconnection and active-link switch distinct from the same approved segment', () => {
  const up = { ...row, sequence: 2, radio_event: { ...row.radio_event!, event_type: 'MESH_LINKUP' } }
  const down = { ...row, sequence: 3, radio_event: { ...row.radio_event!, event_type: 'MESH_LINKDOWN' } }
  const evidence = page([row, up, down])
  expect(selectNativeWmeshHistory(binding, scope, { ...selection, eventType: 'MESH_ACTIVELINK_SWITCH' }, evidence)).toEqual([row])
  expect(selectNativeWmeshHistory(binding, scope, { ...selection, eventType: 'MESH_LINKUP' }, evidence)).toEqual([up])
  expect(selectNativeWmeshHistory(binding, scope, { ...selection, eventType: 'MESH_LINKDOWN' }, evidence)).toEqual([down])
})

it('copies only approved evidence with nanosecond UTC receive time, original device clock and safe spreadsheet quoting', () => {
  const fact = { ...row, received_ns: String(lower + 123456789n), message: '=HYPERLINK("https://example.invalid", "log")\nnext' }
  const csv = nativeWmeshEvidenceCsv([fact], selection, 'MR, A')
  expect(csv).toContain('"MR, A","备用","192.0.2.2","2026-12-22T00:00:00.123456789Z","Dec 21 21:12:01",""')
  expect(csv).toContain('"0"')
  expect(csv).toContain(`"'=HYPERLINK(""https://example.invalid"", ""log"")\nnext"`)
  expect(csv).not.toContain(selection.deviceId)
  expect(csv).not.toContain('undefined')
})

it('queries actual MR log text even without radio classification while preserving exact address and receive time', () => {
  const unmatched = { ...row, sequence: 2, source_ip: '192.0.2.1', address_id: 22, radio_event: null, message: 'UNSUPPORTED reboot' }
  const unknown = { ...row, sequence: 3, mapping_state: 'AMBIGUOUS', address_id: null, radio_event: null, message: 'reboot' }
  const parsed = { ...row, sequence: 4, radio_event: null, parse_state: 'UNSUPPORTED', message: 'Unexpected REBOOT condition' }
  const outside = { ...parsed, sequence: 5, received_ns: String(upper) }
  const selectionForLogs: NativeWmeshSelection = { ...selection, eventType: 'MR_LOG', keyword: ' reboot ' }
  const result = selectNativeWmeshHistory(binding, scope, selectionForLogs, page([row, unmatched, unknown, parsed, outside]))
  expect(result).toEqual([parsed])
  expect(nativeWmeshEvidenceCsv(result, selectionForLogs, 'MR-A')).toContain('"UNSUPPORTED"')
  expect(selectNativeWmeshHistory(binding, scope, { ...selectionForLogs, keyword: '' }, page([row, parsed]))).toEqual([row, parsed])
  expect(() => selectNativeWmeshHistory(binding, scope, { ...selectionForLogs, keyword: 'x'.repeat(257) }, page([row]))).toThrow()
})


it('keeps MR interface state separate from WMESH events and retains exact radio evidence in CSV', () => {
  const ifnet = { ...row, sequence: 2, radio_event: { ...row.radio_event!, family: 'IFNET' as const,
    event_type: 'IFNET_PHY_UPDOWN', interface_type: 'RADIO', interface_name: 'WLAN-Radio1/0/1', physical_state: 'DOWN' } }
  const other = { ...ifnet, sequence: 3, source_ip: '192.0.2.1', address_id: 22 }
  const wrongFamily = { ...ifnet, sequence: 4, radio_event: { ...ifnet.radio_event, family: 'WMESH' as const } }
  const chosen: NativeWmeshSelection = { ...selection, eventType: 'IFNET_PHY_UPDOWN' }
  expect(selectNativeWmeshHistory(binding, scope, chosen, page([row, ifnet, other, wrongFamily]))).toEqual([ifnet])
  const switchRow = { ...row, radio_event: { ...row.radio_event!, peer_radio_mac: '0200-0000-00b1',
    previous_peer_radio_mac: '0200-0000-00a1', reported_peer_quantity: 13, reported_link_quantity: 0 } }
  const csv = nativeWmeshEvidenceCsv([switchRow], selection, 'MR-A')
  expect(csv).toContain('"0200-0000-00a1","0200-0000-00b1","13","0"')
  expect(csv).toContain('链路数量（日志报告）')
})


it('combines only explicit WMESH observations by receive time and matches peer versus radio MAC independently', () => {
  const selectedPeer = '0200-0000-00aa'
  const reportedRadio = '0200-0000-00bb'
  const make = (sequence: number, received: bigint, event_type: string, fields: object) => ({
    ...row, sequence, received_ns: String(received),
    radio_event: { ...row.radio_event!, event_type, ...fields },
  })
  const switched = make(1, lower + 9n, 'MESH_ACTIVELINK_SWITCH', {
    previous_peer_mac: selectedPeer, peer_mac: '0200-0000-00cc', previous_peer_radio_mac: reportedRadio,
  })
  const established = make(2, lower + 1n, 'MESH_LINKUP', { peer_mac: selectedPeer })
  const lost = make(3, lower + 1n, 'MESH_LINKDOWN', { peer_mac: selectedPeer })
  const radioOnly = make(4, lower + 4n, 'MESH_ACTIVELINK_SWITCH', { peer_mac: reportedRadio, peer_radio_mac: selectedPeer })
  const malformed = make(5, lower + 5n, 'MESH_LINKDOWN', { peer_mac: selectedPeer, state: 'MALFORMED' })
  const otherAddress = { ...lost, sequence: 6, address_id: 22, source_ip: '192.0.2.1' }
  const ifnet = make(7, lower + 7n, 'IFNET_PHY_UPDOWN', { family: 'IFNET', peer_mac: selectedPeer })
  const outside = { ...established, sequence: 8, received_ns: String(upper) }
  const evidence = page([switched, established, lost, radioOnly, malformed, otherAddress, ifnet, outside])
  const combined: NativeWmeshSelection = { ...selection, eventType: 'WMESH_ALL' }
  expect(selectNativeWmeshHistory(binding, scope, combined, evidence)).toEqual([established, lost, radioOnly, malformed, switched])
  expect(selectNativeWmeshHistory(binding, scope, { ...combined, mac: '02:00:00:00:00:AA', macField: 'PEER' }, evidence))
    .toEqual([established, lost, switched])
  expect(selectNativeWmeshHistory(binding, scope, { ...combined, mac: '0200.0000.00bb', macField: 'RADIO' }, evidence)).toEqual([switched])
  expect(selectNativeWmeshHistory(binding, scope, { ...combined, mac: '0200000000aa', macField: 'RADIO' }, evidence)).toEqual([radioOnly])
  expect(() => selectNativeWmeshHistory(binding, scope, { ...combined, mac: '0200' }, evidence)).toThrow()
  expect(() => selectNativeWmeshHistory(binding, scope, { ...combined, eventType: 'IFNET_PHY_UPDOWN', mac: selectedPeer }, evidence)).toThrow()
  expect(nativeWmeshMac('02-00-00-00-00-aa')).toBe('0200000000aa')
  expect(nativeWmeshMac('02:00-00:00:00-aa')).toBeNull()
})
