<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { getRuntimeConfig } from '../../platform/runtime'
import { apiRequest } from '../../api/client'
import { getIntegerSyslogConfig, type IntegerSyslogSavedListener } from '../../api/v2IntegerSyslog'
import { getIntegerSavedUnattendedPlan, type IntegerUnattendedScope } from '../../api/v2IntegerUnattended'

const props = defineProps<{ scope: IntegerUnattendedScope; blocked: boolean }>()
const emit = defineEmits<{ changed: []; pending: [boolean] }>()
const actions = {pause:'暂停计划',resume:'按已保存方案启动或恢复',delete:'删除已保存方案'}
type Action = keyof typeof actions
const states = {READY:'已保存',ACTIVE:'运行中',STARTING:'启动中',PAUSE_PENDING:'暂停排空中',
  STOP_PENDING:'停止排空中',PAUSED:'已暂停',STOPPED:'已停止',BLOCKED:'无法核验',ABSENT:'无已保存方案'}
type Management = {state:keyof typeof states; plan_generation:string|null; action_token:string|null;
  can_pause:boolean; can_resume:boolean; can_delete:boolean}
const saved = ref<Awaited<ReturnType<typeof getIntegerSavedUnattendedPlan>>>()
const management = ref<Management>()
const listener = ref<IntegerSyslogSavedListener>()
const confirm = ref<Action>()
const busy = ref(false)
const notice = ref('')
const failure = ref('')
const targets = computed(() => {
  const p = saved.value?.plan
  if (!p) return []
  return [
    ...p.quick_ping_targets.map(row => ({source:'Quick Ping', row})),
    ...p.heartbeat_targets.map(row => ({source:'Heartbeat', row})),
    ...(p.mr_mesh_targets ?? []).map(row => ({source:'MR Mesh-Link', row})),
    ...(p.ac_resource_targets ?? []).map(row => ({source:'AC 资源', row})),
    ...(p.switch_targets ?? []).map(row => ({source:row.operation, row})),
    ...(p.fit_ap_optical_targets ?? []).map(row => ({source:'FIT-AP 光衰', row})),
    ...(p.ac_mesh_targets ?? []).map(row => ({source:'AC Mesh-Link', row})),
  ]
})
let request: AbortController | undefined
function clearReview() {
  saved.value = undefined
  listener.value = undefined
  management.value = undefined
  confirm.value = undefined
}
function reset() {
  request?.abort()
  request = undefined
  busy.value = false
  emit('pending', false)
  notice.value = failure.value = ''
  clearReview()
}
watch(() => [props.scope.siteId, props.scope.launchId], reset, {flush:'sync'})
onBeforeUnmount(reset)
const digest = (v:unknown) => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v) && v.length === 64
async function review() {
  if (busy.value || props.blocked) return
  reset()
  const scope = props.scope
  const current = request = new AbortController()
  busy.value = true
  try {
    const value = await getIntegerSavedUnattendedPlan(scope, current.signal)
    if (request !== current) return
    const m = (value as typeof value & {management?:Management}).management
    if (!m || !Object.hasOwn(states,m.state) || typeof m.state !== 'string'
        || [m.can_pause,m.can_resume,m.can_delete].some(v => typeof v !== 'boolean')
        || (value.plan && (typeof m.plan_generation !== 'string' || !/^[1-9]\d*$/.test(m.plan_generation)))
        || (value.plan === null) !== (m.state === 'ABSENT') && m.state !== 'BLOCKED') throw Error()
    saved.value = value
    management.value = m
    if (m.can_resume && value.plan?.syslog) {
      const config = await getIntegerSyslogConfig(String(scope.siteId),scope.launchId,current.signal)
      if (request !== current) return
      const l = config.saved_listener
      if (config.model !== 'netconsole-v2-integer' || config.schema_version !== 1
          || String(config.site_id) !== String(scope.siteId) || config.launch_id !== scope.launchId
          || !l || !digest(l.revision) || typeof l.address !== 'string' || !l.address
          || !Number.isInteger(l.port) || l.port < 1 || l.port > 65535
          || typeof l.tcp_enabled !== 'boolean' || typeof l.udp_enabled !== 'boolean'
          || !(l.tcp_enabled || l.udp_enabled)) throw Error()
      listener.value = l
    }
  } catch {
    if (request === current) failure.value = management.value ? '监听配置未核实，不能恢复。' : '无法核验驻留计划，请刷新。'
  } finally {
    if (request === current) busy.value = false
  }
}
function allowed(action:Action) {
  const m = management.value
  const plan = saved.value?.plan
  if (!m || !plan || !digest(m.action_token) || !digest(saved.value?.revision)
      || busy.value || props.blocked) return false
  if (action === 'pause') return m.can_pause && ['ACTIVE','STARTING','PAUSE_PENDING'].includes(m.state)
  if (!['READY','STOPPED','PAUSED'].includes(m.state)) return false
  return action === 'delete' ? m.can_delete : m.can_resume && (!plan.syslog || !!listener.value)
    && targets.value.every(item => item.row.state === 'READY')
}
async function submit(action:Action) {
  if (!allowed(action) || action !== confirm.value) return
  const {siteId,launchId} = props.scope
  const binding = getRuntimeConfig().integerPersistentReadOnly
  if (!binding || binding.siteId !== String(siteId) || binding.launchId !== launchId) {
    clearReview()
    failure.value = '局点已变化，请重新核对。'
    return
  }
  const params = new URLSearchParams({site_id:String(siteId),launch_id:launchId})
  const body = {expected_revision:saved.value!.revision, action_token:management.value!.action_token,
    ...(action === 'resume' ? {syslog_revision:listener.value?.revision ?? null} : {})}
  const current = request = new AbortController()
  clearReview()
  busy.value = true
  failure.value = notice.value = ''
  emit('pending',true)
  try {
    const path = '/api/v2/integer/unattended/plan' + (action === 'delete' ? '' : '/' + action)
    const result = await apiRequest<{model:string;schema_version:number;start_results?:Array<{owner:string;status:string}>;site_id:string|number;launch_id:string;revision:string|null;management:Management;plan:unknown}>(
      path + '?' + params, {method:action === 'delete' ? 'DELETE' : 'POST', body:JSON.stringify(body),
        signal:current.signal, coalesce:false})
    if (current !== request) return
    if (result.model !== 'netconsole-v2-integer' || result.schema_version !== 1
        || String(result.site_id) !== String(siteId) || result.launch_id !== launchId
        || (action === 'delete' ? result.plan !== null || result.revision !== null || result.management.state !== 'ABSENT'
          : result.revision !== body.expected_revision || !result.plan)) throw Error()
    if (action === 'resume') {
      const outcomes = result.start_results
      if (!Array.isArray(outcomes) || !outcomes.length || outcomes.some(item => item.status !== 'ACCEPTED')) {
        notice.value = '启动结果含未确认、未启动或保留的来源，请核对统一状态与任务记录。'
        return
      }
    }
    notice.value = action === 'delete' ? '已删除保存的方案。'
      : action === 'pause' && result.management.state === 'PAUSED' ? '计划已暂停。'
      : action === 'pause' ? '暂停已受理，请刷新核对排空状态。' : '启动请求已受理，请核对各来源实际结果。'
  } catch {
    if (current === request) failure.value = '操作未确认，请刷新计划和统一状态后再核对，勿重复提交。'
  } finally {
    if (current === request) {
      busy.value = false
      emit('pending',false)
      emit('changed')
    }
  }
}
</script>
<template>
  <section aria-label="驻留计划管理">
    <el-button :disabled="busy || blocked" @click="review">核对驻留计划</el-button>
    <span v-if="busy" role="status">请求处理中…</span>
    <span v-if="notice" role="status">{{ notice }}</span>
    <span v-if="failure" role="alert">{{ failure }}</span>
    <template v-if="management">
      <span>局点 {{ scope.siteId }} · {{ states[management.state] }}</span>
      <template v-if="saved?.plan">
        <span> · 方案代次 {{ management.plan_generation }} · {{ saved.plan.period_seconds ? '轮间等待 '+saved.plan.period_seconds+' 秒' : '无周期' }}</span>
        <p v-if="saved.plan.syslog">Syslog {{ listener ? listener.address+':'+listener.port+' '+(listener.tcp_enabled?'TCP ':'')+(listener.udp_enabled?'UDP':'') : '已选' }}</p>
        <ul v-if="targets.length" class="targets">
          <li v-for="({source,row},i) in targets" :key="i">{{ source }} · {{ row.device_name }} #{{ row.device_id }} · {{ row.address }} #{{ row.address_id }} {{ row.state === 'READY' ? '' : '未核实' }}</li>
        </ul>
        <template v-if="!confirm">
          <el-button v-for="(label,action) in actions" :key="action" :disabled="!allowed(action)" @click="confirm=action">{{ label }}</el-button>
        </template>
        <template v-else>
          <span>仅操作已保存方案，未保存的表单修改不参与。{{ confirm==='delete' ? '删除后需重新配置。' : '' }}</span>
          <el-button :disabled="!allowed(confirm)" @click="submit(confirm)">确认{{ actions[confirm] }}</el-button>
          <el-button @click="confirm=undefined">取消</el-button>
        </template>
      </template>
    </template>
  </section>
</template>
<style scoped>
.targets { max-height: 10rem; overflow: auto; }
</style>
