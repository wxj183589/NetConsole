// @vitest-environment happy-dom
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import type { NativeVehicleHistoryItem, NativeVehicleHistoryPage, NativeVehicleHistoryQuery } from '../../api/v2NativeVehicleHistory'
import type { RailBaseData } from '../../api/v2RailBaseData'
import NativeVehicleQualityHistory from './NativeVehicleQualityHistory.vue'

const api = vi.hoisted(() => ({ catalog: vi.fn(), history: vi.fn(), chooseExport: vi.fn(), request: vi.fn(), download: vi.fn() }))
vi.mock('../../api/client', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/client')>(), apiRequest: api.request,
}))
vi.mock('../../platform/runtime', async importOriginal => ({
  ...await importOriginal<typeof import('../../platform/runtime')>(), downloadBackendResource: api.download,
}))
vi.mock('../../api/v2RailBaseData', () => ({ getRailBaseData: api.catalog }))
vi.mock('../../api/v2NativeVehicleHistory', () => ({ getNativeVehicleHistory: api.history }))
vi.mock('../../composables/useUserSelectedExport', async importOriginal => ({
  ...await importOriginal<typeof import('../../composables/useUserSelectedExport')>(),
  submitExportAfterDestinationSelected: api.chooseExport,
}))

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
  assignment?: 'MATCHED' | 'AMBIGUOUS' | 'UNASSIGNED'; received?: string;
}): NativeVehicleHistoryItem {
  const received = options.received ?? new Date(Date.parse(query.receivedFrom) + 1_000).toISOString()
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
function datePicker(selectedRange: [string, string]) {
  return defineComponent({
    props: { modelValue: Array },
    emits: ['update:modelValue'],
    setup(_props, { emit }) {
      return () => h('button', { type: 'button', 'data-testid': 'set-range',
        onClick: () => emit('update:modelValue', selectedRange.map(value => new Date(value))) })
    },
  })
}
const table = defineComponent({
  props: { tableId: String, data: { type: Array, default: () => [] }, columns: { type: Array, default: () => [] } },
  setup(props, { slots }) {
    return () => h('table', { 'data-testid': props.tableId === 'vehicle-probe-quality-history' ? 'quality-summary' : props.tableId }, (props.data as Record<string, unknown>[]).map(row =>
      h('tr', (props.columns as { key: string; label: string }[]).map(column => h('td', { 'data-label': column.label },
        slots['cell-' + column.key]?.({ row }) ?? String(row[column.key]))))))
  },
})

function mountPage(options: { range?: [string, string]; effectiveUntil?: string; assignments?: RailBaseData['vehicle_assignments'] } = {}) {
  const assignments = options.assignments ?? (options.effectiveUntil
    ? [{ ...catalog.vehicle_assignments[0], effective_until: options.effectiveUntil }]
    : catalog.vehicle_assignments)
  api.catalog.mockResolvedValue({ ...catalog, vehicle_assignments: assignments })
  return mount(NativeVehicleQualityHistory, {
    props: binding,
    global: { stubs: {
      ElSelect: select, ElOption: { props: ['value', 'label'], template: '<option :value="value">{{ label }}</option>' },
      ElDatePicker: datePicker(options.range ?? ['2026-01-01T00:00:00Z', '2026-02-02T00:00:00Z']),
      ElButton: button, ElAlert: { props: ['title'], template: '<p role="alert">{{ title }}</p>' },
      NcDataTable: table,
    } },
  })
}
afterEach(() => { vi.resetAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers() })

async function verifiedRaw(payload: string, receipt: string): Promise<Response> {
  const bytes = new TextEncoder().encode(payload)
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))
  return new Response(bytes, { headers: {
    'cache-control': 'no-store', 'x-netconsole-raw-receipt-sha256': receipt,
    'x-netconsole-raw-payload-sha256': Array.from(digest, byte => byte.toString(16).padStart(2, '0')).join(''),
  } })
}

