// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { apiRequest } from '../../api/client'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import RailHistoryV2View from './RailHistoryV2View.vue'
import GroundArchiveWmeshSwitches from './GroundArchiveWmeshSwitches.vue'
import NativeMrArchiveWorkspace from './NativeMrArchiveWorkspace.vue'
import NativeApConnectionEvidence from './NativeApConnectionEvidence.vue'
import MrReportedSwitchHistory from './MrReportedSwitchHistory.vue'
import GroundNativeMrHistory from '../../components/ground-unattended/GroundNativeMrHistory.vue'
import GroundNativeMrRssi from '../../components/ground-unattended/GroundNativeMrRssi.vue'
import GroundNativeHistoryPlayback from '../../components/ground-unattended/GroundNativeHistoryPlayback.vue'
import NativeVehicleHistoryTimeline from './NativeVehicleHistoryTimeline.vue'
import NativeVehicleQualityHistory from './NativeVehicleQualityHistory.vue'
import V2CollectionHistoryPanel from '../devices/V2CollectionHistoryPanel.vue'

const binding = { siteId: '41', launchId: 'a'.repeat(32) }
const runtime = vi.hoisted(() => ({ binding: undefined as { siteId: string; launchId: string } | undefined, download:vi.fn(async (_request:unknown)=>({status:'saved' as const})), clipboard: vi.fn(async (_text: string) => ({ success: true })), collect: vi.fn(async (_request: unknown) => ({ status: 'observed' as const })), mrApproved: false }))
vi.mock('../../platform/runtime', async original => ({
  ...await original<typeof import('../../platform/runtime')>(), getRuntimeConfig: () => ({ integerPersistentReadOnly: runtime.binding, hostType: runtime.binding ? 'electron' : 'browser',
    v2NativeCollectionScopes: runtime.mrApproved ? [{ operation: 'mr-mesh-link', deviceId: '21', addressId: '23' }] : [],
  }),
  downloadBackendResource:runtime.download,getPlatformRuntimeStatus: () => ({ state: 'ready' }), getPlatformAdapter: () => ({ writeClipboardText: runtime.clipboard, requestV2NativeCollection: runtime.collect }), onPlatformRuntimeStatusChanged: () => () => undefined,
}))
vi.mock('../../api/client', async original => ({ ...await original<typeof import('../../api/client')>(), apiRequest: vi.fn(), getHealth: vi.fn() }))
const api = vi.mocked(apiRequest)
const slots = { template: '<div><slot/></div>' }
afterEach(() => { runtime.binding = undefined; runtime.mrApproved = false; vi.unstubAllGlobals(); setSiteContextMode('legacy'); clearSiteContext(); vi.resetAllMocks() })

it('mounts native MR Channel Busy History only for the exact selected V2 site, launch, device, address, and role', async () => {
  runtime.binding = binding
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId })
  const token = { site_id: 41, launch_id: binding.launchId }
  const device = { device_id: 21, name: 'MR-A', kind: 'mr', retired: false, org_id: null }
  const address = { address_id: 23, role: 'BACKUP', address: '192.0.2.2' }
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/devices?')) return { ...token, items: [device], has_more: false, next_cursor: null }
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) return { ...token, device,
      addresses: { items: [address], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } }
    throw new Error('Unexpected V2 History request ' + path)
  })
  const wrapper = shallowMount(GroundArchiveWmeshSwitches, { props: { nativeMode: true, nativeScope: binding, siteId: '41', mrId: '',
    startTime: '2026-12-22T00:00:00Z', endTime: '2026-12-22T00:01:00Z', historyOnly: true } })
  try {
    await flushPromises()
    const vm = wrapper.vm as unknown as { nativeDevice: string; nativeAddress: string }
    vm.nativeDevice = '21'; await flushPromises()
    vm.nativeAddress = '23'; await flushPromises()
    const history = wrapper.findComponent(V2CollectionHistoryPanel)
    expect(history.exists()).toBe(true)
    expect(history.props()).toMatchObject({ siteId: '41', launchId: binding.launchId, operation: 'MR_CHANNEL_BUSY',
      deviceId: '21', addressId: '23', addressRole: 'BACKUP',
      fixedWindow: { from: '2026-12-22T00:00:00.000Z', before: '2026-12-22T00:01:00.000Z' } })
    await wrapper.setProps({ endTime: '2026-12-22T00:02:30.125Z' })
    expect(history.props('fixedWindow')).toEqual({ from: '2026-12-22T00:00:00.000Z', before: '2026-12-22T00:02:30.125Z' })
    await wrapper.setProps({ historyOnly: false })
    expect(wrapper.findComponent(V2CollectionHistoryPanel).exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it('analyzes only the selected local observed MR task and discards superseded or invalid evidence', async () => {
  runtime.binding = binding
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId })
  const token = { site_id: 41, launch_id: binding.launchId }
  const device = { device_id: 21, name: 'MR-A', kind: 'mr', retired: false, org_id: null }
  const address = { address_id: 23, role: 'BACKUP', address: '192.0.2.2' }
  const startTime = '2026-12-22T00:00:00Z', endTime = '2026-12-22T00:01:00Z'
  const toNs = (time: string) => String(BigInt(Date.parse(time)) * 1000000n)
  const row = { site_id: 41, device_id: 21, address_id: 23, role: 'BACKUP', operation: 'MR_MESH_LINK',
    task_id: 30, session_id: 45, observed_at_ns: toNs('2026-12-22T00:00:20Z'), outcome: 'OBSERVED', fact_count: 1,
    raw_receipt_sha256: 'a'.repeat(64), raw_locator: 'mr_mesh_link/session-45/1.raw' }
  const other = { ...row, task_id: 31, session_id: 46, raw_receipt_sha256: 'b'.repeat(64), raw_locator: 'mr_mesh_link/session-46/1.raw' }
  const raw = { ...row, task_id: 32, outcome: 'RAW_ONLY', fact_count: null }
  const result = (selected: typeof row, receipt = selected.raw_receipt_sha256) => ({
    ...token, device_id: 21, address_id: 23, role: 'BACKUP', operation: 'MR_MESH_LINK', outcome: 'OBSERVED', fact_count: 1,
    evidence: 'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED', command: {
      ...selected, historical_role: 'BACKUP', observed_address: address.address, received_ns: row.observed_at_ns,
      terminal_at_ns: row.observed_at_ns, source_id: 4, generation_id: 5, origin: 'NATIVE_CAPTURE',
      observation_semantics: 'OBSERVATION_ONLY', raw_sha256: 'c'.repeat(64), raw_receipt_sha256: receipt, original_receipt_sha256: receipt,
      observations: [{ ordinal: 1, peer_name: 'peer', peer_mac: '00:11:22:33:44:55', bssid: '00:11:22:33:44:56',
        interface: 'WLAN-Radio1/0/1', reported_link_state: 'ACTIVE', rssi: selected.task_id === 30 ? -73 : -51,
        radio_mode: '802.11ax', reported_online_time: '1s' }],
    },
  })
  let finish!: (response: ReturnType<typeof result>) => void
  let signal: AbortSignal | null | undefined
  let mismatch: 'receipt' | 'time' | undefined
  api.mockImplementation(async (path, options) => {
    if (path.startsWith('/api/v2/integer/catalog/devices?')) return { ...token, items: [device], has_more: false, next_cursor: null }
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) return { ...token, device, addresses: { items: [address], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } }
    if (path.startsWith('/api/v2/integer/history-index/mr-mesh/archive?')) return { ...token, ...row,
      evidence: 'NATIVE_LOCAL_SOURCE_TASKS_INDEXED', from_ns: toNs(startTime), before_ns: toNs(endTime), items: [row, other, raw], next_cursor: null }
    const url = new URL(path, 'http://localhost')
    const selected = url.pathname.endsWith('/31/result') ? other : row
    expect(url.pathname).toBe('/api/v2/integer/history-index/mr-mesh/' + selected.task_id + '/result')
    expect(Object.fromEntries(url.searchParams)).toEqual({ site_id: '41', requested_launch_id: binding.launchId, device_id: '21',
      address_id: '23', role: 'BACKUP', session_id: String(selected.session_id), receipt_sha256: selected.raw_receipt_sha256 })
    if (selected === other) {
      const response = result(other, mismatch === 'receipt' ? 'd'.repeat(64) : undefined)
      if (mismatch === 'time') response.command.received_ns = response.command.terminal_at_ns = toNs(endTime)
      return response
    }
    signal = options?.signal
    return new Promise(resolve => { finish = resolve })
  })
  const wrapper = shallowMount(GroundArchiveWmeshSwitches, {
    props: { nativeMode: true, nativeScope: binding, siteId: '41', mrId: '', startTime, endTime, historyOnly: true },
    global: { stubs: { GroundNativeMrRssi: false } },
  })
  try {
    await flushPromises()
    const vm = wrapper.vm as unknown as { nativeDevice: string; nativeAddress: string }
    vm.nativeDevice = '21'; await flushPromises(); vm.nativeAddress = '23'; await flushPromises()
    await wrapper.get('[data-testid="native-mr-mesh-history"]').trigger('click'); await flushPromises()
    const analyze = () => wrapper.findAll('[data-testid="local-mr-task-rssi"]')
    const points = () => wrapper.findAll('[data-testid="native-mr-rssi-point"]')
    expect(analyze()).toHaveLength(2)
    await wrapper.setProps({ historyOnly: false })
    expect(analyze()).toHaveLength(0)
    await wrapper.setProps({ historyOnly: true })
    expect(api.mock.calls.some(([path]) => path.includes('/result'))).toBe(false)
    await analyze()[0].trigger('click')
    await analyze()[1].trigger('click'); await flushPromises()
    expect(signal?.aborted).toBe(true)
    finish(result(row)); await flushPromises()
    expect(points().map(point => [point.attributes('data-task'), point.attributes('data-rssi')])).toEqual([['31', '-51']])
    for (const invalid of ['receipt', 'time'] as const) {
      mismatch = invalid
      await analyze()[1].trigger('click'); await flushPromises()
      expect(points()).toHaveLength(0)
      expect(wrapper.get('[role="alert"]').text()).toContain('无法核证该任务')
    }
    await analyze()[0].trigger('click')
    vm.nativeAddress = ''; await flushPromises()
    expect(signal?.aborted).toBe(true)
    finish(result(row)); await flushPromises()
    expect(points()).toHaveLength(0)
    vm.nativeAddress = '23'; await flushPromises()
    await wrapper.get('[data-testid="native-mr-mesh-history"]').trigger('click'); await flushPromises()
    await analyze()[0].trigger('click')
    setActiveSiteContext({ site_id: '42', revision: 'e'.repeat(32) }); await flushPromises()
    expect(signal?.aborted).toBe(true)
    finish(result(row)); await flushPromises()
    expect(points()).toHaveLength(0)
    expect(analyze()).toHaveLength(0)
    expect(runtime.download).not.toHaveBeenCalled()
    expect(runtime.collect).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it('connects mature Syslog replay and export to the V2 History tab under the verified site binding', async () => {
  runtime.binding = binding
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId, display_name: 'isolated' })
  api.mockResolvedValue({ site_id: 41, launch_id: binding.launchId, items: [], next_cursor: null, has_more: false })
  const wrapper = shallowMount(RailHistoryV2View, { global: { stubs: { ElTabs: slots, ElTabPane: slots, V2QueryToolbar: false, GroundArchiveWmeshSwitches: false } } })
  try {
    await flushPromises()
    ;(wrapper.vm as unknown as { nativeHistoryTab: string }).nativeHistoryTab = 'syslog'
    await flushPromises()
    const playback = wrapper.findComponent(GroundNativeHistoryPlayback)
    expect(playback.exists()).toBe(true)
    expect(wrapper.html()).toContain('syslogonly="true"')
  } finally { wrapper.unmount() }
})

