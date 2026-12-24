<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { ApiRequestError, apiErrorDetail } from '../../api/client'
import {
  getIntegerSyslogConfig, getIntegerSyslogHistory, getIntegerSyslogHistoryScope, getIntegerSyslogReadback, getIntegerSyslogStatus,
  reopenIntegerSyslog, stopIntegerSyslog,
  type IntegerSyslogConfig, type IntegerSyslogHistoryFact, type IntegerSyslogHistoryScope, type IntegerSyslogHistoryScopeDiscovery, type IntegerSyslogHistoryPage,
  type IntegerSyslogReadback, type IntegerSyslogStatus,
} from '../../api/v2IntegerSyslog'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import V2SyslogRadioEventCell from './V2SyslogRadioEventCell.vue'

const props = defineProps<{
  expectedSiteId: string
  expectedLaunchId: string
  /** Only a Host-provided approved segment may be used; the Renderer never creates one. */
  approvedHistoryScope?: IntegerSyslogHistoryScope
}>()

type LoadState = 'idle' | 'loading' | 'ready' | 'unauthorized' | 'failed'
type Action = 'reopen' | 'stop' | ''

const status = ref<IntegerSyslogStatus>()
const statusState = ref<LoadState>('idle')
const statusError = ref('')
const savedConfig = ref<IntegerSyslogConfig>()
const configState = ref<LoadState>('idle')
const configError = ref('')
const readback = ref<IntegerSyslogReadback>()
const readbackState = ref<LoadState>('idle')
const readbackError = ref('')
const history = ref<IntegerSyslogHistoryFact[]>([])
const historyScope = ref<IntegerSyslogHistoryScope>()
const historyState = ref<LoadState>('idle')
const historyError = ref('')
const historyHasMore = ref(false)
const historyCursor = ref<IntegerWireId | null>(null)
const action = ref<Action>('')
let requestGeneration = 0
let requestController: AbortController | undefined
let historyRequestController: AbortController | undefined

const authUnavailable = computed(() => statusState.value === 'unauthorized')
const busy = computed(() => statusState.value === 'loading' || action.value !== '')
const statusLabel = computed(() => status.value?.state || (authUnavailable.value ? '未授权' : '未读取'))
const historyAvailable = computed(() => Boolean(historyScope.value))
const statusText = computed(() => ({
  RUNNING: '运行中', STOPPED: '已停止', READY: '就绪', FAILED: '失败',
}[status.value?.state || ''] || statusLabel.value))

const protocols = computed(() => [
  { key: 'tcp', label: 'TCP', enabled: status.value?.saved_listener.tcp_enabled ?? false, address: status.value?.tcp_address ?? null },
  { key: 'udp', label: 'UDP', enabled: status.value?.saved_listener.udp_enabled ?? false, address: status.value?.udp_address ?? null },
])
const protocolSummary = computed(() => {
  const active = protocols.value.filter((protocol) => protocol.address !== null).map((protocol) => protocol.label)
  if (!active.length) return '无协议监听'
  if (active.length === protocols.value.length) return 'TCP / UDP 均监听'
  return `部分协议监听：${active.join(' / ')}`
})

function matchesScope(payload: { site_id: IntegerWireId; launch_id: string }): boolean {
  return String(payload.site_id) === props.expectedSiteId && payload.launch_id === props.expectedLaunchId
}

function requireScope<T extends { site_id: IntegerWireId; launch_id: string }>(payload: T): T {
  if (!matchesScope(payload)) throw new Error('Syslog 返回结果与当前局点或 launch 不匹配，未显示结果')
  return payload
}

function isUnauthorized(cause: unknown): boolean {
  return cause instanceof ApiRequestError && cause.status === 403
}

