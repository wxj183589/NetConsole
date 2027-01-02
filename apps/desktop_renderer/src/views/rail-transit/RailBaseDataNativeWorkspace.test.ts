// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { beforeEach,it,expect,vi } from 'vitest'
import Workspace from './RailBaseDataNativeWorkspace.vue'
const m=vi.hoisted(()=>({request:vi.fn(),confirm:vi.fn(),download:vi.fn(),scope:{siteId:'8',launchId:'a'.repeat(32)},listeners:new Set<(status:{state:string})=>void>()}))
const emptyOperatingScope={station_ids:[],segment_ids:[]}
vi.mock('../../api/client',()=>({apiRequest:m.request}))
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({integerPersistentReadOnly:m.scope}),onPlatformRuntimeStatusChanged:(listener:(status:{state:string})=>void)=>{m.listeners.add(listener);return ()=>m.listeners.delete(listener)},downloadBackendResource:m.download}))
vi.mock('../../components/feedback/useConfirm',()=>({useConfirm:()=>({confirm:m.confirm})}))
beforeEach(()=>{vi.resetAllMocks();m.scope={siteId:'8',launchId:'a'.repeat(32)};m.listeners.clear();m.confirm.mockResolvedValue(true)})
it('maintains native rail resources and verifies the registered station pair on readback',async()=>{
  const data={site_id:8,launch_id:m.scope.launchId,stations:[{org_id:1,name:'A',parent_org_id:10,parent_name:'Line 1'},{org_id:2,name:'A',parent_org_id:20,parent_name:'Line 2'}],segments:[] as {segment_id:number;from_org_id:number;to_org_id:number;from_station:string;to_station:string;direction:string}[],homes:[{org_id:4,name:'Depot',kind:'depot',parent_org_id:10,parent_name:'Line 1'},{org_id:5,name:'Depot',kind:'depot',parent_org_id:20,parent_name:'Line 2'}],vehicles:[] as {vehicle_id:number;fleet_code:string;home_org_id:number|null;home_name:string|null;operating_scope:{station_ids:number[];segment_ids:number[]}}[],vehicle_assignments:[] as {assignment_id:number;vehicle_id:number;fleet_code:string;device_id:number;device_name:string;address_id:number;address:string;role:'PRIMARY'|'BACKUP';effective_from:string;effective_until:string|null}[],mr_addresses:[] as {device_id:number;device_name:string;address_id:number;address:string;role:'PRIMARY'|'BACKUP'}[],vehicle_assignment_schema_enabled:false}
  m.confirm.mockResolvedValue(true)
  let current={...data}
  let mismatchedReadback=true
  m.request.mockImplementation(async(path:string,options?:{method?:string;body?:string})=>{
    if(path.includes('/ready'))return {site_id:8,launch_id:m.scope.launchId,status:'ready',rail_vehicle_create_enabled:true,rail_vehicle_edit_enabled:true,rail_placement_edit_enabled:true,organization_rename_enabled:true,organization_retire_unused_enabled:true}
    if(path.includes('/organizations/4/rename')){const payload=JSON.parse(options?.body||'{}');current={...current,homes:current.homes.map(row=>row.org_id===4?{...row,name:payload.name}:row)};return {site_id:8,launch_id:m.scope.launchId,org_id:4}}
    if(path.includes('/organizations/1/rename')){const payload=JSON.parse(options?.body||'{}');current={...current,stations:current.stations.map(row=>row.org_id===1?{...row,name:payload.name}:row)};return {site_id:8,launch_id:m.scope.launchId,org_id:1}}
    if(path.includes('/organizations/4/retire')){current={...current,homes:current.homes.filter(row=>row.org_id!==4)};return {site_id:8,launch_id:m.scope.launchId,org_id:4,retired:true}}
    if(path.includes('/rail-placement/segments/7')){
      const payload=JSON.parse(options?.body||'{}')
      current={...current,segments:current.segments.map(row=>row.segment_id===7?{...row,direction:payload.direction}:row)}
      return {site_id:8,launch_id:m.scope.launchId,segment_id:7,stations:current.stations,segments:current.segments,aps:[],placements:[]}
    }
    if(path.includes('/rail-placement/segments')){
      const segment={segment_id:7,from_org_id:1,to_org_id:2,direction:'UP'}
      current={...current,segments:[{...segment,to_org_id:mismatchedReadback?1:2,from_station:'A-renamed',to_station:'A'}]}
      return {site_id:8,launch_id:m.scope.launchId,stations:current.stations,segments:[segment],aps:[],placements:[],segment_id:7}
    }
    if(options?.method==='POST'){current={...current,vehicles:[{vehicle_id:6,fleet_code:'Train-A',home_org_id:5,home_name:'Depot',operating_scope:emptyOperatingScope}]};return {...current,vehicle_id:6}}
    if(options?.method==='PUT'){current={...current,vehicles:[{vehicle_id:6,fleet_code:'Train-A-corrected',home_org_id:null,home_name:null,operating_scope:emptyOperatingScope}]};return {...current,vehicle_id:6}}
    return current
  })
  const wrapper=mount(Workspace,{global:{stubs:{ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},ElAlert:{props:['title'],template:'<p>{{title}}</p>'},
    ElTabs:{template:'<section><slot/></section>'},ElTabPane:{template:'<section><slot/></section>'},
    ElInput:{props:['modelValue'],emits:['update:modelValue'],template:'<input :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)"/>'},
    ElSelect:{props:['modelValue'],emits:['update:modelValue'],template:'<select :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><slot/></select>'},
    ElOption:{props:['label','value'],template:'<option :value="value">{{label}}</option>'},
    NcDataTable:{props:['data'],template:'<div>{{JSON.stringify(data)}}<slot v-for="row in data" name="cell-actions" :row="row"/></div>'},ElDialog:{props:['modelValue'],template:'<section v-if="modelValue"><slot/><slot name="footer"/></section>'},RouterLink:{template:'<span><slot/></span>'}}}})
  await flushPromises()
  expect(wrapper.text()).toContain('列表顺序不表示线路站序')
  await wrapper.get('input').setValue('Train-A')
  const home=wrapper.get<HTMLSelectElement>('[data-testid="vehicle-home"]')
  expect(home.text()).toContain('Line 1 / Depot (#4)')
  expect(home.text()).toContain('Line 2 / Depot (#5)')
  await home.setValue('5')
  await wrapper.get('[data-testid="vehicle-register"]').trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/rail-base-data/vehicles?'),expect.objectContaining({method:'POST',body:JSON.stringify({fleet_code:'Train-A',home:{org_id:'5',name:'Depot',kind:'depot',parent_org_id:'20'},operating_scope:emptyOperatingScope})}))
  expect(m.confirm).toHaveBeenLastCalledWith(expect.objectContaining({message:expect.stringContaining('Line 2 / Depot (#5)')}))
  expect(wrapper.text()).toContain('车辆基础信息已保存并独立读回')
  expect(wrapper.text()).toContain('Train-A')
  await wrapper.findAll('button').find(b=>b.text()==='编辑')!.trigger('click')
  expect(home.element.value).toBe('5')
  await wrapper.get('input').setValue('Train-A-corrected')
  await wrapper.get('[data-testid="vehicle-home"]').setValue('__unknown__')
  await wrapper.get('[data-testid="vehicle-register"]').trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/rail-base-data/vehicles/6?'),expect.objectContaining({method:'PUT',body:JSON.stringify({fleet_code:'Train-A-corrected',home:null,expected_fleet_code:'Train-A',expected_home_org_id:'5',operating_scope:emptyOperatingScope,expected_operating_scope:emptyOperatingScope})}))
  expect(wrapper.text()).toContain('Train-A-corrected')
  m.download.mockResolvedValue({status:'saved'})
  await wrapper.get('[data-testid="rail-export-vehicles"]').trigger('click');await flushPromises()
  expect(m.download).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({apiPath:'/api/v2/integer/catalog/rail-base-data/export',query:{site_id:'8',requested_launch_id:m.scope.launchId,category:'vehicles'}}))
  expect(wrapper.text()).toContain('已保存当前局点车辆基础信息')
  const stations=wrapper.get('[table-id="rail-base-native-stations"]')
  await stations.findAll('button').find(b=>b.text()==='修改名称')!.trigger('click');await flushPromises()
  const orgInput=wrapper.findAll('input').at(-1)!;await orgInput.setValue('A-renamed')
  await wrapper.findAll('button').find(b=>b.text()==='保存名称')!.trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/organizations/1/rename?site_id=8'),expect.objectContaining({method:'PUT',body:'{"name":"A-renamed","expected_name":"A","expected_kind":"station","expected_parent_id":10}'}))
  expect(wrapper.text()).toContain('A-renamed')
  const from=wrapper.get<HTMLSelectElement>('[data-testid="segment-from"]')
  const to=wrapper.get('[data-testid="segment-to"]')
  expect(from.text()).toContain('Line 1 / A-renamed (#1)')
  expect(from.text()).toContain('Line 2 / A (#2)')
  await from.setValue('1')
  const register=wrapper.findAll('button').find(b=>b.text()==='登记区间')!
  expect(register.element.disabled).toBe(true)
  await to.setValue('2')
  await register.trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/rail-placement/segments?site_id=8&requested_launch_id='),expect.objectContaining({method:'POST',body:'{"from_org_id":"1","to_org_id":"2","direction":"UP"}'}))
  expect(wrapper.text()).toContain('区间登记未核实')
  expect(from.element.value).toBe('1')
  mismatchedReadback=false
  await register.trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('区间 7 已登记并重新读取')
  expect(from.element.value).toBe('')
  const segmentTable=wrapper.get('[table-id="rail-base-native-segments"]')
  await segmentTable.findAll('button').find(button=>button.text()==='修改方向')!.trigger('click')
  await wrapper.findAll('select').at(-1)!.setValue('DOWN')
  await wrapper.findAll('button').find(button=>button.text()==='保存方向')!.trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/rail-placement/segments/7?site_id=8'),expect.objectContaining({method:'PUT',body:'{"expected_direction":"UP","direction":"DOWN"}'}))
  expect(wrapper.text()).toContain('区间 7 方向已修改并重新读取')
  expect(wrapper.get('[table-id="rail-base-native-segments"]').text()).toContain('DOWN')
  await wrapper.findAll('button').find(b=>b.text()==='安全退役')!.trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/organizations/4/retire?site_id=8'),expect.objectContaining({method:'DELETE'}))
  expect(wrapper.get('[table-id="rail-base-native-homes"]').text()).not.toContain('Line 1')
  expect(wrapper.get('[table-id="rail-base-native-homes"]').text()).toContain('Line 2')
  wrapper.unmount()
})

