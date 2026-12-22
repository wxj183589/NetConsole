<script setup lang="ts">
import { computed, defineAsyncComponent } from 'vue'
import { isV2ProductMode } from '../../router/v2ProductGuard'
import { getRuntimeConfig } from '../../platform/runtime'
import { activeSiteContext, siteContextMode } from '../../stores/siteContext'

const props = defineProps<{ initialTab?: string }>()
const v2Product = isV2ProductMode()
const QuickPing = defineAsyncComponent(() => import('./QuickPingPage.vue'))
const Heartbeat = defineAsyncComponent(() => import('../devices/V2IntegerHeartbeatView.vue'))
const Syslog = defineAsyncComponent(() => import('../devices/V2IntegerSyslogView.vue'))
const Unavailable = defineAsyncComponent(() => import('../V2ProductUnavailableView.vue'))
const Modes = defineAsyncComponent(() => import('./GroundExecutionModes.vue'))
const Standard = defineAsyncComponent(() => import('./GroundUnattendedView.vue'))
const trustedScope = computed(() => {
  if (!v2Product || siteContextMode.value !== 'v2-product') return undefined
  const runtimeScope = getRuntimeConfig().integerPersistentReadOnly
  const context = activeSiteContext.value
  if (!runtimeScope || !context || context.siteId !== runtimeScope.siteId || context.revision !== runtimeScope.launchId) return undefined
  return runtimeScope
})
</script>

<template>
  <!-- V2 reuses the verified mature entries; scope comes from the trusted desktop binding. -->
  <QuickPing v-if="v2Product && props.initialTab === 'quick-ping'" :active="true" :trains="[]" />
  <Heartbeat v-else-if="v2Product && props.initialTab === 'heartbeat' && trustedScope" :site-id="trustedScope.siteId" :launch-id="trustedScope.launchId" />
  <Syslog v-else-if="v2Product && props.initialTab === 'syslog' && trustedScope" :expected-site-id="trustedScope.siteId" :expected-launch-id="trustedScope.launchId" />
  <Unavailable v-else-if="v2Product" />
  <!-- Do not mount the graph/polling workspace in raw capture or offline task controls. -->
  <Modes v-else-if="props.initialTab === 'execution'" />
  <Standard v-else :initial-tab="props.initialTab" />
</template>
