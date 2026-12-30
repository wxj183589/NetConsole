// @vitest-environment happy-dom
import { defineComponent, h, type VNode } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import type {
  NativeVehicleHistoryItem, NativeVehicleHistoryPage, NativeVehicleHistoryQuery, VehicleOnlineMrRoundQuery,
} from '../../api/v2NativeVehicleHistory'
import type { RailBaseData } from '../../api/v2RailBaseData'
import { syslogHistoryDateNs } from '../../api/v2CopySyslogHistory'
import NativeVehicleHistoryTimeline from './NativeVehicleHistoryTimeline.vue'

const requests = vi.hoisted(() => ({ catalog: vi.fn(), history: vi.fn(), rounds: vi.fn(), apEvents: vi.fn(), apRaw: vi.fn(), syslog: vi.fn(), syslogRaw: vi.fn(), raw: vi.fn(), heartbeatRaw: vi.fn(), quickPingRaw: vi.fn(), mrRaw: vi.fn(), taskRaw: vi.fn(), download: vi.fn() }))

vi.mock('../../api/v2NativeVehicleHistory', () => ({ getNativeVehicleHistory: requests.history, getVehicleOnlineMrRounds: requests.rounds }))
vi.mock('../../api/v2RailBaseData', () => ({ getRailBaseData: requests.catalog }))
vi.mock('../../api/v2IntegerHistoryIndex', () => ({ getEnrolledHeartbeatRawEvidence: requests.heartbeatRaw }))
vi.mock('../../api/v2CollectionHistory', () => ({
  getV2CollectionHistoryRawEvidence: requests.raw,
  getV2PersistedTaskRawEvidence: requests.taskRaw,
  getV2QuickPingHistoryRawEvidence: requests.quickPingRaw,
}))
vi.mock('../../api/v2NativeMrHistory', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/v2NativeMrHistory')>(), getNativeMrArchiveRawEvidence: requests.mrRaw,
}))
vi.mock('../../api/v2ApConnectionEvidence', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/v2ApConnectionEvidence')>(),
  readApConnectionEvents: requests.apEvents, readApConnectionRaw: requests.apRaw,
}))
vi.mock('../../api/v2CopySyslogHistory', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/v2CopySyslogHistory')>(),
  getEnrolledSyslogHistory: requests.syslog, readEnrolledSyslogRaw: requests.syslogRaw,
}))
vi.mock('../../platform/runtime', () => ({ downloadBackendResource: requests.download }))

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
  props: { type: String, loading: Boolean },
  emits: ['click'],
  setup(props, { emit, slots }) {
    return () => h('button', { type: props.type ?? 'button', disabled: props.loading,
      onClick: (event: MouseEvent) => emit('click', event) }, slots.default?.())
  },
})

