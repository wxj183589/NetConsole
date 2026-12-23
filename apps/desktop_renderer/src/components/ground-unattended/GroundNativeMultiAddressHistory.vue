<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { getIntegerHistoryIndex, historyItemCursor, type HistoryCursor, type HistoryIndexItem, type HistorySelection } from '../../api/v2IntegerHistoryIndex'
import { formatBusinessDateTime } from '../../utils/dateTime'
import { getEnrolledSyslogHistory, type CopySyslogCursor, type MappedSyslogFact } from '../../api/v2CopySyslogHistory'
import V2SyslogRadioEventCell from '../../views/devices/V2SyslogRadioEventCell.vue'
import HistoryV2TimeNavigator from '../charts/HistoryV2TimeNavigator.vue'
import { observationPageMarkers } from './nativeHistoryPageNavigation'

type ProbeTarget = HistorySelection & {name:string;address:string}
type LogTarget = Omit<ProbeTarget,'kind'> & {kind:'SYSLOG'}
type Target = ProbeTarget | LogTarget
type Row = {kind:'PROBE';target:ProbeTarget;item:HistoryIndexItem}|{kind:'LOG';target:LogTarget;item:MappedSyslogFact}
type Lane = {target:Target; buffer:Row[]; after?:HistoryCursor|CopySyslogCursor; exhausted:boolean}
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
  return t.kind+':'+t.deviceId+':'+t.addressId+':'+(row.kind==='LOG'?
    [row.item.received_ns,row.item.session_id,row.item.raw_stream_id,row.item.sequence].join(':'):
    [row.item.received_utc,row.item.run_id??row.item.session_id,row.item.sequence].join(':'))
}
const markers=computed(()=>rows.value.flatMap(row=>(row.kind==='LOG'?observationPageMarkers('SYSLOG',[],[row.item]):
  observationPageMarkers(row.target.kind,[row.item],[])).map(marker=>({...marker,event_id:rowKey(row)}))))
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
  if(loading.value||!more.value||!lanes.length||lanes.length>48 || targetCount.value>16)return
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
          if(lane.after&&!('received_ns' in lane.after))throw new Error('cursor')
          const result=await getEnrolledSyslogHistory(selection,{after:lane.after,limit:32,signal:pending.signal})
          if(controller!==pending||pending.signal.aborted)return
          lane.buffer=result.items.map(item=>({kind:'LOG',target,item}))
          lane.exhausted=!result.has_more;lane.after=result.next_cursor??undefined
        }else{
          if(lane.after&&!('received_utc' in lane.after))throw new Error('cursor')
          const result=await getIntegerHistoryIndex(target,{after:lane.after,limit:32,signal:pending.signal})
          if(controller!==pending||pending.signal.aborted)return
          lane.buffer=result.items.map(item=>({kind:'PROBE',target,item}))
          lane.exhausted=!result.has_more;lane.after=result.next_cursor??undefined
        }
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
    <p>每页最多32条，按真实接收时间合并各明确地址与所选来源的独立分页；探测索引保留来源/代次，已映射 Syslog 保留实际接收纳秒与原始证据类型。Syslog 无历史地址角色，不以当前角色推断历史位置或事件因果。没有记录不代表丢包。运行期间新事实可能变化；停止采集后导出完整获证范围，不以当前页为完整区间。</p>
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
        <template v-else>
          {{logTime(row.item.received_ns)}} · Syslog · {{row.target.name}} · 实际来源 {{row.item.source_ip}} · {{row.item.transport}} · {{row.item.origin==='MACHINE_RETURN'?'其他电脑回传':row.item.origin==='NATIVE_CAPTURE'?'本机采集':'来源性质未标记'}} · {{row.item.message??'未解析'}}
          <V2SyslogRadioEventCell :event="row.item.radio_event"/>
          <span v-if="row.item.reported_time_text">设备钟原文：{{row.item.reported_time_text}}</span>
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
