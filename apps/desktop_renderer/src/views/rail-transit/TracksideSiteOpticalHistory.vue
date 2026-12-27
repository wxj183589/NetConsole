<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'

import {
  getIntegerCatalogDevice,
  listIntegerCatalogDevices,
  type IntegerCatalogDevice,
  type IntegerWireId,
} from '../../api/v2IntegerCatalog'
import { tracksideApId } from '../../api/v2TracksideApScope'
import V2CollectionHistoryPanel from '../devices/V2CollectionHistoryPanel.vue'

const props = defineProps<{ siteId: IntegerWireId; launchId: string }>()

type Address = { address_id: IntegerWireId; role: 'PRIMARY' | 'BACKUP'; address: string }

const visible = ref(false)
const loadingDevices = ref(false)
const loadingAddresses = ref(false)
const error = ref('')
const devices = ref<IntegerCatalogDevice[]>([])
const selectedDeviceId = ref('')
const addresses = ref<Address[]>([])
const selectedAddressId = ref('')
let generation = 0
let controller: AbortController | undefined

function tracksideDeviceId(value: unknown): string | null {
  try { return tracksideApId(value) } catch { return null }
}

function reset() {
  generation += 1
  controller?.abort()
  controller = undefined
  loadingDevices.value = false
  loadingAddresses.value = false
  error.value = ''
  devices.value = []
  selectedDeviceId.value = ''
  addresses.value = []
  selectedAddressId.value = ''
}

function cursorAdvances(previous: IntegerWireId | undefined, next: IntegerWireId | null): next is IntegerWireId {
  if (next === null) return false
  try {
    const nextId = tracksideApId(next)
    return previous === undefined || BigInt(nextId) > BigInt(tracksideApId(previous))
  } catch {
    return false
  }
}

watch(() => [props.siteId, props.launchId], () => {
  visible.value = false
  reset()
})
onBeforeUnmount(reset)

async function open() {
  reset()
  visible.value = true
  const current = ++generation
  const request = controller = new AbortController()
  const siteId = String(props.siteId)
  loadingDevices.value = true
  try {
    const found: IntegerCatalogDevice[] = []
    let afterId: IntegerWireId | undefined
    do {
      const page = await listIntegerCatalogDevices(siteId, { kind: 'fit_ap', afterId, limit: 500, signal: request.signal })
      if (request.signal.aborted || current !== generation) return
      if (String(page.site_id) !== siteId || page.launch_id !== props.launchId
        || !Array.isArray(page.items) || page.items.some(item => !tracksideDeviceId(item.device_id) || item.kind !== 'fit_ap')
        || new Set([...found, ...page.items].map(item => String(item.device_id))).size !== found.length + page.items.length
        || (page.has_more && !cursorAdvances(afterId, page.next_cursor))) {
        throw new Error('FIT-AP 登记范围已变化')
      }
      found.push(...page.items.filter(item => !item.retired))
      afterId = page.has_more ? page.next_cursor ?? undefined : undefined
      if (!page.has_more) break
    } while (true)
    if (request.signal.aborted || current !== generation) return
    devices.value = found
  } catch {
    if (!request.signal.aborted && current === generation) error.value = '当前局点的 FIT-AP 登记范围不可读取。'
  } finally {
    if (current === generation) loadingDevices.value = false
  }
}

