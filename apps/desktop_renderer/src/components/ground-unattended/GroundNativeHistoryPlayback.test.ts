// @vitest-environment happy-dom
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import GroundNativeHistoryPlayback from './GroundNativeHistoryPlayback.vue'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'

const binding = { siteId: '19', launchId: 'a'.repeat(32) }
const mocks = vi.hoisted(() => ({ ready: vi.fn(), devices: vi.fn(), detail: vi.fn(), index: vi.fn(), scope: vi.fn(), facts: vi.fn(), heartbeat: vi.fn(), syslog: vi.fn(), liveSyslog: vi.fn(), runtime: vi.fn(), status: vi.fn(), clipboard: vi.fn() }))
vi.mock('../../api/v2IntegerCatalog', async original => ({ ...await original<typeof import('../../api/v2IntegerCatalog')>(),
  getIntegerRuntimeReady: mocks.ready, listIntegerCatalogDevices: mocks.devices, getIntegerCatalogDevice: mocks.detail, getIntegerQuickPingHistory: mocks.facts,
}))
vi.mock('../../api/v2IntegerHistoryIndex', async original => ({ ...await original<typeof import('../../api/v2IntegerHistoryIndex')>(), getIntegerHistoryIndex: mocks.index, getIntegerHistoryIndexScope: mocks.scope, getCopyHeartbeatFact: mocks.heartbeat }))
vi.mock('./QuickPingChart.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return { default: defineComponent({ name: 'QuickPingChart', props: { rows: Array, discreteSamples: Boolean, active: Boolean, intervalMs: Number, start: String, end: String },
    setup() { return () => h('div', { 'data-testid': 'actual-probe-chart' }) } }) }
})
vi.mock('../../api/v2CopySyslogHistory', () => ({ getCopySyslogHistory: mocks.syslog }))
vi.mock('../../api/v2LiveSyslogReplay', () => ({ getLiveSyslogReplay: mocks.liveSyslog }))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: mocks.runtime, onPlatformRuntimeStatusChanged: mocks.status, getPlatformAdapter: () => ({writeClipboardText: mocks.clipboard}) }))
vi.mock('../table/NcDataTable.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return { default: defineComponent({ props: { data: Array }, setup(props, { slots }) {
    return () => h('section', props.data?.map(row => h('div', slots['cell-actions']?.({ row }))))
  } }) }
})
const wire = { site_id: 19, launch_id: binding.launchId }
const device = { device_id: 17, name: '站控设备', kind: 'switch', org_id: null, retired: false }
const row = { session_id: 8, run_id: null, sequence: 0, task_id: 6, capture_launch_id: 'b'.repeat(32), source_id: 4, generation_id: 5,
  device_id: 17, address_id: 13, role: 'BACKUP', received_at: '2026-12-21T08:00:00.123+08:00', received_utc: '2026-12-21T00:00:00.123Z' }
const select = defineComponent({ name: 'ElSelect', props: ['modelValue'], emits: ['update:modelValue'], setup(_, { slots }) { return () => h('div', slots.default?.()) } })
const input = defineComponent({ name: 'ElInput', props: ['modelValue'], emits: ['update:modelValue'], setup() { return () => h('div') } })
const picker = defineComponent({ name: 'ElDatePicker', props: ['modelValue'], emits: ['update:modelValue'], setup() { return () => h('div') } })
const button = defineComponent({ props: { disabled: Boolean }, emits: ['click'], setup(props, { emit, slots }) { return () => h('button', { disabled: props.disabled, onClick: () => emit('click') }, slots.default?.()) } })
function open() {
  return mount(GroundNativeHistoryPlayback, { global: { stubs: { ElSelect: select, ElOption: true, ElDatePicker: picker, ElInput: input, ElButton: button, ElAlert: true, ElTable: true, ElTableColumn: true } } })
}
beforeEach(() => {
  activeSiteContext.value = { siteId: binding.siteId, displayName: '站点', revision: binding.launchId }
  siteContextState.value = 'ready'
  mocks.status.mockReturnValue(() => undefined)
  mocks.clipboard.mockResolvedValue({ success: true })
  mocks.runtime.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: binding })
  mocks.ready.mockResolvedValue({ ...wire, status: 'ready', profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1 })
  mocks.scope.mockResolvedValue(undefined)
  mocks.devices.mockResolvedValue({ ...wire, items: [device], has_more: false, next_cursor: null })
  mocks.detail.mockResolvedValue({ ...wire, device, addresses: { items: [{ address_id: 13, address: '10.0.0.3', role: 'BACKUP' }], has_more: false, next_cursor: null } })
  mocks.index.mockResolvedValue({ items: [row], has_more: true, next_cursor: { received_utc: row.received_utc, collection_id: 8, sequence: 0 } })
  mocks.facts.mockResolvedValue({ ...wire, model: 'netconsole-v2-integer', schema_version: 1, task_id: 6, session_id: 8, prior_launch_id: row.capture_launch_id, has_more: false, next_cursor: null,
    evidence: 'MANIFEST_BOUND_COMMITTED_FACTS', target: { device_id: 17, address_id: 13, role: 'BACKUP', approved_address: null },
    facts: [{ probe_sequence: 0, received_at: row.received_at, outcome: 'REPLY', rtt_ms: 3 }] })
})
afterEach(() => { vi.resetAllMocks(); activeSiteContext.value = null; siteContextState.value = 'loading' })

