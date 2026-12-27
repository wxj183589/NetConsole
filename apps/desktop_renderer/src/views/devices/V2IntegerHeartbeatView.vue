<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import { apiErrorDetail } from '../../api/client'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import {
  getIntegerHeartbeatHistory, getIntegerHeartbeatHistoryScope, getIntegerHeartbeatReadback, getIntegerHeartbeatStatus,
  integerHeartbeatIdText,
  startIntegerHeartbeat, stopIntegerHeartbeat,
  type IntegerHeartbeatFact, type IntegerHeartbeatHistoryItem, type IntegerHeartbeatHistoryScope,
  type IntegerHeartbeatHistoryScopeDiscovery, type IntegerHeartbeatScope, type IntegerHeartbeatStatus,
} from '../../api/v2IntegerHeartbeat'

const props = defineProps<{ siteId: IntegerWireId; launchId: string }>()
type Operation = 'status' | 'start' | 'stop' | 'readback'

const status = ref<IntegerHeartbeatStatus>()
const statusCurrent = ref(false)
const runId = ref('')
const mayNeedStop = ref(false)
const busy = ref<Operation>()
const error = ref('')
const facts = ref<IntegerHeartbeatFact[]>([])
const hasReadback = ref(false)
const history = ref<IntegerHeartbeatHistoryItem[]>([])
const historyScope = ref<IntegerHeartbeatHistoryScope>()
const historyState = ref<'idle' | 'loading' | 'ready' | 'unavailable' | 'failed'>('idle')
const historyError = ref('')
const historyHasMore = ref(false)
const historyCursor = ref<IntegerWireId | null>(null)
let request: AbortController | undefined
let historyRequest: AbortController | undefined

const canStart = computed(() => !busy.value && statusCurrent.value
  && status.value?.state === 'READY' && status.value.drained && status.value.runtime_selection_required !== true)
const canStop = computed(() => mayNeedStop.value && busy.value !== 'start' && busy.value !== 'stop')
const canReadback = computed(() => !busy.value && statusCurrent.value && Boolean(runId.value))
const missed = computed(() => facts.value.filter(fact => fact.outcome === 'NO_REPLY').length)

function reset(): void {
  request?.abort()
  historyRequest?.abort()
  request = undefined
  historyRequest = undefined
  status.value = undefined
  statusCurrent.value = false
  runId.value = ''
  mayNeedStop.value = false
  busy.value = undefined
  error.value = ''
  facts.value = []
  hasReadback.value = false
  history.value = []
  historyScope.value = undefined
  historyState.value = 'idle'
  historyError.value = ''
  historyHasMore.value = false
  historyCursor.value = null
}

function pinRun(value: IntegerWireId): void {
  const text = integerHeartbeatIdText(value)
  if (text === null || (runId.value && runId.value !== text)) {
    throw new Error('Host 返回的 Heartbeat run ID 不匹配')
  }
  runId.value = text
}

function operationError(cause: unknown, operation: Operation): string {
  const detail = apiErrorDetail(cause)
  if (detail.status === 401) return '当前会话未认证，未取得 Heartbeat 数据。'
  if (detail.status === 403) return '当前工作区暂未授权 Heartbeat。'
  if (detail.status === 409) return 'Heartbeat 当前不可用，请刷新状态后重试。'
  if (detail.status === 503) {
    if (operation === 'stop') return '停止尚未确认完成，请刷新状态或再次停止。'
    return 'Heartbeat 当前不可用，请稍后重试。'
  }
  return 'Heartbeat 请求失败，请稍后重试。'
}

function formatUserDateTime(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
  }).format(date)
}

function roleLabel(role: IntegerHeartbeatFact['role']): string { return role === 'PRIMARY' ? '主用' : '备用' }
function outcomeLabel(outcome: IntegerHeartbeatFact['outcome']): string { return outcome === 'REPLY' ? '成功' : '未收到回复' }

