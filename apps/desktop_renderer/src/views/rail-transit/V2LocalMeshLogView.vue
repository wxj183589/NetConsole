<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import {
  analyzeLocalMeshLog, canRetryLocalMeshHistory, inspectLocalMeshLog, localMeshHistory, MAX_LOCAL_MESH_BYTES,
  replayLocalMeshHistory, retryLocalMeshHistory, canStopLocalMeshHistory, stopLocalMeshHistory,
  type LocalMeshAnalysisResult, type LocalMeshHistoryItem, type LocalMeshHistoryPage, type LocalMeshInspection,
} from '../../api/v2LocalMeshLog'
import { downloadBackendResource } from '../../platform/runtime'
import { t } from '../../i18n/runtime'
import { getRuntimeConfig } from '../../platform/runtime'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { V2_MESH_PREVIEW_CHECKPOINT_LIFETIME_MS, type V2MeshPreviewCheckpoint } from '../../../../desktop_electron/src/shared/bridge'

const props = defineProps<{ historyOnly?: boolean }>()
const file = shallowRef<File>()
const expected = ref('')
const result = shallowRef<LocalMeshInspection>()
const error = ref('')
const busy = ref(false)
const searchEnd = shallowRef<LocalMeshInspection>()
const analysis = shallowRef<LocalMeshAnalysisResult>()
const historyPage = shallowRef<LocalMeshHistoryPage>()
const saving = ref(false)
const stopPending = shallowRef<LocalMeshHistoryItem>()
const stopRequest = shallowRef<AbortController>()
let request: AbortController | undefined

type PreviewPosition = Pick<LocalMeshInspection, 'raw_sha256' | 'content_sha256' | 'next_preview_offset'>
const digestPattern = /^[a-f0-9]{64}$/
const checkpoint = shallowRef<V2MeshPreviewCheckpoint>()
let checkpointRevision = 0
const scope = computed(readScope)
const resumeCheckpoint = computed(() => {
  const saved = checkpoint.value
  const selected = file.value
  const requestedDigest = expected.value.trim().toLowerCase()
  if (!result.value && saved && selected && saved.raw_size === selected.size
    && saved.gzip === selected.name.toLowerCase().endsWith('.gz')
    && (!requestedDigest || requestedDigest === saved.raw_sha256)) return saved
})

function checkpointKey(siteId: string) {
  return 'netconsole.mesh-local.preview-checkpoint.' + siteId
}

async function setCheckpoint(siteId: string, value?: V2MeshPreviewCheckpoint) {
  checkpointRevision += 1
  checkpoint.value = value
  try {
    if (value) localStorage.setItem(checkpointKey(siteId), JSON.stringify(value))
    else localStorage.removeItem(checkpointKey(siteId))
  } catch { /* Preview remains usable when local storage is unavailable. */ }
  try { await window.netconsoleDesktop?.saveV2MeshPreviewCheckpoint?.(value ?? null) }
  catch { /* Preview remains usable when desktop persistence is unavailable. */ }
}

function restoreLocalCheckpoint(siteId: string): V2MeshPreviewCheckpoint | undefined {
  try {
    const raw = localStorage.getItem(checkpointKey(siteId))
    if (!raw) return
    const value = JSON.parse(raw) as V2MeshPreviewCheckpoint | null
    if (value?.version === 1 && Number.isSafeInteger(value.expiresAt) && value.expiresAt > Date.now()
      && typeof value.gzip === 'boolean'
      && typeof value.raw_sha256 === 'string' && digestPattern.test(value.raw_sha256)
      && typeof value.content_sha256 === 'string' && digestPattern.test(value.content_sha256)
      && Number.isSafeInteger(value.raw_size) && value.raw_size > 0 && value.raw_size <= MAX_LOCAL_MESH_BYTES
      && Number.isSafeInteger(value.expanded_size) && value.expanded_size <= MAX_LOCAL_MESH_BYTES
      && Number.isSafeInteger(value.next_preview_offset) && value.next_preview_offset >= 0
      && value.next_preview_offset < value.expanded_size) return value
  } catch { /* Discard malformed saved state. */ }
  try { localStorage.removeItem(checkpointKey(siteId)) } catch { /* Local storage is optional. */ }
}

