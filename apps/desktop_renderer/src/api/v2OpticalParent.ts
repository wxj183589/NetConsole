import { apiRequest } from './client'
import { tracksideApId, type TracksideApBusinessScope } from './v2TracksideApScope'

export type OpticalParentStatusName = 'idle' | 'preparing' | 'running' | 'cancel_requested' | 'drain_unconfirmed' | 'completed' | 'partial' | 'failed' | 'cancelled'
export type OpticalParentTerminalStatus = Extract<OpticalParentStatusName, 'completed' | 'partial' | 'failed' | 'cancelled'>
export type OpticalParentItemState = 'queued' | 'preparing' | 'running' | 'observed' | 'raw_only' | 'failed' | 'cancelled' | 'drain_unconfirmed'
export type OpticalParentChildKind = 'FIT_AP_OPTICAL' | 'AC_RESOURCES' | 'SWITCH_PORT_INVENTORY' | 'SWITCH_LLDP'
type OpticalParentWireId = number | string

export interface OpticalParentItem {
  kind: OpticalParentChildKind
  scope_target_id: OpticalParentWireId
  target_id: OpticalParentWireId
  resource_id: OpticalParentWireId | null
  address_id: OpticalParentWireId
  role: 'PRIMARY' | 'BACKUP'
  address: string
  state: OpticalParentItemState
  reason_code: string | null
  task_id: OpticalParentWireId | null
  session_id: OpticalParentWireId | null
  fact_count: number | null
  raw_receipt_sha256: string | null
  fit_ap_id: OpticalParentWireId | null
  ac_id: OpticalParentWireId | null
}

export interface OpticalParentKindSummary { total: number; completed: number; failed: number; cancelled: number; active: number }
export interface OpticalParentStatus {
  site_id: string
  launch_id: string
  parent_task_id: OpticalParentWireId | null
  status: OpticalParentStatusName
  summary: OpticalParentKindSummary & { by_kind: Record<OpticalParentChildKind, OpticalParentKindSummary> }
  items: OpticalParentItem[]
}

type OpticalParentStatusWire = Omit<OpticalParentStatus, 'site_id'> & { site_id: OpticalParentWireId }

export interface OpticalParentArchiveEntry {
  parent_task_id: string
  status: OpticalParentTerminalStatus
  role: 'PRIMARY' | 'BACKUP'
  created_at_ns: string
}

interface OpticalParentArchivePage {
  site_id: string
  launch_id: string
  items: OpticalParentArchiveEntry[]
  next_cursor: string | null
}

export interface OpticalParentSelector {
  organization_id: string | null
  include_descendants: boolean
  ap_name: string | null
  role: 'PRIMARY' | 'BACKUP'
  preview_fingerprint?: string
}

const parentStatuses = new Set<OpticalParentStatusName>(['idle', 'preparing', 'running', 'cancel_requested', 'drain_unconfirmed', 'completed', 'partial', 'failed', 'cancelled'])
const itemStates = new Set<OpticalParentItemState>(['queued', 'preparing', 'running', 'observed', 'raw_only', 'failed', 'cancelled', 'drain_unconfirmed'])
const kinds = new Set<OpticalParentChildKind>(['FIT_AP_OPTICAL', 'AC_RESOURCES', 'SWITCH_PORT_INVENTORY', 'SWITCH_LLDP'])
const activeStatuses = new Set<OpticalParentStatusName>(['preparing', 'running', 'cancel_requested', 'drain_unconfirmed'])
const terminalStatuses = new Set<OpticalParentStatusName>(['completed', 'partial', 'failed', 'cancelled'])
const archivePageSize = 20
const childKinds: OpticalParentChildKind[] = ['FIT_AP_OPTICAL', 'AC_RESOURCES', 'SWITCH_PORT_INVENTORY', 'SWITCH_LLDP']

function checkCount(value: unknown): number {
  if (!Number.isSafeInteger(value) || Number(value) < 0) throw new Error('AP 父任务计数无效')
  return Number(value)
}