async function loadAddresses(deviceId: string) {
  controller?.abort()
  const current = ++generation
  const request = controller = new AbortController()
  addresses.value = []
  selectedAddressId.value = ''
  error.value = ''
  loadingAddresses.value = true
  try {
    const found: Address[] = []
    let afterAddressId: IntegerWireId | undefined
    let controllerId: string | null | undefined
    do {
      const detail = await getIntegerCatalogDevice(String(props.siteId), deviceId, {
        afterAddressId,
        signal: request.signal,
      })
      if (request.signal.aborted || current !== generation) return
      if (String(detail.site_id) !== String(props.siteId) || detail.launch_id !== props.launchId
        || String(detail.device.device_id) !== deviceId || detail.device.kind !== 'fit_ap' || detail.device.retired
        || !Array.isArray(detail.addresses.items)
        || (detail.addresses.has_more && !cursorAdvances(afterAddressId, detail.addresses.next_cursor))) {
        throw new Error('FIT-AP 登记地址已变化')
      }
      const nextControllerId = detail.controller_id === null ? null : tracksideDeviceId(detail.controller_id)
      if ((detail.controller_id !== null && nextControllerId === null)
        || (controllerId !== undefined && nextControllerId !== controllerId)) {
        throw new Error('FIT-AP AC 关联已变化')
      }
      controllerId = nextControllerId
      found.push(...detail.addresses.items.filter((item): item is Address =>
        (item.role === 'PRIMARY' || item.role === 'BACKUP') && tracksideDeviceId(item.address_id) !== null
        && typeof item.address === 'string' && item.address.length > 0,
      ))
      if (new Set(found.map(item => String(item.address_id))).size !== found.length) {
        throw new Error('FIT-AP 登记地址重复')
      }
      if (new Set(found.map(item => item.role)).size !== found.length) {
        throw new Error('FIT-AP PRIMARY/BACKUP 地址角色重复')
      }
      afterAddressId = detail.addresses.has_more ? detail.addresses.next_cursor ?? undefined : undefined
      if (!detail.addresses.has_more) break
    } while (true)
    if (request.signal.aborted || current !== generation) return
    if (controllerId === null) {
      error.value = '该 FIT-AP 尚未关联 AC。'
      return
    }
    addresses.value = found
    selectedAddressId.value = String(found.find(item => item.role === 'PRIMARY')?.address_id ?? found[0]?.address_id ?? '')
    if (!found.length) error.value = '该 FIT-AP 没有已登记的主管理或备用地址。'
  } catch {
    if (!request.signal.aborted && current === generation) error.value = 'FIT-AP 地址登记不可读取或已变化。'
  } finally {
    if (current === generation) loadingAddresses.value = false
  }
}

watch(selectedDeviceId, value => {
  if (value) void loadAddresses(value)
  else {
    addresses.value = []
    selectedAddressId.value = ''
  }
})
</script>

<template>
  <el-button data-testid="trackside-site-optical-history-open" :disabled="loadingDevices" @click="open">
    站级光衰历史
  </el-button>
  <el-dialog v-model="visible" title="轨旁 AP 光衰历史" width="min(960px, 92vw)" destroy-on-close>
    <div class="site-optical-history-selectors">
      <el-select v-model="selectedDeviceId" filterable clearable :loading="loadingDevices" placeholder="选择 FIT-AP">
        <el-option v-for="device in devices" :key="String(device.device_id)" :label="device.name + ' · ' + device.device_id" :value="String(device.device_id)" />
      </el-select>
      <el-select v-model="selectedAddressId" clearable :disabled="loadingAddresses || !addresses.length" placeholder="选择管理地址">
        <el-option v-for="address in addresses" :key="String(address.address_id)" :label="address.role === 'PRIMARY' ? '主管理 · ' + address.address : '备用 · ' + address.address" :value="String(address.address_id)" />
      </el-select>
    </div>
    <el-alert v-if="loadingDevices || loadingAddresses" title="正在读取已登记 FIT-AP 范围" type="info" :closable="false" />
    <el-alert v-else-if="error" :title="error" type="warning" :closable="false" />
    <el-alert v-else-if="!devices.length" title="当前局点没有已登记 FIT-AP" type="info" :closable="false" />
    <V2CollectionHistoryPanel
      v-else-if="selectedDeviceId && addresses.find(item => String(item.address_id) === selectedAddressId)"
      :key="String(siteId) + ':' + launchId + ':' + selectedDeviceId + ':' + selectedAddressId"
      :site-id="siteId" :launch-id="launchId" operation="FIT_AP_OPTICAL" :device-id="selectedDeviceId"
      :address-id="selectedAddressId" :address-role="addresses.find(item => String(item.address_id) === selectedAddressId)?.role"
    />
  </el-dialog>
</template>

<style scoped>
.site-optical-history-selectors { display: grid; grid-template-columns: minmax(12rem, 1fr) minmax(12rem, 1fr); gap: .75rem; margin-bottom: 1rem; }
@media (max-width: 640px) { .site-optical-history-selectors { grid-template-columns: 1fr; } }
</style>