function readScope() {
  const runtime = getRuntimeConfig()
  const binding = runtime.integerPersistentReadOnly
  const site = activeSiteContext.value
  return runtime.hostType === 'electron' && binding && siteContextState.value === 'ready'
    && site?.siteId === binding.siteId && (!props.historyOnly || site.revision === binding.launchId) ? binding : undefined
}

function cancelRead() {
  request?.abort()
  request = undefined
  busy.value = false
}

function resetInspection() {
  cancelRead()
  result.value = undefined
  error.value = ''
  searchEnd.value = undefined
  analysis.value = undefined
}

function selectFile(event: Event) {
  const input = event.target as HTMLInputElement
  const chosen = input.files?.[0]
  input.value = ''
  if (!chosen) return
  resetInspection()
  file.value = chosen
  expected.value = ''
}

async function inspect(previous?: PreviewPosition) {
  const binding = scope.value
  const selected = file.value
  if (!binding || !selected || busy.value || readScope() !== binding) return
  if (previous && previous === checkpoint.value && checkpoint.value.expiresAt <= Date.now()) {
    void setCheckpoint(binding.siteId)
    return
  }
  const searchFrom = previous?.next_preview_offset
  if (previous && searchFrom == null) return
  if (!previous) resetInspection()
  error.value = ''
  const own = request = new AbortController()
  busy.value = true
  const current = () => request === own && !own.signal.aborted && readScope() === binding && file.value === selected
  try {
    const value = previous && searchFrom != null
      ? await inspectLocalMeshLog(binding, selected, previous.raw_sha256, own.signal, searchFrom)
      : await inspectLocalMeshLog(binding, selected, expected.value, own.signal)
    if (!current()) return
    if (previous && previous.content_sha256 !== value.content_sha256) {
      throw Error(t('mesh_local.invalid_result', '返回的文件范围或摘要无效。'))
    }
    if (value.next_preview_offset != null) {
      void setCheckpoint(binding.siteId, {
        version: 1, expiresAt: Date.now() + V2_MESH_PREVIEW_CHECKPOINT_LIFETIME_MS, gzip: selected.name.toLowerCase().endsWith('.gz'),
        raw_size: value.raw_size, expanded_size: value.expanded_size, raw_sha256: value.raw_sha256,
        content_sha256: value.content_sha256, next_preview_offset: value.next_preview_offset,
      })
    } else if (checkpoint.value?.raw_sha256 === value.raw_sha256) {
      void setCheckpoint(binding.siteId)
    }
    if (value.preview_search === 'EOF_WITHOUT_OBSERVATIONS') searchEnd.value = value
    else result.value = value
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : t('mesh_local.failed', '无法读取此原始日志。')
  } finally {
    if (request === own) {
      request = undefined
      busy.value = false
    }
  }
}

async function analyze() {
  const binding = scope.value
  const selected = file.value
  if (!binding || !selected || busy.value || readScope() !== binding) return
  const verified = searchEnd.value ?? result.value
  const suppliedDigest = expected.value.trim().toLowerCase()
  if (verified && suppliedDigest && suppliedDigest !== verified.raw_sha256) {
    error.value = t('mesh_local.preview_digest_conflict', '输入的原始文件 SHA-256 与已核验预览不一致。')
    return
  }
  analysis.value = undefined
  const own = request = new AbortController()
  const current = () => request === own && !own.signal.aborted && readScope() === binding && file.value === selected
  busy.value = true
  error.value = ''
  try {
    const value = await analyzeLocalMeshLog(binding, selected, verified?.raw_sha256 ?? suppliedDigest, own.signal)
    if (!current()) return
    if (verified && value.source.content_sha256 !== verified.content_sha256) {
      throw Error(t('mesh_local.invalid_result', '返回的文件范围或摘要无效。'))
    }
    analysis.value = value
    historyPage.value = undefined
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : 'MESH 分析失败。'
  } finally {
    if (request === own) { request = undefined; busy.value = false }
  }
}

const historyState: Record<LocalMeshHistoryItem['state'], string> = {
  COMPLETED: '分析完成', RAW_ONLY: '已保留原始日志', STAGING_RAW: '正在封存原始日志',
  RAW_READY: '正在分析', CANCELLED: '已取消', UNCONFIRMED: '结果待确认',
}

