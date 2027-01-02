<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isFeatureEnabled } from '../../features'
import { getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { siteContextMode } from '../../stores/siteContext'

const AcManagementView = defineAsyncComponent(() => import('./AcManagementView.vue'))
const AcControllersView = defineAsyncComponent(() => import('./AcControllersView.vue'))

// V2 module admission belongs to the product router. The legacy feature
// endpoint is not its source of truth and must not route a V2 window into a
// legacy AC directory while its backend or site is being replaced.
const nativeSeen = ref(Boolean(getRuntimeConfig().integerPersistentReadOnly) || siteContextMode.value === 'v2-product')
const nativeMode = computed(() => nativeSeen.value || siteContextMode.value === 'v2-product')
watch(siteContextMode, mode => {
  if (mode === 'v2-product') nativeSeen.value = true
}, { flush: 'sync' })
let removeRuntimeListener: (() => void) | undefined
onMounted(() => {
  removeRuntimeListener = onPlatformRuntimeStatusChanged(() => {
    if (getRuntimeConfig().integerPersistentReadOnly) nativeSeen.value = true
  })
})
onBeforeUnmount(() => removeRuntimeListener?.())
</script>

<template>
  <AcManagementView v-if="nativeMode || isFeatureEnabled('module.fit_ap')" />
  <AcControllersView v-else />
</template>
