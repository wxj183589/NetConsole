<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import V2CollectionHistoryPanel from './V2CollectionHistoryPanel.vue'
import type { InventoryDetail } from '../../api/v2DeviceInventory'
import { canRequestV2NativeCollection, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import { getRuntimeConfig } from '../../platform/runtime'
import { identity } from './deviceInventoryIdentity'

const props = defineProps<{ siteId: string; launchId: string; detail: InventoryDetail }>()
const selectedAddressId = ref('')
const state = ref<'idle' | 'running' | 'raw_only' | 'failed' | 'cancelled' | 'unconfirmed'>('idle')
const historyGeneration = ref(0)
const addresses = computed(() => props.detail.addresses.items.filter(row => row.role === 'PRIMARY' || row.role === 'BACKUP'))
const deviceId = computed(() => identity(props.detail.device.device_id))
const selectedAddress = computed(() => addresses.value.find(row => identity(row.address_id) === selectedAddressId.value))
const supportedDevice = computed(() => props.detail.device.kind === 'switch' || props.detail.device.kind === 'ac')
const approved = computed(() => {
  const runtime = getRuntimeConfig()
  if (!supportedDevice.value || !selectedAddress.value || runtime.hostType !== 'electron'
      || runtime.integerPersistentReadOnly?.siteId !== props.siteId
      || runtime.integerPersistentReadOnly.launchId !== props.launchId
      || identity(props.detail.site_id) !== props.siteId || props.detail.launch_id !== props.launchId) return false
  try { return canRequestV2NativeCollection('device-diagnostic', deviceId.value, selectedAddressId.value) }
  catch { return false }
})

watch(() => [props.siteId, props.launchId, deviceId.value, props.detail.device.kind], () => {
  selectedAddressId.value = ''
  state.value = 'idle'
  historyGeneration.value++
}, { flush: 'sync' })
watch(() => addresses.value.map(row => [identity(row.address_id), row.role, row.address]), (current, previous) => {
  const selected = current.find(row => row[0] === selectedAddressId.value)
  const before = previous.find(row => row[0] === selectedAddressId.value)
  if (!selected || !before || selected[1] !== before[1] || selected[2] !== before[2]) {
    selectedAddressId.value = ''
    state.value = 'idle'
    historyGeneration.value++
  }
}, { flush: 'sync' })

async function collect(): Promise<void> {
  if (!approved.value || !selectedAddress.value || state.value === 'running') return
  const selected = selectedAddressId.value
  state.value = 'running'
  try {
    const result = await requestV2NativeCollection({ operation: 'device-diagnostic', deviceId: deviceId.value, addressId: selected })
    if (selectedAddressId.value !== selected || identity(props.detail.device.device_id) !== deviceId.value) return
    state.value = result.status === 'raw_only' ? 'raw_only' : result.status === 'failed' ? 'failed' : result.status === 'cancelled' ? 'cancelled' : 'unconfirmed'
    historyGeneration.value++
  } catch {
    if (selectedAddressId.value === selected) state.value = 'unconfirmed'
  }
}
</script>

<template>
  <section class="device-diagnostic" aria-label="设备诊断">
    <h3>设备诊断</h3>
    <div v-if="addresses.length" class="device-diagnostic-addresses" role="group" aria-label="选择诊断管理地址">
      <button v-for="address in addresses" :key="identity(address.address_id)" type="button"
        :aria-pressed="selectedAddressId === identity(address.address_id)"
        @click="selectedAddressId = identity(address.address_id); state = 'idle'; historyGeneration++">
        {{ address.role === 'PRIMARY' ? '主' : '备' }} · {{ address.address }}
      </button>
    </div>
    <el-button v-if="approved" data-testid="device-diagnostic-collect" :loading="state === 'running'"
      :disabled="state === 'running'" @click="collect">采集诊断信息</el-button>
    <p v-if="state === 'raw_only'" role="status">诊断输出已写入 V2 Raw，可在下方核验并保存。</p>
    <p v-else-if="state === 'failed'" role="alert">诊断采集失败，未发布 Current 或 Facts。</p>
    <p v-else-if="state === 'cancelled'" role="status">诊断采集已取消，未发布 Current 或 Facts。</p>
    <p v-else-if="state === 'unconfirmed'" role="alert">诊断任务结果尚未确认，请先查看任务历史。</p>
    <V2CollectionHistoryPanel v-if="selectedAddress && state !== 'idle'" :key="historyGeneration"
      :site-id="siteId" :launch-id="launchId" operation="DEVICE_DIAGNOSTIC"
      :device-id="detail.device.device_id" :address-id="selectedAddress.address_id"
      :address-role="selectedAddress.role" :auto-load="true" />
  </section>
</template>

<style scoped>
.device-diagnostic { padding-block: var(--nc-space-3); border-block-start: 1px solid var(--nc-divider); }
.device-diagnostic h3 { margin: 0 0 var(--nc-space-2); font-size: var(--nc-font-size-sm); }
.device-diagnostic-addresses { display: flex; flex-wrap: wrap; gap: 6px; margin-block-end: var(--nc-space-2); }
.device-diagnostic-addresses button { font: inherit; padding: 4px 9px; border: 1px solid var(--el-border-color); border-radius: 5px; background: var(--el-bg-color); color: var(--el-text-color-primary); cursor: pointer; }
.device-diagnostic-addresses button[aria-pressed="true"] { color: var(--el-color-primary); border-color: var(--el-color-primary); }
.device-diagnostic p { color: var(--nc-text-secondary); font-size: var(--nc-font-size-sm); }
</style>
