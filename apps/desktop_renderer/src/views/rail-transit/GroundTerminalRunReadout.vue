<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { getGroundManagedRun } from '../../api/groundUnattended'
import type { GroundManagedMode, GroundManagedRunStatus } from '../../types/groundUnattended'
import { LEGACY_SITE_CONTEXT_CHANGED_EVENT, SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'

const props = defineProps<{ siteId: string; mode: GroundManagedMode }>()
const input = ref('')
const pending = ref(false)
const error = ref(false)
const result = ref<GroundManagedRunStatus | null>(null)
const valid = computed(() => input.value.length === 38 && /^v2run_[0-9a-f]{32}$/.test(input.value))
const terminalLabels = { COMPLETED: '已完成', FAILED: '失败', CANCELLED: '已取消' } as const
const label = computed(() => {
  const state = result.value?.state
  return state === 'COMPLETED' || state === 'FAILED' || state === 'CANCELLED' ? terminalLabels[state] : ''
})
const segmentLabels = new Map([
  ['SEALED', '封段完成'],
  ['SEALED_PARTIAL', '只封存了已确认部分'],
  ['NOT_SEALED', '未封段'],
  ['SEAL_FAILED', '失败'],
])
const transferLabels = new Map([
  ['EXPORTED', '任务已登记导出成功'],
  ['NOT_EXPORTED', '未生成导出包'],
  ['EXPORT_UNCONFIRMED', '导出结果未确认'],
])
const segment = computed(() => segmentLabels.get(result.value?.progress?.raw_segment_state ?? ''))
const transfer = computed(() => transferLabels.get(result.value?.progress?.raw_transfer_state ?? ''))
let authorized = true
let request: AbortController | undefined

function clearResult() {
  request?.abort()
  request = undefined
  pending.value = false
  error.value = false
  result.value = null
}
function invalidate() {
  authorized = false
  input.value = ''
  clearResult()
}
watch(() => [props.siteId, props.mode], () => {
  invalidate()
  authorized = true
}, { flush: 'sync' })

async function readTerminal() {
  const { siteId, mode } = props
  if (!authorized || !siteId || !valid.value || pending.value) return
  const runId = input.value
  clearResult()
  const controller = new AbortController()
  request = controller
  pending.value = true
  try {
    const observed = await getGroundManagedRun({ mode, run_id: runId, site_id: siteId }, controller.signal)
    if (request !== controller || props.siteId !== siteId || props.mode !== mode) return
    if (observed.site_id !== siteId || observed.mode !== mode || observed.run_id !== runId
      || !['COMPLETED', 'FAILED', 'CANCELLED'].includes(observed.state)) {
      throw new Error('Unconfirmed scoped terminal status')
    }
    result.value = observed
  } catch {
    if (request === controller && props.siteId === siteId && props.mode === mode) error.value = true
  } finally {
    if (request === controller) {
      request = undefined
      pending.value = false
    }
  }
}

onActivated(() => { authorized = true })
onDeactivated(invalidate)
onMounted(() => {
  window.addEventListener(SITE_CONTEXT_CHANGED_EVENT, invalidate)
  window.addEventListener(LEGACY_SITE_CONTEXT_CHANGED_EVENT, invalidate)
})
onBeforeUnmount(() => {
  window.removeEventListener(SITE_CONTEXT_CHANGED_EVENT, invalidate)
  window.removeEventListener(LEGACY_SITE_CONTEXT_CHANGED_EVENT, invalidate)
  invalidate()
})
</script>

<template>
  <section class="terminal-readout" aria-label="已登记任务终态">
    <h2>已登记任务终态</h2>
    <p>只核对当前局点和所选模式下已登记的任务。不会启动、恢复或停止任务。</p>
    <form class="terminal-readout-form" @submit.prevent="readTerminal">
      <label>V2 任务编号
        <input v-model="input" data-test="terminal-run-id" maxlength="38" autocomplete="off"
               spellcheck="false" placeholder="v2run_…" @input="clearResult" />
      </label>
      <button type="submit" data-test="read-terminal-run" :disabled="!valid || pending">查询终态</button>
    </form>
    <p v-if="pending" role="status">正在核验终态</p>
    <p v-else-if="error" role="alert">无法确认此任务的终态。请核对局点、运行模式和任务编号。</p>
    <div v-else-if="result" data-test="confirmed-terminal-run">
      <p role="status">已核验终态：{{ label }}</p>
      <p v-if="result.progress">
        已接收 {{ result.progress.received }} · 已确认原始回执 {{ result.progress.persisted }}
        · 已解析 {{ result.progress.parsed }} · 已投影 {{ result.progress.projected }}
      </p>
      <p v-else>未记录阶段计数。</p>
      <template v-if="segment || transfer">
        <p v-if="segment">原始数据封段：{{ segment }}</p>
        <p v-if="transfer">导出：{{ transfer }}</p>
        <p>以上是任务结束时记录的状态，本次查询不重新核验原始文件。</p>
      </template>
    </div>
  </section>
</template>

<style scoped>
.terminal-readout { border: 1px solid var(--el-border-color); border-radius: .5rem; margin-top: 1rem; padding: .75rem 1rem; }
.terminal-readout h2 { font-size: 1.05rem; margin: 0; }
.terminal-readout-form { align-items: baseline; display: flex; flex-wrap: wrap; gap: .5rem 1rem; }
.terminal-readout input { box-sizing: border-box; max-width: 100%; width: 26rem; }
</style>
