<script setup lang="ts">
import ContextPanel from '../../components/workspace/ContextPanel.vue'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { useRouter } from 'vue-router'
import { ElDrawer, ElMessage, ElMessageBox } from 'element-plus'
import 'element-plus/theme-chalk/el-drawer.css'
import { Check, CopyDocument, Delete } from '@element-plus/icons-vue'

import TaskDetailLogs from './TaskDetailLogs.vue'
import { presentTaskDetail } from '../taskDetailPresentation'
import { useTaskDetailLogHistory } from '../useTaskDetailLogHistory'
import { getDeviceOverview } from '../../api/deviceManagement'
import { useWorkspaceStore } from '../../stores/workspace'
import { useTaskStore } from '../../stores/tasks'
import type { TaskItem, TaskLogLine } from '../../types/task'
import { downloadBackendResource, getPlatformAdapter } from '../../platform/runtime'
import { t, taskTriggerSourceLabel } from '../../i18n/runtime'
import { useUserSelectedExport } from '../../composables/useUserSelectedExport'
import { formatTaskDateTime, taskDateTimeTitle } from '../../utils/dateTime'
import {
  isTracksideApBusinessArtifactTask,
  saveTracksideApBusinessArtifact,
} from '../../views/rail-transit/tracksideApBusinessArtifact'

const store = useTaskStore()
const userSelectedExport = useUserSelectedExport()
const router = useRouter()
const workspace = useWorkspaceStore()
const props = withDefaults(defineProps<{
  modelValue: boolean
  taskId: string
  inline?: boolean
  source?: 'notification' | 'global-list' | 'floating' | 'native' | 'job-center'
}>(), {
  source: 'global-list',
})
const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  closed: []
  'load-error': [taskId: string, message: string]
}>()
const detailVisible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})
const compact = ref(false)
function changeContextMode(mode: 'open' | 'compact' | 'closed'): void {
  compact.value = mode === 'compact'
  detailVisible.value = mode !== 'closed'
}
const lastSavedCapability = ref('')
const nativeActionError = ref('')
const followLatestLogs = ref(true)
const logDeviceFilter = ref('')
const {
  displayedLogs, hasOlderLogs, loadingOlderLogs, browsingHistory, error: historyError,
  loadOlderLogs: fetchOlderLogs, showLatestLogs, copyAllTaskLogs,
} = useTaskDetailLogHistory({
  taskId: () => store.selected?.id || '',
  site: () => activeSiteContext.value?.siteId || '',
  liveLogs: () => store.logs,
  visible: () => props.modelValue && store.selected?.id === props.taskId,
})
const logDeviceOptions = computed(() => [...new Set(displayedLogs.value.map(logDevice).filter(Boolean))])
async function loadOlderLogs(): Promise<void> {
  followLatestLogs.value = false
  await fetchOlderLogs()
}
watch(followLatestLogs, value => { if (value) showLatestLogs() })
const logQuery = ref('')
const logLevel = ref('')
const filteredLogs = computed(() => {
  const query = logQuery.value.trim().toLocaleLowerCase()
  return displayedLogs.value.filter(line =>
    (!logDeviceFilter.value || logDevice(line) === logDeviceFilter.value) &&
    (!logLevel.value || logLineClass(line) === logLevel.value) &&
    (!query || [line.message, line.type, line.source, logDevice(line)]
      .some(value => value.toLocaleLowerCase().includes(query))),
  )
})

function logDevice(line: { details?: Record<string, unknown> }): string {
  return String(line.details?.device_name || line.details?.device_uuid || line.details?.device_id || '')
}

function logText(lines: readonly TaskLogLine[]): string {
  return lines.map(line =>
    [formatTaskDateTime(line.time), logDevice(line), line.level, line.type, line.message].filter(Boolean).join(' '),
  ).join('\n')
}

function copyVisibleLogs(): Promise<void> {
  return copyText(logText(filteredLogs.value), '已复制筛选日志')
}

async function copyAllLogs(): Promise<void> {
  try {
    const lines = await copyAllTaskLogs()
    if (lines) await copyText(logText(lines), '已复制全部日志')
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '读取完整日志失败')
  }
}
let downloadGeneration = 0
let ownsDetailContext = false

function clearSavedCapability(): void {
  downloadGeneration += 1
  lastSavedCapability.value = ''
  nativeActionError.value = ''
}

