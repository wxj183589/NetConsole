<script setup lang="ts">
import { defineAsyncComponent, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'

import { getIntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import { getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import V2IntegerDeviceManagementView from './V2IntegerDeviceManagementView.vue'

const DeviceManagementView = defineAsyncComponent(() => import('./DeviceManagementView.vue'))
type RouteMode = 'detecting' | 'legacy' | 'integer' | 'error'
type Scope = { siteId: string; launchId: string }

const mode = ref<RouteMode>('detecting')
const scope = shallowRef<Scope>()
const error = ref('')
let controller: AbortController | undefined
let removeListener: (() => void) | undefined
let selectedRuntime = ''

async function selectRuntime(): Promise<void> {
  const config = getRuntimeConfig()
  const binding = config.hostType === 'electron' ? config.integerTest : undefined
  const key = binding ? `${config.apiBaseUrl}:${binding.launchId}:${binding.siteId}` : 'legacy'
  if (selectedRuntime === key) return
  selectedRuntime = key
  controller?.abort()
  scope.value = undefined
  if (!binding) {
    mode.value = 'legacy'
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
    scope.value = binding
    mode.value = 'integer'
  } catch (cause) {
    if (signal.aborted) return
    mode.value = 'error'
    error.value = cause instanceof Error ? cause.message : '设备管理运行时不可用'
  }
}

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
  <V2IntegerDeviceManagementView
    v-else-if="mode === 'integer' && scope"
    :key="`${scope.siteId}:${scope.launchId}`"
    :expected-site-id="scope.siteId"
    :expected-launch-id="scope.launchId"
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
