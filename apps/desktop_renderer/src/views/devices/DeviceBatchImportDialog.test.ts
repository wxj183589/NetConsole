// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { beforeEach,expect,it,vi } from 'vitest'
import DeviceBatchImportDialog from './DeviceBatchImportDialog.vue'
const m=vi.hoisted(()=>({preview:vi.fn(),create:vi.fn(),ready:vi.fn(),confirm:vi.fn(),scope:{siteId:'8',launchId:'a'.repeat(32)}}))
vi.mock('../../api/v2DeviceInventory',()=>({previewDeviceBatchImport:m.preview,createDeviceBatchImport:m.create}))
vi.mock('../../api/v2IntegerCatalog',()=>({getIntegerRuntimeReady:m.ready}))
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({integerPersistentReadOnly:m.scope})}))
vi.mock('../../components/feedback/useConfirm',()=>({useConfirm:()=>({confirm:m.confirm})}))
vi.mock('element-plus',async original=>({...await original<typeof import('element-plus')>(),ElMessage:{success:vi.fn()}}))
const row={line:2,name:'Switch A',kind:'switch',primary_address:'192.0.2.1',backup_address:null}
const binding={site_id:8,launch_id:m.scope.launchId}
const destination={row:{org_id:1,name:'Line',kind:'line',parent_org_id:null},label:'Line',valid:true}
const validPreview={...binding,rows:[row],errors:[],preview_digest:'1'.repeat(64)}
const ready={...binding,model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',device_batch_create_enabled:true}
const text='名称\t类型\t主地址\t备用地址\nSwitch A\tswitch\t192.0.2.1\t'
beforeEach(()=>{
  vi.resetAllMocks()
  m.preview.mockResolvedValue(validPreview)
  m.create.mockResolvedValue({...binding,rows:[{...row,device_id:99}]})
  m.ready.mockResolvedValue(ready)
  m.confirm.mockResolvedValue(true)
})
async function open(){
  const w=mount(DeviceBatchImportDialog,{props:{modelValue:true,expectedSiteId:'8',expectedLaunchId:m.scope.launchId,destinations:[destination]},global:{stubs:{
    ElDialog:{template:'<section><slot/><slot name="footer"/></section>'},
    ElSelect:{props:['modelValue'],emits:['update:modelValue'],template:'<select :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><slot/></select>'},
    ElOption:{props:['label','value'],template:'<option :value="value">{{label}}</option>'},
    ElInput:{props:['modelValue'],emits:['update:modelValue'],template:'<textarea :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)"/>'},
    ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
    ElAlert:{props:['title'],template:'<p>{{title}}</p>'},ElTable:true,ElTableColumn:true}}})
  await w.get('[data-testid="batch-import-destination"]').setValue('1')
  await w.get('[data-testid="batch-import-text"]').setValue(text)
  return w
}
it('requires valid preview and explicit confirmation before native enrollment',async()=>{
  m.preview.mockResolvedValueOnce({...binding,rows:[],errors:[{line:2,message:'重复'}],preview_digest:null})
  const w=await open()
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  expect(w.text()).toContain('第 2 行：重复');expect(w.get('[data-testid="batch-import-confirm"]').attributes('disabled')).toBeDefined()
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  await w.get('[data-testid="batch-import-confirm"]').trigger('click');await flushPromises()
  expect(m.create).toHaveBeenCalledExactlyOnceWith('8',m.scope.launchId,text,{org_id:'1',name:'Line',kind:'line',parent_org_id:null},'1'.repeat(64))
  expect(w.text()).toContain('已独立读回 1 台');expect(w.emitted('created')).toEqual([[1]])
  w.unmount()
})

it('discards a late preview after the selected organization has been renamed',async()=>{
  const w=await open()
  let resolve!: (value:typeof validPreview)=>void
  m.preview.mockReturnValueOnce(new Promise<typeof validPreview>(done=>{resolve=done}))
  await w.get('[data-testid="batch-import-preview"]').trigger('click')
  await w.setProps({destinations:[{...destination,row:{...destination.row,name:'Renamed'},label:'Renamed'}]})
  resolve(validPreview);await flushPromises()
  expect(w.text()).toContain('请重新预览')
  expect(w.text()).not.toContain('可新增 1 条')
  expect(w.get<HTMLButtonElement>('[data-testid="batch-import-confirm"]').element.disabled).toBe(true)
  expect(m.create).not.toHaveBeenCalled()
  w.unmount()
})

it('does not send a create request if the target changes during readiness verification',async()=>{
  const w=await open()
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  let resolve!: (value:typeof ready)=>void
  m.ready.mockReturnValueOnce(new Promise<typeof ready>(done=>{resolve=done}))
  await w.get('[data-testid="batch-import-confirm"]').trigger('click');await flushPromises()
  expect(m.ready).toHaveBeenCalledOnce()
  await w.setProps({destinations:[{...destination,valid:false}]})
  resolve(ready);await flushPromises()
  expect(w.text()).toContain('请重新预览')
  expect(w.get<HTMLButtonElement>('[data-testid="batch-import-preview"]').element.disabled).toBe(true)
  expect(m.create).not.toHaveBeenCalled()
  expect(w.emitted('created')).toBeUndefined()
  w.unmount()
})