const selectedExportBinding = computed(() => (
  store.selected ? userSelectedExport.bindingForTask(store.selected.id) : null
))
const artifactDownloadLabel = computed(() => {
  if (selectedExportBinding.value?.state === 'save_failed') return '重新选择保存位置'
  if (selectedExportBinding.value?.state === 'saving') return '正在写入预选位置'
  if (['task_running', 'artifact_ready'].includes(selectedExportBinding.value?.state || '')) {
    return '写入预选位置'
  }
  return isTracksideApBusinessArtifactTask(store.selected) ? '保存导出表格' : '另存 Artifact'
})
const artifactDownloadDisabled = computed(() => (
  !store.selected?.artifact_download || selectedExportBinding.value?.state === 'saving'
))
const artifactUnavailable = computed(() => (
  store.selected?.artifact_availability === 'MISSING'
  || store.selected?.artifact_availability === 'INVALID'
))
const artifactUnavailableMessage = computed(() => (
  store.selected?.missing_reason
  || (store.selected?.artifact_availability === 'INVALID'
    ? '输出文件校验失败，当前不可下载。'
    : '输出文件已不存在，可能已在资源管理器中删除。')
))
const selectedDetails = computed<Record<string, unknown>>(() => store.selected?.details || {})
const selectedResident = computed(() => isResidentTask(store.selected))
const historicalTextDamaged = computed(() => store.selected?.text_integrity === 'historical_corrupted')
const currentTextDamaged = computed(() => store.selected?.text_integrity === 'current_corrupted')
const unknownTextDamaged = computed(() => store.selected?.text_integrity === 'unknown_corrupted')
const selectedNeedsAcknowledgement = computed(() => Boolean(
  store.selected
  && !store.selected.acknowledged_at
  && (
    store.selected.status === 'FAILED'
    || store.selected.status === 'ABORTED'
    || store.selected.has_warning
  )
))
const selectedCanDismiss = computed(() => Boolean(
  store.selected
  && ['COMPLETED', 'FAILED', 'CANCELLED', 'ABORTED', 'STOPPED'].includes(store.selected.status)
  && !selectedNeedsAcknowledgement.value
))
const activeCancellation = computed(() => ['CREATED', 'PENDING', 'QUEUED', 'STARTING', 'RUNNING', 'STOPPING'].includes(store.selected?.status || ''))
const queuedTask = computed(() => ['CREATED', 'PENDING', 'QUEUED'].includes(store.selected?.status || ''))
const hasTaskActions = computed(() => Boolean(
  (store.selected?.cancellable && activeCancellation.value) || selectedNeedsAcknowledgement.value ||
  selectedCanDismiss.value || store.selected?.session_id || lastSavedCapability.value ||
  (store.selected?.artifact_download && !artifactUnavailable.value),
))
const now = ref(Date.now())
watch(() => props.modelValue && activeCancellation.value, (active, _, onCleanup) => {
  if (!active) return
  now.value = Date.now()
  const timer = setInterval(() => { now.value = Date.now() }, 1000)
  onCleanup(() => clearInterval(timer))
}, { immediate: true })
const presentation = computed(() => store.selected ? presentTaskDetail(store.selected, store.logs, now.value) : null)
const showAllDevices = ref(false)
const inventory = ref<Record<string, { name: string; address: string }>>({})
const deviceIds = computed(() => [...new Set(presentation.value?.devices.map(device => device.id).filter(Boolean))])
watch(() => [props.modelValue, props.taskId, activeSiteContext.value?.siteId, deviceIds.value.join('|')] as const,
  async ([visible, taskId, site, ids], previous, onCleanup) => {
    if (!previous || previous[0] !== visible || previous[1] !== taskId || previous[2] !== site) {
      inventory.value = {}
      showAllDevices.value = false
    }
    if (!visible || !site || !ids || store.selected?.id !== taskId) return
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    const uuids = ids.split('|').filter(id => !inventory.value[id])
    for (let index = 0; index < uuids.length && !controller.signal.aborted; index += 6) {
      await Promise.all(uuids.slice(index, index + 6).map(async id => {
        try {
          const device = await getDeviceOverview(id, controller.signal)
          if (!controller.signal.aborted) inventory.value = { ...inventory.value, [id]: { name: device.name, address: device.primary_address || '' } }
        } catch { /* A removed device is represented by its historical snapshot. */ }
      }))
    }
  }, { immediate: true },
)
const taskDevices = computed(() => (presentation.value?.devices || []).map(device => {
  const current = inventory.value[device.id]
  return { ...device, name: current?.name || device.name || '未知设备', address: current?.address || device.address, linked: Boolean(current) }
}))
const visibleTaskDevices = computed(() => showAllDevices.value ? taskDevices.value : taskDevices.value.slice(0, 3))
const failedTaskDevices = computed(() => taskDevices.value.filter(device => device.reason || /fail|error|timeout/i.test(device.status)))

function deviceStatusLabel(status: string): string {
  const normalized = status.toUpperCase()
  if (normalized === 'SUCCESS' || normalized === 'COMPLETED') return '成功'
  if (normalized === 'FAILED' || normalized === 'ERROR') return '失败'
  if (normalized === 'CONNECTION_INCOMPLETE') return '连接资料不完整'
  if (normalized === 'EXCLUDED') return '主动排除'
  if (normalized === 'CANCELLED') return '用户取消'
  if (normalized === 'SKIPPED') return '已跳过'
  return status
}

function openDeviceArchive(id: string): void {
  void workspace.openOrActivateRoute(router.resolve({ name: 'device-detail', params: { deviceId: id } }).fullPath)
}

