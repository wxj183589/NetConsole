<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import { apiErrorDetail } from '../../api/client'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import {
  getIntegerHeartbeatReadback, getIntegerHeartbeatStatus, integerHeartbeatIdText, startIntegerHeartbeat, stopIntegerHeartbeat,
  type IntegerHeartbeatFact, type IntegerHeartbeatScope, type IntegerHeartbeatStatus,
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
let request: AbortController | undefined

const canStart = computed(() => !busy.value && statusCurrent.value
  && status.value?.state === 'READY' && status.value.drained)
const canStop = computed(() => mayNeedStop.value && busy.value !== 'start' && busy.value !== 'stop')
const canReadback = computed(() => !busy.value && statusCurrent.value && Boolean(runId.value))
const missed = computed(() => facts.value.filter(fact => fact.outcome === 'NO_REPLY').length)

function reset(): void {
  request?.abort()
  request = undefined
  status.value = undefined
  statusCurrent.value = false
  runId.value = ''
  mayNeedStop.value = false
  busy.value = undefined
  error.value = ''
  facts.value = []
  hasReadback.value = false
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
  if (detail.status === 401) return 'Desktop 会话未经认证；未取得本次 Heartbeat 数据。'
  if (detail.status === 403) return 'Host 未批准或已撤销 Heartbeat 能力。'
  if (detail.status === 409) return 'Heartbeat 当前范围不匹配或一次性能力已使用。请刷新 Host 状态。'
  if (detail.status === 503) {
    if (operation === 'stop') return '停止请求未确认排空；请刷新 Host 状态或再次停止。'
    return 'Heartbeat 当前不可用；未确认已排空。请刷新 Host 状态。'
  }
  return detail.message || 'Heartbeat 请求失败。'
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
      pinRun(result.run_id)
      status.value = result
      statusCurrent.value = true
      // Display both Host flags as returned; never infer successful drain from state alone.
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
}, { immediate: true })
onBeforeUnmount(reset)
</script>

<template>
  <section class="integer-heartbeat" aria-label="V2 Heartbeat">
    <header>
      <h2>Heartbeat</h2>
      <p>仅使用 Host 独立批准的一次性有限采集窗口；开始、停止均须显式操作。</p>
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
      <p data-testid="heartbeat-host-state">最近 Host 状态{{ statusCurrent ? '' : '（待重新确认）' }}：
        {{ { READY: '就绪', RUNNING: '运行中', STOPPED: '已停止', COMPLETED: '已完成', FAILED: '失败', DRAIN_UNCONFIRMED: '排空未确认' }[status.state] }} · Run {{ runId }}</p>
      <p data-testid="heartbeat-drain">
        Host 排空标记：{{ status.drained ? '已确认' : '未排空' }}；
        排空异常未确认：{{ status.drain_unconfirmed ? '是' : '否' }}。
      </p>
    </template>
    <p v-else>尚无已确认的 Host 状态。</p>
    <template v-if="hasReadback">
      <p data-testid="heartbeat-fact-summary">已落盘验证样本：{{ facts.length }}，未回包：{{ missed }}。仅统计已验证样本，不代表全部采集数据。</p>
      <table v-if="facts.length" data-testid="heartbeat-facts">
        <thead><tr><th>序号 / Probe</th><th>设备 / 地址 ID</th><th>地址角色</th><th>接收时间</th><th>结果</th><th>RTT (ms)</th><th>超时 (ms)</th></tr></thead>
        <tbody>
          <tr v-for="fact in facts" :key="String(fact.sequence)">
            <td>{{ fact.sequence }} / {{ fact.probe_sequence }}</td>
            <td>{{ fact.device_id }} / {{ fact.address_id }}</td>
            <td>{{ fact.role }}</td>
            <td>{{ fact.received_at }}</td>
            <td>{{ fact.outcome }}</td>
            <td>{{ fact.rtt_ms ?? '—' }}</td>
            <td>{{ fact.timeout_ms }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else>没有已验证的持久样本。</p>
    </template>
  </section>
</template>

<style scoped>
.integer-heartbeat { display: flex; flex-direction: column; gap: 8px; padding: 12px; border: 1px solid var(--el-border-color); }
.integer-heartbeat h2 { margin: 0; font-size: 16px; }
.integer-heartbeat p { margin: 0; }
.heartbeat-controls { display: flex; gap: 8px; flex-wrap: wrap; }
.integer-heartbeat table { width: 100%; border-collapse: collapse; }
.integer-heartbeat th, .integer-heartbeat td { padding: 6px 8px; border-bottom: 1px solid var(--el-border-color-lighter); text-align: left; }
</style>
