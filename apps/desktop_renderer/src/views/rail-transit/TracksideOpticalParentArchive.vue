<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { getV2PersistedTaskRawEvidence } from '../../api/v2CollectionHistory'
import { decodeV2HistoryRawText } from '../../api/v2HistoryRawText'
import {
  getOpticalParentStatus, listOpticalParentArchive, type OpticalParentArchiveEntry,
  type OpticalParentItem, type OpticalParentStatus,
} from '../../api/v2OpticalParent'
import type { TracksideApBusinessScope } from '../../api/v2TracksideApScope'
import { formatBusinessDateTime } from '../../utils/dateTime'

const props = defineProps<{ scope: TracksideApBusinessScope }>()
const expanded = ref(false)
const entries = ref<OpticalParentArchiveEntry[]>()
const next = ref<string | null>(null)
const selected = ref<OpticalParentStatus>()
const childOffset = ref(0)
const childPageSize = 30
const visibleChildren = computed(() => selected.value?.items.slice(childOffset.value, childOffset.value + childPageSize) ?? [])
const loading = ref(false)
const error = ref('')
const raw = ref<{ taskId: string; sessionId: string; text: string; truncated: boolean }>()
let pending: AbortController | undefined

const parentLabels = { completed: '已完成', partial: '部分完成', failed: '失败', cancelled: '已停止' }
const kindLabels = { FIT_AP_OPTICAL: 'AP 光衰', AC_RESOURCES: 'AC 资源', SWITCH_PORT_INVENTORY: '交换机端口', SWITCH_LLDP: '交换机 LLDP' }
const childLabels = { observed: '事实已发布', raw_only: '仅保存原始回显', failed: '失败', cancelled: '已停止' }
const roleLabel = (role: 'PRIMARY' | 'BACKUP') => role === 'PRIMARY' ? '主用' : '备用'
const created = (value: string) => formatBusinessDateTime(new Date(Number(BigInt(value) / 1_000_000n)))

function close() {
  pending?.abort()
  pending = undefined
  expanded.value = false
  entries.value = undefined
  next.value = null
  selected.value = raw.value = undefined
  loading.value = false
  error.value = ''
}
watch(() => [props.scope.siteId, props.scope.launchId], close, { flush: 'sync' })
onBeforeUnmount(close)

async function request(action: (scope: TracksideApBusinessScope, signal: AbortSignal) => Promise<void>, message: string) {
  if (loading.value) return
  const controller = pending = new AbortController()
  loading.value = true
  error.value = ''
  try {
    await action(props.scope, controller.signal)
  } catch {
    if (!controller.signal.aborted) error.value = message
  } finally {
    if (pending === controller) {
      pending = undefined
      loading.value = false
    }
  }
}

function load(before: string | null) {
  return request(async (scope, signal) => {
    const page = await listOpticalParentArchive(scope, before, signal)
    signal.throwIfAborted()
    entries.value = page.items
    next.value = page.next_cursor
    selected.value = raw.value = undefined
  }, '批次归档读取失败。')
}

function toggle() {
  if (expanded.value) { close(); return }
  expanded.value = true
  void load(null)
}

function open(entry: OpticalParentArchiveEntry) {
  selected.value = raw.value = undefined
  return request(async (scope, signal) => {
    const result = await getOpticalParentStatus(scope, entry.parent_task_id, signal)
    signal.throwIfAborted()
    if (result.status !== entry.status || result.items.some(item => !Object.hasOwn(childLabels, item.state))) {
      throw new Error('批次归档证据不一致')
    }
    childOffset.value = 0
    selected.value = result
  }, '所选批次的子任务证据无法核对。')
}

