import { apiRequest } from './client'

export type IntegerWireId = number | string

export interface IntegerRuntimeReady {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  status: 'ready'
  profile?: 'persistent-readonly'
  /** Explicit pinned site version returned by the split read-only product. Not a write capability. */
  site_schema?: number
  /** Diagnostic for this bound launch. It confers no capability. */
  launch_fallback_reason?: 'PRIOR_LAUNCH_CLOSE_PROOF_MISSING'
  write_enabled?: boolean
  enrolled_history_read?: boolean
  /** Ordinary enrolled product can edit names and organization, not IDs/addresses/type. */
  metadata_edit_enabled?: boolean
  device_archive_metadata_edit_enabled?: boolean
  rail_placement_edit_enabled?: boolean
  rail_vehicle_create_enabled?: boolean
  rail_vehicle_edit_enabled?: boolean
  rail_vehicle_assignment_write_enabled?: boolean
  /** Ordinary product may allocate a new device with a primary address. */
  device_create_enabled?: boolean
  /** Ordinary protected retirement preserves historical identity. */
  device_retire_enabled?: boolean
  device_replacement_enabled?: boolean
  device_primary_address_change_enabled?: boolean
  device_backup_address_change_enabled?: boolean
  device_management_address_role_swap_enabled?: boolean
  device_batch_organization_enabled?: boolean
  device_batch_retire_enabled?: boolean
  device_batch_create_enabled?: boolean
  device_port_create_enabled?: boolean
  device_port_batch_create_enabled?: boolean
  fit_ap_controller_create_enabled?: boolean
  fit_ap_controller_replace_enabled?: boolean
  /** Existing primary may retain identity while a previously absent backup is enrolled. */
  device_backup_add_enabled?: boolean
  device_primary_add_enabled?: boolean
  /** Exact ordinary organization rename, never organization creation, move or deletion. */
  organization_rename_enabled?: boolean
  organization_move_enabled?: boolean
  organization_create_enabled?: boolean
  site_create_enabled?: boolean
  site_rename_enabled?: boolean
  site_health_check_enabled?: boolean
  organization_retire_unused_enabled?: boolean
  /** Host permits a no-evidence correction request; the writer still proves eligibility. */
  address_correction_enabled?: boolean
  /** Enrolled product runtime can admit a user-selected native Quick Ping. */
  quick_ping_runtime_admission?: boolean
  quick_ping_batch_supported?: boolean
  quick_ping_batch_admission?: boolean
  /** Scheduler reservation slots, not actual durable Task states. */
  collection_finite_budget?: { dispatched_slots: number; pending_tickets: number; parked_native_slots?: number; max_active_slots: number; max_admitted_tickets: number; reserved_raw_bytes: number; raw_budget_bytes: number; admission_closed: boolean }
  collection_disk_resources?: { free_bytes: number|null; finite_raw_headroom_bytes: number; minimum_remaining_bytes: number; host_cpu_percent?: number|null; backend_rss_bytes?: number|null; action: string; reasons: string[] }
  /** Backend proved an unused enrolled site is eligible for initial local provenance setup. */
  quick_ping_local_source_setup?: boolean
}

export interface IntegerCatalogDevice {
  device_id: IntegerWireId
  name: string
  kind: string
  org_id: IntegerWireId | null
  retired: boolean
}

export interface IntegerCatalogDevicePage {
  launch_id: string
  site_id: IntegerWireId
  items: IntegerCatalogDevice[]
  next_cursor: IntegerWireId | null
  has_more: boolean
}

export function getIntegerRuntimeReady(signal?: AbortSignal): Promise<IntegerRuntimeReady> {
  return apiRequest<IntegerRuntimeReady>(
    '/api/v2/integer/ready',
    signal ? { signal, coalesce: false } : { coalesce: false },
  )
}

export function listIntegerCatalogDevices(
  siteId: string,
  options: { afterId?: IntegerWireId; limit?: number; signal?: AbortSignal; kind?: 'switch' | 'ac' | 'fit_ap' | 'mr' | 'other'; search?: { field: 'name' | 'device_id'; value: string } } = {},
): Promise<IntegerCatalogDevicePage> {
  const params = new URLSearchParams({ site_id: siteId, limit: String(options.limit ?? 500) })
  if (options.afterId !== undefined) params.set('after_id', String(options.afterId))
  if (options.kind !== undefined) params.set('kind', options.kind)
  if (options.search) params.set(options.search.field, options.search.value)
  return apiRequest<IntegerCatalogDevicePage>(
    `/api/v2/integer/catalog/devices?${params}`,
    options.signal ? { signal: options.signal, coalesce: false } : { coalesce: false },
  )
}

