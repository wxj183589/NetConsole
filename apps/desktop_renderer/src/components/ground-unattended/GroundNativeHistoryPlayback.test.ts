// @vitest-environment happy-dom
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import GroundNativeHistoryPlayback from './GroundNativeHistoryPlayback.vue'
import GroundNativeCombinedHistory from './GroundNativeCombinedHistory.vue'
import GroundNativeMrHistory from './GroundNativeMrHistory.vue'
import HistoryV2TimeNavigator from '../charts/HistoryV2TimeNavigator.vue'
import type { MappedSyslogFact } from '../../api/v2CopySyslogHistory'
import type { ApConnectionEvent } from '../../api/v2ApConnectionEvidence'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'

const binding = { siteId: '19', launchId: 'a'.repeat(32) }
const readQuickPingRaw = vi.hoisted(() => vi.fn())
const readSyslogRaw = vi.hoisted(() => vi.fn())
const readApRaw = vi.hoisted(() => vi.fn())
const closedAddressHistory = vi.hoisted(() => vi.fn())
const historicalAddresses = vi.hoisted(() => vi.fn())
vi.mock('../../api/client', async original => {
  const actual = await original<typeof import('../../api/client')>()
  return { ...actual, apiRequest: (path: string, options: Parameters<typeof actual.apiRequest>[1]) => {
    const prefix = '/api/v2/integer/history-index/device-addresses?'
    return path.startsWith(prefix) ? historicalAddresses(new URLSearchParams(path.slice(prefix.length)), options) : actual.apiRequest(path, options)
  } }
})
vi.mock('../../api/v2DeviceInventory', async original => ({
  ...await original<typeof import('../../api/v2DeviceInventory')>(), getSwitchManagementAddressHistory: closedAddressHistory,
}))
vi.mock('../../api/v2CollectionHistory', async original => ({
  ...await original<typeof import('../../api/v2CollectionHistory')>(), getV2QuickPingHistoryRawEvidence: readQuickPingRaw,
}))
const mocks = vi.hoisted(() => ({ mr: vi.fn(), ap:vi.fn(), locations:vi.fn(),locationDevices:vi.fn(),locationAddresses:vi.fn(),ready: vi.fn(), devices: vi.fn(), detail: vi.fn(), index: vi.fn(), scope: vi.fn(), facts: vi.fn(), heartbeat: vi.fn(), enrolledHeartbeat: vi.fn(), heartbeatRaw: vi.fn(), nativeHeartbeatFacts: vi.fn(), syslog: vi.fn(), enrolledSyslog: vi.fn(), unassociated: vi.fn(), enrolledUnassociated: vi.fn(), liveSyslog: vi.fn(), runtime: vi.fn(), status: vi.fn(), clipboard: vi.fn(), download: vi.fn() }))
vi.mock('../../api/v2IntegerCatalog', async original => ({ ...await original<typeof import('../../api/v2IntegerCatalog')>(),
  getIntegerRuntimeReady: mocks.ready, listIntegerCatalogDevices: mocks.devices, getIntegerCatalogDevice: mocks.detail, getIntegerQuickPingHistory: mocks.facts,
}))
vi.mock('../../api/v2IntegerHistoryIndex', async original => ({ ...await original<typeof import('../../api/v2IntegerHistoryIndex')>(), getIntegerHistoryIndex: mocks.index, getIntegerHistoryIndexScope: mocks.scope, getCopyHeartbeatFact: mocks.heartbeat, getEnrolledHeartbeatFact: mocks.enrolledHeartbeat, getEnrolledHeartbeatRawEvidence: mocks.heartbeatRaw }))
vi.mock('../../api/v2HistoryLocationScope', async original=>({...await original<typeof import('../../api/v2HistoryLocationScope')>(),readHistoryLocations:mocks.locations,readHistoryLocationDevices:mocks.locationDevices,readHistoryLocationAddresses:mocks.locationAddresses}))
vi.mock('../../api/v2NativeMrHistory', async original => ({...await original<typeof import('../../api/v2NativeMrHistory')>(),getNativeMrHistory:mocks.mr}))
vi.mock('../../api/v2ApConnectionEvidence', async original => ({...await original<typeof import('../../api/v2ApConnectionEvidence')>(),readApConnectionEvents:mocks.ap,readApConnectionRaw:readApRaw}))
vi.mock('../../api/v2IntegerHeartbeat', async original => ({ ...await original<typeof import('../../api/v2IntegerHeartbeat')>(), getIntegerHeartbeatFacts: mocks.nativeHeartbeatFacts }))
vi.mock('./QuickPingChart.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return { default: defineComponent({ name: 'QuickPingChart', props: { rows: Array, discreteSamples: Boolean, active: Boolean, intervalMs: Number, start: String, end: String },
    setup() { return () => h('div', { 'data-testid': 'actual-probe-chart' }) } }) }
})
vi.mock('../../api/v2CopySyslogHistory', async original => ({ ...await original<typeof import('../../api/v2CopySyslogHistory')>(), getCopySyslogHistory: mocks.syslog, getEnrolledSyslogHistory: mocks.enrolledSyslog, getCopyUnassociatedSyslogHistory: mocks.unassociated, getEnrolledUnassociatedSyslogHistory: mocks.enrolledUnassociated, readEnrolledSyslogRaw: readSyslogRaw }))
vi.mock('../../api/v2LiveSyslogReplay', () => ({ getLiveSyslogReplay: mocks.liveSyslog }))
vi.mock('../../platform/runtime', () => ({ downloadBackendResource: mocks.download, getRuntimeConfig: mocks.runtime, onPlatformRuntimeStatusChanged: mocks.status, getPlatformAdapter: () => ({writeClipboardText: mocks.clipboard}) }))
vi.mock('../table/NcDataTable.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return { default: defineComponent({ name: 'NcDataTable', props: { data: Array, columns: Array, tableId: String }, setup(props, { slots }) {
    return () => h('section', props.data?.map(row => h('div', slots['cell-actions']?.({ row }))))
  } }) }
})
const wire = { site_id: 19, launch_id: binding.launchId }
const device = { device_id: 17, name: '站控设备', kind: 'switch', org_id: null, retired: false }
const row = { session_id: 8, run_id: null, sequence: 0, task_id: 6, capture_launch_id: 'b'.repeat(32), source_id: 4, generation_id: 5,
  device_id: 17, address_id: 13, role: 'BACKUP', received_at: '2026-12-21T08:00:00.123+08:00', received_utc: '2026-12-21T00:00:00.123Z' }
const select = defineComponent({ name: 'ElSelect', props: ['modelValue'], emits: ['update:modelValue','change'], setup(_, { slots }) { return () => h('div', slots.default?.()) } })
const input = defineComponent({ name: 'ElInput', props: ['modelValue'], emits: ['update:modelValue'], setup() { return () => h('div') } })
const picker = defineComponent({ name: 'ElDatePicker', props: ['modelValue'], emits: ['update:modelValue', 'change'], setup() { return () => h('div') } })
const button = defineComponent({ props: { disabled: Boolean }, emits: ['click'], setup(props, { emit, slots }) { return () => h('button', { disabled: props.disabled, onClick: (event: MouseEvent) => emit('click', event) }, slots.default?.()) } })
const alert = defineComponent({ name:'ElAlert', props:['title'], setup(props) { return () => h('div', {role:'alert'}, props.title) } })
function open(syslogOnly = false) {
  return mount(GroundNativeHistoryPlayback, { props: {syslogOnly}, global: { stubs: { ElSelect: select, ElOption: true, ElDatePicker: picker, ElInput: input, ElButton: button, ElAlert: alert, ElTable: true, ElTableColumn: true } } })
}
const observedAddress = { address_id: 13, address: '10.0.0.3', role: 'BACKUP', address_closed: false }
const secondObservedAddress = { address_id: 14, address: '10.0.0.4', role: 'PRIMARY', address_closed: false }
function observedAddressPage(params: URLSearchParams, items = [observedAddress, secondObservedAddress]) {
  return { site_id: Number(params.get('site_id')), launch_id: params.get('requested_launch_id'), kind: params.get('kind'), device_id: Number(params.get('device_id')),
    received_from: params.get('received_from'), received_before: params.get('received_before'), evidence: 'COMMITTED_FACT_IDENTITIES_ONLY',
    coverage: 'PERSISTED_FACTS_WITHOUT_RAW_ENUMERATION', items, has_more: false, next_cursor: null }
}
beforeEach(() => {
  activeSiteContext.value = { siteId: binding.siteId, displayName: '站点', revision: binding.launchId }
  siteContextState.value = 'ready'
  mocks.status.mockReturnValue(() => undefined)
  mocks.clipboard.mockResolvedValue({ success: true })
  mocks.download.mockResolvedValue({ status: 'saved' })
  mocks.runtime.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: binding })
  mocks.ready.mockResolvedValue({ ...wire, status: 'ready', profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1 })
  mocks.scope.mockResolvedValue(undefined)
  historicalAddresses.mockReset().mockImplementation(async (params: URLSearchParams) => observedAddressPage(params))
  mocks.devices.mockResolvedValue({ ...wire, items: [device], has_more: false, next_cursor: null })
  mocks.detail.mockResolvedValue({ ...wire, device, addresses: { items: [{ address_id: 13, address: '10.0.0.3', role: 'BACKUP' }], has_more: false, next_cursor: null } })
  mocks.index.mockResolvedValue({ items: [row], has_more: true, next_cursor: { received_utc: row.received_utc, collection_id: 8, sequence: 0 } })
  mocks.ap.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  mocks.facts.mockResolvedValue({ ...wire, model: 'netconsole-v2-integer', schema_version: 1, task_id: 6, session_id: 8, prior_launch_id: row.capture_launch_id, has_more: false, next_cursor: null,
    evidence: 'MANIFEST_BOUND_COMMITTED_FACTS', target: { device_id: 17, address_id: 13, role: 'BACKUP', approved_address: null },
    facts: [{ probe_sequence: 0, received_at: row.received_at, outcome: 'REPLY', rtt_ms: 3 }] })
})

it('includes verified AP connection events in the native combined timeline and keeps AP paging independent', async () => {
  const event: ApConnectionEvent = {site_id:19,source_id:4,generation_id:5,device_id:17,address_id:13,current_catalog_role:'BACKUP',historical_role:null,
    task_id:6,task_session_id:8,raw_session_id:8,raw_stream_id:2,run_id:9,segment_id:10,sequence:11,
    received_ns:'1797811200123456789',reported_time_text:null,device_time_with_offset:null,raw_locator:'fixture.raw',raw_sha256:'a'.repeat(64),segment_receipt_sha256:'b'.repeat(64),
    raw_bytes:42,origin:'NATIVE_CAPTURE',reported_event_type:'MESH_LINKUP',event_kind:'LINK_UP',evidence_state:'PARSED',ap_name:null,ap_reported_state:null,
    peer_mac:'02:00:00:00:00:01',previous_peer_mac:null,peer_radio_mac:null,previous_peer_radio_mac:null,old_active_link_missing:null,ap_device_id:null,previous_ap_device_id:null,
    ap_identity_state:'UNKNOWN',previous_ap_identity_state:'UNKNOWN',transport:'UDP',source_ip:'10.0.0.3',source_port:514,reported_rssi:32,previous_reported_rssi:null,
    interface_name:null,reason_code:null,reason_raw:null,switch_reason_code:null,source_catalog_name:null,source_catalog_name_state:'UNAVAILABLE'}
  const matched: ApConnectionEvent = { ...event, task_id: 21, task_session_id: 22, sequence: 12, reporter_role_evidence: 'BACKUP',
    reporter_vehicle_location: { status: 'MATCHED', vehicle_id: '9007199254740993', fleet_code: 'Train-71' } }
  const unlocated: ApConnectionEvent = { ...event, sequence: 13, reporter_role_evidence: 'BACKUP',
    reporter_vehicle_location: { status: 'UNLOCATED', vehicle_id: null, fleet_code: null } }
  const apCursor = { received_ns: unlocated.received_ns, session_id: unlocated.raw_session_id, raw_stream_id: unlocated.raw_stream_id, sequence: unlocated.sequence }
  mocks.ap.mockImplementation(async (_target,options) => options.after ? {items:[],has_more:false,next_cursor:null} : {items:[event, matched, unlocated],has_more:true,next_cursor:apCursor})
  const target={...binding,deviceId:'17',addressId:'13',role:'BACKUP' as const,from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'}
  mocks.index.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  mocks.enrolledSyslog.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  mocks.mr.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  const wrapper=mount(GroundNativeCombinedHistory,{props:{target,copied:false,mrEligible:true},global:{stubs:{ElButton:button,V2SyslogRadioEventCell:true}}})
  try {
    await flushPromises()
    expect(mocks.ap).toHaveBeenCalledWith(target,expect.objectContaining({signal:expect.anything()}))
    const apLane=wrapper.find('[aria-label="AP 接入事件"]')
    expect(apLane.text()).toContain('LINK_UP')
    const [withoutEvidence, matchedRow, unlocatedRow] = apLane.findAll('li')
    expect(withoutEvidence!.text()).not.toContain('接收时车辆归属')
    expect(matchedRow!.text()).toContain('接收时车辆归属：Train-71')
    expect(unlocatedRow!.text()).toContain('接收时车辆归属：未确认')
    readApRaw.mockResolvedValueOnce(new TextEncoder().encode('original WMESH'))
    await matchedRow!.get('[data-testid="combined-ap-raw-read"]').trigger('click')
    await flushPromises()
    expect(readApRaw).toHaveBeenCalledWith(target, matched, expect.objectContaining({ after: undefined, signal: expect.anything() }))
    expect(matchedRow!.get('[data-testid="combined-ap-raw-preview"]').text()).toBe('original WMESH')
    expect(wrapper.findComponent(HistoryV2TimeNavigator).props('events')?.map(item=>item.event_id)).toContain('AP_CONNECTION:8:2:11')
    await apLane.get('[data-testid="ap-events-next"]').trigger('click');await flushPromises()
    expect(mocks.ap.mock.calls[1]?.[1]).toMatchObject({after:apCursor})
  } finally { wrapper.unmount() }
})
afterEach(() => { vi.resetAllMocks(); activeSiteContext.value = null; siteContextState.value = 'loading' })

it('replays separate WMESH facts and raw evidence for the current and closed address of one MR', async () => {
  const mr = { ...device, name: '车载 MR', kind: 'mr' }
  const oldAddress = { address_id: 13, address: '10.0.0.3', role: 'BACKUP', opened_at_ns: null, closed_at_ns: '1797814800000000000' }
  const replacement = { address_id: '9007199254740995', address: '10.0.0.4', role: 'BACKUP' }
  const oldEvent: ApConnectionEvent = {
    site_id:19,source_id:4,generation_id:5,device_id:17,address_id:13,current_catalog_role:'BACKUP',historical_role:null,
    task_id:6,task_session_id:8,raw_session_id:8,raw_stream_id:2,run_id:9,segment_id:10,sequence:11,
    received_ns:'1797811200123456789',reported_time_text:null,device_time_with_offset:null,raw_locator:'old.raw',
    raw_sha256:'a'.repeat(64),segment_receipt_sha256:'b'.repeat(64),raw_bytes:8,origin:'NATIVE_CAPTURE',
    reported_event_type:'MESH_ACTIVELINK_SWITCH',event_kind:'ACTIVE_LINK_SWITCH',evidence_state:'PARSED',ap_name:null,ap_reported_state:null,
    peer_mac:'02:00:00:00:00:01',previous_peer_mac:null,peer_radio_mac:null,previous_peer_radio_mac:null,old_active_link_missing:true,
    ap_device_id:null,previous_ap_device_id:null,ap_identity_state:'UNKNOWN',previous_ap_identity_state:'UNKNOWN',
    transport:'UDP',source_ip:oldAddress.address,source_port:514,reported_rssi:32,previous_reported_rssi:null,
    interface_name:null,reason_code:null,reason_raw:null,switch_reason_code:null,source_catalog_name:null,source_catalog_name_state:'UNAVAILABLE',
    reported_switch_position:{status:'UNKNOWN',reason:'DEVICE_TIME_UNAVAILABLE'},
  }
  const newEvent: ApConnectionEvent = {
    ...oldEvent, address_id:replacement.address_id, task_id:16, task_session_id:18, raw_session_id:18,
    received_ns:'1797818400123456789', raw_locator:'new.raw', raw_sha256:'c'.repeat(64), segment_receipt_sha256:'d'.repeat(64),
    peer_mac:'02:00:00:00:00:02', source_ip:replacement.address,
  }
  const empty = {items:[],has_more:false,next_cursor:null}
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.devices.mockResolvedValue({...wire, ...empty, items:[mr]})
  mocks.detail.mockResolvedValue({...wire,device:mr,addresses:{...empty,items:[replacement]}})
  closedAddressHistory.mockResolvedValue({...wire,model:'netconsole-v2-integer',schema_version:1,device_id:17,items:[oldAddress],next_cursor:null})
  mocks.index.mockResolvedValue(empty)
  mocks.enrolledSyslog.mockResolvedValue(empty)
  mocks.mr.mockResolvedValue(empty)
  mocks.ap.mockImplementation(async target => ({...empty,items:[target.addressId === '13' ? oldEvent : newEvent]}))
  readApRaw.mockImplementation(async (_target, event) => new TextEncoder().encode(event.raw_locator))
  const wrapper = open(true)
  try {
    const selectValue = async (label:string, value:string) => {
      wrapper.findAllComponents({name:'ElSelect'}).find(field => field.attributes('aria-label') === label)!.vm.$emit('update:modelValue',value)
      await flushPromises()
    }
    const replayEvent = async (addressId:string, event:ApConnectionEvent, other:ApConnectionEvent) => {
      await selectValue('管理地址', addressId)
      await wrapper.findAll('button').find(item => item.text() === '多来源时间轴')!.trigger('click')
      await flushPromises()
      const target = {...binding,deviceId:'17',addressId,role:'BACKUP',from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'}
      expect(mocks.ap).toHaveBeenLastCalledWith(target,expect.objectContaining({signal:expect.anything()}))
      const lane = wrapper.get('[aria-label="AP 接入事件"]')
      expect(lane.text()).toContain(event.peer_mac)
      expect(lane.text()).not.toContain(other.peer_mac)
      expect(lane.text()).toContain('事件位置未确认')
      await lane.get('[data-testid="combined-ap-raw-read"]').trigger('click')
      await flushPromises()
      expect(readApRaw).toHaveBeenLastCalledWith(target,event,expect.objectContaining({signal:expect.anything()}))
      expect(lane.get('[data-testid="combined-ap-raw-preview"]').text()).toBe(event.raw_locator)
    }
    await flushPromises()
    await selectValue('设备','17')
    wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')])
    await replayEvent(replacement.address_id,newEvent,oldEvent)
    await wrapper.get('[data-testid="ground-closed-addresses"]').trigger('click'); await flushPromises()
    expect(closedAddressHistory).toHaveBeenCalledWith('19',binding.launchId,'17',null,expect.anything())
    expect(wrapper.findAll('el-option-stub').some(option => option.attributes('label')?.includes('10.0.0.3（已关闭）'))).toBe(true)
    await replayEvent('13', oldEvent, newEvent)
  } finally { wrapper.unmount() }
})

it('rejects an unverified history address page and discards a pending page after an MR change', async () => {
  const first = {...device,kind:'mr'}
  const second = {...first,device_id:18}
  const empty = {items:[],has_more:false,next_cursor:null}
  const page = {...wire,model:'netconsole-v2-integer',schema_version:1,device_id:17,next_cursor:null,
    items:[{address_id:13,address:'10.0.0.3',role:'BACKUP',opened_at_ns:null,closed_at_ns:'1797814800000000000'}]}
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.devices.mockResolvedValue({...wire,...empty,items:[first,second]})
  mocks.detail.mockImplementation(async (_site,id) => ({...wire,device:id==='17'?first:second,addresses:empty}))
  let releasePage!: (value:typeof page) => void
  closedAddressHistory.mockResolvedValueOnce({...page,site_id:20})
    .mockResolvedValueOnce({...page,items:[{...page.items[0],role:'STATUS'}]})
    .mockImplementationOnce(() => new Promise(resolve => { releasePage=resolve }))
  const wrapper = open(true)
  try {
    const selectDevice = async (value:string) => {
      wrapper.findAllComponents({name:'ElSelect'}).find(field => field.attributes('aria-label') === '设备')!.vm.$emit('update:modelValue',value)
      await flushPromises()
    }
    const loadClosed = async () => {
      await wrapper.get('[data-testid="ground-closed-addresses"]').trigger('click'); await flushPromises()
    }
    const containsClosed = () => wrapper.findAll('el-option-stub').some(option => option.attributes('label')?.includes('已关闭'))
    await flushPromises()
    await selectDevice('17')
    await loadClosed()
    expect(wrapper.text()).toContain('历史管理地址未能核实')
    expect(containsClosed()).toBe(false)
    await loadClosed()
    expect(wrapper.text()).toContain('历史管理地址未能核实')
    expect(containsClosed()).toBe(false)
    await loadClosed()
    const pendingSignal = closedAddressHistory.mock.calls.at(-1)?.[4] as AbortSignal
    await selectDevice('18')
    expect(pendingSignal.aborted).toBe(true)
    releasePage(page); await flushPromises()
    expect(containsClosed()).toBe(false)
    expect(mocks.ap).not.toHaveBeenCalled()
    expect(readApRaw).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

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

it.each(['single', 'multi'] as const)('shows safe retry feedback and clears busy state after a rejected %s V2 download', async (mode) => {
  const wrapper=open();await flushPromises()
  if(mode==='single'){
    wrapper.findAllComponents({name:'ElSelect'})[0]!.vm.$emit('update:modelValue','HEARTBEAT')
    wrapper.findAllComponents({name:'ElSelect'})[1]!.vm.$emit('update:modelValue','17');await flushPromises()
    wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','13')
    wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]);await flushPromises()
  }else{
    mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
    mocks.detail.mockResolvedValue({...wire,device,addresses:{items:[{address_id:13,address:'10.0.0.3',role:'BACKUP'},{address_id:14,address:'10.0.0.4',role:'PRIMARY'}],has_more:false,next_cursor:null}})
    wrapper.unmount()
    const multi=open();await flushPromises()
    multi.findAllComponents({name:'ElSelect'})[1]!.vm.$emit('update:modelValue','17');await flushPromises()
    multi.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','13');await flushPromises()
    multi.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]);await flushPromises()
    await multi.findAll('button').find(item=>item.text()==='加入多地址范围')!.trigger('click')
    mocks.download.mockRejectedValueOnce(new Error('private native save path detail'))
    await multi.findAll('button').find(item=>item.text()==='导出所选多地址 Raw/Facts')!.trigger('click');await flushPromises()
    expect(multi.text()).toContain('多地址导出失败，可重试。')
    expect(multi.text()).not.toContain('private native save path detail')
    expect(multi.findAll('button').find(item=>item.text()==='导出所选多地址 Raw/Facts')!.attributes('disabled')).toBeUndefined()
    multi.unmount();return
  }
  mocks.download.mockRejectedValueOnce(new Error('private native save path detail'))
  await wrapper.findAll('button').find(item=>item.text()==='导出 V2 Raw/Facts')!.trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('V2 导出失败，可重试。')
  expect(wrapper.text()).not.toContain('private native save path detail')
  expect(wrapper.findAll('button').find(item=>item.text()==='导出 V2 Raw/Facts')!.attributes('disabled')).toBeUndefined()
  wrapper.unmount()
})

it.each([false, true])('exports the supported Heartbeat V2 range (stopped copy: %s)', async (stoppedCopy) => {
  if (stoppedCopy) mocks.ready.mockResolvedValue({ ...wire, status: 'ready', profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1, stopped_copy_readonly: true })
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[0]!.vm.$emit('update:modelValue', 'HEARTBEAT')
  wrapper.findAllComponents({ name: 'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
  wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '导出 V2 Raw/Facts')!.trigger('click'); await flushPromises()
  expect(mocks.download).toHaveBeenCalledWith(expect.objectContaining({
    apiPath: '/api/v2/integer/unattended/history/export',
    query: expect.objectContaining({operation:'HEARTBEAT',device_id:'17',address_id:'13'}),
    suggestedName: 'netconsole-v2-unattended-heartbeat.json',
  }))
  expect(mocks.download.mock.lastCall?.[0].query.role).toBe(stoppedCopy ? 'BACKUP' : undefined)
  expect(wrapper.text()).toContain('V2 Raw/Facts 对账文件已保存')
  wrapper.unmount()
})

it('drops probe collection identifiers on target or operation changes and keeps them for the same target and a new time range', async () => {
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.devices.mockResolvedValue({...wire,items:[device,{...device,device_id:18,name:'另一站控设备'}],has_more:false,next_cursor:null})
  mocks.detail.mockImplementation(async (_scope, deviceId) => ({...wire,device:{...device,device_id:Number(deviceId)},addresses:{items:[
    {address_id:13,address:'10.0.0.3',role:'BACKUP'},{address_id:14,address:'10.0.0.4',role:'PRIMARY'},
  ],has_more:false,next_cursor:null}}))
  mocks.index.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  const wrapper = open()
  try {
    await flushPromises()
    const select = (label: string, value: string) => wrapper.findAllComponents({name:'ElSelect'}).find(entry=>entry.attributes('aria-label')===label)!.vm.$emit('update:modelValue', value)
    const field = (label: string) => wrapper.findAllComponents({name:'ElInput'}).find(entry=>entry.attributes('aria-label')===label)!
    const range = (begin: string) => wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date(begin),new Date('2026-12-22T00:00:00Z')])
    const query = async () => {
      await wrapper.findAll('button').find(item=>item.text()==='查询回放')!.trigger('click');await flushPromises()
      return mocks.index.mock.calls.at(-1)?.[0]
    }
    select('设备','17');await flushPromises()
    select('管理地址','13');range('2026-12-21T00:00:00Z');await flushPromises()
    field('会话 ID').vm.$emit('update:modelValue','9007199254740993')
    range('2026-12-21T00:00:01Z');await flushPromises()
    expect(await query()).toMatchObject({kind:'QUICK_PING',addressId:'13',from:'2026-12-21T00:00:01.000Z',collectionId:'9007199254740993'})
    select('管理地址','14');await flushPromises()
    expect(await query()).toMatchObject({kind:'QUICK_PING',addressId:'14'})
    expect(mocks.index.mock.calls.at(-1)?.[0]).not.toHaveProperty('collectionId')
    field('会话 ID').vm.$emit('update:modelValue','9007199254740994');await flushPromises()
    wrapper.findAllComponents({name:'ElSelect'})[0]!.vm.$emit('update:modelValue','HEARTBEAT');await flushPromises()
    expect(await query()).toMatchObject({kind:'HEARTBEAT',addressId:'14'})
    expect(mocks.index.mock.calls.at(-1)?.[0]).not.toHaveProperty('collectionId')
    expect(field('运行 ID').props('modelValue')).toBe('')
    field('运行 ID').vm.$emit('update:modelValue','9007199254740995');await flushPromises()
    select('设备','18');await flushPromises()
    select('管理地址','14');await flushPromises()
    expect(await query()).toMatchObject({kind:'HEARTBEAT',deviceId:'18',addressId:'14'})
    expect(mocks.index.mock.calls.at(-1)?.[0]).not.toHaveProperty('collectionId')
  } finally { wrapper.unmount() }
})

