<script setup lang="ts">
// Context glue only. The existing mature business pages own all native
// requests and rendering; the legacy parent and its pollers are not mounted.
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { t } from '../../i18n/runtime'
import GroundResidentActions from './GroundResidentActions.vue'
import GroundNativeStartPlan from './GroundNativeStartPlan.vue'
import GroundNativeLiveSummary from './GroundNativeLiveSummary.vue'
import GroundNativeResources from './GroundNativeResources.vue'
import { provideGroundContext } from './useGroundUnattended'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { ApiRequestError } from '../../api/client'
import { getIntegerUnattendedStatus, getIntegerUnattendedTasks, isExactGroundSyslogTerminalRecovery, stopIntegerUnattended, stopIntegerUnattendedFinitePlan, stopIntegerSyslogRun } from '../../api/v2IntegerUnattended'
import type { IntegerUnattendedStatus, IntegerUnattendedTasks, UnattendedOwner } from '../../api/v2IntegerUnattended'

const props = defineProps<{ initialTab?: string }>()
const QuickPing = defineAsyncComponent(() => import('./QuickPingPage.vue'))
const Heartbeat = defineAsyncComponent(() => import('./HeartbeatPage.vue'))
const AcMesh = defineAsyncComponent(() => import('./AcMeshLinkPage.vue'))
const MrMesh = defineAsyncComponent(() => import('./MrMeshLinkPage.vue'))
const Syslog = defineAsyncComponent(() => import('./SyslogPage.vue'))
const Unavailable = defineAsyncComponent(() => import('../V2ProductUnavailableView.vue'))
const {
  activeTab, pageVisible, pageActivated, trains, pingTargets, trainColumns, pingColumns,
  trainTableMaxHeight, pingTableMaxHeight, trainFilter, pingFilter, locationStats,
  groundStatusLabel, statusType, endpoint, endpointRadioTooltip, groundControlSourceLabel,
} = provideGroundContext('native')
watch(() => props.initialTab, (tab) => { activeTab.value = tab || '' }, { immediate: true, flush: 'sync' })
const active = computed(() => pageVisible.value && pageActivated.value)
const route = useRoute(), router = useRouter()
const nativeTabs = ['quick-ping', 'heartbeat', 'syslog', 'ac-mesh-link', 'mr-mesh-link'] as const
const supportedTab = computed(() => nativeTabs.some(tab => tab === props.initialTab))
const tabRevision = ref(0)
const unattendedStatus = ref<IntegerUnattendedStatus>()
const unattendedTasks = ref<IntegerUnattendedTasks>()
const unattendedError = ref('')
const unattendedTaskError = ref('')
const unattendedBusy = ref<'refresh' | 'stop' | ''>('')
let unattendedRequest: AbortController | undefined
let unattendedTaskRequest: AbortController | undefined
let unattendedTimer: ReturnType<typeof setInterval> | undefined
let unattendedStatusFailure: 'transient' | 'definitive' | undefined
let removeUnattendedRuntimeListener: (() => void) | undefined
const unattendedRuntimeAvailable = ref(true)
const unattendedStopRequestedFor = ref('')
const managementPending = ref(false)
const aggregatePending = ref(false)
function unattendedScope() {
  const scope = getRuntimeConfig().integerPersistentReadOnly
  const site = activeSiteContext.value
  if (!unattendedRuntimeAvailable.value || !scope || siteContextState.value !== 'ready'
    || site?.siteId !== scope.siteId || site.revision !== scope.launchId) return undefined
  return scope
}
function currentUnattendedRequest(scope: NonNullable<ReturnType<typeof unattendedScope>>, request: AbortController): boolean {
  const current = unattendedScope()
  return request === unattendedRequest && !request.signal.aborted
    && current?.siteId === scope.siteId && current.launchId === scope.launchId
}
function cancelUnattendedTaskRead():void {
  unattendedTaskRequest?.abort()
  unattendedTaskRequest=undefined
}
function resetUnattended(message = ''): void {
  unattendedRequest?.abort()
  unattendedRequest = undefined
  unattendedStatusFailure = undefined
  cancelUnattendedTaskRead()
  unattendedBusy.value = ''
  unattendedStatus.value = undefined; unattendedTasks.value = undefined
  unattendedError.value = message;unattendedTaskError.value=''
}
function applyUnattendedStatus(status: IntegerUnattendedStatus): void {
  // Once native shutdown begins the launch cannot reopen admission. Never
  // let a delayed read erase the Host's terminal-for-launch acknowledgement.
  const previous = unattendedStatus.value
  if (previous?.terminal_for_launch && (!status.terminal_for_launch
    || (previous.state === 'DRAINED' || previous.state === 'DRAIN_FAILED') && previous.state !== status.state
      && !isExactGroundSyslogTerminalRecovery(previous, status))) {
    throw new Error('Host 无人值守终止状态不一致，未确认当前状态')
  }
  unattendedStatus.value = status
  unattendedStatusFailure = undefined
}
function isTransientStatusFailure(cause: unknown): boolean {
  return cause instanceof ApiRequestError && ([502, 503, 504].includes(cause.status)
    || cause.status === 0 && ['CONNECTION_RESET', 'BACKEND_CONNECTION_INTERRUPTED', 'BACKEND_RESTARTED',
      'REQUEST_TIMEOUT', 'RAW_QUERY_TIMEOUT'].includes(cause.code))
}
async function readUnattendedStatus(
  scope: NonNullable<ReturnType<typeof unattendedScope>>, request: AbortController,
): Promise<void> {
  try {
    const status=await getIntegerUnattendedStatus(scope,request.signal)
    if(!currentUnattendedRequest(scope,request))return
    applyUnattendedStatus(status)
    if(status.terminal_for_launch||unattendedError.value!=='V2 无人值守停止未确认，请核对状态。')unattendedError.value=''
  }catch(cause){
    if(!currentUnattendedRequest(scope,request))return
    unattendedStatusFailure = isTransientStatusFailure(cause) ? 'transient' : 'definitive'
    // Keep a verified terminal receipt even if a follow-up cannot read it.
    if(!unattendedStatus.value?.terminal_for_launch)unattendedStatus.value=undefined
    unattendedError.value ||= cause instanceof Error&&cause.message==='Host 无人值守终止状态不一致，未确认当前状态'
      ? cause.message : 'V2 无人值守状态暂不可读取，请刷新确认。'
  }
}
async function refreshUnattendedTasks(scope:NonNullable<ReturnType<typeof unattendedScope>>):Promise<void>{
  if(unattendedTaskRequest)return
  const request=unattendedTaskRequest=new AbortController()
  unattendedTaskError.value=''
  const current=()=>{
    const selected=unattendedScope()
    return request===unattendedTaskRequest&&!request.signal.aborted
      && selected?.siteId===scope.siteId&&selected.launchId===scope.launchId
  }
  try{
    const tasks=await getIntegerUnattendedTasks(scope,request.signal)
    if(current())unattendedTasks.value=tasks
  }catch{
    if(current()){unattendedTasks.value=undefined;unattendedTaskError.value='统一任务证据暂不可读取，请刷新确认。'}
  }finally{if(request===unattendedTaskRequest)unattendedTaskRequest=undefined}
}
async function refreshUnattended(preserveError=false): Promise<void> {
  // Only a native stop POST excludes another stop. Ancillary task reads have
  // their own cancellable lifetime and must not delay status application.
  if (unattendedBusy.value) return
  const scope = unattendedScope()
  if (!scope) { resetUnattended(); return }
  const request = unattendedRequest = new AbortController()
  unattendedBusy.value = 'refresh'
  if(!preserveError)unattendedError.value = ''
  void refreshUnattendedTasks(scope)
  try { await readUnattendedStatus(scope, request) }
  finally {
    if (request === unattendedRequest) { unattendedRequest = undefined; unattendedBusy.value = '' }
  }
}
async function stopUnattended(): Promise<void> {
  const scope = unattendedScope()
  if (!scope || !unattendedCanStop.value) return
  // A real user stop must take precedence over both read-only requests. The
  // old callbacks cannot overwrite this stop receipt, even if abort arrives
  // after a response was sent by the Backend.
  unattendedRequest?.abort()
  cancelUnattendedTaskRead()
  const request = unattendedRequest = new AbortController()
  unattendedStopRequestedFor.value = `${scope.siteId}/${scope.launchId}`
  unattendedBusy.value = 'stop'; unattendedError.value = ''; unattendedTaskError.value=''; unattendedTasks.value = undefined
  try {
    const status = await stopIntegerUnattended(scope, request.signal)
    if (!currentUnattendedRequest(scope, request)) return
    if (!status.terminal_for_launch) throw new Error('Host 未确认无人值守停止请求')
    applyUnattendedStatus(status)
  } catch {
    if (!currentUnattendedRequest(scope, request)) return
    // A failed response is not proof of failure or of shutdown. Re-read Host
    // state, including durable-finalization failure reported as HTTP 503.
    unattendedError.value = 'V2 无人值守停止未确认，请核对状态。'
  } finally {
    if (request === unattendedRequest) {
      unattendedRequest = undefined; unattendedBusy.value = ''
      // Do not hold the next explicit drain attempt behind a follow-up read.
      // The terminal receipt (if any) remains the authoritative UI state.
      void refreshUnattended(true)
    }
  }
}
async function stopFinitePlan():Promise<void> {
  const scope=unattendedScope(),cycle=unattendedStatus.value?.cycle
  if(!scope||!cycle?.local_stop_available||!cycle.generation||unattendedBusy.value==='stop')return
  unattendedRequest?.abort()
  cancelUnattendedTaskRead()
  const request=unattendedRequest=new AbortController()
  unattendedBusy.value='stop';unattendedError.value=''
  try{
    const status=await stopIntegerUnattendedFinitePlan(scope,cycle.generation,request.signal)
    if(currentUnattendedRequest(scope,request)) applyUnattendedStatus(status)
  }catch{
    if(currentUnattendedRequest(scope,request))unattendedError.value='本监测计划停止未确认，请刷新或继续确认排空。'
  }finally{
    if(request===unattendedRequest){unattendedRequest=undefined;unattendedBusy.value='';void refreshUnattended(true)}
  }
}
async function stopGroundSyslog(retryTerminal = false):Promise<void> {
  const scope=unattendedScope(),status=unattendedStatus.value
  const current=status?.ground_syslog_run
  const recovery=status?.ground_syslog_terminal_recovery
  const target=retryTerminal ? (status?.state==='DRAIN_FAILED' && recovery?.state==='RETRY_AVAILABLE' ? recovery : undefined)
    : (current?.state!=='ARCHIVED' ? current : undefined)
  if(!scope||!target||unattendedBusy.value==='stop')return
  unattendedRequest?.abort()
  cancelUnattendedTaskRead()
  const request=unattendedRequest=new AbortController()
  unattendedBusy.value='stop';unattendedError.value=''
  try{
    const result=await stopIntegerSyslogRun(scope,String(target.run_id),String(target.session_id),request.signal)
    if(!currentUnattendedRequest(scope,request))return
    if(result.archive_confirmed && !retryTerminal && current && unattendedStatus.value?.ground_syslog_run===current)
      unattendedStatus.value={...unattendedStatus.value,ground_syslog_run:{...current,state:'ARCHIVED'}}
    else if(!result.archive_confirmed)unattendedError.value='该 Syslog 仍在排空或归档尚未确认，请继续核对。'
  }catch{
    if(currentUnattendedRequest(scope,request))unattendedError.value='本计划 Syslog 停止归档尚未确认，请刷新状态。'
  }finally{
    if(request===unattendedRequest){unattendedRequest=undefined;unattendedBusy.value='';void refreshUnattended(true)}
  }
}
async function openHistoryReplay(): Promise<void> {
  await router.push({
    name: 'ground-unattended-replay',
    query: { from: 'unattended', tab: 'playback' },
  })
}
const stopRequestedForCurrentScope = computed(()=>{
  const scope=unattendedScope()
  return !!scope&&unattendedStopRequestedFor.value===`${scope.siteId}/${scope.launchId}`
})
const unattendedCanStop = computed(() => unattendedBusy.value !== 'stop' && !!unattendedScope()
  && (['OPEN', 'DRAIN_PENDING'].includes(unattendedStatus.value?.state || '')
      || !unattendedStatus.value&&stopRequestedForCurrentScope.value))
