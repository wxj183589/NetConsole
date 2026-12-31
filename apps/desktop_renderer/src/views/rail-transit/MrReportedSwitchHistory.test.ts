// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { apiRequest } from '../../api/client'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import MrReportedSwitchHistory from './MrReportedSwitchHistory.vue'
import NcDataTable from '../../components/table/NcDataTable.vue'

const NcStatusTag = defineComponent({
  props: { status: { type: String, default: '' }, label: { type: String, default: '' } },
  template: '<span>{{ label || status || "未知" }}</span>',
})

const binding={siteId:'41',launchId:'a'.repeat(32)}
const snapshot=(runs:unknown[]=[])=>({model:'netconsole-v2-integer',schema_version:1,site_id:41,launch_id:binding.launchId,state:'OPEN',
  availability:'PARTIAL',terminal_for_launch:false,aggregate_start_available:false,coverage:'CURRENT_HOST_BOUND_ONLY',
  owners:Object.fromEntries(['quick_ping','syslog','heartbeat','fit_ap_optical','switch_lldp','switch_port_inventory','ac_fit_ap_resources','mr_mesh_link','ac_mesh_link','config_snapshot','device_diagnostic'].map(name=>[name,
    name==='mr_mesh_link'?{configured:true,state:'RUNNING',drain:'NOT_PROBED'}:{configured:false,state:'NOT_CONFIGURED',drain:'NOT_CONFIGURED'}])),
  quick_ping_task:{status:'NOT_BOUND',task:null},other_runs:runs})