export interface IntegerCatalogOrganization {
  retired?: boolean
  org_id: IntegerWireId
  parent_org_id: IntegerWireId | null
  name: string
  kind: string
}

export interface IntegerCatalogOrganizationPage {
  launch_id: string
  site_id: IntegerWireId
  items: IntegerCatalogOrganization[]
  next_cursor: IntegerWireId | null
  has_more: boolean
}

export interface IntegerCatalogSiteProfile {
  site_id: IntegerWireId
  display_name: string
  line_org_id: IntegerWireId
}

export interface IntegerCatalogSiteProfileResponse {
  launch_id: string
  site_id: IntegerWireId
  site_profile: IntegerCatalogSiteProfile
}

export function getIntegerCatalogSiteProfile(
  siteId: string, options: { signal?: AbortSignal } = {},
): Promise<IntegerCatalogSiteProfileResponse> {
  const params = new URLSearchParams({ site_id: siteId })
  return apiRequest<IntegerCatalogSiteProfileResponse>(
    `/api/v2/integer/catalog/site-profile?${params}`,
    options.signal ? { signal: options.signal, coalesce: false } : { coalesce: false },
  )
}

export function listIntegerCatalogOrganizations(
  siteId: string,
  options: { afterId?: IntegerWireId; signal?: AbortSignal } = {},
): Promise<IntegerCatalogOrganizationPage> {
  const params = new URLSearchParams({ site_id: siteId, limit: '100' })
  if (options.afterId !== undefined) params.set('after_id', String(options.afterId))
  return apiRequest<IntegerCatalogOrganizationPage>(
    `/api/v2/integer/catalog/organizations?${params}`,
    options.signal ? { signal: options.signal, coalesce: false } : { coalesce: false },
  )
}

interface IntegerCatalogRelatedPage<T> {
  items: T[]
  next_cursor: IntegerWireId | null
  has_more: boolean
}

export interface IntegerCatalogDeviceDetail {
  launch_id: string
  site_id: IntegerWireId
  device: IntegerCatalogDevice
  controller_id: IntegerWireId | null
  controller_assignment_period?: string
  addresses: IntegerCatalogRelatedPage<{ address_id: IntegerWireId; role: string; address: string }>
  ports: IntegerCatalogRelatedPage<{ port_id: IntegerWireId; name: string }>
}

export interface IntegerDeviceWritePayload {
  name: string
  kind: string
  org_id: IntegerWireId | null
  primary_address: string | null
  backup_address: string | null
}

type IntegerDeviceEditMetadata = Pick<IntegerDeviceWritePayload, 'name' | 'kind' | 'org_id'>
type IntegerDeviceEditBaseline = { expected_name: string; expected_kind: string; expected_org_id: IntegerWireId | null }
export type IntegerDeviceUpdatePayload = IntegerDeviceEditMetadata & IntegerDeviceEditBaseline
  & (Partial<Pick<IntegerDeviceWritePayload, 'primary_address' | 'backup_address'>>
    & Partial<{ expected_primary_address: string | null; expected_backup_address: string | null }>)

export interface IntegerDeviceWriteResult {
  launch_id: string
  site_id: IntegerWireId
  device_id: IntegerWireId
  retired?: boolean
}

export function createIntegerCatalogDevice(
  siteId: string, payload: IntegerDeviceWritePayload,
): Promise<IntegerDeviceWriteResult> {
  return apiRequest<IntegerDeviceWriteResult>(
    `/api/v2/integer/catalog/devices?site_id=${encodeURIComponent(siteId)}`,
    { method: 'POST', body: JSON.stringify(payload), coalesce: false },
  )
}

export function updateIntegerCatalogDevice(
  siteId: string, deviceId: string, payload: IntegerDeviceUpdatePayload,
): Promise<IntegerDeviceWriteResult> {
  return apiRequest<IntegerDeviceWriteResult>(
    `/api/v2/integer/catalog/devices/${encodeURIComponent(deviceId)}?site_id=${encodeURIComponent(siteId)}`,
    { method: 'PUT', body: JSON.stringify(payload), coalesce: false },
  )
}

