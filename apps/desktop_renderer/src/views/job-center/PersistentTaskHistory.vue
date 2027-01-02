<script setup lang="ts">
import { onBeforeUnmount, onDeactivated, ref } from 'vue'
import FitApSubjectDetail from './FitApSubjectDetail.vue'
import { getRuntimeConfig,downloadBackendResource } from '../../platform/runtime'
import { apiErrorDetail, apiRequest } from '../../api/client'
import { getV2PersistedTaskRawEvidence } from '../../api/v2CollectionHistory'
import { readPersistedTaskHistory, readExactSwitchHistory, taskHistoryOperations, taskHistoryStates, taskHistoryTimeKinds, type TaskHistoryTimeKind, type PersistedTaskRow, type TaskHistoryTarget, type ExactPortHistory } from '../../api/v2PersistentTaskHistory'
import { getIntegerQuickPingHistory, integerQuickPingIdText, quickPingDeadlineReceipts, quickPingHistoryTarget, quickPingScopeMatches, type IntegerWireId } from '../../api/v2IntegerCatalog'
import { validateQuickPingHistoryFacts } from '../devices/v2QuickPingHistoryChart'
import { scopedDeviceArchiveRoute } from '../devices/deviceInventoryIdentity'
import { readNativeConfigContent, type NativeConfigContent } from '../../api/v2ConfigSnapshot'
import { getPriorAcResourceBatchForTask, type PriorAcResourceBatchStatus } from '../../api/v2AcResourceBatch'
import { getPriorOpticalBatchForTask, type PriorOpticalBatchStatus } from '../../api/v2OpticalBatch'

const props = defineProps<{siteId: string; launchId: string; copyReadonly?: boolean; closedRawReplay?: boolean}>()
const operation = ref<keyof typeof taskHistoryOperations | ''>('')
const state = ref<keyof typeof taskHistoryStates | ''>('')
const timeKind = ref<TaskHistoryTimeKind | ''>('')
const target = ref<TaskHistoryTarget>()
const targetLabel = ref('')
const fromLocal = ref('')
const beforeLocal = ref('')
const unknownTimeCount = ref(0)
const rows = ref<PersistedTaskRow[]>([])
const next = ref<IntegerWireId | null>(null)
const cursors = ref<(IntegerWireId | null)[]>([null])
const loaded = ref(false)
const loading = ref(false)
const error = ref('')
const savingRaw=ref(''),rawNotice=ref('')
const quickPingRawReceipts=ref<Record<string,{sequence:number;digest:string;priorLaunchId?:string}[]>>({})
const loadingQuickPingRaw=ref('')
const portHistory=ref<ExactPortHistory>(),portError=ref(''),portLoading=ref(false)
let portRequest:AbortController|undefined
function clearPortHistory(){portRequest?.abort();portRequest=undefined;portHistory.value=undefined;portError.value='';portLoading.value=false}
const configContent=ref<NativeConfigContent>(),configError=ref(''),configLoading=ref(false)
let configRequest:AbortController|undefined
function clearConfigContent(){configRequest?.abort();configRequest=undefined;configContent.value=undefined;configError.value='';configLoading.value=false}
const priorBatch = ref<{ optical: boolean; result: PriorAcResourceBatchStatus | PriorOpticalBatchStatus }>()
const priorBatchLoading = ref<PersistedTaskRow>()
const priorBatchError = ref('')
let priorBatchRequest: AbortController | undefined
const priorBatchStatusLabels = { completed: '已完成', partial: '部分结果', drain_unconfirmed: '排空未确认' }
const priorBatchItemLabels: Partial<Record<PriorAcResourceBatchStatus['items'][number]['state'], string>> = {
  observed: '已确认', raw_only: '仅原始数据', failed: '失败', cancelled: '已取消', drain_unconfirmed: '排空未确认',
}
function clearPriorBatch() {
  priorBatchRequest?.abort()
  priorBatchRequest = undefined
  priorBatch.value = undefined
  priorBatchLoading.value = undefined
  priorBatchError.value = ''
}
const acConnectionCommand = 'display wlan ap all connection-record'
const acSwitchOverCommand = 'display wlan ap statistics switch-over-record'
const acConnectionPreviewLimit = 8192
interface AcSwitchOverReport {
  site_id: string; launch_id: string; task_id: string; session_id: string; raw_receipt_sha256: string
  ac_id: string; address_id: string; role: string; captured_address: string
  observed_at_ns?: string
  status: 'not_captured' | 'rejected' | 'unparseable' | 'partial' | 'observed'
  records: {reported_ap_name: string; ap_mac: string | null; device_time: string; reason: string; result: string; tunnel_down_reason: string}[]
}
const acConnectionPreview = ref<{ row: PersistedTaskRow; text?: string; truncated: boolean;
  switchOver?: {text: string; truncated: boolean; report?: AcSwitchOverReport; error?: boolean} }>()