it('uses visible device, role and date selection, keyset page and selected fact without manual IDs', async () => {
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
  wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  expect(mocks.index).toHaveBeenCalledWith({ ...binding, deviceId: '17', addressId: '13', kind: 'QUICK_PING', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }, expect.objectContaining({ signal: expect.anything() }))
  await wrapper.findAll('button').find(item => item.text() === '查看采样')!.trigger('click'); await flushPromises()
  expect(mocks.facts).toHaveBeenCalledWith('19', binding.launchId, '6', '8', expect.objectContaining({ priorLaunchId: row.capture_launch_id }))
  expect(wrapper.text()).toContain('未重新验证源站 Raw')
  expect(wrapper.text()).toContain('采样事实不完整')
  expect(wrapper.find('[data-testid="actual-probe-chart"]').exists()).toBe(false)
  await wrapper.findAll('button').find(item => item.text() === '下一页')!.trigger('click'); await flushPromises()
  expect(mocks.index.mock.calls.at(-1)?.[1].after).toEqual({ received_utc: row.received_utc, collection_id: 8, sequence: 0 })
  siteContextState.value = 'switching'; await flushPromises()
  expect(wrapper.text()).not.toContain('第 2 页')
  expect(wrapper.text()).not.toContain('未重新验证源站 Raw')
  wrapper.unmount()
})

it('searches formal device catalog by name rather than loading the entire station', async () => {
  const wrapper = open(); await flushPromises()
  wrapper.findComponent({ name: 'ElInput' }).vm.$emit('update:modelValue', '站控'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '搜索设备')!.trigger('click'); await flushPromises()
  expect(mocks.devices).toHaveBeenLastCalledWith('19', expect.objectContaining({ limit: 100, search: { field: 'name', value: '站控' } }))
  wrapper.unmount()
})

