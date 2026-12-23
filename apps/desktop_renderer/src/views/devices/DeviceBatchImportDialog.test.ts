// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { expect,it,vi } from 'vitest'
import DeviceBatchImportDialog from './DeviceBatchImportDialog.vue'
const m=vi.hoisted(()=>({preview:vi.fn(),create:vi.fn(),ready:vi.fn(),confirm:vi.fn(),scope:{siteId:'8',launchId:'a'.repeat(32)}}))
vi.mock('../../api/v2DeviceInventory',()=>({previewDeviceBatchImport:m.preview,createDeviceBatchImport:m.create}))
vi.mock('../../api/v2IntegerCatalog',()=>({getIntegerRuntimeReady:m.ready}))
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({integerPersistentReadOnly:m.scope})}))
vi.mock('../../components/feedback/useConfirm',()=>({useConfirm:()=>({confirm:m.confirm})}))
vi.mock('element-plus',async original=>({...await original<typeof import('element-plus')>(),ElMessage:{success:vi.fn()}}))
it('requires valid preview and explicit confirmation before native enrollment',async()=>{
  const row={line:2,name:'Switch A',kind:'switch',primary_address:'192.0.2.1',backup_address:null},binding={site_id:8,launch_id:m.scope.launchId}
  m.preview.mockResolvedValueOnce({...binding,rows:[],errors:[{line:2,message:'重复'}],preview_digest:null}).mockResolvedValueOnce({...binding,rows:[row],errors:[],preview_digest:'1'.repeat(64)})
  m.create.mockResolvedValue({...binding,rows:[{...row,device_id:99}]})
  m.ready.mockResolvedValue({...binding,model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',device_batch_create_enabled:true})
  m.confirm.mockResolvedValue(true)
  const w=mount(DeviceBatchImportDialog,{props:{modelValue:true,expectedSiteId:'8',expectedLaunchId:m.scope.launchId,destinations:[{row:{org_id:1,name:'Line',kind:'line',parent_org_id:null},label:'Line',valid:true}]},global:{stubs:{
    ElDialog:{template:'<section><slot/><slot name="footer"/></section>'},
    ElSelect:{props:['modelValue'],emits:['update:modelValue'],template:'<select :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><slot/></select>'},
    ElOption:{props:['label','value'],template:'<option :value="value">{{label}}</option>'},
    ElInput:{props:['modelValue'],emits:['update:modelValue'],template:'<textarea :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)"/>'},
    ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
    ElAlert:{props:['title'],template:'<p>{{title}}</p>'},ElTable:true,ElTableColumn:true}}})
  await w.get('[data-testid="batch-import-destination"]').setValue('1')
  const text='名称\t类型\t主地址\t备用地址\nSwitch A\tswitch\t192.0.2.1\t'
  await w.get('[data-testid="batch-import-text"]').setValue(text)
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  expect(w.text()).toContain('第 2 行：重复');expect(w.get('[data-testid="batch-import-confirm"]').attributes('disabled')).toBeDefined()
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  await w.get('[data-testid="batch-import-confirm"]').trigger('click');await flushPromises()
  expect(m.create).toHaveBeenCalledExactlyOnceWith('8',m.scope.launchId,text,{org_id:'1',name:'Line',kind:'line',parent_org_id:null},'1'.repeat(64))
  expect(w.text()).toContain('已独立读回 1 台');expect(w.emitted('created')).toEqual([[1]])
  w.unmount()
})
