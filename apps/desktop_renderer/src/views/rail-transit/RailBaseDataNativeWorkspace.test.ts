// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { it,expect,vi } from 'vitest'
import Workspace from './RailBaseDataNativeWorkspace.vue'
const m=vi.hoisted(()=>({request:vi.fn(),confirm:vi.fn(),download:vi.fn(),scope:{siteId:'8',launchId:'a'.repeat(32)}}))
vi.mock('../../api/client',()=>({apiRequest:m.request}))
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({integerPersistentReadOnly:m.scope}),onPlatformRuntimeStatusChanged:()=>()=>undefined,downloadBackendResource:m.download}))
vi.mock('../../components/feedback/useConfirm',()=>({useConfirm:()=>({confirm:m.confirm})}))
it('registers confirmed native vehicle home and reads actual vehicle/list without fabricating station sequence',async()=>{
  const data={site_id:8,launch_id:m.scope.launchId,stations:[{org_id:1,name:'A'},{org_id:2,name:'B'}],segments:[{segment_id:3,from_station:'A',to_station:'B',direction:'UP'}],homes:[{org_id:4,name:'Depot',kind:'depot',parent_org_id:null}],vehicles:[]}
  m.confirm.mockResolvedValue(true)
  m.request.mockImplementation(async(path:string,options?:{method?:string})=>path.includes('/ready')?{site_id:8,launch_id:m.scope.launchId,status:'ready',rail_vehicle_create_enabled:true,rail_vehicle_edit_enabled:true}:options?.method==='PUT'?{...data,vehicle_id:6,vehicles:[{vehicle_id:6,fleet_code:'Train-A-corrected',home_org_id:null,home_name:null}]}:options?.method==='POST'?{...data,vehicle_id:6,vehicles:[{vehicle_id:6,fleet_code:'Train-A',home_org_id:4,home_name:'Depot'}]}:data)
  const wrapper=mount(Workspace,{global:{stubs:{ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},ElAlert:{props:['title'],template:'<p>{{title}}</p>'},
    ElTabs:{template:'<section><slot/></section>'},ElTabPane:{template:'<section><slot/></section>'},
    ElInput:{props:['modelValue'],emits:['update:modelValue'],template:'<input :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)"/>'},
    ElSelect:{props:['modelValue'],emits:['update:modelValue'],template:'<select :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><slot/></select>'},
    ElOption:{props:['label','value'],template:'<option :value="value">{{label}}</option>'},
    NcDataTable:{props:['data'],template:'<div>{{JSON.stringify(data)}}<slot v-for="row in data" name="cell-actions" :row="row"/></div>'},RouterLink:{template:'<span><slot/></span>'}}}})
  await flushPromises()
  expect(wrapper.text()).toContain('列表顺序不表示线路站序')
  await wrapper.get('input').setValue('Train-A')
  await wrapper.get('[data-testid="vehicle-home"]').setValue('4')
  await wrapper.get('[data-testid="vehicle-register"]').trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/rail-base-data/vehicles?'),expect.objectContaining({method:'POST',body:'{"fleet_code":"Train-A","home":{"org_id":"4","name":"Depot","kind":"depot","parent_org_id":null}}'}))
  expect(wrapper.text()).toContain('车辆基础信息已保存并独立读回')
  expect(wrapper.text()).toContain('Train-A')
  await wrapper.findAll('button').find(b=>b.text()==='编辑')!.trigger('click')
  await wrapper.get('input').setValue('Train-A-corrected')
  await wrapper.get('[data-testid="vehicle-home"]').setValue('__unknown__')
  await wrapper.get('[data-testid="vehicle-register"]').trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/rail-base-data/vehicles/6?'),expect.objectContaining({method:'PUT',body:'{"fleet_code":"Train-A-corrected","home":null,"expected_fleet_code":"Train-A","expected_home_org_id":"4"}'}))
  expect(wrapper.text()).toContain('Train-A-corrected')
  m.download.mockResolvedValue({status:'saved'})
  await wrapper.get('[data-testid="rail-export-vehicles"]').trigger('click');await flushPromises()
  expect(m.download).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({apiPath:'/api/v2/integer/catalog/rail-base-data/export',query:{site_id:'8',requested_launch_id:m.scope.launchId,category:'vehicles'}}))
  expect(wrapper.text()).toContain('已保存当前局点车辆基础信息')
  wrapper.unmount()
})
