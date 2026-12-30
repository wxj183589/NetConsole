import { apiRequest } from './client'
import { validIntegerId } from './v2IntegerCatalog'
import type { RailBaseData } from './v2RailBaseData'
import type { TaskItem } from '../types/task'

interface ExportScope { siteId: string; launchId: string }
type NativeExportStatus = 'ADMITTED' | 'RUNNING' | 'CANCEL_REQUESTED' | 'COMPLETED' | 'FAILED' | 'CANCELLED' | 'DRAIN_UNCONFIRMED'
type Download = NonNullable<TaskItem['artifact_download']>
export type NativeVehicleQualityReportKind = 'QUICK_PING' | 'HEARTBEAT' | 'CROSS_SOURCE'
export interface NativeVehicleQualityExport {
  site_id: string
  launch_id: string
  origin_launch_id: string
  task_id: string
  status: NativeExportStatus
  artifact_download: Download | null
}
export interface NativeVehicleQualityExportRecord extends NativeVehicleQualityExport {
  selection: {
    vehicle_id: string
    assignment_id: string
    kind: NativeVehicleQualityReportKind
    received_from: string
    received_before: string
  }
  artifact_evidence?: {
    received_from: string
    received_before: string
    observation_count: number
  }
}

const prefix = '/api/v2/integer/vehicle-quality/exports'
const mime = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
const idPattern = /^[1-9][0-9]{0,18}$/
const launchPattern = /^[a-f0-9]{32}$/
const states = new Set<NativeExportStatus>(['ADMITTED', 'RUNNING', 'CANCEL_REQUESTED', 'COMPLETED', 'FAILED', 'CANCELLED', 'DRAIN_UNCONFIRMED'])

function path(scope: ExportScope, suffix = '', cursor?: string) {
  const query = new URLSearchParams({ site_id: scope.siteId, requested_launch_id: scope.launchId })
  if (cursor) query.set('before_task_id', cursor)
  return prefix + suffix + '?' + query.toString()
}

function verified(scope: ExportScope, result: NativeVehicleQualityExport, taskId?: string) {
  if (result.site_id !== scope.siteId || result.launch_id !== scope.launchId
    || !launchPattern.test(result.origin_launch_id) || !idPattern.test(result.task_id) || !states.has(result.status)
    || (taskId !== undefined && result.task_id !== taskId)) throw new Error('车辆探测报告任务身份不一致')
  const artifact = result.artifact_download
  if ((result.status === 'COMPLETED') !== Boolean(artifact)) throw new Error('车辆探测报告制品状态不一致')
  if (artifact && (artifact.artifact_id !== result.task_id || artifact.display_name !== '车辆通信质量报告.xlsx'
    || artifact.api_path !== prefix + '/' + result.task_id + '/artifacts/' + result.task_id
    || Object.keys(artifact.query).length !== 2 || artifact.query.site_id !== scope.siteId
    || artifact.query.requested_launch_id !== scope.launchId || artifact.media_type !== mime
    || !Number.isSafeInteger(artifact.size_bytes) || artifact.size_bytes <= 0 || artifact.size_bytes > 16 * 1024 * 1024
    || !/^[a-f0-9]{64}$/.test(artifact.sha256 ?? ''))) throw new Error('车辆探测报告制品身份不一致')
  return result
}

function canonicalUtcMillis(value: unknown): number {
  if (typeof value !== 'string') return NaN
  const millis = Date.parse(value)
  return Number.isFinite(millis) && new Date(millis).toISOString() === value ? millis : NaN
}

function verifiedHistoryRecord(scope: ExportScope, record: NativeVehicleQualityExportRecord) {
  verified(scope, record)
  const selection = record.selection
  if (!selection || typeof selection.vehicle_id !== 'string' || !validIntegerId(selection.vehicle_id)
    || typeof selection.assignment_id !== 'string' || !validIntegerId(selection.assignment_id)
    || !(['QUICK_PING', 'HEARTBEAT', 'CROSS_SOURCE'] as const).includes(selection.kind)) {
    throw new Error('车辆探测报告范围无效')
  }
  const from = canonicalUtcMillis(selection.received_from)
  const before = canonicalUtcMillis(selection.received_before)
  const duration = before - from
  if (!(duration > 0 && duration <= 31 * 86_400_000)) throw new Error('车辆探测报告范围无效')
  const evidence = record.artifact_evidence
  if (evidence !== undefined) {
    const actualFrom = canonicalUtcMillis(evidence?.received_from)
    const actualBefore = canonicalUtcMillis(evidence?.received_before)
    if (!record.artifact_download || !(from <= actualFrom && actualFrom < actualBefore && actualBefore <= before)
      || !Number.isSafeInteger(evidence?.observation_count) || evidence.observation_count < 0
      || evidence.observation_count > 10_000) throw new Error('车辆探测报告制品的证据范围或条数无效')
  }
  return record
}

export function vehicleQualityExportBindingId(scope: ExportScope, taskId: string) {
  return ['vehicle-quality', scope.siteId, scope.launchId, taskId].join('-')
}

export async function submitNativeVehicleQualityExport(scope: ExportScope, assignment: RailBaseData['vehicle_assignments'][number],
  kind: NativeVehicleQualityReportKind, from: Date, before: Date) {
  const result = await apiRequest<NativeVehicleQualityExport>(path(scope), { method: 'POST', coalesce: false, body: JSON.stringify({
    request_key: crypto.randomUUID().replaceAll('-', ''),
    vehicle_id: String(assignment.vehicle_id), assignment_id: String(assignment.assignment_id),
    device_id: String(assignment.device_id), address_id: String(assignment.address_id), role: assignment.role,
    effective_from: assignment.effective_from, effective_until: assignment.effective_until,
    kind, received_from: from.toISOString(), received_before: before.toISOString(),
  }) })
  if (result.origin_launch_id !== scope.launchId) throw new Error('车辆探测报告任务来自其他运行')
  return verified(scope, result)
}

export async function readNativeVehicleQualityExport(scope: ExportScope, taskId: string) {
  if (!idPattern.test(taskId)) throw new Error('车辆探测报告任务标识无效')
  return verified(scope, await apiRequest<NativeVehicleQualityExport>(path(scope, '/' + taskId), { coalesce: false }), taskId)
}

export async function listNativeVehicleQualityExports(scope: ExportScope, cursor?: string, signal?: AbortSignal) {
  const result = await apiRequest<{ site_id: string; launch_id: string; items: NativeVehicleQualityExportRecord[]; next_before_task_id: string | null }>(
    path(scope, '', cursor), { coalesce: false, signal },
  )
  if (result.site_id !== scope.siteId || result.launch_id !== scope.launchId) throw new Error('车辆探测报告局点已变化')
  const items = result.items.map(record => verifiedHistoryRecord(scope, record))
  const next = result.next_before_task_id
  if (items.length > 20 || (next !== null && (items.length !== 20 || next !== items.at(-1)?.task_id))
    || items.some((row, index) => {
      const before = index ? items[index - 1].task_id : cursor
      return before !== undefined && BigInt(row.task_id) >= BigInt(before)
    })) throw new Error('车辆报告分页顺序未核实，请刷新导出记录。')
  return { items, cursor: next }
}

export async function cancelNativeVehicleQualityExport(scope: ExportScope, taskId: string) {
  if (!idPattern.test(taskId)) throw new Error('车辆探测报告任务标识无效')
  await apiRequest(path(scope, '/' + taskId + '/cancel'), { method: 'POST', coalesce: false })
}
