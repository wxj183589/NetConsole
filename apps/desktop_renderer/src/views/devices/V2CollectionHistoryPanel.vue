<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import {
  getV2CollectionHistory, getV2CollectionHistoryRawEvidence, getV2CollectionTaskStatus, getV2ImportedMrMeshHistory, getV2ImportedResourceHistory, getV2PersistedTaskRawEvidence,
  type V2CollectionHistoryItem, type V2CollectionHistoryOperation, type V2ImportedResourceHistoryItem,
} from '../../api/v2CollectionHistory'
import { decodeV2HistoryRawText } from '../../api/v2HistoryRawText'
import { validIntegerId, type IntegerWireId } from '../../api/v2IntegerCatalog'
import { readExactSwitchHistory, readPersistedTaskHistory, type ExactPortHistory, type PersistedTaskRow, type TaskHistoryTarget } from '../../api/v2PersistentTaskHistory'
import { fitApOpticalHistoryLabel } from '../../i18n/fitApOpticalHistory'
import GroundNativeMrHistory from '../../components/ground-unattended/GroundNativeMrHistory.vue'
import { getNativeMrArchive, getNativeMrArchiveRawEvidence, getNativeMrChannelBusyResult, getNativeMrRadioStatisticsResult, nativeMrArchiveDownloadRequest, nativeMrArchiveRawDownloadRequest, type MrArchiveCursor, type MrHistoryTarget, type NativeMrArchiveOperation, type NativeMrArchiveRawTarget, type NativeMrChannelBusyObservation, type NativeMrRadioStatisticsObservation } from '../../api/v2NativeMrHistory'
import { getLocalOpticalHistory, getLocalOpticalHistoryRaw } from '../../api/v2FitApOptical'
import type { LocalOpticalHistoryPage, LocalOpticalHistoryCursor } from '../../api/v2FitApOpticalScope'
import { v2UnattendedHistoryDownloadRequest } from '../../api/v2UnattendedExport'
import { downloadBackendResource } from '../../platform/runtime'
import { exportDefinition } from '../../platform/exportActionRegistry'
import NcStatusTag from '../../components/NcStatusTag.vue'

const props = withDefaults(defineProps<{
  siteId: IntegerWireId
  launchId: string
  operation: Extract<V2CollectionHistoryOperation, 'FIT_AP_OPTICAL' | 'SWITCH_LLDP' | 'MR_MESH_LINK' | 'MR_MESH_SWITCH_HISTORY' | 'MR_CHANNEL_BUSY' | 'MR_RADIO_STATISTICS' | 'AC_MESH_LINK' | 'AC_FIT_AP_RESOURCES' | 'SWITCH_PORT_INVENTORY' | 'DEVICE_DIAGNOSTIC'>
  deviceId: IntegerWireId
  addressId: IntegerWireId
  addressRole?: string
  persistedSwitchPorts?: boolean
  persistedSwitchLldp?: boolean
  persistedAcResources?: boolean
  lockSwitchAddress?: boolean
  switchAddressHistoryAcrossRoles?: boolean
  switchTask?: { taskId: string; sessionId: string; receipt?: string | null }
  autoLoad?: boolean
  fixedWindow?: Pick<MrHistoryTarget, 'from' | 'before'>
}>(), { autoLoad: false })

type HistoryItem = Omit<V2CollectionHistoryItem, 'outcome'> & { outcome: string | null; persistedRow?: PersistedTaskRow }
const items = ref<HistoryItem[]>([])
const state = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
const error = ref('')
const replaying = ref<string>()
const rawPreview = ref<{ taskId: string; sessionId?: string; bytes: number; text: string; truncated: boolean }>()
const switchHistory = ref<ExactPortHistory>()
const switchHistoryLoading = ref<string>()
const switchHistoryError = ref('')
const switchHistorySaving = ref(false)
const switchHistorySaveNotice = ref('')
const rawSaving = ref<string>()
const rawSaveNotice = ref('')
const imported = ref(false)
const localOptical=ref(false)
const localOpticalPage=ref<LocalOpticalHistoryPage>()
const localOpticalCursor=ref<LocalOpticalHistoryCursor|null>(null)
const nativeOpticalHistory = computed(() => !imported.value && props.operation === 'FIT_AP_OPTICAL')
const exporting = ref(false)
const exportNotice = ref('')
const sourceChoice=ref("")
const returnedSources=ref<Array<{source_id:string;name:string}>>([])
const peerRows=ref<V2ImportedResourceHistoryItem[]>([])
const importedCursor = ref<{observed_at_ns:string;task_id:string}|null>(null)
const formalCursor = ref<{observed_at_ns:string;task_id:string}|null>(null)
const persistedCursor = ref<IntegerWireId | null>(null)
const persistedTarget = ref<TaskHistoryTarget>()
const persistedPortHistory = computed(() => props.persistedSwitchPorts && props.operation === 'SWITCH_PORT_INVENTORY')
const persistedLldpHistory = computed(() => props.persistedSwitchLldp && props.operation === 'SWITCH_LLDP')
const persistedAcHistory = computed(() => props.persistedAcResources && props.operation === 'AC_FIT_AP_RESOURCES')
const switchAddressAcrossRoles = computed(() => props.switchAddressHistoryAcrossRoles && !props.switchTask &&
  (persistedPortHistory.value || persistedLldpHistory.value))
const allowAllSwitchAddresses = computed(() => !props.lockSwitchAddress && !switchAddressAcrossRoles.value)
const showingPersistedSwitchHistory = computed(() => (persistedPortHistory.value || persistedLldpHistory.value) && !imported.value)
const showingPersistedAcHistory = computed(() => persistedAcHistory.value && !imported.value)
const showingPersistedHistory = computed(() => showingPersistedSwitchHistory.value || showingPersistedAcHistory.value)
const selectedHistoryAddress = computed(() => {
  const role = props.addressRole
  if (!validIntegerId(String(props.addressId))) return
  if (switchAddressAcrossRoles.value) return { addressId: props.addressId }
  if (role !== 'PRIMARY' && role !== 'BACKUP') return
  return { addressId: props.addressId, role } as const
})
const nativeMrArchiveCursor = ref<MrArchiveCursor|null>(null)
const nativeMrArchiveMode = ref(false)
const nativeMrArchiveExporting=ref(false)
const nativeMrArchiveExportNotice=ref('')
const mrCommandFacts=ref<
  {taskId:string; operation:'MR_CHANNEL_BUSY'; observations:NativeMrChannelBusyObservation[]} |
  {taskId:string; operation:'MR_RADIO_STATISTICS'; observations:NativeMrRadioStatisticsObservation[]}
>()
const mrCommandLoading=ref<string>()
const mrCommandError=ref('')
let mrCommandRequest:AbortController|undefined
const labels:Record<string,string>={
  interface:'接口',interface_name:'接口',status:'状态',rx_dbm:'接收光功率(dBm)',tx_dbm:'发送光功率(dBm)',
  name:'名称',ap_name:'AP 名称',mac:'MAC',mac_address:'MAC',ip:'IP 地址',ip_address:'IP 地址',online:'在线',
  local_interface:'本端接口',neighbor_sysname:'邻居设备',neighbor_interface:'邻居接口',management_address:'邻居管理地址',
  updated_at:'原处理时间（非设备回显）',collected_at:'采集时间',description:'描述',speed:'速率',duplex:'双工',model:'型号',serial_number:'序列号',
}
function displayField(field:string|number) { return labels[String(field)]??String(field) }
const operationLabels:Record<string,string>={
  MR_MESH_LINK:'MR Mesh-Link',MR_MESH_SWITCH_HISTORY:'MR 主链路切换记录',MR_CHANNEL_BUSY:'MR Channel Busy',MR_RADIO_STATISTICS:'MR 射频统计',AC_MESH_LINK:'AC Mesh-Link',FIT_AP_OPTICAL:'FIT-AP 光衰',
  SWITCH_LLDP:'交换机 LLDP',SWITCH_PORT_INVENTORY:'交换机端口',AC_FIT_AP_RESOURCES:'AC/FIT-AP 资源',
  DEVICE_DIAGNOSTIC:'设备诊断',
}
const operationLabel=computed(()=>operationLabels[props.operation]??props.operation)
function localTime(ms:number) {
  const date=new Date(ms)
  return new Date(ms-date.getTimezoneOffset()*60000).toISOString().slice(0,16)
}
// Minute-precision datetime-local must include the current partial minute
// because formal History treats the upper timestamp as exclusive.
const endOfCurrentMinute=Math.floor(Date.now()/60000)*60000+60000
const rangeStart=ref(localTime(endOfCurrentMinute-23*3600000))
const rangeEnd=ref(localTime(endOfCurrentMinute))
const meshMode=ref<'local'|'peer'|null>(null)
const isMeshHistory = computed(() => props.operation === 'AC_MESH_LINK' || props.operation === 'MR_MESH_LINK')
// Mesh-Link has its own return route. The remaining operations match the resource-return contract.
const supportsImportedHistory = computed(() => isMeshHistory.value ||
  ['AC_FIT_AP_RESOURCES', 'SWITCH_PORT_INVENTORY', 'SWITCH_LLDP', 'FIT_AP_OPTICAL'].includes(props.operation))