const runtime=vi.hoisted(()=>({collect:vi.fn(),recover:vi.fn(),download:vi.fn()}))
vi.mock('../../platform/runtime',async original=>({
  ...await original<typeof import('../../platform/runtime')>(),
  getRuntimeConfig:()=>({integerPersistentReadOnly:binding,v2RuntimeCollectionOperations:['mr-mesh-switch-history']}),
  getPlatformRuntimeStatus:()=>({state:'ready'}),
  downloadBackendResource:runtime.download,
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
  let wrong:'target'|'window'|'entry-address'|'end-exclusive'|'cursor'|undefined
  const original='device reported switch table\n'
  const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(original))),b=>b.toString(16).padStart(2,'0')).join('')
  let tampered=false
  vi.stubGlobal('fetch',vi.fn(async()=>new Response(tampered?'changed':original,{headers:{'cache-control':'no-store','x-netconsole-raw-receipt-sha256':'a'.repeat(64),'x-netconsole-raw-payload-sha256':digest}})))
  vi.mocked(apiRequest).mockImplementation(async path=>{
    if(path.startsWith('/api/v2/integer/unattended/tasks'))return snapshot()
    const url=new URL(path,'http://localhost')
    const rawOnly=url.searchParams.get('outcome')==='RAW_ONLY'
    expect(url.pathname).toBe('/api/v2/integer/history-index/mr-mesh-switch-history')
    expect(url.searchParams.get('device_id')).toBe('31')
    expect(url.searchParams.get('address_id')).toBe('44')
    expect(url.searchParams.get('role')).toBe('BACKUP')
    const from=url.searchParams.get('from_ns')!,before=url.searchParams.get('before_ns')!
    const received=wrong==='end-exclusive'?before:String(BigInt(from)+1n)
    const hasMore=wrong==='cursor'
    return {site_id:'41',launch_id:binding.launchId,device_id:wrong==='target'?'32':'31',address_id:'44',role:'BACKUP',
      from_ns:wrong==='window'?String(BigInt(from)-1n):from,before_ns:before,
      operation:'MR_MESH_SWITCH_HISTORY',evidence:rawOnly?'NATIVE_LOCAL_SOURCE_TASKS_RAW_ONLY_RECONCILED':'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',
      has_more:hasMore,next_cursor:hasMore?{received_ns:received,task_id:9}:null,
      items:[{site_id:41,device_id:31,address_id:44,observed_address:wrong==='entry-address'?'192.0.2.45':target.address,terminal_at_ns:received,task_id:9,session_id:11,received_ns:received,historical_role:'BACKUP',origin:'NATIVE_CAPTURE',source_id:1,generation_id:1,raw_receipt_sha256:'a'.repeat(64),raw_sha256:digest,
        observation_semantics:rawOnly?'RAW_ONLY_UNPARSED':'DEVICE_REPORTED_SWITCH_HISTORY',observations:rawOnly?[]:[{ordinal:1,peer_name:'AP',peer_mac:'bc5a-3457-cdef',reported_role:'A',
          reported_reason:'Better RSSI',in_rssi:54,out_rssi:0,reported_switched_at:'12-31 23:59:59',reported_active_time:'00h 00m 07s',
          event_at_ns:null,ap_device_id:null,ap_identity_state:'UNKNOWN'}]}]}
  })
  const wrapper=shallowMount(MrReportedSwitchHistory,{props:{target},global:{stubs:{'el-button':{template:'<button @click="$emit(\'click\')"><slot/></button>'},'el-alert':{props:['title'],template:'<p>{{title}}</p>'},'el-select':true,'el-option':true,'el-empty':true,NcStatusTag}}})
  await flushPromises()
  expect((wrapper.findComponent(NcDataTable) as unknown as {props(key:string):unknown[]}).props('data')[0]).toMatchObject({reported_switched_at:'12-31 23:59:59',event_at_ns:null,ap_device_id:null})
  runtime.download.mockResolvedValueOnce({status:'saved'})
  await wrapper.get('[data-testid="mr-switch-history-save-raw"]').trigger('click');await flushPromises()
  expect(runtime.download).toHaveBeenCalledWith({apiPath:'/api/v2/integer/tasks/history/9/raw',query:{site_id:'41',requested_launch_id:binding.launchId,session_id:'11',receipt_sha256:'a'.repeat(64)},suggestedName:'NetConsole-V2-MR-Switch-History-9.raw',filters:[{name:'原始命令响应',extensions:['raw']}]})
  expect(wrapper.get('[data-testid="mr-switch-history-save-status"]').text()).toContain('已核证并保存完整原始响应')
  await wrapper.get('[data-testid="mr-switch-history-collect"]').trigger('click');await flushPromises()
  expect(runtime.collect).toHaveBeenCalledWith({operation:'mr-mesh-switch-history',deviceId:'31',addressId:'44'})
  await wrapper.get('[data-testid="mr-switch-history-raw"]').trigger('click');await flushPromises()
  await vi.waitFor(()=>expect(wrapper.text()).toContain(original.trim()))
  tampered=true
  await wrapper.get('[data-testid="mr-switch-history-raw"]').trigger('click');await flushPromises()
  expect(wrapper.text()).not.toContain(original.trim())
  await vi.waitFor(()=>expect(wrapper.text()).toContain('原始响应摘要不符'))
  wrong='target'
  await wrapper.get('[data-testid="mr-switch-history-collect"]').trigger('click');await flushPromises()
  expect(wrapper.findComponent(NcDataTable).exists()).toBe(false)
  expect(wrapper.text()).toContain('返回的切换历史证据不完整')
  const queryButton=wrapper.findAll('button').find(button=>button.text()==='读取切换历史')!
  for(const [failure,message] of [['window','接收时间范围不匹配'],['entry-address','命令范围、时间或顺序无效'],
    ['end-exclusive','命令范围、时间或顺序无效'],['cursor','分页游标不匹配']] as const){
    wrong=failure
    await queryButton.trigger('click');await flushPromises()
    expect(wrapper.text()).toContain(message)
    expect(wrapper.findComponent(NcDataTable).exists()).toBe(false)
    expect(wrapper.find('[data-testid="mr-switch-history-raw"]').exists()).toBe(false)
  }
  wrong=undefined;tampered=false
  runtime.collect.mockResolvedValueOnce({status:'raw_only'})
  await wrapper.get('[data-testid="mr-switch-history-collect"]').trigger('click');await flushPromises()
  expect(wrapper.findComponent(NcDataTable).exists()).toBe(false)
  expect(wrapper.text()).toContain('仅原始，未确认结构化记录')
  expect(vi.mocked(apiRequest).mock.calls.some(([url])=>url.includes('outcome=RAW_ONLY'))).toBe(true)
  runtime.download.mockResolvedValueOnce({status:'cancelled'})
  await wrapper.get('[data-testid="mr-switch-history-save-raw"]').trigger('click');await flushPromises()
  expect(wrapper.get('[data-testid="mr-switch-history-save-status"]').text()).toContain('已取消保存')
  await wrapper.get('[data-testid="mr-switch-history-raw"]').trigger('click');await flushPromises()
  await vi.waitFor(()=>expect(wrapper.text()).toContain(original.trim()))
  wrapper.unmount()
})

