<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import { isFeatureEnabled } from '../../features'
import { downloadBackendResource, getPlatformAdapter } from '../../platform/runtime'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import { useConfirm } from '../../components/feedback/useConfirm'
import { useUserSelectedExport } from '../../composables/useUserSelectedExport'
import TaskLogsPanel from './TaskLogsPanel.vue'
import ServiceLogsPanel from './ServiceLogsPanel.vue'
import { serviceLogLabel } from '../../i18n/serviceLogs'
import {
  cancelMaintenanceTask,
  getAbout,
  getChangelog,
  getLogs,
  getRuntimeLogSummary,
  getMaintenanceTask,
  maintenanceArtifactDownloadRequest,
  openMaintenanceDirectory,
  recoverMaintenanceTasks,
  requestAboutLink,
  requestOpenSourceLink,
  startCleanup,
  startLogExport,
  startOpenSourceExport,
  startOpenSourceScan,
  startFieldDiagnostic,
  type AboutInfo,
  type Changelog,
  type CleanupItem,
  type CleanupItemId,
  type LogEntry,
  type LogFilters,
  type MaintenanceTask,
  type OpenSourceComponent,
  type RuntimeLogSummary,
} from '../../api/systemMaintenance'
const terminalStates = new Set(['COMPLETED', 'FAILED', 'CANCELLED'])
const CommandReferenceView = defineAsyncComponent(() => import('../command-reference/CommandReferenceView.vue').then((module) => module.default))
const tabNames = new Set(['logs', 'task-logs', 'service-logs', 'command-reference', 'cleanup', 'changelog', 'open-source', 'about'])
const route = useRoute()
const router = useRouter()
const { confirm } = useConfirm()
const userSelectedExport = useUserSelectedExport()
const activeTab = ref(tabFromQuery(route.query.tab))
const loading = ref(false)
const logs = ref<LogEntry[]>([])
const keyword = ref('')
const level = ref('')
const logCategories: Record<string, string> = {
  startup: '启动', application: '应用运行', api_request: 'API 请求', api_error: 'API 异常',
  connection: '设备连接', ssh: 'SSH', telnet: 'Telnet', serial: '串口', collection: '设备采集',
  task: '任务', database: '数据库', files: '文件', network: '网络服务', syslog: 'Syslog',
  heartbeat: 'Heartbeat', security: '安全', update: '安装与更新', other: '其他',
}
const logFilterInputs = [
  ['site_id', '局点'], ['module', '模块'], ['device_id', '设备 ID'],
  ['request_id', '请求 ID'], ['task_id', '任务 ID'],
] as const
const logFilters = ref<LogFilters>({ important: true })
const appliedLogFilters = ref({ important: true } as LogFilters & { keyword?: string; level?: string })
const logTimeRange = ref<[string, string]>()
const rawLog = ref<LogEntry>()
const page = ref(1)
const pageSize = ref<50 | 100 | 200 | 500>(200)
const total = ref(0)
const logError = ref(false)
let logGeneration = 0
const logSummary = ref<RuntimeLogSummary>()
const tasks = ref<MaintenanceTask[]>([])
const currentTask = ref<MaintenanceTask>()
const cleanupItems = ref<CleanupItem[]>([])
const retentionDays = ref(3)
const selectedCleanupItemIds = ref<CleanupItemId[]>([])
const components = ref<OpenSourceComponent[]>([])
const openSourceTaskId = ref('')
const changelog = ref<Changelog>()
const about = ref<AboutInfo>()
const diagnosticDuration = ref<0 | 1 | 5 | 15 | 30>(5)
const diagnosticLogWindow = ref<10 | 30 | 60>(30)
const diagnosticRawSample = ref(false)
let pollTimer: ReturnType<typeof setTimeout> | undefined