const advancedFields = computed(() => {
  const task = store.selected
  if (!task) return []
  const details = selectedDetails.value
  return ([
    ['任务 ID', task.id], ['设备 UUID', deviceIds.value.join('、')], ['执行端', [task.owner, task.executor].filter(Boolean).join(' / ')],
    ['Agent', task.agent], ['MR', task.mr_name], ['Mapping', task.mapping_state], ['Session ID', task.session_id],
    ['触发来源', task.trigger_source && task.trigger_source !== 'unknown' ? taskTriggerSourceLabel(task.trigger_source) : ''],
    ['父任务', task.parent_task_id], ['重试来源', task.retry_of_task_id], ['恢复来源', task.recovery_source],
    ['原始错误码', task.error_code || presentation.value?.failure?.code], ['原始异常信息', task.error_summary || details.error_message],
    ['创建时间', task.created_time && formatTaskDateTime(task.created_time)], ['更新时间', task.updated_time && formatTaskDateTime(task.updated_time)],
    ['产物过期时间', task.expires_at && task.artifact_download && formatTaskDateTime(task.expires_at)],
    ['快照 ID', task.snapshot_id ?? details.snapshot_id], ['记录数', task.records_count ?? details.row_count],
    ['Parser', task.parser_version], ['业务 Revision', details.business_revision],
    ['Worker 终止原因', details.reason], ['Worker 输出流', details.stream], ['协议帧大小', details.frame_bytes],
    ['协议帧上限', details.max_frame_bytes], ['Worker 退出码', details.worker_exit_code],
    [t('job_center.concurrency.requested', '请求并发'), details.requested_concurrency],
    [t('job_center.concurrency.effective', '实际并发'), details.effective_concurrency],
    [t('job_center.concurrency.platform_limit', '平台安全上限'), details.platform_concurrency_limit],
    [t('job_center.concurrency.fit_ap_effective', 'FIT-AP 实际并发'), details.fit_ap_effective_concurrency],
    ['连接状态', details.connection_state], ['轮询间隔', details.poll_interval_seconds], ['轮询次数', details.poll_count],
    ['轮询成功', details.success_count], ['轮询失败', details.failure_count], ['最近轮询快照', details.latest_snapshot_id],
    ['最近轮询记录数', details.latest_snapshot_record_count], ['重连次数', details.reconnect_count], ['连续失败', details.consecutive_failures],
    ['最近成功', details.last_success_at], ['下次轮询', details.next_poll_at], ['心跳', details.heartbeat_at],
    ['最近异常', details.last_error_message],
  ] as [string, unknown][]).flatMap(([label, value]) =>
    (typeof value === 'string' && value.trim() && value !== '--') || typeof value === 'number'
      ? [{ label, value: String(value) }] : [],
  )
})
const showCurrentProcessing = computed(() => {
  const details = selectedDetails.value
  const phase = String(details.phase || '')
  const event = String(details.event || '')
  return phase === 'fit_ap_optical' || event.startsWith('ap_') || Boolean(details.ap_name || details.ap_ip)
})
const currentPhaseLabel = computed(() => phaseLabel(String(selectedDetails.value.phase || store.selected?.stage || '')))
const currentApProgress = computed(() => {
  const completed = numberDetail('fit_ap_completed', numberDetail('completed', 0))
  const total = numberDetail('fit_ap_current_target_count', numberDetail('fit_ap_total', numberDetail('total', 0)))
  return total ? `${completed} / ${total}` : '--'
})
const selectedBusinessStatus = computed(() => (
  String(store.selected?.business_status || selectedDetails.value.status || '').toUpperCase()
))
const showPointTablePreviewResult = computed(() => (
  store.selected?.type === 'car_network_generate_point_table'
  && store.selected.status === 'COMPLETED'
  && Number.isFinite(Number(selectedDetails.value.nodes_count))
))
const wpsTargetResults = computed(() => {
  if (store.selected?.type !== 'trackside_ap_wps_sync') return []
  const targets = selectedDetails.value.targets
  return Array.isArray(targets) ? targets.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object') : []
})
const showWpsRemoteTask = computed(() => (
  store.selected?.type === 'trackside_ap_wps_sync'
  && Boolean(selectedDetails.value.remote_task_id_masked)
))
function formatWarningSummary(target: Record<string, unknown>): string {
  const warnings = Array.isArray(target.format_warnings) ? target.format_warnings : []
  return warnings.slice(0, 3).map((item) => {
    if (!item || typeof item !== 'object') return ''
    const warning = item as Record<string, unknown>
    return [warning.sheet_name, warning.range, warning.feature, warning.reason].filter(Boolean).join(' / ')
  }).filter(Boolean).join('；')
}
function columnWidthVerificationRow(target: Record<string, unknown>): { key: string; label: string; value: string; examples: string } | null {
  if (!target.column_width_verification_report || typeof target.column_width_verification_report !== 'object') return null
  const report = target.column_width_verification_report as Record<string, unknown>
  const stages = report.stage_counts && typeof report.stage_counts === 'object'
    ? Object.entries(report.stage_counts as Record<string, unknown>)
      .filter(([, count]) => Number(count) > 0)
      .map(([stage, count]) => `${stage} ${Number(count)}`)
      .join('，')
    : ''
  const differences = Array.isArray(report.largest_differences) ? report.largest_differences : []
  const largest = differences.find((entry) => entry && typeof entry === 'object') as Record<string, unknown> | undefined
  const largestText = largest
    ? `最大差异 ${largest.sheet_name || '--'} / ${largest.range || '--'}：${largest.difference ?? '--'}（本地 ${largest.local_workbook_width ?? '--'}，WPS ${largest.remote_column_width ?? '--'}，物理宽度 ${largest.remote_width_points ?? '--'} pt）`
    : ''
  return {
    key: 'column_width_verification_report',
    label: '列宽自动验收',
    value: `${String(report.status || 'UNVERIFIED')}；显式 ${Number(report.explicit_applied_count || 0)}，AutoFit ${Number(report.auto_fit_applied_count || 0)}，Clamp ${Number(report.clamped_count || 0)}，远端读回 ${Number(report.read_back_count || 0)}，验证通过 ${Number(report.verified_count || 0)}/${Number(report.total_columns || 0)}，告警 ${Number(report.warning_count || 0)}，失败 ${Number(report.failed_count || 0)}`,
    examples: [stages ? `故障层级：${stages}` : '', largestText].filter(Boolean).join('；'),
  }
}
function sourceWorkbookFormatRow(target: Record<string, unknown>): { key: string; label: string; value: string; examples: string } | null {
  if (!target.source_workbook_format_manifest || typeof target.source_workbook_format_manifest !== 'object') return null
  const manifest = target.source_workbook_format_manifest as Record<string, unknown>
  const totals = manifest.totals && typeof manifest.totals === 'object'
    ? manifest.totals as Record<string, unknown>
    : {}
  return {
    key: 'source_workbook_format_manifest',
    label: '源 Workbook 格式',
    value: `Sheet ${Number(totals.sheet_count || 0)}；列 ${Number(totals.column_count || 0)}，显式宽度 ${Number(totals.explicit_width_count || 0)}，AutoFit fallback ${Number(totals.auto_fit_column_count || 0)}，显式行高 ${Number(totals.explicit_row_height_count || 0)}，FormatRun ${Number(totals.format_run_count || 0)}`,
    examples: '',
  }
}
function formatResultRows(target: Record<string, unknown>): Array<{ key: string; label: string; value: string; examples: string }> {
  if (!target.format_results || typeof target.format_results !== 'object') return []
  const results = target.format_results as Record<string, unknown>
  const sourceRow = sourceWorkbookFormatRow(target)
  const columnWidthRow = columnWidthVerificationRow(target)
  const definitions = [
    ...(columnWidthRow ? [] : [['column_width', '列宽']]),
    ['row_height', '行高'],
    ['font', '字体'],
    ['fill', '填充'],
    ['number_format', '数字格式'],
    ['alignment', '对齐'],
    ['merge', 'Merge'],
    ['border', 'Border'],
    ['freeze_panes', '冻结窗格'],
    ['auto_filter', '筛选'],
    ['sheet_order', 'Sheet 顺序'],
    ['sheet_tab_color', 'Sheet 标签颜色'],
    ['sample_data', '业务抽样'],
  ]
  const rows = definitions.map(([key, label]) => {
    const item = results[key]
    const value = item && typeof item === 'object' ? item as Record<string, unknown> : {}
    const status = String(value.status || 'NOT_ENABLED')
    const hasVerificationCounts = Number.isFinite(Number(value.attempted_count))
    const counts = hasVerificationCounts
      ? `；设置 ${Number(value.attempted_count || 0)}，读回 ${Number(value.read_back_count || 0)}，验证通过 ${Number(value.verified_count || 0)}，差异 ${Number(value.failed_count || 0)}${Number(value.format_run_count || 0) ? `，FormatRun ${Number(value.format_run_count || 0)}` : ''}`
      : Number.isFinite(Number(value.expected_count))
        ? ` ${Number(value.applied_count || 0)}/${Number(value.expected_count || 0)}`
        : ''
    const warnings = Number(value.warning_count || 0)
    const items = Array.isArray(value.items) ? value.items : []
    const allBorderItems = key === 'border'
      ? items.filter((entry) => entry && typeof entry === 'object' && (entry as Record<string, unknown>).all_borders === true)
      : []
    const allBorderText = allBorderItems.length
      ? `；All Borders ${allBorderItems.filter((entry) => (entry as Record<string, unknown>).verified === true).length}/${allBorderItems.length}`
      : ''
    const freezeItems = key === 'freeze_panes'
      ? items.filter((entry) => entry && typeof entry === 'object' && (entry as Record<string, unknown>).freeze_summary === true)
      : []
    const freezeModes = new Map<string, number>()
    for (const entry of freezeItems) {
      const record = entry as Record<string, unknown>
      const mode = `${Number(record.actual_frozen_rows || 0)} row / ${Number(record.actual_frozen_columns || 0)} column`
      freezeModes.set(mode, (freezeModes.get(mode) || 0) + 1)
    }
    const freezeModesText = Array.from(freezeModes.entries())
      .map(([mode, count]) => `${mode} x${count}`)
      .join('；')
    const freezeText = freezeItems.length
      ? `；读回 ${freezeItems.filter((entry) => (entry as Record<string, unknown>).verified === true).length}/${freezeItems.length}，${freezeModesText}`
      : ''
    const examples = Array.isArray(value.examples) ? value.examples : []
    const exampleText = key === 'freeze_panes' && freezeItems.length
      ? freezeItems.map((entry) => {
        const record = entry as Record<string, unknown>
        const expected = `${Number(record.expected_frozen_rows || 0)} row / ${Number(record.expected_frozen_columns || 0)} column`
        const actual = `${Number(record.actual_frozen_rows || 0)} row / ${Number(record.actual_frozen_columns || 0)} column`
        return `${record.sheet_name || '--'}：期望 ${expected}，实际 ${actual}，${record.verified === true ? 'PASS' : 'FAIL'}`
      }).join('；')
      : examples.slice(0, 3).map((entry) => {
        if (!entry || typeof entry !== 'object') return ''
        const example = entry as Record<string, unknown>
        return `${example.sheet_name || '--'} / ${example.range || '--'}：本地 ${example.expected ?? '--'}，WPS ${example.actual ?? '--'}`
      }).filter(Boolean).join('；')
    return { key, label, value: `${status}${counts}${allBorderText}${freezeText}${warnings ? `，告警 ${warnings}` : ''}`, examples: exampleText }
  })
  return [sourceRow, columnWidthRow, ...rows].filter((row): row is { key: string; label: string; value: string; examples: string } => row !== null)
}
const businessReasonRows = computed(() => {
  const rows: Array<{ key: string; label: string; count: number; category: string }> = []
  for (const [field, category] of [
    ['failure_reason_counts', t('job_center.business_result.failure_reason', '失败')],
    ['skipped_reason_counts', t('job_center.business_result.skipped_reason', '跳过')],
    ['warning_reason_counts', t('job_center.business_result.warning', '告警')],
  ] as const) {
    const counts = selectedDetails.value[field]
    if (!counts || typeof counts !== 'object' || Array.isArray(counts)) continue
    for (const [key, value] of Object.entries(counts as Record<string, unknown>)) {
      const count = Number(value)
      if (Number.isFinite(count) && count > 0) rows.push({ key, label: reasonLabel(key), count, category })
    }
  }
  return rows
})
function isResidentTask(task: TaskItem | null | undefined): boolean {
  return task?.task_mode === 'resident' || task?.type === 'ac_mesh_link_resident_poll'
}

