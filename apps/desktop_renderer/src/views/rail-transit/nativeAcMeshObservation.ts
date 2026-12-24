import { computed, ref, watch, onBeforeUnmount } from 'vue'
import { apiRequest } from '../../api/client'
import { getIntegerCatalogDevice, integerQuickPingIdText, listIntegerCatalogDevices, type IntegerCatalogDevice, type IntegerCatalogDeviceDetail, type IntegerWireId } from '../../api/v2IntegerCatalog'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { getRuntimeConfig, getPlatformRuntimeStatus, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { canRequestV2NativeCollection, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import type { V2MeshBatchResult } from '../../api/v2MeshBatch'

interface Target { deviceId: string; addressId: string; name: string; address: string; role: string }
interface Observation { received_ns: string; device_clock: string | null; local_ap_name: string; peer_name: string; peer_mac: string; local_mac: string; reported_state: string; rssi: number | null; rx_packets: string; tx_packets: string }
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
export function useNativeAcMeshObservation(enabled: () => boolean, blocked: () => boolean) {
  const target = ref<Target>(), observations = ref<Observation[] | null>(null), evidence = ref<NativeAcMeshEvidence | null>(null), error = ref(''), feedback = ref('')
  const busy = ref(false), loading = ref(false), consumed = ref(false), runtimeRevision = ref(0)
  const controllers = ref<IntegerCatalogDevice[]>([]), addresses = ref<IntegerCatalogDeviceDetail['addresses']['items']>([])
  const controllerId = ref(''), addressId = ref(''), search = ref(''), cursor = ref<IntegerWireId | null>(null), catalogLoading = ref(false), catalogError = ref('')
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
    generation++; request?.abort(); request = undefined
    target.value = undefined; observations.value = null; evidence.value = null; error.value = ''; feedback.value = ''; busy.value = false; loading.value = false; consumed.value = false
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
  const canCollect = computed(() => !!target.value && !!scope.value && observations.value !== null && !error.value && !blocked() && !busy.value && !consumed.value
    && canRequestV2NativeCollection('ac-mesh-link', target.value.deviceId, target.value.addressId))
  async function collect() {
    const snapshot = scope.value, selected = target.value, revision = generation
    if (!snapshot || !selected || !canCollect.value) return
    busy.value = true; error.value = ''; feedback.value = ''
    try {
      const result = await requestV2NativeCollection({ operation: 'ac-mesh-link', deviceId: selected.deviceId, addressId: selected.addressId }) as NativeAcMeshCollectionResult
      if (!same(snapshot, revision)) return
      consumed.value = true
      feedback.value = result.status === 'observed' ? '已确认持久化观测' : result.status === 'raw_only' ? '仅保留原始数据，未确认解析' : '采集结果未确认，请核对任务中心'
      await loadObservations()
      if (!same(snapshot, revision)) return
      evidence.value = {
        task_id: evidenceId(result.task_id),
        session_id: evidenceId(result.session_id),
        fact_count: evidenceFacts(result.fact_count ?? result.count ?? (result.status === 'observed' ? observations.value?.length : null)),
        raw_receipt_sha256: evidenceDigest(result.raw_receipt_sha256),
      }
    } catch (cause) { if (same(snapshot, revision)) { consumed.value = true; error.value = String(cause) } }
    finally { if (same(snapshot, revision)) busy.value = false }
  }
  async function refreshAfterBatch(result: V2MeshBatchResult): Promise<void> {
    const selected = target.value
    const item = result.items.find(item => String(item.device_id) === selected?.deviceId
      && String(item.address_id) === selected?.addressId
      && (item.status === 'observed' || item.status === 'raw_only'))
    if (!selected || !item) return
    evidence.value = {
      task_id: evidenceId(item.task_id),
      session_id: evidenceId(item.session_id),
      fact_count: evidenceFacts(item.fact_count ?? (item.status === 'observed' ? observations.value?.length : null)),
      raw_receipt_sha256: evidenceDigest(item.raw_receipt_sha256),
    }
    await loadObservations()
  }
  watch(() => { const value=binding.value; return value ? [value.siteId,value.launchId,runtimeMode.value].join('/') : '' }, () => { resetCatalog(); if (runtimeMode.value) void loadControllers() }, { immediate: true })
  watch(() => { const value = scope.value; return value ? [value.siteId,value.launchId,value.deviceId,value.addressId].join('/') : '' }, () => { void loadTarget() }, { immediate: true })
  const remove = onPlatformRuntimeStatusChanged(() => { runtimeRevision.value++ })
  onBeforeUnmount(() => { remove(); resetCatalog(); reset() })
  return { target, observations, evidence, error, feedback, busy, loading, canCollect, collect, loadObservations, refreshAfterBatch, runtimeMode, controllers, addresses, controllerId, addressId, search, cursor, catalogLoading, catalogError, loadControllers, selectController }
}
