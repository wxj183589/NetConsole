<script lang="ts">
import { reactive } from 'vue'

type PendingRadioCollection = {
  radio: 1 | 2 | 3
  state: 'collecting' | 'unconfirmed' | 'recovering'
}

// Electron holds the exact dispatch after the detail panel closes.
const pendingRadioCollections = reactive(new Map<string, PendingRadioCollection>())
</script>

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
const collecting = ref(false)
const status = ref('')
const error = ref('')
const scope = computed(() => [props.siteId, props.launchId, props.deviceId, props.addressId, props.addressRole].join(':'))
const pending = computed(() => statistics.value ? pendingRadioCollections.get(scope.value) : undefined)
const busy = computed(() => collecting.value || pending.value?.state === 'collecting' || pending.value?.state === 'recovering')
const canCollect = computed(() => radio.value !== '' && !pending.value && !props.disabled && !busy.value
  && canRequestV2NativeCollection(operation.value, String(props.deviceId), String(props.addressId)))

watch(scope, () => {
  status.value = ''
  error.value = ''
  if (statistics.value) radio.value = pending.value?.radio ?? ''
}, { immediate: true })

async function collect() {
  const selectedRadio = radio.value
  if (!canCollect.value || selectedRadio === '') return
  const requestScope = scope.value
  const radioStatistics = statistics.value
  if (radioStatistics) pendingRadioCollections.set(requestScope, { radio: selectedRadio, state: 'collecting' })
  collecting.value = true
  status.value = ''
  error.value = ''
  try {
    const result = await requestV2NativeCollection({
      operation: operation.value, deviceId: String(props.deviceId), addressId: String(props.addressId), radio: selectedRadio,
    })
    if (radioStatistics && result.status === 'unconfirmed') {
      pendingRadioCollections.set(requestScope, { radio: selectedRadio, state: 'unconfirmed' })
    } else if (radioStatistics) {
      pendingRadioCollections.delete(requestScope)
    }
    if (requestScope !== scope.value) return
    if (result.status === 'observed' || result.status === 'raw_only') reload.value++
    status.value = result.status === 'observed' ? 'Radio ' + selectedRadio + ' 已确认持久化'
      : result.status === 'raw_only' ? 'Radio ' + selectedRadio + ' 已保留 Raw，Facts 尚未确认'
      : 'Radio ' + selectedRadio + ' 采集结果未确认'
  } catch (cause) {
    if (radioStatistics) pendingRadioCollections.delete(requestScope)
    if (requestScope === scope.value) error.value = cause instanceof Error ? cause.message : name.value + ' 采集失败'
  } finally {
    collecting.value = false
  }
}
async function recover() {
  const action = getPlatformAdapter().recoverV2NativeCollection
  const request = pending.value
  if (!action || request?.state !== 'unconfirmed' || busy.value) return
  const requestScope = scope.value
  pendingRadioCollections.set(requestScope, { radio: request.radio, state: 'recovering' })
  let drained = false
  error.value = ''
  try {
    const result = await action({
      operation: operation.value, deviceId: String(props.deviceId), addressId: String(props.addressId), radio: request.radio,
    })
    drained = result.status === 'drained'
    if (requestScope === scope.value) {
      status.value = 'Radio ' + request.radio + (drained ? ' 已确认排空' : ' 仍未确认排空')
      if (drained) reload.value++
    }
  } catch (cause) {
    if (requestScope === scope.value) error.value = cause instanceof Error ? cause.message : 'MR 射频统计恢复失败'
  } finally {
    if (drained) pendingRadioCollections.delete(requestScope)
    else pendingRadioCollections.set(requestScope, request)
  }
}
</script>

<template>
  <section class="channel-busy-panel" :data-testid="'native-' + operation">
    <div class="channel-busy-actions">
      <label>Radio
        <select v-model.number="radio" :aria-label="name + ' Radio'" :disabled="disabled || busy || pending !== undefined">
          <option v-if="statistics" value="" disabled>选择 Radio</option>
          <option v-for="value in [1, 2, 3]" :key="value" :value="value">{{ 'Radio ' + value }}</option>
        </select>
      </label>
      <el-button :data-testid="'collect-' + operation" type="primary" :loading="busy" :disabled="!canCollect" @click="collect">
        采集 {{ name }}
      </el-button>
      <el-button v-if="pending && pending.state !== 'collecting'" data-testid="recover-mr-radio-statistics"
        :loading="busy" @click="recover">确认 Radio {{ pending.radio }} 排空</el-button>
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