const aggregateScope = computed(() => unattendedScope())
const cycleReserved = computed(() => {
  const cycle = unattendedStatus.value?.cycle
  return !!(cycle?.active || cycle?.local_stop_pending || cycle?.local_stop_available)
})
const unattendedStartBlocked = computed(() => {
  const status = unattendedStatus.value
  return managementPending.value || aggregatePending.value || !!status?.aggregate_request_pending || cycleReserved.value || unattendedBusy.value === 'stop' || status?.state !== 'OPEN'
    || unattendedStopRequestedFor.value === `${status.site_id}/${status.launch_id}`
})
function independentStartBlocked(owner:'quick_ping'|'heartbeat'|'syslog'):boolean {
  if(!unattendedStartBlocked.value)return false
  const status=unattendedStatus.value
  if(!status||status.state!=='OPEN'||aggregatePending.value||status.aggregate_request_pending||unattendedBusy.value==='stop'
    ||stopRequestedForCurrentScope.value||!cycleReserved.value)return true
  // Only the current Host reservation releases the independent page;
  // unknown/older status contracts remain conservatively blocked.
  if(owner==='syslog'){
    const ownership=status.cycle?.syslog_ownership
    return ownership!=='NONE'&&ownership!=='RETAINED_INDEPENDENT'
  }
  const reserved=status.aggregate_reserved_owners
  return !reserved||reserved.includes(owner)
}
const unattendedStateLabel = computed(() => {
  const status = unattendedStatus.value
  if (status?.state === 'OPEN') {
    if(status.cycle?.local_stop_pending)return '本监测计划排空中 · 其他业务不受影响'
    if(status.aggregate_request_pending)return '统一采集启动处理中'
    const states = Object.values(status.owners).filter(owner => owner.configured).map(owner => owner.state)
    const live = states.includes('RUNNING') || status.owners.syslog.state === 'PARTIAL'
    const processing = states.includes('BUSY') || states.includes('OWNED')
    const waiting = states.includes('QUEUED')
    const finitePartial = (['quick_ping', 'heartbeat'] as const).some(key => status.owners[key].state === 'PARTIAL')
    if (states.includes('DRAIN_UNCONFIRMED')) return '存在排空未确认'
    if (status.cycle?.state === 'FAILED') return live ? '续轮暂停 · 仍有业务运行' : processing || waiting ? '续轮暂停 · 仍有业务处理中' : '续轮暂停 · 请核对结果'
    if (status.cycle?.active && status.cycle.state === 'WAITING') return live ? '等候下一轮 · 仍有业务运行' : '等候下一轮'
    if (status.cycle?.active && status.cycle.state === 'RUNNING' && !live) return waiting ? '本轮等待采集资源' : '本轮处理中'
    if (status.owners.syslog.state === 'PARTIAL') return '部分运行'
    if (live) return finitePartial || states.includes('FAILED') ? '运行中 · 存在未完整结束业务' : '运行中'
    if (waiting) return '等待采集资源'
    if (processing) return '任务处理中'
    if (states.includes('FAILED')) return '存在失败业务'
    if (finitePartial) return '本轮部分结束'
    return '任务准入开放'
  }
  return ({ EMPTY: '未配置', DRAIN_PENDING: '停止中', DRAINED: '已停止', DRAIN_FAILED: '停止失败' } as Record<string, string>)[status?.state || ''] || '未读取'
})
const heartbeatBatchReason = (reason:string|null)=>({STOPPED_BEFORE_DISPATCH:'停止前未派发',
  STOPPED_BEFORE_ADMISSION:'停止前未接纳',WAITING_FOR_QUICK_PING_DEVICE:'等待同设备快速 Ping 完成（尚未接纳）',WAITING_FOR_SHARED_SLOT:'等待共享采集资源（尚未接纳）',ADMISSION_REJECTED:'资源准入拒绝',QUEUE_START_DEADLINE:'排队超时',
  RESOURCE_OR_STOP_BEFORE_DISPATCH:'资源或停止阻止派发',BATCH_HALTED:'本轮未继续接纳',RESOURCE_HOLD:'资源不足',
  RESOURCE_STOP:'资源约束',ALREADY_ACTIVE:'设备正在采集',SATURATED:'队列资源已满',
  WINDOW_FAILED:'窗口失败',DISPATCH_FAILED:'派发失败',NATIVE_EXIT_UNCONFIRMED:'原生退出未确认',
} as Record<string,string>)[reason || ''] || (reason ? '请核对当前状态' : '')
const heartbeatBatchLabel = (state:string)=>({NOT_STARTED:'未启动',QUEUED:'排队',RUNNING:'采集中',COMPLETED:'已完成',
  PARTIAL:'已结束部分窗口',CANCELLED:'已取消',UNCONFIRMED:'未确认',DRAIN_UNCONFIRMED:'排空未确认'} as Record<string,string>)[state] || '未确认'
