<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { getIntegerRuntimeReady, integerQuickPingIdText } from '../../api/v2IntegerCatalog'
import type { IntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import type { IntegerUnattendedScope } from '../../api/v2IntegerUnattended'

const props=defineProps<{scope?:IntegerUnattendedScope}>()
const resource=ref<IntegerRuntimeReady['collection_disk_resources']>()
const budget=ref<IntegerRuntimeReady['collection_finite_budget']>()
const receivedAt=ref(''),pending=ref(false),error=ref('')
const scopeKey=computed(()=>props.scope?String(props.scope.siteId)+'/'+props.scope.launchId:'')
let request:AbortController|undefined
const actions:Record<string,string>={
  NORMAL:'允许接纳新采集',DEFER_ANALYSIS:'暂缓分析，优先采集和原始数据写入',
  HOLD_NEW_CAPTURE:'暂缓接纳新采集，请检查资源后重试',
  STOP_CAPTURE:'停止接纳新采集，请检查磁盘及已有任务排空',
}
const reasons:Record<string,string>={
  DISK_PROBE_FAILED:'磁盘状态未能读取',DISK_RESERVE:'磁盘已触及预留空间',
  DISK_SOFT:'磁盘剩余空间偏低',CPU_SOFT:'宿主 CPU 偏高',RSS_SOFT:'后端进程内存偏高',
  WRITE_FAILED:'持久化写入失败',CONNECTION_LIMIT:'连接预算已满',
  DURABLE_BACKLOG_LIMIT:'待持久化数据达到上限',PERSISTENCE_SLOW:'持久化延迟偏高',SQLITE_SLOW:'SQLite 锁等待偏高',
}
function reset(){
  request?.abort();request=undefined
  resource.value=undefined;budget.value=undefined;receivedAt.value='';pending.value=false;error.value=''
}
const count=(value:unknown):value is number=>typeof value==='number'&&Number.isSafeInteger(value)&&value>=0
const percent=(value:unknown):value is number=>typeof value==='number'&&Number.isFinite(value)&&value>=0&&value<=100
async function refresh(){
  const scope=props.scope
  if(!scope||pending.value)return
  reset()
  const controller=request=new AbortController()
  pending.value=true
  try{
    const ready=await getIntegerRuntimeReady(controller.signal)
    if(request!==controller||controller.signal.aborted||scopeKey.value!==String(scope.siteId)+'/'+scope.launchId)return
    if(ready.model!=='netconsole-v2-integer'||ready.schema_version!==1||ready.status!=='ready'
      ||integerQuickPingIdText(ready.site_id)!==String(scope.siteId)||ready.launch_id!==scope.launchId)throw new Error()
    const r=ready.collection_disk_resources,b=ready.collection_finite_budget
    if(r&&Object.hasOwn(actions,r.action)&&(r.free_bytes===null||count(r.free_bytes))
      &&count(r.finite_raw_headroom_bytes)&&count(r.minimum_remaining_bytes)
      &&(r.backend_rss_bytes==null||count(r.backend_rss_bytes))&&(r.host_cpu_percent==null||percent(r.host_cpu_percent))
      &&Array.isArray(r.reasons)&&r.reasons.length<=20&&r.reasons.every(reason=>typeof reason==='string'&&reason.length<=64))resource.value=r
    if(b&&[b.dispatched_slots,b.pending_tickets,b.max_active_slots,b.max_admitted_tickets,b.reserved_raw_bytes,b.raw_budget_bytes].every(count)
      &&b.max_active_slots>0&&b.dispatched_slots<=b.max_active_slots&&(b.parked_native_slots===undefined||count(b.parked_native_slots))
      &&b.dispatched_slots+b.pending_tickets+(b.parked_native_slots||0)<=b.max_admitted_tickets
      &&b.reserved_raw_bytes<=b.raw_budget_bytes&&typeof b.admission_closed==='boolean')budget.value=b
    if(!resource.value&&!budget.value)throw new Error()
    receivedAt.value=new Date().toLocaleTimeString()
  }catch{if(request===controller&&!controller.signal.aborted)error.value='当前资源状态暂不可读取；不能据此判断采集可用性。'}
  finally{if(request===controller){request=undefined;pending.value=false}}
}
watch(scopeKey,()=>{reset();if(props.scope)void refresh()},{immediate:true})
onBeforeUnmount(reset)
function bytes(value:number|null|undefined){
  if(value==null)return '未测量'
  return new Intl.NumberFormat(undefined,{maximumFractionDigits:1}).format(value/1024**2)+' MiB'
}
</script>

<template>
  <section class="ground-native-resources" data-testid="ground-native-resources">
    <strong>当前局点采集资源</strong>
    <button type="button" :disabled="pending||!scope" data-testid="ground-native-resource-refresh" @click="refresh">刷新资源状态</button>
    <span v-if="pending" role="status">读取中</span>
    <span v-if="receivedAt">读取时间 {{receivedAt}}（不持续采样）</span>
    <span v-if="error" role="alert">{{error}}</span>
    <template v-if="resource">
      <strong :role="['HOLD_NEW_CAPTURE','STOP_CAPTURE'].includes(resource.action)?'alert':'status'">{{actions[resource.action]}}</strong>
      <span v-if="resource.reasons.length">原因：{{resource.reasons.map(reason=>reasons[reason]||'其他资源限制').join('、')}}</span>
      <span>磁盘剩余 {{bytes(resource.free_bytes)}} · 原始采集预算 {{bytes(resource.finite_raw_headroom_bytes)}} · 最低保留 {{bytes(resource.minimum_remaining_bytes)}}</span>
      <span>宿主 CPU {{resource.host_cpu_percent==null?'未测量':resource.host_cpu_percent.toFixed(1)+'%'}} · 后端进程 RSS {{bytes(resource.backend_rss_bytes)}}</span>
    </template>
    <template v-else-if="receivedAt"><span>资源采样未确认</span></template>
    <span v-if="budget">调度占用 {{budget.dispatched_slots}} / {{budget.max_active_slots}} · 排队 {{budget.pending_tickets}} · 未确认释放 {{budget.parked_native_slots??'未测量'}} · {{budget.admission_closed?'已停止接纳':'准入开放'}}</span>
    <span v-else-if="receivedAt">调度预算未确认</span>
    <small>调度占用不代表已创建持久任务；实际启动以当前 Host 准入为准，资源读出不会自动启动或停止业务。</small>
  </section>
</template>

<style scoped>
.ground-native-resources{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
</style>
