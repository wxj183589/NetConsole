import { apiRequest } from './client'
import { validIntegerId, type IntegerWireId } from './v2IntegerCatalog'
export type V2AcResourceBatchTarget = { readonly ac_id: string; readonly address_id: string; readonly role: 'PRIMARY' | 'BACKUP'; readonly address: string }

type AcResourceBatchItemState = 'waiting' | 'ready' | 'blocked' | 'queued' | 'preparing' | 'running'
  | 'observed' | 'raw_only' | 'failed' | 'cancelled' | 'not_submitted' | 'readback_unconfirmed' | 'drain_unconfirmed'

export interface AcResourceBatchItem extends V2AcResourceBatchTarget {
  name: string | null
  state: AcResourceBatchItemState
  reason: string | null
  task_id: string | null
  session_id: string | null
  fact_count: number | null
  raw_receipt_sha256: string | null
}

export interface AcResourceBatchStatus {
  site_id: string
  launch_id: string
  batch_id: string | null
  status: 'idle' | 'preflight' | 'running' | 'completed' | 'cancelled' | 'partial' | 'failed' | 'drain_unconfirmed'
  items: AcResourceBatchItem[]
}

export interface PriorAcResourceBatchStatus extends AcResourceBatchStatus {
  batch_id: string
  batch_launch_id: string
  status: 'completed' | 'partial' | 'drain_unconfirmed'
  selected_count: number
}

interface BatchScope { siteId: IntegerWireId; launchId: string }

function id(value: unknown): value is IntegerWireId {
  return typeof value === 'number'
    ? Number.isSafeInteger(value) && value > 0
    : typeof value === 'string' && validIntegerId(value)
}

function check(scope: BatchScope, value: AcResourceBatchStatus, expectedBatchId?: string): AcResourceBatchStatus {
  if (!value || String(value.site_id) !== String(scope.siteId) || value.launch_id !== scope.launchId
    || (expectedBatchId !== undefined && value.batch_id !== expectedBatchId)
    || !['idle', 'preflight', 'running', 'completed', 'cancelled', 'partial', 'failed', 'drain_unconfirmed'].includes(value.status)
    || (value.batch_id === null ? value.status !== 'idle' : !/^[0-9a-f]{32}$/.test(value.batch_id))
    || !Array.isArray(value.items) || value.items.length > 1000) throw new Error('AC/FIT-AP 批量范围无效')
  const seen = new Set<string>()
  for (const item of value.items) {
    const factCount = item?.fact_count
    if (!item || !id(item.ac_id) || !id(item.address_id) || !['PRIMARY', 'BACKUP'].includes(item.role)
      || typeof item.address !== 'string' || item.address.length < 1 || item.address.length > 45
      || seen.has(String(item.ac_id)) || (item.name !== null && typeof item.name !== 'string')
      || !['waiting', 'ready', 'blocked', 'queued', 'preparing', 'running', 'observed', 'raw_only', 'failed', 'cancelled', 'not_submitted', 'readback_unconfirmed', 'drain_unconfirmed'].includes(item.state)
      || (item.reason !== null && typeof item.reason !== 'string')
      || (item.task_id !== null && !id(item.task_id)) || (item.session_id !== null && !id(item.session_id))
      || (factCount !== null && (!Number.isSafeInteger(factCount) || factCount < 0))
      || (item.raw_receipt_sha256 !== null && !/^[0-9a-f]{64}$/.test(item.raw_receipt_sha256))) throw new Error('AC/FIT-AP 批量结果无效')
    if (['observed', 'raw_only'].includes(item.state)
      && (!item.task_id || !item.session_id || typeof item.raw_receipt_sha256 !== 'string'
        || (item.state === 'observed'
          ? typeof factCount !== 'number' || !Number.isSafeInteger(factCount) || factCount < 0
          : factCount !== null))) throw new Error('AC/FIT-AP 批量持久证据无效')
    seen.add(String(item.ac_id))
  }
  return value
}

export async function getAcResourceBatch(scope: BatchScope, signal?: AbortSignal, expectedBatchId?: string): Promise<AcResourceBatchStatus> {
  const query = new URLSearchParams({ site_id: String(scope.siteId), requested_launch_id: scope.launchId })
  return check(scope, await apiRequest<AcResourceBatchStatus>(
    `/api/v2/integer/catalog/ac-fit-ap-resources/batch/status?${query}`, { signal, coalesce: false },
  ), expectedBatchId)
}

export async function getPriorAcResourceBatchForTask(scope: BatchScope, target: {
  taskId: IntegerWireId; sessionId: IntegerWireId; acId: IntegerWireId; addressId: IntegerWireId; role: 'PRIMARY' | 'BACKUP';
}, signal: AbortSignal): Promise<PriorAcResourceBatchStatus> {
  const integers = [scope.siteId, target.taskId, target.sessionId, target.acId, target.addressId]
  if (!integers.every(id) || !/^[0-9a-f]{32}$/.test(scope.launchId)) throw new Error('AC/FIT-AP 历史批量范围无效')
  const query = new URLSearchParams({ site_id: String(scope.siteId), requested_launch_id: scope.launchId,
    task_id: String(target.taskId), session_id: String(target.sessionId) })
  const batch = await apiRequest<PriorAcResourceBatchStatus>(
    `/api/v2/integer/catalog/ac-fit-ap-resources/batch/status?${query}`, { signal, coalesce: false },
  )
  signal.throwIfAborted()
  check(scope, batch)
  const selected = batch.items.filter(item => String(item.task_id) === String(target.taskId)
    && String(item.session_id) === String(target.sessionId))
  const drainUnconfirmed = batch.items.some(item => item.state === 'drain_unconfirmed')
  if (typeof batch.batch_id !== 'string' || typeof batch.batch_launch_id !== 'string'
    || !/^[0-9a-f]{32}$/.test(batch.batch_launch_id) || batch.batch_launch_id === scope.launchId
    || !['completed', 'partial', 'drain_unconfirmed'].includes(batch.status)
    || (batch.status === 'drain_unconfirmed') !== drainUnconfirmed
    || !Number.isInteger(batch.selected_count) || batch.selected_count < batch.items.length || batch.selected_count > 1000
    || (batch.status === 'completed' && (batch.selected_count !== batch.items.length
      || batch.items.some(item => item.state !== 'observed' && item.state !== 'raw_only')))
    || batch.items.some(item => !item.task_id || !item.session_id
      || !['observed', 'raw_only', 'failed', 'cancelled', 'drain_unconfirmed'].includes(item.state)
      || (item.state === 'drain_unconfirmed' && (item.fact_count !== null || item.raw_receipt_sha256 !== null)))
    || selected.length !== 1 || String(selected[0]?.ac_id) !== String(target.acId)
    || String(selected[0]?.address_id) !== String(target.addressId) || selected[0]?.role !== target.role) {
    throw new Error('AC/FIT-AP 历史批量证据与所选任务不一致')
  }
  return batch
}

export async function stopAcResourceBatch(scope: BatchScope, batchId: string, signal?: AbortSignal): Promise<AcResourceBatchStatus> {
  if (!/^[0-9a-f]{32}$/.test(batchId)) throw new Error('AC/FIT-AP 批量标识无效')
  const query = new URLSearchParams({ site_id: String(scope.siteId), requested_launch_id: scope.launchId, batch_id: batchId })
  return check(scope, await apiRequest<AcResourceBatchStatus>(
    `/api/v2/integer/catalog/ac-fit-ap-resources/batch/stop?${query}`, { method: 'POST', signal, coalesce: false },
  ), batchId)
}