function residentProgressLabel(task: TaskItem): string {
  const count = Number(task.current || task.details?.poll_count || 0)
  if (['COMPLETED', 'STOPPED'].includes(task.status)) return `已正常停止 · 共完成 ${count} 次轮询`
  if (task.status === 'STOPPING') return `正在停止 · 已完成 ${count} 次轮询`
  return `常驻运行 · 已完成 ${count} 次轮询`
}

watch(
  () => [props.modelValue, props.taskId] as const,
  ([visible, taskId]) => {
    if (!visible) {
      if (ownsDetailContext) store.setDetailVisible(false)
      ownsDetailContext = false
      clearSavedCapability()
      followLatestLogs.value = true
      return
    }
    const normalizedTaskId = taskId.trim()
    if (!normalizedTaskId) return
    ownsDetailContext = true
    store.setDetailVisible(true)
    const selection = props.source === 'job-center' ? store.selectTask(normalizedTaskId, true) : store.selectTask(normalizedTaskId)
    void selection.catch((cause) => {
      if (!props.modelValue || props.taskId.trim() !== normalizedTaskId) return
      const message = cause instanceof Error ? cause.message : '任务详情加载失败'
      emit('load-error', normalizedTaskId, message)
    })
  },
  { immediate: true },
)
watch(() => store.selected?.id, clearSavedCapability)
watch([() => activeSiteContext.value?.siteId, siteContextState], ([site, state], [previousSite]) => {
  if (ownsDetailContext && (state === 'switching' || site !== previousSite)) {
    clearSavedCapability()
    detailVisible.value = false
  }
}, { flush: 'sync' })
watch(() => props.taskId, () => {
  logQuery.value = ''
  logLevel.value = ''
  logDeviceFilter.value = ''
  followLatestLogs.value = true
})
onBeforeUnmount(() => {
  clearSavedCapability()
  if (ownsDetailContext) store.setDetailVisible(false)
})

function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds || 0))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const remainder = total % 60
  return hours ? `${hours}h ${minutes}m ${remainder}s` : minutes ? `${minutes}m ${remainder}s` : `${remainder}s`
}

async function copyText(value: string, success: string): Promise<void> {
  if (!value) return
  try {
    const result = await getPlatformAdapter().writeClipboardText(value)
    if (!result.success) throw new Error(result.error)
    ElMessage.success(success)
  } catch {
    ElMessage.error('复制失败，请手工选择文本')
  }
}

function acceptanceCommand(task: TaskItem): string {
  return `python -m scripts.maintenance.check_online_mr_session_state --task-id "${task.id}"`
}

function openOnlineMr(task: TaskItem): void {
  void router.push({ name: 'online-mr-analysis', query: { session_id: task.session_id } })
}

async function cancelSelected(): Promise<void> {
  const taskId = store.selected?.id
  const site = activeSiteContext.value?.siteId
  const action = queuedTask.value ? '取消任务' : '停止任务'
  try {
    await ElMessageBox.confirm('确认' + action + '？', action, { type: 'warning' })
    if (!detailVisible.value || !taskId || store.selected?.id !== taskId || activeSiteContext.value?.siteId !== site) return
    clearSavedCapability()
    await store.requestCancel()
    ElMessage.success('已请求' + action)
  } catch (cause) {
    if (cause === 'cancel' || cause === 'close') return
    ElMessage.error(cause instanceof Error ? cause.message : action + '失败')
  }
}

