<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { inspectLocalMeshLog, type LocalMeshInspection } from '../../api/v2LocalMeshLog'
import { t } from '../../i18n/runtime'
import { getRuntimeConfig } from '../../platform/runtime'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'

const file = shallowRef<File>()
const expected = ref('')
const result = shallowRef<LocalMeshInspection>()
const error = ref('')
const busy = ref(false)
const searchExhausted = ref(false)
let request: AbortController | undefined

const scope = computed(() => {
  const runtime = getRuntimeConfig()
  const binding = runtime.integerPersistentReadOnly
  return runtime.hostType === 'electron' && binding && siteContextState.value === 'ready'
    && activeSiteContext.value?.siteId === binding.siteId ? binding : undefined
})

function cancelRead() {
  request?.abort()
  request = undefined
  busy.value = false
}

function resetInspection() {
  cancelRead()
  result.value = undefined
  error.value = ''
  searchExhausted.value = false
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

async function inspect(previous?: LocalMeshInspection) {
  const binding = scope.value
  const selected = file.value
  if (!binding || !selected || busy.value) return
  const searchFrom = previous?.next_preview_offset
  if (previous && searchFrom == null) return
  if (!previous) resetInspection()
  error.value = ''
  const own = request = new AbortController()
  busy.value = true
  const current = () => request === own && !own.signal.aborted && scope.value === binding && file.value === selected
  try {
    const value = previous && searchFrom != null
      ? await inspectLocalMeshLog(binding, selected, previous.raw_sha256, own.signal, searchFrom)
      : await inspectLocalMeshLog(binding, selected, expected.value, own.signal)
    if (!current()) return
    if (previous && previous.content_sha256 !== value.content_sha256) {
      throw Error(t('mesh_local.invalid_result', '返回的文件范围或摘要无效。'))
    }
    if (value.preview_search === 'EOF_WITHOUT_OBSERVATIONS') searchExhausted.value = true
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

watch(scope, () => {
  resetInspection()
  file.value = undefined
  expected.value = ''
})
onBeforeUnmount(resetInspection)
</script>

<template>
  <section class="local-mesh-log">
    <h1>{{ t('mesh_local.title', 'MR 原始 MESH 日志预览') }}</h1>
    <p>{{ t('mesh_local.scope', '读取一个本机日志。预览和观测仅使用日志原文，不写入历史，也不生成切换事件。') }}</p>
    <form @submit.prevent="inspect()">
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
        <button v-if="busy" type="button" @click="cancelRead">{{ t('mesh_local.cancel', '取消读取') }}</button>
      </div>
    </form>
    <p v-if="busy" role="status">{{ t('mesh_local.reading', '正在读取日志并计算摘要…') }}</p>
    <p v-if="error" role="alert">{{ error }}</p>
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
      <p v-if="result.preview_observation_count || result.preview_issue_count">
        {{ t('mesh_local.observation_count', '观测') }} {{ result.preview_observation_count }} ·
        {{ t('mesh_local.issue_count', '解析提示') }} {{ result.preview_issue_count }}
      </p>
      <p v-if="!result.observations.length">{{ t('mesh_local.no_observations', '当前预览内未识别到完整链路观测。') }}</p>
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
      <button v-if="!searchExhausted && result.next_preview_offset != null" type="button" :disabled="busy"
        @click="inspect(result)">{{ t('mesh_local.search_next', '查找后续观测') }}</button>
      <p v-else-if="searchExhausted" role="status">{{ t('mesh_local.search_eof', '已查到文件末尾，未找到后续完整链路观测。') }}</p>
      <p v-else-if="result.preview_search === 'FOUND'">{{ t('mesh_local.preview_eof', '此预览已到文件末尾。') }}</p>
    </template>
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
