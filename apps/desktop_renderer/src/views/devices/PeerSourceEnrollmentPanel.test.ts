// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
const mocks=vi.hoisted(()=>({apiRequest:vi.fn(),save:vi.fn()}))
vi.mock('../../api/client',()=>mocks)
vi.mock('../../platform/runtime',()=>({getPlatformAdapter:()=>({saveV2PeerDescriptor:mocks.save})}))
import Panel from './PeerSourceEnrollmentPanel.vue'

const props={siteId:'8',launchId:'a'.repeat(32),deviceId:'11',name:'switch',kind:'switch',
  addresses:[{address_id:'21',role:'PRIMARY',address:'192.0.2.1'}]}
const issue={kind:'netconsole-v2-peer-source',schema:1,site_id:'8',source_id:'2',generation_id:'1',name:'local-collector:field',static_snapshot_sha256:'b'.repeat(64)}
const mapping={kind:'netconsole-v2-peer-device-review',schema:1,site_id:'8',source_id:'2',generation_id:'1',source_name:'local-collector:field',
  remote_device_id:'21',review:{name:'switch',kind:'switch',addresses:{PRIMARY:'192.0.2.1'}}}
afterEach(()=>{mocks.apiRequest.mockReset();mocks.save.mockReset();vi.restoreAllMocks()})
it('host allocates only after explicit review and downloads the peer enrollment file',async()=>{
  const wrapper=mount(Panel,{props})
  mocks.apiRequest.mockResolvedValue({site_id:'8',launch_id:props.launchId,result:issue})
  mocks.save.mockResolvedValueOnce({status:'cancelled'}).mockResolvedValueOnce({status:'exists'}).mockResolvedValueOnce({status:'saved'})
  await wrapper.get('input[placeholder="例如 现场测试电脑"]').setValue('field')
  expect(wrapper.get('[data-testid="peer-source-confirm"]').attributes('disabled')).toBeDefined()
  await wrapper.get('input[type="checkbox"]').setValue(true)
  await wrapper.get('[data-testid="peer-source-confirm"]').trigger('click');await flushPromises()
  expect(mocks.apiRequest).toHaveBeenCalledOnce()
  expect(JSON.parse(mocks.apiRequest.mock.calls[0]![1].body)).toEqual({confirmed:true,action:'issue',name:'field'})
  expect(mocks.save).toHaveBeenCalledExactlyOnceWith({siteId:'8',launchId:props.launchId,descriptor:issue})
  expect(wrapper.text()).toContain('来源已登记，但文件未保存')
  expect(wrapper.text()).toContain('待保存来源：local-collector:field')
  expect(wrapper.get('input[placeholder="例如 现场测试电脑"]').attributes('disabled')).toBeDefined()
  expect(wrapper.get('[data-testid="peer-source-confirm"]').attributes('disabled')).toBeDefined()
  await wrapper.get('[data-testid="peer-source-resave"]').trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('目标文件已存在')
  await wrapper.get('[data-testid="peer-source-resave"]').trigger('click');await flushPromises()
  expect(mocks.apiRequest).toHaveBeenCalledOnce()
  expect(mocks.save).toHaveBeenCalledTimes(3)
  expect(wrapper.text()).toContain('登记文件已保存')
  wrapper.unmount()
})

