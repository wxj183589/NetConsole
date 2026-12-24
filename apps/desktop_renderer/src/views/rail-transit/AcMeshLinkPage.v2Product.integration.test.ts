// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { apiRequest } from '../../api/client'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import AcMeshLinkPage from './AcMeshLinkPage.vue'

const binding = { siteId: '41', launchId: 'a'.repeat(32) }
const runtime = vi.hoisted(() => ({ collect: vi.fn(async () => ({status: 'observed'})), approved: true, ordinary: false }))
vi.mock('../../platform/runtime', async original => ({
  ...await original<typeof import('../../platform/runtime')>(),
  getRuntimeConfig: () => ({ integerPersistentReadOnly: binding, v2RuntimeCollectionOperations: runtime.ordinary ? ['ac-mesh-link'] : [], v2NativeCollectionScopes: runtime.approved ? [{ operation: 'ac-mesh-link', deviceId: '21', addressId: '23' }] : [] }),
  getPlatformRuntimeStatus: () => ({ state: 'ready' }), getPlatformAdapter: () => ({ requestV2NativeCollection: runtime.collect }),
  onPlatformRuntimeStatusChanged: () => () => undefined,
}))
vi.mock('../../api/client', async original => ({ ...await original<typeof import('../../api/client')>(), apiRequest: vi.fn() }))
vi.mock('./useGroundUnattended', () => ({ useGroundContext: () => ({}) }))
const api = vi.mocked(apiRequest)
afterEach(() => { clearSiteContext(); setSiteContextMode('legacy'); vi.resetAllMocks(); runtime.approved = true; runtime.ordinary = false })

it('uses actual AC name and backup address, one exact collection and observed rows without legacy queries or invented grouping', async () => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: binding.siteId, revision: binding.launchId, display_name: 'fixture' })
  runtime.collect.mockResolvedValue({status:'observed', task_id:'51', session_id:'61', raw_receipt_sha256:'a'.repeat(64)} as never)
  let read = 0
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) return {
      site_id: 41, launch_id: binding.launchId, device:{device_id:21,name:'AC-West',kind:'ac'},
      addresses: {items:[{address_id:23,role:'BACKUP',address:'192.0.2.23'}],has_more:false,next_cursor:null},
    }
    expect(path).toMatch(/^\/api\/v2\/integer\/catalog\/ac-mesh-link\/observations\?/)
    expect(new URL(path,'http://localhost').searchParams.get('address_id')).toBe('23')
    return {site_id:'41', launch_id:binding.launchId,device_id:'21',address_id:'23',
      source_mode:'ac-mesh-link-verified-observations',task_state:read++ ? 'COMPLETED':'ADMITTED',
      items:read===1 ? []:[{received_ns:'1797897600123456789',device_clock:null,local_ap_name:'AP-1',
        peer_name:'MR-2',peer_mac:'00:11:22:33:44:55',local_mac:'66:77:88:99:aa:bb',reported_state:'Forwarding',rssi:-52,
        rx_packets:'123',tx_packets:'456'}]}
  })
  const wrapper=shallowMount(AcMeshLinkPage,{props:{nativeOnly:true},global:{stubs:{
    ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
    NcDataTable:{props:['data'],template:'<div class="facts">{{ data[0].peer_name }} {{ data[0].received_time }}</div>'},
  }}})
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('AC-West')
    expect(wrapper.text()).toContain('192.0.2.23 (BACKUP)')
    const collect=wrapper.findAll('button')[0]!
    expect(collect.attributes('disabled')).toBeUndefined()
    await collect.trigger('click'); await flushPromises()
    expect(runtime.collect).toHaveBeenCalledWith({operation:'ac-mesh-link',deviceId:'21',addressId:'23'})
    expect(wrapper.get('.facts').text()).toContain('MR-2')
    expect(wrapper.get('.facts').text()).toContain('.123456789Z')
    expect(wrapper.get('[data-testid="native-ac-mesh-evidence"]').text()).toContain('Task 51 · Session 61 · Facts 1')
    expect(wrapper.get('[data-testid="native-ac-mesh-evidence"]').text()).toContain(`Raw receipt SHA-256 ${'a'.repeat(64)}`)
    expect(collect.attributes('disabled')).toBeDefined()
    setActiveSiteContext({site_id:'42',revision:'b'.repeat(32)})
    await flushPromises()
    expect(wrapper.find('.facts').exists()).toBe(false)
    expect(wrapper.find('[data-testid="native-ac-mesh-evidence"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('AC-West')
    expect(api.mock.calls.every(([path]) => path.startsWith('/api/v2/integer/'))).toBe(true)
  } finally { wrapper.unmount() }
})

