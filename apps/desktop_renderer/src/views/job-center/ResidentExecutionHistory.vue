<script setup lang="ts">
import { onBeforeUnmount, onDeactivated, ref, shallowRef, watch } from 'vue'
import { apiRequest } from '../../api/client'
import { getRuntimeConfig } from '../../platform/runtime'
import { verifiedCursorTrail } from '../devices/verifiedCursorTrail'

const props = defineProps<{ siteId:string; launchId:string }>()
const sources:Record<string,string> = {
  QUICK_PING:'Quick Ping', HEARTBEAT:'Heartbeat', SWITCH:'交换机', FIT_AP_OPTICAL:'FIT-AP 光衰',
  AC_FIT_AP_RESOURCES:'AC 资源', SYSLOG:'Syslog', MR_MESH_LINK:'MR Mesh-Link', AC_MESH_LINK:'AC Mesh-Link',
}
const states:Record<string,string> = {
  COMPLETED:'已结束', PARTIAL:'部分完成', FAILED:'失败', CANCELLED:'已取消', RUNNING:'执行中',
  DRAIN_UNCONFIRMED:'排空未确认', UNCONFIRMED:'未确认', ADMITTED:'已接纳',
}
type Task = {task_id:string;session_id:string;operation:string;state:string;outcome:string|null;failure_reason:string|null;
  history:null|{fact_count:number|null;raw_receipt_sha256:string|null}}
type Execution = {execution_key:string;activation_sequence:string;origin_launch_id:string;plan_generation:string;
  source:string;round_number:number|null;parent_task_id:string|null;run_id:string|null;state:string;
  failure_reason:string|null;started_at_ns:string|null;completed_at_ns:string|null;tasks:Task[]}
type Page = {site_id:string;launch_id:string;plan_generation:string|null;items:Execution[];
  next_cursor:string|null;unindexed_sources:string[]}
