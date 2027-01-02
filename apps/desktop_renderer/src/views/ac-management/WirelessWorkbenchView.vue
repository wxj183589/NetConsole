<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isFeatureEnabled } from '../../features'
import { getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { activeSiteContext, siteContextMode, siteContextState } from '../../stores/siteContext'
import { getIntegerRuntimeReady, integerQuickPingIdText } from '../../api/v2IntegerCatalog'

const AcManagementView = defineAsyncComponent(() => import('./AcManagementView.vue').then(module => module.default))
const AcControllersView = defineAsyncComponent(() => import('./AcControllersView.vue').then(module => module.default))
const AcSplitFitApDirectory = defineAsyncComponent(() => import('./AcSplitFitApDirectory.vue').then(module => module.default))

// V2 module admission belongs to the product router. The legacy feature
// endpoint is not its source of truth and must not route a V2 window into a
// legacy AC directory while its backend or site is being replaced.
const nativeSeen = ref(Boolean(getRuntimeConfig().integerPersistentReadOnly) || siteContextMode.value === 'v2-product')
const nativeMode = computed(() => nativeSeen.value || siteContextMode.value === 'v2-product')
const revision = ref(0)
const binding = computed(() => {
  revision.value
  const runtime = getRuntimeConfig().integerPersistentReadOnly
  const context = activeSiteContext.value
  return nativeMode.value && siteContextState.value === 'ready' && runtime
    && context?.siteId === runtime.siteId && context.revision === runtime.launchId ? runtime : undefined
})
const scopeKey = computed(() => binding.value ? binding.value.siteId + ':' + binding.value.launchId + ':' + revision.value : '')
const directoryMode = ref<'pending' | 'ordinary' | 'split' | 'unavailable'>('pending')
watch(scopeKey, async (key, _old, onCleanup) => {
  directoryMode.value = 'pending'
  const scope = binding.value
  if (!key || !scope) return
  const request = new AbortController()
  onCleanup(() => request.abort())
  try {
    const ready = await getIntegerRuntimeReady(request.signal)
    if (request.signal.aborted || key !== scopeKey.value) return
    if (ready.model !== 'netconsole-v2-integer' || ready.schema_version !== 1 || ready.status !== 'ready'
      || ready.profile !== 'persistent-readonly' || integerQuickPingIdText(ready.site_id) !== scope.siteId
      || ready.launch_id !== scope.launchId) throw new Error('wireless scope changed')
    // Only the explicit v4 read-only ready response selects the independent entity directory.
    if (ready.site_schema === 4 && ready.write_enabled === false && ready.metadata_edit_enabled === false) directoryMode.value = 'split'
    else if (ready.site_schema === undefined || ready.site_schema === 3) directoryMode.value = 'ordinary'
    else directoryMode.value = 'unavailable'
  } catch {
    if (!request.signal.aborted && key === scopeKey.value) directoryMode.value = 'unavailable'
  }
}, { immediate: true, flush: 'sync' })
watch(siteContextMode, mode => {
  if (mode === 'v2-product') nativeSeen.value = true
}, { flush: 'sync' })
let removeRuntimeListener: (() => void) | undefined
onMounted(() => {
  removeRuntimeListener = onPlatformRuntimeStatusChanged(() => {
    revision.value += 1
    if (getRuntimeConfig().integerPersistentReadOnly) nativeSeen.value = true
  })
})
onBeforeUnmount(() => removeRuntimeListener?.())
</script>

<template>
  <template v-if="nativeMode">
    <AcSplitFitApDirectory v-if="directoryMode === 'split' && binding" :key="scopeKey" :scope="binding" />
    <AcManagementView v-else-if="directoryMode === 'ordinary'" />
    <p v-else role="status">无线目录能力尚未核实，请等待运行环境就绪或重新打开工作台。</p>
  </template>
  <AcManagementView v-else-if="isFeatureEnabled('module.fit_ap')" />
  <AcControllersView v-else />
</template>