it.each([undefined, '9007199254740993'])('exports Quick Ping only from enrolled history with the selected target, interval and session %s', async (session) => {
  mocks.ready.mockResolvedValue({ ...wire, status: 'ready', profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1, enrolled_history_read: true })
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
  if (session) wrapper.findAllComponents({ name: 'ElInput' }).find(input => input.attributes('aria-label') === '会话 ID')!.vm.$emit('update:modelValue', session)
  wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '导出 V2 Raw/Facts')!.trigger('click'); await flushPromises()
  const request = mocks.download.mock.calls[0]?.[0]
  expect(request.apiPath).toBe('/api/v2/integer/unattended/history/export')
  expect(request.query).toEqual({
    site_id: '19', requested_launch_id: binding.launchId, operation: 'QUICK_PING',
    from_at: '2026-12-21T00:00:00.000Z', before_at: '2026-12-22T00:00:00.000Z', format: 'json',
    device_id: '17', address_id: '13', role: 'BACKUP', ...(session ? { collection_id: session } : {}),
  })
  expect(wrapper.text()).toContain('V2 Raw/Facts 对账文件已保存')
  wrapper.unmount()
})

it('exports the selected Syslog address and multi-day interval without whole-site confirmation or stale completion',async()=>{
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  const wrapper=open(true);await flushPromises()
  const select=(label:string)=>wrapper.findAllComponents({name:'ElSelect'}).find(w=>w.attributes('aria-label')===label)!
  select('设备').vm.$emit('update:modelValue','17');await flushPromises()
  select('管理地址').vm.$emit('update:modelValue','13')
  const picker=wrapper.findComponent({name:'ElDatePicker'})
  picker.vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-23T00:00:00Z')]);await flushPromises()
  const button=wrapper.get('[data-testid="export-selected-syslog-messages"]')
  const siteButton=wrapper.findAll('button').find(w=>w.text()==='导出整站 Syslog Raw/Facts')!
  expect(siteButton.attributes('disabled')).toBeDefined()
  await button.trigger('click');await flushPromises()
  expect(mocks.download).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    apiPath:'/api/v2/integer/history-index/wmesh-event-export',suggestedName:'netconsole-v2-syslog-messages.json',
    query:{site_id:'19',requested_launch_id:binding.launchId,device_id:'17',address_id:'13',role:'BACKUP',
      from_at:'2026-12-21T00:00:00.000Z',before_at:'2026-12-23T00:00:00.000Z',event_type:'SYSLOG_ALL',format:'json'}}))
  expect(wrapper.text()).toContain('所选地址原始日志及事实对账文件已保存')
  expect((wrapper.get('[data-testid="confirm-site-syslog-export"]').element as HTMLInputElement).checked).toBe(false)
  let finish!:(value:unknown)=>void
  mocks.download.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
  await button.trigger('click');await flushPromises()
  picker.vm.$emit('update:modelValue',[new Date('2026-12-22T00:00:00Z'),new Date('2026-12-24T00:00:00Z')]);await flushPromises()
  finish({status:'saved'});await flushPromises()
  expect(wrapper.text()).not.toContain('所选地址原始日志及事实对账文件已保存')
  expect(mocks.download).toHaveBeenCalledTimes(2)
  expect(siteButton.attributes('disabled')).toBeDefined()
  wrapper.unmount()
})

