<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { getGroundExecutionModes, getGroundPinnedSyslogHistory } from '../../api/groundUnattended'
import type { GroundHistoryRecord } from '../../types/groundUnattended'
import { LEGACY_SITE_CONTEXT_CHANGED_EVENT, SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'

const props = defineProps<{ siteId: string }>()
const available = ref(false)
const selected = ref(false)
const pending = ref(false)
const error = ref('')
const event = ref<GroundHistoryRecord | null>(null)
let capabilityRequest: AbortController | undefined
let historyRequest: AbortController | undefined

function closeSelection() {
  historyRequest?.abort()
  historyRequest = undefined
  selected.value = false
  pending.value = false
  error.value = ''
  event.value = null
}
function invalidateSite() {
  capabilityRequest?.abort()
  capabilityRequest = undefined
  available.value = false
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
      available.value = capabilities.site_id === site && capabilities.v2_syslog_history_available === true
    }
  } catch {
    // An older backend, denied scope or failed discovery never enables the view.
  } finally {
    if (capabilityRequest === controller) capabilityRequest = undefined
  }
}
async function select() {
  const site = props.siteId
  if (!site || !available.value || selected.value) return
  const controller = new AbortController()
  historyRequest = controller
  selected.value = true
  pending.value = true
  try {
    const result = await getGroundPinnedSyslogHistory(site, { signal: controller.signal, cache: 'no-store' })
    if (historyRequest !== controller || props.siteId !== site) return
    const [item] = result.items
    if (result.items.length > 1 || result.has_more || result.next_cursor
      || result.sources.syslog_parsed !== 'AVAILABLE'
      || (item && (item.data_type !== 'syslog_parsed' || item.event_type !== 'SYSLOG_MESSAGE'
        || item.details.source_mode !== 'v2_pinned_syslog'
        || item.details.capture_format !== 'syslog_application_bytes'))) {
      throw new Error('Unexpected scoped history response')
    }
    event.value = item ?? null
  } catch {
    if (historyRequest !== controller || props.siteId !== site) return
    error.value = '无法读取已登记的 V2 Syslog 证据。未改用旧历史。'
  } finally {
    if (historyRequest === controller) {
      historyRequest = undefined
      pending.value = false
    }
  }
}

watch(() => props.siteId, discover, { immediate: true, flush: 'sync' })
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
  <section v-if="available" class="isolated-history" aria-label="V2 Syslog 隔离历史">
    <div class="isolated-history-heading">
      <h2>V2 Syslog 隔离历史</h2>
      <button v-if="!selected" type="button" data-test="select-v2-syslog" @click="select">查看已登记的单条证据</button>
      <button v-else type="button" @click="closeSelection">关闭 V2 证据</button>
    </div>
    <p>仅读取本局点已登记的一条应用载荷，不启动采集，不并入旧归档或筛选结果。</p>
    <p v-if="pending" role="status">正在核验已登记的证据</p>
    <p v-else-if="error" role="alert">{{ error }}</p>
    <dl v-else-if="event" data-test="pinned-v2-syslog-event">
      <dt>接收时间</dt><dd>{{ event.ts }}</dd>
      <dt>运行标识</dt><dd>{{ event.run_id }}</dd>
      <dt>应用载荷消息</dt><dd class="isolated-history-message">{{ event.summary }}</dd>
      <template v-if="typeof event.details.raw_sha256 === 'string'">
        <dt>原始载荷 SHA-256</dt><dd><code>{{ event.details.raw_sha256 }}</code></dd>
      </template>
    </dl>
    <p v-else-if="selected" role="status">没有可显示的已登记 V2 Syslog 证据。</p>
  </section>
</template>

<style scoped>
.isolated-history { border: 1px solid var(--el-border-color); border-radius: .5rem; margin-block: .5rem 1rem; padding: .75rem 1rem; }
.isolated-history-heading { align-items: baseline; display: flex; flex-wrap: wrap; gap: .5rem 1rem; }
.isolated-history h2 { font-size: 1.05rem; margin: 0; }
.isolated-history dl { display: grid; column-gap: 1rem; grid-template-columns: max-content minmax(0, 1fr); row-gap: .25rem; }
.isolated-history dd { margin: 0; overflow-wrap: anywhere; }
.isolated-history-message { white-space: pre-wrap; }
</style>
