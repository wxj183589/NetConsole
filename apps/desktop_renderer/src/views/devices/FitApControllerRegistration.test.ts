// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { reactive, nextTick } from 'vue'
import { afterEach,beforeEach,it,expect,vi } from 'vitest'
import { clearSiteContext,markSiteContextRollback,markSiteContextSwitching,setActiveSiteContext } from '../../stores/siteContext'
import FitApControllerRegistration from './FitApControllerRegistration.vue'
const m=vi.hoisted(()=>({request:vi.fn(),confirm:vi.fn(),scope:{siteId:'8',launchId:'a'.repeat(32)}}))
vi.mock('../../api/client',()=>({apiRequest:m.request,apiErrorDetail:(cause:Error)=>({status:409,originalMessage:cause.message})}))
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({hostType:'electron',integerPersistentReadOnly:m.scope})}))
vi.mock('../../components/feedback/useConfirm',()=>({useConfirm:()=>({confirm:m.confirm})}))
vi.mock('element-plus',async original=>({...await original<typeof import('element-plus')>(),ElMessage:{success:vi.fn()}}))
beforeEach(()=>{
  m.request.mockReset()
  m.confirm.mockReset()
  setActiveSiteContext({siteId:m.scope.siteId,revision:m.scope.launchId,displayName:'旧局点'})
})
afterEach(()=>clearSiteContext())

function mountRegistration(){
  const binding={site_id:8,launch_id:m.scope.launchId}
  const detail={...binding,device:{device_id:9,name:'AP',kind:'fit_ap',org_id:2,retired:false},addresses:{items:[],has_more:false,next_cursor:null},ports:{items:[],has_more:false,next_cursor:null},controller_id:null,controller_name:null,fit_aps:{items:[],has_more:false,next_cursor:null}}
  m.confirm.mockResolvedValue(true)
  m.request.mockImplementation(async(path:string,opts?:{method?:string})=>path.includes('/ready')?{...binding,model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',fit_ap_controller_create_enabled:true,fit_ap_controller_replace_enabled:true}:opts?.method==='POST'||opts?.method==='PUT'?{...binding,device_id:9,ac_id:10,controller_name:'AC A'}:{...binding,items:[{device_id:10,name:'AC A',kind:'ac',org_id:2,primary_address:'192.0.2.10',backup_address:null,retired:false}],has_more:false,next_cursor:null})
  const w=mount(FitApControllerRegistration,{props:{siteId:'8',launchId:m.scope.launchId,detail,names:new Map([['2','Station']])},global:{stubs:{
    ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
    ElSelect:{props:['modelValue'],emits:['update:modelValue'],template:'<select :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><slot/></select>'},
    ElOption:{props:['label','value','disabled'],template:'<option :value="value" :disabled="disabled">{{label}}</option>'}}}})
  return w
}

it('selects an explicit actual controller from native AC catalog and commits exact snapshot once',async()=>{
  const w=mountRegistration()
  expect(m.request).not.toHaveBeenCalled()
  await w.get('[data-testid="fit-ap-controller-open"]').trigger('click');await flushPromises()
  expect(w.text()).toContain('AC A · Station · 192.0.2.10')
  await w.get('[data-testid="fit-ap-controller-select"]').setValue('10')
  await w.get('[data-testid="fit-ap-controller-confirm"]').trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/devices/9/fit-ap-controller?'),expect.objectContaining({method:'POST',body:'{"ap_name":"AP","ap_org_id":"2","ac_id":"10","ac_name":"AC A","ac_org_id":"2","ac_primary_address":"192.0.2.10","ac_backup_address":null}'}))
  expect(w.text()).toContain('已登记并独立读回 AC AC A')
  expect(w.emitted('saved')).toEqual([['AC A']])
  w.unmount()
})

it('keeps identically labeled ACs selectable by their exact integer identities',async()=>{
  const w=mountRegistration()
  m.request.mockImplementation(async(path:string,opts?:{method?:string})=>path.includes('/ready')?{site_id:8,launch_id:m.scope.launchId,
    model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',fit_ap_controller_create_enabled:true,fit_ap_controller_replace_enabled:true}
    :opts?.method==='POST'||opts?.method==='PUT'?{site_id:8,launch_id:m.scope.launchId,device_id:9,ac_id:11,controller_name:'AC A'}
    :{site_id:8,launch_id:m.scope.launchId,items:[
      {device_id:10,name:'AC A',kind:'ac',org_id:2,primary_address:'192.0.2.10',backup_address:null,retired:false},
      {device_id:11,name:'AC A',kind:'ac',org_id:2,primary_address:'192.0.2.10',backup_address:null,retired:false},
    ],has_more:false,next_cursor:null})
  await w.get('[data-testid="fit-ap-controller-open"]').trigger('click');await flushPromises()
  const options=w.findAll('[data-testid="fit-ap-controller-select"] option')
  expect(options.map(option=>option.text())).toContain('AC A · Station · 192.0.2.10 · ID 10')
  expect(options.map(option=>option.text())).toContain('AC A · Station · 192.0.2.10 · ID 11')
  expect(options.filter(option=>option.attributes('disabled')===undefined)).toHaveLength(2)
  await w.get('[data-testid="fit-ap-controller-select"]').setValue('11')
  await w.get('[data-testid="fit-ap-controller-confirm"]').trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/devices/9/fit-ap-controller?'),expect.objectContaining({
    method:'POST',body:expect.stringContaining('"ac_id":"11"'),
  }))
  w.unmount()
})

