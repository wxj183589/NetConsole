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
