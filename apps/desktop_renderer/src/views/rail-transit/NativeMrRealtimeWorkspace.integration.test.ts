// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { afterEach,expect,it,vi } from 'vitest'
import { setActiveSiteContext,setSiteContextMode,clearSiteContext } from '../../stores/siteContext'
import { defineComponent,h } from 'vue'
const m=vi.hoisted(()=>({api:vi.fn(),start:vi.fn(),download:vi.fn(),launch:'a'.repeat(32),scope:'8'}))
vi.mock('../../platform/runtime',()=>({
  getRuntimeConfig:()=>({hostType:'electron',v2MeshCycle:true,v2RuntimeCollectionOperations:['mr-mesh-link','ac-mesh-link','mr-channel-busy','mr-radio-statistics'],integerPersistentReadOnly:{siteId:m.scope,launchId:m.launch}}),
  getPlatformStatus:()=>({state:'ready'}),getPlatformRuntimeStatus:()=>({state:'ready'}),getPlatformAdapter:()=>({startV2MeshCycle:m.start}),
  resolveApiUrl:(path:string)=>new URL(path,'http://localhost').href,
  downloadBackendResource:m.download,onPlatformRuntimeStatusChanged:()=>()=>{},
}))
vi.mock('../../api/client',()=>({apiRequest:m.api}))
vi.mock('./OnlineMrRealtimeView.vue',()=>({default:{template:'<div data-testid="legacy">legacy</div>'}}))
vi.mock('./NativeMeshLatestObservation.vue',()=>({default:{props:['exact','operation'],template:'<div data-testid="verified-history">{{exact.deviceId}} {{exact.addressId}} {{exact.taskId}} {{exact.outcome}} {{exact.receiptSha256}}</div>'}}))
vi.mock('../devices/V2CollectionHistoryPanel.vue',()=>({default:{props:['operation','deviceId','addressId','addressRole','fixedWindow'],template:'<div data-testid="channel-busy-history">{{operation}} {{deviceId}} {{addressId}} {{addressRole}} {{fixedWindow.from}}</div>'}}))
import OnlineMrRealtimeEntry from './OnlineMrRealtimeEntry.vue'
const select=defineComponent({props:['modelValue','disabled'],emits:['update:modelValue'],template:'<select :disabled="disabled" :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><slot/></select>'})
const button=defineComponent({props:['disabled'],emits:['click'],template:'<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>'})
afterEach(()=>{setSiteContextMode('legacy');clearSiteContext();vi.clearAllMocks();vi.unstubAllGlobals()})
it.each([
  { operation: 'mr-channel-busy', historyOperation: 'MR_CHANNEL_BUSY', radioLabel: '周期 Channel Busy Radio' },
  { operation: 'mr-radio-statistics', historyOperation: 'MR_RADIO_STATISTICS', radioLabel: '周期 MR 射频统计 Radio' },
])('binds $operation to the selected Radio, history operation and exact stop', async ({ operation, historyOperation, radioLabel }) => {
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:'8',display_name:'Synthetic site',revision:m.launch})
  const binding={site_id:'8',launch_id:m.launch},cycleId='e'.repeat(32)
  const target={device_id:'21',address_id:'23',role:'BACKUP',address:'192.0.2.2',radio:2}
  const device={device_id:21,name:'Synthetic MR',kind:'mr',org_id:null,retired:false}
  const idle={...binding,state:'idle',active:false,cycle_id:null,target:null,period_seconds:null,rounds_started:0,rounds_completed:0,failure_reason:null,last:null}
  let state='idle'
  const current=()=>state==='idle'?idle:{...idle,state,active:state==='waiting',cycle_id:cycleId,target,period_seconds:30,rounds_started:1,rounds_completed:1,
    last:{task_id:'31',session_id:'32',outcome:'OBSERVED',fact_count:2,raw_receipt_sha256:'d'.repeat(64),observed_at_ns:'1766505600123456789'}}
  m.start.mockImplementation(async()=>{state='waiting';return {status:'accepted',cycleId}})
  m.api.mockImplementation(async(path:string,options:RequestInit={})=>{
    if(path.includes('/sessions?'))return {...binding,items:[],next_session_id:null}
    if(path.includes('/catalog/devices?')){expect(path).toContain('kind=mr');return {...binding,items:[device],has_more:false,next_cursor:null}}
    if(path.includes('/catalog/devices/21'))return {...binding,device,addresses:{items:[{address_id:23,role:'BACKUP',address:'192.0.2.2'}],has_more:false,next_cursor:null}}
    if(path.includes('/mesh-cycle/' + operation + '/stop?')){
      expect(path).toContain('cycle_id='+cycleId);expect(options.method).toBe('POST');state='stopped';return current()
    }
    if(path.includes('/mesh-cycle/' + operation + '?'))return current()
    if(path.includes('/mesh-cycle/mr-mesh-link?'))return idle
    throw Error('unexpected '+path)
  })
  const mountEntry=()=>mount(OnlineMrRealtimeEntry,{global:{stubs:{
    ElSelect:select,ElOption:{props:['label','value'],template:'<option :value="value">{{label}}</option>'},
    ElInput:true,ElInputNumber:true,ElButton:button,ElDatePicker:true,ElAlert:true
  }}})
  let wrapper=mountEntry()
  try{
    await flushPromises()
    await wrapper.get('[aria-label="设备类别"]').setValue(operation);await flushPromises()
    await wrapper.get('[aria-label="选择登记设备"]').setValue('21');await flushPromises()
    const start=wrapper.findAll('button').find(item=>item.text()==='启动周期采集')!
    expect(start.attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="mesh-cycle-add-target"]').exists()).toBe(false)
    await wrapper.get('[aria-label="' + radioLabel + '"]').setValue('2')
    await start.trigger('click');await flushPromises()
    expect(m.start).toHaveBeenCalledExactlyOnceWith({operation,target,periodSeconds:30})
    expect(wrapper.text()).toContain('192.0.2.2 · 备用 · Radio 2')
    wrapper.unmount()
    wrapper=mountEntry()
    await flushPromises()
    await wrapper.get('[aria-label="设备类别"]').setValue(operation);await flushPromises()
    expect(wrapper.text()).toContain('192.0.2.2 · 备用 · Radio 2')
    expect(m.start).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="verified-history"]').exists()).toBe(false)
    await wrapper.get('[data-testid="mesh-cycle-history-target"]').trigger('click')
    await wrapper.get('[data-testid="mesh-cycle-history-query"]').trigger('click');await flushPromises()
    expect(wrapper.get('[data-testid="channel-busy-history"]').text()).toContain(historyOperation + ' 21 23 BACKUP')
    await wrapper.findAll('button').find(item=>item.text()==='停止并排空')!.trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('已停止')
  }finally{wrapper.unmount()}
})