export function retireIntegerCatalogDevice(
  siteId: string, deviceId: string,
): Promise<IntegerDeviceWriteResult> {
  return apiRequest<IntegerDeviceWriteResult>(
    `/api/v2/integer/catalog/devices/${encodeURIComponent(deviceId)}?site_id=${encodeURIComponent(siteId)}`,
    { method: 'DELETE', coalesce: false },
  )
}

export interface IntegerQuickPingStart {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  status: 'ready' | 'running' | 'completed' | 'cancelled' | 'failed' | 'drain_unconfirmed'
  task_id?: IntegerWireId
  session_id?: IntegerWireId
  facts?: number
  completion_witness?: 'PERSISTED' | 'UNCONFIRMED' | 'NOT_REQUESTED'
  reason?: 'QUICK_PING_NATIVE_DEADLINE'
}

export interface IntegerQuickPingStatus extends IntegerQuickPingStart {
  status: 'ready' | 'running' | 'completed' | 'cancelled' | 'failed' | 'drain_unconfirmed'
  raw_records?: number
  drain_unconfirmed?: boolean
}

export interface IntegerQuickPingConfiguration {
  packet_size: number
  probe_count: number
  interval_ms: number
  timeout_ms: number
}

export interface IntegerQuickPingApprovedTarget {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  device_id: IntegerWireId
  address_id: IntegerWireId
  role: 'PRIMARY' | 'BACKUP'
  address: string
  configuration: IntegerQuickPingConfiguration
}

export interface IntegerQuickPingFact {
  probe_sequence: IntegerWireId
  received_at: string
  outcome: 'REPLY' | 'NO_REPLY'
  rtt_ms: number | null
  raw_receipt_sha256?: string
}

export interface IntegerQuickPingHistoryTarget {
  device_id: IntegerWireId
  address_id: IntegerWireId
  role: 'PRIMARY' | 'BACKUP'
  approved_address: string | null
}

export interface IntegerQuickPingRawReceipt {
  sequence: number
  received_at: string
  receipt_sha256: string
}

export interface IntegerQuickPingHistory {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  task_id: IntegerWireId
  session_id: IntegerWireId
  prior_launch_id?: string
  evidence?: 'ENROLLED_TASKS_RAW_FACTS_RECONCILED' | 'ENROLLED_MACHINE_RETURN_RAW_FACTS_RECONCILED' | 'MANIFEST_BOUND_COMMITTED_FACTS' | 'ENROLLED_TASKS_RAW_DEADLINE_RECONCILED'
  reason?: 'QUICK_PING_NATIVE_DEADLINE'
  raw_receipts?: IntegerQuickPingRawReceipt[]
  source_id?: IntegerWireId
  generation_id?: IntegerWireId
  has_more?: boolean
  next_cursor?: number | null
  target?: IntegerQuickPingHistoryTarget
  facts: IntegerQuickPingFact[]
}

export function quickPingDeadlineReceipts(history: IntegerQuickPingHistory): IntegerQuickPingRawReceipt[] | null {
  const receipts = history.raw_receipts
  if (history.evidence !== 'ENROLLED_TASKS_RAW_DEADLINE_RECONCILED' || history.reason !== 'QUICK_PING_NATIVE_DEADLINE'
    || !Array.isArray(history.facts) || history.facts.length !== 0 || !Array.isArray(receipts) || receipts.length > 3) return null
  let previous = -1
  for (const receipt of receipts) {
    if (!receipt || !Number.isInteger(receipt.sequence) || receipt.sequence <= previous || receipt.sequence > 2
      || typeof receipt.received_at !== 'string' || !Number.isFinite(Date.parse(receipt.received_at))
      || typeof receipt.receipt_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(receipt.receipt_sha256)) return null
    previous = receipt.sequence
  }
  return receipts
}

/** Decode the backend's compact numeric ID or canonical >2^53-1 decimal ID without precision loss. */
export function integerQuickPingIdText(value: unknown): string | null {
  if (typeof value === 'number') return Number.isSafeInteger(value) && value > 0 ? String(value) : null
  if (typeof value !== 'string' || !/^[1-9][0-9]{15,18}$/.test(value)) return null
  const id = BigInt(value)
  return id > BigInt(Number.MAX_SAFE_INTEGER) && id <= 9223372036854775807n ? value : null
}

