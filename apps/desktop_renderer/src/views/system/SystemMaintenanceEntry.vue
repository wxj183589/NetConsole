<script setup lang="ts">
import { defineAsyncComponent, ref, watchEffect } from 'vue'
import { isV2ProductMode } from '../../router/v2ProductGuard'
import { siteContextMode } from '../../stores/siteContext'
const nativeSeen=ref(false)
watchEffect(()=>{if(isV2ProductMode()||siteContextMode.value==='v2-product')nativeSeen.value=true})
const NativeMaintenanceWorkspace=defineAsyncComponent(()=>import('./NativeMaintenanceWorkspace.vue'))
const SystemMaintenanceView=defineAsyncComponent(()=>import('./SystemMaintenanceView.vue'))
</script>
<template>
  <NativeMaintenanceWorkspace v-if="nativeSeen"/>
  <SystemMaintenanceView v-else/>
</template>
