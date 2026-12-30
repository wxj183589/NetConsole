<script setup lang="ts">
import { computed,onBeforeUnmount,onMounted,ref,watch } from 'vue'
import { getRuntimeConfig,getPlatformRuntimeStatus,onPlatformRuntimeStatusChanged,downloadBackendResource } from '../../platform/runtime'
import { activeSiteContext,siteContextState } from '../../stores/siteContext'
import { getIntegerInventoryDetail,listIntegerInventory,type InventoryDevice,type InventoryDetail } from '../../api/v2DeviceInventory'
import { getV2PersistedTaskRawEvidence } from '../../api/v2CollectionHistory'
import { decodeV2HistoryRawText } from '../../api/v2HistoryRawText'
import {isMrRadioCycle,listOnlineMrSessionHistory,readMeshCycle,readOnlineMrGroup,readOnlineMrSession,startMeshCycle,stopMeshCycle,
  type MeshCycleOperation,type MeshCycleState,type MeshCycleFailure,type OnlineMrSessionHistoryPage,
  type OnlineMrGroup,type OnlineMrGroupRef,type OnlineMrSessionPage,type OnlineMrSessionRound,
  type OnlineMrSessionSummary} from '../../api/v2MeshCycle'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import type { V2MeshBatchTarget } from '../../../../desktop_electron/src/shared/bridge'
import type { ExactMeshResultTarget, MrHistoryTarget } from '../../api/v2NativeMrHistory'
import NativeMeshLatestObservation from './NativeMeshLatestObservation.vue'
import GroundNativeMrHistory from '../../components/ground-unattended/GroundNativeMrHistory.vue'
import V2CollectionHistoryPanel from '../devices/V2CollectionHistoryPanel.vue'
import { validWmeshWindow } from './nativeWmeshHistory'
const operation=ref<MeshCycleOperation>('mr-mesh-link')
const radioScoped=computed(()=>isMrRadioCycle(operation.value))
const radioHistoryOperation=computed(()=>operation.value==='mr-radio-statistics'?'MR_RADIO_STATISTICS':'MR_CHANNEL_BUSY')
const query=ref(''),devices=ref<InventoryDevice[]>([]),cursor=ref<IntegerWireId|null>(null)
const detail=ref<InventoryDetail>(),deviceId=ref(''),addressId=ref(''),period=ref(30),radio=ref<1|2|3>()
const cycle=ref<MeshCycleState>(),histories=ref<ExactMeshResultTarget[]>([]),basket=ref<V2MeshBatchTarget[]>([])
const historyMember=ref<{cycleId:string;target:V2MeshBatchTarget}>(),historyRange=ref<[Date,Date]|null>(null),appliedHistory=ref<MrHistoryTarget>()
const stopUncertain=ref<string|null>(null)
const onlineSessionId=ref(''),onlineSession=ref<OnlineMrSessionPage>(),sessionEvidence=ref<ExactMeshResultTarget>()
const onlineGroup=ref<OnlineMrGroup>()
const sessionLoading=ref(false),sessionError=ref(''),failedRoundSaving=ref(false),failedRoundSaveNotice=ref('')
const failedRoundPreviewLimit=64*1024
const failedRoundPreview=ref<{
  round:OnlineMrSessionRound
  state:'loading'|'error'|'ready'
  verified?:{text:string;truncated:boolean}
}>()
const sessionHistory=ref<OnlineMrSessionHistoryPage>(),sessionHistoryLoading=ref(false),sessionHistoryError=ref('')
const sessionDate=(ns:string)=>new Date(Number(BigInt(ns)/1_000_000n)).toLocaleString()
const busy=ref(false),catalogLoading=ref(false),error=ref('')
const supported=()=>getRuntimeConfig().v2RuntimeCollectionOperations??[]
const kind=()=>operation.value==='ac-mesh-link'?'ac':'mr'
const scope=()=>{
  const runtime=getRuntimeConfig(),binding=runtime.integerPersistentReadOnly
  if(getPlatformRuntimeStatus().state!=='ready'||runtime.v2MeshCycle!==true||!binding||!supported().includes(operation.value)||siteContextState.value!=='ready'||
    activeSiteContext.value?.siteId!==binding.siteId||activeSiteContext.value.revision!==binding.launchId)return
  return binding
}
const available=ref(false),statusVerified=ref(false),locked=computed(()=>busy.value||cycle.value?.active===true||cycle.value?.state==='drain_unconfirmed')
const address=computed(()=>detail.value?.addresses.items.find(row=>String(row.address_id)===addressId.value))
const selected=computed(()=>devices.value.find(row=>String(row.device_id)===deviceId.value))
const canStart=computed(()=>available.value&&statusVerified.value&&!locked.value&&!!cycle.value&&
  (radioScoped.value?!!radio.value&&!!address.value&&!!selected.value:basket.value.length>0||!!address.value&&!!selected.value)&&
  Number.isInteger(period.value)&&period.value>=5&&period.value<=3600)
