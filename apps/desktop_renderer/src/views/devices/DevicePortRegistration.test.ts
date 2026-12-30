// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { it,expect,vi } from 'vitest'
import DevicePortRegistration from './DevicePortRegistration.vue'
import { ApiRequestError } from '../../api/client'
import type { InventoryDetail } from '../../api/v2DeviceInventory'
const m=vi.hoisted(()=>({request:vi.fn(),confirm:vi.fn(),scope:{siteId:'8',launchId:'a'.repeat(32)}}))
vi.mock('../../api/client', async original => ({...await original<typeof import('../../api/client')>(), apiRequest: m.request}))
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({hostType:'electron',integerPersistentReadOnly:m.scope})}))
vi.mock('../../components/feedback/useConfirm',()=>({useConfirm:()=>({confirm:m.confirm})}))
vi.mock('element-plus',async original=>({...await original<typeof import('element-plus')>(),ElMessage:{success:vi.fn()}}))
it('explicitly registers the selected actual hardware port and rejects known alias without retry',async()=>{
  const binding={site_id:8,launch_id:m.scope.launchId}
  const detail={...binding,device:{device_id:9,name:'Switch A',kind:'switch',org_id:2,retired:false},addresses:{items:[],next_cursor:null,has_more:false},ports:{items:[],next_cursor:null,has_more:false},controller_id:null,controller_name:null,fit_aps:{items:[],next_cursor:null,has_more:false}}
  m.confirm.mockResolvedValue(true)
  m.request.mockImplementation(async(path:string,opts?:{method?:string})=>path.includes('/ready')?{...binding,model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',device_port_create_enabled:true}:opts?.method==='POST'?{...binding,device_id:9,port_id:10,name:'GE1/0/2'}:null)
  const w=mount(DevicePortRegistration,{props:{siteId:'8',launchId:m.scope.launchId,detail},global:{stubs:{
    ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
    ElInput:{props:['modelValue'],emits:['update:modelValue'],template:'<input :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)"/>'}}}})
  await flushPromises()
  await w.get('[data-testid="device-port-open"]').trigger('click')
  await w.get('[data-testid="device-port-name"]').setValue('GE1/0/2')
  await w.get('[data-testid="device-port-register"]').trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/devices/9/ports?'),expect.objectContaining({method:'POST',body:'{"device_name":"Switch A","device_kind":"switch","expected_org_id":"2","port_name":"GE1/0/2"}'}))
  expect(w.text()).toContain('已登记并独立读回端口 GE1/0/2');expect(w.emitted('created')).toEqual([['GE1/0/2']])
  m.request.mockImplementation(async(path:string)=>path.includes('/ready')?{...binding,model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',device_port_create_enabled:true}:Promise.reject(new ApiRequestError('registered port or recognized alias already exists', 409)))
  await w.get('[data-testid="device-port-open"]').trigger('click')
  await w.get('[data-testid="device-port-name"]').setValue('GigabitEthernet1/0/2')
  await w.get('[data-testid="device-port-register"]').trigger('click');await flushPromises()
  expect(w.text()).toContain('端口或已识别的别名已登记')
  expect(w.emitted('created')).toHaveLength(1)
  w.unmount()
})

it('previews explicit selected port names and confirms one atomic batch with exact scoped receipt',async()=>{
  const binding={site_id:8,launch_id:m.scope.launchId}
  const detail={...binding,device:{device_id:9,name:'Switch A',kind:'switch',org_id:2,retired:false},addresses:{items:[],next_cursor:null,has_more:false},ports:{items:[],next_cursor:null,has_more:false},controller_id:null,controller_name:null,fit_aps:{items:[],next_cursor:null,has_more:false}}
  m.request.mockClear()
  m.confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true)
  m.request.mockImplementation(async(path:string)=>path.includes('/ready')?{...binding,model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',device_port_create_enabled:true,device_port_batch_create_enabled:true}:{...binding,device_id:9,ports:[{port_id:10,name:'GE1/0/2'},{port_id:11,name:'XGE1/0/3'}]})
  const w=mount(DevicePortRegistration,{props:{siteId:'8',launchId:m.scope.launchId,detail},global:{stubs:{
    ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
    ElInput:{props:['modelValue'],emits:['update:modelValue'],template:'<textarea :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)"/>'}}}})
  await flushPromises()
  await w.get('[data-testid="device-port-batch-open"]').trigger('click')
  await w.get('[data-testid="device-port-batch-text"]').setValue('GE1/0/2\nXGE1/0/3')
  expect(w.findAll('ol li').map(li=>li.text())).toEqual(['GE1/0/2','XGE1/0/3'])
  await w.get('[data-testid="device-port-batch-register"]').trigger('click');await flushPromises()
  expect(m.request.mock.calls.filter(c=>String(c[0]).includes('/ports/batch'))).toHaveLength(0)
  await w.get('[data-testid="device-port-batch-register"]').trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/devices/9/ports/batch?'),expect.objectContaining({method:'POST',body:'{"device_name":"Switch A","device_kind":"switch","expected_org_id":"2","port_names":["GE1/0/2","XGE1/0/3"]}'}))
  expect(w.text()).toContain('已登记并独立读回 2 个端口')
  expect(w.emitted('created')).toHaveLength(1);w.unmount()
})

function portFixture(){
  m.request.mockReset();m.confirm.mockReset();m.confirm.mockResolvedValue(true)
  const binding={site_id:8,launch_id:m.scope.launchId}
  const detail={...binding,device:{device_id:9,name:'Switch A',kind:'switch',org_id:2,retired:false},addresses:{items:[],next_cursor:null,has_more:false},ports:{items:[],next_cursor:null,has_more:false},controller_id:null,controller_name:null,fit_aps:{items:[],next_cursor:null,has_more:false}} as InventoryDetail
  const ready={...binding,model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',device_port_create_enabled:true,device_port_batch_create_enabled:true}
  m.request.mockImplementation(async()=>ready)
  return {detail,ready}
}
function mountPort(detail:InventoryDetail){return mount(DevicePortRegistration,{props:{siteId:'8',launchId:m.scope.launchId,detail},global:{stubs:{
  ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
  ElInput:{props:['modelValue'],emits:['update:modelValue'],template:`<textarea :value="modelValue" @input="$emit('update:modelValue',$event.target.value)"/>`},
}}})}
async function openPort(wrapper:ReturnType<typeof mountPort>,batch:boolean){
  await flushPromises()
  await wrapper.get(`[data-testid="device-port-${batch?'batch-open':'open'}"]`).trigger('click')
  await wrapper.get(`[data-testid="device-port-${batch?'batch-text':'name'}"]`).setValue(batch?'GE1/0/2\nXGE1/0/3':'GE1/0/2')
  return wrapper.get(`[data-testid="device-port-${batch?'batch-register':'register'}"]`)
}

for(const batch of [false,true]){
  it(`keeps the ${batch ? 'batch' : 'single'} port form available after a verified capacity rollback`, async () => {
    const { detail, ready } = portFixture()
    const wrapper = mountPort(detail)
    const button = await openPort(wrapper, batch)
    const port = { port_id: 10, name: 'GE1/0/2' }
    const result = { site_id: 8, launch_id: m.scope.launchId, device_id: 9 }
    const receipt = batch ? { ...result, ports: [port, { port_id: 11, name: 'XGE1/0/3' }] } : { ...result, ...port }
    m.request.mockImplementationOnce(async () => ready)
      .mockRejectedValueOnce(new ApiRequestError('snapshot at capacity', 409, 'STATIC_SNAPSHOT_CAPACITY_EXCEEDED'))
      .mockResolvedValueOnce(ready)
      .mockResolvedValueOnce(receipt)

    await button.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain(batch ? '基础资料超过快照容量上限，整批未写入。' : '基础资料超过快照容量上限，端口未写入。')
    expect(wrapper.emitted('created')).toBeUndefined()
    expect(m.request.mock.calls.filter(([, options]) => options?.method === 'POST')).toHaveLength(1)

    await button.trigger('click')
    await flushPromises()
    expect(wrapper.emitted('created')).toEqual([[batch ? 'GE1/0/2, XGE1/0/3' : 'GE1/0/2']])
    wrapper.unmount()
  })

  it.each(['disabled','name','kind','org'] as const)(`does not dispatch ${batch?'batch':'single'} port registration when %s changes during confirmation`,async change=>{
    const {detail}=portFixture()
    const wrapper=mountPort(detail)
    const button=await openPort(wrapper,batch)
    let accept!:(value:boolean)=>void
    m.confirm.mockReturnValueOnce(new Promise<boolean>(resolve=>{accept=resolve}))
    await button.trigger('click');await flushPromises()
    if(change==='disabled')await wrapper.setProps({disabled:true})
    else Object.assign(detail.device,change==='name'?{name:'Renamed switch'}:change==='kind'?{kind:'other'}:{org_id:3})
    accept(true);await flushPromises()
    expect(m.request.mock.calls.filter(([,options])=>options?.method==='POST')).toHaveLength(0)
    expect(wrapper.emitted('created')).toBeUndefined()
    expect(wrapper.text()).not.toContain('已登记并独立读回')
    wrapper.unmount()
  })

  it.each(['disabled','name','kind','org','rebound','unmounted'] as const)(`does not dispatch ${batch?'batch':'single'} port registration after %s while authorization is pending`,async change=>{
    const {detail,ready}=portFixture()
    const wrapper=mountPort(detail)
    const button=await openPort(wrapper,batch)
    let finish!:(value:unknown)=>void
    let signal:AbortSignal|undefined
    let held=false
    m.request.mockImplementation(async(_path:string,options?:{signal?:AbortSignal})=>{
      if(held)return ready
      held=true;signal=options?.signal;return new Promise(resolve=>{finish=resolve})
    })
    await button.trigger('click');await flushPromises()
    if(change==='disabled')await wrapper.setProps({disabled:true})
    else if(change==='unmounted')wrapper.unmount()
    else if(change==='rebound')await wrapper.setProps({detail:{...detail,device:{...detail.device,device_id:10,name:'Switch B'}}})
    else Object.assign(detail.device,change==='name'?{name:'Renamed switch'}:change==='kind'?{kind:'other'}:{org_id:3})
    if(change==='unmounted'||change==='rebound')expect(signal?.aborted).toBe(true)
    finish(ready);await flushPromises()
    expect(m.request.mock.calls.filter(([,options])=>options?.method==='POST')).toHaveLength(0)
    expect(wrapper.emitted('created')).toBeUndefined()
    if(change!=='unmounted')wrapper.unmount()
  })

  it.each(['site','launch','device','port','name'] as const)(`rejects the abnormal ${batch?'batch':'single'} port %s receipt without retry`,async failure=>{
    const {detail,ready}=portFixture()
    const wrapper=mountPort(detail)
    const button=await openPort(wrapper,batch)
    m.request.mockImplementation(async(path:string)=>{
      if(path.includes('/ready'))return ready
      const result={site_id:failure==='site'?9:8,launch_id:failure==='launch'?'b'.repeat(32):m.scope.launchId,device_id:failure==='device'?10:9}
      const first={port_id:failure==='port'?null:10,name:failure==='name'?'Wrong port':'GE1/0/2'}
      return batch?{...result,ports:[first,{port_id:11,name:'XGE1/0/3'}]}:{...result,...first}
    })
    await button.trigger('click');await flushPromises()
    expect(m.request.mock.calls.filter(([,options])=>options?.method==='POST')).toHaveLength(1)
    expect(wrapper.emitted('created')).toBeUndefined()
    expect(wrapper.text()).toContain(batch?'整批结果未确认':'端口结果未确认')
    expect(wrapper.text()).not.toContain('已登记并独立读回')
    wrapper.unmount()
  })
}
