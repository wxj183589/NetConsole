<script setup lang="ts">
import ContextPanel from '../../components/workspace/ContextPanel.vue'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { useRouter } from 'vue-router'
import { ElDrawer, ElMessage, ElMessageBox } from 'element-plus'
import 'element-plus/theme-chalk/el-drawer.css'
import { Check, CopyDocument, Delete } from '@element-plus/icons-vue'

import NcStatusTag from '../../components/NcStatusTag.vue'
import { useTaskStore } from '../../stores/tasks'
import type { TaskItem } from '../../types/task'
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
const logContainer = ref<HTMLElement | null>(null)
const logQuery = ref('')
const logLevel = ref('')
const filteredLogs = computed(() => {
  const query = logQuery.value.trim().toLocaleLowerCase()
  return store.logs.filter(line =>
    (!logLevel.value || logLineClass(line) === logLevel.value) &&
    (!query || [line.message, line.type, line.source, logDevice(line)]
      .some(value => value.toLocaleLowerCase().includes(query))),
  )
})

function logDevice(line: { details?: Record<string, unknown> }): string {
  return String(line.details?.device_name || line.details?.device_uuid || line.details?.device_id || '')
}

function highlightLog(message: string): [string, string, string] {
  const query = logQuery.value.trim()
  const index = query ? message.toLocaleLowerCase().indexOf(query.toLocaleLowerCase()) : -1
  if (index < 0) return [message, '', '']
  return [message.slice(0, index), message.slice(index, index + query.length), message.slice(index + query.length)]
}

