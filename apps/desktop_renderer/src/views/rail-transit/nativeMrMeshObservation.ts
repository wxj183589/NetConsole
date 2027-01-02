import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { apiRequest } from '../../api/client'
import { cancelIntegerFiniteTask, getIntegerUnattendedTasks, type IntegerUnattendedScope } from '../../api/v2IntegerUnattended'
import { getV2CollectionHistory, getV2CollectionHistoryRawEvidence, getV2PersistedTaskRawEvidence, type V2CollectionHistoryItem } from '../../api/v2CollectionHistory'
import { getIntegerCatalogDevice, listIntegerCatalogDevices, validIntegerId, type IntegerCatalogDevice, type IntegerCatalogDeviceDetail, type IntegerWireId } from '../../api/v2IntegerCatalog'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { getPlatformAdapter, getPlatformRuntimeStatus, getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { canRequestV2NativeCollection, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import type { V2MeshBatchResult } from '../../api/v2MeshBatch'

interface Target { deviceId: string; addressId: string; name: string; address: string; role: 'PRIMARY' | 'BACKUP' }
interface HistoryRange { fromNs: string; beforeNs: string }
export interface MrMeshObservation {
  received_ns: string
  task_id: string
  session_id: string
  peer_name: string
  peer_mac: string
  bssid: string
  interface: string
  reported_link_state: string
  rssi: number | null
  radio_mode: string
  reported_online_time: string | null
}

interface MrMeshHistoryItem {
  task_id: IntegerWireId
  session_id: IntegerWireId
  received_ns: IntegerWireId
  observations: Array<Omit<MrMeshObservation, 'received_ns' | 'task_id' | 'session_id'>>
}

interface MrMeshHistoryResponse {
  site_id: IntegerWireId
  launch_id: string
  device_id: IntegerWireId
  address_id: IntegerWireId
  role: 'PRIMARY' | 'BACKUP'
  from_ns: string
  before_ns: string
  operation: 'MR_MESH_LINK'
  evidence: 'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED'
  items: MrMeshHistoryItem[]
  has_more: boolean
  next_cursor: { received_ns: IntegerWireId; task_id: IntegerWireId } | null
}

export interface MrMeshTaskState {
  taskId: string
  sessionId: string
  state: 'ADMITTED' | 'DISPATCH_CLAIMED' | 'RUNNING' | 'COMPLETED' | 'RAW_ONLY' | 'FAILED' | 'CANCELLED' | 'DRAIN_UNCONFIRMED'
  outcome: 'OBSERVED' | 'RAW_ONLY' | 'FAILED' | 'CANCELLED' | 'DRAIN_UNCONFIRMED' | null
  factCount: number | null
  rawReceiptSha256: string | null
  individualCancelAvailable: boolean
}

const operation = 'mr-mesh-link' as const
const historyOperation = 'MR_MESH_LINK' as const
const historyHours = { '1h': 1, '6h': 6, '24h': 24 }

function validWireId(value: unknown): value is IntegerWireId {
  return typeof value === 'number'
    ? Number.isSafeInteger(value) && value > 0
    : typeof value === 'string' && validIntegerId(value)
}

function validObservation(value: unknown): value is MrMeshHistoryItem['observations'][number] {
  if (!value || typeof value !== 'object') return false
  const item = value as Record<string, unknown>
  return ['peer_name', 'peer_mac', 'bssid', 'interface', 'reported_link_state', 'radio_mode']
    .every(key => typeof item[key] === 'string')
    && (item.rssi === null || Number.isSafeInteger(item.rssi))
    && (item.reported_online_time === null || typeof item.reported_online_time === 'string')
}

function inHistoryRange(value: unknown, range: HistoryRange): boolean {
  return validWireId(value) && BigInt(value) >= BigInt(range.fromNs) && BigInt(value) < BigInt(range.beforeNs)
}

function parseLocalHistoryTime(value: string): number {
  const timestamp = Date.parse(value)
  if (!Number.isFinite(timestamp) || timestamp <= 0 || timestamp > 9_223_372_036_854) return NaN
  const local = new Date(timestamp - new Date(timestamp).getTimezoneOffset() * 60_000)
  // A skipped local time can parse successfully after rolling over into the next hour.
  return local.toISOString().startsWith(value) ? timestamp : NaN
}

function validCollectionHistoryItem(value: unknown, snapshot: { siteId: string; deviceId: string; addressId: string }): value is V2CollectionHistoryItem {
  if (!value || typeof value !== 'object') return false
  const item = value as V2CollectionHistoryItem
  return validWireId(item.task_id) && validWireId(item.session_id) && String(item.site_id) === snapshot.siteId
    && item.operation === historyOperation && (item.source_id === null || validWireId(item.source_id))
    && (item.generation_id === null || validWireId(item.generation_id))
    && String(item.device_id) === snapshot.deviceId && String(item.address_id) === snapshot.addressId
    && (item.role === 'PRIMARY' || item.role === 'BACKUP') && validWireId(item.observed_at_ns)
    && ['OBSERVED', 'RAW_ONLY', 'FAILED', 'CANCELLED', 'DRAIN_UNCONFIRMED'].includes(item.outcome)
    && (item.fact_count === null || Number.isSafeInteger(item.fact_count) && item.fact_count >= 0)
    && (item.raw_receipt_sha256 === null || /^[0-9a-f]{64}$/.test(item.raw_receipt_sha256))
    && (item.raw_file_id === null || /^[0-9a-f]{32}$/.test(item.raw_file_id))
    && (item.receipt_file_id === null || /^[0-9a-f]{32}$/.test(item.receipt_file_id))
    && (item.raw_locator === null || typeof item.raw_locator === 'string')
}

export function useNativeMrMeshObservation(enabled: () => boolean, blocked: () => boolean) {
  const target = ref<Target>(), observations = ref<MrMeshObservation[] | null>(null), error = ref(''), feedback = ref('')
  const busy = ref(false), collecting=ref(false),stopping=ref(false), loading = ref(false), consumed = ref(false), runtimeRevision = ref(0)
  const devices = ref<IntegerCatalogDevice[]>([]), addresses = ref<IntegerCatalogDeviceDetail['addresses']['items']>([])
  const deviceId = ref(''), addressId = ref(''), search = ref(''), cursor = ref<IntegerWireId | null>(null), catalogLoading = ref(false), catalogError = ref('')
  const historyItems = ref<V2CollectionHistoryItem[]>([]), historyLoading = ref(false)
  const historyPreset = ref<keyof typeof historyHours | 'custom'>('24h'), historyStart = ref(''), historyEnd = ref('')
  const taskReadConfirmed = ref(false)
  const historyError = ref(''), historyRangeLabel = ref(''), taskHistoryHasMore = ref(false)
  const taskHistoryLoading = ref(false), taskHistoryCursor = ref<{ observedNs: string; taskId: string } | null>(null)
  const historyHasMore = ref(false), historyCursor = ref<{ receivedNs: string; taskId: string } | null>(null)
  const currentTask = ref<MrMeshTaskState | null>(null), taskLoading = ref(false), taskError = ref('')
  const recoveryAvailable = ref(false)
  const rawLoading = ref(false), rawError = ref(''), rawEvidence = ref<{ taskId: string; text: string } | null>(null)
  let catalogRequest: AbortController | undefined
  let catalogGeneration = 0
  let request: AbortController | undefined
  let generation = 0
  let historyRange: HistoryRange | undefined
  let historyRequest: AbortController | undefined
  let taskHistoryRequest: AbortController | undefined
  let rawRequest: AbortController | undefined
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
    return !!binding.value && getRuntimeConfig().v2RuntimeCollectionOperations?.includes(operation) === true
  })
  const scope = computed(() => {
    const active = binding.value
    if (!active) return undefined
    if (runtimeMode.value) {
      return deviceId.value && addressId.value && addresses.value.some(item => String(item.address_id) === addressId.value)
        ? { ...active, deviceId: deviceId.value, addressId: addressId.value } : undefined
    }
    const approved = getRuntimeConfig().v2NativeCollectionScopes?.filter(row => row.operation === operation) || []
    return approved.length === 1 ? { ...active, deviceId: approved[0].deviceId, addressId: approved[0].addressId } : undefined
  })
  function resetCatalog() {
    catalogGeneration++; catalogRequest?.abort(); catalogRequest = undefined
    devices.value = []; addresses.value = []; deviceId.value = ''; addressId.value = ''; cursor.value = null
    search.value = ''; catalogLoading.value = false; catalogError.value = ''
  }
  const sameCatalog = (snapshot: NonNullable<typeof binding.value>, revision: number) => runtimeMode.value
    && revision === catalogGeneration && binding.value?.siteId === snapshot.siteId && binding.value.launchId === snapshot.launchId

  async function loadDevices(next = false) {
    const snapshot = binding.value
    if (!runtimeMode.value || !snapshot || (next && cursor.value === null)) return
    catalogRequest?.abort()
    const revision = ++catalogGeneration, controller = catalogRequest = new AbortController()
    const after = next ? cursor.value ?? undefined : undefined
    deviceId.value = ''; addressId.value = ''; addresses.value = []; devices.value = []; cursor.value = null; catalogError.value = ''
    catalogLoading.value = true
    try {
      const page = await listIntegerCatalogDevices(snapshot.siteId, {
        limit: 100, afterId: after, kind: 'mr', signal: controller.signal,
        ...(search.value.trim() ? { search: { field: 'name' as const, value: search.value.trim() } } : {}),
      })
      if (!sameCatalog(snapshot, revision) || controller.signal.aborted) return
      if (String(page.site_id) !== snapshot.siteId || page.launch_id !== snapshot.launchId || !Array.isArray(page.items)
        || page.items.length > 100 || page.has_more !== (page.next_cursor !== null)
        || page.items.some(row => !validWireId(row.device_id) || row.kind !== 'mr')
        || (page.next_cursor !== null && (!validWireId(page.next_cursor) || after !== undefined && BigInt(page.next_cursor) <= BigInt(after)))) {
        throw new Error('MR 目录分页范围无效')
      }
      devices.value = page.items.filter(row => !row.retired)
      cursor.value = page.next_cursor
    } catch (cause) {
      if (sameCatalog(snapshot, revision) && !controller.signal.aborted) catalogError.value = String(cause)
    } finally {
      if (sameCatalog(snapshot, revision)) catalogLoading.value = false
    }
  }

  async function selectDevice(value: string) {
    const snapshot = binding.value
    if (!runtimeMode.value || !snapshot || !devices.value.some(row => String(row.device_id) === value)) return
    catalogRequest?.abort()
    const revision = ++catalogGeneration, controller = catalogRequest = new AbortController()
    deviceId.value = value; addressId.value = ''; addresses.value = []; catalogError.value = ''; catalogLoading.value = true
    try {
      const detail = await getIntegerCatalogDevice(snapshot.siteId, value, { signal: controller.signal })
      if (!sameCatalog(snapshot, revision) || controller.signal.aborted || deviceId.value !== value) return
      if (String(detail.site_id) !== snapshot.siteId || detail.launch_id !== snapshot.launchId || String(detail.device.device_id) !== value
        || detail.device.kind !== 'mr' || detail.device.retired || detail.addresses.has_more
        || detail.addresses.items.some(item => !validWireId(item.address_id))) throw new Error('MR 管理地址目录不完整或范围变化')
      addresses.value = detail.addresses.items.filter(item => ['PRIMARY', 'BACKUP'].includes(item.role))
      if (addresses.value.length === 1) addressId.value = String(addresses.value[0].address_id)
    } catch (cause) {
      if (sameCatalog(snapshot, revision) && !controller.signal.aborted) catalogError.value = String(cause)
    } finally {
      if (sameCatalog(snapshot, revision)) catalogLoading.value = false
    }
  }

  const same = (snapshot: NonNullable<typeof scope.value>, revision: number) => revision === generation
    && scope.value?.siteId === snapshot.siteId && scope.value.launchId === snapshot.launchId
    && scope.value.deviceId === snapshot.deviceId && scope.value.addressId === snapshot.addressId

  function clearRaw() {
    rawRequest?.abort(); rawRequest = undefined
    rawLoading.value = false; rawError.value = ''; rawEvidence.value = null
  }

  function clearHistory() {
    historyRequest?.abort(); historyRequest = undefined; historyRange = undefined
    taskHistoryRequest?.abort(); taskHistoryRequest = undefined
    historyLoading.value = false; historyError.value = ''; historyRangeLabel.value = ''
    historyHasMore.value = false; historyCursor.value = null; taskHistoryHasMore.value = false
    taskHistoryLoading.value = false; taskHistoryCursor.value = null; historyItems.value = []
    if (observations.value !== null) observations.value = []
    clearRaw()
  }

  watch([historyPreset, historyStart, historyEnd], clearHistory, { flush: 'sync' })

  function reset() {
    if (autoRefreshTimer !== undefined) { clearInterval(autoRefreshTimer); autoRefreshTimer = undefined }
    stopCollectionPoll();taskRequest?.abort();stopRequest?.abort();taskRequest=stopRequest=undefined
    collecting.value=false;stopping.value=false;taskLoading.value=false
    generation++; request?.abort(); request = undefined
    clearHistory()
    target.value = undefined; observations.value = null; error.value = ''; feedback.value = ''; busy.value = false; loading.value = false
    taskReadConfirmed.value = false
    consumed.value = false; currentTask.value = null; taskError.value = ''; recoveryAvailable.value = false
  }

  async function loadTarget() {
    reset()
    const snapshot = scope.value
    if (!snapshot) return
    const revision = generation, controller = request = new AbortController()
    loading.value = true
    try {
      const detail = await getIntegerCatalogDevice(snapshot.siteId, snapshot.deviceId, { signal: controller.signal })
      if (!same(snapshot, revision) || controller.signal.aborted) return
      const item = detail.addresses.items.find(row => String(row.address_id) === snapshot.addressId)
      if (String(detail.site_id) !== snapshot.siteId || detail.launch_id !== snapshot.launchId || String(detail.device.device_id) !== snapshot.deviceId
        || detail.device.kind !== 'mr' || !item || (item.role !== 'PRIMARY' && item.role !== 'BACKUP') || detail.addresses.has_more) {
        throw new Error('MR 管理地址与已批准范围不一致')
      }
      target.value = { deviceId: snapshot.deviceId, addressId: snapshot.addressId, name: detail.device.name, address: item.address, role: item.role }
      await loadHistory()
      await refreshCurrentTask()
      startAutoRefresh()
    } catch (cause) {
      if (same(snapshot, revision) && !controller.signal.aborted) error.value = String(cause)
    } finally {
      if (same(snapshot, revision)) loading.value = false
    }
  }

  async function loadHistory(next = false) {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!snapshot || !selected) return
    const cursor = next ? historyCursor.value : null
    if (next && !cursor) return
    historyRequest?.abort()
    historyLoading.value = false
    let window = historyRange
    let label = historyRangeLabel.value
    if (!next) {
      const preset = historyPreset.value
      const end = preset === 'custom' ? parseLocalHistoryTime(historyEnd.value) : Date.now() + 1
      const start = preset === 'custom' ? parseLocalHistoryTime(historyStart.value) : end - historyHours[preset] * 3_600_000
      if (!Number.isFinite(start) || !Number.isFinite(end) || start <= 0 || end > 9_223_372_036_854
        || end <= start || end - start > 31 * 86_400_000) {
        historyError.value = '请选择有效的历史时间范围（最长 31 天）。'
        return
      }
      window = { fromNs: String(BigInt(start) * 1_000_000n), beforeNs: String(BigInt(end) * 1_000_000n) }
      label = new Date(start).toLocaleString() + ' 至 ' + new Date(end).toLocaleString()
    }
    if (!window) return
    const controller = historyRequest = new AbortController()
    historyLoading.value = true; historyError.value = ''
    try {
      const params: Record<string, string> = {
        site_id: snapshot.siteId, requested_launch_id: snapshot.launchId, device_id: selected.deviceId,
        address_id: selected.addressId, role: selected.role, from_ns: window.fromNs, before_ns: window.beforeNs, limit: '8',
      }
      if (cursor) { params.after_ns = cursor.receivedNs; params.after_task_id = cursor.taskId }
      const page = await apiRequest<MrMeshHistoryResponse>('/api/v2/integer/history-index/mr-mesh?' + new URLSearchParams(params), { signal: controller.signal, coalesce: false })
      if (!same(snapshot, revision) || controller.signal.aborted) return
      if (String(page.site_id) !== snapshot.siteId || page.launch_id !== snapshot.launchId || String(page.device_id) !== selected.deviceId
        || String(page.address_id) !== selected.addressId || page.role !== selected.role || page.operation !== historyOperation
        || page.from_ns !== window.fromNs || page.before_ns !== window.beforeNs
        || page.evidence !== 'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED' || !Array.isArray(page.items) || page.items.length > 8
        || typeof page.has_more !== 'boolean' || page.has_more !== (page.next_cursor !== null)
        || (page.next_cursor !== null && (!validWireId(page.next_cursor.received_ns) || !validWireId(page.next_cursor.task_id)))
        || (page.has_more && (!page.items.length || String(page.items[page.items.length - 1].received_ns) !== String(page.next_cursor?.received_ns)
          || String(page.items[page.items.length - 1].task_id) !== String(page.next_cursor?.task_id)))
        || page.items.some(item => !validWireId(item.task_id) || !validWireId(item.session_id)
          || !inHistoryRange(item.received_ns, window) || !Array.isArray(item.observations) || item.observations.length > 256
          || item.observations.some(observation => !validObservation(observation)))) {
        throw new Error('MR Mesh-Link History 事实范围无效，未显示数据')
      }
      let lastTime = cursor ? BigInt(cursor.receivedNs) : -1n
      let lastTask = cursor ? BigInt(cursor.taskId) : -1n
      for (const item of page.items) {
        const time = BigInt(item.received_ns), task = BigInt(item.task_id)
        if (time < lastTime || (time === lastTime && task <= lastTask))
          throw new Error('MR Mesh-Link 历史续页重复或顺序异常，请重试。')
        lastTime = time
        lastTask = task
      }
      const pageObservations = page.items.flatMap(item => item.observations.map(observation => ({
        ...observation, received_ns: String(item.received_ns), task_id: String(item.task_id), session_id: String(item.session_id),
      })))
      // Only the first page refreshes the separate all-source task list.
      // Publish both views and their time window after both reads validate.
      if (!next) {
        const history = await getV2CollectionHistory({ siteId: snapshot.siteId, launchId: snapshot.launchId, operation: historyOperation,
          deviceId: selected.deviceId, addressId: selected.addressId, role: selected.role }, {
          afterObservedAtNs: window.fromNs, beforeObservedAtNs: window.beforeNs, limit: 100, signal: controller.signal,
        })
        if (!same(snapshot, revision) || controller.signal.aborted) return
        if (String(history.site_id) !== snapshot.siteId || history.launch_id !== snapshot.launchId || history.operation !== historyOperation
          || String(history.device_id) !== selected.deviceId || String(history.address_id) !== selected.addressId
          || history.evidence !== 'COMMITTED_RAW_AND_CURRENT_INDEX' || !Array.isArray(history.items) || history.items.length > 100
          || history.items.some(item => !validCollectionHistoryItem(item, snapshot) || item.role !== selected.role
            || !inHistoryRange(item.observed_at_ns, window))) {
          throw new Error('MR Mesh-Link Tasks / Raw History 范围无效，未显示数据')
        }
        const nextTaskCursor = history.next_cursor ?? null
        if (nextTaskCursor !== null && (!validWireId(nextTaskCursor.observed_at_ns) || !validWireId(nextTaskCursor.task_id)
          || !history.items.length
          || String(history.items[history.items.length - 1].observed_at_ns) !== String(nextTaskCursor.observed_at_ns)
          || String(history.items[history.items.length - 1].task_id) !== String(nextTaskCursor.task_id))) {
          throw new Error('MR Mesh-Link Tasks / Raw History 续页游标无效，未显示数据')
        }
        clearRaw()
        historyRange = window
        historyRangeLabel.value = label
        historyItems.value = history.items
        taskHistoryCursor.value = nextTaskCursor === null ? null : {
          observedNs: String(nextTaskCursor.observed_at_ns), taskId: String(nextTaskCursor.task_id),
        }
        taskHistoryHasMore.value = nextTaskCursor !== null
      }
      observations.value = next ? [...(observations.value ?? []), ...pageObservations] : pageObservations
      historyHasMore.value = page.has_more
      historyCursor.value = page.has_more && page.next_cursor
        ? { receivedNs: String(page.next_cursor.received_ns), taskId: String(page.next_cursor.task_id) } : null
      if (!runtimeMode.value && page.items.length > 0) consumed.value = true
    } catch (cause) {
      if (same(snapshot, revision) && !controller.signal.aborted) historyError.value = String(cause)
    } finally {
      if (same(snapshot, revision) && historyRequest === controller) historyLoading.value = false
    }
  }

  async function loadMoreHistory() {
    if (!historyHasMore.value || historyLoading.value) return
    await loadHistory(true)
  }

  async function loadMoreTaskHistory() {
    const snapshot = scope.value, selected = target.value, revision = generation
    const window = historyRange, cursor = taskHistoryCursor.value
    if (!snapshot || !selected || !window || !cursor || taskHistoryLoading.value) return
    taskHistoryRequest?.abort()
    const controller = taskHistoryRequest = new AbortController()
    taskHistoryLoading.value = true; historyError.value = ''
    try {
      const page = await getV2CollectionHistory({
        siteId: snapshot.siteId, launchId: snapshot.launchId, operation: historyOperation,
        deviceId: selected.deviceId, addressId: selected.addressId, role: selected.role,
      }, {
        afterObservedAtNs: cursor.observedNs, afterTaskId: cursor.taskId,
        beforeObservedAtNs: window.beforeNs, limit: 100, signal: controller.signal,
      })
      if (!same(snapshot, revision) || controller.signal.aborted) return
      const nextTaskCursor = page.next_cursor ?? null
      if (String(page.site_id) !== snapshot.siteId || page.launch_id !== snapshot.launchId
        || page.operation !== historyOperation || String(page.device_id) !== selected.deviceId
        || String(page.address_id) !== selected.addressId || page.evidence !== 'COMMITTED_RAW_AND_CURRENT_INDEX'
        || !Array.isArray(page.items) || page.items.length > 100
        || page.items.some(item => !validCollectionHistoryItem(item, snapshot) || item.role !== selected.role
          || !inHistoryRange(item.observed_at_ns, window))
        || (nextTaskCursor !== null && (!validWireId(nextTaskCursor.observed_at_ns) || !validWireId(nextTaskCursor.task_id)
          || !page.items.length
          || String(page.items[page.items.length - 1].observed_at_ns) !== String(nextTaskCursor.observed_at_ns)
          || String(page.items[page.items.length - 1].task_id) !== String(nextTaskCursor.task_id)))) {
        throw new Error('MR Mesh-Link Tasks / Raw History 续页范围无效，未显示数据')
      }
      let lastTime = BigInt(cursor.observedNs), lastTask = BigInt(cursor.taskId)
      for (const item of page.items) {
        const time = BigInt(item.observed_at_ns), task = BigInt(item.task_id)
        if (time < lastTime || (time === lastTime && task <= lastTask)) {
          throw new Error('MR Mesh-Link Tasks / Raw History 续页重复或顺序异常，请重试。')
        }
        lastTime = time; lastTask = task
      }
      historyItems.value = [...historyItems.value, ...page.items]
      taskHistoryCursor.value = nextTaskCursor === null ? null : {
        observedNs: String(nextTaskCursor.observed_at_ns), taskId: String(nextTaskCursor.task_id),
      }
      taskHistoryHasMore.value = nextTaskCursor !== null
    } catch (cause) {
      if (same(snapshot, revision) && !controller.signal.aborted) historyError.value = String(cause)
    } finally {
      if (same(snapshot, revision) && taskHistoryRequest === controller) taskHistoryLoading.value = false
    }
  }

  async function refreshCurrentTask() {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!snapshot || !selected) return
    taskRequest?.abort();const controller=taskRequest=new AbortController()
    taskLoading.value = true; taskError.value = ''
    try {
      const tasks = await getIntegerUnattendedTasks({ siteId: snapshot.siteId, launchId: snapshot.launchId } satisfies IntegerUnattendedScope,controller.signal)
      if (!same(snapshot, revision)||taskRequest!==controller||controller.signal.aborted) return
      const run = tasks.other_runs.find(item => item.owner === 'mr_mesh_link')
      const task = tasks.mesh_tasks!==undefined
        ? tasks.mesh_tasks.find(item => item.operation === 'MR_MESH_LINK' && String(item.target.device_id)===selected.deviceId
          && String(item.target.address_id)===selected.addressId && item.target.address===selected.address && item.target.role===selected.role)
        : runtimeMode.value?undefined:run?.tasks.find(item => item.operation === 'MR_MESH_LINK')
      taskReadConfirmed.value = true
      currentTask.value = task ? {
        taskId: String(task.task_id), sessionId: String(task.session_id), state: task.state, outcome: task.outcome,
        factCount: task.fact_count,
        rawReceiptSha256: historyItems.value.find(item => item.task_id === String(task.task_id)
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
        taskId: task.taskId, sessionId: task.sessionId, operation: 'MR_MESH_LINK',
      },controller.signal)
      if (!same(snapshot, revision)||controller.signal.aborted) return
      await refreshCurrentTask()
      if(!same(snapshot,revision)||controller.signal.aborted)return
      if(result.drain==='DRAINED')feedback.value='MR Mesh-Link 任务已停止并完成排空'
      else if(collecting.value||!currentTask.value||currentTask.value.taskId===task.taskId&&
        !['COMPLETED','RAW_ONLY','FAILED','CANCELLED'].includes(currentTask.value.state))
        feedback.value='MR Mesh-Link 已请求停止，仍在排空；请稍后读取状态'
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
      if (!recover) throw new Error('当前桌面运行时未提供 MR Mesh-Link 恢复入口')
      const result = await recover({ operation, deviceId: selected.deviceId, addressId: selected.addressId })
      if (!same(snapshot, revision)) return
      if (result.status === 'drained') {
        recoveryAvailable.value = false
        feedback.value = 'MR Mesh-Link 已恢复并确认排空'
        await loadHistory()
        await refreshCurrentTask()
      } else {
        feedback.value = 'MR Mesh-Link 排空仍未确认，请保留现有 Raw / History 证据，不要重复采集'
      }
    } catch (cause) {
      if (same(snapshot, revision)) taskError.value = String(cause)
    } finally {
      if (same(snapshot, revision)) busy.value = false
    }
  }

  async function loadRaw(item: V2CollectionHistoryItem) {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!snapshot || !selected || !item.raw_receipt_sha256 || !historyItems.value.includes(item)) return
    clearRaw()
    const controller = rawRequest = new AbortController()
    rawLoading.value = true
    try {
      const rawScope = { siteId: snapshot.siteId, launchId: snapshot.launchId }
      const payload = item.outcome === 'FAILED'
        ? await getV2PersistedTaskRawEvidence(rawScope, item.task_id, item.session_id, item.raw_receipt_sha256, controller.signal)
        : await getV2CollectionHistoryRawEvidence(rawScope, item.task_id, item.raw_receipt_sha256, controller.signal)
      if (!same(snapshot, revision) || controller.signal.aborted) return
      rawEvidence.value = { taskId: item.task_id, text: new TextDecoder().decode(payload) }
    } catch (cause) {
      if (same(snapshot, revision) && !controller.signal.aborted) rawError.value = String(cause)
    } finally {
      if (same(snapshot, revision) && rawRequest === controller) rawLoading.value = false
    }
  }

  async function refreshReadback() {
    if (!runtimeMode.value || !target.value || busy.value || loading.value || historyLoading.value || taskLoading.value) return
    await refreshCurrentTask()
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
  const canCollect = computed(() => !!target.value && !!scope.value && !loading.value && !error.value
    && (runtimeMode.value ? taskReadConfirmed.value : observations.value !== null)
    && !blocked() && !busy.value && !consumed.value && !recoveryAvailable.value
    && (!runtimeMode.value || !currentTask.value || (!currentTask.value.individualCancelAvailable
      && !['ADMITTED', 'DISPATCH_CLAIMED', 'RUNNING'].includes(currentTask.value.state)))
    && canRequestV2NativeCollection(operation, target.value.deviceId, target.value.addressId))

  async function collect() {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!snapshot || !selected || !canCollect.value) return
    busy.value=true;collecting.value=true;error.value='';feedback.value='';startCollectionPoll()
    try {
      const result = await requestV2NativeCollection({ operation, deviceId: selected.deviceId, addressId: selected.addressId })
      if (!same(snapshot, revision)) return
      consumed.value = !runtimeMode.value
      recoveryAvailable.value = result.status === 'unconfirmed'
      feedback.value = result.status === 'observed' ? '已确认持久化观测' : result.status === 'raw_only' ? '仅保留原始数据，未确认解析' : '采集结果未确认，请核对任务中心'
      if(!runtimeMode.value)await loadHistory()
      await refreshCurrentTask()
    } catch (cause) {
      if (same(snapshot, revision)) { consumed.value = !runtimeMode.value; recoveryAvailable.value = true; error.value = String(cause) }
    } finally {
      if (same(snapshot, revision)) {collecting.value=false;stopCollectionPoll();busy.value=stopping.value}
    }
  }

  async function refreshAfterBatch(result: V2MeshBatchResult): Promise<void> {
    const selected = target.value
    if (!selected || !result.items.some(item => String(item.device_id) === selected.deviceId
      && String(item.address_id) === selected.addressId
      && (item.status === 'observed' || item.status === 'raw_only'))) return
    await refreshCurrentTask()
  }

  watch(() => { const value = binding.value; return value ? [value.siteId, value.launchId, runtimeMode.value].join('/') : '' }, () => {
    resetCatalog(); if (runtimeMode.value) void loadDevices()
  }, { immediate: true })
  watch(() => { const value = scope.value; return value ? [value.siteId, value.launchId, value.deviceId, value.addressId].join('/') : '' }, () => {
    void loadTarget()
  }, { immediate: true })
  const remove = onPlatformRuntimeStatusChanged(() => { runtimeRevision.value++ })
  onBeforeUnmount(() => { remove(); resetCatalog(); reset() })
  return { target, observations, error, feedback, busy, collecting, stopping, loading, canCollect, collect, loadHistory, loadMoreHistory, refreshAfterBatch, runtimeMode, devices, addresses,
    deviceId, addressId, search, cursor, catalogLoading, catalogError, loadDevices, selectDevice, historyItems, historyLoading,
    historyPreset, historyStart, historyEnd, historyHasMore, historyError, historyRangeLabel, taskHistoryHasMore,
    taskHistoryLoading, loadMoreTaskHistory,
    currentTask, taskLoading, taskError, stopCurrentTask, recoveryAvailable, recoverCurrent, rawLoading, rawError, rawEvidence, loadRaw, refreshReadback }
}
