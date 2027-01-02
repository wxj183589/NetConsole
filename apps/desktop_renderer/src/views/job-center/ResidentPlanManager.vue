<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, ref, shallowRef, watch } from 'vue'
import { apiErrorDetail } from '../../api/client'
import { integerQuickPingIdText } from '../../api/v2IntegerCatalog'
import { getIntegerSyslogConfig } from '../../api/v2IntegerSyslog'
import {
  changeIntegerResidentPlan, getIntegerResidentPlanExecutions, getIntegerSavedUnattendedPlan,
  type IntegerSavedUnattendedPlanResponse, type IntegerUnattendedScope, type ResidentPlanAction,
  type ResidentPlanExecution, type ResidentPlanExecutionTask, type ResidentPlanManagement,
} from '../../api/v2IntegerUnattended'
import { readPersistedCollectionTaskStatus, readPersistedParentTaskProgress, type PersistedParentTaskProgress, type V2CollectionTaskStatus } from '../../api/v2CollectionHistory'
import { taskHistoryOperations, taskHistoryStates } from '../../api/v2PersistentTaskHistory'
import { useConfirm } from '../../components/feedback/useConfirm'
import { downloadBackendResource } from '../../platform/runtime'
import { formatTaskDateTime } from '../../utils/dateTime'

const props = defineProps<{ scope: IntegerUnattendedScope; refreshKey: number; readOnly?: boolean }>()
const emit = defineEmits<{ changed: [] }>()
const { confirm } = useConfirm()
const snapshot = shallowRef<IntegerSavedUnattendedPlanResponse>()
const planError = ref('')
const planNotice = ref('')
const planLoading = ref(false)
const action = ref<ResidentPlanAction>()
const management = computed(() => snapshot.value?.management)
const execution = computed(() => management.value?.execution)
const planGeneration = computed(() => management.value?.plan_generation ?? null)
const stateLabels: Record<ResidentPlanManagement['state'], string> = {
  ABSENT: '暂无计划', READY: '待启动', STOPPED: '已停止', PAUSED: '已暂停', STARTING: '正在启动',
  ACTIVE: '运行中', PAUSE_PENDING: '等待排空', STOP_PENDING: '停止排空中', BLOCKED: '待核实',
}
const sourceLabels: Record<string, string> = {
  SWITCH: '交换机采集', FIT_AP_OPTICAL: 'FIT-AP 光衰', MR_MESH_LINK: 'MR Mesh', SYSLOG: 'Syslog',
  AC_FIT_AP_RESOURCES: 'AC / FIT-AP', AC_MESH_LINK: 'AC Mesh-Link', MR_RADIO_STATISTICS: 'MR 射频统计', HEARTBEAT: 'Heartbeat', QUICK_PING: 'Quick Ping',
}
const ownerLabel = (owner: string) => sourceLabel(owner === 'switch_collection' ? 'SWITCH' : owner.toUpperCase())
const outcomeLabels: Record<string, string> = {
  COMPLETED: '成功', OBSERVED: '成功', SUCCESS: '成功', PARTIAL: '部分成功', PARTIAL_SUCCESS: '部分成功',
  FAILED: '失败', CANCELLED: '取消',
  RUNNING: '运行中', UNCONFIRMED: '未确认', DRAIN_UNCONFIRMED: '排空未确认', RAW_ONLY: '仅原始数据', QUEUED: '排队中',
}
const sourceLabel = (source: string) => Object.hasOwn(sourceLabels, source) ? sourceLabels[source] : source
const operationLabel = (operation: string) => Object.hasOwn(taskHistoryOperations, operation)
  ? taskHistoryOperations[operation as keyof typeof taskHistoryOperations] : operation
const taskStateLabel = (state: string) => Object.hasOwn(taskHistoryStates, state)
  ? taskHistoryStates[state as keyof typeof taskHistoryStates] : state
const outcomeLabel = (outcome: string) => Object.hasOwn(outcomeLabels, outcome) ? outcomeLabels[outcome] : outcome