const meshTarget=computed<MrHistoryTarget|undefined>(()=>{
  const role=props.addressRole,start=Date.parse(rangeStart.value),end=Date.parse(rangeEnd.value)
  if(!isMeshHistory.value||(role!=='PRIMARY'&&role!=='BACKUP')||!Number.isFinite(start)||!Number.isFinite(end)||start>=end||end-start>31*86400000)return undefined
  return {siteId:String(props.siteId),launchId:props.launchId,deviceId:String(props.deviceId),addressId:String(props.addressId),
          role,from:new Date(start).toISOString(),before:new Date(end).toISOString()}
})
const importedMeshRoleReady=computed(()=>
  !isMeshHistory.value||props.addressRole==='PRIMARY'||props.addressRole==='BACKUP')
function openMeshMode(mode:'local'|'peer'){if(meshTarget.value){reset();meshMode.value=mode}}

let epoch=0
let controller:AbortController|null=null
let rawRequest:AbortController|undefined
let switchHistoryRequest: AbortController | undefined
let opticalRawSaveCheck:AbortController|undefined
function clearSwitchHistory() {
  switchHistoryRequest?.abort()
  switchHistoryRequest = undefined
  switchHistory.value = undefined
  switchHistoryLoading.value = undefined
  switchHistoryError.value = ''
  switchHistorySaveNotice.value = ''
}
function reset(keepSources=false) {
  mrCommandRequest?.abort();mrCommandRequest=undefined;mrCommandFacts.value=undefined;mrCommandLoading.value=undefined;mrCommandError.value=''
  rawRequest?.abort(); rawRequest=undefined
  opticalRawSaveCheck?.abort(); opticalRawSaveCheck=undefined
  meshMode.value=null
  localOptical.value=false;localOpticalPage.value=undefined;localOpticalCursor.value=null
  if(!keepSources){sourceChoice.value='';returnedSources.value=[]}
  peerRows.value=[]
  clearSwitchHistory()
  persistedCursor.value = null
  persistedTarget.value = undefined
  ++epoch; controller?.abort(); imported.value=false; importedCursor.value=null; formalCursor.value=null; nativeMrArchiveCursor.value=null; nativeMrArchiveMode.value=false; items.value=[]; rawPreview.value=undefined
  state.value='idle'; error.value=''; exportNotice.value=''; nativeMrArchiveExportNotice.value=''; replaying.value=undefined; rawSaving.value=undefined; rawSaveNotice.value=''
}
async function openMrCommandFacts(item:HistoryItem){
  const binding=nativeMrArchiveRawBinding(item)
  if(!binding||!['MR_CHANNEL_BUSY','MR_RADIO_STATISTICS'].includes(binding.operation)||item.outcome!=='OBSERVED'||!Number.isSafeInteger(item.fact_count)||item.fact_count===null)return
  mrCommandRequest?.abort()
  const request=mrCommandRequest=new AbortController(),current=epoch
  mrCommandLoading.value=item.task_id;mrCommandError.value='';mrCommandFacts.value=undefined
  try{
    const target={...binding,outcome:'OBSERVED' as const,factCount:item.fact_count}
    const facts = binding.operation === 'MR_RADIO_STATISTICS'
      ? {operation:'MR_RADIO_STATISTICS' as const, observations:(await getNativeMrRadioStatisticsResult(target,request.signal)).command.observations}
      : {operation:'MR_CHANNEL_BUSY' as const, observations:(await getNativeMrChannelBusyResult(target,request.signal)).command.observations}
    if(current!==epoch||mrCommandRequest!==request||request.signal.aborted)return
    mrCommandFacts.value={taskId:item.task_id,...facts}
  }catch(cause){
    if(current===epoch&&mrCommandRequest===request&&!request.signal.aborted)mrCommandError.value=cause instanceof Error?cause.message:'MR Facts 读取失败'
  }finally{
    if(mrCommandRequest===request){mrCommandRequest=undefined;mrCommandLoading.value=undefined}
  }
}
function opticalExportRange() {
  const from = Date.parse(rangeStart.value), before = Date.parse(rangeEnd.value)
  if (!Number.isFinite(from) || !Number.isFinite(before) || before <= from || before - from > 31 * 86400000)
    throw new Error('请选择有效的 31 天以内任务完成时间窗口。')
  return { from: new Date(from).toISOString(), before: new Date(before).toISOString() }
}
async function exportOpticalHistory() {
  if (props.operation !== 'FIT_AP_OPTICAL' || exporting.value) return
  const current = epoch
  const start = rangeStart.value, end = rangeEnd.value
  const stillCurrent = () => current === epoch && start === rangeStart.value && end === rangeEnd.value
  try {
    if (props.addressRole !== 'PRIMARY' && props.addressRole !== 'BACKUP') throw new Error('FIT-AP 光衰导出缺少管理地址角色。')
    const range = opticalExportRange()
    const request = v2UnattendedHistoryDownloadRequest({
      siteId: String(props.siteId), launchId: props.launchId, operation: 'FIT_AP_OPTICAL',
      from: range.from, before: range.before, deviceId: String(props.deviceId),
      addressId: String(props.addressId), role: props.addressRole,
    })
    request.filters = exportDefinition('rail.history_v2_facts_json').filters
    exporting.value = true; exportNotice.value = ''
    const result = await downloadBackendResource(request)
    if (!stillCurrent()) return
    exportNotice.value = result.status === 'saved' ? 'FIT-AP 光衰历史 JSON 已保存。'
      : result.status === 'cancelled' ? '已取消保存 FIT-AP 光衰历史 JSON。'
      : 'FIT-AP 光衰历史 JSON 保存未确认。'
  } catch (cause) {
    if (stillCurrent()) exportNotice.value = cause instanceof Error ? cause.message : 'FIT-AP 光衰历史导出失败。'
  } finally {
    exporting.value = false
  }
}
watch(()=>[props.siteId,props.launchId,props.operation,props.deviceId,props.addressId,props.addressRole,props.persistedSwitchPorts,props.persistedSwitchLldp,props.persistedAcResources,props.lockSwitchAddress,props.switchAddressHistoryAcrossRoles,
  props.switchTask?.taskId,props.switchTask?.sessionId,props.switchTask?.receipt],()=>reset(),{flush:'sync'})
watch([()=>props.fixedWindow?.from,()=>props.fixedWindow?.before],()=>reset(),{flush:'sync'})
watch([rangeStart,rangeEnd],()=>{
  exportNotice.value=''
  if(imported.value||meshMode.value||localOptical.value||nativeMrArchiveMode.value)reset()
},{flush:'sync'})
onBeforeUnmount(()=>reset())


function scope() {
  const role = props.addressRole
  return {
    siteId: String(props.siteId), launchId: props.launchId,
    operation: props.operation, deviceId: String(props.deviceId), addressId: String(props.addressId),
    ...(role === 'PRIMARY' || role === 'BACKUP' ? { role: role as 'PRIMARY' | 'BACKUP' } : {}),
  } as const
}