function readRaw(item: OpticalParentItem) {
  if (item.task_id === null || item.session_id === null || item.raw_receipt_sha256 === null) return
  const taskId = String(item.task_id), sessionId = String(item.session_id), receipt = item.raw_receipt_sha256
  raw.value = undefined
  return request(async (scope, signal) => {
    const bytes = await getV2PersistedTaskRawEvidence({ siteId: String(scope.siteId), launchId: scope.launchId }, taskId, sessionId, receipt, signal)
    signal.throwIfAborted()
    raw.value = { taskId, sessionId, text: decodeV2HistoryRawText(bytes.subarray(0, 8192)), truncated: bytes.length > 8192 }
  }, '所选子任务的原始回显无法核对。')
}
</script>

<template>
  <section class="content-card" aria-label="轨旁光衰批次归档">
    <el-button :aria-expanded="expanded" @click="toggle">{{ expanded ? '收起批次归档' : '查看批次归档' }}</el-button>
    <template v-if="expanded">
      <p v-if="loading" role="status">正在读取批次证据…</p>
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-if="entries?.length === 0">当前局点暂无已结束的轨旁光衰批次。</p>
      <table v-if="entries?.length">
        <thead><tr><th>批次 Task</th><th>创建时间</th><th>地址角色</th><th>结果</th></tr></thead>
        <tbody>
          <tr v-for="entry in entries" :key="entry.parent_task_id">
            <td><el-button link :disabled="loading" :aria-pressed="String(selected?.parent_task_id) === entry.parent_task_id"
              @click="open(entry)">{{ entry.parent_task_id }}</el-button></td>
            <td>{{ created(entry.created_at_ns) }}</td><td>{{ roleLabel(entry.role) }}</td><td>{{ parentLabels[entry.status] }}</td>
          </tr>
        </tbody>
      </table>
      <el-button v-if="entries || error" :disabled="loading" @click="load(null)">读取最新归档</el-button>
      <el-button v-if="next !== null" :disabled="loading" @click="load(next)">下一页批次</el-button>
      <section v-if="selected" aria-label="归档批次子任务">
        <h4>批次 Task {{ selected.parent_task_id }}</h4>
        <table>
          <thead><tr><th>采集项</th><th>设备</th><th>采集地址 / ID</th><th>结果</th><th>Task / Session</th><th>Facts</th><th>原始证据</th></tr></thead>
          <tbody>
            <tr v-for="item in visibleChildren" :key="[item.kind, item.scope_target_id, item.address_id].join(':')">
            <td>{{ kindLabels[item.kind] }}</td><td>{{ item.target_id }}<template v-if="item.kind === 'FIT_AP_OPTICAL'"> / AC {{ item.ac_id }}</template></td>
              <td>{{ item.address || roleLabel(item.role) }} / {{ item.address_id }}</td>
              <td>{{ childLabels[item.state as keyof typeof childLabels] }}</td>
              <td>{{ item.task_id ?? '—' }} / {{ item.session_id ?? '—' }}</td><td>{{ item.fact_count ?? '—' }}</td>
              <td><el-button v-if="item.task_id && item.session_id && item.raw_receipt_sha256" link :disabled="loading"
                @click="readRaw(item)">回放 Raw</el-button><template v-else>—</template></td>
            </tr>
          </tbody>
        </table>
        <el-button v-if="childOffset > 0" :disabled="loading" @click="childOffset -= childPageSize; raw = undefined">上一页子任务</el-button>
        <el-button v-if="childOffset + childPageSize < selected.items.length" :disabled="loading"
          @click="childOffset += childPageSize; raw = undefined">下一页子任务</el-button>
        <section v-if="raw" aria-label="归档子任务原始回显">
          <p>Task {{ raw.taskId }} · Session {{ raw.sessionId }} 原始回显<span v-if="raw.truncated">（前 8192 字节）</span></p>
          <pre>{{ raw.text }}</pre>
        </section>
      </section>
    </template>
  </section>
</template>

<style scoped>
table { width: 100%; text-align: left; }
th, td { padding: 4px 8px; overflow-wrap: anywhere; }
pre { max-height: 240px; overflow: auto; white-space: pre-wrap; }
</style>