it('replays only the clicked native Heartbeat slot under its exact assignment address and role', async () => {
  const primary = catalog.vehicle_assignments[0]!
  const backup = { ...primary, assignment_id: '82', address_id: '24', address: '192.0.2.3', role: 'BACKUP' as const }
  const nativeApi = await vi.importActual<typeof import('../../api/v2NativeVehicleHistory')>('../../api/v2NativeVehicleHistory')
  api.history.mockImplementation(nativeApi.getNativeVehicleHistory)
  const received = '2026-12-25T01:02:03.456Z'
  const selectedReceipt = '52'.padStart(64, 'b')
  const otherReceipt = '51'.padStart(64, 'b')
  api.request.mockImplementation(async (path: string) => {
    const url = new URL(path, 'http://localhost')
    expect(url.pathname).toBe('/api/v2/integer/history-index/vehicle-assignment')
    const params = url.searchParams
    expect(Object.fromEntries(params)).toMatchObject({ site_id: '41', requested_launch_id: binding.launchId,
      vehicle_id: '71', assignment_id: '82', kind: 'HEARTBEAT' })
    const query = { ...binding, assignmentId: '82', vehicleId: '71', kind: 'HEARTBEAT' as const,
      receivedFrom: params.get('received_from')!, receivedBefore: params.get('received_before')! }
    const rows = [probe(query, { taskId: '52', outcome: 'REPLY', rtt: 4, received }),
      probe(query, { taskId: '54', outcome: 'NO_REPLY', rtt: null, received: '2026-12-25T01:02:04.456Z', origin: 'MACHINE_RETURN' })]
    return page(query, rows.map(row => ({ ...row, source_id: 5, generation_id: 6, device_id: 21, address_id: 24, role: backup.role,
      raw_ref: { ...row.raw_ref, collection_id: Number(row.raw_ref.collection_id), sequence: 1 },
      fact: { ...row.fact, run_id: Number(row.raw_ref.collection_id), sequence: 1 } as NativeVehicleHistoryItem['fact'],
      vehicle_location: { ...row.vehicle_location, assignment_ids: ['82'] },
    })))
  })
  const fetchRaw = vi.fn<(path: string, options: RequestInit) => Promise<Response>>()
    .mockImplementationOnce(() => verifiedRaw('wrong address bytes', otherReceipt))
    .mockImplementationOnce(() => verifiedRaw('matching backup bytes', selectedReceipt))
  vi.stubGlobal('fetch', fetchRaw)
  const wrapper = mountPage({ range: ['2026-12-23T00:00:00Z', '2026-12-26T00:00:00Z'], assignments: [primary, backup] })
  try {
    await flushPromises()
    await wrapper.get('[aria-label="车辆与 MR 地址分配"]').setValue('82')
    await wrapper.get('[aria-label="探测类型"]').setValue('HEARTBEAT')
    await wrapper.get('[data-testid="set-range"]').trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    const table = wrapper.get('[aria-label="本页探测明细"]')
    expect(table.findAll('tr')).toHaveLength(2)
    expect(table.findAll('button')).toHaveLength(1)
    await table.get('button').trigger('click')
    const raw = wrapper.get('[aria-label="车辆探测 Raw"]')
    await vi.waitFor(() => expect(raw.get('[role="alert"]').text()).toContain('SHA-256'))
    expect(raw.text()).not.toContain('wrong address bytes')
    await table.get('button').trigger('click')
    await vi.waitFor(() => expect(raw.get('pre').text()).toBe('matching backup bytes'))
    expect(raw.text()).toContain('任务 52 · 序号 1')
    expect(fetchRaw).toHaveBeenCalledTimes(2)
    for (const [path] of fetchRaw.mock.calls) {
      const url = new URL(path, 'http://localhost')
      expect(url.pathname).toBe('/api/v2/integer/history-index/heartbeat-fact/raw')
      expect(Object.fromEntries(url.searchParams)).toEqual({ site_id: '41', requested_launch_id: binding.launchId,
        run_id: '53', sequence: '1', source_id: '5', generation_id: '6', device_id: '21', address_id: '24',
        role: 'BACKUP', received_utc: received, receipt_sha256: selectedReceipt })
    }
  } finally { wrapper.unmount() }
})

