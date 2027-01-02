<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { decodeV2HistoryRawText } from '../../api/v2HistoryRawText'
import {
  deviceSoftwareVersionRawRequest, getDeviceSoftwareVersionHistory, replayDeviceSoftwareVersionRaw,
  type DeviceSoftwareVersionFact,
} from '../../api/v2DeviceSoftwareVersion'
import { downloadBackendResource } from '../../platform/runtime'

const props = defineProps<{ siteId: string; launchId: string; deviceId: string; addressId: string }>()
const items = ref<DeviceSoftwareVersionFact[]>([])
const nextCursor = ref<{ observed_at_ns: string; task_id: string } | null>(null)
const state = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
const error = ref('')
const rawTask = ref('')
const rawPreview = ref('')
const rawPreviewTask = ref('')
const rawNotice = ref('')
let request: AbortController | undefined
let generation = 0
let displayedScope = ''

function scopeKey(): string {
  return [props.siteId, props.launchId, props.deviceId, props.addressId].join(':')
}

function formatTime(value: string): string {
  const millis = Number(BigInt(value) / 1_000_000n)
  return Number.isFinite(millis) ? new Date(millis).toLocaleString() : '—'
}

async function load(next = false): Promise<void> {
  const cursor = next ? nextCursor.value : null
  if (next && !cursor) return
  const requestedScope = scopeKey()
  const previousItems = items.value
  const previousCursor = nextCursor.value
  const previousRawPreview = rawPreview.value
  const previousRawPreviewTask = rawPreviewTask.value
  const previousRawNotice = rawNotice.value
  request?.abort()
  const current = ++generation
  const controller = request = new AbortController()
  state.value = 'loading'
  error.value = ''
  if (!next) {
    items.value = []
    nextCursor.value = null
    rawPreview.value = ''
    rawPreviewTask.value = ''
    rawNotice.value = ''
    rawTask.value = ''
  }
  try {
    const page = await getDeviceSoftwareVersionHistory(props.siteId, props.launchId, props.deviceId, props.addressId, {
      ...(cursor ? { after: cursor } : {}), limit: 20, signal: controller.signal,
    })
    if (current !== generation || controller.signal.aborted) return
    items.value = next ? [...items.value, ...page.items] : page.items
    nextCursor.value = page.next_cursor
    displayedScope = requestedScope
    state.value = 'ready'
  } catch (cause) {
    if (current !== generation || controller.signal.aborted) return
    if (!next && displayedScope === requestedScope) {
      items.value = previousItems
      nextCursor.value = previousCursor
      rawPreview.value = previousRawPreview
      rawPreviewTask.value = previousRawPreviewTask
      rawNotice.value = previousRawNotice
    }
    state.value = 'error'
    error.value = cause instanceof Error ? cause.message : '设备软件版本 History 读取失败'
  } finally {
    if (request === controller) request = undefined
  }
}

async function replayRaw(item: DeviceSoftwareVersionFact): Promise<void> {
  if (state.value === 'loading' || rawTask.value || !items.value.includes(item)) return
  const previousPreview = rawPreview.value
  const previousPreviewTask = rawPreviewTask.value
  request?.abort()
  const current = ++generation
  const controller = request = new AbortController()
  rawTask.value = item.task_id
  rawPreview.value = ''
  rawPreviewTask.value = ''
  rawNotice.value = ''
  error.value = ''
  try {
    const bytes = await replayDeviceSoftwareVersionRaw(
      { siteId: props.siteId, launchId: props.launchId }, item, controller.signal,
    )
    if (current !== generation || controller.signal.aborted) return
    const text = decodeV2HistoryRawText(bytes)
    rawPreview.value = text.slice(0, 8192) + (text.length > 8192 ? '\n仅显示前 8192 字符' : '')
    rawPreviewTask.value = item.task_id
  } catch (cause) {
    if (current === generation && !controller.signal.aborted) {
      if (previousPreviewTask === item.task_id) {
        rawPreview.value = previousPreview
        rawPreviewTask.value = previousPreviewTask
      }
      error.value = cause instanceof Error ? cause.message : 'Raw 历史证据读取失败'
    }
  } finally {
    if (request === controller) { request = undefined; rawTask.value = '' }
  }
}

