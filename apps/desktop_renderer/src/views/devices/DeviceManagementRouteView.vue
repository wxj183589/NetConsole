<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { ApiRequestError } from '../../api/client'
import { getIntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import DeviceManagementView from './DeviceManagementView.vue'
import V2IntegerDeviceManagementView from './V2IntegerDeviceManagementView.vue'

type RouteMode = 'detecting' | 'legacy' | 'integer' | 'error'

const mode = ref<RouteMode>('detecting')
const error = ref('')

onMounted(async () => {
  try {
    const ready = await getIntegerRuntimeReady()
    mode.value = ready.model === 'netconsole-v2-integer' && ready.status === 'ready' ? 'integer' : 'error'
    if (mode.value === 'error') error.value = 'V2 整数运行时就绪信息不匹配'
  } catch (cause) {
    if (cause instanceof ApiRequestError && cause.status === 404) {
      mode.value = 'legacy'
      return
    }
    mode.value = 'error'
    error.value = cause instanceof Error ? cause.message : '设备管理运行时不可用'
  }
})
</script>

<template>
  <DeviceManagementView v-if="mode === 'legacy'" />
  <V2IntegerDeviceManagementView v-else-if="mode === 'integer'" />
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