it('offers copied Syslog only for independently verified stopped-copy readiness and uses the saved mapping', async () => {
  mocks.ready.mockResolvedValue({ ...wire, status: 'ready', profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1, stopped_copy_readonly: true })
  mocks.syslog.mockResolvedValue({ items: [], has_more: false, next_cursor: null, evidence: 'MANIFEST_BOUND_COMMITTED_FACTS' })
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[0]!.vm.$emit('update:modelValue', 'SYSLOG')
  wrapper.findAllComponents({ name: 'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
  wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  expect(mocks.syslog).toHaveBeenCalledWith({ ...binding, kind: 'SYSLOG', deviceId: '17', addressId: '13', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }, expect.objectContaining({ signal: expect.anything() }))
  expect(mocks.index).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('不推断历史地址角色或无线事件')
  wrapper.unmount()
})

it('reads only the independently approved native Syslog segment for a live product window', async () => {
  mocks.liveSyslog.mockResolvedValue({ items: [], has_more: false, next_cursor: null, evidence: 'INDEPENDENTLY_VERIFIED_CLOSED_SEGMENT' })
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[0]!.vm.$emit('update:modelValue', 'SYSLOG')
  wrapper.findAllComponents({ name: 'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
  wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  expect(mocks.liveSyslog).toHaveBeenCalledWith({ ...binding, kind: 'SYSLOG', deviceId: '17', addressId: '13', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }, expect.anything())
  expect(mocks.syslog).not.toHaveBeenCalled(); expect(wrapper.text()).toContain('不代表整站历史')
  wrapper.unmount()
})

it('prefills only a real catalog-matched approved native target and time range', async () => {
  const approved = { ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  mocks.scope.mockResolvedValue(approved)
  const wrapper = open(); await flushPromises()
  expect(wrapper.text()).toContain('已选定当前局点')
  expect(mocks.devices).toHaveBeenCalledWith('19', expect.objectContaining({ search: { field: 'device_id', value: '17' } }))
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  expect(mocks.index).toHaveBeenCalledWith(approved, expect.objectContaining({ signal: expect.anything() }))
  wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T01:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  expect(wrapper.text()).not.toContain('已选定当前局点')
  wrapper.unmount()
})

it('does not prefill when the current address role differs from saved approval', async () => {
  mocks.scope.mockResolvedValue({ ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'PRIMARY', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' })
  const wrapper = open(); await flushPromises()
  expect(wrapper.text()).not.toContain('已选定当前局点')
  expect(wrapper.findAll('button').find(item => item.text() === '查询回放')!.attributes('disabled')).toBeDefined()
  expect(mocks.devices).toHaveBeenLastCalledWith('19', expect.objectContaining({ limit: 100 }))
  wrapper.unmount()
})

it('copies only the currently displayed verified history page and removes the action on switch', async () => {
  const approved = { ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  mocks.scope.mockResolvedValue(approved)
  const wrapper = open(); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '复制当前页')!.trigger('click'); await flushPromises()
  expect(mocks.clipboard).toHaveBeenCalledOnce()
  const content = mocks.clipboard.mock.calls[0]?.[0]
  expect(content).toContain('当前目录地址（不代表历史地址）')
  expect(content).toContain('站控设备\t10.0.0.3\t仅已提交事实索引')
  expect(content).not.toContain(binding.launchId)
  expect(wrapper.text()).toContain('已复制当前页')
  siteContextState.value = 'switching'; await flushPromises()
  expect(wrapper.text()).not.toContain('复制当前页')
  wrapper.unmount()
})

it('draws the complete verified selected Quick Ping group as real discrete points, and clears on switch', async () => {
  const approved = { ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  mocks.scope.mockResolvedValue(approved)
  const response = await mocks.facts()
  mocks.facts.mockClear()
  mocks.facts.mockResolvedValue({ ...response, facts: [
    { probe_sequence: 0, received_at: row.received_at, outcome: 'REPLY', rtt_ms: 0 },
    { probe_sequence: 1, received_at: '2026-12-21T08:00:01.123+08:00', outcome: 'NO_REPLY', rtt_ms: null },
    { probe_sequence: 2, received_at: '2026-12-21T08:00:02.123+08:00', outcome: 'REPLY', rtt_ms: 3 },
  ] })
  const wrapper = open(); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查看采样')!.trigger('click'); await flushPromises()
  const chart = wrapper.findComponent({ name: 'QuickPingChart' })
  expect(chart.exists()).toBe(true)
  expect(chart.props('discreteSamples')).toBe(true)
  expect(chart.props('rows')).toEqual([
    { received_at: row.received_at, target_ip: '备用管理地址', status: 'SUCCESS', rtt_display_ms: 0, loss_percent: 0 },
    { received_at: '2026-12-21T08:00:01.123+08:00', target_ip: '备用管理地址', status: 'PACKET_LOSS', rtt_display_ms: null, loss_percent: 100 },
    { received_at: '2026-12-21T08:00:02.123+08:00', target_ip: '备用管理地址', status: 'SUCCESS', rtt_display_ms: 3, loss_percent: 0 },
  ])
  siteContextState.value = 'switching'; await flushPromises()
  expect(wrapper.findComponent({ name: 'QuickPingChart' }).exists()).toBe(false)
  wrapper.unmount()
})
it('plots one copied Heartbeat probe with actual persisted target and explicit timeout without inferring the run', async () => {
  mocks.ready.mockResolvedValue({ ...wire, status: 'ready', profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1, stopped_copy_readonly: true })
  const hbRow = { ...row, session_id: null, run_id: 9, sequence: 1, task_id: null, capture_launch_id: null }
  mocks.index.mockResolvedValue({ items: [hbRow], has_more: false, next_cursor: null })
  mocks.heartbeat.mockResolvedValue({ received_at: row.received_at, probe_sequence: 1, outcome: 'NO_REPLY', rtt_ms: null, timeout_ms: 120, observed_target: '10.0.0.4' })
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[0]!.vm.$emit('update:modelValue', 'HEARTBEAT')
  wrapper.findAllComponents({ name: 'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
  wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查看采样')!.trigger('click'); await flushPromises()
  const chart = wrapper.findComponent({ name: 'QuickPingChart' })
  expect(chart.exists()).toBe(true)
  expect(chart.props('rows')).toEqual([{ received_at: row.received_at, target_ip: '备用管理地址 · 10.0.0.4', status: 'PACKET_LOSS', rtt_display_ms: null, loss_percent: 100 }])
  expect(wrapper.text()).toContain('一个 Heartbeat 探测')
  wrapper.unmount()
})
