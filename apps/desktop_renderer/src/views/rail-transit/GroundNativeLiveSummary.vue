<script setup lang="ts">
import {computed,onBeforeUnmount,onMounted,ref,watch} from 'vue'
import { ElButton, ElOption, ElSelect } from 'element-plus'
import GroundPingChart from '../../components/ground-unattended/GroundPingChart.vue'
import {getIntegerUnattendedLiveSummary,liveTargetKey} from '../../api/v2IntegerUnattended'
import type {IntegerUnattendedScope,IntegerUnattendedLiveSummary,IntegerUnattendedLiveTarget} from '../../api/v2IntegerUnattended'

const props=defineProps<{scope?:IntegerUnattendedScope;targets:IntegerUnattendedLiveTarget[];active:boolean}>()
const selectedKey=ref(''),windowSeconds=ref(300),eventPage=ref(1),anchorEnd=ref<number>(),loading=ref(false)
const summary=ref<IntegerUnattendedLiveSummary>(),error=ref('')
const target=computed(()=>props.targets.find(item=>liveTargetKey(item)===selectedKey.value))
const scopeKey=computed(()=>props.scope?String(props.scope.siteId)+'/'+props.scope.launchId:'')
const targetListKey=computed(()=>props.targets.map(item=>liveTargetKey(item)+'/'+item.role+'/'+item.address).join('|'))
const chart=computed(()=>summary.value?{buckets:summary.value.buckets,start_ms:summary.value.start_ms,end_ms:summary.value.end_ms}:undefined)
let request:AbortController|undefined
let timer:ReturnType<typeof setInterval>|undefined
const label=(item:IntegerUnattendedLiveTarget)=>`${item.kind==='QUICK_PING'?'快速 Ping':'Heartbeat'} · ${item.role==='PRIMARY'?'主':'备'} ${item.address}`
function clear(){request?.abort();request=undefined;summary.value=undefined;loading.value=false;error.value='';eventPage.value=1;anchorEnd.value=undefined}
async function refresh(){
  const scope=props.scope,item=target.value
  if(!scope||!item||!props.active||loading.value)return
  const current=request=new AbortController()
  loading.value=true;error.value=''
  try{
    const result=await getIntegerUnattendedLiveSummary(scope,item,windowSeconds.value,eventPage.value,anchorEnd.value,current.signal)
    if(current!==request||current.signal.aborted||scopeKey.value!==String(scope.siteId)+'/'+scope.launchId||!target.value||liveTargetKey(target.value)!==liveTargetKey(item))return
    summary.value=result
  }catch{
    if(current===request&&!current.signal.aborted){
      summary.value=undefined
      error.value='已提交趋势暂不可读取；如查询过大，请缩小范围。未读取不能视为丢包。'
    }
  }finally{if(current===request){request=undefined;loading.value=false}}
}
watch([selectedKey,windowSeconds],()=>{clear();void refresh()})
watch([scopeKey,targetListKey],()=>{
  clear()
  const next=props.targets.some(item=>liveTargetKey(item)===selectedKey.value)?selectedKey.value:props.targets[0]?liveTargetKey(props.targets[0]):''
  if(next!==selectedKey.value)selectedKey.value=next
  else void refresh()
},{immediate:true})
watch(()=>props.active,value=>{
  if(!value){request?.abort();request=undefined;loading.value=false}
  else void refresh()
})
function page(delta:number){
  if(!summary.value||loading.value)return
  if(delta===1&&!summary.value.more_events||delta===-1&&eventPage.value<=1)return
  anchorEnd.value=summary.value.end_ms
  eventPage.value+=delta
  summary.value=undefined
  void refresh()
}
function live(){anchorEnd.value=undefined;eventPage.value=1;summary.value=undefined;void refresh()}
onMounted(()=>{timer=setInterval(()=>{if(props.active&&anchorEnd.value===undefined)void refresh()},5000)})
onBeforeUnmount(()=>{request?.abort();if(timer)clearInterval(timer)})
const stamp=(value:number|null)=>value===null?'未观察到恢复':new Date(value).toLocaleString()
</script>

<template>
  <section v-if="targets.length" class="live-summary" aria-label="无人值守实时趋势">
    <header class="live-toolbar">
      <strong>管理地址实时趋势</strong>
      <el-select v-model="selectedKey" filterable aria-label="按采集业务和管理地址查看" data-testid="ground-live-target">
        <el-option v-for="item in targets" :key="liveTargetKey(item)" :label="label(item)" :value="liveTargetKey(item)"/>
      </el-select>
      <el-select v-model="windowSeconds" aria-label="趋势时间范围"><el-option v-for="seconds in [60,180,300,600]" :key="seconds" :label="seconds/60+' 分钟'" :value="seconds"/></el-select>
      <el-button :loading="loading" :disabled="loading" @click="live">返回实时 / 刷新</el-button>
    </header>
    <p class="boundary">当前局点、本机采集来源及所选地址最近完整 5 秒桶的已提交事实；可能包含同地址先前运行。缺少样本表示未观察，不等同丢包。完整原始证据请通过历史回放查看。</p>
    <p v-if="error" role="alert">{{error}}</p>
    <template v-if="summary">
      <p data-testid="ground-live-count">已观测 {{summary.observed}} 条 · 未收到回复 {{summary.lost}} 条 · 丢包率 {{summary.observed?((summary.lost/summary.observed)*100).toFixed(1)+'%':'未观察'}}</p>
      <GroundPingChart :series="null" :summary="chart"/>
      <details open class="loss-events" data-testid="ground-live-events">
        <summary>{{target ? label(target):''}} · 丢包事件（{{summary.event_total}} 组）</summary>
        <p v-if="!summary.events.length">当前范围没有已观察到的丢包事件。</p>
        <table v-else><thead><tr><th>开始</th><th>最后一次未收到回复</th><th>恢复</th><th>未收到回复数</th></tr></thead>
          <tbody><tr v-for="(event,index) in summary.events" :key="event.first_ms+'/'+index">
            <td>{{stamp(event.first_ms)}}</td><td>{{stamp(event.last_loss_ms)}}</td><td>{{stamp(event.recovered_ms)}}</td><td>{{event.lost}}</td>
          </tr></tbody>
        </table>
        <div v-if="summary.more_events||eventPage>1" class="live-toolbar">
          <el-button :disabled="loading||eventPage<=1" @click="page(-1)">上一页</el-button><span>第 {{eventPage}} 页</span>
          <el-button :disabled="loading||!summary.more_events" @click="page(1)">下一页</el-button>
          <span v-if="anchorEnd!==undefined">正在查看固定时间范围</span>
        </div>
      </details>
    </template>
  </section>
</template>
<style scoped>
.live-summary{display:grid;gap:6px;border:1px solid var(--nc-border);padding:8px;border-radius:6px;margin-top:8px}
.live-toolbar{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.live-toolbar :deep(.el-select){min-width:160px;width:230px}
.boundary{color:var(--nc-text-secondary);font-size:12px;margin:0}
.live-summary p{margin:0}
.loss-events table{width:100%;border-collapse:collapse}
.loss-events th,.loss-events td{text-align:left;padding:6px;border-bottom:1px solid var(--nc-border)}
</style>