function organizationData(name='Depot A') {
  return {site_id:m.scope.siteId,launch_id:m.scope.launchId,stations:[],segments:[],
    homes:[{org_id:4,name,kind:'depot',parent_org_id:10,parent_name:'Line'}],vehicles:[],vehicle_assignments:[],mr_addresses:[],vehicle_assignment_schema_enabled:false}
}

it('records a confirmed native vehicle to MR address assignment and verifies the Static readback',async()=>{
  const initial={...organizationData(),vehicle_assignment_schema_enabled:true,vehicles:[{vehicle_id:6,fleet_code:'Train-A',home_org_id:4,home_name:'Depot A',operating_scope:emptyOperatingScope}],
    mr_addresses:[{device_id:9,device_name:'MR-9',address_id:12,address:'192.0.2.9',role:'PRIMARY' as const}]}
  const assignment={assignment_id:20,vehicle_id:6,fleet_code:'Train-A',device_id:9,device_name:'MR-9',address_id:12,address:'192.0.2.9',role:'PRIMARY' as const,effective_from:'2026-12-21T00:00:00.000Z',effective_until:null as string|null}
  let current={...initial,vehicle_assignments:[] as typeof assignment[]}
  m.request.mockImplementation(async(path:string,options?:{method?:string})=>{
    if(path.includes('/ready'))return {site_id:m.scope.siteId,launch_id:m.scope.launchId,status:'ready',rail_vehicle_assignment_write_enabled:true}
    if(options?.method==='POST'&&path.includes('/vehicle-assignments')){current={...current,vehicle_assignments:[assignment]};return {...current,assignment_id:20}}
    if(options?.method==='PUT'&&path.includes('/vehicle-assignments/20')){current={...current,vehicle_assignments:[{...assignment,effective_until:'2026-12-22T00:00:00.000Z'}]};return current}
    return current
  })
  const wrapper=mountOrganizations();await flushPromises()
  await wrapper.get('[data-testid="assignment-vehicle"]').setValue('6')
  await wrapper.get('[data-testid="assignment-address"]').setValue('12')
  await wrapper.get('[data-testid="assignment-from"]').setValue(assignment.effective_from)
  await wrapper.get('[data-testid="assignment-save"]').trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/rail-base-data/vehicle-assignments?site_id=8'),expect.objectContaining({method:'POST',body:JSON.stringify({vehicle_id:'6',device_id:'9',address_id:'12',role:'PRIMARY',expected_address:'192.0.2.9',effective_from:assignment.effective_from})}))
  expect(wrapper.get('[table-id="rail-base-native-vehicle-assignments"]').text()).toContain('192.0.2.9')
  expect(wrapper.text()).toContain('车辆 MR 地址关联已保存并重新读取')
  await wrapper.findAll('button').find(button=>button.text()==='修订失效时间')!.trigger('click')
  await wrapper.get('[data-testid="assignment-until"]').setValue('2026-12-22T00:00:00.000Z')
  await wrapper.get('[data-testid="assignment-end-save"]').trigger('click');await flushPromises()
  expect(m.request).toHaveBeenCalledWith(expect.stringContaining('/vehicle-assignments/20?site_id=8'),expect.objectContaining({method:'PUT',body:JSON.stringify({expected_effective_until:null,effective_until:'2026-12-22T00:00:00.000Z'})}))
  expect(wrapper.text()).toContain('车辆 MR 地址关联失效时间已保存并重新读取')
  wrapper.unmount()
})