function copyVisibleLogs(): Promise<void> {
  const text = filteredLogs.value.map(line =>
    [formatTaskDateTime(line.time), logDevice(line), line.level, line.type, line.message].join(' '),
  ).join('\n')
  return copyText(text, '已复制筛选日志')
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
const showCurrentProcessing = computed(() => {
  const details = selectedDetails.value
  const phase = String(details.phase || '')
  const event = String(details.event || '')
  return phase === 'fit_ap_optical' || event.startsWith('ap_') || Boolean(details.ap_name || details.ap_ip)
})
const currentPhaseLabel = computed(() => phaseLabel(String(selectedDetails.value.phase || store.selected?.stage || '')))
const currentApProgress = computed(() => {
  const completed = numberDetail('fit_ap_completed', numberDetail('completed', 0))
  const total = numberDetail('fit_ap_total', numberDetail('total', 0))
  return total ? `${completed} / ${total}` : '--'
})
const tracksideConcurrencySummary = computed(() => {
  if (store.selected?.type !== 'trackside_ap_optical_update') return null
  const requested = finiteDetail('requested_concurrency')
  const effective = finiteDetail('effective_concurrency')
  const platformLimit = finiteDetail('platform_concurrency_limit')
  const fitApEffective = finiteDetail('fit_ap_effective_concurrency')
  if (requested === null && effective === null && platformLimit === null && fitApEffective === null) return null
  return { requested, effective, platformLimit, fitApEffective }
})
const selectedBusinessStatus = computed(() => (
  String(store.selected?.business_status || selectedDetails.value.status || '').toUpperCase()
))
const showTracksideBusinessResult = computed(() => (
  store.selected?.type === 'trackside_ap_optical_update'
  && ['COMPLETED', 'FAILED', 'CANCELLED'].includes(store.selected.status)
  && ['SUCCESS', 'PARTIAL_SUCCESS', 'FAILED', 'WARNING', 'NO_TARGET', 'NO_EFFECTIVE_TARGET', 'CANCELLED'].includes(selectedBusinessStatus.value)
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
const businessStatusLabel = computed(() => ({
  SUCCESS: t('job_center.business_result.success', '成功'),
  SUCCESS_WITH_WARNINGS: t('job_center.business_result.warning', '成功（含格式告警）'),
  PARTIAL_SUCCESS: t('job_center.business_result.partial_success', '部分成功'),
  FAILED: t('job_center.business_result.failed', '失败'),
  WARNING: t('job_center.business_result.warning', '告警'),
  NO_TARGET: t('job_center.business_result.no_target', '未找到目标'),
  NO_EFFECTIVE_TARGET: t('job_center.business_result.no_effective_target', '无有效目标'),
  CANCELLED: t('job_center.business_result.cancelled', '已取消'),
}[selectedBusinessStatus.value] || selectedBusinessStatus.value))
const selectedBusinessCounts = computed(() => {
  const task = store.selected
  if (!task) return '--'
  return [
    `${t('job_center.business_result.success', '成功')} ${task.success_count ?? numberDetail('success_count')}`,
    `${t('job_center.business_result.failed', '失败')} ${task.failed_count ?? numberDetail('failed_count')}`,
    `${t('job_center.business_result.skipped_reason', '跳过')} ${task.skipped_count ?? numberDetail('actionable_skipped_count')}`,
    `${t('job_center.business_result.warning', '告警')} ${task.warning_count ?? numberDetail('warning_count')}`,
  ].join(' / ')
})
const selectedPrimaryFailureReason = computed(() => String(
  store.selected?.primary_failure_reason
  || selectedDetails.value.primary_failure_reason
  || selectedDetails.value.failure_reason
  || '',
))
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
const businessFailures = computed(() => {
  const failures = selectedDetails.value.failures
  if (!Array.isArray(failures)) return []
  return failures.filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object'))
})
const businessLogSummaryLines = computed(() => {
  if (!showTracksideBusinessResult.value) return []
  const lines: Array<{ key: string; label: string; value: string; tone: 'warning' | 'error' | 'info' }> = []
  const status = businessStatusLabel.value
  const success = numberDetail('success_count')
  const failed = numberDetail('failed_count')
  const actionableSkipped = numberDetail('actionable_skipped_count', numberDetail('skipped_count'))
  const ignoredSkipped = numberDetail('ignored_skipped_count')
  const warning = numberDetail('warning_count')
  lines.push({
    key: 'business-summary',
    label: '业务结果',
    value: `${status}：成功 ${success} / 失败 ${failed} / 未执行 ${actionableSkipped} / 不适用 ${ignoredSkipped} / 告警 ${warning}`,
    tone: selectedBusinessStatus.value === 'PARTIAL_SUCCESS' || actionableSkipped > 0 || warning > 0
      ? 'warning'
      : selectedBusinessStatus.value === 'FAILED'
        ? 'error'
        : 'info',
  })
  const skippedReasons = businessReasonRows.value.filter((row) => row.category === t('job_center.business_result.skipped_reason', '跳过'))
  if (actionableSkipped > 0 || skippedReasons.length) {
    const reasonText = skippedReasons.length
      ? skippedReasons.map((row) => `${row.label} ${row.count}`).join(' / ')
      : '--'
    lines.push({
      key: 'not-executed-summary',
      label: '未执行摘要',
      value: `未执行 ${actionableSkipped}：${reasonText}`,
      tone: 'warning',
    })
  }
  const failureReasons = businessReasonRows.value.filter((row) => row.category === t('job_center.business_result.failure_reason', '失败'))
  if (failed > 0 || failureReasons.length) {
    const reasonText = failureReasons.length
      ? failureReasons.map((row) => `${row.label} ${row.count}`).join(' / ')
      : selectedPrimaryFailureReason.value || '--'
    lines.push({
      key: 'failure-summary',
      label: '失败摘要',
      value: `失败 ${failed}：${reasonText}`,
      tone: 'error',
    })
  }
  return lines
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
  followLatestLogs.value = true
})
watch(() => filteredLogs.value.at(-1)?.sequence, () => {
  if (!followLatestLogs.value) return
  void nextTick(() => {
    const target = logContainer.value
    if (target) target.scrollTop = target.scrollHeight
  })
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
    await navigator.clipboard.writeText(value)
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
  clearSavedCapability()
  try { await store.requestCancel(); ElMessage.success('已请求停止任务') }
  catch (cause) { ElMessage.error(cause instanceof Error ? cause.message : '停止任务失败') }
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

function finiteDetail(key: string): number | null {
  const value = Number(selectedDetails.value[key])
  return Number.isFinite(value) ? value : null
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

function handleLogScroll(): void {
  const target = logContainer.value
  if (!target) return
  followLatestLogs.value = target.scrollHeight - target.scrollTop - target.clientHeight < 24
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
    title="任务详情"
    size="min(820px, 94vw)"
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
        <div class="detail-heading">
          <div><h2>{{ store.selected.name }}</h2><p>{{ store.selected.id }}</p></div>
          <div class="detail-status">
            <NcStatusTag :status="store.selected.status" />
            <strong v-if="showTracksideBusinessResult">{{ t('job_center.business_result.label', '业务结果') }}：{{ businessStatusLabel }}</strong>
          </div>
        </div>

        <el-alert v-if="store.detailError" :title="store.detailError" type="error" :closable="false" show-icon />
        <details v-if="store.selected.error_summary" class="detail-alert">
          <summary>{{ store.selected.status === 'FAILED' ? '任务执行失败' : '任务有异常记录' }}</summary>
          <pre>{{ store.selected.error_summary }}</pre>
        </details>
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

        <el-descriptions :column="props.inline ? 1 : 2" border>
          <el-descriptions-item label="任务类型">{{ store.selected.type }}</el-descriptions-item>
          <el-descriptions-item label="状态 / 阶段">{{ store.selected.lifecycle_status || store.selected.status }} / {{ store.selected.phase || '--' }}</el-descriptions-item>
          <el-descriptions-item v-if="selectedBusinessStatus" :label="t('job_center.business_result.label', '业务结果')">{{ businessStatusLabel }}</el-descriptions-item>
          <el-descriptions-item v-if="selectedBusinessStatus" :label="t('job_center.business_result.counts', '成功 / 失败 / 跳过 / 告警')">{{ selectedBusinessCounts }}</el-descriptions-item>
          <template v-if="tracksideConcurrencySummary">
            <el-descriptions-item :label="t('job_center.concurrency.requested', '请求并发')">{{ tracksideConcurrencySummary.requested ?? '--' }}</el-descriptions-item>
            <el-descriptions-item :label="t('job_center.concurrency.effective', '实际并发')">{{ tracksideConcurrencySummary.effective ?? '--' }}</el-descriptions-item>
            <el-descriptions-item v-if="tracksideConcurrencySummary.platformLimit !== null" :label="t('job_center.concurrency.platform_limit', '平台安全上限')">{{ tracksideConcurrencySummary.platformLimit }}</el-descriptions-item>
            <el-descriptions-item v-if="tracksideConcurrencySummary.fitApEffective !== null" :label="t('job_center.concurrency.fit_ap_effective', 'FIT-AP 实际并发')">{{ tracksideConcurrencySummary.fitApEffective }}</el-descriptions-item>
          </template>
          <el-descriptions-item v-if="selectedPrimaryFailureReason" :label="t('job_center.business_result.primary_failure_reason', '主要失败原因')" :span="props.inline ? 1 : 2">{{ selectedPrimaryFailureReason }}</el-descriptions-item>
          <el-descriptions-item label="进度">
            <template v-if="selectedResident">{{ residentProgressLabel(store.selected) }}</template>
            <template v-else-if="store.selected.total">{{ store.selected.current ?? '—' }} / {{ store.selected.total }} · {{ store.selected.progress }}%</template>
            <template v-else-if="store.selected.progress_mode === 'indeterminate'">{{ store.selected.current ?? '—' }}</template>
            <template v-else>{{ store.selected.progress }}%</template>
          </el-descriptions-item>
          <el-descriptions-item label="Owner / 执行端">{{ store.selected.owner || '--' }} / {{ store.selected.executor }}</el-descriptions-item>
          <el-descriptions-item :label="t('job_center.provenance.trigger_source', '触发来源')">{{ taskTriggerSourceLabel(store.selected.trigger_source) }}</el-descriptions-item>
          <el-descriptions-item v-if="store.selected.parent_task_id" :label="t('job_center.provenance.parent_task', '父任务')"><code>{{ store.selected.parent_task_id }}</code></el-descriptions-item>
          <el-descriptions-item v-if="store.selected.retry_of_task_id" :label="t('job_center.provenance.retry_of', '重试来源')"><code>{{ store.selected.retry_of_task_id }}</code></el-descriptions-item>
          <el-descriptions-item v-if="store.selected.recovery_source" :label="t('job_center.provenance.recovery_source', '恢复来源')">{{ store.selected.recovery_source }}</el-descriptions-item>
          <el-descriptions-item label="局点">{{ store.selected.site_name || '--' }}</el-descriptions-item>
          <el-descriptions-item label="设备">{{ store.selected.device_name || '--' }}（{{ store.selected.device_id || '--' }}）</el-descriptions-item>
          <el-descriptions-item label="MR">{{ store.selected.mr_name || '--' }}</el-descriptions-item>
          <el-descriptions-item label="Agent">{{ store.selected.agent || '--' }}</el-descriptions-item>
          <el-descriptions-item label="创建时间" :title="taskDateTimeTitle(store.selected.created_time)">{{ formatTaskDateTime(store.selected.created_time) }}</el-descriptions-item>
          <el-descriptions-item label="开始时间" :title="taskDateTimeTitle(store.selected.started_time)">{{ formatTaskDateTime(store.selected.started_time) }}</el-descriptions-item>
          <el-descriptions-item label="结束时间" :title="taskDateTimeTitle(store.selected.finished_time)">{{ formatTaskDateTime(store.selected.finished_time) }}</el-descriptions-item>
          <el-descriptions-item label="更新时间" :title="taskDateTimeTitle(store.selected.updated_time)">{{ formatTaskDateTime(store.selected.updated_time) }}</el-descriptions-item>
          <el-descriptions-item label="过期时间" :title="taskDateTimeTitle(store.selected.expires_at || '')">{{ formatTaskDateTime(store.selected.expires_at || '') }}</el-descriptions-item>
          <el-descriptions-item label="处理时间" :title="taskDateTimeTitle(store.selected.acknowledged_at || '')">{{ formatTaskDateTime(store.selected.acknowledged_at || '') }}</el-descriptions-item>
          <el-descriptions-item v-if="store.selected.text_integrity_updated_at" label="恢复校验时间" :title="taskDateTimeTitle(store.selected.text_integrity_updated_at)">{{ formatTaskDateTime(store.selected.text_integrity_updated_at) }}</el-descriptions-item>
          <el-descriptions-item label="持续时间">{{ formatDuration(store.selected.duration_seconds) }}</el-descriptions-item>
          <el-descriptions-item label="Mapping">{{ store.selected.mapping_state || '--' }}</el-descriptions-item>
          <el-descriptions-item label="错误码">{{ store.selected.error_code || '--' }}</el-descriptions-item>
          <el-descriptions-item label="消息">{{ store.selected.message || '--' }}</el-descriptions-item>
          <template v-if="selectedDetails.reason || selectedDetails.stream || selectedDetails.frame_bytes !== undefined || selectedDetails.worker_exit_code !== undefined">
            <el-descriptions-item label="Worker 终止原因">{{ stringDetail('reason') || '--' }}</el-descriptions-item>
            <el-descriptions-item label="Worker 输出流">{{ stringDetail('stream') || '--' }}</el-descriptions-item>
            <el-descriptions-item label="协议帧大小">{{ selectedDetails.frame_bytes ?? '--' }}</el-descriptions-item>
            <el-descriptions-item label="协议帧上限">{{ selectedDetails.max_frame_bytes ?? '--' }}</el-descriptions-item>
            <el-descriptions-item label="Worker 退出码">{{ selectedDetails.worker_exit_code ?? '--' }}</el-descriptions-item>
            <el-descriptions-item label="数据是否已持久化">{{ selectedDetails.data_persisted === true ? '是' : selectedDetails.data_persisted === false ? '否' : '未知' }}</el-descriptions-item>
          </template>
          <el-descriptions-item label="Session ID" :span="props.inline ? 1 : 2"><code>{{ store.selected.session_id || '--' }}</code></el-descriptions-item>
          <template v-if="store.selected.type === 'ac_mesh_link_refresh'">
            <el-descriptions-item label="Mesh-Link 快照 ID">{{ store.selected.snapshot_id ?? '--' }}</el-descriptions-item>
            <el-descriptions-item label="链路记录数">{{ store.selected.records_count ?? '--' }}</el-descriptions-item>
            <el-descriptions-item label="Parser">{{ store.selected.parser_version || '--' }}</el-descriptions-item>
          </template>
          <template v-if="store.selected.type === 'web_export_trackside_ap_business'">
            <el-descriptions-item label="数据快照时间">{{ formatTaskDateTime(stringDetail('snapshot_created_at')) }}</el-descriptions-item>
            <el-descriptions-item label="导出行数">{{ numberDetail('row_count') }}</el-descriptions-item>
            <el-descriptions-item label="业务 Revision"><code>{{ stringDetail('business_revision') || '--' }}</code></el-descriptions-item>
            <el-descriptions-item label="快照 ID"><code>{{ stringDetail('snapshot_id') || '--' }}</code></el-descriptions-item>
          </template>
          <template v-if="selectedResident">
            <el-descriptions-item label="连接状态">{{ stringDetail('connection_state') }}</el-descriptions-item>
            <el-descriptions-item label="轮询间隔">{{ numberDetail('poll_interval_seconds') }} 秒</el-descriptions-item>
            <el-descriptions-item label="轮询 / 成功 / 失败">
              {{ numberDetail('poll_count') }} / {{ numberDetail('success_count') }} / {{ numberDetail('failure_count') }}
            </el-descriptions-item>
            <el-descriptions-item label="重连 / 连续失败">
              {{ numberDetail('reconnect_count') }} / {{ numberDetail('consecutive_failures') }}
            </el-descriptions-item>
            <el-descriptions-item label="最近成功">{{ formatTaskDateTime(stringDetail('last_success_at', '')) }}</el-descriptions-item>
            <el-descriptions-item label="下次轮询">{{ formatTaskDateTime(stringDetail('next_poll_at', '')) }}</el-descriptions-item>
            <el-descriptions-item label="最近快照">
              {{ stringDetail('latest_snapshot_id') }} · {{ numberDetail('latest_snapshot_record_count') }} 条
            </el-descriptions-item>
            <el-descriptions-item label="心跳">{{ formatTaskDateTime(stringDetail('heartbeat_at', '')) }}</el-descriptions-item>
            <el-descriptions-item v-if="selectedDetails.last_error_message" label="最近异常" :span="props.inline ? 1 : 2">
              {{ stringDetail('last_error_message') }}
            </el-descriptions-item>
          </template>
        </el-descriptions>

        <section v-if="showPointTablePreviewResult" class="business-result">
          <div class="current-heading"><h3>点表预览结果</h3><strong>等待用户保存</strong></div>
          <div class="current-grid">
            <article><span>生成节点数</span><strong>{{ numberDetail('generated_nodes_count', numberDetail('nodes_count')) }}</strong></article>
            <article><span>当前列车</span><strong>{{ stringDetail('target_train_display', stringDetail('target_train')) }}</strong></article>
            <article class="wide"><span>结果说明</span><strong>{{ stringDetail('preview_message', '已生成点表预览，等待用户保存') }}</strong></article>
          </div>
        </section>

        <section v-if="showTracksideBusinessResult" class="business-result">
          <div class="current-heading">
            <h3>{{ t('job_center.business_result.label', '业务结果') }}</h3>
            <strong>{{ t('job_center.business_result.task_state', '任务状态') }}：{{ store.selected.status === 'COMPLETED' ? t('job_center.business_result.task_completed', '已完成') : store.selected.status }} · {{ businessStatusLabel }}</strong>
          </div>
          <div class="current-grid">
            <article><span>{{ t('job_center.business_result.success', '成功') }}</span><strong>{{ numberDetail('success_count') }}</strong></article>
            <article><span>{{ t('job_center.business_result.failed', '失败') }}</span><strong>{{ numberDetail('failed_count') }}</strong></article>
            <article><span>{{ t('job_center.business_result.not_executed', '未执行') }}</span><strong>{{ numberDetail('actionable_skipped_count') }}</strong></article>
            <article><span>{{ t('job_center.business_result.ignored', '不适用 / 已忽略') }}</span><strong>{{ numberDetail('ignored_skipped_count') }}</strong></article>
          </div>
          <ul v-if="businessReasonRows.length" class="business-reasons">
            <li v-for="row in businessReasonRows" :key="`${row.category}:${row.key}`">
              <span>{{ row.category }} · {{ row.label }}</span><strong>{{ row.count }}</strong>
            </li>
          </ul>
          <ul v-if="businessFailures.length" class="business-reasons business-failure-details">
            <li v-for="(failure, index) in businessFailures" :key="`${String(failure.device_uuid || failure.device_name || 'failure')}:${index}`">
              <span>{{ failure.target_type || '目标' }} · {{ failure.device_name || failure.device_uuid || '--' }} · {{ failure.host || '--' }} · {{ failure.stage || '--' }}</span>
              <strong>{{ failure.exception_type || 'Error' }}：{{ failure.message || '--' }}（{{ failure.duration_ms ?? 0 }} ms）</strong>
            </li>
          </ul>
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
            <NcStatusTag :status="store.selected.status" />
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

        <div v-if="store.selected.session_id" class="association-actions">
          <el-button type="primary" @click="openOnlineMr(store.selected)">查看 Online MR 收集分析</el-button>
          <el-button :icon="CopyDocument" @click="copyText(store.selected.session_id, 'Session ID 已复制')">复制 Session ID</el-button>
          <el-button :icon="CopyDocument" @click="copyText(acceptanceCommand(store.selected), '验收命令已复制')">复制验收命令</el-button>
        </div>
        <div class="association-actions">
          <el-tooltip :content="store.selected.cancel_reason" :disabled="store.selected.cancellable"><span><el-button type="danger" :disabled="!store.selected.cancellable" @click="cancelSelected">停止 / 取消</el-button></span></el-tooltip>
          <el-tooltip :content="store.selected.retry_reason" :disabled="store.selected.retryable"><span><el-button :disabled="!store.selected.retryable">重试</el-button></span></el-tooltip>
          <el-tooltip v-if="!artifactUnavailable" :content="store.selected.artifact_reason" :disabled="Boolean(store.selected.artifact_download)"><span><el-button data-testid="artifact-download-button" :disabled="artifactDownloadDisabled" @click="downloadArtifact">{{ artifactDownloadLabel }}</el-button></span></el-tooltip>
          <el-button
            v-if="selectedNeedsAcknowledgement"
            :icon="Check"
            @click="acknowledgeSelected"
          >{{ t('job_center.acknowledge.one', '标记为已处理') }}</el-button>
          <el-tooltip
            content="失败或告警任务需先标记为已处理；活动任务不能移除"
            :disabled="selectedCanDismiss"
          >
            <span>
              <el-button
                :icon="Delete"
                :disabled="!selectedCanDismiss"
                @click="dismissSelected"
              >{{ t('job_center.cleanup.dismiss', '从列表移除') }}</el-button>
            </span>
          </el-tooltip>
          <template v-if="lastSavedCapability">
            <el-button @click="openSaved">打开文件</el-button>
            <el-button @click="revealSaved">打开所在目录</el-button>
          </template>
        </div>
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

        <section class="log-section">
          <div class="log-heading">
            <div><h3>{{ store.selected.finished_time ? '历史日志' : '实时日志' }}</h3><p>最近 {{ store.logs.length }} 条 · 上限 300</p></div>
            <div class="log-actions">
              <el-switch v-model="followLatestLogs" active-text="跟随最新" inactive-text="暂停跟随" />
              <el-button @click="store.setLogsExpanded(!store.logsExpanded)">{{ store.logsExpanded ? '隐藏日志' : '显示日志' }}</el-button>
            </div>
          </div>
          <template v-if="store.logsExpanded">
            <el-alert v-if="store.logError" :title="store.logError" type="error" :closable="false" show-icon />
            <div class="log-actions log-filters">
              <el-input v-model="logQuery" placeholder="搜索消息、阶段或设备" aria-label="搜索任务日志" clearable />
              <select :value="logLevel" aria-label="日志级别" @change="logLevel = ($event.target as HTMLSelectElement).value">
                <option value="">全部级别</option>
                <option value="error">错误</option>
                <option value="warning">警告</option>
                <option value="success">成功</option>
                <option value="info">信息</option>
              </select>
              <el-button :disabled="!filteredLogs.length" @click="copyVisibleLogs">复制</el-button>
            </div>
            <div ref="logContainer" class="task-log" @scroll="handleLogScroll">
              <div v-for="line in filteredLogs" :key="line.sequence" :class="['log-line', logLineClass(line)]">
                <time :title="taskDateTimeTitle(line.time)">{{ formatTaskDateTime(line.time) }}</time><span :title="line.type">{{ logStatusLabel(line) }}</span><p><strong v-if="logDevice(line)">{{ logDevice(line) }} · </strong><template v-for="(part, index) in highlightLog(line.message)" :key="index"><mark v-if="index === 1 && part">{{ part }}</mark><template v-else>{{ part }}</template></template><small v-if="line.details?.reason_code"> · {{ reasonLabel(line.details.reason_code) }}</small></p>
              </div>
              <div v-for="line in businessLogSummaryLines" :key="line.key" :class="['log-line', 'business-log-summary', line.tone]">
                <time :title="taskDateTimeTitle(store.selected.finished_time)">{{ formatTaskDateTime(store.selected.finished_time) }}</time><span>{{ line.label }}</span><p>{{ line.value }}</p>
              </div>
              <el-empty v-if="store.logs.length && !filteredLogs.length" description="暂无匹配日志" :image-size="68" />
              <el-empty v-if="!store.logs.length && !store.logError" :description="store.logMessage || '暂无日志'" :image-size="68" />
            </div>
          </template>
        </section>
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
.detail-heading h2, .log-heading h3 { margin: 0; }
.detail-heading p, .log-heading p { margin: 5px 0 0; color: var(--nc-text-secondary); font-size: 12px; }
.detail-heading { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 16px; }
.task-inline-context .task-detail-content { overflow-wrap: anywhere; }
.task-inline-context .detail-heading { flex-wrap: wrap; gap: 8px; }
.detail-status { display: flex; align-items: center; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }
.detail-status strong { color: var(--nc-text-primary); font-size: 13px; }
.detail-alert { margin: 0 0 15px; }
.current-processing, .business-result { margin-top: 18px; padding-top: 16px; border-top: 1px solid var(--nc-divider); }
.current-heading, .log-actions { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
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
.association-actions { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 16px; }
.native-action-error { margin-top: 12px; }
.log-section { display: flex; flex: 1 1 auto; flex-direction: column; min-height: 0; margin-top: 22px; }
.log-heading { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 12px; }
.log-actions { flex-wrap: wrap; }
.log-filters { margin-bottom: 8px; justify-content: flex-start; }
.log-filters .el-input { flex: 1; min-width: 135px; }
.log-filters select { color: var(--nc-text-primary); background: var(--nc-bg-muted); border: 1px solid var(--nc-border); border-radius: 4px; padding: 5px; }
.task-log { flex: 0 0 auto; resize: vertical; height: 290px; min-height: 160px; max-height: 65vh; padding: 12px; overflow: auto; color: var(--nc-text-code); background: var(--nc-bg-code); border-radius: 8px; font: 12px/1.55 Consolas, "Microsoft YaHei", monospace; }
.log-line { display: grid; grid-template-columns: 155px 90px 1fr; gap: 10px; padding: 4px 2px; border-bottom: 1px solid var(--nc-border-code); }
.business-log-summary { margin-top: 6px; border-top: 1px solid var(--nc-border-code); }
.log-line time, .log-line span { color: var(--nc-text-code-muted); }
.log-line p { margin: 0; overflow-wrap: anywhere; }
.log-line small { color: var(--nc-text-code-muted); }
.log-line.error p { color: var(--nc-text-code-danger); }
.log-line.warning p { color: var(--nc-text-code-warning); }
.log-line.success p { color: var(--nc-success); }
code { overflow-wrap: anywhere; font-family: Consolas, "Microsoft YaHei", monospace; }
@media (max-width: 1200px) {
  .current-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