function errorMessage(cause: unknown, fallback = 'Syslog 当前不可用，请稍后重试。'): string {
  const detail = apiErrorDetail(cause)
  if (detail.status === 401) return '当前会话未认证，未读取 Syslog 数据。'
  if (detail.status === 403) return '当前工作区暂未授权 Syslog。'
  if (detail.status === 409) return 'Syslog 当前范围已变化，请刷新状态。'
  if (detail.status === 503) return fallback
  return fallback
}

function addressLabel(address: { host: string; port: number } | null): string {
  if (!address) return '—'
  return address.host.includes(':') ? `[${address.host}]:${address.port}` : `${address.host}:${address.port}`
}

function formatReceivedTime(value: string): string {
  const milliseconds = Number(value) / 1_000_000
  if (!Number.isFinite(milliseconds)) return '—'
  const date = new Date(milliseconds)
  return Number.isNaN(date.getTime()) ? '—' : new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
  }).format(date)
}

function protocolState(address: { host: string; port: number } | null): string {
  return address ? '正在监听' : '未监听'
}

function savedAddressLabel(listener: IntegerSyslogStatus['saved_listener']): string {
  return listener.address.includes(':') ? `[${listener.address}]:${listener.port}` : `${listener.address}:${listener.port}`
}

function validateConfig(result: IntegerSyslogConfig): IntegerSyslogConfig {
  return requireScope(result)
}

function lossLabel(loss: Record<string, number | string>): string {
  const entries = Object.entries(loss)
  const labels: Record<string, string> = {
    tcp_framing_rejections: 'TCP 已观测分帧拒绝',
    tcp_truncated_octet_frames: '其中明确截断的计数字节帧',
    tcp_receive_errors: 'TCP 接收异常（未知消息数）',
  }
  return entries.length ? entries.map(([key, value]) => key === 'tcp_connections_rejected_at_capacity'
    ? `TCP 容量拒绝连接 ${value} 个（非日志丢失计数）`
    : `${labels[key] || key}=${value}`).join(' · ') : '无已报告丢失'
}

function validateReadback(result: IntegerSyslogReadback): IntegerSyslogReadback {
  requireScope(result)
  if (!Array.isArray(result.readback) || result.count !== result.readback.length
    || (result.coverage !== undefined && (
      result.coverage !== 'LATEST_COMMITTED_PREVIEW' || !Number.isSafeInteger(result.total_count)
      || result.total_count! < result.count || result.has_more !== (result.total_count! > result.count)
    ))) {
    throw new Error('Syslog Readback 数量与内容不一致，未显示结果')
  }
  return result
}

function validateHistory(result: IntegerSyslogHistoryPage, scope: IntegerSyslogHistoryScope, limit: number, afterSequence?: IntegerWireId): IntegerSyslogHistoryPage {
  requireScope(result)
  const sequenceText = (value: unknown): string | null => {
    if (typeof value === 'number') return Number.isSafeInteger(value) && value > 0 ? String(value) : null
    if (typeof value !== 'string' || !/^[1-9][0-9]{0,18}$/.test(value)) return null
    return BigInt(value) <= 9223372036854775807n ? value : null
  }
  const afterText = afterSequence === undefined ? undefined : sequenceText(afterSequence)
  if (afterSequence !== undefined && afterText === null) throw new Error('Syslog History 请求游标无效')
  let previous = afterText ?? undefined
  let last: bigint | undefined
  const sequences = Array.isArray(result.items) ? result.items.map((item) => {
    const text = item && typeof item === 'object' ? sequenceText(item.sequence) : null
    if (text === null) throw new Error('已批准 Syslog History scope 或分页元数据不匹配，未显示结果')
    const sequence = BigInt(text)
    if (previous !== undefined && sequence !== BigInt(previous) + 1n) throw new Error('已批准 Syslog History scope 或分页元数据不匹配，未显示结果')
    previous = text
    last = sequence
    return sequence
  }) : []
  if (
    result.capture_launch_id !== scope.captureLaunchId
    || String(result.run_id) !== String(scope.runId)
    || String(result.session_id) !== String(scope.sessionId)
    || String(result.raw_stream_id) !== String(scope.rawStreamId)
    || String(result.segment_id) !== String(scope.segmentId)
    || !Array.isArray(result.items)
    || result.items.length > limit
    || (result.has_more && result.items.length !== limit)
    || (result.has_more && (!sequences.length || sequenceText(result.next_cursor) !== String(last)))
    || result.has_more !== (result.next_cursor !== null)
  ) throw new Error('已批准 Syslog History scope 或分页元数据不匹配，未显示结果')
  return result
}

