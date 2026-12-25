<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { currentAppLocale, t } from '../../i18n/runtime'
import { getIntegerSyslogReadback, type IntegerSyslogReadback } from '../../api/v2IntegerSyslog'

const props = defineProps<{
  siteId: string
  launchId: string
  total: number
  isCurrent: (siteId: string, launchId: string, total: number) => boolean
}>()
const limit = 128
const rows = ref<PreviewRow[]>([])
const loading = ref(false)
const failed = ref(false)
let request: AbortController | undefined

type PreviewRow = { transport: 'TCP' | 'UDP'; source: string; receivedAt: Date; message: string | null }

function parseRow(row: unknown): PreviewRow {
  if (!row || typeof row !== 'object') throw new Error('Invalid Syslog preview row')
  const { transport, source_ip, source_port, received_ns, message } = row as Record<string, unknown>
  const timestamp = typeof received_ns === 'number' || (typeof received_ns === 'string' && /^\d+$/.test(received_ns))
    ? Number(received_ns) : NaN
  // Nanoseconds arrive as a JSON number. Use this value only for display at second precision.
  const receivedAt = new Date(timestamp / 1_000_000)
  if ((transport !== 'TCP' && transport !== 'UDP') || typeof source_ip !== 'string' || !source_ip.trim()
    || typeof source_port !== 'number' || !Number.isInteger(source_port) || source_port < 0 || source_port > 65535
    || timestamp <= 0 || !Number.isFinite(receivedAt.getTime()) || (message !== null && typeof message !== 'string')) {
    throw new Error('Invalid Syslog preview row')
  }
  const host = source_ip.includes(':') ? `[${source_ip}]` : source_ip
  return { transport, source: `${host}:${source_port}`, receivedAt, message }
}

function parsePreview(payload: IntegerSyslogReadback, siteId: string, launchId: string, total: number): PreviewRow[] {
  if (!payload || payload.model !== 'netconsole-v2-integer' || payload.schema_version !== 1
    || String(payload.site_id) !== siteId || payload.launch_id !== launchId
    || !('coverage' in payload) || payload.coverage !== 'LATEST_COMMITTED_PREVIEW'
    || !('total_count' in payload) || payload.total_count !== total
    || payload.count !== Math.min(total, limit) || !Array.isArray(payload.readback) || payload.readback.length !== payload.count
    || !('has_more' in payload) || payload.has_more !== (total > payload.count)) {
    throw new Error('Invalid Syslog preview scope or coverage')
  }
  return payload.readback.map(parseRow)
}

function clearPreview(): void {
  request?.abort()
  request = undefined
  rows.value = []
  failed.value = false
  loading.value = false
}

watch(() => [props.siteId, props.launchId, props.total], clearPreview, { flush: 'sync' })
onBeforeUnmount(clearPreview)

async function loadPreview(): Promise<void> {
  const { siteId, launchId, total } = props
  if (loading.value || !props.isCurrent(siteId, launchId, total)) return
  clearPreview()
  const pending = request = new AbortController()
  loading.value = true
  const isCurrent = () => request === pending && !pending.signal.aborted && props.isCurrent(siteId, launchId, total)
  try {
    const payload = await getIntegerSyslogReadback(siteId, launchId, pending.signal)
    if (isCurrent()) rows.value = parsePreview(payload, siteId, launchId, total)
  } catch {
    if (isCurrent()) failed.value = true
  } finally {
    if (request === pending) {
      request = undefined
      loading.value = false
    }
  }
}

function formatReceivedTime(date: Date): string {
  return date.toLocaleString(currentAppLocale() === 'en_US' ? 'en-US' : 'zh-CN')
}
</script>

<template>
  <div class="syslog-committed-preview" :aria-busy="loading">
    <el-button data-testid="mature-syslog-committed-preview-query" :disabled="loading" :loading="loading" @click="loadPreview">
      {{ t('ground.syslog.preview.read', '读取本次封存预览') }}
    </el-button>
    <p>{{ t('ground.syslog.preview.scope', '仅预览本次运行已封存并提交的最近 128 条消息。完整历史请使用完整历史查询。') }}</p>
    <p v-if="failed" role="alert">{{ t('ground.syslog.preview.failed', '封存预览未能核对，请刷新状态后重试。') }}</p>
    <template v-if="rows.length">
      <p role="status" data-testid="mature-syslog-committed-preview-count">{{ t('ground.syslog.preview.shown', '预览条数 / 本次已提交') }} {{ rows.length }} / {{ total }}</p>
      <div class="preview-scroll">
        <table data-testid="mature-syslog-committed-preview-rows">
          <thead><tr>
            <th scope="col">{{ t('ground.syslog.preview.transport', '协议') }}</th>
            <th scope="col">{{ t('ground.syslog.preview.source', '来源') }}</th>
            <th scope="col">{{ t('ground.syslog.preview.received', '主机接收时间') }}</th>
            <th scope="col">{{ t('ground.syslog.preview.message', '消息') }}</th>
          </tr></thead>
          <tbody><tr v-for="(row, index) in rows" :key="index">
            <td>{{ row.transport }}</td><td>{{ row.source }}</td>
            <td>{{ formatReceivedTime(row.receivedAt) }}</td><td>{{ row.message ?? '—' }}</td>
          </tr></tbody>
        </table>
      </div>
    </template>
  </div>
</template>

<style scoped>
.syslog-committed-preview p { margin: 8px 0; }
.preview-scroll { max-height: 50vh; overflow: auto; }
.preview-scroll table { width: 100%; border-collapse: collapse; }
.preview-scroll th, .preview-scroll td { padding: 8px; border-bottom: 1px solid var(--el-border-color-lighter); text-align: left; vertical-align: top; }
.preview-scroll td:last-child { white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
