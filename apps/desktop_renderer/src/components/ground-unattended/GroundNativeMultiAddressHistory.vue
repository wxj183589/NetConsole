<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { getIntegerHistoryIndex, historyItemCursor, type HistoryCursor, type HistoryIndexItem, type HistorySelection } from '../../api/v2IntegerHistoryIndex'
import { formatBusinessDateTime } from '../../utils/dateTime'
import { getEnrolledSyslogHistory, type CopySyslogCursor, type MappedSyslogFact } from '../../api/v2CopySyslogHistory'
import V2SyslogRadioEventCell from '../../views/devices/V2SyslogRadioEventCell.vue'
import HistoryV2TimeNavigator from '../charts/HistoryV2TimeNavigator.vue'
import { observationPageMarkers } from './nativeHistoryPageNavigation'
import {getNativeMrHistory,type MrCommand,type MrHistoryCursor} from '../../api/v2NativeMrHistory'
import type {HistoryV2Event} from '../../types/historyV2'

type ProbeTarget = HistorySelection & {name:string;address:string}
type LogTarget = Omit<ProbeTarget,'kind'> & {kind:'SYSLOG'}
type MeshTarget = Omit<ProbeTarget,'kind'> & {kind:'MR_MESH_LINK'|'AC_MESH_LINK';peer:boolean}
type Target = ProbeTarget | LogTarget | MeshTarget
type Row = {kind:'PROBE';target:ProbeTarget;item:HistoryIndexItem}|{kind:'LOG';target:LogTarget;item:MappedSyslogFact}|{kind:'MESH';target:MeshTarget;item:MrCommand}
type Lane = {target:Target; buffer:Row[]; after?:HistoryCursor|CopySyslogCursor|MrHistoryCursor; exhausted:boolean}
const props = defineProps<{targets:Target[]}>()
const emit = defineEmits<{detail:[row:HistoryIndexItem,selection:HistorySelection];nearby:[row:HistoryIndexItem,selection:HistorySelection];clearDetail:[]}>()
const rows=ref<Row[]>([])
let lanes:Lane[]=[]
let controller:AbortController|undefined
const loading=ref(false),failed=ref(false),cancelled=ref(false),page=ref(0),more=ref(false)
const targetCount=computed(()=>new Set(props.targets.map(t=>t.deviceId+':'+t.addressId)).size)
const focused=ref<string|null>(null)
function rowKey(row:Row){
  const t=row.target
  if(row.kind==='MESH')return [t.kind,row.target.peer?'PEER':'LOCAL',t.deviceId,t.addressId,row.item.received_ns,row.item.task_id].join(':')
  return t.kind+':'+t.deviceId+':'+t.addressId+':'+(row.kind==='LOG'?
    [row.item.received_ns,row.item.session_id,row.item.raw_stream_id,row.item.sequence].join(':'):
    [row.item.received_utc,row.item.run_id??row.item.session_id,row.item.sequence].join(':'))
}
function rowMarkers(row:Row):HistoryV2Event[]{
  if(row.kind==='MESH')return [{event_id:rowKey(row),timestamp:new Date(Number(BigInt(row.item.received_ns)/1_000_000n)).toISOString(),
    event_type:row.target.kind==='AC_MESH_LINK'?'AC_COMMAND_OBSERVATION':'MR_COMMAND_OBSERVATION',
    label:(row.target.peer?'回传 ':'本机 ')+(row.target.kind==='AC_MESH_LINK'?'AC':'MR')+' 已核证命令观测',
    severity:'info',source_id:String(row.item.source_id),time_semantic:'receive_time'}]
  return (row.kind==='LOG'?observationPageMarkers('SYSLOG',[],[row.item]):
    observationPageMarkers(row.target.kind,[row.item],[])).map(marker=>({...marker,event_id:rowKey(row)}))
}
const markers=computed(()=>rows.value.flatMap(rowMarkers))
const focusedTime=computed(()=>markers.value.find(marker=>marker.event_id===focused.value)?.timestamp)
function stop(){
  if(controller){controller.abort();controller=undefined;loading.value=false;cancelled.value=true}
}
function reset(){
  stop();focused.value=null;rows.value=[];page.value=0;failed.value=false;cancelled.value=false;more.value=props.targets.length>0
  lanes=props.targets.map(target=>({target:{...target},buffer:[],exhausted:false}))
  emit('clearDetail')
}
function order(row:Row):bigint[]{
  if(row.kind==='MESH')return [BigInt(row.item.received_ns),row.target.kind==='MR_MESH_LINK'?3n:4n,BigInt(row.item.task_id),row.target.peer?1n:0n,BigInt(row.item.session_id),BigInt(row.target.deviceId),BigInt(row.target.addressId)]
  if(row.kind==='LOG')return [BigInt(row.item.received_ns),2n,BigInt(row.item.session_id),BigInt(row.item.raw_stream_id),BigInt(row.item.sequence),BigInt(row.target.deviceId),BigInt(row.target.addressId)]
  const key=historyItemCursor(row.item,row.target.kind)
  return [BigInt(Date.parse(key.received_utc))*1_000_000n,row.target.kind==='QUICK_PING'?0n:1n,BigInt(key.collection_id),0n,BigInt(key.sequence),BigInt(row.target.deviceId),BigInt(row.target.addressId)]
}
function compare(a:Row,b:Row){
  const x=order(a),y=order(b)
  for(let i=0;i<x.length;i++){if(x[i]!==y[i])return x[i]!<y[i]!?-1:1}
  return 0
}
async function read(){
  if(loading.value||!more.value||!lanes.length||lanes.length>56 || targetCount.value>16 || lanes.filter(l=>l.target.kind==='MR_MESH_LINK'||l.target.kind==='AC_MESH_LINK').length>8)return
  const pending=controller=new AbortController()
  // Clone only one bounded page per lane; failures/cancellation preserve the previous committed view and cursor.
  const draft=lanes.map(lane=>({...lane,buffer:[...lane.buffer]}))
  const nextRows:Row[]=[]
  loading.value=true;failed.value=false;cancelled.value=false
  try{
    for(let i=0;i<32;i++){
      // At most one in-flight request; obtain each lane's next head before choosing the earliest actual observation.
      for(const lane of draft){
        if(lane.buffer.length||lane.exhausted)continue
        const target=lane.target
        if(target.kind==='SYSLOG'){
          const {role:_role,name:_name,address:_address,...selection}=target
          if(lane.after&&!('raw_stream_id' in lane.after))throw new Error('cursor')
          const result=await getEnrolledSyslogHistory(selection,{after:lane.after,limit:32,signal:pending.signal})
          if(controller!==pending||pending.signal.aborted)return
          lane.buffer=result.items.map(item=>({kind:'LOG',target,item}))
          lane.exhausted=!result.has_more;lane.after=result.next_cursor??undefined
        }else if(target.kind==='MR_MESH_LINK'||target.kind==='AC_MESH_LINK'){
          const {kind,peer,name:_name,address:_address,...selection}=target
          if(lane.after&&!('task_id' in lane.after))throw new Error('cursor')
          const result=await getNativeMrHistory(selection,{after:lane.after,signal:pending.signal,operation:kind,peer})
          if(controller!==pending||pending.signal.aborted)return
          lane.buffer=result.items.map(item=>({kind:'MESH',target,item}))
          lane.exhausted=!result.has_more;lane.after=result.next_cursor??undefined
        }else if(target.kind==='QUICK_PING'||target.kind==='HEARTBEAT'){
          if(lane.after&&!('received_utc' in lane.after))throw new Error('cursor')
          const result=await getIntegerHistoryIndex(target,{after:lane.after,limit:32,signal:pending.signal})
          if(controller!==pending||pending.signal.aborted)return
          lane.buffer=result.items.map(item=>({kind:'PROBE',target,item}))
          lane.exhausted=!result.has_more;lane.after=result.next_cursor??undefined
        }else throw new Error('unsupported selected history source')
      }
      let earliest:Lane|undefined
      for(const lane of draft){
        if(lane.buffer.length&&(!earliest||compare(lane.buffer[0]!,earliest.buffer[0]!)<0))earliest=lane
      }
      if(!earliest)break
      nextRows.push(earliest.buffer.shift()!)
    }
    if(controller!==pending||pending.signal.aborted)return
    lanes=draft;focused.value=null;rows.value=nextRows;page.value+=1;more.value=draft.some(lane=>lane.buffer.length||!lane.exhausted)
    emit('clearDetail')
  }catch{if(controller===pending&&!pending.signal.aborted)failed.value=true}
  finally{if(controller===pending){loading.value=false;controller=undefined}}
}
function restart(){reset();void read()}
watch(()=>props.targets,restart,{immediate:true,flush:'sync'})
onBeforeUnmount(stop)
const time=(stamp:string)=>formatBusinessDateTime(stamp)+'.'+String(new Date(stamp).getUTCMilliseconds()).padStart(3,'0')
function logTime(ns:string){
  const value=BigInt(ns)
  return time(new Date(Number(value/1_000_000n)).toISOString())+String(value%1_000_000n).padStart(6,'0')
}
function show(row:Row,nearby=false){
  if(row.kind!=='PROBE')return
  focused.value=rowKey(row)
  const {name:_name,address:_address,...selection}=row.target
  if(nearby)emit('nearby',row.item,selection)
  else emit('detail',row.item,selection)
}
</script>
<template>
  <section aria-label="多地址接收时间轴" class="multi-history">
    <h3>所选 {{targetCount}} 个地址的接收时间顺序</h3>
    <p>每页最多32条，按真实接收时间合并各明确地址与所选来源的独立分页；探测索引保留来源/代次，已映射 Syslog 保留实际接收纳秒与原始证据类型。Syslog 无历史地址角色；MR/AC 命令仅是已核证状态观测，不是切换时刻。回传观测需停止采集后读取。不以当前角色推断历史位置或事件因果。没有记录不代表丢包。运行期间新事实可能变化；停止采集后导出完整获证范围，不以当前页为完整区间。</p>
    <el-button :disabled="loading" @click="restart">从起始时间重新查询</el-button>
    <el-button v-if="loading" @click="stop">停止多地址查询</el-button>
    <p v-if="failed" role="alert">所选地址有读取失败，未跳过任何地址。此前页面保持不变，可重试。</p>
    <p v-if="cancelled" role="status">查询已停止，此前页面保持不变。</p>
    <p v-if="page&&!rows.length&&!loading">没有已提交的匹配事实。</p>
    <HistoryV2TimeNavigator v-if="targets.length" :full-start="targets[0]!.from" :full-end="targets[0]!.before" :viewport="null" :events="markers" :selected-time="focusedTime" markers-only @select-event="focused=$event" />
    <ol>
      <li v-for="row in rows" :key="rowKey(row)" :class="{focused:focused===rowKey(row)}">
        <template v-if="row.kind==='PROBE'">
          {{time(row.item.received_utc)}} · {{row.target.kind==='QUICK_PING'?'快速 Ping':'Heartbeat'}} · {{row.target.name}} · 当前目录 {{row.target.address}} · {{row.item.role==='PRIMARY'?'主管理地址':'备用管理地址'}} · 来源 {{row.item.source_id}} / 代次 {{row.item.generation_id}}
          <el-button link @click="show(row)">查看采样证据</el-button>
          <el-button link @click="show(row,true)">附近5秒日志</el-button>
        </template>
        <template v-else-if="row.kind==='LOG'">
          {{logTime(row.item.received_ns)}} · Syslog · {{row.target.name}} · 实际来源 {{row.item.source_ip}} · {{row.item.transport}} · {{row.item.origin==='MACHINE_RETURN'?'其他电脑回传':row.item.origin==='NATIVE_CAPTURE'?'本机采集':'来源性质未标记'}} · {{row.item.message??'未解析'}}
          <V2SyslogRadioEventCell :event="row.item.radio_event"/>
          <span v-if="row.item.reported_time_text">设备钟原文：{{row.item.reported_time_text}}</span>
        </template>
        <template v-else>
          {{logTime(row.item.received_ns)}} · {{row.target.peer?'其他电脑回传':'本机'}} {{row.target.kind==='AC_MESH_LINK'?'AC':'MR'}} Mesh-Link 命令观测 · {{row.target.name}} · 实际地址 {{row.item.observed_address}} · {{row.target.role==='PRIMARY'?'主管理地址':'备用管理地址'}} · 来源 {{row.item.source_id}} / 代次 {{row.item.generation_id}} · {{row.item.observations.length}} 条真实观测
          <el-button link @click="focused=focused===rowKey(row)?null:rowKey(row)">查看已核证命令观测</el-button>
          <div v-if="focused===rowKey(row)">
            <p v-if="row.item.terminal_at_ns">任务终态时间：{{logTime(row.item.terminal_at_ns)}}，原始接收时刻见上方。</p>
            <ul><li v-for="obs in row.item.observations" :key="obs.ordinal">
              {{obs.peer_name||obs.peer_mac}} · MAC {{obs.peer_mac}} · {{obs.reported_link_state}} · RSSI {{obs.rssi??'未报告'}}
              <template v-if="'local_ap_name' in obs"> · 本端 {{obs.local_ap_name}} · MAC {{obs.local_mac}} · RX {{obs.rx_packets}} / TX {{obs.tx_packets}} · 设备报告时间 {{obs.device_clock??'未报告'}}</template>
              <template v-else> · {{obs.interface}} · {{obs.radio_mode}} · 在线时长 {{obs.reported_online_time}} · BSSID {{obs.bssid}}</template>
            </li></ul>
          </div>
        </template>
      </li>
    </ol>
    <span v-if="page">第 {{page}} 页</span>
    <el-button :disabled="loading||!more" @click="read">{{failed||cancelled?'重试当前读取':'下一页'}}</el-button>
  </section>
</template>
<style scoped>
.multi-history{border:1px solid var(--el-border-color-light);padding:12px;border-radius:8px}.multi-history ol{max-height:420px;overflow:auto}.multi-history li{padding:4px}.focused{background:var(--el-color-primary-light-9)}.multi-history p{font-size:13px;color:var(--el-text-color-secondary)}
</style>