async function loadPersistedHistory(operation: 'SWITCH_LLDP' | 'SWITCH_PORT_INVENTORY' | 'AC_FIT_AP_RESOURCES', next: boolean, allAddresses: boolean) {
  const address = selectedHistoryAddress.value
  const acResources = operation === 'AC_FIT_AP_RESOURCES'
  if (acResources && (!address || allAddresses || !validIntegerId(String(props.deviceId)))) return
  if (!allowAllSwitchAddresses.value && (!address || allAddresses)) return
  if (operation === 'SWITCH_LLDP' && !next && !allAddresses && !address) return
  const exactTask = acResources ? undefined : props.switchTask
  let cursor = next ? persistedCursor.value : null
  if (exactTask) {
    if (next || allAddresses || !address || !validIntegerId(exactTask.taskId) || !validIntegerId(exactTask.sessionId)) return
    // The exclusive cursor seeks directly to the original session; the largest ID is already first.
    const beforeSession = String(BigInt(exactTask.sessionId) + 1n)
    cursor = validIntegerId(beforeSession) ? beforeSession : null
  }
  const target = next ? persistedTarget.value : {
    deviceId: props.deviceId, ...(allAddresses ? undefined : address),
  }
  if (!target || (next && cursor === null)) return
  const previousTarget = persistedTarget.value
  const sameTarget = previousTarget?.deviceId === target.deviceId
    && previousTarget.addressId === target.addressId && previousTarget.role === target.role
  const previousCursor = persistedCursor.value
  const previousItems = items.value
  const previousRawPreview = rawPreview.value
  const previousSwitchHistory = switchHistory.value
  const previousSwitchHistoryError = switchHistoryError.value
  const previousRawSaveNotice = rawSaveNotice.value
  reset()
  persistedTarget.value = target
  state.value = 'loading'
  const current = epoch, signal = (controller = new AbortController()).signal
  const { siteId, launchId } = scope()
  try {
    const page = await readPersistedTaskHistory({ siteId, launchId }, {
      operation, state: '', cursor, target, signal,
    })
    if (current !== epoch || signal.aborted) return
    let rows = exactTask ? page.items.filter(row => String(row.task_id) === exactTask.taskId
      && String(row.session_id) === exactTask.sessionId) : page.items
    if (acResources) {
      if (rows.some(row => row.operation !== operation || String(row.device_id) !== String(target.deviceId)
        || String(row.address_id) !== String(target.addressId) || row.role !== target.role)) {
        throw new Error('AC/FIT-AP 资源历史与所选管理地址不一致。')
      }
      rows = rows.filter(row => row.completed_at_ns !== null && (row.state === acResourceRawState(row.outcome)
        || (row.state === 'DRAIN_UNCONFIRMED' && row.outcome === 'DRAIN_UNCONFIRMED')))
    }
    if (exactTask?.receipt && rows.some(row => row.raw_receipt_sha256 !== exactTask.receipt)) {
      throw new Error('原批次任务的 Raw 收据未核对，无法回放。')
    }
    items.value = rows.map(row => ({
      persistedRow: row, site_id: siteId, operation,
      task_id: String(row.task_id), session_id: String(row.session_id),
      device_id: String(row.device_id), address_id: row.address_id === null ? null : String(row.address_id), role: row.role,
      source_id: row.source_id === null ? null : String(row.source_id),
      generation_id: row.generation_id === null ? null : String(row.generation_id),
      observed_at_ns: row.completed_at_ns === null ? '' : String(row.completed_at_ns),
      outcome: row.outcome, fact_count: row.fact_count, raw_receipt_sha256: row.raw_receipt_sha256 ?? null,
      raw_file_id: null, receipt_file_id: null, raw_locator: null,
    }))
    persistedCursor.value = exactTask ? null : page.next_cursor
    state.value = 'ready'
  } catch (cause) {
    if (current !== epoch || signal.aborted) return
    if (sameTarget) {
      items.value = previousItems
      persistedCursor.value = previousCursor
      rawPreview.value = previousRawPreview
      switchHistory.value = previousSwitchHistory
      switchHistoryError.value = previousSwitchHistoryError
      rawSaveNotice.value = previousRawSaveNotice
    }
    state.value = 'error'
    error.value = cause instanceof Error ? cause.message : acResources ? 'AC/FIT-AP 资源历史读取失败' : '交换机历史读取失败'
  }
}

async function load(next=false, allAddresses=false) {
  if (persistedAcHistory.value) return loadPersistedHistory('AC_FIT_AP_RESOURCES', next, allAddresses)
  if (persistedLldpHistory.value) return loadPersistedHistory('SWITCH_LLDP', next, allAddresses)
  if (persistedPortHistory.value) return loadPersistedHistory('SWITCH_PORT_INVENTORY', next, allAddresses)
  const cursor=next?formalCursor.value:null
  if(next&&!cursor)return
  const previousItems = items.value
  const previousCursor = formalCursor.value
  const previousRawPreview = rawPreview.value
  const previousSwitchHistory = switchHistory.value
  const previousSwitchHistoryError = switchHistoryError.value
  const previousRawSaveNotice = rawSaveNotice.value
  reset(); formalCursor.value=cursor; const current=epoch
  state.value = 'loading'
  error.value = ''
  rawPreview.value = undefined
  try {
    const page = await getV2CollectionHistory(scope(), {
      ...(cursor?{afterObservedAtNs:cursor.observed_at_ns,afterTaskId:cursor.task_id}:{}), limit: 20,
    })
    if(current!==epoch)return
    const idText=(value:unknown):string|null=>typeof value==='number'&&Number.isSafeInteger(value)&&value>0?String(value):typeof value==='string'&&/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n?value:null
    if(page.evidence!=='COMMITTED_RAW_AND_CURRENT_INDEX'||String(page.site_id)!==scope().siteId||page.launch_id!==scope().launchId
      ||page.operation!==scope().operation||String(page.device_id??'')!==String(scope().deviceId??'')
      ||String(page.address_id??'')!==String(scope().addressId??'')||!Array.isArray(page.items)||page.items.length>20
      ||page.items.some(row=>row.operation!==scope().operation||String(row.site_id)!==scope().siteId
        ||String(row.device_id??'')!==String(scope().deviceId??'')||String(row.address_id??'')!==String(scope().addressId??'')
        ||(scope().role!==undefined&&row.role!==scope().role)
        ||!idText(row.task_id)||!idText(row.observed_at_ns))) throw new Error('统一采集历史范围或证据不一致。')
    let previous=cursor?BigInt(cursor.observed_at_ns):0n
    let previousTask=cursor?BigInt(cursor.task_id):0n
    for(const row of page.items){
      const observed=BigInt(row.observed_at_ns),task=BigInt(row.task_id)
      if(observed<previous||observed===previous&&task<=previousTask)throw new Error('统一采集历史分页顺序不一致。')
      previous=observed;previousTask=task
    }
    if(page.next_cursor!=null&&(!idText(page.next_cursor.observed_at_ns)||!idText(page.next_cursor.task_id))) throw new Error('统一采集历史游标不一致。')
    items.value = page.items
    formalCursor.value = page.next_cursor ?? null
    state.value = 'ready'
  } catch (cause) {
    if(current!==epoch)return
    if(previousItems.length || previousCursor !== null || previousRawPreview || previousSwitchHistory){
      items.value=previousItems
      formalCursor.value=previousCursor
      rawPreview.value=previousRawPreview
      switchHistory.value=previousSwitchHistory
      switchHistoryError.value=previousSwitchHistoryError
      rawSaveNotice.value=previousRawSaveNotice
    }
    state.value = 'error'
    error.value = cause instanceof Error ? cause.message : '统一采集历史读取失败'
  }
}

const nativeMrArchiveOperation = computed<NativeMrArchiveOperation|undefined>(() =>
  ['MR_MESH_LINK','MR_MESH_SWITCH_HISTORY','MR_CHANNEL_BUSY','MR_RADIO_STATISTICS'].includes(props.operation)
    ? props.operation as NativeMrArchiveOperation : undefined)
const nativeMrArchiveTarget = computed<MrHistoryTarget | undefined>(() => {
  const role = props.addressRole
  if (role !== 'PRIMARY' && role !== 'BACKUP') return
  const start = Date.parse(props.fixedWindow?.from ?? rangeStart.value)
  const end = Date.parse(props.fixedWindow?.before ?? rangeEnd.value)
  if (!Number.isFinite(start) || !Number.isFinite(end) || start >= end || end - start > 31 * 86400000) return
  return {
    siteId: String(props.siteId), launchId: props.launchId, deviceId: String(props.deviceId),
    addressId: String(props.addressId), role, from: new Date(start).toISOString(), before: new Date(end).toISOString(),
  }
})
const timeRangeStartLabel=computed(()=>nativeMrArchiveOperation.value?'MR 历史开始':props.operation==='FIT_AP_OPTICAL'?'历史窗口开始':'回传历史开始')
const timeRangeEndLabel=computed(()=>nativeMrArchiveOperation.value?'MR 历史结束':props.operation==='FIT_AP_OPTICAL'?'历史窗口结束':'回传历史结束')
async function loadNativeMrArchive(next=false) {
  const operation=nativeMrArchiveOperation.value, role=props.addressRole
  if(!operation||!role||!['PRIMARY','BACKUP'].includes(role))return
  const cursor=next?nativeMrArchiveCursor.value:null
  if(next&&!cursor)return
  const target = nativeMrArchiveTarget.value
  if(!target){
    state.value='error';error.value='请选择有效的 31 天以内 MR 历史时间范围。';return
  }
  const previousItems = items.value
  const previousCursor = nativeMrArchiveCursor.value
  const previousRawPreview = rawPreview.value
  const previousChannelBusyFacts = mrCommandFacts.value
  const previousChannelBusyError = mrCommandError.value
  reset();nativeMrArchiveMode.value=true;state.value='loading'
  const current=epoch,signal=(controller=new AbortController()).signal
  try{
    const page=await getNativeMrArchive(target,{after:cursor??undefined,signal,operation})
    if(current!==epoch||signal.aborted)return
    items.value=page.items.map(item=>({
      task_id:String(item.task_id),session_id:String(item.session_id),site_id:String(item.site_id),operation:item.operation as V2CollectionHistoryOperation,
      source_id:null,generation_id:null,device_id:String(item.device_id),address_id:String(item.address_id),role:item.role as 'PRIMARY'|'BACKUP',
      observed_at_ns:item.observed_at_ns,outcome:item.outcome,fact_count:item.fact_count,raw_receipt_sha256:item.raw_receipt_sha256,
      raw_file_id:null,receipt_file_id:null,raw_locator:item.raw_locator,
    }))
    nativeMrArchiveCursor.value=page.next_cursor
    state.value='ready'
  }catch(cause){
    if(current!==epoch||signal.aborted)return
    if(next){
      // A failed continuation must not erase the already verified page or
      // the Raw/Facts evidence opened from it. Keep the cursor so retrying
      // requests the same bounded page instead of skipping the gap.
      items.value=previousItems
      nativeMrArchiveCursor.value=previousCursor
      nativeMrArchiveMode.value=true
      rawPreview.value=previousRawPreview
      mrCommandFacts.value=previousChannelBusyFacts
      mrCommandError.value=previousChannelBusyError
    }
    state.value='error';error.value=cause instanceof Error?cause.message:'V2 MR 归档历史读取失败。'
  }
}

