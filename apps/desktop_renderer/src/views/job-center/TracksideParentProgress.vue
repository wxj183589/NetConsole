<script setup lang="ts">
import { ref, watch, onDeactivated, onBeforeUnmount } from 'vue'
import { apiRequest } from '../../api/client'
import { integerQuickPingIdText } from '../../api/v2IntegerCatalog'
import { getRuntimeConfig } from '../../platform/runtime'

const props = defineProps<{siteId:string;launchId:string;initialId?:string}>()
const input = ref(props.initialId ?? '')
const columns = { total:'总数', finished:'已结束', pending:'待执行', running:'执行中', observed:'已观测',
  raw_only:'仅 Raw', failed:'失败', cancelled:'已取消', drain_unconfirmed:'排空未确认' }
type Counts = Record<keyof typeof columns,number>
type Batch = {cancel_requested:boolean;counts:Counts;by_operation:Record<string,Counts>}
type Result = {site_id:unknown;launch_id:string;task:{task_id:unknown;session_id:unknown;operation:string;
  state:string;business_status:string|null;batch:Batch}}
const labels: Record<string,string> = {SUCCESS:'成功',PARTIAL_SUCCESS:'部分成功',FAILED:'失败',
  CANCELLED:'已取消',DRAIN_UNCONFIRMED:'排空未确认',ADMITTED:'已接纳',RUNNING:'执行中'}
const operations: Record<string,string> = {SWITCH_LLDP:'交换机 LLDP',SWITCH_PORT_INVENTORY:'交换机端口',
  FIT_AP_OPTICAL:'FIT-AP 光衰',AC_FIT_AP_RESOURCES:'AC 资源'}
const keys = Object.keys(columns) as (keyof Counts)[]
function validCounts(c:Counts) {
  return c && keys.every(k=>Number.isSafeInteger(c[k]) && c[k]>=0 && c[k]<=10000)
    && c.total>0 && c.finished===c.observed+c.raw_only+c.failed+c.cancelled
    && c.total===c.finished+c.pending+c.running+c.drain_unconfirmed
}
function verified(batch:Batch) {
  if (!batch || typeof batch.cancel_requested!=='boolean' || !validCounts(batch.counts)) return false
  const groups = Object.values(batch.by_operation)
  return groups.every(validCounts) && keys.every(k=>groups.reduce((n,c)=>n+c[k],0)===batch.counts[k])
}
const progress=ref<Result['task']>()
const busy=ref(false)
const error=ref('')
let request:AbortController|undefined
function clear(){
  request?.abort()
  request=undefined
  progress.value=undefined
  busy.value=false
  error.value=''
}
watch(input,clear,{flush:'sync'})
watch(()=>[props.siteId,props.launchId,props.initialId],()=>{clear();input.value=props.initialId??''},{flush:'sync'})
onDeactivated(clear)
onBeforeUnmount(clear)
function bound(){
  const scope=getRuntimeConfig().integerPersistentReadOnly
  return scope?.siteId===props.siteId && scope.launchId===props.launchId
}
async function query(){
  clear()
  const id=input.value.trim()
  if(!/^[1-9]\d{0,18}$/.test(id)||BigInt(id)>9223372036854775807n){
    error.value='请输入有效的整数父任务编号。'
    return
  }
  const current=request=new AbortController()
  busy.value=true
  try{
    if(!bound())throw Error()
    const params=new URLSearchParams({site_id:props.siteId,requested_launch_id:props.launchId})
    const result=await apiRequest<Result>('/api/v2/integer/tasks/'+id+'?'+params,{signal:current.signal,coalesce:false})
    if(request!==current)return
    const t=result.task
    if(!bound()||integerQuickPingIdText(result.site_id)!==props.siteId||result.launch_id!==props.launchId
      ||integerQuickPingIdText(t.task_id)!==id||t.operation!=='FIT_AP_OPTICAL_PARENT'||t.session_id!==null
      ||!verified(t.batch))throw Error()
    progress.value=t
  }catch{
    if(request===current)error.value='无法核验该轨旁父任务。请检查当前局点和父任务编号。'
  }finally{
    if(request===current)busy.value=false
  }
}
function status(task:Result['task']){
  if(task.batch.counts.drain_unconfirmed)return labels.DRAIN_UNCONFIRMED
  const value=task.business_status??task.state
  if(value==='SUCCESS' && (task.state!=='COMPLETED'||task.batch.counts.observed!==task.batch.counts.total))return '未确认'
  return Object.hasOwn(labels,value)?labels[value]:'未确认'
}
</script>
<template>
  <details :open="!!initialId">
    <summary>轨旁光衰父任务进度</summary>
    <form @submit.prevent="query">
      <label>局点 {{ siteId }} · 父任务编号 <input v-model="input" inputmode="numeric" placeholder="整数 Task ID" /></label>
      <el-button native-type="submit" :disabled="busy || !input.trim()">查询进度</el-button>
    </form>
    <p v-if="busy" role="status">正在读取子任务进度…</p>
    <p v-if="error" role="alert">{{error}}</p>
    <template v-if="progress">
      <p>Task {{progress.task_id}} · {{ status(progress) }} {{progress.batch.cancel_requested ? '· 已请求取消' : ''}}</p>
      <div class="progress-table">
        <table class="v2-task-table">
          <thead><tr><th>来源</th><th v-for="label in columns" :key="label">{{label}}</th></tr></thead>
          <tbody>
            <tr><th>合计</th><td v-for="k in keys" :key="k">{{progress.batch.counts[k]}}</td></tr>
            <tr v-for="(group,op) in progress.batch.by_operation" :key="op">
              <th>{{Object.hasOwn(operations,op)?operations[op]:op}}</th><td v-for="k in keys" :key="k">{{group[k]}}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </details>
</template>
<style scoped>
.progress-table { overflow-x:auto; }
th, td { padding:var(--nc-space-2); white-space:nowrap; text-align:start; }
</style>