const acConnectionLoading = ref<PersistedTaskRow>()
const acConnectionError = ref(false)
let acConnectionRequest: AbortController | undefined
function clearAcConnection() {
  acConnectionRequest?.abort()
  acConnectionRequest = undefined
  acConnectionLoading.value = undefined
  acConnectionPreview.value = undefined
  acConnectionError.value = false
}
let generation=0
let active: AbortController | undefined
function reset() {
  clearPriorBatch()
  clearAcConnection()
  clearPortHistory();clearConfigContent();generation++;savingRaw.value=rawNotice.value='';quickPingRawReceipts.value={};loadingQuickPingRaw.value=''
  active?.abort()
  active = undefined
  rows.value = []; next.value = null; cursors.value = [null]
  loading.value = false; loaded.value = false; error.value = ''; unknownTimeCount.value = 0
}
function selectedTime() {
  if (!timeKind.value) return undefined
  // A local calendar entry is explicitly interpreted using the workstation's
  // local zone. Send an absolute UTC time, never an unqualified date string.
  const from=new Date(fromLocal.value),before=new Date(beforeLocal.value)
  if (!Number.isFinite(from.getTime()) || !Number.isFinite(before.getTime()) || from>=before)
    throw Error('请选择有效的开始和结束时间，结束必须晚于开始。')
  return {kind:timeKind.value,from:from.toISOString(),before:before.toISOString()}
}
async function query(cursor:IntegerWireId | null, direction:'first'|'next'|'previous') {
  clearPriorBatch()
  clearAcConnection()
  clearPortHistory();clearConfigContent();generation++;rawNotice.value='';savingRaw.value='';quickPingRawReceipts.value={};loadingQuickPingRaw.value=''
  active?.abort()
  const controller = new AbortController()
  active = controller
  loading.value = true
  error.value = ''
  try {
    const page = await readPersistedTaskHistory(props,{operation:operation.value,state:state.value,cursor,signal:controller.signal,time:selectedTime(),target:target.value})
    if (active !== controller) return
    rows.value = page.items
    next.value = page.next_cursor
    unknownTimeCount.value = page.unknown_time_count
    loaded.value = true
    if (direction === 'first') cursors.value = [null]
    else if (direction === 'next') cursors.value.push(cursor)
    else cursors.value.pop()
  } catch (cause) {
    if (active === controller && !controller.signal.aborted) {
      if (direction === 'first') {
        rows.value = []; next.value = null; loaded.value = false
        unknownTimeCount.value = 0
      }
      error.value = apiErrorDetail(cause).message || (cause instanceof Error ? cause.message : '历史任务读取失败，请重新查询。')
    }
  } finally {
    if (active === controller) loading.value = false
  }
}
function selectTarget(row:PersistedTaskRow, exactAddress:boolean) {
  if(loading.value||!rows.value.includes(row)||row.device_id===null||exactAddress&&(row.address_id===null||row.role===null))return
  target.value={deviceId:row.device_id,...(exactAddress?{addressId:row.address_id!,role:row.role!}:{})}
  targetLabel.value=(row.device_name||'所选历史设备')+(exactAddress?' · '+(row.current_address?'当前登记地址 '+row.current_address:'历史管理地址（无当前登记）')+' · 采集时'+(row.role==='BACKUP'?'备用':'主用'):'（全部管理地址）')
  reset();void query(null,'first')
}
function clearTarget(){target.value=undefined;targetLabel.value='';reset();void query(null,'first')}
function canReadPriorBatch(row: PersistedTaskRow) {
  return !props.copyReadonly && !props.closedRawReplay
    && (row.operation === 'AC_FIT_AP_RESOURCES' || row.operation === 'FIT_AP_OPTICAL')
    && row.device_id !== null && row.address_id !== null && row.role !== null
}
async function openPriorBatch(row: PersistedTaskRow) {
  const scope = { siteId: props.siteId, launchId: props.launchId }
  const scopeMatches = () => {
    const runtime = getRuntimeConfig().integerPersistentReadOnly
    return runtime?.siteId === scope.siteId && runtime.launchId === scope.launchId
      && props.siteId === scope.siteId && props.launchId === scope.launchId
  }
  if (!canReadPriorBatch(row) || !rows.value.includes(row) || !scopeMatches() || loading.value
    || row.device_id === null || row.address_id === null || row.role === null) return
  clearPriorBatch()
  const request = priorBatchRequest = new AbortController()
  const current = () => priorBatchRequest === request && !request.signal.aborted
    && scopeMatches() && canReadPriorBatch(row) && rows.value.includes(row)
  priorBatchLoading.value = row
  const optical = row.operation === 'FIT_AP_OPTICAL'
  const target = { taskId: row.task_id, sessionId: row.session_id, addressId: row.address_id, role: row.role }
  try {
    const result = optical
      ? await getPriorOpticalBatchForTask(scope, { ...target, fitApId: row.device_id }, request.signal)
      : await getPriorAcResourceBatchForTask(scope, { ...target, acId: row.device_id }, request.signal)
    if (current()) priorBatch.value = { optical, result }
  } catch {
    if (current()) priorBatchError.value = optical ? '所选任务的跨启动光功率批次证据不可用。' : '所选任务的跨启动 AC 批次证据不可用。'
  } finally {
    if (priorBatchRequest === request) priorBatchLoading.value = undefined
  }
}
async function openPortHistory(row:PersistedTaskRow) {
  if(props.copyReadonly||loading.value||!rows.value.includes(row))return
  clearPortHistory();const request=portRequest=new AbortController()
  portLoading.value=true
  try {
    const result=await readExactSwitchHistory(props,row,request.signal)
    if(portRequest===request&&!request.signal.aborted)portHistory.value=result
  } catch {if(portRequest===request&&!request.signal.aborted)portError.value=row.operation==='SWITCH_LLDP'?'所选任务的 LLDP 原始邻居无法核实，未显示业务数据。':'所选任务的端口 Facts 无法核实，未显示业务数据。'}
  finally{if(portRequest===request)portLoading.value=false}
}
async function openConfigSnapshot(row:PersistedTaskRow) {
  const runtime=getRuntimeConfig().integerPersistentReadOnly
  const receipt=row.raw_receipt_sha256
  if(props.copyReadonly||loading.value||configLoading.value||!rows.value.includes(row)||row.operation!=='CONFIG_SNAPSHOT'
    ||row.state!=='COMPLETED'||row.outcome!=='OBSERVED'||row.fact_count!==2||!receipt||!/^[a-f0-9]{64}$/.test(receipt)
    ||row.device_id===null||row.address_id===null||row.role===null||row.completed_at_ns===null
    ||runtime?.siteId!==props.siteId||runtime.launchId!==props.launchId)return
  clearConfigContent()
  const request=configRequest=new AbortController(),version=generation
  const current=()=>configRequest===request&&!request.signal.aborted&&generation===version
    &&getRuntimeConfig().integerPersistentReadOnly?.siteId===props.siteId
    &&getRuntimeConfig().integerPersistentReadOnly?.launchId===props.launchId
    &&rows.value.includes(row)&&row.raw_receipt_sha256===receipt
  configLoading.value=true
  try{
    const value=await readNativeConfigContent({siteId:props.siteId,launchId:props.launchId,deviceId:String(row.device_id),addressId:String(row.address_id)},String(row.task_id),request.signal)
    if(!current())return
    if(value.task_id!==String(row.task_id)||value.device_id!==String(row.device_id)||value.address_id!==String(row.address_id)
      ||value.observed_at_ns!==String(row.completed_at_ns))throw new Error('配置 Facts 与历史任务身份不一致')
    configContent.value=value
  }catch(cause){if(current())configError.value=apiErrorDetail(cause).message||'配置 Facts 无法核实，正文未显示。'}
  finally{if(configRequest===request)configLoading.value=false}
}
async function saveRaw(row:PersistedTaskRow){
  const scope=getRuntimeConfig().integerPersistentReadOnly,receipt=row.raw_receipt_sha256
  if(props.copyReadonly&&!props.closedRawReplay||savingRaw.value||loading.value||!receipt||!rows.value.includes(row)
    ||scope?.siteId!==props.siteId||scope.launchId!==props.launchId)return
  const version=generation,task=String(row.task_id)
  const current=()=>{const checked=getRuntimeConfig().integerPersistentReadOnly;return generation===version&&checked?.siteId===props.siteId&&checked.launchId===props.launchId}
  savingRaw.value=task;rawNotice.value=''
  try{
    const result=await downloadBackendResource({apiPath:`/api/v2/integer/tasks/history/${task}/raw`,
      query:{site_id:props.siteId,requested_launch_id:props.launchId,session_id:String(row.session_id),receipt_sha256:receipt},
      suggestedName:`NetConsole-V2-${row.operation}-${task}.raw`})
    if(current())rawNotice.value=result.status==='saved'?'已校验并保存所选历史 Raw':result.status==='cancelled'?'已取消保存历史 Raw':'历史 Raw 保存未确认，请核对证据。'
  }catch{if(current())rawNotice.value='历史 Raw 保存未确认，请核对证据。'}
  finally{if(current())savingRaw.value=''}
}
function taskRawSaveLabel(row: PersistedTaskRow) {
  if (row.operation === 'SYSLOG') {
    return row.state === 'DRAIN_UNCONFIRMED' ? '校验并保存中断封段 Raw' : '校验并保存完整原始封段'
  }
  return row.state === 'CANCELLED' ? '校验并保存已取消任务 Raw' : '校验并保存 Raw'
}
function canReadAcConnection(row: PersistedTaskRow) {
  return !props.copyReadonly && !props.closedRawReplay && row.operation === 'AC_FIT_AP_RESOURCES'
    && row.device_id !== null && row.address_id !== null && row.role !== null
    && row.completed_at_ns !== null && typeof row.raw_receipt_sha256 === 'string'
}
async function openAcConnection(row: PersistedTaskRow) {
  const scope = { siteId: props.siteId, launchId: props.launchId }
  const scopeMatches = () => {
    const runtime = getRuntimeConfig().integerPersistentReadOnly
    return runtime?.siteId === scope.siteId && runtime.launchId === scope.launchId
      && props.siteId === scope.siteId && props.launchId === scope.launchId
  }
  const receipt = row.raw_receipt_sha256
  if (loading.value || acConnectionLoading.value === row || !rows.value.includes(row)
    || !canReadAcConnection(row) || !receipt || !scopeMatches()) return
  clearAcConnection()
  const request = acConnectionRequest = new AbortController()
  const current = () => acConnectionRequest === request && !request.signal.aborted
    && scopeMatches() && canReadAcConnection(row) && rows.value.includes(row) && row.raw_receipt_sha256 === receipt
  acConnectionLoading.value = row
  try {
    const payload = await getV2PersistedTaskRawEvidence(scope, String(row.task_id), String(row.session_id), receipt, request.signal)
    if (!current()) return
    // Decode the stored command-to-text envelope without interpreting AP identities or Facts.
    const outputs: unknown = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(payload))
    if (!outputs || typeof outputs !== 'object' || Array.isArray(outputs)) throw new Error('AC Raw 命令封装无效')
    const entries = Object.entries(outputs)
    if (!entries.length || entries.some(([command, output]) => !command || typeof output !== 'string')) {
      throw new Error('AC Raw 命令封装无效')
    }
    const commands = outputs as Record<string, string>
    const text = commands[acConnectionCommand], switchOver = commands[acSwitchOverCommand]
    acConnectionPreview.value = { row, text: text?.slice(0, acConnectionPreviewLimit), truncated: (text?.length ?? 0) > acConnectionPreviewLimit }
    if (switchOver !== undefined) {
      acConnectionPreview.value.switchOver = {text: switchOver.slice(0, acConnectionPreviewLimit), truncated: switchOver.length > acConnectionPreviewLimit}
      if (row.outcome === 'OBSERVED') {
        const params = new URLSearchParams({site_id: scope.siteId, requested_launch_id: scope.launchId,
          task_id: String(row.task_id), session_id: String(row.session_id), receipt_sha256: receipt})
        try {
          const report = await apiRequest<AcSwitchOverReport>('/api/v2/integer/catalog/ac-fit-ap-resources/switch-over-report?' + params,
            {signal: request.signal, coalesce: false})
          if (!current()) return
          if (report.site_id !== scope.siteId || report.launch_id !== scope.launchId || report.task_id !== String(row.task_id)
            || report.session_id !== String(row.session_id) || report.raw_receipt_sha256 !== receipt
            || report.ac_id !== String(row.device_id) || report.address_id !== String(row.address_id) || report.role !== row.role
            || !Array.isArray(report.records)) throw new Error('主备切换报表与所选历史任务不一致')
          acConnectionPreview.value.switchOver.report = report
        } catch {
          if (current()) acConnectionPreview.value.switchOver.error = true
        }
      }
    }
  } catch {
    if (current()) acConnectionError.value = true
  } finally {
    if (acConnectionRequest === request) {
      acConnectionRequest = undefined
      acConnectionLoading.value = undefined
    }
  }
}
async function loadQuickPingRawReceipts(row:PersistedTaskRow){
  const scope=getRuntimeConfig().integerPersistentReadOnly,task=integerQuickPingIdText(row.task_id),session=integerQuickPingIdText(row.session_id)
  const deadline = row.quick_ping_deadline_capture_launch_id
  const captureLaunch = deadline ?? row.quick_ping_capture_launch_id
  if(props.copyReadonly||loading.value||loadingQuickPingRaw.value||!rows.value.includes(row)||row.operation!=='QUICK_PING'
    ||(!deadline&&row.quick_ping_fact_evidence!=='COMMITTED_HISTORY')||!captureLaunch||!task||!session||scope?.siteId!==props.siteId||scope.launchId!==props.launchId)return
  const version=generation;loadingQuickPingRaw.value=session;rawNotice.value=''
  try{
    const priorLaunchId=captureLaunch===props.launchId?undefined:captureLaunch
    const result=await getIntegerQuickPingHistory(props.siteId,props.launchId,task,session,{priorLaunchId})
    const facts=result.facts
    const historyTarget=quickPingHistoryTarget(result.target)
    if(generation!==version||!quickPingScopeMatches(result,props.siteId,props.launchId)
      ||integerQuickPingIdText(result.task_id)!==task||integerQuickPingIdText(result.session_id)!==session
      ||result.prior_launch_id!==priorLaunchId||result.source_id!==(deadline ? row.source_id : row.quick_ping_source_id)
      ||result.generation_id!==(deadline ? row.generation_id : row.quick_ping_generation_id)||!historyTarget
      ||historyTarget.deviceId!==String(row.device_id)||historyTarget.addressId!==String(row.address_id)||historyTarget.role!==row.role)
      throw new Error('Quick Ping Raw 收据范围无效')
    if (deadline) {
      const receipts = quickPingDeadlineReceipts(result)
      if (!receipts?.length || receipts.some((receipt,index)=>receipt.sequence!==index)) throw new Error('Quick Ping 超时 Raw 收据无效')
      quickPingRawReceipts.value={...quickPingRawReceipts.value,[session]:receipts.map(receipt=>({
        sequence:receipt.sequence,digest:receipt.receipt_sha256,...(priorLaunchId?{priorLaunchId}:{})
      }))}
      return
    }
    if(result.reason!==undefined||!validateQuickPingHistoryFacts(facts)||facts.length!==3
       ||facts.some(fact=>typeof fact.raw_receipt_sha256!=='string'||!/^[a-f0-9]{64}$/.test(fact.raw_receipt_sha256)))throw new Error('Quick Ping Raw 收据范围无效')
    quickPingRawReceipts.value={...quickPingRawReceipts.value,[session]:facts.map(fact=>({
      sequence:Number(fact.probe_sequence),digest:fact.raw_receipt_sha256!,...(priorLaunchId?{priorLaunchId}:{})
    }))}
  }catch(cause){
    if(generation===version)rawNotice.value=apiErrorDetail(cause).message||'Quick Ping 探测 Raw 收据无法核实。'
  }finally{if(generation===version)loadingQuickPingRaw.value=''}
}
function availableQuickPingRawReceipts(row: PersistedTaskRow) {
  const interrupted = row.quick_ping_interrupted_raw
  if (interrupted) return interrupted.probes.map(probe => ({
    sequence: probe.sequence, digest: probe.receipt_sha256, priorLaunchId: interrupted.capture_launch_id,
  }))
  return quickPingRawReceipts.value[String(row.session_id)]
}
async function saveQuickPingRaw(row:PersistedTaskRow,receipt:{sequence:number;digest:string;priorLaunchId?:string}){
  const scope=getRuntimeConfig().integerPersistentReadOnly,task=integerQuickPingIdText(row.task_id),session=integerQuickPingIdText(row.session_id)
  if(props.copyReadonly||loading.value||savingRaw.value||!rows.value.includes(row)||row.operation!=='QUICK_PING'
    ||!task||!session||!/^[a-f0-9]{64}$/.test(receipt.digest)||!Number.isInteger(receipt.sequence)||receipt.sequence<0||receipt.sequence>2
    ||scope?.siteId!==props.siteId||scope.launchId!==props.launchId)return
  const version=generation,current=()=>generation===version&&getRuntimeConfig().integerPersistentReadOnly?.launchId===props.launchId
  savingRaw.value=`${session}:${receipt.sequence}`;rawNotice.value=''
  try{
    const result=await downloadBackendResource({apiPath:`/api/v2/integer/quick-ping/history/${task}/raw`,
      query:{site_id:props.siteId,launch_id:props.launchId,session_id:session,probe_sequence:String(receipt.sequence),
        receipt_sha256:receipt.digest,...(receipt.priorLaunchId?{prior_launch_id:receipt.priorLaunchId}:{})},
      suggestedName:`NetConsole-V2-Quick-Ping-${task}-probe-${receipt.sequence+1}.raw`})
    if(current())rawNotice.value=result.status==='saved'?'已校验并保存所选探测 Raw':result.status==='cancelled'?'已取消保存探测 Raw':result.status==='started'?'浏览器已开始下载':'探测 Raw 保存未确认，请核对证据。'
  }catch{if(current())rawNotice.value='探测 Raw 保存未确认，请核对证据。'}
  finally{if(current())savingRaw.value=''}
}
function displayTime(ns:IntegerWireId | null) {
  if (ns === null) return '—'
  const value = new Date(Number(BigInt(ns)/1000000n))
  return Number.isNaN(value.getTime()) ? '—' : value.toLocaleString()
}
function displayAcObservationTime(ns: AcSwitchOverReport['observed_at_ns']) {
  if (typeof ns !== 'string' || !/^[1-9][0-9]{0,18}$/.test(ns) || BigInt(ns) > 9223372036854775807n) return '—'
  return displayTime(ns)
}
function leave(){target.value=undefined;targetLabel.value='';reset()}
onBeforeUnmount(leave)
onDeactivated(leave)
</script>