function discoverScope(result: IntegerSyslogHistoryScopeDiscovery): IntegerSyslogHistoryScope | undefined {
  if (result.site_id === undefined || result.launch_id === undefined) return undefined
  if (String(result.site_id) !== props.expectedSiteId || result.launch_id !== props.expectedLaunchId) {
    throw new Error('Syslog History scope 与当前局点或 launch 不匹配，未启用历史')
  }
  const values = [result.capture_launch_id, result.run_id, result.session_id, result.raw_stream_id, result.segment_id]
  if (values.every((value) => value === undefined)) return undefined
  if (values.some((value) => value === undefined || (typeof value !== 'string' && typeof value !== 'number'))) {
    throw new Error('Syslog History scope 不完整，未启用历史')
  }
  return {
    captureLaunchId: result.capture_launch_id!,
    runId: result.run_id!,
    sessionId: result.session_id!,
    rawStreamId: result.raw_stream_id!,
    segmentId: result.segment_id!,
  }
}

async function discoverHistoryScope(controller: AbortController, generation: number, siteId: string, launchId: string): Promise<void> {
  if (props.approvedHistoryScope) {
    historyScope.value = props.approvedHistoryScope
    return
  }
  try {
    const result = discoverScope(await getIntegerSyslogHistoryScope(siteId, launchId, controller.signal))
    if (controller.signal.aborted || generation !== requestGeneration) return
    historyScope.value = result
  } catch {
    if (controller.signal.aborted || generation !== requestGeneration) return
    historyScope.value = undefined
  }
}

async function loadReadback(controller: AbortController, generation: number, siteId: string, launchId: string): Promise<void> {
  readbackState.value = 'loading'
  readbackError.value = ''
  try {
    const result = validateReadback(await getIntegerSyslogReadback(siteId, launchId, controller.signal))
    if (controller.signal.aborted || generation !== requestGeneration) return
    readback.value = result
    readbackState.value = 'ready'
  } catch (cause) {
    if (controller.signal.aborted || generation !== requestGeneration) return
    readback.value = undefined
    readbackState.value = isUnauthorized(cause) ? 'unauthorized' : 'failed'
    readbackError.value = isUnauthorized(cause)
      ? '当前工作区暂未授权日志读取，未显示日志数据。'
      : errorMessage(cause, '监听配置暂时不可用，请稍后重试。')
  }
}

async function loadSavedConfig(controller: AbortController, generation: number, siteId: string, launchId: string): Promise<void> {
  configState.value = 'loading'
  configError.value = ''
  try {
    const result = validateConfig(await getIntegerSyslogConfig(siteId, launchId, controller.signal))
    if (controller.signal.aborted || generation !== requestGeneration) return
    savedConfig.value = result
    configState.value = 'ready'
  } catch (cause) {
    if (controller.signal.aborted || generation !== requestGeneration) return
    savedConfig.value = undefined
    configState.value = isUnauthorized(cause) ? 'unauthorized' : 'failed'
    configError.value = isUnauthorized(cause)
      ? '当前工作区暂时无法读取监听配置。'
      : errorMessage(cause)
  }
}