it('ordinary mature route selects registered backup, starts actual private cycle then shows verified latest evidence and stops exact cycle',async()=>{
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:'8',display_name:'Synthetic site',revision:m.launch})
  const cycleId='b'.repeat(32),binding={site_id:'8',launch_id:m.launch}
  const device={device_id:21,name:'Synthetic MR',kind:'mr',org_id:null,retired:false,primary_address:'192.0.2.1',backup_address:'192.0.2.2'}
  const target={device_id:'21',address_id:'23',role:'BACKUP',address:'192.0.2.2'}
  let state='idle'
  const evidence={task_id:'31',session_id:'32',outcome:'OBSERVED',fact_count:2,raw_receipt_sha256:'d'.repeat(64),observed_at_ns:'1766505600123456789'}
  const current=()=>({...binding,state,active:state==='waiting',cycle_id:state==='idle'?null:cycleId,target:state==='idle'?null:target,
    period_seconds:state==='idle'?null:30,rounds_started:state==='idle'?0:1,rounds_completed:state==='idle'?0:1,failure_reason:state==='failed'?'TARGET_OR_CREDENTIAL_CHANGED':null,last:state==='idle'?null:state==='stopped'?{...evidence,task_id:'33',session_id:'34',outcome:'RAW_ONLY',fact_count:null}:evidence,
    ...(state==='idle'?{}:{online_session_id:'539'})})
  m.start.mockImplementation(async()=>{state='waiting';return {status:'accepted',cycleId}})
  m.api.mockImplementation(async(path:string,options:RequestInit={})=>{
    if(path.includes('/sessions?'))return {...binding,items:[],next_session_id:null}
    if(path.includes('/catalog/devices?'))return {...binding,items:[device],has_more:false,next_cursor:null}
    if(path.includes('/catalog/devices/21'))return {...binding,device,addresses:{items:[{address_id:22,role:'PRIMARY',address:'192.0.2.1'},{address_id:23,role:'BACKUP',address:'192.0.2.2'}],has_more:false,next_cursor:null}}
    if(path.includes('/mesh-cycle/mr-mesh-link/stop?')){
      expect(options.method).toBe('POST');expect(path).toContain('cycle_id='+cycleId)
      state='stopped';return {...current(),last:{...evidence,task_id:'33',session_id:'34',outcome:'RAW_ONLY',fact_count:null}}
    }
    if(path.includes('/mesh-cycle/mr-mesh-link?'))return current()
    throw Error('unexpected '+path)
  })
  const wrapper=mount(OnlineMrRealtimeEntry,{global:{stubs:{
    ElSelect:select,ElOption:{props:['label','value'],template:'<option :value="value">{{label}}</option>'},
    ElInput:true,ElInputNumber:true,ElButton:button,ElAlert:{props:['title'],template:'<aside>{{title}}</aside>'}
  }}})
  try{
    await vi.waitFor(()=>expect(wrapper.html()).toContain('选择登记设备'),{timeout:3500});await flushPromises()
    expect(wrapper.find('[data-testid="legacy"]').exists()).toBe(false)
    await wrapper.get('[aria-label="选择登记设备"]').setValue('21');await flushPromises()
    expect(wrapper.findAll('button').find(b=>b.text()==='启动周期采集')?.attributes('disabled')).toBeDefined()
    await wrapper.get('[aria-label="选择管理地址"]').setValue('23')
    await wrapper.findAll('button').find(b=>b.text()==='启动周期采集')!.trigger('click')
    await flushPromises()
    expect(m.start).toHaveBeenCalledExactlyOnceWith({operation:'mr-mesh-link',target,periodSeconds:30})
    expect(wrapper.text()).toContain('等待下一周期')
    expect(wrapper.get('[data-testid="mesh-cycle-online-session"]').text()).toContain('539')
    expect(wrapper.text()).toContain('Facts 2')
    expect(wrapper.get('[data-testid="verified-history"]').text()).toContain('21 23')
    await wrapper.findAll('button').find(b=>b.text()==='停止并排空')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已停止')
    expect(wrapper.get('[data-testid="verified-history"]').text()).toContain('21 23 33 RAW_ONLY')
    m.start.mockImplementationOnce(async()=>{state='failed';return {status:'accepted',cycleId}})
    await wrapper.findAll('button').find(b=>b.text()==='启动周期采集')!.trigger('click');await flushPromises()
    expect(wrapper.get('[data-testid="mesh-cycle-failure"]').text()).toContain('所选管理地址或本机 SSH 凭据已变化')
    expect(wrapper.get('[data-testid="mesh-cycle-failure"]').text()).toContain('不代表本轮成功')
    expect(wrapper.get('[data-testid="verified-history"]').text()).toContain('21 23 31 OBSERVED')
    expect(m.api.mock.calls.some(([path])=>path.includes('/online-mr/'))).toBe(false)
  }finally{wrapper.unmount()}
})

