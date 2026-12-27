<script setup lang="ts">
import { computed, ref } from 'vue'

import { canRequestV2NativeCollection, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import V2CollectionHistoryPanel from '../devices/V2CollectionHistoryPanel.vue'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'

const props = defineProps<{
  siteId: IntegerWireId
  launchId: string
  deviceId: IntegerWireId
  addressId: IntegerWireId
  addressRole: 'PRIMARY' | 'BACKUP'
  disabled?: boolean
}>()

const radio = ref<1 | 2 | 3>(1)
const collecting = ref(false)
const status = ref('')
const error = ref('')
const canCollect = computed(() => !props.disabled && !collecting.value
  && canRequestV2NativeCollection('mr-channel-busy', String(props.deviceId), String(props.addressId)))

async function collect() {
  if (!canCollect.value) return
  collecting.value = true
  status.value = ''
  error.value = ''
  try {
    const result = await requestV2NativeCollection({
      operation: 'mr-channel-busy', deviceId: String(props.deviceId), addressId: String(props.addressId), radio: radio.value,
    })
    status.value = result.status === 'observed' ? 'Radio ' + radio.value + ' 已确认持久化'
      : result.status === 'raw_only' ? 'Radio ' + radio.value + ' 已保留 Raw，Facts 尚未确认'
      : 'Radio ' + radio.value + ' 采集结果未确认'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : 'Channel Busy 采集失败'
  } finally {
    collecting.value = false
  }
}
</script>

<template>
  <section class="channel-busy-panel" data-testid="native-mr-channel-busy">
    <div class="channel-busy-actions">
      <label>Radio
        <select v-model.number="radio" aria-label="Channel Busy Radio" :disabled="disabled || collecting">
          <option v-for="value in [1, 2, 3]" :key="value" :value="value">{{ 'Radio ' + value }}</option>
        </select>
      </label>
      <el-button data-testid="collect-mr-channel-busy" type="primary" :loading="collecting" :disabled="!canCollect" @click="collect">
        采集 Channel Busy
      </el-button>
    </div>
    <p v-if="status" role="status">{{ status }}</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <V2CollectionHistoryPanel
      :site-id="siteId" :launch-id="launchId" operation="MR_CHANNEL_BUSY"
      :device-id="deviceId" :address-id="addressId" :address-role="addressRole" auto-load />
  </section>
</template>

<style scoped>
.channel-busy-panel{display:flex;flex-direction:column;gap:10px;min-width:0}.channel-busy-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
</style>