it('keeps verified switch History after a same-window refresh fails',async()=>{
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:binding.siteId,revision:binding.launchId,display_name:'fixture'})
  const target={deviceId:'31',addressId:'44',role:'BACKUP',name:'MR',address:'192.0.2.44'}
  const window={from:'2026-12-20T00:00:00.000Z',before:'2026-12-20T01:00:00.000Z'}
  let fail=false
  vi.mocked(apiRequest).mockImplementation(async path=>{
    const query=new URL(path,'http://localhost').searchParams
    if(fail)throw Error('temporary switch history failure')
    const from=query.get('from_ns')!,received=String(BigInt(from)+1n)
    return {site_id:41,launch_id:binding.launchId,device_id:31,address_id:44,role:'BACKUP',from_ns:from,before_ns:query.get('before_ns'),
      operation:'MR_MESH_SWITCH_HISTORY',evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',has_more:false,next_cursor:null,
      items:[{site_id:41,device_id:31,address_id:44,observed_address:target.address,task_id:9,session_id:10,received_ns:received,terminal_at_ns:received,
        historical_role:'BACKUP',origin:'NATIVE_CAPTURE',source_id:1,generation_id:1,raw_receipt_sha256:'a'.repeat(64),raw_sha256:'b'.repeat(64),
        observation_semantics:'DEVICE_REPORTED_SWITCH_HISTORY',observations:[{ordinal:1,peer_name:'AP',peer_mac:'bc5a-3457-cdef',reported_role:'A',
          reported_reason:'Better RSSI',in_rssi:54,out_rssi:0,reported_switched_at:'12-31 23:59:59',reported_active_time:'00h 00m 07s',
          event_at_ns:null,ap_device_id:null,ap_identity_state:'UNKNOWN'}]}]}
  })
  const wrapper=shallowMount(MrReportedSwitchHistory,{props:{target,historyOnly:true,fixedWindow:window},global:{stubs:{
    'el-button':{emits:['click'],template:'<button @click="$emit(\'click\')"><slot/></button>'},'el-alert':{props:['title'],template:'<p>{{title}}</p>'},
    'el-select':true,'el-option':true,'el-empty':true,NcStatusTag,
  }}})
  await flushPromises()
  const rows=()=>((wrapper.findComponent(NcDataTable) as unknown as {props(key:string):unknown[]}).props('data'))
  expect(rows()).toHaveLength(1)
  fail=true
  await wrapper.findAll('button').find(button=>button.text()==='读取切换历史')!.trigger('click');await flushPromises()
  expect(rows()).toHaveLength(1)
  expect(wrapper.text()).toContain('temporary switch history failure')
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
    return {site_id:41,launch_id:binding.launchId,device_id:q.get('device_id'),address_id:q.get('address_id'),role:q.get('role'),
      from_ns:q.get('from_ns'),before_ns:q.get('before_ns'),operation:'MR_MESH_SWITCH_HISTORY',
      evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',has_more:false,next_cursor:null,items:[]}
  })
  const wrapper=shallowMount(MrReportedSwitchHistory,{props:{target},global:{stubs:{
    'el-button':{props:['disabled'],template:'<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>'},
    'el-alert':{props:['title'],template:'<p>{{title}}</p>'},'el-empty':true,NcStatusTag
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


it('archive reads exact original command receive window and same-ns pages only, no collection or status polling, clears on stale scope',async()=>{
  vi.useFakeTimers();setSiteContextMode('v2-product');setActiveSiteContext({site_id:binding.siteId,revision:binding.launchId})
  const target={deviceId:'31',addressId:'44',role:'BACKUP',name:'MR',address:'192.0.2.44'}
  const window={from:'2026-12-20T00:00:00.000Z',before:'2026-12-20T01:00:00.000Z'}
  const ns=(iso:string)=>String(BigInt(Date.parse(iso))*1_000_000n)
  let defer=false,finish!:()=>void,oldSignal:AbortSignal|undefined,tampered=false,failNext=false
  let restoreDigest: (()=>void)|undefined
  const firstPageRaw='fixture first page switch response'
  const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(firstPageRaw))
  const digestHex=Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,'0')).join('')
  vi.mocked(apiRequest).mockImplementation(async(path,options)=>{
    const q=new URL(path,'http://localhost').searchParams
    expect(path).toContain('/history-index/mr-mesh-switch-history?');expect(q.get('device_id')).toBe('31');expect(q.get('address_id')).toBe('44');expect(q.get('role')).toBe('BACKUP')
    const from=q.get('from_ns')!,before=q.get('before_ns')!,received=String(BigInt(from)+1n),rawOnly=q.get('outcome')==='RAW_ONLY'
    if(defer){oldSignal=options?.signal??undefined;await new Promise<void>(r=>{finish=r})}
    const sameWindow=from===ns(window.from),next=q.has('after_task_id')
    if(next){
      expect(q.get('after_ns')).toBe(received);expect(q.get('after_task_id')).toBe('4')
      if(failNext)throw Error('Fixture history page unavailable')
    }
    const command=(task_id:number)=>({site_id:41,device_id:31,address_id:44,observed_address:target.address,task_id,session_id:10+task_id,received_ns:received,terminal_at_ns:received,historical_role:'BACKUP',origin:'NATIVE_CAPTURE',source_id:1,generation_id:1,raw_receipt_sha256:'a'.repeat(64),raw_sha256:digestHex,
      observation_semantics:rawOnly?'RAW_ONLY_UNPARSED':'DEVICE_REPORTED_SWITCH_HISTORY',observations:rawOnly?[]:[{ordinal:1,peer_name:'AP '+task_id,peer_mac:'bc5a-3457-cdef',reported_role:'A',reported_reason:'Better RSSI',in_rssi:54,out_rssi:0,reported_switched_at:'12-31 23:59:59',reported_active_time:'00h 00m 07s',event_at_ns:null,ap_device_id:null,ap_identity_state:'UNKNOWN'}]})
    return {site_id:41,launch_id:binding.launchId,device_id:31,address_id:44,role:'BACKUP',operation:'MR_MESH_SWITCH_HISTORY',from_ns:tampered?String(BigInt(from)-1n):from,before_ns:before,evidence:rawOnly?'NATIVE_LOCAL_SOURCE_TASKS_RAW_ONLY_RECONCILED':'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',
      items:!sameWindow?[]:next?[command(5)]:[1,2,3,4].map(command),has_more:sameWindow&&!next,next_cursor:sameWindow&&!next?{received_ns:received,task_id:4}:null}
  })
  const wrapper=shallowMount(MrReportedSwitchHistory,{props:{target,historyOnly:true,fixedWindow:window},global:{stubs:{'el-button':{emits:['click'],template:'<button @click="$emit(\'click\')"><slot/></button>'},'el-alert':{props:['title'],template:'<p>{{title}}</p>'},'el-select':{props:['modelValue'],template:`<select :value="modelValue" @change="$emit('update:modelValue',$event.target.value);$emit('change')"><slot/></select>`},'el-option':{props:['label','value'],template:'<option :value="value">{{label}}</option>'},'el-empty':true,NcStatusTag}}})
  try{
    await flushPromises()
    expect(wrapper.find('[data-testid="mr-switch-history-collect"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="mr-switch-history-task-refresh"]').exists()).toBe(false)
    const initial=new URL(String(vi.mocked(apiRequest).mock.calls[0][0]),'http://localhost').searchParams
    expect(initial.get('from_ns')).toBe(ns(window.from));expect(initial.get('before_ns')).toBe(ns(window.before))
    const rows=()=>(wrapper.findComponent(NcDataTable) as unknown as {props(key:string):unknown[]}).props('data') as Array<{peer_name:string;reported_switched_at:string;event_at_ns:null}>
    expect(rows().map(row=>row.peer_name)).toEqual(['AP 1','AP 2','AP 3','AP 4'])
    expect(rows().every(row=>row.reported_switched_at==='12-31 23:59:59'&&row.event_at_ns===null)).toBe(true)
    let rawSignal: AbortSignal|null|undefined
    vi.stubGlobal('fetch',vi.fn(async (_url: RequestInfo | URL, options?:RequestInit)=>{
      rawSignal=options?.signal
      return new Response(firstPageRaw,{headers:{'cache-control':'no-store','x-netconsole-raw-receipt-sha256':'a'.repeat(64),'x-netconsole-raw-payload-sha256':digestHex}})
    }))
    const rawButtons = () => wrapper.findAll('[data-testid="mr-switch-history-raw"]')
    const commandRows = () => wrapper.findAll('div.switch-actions').slice(1)
    await rawButtons()[1]!.trigger('click')
    await vi.waitFor(() => expect(wrapper.text()).toContain(firstPageRaw))
    expect(commandRows()[1]!.text()).toContain('Task 2 · Session 12')
    expect(commandRows()[1]!.get('pre').text()).toBe(firstPageRaw)
    expect(commandRows()[0]!.find('pre').exists()).toBe(false)

    failNext=true
    await wrapper.findAll('button').find(b=>b.text()==='下一页')!.trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('Fixture history page unavailable')
    expect(rows().map(row=>row.peer_name)).toEqual(['AP 1','AP 2','AP 3','AP 4'])
    expect(commandRows()[1]!.get('pre').text()).toBe(firstPageRaw)
    failNext=false
    await wrapper.findAll('button').find(b=>b.text()==='下一页')!.trigger('click');await flushPromises()
    expect(rows().map(row=>row.peer_name)).toEqual(['AP 5'])
    expect(wrapper.text()).not.toContain(firstPageRaw)
    await wrapper.findAll('button').find(b=>b.text()==='上一页')!.trigger('click');await flushPromises()

    let finishDigest!: (value:ArrayBuffer)=>void
    const delayDigest=vi.spyOn(crypto.subtle,'digest').mockImplementationOnce(()=>new Promise(resolve=>{finishDigest=resolve}))
    restoreDigest=()=>delayDigest.mockRestore()
    await rawButtons()[0]!.trigger('click');await flushPromises()
    expect(delayDigest).toHaveBeenCalledOnce()
    defer=true
    await wrapper.findAll('button').find(b=>b.text()==='下一页')!.trigger('click');await flushPromises()
    expect(rawSignal?.aborted).toBe(true)
    const rawEnabledWhilePaging=wrapper.findAll('[data-testid="mr-switch-history-raw"]').some(button=>button.attributes('disabled')===undefined)
    defer=false;finish();await flushPromises()
    expect(rows().map(row=>row.peer_name)).toEqual(['AP 5'])
    finishDigest(digest);await flushPromises()
    expect(wrapper.text()).not.toContain(firstPageRaw)
    expect(rawEnabledWhilePaging).toBe(false)
    await wrapper.findAll('button').find(b=>b.text()==='上一页')!.trigger('click');await flushPromises()
    expect(rows()).toHaveLength(4)
    const calls=vi.mocked(apiRequest).mock.calls.length
    await vi.advanceTimersByTimeAsync(11000);expect(vi.mocked(apiRequest).mock.calls).toHaveLength(calls)
    let finishSave!: (result:{status:'saved'})=>void
    runtime.download.mockImplementationOnce(()=>new Promise(resolve=>{finishSave=resolve}))
    await wrapper.findAll('[data-testid="mr-switch-history-save-raw"]')[1].trigger('click');await flushPromises()
    expect(runtime.download).toHaveBeenCalledWith(expect.objectContaining({apiPath:'/api/v2/integer/tasks/history/2/raw',query:expect.objectContaining({session_id:'12',receipt_sha256:'a'.repeat(64)})}))
    defer=true
    await wrapper.findAll('button').find(b=>b.text()==='下一页')!.trigger('click');await flushPromises()
    defer=false;await wrapper.setProps({fixedWindow:{from:'2026-12-21T00:00:00.000Z',before:'2026-12-21T01:00:00.000Z'}});await flushPromises()
    expect(oldSignal?.aborted).toBe(true);finish();finishSave({status:'saved'});await flushPromises()
    expect(wrapper.find('[data-testid="mr-switch-history-save-status"]').exists()).toBe(false)
    expect(wrapper.findComponent(NcDataTable).exists()).toBe(false)
    tampered=true;await wrapper.setProps({fixedWindow:window});await flushPromises()
    expect(wrapper.text()).toContain('切换历史接收时间范围不匹配')
    expect(wrapper.findComponent(NcDataTable).exists()).toBe(false)
    expect(runtime.collect).not.toHaveBeenCalled()
    await wrapper.setProps({fixedWindow:undefined});await flushPromises()
    expect(wrapper.find('[data-testid="mr-switch-history-raw"]').exists()).toBe(false)
  }finally{restoreDigest?.();wrapper.unmount()}
})