async function mountReplacement(period?: string) {
  const w=mountRegistration()
  await w.setProps({detail:{...w.props().detail,controller_id:10,controller_name:'Old AC',controller_assignment_period:period}})
  m.request.mockImplementation(async(path:string,opts?:{method?:string})=>path.includes('/ready')
    ?{site_id:8,launch_id:m.scope.launchId,model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',fit_ap_controller_replace_enabled:true}
    :opts?.method==='PUT'?{site_id:8,launch_id:m.scope.launchId,device_id:9,ac_id:11,controller_name:'New AC'}
    :{site_id:8,launch_id:m.scope.launchId,items:[
      {device_id:10,name:'Old AC',kind:'ac',org_id:2,primary_address:'192.0.2.10',backup_address:null,retired:false},
      {device_id:11,name:'New AC',kind:'ac',org_id:2,primary_address:'192.0.2.11',backup_address:null,retired:false},
    ],has_more:false,next_cursor:null})
  return w
}

it('submits the exact displayed controller and assignment period after confirming the change',async()=>{
  const w=await mountReplacement('9007199254740993')
  await w.get('[data-testid="fit-ap-controller-open"]').trigger('click');await flushPromises()
  const options=w.findAll('[data-testid="fit-ap-controller-select"] option')
  expect(options.map(option=>option.text())).toEqual(['New AC · Station · 192.0.2.11 · ID 11'])
  await w.get('[data-testid="fit-ap-controller-select"]').setValue('11')
  await w.get('[data-testid="fit-ap-controller-confirm"]').trigger('click');await flushPromises()
  expect(m.confirm).toHaveBeenCalledWith(expect.objectContaining({title:'更换所属 AC',message:expect.stringContaining('Old AC · ID 10')}))
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/devices/9/fit-ap-controller?'),expect.objectContaining({
    method:'PUT',body:'{"ap_name":"AP","ap_org_id":"2","ac_id":"11","ac_name":"New AC","ac_org_id":"2","ac_primary_address":"192.0.2.11","ac_backup_address":null,"expected_ac_id":"10","expected_assignment_period":"9007199254740993"}',
  }))
  expect(w.text()).toContain('已更换并独立读回 AC New AC')
  expect(w.emitted('saved')).toEqual([['New AC']])
  w.unmount()
})

it.each([undefined, '00', '-1', '9223372036854775808', '0\n'])('disables replacement for period %s', async period => {
  const w = await mountReplacement(period)
  expect(w.get('[data-testid="fit-ap-controller-open"]').attributes('disabled')).toBeDefined()
  await w.get('[data-testid="fit-ap-controller-open"]').trigger('click')
  expect(m.request).not.toHaveBeenCalled()
  w.unmount()
})

