// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { afterEach,expect,it,vi } from 'vitest'
import { setActiveSiteContext,setSiteContextMode,clearSiteContext } from '../../stores/siteContext'
import { defineComponent } from 'vue'
const m=vi.hoisted(()=>({api:vi.fn(),start:vi.fn(),launch:'a'.repeat(32),scope:'8'}))
vi.mock('../../platform/runtime',()=>({
  getRuntimeConfig:()=>({hostType:'electron',v2MeshCycle:true,v2RuntimeCollectionOperations:['mr-mesh-link','ac-mesh-link'],integerPersistentReadOnly:{siteId:m.scope,launchId:m.launch}}),
  getPlatformStatus:()=>({state:'ready'}),getPlatformRuntimeStatus:()=>({state:'ready'}),getPlatformAdapter:()=>({startV2MeshCycle:m.start}),onPlatformRuntimeStatusChanged:()=>()=>{},
}))
vi.mock('../../api/client',()=>({apiRequest:m.api}))
vi.mock('./OnlineMrRealtimeView.vue',()=>({default:{template:'<div data-testid="legacy">legacy</div>'}}))
vi.mock('./NativeMeshLatestObservation.vue',()=>({default:{props:['exact','operation'],template:'<div data-testid="verified-history">{{exact.deviceId}} {{exact.addressId}} {{exact.taskId}} {{exact.outcome}} {{exact.receiptSha256}}</div>'}}))
import OnlineMrRealtimeEntry from './OnlineMrRealtimeEntry.vue'
const select=defineComponent({props:['modelValue','disabled'],emits:['update:modelValue'],template:'<select :disabled="disabled" :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><slot/></select>'})
const button=defineComponent({props:['disabled'],emits:['click'],template:'<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>'})
afterEach(()=>{setSiteContextMode('legacy');clearSiteContext();vi.clearAllMocks()})
it('ordinary mature route selects registered backup, starts actual private cycle then shows verified latest evidence and stops exact cycle',async()=>{
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:'8',display_name:'Synthetic site',revision:m.launch})
  const cycleId='b'.repeat(32),binding={site_id:'8',launch_id:m.launch}
  const device={device_id:21,name:'Synthetic MR',kind:'mr',org_id:null,retired:false,primary_address:'192.0.2.1',backup_address:'192.0.2.2'}
  const target={device_id:'21',address_id:'23',role:'BACKUP',address:'192.0.2.2'}
  let state='idle'
  const evidence={task_id:'31',session_id:'32',outcome:'OBSERVED',fact_count:2,raw_receipt_sha256:'d'.repeat(64),observed_at_ns:'1766505600123456789'}
  const current=()=>({...binding,state,active:state==='waiting',cycle_id:state==='idle'?null:cycleId,target:state==='idle'?null:target,
    period_seconds:state==='idle'?null:30,rounds_started:state==='idle'?0:1,rounds_completed:state==='idle'?0:1,failure_reason:state==='failed'?'TARGET_OR_CREDENTIAL_CHANGED':null,last:state==='idle'?null:state==='stopped'?{...evidence,task_id:'33',session_id:'34',outcome:'RAW_ONLY',fact_count:null}:evidence})
  m.start.mockImplementation(async()=>{state='waiting';return {status:'accepted',cycleId}})
  m.api.mockImplementation(async(path:string,options:RequestInit={})=>{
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

it('reopens a running AC cycle from the same product page and cancels only its actual cycle; stale scope read is discarded',async()=>{
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:'8',display_name:'Synthetic site',revision:m.launch})
  const cycleId='c'.repeat(32),binding={site_id:'8',launch_id:m.launch}
  const target={device_id:'31',address_id:'41',role:'PRIMARY',address:'192.0.2.41'}
  const idle={...binding,state:'idle',active:false,cycle_id:null,target:null,period_seconds:null,rounds_started:0,rounds_completed:0,failure_reason:null,last:null}
  let acState='running',defer=false,finish!:()=>void,oldSignal:AbortSignal|undefined
  const current=()=>({...binding,state:acState,active:acState==='running',cycle_id:cycleId,target,period_seconds:15,rounds_started:1,rounds_completed:0,failure_reason:null,last:null})
  m.api.mockImplementation(async(path:string,options:RequestInit={})=>{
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