function historyStatus(item: LocalMeshHistoryItem) {
  if (stopPending.value?.task_id === item.task_id && item.state === 'RAW_READY'
    && (!item.stop_attempt_id || item.stop_attempt_id === stopPending.value?.stop_attempt_id)) return '已请求停止，等待任务退出'
  if (item.failure_code === 'PARSE_FAILED') return '解析失败，已保留原始日志'
  if (item.failure_code === 'REPORT_FAILED') return '报告生成失败，已保留原始日志'
  if (item.state === 'RAW_ONLY' && item.failure_code === 'INTERRUPTED') return '分析中断，已保留原始日志'
  return historyState[item.state]
}

async function stopHistory(item: LocalMeshHistoryItem) {
  const binding = scope.value
  if (!binding || readScope() !== binding || busy.value || saving.value || stopRequest.value || !historyPage.value?.items.includes(item)
    || !canStopLocalMeshHistory(item) || stopPending.value?.stop_attempt_id === item.stop_attempt_id) return
  const own = stopRequest.value = new AbortController()
  error.value = ''
  try {
    await stopLocalMeshHistory(binding, item, own.signal)
    if (!own.signal.aborted && readScope() === binding) stopPending.value = item
  } catch (cause) {
    if (!own.signal.aborted && readScope() === binding) {
      error.value = cause instanceof Error ? cause.message : 'MESH 分析停止请求未确认。'
    }
  } finally {
    if (stopRequest.value === own) stopRequest.value = undefined
  }
}

async function readHistory(selection?: LocalMeshHistoryItem | string, retry = false) {
  const binding = scope.value
  const page = historyPage.value
  if (!binding || busy.value || saving.value || readScope() !== binding) return
  if (retry && (!selection || typeof selection === 'string' || !page?.items.includes(selection)
    || !canRetryLocalMeshHistory(selection))) return
  const own = request = new AbortController()
  const current = () => request === own && !own.signal.aborted && readScope() === binding
  busy.value = true
  error.value = ''
  try {
    if (props.historyOnly || (selection && typeof selection !== 'string')) analysis.value = undefined
    if (selection && typeof selection !== 'string') {
      const value = retry ? await retryLocalMeshHistory(binding, selection, own.signal)
        : await replayLocalMeshHistory(binding, selection, own.signal)
      if (!current()) return
      analysis.value = value
      if (retry && page && historyPage.value === page) {
        historyPage.value = { ...page, items: page.items.map(item => item === selection
          ? { ...item, state: 'COMPLETED', failure_code: null, report_id: value.report_id } : item) }
      }
    } else {
      const value = await localMeshHistory(binding, own.signal, selection)
      if (current()) historyPage.value = value
    }
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : '无法读取 MESH 分析历史。'
  } finally {
    if (request === own) { request = undefined; busy.value = false }
  }
}

async function saveAnalysis() {
  const binding = scope.value
  const value = analysis.value
  if (!binding || !value || saving.value || readScope() !== binding) return
  const current = () => readScope() === binding && analysis.value === value
  const extension = value.report_format
  saving.value = true
  error.value = ''
  try {
    const saved = await downloadBackendResource({
      apiPath: '/api/v2/integer/local-mesh-log/inspect/reports/' + value.report_id,
      query: { site_id: binding.siteId, requested_launch_id: binding.launchId },
      suggestedName: 'mesh-analysis-' + value.report_id + '.' + extension,
      filters: [{ name: extension === 'zip' ? 'ZIP 压缩包' : 'JSON 文件', extensions: [extension] }],
      expectedSizeBytes: value.report_size, expectedSha256: value.report_sha256,
    })
    if (saved.status === 'failed' && current()) error.value = saved.error || '报告保存失败。'
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : '报告保存失败。'
  } finally {
    saving.value = false
  }
}

