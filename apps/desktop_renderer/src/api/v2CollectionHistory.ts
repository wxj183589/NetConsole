import { apiRequest } from './client'
import { getRuntimeConfig, resolveApiUrl } from '../platform/runtime'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'

const DESKTOP_SESSION_HEADER = 'X-NetConsole-Session'

export type V2CollectionHistoryOperation = 'FIT_AP_OPTICAL' | 'SWITCH_LLDP' | 'AC_MESH_LINK' | 'MR_MESH_LINK' | 'MR_MESH_SWITCH_HISTORY' | 'MR_CHANNEL_BUSY' | 'MR_RADIO_STATISTICS' | 'HEARTBEAT' | 'SYSLOG' | 'AC_FIT_AP_RESOURCES' | 'SWITCH_PORT_INVENTORY' | 'CONFIG_SNAPSHOT' | 'DEVICE_DIAGNOSTIC'

export interface V2CollectionHistoryItem {
  task_id: string
  session_id: string
  site_id: string
  operation: V2CollectionHistoryOperation
  source_id: string | null
  generation_id: string | null
  device_id: string | null
  address_id: string | null
  role: 'PRIMARY' | 'BACKUP' | null
  observed_at_ns: string
  outcome: 'OBSERVED' | 'RAW_ONLY' | 'FAILED' | 'CANCELLED' | 'DRAIN_UNCONFIRMED'
  fact_count: number | null
  raw_receipt_sha256: string | null
  raw_file_id: string | null
  receipt_file_id: string | null
  raw_locator: string | null
}

export interface V2CollectionHistoryPage {
  site_id: string
  launch_id: string
  operation: V2CollectionHistoryOperation
  device_id: string | null
  address_id: string | null
  evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX'
  items: V2CollectionHistoryItem[]
  next_cursor?: { observed_at_ns: string; task_id: string } | null
}

export interface V2CollectionTaskStatus {
  site_id: string
  launch_id: string
  task_id: string
  session_id: string
  operation: V2CollectionHistoryOperation
  state: 'ADMITTED' | 'DISPATCH_CLAIMED' | 'RUNNING' | 'COMPLETED' | 'RAW_ONLY' | 'FAILED' | 'CANCELLED' | 'DRAIN_UNCONFIRMED'
  outcome: V2CollectionHistoryItem['outcome'] | null
  fact_count: number | null
  completed_at_ns: string | null
}

type V2CollectionHistoryIdentityFields =
  'task_id' | 'session_id' | 'site_id' | 'source_id' | 'generation_id' | 'device_id' | 'address_id'

type V2CollectionHistoryWireItem = Omit<V2CollectionHistoryItem, V2CollectionHistoryIdentityFields> & {
  task_id: IntegerWireId
  session_id: IntegerWireId
  site_id: IntegerWireId
  source_id: IntegerWireId | null
  generation_id: IntegerWireId | null
  device_id: IntegerWireId | null
  address_id: IntegerWireId | null
}

type V2CollectionHistoryWirePage = Omit<V2CollectionHistoryPage,
  'site_id' | 'device_id' | 'address_id' | 'items' | 'next_cursor'> & {
  site_id: IntegerWireId
  device_id: IntegerWireId | null
  address_id: IntegerWireId | null
  items: V2CollectionHistoryWireItem[]
  next_cursor?: { observed_at_ns: string; task_id: IntegerWireId } | null
}

type V2CollectionTaskStatusWire = Omit<V2CollectionTaskStatus, 'site_id' | 'task_id' | 'session_id'> & {
  site_id: IntegerWireId
  task_id: IntegerWireId
  session_id: IntegerWireId
}

type V2ImportedMrMeshWirePage = Omit<V2ImportedMrMeshPage,
  'site_id' | 'device_id' | 'address_id' | 'items' | 'next_cursor'> & {
  site_id: IntegerWireId
  device_id: IntegerWireId | null
  address_id: IntegerWireId | null
  items: V2CollectionHistoryWireItem[]
  next_cursor: { observed_at_ns: string; task_id: IntegerWireId } | null
}

