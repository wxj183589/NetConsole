<script setup lang="ts">
import { onUnmounted, ref, watch } from 'vue'

import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import { getSwitchLldpPage } from '../../api/v2SwitchLldp'
import type { SwitchLldpPage } from '../../api/v2SwitchLldpScope'

const props = defineProps<{
  siteId: IntegerWireId
  launchId: string
  deviceId: IntegerWireId
  addresses: { address_id: IntegerWireId; role: string; address: string }[]
}>()

const addressId = ref('')
const page = ref<SwitchLldpPage>()
const state = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
let request: AbortController | undefined

function reset() {
  request?.abort()
  request = undefined
  page.value = undefined
  state.value = 'idle'
}

watch(() => [props.siteId, props.launchId, props.deviceId], () => {
  addressId.value = ''
  reset()
}, { flush: 'sync' })

watch(() => props.addresses, () => {
  if (!props.addresses.some(address => String(address.address_id) === addressId.value)) {
    addressId.value = ''
    reset()
  }
}, { flush: 'sync' })

async function load(cursor?: string) {
  if (!props.addresses.some(address => String(address.address_id) === addressId.value)) return
  request?.abort()
  const current = new AbortController()
  request = current
  state.value = 'loading'
  page.value = undefined
  try {
    const result = await getSwitchLldpPage({
      siteId: props.siteId, launchId: props.launchId, deviceId: props.deviceId, addressId: addressId.value,
    }, { cursor, signal: current.signal })
    if (request !== current || current.signal.aborted) return
    page.value = result
    state.value = 'ready'
  } catch {
    if (request === current && !current.signal.aborted) state.value = 'error'
  }
}

watch(addressId, () => {
  reset()
  if (addressId.value) void load()
}, { flush: 'sync' })
onUnmounted(reset)
</script>

<template>
  <section aria-label="交换机当前 LLDP">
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
    <p v-if="state === 'loading'" role="status">正在读取交换机 LLDP…</p>
    <template v-else-if="state === 'error'">
      <p role="alert">当前 LLDP 数据不可用。</p>
      <button type="button" @click="load()">从首页重试</button>
    </template>
    <template v-else-if="page?.status === 'absent'">
      <p role="status">无当前 LLDP 观测记录。</p>
      <button type="button" @click="load()">刷新</button>
    </template>
    <template v-else-if="page?.status === 'observed'">
      <p>观测时间 (Unix ns)：{{ page.observed_at_ns }}</p>
      <p v-if="!page.items.length" role="status">已验证：0 个邻居。</p>
      <ul v-else>
        <li v-for="(row, index) in page.items" :key="index">
          {{ row.local_interface }} · 邻居名称 {{ row.neighbor_sysname ?? '未记录' }}
          · 邻居端口 {{ row.neighbor_interface ?? '未记录' }}
          · MAC {{ row.neighbor_mac ?? '未记录' }} · IP {{ row.neighbor_ip ?? '未记录' }}
        </li>
      </ul>
      <button type="button" @click="load()">返回首页</button>
      <button v-if="page.next_cursor !== null" type="button" @click="load(page.next_cursor)">下一页</button>
    </template>
  </section>
</template>
