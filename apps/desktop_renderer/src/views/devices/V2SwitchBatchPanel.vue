<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import { getIntegerCatalogDevice, type IntegerCatalogDeviceDetail } from '../../api/v2IntegerCatalog'
import { startSwitchBatch, cancelSwitchBatch, type V2SwitchBatchItemResult, type V2SwitchBatchOperation, type V2SwitchBatchResult, type V2SwitchBatchTarget } from '../../api/v2SwitchBatch'
import { getPlatformAdapter, getRuntimeConfig } from '../../platform/runtime'
import V2CollectionHistoryPanel from './V2CollectionHistoryPanel.vue'
import NcStatusTag from '../../components/NcStatusTag.vue'

type SwitchRow = { device_id: string; name: string; kind: string; state: string; associatedAddressId?: string }

const props = defineProps<{
  siteId: string
  launchId: string
  rows: readonly SwitchRow[]
  blocked?: boolean
}>()
const emit = defineEmits<{ (event: 'finished', result: V2SwitchBatchResult): void; (event: 'busyChanged', busy: boolean): void }>()

const selectedIds = ref<string[]>([])
const operation = ref<V2SwitchBatchOperation>('switch-port-inventory')
const state = ref<'idle' | 'loading' | 'completed' | 'partial' | 'failed' | 'cancelled' | 'unconfirmed'>('idle')
const message = ref('')
const result = ref<V2SwitchBatchResult>()
const historyTarget = ref<V2SwitchBatchItemResult>()
const recoveryKey = ref('')
const activeRequestId=ref<string>()
const stopRequested=ref(false)
const selectedAddresses = ref<Record<string, string>>({})
type BatchAddress = Omit<V2SwitchBatchTarget, 'device_id'>
const addresses = ref<Record<string, BatchAddress[]>>({})
const pendingAddresses = new Map<string, AbortController>()
const resultOperation = ref<V2SwitchBatchOperation>()
let generation = 0
const switchStatusCode = (status: string): string => ({
  observed: 'OBSERVED', raw_only: 'RAW_ONLY', unconfirmed: 'UNCONFIRMED', not_submitted: 'NOT_STARTED',
  cancelled: 'CANCELLED', failed: 'FAILED',
}[status] ?? status.toUpperCase())
const switchStatusLabel = (status: string): string => ({
  observed: '已发布', raw_only: '已保存原始数据', unconfirmed: '未确认', not_submitted: '未提交', cancelled: '已取消', failed: '失败',
}[status] ?? status)

function resetScope(): void {
  generation++
  for (const request of pendingAddresses.values()) request.abort()
  pendingAddresses.clear()
  selectedIds.value = []
  selectedAddresses.value = {}
  addresses.value = {}
  result.value = undefined
  resultOperation.value = undefined
  historyTarget.value = undefined
  state.value = 'idle'
  recoveryKey.value = ''
  activeRequestId.value=undefined
  stopRequested.value=false
  message.value = ''
}
watch(() => [props.siteId, props.launchId], resetScope)
onBeforeUnmount(resetScope)

const switchRows = computed(() => props.rows.filter(row => row.kind === 'switch' && row.state !== '已退役'))
const batchBusy = computed(() => state.value === 'loading' || state.value === 'unconfirmed' || recoveryKey.value !== '')
watch(batchBusy, busy => emit('busyChanged', busy), { flush: 'sync' })
const canStart = computed(() => !props.blocked && !batchBusy.value && getRuntimeConfig().v2SwitchBatch === true && selectedRows().length > 0
  && selectedRows().every(row => selectedAddress(row.device_id)) && selectedRows().length <= 64)

watch(switchRows, rows => {
  const available = new Set(rows.map(row => row.device_id))
  const next = selectedIds.value.filter(deviceId => available.has(deviceId))
  if (next.length !== selectedIds.value.length) selectedIds.value = next
})

watch(selectedIds, ids => {
  for (const id of Object.keys(addresses.value)) {
    if (!ids.includes(id)) { delete addresses.value[id]; delete selectedAddresses.value[id] }
  }
  for (const [id, request] of pendingAddresses) {
    if (!ids.includes(id)) { request.abort(); pendingAddresses.delete(id) }
  }
  for (const id of ids) if (!(id in addresses.value) && !pendingAddresses.has(id)) void loadAddresses(id)
})

function selectedAddress(id: string): BatchAddress | undefined {
  const found = (addresses.value[id] || []).filter(item => item.address_id === selectedAddresses.value[id])
  return found.length === 1 ? found[0] : undefined
}

