<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'

import NcStatusTag from '../../components/NcStatusTag.vue'
import { apiErrorDetail } from '../../api/client'
import {
  getIntegerUnattendedTasks,
  stopIntegerUnattended,
  type IntegerUnattendedTasks,
  type UnattendedOwner,
} from '../../api/v2IntegerUnattended'
import { getRuntimeConfig } from '../../platform/runtime'
import { activeSiteContext } from '../../stores/siteContext'
import { useConfirm } from '../../components/feedback/useConfirm'

const scope = getRuntimeConfig().integerPersistentReadOnly
const snapshot = ref<IntegerUnattendedTasks>()
const loading = ref(false)
const stopping = ref(false)
const error = ref('')
const { confirm } = useConfirm()
let refreshTimer: ReturnType<typeof setInterval> | undefined
let requestVersion = 0

const ownerLabels: Record<UnattendedOwner, string> = {
  quick_ping: 'Quick Ping',
  heartbeat: 'Heartbeat',
  syslog: 'Syslog',
  fit_ap_optical: '光衰',
  switch_lldp: '交换机邻居',
}

const stateLabels: Record<IntegerUnattendedTasks['state'], string> = {
  EMPTY: '无活动采集', OPEN: '有活动采集', DRAIN_PENDING: '正在停止', DRAINED: '已停止', DRAIN_FAILED: '停止未确认',
}
const ownerStateLabels: Record<string, string> = {
  NOT_CONFIGURED: '未配置', NOT_STARTED: '未启动', ATTEMPTED: '已请求', OWNED: '已接管', BUSY: '运行中', UNKNOWN: '未知',
  READY: '就绪', RUNNING: '运行中', PARTIAL: '部分可用', STOPPED: '已停止', UNAVAILABLE: '不可用', COMPLETED: '已完成', FAILED: '失败',
  DRAIN_UNCONFIRMED: '停止未确认',
}

const displaySite = computed(() => activeSiteContext.value?.displayName || '当前局点')
const aggregateStatus = computed(() => {
  if (!snapshot.value) return 'UNKNOWN'
  return ({ EMPTY: 'UNKNOWN', OPEN: 'RUNNING', DRAIN_PENDING: 'STOPPING', DRAINED: 'STOPPED', DRAIN_FAILED: 'FAILED' } as const)[snapshot.value.state]
})
const task = computed(() => snapshot.value?.quick_ping_task.task ?? null)
const taskStatus = computed(() => {
  if (!task.value) return 'UNKNOWN'
  if (task.value.persisted_state === 'ADMITTED') return 'QUEUED'
  if (task.value.persisted_state === 'DISPATCH_CLAIMED') return 'RUNNING'
  if (task.value.persisted_state === 'PREPARATION_ABANDONED') return 'FAILED'
  return task.value.fact_evidence === 'VERIFIED' ? 'COMPLETED' : 'WARNING'
})
const taskStatusLabel = computed(() => ({
  QUEUED: '排队中', RUNNING: '运行中', COMPLETED: '已完成', FAILED: '失败', WARNING: '未确认', UNKNOWN: '无可展示任务',
} as const)[taskStatus.value] || '未知')
const taskEvidenceLabel = computed(() => {
  if (!task.value) return ''
  if (task.value.fact_evidence === 'VERIFIED') return '结果已验证'
  if (task.value.fact_evidence === 'UNCONFIRMED') return '结果未确认'
  return '尚未完成'
})
const canStop = computed(() => Boolean(snapshot.value && snapshot.value.state !== 'EMPTY' && snapshot.value.state !== 'DRAINED' && !stopping.value))
const ownerRows = computed(() => {
  if (!snapshot.value) return []
  return (Object.keys(ownerLabels) as UnattendedOwner[]).map(owner => ({
    owner,
    label: ownerLabels[owner],
    state: snapshot.value!.owners[owner].state,
    text: ownerStateLabels[snapshot.value!.owners[owner].state] || '未知',
  }))
})

function message(cause: unknown, fallback: string): string {
  return apiErrorDetail(cause).message || (cause instanceof Error && cause.message ? cause.message : fallback)
}