const states:Record<MeshCycleState['state'],string>={idle:'未启动',starting:'准备中',preparing:'核对身份及创建任务',running:'实际调度/采集',waiting:'等待下一周期',stopping:'停止并排空',stopped:'已停止',failed:'启动失败或未完成',partial:'部分完成，请检查已保存结果',drain_unconfirmed:'排空未确认',round_limit:'达到本次运行累计轮数上限'}
const sessionStates:Record<OnlineMrSessionPage['state'],string>={RUNNING:'采集中',INTERRUPTED:'因运行中断，排空未确认',
  STOPPED:'已停止',PARTIAL:'部分完成',FAILED:'失败',DRAIN_UNCONFIRMED:'排空未确认',ROUND_LIMIT:'达到轮数上限'}
const failureLabels:Record<MeshCycleFailure,string>={WORKER_START_FAILED:'周期工作线程未能启动',TARGET_OR_CREDENTIAL_CHANGED:'所选管理地址或本机 SSH 凭据已变化，请重新核对配置',TASK_PREPARATION_FAILED:'本轮任务准备失败，请核对当前采集资源',CREDENTIAL_DELIVERY_FAILED:'本轮 SSH 凭据未能交给采集任务，请核对配置',COLLECTION_OR_TERMINAL_CHECK_FAILED:'本轮采集或终态核验失败，请检查任务中心',ROUND_NOT_OBSERVED:'本轮未形成已解析观测，请检查保留的原始回显',DRAIN_UNCONFIRMED:'资源排空尚未确认，请再次检查停止状态',DRAIN_RECOVERED:'先前未确认的资源排空已核证，请核对保留的任务结果',ROUND_LIMIT:'达到周期执行上限，可重新启动'}
const pollWarning='周期采集状态未确认，请核对任务中心；不会自动重试启动'
const stopWarning='停止未确认，请再次检查；没有标记已排空'
const historyIso=(index:0|1)=>{const date=historyRange.value?.[index];return date instanceof Date&&Number.isFinite(date.getTime())?date.toISOString():''}
const validHistoryRange=computed(()=>validWmeshWindow(historyIso(0),historyIso(1)))
function historyPreset(hours:number){const end=new Date();historyRange.value=[new Date(end.getTime()-hours*3600000),end]}
function selectHistory(target:V2MeshBatchTarget){
  if(!cycle.value?.cycle_id||!statusVerified.value)return
  appliedHistory.value=undefined;historyMember.value={cycleId:cycle.value.cycle_id,target:{...target}};historyPreset(1)
}
function queryHistory(){
  const binding=scope(),member=historyMember.value
  if(!binding||!member||!validHistoryRange.value||!statusVerified.value||cycle.value?.cycle_id!==member.cycleId)return
  const t=member.target
  appliedHistory.value={...binding,deviceId:t.device_id,addressId:t.address_id,role:t.role,from:historyIso(0),before:historyIso(1)}
}
function closeHistory(){historyMember.value=undefined;historyRange.value=null;appliedHistory.value=undefined}
watch(historyRange,()=>{appliedHistory.value=undefined},{deep:true})
function confirmCycleState(state:MeshCycleState){
  if(historyMember.value&&historyMember.value.cycleId!==state.cycle_id)closeHistory()
  if(stopUncertain.value===state.cycle_id&&!state.active&&state.state!=='drain_unconfirmed')stopUncertain.value=null
}
let generation=0,request:AbortController|undefined,detailRequest:AbortController|undefined,pollRequest:AbortController|undefined,stopRequest:AbortController|undefined,timer:ReturnType<typeof setTimeout>|undefined
let sessionRequest:AbortController|undefined,sessionHistoryRequest:AbortController|undefined
let failedRoundPreviewRequest:AbortController|undefined
let removeStatus:(()=>void)|undefined,disposed=false
function clearFailedRoundPreview(){
  failedRoundPreviewRequest?.abort()
  failedRoundPreviewRequest=undefined
  failedRoundPreview.value=undefined
}
watch(onlineSession,clearFailedRoundPreview,{flush:'sync'})
function clear(){
  generation++;request?.abort();detailRequest?.abort();cancelPoll();stopRequest?.abort();stopRequest=undefined
  devices.value=[];cursor.value=null;detail.value=undefined;deviceId.value='';addressId.value='';cycle.value=undefined;histories.value=[];basket.value=[]
  closeHistory();stopUncertain.value=null;radio.value=undefined
  sessionRequest?.abort();sessionRequest=undefined;onlineSessionId.value='';onlineSession.value=undefined;onlineGroup.value=undefined
  sessionEvidence.value=undefined;sessionError.value='';sessionLoading.value=false;failedRoundSaveNotice.value=''
  sessionHistoryRequest?.abort();sessionHistoryRequest=undefined;sessionHistory.value=undefined
  sessionHistoryLoading.value=false;sessionHistoryError.value=''
  busy.value=false;catalogLoading.value=false;error.value='';available.value=false;statusVerified.value=false
}
async function loadSessionHistory(beforeId:string|null=null){
  const binding=scope(),epoch=generation
  if(!binding||operation.value!=='mr-mesh-link'||sessionHistoryLoading.value)return
  const call=sessionHistoryRequest=new AbortController()
  sessionHistoryLoading.value=true;sessionHistoryError.value=''
  try{
    const page=await listOnlineMrSessionHistory(binding,beforeId,call.signal)
    if(epoch===generation&&sessionHistoryRequest===call&&!call.signal.aborted)sessionHistory.value=page
  }catch{
    if(epoch===generation&&sessionHistoryRequest===call&&!call.signal.aborted)sessionHistoryError.value='无法读取本局点的 MR 历史会话'
  }finally{
    if(sessionHistoryRequest===call){sessionHistoryRequest=undefined;sessionHistoryLoading.value=false}
  }
}
async function loadOnlineGroup(group:OnlineMrGroupRef){
  const binding=scope(),epoch=generation
  if(!binding||operation.value!=='mr-mesh-link'||sessionLoading.value)return
  onlineGroup.value=undefined;onlineSessionId.value='';onlineSession.value=undefined;sessionEvidence.value=undefined
  sessionError.value='';failedRoundSaveNotice.value=''
  const call=sessionRequest=new AbortController();sessionLoading.value=true
  try{
    const page=await readOnlineMrGroup(binding,group,call.signal)
    if(epoch===generation&&sessionRequest===call&&!call.signal.aborted)onlineGroup.value=page
  }catch{if(epoch===generation&&sessionRequest===call&&!call.signal.aborted)sessionError.value='无法读取原 MR 周期组'}
  finally{if(sessionRequest===call){sessionRequest=undefined;sessionLoading.value=false}}
}
async function loadOnlineSession(id=onlineSessionId.value.trim(),afterRound=0,expected?:OnlineMrSessionSummary){
  const binding=scope(),epoch=generation
  if(!binding||operation.value!=='mr-mesh-link'||!id||sessionLoading.value)return
  const previousPage=onlineSession.value
  const continuingPage=afterRound>0&&previousPage?.next_round===afterRound&&previousPage.online_session_id===id&&
    previousPage.site_id===binding.siteId&&previousPage.launch_id===binding.launchId
  if(!onlineGroup.value?.members.some(member=>member.online_session_id===id))onlineGroup.value=undefined
  onlineSessionId.value=id;sessionError.value=''
  if(!continuingPage){
    onlineSession.value=undefined;sessionEvidence.value=undefined;failedRoundSaveNotice.value=''
  }
  const call=sessionRequest=new AbortController();sessionLoading.value=true
  try{
    const page=await readOnlineMrSession(binding,id,afterRound,call.signal)
    if(expected&&(
      page.target.device_id!==expected.target.device_id||page.target.address_id!==expected.target.address_id||
      page.target.role!==expected.target.role||page.target.address!==expected.target.address||
      page.group?.origin_launch_id!==expected.group?.origin_launch_id||page.group?.cycle_id!==expected.group?.cycle_id||
      page.group?.position!==expected.group?.position))throw Error('MR 会话与所选周期组成员不一致')
    if(epoch===generation&&sessionRequest===call&&!call.signal.aborted){
      onlineSession.value=page;sessionEvidence.value=undefined;failedRoundSaveNotice.value=''
    }
  }catch{
    if(epoch===generation&&sessionRequest===call&&!call.signal.aborted){
      sessionError.value=continuingPage?'此页之后的 MR 轮次读取失败，请重试下一页。':'会话回查失败，请核对会话 ID 和当前局点'
    }
  }
  finally{if(sessionRequest===call){sessionRequest=undefined;sessionLoading.value=false}}
}
function selectSessionEvidence(round:OnlineMrSessionRound){
  const page=onlineSession.value
  if(!page||!round.confirmed||!round.raw_receipt_sha256||(round.outcome!=='OBSERVED'&&round.outcome!=='RAW_ONLY'))return
  clearFailedRoundPreview()
  const target=page.target
  sessionEvidence.value={siteId:page.site_id,launchId:page.launch_id,deviceId:target.device_id,addressId:target.address_id,
    address:target.address,role:target.role,operation:'MR_MESH_LINK',taskId:round.task_id,sessionId:round.session_id,
    receiptSha256:round.raw_receipt_sha256,outcome:round.outcome,factCount:round.fact_count}
}
function hasFailedRoundRaw(round:OnlineMrSessionRound):round is OnlineMrSessionRound&{raw_receipt_sha256:string}{
  return round.confirmed&&round.outcome==='FAILED'&&!!round.raw_receipt_sha256
}
async function readConfirmedFailedRound(round:OnlineMrSessionRound){
  const page=onlineSession.value,binding=scope()
  if(!page||!binding||!hasFailedRoundRaw(round)||!page.items.includes(round)||
    page.site_id!==binding.siteId||page.launch_id!==binding.launchId)return
  const previous=failedRoundPreview.value
  const verified=previous?.round===round?previous.verified:undefined
  clearFailedRoundPreview()
  sessionEvidence.value=undefined
  const pending=failedRoundPreviewRequest=new AbortController()
  const current=()=>{
    const active=scope()
    return failedRoundPreviewRequest===pending&&!pending.signal.aborted&&onlineSession.value===page&&
      active?.siteId===binding.siteId&&active.launchId===binding.launchId
  }
  failedRoundPreview.value={round,state:'loading',verified}
  try{
    const raw=await getV2PersistedTaskRawEvidence(binding,round.task_id,round.session_id,round.raw_receipt_sha256,pending.signal)
    if(!current())return
    const truncated=raw.length>failedRoundPreviewLimit
    const prefix=raw.subarray(0,failedRoundPreviewLimit)
    const lastNewline=truncated?prefix.lastIndexOf(10):-1
    const text=decodeV2HistoryRawText(lastNewline>0?prefix.subarray(0,lastNewline+1):prefix)
    failedRoundPreview.value={round,state:'ready',verified:{text,truncated}}
  }catch{if(current())failedRoundPreview.value={round,state:'error',verified}}
  finally{if(failedRoundPreviewRequest===pending)failedRoundPreviewRequest=undefined}
}
async function saveConfirmedFailedRound(round:OnlineMrSessionRound){
  const page=onlineSession.value,binding=scope(),epoch=generation
  if(!page||!binding||failedRoundSaving.value||!hasFailedRoundRaw(round)||
    !page.items.includes(round)||page.site_id!==binding.siteId||page.launch_id!==binding.launchId)return
  const isCurrent=()=>onlineSession.value===page&&epoch===generation
  failedRoundSaving.value=true;failedRoundSaveNotice.value=''
  try{
    const result=await downloadBackendResource({
      apiPath:`/api/v2/integer/tasks/history/${round.task_id}/raw`,
      query:{site_id:page.site_id,requested_launch_id:page.launch_id,session_id:round.session_id,receipt_sha256:round.raw_receipt_sha256},
      suggestedName:`NetConsole-V2-MR-Mesh-Link-${round.task_id}.raw`,filters:[{name:'原始命令响应',extensions:['raw']}],
    })
    if(isCurrent())failedRoundSaveNotice.value=result.status==='saved'?'失败轮次 Raw 已保存。':
      result.status==='cancelled'?'已取消保存。':'失败轮次 Raw 保存未确认，请核对证据。'
  }catch{if(isCurrent())failedRoundSaveNotice.value='失败轮次 Raw 保存未确认，请核对证据。'}
  finally{failedRoundSaving.value=false}
}
async function load(append=false){
  const binding=scope(),mode=operation.value,epoch=generation
  if(!binding)return
  request?.abort();const call=request=new AbortController();catalogLoading.value=true
  try{
    const page=await listIntegerInventory(binding.siteId,{search:query.value.trim(),organization:'',kind:kind()},{limit:100,signal:call.signal,...(append&&cursor.value!==null?{afterId:cursor.value}:{})})
    if(epoch!==generation||request!==call||mode!==operation.value)return
    if(String(page.site_id)!==binding.siteId||page.launch_id!==binding.launchId||page.items.some(row=>row.kind!==kind()))throw Error('scope')
    const rows=page.items.filter(row=>!row.retired)
    devices.value=append?[...devices.value,...rows]:rows
    cursor.value=page.has_more?page.next_cursor:null
    if(!append&&!locked.value){detail.value=undefined;deviceId.value='';addressId.value=''}
  }catch{if(!call.signal.aborted&&epoch===generation)error.value='登记设备读取失败'}
  finally{if(request===call)catalogLoading.value=false}
}
async function choose(value:string){
  const binding=scope(),epoch=generation
  if(!binding||locked.value)return
  detail.value=undefined;deviceId.value=value;addressId.value=''
  if(!selected.value)return
  detailRequest?.abort();const call=detailRequest=new AbortController();catalogLoading.value=true
  try{
    const found=await getIntegerInventoryDetail(binding.siteId,value,{signal:call.signal})
    if(epoch!==generation||detailRequest!==call)return
    if(String(found.site_id)!==binding.siteId||found.launch_id!==binding.launchId||String(found.device.device_id)!==value||found.device.kind!==kind()||found.device.retired)throw Error('scope')
    detail.value=found
    if(found.addresses.has_more||found.addresses.items.some(row=>!['PRIMARY','BACKUP'].includes(row.role)))throw Error('地址目录范围未确认')
    const first=found.addresses.items.length===1?found.addresses.items[0]:undefined
    addressId.value=first?String(first.address_id):''
  }catch{if(!call.signal.aborted&&epoch===generation)error.value='登记管理地址读取失败'}
  finally{if(detailRequest===call)catalogLoading.value=false}
}
function addTarget(){
  const t=address.value,d=selected.value
  if(!t||!d||locked.value||basket.value.length>=2||!['PRIMARY','BACKUP'].includes(t.role))return
  const target:V2MeshBatchTarget={device_id:String(d.device_id),address_id:String(t.address_id),address:t.address,role:t.role as 'PRIMARY'|'BACKUP'}
  if(basket.value.some(row=>row.device_id===target.device_id)){error.value='同一设备只可选择一个管理地址';return}
  basket.value=[...basket.value,target];error.value=''
}
function showLatest(binding:{siteId:string;launchId:string},state:MeshCycleState){
  if(radioScoped.value)return
  const next=(state.members??[state]).flatMap(row=>{
    const last=row.last,target=row.target
    if(!last||!target||(last.outcome!=='OBSERVED'&&last.outcome!=='RAW_ONLY')||!last.raw_receipt_sha256)return []
    const exact:ExactMeshResultTarget={...binding,deviceId:target.device_id,addressId:target.address_id,address:target.address,role:target.role,
      operation:operation.value==='ac-mesh-link'?'AC_MESH_LINK':'MR_MESH_LINK',taskId:last.task_id,sessionId:last.session_id,
      receiptSha256:last.raw_receipt_sha256,outcome:last.outcome,factCount:last.fact_count}
    return [exact]
  })
  if(JSON.stringify(next)!==JSON.stringify(histories.value))histories.value=next
}
function cancelPoll(){
  pollRequest?.abort();pollRequest=undefined
  if(timer)clearTimeout(timer);timer=undefined
}
async function poll(){
  const binding=scope(),epoch=generation,mode=operation.value
  if(!binding||pollRequest)return
  if(timer)clearTimeout(timer);timer=undefined
  const call=pollRequest=new AbortController()
  try{
    const state=await readMeshCycle(binding,mode,call.signal)
    if(epoch!==generation||pollRequest!==call||call.signal.aborted)return
    cycle.value=state;statusVerified.value=true
    if(error.value===pollWarning)error.value=''
    confirmCycleState(state);showLatest(binding,state)
  }catch{if(!call.signal.aborted&&epoch===generation){statusVerified.value=false;error.value=pollWarning}}
  finally{
    if(epoch===generation&&pollRequest===call&&!disposed){
      pollRequest=undefined;timer=setTimeout(()=>void poll(),cycle.value?.active||cycle.value?.state==='drain_unconfirmed'||busy.value?1500:10000)
    }
  }
}
async function start(){
  const binding=scope(),target=address.value,device=selected.value,epoch=generation,mode=operation.value
  if(!binding||!canStart.value)return
  const targets:V2MeshBatchTarget[]=basket.value.length?[...basket.value]:target&&device&&(target.role==='PRIMARY'||target.role==='BACKUP')?[{device_id:String(device.device_id),address_id:String(target.address_id),role:target.role,address:target.address}]:[]
  const periodSeconds=period.value,selectedRadio=radio.value
  if(!targets.length||isMrRadioCycle(mode)&&(targets.length!==1||!selectedRadio))return
  busy.value=true;error.value='';histories.value=[];closeHistory();cancelPoll()
  try{
    const result=isMrRadioCycle(mode)
      ?await startMeshCycle(binding,{operation:mode,target:{...targets[0],radio:selectedRadio!},periodSeconds})
      :await startMeshCycle(binding,{operation:mode,...(targets.length===1?{target:targets[0]}:{targets}),periodSeconds})
    if(epoch!==generation)return
    if(result.status!=='accepted'&&result.status!=='cancelled')error.value='启动未确认，请检查所选目标的本机 SSH 配置和当前资源'
  }catch{if(epoch===generation)error.value='启动未确认，请先核对状态'}
  finally{if(epoch===generation){busy.value=false;cancelPoll();void poll()}}
}
async function stop(){
  const binding=scope(),current=cycle.value,epoch=generation
  if(!binding||!current?.cycle_id||busy.value)return
  busy.value=true;cancelPoll();const signal=(stopRequest=new AbortController()).signal
  try{
    const result=await stopMeshCycle(binding,operation.value,current.cycle_id,signal)
    if(epoch===generation&&!signal.aborted){showLatest(binding,result);cycle.value=result;statusVerified.value=true;confirmCycleState(result)}
  }catch{if(epoch===generation)stopUncertain.value=current.cycle_id}
  finally{if(epoch===generation){busy.value=false;stopRequest=undefined;cancelPoll();void poll()}}
}
function initialize(){
  clear();available.value=!!scope()
  if(available.value){
    void load();void poll()
    if(operation.value==='mr-mesh-link')void loadSessionHistory()
  }
}
watch(operation,initialize)
watch([activeSiteContext,siteContextState],initialize)
onMounted(()=>{removeStatus=onPlatformRuntimeStatusChanged(initialize);initialize()})
onBeforeUnmount(()=>{disposed=true;clear();removeStatus?.()})
</script>
<template>
  <section class="mr-workspace">
    <header><h1>车载 MR / 地面 AC 周期采集</h1></header>
    <div class="toolbar">
      <el-select v-model="operation" :disabled="busy" aria-label="设备类别"><el-option label="车载 MR" value="mr-mesh-link"/><el-option label="MR Channel Busy" value="mr-channel-busy"/><el-option label="MR 射频统计" value="mr-radio-statistics"/><el-option label="地面 AC" value="ac-mesh-link"/></el-select>
      <el-input v-model="query" placeholder="搜索登记设备" :disabled="locked" @keyup.enter="load()"/>
      <el-button :disabled="locked||catalogLoading" @click="load()">查询</el-button>
      <el-button :disabled="locked||catalogLoading||cursor===null" @click="load(true)">下一页</el-button>
      <el-select :model-value="deviceId" aria-label="选择登记设备" :disabled="locked" @update:model-value="choose(String($event))"><el-option v-for="row in devices" :key="String(row.device_id)" :label="row.name" :value="String(row.device_id)"/></el-select>
      <el-select v-model="addressId" aria-label="选择管理地址" :disabled="locked"><el-option v-for="row in detail?.addresses.items||[]" :key="String(row.address_id)" :label="`${row.role==='PRIMARY'?'主管理':'备用'} ${row.address}`" :value="String(row.address_id)"/></el-select>
      <label v-if="radioScoped">Radio
        <select v-model.number="radio" :disabled="locked" :aria-label="operation==='mr-radio-statistics'?'周期 MR 射频统计 Radio':'周期 Channel Busy Radio'">
          <option :value="undefined" disabled>选择 Radio</option>
          <option v-for="value in [1,2,3]" :key="value" :value="value">Radio {{value}}</option>
        </select>
      </label>
      <el-button v-if="!radioScoped" :disabled="locked||!address||!selected||basket.length>=2" data-testid="mesh-cycle-add-target" @click="addTarget">加入周期目标</el-button>
      <label>轮次间隔（秒） <el-input-number v-model="period" :min="5" :max="3600" :step="5" :disabled="locked"/></label>
      <el-button type="primary" :disabled="!canStart" @click="start">启动周期采集</el-button>
      <el-button type="danger" :disabled="busy||!(cycle?.active||cycle?.state==='drain_unconfirmed')" @click="stop">停止并排空</el-button>
    </div>
    <div v-if="basket.length" class="status" data-testid="mesh-cycle-basket"><span>明确选择 {{basket.length}} 个不同设备；启动仅使用此清单（最多2个）。</span>
      <span v-for="target in basket" :key="target.device_id">{{target.address}} · {{target.role==='PRIMARY'?'主用':'备用'}}
        <el-button :disabled="locked" @click="basket=basket.filter(row=>row.device_id!==target.device_id)">移除</el-button></span>
    </div>
    <p v-if="!available">当前局点未开放此类别的正式周期采集。请检查局点和运行能力。</p>
    <p v-else>需先在设备对应管理地址的 SSH 配置中保存本机凭据。切换此类别或离开页面不会自动停止另一类别已启动的后台周期；请使用明确停止操作或任务中心。</p>
    <el-alert v-if="error" :title="error" type="warning" :closable="false"/>
    <el-alert v-if="stopUncertain" :title="stopWarning" type="warning" :closable="false"/>
    <section v-if="cycle" class="status"><strong>{{states[cycle.state]}}</strong>
      <el-button v-if="cycle.online_session_id" :disabled="sessionLoading||!statusVerified" data-testid="mesh-cycle-online-session"
        @click="loadOnlineSession(cycle.online_session_id)">回查 MR 会话 {{cycle.online_session_id}}</el-button>
      <el-button v-if="cycle.cycle_id&&cycle.members?.every(member=>member.online_session_id)" :disabled="sessionLoading||!statusVerified"
        data-testid="mesh-cycle-online-group" @click="loadOnlineGroup({origin_launch_id:cycle.launch_id,cycle_id:cycle.cycle_id})">回查 MR 周期组</el-button>
      <span v-if="cycle.target">{{cycle.target.address}} · {{cycle.target.role==='PRIMARY'?'主管理':'备用'}}<template v-if="cycle.target.radio"> · Radio {{cycle.target.radio}}</template></span>
      <span>已创建轮次 {{cycle.rounds_started}}，已核对终态 {{cycle.rounds_completed}}</span>
      <span v-if="cycle.failure_reason" role="alert" data-testid="mesh-cycle-failure">{{failureLabels[cycle.failure_reason]}}；最近终态仅表示已完成的轮次，不代表本轮成功。</span>
      <el-button v-if="cycle.target" :disabled="!statusVerified" data-testid="mesh-cycle-history-target" @click="selectHistory(cycle.target)">查看此管理地址历史</el-button>
      <span v-if="cycle.last">最近终态 {{cycle.last.outcome}} · Facts {{cycle.last.fact_count??'未确认'}} · {{cycle.last.raw_receipt_sha256?'Raw 回执已核证':'无 Raw 回执证据'}}</span>
    </section>
    <section v-if="operation==='mr-mesh-link'&&available" class="session-readback" data-testid="online-mr-session-readback">
      <div class="toolbar">
        <h2>MR 历史会话</h2>
        <el-button :disabled="sessionHistoryLoading" data-testid="online-mr-session-history-refresh" @click="loadSessionHistory()">刷新</el-button>
        <span v-if="sessionHistoryLoading" role="status">正在读取历史会话</span>
      </div>
      <el-alert v-if="sessionHistoryError" :title="sessionHistoryError" type="warning" :closable="false"/>
      <template v-if="sessionHistory">
        <div v-if="sessionHistory.items.length" class="session-history-items">
          <div v-for="session in sessionHistory.items" :key="session.online_session_id" class="status" data-testid="online-mr-session-history-item">
            <span>{{sessionDate(session.created_at_ns)}} · {{session.target.address}} · {{session.target.role==='PRIMARY'?'主管理':'备用'}} · {{sessionStates[session.state]}}</span>
            <el-button v-if="session.group" :disabled="sessionLoading" data-testid="online-mr-session-history-group"
              @click="loadOnlineGroup(session.group)">查看周期组</el-button>
            <el-button :disabled="sessionLoading" data-testid="online-mr-session-history-open"
              @click="loadOnlineSession(session.online_session_id,0,session)">查看轮次</el-button>
          </div>
        </div>
        <p v-if="!sessionHistory.items.length" role="status">本局点暂无已保存的 MR 历史会话。</p>
        <el-button v-if="sessionHistory.next_session_id!==null" :disabled="sessionHistoryLoading" data-testid="online-mr-session-history-next"
          @click="loadSessionHistory(sessionHistory.next_session_id)">更早会话</el-button>
      </template>
      <div class="toolbar">
        <el-input v-model="onlineSessionId" aria-label="在线 MR 会话 ID" placeholder="在线 MR 会话 ID" maxlength="19" inputmode="numeric"
          :disabled="sessionLoading" @keyup.enter="loadOnlineSession()"/>
        <el-button :disabled="sessionLoading||!onlineSessionId.trim()" data-testid="online-mr-session-query" @click="loadOnlineSession()">只读回查</el-button>
        <span v-if="sessionLoading" role="status">正在回查 MR 会话</span>
      </div>
      <el-alert v-if="sessionError" :title="sessionError" type="warning" :closable="false"/>
      <div v-if="onlineGroup" class="session-history-items" data-testid="online-mr-session-group">
        <div v-for="member in onlineGroup.members" :key="member.online_session_id" class="status">
          <span>{{member.target.address}} · {{member.target.role==='PRIMARY'?'主管理':'备用'}} · {{sessionStates[member.state]}}</span>
          <el-button :disabled="sessionLoading" data-testid="online-mr-session-group-member"
            @click="loadOnlineSession(member.online_session_id,0,member)">查看轮次</el-button>
        </div>
      </div>
      <template v-if="onlineSession">
        <p>MR 会话 {{onlineSession.online_session_id}} · {{onlineSession.target.address}} · {{sessionStates[onlineSession.state]}}</p>
        <div v-for="round in onlineSession.items" :key="round.round_number" class="status" data-testid="online-mr-session-round">
          <span>第 {{round.round_number}} 轮 · 任务 {{round.task_id}} · 采集会话 {{round.session_id}}</span>
          <span>{{round.outcome??round.state}} · {{round.confirmed?'已核对终态':'终态未核对'}}</span>
          <el-button v-if="round.confirmed&&(round.outcome==='OBSERVED'||round.outcome==='RAW_ONLY')&&round.raw_receipt_sha256"
            data-testid="online-mr-session-round-evidence" @click="selectSessionEvidence(round)">查看该轮证据</el-button>
          <template v-if="hasFailedRoundRaw(round)">
            <el-button :disabled="failedRoundPreview?.round===round&&failedRoundPreview.state==='loading'"
              data-testid="online-mr-session-round-read-raw" @click="readConfirmedFailedRound(round)">读取原始回显</el-button>
            <el-button :disabled="failedRoundSaving" data-testid="online-mr-session-round-raw"
              @click="saveConfirmedFailedRound(round)">{{failedRoundSaving?'保存中…':'保存失败轮次 Raw'}}</el-button>
          </template>
          <div v-if="failedRoundPreview?.round===round" class="failed-round-raw">
            <p v-if="failedRoundPreview.state==='loading'" role="status">正在核对原始回显</p>
            <p v-else-if="failedRoundPreview.state==='error'" role="alert">{{failedRoundPreview.verified
              ? '本次读取失败，仍显示上次已核验的原始回显。请重试。'
              : '原始回显核证失败，请重试。'}}</p>
            <template v-if="failedRoundPreview.verified">
              <p v-if="failedRoundPreview.verified.truncated">仅显示前 64 KiB 内的回显，可保存完整 Raw。</p>
              <pre data-testid="online-mr-failed-raw-preview">{{failedRoundPreview.verified.text}}</pre>
            </template>
          </div>
        </div>
        <p v-if="failedRoundSaveNotice" role="status">{{failedRoundSaveNotice}}</p>
        <p v-if="!onlineSession.items.length" role="status">此页没有已登记轮次。</p>
        <el-button v-if="onlineSession.next_round!==null" :disabled="sessionLoading" data-testid="online-mr-session-next"
          @click="loadOnlineSession(onlineSession.online_session_id,onlineSession.next_round,onlineSession)">下一页</el-button>
      </template>
      <NativeMeshLatestObservation v-if="sessionEvidence" operation="MR_MESH_LINK" :exact="sessionEvidence" historical/>
    </section>
    <section v-for="member in cycle?.members||[]" :key="member.target?.device_id" class="status" data-testid="mesh-cycle-member">
      <strong>{{member.target?.address}} · {{member.target?.role==='BACKUP'?'备用':'主用'}} · {{states[member.state]}}</strong>
      <span>已创建 {{member.rounds_started}} 轮 · 已核对 {{member.rounds_completed}} 轮</span>
      <span v-if="member.failure_reason" role="alert">{{failureLabels[member.failure_reason]}}</span>
      <el-button v-if="member.target" :disabled="!statusVerified" data-testid="mesh-cycle-history-target" @click="selectHistory(member.target)">查看此管理地址历史</el-button>
      <span v-if="member.last">最近终态 {{member.last.outcome}} · Facts {{member.last.fact_count??'未确认'}} · {{member.last.raw_receipt_sha256?'Raw 回执已核证':'无 Raw 回执证据'}}</span>
    </section>
    <section v-if="historyMember" class="status" data-testid="mesh-cycle-history-range">
      <strong>本机历史 · {{historyMember.target.address}} · {{historyMember.target.role==='PRIMARY'?'主管理':'备用'}}</strong>
      <el-date-picker v-model="historyRange" type="datetimerange" aria-label="历史接收时间范围" range-separator="至" start-placeholder="开始时间" end-placeholder="结束时间"/>
      <el-button @click="historyPreset(1)">最近1小时</el-button><el-button @click="historyPreset(6)">最近6小时</el-button><el-button @click="historyPreset(24)">最近24小时</el-button>
      <el-button :disabled="!statusVerified||!validHistoryRange" data-testid="mesh-cycle-history-query" @click="queryHistory">查询已核证历史</el-button>
      <el-button @click="closeHistory">关闭历史</el-button>
      <p v-if="!validHistoryRange" role="alert">请选择24小时以内的有效接收时间范围。</p>
    </section>
    <V2CollectionHistoryPanel v-if="appliedHistory&&radioScoped" :operation="radioHistoryOperation"
      :site-id="appliedHistory.siteId" :launch-id="appliedHistory.launchId" :device-id="appliedHistory.deviceId"
      :address-id="appliedHistory.addressId" :address-role="appliedHistory.role"
      :fixed-window="{from:appliedHistory.from,before:appliedHistory.before}" auto-load/>
    <GroundNativeMrHistory v-else-if="appliedHistory" :target="appliedHistory" :focused="null" :ac="operation==='ac-mesh-link'"/>
    <NativeMeshLatestObservation v-for="history in histories" :key="history.deviceId" :operation="history.operation" :exact="history"/>
  </section>
</template>
<style scoped>
.mr-workspace{padding:16px;display:flex;flex-direction:column;gap:12px}.toolbar,.status{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.toolbar .el-select,.toolbar .el-input{width:210px}.status{padding:10px;border:1px solid var(--el-border-color-light)}header p{color:var(--nc-text-secondary)}
.session-readback{display:flex;flex-direction:column;align-items:flex-start;gap:8px}.session-readback h2,.session-readback p{margin:0}
.session-history-items{width:100%;max-block-size:min(42vh,18rem);overflow:auto}
.failed-round-raw{flex-basis:100%;min-width:0}.failed-round-raw pre{margin:0;max-block-size:16rem;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere}
</style>