type V2ImportedResourceWirePage = Omit<V2ImportedResourceHistoryPage,
  'site_id' | 'device_id' | 'address_id' | 'items' | 'next_cursor'> & {
  site_id: IntegerWireId
  device_id: IntegerWireId | null
  address_id: IntegerWireId | null
  items: Array<Omit<V2ImportedResourceHistoryItem, V2CollectionHistoryIdentityFields> & {
    task_id: IntegerWireId
    session_id: IntegerWireId
    site_id: IntegerWireId
    source_id: IntegerWireId | null
    generation_id: IntegerWireId | null
    device_id: IntegerWireId | null
    address_id: IntegerWireId | null
  }>
  next_cursor: { observed_at_ns: string; task_id: IntegerWireId } | null
}

/** Preserve exact IDs while accepting compact numbers and decimal-string history replies. */
function decodeWireId(value: unknown, field: string): string {
  const decoded = typeof value === 'string'
    ? (validIntegerId(value) ? value : null)
    : integerQuickPingIdText(value)
  if (decoded === null) throw new Error(`Host 返回的 ${field} 无效`)
  return decoded
}

function decodeNullableWireId(value: unknown, field: string): string | null {
  return value === null ? null : decodeWireId(value, field)
}

function decodeHistoryItem(item: V2CollectionHistoryWireItem): V2CollectionHistoryItem {
  return {
    ...item,
    task_id: decodeWireId(item.task_id, 'History task_id'),
    session_id: decodeWireId(item.session_id, 'History session_id'),
    site_id: decodeWireId(item.site_id, 'History site_id'),
    source_id: decodeNullableWireId(item.source_id, 'History source_id'),
    generation_id: decodeNullableWireId(item.generation_id, 'History generation_id'),
    device_id: decodeNullableWireId(item.device_id, 'History device_id'),
    address_id: decodeNullableWireId(item.address_id, 'History address_id'),
  }
}

function decodeHistoryPage(page: V2CollectionHistoryWirePage): V2CollectionHistoryPage {
  return {
    ...page,
    site_id: decodeWireId(page.site_id, 'History page site_id'),
    device_id: decodeNullableWireId(page.device_id, 'History page device_id'),
    address_id: decodeNullableWireId(page.address_id, 'History page address_id'),
    items: page.items.map(decodeHistoryItem),
    next_cursor: page.next_cursor == null ? page.next_cursor : {
      observed_at_ns: page.next_cursor.observed_at_ns,
      task_id: decodeWireId(page.next_cursor.task_id, 'History cursor task_id'),
    },
  }
}

function decodeImportedMrMeshPage(page: V2ImportedMrMeshWirePage): V2ImportedMrMeshPage {
  return {
    ...page,
    site_id: decodeWireId(page.site_id, '回传 History site_id'),
    device_id: decodeNullableWireId(page.device_id, '回传 History device_id'),
    address_id: decodeNullableWireId(page.address_id, '回传 History address_id'),
    items: page.items.map(decodeHistoryItem),
    next_cursor: page.next_cursor === null ? null : {
      observed_at_ns: page.next_cursor.observed_at_ns,
      task_id: decodeWireId(page.next_cursor.task_id, '回传 History cursor task_id'),
    },
  }
}

function decodeImportedResourcePage(page: V2ImportedResourceWirePage): V2ImportedResourceHistoryPage {
  return {
    ...page,
    site_id: decodeWireId(page.site_id, '回传资源 History site_id'),
    device_id: decodeNullableWireId(page.device_id, '回传资源 History device_id'),
    address_id: decodeNullableWireId(page.address_id, '回传资源 History address_id'),
    items: page.items.map(item => ({ ...item, ...decodeHistoryItem(item) })),
    next_cursor: page.next_cursor === null ? null : {
      observed_at_ns: page.next_cursor.observed_at_ns,
      task_id: decodeWireId(page.next_cursor.task_id, '回传资源 History cursor task_id'),
    },
  }
}

