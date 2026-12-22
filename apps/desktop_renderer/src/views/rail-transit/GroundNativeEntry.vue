<script setup lang="ts">
// Context glue only. The existing mature business pages own all native
// requests and rendering; the legacy parent and its pollers are not mounted.
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { t } from '../../i18n/runtime'
import { provideGroundContext } from './useGroundUnattended'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { getRuntimeConfig } from '../../platform/runtime'
import { getIntegerUnattendedStatus, getIntegerUnattendedTasks, stopIntegerUnattended } from '../../api/v2IntegerUnattended'
import type { IntegerUnattendedStatus, IntegerUnattendedTasks } from '../../api/v2IntegerUnattended'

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
const unattendedStatus = ref<IntegerUnattendedStatus>()
const unattendedTasks = ref<IntegerUnattendedTasks>()
const unattendedError = ref('')
const unattendedBusy = ref<'refresh' | 'stop' | ''>('')
let unattendedRequest: AbortController | undefined
let unattendedTimer: ReturnType<typeof setInterval> | undefined
function unattendedScope() {
  const scope = getRuntimeConfig().integerPersistentReadOnly
  const site = activeSiteContext.value
  if (!scope || siteContextState.value !== 'ready' || (site && site.siteId !== scope.siteId)) return undefined
  return scope
}
async function refreshUnattended(): Promise<void> {
  const scope = unattendedScope()
  if (!scope) { unattendedStatus.value = undefined; unattendedTasks.value = undefined; return }
  unattendedRequest?.abort()
  const request = unattendedRequest = new AbortController()
  unattendedBusy.value = 'refresh'; unattendedError.value = ''
  try {
    const [status, tasks] = await Promise.all([
      getIntegerUnattendedStatus(scope, request.signal), getIntegerUnattendedTasks(scope, request.signal),
    ])
    if (request.signal.aborted || request !== unattendedRequest) return
    unattendedStatus.value = status; unattendedTasks.value = tasks
  } catch (cause) {
    if (!request.signal.aborted && request === unattendedRequest) {
      unattendedError.value = cause instanceof Error ? cause.message : 'V2 无人值守状态暂不可读取'
      unattendedStatus.value = undefined; unattendedTasks.value = undefined
    }
  } finally {
    if (request === unattendedRequest) { unattendedRequest = undefined; unattendedBusy.value = '' }
  }
}
async function stopUnattended(): Promise<void> {
  const scope = unattendedScope()
  if (!scope) return
  unattendedBusy.value = 'stop'; unattendedError.value = ''
  try { unattendedStatus.value = await stopIntegerUnattended(scope); await refreshUnattended() }
  catch (cause) { unattendedError.value = cause instanceof Error ? cause.message : 'V2 无人值守停止未确认' }
  finally { if (unattendedBusy.value === 'stop') unattendedBusy.value = '' }
}
async function openHistoryReplay(): Promise<void> {
  await router.push({
    name: 'ground-unattended-replay',
    query: { from: 'unattended', tab: 'playback' },
  })
}
const unattendedCanStop = computed(() => unattendedStatus.value?.state === 'OPEN' && unattendedBusy.value === '')
const unattendedStateLabel = computed(() => ({ EMPTY: '未配置', OPEN: '运行中', DRAIN_PENDING: '停止中', DRAINED: '已停止', DRAIN_FAILED: '停止失败' } as Record<string, string>)[unattendedStatus.value?.state || ''] || '未读取')
const unattendedOwnerCount = computed(() => unattendedStatus.value ? Object.values(unattendedStatus.value.owners).filter(owner => owner.configured).length : 0)
const unattendedTaskStateLabel = (value: string): string => ({
  ADMITTED: '已接纳', DISPATCH_CLAIMED: '已派发', RUNNING: '运行中', COMPLETED: '已完成',
  RAW_ONLY: '仅原始数据', FAILED: '失败', CANCELLED: '已取消', DRAIN_UNCONFIRMED: '停止未确认',
}[value] || value)
const unattendedTaskOutcomeLabel = (value: string | null): string => ({
  OBSERVED: '事实已观测', RAW_ONLY: '仅保留原始数据', FAILED: '失败', CANCELLED: '已取消', DRAIN_UNCONFIRMED: '停止未确认',
}[value || ''] || '未结束')
const unattendedOwnerLabel = (value: 'heartbeat' | 'syslog'): string => value === 'heartbeat' ? 'Heartbeat' : 'Syslog'
const unattendedHistoryTasks = computed(() => (unattendedTasks.value?.other_runs || []).flatMap(run => run.tasks.map(task => ({
  owner: unattendedOwnerLabel(run.owner),
  taskId: String(task.task_id),
  sessionId: String(task.session_id),
  state: unattendedTaskStateLabel(task.state),
  outcome: unattendedTaskOutcomeLabel(task.outcome),
  factCount: task.fact_count,
}))))
watch([siteContextState, () => activeSiteContext.value?.siteId, () => activeSiteContext.value?.revision], () => { void refreshUnattended() })
onMounted(() => { void refreshUnattended(); unattendedTimer = setInterval(() => { if (unattendedStatus.value?.state === 'OPEN') void refreshUnattended() }, 5000) })
onBeforeUnmount(() => { unattendedRequest?.abort(); if (unattendedTimer) clearInterval(unattendedTimer) })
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
  <section v-if="supportedTab" class="v2-unattended-shell" data-testid="v2-unattended-control">
    <div class="v2-unattended-control" role="status">
      <strong>V2 无人值守：{{ unattendedStateLabel }}</strong>
      <span v-if="unattendedStatus">已配置 {{ unattendedOwnerCount }} 个采集所有者 · 统一任务状态已核验</span>
      <span v-if="unattendedTasks?.quick_ping_task.task">Quick Ping Task {{ unattendedTasks.quick_ping_task.task.task_id }} · {{ unattendedTasks.quick_ping_task.task.persisted_state }}</span>
      <button type="button" :disabled="unattendedBusy !== ''" @click="refreshUnattended">刷新统一状态</button>
      <button type="button" :disabled="!unattendedCanStop" @click="stopUnattended">停止并等待所有者排空</button>
      <button type="button" data-testid="v2-unattended-open-replay" @click="openHistoryReplay">打开 History / Raw 回放</button>
    </div>
    <div v-if="unattendedHistoryTasks.length" class="v2-unattended-history" data-testid="v2-unattended-history-feedback" aria-label="已持久化无人值守任务">
      <span v-for="task in unattendedHistoryTasks" :key="`${task.owner}-${task.taskId}-${task.sessionId}`">
        {{ task.owner }} Task {{ task.taskId }} · {{ task.state }} · {{ task.outcome }} · Facts {{ task.factCount ?? '—' }}
      </span>
    </div>
    <p v-if="unattendedError" role="alert">{{ unattendedError }}</p>
  </section>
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

<style scoped>
.v2-unattended-shell { display: grid; gap: 6px; padding: 8px 12px 0; }
.v2-unattended-control { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 8px 10px; border: 1px solid var(--nc-border, #dcdfe6); border-radius: 6px; }
.v2-unattended-control span { color: var(--nc-text-secondary, #606266); font-size: 12px; }
.v2-unattended-control button { padding: 4px 8px; border: 1px solid var(--nc-border, #dcdfe6); border-radius: 4px; background: transparent; cursor: pointer; }
.v2-unattended-control button:disabled { cursor: not-allowed; opacity: .55; }
.v2-unattended-history { display: flex; flex-wrap: wrap; gap: 6px 12px; padding: 0 10px; color: var(--nc-text-secondary, #606266); font-size: 12px; }
.v2-unattended-shell > p { margin: 0; color: var(--el-color-danger, #f56c6c); }
</style>