const cycleStateLabel = computed(() => ({
  IDLE:'未启动',RUNNING:'本轮处理中',WAITING:'等候下一轮',STOPPING:'停止并排空中',STOPPED:'已停止',FAILED:'续轮暂停',
}[unattendedStatus.value?.cycle?.state || 'IDLE']))
function cycleTime(value: unknown) {
  if (typeof value !== 'string' || !/^[1-9]\d{18}$/.test(value)) return '未知'
  return new Date(Number(value.slice(0, 13))).toISOString().replace('T', ' ').replace('Z', ' UTC')
}
const cycleResultLabel = (state:string) => ({COMPLETED:'轮次已完成',PARTIAL:'批次未完整结束，请核对结果',CANCELLED:'已取消',UNCONFIRMED:'未确认',QUEUED:'等待首轮采集结果'} as Record<string,string>)[state] || '未确认'
const cycleFaultLabel = computed(() => ({
  RESOURCE_HOLD:'磁盘资源不足',SOURCE_UNAVAILABLE:'当前采集来源不可用',LEASE_ENDED:'局点运行租约结束',
  ROUND_UNCONFIRMED:'轮次未确认',HEARTBEAT_WINDOW_FAILED:'Heartbeat 窗口失败',
  QUICK_PING_ROUND_INCOMPLETE:'快速 Ping 批次未完整结束',WORKER_START_FAILED:'续轮未启动',
  AC_RESOURCE_ROUND_INCOMPLETE:'AC 资源批次未完整观测，已暂停自动续轮',
  SWITCH_ROUND_INCOMPLETE:'交换机采集批次未完整观测',
  SWITCH_ROUND_UNCONFIRMED:'交换机采集轮次未确认',
  OPTICAL_ROUND_UNCONFIRMED:'轨旁 FIT-AP 光衰轮次未确认',
  OPTICAL_ADMISSION_ENDED:'轨旁 FIT-AP 光衰采集资格已失效',
  AC_MESH_PLAN_CHANGED:'AC Mesh-Link 采集方案已变更',
  AC_MESH_CYCLE_CHANGED:'AC Mesh-Link 周期身份不一致',
  AC_MESH_ROUND_INCOMPLETE:'AC Mesh-Link 轮次未完整结束',
  RESIDENT_SWITCH_ADMISSION_UNCONFIRMED:'交换机常驻计划启动记录未确认，请先确认停止和排空',
  RESIDENT_SWITCH_RECOVERY_BLOCKED:'上次常驻交换机计划未自动续跑，请先确认停止和排空',
  RESIDENT_MR_RECOVERY_UNCONFIRMED:'上次常驻计划的 MR 采集终态未确认',
  RESIDENT_MR_OWNER_UNBOUND:'上次常驻计划未记录可核对的 MR 周期身份',
  SYSLOG_ARCHIVE_UNCONFIRMED:'Syslog 接收资源已释放，但原始数据归档尚未确认，请勿重新启动本计划',
  SYSLOG_CAPTURE_UNCONFIRMED:'所选 Syslog 监听未确认启动，已暂停自动续轮',
  SYSLOG_RUNTIME_UNCONFIRMED:'所选 Syslog 监听或原始数据写入不可用，已暂停自动续轮',
} as Record<string,string>)[unattendedStatus.value?.cycle?.fault || ''] || '请核对采集状态')
const unattendedOwnerCount = computed(() => unattendedStatus.value ? Object.values(unattendedStatus.value.owners).filter(owner => owner.configured).length : 0)
const unattendedTaskStateLabel = (value: string): string => ({
  ADMITTED: '已接纳', DISPATCH_CLAIMED: '已派发', RUNNING: '运行中', COMPLETED: '已完成',
  RAW_ONLY: '仅原始数据', FAILED: '失败', CANCELLED: '已取消', DRAIN_UNCONFIRMED: '停止未确认',
}[value] || value)
const unattendedTaskOutcomeLabel = (value: string | null): string => ({
  OBSERVED: '事实已观测', RAW_ONLY: '仅保留原始数据', FAILED: '失败', CANCELLED: '已取消', DRAIN_UNCONFIRMED: '停止未确认',
}[value || ''] || '未结束')
const unattendedOwnerLabel = (value: UnattendedOwner | 'switch_collection'): string => ({ quick_ping: '快速 Ping', heartbeat: 'Heartbeat', syslog: 'Syslog', mr_mesh_link: 'MR Mesh-Link', ac_mesh_link: 'AC Mesh-Link', fit_ap_optical: 'FIT-AP 光衰', ac_fit_ap_resources: 'AC/FIT-AP 资源', switch_lldp: '交换机 LLDP', switch_port_inventory: '交换机端口', switch_collection: '交换机采集', config_snapshot: '配置采集', device_diagnostic: 'Device diagnostic' } as const)[value]
const cycleSelectedSources = computed(() => {
  const status = unattendedStatus.value
  if (!status?.cycle || !cycleReserved.value) return []
  const sources: UnattendedOwner[] = [...(status.aggregate_reserved_owners ?? [])]
  if (status.cycle.syslog_ownership === 'OWNED' || status.cycle.syslog_ownership === 'RETAINED_INDEPENDENT') sources.push('syslog')
  return sources.map(unattendedOwnerLabel)
})
const ownerStateLabel = (state: string, key: UnattendedOwner) => state === 'PARTIAL' && key !== 'syslog' ? '部分结束，请核对结果' : ({
  NOT_CONFIGURED: '未配置', NOT_STARTED: '未启动', ATTEMPTED: '已尝试', OWNED: '任务持有中',
  QUEUED: '等待采集资源', BUSY: '处理中', UNKNOWN: '状态未确认', READY: '待启动',
  RUNNING: '运行中', PARTIAL: '部分运行', STOPPED: '已停止', UNAVAILABLE: '不可用',
  COMPLETED: '已完成', CANCELLED: '已取消', FAILED: '失败', DRAIN_UNCONFIRMED: '排空未确认',
} as Record<string, string>)[state] || '状态未确认'
const ownerDrainLabel = (drain: string) => ({
  NOT_CONFIGURED: '未配置', NOT_PROBED: '未检查排空', DRAINED: '已经排空',
  UNCONFIRMED: '排空未确认', FINALIZATION_FAILED: '持久化收尾失败',
} as Record<string, string>)[drain] || '排空未确认'
const ownerRows = computed(() => unattendedStatus.value
  ? (Object.entries(unattendedStatus.value.owners) as Array<[UnattendedOwner, IntegerUnattendedStatus['owners'][UnattendedOwner]]>)
    .map(([key, owner]) => ({ key, label: unattendedOwnerLabel(key), state: ownerStateLabel(owner.state, key), drain: ownerDrainLabel(owner.drain) }))
  : [])