async function downloadArtifact(): Promise<void> {
  if (!store.selected?.artifact_download) return
  const taskId = store.selected.id
  const site = activeSiteContext.value?.siteId
  const original = store.selected.artifact_download
  const artifact = site && original.api_path.startsWith('/api/job-center/artifacts/')
    ? { ...original, query: { ...original.query, expected_site: site } }
    : original
  if (selectedExportBinding.value?.state === 'save_failed') {
    await userSelectedExport.retryArtifactSave(taskId)
    return
  }
  if (['task_running', 'artifact_ready'].includes(selectedExportBinding.value?.state || '')) {
    await userSelectedExport.saveReadyArtifact(taskId, artifact)
    return
  }
  clearSavedCapability()
  const generation = downloadGeneration
  const tracksideArtifact = isTracksideApBusinessArtifactTask(store.selected)
  const result = tracksideArtifact
    ? await saveTracksideApBusinessArtifact(store.selected)
    : await downloadBackendResource({
      apiPath: artifact.api_path,
      query: artifact.query,
      suggestedName: artifact.display_name,
      ...(artifact.size_bytes >= 0 && /^[0-9a-f]{64}$/i.test(artifact.sha256 || '')
        ? {
            expectedSizeBytes: artifact.size_bytes,
            expectedSha256: artifact.sha256,
          }
        : {}),
    })
  if (generation !== downloadGeneration || store.selected?.id !== taskId || !detailVisible.value) return
  if (result.status === 'saved') {
    lastSavedCapability.value = result.capabilityId || ''
    if (!tracksideArtifact) ElMessage.success('Artifact 已保存')
  } else if (result.status === 'cancelled' && !tracksideArtifact) {
    ElMessage.warning('Artifact 已生成，但尚未保存到本地。')
  } else if (result.status === 'started' && !tracksideArtifact) {
    ElMessage.info('文件已交由浏览器下载，请在浏览器下载记录中查看。')
  } else if (result.status === 'failed' && !tracksideArtifact) {
    if (result.errorCode === 'ARTIFACT_NOT_FOUND') {
      ElMessage.warning('输出文件已不存在，可能已在资源管理器中删除。')
      await store.refreshSelected(true)
    } else {
      ElMessage.error(result.error || 'Artifact 下载失败')
    }
  }
}

async function acknowledgeSelected(): Promise<void> {
  if (!store.selected || !selectedNeedsAcknowledgement.value) return
  try {
    await store.acknowledgeHistoryTask(store.selected.id)
    ElMessage.success(t('job_center.acknowledge.done', '任务已标记为已处理'))
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : t('job_center.acknowledge.failed', '标记失败'))
  }
}

async function dismissSelected(): Promise<void> {
  if (!store.selected || !selectedCanDismiss.value) return
  const taskId = store.selected.id
  const generation = downloadGeneration
  const site = activeSiteContext.value?.siteId || ''
  try {
    await ElMessageBox.confirm(
      t('job_center.cleanup.dismiss_single', '仅从任务中心移除此记录，不会删除日志、采集文件或导出结果。'),
      t('job_center.cleanup.dismiss', '从列表移除'),
      {
        confirmButtonText: t('job_center.cleanup.dismiss_confirm', '移除'),
        cancelButtonText: t('job_center.cleanup.cancel', '取消'),
        type: 'warning',
      },
    )
    if (generation !== downloadGeneration || !detailVisible.value) return
    await store.dismissHistoryTask(taskId, site)
    if (generation !== downloadGeneration || !detailVisible.value) return
    detailVisible.value = false
    ElMessage.success(t('job_center.cleanup.dismissed', '任务记录已从列表移除'))
  } catch (cause) {
    if (cause === 'cancel' || cause === 'close') return
    ElMessage.error(cause instanceof Error ? cause.message : '移除失败')
  }
}

function stringDetail(key: string, fallback = '--'): string {
  const value = selectedDetails.value[key]
  const text = value == null ? '' : String(value)
  return text || fallback
}

function numberDetail(key: string, fallback = 0): number {
  const value = Number(selectedDetails.value[key])
  return Number.isFinite(value) ? value : fallback
}

function phaseLabel(value: string): string {
  const labels: Record<string, string> = {
    fit_ap_optical: 'AP 侧光衰采集',
    switch_optical: '交换机侧光模块采集',
    aggregate: '结果聚合',
    persist: '数据库保存',
    'trackside_ap.fit_ap.plan': 'AP 侧目标统计',
    'trackside_ap.fit_ap.collect': 'AP 侧光衰采集',
    'trackside_ap.fit_ap.retry': 'AP 侧光衰重试',
    'trackside_ap.switch.collect': '交换机侧光模块采集',
    'trackside_ap.persist': '数据库保存',
  }
  return labels[value] || value || '--'
}

function reasonLabel(value: unknown): string {
  const code = String(value || '')
  const labels: Record<string, string> = {
    connect_timeout: '连接超时',
    auth_failed: '认证失败',
    command_failed: '命令执行失败',
    parse_failed: '光模块数据解析失败',
    no_optical_data: '未获取到光模块数据',
    offline: 'AP 离线',
    cancelled: '已取消',
    unexpected_error: '未知异常',
    log_write_failed: '日志写入失败',
    connection_incomplete: t('trackside.result.reason.connection_incomplete', '连接信息不完整'),
    no_device_connection: t('trackside.result.reason.no_device_connection', '未配置设备连接'),
    vendor_not_supported: t('trackside.result.reason.vendor_not_supported', '厂商暂不支持光衰采集'),
    unsupported_vendor: t('trackside.result.reason.vendor_not_supported', '厂商暂不支持光衰采集'),
    fit_ap_resource_failed: t('trackside.result.reason.fit_ap_resource_failed', 'FIT-AP 资源刷新失败'),
    no_station_switches: t('trackside.result.reason.no_station_switches', '本次无车站交换机采集目标'),
    device_collection_failed: t('trackside.result.reason.device_collection_failed', '交换机采集失败'),
    fit_ap_collection_failed: t('trackside.result.reason.fit_ap_collection_failed', 'AP 光衰采集失败'),
    switch_interface_snapshot_invalid: t('trackside.result.reason.switch_interface_snapshot_invalid', '交换机接口状态未获得本轮有效快照'),
    switch_optical_snapshot_invalid: t('trackside.result.reason.switch_optical_snapshot_invalid', '交换机光模块未获得本轮有效快照'),
  }
  return labels[code] || code
}

