<script setup lang="ts">
import { computed, defineAsyncComponent, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Refresh, View } from '@element-plus/icons-vue'

import PersistentTaskHistory from './PersistentTaskHistory.vue'
import { taskHistoryOperations } from '../../api/v2PersistentTaskHistory'
import NcStatusTag from '../../components/NcStatusTag.vue'
import NcDataTable from '../../components/table/NcDataTable.vue'
import NcMultiValueFilter from '../../components/table/NcMultiValueFilter.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import TaskDetailDrawer from '../../task-center/components/TaskDetailDrawer.vue'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { apiErrorDetail, apiRequest } from '../../api/client'
import { usePageQuery } from '../../composables/usePageQuery'
import type { TaskItem, TaskSummary } from '../../types/task'
import { taskStatusLabel } from '../../utils/taskStatus'
import { formatTaskDateTime } from '../../utils/dateTime'
import { cancelDeviceTaskSchedule, deviceMaintenanceTask, listDeviceTaskSchedules, deviceTaskLabels, type DeviceTaskKind, type DeviceTaskSchedule } from '../../api/deviceOperations'
import { getIntegerUnattendedTasks, getIntegerUnattendedStatus, isExactGroundSyslogTerminalRecovery, stopIntegerUnattended, cancelIntegerFiniteTask, stopIntegerHeartbeatWindow, stopIntegerSyslogRun, type IntegerUnattendedTasks, type IntegerUnattendedStatus, type UnattendedOwner } from '../../api/v2IntegerUnattended'
import { getOpticalParentCurrent, type OpticalParentStatus } from '../../api/v2OpticalParent'
import { stopOpticalBatch } from '../../api/v2OpticalBatch'
import { getIntegerRuntimeReady, type IntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import { downloadBackendResource } from '../../platform/runtime'
import { isFeatureEnabled } from '../../features'
import { t } from '../../i18n/runtime'
import { isV2ProductMode } from '../../router/v2ProductGuard'
import { getRuntimeConfig } from '../../platform/runtime'
import { useConfirm } from '../../components/feedback/useConfirm'
import GroundNativeStartPlan from '../rail-transit/GroundNativeStartPlan.vue'

const DeviceTaskCreateDialog = defineAsyncComponent(() => import('./DeviceTaskCreateDialog.vue'))
const DeviceTaskResultDialog = defineAsyncComponent(() => import('./DeviceTaskResultDialog.vue'))
const ResidentPlanManager = defineAsyncComponent(() => import('./ResidentPlanManager.vue'))
const V2LocalMeshLogView = defineAsyncComponent(() => import('../rail-transit/V2LocalMeshLogView.vue'))

const route = useRoute()
const props = defineProps<{ initialKind?: DeviceTaskKind }>()
const v2Product = isV2ProductMode()
const v2InitialScope = getRuntimeConfig().integerPersistentReadOnly
const v2Scope = v2InitialScope ? {...v2InitialScope} : undefined
const { confirm } = useConfirm()
const selectedStatuses = ref<string[]>([])
const selectedModules = ref<string[]>([])
const taskStatusOptions = ['running', 'queued', 'success', 'partial', 'active', 'completed', 'failed', 'stopped', 'aborted', 'warning', 'attention']
const taskStatusLabels: Record<string, string> = {
  running: '运行中', queued: '排队中', success: '成功', partial: '部分成功',
  active: '全部执行中', completed: '已完成', failed: '失败', stopped: '已停止',
  aborted: '已中断', warning: '有告警', attention: '未处理失败/告警',
}
const taskModuleOptions = ['devices', 'ac', 'rail', 'config', 'files', 'network', 'logs']
const taskModuleLabels: Record<string, string> = {
  devices: '设备管理', ac: 'AC 管理', rail: '轨道交通', config: '配置采集',
  files: '文件管理', network: '网络工具', 'command-reference': '命令说明', logs: '日志维护',
}
const keyword = ref('')
const deviceFilter = ref('')
const historySort = ref('updated_desc')
const taskKinds = ['backup', 'diagnostic', 'optical', 'lldp', 'custom', 'config_generate'] as const
const selectedKind = ref<typeof taskKinds[number] | ''>('')
const pageSize = 50
const page = ref(1)
const allModules = ref(false)
const createdFrom = ref('')
const createdThrough = ref('')
const invalidDates = computed(() => Boolean(createdFrom.value && createdThrough.value && createdFrom.value > createdThrough.value))
const requestedTaskId = computed(() => {
  const id = route.query.task_id ?? route.query.task
  return typeof id === 'string' ? id.trim() : ''
})
const detailVisible = ref(false)
const detailTaskId = ref('')
const taskContextError = ref('')
const createVisible = ref(false)
const initialDeviceUuid = ref('')
const resultVisible = ref(false)
const resultTaskId = ref('')
const taskQuery = usePageQuery(async (path: string, signal) => {
  const query = new URLSearchParams(path)
  const summaryQuery = new URLSearchParams(query)
  summaryQuery.delete('search')
  summaryQuery.delete('limit')
  summaryQuery.delete('offset')
  for (const key of ['module', 'kind', 'result', 'created_from', 'created_through', 'sort', 'device_id']) summaryQuery.delete(key)
  const [tasks, summary] = await Promise.all([
    apiRequest<TaskItem[]>(`/api/job-center/tasks?${query}`, { signal }),
    apiRequest<TaskSummary>(`/api/job-center/workbench-summary?${summaryQuery}`, { signal }),
  ])
  return { tasks, summary }
})
const taskBatch = computed(() => taskQuery.data.value?.tasks ?? [])
const tasks = computed(() => taskBatch.value.slice(0, pageSize))
const hasNextPage = computed(() => taskBatch.value.length > pageSize)
const summary = computed(() => taskQuery.data.value?.summary ?? null)
const { busy: loading, error, initialLoading } = taskQuery
const schedules = ref<DeviceTaskSchedule[]>([])
const schedulesVisible = ref(false)
const planStatus = { WAITING: '待执行', SUBMITTED: '已提交', FAILED: '失败', CANCELLED: '已取消' }
let pollingTimer: ReturnType<typeof setInterval> | undefined
let searchTimer: ReturnType<typeof setTimeout> | undefined
let pageActive = false
let pendingTaskId = ''
const v2Snapshot = ref<IntegerUnattendedTasks>()
const v2PriorLaunchCloseProofMissing = ref(false)
const v2PriorTracksideParent = ref<OpticalParentStatus['parent_task_id']>(null)
const v2Budget = ref<IntegerRuntimeReady['collection_finite_budget']>()
const v2Resources = ref<IntegerRuntimeReady['collection_disk_resources']>()
const v2HistoryCopyReadonly = ref(true)
const v2LocalMeshHistoryOpen = ref(false)
const v2ResidentPlanOpen = ref(false)
const v2ResidentPlanRefreshKey = ref(0)
const v2ResourceLabel = computed(() => ({
  NORMAL: '资源正常', DEFER_ANALYSIS: '资源偏紧，优先采集落地',
  STOP_CAPTURE: '资源不足或未确认，暂停新增采集',
  HOLD_NEW_CAPTURE: '资源暂不可用，等待新增采集',
} as Record<string,string>)[v2Resources.value?.action || ''] || '资源尚未核实')
const mib = (bytes: number | null | undefined) => bytes == null ? '未确认' : (bytes / 1024**2).toFixed(1) + ' MiB'

const v2Loading = ref(false)
const v2TaskCenterPending = ref(false)
const v2Stopping = ref(false)
const v2Confirming=ref(false)
const v2StopRequested=ref(false)
const v2StopReceipt=ref<IntegerUnattendedStatus>()
const v2ObservedStatus=ref<IntegerUnattendedStatus>()
// Verified target-specific terminal receipts are independent of delayed task evidence.
const v2IndividualReceipts=ref(new Set<string>())
const heartbeatStopKey=(runId:unknown)=>'heartbeat:'+String(runId)
const syslogStopKey=(runId:unknown,sessionId:unknown)=>'syslog:'+String(runId)+':'+String(sessionId)
const finiteStopKey=(row:{taskId:string;sessionId?:string;operation?:string})=>'finite:'+row.operation+':'+row.taskId+':'+row.sessionId
const hasIndividualReceipt=(key:string)=>v2IndividualReceipts.value.has(key)
const v2StatusReading=ref(false)
let v2StatusVersion=0
const v2Error = ref('')
let v2PollingTimer: ReturnType<typeof setInterval> | undefined
let v2RequestVersion = 0

const v2StateLabels: Record<IntegerUnattendedTasks['state'], string> = {
  EMPTY: '无活动采集', OPEN: '采集会话开放（不代表运行中）', DRAIN_PENDING: '正在停止', DRAINED: '已停止', DRAIN_FAILED: '停止未确认',
}
const v2OwnerLabels: Record<UnattendedOwner, string> = {
  quick_ping: 'Quick Ping', heartbeat: 'Heartbeat', syslog: 'Syslog', fit_ap_optical: '光衰', switch_lldp: '交换机邻居',
  switch_port_inventory: '交换机端口', config_snapshot: '配置采集', ac_fit_ap_resources: 'AC/FIT-AP 资源', mr_mesh_link: 'MR Mesh-Link', ac_mesh_link: 'AC Mesh-Link', device_diagnostic: 'Device diagnostic',
}
const v2OwnerStateLabels: Record<string, string> = {
  NOT_CONFIGURED: '未配置', NOT_STARTED: '未启动', ATTEMPTED: '已请求', OWNED: '已接管', QUEUED: '等待调度（未启动）', BUSY: '处理中', UNKNOWN: '未知',
  READY: '就绪', RUNNING: '运行中', PARTIAL: '部分可用', STOPPED: '已停止', UNAVAILABLE: '不可用', COMPLETED: '已完成', FAILED: '失败',
  DRAIN_UNCONFIRMED: '停止未确认',
}
const v2Task = computed(() => v2Snapshot.value?.quick_ping_task.task ?? null)
type V2TaskRow = {
  taskId: string
  label: string
  state: string
  result: string
  resultCode: string
  factCount?: number | null
  rawReceiptSha256?: string | null
  replayRaw: boolean
  sessionId?: string
  operation?: string
  cancelable?: boolean
  unmountedPreparation?: boolean
  opticalRecoveryBatchId?: string
}
function hasExactTaskReceipt(row:{session_id:unknown;raw_receipt_sha256?:string|null}) {
  return /^[1-9][0-9]{0,18}$/.test(String(row.session_id))&&typeof row.raw_receipt_sha256==='string'&&/^[a-f0-9]{64}$/.test(row.raw_receipt_sha256)
}
function canReadCurrentRaw(task:{operation:string;state:string;outcome?:string|null;session_id:unknown;raw_receipt_sha256?:string|null;fact_count?:number|null}) {
  const terminal=(task.state==='COMPLETED'&&task.outcome==='OBSERVED')||(task.state==='RAW_ONLY'&&task.outcome==='RAW_ONLY')
  const exact=hasExactTaskReceipt(task)
  if(task.operation==='SYSLOG')return terminal&&exact
  return terminal||exact&&(
    task.operation==='FIT_AP_OPTICAL'&&task.state==='FAILED'&&task.outcome==='FAILED'||
    task.operation==='CONFIG_SNAPSHOT'&&task.state==='FAILED'&&task.outcome==='FAILED'||
    task.state==='CANCELLED'&&task.outcome==='CANCELLED'&&task.fact_count===null)
}
const v2TaskRows = computed<V2TaskRow[]>(() => {
  const snapshot = v2Snapshot.value
  if (!snapshot) return []
  const rows: V2TaskRow[] = []
  const quickPing = snapshot.quick_ping_task.task
  if (quickPing) rows.push({
    taskId: String(quickPing.task_id), sessionId: String(quickPing.session_id), label: 'Quick Ping',
    state: quickPing.persisted_state,
    result: quickPing.persisted_state === 'FAILED' ? '失败' : quickPing.fact_evidence === 'VERIFIED' ? '结果已验证' : quickPing.fact_evidence === 'UNCONFIRMED' ? '结果未确认' : '尚未完成',
    resultCode: quickPing.persisted_state === 'FAILED' ? 'FAILED' : quickPing.fact_evidence === 'VERIFIED' ? 'OBSERVED' : quickPing.fact_evidence === 'UNCONFIRMED' ? 'UNCONFIRMED' : 'NOT_COMPLETED',
    factCount: quickPing.verified_facts, rawReceiptSha256: quickPing.raw_receipt_sha256,
    replayRaw: false,
  })
  for (const task of snapshot.quick_ping_batch_tasks || []) {
    const unconfirmed = task.native_outcome === 'FAILED_UNCONFIRMED'
      || (task.native_outcome === 'CANCELLED' && !['PREPARATION_ABANDONED','CANCELLED'].includes(task.state))
    rows.push({
      taskId: String(task.task_id), sessionId: String(task.session_id), operation: task.operation, label: 'Quick Ping',
      state: task.state, result: unconfirmed ? '结果未确认' : task.native_outcome === 'CANCELLED' ? '已取消' : task.native_outcome === 'FAILED' ? '失败' : task.native_outcome,
      resultCode: unconfirmed ? 'UNCONFIRMED' : task.native_outcome,
      factCount: task.fact_count, rawReceiptSha256: task.raw_receipt_sha256,
      replayRaw: false, cancelable: task.individual_cancel_available,
    })
  }
  for(const task of snapshot.optical_tasks||[]) {
    const preparation=task.preparation
    rows.push({taskId:String(task.task_id),sessionId:String(task.session_id),operation:task.operation,
      label:'FIT-AP 光衰'+(preparation?` · ${preparation.address}（${preparation.role==='BACKUP'?'备用':'主用'}）`:''),
      state:task.state,result:preparation?(preparation.terminal_unconfirmed?'准备失败，原任务结束待确认':'准备失败，未执行采集'):task.outcome||'NOT_COMPLETED',
      resultCode:preparation?(preparation.terminal_unconfirmed?'UNCONFIRMED':'PREPARATION_ABANDONED'):task.outcome||'NOT_COMPLETED',
      factCount:task.fact_count,rawReceiptSha256:task.raw_receipt_sha256,
      replayRaw:!preparation&&canReadCurrentRaw(task),
      cancelable:!preparation&&task.individual_cancel_available,
      unmountedPreparation:!!preparation,opticalRecoveryBatchId:preparation?.recovery_available?preparation.batch_id:undefined})
  }
  for(const task of snapshot.switch_port_tasks||[])rows.push({taskId:String(task.task_id),sessionId:String(task.session_id),operation:task.operation,label:'交换机端口 · '+task.target.address+(task.target.role==='BACKUP'?'（备用）':'（主用）'),state:task.state,result:task.outcome||'NOT_COMPLETED',resultCode:task.outcome||'NOT_COMPLETED',factCount:task.fact_count,rawReceiptSha256:task.raw_receipt_sha256,replayRaw:canReadCurrentRaw(task),cancelable:task.individual_cancel_available})
  for(const task of snapshot.mesh_tasks||[])rows.push({taskId:String(task.task_id),sessionId:String(task.session_id),operation:task.operation,label:(task.operation==='MR_MESH_LINK'?'MR Mesh-Link':'AC Mesh-Link')+' · '+task.target.address+(task.target.role==='BACKUP'?'（备用）':'（主用）'),state:task.state,result:task.outcome||'NOT_COMPLETED',resultCode:task.outcome||'NOT_COMPLETED',factCount:task.fact_count,rawReceiptSha256:task.raw_receipt_sha256,replayRaw:canReadCurrentRaw(task),cancelable:task.individual_cancel_available})
  for (const run of snapshot.other_runs) {
    for (const task of run.tasks) {
      if((task.operation==='MR_MESH_LINK'||task.operation==='AC_MESH_LINK')&&snapshot.mesh_tasks!==undefined)continue
      if(task.operation==='FIT_AP_OPTICAL'&&snapshot.optical_tasks?.some(row=>String(row.task_id)===String(task.task_id)))continue
      if(task.operation==='SWITCH_PORT_INVENTORY'&&snapshot.switch_port_tasks?.some(row=>String(row.task_id)===String(task.task_id)))continue
      rows.push({
      taskId: String(task.task_id),sessionId:String(task.session_id),operation:task.operation,cancelable:task.individual_cancel_available===true, label: task.operation === 'FIT_AP_OPTICAL' ? 'FIT-AP 光衰' : task.operation === 'AC_MESH_LINK' ? 'AC Mesh-Link' : task.operation === 'MR_MESH_LINK' ? 'MR Mesh-Link' : task.operation==='MR_MESH_SWITCH_HISTORY'?'MR 主链路切换记录':task.operation==='MR_CHANNEL_BUSY'?'MR 信道忙闲':task.operation==='MR_RADIO_STATISTICS'?'MR 射频统计': task.operation === 'HEARTBEAT' ? 'Heartbeat' : task.operation==='SWITCH_LLDP'?'交换机 LLDP':task.operation==='SWITCH_PORT_INVENTORY'?'交换机端口':task.operation==='AC_FIT_AP_RESOURCES'?'AC/FIT-AP 资源':task.operation==='CONFIG_SNAPSHOT'?'配置采集':'Syslog',
      state: task.state, result: task.outcome || 'NOT_COMPLETED', resultCode: task.outcome || 'NOT_COMPLETED', factCount: task.fact_count, rawReceiptSha256: task.raw_receipt_sha256,
      replayRaw:canReadCurrentRaw(task),
    })
    }
  }
  return rows
})
function statusLabelOverride(value: string): string | undefined {
  const label = String(value || '').trim()
  return label && !/^[A-Z][A-Z0-9_]*$/.test(label) ? label : undefined
}
const v2TaskOutcomeSummary = computed(() => {
  const summary = { total: v2TaskRows.value.length, success: 0, failed: 0, cancelled: 0, skipped: 0, partial: 0, unconfirmed: 0, pending: 0 }
  for (const row of v2TaskRows.value) {
    const state = row.state.toUpperCase()
    const code = row.resultCode.toUpperCase()
    if (state === 'FAILED' || code === 'FAILED' || code === 'FAILED_UNCONFIRMED') summary.failed++
    else if (state === 'CANCELLED' || code === 'CANCELLED') summary.cancelled++
    else if (state === 'PREPARATION_ABANDONED' || code === 'PREPARATION_ABANDONED' || code === 'NOT_STARTED') summary.skipped++
    else if (state === 'PARTIAL' || code === 'PARTIAL') summary.partial++
    else if (code === 'RAW_ONLY' || code === 'UNCONFIRMED' || code === 'DRAIN_UNCONFIRMED') summary.unconfirmed++
    else if (code === 'OBSERVED' || code === 'COMPLETED') summary.success++
    else summary.pending++
  }
  return summary
})
const v2RawDownloading = ref(''),v2RawNotice=ref('')
let v2RawEpoch=0
function invalidateRawNotice(){v2RawEpoch++;v2RawNotice.value='';v2RawDownloading.value=''}
const v2TaskStatus = computed(() => {
  const task = v2Task.value
  if (!task) return 'UNKNOWN'
  if (task.persisted_state === 'ADMITTED') return 'QUEUED'
  if (task.persisted_state === 'DISPATCH_CLAIMED') return 'RUNNING'
  if (task.persisted_state === 'PREPARATION_ABANDONED' || task.persisted_state === 'FAILED') return 'FAILED'
  return task.fact_evidence === 'VERIFIED' ? 'COMPLETED' : 'WARNING'
})
const v2TaskStatusLabel = computed(() => ({
  QUEUED: '排队中', RUNNING: '运行中', COMPLETED: '已完成', FAILED: '失败', WARNING: '未确认', UNKNOWN: '无可展示任务',
} as const)[v2TaskStatus.value] || '未知')
const v2TaskEvidenceLabel = computed(() => {
  if (!v2Task.value) return ''
  if (v2Task.value.fact_evidence === 'VERIFIED') return '结果已验证'
  if (v2Task.value.fact_evidence === 'UNCONFIRMED') return '结果未确认'
  return '尚未完成'
})
const v2NativeStatus=computed(()=>v2ScopeMatches()?v2StopReceipt.value??v2Snapshot.value??v2ObservedStatus.value:undefined)
const v2StateLabel=computed(()=>v2StopRequested.value&&!v2StopReceipt.value?'停止未确认'
  :v2NativeStatus.value?v2StateLabels[v2NativeStatus.value.state]:'未读取')
const v2CanStop = computed(() => v2ScopeMatches()&&!v2PriorLaunchCloseProofMissing.value&&!v2Stopping.value&&!v2Confirming.value
  && (['OPEN','DRAIN_PENDING'].includes(v2NativeStatus.value?.state||'')||v2StopRequested.value&&!v2NativeStatus.value))
const v2OwnerRows = computed(() => {
  const status=v2NativeStatus.value
  if (!status) return []
  return (Object.keys(v2OwnerLabels) as UnattendedOwner[]).map(owner => ({
    owner,
    label: v2OwnerLabels[owner],
    state: status.owners[owner].state,
    text: v2OwnerStateLabels[status.owners[owner].state] || '未知',
    drain: status.owners[owner].drain,
  }))
})

watch([
  () => v2NativeStatus.value?.state,
  () => v2NativeStatus.value?.cycle?.state,
  () => v2NativeStatus.value?.cycle?.rounds_completed,
  () => v2NativeStatus.value?.mr_mesh_cycle?.rounds_completed,
], () => { v2ResidentPlanRefreshKey.value++ })

function refreshV2TaskCenter(): void {
  v2ResidentPlanRefreshKey.value++
  void refreshV2Tasks()
}

const columns: NcTableColumn<TaskItem>[] = [
  { key: 'selection', label: '', type: 'selection', fixed: 'left', hideable: false },
  { key: 'task', label: '任务', valueType: 'name', fixed: 'left' },
  { key: 'type', label: '任务类型', valueType: 'text', displayValue: row => {
    const kind = row.task_kind || row.details?.kind
    return typeof kind === 'string' && Object.hasOwn(deviceTaskLabels, kind) ? deviceTaskLabels[kind as DeviceTaskKind] : row.type
  } },
  { key: 'total', label: '目标数', valueType: 'number', visible: false },
  { key: 'trigger_source', label: '来源', valueType: 'text', visible: false },
  { key: 'device_name', label: '目标设备', valueType: 'name', displayValue: row => row.device_name || '—' },
  { key: 'created_time', label: '创建时间', valueType: 'datetime', visible: false, displayValue: row => formatTaskDateTime(row.created_time) },
  { key: 'finished_time', label: '完成时间', valueType: 'datetime', visible: false, displayValue: row => formatTaskDateTime(row.finished_time) },
  { key: 'success_count', label: '成功数', valueType: 'number', visible: false },
  { key: 'failed_count', label: '失败数', valueType: 'number', visible: false },
  { key: 'status', label: '状态', valueType: 'status', cellKind: 'tag', displayValue: (row) => taskStatusLabel(row.status) },
  { key: 'business_status', label: '业务结果', valueType: 'status', displayValue: (row) => businessResultText(row) },
  { key: 'progress', label: '进度', valueType: 'percentage' },
  { key: 'site_name', label: '局点', valueType: 'text' },
  { key: 'started_time', label: '开始时间', valueType: 'datetime', displayValue: (row) => formatTaskDateTime(row.started_time || row.created_time) },
  { key: 'duration_seconds', label: '持续时间', valueType: 'duration', displayValue: (row) => formatDuration(row.duration_seconds) },
  { key: 'error_summary', label: '错误 / 告警', valueType: 'error', displayValue: (row) => row.error_summary ? '查看详情' : '—' },
  { key: 'actions', label: '操作', valueType: 'actions', cellKind: 'actions', actionLabels: ['详情', '任务日志', '执行结果'] },
]

onMounted(() => {
  document.addEventListener('visibilitychange', handleVisibility)
  const status = typeof route.query.status === 'string' ? route.query.status : ''
  const module = typeof route.query.module === 'string' ? route.query.module : ''
  if (status) {
    const value = ['PENDING', 'STARTING', 'RUNNING', 'STOPPING'].includes(status) ? 'active' : status.toLowerCase()
    if (taskStatusOptions.includes(value)) selectedStatuses.value = [value]
  }
  if (taskModuleOptions.includes(module)) selectedModules.value = [module]
  deviceFilter.value = typeof route.query.device_id === 'string' ? route.query.device_id : ''
  activatePage()
  pendingTaskId = requestedTaskId.value
  openPendingTask()
})

watch([() => route.query.create_for_device, () => props.initialKind], ([value, kind]) => {
  initialDeviceUuid.value = typeof value === 'string' ? value.trim() : ''
  createVisible.value = Boolean(initialDeviceUuid.value || kind) && isFeatureEnabled('module.devices')
}, { immediate: true })
watch(() => route.query.device_id, (id) => { deviceFilter.value = typeof id === 'string' ? id : '' })
watch(requestedTaskId, (id) => {
  pendingTaskId = id
  openPendingTask()
})
onActivated(activatePage)
onDeactivated(() => {
  pageActive = false
  invalidateRawNotice()
  detailVisible.value = false
  stopPolling()
})
onBeforeUnmount(() => {
  pageActive=false;invalidateRawNotice()
  document.removeEventListener('visibilitychange', handleVisibility)
  stopPolling()
})

function activatePage(): void {
  pageActive = true
  startPolling()
  openPendingTask()
}

function startPolling(): void {
  if (!pageActive || pollingTimer !== undefined || v2PollingTimer !== undefined || document.hidden) return
  if (v2Product) {
    void refreshV2Tasks()
    v2PollingTimer = setInterval(() => { void refreshV2Tasks() }, 5000)
    return
  }
  void refreshTasks()
  pollingTimer = setInterval(() => {
    if (!loading.value && !searchTimer) void refreshTasks()
  }, 5000)
}

function stopPolling(): void {
  clearInterval(pollingTimer)
  pollingTimer = undefined
  clearInterval(v2PollingTimer)
  v2PollingTimer = undefined
  v2RequestVersion += 1
  v2StatusVersion+=1;v2StatusReading.value=false
  v2Loading.value = false
  v2PriorLaunchCloseProofMissing.value = false
  v2PriorTracksideParent.value = null
  v2Budget.value = undefined
  v2Resources.value = undefined
  v2HistoryCopyReadonly.value = true
  clearTimeout(searchTimer)
  searchTimer = undefined
  taskQuery.cancel()
}

function v2ScopeMatches():boolean {
  const current=getRuntimeConfig().integerPersistentReadOnly
  const site=activeSiteContext.value
  return !!v2Scope&&!!current&&current.siteId===v2Scope.siteId&&current.launchId===v2Scope.launchId
    &&siteContextState.value==='ready'&&String(site?.siteId||'')===String(v2Scope.siteId)&&site?.revision===v2Scope.launchId
}
function v2ScopeReady(): boolean {
  if (!v2Scope) {
    v2Snapshot.value = undefined; v2Budget.value = undefined; v2Resources.value = undefined
    v2Error.value = '当前版本未提供可用的任务范围，任务中心暂不可用。'
    return false
  }
  if (!v2ScopeMatches()) {
    v2Snapshot.value = undefined; v2Budget.value = undefined; v2Resources.value = undefined
    v2Error.value = '当前局点与桌面授权范围不一致，任务中心暂不可用。'
    return false
  }
  return true
}

function applyV2RuntimeStatus(ready: IntegerRuntimeReady): void {
  v2Budget.value = undefined
  v2Resources.value = undefined
  v2HistoryCopyReadonly.value = true
  if (!v2Scope || ready.model !== 'netconsole-v2-integer' || ready.schema_version !== 1
    || ready.status !== 'ready' || String(ready.site_id) !== String(v2Scope.siteId) || ready.launch_id !== v2Scope.launchId) return
  v2PriorLaunchCloseProofMissing.value = ready.profile === 'persistent-readonly'
    && ready.launch_fallback_reason === 'PRIOR_LAUNCH_CLOSE_PROOF_MISSING'
  if (v2PriorLaunchCloseProofMissing.value) return
  const copied = (ready as IntegerRuntimeReady & {stopped_copy_readonly?: unknown}).stopped_copy_readonly
  v2HistoryCopyReadonly.value = copied !== undefined && copied !== false
  const count = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
  const budget = ready.collection_finite_budget
  if (budget && [budget.dispatched_slots,budget.pending_tickets,budget.max_active_slots,budget.max_admitted_tickets,
    budget.reserved_raw_bytes,budget.raw_budget_bytes].every(count)
    && budget.max_active_slots > 0 && budget.dispatched_slots <= budget.max_active_slots
    && (budget.parked_native_slots === undefined || count(budget.parked_native_slots))
    && budget.dispatched_slots + budget.pending_tickets + (budget.parked_native_slots || 0) <= budget.max_admitted_tickets
    && budget.reserved_raw_bytes <= budget.raw_budget_bytes && typeof budget.admission_closed === 'boolean') v2Budget.value = budget
  const resource = ready.collection_disk_resources
  if (resource && (resource.free_bytes === null || count(resource.free_bytes))
    && count(resource.finite_raw_headroom_bytes) && count(resource.minimum_remaining_bytes)
    && (resource.backend_rss_bytes == null || count(resource.backend_rss_bytes))
    && (resource.host_cpu_percent == null || typeof resource.host_cpu_percent === 'number' && Number.isFinite(resource.host_cpu_percent)
      && resource.host_cpu_percent >= 0 && resource.host_cpu_percent <= 100)
    && ['NORMAL','DEFER_ANALYSIS','STOP_CAPTURE','HOLD_NEW_CAPTURE'].includes(resource.action)) v2Resources.value = resource
}

function applyV2StopReceipt(status:IntegerUnattendedStatus):boolean {
  if(!v2ScopeMatches()||String(status.site_id)!==String(v2Scope!.siteId)||status.launch_id!==v2Scope!.launchId
    ||!status.terminal_for_launch||!['DRAIN_PENDING','DRAINED','DRAIN_FAILED'].includes(status.state))return false
  const previous=v2StopReceipt.value
  if(previous&&['DRAINED','DRAIN_FAILED'].includes(previous.state)&&status.state!==previous.state
    &&!isExactGroundSyslogTerminalRecovery(previous,status))return false
  v2StopReceipt.value=status
  return true
}
async function refreshV2StopStatus():Promise<void>{
  if(v2PriorLaunchCloseProofMissing.value||(!v2StopRequested.value&&v2Snapshot.value)||v2Stopping.value||v2StatusReading.value||!v2ScopeMatches()
    ||v2StopReceipt.value?.state==='DRAINED'
    ||v2StopReceipt.value?.state==='DRAIN_FAILED'&&v2StopReceipt.value.ground_syslog_terminal_recovery?.state!=='RETRY_AVAILABLE')return
  const scope={...v2Scope!},version=++v2StatusVersion
  v2StatusReading.value=true
  try{
    const status=await getIntegerUnattendedStatus(scope)
    if(version!==v2StatusVersion||!v2ScopeMatches()||String(status.site_id)!==String(scope.siteId)||status.launch_id!==scope.launchId)return
    if(status.terminal_for_launch){
      if(applyV2StopReceipt(status)&&v2Snapshot.value&&!v2Snapshot.value.terminal_for_launch)v2Snapshot.value=undefined
    }else if(!v2StopRequested.value&&!v2StopReceipt.value&&!v2Snapshot.value){
      v2ObservedStatus.value=status
    }
  }catch{/* The explicit stop can still be retried in this exact launch. */}
  finally{if(version===v2StatusVersion)v2StatusReading.value=false}
}
let v2LiveTaskReadVersion = 0
async function refreshV2Tasks(): Promise<void> {
  if (!v2Product||v2Stopping.value||!v2ScopeReady())return
  if (v2Loading.value) {
    if (v2LiveTaskReadVersion === v2RequestVersion) void refreshV2StopStatus()
    return
  }
  const version = ++v2RequestVersion
  const scope={...v2Scope!}
  v2Loading.value = true
  if(!v2StopRequested.value||v2StopReceipt.value)v2Error.value = ''
  try {
    // Resolve the read-only fallback before polling owners that may be unavailable.
    const ready = await getIntegerRuntimeReady().catch(() => undefined)
    if (version !== v2RequestVersion || !v2ScopeReady()) return
    if (ready) applyV2RuntimeStatus(ready)
    else {
      v2Budget.value = undefined
      v2Resources.value = undefined
      v2HistoryCopyReadonly.value = true
    }
    if (v2PriorLaunchCloseProofMissing.value) {
      v2Snapshot.value = undefined
      v2ObservedStatus.value = undefined
      v2StatusVersion += 1
      v2StatusReading.value = false
      const parent = await getOpticalParentCurrent(scope).catch(() => undefined)
      if (version === v2RequestVersion && v2ScopeReady()) {
        v2PriorTracksideParent.value = parent?.status === 'drain_unconfirmed' ? parent.parent_task_id : null
      }
      return
    }
    v2PriorTracksideParent.value = null
    v2LiveTaskReadVersion = version
    void refreshV2StopStatus()
    const tasks = await getIntegerUnattendedTasks(scope)
    if (version !== v2RequestVersion || !v2ScopeReady()) return
    if(v2StopReceipt.value&&!applyV2StopReceipt(tasks)){
      // An older OPEN or nonmatching terminal response is not current task
      // evidence after an independently witnessed stop receipt.
      return
    }
    if(tasks.terminal_for_launch&&!applyV2StopReceipt(tasks))return
    v2ObservedStatus.value=tasks
    v2Snapshot.value = tasks
    // Bound the receipt set to identities still visible in this accepted current snapshot.
    const visible=new Set([
      ...tasks.other_runs.filter(run=>run.owner==='heartbeat').map(run=>heartbeatStopKey(run.run_id)),
      ...(tasks.heartbeat_batch_windows||[]).map(run=>heartbeatStopKey(run.run_id)),
      ...tasks.other_runs.filter(run=>run.owner==='syslog').map(run=>syslogStopKey(run.run_id,run.session_id)),
      ...v2TaskRows.value.map(finiteStopKey),
    ])
    v2IndividualReceipts.value=new Set([...v2IndividualReceipts.value].filter(key=>visible.has(key)))
  } catch (cause) {
    if (version === v2RequestVersion) {
      v2Snapshot.value = undefined
      v2Error.value = apiErrorDetail(cause).message || (cause instanceof Error ? cause.message : '任务状态读取失败。')
    }
  } finally {
    if (version === v2RequestVersion) v2Loading.value = false
  }
}

async function stopV2Tasks(): Promise<void> {
  if (!v2Product || !v2CanStop.value || !v2ScopeReady()) return
  const scope={...v2Scope!}
  v2Confirming.value=true
  let confirmed=false
  try{
    confirmed=await confirm({
      type: 'WARNING',
      title: '停止当前采集',
      message: '将停止当前已登记的采集，并等待正在运行的资源排空。是否继续？',
      confirmText: '停止并排空',
    })
  }finally{v2Confirming.value=false}
  // A site/launch change while the dialog was open cannot redirect this
  // side-effect to either the new backend or a stale prior native owner.
  if(!confirmed||!v2ScopeMatches()||!v2CanStop.value)return
  v2Stopping.value = true
  v2StopRequested.value=true
  v2Error.value = ''
  v2RequestVersion+=1;v2Loading.value=false
  v2StatusVersion+=1;v2StatusReading.value=false
  try {
    const result = await stopIntegerUnattended(scope)
    if(!v2ScopeMatches())return
    if(!applyV2StopReceipt(result))throw new Error('停止状态未确认。')
    v2Snapshot.value=undefined
    if (result.state === 'DRAIN_PENDING') ElMessage.info('停止请求已提交，正在排空。')
    else if (result.state === 'DRAIN_FAILED') ElMessage.warning('停止请求未确认完成。')
    else if(result.state==='DRAINED') ElMessage.success('采集已停止。')
  } catch (cause) {
    if(v2ScopeMatches())v2Error.value = apiErrorDetail(cause).message || (cause instanceof Error ? cause.message : '停止采集失败。')
  } finally {
    v2Stopping.value = false
    if(v2ScopeMatches())void refreshV2Tasks()
  }
}

const v2CanIndividualStop=computed(()=>v2ScopeMatches()&&!v2PriorLaunchCloseProofMissing.value&&!v2Stopping.value&&!v2StopRequested.value&&v2NativeStatus.value?.state==='OPEN')
const v2HeartbeatWindow = computed(()=>v2Snapshot.value?.other_runs.find(run=>run.owner==='heartbeat'&&run.individual_stop_available&&run.run_id!==null))
const v2HeartbeatStopping=ref(false)
async function stopV2HeartbeatWindow(selected?:{run_id:string|number|null}):Promise<void>{
  const run=selected??v2HeartbeatWindow.value
  if(!run||run.run_id===null||!v2ScopeReady()||v2HeartbeatStopping.value)return
  const scope={...v2Scope!}
  v2HeartbeatStopping.value=true
  try{
    if(!await confirm({type:'WARNING',title:'仅停止当前 Heartbeat 地址窗口',message:'当前地址窗口尚未采集的样本将停止；其他采集继续运行。',confirmText:'停止窗口'}))return
    if(!v2ScopeReady()||scope.launchId!==v2Scope!.launchId||scope.siteId!==v2Scope!.siteId)return
    const stillCurrent=selected
      ?v2Snapshot.value?.heartbeat_batch_windows?.some(item=>String(item.run_id)===String(run.run_id)&&item.individual_stop_available)
      :String(v2HeartbeatWindow.value?.run_id)===String(run.run_id)
    if(!stillCurrent||!v2CanIndividualStop.value||hasIndividualReceipt(heartbeatStopKey(run.run_id)))return
    const result=await stopIntegerHeartbeatWindow(scope,String(run.run_id))
    if(!v2ScopeReady()||scope.launchId!==v2Scope!.launchId||scope.siteId!==v2Scope!.siteId)return
    if(result.drain==='DRAIN_PENDING')ElMessage.info('Heartbeat 当前地址窗口正在排空。')
    else {v2IndividualReceipts.value.add(heartbeatStopKey(run.run_id));ElMessage.success('已确认该 Heartbeat 窗口退出。')}
    void refreshV2Tasks()
  }catch(cause){if(v2ScopeReady()&&scope.launchId===v2Scope!.launchId&&scope.siteId===v2Scope!.siteId)v2Error.value=apiErrorDetail(cause).message||'Heartbeat 窗口退出未确认。'}
  finally{v2HeartbeatStopping.value=false}
}
const v2SyslogRun=computed(()=>v2Snapshot.value?.other_runs.find(run=>run.owner==='syslog'&&run.individual_stop_available&&run.run_id!==null&&run.session_id!==null))
const v2SyslogStopping=ref(false)
async function retryV2SyslogTerminalArchive():Promise<void>{
  const failed=v2StopReceipt.value
  const run=failed?.ground_syslog_terminal_recovery
  if(failed?.state!=='DRAIN_FAILED'||run?.state!=='RETRY_AVAILABLE'||!v2ScopeReady()||v2SyslogStopping.value)return
  const scope={...v2Scope!}
  const current=()=>v2ScopeMatches()&&scope.siteId===v2Scope!.siteId&&scope.launchId===v2Scope!.launchId
  v2SyslogStopping.value=true
  v2Error.value=''
  try{
    const result=await stopIntegerSyslogRun(scope,String(run.run_id),String(run.session_id))
    if(!current())return
    if(!result.archive_confirmed)throw new Error('Syslog 归档仍未确认。')
    const status=await getIntegerUnattendedStatus(scope)
    if(!current())return
    if(!isExactGroundSyslogTerminalRecovery(failed,status)||!applyV2StopReceipt(status))throw new Error('Syslog 归档恢复回执未确认。')
    ElMessage.success('已重新核验该次 Syslog 归档。')
    void refreshV2Tasks()
  }catch(cause){if(current())v2Error.value=apiErrorDetail(cause).message||'Syslog 归档仍未确认。'}
  finally{v2SyslogStopping.value=false}
}
async function stopV2SyslogRun():Promise<void>{
  const run=v2SyslogRun.value
  if(!run||run.run_id===null||run.session_id===null||!v2ScopeReady()||v2SyslogStopping.value)return
  const scope={...v2Scope!}
  v2SyslogStopping.value=true
  try{
    if(!await confirm({type:'WARNING',title:'仅停止 Syslog 统一任务',message:'同时停止 TCP/UDP 接收，排空已收到的原始日志并归档；其他采集继续运行。',confirmText:'停止并归档 Syslog'}))return
    if(!v2ScopeReady()||scope.siteId!==v2Scope!.siteId||scope.launchId!==v2Scope!.launchId)return
    if(!v2CanIndividualStop.value||String(v2SyslogRun.value?.run_id)!==String(run.run_id)||String(v2SyslogRun.value?.session_id)!==String(run.session_id)||hasIndividualReceipt(syslogStopKey(run.run_id,run.session_id)))return
    const result=await stopIntegerSyslogRun(scope,String(run.run_id),String(run.session_id))
    if(!v2ScopeReady()||scope.siteId!==v2Scope!.siteId||scope.launchId!==v2Scope!.launchId)return
    if(result.drain==='DRAIN_PENDING')ElMessage.info('Syslog 已请求停止，正在排空，归档尚未确认。')
    else if(result.archive_confirmed){v2IndividualReceipts.value.add(syslogStopKey(run.run_id,run.session_id));ElMessage.success('Syslog 已停止并确认归档。')}
    else ElMessage.warning('Syslog 归档未确认。')
    void refreshV2Tasks()
  }catch(cause){if(v2ScopeReady()&&scope.siteId===v2Scope!.siteId&&scope.launchId===v2Scope!.launchId)v2Error.value=apiErrorDetail(cause).message||'Syslog 停止归档未确认。'}
  finally{v2SyslogStopping.value=false}
}
const v2IndividualStopping=ref('')
async function stopV2FiniteTask(row:V2TaskRow):Promise<void>{
  if(!v2ScopeReady()||!row.cancelable||!row.sessionId||!row.operation||v2IndividualStopping.value)return
  const scope={...v2Scope!}
  v2IndividualStopping.value=row.taskId
  try{
    if(!await confirm({type:'WARNING',title:'仅停止选定任务',message:`停止 ${row.label}，等待该任务原始数据排空；其他任务继续运行。`,confirmText:'停止此任务'}))return
    if(!v2ScopeReady()||scope.siteId!==v2Scope!.siteId||scope.launchId!==v2Scope!.launchId)return
    if(!v2CanIndividualStop.value||!v2TaskRows.value.some(current=>current.cancelable&&current.taskId===row.taskId&&current.sessionId===row.sessionId&&current.operation===row.operation)||hasIndividualReceipt(finiteStopKey(row)))return
    const result=await cancelIntegerFiniteTask(scope,{taskId:row.taskId,sessionId:row.sessionId,operation:row.operation})
    if(!v2ScopeReady()||scope.siteId!==v2Scope!.siteId||scope.launchId!==v2Scope!.launchId)return
    if(result.drain==='DRAIN_PENDING')ElMessage.info('仅此任务已请求停止，正在排空，可再次确认。')
    else {
      v2IndividualReceipts.value.add(finiteStopKey(row))
      if(row.operation==='QUICK_PING'&&result.state==='DISPATCH_CLAIMED')ElMessage.warning('已确认此任务退出，取消结果未确认。其他任务未停止。')
      else ElMessage.success('已确认此任务退出，其他任务未停止。')
    }
    void refreshV2Tasks()
  }catch(cause){if(v2ScopeReady()&&scope.siteId===v2Scope!.siteId&&scope.launchId===v2Scope!.launchId)v2Error.value=apiErrorDetail(cause).message||'单任务退出未确认。'}
  finally{v2IndividualStopping.value=''}
}

const v2OpticalRecovering=ref('')
async function recoverV2OpticalPreparation(row:V2TaskRow):Promise<void>{
  const batchId=row.opticalRecoveryBatchId
  if(!v2ScopeReady()||!row.unmountedPreparation||!batchId||!row.sessionId||v2OpticalRecovering.value)return
  const scope={...v2Scope!}
  if(!await confirm({type:'WARNING',title:'确认原光衰批次准备失败的任务',message:'仅核对原批次中未完成的任务结束证据，不重新采集，不取消其他正在执行的任务。',confirmText:'确认原批次结束'}))return
  if(!v2ScopeReady()||scope.siteId!==v2Scope!.siteId||scope.launchId!==v2Scope!.launchId||
    !v2TaskRows.value.some(current=>current.taskId===row.taskId&&current.sessionId===row.sessionId&&current.opticalRecoveryBatchId===batchId))return
  v2OpticalRecovering.value=batchId
  try{
    const status=await stopOpticalBatch(scope,batchId)
    if(!v2ScopeReady()||scope.siteId!==v2Scope!.siteId||scope.launchId!==v2Scope!.launchId)return
    const actual=status.items.find(item=>String(item.task_id)===row.taskId&&String(item.session_id)===row.sessionId)
    if(actual?.state==='failed'&&actual.reason==='native_preparation_failed'&&actual.raw_receipt_sha256===null&&actual.fact_count===null)
      ElMessage.success('已确认原任务准备失败并结束，没有重新采集。')
    else ElMessage.warning('原任务结束状态仍未确认。')
    await refreshV2Tasks()
  }catch(cause){if(v2ScopeReady()&&scope.siteId===v2Scope!.siteId&&scope.launchId===v2Scope!.launchId)v2Error.value=apiErrorDetail(cause).message||'原光衰任务结束状态未确认。'}
  finally{v2OpticalRecovering.value=''}
}

async function replayV2Raw(row: V2TaskRow): Promise<void> {
  if (!row.replayRaw || v2RawDownloading.value || !v2ScopeReady() || !row.operation ||
      !Object.hasOwn(taskHistoryOperations,row.operation) || !/^[1-9][0-9]{0,18}$/.test(row.taskId)) return
  const epoch=++v2RawEpoch
  const current=()=>epoch===v2RawEpoch&&pageActive&&v2ScopeMatches()
  const exact=hasExactTaskReceipt({session_id:row.sessionId,raw_receipt_sha256:row.rawReceiptSha256})
  if(row.operation==='SYSLOG'&&!exact)return
  v2RawDownloading.value=row.taskId;v2RawNotice.value=''
  try {
    const result = await downloadBackendResource({
      apiPath: exact?`/api/v2/integer/tasks/history/${row.taskId}/raw`:`/api/v2/integer/collection-history/${row.taskId}/raw`,
      query: { site_id: v2Scope!.siteId, requested_launch_id: v2Scope!.launchId,...(exact?{session_id:row.sessionId!,receipt_sha256:row.rawReceiptSha256!}:{}) },
      // Display labels can contain "/" or IPv6 ":"; use the fixed native
      // operation enum, not user/target text, in the Windows Save suggestion.
      suggestedName: `NetConsole-V2-${row.operation}-${row.taskId}.raw`,
    })
    if(!current())return
    if(result.status==='saved')v2RawNotice.value='已校验并保存历史 Raw。'
    else if(result.status==='cancelled')v2RawNotice.value='已取消保存历史 Raw。'
    else v2RawNotice.value='历史 Raw 保存未确认，请核对证据。'
  } catch {
    if(current())v2RawNotice.value='历史 Raw 保存未确认，请核对证据。'
  } finally {
    if(epoch===v2RawEpoch)v2RawDownloading.value=''
  }
}

async function refreshTasks(): Promise<void> {
  if (v2Product) return
  const site = activeSiteContext.value?.siteId
  if (!pageActive || !site || siteContextState.value !== 'ready' || invalidDates.value) return
  clearTimeout(searchTimer)
  searchTimer = undefined
  const query = new URLSearchParams({ device_only: String(!allModules.value), expected_site: site })
  const search = keyword.value.trim()
  if (search) query.set('search', search)
  query.set('limit', String(pageSize + 1))
  query.set('offset', String((page.value - 1) * pageSize))
  if (deviceFilter.value.trim()) query.set('device_id', deviceFilter.value.trim())
  if (historySort.value !== 'updated_desc') query.set('sort', historySort.value)
  if (selectedKind.value) query.set('kind', selectedKind.value)
  if (createdFrom.value) query.set('created_from', createdFrom.value)
  if (createdThrough.value) query.set('created_through', createdThrough.value)
  selectedStatuses.value.forEach(status => query.append('result', status))
  selectedModules.value.forEach(module => query.append('module', module))
  await taskQuery.load(query.toString())
}

watch([() => activeSiteContext.value?.siteId, siteContextState, () => activeSiteContext.value?.revision], ([site, state], [previousSite, previousState]) => {
  if (v2Product) {
    invalidateRawNotice();v2RequestVersion+=1;v2Loading.value=false
    v2StatusVersion+=1;v2StatusReading.value=false
    v2Snapshot.value = undefined
    v2ObservedStatus.value=undefined
    v2PriorLaunchCloseProofMissing.value = false
    v2PriorTracksideParent.value = null
    if(!v2ScopeMatches()){v2StopReceipt.value=undefined;v2StopRequested.value=false;v2IndividualReceipts.value.clear()}
    v2Error.value = ''
    if (v2PollingTimer !== undefined) void refreshV2Tasks()
    return
  }
  if (site && site === previousSite && (state === 'loading' || (state === 'ready' && previousState === 'loading'))) {
    if (state === 'ready') {
      if (pollingTimer !== undefined) void refreshTasks()
      openPendingTask()
    }
    return
  }
  clearTimeout(searchTimer)
  page.value = 1
  taskQuery.reset()
  taskContextError.value = ''
  detailVisible.value = false
  detailTaskId.value = ''
  createVisible.value = false
  initialDeviceUuid.value = ''
  resultVisible.value = false
  resultTaskId.value = ''
  schedules.value = []
  schedulesVisible.value = false
  if (siteContextState.value === 'switching') deviceFilter.value = ''
  if (pollingTimer !== undefined) void refreshTasks()
  openPendingTask()
}, { flush: 'sync' })

watch([keyword, deviceFilter, historySort, selectedStatuses, selectedModules, selectedKind, allModules, createdFrom, createdThrough], () => {
  page.value = 1
  clearTimeout(searchTimer)
  searchTimer = undefined
  taskQuery.cancel()
  if (pollingTimer !== undefined) searchTimer = setTimeout(() => { searchTimer = undefined; void refreshTasks() }, 250)
})

function changePage(direction: number): void {
  page.value += direction
  void refreshTasks()
}

function handleVisibility(): void {
  if (document.hidden) stopPolling()
  else startPolling()
}

function openPendingTask(): void {
  if (!pendingTaskId || !pageActive || !activeSiteContext.value || siteContextState.value !== 'ready') return
  const id = pendingTaskId
  pendingTaskId = ''
  openTaskDetail(id)
}

function openTaskDetail(task: TaskItem | string): void {
  taskContextError.value = ''
  detailTaskId.value = typeof task === 'string' ? task : task.id
  detailVisible.value = true
}

function openDeviceResults(id: string): void {
  resultTaskId.value = id
  resultVisible.value = true
}

async function trackSubmittedTask(id: string): Promise<void> {
  openTaskDetail(id)
  await refreshTasks()
}

async function showSchedules(): Promise<void> {
  const site = activeSiteContext.value
  if (!site || siteContextState.value !== 'ready') return
  try {
    const result = await listDeviceTaskSchedules()
    if (site !== activeSiteContext.value || siteContextState.value !== 'ready') return
    schedules.value = result
    schedulesVisible.value = true
  } catch (cause) {
    if (site === activeSiteContext.value) ElMessage.error(cause instanceof Error ? cause.message : '读取任务计划失败')
  }
}

async function cancelSchedule(task: DeviceTaskSchedule): Promise<void> {
  try {
    await cancelDeviceTaskSchedule(task.task_id)
    if (schedulesVisible.value) await showSchedules()
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '取消任务计划失败')
  }
}

