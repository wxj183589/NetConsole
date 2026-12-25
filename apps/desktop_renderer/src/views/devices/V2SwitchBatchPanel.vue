<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import { getIntegerCatalogDevice } from '../../api/v2IntegerCatalog'
import { startSwitchBatch, type V2SwitchBatchItemResult, type V2SwitchBatchOperation, type V2SwitchBatchResult, type V2SwitchBatchTarget } from '../../api/v2SwitchBatch'
import { getPlatformAdapter, getRuntimeConfig } from '../../platform/runtime'
import V2CollectionHistoryPanel from './V2CollectionHistoryPanel.vue'

type SwitchRow = { device_id: string; name: string; kind: string; state: string }

const props = defineProps<{
  siteId: string
  launchId: string
  rows: readonly SwitchRow[]
}>()
const emit = defineEmits<{ (event: 'finished', result: V2SwitchBatchResult): void }>()

const selectedIds = ref<string[]>([])
const operation = ref<V2SwitchBatchOperation>('switch-port-inventory')
const resultOperation = ref<V2SwitchBatchOperation>('switch-port-inventory')
const state = ref<'idle' | 'loading' | 'completed' | 'partial' | 'failed' | 'cancelled' | 'unconfirmed'>('idle')
const message = ref('')
const result = ref<V2SwitchBatchResult>()
const historyTarget = ref<V2SwitchBatchItemResult>()
const recoveryKey = ref('')
let generation = 0

const switchRows = computed(() => props.rows.filter(row => row.kind === 'switch' && row.state !== '已退役'))
const canStart = computed(() => getRuntimeConfig().v2SwitchBatch === true && selectedRows().length > 0 && state.value !== 'loading')

watch(switchRows, rows => {
  const available = new Set(rows.map(row => row.device_id))
  const next = selectedIds.value.filter(deviceId => available.has(deviceId))
  if (next.length !== selectedIds.value.length) selectedIds.value = next
})

watch(() => [props.siteId, props.launchId], () => {
  generation++
  selectedIds.value = []
  state.value = 'idle'
  result.value = undefined
  historyTarget.value = undefined
  message.value = ''
})

function selectedRows(): SwitchRow[] {
  const ids = new Set(selectedIds.value)
  return switchRows.value.filter(row => ids.has(row.device_id))
}

async function start(): Promise<void> {
  if (!canStart.value) return
  const stamp = generation
  const requestedOperation = operation.value
  state.value = 'loading'
  message.value = ''
  result.value = undefined
  historyTarget.value = undefined
  try {
    // Only catalog detail resolution happens here. Collection itself is one
    // batch bridge call; Renderer never invokes one collection per row.
    const details = await Promise.all(selectedRows().map(row => getIntegerCatalogDevice(props.siteId, row.device_id)))
    if (stamp !== generation) return
    const targets: V2SwitchBatchTarget[] = details.map(detail => {
      if (String(detail.site_id) !== props.siteId || detail.launch_id !== props.launchId || detail.device.kind !== 'switch') {
        throw new Error('交换机批量范围与当前局点不一致')
      }
      const address = detail.addresses.items.find(item => item.role === 'PRIMARY')
        ?? detail.addresses.items.find(item => item.role === 'BACKUP')
      if (!address) throw new Error(`交换机 ${detail.device.name} 没有可用管理地址`)
      return {
        device_id: String(detail.device.device_id), address_id: String(address.address_id),
        role: address.role === 'PRIMARY' ? 'PRIMARY' : 'BACKUP', address: address.address,
      }
    })
    const current = await startSwitchBatch({ operation: requestedOperation, targets })
    if (stamp !== generation) return
    resultOperation.value = requestedOperation
    result.value = current
    state.value = current.status
    historyTarget.value = current.items.find(item => item.status === 'observed' || item.status === 'raw_only')
    emit('finished', current)
    message.value = current.status === 'completed'
      ? `已完成 ${current.items.length} 台交换机采集。`
      : current.status === 'partial'
        ? `已完成部分采集：${current.items.length} 台已返回结果，请到任务中心核对失败目标。`
      : current.status === 'cancelled'
        ? '已取消，未提交任何交换机采集目标。'
        : current.status === 'unconfirmed'
          ? '批量采集存在未确认目标，禁止自动重试，请先按目标恢复并核对任务历史。'
          : '批量采集未完成，未自动重试。'
  } catch (cause) {
    if (stamp !== generation) return
    state.value = 'failed'
    message.value = cause instanceof Error ? cause.message : '交换机批量采集失败'
  }
}

