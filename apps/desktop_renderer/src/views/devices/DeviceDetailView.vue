<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { getRuntimeConfig } from '../../platform/runtime'
import { siteContextMode } from '../../stores/siteContext'
import DeviceArchiveListView from './DeviceArchiveListView.vue'
import { scopedDeviceArchiveIdentity } from './deviceInventoryIdentity'
import { ArrowLeft } from '@element-plus/icons-vue'
import { useRoute, useRouter } from 'vue-router'

import DeviceDetailPanel from '../../components/device-detail/DeviceDetailPanel.vue'
import { isFeatureEnabled } from '../../features'
import { t } from '../../i18n/runtime'
import { CURRENT_SITE_CHANGED_EVENT } from '../../workspace/site-switch'

const route = useRoute()
const router = useRouter()
const deviceUuid = computed(() => String(route.params.deviceId || ''))
const opticalHistoryInterface = computed(() => typeof route.query.optical_history_interface === 'string' ? route.query.optical_history_interface : '')
const siteChanged = ref(false)
const nativeMode = computed(() => Boolean(getRuntimeConfig().integerPersistentReadOnly) || siteContextMode.value==='v2-product')
const nativeSiteId = computed(() => {
  const routeSiteId = route.query.site_id
  if (typeof routeSiteId === 'string' && routeSiteId) return routeSiteId
  return getRuntimeConfig().integerPersistentReadOnly?.siteId
})
const nativeTarget = computed(() => scopedDeviceArchiveIdentity(nativeSiteId.value,route.params.deviceId))

function leavePreviousSiteDetail(): void {
  siteChanged.value = true
  if (route.name === 'device-detail') void router.replace({ name: 'device-archives' })
}

onMounted(() => window.addEventListener(CURRENT_SITE_CHANGED_EVENT, leavePreviousSiteDetail))
onBeforeUnmount(() => window.removeEventListener(CURRENT_SITE_CHANGED_EVENT, leavePreviousSiteDetail))

function backToDevices(): void {
  void router.push({ name: 'device-archives' })
}
</script>

<template>
  <template v-if="nativeMode">
    <DeviceArchiveListView v-if="nativeTarget && !siteChanged" :key="nativeTarget.siteId+':'+nativeTarget.deviceId" :focused-device-id="nativeTarget.deviceId" :focused-site-id="nativeTarget.siteId" />
    <el-alert v-else title="设备档案局点身份无法核实，请返回档案列表。" type="error" :closable="false" />
  </template>
  <section v-else class="device-detail-page">
    <div class="page-heading">
      <div>
        <el-button link :icon="ArrowLeft" @click="backToDevices">{{ t('device_archive.back', '返回档案列表') }}</el-button>
        <h1>{{ t('nav.device-archives', '设备档案') }}</h1>
      </div>
      <RouterLink v-if="!siteChanged && deviceUuid && isFeatureEnabled('module.task_center')" :to="{ name: 'tasks', query: { device_id: deviceUuid } }">设备任务历史</RouterLink>
      <RouterLink :to="{ name: 'device-management' }">{{ t('device_archive.manage', '设备管理') }}</RouterLink>
    </div>
    <DeviceDetailPanel v-if="!siteChanged" :key="opticalHistoryInterface" :device-uuid="deviceUuid" :optical-history-interface="opticalHistoryInterface" mode="page" />
  </section>
</template>

<style scoped>
.device-detail-page {
  display: flex;
  flex-direction: column;
  width: 100%;
  min-height: calc(100dvh - var(--nc-shell-header-height) - var(--nc-content-padding) - var(--nc-content-padding));
  margin: 0;
}
.device-detail-page :deep(.device-detail-panel) { flex: 1; min-height: 0; }
.page-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 16px; }
.page-heading h1 { margin: 5px 0 0; }
</style>
