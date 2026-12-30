<script setup lang="ts">
import { verifiedCursorTrail } from './verifiedCursorTrail'
import { computed, onUnmounted, ref, watch } from 'vue'

import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import {
  canRequestSwitchPortInventory, getSwitchPortInventory, requestSwitchPortInventoryCollection,
} from '../../api/v2SwitchPortInventory'
import type { SwitchPortInventoryItem, SwitchPortInventoryPage } from '../../api/v2SwitchPortInventoryScope'
import { collectSwitchLldp, getSwitchLldpCollectionStatus, getSwitchLldpPage } from '../../api/v2SwitchLldp'
import type { SwitchLldpAssociation, SwitchLldpCollectionResult, SwitchLldpPage, SwitchLldpScope } from '../../api/v2SwitchLldpScope'
import { getV2CollectionHistory, type V2CollectionHistoryItem, type V2CollectionHistoryPage } from '../../api/v2CollectionHistory'
import { readExactSwitchHistory, type PersistedTaskRow } from '../../api/v2PersistentTaskHistory'
import type { V2SwitchBatchResult } from '../../api/v2SwitchBatch'
import V2CollectionHistoryPanel from './V2CollectionHistoryPanel.vue'
import { getRuntimeConfig, getPlatformAdapter } from '../../platform/runtime'
import { canRequestV2NativeCollection, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import { displayInterfaceName } from '../../utils/interfaceName'

const props = defineProps<{
  siteId: IntegerWireId
  launchId: string
  deviceId: IntegerWireId
  addresses: { address_id: IntegerWireId; role: string; address: string }[]
  refreshToken?: number
  portsOnly?: boolean
  historyOnly?: boolean
  selectedAddressId?: string
  enrolledHistoryRead?: boolean
}>()

const addressId = ref('')
const selectedAddress = computed(() => props.addresses.find(address => String(address.address_id) === addressId.value))
const addressRole = computed(() => selectedAddress.value?.role)
const page = ref<SwitchLldpPage>()
const lldpCursors = ref<string[]>([])
const state = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
const continuationFailed = ref(false)
const refreshFailed = ref(false)
const collectionAvailable = ref(false)
const availabilityState = ref<'idle' | 'checking' | 'ready' | 'unavailable'>('idle')
const collecting = ref(false)
const collectionResult = ref<SwitchLldpCollectionResult | { status: 'observed' | 'raw_only'; count: null; reason?: undefined }>()
const lldpReadback = ref<{ state: 'pending' | 'confirmed' | 'unavailable'; previous: string | null }>()
const collectionUnconfirmed = ref(false)
const uncertainAddress = ref('')
const ordinaryPendingAddress = ref('')
const recoveryBusy = ref(false)
const recoveryMessage = ref('')
const ordinaryFailed = ref(false)
let recoveryGeneration = 0

const portPage = ref<SwitchPortInventoryPage>()
const lastPortPage = ref<SwitchPortInventoryPage>()
const portCompared = ref(false)
const portChanges = ref<{
  interfaceName: string
  field: string
  previous: string
  current: string
}[]>([])
const portState = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
const portError = ref('')
const portHistoryError = ref('')
const portCollectionAvailable = ref(false)
const portCollectionAvailabilityState = ref<'idle' | 'ready'>('idle')
const portCollecting = ref(false)
const portCollectionResult = ref<{ status: 'observed' | 'raw_only' | 'failed' | 'cancelled' | 'unconfirmed' }>()
const portReadback = ref<{ state: 'pending' | 'confirmed' | 'unavailable'; previous: string | null }>()
const portCollectionUnconfirmed = ref(false)
const portUncertainAddress = ref('')
const portPendingAddress = ref('')
const portRecoveryBusy = ref(false)
const portRecoveryMessage = ref('')
let portRecoveryGeneration = 0

const portHistoryRevision = ref(0)
const lldpHistoryRevision = ref(0)
const historyRevision = ref(0)
let request: AbortController | undefined
let collectionRequest: AbortController | undefined
let portRequest: AbortController | undefined
let portCollectionGeneration = 0

function currentScope(): SwitchLldpScope {
  return { siteId: props.siteId, launchId: props.launchId, deviceId: props.deviceId, addressId: addressId.value }
}

function ordinaryPortEnabled() {
  return getRuntimeConfig().v2RuntimeCollectionOperations?.includes('switch-port-inventory') === true
}

function ordinaryLldpEnabled() {
  return getRuntimeConfig().v2RuntimeCollectionOperations?.includes('switch-lldp') === true
}

function hasAddress() {
  return props.addresses.some(address => String(address.address_id) === addressId.value)
}

function reset() {
  request?.abort()
  request = undefined
  collectionRequest?.abort()
  collectionRequest = undefined
  portRequest?.abort()
  portRequest = undefined
  collectionAvailable.value = false
  availabilityState.value = 'idle'
  collecting.value = false
  collectionResult.value = undefined
  lldpReadback.value = undefined
  collectionUnconfirmed.value = !!addressId.value && uncertainAddress.value === addressId.value
  recoveryGeneration += 1
  recoveryBusy.value = false
  recoveryMessage.value = ''
  ordinaryFailed.value = false
  portPage.value = undefined
  portState.value = 'idle'
  portError.value = ''
  portHistoryError.value = ''
  portCollectionGeneration += 1
  portCollectionAvailable.value = false
  portCollectionAvailabilityState.value = 'idle'
  portCollecting.value = false
  portCollectionResult.value = undefined
  portReadback.value = undefined
  portCollectionUnconfirmed.value = !!addressId.value && portUncertainAddress.value === addressId.value
  portRecoveryGeneration += 1; portRecoveryBusy.value = false; portRecoveryMessage.value = ''
  lastPortPage.value = undefined
  portCompared.value = false
  portChanges.value = []
  page.value = undefined
  lldpCursors.value = []
  continuationFailed.value = false
  refreshFailed.value = false
  state.value = 'idle'
}

function portStatus(item: SwitchPortInventoryItem): string {
  return item.link_status || item.status || '未记录'
}

function portNeighbor(item: SwitchPortInventoryItem): string {
  const values = [item.neighbor_sysname, item.neighbor_interface, item.neighbor_mac, item.neighbor_ip]
  const reported = values.filter(value => value != null && value !== '')
  return reported.length ? reported.join(' · ') : '未记录'
}

const portFactLabels: Record<string, string> = {
  interface_name: '接口', link_status: '链路状态', protocol_status: '协议状态', description: '描述',
  speed: '速率', duplex: '双工', interface_type: '接口类型', port_status: '端口状态', pvid: 'PVID',
  vlan: 'VLAN', ip_address: 'IP 地址', mac_address: 'MAC 地址', status: '状态',
  module_model: '模块型号', module_serial_number: '模块序列号', module_vendor: '模块厂商',
  wavelength: '波长', transmission_distance: '传输距离', connector_type: '连接器类型',
  temperature: '温度', voltage: '电压', bias_current: '偏置电流', rx_power: 'Rx 光功率', tx_power: 'Tx 光功率',
  rx_low_alarm: 'Rx 低告警', rx_high_alarm: 'Rx 高告警', rx_low_warning: 'Rx 低预警', rx_high_warning: 'Rx 高预警',
  tx_low_alarm: 'Tx 低告警', tx_high_alarm: 'Tx 高告警', tx_low_warning: 'Tx 低预警', tx_high_warning: 'Tx 高预警',
  neighbor_sysname: 'LLDP 邻居名称', neighbor_interface: 'LLDP 邻居端口', neighbor_mac: 'LLDP 邻居 MAC', neighbor_ip: 'LLDP 邻居 IP',
}

const portHistoryFields = [
  'protocol_status', 'description', 'speed', 'duplex', 'interface_type', 'port_status', 'pvid', 'vlan',
  'ip_address', 'mac_address', 'status', 'module_model', 'module_serial_number', 'module_vendor',
  'wavelength', 'transmission_distance', 'connector_type', 'temperature', 'voltage', 'bias_current',
  'rx_power', 'tx_power', 'rx_low_alarm', 'rx_high_alarm', 'rx_low_warning', 'rx_high_warning',
  'tx_low_alarm', 'tx_high_alarm', 'tx_low_warning', 'tx_high_warning',
] as const satisfies readonly (keyof SwitchPortInventoryItem)[]
const portOpticalHistoryDeltaDb = 0.2

function portFactEntries(item: SwitchPortInventoryItem): { label: string; value: string }[] {
  return Object.entries(item).flatMap(([key, value]) => (
    value == null || value === '' || !portFactLabels[key]
      ? []
      : [{ label: portFactLabels[key], value }]
  ))
}

function lldpAssociationLabel(association: SwitchLldpAssociation | undefined): string {
  if (!association) return ''
  if (association.state === 'MAPPED') return '已按当前静态管理地址登记（' + association.role + '）'
  return ({
    UNMAPPED: '未登记管理地址',
    AMBIGUOUS: '管理地址关联有歧义',
    MISSING_IP: '邻居缺少管理 IP',
    INVALID_IP: '邻居管理 IP 无效',
  } as const)[association.state]
}

function portInterfaceKey(value: string): string {
  return displayInterfaceName(value).trim().toLocaleLowerCase()
}

function normalizedPortFact(value: string | null | undefined): string {
  return value?.trim() ?? ''
}

function opticalPowerValue(value: string): number | undefined {
  const match = value.match(/[-+]?(?:\d+(?:\.\d*)?|\.\d+)/)
  if (!match) return undefined
  const parsed = Number(match[0])
  return Number.isFinite(parsed) ? parsed : undefined
}

function portFactChanged(field: keyof SwitchPortInventoryItem, previous: string | null | undefined, current: string | null | undefined) {
  const previousValue = normalizedPortFact(previous)
  const currentValue = normalizedPortFact(current)
  if (previousValue === currentValue) return false
  if (field === 'rx_power' || field === 'tx_power') {
    const previousPower = opticalPowerValue(previousValue)
    const currentPower = opticalPowerValue(currentValue)
    if (previousPower !== undefined && currentPower !== undefined) {
      return Math.abs(currentPower - previousPower) >= portOpticalHistoryDeltaDb
    }
  }
  return true
}

function displayedPortFact(value: string | null | undefined): string {
  return normalizedPortFact(value) || '未记录'
}

function comparePortSnapshots(previous: SwitchPortInventoryPage, current: SwitchPortInventoryPage) {
  const previousByInterface = new Map(previous.items.map(item => [portInterfaceKey(item.interface_name), item]))
  const currentByInterface = new Map(current.items.map(item => [portInterfaceKey(item.interface_name), item]))
  const changes: typeof portChanges.value = []
  for (const before of previous.items) {
    const item = currentByInterface.get(portInterfaceKey(before.interface_name))
    if (!item) {
      changes.push({ interfaceName: before.interface_name, field: '端口记录', previous: portStatus(before), current: '未出现在当前快照' })
      continue
    }
    const previousStatus = portStatus(before)
    const currentStatus = portStatus(item)
    if (previousStatus !== currentStatus) {
      changes.push({ interfaceName: item.interface_name, field: '链路状态', previous: previousStatus, current: currentStatus })
    }
    for (const field of portHistoryFields) {
      if (portFactChanged(field, before[field], item[field])) {
        changes.push({
          interfaceName: item.interface_name, field: portFactLabels[field],
          previous: displayedPortFact(before[field]), current: displayedPortFact(item[field]),
        })
      }
    }
    const previousNeighbor = portNeighbor(before)
    const currentNeighbor = portNeighbor(item)
    if (previousNeighbor !== currentNeighbor) {
      changes.push({ interfaceName: item.interface_name, field: 'LLDP 邻居', previous: previousNeighbor, current: currentNeighbor })
    }
  }
  for (const item of current.items) {
    if (!previousByInterface.has(portInterfaceKey(item.interface_name))) {
      changes.push({ interfaceName: item.interface_name, field: '端口记录', previous: '上次快照未记录', current: portStatus(item) })
    }
  }
  return changes
}

async function readPreviousPortInventory(current: SwitchPortInventoryPage, signal: AbortSignal) {
  if (current.status !== 'observed' || current.observed_at_ns === null || current.evidence === null) return undefined
  const selectedAddress = props.addresses.find(address => String(address.address_id) === addressId.value)
  if (!selectedAddress || (selectedAddress.role !== 'PRIMARY' && selectedAddress.role !== 'BACKUP')) return undefined
  const addressRole: 'PRIMARY' | 'BACKUP' = selectedAddress.role
  const scope = { siteId: String(props.siteId), launchId: props.launchId, operation: 'SWITCH_PORT_INVENTORY' as const,
    deviceId: String(props.deviceId), addressId: addressId.value, role: addressRole }
  const currentStamp = BigInt(current.observed_at_ns)
  let history: V2CollectionHistoryPage | undefined = await getV2CollectionHistory(scope, { limit: 100, signal })
  let previous: V2CollectionHistoryItem | undefined
  let sameTimestampPrevious: V2CollectionHistoryItem | undefined
  while (history) {
    let reachedCurrent = false
    for (const item of history.items) {
      const observedAt = BigInt(item.observed_at_ns)
      if (observedAt > currentStamp) {
        reachedCurrent = true
        break
      }
      if (item.outcome !== 'OBSERVED' || item.role !== addressRole) continue
      if (observedAt < currentStamp) {
        previous = item
      } else if (item.raw_receipt_sha256 === current.evidence) {
        previous = sameTimestampPrevious ?? previous
        reachedCurrent = true
        break
      } else {
        sameTimestampPrevious = item
      }
    }
    if (reachedCurrent || !history.next_cursor) break
    history = await getV2CollectionHistory(scope, {
      afterObservedAtNs: history.next_cursor.observed_at_ns, afterTaskId: history.next_cursor.task_id, limit: 100, signal,
    })
  }
  if (!previous) return undefined
  const row: PersistedTaskRow = {
    task_id: previous.task_id, session_id: previous.session_id, operation: 'SWITCH_PORT_INVENTORY',
    source_id: previous.source_id, generation_id: previous.generation_id,
    state: 'COMPLETED', device_id: previous.device_id, address_id: previous.address_id, role: previous.role,
    device_name: null, current_address: null, admitted_at_ns: null, completed_at_ns: previous.observed_at_ns,
    outcome: previous.outcome, fact_count: previous.fact_count, raw_receipt_sha256: previous.raw_receipt_sha256,
    quick_ping_fact_evidence: null, first_probe_received_at: null, last_probe_received_at: null,
  }
  const facts = await readExactSwitchHistory({ siteId: scope.siteId, launchId: scope.launchId }, row, signal)
  return { ...current, observed_at_ns: String(facts.observed_at_ns), evidence: facts.receipt_sha256,
    items: facts.items.map(item => ({ ...item, interface_name: String(item.interface_name) })) as SwitchPortInventoryItem[] }
}

async function readPortInventory() {
  if (!hasAddress()) return
  portRequest?.abort()
  const current = new AbortController()
  portRequest = current
  portState.value = 'loading'
  portError.value = ''
  portHistoryError.value = ''
  portPage.value = undefined
  try {
    const result = await getSwitchPortInventory({
      siteId: props.siteId, launchId: props.launchId, deviceId: props.deviceId, addressId: addressId.value,
    }, current.signal)
    if (portRequest !== current || current.signal.aborted) return
    let previous = lastPortPage.value
    if (!previous) {
      try {
        previous = await readPreviousPortInventory(result, current.signal)
      } catch (cause) {
        if (current.signal.aborted || portRequest !== current) return
        // A valid Current snapshot remains usable when the optional comparison
        // History is unavailable or its evidence cannot be re-verified.
        portHistoryError.value = cause instanceof Error ? cause.message : '上次端口 History 无法核对'
      }
    }
    if (portRequest !== current || current.signal.aborted) return
    portCompared.value = previous?.status === 'observed' && result.status === 'observed'
      && previous.evidence !== result.evidence
    portChanges.value = portCompared.value && previous ? comparePortSnapshots(previous, result) : []
    lastPortPage.value = result.status === 'observed' ? result : undefined
    portPage.value = result
    portState.value = 'ready'
    if (portReadback.value) {
      const previous = portReadback.value.previous
      portReadback.value.state = result.status === 'observed' && result.observed_at_ns !== null
        && (previous === null || BigInt(result.observed_at_ns) > BigInt(previous)) ? 'confirmed' : 'unavailable'
    }
  } catch (cause) {
    if (portRequest !== current || current.signal.aborted) return
    portState.value = 'error'
    if (portReadback.value) portReadback.value.state = 'unavailable'
    portError.value = cause instanceof Error ? cause.message : '交换机端口 Current 读取失败'
  } finally {
    if (portRequest === current) portRequest = undefined
  }
}

function updateOrdinaryLldpAvailability() {
  if (!props.portsOnly && ordinaryLldpEnabled()) {
    collectionAvailable.value = hasAddress() && !uncertainAddress.value && !ordinaryPendingAddress.value
      && !portUncertainAddress.value && !portPendingAddress.value
      && canRequestV2NativeCollection('switch-lldp',String(props.deviceId),addressId.value)
    availabilityState.value = 'ready'
  }
}

function updatePortCollectionAvailability() {
  portCollectionAvailabilityState.value = 'ready'
  try {
    portCollectionAvailable.value = hasAddress() && !portUncertainAddress.value && !portPendingAddress.value
      && !uncertainAddress.value && !ordinaryPendingAddress.value
      && canRequestSwitchPortInventory(String(props.deviceId), addressId.value)
  } catch {
    portCollectionAvailable.value = false
  }
}

async function collectPortInventory() {
  if (!hasAddress() || !portCollectionAvailable.value || portCollecting.value
    || portCollectionUnconfirmed.value || portUncertainAddress.value || portPendingAddress.value
    || uncertainAddress.value || ordinaryPendingAddress.value || portRecoveryBusy.value) return
  const generation = ++portCollectionGeneration
  const scope=currentScope()
  const previous = portPage.value?.observed_at_ns ?? null
  const ordinary=ordinaryPortEnabled()
  const sameDevice=()=>String(props.siteId)===String(scope.siteId)&&props.launchId===scope.launchId&&String(props.deviceId)===String(scope.deviceId)
  if(ordinary)portPendingAddress.value=String(scope.addressId)
  portCollecting.value = true
  portCollectionAvailable.value = false
  portCollectionResult.value = undefined
  portReadback.value = undefined
  portCollectionUnconfirmed.value = false
  portRecoveryMessage.value=''
  try {
    const result = await requestSwitchPortInventoryCollection(String(scope.deviceId), String(scope.addressId))
    if(ordinary&&sameDevice()&&result.status==='unconfirmed'){
      portUncertainAddress.value=String(scope.addressId)
      if(addressId.value===portUncertainAddress.value)portCollectionUnconfirmed.value=true
    }
    if (generation !== portCollectionGeneration) return
    portCollectionResult.value = result
    portCollectionUnconfirmed.value = result.status === 'unconfirmed'
    if (result.status === 'observed') portReadback.value = { state: 'pending', previous }
    portHistoryRevision.value += 1
    await readPortInventory()
  } catch (cause) {
    if(ordinary&&sameDevice()){
      portUncertainAddress.value=String(scope.addressId)
      if(addressId.value===portUncertainAddress.value)portCollectionUnconfirmed.value=true
    }
    if (generation !== portCollectionGeneration) return
    portCollectionUnconfirmed.value = true
    portError.value = cause instanceof Error ? cause.message : '交换机端口采集结果未确认'
  } finally {
    if(ordinary&&sameDevice()&&portPendingAddress.value===String(scope.addressId))portPendingAddress.value=''
    if (generation === portCollectionGeneration) portCollecting.value = false
    if(sameDevice()){updatePortCollectionAvailability();updateOrdinaryLldpAvailability()}
  }
}

async function recoverNativePorts(): Promise<void> {
  if(!hasAddress()||!ordinaryPortEnabled()||!portCollectionUnconfirmed.value
    ||portUncertainAddress.value!==addressId.value||portRecovering())return
  const scope=currentScope()
  const generation=++portRecoveryGeneration
  const adapter=getPlatformAdapter()
  if(!adapter.recoverV2NativeCollection){
    portRecoveryMessage.value='当前桌面未提供原生关闭确认，请通过任务中心停止并排空。'
    return
  }
  const sameDevice=()=>String(props.siteId)===String(scope.siteId)&&props.launchId===scope.launchId&&String(props.deviceId)===String(scope.deviceId)
  portRecoveryBusy.value=true;portRecoveryMessage.value=''
  try{
    const result=await adapter.recoverV2NativeCollection({operation:'switch-port-inventory',deviceId:String(scope.deviceId),addressId:String(scope.addressId)})
    if(!sameDevice())return
    if(result.status==='drained'&&portUncertainAddress.value===String(scope.addressId)){
      portUncertainAddress.value='';portCollectionUnconfirmed.value=false
      portCollectionResult.value={status:'failed'}
      portRecoveryMessage.value='已确认上次端口采集退出，原失败/未确认结果保持不变，可重新发起采集。'
      updatePortCollectionAvailability();updateOrdinaryLldpAvailability()
      if(hasAddress())await readPortInventory()
    }else if(generation===portRecoveryGeneration){
      portRecoveryMessage.value='原生退出仍未确认，不会重新启动采集。'
    }
  }catch{
    if(sameDevice()&&generation===portRecoveryGeneration)portRecoveryMessage.value='原生退出确认失败，请稍后再试。'
  }finally{
    if(generation===portRecoveryGeneration)portRecoveryBusy.value=false
  }
}
function portRecovering(){return portCollecting.value||portRecoveryBusy.value}

watch(() => [props.siteId, props.launchId, props.deviceId], () => {
  uncertainAddress.value = ''
  ordinaryPendingAddress.value = ''
  portUncertainAddress.value = ''; portPendingAddress.value = ''
  addressId.value = ''
  reset()
}, { flush: 'sync' })

watch(() => props.addresses.map(address => [String(address.address_id), address.role, address.address]), (addresses, previous) => {
  const selected = addresses.find(address => address[0] === addressId.value)
  const before = previous.find(address => address[0] === addressId.value)
  if (!selected || !before || selected[1] !== before[1] || selected[2] !== before[2]) {
    addressId.value = ''
    reset()
  }
}, { flush: 'sync' })

watch(() => props.refreshToken, (token, previous) => {
  if (token === undefined || token === previous || token === 0 || !addressId.value) return
  collectionResult.value = undefined
  lldpReadback.value = undefined
  historyRevision.value += 1
  void Promise.all([load(), readPortInventory()])
}, { flush: 'sync' })

async function load(cursor?: string) {
  if (props.portsOnly || !hasAddress() || collecting.value) return
  const previousPage = page.value
  request?.abort()
  const current = new AbortController()
  request = current
  state.value = 'loading'
  continuationFailed.value = false
  refreshFailed.value = false
  if (cursor === undefined) page.value = undefined
  collectionAvailable.value = false
  availabilityState.value = 'checking'
  const scope = currentScope()
  if (lldpReadback.value) lldpReadback.value.state = 'pending'
  // Read-only availability is independent from Dynamic current lookup; a
  // missing/invalid status response cannot grant a collection action.
  if (ordinaryLldpEnabled()) {
    collectionAvailable.value = !uncertainAddress.value && !ordinaryPendingAddress.value && !portUncertainAddress.value && !portPendingAddress.value && canRequestV2NativeCollection('switch-lldp', String(scope.deviceId), String(scope.addressId))
    availabilityState.value = 'ready'
  } else {
    void getSwitchLldpCollectionStatus(scope, current.signal).then(result => {
      if (request === current && !current.signal.aborted && !collecting.value) {
        collectionAvailable.value = result.collection_available === true
        availabilityState.value = 'ready'
      }
    }).catch(() => {
      if (request === current && !current.signal.aborted) {
        collectionAvailable.value = false
        availabilityState.value = 'unavailable'
      }
    })
  }
  try {
    const result = await getSwitchLldpPage(scope, { cursor, signal: current.signal })
    if (request !== current || current.signal.aborted) return
    lldpCursors.value = verifiedCursorTrail(lldpCursors.value, cursor)
    page.value = result
    state.value = 'ready'
    if (lldpReadback.value) {
      const previous = lldpReadback.value.previous
      lldpReadback.value.state = result.status === 'observed' && result.observed_at_ns !== null
        && (previous === null || BigInt(result.observed_at_ns) > BigInt(previous)) ? 'confirmed' : 'unavailable'
    }
  } catch {
    if (request === current && !current.signal.aborted) {
      if (cursor !== undefined && page.value?.status === 'observed') {
        state.value = 'ready'
        continuationFailed.value = true
      } else if (cursor === undefined && previousPage) {
        page.value = previousPage
        state.value = 'ready'
        refreshFailed.value = true
      } else {
        state.value = 'error'
      }
      if (lldpReadback.value) lldpReadback.value.state = 'unavailable'
    }
  }
}

async function collect() {
  if (!hasAddress() || !collectionAvailable.value || collecting.value || lldpReadback.value?.state === 'pending' || collectionUnconfirmed.value || recoveryBusy.value || uncertainAddress.value || ordinaryPendingAddress.value || portUncertainAddress.value || portPendingAddress.value) return
  const scope = currentScope()
  const previous = page.value?.observed_at_ns ?? null
  const ordinary = ordinaryLldpEnabled()
  const sameDevice = () => String(props.siteId) === String(scope.siteId) && props.launchId === scope.launchId
    && String(props.deviceId) === String(scope.deviceId)
  if (ordinary) ordinaryPendingAddress.value = String(scope.addressId)
  request?.abort()
  request = undefined
  if (state.value === 'loading') state.value = 'idle'
  // Abort here only detaches the renderer request on a scope change; the
  // product owner still owns stop/drain and its durable Raw evidence.
  const current = new AbortController()
  collectionRequest = current
  collecting.value = true
  collectionAvailable.value = false
  collectionResult.value = undefined
  lldpReadback.value = undefined
  collectionUnconfirmed.value = false
  recoveryMessage.value = ''
  ordinaryFailed.value = false
  try {
    if (ordinary) {
      // Never fall back to a fixed direct POST when the native owner exists;
      // the private parent must prepare the exact selected management address.
      if (!canRequestV2NativeCollection('switch-lldp', String(scope.deviceId), String(scope.addressId))) throw new Error('当前采集范围无效')
      const result = await requestV2NativeCollection({
        operation: 'switch-lldp', deviceId: String(scope.deviceId), addressId: String(scope.addressId),
      })
      if (ordinary && sameDevice() && result.status === 'unconfirmed') {
        uncertainAddress.value = String(scope.addressId)
        if (addressId.value === uncertainAddress.value) collectionUnconfirmed.value = true
      }
      if (ordinary && sameDevice() && ordinaryPendingAddress.value === String(scope.addressId)) ordinaryPendingAddress.value = ''
      if (collectionRequest !== current || current.signal.aborted) return
      if (result.status === 'observed' || result.status === 'raw_only') {
        collectionResult.value = { status: result.status, count: null }
      } else if (result.status === 'failed') {
        ordinaryFailed.value = true
      } else {
        uncertainAddress.value = String(scope.addressId)
        collectionUnconfirmed.value = true
      }
    } else {
      const result = await collectSwitchLldp(scope, current.signal)
      if (collectionRequest !== current || current.signal.aborted) return
      collectionResult.value = result
    }
    if (collectionResult.value?.status === 'observed') lldpReadback.value = { state: 'pending', previous }
    lldpHistoryRevision.value += 1
    collecting.value = false
    await load()
  } catch {
    if (ordinary && sameDevice()) {
      uncertainAddress.value = String(scope.addressId)
      if (addressId.value === uncertainAddress.value) collectionUnconfirmed.value = true
    }
    if (collectionRequest === current && !current.signal.aborted) collectionUnconfirmed.value = true
  } finally {
    if (ordinary && sameDevice() && ordinaryPendingAddress.value === String(scope.addressId)) ordinaryPendingAddress.value = ''
    if(ordinary&&sameDevice())updatePortCollectionAvailability()
    if (ordinary && sameDevice() && collectionRequest !== current && !uncertainAddress.value && hasAddress()) void load()
    if (collectionRequest === current) {
      collectionRequest = undefined
      collecting.value = false
    }
  }
}

async function recoverNativeLldp(): Promise<void> {
  if (!hasAddress() || !ordinaryLldpEnabled() || !collectionUnconfirmed.value
    || uncertainAddress.value !== addressId.value || collecting.value || recoveryBusy.value) return
  const scope = currentScope()
  const generation = ++recoveryGeneration
  const adapter = getPlatformAdapter()
  if (!adapter.recoverV2NativeCollection) {
    recoveryMessage.value = '当前桌面未提供原生关闭确认，请通过任务中心停止并排空。'
    return
  }
  recoveryBusy.value = true
  recoveryMessage.value = ''
  const sameDevice = () => String(props.siteId) === String(scope.siteId) && props.launchId === scope.launchId
    && String(props.deviceId) === String(scope.deviceId)
  try {
    const result = await adapter.recoverV2NativeCollection({
      operation:'switch-lldp',deviceId:String(scope.deviceId),addressId:String(scope.addressId),
    })
    if (!sameDevice()) return
    if (result.status === 'drained' && uncertainAddress.value === String(scope.addressId)) {
      uncertainAddress.value = ''
      collectionUnconfirmed.value = false
      collectionResult.value = undefined
      ordinaryFailed.value = true
      recoveryMessage.value = '已确认上次原生采集退出。上次失败/未确认结果保持不变，现在可以重新发起采集。'
      updatePortCollectionAvailability()
      if (hasAddress()) await load()
    } else if (generation === recoveryGeneration) {
      recoveryMessage.value = '原生退出仍未确认。不会重新启动采集，请稍后再次确认。'
    }
  } catch {
    if (sameDevice() && generation === recoveryGeneration)
      recoveryMessage.value = '原生退出确认失败，请稍后再试；不会自动重新采集。'
  } finally {
    if (generation === recoveryGeneration) recoveryBusy.value = false
  }
}

watch(addressId, () => {
  reset()
  if (addressId.value) {
    updatePortCollectionAvailability()
    void Promise.all([load(), readPortInventory()])
  }
}, { flush: 'sync' })
watch([() => props.selectedAddressId, () => props.historyOnly], ([selected, historyOnly]) => {
  if (historyOnly) {
    addressId.value = ''
    return
  }
  if (selected === undefined) return
  addressId.value = props.addresses.some(address => String(address.address_id) === selected) ? selected : ''
}, { flush: 'sync', immediate: true })
onUnmounted(reset)
</script>

<template>
  <section :aria-label="historyOnly ? '交换机历史' : portsOnly ? '交换机当前端口' : '交换机当前 LLDP'">
    <template v-if="!historyOnly && !portsOnly">
    <h3>交换机当前 LLDP</h3>
    <label v-if="addresses.length">
      管理地址
      <select v-model="addressId">
        <option value="">请选择管理地址</option>
        <option v-for="address in addresses" :key="String(address.address_id)" :value="String(address.address_id)">
          {{ address.role }} · {{ address.address }}
        </option>
      </select>
    </label>
    <p v-else>无可用管理地址。</p>
    <div v-if="addressId">
      <button v-if="collectionAvailable && !collecting && lldpReadback?.state !== 'pending' && !collectionUnconfirmed && !uncertainAddress && !ordinaryPendingAddress && !portUncertainAddress && !portPendingAddress && !recoveryBusy" type="button" @click="collect">采集一次 LLDP</button>
      <p v-if="collecting" role="status">正在执行已批准的 LLDP 采集并保存原始数据…</p>
      <p v-else-if="lldpReadback?.state === 'pending'" role="status">采集任务已完成，正在核对当前 LLDP…</p>
      <p v-else-if="lldpReadback?.state === 'unavailable'" role="alert">
        采集任务已完成，但当前 LLDP 读回未确认。下方记录不代表本次采集结果。请核对 History，不要重复采集。
      </p>
      <p v-else-if="collectionResult?.status === 'observed' && lldpReadback?.state === 'confirmed'" role="status">
        本次采集已发布<span v-if="collectionResult.count !== null">：{{ collectionResult.count }} 个邻居</span>。
      </p>
      <p v-else-if="collectionResult?.status === 'raw_only'" role="alert">
        原始数据已保存，但未更新当前 LLDP 观测。
        {{ collectionResult.reason === 'parse_failed' ? '解析失败。' : collectionResult.reason === 'cancelled' ? '采集已取消。' : '发布未确认。' }}
        下方如有记录，为已有当前观测，不代表本次采集结果。
      </p>
      <p v-else-if="collectionUnconfirmed" role="alert">
        本次采集失败或结果未确认。不会自动重试；原生退出确认前不可再次采集。
      </p>
      <p v-else-if="ordinaryFailed" role="status">上次采集未成功或结果未确认，不代表已更新当前 LLDP。</p>
      <p v-else-if="uncertainAddress" role="alert">另一管理地址的原生采集退出尚未确认，请切回原地址确认释放。</p>
      <p v-else-if="availabilityState === 'checking'" role="status">正在核对独立采集批准…</p>
      <p v-else-if="availabilityState === 'unavailable'">独立采集批准状态不可用。</p>
      <p v-else-if="availabilityState === 'ready' && !collectionAvailable">当前无可用的独立采集批准。</p>
      <button v-if="collectionUnconfirmed && ordinaryLldpEnabled() && uncertainAddress === addressId" type="button"
        data-testid="lldp-recover-native" :disabled="recoveryBusy" @click="recoverNativeLldp">
        {{ recoveryBusy ? '正在确认原生退出…' : '确认上次采集退出' }}
      </button>
      <p v-if="recoveryMessage" role="status">{{ recoveryMessage }}</p>
      <button v-if="collectionUnconfirmed && state === 'idle'" type="button" @click="load()">刷新状态与当前记录</button>
    </div>
    <p v-if="state === 'loading'" role="status">正在读取交换机 LLDP…</p>
    <p v-if="refreshFailed" role="alert">刷新失败，已保留上次已核证的 LLDP 页面。可重试刷新。</p>
    <template v-if="state === 'error'">
      <p role="alert">当前 LLDP 数据不可用。</p>
      <button type="button" :disabled="collecting" @click="load()">从首页重试</button>
    </template>
    <template v-else-if="page?.status === 'absent'">
      <p role="status">无当前 LLDP 观测记录。</p>
      <button type="button" :disabled="collecting" @click="load()">刷新</button>
    </template>
    <template v-else-if="page?.status === 'observed'">
      <p v-if="continuationFailed" role="alert">下一页读取失败，已保留当前已验证页面。可重试下一页或返回首页。</p>
      <p>观测时间 (Unix ns)：{{ page.observed_at_ns }}</p>
      <p>原始证据摘要：{{ page.evidence }}</p>
      <p v-if="!page.items.length" role="status">已验证：0 个邻居。</p>
      <ul v-else>
        <li v-for="(row, index) in page.items" :key="index">
          {{ row.local_interface }} · 邻居名称 {{ row.neighbor_sysname ?? '未记录' }}
          · 邻居端口 {{ row.neighbor_interface ?? '未记录' }}
          · MAC {{ row.neighbor_mac ?? '未记录' }} · IP {{ row.neighbor_ip ?? '未记录' }}
          <span v-if="page.neighbor_associations?.[index]"> · 关联 {{ lldpAssociationLabel(page.neighbor_associations[index]) }}</span>
        </li>
      </ul>
      <button type="button" :disabled="collecting" @click="load()">返回首页</button>
      <span>第 {{ lldpCursors.length + 1 }} 页</span>
      <button v-if="lldpCursors.length" data-testid="switch-lldp-previous" type="button" :disabled="collecting" @click="load(lldpCursors.at(-2))">上一页</button>
      <button v-if="page.next_cursor !== null" data-testid="switch-lldp-next-page" type="button" :disabled="collecting" @click="load(page.next_cursor)">下一页</button>
    </template>
    </template>
    <section v-if="!historyOnly && addressId" aria-label="SWITCH_PORT_INVENTORY 当前端口">
      <h4>交换机端口 Current</h4>
      <p>请在设备档案确认厂商后采集。H3C（华三）及 ZTE（中兴）5960X-ES V2.00.20.03 支持端口采集；未知厂商不会发送华三命令。</p>
      <p v-if="portsOnly">RAW_ONLY 表示仅保存原文，未发布当前端口事实。已保存观测可能来自之前的采集，请按任务核对原文。</p>
      <button v-if="portCollectionAvailable && !portCollecting && !portCollectionUnconfirmed && !portUncertainAddress && !portPendingAddress && !uncertainAddress && !ordinaryPendingAddress && !portRecoveryBusy" type="button" @click="collectPortInventory">
        采集一次交换机端口
      </button>
      <p v-if="portCollecting" role="status">正在执行已批准的交换机端口采集并保存原始数据…</p>
      <p v-else-if="portReadback?.state === 'pending'" role="status">端口采集任务已完成，正在核对 Current…</p>
      <p v-else-if="portReadback?.state === 'unavailable'" role="alert">
        端口采集任务已完成，但当前端口读回未确认。下方记录不代表本次采集结果，请核对 History。
      </p>
      <p v-else-if="portCollectionResult?.status === 'observed' && portReadback?.state === 'confirmed'" role="status">
        本次交换机端口采集已发布到 V2 Current；原始数据已保存。
      </p>
      <p v-else-if="portCollectionResult?.status === 'raw_only'" role="alert">
        交换机端口原始数据已保存，但未更新 Current；下方记录不代表本次采集结果。
      </p>
      <p v-else-if="portCollectionResult?.status === 'cancelled'" role="status">Collection cancelled.</p>
      <p v-else-if="portCollectionResult?.status === 'failed'" role="alert">
        交换机端口采集失败，未发布 Current。
      </p>
      <p v-else-if="portCollectionResult?.status === 'unconfirmed' || portCollectionUnconfirmed" role="alert">
        交换机端口采集结果未确认，不会自动重试。{{ portError }}
      </p>
      <p v-else-if="portCollectionAvailabilityState === 'ready' && !portCollectionAvailable" role="status">
        当前交换机端口地址不在已批准的 V2 原生采集范围内。
      </p>
      <button v-if="portCollectionUnconfirmed && ordinaryPortEnabled() && portUncertainAddress === addressId"
        data-testid="port-recover-native" type="button" :disabled="portRecoveryBusy" @click="recoverNativePorts">
        {{ portRecoveryBusy ? '正在确认原生退出…' : '确认上次端口采集退出' }}
      </button>
      <p v-if="portRecoveryMessage" role="status">{{ portRecoveryMessage }}</p>
      <button type="button" :disabled="portState === 'loading'" @click="readPortInventory">
        {{ portState === 'loading' ? '读取中…' : '读取 SWITCH_PORT_INVENTORY' }}
      </button>
      <p v-if="portState === 'error'" role="alert">{{ portError }}</p>
      <p v-if="portHistoryError && portState === 'ready'" role="status">当前端口 Current 已读取。上次 History 无法核对，未生成变化对比。{{ portHistoryError }}</p>
      <p v-if="portState === 'ready' && portPage?.status === 'absent'" role="status">暂无已验证的交换机端口 Current 快照。</p>
      <template v-if="portState === 'ready' && portPage?.status === 'observed'">
        <p role="status">已读取 {{ portPage.items.length }} 个端口；观测时间 {{ portPage.observed_at_ns }}；原始证据摘要 {{ portPage.evidence }}。</p>
        <section v-if="portCompared" aria-label="端口与 LLDP 变化" role="status">
          <p v-if="portChanges.length">与上次 Current 相比</p>
          <p v-else>端口事实、链路状态和 LLDP 邻居未变化。</p>
          <ul v-if="portChanges.length">
            <li v-for="change in portChanges" :key="`${change.interfaceName}:${change.field}`">
              {{ change.interfaceName }} · {{ change.field }} {{ change.previous }} → {{ change.current }}
            </li>
          </ul>
        </section>
        <ul v-if="portPage.items.length">
          <li v-for="row in portPage.items" :key="row.interface_name">
            {{ row.interface_name }} · {{ row.link_status ?? row.status ?? '状态未记录' }}
            <span v-if="row.neighbor_sysname"> · LLDP {{ row.neighbor_sysname }}</span>
            <span v-if="row.rx_power != null && row.rx_power !== ''"> · Rx {{ row.rx_power }}</span>
            <span v-if="row.tx_power != null && row.tx_power !== ''"> · Tx {{ row.tx_power }}</span>
            <details v-if="portFactEntries(row).length" class="port-facts">
              <summary>查看端口详细事实</summary>
              <dl>
                <template v-for="fact in portFactEntries(row)" :key="row.interface_name + '-' + fact.label">
                  <dt>{{ fact.label }}</dt><dd>{{ fact.value }}</dd>
                </template>
              </dl>
            </details>
          </li>
        </ul>
        <p v-else role="status">已验证：0 个端口。</p>
      </template>
      <p v-else role="status">尚未读取交换机端口 Current。</p>
    </section>
    <V2CollectionHistoryPanel
      v-if="!portsOnly && (enrolledHistoryRead || (!historyOnly && addressId))"
      :key="`switch-lldp-${addressId}-${historyRevision}-${lldpHistoryRevision}`"
      :site-id="props.siteId" :launch-id="props.launchId" operation="SWITCH_LLDP"
      :device-id="props.deviceId" :address-id="props.enrolledHistoryRead ? (selectedAddress?.address_id ?? addressId) : addressId"
      :address-role="props.enrolledHistoryRead ? addressRole : undefined"
      :persisted-switch-lldp="props.enrolledHistoryRead"
      :auto-load="!historyOnly && !!addressId && (historyRevision > 0 || lldpHistoryRevision > 0)" />
    <V2CollectionHistoryPanel
      :key="`switch-port-inventory-${addressId}-${portHistoryRevision}-${historyRevision}`"
      :site-id="props.siteId" :launch-id="props.launchId" operation="SWITCH_PORT_INVENTORY" persisted-switch-ports
      :device-id="props.deviceId" :address-id="addressId" :address-role="addressRole"
      :auto-load="!historyOnly && (historyRevision > 0 || portHistoryRevision > 0)" />
  </section>
</template>