const generation = ref('')
const page = shallowRef<Page>()
const cursors = ref<string[]>([])
const busy = ref(false)
const error = ref('')
let request:AbortController|undefined
function clear(){
  request?.abort()
  request=undefined
  page.value=undefined
  cursors.value=[]
  busy.value=false
  error.value=''
}
watch(generation, clear, {flush:'sync'})
watch(()=>[props.siteId,props.launchId],()=>{generation.value='';clear()},{flush:'sync'})
onBeforeUnmount(clear)
onDeactivated(clear)
function bound(){
  const scope=getRuntimeConfig().integerPersistentReadOnly
  return scope?.siteId===props.siteId && scope.launchId===props.launchId
}
function id(value:unknown):value is string {
  return typeof value==='string' && /^[1-9]\d{0,18}$/.test(value) && BigInt(value)<=9223372036854775807n
}
function time(ns:string|null){
  return id(ns) ? new Date(Number(BigInt(ns)/1000000n)).toISOString().replace('T',' ') : '未记录'
}
function state(value:string){ return Object.hasOwn(states,value) ? states[value] : '未知' }
function verified(result:Page, filter:string|null, cursor?:string){
  if(result.site_id!==props.siteId || result.launch_id!==props.launchId || result.plan_generation!==filter
    || !Array.isArray(result.items) || result.items.length>20 || !Array.isArray(result.unindexed_sources)
    || result.unindexed_sources.some(source=>!Object.hasOwn(sources,source))
    || new Set(result.items.map(row=>row.execution_key)).size!==result.items.length)return false
  const next=result.next_cursor
  if(next!==null && (typeof next!=='string' || next===cursor || !next.startsWith('v1.'+props.siteId+'.'+(filter??'0')+'.')
    || !/^v1\.\d{1,19}\.\d{1,19}\.\d{1,19}\.[0-7]\.\d{1,19}$/.test(next)))return false
  return result.items.every(row=>id(row.plan_generation) && (!filter || row.plan_generation===filter)
    && id(row.activation_sequence) && Object.hasOwn(sources,row.source)
    && row.execution_key.startsWith(row.activation_sequence+'.'+row.source+'.')
    && id(row.execution_key.split('.')[2]) && row.execution_key.split('.').length===3
    && /^[a-f0-9]{32}$/.test(row.origin_launch_id)
    && (row.parent_task_id===null || id(row.parent_task_id)) && (row.run_id===null || id(row.run_id) || (['SWITCH','AC_FIT_AP_RESOURCES'].includes(row.source) && /^[a-f0-9]{32}$/.test(row.run_id)))
    && (row.round_number===null || Number.isSafeInteger(row.round_number) && row.round_number>0)
    && Array.isArray(row.tasks) && row.tasks.every(t=>id(t.task_id) && id(t.session_id)
      && (t.history===null || (t.history.fact_count===null || Number.isSafeInteger(t.history.fact_count) && t.history.fact_count>=0)
        && (t.history.raw_receipt_sha256===null || /^[a-f0-9]{64}$/.test(t.history.raw_receipt_sha256)))))
}
async function load(cursor?:string){
  if(busy.value)return
  const filter=generation.value.trim()||null
  if(filter && !id(filter)){error.value='请输入有效的方案代次。';return}
  const current=request=new AbortController()
  busy.value=true
  error.value=''
  try {
    if(!bound())throw Error()
    const query=new URLSearchParams({site_id:props.siteId,launch_id:props.launchId,limit:'20'})
    if(filter)query.set('plan_generation',filter)
    if(cursor)query.set('cursor',cursor)
    const result=await apiRequest<Page>('/api/v2/integer/unattended/plan/executions?'+query,
      {signal:current.signal,coalesce:false})
    if(request!==current)return
    if(!bound() || !verified(result,filter,cursor))throw Error()
    cursors.value=verifiedCursorTrail(cursors.value,cursor)
    page.value=result
  }catch{
    if(request===current){
      if(!bound())clear()
      error.value='执行记录无法核验。'+(page.value?'当前仍显示上次读取的记录。':'请核对局点和方案代次。')
    }
  }finally{if(request===current)busy.value=false}
}
</script>
<template>
  <details data-testid="resident-history">
    <summary>驻留计划执行历史</summary>
    <form @submit.prevent="load()">
      <label>局点 {{siteId}} · 方案代次 <input v-model="generation" inputmode="numeric" placeholder="全部代次" /></label>
      <el-button native-type="submit" :disabled="busy">查询执行记录</el-button>
    </form>
    <p v-if="busy" role="status">正在读取执行记录…</p>
    <p v-if="error" role="alert">{{error}}</p>
    <template v-if="page">
      <p v-if="page.unindexed_sources.length">缺少执行索引，无法确认是否有记录：{{page.unindexed_sources.map(s=>sources[s]).join('、')}}</p>
      <p v-if="!page.items.length">当前范围没有可核验的执行记录。</p>
      <details v-for="row in page.items" :key="row.execution_key">
        <summary>代次 {{row.plan_generation}} · 启动序号 {{row.activation_sequence}} · {{sources[row.source]}}
          <span v-if="row.round_number!==null"> · 第 {{row.round_number}} 轮</span>
          <span v-if="row.run_id"> · Run {{row.run_id}}</span>
          <span v-if="row.parent_task_id"> · 父任务 {{row.parent_task_id}}</span>
          · {{state(row.state)}} · {{row.tasks.length}} 个任务 {{row.failure_reason}}
        </summary>
        <p>开始 UTC {{time(row.started_at_ns)}} · 结束 UTC {{time(row.completed_at_ns)}}</p>
        <ul>
          <li v-for="task in row.tasks" :key="task.task_id">{{task.operation}} · Task {{task.task_id}} / Session {{task.session_id}}
            · {{state(task.state)}} · {{task.outcome??'结果未知'}} {{task.failure_reason}}
            <span v-if="task.history"> · 事实 {{task.history.fact_count??'未知'}} · {{task.history.raw_receipt_sha256?'有 Raw 回执':'无 Raw 回执'}}</span>
            <span v-else> · 无已核验 History</span>
          </li>
        </ul>
      </details>
      <span>第 {{cursors.length+1}} 页</span>
      <el-button v-if="cursors.length" :disabled="busy" @click="load(cursors.at(-2))">上一页</el-button>
      <el-button v-if="page.next_cursor" :disabled="busy" @click="load(page.next_cursor)">下一页</el-button>
    </template>
  </details>
</template>
<style scoped>
summary { cursor:pointer; padding-block:var(--nc-space-1); }
ul { max-height:16rem; overflow:auto; }
</style>
