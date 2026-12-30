import { computed, ref, watch, onBeforeUnmount } from 'vue'
import { apiRequest } from '../../api/client'
import { getIntegerCatalogDevice, integerQuickPingIdText, listIntegerCatalogDevices, type IntegerCatalogDevice, type IntegerCatalogDeviceDetail, type IntegerWireId } from '../../api/v2IntegerCatalog'
import { cancelIntegerFiniteTask, getIntegerUnattendedTasks, type IntegerUnattendedScope } from '../../api/v2IntegerUnattended'
import { getV2CollectionHistory, getV2CollectionHistoryRawEvidence, type V2CollectionHistoryItem } from '../../api/v2CollectionHistory'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { getPlatformAdapter, getRuntimeConfig, getPlatformRuntimeStatus, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { canRequestV2NativeCollection, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import type { V2MeshBatchResult } from '../../api/v2MeshBatch'
import { getNativeMrHistory,type MrHistoryCursor,type MrHistoryTarget } from '../../api/v2NativeMrHistory'

interface Target { deviceId: string; addressId: string; name: string; address: string; role: string }
interface Observation { received_ns: string; device_clock: string | null; local_ap_name: string; peer_name: string; peer_mac: string; local_mac: string; reported_state: string; rssi: number | null; rx_packets: string; tx_packets: string }
interface LastVerifiedObservation { task_id: IntegerWireId; session_id: IntegerWireId; received_ns: string; items: Observation[] }
interface ObservationPage { site_id: string; launch_id: string; device_id: string; address_id: string; source_mode: string; task_state: string; items: Observation[]; last_verified_observation?: LastVerifiedObservation }
interface AcMeshHistoryFact extends Observation { task_id: string; session_id: string }
interface AcMeshTaskState { taskId: string; sessionId: string; state: 'ADMITTED' | 'DISPATCH_CLAIMED' | 'RUNNING' | 'COMPLETED' | 'RAW_ONLY' | 'FAILED' | 'CANCELLED' | 'DRAIN_UNCONFIRMED'; outcome: 'OBSERVED' | 'RAW_ONLY' | 'FAILED' | 'CANCELLED' | 'DRAIN_UNCONFIRMED' | null; factCount: number | null; rawReceiptSha256: string | null; individualCancelAvailable: boolean }
export interface NativeAcMeshEvidence { task_id: string | null; session_id: string | null; fact_count: number | null; raw_receipt_sha256: string | null }
type NativeAcMeshCollectionResult = { status: 'observed' | 'raw_only' | 'failed' | 'unconfirmed'; task_id?: string | number; session_id?: string | number; fact_count?: number | null; count?: number | null; raw_receipt_sha256?: string }
function evidenceId(value: unknown): string | null {
  if (typeof value === 'number') return Number.isSafeInteger(value) && value > 0 ? String(value) : null
  if (typeof value !== 'string' || !/^[1-9][0-9]{0,18}$/.test(value)) return null
  const id = BigInt(value)
  return id <= 9_223_372_036_854_775_807n ? value : null
}
function evidenceFacts(value: unknown): number | null {
  return Number.isSafeInteger(value) && (value as number) >= 0 ? value as number : null
}
function evidenceDigest(value: unknown): string | null {
  return typeof value === 'string' && /^[0-9a-f]{64}$/i.test(value) ? value.toLowerCase() : null
}
function validCollectionHistoryItem(value: unknown, snapshot: { siteId: string; deviceId: string; addressId: string }): value is V2CollectionHistoryItem {
  if (!value || typeof value !== 'object') return false
  const item = value as V2CollectionHistoryItem
  return evidenceId(item.task_id) !== null && evidenceId(item.session_id) !== null && String(item.site_id) === snapshot.siteId
    && item.operation === 'AC_MESH_LINK' && (item.source_id === null || evidenceId(item.source_id) !== null)
    && (item.generation_id === null || evidenceId(item.generation_id) !== null)
    && String(item.device_id) === snapshot.deviceId && String(item.address_id) === snapshot.addressId
    && (item.role === 'PRIMARY' || item.role === 'BACKUP') && evidenceId(item.observed_at_ns) !== null
    && ['OBSERVED', 'RAW_ONLY', 'FAILED', 'CANCELLED', 'DRAIN_UNCONFIRMED'].includes(item.outcome)
    && (item.fact_count === null || Number.isSafeInteger(item.fact_count) && item.fact_count >= 0)
    && (item.raw_receipt_sha256 === null || /^[0-9a-f]{64}$/.test(item.raw_receipt_sha256))
    && (item.raw_file_id === null || /^[0-9a-f]{32}$/.test(item.raw_file_id))
    && (item.receipt_file_id === null || /^[0-9a-f]{32}$/.test(item.receipt_file_id))
    && (item.raw_locator === null || typeof item.raw_locator === 'string')
}
export function useNativeAcMeshObservation(enabled: () => boolean, blocked: () => boolean) {
  const target = ref<Target>(), observations = ref<Observation[] | null>(null), evidence = ref<NativeAcMeshEvidence | null>(null), error = ref(''), feedback = ref('')
  const retainedObservation = ref<LastVerifiedObservation>()
  const busy = ref(false), collecting=ref(false),stopping=ref(false), loading = ref(false), consumed = ref(false), runtimeRevision = ref(0)
  const historyItems = ref<V2CollectionHistoryItem[]>([]), historyFacts = ref<AcMeshHistoryFact[]>([]), historyLoading = ref(false)
  const historyPreset=ref<'1h'|'6h'|'24h'|'custom'>('24h'),historyStart=ref(''),historyEnd=ref('')
  const historyPage=ref(0),historyNext=ref<MrHistoryCursor|null>(null),historyError=ref(''),historyRangeLabel=ref('')
  let historyRequest:AbortController|undefined,historyWindow:MrHistoryTarget|undefined,rawRequest:AbortController|undefined
  let historyRawLoaded=false
  let historyCursors:Array<MrHistoryCursor|undefined>=[undefined]
  const taskReadConfirmed = ref(false)
  const currentTask = ref<AcMeshTaskState | null>(null), taskLoading = ref(false), taskError = ref('')
  const recoveryAvailable = ref(false), loadingRawTaskId = ref<string | null>(null), rawError = ref(''), rawEvidence = ref<{ taskId: string; text: string } | null>(null)
  const controllers = ref<IntegerCatalogDevice[]>([]), addresses = ref<IntegerCatalogDeviceDetail['addresses']['items']>([])
  const controllerId = ref(''), addressId = ref(''), search = ref(''), cursor = ref<IntegerWireId | null>(null), catalogLoading = ref(false), catalogError = ref('')
  let catalogRequest: AbortController | undefined
  let catalogGeneration = 0
  let request: AbortController | undefined
  let generation = 0
  let autoRefreshTimer: ReturnType<typeof setInterval> | undefined
  let collectionPollTimer:ReturnType<typeof setInterval>|undefined
  let taskRequest:AbortController|undefined,stopRequest:AbortController|undefined
  const binding = computed(() => {
    if (!enabled()) return undefined
    void runtimeRevision.value
    const runtime = getRuntimeConfig(), site = activeSiteContext.value, native = runtime.integerPersistentReadOnly
    return getPlatformRuntimeStatus().state === 'ready' && native && siteContextState.value === 'ready'
      && site?.siteId === native.siteId && site.revision === native.launchId ? native : undefined
  })
  const runtimeMode = computed(() => {
    void runtimeRevision.value
    if (!binding.value) return false
    const runtime = getRuntimeConfig()
    return runtime.v2RuntimeCollectionOperations?.includes('ac-mesh-link') === true
  })
  const scope = computed(() => {
    const active = binding.value
    if (!active) return undefined
    if (runtimeMode.value) return controllerId.value && addressId.value
      && addresses.value.some(item => String(item.address_id) === addressId.value)
      ? { ...active, deviceId: controllerId.value, addressId: addressId.value } : undefined
    const approved = getRuntimeConfig().v2NativeCollectionScopes?.filter(row => row.operation === 'ac-mesh-link') || []
    return approved.length === 1 ? { ...active, deviceId: approved[0].deviceId, addressId: approved[0].addressId } : undefined
  })
  function resetCatalog() {
    catalogGeneration++; catalogRequest?.abort(); catalogRequest = undefined
    controllers.value=[]; addresses.value=[]; controllerId.value=''; addressId.value=''; cursor.value=null
    search.value=''; catalogLoading.value=false; catalogError.value=''
  }
  const sameCatalog = (snapshot: NonNullable<typeof binding.value>, revision: number) => runtimeMode.value
    && revision === catalogGeneration && binding.value?.siteId === snapshot.siteId && binding.value.launchId === snapshot.launchId
  async function loadControllers(next=false) {
    const snapshot = binding.value
    if (!runtimeMode.value || !snapshot || (next && cursor.value===null)) return
    catalogRequest?.abort()
    const revision=++catalogGeneration, controller=catalogRequest=new AbortController()
    const after=next ? cursor.value ?? undefined : undefined
    controllerId.value='';addressId.value='';addresses.value=[];controllers.value=[];cursor.value=null;catalogError.value=''
    catalogLoading.value=true
    try {
      const page=await listIntegerCatalogDevices(snapshot.siteId,{limit:100,afterId:after,kind:'ac',signal:controller.signal,
        ...(search.value.trim() ? {search:{field:'name' as const,value:search.value.trim()}} : {})})
      if (!sameCatalog(snapshot,revision) || controller.signal.aborted) return
      if (String(page.site_id)!==snapshot.siteId || page.launch_id!==snapshot.launchId || !Array.isArray(page.items)
        || page.items.length>100 || page.has_more!==(page.next_cursor!==null)
        || page.items.some(row=>integerQuickPingIdText(row.device_id)===null)
        || (page.next_cursor!==null && (integerQuickPingIdText(page.next_cursor)===null || after!==undefined && BigInt(page.next_cursor)<=BigInt(after)))) throw new Error('AC 目录分页范围无效')
      controllers.value=page.items.filter(row=>row.kind==='ac' && !row.retired)
      cursor.value=page.next_cursor
    } catch(cause) { if (sameCatalog(snapshot,revision) && !controller.signal.aborted) catalogError.value=String(cause) }
    finally { if (sameCatalog(snapshot,revision)) catalogLoading.value=false }
  }
  async function selectController(value: string) {
    const snapshot=binding.value
    if (!runtimeMode.value || !snapshot || !controllers.value.some(row=>String(row.device_id)===value)) return
    catalogRequest?.abort()
    const revision=++catalogGeneration, controller=catalogRequest=new AbortController()
    controllerId.value=value;addressId.value='';addresses.value=[];catalogError.value='';catalogLoading.value=true
    try {
      const detail=await getIntegerCatalogDevice(snapshot.siteId,value,{signal:controller.signal})
      if (!sameCatalog(snapshot,revision) || controller.signal.aborted || controllerId.value!==value) return
      if (String(detail.site_id)!==snapshot.siteId || detail.launch_id!==snapshot.launchId || String(detail.device.device_id)!==value
        || detail.device.kind!=='ac' || detail.device.retired || detail.addresses.has_more || detail.addresses.items.some(item=>integerQuickPingIdText(item.address_id)===null)) throw new Error('AC 管理地址目录不完整或范围变化')
      addresses.value=detail.addresses.items.filter(item=>['PRIMARY','BACKUP'].includes(item.role))
      if (addresses.value.length===1) addressId.value=String(addresses.value[0].address_id)
    } catch(cause) {if (sameCatalog(snapshot,revision) && !controller.signal.aborted) catalogError.value=String(cause)}
    finally {if (sameCatalog(snapshot,revision)) catalogLoading.value=false}
  }
  const same = (snapshot: NonNullable<typeof scope.value>, revision: number) => revision === generation
    && scope.value?.siteId === snapshot.siteId && scope.value.launchId === snapshot.launchId
    && scope.value.deviceId === snapshot.deviceId && scope.value.addressId === snapshot.addressId
  function reset() {
    taskReadConfirmed.value = false
    if (autoRefreshTimer !== undefined) { clearInterval(autoRefreshTimer); autoRefreshTimer = undefined }
    stopCollectionPoll();taskRequest?.abort();stopRequest?.abort();taskRequest=stopRequest=undefined
    collecting.value=false;stopping.value=false;taskLoading.value=false
    resetHistoryWindow();generation++; request?.abort(); request = undefined
    target.value = undefined; observations.value = null; retainedObservation.value = undefined; evidence.value = null; error.value = ''; feedback.value = ''; busy.value = false; loading.value = false; consumed.value = false
    historyItems.value = []; historyFacts.value = []; historyLoading.value = false; currentTask.value = null; taskLoading.value = false; taskError.value = ''
    recoveryAvailable.value = false
  }
  async function loadTarget() {
    reset()
    const snapshot = scope.value
    if (!snapshot) return
    const revision = generation
    const controller = request = new AbortController()
    loading.value = true
    try {
      const detail = await getIntegerCatalogDevice(snapshot.siteId, snapshot.deviceId, { signal: controller.signal })
      if (!same(snapshot, revision) || controller.signal.aborted) return
      const item = detail.addresses.items.find(row => String(row.address_id) === snapshot.addressId)
      if (String(detail.site_id) !== snapshot.siteId || detail.launch_id !== snapshot.launchId
        || String(detail.device.device_id) !== snapshot.deviceId || detail.device.kind !== 'ac' || !item
        || !['PRIMARY','BACKUP'].includes(item.role) || detail.addresses.has_more) throw new Error('AC 管理地址与已批准范围不一致')
      target.value = { deviceId: snapshot.deviceId, addressId: snapshot.addressId, name: detail.device.name, address: item.address, role: item.role }
      await loadObservations()
      if (runtimeMode.value && same(snapshot, revision)) {
        await Promise.all([loadHistory(), refreshCurrentTask()])
        if (same(snapshot, revision)) startAutoRefresh()
      }
    } catch (cause) { if (same(snapshot, revision) && !controller.signal.aborted) error.value = String(cause) }
    finally { if (same(snapshot, revision)) loading.value = false }
  }
  async function loadObservations() {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!snapshot || !selected) return
    const controller = request = new AbortController()
    try {
      const page = await apiRequest<ObservationPage>(
        '/api/v2/integer/catalog/ac-mesh-link/observations?' + new URLSearchParams({
          site_id: snapshot.siteId, requested_launch_id: snapshot.launchId, device_id: selected.deviceId, address_id: selected.addressId,
        }), { signal: controller.signal, coalesce: false })
      if (!same(snapshot, revision) || controller.signal.aborted) return
      const retained = page.last_verified_observation
      const rows = retained?.items ?? page.items
      if (String(page.site_id) !== snapshot.siteId || page.launch_id !== snapshot.launchId
        || String(page.device_id) !== selected.deviceId || String(page.address_id) !== selected.addressId
        || page.source_mode !== 'ac-mesh-link-verified-observations' || !['NOT_STARTED','ADMITTED','DISPATCH_CLAIMED','RUNNING','COMPLETED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED'].includes(page.task_state)
        || !Array.isArray(page.items) || (page.task_state !== 'COMPLETED' && page.items.length !== 0)
        || (retained !== undefined && (!runtimeMode.value || !retained || page.items.length !== 0 || !Array.isArray(retained.items) || !retained.items.length
          || [retained.task_id, retained.session_id, retained.received_ns].some(value => evidenceId(value) === null)))
        || rows.length > 256 || rows.some(row => integerQuickPingIdText(row.received_ns) === null
          || (retained && row.received_ns !== retained.received_ns)
          || ![row.local_ap_name,row.peer_name,row.peer_mac,row.local_mac,row.reported_state].every(value => typeof value === 'string')
          || !(row.device_clock === null || typeof row.device_clock === 'string')
          || !(row.rssi === null || Number.isSafeInteger(row.rssi))
          || ![row.rx_packets,row.tx_packets].every(value => typeof value === 'string' && /^(0|[1-9][0-9]{0,18})$/.test(value)))) {
        throw new Error('AC Mesh-Link 事实范围无效，未显示数据')
      }
      observations.value = rows
      retainedObservation.value = retained
      consumed.value = runtimeMode.value ? !["NOT_STARTED","COMPLETED","RAW_ONLY","FAILED","CANCELLED"].includes(page.task_state) : page.task_state !== "ADMITTED"
    } catch (cause) { if (same(snapshot, revision) && !controller.signal.aborted) error.value = String(cause) }
  }
  function resetHistoryWindow(){
    historyRequest?.abort();historyRequest=undefined;historyWindow=undefined;historyCursors=[undefined];historyRawLoaded=false
    rawRequest?.abort();rawRequest=undefined;loadingRawTaskId.value=null
    historyPage.value=0;historyNext.value=null;historyLoading.value=false;historyFacts.value=[];historyItems.value=[]
    historyError.value='';historyRangeLabel.value='';rawEvidence.value=null;rawError.value=''
  }
  watch([historyPreset,historyStart,historyEnd],resetHistoryWindow,{flush:'sync'})
  function createHistoryWindow(snapshot:NonNullable<typeof scope.value>,selected:Target):MrHistoryTarget{
    const end=historyPreset.value==='custom'?Date.parse(historyEnd.value):Date.now()+1
    const start=historyPreset.value==='custom'?Date.parse(historyStart.value):end-Number.parseInt(historyPreset.value)*3600000
    if(!Number.isFinite(start)||!Number.isFinite(end)||start>=end||end-start>31*86400000||!['PRIMARY','BACKUP'].includes(selected.role))
      throw Error('请选择有效的历史时间范围（最长31天）。')
    historyRangeLabel.value=new Date(start).toLocaleString()+' 至 '+new Date(end).toLocaleString()
    return {...snapshot,role:selected.role as 'PRIMARY'|'BACKUP',from:new Date(start).toISOString(),before:new Date(end).toISOString()}
  }
  async function readHistoryPage(pageNumber:number,cursor?:MrHistoryCursor){
    const snapshot=scope.value,selected=target.value,revision=generation
    if(!runtimeMode.value||!snapshot||!selected||!historyWindow)return
    historyRequest?.abort();const controller=historyRequest=new AbortController()
    const window=historyWindow
    rawRequest?.abort();rawRequest=undefined;loadingRawTaskId.value=null
    historyLoading.value=true;historyError.value='';rawError.value='';rawEvidence.value=null
    try{
      const page=await getNativeMrHistory(window,{operation:'AC_MESH_LINK',after:cursor,signal:controller.signal,limit:8})
      if(!same(snapshot,revision)||controller.signal.aborted||historyRequest!==controller)return
      // Retain only this page of exact command observations. The cursor is
      // based on actual receive nanoseconds + Task rather than a row offset.
      const facts=page.items.flatMap(item=>item.observations.flatMap(row=>'local_ap_name' in row?[{
        received_ns:item.received_ns,task_id:String(item.task_id),session_id:String(item.session_id),
        device_clock:row.device_clock,local_ap_name:row.local_ap_name,peer_name:row.peer_name,peer_mac:row.peer_mac,
        local_mac:row.local_mac,reported_state:row.reported_link_state,rssi:row.rssi,rx_packets:String(row.rx_packets),tx_packets:String(row.tx_packets),
      }]:[]))
      historyFacts.value=facts;historyPage.value=pageNumber;historyNext.value=page.next_cursor
      historyCursors[pageNumber]=cursor;historyCursors.splice(pageNumber+1)
      // Compatibility-free independent Tasks/Raw list is scoped to the same
      // selected time range and refreshed once on an explicit new query.
      if(!historyRawLoaded){
        const history=await getV2CollectionHistory({siteId:snapshot.siteId,launchId:snapshot.launchId,operation:'AC_MESH_LINK',
          deviceId:selected.deviceId,addressId:selected.addressId},{
          afterObservedAtNs:String(BigInt(Date.parse(window.from))*1_000_000n),
          beforeObservedAtNs:String(BigInt(Date.parse(window.before))*1_000_000n),limit:100,signal:controller.signal})
        if(!same(snapshot,revision)||controller.signal.aborted||historyRequest!==controller)return
        if(String(history.site_id)!==snapshot.siteId||history.launch_id!==snapshot.launchId||history.operation!=='AC_MESH_LINK'||
           String(history.device_id)!==selected.deviceId||String(history.address_id)!==selected.addressId||
           history.evidence!=='COMMITTED_RAW_AND_CURRENT_INDEX'||!Array.isArray(history.items)||history.items.length>100||
           history.items.some(item=>!validCollectionHistoryItem(item,snapshot)||item.role!==selected.role))throw Error('AC Mesh-Link Tasks / Raw History 范围无效，未显示数据')
        historyItems.value=history.items;historyRawLoaded=true
      }
    }catch(cause){
      if(same(snapshot,revision)&&historyRequest===controller&&!controller.signal.aborted)historyError.value=String(cause)
    }finally{if(same(snapshot,revision)&&historyRequest===controller)historyLoading.value=false}
  }
  async function loadHistory(){
    const snapshot=scope.value,selected=target.value
    if(!runtimeMode.value||!snapshot||!selected)return
    resetHistoryWindow()
    try{historyWindow=createHistoryWindow(snapshot,selected)}catch(cause){historyError.value=String(cause);return}
    await readHistoryPage(0)
  }
  async function nextHistoryPage(){
    if(historyLoading.value||!historyNext.value)return
    await readHistoryPage(historyPage.value+1,historyNext.value)
  }
  async function previousHistoryPage(){
    if(historyLoading.value||historyPage.value===0)return
    const page=historyPage.value-1
    await readHistoryPage(page,historyCursors[page])
  }
  async function refreshCurrentTask() {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!runtimeMode.value || !snapshot || !selected) return
    taskRequest?.abort();const controller=taskRequest=new AbortController()
    taskLoading.value = true; taskError.value = ''
    try {
      const tasks = await getIntegerUnattendedTasks({ siteId: snapshot.siteId, launchId: snapshot.launchId } satisfies IntegerUnattendedScope,controller.signal)
      if (!same(snapshot, revision)||taskRequest!==controller||controller.signal.aborted) return
      const run = tasks.other_runs.find(item => item.owner === 'ac_mesh_link')
      const task = tasks.mesh_tasks!==undefined
        ? tasks.mesh_tasks.find(item => item.operation === 'AC_MESH_LINK' && String(item.target.device_id)===selected.deviceId
          && String(item.target.address_id)===selected.addressId && item.target.address===selected.address && item.target.role===selected.role)
        : runtimeMode.value?undefined:run?.tasks.find(item => item.operation === 'AC_MESH_LINK')
      taskReadConfirmed.value = true
      currentTask.value = task ? {
        taskId: String(task.task_id), sessionId: String(task.session_id), state: task.state, outcome: task.outcome,
        factCount: task.fact_count, rawReceiptSha256: historyItems.value.find(item => item.task_id === String(task.task_id)
          && item.session_id === String(task.session_id))?.raw_receipt_sha256
          ?? (typeof task.raw_receipt_sha256 === 'string' && /^[0-9a-f]{64}$/i.test(task.raw_receipt_sha256) ? task.raw_receipt_sha256.toLowerCase() : null),
        individualCancelAvailable: task.individual_cancel_available === true,
      } : null
    } catch (cause) {
      if (same(snapshot, revision)&&taskRequest===controller&&!controller.signal.aborted) { taskReadConfirmed.value = false; currentTask.value = null; taskError.value = String(cause) }
    } finally {
      if (same(snapshot, revision)&&taskRequest===controller) taskLoading.value = false
    }
  }
  async function stopCurrentTask() {
    const snapshot = scope.value, task = currentTask.value, revision = generation
    if (!snapshot || !task || !task.individualCancelAvailable || stopping.value || (busy.value&&!collecting.value)) return
    busy.value=true;stopping.value=true;taskError.value='';feedback.value=''
    const controller=stopRequest=new AbortController()
    try {
      const result = await cancelIntegerFiniteTask({ siteId: snapshot.siteId, launchId: snapshot.launchId }, {
        taskId: task.taskId, sessionId: task.sessionId, operation: 'AC_MESH_LINK',
      },controller.signal)
      if (!same(snapshot, revision)||controller.signal.aborted) return
      await refreshCurrentTask()
      if(!same(snapshot,revision)||controller.signal.aborted)return
      if(result.drain==='DRAINED')feedback.value='AC Mesh-Link 任务已停止并完成排空'
      else if(collecting.value||!currentTask.value||currentTask.value.taskId===task.taskId&&
        !['COMPLETED','RAW_ONLY','FAILED','CANCELLED'].includes(currentTask.value.state))
        feedback.value='AC Mesh-Link 已请求停止，仍在排空；请稍后读取状态'
    } catch (cause) {
      if (same(snapshot, revision)) taskError.value = String(cause)
    } finally {
      if (same(snapshot, revision)) {stopping.value=false;busy.value=collecting.value;stopRequest=undefined}
    }
  }
  async function recoverCurrent() {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!snapshot || !selected || !recoveryAvailable.value || busy.value) return
    busy.value = true; taskError.value = ''; feedback.value = ''
    try {
      const recover = getPlatformAdapter().recoverV2NativeCollection
      if (!recover) throw new Error('当前桌面运行时未提供 AC Mesh-Link 恢复入口')
      const result = await recover({ operation: 'ac-mesh-link', deviceId: selected.deviceId, addressId: selected.addressId })
      if (!same(snapshot, revision)) return
      if (result.status === 'drained') {
        recoveryAvailable.value = false; feedback.value = 'AC Mesh-Link 已恢复并确认排空'
        await loadObservations()
        if (same(snapshot, revision)) await refreshCurrentTask()
      } else feedback.value = 'AC Mesh-Link 排空仍未确认，请保留现有 Raw / History 证据，不要重复采集'
    } catch (cause) {
      if (same(snapshot, revision)) taskError.value = String(cause)
    } finally {
      if (same(snapshot, revision)) busy.value = false
    }
  }
  async function loadRaw(item: V2CollectionHistoryItem) {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!runtimeMode.value || !snapshot || !selected || !validCollectionHistoryItem(item, snapshot)
      || item.role !== selected.role || !item.raw_receipt_sha256) return
    rawRequest?.abort();const controller=rawRequest=new AbortController()
    loadingRawTaskId.value = item.task_id; rawError.value = ''; rawEvidence.value = null
    try {
      const payload = await getV2CollectionHistoryRawEvidence({ siteId: snapshot.siteId, launchId: snapshot.launchId }, item.task_id, item.raw_receipt_sha256,controller.signal)
      if (!same(snapshot, revision)||rawRequest!==controller||controller.signal.aborted) return
      rawEvidence.value = { taskId: item.task_id, text: new TextDecoder().decode(payload) }
    } catch (cause) {
      if (same(snapshot, revision)&&rawRequest===controller&&!controller.signal.aborted) rawError.value = String(cause)
    } finally {
      if (same(snapshot, revision)&&rawRequest===controller) loadingRawTaskId.value = null
    }
  }
  async function refreshReadback() {
    const snapshot = scope.value, revision = generation
    if (!snapshot || !runtimeMode.value || !target.value || busy.value || loading.value || historyLoading.value || taskLoading.value) return
    await loadObservations()
    if (same(snapshot, revision) && !busy.value && !taskLoading.value) await refreshCurrentTask()
  }
  function startAutoRefresh() {
    if (!runtimeMode.value || autoRefreshTimer !== undefined) return
    autoRefreshTimer = setInterval(() => { void refreshReadback() }, 10_000)
  }
  function stopCollectionPoll(){
    if(collectionPollTimer!==undefined){clearInterval(collectionPollTimer);collectionPollTimer=undefined}
  }
  function startCollectionPoll(){
    if(!runtimeMode.value||collectionPollTimer!==undefined)return
    collectionPollTimer=setInterval(()=>{
      if(collecting.value&&!stopping.value&&!taskLoading.value)void refreshCurrentTask()
    },1000)
  }
  const canCollect = computed(() => !!target.value && !!scope.value && observations.value !== null && !loading.value && !error.value
    && (!runtimeMode.value || taskReadConfirmed.value) && !blocked() && !busy.value && !consumed.value
    && !recoveryAvailable.value && (!runtimeMode.value || !currentTask.value || (!currentTask.value.individualCancelAvailable
      && !['ADMITTED', 'DISPATCH_CLAIMED', 'RUNNING'].includes(currentTask.value.state))) && canRequestV2NativeCollection('ac-mesh-link', target.value.deviceId, target.value.addressId))
  async function collect() {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!snapshot || !selected || !canCollect.value) return
    busy.value=true;collecting.value=true;error.value='';feedback.value='';startCollectionPoll()
    try {
      const result = await requestV2NativeCollection({ operation: 'ac-mesh-link', deviceId: selected.deviceId, addressId: selected.addressId }) as NativeAcMeshCollectionResult
      if (!same(snapshot, revision)) return
      consumed.value = true
      recoveryAvailable.value = result.status === 'unconfirmed'
      feedback.value = result.status === 'observed' ? '已确认持久化观测' : result.status === 'raw_only' ? '仅保留原始数据，未确认解析' : '采集结果未确认，请核对任务中心'
      await loadObservations()
      if (runtimeMode.value && same(snapshot, revision)) await refreshCurrentTask()
      if (!same(snapshot, revision)) return
      evidence.value = {
        task_id: evidenceId(result.task_id),
        session_id: evidenceId(result.session_id),
        fact_count: evidenceFacts(result.fact_count ?? result.count ?? (result.status === 'observed' ? observations.value?.length : null)),
        raw_receipt_sha256: evidenceDigest(result.raw_receipt_sha256),
      }
    } catch (cause) { if (same(snapshot, revision)) { consumed.value = true; recoveryAvailable.value = true; error.value = String(cause) } }
    finally { if (same(snapshot, revision)) {collecting.value=false;stopCollectionPoll();busy.value=stopping.value} }
  }
  async function refreshAfterBatch(result: V2MeshBatchResult): Promise<void> {
    const snapshot = scope.value, selected = target.value, revision = generation
    const item = result.items.find(item => String(item.device_id) === selected?.deviceId
      && String(item.address_id) === selected?.addressId
      && (item.status === 'observed' || item.status === 'raw_only'))
    if (!snapshot || !selected || !item) return
    evidence.value = {
      task_id: evidenceId(item.task_id),
      session_id: evidenceId(item.session_id),
      fact_count: evidenceFacts(item.fact_count ?? (item.status === 'observed' ? observations.value?.length : null)),
      raw_receipt_sha256: evidenceDigest(item.raw_receipt_sha256),
    }
    await loadObservations()
    if (runtimeMode.value && same(snapshot, revision)) await refreshCurrentTask()
  }
  watch(() => { const value=binding.value; return value ? [value.siteId,value.launchId,runtimeMode.value].join('/') : '' }, () => { resetCatalog(); if (runtimeMode.value) void loadControllers() }, { immediate: true })
  watch(() => { const value = scope.value; return value ? [value.siteId,value.launchId,value.deviceId,value.addressId].join('/') : '' }, () => { void loadTarget() }, { immediate: true })
  const remove = onPlatformRuntimeStatusChanged(() => { runtimeRevision.value++ })
  onBeforeUnmount(() => { remove(); resetCatalog(); reset() })
  return { target, observations, retainedObservation, evidence, error, feedback, busy, collecting, stopping, loading, canCollect, collect, loadObservations, refreshAfterBatch, runtimeMode,
    controllers, addresses, controllerId, addressId, search, cursor, catalogLoading, catalogError, loadControllers, selectController,
    historyItems,historyFacts,historyLoading,historyPreset,historyStart,historyEnd,historyPage,historyNext,historyError,historyRangeLabel,nextHistoryPage,previousHistoryPage,loadHistory,currentTask, taskLoading, taskError, stopCurrentTask, recoveryAvailable, recoverCurrent,
    loadingRawTaskId, rawError, rawEvidence, loadRaw, refreshReadback }
}