it('invalidates an open confirmation when the same controller returns under a new assignment period', async () => {
  const w = await mountReplacement('0')
  await w.get('[data-testid="fit-ap-controller-open"]').trigger('click')
  await flushPromises()
  await w.get('[data-testid="fit-ap-controller-select"]').setValue('11')
  let finishConfirmation!: (confirmed: boolean) => void
  m.confirm.mockReturnValueOnce(new Promise<boolean>(resolve => { finishConfirmation = resolve }))
  await w.get('[data-testid="fit-ap-controller-confirm"]').trigger('click')
  expect(m.confirm).toHaveBeenCalledOnce()

  await w.setProps({ detail: { ...w.props().detail, controller_assignment_period: '2' } })
  finishConfirmation(true)
  await flushPromises()

  expect(m.request).toHaveBeenCalledTimes(1)
  expect(w.emitted('saved')).toBeUndefined()
  expect(w.find('[data-testid="fit-ap-controller-select"]').exists()).toBe(false)
  w.unmount()
})

it.each(['name', 'org_id', 'kind', 'controller_name'] as const)('invalidates confirmation when displayed %s changes', async field => {
  const w = await mountReplacement('0')
  const detail = reactive({ ...w.props().detail, device: { ...w.props().detail.device } })
  await w.setProps({ detail })
  await w.get('[data-testid="fit-ap-controller-open"]').trigger('click')
  await flushPromises()
  await w.get('[data-testid="fit-ap-controller-select"]').setValue('11')
  let finish!: (confirmed: boolean) => void
  m.confirm.mockReturnValueOnce(new Promise<boolean>(resolve => { finish = resolve }))
  await w.get('[data-testid="fit-ap-controller-confirm"]').trigger('click')
  if (field === 'controller_name') detail.controller_name = 'Renamed old AC'
  else if (field === 'name') detail.device.name = 'Renamed AP'
  else if (field === 'kind') detail.device.kind = 'switch'
  else detail.device.org_id = 3
  await nextTick()
  finish(true)
  await flushPromises()
  expect(m.request).toHaveBeenCalledTimes(1)
  expect(w.emitted('saved')).toBeUndefined()
  expect(w.find('[data-testid="fit-ap-controller-select"]').exists()).toBe(false)
  w.unmount()
})

it('discards ready reply after in-place organization changes and requires fresh confirmation', async () => {
  const w = mountRegistration()
  const detail = reactive({ ...w.props().detail, device: { ...w.props().detail.device } })
  await w.setProps({ detail })
  await w.get('[data-testid="fit-ap-controller-open"]').trigger('click')
  await flushPromises()
  await w.get('[data-testid="fit-ap-controller-select"]').setValue('10')
  let finish!: (value: unknown) => void
  m.request.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  await w.get('[data-testid="fit-ap-controller-confirm"]').trigger('click')
  await flushPromises()
  detail.device.org_id = 3
  await nextTick()
  finish({ site_id: 8, launch_id: m.scope.launchId, model: 'netconsole-v2-integer', schema_version: 1,
    status: 'ready', profile: 'persistent-readonly', fit_ap_controller_create_enabled: true })
  await flushPromises()
  expect(m.request).toHaveBeenCalledTimes(2)
  expect(w.emitted('saved')).toBeUndefined()
  await w.get('[data-testid="fit-ap-controller-open"]').trigger('click')
  await flushPromises()
  await w.get('[data-testid="fit-ap-controller-select"]').setValue('10')
  await w.get('[data-testid="fit-ap-controller-confirm"]').trigger('click')
  await flushPromises()
  expect(m.confirm).toHaveBeenCalledTimes(2)
  expect(m.request).toHaveBeenLastCalledWith(expect.stringContaining('/fit-ap-controller?'), expect.objectContaining({
    method: 'POST', body: expect.stringContaining('"ap_org_id":"3"'),
  }))
  expect(w.emitted('saved')).toEqual([['AC A']])
  w.unmount()
})