it('requires explicit fresh confirmation before exporting site-wide Syslog instead of the selected device', async () => {
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[0]!.vm.$emit('update:modelValue', 'SYSLOG')
  wrapper.findAllComponents({ name: 'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
  const picker = wrapper.findComponent({ name: 'ElDatePicker' })
  picker.vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  const button = wrapper.findAll('button').find(item => item.text() === '导出整站 Syslog Raw/Facts')!
  const confirm = wrapper.get('[data-testid="confirm-site-syslog-export"]')
  expect(wrapper.text()).toContain('不限当前回放所选设备、地址或可见页')
  expect(button.attributes('disabled')).toBeDefined()
  await button.trigger('click')
  expect(mocks.download).not.toHaveBeenCalled()
  await confirm.setValue(true)
  // Changing the time range requires a new affirmative site-scope choice.
  picker.vm.$emit('update:modelValue', [new Date('2026-12-21T01:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  expect(button.attributes('disabled')).toBeDefined()
  expect((confirm.element as HTMLInputElement).checked).toBe(false)
  await confirm.setValue(true)
  await button.trigger('click'); await flushPromises()
  const request = mocks.download.mock.calls[0]?.[0]
  expect(new URLSearchParams(request.query)).toEqual(new URLSearchParams({
    site_id: '19', requested_launch_id: binding.launchId, operation: 'SYSLOG',
    from_at: '2026-12-21T01:00:00.000Z', before_at: '2026-12-22T00:00:00.000Z', format: 'json',
  }))
  expect(wrapper.text()).toContain('整站 Syslog Raw/Facts 对账文件已保存')
  expect(button.attributes('disabled')).toBeDefined()
  wrapper.unmount()
})

it('does not attach a completed native download to a changed selection or allow a download from a stale launch', async () => {
  let release!: (value: { status: 'saved' }) => void
  mocks.download.mockReturnValue(new Promise(resolve => { release = resolve }))
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[0]!.vm.$emit('update:modelValue', 'HEARTBEAT')
  wrapper.findAllComponents({ name: 'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
  const picker = wrapper.findComponent({ name: 'ElDatePicker' })
  picker.vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  const button = wrapper.findAll('button').find(item => item.text() === '导出 V2 Raw/Facts')!
  await button.trigger('click'); await flushPromises()
  expect(mocks.download).toHaveBeenCalledOnce()
  const pending = '[data-testid="ground-history-export-pending"]'
  expect(wrapper.get(pending).attributes('role')).toBe('status')
  picker.vm.$emit('update:modelValue', null); await flushPromises()
  expect(wrapper.findAll('button').some(item => item.text() === '导出 V2 Raw/Facts')).toBe(false)
  expect(wrapper.get(pending).text()).toContain('导出仍在进行')
  release({ status: 'saved' }); await flushPromises()
  expect(wrapper.find(pending).exists()).toBe(false)
  expect(wrapper.text()).not.toContain('V2 Raw/Facts 对账文件已保存')
  picker.vm.$emit('update:modelValue', [new Date('2026-12-21T02:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  mocks.runtime.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { ...binding, launchId: 'c'.repeat(32) } })
  await wrapper.findAll('button').find(item => item.text() === '导出 V2 Raw/Facts')!.trigger('click'); await flushPromises()
  expect(mocks.download).toHaveBeenCalledOnce()
  wrapper.unmount()
})

it('searches formal device catalog by name rather than loading the entire station', async () => {
  const wrapper = open(); await flushPromises()
  wrapper.findComponent({ name: 'ElInput' }).vm.$emit('update:modelValue', '站控'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '搜索设备')!.trigger('click'); await flushPromises()
  expect(mocks.devices).toHaveBeenLastCalledWith('19', expect.objectContaining({ limit: 100, search: { field: 'name', value: '站控' } }))
  wrapper.unmount()
})

it.each([false, true])('uses the saved Syslog mapping for independently verified stopped copies (Syslog-only: %s)', async (syslogOnly) => {
  mocks.ready.mockResolvedValue({ ...wire, status: 'ready', profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1, stopped_copy_readonly: true })
  mocks.syslog.mockResolvedValue({ items: [], has_more: false, next_cursor: null, evidence: 'MANIFEST_BOUND_COMMITTED_FACTS' })
  const wrapper = open(syslogOnly); await flushPromises()
  const select = (label: string, value: string) => wrapper.findAllComponents({ name: 'ElSelect' })
    .find(item => item.attributes('aria-label') === label)!.vm.$emit('update:modelValue', value)
  if (!syslogOnly) select('采集来源', 'SYSLOG')
  select('设备', '17'); await flushPromises()
  select('管理地址', '13')
  wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  expect(mocks.syslog).toHaveBeenCalledWith({ ...binding, kind: 'SYSLOG', deviceId: '17', addressId: '13', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }, expect.objectContaining({ signal: expect.anything() }))
  expect(mocks.index).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('不推断历史地址角色或无线事件')
  await wrapper.findAll('button').find(item => item.text() === '核对所选范围')!.trigger('click'); await flushPromises()
  expect(mocks.syslog.mock.calls[1]?.[1]).toMatchObject({ after:undefined, limit:64 })
  expect(wrapper.text()).toContain('已核对 1 页 / 0 条')
  expect(wrapper.text()).toContain('整站副本按已验证清单读取')
  expect(wrapper.text()).not.toContain('仅读取当前独立批准的一个已关段 Syslog 段')
  expect(wrapper.find('[data-testid="export-selected-syslog-messages"]').exists()).toBe(false)
  const siteExport = wrapper.findAll('button').find(item => item.text() === '导出整站 Syslog Raw/Facts')!
  expect(siteExport.attributes('disabled')).toBeDefined()
  await wrapper.get('[data-testid="confirm-site-syslog-export"]').setValue(true)
  await siteExport.trigger('click'); await flushPromises()
  expect(mocks.download).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    apiPath: '/api/v2/integer/unattended/history/export',
    query: { site_id: '19', requested_launch_id: binding.launchId, operation: 'SYSLOG', format: 'json',
      from_at: '2026-12-21T00:00:00.000Z', before_at: '2026-12-22T00:00:00.000Z' },
  }))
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
  expect(wrapper.text()).toContain('V2 文件导出只接受持久 History')
  expect(wrapper.findAll('button').some(item => item.text() === '核对所选范围')).toBe(false)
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

it.each(['QUICK_PING', 'HEARTBEAT'] as const)('uses the observed %s address role for each selected time window', async kind => {
  mocks.ready.mockResolvedValue({ ...wire, status:'ready', profile:'persistent-readonly', model:'netconsole-v2-integer', schema_version:1, enrolled_history_read:true })
  const from = '2026-12-21T00:00:00.000Z', swap = '2026-12-21T12:00:00.000Z', before = '2026-12-22T00:00:00.000Z'
  historicalAddresses.mockImplementation(async (params: URLSearchParams) => observedAddressPage(params, [
    { ...observedAddress, role: params.get('received_before') === swap ? 'PRIMARY' : 'BACKUP' },
  ]))
  mocks.index.mockResolvedValue({ items:[], has_more:false, next_cursor:null })
  const wrapper = open()
  try {
    await flushPromises()
    const select = (label: string, value: string) => wrapper.findAllComponents({ name:'ElSelect' }).find(item => item.attributes('aria-label') === label)!.vm.$emit('update:modelValue', value)
    const selectRange = (start: string, end: string) => wrapper.findComponent({ name:'ElDatePicker' }).vm.$emit('update:modelValue', [new Date(start), new Date(end)])
    const query = () => wrapper.findAll('button').find(item => item.text() === '查询回放')!
    select('采集来源', kind); select('设备', '17'); await flushPromises()
    select('管理地址', '13'); selectRange(from, swap); await flushPromises()
    expect(historicalAddresses).toHaveBeenCalledTimes(1)
    expect(Object.fromEntries(historicalAddresses.mock.calls[0]![0])).toMatchObject({ site_id:'19', requested_launch_id:binding.launchId, kind, device_id:'17', received_from:from, received_before:swap })
    expect(wrapper.text()).toContain('所选时段的历史角色为主管理地址，当前目录角色为备用管理地址')
    await query().trigger('click'); await flushPromises()
    expect(mocks.index).toHaveBeenLastCalledWith({ ...binding, kind, deviceId:'17', addressId:'13', role:'PRIMARY', from, before:swap }, expect.any(Object))
    selectRange(swap, before); await flushPromises()
    await query().trigger('click'); await flushPromises()
    expect(mocks.index).toHaveBeenLastCalledWith({ ...binding, kind, deviceId:'17', addressId:'13', role:'BACKUP', from:swap, before }, expect.any(Object))
  } finally { wrapper.unmount() }
})

it.each(['empty', 'conflicting role', 'wrong device', 'request failure'] as const)('blocks direct history replay on %s address evidence', async failure => {
  mocks.ready.mockResolvedValue({ ...wire, status:'ready', profile:'persistent-readonly', model:'netconsole-v2-integer', schema_version:1, enrolled_history_read:true })
  historicalAddresses.mockImplementation(async (params: URLSearchParams) => {
    if (failure === 'request failure') throw new Error('internal error')
    if (failure === 'wrong device') return { ...observedAddressPage(params), device_id:99 }
    return observedAddressPage(params, failure === 'empty' ? [] : [{ ...observedAddress, role:'PRIMARY' }, observedAddress])
  })
  const wrapper = open()
  try {
    await flushPromises()
    const selectors = wrapper.findAllComponents({ name:'ElSelect' })
    selectors[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
    selectors[2]!.vm.$emit('update:modelValue', '13')
    wrapper.findComponent({ name:'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')])
    await flushPromises()
    const button = (label: string) => wrapper.findAll('button').find(item => item.text() === label)!
    expect(button('查询回放').attributes('disabled')).toBeDefined()
    expect(button('加入多地址范围').attributes('disabled')).toBeDefined()
    await button('查询回放').trigger('click')
    expect(mocks.index).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain(failure === 'empty' ? '没有已提交的历史观测' : failure === 'conflicting role'
      ? '请缩短时间范围' : '未能核实历史地址')
    if (failure === 'request failure') {
      historicalAddresses.mockImplementation(async (params: URLSearchParams) => observedAddressPage(params, [observedAddress]))
      await button('重试').trigger('click'); await flushPromises()
      expect(button('查询回放').attributes('disabled')).toBeUndefined()
    }
  } finally { wrapper.unmount() }
})

it.each(['window', 'device', 'site', 'launch'] as const)('cancels a historical address read after switching %s', async changed => {
  mocks.ready.mockResolvedValue({ ...wire, status:'ready', profile:'persistent-readonly', model:'netconsole-v2-integer', schema_version:1, enrolled_history_read:true })
  const otherDevice = { ...device, device_id:18 }
  mocks.devices.mockResolvedValue({ ...wire, items:[device, otherDevice], has_more:false, next_cursor:null })
  mocks.detail.mockImplementation(async (_site, id) => ({ ...wire, device: id === '17' ? device : otherDevice,
    addresses:{ items:[observedAddress], has_more:false, next_cursor:null } }))
  let finish!: () => void
  historicalAddresses.mockImplementationOnce((params: URLSearchParams) => new Promise(resolve => {
    finish = () => resolve(observedAddressPage(params, [{ ...observedAddress, role:'PRIMARY' }]))
  })).mockImplementation(async (params: URLSearchParams) => observedAddressPage(params, [observedAddress]))
  const wrapper = open()
  try {
    await flushPromises()
    const select = (label: string, value: string) => wrapper.findAllComponents({ name:'ElSelect' }).find(item => item.attributes('aria-label') === label)!.vm.$emit('update:modelValue', value)
    const selectRange = (start: string) => wrapper.findComponent({ name:'ElDatePicker' }).vm.$emit('update:modelValue', [new Date(start), new Date('2026-12-22T00:00:00Z')])
    select('设备', '17'); await flushPromises()
    select('管理地址', '13'); selectRange('2026-12-21T00:00:00Z'); await flushPromises()
    const signal: AbortSignal = historicalAddresses.mock.calls[0]![1].signal
    const query = () => wrapper.findAll('button').find(item => item.text() === '查询回放')!
    expect(query().attributes('disabled')).toBeDefined()

    if (changed === 'window') selectRange('2026-12-21T11:00:00Z')
    if (changed === 'device') { select('设备', '18'); await flushPromises(); select('管理地址', '13') }
    if (changed === 'site') activeSiteContext.value = { siteId:'20', revision:binding.launchId, displayName:'另一局点' }
    if (changed === 'launch') {
      const launchId = 'c'.repeat(32)
      mocks.runtime.mockReturnValue({ hostType:'electron', integerPersistentReadOnly:{ ...binding, launchId } })
      activeSiteContext.value = { siteId:binding.siteId, revision:launchId, displayName:'站点' }
    }
    expect(signal.aborted).toBe(true)
    finish(); await flushPromises()
    expect(wrapper.text()).not.toContain('所选时段的历史角色为主管理地址')
    if (changed === 'window' || changed === 'device') {
      await query().trigger('click'); await flushPromises()
      expect(mocks.index).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ role:'BACKUP', deviceId: changed === 'device' ? '18' : '17' }), expect.any(Object))
    } else {
      expect(query().attributes('disabled')).toBeDefined()
      expect(mocks.index).not.toHaveBeenCalled()
    }
  } finally { wrapper.unmount() }
})

it('waits for an address role on the next page before enabling direct replay', async () => {
  mocks.ready.mockResolvedValue({ ...wire, status:'ready', profile:'persistent-readonly', model:'netconsole-v2-integer', schema_version:1, enrolled_history_read:true })
  const last = { ...observedAddress, address_id:100, role:'PRIMARY' }
  mocks.detail.mockResolvedValue({ ...wire, device, addresses:{ items:[last], has_more:false, next_cursor:null } })
  let finish!: () => void
  historicalAddresses.mockImplementationOnce(async (params: URLSearchParams) => ({
    ...observedAddressPage(params, Array.from({ length:100 }, (_, i) => ({ ...last, address_id:i + 1 }))),
    has_more:true, next_cursor:{ address_id:last.address_id, role:last.role },
  })).mockImplementationOnce((params: URLSearchParams) => new Promise(resolve => {
    finish = () => resolve(observedAddressPage(params, [{ ...last, role:'BACKUP' }]))
  }))
  const wrapper = open()
  try {
    await flushPromises()
    const selectors = wrapper.findAllComponents({ name:'ElSelect' })
    selectors[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
    selectors[2]!.vm.$emit('update:modelValue', '100')
    wrapper.findComponent({ name:'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')])
    await flushPromises()
    expect(Object.fromEntries(historicalAddresses.mock.calls[1]![0])).toMatchObject({ after_address_id:'100', after_role:'PRIMARY' })
    const query = () => wrapper.findAll('button').find(item => item.text() === '查询回放')!
    expect(query().attributes('disabled')).toBeDefined()
    finish(); await flushPromises()
    expect(query().attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('请缩短时间范围')
  } finally { wrapper.unmount() }
})

it('replays and reads Raw for an observed closed address absent from the active Catalog', async () => {
  mocks.ready.mockResolvedValue({ ...wire, status:'ready', profile:'persistent-readonly', model:'netconsole-v2-integer', schema_version:1, enrolled_history_read:true })
  const old = { address_id:7, address:'192.0.2.7', role:'PRIMARY', address_closed:true }
  const fact = { ...row, address_id:old.address_id, role:old.role }
  const receipt = 'a'.repeat(64)
  historicalAddresses.mockImplementation(async (params: URLSearchParams) => observedAddressPage(params, [old]))
  mocks.index.mockResolvedValue({ items:[fact], has_more:false, next_cursor:null })
  mocks.facts.mockResolvedValue({ ...wire, model:'netconsole-v2-integer', schema_version:1,
    task_id:fact.task_id, session_id:fact.session_id, prior_launch_id:fact.capture_launch_id,
    source_id:fact.source_id, generation_id:fact.generation_id, evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED',
    target:{ device_id:fact.device_id, address_id:old.address_id, role:old.role, approved_address:old.address },
    has_more:false, next_cursor:null,
    facts:[{ probe_sequence:fact.sequence, received_at:fact.received_at, outcome:'REPLY', rtt_ms:3, raw_receipt_sha256:receipt }],
  })
  readQuickPingRaw.mockResolvedValue(new TextEncoder().encode('verified closed address evidence'))
  const wrapper = open()
  try {
    await flushPromises()
    const selectors = wrapper.findAllComponents({ name:'ElSelect' })
    selectors[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
    wrapper.findComponent({ name:'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')])
    await flushPromises()
    expect(wrapper.get('[aria-label="管理地址"] [value="7"]').attributes('label')).toContain('192.0.2.7（已关闭）')
    selectors[2]!.vm.$emit('update:modelValue', '7'); await flushPromises()
    const click = async (label: string) => { await wrapper.findAll('button').find(item => item.text() === label)!.trigger('click'); await flushPromises() }
    await click('查询回放')
    expect(mocks.index).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ deviceId:'17', addressId:'7', role:'PRIMARY' }), expect.any(Object))
    await click('查看采样')
    await wrapper.get('[data-testid="combined-quick-ping-raw-read"]').trigger('click'); await flushPromises()
    expect(readQuickPingRaw).toHaveBeenCalledExactlyOnceWith(binding, {
      task_id:'6', collection_id:'8', sequence:0, capture_launch_id:fact.capture_launch_id, receipt_sha256:receipt,
    }, expect.any(AbortSignal))
    expect(wrapper.text()).toContain('verified closed address evidence')
  } finally { wrapper.unmount() }
})

it('prefills the approved historical role for an exact address ID after a role swap', async () => {
  const approved = { ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'PRIMARY', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  mocks.scope.mockResolvedValue(approved)
  mocks.index.mockResolvedValue({ items: [{ ...row, role: 'PRIMARY' }], has_more: false, next_cursor: null })
  const wrapper = open(); await flushPromises()
  expect(wrapper.text()).toContain('已选定当前局点')
  expect(wrapper.text()).toContain('已批准的历史角色为主管理地址，当前目录角色为备用管理地址')
  const query = wrapper.findAll('button').find(item => item.text() === '查询回放')!
  await query.trigger('click'); await flushPromises()
  expect(mocks.index).toHaveBeenLastCalledWith(approved, expect.objectContaining({ signal: expect.anything() }))

  const narrowed = { ...approved, from: '2026-12-21T01:00:00.000Z' }
  wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', [new Date(narrowed.from), new Date(narrowed.before)])
  await flushPromises()
  await query.trigger('click'); await flushPromises()
  expect(mocks.index).toHaveBeenLastCalledWith(narrowed, expect.objectContaining({ signal: expect.anything() }))

  const addressSelect = wrapper.findAllComponents({ name: 'ElSelect' }).find(item => item.attributes('aria-label') === '管理地址')!
  addressSelect.vm.$emit('update:modelValue', '')
  addressSelect.vm.$emit('update:modelValue', '13')
  await flushPromises()
  expect(wrapper.text()).not.toContain('已批准的历史角色为')
  await query.trigger('click'); await flushPromises()
  expect(mocks.index).toHaveBeenLastCalledWith({ ...narrowed, role: 'BACKUP' }, expect.objectContaining({ signal: expect.anything() }))
  wrapper.unmount()
})

it.each(['unknown address', 'different device', 'ambiguous address'])('refuses approved prefill with %s', async mismatch => {
  const approved = { ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'PRIMARY', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  mocks.scope.mockResolvedValue(mismatch === 'unknown address' ? { ...approved, addressId: '77' } : approved)
  if (mismatch === 'different device') mocks.devices.mockResolvedValueOnce({ ...wire, items: [{ ...device, device_id: 18 }], has_more: false, next_cursor: null })
  if (mismatch === 'ambiguous address') {
    const address = { address_id: 13, address: '10.0.0.3', role: 'BACKUP' }
    mocks.detail.mockResolvedValue({ ...wire, device, addresses: { items: [address, { ...address, role: 'PRIMARY' }], has_more: false, next_cursor: null } })
  }
  const wrapper = open(); await flushPromises()
  expect(wrapper.text()).not.toContain('已选定当前局点')
  expect(wrapper.text()).not.toContain('已批准的历史角色为')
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
it('reads a current-run Heartbeat fact only when its persisted identity and timestamp match the selected History row', async () => {
  const hbRow = { ...row, session_id: null, run_id: 9, sequence: 1, task_id: null, capture_launch_id: null }
  mocks.index.mockResolvedValue({ items: [hbRow], has_more: false, next_cursor: null })
  mocks.nativeHeartbeatFacts.mockResolvedValue({ ...wire, model: 'netconsole-v2-integer', schema_version: 1, run_id: 9, facts: [
    { run_id: 9, sequence: 1, site_id: 19, source_id: 4, generation_id: 5, device_id: 17, address_id: 13, role: 'BACKUP', received_at: hbRow.received_at, probe_sequence: 1, outcome: 'NO_REPLY', rtt_ms: null, timeout_ms: 120 },
  ], count: 1 })
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[0]!.vm.$emit('update:modelValue', 'HEARTBEAT')
  wrapper.findAllComponents({ name: 'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
  wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查看采样')!.trigger('click'); await flushPromises()
  expect(mocks.nativeHeartbeatFacts).toHaveBeenCalledWith({ siteId: '19', launchId: binding.launchId }, expect.anything())
  expect(wrapper.find('[data-testid="actual-probe-chart"]').exists()).toBe(true)
  expect(wrapper.text()).toContain('Current Facts 未记录')
  expect(wrapper.text()).not.toContain('副本 Heartbeat 采样事实暂不可读')
  wrapper.unmount()
})
it('does not display a current Heartbeat fact when the selected History identity differs', async () => {
  const hbRow = { ...row, session_id: null, run_id: 9, sequence: 1, task_id: null, capture_launch_id: null }
  mocks.index.mockResolvedValue({ items: [hbRow], has_more: false, next_cursor: null })
  mocks.nativeHeartbeatFacts.mockResolvedValue({ ...wire, model: 'netconsole-v2-integer', schema_version: 1, run_id: 10, facts: [], count: 0 })
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[0]!.vm.$emit('update:modelValue', 'HEARTBEAT')
  wrapper.findAllComponents({ name: 'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
  wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查看采样')!.trigger('click'); await flushPromises()
  expect(wrapper.find('[data-testid="actual-probe-chart"]').exists()).toBe(false)
  expect(wrapper.text()).toContain('当前 Heartbeat 事实与所选历史记录不匹配')
  wrapper.unmount()
})

it('reviews selected native range from first cursor without pretending its pages form one snapshot', async () => {
  const approved = { ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  mocks.scope.mockResolvedValue(approved)
  const initial = { items: [row], has_more: false, next_cursor: null }
  const items = Array.from({length:100}, (_,i) => ({...row, session_id: i+10}))
  const cursor = {received_utc: row.received_utc, collection_id: 109, sequence: 0}
  const last = {...row, session_id: 110, received_at:'2026-12-21T08:00:01.123+08:00', received_utc:'2026-12-21T00:00:01.123Z'}
  mocks.index.mockResolvedValueOnce(initial).mockResolvedValueOnce({items,has_more:true,next_cursor:cursor}).mockResolvedValueOnce({items:[last],has_more:false,next_cursor:null})
  const wrapper = open(); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '核对所选范围')!.trigger('click'); await flushPromises()
  expect(mocks.index.mock.calls[1]).toEqual([approved, expect.objectContaining({after:undefined,limit:100})])
  expect(mocks.index.mock.calls[2]).toEqual([approved, expect.objectContaining({after:cursor,limit:100})])
  expect(wrapper.text()).toContain('已到达本次分页末尾')
  expect(wrapper.text()).toContain('已核对 2 页 / 101 条')
  expect(wrapper.text()).toContain('不是一个固定快照')
  expect(wrapper.text()).toContain('快速 Ping 暂不提供整段文件导出')
  siteContextState.value = 'switching'; await flushPromises()
  expect(wrapper.text()).not.toContain('101 条')
  wrapper.unmount()
})

it('retains completed-page evidence and displays interruption rather than completion after revoked permission', async () => {
  const approved = { ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  mocks.scope.mockResolvedValue(approved)
  const items = Array.from({length:100}, (_,i) => ({...row, session_id: i+10}))
  const cursor = {received_utc: row.received_utc, collection_id:109, sequence:0}
  mocks.index.mockResolvedValueOnce({items:[row],has_more:false,next_cursor:null}).mockResolvedValueOnce({items,has_more:true,next_cursor:cursor}).mockRejectedValueOnce(new Error('approval revoked'))
  const wrapper = open(); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '核对所选范围')!.trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('核对中断，结果不完整')
  expect(wrapper.text()).toContain('已核对 1 页 / 100 条')
  wrapper.unmount()
})

it('queries neighboring actual metadata within the approved same-target scope and clears it after switching', async () => {
  const approved = { ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  mocks.scope.mockResolvedValue(approved)
  const cursor = {received_utc:row.received_utc,collection_id:8,sequence:0}
  mocks.index.mockResolvedValueOnce({items:[row],has_more:false,next_cursor:null})
    .mockResolvedValueOnce({items:[row],has_more:true,next_cursor:cursor})
    .mockRejectedValueOnce(new Error('neighbor page temporarily unavailable'))
    .mockResolvedValueOnce({items:[],has_more:false,next_cursor:null})
  const wrapper = open(); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '前后采样')!.trigger('click'); await flushPromises()
  expect(mocks.index.mock.calls[1]?.[0]).toEqual({...approved,before:'2026-12-21T00:00:05.124Z'})
  expect(wrapper.text()).toContain('不代表因果关联或连续丢包')
  await wrapper.findAll('button').find(item => item.text() === '相邻下一页')!.trigger('click'); await flushPromises()
  const retry = '[data-testid="neighbor-samples-retry"]'
  expect(wrapper.text()).not.toContain('相邻第 1 页')
  await wrapper.get(retry).trigger('click'); await flushPromises()
  expect(mocks.index.mock.calls.slice(2).map(([scope, options]) => [scope, options.after, options.limit])).toEqual(
    Array(2).fill([{...approved,before:'2026-12-21T00:00:05.124Z'},cursor,32]),
  )
  expect(wrapper.text()).toContain('相邻第 2 页')
  expect(wrapper.find(retry).exists()).toBe(false)
  siteContextState.value = 'switching'; await flushPromises()
  expect(wrapper.text()).not.toContain('同地址相邻采样')
  wrapper.unmount()
})

it('never displays late neighboring records after selected site changes', async () => {
  const approved = { ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  mocks.scope.mockResolvedValue(approved)
  let resolve!: (result: unknown) => void
  mocks.index.mockResolvedValueOnce({items:[row],has_more:false,next_cursor:null})
    .mockImplementationOnce(() => new Promise(done => {resolve=done}))
  const wrapper = open(); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '前后采样')!.trigger('click'); await flushPromises()
  const signal = mocks.index.mock.calls[1]?.[1].signal as AbortSignal
  siteContextState.value = 'switching'; await flushPromises()
  expect(signal.aborted).toBe(true)
  resolve({items:[row],has_more:false,next_cursor:null}); await flushPromises()
  expect(wrapper.text()).not.toContain('同地址相邻采样')
  wrapper.unmount()
})

it('uses separately approved Syslog only for same saved address and bounded actual neighboring receive time', async () => {
  const approved = { ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  mocks.scope.mockResolvedValue(approved)
  mocks.liveSyslog.mockResolvedValueOnce({items:[],has_more:false,next_cursor:null,evidence:'INDEPENDENTLY_VERIFIED_CLOSED_SEGMENT'})
  const wrapper = open(); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '附近日志')!.trigger('click'); await flushPromises()
  expect(mocks.liveSyslog).toHaveBeenCalledWith({...binding,kind:'SYSLOG',deviceId:'17',addressId:'13',from:approved.from,before:'2026-12-21T00:00:05.123Z'}, expect.anything())
  expect(mocks.syslog).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('一个已关段')
  expect(wrapper.text()).toContain('不包含历史地址角色')
  expect(wrapper.text()).toContain('无匹配不代表其他时间或段没有事件')
  await wrapper.findAll('button').find(item => item.text() === '关闭附近日志')!.trigger('click'); await flushPromises()
  expect(wrapper.text()).not.toContain('同地址附近 Syslog')
  wrapper.unmount()
})

it('displays a missing independent Syslog approval as unavailable, then rejects late results after switch', async () => {
  const approved = { ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  mocks.scope.mockResolvedValue(approved)
  let resolve!: (result: unknown) => void
  mocks.liveSyslog.mockRejectedValueOnce(new Error('no independent approval')).mockImplementationOnce(() => new Promise(done => {resolve=done}))
  const wrapper = open(); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '附近日志')!.trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('不能据此判断有无日志')
  await wrapper.findAll('button').find(item => item.text() === '附近日志')!.trigger('click'); await flushPromises()
  const signal = mocks.liveSyslog.mock.calls[1]?.[1] as AbortSignal
  siteContextState.value = 'switching'; await flushPromises()
  expect(signal.aborted).toBe(true)
  resolve({items:[],has_more:false,next_cursor:null,evidence:'INDEPENDENTLY_VERIFIED_CLOSED_SEGMENT'}); await flushPromises()
  expect(wrapper.text()).not.toContain('同地址附近 Syslog')
  wrapper.unmount()
})

it('paginates nearby copied Syslog using the exact saved cursor without falling back to the live endpoint', async () => {
  mocks.ready.mockResolvedValue({ ...wire, status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,stopped_copy_readonly:true })
  const cursor = {received_ns:'1797811200123000000',session_id:8,raw_stream_id:1,sequence:2}
  mocks.syslog.mockResolvedValueOnce({items:[],has_more:true,next_cursor:cursor,evidence:'MANIFEST_BOUND_COMMITTED_FACTS'})
    .mockRejectedValueOnce(new Error('log page temporarily unavailable'))
    .mockResolvedValueOnce({items:[],has_more:false,next_cursor:null,evidence:'MANIFEST_BOUND_COMMITTED_FACTS'})
    .mockRejectedValueOnce(new Error('previous log page unavailable'))
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name:'ElSelect' })[1]!.vm.$emit('update:modelValue','17'); await flushPromises()
  wrapper.findAllComponents({ name:'ElSelect' })[2]!.vm.$emit('update:modelValue','13')
  wrapper.findComponent({ name:'ElDatePicker' }).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '附近日志')!.trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('整站副本已验证清单内已提交')
  await wrapper.findAll('button').find(item => item.text() === '附近日志下一页')!.trigger('click'); await flushPromises()
  const retry = '[data-testid="nearby-syslog-retry"]'
  expect(wrapper.text()).not.toContain('附近日志第 1 页')
  await wrapper.get(retry).trigger('click'); await flushPromises()
  expect(mocks.syslog.mock.calls.slice(1).map(([scope, options]) => [scope, options.after, options.limit])).toEqual(
    Array(2).fill([mocks.syslog.mock.calls[0]?.[0],cursor,32]),
  )
  expect(mocks.liveSyslog).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('附近日志第 2 页')
  expect(wrapper.find(retry).exists()).toBe(false)
  await wrapper.findAll('button').find(item => item.text() === '附近日志上一页')!.trigger('click'); await flushPromises()
  expect(wrapper.find(retry).exists()).toBe(true)
  await wrapper.findAll('button').find(item => item.text() === '关闭附近日志')!.trigger('click'); await flushPromises()
  expect(wrapper.find(retry).exists()).toBe(false)
  wrapper.unmount()
})

it.each(['QUICK_PING', 'HEARTBEAT'] as const)('retries the failed %s page with its original cursor and clears it on selection change', async kind => {
  const selected = { ...binding, kind, deviceId: '17', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  const sample = kind === "HEARTBEAT" ? { ...row, session_id: null, run_id: 8, sequence: 1, task_id: null, capture_launch_id: null } : row
  const cursor = { received_utc: sample.received_utc, collection_id: 8, sequence: sample.sequence }
  const first = { items: [sample], has_more: true, next_cursor: cursor }
  const second = { items: [{ ...sample, sequence: sample.sequence + 1 }], has_more: false, next_cursor: null }
  mocks.scope.mockResolvedValue(selected)
  let resolveFirst!: (result: typeof first) => void
  let rejectNext!: (error: Error) => void
  let resolveRetry!: (result: typeof second) => void
  mocks.index.mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
    .mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectNext = reject }))
    .mockImplementationOnce(() => new Promise(resolve => { resolveRetry = resolve }))
    .mockRejectedValueOnce(new Error('previous page unavailable'))
  const wrapper = open()
  try {
    await flushPromises()
    const click = async (label: string) => {
      await wrapper.findAll('button').find(item => item.text() === label)!.trigger('click')
      await flushPromises()
    }
    const retry = '[data-testid="native-history-page-retry"]'
    const loading = () => wrapper.get('[data-testid="native-history-page-loading"]').text()
    await click('查询回放')
    expect(loading()).toBe('正在读取第 1 页…')
    resolveFirst(first); await flushPromises()
    expect(loading()).toBe('')
    await click('下一页')
    expect(loading()).toBe('正在读取第 2 页…')
    expect(wrapper.find('[aria-label="定位第 1 条已提交记录"]').exists()).toBe(false)
    rejectNext(new Error('page unavailable')); await flushPromises()
    expect(wrapper.text()).toContain('仍显示本次查询已核证的第 1 页')
    expect(wrapper.find('[aria-label="定位第 1 条已提交记录"]').exists()).toBe(true)
    expect(loading()).toBe('')
    expect(mocks.index).toHaveBeenCalledTimes(2)
    await wrapper.get(retry).trigger('click'); await flushPromises()
    expect(loading()).toBe('正在读取第 2 页…')
    expect(wrapper.find(retry).exists()).toBe(false)
    resolveRetry(second); await flushPromises()
    expect(loading()).toBe('')
    expect(mocks.index).toHaveBeenCalledTimes(3)
    expect(mocks.index.mock.calls.slice(1).map(([scope, options]) => [scope, options.after])).toEqual([[selected, cursor], [selected, cursor]])
    expect(wrapper.text()).toContain('第 2 页')
    expect(wrapper.find(retry).exists()).toBe(false)

    await click('上一页')
    expect(wrapper.text()).toContain('仍显示本次查询已核证的第 2 页')
    expect(wrapper.find(retry).exists()).toBe(true)
    wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', null)
    await flushPromises()
    expect(wrapper.find(retry).exists()).toBe(false)
    expect(mocks.index).toHaveBeenCalledTimes(4)
  } finally { wrapper.unmount() }
})

it('shows clipboard failures only on the page that initiated the copy', async () => {
  mocks.scope.mockResolvedValue({ ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' })
  mocks.index.mockResolvedValueOnce({ items: [row], has_more: true, next_cursor: { received_utc: row.received_utc, collection_id: 8, sequence: 0 } })
    .mockResolvedValueOnce({ items: [{ ...row, sequence: 1 }], has_more: false, next_cursor: null })
  const wrapper = open()
  try {
    await flushPromises()
    const action = (label: string) => wrapper.findAll('button').find(item => item.text() === label)!
    const failure = '复制当前页失败。'
    await action('查询回放').trigger('click'); await flushPromises()
    let reject!: (reason: Error) => void
    mocks.clipboard.mockImplementationOnce(() => new Promise((_resolve, fail) => { reject = fail }))
    await action('复制当前页').trigger('click')
    await action('下一页').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('第 2 页')
    reject(new Error('old clipboard failure')); await flushPromises()
    expect(wrapper.text()).not.toContain(failure)
    expect(action('复制当前页').attributes('disabled')).toBeUndefined()

    mocks.clipboard.mockRejectedValueOnce(new Error('current clipboard failure'))
    await action('复制当前页').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain(failure)
  } finally { wrapper.unmount() }
})

it('links exact same-time page markers to the chosen list row without new queries or inferred observations', async () => {
  const second = {...row,session_id:9}
  const factResponse = await mocks.facts(); mocks.facts.mockClear(); mocks.facts.mockResolvedValue({...factResponse,session_id:9})
  mocks.index.mockResolvedValueOnce({items:[row,second],has_more:false,next_cursor:null})
  const approved = { ...binding, kind:'QUICK_PING',deviceId:'17',addressId:'13',role:'BACKUP',from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z' }
  mocks.scope.mockResolvedValue(approved)
  const wrapper=open(); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='查询回放')!.trigger('click'); await flushPromises()
  expect(wrapper.findAll('button.navigator-event')).toHaveLength(2)
  expect(wrapper.findAll('button').filter(item=>item.text()==='定位时间')).toHaveLength(2)
  await wrapper.get('[aria-label="定位第 2 条已提交记录"]').trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('已聚焦本页一条记录')
  expect(wrapper.findAll('button').filter(item=>item.text()==='定位时间')).toHaveLength(1)
  expect(mocks.index).toHaveBeenCalledTimes(1)
  expect(mocks.facts).not.toHaveBeenCalled()
  await wrapper.findAll('button').find(item=>item.text()==='复制当前可见记录')!.trigger('click'); await flushPromises()
  expect(mocks.clipboard.mock.calls[0]?.[0].split('\r\n')).toHaveLength(2)
  await wrapper.findAll('button').find(item=>item.text()==='查看采样')!.trigger('click'); await flushPromises()
  expect(mocks.facts).toHaveBeenCalledWith('19', binding.launchId,'6','9',expect.anything())
  expect(wrapper.text()).toContain('快速 Ping 采样明细')
  await wrapper.findAll('button').find(item=>item.text()==='显示本页全部')!.trigger('click'); await flushPromises()
  expect(wrapper.findAll('button').filter(item=>item.text()==='定位时间')).toHaveLength(2)
  expect(wrapper.text()).not.toContain('快速 Ping 采样明细')
  await wrapper.findAll('button').filter(item=>item.text()==='定位时间')[0]!.trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('已聚焦本页一条记录')
  expect(wrapper.findAll('button').filter(item=>item.text()==='定位时间')).toHaveLength(1)
  expect(mocks.index).toHaveBeenCalledTimes(1)
  siteContextState.value='switching'; await flushPromises()
  expect(wrapper.text()).not.toContain('已聚焦本页一条记录')
  expect(wrapper.findAll('button.navigator-event')).toHaveLength(0)
  wrapper.unmount()
})

it('requeries the actual visible page time interval and can restore the previously approved query in this launch', async () => {
  const approved={...binding,kind:'QUICK_PING',deviceId:'17',addressId:'13',role:'BACKUP',from:'2026-12-21T00:00:00.000Z',before:'2026-12-21T00:15:00.000Z'}
  const second={...row,session_id:9,received_at:'2026-12-21T08:00:10.123+08:00',received_utc:'2026-12-21T00:00:10.123Z'}
  mocks.scope.mockResolvedValue(approved)
  mocks.index.mockResolvedValue({items:[row,second],has_more:false,next_cursor:null})
  const wrapper=open(); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='查询本页起止时间')!.trigger('click'); await flushPromises()
  expect(mocks.index.mock.calls[1]?.[0]).toEqual({...approved,from:row.received_utc,before:'2026-12-21T00:00:10.124Z'})
  expect(mocks.index.mock.calls[1]?.[1]).toMatchObject({after:undefined})
  expect(wrapper.text()).toContain('时间钻取从第一页重新查询')
  await wrapper.findAll('button').find(item=>item.text()==='返回上次查询区间')!.trigger('click'); await flushPromises()
  expect(mocks.index.mock.calls[2]?.[0]).toEqual(approved)
  expect(wrapper.text()).not.toContain('返回上次查询区间')
  wrapper.unmount()
})

it('drills from a real selected receipt time, but never retains previous range after hand edit or site switch', async () => {
  const approved={...binding,kind:'QUICK_PING',deviceId:'17',addressId:'13',role:'BACKUP',from:'2026-12-21T00:00:00.000Z',before:'2026-12-21T00:15:00.000Z'}
  mocks.scope.mockResolvedValue(approved)
  mocks.index.mockResolvedValue({items:[row],has_more:false,next_cursor:null})
  const wrapper=open(); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='查询回放')!.trigger('click'); await flushPromises()
  await wrapper.get('[aria-label="定位第 1 条已提交记录"]').trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='查询记录前后30秒')!.trigger('click'); await flushPromises()
  expect(mocks.index.mock.calls[1]?.[0]).toEqual({...approved,before:'2026-12-21T00:00:30.123Z'})
  expect(wrapper.text()).toContain('返回上次查询区间')
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date(approved.from),new Date('2026-12-21T00:01:00.000Z')]); await flushPromises()
  expect(wrapper.text()).not.toContain('返回上次查询区间')
  await wrapper.findAll('button').find(item=>item.text()==='查询回放')!.trigger('click'); await flushPromises()
  await wrapper.get('[aria-label="定位第 1 条已提交记录"]').trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='查询记录前后30秒')!.trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('返回上次查询区间')
  siteContextState.value='switching'; await flushPromises()
  expect(wrapper.text()).not.toContain('返回上次查询区间')
  wrapper.unmount()
})

it('keeps an explicit return to the previous interval when the narrowed V2 query fails', async () => {
  const approved = { ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-21T00:15:00.000Z' }
  mocks.scope.mockResolvedValue(approved)
  mocks.index.mockResolvedValue({ items: [row], has_more: false, next_cursor: null })
  const wrapper = open()
  try {
    await flushPromises()
    const click = (label: string) => wrapper.findAll('button').find(item => item.text() === label)!.trigger('click')
    await click('查询回放'); await flushPromises()
    await wrapper.get('[aria-label="定位第 1 条已提交记录"]').trigger('click'); await flushPromises()
    mocks.index.mockRejectedValueOnce(new Error('range unavailable'))
    await click('查询记录前后30秒'); await flushPromises()
    expect(mocks.index).toHaveBeenCalledTimes(2)
    expect(mocks.index.mock.calls[1]?.[0]).toEqual({ ...approved, before: '2026-12-21T00:00:30.123Z' })
    expect(wrapper.text()).toContain('当前历史范围未获批准或暂不可读')
    expect(wrapper.find('[aria-label="定位第 1 条已提交记录"]').exists()).toBe(false)

    await click('返回上次查询区间'); await flushPromises()
    expect(mocks.index).toHaveBeenCalledTimes(3)
    expect(mocks.index.mock.calls[2]?.[0]).toEqual(approved)
    expect(wrapper.text()).not.toContain('当前历史范围未获批准或暂不可读')
    expect(wrapper.find('[aria-label="定位第 1 条已提交记录"]').exists()).toBe(true)
  } finally {
    wrapper.unmount()
  }
})

it('offers unassociated source only inside verified copy and clears pending results on site switch', async () => {
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,stopped_copy_readonly:true})
  const cursor = {received_ns:'1797811200000000001',session_id:1,raw_stream_id:2,sequence:3}
  mocks.unassociated.mockResolvedValue({items:[],has_more:true,next_cursor:cursor})
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[0]!.vm.$emit('update:modelValue','SYSLOG'); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='查询未关联来源')!.trigger('click'); await flushPromises()
  expect(wrapper.findAllComponents({name:'ElSelect'})).toHaveLength(2)
  expect(wrapper.find('[data-testid="export-unassociated-syslog-source"]').exists()).toBe(false)
  wrapper.findComponent({name:'ElInput'}).vm.$emit('update:modelValue','192.0.2.5')
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='查询未关联日志')!.trigger('click'); await flushPromises()
  expect(mocks.unassociated).toHaveBeenCalledWith({...binding,sourceIp:'192.0.2.5',mappingState:'UNMAPPED',from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'},expect.objectContaining({signal:expect.anything(),limit:32}))
  expect(mocks.syslog).not.toHaveBeenCalled(); expect(mocks.liveSyslog).not.toHaveBeenCalled()
  let resolveLate!: (value:unknown)=>void
  mocks.unassociated.mockReturnValueOnce(new Promise(resolve=>{resolveLate=resolve}))
  await wrapper.findAll('button').find(item=>item.text()==='未关联下一页')!.trigger('click'); await flushPromises()
  expect(mocks.unassociated.mock.calls[1]?.[1].after).toEqual(cursor)
  const signal = mocks.unassociated.mock.calls[1]?.[1].signal
  siteContextState.value='switching'; await flushPromises()
  expect(signal.aborted).toBe(true); resolveLate({items:[],has_more:false,next_cursor:null}); await flushPromises()
  expect(wrapper.find('[aria-label="整站副本未关联 Syslog"]').exists()).toBe(false)
  wrapper.unmount()
})

it('copies visible unassociated facts with original device time and escaped cells', async () => {
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,stopped_copy_readonly:true})
  const fact = {received_ns:'1797811200000000001', session_id:1,raw_stream_id:2,sequence:3,run_id:4,segment_id:5,
    device_id:null,address_id:null,source_ip:'192.0.2.5',source_port:514,transport:'TCP',mapping_state:'UNMAPPED',
    parse_state:'PARSED',format:'rfc3164',priority:null,reported_time_text:'Dec 22 12:00:00',device_time_with_offset:null,message:'=SUM(1,2)\tline\nnext'}
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[0]!.vm.$emit('update:modelValue','SYSLOG'); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='查询未关联来源')!.trigger('click'); await flushPromises()
  wrapper.findComponent({name:'ElInput'}).vm.$emit('update:modelValue','192.0.2.5')
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  mocks.unassociated.mockResolvedValue({items:[fact],has_more:false,next_cursor:null})
  await wrapper.findAll('button').find(item=>item.text()==='查询未关联日志')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='复制当前页')!.trigger('click'); await flushPromises()
  expect(mocks.clipboard).toHaveBeenCalledOnce()
  const text = mocks.clipboard.mock.calls[0]?.[0]
  expect(text.split('\r\n')).toHaveLength(2)
  expect(text).toContain('整站副本已提交未关联事实')
  expect(text).toContain('Dec 22 12:00:00（仅报文原文）')
  expect(text).toContain(" '=SUM".trim() + "(1,2)\\tline\\nnext")
  expect(text).toContain('192.0.2.5\t514\tTCP\t未关联')
  expect(text).not.toContain(binding.launchId)
  expect(mocks.unassociated).toHaveBeenCalledOnce()
  expect(wrapper.text()).toContain('已复制当前页')
  // A new range invalidates the existing page before another copy is available.
  wrapper.findComponent({name:'ElInput'}).vm.$emit('update:modelValue','192.0.2.6'); await flushPromises()
  expect(wrapper.findAll('button').some(item=>item.text()==='复制当前页')).toBe(false)
  expect(wrapper.text()).not.toContain('已复制当前页')
  wrapper.unmount()
})

