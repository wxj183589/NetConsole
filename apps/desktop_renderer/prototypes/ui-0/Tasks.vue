<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { Plus, Tickets } from '@element-plus/icons-vue'
import PageFrame from './PageFrame.vue'
import GridTable from './GridTable.vue'
import NcStatusTag from '../../src/components/NcStatusTag.vue'
import { history, jobTypes, type Job } from './fixtures'

const props = defineProps<{ section: string; panel: string; active: boolean }>()
const emit = defineEmits<{ panel: [value: string]; counts: [running: number, queued: number]; navigate: [id: 'tasks', section: string] }>()
const jobs = reactive(history.map(job => ({ ...job })))
const selected = ref('JOB-1048')
const detail = ref('执行详情')
const dialog = ref<HTMLDialogElement>()
const draft = reactive({ name:jobTypes[0]!, scope:'云桥站 · 模拟设备', parameters:'' })
const query = ref('')
const filters: Record<string, string> = { 运行中:'RUNNING', 已完成:'COMPLETED', 失败:'FAILED', 排队中:'QUEUED' }
const counts = computed(() => Object.fromEntries(Object.values(filters).map(state => [state,jobs.filter(job => job.state === state).length])))
watch(counts, value => emit('counts', value.RUNNING ?? 0, value.QUEUED ?? 0), { immediate:true })
const visible = computed(() => jobs.filter(job => (!filters[props.section] || filters[props.section] === job.state)
  && (job.name + job.id + job.scope).toLowerCase().includes(query.value.trim().toLowerCase())))
const current = computed(() => visible.value.find(job => job.id === selected.value) ?? visible.value[0])
const rows = computed(() => visible.value.map(job => ({ id:job.id,cells:[job.id,job.name,job.scope,job.state,job.progress,job.time] })))
function select(id: string) { selected.value = id; detail.value = '执行详情'; emit('panel','open') }
function createJob() {
  const parameters = draft.parameters.trim()
  if (draft.name === jobTypes[5] && !parameters) return
  const job: Job = {
    id:'JOB-' + (1049 + jobs.length - history.length), name:draft.name, scope:draft.scope, state:'QUEUED', progress:0,
    time:new Intl.DateTimeFormat('en-GB', { timeStyle:'medium',timeZone:'Asia/Shanghai' }).format(new Date()),
    parameters:draft.name === jobTypes[5] ? parameters : undefined,
  }
  jobs.unshift(job)
  dialog.value?.close()
  draft.parameters = ''
  query.value = ''
  emit('navigate','tasks','全部任务')
  select(job.id)
}
const logs = computed(() => {
  if (!current.value) return []
  const job = current.value
  const events = [`[${job.time}] ${job.id} 进入模拟队列`]
  if (job.state !== 'QUEUED') events.push(`[SIM] ${job.name} · ${job.scope}`, `[SIM] 进度 ${job.progress}%`)
  if (job.state === 'COMPLETED') events.push('[SIM] 已生成结果清单')
  if (job.state === 'FAILED') events.push('[SIM] 目标未响应 · 任务失败')
  return events
})
</script>

<template>
  <PageFrame :panel="panel" context="任务详情" @panel="emit('panel',$event)">
    <header class="page-heading"><div><h1>任务中心</h1><p>任务队列、执行进度与审计记录</p></div><button class="button primary" @click="dialog?.showModal()"><Plus />新建模拟任务</button></header>
    <div class="summary-strip">
      <div><small>任务总数</small><strong>{{ jobs.length }}</strong></div>
      <div v-for="(state,label) in filters" :key="state"><small>{{ label }}</small><strong :class="state === 'FAILED' ? 'bad' : state === 'COMPLETED' ? 'good' : ''">{{ counts[state] }}</strong></div>
    </div>
    <section class="surface">
      <div class="surface-head"><h2>{{ section }}</h2><input v-model="query" aria-label="搜索任务" placeholder="搜索任务、编号或范围"></div>
      <GridTable :columns="['任务编号','任务类型','范围','状态','进度','提交时间']" :rows="rows" :selected="current?.id" @select="select">
        <template #col-3="{cell}"><NcStatusTag :status="String(cell)" /></template>
        <template #col-4="{cell}"><div class="progress mono"><progress :value="Number(cell)" max="100" aria-label="任务进度"></progress>{{ cell }}%</div></template>
      </GridTable>
    </section>
    <template #detail>
      <template v-if="current">
        <div class="entity-icon"><Tickets /></div><h2>{{ current.name }}</h2><p class="mono muted">{{ current.id }}</p>
        <div class="detail-tabs" aria-label="任务详情视图">
          <button v-for="name in ['执行详情','任务日志','结果文件','审计']" :key="name" class="text-button" :class="{ active:detail === name }" :aria-pressed="detail === name" @click="detail = name">{{ name }}</button>
        </div>
        <dl v-if="detail === '执行详情'" class="details">
          <dt>状态</dt><dd><NcStatusTag :status="current.state" /></dd><dt>目标范围</dt><dd>{{ current.scope }}</dd>
          <dt>提交时间</dt><dd>{{ current.time }}</dd><dt>执行进度</dt><dd>{{ current.progress }}%</dd>
          <template v-if="current.parameters"><dt>模拟参数</dt><dd>{{ current.parameters }}</dd></template>
        </dl>
        <pre v-else-if="detail === '任务日志'" class="log">{{ logs.join('\n') }}</pre>
        <div v-else-if="detail === '结果文件'" class="detail-section">
          <p v-if="current.state === 'COMPLETED'" class="mono">{{ current.id }}-summary.json <small>· 模拟清单</small></p>
          <p v-else class="muted">此任务暂无结果文件</p>
        </div>
        <dl v-else class="details"><dt>提交者</dt><dd>demo-operator</dd><dt>记录时间</dt><dd>{{ current.time }} UTC+08:00</dd><dt>审计编号</dt><dd>AUD-{{ current.id }}</dd><dt>执行环境</dt><dd>模拟工作区</dd></dl>
      </template>
      <p v-else class="muted">没有匹配任务</p>
    </template>
  </PageFrame>
  <dialog v-if="active" ref="dialog" aria-labelledby="job-title">
    <form class="dialog-form" @submit.prevent="createJob">
      <h2 id="job-title">新建模拟任务</h2>
      <label>任务类型<select v-model="draft.name" autofocus><option v-for="name in jobTypes" :key="name">{{ name }}</option></select></label>
      <label>目标范围<select v-model="draft.scope"><option>云桥站 · 模拟设备</option><option>0701 编组 · 模拟设备</option></select></label>
      <label v-if="draft.name === jobTypes[5]">模拟参数<input v-model="draft.parameters" required maxlength="80" placeholder="输入参数标识"></label>
      <div class="actions"><button type="button" class="button" @click="dialog?.close()">取消</button><button class="button primary">加入模拟队列</button></div>
    </form>
  </dialog>
</template>