export async function getV2CollectionHistory(
  scope: { siteId: string; launchId: string; operation: V2CollectionHistoryOperation; deviceId?: string; addressId?: string; collectionId?: string; taskId?: string; role?: 'PRIMARY' | 'BACKUP' },
  options: { afterObservedAtNs?: string; afterTaskId?: string; beforeObservedAtNs?: string; limit?: number; signal?: AbortSignal } = {},
): Promise<V2CollectionHistoryPage> {
  const params = new URLSearchParams({
    site_id: scope.siteId, requested_launch_id: scope.launchId, operation: scope.operation,
    after_observed_at_ns: options.afterObservedAtNs ?? '0', limit: String(options.limit ?? 100),
  })
  if (options.afterTaskId !== undefined) params.set('after_task_id', options.afterTaskId)
  if (scope.deviceId !== undefined) params.set('device_id', scope.deviceId)
  if (scope.addressId !== undefined) params.set('address_id', scope.addressId)
  if (scope.collectionId !== undefined) params.set('collection_id', scope.collectionId)
  if (scope.taskId !== undefined) params.set('task_id', scope.taskId)
  if (scope.role !== undefined) params.set('role', scope.role)
  if (options.beforeObservedAtNs !== undefined) params.set('before_observed_at_ns', options.beforeObservedAtNs)
  const page = await apiRequest<V2CollectionHistoryWirePage>(
    `/api/v2/integer/collection-history?${params}`,
    options.signal ? { signal: options.signal, coalesce: false } : { coalesce: false },
  )
  return decodeHistoryPage(page)
}

export async function getV2CollectionTaskStatus(
  scope: { siteId: string; launchId: string }, taskId: string, signal?: AbortSignal,
): Promise<V2CollectionTaskStatus> {
  const params = new URLSearchParams({ site_id: scope.siteId, requested_launch_id: scope.launchId })
  const status = await apiRequest<V2CollectionTaskStatusWire>(
    `/api/v2/integer/collection-tasks/${encodeURIComponent(taskId)}?${params}`,
    signal ? { signal, coalesce: false } : { coalesce: false },
  )
  return {
    ...status,
    site_id: decodeWireId(status.site_id, 'Collection task site_id'),
    task_id: decodeWireId(status.task_id, 'Collection task task_id'),
    session_id: decodeWireId(status.session_id, 'Collection task session_id'),
  }
}

export async function readPersistedCollectionTaskStatus(
  scope: { siteId: string; launchId: string }, taskId: string, signal: AbortSignal,
): Promise<V2CollectionTaskStatus> {
  const params = new URLSearchParams({ site_id: scope.siteId, requested_launch_id: scope.launchId })
  const { site_id, launch_id, task } = await apiRequest<{
    site_id: IntegerWireId
    launch_id: string
    task: Omit<V2CollectionTaskStatusWire, 'site_id' | 'launch_id' | 'completed_at_ns'> & {
      completed_at_ns: IntegerWireId | null
    }
  }>(`/api/v2/integer/tasks/${encodeURIComponent(taskId)}?${params}`, { signal, coalesce: false })
  return {
    ...task,
    site_id: decodeWireId(site_id, 'Persisted task site_id'),
    launch_id,
    task_id: decodeWireId(task.task_id, 'Persisted task task_id'),
    session_id: decodeWireId(task.session_id, 'Persisted task session_id'),
    completed_at_ns: task.completed_at_ns === null ? null : decodeWireId(task.completed_at_ns, 'Persisted task completed_at_ns'),
  }
}

const PARENT_TASK_COUNTS = ['total', 'finished', 'pending', 'running', 'observed', 'raw_only', 'failed', 'cancelled', 'drain_unconfirmed'] as const
const PARENT_BUSINESS_STATUSES = ['SUCCESS', 'PARTIAL_SUCCESS', 'FAILED', 'CANCELLED', 'DRAIN_UNCONFIRMED'] as const
type ParentTaskCounts = Record<typeof PARENT_TASK_COUNTS[number], number>

export interface PersistedParentTaskProgress {
  task_id: string
  operation: 'FIT_AP_OPTICAL_PARENT'
  state: string
  business_status: typeof PARENT_BUSINESS_STATUSES[number] | null
  created_at_ns: string
  batch: { cancel_requested: boolean; counts: ParentTaskCounts; by_operation: Record<string, ParentTaskCounts> }
}

