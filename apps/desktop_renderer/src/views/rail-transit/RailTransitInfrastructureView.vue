<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute } from 'vue-router'
import InfrastructureWorkbench from '../../components/rail-transit/base-data/InfrastructureWorkbench.vue'
import InfrastructureCatalogWorkbench from '../../components/rail-transit/base-data/InfrastructureCatalogWorkbench.vue'
import { activeSiteContext, refreshSiteContext, siteContextMode } from '../../stores/siteContext'
import { getIntegerCatalogSiteProfile, getIntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import { getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { identity } from '../devices/deviceInventoryIdentity'
import { BEFORE_SITE_SWITCH_EVENT } from '../../workspace/site-switch'
import type { BeforeSiteSwitchDetail } from '../../workspace/site-switch'
import { observeDeviceInventoryChanged, type DeviceInventoryChangedDetail } from '../../workspace/device-inventory-events'
import { t } from '../../i18n/runtime'

const route = useRoute()
const workbench = ref<InstanceType<typeof InfrastructureWorkbench>>()
const siteId = computed(() => activeSiteContext.value?.siteId || '')
const siteError = ref('')
let stopObservingDeviceInventory: (() => void) | undefined
let removeRuntimeListener: (() => void) | undefined
let productRequest: AbortController | undefined
const productMode = ref(Boolean(getRuntimeConfig().integerPersistentReadOnly) || siteContextMode.value === 'v2-product')
const scope = ref<{ siteId: string; launchId: string; siteName: string }>()
const productError = ref('')
function clearProductScope(): void {
  productRequest?.abort()
  scope.value = undefined
}
async function loadProductScope(): Promise<void> {
  clearProductScope()
  productError.value = ''
  const runtime = getRuntimeConfig()
  const binding = runtime.hostType === 'electron' ? runtime.integerPersistentReadOnly : undefined
  if (!binding) {
    productError.value = 'V2 组织结构未获得受信局点范围'
    return
  }
  const request = productRequest = new AbortController()
  try {
    const ready = await getIntegerRuntimeReady(request.signal)
    if (request.signal.aborted) return
    if (ready.model !== 'netconsole-v2-integer' || ready.schema_version !== 1 || ready.status !== 'ready'
      || ready.profile !== 'persistent-readonly' || identity(ready.site_id) !== binding.siteId || ready.launch_id !== binding.launchId) {
      throw new Error('V2 组织结构局点已变更')
    }
    const profile = await getIntegerCatalogSiteProfile(binding.siteId, { signal: request.signal })
    if (request.signal.aborted) return
    const current = getRuntimeConfig().integerPersistentReadOnly
    if (current?.siteId !== binding.siteId || current?.launchId !== binding.launchId
      || identity(profile.site_id) !== binding.siteId || profile.launch_id !== binding.launchId
      || identity(profile.site_profile.site_id) !== binding.siteId) throw new Error('V2 组织结构局点已变更')
    scope.value = { siteId: binding.siteId, launchId: binding.launchId, siteName: profile.site_profile.display_name }
  } catch (cause) {
    if (!request.signal.aborted) productError.value = cause instanceof Error ? cause.message : '组织结构读取失败'
  }
}
function enterProductMode(): void {
  if (!productMode.value) {
    productMode.value = true
    stopObservingDeviceInventory?.()
    window.removeEventListener(BEFORE_SITE_SWITCH_EVENT, beforeSiteSwitch)
  }
  void loadProductScope()
}
watch(siteContextMode, mode => { if (mode === 'v2-product' && !productMode.value) enterProductMode() })
async function loadSite(): Promise<void> {
  siteError.value = ''
  try { await refreshSiteContext() } catch { siteError.value = t('infrastructure.site_error', '当前局点查询失败') }
}
function beforeSiteSwitch(event: Event): void {
  const detail = (event as CustomEvent<BeforeSiteSwitchDetail>).detail
  detail.waitUntil(workbench.value?.confirmRelationshipNavigation() ?? Promise.resolve(true))
}
function handleDeviceInventoryChanged(detail: DeviceInventoryChangedDetail): void {
  if (detail.siteId !== siteId.value) return
  if (!(detail.deletedDeviceUuids?.length || detail.updatedDeviceUuids?.length)) return
  workbench.value?.refreshDeviceInventory()
}
onMounted(() => {
  removeRuntimeListener = onPlatformRuntimeStatusChanged(status => {
    if (status.state === 'ready' && (productMode.value || getRuntimeConfig().integerPersistentReadOnly)) enterProductMode()
    else if (productMode.value) clearProductScope()
  })
  if (productMode.value) {
    void loadProductScope()
    return
  }
  if (!siteId.value) void loadSite()
  window.addEventListener(BEFORE_SITE_SWITCH_EVENT, beforeSiteSwitch)
  stopObservingDeviceInventory = observeDeviceInventoryChanged(handleDeviceInventoryChanged)
})
onBeforeUnmount(() => {
  clearProductScope()
  removeRuntimeListener?.()
  stopObservingDeviceInventory?.()
  window.removeEventListener(BEFORE_SITE_SWITCH_EVENT, beforeSiteSwitch)
})
onBeforeRouteLeave(() => workbench.value?.confirmRelationshipNavigation() ?? true)
</script>

<template>
  <section class="rail-infrastructure" data-testid="infrastructure-page">
    <template v-if="productMode">
      <InfrastructureCatalogWorkbench v-if="scope" :key="`${scope.siteId}:${scope.launchId}`"
        :expected-site-id="scope.siteId" :expected-launch-id="scope.launchId" :site-name="scope.siteName"
        :requested-org-id="typeof route.query.org_id === 'string' ? route.query.org_id : route.query.org_id === undefined ? undefined : ''"
        :requested-site-id="typeof route.query.org_site === 'string' ? route.query.org_site : undefined"
        :requested-launch-id="typeof route.query.org_launch === 'string' ? route.query.org_launch : undefined" />
      <el-alert v-else-if="productError" :title="productError" type="error" :closable="false" />
      <el-skeleton v-else :rows="6" animated />
      <el-button v-if="productError" @click="loadProductScope">重试</el-button>
    </template>
    <template v-else>
    <header v-if="!siteId"><h2>{{ t('infrastructure.title', '组织结构') }}</h2><el-button @click="loadSite()">{{ t('common.refresh', '刷新') }}</el-button></header>
    <el-alert v-if="siteError" :title="siteError" type="error" :closable="false" />
    <InfrastructureWorkbench v-if="siteId" ref="workbench" :site-id="siteId"
      :initial-node-uid="String(route.query.node_uid || '')" />
    <el-empty v-else :description="siteError || t('infrastructure.no_site', '请选择局点')" />
    </template>
  </section>
</template>

<style scoped>
.rail-infrastructure { display: flex; flex-direction: column; height: 100%; min-width: 0; min-height: 0; gap: 8px; overflow: hidden; }
header { display: flex; justify-content: space-between; align-items: center; }
h2 { margin: 0; }
</style>