it('field accepts and host binds only a user-selected matching descriptor and selected device, no manual IDs',async()=>{
  const wrapper=mount(Panel,{props})
  const choose=async(value:object)=>{
    const input=wrapper.get('[data-testid="peer-descriptor-file"]')
    Object.defineProperty(input.element,'files',{configurable:true,value:[new File([JSON.stringify(value)],'peer.json')]})
    await input.trigger('change');await flushPromises()
  }
  await wrapper.get('select[aria-label="来源登记操作"]').setValue('accept')
  await choose({...issue,site_id:'999'})
  expect(wrapper.text()).toContain('文件用途或局点不一致')
  expect(mocks.apiRequest).not.toHaveBeenCalled()
  await choose(issue)
  await wrapper.findAll('select')[1]!.setValue('21')
  await wrapper.get('input[type="checkbox"]').setValue(true)
  mocks.apiRequest.mockResolvedValueOnce({site_id:'8',launch_id:props.launchId,result:{status:'registered'}})
  await wrapper.get('[data-testid="peer-source-confirm"]').trigger('click');await flushPromises()
  expect(JSON.parse(mocks.apiRequest.mock.calls[0]![1].body)).toEqual({confirmed:true,action:'accept',descriptor:issue,device_id:'11',address_id:'21'})
  expect(wrapper.text()).toContain('本机来源已登记')
  await wrapper.get('select[aria-label="来源登记操作"]').setValue('bind')
  await choose(mapping)
  expect(wrapper.text()).toContain('现场设备：switch')
  expect(wrapper.text()).toContain('本机已选设备：switch')
  expect(wrapper.get('[data-testid="peer-source-confirm"]').attributes('disabled')).toBeDefined()
  await wrapper.get('input[type="checkbox"]').setValue(true)
  mocks.apiRequest.mockResolvedValueOnce({site_id:'8',launch_id:props.launchId,result:{status:'bound'}})
  await wrapper.get('[data-testid="peer-source-confirm"]').trigger('click');await flushPromises()
  expect(JSON.parse(mocks.apiRequest.mock.calls[1]![1].body)).toEqual({confirmed:true,action:'bind',descriptor:mapping,device_id:'11'})
  expect(wrapper.text()).toContain('已有历史和身份未改写')
  await wrapper.setProps({deviceId:'33'})
  expect(wrapper.text()).not.toContain('现场设备：switch')
  wrapper.unmount()
})

it('retains unsaved descriptor only within exact scope and ignores a late save reply',async()=>{
  const wrapper=mount(Panel,{props})
  mocks.apiRequest.mockResolvedValue({site_id:'8',launch_id:props.launchId,result:issue})
  let complete!:(value:unknown)=>void
  mocks.save.mockImplementationOnce(()=>new Promise(resolve=>{complete=resolve}))
  await wrapper.get('input[placeholder="例如 现场测试电脑"]').setValue('field')
  await wrapper.get('input[type="checkbox"]').setValue(true)
  await wrapper.get('[data-testid="peer-source-confirm"]').trigger('click');await flushPromises()
  await wrapper.setProps({launchId:'c'.repeat(32)})
  complete({status:'saved'});await flushPromises()
  expect(wrapper.text()).not.toContain('登记文件已保存')
  expect(wrapper.find('[data-testid="peer-source-resave"]').exists()).toBe(false)
  wrapper.unmount()
})

it('device pairing export retries a failed native save without describing twice or using browser fallback',async()=>{
  const wrapper=mount(Panel,{props})
  await wrapper.get('select[aria-label="来源登记操作"]').setValue('describe')
  mocks.apiRequest.mockResolvedValue({site_id:'8',launch_id:props.launchId,result:mapping})
  mocks.save.mockRejectedValueOnce(new Error('bridge failed')).mockResolvedValueOnce({status:'saved'})
  await wrapper.get('input[type="checkbox"]').setValue(true)
  await wrapper.get('[data-testid="peer-source-confirm"]').trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('配对文件已生成，但未保存')
  expect(wrapper.get('[data-testid="peer-source-confirm"]').attributes('disabled')).toBeDefined()
  await wrapper.get('[data-testid="peer-source-resave"]').trigger('click');await flushPromises()
  expect(mocks.apiRequest).toHaveBeenCalledOnce()
  expect(mocks.save).toHaveBeenCalledTimes(2)
  expect(mocks.save).toHaveBeenLastCalledWith({siteId:'8',launchId:props.launchId,descriptor:mapping})
  expect(wrapper.text()).toContain('登记文件已保存')
  wrapper.unmount()
})