function handleDetailLoadError(taskId: string): void {
  taskContextError.value = `未找到任务 ${taskId}，已保留当前任务列表。`
  ElMessage.warning(taskContextError.value)
}

function businessStatusLabel(status: string): string {
  return {
    SUCCESS: '成功',
    PARTIAL_SUCCESS: '部分成功',
    FAILED: '失败',
    WARNING: '告警',
    NO_EFFECTIVE_TARGET: '无有效目标',
    NO_TARGET: '无有效目标',
    CANCELLED: '已取消',
  }[status] || status || '--'
}

function businessResultText(task: TaskItem): string {
  const status = businessStatusLabel(String(task.business_status || '').toUpperCase())
  if (status === '--') return status
  const counts = [
    task.success_count ? `成功 ${task.success_count}` : '',
    task.failed_count ? `失败 ${task.failed_count}` : '',
    task.skipped_count ? `跳过 ${task.skipped_count}` : '',
    task.warning_count ? `告警 ${task.warning_count}` : '',
  ].filter(Boolean)
  return counts.length ? `${status} · ${counts.join(' / ')}` : status
}

function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds || 0))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const remainder = total % 60
  return hours ? `${hours}h ${minutes}m ${remainder}s` : minutes ? `${minutes}m ${remainder}s` : `${remainder}s`
}

