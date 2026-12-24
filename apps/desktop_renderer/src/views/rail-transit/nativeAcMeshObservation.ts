import { computed, ref, watch, onBeforeUnmount } from 'vue'
import { apiRequest } from '../../api/client'
import { getIntegerCatalogDevice, integerQuickPingIdText, listIntegerCatalogDevices, type IntegerCatalogDevice, type IntegerCatalogDeviceDetail, type IntegerWireId } from '../../api/v2IntegerCatalog'
import { cancelIntegerFiniteTask, getIntegerUnattendedTasks, type IntegerUnattendedScope } from '../../api/v2IntegerUnattended'
import { getV2CollectionHistory, getV2CollectionHistoryRawEvidence, type V2CollectionHistoryItem } from '../../api/v2CollectionHistory'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { getPlatformAdapter, getRuntimeConfig, getPlatformRuntimeStatus, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { canRequestV2NativeCollection, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import type { V2MeshBatchResult } from '../../api/v2MeshBatch'

interface Target { deviceId: string; addressId: string; name: string; address: string; role: string }
interface Observation { received_ns: string; device_clock: string | null; local_ap_name: string; peer_name: string; peer_mac: string; local_mac: string; reported_state: string; rssi: number | null; rx_packets: string; tx_packets: string }
interface AcMeshHistoryObservation { device_clock: string | null; local_ap_name: string; peer_name: string; peer_mac: string; local_mac: string; reported_link_state: string; rssi: number | null; rx_packets: string | number; tx_packets: string | number }
interface AcMeshHistoryItem { task_id: IntegerWireId; session_id: IntegerWireId; received_ns: IntegerWireId; observations: AcMeshHistoryObservation[] }
interface AcMeshHistoryResponse { site_id: IntegerWireId; launch_id: string; device_id: IntegerWireId; address_id: IntegerWireId; role: 'PRIMARY' | 'BACKUP'; from_ns: string; before_ns: string; operation: 'AC_MESH_LINK'; evidence: 'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED'; items: AcMeshHistoryItem[]; has_more: boolean; next_cursor: { received_ns: IntegerWireId; task_id: IntegerWireId } | null }
interface HistoryKey { receivedNs: string; taskId: string }
interface HistoryWindow { fromNs: string; beforeNs: string }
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
function validCounter(value: unknown): value is string | number {
  return typeof value === 'number'
    ? Number.isSafeInteger(value) && value >= 0
    : typeof value === 'string' && /^(0|[1-9][0-9]{0,18})$/.test(value) && BigInt(value) <= 9_223_372_036_854_775_807n
}
function validHistoryObservation(value: unknown): value is AcMeshHistoryObservation {
  if (!value || typeof value !== 'object') return false
  const item = value as Record<string, unknown>
  return ['local_ap_name', 'peer_name', 'peer_mac', 'local_mac', 'reported_link_state'].every(key => typeof item[key] === 'string')
    && (item.device_clock === null || typeof item.device_clock === 'string')
    && (item.rssi === null || Number.isSafeInteger(item.rssi))
    && validCounter(item.rx_packets) && validCounter(item.tx_packets)
}
function validHistoryPage(page: AcMeshHistoryResponse, window: HistoryWindow, after: HistoryKey | null): boolean {
  if (page.from_ns !== window.fromNs || page.before_ns !== window.beforeNs || !Array.isArray(page.items)
    || page.items.length > 8 || typeof page.has_more !== 'boolean' || page.has_more !== (page.next_cursor !== null)) return false
  let previous = after
  for (const item of page.items) {
    const receivedNs = evidenceId(item?.received_ns), taskId = evidenceId(item?.task_id)
    if (!receivedNs || !taskId || evidenceId(item?.session_id) === null
      || BigInt(receivedNs) < BigInt(window.fromNs) || BigInt(receivedNs) >= BigInt(window.beforeNs)
      || (previous && (BigInt(receivedNs) < BigInt(previous.receivedNs)
        || (receivedNs === previous.receivedNs && BigInt(taskId) <= BigInt(previous.taskId))))
      || !Array.isArray(item.observations) || item.observations.length > 256
      || item.observations.some(observation => !validHistoryObservation(observation))) return false
    previous = { receivedNs, taskId }
  }
  return !page.has_more || (!!page.items.length && !!previous
    && evidenceId(page.next_cursor?.received_ns) === previous.receivedNs
    && evidenceId(page.next_cursor?.task_id) === previous.taskId)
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
  const busy = ref(false), loading = ref(false), consumed = ref(false), runtimeRevision = ref(0)
  const historyItems = ref<V2CollectionHistoryItem[]>([]), historyFacts = ref<AcMeshHistoryFact[]>([]), historyLoading = ref(false)
  const historyCursor = ref<HistoryKey | null>(null), historyError = ref('')
  let historyWindow: HistoryWindow | undefined
  let historyBrowsing = false
  let historyRequest: AbortController | undefined
  let rawRequest: AbortController | undefined
  const currentTask = ref<AcMeshTaskState | null>(null), taskLoading = ref(false), taskError = ref('')
  const recoveryAvailable = ref(false), loadingRawTaskId = ref<string | null>(null), rawError = ref(''), rawEvidence = ref<{ taskId: string; text: string } | null>(null)
  const controllers = ref<IntegerCatalogDevice[]>([]), addresses = ref<IntegerCatalogDeviceDetail['addresses']['items']>([])
  const controllerId = ref(''), addressId = ref(''), search = ref(''), cursor = ref<IntegerWireId | null>(null), catalogLoading = ref(false), catalogError = ref('')
  let catalogRequest: AbortController | undefined
  let catalogGeneration = 0
  let request: AbortController | undefined
  let generation = 0
  let autoRefreshTimer: ReturnType<typeof setInterval> | undefined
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
      const page=await listIntegerCatalogDevices(snapshot.siteId,{limit:100,afterId:after,signal:controller.signal,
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
    if (autoRefreshTimer !== undefined) { clearInterval(autoRefreshTimer); autoRefreshTimer = undefined }
    generation++; request?.abort(); request = undefined
    historyRequest?.abort(); historyRequest = undefined
    rawRequest?.abort(); rawRequest = undefined
    target.value = undefined; observations.value = null; evidence.value = null; error.value = ''; feedback.value = ''; busy.value = false; loading.value = false; consumed.value = false
    historyItems.value = []; historyFacts.value = []; historyLoading.value = false; currentTask.value = null; taskLoading.value = false; taskError.value = ''
    historyCursor.value = null; historyWindow = undefined; historyBrowsing = false; historyError.value = ''
    recoveryAvailable.value = false; loadingRawTaskId.value = null; rawError.value = ''; rawEvidence.value = null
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
      const page = await apiRequest<{site_id: string; launch_id: string; device_id: string; address_id: string; source_mode: string; task_state: string; items: Observation[]}>(
        '/api/v2/integer/catalog/ac-mesh-link/observations?' + new URLSearchParams({
          site_id: snapshot.siteId, requested_launch_id: snapshot.launchId, device_id: selected.deviceId, address_id: selected.addressId,
        }), { signal: controller.signal, coalesce: false })
      if (!same(snapshot, revision) || controller.signal.aborted) return
      if (String(page.site_id) !== snapshot.siteId || page.launch_id !== snapshot.launchId
        || String(page.device_id) !== selected.deviceId || String(page.address_id) !== selected.addressId
        || page.source_mode !== 'ac-mesh-link-verified-observations' || !['NOT_STARTED','ADMITTED','DISPATCH_CLAIMED','RUNNING','COMPLETED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED'].includes(page.task_state) || (page.task_state !== 'COMPLETED' && page.items?.length !== 0) || !Array.isArray(page.items) || page.items.length > 256
        || page.items.some(row => integerQuickPingIdText(row.received_ns) === null
          || ![row.local_ap_name,row.peer_name,row.peer_mac,row.local_mac,row.reported_state].every(value => typeof value === 'string')
          || !(row.device_clock === null || typeof row.device_clock === 'string')
          || !(row.rssi === null || Number.isSafeInteger(row.rssi))
          || ![row.rx_packets,row.tx_packets].every(value => typeof value === 'string' && /^(0|[1-9][0-9]{0,18})$/.test(value)))) {
        throw new Error('AC Mesh-Link 事实范围无效，未显示数据')
      }
      observations.value = page.items
      consumed.value = runtimeMode.value ? !["NOT_STARTED","COMPLETED","RAW_ONLY","FAILED","CANCELLED"].includes(page.task_state) : page.task_state !== "ADMITTED"
    } catch (cause) { if (same(snapshot, revision) && !controller.signal.aborted) error.value = String(cause) }
  }
  async function loadHistory(next = false) {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!runtimeMode.value || !snapshot || !selected) return
    const cursor = next ? historyCursor.value : null
    if (next && (!cursor || !historyWindow || historyLoading.value)) return
    const before = BigInt(Date.now()) * 1_000_000n
    const window = next && historyWindow ? historyWindow : {
      fromNs: String(before - 24n * 60n * 60n * 1_000_000_000n), beforeNs: String(before),
    }
    if (next) historyBrowsing = true
    historyRequest?.abort()
    const controller = historyRequest = new AbortController()
    const current = () => same(snapshot, revision) && historyRequest === controller && !controller.signal.aborted
    historyLoading.value = true; historyError.value = ''
    try {
      const params = new URLSearchParams({
        site_id: snapshot.siteId, requested_launch_id: snapshot.launchId, device_id: selected.deviceId, address_id: selected.addressId,
        role: selected.role, from_ns: window.fromNs, before_ns: window.beforeNs, limit: '8',
      })
      if (cursor) { params.set('after_ns', cursor.receivedNs); params.set('after_task_id', cursor.taskId) }
      const page = await apiRequest<AcMeshHistoryResponse>('/api/v2/integer/history-index/ac-mesh?' + params,
        { signal: controller.signal, coalesce: false })
      if (!current()) return
      if (String(page.site_id) !== snapshot.siteId || page.launch_id !== snapshot.launchId || String(page.device_id) !== selected.deviceId
        || String(page.address_id) !== selected.addressId || page.role !== selected.role || page.operation !== 'AC_MESH_LINK'
        || page.evidence !== 'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED' || !validHistoryPage(page, window, cursor)) {
        throw new Error('AC Mesh-Link History 事实范围无效，未显示数据')
      }
      const facts = page.items.flatMap(item => item.observations.map(observation => ({
        received_ns: String(item.received_ns), task_id: String(item.task_id), session_id: String(item.session_id),
        device_clock: observation.device_clock, local_ap_name: observation.local_ap_name, peer_name: observation.peer_name,
        peer_mac: observation.peer_mac, local_mac: observation.local_mac, reported_state: observation.reported_link_state,
        rssi: observation.rssi, rx_packets: String(observation.rx_packets), tx_packets: String(observation.tx_packets),
      })))
      historyFacts.value = next ? [...historyFacts.value, ...facts] : facts
      historyWindow = window
      historyCursor.value = page.next_cursor ? { receivedNs: String(page.next_cursor.received_ns), taskId: String(page.next_cursor.task_id) } : null
      if (next) return
      historyBrowsing = false
      const history = await getV2CollectionHistory({ siteId: snapshot.siteId, launchId: snapshot.launchId, operation: 'AC_MESH_LINK',
        deviceId: selected.deviceId, addressId: selected.addressId }, { limit: 100, signal: controller.signal })
      if (!current()) return
      if (String(history.site_id) !== snapshot.siteId || history.launch_id !== snapshot.launchId || history.operation !== 'AC_MESH_LINK'
        || String(history.device_id) !== selected.deviceId || String(history.address_id) !== selected.addressId
        || history.evidence !== 'COMMITTED_RAW_AND_CURRENT_INDEX' || !Array.isArray(history.items) || history.items.length > 100
        || history.items.some(item => !validCollectionHistoryItem(item, snapshot))) throw new Error('AC Mesh-Link Tasks / Raw History 范围无效，未显示数据')
      historyItems.value = history.items
    } catch (cause) { if (current()) historyError.value = String(cause) }
    finally { if (current()) historyLoading.value = false }
  }
  async function refreshCurrentTask() {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!runtimeMode.value || !snapshot || !selected) return
    taskLoading.value = true; taskError.value = ''
    try {
      const tasks = await getIntegerUnattendedTasks({ siteId: snapshot.siteId, launchId: snapshot.launchId } satisfies IntegerUnattendedScope)
      if (!same(snapshot, revision)) return
      const run = tasks.other_runs.find(item => item.owner === 'ac_mesh_link')
      const task = run?.tasks.find(item => item.operation === 'AC_MESH_LINK')
      currentTask.value = task ? {
        taskId: String(task.task_id), sessionId: String(task.session_id), state: task.state, outcome: task.outcome,
        factCount: task.fact_count, rawReceiptSha256: historyItems.value.find(item => item.task_id === String(task.task_id))?.raw_receipt_sha256
          ?? (typeof task.raw_receipt_sha256 === 'string' && /^[0-9a-f]{64}$/i.test(task.raw_receipt_sha256) ? task.raw_receipt_sha256.toLowerCase() : null),
        individualCancelAvailable: task.individual_cancel_available === true,
      } : null
    } catch (cause) {
      if (same(snapshot, revision)) { currentTask.value = null; taskError.value = String(cause) }
    } finally {
      if (same(snapshot, revision)) taskLoading.value = false
    }
  }
  async function stopCurrentTask() {
    const snapshot = scope.value, task = currentTask.value, revision = generation
    if (!snapshot || !task || !task.individualCancelAvailable || busy.value) return
    busy.value = true; taskError.value = ''; feedback.value = ''
    try {
      const result = await cancelIntegerFiniteTask({ siteId: snapshot.siteId, launchId: snapshot.launchId }, {
        taskId: task.taskId, sessionId: task.sessionId, operation: 'AC_MESH_LINK',
      })
      if (!same(snapshot, revision)) return
      feedback.value = result.drain === 'DRAINED' ? 'AC Mesh-Link 任务已停止并完成排空' : 'AC Mesh-Link 已请求停止，仍在排空；请稍后读取状态'
      await refreshCurrentTask()
      if (same(snapshot, revision)) await loadHistory()
    } catch (cause) {
      if (same(snapshot, revision)) taskError.value = String(cause)
    } finally {
      if (same(snapshot, revision)) busy.value = false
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
        if (!same(snapshot, revision)) return
        await loadHistory()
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
    if (!runtimeMode.value || !snapshot || !selected || !item.raw_receipt_sha256
      || !validCollectionHistoryItem(item, snapshot) || item.role !== selected.role) return
    rawRequest?.abort()
    const controller = rawRequest = new AbortController()
    const current = () => same(snapshot, revision) && rawRequest === controller && !controller.signal.aborted
    loadingRawTaskId.value = item.task_id; rawError.value = ''; rawEvidence.value = null
    try {
      const payload = await getV2CollectionHistoryRawEvidence({ siteId: snapshot.siteId, launchId: snapshot.launchId }, item.task_id, item.raw_receipt_sha256, controller.signal)
      if (!current()) return
      rawEvidence.value = { taskId: item.task_id, text: new TextDecoder().decode(payload) }
    } catch (cause) {
      if (current()) rawError.value = String(cause)
    } finally {
      if (current()) loadingRawTaskId.value = null
    }
  }
  async function refreshReadback() {
    const snapshot = scope.value, revision = generation
    if (!snapshot || !runtimeMode.value || !target.value || busy.value || loading.value || historyLoading.value || taskLoading.value) return
    await loadObservations()
    if (!same(snapshot, revision) || busy.value || historyLoading.value || taskLoading.value) return
    await Promise.all([historyBrowsing ? undefined : loadHistory(), refreshCurrentTask()])
  }
  function startAutoRefresh() {
    if (!runtimeMode.value || autoRefreshTimer !== undefined) return
    autoRefreshTimer = setInterval(() => { void refreshReadback() }, 10_000)
  }
  const canCollect = computed(() => !!target.value && !!scope.value && observations.value !== null && !error.value && !blocked() && !busy.value && !consumed.value
    && !recoveryAvailable.value && canRequestV2NativeCollection('ac-mesh-link', target.value.deviceId, target.value.addressId))
  async function collect() {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!snapshot || !selected || !canCollect.value) return
    busy.value = true; error.value = ''; feedback.value = ''
    try {
      const result = await requestV2NativeCollection({ operation: 'ac-mesh-link', deviceId: selected.deviceId, addressId: selected.addressId }) as NativeAcMeshCollectionResult
      if (!same(snapshot, revision)) return
      consumed.value = true
      recoveryAvailable.value = result.status === 'unconfirmed'
      feedback.value = result.status === 'observed' ? '已确认持久化观测' : result.status === 'raw_only' ? '仅保留原始数据，未确认解析' : '采集结果未确认，请核对任务中心'
      await loadObservations()
      if (!same(snapshot, revision)) return
      if (runtimeMode.value) { await loadHistory(); if (same(snapshot, revision)) await refreshCurrentTask() }
      if (!same(snapshot, revision)) return
      evidence.value = {
        task_id: evidenceId(result.task_id),
        session_id: evidenceId(result.session_id),
        fact_count: evidenceFacts(result.fact_count ?? result.count ?? (result.status === 'observed' ? observations.value?.length : null)),
        raw_receipt_sha256: evidenceDigest(result.raw_receipt_sha256),
      }
    } catch (cause) { if (same(snapshot, revision)) { consumed.value = true; recoveryAvailable.value = true; error.value = String(cause) } }
    finally { if (same(snapshot, revision)) busy.value = false }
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
    if (runtimeMode.value && same(snapshot, revision)) { await loadHistory(); if (same(snapshot, revision)) await refreshCurrentTask() }
  }
  watch(() => { const value=binding.value; return value ? [value.siteId,value.launchId,runtimeMode.value].join('/') : '' }, () => { resetCatalog(); if (runtimeMode.value) void loadControllers() }, { immediate: true })
  watch(() => { const value = scope.value; return value ? [value.siteId,value.launchId,value.deviceId,value.addressId].join('/') : '' }, () => { void loadTarget() }, { immediate: true })
  const remove = onPlatformRuntimeStatusChanged(() => { runtimeRevision.value++ })
  onBeforeUnmount(() => { remove(); resetCatalog(); reset() })
  return { target, observations, evidence, error, feedback, busy, loading, canCollect, collect, loadObservations, refreshAfterBatch, runtimeMode,
    controllers, addresses, controllerId, addressId, search, cursor, catalogLoading, catalogError, loadControllers, selectController,
    historyItems, historyFacts, historyLoading, historyCursor, historyError, loadHistory, currentTask, taskLoading, taskError, stopCurrentTask, recoveryAvailable, recoverCurrent,
    loadingRawTaskId, rawError, rawEvidence, loadRaw, refreshReadback }
}