it.each(['site', 'window'] as const)('does not display Quick Ping Raw when the %s changes during replay', async change => {
  vi.setSystemTime(new Date('2026-12-28T00:00:00Z'))
  api.history.mockImplementation(async (query: NativeVehicleHistoryQuery) => page(query, [probe(query, { taskId: '51', outcome: 'REPLY', rtt: 2 })]))
  let finish!: (response: Response) => void
  const fetchRaw = vi.fn((_path: string, _options: RequestInit) => new Promise<Response>(resolve => { finish = resolve }))
  vi.stubGlobal('fetch', fetchRaw)
  const wrapper = mountPage({ range: ['2026-12-24T00:00:00Z', '2026-12-26T00:00:00Z'] })
  try {
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('[aria-label="本页探测明细"] button').trigger('click')
    expect(wrapper.get('[aria-label="车辆探测 Raw"]').text()).toContain('正在读取并核验')
    const [path, options] = fetchRaw.mock.calls[0]!
    const url = new URL(path, 'http://localhost')
    const receipt = '51'.padStart(64, 'b')
    expect(url.pathname).toBe('/api/v2/integer/quick-ping/history/51/raw')
    expect(Object.fromEntries(url.searchParams)).toEqual({ site_id: '41', launch_id: binding.launchId,
      prior_launch_id: 'c'.repeat(32), session_id: '52', probe_sequence: '0', receipt_sha256: receipt })
    if (change === 'site') {
      api.catalog.mockResolvedValue({ ...catalog, site_id: '42' })
      await wrapper.setProps({ siteId: '42' })
    } else {
      await wrapper.get('[data-testid="set-range"]').trigger('click')
    }
    expect(options.signal?.aborted).toBe(true)
    finish(await verifiedRaw('old window bytes', receipt))
    await flushPromises()
    expect(wrapper.find('[aria-label="车辆探测 Raw"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('old window bytes')
  } finally { wrapper.unmount() }
})

const exportRoute = '/api/v2/integer/vehicle-quality/exports'
const exportScope = { site_id: binding.siteId, launch_id: binding.launchId }
const exportArtifact = {
  artifact_id: '92', display_name: '车辆通信质量报告.xlsx', api_path: `${exportRoute}/92/artifacts/92`,
  query: { site_id: binding.siteId, requested_launch_id: binding.launchId },
  media_type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', size_bytes: 4096, sha256: 'd'.repeat(64),
}
const exportRecord = {
  ...exportScope, task_id: '92', origin_launch_id: '9'.repeat(32), status: 'COMPLETED', artifact_download: exportArtifact,
  selection: { vehicle_id: '71', assignment_id: '81', kind: 'QUICK_PING',
    received_from: '2026-12-22T01:00:00.000Z', received_before: '2026-12-22T02:00:00.000Z' },
}
const exportEvidence = {
  received_from: '2026-12-22T01:10:00.000Z', received_before: '2026-12-22T01:50:00.000Z', observation_count: 0,
}

it('distinguishes verified empty exports from older records and re-saves the chosen exact artifact', async () => {
  const second = { ...exportRecord, task_id: '91', artifact_download: { ...exportArtifact, artifact_id: '91',
    api_path: `${exportRoute}/91/artifacts/91`, sha256: 'e'.repeat(64) }, selection: { ...exportRecord.selection,
    vehicle_id: '70', assignment_id: '80', kind: 'HEARTBEAT', received_from: '2026-12-23T01:00:00.000Z',
    received_before: '2026-12-23T02:00:00.000Z' } }
  const legacy = { ...exportRecord, task_id: '90', artifact_download: { ...exportArtifact, artifact_id: '90',
    api_path: `${exportRoute}/90/artifacts/90`, sha256: 'f'.repeat(64) } }
  api.request.mockResolvedValue({ ...exportScope, items: [
    { ...exportRecord, artifact_evidence: exportEvidence },
    { ...second, artifact_evidence: { received_from: second.selection.received_from,
      received_before: second.selection.received_before, observation_count: 7 } },
    legacy,
  ], next_before_task_id: null })
  api.download.mockResolvedValue({ status: 'saved' })
  const wrapper = mountPage()
  try {
    await flushPromises()
    await wrapper.findAll('button').find(element => element.text() === '导出记录')!.trigger('click')
    await flushPromises()
    const rows = wrapper.get('[aria-label="车辆探测报告导出记录"]').findAll('li')
    expect(rows[0]?.text()).toContain('车辆 #71 · 地址分配 #81')
    expect(rows[0]?.text()).toContain('Quick Ping')
    expect(rows[0]?.text()).toContain('请求接收时间 UTC 2026-12-22T01:00:00.000Z')
    expect(rows[0]?.text()).toContain('实际接收时间 UTC 2026-12-22T01:10:00.000Z 至 2026-12-22T01:50:00.000Z')
    expect(rows[0]?.text()).toContain('已核验观测 0 条')
    expect(rows[1]?.text()).toContain('车辆 #70 · 地址分配 #80')
    expect(rows[1]?.text()).toContain('Heartbeat')
    expect(rows[1]?.text()).toContain('2026-12-23T02:00:00.000Z')
    expect(rows[1]?.text()).toContain('实际接收时间同请求范围 · 已核验观测 7 条')
    expect(rows[2]?.text()).toContain('实际接收时间与观测数未知')
    await rows[1]!.get('button').trigger('click')
    await flushPromises()
    expect(api.download).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      apiPath: second.artifact_download.api_path, query: second.artifact_download.query,
      expectedSha256: second.artifact_download.sha256, expectedSizeBytes: second.artifact_download.size_bytes,
    }))
  } finally { wrapper.unmount() }
})

