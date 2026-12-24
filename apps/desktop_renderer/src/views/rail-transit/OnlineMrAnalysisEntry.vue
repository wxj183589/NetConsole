<script setup lang="ts">
import { defineAsyncComponent, ref, watchEffect } from 'vue'
import { isV2ProductMode } from '../../router/v2ProductGuard'
import { siteContextMode } from '../../stores/siteContext'
const nativeSeen=ref(false)
watchEffect(()=>{if(isV2ProductMode()||siteContextMode.value==='v2-product')nativeSeen.value=true})
const NativeMrArchiveWorkspace=defineAsyncComponent(()=>import('./NativeMrArchiveWorkspace.vue'))
const OnlineMrAnalysisView=defineAsyncComponent(()=>import('./OnlineMrAnalysisView.vue'))
</script>
<template>
  <NativeMrArchiveWorkspace v-if="nativeSeen"/>
  <OnlineMrAnalysisView v-else/>
</template>
