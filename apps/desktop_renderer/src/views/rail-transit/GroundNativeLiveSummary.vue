<script setup lang="ts">
import {computed,onBeforeUnmount,onMounted,ref,watch} from 'vue'
import { ElButton, ElOption, ElSelect } from 'element-plus'
import { t } from '../../i18n/runtime'
import GroundPingChart from '../../components/ground-unattended/GroundPingChart.vue'
import {readLiveLossGroups,liveLossGroupKey,type LiveLossGroups} from '../../api/v2UnattendedLiveGroups'
import {getIntegerUnattendedLiveSummary,liveTargetKey} from '../../api/v2IntegerUnattended'
import type {IntegerUnattendedScope,IntegerUnattendedLiveSummary,IntegerUnattendedLiveTarget} from '../../api/v2IntegerUnattended'

const props=defineProps<{scope?:IntegerUnattendedScope;targets:IntegerUnattendedLiveTarget[];active:boolean}>()
const selectedKey=ref(''),windowSeconds=ref(300),eventPage=ref(1),anchorEnd=ref<number>(),loading=ref(false)
const summary=ref<IntegerUnattendedLiveSummary>(),error=ref('')
const grouped=ref<LiveLossGroups>(),groupLoading=ref(false),groupError=ref(''),groupPage=ref(1),groupAnchor=ref<number>()
let groupRequest:AbortController|undefined
const target=computed(()=>props.targets.find(item=>liveTargetKey(item)===selectedKey.value))
const scopeKey=computed(()=>props.scope?String(props.scope.siteId)+'/'+props.scope.launchId:'')
const targetListKey=computed(()=>props.targets.map(item=>liveTargetKey(item)+'/'+item.role+'/'+item.address).join('|'))
const chart=computed(()=>summary.value?{buckets:summary.value.buckets,start_ms:summary.value.start_ms,end_ms:summary.value.end_ms}:undefined)
let request:AbortController|undefined
let timer:ReturnType<typeof setInterval>|undefined
const label=(item:IntegerUnattendedLiveTarget)=>`${item.kind==='QUICK_PING'?'快速 Ping':'Heartbeat'} · ${item.role==='PRIMARY'?'主':'备'} ${item.address}`
function setTrendQuery(key:string,end?:number){
  request?.abort();request=undefined
  loading.value=false;summary.value=undefined;error.value=''
  selectedKey.value=key;eventPage.value=1;anchorEnd.value=end
  void refresh()
}
async function refresh(){
  const scope=props.scope,item=target.value
  if(!scope||!item||!props.active||loading.value)return
  const current=request=new AbortController()
  loading.value=true
  try{
    const result=await getIntegerUnattendedLiveSummary(scope,item,windowSeconds.value,eventPage.value,anchorEnd.value,current.signal)
    if(current!==request||current.signal.aborted||scopeKey.value!==String(scope.siteId)+'/'+scope.launchId||!target.value||liveTargetKey(target.value)!==liveTargetKey(item))return
    summary.value=result;error.value=''
  }catch{
    if(current===request&&!current.signal.aborted){
      if(anchorEnd.value!==undefined)summary.value=undefined
      error.value='已提交趋势暂不可读取；如查询过大，请缩小范围。未读取不能视为丢包。'
    }
  }finally{if(current===request){request=undefined;loading.value=false}}
}
function clearGroups(){groupRequest?.abort();groupRequest=undefined;grouped.value=undefined;groupLoading.value=false;groupError.value='';groupPage.value=1;groupAnchor.value=undefined}
async function refreshGroups(){
  const scope=props.scope,targets=[...props.targets],key=targetListKey.value
  if(!scope||!targets.length||!props.active||groupLoading.value)return
  groupLoading.value=true
  const current=groupRequest=new AbortController()
  try{
    const result=await readLiveLossGroups(scope,targets,windowSeconds.value,groupPage.value,groupAnchor.value,current.signal)
    if(groupRequest!==current||current.signal.aborted||targetListKey.value!==key||scopeKey.value!==String(scope.siteId)+'/'+scope.launchId)return
    grouped.value=result;groupError.value=''
  }catch{
    if(groupRequest===current&&!current.signal.aborted){
      if(groupAnchor.value!==undefined)grouped.value=undefined
      groupError.value='其他管理地址的已提交观测暂不可读，不代表没有丢包。'
    }
  }finally{if(groupRequest===current){groupRequest=undefined;groupLoading.value=false}}
}
function changeGroupPage(delta:number){
  if(!grouped.value||groupLoading.value||delta<0&&groupPage.value<=1||delta>0&&!grouped.value.more_groups)return
  groupAnchor.value=grouped.value.end_ms;groupPage.value+=delta;grouped.value=undefined;groupError.value='';void refreshGroups()
}
function liveGroups(){
  if(groupAnchor.value!==undefined)clearGroups()
  void refreshGroups()
}
function liveTrend(){
  if(anchorEnd.value!==undefined)setTrendQuery(selectedKey.value)
  else void refresh()
}
function selectGroup(group:LiveLossGroups['groups'][number],kind:IntegerUnattendedLiveTarget['kind']){
  const match=props.targets.find(item=>liveLossGroupKey(item)===liveLossGroupKey(group)&&item.kind===kind)
  const end=grouped.value?.end_ms
  if(match&&end!==undefined)setTrendQuery(liveTargetKey(match),end)
}
watch([scopeKey,targetListKey,windowSeconds],()=>{
  clearGroups();void refreshGroups()
  const next=props.targets.some(item=>liveTargetKey(item)===selectedKey.value)?selectedKey.value:props.targets[0]?liveTargetKey(props.targets[0]):''
  setTrendQuery(next)
},{immediate:true})
watch(()=>props.active,value=>{
  if(!value){request?.abort();request=undefined;loading.value=false;groupRequest?.abort();groupRequest=undefined;groupLoading.value=false}
  else {void refresh();void refreshGroups()}
})
function page(delta:number){
  if(!summary.value||loading.value)return
  if(delta===1&&!summary.value.more_events||delta===-1&&eventPage.value<=1)return
  anchorEnd.value=summary.value.end_ms
  eventPage.value+=delta
  summary.value=undefined;error.value=''
  void refresh()
}
onMounted(()=>{timer=setInterval(()=>{if(props.active&&anchorEnd.value===undefined)void refresh();if(props.active&&groupAnchor.value===undefined)void refreshGroups()},5000)})
onBeforeUnmount(()=>{request?.abort();groupRequest?.abort();if(timer)clearInterval(timer)})
const stamp=(value:number|null)=>value===null?'未观察到恢复':new Date(value).toLocaleString()
</script>