it('queries vehicle quality History through the Product tab with exact site, launch, and assignment', async () => {
  runtime.binding = binding
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId })
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/rail-base-data?')) return { site_id: '41', launch_id: binding.launchId,
      stations: [], segments: [], homes: [], vehicles: [{ vehicle_id: '71', fleet_code: 'T-071', home_org_id: null, home_name: null }],
      vehicle_assignments: [{ assignment_id: '81', vehicle_id: '71', fleet_code: 'T-071', device_id: '21', device_name: 'MR-21',
        address_id: '23', address: '192.0.2.2', role: 'PRIMARY', effective_from: '2026-12-22T00:00:00.000Z', effective_until: null }],
      vehicle_assignment_schema_enabled: true, mr_addresses: [] }
    if (path.startsWith('/api/v2/integer/history-index/vehicle-assignment?')) {
      const params = new URL(path, 'http://localhost').searchParams
      return { site_id: '41', launch_id: binding.launchId, vehicle_id: '71', assignment_id: '81', kind: 'QUICK_PING',
        received_from: params.get('received_from'), received_before: params.get('received_before'),
        items: [], has_more: false, next_cursor: null }
    }
    throw new Error('Unexpected V2 History request ' + path)
  })
  const wrapper = shallowMount(RailHistoryV2View, {
    global: { stubs: { ElTabs: slots, ElTabPane: slots, V2QueryToolbar: false, GroundArchiveWmeshSwitches: false,
      NativeVehicleQualityHistory: false } },
  })
  try {
    await flushPromises()
    ;(wrapper.vm as unknown as { nativeHistoryTab: string }).nativeHistoryTab = 'vehicle-quality'
    await flushPromises()
    const quality = wrapper.getComponent(NativeVehicleQualityHistory)
    expect(quality.props()).toMatchObject({ siteId: '41', launchId: binding.launchId })
    await quality.get('form').trigger('submit')
    await flushPromises()
    const request = api.mock.calls.find(([path]) => path.startsWith('/api/v2/integer/history-index/vehicle-assignment?'))
    expect(request).toBeDefined()
    const params = new URL(request![0], 'http://localhost').searchParams
    expect(Object.fromEntries(params)).toMatchObject({ site_id: '41', requested_launch_id: binding.launchId,
      vehicle_id: '71', assignment_id: '81', kind: 'QUICK_PING', limit: '32' })
    expect(Date.parse(params.get('received_before')!) - Date.parse(params.get('received_from')!)).toBe(86_400_000)
    expect(quality.text()).toContain('第 1 页 · 本页核验证据 0 条')
    expect(api.mock.calls.every(([path]) => !path.startsWith('/api/rail-transit/ground-unattended/history/vehicle-quality'))).toBe(true)
  } finally { wrapper.unmount() }
})

it('mounts Native Vehicle History under the verified V2 site and launch binding', async () => {
  runtime.binding = binding
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId })
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/rail-base-data?')) return {
      site_id: '41', launch_id: binding.launchId, stations: [], segments: [], homes: [],
      vehicles: [{ vehicle_id: '71', fleet_code: 'T-071', home_org_id: null, home_name: null }],
      vehicle_assignments: [{ assignment_id: '81', vehicle_id: '71', fleet_code: 'T-071', device_id: '21',
        device_name: 'MR-21', address_id: '23', address: '192.0.2.2', role: 'PRIMARY',
        effective_from: '2026-12-22T00:00:00.000Z', effective_until: null }],
      vehicle_assignment_schema_enabled: true, mr_addresses: [],
    }
    return { site_id: '41', launch_id: binding.launchId, vehicle_id: '71', assignment_id: '81', kind: 'QUICK_PING',
      received_from: '2026-12-22T00:00:00.000Z', received_before: '2026-12-23T00:00:00.000Z',
      items: [], has_more: false, next_cursor: null }
  })
  const wrapper = shallowMount(RailHistoryV2View, {
    global: { stubs: { ElTabs: slots, ElTabPane: slots, V2QueryToolbar: false, GroundArchiveWmeshSwitches: false } },
  })
  try {
    await flushPromises()
    ;(wrapper.vm as unknown as { nativeHistoryTab: string }).nativeHistoryTab = 'vehicle-history'
    await flushPromises()
    expect(wrapper.findAllComponents(NativeVehicleHistoryTimeline)).toHaveLength(1)
    expect(wrapper.findAllComponents({ name: 'NativeVehicleHistory' })).toHaveLength(0)
  } finally { wrapper.unmount() }
})

it.each(['outside-window', 'out-of-order'] as const)('refuses imported MR history rows that are %s', async invalidPage => {
  runtime.binding = binding; setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId })
  const token = { site_id: 41, launch_id: binding.launchId }
  const device = { device_id: 21, name: 'MR-A', kind: 'mr', org_id: null, retired: false }
  const address = { address_id: 23, role: 'BACKUP', address: '192.0.2.2' }
  const from = BigInt(Date.parse('2026-12-22T00:00:00Z')) * 1000000n
  const to = BigInt(Date.parse('2026-12-22T00:01:00Z')) * 1000000n
  const makeRow = (taskId: string, observedAt: bigint) => ({ task_id: taskId, session_id: '4', site_id: '41',
    operation: 'MR_MESH_LINK', source_id: '2', generation_id: '1', device_id: '21', address_id: '23', role: 'BACKUP',
    observed_at_ns: String(observedAt), outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: 'a'.repeat(64),
    raw_locator: 'machine-transfer/abcdef0123456789-1.raw' })
  const first = makeRow('101', from + 10n)
  const second = invalidPage === 'outside-window' ? makeRow('102', to) : makeRow('99', from + 5n)
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/devices?')) return { ...token, items: [device], has_more: false, next_cursor: null }
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) return { ...token, device, controller_id: null,
      addresses: { items: [address], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } }
    expect(path).toContain('/api/v2/integer/history-index/mr-mesh-return?')
    return { ...token, operation: 'MR_MESH_LINK', device_id: '21', address_id: '23', role: 'BACKUP',
      evidence: 'MACHINE_RETURN_RECONCILED', items: [first, second], next_cursor: null }
  })
  const wrapper = shallowMount(GroundArchiveWmeshSwitches, { props: { nativeMode: true, nativeScope: binding, siteId: '41',
    mrId: '', startTime: '2026-12-22T00:00:00Z', endTime: '2026-12-22T00:01:00Z' } })
  try {
    await flushPromises()
    const vm = wrapper.vm as unknown as { nativeDevice: string; nativeAddress: string }
    vm.nativeDevice = '21'; await flushPromises(); vm.nativeAddress = '23'; await flushPromises()
    await wrapper.get('[data-testid="imported-mr-mesh-history"]').trigger('click'); await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('当前局点历史不可读')
    expect(wrapper.find('[data-testid="native-mr-mesh-history-evidence"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="native-mr-mesh-raw"]').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it('connects existing mature archive evidence inside the original product workspace with no legacy API calls', async () => {
  runtime.binding = binding
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId, display_name: 'isolated' })
  api.mockResolvedValue({ site_id: 41, launch_id: binding.launchId, items: [{ device_id: 2, name: 'MR-A', kind: 'mr', retired: false, org_id: null }], next_cursor: null, has_more: false })
  const wrapper = shallowMount(RailHistoryV2View, { global: { stubs: { ElTabs: slots, ElTabPane: slots, V2QueryToolbar: false, GroundArchiveWmeshSwitches: false } } })
  try {
    await flushPromises()
    expect(wrapper.findComponent(GroundArchiveWmeshSwitches).props('nativeScope')).toEqual(binding)
    expect(api).toHaveBeenCalledTimes(1)
    expect(api.mock.calls[0]?.[0]).toMatch(/^\/api\/v2\/integer\/catalog\/devices\?/)
    setActiveSiteContext({ site_id: '42', revision: 'c'.repeat(32), display_name: 'other' })
    await flushPromises()
    expect(wrapper.findComponent(GroundArchiveWmeshSwitches).props('nativeScope')).toBeUndefined()
    expect(api).toHaveBeenCalledTimes(1)
  } finally { wrapper.unmount() }
})

