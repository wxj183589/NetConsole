<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'

import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { startTaskLogExport } from '../../api/deviceOperations'
import { useUserSelectedExport } from '../../composables/useUserSelectedExport'
import { isFeatureEnabled } from '../../features'
import { getTaskLogs } from '../../api/tasks'
import NcFloatingWindow from '../../components/workspace/NcFloatingWindow.vue'
import { t } from '../../i18n/runtime'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import type { TaskLogLine } from '../../types/task'

const props = defineProps<{ initialTaskId: string; initialDeviceId?: string }>()
const taskId = ref(props.initialTaskId)
const loadedId = ref('')
const level = ref('')
const keyword = ref('')
const deviceFilter = ref(props.initialDeviceId || '')
const error = ref('')
const loading = ref(false)
const logs = ref<TaskLogLine[]>([])
const selected = ref<TaskLogLine>()
const pageSize = 100
const pageCursors = ref<(number | undefined)[]>([undefined])
const nextCursor = ref<number>()
const logMessage = ref('')
const exportFrom = ref('')
const exportThrough = ref('')
const exporting = ref(false)
const userSelectedExport = useUserSelectedExport()

async function exportLogs(): Promise<void> {
  const site = activeSiteContext.value
  const id = loadedId.value
  if (!site || !id || exporting.value) return
  const started = exportFrom.value
  const ended = exportThrough.value
  const filters = {
    device_id: deviceFilter.value.trim(), level: level.value, keyword: keyword.value.trim(),
    started_at: started ? new Date(started).toISOString() : undefined,
    ended_at: ended ? new Date(ended).toISOString() : undefined,
  }
  exporting.value = true
  try {
    await userSelectedExport.submitExportAfterDestinationSelected({
      action: 'system.task_logs',
      suggestedName: '任务日志.csv',
      submit: () => {
        if (activeSiteContext.value !== site || loadedId.value !== id) throw new Error('任务或局点已变化')
        return startTaskLogExport(id, site.siteId, filters)
      },
      taskId: task => task.task_id,
    })
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '任务日志导出失败'
  } finally {
    exporting.value = false
  }
}
let request = 0

const columns: NcTableColumn<TaskLogLine>[] = [
  { key: 'time', label: '时间', valueType: 'datetime' },
  { key: 'level', label: '级别', valueType: 'status' },
  { key: 'source', label: '来源', valueType: 'text' },
  { key: 'message', label: '消息', valueType: 'description', alignmentReason: 'long-text' },
]
const visible = computed(() => {
  const query = keyword.value.trim().toLowerCase()
  const device = deviceFilter.value.trim()
  return logs.value.filter((line) =>
    (!device || line.details?.device_uuid === device || line.details?.device_id === device) &&
    (!level.value || line.level.toUpperCase() === level.value) &&
    (!query || [line.source, line.type, line.message].some((value) => value.toLowerCase().includes(query))),
  )
})

async function load(cursors: (number | undefined)[] = [undefined], id = taskId.value.trim()): Promise<void> {
  const site = activeSiteContext.value?.siteId
  const current = ++request
  selected.value = undefined
  error.value = ''
  loading.value = Boolean(id && site && siteContextState.value === 'ready')
  if (cursors.length === 1 && cursors[0] === undefined) {
    loadedId.value = ''
    logs.value = []
    logMessage.value = ''
    pageCursors.value = [undefined]
    nextCursor.value = undefined
  }
  if (!site || !loading.value) return
  try {
    const result = await getTaskLogs(id, pageSize + 1, site, cursors.at(-1))
    if (current !== request) return
    logs.value = result.lines.slice(-pageSize)
    nextCursor.value = result.lines.length > pageSize ? logs.value[0]?.sequence : undefined
    pageCursors.value = cursors
    loadedId.value = id
    logMessage.value = result.message
  } catch (cause) {
    if (current === request) error.value = cause instanceof Error ? cause.message : '读取任务日志失败'
  } finally {
    if (current === request) loading.value = false
  }
}

watch([activeSiteContext, siteContextState], () => { void load() }, { flush: 'sync' })
onBeforeUnmount(() => { request += 1 })
watch(() => props.initialDeviceId, (id) => { deviceFilter.value = id || '' })
watch(() => props.initialTaskId, (id) => {
  taskId.value = id
  void load()
})
onMounted(() => load())
</script>

<template>
  <section class="task-logs">
    <div class="filters">
      <el-input v-model="taskId" aria-label="任务 ID" placeholder="任务 ID" clearable maxlength="200" @keyup.enter="load()" />
      <el-button type="primary" :loading="loading" :disabled="!taskId.trim()" @click="load()">查询</el-button>
      <el-select v-model="level" aria-label="日志级别" placeholder="全部级别" clearable>
        <el-option label="信息" value="INFO" />
        <el-option label="警告" value="WARNING" />
        <el-option label="错误" value="ERROR" />
        <el-option label="调试" value="DEBUG" />
      </el-select>
      <el-input v-model="keyword" aria-label="筛选任务日志" placeholder="筛选消息或来源" clearable />
      <el-input v-model="deviceFilter" aria-label="设备 ID" placeholder="设备 ID" clearable />
      <RouterLink v-if="loadedId" :to="{ name: 'tasks', query: { task_id: loadedId } }">查看任务</RouterLink>
    </div>
    <div v-if="loadedId && isFeatureEnabled('capability.logs.export')" class="filters">
      <label>导出开始 <input v-model="exportFrom" type="datetime-local" /></label>
      <label>导出结束 <input v-model="exportThrough" type="datetime-local" /></label>
      <el-button :loading="exporting" @click="exportLogs">导出任务日志</el-button>
    </div>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <div class="table-host">
      <NcDataTable
        v-loading="loading" :data="visible" :columns="columns" table-id="system-task-log-entries"
        route-key="/logs" height="100%" :empty-text="loadedId ? (logMessage || '当前页暂无匹配记录') : '请输入任务 ID'"
        highlight-current-row @row-click="selected = $event"
      />
    </div>
    <nav v-if="loadedId && (nextCursor !== undefined || pageCursors.length > 1)" class="filters" aria-label="历史日志分页">
      <el-button :disabled="loading || pageCursors.length === 1" @click="load(pageCursors.slice(0, -1), loadedId)">较新</el-button>
      <el-button :disabled="loading || nextCursor === undefined" @click="load([...pageCursors, nextCursor], loadedId)">较早</el-button>
    </nav>
    <NcFloatingWindow :model-value="Boolean(selected)" :title="t('system.task-log-record', '任务日志详情')"
      initial-position="right" window-id="task-log-record" route-key="system" :preferred-width="760" :preferred-height="520"
      @update:model-value="!$event && (selected = undefined)">
      <pre v-if="selected" class="details">{{ selected.message }}<template v-if="selected.details && Object.keys(selected.details).length">{{ '\n\n' + JSON.stringify(selected.details, null, 2) }}</template></pre>
    </NcFloatingWindow>
  </section>
</template>

<style scoped>
.task-logs { display: flex; flex: 1; min-height: 0; flex-direction: column; gap: 12px; }
.filters { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.filters .el-input { width: min(280px, 100%); }
.filters .el-select { width: 125px; }
.table-host { flex: 1; min-height: 0; }
.details { flex: 1; min-height: 0; min-width: 0; margin: 0; padding: 10px; overflow: auto; background: var(--el-fill-color-light); white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
