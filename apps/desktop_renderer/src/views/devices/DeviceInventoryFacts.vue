<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { getFitApOpticalPage } from '../../api/v2FitApOptical'
import { getSwitchLldpPage } from '../../api/v2SwitchLldp'
import type { FitApOpticalPage } from '../../api/v2FitApOpticalScope'
import type { SwitchLldpPage } from '../../api/v2SwitchLldpScope'
import type { InventoryDetail } from '../../api/v2DeviceInventory'
import { getRuntimeConfig } from '../../platform/runtime'
import { formatBusinessDateTime } from '../../utils/dateTime'
import { identity } from './deviceInventoryIdentity'

const props = defineProps<{ siteId: string; launchId: string; detail: InventoryDetail }>()
const selectedAddress = ref('')
const state = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
const lldp = ref<SwitchLldpPage>()
const optical = ref<FitApOpticalPage>()
const addresses = computed(() => props.detail.addresses.items.filter(row => row.role === 'PRIMARY' || row.role === 'BACKUP'))
const kind = computed(() => props.detail.device.kind)
const next = computed(() => lldp.value?.next_cursor ?? optical.value?.next_cursor ?? null)
let request: AbortController | undefined

function resetFacts() {
  request?.abort()
  request = undefined
  lldp.value = undefined
  optical.value = undefined
  state.value = 'idle'
}
function resetScope() { selectedAddress.value = ''; resetFacts() }
watch(() => [props.siteId, props.launchId, props.detail.device.device_id, kind.value], resetScope, { flush: 'sync' })
watch(addresses, rows => {
  if (!rows.some(row => identity(row.address_id) === selectedAddress.value)) resetScope()
}, { flush: 'sync' })
onBeforeUnmount(resetFacts)

function formatTime(value: string | null) {
  if (typeof value !== 'string' || !/^[1-9][0-9]{0,18}$/.test(value)) return '未记录'
  const formatted = formatBusinessDateTime(new Date(Number(BigInt(value) / 1_000_000n)))
  return formatted === '--' ? '未记录' : formatted
}
function power(value: number | null) {
  return typeof value === 'number' && Number.isFinite(value) ? String(value) : '未记录'
}
function current(site: string, launch: string, device: string, address: string) {
  const runtime = getRuntimeConfig()
  return runtime.hostType === 'electron' && runtime.integerPersistentReadOnly?.siteId === site
    && runtime.integerPersistentReadOnly.launchId === launch
    && props.siteId === site && props.launchId === launch
    && identity(props.detail.site_id) === site && props.detail.launch_id === launch
    && identity(props.detail.device.device_id) === device && selectedAddress.value === address
    && addresses.value.some(row => identity(row.address_id) === address)
}
async function read(cursor?: string) {
  resetFacts()
  const site = props.siteId, launch = props.launchId, device = identity(props.detail.device.device_id)
  const address = selectedAddress.value
  try {
    if (!address) return
    if (!current(site, launch, device, address)) { state.value = 'error'; return }
  } catch { state.value = 'error'; return }
  const controller = request = new AbortController()
  state.value = 'loading'
  try {
    if (kind.value === 'switch') {
      const response = await getSwitchLldpPage({ siteId: site, launchId: launch, deviceId: device, addressId: address },
        { cursor, signal: controller.signal })
      if (request !== controller || controller.signal.aborted) return
      if (!current(site, launch, device, address)) { state.value = 'error'; return }
      lldp.value = response
    } else if (kind.value === 'fit_ap') {
      const response = await getFitApOpticalPage({ siteId: site, launchId: launch, fitApId: device, addressId: address },
        { after: cursor, signal: controller.signal })
      if (request !== controller || controller.signal.aborted) return
      if (!current(site, launch, device, address)) { state.value = 'error'; return }
      optical.value = response
    } else return
    state.value = 'ready'
  } catch {
    if (request === controller && !controller.signal.aborted) state.value = 'error'
  }
}
function selectAddress(id: string) {
  selectedAddress.value = id
  void read()
}
</script>