function logLineClass(line: { level: string; details?: Record<string, unknown> }): string {
  const status = String(line.details?.status || '').toLowerCase()
  const event = String(line.details?.event || '').toLowerCase()
  if (status === 'failed') return 'error'
  if (status === 'success') return 'success'
  if (status === 'retrying' || event === 'ap_retry_started') return 'warning'
  if (line.level.toLowerCase() === 'error') return 'error'
  if (line.level.toLowerCase() === 'warning') return 'warning'
  return 'info'
}

function logStatusLabel(line: { type: string; details?: Record<string, unknown> }): string {
  const status = String(line.details?.status || '').toLowerCase()
  const event = String(line.details?.event || '').toLowerCase()
  if (status === 'success') return '成功'
  if (status === 'failed') return '失败'
  if (status === 'retrying' || event === 'ap_retry_started') return '重试'
  if (event === 'ap_started') return '开始'
  return line.type
}

function nativeFailureMessage(action: 'open' | 'reveal', error = ''): string {
  if (error.includes('文件授权已过期')) return '文件授权已过期，请重新下载后再试'
  if (error.includes('文件授权')) return '文件授权已失效，请重新下载后再试'
  return action === 'open'
    ? '系统未能打开文件，请检查文件关联后重试'
    : '系统未能定位文件，请重新下载后再试'
}

async function runSavedAction(action: 'open' | 'reveal'): Promise<void> {
  const capabilityId = lastSavedCapability.value
  if (!capabilityId) return
  const generation = downloadGeneration
  nativeActionError.value = ''
  try {
    const adapter = getPlatformAdapter()
    const result = await (action === 'open'
      ? adapter.openPath(capabilityId)
      : adapter.showItemInFolder(capabilityId))
    if (generation !== downloadGeneration || capabilityId !== lastSavedCapability.value) return
    if (result.success) {
      ElMessage.success(action === 'open' ? '已请求系统打开文件' : '已在文件夹中定位')
      return
    }
    if (result.availability === 'MISSING') {
      clearSavedCapability()
      nativeActionError.value = '已保存的文件已不存在，请重新下载后再试'
      ElMessage.warning(nativeActionError.value)
      return
    }
    nativeActionError.value = nativeFailureMessage(action, result.error)
  } catch {
    if (generation !== downloadGeneration || capabilityId !== lastSavedCapability.value) return
    nativeActionError.value = nativeFailureMessage(action)
  }
  ElMessage.error(nativeActionError.value)
}

const openSaved = () => runSavedAction('open')
const revealSaved = () => runSavedAction('reveal')

function handleClosed(): void {
  emit('closed')
}
</script>

