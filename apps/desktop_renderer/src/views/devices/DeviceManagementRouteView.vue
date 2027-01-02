<script setup lang="ts">
import { defineAsyncComponent, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'

import { getIntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import { getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import V2IntegerDeviceManagementView from './V2IntegerDeviceManagementView.vue'
import DeviceManagementInventory from './DeviceManagementInventory.vue'
import { siteContextMode } from '../../stores/siteContext'

const DeviceManagementView = import.meta.env.MODE === 'v2-product' ? null : defineAsyncComponent(() => import('./DeviceManagementView.vue'))
type RouteMode = 'detecting' | 'legacy' | 'integer' | 'error'
type Scope = { siteId: string; launchId: string; persistentReadOnly: boolean; organizationRenameEnabled: boolean; organizationCreateEnabled: boolean; enrolledHistoryRead: boolean; productSurface: boolean }

const mode = ref<RouteMode>('detecting')
const scope = shallowRef<Scope>()
const error = ref('')
let controller: AbortController | undefined
let removeListener: (() => void) | undefined
let selectedRuntime = ''
let trustedProductMode = siteContextMode.value === 'v2-product'

async function selectRuntime(): Promise<void> {
  const config = getRuntimeConfig()
  const persistent = config.hostType === 'electron' ? config.integerPersistentReadOnly : undefined
  const test = config.hostType === 'electron' ? config.integerTest : undefined
  if (persistent || siteContextMode.value === 'v2-product') trustedProductMode = true
  const productSurface = trustedProductMode
  const binding = productSurface ? persistent : test
  const key = binding ? `${config.apiBaseUrl}:${binding.launchId}:${binding.siteId}:${persistent ? 'product' : 'test'}` : productSurface ? 'product-unbound' : 'legacy'
  if (selectedRuntime === key) return
  selectedRuntime = key
  controller?.abort()
  scope.value = undefined
  if (!binding) {
    if (productSurface || import.meta.env.MODE === 'v2-product') {
      mode.value = 'error'
      error.value = 'V2 Product 授权范围未加载，已拒绝回退旧设备页面'
    } else mode.value = 'legacy'
    return
  }
  mode.value = 'detecting'
  const signal = (controller = new AbortController()).signal
  try {
    const ready = await getIntegerRuntimeReady(signal)
    if (signal.aborted) return
    if (
      ready.model !== 'netconsole-v2-integer' || ready.schema_version !== 1 || ready.status !== 'ready'
      || String(ready.site_id) !== binding.siteId || ready.launch_id !== binding.launchId
    ) throw new Error('V2 整数运行时就绪信息不匹配')
    scope.value = {
      siteId: binding.siteId,
      launchId: binding.launchId,
      persistentReadOnly: Boolean(persistent) && ready.write_enabled !== true,
      organizationRenameEnabled: ready.organization_rename_enabled === true,
      organizationCreateEnabled: ready.organization_create_enabled === true,
      enrolledHistoryRead: ready.enrolled_history_read === true,
      productSurface,
    }
    mode.value = 'integer'
  } catch (cause) {
    if (signal.aborted) return
    mode.value = 'error'
    error.value = cause instanceof Error ? cause.message : '设备管理运行时不可用'
  }
}

watch(siteContextMode, mode => {
  if (mode === 'v2-product' && !trustedProductMode) {
    trustedProductMode = true
    void selectRuntime()
  }
}, { flush: 'sync' })
onMounted(() => {
  removeListener = onPlatformRuntimeStatusChanged((status) => {
    if (status.state === 'ready') void selectRuntime()
    else {
      controller?.abort()
      scope.value = undefined
      if (selectedRuntime !== 'legacy') mode.value = 'detecting'
      selectedRuntime = ''
    }
  })
  void selectRuntime()
})

onBeforeUnmount(() => {
  controller?.abort()
  removeListener?.()
})
</script>

<template>
  <DeviceManagementView v-if="mode === 'legacy'" />
  <DeviceManagementInventory
    v-else-if="mode === 'integer' && scope?.productSurface"
    :key="`${scope.siteId}:${scope.launchId}`"
    :expected-site-id="scope.siteId"
    :expected-launch-id="scope.launchId"
    :organization-rename-enabled="scope.organizationRenameEnabled"
    :organization-create-enabled="scope.organizationCreateEnabled"
    :enrolled-history-read="scope.enrolledHistoryRead"
  />
  <V2IntegerDeviceManagementView
    v-else-if="mode === 'integer' && scope"
    :key="`${scope.siteId}:${scope.launchId}`"
    :expected-site-id="scope.siteId"
    :expected-launch-id="scope.launchId"
    :persistent-read-only="scope.persistentReadOnly"
    :product-surface="scope.productSurface"
  />
  <section v-else-if="mode === 'error'" class="device-management-runtime-error">
    <el-alert :title="error || '设备管理运行时不可用'" type="error" :closable="false" show-icon />
  </section>
  <section v-else class="device-management-runtime-loading" aria-busy="true">
    <el-skeleton :rows="6" animated />
  </section>
</template>

<style scoped>
.device-management-runtime-error,
.device-management-runtime-loading {
  width: 100%;
  padding: 24px;
}
</style>