function checkItem(item: OpticalParentItem): OpticalParentItem {
  if (!item || !kinds.has(item.kind) || !itemStates.has(item.state)) throw new Error('AP 父任务项目无效')
  const scopeTargetId = tracksideApId(item.scope_target_id)
  const targetId = tracksideApId(item.target_id)
  if (item.resource_id !== null) tracksideApId(item.resource_id)
  tracksideApId(item.address_id)
  if (!['PRIMARY', 'BACKUP'].includes(item.role) || typeof item.address !== 'string'
    || (item.reason_code !== null && typeof item.reason_code !== 'string')
    || (item.fit_ap_id !== null && tracksideApId(item.fit_ap_id) !== scopeTargetId)
    || (item.ac_id !== null && tracksideApId(item.ac_id) === '')) throw new Error('AP 父任务身份无效')
  if (item.task_id !== null) tracksideApId(item.task_id)
  if (item.session_id !== null) tracksideApId(item.session_id)
  if (item.fact_count !== null && (!Number.isSafeInteger(item.fact_count) || item.fact_count < 0)) throw new Error('AP 父任务事实数量无效')
  if (item.raw_receipt_sha256 !== null && !/^[a-f0-9]{64}$/.test(item.raw_receipt_sha256)) throw new Error('AP 父任务原始证据无效')
  if (item.kind === 'FIT_AP_OPTICAL' && (item.fit_ap_id === null || tracksideApId(item.fit_ap_id) !== scopeTargetId
    || targetId !== scopeTargetId || item.ac_id === null)) {
    throw new Error('AP 光衰目标身份不一致')
  }
  if (['observed', 'raw_only'].includes(item.state) && (!item.task_id || !item.session_id || !item.raw_receipt_sha256
    || (item.state === 'observed' ? item.fact_count === null : item.fact_count !== null))) throw new Error('AP 父任务持久证据无效')
  return item
}

function checkSummary(value: OpticalParentStatus['summary']): OpticalParentStatus['summary'] {
  if (!value || typeof value.by_kind !== 'object' || value.by_kind === null) throw new Error('AP 父任务摘要无效')
  const summary = { total: checkCount(value.total), completed: checkCount(value.completed), failed: checkCount(value.failed),
    cancelled: checkCount(value.cancelled), active: checkCount(value.active), by_kind: value.by_kind }
  for (const kind of childKinds) {
    const child = value.by_kind[kind]
    if (!child) throw new Error('AP 父任务子类型摘要无效')
    checkCount(child.total); checkCount(child.completed); checkCount(child.failed); checkCount(child.cancelled); checkCount(child.active)
  }
  if (summary.completed + summary.failed + summary.cancelled + summary.active > summary.total) throw new Error('AP 父任务摘要总数不一致')
  return summary
}

function check(scope: TracksideApBusinessScope, value: OpticalParentStatusWire, expectedParentId?: OpticalParentWireId): OpticalParentStatus {
  const siteId = tracksideApId(scope.siteId)
  if (!value || tracksideApId(value.site_id) !== siteId || value.launch_id !== scope.launchId || !parentStatuses.has(value.status)
    || !Array.isArray(value.items) || value.items.length > 10000) throw new Error('AP 父任务范围无效')
  const parentId = value.parent_task_id === null ? null : tracksideApId(value.parent_task_id)
  if ((value.status === 'idle') !== (parentId === null) || (parentId === null && value.items.length !== 0)
    || (expectedParentId !== undefined && parentId !== tracksideApId(expectedParentId))) throw new Error('AP 父任务身份不一致')
  if (parentId === null && activeStatuses.has(value.status)) throw new Error('AP 父任务状态无效')
  checkSummary(value.summary)
  const seen = new Set<string>()
  for (const item of value.items) {
    checkItem(item)
    const key = `${item.kind}:${item.scope_target_id}:${item.address_id}`
    if (seen.has(key)) throw new Error('AP 父任务存在重复项目')
    seen.add(key)
  }
  return { ...value, site_id: siteId }
}