it('refuses an oversized unassociated page and hides stale clipboard completion after scope loss', async () => {
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,stopped_copy_readonly:true})
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[0]!.vm.$emit('update:modelValue','SYSLOG'); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='查询未关联来源')!.trigger('click'); await flushPromises()
  wrapper.findComponent({name:'ElInput'}).vm.$emit('update:modelValue','192.0.2.5')
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  const fact = {received_ns:'1797811200000000001',session_id:1,raw_stream_id:2,sequence:3,source_ip:'192.0.2.5',source_port:514,
    transport:'UDP',mapping_state:'UNMAPPED',parse_state:'PARSED',device_time_with_offset:null,message:'x'.repeat(1_000_000)}
  mocks.unassociated.mockResolvedValue({items:[fact],has_more:false,next_cursor:null})
  await wrapper.findAll('button').find(item=>item.text()==='查询未关联日志')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='复制当前页')!.trigger('click'); await flushPromises()
  expect(mocks.clipboard).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('当前页无法完整复制')
  mocks.unassociated.mockResolvedValue({items:[{...fact,message:'small'}],has_more:false,next_cursor:null})
  await wrapper.findAll('button').find(item=>item.text()==='查询未关联日志')!.trigger('click'); await flushPromises()
  let resolveCopy!: (result: {success:boolean})=>void
  mocks.clipboard.mockReturnValueOnce(new Promise(resolve=>{resolveCopy=resolve}))
  await wrapper.findAll('button').find(item=>item.text()==='复制当前页')!.trigger('click'); await flushPromises()
  expect(mocks.clipboard).toHaveBeenCalledOnce()
  siteContextState.value='switching'; await flushPromises()
  resolveCopy({success:true}); await flushPromises()
  expect(wrapper.find('[aria-label="整站副本未关联 Syslog"]').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('已复制当前页')
  wrapper.unmount()
})

it('queries enrolled original unknown-source rows without stopped-copy or remapping', async () => {
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.enrolledUnassociated.mockResolvedValue({items:[],has_more:false,next_cursor:null,evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED'})
  const wrapper=open();await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[0]!.vm.$emit('update:modelValue','SYSLOG')
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]);await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='查询未关联来源')!.trigger('click');await flushPromises()
  wrapper.findAllComponents({name:'ElInput'}).at(-1)!.vm.$emit('update:modelValue','192.0.2.5');await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='查询未关联日志')!.trigger('click');await flushPromises()
  expect(mocks.enrolledUnassociated).toHaveBeenCalledWith({...binding,sourceIp:'192.0.2.5',mappingState:'UNMAPPED',from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'},expect.objectContaining({limit:32,signal:expect.anything()}))
  expect(mocks.unassociated).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('不补配设备或地址 ID')
  const exportButton=wrapper.get('[data-testid="export-unassociated-syslog-source"]')
  await exportButton.trigger('click');await flushPromises()
  expect(mocks.download).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    apiPath:'/api/v2/integer/history-index/syslog-unassociated-export',suggestedName:'netconsole-v2-syslog-unassociated.json',
    query:{site_id:'19',requested_launch_id:binding.launchId,source_ip:'192.0.2.5',mapping_state:'UNMAPPED',
      from_at:'2026-12-21T00:00:00.000Z',before_at:'2026-12-22T00:00:00.000Z',format:'json'}}))
  expect(wrapper.text()).toContain('所选来源原始日志及事实对账文件已保存')
  let finish!:(value:unknown)=>void
  mocks.download.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
  await exportButton.trigger('click');await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'}).find(w=>w.attributes('aria-label')==='保存关联状态')!.vm.$emit('update:modelValue','AMBIGUOUS')
  await flushPromises();finish({status:'saved'});await flushPromises()
  expect(wrapper.text()).not.toContain('所选来源原始日志及事实对账文件已保存')
  await wrapper.get('[data-testid="export-unassociated-syslog-source"]').trigger('click');await flushPromises()
  expect(mocks.download).toHaveBeenLastCalledWith(expect.objectContaining({query:expect.objectContaining({mapping_state:'AMBIGUOUS'})}))
  wrapper.unmount()
})