const SelectStub={props:['modelValue','multiple'],emits:['update:modelValue'],template:'<select :multiple="multiple" :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><slot/></select>'}
function mountOrganizations(){
  return mount(Workspace,{global:{stubs:{
    ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
    ElAlert:{props:['title'],template:'<p>{{title}}</p>'},
    ElTabs:{template:'<section><slot/></section>'},ElTabPane:{template:'<section><slot/></section>'},
    ElInput:{props:['modelValue'],emits:['update:modelValue'],template:'<input :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)"/>'},
    ElSelect:SelectStub,
    ElOption:{props:['label','value'],template:'<option :value="value">{{label}}</option>'},RouterLink:true,
    ElDialog:{props:['modelValue'],template:'<section v-if="modelValue"><slot/><slot name="footer"/></section>'},
    NcDataTable:{props:['data'],template:'<div>{{JSON.stringify(data)}}<slot v-for="row in data" name="cell-actions" :row="row"/></div>'},
  }}})
}
function organizationFixture(){
  const data=organizationData()
  m.request.mockImplementation(async(path:string)=>path.includes('/ready')
    ?{site_id:m.scope.siteId,launch_id:m.scope.launchId,status:'ready',rail_vehicle_create_enabled:true,organization_rename_enabled:true,organization_retire_unused_enabled:true}
    :path.includes('/organizations/')?{site_id:m.scope.siteId,launch_id:m.scope.launchId,org_id:4,retired:true}:data)
  return data
}