async function exportNativeMrArchive() {
  const operation=nativeMrArchiveOperation.value,role=props.addressRole
  if(!operation||!role||!['PRIMARY','BACKUP'].includes(role)||nativeMrArchiveExporting.value)return
  const target = nativeMrArchiveTarget.value
  if(!target){
    nativeMrArchiveExportNotice.value='请选择有效的 31 天以内 MR 历史时间范围。';return
  }
  const current=epoch
  nativeMrArchiveExporting.value=true;nativeMrArchiveExportNotice.value=''
  try{
    const result=await downloadBackendResource(nativeMrArchiveDownloadRequest(target,operation))
    if(current!==epoch)return
    nativeMrArchiveExportNotice.value=result.status==='saved'?'MR 历史 JSON 已保存。':result.status==='cancelled'?'已取消保存 MR 历史 JSON。':
      result.status==='started'?'浏览器已开始下载 MR 历史 JSON。':'MR 历史 JSON 保存未确认。'
  }catch(cause){
    if(current===epoch)nativeMrArchiveExportNotice.value=cause instanceof Error?cause.message:'MR 历史 JSON 导出失败。'
  }finally{
    nativeMrArchiveExporting.value=false
  }
}

onMounted(() => {
  if (props.autoLoad) void (props.fixedWindow ? loadNativeMrArchive() : load())
})

async function loadLocalOptical(next=false){
  if(props.operation!=='FIT_AP_OPTICAL')return
  const cursor=next?localOpticalCursor.value:null
  if(next&&!cursor)return
  const start=Date.parse(rangeStart.value),end=Date.parse(rangeEnd.value)
  if(!Number.isFinite(start)||!Number.isFinite(end)||start>=end||end-start>31*86400000){
    state.value='error';error.value='请选择有效的 31 天以内任务完成时间窗口。';return
  }
  const previousPage=localOpticalPage.value
  reset();localOptical.value=true;state.value='loading'
  const current=epoch,signal=(controller=new AbortController()).signal
  try{
    const result=await getLocalOpticalHistory({siteId:props.siteId,launchId:props.launchId,fitApId:props.deviceId,addressId:props.addressId},
      {fromNs:String(BigInt(start)*1000000n),beforeNs:String(BigInt(end)*1000000n),cursor:cursor??undefined},signal)
    if(current!==epoch||signal.aborted)return
    localOpticalPage.value=result;localOpticalCursor.value=result.next_cursor;state.value='ready'
  }catch(cause){
    if(current!==epoch||signal.aborted)return
    localOpticalPage.value=previousPage
    localOpticalCursor.value=previousPage?.next_cursor??null
    error.value=cause instanceof Error?cause.message:'本机光衰历史证据不可读取。';state.value='error'
  }
}
async function replayLocalOptical(item:LocalOpticalHistoryPage['items'][number]){
  if(!localOptical.value||!localOpticalPage.value?.items.includes(item)||props.operation!=='FIT_AP_OPTICAL'||
    item.ac_id == null || item.session_id == null || !validIntegerId(String(item.task_id))||
    !item.raw_receipt_sha256||!/^[a-f0-9]{64}$/.test(item.raw_receipt_sha256)||
    !['PRIMARY','BACKUP'].includes(item.role))return
  rawRequest?.abort()
  const request=rawRequest=new AbortController(),current=epoch
  const stillCurrent=()=>current===epoch&&rawRequest===request&&!request.signal.aborted&&localOpticalPage.value?.items.includes(item)
  replaying.value=String(item.task_id);rawPreview.value=undefined;error.value=''
  try{
    const payload = await getLocalOpticalHistoryRaw({
      siteId: props.siteId, launchId: props.launchId, fitApId: props.deviceId, addressId: props.addressId,
    }, {
      task_id: item.task_id, session_id: item.session_id, ac_id: item.ac_id, raw_receipt_sha256: item.raw_receipt_sha256,
    }, request.signal)
    if(!stillCurrent())return
    const previewText=decodeV2HistoryRawText(payload)
    rawPreview.value={taskId:String(item.task_id),bytes:payload.byteLength,text:previewText.slice(0,8192),truncated:previewText.length>8192}
  }catch(cause){
    if(stillCurrent())error.value=cause instanceof Error?cause.message:'FIT-AP Raw 历史证据读取失败'
  }finally{
    if(rawRequest===request){rawRequest=undefined;replaying.value=undefined}
  }
}
function formatOpticalHistoryTime(stamp:string){
  return new Date(Number(BigInt(stamp)/1000000n)).toLocaleString()+' · '+stamp+' ns'
}

async function loadImported(next=false) {
  if (!supportsImportedHistory.value) return
  const mesh = isMeshHistory.value
  const meshOperation=props.operation==='AC_MESH_LINK'?'AC_MESH_LINK':'MR_MESH_LINK'
  const addressRole=props.addressRole
  const selectedRole=addressRole==='PRIMARY'||addressRole==='BACKUP'?addressRole:undefined
  if(mesh&&!selectedRole){state.value='error';error.value='回传 Mesh-Link 历史需要当前管理地址角色。';return}
  const cursor=next ? importedCursor.value : null
  if(next&&!cursor)return
  const start=Date.parse(rangeStart.value),end=Date.parse(rangeEnd.value)
  if(!Number.isFinite(start)||!Number.isFinite(end)||start>=end||end-start>86400000) {
    state.value='error';error.value='请选择有效的 24 小时以内时间范围。';return
  }
  const previousPage=cursor ? { items:items.value, peerRows:peerRows.value } : null
  reset(true); imported.value=true; state.value='loading'
  const current=epoch,key=scope(),signal=(controller=new AbortController()).signal
  const lower=BigInt(start)*1000000n,upper=BigInt(end)*1000000n
  try {
    const range={afterObservedAtNs:cursor?.observed_at_ns??String(lower),beforeObservedAtNs:String(upper),afterTaskId:cursor?.task_id,signal}
    const page=mesh ? await getV2ImportedMrMeshHistory({...key,operation:meshOperation,role:selectedRole},range) : await getV2ImportedResourceHistory(key,{...range,sourceId:sourceChoice.value||undefined})
    if(current!==epoch||signal.aborted)return
    const pageRole=mesh&&'role' in page?page.role:undefined
    if(page.evidence!==(mesh?'MACHINE_RETURN_RECONCILED':'MACHINE_RESOURCE_RETURN_RECONCILED')||page.operation!==key.operation||String(page.site_id)!==key.siteId||page.launch_id!==key.launchId
        ||String(page.device_id)!==key.deviceId||String(page.address_id)!==key.addressId||!Array.isArray(page.items)||page.items.length>16
        ||mesh&&pageRole!==selectedRole
        ||page.items.some(row=>row.operation!==key.operation||String(row.site_id)!==key.siteId||String(row.device_id)!==key.deviceId||String(row.address_id)!==key.addressId
          ||row.outcome!=='OBSERVED'||!row.raw_locator?.startsWith('machine-transfer/')||!row.raw_receipt_sha256||!/^[0-9a-f]{64}$/.test(row.raw_receipt_sha256)
          ||mesh&&(row.role!==selectedRole||row.role!==pageRole)))
      throw new Error('回传记录范围或证据不一致。')
    let previousObserved=cursor?BigInt(cursor.observed_at_ns):lower
    let previousTask=cursor?BigInt(cursor.task_id):undefined
    for(const row of page.items){
      if(!/^[1-9][0-9]{0,18}$/.test(row.observed_at_ns)||BigInt(row.observed_at_ns)>9223372036854775807n
          ||!/^[1-9][0-9]{0,18}$/.test(row.task_id)||BigInt(row.task_id)>9223372036854775807n)throw new Error('回传记录时间或任务身份无效。')
      const observed=BigInt(row.observed_at_ns),task=BigInt(row.task_id)
      if(observed<lower||observed>=upper||previousTask!==undefined&&(observed<previousObserved||observed===previousObserved&&task<=previousTask))
        throw new Error('回传记录超出所选时间窗或分页顺序不一致。')
      previousObserved=observed;previousTask=task
    }
    const mark=page.next_cursor
    if(mark!==null&&(!/^[1-9][0-9]{0,18}$/.test(mark.task_id)||BigInt(mark.task_id)>9223372036854775807n
        ||!/^[1-9][0-9]{0,18}$/.test(mark.observed_at_ns)||BigInt(mark.observed_at_ns)>9223372036854775807n
        ||BigInt(mark.observed_at_ns)<lower||BigInt(mark.observed_at_ns)>=upper
        ||(cursor&&(BigInt(mark.observed_at_ns)<BigInt(cursor.observed_at_ns)||(mark.observed_at_ns===cursor.observed_at_ns&&BigInt(mark.task_id)<=BigInt(cursor.task_id))))))
      throw new Error('AC 回传分页游标不一致。')
    if('sources' in page) {
      if(!Array.isArray(page.sources)||page.sources.length>16||page.sources.some(source=>typeof source.name!=='string'||!source.name||source.name.length>255||!/^[1-9][0-9]{0,18}$/.test(source.source_id)))
        throw new Error('回传来源无效。')
      const sources=[...returnedSources.value]
      for(const source of page.sources) {
        const existing=sources.find(row=>row.source_id===source.source_id)
        if(existing&&existing.name!==source.name)throw new Error('回传来源变化，请重新打开。')
        if(!existing)sources.push(source)
      }
      if(page.items.some(row=>!Array.isArray(row.observations)||row.observations.length!==row.fact_count||
        !page.sources.some(source=>source.source_id===row.source_id&&source.name===row.source_name)||
        !/^[1-9][0-9]{0,18}$/.test(row.capture_at_ns)||
        (sourceChoice.value&&row.source_id!==sourceChoice.value)||
        !['COMMITTED_FACTS_NATIVE_RAW_REPARSED','COMMITTED_FACTS_RAW_UNREPARSED','ORIGINAL_RECEIPT_REPARSED_AND_TASK_INDEX'].includes(row.resource_evidence)))
        throw new Error('回传事实证据不一致。')
      returnedSources.value=sources
      peerRows.value=page.items
    }
    items.value=page.items;importedCursor.value=mark;state.value='ready'
  } catch(cause) {
    if(current!==epoch||signal.aborted)return
    error.value=cause instanceof Error?cause.message:'AC 回传历史不可读。'
    if(previousPage){
      items.value=previousPage.items;peerRows.value=previousPage.peerRows;importedCursor.value=cursor
    }
    state.value='error'
  }
}

