<script setup lang="ts">
import { ref } from 'vue'

import {
  getV2CollectionHistory, getV2CollectionHistoryRaw,
  type V2CollectionHistoryItem, type V2CollectionHistoryOperation,
} from '../../api/v2CollectionHistory'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'

const props = defineProps<{
  siteId: IntegerWireId
  launchId: string
  operation: Extract<V2CollectionHistoryOperation, 'FIT_AP_OPTICAL' | 'SWITCH_LLDP' | 'AC_MESH_LINK' | 'AC_FIT_AP_RESOURCES' | 'SWITCH_PORT_INVENTORY'>
  deviceId: IntegerWireId
  addressId: IntegerWireId
}>()

const items = ref<V2CollectionHistoryItem[]>([])
const state = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
const error = ref('')
const replaying = ref<string>()
const rawPreview = ref<{ taskId: string; bytes: number; text: string; truncated: boolean }>()

function scope() {
  return {
    siteId: String(props.siteId), launchId: props.launchId,
    operation: props.operation, deviceId: String(props.deviceId), addressId: String(props.addressId),
  } as const
}

async function load() {
  state.value = 'loading'
  error.value = ''
  rawPreview.value = undefined
  try {
    const page = await getV2CollectionHistory(scope(), { limit: 20 })
    items.value = page.items
    state.value = 'ready'
  } catch (cause) {
    state.value = 'error'
    error.value = cause instanceof Error ? cause.message : '统一采集历史读取失败'
  }
}

async function replay(item: V2CollectionHistoryItem) {
  replaying.value = item.task_id
  error.value = ''
  try {
    const payload = await getV2CollectionHistoryRaw(
      { siteId: String(props.siteId), launchId: props.launchId }, item.task_id,
    )
    const previewBytes = payload.slice(0, 8192)
    rawPreview.value = {
      taskId: item.task_id, bytes: payload.byteLength,
      text: new TextDecoder().decode(previewBytes), truncated: payload.byteLength > previewBytes.byteLength,
    }
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : 'Raw 历史证据读取失败'
  } finally {
    replaying.value = undefined
  }
}
</script>

<template>
  <section class="collection-history" :aria-label="`${operation} 统一采集历史`">
    <h4>统一采集历史</h4>
    <button type="button" :disabled="state === 'loading'" @click="load">
      {{ state === 'loading' ? '读取中…' : '读取 Tasks / History' }}
    </button>
    <p v-if="state === 'error'" role="alert">{{ error }}</p>
    <p v-else-if="state === 'ready' && !items.length" role="status">暂无已索引的历史任务。</p>
    <table v-else-if="items.length">
      <thead><tr><th>Task</th><th>结果</th><th>Facts</th><th>观测时间</th><th>证据</th></tr></thead>
      <tbody>
        <tr v-for="item in items" :key="item.task_id">
          <td>{{ item.task_id }}</td><td>{{ item.outcome }}</td><td>{{ item.fact_count ?? '—' }}</td><td>{{ item.observed_at_ns }}</td>
          <td><button type="button" :disabled="replaying === item.task_id" @click="replay(item)">{{ replaying === item.task_id ? '读取中…' : '回放 Raw' }}</button></td>
        </tr>
      </tbody>
    </table>
    <pre v-if="rawPreview" data-testid="collection-history-raw">Task {{ rawPreview.taskId }} · {{ rawPreview.bytes }} bytes{{ rawPreview.truncated ? ' · 仅显示前 8192 bytes' : '' }}
{{ rawPreview.text }}</pre>
  </section>
</template>

<style scoped>
.collection-history { display: grid; gap: 8px; margin-top: 12px; }
.collection-history h4 { margin: 0; }
.collection-history table { width: 100%; border-collapse: collapse; }
.collection-history th, .collection-history td { padding: 6px; border-bottom: 1px solid var(--el-border-color); text-align: left; }
.collection-history pre { max-height: 220px; overflow: auto; padding: 8px; white-space: pre-wrap; background: var(--el-fill-color-light); }
</style>
