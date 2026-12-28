// @vitest-environment happy-dom
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import type { NativeVehicleHistoryItem, NativeVehicleHistoryPage, NativeVehicleHistoryQuery } from '../../api/v2NativeVehicleHistory'
import type { RailBaseData } from '../../api/v2RailBaseData'
import NativeVehicleQualityHistory from './NativeVehicleQualityHistory.vue'

const api = vi.hoisted(() => ({ catalog: vi.fn(), history: vi.fn(), startExport: vi.fn() }))
const exportCoordinator = vi.hoisted(() => ({
  submitExportAfterDestinationSelected: vi.fn(), hasActiveExportAction: vi.fn(() => false),
}))
vi.mock('../../api/v2RailBaseData', () => ({ getRailBaseData: api.catalog }))
vi.mock('../../api/v2NativeVehicleHistory', () => ({
  getNativeVehicleHistory: api.history, startNativeVehicleQualityHistoryExport: api.startExport,
}))
vi.mock('../../composables/useUserSelectedExport', () => ({ useUserSelectedExport: () => exportCoordinator }))

const binding = { siteId: '41', launchId: 'a'.repeat(32) }
const catalog = {
  site_id: '41', launch_id: binding.launchId, stations: [], segments: [], homes: [],
  vehicles: [{ vehicle_id: '71', fleet_code: 'T-071', home_org_id: null, home_name: null }],
  vehicle_assignments: [{ assignment_id: '81', vehicle_id: '71', fleet_code: 'T-071', device_id: '21',
    device_name: 'MR-21', address_id: '23', address: '192.0.2.2', role: 'PRIMARY',
    effective_from: '2026-12-22T00:00:00.000Z', effective_until: null }],
  vehicle_assignment_schema_enabled: true, mr_addresses: [],
} as unknown as RailBaseData

function probe(query: NativeVehicleHistoryQuery, options: {
  taskId: string; outcome: 'REPLY' | 'NO_REPLY'; rtt: number | null; origin?: string;
  assignment?: 'MATCHED' | 'AMBIGUOUS' | 'UNASSIGNED';
}): NativeVehicleHistoryItem {
  const received = new Date(Date.parse(query.receivedFrom) + 1_000).toISOString()
  const receipt = options.taskId.padStart(64, 'b')
  const taskId = options.taskId
  const sessionId = String(Number(taskId) + 1)
  const captureLaunchId = 'c'.repeat(32)
  const proof = query.kind === 'QUICK_PING'
    ? { session_id: sessionId, capture_launch_id: captureLaunchId, sequence: 0 as const }
    : { run_id: sessionId, sequence: '1' }
  const rawSequence = query.kind === 'QUICK_PING' ? 0 as const : '1'
  return {
    received_at: received, received_utc: received, source_id: '5', generation_id: '6', device_id: '21', address_id: '23',
    role: 'PRIMARY',
    vehicle_location: options.assignment === 'AMBIGUOUS'
      ? { status: 'AMBIGUOUS', vehicle_id: null, fleet_code: null, assignment_ids: ['81', '82'] }
      : options.assignment === 'UNASSIGNED'
        ? { status: 'UNASSIGNED', vehicle_id: null, fleet_code: null, assignment_ids: [] }
        : { status: 'MATCHED', vehicle_id: '71', fleet_code: 'T-071', assignment_ids: ['81'] },
    fact: { kind: query.kind, outcome: options.outcome, rtt_ms: options.rtt, receipt_sha256: receipt,
      origin: options.origin ?? 'NATIVE_CAPTURE', task_id: taskId, ...proof },
    raw_ref: { kind: query.kind, task_id: taskId, collection_id: sessionId, sequence: rawSequence, receipt_sha256: receipt,
      ...(query.kind === 'QUICK_PING' ? { capture_launch_id: captureLaunchId } : {}) },
  } as NativeVehicleHistoryItem
}

function page(query: NativeVehicleHistoryQuery, items: NativeVehicleHistoryItem[], nextCursor: NativeVehicleHistoryPage['next_cursor'] = null): NativeVehicleHistoryPage {
  return { site_id: query.siteId, launch_id: query.launchId, vehicle_id: query.vehicleId, assignment_id: query.assignmentId,
    kind: query.kind, received_from: query.receivedFrom, received_before: query.receivedBefore, items,
    has_more: Boolean(nextCursor), next_cursor: nextCursor }
}

