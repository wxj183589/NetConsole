<script setup lang="ts">
import { onUnmounted, ref, watch } from 'vue'

import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import { collectSwitchLldp, getSwitchLldpCollectionStatus, getSwitchLldpPage } from '../../api/v2SwitchLldp'
import type { SwitchLldpCollectionResult, SwitchLldpPage, SwitchLldpScope } from '../../api/v2SwitchLldpScope'
import V2CollectionHistoryPanel from './V2CollectionHistoryPanel.vue'

const props = defineProps<{
  siteId: IntegerWireId
  launchId: string
  deviceId: IntegerWireId
  addresses: { address_id: IntegerWireId; role: string; address: string }[]
}>()

const addressId = ref('')
const page = ref<SwitchLldpPage>()
const state = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
const collectionAvailable = ref(false)
const availabilityState = ref<'idle' | 'checking' | 'ready' | 'unavailable'>('idle')
const collecting = ref(false)
const collectionResult = ref<SwitchLldpCollectionResult>()
const collectionUnconfirmed = ref(false)
let request: AbortController | undefined
let collectionRequest: AbortController | undefined

function currentScope(): SwitchLldpScope {
  return { siteId: props.siteId, launchId: props.launchId, deviceId: props.deviceId, addressId: addressId.value }
}

function hasAddress() {
  return props.addresses.some(address => String(address.address_id) === addressId.value)
}

function reset() {
  request?.abort()
  request = undefined
  collectionRequest?.abort()
  collectionRequest = undefined
  collectionAvailable.value = false
  availabilityState.value = 'idle'
  collecting.value = false
  collectionResult.value = undefined
  collectionUnconfirmed.value = false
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
  if (!hasAddress() || collecting.value) return
  request?.abort()
  const current = new AbortController()
  request = current
  state.value = 'loading'
  page.value = undefined
  collectionAvailable.value = false
  availabilityState.value = 'checking'
  const scope = currentScope()
  // Read-only availability is independent from Dynamic current lookup; a
  // missing/invalid status response cannot grant a collection action.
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
  try {
    const result = await getSwitchLldpPage(scope, { cursor, signal: current.signal })
    if (request !== current || current.signal.aborted) return
    page.value = result
    state.value = 'ready'
  } catch {
    if (request === current && !current.signal.aborted) state.value = 'error'
  }
}

async function collect() {
  if (!hasAddress() || !collectionAvailable.value || collecting.value) return
  const scope = currentScope()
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
  collectionUnconfirmed.value = false
  try {
    const result = await collectSwitchLldp(scope, current.signal)
    if (collectionRequest !== current || current.signal.aborted) return
    collectionResult.value = result
    collecting.value = false
    await load()
  } catch {
    if (collectionRequest === current && !current.signal.aborted) {
      collectionUnconfirmed.value = true
    }
  } finally {
    if (collectionRequest === current) {
      collectionRequest = undefined
      collecting.value = false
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
    <div v-if="addressId">
      <button v-if="collectionAvailable && !collecting" type="button" @click="collect">采集一次 LLDP</button>
      <p v-if="collecting" role="status">正在执行已批准的 LLDP 采集并保存原始数据…</p>
      <p v-else-if="collectionResult?.status === 'observed'" role="status">
        本次采集已发布：{{ collectionResult.count }} 个邻居。
      </p>
      <p v-else-if="collectionResult?.status === 'raw_only'" role="alert">
        原始数据已保存，但未更新当前 LLDP 观测。
        {{ collectionResult.reason === 'parse_failed' ? '解析失败。' : collectionResult.reason === 'cancelled' ? '采集已取消。' : '发布未确认。' }}
        下方如有记录，为已有当前观测，不代表本次采集结果。
      </p>
      <p v-else-if="collectionUnconfirmed" role="alert">
        本次采集结果未确认。不会自动重试，请刷新核对当前数据及独立批准状态。
      </p>
      <p v-else-if="availabilityState === 'checking'" role="status">正在核对独立采集批准…</p>
      <p v-else-if="availabilityState === 'unavailable'">独立采集批准状态不可用。</p>
      <p v-else-if="availabilityState === 'ready' && !collectionAvailable">当前无可用的独立采集批准。</p>
      <button v-if="collectionUnconfirmed && state === 'idle'" type="button" @click="load()">刷新状态与当前记录</button>
    </div>
    <p v-if="state === 'loading'" role="status">正在读取交换机 LLDP…</p>
    <template v-else-if="state === 'error'">
      <p role="alert">当前 LLDP 数据不可用。</p>
      <button type="button" :disabled="collecting" @click="load()">从首页重试</button>
    </template>
    <template v-else-if="page?.status === 'absent'">
      <p role="status">无当前 LLDP 观测记录。</p>
      <button type="button" :disabled="collecting" @click="load()">刷新</button>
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
      <button type="button" :disabled="collecting" @click="load()">返回首页</button>
      <button v-if="page.next_cursor !== null" type="button" :disabled="collecting" @click="load(page.next_cursor)">下一页</button>
    </template>
    <V2CollectionHistoryPanel
      v-if="addressId"
      :site-id="props.siteId" :launch-id="props.launchId" operation="SWITCH_LLDP"
      :device-id="props.deviceId" :address-id="addressId" />
  </section>
</template>