it('requires fresh confirmation for a changed target and rejects superseded descriptor reads',async()=>{
  const wrapper=mount(Panel,{props:{...props,addresses:[...props.addresses,
    {address_id:'22',role:'BACKUP',address:'192.0.2.2'}]}})
  await wrapper.get('select[aria-label="来源登记操作"]').setValue('accept')
  const input=wrapper.get('[data-testid="peer-descriptor-file"]')
  let resolveFirst!:(value:string)=>void
  const first=new File(['{}'],'first.json')
  Object.defineProperty(first,'text',{value:()=>new Promise<string>(resolve=>{resolveFirst=resolve})})
  Object.defineProperty(input.element,'files',{configurable:true,value:[first]})
  await input.trigger('change')
  const second={...issue,name:'local-collector:second',source_id:'3'}
  Object.defineProperty(input.element,'files',{configurable:true,value:[new File([JSON.stringify(second)],'second.json')]})
  await input.trigger('change');await flushPromises()
  resolveFirst(JSON.stringify(issue));await flushPromises()
  expect(wrapper.text()).toContain('文件来源：local-collector:second')
  expect(wrapper.text()).not.toContain('文件来源：local-collector:field')
  await wrapper.findAll('select')[1]!.setValue('21')
  await wrapper.get('input[type="checkbox"]').setValue(true)
  await wrapper.findAll('select')[1]!.setValue('22')
  expect(wrapper.get('[data-testid="peer-source-confirm"]').attributes('disabled')).toBeDefined()
  expect(mocks.apiRequest).not.toHaveBeenCalled()
  await wrapper.get('input[type="checkbox"]').setValue(true)
  mocks.apiRequest.mockRejectedValueOnce(new Error('response lost'))
  await wrapper.get('[data-testid="peer-source-confirm"]').trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('来源登记结果未确认')
  // Same exact descriptor and current address can be retried without issue.
  mocks.apiRequest.mockResolvedValueOnce({site_id:'8',launch_id:props.launchId,result:{status:'registered'}})
  await wrapper.get('[data-testid="peer-source-confirm"]').trigger('click');await flushPromises()
  expect(mocks.apiRequest).toHaveBeenCalledTimes(2)
  const bodies=mocks.apiRequest.mock.calls.map(call=>JSON.parse(call[1].body))
  expect(bodies).toEqual(Array(2).fill({confirmed:true,action:'accept',descriptor:second,device_id:'11',address_id:'22'}))
  expect(wrapper.text()).toContain('本机来源已登记并确认')
  wrapper.unmount()
})

