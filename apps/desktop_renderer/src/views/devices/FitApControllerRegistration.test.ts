// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { it,expect,vi } from 'vitest'
import FitApControllerRegistration from './FitApControllerRegistration.vue'
const m=vi.hoisted(()=>({request:vi.fn(),confirm:vi.fn(),scope:{siteId:'8',launchId:'a'.repeat(32)}}))
vi.mock('../../api/client',()=>({apiRequest:m.request,apiErrorDetail:()=>({status:409,originalMessage:'already has a registered controller'})}))
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({hostType:'electron',integerPersistentReadOnly:m.scope})}))
vi.mock('../../components/feedback/useConfirm',()=>({useConfirm:()=>({confirm:m.confirm})}))
vi.mock('element-plus',async original=>({...await original<typeof import('element-plus')>(),ElMessage:{success:vi.fn()}}))
it('selects an explicit actual controller from native AC catalog and commits exact snapshot once',async()=>{
  const binding={site_id:8,launch_id:m.scope.launchId}
  const detail={...binding,device:{device_id:9,name:'AP',kind:'fit_ap',org_id:2,retired:false},addresses:{items:[],has_more:false,next_cursor:null},ports:{items:[],has_more:false,next_cursor:null},controller_id:null,controller_name:null,fit_aps:{items:[],has_more:false,next_cursor:null}}
  m.confirm.mockResolvedValue(true)
  m.request.mockImplementation(async(path:string,opts?:{method?:string})=>path.includes('/ready')?{...binding,model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',fit_ap_controller_create_enabled:true}:opts?.method==='POST'?{...binding,device_id:9,ac_id:10,controller_name:'AC A'}:{...binding,items:[{device_id:10,name:'AC A',kind:'ac',org_id:2,primary_address:'192.0.2.10',backup_address:null,retired:false}],has_more:false,next_cursor:null})
  const w=mount(FitApControllerRegistration,{props:{siteId:'8',launchId:m.scope.launchId,detail,names:new Map([['2','Station']])},global:{stubs:{
    ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
    ElSelect:{props:['modelValue'],emits:['update:modelValue'],template:'<select :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><slot/></select>'},
    ElOption:{props:['label','value','disabled'],template:'<option :value="value" :disabled="disabled">{{label}}</option>'}}}})
  expect(m.request).not.toHaveBeenCalled()
  await w.get('[data-testid="fit-ap-controller-open"]').trigger('click');await flushPromises()
  expect(w.text()).toContain('AC A · Station · 192.0.2.10')
  await w.get('[data-testid="fit-ap-controller-select"]').setValue('10')
  await w.get('[data-testid="fit-ap-controller-confirm"]').trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/devices/9/fit-ap-controller?'),expect.objectContaining({method:'POST',body:'{"ap_name":"AP","ap_org_id":"2","ac_id":"10","ac_name":"AC A","ac_org_id":"2","ac_primary_address":"192.0.2.10","ac_backup_address":null}'}))
  expect(w.text()).toContain('已登记并独立读回 AC AC A')
  expect(w.emitted('created')).toEqual([['AC A']])
  w.unmount()
})