const button = defineComponent({
  props: { loading: Boolean, disabled: Boolean, type: String },
  emits: ['click'],
  setup(props, { emit, slots }) {
    return () => h('button', { type: props.type ?? 'button', disabled: props.disabled || props.loading,
      onClick: () => emit('click') }, slots.default?.())
  },
})
const select = defineComponent({
  props: { modelValue: String },
  emits: ['update:modelValue'],
  setup(props, { emit, slots }) {
    return () => h('select', { value: props.modelValue, onChange: event => emit('update:modelValue', (event.target as HTMLSelectElement).value) }, slots.default?.())
  },
})
const datePicker = defineComponent({
  props: { modelValue: Array },
  emits: ['update:modelValue'],
  setup(_props, { emit }) {
    return () => h('button', { type: 'button', 'data-testid': 'set-32-day-range', onClick: () => {
      const start = new Date('2026-01-01T00:00:00Z')
      emit('update:modelValue', [start, new Date(start.getTime() + 32 * 86_400_000)])
    } })
  },
})
const table = defineComponent({
  props: { data: { type: Array, default: () => [] }, columns: { type: Array, default: () => [] } },
  setup(props, { slots }) {
    return () => h('table', { 'data-testid': 'quality-summary' }, (props.data as Record<string, unknown>[]).map(row =>
      h('tr', (props.columns as { key: string; label: string }[]).map(column => h('td', { 'data-label': column.label },
        slots['cell-' + column.key]?.({ row }) ?? String(row[column.key]))))))
  },
})

function mountPage() {
  api.catalog.mockResolvedValue(catalog)
  return mount(NativeVehicleQualityHistory, {
    props: binding,
    global: { stubs: {
      ElSelect: select, ElOption: { props: ['value', 'label'], template: '<option :value="value">{{ label }}</option>' },
      ElDatePicker: datePicker, ElButton: button, ElAlert: { props: ['title'], template: '<p role="alert">{{ title }}</p>' },
      NcDataTable: table,
    } },
  })
}
afterEach(() => vi.resetAllMocks())

it('summarizes one verified page and replaces its statistics after cursor pagination', async () => {
  api.history.mockImplementation(async (query: NativeVehicleHistoryQuery) => query.cursor
    ? page(query, [probe(query, { taskId: '61', outcome: 'REPLY', rtt: 33 })])
    : page(query, [
      probe(query, { taskId: '31', outcome: 'REPLY', rtt: 0 }),
      probe(query, { taskId: '32', outcome: 'NO_REPLY', rtt: null, origin: 'MACHINE_RETURN' }),
      probe(query, { taskId: '33', outcome: 'NO_REPLY', rtt: null, assignment: 'AMBIGUOUS' }),
      probe(query, { taskId: '34', outcome: 'REPLY', rtt: 99, assignment: 'UNASSIGNED' }),
    ], { received_utc: '2026-12-22T12:00:00.000Z', collection_id: '33', sequence: 0 }))
  const wrapper = mountPage()
  try {
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    const summary = wrapper.get('[data-testid="quality-summary"]')
    expect(summary.findAll('tr').map(row => row.findAll('td').map(cell => cell.text()))).toEqual([
      ['本机采集 · Source 5 · Generation 6', '1', '0', '0.0%', '1', '0.0 ms', '0.0 ms'],
      ['其他电脑回传 · Source 5 · Generation 6', '1', '1', '100.0%', '0', '—', '—'],
    ])
    expect(wrapper.text()).toContain('本页核验证据 4 条 · 归属冲突 1 条 · 未归属 1 条')
    expect(wrapper.text()).toContain('第 1 页')
    await wrapper.get('.pages button:last-child').trigger('click')
    await flushPromises()
    expect(api.history).toHaveBeenCalledTimes(2)
    expect(api.history.mock.calls[1]?.[0].cursor).toEqual({ received_utc: '2026-12-22T12:00:00.000Z', collection_id: '33', sequence: 0 })
    expect(wrapper.text()).toContain('第 2 页 · 本页核验证据 1 条')
    expect(wrapper.get('[data-testid="quality-summary"]').text()).not.toContain('其他电脑回传')
  } finally { wrapper.unmount() }
})

