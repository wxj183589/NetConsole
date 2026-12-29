import { apiRequest } from './client'
import type { IntegerWireId } from './v2IntegerCatalog'
import { tracksideApId, type TracksideApBusinessScope } from './v2TracksideApScope'
import { getPlatformAdapter } from '../platform/runtime'
import type { V2OpticalBatchResult, V2OpticalBatchTarget } from '../../../desktop_electron/src/shared/bridge'

type State = 'waiting' | 'ready' | 'blocked' | 'queued' | 'preparing' | 'running' | 'observed' | 'raw_only' | 'failed' | 'cancelled' | 'not_submitted' | 'readback_unconfirmed' | 'drain_unconfirmed'
export interface OpticalBatchStatus {
  site_id: string
  launch_id: string
  batch_id: string | null
  status: 'idle' | 'preflight' | 'running' | 'completed' | 'cancelled' | 'partial' | 'failed' | 'drain_unconfirmed'
  items: (V2OpticalBatchTarget & { name: string | null; state: State; reason: string | null; task_id: string | null; session_id: string | null; fact_count: number | null; raw_receipt_sha256: string | null })[]
}
export interface PriorOpticalBatchStatus extends OpticalBatchStatus {
  batch_id: string
  batch_launch_id: string
  status: 'completed' | 'partial' | 'drain_unconfirmed'
  selected_count: number
}
function check(scope:TracksideApBusinessScope,v:OpticalBatchStatus,expected?:string) {
  if (!v || v.site_id !== String(scope.siteId) || v.launch_id !== scope.launchId || (expected !== undefined && v.batch_id !== expected)
    || !['idle','preflight','running','completed','cancelled','partial','failed','drain_unconfirmed'].includes(v.status)
    || (v.batch_id === null ? v.status !== 'idle' : !/^[a-f0-9]{32}$/.test(v.batch_id))
    || !Array.isArray(v.items) || v.items.length > 1000) throw new Error('AP 批量范围无效')
  const seen = new Set<string>()
  for (const row of v.items) {
    const id=tracksideApId(row.device_id);tracksideApId(row.address_id);tracksideApId(row.ac_id)
    if (seen.has(id) || !['PRIMARY','BACKUP'].includes(row.role) || typeof row.address !== 'string'
      || !['waiting','ready','blocked','queued','preparing','running','observed','raw_only','failed','cancelled','not_submitted','readback_unconfirmed','drain_unconfirmed'].includes(row.state)
      || (row.name !== null && typeof row.name !== 'string')) throw new Error('AP 批量结果无效')
    if (row.task_id !== null) tracksideApId(row.task_id)
    if (row.session_id !== null) tracksideApId(row.session_id)
    if (row.state === 'failed' && row.raw_receipt_sha256 !== null && (
      !row.task_id || !row.session_id || typeof row.raw_receipt_sha256 !== 'string'
      || !/^[a-f0-9]{64}$/.test(row.raw_receipt_sha256) || row.fact_count !== null)) throw new Error('AP 恢复原始证据无效')
    if (['observed','raw_only'].includes(row.state) && (!row.task_id || !row.session_id
      || typeof row.raw_receipt_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(row.raw_receipt_sha256)
      || (row.state === 'observed' ? !Number.isSafeInteger(row.fact_count) || row.fact_count! < 0 : row.fact_count !== null))) throw new Error('AP 批量持久证据无效')
    seen.add(id)
  }
  return v
}
export async function getOpticalBatch(scope:TracksideApBusinessScope,signal?:AbortSignal,expected?:string):Promise<OpticalBatchStatus> {
  const p = new URLSearchParams({site_id:tracksideApId(scope.siteId),requested_launch_id:scope.launchId})
  return check(scope,await apiRequest<OpticalBatchStatus>(`/api/v2/integer/catalog/fit-ap-optical/batch/status?${p}`,{signal,coalesce:false}),expected)
}