it('requires updated detail and confirmation after a replacement conflict', async () => {
  const w = await mountReplacement('0')
  async function confirmReplacement() {
    await w.get('[data-testid="fit-ap-controller-open"]').trigger('click')
    await flushPromises()
    await w.get('[data-testid="fit-ap-controller-select"]').setValue('11')
    await w.get('[data-testid="fit-ap-controller-confirm"]').trigger('click')
    await flushPromises()
  }

  const response = m.request.getMockImplementation()!
  m.request.mockImplementation((path: string, opts?: { method?: string }) => opts?.method === 'PUT'
    ? Promise.reject(new Error('registered FIT-AP controller changed or is missing')) : response(path, opts))
  await confirmReplacement()
  expect(w.get('[data-testid="fit-ap-controller-open"]').attributes('disabled')).toBeDefined()
  expect(w.emitted('saved')).toBeUndefined()
  await w.get('[data-testid="fit-ap-controller-refresh"]').trigger('click')
  expect(w.emitted('refresh')).toHaveLength(1)

  m.request.mockImplementation(response)
  await w.setProps({ detail: { ...w.props().detail, controller_assignment_period: '2' } })
  await confirmReplacement()
  expect(m.confirm).toHaveBeenCalledTimes(2)
  expect(m.request).toHaveBeenLastCalledWith(expect.stringContaining('/fit-ap-controller?'), expect.objectContaining({
    method: 'PUT', body: expect.stringContaining('"expected_assignment_period":"2"'),
  }))
  expect(w.emitted('saved')).toEqual([['New AC']])
  w.unmount()
})

it.each(['switching','rollback'] as const)('invalidates old FIT-AP confirmation with the previous runtime still bound (%s)',async state=>{
  const w=mountRegistration()
  await w.get('[data-testid="fit-ap-controller-open"]').trigger('click');await flushPromises()
  await w.get('[data-testid="fit-ap-controller-select"]').setValue('10')
  let finishConfirmation!: (confirmed:boolean) => void
  m.confirm.mockReturnValueOnce(new Promise<boolean>(resolve=>{finishConfirmation=resolve}))
  await w.get('[data-testid="fit-ap-controller-confirm"]').trigger('click')
  expect(m.confirm).toHaveBeenCalledOnce()

  markSiteContextSwitching()
  if(state==='rollback')markSiteContextRollback()
  finishConfirmation(true)
  await flushPromises()

  expect(m.request).toHaveBeenCalledTimes(1)
  expect(w.emitted('saved')).toBeUndefined()
  expect(w.find('[data-testid="fit-ap-controller-select"]').exists()).toBe(false)
  expect(w.get('[data-testid="fit-ap-controller-open"]').attributes('disabled')!==undefined).toBe(state==='switching')
  w.unmount()
})

it('does not dispatch the association when the ready reply arrives after a site switch',async()=>{
  const w=mountRegistration()
  await w.get('[data-testid="fit-ap-controller-open"]').trigger('click');await flushPromises()
  await w.get('[data-testid="fit-ap-controller-select"]').setValue('10')
  let finishReady!: (value:unknown) => void
  m.request.mockReturnValueOnce(new Promise(resolve=>{finishReady=resolve}))
  await w.get('[data-testid="fit-ap-controller-confirm"]').trigger('click');await flushPromises()
  expect(m.request).toHaveBeenLastCalledWith(expect.stringContaining('/ready'),expect.any(Object))

  markSiteContextSwitching()
  setActiveSiteContext({siteId:'18',revision:'b'.repeat(32),displayName:'新局点'})
  finishReady({site_id:8,launch_id:m.scope.launchId,model:'netconsole-v2-integer',schema_version:1,
    status:'ready',profile:'persistent-readonly',fit_ap_controller_create_enabled:true})
  await flushPromises()

  expect(m.request).toHaveBeenCalledTimes(2)
  expect(w.emitted('saved')).toBeUndefined()
  expect(w.get('[data-testid="fit-ap-controller-open"]').attributes('disabled')).toBeDefined()
  w.unmount()
})