it.each([
  { artifact_evidence: { ...exportEvidence, received_from: '2026-12-22T00:59:00.000Z' } },
  { artifact_evidence: { ...exportEvidence, observation_count: -1 } },
  { artifact_evidence: exportEvidence, status: 'FAILED', artifact_download: null },
])('rejects invalid evidence for an export record (%j)', async fields => {
  api.request.mockResolvedValue({ ...exportScope, items: [{ ...exportRecord, ...fields }], next_before_task_id: null })
  const wrapper = mountPage()
  try {
    await flushPromises()
    await wrapper.findAll('button').find(element => element.text() === '导出记录')!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('报告制品的证据范围或条数无效')
    expect(wrapper.find('[aria-label="车辆探测报告导出记录"]').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it.each([undefined, { ...exportRecord.selection, received_before: '2026-12-22T00:00:00.000Z' }])('rejects unusable persisted export scope (%j)', async selection => {
  api.request.mockResolvedValue({ ...exportScope, items: [{ ...exportRecord, selection }], next_before_task_id: null })
  const wrapper = mountPage()
  try {
    await flushPromises()
    await wrapper.findAll('button').find(element => element.text() === '导出记录')!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('报告范围')
    expect(wrapper.find('[aria-label="车辆探测报告导出记录"]').exists()).toBe(false)
    expect(api.download).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it('keeps verified report-time AP location distinct from receipt time across CW pages', async () => {
  const range: [string, string] = ['2026-12-24T00:00:00.000Z', '2026-12-24T01:00:00.000Z']
  const event = {
    source: 'SYSLOG', timestamp_ns: '1798070400987654321', timestamp: '2026-12-24T00:00:00.987654321Z',
    time_semantic: 'receive_time', event_type: 'ACTIVE_LINK_SWITCH', state: 'PARSED',
    outcome: null, rtt_ms: null, observations: [], raw_reference: { task_id: '31' },
  }
  const position = {
    status: 'MATCHED', reason: 'EVENT_TIME_FIT_AP_AND_RAIL_SEGMENT_VERIFIED', ap_device_id: '9007199254740993',
    segment_id: 31, from_station_id: 41, to_station_id: 42, event_time_ns: '1798070400123456789',
    mac_evidence: { period_id: '9007199254740995' },
  }
  api.request.mockImplementation(async (path: string) => {
    const url = new URL(path, 'http://localhost')
    expect(url.pathname).toBe('/api/v2/integer/vehicle-quality/cross-source')
    const next = url.searchParams.has('after')
    expect(url.searchParams.get('include_stats')).toBe(next ? 'false' : 'true')
    return {
      model: 'netconsole-v2-cross-source-vehicle-quality', schema_version: 1,
      site_id: '41', launch_id: binding.launchId, vehicle_id: '71', assignment_id: '81',
      received_from: range[0], received_before: range[1], sources: ['SYSLOG'],
      source_status: { SYSLOG: { state: 'AVAILABLE', count: 3 } }, stats_complete: !next,
      stats: next ? null : { SYSLOG: { count: 3, valid_observations: 3, replies: 0, no_replies: 0,
        unknown: 0, error: 0, coverage_minutes: 1, window_minutes: 60,
        position_evidence: { matched: 1, ambiguous: 1, unknown: 1 } } },
      events: next ? [{ ...event, event_id: 'syslog:3', details: { position_evidence: position } }] : [
        { ...event, event_id: 'syslog:1', details: {} },
        { ...event, event_id: 'syslog:2', details: { position_evidence: { ...position, status: 'AMBIGUOUS', reason: 'FIT_AP_RADIO_AMBIGUOUS' } } },
      ],
      has_more: !next, next_cursor: next ? null : 'cursor-2',
    }
  })
  const wrapper = mountPage({ range })
  try {
    await flushPromises()
    await wrapper.get('[aria-label="探测类型"]').setValue('CROSS_SOURCE')
    await wrapper.get('[data-testid="set-range"]').trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('nav[aria-label="跨来源车辆通信质量分页"] button').trigger('click')
    await flushPromises()
    const timeline = wrapper.get('[data-testid="vehicle-cross-source-quality-events"]')
    const cells = (label: string) => timeline.findAll('[data-label="' + label + '"]').map(cell => cell.text())
    expect(cells('位置状态')).toEqual(['UNKNOWN', 'AMBIGUOUS', 'MATCHED'])
    expect(cells('位置证据说明').slice(1)).toEqual(['FIT_AP_RADIO_AMBIGUOUS', 'EVENT_TIME_FIT_AP_AND_RAIL_SEGMENT_VERIFIED'])
    expect(cells('实际位置')).toEqual(['—', '—', 'AP 9007199254740993 · 区间 31（端站 41 / 42）'])
    expect(cells('报告事件时间 UTC')).toEqual(['—', '—', '2026-12-24T00:00:00.123456789Z'])
    expect(cells('事件时间 UTC')).toEqual(Array(3).fill('2026-12-24T00:00:00.987654321Z'))
    expect(cells('MAC 有效期 ID')).toEqual(['—', '—', '9007199254740995'])
    expect(wrapper.get('[data-label="位置证据（已核证/冲突/未知）"]').text()).toBe('1 / 1 / 1')
  } finally { wrapper.unmount() }
})

it('rejects a duplicate event returned after a cross-source cursor', async () => {
  const range: [string, string] = ['2026-12-24T00:00:00.000Z', '2026-12-24T01:00:00.000Z']
  const event = {
    source: 'SYSLOG', timestamp_ns: '1798070400987654321', timestamp: '2026-12-24T00:00:00.987654321Z',
    time_semantic: 'receive_time', event_type: 'ACTIVE_LINK_SWITCH', state: 'PARSED', outcome: null, rtt_ms: null,
    details: {}, observations: [], raw_reference: { task_id: '31' },
  }
  api.request.mockImplementation(async (path: string) => {
    const url = new URL(path, 'http://localhost')
    const next = url.searchParams.has('after')
    return {
      model: 'netconsole-v2-cross-source-vehicle-quality', schema_version: 1,
      site_id: '41', launch_id: binding.launchId, vehicle_id: '71', assignment_id: '81',
      received_from: range[0], received_before: range[1], sources: ['SYSLOG'],
      source_status: { SYSLOG: { state: 'AVAILABLE', count: 1 } }, stats_complete: !next,
      stats: next ? null : { SYSLOG: { count: 1, valid_observations: 0, replies: 0, no_replies: 0,
        unknown: 0, error: 0, coverage_minutes: 1, window_minutes: 60,
        position_evidence: { matched: 0, ambiguous: 0, unknown: 1 } } },
      events: [{ ...event, event_id: 'syslog:1' }], has_more: !next, next_cursor: next ? null : 'cursor-1',
    }
  })
  const wrapper = mountPage({ range })
  try {
    await flushPromises()
    await wrapper.get('[aria-label="探测类型"]').setValue('CROSS_SOURCE')
    await wrapper.get('[data-testid="set-range"]').trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('nav[aria-label="跨来源车辆通信质量分页"] button').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('重复事件')
    expect(wrapper.get('[data-testid="vehicle-cross-source-quality-events"]').findAll('tr')).toHaveLength(1)
  } finally { wrapper.unmount() }
})

it('keeps full-window statistics stable across cursor pagination', async () => {
  api.history.mockImplementation(async (query: NativeVehicleHistoryQuery) => query.cursor
    ? page(query, [probe(query, { taskId: '61', outcome: 'REPLY', rtt: 33 })])
    : page(query, [
      probe(query, { taskId: '31', outcome: 'REPLY', rtt: 0 }),
      probe(query, { taskId: '32', outcome: 'NO_REPLY', rtt: null, origin: 'MACHINE_RETURN' }),
      probe(query, { taskId: '33', outcome: 'NO_REPLY', rtt: null, assignment: 'AMBIGUOUS' }),
      probe(query, { taskId: '34', outcome: 'REPLY', rtt: 99, assignment: 'UNASSIGNED' }),
    ], { received_utc: new Date(Date.parse(query.receivedFrom) + 1000).toISOString(), collection_id: '35', sequence: 0 }))
  const wrapper = mountPage()
  try {
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    const summary = wrapper.get('[data-testid="quality-summary"]')
    const received = new Date(Date.parse(api.history.mock.calls[0]![0].receivedFrom) + 1000).toISOString()
    expect(summary.findAll('tr').map(row => row.findAll('td').map(cell => cell.text()))).toEqual([
      ['本机采集 · Source 5 · Generation 6', '2', '2', '0', '0.0%', '2', '16.5 ms', '33.0 ms', '1', received, received],
      ['其他电脑回传 · Source 5 · Generation 6', '1', '0', '1', '100.0%', '0', '—', '—', '1', received, received],
    ])
    expect(wrapper.text()).toContain('本页核验证据 4 条 · 归属冲突 1 条 · 未归属 1 条')
    expect(wrapper.text()).toContain('第 1 页')
    expect(wrapper.text()).toContain('完整窗口核验证据 5 条')
    const observations = () => wrapper.get('[data-testid="vehicle-probe-quality-observations"]').findAll('tr')
    const cells = (label: string) => observations().map(row => row.get(`[data-label="${label}"]`).text())
    expect(cells('任务 ID')).toEqual(['31', '32', '33', '34'])
    expect(cells('探测结果')).toEqual(['回复', '未回复', '未回复', '回复'])
    expect(cells('RTT')).toEqual(['0 ms', '—', '—', '99 ms'])
    expect(cells('车辆归属')).toEqual(['T-071', 'T-071', '归属冲突', '未归属'])
    expect(cells('采集来源')[1]).toBe('其他电脑回传 · Source 5 · Generation 6')
    const summaryBefore = summary.text()
    api.history.mockImplementationOnce(async (query: NativeVehicleHistoryQuery) => page(query, [
      { ...probe(query, { taskId: '99', outcome: 'REPLY', rtt: 8 }), address_id: '24' },
    ]))
    await wrapper.get('.pages button:last-child').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('地址')
    expect(cells('任务 ID')).toEqual(['31', '32', '33', '34'])
    expect(wrapper.get('[data-testid="quality-summary"]').text()).toBe(summaryBefore)
    await wrapper.get('.pages button:last-child').trigger('click')
    await flushPromises()
    expect(api.history).toHaveBeenCalledTimes(4)
    expect(api.history.mock.calls[1]?.[0].cursor).toEqual({ received_utc: new Date(Date.parse(api.history.mock.calls[0]![0].receivedFrom) + 1000).toISOString(), collection_id: '35', sequence: 0 })
    expect(wrapper.text()).toContain('第 2 页 · 本页核验证据 1 条')
    expect(cells('任务 ID')).toEqual(['61'])
    expect(cells('序号')).toEqual(['0'])
    expect(cells('RTT')).toEqual(['33 ms'])
    expect(wrapper.get('[data-testid="quality-summary"]').text()).toBe(summaryBefore)
  } finally { wrapper.unmount() }
})

it('counts matched UTC minutes across sources and leaves an ambiguous-only minute uncovered', async () => {
  const from = '2026-12-22T01:00:59.999Z'
  const nextMinute = '2026-12-22T01:01:00.000Z'
  const before = '2026-12-22T01:03:00.000Z'
  api.history.mockImplementation(async (query: NativeVehicleHistoryQuery) => ({
    ...page(query, [
      probe(query, { taskId: '31', outcome: 'REPLY', rtt: 0, received: from }),
      probe(query, { taskId: '32', outcome: 'NO_REPLY', rtt: null, received: from, origin: 'MACHINE_RETURN' }),
      probe(query, { taskId: '33', outcome: 'NO_REPLY', rtt: null, received: nextMinute }),
      probe(query, { taskId: '34', outcome: 'REPLY', rtt: 9, received: '2026-12-22T01:02:59.999Z', assignment: 'AMBIGUOUS' }),
    ]),
    received_before: before,
  }))
  const wrapper = mountPage({ range: [from, '2026-12-22T01:04:00.000Z'], effectiveUntil: before })
  try {
    await flushPromises()
    await wrapper.get('[data-testid="set-range"]').trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('有明确归属探测的 UTC 分钟 2 / 3')
    const rows = wrapper.get('[data-testid="quality-summary"]').findAll('tr')
    expect(rows[0]!.get('[data-label="有探测的 UTC 分钟"]').text()).toBe('2')
    expect(rows[0]!.get('[data-label="首条探测 UTC"]').text()).toBe(from)
    expect(rows[0]!.get('[data-label="末条探测 UTC"]').text()).toBe(nextMinute)
    expect(rows[1]!.get('[data-label="有探测的 UTC 分钟"]').text()).toBe('1')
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
    const received = new Date(Date.parse(api.history.mock.calls[0]![0].receivedFrom) + 1000).toISOString()
    expect(wrapper.get('[data-testid="quality-summary"]').findAll('tr')[0]?.findAll('td').map(cell => cell.text()))
      .toEqual(['本机采集 · Source 5 · Generation 6', '2', '1', '1', '50.0%', '1', '14.5 ms', '14.5 ms', '1', received, received])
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
    await wrapper.get('[data-testid="set-range"]').trigger('click')
    await wrapper.get('form').trigger('submit')
    expect(wrapper.get('[role="alert"]').text()).toContain('不超过 31 天')
    expect(api.history).toHaveBeenCalledTimes(2)
  } finally { wrapper.unmount() }
})


it('never publishes partial statistics when the continuation repeats', async () => {
  api.history.mockImplementation(async (query: NativeVehicleHistoryQuery) => {
    const sample = probe(query, { taskId: '31', outcome: 'REPLY', rtt: 1 })
    return page(query, [sample], { received_utc: sample.received_utc, collection_id: '32', sequence: 0 })
  })
  const wrapper = mountPage()
  try {
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(api.history).toHaveBeenCalledTimes(2)
    expect(wrapper.get('[role="alert"]').text()).toContain('重复样本')
    expect(wrapper.find('[data-testid="quality-summary"]').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it.each([
  ['2026-12-21T23:00:00Z', '2026-12-22T00:00:00Z'],
  ['2026-12-22T02:00:00Z', '2026-12-22T03:00:00Z'],
])('rejects a window that only touches the assignment boundary (%s to %s)', async (from, before) => {
  api.history.mockImplementation(async query => page(query, []))
  const wrapper = mountPage({ range: [from, before], effectiveUntil: '2026-12-22T02:00:00.000Z' })
  try {
    await flushPromises()
    await wrapper.get('[data-testid="set-range"]').trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('没有交集')
    expect(api.history).not.toHaveBeenCalled()
    const exportButton = wrapper.findAll('button').find(element => element.text() === '导出 XLSX')!
    await exportButton.trigger('click')
    expect(api.chooseExport).not.toHaveBeenCalled()
    expect(wrapper.findAll('[role="alert"]').at(-1)?.text()).toContain('没有交集')
  } finally { wrapper.unmount() }
})

it.each([true, false])('requires exactly the assignment intersection (exact %s)', async exact => {
  const from = '2026-12-22T00:00:00.000Z'
  const before = '2026-12-22T02:00:00.000Z'
  api.history.mockImplementation(async (query: NativeVehicleHistoryQuery) => page({ ...query,
    receivedFrom: exact ? from : '2026-12-22T00:01:00.000Z', receivedBefore: before,
  }, []))
  const wrapper = mountPage({ range: ['2026-12-21T23:00:00Z', '2026-12-22T03:00:00Z'], effectiveUntil: before })
  try {
    await flushPromises()
    await wrapper.get('[data-testid="set-range"]').trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(api.history).toHaveBeenCalledWith(expect.objectContaining({
      receivedFrom: '2026-12-21T23:00:00.000Z', receivedBefore: '2026-12-22T03:00:00.000Z',
    }), expect.anything())
    if (exact) {
      expect(wrapper.get('.scope').text()).toContain(from + ' 至 ' + before)
      expect(wrapper.text()).toContain('完整窗口核验证据 0 条')
      const exportButton = wrapper.findAll('button').find(element => element.text() === '导出 XLSX')!
      await exportButton.trigger('click')
      expect(api.chooseExport).toHaveBeenCalledOnce()
    } else {
      expect(wrapper.get('[role="alert"]').text()).toContain('窗口')
      expect(wrapper.text()).not.toContain('完整窗口核验证据')
    }
  } finally { wrapper.unmount() }
})