function discoverHistoryScope(result: IntegerHeartbeatHistoryScopeDiscovery): IntegerHeartbeatHistoryScope | undefined {
  if (result.site_id === undefined || result.launch_id === undefined) return undefined
  if (String(result.site_id) !== String(props.siteId) || result.launch_id !== props.launchId) {
    throw new Error('Heartbeat 历史范围与当前工作区不匹配')
  }
  if (result.prior_launch_id === undefined && result.run_id === undefined) return undefined
  if (result.prior_launch_id === undefined || result.run_id === undefined
    || result.prior_launch_id === props.launchId || integerHeartbeatIdText(result.run_id) === null) {
    throw new Error('Heartbeat 历史授权范围不完整')
  }
  return { priorLaunchId: result.prior_launch_id, runId: result.run_id }
}

async function loadHistoryScope(): Promise<void> {
  const current = new AbortController()
  historyRequest?.abort()
  historyRequest = current
  try {
    const result = discoverHistoryScope(await getIntegerHeartbeatHistoryScope(
      { siteId: props.siteId, launchId: props.launchId }, current.signal,
    ))
    if (current.signal.aborted) return
    historyScope.value = result
    historyState.value = result ? 'idle' : 'unavailable'
  } catch (cause) {
    if (current.signal.aborted) return
    historyScope.value = undefined
    historyState.value = 'failed'
    historyError.value = cause instanceof Error ? cause.message : '历史记录暂时不可用，请稍后重试。'
  } finally {
    if (historyRequest === current) historyRequest = undefined
  }
}

function validateHistory(
  result: Awaited<ReturnType<typeof getIntegerHeartbeatHistory>>,
  scope: IntegerHeartbeatHistoryScope,
  limit: number,
): typeof result {
  if (
    String(result.site_id) !== String(props.siteId) || result.launch_id !== props.launchId
    || result.prior_launch_id !== scope.priorLaunchId || String(result.run_id) !== String(scope.runId)
    || !Array.isArray(result.items) || result.items.length > limit || result.count !== result.items.length
    || result.has_more !== (result.next_cursor !== null)
  ) throw new Error('Heartbeat 历史范围或分页信息不匹配')
  return result
}

async function loadHistory(afterSequence?: IntegerWireId): Promise<void> {
  const scope = historyScope.value
  if (!scope) {
    historyState.value = 'unavailable'
    return
  }
  historyRequest?.abort()
  const current = new AbortController()
  historyRequest = current
  historyState.value = 'loading'
  historyError.value = ''
  const limit = 16
  try {
    const result = validateHistory(await getIntegerHeartbeatHistory(
      { siteId: props.siteId, launchId: props.launchId }, scope.priorLaunchId, String(scope.runId),
      { afterSequence, limit, signal: current.signal },
    ), scope, limit)
    if (current.signal.aborted) return
    history.value = afterSequence === undefined ? result.items : [...history.value, ...result.items]
    historyHasMore.value = result.has_more
    historyCursor.value = result.next_cursor
    historyState.value = 'ready'
  } catch (cause) {
    if (current.signal.aborted) return
    const detail = apiErrorDetail(cause)
    if (detail.status === 403) {
      history.value = []
      historyHasMore.value = false
      historyCursor.value = null
    } else if (afterSequence === undefined) {
      history.value = []
      historyHasMore.value = false
      historyCursor.value = null
    }
    historyState.value = detail.status !== 403 && afterSequence !== undefined && history.value.length > 0
      ? 'ready' : 'failed'
    historyError.value = cause instanceof Error ? cause.message : '历史记录暂时不可用，请稍后重试。'
  } finally {
    if (historyRequest === current) historyRequest = undefined
  }
}

