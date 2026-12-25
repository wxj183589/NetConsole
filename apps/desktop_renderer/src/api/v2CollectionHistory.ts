import { apiRequest } from './client'
import { getRuntimeConfig, resolveApiUrl } from '../platform/runtime'

const DESKTOP_SESSION_HEADER = 'X-NetConsole-Session'

export type V2CollectionHistoryOperation = 'FIT_AP_OPTICAL' | 'SWITCH_LLDP' | 'AC_MESH_LINK' | 'MR_MESH_LINK' | 'MR_MESH_SWITCH_HISTORY' | 'HEARTBEAT' | 'SYSLOG' | 'AC_FIT_AP_RESOURCES' | 'SWITCH_PORT_INVENTORY' | 'CONFIG_SNAPSHOT'

export type V2SwitchPortUnpublishedReason = 'SWITCH_PORT_INCOMPLETE_PAGING'
  | 'SWITCH_PORT_MISSING_COMMAND_EVIDENCE' | 'SWITCH_PORT_COMMAND_FAILED'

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
  unpublished_reason?: V2SwitchPortUnpublishedReason | null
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
  unpublished_reason?: V2SwitchPortUnpublishedReason | null
}

export function getV2CollectionHistory(
  scope: { siteId: string; launchId: string; operation: V2CollectionHistoryOperation; deviceId?: string; addressId?: string },
  options: { afterObservedAtNs?: string; afterTaskId?: string; beforeObservedAtNs?: string; limit?: number; signal?: AbortSignal } = {},
): Promise<V2CollectionHistoryPage> {
  const params = new URLSearchParams({
    site_id: scope.siteId, requested_launch_id: scope.launchId, operation: scope.operation,
    after_observed_at_ns: options.afterObservedAtNs ?? '0', limit: String(options.limit ?? 100),
  })
  if (options.afterTaskId !== undefined) params.set('after_task_id', options.afterTaskId)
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

/** Verified evidence binds the returned payload hash to the authenticated backend's committed receipt. */
export async function getV2CollectionHistoryRawEvidence(
  scope: { siteId: string; launchId: string }, taskId: string, receiptDigest: string, signal?: AbortSignal,
  importedMr?: {deviceId: string; addressId: string; operation?: V2CollectionHistoryOperation},
): Promise<Uint8Array> {
  if (!/^[0-9a-f]{64}$/.test(receiptDigest)) throw new Error('未登记 Raw 收据摘要，不读取该证据。')
  const runtime = getRuntimeConfig()
  const response = await fetch(resolveApiUrl(
    `/api/v2/integer/${importedMr ? (importedMr.operation === 'AC_MESH_LINK' ? 'history-index/ac-mesh-return' : importedMr.operation === 'MR_MESH_LINK' || !importedMr.operation ? 'history-index/mr-mesh-return' : 'history-index/resource-return') : 'collection-history'}/${encodeURIComponent(taskId)}/raw?${new URLSearchParams({
      site_id: scope.siteId, requested_launch_id: scope.launchId,
      ...(importedMr ? {device_id:importedMr.deviceId,address_id:importedMr.addressId,...(importedMr.operation && !["AC_MESH_LINK","MR_MESH_LINK"].includes(importedMr.operation) ? {operation:importedMr.operation} : {})} : {}),
    })}`,
  ), {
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
  if (payload.byteLength < 1 || payload.byteLength > 4 * 1024 * 1024) throw new Error('Raw 历史证据长度无效。')
  const digest = await crypto.subtle.digest('SHA-256', payload)
  const actual = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('')
  if (actual !== payloadHash) throw new Error('Raw SHA-256 校验不匹配，未显示证据。')
  return new Uint8Array(payload)
}

export interface V2ImportedMrMeshPage extends Omit<V2CollectionHistoryPage, 'evidence'> {
  evidence: 'MACHINE_RETURN_RECONCILED'
  next_cursor: { observed_at_ns: string; task_id: string } | null
}

export function getV2ImportedMrMeshHistory(
  scope: { siteId: string; launchId: string; deviceId: string; addressId: string; operation?: "AC_MESH_LINK" | "MR_MESH_LINK" },
  range: { afterObservedAtNs: string; beforeObservedAtNs: string; afterTaskId?: string; signal?: AbortSignal },
): Promise<V2ImportedMrMeshPage> {
  const params = new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId,
    device_id:scope.deviceId,address_id:scope.addressId,after_observed_at_ns:range.afterObservedAtNs,before_observed_at_ns:range.beforeObservedAtNs})
  if (range.afterTaskId) params.set('after_task_id',range.afterTaskId)
  return apiRequest<V2ImportedMrMeshPage>(`/api/v2/integer/history-index/${scope.operation === "AC_MESH_LINK" ? "ac" : "mr"}-mesh-return?${params}`,{signal:range.signal,coalesce:false})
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
export function getV2ImportedResourceHistory(
  scope:{siteId:string;launchId:string;deviceId:string;addressId:string;operation:V2CollectionHistoryOperation},
  range:{afterObservedAtNs:string;beforeObservedAtNs:string;afterTaskId?:string;sourceId?:string;signal?:AbortSignal},
):Promise<V2ImportedResourceHistoryPage> {
  const params=new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId,device_id:scope.deviceId,
    address_id:scope.addressId,operation:scope.operation,after_observed_at_ns:range.afterObservedAtNs,before_observed_at_ns:range.beforeObservedAtNs})
  if(range.afterTaskId)params.set('after_task_id',range.afterTaskId)
  if(range.sourceId)params.set('source_id',range.sourceId)
  return apiRequest<V2ImportedResourceHistoryPage>(`/api/v2/integer/history-index/resource-return?${params}`,{signal:range.signal,coalesce:false})
}