it('saves multiple operating references and verifies an independent reload before showing success',async()=>{
  const stations=[{org_id:1,name:'A',parent_org_id:10,parent_name:'Line'},
    {org_id:2,name:'B',parent_org_id:10,parent_name:'Line'}]
  const segments=['UP','DOWN'].map((direction,index)=>({segment_id:7+index,from_org_id:1,to_org_id:2,
    from_station:'A',to_station:'B',direction}))
  const operating={station_ids:[1,2],segment_ids:[7,8]}
  const original={...organizationData(),stations,segments,vehicles:[{vehicle_id:6,fleet_code:'Train A',
    home_org_id:null,home_name:null,operating_scope:emptyOperatingScope}]}
  let current={...original,vehicles:[{...original.vehicles[0]!,operating_scope:emptyOperatingScope as typeof operating}]}
  let staleReadback=true
  m.request.mockImplementation(async(path:string,options?:{method?:string;body?:string})=>{
    if(path.includes('/ready'))return {site_id:m.scope.siteId,launch_id:m.scope.launchId,status:'ready',rail_vehicle_create_enabled:true,rail_vehicle_edit_enabled:true}
    if(options?.method==='PUT'){
      const submitted=JSON.parse(options.body??'{}')
      const scope=submitted.operating_scope.station_ids.length?operating:emptyOperatingScope
      const updated={...current,vehicles:[{...current.vehicles[0]!,operating_scope:scope}]}
      if(!staleReadback)current=updated
      return {...updated,vehicle_id:6}
    }
    return current
  })
  const wrapper=mountOrganizations();await flushPromises()
  await wrapper.findAll('button').find(button=>button.text()==='编辑')!.trigger('click')
  const stationSelect=wrapper.findAllComponents(SelectStub).find(select=>select.attributes('data-testid')==='vehicle-operating-stations')!
  const segmentSelect=wrapper.findAllComponents(SelectStub).find(select=>select.attributes('data-testid')==='vehicle-operating-segments')!
  expect(segmentSelect.text()).toContain('UP')
  expect(segmentSelect.text()).toContain('DOWN')
  stationSelect.vm.$emit('update:modelValue',['1','2'])
  segmentSelect.vm.$emit('update:modelValue',['7','8'])
  await wrapper.get('[data-testid="vehicle-register"]').trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('车辆登记回执未核实')
  expect(wrapper.text()).not.toContain('车辆基础信息已保存并独立读回')

  staleReadback=false
  await wrapper.get('[data-testid="vehicle-register"]').trigger('click');await flushPromises()
  const updates=m.request.mock.calls.filter(([,options])=>options?.method==='PUT')
  expect(JSON.parse(updates.at(-1)![1].body)).toMatchObject({
    operating_scope:{station_ids:['1','2'],segment_ids:['7','8']},expected_operating_scope:emptyOperatingScope,
  })
  expect(wrapper.text()).toContain('车辆基础信息已保存并独立读回')
  await wrapper.findAll('button').find(button=>button.text()==='编辑')!.trigger('click')
  expect(stationSelect.props('modelValue')).toEqual(['1','2'])
  expect(segmentSelect.props('modelValue')).toEqual(['7','8'])
  stationSelect.vm.$emit('update:modelValue',[])
  segmentSelect.vm.$emit('update:modelValue',[])
  await wrapper.get('[data-testid="vehicle-register"]').trigger('click');await flushPromises()
  const cleared=m.request.mock.calls.filter(([,options])=>options?.method==='PUT').at(-1)!
  expect(JSON.parse(cleared[1].body)).toMatchObject({
    operating_scope:emptyOperatingScope,expected_operating_scope:{station_ids:['1','2'],segment_ids:['7','8']},
  })
  expect(wrapper.text()).toContain('车辆基础信息已保存并独立读回')
  wrapper.unmount()
})
async function organizationAction(wrapper:ReturnType<typeof mountOrganizations>,action:'rename'|'retire'){
  if(action==='rename'){
    await wrapper.findAll('button').find(button=>button.text()==='修改名称')!.trigger('click')
    await wrapper.findAll('input').at(-1)!.setValue('Depot renamed')
  }
  return wrapper.findAll('button').find(button=>button.text()===(action==='rename'?'保存名称':'安全退役'))!
}

