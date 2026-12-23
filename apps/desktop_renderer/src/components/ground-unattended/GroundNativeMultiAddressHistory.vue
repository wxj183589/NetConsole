<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { getIntegerHistoryIndex, historyItemCursor, type HistoryCursor, type HistoryIndexItem, type HistorySelection } from '../../api/v2IntegerHistoryIndex'
import { formatBusinessDateTime } from '../../utils/dateTime'

type Target = HistorySelection & {name:string;address:string}
type Lane = {target:Target; buffer:HistoryIndexItem[]; after?:HistoryCursor; exhausted:boolean}
type Row = {target:Target; item:HistoryIndexItem}
const props = defineProps<{targets:Target[]}>()
const emit = defineEmits<{detail:[row:HistoryIndexItem,selection:HistorySelection];clearDetail:[]}>()
const rows=ref<Row[]>([])
let lanes:Lane[]=[]
let controller:AbortController|undefined
const loading=ref(false),failed=ref(false),cancelled=ref(false),page=ref(0),more=ref(false)
const targetCount=computed(()=>props.targets.length)
function stop(){
  if(controller){controller.abort();controller=undefined;loading.value=false;cancelled.value=true}
}
function reset(){
  stop();rows.value=[];page.value=0;failed.value=false;cancelled.value=false;more.value=props.targets.length>0
  lanes=props.targets.map(target=>({target:{...target},buffer:[],exhausted:false}))
  emit('clearDetail')
}
function compare(a:HistoryIndexItem,b:HistoryIndexItem,kind:HistorySelection['kind']){
  const x=historyItemCursor(a,kind), y=historyItemCursor(b,kind)
  if(x.received_utc!==y.received_utc)return x.received_utc<y.received_utc?-1:1
  for(const [l,r] of [[x.collection_id,y.collection_id],[x.sequence,y.sequence],[a.device_id,b.device_id],[a.address_id,b.address_id]]){
    const i=BigInt(l!),j=BigInt(r!);if(i!==j)return i<j?-1:1
  }
  return 0
}
async function read(){
  if(loading.value||!more.value||!lanes.length||lanes.length>16)return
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
        const result=await getIntegerHistoryIndex(lane.target,{after:lane.after,limit:32,signal:pending.signal})
        if(controller!==pending||pending.signal.aborted)return
        lane.buffer=result.items.slice()
        lane.exhausted=!result.has_more
        lane.after=result.next_cursor??undefined
      }
      let earliest:Lane|undefined
      for(const lane of draft){
        if(lane.buffer.length&&(!earliest||compare(lane.buffer[0]!,earliest.buffer[0]!,lane.target.kind)<0))earliest=lane
      }
      if(!earliest)break
      nextRows.push({target:earliest.target,item:earliest.buffer.shift()!})
    }
    if(controller!==pending||pending.signal.aborted)return
    lanes=draft;rows.value=nextRows;page.value+=1;more.value=draft.some(lane=>lane.buffer.length||!lane.exhausted)
    emit('clearDetail')
  }catch{if(controller===pending&&!pending.signal.aborted)failed.value=true}
  finally{if(controller===pending){loading.value=false;controller=undefined}}
}
function restart(){reset();void read()}
watch(()=>props.targets,restart,{immediate:true,flush:'sync'})
onBeforeUnmount(stop)
const time=(stamp:string)=>formatBusinessDateTime(stamp)+'.'+String(new Date(stamp).getUTCMilliseconds()).padStart(3,'0')
function show(row:Row){
  const {name:_name,address:_address,...selection}=row.target
  emit('detail',row.item,selection)
}
</script>
<template>
  <section aria-label="多地址接收时间轴" class="multi-history">
    <h3>所选 {{targetCount}} 个地址的接收时间顺序</h3>
    <p>每页最多32条已提交事实索引，按实际接收时间合并各明确地址的独立分页；来源编号与代次保留。没有记录不代表丢包。运行期间新事实可能变化；停止采集后导出完整获证范围，不以当前页为完整区间。</p>
    <el-button :disabled="loading" @click="restart">从起始时间重新查询</el-button>
    <el-button v-if="loading" @click="stop">停止多地址查询</el-button>
    <p v-if="failed" role="alert">所选地址有读取失败，未跳过任何地址。此前页面保持不变，可重试。</p>
    <p v-if="cancelled" role="status">查询已停止，此前页面保持不变。</p>
    <p v-if="page&&!rows.length&&!loading">没有已提交的匹配事实。</p>
    <ol>
      <li v-for="row in rows" :key="row.target.deviceId+':'+row.target.addressId+':'+row.item.received_utc+':'+(row.item.run_id??row.item.session_id)+':'+row.item.sequence">
        {{time(row.item.received_utc)}} · {{row.target.name}} · 当前目录 {{row.target.address}} · {{row.item.role==='PRIMARY'?'主管理地址':'备用管理地址'}} · 来源 {{row.item.source_id}} / 代次 {{row.item.generation_id}}
        <el-button link @click="show(row)">查看采样证据</el-button>
      </li>
    </ol>
    <span v-if="page">第 {{page}} 页</span>
    <el-button :disabled="loading||!more" @click="read">{{failed||cancelled?'重试当前读取':'下一页'}}</el-button>
  </section>
</template>
<style scoped>
.multi-history{border:1px solid var(--el-border-color-light);padding:12px;border-radius:8px}.multi-history ol{max-height:420px;overflow:auto}.multi-history li{padding:4px}.multi-history p{font-size:13px;color:var(--el-text-color-secondary)}
</style>
