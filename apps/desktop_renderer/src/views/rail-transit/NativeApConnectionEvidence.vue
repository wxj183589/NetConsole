<script setup lang="ts">
import {computed,onBeforeUnmount,ref,shallowRef,watch} from 'vue'
import {apConnectionEventDownloadRequest,readApConnectionEvents,readApConnectionRaw,type ApConnectionCursor,type ApConnectionEvent} from '../../api/v2ApConnectionEvidence'
import type {MrHistoryTarget} from '../../api/v2NativeMrHistory'
import {downloadBackendResource,getPlatformAdapter} from '../../platform/runtime'
import {t} from '../../i18n/runtime'
import {nativeWmeshMac,wmeshEventPosition,wmeshReceivedUtc} from './nativeWmeshHistory'

const props=defineProps<{target:MrHistoryTarget}>()
const rows=ref<ApConnectionEvent[]|null>(null),page=ref(1),scanned=ref(0),next=ref<ApConnectionCursor|null>(null)
const loading=ref(false),error=ref(''),rawLoading=ref(false),rawError=ref(''),copyStatus=ref(''),exporting=ref(false),exportNotice=ref('')
const macInput=ref(''),macField=ref<'PEER'|'RADIO'>('PEER')
const hasMacFilter=computed(()=>macInput.value.trim()!=='')
const macFilter=computed(()=>nativeWmeshMac(macInput.value))
const invalidMac=computed(()=>hasMacFilter.value&&!macFilter.value)
const visibleRows=computed(()=>{
  const current=rows.value??[]
  if(!hasMacFilter.value)return current
  const mac=macFilter.value
  if(!mac)return []
  return current.filter(row=>(macField.value==='PEER'?[row.peer_mac,row.previous_peer_mac]:
    [row.peer_radio_mac,row.previous_peer_radio_mac]).some(value=>nativeWmeshMac(value)===mac))
})
const positionedRows=computed(()=>visibleRows.value.map(row=>({
  row,position:wmeshEventPosition(row.position_evidence,row.reported_switch_position),
})))
interface LocatedEvent {row:ApConnectionEvent;target:MrHistoryTarget;after?:ApConnectionCursor}
const reconnect=shallowRef<{start:LocatedEvent;end?:LocatedEvent;ambiguous?:'REPORT'|'DEVICE_TIME';reportTimeUnconfirmed?:boolean}|null>(null)
const reconnectEndpoints=computed(()=>{
  const pair=reconnect.value
  if(!pair)return []
  return pair.end?[pair.start,pair.end]:[pair.start]
})
const reconnectSeconds=computed(()=>{
  const pair=reconnect.value
  if(!pair?.end)return ''
  const ns=BigInt(pair.end.row.received_ns)-BigInt(pair.start.row.received_ns)
  const fraction=String(ns%1_000_000_000n).padStart(9,'0').replace(/0+$/,'')
  return `${ns/1_000_000_000n}${fraction?'.'+fraction:''}`
})
const raw=shallowRef<{key:string;text:string;base64:string;length:number;evidence?:LocatedEvent}|null>(null)
let request:AbortController|undefined,rawRequest:AbortController|undefined,epoch=0
let starts:Array<ApConnectionCursor|undefined>=[undefined]
const identityKey=(target:MrHistoryTarget)=>JSON.stringify([target.siteId,target.launchId,target.deviceId,target.addressId,target.role])
const scopeKey=(target=props.target)=>JSON.stringify([identityKey(target),target.from,target.before])
const rowKey=(row:ApConnectionEvent)=>[row.raw_session_id,row.raw_stream_id,row.sequence].join('/')
const labels={LINK_UP:'设备报告链路建立',LINK_DOWN:'设备报告链路断开',ACTIVE_LINK_SWITCH:'设备报告主链路切换',
  AP_ONLINE:'APMGR 报告 AP 上线',AP_OFFLINE:'APMGR 报告 AP 下线'}