export async function getPriorOpticalBatchForTask(scope: TracksideApBusinessScope, target: {
  taskId: IntegerWireId; sessionId: IntegerWireId; fitApId: IntegerWireId; addressId: IntegerWireId; role: 'PRIMARY' | 'BACKUP'
}, signal: AbortSignal): Promise<PriorOpticalBatchStatus> {
  if (!/^[a-f0-9]{32}$/.test(scope.launchId)) throw new Error('AP 光功率历史批次范围无效')
  const fitApId = tracksideApId(target.fitApId)
  const addressId = tracksideApId(target.addressId)
  const taskId = tracksideApId(target.taskId)
  const sessionId = tracksideApId(target.sessionId)
  const params = new URLSearchParams({ site_id: tracksideApId(scope.siteId), requested_launch_id: scope.launchId,
    task_id: taskId, session_id: sessionId })
  const batch = await apiRequest<PriorOpticalBatchStatus>(
    '/api/v2/integer/catalog/fit-ap-optical/batch/status?' + params, { signal, coalesce: false },
  )
  signal.throwIfAborted()
  check(scope, batch)
  const selected = batch.items.filter(item => String(item.task_id) === taskId && String(item.session_id) === sessionId)
  const complete = batch.selected_count === batch.items.length && batch.items.every(item => item.state === 'observed')
  const status = batch.items.some(item => item.state === 'drain_unconfirmed') ? 'drain_unconfirmed' : complete ? 'completed' : 'partial'
  if (typeof batch.batch_id !== 'string' || typeof batch.batch_launch_id !== 'string'
    || !/^[a-f0-9]{32}$/.test(batch.batch_launch_id) || batch.batch_launch_id === scope.launchId
    || batch.status !== status
    || !Number.isInteger(batch.selected_count) || batch.selected_count < batch.items.length || batch.selected_count > 1000
    || batch.items.some(item => !item.task_id || !item.session_id || item.address.length < 1 || item.address.length > 45
      || !['observed', 'raw_only', 'failed', 'cancelled', 'drain_unconfirmed'].includes(item.state)
      || (item.state === 'drain_unconfirmed' && (item.fact_count !== null || item.raw_receipt_sha256 !== null)))
    || selected.length !== 1 || String(selected[0]?.device_id) !== fitApId
    || String(selected[0]?.address_id) !== addressId || selected[0]?.role !== target.role) {
    throw new Error('AP 光功率历史批次证据与所选任务不一致')
  }
  return batch
}

function checkStartResult(value: V2OpticalBatchResult): V2OpticalBatchResult {
  if (!value || (value.status === 'accepted'
    ? typeof value.batchId !== 'string' || !/^[a-f0-9]{32}$/.test(value.batchId)
    : !['cancelled', 'failed', 'unconfirmed'].includes(value.status)
      || (value.status === 'unconfirmed' && value.batchId !== undefined && (typeof value.batchId !== 'string' || !/^[a-f0-9]{32}$/.test(value.batchId))))) {
    throw new Error('AP 批量启动返回无效结果')
  }
  return value
}

export async function startOpticalBatch(targets: readonly V2OpticalBatchTarget[]): Promise<V2OpticalBatchResult> {
  if (!targets.length || targets.length > 1000) throw new Error('AP 批量目标数量无效')
  const start = getPlatformAdapter().startV2OpticalBatch
  if (!start) throw new Error('当前桌面未提供正式 AP 批量采集入口')
  return checkStartResult(await start(targets))
}

export async function stopOpticalBatch(scope:TracksideApBusinessScope,batchId:string):Promise<OpticalBatchStatus> {
  if(!/^[a-f0-9]{32}$/.test(batchId)) throw new Error('AP 批量标识无效')
  const p = new URLSearchParams({site_id:tracksideApId(scope.siteId),requested_launch_id:scope.launchId,batch_id:batchId})
  return check(scope,await apiRequest<OpticalBatchStatus>(`/api/v2/integer/catalog/fit-ap-optical/batch/stop?${p}`,{method:'POST',coalesce:false}),batchId)
}
