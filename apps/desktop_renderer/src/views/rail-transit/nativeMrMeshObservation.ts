import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { apiRequest } from '../../api/client'
import { getIntegerCatalogDevice, listIntegerCatalogDevices, validIntegerId, type IntegerCatalogDevice, type IntegerCatalogDeviceDetail, type IntegerWireId } from '../../api/v2IntegerCatalog'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { getPlatformRuntimeStatus, getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { canRequestV2NativeCollection, requestV2NativeCollection } from '../../platform/v2NativeCollection'

interface Target { deviceId: string; addressId: string; name: string; address: string; role: string }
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
  operation: 'MR_MESH_LINK'
  evidence: 'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED'
  items: MrMeshHistoryItem[]
  has_more: boolean
}

const operation = 'mr-mesh-link' as const
const historyOperation = 'MR_MESH_LINK' as const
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

export function useNativeMrMeshObservation(enabled: () => boolean, blocked: () => boolean) {
  const target = ref<Target>(), observations = ref<MrMeshObservation[] | null>(null), error = ref(''), feedback = ref('')
  const busy = ref(false), loading = ref(false), consumed = ref(false), runtimeRevision = ref(0)
  const devices = ref<IntegerCatalogDevice[]>([]), addresses = ref<IntegerCatalogDeviceDetail['addresses']['items']>([])
  const deviceId = ref(''), addressId = ref(''), search = ref(''), cursor = ref<IntegerWireId | null>(null), catalogLoading = ref(false), catalogError = ref('')
  let catalogRequest: AbortController | undefined
  let catalogGeneration = 0
  let request: AbortController | undefined
  let generation = 0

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

  function reset() {
    generation++; request?.abort(); request = undefined
    target.value = undefined; observations.value = null; error.value = ''; feedback.value = ''; busy.value = false; loading.value = false
    consumed.value = false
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
        || detail.device.kind !== 'mr' || !item || !['PRIMARY', 'BACKUP'].includes(item.role) || detail.addresses.has_more) {
        throw new Error('MR 管理地址与已批准范围不一致')
      }
      target.value = { deviceId: snapshot.deviceId, addressId: snapshot.addressId, name: detail.device.name, address: item.address, role: item.role }
      await loadHistory()
    } catch (cause) {
      if (same(snapshot, revision) && !controller.signal.aborted) error.value = String(cause)
    } finally {
      if (same(snapshot, revision)) loading.value = false
    }
  }

  async function loadHistory() {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!snapshot || !selected) return
    const controller = request = new AbortController()
    const before = BigInt(Date.now()) * 1_000_000n, from = before - 24n * 60n * 60n * 1_000_000_000n
    try {
      const page = await apiRequest<MrMeshHistoryResponse>('/api/v2/integer/history-index/mr-mesh?' + new URLSearchParams({
        site_id: snapshot.siteId, requested_launch_id: snapshot.launchId, device_id: selected.deviceId,
        address_id: selected.addressId, role: selected.role, from_ns: from.toString(), before_ns: before.toString(), limit: '8',
      }), { signal: controller.signal, coalesce: false })
      if (!same(snapshot, revision) || controller.signal.aborted) return
      if (String(page.site_id) !== snapshot.siteId || page.launch_id !== snapshot.launchId || String(page.device_id) !== selected.deviceId
        || String(page.address_id) !== selected.addressId || page.role !== selected.role || page.operation !== historyOperation
        || page.evidence !== 'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED' || !Array.isArray(page.items) || page.items.length > 8
        || typeof page.has_more !== 'boolean' || page.items.some(item => !validWireId(item.task_id) || !validWireId(item.session_id)
          || !validWireId(item.received_ns) || !Array.isArray(item.observations) || item.observations.length > 256
          || item.observations.some(observation => !validObservation(observation)))) {
        throw new Error('MR Mesh-Link History 事实范围无效，未显示数据')
      }
      observations.value = page.items.flatMap(item => item.observations.map(observation => ({
        ...observation, received_ns: String(item.received_ns), task_id: String(item.task_id), session_id: String(item.session_id),
      })))
      if (!runtimeMode.value && page.items.length > 0) consumed.value = true
    } catch (cause) {
      if (same(snapshot, revision) && !controller.signal.aborted) error.value = String(cause)
    }
  }

  const canCollect = computed(() => !!target.value && !!scope.value && observations.value !== null && !error.value
    && !blocked() && !busy.value && !consumed.value && canRequestV2NativeCollection(operation, target.value.deviceId, target.value.addressId))

  async function collect() {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!snapshot || !selected || !canCollect.value) return
    busy.value = true; error.value = ''; feedback.value = ''
    try {
      const result = await requestV2NativeCollection({ operation, deviceId: selected.deviceId, addressId: selected.addressId })
      if (!same(snapshot, revision)) return
      consumed.value = !runtimeMode.value
      feedback.value = result.status === 'observed' ? '已确认持久化观测' : result.status === 'raw_only' ? '仅保留原始数据，未确认解析' : '采集结果未确认，请核对任务中心'
      await loadHistory()
    } catch (cause) {
      if (same(snapshot, revision)) { consumed.value = !runtimeMode.value; error.value = String(cause) }
    } finally {
      if (same(snapshot, revision)) busy.value = false
    }
  }

  watch(() => { const value = binding.value; return value ? [value.siteId, value.launchId, runtimeMode.value].join('/') : '' }, () => {
    resetCatalog(); if (runtimeMode.value) void loadDevices()
  }, { immediate: true })
  watch(() => { const value = scope.value; return value ? [value.siteId, value.launchId, value.deviceId, value.addressId].join('/') : '' }, () => {
    void loadTarget()
  }, { immediate: true })
  const remove = onPlatformRuntimeStatusChanged(() => { runtimeRevision.value++ })
  onBeforeUnmount(() => { remove(); resetCatalog(); reset() })
  return { target, observations, error, feedback, busy, loading, canCollect, collect, loadHistory, runtimeMode, devices, addresses,
    deviceId, addressId, search, cursor, catalogLoading, catalogError, loadDevices, selectDevice }
}