<template>
  <section class="persisted-task-history" data-testid="v2-task-history">
    <h3>历史任务</h3>
    <p>读取当前局点持久化任务，包含软件重启前的记录。持久状态不代表当前运行；仅当前任务区支持停止。</p>
    <p>设备名称和地址为当前登记信息，不是历史地址快照。每页检查最多 50 个会话，筛选后可能为空。</p>
    <div class="history-controls">
      <label>业务 <select v-model="operation" :disabled="loading" @change="reset">
        <option value="">全部</option><option v-for="(label,key) in taskHistoryOperations" :key="key" :value="key">{{label}}</option>
      </select></label>
      <label>持久状态 <select v-model="state" :disabled="loading" @change="reset">
        <option value="">全部</option><option v-for="(label,key) in taskHistoryStates" :key="key" :value="key">{{label}}</option>
      </select></label>
      <label>时间依据 <select v-model="timeKind" data-testid="v2-task-history-time-kind" :disabled="loading" @change="reset">
        <option value="">不限时间</option><option v-for="(label,key) in taskHistoryTimeKinds" :key="key" :value="key">{{label}}</option>
      </select></label>
      <template v-if="timeKind">
        <label>开始（含）<input v-model="fromLocal" type="datetime-local" step="1" data-testid="v2-task-history-from" :disabled="loading" @input="reset"></label>
        <label>结束（不含）<input v-model="beforeLocal" type="datetime-local" step="1" data-testid="v2-task-history-before" :disabled="loading" @input="reset"></label>
      </template>
      <span v-if="target" data-testid="v2-task-history-target">仅 {{targetLabel}} <el-button data-testid="v2-task-history-clear-target" :disabled="loading" @click="clearTarget">清除设备筛选</el-button></span>
      <el-button data-testid="v2-task-history-query" :loading="loading" @click="query(null,'first')">查询</el-button>
      <el-button :disabled="loading || cursors.length===1" @click="query(cursors[cursors.length-2],'previous')">上一页</el-button>
      <el-button data-testid="v2-task-history-next" :disabled="loading || next===null" @click="query(next,'next')">下一页</el-button>
    </div>
    <p v-if="timeKind">按电脑本地时间选择，结束不包含在范围内。未知时间不视为匹配；探测时间仅匹配已提交的 Quick Ping 实际探测。</p>
    <p v-if="loaded && unknownTimeCount" data-testid="v2-task-history-unknown-time">本页 {{unknownTimeCount}} 条记录的所选时间未知，未列入结果。</p>
    <p v-if="rawNotice" role="status">{{rawNotice}}</p>
    <el-alert v-if="error" :title="error" type="warning" :closable="false" />
    <table v-if="rows.length" class="history-table">
      <thead><tr><th>采集业务</th><th>设备 / 地址</th><th>持久状态</th><th>提交结果</th><th>接纳时间</th><th>完成时间</th><th v-if="!copyReadonly||closedRawReplay">原始证据</th></tr></thead>
      <tbody><tr v-for="row in rows" :key="String(row.session_id)">
        <td>{{taskHistoryOperations[row.operation]}}<small>Task {{row.task_id}} · Session {{row.session_id}} · Source {{row.source_id ?? '—'}} · Generation {{row.generation_id ?? '—'}}</small></td>
        <td><RouterLink v-if="row.device_name && row.device_id!==null" :to="scopedDeviceArchiveRoute(siteId,row.device_id)">{{row.device_name}}</RouterLink><template v-else>{{row.device_name || (row.device_id === null ? '局点' : '无当前设备登记')}}</template><span v-if="row.current_address"> · 当前登记地址 {{row.current_address}}</span>
          <span v-if="row.role"> · 采集时{{row.role==='BACKUP'?'备用':'主用'}}</span>
          <div v-if="row.device_id!==null"><el-button data-testid="v2-task-history-filter-device" :disabled="loading" @click="selectTarget(row,false)">仅此设备</el-button><el-button v-if="row.address_id!==null&&row.role!==null" data-testid="v2-task-history-filter-address" :disabled="loading" @click="selectTarget(row,true)">仅此管理地址</el-button></div></td>
        <td>{{taskHistoryStates[row.state]}}<FitApSubjectDetail v-if="!copyReadonly && !closedRawReplay && (row.operation==='AC_FIT_AP_RESOURCES'||row.operation==='FIT_AP_OPTICAL')" :site-id="siteId" :launch-id="launchId" :task-id="String(row.task_id)" :session-id="String(row.session_id)" /></td><td>{{row.outcome || (row.quick_ping_fact_evidence==='COMMITTED_HISTORY'?'已提交 History':row.quick_ping_fact_evidence==='UNAVAILABLE'?'Facts 证据缺失或不一致':'—')}}<span v-if="row.fact_count!==null"> · {{row.operation==='SYSLOG'&&row.outcome==='DRAIN_UNCONFIRMED'?'已记录 Raw 条目数（未封存 / Facts 未确认）':row.operation==='SYSLOG'&&row.outcome==='RAW_ONLY'?'Raw 封段记录数（Facts 未确认）':'Facts'}} {{row.fact_count}}</span></td>
        <td>{{displayTime(row.admitted_at_ns)}}<small v-if="row.first_probe_received_at">首条探测：{{row.first_probe_received_at}}</small></td>
        <td>{{displayTime(row.completed_at_ns)}}<small v-if="row.last_probe_received_at">末条探测：{{row.last_probe_received_at}}</small></td>
        <td v-if="!copyReadonly||closedRawReplay">
          <el-button v-if="canReadPriorBatch(row)" :data-testid="row.operation === 'FIT_AP_OPTICAL' ? 'v2-task-optical-prior-batch' : 'v2-task-ac-prior-batch'"
            :disabled="loading||priorBatchLoading===row" :loading="priorBatchLoading===row" @click="openPriorBatch(row)">查看跨启动批次</el-button>
          <el-button v-if="canReadAcConnection(row)" data-testid="v2-task-ac-connection-raw" :disabled="loading||acConnectionLoading===row"
            :loading="acConnectionLoading===row" @click="openAcConnection(row)">查看 AC 连接与切换回显</el-button>
          <template v-if="!copyReadonly"><el-button v-if="!closedRawReplay&&row.operation==='CONFIG_SNAPSHOT'&&row.state==='COMPLETED'&&row.outcome==='OBSERVED'&&row.fact_count===2&&row.raw_receipt_sha256&&row.device_id!==null&&row.address_id!==null&&row.role!==null" data-testid="v2-task-config-facts" :disabled="loading||configLoading" :loading="configLoading" @click="openConfigSnapshot(row)">查看配置 Facts</el-button><el-button v-if="!closedRawReplay&&row.operation==='SWITCH_PORT_INVENTORY'&&row.state==='COMPLETED'&&row.outcome==='OBSERVED'&&row.raw_receipt_sha256" data-testid="v2-task-switch-port-facts" :disabled="loading||portLoading" @click="openPortHistory(row)">查看端口明细</el-button><el-button v-if="!closedRawReplay&&row.operation==='SWITCH_LLDP'&&row.state==='COMPLETED'&&row.outcome==='OBSERVED'&&row.raw_receipt_sha256" data-testid="v2-task-switch-lldp-neighbors" :disabled="loading||portLoading" @click="openPortHistory(row)">查看 LLDP 邻居</el-button></template><el-button v-if="row.raw_receipt_sha256" data-testid="v2-persisted-task-raw" :disabled="loading||!!savingRaw" :loading="savingRaw===String(row.task_id)" @click="saveRaw(row)">{{taskRawSaveLabel(row)}}</el-button><template v-else-if="!closedRawReplay&&row.operation==='QUICK_PING'&&(row.quick_ping_fact_evidence==='COMMITTED_HISTORY'||row.quick_ping_interrupted_raw||row.quick_ping_deadline_capture_launch_id)"><el-button v-if="!availableQuickPingRawReceipts(row)" data-testid="v2-quick-ping-raw-receipts" :disabled="loading||!!loadingQuickPingRaw||!!savingRaw" :loading="loadingQuickPingRaw===String(row.session_id)" @click="loadQuickPingRawReceipts(row)">查看探测 Raw</el-button><el-button v-for="receipt in availableQuickPingRawReceipts(row)||[]" :key="receipt.sequence" :data-testid="`v2-quick-ping-raw-${receipt.sequence}`" :disabled="loading||!!savingRaw" :loading="savingRaw===`${row.session_id}:${receipt.sequence}`" @click="saveQuickPingRaw(row,receipt)">保存探测 {{receipt.sequence+1}} Raw</el-button></template><span v-else>未登记可核证 Raw</span></td>
      </tr></tbody>
    </table>
    <p v-else-if="loaded">本页没有匹配记录。{{next!==null?'可继续查询下一页。':''}}</p>
    <p v-if="portError" role="alert">{{portError}}</p>
    <p v-if="configError" role="alert">{{configError}}</p>
    <p v-if="priorBatchError" role="alert">{{priorBatchError}}</p>
    <section v-if="priorBatch" :data-testid="priorBatch.optical ? 'v2-task-optical-prior-batch-detail' : 'v2-task-ac-prior-batch-detail'">
      <h4>{{priorBatch.optical ? 'FIT-AP 光功率历史批次' : 'AC/FIT-AP 历史批次'}}</h4>
      <el-button @click="clearPriorBatch">关闭批次</el-button>
      <p>{{priorBatchStatusLabels[priorBatch.result.status]}} · 已登记 {{priorBatch.result.items.length}} / {{priorBatch.result.selected_count}} 个选中目标</p>
      <table class="history-table">
        <thead><tr><th v-if="priorBatch.optical">FIT-AP</th><th>AC</th><th>采集地址</th><th>任务 / 会话</th><th>状态</th></tr></thead>
        <tbody><tr v-for="item in priorBatch.result.items" :key="item.task_id ?? item.ac_id">
          <td v-if="priorBatch.optical && 'device_id' in item">{{item.device_id}}</td>
          <td>{{item.ac_id}}</td><td>{{item.address}} · {{item.role === 'BACKUP' ? '备用' : '主用'}}</td>
          <td>{{item.task_id}} / {{item.session_id}}</td><td>{{priorBatchItemLabels[item.state]}}</td>
        </tr></tbody>
      </table>
    </section>
    <p v-if="acConnectionError" role="alert">所选 AC 任务的连接记录原始回显无法核实。</p>
    <section v-if="acConnectionPreview" data-testid="v2-task-ac-connection-preview">
      <h4>AC 连接记录原始回显</h4>
      <p>Task {{acConnectionPreview.row.task_id}} · Session {{acConnectionPreview.row.session_id}} · AC {{acConnectionPreview.row.device_id}}
        · 地址 ID {{acConnectionPreview.row.address_id}} · 采集时{{acConnectionPreview.row.role === 'BACKUP' ? '备用' : '主用'}}</p>
      <el-button @click="clearAcConnection">关闭回显</el-button>
      <p><code>{{acConnectionCommand}}</code></p>
      <p v-if="acConnectionPreview.text === undefined">该历史任务的 Raw 未保留此命令回显。</p>
      <p v-else-if="acConnectionPreview.text === ''">此命令的原始回显为空。</p>
      <pre v-else class="ac-connection-output">{{acConnectionPreview.text}}</pre>
      <p v-if="acConnectionPreview.truncated">回显预览已截断，可保存完整 Raw。</p>
      <template v-if="acConnectionPreview.switchOver">
        <h4>AC 主备切换报表</h4>
        <p v-if="acConnectionPreview.switchOver.error" role="alert">主备切换报表与历史事实无法核实。</p>
        <template v-if="acConnectionPreview.switchOver.report">
          <p>报告来源 {{acConnectionPreview.switchOver.report.captured_address}}
            · AC 基础资源观测时间（本机时区） {{displayAcObservationTime(acConnectionPreview.switchOver.report.observed_at_ns)}}</p>
          <p v-if="acConnectionPreview.switchOver.report.status === 'partial'">部分报表行无法解析，请查看原始回显。</p>
          <p v-else-if="acConnectionPreview.switchOver.report.status === 'rejected'">设备拒绝读取主备切换报表。</p>
          <p v-else-if="acConnectionPreview.switchOver.report.status === 'unparseable'">设备回显中没有可核实的报表行。</p>
          <div v-if="acConnectionPreview.switchOver.report.records.length" class="ac-connection-output">
            <table><thead><tr><th>报告 AP 名称</th><th>核实 MAC</th><th>设备原报时间</th><th>原因</th><th>结果</th><th>隧道断开原因</th></tr></thead>
              <tbody><tr v-for="(record, index) in acConnectionPreview.switchOver.report.records" :key="index">
                <td>{{record.reported_ap_name}}</td><td>{{record.ap_mac ?? '未核实'}}</td><td>{{record.device_time}}</td>
                <td>{{record.reason}}</td><td>{{record.result}}</td><td>{{record.tunnel_down_reason}}</td>
              </tr></tbody></table>
          </div>
        </template>
        <details><summary>查看原始回显</summary><code>{{acSwitchOverCommand}}</code>
          <pre class="ac-connection-output">{{acConnectionPreview.switchOver.text}}</pre>
          <p v-if="acConnectionPreview.switchOver.truncated">回显预览已截断，可保存完整 Raw。</p>
        </details>
      </template>
    </section>
    <section v-if="configContent" data-testid="v2-task-config-detail">
      <h4>所选历史任务配置 Facts（非 Current）</h4>
      <p>Task {{configContent.task_id}} · 设备 {{configContent.device_id}} · 地址 {{configContent.address_id}} · {{displayTime(configContent.observed_at_ns)}}</p>
      <el-button @click="clearConfigContent">关闭配置</el-button>
      <h5>运行配置</h5><pre data-testid="v2-task-config-running">{{configContent.running}}</pre>
      <h5>保存配置</h5><pre data-testid="v2-task-config-saved">{{configContent.saved}}</pre>
    </section>
    <section v-if="portHistory" :data-testid="portHistory.evidence==='NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS'?'v2-task-switch-lldp-detail':'v2-task-switch-port-detail'">
      <h4>{{portHistory.evidence==='NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS'?'所选历史任务 LLDP 原始邻居复核（非 Current）':'所选历史任务端口明细（非 Current）'}}</h4>
      <p>{{portHistory.vendor}} · 采集时地址 {{portHistory.captured_address}} · {{portHistory.role==='PRIMARY'?'主用':'备用'}} · {{displayTime(portHistory.observed_at_ns)}} · 已核对 {{portHistory.items.length}} 条 {{portHistory.evidence==='NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS'?'原始邻居':'Facts'}}</p>
      <el-button @click="clearPortHistory">关闭明细</el-button>
      <template v-if="portHistory.evidence==='NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS'">
        <p>原始命令回显重新解析并核对终态记录；不使用当前邻居或当前设备地址推定历史拓扑。</p>
        <p v-if="!portHistory.items.length">原始回显确认零条邻居观察。</p>
        <table v-else class="history-table"><thead><tr><th>本端接口</th><th>邻居设备</th><th>邻居接口</th><th>邻居 MAC</th><th>邻居管理地址</th></tr></thead><tbody>
          <tr v-for="(neighbor,index) in portHistory.items" :key="index"><td>{{neighbor.local_interface}}</td><td>{{neighbor.neighbor_sysname??'未报告'}}</td><td>{{neighbor.neighbor_interface??'未报告'}}</td><td>{{neighbor.neighbor_mac??'未报告'}}</td><td>{{neighbor.neighbor_ip??'未报告'}}</td></tr>
        </tbody></table>
      </template>
      <p v-else-if="!portHistory.items.length">原始回显确认零条端口观察。</p>
      <table v-else class="history-table"><thead><tr><th>接口</th><th>链路</th><th>协议</th><th>描述</th><th>接收光功率</th><th>发送光功率</th><th>邻居</th></tr></thead><tbody>
        <tr v-for="port in portHistory.items" :key="String(port.interface_name)"><td>{{port.interface_name}}</td><td>{{port.link_status??'未报告'}}</td><td>{{port.protocol_status??'未报告'}}</td><td>{{port.description??'未报告'}}</td><td>{{port.rx_power??'未报告'}}</td><td>{{port.tx_power??'未报告'}}</td><td>{{port.neighbor_sysname??'未报告'}} / {{port.neighbor_interface??'未报告'}}</td></tr>
      </tbody></table>
    </section>
  </section>
</template>

<style scoped>
.persisted-task-history { margin-top: 24px; border-top: 1px solid var(--el-border-color); padding-top: 16px; }
.history-controls { display:flex; flex-wrap:wrap; align-items:center; gap:10px; margin:12px 0; }
.history-controls select,.history-controls input { margin-left:5px; font:inherit; color:var(--el-text-color-primary); background:var(--el-fill-color-blank); border:1px solid var(--el-border-color); padding:4px; }
.history-table { width:100%; border-collapse:collapse; text-align:left; }
.history-table small { display:block; }
.ac-connection-output { max-height: 300px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
.history-table th,.history-table td { padding:8px; border-bottom:1px solid var(--el-border-color); }
</style>
