// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
const mocks=vi.hoisted(()=>({apiRequest:vi.fn()}))
vi.mock('../../api/client',()=>mocks)
import Panel from './PeerSourceEnrollmentPanel.vue'

const props={siteId:'8',launchId:'a'.repeat(32),deviceId:'11',name:'switch',kind:'switch',
  addresses:[{address_id:'21',role:'PRIMARY',address:'192.0.2.1'}]}
const issue={kind:'netconsole-v2-peer-source',schema:1,site_id:'8',source_id:'2',generation_id:'1',name:'local-collector:field',static_snapshot_sha256:'b'.repeat(64)}
const mapping={kind:'netconsole-v2-peer-device-review',schema:1,site_id:'8',source_id:'2',generation_id:'1',source_name:'local-collector:field',
  remote_device_id:'21',review:{name:'switch',kind:'switch',addresses:{PRIMARY:'192.0.2.1'}}}
afterEach(()=>{mocks.apiRequest.mockReset();vi.restoreAllMocks()})
it('host allocates only after explicit review and downloads the peer enrollment file',async()=>{
  const wrapper=mount(Panel,{props})
  mocks.apiRequest.mockResolvedValue({site_id:'8',launch_id:props.launchId,result:issue})
  const click=vi.spyOn(HTMLAnchorElement.prototype,'click').mockImplementation(()=>{})
  await wrapper.get('input[placeholder="例如 现场测试电脑"]').setValue('field')
  expect(wrapper.get('[data-testid="peer-source-confirm"]').attributes('disabled')).toBeDefined()
  await wrapper.get('input[type="checkbox"]').setValue(true)
  await wrapper.get('[data-testid="peer-source-confirm"]').trigger('click');await flushPromises()
  expect(mocks.apiRequest).toHaveBeenCalledOnce()
  expect(JSON.parse(mocks.apiRequest.mock.calls[0]![1].body)).toEqual({confirmed:true,action:'issue',name:'field'})
  expect(click).toHaveBeenCalledOnce()
  expect(wrapper.text()).toContain('登记文件已生成')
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
