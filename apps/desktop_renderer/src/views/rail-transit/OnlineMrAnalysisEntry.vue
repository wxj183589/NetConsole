<script setup lang="ts">
import { defineAsyncComponent, ref, watchEffect } from 'vue'
import { isV2ProductMode } from '../../router/v2ProductGuard'
import { siteContextMode } from '../../stores/siteContext'

const OnlineMrAnalysisView = import.meta.env.MODE === 'v2-product'
  ? null
  : defineAsyncComponent(() => import('./OnlineMrAnalysisView.vue'))
const NativeMrArchiveWorkspace = defineAsyncComponent(() => import('./NativeMrArchiveWorkspace.vue'))

const nativeSeen = ref(false)
watchEffect(() => {
  if (isV2ProductMode() || siteContextMode.value === 'v2-product') nativeSeen.value = true
})
</script>
<template>
  <NativeMrArchiveWorkspace v-if="!OnlineMrAnalysisView || nativeSeen" />
  <OnlineMrAnalysisView v-else />
</template>
