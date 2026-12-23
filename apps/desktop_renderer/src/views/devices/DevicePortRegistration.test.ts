// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { it,expect,vi } from 'vitest'
import DevicePortRegistration from './DevicePortRegistration.vue'
const m=vi.hoisted(()=>({request:vi.fn(),confirm:vi.fn(),scope:{siteId:'8',launchId:'a'.repeat(32)}}))
vi.mock('../../api/client',()=>({apiRequest:m.request,apiErrorDetail:()=>({status:409,originalMessage:'registered port or recognized alias already exists'})}))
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
  m.request.mockImplementation(async(path:string)=>path.includes('/ready')?{...binding,model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',device_port_create_enabled:true}:Promise.reject(Error('conflict')))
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