<template>
  <section class="device-detail-section inventory-facts" :aria-label="kind === 'switch' ? '当前 LLDP 邻居' : '当前 AP 光功率'">
    <h3>{{ kind === 'switch' ? '当前 LLDP 邻居' : '当前 AP 光功率' }}</h3>
    <p v-if="!addresses.length">没有已配置的管理地址。</p>
    <div v-else class="fact-addresses" role="group" aria-label="选择要查看的管理地址">
      <button v-for="address in addresses" :key="identity(address.address_id)" type="button"
        class="fact-address" :aria-pressed="selectedAddress === identity(address.address_id)"
        @click="selectAddress(identity(address.address_id))">
        {{ address.role === 'PRIMARY' ? '主' : '备' }} · {{ address.address }}
      </button>
    </div>
    <p v-if="state === 'idle' && addresses.length">选择管理地址读取已保存的观测记录，不启动采集。</p>
    <p v-else-if="state === 'loading'" role="status">正在读取已保存的观测记录…</p>
    <p v-else-if="state === 'error'" role="alert">当前观测资料无法核验，请重新读取。</p>
    <template v-else-if="lldp">
      <p v-if="lldp.status === 'absent'" role="status">该地址没有当前 LLDP 观测记录。</p>
      <template v-else>
        <p>观测时间：{{ formatTime(lldp.observed_at_ns) }}</p>
        <p v-if="!lldp.items.length" role="status">已验证：0 个邻居。</p>
        <dl v-for="(row, index) in lldp.items" :key="index" class="fact-row">
          <dt>本地接口</dt><dd>{{ row.local_interface }}</dd>
          <dt>邻居名称</dt><dd>{{ row.neighbor_sysname ?? '未记录' }}</dd>
          <dt>邻居接口</dt><dd>{{ row.neighbor_interface ?? '未记录' }}</dd>
          <dt>邻居 MAC</dt><dd>{{ row.neighbor_mac ?? '未记录' }}</dd>
          <dt>邻居 IP</dt><dd>{{ row.neighbor_ip ?? '未记录' }}</dd>
        </dl>
      </template>
    </template>
    <template v-else-if="optical">
      <p v-if="!optical.items.length" role="status">该地址没有已验证的当前光功率记录。</p>
      <dl v-for="(row, index) in optical.items" :key="index" class="fact-row">
        <dt>接口</dt><dd>{{ row.interface }}</dd>
        <dt>接收 (dBm)</dt><dd>{{ power(row.rx_dbm) }}</dd>
        <dt>发送 (dBm)</dt><dd>{{ power(row.tx_dbm) }}</dd>
        <dt>观测时间</dt><dd>{{ formatTime(row.observed_at_ns) }}</dd>
      </dl>
    </template>
    <div v-if="selectedAddress && state !== 'loading'" class="fact-actions">
      <el-button link @click="read()">重新读取</el-button>
      <el-button v-if="next !== null" link @click="read(next)">下一页</el-button>
    </div>
  </section>
</template>

<style scoped>
.inventory-facts { padding-block: var(--nc-space-3); border-block-start: 1px solid var(--nc-divider); }
.inventory-facts h3 { margin: 0 0 var(--nc-space-2); font-size: var(--nc-font-size-sm); }
.inventory-facts p { color: var(--nc-text-secondary); font-size: var(--nc-font-size-sm); }
.fact-addresses, .fact-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.fact-address { font: inherit; max-width: 100%; overflow-wrap: anywhere; padding: 4px 9px; border: 1px solid var(--el-border-color); border-radius: 5px; background: var(--el-bg-color); color: var(--el-text-color-primary); cursor: pointer; }
.fact-address[aria-pressed="true"] { color: var(--el-color-primary); border-color: var(--el-color-primary); }
.fact-row { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 4px 12px; padding-block: 8px; border-block-end: 1px solid var(--nc-divider); font-size: var(--nc-font-size-sm); }
.fact-row dt { color: var(--nc-text-secondary); }
.fact-row dd { margin: 0; overflow-wrap: anywhere; }
</style>