function validParentTaskCounts(value: ParentTaskCounts): boolean {
  return !!value && PARENT_TASK_COUNTS.every(key => Number.isSafeInteger(value[key]) && value[key] >= 0)
    && value.finished + value.pending + value.running + value.drain_unconfirmed === value.total
    && value.observed + value.raw_only + value.failed + value.cancelled === value.finished
}

export async function readPersistedParentTaskProgress(
  scope: { siteId: string; launchId: string }, taskId: string, signal: AbortSignal,
): Promise<PersistedParentTaskProgress> {
  if (!validIntegerId(taskId) || !validIntegerId(scope.siteId) || !/^[a-f0-9]{32}$/.test(scope.launchId)) {
    throw new Error('父任务身份无效')
  }
  type ParentTaskWire = Omit<PersistedParentTaskProgress, 'task_id' | 'created_at_ns'> & {
    task_id: IntegerWireId; created_at_ns: IntegerWireId; session_id: null; completed_at_ns: null
  }
  const params = new URLSearchParams({ site_id: scope.siteId, requested_launch_id: scope.launchId })
  const response = await apiRequest<{ site_id: IntegerWireId; launch_id: string; task: ParentTaskWire }>(
    '/api/v2/integer/tasks/' + taskId + '?' + params, { signal, coalesce: false },
  )
  signal.throwIfAborted()
  const task = response?.task
  const batch = task?.batch
  if (!task || decodeWireId(response.site_id, '父任务 site_id') !== scope.siteId || response.launch_id !== scope.launchId
    || decodeWireId(task.task_id, '父任务 task_id') !== taskId || task.session_id !== null || task.completed_at_ns !== null
    || task.operation !== 'FIT_AP_OPTICAL_PARENT' || typeof task.state !== 'string' || !task.state
    || (task.business_status !== null && !PARENT_BUSINESS_STATUSES.includes(task.business_status))
    || !batch || typeof batch.cancel_requested !== 'boolean' || !validParentTaskCounts(batch.counts)
    || !batch.by_operation || typeof batch.by_operation !== 'object' || Array.isArray(batch.by_operation)
    || Object.entries(batch.by_operation).some(([operation, counts]) => !/^[A-Z_]+$/.test(operation) || !validParentTaskCounts(counts))
    || PARENT_TASK_COUNTS.some(key => Object.values(batch.by_operation).reduce((sum, counts) => sum + counts[key], 0) !== batch.counts[key])
    || (batch.counts.drain_unconfirmed > 0) !== (task.business_status === 'DRAIN_UNCONFIRMED')) {
    throw new Error('父任务范围或进度证据未确认')
  }
  return { task_id: taskId, operation: task.operation, state: task.state, business_status: task.business_status,
    created_at_ns: decodeWireId(task.created_at_ns, '父任务 created_at_ns'), batch }
}

export async function getV2CollectionHistoryRaw(
  scope: { siteId: string; launchId: string }, taskId: string, signal?: AbortSignal,
): Promise<Uint8Array> {
  const runtime = getRuntimeConfig()
  const response = await fetch(resolveApiUrl(
    `/api/v2/integer/collection-history/${encodeURIComponent(taskId)}/raw?${new URLSearchParams({
      site_id: scope.siteId, requested_launch_id: scope.launchId,
    })}`,
  ), {
    signal,
    credentials: runtime.hostType === 'electron' ? 'include' : 'same-origin',
    headers: runtime.apiToken ? { [DESKTOP_SESSION_HEADER]: runtime.apiToken } : undefined,
  })
  if (!response.ok) throw new Error(`Raw 历史证据读取失败 (${response.status})`)
  return new Uint8Array(await response.arrayBuffer())
}