it('opens the mature MR archive History tab through the same read-only native workspace and does not mount hidden or legacy consumers',async()=>{
  runtime.binding=binding; setSiteContextMode('v2-product')
  setActiveSiteContext({site_id:'41',revision:binding.launchId})
  api.mockResolvedValue({site_id:41,launch_id:binding.launchId,items:[{device_id:21,name:'MR-A',kind:'mr',retired:false,org_id:null}],next_cursor:null,has_more:false})
  const tabs={props:['modelValue'],emits:['update:modelValue'],template:`<div>
    <button data-testid="native-archive-tab" @click="$emit('update:modelValue','mr-archive')">归档</button>
    <button data-testid="native-ground-tab" @click="$emit('update:modelValue','ground')">地面</button><slot/></div>`}
  const panel={props:['name','disabled'],template:'<section :data-history-tab="name" :data-tab-disabled="String(disabled)"><slot/></section>'}
  const wrapper=shallowMount(RailHistoryV2View,{global:{stubs:{ElTabs:tabs,ElTabPane:panel,V2QueryToolbar:false,NativeMrArchiveWorkspace:false,GroundArchiveWmeshSwitches:false,ElDatePicker:true,GroundNativeMrHistory:true}}})
  try{
    await flushPromises()
    expect(wrapper.get('[data-history-tab="mr-archive"]').attributes('data-tab-disabled')).toBe('false')
    for(const tab of ['mesh','online-mr'])expect(wrapper.get(`[data-history-tab="${tab}"]`).attributes('data-tab-disabled')).toBe('true')
    expect(wrapper.get('[data-history-tab="syslog"]').attributes('data-tab-disabled')).toBe('false')
    expect(wrapper.findComponent(NativeMrArchiveWorkspace).exists()).toBe(false)
    expect(wrapper.findAllComponents(GroundArchiveWmeshSwitches)).toHaveLength(1)
    await wrapper.get('[data-testid="native-archive-tab"]').trigger('click');await flushPromises()
    const archive=wrapper.getComponent(NativeMrArchiveWorkspace)
    const evidence=archive.getComponent(GroundArchiveWmeshSwitches)
    expect(wrapper.findAllComponents(GroundArchiveWmeshSwitches)).toHaveLength(1)
    expect(evidence.props()).toMatchObject({nativeScope:binding,historyOnly:true,nativeMode:true,siteId:'41'})
    expect(evidence.find('[data-testid="native-mr-mesh-collect"]').exists()).toBe(false)
    expect(runtime.collect).not.toHaveBeenCalled()
    expect(api.mock.calls.every(call=>call[0].startsWith('/api/v2/integer/catalog/devices?'))).toBe(true)
    const beforeSwitch=api.mock.calls.length
    setActiveSiteContext({site_id:'42',revision:'c'.repeat(32)});await flushPromises()
    expect(archive.findComponent(GroundArchiveWmeshSwitches).exists()).toBe(false)
    expect(archive.text()).toContain('当前正式 V2 局点读回尚未就绪')
    expect(api).toHaveBeenCalledTimes(beforeSwitch)
    await wrapper.get('[data-testid="native-ground-tab"]').trigger('click');await flushPromises()
    expect(wrapper.findComponent(NativeMrArchiveWorkspace).exists()).toBe(false)
    expect(wrapper.getComponent(GroundArchiveWmeshSwitches).props('nativeScope')).toBeUndefined()
  }finally{wrapper.unmount()}
})

