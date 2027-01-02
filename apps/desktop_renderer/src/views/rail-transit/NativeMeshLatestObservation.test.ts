// @vitest-environment happy-dom
import { flushPromises,shallowMount } from '@vue/test-utils'
import { afterEach,expect,it,vi } from 'vitest'
import { clearSiteContext,setActiveSiteContext,setSiteContextMode } from '../../stores/siteContext'
import NativeMeshLatestObservation from './NativeMeshLatestObservation.vue'

const mocks=vi.hoisted(()=>({api:vi.fn(),save:vi.fn()}))
vi.mock('../../api/client',async original=>({...await original<typeof import('../../api/client')>(),apiRequest:mocks.api}))
vi.mock('../../platform/runtime',async original=>({...await original<typeof import('../../platform/runtime')>(),
  getRuntimeConfig:()=>({integerPersistentReadOnly:{siteId:'8',launchId:'a'.repeat(32)}}),downloadBackendResource:mocks.save}))
afterEach(()=>{clearSiteContext();setSiteContextMode('legacy');vi.unstubAllGlobals();vi.resetAllMocks()})
it('shows cold latest durable command, then newer RAW_ONLY instead of old observations; failed read clears stale latest',async()=>{
  const launch='a'.repeat(32)
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:'8',revision:launch,display_name:'fixture'})
  const target={deviceId:'11',addressId:'21',address:'192.0.2.21',name:'MR',role:'BACKUP'}
  let mode:'observed'|'raw'|'error'|'missing'='observed'
  const payload='device reported response'
  const sha=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(payload))),b=>b.toString(16).padStart(2,'0')).join('')
  mocks.api.mockImplementation(async path=>{
    const url=new URL(path,'http://localhost')
    expect(url.pathname).toBe('/api/v2/integer/history-index/mr-mesh/latest')
    expect(url.searchParams.get('device_id')).toBe('11')
    expect(url.searchParams.get('address_id')).toBe('21')
    expect(url.searchParams.get('role')).toBe('BACKUP')
    if(mode==='error')throw Error('Raw changed')
    const base={site_id:8,launch_id:launch,device_id:11,address_id:21,role:'BACKUP',operation:'MR_MESH_LINK',
      coverage:'LATEST_NATIVE_OBSERVED_OR_RAW_ONLY_COMMAND_NOT_LIVE_LINK_STATE'}
    if(mode==='missing')return {...base,command:null,outcome:null,fact_count:null,evidence:'NATIVE_LOCAL_SOURCE_NO_VERIFIED_COMMAND'}
    return {...base,outcome:mode==='raw'?'RAW_ONLY':'OBSERVED',fact_count:mode==='raw'?null:1,
      evidence:mode==='raw'?'NATIVE_LOCAL_SOURCE_TASKS_RAW_ONLY_RECONCILED':'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',
      command:{site_id:8,device_id:11,address_id:21,historical_role:'BACKUP',observed_address:target.address,
        task_id:mode==='raw'?73:71,session_id:mode==='raw'?74:72,source_id:1,generation_id:2,origin:'NATIVE_CAPTURE',
        observation_semantics:mode==='raw'?'RAW_ONLY_UNPARSED':'OBSERVATION_ONLY',received_ns:'1797897600123456789',terminal_at_ns:'1797897600123456789',
        raw_sha256:sha,raw_receipt_sha256:'a'.repeat(64),original_receipt_sha256:'a'.repeat(64),observations:mode==='raw'?[]:[
          {ordinal:1,peer_name:'COLD AP',peer_mac:'AA',bssid:'BB',interface:'wlan0',reported_link_state:'Active',rssi:33,radio_mode:'ax',reported_online_time:'4s'}
        ]}}
  })
  vi.stubGlobal('fetch',vi.fn(async input=>{
    expect(String(input)).toContain('/mr-mesh/73/result/raw')
    return new Response(payload,{headers:{'cache-control':'no-store','x-netconsole-raw-receipt-sha256':'a'.repeat(64),'x-netconsole-raw-payload-sha256':sha}})
  }))
  const wrapper=shallowMount(NativeMeshLatestObservation,{props:{operation:'MR_MESH_LINK',target},global:{stubs:{
    ElButton:{template:'<button @click="$emit(\'click\')"><slot/></button>'},ElAlert:{props:['title'],template:'<p>{{title}}</p>'},
    NcDataTable:{props:['data'],template:'<p data-testid="latest-facts">{{data[0].peer_name}} {{data[0].rssi}}</p>'}}}})
  try{
    await flushPromises()
    expect(wrapper.get('[data-testid="latest-facts"]').text()).toContain('COLD AP 33')
    expect(wrapper.text()).toContain('不代表此刻实时链路')
    mode='raw';await wrapper.setProps({refreshKey:'73/RAW_ONLY'});await flushPromises()
    expect(wrapper.find('[data-testid="latest-facts"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="mesh-latest-summary"]').text()).toContain('仅原始响应，未确认结构化事实')
    await wrapper.get('[data-testid="mesh-latest-raw"]').trigger('click');await flushPromises()
    await vi.waitFor(()=>expect(wrapper.text()).toContain(payload))
    mode='error';await wrapper.get('[data-testid="mesh-latest-refresh"]').trigger('click');await flushPromises()
    expect(wrapper.find('[data-testid="mesh-latest-summary"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Raw changed')
    mode='missing';await wrapper.get('[data-testid="mesh-latest-refresh"]').trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('暂无已核证的本机命令')
  }finally{wrapper.unmount()}
})

