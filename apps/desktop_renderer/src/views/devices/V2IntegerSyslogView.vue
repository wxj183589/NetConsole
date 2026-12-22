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
const historyActionLabel = computed(() => history.value.length ? '刷新已批准 History' : '读取已批准 History')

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

function errorMessage(cause: unknown): string {
  return apiErrorDetail(cause).message
}

function addressLabel(address: { host: string; port: number } | null): string {
  if (!address) return '—'
  return address.host.includes(':') ? `[${address.host}]:${address.port}` : `${address.host}:${address.port}`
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
  return entries.length ? entries.map(([key, value]) => `${key}=${value}`).join(' · ') : '无已报告丢失'
}

function validateReadback(result: IntegerSyslogReadback): IntegerSyslogReadback {
  requireScope(result)
  if (!Array.isArray(result.readback) || result.count !== result.readback.length) {
    throw new Error('Syslog Readback 数量与内容不一致，未显示结果')
  }
  return result
}

function validateHistory(result: IntegerSyslogHistoryPage, scope: IntegerSyslogHistoryScope, limit: number): IntegerSyslogHistoryPage {
  requireScope(result)
  if (
    result.capture_launch_id !== scope.captureLaunchId
    || String(result.run_id) !== String(scope.runId)
    || String(result.session_id) !== String(scope.sessionId)
    || String(result.raw_stream_id) !== String(scope.rawStreamId)
    || String(result.segment_id) !== String(scope.segmentId)
    || !Array.isArray(result.items)
    || result.items.length > limit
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
      ? 'Host 未批准 Syslog Readback，未显示日志数据。'
      : errorMessage(cause)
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
      ? '当前桌面会话未授权 Static Catalog，未显示已保存配置。'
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
      ? 'Host 未批准 Syslog 操作，状态与控制不可用。'
      : errorMessage(cause)
    readbackState.value = isUnauthorized(cause) ? 'unauthorized' : 'idle'
    readbackError.value = isUnauthorized(cause) ? 'Host 未批准 Syslog Readback，未显示日志数据。' : ''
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
      ? 'Host 未批准 Syslog 操作，未执行控制。'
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
    historyError.value = '未提供 Host 单独签发的 Syslog History 范围，未读取历史。'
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
    }), scope, limit)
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
      ? 'Host 未批准或已撤销 Syslog History，未显示历史数据。'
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
        <p class="scope">已绑定局点 {{ expectedSiteId }} · launch {{ expectedLaunchId }}</p>
      </div>
      <button type="button" :disabled="busy || authUnavailable" @click="load">刷新状态</button>
    </header>

    <p v-if="statusState === 'loading'" role="status">正在读取 Syslog 状态…</p>
    <p v-if="statusError" class="error" role="alert">{{ statusError }}</p>
    <p v-if="configState === 'loading'" role="status">正在读取已保存 Static 配置…</p>
    <p v-if="configError" class="error" role="alert">{{ configError }}</p>

    <section v-if="savedConfig" class="saved-listener" aria-label="已保存 Static 监听配置" data-testid="integer-syslog-saved-listener">
      <h2>已保存 Static 监听配置</h2>
      <div class="status-line"><span>地址 / 单端口</span><strong>{{ savedAddressLabel(savedConfig.saved_listener) }}</strong></div>
      <div class="status-line"><span>协议开关</span><strong>TCP {{ savedConfig.saved_listener.tcp_enabled ? '已启用' : '已禁用' }} · UDP {{ savedConfig.saved_listener.udp_enabled ? '已启用' : '已禁用' }}</strong></div>
      <div class="status-line revision"><span>配置 revision</span><code>{{ savedConfig.saved_listener.revision }}</code></div>
      <p class="muted">只读显示 Static Catalog。启动、停止和重开仍需 Host 单独批准的 Syslog 操作能力；本页面不写入监听配置。</p>
    </section>

    <template v-if="status">
      <section class="status-card" aria-label="Syslog 状态">
        <div class="status-line"><span>总体状态</span><strong data-testid="integer-syslog-state">{{ statusLabel }}</strong></div>
        <div class="status-line"><span>协议状态</span><strong data-testid="integer-syslog-protocol-summary">{{ protocolSummary }}</strong></div>
        <div class="status-line"><span>丢失/容量证据</span><span>{{ lossLabel(status.loss) }}</span></div>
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

      <section class="readback" aria-label="Syslog Readback">
        <header><h2>Readback</h2><span v-if="readback">{{ readback.count }} 条</span></header>
        <p v-if="readbackState === 'loading'" role="status">正在读取已授权 Readback…</p>
        <p v-if="readbackError" class="error" data-testid="integer-syslog-readback-error" role="alert">{{ readbackError }}</p>
        <pre v-if="readback && readback.readback.length" data-testid="integer-syslog-readback">{{ JSON.stringify(readback.readback, null, 2) }}</pre>
        <p v-else-if="readbackState === 'ready'">没有已授权的 Readback 数据。</p>
      </section>
    </template>

    <section class="history" aria-label="已批准 Syslog History">
      <header><h2>已批准 History</h2><span>独立 bounded 只读范围</span></header>
      <p v-if="!historyAvailable" class="muted">未提供 Host 单独签发的 History 范围，未读取历史。</p>
      <template v-else>
        <button type="button" :disabled="historyState === 'loading'" @click="loadHistory()">{{ historyActionLabel }}</button>
        <button v-if="historyHasMore && historyCursor !== null" type="button" :disabled="historyState === 'loading'" @click="loadHistory(historyCursor)">下一页</button>
        <p v-if="historyError" class="error" role="alert">{{ historyError }}</p>
        <table v-if="history.length" data-testid="integer-syslog-history">
          <thead><tr><th>序号</th><th>协议</th><th>来源</th><th>设备 / 地址 ID</th><th>接收时间 (ns)</th><th>设备报告时间</th><th>无线事件</th><th>消息</th></tr></thead>
          <tbody><tr v-for="fact in history" :key="String(fact.sequence)">
            <td>{{ fact.sequence }}</td><td>{{ fact.transport }}</td><td>{{ fact.source_ip }}:{{ fact.source_port }}</td>
            <td>{{ fact.device_id ?? '未关联' }} / {{ fact.address_id ?? '未关联' }}</td><td>{{ fact.received_ns }}</td><td>{{ fact.reported_time_text ?? '未提供' }}</td>
            <td><V2SyslogRadioEventCell :event="fact.radio_event" /></td><td>{{ fact.message }}</td>
          </tr></tbody>
        </table>
        <p v-else-if="historyState === 'ready'">没有已批准的 History 数据。</p>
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
.revision code { overflow-wrap: anywhere; }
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