async function saveRaw(item: LocalMeshHistoryItem) {
  const binding = scope.value
  const page = historyPage.value
  if (!binding || !page?.items.includes(item) || busy.value || saving.value || readScope() !== binding
    || (item.state !== 'COMPLETED' && item.state !== 'RAW_ONLY')) return
  const current = () => readScope() === binding && historyPage.value === page
  const extension = item.input_format === 'gzip' ? 'gz' : 'log'
  saving.value = true
  error.value = ''
  try {
    const saved = await downloadBackendResource({
      apiPath: `/api/v2/integer/local-mesh-log/inspect/history/${item.task_id}/raw`,
      query: { site_id: binding.siteId, requested_launch_id: binding.launchId, session_id: item.session_id,
        origin_launch_id: item.origin_launch_id, raw_sha256: item.raw_sha256 },
      suggestedName: `mesh-log-${item.task_id}.${extension}`,
      filters: [{ name: extension === 'gz' ? 'Gzip 压缩日志' : '日志文件', extensions: [extension] }],
      expectedSizeBytes: item.raw_size, expectedSha256: item.raw_sha256,
    })
    if (saved.status === 'failed' && current()) error.value = saved.error || '原始日志保存失败。'
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : '原始日志保存失败。'
  } finally {
    saving.value = false
  }
}

function scanSummary(scan: LocalMeshInspection['scan']) {
  const counts = [t('mesh_local.scan_complete', '已检查 {count} 个完整采样时间块').replace('{count}', String(scan.complete_clock_blocks))]
  if (scan.invalid_active_snapshots) counts.push(t('mesh_local.scan_invalid_active', '主链 LinkCnt=0，排除 {count} 个快照')
    .replace('{count}', String(scan.invalid_active_snapshots)))
  if (scan.zero_count_rows) counts.push(t('mesh_local.scan_zero_slots', '另有 {count} 条 LinkCnt=0 槽位未计入观测')
    .replace('{count}', String(scan.zero_count_rows)))
  if (scan.oversize_clock_blocks) counts.push(t('mesh_local.scan_oversize', '跳过 {count} 个超过预览上限的采样块')
    .replace('{count}', String(scan.oversize_clock_blocks)))
  return counts.join(' · ')
}

function eventLabel(eventType: string): string {
  if (eventType === 'ACTIVE_SWITCH') return '主链切换'
  if (eventType === 'NO_ACTIVE') return '无主链'
  if (eventType === 'MULTI_ACTIVE') return '多主链'
  return eventType
}

watch(scope, async (binding, _previous, onCleanup) => {
  resetInspection()
  historyPage.value = undefined
  if (props.historyOnly) {
    if (binding) void readHistory()
    return
  }
  file.value = undefined
  expected.value = ''
  checkpoint.value = binding ? restoreLocalCheckpoint(binding.siteId) : undefined
  const load = window.netconsoleDesktop?.loadV2MeshPreviewCheckpoint
  if (!binding || !load) return
  let current = true
  onCleanup(() => { current = false })
  const revision = checkpointRevision
  try {
    const saved = await load()
    if (!current || readScope() !== binding || revision !== checkpointRevision || !saved) return
    if (saved.expiresAt <= Date.now()) {
      if (!checkpoint.value) void setCheckpoint(binding.siteId)
    } else if (!checkpoint.value || saved.expiresAt > checkpoint.value.expiresAt) {
      checkpoint.value = saved
    }
  } catch { /* Preview remains usable without a durable checkpoint. */ }
}, { immediate: true })
watch(scope, () => {
  stopRequest.value?.abort()
  stopRequest.value = undefined
  stopPending.value = undefined
})
onBeforeUnmount(() => {
  stopRequest.value?.abort()
  resetInspection()
})
</script>

