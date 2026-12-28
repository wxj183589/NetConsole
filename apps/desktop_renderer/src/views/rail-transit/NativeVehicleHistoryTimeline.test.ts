// @vitest-environment happy-dom
import { defineComponent, h, type VNode } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import type { NativeVehicleHistoryItem, NativeVehicleHistoryPage } from '../../api/v2NativeVehicleHistory'
import type { RailBaseData } from '../../api/v2RailBaseData'
import NativeVehicleHistoryTimeline from './NativeVehicleHistoryTimeline.vue'

const requests = vi.hoisted(() => ({ catalog: vi.fn(), history: vi.fn(), raw: vi.fn(), quickPingRaw: vi.fn(), mrRaw: vi.fn() }))

vi.mock('../../api/v2NativeVehicleHistory', () => ({ getNativeVehicleHistory: requests.history }))
vi.mock('../../api/v2RailBaseData', () => ({ getRailBaseData: requests.catalog }))
vi.mock('../../api/v2CollectionHistory', () => ({
  getV2CollectionHistoryRawEvidence: requests.raw,
  getV2QuickPingHistoryRawEvidence: requests.quickPingRaw,
}))
vi.mock('../../api/v2NativeMrHistory', () => ({ getNativeMrArchiveRawEvidence: requests.mrRaw }))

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

const select = defineComponent({
  props: { modelValue: String },
  emits: ['update:modelValue', 'change'],
  setup(props, { emit, slots }) {
    return () => h('select', { value: props.modelValue, onChange: (event: Event) => {
      const value = (event.target as HTMLSelectElement).value
      emit('update:modelValue', value)
      emit('change', value)
    } }, slots.default?.())
  },
})

afterEach(() => vi.resetAllMocks())

it.each(['QUICK_PING', 'HEARTBEAT', 'MR_MESH_LINK', 'MR_MESH_SWITCH_HISTORY', 'MR_CHANNEL_BUSY'] as const)('reads %s Raw through the selected evidence route and displays its payload', async (kind) => {
  const pageEnd = new Date(Date.now() - 1_000)
  const pageStart = new Date(Date.now() - 23 * 60 * 60 * 1000)
  const receivedUtc = new Date(Date.now() - 60_000).toISOString()
  const receipt = 'b'.repeat(64)
  const captureLaunch = 'c'.repeat(32)
  const sequence = kind === 'QUICK_PING' ? 0 : 5
  const isMr = kind !== 'QUICK_PING' && kind !== 'HEARTBEAT'
  const reference = { kind, task_id: '31', collection_id: '32', receipt_sha256: receipt,
    ...(isMr ? { raw_locator: kind.toLowerCase() + '/session-32/1.raw' } : { sequence }),
    ...(kind === 'QUICK_PING' ? { capture_launch_id: captureLaunch } : {}) }
  const proof = { receipt_sha256: receipt, origin: 'NATIVE_CAPTURE', task_id: '31' }
  const fact: NativeVehicleHistoryItem['fact'] = isMr
    ? { ...proof, kind, outcome: 'RAW_ONLY', observation_semantics: 'RAW_ONLY_UNPARSED', session_id: '32',
        source_id: '5', generation_id: '6', observations: [] }
    : { ...proof, kind, outcome: 'REPLY', rtt_ms: 4, sequence,
        ...(kind === 'QUICK_PING' ? { session_id: '32', capture_launch_id: captureLaunch } : { run_id: '32' }) }
  const page: NativeVehicleHistoryPage = {
    site_id: '41',
    launch_id: binding.launchId,
    vehicle_id: '71',
    assignment_id: '81',
    kind,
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
      fact,
      raw_ref: reference,
    }],
    has_more: false,
    next_cursor: null,
  }
  requests.catalog.mockResolvedValue(assignmentCatalog)
  requests.history.mockResolvedValue(page)
  requests.raw.mockResolvedValue(new TextEncoder().encode('{"evidence":"verified"}'))
  requests.quickPingRaw.mockResolvedValue(new TextEncoder().encode('{"evidence":"verified"}'))
  requests.mrRaw.mockResolvedValue(new Uint8Array([0xd6, 0xd0, 0xce, 0xc4]))

  const wrapper = mount(NativeVehicleHistoryTimeline, {
    props: binding,
    global: { stubs: {
      ElButton: button, ElSelect: select, ElOption: { props: ['value', 'label'], template: '<option :value="value">{{ label }}</option>' },
      ElDatePicker: true, ElAlert: true, ElEmpty: true,
      ElTable: table, ElTableColumn: true, ElDialog: { template: '<div><slot /></div>' }, HistoryV2TimeNavigator: true,
    } },
  })

  try {
    await flushPromises()
    if (kind !== 'QUICK_PING') await wrapper.get('select[aria-label="History Facts 类型"]').setValue(kind)
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('[data-testid="native-vehicle-history-read-raw"]').trigger('click')
    await flushPromises()

    if (isMr) {
      expect(requests.mrRaw).toHaveBeenCalledExactlyOnceWith({ ...binding, deviceId: '21', addressId: '23', role: 'PRIMARY',
        operation: kind, taskId: '31', sessionId: '32', receiptSha256: receipt }, expect.any(AbortSignal))
      expect(wrapper.text()).toContain('中文')
    } else {
      if (kind === 'QUICK_PING') expect(requests.quickPingRaw).toHaveBeenCalledExactlyOnceWith(binding, reference, expect.any(AbortSignal))
      else expect(requests.raw).toHaveBeenCalledExactlyOnceWith(binding, '31', receipt, expect.any(AbortSignal))
      expect(wrapper.text()).toContain('{"evidence":"verified"}')
    }
    expect(requests.quickPingRaw).toHaveBeenCalledTimes(kind === 'QUICK_PING' ? 1 : 0)
    expect(requests.raw).toHaveBeenCalledTimes(kind === 'HEARTBEAT' ? 1 : 0)
    expect(requests.mrRaw).toHaveBeenCalledTimes(isMr ? 1 : 0)
    expect(wrapper.text()).toContain('task 31')
  } finally {
    wrapper.unmount()
  }
})
