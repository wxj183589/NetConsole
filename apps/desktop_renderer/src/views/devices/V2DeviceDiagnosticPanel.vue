<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import V2DeviceDiagnosticTaskHistory from './V2DeviceDiagnosticTaskHistory.vue'
import V2DeviceSoftwareVersionHistory from './V2DeviceSoftwareVersionHistory.vue'
import type { InventoryDetail } from '../../api/v2DeviceInventory'
import { canRequestV2NativeCollection, requestV2DeviceDiagnosticBatch, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import { getRuntimeConfig } from '../../platform/runtime'
import { identity } from './deviceInventoryIdentity'
import { getDeviceSoftwareVersionCurrent, type DeviceSoftwareVersionCurrent } from '../../api/v2DeviceSoftwareVersion'
import type { V2DeviceDiagnosticBatchItem } from '../../../../desktop_electron/src/shared/bridge'

const props = defineProps<{ siteId: string; launchId: string; detail: InventoryDetail }>()
type ManagementAddress = InventoryDetail['addresses']['items'][number] & { role: 'PRIMARY' | 'BACKUP' }
const selectedAddressId = ref('')
const selectedBatchAddressIds = ref<string[]>([])
const batchRunning = ref(false)
const batchItems = ref<readonly V2DeviceDiagnosticBatchItem[]>([])
const batchStatus = ref<'completed' | 'partial' | 'failed' | 'cancelled' | 'unconfirmed' | ''>('')
const batchGeneration = ref(0)
const collectionRunning = ref(false)
const state = ref<'idle' | 'running' | 'raw_only' | 'failed' | 'cancelled' | 'unconfirmed'>('idle')
const softwareVersion = ref<DeviceSoftwareVersionCurrent | null>(null)
const softwareVersionError = ref(false)
let selectionGeneration = 0
let softwareVersionRequest: AbortController | undefined
const historyGeneration = ref(0)
const addresses = computed(() => props.detail.addresses.items.filter(
  (row): row is ManagementAddress => row.role === 'PRIMARY' || row.role === 'BACKUP',
))
const deviceId = computed(() => identity(props.detail.device.device_id))
const selectedAddress = computed(() => addresses.value.find(row => identity(row.address_id) === selectedAddressId.value))
const supportedDevice = computed(() => ['switch', 'ac', 'mr'].includes(props.detail.device.kind))
const retired = computed(() => props.detail.device.retired)
const historyAddresses = computed(() => addresses.value.filter(row => {
  const addressId = identity(row.address_id)
  return addressId === selectedAddressId.value || batchItems.value.some(item =>
    item.status !== 'not_submitted' && item.device_id === deviceId.value && item.address_id === addressId,
  )
}))
const approved = computed(() => {
  const runtime = getRuntimeConfig()
  if (retired.value || !supportedDevice.value || !selectedAddress.value || runtime.hostType !== 'electron'
      || runtime.integerPersistentReadOnly?.siteId !== props.siteId
      || runtime.integerPersistentReadOnly.launchId !== props.launchId
      || identity(props.detail.site_id) !== props.siteId || props.detail.launch_id !== props.launchId) return false
  try { return canRequestV2NativeCollection('device-diagnostic', deviceId.value, selectedAddressId.value) }
  catch { return false }
})
const batchTargets = computed(() => addresses.value
  .filter(row => selectedBatchAddressIds.value.includes(identity(row.address_id)))
  .map(row => ({ device_id: deviceId.value, address_id: identity(row.address_id) })))
const batchApproved = computed(() => {
  const runtime = getRuntimeConfig()
  return !retired.value && supportedDevice.value && !collectionRunning.value && runtime.hostType === 'electron'
    && runtime.integerPersistentReadOnly?.siteId === props.siteId
    && runtime.integerPersistentReadOnly.launchId === props.launchId
    && identity(props.detail.site_id) === props.siteId && props.detail.launch_id === props.launchId
    && batchTargets.value.length > 0 && batchTargets.value.every(target => {
      try { return canRequestV2NativeCollection('device-diagnostic', target.device_id, target.address_id) }
      catch { return false }
    })
})

watch([() => props.siteId, () => props.launchId, () => props.detail.site_id, () => props.detail.launch_id,
  deviceId, () => props.detail.device.kind], () => {
  selectedAddressId.value = ''
  selectedBatchAddressIds.value = []
  batchItems.value = []
  batchStatus.value = ''
  batchGeneration.value++
}, { flush: 'sync' })
watch(() => addresses.value.map(row => [identity(row.address_id), row.role, row.address] as const), (current, previous) => {
  const sameAddress = (id: string) => {
    const selected = current.find(row => row[0] === id)
    const before = previous.find(row => row[0] === id)
    return selected && before && selected[1] === before[1] && selected[2] === before[2]
  }
  if (!sameAddress(selectedAddressId.value)) selectedAddressId.value = ''
  const remaining = selectedBatchAddressIds.value.filter(sameAddress)
  if (remaining.length !== selectedBatchAddressIds.value.length) {
    batchGeneration.value++
    selectedBatchAddressIds.value = remaining
    batchItems.value = batchItems.value.filter(item => sameAddress(item.address_id))
    batchStatus.value = ''
  }
}, { flush: 'sync' })
watch([selectedAddressId, retired], ([, isRetired], [, wasRetired]) => {
  if (isRetired && !wasRetired) {
    batchGeneration.value++
    selectedBatchAddressIds.value = []
    batchItems.value = []
    batchStatus.value = ''
  }
  selectionGeneration++
  state.value = 'idle'
  historyGeneration.value++
  softwareVersion.value = null
  void loadSoftwareVersion()
}, { flush: 'sync' })
onBeforeUnmount(() => {
  selectionGeneration++
  softwareVersionRequest?.abort()
  batchGeneration.value++
})

async function loadSoftwareVersion(): Promise<void> {
  softwareVersionRequest?.abort()
  softwareVersionRequest = undefined
  const selected = selectedAddressId.value
  softwareVersionError.value = false
  if (retired.value || !selected || !supportedDevice.value || !approvedTargetScope()) return
  const controller = new AbortController()
  softwareVersionRequest = controller
  const current = () => !controller.signal.aborted && !retired.value && approvedTargetScope()
  try {
    const version = await getDeviceSoftwareVersionCurrent(props.siteId, props.launchId, deviceId.value, selected, controller.signal)
    if (current()) softwareVersion.value = version
  } catch {
    if (current()) softwareVersionError.value = true
  } finally {
    if (softwareVersionRequest === controller) softwareVersionRequest = undefined
  }
}

function approvedTargetScope(): boolean {
  const runtime = getRuntimeConfig()
  return runtime.hostType === 'electron' && runtime.integerPersistentReadOnly?.siteId === props.siteId
    && runtime.integerPersistentReadOnly.launchId === props.launchId
    && identity(props.detail.site_id) === props.siteId && props.detail.launch_id === props.launchId
}

function formatObservedAt(value: string | null): string {
  if (!value || !/^[1-9][0-9]{0,18}$/.test(value)) return '—'
  const timestamp = Number(BigInt(value) / 1_000_000n)
  return Number.isFinite(timestamp) ? new Date(timestamp).toLocaleString() : '—'
}

function toggleBatchAddress(addressId: string, checked: boolean): void {
  if (batchRunning.value) return
  selectedBatchAddressIds.value = checked
    ? [...new Set([...selectedBatchAddressIds.value, addressId])]
    : selectedBatchAddressIds.value.filter(id => id !== addressId)
  batchItems.value = []
  batchStatus.value = ''
}

async function collect(): Promise<void> {
  if (!approved.value || collectionRunning.value || batchRunning.value) return
  const generation = selectionGeneration
  const current = () => generation === selectionGeneration && approvedTargetScope()
  collectionRunning.value = true
  state.value = 'running'
  try {
    const result = await requestV2NativeCollection({ operation: 'device-diagnostic', deviceId: deviceId.value, addressId: selectedAddressId.value })
    if (!current()) return
    state.value = result.status === 'raw_only' ? 'raw_only' : result.status === 'observed' ? 'idle'
      : result.status === 'failed' ? 'failed' : result.status === 'cancelled' ? 'cancelled' : 'unconfirmed'
    historyGeneration.value++
    if (result.status === 'observed') void loadSoftwareVersion()
  } catch {
    if (current()) state.value = 'unconfirmed'
  } finally {
    collectionRunning.value = false
  }
}

async function collectBatch(): Promise<void> {
  if (!batchApproved.value || batchRunning.value) return
  const targets = [...batchTargets.value]
  const generation = batchGeneration.value
  const current = () => generation === batchGeneration.value && approvedTargetScope()
  batchRunning.value = true
  batchItems.value = []
  batchStatus.value = ''
  try {
    const result = await requestV2DeviceDiagnosticBatch(targets)
    if (!current()) return
    batchItems.value = result.items
    batchStatus.value = result.status
    historyGeneration.value++
    const selected = selectedAddressId.value
    const device = deviceId.value
    if (targets.some(target => target.device_id === device && target.address_id === selected)
        && result.items.some(item => item.device_id === device && item.address_id === selected && item.status === 'observed')) {
      void loadSoftwareVersion()
    }
  } catch {
    if (current()) batchStatus.value = 'unconfirmed'
  } finally {
    batchRunning.value = false
  }
}
</script>

<template>
  <section class="device-diagnostic" :aria-label="retired ? '设备诊断历史' : '设备诊断'">
    <h3>{{ retired ? '设备诊断历史' : '设备诊断' }}</h3>
    <div v-if="addresses.length" class="device-diagnostic-addresses" role="group" aria-label="选择诊断管理地址">
      <button v-for="address in addresses" :key="identity(address.address_id)" type="button"
        :aria-pressed="selectedAddressId === identity(address.address_id)"
        @click="selectedAddressId = identity(address.address_id)">
        {{ address.role === 'PRIMARY' ? '主' : '备' }} · {{ address.address }}
      </button>
    </div>
    <p v-if="selectedAddress && !retired" class="device-software-version" aria-live="polite">
      软件版本 · {{ softwareVersion?.status === 'observed' ? softwareVersion.software_version : softwareVersionError ? '读取失败' : '尚无已核验版本' }}
      <span v-if="softwareVersion?.status === 'observed'"> · {{ formatObservedAt(softwareVersion.observed_at_ns) }}</span>
      <span v-if="softwareVersion?.status === 'observed' && softwareVersionError"> · 刷新失败</span>
    </p>
    <fieldset v-if="addresses.length && !retired" class="device-diagnostic-batch" :disabled="batchRunning || collectionRunning">
      <legend>批量诊断目标</legend>
      <label v-for="address in addresses" :key="identity(address.address_id)">
        <input type="checkbox" :checked="selectedBatchAddressIds.includes(identity(address.address_id))"
          @change="toggleBatchAddress(identity(address.address_id), ($event.target as HTMLInputElement).checked)">
        {{ address.role === 'PRIMARY' ? '主' : '备' }} · {{ address.address }}
      </label>
      <el-button data-testid="device-diagnostic-batch-collect" :loading="batchRunning"
        :disabled="!batchApproved || batchRunning" @click="collectBatch">采集所选地址</el-button>
    </fieldset>
    <p v-if="batchStatus" role="status">
      批量诊断{{ batchStatus === 'completed' ? '完成' : batchStatus === 'partial' ? '部分完成' : batchStatus === 'cancelled' ? '已取消' : batchStatus === 'failed' ? '失败' : '结果待确认' }}，
      {{ batchItems.filter(item => item.status === 'observed' || item.status === 'raw_only').length }} / {{ batchItems.length }} 个目标已返回可核验结果。
    </p>
    <el-button v-if="approved" data-testid="device-diagnostic-collect" :loading="state === 'running'"
      :disabled="collectionRunning || batchRunning" @click="collect">采集诊断信息</el-button>
    <p v-if="state === 'raw_only'" role="status">诊断输出已写入 V2 Raw，可在下方核验并保存。</p>
    <p v-else-if="state === 'failed'" role="alert">诊断采集失败，未发布 Current 或 Facts。</p>
    <p v-else-if="state === 'cancelled'" role="status">诊断采集已取消，未发布 Current 或 Facts。</p>
    <p v-else-if="state === 'unconfirmed'" role="alert">诊断任务结果尚未确认，请先查看任务历史。</p>
    <template v-if="supportedDevice && approvedTargetScope()">
      <V2DeviceDiagnosticTaskHistory v-for="address in historyAddresses"
        :key="historyGeneration + '-' + deviceId + '-' + address.address_id"
        :site-id="siteId" :launch-id="launchId" :device-id="detail.device.device_id"
        :address-id="address.address_id" :address-role="address.role" :address="address.address" />
    </template>
    <V2DeviceSoftwareVersionHistory v-if="selectedAddress && supportedDevice && approvedTargetScope()"
      :key="historyGeneration" :site-id="siteId" :launch-id="launchId"
      :device-id="deviceId" :address-id="identity(selectedAddress.address_id)" />
  </section>
</template>

<style scoped>
.device-diagnostic { padding-block: var(--nc-space-3); border-block-start: 1px solid var(--nc-divider); }
.device-diagnostic h3 { margin: 0 0 var(--nc-space-2); font-size: var(--nc-font-size-sm); }
.device-diagnostic-addresses { display: flex; flex-wrap: wrap; gap: 6px; margin-block-end: var(--nc-space-2); }
.device-diagnostic-addresses button { font: inherit; padding: 4px 9px; border: 1px solid var(--el-border-color); border-radius: 5px; background: var(--el-bg-color); color: var(--el-text-color-primary); cursor: pointer; }
.device-diagnostic-addresses button[aria-pressed="true"] { color: var(--el-color-primary); border-color: var(--el-color-primary); }
.device-diagnostic-batch { display: flex; flex-wrap: wrap; align-items: center; gap: var(--nc-space-2); margin: var(--nc-space-3) 0; border: 1px solid var(--nc-divider); border-radius: 6px; }
.device-diagnostic-batch label { display: inline-flex; align-items: center; gap: 6px; }
.device-diagnostic p { color: var(--nc-text-secondary); font-size: var(--nc-font-size-sm); }
</style>