/** Verified evidence binds the returned payload hash to the authenticated backend's committed receipt. */
export async function getV2CollectionHistoryRawEvidence(
  scope: { siteId: string; launchId: string }, taskId: string, receiptDigest: string, signal?: AbortSignal,
  importedMr?: {deviceId: string; addressId: string; operation?: V2CollectionHistoryOperation},
): Promise<Uint8Array> {
  const params = new URLSearchParams({
    site_id: scope.siteId, requested_launch_id: scope.launchId,
    ...(importedMr ? {device_id:importedMr.deviceId,address_id:importedMr.addressId,...(importedMr.operation && !["AC_MESH_LINK","MR_MESH_LINK"].includes(importedMr.operation) ? {operation:importedMr.operation} : {})} : {}),
  })
  const source = importedMr ? (importedMr.operation === 'AC_MESH_LINK' ? 'history-index/ac-mesh-return' : importedMr.operation === 'MR_MESH_LINK' || !importedMr.operation ? 'history-index/mr-mesh-return' : 'history-index/resource-return') : 'collection-history'
  return getVerifiedRawEvidence(
    `/api/v2/integer/${source}/${encodeURIComponent(taskId)}/raw?${params}`, receiptDigest, signal,
  )
}

type QuickPingHistoryRawReference = { task_id: string; collection_id: string; sequence?: IntegerWireId | 0; capture_launch_id?: string; receipt_sha256: string }

export function v2QuickPingHistoryRawDownloadRequest(
  scope: { siteId: string; launchId: string },
  reference: QuickPingHistoryRawReference,
) {
  const { task_id, collection_id, sequence, capture_launch_id, receipt_sha256 } = reference
  if (!validIntegerId(scope.siteId) || !/^[a-f0-9]{32}$/.test(scope.launchId)
    || !validIntegerId(task_id) || !validIntegerId(collection_id)
    || (sequence !== 0 && sequence !== 1 && sequence !== 2)
    || !capture_launch_id || !/^[a-f0-9]{32}$/.test(capture_launch_id)
    || !/^[a-f0-9]{64}$/.test(receipt_sha256)) {
    throw new Error('Quick Ping Raw 证据身份无效。')
  }
  const query: Record<string, string> = {
    site_id: scope.siteId, launch_id: scope.launchId, session_id: collection_id,
    probe_sequence: String(sequence), receipt_sha256,
  }
  if (capture_launch_id !== scope.launchId) query.prior_launch_id = capture_launch_id
  return {
    apiPath: `/api/v2/integer/quick-ping/history/${task_id}/raw`, query,
    suggestedName: `NetConsole-V2-Quick-Ping-${task_id}-probe-${sequence + 1}.raw`,
  }
}

export async function getV2QuickPingHistoryRawEvidence(
  scope: { siteId: string; launchId: string }, reference: QuickPingHistoryRawReference, signal?: AbortSignal,
): Promise<Uint8Array> {
  const { apiPath, query } = v2QuickPingHistoryRawDownloadRequest(scope, reference)
  return getVerifiedRawEvidence(`${apiPath}?${new URLSearchParams(query)}`, reference.receipt_sha256, signal)
}

export function getV2PersistedTaskRawEvidence(
  scope: { siteId: string; launchId: string }, taskId: string, sessionId: string, receiptDigest: string, signal: AbortSignal,
): Promise<Uint8Array> {
  if (!validIntegerId(scope.siteId) || !/^[a-f0-9]{32}$/.test(scope.launchId)
    || !validIntegerId(taskId) || !validIntegerId(sessionId)) {
    throw new Error('历史任务 Raw 证据身份无效。')
  }
  const params = new URLSearchParams({
    site_id: scope.siteId, requested_launch_id: scope.launchId, session_id: sessionId, receipt_sha256: receiptDigest,
  })
  return getVerifiedRawEvidence(`/api/v2/integer/tasks/history/${taskId}/raw?${params}`, receiptDigest, signal)
}

