// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { getNativeVehicleHistory, type NativeVehicleHistoryItem } from '../../api/v2NativeVehicleHistory'
import { getRailBaseData } from '../../api/v2RailBaseData'
import NativeVehicleHistory from './NativeVehicleHistory.vue'

vi.mock('../../api/v2NativeVehicleHistory', () => ({ getNativeVehicleHistory: vi.fn() }))
vi.mock('../../api/v2RailBaseData', () => ({ getRailBaseData: vi.fn() }))
const readHistory = vi.mocked(getNativeVehicleHistory)
const readCatalog = vi.mocked(getRailBaseData)
const stubs = {
  ElSelect: { template: '<select><slot /></select>' },
  ElOption: { props: ['label', 'value'], template: '<option :value="value">{{ label }}<slot /></option>' },
  ElDatePicker: { template: '<div />' },
  ElButton: { template: '<button><slot /></button>' },
  ElTable: { template: '<div><slot /></div>' },
  ElTableColumn: { template: '<div />' },
}

afterEach(() => vi.resetAllMocks())

it('loads only exact assigned vehicle facts and displays assignment conflicts with Raw receipts', async () => {
  readCatalog.mockResolvedValue({ site_id: '41', launch_id: 'a'.repeat(32), stations: [], segments: [], homes: [],
    vehicles: [{ vehicle_id: '71', fleet_code: 'T-071', home_org_id: null, home_name: null,
      operating_scope: { station_ids: [], segment_ids: [] } }],
    vehicle_assignments: [{ assignment_id: '81', vehicle_id: '71', fleet_code: 'T-071', device_id: '21',
      device_name: 'MR-21', address_id: '23', address: '192.0.2.2', role: 'PRIMARY',
      effective_from: '2026-12-22T00:00:00.000Z', effective_until: null }],
    vehicle_assignment_schema_enabled: true, mr_addresses: [], })
  readHistory.mockResolvedValue({ site_id: '41', launch_id: 'a'.repeat(32), vehicle_id: '71', assignment_id: '81',
    kind: 'QUICK_PING', received_from: '2026-12-22T00:00:00.000Z', received_before: '2026-12-23T00:00:00.000Z',
    has_more: false, next_cursor: null, items: [{
      received_at: '2026-12-22T12:00:00.000Z', received_utc: '2026-12-22T12:00:00.000Z',
      source_id: '31', generation_id: '41', device_id: '21', address_id: '23', role: 'PRIMARY',
      vehicle_location: { status: 'AMBIGUOUS', vehicle_id: null, fleet_code: null, assignment_ids: ['81', '82'] },
      fact: { kind: 'QUICK_PING', outcome: 'REPLY', rtt_ms: 3, receipt_sha256: 'b'.repeat(64),
        origin: 'NATIVE_CAPTURE', task_id: '51', session_id: '61', capture_launch_id: 'c'.repeat(32), sequence: 0 },
      raw_ref: { kind: 'QUICK_PING', task_id: '51', collection_id: '61', sequence: 0,
        receipt_sha256: 'b'.repeat(64), capture_launch_id: 'c'.repeat(32) },
    }] })
  const wrapper = mount(NativeVehicleHistory, { props: { siteId: '41', launchId: 'a'.repeat(32) }, global: { stubs } })
  try {
    await flushPromises()
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(readHistory).toHaveBeenCalledWith(expect.objectContaining({
      siteId: '41', launchId: 'a'.repeat(32), vehicleId: '71', assignmentId: '81', kind: 'QUICK_PING',
    }), expect.any(AbortSignal))
    const state = wrapper.vm as unknown as { rows: NativeVehicleHistoryItem[] }
    expect(state.rows[0]?.vehicle_location.status).toBe('AMBIGUOUS')
    expect(state.rows[0]?.raw_ref.receipt_sha256).toBe('b'.repeat(64))
  } finally { wrapper.unmount() }
})

it('offers MR Channel Busy through the vehicle History product view', async () => {
  readCatalog.mockResolvedValue({ site_id: '41', launch_id: 'a'.repeat(32), stations: [], segments: [], homes: [],
    vehicles: [], vehicle_assignments: [], vehicle_assignment_schema_enabled: true, mr_addresses: [], })
  readHistory.mockResolvedValue({ site_id: '41', launch_id: 'a'.repeat(32), vehicle_id: '71', assignment_id: '81',
    kind: 'MR_CHANNEL_BUSY', received_from: '2026-12-22T00:00:00.000Z', received_before: '2026-12-23T00:00:00.000Z',
    has_more: false, next_cursor: null, items: [] })

  const wrapper = mount(NativeVehicleHistory, { props: { siteId: '41', launchId: 'a'.repeat(32) }, global: { stubs } })
  try {
    await flushPromises()
    expect(wrapper.find('option[value=\"MR_CHANNEL_BUSY\"]').text()).toBe('MR Channel Busy')
  } finally { wrapper.unmount() }
})