it('loads exact cycle terminal RAW_ONLY instead of any newer unrelated latest command, then saves its complete response',async()=>{
  const launch='a'.repeat(32)
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:'8',revision:launch,display_name:'fixture'})
  const exact={siteId:'8',launchId:launch,deviceId:'11',addressId:'21',address:'192.0.2.21',role:'BACKUP' as const,
    operation:'AC_MESH_LINK' as const,taskId:'73',sessionId:'74',receiptSha256:'a'.repeat(64),outcome:'RAW_ONLY' as const,factCount:null}
  const payload='cycle command original response'
  const sha=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(payload))),b=>b.toString(16).padStart(2,'0')).join('')
  mocks.api.mockImplementation(async path=>{
    const url=new URL(path,'http://localhost')
    expect(url.pathname).toBe('/api/v2/integer/history-index/ac-mesh/73/result')
    expect(url.searchParams.get('session_id')).toBe('74');expect(url.searchParams.get('receipt_sha256')).toBe(exact.receiptSha256)
    return {site_id:8,launch_id:launch,device_id:11,address_id:21,role:'BACKUP',operation:'AC_MESH_LINK',outcome:'RAW_ONLY',fact_count:null,
      evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_ONLY_RECONCILED',
      command:{site_id:8,device_id:11,address_id:21,historical_role:'BACKUP',observed_address:exact.address,task_id:73,session_id:74,source_id:1,generation_id:2,origin:'NATIVE_CAPTURE',
        observation_semantics:'RAW_ONLY_UNPARSED',received_ns:'1797897600123456789',terminal_at_ns:'1797897600123456789',
        raw_sha256:sha,raw_receipt_sha256:exact.receiptSha256,original_receipt_sha256:exact.receiptSha256,observations:[]}}
  })
  vi.stubGlobal('fetch',vi.fn(async input=>{
    expect(String(input)).toContain('/ac-mesh/73/result/raw')
    return new Response(payload,{headers:{'cache-control':'no-store','x-netconsole-raw-receipt-sha256':exact.receiptSha256,'x-netconsole-raw-payload-sha256':sha}})
  }))
  mocks.save.mockResolvedValue({status:'saved'})
  const wrapper=shallowMount(NativeMeshLatestObservation,{props:{operation:'AC_MESH_LINK',exact},global:{stubs:{
    ElButton:{template:'<button @click="$emit(\'click\')"><slot/></button>'},ElAlert:{props:['title'],template:'<p>{{title}}</p>'}}}})
  try{
    await flushPromises()
    expect(wrapper.text()).toContain('本周期最近已核证命令')
    expect(wrapper.get('[data-testid="mesh-latest-summary"]').text()).toContain('仅原始响应')
    await wrapper.get('[data-testid="mesh-latest-raw"]').trigger('click');await vi.waitFor(()=>expect(wrapper.text()).toContain(payload))
    await wrapper.findAll('button').find(button=>button.text()==='保存完整原始响应')!.trigger('click');await flushPromises()
    expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({apiPath:'/api/v2/integer/history-index/ac-mesh/73/result/raw',query:expect.objectContaining({session_id:'74',receipt_sha256:exact.receiptSha256})}))
    expect(wrapper.text()).toContain('完整原始响应已保存')
    vi.stubGlobal('fetch',vi.fn().mockRejectedValue(new Error('offline')))
    await wrapper.get('[data-testid="mesh-latest-raw"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('pre').text()).toContain(payload)
    expect(wrapper.html()).toContain('保留上次核证')
    setActiveSiteContext({site_id:'9',revision:'b'.repeat(32)});await flushPromises()
    expect(wrapper.find('[data-testid="mesh-latest"]').exists()).toBe(false)
  }finally{wrapper.unmount()}
})