async function perform(operation: Operation): Promise<void> {
  if (operation === 'start' && !canStart.value) return
  if (operation === 'stop' ? !canStop.value : Boolean(busy.value)) return
  if (operation === 'readback' && !canReadback.value) return
  request?.abort() // Stop may supersede a GET; no overlapping start and stop POSTs.
  const current = new AbortController()
  request = current
  const scope: IntegerHeartbeatScope = { siteId: props.siteId, launchId: props.launchId }
  const active = () => request === current && !current.signal.aborted
    && String(props.siteId) === String(scope.siteId) && props.launchId === scope.launchId
  busy.value = operation
  error.value = ''
  if (operation === 'start') {
    // Until Host reports otherwise, a submitted start may own resources.
    mayNeedStop.value = true
    statusCurrent.value = false
    facts.value = []
    hasReadback.value = false
  }
  if (operation === 'readback') {
    facts.value = []
    hasReadback.value = false
  }
  try {
    if (operation === 'readback') {
      const result = await getIntegerHeartbeatReadback(scope, current.signal)
      if (!active()) return
      pinRun(result.run_id)
      facts.value = result.readback
      hasReadback.value = true
    } else {
      const result = operation === 'start'
        ? await startIntegerHeartbeat(scope, current.signal)
        : operation === 'stop'
          ? await stopIntegerHeartbeat(scope, current.signal)
          : await getIntegerHeartbeatStatus(scope, current.signal)
      if (!active()) return
      if (result.runtime_selection_required === true) {
        // Ordinary acquisition belongs to the mature selector. This
        // diagnostic view only follows the actual admitted native run.
        const next = result.run_id === null ? '' : integerHeartbeatIdText(result.run_id)
        if (next === null) throw new Error('Host 返回的 Heartbeat run ID 不匹配')
        if (next !== runId.value) { runId.value = next; facts.value = []; hasReadback.value = false }
      } else if (result.run_id !== null) pinRun(result.run_id)
      else throw new Error('Host 返回的 Heartbeat run ID 不匹配')
      status.value = result
      statusCurrent.value = true
      // Display both drain flags as returned; never infer successful drain from state alone.
      mayNeedStop.value = !result.drained
    }
  } catch (cause) {
    if (!active()) return
    statusCurrent.value = false
    facts.value = []
    hasReadback.value = false
    error.value = operationError(cause, operation)
    // Revocation or transport failure does not prove that a previously
    // running owner stopped. Keep the explicit cleanup control available.
  } finally {
    if (request === current) {
      request = undefined
      busy.value = undefined
    }
  }
}

watch(() => [props.siteId, props.launchId], () => {
  reset()
  void perform('status')
  void loadHistoryScope()
}, { immediate: true })
onBeforeUnmount(reset)
</script>