async function load(): Promise<void> {
  requestController?.abort()
  const controller = new AbortController()
  requestController = controller
  const generation = ++requestGeneration
  const siteId = props.expectedSiteId
  const launchId = props.expectedLaunchId
  status.value = undefined
  statusError.value = ''
  statusState.value = 'loading'
  savedConfig.value = undefined
  configError.value = ''
  configState.value = 'idle'
  readback.value = undefined
  readbackError.value = ''
  readbackState.value = 'idle'
  history.value = []
  historyRequestController?.abort()
  historyRequestController = undefined
  historyScope.value = props.approvedHistoryScope
  historyError.value = ''
  historyState.value = historyAvailable.value ? 'idle' : 'unauthorized'
  historyHasMore.value = false
  historyCursor.value = null
  void loadSavedConfig(controller, generation, siteId, launchId)
  let statusReady = false
  try {
    const result = requireScope(await getIntegerSyslogStatus(siteId, launchId, controller.signal))
    if (controller.signal.aborted || generation !== requestGeneration) return
    status.value = result
    statusState.value = 'ready'
    statusReady = true
  } catch (cause) {
    if (controller.signal.aborted || generation !== requestGeneration) return
    status.value = undefined
    statusState.value = isUnauthorized(cause) ? 'unauthorized' : 'failed'
    statusError.value = isUnauthorized(cause)
      ? '当前工作区暂未授权 Syslog 操作，状态与控制不可用。'
      : errorMessage(cause, '读取结果暂时不可用，请稍后重试。')
    readbackState.value = isUnauthorized(cause) ? 'unauthorized' : 'idle'
    readbackError.value = isUnauthorized(cause) ? '当前工作区暂未授权日志读取，未显示日志数据。' : ''
  }
  await discoverHistoryScope(controller, generation, siteId, launchId)
  if (controller.signal.aborted || generation !== requestGeneration || !statusReady) return
  await loadReadback(controller, generation, siteId, launchId)
}

async function control(nextAction: Exclude<Action, ''>): Promise<void> {
  if (!status.value || authUnavailable.value || action.value) return
  const controller = new AbortController()
  action.value = nextAction
  statusError.value = ''
  try {
    const result = nextAction === 'reopen'
      ? await reopenIntegerSyslog(props.expectedSiteId, props.expectedLaunchId, controller.signal)
      : await stopIntegerSyslog(props.expectedSiteId, props.expectedLaunchId, controller.signal)
    requireScope(result)
    status.value = result
    readback.value = undefined
    await loadReadback(controller, requestGeneration, props.expectedSiteId, props.expectedLaunchId)
  } catch (cause) {
    if (controller.signal.aborted) return
    statusError.value = isUnauthorized(cause)
      ? '当前工作区暂未授权 Syslog 操作，未执行控制。'
      : errorMessage(cause)
    if (isUnauthorized(cause)) statusState.value = 'unauthorized'
  } finally {
    action.value = ''
  }
}

async function loadHistory(afterSequence?: IntegerWireId): Promise<void> {
  const scope = historyScope.value
  if (!scope) {
    historyState.value = 'unauthorized'
    historyError.value = '当前没有可读取的历史记录。'
    return
  }
  const limit = 32
  historyRequestController?.abort()
  const controller = new AbortController()
  historyRequestController = controller
  const generation = requestGeneration
  historyState.value = 'loading'
  historyError.value = ''
  try {
    const page = validateHistory(await getIntegerSyslogHistory(props.expectedSiteId, props.expectedLaunchId, scope, {
      afterSequence, limit, signal: controller.signal,
    }), scope, limit, afterSequence)
    if (controller.signal.aborted || generation !== requestGeneration) return
    history.value = afterSequence === undefined ? page.items : [...history.value, ...page.items]
    historyHasMore.value = page.has_more
    historyCursor.value = page.next_cursor
    historyState.value = 'ready'
  } catch (cause) {
    if (controller.signal.aborted || generation !== requestGeneration) return
    history.value = []
    historyHasMore.value = false
    historyCursor.value = null
    historyState.value = isUnauthorized(cause) ? 'unauthorized' : 'failed'
    historyError.value = isUnauthorized(cause)
      ? '当前工作区暂未授权历史读取，未显示历史数据。'
      : errorMessage(cause)
  } finally {
    if (historyRequestController === controller) historyRequestController = undefined
  }
}

