<script setup lang="ts">
import { ref, watchEffect } from 'vue'
import { isV2ProductMode } from '../../router/v2ProductGuard'
import { siteContextMode } from '../../stores/siteContext'
import NativeConsoleWorkspace from './NativeConsoleWorkspace.vue'
import ConsoleWorkspaceView from './ConsoleWorkspaceView.vue'
const props=withDefaults(defineProps<{workspaceVisible?:boolean}>(),{workspaceVisible:true})
const nativeSeen = ref(false)
watchEffect(() => {
  if (siteContextMode.value === 'v2-product' || isV2ProductMode()) nativeSeen.value = true
})
</script>
<template>
  <NativeConsoleWorkspace v-if="nativeSeen" :workspace-visible="props.workspaceVisible"/>
  <ConsoleWorkspaceView v-else :workspace-visible="props.workspaceVisible"/>
</template>