async function recover(item: V2SwitchBatchItemResult): Promise<void> {
  if (item.status !== 'unconfirmed' || recoveryKey.value) return
  const key = `${item.device_id}:${item.address_id}`
  const adapter = getPlatformAdapter()
  if (!adapter.recoverV2NativeCollection) {
    message.value = '当前桌面未提供原生排空确认，请通过任务中心停止并核对。'
    return
  }
  recoveryKey.value = key
  try {
    const proof = await adapter.recoverV2NativeCollection({
      operation: resultOperation.value, deviceId: item.device_id, addressId: item.address_id,
    })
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
    recoveryKey.value = ''
  }
}

function openHistory(item: V2SwitchBatchItemResult): void {
  if (item.status === 'observed' || item.status === 'raw_only') historyTarget.value = item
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
      <select v-model="operation" aria-label="交换机批量采集类型" :disabled="state === 'loading'">
        <option value="switch-port-inventory">交换机端口</option>
        <option value="switch-lldp">LLDP 邻居</option>
      </select>
    </label>
    <label>
      交换机（可多选）
      <select v-model="selectedIds" aria-label="选择交换机" multiple size="5" :disabled="state === 'loading'">
        <option v-for="row in switchRows" :key="row.device_id" :value="row.device_id">
          {{ row.name }} · ID {{ row.device_id }}
        </option>
      </select>
    </label>
    <button type="button" :disabled="!canStart" @click="start">
      {{ state === 'loading' ? '批量采集中…' : '开始交换机批量采集' }}
    </button>
    <p v-if="getRuntimeConfig().v2SwitchBatch !== true" role="status">当前桌面未提供交换机批量采集能力。</p>
    <p v-if="message" role="status">{{ message }}</p>
    <ul v-if="result?.items.length" aria-label="交换机批量采集结果">
      <li v-for="item in result.items" :key="`${item.device_id}:${item.address_id}`">
        <span>{{ item.address }}：{{ item.status === 'observed' ? '已发布' : item.status === 'raw_only' ? '已保存原始数据' : item.status === 'unconfirmed' ? '未确认' : '失败' }} · Task {{ item.task_id ?? '—' }} · Session {{ item.session_id ?? '—' }} · Facts {{ item.fact_count ?? '—' }} · Raw receipt SHA-256 {{ item.raw_receipt_sha256 ?? '—' }}</span>
        <button v-if="item.status === 'observed' || item.status === 'raw_only'" type="button" data-testid="native-switch-batch-history" @click="openHistory(item)">读取该目标 History / Raw</button>
        <button v-else-if="item.status === 'unconfirmed'" type="button" data-testid="native-switch-batch-recover" :disabled="recoveryKey !== ''" @click="recover(item)">确认该目标排空</button>
      </li>
    </ul>
    <section v-if="historyTarget" data-testid="native-switch-batch-history-panel">
      <V2CollectionHistoryPanel
        :key="`${resultOperation}-${historyTarget.device_id}-${historyTarget.address_id}`"
        :site-id="props.siteId" :launch-id="props.launchId"
        :operation="resultOperation === 'switch-lldp' ? 'SWITCH_LLDP' : 'SWITCH_PORT_INVENTORY'"
        :device-id="historyTarget.device_id" :address-id="historyTarget.address_id" :address-role="historyTarget.role" auto-load />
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