const reported={MESH_LINKUP:'链路建立原文',MESH_LINKDOWN:'链路断开原文',MESH_ACTIVELINK_SWITCH:'主链路切换原文',
  APMGR_AP_ONLINE:'AP 上线原文',APMGR_AP_OFFLINE:'AP 下线原文',
  APMGR_LOG_ONLINE:'AP 上线原文',APMGR_LOG_OFFLINE:'AP 下线原文'}
function clearRaw(){
  rawRequest?.abort();rawRequest=undefined;raw.value=null;rawLoading.value=false;rawError.value='';copyStatus.value=''
}
function reset(keepReconnect=false){
  ++epoch;request?.abort();request=undefined;clearRaw()
  if(!keepReconnect)reconnect.value=null
  rows.value=null;page.value=1;scanned.value=0;next.value=null;starts=[undefined];loading.value=false;error.value='';exportNotice.value=''
}
async function exportEvents(){
  if(exporting.value)return
  const selected={...props.target},key=scopeKey(selected)
  exporting.value=true;exportNotice.value=''
  try{
    const result=await downloadBackendResource(apConnectionEventDownloadRequest(selected))
    if(scopeKey()!==key)return
    exportNotice.value=result.status==='saved'?'已保存所选范围内已核证的 AP 上下线事件及原始报文。':
      result.status==='cancelled'?'已取消导出。':result.status==='started'?'已发起保存，尚未确认完成。':'导出未完成，可重试。'
  }catch{if(scopeKey()===key)exportNotice.value='导出未完成，可重试。'}
  finally{exporting.value=false}
}
function reconnectPeer(value:string|null){
  const mac=nativeWmeshMac(value)
  return mac==='000000000000'?null:mac
}
function deviceTimeMicroseconds(value:string|null){
  if(!value)return null
  const match=/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?(Z|[+-]\d\d:\d\d)$/.exec(value)
  if(!match||match[3]==='-00:00')return null
  // Preserve the fractional microseconds that Date.parse would truncate.
  const milliseconds=Date.parse(match[1]+match[3])
  if(!Number.isFinite(milliseconds))return null
  return BigInt(milliseconds)*1000n+BigInt((match[2]??'').padEnd(6,'0'))
}
function scanReconnect(items:readonly ApConnectionEvent[],target:MrHistoryTarget,after?:ApConnectionCursor){
  const search=reconnect.value
  if(!search||search.end||search.ambiguous)return
  const start=search.start.row,peer=reconnectPeer(start.peer_mac),apName=start.ap_name,apReports=start.event_kind==='AP_ONLINE'
  const match=items.find(row=>{
    if(String(row.source_id)!==String(start.source_id)||String(row.generation_id)!==String(start.generation_id))return false
    if(row.source_ip!==start.source_ip||row.origin!==start.origin)return false
    if(apReports)return row.reported_event_type.startsWith('APMGR_')&&
      (row.ap_name===apName||!row.ap_name?.trim())
    if(row.reported_event_type.startsWith('APMGR_')||row.reported_event_type==='MESH_ACTIVELINK_SWITCH')return false
    const reportedPeer=reconnectPeer(row.peer_mac)
    return !reportedPeer||reportedPeer===peer
  })
  if(!match)return
  const expectedEnd=apReports?'AP_OFFLINE':'LINK_UP'
  const sameEndpoint=apReports?match.ap_name===apName:reconnectPeer(match.peer_mac)===peer
  if(match.event_kind!==expectedEnd||!sameEndpoint||BigInt(match.received_ns)<=BigInt(start.received_ns)){
    reconnect.value={...search,ambiguous:'REPORT'}
    return
  }
  const startTime=apReports?deviceTimeMicroseconds(start.device_time_with_offset):null
  const endTime=apReports?deviceTimeMicroseconds(match.device_time_with_offset):null
  if(startTime!==null&&endTime!==null&&endTime<=startTime){
    reconnect.value={...search,ambiguous:'DEVICE_TIME'}
    return
  }
  reconnect.value={...search,end:{row:match,target,after},reportTimeUnconfirmed:apReports&&(startTime===null||endTime===null)}
}
function findConnectionInterval(row:ApConnectionEvent){
  const current=rows.value
  const meshStart=row.event_kind==='LINK_DOWN'&&!!reconnectPeer(row.peer_mac)
  const apStart=row.event_kind==='AP_ONLINE'&&!!row.ap_name?.trim()
  if(loading.value||!current||!visibleRows.value.includes(row)||(!meshStart&&!apStart))return
  clearRaw()
  const after=starts[page.value-1],target={...props.target}
  reconnect.value={start:{row,target,after}}
  scanReconnect(current.slice(current.indexOf(row)+1),target,after)
}
async function load(direction:'first'|'next'|'previous'='first'){
  if(loading.value||direction==='next'&&!next.value||direction==='previous'&&page.value===1)return
  const index=direction==='first'?0:direction==='next'?page.value:page.value-2
  const cursor=direction==='next'?next.value!:direction==='previous'?starts[index]:undefined
  const continuing=direction==='first'&&rows.value===null&&reconnect.value!==null
  if(rawLoading.value)clearRaw()
  const target={...props.target},k=scopeKey(target),current=epoch,controller=request=new AbortController()
  loading.value=true;error.value=''
  try{
    const result=await readApConnectionEvents(target,{after:cursor,signal:controller.signal})
    if(current!==epoch||scopeKey()!==k||request!==controller||controller.signal.aborted)return
    clearRaw()
    if(direction==='first'&&!continuing)reconnect.value=null
    rows.value=result.items;page.value=index+1;scanned.value=result.scanned_count;next.value=result.next_cursor
    starts[index]=cursor;starts.splice(index+1)
    if(direction==='next'||continuing)scanReconnect(result.items,target,cursor)
    if(direction==='previous')reconnect.value=null
  }catch(cause){
    if(current===epoch&&scopeKey()===k&&request===controller&&!controller.signal.aborted)
      error.value=cause instanceof Error?cause.message:'当前 AP 连接证据不可读'
  }finally{if(request===controller)loading.value=false}
}
async function readRaw(row:ApConnectionEvent,evidence?:LocatedEvent){
  if(loading.value||rawLoading.value||(evidence?!reconnectEndpoints.value.includes(evidence):!visibleRows.value.includes(row)))return
  clearRaw()
  const k=scopeKey(),current=epoch,selectedRows=rows.value
  const controller=rawRequest=new AbortController()
  rawLoading.value=true
  try{
    const bytes=await readApConnectionRaw(evidence?.target??props.target,row,{after:evidence?evidence.after:starts[page.value-1],signal:controller.signal})
    if(current!==epoch||scopeKey()!==k||rawRequest!==controller||controller.signal.aborted||rows.value!==selectedRows)return
    let binary=''
    for(let offset=0;offset<bytes.length;offset+=8192)binary+=String.fromCharCode(...bytes.subarray(offset,offset+8192))
    raw.value={key:rowKey(row),text:new TextDecoder().decode(bytes),base64:btoa(binary),length:bytes.length,evidence}
  }catch(cause){
    if(current===epoch&&scopeKey()===k&&rawRequest===controller&&!controller.signal.aborted)
      rawError.value=cause instanceof Error?cause.message:'原始报文不可读'
  }finally{if(rawRequest===controller)rawLoading.value=false}
}
async function copyRaw(row:ApConnectionEvent){
  const value=raw.value,k=scopeKey()
  if(!value||value.key!==rowKey(row))return
  copyStatus.value=''
  try{
    const result=await getPlatformAdapter().writeClipboardText(value.base64)
    if(raw.value===value&&scopeKey()===k)copyStatus.value=result.success?'已复制完整已核证原始报文 Base64。':'复制失败'
  }catch{if(raw.value===value&&scopeKey()===k)copyStatus.value='复制失败'}
}
watch(()=>({...props.target}),(current,previous)=>{
  if(scopeKey(current)===scopeKey(previous))return
  const search=reconnect.value
  // Continue only when every indexed row in the preceding receive window was scanned.
  const adjacent=!!search&&!search.end&&!search.ambiguous&&rows.value!==null&&next.value===null&&!loading.value
    &&identityKey(current)===identityKey(previous)&&current.from===previous.before
  reset(adjacent)
},{flush:'sync'})
watch([()=>props.target.siteId,()=>props.target.launchId,()=>props.target.deviceId,()=>props.target.addressId,()=>props.target.role],()=>{
  macInput.value='';macField.value='PEER'
},{flush:'sync'})
watch([macFilter,hasMacFilter,macField],()=>{reconnect.value=null;clearRaw()},{flush:'sync'})
onBeforeUnmount(reset)
</script>
<template>
  <section aria-label="AP 连接事件原始证据" class="ap-connection-evidence">
    <h4>AP 连接事件（设备显式报告）</h4>
    <p>独立于上方日志筛选，仅列出当前管理地址及接收时间窗内已提交、已核证的 WMESH/APMGR 日志事件。MR/AC 命令采样和设备报告的无年份切换历史不混入此事件表；不推断 AP 整数身份、列车位置、在线时长或丢包因果。未关联及仅原始/未提交记录不在此索引内。</p>
    <div class="ap-event-actions">
      <label>{{ t('ground.ap_connection.mac_field', '本批 MAC 字段') }}
        <select v-model="macField" data-testid="ap-connection-mac-field">
          <option value="PEER">{{ t('ground.ap_connection.peer_mac', '设备报告 Peer MAC') }}</option>
          <option value="RADIO">{{ t('ground.ap_connection.radio_mac', '设备报告 Radio MAC') }}</option>
        </select>
      </label>
      <label>{{ t('ground.ap_connection.mac_value', '完整 MAC') }} <input v-model="macInput" data-testid="ap-connection-mac" :aria-invalid="invalidMac" maxlength="64" /></label>
      <el-button data-testid="ap-connection-read" :disabled="loading" @click="load()">查询 AP 连接事件</el-button>
      <el-button data-testid="ap-connection-export" :disabled="loading||exporting" @click="exportEvents">导出时间范围内 AP 接入事件</el-button>
      <el-button v-if="rows" data-testid="ap-connection-prev" :disabled="loading||page===1" @click="load('previous')">上一页</el-button>
      <el-button v-if="rows" data-testid="ap-connection-next" :disabled="loading||!next" @click="load('next')">下一批已提交日志</el-button>
    </div>
    <p v-if="invalidMac" role="alert">{{ t('ground.ap_connection.mac_invalid', '请输入完整 MAC，例如 02:00:00:00:00:B1。') }}</p>
    <p v-if="loading" role="status">正在核证本页已提交日志…</p>
    <p v-if="error" role="alert">{{error}}<span v-if="rows">。仍显示上次核证的页面。</span></p>
    <p v-if="exporting||exportNotice" data-testid="ap-connection-export-status" role="status">{{exporting?'正在准备 AP 接入事件 Artifact。':exportNotice}}</p>
    <p v-if="rows" data-testid="ap-connection-coverage" role="status">第 {{page}} 页，已扫描 {{scanned}} 条已提交且已关联日志；本页 {{rows.length}} 条 AP 连接报告。<span v-if="hasMacFilter">{{ t('ground.ap_connection.mac_matches', '本批筛选显示 {count} 条，匹配所选字段的当前或此前端点。').replace('{count}', String(visibleRows.length)) }}</span>{{next?'仍有下一批日志。':'已到所选索引窗口末页。'}}空页不代表未发生事件，或其他原始数据不存在。</p>
    <article v-if="reconnect" data-testid="ap-reconnect-evidence">
      <h5>{{ reconnect.start.row.event_kind==='AP_ONLINE'?'同源 AP 上下线报告':'断开与重连报告' }} · {{ reconnect.start.row.ap_name||reconnect.start.row.peer_mac }}</h5>
      <p v-if="reconnect.ambiguous==='DEVICE_TIME'" role="status">设备报告时间倒序或相同，无法配对。</p>
      <p v-else-if="reconnect.ambiguous" role="status">{{ t('ground.ap_connection.reconnect_ambiguous', '后续报告存在重复状态、端点不明或接收时间相同的情况，无法配对。') }}</p>
      <p v-else-if="!rows" role="status">{{ t('ground.ap_connection.reconnect_adjacent', '已保留前一时间窗的起始报告。请查询相邻时间窗以继续查找结束报告。') }}</p>
      <p v-else-if="!reconnect.end" role="status">{{ next?t('ground.ap_connection.reconnect_next', '已扫描批次未找到匹配的结束报告。请继续读取下一批日志。'):t('ground.ap_connection.reconnect_missing', '已扫描批次未找到匹配的结束报告。') }}</p>
      <p v-else>{{ reconnect.start.row.event_kind==='AP_ONLINE'?'两条 APMGR 上下线报告的接收时间差':'两条链路报告的接收时间差' }} {{ reconnectSeconds }} s。<template v-if="reconnect.reportTimeUnconfirmed">设备报告时序未确认。</template>{{ reconnect.start.row.event_kind==='AP_ONLINE'?'这只是设备报告的接收时间差，不能证明实际在线时长。':'日志可能缺段，无法据此确认实际断开时长或期间的链路状态。' }}</p>
      <div v-for="evidence in reconnectEndpoints" :key="rowKey(evidence.row)">
        <p>{{ labels[evidence.row.event_kind!] }} · {{ wmeshReceivedUtc(evidence.row.received_ns) }} · {{ evidence.row.ap_name||evidence.row.interface_name||'接口未记载' }}</p>
        <p>任务 {{ evidence.row.task_id }} / 任务会话 {{ evidence.row.task_session_id }} · Raw 会话 {{ evidence.row.raw_session_id }} / 流 {{ evidence.row.raw_stream_id }} / 序号 {{ evidence.row.sequence }}</p>
        <el-button data-testid="ap-reconnect-raw" :disabled="loading||rawLoading" @click="readRaw(evidence.row,evidence)">{{ t('ground.ap_connection.reconnect_raw', '读取这条报告的原始报文') }}</el-button>
        <template v-if="raw?.evidence===evidence">
          <p role="status">完整原始字节 {{raw.length}} · SHA-256 及收据已核证。以下为 UTF-8 解码预览。</p>
          <pre class="ap-event-raw">{{raw.text}}</pre>
          <el-button @click="copyRaw(evidence.row)">复制完整原始字节（Base64）</el-button>
          <p v-if="copyStatus" role="status">{{ copyStatus }}</p>
        </template>
      </div>
    </article>
    <article v-for="{row,position} in positionedRows" :key="rowKey(row)" data-testid="ap-connection-row">
      <h5>{{row.event_kind?labels[row.event_kind]:reported[row.reported_event_type]+'（证据不足，不确认事件）'}}</h5>
      <p>接收时间：{{wmeshReceivedUtc(row.received_ns)}} · 设备原时钟：{{row.reported_time_text||'未记载'}} <span v-if="row.device_time_with_offset">· {{row.device_time_with_offset}}</span></p>
      <p>当前目录{{row.current_catalog_role==='PRIMARY'?'主用':'备用'}}地址 ·
        {{ row.reporter_role_evidence ? '采集时报告地址：' + (row.reporter_role_evidence==='PRIMARY'?'主用':'备用') : '采集时地址角色未核证' }} ·
        实际来源 {{row.source_ip}}:{{row.source_port}} · {{row.transport}} · {{row.evidence_state}}</p>
      <p v-if="row.reporter_vehicle_location">接收时车辆归属：{{row.reporter_vehicle_location.fleet_code ?? '未确认'}}</p>
      <p v-if="row.reported_switch_vehicle?.status==='MATCHED'">报告时间对应车辆：{{row.reported_switch_vehicle.fleet_code}}</p>
      <p v-if="position">{{position.summary}}<template v-if="position.reasonLabel"> · {{position.reasonLabel}}</template></p>
      <p v-if="row.reported_event_type.startsWith('APMGR_')">设备报告 AP 名称：{{row.ap_name||'未记录'}}；设备报告状态：{{row.ap_reported_state||'未记录'}}。历史 AP 整数身份未确认。</p>
      <p v-else>报告 Peer MAC：{{row.peer_mac||'未记录'}}；此前 Peer MAC：{{row.previous_peer_mac||'未记录'}}<span v-if="row.old_active_link_missing">（设备报告无旧活动链路）</span>。报告 Radio MAC：{{row.peer_radio_mac||'未记录'}}；此前 Radio MAC：{{row.previous_peer_radio_mac||'未记录'}}。<span v-if="position?.status!=='MATCHED'">AP 身份未确认。</span></p>
      <p v-if="!row.reported_event_type.startsWith('APMGR_')">报告 RSSI：{{row.reported_rssi??'未记录'}}；此前 RSSI：{{row.previous_reported_rssi??'未记录'}}；原因：{{row.reason_raw||row.reason_code||'未记录'}}</p>
      <el-button v-if="row.event_kind==='LINK_DOWN'&&reconnectPeer(row.peer_mac)" data-testid="ap-reconnect-find" :disabled="loading" @click="findConnectionInterval(row)">{{ t('ground.ap_connection.reconnect_find', '查找重连报告') }}</el-button>
      <el-button v-if="row.event_kind==='AP_ONLINE'&&row.ap_name?.trim()" data-testid="ap-interval-find" :disabled="loading" @click="findConnectionInterval(row)">查找同来源 AP 下线报告</el-button>
      <details>
        <summary>采集来源与原始证据定位</summary>
        <p>{{row.origin==='NATIVE_CAPTURE'?'本机原生采集':'已有回传记录'}} · {{row.source_catalog_name||'来源名称未登记'}} · 来源 {{row.source_id}} / 代次 {{row.generation_id}}</p>
        <p>任务 {{row.task_id}} / 任务会话 {{row.task_session_id}} · Raw 会话 {{row.raw_session_id}} / 流 {{row.raw_stream_id}} / 序号 {{row.sequence}}</p>
        <p>原始位置 {{row.raw_locator}}；报文字节数 {{row.raw_bytes}}</p>
        <p>报文 SHA-256：{{row.raw_sha256}}；分段收据：{{row.segment_receipt_sha256}}</p>
        <el-button data-testid="ap-connection-raw-read" :disabled="loading||rawLoading" @click="readRaw(row)">读取此条核证原始报文</el-button>
        <template v-if="raw?.key===rowKey(row)&&!raw.evidence">
          <p role="status">完整原始字节 {{raw.length}} · SHA-256 及收据已核证。以下为 UTF-8 解码预览，不替代原始字节。</p>
          <pre class="ap-event-raw">{{raw.text}}</pre>
          <el-button data-testid="ap-connection-raw-copy" @click="copyRaw(row)">复制完整原始字节（Base64）</el-button>
          <p v-if="copyStatus" role="status">{{copyStatus}}</p>
        </template>
      </details>
    </article>
    <p v-if="rawLoading" role="status">正在重新核证所选原始报文…</p>
    <p v-if="rawError" role="alert">{{rawError}}</p>
  </section>
</template>
<style scoped>
.ap-connection-evidence{border-top:1px solid var(--el-border-color);padding-top:12px;display:grid;gap:8px}
.ap-event-actions{display:flex;gap:8px;flex-wrap:wrap}
.ap-connection-evidence article{padding:8px;border:1px solid var(--el-border-color-light);border-radius:6px}
.ap-connection-evidence h4,.ap-connection-evidence h5,.ap-connection-evidence p{margin:0}
.ap-connection-evidence p{overflow-wrap:anywhere}
.ap-event-raw{max-height:250px;overflow:auto;white-space:pre-wrap}
</style>
