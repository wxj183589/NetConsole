<script setup lang="ts">
import { defineAsyncComponent } from 'vue'
import { isV2ProductMode } from '../../router/v2ProductGuard'

const props = defineProps<{ initialTab?: string }>()
const v2Product = isV2ProductMode()
const QuickPing = defineAsyncComponent(() => import('./QuickPingPage.vue'))
const Unavailable = defineAsyncComponent(() => import('../V2ProductUnavailableView.vue'))
const Modes = defineAsyncComponent(() => import('./GroundExecutionModes.vue'))
const Standard = defineAsyncComponent(() => import('./GroundUnattendedView.vue'))
</script>

<template>
  <!-- Quick Ping reuses the mature page; Heartbeat/Syslog wait for R2's mature pages. -->
  <QuickPing v-if="v2Product && props.initialTab === 'quick-ping'" :active="true" :trains="[]" />
  <Unavailable v-else-if="v2Product" />
  <!-- Do not mount the graph/polling workspace in raw capture or offline task controls. -->
  <Modes v-else-if="props.initialTab === 'execution'" />
  <Standard v-else :initial-tab="props.initialTab" />
</template>