it('uses the selected backup management address and reads an approved native Syslog segment through the original evidence panel', async () => {
  runtime.binding = binding; setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId })
  const token = { site_id: 41, launch_id: binding.launchId }
  const scope = { ...token, capture_launch_id: 'b'.repeat(32), run_id: 5, session_id: 6, raw_stream_id: 7, segment_id: 8 }
  const device = { device_id: 21, name: 'MR-A', kind: 'mr', org_id: null, retired: false }
  const address = { address_id: 23, role: 'BACKUP', address: '192.0.2.2' }
  const receiveTime = String(BigInt(Date.parse('2026-12-22T00:00:10Z')) * 1_000_000n)
  const fact = { sequence: 1, received_ns: receiveTime, transport: 'TCP', source_ip: address.address, source_port: 514,
    device_id: 21, address_id: 23, mapping_state: 'MAPPED', parse_state: 'PARSED', format: 'rfc3164', priority: 13,
    message: 'original switch', reported_time_text: 'Dec 21 22:30:01', device_time_with_offset: null,
    radio_event: { family: 'WMESH', event_type: 'MESH_ACTIVELINK_SWITCH', state: 'PARTIAL', previous_peer_mac: '0200-0000-0001', peer_mac: '0200-0000-0002', previous_peer_radio_mac: '0200-0000-00a1', peer_radio_mac: '0200-0000-00a2' } }
  api.mockImplementation(async path => {
    expect(path).toMatch(/^\/api\/v2\/integer\//)
    if (path.startsWith('/api/v2/integer/catalog/devices?')) return { ...token, items: [device], has_more: false, next_cursor: null }
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) return { ...token, device, controller_id: null, addresses: { items: [address], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } }
    if (path.startsWith('/api/v2/integer/syslog/history/scope?')) return scope
    expect(path).toMatch(/\/api\/v2\/integer\/syslog\/history\?/)
    expect(new URL(path, 'http://localhost').searchParams.get('segment_id')).toBe('8')
    return { ...scope, items: [fact, { ...fact, sequence: 2, address_id: 24, source_ip: '192.0.2.1' }, { ...fact, sequence: 3, radio_event: null, message: 'MR reboot message' }, { ...fact, sequence: 4, radio_event: null, received_ns: String(BigInt(receiveTime) + 987654321n), message: 'MR reboot complete' }, { ...fact, sequence: 5, radio_event: { family: 'IFNET', event_type: 'IFNET_PHY_UPDOWN', state: 'PARSED', interface_type: 'RADIO', interface_name: 'WLAN-Radio1/0/1', physical_state: 'DOWN' }, message: 'Physical state on WLAN-Radio1/0/1 changed to down' }, { ...fact, sequence: 6, received_ns: String(BigInt(receiveTime) - 1n), radio_event: { family: 'WMESH', event_type: 'MESH_LINKUP', state: 'PARSED', peer_mac: '0200-0000-0001' }, message: 'link established' }, { ...fact, sequence: 7, received_ns: String(BigInt(receiveTime) + 1n), radio_event: { family: 'WMESH', event_type: 'MESH_LINKDOWN', state: 'PARSED', peer_mac: '0200-0000-0001' }, message: 'link disconnected' }], has_more: false, next_cursor: null }
  })
  const wrapper = shallowMount(GroundArchiveWmeshSwitches, { props: { nativeMode: true, nativeScope: binding, siteId: '41', mrId: '', startTime: '2026-12-22T00:00:00Z', endTime: '2026-12-22T00:01:00Z' } })
  try {
    await flushPromises()
    const vm = wrapper.vm as unknown as { nativeDevice: string; nativeAddress: string; eventType: string; nativeKeyword: string; nativeMac: string; nativeMacField: string; readNativeSwitches: () => Promise<void>; copyNativeEvidence: () => Promise<void> }
    vm.nativeDevice = '21'; await flushPromises(); vm.nativeAddress = '23'; await flushPromises()
    await wrapper.get('[data-testid="native-wmesh-read"]').trigger('click'); await flushPromises()
    expect(wrapper.findAll('details')).toHaveLength(1)
    expect(wrapper.get('details').text()).toContain('备用管理地址 192.0.2.2')
    expect(wrapper.get('details').text()).toContain('Dec 21 22:30:01')
    expect(wrapper.get('details').text()).toContain('original switch')
    expect(wrapper.get('details').text()).not.toContain('192.0.2.1')
    await wrapper.get('[data-testid="native-wmesh-copy"]').trigger('click')
    await flushPromises()
    expect(runtime.clipboard).toHaveBeenCalledWith(expect.stringContaining('"MR-A","备用","192.0.2.2","2026-12-22T00:00:10.000000000Z"'))
    expect(runtime.clipboard.mock.calls[0]?.[0]).not.toContain('192.0.2.1')
    expect(wrapper.text()).toContain('已复制当前匹配记录')
    vm.eventType = 'MR_LOG'; vm.nativeKeyword = 'reboot'
    await flushPromises()
    expect(wrapper.find('details').exists()).toBe(false)
    await wrapper.get('[data-testid="native-wmesh-read"]').trigger('click'); await flushPromises()
    expect(wrapper.findAll('details')).toHaveLength(2)
    expect(wrapper.get('details').text()).toContain('MR reboot message')
    expect(wrapper.get('details').text()).toContain('rfc3164 / PARSED')
    expect(wrapper.get('details').text()).not.toContain('original switch')
    const selectedRow = wrapper.findAll('details')[1]!
    expect(selectedRow.text()).toContain('2026-12-22T00:00:10.987654321Z')
    expect(selectedRow.text()).toContain('来源端口：514')
    expect(selectedRow.text()).toContain('当前许可只读经验证的 History 事实')
    await selectedRow.get('[data-testid="native-wmesh-copy-row"]').trigger('click')
    await flushPromises()
    expect(runtime.clipboard.mock.calls[1]?.[0]).toContain('MR reboot complete')
    expect(runtime.clipboard.mock.calls[1]?.[0]).toContain('"TCP","514"')
    expect(runtime.clipboard.mock.calls[1]?.[0]).not.toContain('MR reboot message')
    expect(runtime.clipboard.mock.calls[1]?.[0]).not.toContain('192.0.2.1')
    expect(wrapper.text()).toContain('已复制当前单条日志记录')
    vm.eventType = 'IFNET_PHY_UPDOWN'; vm.nativeKeyword = ''
    await flushPromises()
    expect(wrapper.find('details').exists()).toBe(false)
    await wrapper.get('[data-testid="native-wmesh-read"]').trigger('click'); await flushPromises()
    expect(wrapper.findAll('details')).toHaveLength(1)
    expect(wrapper.get('details').text()).toContain('Physical state on WLAN-Radio1/0/1 changed to down')
    expect(wrapper.text()).toContain('MR 接口物理状态证据')
    expect(wrapper.text()).not.toContain('MR reboot message')
    vm.eventType = 'WMESH_ALL'; vm.nativeMac = '02:00:00:00:00:01'; vm.nativeMacField = 'PEER'
    await flushPromises()
    expect(wrapper.find('details').exists()).toBe(false)
    await wrapper.get('[data-testid="native-wmesh-read"]').trigger('click'); await flushPromises()
    const combined = wrapper.findAll('details')
    expect(combined).toHaveLength(3)
    expect(combined[0]?.text()).toContain('link established')
    expect(combined[1]?.text()).toContain('original switch')
    expect(combined[2]?.text()).toContain('link disconnected')
    vm.nativeMac = '0200-0000-00a1'; vm.nativeMacField = 'RADIO'; await flushPromises()
    await wrapper.get('[data-testid="native-wmesh-read"]').trigger('click'); await flushPromises()
    expect(wrapper.findAll('details')).toHaveLength(1)
    expect(wrapper.get('details').text()).toContain('original switch')
    vm.nativeMac = '0200'; await flushPromises()
    expect(wrapper.get('button[type="button"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('details').exists()).toBe(false)
    await wrapper.setProps({ nativeScope: undefined }); await flushPromises()
    await vm.copyNativeEvidence()
    expect(runtime.clipboard).toHaveBeenCalledTimes(2)
    expect(wrapper.find('details').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it('reads the approved local MR index and exact Raw route without changing WMESH facts', async () => {
  runtime.binding = binding; setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId })
  const token = { site_id: 41, launch_id: binding.launchId }
  const device = { device_id: 21, name: 'MR-A', kind: 'mr', org_id: null, retired: false }
  const address = { address_id: 23, role: 'BACKUP', address: '192.0.2.2' }
  const historyItem = {
    task_id: '9007199254740993', session_id: '9007199254740994', site_id: 41, operation: 'MR_MESH_LINK',
    source_id: '9007199254740995', generation_id: '9007199254740996', device_id: 21, address_id: 23, role: 'BACKUP',
    observed_at_ns: String(BigInt(Date.parse('2026-12-22T00:00:30Z'))*1000000n), outcome: 'OBSERVED', fact_count: 2,
    raw_receipt_sha256: 'a'.repeat(64), raw_file_id: '9007199254740997', receipt_file_id: '9007199254740998', raw_locator: 'mr_mesh_link/session-9007199254740994/1.raw',
  }
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/devices?')) return { ...token, items: [device], has_more: false, next_cursor: null }
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) return { ...token, device, controller_id: null, addresses: { items: [address], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } }
    expect(path).toMatch(/^\/api\/v2\/integer\/history-index\/mr-mesh\/archive\?/)
    const query = new URL(path, 'http://localhost').searchParams
    expect(Object.fromEntries(query)).toMatchObject({ site_id: '41', requested_launch_id: binding.launchId, role: 'BACKUP', device_id: '21', address_id: '23', limit: '50', from_ns:String(BigInt(Date.parse('2026-12-22T00:00:00Z'))*1000000n),before_ns:String(BigInt(Date.parse('2026-12-22T00:02:00Z'))*1000000n) })
    return { ...token, operation: 'MR_MESH_LINK', device_id: 21, address_id: 23, role:'BACKUP', from_ns:query.get('from_ns'),before_ns:query.get('before_ns'),evidence: 'NATIVE_LOCAL_SOURCE_TASKS_INDEXED', items: [historyItem], next_cursor:null }
  })
  const wrapper = shallowMount(GroundArchiveWmeshSwitches, { props: { nativeMode: true, nativeScope: binding, siteId: '41', mrId: '', startTime: '2026-12-22T00:00:00Z', endTime: '2026-12-22T00:01:00Z' } })
  try {
    await flushPromises()
    const vm = wrapper.vm as unknown as { nativeDevice: string; nativeAddress: string }
    vm.nativeDevice = '21'; await flushPromises(); vm.nativeAddress = '23'; await flushPromises()
    expect(wrapper.find('[data-testid="native-mr-mesh-collect"]').exists()).toBe(false)
    runtime.mrApproved = true
    // Re-render with a different displayed history window, then return to the same exact approved address.
    await wrapper.setProps({ endTime: '2026-12-22T00:02:00Z' }); await flushPromises()
    runtime.collect.mockResolvedValue({ status: 'observed' })
    await wrapper.get('[data-testid="native-mr-mesh-collect"]').trigger('click'); await flushPromises()
    expect(runtime.collect).toHaveBeenCalledWith({ operation: 'mr-mesh-link', deviceId: '21', addressId: '23' })
    expect(wrapper.text()).toContain('MR Mesh-Link 采集事实已确认')
    expect(wrapper.text()).toContain('任务 9007199254740993')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-source"]').text()).toContain('打开时校验原始响应')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain('Task ID：9007199254740993')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain('Session ID：9007199254740994')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain('Facts：2')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain(`Raw receipt SHA-256：${historyItem.raw_receipt_sha256}`)
    expect(wrapper.text()).toContain('MR Mesh-Link 历史索引')
    const rawPrefix = 'verified mr mesh raw\n'
    const rawPayload = rawPrefix.padEnd(64 * 1024 - 1, '.') + '终'
    const rawSha=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(rawPayload))),x=>x.toString(16).padStart(2,'0')).join('')
    const rawFetch = vi.fn(async (_input: RequestInfo | URL) => new Response(rawPayload, { status: 200, headers: {
      'cache-control': 'no-store', 'x-netconsole-raw-receipt-sha256': historyItem.raw_receipt_sha256,
      'x-netconsole-raw-payload-sha256': rawSha,
    } }))
    vi.stubGlobal('fetch', rawFetch)
    await wrapper.get('[data-testid="native-mr-mesh-raw"]').trigger('click'); await flushPromises()
    const exactRaw=new URL(String(rawFetch.mock.calls[0]?.[0]),'http://localhost')
    expect(exactRaw.pathname).toBe('/api/v2/integer/history-index/mr-mesh/9007199254740993/result/raw')
    expect(Object.fromEntries(exactRaw.searchParams)).toMatchObject({device_id:'21',address_id:'23',role:'BACKUP',session_id:historyItem.session_id,receipt_sha256:historyItem.raw_receipt_sha256})
    await vi.waitFor(() => expect(wrapper.text()).toContain('SHA-256 已验证'))
    expect(wrapper.text()).toContain('verified mr mesh raw')
    expect(wrapper.get('.raw-output').text().slice(64 * 1024 - 1)).toBe('\n【仅显示前64 KiB，完整原始响应已核证】')
    const save='[data-testid="local-mr-mesh-raw-save"]'
    runtime.download.mockResolvedValueOnce({status:'saved'})
    await wrapper.get(save).trigger('click');await flushPromises()
    expect(runtime.download).toHaveBeenLastCalledWith({apiPath:'/api/v2/integer/history-index/mr-mesh/9007199254740993/result/raw',
      query:{site_id:'41',requested_launch_id:binding.launchId,device_id:'21',address_id:'23',role:'BACKUP',session_id:'9007199254740994',receipt_sha256:historyItem.raw_receipt_sha256},
      suggestedName:'NetConsole-V2-MR-Mesh-21-9007199254740993.raw',filters:[{name:'原始命令响应',extensions:['raw']}]})
    expect(wrapper.get('[data-testid="local-mr-raw-save-status"]').text()).toContain('完整原始响应已保存')
    let finishSave!:(value:{status:'saved'})=>void
    runtime.download.mockImplementationOnce(()=>new Promise(resolve=>{finishSave=resolve}))
    await wrapper.get(save).trigger('click');await flushPromises()
    await wrapper.setProps({endTime:'2026-12-22T00:03:00Z'});await flushPromises()
    finishSave({status:'saved'});await flushPromises()
    expect(wrapper.find(save).exists()).toBe(false)
    expect(wrapper.find('[data-testid="local-mr-raw-save-status"]').exists()).toBe(false)

  } finally { wrapper.unmount() }
})

