// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { apiRequest } from '../../api/client'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import MrReportedSwitchHistory from './MrReportedSwitchHistory.vue'
import NcDataTable from '../../components/table/NcDataTable.vue'

const binding={siteId:'41',launchId:'a'.repeat(32)}
const snapshot=(runs:unknown[]=[])=>({model:'netconsole-v2-integer',schema_version:1,site_id:41,launch_id:binding.launchId,state:'OPEN',
  availability:'PARTIAL',terminal_for_launch:false,aggregate_start_available:false,coverage:'CURRENT_HOST_BOUND_ONLY',
  owners:Object.fromEntries(['quick_ping','syslog','heartbeat','fit_ap_optical','switch_lldp','switch_port_inventory','ac_fit_ap_resources','mr_mesh_link','ac_mesh_link','config_snapshot'].map(name=>[name,
    name==='mr_mesh_link'?{configured:true,state:'RUNNING',drain:'NOT_PROBED'}:{configured:false,state:'NOT_CONFIGURED',drain:'NOT_CONFIGURED'}])),
  quick_ping_task:{status:'NOT_BOUND',task:null},other_runs:runs})

const runtime=vi.hoisted(()=>({collect:vi.fn(),recover:vi.fn()}))
vi.mock('../../platform/runtime',async original=>({
  ...await original<typeof import('../../platform/runtime')>(),
  getRuntimeConfig:()=>({integerPersistentReadOnly:binding,v2RuntimeCollectionOperations:['mr-mesh-switch-history']}),
  getPlatformRuntimeStatus:()=>({state:'ready'}),
  getPlatformAdapter:()=>({requestV2NativeCollection:runtime.collect,recoverV2NativeCollection:runtime.recover}),
  onPlatformRuntimeStatusChanged:()=>()=>undefined,
}))
vi.mock('../../api/client',async original=>({...await original<typeof import('../../api/client')>(),apiRequest:vi.fn()}))
afterEach(()=>{clearSiteContext();setSiteContextMode('legacy');vi.resetAllMocks();vi.unstubAllGlobals();vi.useRealTimers()})