function nativeOpticalRawBinding(item: HistoryItem) {
  const key = scope()
  const taskId = item.task_id, sessionId = item.session_id
  const receipt = item.raw_receipt_sha256
  const locator = /^fit_ap_optical\/session-([1-9][0-9]{0,18})\/[1-9][0-9]{0,18}\.raw$/.exec(item.raw_locator ?? '')
  const expectedState = item.outcome === 'OBSERVED' ? 'COMPLETED'
    : item.outcome === 'RAW_ONLY' || item.outcome === 'FAILED' || item.outcome === 'CANCELLED' ? item.outcome : undefined
  if (!expectedState || item.operation !== 'FIT_AP_OPTICAL' || String(item.site_id) !== key.siteId
    || String(item.device_id) !== key.deviceId || String(item.address_id) !== key.addressId
    || (item.role !== 'PRIMARY' && item.role !== 'BACKUP') || (props.addressRole && item.role !== props.addressRole)
    || typeof taskId !== 'string' || typeof sessionId !== 'string' || !validIntegerId(taskId) || !validIntegerId(sessionId)
    || !receipt || !/^[0-9a-f]{64}$/.test(receipt)
    || locator?.[1] !== sessionId
    || (item.outcome === 'OBSERVED'
      ? typeof item.fact_count !== 'number' || !Number.isSafeInteger(item.fact_count) || item.fact_count < 0
      : item.fact_count !== null)) return undefined
  return { key: { siteId: key.siteId, launchId: key.launchId }, taskId, sessionId, expectedState, receipt }
}

function acResourceRawState(outcome: string | null) {
  if (outcome === 'OBSERVED') return 'COMPLETED'
  if (outcome === 'RAW_ONLY' || outcome === 'FAILED' || outcome === 'CANCELLED') return outcome
}

function nativeAcResourceRawBinding(item: HistoryItem) {
  const key = scope()
  if (props.operation !== 'AC_FIT_AP_RESOURCES' || item.operation !== 'AC_FIT_AP_RESOURCES'
    || String(item.site_id) !== key.siteId || String(item.device_id) !== key.deviceId || String(item.address_id) !== key.addressId
    || (item.role !== 'PRIMARY' && item.role !== 'BACKUP') || (props.addressRole && item.role !== props.addressRole)
    || !validIntegerId(item.task_id) || !validIntegerId(item.session_id)
    || !item.raw_receipt_sha256 || !/^[a-f0-9]{64}$/.test(item.raw_receipt_sha256)) return undefined
  const expectedState = acResourceRawState(item.outcome)
  if (!expectedState || (item.outcome === 'OBSERVED'
    ? typeof item.fact_count !== 'number' || !Number.isSafeInteger(item.fact_count) || item.fact_count < 0
    : item.fact_count !== null)) return undefined
  return { key: { siteId: key.siteId, launchId: key.launchId }, taskId: item.task_id,
    sessionId: item.session_id, expectedState, receipt: item.raw_receipt_sha256 }
}

async function matchesNativeTaskHistoryStatus(
  item: HistoryItem,
  binding: NonNullable<ReturnType<typeof nativeOpticalRawBinding> | ReturnType<typeof nativeAcResourceRawBinding>>,
  signal: AbortSignal,
) {
  const { key, taskId, sessionId, expectedState } = binding
  const status = await getV2CollectionTaskStatus(key, taskId, signal)
  return !!status && status.site_id === key.siteId && status.launch_id === key.launchId && status.operation === item.operation
    && status.task_id === taskId && status.session_id === sessionId
    && status.state === expectedState && status.outcome === item.outcome && status.fact_count === item.fact_count
}

function nativeMrArchiveRawBinding(item:HistoryItem):NativeMrArchiveRawTarget|undefined {
  const role=props.addressRole
  if(!nativeMrArchiveMode.value||!nativeMrArchiveOperation.value||!role||!['PRIMARY','BACKUP'].includes(role)||
    item.operation!==nativeMrArchiveOperation.value||String(item.site_id)!==String(props.siteId)||
    String(item.device_id)!==String(props.deviceId)||String(item.address_id)!==String(props.addressId)||item.role!==role||
    !validIntegerId(item.task_id)||!validIntegerId(item.session_id)||!item.raw_receipt_sha256||!/^[a-f0-9]{64}$/.test(item.raw_receipt_sha256))return undefined
  return {siteId:String(props.siteId),launchId:props.launchId,deviceId:String(props.deviceId),addressId:String(props.addressId),
    role:role as 'PRIMARY'|'BACKUP',operation:nativeMrArchiveOperation.value,taskId:item.task_id,sessionId:item.session_id,
    receiptSha256:item.raw_receipt_sha256}
}

function persistedSwitchRawBinding(item: HistoryItem) {
  const row = item.persistedRow
  if (!showingPersistedSwitchHistory.value || !row?.raw_receipt_sha256 || !row.address_id || !row.role) return
  return {
    key: { siteId: String(props.siteId), launchId: props.launchId },
    taskId: String(row.task_id), sessionId: String(row.session_id), receipt: row.raw_receipt_sha256,
  }
}

function persistedRawBinding(item: HistoryItem) {
  if (!showingPersistedAcHistory.value) return persistedSwitchRawBinding(item)
  const binding = nativeAcResourceRawBinding(item)
  if (binding && selectedHistoryAddress.value && item.persistedRow?.state === binding.expectedState) return binding
}

async function replay(item: HistoryItem) {
  if(!items.value.includes(item))return
  const current=epoch; const peer=imported.value
  const optical = nativeOpticalHistory.value
  const binding = optical ? nativeOpticalRawBinding(item) : undefined
  if (optical && !binding) return
  const nativeMrBinding=nativeMrArchiveRawBinding(item)
  if(nativeMrArchiveMode.value&&!nativeMrBinding)return
  const persistedBinding = persistedRawBinding(item)
  if (showingPersistedHistory.value && !persistedBinding) return
  if ((props.operation === 'SWITCH_LLDP' || props.operation === 'SWITCH_PORT_INVENTORY')
      && switchHistoryLoading.value !== item.task_id && String(switchHistory.value?.task_id) !== item.task_id) clearSwitchHistory()
  rawRequest?.abort()
  const request=rawRequest=new AbortController()
  const stillCurrent=()=>current===epoch&&rawRequest===request&&!request.signal.aborted&&items.value.includes(item)
  replaying.value = item.task_id
  rawPreview.value = undefined
  error.value = ''
  try {
    const key = { siteId: String(props.siteId), launchId: props.launchId }
    let payload: Uint8Array
    if (persistedBinding) {
      payload = await getV2PersistedTaskRawEvidence(persistedBinding.key, persistedBinding.taskId, persistedBinding.sessionId, persistedBinding.receipt, request.signal)
    } else if(nativeMrBinding) {
      payload=await getNativeMrArchiveRawEvidence(nativeMrBinding,request.signal)
    } else if (binding) {
      const matches = await matchesNativeTaskHistoryStatus(item, binding, request.signal)
      if (!stillCurrent()) return
      if (!matches) throw new Error(fitApOpticalHistoryLabel('taskMismatch'))
      payload = await getV2CollectionHistoryRawEvidence(key, binding.taskId, binding.receipt, request.signal)
    } else {
      if (!item.raw_receipt_sha256) throw new Error('未登记 Raw 收据摘要，不读取该证据。')
      payload = await getV2CollectionHistoryRawEvidence(key, item.task_id, item.raw_receipt_sha256, request.signal,
        peer ? { deviceId: String(props.deviceId), addressId: String(props.addressId), operation: props.operation } : undefined)
    }
    if(!stillCurrent())return
    const previewText = decodeV2HistoryRawText(payload)
    rawPreview.value = {
      taskId: item.task_id, sessionId: persistedBinding?.sessionId ?? binding?.sessionId ?? nativeMrBinding?.sessionId, bytes: payload.byteLength,
      text: previewText.slice(0, 8192), truncated: previewText.length > 8192,
    }
  } catch (cause) {
    if(!stillCurrent())return
    error.value = cause instanceof Error ? cause.message : 'Raw 历史证据读取失败'
  } finally {
    if(rawRequest===request){rawRequest=undefined;replaying.value=undefined}
  }
}

