<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { getGroundExecutionModes, startGroundMode } from '../../api/groundUnattended'
import type { GroundModeActionResponse, GroundExecutionMode, GroundExecutionModes } from '../../types/groundUnattended'
import { SITE_CONTEXT_CHANGED_EVENT, LEGACY_SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'

const labels: Record<GroundExecutionMode, string> = {
  STANDARD: '标准采集', COLLECT_ONLY: '仅采集原始数据', OFFLINE_REPLAY: '离线重放',
}
const capability = ref<GroundExecutionModes | null>(null)
const selected = ref<GroundExecutionMode>('STANDARD')
const pending = ref(false)
const error = ref('')
const result = ref<GroundModeActionResponse | null>(null)
const current = computed(() => capability.value?.modes.find(row => row.mode === selected.value))
let revision = 0

async function refresh() {
  const generation = ++revision
  capability.value = null
  result.value = null
  error.value = ''
  try {
    const data = await getGroundExecutionModes()
    if (generation === revision) capability.value = data
  } catch (e) {
    if (generation === revision) error.value = e instanceof Error ? e.message : '无法读取当前局点的执行模式'
  }
}
async function start() {
  const mode = selected.value
  if (!current.value?.available || !capability.value || mode === 'STANDARD' || pending.value) return
  const generation = revision
  pending.value = true
  result.value = null
  error.value = ''
  try {
    const action = await startGroundMode(mode, capability.value.site_id)
    if (generation === revision) result.value = action
  } catch (e) {
    if (generation === revision) error.value = e instanceof Error ? e.message : '任务未启动'
  } finally {
    pending.value = false
  }
}
onMounted(() => {
  void refresh()
  for (const name of [SITE_CONTEXT_CHANGED_EVENT, LEGACY_SITE_CONTEXT_CHANGED_EVENT]) window.addEventListener(name, refresh)
})
onBeforeUnmount(() => {
  ++revision
  for (const name of [SITE_CONTEXT_CHANGED_EVENT, LEGACY_SITE_CONTEXT_CHANGED_EVENT]) window.removeEventListener(name, refresh)
})
</script>
<template>
  <section class="mode-card">
    <header><h1>地面无人值守 · 执行模式</h1><RouterLink :to="{ name: 'ground-unattended' }">返回标准工作区</RouterLink></header>
    <p>局点：{{ capability?.site_id || '正在读取' }}</p>
    <label>运行模式
      <select v-model="selected" :disabled="!capability || pending" @change="result = null; error = ''">
        <option v-for="item in capability?.modes || []" :key="item.mode" :value="item.mode">{{ labels[item.mode] }} · {{ item.mode }}</option>
      </select>
    </label>
    <p v-if="selected === 'COLLECT_ONLY'">只保存原始数据和必要运行信息，不加载业务图表。</p>
    <p v-if="selected === 'OFFLINE_REPLAY'">只处理已登记的离线输入，不发起设备采集。</p>
    <p v-if="current && !current.available" role="status">{{ current.reason }}</p>
    <RouterLink v-if="selected === 'STANDARD' && current?.available" :to="{ name: 'ground-unattended' }">进入标准采集控制台</RouterLink>
    <el-button v-if="selected !== 'STANDARD'" type="primary" :disabled="!current?.available || pending" :loading="pending" @click="start">执行所选模式</el-button>
    <el-button :disabled="pending" @click="refresh">刷新可用能力</el-button>
    <p v-if="result" role="status">{{ result.state }} · {{ result.message }} <span v-if="result.task_id">任务 {{ result.task_id }}</span></p>
    <dl v-if="result?.progress" aria-label="本次任务处理计数">
      <dt>{{ result.mode === 'OFFLINE_REPLAY' ? '已读取归档观测' : '已接收' }}</dt><dd>{{ result.progress.received }}</dd>
      <dt>{{ result.mode === 'OFFLINE_REPLAY' ? '已核验原始回执' : '已确认持久化' }}</dt><dd>{{ result.progress.persisted }}</dd>
      <dt>已解析</dt><dd>{{ result.progress.parsed }}</dd>
      <dt>已投影</dt><dd>{{ result.progress.projected }}</dd>
      <dt>失败</dt><dd>{{ result.progress.failed }}</dd>
      <template v-if="result.mode !== 'OFFLINE_REPLAY'"><dt>重复原始回执</dt><dd>{{ result.progress.duplicate_raw_receipts }}</dd></template>
      <template v-if="result.progress.last_issue"><dt>最近问题</dt><dd>{{ result.progress.last_issue }}</dd></template>
    </dl>
    <p v-if="error" role="alert">{{ error }}</p>
  </section>
</template>
<style scoped>
.mode-card { max-width: 54rem; margin: 1.5rem auto; padding: 1.5rem; border: 1px solid var(--el-border-color); border-radius: .5rem; }
header { display: flex; align-items: baseline; justify-content: space-between; gap: 1rem; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: .25rem 1rem; }
dd { margin: 0; font-variant-numeric: tabular-nums; }
select { margin-inline-start: .6rem; padding: .35rem; }
</style>
