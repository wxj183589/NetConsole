<script setup lang="ts">
// Native body of the existing configuration center. Retains its device/snapshot
// two-pane workspace, established table and Monaco diff components.
import { computed, ref, shallowRef, watch, onBeforeUnmount, onMounted } from 'vue'
import { Refresh, Search, View } from '@element-plus/icons-vue'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import type { SharedConfigDiffModel } from '../../components/config-diff/configDiffTypes'
import type { V2ConfigSaveForceResult } from '../../../../desktop_electron/src/shared/bridge'
import ConfigDiffViewer from '../../components/config-diff/ConfigDiffViewer.vue'
import { configCollectionDiffModel } from './configDiffAdapter'
import { activeSiteContext } from '../../stores/siteContext'
import { currentAppLocale, t } from '../../i18n/runtime'
import { getRuntimeConfig,getPlatformAdapter,onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { apiRequest } from '../../api/client'
import { canRequestV2NativeCollection, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import { listIntegerInventory,getIntegerInventoryDetail,type InventoryDevice,type InventoryDetail } from '../../api/v2DeviceInventory'
import { listNativeConfigHistory,readNativeConfigContent,readNativeConfigRawReceipt,compareNativeConfigs,exportNativeConfig,type ConfigTarget,type ConfigHistoryItem,type NativeConfigContent,type ConfigSnapshotChoice,readConfigBatch,previewConfigBatch,type ConfigBatchStatus,type ConfigBatchItem } from '../../api/v2ConfigSnapshot'
import { getV2PersistedTaskRawEvidence } from '../../api/v2CollectionHistory'
import { decodeV2HistoryRawText } from '../../api/v2HistoryRawText'
import { integerQuickPingIdText, validIntegerId } from '../../api/v2IntegerCatalog'
import { identity } from '../devices/deviceInventoryIdentity'

function configuredScope() {
  const cfg=getRuntimeConfig()
  return cfg.v2RuntimeCollectionOperations?.includes('config-snapshot')===true ? cfg.integerPersistentReadOnly : undefined
}
function context(scope=configuredScope()) {
  if (!scope || activeSiteContext.value?.siteId!==scope.siteId || activeSiteContext.value.revision!==scope.launchId) return
  return scope
}
const awaitingSite=ref(false)
const rebindNotice=computed(()=>currentAppLocale()==='en_US'
  ? 'Waiting for the site to reconnect. The device list will refresh automatically.'
  : '正在等待局点重新绑定，确认后自动恢复设备列表。')
const available=ref(false),loading=ref(false),busy=ref(false),exporting=ref(false),error=ref(''),message=ref('')
const saveForcePending=ref(false)
const saveForceResult=ref<V2ConfigSaveForceResult>()
const saveForceStatus={
  observed:'设备配置已保存',
  failed:'设备配置保存失败',
  cancelled:'已取消设备配置保存',
  unconfirmed:'设备配置保存结果未确认，请在任务中心核验后再操作',
}
const devicePanelCollapsed=ref(false)
const search=ref(''),kind=ref('switch')
const retiredHistoryMode=ref(false)
let appliedDeviceFilters={search:'',kind:'switch'}
const devices=ref<InventoryDevice[]>([]),cursor=ref<string|number|null>(null),selected=ref<InventoryDetail>(),address=ref('')
const histories=ref<ConfigHistoryItem[]>([]),content=ref<NativeConfigContent>(),resultKind=ref<'running'|'saved'|'compare'>('running')
const historyLoading=ref(false),historyMore=ref(false)
const addressPageLoading = ref(false), addressPageError = ref('')
type SnapshotChoice=ConfigSnapshotChoice & {name:string;addressLabel:string;stamp:string}
const snapshotType=ref<'running'|'saved'>('running')
const leftChoice=ref<SnapshotChoice>(),rightChoice=ref<SnapshotChoice>()
const checkedSnapshots=ref<ConfigHistoryItem[]>([])
const historyTable=ref<{clearSelection?:()=>void}>()
const checkedPair=computed(()=>{
  const rows=checkedSnapshots.value
  if(rows.length!==2||rows[0]!.task_id===rows[1]!.task_id
    ||rows.some(row=>row.outcome!=='OBSERVED'||!histories.value.includes(row)))return
  const left=snapshotChoice(rows[0]!),right=snapshotChoice(rows[1]!)
  return left&&right?{left,right}:undefined
})
const effectiveLeft=computed(()=>checkedSnapshots.value.length?checkedPair.value?.left:leftChoice.value)
const effectiveRight=computed(()=>checkedSnapshots.value.length?checkedPair.value?.right:rightChoice.value)
const crossModel=ref<SharedConfigDiffModel>(),comparing=ref(false)
let comparisonRequest:AbortController|undefined
const comparisonKey=(choice:SnapshotChoice|undefined)=>choice?[choice.siteId,choice.launchId,choice.deviceId,choice.addressId,choice.taskId,choice.configType].join(':'):''
const canCompare=computed(()=>!!effectiveLeft.value&&!!effectiveRight.value&&comparisonKey(effectiveLeft.value)!==comparisonKey(effectiveRight.value)&&!comparing.value)
function label(choice:SnapshotChoice|undefined){
  if(!choice)return '尚未选择'
  return `${choice.name} · ${choice.addressLabel} · ${choice.configType==='running'?'运行配置':'保存配置'} · ${new Date(Number(BigInt(choice.stamp)/1000000n)).toLocaleString()}`
}
let generation=0,disposed=false
let observedScope:{siteId:string;launchId:string}|undefined
let listRequest:AbortController|undefined,detailRequest:AbortController|undefined,historyRequest:AbortController|undefined,contentRequest:AbortController|undefined
const addresses=computed(()=>selected.value?.addresses.items.filter(a=>a.role==='PRIMARY'||a.role==='BACKUP')??[])
function selectedTarget():ConfigTarget|undefined {
  const scope=context(),device=selected.value?.device
  if (!scope||!device||!addresses.value.some(a=>String(a.address_id)===address.value)) return
  return {siteId:scope.siteId,launchId:scope.launchId,deviceId:String(device.device_id),addressId:address.value}
}
function historyTarget():ConfigTarget|undefined {
  return selected.value?.device.kind==='mr'?undefined:selectedTarget()
}
function target():ConfigTarget|undefined {
  const scope=selectedTarget()
  return selected.value?.device.retired?undefined:scope
}
type BatchTarget={device_id:string;address_id:string;role:'PRIMARY'|'BACKUP';address:string;name:string}
const batchAvailable=computed(()=>getRuntimeConfig().v2ConfigBatch===true&&!!context())
const saveForceAvailable=computed(()=>getRuntimeConfig().v2ConfigSaveForce===true&&!!context())
const mrSelected=computed(()=>selected.value?.device.kind==='mr')
const groupSelection=ref<InventoryDevice[]>([]),groupRole=ref<"PRIMARY"|"BACKUP">("PRIMARY")
const previewBusy=ref(false);let previewRequest:AbortController|undefined
const groupTargets=ref<BatchTarget[]>([]),group=ref<ConfigBatchStatus>(),groupPending=ref(false)
type BatchTaskEvidence={task_id:string;session_id:string;operation:string;state:string;outcome:string|null;fact_count:number|null;completed_at_ns:string|null}
const batchTaskEvidence=ref<BatchTaskEvidence>(),batchTaskError=ref('')
let batchTaskBinding:{scope:{siteId:string;launchId:string};batchId:string;item:ConfigBatchItem}|undefined
let batchTaskRequest:AbortController|undefined
function clearBatchTask(){
  batchTaskRequest?.abort();batchTaskRequest=undefined;batchTaskBinding=undefined
  batchTaskEvidence.value=undefined;batchTaskError.value=''
}
watch(group,()=>{
  const bound=batchTaskBinding
  if(bound&&(!scopeSame(bound.scope)||!exactBatchTaskRow(bound.item,bound.batchId)))clearBatchTask()
  if(batchRawSaving.value){
    const row=group.value?.items.find(item=>item.task_id===batchRawSaving.value)
    if(!group.value?.batch_id||!row||!row.raw_receipt_sha256||!context()||!exactBatchTaskRow(row,group.value.batch_id)){
      batchRawRevision++;batchRawSaving.value='';batchRawNotice.value=''
    }
  }
},{flush:'sync',deep:true})
const groupStatusVerified=ref(false)
const groupStatusError=ref('')
const groupBusy=computed(()=>groupPending.value||['preflight','running','drain_unconfirmed'].includes(group.value?.status??''))
let groupRequest:AbortController|undefined,groupTimer:ReturnType<typeof setTimeout>|undefined
let groupSubmissionGeneration=0
function addGroupTarget(){
  const t=target(),row=addresses.value.find(a=>String(a.address_id)===t?.addressId)
  if(!t||!row||mrSelected.value||groupBusy.value||groupTargets.value.length>=64||groupTargets.value.some(a=>a.device_id===t.deviceId&&a.address_id===t.addressId))return
  if(row.role!=='PRIMARY'&&row.role!=='BACKUP')return
  groupTargets.value.push({device_id:t.deviceId,address_id:t.addressId,role:row.role,address:row.address,name:selected.value!.device.name})
}
async function addCheckedGroup(){
  const scope=context(),ids=groupSelection.value.map(row=>String(row.device_id)),role=groupRole.value
  if(!scope||!ids.length||ids.length>64||groupBusy.value||previewBusy.value)return
  previewRequest?.abort();const call=previewRequest=new AbortController();previewBusy.value=true
  try{
    const rows=await previewConfigBatch(scope,ids,role,call.signal)
    if(!scopeSame(scope)||call.signal.aborted||previewRequest!==call||groupBusy.value)return
    const unavailable=rows.filter(row=>!row.eligible)
    if(unavailable.length){error.value='未加入本次勾选范围：'+unavailable.map(row=>(row.name??'未找到设备')+'（'+(row.reason==='requested_address_missing'?'无所选角色地址':row.reason==='address_ambiguous_select_individually'?'角色有多个地址，请单独选择':'设备不可用')+'）').join('；');return}
    const additions=rows.filter(row=>!groupTargets.value.some(t=>t.device_id===row.device_id&&t.address_id===row.address_id))
    if(groupTargets.value.length+additions.length>64){error.value='每批最多64个已确认管理地址';return}
    groupTargets.value.push(...additions.map(row=>({device_id:row.device_id,address_id:row.address_id!,role:row.role,address:row.address!,name:row.name!})))
    error.value=''
  }catch{if(scopeSame(scope)&&!call.signal.aborted)error.value='勾选设备管理地址未确认，未加入批次'}
  finally{if(previewRequest===call)previewBusy.value=false}
}
function cancelGroupPreview(){
  previewRequest?.abort();previewRequest=undefined;previewBusy.value=false
}
watch([groupRole,groupSelection],cancelGroupPreview,{flush:'sync'})
function clearGroupTargets(){
  if(groupBusy.value)return
  cancelGroupPreview();groupTargets.value=[]
}
function removeGroupTarget(index:number){
  if(groupBusy.value)return
  cancelGroupPreview();groupTargets.value.splice(index,1)
}
function resetGroup(){
  groupSubmissionGeneration++
  batchRawRevision++;batchRawSaving.value='';batchRawNotice.value=''
  clearBatchTask()
  groupRequest?.abort();batchTaskRequest?.abort();cancelGroupPreview();clearTimeout(groupTimer);groupSelection.value=[];groupTargets.value=[];group.value=undefined;groupPending.value=false;groupStatusVerified.value=false;groupStatusError.value='';batchTaskEvidence.value=undefined;batchTaskError.value=''
}
async function refreshGroup(expected?:string,stop=false){
  const scope=context()
  if(!scope||!batchAvailable.value||disposed)return
  groupRequest?.abort();clearTimeout(groupTimer)
  groupStatusVerified.value=false
  const call=groupRequest=new AbortController()
  try{
    const value=await readConfigBatch(scope,call.signal,stop?expected:undefined)
    if(!scopeSame(scope)||call.signal.aborted||groupRequest!==call)return
    if(expected&&value.batch_id!==expected)throw new Error('批次已变化')
    group.value=value
    groupStatusVerified.value=true
    groupStatusError.value=''
    if(['preflight','running','drain_unconfirmed'].includes(value.status))groupTimer=setTimeout(()=>void refreshGroup(value.batch_id??undefined),1000)
  }catch{if(scopeSame(scope)&&!call.signal.aborted)groupStatusError.value='配置批次状态未确认；请刷新核验，不重复提交'}
}
function exactBatchTaskRow(item:ConfigBatchItem,batchId:string){
  return group.value?.batch_id===batchId&&group.value.items.some(row=>row.device_id===item.device_id&&row.address_id===item.address_id&&row.role===item.role&&row.task_id===item.task_id&&row.session_id===item.session_id&&row.state===item.state&&row.raw_receipt_sha256===item.raw_receipt_sha256)
}
const batchRawSaving=ref('')
const batchRawNotice=ref('')
let batchRawRevision=0
async function saveBatchRaw(item:ConfigBatchItem){
  const scope=context(),batchId=group.value?.batch_id,taskId=item.task_id,sessionId=item.session_id,receipt=item.raw_receipt_sha256
  if(!scope||!batchId||!taskId||!sessionId||!receipt||!exactBatchTaskRow(item,batchId)||batchRawSaving.value)return
  const validId=(value:string)=>/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n
  if(!validId(taskId)||!validId(sessionId)||!/^[a-f0-9]{64}$/.test(receipt))return
  const revision=++batchRawRevision
  const frozen={...item}
  const current=()=>revision===batchRawRevision&&scopeSame(scope)&&exactBatchTaskRow(frozen,batchId)
  batchRawSaving.value=taskId;batchRawNotice.value=''
  try{
    const result=await getPlatformAdapter().downloadBackendResource({
      apiPath:'/api/v2/integer/tasks/history/'+taskId+'/raw',
      query:{site_id:scope.siteId,requested_launch_id:scope.launchId,session_id:sessionId,receipt_sha256:receipt},
      suggestedName:'NetConsole-V2-CONFIG_SNAPSHOT-'+taskId+'.raw',
    })
    if(!current())return
    if(result.status==='saved')batchRawNotice.value='已核验并保存所选配置采集 Raw。'
    else if(result.status==='started')batchRawNotice.value='浏览器已开始下载所选配置采集 Raw。'
    else if(result.status==='failed')batchRawNotice.value='配置采集 Raw 保存未确认，请重试。'
  }catch{if(current())batchRawNotice.value='配置采集 Raw 保存未确认，请重试。'}
  finally{if(revision===batchRawRevision)batchRawSaving.value=''}
}
async function viewBatchTask(item:ConfigBatchItem){
  const scope=context(),batchId=group.value?.batch_id,taskId=item.task_id,sessionId=item.session_id
  if(!scope||!batchId||!taskId||!sessionId||!exactBatchTaskRow(item,batchId))return
  batchTaskRequest?.abort();const call=batchTaskRequest=new AbortController();batchTaskEvidence.value=undefined;batchTaskError.value=''
  const frozen={...item}
  batchTaskBinding={scope:{...scope},batchId,item:frozen}
  try{
    const params=new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
    const value=await apiRequest<{site_id:string;launch_id:string;task:BatchTaskEvidence}>('/api/v2/integer/tasks/'+taskId+'?'+params,{signal:call.signal,coalesce:false})
    if(!scopeSame(scope)||call.signal.aborted||batchTaskRequest!==call||!exactBatchTaskRow(frozen,batchId))return
    const task=value?.task
    const exactTaskId=integerQuickPingIdText(task?.task_id),exactSessionId=integerQuickPingIdText(task?.session_id)
    if(integerQuickPingIdText(value?.site_id)!==scope.siteId||value.launch_id!==scope.launchId||!task
      ||exactTaskId!==taskId||exactSessionId!==sessionId||task.operation!=='CONFIG_SNAPSHOT')throw new Error('任务证据范围未确认')
    batchTaskEvidence.value={...task,task_id:exactTaskId,session_id:exactSessionId}
  }catch{if(scopeSame(scope)&&!call.signal.aborted&&batchTaskRequest===call&&exactBatchTaskRow(frozen,batchId))batchTaskError.value='任务证据未确认，请刷新批次状态后重试'}
}
async function startGroup(){
  const scope=context(),start=getPlatformAdapter().startV2ConfigBatch
  if(!scope||!batchAvailable.value||!start||!groupTargets.value.length||busy.value||groupBusy.value||previewBusy.value||!groupStatusVerified.value)return
  const submission=++groupSubmissionGeneration
  const current=()=>submission===groupSubmissionGeneration&&scopeSame(scope)
  const selected=groupTargets.value.map(({name,...t})=>t)
  clearBatchTask()
  groupPending.value=true
  try{
    const result=await start(selected)
    if(!current())return
    if(result.status==='accepted')await refreshGroup(result.batchId)
    else if(result.status!=='cancelled'){error.value='批量采集未确认启动，请刷新状态';await refreshGroup()}
  }catch{if(current()){error.value='配置批次未确认启动';await refreshGroup()}}
  finally{if(current())groupPending.value=false}
}
const batchStateLabel:Record<string,string>={waiting:'待预检',ready:'预检通过',queued:'排队',preparing:'准备',running:'采集中',observed:'运行与保存配置已保存',raw_only:'仅原始响应',failed:'失败',cancelled:'已取消',not_submitted:'未提交',blocked:'地址或凭据缺失',prepare_unconfirmed:'准备未确认',drain_unconfirmed:'排空未确认'}
const ready=computed(()=>{const v=target();return !!v&&!mrSelected.value&&!groupBusy.value&&canRequestV2NativeCollection('config-snapshot',v.deviceId,v.addressId)})
const same=(a:ConfigTarget)=> JSON.stringify(target())===JSON.stringify(a)
const sameHistory=(a:ConfigTarget)=> JSON.stringify(historyTarget())===JSON.stringify(a)
const tableColumns:NcTableColumn<InventoryDevice>[]=[
  {key:"selection",label:"",type:"selection",valueType:"selection",hideable:false},
  {key:'name',label:'设备名称',valueType:'name',minWidth:170},
  {key:'primary_address',label:'主管理地址',valueType:'ip'},
  {key:'backup_address',label:'备用管理地址',valueType:'ip'},
  {key:'kind',label:'设备类型',valueType:'text',displayValue:row=>row.kind==='mr'?'车载路由器 MR':row.kind==='ac'?'无线控制器':'交换机'},
]
const historyDeviceColumns=tableColumns.filter(column=>column.key!=="selection")
const historyColumns:NcTableColumn<ConfigHistoryItem>[]=[
  {key:'selection',label:'',type:'selection',valueType:'selection',hideable:false},
  {key:'observed_at_ns',label:'采集时间',valueType:'text',displayValue:row=>new Date(Number(BigInt(row.observed_at_ns)/1000000n)).toLocaleString()},
  {key:'outcome',label:'状态',valueType:'text',displayValue:row=>({OBSERVED:'运行配置 + 保存配置',RAW_ONLY:'仅原始结果已保存',FAILED:'失败',CANCELLED:'取消',DRAIN_UNCONFIRMED:'未确认结束'})[row.outcome]},
  {key:'actions',label:'操作',valueType:'actions',cellKind:'actions',actionLabels:['查看','设为左侧','设为右侧','下载 TXT','查看 Raw','保存 Raw'],minWidth:370},
]
const model=computed(()=> content.value?.comparison ? configCollectionDiffModel({comparisonId:content.value.task_id,
  originalLabel:'保存配置 (saved)',modifiedLabel:'运行配置 (running)',originalText:content.value.saved,modifiedText:content.value.running,
  summary:content.value.comparison.summary,rows:content.value.comparison.rows,rawDiff:''}) : undefined)
function clearDisplayedEvidence() {
  clearHistorySelection()
  contentRequest?.abort();comparisonRequest?.abort();content.value=undefined
  crossModel.value=undefined;comparing.value=false;error.value='';message.value=''
}
function clearEvidence() {
  clearDisplayedEvidence()
  historyRequest?.abort();histories.value=[];historyLoading.value=false;historyMore.value=false
}
function clearTarget() {
  detailRequest?.abort();selected.value=undefined;address.value='';clearEvidence()
  addressPageLoading.value = false; addressPageError.value = ''
  saveForceResult.value=undefined
}
function scopeSame(scope:{siteId:string;launchId:string}) {const s=context();return !disposed&&s?.siteId===scope.siteId&&s?.launchId===scope.launchId}
async function load(append=false) {
  if(saveForcePending.value)return
  const configured=configuredScope(),scope=context(configured)
  available.value=!!scope;awaitingSite.value=!!configured&&!scope
  if (!scope) return
  if (!append) {
    if(kind.value==='mr'&&(retiredHistoryMode.value||!saveForceAvailable.value))kind.value='switch'
    appliedDeviceFilters={search:search.value.trim(),kind:kind.value}
    clearTarget();groupSelection.value=[];devices.value=[];cursor.value=null
  }
  listRequest?.abort();const call=listRequest=new AbortController();loading.value=true
  try {
    const page=await listIntegerInventory(scope.siteId,{...appliedDeviceFilters,organization:''},
      {limit:100,...(append&&cursor.value!==null?{afterId:cursor.value}:{}),signal:call.signal})
    if (!scopeSame(scope)||call.signal.aborted||listRequest!==call) return
    if (String(page.site_id)!==scope.siteId||page.launch_id!==scope.launchId)throw new Error('设备目录范围变化')
    const eligible=page.items.filter(d=>d.retired===retiredHistoryMode.value&&d.kind===appliedDeviceFilters.kind)
    devices.value=append?[...devices.value,...eligible]:eligible
    cursor.value=page.has_more?page.next_cursor:null
  } catch {if(scopeSame(scope)&&!call.signal.aborted)error.value='设备列表读取失败'}
  finally {if(listRequest===call)loading.value=false}
}
async function chooseDevice(row:InventoryDevice) {
  const scope=context()
  if (!scope||busy.value||row.retired!==retiredHistoryMode.value)return
  clearTarget()
  const call=detailRequest=new AbortController()
  try {
    const detail=await getIntegerInventoryDetail(scope.siteId,String(row.device_id),{signal:call.signal})
    if (!scopeSame(scope)||call.signal.aborted||detailRequest!==call)return
    if (String(detail.site_id)!==scope.siteId||detail.launch_id!==scope.launchId||String(detail.device.device_id)!==String(row.device_id)||detail.device.kind!==row.kind||detail.device.retired!==retiredHistoryMode.value)throw new Error()
    selected.value=detail
    const first=addresses.value.find(a=>a.role==='PRIMARY')??addresses.value[0]
    address.value=first?String(first.address_id):''
  }catch{if(scopeSame(scope)&&!call.signal.aborted)error.value='管理地址读取失败'}
}
async function loadMoreAddresses() {
  const scope = context(), device = selected.value
  if (!scope || !device?.addresses.has_more || addressPageLoading.value || busy.value) return
  const page = device.addresses
  const call = detailRequest = new AbortController()
  const current = () => scopeSame(scope) && !call.signal.aborted && detailRequest === call && selected.value === device
  addressPageLoading.value = true
  addressPageError.value = ''
  try {
    const cursor = identity(page.next_cursor)
    if (!cursor || cursor !== identity(page.items.at(-1)?.address_id ?? null)) throw new Error('Invalid address cursor')
    const next = await getIntegerInventoryDetail(scope.siteId, identity(device.device.device_id), {
      afterAddressId: cursor, signal: call.signal,
    })
    if (!current()) return
    if (identity(next.site_id) !== scope.siteId || next.launch_id !== scope.launchId
      || identity(next.device.device_id) !== identity(device.device.device_id)
      || next.device.kind !== device.device.kind || next.device.retired !== device.device.retired) {
      throw new Error('Address page target differs')
    }
    const nextPage = next.addresses
    let lastId = BigInt(cursor)
    for (const item of nextPage.items) {
      const id = BigInt(identity(item.address_id))
      if (id <= lastId) throw new Error('Address IDs must advance strictly')
      lastId = id
    }
    const nextCursor = identity(nextPage.next_cursor)
    if (typeof nextPage.has_more !== 'boolean'
      || (nextPage.has_more ? !nextPage.items.length || nextCursor !== lastId.toString() : nextCursor !== '')) {
      throw new Error('Address page cursor differs')
    }
    selected.value = { ...device, addresses: { ...nextPage, items: [...page.items, ...nextPage.items] } }
  } catch {
    if (current()) addressPageError.value = '加载更多管理地址失败，请重试。'
  } finally {
    if (detailRequest === call) addressPageLoading.value = false
  }
}
async function loadHistory(append=false) {
  const scope=historyTarget()
  if(append&&(!historyMore.value||historyLoading.value))return
  const before=append?histories.value.at(-1):undefined
  if(!append)clearEvidence()
  if(!scope)return
  const call=historyRequest=new AbortController()
  historyLoading.value=true
  try{
    const rows=await listNativeConfigHistory(scope,call.signal,before)
    if(!disposed&&sameHistory(scope)&&!call.signal.aborted&&historyRequest===call){
      histories.value=append?[...histories.value,...rows.items]:rows.items
      historyMore.value=rows.has_more??rows.items.length===100
    }
  }catch{if(!disposed&&sameHistory(scope)&&!call.signal.aborted)error.value='配置快照历史读取失败'}
  finally{if(historyRequest===call)historyLoading.value=false}
}
async function collect() {
  const scope=target()
  if (!scope||!ready.value||busy.value)return
  const current=++generation;busy.value=true;message.value='';error.value=''
  try{
    const result=await requestV2NativeCollection({operation:'config-snapshot',deviceId:scope.deviceId,addressId:scope.addressId})
    if(disposed||!same(scope)||current!==generation)return
    await loadHistory()
    if(disposed||!same(scope)||current!==generation)return
    if(result.status==='observed'){
      const taskId=typeof result.task_id==='string'?result.task_id
        :Number.isSafeInteger(result.task_id)&&Number(result.task_id)>0?String(result.task_id):''
      if(!/^[1-9][0-9]{0,18}$/.test(taskId)||!histories.value.some(row=>row.task_id===taskId&&row.outcome==='OBSERVED')){
        error.value='配置快照历史回读未确认，采集结果未标记为保存成功'
        return
      }
      message.value='运行与保存配置已写入快照历史'
    }else message.value=result.status==='raw_only'?'原始响应已保留，未确认完整配置':'未确认采集完成'
  }catch{if(!disposed&&same(scope)&&current===generation)error.value='配置采集未确认完成'}
  finally{if(current===generation)busy.value=false}
}
async function saveDeviceConfiguration() {
  const scope=target(),start=getPlatformAdapter().startV2ConfigSaveForce
  if(!scope||!saveForceAvailable.value||!start||busy.value||groupBusy.value)return
  const revision=++generation
  const current=()=>!disposed&&revision===generation&&same(scope)
  saveForcePending.value=true;busy.value=true;saveForceResult.value=undefined;error.value='';message.value=''
  try{
    const result=await start({deviceId:scope.deviceId,addressId:scope.addressId})
    if(!current())return
    if(result.siteId!==scope.siteId||result.launchId!==scope.launchId||result.deviceId!==scope.deviceId||result.addressId!==scope.addressId){
      error.value=saveForceStatus.unconfirmed
      return
    }
    saveForceResult.value=result
  }catch{if(current())error.value=saveForceStatus.unconfirmed}
  finally{if(revision===generation){saveForcePending.value=false;busy.value=false}}
}
async function compareLatest() {
  const scope=historyTarget()
  if(!scope||busy.value||historyLoading.value)return
  clearDisplayedEvidence()
  const call=historyRequest=contentRequest=new AbortController()
  historyLoading.value=true
  const current=()=>scopeSame(scope)&&sameHistory(scope)&&!call.signal.aborted&&contentRequest===call
  try{
    let before:ConfigHistoryItem|undefined
    while(current()){
      const page=await listNativeConfigHistory(scope,call.signal,before)
      if(!current())return
      const rows=page.items
      const latest=rows.filter(completeHistoryRow).reduce<ConfigHistoryItem|undefined>((best,row)=>
        !best||BigInt(row.observed_at_ns)>BigInt(best.observed_at_ns)
          ||row.observed_at_ns===best.observed_at_ns&&BigInt(row.task_id)>BigInt(best.task_id)?row:best,undefined)
      if(latest){
        const value=await readNativeConfigContent(scope,latest.task_id,call.signal)
        if(!current())return
        content.value=value
        resultKind.value=value.comparison?'compare':'running'
        if(!value.comparison)message.value=t('config.history.latest_large','最新完整快照已核验，但配置规模超出差异计算上限。可分别查看正文。')
        return
      }
      if(page.has_more===false||(page.has_more===undefined&&rows.length<100)){
        message.value=t('config.history.latest_empty','此设备地址暂无完整配置快照。');return
      }
      if(!rows.length){message.value=t('config.history.latest_empty','此设备地址暂无完整配置快照。');return}
      before=rows.at(-1)
    }
  }catch{if(current())error.value=t('config.history.latest_failed','最新配置差异未能核实，请重试。')}
  finally{if(historyRequest===call)historyLoading.value=false}
}
async function openPersistedSnapshot(scope:ConfigTarget,taskId:string,stillSelected:()=>boolean) {
  const chosenType=snapshotType.value
  contentRequest?.abort();const call=contentRequest=new AbortController()
  content.value=undefined;crossModel.value=undefined;comparisonRequest?.abort();comparing.value=false
  error.value='';message.value=''
  const current=()=>scopeSame(scope)&&stillSelected()&&!call.signal.aborted&&contentRequest===call
  try{
    const value=await readNativeConfigContent(scope,taskId,call.signal)
    if(current()){content.value=value;resultKind.value=chosenType}
  }catch{if(current())error.value='快照完整性未确认，正文未显示'}
}
function view(row:ConfigHistoryItem) {
  const scope=historyTarget()
  if(scope&&downloadableHistory(row))return openPersistedSnapshot(scope,row.task_id,()=>sameHistory(scope))
}
function viewBatchSnapshot(item:ConfigBatchItem) {
  const scope=context(),batchId=group.value?.batch_id,taskId=item.task_id
  if(!scope||!batchId||item.state!=='observed'||!taskId)return
  const stillPresent=()=>group.value?.batch_id===batchId&&group.value.items.some(row=>
    row.state==='observed'&&row.device_id===item.device_id&&row.address_id===item.address_id&&
    row.task_id===taskId&&row.session_id===item.session_id&&row.raw_receipt_sha256===item.raw_receipt_sha256)
  if(stillPresent())return openPersistedSnapshot({...scope,deviceId:item.device_id,addressId:item.address_id},taskId,stillPresent)
}
function snapshotChoice(row:ConfigHistoryItem):SnapshotChoice|undefined{
  const scope=historyTarget(),device=selected.value?.device
  const management=addresses.value.find(item=>String(item.address_id)===address.value)
  if(!scope||!device||!management||!completeHistoryRow(row))return
  return {...scope,taskId:row.task_id,configType:snapshotType.value,
    name:device.name,addressLabel:`${management.role==='PRIMARY'?'主':'备'} ${management.address}`,stamp:row.observed_at_ns}
}
function clearHistorySelection(){
  checkedSnapshots.value=[]
  historyTable.value?.clearSelection?.()
}
function selectSnapshots(rows:ConfigHistoryItem[]){
  checkedSnapshots.value=[...rows]
  if(rows.length){contentRequest?.abort();content.value=undefined}
}
watch(snapshotType,clearHistorySelection,{flush:'sync'})
function chooseSnapshot(row:ConfigHistoryItem,side:'left'|'right'){
  const choice=snapshotChoice(row)
  if(!choice)return
  clearHistorySelection()
  if(side==='left')leftChoice.value=choice
  else rightChoice.value=choice
}
async function compareSelected(){
  const left=effectiveLeft.value,right=effectiveRight.value,scope=context()
  if(!left||!right||!scope||!canCompare.value||left.siteId!==scope.siteId||left.launchId!==scope.launchId
    ||right.siteId!==scope.siteId||right.launchId!==scope.launchId)return
  comparisonRequest?.abort();contentRequest?.abort();content.value=undefined;crossModel.value=undefined
  const call=comparisonRequest=new AbortController()
  comparing.value=true;error.value='';message.value=''
  try{
    const result=await compareNativeConfigs(left,right,call.signal)
    if(!scopeSame(scope)||call.signal.aborted||comparisonRequest!==call
      ||comparisonKey(left)!==comparisonKey(effectiveLeft.value)||comparisonKey(right)!==comparisonKey(effectiveRight.value))return
    if(!result.comparison){message.value='两个完整快照已核验，但配置规模超出差异计算上限。可分别查看正文。';return}
    crossModel.value=configCollectionDiffModel({comparisonId:comparisonKey(left)+'|'+comparisonKey(right),
      originalLabel:label(left),modifiedLabel:label(right),originalText:result.left.content,modifiedText:result.right.content,
      summary:result.comparison.summary,rows:result.comparison.rows,rawDiff:''})
    resultKind.value='compare'
  }catch{if(scopeSame(scope)&&!call.signal.aborted)error.value='两个快照的范围或完整性未确认，未显示差异'}
  finally{if(comparisonRequest===call)comparing.value=false}
}
const historyExportGuard=shallowRef<()=>boolean>()
function completeHistoryRow(row:ConfigHistoryItem){
  return row.outcome==='OBSERVED'&&row.fact_count===2&&validIntegerId(row.task_id)&&validIntegerId(row.session_id)
}
function downloadableHistory(row:ConfigHistoryItem){
  return histories.value.includes(row)&&completeHistoryRow(row)&&!!snapshotChoice(row)
}

function downloadableHistoryRaw(row: ConfigHistoryItem) {
  return histories.value.includes(row) && (completeHistoryRow(row) || (row.outcome === 'RAW_ONLY' && row.fact_count === null
    && validIntegerId(row.task_id) && validIntegerId(row.session_id)))
}

const rawHistoryGuard = shallowRef<() => boolean>()
const rawHistoryPending = ref(false)
const rawHistoryPreview = ref<{ taskId: string; text: string; truncated: boolean }>()
const rawHistoryNotice = ref('')
let rawHistoryRequest: AbortController | undefined
watch(() => rawHistoryGuard.value?.(), valid => {
  if (valid === false) {
    rawHistoryRequest?.abort()
    rawHistoryGuard.value = undefined
    rawHistoryPreview.value = undefined
    rawHistoryNotice.value = ''
  }
}, { flush: 'sync' })

async function openHistoryRaw(row: ConfigHistoryItem, action: 'preview' | 'save') {
  const scope = historyTarget()
  const selectedRole = () => addresses.value.find(item => String(item.address_id) === scope?.addressId)?.role
  const role = selectedRole()
  if (!scope || (role !== 'PRIMARY' && role !== 'BACKUP') || rawHistoryPending.value || historyLoading.value || !downloadableHistoryRaw(row)) return
  const frozen = { ...row }
  const kind = snapshotType.value
  const call = rawHistoryRequest = new AbortController()
  const bound = () => scopeSame(scope) && sameHistory(scope) && snapshotType.value === kind
    && selectedRole() === role && downloadableHistoryRaw(row) && row.task_id === frozen.task_id && row.session_id === frozen.session_id
    && row.observed_at_ns === frozen.observed_at_ns && row.outcome === frozen.outcome && row.fact_count === frozen.fact_count
  const current = () => rawHistoryGuard.value === bound && bound() && !call.signal.aborted
  rawHistoryGuard.value = bound
  rawHistoryPending.value = true
  rawHistoryPreview.value = undefined
  rawHistoryNotice.value = ''
  try {
    const receipt = await readNativeConfigRawReceipt({ ...scope, role }, frozen, call.signal)
    if (!current()) return
    if (action === 'preview') {
      const bytes = await getV2PersistedTaskRawEvidence(scope, frozen.task_id, frozen.session_id, receipt, call.signal)
      if (current()) {
        const text = decodeV2HistoryRawText(bytes)
        const limit = 64 * 1024
        rawHistoryPreview.value = { taskId: frozen.task_id, text: text.slice(0, limit), truncated: text.length > limit }
      }
      return
    }
    const result = await getPlatformAdapter().downloadBackendResource({
      apiPath: '/api/v2/integer/tasks/history/' + frozen.task_id + '/raw',
      query: { site_id: scope.siteId, requested_launch_id: scope.launchId,
        session_id: frozen.session_id, receipt_sha256: receipt },
      suggestedName: 'NetConsole-V2-CONFIG_SNAPSHOT-' + frozen.task_id + '.raw',
    })
    if (!current()) return
    if (result.status === 'saved') rawHistoryNotice.value = '已核验并保存所选配置采集 Raw。'
    else if (result.status === 'started') rawHistoryNotice.value = '浏览器已开始下载所选配置采集 Raw。'
    else if (result.status === 'failed') rawHistoryNotice.value = '配置采集 Raw 保存未确认，请重试。'
  } catch {
    if (current()) rawHistoryNotice.value = '配置采集 Raw 证据未核实，请重试。'
  } finally {
    rawHistoryPending.value = false
  }
}
watch(()=>historyExportGuard.value?.(),valid=>{
  if(valid===false){historyExportGuard.value=undefined;error.value='';message.value=''}
},{flush:'sync'})
async function exportHistory(row:ConfigHistoryItem){
  if(exporting.value||historyLoading.value||!downloadableHistory(row))return
  const choice=snapshotChoice(row)!
  const frozenTarget=historyTarget()!
  const fingerprint=JSON.stringify(row)
  const current=()=>scopeSame(choice)&&sameHistory(frozenTarget)&&snapshotType.value===choice.configType
    &&downloadableHistory(row)&&JSON.stringify(row)===fingerprint
  historyExportGuard.value=current
  const stillCurrent=()=>historyExportGuard.value===current&&current()
  exporting.value=true;error.value='';message.value=''
  try{
    const result=await exportNativeConfig(choice.siteId,choice.launchId,{kind:'snapshot',format:'txt',
      snapshot:{deviceId:choice.deviceId,addressId:choice.addressId,taskId:choice.taskId,configType:choice.configType}})
    if(!stillCurrent())return
    if(result==='saved')message.value='配置证据已保存到选择的本机文件'
    else if(result==='exists')error.value='本机目标文件已存在，请选择不同文件名；未覆盖原件'
    else if(result==='failed')error.value='配置导出完整性未确认，未覆盖原件'
  }catch{if(stillCurrent())error.value='配置导出未确认'}
  finally{exporting.value=false}
}
async function exportSelectedSnapshots(){
  const scope=historyTarget(),rows=[...checkedSnapshots.value]
  if(!scope||exporting.value||historyLoading.value||rows.length<2||rows.length>64
      ||rows.some(row=>!downloadableHistory(row)))return
  const selections=rows.map(row=>snapshotChoice(row)!)
  if(selections.some(choice=>choice.deviceId!==scope.deviceId||choice.addressId!==scope.addressId
      ||choice.siteId!==scope.siteId||choice.launchId!==scope.launchId))return
  const fingerprint=JSON.stringify(rows)
  const stillSelected=()=>scopeSame(scope)&&sameHistory(scope)&&snapshotType.value===selections[0]!.configType
    &&JSON.stringify(checkedSnapshots.value)===fingerprint&&rows.every(row=>histories.value.includes(row)&&downloadableHistory(row))
  historyExportGuard.value=stillSelected
  exporting.value=true;error.value='';message.value=''
  try{
    const result=await exportNativeConfig(scope.siteId,scope.launchId,{kind:'batch',format:'zip',
      selections:selections.map(choice=>({deviceId:choice.deviceId,addressId:choice.addressId,taskId:choice.taskId,configType:choice.configType}))})
    if(!stillSelected())return
    if(result==='saved')message.value='已将所选配置快照保存为 ZIP'
    else if(result==='exists')error.value='本机目标文件已存在，请选择不同文件名；未覆盖原件'
    else if(result==='failed')error.value='配置批量导出完整性未确认，未覆盖原件'
  }catch{if(stillSelected())error.value='配置批量导出未确认'}
  finally{exporting.value=false}
}
async function exportDisplayed(format:'txt'|'json'){
  const scope=context(),shownContent=content.value,shownComparison=crossModel.value,shownKind=resultKind.value
  if(!scope||exporting.value||(!shownContent&&!shownComparison))return
  const stillDisplayed=()=>scopeSame(scope)&&content.value===shownContent&&crossModel.value===shownComparison&&resultKind.value===shownKind
  historyExportGuard.value=undefined
  const selection=(choice:ConfigSnapshotChoice)=>({deviceId:choice.deviceId,addressId:choice.addressId,taskId:choice.taskId,configType:choice.configType})
  let request:import('../../../../desktop_electron/src/shared/bridge').V2ConfigExportRequest
  const shownLeft=effectiveLeft.value,shownRight=effectiveRight.value
  if(shownComparison&&shownLeft&&shownRight){
    request={kind:'comparison',format,left:selection(shownLeft),right:selection(shownRight)}
  }else if(shownContent){
    const snapshot={deviceId:shownContent.device_id,addressId:shownContent.address_id,taskId:shownContent.task_id}
    if(shownKind==='compare'){
      if(!model.value)return
      request={kind:'comparison',format,left:{...snapshot,configType:'saved'},right:{...snapshot,configType:'running'}}
    }else request={kind:'snapshot',format,snapshot:{...snapshot,configType:shownKind}}
  }else return
  exporting.value=true;error.value='';message.value=''
  try{
    const result=await exportNativeConfig(scope.siteId,scope.launchId,request)
    if(!stillDisplayed())return
    if(result==='saved')message.value='配置证据已保存到选择的本机文件'
    else if(result==='exists')error.value='本机目标文件已存在，请选择不同文件名；未覆盖原件'
    else if(result==='failed')error.value='配置导出完整性未确认，未覆盖原件'
  }catch{if(stillDisplayed())error.value='配置导出未确认'}
  finally{exporting.value=false}
}
watch(()=>[comparisonKey(effectiveLeft.value),comparisonKey(effectiveRight.value)],()=>{
  comparisonRequest?.abort();crossModel.value=undefined;comparing.value=false
},{flush:'sync'})
watch(snapshotType,()=>{
  contentRequest?.abort();contentRequest=undefined;content.value=undefined
},{flush:'sync'})
watch(address,()=>{saveForceResult.value=undefined;void loadHistory()})
function reloadForScopeChange() {
  observedScope=configuredScope()
  generation++;busy.value=false;saveForcePending.value=false;resetGroup();void refreshGroup()
  leftChoice.value=rightChoice.value=undefined;listRequest?.abort();clearTarget()
  devices.value=[];cursor.value=null;void load()
}
watch(()=>[activeSiteContext.value?.siteId,activeSiteContext.value?.revision],reloadForScopeChange,{flush:'sync'})
let unsubscribeRuntime:()=>void
onMounted(()=>{
  observedScope=configuredScope()
  unsubscribeRuntime=onPlatformRuntimeStatusChanged(status=>{
    if(status.state!=='ready')return
    const current=configuredScope()
    if(current?.siteId===observedScope?.siteId&&current?.launchId===observedScope?.launchId)return
    reloadForScopeChange()
  })
  void load();void refreshGroup()
})
onBeforeUnmount(()=>{disposed=true;unsubscribeRuntime?.();resetGroup();generation++;listRequest?.abort();detailRequest?.abort();historyRequest?.abort();contentRequest?.abort();comparisonRequest?.abort();rawHistoryRequest?.abort()})
</script>
<template>
<section class="config-collection">
  <div class="page-header"><div><h1>配置采集中心</h1><p>采集并比较 H3C 运行配置和保存配置</p></div>
    <div class="heading-actions"><el-input v-model="search" placeholder="设备名称或管理地址" @keyup.enter="load()"/><el-select v-model="kind" :disabled="busy" aria-label="设备类型" @change="load()"><el-option label="交换机" value="switch"/><el-option label="无线控制器" value="ac"/><el-option v-if="saveForceAvailable&&!retiredHistoryMode" label="车载路由器 MR" value="mr"/></el-select><el-button :icon="Search" :disabled="busy" @click="load()">筛选</el-button><el-button :icon="Refresh" :disabled="busy" @click="load()">刷新</el-button><el-button data-testid="config-retired-history-toggle" :disabled="busy" @click="retiredHistoryMode=!retiredHistoryMode;load()">{{retiredHistoryMode?'在用设备':'退役设备历史'}}</el-button><router-link :to="{name:'tasks'}">任务中心</router-link></div>
  </div>
  <el-alert v-if="awaitingSite" :title="rebindNotice" type="info" :closable="false"/>
  <el-alert v-else-if="!available" title="当前局点尚未启用原生配置采集。请从“文件 → 启用配置采集中心”执行受控备份升级后重新打开局点。" type="info" :closable="false"/>
  <el-alert v-if="error" :title="error" type="error" :closable="false"/><el-alert v-if="message" :title="message" type="info" :closable="false"/>
  <div v-if="available" class="main-grid" :class="{ 'is-device-collapsed':devicePanelCollapsed }">
    <div class="content-card device-card" :class="{ 'is-collapsed':devicePanelCollapsed }">
      <div class="card-heading"><div><h2>{{retiredHistoryMode?'退役设备历史':'设备选择'}}</h2><p>{{retiredHistoryMode?'仅查看已有快照，可回放、比较和导出':'选择已登记的 H3C 设备及其管理地址'}}</p></div>
        <el-button link :aria-expanded="!devicePanelCollapsed" aria-controls="config-device-selection" @click="devicePanelCollapsed=!devicePanelCollapsed">{{devicePanelCollapsed?'展开设备选择':'收起设备选择'}}</el-button>
      </div>
      <div id="config-device-selection" v-show="!devicePanelCollapsed" class="device-selection-body">
      <div class="heading-actions">
        <el-select v-model="address" :disabled="busy || !selected" placeholder="管理地址" data-testid="config-address"><el-option v-for="a in addresses" :key="a.address_id" :value="String(a.address_id)" :label="`${a.role==='PRIMARY'?'主':'备'} ${a.address}`"/></el-select>
        <el-button v-if="selected?.addresses.has_more" data-testid="config-address-more" :disabled="busy || addressPageLoading"
          :loading="addressPageLoading" @click="loadMoreAddresses">加载更多管理地址</el-button>
        <el-button v-if="!retiredHistoryMode&&kind!=='mr'" data-testid="config-collect" type="primary" :loading="busy&&!saveForcePending" :disabled="!ready||busy" @click="collect">采集 running / saved</el-button>
        <el-button v-if="!retiredHistoryMode&&saveForceAvailable" data-testid="config-save-force" type="warning" :disabled="!target()||busy||groupBusy" :loading="saveForcePending" @click="saveDeviceConfiguration">保存设备配置</el-button>
      </div>
      <p v-if="addressPageError" role="status">{{addressPageError}}</p>
      <p v-if="saveForceResult" role="status" data-testid="config-save-force-result">
        {{saveForceStatus[saveForceResult.status]}}
        <span v-if="saveForceResult.taskId"> · Task {{saveForceResult.taskId}} · Session {{saveForceResult.sessionId}}</span>
        <span v-if="saveForceResult.drain==='DRAIN_PENDING'"> · 资源排空未确认</span>
        <span v-if="saveForceResult.rawReceiptSha256"> · Raw {{saveForceResult.rawReceiptSha256}}</span>
      </p>
      <NcDataTable v-loading="loading" :data="devices" :columns="retiredHistoryMode||kind==='mr'?historyDeviceColumns:tableColumns" table-id="config-devices" route-key="/config-collection" row-key="device_id" height="100%" @row-click="chooseDevice" @selection-change="groupSelection=retiredHistoryMode?[]:$event.filter((row:InventoryDevice)=>row.kind!=='mr')"/>
      <el-button v-if="cursor!==null" :disabled="loading||busy" @click="load(true)">加载更多设备</el-button>
      </div>
    </div>
    <div v-if="kind!=='mr'" class="content-card snapshot-card">
      <div class="card-heading"><div><h2>快照历史</h2><p>{{selected?.device.name||'请选择设备'}} · {{histories.length}} 次采集</p></div><div class="heading-actions"><el-select v-model="snapshotType" aria-label="配置快照类型" data-testid="config-snapshot-type"><el-option label="运行配置" value="running"/><el-option label="保存配置" value="saved"/></el-select><el-button data-testid="config-latest-diff" :disabled="!historyTarget()||busy||historyLoading" @click="compareLatest">{{t('config.history.latest_diff','最新差异')}}</el-button><el-button data-testid="config-export-selected-zip" :disabled="checkedSnapshots.length<2||checkedSnapshots.length>64||exporting||historyLoading" @click="exportSelectedSnapshots">导出所选 ZIP</el-button><el-button :disabled="!historyTarget()||busy||historyLoading" @click="loadHistory()">刷新历史</el-button></div></div>
      <div class="comparison-basket" aria-label="配置快照左右选择篮">
        <div class="snapshot-choice" data-testid="left-snapshot-choice"><span>左侧快照</span><strong>{{label(effectiveLeft)}}</strong><el-button v-if="!checkedSnapshots.length" link :disabled="!leftChoice" @click="leftChoice=undefined">清除</el-button></div>
        <div class="snapshot-choice" data-testid="right-snapshot-choice"><span>右侧快照</span><strong>{{label(effectiveRight)}}</strong><el-button v-if="!checkedSnapshots.length" link :disabled="!rightChoice" @click="rightChoice=undefined">清除</el-button></div>
        <el-button type="primary" :loading="comparing" :disabled="!canCompare" @click="compareSelected">比较左右快照</el-button>
      </div>
      <p v-if="checkedSnapshots.length" role="status" data-testid="config-checked-snapshots">{{checkedPair?t('config.history.checked_pair','已选择两条快照用于比较'):t('config.history.choose_two','请选择当前历史中的两条完整快照')}}<el-button link @click="clearHistorySelection">{{t('config.history.clear_selection','清空勾选')}}</el-button></p>
      <NcDataTable ref="historyTable" :data="histories" :columns="historyColumns" table-id="config-snapshots" route-key="/config-collection" row-key="task_id" height="100%" @selection-change="selectSnapshots">
        <template #cell-actions="{row}">
          <el-button link :disabled="!completeHistoryRow(row)" @click="chooseSnapshot(row,'left')">设为左侧</el-button><el-button link :disabled="!completeHistoryRow(row)" @click="chooseSnapshot(row,'right')">设为右侧</el-button><el-button link type="primary" :icon="View" :disabled="!downloadableHistory(row)" @click="view(row)">查看</el-button><el-button link :disabled="exporting||historyLoading||!downloadableHistory(row)" @click="exportHistory(row)">{{t('config.history.download_txt','下载 TXT')}}</el-button>
          <el-button link data-testid="config-history-raw-preview" :disabled="rawHistoryPending||historyLoading||!downloadableHistoryRaw(row)" @click="openHistoryRaw(row,'preview')">查看 Raw</el-button>
          <el-button link data-testid="config-history-raw-save" :disabled="rawHistoryPending||historyLoading||!downloadableHistoryRaw(row)" @click="openHistoryRaw(row,'save')">保存 Raw</el-button>
        </template>
      </NcDataTable>
      <el-button v-if="historyMore" data-testid="config-history-more" :disabled="busy||historyLoading" :loading="historyLoading" @click="loadHistory(true)">{{t('config.history.load_more','加载更早历史')}}</el-button>
      <p v-if="rawHistoryNotice" role="status">{{rawHistoryNotice}}</p>
    </div>
  </div>
  <div v-if="available&&batchAvailable&&kind!=='mr'&&!retiredHistoryMode" class="content-card" data-testid="config-batch">
    <div class="card-heading"><div><h2>批量只读配置采集</h2><p>逐项选择已登记设备地址，使用各地址本机已保存的凭据；全部预检通过才采集。</p></div>
      <div class="heading-actions"><el-select v-model="groupRole" aria-label="勾选设备管理地址角色"><el-option label="主管理地址" value="PRIMARY"/><el-option label="备用管理地址" value="BACKUP"/></el-select><el-button :disabled="!groupSelection.length||groupSelection.length>64||groupBusy" :loading="previewBusy" @click="addCheckedGroup">加入勾选设备（{{groupSelection.length}}）</el-button><el-button :disabled="!target()||mrSelected||groupBusy||groupTargets.length>=64" @click="addGroupTarget">将当前设备地址加入批次</el-button>
      <el-button type="primary" :disabled="!groupTargets.length||busy||groupBusy||previewBusy||!groupStatusVerified" :loading="groupPending" @click="startGroup">批量只读采集（{{groupTargets.length}}）</el-button>
      <el-button :disabled="groupBusy" @click="clearGroupTargets">清空范围</el-button>
      <el-button @click="refreshGroup()">刷新批次状态</el-button>
      <el-button type="warning" :disabled="!group?.batch_id||!['preflight','running'].includes(group.status)" @click="refreshGroup(group?.batch_id??undefined,true)">停止批次</el-button></div></div>
    <el-alert v-if="groupStatusError" :title="groupStatusError" type="warning" :closable="false"/>
    <div v-for="(item,index) in groupTargets" :key="item.device_id+':'+item.address_id">{{item.name}} · {{item.role==='PRIMARY'?'主':'备'}} {{item.address}} <el-button link :disabled="groupBusy" @click="removeGroupTarget(index)">移除</el-button></div>
    <el-alert v-if="group?.status==='drain_unconfirmed'" title="原采集资源尚未确认关闭，不能继续提交，请在任务中心核验。" type="warning" :closable="false"/>
    <div v-for="item in group?.items??[]" :key="item.device_id+':'+item.address_id">{{item.role==='PRIMARY'?'主':'备'}} {{item.address}} · {{batchStateLabel[item.state]}} · Task {{item.task_id||'—'}} · Session {{item.session_id||'—'}} · Facts {{item.fact_count??'—'}} · Raw receipt {{item.raw_receipt_sha256||'—'}}
      <el-button v-if="item.state==='observed'&&item.task_id" link type="primary" :icon="View" @click="viewBatchSnapshot(item)">{{t('config.batch.view_snapshot','查看本次快照')}}</el-button>
      <el-button v-else-if="item.task_id&&item.session_id" link type="primary" @click="viewBatchTask(item)">查看任务证据</el-button>
      <el-button v-if="item.task_id&&item.session_id&&item.raw_receipt_sha256" link :loading="batchRawSaving===item.task_id"
        :disabled="!!batchRawSaving" @click="saveBatchRaw(item)">保存 Raw</el-button>
    </div>
    <p v-if="batchRawNotice" role="status">{{batchRawNotice}}</p>
    <el-alert v-if="batchTaskError" :title="batchTaskError" type="warning" :closable="false"/>
    <div v-if="batchTaskEvidence" data-testid="config-batch-task-evidence">任务 {{batchTaskEvidence.task_id}} · Session {{batchTaskEvidence.session_id}} · {{batchTaskEvidence.state}} · {{batchTaskEvidence.outcome||'—'}} · Facts {{batchTaskEvidence.fact_count??'—'}}</div>
  </div>
  <section v-if="rawHistoryPreview" class="content-card">
    <div class="card-heading">
      <h2>配置快照 Raw · Task {{rawHistoryPreview.taskId}}</h2>
      <el-button @click="rawHistoryPreview=undefined">关闭</el-button>
    </div>
    <p v-if="rawHistoryPreview.truncated">预览已截断。保存 Raw 可获取完整文件。</p>
    <pre class="code-panel raw-panel" data-testid="config-history-raw-text">{{rawHistoryPreview.text}}</pre>
  </section>
  <div v-if="content||crossModel" class="content-card result-card">
    <div class="card-heading"><div><h2>配置结果</h2><p v-if="content" data-testid="config-result-source">{{t('config.snapshot.source_device','设备 ID')}} {{content.device_id}} · {{t('config.snapshot.source_address','地址 ID')}} {{content.address_id}} · Task {{content.task_id}}</p><p v-else>已核验的原始配置快照</p></div><div class="heading-actions">
      <template v-if="content"><el-button @click="resultKind='running'">运行配置</el-button><el-button @click="resultKind='saved'">保存配置</el-button><el-button :disabled="!model" @click="resultKind='compare'">对比差异</el-button></template><el-button :loading="exporting" @click="exportDisplayed('txt')">导出 TXT</el-button><el-button :loading="exporting" @click="exportDisplayed('json')">导出 JSON</el-button><el-button @click="content=undefined;crossModel=undefined">清空</el-button>
    </div></div>
    <el-alert v-if="content&&!model" title="配置过大：正文可独立查看，暂不生成差异明细。" type="info" :closable="false"/>
    <ConfigDiffViewer v-if="crossModel" :model="crossModel"/>
    <ConfigDiffViewer v-else-if="resultKind==='compare'&&model" :model="model"/>
    <pre v-else-if="content" class="code-panel">{{resultKind==='saved'?content.saved:content.running}}</pre>
  </div>
</section>
</template>
<style scoped>
.config-collection{display:flex;width:100%;height:100%;min-width:0;min-height:0;flex-direction:column;gap:12px;padding:12px;overflow:auto}
.page-header,.card-heading,.heading-actions{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.page-header h1,.card-heading h2{margin:0}.page-header p,.card-heading p{margin:4px 0;color:var(--el-text-color-secondary)}
.main-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;flex:1;min-height:420px}
.content-card{border:1px solid var(--el-border-color);border-radius:6px;padding:12px;display:flex;flex-direction:column;gap:10px;min-width:0;min-height:0}
.device-card,.snapshot-card{min-height:350px}.device-card.is-collapsed{min-height:0}.device-selection-body{display:flex;min-height:0;flex:1;flex-direction:column}.device-selection-body>.nc-data-table{min-height:0;flex:1}.result-card{min-height:320px}.code-panel{max-height:520px;overflow:auto;white-space:pre-wrap;margin:0;background:var(--el-fill-color-light);padding:12px}
.raw-panel{overflow-wrap:anywhere}
.heading-actions .el-input,.heading-actions .el-select{width:180px}
.comparison-basket{display:grid;grid-template-columns:1fr 1fr auto;gap:8px;align-items:center}.snapshot-choice{display:flex;min-width:0;flex-direction:column;border:1px solid var(--el-border-color-light);padding:8px}.snapshot-choice strong{overflow:hidden;text-overflow:ellipsis}.snapshot-choice span{color:var(--el-text-color-secondary)}
@media(max-width:1200px){.main-grid{grid-template-columns:1fr;min-height:0}.main-grid.is-device-collapsed{flex:0 0 auto}}
</style>