function exactAddresses(detail: IntegerCatalogDeviceDetail, id: string, siteId: string, launchId: string): BatchAddress[] {
  if (String(detail.site_id) !== siteId || detail.launch_id !== launchId
    || String(detail.device.device_id) !== id || detail.device.kind !== 'switch'
    || detail.device.retired || detail.addresses.has_more) throw new Error('交换机或管理地址范围已变化')
  const items = detail.addresses.items.filter(item => item.role === 'PRIMARY' || item.role === 'BACKUP')
    .map(item => ({ address_id: String(item.address_id), role: item.role as BatchAddress['role'], address: item.address }))
  if (!items.length || items.some(item => !/^[1-9][0-9]{0,18}$/.test(item.address_id) || !item.address)
    || new Set(items.map(item => item.address_id)).size !== items.length
    || new Set(items.map(item => item.role)).size !== items.length) throw new Error('没有唯一可核验的管理地址')
  const associatedAddressId = switchRows.value.find(row => row.device_id === id)?.associatedAddressId
  if (associatedAddressId === undefined) return items
  const exact = items.filter(item => item.address_id === associatedAddressId)
  if (exact.length !== 1) throw new Error('原 LLDP 观测管理地址已变化，请重新核对 AP 关联')
  return exact
}

async function loadAddresses(id: string): Promise<void> {
  const siteId = props.siteId, launchId = props.launchId
  const request = new AbortController()
  pendingAddresses.set(id, request)
  const current = () => !request.signal.aborted && pendingAddresses.get(id) === request
    && selectedIds.value.includes(id) && props.siteId === siteId && props.launchId === launchId
  try {
    const detail = await getIntegerCatalogDevice(siteId, id, { signal: request.signal })
    if (!current()) return
    const items = exactAddresses(detail, id, siteId, launchId)
    addresses.value[id] = items
    // One unambiguous address is displayed for confirmation; multiple
    // addresses require selection. A refresh conflict never picks a replacement.
    if (items.length === 1 && switchRows.value.find(row => row.device_id === id)?.associatedAddressId === undefined) selectedAddresses.value[id] = items[0]!.address_id
  } catch {
    if (current()) message.value = '无法读取选定交换机的管理地址，请重新选择设备。'
  } finally {
    if (pendingAddresses.get(id) === request) pendingAddresses.delete(id)
  }
}

function selectedRows(): SwitchRow[] {
  const ids = new Set(selectedIds.value)
  return switchRows.value.filter(row => ids.has(row.device_id))
}

async function start(): Promise<void> {
  if (!canStart.value) return
  const siteId = props.siteId, launchId = props.launchId, op = operation.value, attempt = generation
  const targets: V2SwitchBatchTarget[] = selectedRows().map(row => ({ device_id: row.device_id, ...selectedAddress(row.device_id)! }))
  const currentScope = () => generation === attempt && props.siteId === siteId && props.launchId === launchId
  state.value = 'loading'
  stopRequested.value=false
  activeRequestId.value=undefined
  message.value = ''
  result.value = undefined
  resultOperation.value = undefined
  historyTarget.value = undefined
  try {
    // Refresh only to validate the exact visible operator selection. Never
    // select another role or address if any target changed since confirmation.
    const checks = await Promise.all(targets.map(async target => {
      try {
        const detail = await getIntegerCatalogDevice(siteId, target.device_id)
        const items = exactAddresses(detail, target.device_id, siteId, launchId)
        return { target, items, valid: items.some(item => item.address_id === target.address_id
          && item.role === target.role && item.address === target.address) }
      } catch { return { target, items: [], valid: false } }
    }))
    if (!currentScope()) return
    if(stopRequested.value){
      state.value='cancelled';message.value='已取消，未提交任何交换机采集目标。'
      return
    }
    const conflicts = checks.filter(check => !check.valid || !selectedIds.value.includes(check.target.device_id))
    if (conflicts.length) {
      for (const check of conflicts) {
        addresses.value[check.target.device_id] = check.items
        delete selectedAddresses.value[check.target.device_id]
      }
      state.value = 'failed'
      message.value = '选定管理地址已变化，未提交任何采集任务。请重新选择有变化的地址。'
      return
    }
    const requestId=Array.from(crypto.getRandomValues(new Uint8Array(16)),value=>value.toString(16).padStart(2,'0')).join('')
    activeRequestId.value=requestId
    const current = await startSwitchBatch({request_id:requestId,operation:op,targets})
    if (!currentScope()) return
    resultOperation.value = op
    result.value = current
    state.value = current.status
    historyTarget.value = current.items.find(item => canOpenHistory(item))
    emit('finished', current)
    message.value = current.status === 'completed'
      ? `已完成 ${current.items.length} 台交换机采集。`
      : current.status === 'partial'
        ? `已完成部分采集：${current.items.length} 台已返回结果，请到任务中心核对失败目标。`
      : current.status === 'cancelled'
        ? current.items.length?'已结束本次停止请求，请核对已开始和未提交目标。':'已取消，未提交任何交换机采集目标。'
        : current.status === 'unconfirmed'
          ? '批量采集存在未确认目标，禁止自动重试，请先按目标恢复并核对任务历史。'
          : '批量采集未完成，未自动重试。'
  } catch (cause) {
    if (!currentScope()) return
    state.value = activeRequestId.value?'unconfirmed':'failed'
    message.value = activeRequestId.value?'批量请求结果未确认；请到任务中心核对原任务，不要重复开始。':cause instanceof Error ? cause.message : '交换机批量采集失败'
  } finally { if(currentScope()){activeRequestId.value=undefined;stopRequested.value=false} }
}