it('uses Heartbeat reply outcomes and counts only its valid nonnegative RTT samples', async () => {
  api.history.mockImplementation(async (query: NativeVehicleHistoryQuery) => page(query, [
    probe(query, { taskId: '41', outcome: 'NO_REPLY', rtt: null }),
    probe(query, { taskId: '42', outcome: 'REPLY', rtt: 14.5 }),
  ]))
  const wrapper = mountPage()
  try {
    await flushPromises()
    await wrapper.get('select[aria-label="探测类型"]').setValue('HEARTBEAT')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(api.history.mock.calls[0]?.[0]).toMatchObject({ kind: 'HEARTBEAT', limit: 32 })
    expect(wrapper.get('[data-testid="quality-summary"]').findAll('tr')[0]?.findAll('td').map(cell => cell.text()))
      .toEqual(['本机采集 · Source 5 · Generation 6', '2', '1', '50.0%', '1', '14.5 ms', '14.5 ms'])
  } finally { wrapper.unmount() }
})

it('does not submit an Export Task when Save As is cancelled', async () => {
  api.history.mockImplementation(async query => page(query, [probe(query, { taskId: '52', outcome: 'REPLY', rtt: 4 })]))
  exportCoordinator.submitExportAfterDestinationSelected.mockResolvedValue({ status: 'cancelled' })
  const wrapper = mountPage()
  try {
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('[data-testid="native-vehicle-quality-history-export"]').trigger('click')
    await flushPromises()
    expect(exportCoordinator.submitExportAfterDestinationSelected).toHaveBeenCalledWith(expect.objectContaining({
      action: 'rail.native_vehicle_quality_history',
      context: expect.objectContaining({ siteId: '41', launchId: binding.launchId, vehicleId: '71', assignmentId: '81' }),
      taskId: expect.any(Function),
    }))
    expect(api.startExport).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it('submits the selected scope through the shared Export Task flow', async () => {
  api.history.mockImplementation(async query => page(query, [probe(query, { taskId: '53', outcome: 'REPLY', rtt: 6 })]))
  api.startExport.mockResolvedValue({ task_id: 'task-1', status: 'RUNNING', action: 'export' })
  exportCoordinator.submitExportAfterDestinationSelected.mockImplementation(async options => {
    await options.submit()
    return { status: 'started' }
  })
  const wrapper = mountPage()
  try {
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('[data-testid="native-vehicle-quality-history-export"]').trigger('click')
    await flushPromises()
    const selected = api.history.mock.calls[0]![0] as NativeVehicleHistoryQuery
    expect(api.startExport).toHaveBeenCalledWith(expect.objectContaining({
      siteId: selected.siteId, launchId: selected.launchId, vehicleId: selected.vehicleId,
      assignmentId: selected.assignmentId, kind: selected.kind,
      receivedFrom: selected.receivedFrom, receivedBefore: selected.receivedBefore,
    }))
    expect(exportCoordinator.submitExportAfterDestinationSelected).toHaveBeenCalledWith(expect.objectContaining({
      suggestedName: 'V2_native_vehicle_quality_history.csv',
      taskId: expect.any(Function),
    }))
  } finally { wrapper.unmount() }
})

it('invalidates stale pages and refuses a requested window longer than 31 days', async () => {
  let resolvePending!: (value: NativeVehicleHistoryPage) => void
  const pending = new Promise<NativeVehicleHistoryPage>(done => { resolvePending = done })
  api.history.mockImplementationOnce(() => pending).mockImplementation(async query => page(query, [probe(query, { taskId: '52', outcome: 'NO_REPLY', rtt: null })]))
  const wrapper = mountPage()
  try {
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    const signal = api.history.mock.calls[0]?.[1] as AbortSignal
    await wrapper.get('select[aria-label="探测类型"]').setValue('HEARTBEAT')
    expect(signal.aborted).toBe(true)
    resolvePending(page(api.history.mock.calls[0]![0], []))
    await flushPromises()
    expect(wrapper.find('[data-testid="quality-summary"]').exists()).toBe(false)
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(api.history.mock.calls[1]?.[0].kind).toBe('HEARTBEAT')
    expect(wrapper.text()).toContain('第 1 页 · 本页核验证据 1 条')
    await wrapper.get('[data-testid="set-32-day-range"]').trigger('click')
    await wrapper.get('form').trigger('submit')
    expect(wrapper.get('[role="alert"]').text()).toContain('不超过 31 天')
    expect(api.history).toHaveBeenCalledTimes(2)
  } finally { wrapper.unmount() }
})