it('reads actual reported device-clock text, requests the distinct native operation and rejects a wrong source scope',async()=>{
  setSiteContextMode('v2-product')
  setActiveSiteContext({site_id:binding.siteId,revision:binding.launchId,display_name:'fixture'})
  runtime.collect.mockResolvedValue({status:'observed'})
  const target={deviceId:'31',addressId:'44',role:'BACKUP',name:'MR',address:'192.0.2.44'}
  let wrong=false
  const original='device reported switch table\n'
  const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(original))),b=>b.toString(16).padStart(2,'0')).join('')
  let tampered=false
  vi.stubGlobal('fetch',vi.fn(async()=>new Response(tampered?'changed':original,{headers:{'cache-control':'no-store','x-netconsole-raw-receipt-sha256':'a'.repeat(64),'x-netconsole-raw-payload-sha256':digest}})))
  vi.mocked(apiRequest).mockImplementation(async path=>{
    if(path.startsWith('/api/v2/integer/unattended/tasks'))return snapshot()
    const url=new URL(path,'http://localhost')
    const peer=url.pathname.endsWith('mr-mesh-switch-history-return/observations')
    const rawOnly=url.searchParams.get('outcome')==='RAW_ONLY'
    expect(url.pathname).toBe('/api/v2/integer/history-index/'+(peer?'mr-mesh-switch-history-return/observations':'mr-mesh-switch-history'))
    expect(url.searchParams.get('device_id')).toBe('31')
    expect(url.searchParams.get('address_id')).toBe('44')
    expect(url.searchParams.get('role')).toBe('BACKUP')
    return {site_id:'41',launch_id:binding.launchId,device_id:wrong?'32':'31',address_id:'44',role:'BACKUP',
      operation:'MR_MESH_SWITCH_HISTORY',evidence:peer?'MACHINE_RETURN_TASKS_RAW_FACTS_RECONCILED':rawOnly?'NATIVE_LOCAL_SOURCE_TASKS_RAW_ONLY_RECONCILED':'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',has_more:false,next_cursor:null,
      items:[{task_id:9,session_id:11,received_ns:'1797897600123456789',historical_role:'BACKUP',origin:peer?'MACHINE_RETURN':'NATIVE_CAPTURE',source_id:peer?2:1,generation_id:peer?3:1,raw_receipt_sha256:'a'.repeat(64),raw_sha256:digest,
        observation_semantics:rawOnly?'RAW_ONLY_UNPARSED':'DEVICE_REPORTED_SWITCH_HISTORY',observations:rawOnly?[]:[{ordinal:1,peer_name:'AP',peer_mac:'bc5a-3457-cdef',reported_role:'A',
          reported_reason:'Better RSSI',in_rssi:54,out_rssi:0,reported_switched_at:'12-31 23:59:59',reported_active_time:'00h 00m 07s',
          event_at_ns:null,ap_device_id:null,ap_identity_state:'UNKNOWN'}]}]}
  })
  const wrapper=shallowMount(MrReportedSwitchHistory,{props:{target},global:{stubs:{'el-button':{template:'<button @click="$emit(\'click\')"><slot/></button>'},'el-alert':{props:['title'],template:'<p>{{title}}</p>'},'el-select':{props:['modelValue'],template:`<select :value="modelValue" @change="$emit('update:modelValue',$event.target.value);$emit('change')"><slot/></select>`},'el-option':{props:['label','value'],template:'<option :value="value">{{label}}</option>'},'el-empty':true}}})
  await flushPromises()
  expect((wrapper.findComponent(NcDataTable) as unknown as {props(key:string):unknown[]}).props('data')[0]).toMatchObject({reported_switched_at:'12-31 23:59:59',event_at_ns:null,ap_device_id:null})
  await wrapper.get('[data-testid="mr-switch-history-collect"]').trigger('click');await flushPromises()
  expect(runtime.collect).toHaveBeenCalledWith({operation:'mr-mesh-switch-history',deviceId:'31',addressId:'44'})
  await wrapper.get('[data-testid="mr-switch-history-raw"]').trigger('click');await flushPromises()
  await vi.waitFor(()=>expect(wrapper.text()).toContain(original.trim()))
  tampered=true
  await wrapper.get('[data-testid="mr-switch-history-raw"]').trigger('click');await flushPromises()
  expect(wrapper.text()).not.toContain(original.trim())
  await vi.waitFor(()=>expect(wrapper.text()).toContain('原始响应摘要不符'))
  wrong=true
  await wrapper.get('[data-testid="mr-switch-history-collect"]').trigger('click');await flushPromises()
  expect(wrapper.findComponent(NcDataTable).exists()).toBe(false)
  expect(wrapper.text()).toContain('返回的切换历史证据不完整')
  wrong=false;tampered=false
  await wrapper.findAll('select')[0]!.setValue('MACHINE_RETURN');await flushPromises()
  expect((wrapper.findComponent(NcDataTable) as unknown as {props(key:string):unknown[]}).props('data')[0]).toMatchObject({source_label:'其他电脑 · 来源 2 / 代次 3',reported_switched_at:'12-31 23:59:59'})
  await wrapper.get('[data-testid="mr-switch-history-raw"]').trigger('click');await flushPromises()
  await vi.waitFor(()=>expect(wrapper.text()).toContain(original.trim()))
  expect(vi.mocked(fetch).mock.calls.at(-1)?.[0]).toContain('mr-mesh-switch-history-return/9/raw')
  await wrapper.findAll('select')[0]!.setValue('NATIVE_CAPTURE');await flushPromises()
  runtime.collect.mockResolvedValueOnce({status:'raw_only'})
  await wrapper.get('[data-testid="mr-switch-history-collect"]').trigger('click');await flushPromises()
  expect(wrapper.findComponent(NcDataTable).exists()).toBe(false)
  expect(wrapper.text()).toContain('仅原始，未确认结构化记录')
  expect(vi.mocked(apiRequest).mock.calls.some(([url])=>url.includes('outcome=RAW_ONLY'))).toBe(true)
  await wrapper.get('[data-testid="mr-switch-history-raw"]').trigger('click');await flushPromises()
  await vi.waitFor(()=>expect(wrapper.text()).toContain(original.trim()))
  wrapper.unmount()
})