async function stop():Promise<void>{
  if(state.value!=='loading'||stopRequested.value)return
  stopRequested.value=true
  const requestId=activeRequestId.value
  const attempt=generation
  message.value='已请求停止后续目标，等待已开始任务排空。'
  if(!requestId)return
  try{
    const result=await cancelSwitchBatch(requestId)
    if(attempt===generation&&activeRequestId.value===requestId&&result.status!=='requested'){
      stopRequested.value=false
      message.value='停止请求未确认，可重试本批次停止或等待真实结果。'
    }
  }catch{
    if(attempt===generation&&activeRequestId.value===requestId){
      stopRequested.value=false
      message.value='停止请求未确认，可重试或核对任务中心。'
    }
  }
}

async function recover(item: V2SwitchBatchItemResult): Promise<void> {
  if (item.status !== 'unconfirmed' || recoveryKey.value || !resultOperation.value) return
  const key = `${item.device_id}:${item.address_id}`
  const adapter = getPlatformAdapter()
  if (!adapter.recoverV2NativeCollection) {
    message.value = '当前桌面未提供原生排空确认，请通过任务中心停止并核对。'
    return
  }
  recoveryKey.value = key
  const attempt = generation
  try {
    const proof = await adapter.recoverV2NativeCollection({
      operation: resultOperation.value, deviceId: item.device_id, addressId: item.address_id,
    })
    if (attempt !== generation) return
    if (proof.status !== 'drained') {
      message.value = `${item.address} 仍未确认排空，禁止自动重试。`
      return
    }
    const items = result.value?.items.map(current => current === item ? { ...current, status: 'failed' as const } : current) ?? []
    const hasUnconfirmed = items.some(current => current.status === 'unconfirmed')
    const hasSuccess = items.some(current => current.status === 'observed' || current.status === 'raw_only')
    const nextStatus = hasUnconfirmed ? 'unconfirmed' : hasSuccess ? 'partial' : 'failed'
    result.value = result.value ? { ...result.value, status: nextStatus, items } : result.value
    state.value = nextStatus
    message.value = `${item.address} 已确认上次采集排空；原结果保持不变，可重新发起批量采集。`
  } finally {
    if (attempt === generation) recoveryKey.value = ''
  }
}

function canOpenHistory(item:V2SwitchBatchItemResult):boolean {
  return item.status !== 'not_submitted' && item.task_id !== undefined && item.session_id !== undefined
}
function openHistory(item: V2SwitchBatchItemResult): void {
  if (canOpenHistory(item)) historyTarget.value = item
}
</script>

