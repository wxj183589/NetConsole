// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { beforeEach,expect,it,vi } from 'vitest'
import { ref } from 'vue'
import DeviceBatchImportDialog from './DeviceBatchImportDialog.vue'
import { ApiRequestError } from '../../api/client'
const m=vi.hoisted(()=>({preview:vi.fn(),create:vi.fn(),workbook:vi.fn(),receiptExport:vi.fn(),submitExport:vi.fn(),hasActiveExport:vi.fn(),ready:vi.fn(),confirm:vi.fn(),download:vi.fn(),scope:{siteId:'8',launchId:'a'.repeat(32)}}))
vi.mock('../../api/v2DeviceInventory',()=>({previewDeviceBatchImport:m.preview,createDeviceBatchImport:m.create,readDeviceImportWorkbook:m.workbook,startDeviceBatchImportReceiptExport:m.receiptExport}))
vi.mock('../../api/v2IntegerCatalog',()=>({getIntegerRuntimeReady:m.ready}))
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({integerPersistentReadOnly:m.scope}),downloadBackendResource:m.download}))
vi.mock('../../components/feedback/useConfirm',()=>({useConfirm:()=>({confirm:m.confirm})}))
vi.mock('../../composables/useUserSelectedExport',()=>({useUserSelectedExport:()=>({submitExportAfterDestinationSelected:m.submitExport,hasActiveExportAction:m.hasActiveExport})}))
vi.mock('element-plus',async original=>({...await original<typeof import('element-plus')>(),ElMessage:{success:vi.fn()}}))
const row={line:2,name:'Switch A',kind:'switch',primary_address:'192.0.2.1',backup_address:null}
const binding={site_id:8,launch_id:m.scope.launchId}
const destination={row:{org_id:1,name:'Line',kind:'line',parent_org_id:null},label:'Line',valid:true}
const createPreviewRow={...row,action:'CREATE',device_id:null}
const validPreview={...binding,rows:[createPreviewRow],errors:[],preview_digest:'1'.repeat(64)}
const ready={...binding,model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',device_batch_create_enabled:true}
const text='名称\t类型\t主地址\t备用地址\nSwitch A\tswitch\t192.0.2.1\t'
const singleSheet={...binding,text,sheets:['Sheet'],sheet_name:'Sheet'}

it.each(['preview', 'confirmation', 'readiness'] as const)('invalidates an import when its destination path changes during %s', async phase=>{
  const w=await open()
  await w.setProps({destinations:[{...destination,label:'Old line / Station'}]})
  let release!:()=>void
  if(phase==='preview')m.preview.mockReturnValueOnce(new Promise(resolve=>{release=()=>resolve(validPreview)}))
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  if(phase!=='preview'){
    if(phase==='confirmation')m.confirm.mockReturnValueOnce(new Promise(resolve=>{release=()=>resolve(true)}))
    else m.ready.mockReturnValueOnce(new Promise(resolve=>{release=()=>resolve(ready)}))
    await w.get('[data-testid="batch-import-confirm"]').trigger('click');await flushPromises()
  }
  await w.setProps({destinations:[{...destination,label:'Renamed line / Station'}]})
  release();await flushPromises()
  expect(w.get<HTMLButtonElement>('[data-testid="batch-import-confirm"]').element.disabled).toBe(true)
  expect(m.create).not.toHaveBeenCalled()
  expect(w.text()).toContain('请重新预览')
  expect(w.find('[data-testid="batch-import-receipt"]').exists()).toBe(false)
  w.unmount()
})
beforeEach(()=>{
  vi.resetAllMocks()
  m.preview.mockResolvedValue(validPreview)
  m.workbook.mockResolvedValue(singleSheet)
  m.create.mockResolvedValue({...binding,rows:[{...createPreviewRow,device_id:99}]})
  m.receiptExport.mockResolvedValue({id:'export-task-1'})
  m.submitExport.mockImplementation(async(options)=>({status:'submitted',task:await options.submit(),binding:{}}))
  m.hasActiveExport.mockReturnValue(false)
  m.ready.mockResolvedValue(ready)
  m.confirm.mockResolvedValue(true)
})
async function open(realTextInput=false){
  const w=mount(DeviceBatchImportDialog,{props:{modelValue:true,expectedSiteId:'8',expectedLaunchId:m.scope.launchId,destinations:[destination]},global:{stubs:{
    ElDialog:{template:'<section><slot/><slot name="footer"/></section>'},
    ElSelect:{props:['modelValue'],emits:['update:modelValue'],template:'<select :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><slot/></select>'},
    ElOption:{props:['label','value'],template:'<option :value="value">{{label}}</option>'},
    ElInput:realTextInput?false:{props:['modelValue'],emits:['update:modelValue'],setup:()=>({textarea:ref<HTMLTextAreaElement>()}),template:'<textarea ref="textarea" :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)"/>'},
    ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
    ElAlert:{props:['title'],template:'<p>{{title}}</p>'},ElTable:true,ElTableColumn:true,
    NcDataTable:{name:'NcDataTable',props:['data','columns'],template:'<ul><li v-for="r in data" :key="r.device_id">{{r.line}}: {{r.device_id}} {{r.name}}<span v-for="column in columns" :key="column.key">{{column.displayValue ? column.displayValue(r) : r[column.key]}}</span></li></ul>'}}}})
  await w.get('[data-testid="batch-import-destination"]').setValue('1')
  await w.get('[data-testid="batch-import-text"]').setValue(text)
  return w
}
function chooseFile(target:{element:HTMLInputElement}|HTMLInputElement,file:File){
  const input='element' in target?target.element:target
  Object.defineProperty(input,'files',{configurable:true,value:{item:(index:number)=>index===0?file:null}})
  return input.dispatchEvent(new Event('change'))
}
it('locates an error using the existing Element Plus textarea public instance',async()=>{
  const w=await open(true)
  m.preview.mockResolvedValueOnce({...binding,rows:[],errors:[{line:2,message:'设备身份冲突'}],preview_digest:null})
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  const button=w.get<HTMLButtonElement>('[data-testid="batch-import-error-location"]')
  expect(button.element.disabled).toBe(false)
  await button.trigger('click')
  const textarea=w.get<HTMLTextAreaElement>('[data-testid="batch-import-text"]').element
  expect(textarea.value.slice(textarea.selectionStart,textarea.selectionEnd)).toBe(text.split('\n')[1])
  w.unmount()
})
it.each([
  {value:'名称\t类型\t主地址\t备用地址\n\nBad\tswitch\tbad-ip\t\n',line:3,selected:'Bad\tswitch\tbad-ip\t'},
  {value:'名称\t类型\t主地址\t备用地址\r\n\r\n"Quoted name"\tswitch\tbad-ip\t\r\n',line:3,selected:'"Quoted name"\tswitch\tbad-ip\t'},
  {value:'名称\t类型\t主地址\t备用地址\n"Bad\nname"\tswitch\t192.0.2.1\t\n',line:3,selected:'name"\tswitch\t192.0.2.1\t'},
])('locates the reported physical source line $line without dropping blanks or quote characters',async({value,line,selected})=>{
  const w=await open()
  await w.get('[data-testid="batch-import-text"]').setValue(value)
  m.preview.mockResolvedValueOnce({...binding,rows:[],errors:[{line,message:'请修正这一行'}],preview_digest:null})
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  const textarea=w.get<HTMLTextAreaElement>('[data-testid="batch-import-text"]').element
  const focus=vi.spyOn(textarea,'focus')
  await w.get('[data-testid="batch-import-error-location"]').trigger('click')
  expect(focus).toHaveBeenCalledOnce()
  expect(textarea.value.slice(textarea.selectionStart,textarea.selectionEnd)).toBe(selected)
  expect(m.create).not.toHaveBeenCalled()
  await w.get('[data-testid="batch-import-text"]').setValue(text)
  expect(w.find('[data-testid="batch-import-error-location"]').exists()).toBe(false)
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  await w.get('[data-testid="batch-import-confirm"]').trigger('click');await flushPromises()
  expect(m.create).toHaveBeenCalledExactlyOnceWith('8',m.scope.launchId,text,{org_id:'1',name:'Line',kind:'line',parent_org_id:null},'1'.repeat(64),'SITE_PRIMARY_IP','CREATE_ONLY')
  expect(w.emitted('created')).toEqual([[1]])
  w.unmount()
})
it('keeps whole-table and out-of-range errors visible without offering a misleading line location',async()=>{
  const w=await open()
  m.preview.mockResolvedValueOnce({...binding,rows:[],errors:[{line:0,message:'范围变化'},{line:99,message:'越界行'},{line:1,message:'错误表头'}],preview_digest:null})
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  const buttons=w.findAll<HTMLButtonElement>('[data-testid="batch-import-error-location"]')
  expect(buttons.map(button=>button.element.disabled)).toEqual([true,true,false])
  await buttons[2]!.trigger('click')
  const textarea=w.get<HTMLTextAreaElement>('[data-testid="batch-import-text"]').element
  expect(textarea.value.slice(textarea.selectionStart,textarea.selectionEnd)).toBe('名称\t类型\t主地址\t备用地址')
  w.unmount()
})
it.each([false,true])('does not attach an earlier rejected commit error after the destination changed, restored=%s',async restored=>{
  const w=await open()
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  let reject!:(error:ApiRequestError)=>void
  m.create.mockReturnValueOnce(new Promise((_,fail)=>{reject=fail}))
  await w.get('[data-testid="batch-import-confirm"]').trigger('click');await flushPromises()
  await w.setProps({destinations:[{...destination,label:'Changed path'}]})
  if(restored)await w.setProps({destinations:[destination]})
  reject(new ApiRequestError('input changed',409,'DEVICE_IMPORT_REJECTED',{errors:[{line:2,message:'旧目标内设备冲突'}]}))
  await flushPromises()
  expect(w.find('[data-testid="batch-import-error-location"]').exists()).toBe(false)
  expect(w.text()).not.toContain('旧目标内设备冲突')
  expect(w.text()).toContain('请重新预览')
  expect(w.emitted('created')).toBeUndefined()
  w.unmount()
})
it.each(['saved','started','cancelled','failed'] as const)('downloads an exact blank XLSX template on click and reports %s truthfully',async status=>{
  const wrapper=await open()
  expect(m.download).not.toHaveBeenCalled()
  m.download.mockResolvedValueOnce({status})
  await wrapper.get('[data-testid="batch-import-template"]').trigger('click');await flushPromises()
  expect(m.download).toHaveBeenCalledExactlyOnceWith({
    apiPath:'/api/v2/integer/catalog/devices/batch-create/template',query:{site_id:'8',requested_launch_id:m.scope.launchId},
    suggestedName:'NetConsole-V2-设备导入模板.xlsx',filters:[{name:'Excel 工作簿',extensions:['xlsx']}],
  })
  expect(wrapper.text().includes('空白 Excel 模板已保存。')).toBe(status==='saved')
  expect(wrapper.text().includes('浏览器已开始下载空白 Excel 模板。')).toBe(status==='started')
  expect(wrapper.text().includes('模板未保存，请重试。')).toBe(status==='failed')
  expect(m.preview).not.toHaveBeenCalled();expect(m.create).not.toHaveBeenCalled();expect(m.workbook).not.toHaveBeenCalled()
  expect(wrapper.get<HTMLTextAreaElement>('[data-testid="batch-import-text"]').element.value).toBe(text)
  wrapper.unmount()
})
it.each(['closed','site','launch','unmounted'] as const)('prevents duplicate template saves and ignores completion after %s',async change=>{
  const wrapper=await open()
  let finish!:(value:{status:string})=>void
  m.download.mockReturnValueOnce(new Promise(resolve=>{finish=resolve}))
  await wrapper.get('[data-testid="batch-import-template"]').trigger('click');await flushPromises()
  await wrapper.get('[data-testid="batch-import-template"]').trigger('click');await flushPromises()
  expect(m.download).toHaveBeenCalledTimes(1)
  if(change==='closed')await wrapper.setProps({modelValue:false})
  else if(change==='site')await wrapper.setProps({expectedSiteId:'9'})
  else if(change==='launch')await wrapper.setProps({expectedLaunchId:'b'.repeat(32)})
  else wrapper.unmount()
  finish({status:'saved'});await flushPromises()
  expect(wrapper.text()).not.toContain('空白 Excel 模板已保存。')
  if(change!=='unmounted')wrapper.unmount()
})
it('clears picker on cancel and accepts the same xlsx again before native enrollment',async()=>{
  const w=await open()
  const input=w.get<HTMLInputElement>('[data-testid="batch-import-file"]')
  await chooseFile(input,new File([], 'devices.xlsx'))
  await flushPromises()
  expect(m.workbook).toHaveBeenCalledTimes(1)
  expect(input.element.value).toBe('')
  expect(w.text()).toContain('已读取 devices.xlsx')
  m.workbook.mockRejectedValueOnce(new ApiRequestError('sheet rejected',400,'INVALID_WORKBOOK'))
  await chooseFile(input,new File([], 'devices.xlsx'))
  await flushPromises()
  expect(m.workbook).toHaveBeenCalledTimes(2)
  expect(input.element.value).toBe('')
  expect(w.text()).toContain('sheet rejected')
  m.workbook.mockResolvedValueOnce(singleSheet)
  await chooseFile(input,new File([], 'devices.xlsx'))
  await flushPromises()
  expect(m.workbook).toHaveBeenCalledTimes(3)
  expect(input.element.value).toBe('')
  expect(w.text()).toContain('已读取 devices.xlsx')
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  await w.get('[data-testid="batch-import-confirm"]').trigger('click');await flushPromises()
  expect(m.create).toHaveBeenCalledExactlyOnceWith('8',m.scope.launchId,text,{org_id:'1',name:'Line',kind:'line',parent_org_id:null},'1'.repeat(64),'SITE_PRIMARY_IP','CREATE_ONLY')
  w.unmount()
})
it('states that four-column Excel imports only add one primary and one backup address',async()=>{
  const w=await open()
  expect(w.text()).toContain('匹配则更新，否则新增')
  expect(w.text()).toContain('可导入 V1 设备 CSV')
  expect(w.text()).toContain('档案导出 CSV 不能作为完整备份')
  w.unmount()
})

it('requires explicit sheet selection and clears a previous preview when changing sheets',async()=>{
  const w=await open()
  const file=new File([], 'multiple.xlsx'),sheets=['First','设备二组 + B']
  m.workbook.mockResolvedValueOnce({...binding,sheets,sheet_name:null,text:null})
  await chooseFile(w.get<HTMLInputElement>('[data-testid="batch-import-file"]'),file);await flushPromises()
  const preview=w.get<HTMLButtonElement>('[data-testid="batch-import-preview"]')
  const confirm=w.get<HTMLButtonElement>('[data-testid="batch-import-confirm"]')
  const select=w.get('[data-testid="batch-import-sheet"]')
  expect(preview.element.disabled).toBe(true)
  expect(m.preview).not.toHaveBeenCalled()
  m.workbook.mockResolvedValueOnce({...binding,sheets,sheet_name:'First',text})
  await select.setValue('First');await flushPromises()
  expect(m.workbook).toHaveBeenLastCalledWith('8',m.scope.launchId,file,'First')
  await preview.trigger('click');await flushPromises()
  expect(confirm.element.disabled).toBe(false)
  const next=text.replace('Switch A','Second Switch')
  m.workbook.mockResolvedValueOnce({...binding,sheets,sheet_name:sheets[1],text:next})
  await select.setValue(sheets[1]);await flushPromises()
  expect(confirm.element.disabled).toBe(true)
  expect(m.create).not.toHaveBeenCalled()
  await preview.trigger('click');await flushPromises()
  expect(m.preview).toHaveBeenLastCalledWith('8',m.scope.launchId,next,{org_id:'1',name:'Line',kind:'line',parent_org_id:null},'SITE_PRIMARY_IP','CREATE_ONLY')
  w.unmount()
})

it.each(['request failure','invalid response'] as const)('retains the edited Excel draft and preview when switching sheets encounters %s',async failure=>{
  const w=await open()
  const file=new File([], 'multiple.xlsx'),sheets=['First','Second']
  m.workbook.mockResolvedValueOnce({...binding,sheets,sheet_name:null,text:null})
  await chooseFile(w.get<HTMLInputElement>('[data-testid="batch-import-file"]'),file);await flushPromises()
  m.workbook.mockResolvedValueOnce({...singleSheet,sheets,sheet_name:'First'})
  const select=w.get<HTMLSelectElement>('[data-testid="batch-import-sheet"]')
  await select.setValue('First');await flushPromises()
  const draft=text.replace('Switch A','Corrected switch')
  await w.get('[data-testid="batch-import-text"]').setValue(draft)
  m.preview.mockResolvedValueOnce({...validPreview,rows:[{...createPreviewRow,name:'Corrected switch'}]})
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  let finish!:()=>void
  m.workbook.mockReturnValueOnce(new Promise((resolve,reject)=>{finish=()=>failure==='request failure'
    ?reject(new ApiRequestError('sheet read failed',503))
    :resolve({...singleSheet,sheets,sheet_name:'Second',launch_id:'b'.repeat(32)})}))
  await select.setValue('Second');await flushPromises()
  const confirm=w.get<HTMLButtonElement>('[data-testid="batch-import-confirm"]')
  expect(confirm.element.disabled).toBe(true)
  finish();await flushPromises()
  expect(w.get<HTMLTextAreaElement>('[data-testid="batch-import-text"]').element.value).toBe(draft)
  expect(select.element.value).toBe('First')
  expect(w.text()).toContain('multiple.xlsx / First')
  expect(confirm.element.disabled).toBe(false)
  m.create.mockResolvedValueOnce({...binding,rows:[{...createPreviewRow,name:'Corrected switch',device_id:99}]})
  await confirm.trigger('click');await flushPromises()
  expect(m.create).toHaveBeenCalledExactlyOnceWith('8',m.scope.launchId,draft,{org_id:'1',name:'Line',kind:'line',parent_org_id:null},'1'.repeat(64),'SITE_PRIMARY_IP','CREATE_ONLY')
  expect(w.emitted('created')).toEqual([[1]])
  w.unmount()
})

it('locates a field in the original reordered sheet only while the source text is unchanged',async()=>{
  const w=await open()
  m.workbook.mockResolvedValueOnce({...singleSheet,source_columns:['B','D','C','A']})
  await chooseFile(w.get<HTMLInputElement>('[data-testid="batch-import-file"]'),new File([], 'devices.xlsx'))
  await flushPromises()
  const invalid={...binding,rows:[],errors:[{line:4,field:'backup_address',message:'非法地址'},{line:5,message:'重复'}],preview_digest:null}
  m.preview.mockResolvedValue(invalid)
  const preview=w.get('[data-testid="batch-import-preview"]')
  await preview.trigger('click');await flushPromises()
  expect(w.text()).toContain('Sheet!A4（备用地址）：非法地址')
  expect(w.text()).toContain('第 5 行：重复')
  expect(w.get<HTMLButtonElement>('[data-testid="batch-import-confirm"]').element.disabled).toBe(true)
  await w.get('[data-testid="batch-import-text"]').setValue(text+'\n')
  expect(w.text()).not.toContain('Sheet!A4')
  await preview.trigger('click');await flushPromises()
  expect(w.text()).toContain('第 4 行（备用地址）：非法地址')
  expect(w.text()).not.toContain('Sheet!A4')
  w.unmount()
})

it('does not upload a cancelled picker or a locally rejected file',async()=>{
  const w=await open()
  const input=w.get<HTMLInputElement>('[data-testid="batch-import-file"]')
  Object.defineProperty(input.element,'files',{configurable:true,value:{item:()=>null}})
  await input.trigger('change');await flushPromises()
  expect(m.workbook).not.toHaveBeenCalled()
  await chooseFile(input.element,new File([], 'devices.txt'))
  await flushPromises()
  expect(m.workbook).not.toHaveBeenCalled()
  expect(input.element.value).toBe('')
  expect(w.text()).toContain('请选择 .xlsx 或 .csv 文件')
  w.unmount()
})

it.each(['pasted', 'workbook'].flatMap(source => ['format', 'size'].map(rejection => ({source, rejection}))))('keeps the $source draft and preview when a selected file fails $rejection validation',async({source,rejection})=>{
  const w=await open()
  try{
    const input=w.get<HTMLInputElement>('[data-testid="batch-import-file"]')
    if(source==='workbook'){
      chooseFile(input,new File([], 'original.xlsx'));await flushPromises()
    }
    const draft=text+'\n'
    await w.get('[data-testid="batch-import-text"]').setValue(draft)
    await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
    const uploaded=m.workbook.mock.calls.length
    const invalid=rejection==='format'?new File([], 'wrong.txt'):new File(['x'.repeat(1024*1024+1)], 'large.xlsx')
    chooseFile(input,invalid);await flushPromises()
    expect(w.text()).toContain(rejection==='format'?'请选择 .xlsx 或 .csv 文件':'导入文件超过 1 MiB')
    expect(w.get<HTMLTextAreaElement>('[data-testid="batch-import-text"]').element.value).toBe(draft)
    expect(input.element.value).toBe('')
    expect(m.workbook).toHaveBeenCalledTimes(uploaded)
    expect(m.create).not.toHaveBeenCalled()
    expect(w.find('[data-testid="batch-import-clear-workbook"]').exists()).toBe(source==='workbook')
    if(source==='workbook')expect(w.text()).toContain('original.xlsx / Sheet')
    const submit=w.get<HTMLButtonElement>('[data-testid="batch-import-confirm"]')
    expect(submit.element.disabled).toBe(false)
    await submit.trigger('click');await flushPromises()
    expect(m.create).toHaveBeenCalledExactlyOnceWith('8',m.scope.launchId,draft,{org_id:'1',name:'Line',kind:'line',parent_org_id:null},'1'.repeat(64),'SITE_PRIMARY_IP','CREATE_ONLY')
    expect(w.emitted('created')).toEqual([[1]])
  }finally{w.unmount()}
})

it('requires valid preview and explicit confirmation before native enrollment',async()=>{
  m.preview.mockResolvedValueOnce({...binding,rows:[],errors:[{line:2,message:'重复'}],preview_digest:null})
  const w=await open()
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  expect(w.text()).toContain('第 2 行：重复');expect(w.get('[data-testid="batch-import-confirm"]').attributes('disabled')).toBeDefined()
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  await w.get('[data-testid="batch-import-confirm"]').trigger('click');await flushPromises()
  expect(m.create).toHaveBeenCalledExactlyOnceWith('8',m.scope.launchId,text,{org_id:'1',name:'Line',kind:'line',parent_org_id:null},'1'.repeat(64),'SITE_PRIMARY_IP','CREATE_ONLY')
  expect(w.text()).toContain('已独立读回 1 条');expect(w.emitted('created')).toEqual([[1]])
  const receipt=w.get('[data-testid="batch-import-receipt"]')
  expect(receipt.text()).toContain('目标组织： Line')
  expect(receipt.text()).toContain('2: 99 Switch A')
  await w.setProps({expectedLaunchId:'b'.repeat(32)})
  expect(w.find('[data-testid="batch-import-receipt"]').exists()).toBe(false)
  w.unmount()
})

it('exports only the verified receipt through the shared user-selected export coordinator',async()=>{
  const w=await open()
  try{
    await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
    await w.get('[data-testid="batch-import-confirm"]').trigger('click');await flushPromises()
    await w.get('[data-testid="batch-import-export-receipt"]').trigger('click');await flushPromises()
    expect(m.submitExport).toHaveBeenCalledWith(expect.objectContaining({
      action:'devices.batch_import_receipt',suggestedName:'设备批量导入回执.csv',
      context:{site_id:'8',launch_id:m.scope.launchId},taskId:expect.any(Function),submit:expect.any(Function),
    }))
    expect(m.receiptExport).toHaveBeenCalledExactlyOnceWith('8',m.scope.launchId,'Line',[{...row,device_id:'99'}])
  }finally{w.unmount()}
})

it('keeps large wire IDs exact and never presents an unverified receipt',async()=>{
  const w=await open()
  const largeId='9223372036854775807'
  m.create.mockResolvedValueOnce({...binding,rows:[{...createPreviewRow,device_id:largeId}]})
  const preview=()=>w.get('[data-testid="batch-import-preview"]').trigger('click')
  const confirm=()=>w.get('[data-testid="batch-import-confirm"]').trigger('click')
  await preview();await flushPromises()
  await confirm();await flushPromises()
  expect(w.get('[data-testid="batch-import-receipt"]').text()).toContain(`2: ${largeId}`)
  m.create.mockResolvedValueOnce({...binding,rows:[{...createPreviewRow,device_id:null}]})
  await preview();await flushPromises()
  await confirm();await flushPromises()
  expect(w.find('[data-testid="batch-import-receipt"]').exists()).toBe(false)
  expect(w.text()).toContain('新增结果未确认')
  expect(w.emitted('created')).toEqual([[1]])
  w.unmount()
})

it('binds a batch update and its exported receipt to the exact previewed device id',async()=>{
  const w=await open()
  const deviceId='9007199254740993'
  const updated={...row,primary_address:null,backup_address:'192.0.2.12'}
  const update={...updated,action:'UPDATE',device_id:deviceId,org_id:1,match_basis:'设备名称 Switch A'}
  const preview=()=>w.get('[data-testid="batch-import-preview"]').trigger('click')
  const confirm=()=>w.get('[data-testid="batch-import-confirm"]').trigger('click')
  await w.get('[data-testid="batch-import-mode"]').setValue('UPDATE_ONLY')
  m.preview.mockResolvedValue({...validPreview,rows:[update]})
  m.create.mockResolvedValueOnce({...binding,rows:[{...update,device_id:'9007199254740992'}]})
  await preview();await flushPromises()
  await confirm();await flushPromises()
  expect(m.confirm).toHaveBeenCalledWith(expect.objectContaining({
    confirmText:'确认写入',message:expect.stringContaining('设备 ID '+deviceId),
  }))
  expect(w.text()).toContain('导入结果未确认')
  expect(w.find('[data-testid="batch-import-receipt"]').exists()).toBe(false)
  expect(w.emitted('created')).toBeUndefined()

  m.create.mockResolvedValueOnce({...binding,rows:[update]})
  await preview();await flushPromises()
  await confirm();await flushPromises()
  expect(w.get('[data-testid="batch-import-receipt"]').text()).toContain(deviceId)
  await w.get('[data-testid="batch-import-export-receipt"]').trigger('click');await flushPromises()
  expect(m.receiptExport).toHaveBeenCalledExactlyOnceWith('8',m.scope.launchId,'Line',[{...updated,device_id:deviceId}])
  w.unmount()
})

it.each(['192.0.2.1', '2001:db8::b'])('keeps the verified device type and backup %s visible after the preview closes',async backup=>{
  const imported={...row,kind:'ac',backup_address:backup}
  m.preview.mockResolvedValue({...validPreview,rows:[{...createPreviewRow,...imported}]})
  m.create.mockResolvedValue({...binding,rows:[{...createPreviewRow,...imported,device_id:'9007199254740993'}]})
  const w=await open()
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  await w.get('[data-testid="batch-import-confirm"]').trigger('click');await flushPromises()
  const table=w.getComponent({name:'NcDataTable'})
  const columns=table.props('columns') as {key:string;label:string;displayValue?:(value:typeof imported)=>string}[]
  expect(columns.map(column=>column.key)).toEqual(['line','device_id','name','kind','primary_address','backup_address'])
  expect(columns.find(column=>column.key==='kind')!.displayValue!(imported)).toBe('无线控制器 AC')
  expect(columns.find(column=>column.key==='backup_address')!.label).toBe('备用地址')
  expect(table.props('data')).toEqual([{...imported,device_id:'9007199254740993'}])
  expect(w.get('[data-testid="batch-import-receipt"]').text()).toContain(backup)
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
  expect(w.text()).not.toContain('预览 1 条')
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

it.each(['confirmation','readiness','creation'] as const)('submits an Excel preview once while %s is pending',async phase=>{
  const w=await open()
  await chooseFile(w.get<HTMLInputElement>('[data-testid="batch-import-file"]'),new File([], 'devices.xlsx'))
  await flushPromises()
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  let release!:()=>void
  if(phase==='confirmation')m.confirm.mockReturnValueOnce(new Promise<boolean>(resolve=>{release=()=>resolve(true)}))
  else if(phase==='readiness')m.ready.mockReturnValueOnce(new Promise<typeof ready>(resolve=>{release=()=>resolve(ready)}))
  else m.create.mockReturnValueOnce(new Promise(resolve=>{release=()=>resolve({...binding,rows:[{...createPreviewRow,device_id:99}]})}))
  const button=w.get<HTMLButtonElement>('[data-testid="batch-import-confirm"]')
  await button.trigger('click');await flushPromises()
  expect(button.element.disabled).toBe(true)
  await button.trigger('click');await flushPromises()
  expect(m.confirm).toHaveBeenCalledTimes(1)
  expect(m.create).toHaveBeenCalledTimes(phase==='creation'?1:0)
  release();await flushPromises()
  expect(m.ready).toHaveBeenCalledTimes(1)
  expect(m.create).toHaveBeenCalledExactlyOnceWith('8',m.scope.launchId,text,{org_id:'1',name:'Line',kind:'line',parent_org_id:null},'1'.repeat(64),'SITE_PRIMARY_IP','CREATE_ONLY')
  expect(w.emitted('created')).toEqual([[1]])
  await button.trigger('click');await flushPromises()
  expect(m.create).toHaveBeenCalledTimes(1)
  w.unmount()
})

it('keeps an Excel preview after confirmation is cancelled and permits one later submission',async()=>{
  const w=await open()
  await chooseFile(w.get<HTMLInputElement>('[data-testid="batch-import-file"]'),new File([], 'devices.xlsx'))
  await flushPromises()
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  m.confirm.mockResolvedValueOnce(false)
  const button=w.get<HTMLButtonElement>('[data-testid="batch-import-confirm"]')
  await button.trigger('click');await flushPromises()
  expect(m.ready).not.toHaveBeenCalled()
  expect(m.create).not.toHaveBeenCalled()
  expect(button.element.disabled).toBe(false)
  expect(w.text()).not.toContain('未执行新建')
  await button.trigger('click');await flushPromises()
  expect(m.preview).toHaveBeenCalledTimes(1)
  expect(m.create).toHaveBeenCalledTimes(1)
  expect(w.emitted('created')).toEqual([[1]])
  w.unmount()
})

it('shows atomic rejection at the original Excel cell and requires another preview',async()=>{
  const w=await open()
  m.workbook.mockResolvedValueOnce({...singleSheet,source_columns:['B','D','C','A']})
  await chooseFile(w.get<HTMLInputElement>('[data-testid="batch-import-file"]'),new File([], 'devices.xlsx'))
  await flushPromises()
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  m.create.mockRejectedValueOnce(new ApiRequestError('input changed',409,'DEVICE_IMPORT_REJECTED',
    {errors:[{line:2,field:'backup_address',message:'备用地址已失效'}]}))
  const button=w.get<HTMLButtonElement>('[data-testid="batch-import-confirm"]')
  await button.trigger('click');await flushPromises()
  expect(w.text()).toContain('整批未写入')
  expect(w.text()).toContain('Sheet!A2（备用地址）：备用地址已失效')
  await w.get('[data-testid="batch-import-error-location"]').trigger('click')
  const textarea=w.get<HTMLTextAreaElement>('[data-testid="batch-import-text"]').element
  expect(textarea.value.slice(textarea.selectionStart,textarea.selectionEnd)).toBe(text.split('\n')[1])
  expect(button.element.disabled).toBe(true)
  expect(w.find('[data-testid="batch-import-receipt"]').exists()).toBe(false)
  expect(w.emitted('created')).toBeUndefined()
  await button.trigger('click');await flushPromises()
  expect(m.create).toHaveBeenCalledTimes(1)
  w.unmount()
})

it('preserves the approved Excel preview for retry after a confirmed capacity refusal',async()=>{
  const w=await open()
  const file=new File(['workbook'],'roles.xlsx')
  chooseFile(w.get<HTMLInputElement>('[data-testid="batch-import-file"]'),file);await flushPromises()
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  m.create.mockRejectedValueOnce(new ApiRequestError('snapshot at capacity',409,'STATIC_SNAPSHOT_CAPACITY_EXCEEDED'))
  const commit=w.get<HTMLButtonElement>('[data-testid="batch-import-confirm"]')
  await commit.trigger('click');await flushPromises()
  expect(w.text()).toContain('基础资料超过快照容量上限，整批未写入。')
  expect(w.emitted('created')).toBeUndefined()
  expect(w.get<HTMLTextAreaElement>('[data-testid="batch-import-text"]').element.value).toBe(text)
  expect(commit.element.disabled).toBe(false)
  await commit.trigger('click');await flushPromises()
  expect(m.preview).toHaveBeenCalledTimes(1)
  expect(m.create).toHaveBeenCalledTimes(2)
  expect(m.create.mock.calls[0]).toEqual(m.create.mock.calls[1])
  expect(w.emitted('created')).toEqual([[1]])
  w.unmount()
})
it('does not retry an Excel creation whose result was lost',async()=>{
  const w=await open()
  await chooseFile(w.get<HTMLInputElement>('[data-testid="batch-import-file"]'),new File([], 'devices.xlsx'))
  await flushPromises()
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  m.create.mockRejectedValueOnce(new ApiRequestError('connection lost',0,'BACKEND_CONNECTION_INTERRUPTED'))
  const button=w.get<HTMLButtonElement>('[data-testid="batch-import-confirm"]')
  await button.trigger('click');await flushPromises()
  expect(w.text()).toContain('新增结果未确认')
  expect(button.element.disabled).toBe(true)
  expect(w.find('[data-testid="batch-import-receipt"]').exists()).toBe(false)
  expect(w.emitted('created')).toBeUndefined()
  await button.trigger('click');await flushPromises()
  expect(m.create).toHaveBeenCalledTimes(1)
  w.unmount()
})
it('accepts a device CSV through the existing preview and confirmation flow',async()=>{
  const w=await open()
  const input=w.get<HTMLInputElement>('[data-testid="batch-import-file"]')
  const converted={...singleSheet,sheets:['CSV'],sheet_name:'CSV',text:'名称\t类型\t主地址\t备用地址\nV1 switch\tswitch\t192.0.2.8\t\n',source_columns:null}
  m.workbook.mockResolvedValueOnce(converted)
  await chooseFile(input,new File(['csv'], 'v1-devices.csv',{type:'text/csv'}));await flushPromises()
  expect(m.workbook).toHaveBeenCalledWith('8',m.scope.launchId,expect.objectContaining({name:'v1-devices.csv'}),undefined)
  expect(w.get<HTMLTextAreaElement>('[data-testid="batch-import-text"]').element.value).toBe(converted.text)
  await w.get('[data-testid="batch-import-preview"]').trigger('click');await flushPromises()
  await w.get('[data-testid="batch-import-confirm"]').trigger('click');await flushPromises()
  expect(m.create).toHaveBeenCalledExactlyOnceWith('8',m.scope.launchId,converted.text,{org_id:'1',name:'Line',kind:'line',parent_org_id:null},'1'.repeat(64),'SITE_PRIMARY_IP','CREATE_ONLY')
  expect(w.emitted('created')).toEqual([[1]])
  w.unmount()
})