async function refresh(): Promise<void> {
  if (!scope || loading.value) {
    if (!scope) error.value = '当前版本未提供可用的任务范围，任务中心暂不可用。'
    return
  }
  const version = ++requestVersion
  loading.value = true
  error.value = ''
  try {
    const next = await getIntegerUnattendedTasks({ siteId: scope.siteId, launchId: scope.launchId })
    if (version === requestVersion) snapshot.value = next
  } catch (cause) {
    if (version === requestVersion) {
      snapshot.value = undefined
      error.value = message(cause, '任务状态读取失败。')
    }
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

async function stop(): Promise<void> {
  if (!scope || !canStop.value) return
  if (!await confirm({
    type: 'WARNING',
    title: '停止当前采集',
    message: '将停止当前已登记的采集，并等待正在运行的资源排空。是否继续？',
    confirmText: '停止并排空',
  })) return
  stopping.value = true
  error.value = ''
  try {
    const result = await stopIntegerUnattended({ siteId: scope.siteId, launchId: scope.launchId })
    if (result.state === 'DRAIN_PENDING') ElMessage.info('停止请求已提交，正在排空。')
    else if (result.state === 'DRAIN_FAILED') ElMessage.warning('停止请求未确认完成。')
    else ElMessage.success('采集已停止。')
    await refresh()
  } catch (cause) {
    error.value = message(cause, '停止采集失败。')
  } finally {
    stopping.value = false
  }
}

onMounted(() => {
  void refresh()
  refreshTimer = setInterval(() => { void refresh() }, 5_000)
})
onBeforeUnmount(() => {
  requestVersion += 1
  clearInterval(refreshTimer)
  refreshTimer = undefined
})
</script>

<template>
  <section class="v2-task-center" data-testid="v2-integer-task-center">
    <header class="task-center-header">
      <div>
        <h1>任务中心</h1>
        <p>{{ displaySite }} · 当前持久任务</p>
      </div>
      <div class="task-center-actions">
        <el-button :loading="loading" @click="refresh">刷新</el-button>
        <el-button type="danger" :loading="stopping" :disabled="!canStop" @click="stop">停止并排空</el-button>
      </div>
    </header>

    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />

    <section class="task-center-summary" aria-label="任务总状态">
      <div><span>总体状态</span><NcStatusTag :status="aggregateStatus" :label="snapshot ? stateLabels[snapshot.state] : '未读取'" /></div>
      <div><span>可用采集</span><strong>{{ snapshot?.availability === 'ALL_CONFIGURED' ? '全部可用' : snapshot?.availability === 'PARTIAL' ? '部分可用' : snapshot?.availability === 'EMPTY' ? '暂无配置' : '未读取' }}</strong></div>
      <div><span>任务证据</span><strong>{{ task ? '已读取' : '暂无可展示任务' }}</strong></div>
    </section>

    <section class="task-center-band" aria-label="持久任务列表">
      <h2>任务</h2>
      <table v-if="task" class="task-table">
        <thead><tr><th>任务</th><th>状态</th><th>结果</th></tr></thead>
        <tbody><tr>
          <td>Quick Ping</td>
          <td><NcStatusTag :status="taskStatus" :label="taskStatusLabel" /></td>
          <td>{{ taskEvidenceLabel }}</td>
        </tr></tbody>
      </table>
      <p v-else class="empty-state">当前范围没有可展示的持久任务证据。</p>
    </section>

    <section class="task-center-band" aria-label="后台采集状态">
      <h2>后台采集状态</h2>
      <table class="task-table">
        <thead><tr><th>采集</th><th>状态</th><th>停止状态</th></tr></thead>
        <tbody><tr v-for="row in ownerRows" :key="row.owner">
          <td>{{ row.label }}</td><td>{{ row.text }}</td><td>{{ snapshot?.owners[row.owner].drain === 'NOT_CONFIGURED' ? '—' : snapshot?.owners[row.owner].drain === 'DRAINED' ? '已排空' : '待确认' }}</td>
        </tr></tbody>
      </table>
    </section>
  </section>
</template>

<style scoped>
.v2-task-center { display: flex; flex-direction: column; gap: 16px; max-width: 1440px; margin: 0 auto; }
.task-center-header, .task-center-actions, .task-center-summary > div { display: flex; align-items: center; gap: 12px; }
.task-center-header { justify-content: space-between; }
.task-center-header h1, .task-center-header p, .task-center-band h2 { margin: 0; }
.task-center-header p, .empty-state { color: var(--nc-text-secondary); }
.task-center-actions { flex-wrap: wrap; }
.task-center-summary { display: grid; grid-template-columns: repeat(3, minmax(160px, 1fr)); gap: 12px; }
.task-center-summary > div, .task-center-band { padding: 16px; background: var(--el-bg-color); border: 1px solid var(--el-border-color-light); border-radius: 8px; }
.task-center-summary > div { justify-content: space-between; }
.task-center-summary span { color: var(--nc-text-secondary); }
.task-center-band { overflow: auto; }
.task-center-band h2 { margin-bottom: 12px; font-size: 16px; }
.task-table { width: 100%; border-collapse: collapse; }
.task-table th, .task-table td { padding: 10px 8px; border-bottom: 1px solid var(--el-border-color-lighter); text-align: left; }
@media (max-width: 800px) { .task-center-header { align-items: flex-start; flex-direction: column; } .task-center-summary { grid-template-columns: 1fr; } }
</style>
