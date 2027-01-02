<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { connectionHistoryMac, type AcFitApConnectionHistoryTarget } from '../../api/v2AcFitApConnectionHistory'
import { getSwitchManagementAddressHistory, type ClosedManagementAddress } from '../../api/v2DeviceInventory'
import { validIntegerId } from '../../api/v2IntegerCatalog'
import { getRuntimeConfig } from '../../platform/runtime'
import { formatBusinessDateTime } from '../../utils/dateTime'
import { identity } from './deviceInventoryIdentity'
import AcFitApConnectionHistory from '../ac-management/AcFitApConnectionHistory.vue'
import AcFitApHistoryEvents from '../ac-management/AcFitApHistoryEvents.vue'
import V2CollectionHistoryPanel from './V2CollectionHistoryPanel.vue'
import V2DeviceDiagnosticTaskHistory from './V2DeviceDiagnosticTaskHistory.vue'
import V2DeviceSoftwareVersionHistory from './V2DeviceSoftwareVersionHistory.vue'

const props = defineProps<{ siteId: string; launchId: string; deviceId: string; deviceKind: string }>()
const expanded = ref(false)
const loading = ref(false)
const error = ref(false)
const items = ref<ClosedManagementAddress[]>([])
const selected = ref<ClosedManagementAddress>()
const showDiagnosticHistory = ref(false)
const connectionMacQuery = ref('')
const connectionTarget = ref<AcFitApConnectionHistoryTarget>()
const next = ref<string | null>(null)
const cursor = ref<string | null>(null)
let pending: AbortController | undefined
let requestedBefore: string | null = null

function reset() {
  pending?.abort()
  pending = undefined
  expanded.value = false
  loading.value = false
  error.value = false
  items.value = []
  selected.value = undefined
  next.value = null
  cursor.value = null
  requestedBefore = null
}
watch(() => [props.siteId, props.launchId, props.deviceId, props.deviceKind], reset, { flush: 'sync' })
watch(selected, () => {
  connectionMacQuery.value = ''
  connectionTarget.value = undefined
}, { flush: 'sync' })
onBeforeUnmount(reset)

function formatTime(value: string | null): string {
  return value === null ? '未记录' : formatBusinessDateTime(new Date(Number(BigInt(value) / 1_000_000n)))
}

async function load(before: string | null) {
  pending?.abort()
  const request = pending = new AbortController()
  requestedBefore = before
  const { siteId, launchId, deviceId } = props
  const current = () => {
    if (pending !== request || request.signal.aborted || !expanded.value) return false
    const runtime = getRuntimeConfig()
    return runtime.hostType === 'electron' && runtime.integerPersistentReadOnly?.siteId === siteId
      && runtime.integerPersistentReadOnly.launchId === launchId
  }
  loading.value = true
  error.value = false
  if (props.deviceKind === 'ac') selected.value = undefined
  try {
    if (!current()) { error.value = true; return }
    const page = await getSwitchManagementAddressHistory(siteId, launchId, deviceId, before, request.signal)
    if (!current()) return
    if (page.model !== 'netconsole-v2-integer' || page.schema_version !== 1 || identity(page.site_id) !== siteId
      || page.launch_id !== launchId || identity(page.device_id) !== deviceId || !Array.isArray(page.items) || page.items.length > 20) {
      throw new Error('历史管理地址范围不一致')
    }
    let previous = before === null ? null : BigInt(before)
    for (const item of page.items) {
      const id = BigInt(identity(item.address_id))
      if (id <= 0n || (previous !== null && id >= previous)
        || (item.role !== 'PRIMARY' && item.role !== 'BACKUP') || typeof item.address !== 'string'
        || !/^[0-9a-f:.]{2,45}$/i.test(item.address) || typeof item.closed_at_ns !== 'string' || !validIntegerId(item.closed_at_ns)
        || (item.opened_at_ns !== null && (typeof item.opened_at_ns !== 'string' || !validIntegerId(item.opened_at_ns)
          || BigInt(item.opened_at_ns) >= BigInt(item.closed_at_ns)))) throw new Error('历史管理地址数据无效')
      previous = id
    }
    const pageNext = page.next_cursor === null ? null : identity(page.next_cursor)
    if (pageNext !== null && (page.items.length !== 20 || pageNext !== String(previous))) {
      throw new Error('历史管理地址分页无效')
    }
    cursor.value = before
    items.value = page.items
    next.value = pageNext
    selected.value = undefined
  } catch {
    if (pending === request && !request.signal.aborted) error.value = true
  } finally {
    if (pending === request) { pending = undefined; loading.value = false }
  }
}

function toggle() {
  if (expanded.value) { reset(); return }
  expanded.value = true
  void load(null)
}

function select(row: ClosedManagementAddress) {
  showDiagnosticHistory.value = false
  selected.value = row
}

function openConnectionHistory() {
  const address = selected.value
  const apMac = connectionHistoryMac(connectionMacQuery.value)
  if (!address || !apMac || props.deviceKind !== 'ac') return
  const { siteId, launchId, deviceId } = props
  connectionTarget.value = { siteId, launchId, acId: deviceId, addressId: identity(address.address_id),
    role: address.role, address: address.address, apMac }
}
</script>