<template>
  <section v-if="targets.length" class="live-summary" aria-label="无人值守实时趋势">
    <header class="live-toolbar">
      <strong>管理地址实时趋势</strong>
      <el-select :model-value="selectedKey" filterable aria-label="按采集业务和管理地址查看" data-testid="ground-live-target" @update:model-value="setTrendQuery($event)">
        <el-option v-for="item in targets" :key="liveTargetKey(item)" :label="label(item)" :value="liveTargetKey(item)"/>
      </el-select>
      <el-select v-model="windowSeconds" aria-label="趋势时间范围"><el-option v-for="seconds in [60,180,300,600]" :key="seconds" :label="seconds/60+' 分钟'" :value="seconds"/></el-select>
      <el-button :loading="loading && anchorEnd === undefined" :disabled="loading && anchorEnd === undefined" @click="liveTrend">返回实时 / 刷新</el-button>
    </header>
    <p class="boundary">当前局点、本机采集来源及所选地址最近完整 5 秒桶的已提交事实；可能包含同地址先前运行。缺少样本表示未观察，不等同丢包。完整原始证据请通过历史回放查看。</p>
    <p v-if="anchorEnd!==undefined" data-testid="ground-live-pinned">固定时间范围 · 截至 {{stamp(anchorEnd)}} · 第 {{eventPage}} 页</p>
    <div v-if="error" class="live-toolbar">
      <p role="alert">{{error}}</p>
      <el-button v-if="anchorEnd!==undefined" data-testid="ground-live-retry" @click="refresh">{{ t('common.retry', '重试') }}</el-button>
    </div>
    <p v-if="error && summary" data-testid="ground-live-stale">{{ t('ground.live.previous_window', '以下为上一成功窗口，截止时间：') }} {{ stamp(summary.end_ms) }}</p>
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
        </div>
      </details>
    </template>
    <section aria-label="按IP分组的实时丢包事件" class="address-groups">
      <header class="live-toolbar"><strong>按 IP 分组丢包事件</strong><el-button :disabled="groupLoading" @click="liveGroups">返回最新分组</el-button></header>
      <p class="boundary">每页最多4个管理地址；同一地址快速 Ping 与 Heartbeat 分别显示，当前窗口最近4组实际未回复事件。点击业务查看完整事件页及真实趋势图。没有观测或读取失败不表示无丢包。</p>
      <div v-if="groupError" class="live-toolbar">
        <p role="alert">{{groupError}}</p>
        <el-button v-if="groupAnchor!==undefined" data-testid="ground-live-group-retry" @click="refreshGroups">{{ t('common.retry', '重试') }}</el-button>
      </div>
      <p v-if="groupAnchor!==undefined">固定时间窗口 · 截至 {{stamp(groupAnchor)}} · 第 {{groupPage}} 页</p>
      <p v-if="groupLoading" role="status">正在核对多个地址已提交观测。</p>
      <p v-if="groupError && grouped" data-testid="ground-live-group-stale">{{ t('ground.live.previous_window', '以下为上一成功窗口，截止时间：') }} {{ stamp(grouped.end_ms) }}</p>
      <template v-if="grouped">
        <details v-for="group in grouped.groups" :key="liveLossGroupKey(group)" open class="loss-events" data-testid="ground-live-address-group">
          <summary>{{group.address}} · {{group.role==='PRIMARY'?'主管理地址':'备用管理地址'}}</summary>
          <div v-for="source in group.sources" :key="source.kind" class="group-source">
            <strong>{{source.kind==='QUICK_PING'?'快速 Ping':'Heartbeat'}}</strong>
            <el-button link @click="selectGroup(group,source.kind)">查看此业务完整趋势与事件</el-button>
            <p v-if="source.status==='UNAVAILABLE'">本来源暂不可读，未显示观测值。</p>
            <template v-else>
              <p>已观测 {{source.observed}} · 未收到回复 {{source.lost}} · {{source.observed?'丢包率 '+((source.lost! / source.observed)*100).toFixed(1)+'%':'未观察'}}</p>
              <p v-if="source.observed && !source.event_total">当前已观察样本中没有未回复事件。</p>
              <p v-if="source.event_total">已观测事件 {{source.event_total}} 组（以下仅最近 {{source.events.length}} 组）</p>
              <table v-if="source.events.length"><thead><tr><th>开始</th><th>最后未回复</th><th>恢复</th><th>未回复数</th></tr></thead><tbody>
                <tr v-for="(event,index) in source.events" :key="event.first_ms+'/'+index"><td>{{stamp(event.first_ms)}}</td><td>{{stamp(event.last_loss_ms)}}</td><td>{{stamp(event.recovered_ms)}}</td><td>{{event.lost}}</td></tr>
              </tbody></table>
            </template>
          </div>
        </details>
        <div class="live-toolbar"><el-button :disabled="groupLoading||groupPage<=1" @click="changeGroupPage(-1)">上一批IP</el-button><span>第 {{groupPage}} 页 · {{grouped.group_total}} 个地址</span><el-button :disabled="groupLoading||!grouped.more_groups" @click="changeGroupPage(1)">下一批IP</el-button></div>
      </template>
    </section>
  </section>
</template>
<style scoped>
.live-summary{display:grid;gap:6px;border:1px solid var(--nc-border);padding:8px;border-radius:6px;margin-top:8px}
.live-toolbar{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.live-toolbar :deep(.el-select){min-width:160px;width:230px}
.boundary{color:var(--nc-text-secondary);font-size:12px;margin:0}
.live-summary p{margin:0}
.address-groups{display:grid;gap:6px}.group-source{padding:6px 0}.loss-events table{width:100%;border-collapse:collapse}
.loss-events th,.loss-events td{text-align:left;padding:6px;border-bottom:1px solid var(--nc-border)}
</style>