async function saveRaw(item: HistoryItem) {
  const current=epoch
  if(imported.value||!items.value.includes(item)||!item.raw_receipt_sha256||rawSaving.value)return
  const opticalBinding = nativeOpticalHistory.value ? nativeOpticalRawBinding(item) : undefined
  if (nativeOpticalHistory.value && !opticalBinding) return
  const finiteAcResources = props.operation === 'AC_FIT_AP_RESOURCES' && !showingPersistedAcHistory.value
  const finiteAcBinding = finiteAcResources ? nativeAcResourceRawBinding(item) : undefined
  if (finiteAcResources && !finiteAcBinding) return
  const exactTaskBinding = opticalBinding ?? finiteAcBinding
  const nativeMrBinding=nativeMrArchiveRawBinding(item)
  if(nativeMrArchiveMode.value&&!nativeMrBinding)return
  const persistedBinding = persistedRawBinding(item)
  if (showingPersistedHistory.value && !persistedBinding) return
  const downloadBinding = persistedBinding ?? exactTaskBinding
  rawSaving.value=item.task_id; rawSaveNotice.value=''; error.value=''
  try {
    if (exactTaskBinding) {
      const check = opticalRawSaveCheck = new AbortController()
      const matches = await matchesNativeTaskHistoryStatus(item, exactTaskBinding, check.signal)
      if (current !== epoch || check.signal.aborted || !items.value.includes(item)) return
      opticalRawSaveCheck = undefined
      if (!matches) throw new Error(opticalBinding ? fitApOpticalHistoryLabel('taskMismatch')
        : '任务回读与该条 AC/FIT-AP 历史不一致，未保存 Raw。')
    }
    const result=await downloadBackendResource(nativeMrBinding?nativeMrArchiveRawDownloadRequest(nativeMrBinding):{
      apiPath: downloadBinding ? '/api/v2/integer/tasks/history/' + downloadBinding.taskId + '/raw'
        : '/api/v2/integer/collection-history/' + encodeURIComponent(item.task_id) + '/raw',
      query: downloadBinding ? {
        site_id: downloadBinding.key.siteId, requested_launch_id: downloadBinding.key.launchId,
        session_id: downloadBinding.sessionId, receipt_sha256: downloadBinding.receipt,
      } : {site_id:String(props.siteId),requested_launch_id:props.launchId},
      suggestedName:'netconsole-v2-task-'+item.task_id+'.raw',
      filters:[{name:'V2 Raw 文件',extensions:['raw']}],
    })
    if(current!==epoch)return
    if(result.status==='saved')rawSaveNotice.value='Raw 已保存。'
    else if(result.status==='started')rawSaveNotice.value='浏览器已开始下载。'
    else if(result.status==='failed')error.value=result.error||'Raw 保存失败，可重试。'
  } catch(cause) {
    if(current===epoch)error.value=cause instanceof Error?cause.message:'Raw 保存失败，可重试。'
  } finally {
    if(current===epoch){opticalRawSaveCheck=undefined;rawSaving.value=undefined}
  }
}

function persistedSwitchRow(item: HistoryItem): PersistedTaskRow {
  if (item.persistedRow) return item.persistedRow
  if ((item.operation !== 'SWITCH_LLDP' && item.operation !== 'SWITCH_PORT_INVENTORY') || item.role === null || item.device_id === null || item.address_id === null
      || item.outcome !== 'OBSERVED' || !item.raw_receipt_sha256) throw new Error('交换机历史任务未核实')
  return {
    task_id: item.task_id, session_id: item.session_id, operation: item.operation, state: 'COMPLETED',
    source_id: item.source_id, generation_id: item.generation_id,
    device_id: item.device_id, address_id: item.address_id, role: item.role, device_name: null, current_address: null,
    admitted_at_ns: null, completed_at_ns: item.observed_at_ns, outcome: 'OBSERVED', fact_count: item.fact_count,
    raw_receipt_sha256: item.raw_receipt_sha256, quick_ping_fact_evidence: null, first_probe_received_at: null, last_probe_received_at: null,
  }
}

function formatSwitchHistoryOpticalPower(value?: string | null): string {
  const numeric = value?.trim().match(/^([-+]?(?:\d+(?:\.\d*)?|\.\d+))(?:\s*dBm)?$/i)?.[1]
  return numeric !== undefined && Number.isFinite(Number(numeric)) ? numeric : '未报告'
}

async function openSwitchHistory(item: HistoryItem) {
  if ((props.operation !== 'SWITCH_LLDP' && props.operation !== 'SWITCH_PORT_INVENTORY') || state.value === 'loading' || !items.value.includes(item)) return
  if (showingPersistedSwitchHistory.value && !persistedSwitchRawBinding(item)) return
  if (replaying.value !== item.task_id && rawPreview.value?.taskId !== item.task_id) {
    rawRequest?.abort()
    rawRequest = undefined
    rawPreview.value = undefined
    replaying.value = undefined
  }
  const current = epoch
  clearSwitchHistory()
  const request = switchHistoryRequest = new AbortController()
  const stillCurrent = () => current === epoch && switchHistoryRequest === request && !request.signal.aborted && items.value.includes(item)
  switchHistoryLoading.value = item.task_id
  try {
    const result = await readExactSwitchHistory({ siteId: String(props.siteId), launchId: props.launchId }, persistedSwitchRow(item), request.signal)
    if (stillCurrent()) switchHistory.value = result
  } catch (cause) {
    if (stillCurrent()) switchHistoryError.value = cause instanceof Error ? cause.message : '所选任务的交换机历史 Facts 无法核实。'
  } finally {
    if (switchHistoryRequest === request) {
      switchHistoryRequest = undefined
      switchHistoryLoading.value = undefined
    }
  }
}

async function saveSwitchHistory() {
  const history = switchHistory.value
  if (!history || state.value === 'loading' || switchHistorySaving.value) return
  const current = epoch
  const stillCurrent = () => current === epoch && switchHistory.value === history
  const endpoint = history.evidence === 'NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS' ? 'switch-lldp-neighbors' : 'switch-port-facts'
  switchHistorySaving.value = true
  switchHistorySaveNotice.value = ''
  switchHistoryError.value = ''
  try {
    const result = await downloadBackendResource({
      apiPath: '/api/v2/integer/tasks/history/' + history.task_id + '/' + endpoint,
      query: {
        site_id: history.site_id, requested_launch_id: history.launch_id,
        session_id: String(history.session_id), receipt_sha256: history.receipt_sha256,
      },
      suggestedName: 'NetConsole-V2-' + endpoint + '-' + history.task_id + '.json',
      filters: [{ name: 'JSON 文件', extensions: ['json'] }],
    })
    if (!stillCurrent()) return
    if (result.status === 'saved') switchHistorySaveNotice.value = '交换机历史 JSON 已保存。'
    else if (result.status === 'started') switchHistorySaveNotice.value = '已请求下载交换机历史 JSON。'
    else if (result.status === 'failed') switchHistoryError.value = result.error || '交换机历史 JSON 保存失败。'
  } catch {
    if (stillCurrent()) switchHistoryError.value = '交换机历史 JSON 保存失败。'
  } finally {
    switchHistorySaving.value = false
  }
}
</script>

