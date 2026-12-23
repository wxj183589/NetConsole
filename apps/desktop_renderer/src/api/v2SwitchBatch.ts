import type {
  V2SwitchBatchRequest, V2SwitchBatchResult,
} from '../../../desktop_electron/src/shared/bridge'
import { getPlatformAdapter } from '../platform/runtime'

export type { V2SwitchBatchOperation, V2SwitchBatchTarget, V2SwitchBatchRequest, V2SwitchBatchResult } from '../../../desktop_electron/src/shared/bridge'

function assertSwitchBatchResult(value: V2SwitchBatchResult): V2SwitchBatchResult {
  if (!value || !['completed', 'partial', 'failed', 'unconfirmed'].includes(value.status)
    || !Array.isArray(value.items)) throw new Error('交换机批量采集返回无效结果')
  return value
}

export async function startSwitchBatch(request: V2SwitchBatchRequest): Promise<V2SwitchBatchResult> {
  if (!request.targets.length) throw new Error('至少选择一台交换机')
  const adapter = getPlatformAdapter()
  if (!adapter.startV2SwitchBatch) throw new Error('当前桌面未提供正式交换机批量采集入口')
  return assertSwitchBatchResult(await adapter.startV2SwitchBatch(request))
}