it('reopens an actual selected running switch-history task, stops exact identity, and never overlaps slow or stale status reads',async()=>{
  vi.useFakeTimers();setSiteContextMode('v2-product')
  setActiveSiteContext({site_id:binding.siteId,revision:binding.launchId,display_name:'fixture'})
  const target={deviceId:'31',addressId:'44',role:'BACKUP',name:'MR',address:'192.0.2.44'}
  const other={deviceId:'32',addressId:'45',role:'PRIMARY',name:'Other',address:'192.0.2.45'}
  let state='RUNNING',selected=target,slow=false,statusReads=0,finish!:()=>void,slowSignal:AbortSignal|undefined,fail=false,terminalStillOwned=false
  const actualRun=()=>({owner:'mr_mesh_switch_history',identity_origin:'HOST_BOUND_SESSION',run_id:null,session_id:82,
    selected_target:{device_id:Number(selected.deviceId),address_id:Number(selected.addressId)},tasks_binding:'READ',
    tasks:[{task_id:81,session_id:82,operation:'MR_MESH_SWITCH_HISTORY',state,outcome:state==='RAW_ONLY'?'RAW_ONLY':null,fact_count:null,individual_cancel_available:state==='RUNNING'||terminalStillOwned}]})
  vi.mocked(apiRequest).mockImplementation(async(path,options)=>{
    if(path.startsWith('/api/v2/integer/unattended/tasks/81/cancel?')){
      expect(options?.method).toBe('POST');expect(path).toContain('session_id=82');expect(path).toContain('operation=MR_MESH_SWITCH_HISTORY')
      return {site_id:41,launch_id:binding.launchId,task_id:81,session_id:82,operation:'MR_MESH_SWITCH_HISTORY',state:'RUNNING',drain:'DRAIN_PENDING'}
    }
    if(path.startsWith('/api/v2/integer/unattended/tasks?')){
      statusReads++
      const result=snapshot([actualRun()])
      if(fail)throw Error('read failed')
      if(slow){slowSignal=options?.signal??undefined;await new Promise<void>(resolve=>{finish=resolve})}
      return result
    }
    const q=new URL(path,'http://localhost').searchParams
    return {site_id:41,launch_id:binding.launchId,device_id:q.get('device_id'),address_id:q.get('address_id'),role:q.get('role'),operation:'MR_MESH_SWITCH_HISTORY',
      evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',has_more:false,next_cursor:null,items:[]}
  })
  const wrapper=shallowMount(MrReportedSwitchHistory,{props:{target},global:{stubs:{
    'el-button':{props:['disabled'],template:'<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>'},
    'el-alert':{props:['title'],template:'<p>{{title}}</p>'},'el-empty':true
  }}})
  try{
    await flushPromises()
    const start='[data-testid="mr-switch-history-collect"]',stop='[data-testid="mr-switch-history-stop"]'
    expect(wrapper.get('[data-testid="mr-switch-history-task-status"]').text()).toContain('RUNNING')
    expect(wrapper.get(start).attributes('disabled')).toBeDefined()
    await wrapper.get(start).trigger('click');expect(runtime.collect).not.toHaveBeenCalled()
    expect(wrapper.get(stop).attributes('disabled')).toBeUndefined()
    slow=true
    const count=statusReads
    await vi.advanceTimersByTimeAsync(1000);await flushPromises()
    expect(statusReads).toBe(count+1)
    await vi.advanceTimersByTimeAsync(3000);await flushPromises()
    expect(statusReads).toBe(count+1)
    // exact stop cancels the old in-flight status read before applying the
    // backend's drain acknowledgement; stale snapshots cannot replace it.
    slow=false
    await wrapper.get(stop).trigger('click');await flushPromises()
    expect(slowSignal?.aborted).toBe(true)
    finish();await flushPromises()
    expect(wrapper.text()).toContain('正在排空，请勿重复采集')
    expect(wrapper.get(start).attributes('disabled')).toBeDefined()
    // Reopen/switch to another target: same global owner remains occupied
    // but the old target's cancel control must not appear.
    await wrapper.setProps({target:other});await flushPromises()
    expect(wrapper.find(stop).exists()).toBe(false)
    expect(wrapper.get(start).attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('另一管理地址正在使用切换记录采集')
    selected=other;state='RAW_ONLY';terminalStillOwned=true
    await vi.advanceTimersByTimeAsync(1000);await flushPromises()
    expect(wrapper.get('[data-testid="mr-switch-history-task-status"]').text()).toContain('RAW_ONLY')
    expect(wrapper.get(start).attributes('disabled')).toBeDefined()
    terminalStillOwned=false
    await vi.advanceTimersByTimeAsync(1000);await flushPromises()
    expect(wrapper.get(start).attributes('disabled')).toBeUndefined()
    // Failed status read invalidates permission to start, not old evidence.
    fail=true
    await wrapper.get('[data-testid="mr-switch-history-task-refresh"]').trigger('click');await flushPromises()
    expect(wrapper.get(start).attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('当前任务状态未确认')
    fail=false
    await vi.advanceTimersByTimeAsync(1000);await flushPromises()
    expect(wrapper.get(start).attributes('disabled')).toBeUndefined()
    slow=true
    await wrapper.get('[data-testid="mr-switch-history-task-refresh"]').trigger('click');await flushPromises()
    slow=false;await wrapper.setProps({target:undefined});await flushPromises()
    expect(slowSignal?.aborted).toBe(true)
    finish();await flushPromises()
    expect(wrapper.find('[data-testid="mr-switch-history-task-status"]').exists()).toBe(false)
    expect(wrapper.get(start).attributes('disabled')).toBeDefined()
  }finally{wrapper.unmount()}
})