it('helps pair a newly registered FIT-AP by exact device name and address roles, never by equal integers',async()=>{
  const fieldReview={...mapping,remote_device_id:'77',review:{name:'new field AP',kind:'fit_ap',
    addresses:{PRIMARY:'192.0.2.90',BACKUP:'192.0.2.91'}}}
  const wrapper=mount(Panel,{props:{...props,deviceId:'77',name:'different host AP',kind:'fit_ap',
    addresses:[{address_id:'90',role:'PRIMARY',address:'192.0.2.91'},{address_id:'91',role:'BACKUP',address:'192.0.2.90'}]}})
  const choose=async()=>{
    const input=wrapper.get('[data-testid="peer-descriptor-file"]')
    Object.defineProperty(input.element,'files',{configurable:true,value:[new File([JSON.stringify(fieldReview)],'fit-ap.json')]})
    await input.trigger('change');await flushPromises()
  }
  await wrapper.get('select[aria-label="来源登记操作"]').setValue('bind')
  await choose()
  await wrapper.get('input[type="checkbox"]').setValue(true)
  expect(wrapper.text()).toContain('设备名称不一致')
  expect(wrapper.text()).toContain('主地址不一致')
  expect(wrapper.text()).toContain('备用地址不一致')
  expect(wrapper.get('[data-testid="peer-source-confirm"]').attributes('disabled')).toBeDefined()
  expect(mocks.apiRequest).not.toHaveBeenCalled()

  await wrapper.setProps({deviceId:'81',name:'new field AP',addresses:[{address_id:'98',role:'PRIMARY',address:'192.0.2.90'}]})
  await wrapper.get('select[aria-label="来源登记操作"]').setValue('bind')
  await choose()
  expect(wrapper.text()).toContain('本机尚未登记：备用地址 192.0.2.91')
  expect(wrapper.text()).toContain('不能自动代用其他地址')
  await wrapper.get('input[type="checkbox"]').setValue(true)
  // A verified new backup address on the selected resource invalidates the previous confirmation.
  await wrapper.setProps({addresses:[{address_id:'98',role:'PRIMARY',address:'192.0.2.90'},
    {address_id:'99',role:'BACKUP',address:'192.0.2.91'}]})
  expect(wrapper.get('[data-testid="peer-source-confirm"]').attributes('disabled')).toBeDefined()
  expect(wrapper.text()).toContain('名称、类型及文件中的管理地址角色均吻合')
  await wrapper.get('input[type="checkbox"]').setValue(true)
  mocks.apiRequest.mockResolvedValue({site_id:'8',launch_id:props.launchId,result:{status:'bound'}})
  await wrapper.get('[data-testid="peer-source-confirm"]').trigger('click');await flushPromises()
  expect(JSON.parse(mocks.apiRequest.mock.calls[0]![1].body)).toEqual({confirmed:true,action:'bind',descriptor:fieldReview,device_id:'81'})
  expect(wrapper.text()).toContain('已有历史和身份未改写')
  wrapper.unmount()
})

it('cold-open device archive can explicitly read stored source mappings without a mutation or stale scope',async()=>{
  const wrapper=mount(Panel,{props})
  const mappings={site_id:'8',launch_id:props.launchId,device_id:'11',result:{items:[
    {source_name:'local-collector:field',generation:'2',current:true,binding_count:1},
    {source_name:'local-collector:field',generation:'1',current:false,binding_count:1}
  ],has_more:false}}
  mocks.apiRequest.mockResolvedValueOnce(mappings)
  await wrapper.get('[data-testid="peer-mappings-read"]').trigger('click');await flushPromises()
  expect(mocks.apiRequest).toHaveBeenCalledOnce()
  expect(mocks.apiRequest.mock.calls[0]![0]).toContain('device_id=11')
  expect(mocks.apiRequest.mock.calls[0]![1].method).toBeUndefined()
  expect(wrapper.text()).toContain('第 2 代 · 当前登记代次')
  expect(wrapper.text()).toContain('第 1 代 · 历史登记代次')
  expect(wrapper.text()).toContain('不证明来自本机或从机')
  let complete!:(value:unknown)=>void
  mocks.apiRequest.mockImplementationOnce(()=>new Promise(resolve=>{complete=resolve}))
  await wrapper.get('[data-testid="peer-mappings-read"]').trigger('click');await flushPromises()
  await wrapper.setProps({deviceId:'33'})
  complete(mappings);await flushPromises()
  expect(wrapper.text()).not.toContain('当前登记代次')
  mocks.apiRequest.mockResolvedValueOnce(mappings)
  await wrapper.get('[data-testid="peer-mappings-read"]').trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('未能核实当前设备的来源映射')
  expect(wrapper.text()).not.toContain('当前设备暂无来源映射')
  mocks.apiRequest.mockResolvedValueOnce({...mappings,device_id:'33',result:{items:[],has_more:false}})
  await wrapper.get('[data-testid="peer-mappings-read"]').trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('已核实：当前设备暂无来源映射')
  await wrapper.setProps({retired:true})
  expect(wrapper.text()).toContain('设备已退役')
  expect(wrapper.find('[data-testid="peer-source-confirm"]').exists()).toBe(false)
  expect(wrapper.find('[data-testid="peer-mappings-read"]').exists()).toBe(true)
  wrapper.unmount()
})
