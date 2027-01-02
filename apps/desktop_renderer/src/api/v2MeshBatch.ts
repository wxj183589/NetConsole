import type { V2MeshBatchCancelResult, V2MeshBatchRequest, V2MeshBatchResult } from '../../../desktop_electron/src/shared/bridge'
import { getPlatformAdapter } from '../platform/runtime'

export type { V2MeshBatchCancelResult, V2MeshBatchOperation, V2MeshBatchTarget, V2MeshBatchRequest, V2MeshBatchResult } from '../../../desktop_electron/src/shared/bridge'
export type V2MeshBatchItemResult = V2MeshBatchResult['items'][number]

function assertMeshBatchResult(value: V2MeshBatchResult, request: V2MeshBatchRequest): V2MeshBatchResult {
  const targets = new Map(request.targets.map(target => [`${target.device_id}:${target.address_id}`, target]))
  const seen = new Set<string>()
  if (!value || !['completed', 'partial', 'failed', 'cancelled', 'unconfirmed'].includes(value.status)
    || !Array.isArray(value.items) || value.items.length > 64
    || value.items.some(item => !item || typeof item.device_id !== 'string' || typeof item.address_id !== 'string'
      || !targets.has(`${item.device_id}:${item.address_id}`)
      || item.role !== targets.get(`${item.device_id}:${item.address_id}`)?.role
      || item.address !== targets.get(`${item.device_id}:${item.address_id}`)?.address
      || (() => {
        const key = `${item.device_id}:${item.address_id}`
        const duplicate = seen.has(key)
        seen.add(key)
        return duplicate
      })()
      || !['PRIMARY', 'BACKUP'].includes(item.role) || typeof item.address !== 'string'
      || !['observed', 'raw_only', 'failed', 'unconfirmed'].includes(item.status)
      || (item.task_id !== undefined && !(typeof item.task_id === 'string' || Number.isSafeInteger(item.task_id)))
      || (item.session_id !== undefined && !(typeof item.session_id === 'string' || Number.isSafeInteger(item.session_id)))
      || (item.fact_count !== undefined && item.fact_count !== null
        && (!Number.isSafeInteger(item.fact_count) || item.fact_count < 0))
      || (item.raw_receipt_sha256 !== undefined && (typeof item.raw_receipt_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(item.raw_receipt_sha256)))
      || (item.status === 'observed' && (item.task_id === undefined || item.session_id === undefined
        || !Number.isSafeInteger(item.fact_count) || item.fact_count < 0
        || typeof item.raw_receipt_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(item.raw_receipt_sha256)))
      || (item.status === 'raw_only' && (item.task_id === undefined || item.session_id === undefined
        || item.fact_count !== null
        || typeof item.raw_receipt_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(item.raw_receipt_sha256))))) {
    throw new Error('MESH 批量采集返回无效结果')
  }
  if(value.status==='completed'&&(value.items.length!==request.targets.length||value.items.some(item=>item.status!=='observed')))throw new Error('MESH 批次未全部核证结构化事实')
  if(value.items.some(item=>item.status==='unconfirmed')&&value.status!=='unconfirmed')throw new Error('MESH 批次存在未确认目标')
  return value
}

export async function startMeshBatch(request: V2MeshBatchRequest): Promise<V2MeshBatchResult> {
  if (!request.targets.length) throw new Error('至少选择一个 MESH 目标')
  const adapter = getPlatformAdapter()
  if (!adapter.startV2MeshBatch) throw new Error('当前桌面未提供正式 MESH 批量采集入口')
  return assertMeshBatchResult(await adapter.startV2MeshBatch(request), request)
}

export async function cancelMeshBatch(): Promise<V2MeshBatchCancelResult> {
  const adapter = getPlatformAdapter()
  if (!adapter.cancelV2MeshBatch) throw new Error('当前桌面未提供 MESH 批量取消入口')
  return adapter.cancelV2MeshBatch()
}
