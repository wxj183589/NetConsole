<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { apiRequest } from '../../api/client'
import { cancelIntegerFiniteTask, getIntegerUnattendedTasks, type IntegerUnattendedTasks } from '../../api/v2IntegerUnattended'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { getPlatformAdapter, getRuntimeConfig, getPlatformRuntimeStatus, onPlatformRuntimeStatusChanged, resolveApiUrl, downloadBackendResource } from '../../platform/runtime'
import { canRequestV2NativeCollection, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import NcDataTable from '../../components/table/NcDataTable.vue'
import { validWmeshWindow, wmeshReceivedUtc } from './nativeWmeshHistory'

const emit=defineEmits<{fence:[value:boolean]}>()
const props=defineProps<{target?:{deviceId:string;addressId:string;name:string;address:string;role:string}; blocked?:boolean;historyOnly?:boolean;fixedWindow?:{from:string;before:string}}>()
type WireId=number|string
interface Row {ordinal:number;peer_name:string;peer_mac:string;reported_role:string;reported_reason:string;in_rssi:number;out_rssi:number;reported_switched_at:string;reported_active_time:string;event_at_ns:null;ap_device_id:null;ap_identity_state:'UNKNOWN'}
interface Command {site_id?:WireId;device_id?:WireId;address_id?:WireId;observed_address?:string;terminal_at_ns?:string;task_id:WireId;session_id:WireId;received_ns:string;observation_semantics:'DEVICE_REPORTED_SWITCH_HISTORY'|'RAW_ONLY_UNPARSED';historical_role:string;origin:'NATIVE_CAPTURE'|'MACHINE_RETURN';source_id:WireId;generation_id:WireId;raw_receipt_sha256:string;raw_sha256:string;observations:Row[]}
interface Page {from_ns?:string;before_ns?:string;site_id:WireId;launch_id:string;device_id:WireId;address_id:WireId;role:string;operation:'MR_MESH_SWITCH_HISTORY';evidence:string;items:Command[];has_more:boolean;next_cursor:{received_ns:string;task_id:WireId}|null}
const operation='mr-mesh-switch-history' as const
const revision=ref(0), rows=ref<Array<Row&{received_time:string;record_key:string;source_label:string}>>([]), hours=ref(24)
const origin=ref<"NATIVE_CAPTURE"|"MACHINE_RETURN"|"NATIVE_RAW_ONLY">("NATIVE_CAPTURE")
const loading=ref(false), busy=ref(false), stopping=ref(false), unconfirmed=ref(false), message=ref('')
const currentTask=ref<IntegerUnattendedTasks['other_runs'][number]['tasks'][number]>()
const taskReady=ref(false),taskLoading=ref(false),taskError=ref(''),ownerOccupied=ref(false)
let taskRequest:AbortController|undefined,stopRequest:AbortController|undefined
const terminal=(state:string)=>['COMPLETED','RAW_ONLY','FAILED','CANCELLED'].includes(state)
const currentActive=computed(()=>!!currentTask.value&&(!terminal(currentTask.value.state)||currentTask.value.individual_cancel_available===true))
watch([busy,unconfirmed,currentActive],()=>emit('fence',busy.value||unconfirmed.value||currentActive.value))
const pageNumber=ref(0),starts=ref<(Page['next_cursor'])[]>([null])
const more=ref(false), commands=ref<Command[]>([]), rawPreview=ref(""), rawLoading=ref(false)
const savingRaw=ref(false),saveNotice=ref('')
let rawRequest:AbortController|undefined
let range:{start:string;end:string}|undefined, cursor:Page['next_cursor']=null, request:AbortController|undefined, generation=0
const binding=computed(()=>{
  void revision.value
  const scope=getRuntimeConfig().integerPersistentReadOnly,site=activeSiteContext.value,target=props.target
  if(props.historyOnly&&(!props.fixedWindow||!validWmeshWindow(props.fixedWindow.from,props.fixedWindow.before)))return
  if(getPlatformRuntimeStatus().state!=='ready'||siteContextState.value!=='ready'||!scope||!target||site?.siteId!==scope.siteId||site.revision!==scope.launchId||!['PRIMARY','BACKUP'].includes(target.role))return
  return {...scope,...target}
})
const capable=computed(()=>{void revision.value;return getRuntimeConfig().v2RuntimeCollectionOperations?.includes(operation)===true})
const key=computed(()=>{const scope=binding.value;return scope?[scope.siteId,scope.launchId,scope.deviceId,scope.addressId,scope.role,props.historyOnly?props.fixedWindow?.from:'',props.historyOnly?props.fixedWindow?.before:''].join('/'):''})
const canCollect=computed(()=>{const s=binding.value;return !props.historyOnly&&!!s&&capable.value&&origin.value==="NATIVE_CAPTURE"&&!props.blocked&&!busy.value&&!stopping.value&&!unconfirmed.value&&taskReady.value&&!taskLoading.value&&!ownerOccupied.value&&canRequestV2NativeCollection(operation,s.deviceId,s.addressId)})
const validId=(id:unknown)=>typeof id==='string'?/^[1-9][0-9]{0,18}$/.test(id)&&BigInt(id)<=9223372036854775807n:typeof id==='number'&&Number.isSafeInteger(id)&&id>0
const validRow=(row:Row)=>row&&Number.isSafeInteger(row.ordinal)&&row.ordinal>0&&['peer_name','peer_mac','reported_role','reported_reason','reported_switched_at','reported_active_time'].every(k=>typeof row[k as keyof Row]==='string')
 &&Number.isSafeInteger(row.in_rssi)&&Number.isSafeInteger(row.out_rssi)&&row.event_at_ns===null&&row.ap_device_id===null&&row.ap_identity_state==='UNKNOWN'
async function history(direction:'first'|'next'|'previous'='first'){
  const s=binding.value;if(!s||!capable.value||loading.value||direction==='next'&&!cursor||direction==='previous'&&pageNumber.value===0)return
  const scopeKey=key.value,g=++generation,selectedOrigin=origin.value
  if(props.historyOnly&&selectedOrigin==='MACHINE_RETURN')return
  request?.abort();request=new AbortController();loading.value=true;message.value='';saveNotice.value=''
  rawRequest?.abort();rawPreview.value="";rawLoading.value=false
  if(direction==='first'){
    const end=props.historyOnly?BigInt(Date.parse(props.fixedWindow!.before))*1_000_000n:BigInt(Date.now()+1)*1_000_000n
    const start=props.historyOnly?BigInt(Date.parse(props.fixedWindow!.from))*1_000_000n:end-BigInt(hours.value)*3600n*1_000_000_000n
    range={start:String(start),end:String(end)};cursor=null;rows.value=[];commands.value=[];more.value=false;pageNumber.value=0;starts.value=[null]
  }
  const nextPage=direction==='next'?pageNumber.value+1:direction==='previous'?pageNumber.value-1:0
  const after=direction==='next'?cursor:direction==='previous'?starts.value[nextPage]:null
  try{
    const params=new URLSearchParams({site_id:s.siteId,requested_launch_id:s.launchId,device_id:s.deviceId,address_id:s.addressId,role:s.role,from_ns:range!.start,before_ns:range!.end,limit:'4'})
    if(after){params.set('after_ns',after.received_ns);params.set('after_task_id',String(after.task_id))}
    if(selectedOrigin==='MACHINE_RETURN')params.delete('limit')
    if(selectedOrigin==='NATIVE_RAW_ONLY')params.set('outcome','RAW_ONLY')
    const endpoint=selectedOrigin==='MACHINE_RETURN'?'mr-mesh-switch-history-return/observations':'mr-mesh-switch-history'
    const page=await apiRequest<Page>('/api/v2/integer/history-index/'+endpoint+'?'+params,{signal:request.signal,coalesce:false})
    if(g!==generation||key.value!==scopeKey||origin.value!==selectedOrigin)return
    if(String(page.site_id)!==s.siteId||page.launch_id!==s.launchId||String(page.device_id)!==s.deviceId||String(page.address_id)!==s.addressId||page.role!==s.role||page.operation!=='MR_MESH_SWITCH_HISTORY'||page.evidence!==(selectedOrigin==='MACHINE_RETURN'?'MACHINE_RETURN_TASKS_RAW_FACTS_RECONCILED':selectedOrigin==='NATIVE_RAW_ONLY'?'NATIVE_LOCAL_SOURCE_TASKS_RAW_ONLY_RECONCILED':'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED')||!Array.isArray(page.items)||page.items.length>4||typeof page.has_more!=='boolean'||page.has_more!==!!page.next_cursor||page.items.some(c=>!validId(c.task_id)||!validId(c.session_id)||!validId(c.received_ns)||c.observation_semantics!==(selectedOrigin==='NATIVE_RAW_ONLY'?'RAW_ONLY_UNPARSED':'DEVICE_REPORTED_SWITCH_HISTORY')||c.historical_role!==s.role||c.origin!==(selectedOrigin==='NATIVE_RAW_ONLY'?'NATIVE_CAPTURE':selectedOrigin)||!validId(c.source_id)||!validId(c.generation_id)||!(/^[a-f0-9]{64}$/.test(c.raw_receipt_sha256))||!(/^[a-f0-9]{64}$/.test(c.raw_sha256))||!Array.isArray(c.observations)||(selectedOrigin==='NATIVE_RAW_ONLY'?c.observations.length!==0:c.observations.length>256)||!c.observations.every(validRow)))throw new Error('返回的切换历史证据不完整')
    if(page.next_cursor&&(!validId(page.next_cursor.task_id)||!validId(page.next_cursor.received_ns)))throw new Error('历史分页游标无效')
    if(props.historyOnly){
      if(page.from_ns!==range!.start||page.before_ns!==range!.end)throw new Error('归档接收时间范围不匹配')
      let prior=after
      for(const entry of page.items){
        const received=BigInt(entry.received_ns)
        if(String(entry.site_id)!==s.siteId||String(entry.device_id)!==s.deviceId||String(entry.address_id)!==s.addressId||entry.observed_address!==s.address||entry.terminal_at_ns!==entry.received_ns||
          received<BigInt(range!.start)||received>=BigInt(range!.end)||prior&&(received<BigInt(prior.received_ns)||received===BigInt(prior.received_ns)&&BigInt(entry.task_id)<=BigInt(prior.task_id))||
          entry.observations.some((row,index)=>row.ordinal!==index+1)||entry.observation_semantics==='DEVICE_REPORTED_SWITCH_HISTORY'&&!entry.observations.length)throw new Error('归档命令时间或顺序无效')
        prior=entry
      }
      if(page.has_more&&(page.items.length!==4||page.next_cursor!.received_ns!==prior?.received_ns||String(page.next_cursor!.task_id)!==String(prior?.task_id)))throw new Error('归档分页游标不匹配')
    }
    commands.value=page.items
    rows.value=page.items.flatMap(c=>c.observations.map(r=>({...r,record_key:`${c.task_id}/${r.ordinal}`,received_time:wmeshReceivedUtc(c.received_ns),source_label:c.origin==="MACHINE_RETURN"?`其他电脑 · 来源 ${c.source_id} / 代次 ${c.generation_id}`:"本机"})))
    cursor=page.next_cursor;more.value=page.has_more;pageNumber.value=nextPage;starts.value[nextPage]=after;starts.value.splice(nextPage+1)
  }catch(e){if(g===generation&&key.value===scopeKey)message.value=String(e)}
  finally{if(g===generation)loading.value=false}
}
async function readRaw(command:Command){
  const s=binding.value,k=key.value;if(!s||rawLoading.value||!commands.value.includes(command))return
  rawRequest?.abort();const controller=new AbortController();rawRequest=controller
  rawLoading.value=true;rawPreview.value=''
  try{
    const runtime=getRuntimeConfig()
    const params=new URLSearchParams({site_id:s.siteId,requested_launch_id:s.launchId,device_id:s.deviceId,address_id:s.addressId,role:s.role})
    if(command.origin==='MACHINE_RETURN')params.delete('role')
    const endpoint=command.origin==='MACHINE_RETURN'?'mr-mesh-switch-history-return':'mr-mesh-switch-history'
    const result=await fetch(resolveApiUrl('/api/v2/integer/history-index/'+endpoint+'/'+String(command.task_id)+'/raw?'+params),{
      signal:controller.signal,redirect:'error',credentials:runtime.hostType==='electron'?'include':'same-origin',
      headers:runtime.apiToken?{'X-NetConsole-Session':runtime.apiToken}:undefined})
    if(!result.ok||result.headers.get('cache-control')!=='no-store'||result.headers.get('x-netconsole-raw-receipt-sha256')!==command.raw_receipt_sha256||result.headers.get('x-netconsole-raw-payload-sha256')!==command.raw_sha256)throw new Error('原始响应证据未确认')
    const payload=await result.arrayBuffer()
    if(!payload.byteLength||payload.byteLength>4*1024*1024)throw new Error('原始响应长度无效')
    const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',payload)),b=>b.toString(16).padStart(2,'0')).join('')
    if(digest!==command.raw_sha256)throw new Error('原始响应摘要不符')
    if(key.value===k&&rawRequest===controller){const limit=64*1024;rawPreview.value=new TextDecoder().decode(payload.slice(0,limit))+(payload.byteLength>limit?'\n【仅显示前64 KiB，完整原始响应已核证并保留】':'')}
  }catch(e){if(key.value===k&&rawRequest===controller&&!controller.signal.aborted)message.value=String(e)}
  finally{if(rawRequest===controller)rawLoading.value=false}
}
function canSaveRaw(command:Command){
  const s=binding.value
  // Native-only task evidence. Current catalog identity and command role must
  // agree with the selected archive address, never adopt a returned peer task.
  return !!s&&commands.value.includes(command)&&!loading.value&&command.origin==='NATIVE_CAPTURE'&&origin.value!=='MACHINE_RETURN'&&
    String(command.site_id)===s.siteId&&String(command.device_id)===s.deviceId&&String(command.address_id)===s.addressId&&
    command.observed_address===s.address&&command.historical_role===s.role&&command.terminal_at_ns===command.received_ns&&
    validId(command.task_id)&&validId(command.session_id)&&validId(command.source_id)&&validId(command.generation_id)&&
    /^[a-f0-9]{64}$/.test(command.raw_receipt_sha256)&&/^[a-f0-9]{64}$/.test(command.raw_sha256)
}
async function saveRaw(command:Command){
  const s=binding.value,k=key.value,g=generation
  if(!s||savingRaw.value||!canSaveRaw(command))return
  savingRaw.value=true;saveNotice.value=''
  try{
    const result=await downloadBackendResource({apiPath:`/api/v2/integer/tasks/history/${String(command.task_id)}/raw`,
      query:{site_id:s.siteId,requested_launch_id:s.launchId,session_id:String(command.session_id),receipt_sha256:command.raw_receipt_sha256},
      suggestedName:`NetConsole-V2-MR-Switch-History-${String(command.task_id)}.raw`,filters:[{name:'原始命令响应',extensions:['raw']}]})
    if(g===generation&&key.value===k)saveNotice.value=result.status==='saved'?'已核证并保存完整原始响应。':result.status==='cancelled'?'已取消保存。':'完整原始响应保存未确认，请核对证据。'
  }catch{if(g===generation&&key.value===k)saveNotice.value='完整原始响应保存未确认，请核对证据。'}
  finally{savingRaw.value=false}
}
function cancelTaskRead(){
  taskRequest?.abort();taskRequest=undefined;taskLoading.value=false
}
async function pollTask(){
  const s=binding.value,k=key.value;if(props.historyOnly||!s||!capable.value||taskLoading.value)return
  const controller=taskRequest=new AbortController();taskLoading.value=true;taskError.value=''
  try{
    const data=await getIntegerUnattendedTasks({siteId:s.siteId,launchId:s.launchId},controller.signal)
    if(key.value!==k||taskRequest!==controller||controller.signal.aborted)return
    const run=data.other_runs.find(r=>r.owner==='mr_mesh_switch_history')
    const task=run?.tasks.find(t=>t.operation==='MR_MESH_SWITCH_HISTORY')
    const exact=run&&String(run.selected_target?.device_id)===s.deviceId&&String(run.selected_target?.address_id)===s.addressId
    // The owner for reported switch history is singular. A prepared or
    // unreadable run is not evidence that it is safe to start a new one.
    taskReady.value=!(run&&run.tasks_binding==='UNAVAILABLE')
    ownerOccupied.value=!!run&&(!task||!terminal(task.state)||task.individual_cancel_available===true)
    currentTask.value=exact?task:undefined
    if(!taskReady.value)taskError.value='当前任务证据暂不可读，请重新查询。'
    else if(ownerOccupied.value&&!exact)taskError.value='另一管理地址正在使用切换记录采集，请在其所属地址或任务中心停止。'
    else if(exact&&task?.state==='DRAIN_UNCONFIRMED')unconfirmed.value=true
  }catch{
    if(key.value===k&&taskRequest===controller&&!controller.signal.aborted){
      taskReady.value=false;taskError.value='当前任务状态未确认，请重新查询后采集。'
    }
  }finally{if(taskRequest===controller){taskRequest=undefined;taskLoading.value=false}}
}
async function collect(){
  const s=binding.value,k=key.value;if(!s||!canCollect.value)return
  busy.value=true;message.value=''
  try{
    const result=await requestV2NativeCollection({operation,deviceId:s.deviceId,addressId:s.addressId})
    if(key.value!==k)return
    unconfirmed.value=result.status==='unconfirmed'
    message.value=result.status==='observed'?'设备报告记录已持久化':result.status==='raw_only'?'原始响应已保存，未确认结构化记录':'采集结果未确认，请核对任务状态'
    if(result.status==='raw_only')origin.value='NATIVE_RAW_ONLY'
    await history();cancelTaskRead();await pollTask()
  }catch(e){if(key.value===k){unconfirmed.value=true;message.value=String(e)}}
  finally{if(key.value===k)busy.value=false}
}
async function stop(){
  const s=binding.value,t=currentTask.value,k=key.value
  if(props.historyOnly||!s||!t?.individual_cancel_available||stopping.value||!taskReady.value||!currentActive.value)return
  stopping.value=true;cancelTaskRead()
  const controller=stopRequest=new AbortController()
  try{
    const result=await cancelIntegerFiniteTask({siteId:s.siteId,launchId:s.launchId},{taskId:String(t.task_id),sessionId:String(t.session_id),operation:'MR_MESH_SWITCH_HISTORY'},controller.signal)
    if(key.value!==k||stopRequest!==controller||controller.signal.aborted)return
    message.value=result.drain==='DRAINED'?'已停止并排空':'正在排空，请勿重复采集'
    unconfirmed.value=result.drain!=='DRAINED'
    await pollTask()
  }catch(e){
    if(key.value===k&&stopRequest===controller&&!controller.signal.aborted){
      taskReady.value=false;unconfirmed.value=true;message.value=String(e)
    }
  }finally{if(stopRequest===controller){stopRequest=undefined;stopping.value=false}}
}
async function recover(){
  const s=binding.value,k=key.value;if(props.historyOnly||!s||!unconfirmed.value||busy.value)return
  const action=getPlatformAdapter().recoverV2NativeCollection;if(!action)return
  busy.value=true
  try{const result=await action({operation,deviceId:s.deviceId,addressId:s.addressId})
    if(key.value===k){unconfirmed.value=result.status!=='drained';message.value=unconfirmed.value?'仍未确认排空':'已确认排空';cancelTaskRead();await pollTask();await history()}}
  catch(e){if(key.value===k)message.value=String(e)}finally{if(key.value===k)busy.value=false}
}
const columns=[{key:'source_label',label:'记录来源',minWidth:130},{key:'reported_switched_at',label:'设备报告时间（无年份/时区）',minWidth:200},{key:'peer_name',label:'对端名称',minWidth:130},{key:'peer_mac',label:'对端 MAC',minWidth:145},{key:'reported_reason',label:'报告切换原因',minWidth:145},{key:'in_rssi',label:'In RSSI',width:85},{key:'out_rssi',label:'Out RSSI',width:90},{key:'reported_active_time',label:'报告持续时间',minWidth:150},{key:'received_time',label:'采集接收时间 (UTC)',minWidth:180}]
watch(key,()=>{
  generation++;request?.abort();rawRequest?.abort();cancelTaskRead();stopRequest?.abort();stopRequest=undefined
  range=undefined;cursor=null;pageNumber.value=0;starts.value=[null];rows.value=[];commands.value=[];rawPreview.value="";rawLoading.value=false;more.value=false;message.value='';saveNotice.value='';
  currentTask.value=undefined;ownerOccupied.value=false;taskReady.value=false;taskError.value='';loading.value=false;busy.value=false;stopping.value=false;unconfirmed.value=false
  if(key.value&&capable.value){void history();if(!props.historyOnly)void pollTask()}
},{immediate:true,flush:'sync'})
const remove=onPlatformRuntimeStatusChanged(()=>revision.value++)
let idleTick=0
const timer=props.historyOnly?undefined:setInterval(()=>{
  if(props.historyOnly||!key.value||!capable.value||stopping.value)return
  if(busy.value||ownerOccupied.value||unconfirmed.value||!taskReady.value){idleTick=0;void pollTask()}
  else if(++idleTick>=10){idleTick=0;void pollTask()}
},1000)
onBeforeUnmount(()=>{generation++;request?.abort();rawRequest?.abort();cancelTaskRead();stopRequest?.abort();stopRequest=undefined;remove();clearInterval(timer);emit('fence',false)})
</script>
<template>
  <section v-if="capable" class="switch-history">
    <h3>MR 设备报告主链路切换记录</h3>
    <p>按设备原文保存切换记录。设备未报告年份、时区或前一连接时，不推断这些字段；同一记录可能出现在多次采集响应中。</p>
    <div class="switch-actions">
      <el-select v-model="origin" :disabled="loading||busy||rawLoading" aria-label="记录来源" style="width:160px" @change="history()"><el-option label="本机采集" value="NATIVE_CAPTURE"/><el-option label="本机仅原始（未解析）" value="NATIVE_RAW_ONLY"/><el-option v-if="!historyOnly" label="其他电脑回传" value="MACHINE_RETURN"/></el-select>
      <el-button v-if="!historyOnly" type="primary" data-testid="mr-switch-history-collect" :disabled="!canCollect" :loading="busy" @click="collect">采集切换记录</el-button>
      <el-button v-if="!historyOnly&&currentTask?.individual_cancel_available && currentActive" data-testid="mr-switch-history-stop" :disabled="stopping||!taskReady" @click="stop">停止当前采集</el-button>
      <el-button v-if="!historyOnly&&unconfirmed" :disabled="busy||stopping||currentActive&&currentTask?.state!=='DRAIN_UNCONFIRMED'" @click="recover">确认排空</el-button>
      <el-button v-if="!historyOnly" data-testid="mr-switch-history-task-refresh" :disabled="taskLoading||stopping" @click="pollTask">查询当前任务</el-button>
      <el-select v-if="!historyOnly" v-model="hours" :disabled="loading||busy" aria-label="接收时间范围" style="width:160px" @change="history()"><el-option :value="1" label="最近 1 小时"/><el-option :value="6" label="最近 6 小时"/><el-option :value="24" label="最近 24 小时"/></el-select>
      <el-button :disabled="!binding||loading||busy" @click="history()">读取切换历史</el-button>
      <el-button v-if="pageNumber>0" :disabled="loading||busy" @click="history('previous')">上一页</el-button>
      <el-button v-if="more" :disabled="loading||busy" @click="history('next')">下一页</el-button>
      <span v-if="historyOnly">归档接收时间（不含结束）{{fixedWindow?.from}} 至 {{fixedWindow?.before}} · 第 {{pageNumber+1}} 页；不启动采集。</span>
    </div>
    <p v-if="currentTask" data-testid="mr-switch-history-task-status" role="status">当前采集任务：{{currentTask.state}}{{currentTask.outcome?' · '+currentTask.outcome:''}}</p>
    <el-alert v-if="taskError" :title="taskError" type="warning" :closable="false" />
    <el-alert v-if="message" :title="message" type="info" :closable="false" />
    <NcDataTable v-if="rows.length" table-id="mr-reported-switch-history" route-key="ground-mr" :data="rows" :columns="columns" compact />
    <el-empty v-else :description="origin==='NATIVE_RAW_ONLY'?commands.length?'仅原始响应，未确认结构化记录':'暂无核证的仅原始响应':'暂无核证的设备报告切换记录'" />
    <div v-for="entry in commands" :key="String(entry.task_id)" class="switch-actions">
      <span>采集接收时间 {{ wmeshReceivedUtc(entry.received_ns) }}{{entry.observation_semantics==='RAW_ONLY_UNPARSED'?' · 仅原始，未确认结构化记录':''}}</span>
      <el-button data-testid="mr-switch-history-raw" :disabled="rawLoading" @click="readRaw(entry)">查看核证原始响应</el-button>
      <el-button v-if="canSaveRaw(entry)" data-testid="mr-switch-history-save-raw" :disabled="savingRaw" @click="saveRaw(entry)">保存完整原始响应</el-button>
    </div>
    <p v-if="savingRaw||saveNotice" data-testid="mr-switch-history-save-status" role="status">{{savingRaw?'正在核证及保存完整原始响应；如已打开保存窗口，请完成或取消。':saveNotice}}</p>
    <pre v-if="rawPreview" class="raw-preview">{{rawPreview}}</pre>
  </section>
</template>
<style scoped>.switch-history{border-top:1px solid var(--el-border-color);padding-top:12px;display:flex;flex-direction:column;gap:8px}.switch-history h3,.switch-history p{margin:0}.switch-history p{color:var(--el-text-color-secondary);font-size:12px}.switch-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.raw-preview{max-height:280px;overflow:auto;white-space:pre-wrap;background:var(--el-fill-color-light);padding:10px}</style>