<template>
  <div class="closed-address-history">
    <el-button link type="primary" data-testid="switch-address-history-toggle" :aria-expanded="expanded" @click="toggle">
      {{ expanded ? '收起历史地址' : '查看历史地址' }}
    </el-button>
    <template v-if="expanded">
      <p v-if="error" role="alert">历史管理地址读取失败。<el-button link type="primary" @click="load(requestedBefore)">重试</el-button></p>
      <p v-else-if="loading" role="status">正在读取历史管理地址…</p>
      <p v-else-if="!items.length" role="status">暂无已关闭的管理地址。</p>
      <ul v-if="items.length" class="closed-address-list">
        <li v-for="row in items" :key="String(row.address_id)">
          <el-button link type="primary" :data-testid="'switch-closed-address-' + row.address_id" :disabled="loading || error"
            :aria-pressed="selected?.address_id === row.address_id" @click="select(row)">
            {{ row.role === 'PRIMARY' ? '主用' : '备用' }} · {{ row.address }}
          </el-button>
          <span>关闭于 {{ formatTime(row.closed_at_ns) }}</span>
        </li>
      </ul>
      <el-button v-if="cursor !== null" link :disabled="loading" @click="load(null)">回到最新</el-button>
      <el-button v-if="next !== null" link :disabled="loading" @click="load(next)">下一页历史地址</el-button>
      <section v-if="selected && !error" :key="String(selected.address_id)">
        <div>地址 ID {{ selected.address_id }} · 启用时间 {{ formatTime(selected.opened_at_ns) }}</div>
        <template v-if="deviceKind === 'switch'">
          <V2CollectionHistoryPanel :site-id="siteId" :launch-id="launchId" :device-id="deviceId"
            :address-id="selected.address_id" :address-role="selected.role" operation="SWITCH_LLDP"
            persisted-switch-lldp lock-switch-address />
          <V2CollectionHistoryPanel :site-id="siteId" :launch-id="launchId" :device-id="deviceId"
            :address-id="selected.address_id" :address-role="selected.role" operation="SWITCH_PORT_INVENTORY"
            persisted-switch-ports lock-switch-address />
        </template>
        <template v-else-if="deviceKind === 'mr'">
          <V2CollectionHistoryPanel v-for="operation in (['MR_MESH_LINK', 'MR_MESH_SWITCH_HISTORY', 'MR_CHANNEL_BUSY'] as const)"
            :key="operation" :site-id="siteId" :launch-id="launchId" :device-id="deviceId"
            :address-id="selected.address_id" :address-role="selected.role" :operation="operation" />
        </template>
        <template v-else-if="deviceKind === 'ac'">
          <V2CollectionHistoryPanel v-for="operation in (['AC_FIT_AP_RESOURCES', 'AC_MESH_LINK'] as const)"
            :key="operation" :site-id="siteId" :launch-id="launchId" :device-id="deviceId"
            :address-id="selected.address_id" :address-role="selected.role" :operation="operation" />
          <AcFitApHistoryEvents :site-id="siteId" :launch-id="launchId" :ac-id="deviceId"
            :address-id="selected.address_id" :closed-at-ns="selected.closed_at_ns" />
          <form class="closed-ac-connection-query" @submit.prevent="openConnectionHistory">
            <label>AP MAC <input v-model.trim="connectionMacQuery" type="search" maxlength="24" placeholder="0011-2233-4455" /></label>
            <el-button native-type="submit" :disabled="!connectionHistoryMac(connectionMacQuery)">查询连接记录</el-button>
          </form>
          <AcFitApConnectionHistory v-if="connectionTarget" :target="connectionTarget" :ac-name="'AC ID ' + deviceId"
            :closed-at-ns="selected.closed_at_ns" @close="connectionTarget = undefined" />
        </template>
        <el-button link type="primary" :aria-expanded="showDiagnosticHistory"
          @click="showDiagnosticHistory = !showDiagnosticHistory">
          {{ showDiagnosticHistory ? '收起诊断与软件版本历史' : '查看诊断与软件版本历史' }}
        </el-button>
        <template v-if="showDiagnosticHistory">
          <V2DeviceDiagnosticTaskHistory :site-id="siteId" :launch-id="launchId" :device-id="deviceId"
            :address-id="selected.address_id" :address-role="selected.role" :address="selected.address" />
          <V2DeviceSoftwareVersionHistory :site-id="siteId" :launch-id="launchId" :device-id="deviceId"
            :address-id="identity(selected.address_id)" />
        </template>
      </section>
    </template>
  </div>
</template>

<style scoped>
.closed-address-list { padding: 0; list-style: none; }
.closed-address-list li { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 10px; }
.closed-address-list :deep(.el-button span) { white-space: normal; overflow-wrap: anywhere; }
.closed-address-list [aria-pressed='true'] { text-decoration: underline; }
.closed-address-list li > span { color: var(--nc-text-secondary); }
.closed-ac-connection-query { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 8px 0; }
</style>