it('refuses to display MR Mesh-Link Raw when authenticated payload digest does not match', async () => {
  runtime.binding = binding; setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId })
  const token = { site_id: 41, launch_id: binding.launchId }
  const device = { device_id: 21, name: 'MR-A', kind: 'mr', org_id: null, retired: false }
  const address = { address_id: 23, role: 'PRIMARY', address: '192.0.2.1' }
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/devices?')) return { ...token, items: [device], has_more: false, next_cursor: null }
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) return { ...token, device, controller_id: null, addresses: { items: [address], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } }
    const query=new URL(path,'http://localhost').searchParams
    return { ...token, operation: 'MR_MESH_LINK', device_id: 21, address_id: 23, role:'PRIMARY', from_ns:query.get('from_ns'),before_ns:query.get('before_ns'),evidence: 'NATIVE_LOCAL_SOURCE_TASKS_INDEXED', next_cursor:null, items: [{
      task_id: '9007199254740993', session_id: '9007199254740994', site_id: 41, operation: 'MR_MESH_LINK',
      source_id: '9007199254740995', generation_id: '9007199254740996', device_id: 21, address_id: 23, role: 'PRIMARY',
      observed_at_ns: String(BigInt(Date.parse('2026-12-22T00:00:30Z'))*1000000n), outcome: 'OBSERVED', fact_count: 1,
      raw_receipt_sha256: 'a'.repeat(64), raw_file_id: '9007199254740997', receipt_file_id: '9007199254740998', raw_locator: 'mr_mesh_link/session-9007199254740994/1.raw',
    }] }
  })
  const wrapper = shallowMount(GroundArchiveWmeshSwitches, { props: { nativeMode: true, nativeScope: binding, siteId: '41', mrId: '', startTime: '2026-12-22T00:00:00Z', endTime: '2026-12-22T00:01:00Z' } })
  try {
    await flushPromises()
    const vm = wrapper.vm as unknown as { nativeDevice: string; nativeAddress: string }
    vm.nativeDevice = '21'; await flushPromises(); vm.nativeAddress = '23'; await flushPromises()
    await wrapper.get('[data-testid="native-mr-mesh-history"]').trigger('click'); await flushPromises()
    const rawFetch = vi.fn(async (_input: RequestInfo | URL) => new Response('tampered mr mesh raw', { status: 200, headers: {
      'cache-control': 'no-store', 'x-netconsole-raw-receipt-sha256': 'a'.repeat(64),
      'x-netconsole-raw-payload-sha256': '58cbf88e24c2a314a45dd2fe5e730496420c90c33fed00c6d8458c2026817161',
    } }))
    vi.stubGlobal('fetch', rawFetch)
    await wrapper.get('[data-testid="native-mr-mesh-raw"]').trigger('click'); await flushPromises()
    await vi.waitFor(() => expect(wrapper.text()).toContain('SHA-256 校验不匹配'))
    expect(wrapper.text()).not.toContain('tampered mr mesh raw')
  } finally { wrapper.unmount() }
})

it('pages equal-time local MR tasks and preserves verified evidence when the next page fails', async () => {
  runtime.binding = binding; setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId })
  const token={site_id:41,launch_id:binding.launchId}
  const device={device_id:21,name:'MR-A',kind:'mr',org_id:null,retired:false}
  const address={address_id:23,role:'BACKUP',address:'192.0.2.2'}
  const from=String(BigInt(Date.parse('2026-12-22T00:00:00Z'))*1000000n)
  const before=String(BigInt(Date.parse('2026-12-22T00:01:00Z'))*1000000n)
  const ns=String(BigInt(from)+1n),first=9007199254740993n
  const rows=Array.from({length:52},(_,i)=>({task_id:String(first+BigInt(i)),session_id:String(first+101n+BigInt(i)),site_id:41,operation:'MR_MESH_LINK',
    source_id:'2',generation_id:'1',device_id:21,address_id:23,role:'BACKUP',observed_at_ns:ns,outcome:i===50?'RAW_ONLY':'OBSERVED',
    fact_count:i===50?null:2,raw_receipt_sha256:'a'.repeat(64),raw_file_id:'c'.repeat(32),receipt_file_id:'d'.repeat(32),raw_locator:`mr_mesh_link/session-${first+101n+BigInt(i)}/1.raw`}))
  const rawText='exact first-page MR Raw response'
  const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(rawText))
  const payloadSha=Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,'0')).join('')
  const rawFetch=vi.fn(async (path: string) => {
    const url=new URL(path,'http://localhost')
    expect(url.pathname).toBe('/api/v2/integer/history-index/mr-mesh/'+rows[0].task_id+'/result/raw')
    expect(url.searchParams.get('session_id')).toBe(rows[0].session_id)
    return new Response(rawText,{headers:{'cache-control':'no-store','x-netconsole-raw-receipt-sha256':rows[0].raw_receipt_sha256,
      'x-netconsole-raw-payload-sha256':payloadSha}})
  })
  vi.stubGlobal('fetch',rawFetch)
  let pending=false,failNext=false,finish!:()=>void,oldSignal:AbortSignal|undefined
  api.mockImplementation(async (path,options) => {
    if(path.startsWith('/api/v2/integer/catalog/devices?'))return {...token,items:[device],has_more:false,next_cursor:null}
    if(path.startsWith('/api/v2/integer/catalog/devices/21?'))return {...token,device,controller_id:null,addresses:{items:[address],has_more:false,next_cursor:null},ports:{items:[],has_more:false,next_cursor:null}}
    const url=new URL(path,'http://localhost'),q=url.searchParams
    if(url.pathname.endsWith('/'+rows[0].task_id+'/result')){
      const row=rows[0]
      return {...row,...token,evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',command:{
        ...row,source_id:2,generation_id:1,historical_role:'BACKUP',observed_address:address.address,received_ns:ns,terminal_at_ns:ns,
        origin:'NATIVE_CAPTURE',observation_semantics:'OBSERVATION_ONLY',raw_sha256:payloadSha,
        original_receipt_sha256:row.raw_receipt_sha256,observations:[1,2].map(ordinal=>({ordinal,peer_name:'AP fixture',
          peer_mac:'00:11:22:33:44:55',bssid:'00:11:22:33:44:56',interface:'WLAN-MeshLink24',reported_link_state:'Active',
          rssi:-51,radio_mode:'ax',reported_online_time:'1s'})),
      }}
    }
    expect(q.get('before_ns')).toBe(before)
    expect(q.get('limit')).toBe('50')
    const after=q.get('after_task_id')
    expect(q.get('from_ns')).toBe(from)
    expect(q.get('after_ns')).toBe(after?ns:null)
    if(after)expect(after).toBe(rows[49].task_id)
    const response={...token,operation:'MR_MESH_LINK',device_id:21,address_id:23,role:'BACKUP',from_ns:from,before_ns:before,evidence:'NATIVE_LOCAL_SOURCE_TASKS_INDEXED',
      items:rows.filter(row=>!after||BigInt(row.task_id)>BigInt(after)).slice(0,50),next_cursor:after?null:{task_id:rows[49].task_id,observed_at_ns:ns}}
    if(pending){
      oldSignal=options?.signal??undefined
      await new Promise<void>(resolve=>{finish=resolve})
    }
    if(after&&failNext)throw Error('Fixture local MR page unavailable')
    return response
  })
  const wrapper=shallowMount(GroundArchiveWmeshSwitches,{props:{nativeMode:true,nativeScope:binding,siteId:'41',mrId:'',
    startTime:'2026-12-22T00:00:00Z',endTime:'2026-12-22T00:01:00Z',historyOnly:true},global:{stubs:{GroundNativeMrRssi:false}}})
  try{
    await flushPromises()
    const vm=wrapper.vm as unknown as {nativeDevice:string;nativeAddress:string}
    vm.nativeDevice='21';await flushPromises();vm.nativeAddress='23';await flushPromises()
    await wrapper.get('[data-testid="native-mr-mesh-history"]').trigger('click');await flushPromises()
    const evidence='[data-testid="native-mr-mesh-history-evidence"]'
    expect(wrapper.findAll(evidence)).toHaveLength(50)
    expect(wrapper.get('[data-testid="local-mr-mesh-page"]').text()).toContain('第 1 页')
    expect(wrapper.findAll(evidence).at(-1)?.text()).toContain(rows[49].task_id)
    const raw='[data-testid="native-mr-mesh-raw"]',save='[data-testid="local-mr-mesh-raw-save"]'
    const analyze='[data-testid="local-mr-task-rssi"]',points='[data-testid="native-mr-rssi-point"]'
    const saveStatus='[data-testid="local-mr-raw-save-status"]'
    await wrapper.findAll(raw)[0].trigger('click');await vi.waitFor(()=>expect(wrapper.get('pre.raw-output').text()).toBe(rawText))
    await wrapper.findAll(analyze)[0].trigger('click');await flushPromises()
    expect(wrapper.findAll(points)).toHaveLength(2)
    runtime.download.mockResolvedValueOnce({status:'saved'})
    await wrapper.findAll(save)[0].trigger('click');await flushPromises()
    expect(wrapper.get(saveStatus).text()).toContain('已保存')

    pending=true;failNext=true
    await wrapper.get('[data-testid="local-mr-mesh-next"]').trigger('click');await flushPromises()
    const requests=api.mock.calls.length
    for(const action of [raw,save,analyze]){
      const anotherRow=wrapper.findAll(action)[1]
      expect(anotherRow.attributes('disabled')).toBeDefined()
      await anotherRow.trigger('click')
    }
    expect(rawFetch).toHaveBeenCalledOnce()
    expect(runtime.download).toHaveBeenCalledOnce()
    expect(api.mock.calls).toHaveLength(requests)
    pending=false;finish();await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('Fixture local MR page unavailable')
    expect(wrapper.get('[data-testid="local-mr-mesh-page"]').text()).toContain('第 1 页')
    expect(wrapper.find('pre.raw-output').exists()).toBe(true)
    expect(wrapper.get('pre.raw-output').text()).toBe(rawText)
    expect(wrapper.findAll(points)).toHaveLength(2)
    expect(wrapper.get(saveStatus).text()).toContain('已保存')
    expect(wrapper.findAll(save)[1].attributes('disabled')).toBeUndefined()

    failNext=false
    await wrapper.get('[data-testid="local-mr-mesh-next"]').trigger('click');await flushPromises()
    expect(wrapper.find('pre.raw-output').exists()).toBe(false)
    expect(wrapper.findAll(points)).toHaveLength(0)
    expect(wrapper.find(saveStatus).exists()).toBe(false)
    expect(wrapper.findAll(evidence)).toHaveLength(2)
    expect(wrapper.findAll(evidence)[0].text()).toContain(rows[50].task_id)
    expect(wrapper.findAll(evidence)[0].text()).toContain('未生成')
    expect(wrapper.findAll(evidence)[1].text()).toContain(rows[51].task_id)
    expect(wrapper.findAll('[data-testid="local-mr-mesh-raw-save"]')).toHaveLength(2)
    runtime.download.mockResolvedValueOnce({status:'saved'})
    await wrapper.findAll('[data-testid="local-mr-mesh-raw-save"]')[0].trigger('click');await flushPromises()
    expect(runtime.download).toHaveBeenLastCalledWith(expect.objectContaining({
      apiPath:'/api/v2/integer/history-index/mr-mesh/'+rows[50].task_id+'/result/raw',
      query:expect.objectContaining({session_id:rows[50].session_id,receipt_sha256:rows[50].raw_receipt_sha256,role:'BACKUP'})}))

    expect(wrapper.get('[data-testid="local-mr-mesh-next"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-testid="local-mr-mesh-previous"]').trigger('click');await flushPromises()
    expect(wrapper.findAll(evidence)).toHaveLength(50)
    await wrapper.findAll(raw)[0].trigger('click');await vi.waitFor(()=>expect(wrapper.get('pre.raw-output').text()).toBe(rawText))
    pending=true
    await wrapper.get('[data-testid="local-mr-mesh-next"]').trigger('click');await flushPromises()
    await wrapper.setProps({endTime:'2026-12-22T00:02:00Z'});await flushPromises()
    expect(oldSignal?.aborted).toBe(true)
    expect(wrapper.find('pre.raw-output').exists()).toBe(false)
    finish();await flushPromises()
    expect(wrapper.findAll(evidence)).toHaveLength(0)
    expect(wrapper.findAll(save)).toHaveLength(0)
  }finally{wrapper.unmount()}
})

