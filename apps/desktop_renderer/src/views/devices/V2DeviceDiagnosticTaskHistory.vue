<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { apiErrorDetail } from '../../api/client'
import { getV2PersistedTaskRawEvidence } from '../../api/v2CollectionHistory'
import { decodeV2HistoryRawText } from '../../api/v2HistoryRawText'
import { readPersistedTaskHistory, taskHistoryStates, type PersistedTaskRow } from '../../api/v2PersistentTaskHistory'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import { downloadBackendResource, getRuntimeConfig } from '../../platform/runtime'

const props = defineProps<{
  siteId: string
  launchId: string
  deviceId: IntegerWireId
  addressId: IntegerWireId
  addressRole: 'PRIMARY' | 'BACKUP'
  address: string
}>()

const rows = ref<PersistedTaskRow[]>([])
const nextCursor = ref<IntegerWireId | null>(null)
const state = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
const error = ref('')
const rawTask = ref('')
const rawPreview = ref<{ taskId: string; text: string }>()
const rawNotice = ref('')
let generation = 0
let request: AbortController | undefined
let rowsScopeKey: string | null = null

function currentScopeKey(): string {
  return [props.siteId, props.launchId, props.deviceId, props.addressId, props.addressRole].join('|')
}

function scopeMatches(): boolean {
  const runtime = getRuntimeConfig().integerPersistentReadOnly
  return runtime?.siteId === props.siteId && runtime.launchId === props.launchId
}

function formatTime(value: IntegerWireId | null): string {
  if (value === null) return '—'
  const millis = Number(BigInt(value) / 1_000_000n)
  return Number.isFinite(millis) ? new Date(millis).toLocaleString() : '—'
}

function statusLabel(row: PersistedTaskRow): string {
  return row.outcome === 'OBSERVED' && row.state === 'COMPLETED' ? '已观测' : taskHistoryStates[row.state]
}

async function load(next = false): Promise<void> {
  const cursor = next ? nextCursor.value : null
  const active = scopeMatches()
  if (active && next && cursor === null) return
  const scopeKey = currentScopeKey()
  request?.abort()
  error.value = ''
  // Keep verified rows and Raw preview when a same-address refresh fails. A
  // changed device/address is a new evidence scope and must not show the old
  // device's history while the replacement query is in flight.
  if (!active || (!next && rowsScopeKey !== scopeKey)) {
    rows.value = []
    nextCursor.value = null
    rawPreview.value = undefined
    rawNotice.value = ''
    rawTask.value = ''
  }
  if (!active) {
    generation++
    request = undefined
    rowsScopeKey = null
    state.value = 'error'
    error.value = '当前站点或启动会话已变更，请重新打开设备诊断。'
    return
  }
  const controller = request = new AbortController()
  const currentGeneration = ++generation
  state.value = 'loading'
  try {
    const page = await readPersistedTaskHistory(
      { siteId: props.siteId, launchId: props.launchId },
      {
        operation: 'DEVICE_DIAGNOSTIC', state: '', cursor, signal: controller.signal,
        target: { deviceId: props.deviceId, addressId: props.addressId, role: props.addressRole },
      },
    )
    if (currentGeneration !== generation || controller.signal.aborted || !scopeMatches()) return
    rows.value = next ? [...rows.value, ...page.items] : page.items
    nextCursor.value = page.next_cursor
    rowsScopeKey = scopeKey
    state.value = 'ready'
  } catch (cause) {
    if (currentGeneration !== generation || controller.signal.aborted || !scopeMatches()) return
    state.value = 'error'
    error.value = apiErrorDetail(cause).message || (cause instanceof Error ? cause.message : '设备诊断 History 读取失败')
  } finally {
    if (request === controller) request = undefined
  }
}

function canReadRaw(row: PersistedTaskRow): boolean {
  return rows.value.includes(row) && scopeMatches() && hasVerifiedReceipt(row)
}

function hasVerifiedReceipt(row: PersistedTaskRow): boolean {
  return typeof row.raw_receipt_sha256 === 'string' && /^[a-f0-9]{64}$/.test(row.raw_receipt_sha256)
}

async function replayRaw(row: PersistedTaskRow): Promise<void> {
  if (state.value === 'loading' || rawTask.value || !canReadRaw(row)) return
  const receipt = row.raw_receipt_sha256!
  const previousPreview = rawPreview.value?.taskId === String(row.task_id) ? rawPreview.value : undefined
  const currentGeneration = ++generation
  const controller = request = new AbortController()
  rawTask.value = String(row.task_id)
  rawPreview.value = undefined
  rawNotice.value = ''
  error.value = ''
  try {
    const bytes = await getV2PersistedTaskRawEvidence(
      { siteId: props.siteId, launchId: props.launchId }, String(row.task_id), String(row.session_id), receipt, controller.signal,
    )
    if (currentGeneration !== generation || controller.signal.aborted || !canReadRaw(row)) return
    const text = decodeV2HistoryRawText(bytes)
    rawPreview.value = {
      taskId: String(row.task_id),
      text: text.slice(0, 8192) + (text.length > 8192 ? '\n仅显示前 8192 字符' : ''),
    }
  } catch (cause) {
    if (currentGeneration === generation && !controller.signal.aborted && scopeMatches()) {
      rawPreview.value = previousPreview
      error.value = cause instanceof Error ? cause.message : 'Raw 历史证据读取失败'
    }
  } finally {
    if (request === controller) { request = undefined; rawTask.value = '' }
  }
}