const page = shallowRef<Awaited<ReturnType<typeof getIntegerResidentPlanExecutions>>>()
const latestCompleted = shallowRef<ResidentPlanExecution | null>()
const latestUnavailable = ref(false)
const historyError = ref('')
const historyLoading = ref(false)
const currentOnly = ref(false)
const cursors = ref<(string | null)[]>([null])
const pageIndex = ref(0)
const plannedHistoryGeneration = computed(() => currentOnly.value ? planGeneration.value : null)
const detail = shallowRef<V2CollectionTaskStatus>()
const parentDetail = shallowRef<PersistedParentTaskProgress>()
const taskRequestId = ref('')
const rawSaving = ref('')
const evidenceMessage = ref('')
let planRequest: AbortController | undefined
let actionRequest: AbortController | undefined
let historyRequest: AbortController | undefined
let taskRequest: AbortController | undefined
let viewActive = true
let evidenceEpoch = 0

function dateTime(ns: string | null | undefined): string {
  return ns == null ? '—' : formatTaskDateTime(new Date(Number(BigInt(ns) / 1_000_000n)))
}

async function readPlan() {
  if (!viewActive || action.value) return
  planRequest?.abort()
  const request = planRequest = new AbortController()
  planLoading.value = true
  planError.value = ''
  try {
    const result = await getIntegerSavedUnattendedPlan(props.scope, request.signal)
    if (planRequest === request && !request.signal.aborted) snapshot.value = result
  } catch (cause) {
    if (planRequest === request && !request.signal.aborted) {
      snapshot.value = undefined
      if (apiErrorDetail(cause).status !== 404) planError.value = '常驻计划读取失败，请刷新。'
    }
  } finally {
    if (planRequest === request) {
      planRequest = undefined
      planLoading.value = false
    }
  }
}

function clearEvidence() {
  evidenceEpoch++
  taskRequest?.abort()
  taskRequest = undefined
  detail.value = undefined
  parentDetail.value = undefined
  taskRequestId.value = ''
  rawSaving.value = ''
  evidenceMessage.value = ''
}

async function readHistory(index: number, cursor: string | null, includeLatest = false) {
  if (!viewActive || action.value) return
  historyRequest?.abort()
  clearEvidence()
  if (includeLatest) {
    latestCompleted.value = undefined
    latestUnavailable.value = false
  }
  const request = historyRequest = new AbortController()
  historyLoading.value = true
  historyError.value = ''
  try {
    const scope = { ...props.scope }
    const options = { planGeneration: plannedHistoryGeneration.value, cursor, signal: request.signal }
    let completionUnavailable = false
    const result = await getIntegerResidentPlanExecutions(scope, { ...options, includeLatest }).catch(cause => {
      if (!includeLatest || request.signal.aborted || apiErrorDetail(cause).status === 404) throw cause
      completionUnavailable = true
      return getIntegerResidentPlanExecutions(scope, options)
    })
    if (historyRequest !== request || request.signal.aborted) return
    if (result.next_cursor !== null && cursors.value.slice(0, index + 1).includes(result.next_cursor)) {
      throw new Error('常驻计划历史游标未确认')
    }
    page.value = result
    if (includeLatest) {
      latestCompleted.value = result.latest_completed
      latestUnavailable.value = completionUnavailable
    }
    pageIndex.value = index
    cursors.value[index] = cursor
  } catch (cause) {
    if (historyRequest === request && !request.signal.aborted) {
      historyError.value = apiErrorDetail(cause).status === 404 ? '当前运行未提供常驻计划历史。' : '常驻计划历史读取失败，请刷新。'
    }
  } finally {
    if (historyRequest === request) {
      historyRequest = undefined
      historyLoading.value = false
    }
  }
}

function resetHistory() {
  page.value = undefined
  latestCompleted.value = undefined
  latestUnavailable.value = false
  pageIndex.value = 0
  cursors.value = [null]
  void readHistory(0, null, true)
}

function refresh() {
  void readPlan()
  resetHistory()
}

