<script setup lang="ts">
// Context glue only. The existing mature business pages own all native
// requests and rendering; the legacy parent and its pollers are not mounted.
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { t } from '../../i18n/runtime'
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
const route = useRoute(), router = useRouter()
const nativeTabs = ['quick-ping', 'heartbeat', 'syslog'] as const
const supportedTab = computed(() => nativeTabs.some(tab => tab === props.initialTab))
const tabRevision = ref(0)
async function changeTab(tab: string | number) {
  if (!nativeTabs.some(supported => supported === tab) || tab === props.initialTab) return
  // Preserve the existing singleton Ground workspace and route history;
  // the route prop, not an independent UI selection, owns the active page.
  try {
    await router.push({ name: 'ground-unattended', query: { ...route.query, tab: String(tab) }, hash: route.hash })
  } catch { /* A rejected route must not activate a different native page. */ } finally {
    if (route.query.tab !== tab) tabRevision.value += 1
  }
}
</script>

<template>
  <el-tabs v-if="supportedTab" :key="tabRevision" :model-value="activeTab" class="ground-tabs" @tab-change="changeTab">
    <el-tab-pane name="quick-ping" :label="t('ground.quick_ping', '快速 Ping')">
      <QuickPing v-if="props.initialTab === 'quick-ping'" native-only :active="active" :trains="trains" />
    </el-tab-pane>
    <el-tab-pane name="heartbeat" :label="t('ground.heartbeat', '心跳检测')">
      <Heartbeat v-if="props.initialTab === 'heartbeat'" native-only
        :trains="trains" :ping-targets="pingTargets" :train-columns="trainColumns" :ping-columns="pingColumns"
        :train-table-max-height="trainTableMaxHeight" :ping-table-max-height="pingTableMaxHeight"
        :train-filter="trainFilter" :ping-filter="pingFilter" :location-stats="locationStats"
        :status-label="groundStatusLabel" :status-type="statusType" :endpoint="endpoint"
        :endpoint-radio-tooltip="endpointRadioTooltip" :control-source-label="groundControlSourceLabel" />
    </el-tab-pane>
    <el-tab-pane name="syslog" :label="t('ground.syslog', 'Syslog 日志')">
      <Syslog v-if="props.initialTab === 'syslog'" native-only :active="active" />
    </el-tab-pane>
  </el-tabs>
  <Unavailable v-else />
</template>