/** Parse only authoritative returned identity; missing metadata cannot be inferred from current Catalog. */
export function quickPingHistoryTarget(value: unknown): {
  deviceId: string; addressId: string; role: 'PRIMARY' | 'BACKUP'; approvedAddress: string | null
} | undefined {
  if (value === undefined) return undefined
  if (!value || typeof value !== 'object') throw new Error('Host 返回的 Quick Ping 地址身份无效')
  const target = value as Partial<IntegerQuickPingHistoryTarget>
  const deviceId = integerQuickPingIdText(target.device_id)
  const addressId = integerQuickPingIdText(target.address_id)
  if (!deviceId || !addressId || target.role !== 'PRIMARY' && target.role !== 'BACKUP'
      || !(target.approved_address === null || typeof target.approved_address === 'string'
        && target.approved_address.length > 0 && target.approved_address.length <= 64)) {
    throw new Error('Host 返回的 Quick Ping 地址身份无效')
  }
  return { deviceId, addressId, role: target.role, approvedAddress: target.approved_address }
}

export function quickPingScopeMatches(
  result: { site_id: IntegerWireId; launch_id: string }, siteId: string, launchId: string,
): boolean {
  return String(result.site_id) === siteId && result.launch_id === launchId
}

export function validIntegerId(value: string): boolean {
  return /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n
}

export interface QuickPingCorrelation {
  priorLaunchId: string
  taskId: string
  sessionId: string
}

/** Decode display-only correlation IDs, never an authorization credential. */
export function parseQuickPingCorrelation(value: string): QuickPingCorrelation | null {
  const decoded = /^nc-v2-quick-ping:v1:([0-9a-f]{32}):([1-9][0-9]{0,18}):([1-9][0-9]{0,18})$/.exec(value)
  if (!decoded || decoded[0] !== value || !validIntegerId(decoded[2]!) || !validIntegerId(decoded[3]!)) return null
  return { priorLaunchId: decoded[1]!, taskId: decoded[2]!, sessionId: decoded[3]! }
}

export function formatQuickPingCorrelation(priorLaunchId: string, taskId: string, sessionId: string): string | null {
  const value = `nc-v2-quick-ping:v1:${priorLaunchId}:${taskId}:${sessionId}`
  return parseQuickPingCorrelation(value) ? value : null
}

export interface IntegerQuickPingHistoryOptions {
  priorLaunchId?: string
  afterProbeSequence?: number
  limit?: number
  receivedFrom?: string
  receivedBefore?: string
  signal?: AbortSignal
}

export interface IntegerQuickPingSelection {
  deviceId: string
  addressId: string
}
function quickPingSelectedTarget(selection: IntegerQuickPingSelection): { device_id: string; address_id: string } {
  if (typeof selection.deviceId !== 'string' || typeof selection.addressId !== 'string'
    || selection.deviceId !== selection.deviceId.trim() || selection.addressId !== selection.addressId.trim()
    || !validIntegerId(selection.deviceId) || !validIntegerId(selection.addressId)) {
    throw new Error('请选择有效的整数设备及管理地址')
  }
  return { device_id: selection.deviceId, address_id: selection.addressId }
}

export function registerIntegerQuickPingLocalSource(
  siteId: string, launchId: string, selection: IntegerQuickPingSelection, signal?: AbortSignal,
): Promise<{ model: 'netconsole-v2-integer'; schema_version: 1; site_id: IntegerWireId; launch_id: string; status: 'registered' }> {
  const params = new URLSearchParams({ site_id: siteId, launch_id: launchId })
  return apiRequest(
    `/api/v2/integer/runtime/local-source?${params}`,
    { method: 'POST', body: JSON.stringify(quickPingSelectedTarget(selection)), ...(signal ? { signal } : {}), coalesce: false },
  )
}

export function startIntegerQuickPing(
  siteId: string, launchId: string, signal?: AbortSignal, selection?: IntegerQuickPingSelection,
): Promise<IntegerQuickPingStart> {
  const params = new URLSearchParams({ site_id: siteId, launch_id: launchId })
  return apiRequest<IntegerQuickPingStart>(
    `/api/v2/integer/quick-ping/start?${params}`,
    { method: 'POST', ...(selection ? { body: JSON.stringify(quickPingSelectedTarget(selection)) } : {}), ...(signal ? { signal } : {}), coalesce: false },
  )
}

export function getIntegerQuickPingStatus(
  siteId: string, launchId: string, signal?: AbortSignal,
): Promise<IntegerQuickPingStatus> {
  const params = new URLSearchParams({ site_id: siteId, launch_id: launchId })
  return apiRequest<IntegerQuickPingStatus>(
    `/api/v2/integer/quick-ping/status?${params}`,
    signal ? { signal, coalesce: false } : { coalesce: false },
  )
}