async function change(requested: ResidentPlanAction) {
  const exactSnapshot = snapshot.value
  if (!viewActive || props.readOnly || action.value || planLoading.value || !exactSnapshot?.plan) return
  const scope = { ...props.scope }
  const request = actionRequest = new AbortController()
  action.value = requested
  planError.value = ''
  planNotice.value = ''
  let refreshAfterFailure = false
  let refreshHistory = false
  try {
    if (requested === 'delete' && !await confirm({
      title: '删除常驻计划', message: '删除当前保存的计划，已登记的执行历史仍可查询。',
      confirmText: '删除计划', type: 'DESTRUCTIVE',
    })) return
    if (request.signal.aborted || snapshot.value !== exactSnapshot) return
    historyRequest?.abort()
    refreshHistory = true
    let syslogRevision: string | null = null
    if (requested === 'resume' && exactSnapshot.plan.syslog) {
      const listener = await getIntegerSyslogConfig(String(scope.siteId), scope.launchId, request.signal)
      if (listener?.model !== 'netconsole-v2-integer' || listener.schema_version !== 1
        || integerQuickPingIdText(listener.site_id) !== String(scope.siteId) || listener.launch_id !== scope.launchId
        || !listener.saved_listener || !/^[a-f0-9]{64}$/.test(listener.saved_listener.revision)) {
        throw new Error('Syslog 监听配置未确认')
      }
      syslogRevision = listener.saved_listener.revision
    }
    request.signal.throwIfAborted()
    const result = await changeIntegerResidentPlan(scope, requested, exactSnapshot, syslogRevision, request.signal)
    if (actionRequest !== request || request.signal.aborted) return
    snapshot.value = result
    if (requested === 'delete') {
      currentOnly.value = false
      planNotice.value = '计划已删除。'
    } else if (requested === 'pause') {
      planNotice.value = result.management?.state === 'PAUSED' ? '计划已暂停。' : '暂停已请求，等待排空确认。'
    } else {
      planNotice.value = '恢复请求已处理，请查看计划状态。'
    }
    emit('changed')
  } catch (cause) {
    if (actionRequest === request && !request.signal.aborted) {
      const problem = apiErrorDetail(cause)
      planNotice.value = problem.status === 409 ? '计划或运行状态已变化。请检查刷新后的计划。' : problem.message
      refreshAfterFailure = true
    }
  } finally {
    if (actionRequest === request) {
      actionRequest = undefined
      action.value = undefined
      if (refreshAfterFailure) void readPlan()
      if (refreshHistory) resetHistory()
    }
  }
}

async function readTask(task: ResidentPlanExecutionTask) {
  taskRequest?.abort()
  const request = taskRequest = new AbortController()
  const scope = { siteId: String(props.scope.siteId), launchId: props.scope.launchId }
  taskRequestId.value = task.task_id
  detail.value = undefined
  evidenceMessage.value = ''
  try {
    const result = await readPersistedCollectionTaskStatus(scope, task.task_id, request.signal)
    if (taskRequest !== request || request.signal.aborted) return
    if (result.site_id !== scope.siteId || result.launch_id !== scope.launchId || result.task_id !== task.task_id
      || result.session_id !== task.session_id || result.operation !== task.operation) {
      throw new Error('原任务身份不匹配')
    }
    detail.value = result
  } catch (cause) {
    if (taskRequest === request && !request.signal.aborted) evidenceMessage.value = apiErrorDetail(cause).message
  } finally {
    if (taskRequest === request) {
      taskRequest = undefined
      taskRequestId.value = ''
    }
  }
}

async function readParent(taskId: string) {
  taskRequest?.abort()
  const request = taskRequest = new AbortController()
  taskRequestId.value = taskId
  parentDetail.value = undefined
  evidenceMessage.value = ''
  try {
    const result = await readPersistedParentTaskProgress({ siteId: String(props.scope.siteId), launchId: props.scope.launchId }, taskId, request.signal)
    if (taskRequest === request && !request.signal.aborted) parentDetail.value = result
  } catch (cause) {
    if (taskRequest === request && !request.signal.aborted) evidenceMessage.value = apiErrorDetail(cause).message
  } finally {
    if (taskRequest === request) {
      taskRequest = undefined
      taskRequestId.value = ''
    }
  }
}

