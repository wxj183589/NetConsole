<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import { canRequestV2NativeCollection, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import V2CollectionHistoryPanel from '../devices/V2CollectionHistoryPanel.vue'
import { getPlatformAdapter } from '../../platform/runtime'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'

const props = defineProps<{
  siteId: IntegerWireId
  launchId: string
  deviceId: IntegerWireId
  addressId: IntegerWireId
  addressRole: 'PRIMARY' | 'BACKUP'
  disabled?: boolean
  operation?: 'MR_CHANNEL_BUSY' | 'MR_RADIO_STATISTICS'
}>()

const statistics = computed(() => props.operation === 'MR_RADIO_STATISTICS')
const name = computed(() => statistics.value ? 'MR 射频统计' : 'Channel Busy')
const operation = computed(() => statistics.value ? 'mr-radio-statistics' : 'mr-channel-busy')
const radio = ref<1 | 2 | 3 | ''>(statistics.value ? '' : 1)
const reload = ref(0)
const pendingRadio = ref<1 | 2 | 3>()
const collecting = ref(false)
const status = ref('')
const error = ref('')
const canCollect = computed(() => radio.value !== '' && pendingRadio.value === undefined && !props.disabled && !collecting.value
  && canRequestV2NativeCollection(operation.value, String(props.deviceId), String(props.addressId)))

watch(() => [props.siteId, props.launchId, props.deviceId, props.addressId, props.addressRole], () => {
  status.value = ''
  error.value = ''
  if (statistics.value) radio.value = ''
  pendingRadio.value = undefined
})

async function collect() {
  const selectedRadio = radio.value
  if (!canCollect.value || selectedRadio === '') return
  const siteId = props.siteId, launchId = props.launchId, deviceId = props.deviceId, addressId = props.addressId
  const isCurrent = () => siteId === props.siteId && launchId === props.launchId && deviceId === props.deviceId && addressId === props.addressId
  collecting.value = true
  status.value = ''
  error.value = ''
  try {
    const result = await requestV2NativeCollection({
      operation: operation.value, deviceId: String(deviceId), addressId: String(addressId), radio: selectedRadio,
    })
    if (!isCurrent()) return
    if (statistics.value && result.status === 'unconfirmed') pendingRadio.value = selectedRadio
    if (result.status === 'observed' || result.status === 'raw_only') reload.value++
    status.value = result.status === 'observed' ? 'Radio ' + selectedRadio + ' 已确认持久化'
      : result.status === 'raw_only' ? 'Radio ' + selectedRadio + ' 已保留 Raw，Facts 尚未确认'
      : 'Radio ' + selectedRadio + ' 采集结果未确认'
  } catch (cause) {
    if (isCurrent()) error.value = cause instanceof Error ? cause.message : name.value + ' 采集失败'
  } finally {
    collecting.value = false
  }
}
async function recover() {
  const action = getPlatformAdapter().recoverV2NativeCollection
  const selectedRadio = pendingRadio.value
  if (!action || selectedRadio === undefined || collecting.value) return
  const siteId = props.siteId, launchId = props.launchId, deviceId = props.deviceId, addressId = props.addressId
  const isCurrent = () => siteId === props.siteId && launchId === props.launchId && deviceId === props.deviceId && addressId === props.addressId
  collecting.value = true
  try {
    const result = await action({operation: operation.value, deviceId: String(deviceId), addressId: String(addressId), radio: selectedRadio})
    if (isCurrent() && result.status === 'drained') {
      pendingRadio.value = undefined
      status.value = 'Radio ' + selectedRadio + ' 已确认排空'
      reload.value++
    }
  } catch (cause) {
    if (isCurrent()) error.value = cause instanceof Error ? cause.message : 'MR 射频统计恢复失败'
  } finally {
    collecting.value = false
  }
}
</script>

<template>
  <section class="channel-busy-panel" :data-testid="'native-' + operation">
    <div class="channel-busy-actions">
      <label>Radio
        <select v-model.number="radio" :aria-label="name + ' Radio'" :disabled="disabled || collecting || pendingRadio !== undefined">
          <option v-if="statistics" value="" disabled>选择 Radio</option>
          <option v-for="value in [1, 2, 3]" :key="value" :value="value">{{ 'Radio ' + value }}</option>
        </select>
      </label>
      <el-button :data-testid="'collect-' + operation" type="primary" :loading="collecting" :disabled="!canCollect" @click="collect">
        采集 {{ name }}
      </el-button>
      <el-button v-if="pendingRadio !== undefined" :loading="collecting" @click="recover">确认排空</el-button>
    </div>
    <p v-if="status" role="status">{{ status }}</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <V2CollectionHistoryPanel
      :key="reload" :site-id="siteId" :launch-id="launchId" :operation="props.operation ?? 'MR_CHANNEL_BUSY'"
      :device-id="deviceId" :address-id="addressId" :address-role="addressRole" auto-load />
  </section>
</template>

<style scoped>
.channel-busy-panel{display:flex;flex-direction:column;gap:10px;min-width:0}.channel-busy-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
</style>