it('discovers historical sessions and reads or saves Raw only for the confirmed failed round',async()=>{
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:'8',display_name:'Synthetic site',revision:m.launch})
  const binding={site_id:'8',launch_id:m.launch},proof='d'.repeat(64),savedAt='1766505600123456789'
  const target={device_id:'21',address_id:'23',role:'BACKUP',address:'192.0.2.2'}
  const persisted={...binding,online_session_id:'539',target,period_seconds:30,state:'INTERRUPTED',created_at_ns:savedAt,closed_at_ns:null}
  const completed=Array.from({length:32},(_,index)=>({round_number:index+1,task_id:String(101+index),session_id:String(201+index),
    confirmed:true,state:index===1?'FAILED':'COMPLETED',outcome:index===1?'FAILED':'OBSERVED',fact_count:index===1?null:2,
    raw_receipt_sha256:proof,completed_at_ns:savedAt}))
  let mismatched=false,failedRoundConfirmed=false,mismatchedNextPage=false
  let failNextPage!:()=>void
  const nextPageFailure=new Promise<void>((_resolve,reject)=>{failNextPage=()=>reject(Error('temporary read failure'))})
  let deferNextPage=false,latePageSignal:AbortSignal|null|undefined,finishLatePage!:()=>void
  const requestedPages:string[]=[]
  const payload=new TextEncoder().encode('<MR>\n'+'原始响应\n'.repeat(10000)+'末尾原文')
  const hash=new Uint8Array(await crypto.subtle.digest('SHA-256',payload))
  const digest=Array.from(hash,byte=>byte.toString(16).padStart(2,'0')).join('')
  const rawResponse=(hash=digest)=>new Response(payload,{headers:{
    'cache-control':'no-store','x-netconsole-raw-receipt-sha256':proof,'x-netconsole-raw-payload-sha256':hash,
  }})
  const fetchRaw=vi.fn((_path:string,_options:RequestInit)=>Promise.resolve(rawResponse()))
  vi.stubGlobal('fetch',fetchRaw)
  const history=Array.from({length:32},(_,index)=>({...persisted,online_session_id:String(539-index)}))
  m.api.mockImplementation(async(path:string,options:RequestInit={})=>{
    if(path.includes('/sessions?')){
      expect(path).toContain('requested_launch_id='+m.launch)
      expect(options.method).toBeUndefined()
      if(mismatched)return {...binding,items:[{...persisted,state:'RUNNING'}],next_session_id:null}
      if(path.includes('before_session_id=508'))return {...binding,items:[{...persisted,online_session_id:'198'}],next_session_id:null}
      return {...binding,items:history,next_session_id:'508'}
    }
    if(path.includes('/catalog/devices?'))return {...binding,items:[],has_more:false,next_cursor:null}
    if(path.includes('/mesh-cycle/mr-mesh-link?'))return {...binding,cycle_id:null,state:'idle',target:null,active:false,period_seconds:null,rounds_started:0,rounds_completed:0,last:null,failure_reason:null}
    if(path.includes('/sessions/538?'))return {...persisted,online_session_id:'538',items:[],next_round:null}
    if(path.includes('/sessions/539?')){
      expect(options.method).toBeUndefined();expect(path).toContain('requested_launch_id='+m.launch)
      requestedPages.push(new URL(path,'http://localhost').searchParams.get('after_round')??'0')
      if(mismatched)return {...persisted,launch_id:'c'.repeat(32),items:completed,next_round:32}
      if(path.includes('after_round=32')){
        if(requestedPages.length===2)await nextPageFailure
        if(deferNextPage){
          latePageSignal=options.signal
          await new Promise<void>(resolve=>{finishLatePage=resolve})
        }
        return {...persisted,target:mismatchedNextPage?{...target,address_id:'24'}:target,
          state:failedRoundConfirmed?'PARTIAL':'INTERRUPTED',
          closed_at_ns:failedRoundConfirmed?savedAt:null,items:[{round_number:33,task_id:'133',session_id:'233',
            confirmed:failedRoundConfirmed,state:'FAILED',outcome:'FAILED',fact_count:null,
            raw_receipt_sha256:proof,completed_at_ns:savedAt}],next_round:null}
      }
      return {...persisted,items:completed,next_round:32}
    }
    throw Error('unexpected '+path)
  })
  const input=defineComponent({props:['modelValue'],emits:['update:modelValue'],
    setup(props,{emit}){return ()=>h('input',{value:props.modelValue,onInput:(event:Event)=>emit('update:modelValue',(event.target as HTMLInputElement).value)})}})
  const wrapper=mount(OnlineMrRealtimeEntry,{global:{stubs:{
    ElSelect:select,ElOption:{props:['label','value'],template:'<option :value="value">{{label}}</option>'},
    ElInput:input,ElInputNumber:true,ElButton:button,ElAlert:{props:['title'],template:'<aside>{{title}}</aside>'}
  }}})
  try{
    await flushPromises()
    const archive=wrapper.get('[data-testid="online-mr-session-readback"]')
    const input=archive.get('[aria-label="在线 MR 会话 ID"]')
    expect((input.element as HTMLInputElement).value).toBe('')
    const historyItems=archive.findAll('[data-testid="online-mr-session-history-item"]')
    expect(historyItems).toHaveLength(32)
    expect(historyItems[0].text()).toContain('192.0.2.2 · 备用 · 因运行中断，排空未确认')
    expect(wrapper.text()).toContain('未启动')
    expect(wrapper.find('[data-testid="mesh-cycle-online-session"]').exists()).toBe(false)
    await historyItems[0].get('[data-testid="online-mr-session-history-open"]').trigger('click');await flushPromises()
    expect((input.element as HTMLInputElement).value).toBe('539')
    expect(archive.text()).toContain('MR 会话 539')
    expect(archive.findAll('[data-testid="online-mr-session-round"]')).toHaveLength(32)
    expect(archive.find('[data-testid="verified-history"]').exists()).toBe(false)
    await archive.findAll('[data-testid="online-mr-session-round-evidence"]')[0].trigger('click');await flushPromises()
    expect(archive.get('[data-testid="verified-history"]').text()).toBe('21 23 101 OBSERVED '+proof)
    await archive.get('[data-testid="online-mr-session-next"]').trigger('click');await flushPromises()
    expect(archive.text()).toContain('正在回查 MR 会话')
    expect(archive.get('[data-testid="verified-history"]').text()).toBe('21 23 101 OBSERVED '+proof)
    failNextPage();await flushPromises()
    expect(archive.text()).toContain('此页之后的 MR 轮次读取失败')
    expect(archive.findAll('[data-testid="online-mr-session-round"]')).toHaveLength(32)
    expect(archive.get('[data-testid="verified-history"]').text()).toBe('21 23 101 OBSERVED '+proof)
    await archive.get('[data-testid="online-mr-session-round-read-raw"]').trigger('click');await flushPromises()
    await vi.waitFor(()=>expect(archive.get('[data-testid="online-mr-failed-raw-preview"]').text()).toContain('原始响应'))
    mismatchedNextPage=true
    await archive.get('[data-testid="online-mr-session-next"]').trigger('click');await flushPromises()
    expect(archive.text()).toContain('此页之后的 MR 轮次读取失败')
    expect(archive.get('[data-testid="online-mr-failed-raw-preview"]').text()).toContain('原始响应')
    mismatchedNextPage=false
    await archive.get('[data-testid="online-mr-session-next"]').trigger('click');await flushPromises()
    expect(requestedPages).toEqual(['0','32','32','32'])
    expect(archive.text()).not.toContain('此页之后的 MR 轮次读取失败')
    expect(archive.get('[data-testid="online-mr-session-round"]').text()).toContain('终态未核对')
    expect(archive.find('[data-testid="verified-history"]').exists()).toBe(false)
    expect(archive.find('[data-testid="online-mr-failed-raw-preview"]').exists()).toBe(false)
    expect(archive.findAll('[data-testid="online-mr-session-round-raw"]')).toHaveLength(0)
    expect(archive.find('[data-testid="online-mr-session-round-read-raw"]').exists()).toBe(false)
    expect(fetchRaw).toHaveBeenCalledTimes(1)
    fetchRaw.mockClear()
    expect(m.download).not.toHaveBeenCalled()
    failedRoundConfirmed=true
    await archive.get('[data-testid="online-mr-session-query"]').trigger('click');await flushPromises()
    await archive.get('[data-testid="online-mr-session-next"]').trigger('click');await flushPromises()
    expect(archive.get('[data-testid="online-mr-session-round"]').text()).toContain('FAILED · 已核对终态')
    expect(m.download).not.toHaveBeenCalled()
    expect(fetchRaw).not.toHaveBeenCalled()
    const readRaw=archive.get('[data-testid="online-mr-session-round-read-raw"]')
    fetchRaw.mockResolvedValueOnce(rawResponse('0'.repeat(64)))
    await readRaw.trigger('click');await flushPromises()
    await vi.waitFor(()=>expect(archive.text()).toContain('原始回显核证失败'))
    expect(archive.find('[data-testid="online-mr-failed-raw-preview"]').exists()).toBe(false)
    await readRaw.trigger('click');await flushPromises()
    await vi.waitFor(()=>expect(archive.get('[data-testid="online-mr-failed-raw-preview"]').text()).toContain('原始响应'))
    const [path,options]=fetchRaw.mock.calls[1]!
    expect(new URL(path).pathname).toBe('/api/v2/integer/tasks/history/133/raw')
    expect(Object.fromEntries(new URL(path).searchParams)).toEqual({
      site_id:'8',requested_launch_id:m.launch,session_id:'233',receipt_sha256:proof,
    })
    expect(options).toMatchObject({redirect:'error',credentials:'include'})
    expect(archive.get('[data-testid="online-mr-failed-raw-preview"]').text()).not.toContain('末尾原文')
    expect(archive.text()).toContain('仅显示前 64 KiB')
    expect(archive.find('[data-testid="verified-history"]').exists()).toBe(false)
    fetchRaw.mockRejectedValueOnce(new Error('temporary Raw read failure'))
    await readRaw.trigger('click');await flushPromises()
    await vi.waitFor(()=>expect(archive.text()).toContain('本次读取失败，仍显示上次已核验的原始回显'))
    expect(archive.get('[data-testid="online-mr-failed-raw-preview"]').text()).toContain('原始响应')
    expect(archive.text()).toContain('仅显示前 64 KiB')
    m.download.mockResolvedValueOnce({status:'cancelled'}).mockResolvedValueOnce({status:'saved'})
    const save=archive.get('[data-testid="online-mr-session-round-raw"]')
    await save.trigger('click');await flushPromises()
    expect(m.download).toHaveBeenCalledExactlyOnceWith({
      apiPath:'/api/v2/integer/tasks/history/133/raw',
      query:{site_id:'8',requested_launch_id:m.launch,session_id:'233',receipt_sha256:proof},
      suggestedName:'NetConsole-V2-MR-Mesh-Link-133.raw',filters:[{name:'原始命令响应',extensions:['raw']}]})
    expect(archive.text()).toContain('已取消保存。')
    expect(archive.text()).not.toContain('失败轮次 Raw 已保存。')
    await save.trigger('click');await flushPromises()
    expect(archive.text()).toContain('失败轮次 Raw 已保存。')
    let resolveLate!:(response:Response)=>void
    fetchRaw.mockImplementationOnce(()=>new Promise<Response>(resolve=>{resolveLate=resolve}))
    await readRaw.trigger('click');await flushPromises()
    expect(archive.get('[data-testid="online-mr-failed-raw-preview"]').text()).toContain('原始响应')
    const lateSignal=fetchRaw.mock.calls.at(-1)![1].signal
    await historyItems[1].get('[data-testid="online-mr-session-history-open"]').trigger('click');await flushPromises()
    expect(lateSignal?.aborted).toBe(true)
    expect(archive.text()).toContain('MR 会话 538')
    resolveLate(rawResponse());await flushPromises()
    expect(archive.find('[data-testid="online-mr-failed-raw-preview"]').exists()).toBe(false)
    await archive.get('[data-testid="online-mr-session-history-next"]').trigger('click');await flushPromises()
    expect(archive.findAll('[data-testid="online-mr-session-history-item"]')).toHaveLength(1)
    expect(archive.find('[data-testid="online-mr-session-history-next"]').exists()).toBe(false)
    mismatched=true
    await archive.get('[data-testid="online-mr-session-history-refresh"]').trigger('click');await flushPromises()
    expect(archive.text()).toContain('无法读取本局点的 MR 历史会话')
    expect(archive.findAll('[data-testid="online-mr-session-history-item"]')).toHaveLength(1)
    await input.setValue('539')
    await archive.get('[data-testid="online-mr-session-query"]').trigger('click');await flushPromises()
    expect(archive.text()).toContain('会话回查失败')
    expect(archive.find('[data-testid="online-mr-session-round"]').exists()).toBe(false)
    mismatched=false
    await archive.get('[data-testid="online-mr-session-query"]').trigger('click');await flushPromises()
    deferNextPage=true
    await archive.get('[data-testid="online-mr-session-next"]').trigger('click');await flushPromises()
    expect(latePageSignal?.aborted).toBe(false)
    setActiveSiteContext({site_id:'9',revision:'d'.repeat(32)});await flushPromises()
    expect(latePageSignal?.aborted).toBe(true)
    finishLatePage();await flushPromises()
    expect(wrapper.find('[data-testid="online-mr-session-round"]').exists()).toBe(false)
    expect(m.start).not.toHaveBeenCalled()
  }finally{wrapper.unmount()}
})