const taskBusy = computed(() => Boolean(currentTask.value && !terminalStates.has(currentTask.value.status)))
const taskSummary = computed(() => {
  const task = currentTask.value
  if (!task) return ''
  return task.error_message || task.message || task.stage || '任务已提交'
})
const logColumns: NcTableColumn<LogEntry>[] = [
  { key: 'time', label: '时间', valueType: 'datetime', fixed: 'left' },
  { key: 'display_level', label: '级别', valueType: 'status' },
  { key: 'category', label: '分类', valueType: 'status', displayValue: (row) => logCategories[row.category] || row.category },
  { key: 'display_event', label: '事件', valueType: 'description', alignmentReason: 'description' },
  { key: 'display_detail', label: '详情', valueType: 'description', alignmentReason: 'long-text' },
  { key: 'actions', label: '操作', valueType: 'actions', cellKind: 'actions', actionLabels: ['详情', '整行'] },
]
const cleanupColumns: NcTableColumn<CleanupItem>[] = [
  { key: 'selected', label: '选择', valueType: 'selection', hideable: false },
  { key: 'title', label: '类别', valueType: 'name' },
  { key: 'description', label: '范围', valueType: 'description', alignmentReason: 'description' },
  { key: 'retention_policy', label: '策略', valueType: 'text' },
  { key: 'file_count', label: '文件数', valueType: 'number' },
  { key: 'total_bytes', label: '大小', valueType: 'number', displayValue: (row) => formatBytes(row.total_bytes) },
  { key: 'status', label: '状态', valueType: 'status' },
]
const componentColumns: NcTableColumn<OpenSourceComponent>[] = [
  { key: 'name', label: '组件名称', valueType: 'name', fixed: 'left' },
  { key: 'version', label: '版本', valueType: 'text' },
  { key: 'license', label: '许可证', valueType: 'text' },
  { key: 'purpose', label: '用途', valueType: 'description', alignmentReason: 'description' },
  { key: 'homepage', label: '项目地址', valueType: 'description', alignmentReason: 'path' },
  { key: 'note', label: '备注', valueType: 'description', alignmentReason: 'description' },
  { key: 'actions', label: '操作', valueType: 'actions', cellKind: 'actions', actionLabels: ['复制', '打开'] },
]

function errorMessage(cause: unknown): string {
  return cause instanceof Error ? cause.message : '操作失败'
}

async function loadLogs(reset = false): Promise<void> {
  const generation = ++logGeneration
  if (reset) {
    appliedLogFilters.value = {
      ...logFilters.value, keyword: keyword.value.trim(), level: level.value || '',
      important: Boolean(logFilters.value.important && !level.value),
      start_time: logTimeRange.value?.[0] || '', end_time: logTimeRange.value?.[1] || '',
    }
  }
  if (reset) page.value = 1
  loading.value = true
  logError.value = false
  try {
    const query = { page: page.value, page_size: pageSize.value, keyword: '', level: '', ...appliedLogFilters.value }
    let result = await getLogs(query)
    const lastPage = Math.max(1, result.total_pages || Math.ceil(result.total / result.page_size))
    if (query.page > lastPage && result.page > lastPage) {
      if (generation !== logGeneration) return
      result = await getLogs({ ...query, page: lastPage })
    }
    if (generation !== logGeneration) return
    logs.value = result.items
    page.value = Math.min(Math.max(1, result.page), Math.max(1, result.total_pages))
    pageSize.value = result.page_size
    total.value = result.total
  } catch {
    if (generation === logGeneration) logError.value = true
  } finally {
    if (generation === logGeneration) loading.value = false
  }
}

async function loadLogSummary(): Promise<void> {
  if (typeof getRuntimeLogSummary !== 'function') return
  try {
    logSummary.value = await getRuntimeLogSummary()
  } catch { /* summary is supplemental; log table remains usable */ }
}

async function confirmHistoryCleanup(): Promise<void> {
  try {
    if (!await confirm({ type: 'DESTRUCTIVE', title: '清理历史日志', message: '仅删除白名单中的 rotated electron/app、旧 WPS、诊断和归档日志；活动日志、数据库升级审计、未知文件和原始数据会保留。', confirmText: '确认清理历史日志' })) return
    applyTaskResult(await startCleanup({ mode: 'manual_history_cleanup', retention_days: retentionDays.value, selected_item_ids: ['runtime_logs'], confirmed: true }))
  } catch (cause) {
    if (cause !== 'cancel' && cause !== 'close') ElMessage.error(errorMessage(cause))
  }
}

async function copyText(text: string, message = '已复制'): Promise<void> {
  try {
    await navigator.clipboard.writeText(text)
    ElMessage.success(message)
  } catch {
    ElMessage.error('剪贴板不可用')
  }
}

function copyLogRow(row: LogEntry): Promise<void> {
  return copyText(`时间: ${row.time}\n级别: ${row.display_level}\n事件: ${row.display_event}\n详情: ${row.display_detail}`, '整行已复制')
}

