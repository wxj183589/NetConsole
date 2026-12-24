<script setup lang="ts">
import { ref, watchEffect } from 'vue'
import { isV2ProductMode } from '../../router/v2ProductGuard'
import { siteContextMode } from '../../stores/siteContext'
import NativeConsoleWorkspace from '../console/NativeConsoleWorkspace.vue'
import DeviceFileTransferView from './DeviceFileTransferView.vue'
const props=withDefaults(defineProps<{workspaceVisible?:boolean}>(),{workspaceVisible:true})
const nativeSeen=ref(false)
watchEffect(()=>{
  if(siteContextMode.value==='v2-product'||isV2ProductMode())nativeSeen.value=true
})
</script>
<template>
  <NativeConsoleWorkspace v-if="nativeSeen" file-manager :workspace-visible="props.workspaceVisible"/>
  <DeviceFileTransferView v-else/>
</template>