for(const category of ['stations','homes'] as const){
  const states=(['unchanged','missing','wrong-id','moved','duplicate','wrong-kind','saved'] as const).filter(state=>category==='homes'||state!=='wrong-kind')
  it.each(states)(`verifies ${category} rename readback when %s`,async state=>{
    const data=organizationData()
    const original=data.homes[0]!
    const row=category==='stations'?{org_id:original.org_id,name:original.name,parent_org_id:original.parent_org_id,parent_name:original.parent_name}:original
    const initial={...data,[category]:[row],...(category==='stations'?{homes:[]}: {})}
    m.request.mockImplementation(async(path:string)=>path.includes('/ready')
      ?{site_id:m.scope.siteId,launch_id:m.scope.launchId,status:'ready',organization_rename_enabled:true}:initial)
    const wrapper=mountOrganizations();await flushPromises()
    const button=await organizationAction(wrapper,'rename')
    const updated={...row,name:state==='unchanged'?row.name:'Depot renamed',
      org_id:state==='wrong-id'?44:row.org_id,parent_org_id:state==='moved'?20:row.parent_org_id,
      ...(state==='wrong-kind'?{kind:'parking_yard'}:{})}
    const rows=state==='missing'?[]:state==='duplicate'?[updated,updated]:[updated]
    const before=m.request.getMockImplementation()!
    m.request.mockImplementation(async(path:string)=>path.includes('/ready')?before(path)
      :path.includes('/organizations/')?{site_id:m.scope.siteId,launch_id:m.scope.launchId,org_id:row.org_id}:{...initial,[category]:rows})
    await button.trigger('click');await flushPromises()
    const accepted=state==='saved'
    expect(wrapper.text().includes('基础组织已修改并重新读取')).toBe(accepted)
    if(!accepted){
      expect(wrapper.text()).toContain('基础组织修改结果未核实')
      expect(wrapper.findAll('input').at(-1)!.element.value).toBe('Depot renamed')
      expect(wrapper.get(`[table-id="rail-base-native-${category}"]`).text()).toContain('Depot A')
    }
    wrapper.unmount()
  })
}