it('reads paged peer MR history and verified Raw independently of WMESH filters', async () => {
  runtime.binding = binding; setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId })
  const token = { site_id: 41, launch_id: binding.launchId }
  const device = { device_id: 21, name: 'MR-A', kind: 'mr', org_id: null, retired: false }
  const address = { address_id: 23, role: 'BACKUP', address: '192.0.2.2' }
  const row = {task_id:'9007199254740993',session_id:'4',site_id:'41',operation:'MR_MESH_LINK',source_id:'2',generation_id:'1',
    device_id:'21',address_id:'23',role:'BACKUP',observed_at_ns:String(BigInt(Date.parse('2026-12-22T00:00:30Z'))*1000000n),outcome:'OBSERVED',fact_count:2,
    raw_receipt_sha256:'a'.repeat(64),raw_locator:'machine-transfer/abcdef0123456789-1.raw'}
  const cursor={observed_at_ns:row.observed_at_ns,task_id:row.task_id}
  const nextRow={...row,task_id:'9007199254740999',observed_at_ns:String(BigInt(row.observed_at_ns)+100n)}
  const continuations:string[]=[]
  let wrongRole=false
  const firstPageOther={...row,task_id:'9007199254740991',observed_at_ns:String(BigInt(row.observed_at_ns)-100n)}
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/devices?')) return { ...token, items: [device], has_more: false, next_cursor: null }
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) return { ...token, device, controller_id: null, addresses: { items: [address], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } }
    expect(path).toContain('/api/v2/integer/history-index/mr-mesh-return?')
    const query = new URL(path,'http://localhost').searchParams
    expect(query.get('device_id')).toBe('21')
    expect(query.get('address_id')).toBe('23')
    expect(query.get('before_observed_at_ns')).toBe(String(BigInt(Date.parse('2026-12-22T00:01:00Z'))*1000000n))
    const more=query.has('after_task_id')
    if(more){
      continuations.push(path)
      expect(query.get('after_task_id')).toBe(cursor.task_id)
      expect(query.get('after_observed_at_ns')).toBe(cursor.observed_at_ns)
      if(continuations.length===1) throw new Error('transient archive error')
    }
    return {...token,operation:'MR_MESH_LINK',device_id:'21',address_id:'23',role:wrongRole?'PRIMARY':'BACKUP',evidence:'MACHINE_RETURN_RECONCILED',items:more?[nextRow]:[firstPageOther,row],next_cursor:more?null:cursor}
  })
  const wrapper=shallowMount(GroundArchiveWmeshSwitches,{props:{nativeMode:true,nativeScope:binding,siteId:'41',mrId:'',startTime:'2026-12-22T00:00:00Z',endTime:'2026-12-22T00:01:00Z'}})
  try {
    await flushPromises()
    const vm=wrapper.vm as unknown as {nativeDevice:string;nativeAddress:string;nativeMac:string;nativeKeyword:string}
    vm.nativeDevice='21';await flushPromises();vm.nativeAddress='23';await flushPromises()
    vm.nativeMac='02:00';await flushPromises()
    expect(wrapper.get('[data-testid="native-wmesh-enrolled"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="imported-mr-mesh-history"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('[data-testid="native-mr-mesh-history"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="mr-complete-local-history"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="mr-complete-peer-history"]').exists()).toBe(true)
    await wrapper.get('[data-testid="imported-mr-mesh-history"]').trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('其他电脑回传 MR 事实与原始证据已核对')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-source"]').text()).toContain('其他电脑回传（MACHINE_RETURN_RECONCILED）')
    expect(wrapper.text()).toContain('Task ID：9007199254740993')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain('Session ID：4')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain('Facts：2')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain(`Raw receipt SHA-256：${row.raw_receipt_sha256}`)
    const rawResponse=()=>new Response('verified mr mesh raw',{status:200,headers:{
      'cache-control':'no-store','x-netconsole-raw-receipt-sha256':row.raw_receipt_sha256,
      'x-netconsole-raw-payload-sha256':'58cbf88e24c2a314a45dd2fe5e730496420c90c33fed00c6d8458c2026817161'}})
    const rawFetch=vi.fn(async (_input:RequestInfo|URL,_init?:RequestInit)=>rawResponse())
    let finishOld!:(response:Response)=>void
    rawFetch.mockImplementationOnce(()=>new Promise(resolve=>{finishOld=resolve}))
    let finishCurrent!:(response:Response)=>void
    rawFetch.mockImplementationOnce(()=>new Promise(resolve=>{finishCurrent=resolve}))
    vi.stubGlobal('fetch',rawFetch)
    const rawActions=()=>wrapper.findAll('[data-testid="native-mr-mesh-raw"]')
    await rawActions()[0]!.trigger('click')
    await rawActions()[1]!.trigger('click')
    expect(rawFetch.mock.calls[0]?.[1]?.signal?.aborted).toBe(true)
    expect(String(rawFetch.mock.calls[1]?.[0])).toContain('/history-index/mr-mesh-return/9007199254740993/raw?')
    vm.nativeKeyword='only WMESH logs';await flushPromises()
    expect(rawFetch.mock.calls[1]?.[1]?.signal?.aborted).toBe(false)
    finishCurrent(rawResponse())
    await vi.waitFor(()=>expect(wrapper.findAll('details')[1]!.get('pre').text()).toBe('verified mr mesh raw'))
    finishOld(rawResponse());await flushPromises()
    expect(wrapper.findAll('details')[0]!.find('pre').exists()).toBe(false)
    expect(wrapper.findAll('details')[1]!.get('pre').text()).toBe('verified mr mesh raw')
    vm.nativeMac='0200-0000-0001';await flushPromises()
    expect(wrapper.findAll('details')[1]!.get('pre').text()).toBe('verified mr mesh raw')
    const next='[data-testid="imported-mr-mesh-next"]'
    await wrapper.get(next).trigger('click');await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('已保留当前页，可重试')
    expect(wrapper.text()).not.toContain('transient archive error')
    expect(wrapper.text()).toContain(`Task ID：${row.task_id}`)
    expect(wrapper.text()).toContain('verified mr mesh raw')
    rawFetch.mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve }))
    await rawActions()[0]!.trigger('click')
    const pageSignal = rawFetch.mock.calls.at(-1)?.[1]?.signal
    await wrapper.get(next).trigger('click');await flushPromises()
    expect(pageSignal?.aborted).toBe(true)
    finishOld(rawResponse());await flushPromises()
    expect(continuations).toEqual([continuations[0],continuations[0]])
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain(`Task ID：${nextRow.task_id}`)
    expect(wrapper.find(next).exists()).toBe(false)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('verified mr mesh raw')
    await wrapper.get('[data-testid="imported-mr-mesh-history"]').trigger('click');await flushPromises()
    expect(wrapper.find(next).exists()).toBe(true)
    wrongRole=true
    await wrapper.get('[data-testid="imported-mr-mesh-history"]').trigger('click');await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('当前局点历史不可读，请重试')
    wrongRole=false
    await wrapper.get('[data-testid="imported-mr-mesh-history"]').trigger('click');await flushPromises()
    let rejectOld!:(error:Error)=>void
    rawFetch.mockImplementationOnce(()=>new Promise((_resolve,reject)=>{rejectOld=reject}))
    await rawActions()[0]!.trigger('click')
    const staleSignal=rawFetch.mock.calls.at(-1)?.[1]?.signal
    await wrapper.setProps({endTime:'2026-12-22T00:02:00Z'});await flushPromises()
    expect(staleSignal?.aborted).toBe(true)
    await wrapper.setProps({nativeScope:undefined});await flushPromises()
    rejectOld(new Error('late raw failure'));await flushPromises()
    expect(wrapper.text()).not.toContain('late raw failure')
    expect(wrapper.find(next).exists()).toBe(false)
    expect(wrapper.find('[data-testid="native-mr-mesh-history-evidence"]').exists()).toBe(false)
  } finally {wrapper.unmount()}
})