async function saveRaw(task: ResidentPlanExecutionTask) {
  const receipt = task.history?.raw_receipt_sha256
  if (!receipt || rawSaving.value) return
  const epoch = evidenceEpoch
  rawSaving.value = task.task_id
  evidenceMessage.value = ''
  try {
    const result = await downloadBackendResource({
      apiPath: '/api/v2/integer/tasks/history/' + task.task_id + '/raw',
      query: { site_id: String(props.scope.siteId), requested_launch_id: props.scope.launchId,
        session_id: task.session_id, receipt_sha256: receipt },
      suggestedName: 'NetConsole-V2-Task-' + task.task_id + '.raw',
    })
    if (epoch !== evidenceEpoch) return
    evidenceMessage.value = result.status === 'saved' ? '已校验并保存 Raw。'
      : result.status === 'cancelled' ? '已取消保存。' : 'Raw 保存未确认。'
  } catch {
    if (epoch === evidenceEpoch) evidenceMessage.value = 'Raw 保存未确认。'
  } finally {
    if (epoch === evidenceEpoch) rawSaving.value = ''
  }
}

function abortRequests() {
  planRequest?.abort()
  actionRequest?.abort()
  historyRequest?.abort()
  actionRequest = undefined
  action.value = undefined
  clearEvidence()
}

watch(() => [props.scope.siteId, props.scope.launchId], () => {
  abortRequests()
  snapshot.value = undefined
  planNotice.value = ''
  currentOnly.value = false
  refresh()
}, { immediate: true })
watch(() => props.refreshKey, () => {
  void readPlan()
  if (pageIndex.value === 0 && !historyLoading.value && !detail.value && !parentDetail.value && !taskRequestId.value && !rawSaving.value) {
    void readHistory(0, null, true)
  }
})
watch(planGeneration, () => {
  if (currentOnly.value) {
    if (planGeneration.value === null) currentOnly.value = false
    resetHistory()
  }
})
onActivated(() => {
  if (!viewActive) {
    viewActive = true
    refresh()
  }
})
onDeactivated(() => { viewActive = false; abortRequests() })
onBeforeUnmount(() => { viewActive = false; abortRequests() })
</script>