it('reopens a running AC cycle from the same product page and cancels only its actual cycle; stale scope read is discarded',async()=>{
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:'8',display_name:'Synthetic site',revision:m.launch})
  const cycleId='c'.repeat(32),binding={site_id:'8',launch_id:m.launch}
  const target={device_id:'31',address_id:'41',role:'PRIMARY',address:'192.0.2.41'}
  const idle={...binding,state:'idle',active:false,cycle_id:null,target:null,period_seconds:null,rounds_started:0,rounds_completed:0,failure_reason:null,last:null}
  let acState='running',defer=false,finish!:()=>void,oldSignal:AbortSignal|undefined
  const current=()=>({...binding,state:acState,active:acState==='running',cycle_id:cycleId,target,period_seconds:15,rounds_started:1,rounds_completed:0,failure_reason:null,last:null})
  m.api.mockImplementation(async(path:string,options:RequestInit={})=>{
    if(path.includes('/sessions?'))return {...binding,items:[],next_session_id:null}
    if(path.includes('/catalog/devices?'))return {...binding,items:[],has_more:false,next_cursor:null}
    if(path.includes('/mesh-cycle/mr-mesh-link?'))return idle
    if(path.includes('/mesh-cycle/ac-mesh-link/stop?')){
      expect(path).toContain('cycle_id='+cycleId);expect(options.method).toBe('POST');acState='stopped';return current()
    }
    if(path.includes('/mesh-cycle/ac-mesh-link?')){
      if(defer){oldSignal=options.signal??undefined;await new Promise<void>(r=>{finish=r})}
      return current()
    }
    throw Error('unexpected '+path)
  })
  const wrapper=mount(OnlineMrRealtimeEntry,{global:{stubs:{
    ElSelect:select,ElOption:{props:['label','value'],template:'<option :value="value">{{label}}</option>'},
    ElInput:true,ElInputNumber:true,ElButton:button,ElAlert:{props:['title'],template:'<aside>{{title}}</aside>'}
  }}})
  try{
    await flushPromises()
    await wrapper.get('[aria-label="设备类别"]').setValue('ac-mesh-link');await flushPromises()
    expect(wrapper.text()).toContain('实际调度/采集')
    expect(wrapper.text()).toContain('192.0.2.41')
    expect(wrapper.findAll('button').find(b=>b.text()==='启动周期采集')?.attributes('disabled')).toBeDefined()
    await wrapper.findAll('button').find(b=>b.text()==='停止并排空')!.trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('已停止')
    expect(m.start).not.toHaveBeenCalled()
    // Switch modes to start an in-flight status query, then leave the site
    // before it is resolved. Former site's cycle status is never shown.
    await wrapper.get('[aria-label="设备类别"]').setValue('mr-mesh-link');await flushPromises()
    defer=true
    await wrapper.get('[aria-label="设备类别"]').setValue('ac-mesh-link');await flushPromises()
    setActiveSiteContext({site_id:'9',revision:'d'.repeat(32)});await flushPromises()
    expect(oldSignal?.aborted).toBe(true);finish();await flushPromises()
    expect(wrapper.text()).not.toContain('192.0.2.41')
    expect(wrapper.text()).toContain('当前局点未开放')
    expect(m.api.mock.calls.every(([path])=>path.startsWith('/api/v2/integer/'))).toBe(true)
  }finally{wrapper.unmount()}
})