onMounted(load)
watch(() => [props.expectedSiteId, props.expectedLaunchId, props.approvedHistoryScope], load)
onBeforeUnmount(() => {
  requestGeneration += 1
  requestController?.abort()
  historyRequestController?.abort()
})
</script>

<template>
  <section class="v2-integer-syslog" data-testid="v2-integer-syslog">
    <header class="heading">
      <div>
        <h1>Syslog</h1>
        <p class="scope">当前工作区 Syslog</p>
      </div>
      <button type="button" :disabled="busy || authUnavailable" @click="load">刷新状态</button>
    </header>

    <p v-if="statusState === 'loading'" role="status">正在读取 Syslog 状态…</p>
    <p v-if="statusError" class="error" role="alert">{{ statusError }}</p>
    <p v-if="configState === 'loading'" role="status">正在读取监听配置…</p>
    <p v-if="configError" class="error" role="alert">{{ configError }}</p>

    <section v-if="savedConfig" class="saved-listener" aria-label="监听配置" data-testid="integer-syslog-saved-listener">
      <h2>监听配置</h2>
      <div class="status-line"><span>地址 / 单端口</span><strong>{{ savedAddressLabel(savedConfig.saved_listener) }}</strong></div>
      <div class="status-line"><span>协议开关</span><strong>TCP {{ savedConfig.saved_listener.tcp_enabled ? '已启用' : '已禁用' }} · UDP {{ savedConfig.saved_listener.udp_enabled ? '已启用' : '已禁用' }}</strong></div>
      <p class="muted">配置来自当前工作区；本页面不修改监听配置。</p>
    </section>

    <template v-if="status">
      <section class="status-card" aria-label="Syslog 状态">
        <div class="status-line"><span>总体状态</span><strong data-testid="integer-syslog-state">{{ statusText }}</strong></div>
        <div class="status-line"><span>协议状态</span><strong data-testid="integer-syslog-protocol-summary">{{ protocolSummary }}</strong></div>
        <div class="status-line"><span>丢失/容量证据</span><span>{{ lossLabel(status.loss) }} · 未观测链路/系统丢失未知</span></div>
        <table class="protocols" data-testid="integer-syslog-protocols">
          <caption>监听协议实际状态</caption>
          <thead><tr><th>协议</th><th>已保存</th><th>实际状态</th><th>实际地址</th></tr></thead>
          <tbody>
            <tr v-for="protocol in protocols" :key="protocol.key">
              <th scope="row">{{ protocol.label }}</th>
              <td>{{ protocol.enabled ? '已启用' : '已禁用' }}</td>
              <td>{{ protocolState(protocol.address) }}</td>
              <td>{{ addressLabel(protocol.address) }}</td>
            </tr>
          </tbody>
        </table>
        <div class="actions">
          <button type="button" data-testid="integer-syslog-reopen" :disabled="busy || authUnavailable" @click="control('reopen')">
            {{ action === 'reopen' ? '重开中…' : '启动 / 重开' }}
          </button>
          <button type="button" data-testid="integer-syslog-stop" :disabled="busy || authUnavailable" @click="control('stop')">
            {{ action === 'stop' ? '停止中…' : '停止' }}
          </button>
        </div>
      </section>

    <section class="readback" aria-label="最近日志">
      <header><h2>最近日志</h2><span v-if="readback">{{ readback.count }} 条</span></header>
        <p v-if="readbackState === 'loading'" role="status">正在读取最近日志…</p>
        <p v-if="readbackError" class="error" data-testid="integer-syslog-readback-error" role="alert">{{ readbackError }}</p>
        <p v-if="readback" data-testid="integer-syslog-readback">最近读取 {{ readback.count }} 条日志。<template v-if="readback.coverage === 'LATEST_COMMITTED_PREVIEW' && readback.has_more">已确认共 {{ readback.total_count }} 条；完整记录请使用历史查询。</template></p>
        <p v-else-if="readbackState === 'ready'">没有可显示的日志。</p>
      </section>
    </template>

    <section class="history" aria-label="Syslog 历史记录">
      <header><h2>历史记录</h2><span>只读</span></header>
      <p v-if="!historyAvailable" class="muted">当前没有可读取的历史记录。</p>
      <template v-else>
        <button type="button" :disabled="historyState === 'loading'" @click="loadHistory()">读取历史记录</button>
        <button v-if="historyHasMore && historyCursor !== null" type="button" :disabled="historyState === 'loading'" @click="loadHistory(historyCursor)">下一页</button>
        <p v-if="historyError" class="error" role="alert">{{ historyError }}</p>
        <table v-if="history.length" data-testid="integer-syslog-history">
          <thead><tr><th>协议</th><th>来源</th><th>接收时间</th><th>设备报告时间</th><th>无线事件</th><th>消息</th></tr></thead>
          <tbody><tr v-for="fact in history" :key="String(fact.sequence)">
            <td>{{ fact.transport }}</td><td>{{ fact.source_ip }}:{{ fact.source_port }}</td>
            <td>{{ formatReceivedTime(fact.received_ns) }}</td><td>{{ fact.reported_time_text ?? '未提供' }}</td>
            <td><V2SyslogRadioEventCell :event="fact.radio_event" /></td><td>{{ fact.message }}</td>
          </tr></tbody>
        </table>
        <p v-else-if="historyState === 'ready'">没有历史记录。</p>
      </template>
    </section>
  </section>
