<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { getGroundExecutionModes, getGroundPinnedHeartbeatHistory, getGroundPinnedQuickPingHistory, getGroundPinnedSyslogHistory } from '../../api/groundUnattended'
import type { GroundHistoryRecord } from '../../types/groundUnattended'
import { t } from '../../i18n/runtime'
import { LEGACY_SITE_CONTEXT_CHANGED_EVENT, SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'

const props = defineProps<{ siteId: string; allowSyslog: boolean; allowPing: boolean; allowHeartbeat?: boolean }>()
type HistorySource = 'syslog' | 'ping' | 'heartbeat'
const sources = ref<HistorySource[]>([])
const source = ref<HistorySource | null>(null)
const selected = ref(false)
const pending = ref(false)
const error = ref('')
const events = ref<GroundHistoryRecord[]>([])
const pingBatch = ref(false)
let capabilityRequest: AbortController | undefined
let historyRequest: AbortController | undefined

function closeSelection() {
  historyRequest?.abort()
  historyRequest = undefined
  selected.value = false
  pending.value = false
  error.value = ''
  events.value = []
}
function invalidateSite() {
  capabilityRequest?.abort()
  capabilityRequest = undefined
  source.value = null
  sources.value = []
  pingBatch.value = false
  closeSelection()
}
async function discover(site: string) {
  invalidateSite()
  if (!site) return
  const controller = new AbortController()
  capabilityRequest = controller
  try {
    const capabilities = await getGroundExecutionModes({ signal: controller.signal, cache: 'no-store' })
    if (capabilityRequest === controller && props.siteId === site) {
      if (capabilities.site_id !== site) return
      const enabled: HistorySource[] = []
      if (props.allowSyslog && capabilities.v2_syslog_history_available === true) enabled.push('syslog')
      if (props.allowPing && capabilities.v2_quick_ping_history_available === true) enabled.push('ping')
      if (props.allowHeartbeat && capabilities.v2_heartbeat_history_available === true) enabled.push('heartbeat')
      sources.value = enabled
      pingBatch.value = capabilities.v2_quick_ping_history_batch === true
      source.value = enabled.length === 1 ? (enabled[0] ?? null) : null
    }
  } catch {
    // An older backend, denied scope or failed discovery never enables the view.
  } finally {
    if (capabilityRequest === controller) capabilityRequest = undefined
  }
}
function validPing(item: GroundHistoryRecord, site: string) {
  const d = item.details
  return item.data_type === 'quick_ping' && item.event_type === 'QUICK_PING_SAMPLE'
    && d.source_mode === 'v2_pinned_quick_ping' && d.capture_format === 'process_output_bytes'
    && d.site_alias === site && d.device_state === 'UNKNOWN' && d.device_time === null
    && (item.mr_role === 'PRIMARY' || item.mr_role === 'BACKUP') && item.mr_role === d.address_role
    && typeof d.target === 'string' && d.target.length > 0
    && ((d.ok === true && item.status === 'REPLY' && typeof d.rtt_ms === 'number' && Number.isFinite(d.rtt_ms) && d.rtt_ms >= 0)
      || (d.ok === false && item.status === 'TIMEOUT' && d.rtt_ms === null))
}
function validHeartbeat(item: GroundHistoryRecord, site: string) {
  const d = item.details
  if (item.data_type !== 'heartbeat' || d.source_mode !== 'v2_pinned_heartbeat'
    || d.capture_format !== 'process_output_bytes' || d.site_alias !== site || d.computed_status !== false
    || d.device_state !== 'UNKNOWN' || d.device_time !== null || d.gap_state !== 'UNASSESSED') return false
  if (item.status === 'RAW_ONLY') return item.event_type === 'HEARTBEAT_RAW_ONLY'
    && !item.mr_id && !item.mr_role && d.target === undefined && d.rtt_ms === undefined
  return item.event_type === 'HEARTBEAT_PROBE'
    && (item.mr_role === 'PRIMARY' || item.mr_role === 'BACKUP') && item.mr_role === d.address_role
    && !!item.mr_id && typeof d.target === 'string' && d.target.length > 0
    && (item.status === 'REPLY' && typeof d.rtt_ms === 'number' && Number.isFinite(d.rtt_ms) && d.rtt_ms >= 0
      || item.status === 'TIMEOUT' && d.rtt_ms === null)
}
async function select(kind: HistorySource) {
  const site = props.siteId
  if (!site || !sources.value.includes(kind) || (selected.value && source.value === kind && !error.value)) return
  closeSelection()
  source.value = kind
  const controller = new AbortController()
  historyRequest = controller
  selected.value = true
  pending.value = true
  try {
    const pingOnlyBatch = kind === 'ping' && pingBatch.value
    const batch = pingOnlyBatch || kind === 'heartbeat'
    const options: RequestInit = { signal: controller.signal, cache: 'no-store' }
    const result = await (kind === 'ping'
      ? getGroundPinnedQuickPingHistory(site, options, pingOnlyBatch)
      : kind === 'heartbeat' ? getGroundPinnedHeartbeatHistory(site, options) : getGroundPinnedSyslogHistory(site, options))
    if (historyRequest !== controller || props.siteId !== site) return
    const [first] = result.items
    const invalidBatch = batch && (!first || result.items.length < (pingOnlyBatch ? 2 : 1) || result.total !== result.items.length
      || new Set(result.items.map(item => item.record_id)).size !== result.items.length
      || !Number.isSafeInteger(first.details.sequence)
      || ['site_uuid', 'source_id', 'session_id', 'generation_id'].some(
        field => typeof first.details[field] !== 'string' || !first.details[field])
      || result.items.some((item, index) => item.run_id !== first.run_id
        || (pingOnlyBatch && (item.mr_role !== first.mr_role || item.mr_id !== first.mr_id
          || item.details.target !== first.details.target))
        || item.details.site_uuid !== first.details.site_uuid || item.details.source_id !== first.details.source_id
        || item.details.session_id !== first.details.session_id || item.details.generation_id !== first.details.generation_id
        || item.details.sequence !== Number(first.details.sequence) + index))
    if (invalidBatch || result.items.length > (batch ? 32 : 1) || result.has_more || result.next_cursor
      || result.sources[kind === 'ping' ? 'quick_ping' : kind === 'heartbeat' ? 'heartbeat' : 'syslog_parsed'] !== 'AVAILABLE'
      || result.items.some(item => kind === 'ping' ? !validPing(item, site)
        : kind === 'heartbeat' ? !validHeartbeat(item, site) : item.data_type !== 'syslog_parsed' || item.event_type !== 'SYSLOG_MESSAGE'
          || item.details.source_mode !== 'v2_pinned_syslog'
          || item.details.capture_format !== 'syslog_application_bytes')) {
      throw new Error('Unexpected scoped history response')
    }
    events.value = result.items
  } catch {
    if (historyRequest !== controller || props.siteId !== site) return
    error.value = '无法读取已登记的 V2 证据。未改用旧历史。'
  } finally {
    if (historyRequest === controller) {
      historyRequest = undefined
      pending.value = false
    }
  }
}

watch(() => [props.siteId, props.allowSyslog, props.allowPing, props.allowHeartbeat] as const, ([site]) => discover(site), { immediate: true, flush: 'sync' })
onMounted(() => {
  window.addEventListener(SITE_CONTEXT_CHANGED_EVENT, invalidateSite)
  window.addEventListener(LEGACY_SITE_CONTEXT_CHANGED_EVENT, invalidateSite)
})
onBeforeUnmount(() => {
  window.removeEventListener(SITE_CONTEXT_CHANGED_EVENT, invalidateSite)
  window.removeEventListener(LEGACY_SITE_CONTEXT_CHANGED_EVENT, invalidateSite)
  invalidateSite()
})
</script>

<template>
  <section v-if="sources.length" class="isolated-history" aria-label="V2 隔离历史">
    <div class="isolated-history-heading">
      <h2>V2 {{ source === 'ping' ? '快 Ping ' : source === 'syslog' ? 'Syslog ' : source === 'heartbeat' ? 'Heartbeat ' : '' }}隔离历史</h2>
      <template v-for="kind in sources" :key="kind">
        <button v-if="!selected || source !== kind" type="button"
                :data-test="kind === 'ping' ? 'select-v2-ping' : kind === 'heartbeat' ? 'select-v2-heartbeat' : 'select-v2-syslog'" @click="select(kind)">
          {{ kind === 'ping' ? (pingBatch ? '读快 Ping 批次' : '读快 Ping 证据') : kind === 'heartbeat' ? '读 Heartbeat 证据' : '读 Syslog 证据' }}
        </button>
      </template>
      <button v-if="selected" type="button" @click="closeSelection">关闭 V2 证据</button>
    </div>
    <p v-if="source === 'ping'">仅展示本局点已登记的 fping 进程输出样本；不是 ICMP 帧，也不是设备在线状态。</p>
    <p v-else-if="source === 'syslog'">仅读取本局点已登记的一条应用载荷，不启动采集，不并入旧归档或筛选结果。</p>
    <p v-else-if="source === 'heartbeat'">仅展示已核验的单次探测和原始输出，不推断设备在线、丢包或设备时间。</p>
    <p v-else>请选择一个独立来源；证据不会合并。</p>
    <p v-if="pending" role="status">正在核验已登记的证据</p>
    <div v-else-if="error" class="isolated-history-error">
      <p role="alert">{{ error }}</p>
      <button v-if="source" type="button" data-test="retry-v2-history" @click="select(source)">{{ t('common.retry', '重试') }}</button>
    </div>
    <div v-else-if="events.length">
      <dl v-for="event in events" :key="event.record_id" :data-test="source === 'ping' ? 'pinned-v2-ping-sample' : source === 'heartbeat' ? 'pinned-v2-heartbeat' : 'pinned-v2-syslog-event'">
        <dt>{{ source !== 'syslog' ? '主机读取时间' : '接收时间' }}</dt><dd>{{ event.ts }}</dd>
        <dt>运行标识</dt><dd>{{ event.run_id }}</dd>
        <template v-if="source === 'ping'">
          <dt>MR / 地址角色</dt><dd>{{ event.mr_id }} · {{ event.mr_role }} · {{ event.details.target }}</dd>
          <dt>单次采样</dt><dd>{{ event.status === 'TIMEOUT' ? '超时（RTT 未知）' : event.details.rtt_ms + ' ms' }}</dd>
          <dt>设备状态</dt><dd>未知</dd>
          <dt>观测标识</dt><dd>{{ event.record_id }}</dd>
        </template>
        <template v-else-if="source === 'heartbeat'">
          <template v-if="event.status === 'RAW_ONLY'"><dt>证据</dt><dd>仅原始输出，未生成探测事实</dd></template>
          <template v-else>
            <dt>MR / 地址角色</dt><dd>{{ event.mr_id }} · {{ event.mr_role }} · {{ event.details.target }}</dd>
            <dt>单次探测</dt><dd>{{ event.status === 'TIMEOUT' ? '超时（RTT 未知）' : event.details.rtt_ms + ' ms' }}</dd>
          </template>
          <dt>设备状态</dt><dd>未知</dd>
        </template>
        <template v-else><dt>应用载荷消息</dt><dd class="isolated-history-message">{{ event.summary }}</dd></template>
        <template v-if="typeof event.details.raw_sha256 === 'string'">
          <dt>原始载荷 SHA-256</dt><dd><code>{{ event.details.raw_sha256 }}</code></dd>
        </template>
      </dl>
    </div>
    <p v-else-if="selected" role="status">没有可显示的已登记 V2 证据。</p>
  </section>
</template>

<style scoped>
.isolated-history { border: 1px solid var(--el-border-color); border-radius: .5rem; margin-block: .5rem 1rem; padding: .75rem 1rem; }
.isolated-history-heading { align-items: baseline; display: flex; flex-wrap: wrap; gap: .5rem 1rem; }
.isolated-history h2 { font-size: 1.05rem; margin: 0; }
.isolated-history dl { display: grid; column-gap: 1rem; grid-template-columns: max-content minmax(0, 1fr); row-gap: .25rem; }
.isolated-history dd { margin: 0; overflow-wrap: anywhere; }
.isolated-history-message { white-space: pre-wrap; }
.isolated-history-error { align-items: center; display: flex; flex-wrap: wrap; gap: .5rem 1rem; }
.isolated-history-error p { margin: 0; }
</style>