export function stopIntegerQuickPing(
  siteId: string, launchId: string, signal?: AbortSignal,
): Promise<IntegerQuickPingStatus> {
  const params = new URLSearchParams({ site_id: siteId, launch_id: launchId })
  return apiRequest<IntegerQuickPingStatus>(
    `/api/v2/integer/quick-ping/stop?${params}`,
    { method: 'POST', ...(signal ? { signal } : {}), coalesce: false },
  )
}

export interface IntegerQuickPingBatchItem {
  device_id: IntegerWireId
  address_id: IntegerWireId
  role: 'PRIMARY' | 'BACKUP' | null
  address: string | null
  state: 'NOT_STARTED' | 'QUEUED' | 'PREPARING' | 'ADMITTING' | 'RUNNING' | 'COMPLETED' | 'CANCELLED' | 'FAILED' | 'FAILED_UNCONFIRMED' | 'DRAIN_UNCONFIRMED'
  admission: string
  task_id: IntegerWireId | null
  session_id: IntegerWireId | null
  persisted_state: string | null
  facts: number | null
  raw_records: number | null
  raw_receipt_sha256?: string | null
  reason: string | null
}
export interface IntegerQuickPingBatch {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  status: 'ready' | 'running' | 'completed' | 'partial' | 'cancelled' | 'drain_unconfirmed' | 'failed'
  batch_sequence: number
  drain_unconfirmed: boolean
  items: IntegerQuickPingBatchItem[]
}
export function startIntegerQuickPingBatch(siteId:string,launchId:string,selection:IntegerQuickPingSelection[],signal?:AbortSignal,requestToken?:string):Promise<IntegerQuickPingBatch> {
  if (!Array.isArray(selection) || selection.length < 1 || selection.length > 64) throw new Error('请选择 1 至 64 个管理地址')
  const targets = selection.map(quickPingSelectedTarget)
  if (new Set(targets.map(t => `${t.device_id}:${t.address_id}`)).size !== targets.length) throw new Error('管理地址选择重复')
  const params = new URLSearchParams({site_id:siteId,launch_id:launchId})
  if (requestToken !== undefined) {
    if (!/^[0-9a-f]{32}$/.test(requestToken)) throw new Error('批量请求标识无效')
    params.set('request_token',requestToken)
  }
  return apiRequest(`/api/v2/integer/quick-ping/batch/start?${params}`,{
    method:'POST',body:JSON.stringify({targets}),...(signal?{signal}:{}),coalesce:false,
  })
}
export function getIntegerQuickPingBatchStatus(siteId:string,launchId:string,signal?:AbortSignal):Promise<IntegerQuickPingBatch> {
  const params = new URLSearchParams({site_id:siteId,launch_id:launchId})
  return apiRequest(`/api/v2/integer/quick-ping/batch/status?${params}`,{...(signal?{signal}:{}),coalesce:false})
}
export function stopIntegerQuickPingBatch(siteId:string,launchId:string,signal?:AbortSignal,expected?:{requestToken:string}|{batchSequence:number}):Promise<IntegerQuickPingBatch> {
  const params = new URLSearchParams({site_id:siteId,launch_id:launchId})
  if (expected && 'requestToken' in expected) {
    if (!/^[0-9a-f]{32}$/.test(expected.requestToken)) throw new Error('批量请求标识无效')
    params.set('request_token',expected.requestToken)
  } else if (expected) {
    if (!Number.isSafeInteger(expected.batchSequence) || expected.batchSequence < 1) throw new Error('批量状态尚未确认')
    params.set('expected_sequence',String(expected.batchSequence))
  }
  return apiRequest(`/api/v2/integer/quick-ping/batch/stop?${params}`,{method:'POST',...(signal?{signal}:{}),coalesce:false})
}
export function getIntegerQuickPingBatchHistory(siteId:string,launchId:string,taskId:string,sessionId:string,signal?:AbortSignal):Promise<IntegerQuickPingHistory> {
  if (!validIntegerId(taskId) || !validIntegerId(sessionId)) throw new Error('选择已完成的检测结果')
  const params = new URLSearchParams({site_id:siteId,launch_id:launchId,task_id:taskId,session_id:sessionId})
  return apiRequest(`/api/v2/integer/quick-ping/batch/history?${params}`,{...(signal?{signal}:{}),coalesce:false})
}