it('never offers unassociated copy action for ordinary source-side read scope', async () => {
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[0]!.vm.$emit('update:modelValue','SYSLOG'); await flushPromises()
  expect(wrapper.findAll('button').some(button=>button.text()==='查询未关联来源')).toBe(false)
  expect(mocks.unassociated).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('refuses selected Quick Ping facts whose original receipt text was changed or JavaScript would round away precision', async () => {
  const approved = { ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  mocks.scope.mockResolvedValue(approved)
  const response = await mocks.facts(); mocks.facts.mockClear()
  mocks.facts.mockResolvedValue({ ...response, facts: [
    { probe_sequence: 0, received_at: '2026-12-21T08:00:00.1234+08:00', outcome: 'REPLY', rtt_ms: 0 },
    { probe_sequence: 1, received_at: '2026-12-21T08:00:01.123+08:00', outcome: 'REPLY', rtt_ms: 1 },
    { probe_sequence: 2, received_at: '2026-12-21T08:00:02.123+08:00', outcome: 'REPLY', rtt_ms: 2 },
  ] })
  const wrapper = open(); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查看采样')!.trigger('click'); await flushPromises()
  expect(wrapper.find('[data-testid="actual-probe-chart"]').exists()).toBe(false)
  expect(wrapper.text()).toContain('历史采样事实需独立批准，当前不可读')
  wrapper.unmount()
})

it('never restores a late main History page after the selected range changes in the same launch', async () => {
  const approved = { ...binding, kind: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  mocks.scope.mockResolvedValue(approved)
  let resolve!: (value: unknown) => void
  mocks.index.mockReturnValueOnce(new Promise(done => { resolve = done }))
  const wrapper = open(); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  const request = mocks.index.mock.calls[0]![1]
  wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T01:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  expect(request.signal.aborted).toBe(true)
  resolve({ items: [row], has_more: false, next_cursor: null }); await flushPromises()
  expect(wrapper.findAll('button').some(item => item.text() === '查看采样')).toBe(false)
  expect(wrapper.findAll('button.navigator-event')).toHaveLength(0)
  wrapper.unmount()
})

it('uses enrolled native Heartbeat replay instead of current-run or copy-only data', async () => {
  mocks.ready.mockResolvedValue({ ...wire, status: 'ready', profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1, enrolled_history_read: true })
  const hbRow = { ...row, session_id: null, run_id: 9, sequence: 1, task_id: null, capture_launch_id: null }
  mocks.index.mockResolvedValue({ items: [hbRow], has_more: false, next_cursor: null })
  mocks.enrolledHeartbeat.mockResolvedValue({ received_at: hbRow.received_at, probe_sequence: 1, outcome: 'REPLY', rtt_ms: 3, timeout_ms: 120, observed_target: '10.0.0.4' })
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[0]!.vm.$emit('update:modelValue', 'HEARTBEAT')
  wrapper.findAllComponents({ name: 'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
  wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查看采样')!.trigger('click'); await flushPromises()
  expect(mocks.enrolledHeartbeat).toHaveBeenCalledWith(expect.objectContaining({ deviceId: '17', addressId: '13' }), hbRow, expect.anything())
  expect(mocks.nativeHeartbeatFacts).not.toHaveBeenCalled()
  expect(mocks.heartbeat).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('已核对原始日志、回执、任务及已提交事实')
  mocks.enrolledHeartbeat.mockResolvedValue({ received_at: hbRow.received_at, probe_sequence: 1, outcome: 'REPLY', rtt_ms: 3, timeout_ms: 120, observed_target: '10.0.0.4', machine_return: true })
  await wrapper.findAll('button').find(item => item.text() === '查看采样')!.trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('非本机原生采集')
  expect(wrapper.find('[data-testid="heartbeat-history-raw-read"]').exists()).toBe(false)
  wrapper.unmount()
})

it.each(['another row', 'next page', 'runtime stop'] as const)('shows exact Heartbeat Raw and discards a late preview after %s', async change => {
  const first = { ...row, session_id: null, run_id: 9, sequence: 1, task_id: null, capture_launch_id: null }
  const second = { ...first, sequence: 2, received_utc: '2026-12-21T00:00:01.123Z', received_at: '2026-12-21T08:00:01.123+08:00' }
  const receipt = 'c'.repeat(64)
  mocks.ready.mockResolvedValue({ ...wire, status: 'ready', profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1, enrolled_history_read: true })
  mocks.index.mockResolvedValueOnce({ items: [first, second], has_more: true, next_cursor: { received_utc: second.received_utc, collection_id: 9, sequence: 2 } })
    .mockResolvedValueOnce({ items: [], has_more: false, next_cursor: null })
  mocks.enrolledHeartbeat.mockImplementation(async (_selection, item) => ({
    received_at: item.received_at, probe_sequence: item.sequence, outcome: 'REPLY', rtt_ms: 3,
    timeout_ms: 120, observed_target: '10.0.0.4', raw_receipt_sha256: receipt,
  }))
  const wrapper = open()
  try {
    await flushPromises()
    const button = (label: string, index = 0) => wrapper.findAll('button').filter(item => item.text() === label)[index]!
    wrapper.findAllComponents({ name: 'ElSelect' })[0]!.vm.$emit('update:modelValue', 'HEARTBEAT')
    wrapper.findAllComponents({ name: 'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
    wrapper.findAllComponents({ name: 'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
    wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
    await button('查询回放').trigger('click'); await flushPromises()
    await button('查看采样').trigger('click'); await flushPromises()
    const rawButton = '[data-testid="heartbeat-history-raw-read"]'
    const preview = '[data-testid="heartbeat-history-raw-preview"]'
    expect(wrapper.get(rawButton).text()).toBe('读取原始报文')
    expect(mocks.heartbeatRaw).not.toHaveBeenCalled()

    const payload = '{"resp":{"host":"10.0.0.4","seq":1,"rtt":3}}'
    mocks.heartbeatRaw.mockResolvedValueOnce(new TextEncoder().encode(payload))
    await wrapper.get(rawButton).trigger('click'); await flushPromises()
    expect(mocks.heartbeatRaw).toHaveBeenCalledWith(expect.objectContaining({ deviceId: '17', addressId: '13', kind: 'HEARTBEAT' }), first, receipt, expect.any(AbortSignal))
    expect(wrapper.get(preview).text()).toBe(payload)

    mocks.heartbeatRaw.mockRejectedValueOnce(new Error('SHA-256 differs'))
    await wrapper.get(rawButton).trigger('click'); await flushPromises()
    expect(wrapper.find(preview).exists()).toBe(false)
    expect(wrapper.text()).toContain('所选 Heartbeat 原始报文核验失败。')

    let complete!: (bytes: Uint8Array) => void
    mocks.heartbeatRaw.mockReturnValueOnce(new Promise<Uint8Array>(resolve => { complete = resolve }))
    await wrapper.get(rawButton).trigger('click'); await flushPromises()
    const signal = mocks.heartbeatRaw.mock.lastCall![3]
    if (change === 'another row') await button('查看采样', 1).trigger('click')
    else if (change === 'next page') await button('下一页').trigger('click')
    else mocks.status.mock.calls[0]![0]({ state: 'stopped' })
    await flushPromises()
    expect(signal.aborted).toBe(true)
    complete(new TextEncoder().encode('stale heartbeat')); await flushPromises()
    expect(wrapper.find(preview).exists()).toBe(false)
    expect(wrapper.find(rawButton).exists()).toBe(change === 'another row')
    if (change === 'another row') expect(mocks.enrolledHeartbeat.mock.lastCall?.[1]).toEqual(second)
  } finally { wrapper.unmount() }
})

it('displays verified enrolled Quick Ping historical facts with original probe address', async () => {
  mocks.ready.mockResolvedValue({ ...wire, status: 'ready', profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1, enrolled_history_read: true })
  mocks.facts.mockResolvedValue({ ...wire, model:'netconsole-v2-integer', schema_version:1, task_id:6, session_id:8,
    prior_launch_id:row.capture_launch_id, has_more:false, next_cursor:null, evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED',
    target: { device_id:17, address_id:13, role:'BACKUP', approved_address:'10.0.0.4' },
    facts:[{ probe_sequence:0, received_at:row.received_at, outcome:'REPLY', rtt_ms:3 }] })
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
  wrapper.findAllComponents({ name: 'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
  wrapper.findComponent({ name:'ElDatePicker' }).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查看采样')!.trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('历史地址：10.0.0.4')
  expect(wrapper.text()).toContain('已核对原始日志、回执、任务及已提交事实')
  expect(wrapper.text()).not.toContain('未重新验证源站 Raw')
  mocks.facts.mockResolvedValue({ ...wire, model:'netconsole-v2-integer', schema_version:1, task_id:6, session_id:8,
    prior_launch_id:row.capture_launch_id, has_more:false, next_cursor:null, evidence:'ENROLLED_MACHINE_RETURN_RAW_FACTS_RECONCILED',
    target:{device_id:17,address_id:13,role:'BACKUP',approved_address:'10.0.0.4'},
    facts:[{probe_sequence:0,received_at:row.received_at,outcome:'REPLY',rtt_ms:3}] })
  await wrapper.findAll('button').find(item => item.text() === '查看采样')!.trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('非本机原生采集')
  wrapper.unmount()
})

it('fixed Syslog workspace uses actual registered address and cross-run cursor, never prefilled developer scope or live fallback', async () => {
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.detail.mockResolvedValue({...wire,device,addresses:{items:[{address_id:13,address:'10.0.0.3',role:'BACKUP'},{address_id:14,address:'10.0.0.4',role:'PRIMARY'}],has_more:false,next_cursor:null}})
  const cursor={received_ns:'1797811200000000000',session_id:1,raw_stream_id:1,sequence:1}
  mocks.enrolledSyslog.mockResolvedValueOnce({items:[],has_more:true,next_cursor:cursor,evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED'})
    .mockResolvedValue({items:[],has_more:false,next_cursor:null,evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED'})
  const wrapper=open(true); await flushPromises()
  expect(wrapper.find('[aria-label="完整 Syslog 历史查询"]').exists()).toBe(true)
  expect(wrapper.find('[aria-label="采集来源"]').exists()).toBe(false)
  expect(mocks.scope).not.toHaveBeenCalled()
  const select=(label:string)=>wrapper.findAllComponents({name:'ElSelect'}).find(w=>w.attributes('aria-label')===label)!
  select('设备').vm.$emit('update:modelValue','17');await flushPromises()
  select('管理地址').vm.$emit('update:modelValue','13')
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]);await flushPromises()
  const button=(label:string)=>wrapper.findAll('button').find(item=>item.text()===label)!
  await button('查询回放').trigger('click');await flushPromises()
  const wanted={...binding,deviceId:'17',addressId:'13',kind:'SYSLOG',from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'}
  expect(mocks.enrolledSyslog).toHaveBeenLastCalledWith(wanted,expect.objectContaining({signal:expect.anything()}))
  await button('下一页').trigger('click');await flushPromises()
  expect(mocks.enrolledSyslog).toHaveBeenLastCalledWith(wanted,expect.objectContaining({after:cursor}))
  select('管理地址').vm.$emit('update:modelValue','14');await flushPromises()
  await button('查询回放').trigger('click');await flushPromises()
  expect(mocks.enrolledSyslog).toHaveBeenLastCalledWith({...wanted,addressId:'14'},expect.objectContaining({after:undefined}))
  expect(mocks.syslog).not.toHaveBeenCalled();expect(mocks.liveSyslog).not.toHaveBeenCalled()
  siteContextState.value='switching';await flushPromises()
  expect(wrapper.text()).not.toContain('第 2 页')
  expect(mocks.scope).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('fixed Syslog workspace rejects non-enrolled History rather than showing a single development segment',async()=>{
  const wrapper=open(true);await flushPromises()
  expect(wrapper.text()).toContain('当前未确认正式 Syslog 历史读取')
  expect(mocks.devices).not.toHaveBeenCalled()
  expect(mocks.scope).not.toHaveBeenCalled()
  expect(mocks.liveSyslog).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('uses enrolled Syslog History across pages without copy or per-segment approval', async () => {
  mocks.ready.mockResolvedValue({ ...wire, status:'ready', profile:'persistent-readonly', model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true })
  const cursor = {received_ns:'1797811200000000000',session_id:1,raw_stream_id:1,sequence:1}
  mocks.enrolledSyslog.mockResolvedValueOnce({items:[],has_more:true,next_cursor:cursor,evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED'})
    .mockResolvedValueOnce({items:[],has_more:false,next_cursor:null,evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED'})
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[0]!.vm.$emit('update:modelValue','SYSLOG')
  wrapper.findAllComponents({name:'ElSelect'})[1]!.vm.$emit('update:modelValue','17'); await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','13')
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='查询回放')!.trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('已核对原始日志、回执、停止证明、任务及已提交映射事实')
  await wrapper.findAll('button').find(item=>item.text()==='下一页')!.trigger('click'); await flushPromises()
  expect(mocks.enrolledSyslog.mock.calls[1]?.[1]).toMatchObject({after:cursor})
  expect(mocks.syslog).not.toHaveBeenCalled(); expect(mocks.liveSyslog).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('applies enrolled Syslog run and raw-session filters to every page and disables site-wide export', async () => {
  mocks.ready.mockResolvedValue({ ...wire, status:'ready', profile:'persistent-readonly', model:'netconsole-v2-integer', schema_version:1, enrolled_history_read:true })
  const cursor = { received_ns:'1797811200000000000', session_id:8, raw_stream_id:1, sequence:1 }
  mocks.enrolledSyslog.mockResolvedValueOnce({ items:[], has_more:true, next_cursor:cursor, evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED' })
    .mockResolvedValueOnce({ items:[], has_more:false, next_cursor:null, evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED' })
  const wrapper = open(); await flushPromises()
  wrapper.findAllComponents({ name:'ElSelect' })[0]!.vm.$emit('update:modelValue','SYSLOG')
  wrapper.findAllComponents({ name:'ElSelect' })[1]!.vm.$emit('update:modelValue','17'); await flushPromises()
  wrapper.findAllComponents({ name:'ElSelect' })[2]!.vm.$emit('update:modelValue','13')
  const runInput = wrapper.findAllComponents({ name:'ElInput' }).find(item => item.attributes('aria-label') === 'Syslog 运行 ID')!
  const sessionInput = wrapper.findAllComponents({ name:'ElInput' }).find(item => item.attributes('aria-label') === 'Syslog 原始会话 ID')!
  runInput.vm.$emit('update:modelValue','41')
  sessionInput.vm.$emit('update:modelValue','9007199254740993')
  wrapper.findComponent({ name:'ElDatePicker' }).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item => item.text() === '查询回放')!.trigger('click'); await flushPromises()
  const expected = { ...binding, kind:'SYSLOG', deviceId:'17', addressId:'13', from:'2026-12-21T00:00:00.000Z', before:'2026-12-22T00:00:00.000Z', runId:'41', sessionId:'9007199254740993' }
  expect(mocks.enrolledSyslog).toHaveBeenCalledWith(expected, expect.objectContaining({ signal:expect.anything() }))
  expect(wrapper.findAll('button').some(item => item.text() === '导出整站 Syslog Raw/Facts')).toBe(false)
  await wrapper.findAll('button').find(item => item.text() === '下一页')!.trigger('click'); await flushPromises()
  expect(mocks.enrolledSyslog).toHaveBeenLastCalledWith(expected, expect.objectContaining({ after:cursor, signal:expect.anything() }))
  wrapper.unmount()
})

const syslogRawCursor = { received_ns: '1797811200000000000', session_id: '9007199254740993', raw_stream_id: 9, sequence: 1 }
const syslogRawRow = {
  ...syslogRawCursor, received_ns: '1797811200123456789', sequence: 2, run_id: 41, segment_id: 21,
  device_id: 17, address_id: 13, mapping_state: 'MAPPED', source_ip: '10.0.0.3', source_port: 45142,
  transport: 'TCP', parse_state: 'PARSED', format: 'rfc5424', priority: 13, message: '链路变化',
  reported_time_text: null, device_time_with_offset: null, origin: 'MACHINE_RETURN',
  raw_evidence: { size: 12, sha256: 'a'.repeat(64), segment_receipt_sha256: 'b'.repeat(64) },
} satisfies MappedSyslogFact
const syslogRawAction = '[data-testid="syslog-history-raw-read"]'
const syslogRawPreview = '[data-testid="syslog-history-raw-preview"]'
const syslogRawSaveAction = '[data-testid="syslog-history-raw-save"]'
const syslogRawSaveStatus = '[data-testid="syslog-history-raw-save-status"]'

async function selectSyslogHistory(wrapper: ReturnType<typeof open>, syslogOnly: boolean) {
  await flushPromises()
  const choose = (label: string, value: string) => wrapper.findAllComponents({ name: 'ElSelect' })
    .find(item => item.attributes('aria-label') === label)!.vm.$emit('update:modelValue', value)
  if (!syslogOnly) choose('采集来源', 'SYSLOG')
  choose('设备', '17'); await flushPromises()
  choose('管理地址', '13')
  wrapper.findComponent({ name: 'ElDatePicker' }).vm.$emit('update:modelValue',
    [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')])
  await flushPromises()
  return {
    choose,
    enter: (label: string, value: string) => wrapper.findAllComponents({ name: 'ElInput' })
      .find(item => item.attributes('aria-label') === label)!.vm.$emit('update:modelValue', value),
    click: async (label: string) => {
      await wrapper.findAll('button').find(item => item.text() === label)!.trigger('click')
      await flushPromises()
    },
  }
}

it.each([
  { syslogOnly: false, change: 'page' },
  { syslogOnly: true, change: 'filter' },
])('reads exact Syslog Raw from page two and discards a late preview after a $change change', async ({ syslogOnly, change }) => {
  mocks.ready.mockResolvedValue({ ...wire, status: 'ready', profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1, enrolled_history_read: true })
  const first = { evidence: 'ENROLLED_TASKS_RAW_FACTS_RECONCILED', items: [], has_more: true, next_cursor: syslogRawCursor }
  const fact = syslogOnly ? syslogRawRow : { ...syslogRawRow, origin: 'NATIVE_CAPTURE' }
  const second = { ...first, items: [fact], has_more: false, next_cursor: null }
  mocks.enrolledSyslog.mockResolvedValueOnce(first).mockResolvedValueOnce(second).mockResolvedValue(first)
  const wrapper = open(syslogOnly)
  try {
    const { choose, enter, click } = await selectSyslogHistory(wrapper, syslogOnly)
    enter('Syslog 运行 ID', '41')
    enter('Syslog 原始会话 ID', syslogRawRow.session_id)
    const filters = syslogOnly ? { transport: 'TCP', keyword: '链路' } : {}
    if (syslogOnly) {
      choose('Syslog 接收协议', 'TCP')
      enter('Syslog 日志关键词', '链路')
    }
    await flushPromises()
    await click('查询回放')
    await click('下一页')
    expect(wrapper.find(syslogRawSaveAction).exists()).toBe(false)
    const read = async () => { await wrapper.get(syslogRawAction).trigger('click'); await flushPromises() }
    readSyslogRaw.mockRejectedValueOnce(new Error('receipt mismatch'))
    await read()
    const expected = { ...binding, kind: 'SYSLOG', deviceId: '17', addressId: '13', from: '2026-12-21T00:00:00.000Z',
      before: '2026-12-22T00:00:00.000Z', runId: '41', sessionId: syslogRawRow.session_id, ...filters }
    expect(readSyslogRaw).toHaveBeenLastCalledWith(expected, fact, { after: syslogRawCursor, limit: 32, signal: expect.any(AbortSignal) })
    expect(wrapper.get('[role="alert"]').text()).toContain('所选 Syslog 原始报文核验失败，可重试。')
    expect(wrapper.find(syslogRawPreview).exists()).toBe(false)
    expect(wrapper.find(syslogRawSaveAction).exists()).toBe(false)

    readSyslogRaw.mockResolvedValueOnce(new TextEncoder().encode(syslogRawRow.message))
    await read()
    expect(wrapper.get(syslogRawPreview).text()).toBe(syslogRawRow.message)
    expect(wrapper.text()).toContain('已核证 12 字节')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(mocks.download).not.toHaveBeenCalled()

    mocks.download.mockResolvedValueOnce({ status: 'cancelled' }).mockRejectedValueOnce(new Error('save failed'))
    const save = async () => { await wrapper.get(syslogRawSaveAction).trigger('click'); await flushPromises() }
    await save()
    expect(mocks.download).toHaveBeenCalledExactlyOnceWith({
      apiPath: '/api/v2/integer/history-index/syslog-facts',
      query: expect.objectContaining({
        site_id: '19', requested_launch_id: binding.launchId, device_id: '17', address_id: '13',
        received_from_ns: '1797811200000000000', received_before_ns: '1797897600000000000', limit: '32',
        run_id: '41', session_id: fact.session_id,
        after_received_ns: syslogRawCursor.received_ns, after_session_id: syslogRawCursor.session_id,
        after_raw_stream_id: String(syslogRawCursor.raw_stream_id), after_sequence: String(syslogRawCursor.sequence),
        raw_run_id: '41', raw_segment_id: '21', raw_session_id: fact.session_id, raw_stream_id: '9', raw_sequence: '2',
        raw_received_ns: fact.received_ns, raw_origin: fact.origin, raw_sha256: fact.raw_evidence.sha256,
        segment_receipt_sha256: fact.raw_evidence.segment_receipt_sha256, ...(syslogOnly ? { transport: 'TCP', keyword: '链路' } : {}),
      }),
      suggestedName: 'NetConsole-V2-Syslog-41-9007199254740993-9-2.raw',
      expectedSizeBytes: fact.raw_evidence.size, expectedSha256: fact.raw_evidence.sha256,
    })
    expect(wrapper.get(syslogRawSaveStatus).text()).toBe('已取消保存 Syslog 原始报文。')
    await save()
    expect(wrapper.get(syslogRawSaveStatus).text()).toBe('Syslog 原始报文保存失败，可重试。')
    await save()
    expect(wrapper.get(syslogRawSaveStatus).text()).toBe('已核验并保存所选 Syslog 原始报文。')

    let finish!: (bytes: Uint8Array) => void
    readSyslogRaw.mockReturnValueOnce(new Promise<Uint8Array>(resolve => { finish = resolve }))
    await read()
    const signal = readSyslogRaw.mock.lastCall![2].signal as AbortSignal
    if (change === 'page') await click('上一页')
    else { enter('Syslog 日志关键词', 'new'); await flushPromises() }
    expect(signal.aborted).toBe(true)
    finish(new TextEncoder().encode('stale Syslog'))
    await flushPromises()
    expect(wrapper.find(syslogRawPreview).exists()).toBe(false)
    expect(wrapper.find(syslogRawSaveStatus).exists()).toBe(false)
    expect(wrapper.text()).not.toContain('stale Syslog')
  } finally { wrapper.unmount() }
})

it.each(['filter', 'site'] as const)('discards a late Syslog Raw save response after switching $0', async change => {
  mocks.ready.mockResolvedValue({ ...wire, status: 'ready', profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1, enrolled_history_read: true })
  mocks.enrolledSyslog.mockResolvedValue({ evidence: 'ENROLLED_TASKS_RAW_FACTS_RECONCILED', items: [syslogRawRow], has_more: false })
  readSyslogRaw.mockResolvedValueOnce(new TextEncoder().encode(syslogRawRow.message))
  let finish!: (value: { status: 'saved' }) => void
  mocks.download.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  const wrapper = open(true)
  try {
    const { enter, click } = await selectSyslogHistory(wrapper, true)
    await click('查询回放')
    await wrapper.get(syslogRawAction).trigger('click'); await flushPromises()
    await wrapper.get(syslogRawSaveAction).trigger('click'); await flushPromises()
    expect(mocks.download).toHaveBeenCalledOnce()
    expect(wrapper.get(syslogRawSaveAction).attributes('disabled')).toBeDefined()

    if (change === 'filter') {
      enter('Syslog 日志关键词', '链路')
      await flushPromises()
      await click('查询回放')
      readSyslogRaw.mockResolvedValueOnce(new TextEncoder().encode(syslogRawRow.message))
      await wrapper.get(syslogRawAction).trigger('click'); await flushPromises()
      expect(wrapper.get(syslogRawPreview).text()).toBe(syslogRawRow.message)
    } else siteContextState.value = 'switching'
    await flushPromises()
    finish({ status: 'saved' })
    await flushPromises()
    if (change === 'filter') expect(wrapper.get(syslogRawSaveAction).attributes('disabled')).toBeUndefined()
    else expect(wrapper.find(syslogRawSaveAction).exists()).toBe(false)
    expect(wrapper.find(syslogRawSaveStatus).exists()).toBe(false)
    expect(wrapper.text()).not.toContain('已核验并保存所选 Syslog 原始报文。')
  } finally { wrapper.unmount() }
})

it.each(['ENROLLED_TASKS_RAW_FACTS_RECONCILED', 'MANIFEST_BOUND_COMMITTED_FACTS', 'INDEPENDENTLY_VERIFIED_CLOSED_SEGMENT'])('only offers Syslog Raw for proved source rows in %s', async evidence => {
  const enrolled = evidence === 'ENROLLED_TASKS_RAW_FACTS_RECONCILED'
  const stopped = evidence === 'MANIFEST_BOUND_COMMITTED_FACTS'
  mocks.ready.mockResolvedValue({ ...wire, status: 'ready', profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1,
    enrolled_history_read: enrolled, stopped_copy_readonly: stopped })
  const items = enrolled ? [{ ...syslogRawRow, raw_evidence: undefined }, { ...syslogRawRow, sequence: 3, origin: undefined }] : [syslogRawRow]
  const reader = enrolled ? mocks.enrolledSyslog : stopped ? mocks.syslog : mocks.liveSyslog
  reader.mockResolvedValue({ items, has_more: false, next_cursor: null, evidence })
  const wrapper = open()
  try {
    const { click } = await selectSyslogHistory(wrapper, false)
    await click('查询回放')
    expect(reader).toHaveBeenCalledOnce()
    expect(wrapper.findAll('button').filter(button => button.text() === '定位时间')).toHaveLength(items.length)
    expect(wrapper.find(syslogRawAction).exists()).toBe(false)
    expect(wrapper.find(syslogRawSaveAction).exists()).toBe(false)
    expect(readSyslogRaw).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it.each(['QUICK_PING', 'HEARTBEAT'] as const)('does not reuse a %s collection ID across the combined history sources', async (kind) => {
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.index.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  mocks.enrolledSyslog.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  const wrapper = open()
  try {
    await flushPromises()
    const selectors = wrapper.findAllComponents({name:'ElSelect'})
    selectors[0]!.vm.$emit('update:modelValue',kind)
    selectors[1]!.vm.$emit('update:modelValue','17');await flushPromises()
    selectors[2]!.vm.$emit('update:modelValue','13')
    const from='2026-12-21T00:00:00.000Z', before='2026-12-22T00:00:00.000Z'
    wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date(from),new Date(before)])
    const input = wrapper.findAllComponents({name:'ElInput'}).find(item=>item.attributes('aria-label')===(kind==='HEARTBEAT'?'运行 ID':'会话 ID'))!
    const collectionId = '9007199254740993'
    input.vm.$emit('update:modelValue',collectionId);await flushPromises()
    const button = (label:string) => wrapper.findAll('button').find(item=>item.text()===label)!
    await button('多来源时间轴').trigger('click');await flushPromises()
    expect(mocks.index).not.toHaveBeenCalled()
    expect(mocks.enrolledSyslog).not.toHaveBeenCalled()
    expect(button('多来源时间轴').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('清空 ID 后可打开多来源时间轴')
    await button('查询回放').trigger('click');await flushPromises()
    expect(mocks.index).toHaveBeenCalledExactlyOnceWith({...binding,kind,deviceId:'17',addressId:'13',role:'BACKUP',from,before,collectionId},expect.anything())
    mocks.index.mockClear()
    input.vm.$emit('update:modelValue','');await flushPromises()
    await button('多来源时间轴').trigger('click');await flushPromises()
    expect(mocks.index.mock.calls.map(([selection])=>selection)).toEqual(['QUICK_PING','HEARTBEAT'].map(probe=>({...binding,kind:probe,deviceId:'17',addressId:'13',role:'BACKUP',from,before})))
    expect(mocks.enrolledSyslog).toHaveBeenCalledExactlyOnceWith({...binding,kind:'SYSLOG',deviceId:'17',addressId:'13',from,before},expect.anything())
  } finally { wrapper.unmount() }
})

it('queries three independent native history sources over the same selected address and exact interval, with separate page and detail evidence', async () => {
  mocks.ready.mockResolvedValue({ ...wire, status:'ready', profile:'persistent-readonly', model:'netconsole-v2-integer', schema_version:1, enrolled_history_read:true })
  const hb = {...row, session_id:null, run_id:10, task_id:null, capture_launch_id:null, sequence:1}
  mocks.index.mockImplementation(async (selection) => selection.kind==='HEARTBEAT' ? {items:[hb],has_more:false,next_cursor:null} :
    {items:[row],has_more:true,next_cursor:{received_utc:row.received_utc,collection_id:8,sequence:0}})
  mocks.enrolledSyslog.mockResolvedValue({items:[{received_ns:'1797811200123456789',session_id:1,raw_stream_id:2,sequence:1,source_ip:'10.0.0.3',transport:'TCP',origin:'MACHINE_RETURN',message:'现场日志',radio_event:{state:'PARSED',family:'WMESH',event_type:'MESH_LINKUP',peer_mac:'0200-0000-0001',reported_rssi:25}}],has_more:false,next_cursor:null})
  const wrapper=open(); await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[1]!.vm.$emit('update:modelValue','17'); await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','13')
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='多来源时间轴')!.trigger('click'); await flushPromises()
  expect(mocks.index.mock.calls.map(call=>call[0])).toEqual(['QUICK_PING','HEARTBEAT'].map(kind=>({...binding,deviceId:'17',addressId:'13',role:'BACKUP',kind,from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'})))
  expect(mocks.enrolledSyslog).toHaveBeenCalledWith({...binding,deviceId:'17',addressId:'13',kind:'SYSLOG',from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'},expect.objectContaining({limit:32}))
  expect(wrapper.text()).toContain('其他电脑回传')
  expect(wrapper.text()).toContain('Mesh 链路建立')
  expect(wrapper.text()).toContain('0200-0000-0001')
  expect(wrapper.text()).toContain('MR/MESH 独立结构化事件历史暂未接入')
  await wrapper.findAll('button').find(item=>item.text()==='查看采样证据')!.trigger('click'); await flushPromises()
  expect(mocks.facts).toHaveBeenCalledWith('19',binding.launchId,'6','8',expect.objectContaining({priorLaunchId:row.capture_launch_id}))
  try {
    const lane = wrapper.findAll('.lane')[0]!
    const laneButton = (label: string) => lane.findAll('button').find(item=>item.text()===label)!
    const markerIds = () => (wrapper.getComponent(HistoryV2TimeNavigator).props('events') ?? []).map(event=>event.event_id)
    const nextRow = {...row,task_id:16,session_id:18,sequence:1}
    let releaseNext!: (value:unknown)=>void
    mocks.index.mockImplementationOnce(()=>new Promise(resolve=>{releaseNext=resolve}))
    mocks.facts.mockClear()
    const firstMarkers = markerIds()
    await laneButton('下一页').trigger('click'); await flushPromises()
    expect(mocks.index.mock.calls.at(-1)?.[1].after).toEqual({received_utc:row.received_utc,collection_id:8,sequence:0})
    await laneButton('查看采样证据').trigger('click'); await flushPromises()
    expect(mocks.facts).not.toHaveBeenCalled()
    expect(laneButton('查看采样证据').attributes('disabled')).toBeDefined()
    expect(wrapper.findAll('.lane')[1]!.findAll('button').find(item=>item.text()==='查看采样证据')!.attributes('disabled')).toBeUndefined()
    expect(markerIds()).toEqual(firstMarkers.filter(key=>!key.startsWith('QUICK_PING:')))
    releaseNext({items:[nextRow],has_more:false,next_cursor:null}); await flushPromises()
    expect(lane.text()).toContain('第 2 页')
    await laneButton('查看采样证据').trigger('click'); await flushPromises()
    expect(mocks.facts).toHaveBeenLastCalledWith('19',binding.launchId,'16','18',expect.objectContaining({priorLaunchId:row.capture_launch_id}))
    mocks.index.mockRejectedValueOnce(new Error('unavailable'))
    await laneButton('上一页').trigger('click'); await flushPromises()
    expect(lane.text()).toContain('第 2 页')
    expect(laneButton('查看采样证据').attributes('disabled')).toBeUndefined()
    await laneButton('上一页').trigger('click'); await flushPromises()
    expect(mocks.index.mock.calls.at(-1)?.[1].after).toBeUndefined()
    expect(lane.text()).toContain('第 1 页')
    expect(markerIds()).toEqual(firstMarkers)
    expect(mocks.enrolledSyslog).toHaveBeenCalledOnce()
    siteContextState.value='switching'; await flushPromises()
    expect(wrapper.find('[aria-label="多来源历史回放"]').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it.each(['page', 'time range'] as const)('reads Quick Ping Raw from ordinary history and invalidates it on %s changes', async change => {
  const captureLaunchId = change === 'page' ? row.capture_launch_id : binding.launchId
  const receipt = 'd'.repeat(64)
  const selected = { ...row, sequence: 1, capture_launch_id: captureLaunchId }
  const probe = { probe_sequence: 1, received_at: selected.received_at, outcome: 'REPLY', rtt_ms: 3, raw_receipt_sha256: receipt }
  mocks.ready.mockResolvedValue({ ...wire, status: 'ready', profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1, enrolled_history_read: true })
  mocks.index.mockResolvedValueOnce({ items: [selected], has_more: true, next_cursor: { received_utc: selected.received_utc, collection_id: 8, sequence: 1 } })
    .mockResolvedValueOnce({ items: [], has_more: false, next_cursor: null })
  mocks.facts.mockResolvedValue({ ...wire, model: 'netconsole-v2-integer', schema_version: 1, task_id: 6, session_id: 8,
    source_id: 4, generation_id: 5, has_more: false, next_cursor: null,
    ...(captureLaunchId !== binding.launchId ? { prior_launch_id: captureLaunchId } : {}),
    evidence: 'ENROLLED_TASKS_RAW_FACTS_RECONCILED', target: { device_id: 17, address_id: 13, role: 'BACKUP', approved_address: '10.0.0.3' },
    facts: [probe],
  })
  const wrapper = open()
  try {
    await flushPromises()
    const button = (label: string) => wrapper.findAll('button').find(item => item.text() === label)!
    wrapper.findAllComponents({ name: 'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
    wrapper.findAllComponents({ name: 'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
    const picker = wrapper.findComponent({ name: 'ElDatePicker' })
    picker.vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
    await button('查询回放').trigger('click'); await flushPromises()
    await button('查看采样').trigger('click'); await flushPromises()

    const rawButton = '[data-testid="combined-quick-ping-raw-read"]'
    const preview = '[data-testid="combined-quick-ping-raw-preview"]'
    expect(wrapper.get(rawButton).text()).toBe('读取探测 2 原文')
    expect(readQuickPingRaw).not.toHaveBeenCalled()
    readQuickPingRaw.mockResolvedValueOnce(new TextEncoder().encode('verified probe'))
    await wrapper.get(rawButton).trigger('click'); await flushPromises()
    expect(readQuickPingRaw).toHaveBeenCalledExactlyOnceWith(binding, {
      task_id: '6', collection_id: '8', sequence: 1, capture_launch_id: captureLaunchId, receipt_sha256: receipt,
    }, expect.any(AbortSignal))
    expect(wrapper.get(preview).text()).toBe('verified probe')

    let complete!: (bytes: Uint8Array) => void
    readQuickPingRaw.mockReturnValueOnce(new Promise<Uint8Array>(resolve => { complete = resolve }))
    await wrapper.get(rawButton).trigger('click'); await flushPromises()
    const signal = readQuickPingRaw.mock.calls[1]![2]
    if (change === 'page') await button('下一页').trigger('click')
    else picker.vm.$emit('update:modelValue', [new Date('2026-12-21T01:00:00Z'), new Date('2026-12-22T00:00:00Z')])
    await flushPromises()
    expect(signal.aborted).toBe(true)
    complete(new TextEncoder().encode('stale probe')); await flushPromises()
    expect(wrapper.find(rawButton).exists()).toBe(false)
    expect(wrapper.find(preview).exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it.each(['read', 'switch', 'stop', 'copy', 'machine-return', 'different-source', 'missing-receipt', 'invalid-receipt', 'save', 'save-switch'] as const)
('checks combined history Quick Ping Raw for %s', async (action) => {
  const receipt = 'c'.repeat(64)
  const secondReceipt = 'd'.repeat(64)
  const secondProbe = { ...row, sequence:1, received_at:'2026-12-21T08:00:01.123+08:00', received_utc:'2026-12-21T00:00:01.123Z' }
  mocks.ready.mockResolvedValue({ ...wire, status:'ready', profile:'persistent-readonly', model:'netconsole-v2-integer', schema_version:1,
    enrolled_history_read: action !== 'copy', stopped_copy_readonly: action === 'copy',
  })
  mocks.index.mockImplementation(async (selection) => selection.kind === 'HEARTBEAT'
    ? { items:[{ ...row, session_id:null, run_id:10, task_id:null, capture_launch_id:null }], has_more:false, next_cursor:null }
    : { items:[row, secondProbe], has_more:false, next_cursor:null })
  mocks.enrolledSyslog.mockResolvedValue({ items: [], has_more: false, next_cursor: null })
  mocks.syslog.mockResolvedValue({ items: [], has_more: false, next_cursor: null })
  mocks.facts.mockResolvedValue({ ...wire, model:'netconsole-v2-integer', schema_version:1, task_id:6, session_id:8,
    source_id:action === 'different-source' ? 14 : 4, generation_id:5, prior_launch_id:row.capture_launch_id, has_more:false, next_cursor:null,
    evidence:action === 'copy' ? 'MANIFEST_BOUND_COMMITTED_FACTS'
      : action === 'machine-return' ? 'ENROLLED_MACHINE_RETURN_RAW_FACTS_RECONCILED' : 'ENROLLED_TASKS_RAW_FACTS_RECONCILED',
    target:{ device_id:17, address_id:13, role:'BACKUP', approved_address:'10.0.0.3' },
    facts:[
      { probe_sequence:1, received_at:secondProbe.received_at, outcome:'NO_REPLY', rtt_ms:null, raw_receipt_sha256:secondReceipt },
      { probe_sequence:0, received_at:row.received_at, outcome:'REPLY', rtt_ms:3, raw_receipt_sha256:action === 'missing-receipt' ? undefined : action === 'invalid-receipt' ? 'bad-digest' : receipt },
    ],
  })
  const wrapper = open(); await flushPromises()
  try {
    const button = (label: string) => wrapper.findAll('button').find(button => button.text() === label)!
    const showProbe = async (index: number) => {
      await wrapper.findAll('.lane')[0]!.findAll('button').filter(button => button.text() === '查看采样证据')[index]!.trigger('click')
      await flushPromises()
    }
    const rawButton = '[data-testid="combined-quick-ping-raw-read"]'
    const saveButton = '[data-testid="combined-quick-ping-raw-save"]'
    const preview = '[data-testid="combined-quick-ping-raw-preview"]'
    wrapper.findAllComponents({ name:'ElSelect' })[1]!.vm.$emit('update:modelValue', '17'); await flushPromises()
    wrapper.findAllComponents({ name:'ElSelect' })[2]!.vm.$emit('update:modelValue', '13')
    wrapper.findComponent({ name:'ElDatePicker' }).vm.$emit('update:modelValue', [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]); await flushPromises()
    await button('多来源时间轴').trigger('click'); await flushPromises()
    await showProbe(0)
    expect(wrapper.find('[aria-label="快速 Ping 采样明细"]').exists()).toBe(true)
    expect(readQuickPingRaw).not.toHaveBeenCalled()
    expect(mocks.download).not.toHaveBeenCalled()
    if (action === 'copy' || action === 'machine-return' || action === 'different-source' || action === 'missing-receipt' || action === 'invalid-receipt') {
      expect(wrapper.find(rawButton).exists()).toBe(false)
      expect(wrapper.find(saveButton).exists()).toBe(false)
      return
    }
    const saveNotice = '[aria-label="快速 Ping 采样明细"] [role="status"]'
    if (action === 'save') {
      mocks.download.mockResolvedValueOnce({ status:'cancelled' }).mockResolvedValueOnce({ status:'failed' })
      await wrapper.get(saveButton).trigger('click'); await flushPromises()
      expect(mocks.download).toHaveBeenCalledExactlyOnceWith({
        apiPath:'/api/v2/integer/quick-ping/history/6/raw',
        query:{ site_id:'19', launch_id:binding.launchId, session_id:'8', probe_sequence:'0', receipt_sha256:receipt, prior_launch_id:row.capture_launch_id },
        suggestedName:'NetConsole-V2-Quick-Ping-6-probe-1.raw',
      })
      expect(wrapper.get(saveNotice).text()).toBe('已取消保存探针原文。')
      await wrapper.get(saveButton).trigger('click'); await flushPromises()
      expect(wrapper.get(saveNotice).text()).toBe('探针原文保存失败，可重试。')
      await wrapper.get(saveButton).trigger('click'); await flushPromises()
      expect(wrapper.get(saveNotice).text()).toBe('已核验并保存所选探针原文。')
      expect(readQuickPingRaw).not.toHaveBeenCalled()
      return
    }
    if (action === 'save-switch') {
      let complete!: (result: { status: 'saved' }) => void
      mocks.download.mockReturnValueOnce(new Promise(resolve => { complete = resolve }))
      await wrapper.get(saveButton).trigger('click'); await flushPromises()
      await showProbe(1)
      expect(wrapper.get(saveButton).attributes('disabled')).toBeDefined()
      complete({ status:'saved' }); await flushPromises()
      expect(wrapper.find(saveNotice).exists()).toBe(false)
      await wrapper.get(saveButton).trigger('click'); await flushPromises()
      expect(mocks.download).toHaveBeenCalledTimes(2)
      expect(mocks.download).toHaveBeenLastCalledWith({
        apiPath:'/api/v2/integer/quick-ping/history/6/raw',
        query:{ site_id:'19', launch_id:binding.launchId, session_id:'8', probe_sequence:'1', receipt_sha256:secondReceipt, prior_launch_id:row.capture_launch_id },
        suggestedName:'NetConsole-V2-Quick-Ping-6-probe-2.raw',
      })
      return
    }

    let complete!: (bytes: Uint8Array) => void
    readQuickPingRaw.mockReturnValueOnce(new Promise<Uint8Array>(resolve => { complete = resolve }))
    await wrapper.get(rawButton).trigger('click'); await flushPromises()
    expect(readQuickPingRaw).toHaveBeenCalledExactlyOnceWith(binding, {
      task_id:'6', collection_id:'8', sequence:0, capture_launch_id:row.capture_launch_id, receipt_sha256:receipt,
    }, expect.any(AbortSignal))
    const signal = readQuickPingRaw.mock.calls[0]![2]
    expect(signal.aborted).toBe(false)
    if (action === 'switch') {
      await showProbe(1)
      expect(signal.aborted).toBe(true)
      readQuickPingRaw.mockResolvedValueOnce(new TextEncoder().encode('verified probe one'))
      await wrapper.get(rawButton).trigger('click'); await flushPromises()
      expect(readQuickPingRaw.mock.calls[1]![1]).toMatchObject({ sequence:1, receipt_sha256:secondReceipt })
    } else if (action === 'stop') {
      await button('停止多来源查询').trigger('click'); await flushPromises()
      expect(signal.aborted).toBe(true)
    }
    complete(new TextEncoder().encode('verified probe zero')); await flushPromises()
    if (action === 'stop') expect(wrapper.find(preview).exists()).toBe(false)
    else expect(wrapper.get(preview).text()).toBe(action === 'switch' ? 'verified probe one' : 'verified probe zero')
  } finally { wrapper.unmount() }
})

it('cancels a delayed combined history source without displaying its late result, and keeps other source failures explicit', async () => {
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  let release!: (value: unknown)=>void
  mocks.index.mockImplementation(async (selection) => selection.kind==='HEARTBEAT' ? Promise.reject(new Error('unavailable')) : new Promise(resolve=>{release=resolve}))
  mocks.enrolledSyslog.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  const wrapper=open(); await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[1]!.vm.$emit('update:modelValue','17'); await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','13')
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='多来源时间轴')!.trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('本来源该页读取失败')
  expect(wrapper.text()).toContain('该页没有已提交匹配事实')
  await wrapper.findAll('button').find(item=>item.text()==='停止多来源查询')!.trigger('click')
  expect(mocks.index.mock.calls[0]?.[1].signal.aborted).toBe(true)
  release({items:[row],has_more:false,next_cursor:null}); await flushPromises()
  expect(wrapper.text()).toContain('已停止该来源读取')
  expect(wrapper.text()).not.toContain('来源 4 / 代次 5')
  wrapper.unmount()
})

it.each(['mr','ac'])('uses the actual %s node history lane with preserved reported state and exact selected role', async (kind) => {
  vi.useFakeTimers({toFake:['setInterval','clearInterval']})
  const mr={...device,kind}
  mocks.index.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  mocks.devices.mockResolvedValue({...wire,items:[mr],has_more:false,next_cursor:null})
  mocks.detail.mockResolvedValue({...wire,device:mr,addresses:{items:[{address_id:13,address:'10.0.0.3',role:'BACKUP'}],has_more:false,next_cursor:null}})
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.enrolledSyslog.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  mocks.mr.mockResolvedValue({items:[{task_id:3,session_id:4,received_ns:'1797811200123456789',source_id:1,generation_id:2,observed_address:'10.0.0.3',observations:[kind==='mr'?{ordinal:1,raw_line_number:5,peer_name:'peer',peer_mac:'mac',bssid:'bssid',interface:'WLAN-MeshLink1',reported_link_state:'Standby(a)',rssi:30,radio_mode:'a',reported_online_time:'00h 43m 07s'}:{ordinal:1,peer_name:'peer',peer_mac:'mac',local_ap_name:'AP-7',local_mac:'local-mac',reported_link_state:'Standby(a)',rssi:30,rx_packets:12,tx_packets:20,device_clock:'12:00:00'}]}],has_more:false,next_cursor:null})
  const wrapper=open(); await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[1]!.vm.$emit('update:modelValue','17'); await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','13')
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]); await flushPromises()
  await wrapper.findAll('button').find(item=>item.text()==='多来源时间轴')!.trigger('click'); await flushPromises()
  expect(mocks.mr).toHaveBeenCalledWith({...binding,deviceId:'17',addressId:'13',role:'BACKUP',from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'},expect.objectContaining({signal:expect.anything(),...(kind==='ac'?{operation:'AC_MESH_LINK'}:{})}))
  expect(wrapper.text()).toContain('Standby(a)')
  if(kind==='ac')expect(wrapper.text()).toContain('AP-7')
  expect(wrapper.text().includes('原始回显第 5 行')).toBe(kind==='mr')
  expect(wrapper.text()).toContain('不是连接/断开时间')
  expect(wrapper.text()).toContain('RSSI 30')
  const localPage=await mocks.mr.mock.results[0]!.value
  expect(wrapper.text()).toContain('本机')
  mocks.mr.mockResolvedValueOnce({...localPage,items:[{...localPage.items[0],task_id:9,source_id:7,generation_id:8,
    terminal_at_ns:'1797811201123456789',observations:localPage.items[0].observations.map((item:unknown)=>({...item as object,rssi:40}))}]})
  await wrapper.findAll('button').find(item=>item.text()==='读取其他电脑回传 Mesh-Link 观测')!.trigger('click');await flushPromises()
  expect(mocks.mr.mock.calls.at(-1)?.[1]).toMatchObject({peer:true,...(kind==='ac'?{operation:'AC_MESH_LINK'}:{})})
  expect(wrapper.text()).toContain('其他电脑回传')
  expect(wrapper.text()).toContain('原接收时间见标题，任务终态记录')
  expect(wrapper.text()).toContain('RSSI 30')
  expect(wrapper.text()).toContain('RSSI 40')
  await wrapper.findAll('button').find(item=>item.text()==='导出所选范围全部回传观测及原始回显')!.trigger('click');await flushPromises()
  expect(mocks.download).toHaveBeenCalledWith(expect.objectContaining({apiPath:'/api/v2/integer/history-index/mesh-observation-export',
    query:{site_id:'19',requested_launch_id:binding.launchId,device_id:'17',address_id:'13',role:'BACKUP',from_at:'2026-12-21T00:00:00.000Z',before_at:'2026-12-22T00:00:00.000Z',
      operation:kind==='ac'?'AC_MESH_LINK':'MR_MESH_LINK',origin:'MACHINE_RETURN',format:'json'}}))
  expect(wrapper.text()).toContain('已保存选定范围全部已核证命令观测及原始回显')
  await wrapper.findAll('button').find(item=>item.text()==='导出所选范围全部本机观测及原始回显')!.trigger('click');await flushPromises()
  expect(mocks.download.mock.calls.at(-1)?.[0].query.origin).toBe('NATIVE_CAPTURE')
  const laneName=kind==='ac'?'AC':'MR'
  const laneButton=`重新读取 ${laneName}`
  const emptyLane=`没有匹配的已提交 ${laneName} 观测。`
  mocks.mr.mockResolvedValueOnce({items:[],has_more:false,next_cursor:null})
  await wrapper.findAll('button').find(item=>item.text()===laneButton)!.trigger('click');await flushPromises()
  expect(wrapper.text()).toContain(emptyLane)
  mocks.mr.mockRejectedValueOnce(new Error('temporary Mesh-Link read failure'))
  await wrapper.findAll('button').find(item=>item.text()===laneButton)!.trigger('click');await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('本页读取或原始证据核验失败')
  expect(wrapper.text()).not.toContain(emptyLane)
  await wrapper.findAll('button').find(item=>item.text()===laneButton)!.trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('Standby(a)')
  expect(wrapper.text()).not.toContain(emptyLane)

  const cursor={received_ns:localPage.items[0].received_ns,task_id:localPage.items[0].task_id}
  const local=wrapper.findAll(`[aria-label="${laneName} Mesh-Link历史观测"]`)[0]!
  const action=(label:string)=>local.findAll('button').find(item=>item.text()===label)!
  const retry='[data-testid="mesh-observation-retry"]'
  mocks.mr.mockResolvedValueOnce({...localPage,has_more:true,next_cursor:cursor})
  await action(laneButton).trigger('click');await flushPromises()
  mocks.mr.mockRejectedValueOnce(new Error('next page unavailable'))
  await action(`${laneName} 下一页`).trigger('click');await flushPromises()
  expect(local.text()).toContain('第 1 页')
  expect(local.text()).toContain('RSSI 30')
  expect(local.get(retry).text()).toBe('重试')

  let finish!:(value:unknown)=>void
  mocks.mr.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
  await local.get(retry).trigger('click')
  const signal=mocks.mr.mock.calls.at(-1)?.[1].signal as AbortSignal
  await action(`停止 ${laneName} 查询`).trigger('click')
  expect(signal.aborted).toBe(true)
  finish({items:[],has_more:false,next_cursor:null});await flushPromises()
  expect(local.text()).toContain('第 1 页')
  expect(local.text()).toContain('RSSI 30')
  expect(local.find(retry).exists()).toBe(true)

  await local.get(retry).trigger('click');await flushPromises()
  expect(mocks.mr.mock.calls.slice(-3).map(([, options])=>options.after)).toEqual([cursor,cursor,cursor])
  expect(local.text()).toContain('第 2 页')
  expect(local.find(retry).exists()).toBe(false)
  wrapper.unmount()
})

it('keeps Mesh-Link export status separate from a changed source and distinguishes save outcomes', async () => {
  const target = { ...binding, deviceId: '17', addressId: '13', role: 'BACKUP' as const,
    from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
  mocks.mr.mockResolvedValue({ items: [], has_more: false, next_cursor: null })
  const wrapper = mount(GroundNativeMrHistory, {
    props: { target, focused: null }, global: { stubs: { ElButton: button } },
  })
  try {
    await flushPromises()
    const action = () => wrapper.findAll('button').find(item => item.text().startsWith('导出所选范围'))!
    const status = '[data-testid="mesh-observation-export-status"]'
    let finish!: (value: { status: 'saved' }) => void
    mocks.download.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    await action().trigger('click')
    expect(wrapper.get(status).text()).toContain('导出仍在进行')
    await wrapper.setProps({ peer: true })
    expect(wrapper.get(status).text()).toContain('导出仍在进行')
    expect(action().attributes('disabled')).toBeDefined()
    finish({ status: 'saved' }); await flushPromises()
    expect(wrapper.find(status).exists()).toBe(false)
    expect(action().attributes('disabled')).toBeUndefined()

    for (const [result, message] of [
      [{ status: 'cancelled' }, '已取消保存'],
      [{ status: 'started' }, '尚未确认完成'],
      [{ status: 'failed', error: 'internal save detail' }, '导出未完成，可重试'],
      [{ status: 'saved' }, '已保存选定范围'],
    ] as const) {
      mocks.download.mockResolvedValueOnce(result)
      await action().trigger('click'); await flushPromises()
      expect(wrapper.get(status).text()).toContain(message)
      expect(wrapper.get(status).text()).not.toContain('internal save detail')
      expect(action().attributes('disabled')).toBeUndefined()
    }
    mocks.download.mockRejectedValueOnce(new Error('internal save detail'))
    await action().trigger('click'); await flushPromises()
    expect(wrapper.get(status).text()).toContain('导出未完成，可重试')
    expect(wrapper.get(status).text()).not.toContain('internal save detail')
    expect(action().attributes('disabled')).toBeUndefined()
  } finally { wrapper.unmount() }
})

it('uses actual registered segment device candidates then the exact native address history query without inferring historical location',async()=>{
 const candidate={...device,kind:'fit_ap',name:'AP-可信'}
 mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
 mocks.locations.mockResolvedValue([{kind:'STATION',id:'1',label:'车站 · A'},{kind:'SEGMENT',id:'8',label:'区间 · A → B · 上行'}])
 mocks.locationDevices.mockResolvedValue({...wire,kind:'SEGMENT',location_id:8,evidence:'CURRENT_REGISTERED_ENGINEERING_ONLY',items:[candidate],has_more:false,next_cursor:null})
 mocks.detail.mockResolvedValue({...wire,device:candidate,addresses:{items:[{address_id:13,address:'10.0.0.3',role:'BACKUP'}],has_more:false,next_cursor:null}})
 const wrapper=open();await flushPromises()
 await wrapper.findAll('button').find(button=>button.text()==='工程位置筛选')!.trigger('click');await flushPromises()
 const location=wrapper.findAllComponents({name:'ElSelect'}).find(select=>select.attributes('aria-label')==='登记车站或区间')!
 location.vm.$emit('update:modelValue','SEGMENT/8');location.vm.$emit('change','SEGMENT/8');await flushPromises()
 expect(mocks.locationDevices).toHaveBeenCalledWith(binding,{kind:'SEGMENT',id:'8',label:'区间 · A → B · 上行'},expect.objectContaining({signal:expect.anything()}))
 expect(wrapper.text()).toContain('当前选择：区间 · A → B · 上行')
 expect(wrapper.text()).toContain('选择归属时点可按已记录的设备历史归属筛选')
 const selectors=wrapper.findAllComponents({name:'ElSelect'})
 selectors.find(select=>select.attributes('aria-label')==='设备')!.vm.$emit('update:modelValue','17');await flushPromises()
 selectors.find(select=>select.attributes('aria-label')==='管理地址')!.vm.$emit('update:modelValue','13')
 wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]);await flushPromises()
 await wrapper.findAll('button').find(button=>button.text()==='查询回放')!.trigger('click');await flushPromises()
 expect(mocks.index).toHaveBeenCalledWith({...binding,deviceId:'17',addressId:'13',kind:'QUICK_PING',role:'BACKUP',from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'},expect.objectContaining({signal:expect.anything()}))
 const oldIndexCalls=mocks.index.mock.calls.length
 location.vm.$emit('update:modelValue','STATION/1');location.vm.$emit('change','STATION/1');await flushPromises()
 expect(wrapper.find('[aria-label="历史时间轴"]').exists()).toBe(false)
 expect(mocks.index.mock.calls.length).toBe(oldIndexCalls)
 wrapper.unmount()
})

it('uses witnessed station candidates and blocks replay across a device move', async () => {
  const station = { kind: 'STATION', id: '5', label: '车站 · 原站' }
  const started = new Date('2026-12-21T00:00:00Z')
  const cutoff = new Date('2026-12-22T00:00:00Z')
  const timepoint = new Date('2026-12-21T12:00:00Z')
  const ns = (time: Date) => String(BigInt(time.getTime()) * 1_000_000n)
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.locations.mockResolvedValue([station])
  mocks.locationDevices.mockResolvedValue({...wire, kind:'STATION', location_id:5, evidence:'RECORDED_STATION_ASSIGNMENT_AT_TIME',
    at:timepoint.toISOString(), items:[{ ...device, org_id:5, placement_from_ns:ns(started), placement_until_ns:ns(cutoff),
      placement_verified_through_ns:ns(new Date('2026-12-23T00:00:00Z')) }], has_more:false, next_cursor:null })
  mocks.index.mockResolvedValue({ items: [], has_more: false, next_cursor: null })
  const wrapper = open()
  await flushPromises()
  const button = (label: string) => wrapper.findAll('button').find(entry => entry.text() === label)!
  await button('工程位置筛选').trigger('click')
  await flushPromises()
  const asOf = wrapper.findAllComponents({ name:'ElDatePicker' }).find(entry => entry.attributes('aria-label') === '工程归属时点')!
  asOf.vm.$emit('update:modelValue', timepoint)
  asOf.vm.$emit('change', timepoint)
  await flushPromises()
  expect(mocks.locations).toHaveBeenLastCalledWith(binding, expect.anything(), timepoint.toISOString())
  const selectByLabel = (label: string) => wrapper.findAllComponents({ name:'ElSelect' }).find(entry => entry.attributes('aria-label') === label)!
  const location = selectByLabel('登记车站或区间')
  location.vm.$emit('update:modelValue', 'STATION/5')
  location.vm.$emit('change', 'STATION/5')
  await flushPromises()
  expect(mocks.locationDevices).toHaveBeenCalledWith(binding, station, expect.objectContaining({ at:timepoint.toISOString() }))
  selectByLabel('设备').vm.$emit('update:modelValue', '17')
  await flushPromises()
  selectByLabel('管理地址').vm.$emit('update:modelValue', '13')
  const rangePicker = wrapper.findComponent({ name:'ElDatePicker' })
  rangePicker.vm.$emit('update:modelValue', [started, new Date('2026-12-22T00:00:01Z')])
  await flushPromises()
  expect(button('查询回放').attributes('disabled')).toBeDefined()
  expect(mocks.index).not.toHaveBeenCalled()
  rangePicker.vm.$emit('update:modelValue', [started, cutoff])
  await flushPromises()
  await button('查询回放').trigger('click')
  await flushPromises()
  expect(mocks.index).toHaveBeenCalledWith({...binding,deviceId:'17',addressId:'13',kind:'QUICK_PING',role:'BACKUP',
    from:started.toISOString(),before:cutoff.toISOString()},expect.objectContaining({signal:expect.anything()}))
  wrapper.unmount()
})

it.each(['QUICK_PING', 'HEARTBEAT'] as const)('blocks multi-address actions while an exact %s collection is selected', async (kind) => {
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.detail.mockResolvedValue({...wire,device,addresses:{items:[{address_id:13,address:'10.0.0.3',role:'BACKUP'},{address_id:14,address:'10.0.0.4',role:'PRIMARY'}],has_more:false,next_cursor:null}})
  mocks.index.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  const wrapper = open()
  try {
    await flushPromises()
    const selectors = wrapper.findAllComponents({name:'ElSelect'})
    selectors[0]!.vm.$emit('update:modelValue', kind)
    selectors[1]!.vm.$emit('update:modelValue','17');await flushPromises()
    const button = (label:string) => wrapper.findAll('button').find(item=>item.text()===label)!
    wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]);await flushPromises()
    selectors[2]!.vm.$emit('update:modelValue','13');await flushPromises()
    await button('加入多地址范围').trigger('click')
    selectors[2]!.vm.$emit('update:modelValue','14');await flushPromises()
    await button('加入多地址范围').trigger('click')
    const input = wrapper.findAllComponents({name:'ElInput'}).find(item=>item.attributes('aria-label')===(kind==='HEARTBEAT'?'运行 ID':'会话 ID'))!
    const collectionId = '9007199254740993'
    input.vm.$emit('update:modelValue', collectionId);await flushPromises()
    const area = () => wrapper.get('[aria-label="多地址连续时间范围导出"]')
    expect(area().text()).toContain('运行或会话 ID 仅用于单地址')
    const actions = ['查询多地址时间轴','导出所选多地址 Raw/Facts','联合导出快速 Ping + Heartbeat']
    for (const action of actions) {
      expect(button(action).attributes('disabled')).toBeDefined()
      await button(action).trigger('click')
    }
    expect(mocks.index).not.toHaveBeenCalled()
    expect(mocks.download).not.toHaveBeenCalled()
    await button('查询回放').trigger('click');await flushPromises()
    expect(mocks.index).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({kind,addressId:'14',collectionId}),expect.anything())
    await button('导出 V2 Raw/Facts').trigger('click');await flushPromises()
    expect(mocks.download).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({query:expect.objectContaining({operation:kind,address_id:'14',role:'PRIMARY',collection_id:collectionId})}))
    mocks.index.mockClear();mocks.download.mockClear()
    input.vm.$emit('update:modelValue', '');await flushPromises()
    expect(area().text()).not.toContain('运行或会话 ID 仅用于单地址')
    for (const action of actions) expect(button(action).attributes('disabled')).toBeUndefined()
    await button(actions[0]!).trigger('click');await flushPromises()
    expect(mocks.index.mock.calls.map(([selection])=>[selection.addressId,selection.collectionId])).toEqual([['13',undefined],['14',undefined]])
    await button(actions[1]!).trigger('click');await flushPromises()
    await button(actions[2]!).trigger('click');await flushPromises()
    expect(mocks.download.mock.calls.map(([request])=>[request.query.operation,request.query.targets,request.query.collection_id])).toEqual([
      [kind,'[["17","13","BACKUP"],["17","14","PRIMARY"]]',undefined],['PROBE_COMBINED','[["17","13","BACKUP"],["17","14","PRIMARY"]]',undefined],
    ])
  } finally { wrapper.unmount() }
})


it('retains two explicitly selected addresses for one exact multi-address save, not the visible page', async()=>{
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.detail.mockResolvedValue({...wire,device,addresses:{items:[{address_id:13,address:'10.0.0.3',role:'BACKUP'},{address_id:14,address:'10.0.0.4',role:'PRIMARY'}],has_more:false,next_cursor:null}})
  const wrapper=open();await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[1]!.vm.$emit('update:modelValue','17');await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','13');await flushPromises()
  const button=(label:string)=>wrapper.findAll('button').find(item=>item.text()===label)!
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]);await flushPromises()
  await button('加入多地址范围').trigger('click')
  wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','14');await flushPromises()
  await button('加入多地址范围').trigger('click')
  await button('导出所选多地址 Raw/Facts').trigger('click');await flushPromises()
  expect(mocks.download).toHaveBeenCalledOnce()
  expect(mocks.download.mock.calls[0]?.[0].query).toEqual({site_id:'19',requested_launch_id:binding.launchId,operation:'QUICK_PING',
    from_at:'2026-12-21T00:00:00.000Z',before_at:'2026-12-22T00:00:00.000Z',format:'json',targets:'[["17","13","BACKUP"],["17","14","PRIMARY"]]'})
  expect(wrapper.text()).toContain('多地址 V2 Raw/Facts 对账文件已保存')
  siteContextState.value='switching';await flushPromises()
  expect(wrapper.find('[aria-label="多地址连续时间范围导出"]').exists()).toBe(false)
  wrapper.unmount()
})

it('merges two independently queried addresses by actual received time and preserves original detail target',async()=>{
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.detail.mockResolvedValue({...wire,device,addresses:{items:[{address_id:13,address:'10.0.0.3',role:'BACKUP'},{address_id:14,address:'10.0.0.4',role:'PRIMARY'}],has_more:false,next_cursor:null}})
  mocks.index.mockImplementation(async selection=>({items:[{...row,address_id:Number(selection.addressId),role:selection.role,
    received_utc:selection.addressId==='13'?'2026-12-21T00:00:00.123Z':'2026-12-21T00:00:00.001Z',
    received_at:selection.addressId==='13'?row.received_at:'2026-12-21T08:00:00.001+08:00'}],has_more:false,next_cursor:null}))
  const wrapper=open();await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[1]!.vm.$emit('update:modelValue','17');await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','13');await flushPromises()
  const button=(label:string)=>wrapper.findAll('button').find(item=>item.text()===label)!
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]);await flushPromises()
  await button('加入多地址范围').trigger('click')
  wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','14');await flushPromises()
  await button('加入多地址范围').trigger('click')
  await button('查询多地址时间轴').trigger('click');await flushPromises()
  expect(mocks.index).toHaveBeenCalledTimes(2)
  const axis=wrapper.get('[aria-label="多地址接收时间轴"]')
  expect(axis.findAll('li').map(r=>r.text())).toEqual([expect.stringContaining('10.0.0.4'),expect.stringContaining('10.0.0.3')])
  await axis.findAll('li')[1]!.findAll('button')[0]!.trigger('click');await flushPromises()
  expect(mocks.facts).toHaveBeenCalledWith('19',binding.launchId,'6','8',expect.objectContaining({priorLaunchId:row.capture_launch_id}))
  siteContextState.value='switching';await flushPromises()
  expect(wrapper.find('[aria-label="多地址接收时间轴"]').exists()).toBe(false)
  wrapper.unmount()
})

it('passes actual additional selected sources into multi-address timeline and nearby exact original address query',async()=>{
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.index.mockImplementation(async selection=>({items:selection.kind==='QUICK_PING'?[row]:[],has_more:false,next_cursor:null}))
  mocks.enrolledSyslog.mockResolvedValue({items:[],has_more:false,next_cursor:null,evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED'})
  const wrapper=open();await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[1]!.vm.$emit('update:modelValue','17');await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','13');await flushPromises()
  const button=(label:string)=>wrapper.findAll('button').find(item=>item.text()===label)!
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]);await flushPromises()
  await button('加入多地址范围').trigger('click')
  await wrapper.get('[data-testid="multi-other-probe"]').setValue(true)
  await wrapper.get('[data-testid="multi-syslog"]').setValue(true)
  await button('查询多地址时间轴').trigger('click');await flushPromises()
  expect(mocks.index.mock.calls.map(c=>c[0].kind)).toEqual(['QUICK_PING','HEARTBEAT'])
  expect(mocks.enrolledSyslog).toHaveBeenCalledWith({...binding,kind:'SYSLOG',deviceId:'17',addressId:'13',from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'},expect.anything())
  await button('附近5秒日志').trigger('click');await flushPromises()
  expect(mocks.enrolledSyslog).toHaveBeenLastCalledWith({...binding,kind:'SYSLOG',deviceId:'17',addressId:'13',from:'2026-12-21T00:00:00.000Z',before:'2026-12-21T00:00:05.123Z'},expect.anything())
  await wrapper.get('[data-testid="multi-syslog"]').setValue(false)
  expect(wrapper.find('[aria-label="多地址接收时间轴"]').exists()).toBe(false)
  expect(wrapper.find('[aria-label="同地址附近 Syslog"]').exists()).toBe(false)
  wrapper.unmount()
})

it('queries independently approved Syslog before and after a verified loss streak, and discards a late side',async()=>{
  const at=(seconds:number)=>new Date(Date.parse('2026-12-21T00:00:00Z')+seconds*1000).toISOString()
  const probes=[2,4].map((seconds,index)=>({...row,session_id:null,run_id:9,sequence:index+1,task_id:null,
    capture_launch_id:null,received_utc:at(seconds),received_at:at(seconds)}))
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.index.mockImplementation(async selection=>({items:selection.kind==='HEARTBEAT'?probes:[],has_more:false,next_cursor:null}))
  mocks.enrolledHeartbeat.mockImplementation(async (_selection,item)=>({received_at:item.received_at,probe_sequence:item.sequence,outcome:'NO_REPLY',rtt_ms:null,timeout_ms:1000,observed_target:'10.0.0.3'}))
  let finish!:(value:unknown)=>void
  const empty={items:[],has_more:false,next_cursor:null,evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED'}
  mocks.enrolledSyslog.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve})).mockResolvedValue(empty)
  const wrapper=open()
  try {
    await flushPromises()
    wrapper.findAllComponents({name:'ElSelect'})[0]!.vm.$emit('update:modelValue','HEARTBEAT')
    wrapper.findAllComponents({name:'ElSelect'})[1]!.vm.$emit('update:modelValue','17');await flushPromises()
    wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','13');await flushPromises()
    const click=async(label:string)=>{await wrapper.findAll('button').find(item=>item.text()===label)!.trigger('click');await flushPromises()}
    wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date(at(0)),new Date(at(8))]);await flushPromises()
    await click('加入多地址范围')
    await click('查询多地址时间轴')
    await click('核验本页探测并绘图')
    await click('段前 Syslog')
    const exact={...binding,kind:'SYSLOG',deviceId:'17',addressId:'13'}
    expect(mocks.enrolledSyslog).toHaveBeenLastCalledWith({...exact,from:at(0),before:at(2)},expect.objectContaining({limit:32}))
    const beforeSignal=mocks.enrolledSyslog.mock.calls.at(-1)![1].signal as AbortSignal
    await click('段尾及之后 Syslog')
    expect(beforeSignal.aborted).toBe(true)
    expect(mocks.enrolledSyslog).toHaveBeenLastCalledWith({...exact,from:at(4),before:at(8)},expect.objectContaining({limit:32}))
    expect(wrapper.get('[data-testid="native-replay-clock"]').text()).toContain('08:00:04.000')
    finish(empty);await flushPromises()
    expect(wrapper.get('[aria-label="同地址附近 Syslog"]').findAll('time').map(time=>time.text())).toEqual([at(4),at(8)])
    expect(mocks.liveSyslog).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it('exports both verified probe sources together only after an explicit combined export click',async()=>{
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  const wrapper=open();await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[1]!.vm.$emit('update:modelValue','17');await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','13');await flushPromises()
  const button=(label:string)=>wrapper.findAll('button').find(item=>item.text()===label)!
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]);await flushPromises()
  await button('加入多地址范围').trigger('click')
  await button('联合导出快速 Ping + Heartbeat').trigger('click');await flushPromises()
  expect(mocks.download).toHaveBeenCalledOnce()
  expect(mocks.download.mock.calls[0]?.[0].query).toMatchObject({operation:'PROBE_COMBINED',targets:'[["17","13","BACKUP"]]'})
  expect(wrapper.text()).toContain('Quick Ping + Heartbeat 联合 Raw/Facts 对账文件已保存')
  wrapper.unmount()
})

it('allows Mesh-Link queries only for explicitly selected registered MR or AC addresses',async()=>{
  const mr={...device,kind:'mr',name:'MR-A'}
  const sw={...device,device_id:18,kind:'switch',name:'Switch-B'}
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.devices.mockResolvedValue({...wire,items:[mr,sw],has_more:false,next_cursor:null})
  mocks.detail.mockImplementation(async (_site,id)=>({...wire,device:id==='17'?mr:sw,addresses:{items:[{address_id:id==='17'?13:14,address:'10.0.0.3',role:'BACKUP'}],has_more:false,next_cursor:null}}))
  historicalAddresses.mockImplementation(async (params:URLSearchParams) => observedAddressPage(params, [
    { ...observedAddress, address_id:params.get('device_id') === '17' ? 13 : 14 },
  ]))
  mocks.index.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  mocks.mr.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  const wrapper=open();await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[1]!.vm.$emit('update:modelValue','18');await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','14');await flushPromises()
  const button=(label:string)=>wrapper.findAll('button').find(item=>item.text()===label)!
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]);await flushPromises()
  await button('加入多地址范围').trigger('click')
  expect(wrapper.find('[data-testid="multi-mesh-local"]').exists()).toBe(false)
  wrapper.findAllComponents({name:'ElSelect'})[1]!.vm.$emit('update:modelValue','17');await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','13');await flushPromises()
  await button('加入多地址范围').trigger('click')
  await wrapper.get('[data-testid="multi-mesh-local"]').setValue(true)
  await wrapper.get('[data-testid="multi-mesh-peer"]').setValue(true)
  await button('查询多地址时间轴').trigger('click');await flushPromises()
  expect(mocks.mr).toHaveBeenCalledTimes(2)
  expect(mocks.mr.mock.calls.every(([scope])=>scope.deviceId==='17'&&scope.addressId==='13'&&scope.role==='BACKUP')).toBe(true)
  expect(mocks.mr.mock.calls.map(call=>call[1].peer)).toEqual([false,true])
  expect(mocks.index.mock.calls.map(call=>call[0].deviceId)).toEqual(['18','17'])
  wrapper.unmount()
})

it('selects explicitly checked management addresses from the actual station candidate page across role filters',async()=>{
  const station={kind:'STATION',id:'5',label:'车站 · A'}
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.locations.mockResolvedValue([station])
  mocks.locationDevices.mockResolvedValue({...wire,kind:'STATION',location_id:5,evidence:'CURRENT_REGISTERED_ENGINEERING_ONLY',items:[device],has_more:false,next_cursor:null})
  const primary={address_id:13,device_id:17,name:'设备甲',kind:'switch',retired:false,role:'PRIMARY',address:'192.0.2.21',address_closed:true}
  const backup={address_id:14,device_id:18,name:'设备乙',kind:'mr',retired:false,role:'BACKUP',address:'192.0.2.22',address_closed:false}
  mocks.locationAddresses.mockImplementation(async (_binding,_location,options)=>({...wire,kind:'STATION',location_id:5,evidence:'CURRENT_REGISTERED_ENGINEERING_ONLY',role:options.role??null,
    items:options.role==='BACKUP'?[backup]:[primary],has_more:false,next_cursor:null}))
  const wrapper=open();await flushPromises()
  const button=(label:string)=>wrapper.findAll('button').find(item=>item.text()===label)!
  await button('工程位置筛选').trigger('click');await flushPromises()
  const loc=wrapper.findAllComponents({name:'ElSelect'}).find(x=>x.attributes('aria-label')==='登记车站或区间')!
  loc.vm.$emit('update:modelValue','STATION/5');loc.vm.$emit('change','STATION/5');await flushPromises()
  await button('按工程范围选择管理地址').trigger('click');await flushPromises()
  const picker=wrapper.get('[aria-label="工程范围管理地址"]')
  expect(wrapper.text()).toContain('已选 0 / 16')
  expect(picker.text()).toContain('192.0.2.21（已关闭）')
  await picker.get('input[type="checkbox"]').setValue(true);await flushPromises()
  await picker.get('select').setValue('BACKUP');await flushPromises()
  expect(mocks.locationAddresses).toHaveBeenLastCalledWith(binding,station,expect.objectContaining({role:'BACKUP'}))
  expect(picker.text()).toContain('192.0.2.22')
  expect(picker.text()).not.toContain('已关闭')
  expect(wrapper.text()).toContain('192.0.2.21（已关闭）')
  await picker.get('input[type="checkbox"]').setValue(true);await flushPromises()
  expect(wrapper.text()).toContain('已选 2 / 16')
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]);await flushPromises()
  await button('联合导出快速 Ping + Heartbeat').trigger('click');await flushPromises()
  expect(mocks.download.mock.calls[0]?.[0].query).toMatchObject({operation:'PROBE_COMBINED',targets:'[["17","13","PRIMARY"],["18","14","BACKUP"]]'})
  loc.vm.$emit('update:modelValue','');loc.vm.$emit('change','');await flushPromises()
  expect(wrapper.find('[aria-label="工程范围管理地址"]').exists()).toBe(false)
  expect(wrapper.text()).toContain('已选 0 / 16')
  wrapper.unmount()
})

it('opens the same actual timeline player directly for the ordinary selected address without inventing multi-target IDs',async()=>{
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  mocks.index.mockResolvedValue({items:[row],has_more:false,next_cursor:null})
  const wrapper=open();await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[1]!.vm.$emit('update:modelValue','17');await flushPromises()
  wrapper.findAllComponents({name:'ElSelect'})[2]!.vm.$emit('update:modelValue','13');await flushPromises()
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-22T00:00:00Z')]);await flushPromises()
  await wrapper.findAll('button').find(b=>b.text()==='播放所选地址历史')!.trigger('click');await flushPromises()
  expect(mocks.index).toHaveBeenCalledWith(expect.objectContaining({deviceId:'17',addressId:'13',role:'BACKUP',kind:'QUICK_PING'}),expect.objectContaining({after:undefined,limit:32}))
  expect(wrapper.find('[data-testid="native-replay-clock"]').exists()).toBe(true)
  expect(wrapper.text()).toContain('播放回放')
  expect(wrapper.text()).toContain('已选 0 / 16')
  siteContextState.value='switching';await flushPromises()
  expect(wrapper.find('[data-testid="native-replay-clock"]').exists()).toBe(false)
  wrapper.unmount()
})

it.each([
  {format:'rfc3164', reported_time_text:'Dec 21 10:20:30', device_time_with_offset:null, parse_state:'PARSED'},
  {format:'rfc5424', reported_time_text:'2026-12-21T10:20:30+08:00', device_time_with_offset:'2026-12-21T10:20:30+08:00', parse_state:'PARSED'},
  {format:null, reported_time_text:null, device_time_with_offset:null, parse_state:'UNINTERPRETED'},
])('queries exact Syslog keyword/protocol across pages and keeps $format source evidence in the copied page',async(clock)=>{
  mocks.ready.mockResolvedValue({...wire,status:'ready',profile:'persistent-readonly',model:'netconsole-v2-integer',schema_version:1,enrolled_history_read:true})
  const wrapper=open(true);await flushPromises()
  const choose=(label:string)=>wrapper.findAllComponents({name:'ElSelect'}).find(w=>w.attributes('aria-label')===label)!
  choose('设备').vm.$emit('update:modelValue','17');await flushPromises()
  choose('管理地址').vm.$emit('update:modelValue','13')
  wrapper.findComponent({name:'ElDatePicker'}).vm.$emit('update:modelValue',[new Date('2026-12-21T00:00:00Z'),new Date('2026-12-23T00:00:00Z')])
  choose('Syslog 接收协议').vm.$emit('update:modelValue','TCP')
  wrapper.findAllComponents({name:'ElInput'}).find(w=>w.attributes('aria-label')==='Syslog 日志关键词')!.vm.$emit('update:modelValue','error%')
  await flushPromises()
  expect(wrapper.find('[data-testid="export-selected-syslog-messages"]').exists()).toBe(false)
  expect(wrapper.text()).toContain('完整地址/整站导出及回放请先清除筛选')
  const cursor={received_ns:'1797811200000000000',session_id:'8',raw_stream_id:'9',sequence:'1'}
  const fact={...cursor,run_id:'7',segment_id:'1',transport:'TCP',source_ip:'10.0.0.3',source_port:45141,
    parse_state:'PARSED',format:'rfc3164',priority:13,message:'error%first',reported_time_text:null,device_time_with_offset:null,device_id:'17',address_id:'13',mapping_state:'MAPPED'}
  const first={evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED',filter:{transport:'TCP',keyword:'error%'},items:[fact],has_more:true,next_cursor:cursor}
  mocks.enrolledSyslog.mockResolvedValueOnce(first).mockResolvedValueOnce({...first,items:[{...fact,...clock,sequence:'2',source_port:45142,message:'error%second'}],has_more:false,next_cursor:null})
  await wrapper.findAll('button').find(w=>w.text()==='查询回放')!.trigger('click');await flushPromises()
  expect(mocks.enrolledSyslog).toHaveBeenCalledWith(expect.objectContaining({transport:'TCP',keyword:'error%',deviceId:'17',addressId:'13'}),expect.any(Object))
  expect(wrapper.get('[data-testid="syslog-history-active-filter"]').text()).toContain('error%')
  const table=wrapper.findAllComponents({name:'NcDataTable'}).find(item=>item.props('tableId')==='ground-native-syslog')!
  expect(table.props('columns')).toEqual(expect.arrayContaining([
    expect.objectContaining({key:'source_port',label:'实际来源端口'}),
    expect.objectContaining({key:'reported_time_text',label:'设备自报时间原文'}),
    expect.objectContaining({key:'device_time_with_offset',label:'设备时间（原偏移）'}),
  ]))
  await wrapper.findAll('button').find(w=>w.text()==='下一页')!.trigger('click');await flushPromises()
  expect(mocks.enrolledSyslog).toHaveBeenLastCalledWith(expect.objectContaining({transport:'TCP',keyword:'error%'}),expect.objectContaining({after:cursor}))
  expect(wrapper.text()).toContain('第 2 页')
  await wrapper.findAll('button').find(w=>w.text()==='复制当前页')!.trigger('click');await flushPromises()
  const copied=mocks.clipboard.mock.lastCall?.[0] as string
  const [header,record]=copied.split('\r\n').map(line=>line.split('\t'))
  const portColumn=header!.indexOf('实际来源端口')
  expect(portColumn).toBeGreaterThanOrEqual(0)
  expect(record?.[portColumn]).toBe('45142')
  expect(record?.[header!.indexOf('设备自报时间原文')]).toBe(clock.reported_time_text??'')
  expect(record?.[header!.indexOf('设备时间（原偏移）')]).toBe(clock.device_time_with_offset??'')
  expect(record?.[header!.indexOf('接收时间（UTC+8）')]).toMatch(/2026-12-21/)
  expect(copied).not.toContain('45141')
  expect(wrapper.findAll('button').find(w=>w.text()==='下一页')!.attributes('disabled')).toBeDefined()
  await wrapper.findAll('button').find(w=>w.text()==='清除日志筛选')!.trigger('click');await flushPromises()
  expect(wrapper.find('[data-testid="syslog-history-active-filter"]').exists()).toBe(false)
  expect(wrapper.find('[data-testid="export-selected-syslog-messages"]').exists()).toBe(true)
  wrapper.unmount()
})