<template>
  <section class="integer-heartbeat" aria-label="V2 Heartbeat">
    <header>
      <h2>Heartbeat</h2>
      <p>查看实时心跳状态，按需开始、停止并读取已保存结果。</p>
    </header>
    <div class="heartbeat-controls">
      <button type="button" data-testid="heartbeat-start" :disabled="!canStart" @click="perform('start')">开始采集</button>
      <button type="button" data-testid="heartbeat-stop" :disabled="!canStop" @click="perform('stop')">停止并确认排空</button>
      <button type="button" data-testid="heartbeat-status" :disabled="Boolean(busy)" @click="perform('status')">刷新状态</button>
      <button type="button" data-testid="heartbeat-readback" :disabled="!canReadback" @click="perform('readback')">读取已落盘结果</button>
    </div>
    <p v-if="busy" role="status">正在{{ { status: '刷新状态', start: '请求开始', stop: '请求停止并排空', readback: '读取已落盘结果' }[busy] }}…</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <template v-if="status">
      <p data-testid="heartbeat-host-state">当前状态{{ statusCurrent ? '' : '（待重新确认）' }}：
        {{ { READY: '就绪', RUNNING: '运行中', STOPPED: '已停止', COMPLETED: '已完成', FAILED: '失败', DRAIN_UNCONFIRMED: '排空未确认' }[status.state] }}</p>
      <p data-testid="heartbeat-drain">
        停止状态：{{ status.drained ? '已确认完成' : '尚未完成' }}；
        异常未确认：{{ status.drain_unconfirmed ? '是' : '否' }}。
      </p>
    </template>
    <p v-else>尚无可用状态。</p>
    <template v-if="hasReadback">
      <p data-testid="heartbeat-fact-summary">已落盘验证样本：{{ facts.length }}，未回包：{{ missed }}。仅统计已验证样本，不代表全部采集数据。</p>
      <table v-if="facts.length" data-testid="heartbeat-facts">
        <thead><tr><th>探测次数</th><th>管理角色</th><th>接收时间</th><th>结果</th><th>RTT (ms)</th><th>超时 (ms)</th></tr></thead>
        <tbody>
          <tr v-for="fact in facts" :key="String(fact.sequence)">
            <td>第 {{ Number(fact.probe_sequence) + 1 }} 次</td>
            <td>{{ roleLabel(fact.role) }}</td>
            <td>{{ formatUserDateTime(fact.received_at) }}</td>
            <td>{{ outcomeLabel(fact.outcome) }}</td>
            <td>{{ fact.rtt_ms ?? '—' }}</td>
            <td>{{ fact.timeout_ms }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else>没有已验证的持久样本。</p>
    </template>
    <section class="heartbeat-history" aria-label="Heartbeat 历史记录">
      <header><h2>历史记录</h2><span>只读</span></header>
      <p v-if="!historyScope" class="muted">当前没有可读取的历史记录。</p>
      <template v-else>
        <div class="heartbeat-controls">
          <button type="button" data-testid="heartbeat-history-load" :disabled="historyState === 'loading'" @click="loadHistory()">读取历史记录</button>
          <button v-if="historyHasMore && historyCursor !== null" type="button" data-testid="heartbeat-history-next" :disabled="historyState === 'loading'" @click="loadHistory(historyCursor)">下一页</button>
        </div>
        <p v-if="historyError" role="alert">{{ historyError }}</p>
        <table v-if="history.length" data-testid="heartbeat-history">
          <thead><tr><th>记录</th><th>管理角色</th><th>接收时间</th><th>结果</th><th>RTT (ms)</th><th>超时 (ms)</th></tr></thead>
          <tbody><tr v-for="item in history" :key="String(item.sequence)">
            <template v-if="item.fact">
              <td>已验证样本</td><td>{{ roleLabel(item.fact.role) }}</td><td>{{ formatUserDateTime(item.fact.received_at) }}</td>
              <td>{{ outcomeLabel(item.fact.outcome) }}</td><td>{{ item.fact.rtt_ms ?? '—' }}</td><td>{{ item.fact.timeout_ms }}</td>
            </template>
            <template v-else><td colspan="6">已保留原始证据，暂无可显示事实</td></template>
          </tr></tbody>
        </table>
        <p v-else-if="historyState === 'ready'">没有历史记录。</p>
      </template>
    </section>
  </section>
</template>

<style scoped>
.integer-heartbeat { display: flex; flex-direction: column; gap: 8px; padding: 12px; border: 1px solid var(--el-border-color); }
.integer-heartbeat h2 { margin: 0; font-size: 16px; }
.integer-heartbeat p { margin: 0; }
.heartbeat-controls { display: flex; gap: 8px; flex-wrap: wrap; }
.integer-heartbeat table { width: 100%; border-collapse: collapse; }
.integer-heartbeat th, .integer-heartbeat td { padding: 6px 8px; border-bottom: 1px solid var(--el-border-color-lighter); text-align: left; }
.heartbeat-history { display: flex; flex-direction: column; gap: 8px; }
.heartbeat-history header { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.heartbeat-history h2 { margin: 0; font-size: 15px; }
.heartbeat-history p { margin: 0; }
.muted { color: var(--nc-text-muted); }
</style>