it.each(['unchanged','other-category','retired'] as const)('verifies organization retirement readback when %s',async state=>{
  const initial=organizationFixture()
  const wrapper=mountOrganizations();await flushPromises()
  const button=await organizationAction(wrapper,'retire')
  const before=m.request.getMockImplementation()!
  m.request.mockImplementation(async(path:string)=>path.includes('/ready')||path.includes('/organizations/')?before(path)
    :{...initial,homes:state==='unchanged'?initial.homes:[],stations:state==='other-category'?[initial.homes[0]!]:[]})
  await button.trigger('click');await flushPromises()
  expect(wrapper.text().includes('基础组织已安全退役并重新读取')).toBe(state==='retired')
  if(state!=='retired'){
    expect(wrapper.text()).toContain('基础组织退役结果未核实')
    expect(wrapper.get('[table-id="rail-base-native-homes"]').text()).toContain('Depot A')
  }
  wrapper.unmount()
})

it.each(['rename','retire'] as const)('uses the actual organization %s permission independently from vehicle creation',async action=>{
  const data=organizationData()
  const flag=action==='rename'?'organization_rename_enabled':'organization_retire_unused_enabled'
  let permitted=false
  m.request.mockImplementation(async(path:string)=>path.includes('/ready')
    ?{site_id:m.scope.siteId,launch_id:m.scope.launchId,status:'ready',rail_vehicle_create_enabled:!permitted,[flag]:permitted}:data)
  const wrapper=mountOrganizations();await flushPromises()
  const label=action==='rename'?'修改名称':'安全退役'
  expect(wrapper.findAll('button').some(button=>button.text()===label)).toBe(false)
  permitted=true
  await wrapper.findAll('button').find(button=>button.text()==='刷新')!.trigger('click');await flushPromises()
  expect(wrapper.findAll('button').some(button=>button.text()===label)).toBe(true)
  expect(wrapper.find('[data-testid="vehicle-register"]').exists()).toBe(false)
  wrapper.unmount()
})

for(const action of ['rename','retire'] as const){
  it.each(['revoked','unavailable','wrong-launch'] as const)(`rechecks organization ${action} permission after confirmation when %s`,async state=>{
    organizationFixture()
    const wrapper=mountOrganizations();await flushPromises()
    let accept!:(value:boolean)=>void
    m.confirm.mockReturnValueOnce(new Promise<boolean>(resolve=>{accept=resolve}))
    const button=await organizationAction(wrapper,action)
    await button.trigger('click');await flushPromises()
    const before=m.request.getMockImplementation()!
    const flag=action==='rename'?'organization_rename_enabled':'organization_retire_unused_enabled'
    m.request.mockImplementation(async(path:string,options?:unknown)=>{
      if(!path.includes('/ready'))return before(path,options)
      if(state==='unavailable')throw Error('readiness offline')
      return {site_id:'8',launch_id:state==='wrong-launch'?'f'.repeat(32):m.scope.launchId,status:'ready',
        rail_vehicle_create_enabled:true,organization_rename_enabled:true,organization_retire_unused_enabled:true,[flag]:state!=='revoked'}
    })
    accept(true);await flushPromises()
    expect(m.request.mock.calls.filter(([path])=>String(path).includes('/organizations/'))).toHaveLength(0)
    expect(wrapper.text()).toContain('当前操作授权未确认，未执行写入。请刷新后重试。')
    expect(wrapper.text()).not.toContain('基础组织已修改')
    expect(wrapper.text()).not.toContain('基础组织已安全退役')
    if(action==='rename')expect(wrapper.findAll('button').find(item=>item.text()==='保存名称')!.element.disabled).toBe(true)
    wrapper.unmount()
  })
}

it.each(['rename','retire'] as const)('prevents duplicate organization %s while confirmation is pending',async action=>{
  organizationFixture()
  const wrapper=mountOrganizations();await flushPromises()
  let accept!:(value:boolean)=>void
  m.confirm.mockReturnValueOnce(new Promise<boolean>(resolve=>{accept=resolve}))
  const button=await organizationAction(wrapper,action)
  await button.trigger('click');await flushPromises()
  await button.trigger('click');await flushPromises()
  expect(m.confirm).toHaveBeenCalledTimes(1)
  accept(true);await flushPromises()
  expect(m.request.mock.calls.filter(([path])=>String(path).includes('/organizations/'))).toHaveLength(1)
  wrapper.unmount()
})