<template>
  <section class="resident-plan" aria-label="常驻计划管理">
    <div class="resident-plan-toolbar">
      <strong>常驻计划</strong>
      <el-button data-testid="resident-plan-refresh" :loading="planLoading || historyLoading" :disabled="!!action" @click="refresh">刷新</el-button>
    </div>
    <p v-if="planError" role="alert">{{ planError }}</p>
    <p v-else-if="!management && !planLoading">当前运行未提供常驻计划管理。</p>
    <p v-if="planNotice" role="status">{{ planNotice }}</p>
    <template v-if="management">
      <dl class="resident-plan-facts">
        <div><dt>状态</dt><dd data-testid="resident-plan-state">{{ stateLabels[management.state] }}</dd></div>
        <template v-if="snapshot?.plan && !execution?.members.length">
          <div><dt>最近轮次</dt><dd>{{ execution?.last_execution_round ?? '—' }}</dd></div>
          <div><dt>最近执行</dt><dd>{{ dateTime(execution?.last_execution_time_ns) }}</dd></div>
          <div><dt>下次可执行</dt><dd>{{ dateTime(execution?.next_eligible_time_ns) }}</dd></div>
          <div v-if="execution?.last_execution_results.length"><dt>最近结果</dt>
            <dd v-for="result in execution.last_execution_results" :key="result.owner">{{ ownerLabel(result.owner) }} · {{ outcomeLabel(result.status) }}</dd>
          </div>
        </template>
      </dl>
      <div v-if="execution?.members.length" class="resident-plan-history">
        <table aria-label="常驻计划目标执行状态">
          <thead><tr><th>来源与地址</th><th>最近轮次</th><th>最近执行</th><th>下次可执行</th><th>最近结果</th></tr></thead>
          <tbody>
            <tr v-for="member in execution.members" :key="member.owner + ':' + member.target.device_id + ':' + member.target.address_id">
              <td>{{ ownerLabel(member.owner) }} · {{ member.target.address }}</td>
              <td>{{ member.last_execution_round ?? '—' }}</td>
              <td>{{ dateTime(member.last_execution_time_ns) }}</td>
              <td>{{ dateTime(member.next_eligible_time_ns) }}</td>
              <td>{{ member.last ? outcomeLabel(member.last.outcome) : '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="!readOnly && snapshot?.plan" class="resident-plan-actions">
        <el-button v-if="management.can_pause" data-testid="resident-plan-pause" :loading="action === 'pause'" :disabled="!!action || planLoading" @click="change('pause')">
          {{ management.state === 'PAUSE_PENDING' ? '继续确认排空' : '暂停计划' }}
        </el-button>
        <el-button v-if="management.can_resume" type="primary" data-testid="resident-plan-resume" :loading="action === 'resume'" :disabled="!!action || planLoading" @click="change('resume')">{{ management.state === 'READY' ? '启动已保存计划' : '恢复计划' }}</el-button>
        <el-button v-if="management.can_delete" type="danger" plain data-testid="resident-plan-delete" :loading="action === 'delete'" :disabled="!!action || planLoading" @click="change('delete')">删除计划</el-button>
      </div>
    </template>

    <div class="resident-plan-toolbar">
      <strong>执行历史</strong>
      <label v-if="planGeneration !== null"><input v-model="currentOnly" type="checkbox" :disabled="!!action" data-testid="resident-plan-current-history" @change="resetHistory"> 仅当前计划</label>
    </div>
    <p v-if="historyError" role="alert">{{ historyError }}</p>
    <dl v-if="latestCompleted" class="resident-plan-facts" data-testid="resident-plan-latest-completed">
      <div><dt>最近已完成结果</dt><dd>{{ sourceLabel(latestCompleted.source) }} · {{ outcomeLabel(latestCompleted.state) }}</dd></div>
      <div><dt>完成时间</dt><dd>{{ dateTime(latestCompleted.completed_at_ns) }}</dd></div>
      <div><dt>计划代次</dt><dd>{{ latestCompleted.plan_generation }}</dd></div>
      <div><dt>启动实例</dt><dd><code>{{ latestCompleted.origin_launch_id }}</code></dd></div>
    </dl>
    <p v-else-if="latestUnavailable" role="status">最近已完成结果读取失败，请刷新。</p>
    <p v-else-if="latestCompleted === null && page?.items.length">当前范围暂无可核证的已完成结果。</p>
    <p v-if="page?.unindexed_sources.length">尚无精确轮次关联的来源 {{ page.unindexed_sources.map(sourceLabel).join('、') }}</p>
    <p v-if="page && !page.items.length && !historyLoading">当前范围暂无可核证的执行记录。</p>
    <p v-if="evidenceMessage" role="status">{{ evidenceMessage }}</p>
    <div v-if="page?.items.length" class="resident-plan-history">
      <table aria-label="常驻计划执行记录">
        <thead><tr><th>计划</th><th>来源与证据</th><th>轮次</th><th>开始</th><th>结束</th><th>结果</th></tr></thead>
        <tbody>
          <tr v-for="item in page.items" :key="item.execution_key">
            <td>{{ item.plan_generation }}</td>
            <td>
              <details><summary>{{ sourceLabel(item.source) }}</summary>
                <p>启动实例 <code>{{ item.origin_launch_id }}</code></p>
                <p v-if="item.run_id !== null">Run {{ item.run_id }}</p>
                <p v-if="item.parent_task_id !== null">
                  父任务 {{ item.parent_task_id }}
                  <el-button link type="primary" :loading="taskRequestId === item.parent_task_id" data-testid="resident-plan-parent-detail" @click="readParent(item.parent_task_id)">查看批次</el-button>
                </p>
                <div v-if="parentDetail?.task_id === item.parent_task_id" class="resident-plan-parent-result" data-testid="resident-plan-parent-result">
                  <span>调度状态 {{ taskStateLabel(parentDetail.state) }}</span>
                  <span v-if="parentDetail.business_status !== null">业务结果 {{ outcomeLabel(parentDetail.business_status) }}</span>
                  <span>已结算 {{ parentDetail.batch.counts.finished }}/{{ parentDetail.batch.counts.total }} · 成功 {{ parentDetail.batch.counts.observed }} · 失败 {{ parentDetail.batch.counts.failed }} · 取消 {{ parentDetail.batch.counts.cancelled }}<template v-if="parentDetail.batch.counts.raw_only"> · 仅原始数据 {{ parentDetail.batch.counts.raw_only }}</template></span>
                  <span v-if="parentDetail.batch.counts.pending">待执行 {{ parentDetail.batch.counts.pending }}</span>
                  <span v-if="parentDetail.batch.counts.running">运行中 {{ parentDetail.batch.counts.running }}</span>
                  <span v-if="parentDetail.batch.counts.drain_unconfirmed">排空未确认 {{ parentDetail.batch.counts.drain_unconfirmed }}</span>
                  <span v-for="(counts, operation) in parentDetail.batch.by_operation" :key="operation">{{ operationLabel(operation) }} {{ counts.finished }}/{{ counts.total }}</span>
                </div>
                <p v-for="task in item.tasks" :key="task.task_id" class="resident-plan-task">
                  <span>{{ operationLabel(task.operation) }} · Task {{ task.task_id }} · Session {{ task.session_id }}</span>
                  <span v-if="task.run_id !== null">Run {{ task.run_id }}</span>
                  <span>{{ task.outcome !== null ? outcomeLabel(task.outcome) : taskStateLabel(task.state) }}</span>
                  <span v-if="task.failure_reason">{{ task.failure_reason }}</span>
                  <span v-if="task.history?.fact_count != null">History Facts {{ task.history.fact_count }}</span>
                  <el-button link type="primary" :loading="taskRequestId === task.task_id" data-testid="resident-plan-task-detail" @click="readTask(task)">查看任务</el-button>
                  <el-button v-if="task.history?.raw_receipt_sha256" link type="primary" :loading="rawSaving === task.task_id" :disabled="!!rawSaving" data-testid="resident-plan-task-raw" @click="saveRaw(task)">保存 Raw</el-button>
                  <span v-if="detail?.task_id === task.task_id && detail.session_id === task.session_id">
                    {{ taskStateLabel(detail.state) }} · 完成时间 {{ dateTime(detail.completed_at_ns) }}
                  </span>
                </p>
              </details>
            </td>
            <td>{{ item.round_number ?? '—' }}</td>
            <td>{{ dateTime(item.started_at_ns) }}</td>
            <td>{{ dateTime(item.completed_at_ns) }}</td>
            <td>{{ outcomeLabel(item.state) }} <span v-if="item.failure_reason">{{ item.failure_reason }}</span></td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-if="page && (pageIndex > 0 || page.next_cursor !== null)" class="resident-plan-actions">
      <el-button data-testid="resident-plan-previous" :disabled="!!action || historyLoading || pageIndex === 0" @click="readHistory(pageIndex - 1, cursors[pageIndex - 1] ?? null)">上一页</el-button>
      <el-button data-testid="resident-plan-next" :disabled="!!action || historyLoading || page.next_cursor === null" @click="readHistory(pageIndex + 1, page.next_cursor)">下一页</el-button>
    </div>
  </section>
</template>

<style scoped>
.resident-plan { display: grid; gap: 12px; margin-block: 14px; }
.resident-plan p { margin: 0; }
.resident-plan-toolbar, .resident-plan-actions, .resident-plan-task { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.resident-plan-toolbar { justify-content: space-between; }
.resident-plan-facts { display: flex; flex-wrap: wrap; gap: 12px 24px; margin: 0; }
.resident-plan-facts dd { margin: 4px 0 0; overflow-wrap: anywhere; }
.resident-plan-history { overflow-x: auto; }
.resident-plan-history table { width: 100%; border-collapse: collapse; text-align: left; }
.resident-plan-history :is(th,td) { padding: 8px; vertical-align: top; border-bottom: 1px solid var(--el-border-color-lighter); }
.resident-plan-history summary { cursor: pointer; }
.resident-plan-parent-result { display: grid; gap: 4px; margin-block: 8px; }
.resident-plan-history details > p { margin-top: 8px; overflow-wrap: anywhere; }
</style>