it('ordinary AC selection uses registered catalog and backup role, repeats new task without fixed grant scopes',async()=>{
  runtime.approved=false;runtime.ordinary=true
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:'41',revision:binding.launchId})
  let collected=0
  runtime.collect.mockImplementation(async()=>{collected++;return {status:'observed'}})
  api.mockImplementation(async path=>{
    const scope={site_id:41,launch_id:binding.launchId}
    if(path.startsWith('/api/v2/integer/catalog/devices?')) {
      expect(new URL(path,'http://localhost').searchParams.get('kind')).toBe('ac')
      return {...scope,
        items:[{device_id:21,name:'AC-East',kind:'ac',retired:false},{device_id:22,name:'not AC',kind:'switch',retired:false}],has_more:false,next_cursor:null}
    }
    if(path.startsWith('/api/v2/integer/catalog/devices/21?')) return {...scope,device:{device_id:21,name:'AC-East',kind:'ac',retired:false},
      addresses:{items:[{address_id:23,role:'PRIMARY',address:'192.0.2.23'},{address_id:24,role:'BACKUP',address:'192.0.2.24'}],has_more:false,next_cursor:null}}
    expect(path).toMatch(/^\/api\/v2\/integer\/catalog\/ac-mesh-link\/observations\?/)
    expect(new URL(path,'http://localhost').searchParams.get('address_id')).toBe('24')
    return {...scope,device_id:'21',address_id:'24',source_mode:'ac-mesh-link-verified-observations',
      task_state:collected?'COMPLETED':'NOT_STARTED',items:collected?[{received_ns:'1797897600123456789',device_clock:null,
        local_ap_name:'AP-2',peer_name:'MR-2',peer_mac:'00:11:22:33:44:55',local_mac:'66:77:88:99:aa:bb',
        reported_state:'Forwarding',rssi:-52,rx_packets:'123',tx_packets:'456'}]:[]}
  })
  const wrapper=shallowMount(AcMeshLinkPage,{props:{nativeOnly:true},global:{stubs:{
    ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
    ElSelect:{props:['modelValue'],emits:['update:modelValue'],template:'<div><slot/></div>'},
    ElOption:{props:['label'],template:'<span>{{label}}</span>'},
    NcDataTable:{props:['data'],template:'<div class="facts">{{data[0].peer_name}}</div>'},
  }}})
  try{
    await flushPromises()
    expect(wrapper.text()).toContain('AC-East');expect(wrapper.text()).not.toContain('not AC')
    const vm=wrapper.vm as unknown as {native:{selectController:(value:string)=>Promise<void>;addressId:{value:string};collect:()=>Promise<void>;canCollect:{value:boolean}}}
    await vm.native.selectController('21');await flushPromises()
    vm.native.addressId.value='24';await flushPromises()
    expect(wrapper.text()).toContain('192.0.2.24 (BACKUP)')
    expect(vm.native.canCollect.value).toBe(true)
    await vm.native.collect();await flushPromises()
    expect(vm.native.canCollect.value).toBe(true)
    await vm.native.collect();await flushPromises()
    expect(runtime.collect).toHaveBeenCalledTimes(2)
    expect(runtime.collect).toHaveBeenCalledWith({operation:'ac-mesh-link',deviceId:'21',addressId:'24'})
  } finally {wrapper.unmount()}
})

it('reads the matching AC MESH batch receipt into the formal page evidence bar', async () => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: binding.siteId, revision: binding.launchId, display_name: 'fixture' })
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) return {
      site_id: 41, launch_id: binding.launchId, device: { device_id: 21, name: 'AC-West', kind: 'ac' },
      addresses: { items: [{ address_id: 23, role: 'PRIMARY', address: '192.0.2.23' }], has_more: false, next_cursor: null },
    }
    return { site_id: '41', launch_id: binding.launchId, device_id: '21', address_id: '23',
      source_mode: 'ac-mesh-link-verified-observations', task_state: 'COMPLETED', items: [] }
  })
  const wrapper = shallowMount(AcMeshLinkPage, { props: { nativeOnly: true }, global: { stubs: {
    ElButton: { props: ['disabled'], template: '<button :disabled="disabled"><slot/></button>' },
    NcDataTable: { props: ['data'], template: '<div class="facts"></div>' },
  } } })
  try {
    await flushPromises()
    const vm = wrapper.vm as unknown as { native: { refreshAfterBatch: (result: unknown) => Promise<void> } }
    await vm.native.refreshAfterBatch({
      status: 'completed',
      items: [{ device_id: '21', address_id: '23', role: 'PRIMARY', address: '192.0.2.23', status: 'observed',
        task_id: '71', session_id: '81', fact_count: 2, raw_receipt_sha256: 'b'.repeat(64) }],
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="native-ac-mesh-evidence"]').text()).toContain('Task 71 · Session 81 · Facts 2')
    expect(wrapper.get('[data-testid="native-ac-mesh-evidence"]').text()).toContain(`Raw receipt SHA-256 ${'b'.repeat(64)}`)
  } finally { wrapper.unmount() }
})
