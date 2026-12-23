<script setup lang="ts">
import { siteContextMode } from '../../stores/siteContext'
import NativeConsoleWorkspace from './NativeConsoleWorkspace.vue'
import ConsoleWorkspaceView from './ConsoleWorkspaceView.vue'
const props=withDefaults(defineProps<{workspaceVisible?:boolean}>(),{workspaceVisible:true})
</script>
<template>
  <NativeConsoleWorkspace v-if="siteContextMode==='v2-product'" :workspace-visible="props.workspaceVisible"/>
  <ConsoleWorkspaceView v-else :workspace-visible="props.workspaceVisible"/>
</template>
