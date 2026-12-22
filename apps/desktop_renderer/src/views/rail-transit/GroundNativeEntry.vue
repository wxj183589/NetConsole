<script setup lang="ts">
// Context glue only. The existing mature business pages own all native
// requests and rendering; the legacy parent and its pollers are not mounted.
import { computed, defineAsyncComponent, watch } from 'vue'
import { provideGroundContext } from './useGroundUnattended'

const props = defineProps<{ initialTab?: string }>()
const QuickPing = defineAsyncComponent(() => import('./QuickPingPage.vue'))
const Heartbeat = defineAsyncComponent(() => import('./HeartbeatPage.vue'))
const Syslog = defineAsyncComponent(() => import('./SyslogPage.vue'))
const Unavailable = defineAsyncComponent(() => import('../V2ProductUnavailableView.vue'))
const {
  activeTab, pageVisible, pageActivated, trains, pingTargets, trainColumns, pingColumns,
  trainTableMaxHeight, pingTableMaxHeight, trainFilter, pingFilter, locationStats,
  groundStatusLabel, statusType, endpoint, endpointRadioTooltip, groundControlSourceLabel,
} = provideGroundContext('native')
watch(() => props.initialTab, (tab) => { activeTab.value = tab || '' }, { immediate: true, flush: 'sync' })
const active = computed(() => pageVisible.value && pageActivated.value)
</script>

<template>
  <QuickPing v-if="props.initialTab === 'quick-ping'" native-only :active="active" :trains="trains" />
  <Heartbeat v-else-if="props.initialTab === 'heartbeat'" native-only
    :trains="trains" :ping-targets="pingTargets" :train-columns="trainColumns" :ping-columns="pingColumns"
    :train-table-max-height="trainTableMaxHeight" :ping-table-max-height="pingTableMaxHeight"
    :train-filter="trainFilter" :ping-filter="pingFilter" :location-stats="locationStats"
    :status-label="groundStatusLabel" :status-type="statusType" :endpoint="endpoint"
    :endpoint-radio-tooltip="endpointRadioTooltip" :control-source-label="groundControlSourceLabel" />
  <Syslog v-else-if="props.initialTab === 'syslog'" native-only :active="active" />
  <Unavailable v-else />
</template>