const table = defineComponent({
  props: { data: { type: Array, default: () => [] } },
  emits: ['row-click'],
  setup(props, { emit, slots }) {
    return () => h('div', props.data.map(row => h('div', {
      'data-testid': 'vehicle-history-row', onClick: () => emit('row-click', row),
    }, (slots.default?.() ?? []).map(column => {
      const children = column.children as { default?: (scope: { row: unknown }) => VNode } | null
      return h('div', children?.default?.({ row }))
    }))))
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

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  return { promise, resolve, reject }
}

function historyPage(query: NativeVehicleHistoryQuery, taskId: string, more = false): NativeVehicleHistoryPage {
  const { kind, receivedFrom, receivedBefore } = query
  const receivedAt = new Date(Date.parse(receivedFrom) + Number(taskId) * 1_000).toISOString()
  const sessionId = String(Number(taskId) + 1)
  const receipt = taskId.padStart(64, 'b')
  const isMr = kind !== 'QUICK_PING' && kind !== 'HEARTBEAT'
  const sequence = kind === 'QUICK_PING' ? 0 : 5
  const captureProof = kind === 'QUICK_PING' ? { capture_launch_id: 'c'.repeat(32) } : {}
  const proof = { receipt_sha256: receipt, origin: 'NATIVE_CAPTURE', task_id: taskId }
  const fact: NativeVehicleHistoryItem['fact'] = isMr
    ? { ...proof, kind, outcome: 'RAW_ONLY', observation_semantics: 'RAW_ONLY_UNPARSED', session_id: sessionId,
        source_id: '5', generation_id: '6', observations: [] }
    : { ...proof, kind, outcome: 'REPLY', rtt_ms: 4, sequence,
        ...(kind === 'QUICK_PING' ? { session_id: sessionId, ...captureProof } : { run_id: sessionId }) }
  return {
    site_id: query.siteId, launch_id: query.launchId, vehicle_id: query.vehicleId, assignment_id: query.assignmentId, kind,
    received_from: receivedFrom, received_before: receivedBefore, has_more: more,
    next_cursor: more ? { received_utc: receivedAt, collection_id: sessionId, sequence } : null,
    items: [{ received_at: receivedAt, received_utc: receivedAt, source_id: '5', generation_id: '6', device_id: '21',
      address_id: '23', role: 'PRIMARY',
      vehicle_location: { status: 'MATCHED', vehicle_id: query.vehicleId, fleet_code: 'T-071', assignment_ids: [query.assignmentId] },
      fact, raw_ref: { kind, task_id: taskId, collection_id: sessionId, receipt_sha256: receipt,
        ...(isMr ? { raw_locator: kind.toLowerCase() + '/session-' + sessionId + '/1.raw' } : { sequence }), ...captureProof } }],
  }
}

function mountTimeline(stubNavigator = true, catalog?: RailBaseData) {
  const [assignment] = assignmentCatalog.vehicle_assignments
  if (!requests.apEvents.getMockImplementation()) requests.apEvents.mockResolvedValue({ items: [], next_cursor: null })
  if (!requests.syslog.getMockImplementation()) requests.syslog.mockResolvedValue({ items: [], next_cursor: null })
  requests.catalog.mockImplementation(async (scope: typeof binding) => catalog ?? { ...assignmentCatalog,
    site_id: scope.siteId, launch_id: scope.launchId, vehicle_assignments: [assignment,
    { ...assignment, assignment_id: '82', address_id: '24', role: 'BACKUP' },
    { ...assignment, assignment_id: '83', vehicle_id: '72', fleet_code: 'T-072' }] })
  return mount(NativeVehicleHistoryTimeline, {
    props: binding,
    global: { stubs: {
      ElButton: button, ElSelect: select, ElOption: { props: ['value', 'label'], template: '<option :value="value">{{ label }}</option>' },
      ElDatePicker: { emits: ['update:modelValue', 'change'], setup(_, { emit }) {
        return () => h('button', { type: 'button', 'data-testid': 'change-date-range', onClick: () => {
          const range = [new Date('2026-12-22T00:00:00Z'), new Date('2026-12-23T00:00:00Z')]
          emit('update:modelValue', range)
          emit('change', range)
        } })
      } },
      ElAlert: { props: ['title'], template: '<p role="alert">{{ title }}</p>' }, ElEmpty: true,
      ElTable: table, ElTableColumn: true, ElDialog: { props: ['modelValue', 'beforeClose'],
        setup(props, { emit, slots }) { return () => props.modelValue ? h('div', { role: 'dialog' }, [
          h('button', { type: 'button', onClick: () => props.beforeClose?.(() => emit('update:modelValue', false)) }, '关闭'),
          ...(slots.default?.() ?? []),
          ...(slots.footer?.() ?? []),
        ]) : null } },
      HistoryV2TimeNavigator: stubNavigator, NcDataTable: {
        props: ['data', 'columns'],
        setup(props) {
          return () => {
            const columns = props.columns as { key: string; label: string }[]
            const records = props.data as Record<string, unknown>[]
            return h('table', { 'data-testid': 'switch-observations' }, [
              h('thead', [h('tr', columns.map(column => h('th', column.label)))]),
              h('tbody', records.map(record => h('tr', columns.map(column => h('td', String(record[column.key])))))),
            ])
          }
        },
      },
    } },
  })
}

it('distinguishes a historical MR assignment from an identically named replacement', async () => {
  const [replacement] = assignmentCatalog.vehicle_assignments
  const old = { ...replacement, assignment_id: '80', device_id: '20', address_id: '22',
    address: '192.0.2.1', effective_from: '2026-12-21T00:00:00.000Z', effective_until: replacement.effective_from }
  const wrapper = mountTimeline(true, { ...assignmentCatalog, vehicle_assignments: [replacement, old] })
  requests.history.mockImplementation((query: NativeVehicleHistoryQuery) => historyPage(query, '1'))
  await flushPromises()

  const assignmentPicker = wrapper.get('select[aria-label="车辆与 MR 地址"]')
  const [currentOption, oldOption] = assignmentPicker.findAll('option')
  expect(currentOption.text()).toContain('192.0.2.2')
  expect(oldOption.text()).toContain('192.0.2.1')
  expect(oldOption.text()).toContain(old.effective_from)
  expect(oldOption.text()).toContain(old.effective_until)
  expect(oldOption.text()).toContain('#80')
  await assignmentPicker.setValue('80')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(requests.history).toHaveBeenCalledWith(expect.objectContaining({ vehicleId: '71', assignmentId: '80' }), expect.any(AbortSignal))
  wrapper.unmount()
})

it('merges the bounded native sources for one vehicle window and replays the selected Syslog Raw', async () => {
  const ids: Record<string, string> = {
    QUICK_PING: '1', HEARTBEAT: '2', MR_MESH_LINK: '3', MR_MESH_SWITCH_HISTORY: '4', MR_CHANNEL_BUSY: '5',
  }
  requests.history.mockImplementation((query: NativeVehicleHistoryQuery) => historyPage(query, ids[query.kind]!))
  requests.rounds.mockResolvedValue({
    site_id: '41', launch_id: binding.launchId, vehicle_id: '71', assignment_id: '81', device_id: '21', address_id: '23',
    role: 'PRIMARY', admitted_from: '2026-12-22T00:00:00.000Z', admitted_before: '2026-12-23T00:00:00.000Z',
    items: [], next_cursor: null,
  })
  requests.apEvents.mockResolvedValue({
    items: [{ raw_session_id: '301', raw_stream_id: '302', sequence: '1', received_ns: '1797897601000000000',
      reported_event_type: 'APMGR_AP_ONLINE', event_kind: 'AP_ONLINE', evidence_state: 'PARSED', task_id: '303',
      task_session_id: '304', device_id: '21', address_id: '23', current_catalog_role: 'PRIMARY', raw_sha256: 'a'.repeat(64),
      ap_name: 'AP-1', peer_mac: null, interface_name: null, source_ip: '192.0.2.2', transport: 'TCP' }], next_cursor: null,
  })
  requests.syslog.mockResolvedValue({
    items: [{ session_id: '401', raw_stream_id: '402', sequence: '1', received_ns: '1797897602000000000', run_id: '403',
      segment_id: '404', transport: 'TCP', source_ip: '192.0.2.2', source_port: 514, parse_state: 'PARSED', format: 'rfc5424',
      priority: 134, message: 'link event', reported_time_text: null, device_time_with_offset: null, device_id: '21', address_id: '23',
      mapping_state: 'MAPPED', radio_event: null, raw_evidence: { sha256: 'b'.repeat(64) } }], next_cursor: null,
  })
  requests.syslogRaw.mockResolvedValue(new TextEncoder().encode('verified Syslog packet'))
  const wrapper = mountTimeline(false)
  await flushPromises()
  await wrapper.get('select[aria-label="History Facts 类型"]').setValue('ALL_SOURCES')
  await wrapper.get('form').trigger('submit')
  await flushPromises()

  expect(requests.history).toHaveBeenCalledTimes(5)
  expect(requests.rounds).toHaveBeenCalledTimes(1)
  expect(wrapper.findAll('[data-testid="vehicle-history-row"]')).toHaveLength(7)
  expect(wrapper.get('[data-testid="vehicle-history-all-source-status"]').text()).toContain('Quick Ping：已接入')
  expect(wrapper.get('[data-testid="vehicle-history-all-source-status"]').text()).toContain('Online MR 轮次：已接入')
  expect(wrapper.get('[data-testid="vehicle-history-all-source-status"]').text()).toContain('AC/FIT-AP 接入事件：已接入')
  expect(wrapper.get('[data-testid="vehicle-history-all-source-status"]').text()).toContain('Syslog：已接入')
  const rows = wrapper.getComponent(table).props('data') as { event_id: string }[]
  const rowAt = (prefix: string) => wrapper.findAll('[data-testid="vehicle-history-row"]')[rows.findIndex(row => row.event_id.startsWith(prefix))]!
  await rowAt('syslog:').get('[data-testid="native-vehicle-history-read-raw"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('.raw-payload').text()).toBe('verified Syslog packet')
  expect(requests.syslogRaw).toHaveBeenCalledWith(expect.objectContaining({ deviceId: '21', addressId: '23', kind: 'SYSLOG' }),
    expect.objectContaining({ run_id: '403', segment_id: '404', sequence: '1' }), expect.objectContaining({ signal: expect.any(AbortSignal) }))
  expect(requests.mrRaw).not.toHaveBeenCalled()
  expect(requests.quickPingRaw).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('reads AP connection Raw without requiring a native History raw reference', async () => {
  requests.history.mockImplementation((query: NativeVehicleHistoryQuery) => historyPage(query, '1'))
  requests.rounds.mockResolvedValue({
    site_id: '41', launch_id: binding.launchId, vehicle_id: '71', assignment_id: '81', device_id: '21', address_id: '23',
    role: 'PRIMARY', admitted_from: '2026-12-22T00:00:00.000Z', admitted_before: '2026-12-23T00:00:00.000Z',
    items: [], next_cursor: null,
  })
  requests.apEvents.mockResolvedValue({
    items: [{ raw_session_id: '301', raw_stream_id: '302', sequence: '1', received_ns: '1797897601000000000',
      reported_event_type: 'APMGR_AP_ONLINE', event_kind: 'AP_ONLINE', evidence_state: 'PARSED', task_id: '303',
      task_session_id: '304', device_id: '21', address_id: '23', current_catalog_role: 'PRIMARY', raw_sha256: 'a'.repeat(64),
      segment_receipt_sha256: 'b'.repeat(64), raw_locator: 'syslog/run-305-session-301-stream-302/306.raw', raw_bytes: 12,
      origin: 'NATIVE_CAPTURE', source_id: '307', generation_id: '308', run_id: '305', segment_id: '306',
      ap_name: 'AP-1', peer_mac: null, interface_name: null, source_ip: '192.0.2.2', source_port: 514, transport: 'TCP',
      reported_time_text: null, device_time_with_offset: null, ap_reported_state: 'RUN', historical_role: null,
      reporter_role_evidence: undefined, reporter_vehicle_location: undefined, reported_switch_vehicle: undefined,
      reported_switch_position: undefined,
    }], next_cursor: null,
  })
  requests.apRaw.mockResolvedValue(new TextEncoder().encode('AP raw evidence'))
  const wrapper = mountTimeline(false)

  try {
    await flushPromises()
    await wrapper.get('select[aria-label="History Facts 类型"]').setValue('ALL_SOURCES')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    const apRow = wrapper.findAll('[data-testid="vehicle-history-row"]')
      .find(row => row.text().includes('Raw aaaaaaaaaaaa'))
    expect(apRow).toBeDefined()
    await apRow!.get('[data-testid="native-vehicle-history-read-raw"]').trigger('click')
    await flushPromises()

    expect(requests.apRaw).toHaveBeenCalledTimes(1)
    expect(wrapper.get('pre').text()).toBe('AP raw evidence')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

it('preserves nanosecond order and the native cursor across timeline pages', async () => {
  const stamp = '2026-12-22T00:00:00.12345678'
  const next = { received_ns: '1797897600123456788', task_id: 10 }
  requests.history.mockImplementation((query: NativeVehicleHistoryQuery) => {
    const at = (id: string, fraction: string) => {
      const timestamp = stamp + fraction + 'Z'
      return { ...historyPage(query, id).items[0]!, received_at: timestamp, received_utc: timestamp }
    }
    const page = historyPage(query, '9', !query.cursor)
    return query.cursor ? { ...page, items: [at('2', '9')] }
      : { ...page, items: [at('9', '6'), at('10', '8')], next_cursor: next }
  })
  const wrapper = mountTimeline()
  try {
    await flushPromises()
    await wrapper.get('select[aria-label="History Facts 类型"]').setValue('MR_MESH_LINK')
    await wrapper.get('[data-testid="change-date-range"]').trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('.more button').trigger('click')
    await flushPromises()
    expect(requests.history).toHaveBeenLastCalledWith(expect.objectContaining({ kind: 'MR_MESH_LINK', cursor: next }), expect.any(AbortSignal))
    const rows = wrapper.getComponent(table).props('data') as { raw_reference: { task_id: string } }[]
    expect(rows.map(row => row.raw_reference.task_id)).toEqual(['9', '10', '2'])
  } finally {
    wrapper.unmount()
  }
})

it.each([
  { assignmentId: '81', vehicleId: '71', from: '2026-12-22T02:00:00.000Z', before: '2026-12-22T12:00:00.000Z', sequences: ['2', '3'] },
  { assignmentId: '82', vehicleId: '72', from: '2026-12-22T12:00:00.000Z', before: '2026-12-23T00:00:00.000Z', sequences: ['4'] },
])('keeps AP and Syslog History and Raw within vehicle assignment $assignmentId on a reused address', async ({ assignmentId, vehicleId, from, before, sequences }) => {
  const [assignment] = assignmentCatalog.vehicle_assignments
  const previousFrom = '2026-12-22T02:00:00.000Z'
  const cutover = '2026-12-22T12:00:00.000Z'
  const previous = { ...assignment, effective_from: previousFrom, effective_until: cutover }
  const current = { ...assignment, assignment_id: '82', vehicle_id: '72', fleet_code: 'T-072', effective_from: cutover }
  const wrapper = mountTimeline(true, { ...assignmentCatalog, vehicle_assignments: [previous, current] })
  const observations = [1797904799999999999n, 1797904800000000000n, 1797940799999999999n, 1797940800000000000n]
    .map((ns, index) => ({ received_ns: String(ns), sequence: String(index + 1), device_id: '21', address_id: '23' }))
  const bounded = (target: { from: string; before: string }) => {
    const lower = syslogHistoryDateNs(target.from)
    const upper = syslogHistoryDateNs(target.before)
    return observations.filter(row => lower <= BigInt(row.received_ns) && BigInt(row.received_ns) < upper)
  }
  requests.history.mockImplementation((query: NativeVehicleHistoryQuery) => historyPage(query, '5'))
  requests.rounds.mockResolvedValue({ items: [], next_cursor: null })
  requests.apEvents.mockImplementation(async target => ({ items: bounded(target).map(row => ({ ...row,
    raw_session_id: '301', raw_stream_id: '302', event_kind: 'AP_ONLINE', evidence_state: 'PARSED',
    current_catalog_role: 'PRIMARY', raw_sha256: 'a'.repeat(64),
  })), next_cursor: null }))
  requests.syslog.mockImplementation(async target => ({ items: bounded(target).map(row => ({ ...row,
    session_id: '401', raw_stream_id: '402', run_id: '403', segment_id: '404',
    parse_state: 'PARSED', mapping_state: 'MAPPED', transport: 'UDP', raw_evidence: { sha256: 'b'.repeat(64) },
  })), next_cursor: null }))
  requests.apRaw.mockResolvedValue(new TextEncoder().encode('AP Raw'))
  requests.syslogRaw.mockResolvedValue(new TextEncoder().encode('Syslog Raw'))

  try {
    await flushPromises()
    await wrapper.get('select[aria-label="车辆与 MR 地址"]').setValue(assignmentId)
    await wrapper.get('select[aria-label="History Facts 类型"]').setValue('ALL_SOURCES')
    await wrapper.get('[data-testid="change-date-range"]').trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    const rows = wrapper.getComponent(table).props('data') as { event_id: string }[]
    const target = { ...binding, deviceId: '21', addressId: '23', from, before }
    const signal = expect.objectContaining({ signal: expect.any(AbortSignal) })
    expect(requests.apEvents).toHaveBeenCalledExactlyOnceWith({ ...target, role: 'PRIMARY' }, signal)
    expect(requests.syslog).toHaveBeenCalledExactlyOnceWith({ ...target, kind: 'SYSLOG' }, signal)
    expect(requests.history).toHaveBeenCalledWith(expect.objectContaining({ vehicleId, assignmentId,
      receivedFrom: '2026-12-22T00:00:00.000Z', receivedBefore: '2026-12-23T00:00:00.000Z',
    }), expect.any(AbortSignal))

    const expectedRow = observations.find(row => row.sequence === sequences[0])!
    const renderedRows = wrapper.findAll('[data-testid="vehicle-history-row"]')
    for (const [prefix, raw, scope, text] of [
      ['ap-connection:', requests.apRaw, { ...target, role: 'PRIMARY' }, 'AP Raw'],
      ['syslog:', requests.syslogRaw, { ...target, kind: 'SYSLOG' }, 'Syslog Raw'],
    ] as const) {
      const sourceIds = rows.map(row => row.event_id).filter(id => id.startsWith(prefix))
      expect(sourceIds.map(id => id.split(':').at(-1))).toEqual(sequences)
      const rowIndex = rows.findIndex(row => row.event_id === sourceIds[0])
      await renderedRows[rowIndex]!.get('[data-testid="native-vehicle-history-read-raw"]').trigger('click')
      await flushPromises()
      expect(raw).toHaveBeenCalledExactlyOnceWith(scope, expect.objectContaining(expectedRow), signal)
      expect(wrapper.get('.raw-payload').text()).toBe(text)
    }
  } finally {
    wrapper.unmount()
  }
})

it.each([
  { effectiveFrom: '2026-12-23T00:00:00.000Z', effectiveUntil: null, label: '已接入' },
  { effectiveFrom: '', effectiveUntil: null, label: '不可用' },
  { effectiveFrom: '2026-12-22T00:00:00.000Z', effectiveUntil: undefined, label: '不可用' },
])('keeps existing sources queryable when the AP and Syslog assignment window is $label', async ({ effectiveFrom, effectiveUntil, label }) => {
  const [assignment] = assignmentCatalog.vehicle_assignments
  const assignmentWithWindow = { ...assignment, effective_from: effectiveFrom, effective_until: effectiveUntil } as typeof assignment
  const wrapper = mountTimeline(true, { ...assignmentCatalog, vehicle_assignments: [assignmentWithWindow] })
  requests.history.mockImplementation((query: NativeVehicleHistoryQuery) => historyPage(query, '1'))
  requests.rounds.mockResolvedValue({ items: [], next_cursor: null })

  try {
    await flushPromises()
    await wrapper.get('select[aria-label="History Facts 类型"]').setValue('ALL_SOURCES')
    await wrapper.get('[data-testid="change-date-range"]').trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(requests.apEvents).not.toHaveBeenCalled()
    expect(requests.syslog).not.toHaveBeenCalled()
    expect(requests.history).toHaveBeenCalledTimes(5)
    const status = wrapper.get('[data-testid="vehicle-history-all-source-status"]').text()
    expect(status).toContain('AC/FIT-AP 接入事件：' + label)
    expect(status).toContain('Syslog：' + label)
  } finally {
    wrapper.unmount()
  }
})

it('keeps successful source pages and exposes a retry cursor after one source fails', async () => {
  let heartbeatAvailable = false
  requests.history.mockImplementation((query: NativeVehicleHistoryQuery) => {
    if (query.kind === 'HEARTBEAT' && !heartbeatAvailable) throw new Error('Heartbeat 暂不可用')
    return historyPage(query, query.kind === 'HEARTBEAT' ? '2' : '1')
  })
  requests.rounds.mockResolvedValue({
    site_id: '41', launch_id: binding.launchId, vehicle_id: '71', assignment_id: '81', device_id: '21', address_id: '23',
    role: 'PRIMARY', admitted_from: '2026-12-22T00:00:00.000Z', admitted_before: '2026-12-23T00:00:00.000Z',
    items: [], next_cursor: null,
  })
  const wrapper = mountTimeline(false)
  await flushPromises()
  await wrapper.get('select[aria-label="History Facts 类型"]').setValue('ALL_SOURCES')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(wrapper.findAll('[data-testid="vehicle-history-row"]')).toHaveLength(4)
  expect(wrapper.get('[data-testid="vehicle-history-all-source-status"]').text()).toContain('Heartbeat：不可用')
  expect(wrapper.find('.more button').exists()).toBe(true)

  heartbeatAvailable = true
  await wrapper.get('.more button').trigger('click')
  await flushPromises()
  expect(wrapper.findAll('[data-testid="vehicle-history-row"]')).toHaveLength(5)
  expect(wrapper.get('[data-testid="vehicle-history-all-source-status"]').text()).toContain('Heartbeat：已接入')
  wrapper.unmount()
})

it.each([{ site_id: '42' }, { launch_id: 'b'.repeat(32) }])('rejects the assignment catalog for another scope %j', async scope => {
  const wrapper = mountTimeline(true, { ...assignmentCatalog, ...scope })
  await flushPromises()

  expect(wrapper.get('select[aria-label="车辆与 MR 地址"]').findAll('option')).toHaveLength(0)
  expect(wrapper.get('[role="alert"]').text()).toContain('车辆地址目录与当前局点运行身份不一致')
  await wrapper.get('form').trigger('submit')
  expect(requests.history).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('keeps every loaded MR switch page navigable beyond the shared marker limit', async () => {
  let rejectContinuation = true
  requests.history.mockImplementation((query: NativeVehicleHistoryQuery) => {
    const cursor = query.cursor
    const lastTask = cursor && 'task_id' in cursor ? Number(cursor.task_id) : 0
    if (lastTask === 320 && rejectContinuation) throw new Error('History proof unavailable')
    const count = lastTask === 320 ? 1 : 32
    const page = historyPage(query, String(lastTask + 1))
    page.items = Array.from({ length: count }, (_, index) => {
      const id = String(lastTask + index + 1)
      const row = historyPage(query, id).items[0]
      if (!('observations' in row.fact)) throw new Error('expected MR switch proof')
      const peerSuffix = Number(id).toString(16).padStart(4, '0')
      row.fact = { ...row.fact, outcome: 'OBSERVED', observation_semantics: 'DEVICE_REPORTED_SWITCH_HISTORY',
        observations: [{ ordinal: 1, peer_mac: '02:00:00:00:' + peerSuffix.slice(0, 2) + ':' + peerSuffix.slice(2),
          reported_switched_at: '12-22 00:00:01' }] }
      return row
    })
    if (lastTask < 320) {
      const last = page.items.at(-1)!
      page.has_more = true
      page.next_cursor = { task_id: last.fact.task_id,
        received_ns: (BigInt(Date.parse(last.received_utc)) * 1_000_000n).toString() }
    }
    return page
  })
  const wrapper = mountTimeline(false)
  const markers = () => wrapper.findAll('button.navigator-event')
  const rows = () => wrapper.findAll('[data-testid="vehicle-history-row"]')
  const loadMore = async () => {
    await wrapper.get('.more button').trigger('click')
    await flushPromises()
  }
  try {
    await flushPromises()
    await wrapper.get('[data-testid="change-date-range"]').trigger('click')
    await wrapper.get('select[aria-label="History Facts 类型"]').setValue('MR_MESH_SWITCH_HISTORY')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    for (let page = 1; page < 10; page++) await loadMore()
    expect(rows()).toHaveLength(320)
    expect(markers()).toHaveLength(32)
    expect(markers()[31].attributes('title')).toContain('02:00:00:00:01:40')

    await loadMore()
    expect(wrapper.get('[role="alert"]').text()).toBe('History proof unavailable')
    expect(markers()).toHaveLength(32)
    expect(markers()[31].attributes('title')).toContain('02:00:00:00:01:40')
    rejectContinuation = false
    await loadMore()
    expect(rows()).toHaveLength(321)
    expect(markers()).toHaveLength(1)
    expect(markers()[0].attributes('title')).toContain('02:00:00:00:01:41')
    expect(wrapper.get('[data-testid="vehicle-history-marker-page"]').text()).toContain('11 / 11')

    await wrapper.get('[data-testid="vehicle-history-marker-previous"]').trigger('click')
    expect(markers()).toHaveLength(32)
    await wrapper.get('[data-testid="vehicle-history-marker-next"]').trigger('click')
    expect(markers()).toHaveLength(1)
    await rows()[0].trigger('click')
    expect(wrapper.get('[data-testid="vehicle-history-marker-page"]').text()).toContain('1 / 11')
    expect(wrapper.find('.navigator-cursor').exists()).toBe(true)

    await wrapper.get('select[aria-label="History Facts 类型"]').setValue('HEARTBEAT')
    expect(markers()).toHaveLength(0)
    expect(wrapper.find('[data-testid="vehicle-history-marker-page"]').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

it('shows failed and interrupted Online MR rounds and opens Raw only for the exact confirmed round', async () => {
  const receipt = 'a'.repeat(64)
  const failedReceipt = 'f'.repeat(64)
  requests.rounds.mockImplementation((query: VehicleOnlineMrRoundQuery) => {
    const firstNs = BigInt(Date.parse(query.admittedFrom)) * 1_000_000n
    const commonRound = { online_session_id: '21', session_state: 'INTERRUPTED', round_number: 1, task_state: 'FAILED',
      vehicle_location: { status: 'AMBIGUOUS', assignment_ids: ['82', '83'], vehicle_id: null, fleet_code: null } }
    const page = {
      site_id: query.siteId, launch_id: query.launchId, vehicle_id: query.vehicleId, assignment_id: query.assignmentId,
      device_id: query.deviceId, address_id: query.addressId, role: query.role,
      admitted_from: query.admittedFrom, admitted_before: query.admittedBefore,
    }
    if (query.cursor) return { ...page, next_cursor: null, items: [{
      ...commonRound, round_number: 3, task_state: 'RAW_ONLY', admitted_ns: (firstNs + 3n).toString(),
      task_id: '53', session_id: '63', outcome: 'RAW_ONLY', raw_receipt_sha256: receipt,
    }, {
      ...commonRound, round_number: 4, admitted_ns: (firstNs + 4n).toString(),
      task_id: '54', session_id: '64', outcome: 'FAILED', raw_receipt_sha256: failedReceipt,
    }] }
    return { ...page, next_cursor: { admitted_ns: (firstNs + 2n).toString(), task_id: '52' }, items: [{
      ...commonRound, admitted_ns: (firstNs + 1n).toString(), task_id: '51', session_id: '61',
      outcome: 'FAILED', raw_receipt_sha256: null,
    }, {
      ...commonRound, round_number: 2, task_state: 'ADMITTED', admitted_ns: (firstNs + 2n).toString(),
      task_id: '52', session_id: '62', outcome: null, raw_receipt_sha256: null,
    }] }
  })
  requests.mrRaw.mockResolvedValue(new TextEncoder().encode('selected round'))
  requests.taskRaw.mockRejectedValueOnce(new Error('证据范围不匹配'))
  requests.taskRaw.mockResolvedValue(new TextEncoder().encode('confirmed failure response'))
  requests.download.mockResolvedValue({ status: 'saved' })
  const wrapper = mountTimeline()
  try {
    await flushPromises()
    await wrapper.get('select[aria-label="History Facts 类型"]').setValue('ONLINE_MR_ROUNDS')
    await wrapper.get('[data-testid="change-date-range"]').trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    const rows = wrapper.getComponent(table).props('data') as { label: string; timestamp: string }[]
    expect(rows.map(row => row.label)).toEqual([
      'MR 会话 21 · 第 1 轮 · 失败 · 会话已中断 · 归属冲突',
      'MR 会话 21 · 第 2 轮 · 终态未确认 · 会话已中断 · 归属冲突',
    ])
    expect(rows[0]?.timestamp).toBe('2026-12-22T00:00:00.000000001Z')
    expect(wrapper.find('[data-testid="native-vehicle-history-read-raw"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Task 52 · Session 62')
    expect(requests.history).not.toHaveBeenCalled()

    await wrapper.get('.more button').trigger('click')
    await flushPromises()
    const [secondQuery] = requests.rounds.mock.calls[1]!
    expect(secondQuery).toMatchObject({ assignmentId: '81', deviceId: '21', addressId: '23', role: 'PRIMARY',
      cursor: { task_id: '52', admitted_ns: '1797897600000000002' } })
    const rawButtons = wrapper.findAll('[data-testid="native-vehicle-history-read-raw"]')
    expect(rawButtons).toHaveLength(2)
    await rawButtons[0].trigger('click')
    await flushPromises()
    expect(requests.mrRaw).toHaveBeenCalledWith({ ...binding, deviceId: '21', addressId: '23', role: 'PRIMARY',
      operation: 'MR_MESH_LINK', taskId: '53', sessionId: '63', receiptSha256: receipt }, expect.any(AbortSignal))
    expect(wrapper.get('[role="dialog"]').text()).toContain('selected round')
    await rawButtons[1].trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="dialog"]').text()).toContain('证据范围不匹配')
    const saveButton = '[data-testid="native-vehicle-history-save-raw"]'
    expect(wrapper.find(saveButton).exists()).toBe(false)
    await rawButtons[1].trigger('click')
    await flushPromises()
    expect(requests.taskRaw).toHaveBeenLastCalledWith(binding, '54', '64', failedReceipt, expect.any(AbortSignal))
    expect(wrapper.get('[role="dialog"]').text()).toContain('confirmed failure response')
    await wrapper.get(saveButton).trigger('click')
    await flushPromises()
    expect(requests.download).toHaveBeenCalledExactlyOnceWith({
      apiPath: '/api/v2/integer/tasks/history/54/raw',
      query: { site_id: binding.siteId, requested_launch_id: binding.launchId, session_id: '64', receipt_sha256: failedReceipt },
      suggestedName: 'netconsole-v2-mr-mesh-link-54.raw',
      filters: [{ name: 'V2 MR Raw 原始证据', extensions: ['raw'] }],
    })
  } finally {
    wrapper.unmount()
  }
})

it('expands all verified switch observations with the exact capture context and clears them on page or filter changes', async () => {
  const observations = [
    { ordinal: 1, reported_switched_at: '12-31 23:59:59', peer_name: 'AP-1', peer_mac: 'abcd-ef01-2345',
      reported_role: 'Active', reported_reason: 'RSSI', in_rssi: 54, out_rssi: 0, reported_active_time: '00:01:02' },
    { ordinal: 2, reported_switched_at: '01-01 00:00:00', peer_name: 'AP-2', peer_mac: 'abcd-ef01-2346',
      reported_role: 'Active', reported_reason: 'Peer lost', in_rssi: 56, out_rssi: 51, reported_active_time: '00:02:03' },
  ]
  requests.history.mockImplementation((query: NativeVehicleHistoryQuery) => {
    if (query.cursor) return historyPage(query, '41')
    const page = historyPage(query, '31', true)
    const item = page.items[0]!
    if (item.fact.kind !== 'MR_MESH_SWITCH_HISTORY') return page
    page.next_cursor = { received_ns: '1797897600000000000', task_id: '31' }
    item.fact = { ...item.fact, outcome: 'OBSERVED', observation_semantics: 'DEVICE_REPORTED_SWITCH_HISTORY', observations }
    return page
  })
  const wrapper = mountTimeline()
  const toggle = '[data-testid="native-vehicle-history-switch-details"]'
  const panel = '[data-testid="native-vehicle-history-switch-details-panel"]'
  try {
    await flushPromises()
    const kind = wrapper.get('select[aria-label="History Facts 类型"]')
    await kind.setValue('MR_MESH_SWITCH_HISTORY')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find(panel).exists()).toBe(false)

    await wrapper.get(toggle).trigger('click')
    const table = wrapper.get('[data-testid="switch-observations"]')
    expect(table.findAll('th').map(header => header.text())).toEqual([
      '序号', '设备报告时间（无年份/时区）', '对端名称', '对端 MAC', '报告角色', '报告原因',
      'In RSSI', 'Out RSSI', '报告持续时间',
    ])
    expect(table.findAll('tbody tr').map(row => row.findAll('td').map(cell => cell.text())))
      .toEqual(observations.map(observation => Object.values(observation).map(String)))
    const receipt = '31'.padStart(64, 'b')
    const queriedPage = historyPage(requests.history.mock.calls[0]![0], '31')
    expect(wrapper.get(panel).text()).toContain('采集接收时间 UTC ' + queriedPage.items[0]!.received_utc)
    expect(wrapper.get(panel).text()).toContain('Task 31 · Session 32 · Receipt ' + receipt)
    expect(wrapper.get(panel).text()).toContain('21/23/PRIMARY')
    expect(wrapper.get(panel).text()).toContain('归属 MATCHED')
    expect(wrapper.get(panel).text()).toContain('Assignment 81')
    expect(requests.mrRaw).not.toHaveBeenCalled()

    await wrapper.get('.more button').trigger('click')
    await flushPromises()
    expect(wrapper.find(panel).exists()).toBe(false)
    await wrapper.findAll(toggle)[1]!.trigger('click')
    expect(wrapper.get(panel).text()).toContain('仅原始响应，未解析为核验切换观测')
    expect(wrapper.find('[data-testid="switch-observations"]').exists()).toBe(false)
    expect(wrapper.get(panel).text()).toContain('Task 41 · Session 42')

    await kind.setValue('HEARTBEAT')
    expect(wrapper.find(panel).exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

it.each(['QUICK_PING', 'HEARTBEAT', 'MR_MESH_LINK', 'MR_MESH_SWITCH_HISTORY', 'MR_CHANNEL_BUSY'] as const)('reads %s Raw through the selected evidence route and displays its payload', async (kind) => {
  const isMr = kind !== 'QUICK_PING' && kind !== 'HEARTBEAT'
  const pageFor = (query: NativeVehicleHistoryQuery) => {
    const page = historyPage(query, '31')
    if (kind === 'HEARTBEAT') page.received_from = new Date(Date.parse(query.receivedFrom) + 1_000).toISOString()
    return page
  }
  requests.history.mockImplementation(pageFor)
  requests.raw.mockRejectedValue(new Error('live collection readback requires an exact finite owner Task'))
  requests.heartbeatRaw.mockResolvedValue(new TextEncoder().encode('{"evidence":"verified"}'))
  requests.quickPingRaw.mockResolvedValue(new TextEncoder().encode('{"evidence":"verified"}'))
  requests.mrRaw.mockResolvedValue(new Uint8Array([0xd6, 0xd0, 0xce, 0xc4]))

  const wrapper = mountTimeline()

  try {
    await flushPromises()
    if (kind !== 'QUICK_PING') await wrapper.get('select[aria-label="History Facts 类型"]').setValue(kind)
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('[data-testid="native-vehicle-history-read-raw"]').trigger('click')
    await flushPromises()

    const [query] = requests.history.mock.calls[0]!
    const page = pageFor(query)
    const item = page.items[0]!
    const reference = item.raw_ref
    const receipt = reference.receipt_sha256
    if (isMr) {
      expect(requests.mrRaw).toHaveBeenCalledExactlyOnceWith({ ...binding, deviceId: '21', addressId: '23', role: 'PRIMARY',
        operation: kind, taskId: '31', sessionId: '32', receiptSha256: receipt }, expect.any(AbortSignal))
      expect(wrapper.text()).toContain('中文')
    } else {
      if (kind === 'QUICK_PING') expect(requests.quickPingRaw).toHaveBeenCalledExactlyOnceWith(binding, reference, expect.any(AbortSignal))
      else expect(requests.heartbeatRaw).toHaveBeenCalledExactlyOnceWith({ ...binding, kind: 'HEARTBEAT',
        deviceId: '21', addressId: '23', role: 'PRIMARY', from: page.received_from, before: page.received_before,
        collectionId: '32' }, { run_id: '32', sequence: 5, session_id: null, task_id: null, capture_launch_id: null,
        source_id: '5', generation_id: '6', device_id: '21', address_id: '23', role: 'PRIMARY',
        received_at: item.received_at, received_utc: item.received_utc,
        vehicle_location: { status: 'MATCHED', vehicle_id: '71', fleet_code: 'T-071' },
      }, receipt, expect.any(AbortSignal))
      expect(wrapper.text()).toContain('{"evidence":"verified"}')
    }
    expect(requests.quickPingRaw).toHaveBeenCalledTimes(kind === 'QUICK_PING' ? 1 : 0)
    expect(requests.raw).not.toHaveBeenCalled()
    expect(requests.heartbeatRaw).toHaveBeenCalledTimes(kind === 'HEARTBEAT' ? 1 : 0)
    expect(requests.mrRaw).toHaveBeenCalledTimes(isMr ? 1 : 0)
    expect(wrapper.find('[data-testid="native-vehicle-history-save-raw"]').exists()).toBe(isMr)
    expect(wrapper.text()).toContain('task 31')
  } finally {
    wrapper.unmount()
  }
})

it('retains a machine-return Heartbeat fact without offering native Raw replay', async () => {
  requests.history.mockImplementation((query: NativeVehicleHistoryQuery) => {
    const page = historyPage(query, '31')
    page.items[0]!.fact.origin = 'MACHINE_RETURN'
    return page
  })
  const wrapper = mountTimeline()
  try {
    await flushPromises()
    await wrapper.get('select[aria-label="History Facts 类型"]').setValue('HEARTBEAT')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(wrapper.get('[data-testid="vehicle-history-row"]').text()).toContain('31 ·')
    expect(wrapper.find('[data-testid="native-vehicle-history-read-raw"]').exists()).toBe(false)
    expect(requests.heartbeatRaw).not.toHaveBeenCalled()
    expect(requests.raw).not.toHaveBeenCalled()
  } finally {
    wrapper.unmount()
  }
})

it.each([
  ['MR_MESH_SWITCH_HISTORY', 'mr-mesh-switch-history'],
  ['MR_CHANNEL_BUSY', 'mr-channel-busy'],
] as const)('saves the verified %s evidence with the same exact identity and handles cancellation and failure', async (kind, route) => {
  requests.history.mockImplementation((query: NativeVehicleHistoryQuery) => historyPage(query, '31'))
  const preview = deferred<Uint8Array>()
  requests.mrRaw.mockReturnValue(preview.promise)
  requests.download.mockResolvedValueOnce({ status: 'cancelled' })
    .mockResolvedValueOnce({ status: 'failed', error: '写入失败' }).mockResolvedValueOnce({ status: 'saved' })
  const saveButton = '[data-testid="native-vehicle-history-save-raw"]'
  const wrapper = mountTimeline()
  try {
    await flushPromises()
    await wrapper.get('select[aria-label="History Facts 类型"]').setValue(kind)
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('[data-testid="native-vehicle-history-read-raw"]').trigger('click')
    expect(wrapper.find(saveButton).exists()).toBe(false)
    preview.resolve(new TextEncoder().encode('verified raw'))
    await flushPromises()

    await wrapper.get(saveButton).trigger('click')
    await flushPromises()
    expect(requests.download).toHaveBeenCalledExactlyOnceWith({
      apiPath: '/api/v2/integer/history-index/' + route + '/31/result/raw',
      query: { site_id: '41', requested_launch_id: binding.launchId, device_id: '21', address_id: '23',
        role: 'PRIMARY', session_id: '32', receipt_sha256: '31'.padStart(64, 'b') },
      suggestedName: 'netconsole-v2-' + kind.toLowerCase() + '-21-31.raw',
      filters: [{ name: 'V2 MR Raw 原始证据', extensions: ['raw'] }],
    })
    expect(wrapper.text()).not.toContain('已保存原始证据')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)

    await wrapper.get(saveButton).trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toBe('写入失败')
    expect(wrapper.get('pre').text()).toBe('verified raw')
    await wrapper.get(saveButton).trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toBe('已保存原始证据。')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(requests.mrRaw).toHaveBeenCalledTimes(1)
  } finally {
    wrapper.unmount()
  }
})

it('clears the verified Raw action and suppresses a pending save result after changing filters', async () => {
  requests.history.mockImplementation((query: NativeVehicleHistoryQuery) => historyPage(query, '31'))
  requests.mrRaw.mockResolvedValue(new TextEncoder().encode('verified raw'))
  const save = deferred<{ status: 'saved' }>()
  requests.download.mockReturnValue(save.promise)
  const saveButton = '[data-testid="native-vehicle-history-save-raw"]'
  const wrapper = mountTimeline()
  try {
    await flushPromises()
    await wrapper.get('select[aria-label="History Facts 类型"]').setValue('MR_MESH_LINK')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('[data-testid="native-vehicle-history-read-raw"]').trigger('click')
    await flushPromises()
    await wrapper.get(saveButton).trigger('click')
    await wrapper.get('select[aria-label="History Facts 类型"]').setValue('MR_CHANNEL_BUSY')
    expect(wrapper.find(saveButton).exists()).toBe(false)
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('[data-testid="native-vehicle-history-read-raw"]').trigger('click')
    await flushPromises()
    save.resolve({ status: 'saved' })
    await flushPromises()
    expect(wrapper.find(saveButton).exists()).toBe(true)
    expect(wrapper.text()).not.toContain('已保存原始证据')
    expect(requests.download).toHaveBeenCalledTimes(1)
  } finally {
    wrapper.unmount()
  }
})

it.each(['vehicle', 'assignment', 'source', 'range', 'site', 'launch'])('invalidates a pending page when the %s changes', async scope => {
  const oldPage = deferred<NativeVehicleHistoryPage>()
  requests.history.mockReturnValueOnce(oldPage.promise).mockImplementation((query: NativeVehicleHistoryQuery) => historyPage(query, '42'))
  const wrapper = mountTimeline()
  try {
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    const [query, signal] = requests.history.mock.calls[0]!

    if (scope === 'vehicle' || scope === 'assignment') {
      await wrapper.get('select[aria-label="车辆与 MR 地址"]').setValue(scope === 'vehicle' ? '83' : '82')
    }
    else if (scope === 'source') await wrapper.get('select[aria-label="History Facts 类型"]').setValue('HEARTBEAT')
    else if (scope === 'range') await wrapper.get('[data-testid="change-date-range"]').trigger('click')
    else if (scope === 'site') await wrapper.setProps({ siteId: '43' })
    else await wrapper.setProps({ launchId: 'c'.repeat(32) })
    oldPage.resolve(historyPage(query, '31', true))
    await flushPromises()
    expect(wrapper.findAll('[data-testid="native-vehicle-history-read-raw"]')).toHaveLength(0)
    expect(wrapper.text()).not.toContain('继续读取')
    expect(signal.aborted).toBe(true)
    expect(wrapper.get('form button:last-child').attributes('disabled')).toBeUndefined()

    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('42 ·')
  } finally {
    wrapper.unmount()
  }
})

it('cancels pending Raw proof and clears its preview when the query changes', async () => {
  const raw = deferred<Uint8Array>()
  requests.history.mockImplementation((query: NativeVehicleHistoryQuery) => historyPage(query, '31'))
  requests.quickPingRaw.mockReturnValue(raw.promise)
  const wrapper = mountTimeline()
  try {
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('[data-testid="native-vehicle-history-read-raw"]').trigger('click')
    expect(wrapper.get('[role="dialog"]').text()).toContain('QUICK_PING · task 31')
    const signal = requests.quickPingRaw.mock.calls[0]![2]

    await wrapper.get('select[aria-label="History Facts 类型"]').setValue('HEARTBEAT')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(signal.aborted).toBe(true)

    raw.resolve(new TextEncoder().encode('stale Raw proof'))
    await flushPromises()
    expect(wrapper.text()).not.toContain('stale Raw proof')
  } finally {
    wrapper.unmount()
  }
})

it('appends a current page, preserves its selected Raw proof and ignores a stale page error', async () => {
  const nextPage = deferred<NativeVehicleHistoryPage>()
  requests.history
    .mockImplementationOnce((query: NativeVehicleHistoryQuery) => historyPage(query, '31', true))
    .mockImplementationOnce((query: NativeVehicleHistoryQuery) => historyPage(query, '41', true))
    .mockReturnValueOnce(nextPage.promise)
    .mockRejectedValueOnce(new Error('current query failure'))
  requests.quickPingRaw.mockResolvedValue(new TextEncoder().encode('verified current proof'))
  const wrapper = mountTimeline()
  try {
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('[data-testid="native-vehicle-history-read-raw"]').trigger('click')
    await flushPromises()
    await wrapper.get('.more button').trigger('click')
    await flushPromises()
    expect(requests.history.mock.calls[1]![0].cursor).toMatchObject({ collection_id: '32', sequence: 0 })
    expect(wrapper.findAll('[data-testid="native-vehicle-history-read-raw"]')).toHaveLength(2)
    expect(wrapper.get('[role="dialog"]').text()).toContain('task 31')
    expect(wrapper.get('[role="dialog"]').text()).toContain('verified current proof')

    await wrapper.get('[role="dialog"] button').trigger('click')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    await wrapper.get('.more button').trigger('click')
    const [, signal] = requests.history.mock.calls[2]!
    expect(wrapper.get('.more button').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-testid="change-date-range"]').trigger('click')
    expect(signal.aborted).toBe(true)
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    nextPage.reject(new Error('stale next page failure'))
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toBe('current query failure')
    expect(wrapper.find('.more').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})
