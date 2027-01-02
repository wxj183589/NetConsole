<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { apiRequest } from '../../api/client'
import { t } from '../../i18n/runtime'
import { getRuntimeConfig, getPlatformRuntimeStatus, getPlatformAdapter, downloadBackendResource } from '../../platform/runtime'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { getIntegerCatalogDevice, listIntegerCatalogDevices, validIntegerId, type IntegerCatalogDevice, type IntegerCatalogDeviceDetail, type IntegerWireId } from '../../api/v2IntegerCatalog'
import { getIntegerSyslogHistory, getIntegerSyslogHistoryScope } from '../../api/v2IntegerSyslog'
import { wmeshEventDownloadRequest } from '../../api/v2WmeshEventExport'
import { getEnrolledSyslogHistory, type CopySyslogCursor } from '../../api/v2CopySyslogHistory'
import { getV2ImportedMrMeshHistory, getV2CollectionHistoryRawEvidence } from '../../api/v2CollectionHistory'
import { getNativeMeshExactResult, getNativeMrArchive, getNativeMrArchiveRaw, meshExactRawDownloadRequest, type ExactMeshResultTarget, type MrArchiveRow, type MrCommand } from '../../api/v2NativeMrHistory'
import { decodeV2HistoryRawText } from '../../api/v2HistoryRawText'
import { approvedWmeshScope, isWireId, isWmeshLinkQuery, nativeWmeshEvidenceCsv, nativeWmeshMac, selectNativeWmeshHistory, filterNativeWmeshRows, type NativeWmeshRow, validWmeshWindow, wmeshReceivedTime, wmeshReceivedUtc, type NativeWmeshBinding, type NativeWmeshEventType, type NativeWmeshMacField } from './nativeWmeshHistory'
import { canRequestV2NativeCollection, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import V2SyslogRadioEventCell from '../devices/V2SyslogRadioEventCell.vue'
import GroundNativeMrHistory from '../../components/ground-unattended/GroundNativeMrHistory.vue'
import GroundNativeMrRssi from '../../components/ground-unattended/GroundNativeMrRssi.vue'
import NativeApConnectionEvidence from './NativeApConnectionEvidence.vue'
import MrReportedSwitchHistory from './MrReportedSwitchHistory.vue'
import V2CollectionHistoryPanel from '../devices/V2CollectionHistoryPanel.vue'

interface WmeshSwitch {
  id: number; event_type: 'MESH_ACTIVELINK_SWITCH'; device_uuid: string
  run_id: string; train_id: string; mr_role: string; section: string
  receive_time: string; device_time: string; event_time: string; event_time_source: string
  previous_peer_mac: string; peer_mac: string; data_quality: string
  raw_file_id: string | null; raw_line_number: number | null
  direction_status: 'reported' | 'undetermined'; evidence_flags: string[]
}
interface SwitchPage {
  site_id: string; mr_id: string; start_time: string; end_time: string
  clock_basis: 'RECEIVE_TIME'; source_mode: 'archive-read-only'; source_type: 'WMESH_SYSLOG'
  truncated: boolean; items: WmeshSwitch[]
}
const props = defineProps<{ siteId: string; mrId: string; startTime: string; endTime: string;
  nativeMode?: boolean; nativeScope?: NativeWmeshBinding; historyOnly?: boolean }>()
const scope = computed(() => {
  if (props.nativeMode) return null
  const { siteId, mrId, startTime, endTime } = props
  const span = Date.parse(endTime) - Date.parse(startTime)
  if (!siteId || !mrId || ['all', '*'].includes(mrId.toLowerCase()) || !Number.isFinite(span) || span <= 0 || span > 86_400_000) return null
  return { siteId, mrId, startTime, endTime }
})
const state = ref<SwitchPage | null>(null)
const error = ref('')
const loading = ref(false)
let controller: AbortController | null = null
watch(scope, () => { controller?.abort(); state.value = null; error.value = ''; loading.value = false }, { flush: 'sync' })
const nativeDevices = ref<IntegerCatalogDevice[]>([])
const nativeCursor = ref<IntegerWireId | null>(null)
const nativeSearch = ref('')
const appliedSearch = ref('')
const nativeDevice = ref('')
const nativeAddresses = ref<IntegerCatalogDeviceDetail['addresses']['items']>([])
const nativeAddress = ref('')
const nativeRows = ref<NativeWmeshRow[] | null>(null)
const enrolledEventPage=ref(false)
const eventCursor=ref<CopySyslogCursor|null>(null)
const eventPageNumber=ref(0)
const eventExporting=ref(false)
const eventExportNotice=ref('')
const nativeMrMeshHistory = ref<MrArchiveRow[] | null>(null)
const meshMode=ref<'local'|'peer'|null>(null)
const importedMrMesh = ref(false)
const importedMrMeshCursor = ref<{observed_at_ns:string;task_id:string}|null>(null)
type LocalMrCursor={observed_at_ns:string;task_id:string}
const localMrMeshCursor=ref<LocalMrCursor|null>(null),localMrMeshPage=ref(0)
const nativeMrMeshHistoryError = ref('')
const nativeMrMeshHistoryLoading = ref(false)
const nativeMrMeshCollecting = ref(false)
const nativeMrMeshCollectStatus = ref('')
const nativeMrMeshRaw = ref<{ taskId: string; text: string; integrity: 'VERIFIED' | 'NOT_VERIFIED' } | null>(null)
const localMrRawSaving=ref(false),localMrRawSaveNotice=ref('')
let localMrHistoryEpoch=0
const eventType = ref<NativeWmeshEventType>('MESH_ACTIVELINK_SWITCH')
const nativeKeyword = ref('')
const nativeMac = ref('')
const nativeMacField = ref<NativeWmeshMacField>('PEER')
const nativeMacValid = computed(() => !nativeMac.value.trim() || !!nativeWmeshMac(nativeMac.value))
const macQueryEnabled = computed(() => isWmeshLinkQuery(eventType.value))
const eventLabels: Record<NativeWmeshEventType, string> = {
  WMESH_ALL: '全部链路事件（接收时间）', MESH_ACTIVELINK_SWITCH: '主链路切换', MESH_LINKUP: '链路建立', MESH_LINKDOWN: '链路断开', MR_LOG: 'MR 日志内容', IFNET_PHY_UPDOWN: '接口物理状态变化',
}
const nativeCatalogLoading = ref(false)
const nativeError = ref('')
const copyStatus = ref('')
let catalogRequest: AbortController | null = null
let nativeHistoryRequest: AbortController | null = null
let mrMeshHistoryRequest: AbortController | null = null
let mrMeshRawRequest: AbortController | null = null
let mrTaskAnalysisRequest: AbortController | undefined
const mrTaskAnalysis = ref<({ taskId: string } & (
  { state: 'loading' | 'error' } | { state: 'ready'; command: MrCommand }
))>()
const currentAddress = computed(() => nativeAddresses.value.find(row => String(row.address_id) === nativeAddress.value))
const meshSelection = computed(() => {
  const key = props.nativeScope, target = currentAddress.value
  return key && currentBinding(key) && nativeDevice.value && target && (target.role === 'PRIMARY' || target.role === 'BACKUP')
    && validWmeshWindow(props.startTime, props.endTime) ? {
      deviceId: nativeDevice.value, addressId: String(target.address_id), address: target.address, role: target.role as 'PRIMARY' | 'BACKUP',
      startTime: props.startTime, endTime: props.endTime,
    } : null
})
const nativeSelection = computed(() => meshSelection.value && (!macQueryEnabled.value || nativeMacValid.value) ? {
  ...meshSelection.value, eventType: eventType.value, keyword: nativeKeyword.value,
  ...(macQueryEnabled.value ? { mac: nativeMac.value, macField: nativeMacField.value } : {}),
} : null)
const meshTarget = computed(() => {
  const selected = meshSelection.value, key = props.nativeScope
  return selected && key ? { ...key, deviceId: selected.deviceId, addressId: selected.addressId, role: selected.role,
    from: new Date(selected.startTime).toISOString(), before: new Date(selected.endTime).toISOString() } : undefined
})
const mrArchiveOperations = ['MR_CHANNEL_BUSY', 'MR_RADIO_STATISTICS'] as const
const apEvidenceTarget = meshTarget
const archivedSwitchTarget=computed(()=>{
  const scope=apEvidenceTarget.value,address=currentAddress.value
  if(!scope||!address||!props.historyOnly)return undefined
  return {deviceId:scope.deviceId,addressId:scope.addressId,role:scope.role,address:address.address,name:nativeDevices.value.find(device=>String(device.device_id)===scope.deviceId)?.name??'MR'}
})
function cancelMrMeshRaw() {
  mrMeshRawRequest?.abort(); mrMeshRawRequest=null
}
function clearMrTaskAnalysis() {
  mrTaskAnalysisRequest?.abort()
  mrTaskAnalysisRequest = undefined
  mrTaskAnalysis.value = undefined
}
function clearMrMeshPageEvidence() {
  cancelMrMeshRaw()
  clearMrTaskAnalysis()
  nativeMrMeshRaw.value=null
  ++localMrHistoryEpoch;localMrRawSaveNotice.value=''
}
function clearMrMeshHistory() {
  mrMeshHistoryRequest?.abort(); mrMeshHistoryRequest=null
  clearMrMeshPageEvidence()
  nativeMrMeshHistoryLoading.value=false; nativeMrMeshHistory.value=null; nativeMrMeshHistoryError.value=''
  importedMrMesh.value=false; importedMrMeshCursor.value=null
  localMrMeshCursor.value=null;localMrMeshPage.value=0
}
function openMeshMode(mode:'local'|'peer'){
  if(!meshTarget.value)return
  clearMrMeshHistory()
  meshMode.value=mode
}
function resetEventHistory() {
  nativeHistoryRequest?.abort(); nativeHistoryRequest=null; nativeRows.value = null; eventExportNotice.value=''; enrolledEventPage.value=false;eventCursor.value=null;eventPageNumber.value=0; nativeError.value = ''; copyStatus.value = ''; loading.value = false
}
function resetNativeHistory() {
  resetEventHistory(); meshMode.value=null
  clearMrMeshHistory(); nativeMrMeshCollectStatus.value = ''
}
function currentBinding(key: NativeWmeshBinding) {
  const runtime = getRuntimeConfig().integerPersistentReadOnly
  const site = activeSiteContext.value
  return props.nativeMode && props.nativeScope?.siteId === key.siteId && props.nativeScope.launchId === key.launchId
    && getPlatformRuntimeStatus().state === 'ready' && runtime?.siteId === key.siteId && runtime.launchId === key.launchId
    && siteContextState.value === 'ready' && site?.siteId === key.siteId && site.revision === key.launchId
}
async function readDevices(next = false) {
  const key = props.nativeScope
  if (!props.nativeMode || !key || (next && nativeCursor.value === null)) return
  catalogRequest?.abort(); resetNativeHistory()
  nativeDevice.value = ''; nativeAddress.value = ''; nativeAddresses.value = []; nativeDevices.value = []
  const signal = (catalogRequest = new AbortController()).signal
  const afterId = next ? nativeCursor.value ?? undefined : undefined
  if (!next) appliedSearch.value = nativeSearch.value.trim()
  const term = appliedSearch.value
  nativeCursor.value = null; nativeCatalogLoading.value = true
  try {
    const page = await listIntegerCatalogDevices(key.siteId, { limit: 100, afterId, signal,
      ...(term ? { search: { field: 'name', value: term } as const } : {}) })
    if (signal.aborted || !currentBinding(key)) return
    if (String(page.site_id) !== key.siteId || page.launch_id !== key.launchId || !Array.isArray(page.items)
      || page.items.length > 100 || page.has_more !== (page.next_cursor !== null)
      || page.items.some(row => !isWireId(row.device_id))
      || (page.next_cursor !== null && (!isWireId(page.next_cursor) || (afterId !== undefined && BigInt(page.next_cursor) <= BigInt(afterId))))) {
      throw new Error('设备目录范围或分页不一致，未显示设备。')
    }
    nativeDevices.value = page.items.filter(row => row.kind === 'mr')
    nativeCursor.value = page.next_cursor
  } catch (cause) {
    if (!signal.aborted && currentBinding(key)) nativeError.value = cause instanceof Error ? cause.message : 'MR 目录不可读。'
  } finally { if (!signal.aborted && currentBinding(key)) nativeCatalogLoading.value = false }
}
async function readNativeAddresses(deviceId: string) {
  const key = props.nativeScope
  catalogRequest?.abort(); resetNativeHistory(); nativeAddress.value = ''; nativeAddresses.value = []
  if (!props.nativeMode || !key || !nativeDevices.value.some(row => String(row.device_id) === deviceId)) return
  const signal = (catalogRequest = new AbortController()).signal
  nativeCatalogLoading.value = true
  try {
    const detail = await getIntegerCatalogDevice(key.siteId, deviceId, { signal })
    if (signal.aborted || !currentBinding(key) || nativeDevice.value !== deviceId) return
    if (String(detail.site_id) !== key.siteId || detail.launch_id !== key.launchId || String(detail.device.device_id) !== deviceId
      || detail.device.kind !== 'mr' || detail.addresses.has_more || !Array.isArray(detail.addresses.items)
      || detail.addresses.items.some(row => !isWireId(row.address_id))) throw new Error('MR 管理地址目录不完整或与当前局点不匹配。')
    nativeAddresses.value = detail.addresses.items.filter(row => row.role === 'PRIMARY' || row.role === 'BACKUP')
  } catch (cause) {
    if (!signal.aborted && currentBinding(key)) nativeError.value = cause instanceof Error ? cause.message : '管理地址不可读。'
  } finally { if (!signal.aborted && currentBinding(key)) nativeCatalogLoading.value = false }
}
async function readNativeSwitches() {
  const key = props.nativeScope; const selected = nativeSelection.value
  if (!key || !selected || loading.value) return
  resetEventHistory(); loading.value = true
  const signal = (nativeHistoryRequest = new AbortController()).signal
  try {
    const approved = approvedWmeshScope(key, await getIntegerSyslogHistoryScope(key.siteId, key.launchId, signal))
    if (signal.aborted || !currentBinding(key) || nativeSelection.value !== selected) return
    const page = await getIntegerSyslogHistory(key.siteId, key.launchId, approved, { signal, limit: 64 })
    if (signal.aborted || !currentBinding(key) || nativeSelection.value !== selected) return
    nativeRows.value = selectNativeWmeshHistory(key, approved, selected, page)
  } catch (cause) {
    if (!signal.aborted && currentBinding(key)) nativeError.value = cause instanceof Error ? cause.message : 'WMESH 历史不可读。'
  } finally { if (!signal.aborted && currentBinding(key)) loading.value = false }
}
async function readEnrolledEvents(next=false) {
  const key=props.nativeScope, selected=nativeSelection.value, after=next?eventCursor.value:undefined
  if(!key||!selected||loading.value||!currentBinding(key)||(next&&!after))return
  if(!next)resetEventHistory()
  nativeHistoryRequest?.abort(); const signal=(nativeHistoryRequest=new AbortController()).signal
  loading.value=true;nativeError.value='';copyStatus.value='';enrolledEventPage.value=true
  try{
    const response=await getEnrolledSyslogHistory({...key,kind:'SYSLOG',deviceId:selected.deviceId,addressId:selected.addressId,
      from:new Date(selected.startTime).toISOString(),before:new Date(selected.endTime).toISOString()},{after:after ?? undefined,limit:32,signal})
    if(signal.aborted||!currentBinding(key)||nativeSelection.value!==selected)return
    nativeRows.value=filterNativeWmeshRows(selected,response.items,false)
    eventCursor.value=response.next_cursor;eventPageNumber.value=next?eventPageNumber.value+1:1
  }catch{
    if(!signal.aborted&&currentBinding(key)&&nativeSelection.value===selected){
      nativeError.value=next
        ? t('ground.wmesh.next_failed', '下一批日志读取失败，已保留当前页，可重试。')
        : t('ground.wmesh.read_failed', '当前局点历史不可读，请重试。')
    }
  }finally{if(nativeHistoryRequest?.signal===signal&&!signal.aborted)loading.value=false}
}
async function exportSelectedEvents() {
  const key=props.nativeScope, selected=nativeSelection.value
  if(!key||!selected||eventExporting.value||!currentBinding(key))return
  eventExporting.value=true;eventExportNotice.value=''
  const failed=()=>t('ground.history.export_failed', '导出未完成，可重试。')
  try{
    const result=await downloadBackendResource(wmeshEventDownloadRequest(key,selected))
    if(!currentBinding(key)||nativeSelection.value!==selected)return
    eventExportNotice.value=result.status==='saved'?'已保存全部选定范围内已提交并核证的匹配事件及其原始报文。':
      result.status==='cancelled'?'已取消导出。':result.status==='started'?'已发起保存，尚未确认完成。':failed()
  }catch{if(currentBinding(key)&&nativeSelection.value===selected)eventExportNotice.value=failed()}
  finally{eventExporting.value=false}
}
function stopEventRead(){
  nativeHistoryRequest?.abort();loading.value=false
  nativeError.value=nativeRows.value===null?'已停止本页查询。'
    : t('ground.wmesh.next_cancelled', '已停止读取下一批日志，当前页保持不变。')
}
function eventRowKey(row:NativeWmeshRow){return 'session_id' in row?`${row.session_id}:${row.raw_stream_id}:${row.sequence}`:String(row.sequence)}
function validImportedMrMeshHistory(page: unknown, key: NativeWmeshBinding, selection: NonNullable<typeof meshSelection.value>): MrArchiveRow[] {
  if (!page || typeof page !== 'object') throw new Error('MR Mesh-Link History 响应无效。')
  const value = page as Record<string, unknown>
  const items = value.items
  if (!isWireId(value.site_id) || String(value.site_id) !== key.siteId || value.launch_id !== key.launchId || value.operation !== 'MR_MESH_LINK'
    || !isWireId(value.device_id) || String(value.device_id) !== selection.deviceId
    || !isWireId(value.address_id) || String(value.address_id) !== selection.addressId
    || value.role !== selection.role
    || value.evidence !== 'MACHINE_RETURN_RECONCILED' || !Array.isArray(items) || items.length > 100) {
    throw new Error('MR Mesh-Link History 作用域或证据不一致，未显示结果。')
  }
  return items.map((item) => {
    if (!item || typeof item !== 'object') throw new Error('MR Mesh-Link History 记录无效。')
    const row = item as Record<string, unknown>
    if (row.operation !== 'MR_MESH_LINK' || !isWireId(row.site_id) || String(row.site_id) !== key.siteId
      || !isWireId(row.device_id) || String(row.device_id) !== selection.deviceId
      || !isWireId(row.address_id) || String(row.address_id) !== selection.addressId
      || row.role !== selection.role
      || typeof row.task_id !== 'string' || typeof row.session_id !== 'string'
      || typeof row.observed_at_ns !== 'string'
      || (row.raw_receipt_sha256 !== null && (typeof row.raw_receipt_sha256 !== 'string' || !/^[0-9a-f]{64}$/i.test(row.raw_receipt_sha256)))
      || !['OBSERVED', 'RAW_ONLY', 'FAILED', 'CANCELLED', 'DRAIN_UNCONFIRMED'].includes(String(row.outcome))) {
      throw new Error('MR Mesh-Link History 记录作用域或状态无效。')
    }
    return row as unknown as MrArchiveRow
  })
}
function validateImportedMrMeshHistoryRows(
  rows: MrArchiveRow[], from: bigint, to: bigint, cursor: { observed_at_ns: string; task_id: string } | null,
): void {
  let previousObserved = cursor ? BigInt(cursor.observed_at_ns) : from
  let previousTask = cursor ? BigInt(cursor.task_id) : undefined
  for (const row of rows) {
    if (!validIntegerId(row.task_id) || !validIntegerId(row.observed_at_ns))
      throw new Error('回传记录时间或任务身份无效。')
    const observed = BigInt(row.observed_at_ns)
    const task = BigInt(row.task_id)
    if (observed < from || observed >= to
      || (previousTask !== undefined && (observed < previousObserved || (observed === previousObserved && task <= previousTask)))) {
      throw new Error('回传记录超出所选时间窗或分页顺序不一致。')
    }
    previousObserved = observed
    previousTask = task
  }
}
function nativeMrMeshCanCollect() {
  const key = props.nativeScope; const selection = meshSelection.value
  return !props.historyOnly && !!key && !!selection && currentBinding(key) && canRequestV2NativeCollection('mr-mesh-link', selection.deviceId, selection.addressId)
}
async function collectNativeMrMesh() {
  const key = props.nativeScope; const selection = meshSelection.value
  if (!key || !selection || nativeMrMeshCollecting.value || !nativeMrMeshCanCollect()) return
  nativeMrMeshCollecting.value = true; nativeMrMeshCollectStatus.value = ''
  try {
    const result = await requestV2NativeCollection({ operation: 'mr-mesh-link', deviceId: selection.deviceId, addressId: selection.addressId })
    if (!currentBinding(key) || meshSelection.value !== selection) return
    nativeMrMeshCollectStatus.value = result.status === 'observed' ? 'MR Mesh-Link 采集事实已确认。' :
      result.status === 'raw_only' ? 'MR 原始命令回显已保留，未生成完整事实。' :
        result.status === 'failed' ? 'MR Mesh-Link 采集未成功。' : 'MR Mesh-Link 结果尚未确认，请勿自动重试。'
    if (result.status === 'observed' || result.status === 'raw_only') await readNativeMrMeshHistory()
  } catch (cause) {
    if (currentBinding(key) && meshSelection.value === selection)
      nativeMrMeshCollectStatus.value = cause instanceof Error ? cause.message : 'MR Mesh-Link 结果尚未确认。'
  } finally { nativeMrMeshCollecting.value = false }
}
async function readNativeMrMeshHistory(direction:'first'|'next'|'previous'='first') {
  const key = props.nativeScope; const selection = meshSelection.value; const target=meshTarget.value
  if (!key || !selection || !target || nativeMrMeshHistoryLoading.value || !currentBinding(key)) return
  if(direction!=='first'&&(importedMrMesh.value||nativeMrMeshHistory.value===null))return
  if(direction==='next'&&!localMrMeshCursor.value||direction==='previous'&&localMrMeshPage.value===0)return
  const pageNumber=direction==='first'?0:direction==='next'?localMrMeshPage.value+1:localMrMeshPage.value-1
  const start=direction==='next'?localMrMeshCursor.value!:undefined
  meshMode.value=null
  nativeMrMeshHistoryLoading.value=true;nativeMrMeshHistoryError.value=''
  const signal = (mrMeshHistoryRequest = new AbortController()).signal
  try {
    let page = await getNativeMrArchive(target,{after:start,signal})
    // The backend cursor is forward-only. Reusing the cursor recorded before
    // the current page would request the current page again, not the previous
    // one. Re-read only the bounded pages needed for the target page and keep
    // the current result untouched until the whole request succeeds.
    if(direction==='previous') {
      let cursor: LocalMrCursor | null = null
      for(let index=0;index<pageNumber;index++) {
        if(!page.next_cursor) throw new Error('MR Mesh-Link History 上一页游标不可用。')
        cursor=page.next_cursor
        page=await getNativeMrArchive(target,{after:cursor,signal})
      }
    }
    if(signal.aborted||!currentBinding(key)||meshSelection.value!==selection||mrMeshHistoryRequest?.signal!==signal)return
    clearMrMeshPageEvidence()
    if(direction==='first') {
      importedMrMesh.value=false
      importedMrMeshCursor.value=null
    }
    nativeMrMeshHistory.value=page.items;localMrMeshPage.value=pageNumber
    localMrMeshCursor.value=page.next_cursor
  } catch (cause) {
    if(!signal.aborted&&currentBinding(key)&&meshSelection.value===selection&&mrMeshHistoryRequest?.signal===signal)
      nativeMrMeshHistoryError.value= cause instanceof Error ? cause.message : 'MR Mesh-Link History 不可读。'
  } finally {
    if (mrMeshHistoryRequest?.signal===signal) { mrMeshHistoryRequest=null; nativeMrMeshHistoryLoading.value=false }
  }
}
async function readImportedMrMeshHistory(next = false) {
  const key=props.nativeScope; const selection=meshSelection.value
  if (!key || !selection || nativeMrMeshHistoryLoading.value || !currentBinding(key)) return
  const cursor=next ? importedMrMeshCursor.value : null
  if (next && (!importedMrMesh.value || !nativeMrMeshHistory.value || !cursor)) return
  const from=BigInt(Date.parse(selection.startTime))*1000000n
  const to=BigInt(Date.parse(selection.endTime))*1000000n
  meshMode.value=null
  if (!next) clearMrMeshHistory()
  else cancelMrMeshRaw()
  nativeMrMeshHistoryLoading.value=true; nativeMrMeshHistoryError.value=''
  const signal=(mrMeshHistoryRequest=new AbortController()).signal
  try {
    const page=await getV2ImportedMrMeshHistory({siteId:key.siteId,launchId:key.launchId,deviceId:selection.deviceId,addressId:selection.addressId,role:selection.role},
      {afterObservedAtNs:cursor?.observed_at_ns ?? String(from),beforeObservedAtNs:String(to),afterTaskId:cursor?.task_id,signal})
    if (signal.aborted || !currentBinding(key) || meshSelection.value!==selection) return
    const rows=validImportedMrMeshHistory(page,key,selection)
    validateImportedMrMeshHistoryRows(rows,from,to,cursor)
    if (rows.some(row=>row.outcome!=='OBSERVED' || !row.raw_locator?.startsWith('machine-transfer/') || !row.raw_receipt_sha256)) throw new Error('回传证据不一致。')
    const mark=page.next_cursor
    if (mark!==null && (!/^[1-9][0-9]{0,18}$/.test(mark.task_id) || !/^[1-9][0-9]{0,18}$/.test(mark.observed_at_ns)
      || BigInt(mark.observed_at_ns)<from || BigInt(mark.observed_at_ns)>=to
      || (cursor && (BigInt(mark.observed_at_ns)<BigInt(cursor.observed_at_ns) || (mark.observed_at_ns===cursor.observed_at_ns && BigInt(mark.task_id)<=BigInt(cursor.task_id)))))) throw new Error('回传分页游标不一致。')
    importedMrMesh.value=true; importedMrMeshCursor.value=mark; nativeMrMeshHistory.value=rows; nativeMrMeshRaw.value=null
  } catch {
    if (!signal.aborted && currentBinding(key) && meshSelection.value===selection) {
      nativeMrMeshHistoryError.value=next
        ? t('ground.wmesh.next_failed', '下一批日志读取失败，已保留当前页，可重试。')
        : t('ground.wmesh.read_failed', '当前局点历史不可读，请重试。')
    }
  } finally {
    if (mrMeshHistoryRequest?.signal===signal) { mrMeshHistoryRequest=null; nativeMrMeshHistoryLoading.value=false }
  }
}
async function readNativeMrMeshRaw(row: MrArchiveRow) {
  const key = props.nativeScope; const selection = meshSelection.value
  const taskId = row.task_id; const imported = importedMrMesh.value
  if (!key || !selection || !taskId || nativeMrMeshHistoryLoading.value || !nativeMrMeshHistory.value?.includes(row) || !currentBinding(key)) return
  cancelMrMeshRaw()
  const request = mrMeshRawRequest = new AbortController()
  nativeMrMeshRaw.value = null
  nativeMrMeshHistoryError.value = ''
  const current = () => mrMeshRawRequest===request && !request.signal.aborted && currentBinding(key)
    && meshSelection.value===selection && importedMrMesh.value===imported && nativeMrMeshHistory.value?.includes(row)
  try {
    const exact=exactLocalMrRawTarget(row)
    if(!imported&&!exact)throw Error('MR 归档原始证据的任务身份无效。')
    const payload=exact?await getNativeMrArchiveRaw(exact,request.signal):await getV2CollectionHistoryRawEvidence(
      key,taskId,row.raw_receipt_sha256?.toLowerCase() ?? '',request.signal,{deviceId:selection.deviceId,addressId:selection.addressId})
    if (!current()) return
    const preview=imported?payload:payload.slice(0,64*1024)
    const truncated = preview.length < payload.length
    const text = decodeV2HistoryRawText(preview, truncated)
    nativeMrMeshRaw.value = { taskId, text: text + (truncated ? '\n【仅显示前64 KiB，完整原始响应已核证】' : ''), integrity: 'VERIFIED' }
  } catch (cause) {
    if (current()) nativeMrMeshHistoryError.value = cause instanceof Error ? cause.message : 'MR Mesh-Link Raw 证据不可读。'
  } finally {
    if (mrMeshRawRequest===request) mrMeshRawRequest=null
  }
}
function exactLocalMrRawTarget(row:MrArchiveRow):ExactMeshResultTarget|undefined {
  const key=props.nativeScope,selected=meshSelection.value
  if(importedMrMesh.value||!key||!selected||!currentBinding(key)||!nativeMrMeshHistory.value?.includes(row)||
    row.operation!=='MR_MESH_LINK'||String(row.site_id)!==key.siteId||String(row.device_id)!==selected.deviceId||
    String(row.address_id)!==selected.addressId||row.role!==selected.role||!row.raw_receipt_sha256||
    !/^[a-f0-9]{64}$/.test(row.raw_receipt_sha256)||!validIntegerId(row.task_id)||!validIntegerId(row.session_id)||
    (row.outcome!=='OBSERVED'&&row.outcome!=='RAW_ONLY')||
    (row.outcome==='OBSERVED'? !Number.isSafeInteger(row.fact_count)||row.fact_count!<1:row.fact_count!==null))return undefined
  return {...key,deviceId:selected.deviceId,addressId:selected.addressId,address:selected.address,role:selected.role,operation:'MR_MESH_LINK',
    taskId:row.task_id,sessionId:row.session_id,receiptSha256:row.raw_receipt_sha256,outcome:row.outcome,factCount:row.fact_count}
}
async function analyzeMrTask(row: MrArchiveRow) {
  const target = exactLocalMrRawTarget(row), selection = meshSelection.value
  if (!props.historyOnly || !selection || target?.outcome !== 'OBSERVED' || nativeMrMeshHistoryLoading.value) return
  clearMrTaskAnalysis()
  const request = mrTaskAnalysisRequest = new AbortController()
  const taskId = target.taskId
  mrTaskAnalysis.value = { taskId, state: 'loading' }
  const isCurrent = () => mrTaskAnalysisRequest === request && !request.signal.aborted && props.historyOnly
    && currentBinding(target) && meshSelection.value === selection && nativeMrMeshHistory.value?.includes(row)
  try {
    const { command } = await getNativeMeshExactResult(target, request.signal)
    if (!isCurrent()) return
    if (command.received_ns !== row.observed_at_ns) throw new Error('任务接收时间与归档索引不一致')
    mrTaskAnalysis.value = { taskId, state: 'ready', command }
  } catch {
    if (isCurrent()) mrTaskAnalysis.value = { taskId, state: 'error' }
  } finally {
    if (mrTaskAnalysisRequest === request) mrTaskAnalysisRequest = undefined
  }
}
async function saveLocalMrRaw(row:MrArchiveRow){
  const exact=exactLocalMrRawTarget(row),epoch=localMrHistoryEpoch
  if(!exact||localMrRawSaving.value||nativeMrMeshHistoryLoading.value)return
  localMrRawSaving.value=true;localMrRawSaveNotice.value=''
  try{
    // Main saves the complete response, not the bounded preview; the native
    // exact endpoint independently rechecks role, Task, Session and receipt.
    const result=await downloadBackendResource(meshExactRawDownloadRequest(exact))
    if(epoch===localMrHistoryEpoch&&exactLocalMrRawTarget(row))
      localMrRawSaveNotice.value=result.status==='saved'?'完整原始响应已保存。':result.status==='cancelled'?'已取消保存。':'未确认保存成功。'
  }catch{
    if(epoch===localMrHistoryEpoch&&exactLocalMrRawTarget(row))localMrRawSaveNotice.value='保存失败，未确认文件已生成。'
  }finally{localMrRawSaving.value=false}
}
async function copyNativeEvidence(row?: NativeWmeshRow) {
  const key = props.nativeScope; const selection = nativeSelection.value; const rows = nativeRows.value
  if (loading.value || !key || !selection || !rows?.length || !currentBinding(key) || (row && !rows.includes(row))) return
  const name = nativeDevices.value.find(device => String(device.device_id) === selection.deviceId)?.name
  if (!name) return
  try {
    const result = await getPlatformAdapter().writeClipboardText(nativeWmeshEvidenceCsv(row ? [row] : rows, selection, name))
    if (!currentBinding(key) || nativeRows.value !== rows || nativeSelection.value !== selection) return
    copyStatus.value = result.success ? (row ? '已复制当前单条日志记录（CSV）。' : '已复制当前匹配记录（CSV），仅包含当前已读取片段。') : '复制失败，请重试。'
  } catch {
    if (currentBinding(key) && nativeRows.value === rows && nativeSelection.value === selection) copyStatus.value = '复制失败，请重试。'
  }
}
watch(() => [props.nativeMode, props.nativeScope?.siteId, props.nativeScope?.launchId], () => {
  catalogRequest?.abort(); resetNativeHistory(); nativeDevices.value = []; nativeCursor.value = null
  nativeDevice.value = ''; nativeAddresses.value = []; nativeAddress.value = ''; nativeSearch.value = ''; nativeKeyword.value = ''; nativeMac.value = ''; nativeMacField.value = 'PEER'; nativeCatalogLoading.value = false
  if (props.nativeMode && props.nativeScope) void readDevices()
}, { immediate: true, flush: 'sync' })
watch(() => [nativeAddress.value, props.startTime, props.endTime], resetNativeHistory, { flush: 'sync' })
watch([meshSelection, () => props.historyOnly], clearMrTaskAnalysis, { flush: 'sync' })
watch(() => [eventType.value, nativeKeyword.value, nativeMac.value, nativeMacField.value], resetEventHistory, { flush: 'sync' })
watch(nativeDevice, (device) => {
  if (device) void readNativeAddresses(device)
  else { catalogRequest?.abort(); resetNativeHistory(); nativeAddresses.value = []; nativeAddress.value = ''; nativeCatalogLoading.value = false }
}, { flush: 'sync' })
onBeforeUnmount(() => { controller?.abort(); catalogRequest?.abort(); nativeHistoryRequest?.abort(); clearMrMeshHistory() })
const flagLabel: Record<string, string> = {
  RAW_LOCATOR_MISSING: '缺原记录位置',
  SOURCE_QUALITY_NOT_COMPLETE: '原记录质量未确认',
  PEER_CONFLICT: '切出与切入 Peer 相同',
  PEER_MISSING_OR_INVALID: '切出或切入 Peer 缺失或无效',
  RECEIVE_CLOCK_OVERLAP: '同一接收时刻有多条记录，次序未定',
}

async function readSwitches() {
  const key = scope.value
  if (!key || loading.value) return
  controller?.abort()
  const signal = (controller = new AbortController()).signal
  loading.value = true
  error.value = ''
  state.value = null
  try {
    const query = new URLSearchParams({
      expected_site_id: key.siteId, mr_id: key.mrId, start_time: key.startTime, end_time: key.endTime,
    })
    const data = await apiRequest<SwitchPage>(
      `/api/rail-transit/ground-unattended/history-v2/archive/wmesh-switches?${query}`,
      { signal, cache: 'no-store' },
    )
    if (signal.aborted || scope.value !== key) return
    if (data.source_mode !== 'archive-read-only' || data.source_type !== 'WMESH_SYSLOG'
        || data.site_id !== key.siteId || data.mr_id !== key.mrId || data.start_time !== key.startTime
        || data.end_time !== key.endTime || data.clock_basis !== 'RECEIVE_TIME' || !Array.isArray(data.items)
        || data.items.length > 100 || data.items.some(row => row.device_uuid !== key.mrId
          || row.event_type !== 'MESH_ACTIVELINK_SWITCH')) {
      throw new Error('归档切换证据来源或查询范围不一致，未显示数据')
    }
    state.value = data
  } catch (cause) {
    if (!signal.aborted) error.value = cause instanceof Error ? cause.message : '归档切换证据不可读'
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
</script>

<template>
  <section aria-label="归档 WMESH 切换证据">
    <h3>{{ nativeMode && eventType === 'MR_LOG' ? 'MR 日志证据' : nativeMode && eventType === 'IFNET_PHY_UPDOWN' ? 'MR 接口物理状态证据' : 'WMESH ' + (nativeMode ? eventLabels[eventType] : '主链路切换') + '证据' }}</h3>
    <template v-if="nativeMode">
      <p>按已验证的原生 Syslog 历史片段、接收时间及 MR 管理地址读取日志内容与 WMESH 链路事件。日志内容源于已验证 Raw 的历史事实，不代表完整原始报文字节；无线事件未解析时仍可查阅日志内容，不推断方向、连接时长或丢包因果。</p>
      <el-radio-group v-if="nativeScope" v-model="eventType" aria-label="WMESH 事件类型">
        <el-radio-button v-for="(label, type) in eventLabels" :key="type" :value="type">{{ label }}</el-radio-button>
      </el-radio-group>
      <div v-if="nativeScope" class="wmesh-target-toolbar">
        <el-input v-model="nativeSearch" clearable aria-label="搜索 MR 名称" placeholder="搜索 MR 名称" @keydown.enter.prevent="readDevices()" />
        <el-button :disabled="nativeCatalogLoading" @click="readDevices()">搜索</el-button>
        <el-select v-model="nativeDevice" clearable filterable aria-label="MR 设备" placeholder="选择 MR 设备" :disabled="nativeCatalogLoading">
          <el-option v-for="row in nativeDevices" :key="String(row.device_id)" :value="String(row.device_id)" :label="row.name + (row.retired ? '（已退役）' : '')" />
        </el-select>
        <el-button v-if="nativeCursor !== null" :disabled="nativeCatalogLoading" @click="readDevices(true)">下一页设备</el-button>
        <el-select v-model="nativeAddress" clearable aria-label="MR 管理地址" placeholder="选择主用或备用管理地址" :disabled="nativeCatalogLoading || !nativeDevice">
          <el-option v-for="row in nativeAddresses" :key="String(row.address_id)" :value="String(row.address_id)" :label="`${row.role === 'PRIMARY' ? '主用' : '备用'} · ${row.address}`" />
        </el-select>
        <template v-if="macQueryEnabled">
          <el-select v-model="nativeMacField" aria-label="MAC 证据类型">
            <el-option label="Peer MAC（报告）" value="PEER" />
            <el-option label="radio MAC（报告）" value="RADIO" />
          </el-select>
          <el-input v-model="nativeMac" :maxlength="17" clearable aria-label="完整链路 MAC" placeholder="完整 MAC（可选）" @keydown.enter.prevent="readNativeSwitches" />
        </template>
        <el-input v-model="nativeKeyword" clearable :maxlength="256" aria-label="日志内容搜索" placeholder="日志关键字（可选）" @keydown.enter.prevent="readNativeSwitches" />
        <button type="button" data-testid="native-wmesh-read" :disabled="!nativeSelection || loading || nativeCatalogLoading" @click="readNativeSwitches">读取可视窗口的 {{ eventType === 'MR_LOG' || eventType === 'IFNET_PHY_UPDOWN' ? eventLabels[eventType] : 'WMESH ' + eventLabels[eventType] }}</button>
        <button type="button" data-testid="native-wmesh-enrolled" :disabled="!nativeSelection || loading || nativeCatalogLoading" @click="readEnrolledEvents()">查询当前局点已提交事件</button>
        <button type="button" data-testid="native-wmesh-export-range" :disabled="!nativeSelection || eventExporting || nativeCatalogLoading" @click="exportSelectedEvents">导出选定时间范围全部匹配事件及原始报文</button>
        <button v-if="nativeMrMeshCanCollect()" type="button" data-testid="native-mr-mesh-collect" :disabled="nativeMrMeshCollecting || nativeCatalogLoading" @click="collectNativeMrMesh">采集所选 MR Mesh-Link</button>
      </div>
      <p v-else>当前局点尚未就绪，未读取数据。</p>
      <p v-if="nativeScope && macQueryEnabled && !nativeMacValid" role="alert">请输入完整 MAC，例如 0200-0000-0001 或 02:00:00:00:00:01；不按名称、前缀或工程位置推断。</p>
      <p v-if="nativeScope && !validWmeshWindow(startTime, endTime)">请选择 24 小时以内的有效接收时间窗口。</p>
      <p v-if="loading || nativeCatalogLoading" role="status">正在读取切换证据或设备目录…</p>
      <p v-if="nativeError" role="alert">{{ nativeError }}</p>
      <p v-if="nativeScope && nativeSelection">完整范围导出只包含当前选定设备及管理地址已提交的匹配事件，并保留本机/回传来源与原始报文；需停止采集。单次最多扫描4096条日志、文件32 MiB；超限不保存部分结果。</p>
      <p v-if="eventExporting || eventExportNotice" role="status" data-testid="native-wmesh-export-status">{{ eventExporting ? t('ground.history.export_pending', '导出仍在进行。如已打开保存对话框，请先完成或取消。') : eventExportNotice }}</p>
      <el-button v-if="loading && enrolledEventPage" data-testid="native-wmesh-stop" @click="stopEventRead">停止事件查询</el-button>
      <div v-if="enrolledEventPage && nativeRows" role="status">当前已核证日志页 {{eventPageNumber}}；事件类型、MAC、关键字仅筛选本页，不代表全部时间区间。
        <el-button data-testid="native-wmesh-next" :disabled="loading || !eventCursor" @click="readEnrolledEvents(true)">下一批已提交日志</el-button>
      </div>
      <template v-if="nativeRows && nativeSelection">
        <el-button v-if="nativeRows.length" data-testid="native-wmesh-copy" :disabled="loading" @click="copyNativeEvidence()">复制当前 {{ nativeRows.length }} 条记录（CSV）</el-button>
        <p v-if="copyStatus" role="status">{{ copyStatus }}</p>
        <p v-if="nativeRows.length && eventType === 'WMESH_ALL'">按日志接收时间排序；同一接收时刻只保留采集序号顺序，不推断因果、切换持续时间或在线状态。</p>
        <p v-if="!nativeRows.length">{{enrolledEventPage ? '本页已提交日志' : '已验证片段'}}内没有与所选地址及接收窗口匹配的{{ eventLabels[eventType] }}记录，不代表没有事件。</p>
        <details v-for="row in nativeRows" :key="eventRowKey(row)">
          <summary>接收 {{ wmeshReceivedTime(row.received_ns) }} · {{ nativeDevices.find(device => String(device.device_id) === nativeSelection?.deviceId)?.name || 'MR' }} · {{ enrolledEventPage ? '当前目录角色 · ' : '' }}{{ nativeSelection.role === 'PRIMARY' ? '主用' : '备用' }}管理地址 {{ row.source_ip }} · {{ row.radio_event?.event_type ? (eventLabels[row.radio_event.event_type as NativeWmeshEventType] || 'MR 日志') : 'MR 日志' }}</summary>
          <V2SyslogRadioEventCell :event="row.radio_event" />
          <p>接收时间（UTC，纳秒精度）：{{ wmeshReceivedUtc(row.received_ns) }}</p>
          <p>设备钟（原样）：{{ row.reported_time_text || '未记载' }}<span v-if="row.device_time_with_offset"> · {{ row.device_time_with_offset }}</span></p>
          <p v-if="'origin' in row">采集来源：{{row.origin==='MACHINE_RETURN'?'其他电脑回传':row.origin==='NATIVE_CAPTURE'?'本机原生采集':'未标记'}}</p>
          <p>传输：{{ row.transport }} · 来源端口：{{ row.source_port }} · Syslog：{{ row.format || '未识别' }} / {{ row.parse_state }}</p>
          <p>日志内容（History 事实）：<span v-if="row.message !== null && row.message !== undefined">{{ row.message }}</span><span v-else>未能解析出日志文本。</span></p>
          <p>当前许可只读经验证的 History 事实，不提供原始报文字节。</p>
          <el-button data-testid="native-wmesh-copy-row" :disabled="loading" @click="copyNativeEvidence(row)">复制此条日志（CSV）</el-button>
        </details>
      </template>
      <NativeApConnectionEvidence v-if="apEvidenceTarget" :target="apEvidenceTarget" />
      <MrReportedSwitchHistory v-if="archivedSwitchTarget&&apEvidenceTarget" :target="archivedSwitchTarget" history-only :fixed-window="{from:apEvidenceTarget.from,before:apEvidenceTarget.before}" />
      <template v-if="historyOnly && meshTarget">
        <V2CollectionHistoryPanel v-for="operation in mrArchiveOperations"
          :key="operation + '-' + meshTarget.deviceId + '-' + meshTarget.addressId + '-' + meshTarget.role"
          :site-id="meshTarget.siteId" :launch-id="meshTarget.launchId" :operation="operation"
          :device-id="meshTarget.deviceId" :address-id="meshTarget.addressId" :address-role="meshTarget.role"
          :fixed-window="{ from: meshTarget.from, before: meshTarget.before }" />
      </template>
      <section class="mr-mesh-history" aria-label="V2 MR Mesh-Link 历史">
        <h4>V2 MR Mesh-Link 历史索引</h4>
        <p>命令与原始回显按所选设备、管理地址和接收时间读取。事件类型、MAC 和关键字只筛选上方日志。</p>
        <button type="button" data-testid="native-mr-mesh-history" :disabled="!meshSelection || nativeMrMeshHistoryLoading || nativeCatalogLoading" @click="readNativeMrMeshHistory()">读取 V2 MR Mesh-Link 历史（当前时间范围）</button>
        <button type="button" data-testid="imported-mr-mesh-history" :disabled="!meshSelection || nativeMrMeshHistoryLoading || nativeCatalogLoading" @click="readImportedMrMeshHistory()">读取其他电脑回传 MR 历史（当前时间范围）</button>
        <el-button v-if="meshTarget" data-testid="mr-complete-local-history" @click="openMeshMode('local')">本机选定接收时间窗观测</el-button>
        <el-button v-if="meshTarget" data-testid="mr-complete-peer-history" @click="openMeshMode('peer')">回传选定接收时间窗观测</el-button>
        <GroundNativeMrHistory v-if="meshMode && meshTarget" :key="meshMode" :target="meshTarget" :focused="null" :peer="meshMode==='peer'" />
        <p v-if="nativeMrMeshCollectStatus" role="status">{{ nativeMrMeshCollectStatus }}</p>
        <p v-if="nativeMrMeshHistoryLoading" role="status">正在读取 MR Mesh-Link History…</p>
        <p v-else-if="nativeMrMeshHistoryError" role="alert">{{ nativeMrMeshHistoryError }}</p>
        <template v-if="nativeMrMeshHistory">
          <p v-if="importedMrMesh">其他电脑回传 MR 事实与原始证据已核对；每页只检查 16 个历史任务。</p>
          <p data-testid="native-mr-mesh-history-source">历史来源：{{ importedMrMesh ? '其他电脑回传（MACHINE_RETURN_RECONCILED）' : '本机采集（任务与归档索引已核对，打开时校验原始响应）' }}</p>
          <p v-if="!nativeMrMeshHistory.length">当前页没有已登记的 MR Mesh-Link History。</p>
          <div v-if="!importedMrMesh" role="status" data-testid="local-mr-mesh-page">接收时间 {{startTime}} 至 {{endTime}}（不含结束） · 第 {{localMrMeshPage+1}} 页 · 本页 {{nativeMrMeshHistory.length}} 条任务证据
            <button type="button" data-testid="local-mr-mesh-previous" :disabled="nativeMrMeshHistoryLoading || localMrMeshPage===0" @click="readNativeMrMeshHistory('previous')">上一页</button>
            <button type="button" data-testid="local-mr-mesh-next" :disabled="nativeMrMeshHistoryLoading || !localMrMeshCursor" @click="readNativeMrMeshHistory('next')">下一页</button>
          </div>
          <button v-if="importedMrMesh && importedMrMeshCursor" data-testid="imported-mr-mesh-next" type="button" :disabled="nativeMrMeshHistoryLoading" @click="readImportedMrMeshHistory(true)">下一页</button>
          <p v-if="!importedMrMesh&&(localMrRawSaving||localMrRawSaveNotice)" data-testid="local-mr-raw-save-status" role="status">{{localMrRawSaving?'正在保存完整原始响应，请先完成或取消保存对话框。':localMrRawSaveNotice}}</p>
          <details v-for="row in nativeMrMeshHistory" :key="row.task_id">
            <summary>任务 {{ row.task_id }} · {{ row.outcome }} · {{ row.observed_at_ns }}</summary>
            <p data-testid="native-mr-mesh-history-evidence">Task ID：{{ row.task_id }} · Session ID：{{ row.session_id }} · Facts：{{ row.fact_count ?? '未生成' }} · Raw receipt SHA-256：{{ row.raw_receipt_sha256 || '未登记' }}</p>
            <button v-if="historyOnly && row.outcome === 'OBSERVED' && exactLocalMrRawTarget(row)" type="button" data-testid="local-mr-task-rssi"
              :disabled="nativeMrMeshHistoryLoading || (mrTaskAnalysis?.taskId === row.task_id && mrTaskAnalysis.state === 'loading')" @click="analyzeMrTask(row)">分析该任务 RSSI</button>
            <template v-if="mrTaskAnalysis?.taskId === row.task_id">
              <p v-if="mrTaskAnalysis.state === 'loading'" role="status">正在核证任务观测…</p>
              <p v-else-if="mrTaskAnalysis.state === 'error'" role="alert">无法核证该任务的 RSSI 观测。可以重试。</p>
              <GroundNativeMrRssi v-else-if="mrTaskAnalysis.state === 'ready' && meshTarget" :commands="[mrTaskAnalysis.command]"
                :from="meshTarget.from" :before="meshTarget.before" :page="localMrMeshPage + 1" />
            </template>
            <button type="button" data-testid="native-mr-mesh-raw" :disabled="nativeMrMeshHistoryLoading || nativeMrMeshRaw?.taskId === row.task_id" @click="readNativeMrMeshRaw(row)">读取该任务 Raw</button>
            <button v-if="exactLocalMrRawTarget(row)" type="button" data-testid="local-mr-mesh-raw-save" :disabled="nativeMrMeshHistoryLoading || localMrRawSaving" @click="saveLocalMrRaw(row)">保存完整原始响应</button>
            <p v-if="nativeMrMeshRaw?.taskId === row.task_id" role="status">Raw 完整性：{{ nativeMrMeshRaw.integrity === 'VERIFIED' ? 'SHA-256 已验证' : '未登记 SHA-256，未做摘要校验' }}</p>
            <pre v-if="nativeMrMeshRaw?.taskId === row.task_id" class="raw-output">{{ nativeMrMeshRaw.text }}</pre>
          </details>
        </template>
      </section>
    </template>
    <template v-else>
    <p>只读原 WMESH 明确报告的切换记录，按接收时间筛选；缺少明确接收时区的记录不定位。不用快照变化推断切换，不推断行车方向、连接时长或丢包因果。</p>
    <button v-if="scope" type="button" :disabled="loading" @click="readSwitches">读取可视窗口的 WMESH 切换</button>
    <p v-else>请先输入一个归档 MR 设备标识，并将可视窗口缩到 24 小时内。</p>
    <p v-if="loading" role="status">正在读取切换证据…</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <template v-if="state">
      <p v-if="state.truncated">最多显示前 100 条。缩小接收时间窗口可查看其他记录。</p>
      <p v-if="!state.items.length">此接收窗口没有可定位的明确切换记录，不代表没有切换。</p>
      <details v-for="row in state.items" :key="row.id">
        <summary>
          #{{ row.id }} · 接收 {{ row.receive_time }} · {{ row.train_id || '车辆未记载' }}
          · {{ row.direction_status === 'reported' ? `${row.previous_peer_mac} → ${row.peer_mac}` : '切出/切入关系未定' }}
        </summary>
        <p>采集任务：{{ row.run_id || '未记载' }} · MR：{{ row.device_uuid }} · 角色原值：{{ row.mr_role || '未记载' }}</p>
        <p>切出 Peer：{{ row.previous_peer_mac || '未记载' }} · 切入 Peer：{{ row.peer_mac || '未记载' }} · 区间标签：{{ row.section || '未记载' }}</p>
        <p>设备钟（归档原样）：{{ row.device_time || '未记载' }} · 投影时间（归档原样）：{{ row.event_time || '未记载' }} · 投影时钟来源：{{ row.event_time_source || '未记载' }}</p>
        <p>原记录位置：{{ row.raw_file_id && row.raw_line_number !== null ? `${row.raw_file_id}#${row.raw_line_number}` : '未记载' }} · 数据质量：{{ row.data_quality || '未记载' }}</p>
        <p v-if="row.evidence_flags.length">{{ row.evidence_flags.map(flag => flagLabel[flag] || '证据未定').join('；') }}</p>
      </details>
    </template>
    </template>
  </section>
</template>

<style scoped>
.wmesh-target-toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.wmesh-target-toolbar :deep(.el-input), .wmesh-target-toolbar :deep(.el-select) { width: 220px; }
</style>