<template>
  <component
    :is="props.inline ? ContextPanel : ElDrawer"
    v-model="detailVisible"
    :title="presentation?.title || '任务详情'"
    size="min(clamp(420px, 21vw, 520px), 94vw)"
    append-to-body
    :class="['task-detail-drawer', { 'task-inline-context': props.inline }]"
    :mode="detailVisible ? (compact ? 'compact' : 'open') : 'closed'"
    :kind="props.inline ? 'task' : undefined"
    @update:mode="changeContextMode"
    data-testid="task-detail-drawer"
    :data-source="props.source"
    @closed="handleClosed"
  >
    <div class="task-detail-content">
      <div
        v-if="store.detailLoading"
        v-loading="true"
        class="task-detail-loading"
        data-testid="task-detail-loading"
      >正在加载任务详情…</div>
      <template v-else-if="store.selected">
        <section v-if="presentation" class="task-overview" aria-label="任务概况">
          <div class="overview-status">
            <strong class="task-state" :data-tone="presentation.status.tone">{{ presentation.status.label }}</strong>
            <el-progress v-if="presentation.progress !== null && !selectedResident" :percentage="presentation.progress" />
            <span v-else-if="selectedResident">{{ residentProgressLabel(store.selected) }}</span>
          </div>
          <dl class="overview-fields">
            <div v-if="store.selected.site_name"><dt>局点</dt><dd>{{ store.selected.site_name }}</dd></div>
            <div v-if="presentation.elapsedSeconds !== null"><dt>耗时</dt><dd>{{ formatDuration(presentation.elapsedSeconds) }}</dd></div>
            <div v-if="store.selected.started_time" class="wide">
              <dt>执行时间</dt>
              <dd :title="taskDateTimeTitle(store.selected.started_time)">
                {{ formatTaskDateTime(store.selected.started_time) }}<template v-if="store.selected.finished_time"> – {{ formatTaskDateTime(store.selected.finished_time) }}</template>
              </dd>
            </div>
            <div v-if="taskDevices.length" class="wide">
              <dt>执行设备</dt>
              <dd class="task-device-list">
                <div v-for="device in visibleTaskDevices" :key="device.id || device.name">
                  <button v-if="device.linked" type="button" class="task-text-button" @click="openDeviceArchive(device.id)">{{ device.name }}</button>
                  <span v-else>{{ device.name }}</span>
                  <small v-if="device.address"> · {{ device.address }}</small>
                  <small v-if="device.status"> · {{ deviceStatusLabel(device.status) }}</small>
                </div>
                <button v-if="taskDevices.length > 3" type="button" class="task-text-button" @click="showAllDevices = !showAllDevices">{{ showAllDevices ? '收起设备' : `查看全部 ${taskDevices.length} 台设备` }}</button>
              </dd>
            </div>
          </dl>
        </section>

        <div v-if="hasTaskActions" class="association-actions" aria-label="任务操作">
          <el-button v-if="store.selected.cancellable && activeCancellation" type="danger" size="small" @click="cancelSelected">{{ queuedTask ? '取消任务' : '停止任务' }}</el-button>
          <el-button v-if="store.selected.artifact_download && !artifactUnavailable" size="small" data-testid="artifact-download-button" :disabled="artifactDownloadDisabled" @click="downloadArtifact">{{ artifactDownloadLabel }}</el-button>
          <el-button v-if="selectedNeedsAcknowledgement" size="small" :icon="Check" @click="acknowledgeSelected">{{ t('job_center.acknowledge.one', '标记为已处理') }}</el-button>
          <el-button v-if="selectedCanDismiss" size="small" :icon="Delete" @click="dismissSelected">{{ t('job_center.cleanup.dismiss', '从列表移除') }}</el-button>
          <el-button v-if="store.selected.session_id" size="small" @click="openOnlineMr(store.selected)">查看 Online MR 收集分析</el-button>
          <el-button v-if="lastSavedCapability" size="small" @click="openSaved">打开文件</el-button>
          <el-button v-if="lastSavedCapability" size="small" @click="revealSaved">打开所在目录</el-button>
        </div>

        <el-alert v-if="store.detailError" :title="store.detailError" type="error" :closable="false" show-icon />
        <el-alert
          v-if="historicalTextDamaged"
          title="该历史日志由旧版本生成，文字已经发生编码损坏；没有原始字节时无法恢复。"
          type="warning"
          :closable="false"
          show-icon
          class="detail-alert"
        />
        <el-alert
          v-if="currentTextDamaged"
          title="当前任务发生文本编码异常，请停止任务并查看应用日志。"
          type="error"
          :closable="false"
          show-icon
          class="detail-alert"
        />
        <el-alert
          v-if="unknownTextDamaged"
          title="该任务包含已损坏文字，但无法确认产生版本。"
          type="warning"
          :closable="false"
          show-icon
          class="detail-alert"
        />

        <section v-if="showPointTablePreviewResult" class="business-result">
          <div class="current-heading"><h3>点表预览结果</h3><strong>等待用户保存</strong></div>
          <div class="current-grid">
            <article><span>生成节点数</span><strong>{{ numberDetail('generated_nodes_count', numberDetail('nodes_count')) }}</strong></article>
            <article><span>当前列车</span><strong>{{ stringDetail('target_train_display', stringDetail('target_train')) }}</strong></article>
            <article class="wide"><span>结果说明</span><strong>{{ stringDetail('preview_message', '已生成点表预览，等待用户保存') }}</strong></article>
          </div>
        </section>

        <section v-if="presentation && (presentation.stats.length || presentation.failure || businessReasonRows.length || store.selected.finished_time)" class="business-result task-result">
          <h3>执行结果</h3>
          <p v-if="store.selected.status === 'COMPLETED' && presentation.status.tone === 'warning'" class="task-lifecycle">执行已完成</p>
          <div v-if="presentation.stats.length" class="task-result-stats">
            <div v-for="stat in presentation.stats" :key="stat.key"><span>{{ stat.label }}</span> <strong>{{ stat.value }}</strong></div>
          </div>
          <p v-if="presentation.failure?.summary" class="task-failure">{{ presentation.failure.summary }}</p>
          <p v-else-if="store.selected.status === 'COMPLETED' && presentation.status.tone === 'success'">执行成功</p>
          <details v-if="presentation.failure?.details.length || failedTaskDevices.length || businessReasonRows.length">
            <summary>查看失败详情</summary>
            <ul v-if="failedTaskDevices.length" class="task-failure-list">
              <li v-for="device in failedTaskDevices" :key="device.id || device.name">{{ device.name }}<template v-if="device.reason"> · {{ device.reason }}</template></li>
            </ul>
            <ul v-if="businessReasonRows.length" class="task-failure-list"><li v-for="row in businessReasonRows" :key="row.category + row.key">{{ row.category }} · {{ row.label }} {{ row.count }}</li></ul>
            <p v-for="line in presentation.failure?.details" :key="line">{{ line }}</p>
          </details>
        </section>

        <section v-if="showWpsRemoteTask" class="business-result">
          <div class="current-heading"><h3>WPS 远端任务</h3><strong>{{ selectedDetails.remote_task_status || 'UNKNOWN' }}</strong></div>
          <div class="current-grid">
            <article><span>Remote Task ID</span><strong>{{ selectedDetails.remote_task_id_masked }}</strong></article>
            <article><span>任务类型</span><strong>{{ selectedDetails.remote_task_type || '--' }}</strong></article>
            <article><span>提交时间</span><strong>{{ formatTaskDateTime(String(selectedDetails.remote_task_submitted_at || '')) }}</strong></article>
            <article><span>最近查询</span><strong>{{ formatTaskDateTime(String(selectedDetails.remote_task_last_polled_at || '')) }}</strong></article>
          </div>
        </section>

        <section v-if="wpsTargetResults.length" class="business-result">
          <div class="current-heading"><h3>WPS 子目标结果</h3><strong>{{ selectedBusinessStatus || store.selected.status }}</strong></div>
          <div v-for="target in wpsTargetResults" :key="String(target.target_batch_id || target.target_code)" class="current-grid">
            <article><span>目标</span><strong>{{ target.target_name || target.target_code }}</strong></article>
            <article><span>状态</span><strong>{{ target.status || '--' }}</strong></article>
            <article><span>错误码</span><strong>{{ target.error_code || '--' }}</strong></article>
            <article><span>失败操作</span><strong>{{ target.failed_operation || '--' }}</strong></article>
            <article><span>格式告警</span><strong>{{ target.format_warning_count || 0 }}</strong></article>
            <article><span>远端任务</span><strong>{{ target.remote_task_id_masked || '--' }}</strong></article>
            <article><span>远端状态</span><strong>{{ target.remote_task_status || '--' }}</strong></article>
            <article><span>提交时间</span><strong>{{ formatTaskDateTime(String(target.remote_task_submitted_at || '')) }}</strong></article>
            <article><span>最近查询</span><strong>{{ formatTaskDateTime(String(target.remote_task_last_polled_at || '')) }}</strong></article>
            <article class="wide"><span>消息</span><strong>{{ target.message || '--' }}</strong></article>
            <article v-if="formatWarningSummary(target)" class="wide"><span>格式告警详情</span><strong>{{ formatWarningSummary(target) }}</strong></article>
            <article v-for="item in formatResultRows(target)" :key="item.key" :class="{ wide: Boolean(item.examples) }">
              <span>{{ item.label }}</span>
              <strong>{{ item.value }}<small v-if="item.examples">{{ item.examples }}</small></strong>
            </article>
          </div>
        </section>

        <section v-if="showCurrentProcessing" class="current-processing">
          <div class="current-heading">
            <h3>当前处理</h3>

          </div>
          <div class="current-grid">
            <article><span>当前阶段</span><strong>{{ currentPhaseLabel }}</strong></article>
            <article><span>当前 AP</span><strong>{{ stringDetail('ap_name') }}</strong></article>
            <article><span>AP IP</span><strong>{{ stringDetail('ap_ip') }}</strong></article>
            <article><span>归属站点</span><strong>{{ stringDetail('station') }}</strong></article>
            <article><span>当前轮次</span><strong>第 {{ numberDetail('round', 1) }} 轮</strong></article>
            <article><span>AP 进度</span><strong>{{ currentApProgress }}</strong></article>
            <article><span>成功 / 失败</span><strong>{{ numberDetail('success_count') }} / {{ numberDetail('failed_count') }}</strong></article>
            <article><span>并发 / 已运行</span><strong>{{ numberDetail('effective_concurrency') || '--' }} / {{ formatDuration(store.selected.duration_seconds) }}</strong></article>
            <article v-if="selectedDetails.reason_code || selectedDetails.error_message" class="wide danger">
              <span>失败原因</span>
              <strong>{{ reasonLabel(selectedDetails.reason_code) || stringDetail('error_message') }}</strong>
            </article>
          </div>
        </section>

        <el-alert
          v-if="artifactUnavailable"
          data-testid="artifact-unavailable-alert"
          :title="artifactUnavailableMessage"
          :type="store.selected.artifact_availability === 'INVALID' ? 'error' : 'warning'"
          :closable="false"
          show-icon
          class="native-action-error"
        />
        <el-alert v-if="nativeActionError" :title="nativeActionError" type="error" :closable="false" show-icon class="native-action-error" />

        <TaskDetailLogs
          :key="store.selected.id"
          v-model:following="followLatestLogs"
          v-model:query="logQuery"
          v-model:level="logLevel"
          v-model:device="logDeviceFilter"
          :lines="filteredLogs"
          :total="displayedLogs.length"
          :finished-time="store.selected.finished_time"
          :error="historyError || store.logError"
          :message="store.logMessage"
          :expanded="store.logsExpanded"
          :devices="logDeviceOptions"
          :has-older="hasOlderLogs"
          :loading-older="loadingOlderLogs"
          :browsing-history="browsingHistory"
          :line-tone="logLineClass"
          :line-label="logStatusLabel"
          :line-device="logDevice"
          :reason-label="reasonLabel"
          @update:expanded="store.setLogsExpanded"
          @copy-filtered="copyVisibleLogs"
          @copy-all="copyAllLogs"
          @load-older="loadOlderLogs"
        />
        <details v-if="advancedFields.length" class="task-advanced">
          <summary>高级信息</summary>
          <button type="button" class="task-text-button" @click="copyText(advancedFields.map(field => field.label + '：' + field.value).join('\n'), '已复制高级信息')">复制全部</button>
          <dl>
            <div v-for="field in advancedFields" :key="field.label">
              <dt>{{ field.label }} <button type="button" class="task-text-button" :aria-label="'复制' + field.label" @click="copyText(field.value, '已复制')">复制</button></dt>
              <dd>{{ field.value }}</dd>
            </div>
          </dl>
          <button v-if="store.selected.session_id" type="button" class="task-text-button" @click="copyText(acceptanceCommand(store.selected), '验收命令已复制')">复制验收命令</button>
        </details>
      </template>
      <el-result
        v-else-if="store.detailError"
        icon="error"
        title="任务详情加载失败"
        :sub-title="store.detailError"
      />
      <el-empty v-else description="未找到任务详情" />
    </div>
  </component>