</template>

<style scoped>
.v2-integer-syslog { display: flex; flex-direction: column; gap: 16px; width: 100%; height: 100%; min-width: 0; min-height: 0; overflow: auto; padding: 20px; }
.heading, .status-line, .readback > header, .history > header { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.heading h1, h2 { margin: 0; }
.scope, .muted { margin: 4px 0 0; color: var(--nc-text-muted); font-size: 12px; overflow-wrap: anywhere; }
.error { margin: 0; color: var(--nc-danger); }
.status-card, .readback, .history { display: flex; flex-direction: column; gap: 12px; padding: 16px; border: 1px solid var(--nc-border-light); border-radius: var(--nc-radius-base); background: var(--nc-bg-card); }
.saved-listener { display: flex; flex-direction: column; gap: 8px; padding: 12px; border: 1px solid var(--nc-border-light); border-radius: var(--nc-radius-sm); }
.saved-listener h2 { font-size: 14px; }
.status-line { min-height: 28px; }
.protocols { width: 100%; border-collapse: collapse; }
.protocols th, .protocols td { padding: 8px; border-top: 1px solid var(--nc-border-light); text-align: left; }
.protocols caption { padding-bottom: 6px; color: var(--nc-text-secondary); text-align: left; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; }
button { min-height: 32px; padding: 0 12px; border: 1px solid var(--nc-border-light); border-radius: var(--nc-radius-sm); background: var(--nc-bg-card); color: inherit; cursor: pointer; }
button:hover:not(:disabled) { border-color: var(--nc-primary); color: var(--nc-primary); }
button:disabled { cursor: not-allowed; opacity: .55; }
pre { max-height: 320px; margin: 0; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
.history table { width: 100%; border-collapse: collapse; }
.history th, .history td { padding: 8px; border-top: 1px solid var(--nc-border-light); text-align: left; vertical-align: top; }
.history td:last-child { white-space: pre-wrap; overflow-wrap: anywhere; }
@media (max-width: 700px) { .v2-integer-syslog { padding: 12px; } .heading { align-items: flex-start; flex-direction: column; } }
</style>