it.each(['rename','retire'] as const)('releases the organization %s lock after cancellation',async action=>{
  organizationFixture()
  const wrapper=mountOrganizations();await flushPromises()
  m.confirm.mockResolvedValueOnce(false)
  const button=await organizationAction(wrapper,action)
  await button.trigger('click');await flushPromises()
  expect(m.request.mock.calls.filter(([path])=>String(path).includes('/organizations/'))).toHaveLength(0)
  expect(m.request.mock.calls.filter(([path])=>String(path).includes('/ready'))).toHaveLength(1)
  expect(wrapper.findAll('button').find(item=>item.text()==='刷新')!.element.disabled).toBe(false)
  await button.trigger('click');await flushPromises()
  expect(m.confirm).toHaveBeenCalledTimes(2)
  expect(m.request.mock.calls.filter(([path])=>String(path).includes('/organizations/'))).toHaveLength(1)
  wrapper.unmount()
})

it.each(['rename','retire'] as const)('does not dispatch organization %s after a site switch during confirmation',async action=>{
  organizationFixture()
  const wrapper=mountOrganizations();await flushPromises()
  let accept!:(value:boolean)=>void
  m.confirm.mockReturnValueOnce(new Promise<boolean>(resolve=>{accept=resolve}))
  const button=await organizationAction(wrapper,action)
  await button.trigger('click');await flushPromises()
  m.scope={siteId:'9',launchId:'b'.repeat(32)}
  for(const listener of m.listeners)listener({state:'ready'})
  await flushPromises()
  accept(true);await flushPromises()
  expect(m.request.mock.calls.filter(([path])=>String(path).includes('/organizations/'))).toHaveLength(0)
  expect(wrapper.text()).not.toContain('基础组织已修改')
  expect(wrapper.text()).not.toContain('基础组织已安全退役')
  wrapper.unmount()
})

it('ignores the retired organization readback after rebinding to another site',async()=>{
  const old=organizationFixture()
  const wrapper=mountOrganizations();await flushPromises()
  let finish!:(value:ReturnType<typeof organizationData>)=>void
  const pending=new Promise<ReturnType<typeof organizationData>>(resolve=>{finish=resolve})
  m.request.mockImplementation(async(path:string)=>{
    if(path.includes('/ready'))return {site_id:m.scope.siteId,launch_id:m.scope.launchId,status:'ready',rail_vehicle_create_enabled:true,organization_rename_enabled:true,organization_retire_unused_enabled:true}
    if(path.includes('/organizations/'))return {site_id:'8',launch_id:old.launch_id,org_id:4,retired:true}
    if(path.includes('site_id=8'))return pending
    return organizationData('Site B Depot')
  })
  const button=await organizationAction(wrapper,'retire')
  await button.trigger('click');await flushPromises()
  m.scope={siteId:'9',launchId:'b'.repeat(32)}
  for(const listener of m.listeners)listener({state:'ready'})
  await flushPromises()
  expect(wrapper.text()).toContain('Site B Depot')
  finish({...old,homes:[]});await flushPromises()
  expect(wrapper.text()).toContain('Site B Depot')
  expect(wrapper.text()).not.toContain('基础组织已安全退役')
  wrapper.unmount()
})