it('collects two exact selected independent devices and retains per-device actual terminal evidence on group stop',async()=>{
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:'8',display_name:'Synthetic site',revision:m.launch})
  const binding={site_id:'8',launch_id:m.launch},cycleId='e'.repeat(32)
  const targets=[{device_id:'21',address_id:'23',role:'BACKUP',address:'192.0.2.2'},{device_id:'31',address_id:'33',role:'PRIMARY',address:'192.0.2.3'}]
  const devices=targets.map(t=>({device_id:Number(t.device_id),name:'MR '+t.device_id,kind:'mr',retired:false,org_id:null}))
  let state='idle',stopAttempts=0,deferHistory=false,finishHistory!:()=>void,oldHistorySignal:AbortSignal|undefined
  const base={cycle_id:cycleId,period_seconds:30,rounds_started:1,rounds_completed:1,failure_reason:null}
  const current=()=>state==='idle'?{...binding,cycle_id:null,state:'idle',target:null,active:false,period_seconds:null,rounds_started:0,rounds_completed:0,last:null,failure_reason:null}:
    {...binding,...base,state,active:state==='waiting',target:null,last:null,rounds_started:2,rounds_completed:2,
      members:targets.map((target,i)=>({...base,state,active:state==='waiting',target,online_session_id:String(551+i),last:{task_id:String(40+i),session_id:String(50+i),outcome:state==='waiting'?'OBSERVED':'RAW_ONLY',fact_count:state==='waiting'?1:null,raw_receipt_sha256:String(i+1).repeat(64),observed_at_ns:'1766505600123456789'}}))}
  m.start.mockImplementation(async()=>{state='waiting';return {status:'accepted',cycleId}})
  m.api.mockImplementation(async(path:string,options:RequestInit={})=>{
    if(path.includes('/sessions?'))return {...binding,items:[],next_session_id:null}
    if(path.includes('/catalog/devices?'))return {...binding,items:devices,has_more:false,next_cursor:null}
    if(path.includes('/catalog/devices/')){
      const i=path.includes('/21')?0:1,t=targets[i]
      return {...binding,device:devices[i],addresses:{items:[{address_id:Number(t.address_id),role:t.role,address:t.address}],has_more:false,next_cursor:null}}
    }
    if(path.includes('/mesh-cycle/mr-mesh-link/stop?')){expect(options.method).toBe('POST');expect(path).toContain('cycle_id='+cycleId);if(++stopAttempts===1)throw Error('unconfirmed');state='stopped';return current()}
    if(path.includes('/history-index/mr-mesh?')){
      const q=new URL(path,'http://localhost').searchParams,t=targets.find(t=>t.device_id===q.get('device_id'))!
      expect(q.get('site_id')).toBe('8');expect(q.get('requested_launch_id')).toBe(m.launch)
      expect(q.get('address_id')).toBe(t.address_id);expect(q.get('role')).toBe(t.role)
      if(deferHistory){oldHistorySignal=options.signal??undefined;await new Promise<void>(r=>{finishHistory=r})}
      return {...binding,site_id:8,device_id:Number(t.device_id),address_id:Number(t.address_id),role:t.role,operation:'MR_MESH_LINK',from_ns:q.get('from_ns'),before_ns:q.get('before_ns'),evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',has_more:false,next_cursor:null,
        items:[{task_id:61,session_id:71,source_id:1,generation_id:1,received_ns:q.get('from_ns'),observed_address:t.address,observations:[{ordinal:1,peer_name:'历史 AP '+t.address,peer_mac:'0200-0000-0001',bssid:'0200-0000-0001',interface:'WLAN1',reported_link_state:'ACTIVE',rssi:40,radio_mode:'',reported_online_time:''}]}]}
    }
    if(path.includes('/mesh-cycle/mr-mesh-link?'))return current()
    throw Error('unexpected '+path)
  })
  const wrapper=mount(OnlineMrRealtimeEntry,{global:{stubs:{ElSelect:select,ElOption:{props:['label','value'],template:'<option :value="value">{{label}}</option>'},ElInput:true,ElInputNumber:true,ElButton:button,ElAlert:{props:['title'],template:'<aside>{{title}}</aside>'}}}})
  try{
    await flushPromises()
    for(const t of targets){await wrapper.get('[aria-label="选择登记设备"]').setValue(t.device_id);await flushPromises();await wrapper.get('[data-testid="mesh-cycle-add-target"]').trigger('click')}
    expect(wrapper.get('[data-testid="mesh-cycle-basket"]').text()).toContain('明确选择 2 个不同设备')
    await wrapper.findAll('button').find(b=>b.text()==='启动周期采集')!.trigger('click');await flushPromises()
    expect(m.start).toHaveBeenCalledExactlyOnceWith({operation:'mr-mesh-link',targets,periodSeconds:30})
    expect(wrapper.findAll('[data-testid="mesh-cycle-member"]')).toHaveLength(2)
    expect(wrapper.find('[data-testid="mesh-cycle-online-group"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid="verified-history"]').map(x=>x.text())).toEqual(expect.arrayContaining([expect.stringContaining('21 23 40 OBSERVED'),expect.stringContaining('31 33 41 OBSERVED')]))
    const historyButtons=()=>wrapper.findAll('[data-testid="mesh-cycle-history-target"]')
    await historyButtons()[0].trigger('click');await flushPromises()
    expect(wrapper.get('[data-testid="mesh-cycle-history-range"]').text()).toContain('192.0.2.2 · 备用')
    await wrapper.get('[data-testid="mesh-cycle-history-query"]').trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('历史 AP 192.0.2.2')
    const readCount=()=>m.api.mock.calls.filter(([path])=>path.includes('/history-index/mr-mesh?')).length
    const reads=readCount()
    await wrapper.findAll('button').find(b=>b.text()==='停止并排空')!.trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('停止未确认，请再次检查')
    expect(wrapper.text()).toContain('历史 AP 192.0.2.2')
    expect(readCount()).toBe(reads) // status refresh must not restart the history page
    await wrapper.findAll('button').find(b=>b.text()==='停止并排空')!.trigger('click');await flushPromises()
    expect(wrapper.text()).not.toContain('停止未确认，请再次检查')
    expect(wrapper.findAll('[data-testid="verified-history"]').map(x=>x.text())).toEqual(expect.arrayContaining([expect.stringContaining('21 23 40 RAW_ONLY'),expect.stringContaining('31 33 41 RAW_ONLY')]))
    expect(readCount()).toBe(reads)
    deferHistory=true
    await wrapper.findAll('button').find(b=>b.text()==='重新读取 MR')!.trigger('click');await flushPromises()
    await historyButtons()[1].trigger('click');await flushPromises()
    expect(oldHistorySignal?.aborted).toBe(true);finishHistory();deferHistory=false;await flushPromises()
    expect(wrapper.text()).not.toContain('历史 AP 192.0.2.2')
    expect(wrapper.get('[data-testid="mesh-cycle-history-range"]').text()).toContain('192.0.2.3 · 主管理')
    await wrapper.get('[data-testid="mesh-cycle-history-query"]').trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('历史 AP 192.0.2.3')

  }finally{wrapper.unmount()}
})

