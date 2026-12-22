import { apiRequest } from './client'
import { getRuntimeConfig, resolveApiUrl } from '../platform/runtime'

const DESKTOP_SESSION_HEADER = 'X-NetConsole-Session'

export type V2CollectionHistoryOperation = 'FIT_AP_OPTICAL' | 'SWITCH_LLDP' | 'AC_MESH_LINK' | 'MR_MESH_LINK' | 'HEARTBEAT' | 'SYSLOG' | 'AC_FIT_AP_RESOURCES' | 'SWITCH_PORT_INVENTORY'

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

export function getV2CollectionHistory(
  scope: { siteId: string; launchId: string; operation: V2CollectionHistoryOperation; deviceId?: string; addressId?: string },
  options: { afterObservedAtNs?: string; beforeObservedAtNs?: string; limit?: number; signal?: AbortSignal } = {},
): Promise<V2CollectionHistoryPage> {
  const params = new URLSearchParams({
    site_id: scope.siteId, requested_launch_id: scope.launchId, operation: scope.operation,
    after_observed_at_ns: options.afterObservedAtNs ?? '0', limit: String(options.limit ?? 100),
  })
  if (scope.deviceId !== undefined) params.set('device_id', scope.deviceId)
  if (scope.addressId !== undefined) params.set('address_id', scope.addressId)
  if (options.beforeObservedAtNs !== undefined) params.set('before_observed_at_ns', options.beforeObservedAtNs)
  return apiRequest<V2CollectionHistoryPage>(
    `/api/v2/integer/collection-history?${params}`,
    options.signal ? { signal: options.signal, coalesce: false } : { coalesce: false },
  )
}

export function getV2CollectionTaskStatus(
  scope: { siteId: string; launchId: string }, taskId: string, signal?: AbortSignal,
): Promise<V2CollectionTaskStatus> {
  const params = new URLSearchParams({ site_id: scope.siteId, requested_launch_id: scope.launchId })
  return apiRequest<V2CollectionTaskStatus>(
    `/api/v2/integer/collection-tasks/${encodeURIComponent(taskId)}?${params}`,
    signal ? { signal, coalesce: false } : { coalesce: false },
  )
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
