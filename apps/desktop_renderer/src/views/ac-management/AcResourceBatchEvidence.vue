<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { AcResourceBatchItem } from '../../api/v2AcResourceBatch'
import { getV2CollectionHistory, getV2CollectionHistoryRawEvidence, getV2CollectionTaskStatus, type V2CollectionTaskStatus } from '../../api/v2CollectionHistory'
import { acResourceBatchEvidenceLabel as label, acResourceBatchReasonLabel } from '../../i18n/acResourceBatchEvidence'

const props = defineProps<{ siteId: string; launchId: string; batchId: string; item: AcResourceBatchItem; stateLabel: string }>()
defineEmits<{ close: [] }>()

const previewLimit = 8192
const task = ref<V2CollectionTaskStatus>()
const commands = ref<Array<{ command: string; text: string; truncated: boolean }>>([])
const selectedCommand = ref('')
const preview = computed(() => commands.value.find(row => row.command === selectedCommand.value))
const loading = ref(false)
const error = ref<'taskUnavailable' | 'taskMismatch' | 'rawUnavailable'>()
const rawResult = computed(() => {
  const item = props.item
  if (!item.task_id || !item.session_id || !item.raw_receipt_sha256) return
  if (item.state === 'observed') return { state: 'COMPLETED', outcome: 'OBSERVED' }
  if (item.state === 'raw_only') return { state: 'RAW_ONLY', outcome: 'RAW_ONLY' }
  if (item.state === 'failed' && item.fact_count === null) return { state: 'FAILED', outcome: 'FAILED' }
})
const evidenceKey = computed(() => {
  const item = props.item
  return JSON.stringify([props.siteId, props.launchId, props.batchId, item.ac_id, item.address_id, item.role, item.address,
    item.task_id, item.session_id, item.state, item.fact_count, item.raw_receipt_sha256])
})

watch(evidenceKey, async (key, _previous, onCleanup) => {
  const request = new AbortController()
  onCleanup(() => request.abort())
  const stillCurrent = () => !request.signal.aborted && key === evidenceKey.value
  const scope = { siteId: props.siteId, launchId: props.launchId }
  const item = props.item
  const expectedRaw = rawResult.value
  task.value = undefined
  commands.value = []
  selectedCommand.value = ''
  error.value = undefined
  loading.value = !!item.task_id && !!item.session_id
  if (!item.task_id || !item.session_id) return
  try {
    const status = await getV2CollectionTaskStatus(scope, String(item.task_id), request.signal)
    if (!stillCurrent()) return
    if (!status || String(status.site_id) !== scope.siteId || status.launch_id !== scope.launchId
      || String(status.task_id) !== String(item.task_id) || String(status.session_id) !== String(item.session_id)
      || status.operation !== 'AC_FIT_AP_RESOURCES'
      || (expectedRaw && (status.fact_count !== item.fact_count
        || status.state !== expectedRaw.state || status.outcome !== expectedRaw.outcome))) {
      error.value = 'taskMismatch'
      return
    }
    task.value = status
    if (!expectedRaw || !item.raw_receipt_sha256) return
    const history = await getV2CollectionHistory({
      siteId: scope.siteId, launchId: scope.launchId, operation: 'AC_FIT_AP_RESOURCES',
      deviceId: String(item.ac_id), addressId: String(item.address_id), collectionId: String(item.session_id), role: item.role,
      taskId: String(item.task_id),
    }, { limit: 20, signal: request.signal })
    if (!stillCurrent()) return
    const exact = history.evidence === 'COMMITTED_RAW_AND_CURRENT_INDEX'
      && String(history.site_id) === scope.siteId && history.launch_id === scope.launchId
      && history.operation === 'AC_FIT_AP_RESOURCES' && String(history.device_id) === String(item.ac_id)
      && String(history.address_id) === String(item.address_id)
      && history.items.some(row => row.site_id === scope.siteId && row.operation === 'AC_FIT_AP_RESOURCES'
        && String(row.task_id) === String(item.task_id)
        && String(row.session_id) === String(item.session_id) && row.device_id === String(item.ac_id)
        && row.address_id === String(item.address_id) && row.role === item.role
        && row.raw_receipt_sha256 === item.raw_receipt_sha256 && row.outcome === expectedRaw.outcome
        && row.fact_count === item.fact_count)
    if (!exact) {
      error.value = 'taskMismatch'
      return
    }
    const payload = await getV2CollectionHistoryRawEvidence(scope, String(item.task_id), item.raw_receipt_sha256, request.signal)
    if (!stillCurrent()) return
    // Decode only the command-to-text envelope. No resource parsing or data reconstruction here.
    const outputs: unknown = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(payload))
    if (!outputs || typeof outputs !== 'object' || Array.isArray(outputs)) throw new Error()
    const entries = Object.entries(outputs)
    if (!entries.length || entries.some(([command, output]) => !command || typeof output !== 'string')) throw new Error()
    commands.value = entries.map(([command, output]: [string, string]) => ({
      command, text: output.slice(0, previewLimit), truncated: output.length > previewLimit,
    }))
    selectedCommand.value = commands.value[0]?.command ?? ''
  } catch {
    if (stillCurrent()) error.value = task.value ? 'rawUnavailable' : 'taskUnavailable'
  } finally {
    if (stillCurrent()) loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <section class="ac-batch-evidence" :aria-label="label('open')" data-testid="native-ac-batch-evidence">
    <header>
      <strong>{{ item.name || item.ac_id }} · {{ item.address }} · {{ label(item.role === 'PRIMARY' ? 'primary' : 'backup') }}</strong>
      <button type="button" @click="$emit('close')">{{ label('close') }}</button>
    </header>
    <p>{{ stateLabel }}<template v-if="item.task_id"> · Task {{ item.task_id }}</template><template v-if="item.session_id"> · Session {{ item.session_id }}</template></p>
    <p v-if="item.reason" :title="item.reason" data-testid="native-ac-batch-evidence-reason">{{ label('reason') }} · {{ acResourceBatchReasonLabel(item.reason) }}</p>
    <p v-if="task">{{ label('taskState') }} · {{ task.state }}</p>
    <p v-if="loading" role="status">{{ label('loading') }}</p>
    <p v-if="error" role="alert">{{ label(error) }}</p>
    <p v-if="!rawResult">{{ label('noReceipt') }}</p>
    <template v-if="preview">
      <label>{{ label('command') }}
        <select v-model="selectedCommand" data-testid="native-ac-batch-evidence-command">
          <option v-for="row in commands" :key="row.command" :value="row.command">{{ row.command }}</option>
        </select>
      </label>
      <p v-if="preview.truncated">{{ label('truncated') }}</p>
      <p v-if="preview.text === ''">{{ label('emptyOutput') }}</p>
      <pre v-else data-testid="native-ac-batch-evidence-output">{{ preview.text }}</pre>
    </template>
  </section>
</template>

<style scoped>
.ac-batch-evidence { margin-block: 8px; padding: 8px; border: 1px solid var(--nc-border-code); border-radius: 8px; }
.ac-batch-evidence header { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between; }
.ac-batch-evidence p { margin-block: 6px; }
.ac-batch-evidence pre { max-height: 260px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; padding: 8px; color: var(--nc-text-code); background: var(--nc-bg-code); }
</style>