it('recovers the original MR group by launch and cycle from history before opening a member',async()=>{
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:'8',display_name:'Synthetic site',revision:m.launch})
  const binding={site_id:'8',launch_id:m.launch},origin='b'.repeat(32),cycle='c'.repeat(32)
  const reference={origin_launch_id:origin,cycle_id:cycle}
  const groupSummary={period_seconds:30,state:'STOPPED',created_at_ns:'1766505600123456789',closed_at_ns:'1766505600123460000'}
  const members=[
    {...groupSummary,online_session_id:'39',target:{device_id:'21',address_id:'23',role:'BACKUP',address:'192.0.2.2'},group:{...reference,position:1}},
    {...groupSummary,online_session_id:'40',target:{device_id:'31',address_id:'33',role:'PRIMARY',address:'192.0.2.3'},group:{...reference,position:2}},
  ]
  const proof='e'.repeat(64)
  let wrongGroup=true,wrongMember=true
  m.api.mockImplementation(async(path:string)=>{
    if(path.includes('/sessions?'))return {...binding,items:[members[1]],next_session_id:null}
    if(path.includes('/sessions/groups/')){
      expect(path).toContain('/sessions/groups/'+origin+'/'+cycle+'?site_id=8&requested_launch_id='+m.launch)
      return {...binding,...reference,members:wrongGroup?[members[1],members[0]]:members}
    }
    if(path.includes('/sessions/39?'))return {...binding,...members[0],
      group:wrongMember?{...members[0].group,cycle_id:'d'.repeat(32)}:members[0].group,next_round:null,
      items:[{round_number:1,task_id:'61',session_id:'71',confirmed:true,state:'COMPLETED',outcome:'OBSERVED',
        fact_count:1,raw_receipt_sha256:proof,completed_at_ns:'1766505600123456789'}]}
    if(path.includes('/catalog/devices?'))return {...binding,items:[],has_more:false,next_cursor:null}
    if(path.includes('/mesh-cycle/mr-mesh-link?'))return {...binding,cycle_id:null,state:'idle',target:null,active:false,
      period_seconds:null,rounds_started:0,rounds_completed:0,last:null,failure_reason:null}
    throw Error('unexpected '+path)
  })
  const wrapper=mount(OnlineMrRealtimeEntry,{global:{stubs:{ElSelect:select,ElOption:true,ElInput:true,ElInputNumber:true,
    ElButton:button,ElAlert:{props:['title'],template:'<aside>{{title}}</aside>'}}}})
  try{
    await flushPromises()
    const groupButton=wrapper.get('[data-testid="online-mr-session-history-group"]')
    await groupButton.trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('无法读取原 MR 周期组')
    wrongGroup=false
    await groupButton.trigger('click');await flushPromises()
    const savedGroup=wrapper.get('[data-testid="online-mr-session-group"]')
    expect(savedGroup.text()).toContain('192.0.2.2 · 备用')
    expect(savedGroup.text()).toContain('192.0.2.3 · 主管理')
    const memberButton=savedGroup.findAll('[data-testid="online-mr-session-group-member"]')[0]
    await memberButton.trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('会话回查失败')
    expect(wrapper.find('[data-testid="online-mr-session-round"]').exists()).toBe(false)
    wrongMember=false
    await memberButton.trigger('click');await flushPromises()
    await wrapper.get('[data-testid="online-mr-session-round-evidence"]').trigger('click');await flushPromises()
    expect(wrapper.get('[data-testid="verified-history"]').text()).toBe('21 23 61 OBSERVED '+proof)
    expect(m.start).not.toHaveBeenCalled()
  }finally{wrapper.unmount()}
})