async function saveRaw(item: DeviceSoftwareVersionFact): Promise<void> {
  if (state.value === 'loading' || rawTask.value || !items.value.includes(item)) return
  const current = ++generation
  rawTask.value = item.task_id
  rawNotice.value = ''
  error.value = ''
  try {
    const result = await downloadBackendResource({
      ...deviceSoftwareVersionRawRequest({ siteId: props.siteId, launchId: props.launchId }, item),
      suggestedName: 'netconsole-v2-device-version-' + item.task_id + '.raw',
      filters: [{ name: 'V2 Raw 文件', extensions: ['raw'] }],
    })
    if (current === generation && result.status === 'saved') rawNotice.value = 'Raw 已保存'
    else if (current === generation && result.status === 'failed') error.value = result.error || 'Raw 保存失败，可重试。'
  } catch (cause) {
    if (current === generation) error.value = cause instanceof Error ? cause.message : 'Raw 保存失败，可重试。'
  } finally {
    if (current === generation) rawTask.value = ''
  }
}

watch(() => [props.siteId, props.launchId, props.deviceId, props.addressId], () => { void load() }, { immediate: true, flush: 'sync' })
onBeforeUnmount(() => { generation++; request?.abort(); request = undefined })
</script>

<template>
  <section class="device-software-version-history" aria-label="设备软件版本历史" data-testid="device-software-version-history">
    <header>
      <h4>软件版本 History</h4>
      <button type="button" :disabled="state === 'loading'" @click="load()">刷新</button>
    </header>
    <p v-if="state === 'loading'" role="status">读取中</p>
    <p v-else-if="state === 'ready' && !items.length" role="status">暂无已核验的软件版本事实</p>
    <table v-if="items.length">
      <thead><tr><th>观测时间</th><th>版本</th><th>主/备</th><th>Task</th><th>证据</th></tr></thead>
      <tbody>
        <tr v-for="item in items" :key="item.task_id">
          <td>{{ formatTime(item.observed_at_ns) }}</td>
          <td>{{ item.software_version }}</td>
          <td>{{ item.role === 'PRIMARY' ? '主用' : '备用' }}</td>
          <td>{{ item.task_id }}</td>
          <td><code>{{ item.evidence }}</code>
            <template v-if="item.raw_receipt_sha256">
              <button type="button" :disabled="state === 'loading' || rawTask !== ''" :data-testid="'software-version-raw-replay-' + item.task_id"
                @click="replayRaw(item)">回放 Raw</button>
              <button type="button" :disabled="state === 'loading' || rawTask !== ''" :data-testid="'software-version-raw-save-' + item.task_id"
                @click="saveRaw(item)">保存 Raw</button>
            </template>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-if="rawNotice" role="status">{{ rawNotice }}</p>
    <pre v-if="rawPreview" data-testid="device-software-version-raw-preview">{{ rawPreview }}</pre>
    <p v-if="error" role="alert">{{ error }}</p>
    <button v-if="nextCursor" type="button" data-testid="device-software-version-history-next"
      :disabled="state === 'loading' || rawTask !== ''" @click="load(true)">下一页</button>
  </section>
</template>

<style scoped>
.device-software-version-history { display: grid; gap: 8px; margin-block-start: var(--nc-space-3); min-width: 0; }
.device-software-version-history header { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.device-software-version-history h4 { margin: 0; }
.device-software-version-history table { width: 100%; border-collapse: collapse; }
.device-software-version-history th, .device-software-version-history td { padding: 6px; border-bottom: 1px solid var(--el-border-color); text-align: left; }
.device-software-version-history code { overflow-wrap: anywhere; }
.device-software-version-history pre { max-height: 220px; overflow: auto; white-space: pre-wrap; }
</style>