</template>

<style scoped>
:global(.task-detail-drawer .el-drawer__body) {
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow-y: auto;
}
.task-detail-content {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 100%;
}
.task-detail-loading { display: grid; min-height: 180px; place-items: center; color: var(--nc-text-secondary); }
.task-detail-content { min-width: 0; gap: 12px; overflow-wrap: anywhere; }
.task-overview { display: grid; gap: 12px; padding: 12px; background: var(--nc-bg-muted); border-radius: var(--nc-radius-md); }
.overview-status { display: flex; align-items: center; gap: 12px; }
.overview-status .el-progress { flex: 1; min-width: 0; }
.task-state { padding: 3px 8px; border-radius: var(--nc-radius-sm); background: var(--nc-bg-elevated); font-size: 12px; }
.task-state[data-tone='success'] { color: var(--el-color-success); }
.task-state[data-tone='warning'] { color: var(--el-color-warning); }
.task-state[data-tone='danger'] { color: var(--el-color-danger); }
.task-state[data-tone='info'] { color: var(--el-color-primary); }
.overview-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 16px; margin: 0; }
.overview-fields .wide { grid-column: 1 / -1; }
.overview-fields dt, .task-advanced dt { color: var(--nc-text-secondary); font-size: 12px; }
.overview-fields dd, .task-advanced dd { margin: 2px 0 0; }
.task-text-button { border: 0; padding: 0; background: transparent; color: var(--el-color-primary); cursor: pointer; text-align: start; }
.task-text-button:hover { text-decoration: underline; }
.task-device-list small { color: var(--nc-text-secondary); }
.task-result h3 { margin: 0 0 8px; font-size: 15px; }
.task-result p { margin: 8px 0; white-space: pre-wrap; }
.task-result-stats { display: flex; flex-wrap: wrap; gap: 6px 12px; }
.task-failure { color: var(--nc-text-code-danger); }
.task-failure-list { padding-inline-start: 18px; }
.task-advanced { padding-block: 8px; border-top: 1px solid var(--nc-divider); }
.task-advanced summary, .task-result summary { cursor: pointer; }
.task-advanced dl { display: grid; gap: 8px; margin: 12px 0; }
.task-advanced dd { white-space: pre-wrap; }
.detail-alert { margin: 0 0 15px; }
.current-processing, .business-result { margin-top: 18px; padding-top: 16px; border-top: 1px solid var(--nc-divider); }
.current-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.current-heading h3 { margin: 0; font-size: 15px; }
.current-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-top: 12px; }
.current-grid article { min-width: 0; padding: 10px 12px; background: var(--nc-bg-muted); border: 1px solid var(--nc-border); border-radius: 8px; }
.current-grid article.wide { grid-column: span 2; }
.current-grid article.danger { border-color: var(--nc-danger); }
.current-grid span { display: block; color: var(--nc-text-secondary); font-size: 12px; }
.current-grid strong { display: block; margin-top: 5px; overflow-wrap: anywhere; color: var(--nc-text-primary); font-size: 13px; font-weight: 600; }
.current-grid strong small { display: block; margin-top: 5px; color: var(--nc-text-secondary); font-size: 12px; font-weight: 400; }
.business-reasons { display: grid; gap: 8px; margin: 12px 0 0; padding: 0; list-style: none; }
.business-reasons li { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 8px 12px; background: var(--nc-bg-muted); border: 1px solid var(--nc-border); border-radius: 8px; }
.business-reasons span { color: var(--nc-text-secondary); font-size: 12px; }
.association-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.association-actions :deep(.el-button + .el-button) { margin-inline-start: 0; }
.native-action-error { margin-top: 12px; }
code { overflow-wrap: anywhere; font-family: Consolas, "Microsoft YaHei", monospace; }
@media (max-width: 1200px) {
  .current-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