function copyCell(row: LogEntry, column: { property?: keyof LogEntry }, _cell: unknown, event: MouseEvent): void {
  event.preventDefault()
  const property = column.property
  if (property) void copyText(String(row[property] ?? ''), '单元格已复制')
}

function applyTaskResult(task: MaintenanceTask): void {
  currentTask.value = task
  tasks.value = [task, ...tasks.value.filter((item) => item.task_id !== task.task_id)].slice(0, 20)
  if (task.cleanup_items.length) cleanupItems.value = task.cleanup_items
  if (
    task.action === 'cleanup_scan'
    && task.status === 'COMPLETED'
    && task.cleanup_items.length
  ) {
    selectedCleanupItemIds.value = task.cleanup_items
      .filter((item) => item.file_count > 0)
      .map((item) => item.item_id)
  }
  if (task.components.length) {
    components.value = task.components
    openSourceTaskId.value = task.task_id
  }
  if (terminalStates.has(task.status)) {
    if (task.status === 'FAILED') ElMessage.error(task.error_message || '任务失败')
    else if (task.status === 'CANCELLED') ElMessage.warning('任务已取消')
    else ElMessage.success(task.message || '任务完成')
    if (['cleanup_clean', 'cleanup_history', 'cleanup_auto'].includes(task.action) && task.status === 'COMPLETED') { void loadLogs(); void loadLogSummary() }
    return
  }
  pollTimer = setTimeout(() => void pollTask(task.task_id), 800)
}

async function pollTask(taskId: string): Promise<void> {
  try {
    applyTaskResult(await getMaintenanceTask(taskId))
  } catch (cause) {
    ElMessage.error(errorMessage(cause))
  }
}

async function scanCleanup(): Promise<void> {
  if (taskBusy.value) return
  try {
    selectedCleanupItemIds.value = []
    applyTaskResult(await startCleanup({ mode: 'scan', retention_days: retentionDays.value }))
  } catch (cause) {
    ElMessage.error(errorMessage(cause))
  }
}

async function confirmCleanup(): Promise<void> {
  if (taskBusy.value) return
  if (!selectedCleanupItemIds.value.length) {
    ElMessage.warning('请先扫描并选择至少一个可清理类别')
    return
  }
  const selectedNames = cleanupItems.value
    .filter((item) => selectedCleanupItemIds.value.includes(item.item_id))
    .map((item) => item.title)
    .join('、')
  try {
    if (!await confirm({
      type: 'DESTRUCTIVE',
      title: '确认安全清理',
      message: `将重新扫描并清理“${selectedNames}”中超过 ${retentionDays.value} 天的文件。后台任务、导入预览和取消文件不会删除。`,
      confirmText: '确认清理',
    })) return
    applyTaskResult(await startCleanup({
      mode: 'clean',
      retention_days: retentionDays.value,
      selected_item_ids: [...selectedCleanupItemIds.value],
      confirmed: true,
    }))
  } catch (cause) {
    if (cause !== 'cancel' && cause !== 'close') ElMessage.error(errorMessage(cause))
  }
}

function setCleanupSelected(itemId: CleanupItemId, selected: string | number | boolean): void {
  if (Boolean(selected)) {
    if (!selectedCleanupItemIds.value.includes(itemId)) {
      selectedCleanupItemIds.value = [...selectedCleanupItemIds.value, itemId]
    }
    return
  }
  selectedCleanupItemIds.value = selectedCleanupItemIds.value.filter((value) => value !== itemId)
}

async function scanOpenSource(): Promise<void> {
  if (taskBusy.value) return
  try {
    applyTaskResult(await startOpenSourceScan())
  } catch (cause) {
    ElMessage.error(errorMessage(cause))
  }
}

async function runLogExport(scope: 'current' | 'all'): Promise<void> {
  if (taskBusy.value) return
  try {
    const result = await userSelectedExport.submitExportAfterDestinationSelected({
      action: 'system.logs',
      suggestedName: `NetConsole-应用日志-${scope === 'current' ? '当前页' : '全部'}-${exportTimestamp()}.csv`,
      context: { scope, page: page.value, pageSize: pageSize.value },
      submit: () => startLogExport({
        scope,
        keyword: '',
        level: '',
        ...appliedLogFilters.value,
        page: page.value,
        page_size: pageSize.value,
      }),
    })
    if (result.status === 'cancelled') return
    applyTaskResult(result.task)
    ElMessage.success('日志导出任务已提交，完成后将写入所选位置')
  } catch (cause) {
    ElMessage.error(errorMessage(cause))
  }
}