function path(scope: TracksideApBusinessScope, suffix: string, parentId?: OpticalParentWireId): string {
  if (!/^[a-f0-9]{32}$/.test(scope.launchId)) throw new Error('AP 父任务启动范围无效')
  const params = new URLSearchParams({ site_id: tracksideApId(scope.siteId), requested_launch_id: scope.launchId })
  if (parentId !== undefined) params.set('parent_task_id', tracksideApId(parentId))
  return `/api/v2/integer/catalog/fit-ap-optical/parent/${suffix}?${params}`
}

export function newOpticalParentIdempotencyKey(): string {
  if (!globalThis.crypto?.randomUUID) throw new Error('当前运行环境无法生成唯一光衰任务标识')
  return globalThis.crypto.randomUUID().replaceAll('-', '')
}

export async function getOpticalParentCurrent(scope: TracksideApBusinessScope, signal?: AbortSignal): Promise<OpticalParentStatus> {
  const result = await apiRequest<OpticalParentStatusWire>(path(scope, 'current'), { signal, coalesce: false })
  return check(scope, result)
}

export async function startOpticalParent(scope: TracksideApBusinessScope, selector: OpticalParentSelector, idempotencyKey: string): Promise<OpticalParentStatus> {
  if (!/^[0-9a-f]{32}$/.test(idempotencyKey)) throw new Error('AP 父任务幂等标识无效')
  if (selector.organization_id !== null) tracksideApId(selector.organization_id)
  if (typeof selector.include_descendants !== 'boolean' || !['PRIMARY', 'BACKUP'].includes(selector.role)
    || (selector.ap_name !== null && (typeof selector.ap_name !== 'string' || selector.ap_name.length > 200))) throw new Error('AP 父任务筛选条件无效')
  const result = await apiRequest<OpticalParentStatusWire>(path(scope, 'start'), {
    method: 'POST', headers: { 'Idempotency-Key': idempotencyKey }, body: JSON.stringify(selector), coalesce: false,
  })
  return check(scope, result)
}

export async function getOpticalParentStatus(scope: TracksideApBusinessScope, parentId: OpticalParentWireId, signal?: AbortSignal): Promise<OpticalParentStatus> {
  const result = await apiRequest<OpticalParentStatusWire>(path(scope, 'status', parentId), { signal, coalesce: false })
  return check(scope, result, parentId)
}

export async function listOpticalParentArchive(scope: TracksideApBusinessScope, before: string | null, signal?: AbortSignal): Promise<OpticalParentArchivePage> {
  const cursor = before === null ? null : tracksideApId(before)
  const suffix = cursor === null ? '' : '&before_parent_task_id=' + cursor
  const page = await apiRequest<OpticalParentArchivePage>(path(scope, 'archive') + suffix, { signal, coalesce: false })
  if (!page || page.site_id !== tracksideApId(scope.siteId) || page.launch_id !== scope.launchId
    || !Array.isArray(page.items) || page.items.length > archivePageSize) throw new Error('批次归档范围无效')
  let previous = cursor
  for (const entry of page.items) {
    if (!entry || !terminalStatuses.has(entry.status) || !['PRIMARY', 'BACKUP'].includes(entry.role)
      || typeof entry.parent_task_id !== 'string' || typeof entry.created_at_ns !== 'string') throw new Error('批次归档记录无效')
    const id = tracksideApId(entry.parent_task_id)
    tracksideApId(entry.created_at_ns)
    if (previous !== null && BigInt(id) >= BigInt(previous)) throw new Error('批次归档顺序无效')
    previous = id
  }
  if (page.next_cursor !== null && (page.items.length !== archivePageSize || page.next_cursor !== previous)) {
    throw new Error('批次归档游标无效')
  }
  return page
}

export async function stopOpticalParent(scope: TracksideApBusinessScope, parentId: OpticalParentWireId): Promise<OpticalParentStatus> {
  const result = await apiRequest<OpticalParentStatusWire>(path(scope, 'stop', parentId), { method: 'POST', coalesce: false })
  return check(scope, result, parentId)
}