const unattendedHistoryTasks = computed(() => (unattendedTasks.value?.other_runs || []).flatMap(run => run.tasks.map(task => ({
  owner: run.owner==='mr_mesh_switch_history'?'MR 主链路切换记录':run.owner==='mr_channel_busy'?'MR Channel Busy':run.owner==='mr_radio_statistics'?'MR 射频统计':unattendedOwnerLabel(run.owner as UnattendedOwner),
  taskId: String(task.task_id),
  sessionId: String(task.session_id),
  state: unattendedTaskStateLabel(task.state),
  outcome: unattendedTaskOutcomeLabel(task.outcome),
  factCount: task.fact_count,
  rawOnly:run.owner==='syslog'&&(task.outcome==='RAW_ONLY'||task.outcome==='DRAIN_UNCONFIRMED'),
}))).concat(
  unattendedTasks.value?.quick_ping_task.task ? [{
    owner: '快速 Ping',
    taskId: String(unattendedTasks.value.quick_ping_task.task.task_id),
    sessionId: String(unattendedTasks.value.quick_ping_task.task.session_id),
    state: unattendedTaskStateLabel(unattendedTasks.value.quick_ping_task.task.persisted_state),
    outcome: unattendedTasks.value.quick_ping_task.task.persisted_state === 'FAILED' ? '失败'
      : unattendedTasks.value.quick_ping_task.task.fact_evidence === 'VERIFIED' ? '事实已观测'
      : unattendedTasks.value.quick_ping_task.task.fact_evidence === 'UNCONFIRMED' ? '未确认' : '未结束',
    factCount: unattendedTasks.value.quick_ping_task.task.verified_facts,
    rawOnly: false,
  }] : [],
  (unattendedTasks.value?.quick_ping_batch_tasks || []).map(task => ({
    owner: '快速 Ping',
    taskId: String(task.task_id),
    sessionId: String(task.session_id),
    state: task.state === 'PREPARATION_ABANDONED' ? '准备失败' : unattendedTaskStateLabel(task.state),
    outcome: task.native_outcome === 'COMPLETED' ? '事实已观测'
      : task.native_outcome === 'CANCELLED' ? '已取消'
        : task.native_outcome === 'FAILED_UNCONFIRMED' ? '未确认'
          : task.native_outcome === 'FAILED' ? '失败' : task.native_outcome,
    factCount: task.fact_count ?? null,
    rawOnly: false,
  })),
))
watch([siteContextState, () => activeSiteContext.value?.siteId, () => activeSiteContext.value?.revision], () => {
  resetUnattended()
  if (active.value) void refreshUnattended()
})
watch(active, (visible) => {
  if (visible) void refreshUnattended()
  else {
    cancelUnattendedTaskRead()
    if(unattendedBusy.value === 'refresh'){
      unattendedRequest?.abort(); unattendedRequest = undefined; unattendedBusy.value = ''
    }
  }
})
onMounted(() => {
  removeUnattendedRuntimeListener = onPlatformRuntimeStatusChanged((status) => {
    const wasAvailable=unattendedRuntimeAvailable.value
    unattendedRuntimeAvailable.value = !status || status.state === 'ready'
    const scope=unattendedScope(), known=unattendedStatus.value
    // A repeat "ready" notification for the exact same native owner is not
    // a scope change and cannot revoke a live stop or erase terminal proof.
    if(wasAvailable&&unattendedRuntimeAvailable.value&&scope&&(
      known&&String(known.site_id)===scope.siteId&&known.launch_id===scope.launchId
      ||stopRequestedForCurrentScope.value)){
      if(active.value)void refreshUnattended(true)
      return
    }
    resetUnattended(unattendedRuntimeAvailable.value ? '' : '当前无人值守运行时暂不可用。')
    if (unattendedRuntimeAvailable.value && active.value) void refreshUnattended()
  })
  if (active.value) void refreshUnattended()
  unattendedTimer = setInterval(() => {
    if (!active.value || !unattendedScope() || unattendedStatusFailure === 'definitive') return
    if (unattendedStatusFailure === 'transient' || ['OPEN', 'DRAIN_PENDING'].includes(unattendedStatus.value?.state || '')
      || !unattendedStatus.value && stopRequestedForCurrentScope.value) void refreshUnattended(true)
  }, 5000)
})
onBeforeUnmount(() => {
  resetUnattended()
  removeUnattendedRuntimeListener?.()
  if (unattendedTimer) clearInterval(unattendedTimer)
})
async function changeTab(tab: string | number) {
  if (!nativeTabs.some(supported => supported === tab) || tab === props.initialTab) return
  // Preserve the existing singleton Ground workspace and route history;
  // the route prop, not an independent UI selection, owns the active page.
  try {
    await router.push({ name: 'ground-unattended', query: { ...route.query, tab: String(tab) }, hash: route.hash })
  } catch { /* A rejected route must not activate a different native page. */ } finally {
    if (route.query.tab !== tab) tabRevision.value += 1
  }
}
</script>