async function runOpenSourceExport(format: 'txt' | 'xlsx'): Promise<void> {
  if (taskBusy.value) return
  try {
    const result = await userSelectedExport.submitExportAfterDestinationSelected({
      action: format === 'txt' ? 'system.open_source_txt' : 'system.open_source_xlsx',
      suggestedName: `NetConsole-开源清单-${exportTimestamp()}.${format}`,
      context: { format },
      submit: () => startOpenSourceExport(format),
    })
    if (result.status === 'cancelled') return
    applyTaskResult(result.task)
    ElMessage.success('开源清单导出任务已提交，完成后将写入所选位置')
  } catch (cause) {
    ElMessage.error(errorMessage(cause))
  }
}

async function runFieldDiagnostic(): Promise<void> {
  if (taskBusy.value) return
  try {
    const result = await userSelectedExport.submitExportAfterDestinationSelected({
      action: 'system.field_diagnostic',
      suggestedName: `NetConsole-Diagnostic-${exportTimestamp()}.zip`,
      context: { sampleDuration: diagnosticDuration.value, logWindow: diagnosticLogWindow.value },
      submit: () => startFieldDiagnostic({
        sample_duration_minutes: diagnosticDuration.value,
        log_window_minutes: diagnosticLogWindow.value,
        raw_sample: diagnosticRawSample.value,
      }),
    })
    if (result.status === 'cancelled') return
    applyTaskResult(result.task)
    ElMessage.success('现场诊断包任务已提交，完成后将写入所选位置')
  } catch (cause) {
    ElMessage.error(errorMessage(cause))
  }
}

async function cancelCurrentTask(): Promise<void> {
  if (!currentTask.value) return
  try {
    applyTaskResult(await cancelMaintenanceTask(currentTask.value.task_id))
  } catch (cause) {
    ElMessage.error(errorMessage(cause))
  }
}

async function downloadArtifact(task: MaintenanceTask): Promise<void> {
  if (!task.available) return
  const result = await downloadBackendResource(maintenanceArtifactDownloadRequest(task))
  if (result.status === 'failed') ElMessage.error(result.error || 'Artifact 下载失败')
  else if (result.status !== 'cancelled') ElMessage.success('Artifact 已保存')
}

async function openTaskWindow(): Promise<void> {
  if (!currentTask.value) return
  try {
    const result = await getPlatformAdapter().openTaskWindow({ taskId: currentTask.value.task_id, module: 'logs' })
    if (!result.success) ElMessage.error(result.error || '任务中心打开失败')
  } catch (cause) {
    ElMessage.error(errorMessage(cause))
  }
}

async function openDirectory(kind: 'logs' | 'cache'): Promise<void> {
  try {
    const result = await openMaintenanceDirectory(kind)
    if (result.success) ElMessage.success('目录已打开')
    else ElMessage.error(result.message || '目录打开失败')
  } catch (cause) {
    ElMessage.error(errorMessage(cause))
  }
}

async function openAboutLink(linkId: string): Promise<void> {
  try {
    const { url } = await requestAboutLink(linkId)
    const result = await getPlatformAdapter().openExternalUrl(url)
    if (!result.success) ElMessage.error(result.error || '外链打开失败')
  } catch (cause) {
    ElMessage.error(errorMessage(cause))
  }
}

async function openComponentLink(index: number): Promise<void> {
  if (!openSourceTaskId.value) return
  try {
    const { url } = await requestOpenSourceLink(openSourceTaskId.value, index)
    const result = await getPlatformAdapter().openExternalUrl(url)
    if (!result.success) ElMessage.error(result.error || '外链打开失败')
  } catch (cause) {
    ElMessage.error(errorMessage(cause))
  }
}

function componentText(item: OpenSourceComponent): string {
  return `组件名称：${item.name}\n版本：${item.version}\n许可证：${item.license}\n用途：${item.purpose}\n项目地址：${item.homepage}\n备注：${item.note}`
}