it('reads ordinary enrolled WMESH histories by exact mapped address and bounded pages without the fixed Host grant', async () => {
  runtime.binding=binding;setSiteContextMode('v2-product')
  setActiveSiteContext({site_id:'41',revision:binding.launchId})
  const token={site_id:41,launch_id:binding.launchId},device={device_id:21,name:'MR-A',kind:'mr',org_id:null,retired:false}
  const address={address_id:23,role:'BACKUP',address:'192.0.2.2'}
  const from=String(BigInt(Date.parse('2026-12-22T00:00:00Z'))*1_000_000n), before=String(BigInt(Date.parse('2026-12-22T00:01:00Z'))*1_000_000n)
  const row={sequence:1,run_id:5,session_id:5,raw_stream_id:5,segment_id:1,device_id:21,address_id:23,received_ns:String(BigInt(from)+1n),
    mapping_state:'MAPPED',transport:'TCP',source_ip:'192.0.2.9',source_port:514,parse_state:'PARSED',format:'RFC3164',priority:13,message:'switch',reported_time_text:'source clock',device_time_with_offset:null,origin:'MACHINE_RETURN',
    radio_event:{family:'WMESH',event_type:'MESH_ACTIVELINK_SWITCH',state:'PARSED',peer_mac:'0200-0000-0002',previous_peer_mac:'0200-0000-0001'}}
  const continuations: string[] = []
  let cancelledSignal: AbortSignal | undefined
  let finishCancelled: (() => void) | undefined
  api.mockImplementation(async (path, options)=>{
    if(path.startsWith('/api/v2/integer/catalog/devices?'))return {...token,items:[device],has_more:false,next_cursor:null}
    if(path.startsWith('/api/v2/integer/catalog/devices/21?'))return {...token,device,controller_id:null,addresses:{items:[address],has_more:false,next_cursor:null},ports:{items:[],has_more:false,next_cursor:null}}
    expect(path).toMatch(/^\/api\/v2\/integer\/history-index\/syslog-facts\?/)
    const q=new URL(path,'http://localhost').searchParams
    expect(q.get('device_id')).toBe('21');expect(q.get('address_id')).toBe('23');expect(q.get('limit')).toBe('32')
    if(q.has('after_received_ns')){
      continuations.push(path)
      if(continuations.length===1)throw new Error('internal archive read detail')
      if(continuations.length===2){
        cancelledSignal=options?.signal ?? undefined
        await new Promise<void>(resolve=>{ finishCancelled=resolve })
      }
    }
    const items=q.has('after_received_ns')?[{...row,message:'second-page switch',session_id:6,run_id:6,raw_stream_id:6,received_ns:String(BigInt(from)+100n)}]:
      Array.from({length:32},(_,i)=>({...row,sequence:i+1,received_ns:String(BigInt(from)+BigInt(i+1)),radio_event:i===0?row.radio_event:{state:'UNSUPPORTED',family:null,event_type:null}}))
    const last=items.at(-1)!
    return {...token,model:'netconsole-v2-integer',schema_version:1,device_id:21,address_id:23,received_from_ns:from,received_before_ns:before,
      evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED',coverage:'MAPPED_COMMITTED_FACTS_ONLY',items,has_more:!q.has('after_received_ns'),
      next_cursor:q.has('after_received_ns')?null:{received_ns:last.received_ns,session_id:last.session_id,raw_stream_id:last.raw_stream_id,sequence:last.sequence}}
  })
  const wrapper=shallowMount(GroundArchiveWmeshSwitches,{
    props:{nativeMode:true,nativeScope:binding,siteId:'41',mrId:'',startTime:'2026-12-22T00:00:00Z',endTime:'2026-12-22T00:01:00Z'},
    global:{stubs:{ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot /></button>'}}},
  })
  try{
    await flushPromises()
    const vm=wrapper.vm as unknown as {nativeDevice:string;nativeAddress:string}
    vm.nativeDevice='21';await flushPromises();vm.nativeAddress='23';await flushPromises()
    await wrapper.get('[data-testid="native-wmesh-enrolled"]').trigger('click');await flushPromises()
    expect(wrapper.findAll('details')).toHaveLength(1)
    expect(wrapper.get('details').text()).toContain('其他电脑回传')
    expect(wrapper.get('details').text()).toContain('192.0.2.9')
    expect(wrapper.text()).toContain('仅筛选本页')
    const next=()=>wrapper.get('[data-testid="native-wmesh-next"]')
    const original=wrapper.get('details').text()
    await next().trigger('click');await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('已保留当前页，可重试')
    expect(wrapper.text()).not.toContain('internal archive read detail')
    expect(wrapper.get('details').text()).toBe(original)
    expect(wrapper.text()).toContain('日志页 1')
    expect(next().attributes('disabled')).toBeUndefined()

    await next().trigger('click');await flushPromises()
    expect(wrapper.get('details').text()).toBe(original)
    expect(next().attributes('disabled')).toBeDefined()
    const copyRow=()=>wrapper.get('[data-testid="native-wmesh-copy-row"]')
    expect(wrapper.get('[data-testid="native-wmesh-copy"]').attributes('disabled')).toBeDefined()
    expect(copyRow().attributes('disabled')).toBeDefined()
    await copyRow().trigger('click');await flushPromises()
    expect(runtime.clipboard).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="native-wmesh-stop"]').trigger('click');await flushPromises()
    expect(copyRow().attributes('disabled')).toBeUndefined()
    expect(cancelledSignal?.aborted).toBe(true)
    expect(wrapper.get('[role="alert"]').text()).toContain('当前页保持不变')
    expect(wrapper.get('details').text()).toBe(original)
    finishCancelled!();await flushPromises()
    expect(wrapper.get('details').text()).toBe(original)

    await next().trigger('click');await flushPromises()
    expect(continuations).toEqual(Array(3).fill(continuations[0]))
    expect(wrapper.text()).toContain('日志页 2')
    expect(wrapper.get('details').text()).toContain('second-page switch')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    await copyRow().trigger('click');await flushPromises()
    expect(runtime.clipboard).toHaveBeenCalledExactlyOnceWith(expect.stringContaining('"second-page switch"'))
    runtime.download.mockResolvedValueOnce({status:'saved'})
    await wrapper.get('[data-testid="native-wmesh-export-range"]').trigger('click');await flushPromises()
    expect(runtime.download).toHaveBeenCalledWith(expect.objectContaining({apiPath:'/api/v2/integer/history-index/wmesh-event-export',query:{site_id:'41',requested_launch_id:binding.launchId,device_id:'21',address_id:'23',role:'BACKUP',from_at:'2026-12-22T00:00:00.000Z',before_at:'2026-12-22T00:01:00.000Z',event_type:'MESH_ACTIVELINK_SWITCH',format:'json'}}))
    expect(wrapper.text()).toContain('已保存全部选定范围内已提交并核证的匹配事件及其原始报文')
    expect(wrapper.findAll('details')).toHaveLength(1)
    expect(api.mock.calls.some(call=>call[0].includes('/syslog/history/scope'))).toBe(false)
    await wrapper.get('[data-testid="mr-complete-peer-history"]').trigger('click');await flushPromises()
    expect(wrapper.getComponent(GroundNativeMrHistory).props()).toMatchObject({peer:true,target:{...binding,deviceId:'21',addressId:'23',role:'BACKUP',from:'2026-12-22T00:00:00.000Z',before:'2026-12-22T00:01:00.000Z'}})
    await wrapper.get('[data-testid="mr-complete-local-history"]').trigger('click');await flushPromises()
    expect(wrapper.getComponent(GroundNativeMrHistory).props('peer')).toBe(false)

    const exportAction=()=>wrapper.get('[data-testid="native-wmesh-export-range"]')
    const exportStatus='[data-testid="native-wmesh-export-status"]'
    let finish!:(value:{status:'saved'})=>void
    runtime.download.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
    await exportAction().trigger('click')
    expect(wrapper.get(exportStatus).text()).toContain('导出仍在进行')
    await wrapper.setProps({endTime:'2026-12-22T00:02:00Z'})
    expect(wrapper.get(exportStatus).text()).toContain('导出仍在进行')
    expect(exportAction().attributes('disabled')).toBeDefined()
    finish({status:'saved'});await flushPromises()
    expect(wrapper.find(exportStatus).exists()).toBe(false)
    expect(exportAction().attributes('disabled')).toBeUndefined()

    runtime.download.mockRejectedValueOnce(new Error('internal export detail'))
    await exportAction().trigger('click');await flushPromises()
    expect(wrapper.get(exportStatus).text()).toContain('导出未完成，可重试')
    expect(wrapper.text()).not.toContain('internal export detail')
    expect(exportAction().attributes('disabled')).toBeUndefined()
  }finally{wrapper.unmount()}
})

it('opens independent V2 MR archive, reuses the mature verified Raw workspace, and never calls legacy sessions or live acquisition',async()=>{
  const {default:OnlineMrAnalysisEntry}=await import('./OnlineMrAnalysisEntry.vue')
  runtime.binding=binding;runtime.mrApproved=true;setSiteContextMode('v2-product')
  setActiveSiteContext({site_id:'41',revision:binding.launchId,display_name:'isolated'})
  const device={device_id:21,name:'MR-A',kind:'mr',org_id:null,retired:false},address={address_id:23,role:'BACKUP',address:'192.0.2.2'}
  const token={site_id:41,launch_id:binding.launchId}
  const radioOrigin={site_id:41,device_id:21,address_id:23,role:'BACKUP',operation:'MR_RADIO_STATISTICS',task_id:31,session_id:32,source_id:1,generation_id:2}
  const radioReceipt='e'.repeat(64)
  const radioQuery={site_id:'41',requested_launch_id:binding.launchId,device_id:'21',address_id:'23',role:'BACKUP',session_id:'32',receipt_sha256:radioReceipt}
  let from:string,before:string
  let requested:URLSearchParams|undefined
  api.mockImplementation(async path=>{
    if(path.startsWith('/api/v2/integer/catalog/devices?'))return {...token,items:[device],has_more:false,next_cursor:null}
    if(path.startsWith('/api/v2/integer/catalog/devices/21?'))return {...token,device,controller_id:null,addresses:{items:[address],has_more:false,next_cursor:null},ports:{items:[],has_more:false,next_cursor:null}}
    if(path.startsWith('/api/v2/integer/history-index/mr-mesh/archive?')){
      requested=new URL(path,'http://localhost').searchParams
      return {...token,operation:'MR_MESH_LINK',device_id:21,address_id:23,role:'BACKUP',from_ns:requested.get('from_ns'),before_ns:requested.get('before_ns'),evidence:'NATIVE_LOCAL_SOURCE_TASKS_INDEXED',next_cursor:null,items:[{
        task_id:11,session_id:12,site_id:41,operation:'MR_MESH_LINK',source_id:'1',generation_id:'2',device_id:21,address_id:23,role:'BACKUP',observed_at_ns:String(BigInt(requested.get('from_ns')!)+1n),outcome:'RAW_ONLY',fact_count:null,
        raw_receipt_sha256:'a'.repeat(64),raw_file_id:'c'.repeat(32),receipt_file_id:'d'.repeat(32),raw_locator:'mr_mesh_link/session-12/1.raw'
      }]}
    }
    if(path.startsWith('/api/v2/integer/history-index/mr-radio-statistics/archive?')){
      const query=new URL(path,'http://localhost').searchParams
      expect(Object.fromEntries(query)).toMatchObject({site_id:'41',requested_launch_id:binding.launchId,device_id:'21',address_id:'23',role:'BACKUP',from_ns:from,before_ns:before})
      const received=String(BigInt(from)+1n)
      return {...token,operation:'MR_RADIO_STATISTICS',device_id:21,address_id:23,role:'BACKUP',from_ns:from,before_ns:before,
        evidence:'NATIVE_LOCAL_SOURCE_TASKS_INDEXED',next_cursor:null,items:[{...radioOrigin,observed_at_ns:received,
          outcome:'OBSERVED',fact_count:1,raw_locator:'mr_radio_statistics/session-32/1.raw',raw_receipt_sha256:radioReceipt}]}
    }
    if(path.startsWith('/api/v2/integer/history-index/mr-radio-statistics/31/result?')){
      expect(Object.fromEntries(new URL(path,'http://localhost').searchParams)).toEqual(radioQuery)
      const received=String(BigInt(from)+1n)
      return {...token,device_id:21,address_id:23,role:'BACKUP',operation:'MR_RADIO_STATISTICS',outcome:'OBSERVED',fact_count:1,
        evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',command:{...radioOrigin,historical_role:'BACKUP',received_ns:received,
          terminal_at_ns:received,origin:'NATIVE_CAPTURE',observation_semantics:'OBSERVATION_ONLY',raw_sha256:'b'.repeat(64),
          raw_receipt_sha256:radioReceipt,original_receipt_sha256:radioReceipt,radio:2,
          observations:[{ordinal:1,radio:2,raw_line_number:3,counter:'TxFrameAllCnt',component:null,value:'9007199254740993',unit:'frames'}]}}
    }
    throw Error('unexpected '+path)
  })
  const wrapper=shallowMount(OnlineMrAnalysisEntry,{global:{stubs:{NativeMrArchiveWorkspace:false,GroundArchiveWmeshSwitches:false,V2CollectionHistoryPanel:false,GroundNativeMrHistory:true,ElDatePicker:true}}})
  try{
    await vi.waitFor(()=>expect(wrapper.findComponent(GroundArchiveWmeshSwitches).exists()).toBe(true))
    await flushPromises()
    const pane=wrapper.findComponent(GroundArchiveWmeshSwitches)
    expect(wrapper.text()).toContain('车载 MR 归档回放')
    expect(pane.props('historyOnly')).toBe(true)
    from=String(BigInt(Date.parse(pane.props('startTime')))*1000000n)
    before=String(BigInt(Date.parse(pane.props('endTime')))*1000000n)
    const vm=pane.vm as unknown as {nativeDevice:string;nativeAddress:string;collectNativeMrMesh:()=>Promise<void>}
    vm.nativeDevice='21';await flushPromises();vm.nativeAddress='23';await flushPromises()
    expect(pane.find('[data-testid="native-mr-mesh-collect"]').exists()).toBe(false)
    expect(pane.findComponent(NativeApConnectionEvidence).props('target')).toEqual({...binding,deviceId:'21',addressId:'23',role:'BACKUP',from:pane.props('startTime'),before:pane.props('endTime')})
    expect(pane.findComponent(MrReportedSwitchHistory).props()).toMatchObject({historyOnly:true,target:{deviceId:'21',addressId:'23',role:'BACKUP',name:'MR-A',address:'192.0.2.2'},fixedWindow:{from:pane.props('startTime'),before:pane.props('endTime')}})

    const radioHistory=pane.findAllComponents(V2CollectionHistoryPanel).find(panel=>panel.props('operation')==='MR_RADIO_STATISTICS')
    expect(radioHistory?.props()).toMatchObject({siteId:'41',launchId:binding.launchId,deviceId:'21',addressId:'23',addressRole:'BACKUP',
      fixedWindow:{from:pane.props('startTime'),before:pane.props('endTime')}})
    if(!radioHistory)throw Error('MR Radio History is unavailable in the formal MR archive')
    expect(radioHistory.find('[data-testid="imported-resource-history"]').exists()).toBe(false)
    await radioHistory.get('[data-testid="native-mr-archive-history"]').trigger('click');await flushPromises()
    expect(radioHistory.get('tbody tr').findAll('td').slice(1,3).map(cell=>cell.text())).toEqual(['31','32'])
    await radioHistory.get('[data-testid="native-mr-radio-statistics-facts-31"]').trigger('click');await flushPromises()
    expect(radioHistory.get('[data-testid="native-mr-radio-statistics-facts"]').text()).toContain('9007199254740993')
    runtime.download.mockResolvedValueOnce({status:'saved'})
    await radioHistory.findAll('button').find(button=>button.text()==='保存 Raw')!.trigger('click');await flushPromises()
    expect(runtime.download).toHaveBeenCalledWith(expect.objectContaining({apiPath:'/api/v2/integer/history-index/mr-radio-statistics/31/result/raw',query:radioQuery}))
    await vm.collectNativeMrMesh()
    expect(runtime.collect).not.toHaveBeenCalled()
    await pane.get('[data-testid="native-mr-mesh-history"]').trigger('click');await flushPromises()
    expect(requested?.get('from_ns')).toBe(from)
    expect(requested?.get('before_ns')).toBe(before)
    expect(requested?.get('address_id')).toBe('23')
    expect(pane.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain('Facts：未生成')
    const previewLimit = 64 * 1024
    const rawPayload = new Uint8Array(previewLimit + 5).fill(0x2e)
    rawPayload.set([0xb2, 0xe2, 0xca, 0xd4, 0xd6, 0xd0], previewLimit - 5) // GB18030 for 测试中
    rawPayload.set(new TextEncoder().encode('TAIL'), previewLimit + 1)
    const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', rawPayload))
    vi.stubGlobal('fetch', vi.fn(async () => new Response(rawPayload, { headers: {
      'cache-control': 'no-store', 'x-netconsole-raw-receipt-sha256': 'a'.repeat(64),
      'x-netconsole-raw-payload-sha256': Array.from(hash, byte => byte.toString(16).padStart(2, '0')).join(''),
    } })))
    await pane.get('[data-testid="native-mr-mesh-raw"]').trigger('click')
    await vi.waitFor(() => expect(pane.text()).toContain('SHA-256 已验证'))
    const preview = pane.get('.raw-output').text()
    expect(preview.slice(previewLimit - 5)).toBe('测试\n【仅显示前64 KiB，完整原始响应已核证】')
    runtime.download.mockResolvedValueOnce({status:'saved'})
    await pane.get('[data-testid="local-mr-mesh-raw-save"]').trigger('click');await flushPromises()
    expect(runtime.download).toHaveBeenCalledWith(expect.objectContaining({apiPath:'/api/v2/integer/history-index/mr-mesh/11/result/raw',
      query:expect.objectContaining({session_id:'12',role:'BACKUP',receipt_sha256:'a'.repeat(64)})}))
    await pane.get('[data-testid="mr-complete-local-history"]').trigger('click');await flushPromises()
    expect(pane.findComponent(GroundNativeMrHistory).props('target')).toEqual({...binding,deviceId:'21',addressId:'23',role:'BACKUP',from:pane.props('startTime'),before:pane.props('endTime')})
    expect(api.mock.calls.every(([path])=>String(path).startsWith('/api/v2/integer/'))).toBe(true)
    setActiveSiteContext({site_id:'42',revision:'c'.repeat(32)});await flushPromises()
    expect(wrapper.findComponent(GroundArchiveWmeshSwitches).exists()).toBe(false)
    expect(wrapper.text()).toContain('当前正式 V2 局点读回尚未就绪')
    expect(api.mock.calls.every(([path])=>String(path).startsWith('/api/v2/integer/'))).toBe(true)
  }finally{wrapper.unmount()}
})