<template>
  <section class="local-mesh-log">
    <h1 v-if="!historyOnly">{{ t('mesh_local.title', 'MR 原始 MESH 日志预览') }}</h1>
    <form v-if="!historyOnly" @submit.prevent="inspect()">
      <label>
        {{ t('mesh_local.choose', '选择日志') }}
        <input type="file" accept=".log,.txt,.gz" :disabled="!scope" @change="selectFile">
      </label>
      <span v-if="file">{{ file.name }}</span>
      <label>
        {{ t('mesh_local.optional_digest', '已知原始 SHA-256（可选）') }}
        <input v-model="expected" :disabled="busy || !file" maxlength="64" spellcheck="false" autocomplete="off">
      </label>
      <div class="actions">
        <button type="submit" :disabled="busy || !file || !scope">{{ t('mesh_local.inspect', '读取并解析预览') }}</button>
        <button v-if="resumeCheckpoint" type="button" data-testid="resume-mesh-preview" :disabled="busy"
          @click="inspect(resumeCheckpoint)">{{ t('mesh_local.resume_preview', '从上次位置继续查找') }}</button>
        <button v-if="busy" type="button" @click="cancelRead">{{ t('mesh_local.cancel', '取消读取') }}</button>
      </div>
    </form>
    <p v-if="busy" role="status">{{ historyOnly ? '正在读取 MESH 分析任务…' : t('mesh_local.reading', '正在读取日志并计算摘要…') }}</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <div class="actions">
      <button v-if="!historyOnly" type="button" data-testid="mesh-full-analysis-button" :disabled="busy || !file || !scope" @click="analyze">完整分析</button>
      <button type="button" data-testid="mesh-analysis-history" :disabled="busy || saving || !scope" @click="readHistory()">{{ historyOnly ? '刷新分析任务' : '分析历史' }}</button>
    </div>
    <section v-if="analysis" aria-label="完整 MESH 分析" data-testid="mesh-full-analysis">
      <h2>完整分析</h2>
      <p v-if="analysis.task_id">任务 {{ analysis.task_id }} · 会话 {{ analysis.session_id }} · {{ analysis.source.name }}</p>
      <p>记录 {{ analysis.record_count }} · 事件 {{ analysis.event_count }} · 解析问题 {{ analysis.issue_count }}</p>
      <p>原始 SHA-256 {{ analysis.source.raw_sha256 }}</p>
      <pre>{{ JSON.stringify(analysis.summary, null, 2) }}</pre>
      <button type="button" :disabled="saving" @click="saveAnalysis">保存 {{ analysis.report_format.toUpperCase() }} 报告</button>
    </section>
    <section v-if="historyPage" aria-label="MESH 分析历史">
      <p v-if="!historyPage.available">当前局点的持久分析历史不可用。</p>
      <p v-else-if="!historyPage.items.length">当前局点尚无分析历史。</p>
      <div v-else class="mesh-table"><table>
        <thead><tr><th>原始日志</th><th>任务</th><th>会话</th><th>状态</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="item in historyPage.items" :key="item.task_id">
            <td>{{ item.source_name }}</td><td>{{ item.task_id }}</td><td>{{ item.session_id }}</td><td>{{ historyStatus(item) }}</td>
            <td>
              <button v-if="item.state === 'COMPLETED'" type="button" :disabled="busy || saving"
                @click="readHistory(item)">回放分析</button>
              <button v-if="canRetryLocalMeshHistory(item)" type="button" :disabled="busy || saving"
                @click="readHistory(item, true)">使用已封存日志重新分析</button>
              <button v-if="canStopLocalMeshHistory(item)" type="button"
                :disabled="busy || saving || !!stopRequest || stopPending?.stop_attempt_id === item.stop_attempt_id"
                @click="stopHistory(item)">停止此任务</button>
              <button v-if="item.state === 'COMPLETED' || item.state === 'RAW_ONLY'" type="button" :disabled="busy || saving"
                @click="saveRaw(item)">保存原始日志</button>
            </td>
          </tr>
        </tbody>
      </table></div>
      <button v-if="historyPage.next_before_task" type="button" :disabled="busy || saving"
        @click="readHistory(historyPage.next_before_task)">更早记录</button>
    </section>
    <template v-if="result">
      <details>
        <summary>{{ result.preview_search === 'FOUND'
          ? t('mesh_local.continuation_digest_match', '文件摘要与上一次预览一致')
          : result.verification === 'MATCHED_EXPECTED_RAW_SHA256'
            ? t('mesh_local.digest_match', '原始文件 SHA-256 与提供值一致')
            : t('mesh_local.digest_computed', '已计算文件摘要') }}</summary>
        <dl>
          <dt>{{ t('mesh_local.raw_digest', '原始文件 SHA-256') }}</dt><dd>{{ result.raw_sha256 }}</dd>
          <dt>{{ t('mesh_local.content_digest', '解压内容 SHA-256') }}</dt><dd>{{ result.content_sha256 }}</dd>
        </dl>
      </details>
      <h2>{{ t('mesh_local.raw_preview', '原文预览') }}</h2>
      <p v-if="result.preview_truncated || result.preview_search === 'FOUND'">
        {{ t('mesh_local.truncated', '每段最多显示 64 KiB 的原文，摘要覆盖整个文件。') }}
      </p>
      <pre>{{ result.preview }}</pre>
      <h2>{{ t('mesh_local.observations', '预览内的链路观测') }}</h2>
      <p v-if="result.preview_first_log_time">
        {{ result.preview_first_log_time }} — {{ result.preview_last_log_time }}
        {{ t('mesh_local.clock_unknown_zone', '（日志原时钟，时区未知）') }}
      </p>
      <p v-else>{{ t('mesh_local.clock_missing', '预览内未找到日志时间。') }}</p>
      <p>{{ scanSummary(result.scan) }}</p>
      <p v-if="result.preview_observation_count || result.preview_issue_count">
        {{ t('mesh_local.observation_count', '观测') }} {{ result.preview_observation_count }} ·
        {{ t('mesh_local.issue_count', '解析提示') }} {{ result.preview_issue_count }}
      </p>
      <section v-if="result.preview_events.length" aria-label="预览范围内的主链事件" data-testid="mesh-preview-events">
        <h2>预览范围内的主链事件</h2>
        <p>仅依据当前已检查的完整采样块。截断文件的后续内容不会计入。</p>
        <div class="mesh-table">
          <table>
            <thead><tr><th>Radio</th><th>事件</th><th>原采样时间</th><th>新采样时间</th><th>原 Peer</th><th>新 Peer</th><th>原文行</th></tr></thead>
            <tbody><tr v-for="(event, index) in result.preview_events" :key="index">
              <td>{{ event.radio }}</td><td>{{ eventLabel(event.event_type) }}</td><td>{{ event.previous_sample_time || '—' }}</td>
              <td>{{ event.current_sample_time || '—' }}</td><td>{{ event.from_peer_mac || '—' }}</td>
              <td>{{ event.to_peer_mac || '—' }}</td><td>{{ event.source_line_number }}</td>
            </tr></tbody>
          </table>
        </div>
      </section>
      <p v-if="!result.observations.length">{{ result.scan.complete_clock_blocks === 0
        ? t('mesh_local.no_complete_block', '本次未能检查完整采样时间块，无法判断是否有有效链路。')
        : t('mesh_local.no_observations', '已检查的采样块中没有可用的链路记录。') }}</p>
      <p v-else-if="result.preview_observation_count > result.observations.length">{{ t('mesh_local.row_limit', '显示前 100 条观测。') }}</p>
      <div v-if="result.observations.length" class="mesh-table">
        <table>
          <thead><tr>
            <th>{{ t('mesh_local.line', '原文行') }}</th><th>{{ t('mesh_local.sample_time', '采样时间') }}</th>
            <th>Radio</th><th>Peer MAC</th><th>{{ t('mesh_local.link_state', '上报链路状态') }}</th>
            <th>{{ t('mesh_local.local_rssi', '本端 RSSI') }}</th><th>{{ t('mesh_local.peer_rssi', '对端 RSSI') }}</th>
          </tr></thead>
          <tbody><tr v-for="row in result.observations" :key="row.line">
            <td>{{ row.line }}</td><td>{{ row.sample_time }}</td><td>{{ row.radio }}</td><td>{{ row.peer_mac }}</td>
            <td>{{ row.reported_link_state }}</td><td>{{ row.local_rssi ?? '—' }}</td><td>{{ row.peer_rssi ?? '—' }}</td>
          </tr></tbody>
        </table>
      </div>
      <button v-if="!searchEnd && result.next_preview_offset != null" type="button" :disabled="busy"
        @click="inspect(result)">{{ t('mesh_local.search_next', '查找后续观测') }}</button>
      <p v-else-if="!searchEnd && result.preview_search === 'FOUND'">{{ t('mesh_local.preview_eof', '此预览已到文件末尾。') }}</p>
    </template>
    <p v-if="searchEnd" role="status">{{ t('mesh_local.search_eof', '查找已到文件末尾，未找到后续有效链路观测。') }} {{ scanSummary(searchEnd.scan) }}</p>
  </section>
</template>

<style scoped>
.local-mesh-log { padding: 16px; min-width: 0; }
form, label { display: grid; gap: 8px; }
form { justify-items: start; margin-bottom: 16px; }
.actions { display: flex; gap: 8px; }
pre { max-height: 24rem; overflow: auto; padding: 12px; background: var(--nc-surface-muted, var(--el-fill-color-light)); }
dd { margin-inline-start: 0; overflow-wrap: anywhere; }
.mesh-table { overflow-x: auto; }
th, td { padding: 6px 12px; text-align: left; white-space: nowrap; }
</style>
