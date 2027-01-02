<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'

import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import { getFitApOpticalPage } from '../../api/v2FitApOptical'
import type { FitApOpticalPage } from '../../api/v2FitApOpticalScope'
import V2CollectionHistoryPanel from './V2CollectionHistoryPanel.vue'

const props = defineProps<{
  siteId: IntegerWireId
  launchId: string
  fitApId: IntegerWireId
  addresses: { address_id: IntegerWireId; role: string; address: string }[]
}>()

const addressId = ref('')
const addressRole = computed(() => props.addresses.find(address => String(address.address_id) === addressId.value)?.role)
const page = ref<FitApOpticalPage>()
const state = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
const retryAfter = ref<string>()
let request: AbortController | undefined

function reset() {
  request?.abort()
  request = undefined
  page.value = undefined
  retryAfter.value = undefined
  state.value = 'idle'
}

watch(() => [props.siteId, props.launchId, props.fitApId], () => {
  addressId.value = ''
  reset()
}, { flush: 'sync' })

watch(() => props.addresses.map(address => ({ ...address })), (addresses, previous) => {
  const selected = (address: { address_id: IntegerWireId }) => String(address.address_id) === addressId.value
  const before = previous.find(selected)
  const after = addresses.find(selected)
  if (!after || before?.address !== after.address || before.role !== after.role) {
    addressId.value = ''
    reset()
  }
}, { flush: 'sync' })

async function load(after?: string) {
  if (!props.addresses.some(address => String(address.address_id) === addressId.value)) return
  request?.abort()
  const current = new AbortController()
  request = current
  retryAfter.value = after
  state.value = 'loading'
  const previousPage = page.value
  try {
    const result = await getFitApOpticalPage({
      siteId: props.siteId, launchId: props.launchId, fitApId: props.fitApId, addressId: addressId.value,
    }, { after, signal: current.signal })
    if (request !== current || current.signal.aborted) return
    page.value = result
    retryAfter.value = undefined
    state.value = 'ready'
  } catch {
    if (request === current && !current.signal.aborted) {
      page.value = previousPage
      state.value = 'error'
    }
  }
}

watch(addressId, () => {
  reset()
  if (addressId.value) void load()
}, { flush: 'sync' })
onUnmounted(reset)
</script>

<template>
  <section aria-label="FIT-AP 当前光衰">
    <h3>FIT-AP 当前光衰</h3>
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
    <p v-if="state === 'loading'" role="status">正在读取光衰事实…</p>
    <template v-else>
      <template v-if="state === 'error'">
        <p role="alert">当前光衰数据不可用。</p>
        <button type="button" @click="load(retryAfter)">重试</button>
      </template>
      <template v-if="page">
      <p v-if="!page.items.length" role="status">本页无已验证的当前光衰记录。</p>
      <table v-else>
        <thead><tr><th>接口</th><th>模块 / 光状态</th><th>接收 (dBm)</th><th>发送 (dBm)</th><th>观测时间 (Unix ns)</th><th>观测 AC ID</th></tr></thead>
        <tbody>
          <tr v-for="row in page.items" :key="row.interface">
            <td>{{ row.interface }}</td>
            <td>{{ row.module_status ?? 'unknown' }} / {{ row.optical_status ?? 'unknown' }}</td>
            <td>{{ row.rx_dbm ?? '未记录' }}</td>
            <td>{{ row.tx_dbm ?? '未记录' }}</td>
            <td>{{ row.observed_at_ns }}</td>
            <td>{{ row.ac_id ?? '未记录' }}</td>
          </tr>
        </tbody>
      </table>
      <button type="button" @click="load()">返回首页</button>
      <button v-if="page.next_cursor !== null" type="button" @click="load(page.next_cursor)">下一页</button>
      </template>
    </template>
    <V2CollectionHistoryPanel
      v-if="addressId"
      :site-id="props.siteId" :launch-id="props.launchId" operation="FIT_AP_OPTICAL"
      :device-id="props.fitApId" :address-id="addressId" :address-role="addressRole" />
  </section>
</template>
