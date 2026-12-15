import { t } from '../i18n/runtime'
import type { TaskItem, TaskLogLine } from '../types/task'
import { parseUtcDateTime } from '../utils/dateTime'
import { activeTaskStatuses, taskStatusLabel } from '../utils/taskStatus'

type Tone = 'neutral' | 'info' | 'success' | 'warning' | 'danger'
type StatKey = 'total' | 'success' | 'failed' | 'skipped' | 'warning'
type Details = Record<string, unknown>

export interface TaskDetailStat {
  key: StatKey
  label: string
  value: number
  tone: Tone
}

export interface TaskDetailDevice {
  id: string
  name: string
  address: string
  model: string
  status: string
  reason: string
}

function record(value: unknown): Details {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Details : {}
}

function text(...values: unknown[]): string {
  return values.find((value): value is string => typeof value === 'string' && Boolean(value.trim()))?.trim() ?? ''
}

function count(...values: unknown[]): number | null {
  for (const value of values) {
    if (typeof value !== 'number' && !(typeof value === 'string' && /^\d+$/.test(value.trim()))) continue
    const parsed = Number(value)
    if (Number.isSafeInteger(parsed) && parsed >= 0) return parsed
  }
  return null
}

function rows(value: unknown): unknown[] {
  return Array.isArray(value) ? value : []
}

function reason(entry: Details): string {
  return text(entry.safe_message, entry.error_message, entry.error_summary, entry.failure_reason, entry.message, entry.reason, entry.reason_code)
}

function skippedStatus(entry: Details): string {
  const value = text(entry.status, entry.reason_code, entry.reason).toLowerCase()
  if (value.includes('cancel') || value.includes('取消')) return 'CANCELLED'
  if (value.includes('connection_incomplete') || value.includes('资料不完整')) return 'CONNECTION_INCOMPLETE'
  if (value.includes('excluded') || value.includes('排除')) return 'EXCLUDED'
  return 'SKIPPED'
}

function deviceRow(entry: Details, fallbackStatus = ''): TaskDetailDevice {
  const snapshot = { ...record(entry.device), ...record(entry.device_snapshot), ...entry }
  const id = text(snapshot.ap_uuid, snapshot.device_uuid, snapshot.device_id)
  const name = text(snapshot.ap_name, snapshot.device_name, snapshot.target_name, snapshot.name)
  const state = text(snapshot.collect_status, snapshot.status, fallbackStatus)
    || (snapshot.success === true ? 'SUCCESS' : snapshot.success === false ? 'FAILED' : '')
  return {
    id,
    name: name === id || /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(name) ? '' : name,
    address: text(snapshot.ap_ip, snapshot.target_ip, snapshot.device_ip, snapshot.management_address, snapshot.primary_address, snapshot.management_ip, snapshot.host, snapshot.address),
    model: text(snapshot.device_model, snapshot.ap_model, snapshot.model),
    status: state,
    reason: /^(success|succeeded|completed|ok)$/i.test(state) ? '' : text(
      snapshot.error_summary, snapshot.error_message, snapshot.failure_reason,
      state ? reason(snapshot) : '',
    ),
  }
}

function devicesForTask(task: TaskItem, detail: Details, logs: readonly TaskLogLine[]): TaskDetailDevice[] {
  const devices = new Map<string, TaskDetailDevice>()
  const append = (item: TaskDetailDevice, sharedAcId = false) => {
    const label = item.name || item.address
    const key = sharedAcId && label ? item.id + ':' + label : item.id || label
    if (!key) return
    const previous = devices.get(key)
    if (!previous) {
      devices.set(key, item)
      return
    }
    devices.set(key, {
      id: previous.id || item.id,
      name: previous.name || item.name,
      address: previous.address || item.address,
      model: previous.model || item.model,
      status: previous.status || item.status,
      reason: previous.reason || item.reason,
    })
  }
  for (const source of [detail.devices, detail.device_snapshots, detail.results, detail.items]) {
    for (const item of rows(source)) {
      const entry = record(item)
      if (entry.device_uuid || entry.device_id || entry.ap_uuid || entry.device_name || entry.ap_name || entry.device || entry.device_snapshot) append(deviceRow(entry))
    }
  }
  for (const item of rows(detail.failures)) {
    const entry = record(item)
    append(deviceRow(entry, 'FAILED'), entry.target_type === 'FIT_AP' && !entry.ap_uuid)
  }
  for (const item of rows(detail.skipped)) {
    const entry = record(item)
    append(deviceRow(entry, skippedStatus(entry)))
  }
  if (task.device_id || task.device_name || detail.device || detail.device_snapshot) {
    append(deviceRow({
      device_id: task.device_id, device_name: task.device_name, ...record(detail.device), ...record(detail.device_snapshot),
    }))
  }
  for (const log of [...logs].reverse()) {
    const entry = record(log.details)
    if (entry.device_uuid || entry.device_id || entry.ap_uuid || entry.device_name || entry.ap_name || entry.device || entry.device_snapshot) {
      const item = deviceRow(entry)
      append({ ...item, reason: ['ERROR', 'FATAL', 'CRITICAL'].includes(log.level.toUpperCase()) ? item.reason || log.message : item.reason })
    }
  }
  return Array.from(devices.values())
}