function isResidentTask(task: TaskItem): boolean {
  return task.task_mode === 'resident' || task.type === 'ac_mesh_link_resident_poll'
}

function residentProgressLabel(task: TaskItem): string {
  const count = Number(task.current || task.details?.poll_count || 0)
  if (['COMPLETED', 'STOPPED'].includes(task.status)) return `已正常停止 · 共完成 ${count} 次轮询`
  if (task.status === 'STOPPING') return `正在停止 · 已完成 ${count} 次轮询`
  return `常驻运行 · 已完成 ${count} 次轮询`
}
</script>

<template>
  <section class="job-center">
    <el-alert v-if="taskContextError" :title="taskContextError" type="warning" :closable="false" show-icon class="context-alert" />

    <template v-if="v2Product">
      <div class="job-metrics" data-testid="v2-job-metrics">
        <article><span>总体状态</span><strong>{{ v2StateLabel }}</strong></article>
        <article class="active"><span>采集配置</span><strong>{{ v2NativeStatus?.availability === 'ALL_CONFIGURED' ? '全部已配置' : v2NativeStatus?.availability === 'PARTIAL' ? '部分已配置' : v2NativeStatus?.availability === 'EMPTY' ? '暂无配置' : '未读取' }}</strong></article>
        <article><span>任务证据</span><strong>{{ v2Task ? '已读取' : '暂无可展示任务' }}</strong></article>
      </div>

      <div class="job-workspace">
        <aside class="job-filters" aria-label="任务范围">
          <strong>当前授权范围</strong>
          <p>仅显示当前桌面已授权局点的真实采集状态。</p>
          <p v-if="!v2NativeStatus?.aggregate_start_available && !v2TaskCenterPending">当前局点暂未开放新的 V2 采集任务。</p>
        </aside>
        <div class="content-card job-table-card">
          <div class="job-toolbar">
            <div><h2>当前任务</h2></div>
            <div class="job-toolbar-actions">
              <el-button :icon="Refresh" :loading="v2Loading" data-testid="v2-task-refresh" @click="refreshV2Tasks">刷新</el-button>
              <el-button v-if="!v2PriorLaunchCloseProofMissing" type="danger" :loading="v2Stopping" :disabled="!v2CanStop" data-testid="v2-task-stop" @click="stopV2Tasks">{{v2NativeStatus?.state==='DRAIN_PENDING'?'继续确认排空':v2StopRequested&&!v2StopReceipt?'重试停止确认':'停止并排空'}}</el-button>
              <el-button v-if="v2StopReceipt?.ground_syslog_terminal_recovery?.state==='RETRY_AVAILABLE'" :loading="v2SyslogStopping" data-testid="v2-task-syslog-terminal-retry" @click="retryV2SyslogTerminalArchive">重新核验本次 Syslog 归档</el-button>
              <span v-if="v2StopReceipt?.ground_syslog_terminal_recovery?.state==='RECOVERED'">上次 Syslog 归档失败，本次复核已确认。</span>
            </div>
          </div>
          <el-alert v-if="v2Error" :title="v2Error" type="warning" :closable="false" show-icon />
          <div v-if="v2Budget || v2Resources" data-testid="v2-collection-resource-budget" class="v2-collection-budget">
            <strong>{{ v2ResourceLabel }}</strong>
            <span v-if="v2Budget">调度槽位 {{ v2Budget.dispatched_slots }}/{{ v2Budget.max_active_slots }} · 等待 {{ v2Budget.pending_tickets }}<template v-if="v2Budget.parked_native_slots"> · 停止未确认 {{ v2Budget.parked_native_slots }}</template> · 接纳上限 {{ v2Budget.max_admitted_tickets }} · Raw 预留 {{ mib(v2Budget.reserved_raw_bytes) }}/{{ mib(v2Budget.raw_budget_bytes) }}{{ v2Budget.admission_closed ? ' · 已停止新增' : '' }}</span>
            <span v-if="v2Resources">数据盘可用 {{ mib(v2Resources.free_bytes) }} · 主机 CPU {{ v2Resources.host_cpu_percent == null ? '未确认' : v2Resources.host_cpu_percent.toFixed(1) + '%' }} · 后端常驻内存 {{ mib(v2Resources.backend_rss_bytes) }}</span>
            <small>调度槽位和等待项不是已持久化任务；资源不足时仅阻止新增，已接收数据仍需排空。</small>
          </div>
          <section v-if="v2Scope && (v2NativeStatus?.aggregate_start_available || v2NativeStatus?.aggregate_request_pending || v2TaskCenterPending)"
            aria-label="V2任务创建与周期计划" class="v2-task-center-entry">
            <GroundNativeStartPlan
              :scope="v2Scope"
              :available="!!v2NativeStatus?.aggregate_start_available && !v2PriorLaunchCloseProofMissing && !v2TaskCenterPending"
              :ac-resource-available="v2NativeStatus?.owners.ac_fit_ap_resources.configured === true"
              :switch-lldp-available="v2NativeStatus?.switch_cycle_operations?.includes('SWITCH_LLDP') === true"
              :switch-ports-available="v2NativeStatus?.switch_cycle_operations?.includes('SWITCH_PORT_INVENTORY') === true"
              :fit-ap-optical-available="v2NativeStatus?.owners.fit_ap_optical.configured === true"
              :ac-mesh-available="v2NativeStatus?.owners.ac_mesh_link.configured === true"
              @pending="v2TaskCenterPending = $event"
              @changed="refreshV2TaskCenter"
              @saved="v2ResidentPlanRefreshKey++"
            />
          </section>
          <section v-if="v2Scope && v2ScopeMatches()" aria-label="V2 常驻计划" class="v2-task-center-entry">
            <el-button data-testid="v2-resident-plan-open" :aria-expanded="v2ResidentPlanOpen"
              @click="v2ResidentPlanOpen = !v2ResidentPlanOpen">常驻计划管理</el-button>
            <ResidentPlanManager v-if="v2ResidentPlanOpen" :scope="v2Scope" :refresh-key="v2ResidentPlanRefreshKey"
              :read-only="v2HistoryCopyReadonly || v2PriorLaunchCloseProofMissing" @changed="refreshV2Tasks" />
          </section>
          <el-alert v-if="v2PriorLaunchCloseProofMissing" data-testid="v2-task-prior-launch-notice"
            :title="t('runtime_self_check.prior_launch_missing', '缺少上一次正式运行的停机证明，当前局点只能读取。')"
            :description="v2PriorTracksideParent === null
              ? t('job_center.prior_launch_summaries', '可查询已保存的任务摘要。当前无法停止旧任务或回放历史 Raw。')
              : t('job_center.prior_trackside_parent', '轨旁光衰父任务 {task} 等待排空确认。可查询已保存的任务摘要。当前无法停止旧任务或回放历史 Raw。').replace('{task}', String(v2PriorTracksideParent))"
            type="warning" :closable="false" show-icon />
          <el-skeleton v-else-if="v2Loading && !v2Snapshot && !v2NativeStatus" class="job-error" :rows="4" aria-label="正在加载任务" />
          <template v-else>
            <p v-if="v2HeartbeatWindow">Heartbeat {{ v2HeartbeatWindow.target?.address }} · {{ v2HeartbeatWindow.target?.role==='BACKUP'?'备用地址':'主管理地址' }}
              <el-button link type="danger" :loading="v2HeartbeatStopping" :disabled="v2HeartbeatStopping || !v2CanIndividualStop || hasIndividualReceipt(heartbeatStopKey(v2HeartbeatWindow.run_id))" data-testid="v2-heartbeat-window-stop" @click="stopV2HeartbeatWindow()">{{ hasIndividualReceipt(heartbeatStopKey(v2HeartbeatWindow.run_id)) ? '退出已确认' : '停止此 Heartbeat 窗口' }}</el-button>
            </p>
            <p v-for="window in (v2Snapshot?.heartbeat_batch_windows||[]).filter(item=>item.individual_stop_available)" :key="String(window.run_id)">Heartbeat {{ window.address }} · {{ window.role==='BACKUP'?'备用地址':'主管理地址' }}
              <el-button link type="danger" :loading="v2HeartbeatStopping" :disabled="v2HeartbeatStopping || !v2CanIndividualStop || hasIndividualReceipt(heartbeatStopKey(window.run_id))" data-testid="v2-heartbeat-batch-window-stop" @click="stopV2HeartbeatWindow(window)">{{ hasIndividualReceipt(heartbeatStopKey(window.run_id)) ? '退出已确认' : '停止此 Heartbeat 窗口' }}</el-button>
            </p>
            <p v-if="v2SyslogRun">Syslog TCP/UDP 统一采集
              <el-button link type="danger" :loading="v2SyslogStopping" :disabled="v2SyslogStopping || !v2CanIndividualStop || hasIndividualReceipt(syslogStopKey(v2SyslogRun.run_id,v2SyslogRun.session_id))" data-testid="v2-syslog-run-stop" @click="stopV2SyslogRun">{{ hasIndividualReceipt(syslogStopKey(v2SyslogRun.run_id,v2SyslogRun.session_id)) ? '归档已确认' : '停止并归档 Syslog' }}</el-button>
            </p>
            <p v-if="v2Snapshot?.other_runs.find(run=>run.owner==='syslog')?.tasks_has_more" data-testid="v2-syslog-task-preview">
              Syslog 当前运行仅展示最近 128 条任务，共 {{ v2Snapshot.other_runs.find(run=>run.owner==='syslog')?.tasks_total_count }} 条；完整记录请使用历史查询。
            </p>
            <p v-if="v2RawNotice" data-testid="v2-current-raw-notice" role="status">{{v2RawNotice}}</p>
            <div v-if="v2TaskRows.length" data-testid="v2-task-outcome-summary" aria-label="当前任务结果摘要" class="v2-task-outcome-summary">
              <strong>当前后端已返回 {{ v2TaskOutcomeSummary.total }} 个任务</strong>
              <span>成功 {{ v2TaskOutcomeSummary.success }}</span>
              <span>失败 {{ v2TaskOutcomeSummary.failed }}</span>
              <span>取消 {{ v2TaskOutcomeSummary.cancelled }}</span>
              <span>跳过 {{ v2TaskOutcomeSummary.skipped }}</span>
              <span>部分成功 {{ v2TaskOutcomeSummary.partial }}</span>
              <span>未确认 {{ v2TaskOutcomeSummary.unconfirmed }}</span>
              <span>处理中 {{ v2TaskOutcomeSummary.pending }}</span>
            </div>
            <table v-if="v2TaskRows.length" class="v2-task-table">
              <thead><tr><th>任务</th><th>Task</th><th>Session</th><th>状态</th><th>Facts</th><th>Raw receipt SHA-256</th><th>结果</th><th>历史证据</th></tr></thead>
              <tbody><tr v-for="row in v2TaskRows" :key="row.taskId">
                <td>{{ row.label }}</td>
                <td>Task {{ row.taskId }}</td>
                <td>Session {{ row.sessionId ?? '—' }}</td>
                <td><NcStatusTag :status="row.state" /></td>
                <td>{{row.operation==='SYSLOG'&&row.result==='DRAIN_UNCONFIRMED'?'已记录 Raw 条目（未封存 / Facts 未确认）':row.operation==='SYSLOG'&&row.result==='RAW_ONLY'?'Raw 封段记录（Facts 未确认）':'Facts'}} {{ row.factCount ?? '—' }}</td>
                <td>Raw receipt SHA-256 {{ row.rawReceiptSha256 ?? '—' }}</td>
                <td><NcStatusTag :status="row.resultCode" :label="statusLabelOverride(row.result)" /> <el-button v-if="row.cancelable" link type="danger" :disabled="!!v2IndividualStopping || !v2CanIndividualStop || hasIndividualReceipt(finiteStopKey(row))" :loading="v2IndividualStopping===row.taskId" data-testid="v2-finite-task-stop" @click="stopV2FiniteTask(row)">{{ hasIndividualReceipt(finiteStopKey(row)) ? '退出已确认' : '停止此任务' }}</el-button>
                  <el-button v-if="row.opticalRecoveryBatchId" link type="primary" :disabled="!!v2OpticalRecovering" :loading="v2OpticalRecovering===row.opticalRecoveryBatchId" data-testid="v2-optical-preparation-recover" @click="recoverV2OpticalPreparation(row)">确认原批次结束</el-button></td>
                <td><el-button v-if="row.replayRaw" link type="primary" :loading="v2RawDownloading === row.taskId" @click="replayV2Raw(row)">{{row.operation==='SYSLOG'?'校验并保存完整原始封段':'回放 Raw'}}</el-button><span v-else-if="row.unmountedPreparation">未采集（无 Raw / Facts）</span><span v-else-if="row.operation==='QUICK_PING'&&row.state==='CANCELLED'">—</span><span v-else>{{row.label==='Quick Ping'?'专用 Facts':'未登记可核证 Raw'}}</span></td>
              </tr></tbody>
            </table>
            <p v-else-if="v2Loading && !v2Snapshot" class="empty-state">持久任务证据读取中</p>
            <p v-else-if="v2Snapshot" class="empty-state">当前范围没有可展示的持久任务证据。</p>
            <p v-else class="empty-state">持久任务证据尚未确认。</p>

            <h3 class="v2-task-section-title">后台采集状态</h3>
            <table class="v2-task-table">
              <thead><tr><th>采集</th><th>状态</th><th>停止状态</th></tr></thead>
              <tbody><tr v-for="row in v2OwnerRows" :key="row.owner">
                <td>{{ row.label }}</td><td>{{ row.text }}</td><td>{{ row.drain === 'NOT_CONFIGURED' ? '—' : row.drain === 'DRAINED' ? '已排空' : row.drain === 'FINALIZATION_FAILED' ? '归档未确认' : '待确认' }}</td>
              </tr></tbody>
            </table>
          </template>
          <PersistentTaskHistory v-if="v2Scope && v2ScopeMatches()"
            :key="String(v2Scope.siteId)+':'+v2Scope.launchId+':'+v2HistoryCopyReadonly+':'+v2PriorLaunchCloseProofMissing" :site-id="String(v2Scope.siteId)" :launch-id="v2Scope.launchId" :copy-readonly="v2HistoryCopyReadonly" :closed-raw-replay="v2PriorLaunchCloseProofMissing" />
          <section v-if="!v2HistoryCopyReadonly && v2ScopeMatches() && isFeatureEnabled('module.mesh_analysis')"
            aria-label="离线 MESH 分析任务">
            <el-button data-testid="v2-local-mesh-tasks" :aria-expanded="v2LocalMeshHistoryOpen"
              @click="v2LocalMeshHistoryOpen = !v2LocalMeshHistoryOpen">离线 MESH 分析任务</el-button>
            <V2LocalMeshLogView v-if="v2LocalMeshHistoryOpen" history-only />
          </section>
        </div>
      </div>
    </template>

    <template v-else>
    <div class="job-metrics">
      <article><span>任务总数</span><strong>{{ summary?.total ?? '—' }}</strong></article>
      <article class="active"><span>运行中</span><strong>{{ summary?.running ?? '—' }}</strong></article>
      <article><span>排队中</span><strong>{{ summary?.queued ?? '—' }}</strong></article>
      <article class="success"><span>成功</span><strong>{{ summary?.success ?? '—' }}</strong></article>
      <article class="danger"><span>失败</span><strong>{{ summary?.failed ?? '—' }}</strong></article>
      <article class="warning"><span>部分成功</span><strong>{{ summary?.partial_success ?? '—' }}</strong></article>
      <article><span>已停止 / 中断</span><strong>{{ summary?.stopped ?? '—' }}</strong></article>
    </div>

    <div class="job-workspace">
      <aside class="job-filters" aria-label="任务分类">
        <label class="scope-filter"><input :checked="allModules" type="checkbox" @change="allModules = ($event.target as HTMLInputElement).checked" /> 包含其他模块</label>
        <button type="button" :aria-pressed="!selectedKind" @click="selectedKind = ''">全部任务</button>
        <button v-for="kind in taskKinds" :key="kind" type="button"
          :aria-pressed="selectedKind === kind" @click="selectedKind = kind">{{ deviceTaskLabels[kind] }}</button>
        <NcMultiValueFilter v-model="selectedStatuses" :options="taskStatusOptions" :labels="taskStatusLabels" placeholder="全部状态" />
        <NcMultiValueFilter v-model="selectedModules" :options="taskModuleOptions" :labels="taskModuleLabels" placeholder="全部模块" />
        <label>创建日期从 <input :value="createdFrom" type="date" @change="createdFrom = ($event.target as HTMLInputElement).value" :max="createdThrough || undefined" /></label>
        <label>创建日期至 <input :value="createdThrough" type="date" @change="createdThrough = ($event.target as HTMLInputElement).value" :min="createdFrom || undefined" /></label>
      </aside>
    <div class="content-card job-table-card">
      <div class="job-toolbar">
        <div>
          <h2>任务列表</h2>
          <router-link v-if="initialKind === 'diagnostic' && isFeatureEnabled('capability.devices.collect')" :to="{ name: 'device-diagnostic-downloads' }">设备诊断下载</router-link>
          <router-link v-if="initialKind === 'backup' && isFeatureEnabled('module.config_collection')" :to="{ name: 'config-collection' }">配置采集中心</router-link>
          <router-link v-if="!initialKind && isFeatureEnabled('module.file_management')" :to="{ name: 'device-file-manager' }">文件管理</router-link>
        </div>
        <div class="job-toolbar-actions">
          <el-input v-model="keyword" clearable maxlength="200" placeholder="搜索任务、设备或错误" class="job-search" />
          <el-input v-model="deviceFilter" clearable maxlength="200" placeholder="设备名称 / UUID / 序列号 / MAC" aria-label="设备历史筛选" class="job-search" />
          <el-select v-model="historySort" aria-label="全部历史排序" class="job-sort">
            <el-option value="updated_desc" label="最近更新" />
            <el-option value="created_desc" label="创建时间 · 新到旧" />
            <el-option value="created_asc" label="创建时间 · 旧到新" />
            <el-option value="finished_desc" label="最近完成" />
          </el-select>
          <el-button :icon="Refresh" :loading="loading" @click="refreshTasks">刷新</el-button>
          <router-link v-if="isFeatureEnabled('module.logs')" :to="{ name: 'logs', query: { tab: 'logs' } }">{{ t('shell.runtime_logs', '运行日志') }}</router-link>
          <el-button v-if="isFeatureEnabled('module.devices')" @click="showSchedules">定时计划</el-button>
          <el-button v-if="isFeatureEnabled('module.devices')" type="primary" @click="initialDeviceUuid = ''; createVisible = true">创建设备任务</el-button>
        </div>
      </div>

      <div v-if="invalidDates" class="job-error" role="alert">起始日期应早于或等于结束日期</div>
      <div v-if="error" class="job-error" role="alert">
        任务列表加载失败
        <el-button link type="primary" @click="refreshTasks">重试</el-button>
      </div>
      <el-skeleton v-if="initialLoading" class="job-error" :rows="5" aria-label="正在加载任务" />
      <NcDataTable v-else :aria-busy="loading" table-id="job-center-tasks" route-key="/tasks" :data="invalidDates ? [] : tasks" :columns="columns" empty-text="暂无任务记录" height="max(220px, calc(100dvh - 350px))" row-key="id">
        <template #cell-task="{ row }">
          <button class="job-task-link cell-title" type="button" @click="openTaskDetail(row)">{{ row.name }}</button>
        </template>
        <template #cell-status="{ row }"><NcStatusTag :status="row.status" /></template>
        <template #cell-progress="{ row }">
          <span v-if="isResidentTask(row)" class="resident-progress">{{ residentProgressLabel(row) }}</span>
          <span v-else-if="row.progress_mode === 'indeterminate'">{{ row.current ?? '—' }}</span>
          <el-progress v-else :percentage="row.progress" :stroke-width="5" :aria-label="'执行进度 · ' + row.name" />
        </template>
        <template #cell-actions="{ row }">
          <el-button link type="primary" :icon="View" @click="openTaskDetail(row)">详情</el-button>
          <router-link v-if="isFeatureEnabled('module.logs')" :to="{ name: 'logs', query: { tab: 'task-logs', task_id: row.id } }">{{ t('job_center.task_logs', '任务日志') }}</router-link>
          <el-button v-if="row.type === deviceMaintenanceTask" link type="primary" @click="openDeviceResults(row.id)">执行结果</el-button>
        </template>
      </NcDataTable>
      <nav v-if="!invalidDates && (page > 1 || hasNextPage)" class="job-pagination" aria-label="任务分页">
        <el-button :disabled="page === 1 || loading" @click="changePage(-1)">上一页</el-button>
        <span>第 {{ page }} 页</span>
        <el-button :disabled="!hasNextPage || loading" @click="changePage(1)">下一页</el-button>
      </nav>
    </div>

    <TaskDetailDrawer
      v-model="detailVisible"
      :task-id="detailTaskId"
      inline
      :source="allModules ? 'global-list' : 'job-center'"
      @load-error="handleDetailLoadError"
    />
    </div>
    <DeviceTaskCreateDialog v-if="createVisible" :key="initialKind" v-model="createVisible" :initial-kind="initialKind" :initial-device-uuid="initialDeviceUuid" @submitted="trackSubmittedTask" @scheduled="showSchedules" />
    <el-dialog v-model="schedulesVisible" title="定时计划" width="min(720px, 92vw)">
      <el-button :icon="Refresh" @click="showSchedules">刷新</el-button>
      <ul v-if="schedules.length">
        <li v-for="plan in schedules" :key="plan.task_id">
          {{ formatTaskDateTime(plan.scheduled_at) }} · {{ plan.request.kind }} · {{ plan.request.device_uuids.length }} 台 · {{ planStatus[plan.status] }}
          <span v-if="plan.error">{{ plan.error }}</span>
          <el-button v-if="plan.status === 'SUBMITTED'" link @click="openTaskDetail(plan.task_id)">详情</el-button>
          <el-button link @click="cancelSchedule(plan)">{{ plan.status === 'WAITING' ? '取消' : '移除' }}</el-button>
        </li>
      </ul>
      <el-empty v-else description="暂无定时计划" />
    </el-dialog>
    <DeviceTaskResultDialog v-if="resultVisible" v-model="resultVisible" :task-id="resultTaskId" @submitted="trackSubmittedTask" />
    </template>
  </section>
