import type {
  V2SwitchBatchRequest, V2SwitchBatchResult,
} from '../../../desktop_electron/src/shared/bridge'
import { getPlatformAdapter } from '../platform/runtime'

export type { V2SwitchBatchItemResult, V2SwitchBatchOperation, V2SwitchBatchTarget, V2SwitchBatchRequest, V2SwitchBatchResult } from '../../../desktop_electron/src/shared/bridge'

function assertSwitchBatchResult(value: V2SwitchBatchResult, request: V2SwitchBatchRequest): V2SwitchBatchResult {
  const targets = new Map(request.targets.map(target => [`${target.device_id}:${target.address_id}`, target]))
  const seen = new Set<string>()
  if (!value || !['completed', 'partial', 'failed', 'cancelled', 'unconfirmed'].includes(value.status)
    || !Array.isArray(value.items)
    || value.items.some(item => !item || typeof item !== 'object'
      || !targets.has(`${item.device_id}:${item.address_id}`)
      || item.role !== targets.get(`${item.device_id}:${item.address_id}`)?.role
      || item.address !== targets.get(`${item.device_id}:${item.address_id}`)?.address
      || (() => {
        const key = `${item.device_id}:${item.address_id}`
        const duplicate = seen.has(key)
        seen.add(key)
        return duplicate
      })()
      || (item.reason !== undefined && !['target_changed', 'saved_credential_unavailable', 'cancelled', 'parse_failed', 'not_published'].includes(item.reason))
      || (item.task_id !== undefined && !(typeof item.task_id === 'string' || Number.isSafeInteger(item.task_id)))
      || (item.session_id !== undefined && !(typeof item.session_id === 'string' || Number.isSafeInteger(item.session_id)))
      || (item.fact_count !== undefined && item.fact_count !== null
        && (!Number.isSafeInteger(item.fact_count) || item.fact_count < 0))
      || (item.raw_receipt_sha256 !== undefined && item.raw_receipt_sha256 !== null
        && (typeof item.raw_receipt_sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(item.raw_receipt_sha256)))
      || (item.status === 'observed' && (item.task_id === undefined || item.session_id === undefined
        || !Number.isSafeInteger(item.fact_count) || item.fact_count < 0
        || typeof item.raw_receipt_sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(item.raw_receipt_sha256)))
      || (item.status === 'raw_only' && (item.task_id === undefined || item.session_id === undefined
        || item.fact_count !== null
        || typeof item.raw_receipt_sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(item.raw_receipt_sha256))))) {
    throw new Error('交换机批量采集返回无效结果')
  }
  return value
}

export async function startSwitchBatch(request: V2SwitchBatchRequest): Promise<V2SwitchBatchResult> {
  if (!request.targets.length) throw new Error('至少选择一台交换机')
  const adapter = getPlatformAdapter()
  if (!adapter.startV2SwitchBatch) throw new Error('当前桌面未提供正式交换机批量采集入口')
  return assertSwitchBatchResult(await adapter.startV2SwitchBatch(request), request)
}