function formatBytes(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1024 ** 2) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 ** 2).toFixed(1)} MB`
}

function exportTimestamp(now = new Date()): string {
  const part = (value: number) => String(value).padStart(2, '0')
  return `${now.getFullYear()}${part(now.getMonth() + 1)}${part(now.getDate())}_${part(now.getHours())}${part(now.getMinutes())}${part(now.getSeconds())}`
}

function tabFromQuery(value: unknown): string {
  const tab = typeof value === 'string' ? value : ''
  if (tab === 'command-reference' && !isFeatureEnabled('module.command_reference')) return 'logs'
  if (tab === 'task-logs' && !isFeatureEnabled('module.task_center')) return 'logs'
  if (tab === 'service-logs' && !isFeatureEnabled('capability.network_tools.local_services')) return 'logs'
  return tabNames.has(tab) ? tab : 'logs'
}

function updateTabLocation(value: string | number): void {
  const tab = tabFromQuery(value)
  if (tab === tabFromQuery(route.query.tab)) return
  void router.replace({ name: 'logs', query: { ...route.query, tab }, hash: route.hash })
}

watch(
  () => route.query.tab,
  (value) => {
    activeTab.value = tabFromQuery(value)
  },
)

onMounted(async () => {
  const results = await Promise.allSettled([loadLogs(), loadLogSummary(), getChangelog(), getAbout(), recoverMaintenanceTasks()])
  if (results[2].status === 'fulfilled') changelog.value = results[2].value
  if (results[3].status === 'fulfilled') about.value = results[3].value
  if (results[4].status === 'fulfilled') {
    tasks.value = results[4].value
    const completedScan = tasks.value.find((task) => task.action === 'open_source_scan' && task.components.length)
    const completedCleanup = tasks.value.find((task) => task.cleanup_items.length)
    if (completedScan) {
      components.value = completedScan.components
      openSourceTaskId.value = completedScan.task_id
    }
    if (completedCleanup) {
      cleanupItems.value = completedCleanup.cleanup_items
      if (completedCleanup.action === 'cleanup_scan') {
        selectedCleanupItemIds.value = completedCleanup.cleanup_items
          .filter((item) => item.file_count > 0)
          .map((item) => item.item_id)
      }
    }
    const active = tasks.value.find((task) => !terminalStates.has(task.status))
    if (active) applyTaskResult(active)
  }
})

onBeforeUnmount(() => {
  logGeneration++
  if (pollTimer) clearTimeout(pollTimer)
})
</script>

<template>
  <section class="maintenance-page">
    <header class="page-heading">
      <h1>应用日志与安全维护</h1>
      <div v-if="activeTab === 'logs'" class="actions"><el-button :loading="loading" @click="loadLogs()">刷新日志</el-button></div>
    </header>

    <section v-if="currentTask" :class="['task-status', taskBusy ? 'task-status--active' : 'task-status--terminal']">
      <div class="task-status__row">
        <div class="task-status__copy">
          <strong>{{ taskBusy ? '后台任务' : '最近任务' }} · {{ currentTask.action }}</strong>
          <span>{{ taskSummary }}</span>
        </div>
        <el-tag :type="currentTask.status === 'FAILED' ? 'danger' : currentTask.status === 'COMPLETED' ? 'success' : currentTask.status === 'CANCELLED' ? 'info' : 'primary'">{{ currentTask.status }}</el-tag>
        <div class="task-status__actions">
          <el-button v-if="taskBusy" @click="cancelCurrentTask">取消</el-button>
          <el-button v-if="currentTask.available" type="primary" @click="downloadArtifact(currentTask)">下载 Artifact</el-button>
          <el-button @click="openTaskWindow">任务中心</el-button>
        </div>
      </div>
      <el-progress v-if="taskBusy" :percentage="currentTask.progress" />
    </section>

    <el-tabs v-model="activeTab" type="border-card" class="maintenance-tabs" @tab-change="updateTabLocation">
      <el-tab-pane label="运行日志" name="logs" class="maintenance-tab-pane log-tab-pane">
        <div class="toolbar">
          <el-popover trigger="click" :width="330">
            <template #reference><el-button>维护操作</el-button></template>
            <div class="log-filter-fields">
          <el-select v-model="diagnosticDuration" style="width: 150px" :disabled="taskBusy" aria-label="诊断采样时长"><el-option label="诊断：立即快照" :value="0" /><el-option label="诊断：1分钟" :value="1" /><el-option label="诊断：5分钟" :value="5" /><el-option label="诊断：15分钟" :value="15" /><el-option label="诊断：30分钟" :value="30" /></el-select>
          <el-select v-model="diagnosticLogWindow" style="width: 140px" :disabled="taskBusy" aria-label="诊断日志范围"><el-option label="日志10分钟" :value="10" /><el-option label="日志30分钟" :value="30" /><el-option label="日志60分钟" :value="60" /></el-select>
          <el-checkbox v-model="diagnosticRawSample" :disabled="taskBusy">包含 Raw 样本（敏感）</el-checkbox>
          <el-button type="primary" :disabled="taskBusy" @click="runFieldDiagnostic">导出现场诊断包</el-button>
            </div>
          </el-popover>
          <el-input v-model="keyword" clearable placeholder="搜索事件或详情" @keyup.enter="loadLogs(true)" />
          <el-select v-model="level" clearable placeholder="全部级别"><el-option label="信息" value="INFO" /><el-option label="警告" value="WARNING" /><el-option label="错误" value="ERROR" /><el-option label="调试" value="DEBUG" /><el-option label="严重" value="CRITICAL" /></el-select>
          <el-select v-model="logFilters.category" clearable placeholder="全部分类" aria-label="日志分类"><el-option v-for="(label, code) in logCategories" :key="code" :label="label" :value="code" /></el-select>
          <el-checkbox v-model="logFilters.important">仅重要事件</el-checkbox>
          <el-popover trigger="click" :width="320">
            <template #reference><el-button>更多筛选</el-button></template>
            <div class="log-filter-fields">
              <el-input v-for="[key, label] in logFilterInputs" :key="key" v-model="logFilters[key]" clearable :placeholder="label" :aria-label="label" @keyup.enter="loadLogs(true)" />
              <el-date-picker v-model="logTimeRange" type="datetimerange" value-format="YYYY-MM-DD HH:mm:ss" start-placeholder="起始时间" end-placeholder="结束时间" />
            </div>
          </el-popover>
          <el-button @click="loadLogs(true)">查询</el-button>
          <el-button :disabled="!isFeatureEnabled('capability.desktop_native_integration')" @click="openDirectory('logs')">打开日志目录</el-button>
          <el-button type="danger" plain :disabled="taskBusy || !isFeatureEnabled('system.disk_cleanup')" @click="confirmHistoryCleanup">清理历史日志</el-button>
          <el-dropdown trigger="click" :disabled="taskBusy || !isFeatureEnabled('capability.logs.export')">
            <el-button :disabled="taskBusy || !isFeatureEnabled('capability.logs.export')">导出</el-button>
            <template #dropdown><el-dropdown-menu>
              <el-dropdown-item @click="runLogExport('current')">导出当前页</el-dropdown-item>
              <el-dropdown-item @click="runLogExport('all')">导出全部筛选结果</el-dropdown-item>
            </el-dropdown-menu></template>
          </el-dropdown>
        </div>
        <div v-if="logSummary" class="log-summary" aria-label="日志摘要"><span>目录：{{ logSummary.directory }}</span><span>总量：{{ formatBytes(logSummary.total_bytes) }} / 上限 {{ formatBytes(logSummary.max_total_bytes) }}</span><span>可清理：{{ formatBytes(logSummary.candidate_bytes) }}（{{ logSummary.candidate_files }} 个）</span><span>受保护：{{ formatBytes(logSummary.protected_bytes) }}（{{ logSummary.protected_files }} 个，含数据库升级审计）</span><span>未知：{{ formatBytes(logSummary.unknown_bytes) }}（{{ logSummary.unknown_files }} 个）</span><span>保留 {{ logSummary.retention_days }} 天，目标水位 {{ formatBytes(logSummary.target_total_bytes) }}</span></div>
        <el-alert v-if="logError" title="日志暂时无法读取，请重试。表格保留上次结果。" type="error" :closable="false" />
        <div class="log-table-host">
          <NcDataTable v-loading="loading" :data="logs" :columns="logColumns" table-id="system-log-entries" route-key="/logs" height="100%" empty-text="暂无日志记录" @cell-contextmenu="copyCell">
            <template #cell-actions="{ row }"><el-button link @click="rawLog = row">详情</el-button><el-button link @click="copyLogRow(row)">整行</el-button></template>
          </NcDataTable>
        </div>
        <el-dialog :model-value="Boolean(rawLog)" title="日志详情" width="min(760px, 94vw)" @close="rawLog = undefined">
          <template v-if="rawLog">
            <strong>{{ rawLog.display_event }}</strong>
            <p>{{ rawLog.time }} · {{ rawLog.display_level }}</p>
            <pre class="raw-log-detail">{{ rawLog.display_detail }}</pre>
            <details>
              <summary>技术详情</summary>
              <strong>{{ rawLog.raw_event }}</strong>
              <pre class="raw-log-detail">{{ rawLog.raw_detail }}</pre>
            </details>
          </template>
        </el-dialog>
        <div class="pagination"><span>共 {{ total }} 条</span><el-pagination v-model:current-page="page" v-model:page-size="pageSize" :page-sizes="[50, 100, 200, 500]" layout="sizes, prev, pager, next" :total="total" @change="loadLogs()" /></div>
        <p class="hint">右键任意表格单元格可复制该单元格；Web 展示与导出会隐藏秘密、私有地址和本机绝对路径。</p>
      </el-tab-pane>

      <el-tab-pane v-if="isFeatureEnabled('module.task_center')" label="任务日志" name="task-logs" lazy class="maintenance-tab-pane">
        <TaskLogsPanel v-if="activeTab === 'task-logs'" :initial-task-id="String(route.query.task_id ?? '')" :initial-device-id="String(route.query.device_id ?? '')" />
      </el-tab-pane>

      <el-tab-pane v-if="isFeatureEnabled('capability.network_tools.local_services')" :label="serviceLogLabel('title')" name="service-logs" lazy class="maintenance-tab-pane">
        <ServiceLogsPanel v-if="activeTab === 'service-logs'" />
      </el-tab-pane>

      <el-tab-pane v-if="isFeatureEnabled('module.command_reference')" label="命令说明" name="command-reference" lazy class="maintenance-tab-pane maintenance-tab-pane--scroll">
        <CommandReferenceView v-if="activeTab === 'command-reference'" embedded />
      </el-tab-pane>

      <el-tab-pane label="安全清理" name="cleanup" class="maintenance-tab-pane">
        <el-alert class="maintenance-alert" title="三天自动清理仅处理软件运行日志；缓存和临时文件仅在手工选择确认后清理。业务日志、采集数据、数据库、报告和导入文件不会被删除。" type="info" show-icon :closable="false" />
        <div class="toolbar"><span>保留最近</span><el-input-number v-model="retentionDays" :min="1" :max="365" controls-position="right" /><span>天</span><el-button :loading="taskBusy" :disabled="!isFeatureEnabled('system.disk_cleanup')" @click="scanCleanup">扫描白名单</el-button><el-button type="danger" plain :loading="taskBusy" :disabled="!isFeatureEnabled('system.disk_cleanup') || !selectedCleanupItemIds.length" @click="confirmCleanup">清理所选项目</el-button><el-button :disabled="!isFeatureEnabled('capability.desktop_native_integration')" @click="openDirectory('cache')">打开缓存目录</el-button></div>
        <div class="maintenance-table-host">
          <NcDataTable :data="cleanupItems" :columns="cleanupColumns" table-id="system-cleanup-items" route-key="/logs" height="100%" empty-text="请先扫描白名单">
            <template #cell-selected="{ row }"><el-checkbox :model-value="selectedCleanupItemIds.includes(row.item_id)" :disabled="row.file_count === 0" @change="setCleanupSelected(row.item_id, $event)" /></template>
          </NcDataTable>
        </div>
        <p v-if="currentTask?.action === 'cleanup_clean'" class="hint">已处理 {{ currentTask.processed_files }} 项，已删除 {{ currentTask.deleted_files }} 项，失败 {{ currentTask.failed_count }} 项，释放 {{ formatBytes(currentTask.freed_bytes) }}。</p>
      </el-tab-pane>

      <el-tab-pane label="版本更新日志" name="changelog" class="maintenance-tab-pane document-tab-pane">
        <pre class="document">{{ changelog?.content || '更新日志暂不可用' }}</pre>
      </el-tab-pane>

      <el-tab-pane label="开源许可" name="open-source" class="maintenance-tab-pane">
        <div class="toolbar"><el-button :loading="taskBusy" :disabled="!isFeatureEnabled('system.open_source')" @click="scanOpenSource">刷新组件列表</el-button><el-button :disabled="taskBusy || !isFeatureEnabled('system.open_source')" @click="runOpenSourceExport('txt')">导出 TXT</el-button><el-button :disabled="taskBusy || !isFeatureEnabled('system.open_source')" @click="runOpenSourceExport('xlsx')">导出 XLSX</el-button></div>
        <div class="maintenance-table-host">
          <NcDataTable :data="components" :columns="componentColumns" table-id="system-open-source-components" route-key="/logs" height="100%" empty-text="请先扫描运行依赖">
            <template #cell-actions="{ row, $index }"><el-button link @click="copyText(componentText(row), '组件信息已复制')">复制</el-button><el-button link :disabled="!row.homepage" @click="openComponentLink($index)">打开</el-button></template>
          </NcDataTable>
        </div>
      </el-tab-pane>

      <el-tab-pane label="关于" name="about" class="maintenance-tab-pane maintenance-tab-pane--scroll">
        <el-descriptions v-if="about" :column="1" border><el-descriptions-item label="应用">{{ about.title }}</el-descriptions-item><el-descriptions-item label="版本">{{ about.version }}</el-descriptions-item><el-descriptions-item label="作者">{{ about.author }}</el-descriptions-item></el-descriptions>
        <el-card v-for="repository in about?.repositories || []" :key="repository.link_id" shadow="never" class="repository"><span>{{ repository.label }}</span><div><el-button link @click="copyText(repository.label, '仓库地址已复制')">复制</el-button><el-button link @click="openAboutLink(repository.link_id)">浏览器打开</el-button></div></el-card>
      </el-tab-pane>
    </el-tabs>
  </section>
</template>

<style scoped>
.log-filter-fields { display: grid; gap: 8px; }
.log-filter-fields :deep(.el-date-editor) { max-width: 100%; }
.raw-log-detail { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 50vh; overflow: auto; }
.maintenance-page { display: flex; width: 100%; height: 100%; min-width: 0; min-height: 0; flex-direction: column; gap: 16px; overflow: hidden; }
.page-heading, .repository, .pagination { display: flex; flex: none; align-items: center; justify-content: space-between; gap: 16px; }
.page-heading h1 { margin: 2px 0 6px; }
.hint { margin: 0; color: var(--el-text-color-secondary); }
.maintenance-alert { flex: none; margin-bottom: 12px; }
.task-status { flex: none; padding: 10px 12px; overflow: hidden; border: 1px solid var(--el-border-color-light); border-radius: 8px; background: var(--el-bg-color); }
.task-status--active { max-height: 140px; }
.task-status--terminal { padding-block: 8px; }
.task-status__row { display: flex; align-items: center; gap: 10px; min-width: 0; }
.task-status__copy { display: flex; flex: 1; min-width: 0; align-items: baseline; gap: 8px; }
.task-status__copy strong, .task-status__copy span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.task-status__copy span { color: var(--el-text-color-secondary); font-size: 12px; }
.task-status__actions { display: flex; flex: none; align-items: center; gap: 8px; }
.task-status :deep(.el-progress) { margin-top: 8px; }
.maintenance-tabs { display: flex; flex: 1; min-height: 0; flex-direction: column; overflow: hidden; }
.maintenance-tabs :deep(.el-tabs__header) { flex: none; }
.maintenance-tabs :deep(.el-tabs__content) { position: relative; flex: 1; min-height: 0; overflow: hidden; }
.maintenance-tabs :deep(.el-tab-pane) { position: absolute; inset: 0; display: flex; min-height: 0; flex-direction: column; overflow: hidden; }
.maintenance-tabs :deep(.maintenance-tab-pane--scroll) { overflow: auto; }
.maintenance-tabs :deep(.log-tab-pane) { display: flex; min-height: 0; flex-direction: column; overflow: hidden; }
.toolbar, .actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
.toolbar .el-input { width: min(360px, 100%); }
.toolbar .el-select { width: 140px; }
.log-summary { display: flex; flex-wrap: wrap; gap: 8px 18px; margin-bottom: 10px; color: var(--el-text-color-secondary); font-size: 12px; }
.log-table-host, .maintenance-table-host { flex: 1; min-height: 0; overflow: hidden; }
.pagination { padding-top: 12px; }
.document { flex: 1; min-height: 0; overflow: auto; margin: 0; padding: 18px; border-radius: 8px; background: var(--el-fill-color-light); white-space: pre-wrap; line-height: 1.65; }
.repository { margin-top: 10px; }
.hint { padding-top: 8px; font-size: 12px; }
@media (max-width: 900px) { .maintenance-page { height: auto; min-height: 100%; overflow: visible; } .maintenance-tabs { min-height: 55dvh; flex: none; } .page-heading, .repository { align-items: flex-start; flex-direction: column; } .task-status__row, .task-status__copy, .pagination { align-items: flex-start; flex-direction: column; } .task-status--active { max-height: none; } }
</style>