</template>

<style scoped>
.job-center { width: 100%; min-width: 0; }
.job-center h3.v2-task-section-title { margin: 18px 0 8px; font-size: 14px; }
.v2-task-table { width: 100%; border-collapse: collapse; }
.v2-task-table th, .v2-task-table td { padding: 10px 8px; border-bottom: 1px solid var(--nc-border-light); text-align: left; }
.job-filters p { margin: 4px 0; color: var(--nc-text-secondary); font-size: 12px; }
.job-center { position: relative; }
.job-center :deep(.el-progress__text) { font-variant-numeric: tabular-nums; }
.job-toolbar :is(a, button):focus-visible { outline: 2px solid var(--nc-text-active); outline-offset: 2px; }
.job-workspace { position: relative; display: grid; grid-template-columns: 168px minmax(0, 1fr); gap: 12px; align-items: start; }
.job-filters { display: grid; gap: 5px; padding: 8px; background: var(--nc-bg-panel); border: 1px solid var(--nc-border-light); border-radius: var(--nc-radius-sm); min-width: 0; }
.job-filters label { display: grid; gap: 3px; color: var(--nc-text-secondary); font-size: 12px; }
.job-filters .scope-filter { display: flex; align-items: center; }
.job-filters input[type="date"] { width: 100%; min-width: 0; color: var(--nc-text-primary); background: var(--nc-bg-muted); border: 1px solid var(--nc-border); border-radius: var(--nc-radius-sm); padding: 4px; color-scheme: dark; }
.job-filters button, .job-task-link { padding: 7px 9px; text-align: start; border: 0; border-radius: var(--nc-radius-sm); color: var(--nc-text-primary); background: transparent; cursor: pointer; }
.job-filters button:hover, .job-task-link:hover { background: var(--nc-bg-hover); }
.job-filters button[aria-pressed="true"] { background: var(--nc-bg-active); color: var(--nc-text-active); }
.job-task-link { padding: 3px 6px; width: 100%; font: inherit; font-weight: 600; }
.job-sort { width: 140px; }
.job-search { width: min(290px, 100%); }
.job-pagination { display: flex; align-items: center; justify-content: flex-end; padding: 8px; gap: 8px; }
.job-center :deep(.task-inline-context .task-detail-content) { padding: 12px; }
.readonly-alert, .context-alert { margin-bottom: 16px; }
.v2-collection-budget { display: grid; gap: 4px; padding: 10px 12px; margin-bottom: 10px; border: 1px solid var(--nc-border); border-radius: 8px; }
.v2-collection-budget span, .v2-collection-budget small { color: var(--nc-text-secondary); }
.job-metrics { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 10px; margin-bottom: 12px; }
.job-metrics article { padding: 10px 14px; background: var(--nc-bg-panel); border: 1px solid var(--nc-border); border-top: 3px solid var(--nc-border-strong); border-radius: 10px; }
.job-metrics article.active { border-top-color: var(--nc-primary); }
.job-metrics article.success { border-top-color: var(--nc-success); }
.job-metrics article.danger { border-top-color: var(--nc-danger); }
.job-metrics article.warning { border-top-color: var(--nc-warning); }
.job-metrics span { display: block; color: var(--nc-text-secondary); font-size: 12px; }
.job-metrics strong { display: block; margin-top: 7px; color: var(--nc-text-primary); font-size: 25px; }
.job-table-card { min-width: 0; }
.job-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 18px; padding: 17px 19px; border-bottom: 1px solid var(--nc-divider); }
.job-toolbar h2 { margin: 0; }
.job-toolbar p { margin: 5px 0 0; color: var(--nc-text-secondary); font-size: 12px; }
.job-toolbar-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.job-error { margin: 12px 16px 0; width: auto; }
.cell-title, .cell-subtitle { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cell-subtitle { margin-top: 5px; color: var(--nc-text-tertiary); font-size: 11px; }
@media (max-width: 950px) {
  .job-workspace { grid-template-columns: minmax(0, 1fr); }
  .job-filters { display: flex; flex-wrap: wrap; }
}
@media (max-width: 1200px) {
  .job-metrics { grid-template-columns: repeat(3, 1fr); }
  .job-toolbar { align-items: flex-start; flex-direction: column; }
  .job-toolbar-actions { flex-wrap: wrap; width: 100%; }
}
</style>