for(const action of ['create','edit'] as const){
  it.each(['revoked','unavailable','wrong-launch'] as const)(`rechecks vehicle ${action} permission after confirmation when %s`,async state=>{
    const data={...organizationData(),vehicles:[{vehicle_id:6,fleet_code:'Existing train',home_org_id:4,home_name:'Depot A',operating_scope:emptyOperatingScope}]}
    const ready={site_id:'8',launch_id:m.scope.launchId,status:'ready',rail_vehicle_create_enabled:true,rail_vehicle_edit_enabled:true}
    m.request.mockImplementation(async(path:string)=>path.includes('/ready')?ready:{...data,vehicle_id:6})
    const wrapper=mountOrganizations();await flushPromises()
    if(action==='edit'){await wrapper.findAll('button').find(button=>button.text()==='编辑')!.trigger('click');await flushPromises()}
    await wrapper.findAll('input')[0]!.setValue('Updated train')
    await wrapper.get('[data-testid="vehicle-home"]').setValue('4')
    let accept!:(value:boolean)=>void
    m.confirm.mockReturnValueOnce(new Promise<boolean>(resolve=>{accept=resolve}))
    await wrapper.get('[data-testid="vehicle-register"]').trigger('click');await flushPromises()
    const flag=action==='create'?'rail_vehicle_create_enabled':'rail_vehicle_edit_enabled'
    m.request.mockImplementation(async(path:string)=>{
      if(!path.includes('/ready'))return {...data,vehicle_id:6}
      if(state==='unavailable')throw Error('readiness offline')
      return {...ready,launch_id:state==='wrong-launch'?'f'.repeat(32):ready.launch_id,[flag]:state!=='revoked'}
    })
    accept(true);await flushPromises()
    expect(m.request.mock.calls.filter(([path])=>String(path).includes('/vehicles'))).toHaveLength(0)
    expect(wrapper.text()).toContain('当前操作授权未确认，未执行写入。请刷新后重试。')
    expect(wrapper.text()).not.toContain('车辆基础信息已保存')
    if(action==='edit')expect(wrapper.get('[data-testid="vehicle-register"]').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })
}

it.each(['create','edit'] as const)('cancels vehicle %s without rechecking or writing',async action=>{
  const data={...organizationData(),vehicles:[{vehicle_id:6,fleet_code:'Existing train',home_org_id:4,home_name:'Depot A',operating_scope:emptyOperatingScope}]}
  m.request.mockImplementation(async(path:string)=>path.includes('/ready')
    ?{site_id:'8',launch_id:m.scope.launchId,status:'ready',rail_vehicle_create_enabled:true,rail_vehicle_edit_enabled:true}:data)
  const wrapper=mountOrganizations();await flushPromises()
  if(action==='edit'){await wrapper.findAll('button').find(button=>button.text()==='编辑')!.trigger('click');await flushPromises()}
  await wrapper.findAll('input')[0]!.setValue('Updated train')
  await wrapper.get('[data-testid="vehicle-home"]').setValue('4')
  m.confirm.mockResolvedValueOnce(false)
  await wrapper.get('[data-testid="vehicle-register"]').trigger('click');await flushPromises()
  expect(m.request.mock.calls.filter(([path])=>String(path).includes('/ready'))).toHaveLength(1)
  expect(m.request.mock.calls.filter(([path])=>String(path).includes('/vehicles'))).toHaveLength(0)
  expect(wrapper.get('[data-testid="vehicle-register"]').attributes('disabled')).toBeUndefined()
  wrapper.unmount()
})

for(const action of ['rename','retire'] as const){
  it.each(['rebound','unmounted'] as const)(`ignores late organization ${action} authorization after the workspace is %s`,async state=>{
    organizationFixture()
    const wrapper=mountOrganizations();await flushPromises()
    const original={...m.scope}
    let complete!:(value:unknown)=>void
    let signal:AbortSignal|undefined
    let held=false
    m.request.mockImplementation(async(path:string,options?:{signal?:AbortSignal})=>{
      if(path.includes('/ready')){
        if(!held){held=true;signal=options?.signal;return new Promise(resolve=>{complete=resolve})}
        return {site_id:m.scope.siteId,launch_id:m.scope.launchId,status:'ready',organization_rename_enabled:true,organization_retire_unused_enabled:true}
      }
      return organizationData('Rebound depot')
    })
    const button=await organizationAction(wrapper,action)
    await button.trigger('click');await flushPromises()
    expect(held).toBe(true)
    if(state==='unmounted')wrapper.unmount()
    else{
      m.scope={siteId:original.siteId,launchId:'b'.repeat(32)}
      for(const listener of m.listeners)listener({state:'ready'})
      await flushPromises()
      expect(wrapper.text()).toContain('Rebound depot')
    }
    expect(signal?.aborted).toBe(true)
    complete({site_id:original.siteId,launch_id:original.launchId,status:'ready',organization_rename_enabled:true,organization_retire_unused_enabled:true})
    await flushPromises()
    expect(m.request.mock.calls.filter(([path])=>String(path).includes('/organizations/'))).toHaveLength(0)
    if(state==='rebound'){
      expect(wrapper.text()).toContain('Rebound depot')
      expect(wrapper.text()).not.toContain('当前操作授权未确认')
      expect(wrapper.text()).not.toContain('基础组织已修改')
      expect(wrapper.text()).not.toContain('基础组织已安全退役')
      wrapper.unmount()
    }
  })
}