export async function getVerifiedRawEvidence(
  path: string, receiptDigest: string, signal?: AbortSignal, maxBytes = 4 * 1024 * 1024,
): Promise<Uint8Array> {
  signal?.throwIfAborted()
  if (!/^[0-9a-f]{64}$/.test(receiptDigest)) throw new Error('未登记 Raw 收据摘要，不读取该证据。')
  const runtime = getRuntimeConfig()
  const response = await fetch(resolveApiUrl(path), {
    signal, redirect: 'error',
    credentials: runtime.hostType === 'electron' ? 'include' : 'same-origin',
    headers: runtime.apiToken ? { [DESKTOP_SESSION_HEADER]: runtime.apiToken } : undefined,
  })
  if (!response.ok) throw new Error(`Raw 历史证据读取失败 (${response.status})`)
  const payloadHash = response.headers.get('x-netconsole-raw-payload-sha256')
  if (response.headers.get('cache-control') !== 'no-store'
    || response.headers.get('x-netconsole-raw-receipt-sha256') !== receiptDigest
    || !payloadHash || !/^[0-9a-f]{64}$/.test(payloadHash)) {
    throw new Error('Raw 收据绑定或 SHA-256 校验不匹配，未显示证据。')
  }
  const payload = await response.arrayBuffer()
  if (payload.byteLength < 1 || payload.byteLength > maxBytes) throw new Error('Raw 历史证据长度无效。')
  const digest = await crypto.subtle.digest('SHA-256', payload)
  const actual = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('')
  if (actual !== payloadHash) throw new Error('Raw SHA-256 校验不匹配，未显示证据。')
  signal?.throwIfAborted()
  return new Uint8Array(payload)
}

export interface V2ImportedMrMeshPage extends Omit<V2CollectionHistoryPage, 'evidence'> {
  evidence: 'MACHINE_RETURN_RECONCILED'
  role?: 'PRIMARY' | 'BACKUP'
  next_cursor: { observed_at_ns: string; task_id: string } | null
}

export async function getV2ImportedMrMeshHistory(
  scope: { siteId: string; launchId: string; deviceId: string; addressId: string; role?: 'PRIMARY' | 'BACKUP'; operation?: "AC_MESH_LINK" | "MR_MESH_LINK" },
  range: { afterObservedAtNs: string; beforeObservedAtNs: string; afterTaskId?: string; signal?: AbortSignal },
): Promise<V2ImportedMrMeshPage> {
  const params = new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId,
    device_id:scope.deviceId,address_id:scope.addressId,after_observed_at_ns:range.afterObservedAtNs,before_observed_at_ns:range.beforeObservedAtNs})
  if (scope.role) params.set('role',scope.role)
  if (range.afterTaskId) params.set('after_task_id',range.afterTaskId)
  const page = await apiRequest<V2ImportedMrMeshWirePage>(`/api/v2/integer/history-index/${scope.operation === "AC_MESH_LINK" ? "ac" : "mr"}-mesh-return?${params}`,{signal:range.signal,coalesce:false})
  return decodeImportedMrMeshPage(page)
}

export interface V2ImportedResourceHistoryItem extends V2CollectionHistoryItem {
  source_name: string
  capture_at_ns: string
  resource_evidence: 'COMMITTED_FACTS_NATIVE_RAW_REPARSED' | 'COMMITTED_FACTS_RAW_UNREPARSED' | 'ORIGINAL_RECEIPT_REPARSED_AND_TASK_INDEX'
  observations: Array<Record<string, unknown>>
}
export interface V2ImportedResourceHistoryPage extends Omit<V2CollectionHistoryPage,'evidence'|'items'> {
  evidence: 'MACHINE_RESOURCE_RETURN_RECONCILED'
  items: V2ImportedResourceHistoryItem[]
  sources: Array<{source_id:string;name:string}>
  next_cursor: {observed_at_ns:string;task_id:string}|null
}
export async function getV2ImportedResourceHistory(
  scope:{siteId:string;launchId:string;deviceId:string;addressId:string;operation:V2CollectionHistoryOperation},
  range:{afterObservedAtNs:string;beforeObservedAtNs:string;afterTaskId?:string;sourceId?:string;signal?:AbortSignal},
):Promise<V2ImportedResourceHistoryPage> {
  const params=new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId,device_id:scope.deviceId,
    address_id:scope.addressId,operation:scope.operation,after_observed_at_ns:range.afterObservedAtNs,before_observed_at_ns:range.beforeObservedAtNs})
  if(range.afterTaskId)params.set('after_task_id',range.afterTaskId)
  if(range.sourceId)params.set('source_id',range.sourceId)
  const page = await apiRequest<V2ImportedResourceWirePage>(`/api/v2/integer/history-index/resource-return?${params}`,{signal:range.signal,coalesce:false})
  return decodeImportedResourcePage(page)
}
