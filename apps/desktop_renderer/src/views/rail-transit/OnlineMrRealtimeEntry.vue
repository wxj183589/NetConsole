<script setup lang="ts">
import { defineAsyncComponent, ref, watchEffect } from 'vue'
import { isV2ProductMode } from '../../router/v2ProductGuard'
import { siteContextMode } from '../../stores/siteContext'
import NativeMrRealtimeWorkspace from './NativeMrRealtimeWorkspace.vue'
const nativeSeen=ref(false)
watchEffect(()=>{if(isV2ProductMode()||siteContextMode.value==='v2-product')nativeSeen.value=true})

const OnlineMrRealtimeView=defineAsyncComponent(()=>import('./OnlineMrRealtimeView.vue'))
</script>
<template>
  <NativeMrRealtimeWorkspace v-if="nativeSeen"/>
  <OnlineMrRealtimeView v-else/>
</template>
