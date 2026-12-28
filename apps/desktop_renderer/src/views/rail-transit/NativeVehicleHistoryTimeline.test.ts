// @vitest-environment happy-dom
import { defineComponent, h, type VNode } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import type { NativeVehicleHistoryPage } from '../../api/v2NativeVehicleHistory'
import type { RailBaseData } from '../../api/v2RailBaseData'
import NativeVehicleHistoryTimeline from './NativeVehicleHistoryTimeline.vue'

const requests = vi.hoisted(() => ({ catalog: vi.fn(), history: vi.fn(), raw: vi.fn() }))

vi.mock('../../api/v2NativeVehicleHistory', () => ({ getNativeVehicleHistory: requests.history }))
vi.mock('../../api/v2RailBaseData', () => ({ getRailBaseData: requests.catalog }))
vi.mock('../../api/v2CollectionHistory', () => ({ getV2CollectionHistoryRawEvidence: requests.raw }))

const binding = { siteId: '41', launchId: 'a'.repeat(32) }
const assignmentCatalog = {
  site_id: '41',
  launch_id: binding.launchId,
  stations: [],
  segments: [],
  homes: [],
  vehicles: [{ vehicle_id: '71', fleet_code: 'T-071', home_org_id: null, home_name: null }],
  vehicle_assignments: [{ assignment_id: '81', vehicle_id: '71', fleet_code: 'T-071', device_id: '21',
    device_name: 'MR-21', address_id: '23', address: '192.0.2.2', role: 'PRIMARY',
    effective_from: '2026-12-22T00:00:00.000Z', effective_until: null }],
  vehicle_assignment_schema_enabled: true,
  mr_addresses: [],
} as unknown as RailBaseData

const button = defineComponent({
  props: { type: String },
  emits: ['click'],
  setup(props, { emit, slots }) {
    return () => h('button', { type: props.type ?? 'button', onClick: (event: MouseEvent) => emit('click', event) }, slots.default?.())
  },
})

const table = defineComponent({
  props: { data: { type: Array, default: () => [] } },
  setup(props, { slots }) {
    return () => h('div', props.data.flatMap(row => (slots.default?.() ?? []).map(column => {
      const children = column.children as { default?: (scope: { row: unknown }) => VNode } | null
      return h('div', children?.default?.({ row }))
    })))
  },
})

afterEach(() => vi.resetAllMocks())

it('reads the selected event Raw through the verified evidence API and displays its payload', async () => {
  const pageEnd = new Date(Date.now() - 1_000)
  const pageStart = new Date(Date.now() - 23 * 60 * 60 * 1000)
  const receivedUtc = new Date(Date.now() - 60_000).toISOString()
  const receipt = 'b'.repeat(64)
  const page: NativeVehicleHistoryPage = {
    site_id: '41',
    launch_id: binding.launchId,
    vehicle_id: '71',
    assignment_id: '81',
    kind: 'QUICK_PING',
    received_from: pageStart.toISOString(),
    received_before: pageEnd.toISOString(),
    items: [{
      received_at: receivedUtc,
      received_utc: receivedUtc,
      source_id: '5',
      generation_id: '6',
      device_id: '21',
      address_id: '23',
      role: 'PRIMARY',
      vehicle_location: { status: 'MATCHED', vehicle_id: '71', fleet_code: 'T-071', assignment_ids: ['81'] },
      fact: { kind: 'QUICK_PING', outcome: 'REPLY', rtt_ms: 4, receipt_sha256: receipt, origin: 'NATIVE_CAPTURE', task_id: '31', sequence: 0 },
      raw_ref: { kind: 'QUICK_PING', task_id: '31', collection_id: '32', sequence: 0, receipt_sha256: receipt },
    }],
    has_more: false,
    next_cursor: null,
  }
  requests.catalog.mockResolvedValue(assignmentCatalog)
  requests.history.mockResolvedValue(page)
  requests.raw.mockResolvedValue(new TextEncoder().encode('{"evidence":"verified"}'))

  const wrapper = mount(NativeVehicleHistoryTimeline, {
    props: binding,
    global: { stubs: {
      ElButton: button, ElSelect: true, ElOption: true, ElDatePicker: true, ElAlert: true, ElEmpty: true,
      ElTable: table, ElTableColumn: true, ElDialog: { template: '<div><slot /></div>' }, HistoryV2TimeNavigator: true,
    } },
  })

  try {
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('[data-testid="native-vehicle-history-read-raw"]').trigger('click')
    await flushPromises()

    expect(requests.raw).toHaveBeenCalledWith(binding, '31', receipt, expect.any(AbortSignal))
    expect(wrapper.text()).toContain('{"evidence":"verified"}')
    expect(wrapper.text()).toContain('task 31')
  } finally {
    wrapper.unmount()
  }
})