async function saveRaw(row: PersistedTaskRow): Promise<void> {
  if (state.value === 'loading' || rawTask.value || !canReadRaw(row)) return
  const receipt = row.raw_receipt_sha256!
  const currentGeneration = ++generation
  rawTask.value = String(row.task_id)
  rawNotice.value = ''
  error.value = ''
  try {
    const result = await downloadBackendResource({
      apiPath: `/api/v2/integer/tasks/history/${encodeURIComponent(String(row.task_id))}/raw`,
      query: { site_id: props.siteId, requested_launch_id: props.launchId, session_id: String(row.session_id), receipt_sha256: receipt },
      suggestedName: `netconsole-v2-device-diagnostic-${row.task_id}.raw`,
      filters: [{ name: 'V2 Raw 文件', extensions: ['raw'] }],
    })
    if (currentGeneration !== generation || !scopeMatches()) return
    if (result.status === 'saved') rawNotice.value = 'Raw 已校验并保存'
    else if (result.status === 'failed') error.value = result.error || 'Raw 保存失败，可重试。'
  } catch (cause) {
    if (currentGeneration === generation && scopeMatches()) error.value = cause instanceof Error ? cause.message : 'Raw 保存失败，可重试。'
  } finally {
    if (currentGeneration === generation) rawTask.value = ''
  }
}

watch(() => [props.siteId, props.launchId, props.deviceId, props.addressId, props.addressRole], () => { void load() }, { immediate: true, flush: 'sync' })
onBeforeUnmount(() => { generation++; request?.abort(); request = undefined })
</script>

<template>
  <section class="device-diagnostic-task-history" :aria-label="'设备诊断任务历史 ' + address" data-testid="device-diagnostic-task-history">
    <header>
      <h4>诊断 History · {{ addressRole === 'PRIMARY' ? '主用' : '备用' }} {{ address }}</h4>
      <button type="button" :disabled="state === 'loading' || rawTask !== ''" @click="load()">刷新</button>
    </header>
    <p v-if="state === 'loading'" role="status">读取中</p>
    <p v-else-if="state === 'ready' && !rows.length" role="status">暂无已持久化的诊断任务</p>
    <table v-if="rows.length">
      <thead><tr><th>时间</th><th>状态</th><th>Task</th><th>证据</th></tr></thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.task_id)">
          <td>{{ formatTime(row.completed_at_ns || row.admitted_at_ns) }}</td><td>{{ statusLabel(row) }}</td><td>{{ row.task_id }}</td>
          <td>
            <template v-if="hasVerifiedReceipt(row)">
              <button type="button" :disabled="state === 'loading' || rawTask !== ''" :data-testid="'device-diagnostic-raw-replay-' + row.task_id" @click="replayRaw(row)">回放 Raw</button>
              <button type="button" :disabled="state === 'loading' || rawTask !== ''" :data-testid="'device-diagnostic-raw-save-' + row.task_id" @click="saveRaw(row)">保存 Raw</button>
            </template>
            <span v-else>无已核验收据</span>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-if="rawNotice" role="status">{{ rawNotice }}</p>
    <figure v-if="rawPreview">
      <figcaption>任务 {{ rawPreview.taskId }} · Raw</figcaption>
      <pre data-testid="device-diagnostic-raw-preview">{{ rawPreview.text }}</pre>
    </figure>
    <p v-if="error" role="alert">{{ error }}</p>
    <button v-if="nextCursor" type="button" data-testid="device-diagnostic-history-next" :disabled="state === 'loading' || rawTask !== ''" @click="load(true)">下一页</button>
  </section>
</template>

<style scoped>
.device-diagnostic-task-history { display: grid; gap: 8px; margin-block-start: var(--nc-space-3); min-width: 0; }
.device-diagnostic-task-history header { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.device-diagnostic-task-history h4 { margin: 0; }
.device-diagnostic-task-history table { width: 100%; border-collapse: collapse; }
.device-diagnostic-task-history th, .device-diagnostic-task-history td { padding: 6px; border-bottom: 1px solid var(--el-border-color); text-align: left; }
.device-diagnostic-task-history figure { margin: 0; }
.device-diagnostic-task-history pre { max-height: 220px; overflow: auto; white-space: pre-wrap; }
</style>