function taskDetailStats(task: TaskItem, detail: Details): TaskDetailStat[] {
  // The query service fills absent top-level business counts with zero. Preserve
  // explicit zeroes in result details and use positive projected counts as fallback.
  const result = { ...record(detail.summary), ...detail }
  const entries: [StatKey, string, number | null, Tone][] = [
    ['total', t('job_center.detail.total', '总数'), count(result.target_count, result.total, result.requested), 'neutral'],
    ['success', t('job_center.business_result.success', '成功'), count(result.success_count, result.success, result.deleted, task.success_count || undefined), 'success'],
    ['failed', t('job_center.business_result.failed', '失败'), count(result.failed_count, result.failed, task.failed_count || undefined), 'danger'],
    ['skipped', t('job_center.business_result.skipped_reason', '跳过'), count(result.skipped_count, result.actionable_skipped_count, result.skipped, task.skipped_count || undefined), 'neutral'],
    ['warning', t('job_center.business_result.warning', '告警'), count(result.warning_count, result.warnings, task.warning_count || undefined), 'warning'],
  ]
  return entries.flatMap(([key, label, value, tone]) => value === null ? [] : [{ key, label, value, tone }])
}

function detailStatus(task: TaskItem, businessStatus: string): { label: string; tone: Tone } {
  const lifecycle = task.status
  if (activeTaskStatuses.includes(lifecycle)) return { label: taskStatusLabel(lifecycle), tone: lifecycle === 'STOPPING' ? 'warning' : 'info' }
  if (lifecycle === 'COMPLETED' || lifecycle === 'FAILED' || lifecycle === 'WARNING') {
    if (task.partial_success || ['PARTIAL', 'PARTIAL_SUCCESS', 'PARTIAL_FAILED'].includes(businessStatus)) {
      return { label: t('job_center.business_result.partial_success', '部分成功'), tone: 'warning' }
    }
    if (lifecycle === 'FAILED' || ['FAILED', 'ERROR'].includes(businessStatus)) return { label: taskStatusLabel('FAILED'), tone: 'danger' }
    if (businessStatus === 'NO_TARGET') return { label: t('job_center.business_result.no_target', '未找到目标'), tone: 'neutral' }
    if (['NO_EFFECTIVE_TARGET', 'NO_DATA'].includes(businessStatus)) return { label: t('job_center.business_result.no_effective_target', '无有效目标'), tone: 'neutral' }
    if (businessStatus === 'CANCELLED') return { label: taskStatusLabel('CANCELLED'), tone: 'neutral' }
    if (lifecycle === 'WARNING' || task.has_warning || ['WARNING', 'SUCCESS_WITH_WARNINGS'].includes(businessStatus)) {
      return { label: t('job_center.business_result.warning', '告警'), tone: 'warning' }
    }
    if (businessStatus === 'SUCCESS') return { label: t('job_center.business_result.success', '成功'), tone: 'success' }
  }
  return { label: taskStatusLabel(lifecycle), tone: lifecycle === 'COMPLETED' ? 'success' : lifecycle === 'ABORTED' ? 'danger' : 'neutral' }
}

export function presentTaskDetail(task: TaskItem, logs: readonly TaskLogLine[] = [], now = Date.now()) {
  const detail = task.details ?? {}
  const businessStatus = text(task.business_status, detail.business_status, detail.business_outcome, detail.status).toUpperCase()
  const status = detailStatus(task, businessStatus)
  const stats = taskDetailStats(task, detail)
  const devices = devicesForTask(task, detail, logs)
  const started = parseUtcDateTime(task.started_time)
  const finished = parseUtcDateTime(task.finished_time)
  const elapsedSeconds = started && (finished || activeTaskStatuses.includes(task.status))
    ? Math.max(0, ((finished?.getTime() ?? now) - started.getTime()) / 1000)
    : Number.isFinite(task.duration_seconds) && task.duration_seconds > 0 ? task.duration_seconds : null
  const errors = [
    ...rows(detail.failures).map(item => typeof item === 'string' ? item : reason(record(item))),
    ...rows(detail.error_details).map(item => typeof item === 'string' ? item : reason(record(item))),
    text(detail.error_details, reason(record(detail.error_details))),
    ...devices.filter(device => !/^(skipped|cancelled|stopped)$/i.test(device.status)).map(device => device.reason),
    ...logs.filter(line => ['ERROR', 'FATAL', 'CRITICAL'].includes(line.level.toUpperCase())).map(line => line.message),
  ].filter(Boolean)
  const failureCount = stats.find(row => row.key === 'failed')?.value ?? null
  const code = text(task.error_code, detail.error_code, record(detail.error_details).code)
  const errorLabel = /timeout|timed.out/i.test(code) ? '执行超时'
    : /auth|credential/i.test(code) ? '设备认证失败'
    : /connect|unreachable/i.test(code) ? '无法连接设备'
    : /cancel/i.test(code) ? '任务已取消'
    : ''
  const summary = text(task.primary_failure_reason, detail.primary_failure_reason,
    status.tone === 'danger' || failureCount ? detail.safe_message : '',
    detail.failure_reason, errorLabel, task.error_summary, detail.error_summary, detail.error_message, errors[0],
    status.tone === 'danger' ? '任务执行失败' : '')
  const failure = summary || code || failureCount || status.tone === 'danger' || errors.length
    ? { summary, code, count: failureCount, details: [...new Set([task.error_summary, ...errors])].filter(value => value && value !== summary) }
    : null
  return {
    title: text(task.name, task.type) || t('job_center.detail.title', '任务详情'),
    progress: task.progress_mode === 'indeterminate' || task.task_mode === 'resident' || task.type === 'ac_mesh_link_resident_poll' || !Number.isFinite(task.progress)
      ? null : Math.max(0, Math.min(100, task.progress)),
    elapsedSeconds,
    status,
    stats,
    failure,
    devices,
  }
}
