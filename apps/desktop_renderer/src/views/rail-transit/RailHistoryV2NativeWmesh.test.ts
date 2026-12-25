// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { apiRequest } from '../../api/client'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import RailHistoryV2View from './RailHistoryV2View.vue'
import GroundArchiveWmeshSwitches from './GroundArchiveWmeshSwitches.vue'
import NativeMrArchiveWorkspace from './NativeMrArchiveWorkspace.vue'
import GroundNativeMrHistory from '../../components/ground-unattended/GroundNativeMrHistory.vue'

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

it('opens the mature MR archive History tab through the same read-only native workspace and does not mount hidden or legacy consumers', async () => {
  runtime.binding = binding; setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId })
  api.mockResolvedValue({ site_id: 41, launch_id: binding.launchId, items: [{ device_id: 21, name: 'MR-A', kind: 'mr', retired: false, org_id: null }], next_cursor: null, has_more: false })
  const tabs = { props: ['modelValue'], emits: ['update:modelValue'], template: `<div>
    <button data-testid="native-archive-tab" @click="$emit('update:modelValue','mr-archive')">归档</button>
    <button data-testid="native-ground-tab" @click="$emit('update:modelValue','ground')">地面</button><slot/></div>` }
  const panel = { props: ['name', 'disabled'], template: '<section :data-history-tab="name" :data-tab-disabled="String(disabled)"><slot/></section>' }
  const wrapper = shallowMount(RailHistoryV2View, { global: { stubs: { ElTabs: tabs, ElTabPane: panel, V2QueryToolbar: false, NativeMrArchiveWorkspace: false, GroundArchiveWmeshSwitches: false, ElDatePicker: true, GroundNativeMrHistory: true } } })
  try {
    await flushPromises()
    expect(wrapper.get('[data-history-tab="mr-archive"]').attributes('data-tab-disabled')).toBe('false')
    for (const tab of ['mesh', 'online-mr', 'syslog']) expect(wrapper.get(`[data-history-tab="${tab}"]`).attributes('data-tab-disabled')).toBe('true')
    expect(wrapper.findComponent(NativeMrArchiveWorkspace).exists()).toBe(false)
    expect(wrapper.findAllComponents(GroundArchiveWmeshSwitches)).toHaveLength(1)
    await wrapper.get('[data-testid="native-archive-tab"]').trigger('click'); await flushPromises()
    const archive = wrapper.getComponent(NativeMrArchiveWorkspace)
    const evidence = archive.getComponent(GroundArchiveWmeshSwitches)
    expect(wrapper.findAllComponents(GroundArchiveWmeshSwitches)).toHaveLength(1)
    expect(evidence.props()).toMatchObject({ nativeScope: binding, historyOnly: true, nativeMode: true, siteId: '41' })
    expect(evidence.find('[data-testid="native-mr-mesh-collect"]').exists()).toBe(false)
    expect(runtime.collect).not.toHaveBeenCalled()
    expect(api.mock.calls.every(call => call[0].startsWith('/api/v2/integer/catalog/devices?'))).toBe(true)
    const beforeSwitch = api.mock.calls.length
    setActiveSiteContext({ site_id: '42', revision: 'c'.repeat(32) }); await flushPromises()
    expect(archive.findComponent(GroundArchiveWmeshSwitches).exists()).toBe(false)
    expect(archive.text()).toContain('当前正式 V2 局点读回尚未就绪')
    expect(api).toHaveBeenCalledTimes(beforeSwitch)
    await wrapper.get('[data-testid="native-ground-tab"]').trigger('click'); await flushPromises()
    expect(wrapper.findComponent(NativeMrArchiveWorkspace).exists()).toBe(false)
    expect(wrapper.getComponent(GroundArchiveWmeshSwitches).props('nativeScope')).toBeUndefined()
  } finally { wrapper.unmount() }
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
    device_id: 21, address_id: 23, mapping_state: 'MAPPED', parse_state: 'OK', format: 'RFC3164', priority: 13,
    message: 'original switch', reported_time_text: 'Dec 21 22:30:01', device_time_with_offset: null,
    radio_event: { family: 'WMESH', event_type: 'MESH_ACTIVELINK_SWITCH', state: 'PARTIAL', previous_peer_mac: '0200-0000-0001', peer_mac: '0200-0000-0002', previous_peer_radio_mac: '0200-0000-00a1', peer_radio_mac: '0200-0000-00a2' } }
  api.mockImplementation(async path => {
    expect(path).toMatch(/^\/api\/v2\/integer\//)
    if (path.startsWith('/api/v2/integer/catalog/devices?')) return { ...token, items: [device], has_more: false, next_cursor: null }
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) return { ...token, device, controller_id: null, addresses: { items: [address], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } }
    if (path.startsWith('/api/v2/integer/syslog/history/scope?')) return scope
    expect(path).toMatch(/\/api\/v2\/integer\/syslog\/history\?/)
    expect(new URL(path, 'http://localhost').searchParams.get('segment_id')).toBe('8')
    return { ...scope, items: [fact, { ...fact, sequence: 2, address_id: 24, source_ip: '192.0.2.1' }, { ...fact, sequence: 3, radio_event: null, parse_state: 'UNSUPPORTED', message: 'MR reboot message' }, { ...fact, sequence: 4, radio_event: null, parse_state: 'UNSUPPORTED', received_ns: String(BigInt(receiveTime) + 987654321n), message: 'MR reboot complete' }, { ...fact, sequence: 5, radio_event: { family: 'IFNET', event_type: 'IFNET_PHY_UPDOWN', state: 'PARSED', interface_type: 'RADIO', interface_name: 'WLAN-Radio1/0/1', physical_state: 'DOWN' }, message: 'Physical state on WLAN-Radio1/0/1 changed to down' }, { ...fact, sequence: 6, received_ns: String(BigInt(receiveTime) - 1n), radio_event: { family: 'WMESH', event_type: 'MESH_LINKUP', state: 'PARSED', peer_mac: '0200-0000-0001' }, message: 'link established' }, { ...fact, sequence: 7, received_ns: String(BigInt(receiveTime) + 1n), radio_event: { family: 'WMESH', event_type: 'MESH_LINKDOWN', state: 'PARSED', peer_mac: '0200-0000-0001' }, message: 'link disconnected' }], has_more: false, next_cursor: null }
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
    expect(wrapper.get('details').text()).toContain('UNSUPPORTED')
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

it('maps the mature MR entry to the installed V2 collection History route without changing WMESH facts', async () => {
  runtime.binding = binding; setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId })
  const token = { site_id: 41, launch_id: binding.launchId }
  const device = { device_id: 21, name: 'MR-A', kind: 'mr', org_id: null, retired: false }
  const address = { address_id: 23, role: 'BACKUP', address: '192.0.2.2' }
  const historyItem = {
    task_id: '9007199254740993', session_id: '9007199254740994', site_id: '41', operation: 'MR_MESH_LINK',
    source_id: '9007199254740995', generation_id: '9007199254740996', device_id: '21', address_id: '23', role: 'BACKUP',
    observed_at_ns: '1734825600000000000', outcome: 'OBSERVED', fact_count: 2,
    raw_receipt_sha256: 'a'.repeat(64), raw_file_id: '9007199254740997', receipt_file_id: '9007199254740998', raw_locator: 'mr_mesh_link/session-2/1.raw',
  }
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/devices?')) return { ...token, items: [device], has_more: false, next_cursor: null }
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) return { ...token, device, controller_id: null, addresses: { items: [address], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } }
    expect(path).toMatch(/^\/api\/v2\/integer\/collection-history\?/)
    const query = new URL(path, 'http://localhost').searchParams
    expect(Object.fromEntries(query)).toMatchObject({ site_id: '41', requested_launch_id: binding.launchId, operation: 'MR_MESH_LINK', device_id: '21', address_id: '23', limit: '100' })
    return { ...token, operation: 'MR_MESH_LINK', device_id: '21', address_id: '23', evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [historyItem] }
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
    expect(wrapper.get('[data-testid="native-mr-mesh-history-source"]').text()).toContain('本机采集（COMMITTED_RAW_AND_CURRENT_INDEX）')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain('Task ID：9007199254740993')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain('Session ID：9007199254740994')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain('Facts：2')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain(`Raw receipt SHA-256：${historyItem.raw_receipt_sha256}`)
    expect(wrapper.text()).toContain('MR Mesh-Link 历史索引')
    const rawFetch = vi.fn(async (_input: RequestInfo | URL) => new Response('verified mr mesh raw', { status: 200, headers: {
      'cache-control': 'no-store', 'x-netconsole-raw-receipt-sha256': historyItem.raw_receipt_sha256,
      'x-netconsole-raw-payload-sha256': '58cbf88e24c2a314a45dd2fe5e730496420c90c33fed00c6d8458c2026817161',
    } }))
    vi.stubGlobal('fetch', rawFetch)
    await wrapper.get('[data-testid="native-mr-mesh-raw"]').trigger('click'); await flushPromises()
    expect(String(rawFetch.mock.calls[0]?.[0])).toContain('/api/v2/integer/collection-history/9007199254740993/raw?')
    await vi.waitFor(() => expect(wrapper.text()).toContain('SHA-256 已验证'))
    expect(wrapper.text()).toContain('verified mr mesh raw')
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
    return { ...token, operation: 'MR_MESH_LINK', device_id: '21', address_id: '23', evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [{
      task_id: '9007199254740993', session_id: '9007199254740994', site_id: '41', operation: 'MR_MESH_LINK',
      source_id: '9007199254740995', generation_id: '9007199254740996', device_id: '21', address_id: '23', role: 'PRIMARY',
      observed_at_ns: '1734825600000000000', outcome: 'OBSERVED', fact_count: 1,
      raw_receipt_sha256: 'a'.repeat(64), raw_file_id: '9007199254740997', receipt_file_id: '9007199254740998', raw_locator: 'mr_mesh_link/session-2/1.raw',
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

it('reads peer MR history and verified Raw in the selected window independently of WMESH log filters', async () => {
  runtime.binding = binding; setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: binding.launchId })
  const token = { site_id: 41, launch_id: binding.launchId }
  const device = { device_id: 21, name: 'MR-A', kind: 'mr', org_id: null, retired: false }
  const address = { address_id: 23, role: 'BACKUP', address: '192.0.2.2' }
  const row = {task_id:'9007199254740993',session_id:'4',site_id:'41',operation:'MR_MESH_LINK',source_id:'2',generation_id:'1',
    device_id:'21',address_id:'23',role:'BACKUP',observed_at_ns:String(BigInt(Date.parse('2026-12-22T00:00:30Z'))*1000000n),outcome:'OBSERVED',fact_count:2,
    raw_receipt_sha256:'a'.repeat(64),raw_locator:'machine-transfer/abcdef0123456789-1.raw'}
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/devices?')) return { ...token, items: [device], has_more: false, next_cursor: null }
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) return { ...token, device, controller_id: null, addresses: { items: [address], has_more: false, next_cursor: null }, ports: { items: [], has_more: false, next_cursor: null } }
    expect(path).toContain('/api/v2/integer/history-index/mr-mesh-return?')
    const query = new URL(path,'http://localhost').searchParams
    expect(query.get('device_id')).toBe('21')
    expect(query.get('address_id')).toBe('23')
    expect(query.get('before_observed_at_ns')).toBe(String(BigInt(Date.parse('2026-12-22T00:01:00Z'))*1000000n))
    return {...token,operation:'MR_MESH_LINK',device_id:'21',address_id:'23',evidence:'MACHINE_RETURN_RECONCILED',items:[row],next_cursor:null}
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
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain('Task ID：9007199254740993')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain('Session ID：4')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain('Facts：2')
    expect(wrapper.get('[data-testid="native-mr-mesh-history-evidence"]').text()).toContain(`Raw receipt SHA-256：${row.raw_receipt_sha256}`)
    let finishRaw!:()=>void
    const pendingRaw=new Promise<void>(resolve=>{finishRaw=resolve})
    const rawFetch=vi.fn(async (_input:RequestInfo|URL,options?:RequestInit)=>{
      await pendingRaw
      expect(options?.signal?.aborted).toBe(false)
      return new Response('verified mr mesh raw',{status:200,headers:{
      'cache-control':'no-store','x-netconsole-raw-receipt-sha256':row.raw_receipt_sha256,
      'x-netconsole-raw-payload-sha256':'58cbf88e24c2a314a45dd2fe5e730496420c90c33fed00c6d8458c2026817161'}})
    })
    vi.stubGlobal('fetch',rawFetch)
    await wrapper.get('[data-testid="native-mr-mesh-raw"]').trigger('click');await flushPromises()
    expect(String(rawFetch.mock.calls[0]?.[0])).toContain('/history-index/mr-mesh-return/9007199254740993/raw?')
    vm.nativeKeyword='only WMESH logs';await flushPromises()
    finishRaw()
    await vi.waitFor(()=>expect(wrapper.text()).toContain('verified mr mesh raw'))
    vm.nativeMac='0200-0000-0001';await flushPromises()
    expect(wrapper.text()).toContain('verified mr mesh raw')
    await wrapper.setProps({endTime:'2026-12-22T00:02:00Z'});await flushPromises()
    expect(wrapper.text()).not.toContain('verified mr mesh raw')
    await wrapper.setProps({nativeScope:undefined});await flushPromises()
    expect(wrapper.text()).not.toContain('verified mr mesh raw')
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
  api.mockImplementation(async path=>{
    if(path.startsWith('/api/v2/integer/catalog/devices?'))return {...token,items:[device],has_more:false,next_cursor:null}
    if(path.startsWith('/api/v2/integer/catalog/devices/21?'))return {...token,device,controller_id:null,addresses:{items:[address],has_more:false,next_cursor:null},ports:{items:[],has_more:false,next_cursor:null}}
    expect(path).toMatch(/^\/api\/v2\/integer\/history-index\/syslog-facts\?/)
    const q=new URL(path,'http://localhost').searchParams
    expect(q.get('device_id')).toBe('21');expect(q.get('address_id')).toBe('23');expect(q.get('limit')).toBe('32')
    let items=q.has('after_received_ns')?[{...row,session_id:6,run_id:6,raw_stream_id:6,received_ns:String(BigInt(from)+100n)}]:
      Array.from({length:32},(_,i)=>({...row,sequence:i+1,received_ns:String(BigInt(from)+BigInt(i+1)),radio_event:i===0?row.radio_event:{state:'UNSUPPORTED',family:null,event_type:null}}))
    const last=items.at(-1)!
    return {...token,model:'netconsole-v2-integer',schema_version:1,device_id:21,address_id:23,received_from_ns:from,received_before_ns:before,
      evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED',coverage:'MAPPED_COMMITTED_FACTS_ONLY',items,has_more:!q.has('after_received_ns'),
      next_cursor:q.has('after_received_ns')?null:{received_ns:last.received_ns,session_id:last.session_id,raw_stream_id:last.raw_stream_id,sequence:last.sequence}}
  })
  const wrapper=shallowMount(GroundArchiveWmeshSwitches,{props:{nativeMode:true,nativeScope:binding,siteId:'41',mrId:'',startTime:'2026-12-22T00:00:00Z',endTime:'2026-12-22T00:01:00Z'}})
  try{
    await flushPromises()
    const vm=wrapper.vm as unknown as {nativeDevice:string;nativeAddress:string;readEnrolledEvents:(next?:boolean)=>Promise<void>}
    vm.nativeDevice='21';await flushPromises();vm.nativeAddress='23';await flushPromises()
    await wrapper.get('[data-testid="native-wmesh-enrolled"]').trigger('click');await flushPromises()
    expect(wrapper.findAll('details')).toHaveLength(1)
    expect(wrapper.get('details').text()).toContain('其他电脑回传')
    expect(wrapper.get('details').text()).toContain('192.0.2.9')
    expect(wrapper.text()).toContain('仅筛选本页')
    await vm.readEnrolledEvents(true);await flushPromises()
    expect(wrapper.text()).toContain('日志页 2')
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
  }finally{wrapper.unmount()}
})