<template>
  <section class="switch-batch-panel" aria-label="交换机批量采集">
    <header>
      <h2>交换机批量采集</h2>
      <span>一次提交多个交换机目标</span>
    </header>
    <label>
      采集类型
      <select v-model="operation" aria-label="交换机批量采集类型" :disabled="batchBusy || blocked">
        <option value="switch-port-inventory">交换机端口</option>
        <option value="switch-lldp">LLDP 邻居</option>
      </select>
    </label>
    <p v-if="operation === 'switch-port-inventory'">请先在设备档案中确认厂商：H3C（华三）或 ZTE（中兴）。中兴端口采集仅支持已核实的 5960X-ES V2.00.20.03，未知厂商不会按华三命令采集。</p>
    <p v-else>独立 LLDP 支持已确认的 H3C（华三）及 ZTE（中兴）5960X-ES V2.00.20.03；未知厂商不采集。</p>
    <label>
      交换机（可多选）
      <select v-model="selectedIds" aria-label="选择交换机" multiple size="5" :disabled="batchBusy || blocked">
        <option v-for="row in switchRows" :key="row.device_id" :value="row.device_id">
          {{ row.name }}
        </option>
      </select>
    </label>
    <label v-for="row in selectedRows()" :key="row.device_id">
      {{ row.name }} · 管理地址
      <select v-model="selectedAddresses[row.device_id]" :aria-label="row.name + ' 管理地址'" :disabled="batchBusy || blocked || !(addresses[row.device_id]?.length)">
        <option value="">请选择管理地址</option>
        <option v-for="item in addresses[row.device_id] || []" :key="item.address_id" :value="item.address_id">
          {{ item.address }} · {{ item.role === 'PRIMARY' ? '主用' : '备用' }}
        </option>
      </select>
    </label>
    <button type="button" :disabled="!canStart" @click="start">
      {{ state === 'loading' ? '批量采集中…' : '开始交换机批量采集' }}
    </button>
    <button v-if="state==='loading'" data-testid="native-switch-batch-stop" type="button" :disabled="stopRequested" @click="stop">停止本批次并等待排空</button>
    <p v-if="getRuntimeConfig().v2SwitchBatch !== true" role="status">当前桌面未提供交换机批量采集能力。</p>
    <p v-if="message" role="status">{{ message }}</p>
    <ul v-if="result?.items.length" aria-label="交换机批量采集结果">
      <li v-for="item in result.items" :key="`${item.device_id}:${item.address_id}`">
        <span>{{ item.address }}：<NcStatusTag :status="switchStatusCode(item.status)" :label="switchStatusLabel(item.status)" /> · 记录数 {{ item.fact_count ?? '—' }} · {{ item.raw_receipt_sha256 ? '原始数据已确认' : '原始数据未确认' }}<template v-if="item.reason === 'target_changed'"> · 目标已变化，请重新选择管理地址</template><template v-else-if="item.reason === 'saved_credential_unavailable'"> · 已保存凭据不可用，请配置后重试</template><template v-else-if="item.reason === 'cancelled'"> · 原任务已结束，请按实际历史核对 Raw</template><template v-else-if="item.reason === 'parse_failed' || item.reason === 'not_published'"> · 事实未发布</template></span>
        <button v-if="canOpenHistory(item)" type="button" data-testid="native-switch-batch-history" @click="openHistory(item)">读取该目标 History / Raw</button>
        <button v-if="item.status === 'unconfirmed'" type="button" data-testid="native-switch-batch-recover" :disabled="recoveryKey !== ''" @click="recover(item)">确认该目标排空</button>
      </li>
    </ul>
    <section v-if="historyTarget" data-testid="native-switch-batch-history-panel">
      <V2CollectionHistoryPanel
        :key="`${resultOperation}-${historyTarget.task_id}-${historyTarget.session_id}`"
        :site-id="props.siteId" :launch-id="props.launchId"
        :operation="resultOperation === 'switch-lldp' ? 'SWITCH_LLDP' : 'SWITCH_PORT_INVENTORY'"
        :device-id="historyTarget.device_id" :address-id="historyTarget.address_id" :address-role="historyTarget.role"
        :persisted-switch-lldp="resultOperation === 'switch-lldp'" :persisted-switch-ports="resultOperation === 'switch-port-inventory'"
        :switch-task="{ taskId: String(historyTarget.task_id), sessionId: String(historyTarget.session_id), receipt: historyTarget.raw_receipt_sha256 }"
        lock-switch-address auto-load />
    </section>
  </section>
</template>

<style scoped>
.switch-batch-panel { display: grid; gap: 8px; margin-block: 12px; padding: 12px; border: 1px solid var(--nc-divider); border-radius: 6px; }
.switch-batch-panel header { display: flex; align-items: baseline; gap: 10px; }
.switch-batch-panel h2 { margin: 0; font-size: var(--nc-font-size-md); }
.switch-batch-panel header span { color: var(--nc-text-secondary); font-size: var(--nc-font-size-sm); }
.switch-batch-panel label { display: grid; gap: 4px; max-width: 420px; }
.switch-batch-panel select { min-height: 32px; }
.switch-batch-panel button { width: fit-content; }
.switch-batch-panel p { margin: 0; color: var(--nc-text-secondary); }
.switch-batch-panel ul { margin: 0; padding-inline-start: 20px; }
</style>