<template>
  <section class="collection-history" :aria-label="`${operation} 统一采集历史`">
    <h4>{{ persistedPortHistory ? '交换机端口历史' : persistedLldpHistory ? '交换机 LLDP 历史' : '统一采集历史' }}</h4>
    <template v-if="persistedPortHistory">
      <button v-if="selectedHistoryAddress" data-testid="switch-port-history-selected" type="button"
        :aria-pressed="persistedTarget?.addressId !== undefined" :disabled="state === 'loading'" @click="load()">读取所选地址历史</button>
      <button v-if="allowAllSwitchAddresses" data-testid="switch-port-history-all" type="button" :disabled="state === 'loading'"
        :aria-pressed="persistedTarget !== undefined && persistedTarget.addressId === undefined" @click="load(false, true)">读取全部地址历史</button>
      <button v-if="persistedCursor !== null" data-testid="switch-port-history-next" type="button"
        :disabled="state === 'loading'" @click="load(true)">下一页</button>
      <p v-if="state === 'loading'" role="status">读取中…</p>
    </template>
    <button v-else-if="!fixedWindow && ((!persistedAcHistory && !persistedLldpHistory) || selectedHistoryAddress)" type="button"
      :aria-pressed="persistedLldpHistory ? persistedTarget?.addressId !== undefined : undefined"
      :disabled="state === 'loading'" @click="load()">
      {{ state === 'loading' ? '读取中…' : '读取 Tasks / History' }}
    </button>
    <button v-if="persistedLldpHistory && allowAllSwitchAddresses" data-testid="switch-lldp-history-all" type="button" :disabled="state === 'loading'"
      :aria-pressed="persistedTarget !== undefined && persistedTarget.addressId === undefined" @click="load(false, true)">读取全部地址 LLDP 历史</button>
    <div v-if="!lockSwitchAddress && ((!persistedPortHistory && !persistedLldpHistory) || selectedHistoryAddress)" class="peer-history-controls">
      <p v-if="fixedWindow">归档接收时间 {{fixedWindow.from}} 至 {{fixedWindow.before}}（不含结束）</p>
      <template v-else>
        <label>{{ timeRangeStartLabel }} <input v-model="rangeStart" type="datetime-local" aria-label="回传历史开始" /></label>
        <label>{{ timeRangeEndLabel }} <input v-model="rangeEnd" type="datetime-local" aria-label="回传历史结束" /></label>
      </template>
      <label v-if="operation !== 'AC_MESH_LINK' && returnedSources.length">回传来源（本窗口已核对来源）
        <select v-model="sourceChoice" @change="loadImported()" :disabled="state === 'loading'"><option value="">全部来源</option>
          <option v-for="source in returnedSources" :key="source.source_id" :value="source.source_id">{{ source.name }}</option>
        </select>
      </label>
      <template v-if="isMeshHistory && addressRole">
        <button type="button" :data-testid="operation === 'AC_MESH_LINK' ? 'ac-complete-local-history' : 'mr-complete-local-history'" :disabled="!meshTarget" @click="openMeshMode('local')">本机选定接收时间窗观测</button>
        <button type="button" :data-testid="operation === 'AC_MESH_LINK' ? 'ac-complete-peer-history' : 'mr-complete-peer-history'" :disabled="!meshTarget" @click="openMeshMode('peer')">回传选定接收时间窗观测</button>
      </template>
      <button v-if="operation==='FIT_AP_OPTICAL'" type="button" :disabled="state==='loading'" data-testid="local-optical-history" @click="loadLocalOptical()">查看本机光衰历史</button>
      <button v-if="operation==='FIT_AP_OPTICAL'" type="button" :disabled="state==='loading' || exporting || !addressRole" data-testid="export-optical-history" @click="exportOpticalHistory()">{{ exporting ? '导出中…' : '导出光衰历史 JSON' }}</button>
      <button v-if="nativeMrArchiveOperation && addressRole" type="button" data-testid="native-mr-archive-history" :disabled="state==='loading'" @click="loadNativeMrArchive()">{{fixedWindow ? `读取当前范围 ${operationLabel} 历史` : '读取 31 天 MR 历史'}}</button>
      <button v-if="nativeMrArchiveOperation && addressRole" type="button" data-testid="native-mr-archive-export" :disabled="nativeMrArchiveExporting" @click="exportNativeMrArchive()">{{nativeMrArchiveExporting?'导出中…':'导出 MR 历史 JSON'}}</button>
      <button v-if="nativeMrArchiveMode && nativeMrArchiveCursor" type="button" data-testid="native-mr-archive-next" :disabled="state==='loading'" @click="loadNativeMrArchive(true)">下一页 MR 历史</button>
      <button v-if="localOptical&&localOpticalCursor" type="button" :disabled="state==='loading'" data-testid="local-optical-next" @click="loadLocalOptical(true)">下一页本机光衰</button>
      <button v-if="!fixedWindow && supportsImportedHistory" type="button" :data-testid="operation === 'AC_MESH_LINK' ? 'imported-ac-mesh-history' : operation === 'MR_MESH_LINK' ? 'imported-mr-mesh-history' : 'imported-resource-history'" :disabled="state === 'loading' || !importedMeshRoleReady" @click="loadImported()">读取其他电脑回传历史</button>
      <p v-if="imported && state === 'ready'">已核对回传原始命令回显及事实；每页检查 16 个历史任务，未枚举后续页不得当作完整范围。</p>
      <button v-if="imported && importedCursor" type="button" data-testid="collection-history-imported-next" @click="loadImported(true)">下一页</button>
      <p v-if="exportNotice" role="status">{{ exportNotice }}</p>
      <p v-if="nativeMrArchiveExportNotice" data-testid="native-mr-archive-export-status" role="status">{{ nativeMrArchiveExportNotice }}</p>
    </div>
    <button v-if="!imported && ((persistedAcHistory || persistedLldpHistory) ? persistedCursor !== null : formalCursor)" type="button"
      data-testid="collection-history-next" :disabled="state === 'loading'" @click="load(true)">下一页</button>
    <GroundNativeMrHistory v-if="meshMode && meshTarget" :key="meshMode" :target="meshTarget" :focused="null" :ac="operation === 'AC_MESH_LINK'" :peer="meshMode==='peer'" />
    <p v-if="state === 'error' || error" role="alert">{{ error }}</p>
    <p v-if="rawSaveNotice" role="status">{{ rawSaveNotice }}</p>
    <p v-if="state === 'ready' && !localOptical && !items.length" role="status">{{ showingPersistedHistory ? (persistedCursor !== null ? '本页无匹配任务，可继续下一页。' : '本页暂无匹配的历史任务。') : imported ? '本页暂无匹配来源的已核对回传任务。' : '暂无已索引的历史任务。' }}</p>
    <table v-if="items.length">
      <thead><tr><th>语义</th><th>Task</th><th>Session</th><th v-if="showingPersistedHistory">采集时地址 ID / 角色</th><th>结果</th><th>Facts</th><th>Raw receipt SHA-256</th><th>{{ showingPersistedHistory ? '结束时间' : '观测时间' }}</th><th>证据</th></tr></thead>
      <tbody>
        <tr v-for="item in items" :key="showingPersistedHistory ? item.session_id : item.task_id">
          <td>{{ operationLabel }}</td><td>{{ item.task_id }}</td><td>{{ item.session_id }}</td>
          <td v-if="showingPersistedHistory" :data-testid="persistedPortHistory ? 'switch-port-history-captured-target' : persistedLldpHistory ? 'switch-lldp-history-captured-target' : undefined">{{ item.address_id ?? '—' }} · {{ item.role === 'PRIMARY' ? '主用' : item.role === 'BACKUP' ? '备用' : '—' }}</td>
          <td><NcStatusTag :status="item.outcome ?? item.persistedRow?.state" /></td><td>{{ item.fact_count ?? '—' }}</td><td>{{ item.raw_receipt_sha256 ?? '—' }}</td><td>{{ item.observed_at_ns || '—' }}</td>
          <td>
            <span v-if="nativeOpticalHistory && !nativeOpticalRawBinding(item)">{{ fitApOpticalHistoryLabel('noRaw') }}</span>
            <button v-else type="button" :disabled="replaying === item.task_id || !item.raw_receipt_sha256 || (showingPersistedHistory && !persistedRawBinding(item))" @click="replay(item)">{{ replaying === item.task_id ? '读取中…' : '回放 Raw' }}</button>
            <button v-if="!imported && item.raw_receipt_sha256 && (!nativeOpticalHistory || nativeOpticalRawBinding(item)) && (!showingPersistedHistory || persistedRawBinding(item))" type="button" :disabled="rawSaving !== undefined" @click="saveRaw(item)">{{ rawSaving === item.task_id ? '保存中…' : '保存 Raw' }}</button>
            <button v-if="(operation==='SWITCH_LLDP' || operation==='SWITCH_PORT_INVENTORY') && item.outcome==='OBSERVED' && item.raw_receipt_sha256 && item.role && item.device_id && item.address_id && (!item.persistedRow || item.persistedRow.state === 'COMPLETED')" type="button" :data-testid="operation==='SWITCH_LLDP' ? 'collection-history-switch-lldp' : 'collection-history-switch-port-facts'" :disabled="showingPersistedSwitchHistory ? switchHistoryLoading === item.task_id : !!switchHistoryLoading" @click="openSwitchHistory(item)">{{ switchHistoryLoading===item.task_id?'读取中…':operation==='SWITCH_LLDP'?'查看 LLDP 邻居':'查看端口 Facts' }}</button>
            <button v-if="nativeMrArchiveMode && (operation==='MR_CHANNEL_BUSY' || operation==='MR_RADIO_STATISTICS') && item.outcome==='OBSERVED' && item.fact_count" type="button" :data-testid="'native-'+operation.toLowerCase().replaceAll('_','-')+'-facts-'+item.task_id" :disabled="!!mrCommandLoading" @click="openMrCommandFacts(item)">{{mrCommandLoading===item.task_id?'读取中…':operation==='MR_CHANNEL_BUSY'?'查看 Channel Busy Facts':'查看射频计数'}}</button>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-if="switchHistoryError" role="alert">{{ switchHistoryError }}</p>
    <template v-if="switchHistory">
      <button type="button" data-testid="save-switch-history-json" :disabled="switchHistorySaving || state === 'loading'"
        @click="saveSwitchHistory">{{ switchHistorySaving ? '保存中…' : '保存所选任务 JSON' }}</button>
      <p v-if="switchHistorySaveNotice" role="status">{{ switchHistorySaveNotice }}</p>
    </template>
    <p v-if="mrCommandError" role="alert">{{ mrCommandError }}</p>
    <section v-if="mrCommandFacts?.operation==='MR_CHANNEL_BUSY'" aria-label="MR Channel Busy 历史事实" data-testid="native-mr-channel-busy-facts">
      <h5>MR Channel Busy Facts · Task {{mrCommandFacts.taskId}}</h5>
      <table><thead><tr><th>Radio</th><th>设备时间</th><th>控制忙度</th><th>发送忙度</th><th>接收忙度</th><th>扩展忙度</th><th>控制信道</th><th>频段</th><th>带宽 MHz</th><th>采样间隔 s</th></tr></thead>
        <tbody><tr v-for="row in mrCommandFacts.observations" :key="row.ordinal"><td>{{row.radio}}</td><td>{{row.device_time}}</td><td>{{row.ctl_busy ?? '未报告'}}</td><td>{{row.tx_busy ?? '未报告'}}</td><td>{{row.rx_busy ?? '未报告'}}</td><td>{{row.ext_busy ?? '未报告'}}</td><td>{{row.ctl_channel}}</td><td>{{row.channel_band}}</td><td>{{row.bandwidth_mhz}}</td><td>{{row.record_interval_seconds}}</td></tr></tbody></table>
    </section>
    <section v-if="mrCommandFacts?.operation==='MR_RADIO_STATISTICS'" aria-label="MR 射频计数" data-testid="native-mr-radio-statistics-facts">
      <h5>MR 射频计数 · Task {{ mrCommandFacts.taskId }}</h5>
      <table>
        <thead><tr><th>Radio</th><th>回显行号</th><th>计数器</th><th>分量</th><th>数值</th><th>单位</th></tr></thead>
        <tbody><tr v-for="row in mrCommandFacts.observations" :key="row.ordinal">
          <td>{{ row.radio }}</td><td>{{ row.raw_line_number }}</td><td>{{ row.counter }}</td>
          <td>{{ row.component ?? '—' }}</td><td>{{ row.value }}</td><td>{{ row.unit === 'bytes' ? '字节' : '帧' }}</td>
        </tr></tbody>
      </table>
    </section>
    <section v-if="switchHistory && operation==='SWITCH_LLDP'" aria-label="交换机 LLDP 邻居事实" data-testid="collection-history-switch-lldp-facts">
      <h5>LLDP 邻居 · {{ switchHistory.captured_address }} · {{ switchHistory.vendor }} · {{ switchHistory.observed_at_ns }}</h5>
      <p v-if="!switchHistory.items.length" role="status">原始回显核实为零条 LLDP 邻居。</p>
      <table v-else><thead><tr><th>本端接口</th><th>邻居设备</th><th>邻居接口</th><th>邻居 MAC</th><th>邻居 IP</th></tr></thead>
        <tbody><tr v-for="(neighbor,index) in switchHistory.items" :key="index"><td>{{ neighbor.local_interface }}</td><td>{{ neighbor.neighbor_sysname ?? '未报告' }}</td><td>{{ neighbor.neighbor_interface ?? '未报告' }}</td><td>{{ neighbor.neighbor_mac ?? '未报告' }}</td><td>{{ neighbor.neighbor_ip ?? '未报告' }}</td></tr></tbody></table>
    </section>
    <section v-if="switchHistory && operation==='SWITCH_PORT_INVENTORY'" aria-label="交换机端口事实" data-testid="collection-history-switch-port-facts-panel">
      <h5>交换机端口 Facts · {{ switchHistory.captured_address }} · {{ switchHistory.vendor }} · {{ switchHistory.observed_at_ns }}</h5>
      <p v-if="showingPersistedSwitchHistory">Task {{ switchHistory.task_id }} · Session {{ switchHistory.session_id }} · 地址 {{ switchHistory.address_id }} · {{ switchHistory.role === 'PRIMARY' ? '主用' : '备用' }}</p>
      <p v-if="!switchHistory.items.length" role="status">原始回显核实为零条交换机端口记录。</p>
      <table v-else>
        <thead><tr><th>接口</th><th>状态</th><th>速率</th><th>双工</th><th>收光 (dBm)</th><th>发光 (dBm)</th><th>邻居设备</th><th>邻居接口</th></tr></thead>
        <tbody>
          <tr v-for="(port,index) in switchHistory.items" :key="index">
            <td>{{ port.interface_name }}</td><td>{{ port.status ?? '未报告' }}</td><td>{{ port.speed ?? '未报告' }}</td><td>{{ port.duplex ?? '未报告' }}</td>
            <td>{{ formatSwitchHistoryOpticalPower(port.rx_power) }}</td><td>{{ formatSwitchHistoryOpticalPower(port.tx_power) }}</td>
            <td>{{ port.neighbor_sysname ?? '未报告' }}</td><td>{{ port.neighbor_interface ?? '未报告' }}</td>
          </tr>
        </tbody>
      </table>
    </section>
    <section v-if="localOptical&&localOpticalPage" aria-label="本机光衰历史">
      <p>已核查 {{ localOpticalPage.scanned_count }} 个任务索引，返回 {{ localOpticalPage.items.length }} 条经原始回显核实的本机光衰观测。</p>
      <p v-if="!localOpticalPage.items.length">本页没有已核实的本机光衰观测。</p>
      <table v-else>
        <thead><tr><th>管理地址</th><th>采集时 AC ID</th><th>观测时间（原始回显）</th><th>接口</th><th>收光 dBm</th><th>发光 dBm</th><th>模块 / 光状态</th><th>观测区间</th><th>证据</th></tr></thead>
        <tbody v-for="item in localOpticalPage.items" :key="item.task_id">
          <tr v-for="row in item.observations" :key="row.interface">
            <td>{{ item.address }} · {{ item.role==='PRIMARY'?'主用':'备用' }}</td>
            <td>{{ item.ac_id ?? '未报告' }}</td>
            <td :title="'任务完成：'+formatOpticalHistoryTime(item.completed_at_ns)">{{ formatOpticalHistoryTime(item.captured_at_ns) }}</td>
            <td>{{ row.interface }}</td><td>{{ row.rx_dbm??'未报告' }}</td><td>{{ row.tx_dbm??'未报告' }}</td>
            <td>{{ row.module_status ?? 'unknown' }} / {{ row.optical_status ?? 'unknown' }}</td>
            <td v-if="row === item.observations[0]" :rowspan="item.observations.length">
              <template v-if="item.observation_location?.status === 'LOCATED'">
                区间 {{ item.observation_location.segment_id }} · 站点 {{ item.observation_location.from_station_id }} → {{ item.observation_location.to_station_id }}
              </template>
              <template v-else>{{ item.observation_location?.status === 'AMBIGUOUS' ? '多个有效区间' : '未知' }}</template>
            </td>
            <td><button v-if="row===item.observations[0] && item.ac_id != null && item.session_id != null" type="button" :data-testid="'local-optical-raw-'+item.task_id" :disabled="replaying===String(item.task_id)" @click="replayLocalOptical(item)">{{ replaying===String(item.task_id)?'读取中…':'回放 Raw' }}</button></td>
          </tr>
        </tbody>
      </table>
    </section>
    <details v-for="row in peerRows" :key="`peer-${row.task_id}`">
      <summary>{{ row.source_name }} · {{ row.resource_evidence === 'COMMITTED_FACTS_NATIVE_RAW_REPARSED' ? '已提交业务事实（原始回显重新解析一致）' : row.resource_evidence === 'COMMITTED_FACTS_RAW_UNREPARSED' ? '已提交历史事实（旧 V2 原始格式不可重新解析）' : '原始回显重新解析（非历史事实表）' }} · {{ new Date(Number(BigInt(row.capture_at_ns)/1000000n)).toLocaleString() }}</summary>
      <p v-if="!row.observations.length">原始回显确认零条观察。</p>
      <dl v-for="(observation,index) in row.observations" :key="index">
        <template v-for="(value,field) in observation" :key="field"><dt>{{ displayField(field) }}</dt><dd>{{ value === true ? '是' : value === false ? '否' : value ?? '未报告' }}</dd></template>
      </dl>
    </details>
    <p v-if="state === 'ready' && error" role="alert">{{ error }}</p>
    <pre v-if="rawPreview" data-testid="collection-history-raw">Task {{ rawPreview.taskId }}<template v-if="rawPreview.sessionId"> · Session {{ rawPreview.sessionId }}</template> · {{ rawPreview.bytes }} bytes{{ rawPreview.truncated ? ' · 仅显示前 8192 bytes' : '' }}
{{ rawPreview.text }}</pre>
  </section>
</template>

<style scoped>
.collection-history { display: grid; gap: 8px; margin-top: 12px; }
.collection-history h4 { margin: 0; }
.collection-history table { width: 100%; border-collapse: collapse; }
.collection-history th, .collection-history td { padding: 6px; border-bottom: 1px solid var(--el-border-color); text-align: left; }
.collection-history pre { max-height: 220px; overflow: auto; padding: 8px; white-space: pre-wrap; background: var(--el-fill-color-light); }
</style>
