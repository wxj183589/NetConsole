<script setup lang="ts">
import { computed,ref,shallowRef,watch,onBeforeUnmount } from 'vue'
import { ElMessage,type InputInstance } from 'element-plus'
import { ApiRequestError } from '../../api/client'
import { createDeviceBatchImport,previewDeviceBatchImport,readDeviceImportWorkbook,startDeviceBatchImportReceiptExport,type DeviceBatchDestination,type DeviceImportError,type DeviceImportPreview,type DeviceImportRow } from '../../api/v2DeviceInventory'
import { getIntegerRuntimeReady,type IntegerCatalogOrganization } from '../../api/v2IntegerCatalog'
import { getRuntimeConfig,downloadBackendResource } from '../../platform/runtime'
import { exportDefinition } from '../../platform/exportActionRegistry'
import { useUserSelectedExport } from '../../composables/useUserSelectedExport'
import { identity,inventoryDeviceBatchCreateReady } from './deviceInventoryIdentity'
import { useConfirm } from '../../components/feedback/useConfirm'
import { t } from '../../i18n/runtime'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
const props=defineProps<{modelValue:boolean;expectedSiteId:string;expectedLaunchId:string;destinations:{row:IntegerCatalogOrganization;label:string;valid:boolean}[]}>()
const emit=defineEmits<{'update:modelValue':[boolean];created:[number]}>()
const {confirm}=useConfirm()
const {submitExportAfterDestinationSelected,hasActiveExportAction}=useUserSelectedExport()
const emptyTable='名称\t类型\t主地址\t备用地址\n'
const text=ref(emptyTable),destination=ref(''),sourceFile=ref('')
const matchStrategy=ref<'SITE_PRIMARY_IP'|'DEVICE_NAME'>('SITE_PRIMARY_IP')
const writeMode=ref<'CREATE_ONLY'|'UPDATE_ONLY'|'UPSERT'>('CREATE_ONLY')
const workbookFile=shallowRef<File>(),sheets=ref<string[]>([]),selectedSheet=ref('')
const fileInput=ref<HTMLInputElement>()
const textInput=ref<InputInstance>()
const source=shallowRef<{text:string;columns:string[]}>()
const importFields=['name','kind','primary_address','backup_address'] as const
function errorLocation(e:DeviceImportError){
  if(e.line<=0)return ''
  const row=`第 ${e.line} 行`
  const index=e.field===undefined?-1:importFields.indexOf(e.field)
  if(index<0)return row+'：'
  const label=[t('devices.fields.name','名称'),t('devices.fields.kind','类型'),t('devices.fields.primary_address','主地址'),t('devices.fields.backup_address','备用地址')][index]
  const original=source.value
  return original&&original.text===text.value
    ? `${selectedSheet.value}!${original.columns[index]}${e.line}（${label}）：`
    : `${row}（${label}）：`
}
function errorLineRange(e:DeviceImportError){
  const textarea=textInput.value?.textarea
  if(!textarea||!Number.isSafeInteger(e.line)||e.line<1)return
  // csv.reader 的物理行号包含表头、空行和引号内换行。
  // 使用当前 textarea 自身的字符偏移，避免 CRLF 归一化后选错位置。
  const lines=textarea.value.split('\n')
  if(e.line>lines.length)return
  const start=lines.slice(0,e.line-1).reduce((offset,line)=>offset+line.length+1,0)
  return {textarea,start,end:start+lines[e.line-1]!.replace(/\r$/,'').length}
}
function locateError(e:DeviceImportError){
  if(busy.value)return
  const range=errorLineRange(e)
  if(!range)return
  range.textarea.focus()
  range.textarea.setSelectionRange(range.start,range.end)
}
const result=shallowRef<DeviceImportPreview>(),busy=ref(false),error=ref(''),notice=ref('')
const templateBusy=ref(false)
const snapshot=shallowRef<{site:string;launch:string;text:string;destination:DeviceBatchDestination|null;label:string;digest:string;inputKey:string;matchStrategy:string;writeMode:string}>()
type ReceiptRow=DeviceImportRow&{device_id:string}
const confirmed=shallowRef<{label:string;rows:ReceiptRow[]}>()
const receiptColumns=computed<NcTableColumn<ReceiptRow>[]>(()=>[
  {key:'line',label:t('devices.batch.receipt_line','来源行'),valueType:'number'},
  {key:'device_id',label:t('devices.batch.receipt_id','设备 ID'),valueType:'text',minWidth:190},
  {key:'name',label:t('devices.batch.receipt_name','设备名称'),valueType:'name'},
  {key:'kind',label:t('devices.batch.receipt_kind','类型'),valueType:'text',displayValue:row=>({
    switch:t('devices.kinds.switch','交换机'),ac:t('devices.kinds.ac','无线控制器 AC'),
    fit_ap:'FIT-AP',mr:'MR',other:t('devices.kinds.other','其他'),
  } as Record<string,string>)[row.kind]??row.kind},
  {key:'primary_address',label:t('devices.batch.receipt_address','主地址'),valueType:'ip'},
  {key:'backup_address',label:t('devices.batch.receipt_backup_address','备用地址'),valueType:'ip'},
])
let generation=0
function active(site:string,launch:string,stamp:number){const r=getRuntimeConfig().integerPersistentReadOnly;return props.modelValue&&generation===stamp&&props.expectedSiteId===site&&props.expectedLaunchId===launch&&r?.siteId===site&&r.launchId===launch}
function reset(){generation++;busy.value=false;confirmed.value=undefined;result.value=undefined;snapshot.value=undefined;text.value=emptyTable;sourceFile.value='';workbookFile.value=undefined;sheets.value=[];selectedSheet.value='';source.value=undefined;if(fileInput.value)fileInput.value.value='';destination.value='';error.value='';notice.value=''}
watch(()=>[props.modelValue,props.expectedSiteId,props.expectedLaunchId],()=>{templateBusy.value=false;reset()})
onBeforeUnmount(()=>generation++)
async function downloadTemplate(){
  const site=props.expectedSiteId,launch=props.expectedLaunchId,stamp=generation
  if(busy.value||templateBusy.value||!active(site,launch,stamp))return
  templateBusy.value=true;error.value='';notice.value=''
  try{
    const result=await downloadBackendResource({apiPath:'/api/v2/integer/catalog/devices/batch-create/template',
      query:{site_id:site,requested_launch_id:launch},suggestedName:'NetConsole-V2-设备导入模板.xlsx',
      filters:exportDefinition('devices.template_xlsx').filters})
    if(!active(site,launch,stamp))return
    if(result.status==='saved')notice.value=t('devices.batch.template_saved','空白 Excel 模板已保存。')
    else if(result.status==='started')notice.value=t('devices.batch.template_started','浏览器已开始下载空白 Excel 模板。')
    else if(result.status==='failed')error.value=t('devices.batch.template_failed','模板未保存，请重试。')
  }catch{if(active(site,launch,stamp))error.value=t('devices.batch.template_failed','模板未保存，请重试。')}
  finally{if(generation===stamp)templateBusy.value=false}
}
function chosen(){
  if(destination.value==='__ungrouped__')return {row:null,label:'未分组'}
  const item=props.destinations.find(i=>i.valid&&identity(i.row.org_id)===destination.value)
  return item?{row:{org_id:identity(item.row.org_id),name:item.row.name,kind:item.row.kind,parent_org_id:identity(item.row.parent_org_id)||null},label:item.label}:undefined
}
const inputKey=computed(()=>{
  const target=chosen()
  return target&&(!workbookFile.value||selectedSheet.value)?JSON.stringify([text.value,target.row,target.label,sourceFile.value,selectedSheet.value,matchStrategy.value,writeMode.value]):null
})
let inputRevision=0
watch(inputKey,()=>{inputRevision++;result.value=undefined;snapshot.value=undefined;error.value='';notice.value=''},{flush:'sync'})
const canConfirm=computed(()=>Boolean(snapshot.value&&snapshot.value.inputKey===inputKey.value&&result.value?.rows.length&&!result.value.errors.length&&!busy.value))
const actionLabels={CREATE:'新增',UPDATE:'更新',UNCHANGED:'保留'}
async function loadWorkbook(event:Event){
  const input=event.currentTarget as HTMLInputElement,file=input.files?.item(0)
  if(!file||busy.value)return
  input.value=''
  if(file.size>1024*1024){error.value='导入文件超过 1 MiB，请精简后再试。';return}
  if(!/\.(xlsx|csv)$/i.test(file.name)){error.value='请选择 .xlsx 或 .csv 文件。';return}
  clearWorkbook()
  workbookFile.value=file
  await readWorkbook()
}
function clearWorkbook(){
  workbookFile.value=undefined;sheets.value=[];selectedSheet.value='';sourceFile.value='';source.value=undefined;text.value=emptyTable
  result.value=undefined;snapshot.value=undefined;error.value='';notice.value=''
}
async function readWorkbook(sheetName?:string){
  const file=workbookFile.value,site=props.expectedSiteId,launch=props.expectedLaunchId,stamp=generation
  if(!file||busy.value||!active(site,launch,stamp))return
  busy.value=true;error.value='';notice.value=''
  try{
    const loaded=await readDeviceImportWorkbook(site,launch,file,sheetName)
    if(!active(site,launch,stamp))return
    if(identity(loaded.site_id)!==site||loaded.launch_id!==launch||!Array.isArray(loaded.sheets)||!loaded.sheets.length||loaded.sheets.some(s=>typeof s!=='string'||!s)||new Set(loaded.sheets).size!==loaded.sheets.length)throw Error('导入文件范围未核实')
    if(loaded.text===null&&loaded.sheet_name===null&&sheetName===undefined&&loaded.sheets.length>1){
      sheets.value=loaded.sheets
      return
    }
    if(typeof loaded.text!=='string'||new TextEncoder().encode(loaded.text).length>65536||loaded.sheet_name===null||
       !loaded.sheets.includes(loaded.sheet_name)||loaded.sheet_name!==(sheetName??loaded.sheets[0])||
       (sheetName===undefined&&loaded.sheets.length!==1))throw Error('导入文件范围未核实')
    result.value=undefined;snapshot.value=undefined;source.value=undefined
    const columns=loaded.source_columns
    if(Array.isArray(columns)&&columns.length===4&&new Set(columns).size===4&&columns.every(c=>typeof c==='string'&&/^[A-D]$/.test(c)))
      source.value={text:loaded.text,columns}
    sheets.value=loaded.sheets;selectedSheet.value=loaded.sheet_name;text.value=loaded.text;sourceFile.value=file.name
    notice.value=t('devices.batch.sheet_loaded','已读取 {file}。请确认目标组织并预览校验。').replace('{file}',file.name)
  }catch(cause){if(active(site,launch,stamp))error.value=String(cause)}
  finally{if(active(site,launch,stamp))busy.value=false}
}
async function preview(){
  const d=chosen(),site=props.expectedSiteId,launch=props.expectedLaunchId,stamp=generation,value=text.value,key=inputKey.value,revision=inputRevision
  if(!d||key===null||busy.value||!active(site,launch,stamp))return
  if(new TextEncoder().encode(value).length>65536){error.value='表格超过64 KiB，请分批';return}
  busy.value=true;error.value='';notice.value='';result.value=undefined;snapshot.value=undefined
  try{
    const data=await previewDeviceBatchImport(site,launch,value,d.row,matchStrategy.value,writeMode.value)
    if(!active(site,launch,stamp))return
    if(inputRevision!==revision||inputKey.value!==key){error.value='表格或目标组织已变化，请重新预览。';return}
    if(identity(data.site_id)!==site||data.launch_id!==launch||!Array.isArray(data.rows)||!Array.isArray(data.errors)||data.rows.length>100)throw Error('导入预览范围未核实')
    result.value=data
    if(!data.errors.length&&data.rows.length&&typeof data.preview_digest==='string'&&/^[0-9a-f]{64}$/.test(data.preview_digest)){
      if(data.rows.some(row=>row.action==='CREATE'
        ? row.device_id!==null||writeMode.value==='UPDATE_ONLY'
        : (row.action!=='UPDATE'&&row.action!=='UNCHANGED')||!identity(row.device_id)||writeMode.value==='CREATE_ONLY'))
        throw Error('导入预览设备身份未核实')
      snapshot.value={site,launch,text:value,destination:d.row,label:d.label,digest:data.preview_digest,inputKey:key,matchStrategy:matchStrategy.value,writeMode:writeMode.value}
    }
  }catch(cause){if(active(site,launch,stamp))error.value=String(cause)}
  finally{if(active(site,launch,stamp))busy.value=false}
}
async function submit(){
  const saved=snapshot.value,prior=result.value,stamp=generation
  if(!saved||!prior||!canConfirm.value||!active(saved.site,saved.launch,stamp))return
  busy.value=true;error.value='';let dispatched=false
  const createOnly=saved.writeMode==='CREATE_ONLY'
  try{
    const operations=prior.rows.map(row=>{
      const target=row.device_id===null?'':`，设备 ID ${identity(row.device_id)}`
      return `\n${actionLabels[row.action]}：${row.name}（${row.primary_address??row.backup_address??'无单一管理地址'}${target}）`
    }).join('')
    if(!await confirm({type:'WARNING',title:createOnly?'确认批量新建设备':'确认批量导入设备',
      message:`将以下 ${prior.rows.length} 条记录应用到「${saved.label}」？任一记录校验失败时整批不写入。`+operations,
      confirmText:createOnly?'确认新建':'确认写入'}))return
    if(!active(saved.site,saved.launch,stamp))return
    if(snapshot.value!==saved||inputKey.value!==saved.inputKey)throw Error('表格或目标组织已变化，请重新预览。')
    const ready=await getIntegerRuntimeReady()
    if(!active(saved.site,saved.launch,stamp))return
    if(snapshot.value!==saved||inputKey.value!==saved.inputKey)throw Error('表格或目标组织已变化，请重新预览。')
    if(!inventoryDeviceBatchCreateReady(ready,saved.site,saved.launch))throw Error('导入能力失效')
    dispatched=true
    confirmed.value=undefined
    const receipt=await createDeviceBatchImport(saved.site,saved.launch,saved.text,saved.destination,saved.digest,saved.matchStrategy,saved.writeMode)
    if(!active(saved.site,saved.launch,stamp))return
    if(identity(receipt.site_id)!==saved.site||receipt.launch_id!==saved.launch||!Array.isArray(receipt.rows)||receipt.rows.length!==prior.rows.length)throw Error('设备导入回执未核实')
    const rows=receipt.rows.map((row,index):ReceiptRow=>{
      const expected=prior.rows[index]!
      const deviceId=identity(row.device_id)
      if(!deviceId||row.action!==expected.action||row.line!==expected.line||row.name!==expected.name||row.kind!==expected.kind
         ||row.primary_address!==expected.primary_address||row.backup_address!==expected.backup_address
         ||(expected.device_id!==null&&deviceId!==identity(expected.device_id)))throw Error('设备导入回执未核实')
      return {line:row.line,device_id:deviceId,name:row.name,kind:row.kind,primary_address:row.primary_address,backup_address:row.backup_address}
    })
    if(new Set(rows.map(row=>row.device_id)).size!==rows.length)throw Error('设备导入回执未核实')
    confirmed.value={label:saved.label,rows}
    notice.value=`已独立读回 ${receipt.rows.length} 条设备导入结果。`;snapshot.value=undefined;result.value=undefined;ElMessage.success(notice.value);emit('created',receipt.rows.length)
  }catch(cause){if(active(saved.site,saved.launch,stamp)){
    if(dispatched&&cause instanceof ApiRequestError&&cause.status===409&&cause.code==='STATIC_SNAPSHOT_CAPACITY_EXCEEDED'){
      error.value='基础资料超过快照容量上限，整批未写入。'
      return
    }
    if(cause instanceof ApiRequestError&&cause.code==='DEVICE_IMPORT_REJECTED'&&Array.isArray(cause.details.errors)){
      error.value='表格或局点资料变化，整批未写入，请重新预览。'
      if(snapshot.value===saved&&inputKey.value===saved.inputKey)
        result.value={...prior,errors:cause.details.errors.filter((item):item is DeviceImportError=>Boolean(item&&typeof item==='object'&&typeof item.line==='number'&&typeof item.message==='string')),preview_digest:null}
    }else{
      const action=createOnly?'新增':'导入'
      const status=dispatched?`${action}结果未确认，刷新核对后重新预览，不要重复提交。`:`未执行${action}。`
      error.value=status+' '+String(cause)
    }
    if(dispatched)snapshot.value=undefined
  }}finally{if(active(saved.site,saved.launch,stamp))busy.value=false}
}
async function exportReceipt(){
  const saved=confirmed.value,site=props.expectedSiteId,launch=props.expectedLaunchId,stamp=generation
  if(!saved||busy.value||!active(site,launch,stamp)||hasActiveExportAction('devices.batch_import_receipt'))return
  busy.value=true
  try{
    await submitExportAfterDestinationSelected({
      action:'devices.batch_import_receipt',
      suggestedName:'设备批量导入回执.csv',
      context:{site_id:site,launch_id:launch},
      submit:()=>startDeviceBatchImportReceiptExport(site,launch,saved.label,saved.rows),
      taskId:task=>task.id,
    })
  }finally{if(generation===stamp)busy.value=false}
}
</script>
<template>
  <el-dialog :model-value="modelValue" title="设备基础资料表格导入" width="min(960px,95vw)" :close-on-click-modal="false" :close-on-press-escape="false" :show-close="!busy" @update:model-value="(v:boolean)=>!busy&&emit('update:modelValue',v)">
    <p>{{t('devices.batch.sheet_help','Excel：选择一张可见工作表，首行填写名称、类型、主地址、备用地址，四列顺序不限。粘贴 TSV 时按上述顺序并保留表头。支持交换机、AC、FIT-AP、MR、其他；主地址必填，备用可空。每批最多 100 条。')}} {{t('devices.batch.import_scope','可导入 V1 设备 CSV。凭据、隧道、SNMP、站点说明和其他未支持字段必须留空。V1 设备ID不映射为 V2 整数ID，匹配仅使用当前主地址或局点内唯一设备名称。建设阶段、当前工作状态和投运状态按 V2 规则导入。档案导出 CSV 不能作为完整备份。')}}</p>
    <label>导入文件 <input ref="fileInput" data-testid="batch-import-file" type="file" accept=".xlsx,.csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,text/csv" :disabled="busy" @change="loadWorkbook"/></label>
    <el-button data-testid="batch-import-template" :disabled="busy||templateBusy" @click="downloadTemplate">{{t('devices.batch.template_download','下载空白 Excel 模板')}}</el-button>
    <label v-if="sheets.length>1">{{t('devices.batch.sheet','工作表')}} <el-select :model-value="selectedSheet" data-testid="batch-import-sheet" :disabled="busy" :placeholder="t('devices.batch.choose_sheet','请选择工作表')" @update:model-value="readWorkbook"><el-option v-for="sheet in sheets" :key="sheet" :label="sheet" :value="sheet"/></el-select></label>
    <el-button v-if="workbookFile" :disabled="busy" data-testid="batch-import-clear-workbook" @click="clearWorkbook">{{t('devices.batch.clear_workbook','清除工作簿')}}</el-button>
    <span v-if="selectedSheet">{{sourceFile}} / {{selectedSheet}}</span>
    <label>导入组织 <el-select v-model="destination" data-testid="batch-import-destination" :disabled="busy"><el-option label="未分组" value="__ungrouped__"/><el-option v-for="o in destinations" :key="identity(o.row.org_id)" :label="o.label" :disabled="!o.valid" :value="identity(o.row.org_id)"/></el-select></label>
    <label>匹配设备 <el-select v-model="matchStrategy" data-testid="batch-import-match" :disabled="busy"><el-option label="当前主地址" value="SITE_PRIMARY_IP"/><el-option label="设备名称（必须唯一）" value="DEVICE_NAME"/></el-select></label>
    <label>写入方式 <el-select v-model="writeMode" data-testid="batch-import-mode" :disabled="busy"><el-option label="只新增" value="CREATE_ONLY"/><el-option label="只更新" value="UPDATE_ONLY"/><el-option label="匹配则更新，否则新增" value="UPSERT"/></el-select></label>
    <el-input ref="textInput" v-model="text" data-testid="batch-import-text" type="textarea" :maxlength="65536" :rows="8" :disabled="busy||Boolean(workbookFile&&!selectedSheet)"/>
    <el-alert v-if="error" :title="error" type="error" :closable="false"/><el-alert v-if="notice" :title="notice" type="success" :closable="false"/>
    <template v-if="result"><p>预览 {{result.rows.length}} 条，错误 {{result.errors.length}} 条。</p>
      <ul><li v-for="(e,i) in result.errors" :key="i"><el-button link data-testid="batch-import-error-location" :disabled="busy||!errorLineRange(e)" :title="t('devices.batch.locate_error_line','定位并选中当前表格中的错误文本行')" @click="locateError(e)">{{errorLocation(e)}}{{e.message}}</el-button></li></ul>
      <el-table v-if="result.rows.length" :data="result.rows" max-height="320"><el-table-column prop="line" label="来源行"/><el-table-column prop="action" label="操作"/><el-table-column prop="match_basis" label="匹配依据"/><el-table-column prop="name" label="名称"/><el-table-column prop="kind" label="类型"/><el-table-column prop="primary_address" label="主地址"/><el-table-column prop="backup_address" label="备用地址"/></el-table>
    </template>
    <section v-if="confirmed" data-testid="batch-import-receipt">
      <h3>{{t('devices.batch.receipt_title','最近一次已核实的导入回执')}}</h3>
      <p>{{t('devices.batch.receipt_destination','目标组织：')}} {{confirmed.label}}</p>
      <el-button data-testid="batch-import-export-receipt" :disabled="busy||hasActiveExportAction('devices.batch_import_receipt')" @click="exportReceipt">{{t('devices.batch.receipt_export','导出回执')}}</el-button>
      <NcDataTable table-id="v2-device-import-receipt" route-key="/devices/batch-import-receipt" :data="confirmed.rows" :columns="receiptColumns" row-key="device_id" :max-height="240" />
    </section>
    <template #footer><el-button :disabled="busy" @click="emit('update:modelValue',false)">关闭</el-button><el-button data-testid="batch-import-preview" :disabled="busy||inputKey===null" @click="preview">预览校验</el-button><el-button data-testid="batch-import-confirm" :disabled="!canConfirm" type="primary" @click="submit">{{writeMode==='CREATE_ONLY'?'确认新建':'确认写入'}}</el-button></template>
  </el-dialog>
</template>