export function getIntegerQuickPingApprovedTarget(
  siteId: string, launchId: string, signal?: AbortSignal, selection?: IntegerQuickPingSelection,
): Promise<IntegerQuickPingApprovedTarget> {
  const params = new URLSearchParams({ site_id: siteId, launch_id: launchId, ...(selection ? quickPingSelectedTarget(selection) : {}) })
  return apiRequest<IntegerQuickPingApprovedTarget>(
    `/api/v2/integer/quick-ping/target?${params}`,
    signal ? { signal, coalesce: false } : { coalesce: false },
  )
}

export function getIntegerQuickPingHistory(
  siteId: string, launchId: string, taskId: string, sessionId: string,
  options: IntegerQuickPingHistoryOptions = {},
): Promise<IntegerQuickPingHistory> {
  const params = new URLSearchParams({
    site_id: siteId, launch_id: launchId, task_id: taskId, session_id: sessionId,
  })
  if (options.priorLaunchId !== undefined) params.set('prior_launch_id', options.priorLaunchId)
  if (options.afterProbeSequence !== undefined) params.set('after_probe_sequence', String(options.afterProbeSequence))
  if (options.limit !== undefined) params.set('limit', String(options.limit))
  if (options.receivedFrom !== undefined) params.set('received_from', options.receivedFrom)
  if (options.receivedBefore !== undefined) params.set('received_before', options.receivedBefore)
  return apiRequest<IntegerQuickPingHistory>(
    `/api/v2/integer/quick-ping/history?${params}`,
    options.signal ? { signal: options.signal, coalesce: false } : { coalesce: false },
  )
}

export function getIntegerCatalogDevice(
  siteId: string, deviceId: string,
  options: { afterAddressId?: IntegerWireId; afterPortId?: IntegerWireId; inventory?: true; signal?: AbortSignal } = {},
): Promise<IntegerCatalogDeviceDetail> {
  const params = new URLSearchParams({ site_id: siteId, limit: '100' })
  if (options.inventory) params.set('inventory', 'true')
  if (options.afterAddressId !== undefined) params.set('after_address_id', String(options.afterAddressId))
  if (options.afterPortId !== undefined) params.set('after_port_id', String(options.afterPortId))
  return apiRequest<IntegerCatalogDeviceDetail>(
    `/api/v2/integer/catalog/devices/${encodeURIComponent(deviceId)}?${params}`,
    { signal: options.signal, coalesce: false },
  )
}

export function createIntegerProductSite(site: string,launch: string,displayName: string) {
  const params = new URLSearchParams({site_id:site, requested_launch_id:launch})
  return apiRequest<{site_id:IntegerWireId;launch_id:string;created_site_id:IntegerWireId;restart_required:true}>(
    `/api/v2/integer/catalog/sites?${params}`, {
      method:'POST',body:JSON.stringify({display_name:displayName,confirmed:true}),coalesce:false,
    })
}

export function renameIntegerProductSite(site:string,launch:string,expectedName:string,displayName:string) {
  const params=new URLSearchParams({site_id:site,requested_launch_id:launch})
  return apiRequest<{site_id:IntegerWireId;launch_id:string;display_name:string}>(
    `/api/v2/integer/catalog/site-profile/rename?${params}`,{
      method:'PUT',body:JSON.stringify({display_name:displayName,expected_name:expectedName,confirmed:true}),coalesce:false,
    })
}

export interface IntegerSiteDatabaseHealthResult {
  site_id:IntegerWireId
  launch_id:string
  scope:'SQLITE_STRUCTURE_AND_LOCAL_FOREIGN_KEYS_ONLY'
  checked_at:string
  volume:{total_bytes:number;free_bytes:number}|null
  databases:Array<{domain:'static'|'dynamic'|'tasks'|'history';bytes:number;status:'OK'|'ISSUES'|'TIMEOUT'|'UNCONFIRMED'}>
}
export function checkIntegerSiteDatabaseHealth(site:string,launch:string,signal?:AbortSignal):Promise<IntegerSiteDatabaseHealthResult> {
  const params=new URLSearchParams({site_id:site,requested_launch_id:launch})
  return apiRequest<IntegerSiteDatabaseHealthResult>(`/api/v2/integer/catalog/site-storage/health?${params}`,{
    method:'POST',body:JSON.stringify({confirmed:true}),coalesce:false,signal,
  })
}