<template>
  <section v-if="supportedTab" class="v2-unattended-shell" data-testid="v2-unattended-control">
    <div class="v2-unattended-control" role="status">
      <strong>V2 无人值守：{{ unattendedStateLabel }}</strong>
      <span v-if="unattendedStatus">已配置 {{ unattendedOwnerCount }} 项采集业务 · 状态已读取</span>
      <span v-if="unattendedTasks">当前任务状态已读取</span>
      <span v-if="unattendedTasks?.quick_ping_task.task">快速 Ping · {{ unattendedTaskStateLabel(unattendedTasks.quick_ping_task.task.persisted_state) }}</span>
      <button type="button" :disabled="unattendedBusy !== ''" @click="refreshUnattended()">刷新统一状态</button>
      <button type="button" :disabled="!unattendedCanStop" data-testid="v2-unattended-stop" @click="stopUnattended">{{ unattendedStatus?.state === 'DRAIN_PENDING' ? '继续确认排空' : !unattendedStatus&&stopRequestedForCurrentScope ? '重试停止确认' : '停止本局点全部采集并排空' }}</button>
      <span v-if="unattendedStatus?.state === 'DRAIN_PENDING'">已提交停止，仍有所有者排空未确认；请继续确认。</span>
      <span v-if="unattendedStatus?.state === 'DRAIN_FAILED'">排空或持久化终态未确认成功；不可重新启动此运行。</span>
      <button v-if="unattendedStatus?.ground_syslog_terminal_recovery?.state==='RETRY_AVAILABLE'" type="button"
        :disabled="unattendedBusy!==''" data-testid="v2-ground-syslog-terminal-retry" @click="stopGroundSyslog(true)">重新核验本次 Syslog 归档</button>
      <span v-if="unattendedStatus?.ground_syslog_terminal_recovery?.state==='RECOVERED'">上次 Syslog 归档失败，本次复核已确认。</span>
      <span v-if="unattendedStatus?.state === 'DRAINED'" data-testid="v2-reopen-current-site-hint">全部采集已排空。如需再次采集，请在“局点 → 重新打开当前局点（已停止采集）”执行；原数据会保留。</span>

      <button type="button" data-testid="v2-unattended-open-replay" @click="openHistoryReplay">打开 History / Raw 回放</button>
    </div>
    <GroundNativeResources v-if="aggregateScope" :scope="aggregateScope"/>
    <GroundResidentActions v-if="aggregateScope && unattendedStatus?.state === 'OPEN' && active"
      :scope="aggregateScope" :blocked="aggregatePending || !!unattendedStatus.aggregate_request_pending || unattendedBusy === 'stop' || stopRequestedForCurrentScope"
      @pending="managementPending=$event" @changed="refreshUnattended()"/>
    <GroundNativeStartPlan v-if="unattendedStatus?.aggregate_start_available || aggregatePending || unattendedStatus?.aggregate_request_pending || cycleReserved"
      :scope="aggregateScope" :available="!!unattendedStatus?.aggregate_start_available && !unattendedStartBlocked"
      :ac-resource-available="unattendedStatus?.owners.ac_fit_ap_resources.configured === true"
      :switch-lldp-available="unattendedStatus?.switch_cycle_operations?.includes('SWITCH_LLDP') === true"
      :switch-ports-available="unattendedStatus?.switch_cycle_operations?.includes('SWITCH_PORT_INVENTORY') === true"
      :fit-ap-optical-available="unattendedStatus?.owners.fit_ap_optical.configured === true"
      :ac-mesh-available="unattendedStatus?.owners.ac_mesh_link.configured === true"
      @pending="aggregatePending=$event" @changed="refreshUnattended()"/>
    <div v-if="unattendedStatus?.cycle && unattendedStatus.cycle.state !== 'IDLE'" class="v2-unattended-owners" data-testid="v2-unattended-cycle" role="status">
      <strong>持续监测 · {{ cycleStateLabel }}</strong>
      <span v-if="cycleSelectedSources.length" data-testid="v2-cycle-sources">{{ cycleSelectedSources.join('、') }}</span>
      <button v-if="unattendedStatus.cycle.local_stop_available" type="button" :disabled="unattendedBusy==='stop'"
        data-testid="v2-unattended-cycle-stop" @click="stopFinitePlan">{{ unattendedStatus.cycle.local_stop_pending?'继续确认本计划排空':'停止本监测计划' }}</button>
      <span v-if="unattendedStatus.cycle.local_stop_pending">本计划仍在排空，其他已运行的独立业务不受影响。</span>
      <span v-if="unattendedStatus.cycle.local_stop_available && unattendedStatus.cycle.syslog_ownership==='OWNED'" data-testid="v2-cycle-syslog-ownership">本计划启动的 Syslog 随计划停止并归档。</span>
      <span v-if="unattendedStatus.cycle.local_stop_available && unattendedStatus.cycle.syslog_ownership==='RETAINED_INDEPENDENT'" data-testid="v2-cycle-syslog-ownership">独立 Syslog 已在接收，停止本计划不关闭它。</span>


      <span>已尝试 {{ unattendedStatus.cycle.rounds_started }} 轮 · 已结束 {{ unattendedStatus.cycle.rounds_completed }} 轮</span>
      <span v-if="unattendedStatus.cycle.period_seconds !== null">计划轮间等待 {{ unattendedStatus.cycle.period_seconds }} 秒</span>
      <span>上次执行记录 {{ cycleTime(unattendedStatus.cycle.last_execution_time_ns) }}</span>
      <span v-if="unattendedStatus.cycle.active && unattendedStatus.cycle.state === 'WAITING' && !unattendedStatus.cycle.local_stop_pending">最早可执行 {{ cycleTime(unattendedStatus.cycle.next_eligible_time_ns) }}</span>
      <span v-for="item in unattendedStatus.cycle.last_results" :key="item.owner" :data-cycle-owner="item.owner">{{unattendedOwnerLabel(item.owner)}} · {{cycleResultLabel(item.status)}}</span>
      <span v-if="unattendedStatus.cycle.fault">停止新轮次：{{ cycleFaultLabel }}</span>
    </div>
    <div v-if="unattendedStatus?.ground_syslog_run" class="v2-unattended-owners" data-testid="v2-ground-syslog-run" role="status">
      <strong>本计划 Syslog</strong>
      <span v-if="unattendedStatus.ground_syslog_run.state==='ARCHIVED'">已停止并确认归档</span>
      <span v-else-if="unattendedStatus.ground_syslog_run.state==='UNCONFIRMED'">原始数据归档尚未确认</span>
      <button v-if="unattendedStatus.ground_syslog_run.state!=='ARCHIVED'" type="button" :disabled="unattendedBusy==='stop'"
        data-testid="v2-ground-syslog-stop" @click="stopGroundSyslog()">{{unattendedStatus.ground_syslog_run.state==='UNCONFIRMED'?'继续确认本计划 Syslog 归档':'停止本计划 Syslog 并归档'}}</button>
    </div>
    <div v-if="unattendedStatus?.heartbeat_batch?.items.length" class="v2-unattended-history" data-testid="v2-heartbeat-batch">
      <strong>Heartbeat 当前轮各管理地址</strong>
      <span v-for="item in unattendedStatus.heartbeat_batch.items" :key="String(item.device_id)+'/'+String(item.address_id)">
        {{item.role==='PRIMARY'?'主 ':item.role==='BACKUP'?'备 ':''}}{{item.address || '尚未读取地址'}} · {{heartbeatBatchLabel(item.state)}}
        <template v-if="item.reason"> · {{heartbeatBatchReason(item.reason)}}</template>
        · 已观测 {{item.observed ?? '—'}} · 待采 {{item.pending ?? '—'}} · 仅原始 {{item.raw_only ?? '—'}} · 未观测槽位 {{item.unobserved ?? '—'}} · 失败 {{item.failed ?? '—'}}
      </span>
    </div>
    <div v-if="ownerRows.length" class="v2-unattended-owners" data-testid="v2-unattended-owner-status" aria-label="当前各业务真实采集状态">
      <span v-for="owner in ownerRows" :key="owner.key" :data-owner="owner.key">
        {{ owner.label }} · {{ owner.state }}<template v-if="unattendedStatus?.terminal_for_launch"> · {{ owner.drain }}</template>
      </span>
    </div>
    <p v-if="unattendedStatus?.state === 'OPEN' && !unattendedStatus.aggregate_start_available && !unattendedStatus.aggregate_request_pending && !cycleReserved && !unattendedStatus?.cycle?.fault" class="v2-unattended-boundary">
      当前请在各业务页分别启动，尚不支持全部业务一次启动。采集资源占用、等待及失败按实际状态显示。
    </p>
    <p v-if="unattendedTasks?.other_runs.find(run=>run.owner==='syslog')?.tasks_has_more" data-testid="v2-unattended-syslog-task-preview">
      Syslog 当前运行仅展示最近 128 条任务，共 {{ unattendedTasks.other_runs.find(run=>run.owner==='syslog')?.tasks_total_count }} 条；完整记录请使用历史查询。
    </p>
    <div v-if="unattendedHistoryTasks.length" class="v2-unattended-history" data-testid="v2-unattended-history-feedback" aria-label="已持久化无人值守任务">
      <span v-for="task in unattendedHistoryTasks" :key="`${task.owner}-${task.taskId}-${task.sessionId}`">
        {{ task.owner }} · {{ task.state }} · {{ task.outcome }}<template v-if="task.rawOnly || task.factCount !== null"> · {{ task.rawOnly?'已确认 Raw（Facts 未确认）':'事实' }} {{ task.factCount ?? '—' }}</template>
      </span>
    </div>
    <GroundNativeLiveSummary v-if="unattendedStatus?.live_targets?.length"
      :scope="aggregateScope" :targets="unattendedStatus.live_targets" :active="active"/>
    <p v-if="unattendedError" role="alert">{{ unattendedError }}</p>
    <p v-if="unattendedTaskError" role="alert">{{ unattendedTaskError }}</p>
  </section>
  <el-tabs v-if="supportedTab" :key="tabRevision" :model-value="activeTab" class="ground-tabs" @tab-change="changeTab">
    <el-tab-pane name="quick-ping" :label="t('ground.quick_ping', '快速 Ping')">
      <QuickPing v-if="props.initialTab === 'quick-ping'" native-only :native-start-blocked="independentStartBlocked('quick_ping')" :active="active" :trains="trains" />
    </el-tab-pane>
    <el-tab-pane name="heartbeat" :label="t('ground.heartbeat', '心跳检测')">
      <Heartbeat v-if="props.initialTab === 'heartbeat'" native-only :native-start-blocked="independentStartBlocked('heartbeat')"
        :trains="trains" :ping-targets="pingTargets" :train-columns="trainColumns" :ping-columns="pingColumns"
        :train-table-max-height="trainTableMaxHeight" :ping-table-max-height="pingTableMaxHeight"
        :train-filter="trainFilter" :ping-filter="pingFilter" :location-stats="locationStats"
        :status-label="groundStatusLabel" :status-type="statusType" :endpoint="endpoint"
        :endpoint-radio-tooltip="endpointRadioTooltip" :control-source-label="groundControlSourceLabel" />
    </el-tab-pane>
    <el-tab-pane name="syslog" :label="t('ground.syslog', 'Syslog 日志')">
      <Syslog v-if="props.initialTab === 'syslog'" native-only :native-start-blocked="independentStartBlocked('syslog')" :active="active" />
    </el-tab-pane>
    <el-tab-pane name="ac-mesh-link" :label="t('ground.ac_mesh_link', 'AC-Mesh-Link')">
      <AcMesh v-if="props.initialTab === 'ac-mesh-link'" native-only :native-start-blocked="unattendedStartBlocked" />
    </el-tab-pane>
    <el-tab-pane name="mr-mesh-link" :label="t('ground.mr_mesh_link', 'MR-Mesh-Link')">
      <MrMesh v-if="props.initialTab === 'mr-mesh-link'" native-only :native-start-blocked="unattendedStartBlocked" />
    </el-tab-pane>
  </el-tabs>
  <Unavailable v-else />
</template>

<style scoped>
.v2-unattended-shell { display: grid; gap: 6px; padding: 8px 12px 0; }
.v2-unattended-control { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 8px 10px; border: 1px solid var(--nc-border); border-radius: 6px; }
.v2-unattended-control span { color: var(--nc-text-secondary); font-size: 12px; }
.v2-unattended-control button { padding: 4px 8px; border: 1px solid var(--nc-border); border-radius: 4px; background: transparent; cursor: pointer; }
.v2-unattended-control button:disabled { cursor: not-allowed; opacity: .55; }
.v2-unattended-history, .v2-unattended-owners { display: flex; flex-wrap: wrap; gap: 6px 12px; padding: 0 10px; color: var(--nc-text-secondary); font-size: 12px; }
.v2-unattended-shell > p { margin: 0; color: var(--el-color-danger); }
.v2-unattended-shell > p.v2-unattended-boundary { color: var(--nc-text-secondary); font-size: 12px; }
</style>
