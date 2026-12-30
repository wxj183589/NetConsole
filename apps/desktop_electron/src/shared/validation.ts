import { DEVICE_PANE_LIMITS, UI_PREFERENCE_KEYS } from './bridge'
import type {
  BackendDownloadRequest,
  V2ConfigSaveForceRequest,
  ChooseSavePathOptions,
  RendererHostReport,
  RendererWorkloadReport,
  FileFilter,
  RendererReadyReport,
  SelectFileOptions,
  TaskWindowContext,
  TaskNotificationPayload,
  TaskTrayStatus,
  WorkspaceWindowOpenRequest,
  WorkspaceWindowSnapshot,
  WorkspaceTabSnapshot,
  UiPreferenceKey,
  V2MeshPreviewCheckpoint,
  SettingsActionId, SettingsDirectoryId, SettingsToolId,
  SiteStorageRestartRequest,
  ExternalToolCreateRequest,
  ExternalToolUpdateRequest,
  ExternalToolReorderRequest,
  ExternalToolCategoryReorderRequest,
  ExternalToolDeleteCategoryRequest,
  ExternalToolIconMode,
  ExternalToolLaunchMode,
  ExternalToolLaunchPrivilege,
  ExternalToolLaunchRequest,
  ExternalToolSystemReferenceCreateRequest,
  ExternalToolSystemSettingKey,
} from './bridge'

export const v2MrAcRawDownloadPath = /^\/api\/v2\/integer\/history-index\/(?:mr-mesh|ac-mesh|mr-mesh-switch-history|mr-channel-busy|mr-radio-statistics)\/([1-9][0-9]{0,18})\/result\/raw$/
export const v2SwitchHistoryReportDownloadPath = /^\/api\/v2\/integer\/tasks\/history\/([1-9][0-9]{0,18})\/(?:switch-lldp-neighbors|switch-port-facts)$/

export function validateV2ConfigSaveForceRequest(value: unknown): V2ConfigSaveForceRequest {
  const validId = (id: unknown): id is string => typeof id === 'string'
    && /^[1-9][0-9]{0,18}$/.test(id) && BigInt(id) <= 9223372036854775807n
  if (!value || typeof value !== 'object' || Object.keys(value).sort().join(',') !== 'addressId,deviceId') {
    throw new Error('Invalid V2 configuration save request')
  }
  const { addressId, deviceId } = value as Record<string, unknown>
  if (!validId(addressId) || !validId(deviceId)) throw new Error('Invalid V2 configuration save target')
  return { deviceId, addressId }
}

const MAX_FILTERS = 20
const MAX_EXTENSIONS = 32
const FILTER_NAME_MAX = 80
const EXTENSION_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,19}$/
const INVALID_FILE_NAME_RE = /[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069<>:"/\\|?*]/
const QUERY_KEY_RE = /^[A-Za-z][A-Za-z0-9_]{0,63}$/
const SENSITIVE_QUERY_KEY_RE = /(?:token|password|secret|authorization|community|passphrase)/i
const MAX_QUERY_FIELDS = 32
const MAX_QUERY_VALUE_LENGTH = 2_000
const MAX_API_PATH_LENGTH = 4_096
const MAX_CLIPBOARD_TEXT_LENGTH = 1_000_000
const MAX_WORKSPACE_ROUTE_LENGTH = 2_048
const MAX_WORKSPACE_TITLE_LENGTH = 80
const MAX_WORKSPACE_TABS = 40
const WORKSPACE_ID_RE = /^[A-Za-z0-9_-]{1,100}$/
const WORKSPACE_SAFE_TEXT_RE = /^[^\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]{1,512}$/
const WORKSPACE_INTERNAL_QUERY_KEYS = new Set(['task_window', 'workspace_window', 'workspace_window_id', 'workspace_restore'])
const EXTERNAL_TOOL_ID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i
const EXTERNAL_TOOL_NAME_MAX = 80
const EXTERNAL_TOOL_ARGUMENT_MAX = 2_000
const EXTERNAL_TOOL_ARGUMENT_COUNT_MAX = 64
const EXTERNAL_TOOL_SHELL_TOKEN_RE = /(?:&&|\|\||[|<>])/
const WORKSPACE_ALLOWED_PATHS = new Set([
  '/',
  '/network/devices',
  '/devices/archive',
  '/console',
  '/tools',
  '/ac-management',
  '/ac-management/fit-aps',
  '/ac-management/extensions',
  '/rail-transit/base-data',
  '/rail-transit/infrastructure',
  '/rail-transit/ap-design',
  '/rail-transit/train-online',
  '/rail-transit/ground-unattended',
  '/rail-transit/ground-unattended-replay',
  '/rail-transit/syslog',
  '/rail-transit/trackside-ap-business',
  '/rail-transit/mesh-analysis',
  '/rail-transit/online-mr',
  '/rail-transit/online-mr-analysis',
  '/rail-transit/history-v2',
  '/config-center',
  '/device-files',
  '/device-files/diagnostics',
  '/file-manager',
  '/tools/traffic',
  '/tools/connectivity',
  '/tools/wireless-scan',
  '/tools/network-components',
  '/tools/network-services',
  '/network-tools/traffic',
  '/network-tools/toolbox',
  '/network-tools/wireless-scan',
  '/tasks',
  '/tasks/diagnostic',
  '/tasks/backup',
  '/tasks/upgrade_lab',
  '/tasks/config_generate',
  '/settings',
  '/storage-management',
  '/runtime-self-check',
  '/feature-flags',
  '/command-reference',
  '/logs',
])
const WINDOWS_RESERVED_NAME_RE = /^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)/i
const COMPOUND_ARTIFACT_SUFFIXES = ['.tar.gz', '.zip.gz']
const OPENABLE_ARTIFACT_SUFFIXES = [
  '.tar.gz', '.zip.gz', '.pcapng', '.jsonl',
  '.xlsx', '.pcap', '.diff', '.html', '.json', '.yaml',
  '.csv', '.log', '.nam', '.pdf', '.png', '.txt', '.xls', '.yml',
  '.cfg', '.md', '.tgz', '.zip',
]
const DOWNLOAD_SEGMENT = String.raw`(?:[A-Za-z0-9._~-]|%[0-9A-Fa-f]{2})+`
const GROUND_ARCHIVE_ID = String.raw`[A-Za-z0-9][A-Za-z0-9_-]{0,159}`
export const v2LocalMeshReportDownloadPath = /^\/api\/v2\/integer\/local-mesh-log\/inspect\/reports\/[a-f0-9]{32}$/
export const v2LocalMeshRawDownloadPath = /^\/api\/v2\/integer\/local-mesh-log\/inspect\/history\/([1-9][0-9]{0,18})\/raw$/
const localMeshRawQuery = new Set(['site_id', 'requested_launch_id', 'session_id', 'origin_launch_id', 'raw_sha256'])
export const v2VehicleQualityExportPath = /^\/api\/v2\/integer\/vehicle-quality\/exports\/([1-9][0-9]{0,18})\/artifacts\/\1$/
const DOWNLOAD_ENDPOINTS = [
  { pattern: v2LocalMeshReportDownloadPath, query: new Set(['site_id', 'requested_launch_id']), required: new Set(['site_id', 'requested_launch_id']) },
  { pattern: v2LocalMeshRawDownloadPath, query: localMeshRawQuery, required: localMeshRawQuery },
  { pattern: v2VehicleQualityExportPath, query: new Set(['site_id', 'requested_launch_id']), required: new Set(['site_id', 'requested_launch_id']) },
  { pattern: new RegExp('^/api/v2/integer/catalog/devices/batch-create/template$'), query: new Set(['site_id','requested_launch_id']), required: new Set(['site_id','requested_launch_id']) },
  { pattern: /^\/api\/file-management\/workspace\/files\/[a-f0-9]{32}$/, query: new Set<string>(), required: new Set<string>() },
  { pattern: /^\/api\/terminal\/quick-buttons\/export$/, query: new Set<string>(), required: new Set<string>() },
  { pattern: /^\/api\/terminal\/rules\/(?:highlight|dangerous)\/export$/, query: new Set<string>(), required: new Set<string>() },
  { pattern: /^\/api\/terminal\/sftp\/transfers\/[a-f0-9]{32}\/file$/, query: new Set<string>(), required: new Set<string>() },
  { pattern: /^\/api\/terminal\/sftp\/transfer-log$/, query: new Set<string>(), required: new Set<string>() },
  { pattern: /^\/api\/terminal\/history\/[a-f0-9]{32}\/export\/(?:txt|jsonl|log|zip)$/, query: new Set<string>(), required: new Set<string>() },
  { pattern: /^\/api\/terminal\/sessions\/[a-f0-9]{32}\/manual-log\/[a-f0-9]{32}\/export$/, query: new Set<string>(), required: new Set<string>() },
  { pattern: new RegExp(`^/api/device-management/exports/${DOWNLOAD_SEGMENT}/download$`), query: new Set(['artifact_id']), required: new Set(['artifact_id']) },
  { pattern: new RegExp(`^/api/config-collection/artifacts/${DOWNLOAD_SEGMENT}$`), query: new Set<string>(), required: new Set<string>() },
  { pattern: new RegExp(`^/api/file-management/downloads/${DOWNLOAD_SEGMENT}/file$`), query: new Set(['site_id']), required: new Set<string>() },
  { pattern: new RegExp(`^/api/ac-management/extensions/artifacts/${DOWNLOAD_SEGMENT}/download$`), query: new Set<string>(), required: new Set<string>() },
  { pattern: new RegExp(`^/api/ac-management/fit-aps/omnipeek/artifacts/${DOWNLOAD_SEGMENT}/download$`), query: new Set<string>(), required: new Set<string>() },
  { pattern: new RegExp(`^/api/ac-management/fit-aps/artifacts/${DOWNLOAD_SEGMENT}/download$`), query: new Set<string>(), required: new Set<string>() },
  { pattern: new RegExp(`^/api/rail-transit/mesh-analysis/sessions/${DOWNLOAD_SEGMENT}/artifacts/${DOWNLOAD_SEGMENT}/download$`), query: new Set<string>(), required: new Set<string>() },
  { pattern: new RegExp(`^/api/rail-transit/trackside-ap-business/artifacts/${DOWNLOAD_SEGMENT}/download$`), query: new Set<string>(), required: new Set<string>() },
  { pattern: /^\/api\/v2\/integer\/catalog\/device-archive\/export$/, query: new Set(['site_id', 'requested_launch_id', 'search', 'org_id', 'unassigned', 'kind', 'mode', 'format', 'selected_ids']), required: new Set(['site_id', 'requested_launch_id']) },
  { pattern: /^\/api\/v2\/integer\/history-index\/mesh-observation-export$/, query: new Set(['site_id','requested_launch_id','device_id','address_id','role','from_at','before_at','operation','origin','format','include_raw_only']), required: new Set(['site_id','requested_launch_id','device_id','address_id','role','from_at','before_at','operation','origin','format']) },
  { pattern: /^\/api\/v2\/integer\/collection-history\/[1-9][0-9]{0,18}\/raw$/, query: new Set(['site_id','requested_launch_id']), required: new Set(['site_id','requested_launch_id']) },
  { pattern: /^\/api\/v2\/integer\/heartbeat\/history$/, query: new Set(['site_id','launch_id','prior_launch_id','run_id','sequence']), required: new Set(['site_id','launch_id','prior_launch_id','run_id','sequence']) },
  { pattern: /^\/api\/v2\/integer\/syslog\/history\/raw$/, query: new Set(['site_id','requested_launch_id','capture_launch_id','run_id','session_id','raw_stream_id','segment_id','raw_sha256']), required: new Set(['site_id','requested_launch_id','capture_launch_id','run_id','session_id','raw_stream_id','segment_id','raw_sha256']) },
  { pattern: /^\/api\/v2\/integer\/history-index\/syslog-facts$/, query: new Set(['site_id','requested_launch_id','device_id','address_id','source_ip','mapping_state','received_from_ns','received_before_ns','run_id','session_id','after_received_ns','after_session_id','after_raw_stream_id','after_sequence','limit','transport','keyword','raw_run_id','raw_segment_id','raw_session_id','raw_stream_id','raw_sequence','raw_received_ns','raw_origin','raw_sha256','segment_receipt_sha256']), required: new Set(['site_id','requested_launch_id','received_from_ns','received_before_ns','raw_run_id','raw_segment_id','raw_session_id','raw_stream_id','raw_sequence','raw_received_ns','raw_origin','raw_sha256','segment_receipt_sha256']) },
  { pattern: /^\/api\/v2\/integer\/tasks\/history\/[1-9][0-9]{0,18}\/raw$/, query:new Set(['site_id','requested_launch_id','session_id','receipt_sha256']),required:new Set(['site_id','requested_launch_id','session_id','receipt_sha256']) },
  { pattern: v2SwitchHistoryReportDownloadPath, query: new Set(['site_id', 'requested_launch_id', 'session_id', 'receipt_sha256']), required: new Set(['site_id', 'requested_launch_id', 'session_id', 'receipt_sha256']) },
  { pattern: /^\/api\/v2\/integer\/quick-ping\/history\/[1-9][0-9]{0,18}\/raw$/, query:new Set(['site_id','launch_id','session_id','probe_sequence','receipt_sha256','prior_launch_id']),required:new Set(['site_id','launch_id','session_id','probe_sequence','receipt_sha256']) },
  { pattern: v2MrAcRawDownloadPath, query:new Set(['site_id','requested_launch_id','device_id','address_id','role','session_id','receipt_sha256']),required:new Set(['site_id','requested_launch_id','device_id','address_id','role','session_id','receipt_sha256']) },
  { pattern: /^\/api\/v2\/integer\/catalog\/ac-fit-ap-resources\/export$/, query: new Set(['site_id','requested_launch_id','ac_id','address_id','role','address','source_id','generation_id','observed_at_ns','evidence']), required: new Set(['site_id','requested_launch_id','ac_id','address_id','role','address','source_id','generation_id','observed_at_ns','evidence']) },
  { pattern: /^\/api\/v2\/integer\/catalog\/trackside-ap\/export$/,query:new Set(['site_id','requested_launch_id','mode','selected_ids','ap_name','station','station_id','organization_id','include_descendants','optical_state','association_state','planning_state','query','optical_anomaly_only','expected_optical_settings_version']),required:new Set(['site_id','requested_launch_id','mode']) },
  { pattern: /^\/api\/v2\/integer\/catalog\/switch-port-inventory\/optical-history\/export$/, query: new Set(['site_id','requested_launch_id','device_id','address_id','interface','from_ns','before_ns','task_ids','session_ids','receipt_sha256s']), required: new Set(['site_id','requested_launch_id','device_id','address_id','interface','from_ns','before_ns','task_ids','session_ids','receipt_sha256s']) },
  { pattern: /^\/api\/v2\/integer\/local-diagnostic\/wireless-export$/, query: new Set(['site_id','requested_launch_id','scan_ref','rows','format']), required: new Set(['site_id','requested_launch_id','scan_ref','rows','format']) },
  { pattern: /^\/api\/v2\/integer\/catalog\/rail-base-data\/export$/, query: new Set(['site_id','requested_launch_id','category']), required: new Set(['site_id','requested_launch_id','category']) },
  { pattern: /^\/api\/v2\/integer\/catalog\/fit-ap-inventory\/export$/, query: new Set(['site_id','requested_launch_id','ac_id','mode','search','org_id','unassigned','selected_ids']), required: new Set(['site_id','requested_launch_id','ac_id','mode']) },
  { pattern: /^\/api\/v2\/integer\/history-index\/syslog-unassociated-export$/, query: new Set(['site_id','requested_launch_id','source_ip','mapping_state','from_at','before_at','format']), required: new Set(['site_id','requested_launch_id','source_ip','mapping_state','from_at','before_at','format']) },
  { pattern: /^\/api\/v2\/integer\/history-index\/wmesh-event-export$/, query: new Set(['site_id','requested_launch_id','device_id','address_id','role','from_at','before_at','event_type','mac','mac_field','keyword','format']), required: new Set(['site_id','requested_launch_id','device_id','address_id','role','from_at','before_at','event_type','format']) },
  { pattern: /^\/api\/v2\/integer\/unattended\/history\/export$/, query: new Set(['site_id', 'requested_launch_id', 'operation', 'from_at', 'before_at', 'format', 'device_id', 'address_id', 'targets', 'collection_id', 'role']), required: new Set(['site_id', 'requested_launch_id', 'operation', 'from_at', 'before_at', 'format']) },
  { pattern: new RegExp(`^/api/rail-transit/ground-unattended/artifacts/${GROUND_ARCHIVE_ID}/download$`), query: new Set<string>(), required: new Set<string>() },
  { pattern: new RegExp(`^/api/rail-transit/ground-unattended/artifacts/${GROUND_ARCHIVE_ID}/summary-download$`), query: new Set<string>(), required: new Set<string>() },
  { pattern: /^\/api\/rail-transit\/base-data\/station-template$/, query: new Set(['site_id']), required: new Set<string>() },
  { pattern: /^\/api\/rail-transit\/base-data\/station-template-export$/, query: new Set(['site_id']), required: new Set<string>() },
  { pattern: new RegExp(`^/api/online-mr/report-artifacts/${DOWNLOAD_SEGMENT}/download$`), query: new Set<string>(), required: new Set<string>() },
  { pattern: new RegExp(`^/api/rail-transit/mesh-analysis/report-artifacts/${DOWNLOAD_SEGMENT}/download$`), query: new Set<string>(), required: new Set<string>() },
  { pattern: new RegExp(`^/api/network-tools/artifacts/${DOWNLOAD_SEGMENT}$`), query: new Set<string>(), required: new Set<string>() },
  { pattern: new RegExp(`^/api/network-tools/wireless-scan/artifacts/${DOWNLOAD_SEGMENT}$`), query: new Set<string>(), required: new Set<string>() },
  { pattern: new RegExp(`^/api/command-reference/artifacts/${DOWNLOAD_SEGMENT}/download$`), query: new Set<string>(), required: new Set<string>() },
  { pattern: new RegExp(`^/api/system-maintenance/artifacts/${DOWNLOAD_SEGMENT}/${DOWNLOAD_SEGMENT}$`), query: new Set<string>(), required: new Set<string>() },
  { pattern: new RegExp(`^/api/job-center/artifacts/${DOWNLOAD_SEGMENT}$`), query: new Set<string>(), required: new Set<string>() },
]

export function validateTaskWindowContext(value: unknown): TaskWindowContext {
  if (value === undefined) return {}
  const record = asRecord(value, 'task window context')
  rejectUnknownKeys(record, ['taskId', 'module', 'status'])
  const result: TaskWindowContext = {}
  if (record.taskId !== undefined) {
    if (typeof record.taskId !== 'string' || !/^[A-Za-z0-9_-]{1,160}$/.test(record.taskId)) throw new TypeError('taskId is invalid')
    result.taskId = record.taskId
  }
  if (record.module !== undefined) {
    if (!['devices', 'ac', 'rail', 'config', 'files', 'network', 'command-reference', 'logs'].includes(String(record.module))) throw new TypeError('module is invalid')
    result.module = record.module as TaskWindowContext['module']
  }
  if (record.status !== undefined) {
    if (!['PENDING', 'STARTING', 'RUNNING', 'STOPPING', 'COMPLETED', 'FAILED', 'CANCELLED'].includes(String(record.status))) throw new TypeError('status is invalid')
    result.status = record.status as TaskWindowContext['status']
  }
  return result
}

export function validateTaskNotificationPayload(value: unknown): TaskNotificationPayload {
  const record = asRecord(value, 'task notification payload')
  rejectUnknownKeys(record, ['eventId', 'taskId', 'title', 'body', 'kind'])
  if (typeof record.eventId !== 'string' || !/^[A-Za-z0-9_.:-]{1,180}$/.test(record.eventId)) {
    throw new TypeError('task notification eventId is invalid')
  }
  if (typeof record.taskId !== 'string' || !/^[A-Za-z0-9_-]{1,160}$/.test(record.taskId)) {
    throw new TypeError('task notification taskId is invalid')
  }
  const title = validateTaskNotificationText(record.title, 120, 'title')
  const body = validateTaskNotificationText(record.body, 360, 'body')
  if (!['success', 'warning', 'failure'].includes(String(record.kind))) {
    throw new TypeError('task notification kind is invalid')
  }
  return {
    eventId: record.eventId,
    taskId: record.taskId,
    title,
    body,
    kind: record.kind as TaskNotificationPayload['kind'],
  }
}

export function validateTaskTrayStatus(value: unknown): TaskTrayStatus {
  const record = asRecord(value, 'task tray status')
  rejectUnknownKeys(record, ['active', 'failed', 'warning'])
  const count = (name: keyof TaskTrayStatus): number => {
    const candidate = record[name]
    if (typeof candidate !== 'number' || !Number.isSafeInteger(candidate) || candidate < 0 || candidate > 999) {
      throw new TypeError(`task tray ${name} is invalid`)
    }
    return candidate
  }
  return { active: count('active'), failed: count('failed'), warning: count('warning') }
}

function validateTaskNotificationText(value: unknown, maxLength: number, field: string): string {
  if (typeof value !== 'string') throw new TypeError(`task notification ${field} is invalid`)
  const text = value.replace(/\s+/g, ' ').trim()
  if (!text || text.length > maxLength || /[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(text)) {
    throw new TypeError(`task notification ${field} is invalid`)
  }
  return text
}

export function validateWorkspaceRoute(value: unknown): string {
  if (typeof value !== 'string') throw new TypeError('workspace route must be a string')
  const route = value.trim()
  if (
    !route.startsWith('/')
    || route.startsWith('//')
    || route.length > MAX_WORKSPACE_ROUTE_LENGTH
    || /[\\#\u0000-\u001f\u007f]/.test(route)
  ) {
    throw new TypeError('workspace route is invalid')
  }
  let url: URL
  let decodedPath: string
  try {
    const rawDecodedPath = decodeURIComponent(route.split(/[?#]/, 1)[0])
    if (rawDecodedPath.split('/').some((part) => part === '.' || part === '..')) {
      throw new TypeError('workspace route traversal is invalid')
    }
    url = new URL(route, 'http://127.0.0.1')
    decodedPath = decodeURIComponent(url.pathname)
  } catch {
    throw new TypeError('workspace route encoding is invalid')
  }
  if (
    url.origin !== 'http://127.0.0.1'
    || decodedPath.split('/').some((part) => part === '.' || part === '..')
    || (!WORKSPACE_ALLOWED_PATHS.has(decodedPath) && !/^\/devices\/[A-Za-z0-9_-]{1,160}$/.test(decodedPath))
  ) {
    throw new TypeError('workspace route is not allowed')
  }
  const query = new URLSearchParams()
  if ([...url.searchParams.keys()].length > MAX_QUERY_FIELDS) {
    throw new TypeError('workspace route has too many query fields')
  }
  for (const key of [...new Set(url.searchParams.keys())].sort()) {
    if (
      !QUERY_KEY_RE.test(key)
      || SENSITIVE_QUERY_KEY_RE.test(key)
      || key === 'confirm_token'
      || WORKSPACE_INTERNAL_QUERY_KEYS.has(key)
      || key.startsWith('__nc_')
    ) {
      throw new TypeError('workspace route query is invalid')
    }
    for (const item of url.searchParams.getAll(key)) {
      if (
        item.length > 1_000
        || /[\u0000-\u001f\u007f]/.test(item)
        || /^(?:[A-Za-z]:[\\/]|\\\\|file:)/i.test(item.trim())
      ) {
        throw new TypeError('workspace route query value is invalid')
      }
      query.append(key, item)
    }
  }
  return `${url.pathname}${query.size ? `?${query.toString()}` : ''}`
}

export function validateWorkspaceTitle(value: unknown): string {
  if (typeof value !== 'string') throw new TypeError('workspace title must be a string')
  const title = value
    .replace(/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  if (
    !title
    || title.length > MAX_WORKSPACE_TITLE_LENGTH
    || /^(?:[A-Za-z]:[\\/]|\\\\|file:)/i.test(title)
    || SENSITIVE_QUERY_KEY_RE.test(title)
    || title.includes('confirm_token')
  ) {
    throw new TypeError('workspace title is invalid')
  }
  return title
}

export function validateWorkspaceWindowOpenRequest(value: unknown): WorkspaceWindowOpenRequest {
  const record = asRecord(value, 'workspace window request')
  rejectUnknownKeys(record, ['routeFullPath', 'title', 'tabId', 'detach', 'fromWindowId'])
  if (record.detach !== undefined && record.detach !== true) throw new TypeError('workspace detach is invalid')
  if ((record.detach || record.fromWindowId !== undefined) && record.tabId === undefined) {
    throw new TypeError('workspace tab is required')
  }
  if (record.detach && record.fromWindowId !== undefined) throw new TypeError('workspace transfer mode is invalid')
  return {
    routeFullPath: validateWorkspaceRoute(record.routeFullPath),
    title: validateWorkspaceTitle(record.title),
    ...(record.tabId !== undefined ? { tabId: validateWorkspaceId(record.tabId, 'tab id') } : {}),
    ...(record.detach === true ? { detach: true } : {}),
    ...(record.fromWindowId !== undefined ? { fromWindowId: validateWorkspaceId(record.fromWindowId, 'source window id') } : {}),
  }
}

export function validateWorkspaceWindowSnapshot(value: unknown): WorkspaceWindowSnapshot {
  const record = asRecord(value, 'workspace window snapshot')
  rejectUnknownKeys(record, ['schemaVersion', 'windowId', 'activeTabId', 'tabs'])
  if (record.schemaVersion !== 1) throw new TypeError('workspace snapshot schema is invalid')
  const windowId = validateWorkspaceId(record.windowId, 'windowId')
  const activeTabId = validateWorkspaceId(record.activeTabId, 'activeTabId')
  if (!Array.isArray(record.tabs) || record.tabs.length === 0 || record.tabs.length > MAX_WORKSPACE_TABS) {
    throw new TypeError('workspace snapshot tabs are invalid')
  }
  const tabs = record.tabs.map(validateWorkspaceTabSnapshot)
  if (!tabs.some((tab) => tab.id === activeTabId)) throw new TypeError('workspace active tab is invalid')
  return { schemaVersion: 1, windowId, activeTabId, tabs }
}

function validateWorkspaceTabSnapshot(value: unknown): WorkspaceTabSnapshot {
  const record = asRecord(value, 'workspace tab snapshot')
  rejectUnknownKeys(record, [
    'id', 'instanceId', 'routeName', 'routeFullPath', 'title', 'identityKey',
    'cacheKey', 'pinned', 'openedAt', 'lastActivatedAt',
  ])
  const id = validateWorkspaceId(record.id, 'tab id')
  const instanceId = validateWorkspaceId(record.instanceId, 'tab instance id')
  if (
    record.routeName !== undefined
    && (typeof record.routeName !== 'string' || !/^[A-Za-z0-9_-]{1,100}$/.test(record.routeName))
  ) {
    throw new TypeError('workspace route name is invalid')
  }
  if (
    typeof record.identityKey !== 'string'
    || !WORKSPACE_SAFE_TEXT_RE.test(record.identityKey)
    || typeof record.cacheKey !== 'string'
    || !WORKSPACE_SAFE_TEXT_RE.test(record.cacheKey)
    || typeof record.pinned !== 'boolean'
    || typeof record.openedAt !== 'number'
    || !Number.isFinite(record.openedAt)
    || typeof record.lastActivatedAt !== 'number'
    || !Number.isFinite(record.lastActivatedAt)
  ) {
    throw new TypeError('workspace tab fields are invalid')
  }
  return {
    id,
    instanceId,
    ...(typeof record.routeName === 'string' ? { routeName: record.routeName } : {}),
    routeFullPath: validateWorkspaceRoute(record.routeFullPath),
    title: validateWorkspaceTitle(record.title),
    identityKey: record.identityKey,
    cacheKey: record.cacheKey,
    pinned: record.pinned,
    openedAt: record.openedAt,
    lastActivatedAt: record.lastActivatedAt,
  }
}

function validateWorkspaceId(value: unknown, label: string): string {
  if (typeof value !== 'string' || !WORKSPACE_ID_RE.test(value)) {
    throw new TypeError(`${label} is invalid`)
  }
  return value
}

export function validateUiPreferenceKey(value: unknown): UiPreferenceKey {
  if (value === 'desktop.daily-restart' || value === 'desktop.daily-restart-result') {
    throw new TypeError('restart settings and results are managed by Main')
  }
  if (value === 'console.sftp-download-directory') throw new TypeError('SFTP directory is private to Main')
  if (!UI_PREFERENCE_KEYS.includes(value as typeof UI_PREFERENCE_KEYS[number])) throw new TypeError('UI preference key is invalid')
  return value as UiPreferenceKey
}

export function validateV2MeshPreviewCheckpoint(value: unknown): V2MeshPreviewCheckpoint | null {
  if (value === null) return null
  const record = asRecord(value, 'V2 MESH preview checkpoint')
  rejectUnknownKeys(record, [
    'version', 'expiresAt', 'gzip', 'raw_sha256', 'content_sha256', 'raw_size', 'expanded_size', 'next_preview_offset',
  ])
  const { version, expiresAt, gzip, raw_sha256, content_sha256, raw_size, expanded_size, next_preview_offset } = record
  const digest = /^[a-f0-9]{64}$/
  const byteLimit = 100 * 1024 * 1024
  if (version !== 1 || typeof gzip !== 'boolean'
    || typeof expiresAt !== 'number' || !Number.isSafeInteger(expiresAt) || expiresAt <= 0
    || typeof raw_sha256 !== 'string' || !digest.test(raw_sha256)
    || typeof content_sha256 !== 'string' || !digest.test(content_sha256)
    || typeof raw_size !== 'number' || !Number.isSafeInteger(raw_size) || raw_size <= 0 || raw_size > byteLimit
    || typeof expanded_size !== 'number' || !Number.isSafeInteger(expanded_size) || expanded_size > byteLimit
    || typeof next_preview_offset !== 'number' || !Number.isSafeInteger(next_preview_offset)
    || next_preview_offset < 0 || next_preview_offset >= expanded_size) {
    throw new TypeError('invalid V2 MESH preview checkpoint')
  }
  return { version, expiresAt, gzip, raw_sha256, content_sha256, raw_size, expanded_size, next_preview_offset }
}

export function validateDailyRestartSettings(value: unknown): { enabled: boolean; time: string } {
  const record = asRecord(value, 'daily restart settings')
  rejectUnknownKeys(record, ['enabled', 'time'])
  if (typeof record.enabled !== 'boolean' || typeof record.time !== 'string' || !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(record.time)) {
    throw new TypeError('invalid daily restart settings')
  }
  return { enabled: record.enabled, time: record.time }
}

function isDevicePaneWidth(value: unknown, { min, max }: { min: number; max: number }): boolean {
  return value === null || (typeof value === 'number' && Number.isInteger(value) && value >= min && value <= max)
}

export function validateUiPreferenceValue(key: UiPreferenceKey, value: unknown): unknown | null {
  if (value === null) return null
  if (key === 'console.sftp-download-directory') throw new TypeError('SFTP directory is managed by Main')
  if (key === 'device-management.layout:v1') {
    const record = asRecord(value, 'device layout')
    rejectUnknownKeys(record, ['groupWidth', 'contextWidth', 'density'])
    const { groupWidth, contextWidth, density } = record
    if (
      !isDevicePaneWidth(groupWidth, DEVICE_PANE_LIMITS.group)
      || !isDevicePaneWidth(contextWidth, DEVICE_PANE_LIMITS.context)
      || (density !== 'compact' && density !== 'standard' && density !== 'comfortable')
    ) throw new TypeError('invalid device layout')
    return { groupWidth, contextWidth, density }
  }
  if (key === 'console.layout') {
    const record = asRecord(value, 'console layout')
    rejectUnknownKeys(record, ['collapsed', 'sidebarWidth', 'sftpWidth'])
    if (typeof record.collapsed !== 'boolean' || typeof record.sidebarWidth !== 'number' || record.sidebarWidth < 180 || record.sidebarWidth > 500 || typeof record.sftpWidth !== 'number' || record.sftpWidth < 280 || record.sftpWidth > 900) throw new TypeError('invalid console layout')
    return record
  }
  if (key === 'desktop.close-to-tray') {
    if (typeof value !== 'boolean') throw new TypeError('close-to-tray preference must be a boolean')
    return value
  }
  if (key === 'mesh-analysis-rssi.layout-mode') {
    if (!['compare', 'active-focus', 'trackside-focus'].includes(String(value))) {
      throw new TypeError('UI RSSI layout preference is invalid')
    }
    return value
  }
  if (key === 'mesh-analysis-rssi.compare-split-ratio') {
    if (
      typeof value !== 'number'
      || !Number.isFinite(value)
      || value < 0.25
      || value > 0.75
    ) throw new TypeError('UI RSSI split preference is invalid')
    return value
  }
  if (key.startsWith('mesh-analysis-rssi.') || key.startsWith('mesh-analysis-airload.')) {
    if (typeof value !== 'boolean') throw new TypeError('UI chart preference must be a boolean')
    return value
  }
  const record = asRecord(value, 'table preference')
  rejectUnknownKeys(record, ['version', 'order', 'columns'])
  if (record.version !== 1) throw new TypeError('table preference version is invalid')
  if (!Array.isArray(record.order) || record.order.length > 256 || !record.order.every((item) => typeof item === 'string' && item.length > 0 && item.length <= 128)) {
    throw new TypeError('table preference order is invalid')
  }
  if (!Array.isArray(record.columns) || record.columns.length > 256) throw new TypeError('table preference columns are invalid')
  const columns = record.columns.map((item) => {
    const column = asRecord(item, 'table preference column')
    rejectUnknownKeys(column, ['key', 'width', 'visible', 'fixed'])
    if (typeof column.key !== 'string' || !column.key || column.key.length > 128) throw new TypeError('table preference column key is invalid')
    if (column.width !== undefined && (typeof column.width !== 'number' || !Number.isFinite(column.width) || column.width <= 0 || column.width > 10_000)) throw new TypeError('table preference column width is invalid')
    if (column.visible !== undefined && typeof column.visible !== 'boolean') throw new TypeError('table preference column visibility is invalid')
    if (column.fixed !== undefined && column.fixed !== false && column.fixed !== 'left' && column.fixed !== 'right') throw new TypeError('table preference column fixed state is invalid')
    return {
      key: column.key,
      ...(column.width === undefined ? {} : { width: column.width }),
      ...(column.visible === undefined ? {} : { visible: column.visible }),
      ...(column.fixed === undefined ? {} : { fixed: column.fixed }),
    }
  })
  return { version: 1, order: [...record.order], columns }
}

export function validateSelectFileOptions(value: unknown): SelectFileOptions {
  if (value === undefined) return {}
  const record = asRecord(value, 'file selection options')
  rejectUnknownKeys(record, ['filters', 'multiple'])
  if (record.multiple !== undefined && typeof record.multiple !== 'boolean') {
    throw new TypeError('multiple must be a boolean')
  }
  return {
    ...(record.filters === undefined ? {} : { filters: validateFilters(record.filters) }),
    ...(record.multiple === undefined ? {} : { multiple: record.multiple }),
  }
}

export function validateSettingsToolId(value: unknown): SettingsToolId {
  if (!['iperf3', 'fping', 'securecrt', 'xshell', 'putty', 'openssh'].includes(String(value))) {
    throw new TypeError('settings tool id is invalid')
  }
  return value as SettingsToolId
}

export function validateSettingsDirectoryId(value: unknown): SettingsDirectoryId {
  if (value !== 'securecrt_sessions_root') throw new TypeError('settings directory id is invalid')
  return value
}

export function validateSettingsActionId(value: unknown): SettingsActionId {
  if (!['open_settings_config', 'open_current_site'].includes(String(value))) {
    throw new TypeError('settings action id is invalid')
  }
  return value as SettingsActionId
}

export function validateExternalToolId(value: unknown, fieldName = 'toolId'): string {
  if (typeof value !== 'string' || !EXTERNAL_TOOL_ID_RE.test(value)) {
    throw new TypeError(`${fieldName} is invalid`)
  }
  return value.toLowerCase()
}

export function validateExternalToolName(value: unknown, fieldName = 'name'): string {
  if (typeof value !== 'string') throw new TypeError(`${fieldName} is invalid`)
  const normalized = value.trim()
  if (!normalized || normalized.length > EXTERNAL_TOOL_NAME_MAX || /[\u0000-\u001f\u007f]/.test(normalized)) {
    throw new TypeError(`${fieldName} is invalid`)
  }
  return normalized
}

export function validateExternalToolCreateRequest(value: unknown): ExternalToolCreateRequest {
  const record = asRecord(value, 'external tool create request')
  rejectUnknownKeys(record, [
    'name', 'executablePath', 'arguments', 'workingDirectory', 'categoryId',
    'favorite', 'iconMode', 'iconSelectionId', 'launchPrivilege',
  ])
  return {
    name: validateExternalToolName(record.name),
    executablePath: validateExternalToolExecutablePath(record.executablePath),
    arguments: validateExternalToolArguments(record.arguments),
    ...(record.workingDirectory === undefined || record.workingDirectory === ''
      ? {}
      : { workingDirectory: validateExternalToolAbsolutePath(record.workingDirectory, 'workingDirectory') }),
    categoryId: validateExternalToolId(record.categoryId, 'categoryId'),
    favorite: validateBoolean(record.favorite, 'favorite'),
    iconMode: validateExternalToolIconMode(record.iconMode),
    launchPrivilege: validateExternalToolLaunchPrivilege(record.launchPrivilege),
    ...(record.iconSelectionId === undefined
      ? {}
      : { iconSelectionId: validateExternalToolId(record.iconSelectionId, 'iconSelectionId') }),
  }
}

export function validateExternalToolUpdateRequest(value: unknown): ExternalToolUpdateRequest {
  const record = asRecord(value, 'external tool update request')
  rejectUnknownKeys(record, [
    'id', 'name', 'executablePath', 'arguments', 'workingDirectory', 'categoryId',
    'favorite', 'iconMode', 'iconSelectionId', 'launchPrivilege',
  ])
  return {
    id: validateExternalToolId(record.id),
    name: validateExternalToolName(record.name),
    ...(record.executablePath === undefined
      ? {}
      : { executablePath: validateExternalToolExecutablePath(record.executablePath) }),
    arguments: validateExternalToolArguments(record.arguments),
    ...(record.workingDirectory === undefined || record.workingDirectory === ''
      ? {}
      : { workingDirectory: validateExternalToolAbsolutePath(record.workingDirectory, 'workingDirectory') }),
    categoryId: validateExternalToolId(record.categoryId, 'categoryId'),
    favorite: validateBoolean(record.favorite, 'favorite'),
    iconMode: validateExternalToolIconMode(record.iconMode),
    launchPrivilege: validateExternalToolLaunchPrivilege(record.launchPrivilege),
    ...(record.iconSelectionId === undefined
      ? {}
      : { iconSelectionId: validateExternalToolId(record.iconSelectionId, 'iconSelectionId') }),
  }
}

export function validateExternalToolSystemReferenceCreateRequest(
  value: unknown,
): ExternalToolSystemReferenceCreateRequest {
  const record = asRecord(value, 'external tool system reference create request')
  rejectUnknownKeys(record, ['sourceKey'])
  return { sourceKey: validateExternalToolSystemSettingKey(record.sourceKey) }
}

export function validateExternalToolLaunchRequest(value: unknown): ExternalToolLaunchRequest {
  const record = asRecord(value, 'external tool launch request')
  rejectUnknownKeys(record, ['toolId', 'launchMode', 'terminalContext'])
  const request: ExternalToolLaunchRequest = {
    toolId: validateExternalToolId(record.toolId),
    launchMode: validateExternalToolLaunchMode(record.launchMode),
  }
  if (record.terminalContext !== undefined) {
    const context = asRecord(record.terminalContext, 'terminal context')
    rejectUnknownKeys(context, ['host', 'address', 'backup_host', 'backup_address', 'port', 'username', 'password'])
    const textFields = ['host', 'address', 'backup_host', 'backup_address', 'username', 'password'] as const
    for (const field of textFields) {
      if (typeof context[field] !== 'string' || context[field].length > (field === 'password' ? 1024 : 512)) {
        throw new TypeError(`terminalContext.${field} is invalid`)
      }
    }
    if (typeof context.port !== 'number' || !Number.isInteger(context.port) || context.port < 0 || context.port > 65535) {
      throw new TypeError('terminalContext.port is invalid')
    }
    request.terminalContext = {
      host: context.host as string,
      address: context.address as string,
      backup_host: context.backup_host as string,
      backup_address: context.backup_address as string,
      port: context.port,
      username: context.username as string,
      password: context.password as string,
    }
  }
  return request
}

export function validateExternalToolFavoriteRequest(value: unknown): { toolId: string; favorite: boolean } {
  const record = asRecord(value, 'external tool favorite request')
  rejectUnknownKeys(record, ['toolId', 'favorite'])
  return {
    toolId: validateExternalToolId(record.toolId),
    favorite: validateBoolean(record.favorite, 'favorite'),
  }
}

export function validateExternalToolReorderRequest(value: unknown): ExternalToolReorderRequest {
  const record = asRecord(value, 'external tool reorder request')
  rejectUnknownKeys(record, ['categoryId', 'toolIds'])
  return {
    categoryId: validateExternalToolId(record.categoryId, 'categoryId'),
    toolIds: validateExternalToolIdArray(record.toolIds, 'toolIds'),
  }
}

export function validateExternalToolCategoryReorderRequest(value: unknown): ExternalToolCategoryReorderRequest {
  const record = asRecord(value, 'external tool category reorder request')
  rejectUnknownKeys(record, ['categoryIds'])
  return { categoryIds: validateExternalToolIdArray(record.categoryIds, 'categoryIds') }
}

export function validateExternalToolCategoryRenameRequest(value: unknown): { categoryId: string; name: string } {
  const record = asRecord(value, 'external tool category rename request')
  rejectUnknownKeys(record, ['categoryId', 'name'])
  return {
    categoryId: validateExternalToolId(record.categoryId, 'categoryId'),
    name: validateExternalToolName(record.name, 'category name'),
  }
}

export function validateExternalToolDeleteCategoryRequest(value: unknown): ExternalToolDeleteCategoryRequest {
  const record = asRecord(value, 'external tool delete category request')
  rejectUnknownKeys(record, ['categoryId', 'moveToolsToOther'])
  return {
    categoryId: validateExternalToolId(record.categoryId, 'categoryId'),
    moveToolsToOther: validateBoolean(record.moveToolsToOther, 'moveToolsToOther'),
  }
}

function validateExternalToolExecutablePath(value: unknown): string {
  const path = validateExternalToolAbsolutePath(value, 'executablePath')
  if (!/\.exe$/i.test(path)) throw new TypeError('executablePath must point to an .exe file')
  return path
}

function validateExternalToolAbsolutePath(value: unknown, fieldName: string): string {
  const path = validateBridgePath(value)
  if (!/^(?:[A-Za-z]:[\\/]|\\\\)/.test(path)) throw new TypeError(`${fieldName} must be an absolute Windows path`)
  return path
}

function validateExternalToolArguments(value: unknown): string[] {
  if (!Array.isArray(value) || value.length > EXTERNAL_TOOL_ARGUMENT_COUNT_MAX) {
    throw new TypeError('arguments are invalid')
  }
  return value.map((argument) => {
    if (
      typeof argument !== 'string'
      || argument.length > EXTERNAL_TOOL_ARGUMENT_MAX
      || /[\u0000\r\n]/.test(argument)
      || EXTERNAL_TOOL_SHELL_TOKEN_RE.test(argument)
    ) {
      throw new TypeError('启动参数不支持管道、重定向、&& 或 ||')
    }
    return argument
  })
}

function validateExternalToolIconMode(value: unknown): ExternalToolIconMode {
  if (!['auto', 'default', 'custom'].includes(String(value))) throw new TypeError('iconMode is invalid')
  return value as ExternalToolIconMode
}

function validateExternalToolLaunchPrivilege(value: unknown): ExternalToolLaunchPrivilege {
  if (!['normal', 'ask', 'administrator'].includes(String(value))) {
    throw new TypeError('launchPrivilege is invalid')
  }
  return value as ExternalToolLaunchPrivilege
}

function validateExternalToolLaunchMode(value: unknown): ExternalToolLaunchMode {
  if (!['normal', 'administrator'].includes(String(value))) throw new TypeError('launchMode is invalid')
  return value as ExternalToolLaunchMode
}

function validateExternalToolSystemSettingKey(value: unknown): ExternalToolSystemSettingKey {
  if (!['securecrt', 'xshell', 'putty', 'openssh'].includes(String(value))) {
    throw new TypeError('system setting tool key is invalid')
  }
  return value as ExternalToolSystemSettingKey
}

function validateExternalToolIdArray(value: unknown, fieldName: string): string[] {
  if (!Array.isArray(value) || value.length > 1_000) throw new TypeError(`${fieldName} is invalid`)
  const result = value.map((item) => validateExternalToolId(item, fieldName))
  if (new Set(result).size !== result.length) throw new TypeError(`${fieldName} contains duplicates`)
  return result
}

function validateBoolean(value: unknown, fieldName: string): boolean {
  if (typeof value !== 'boolean') throw new TypeError(`${fieldName} must be a boolean`)
  return value
}

export function validateOnlineMrSessionId(value: unknown): string {
  if (
    typeof value !== 'string'
    || !/^[0-9A-Za-z][0-9A-Za-z_.-]{0,159}$/.test(value)
    || value === '.'
    || value === '..'
  ) {
    throw new TypeError('Online MR session id is invalid')
  }
  return value
}

export function validateMeshAnalysisSessionId(value: unknown): string {
  if (
    typeof value !== 'string'
    || !/^[0-9A-Za-z][0-9A-Za-z_.:-]{0,159}$/.test(value)
    || value === '.'
    || value === '..'
  ) {
    throw new TypeError('Mesh analysis session id is invalid')
  }
  return value
}

export function validateSiteStorageRestartRequest(value: unknown): SiteStorageRestartRequest {
  const record = asRecord(value, 'site storage restart request')
  rejectUnknownKeys(record, ['dataRoot', 'activeSiteId'])
  const result: SiteStorageRestartRequest = {}
  if (record.dataRoot !== undefined) {
    const dataRoot = validateBridgePath(record.dataRoot)
    if (!/^(?:[A-Za-z]:[\\/]|\\\\|\/)/.test(dataRoot)) throw new TypeError('dataRoot must be absolute')
    result.dataRoot = dataRoot
  }
  if (record.activeSiteId !== undefined) result.activeSiteId = validateSiteId(record.activeSiteId, 'activeSiteId')
  if (!result.dataRoot && !result.activeSiteId) throw new TypeError('storage restart request is empty')
  return result
}

export function validateSiteId(value: unknown, fieldName = 'siteId'): string {
  if (typeof value !== 'string' || !/^[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?$/.test(value)) {
    throw new TypeError(`${fieldName} is invalid`)
  }
  return value
}

export function validateChooseSavePathOptions(value: unknown): ChooseSavePathOptions {
  const record = asRecord(value, 'save path options')
  rejectUnknownKeys(record, ['suggestedName', 'filters', 'directoryPath'])
  if (typeof record.suggestedName !== 'string') {
    throw new TypeError('suggestedName must be a string')
  }
  const suggestedName = record.suggestedName.trim()
  if (
    !suggestedName
    || suggestedName.length > 180
    || suggestedName === '.'
    || suggestedName === '..'
    || INVALID_FILE_NAME_RE.test(suggestedName)
  ) {
    throw new TypeError('suggestedName must be a safe file name')
  }
  return {
    suggestedName,
    ...(record.filters === undefined ? {} : { filters: validateFilters(record.filters) }),
    ...(record.directoryPath === undefined ? {} : { directoryPath: validateBridgePath(record.directoryPath) }),
  }
}

export function validateBackendDownloadRequest(value: unknown): BackendDownloadRequest {
  const record = asRecord(value, 'backend download request')
  rejectUnknownKeys(record, [
    'apiPath',
    'query',
    'suggestedName',
    'filters',
    'destinationPath',
    'expectedSizeBytes',
    'expectedSha256',
  ])
  const saveOptions = validateChooseSavePathOptions({
    suggestedName: record.suggestedName,
    ...(record.filters === undefined ? {} : { filters: record.filters }),
  })
  const apiPath = validateBackendApiPath(record.apiPath)
  const isLocalMeshReport = v2LocalMeshReportDownloadPath.test(apiPath)
  const isLocalMeshRaw = v2LocalMeshRawDownloadPath.test(apiPath)
  const query = record.query === undefined ? undefined : validateQuery(record.query)
  const expectedSizeBytes = record.expectedSizeBytes === undefined
    ? undefined
    : validateExpectedSize(record.expectedSizeBytes)
  const expectedSha256 = record.expectedSha256 === undefined
    ? undefined
    : validateExpectedSha256(record.expectedSha256)
  if ((expectedSizeBytes === undefined) !== (expectedSha256 === undefined)
    || (isLocalMeshReport && expectedSizeBytes === undefined)) {
    throw new TypeError('download integrity metadata must include size and SHA-256')
  }
  validateArtifactEndpoint(apiPath, query ?? {})
  const artifactSuffix = validateArtifactFileName(saveOptions.suggestedName)
  const vehicleQualityExport = v2VehicleQualityExportPath.exec(apiPath)
  if (vehicleQualityExport && (artifactSuffix !== '.xlsx' || expectedSizeBytes === undefined
    || expectedSizeBytes < 1 || expectedSizeBytes > 16 * 1024 * 1024
    || BigInt(vehicleQualityExport[1]) > 9223372036854775807n
    || !/^[1-9][0-9]{0,18}$/.test(query?.site_id ?? '') || !/^[a-f0-9]{32}$/.test(query?.requested_launch_id ?? ''))) {
    throw new TypeError('车辆探测质量 XLSX 需要精确任务身份、长度和摘要')
  }
  if (apiPath === '/api/v2/integer/history-index/syslog-facts'
    && (artifactSuffix !== '.raw' || record.destinationPath !== undefined
      || expectedSizeBytes === undefined || expectedSizeBytes > 65535
      || expectedSha256 !== query?.raw_sha256)) {
    throw new TypeError('Syslog fact Raw requires its verified size and digest and an independent .raw Save As')
  }
  if ((/^\/api\/v2\/integer\/tasks\/history\/[1-9][0-9]{0,18}\/raw$/.test(apiPath)||/^\/api\/v2\/integer\/collection-history\/[1-9][0-9]{0,18}\/raw$/.test(apiPath)||v2MrAcRawDownloadPath.test(apiPath)) && artifactSuffix!=='.raw') throw new TypeError('V2 Raw requires .raw file')
  if(apiPath==='/api/v2/integer/catalog/devices/batch-create/template'&&artifactSuffix!=='.xlsx')
    throw new TypeError('V2 device import template requires XLSX')
  if(apiPath==='/api/v2/integer/catalog/trackside-ap/export'&&artifactSuffix!=='.xlsx')throw new TypeError('轨旁 AP 工作簿必须为 XLSX')
  if(apiPath==='/api/v2/integer/catalog/switch-port-inventory/optical-history/export'&&artifactSuffix!=='.json')
    throw new TypeError('交换机光功率历史导出必须为 JSON')
  if (v2SwitchHistoryReportDownloadPath.test(apiPath) && (artifactSuffix !== '.json' || record.destinationPath !== undefined)) {
    throw new TypeError('交换机历史证据需要独立的 JSON 另存操作')
  }
  if ((apiPath === '/api/v2/integer/catalog/fit-ap-inventory/export'||apiPath === '/api/v2/integer/catalog/ac-fit-ap-resources/export') && artifactSuffix !== '.xlsx') throw new TypeError('V2 FIT-AP resource workbook requires XLSX')
  if(apiPath==='/api/v2/integer/local-diagnostic/wireless-export'&&artifactSuffix!=='.'+query?.format)throw new TypeError('无线观测导出文件格式不匹配')
  if (apiPath === '/api/v2/integer/catalog/device-archive/export'
    && artifactSuffix !== (query?.format === 'xlsx' ? '.xlsx' : '.csv')) throw new TypeError('V2 device archive export format mismatch')
  if (apiPath === '/api/v2/integer/catalog/rail-base-data/export' && artifactSuffix !== '.csv')
    throw new TypeError('V2 rail base-data export must use a CSV Artifact')
  if ((apiPath === '/api/v2/integer/unattended/history/export' || apiPath === '/api/v2/integer/history-index/wmesh-event-export' || apiPath === '/api/v2/integer/history-index/mesh-observation-export' || apiPath === '/api/v2/integer/history-index/syslog-unassociated-export') && artifactSuffix !== '.json') {
    throw new TypeError('V2 unattended export must use a JSON Artifact')
  }
  if (isLocalMeshReport && artifactSuffix !== '.json' && artifactSuffix !== '.zip') {
    throw new TypeError('V2 local MESH analysis report requires JSON or ZIP')
  }
  if (isLocalMeshReport && (expectedSizeBytes === undefined || expectedSizeBytes < 1 || expectedSizeBytes > 100 * 1024 * 1024)) {
    throw new TypeError('V2 local MESH analysis report size is invalid')
  }
  if (isLocalMeshRaw && (record.destinationPath !== undefined || expectedSizeBytes === undefined
    || expectedSizeBytes < 1 || expectedSizeBytes > 100 * 1024 * 1024 || expectedSha256 !== query?.raw_sha256
    || (artifactSuffix !== '.log' && artifactSuffix !== '.gz'))) {
    throw new TypeError('V2 local MESH original log requires exact integrity metadata and an independent Save As')
  }
  return {
    apiPath,
    ...(query === undefined ? {} : { query }),
    ...saveOptions,
    ...(record.destinationPath === undefined ? {} : { destinationPath: validateBridgePath(record.destinationPath) }),
    ...(expectedSizeBytes === undefined ? {} : { expectedSizeBytes }),
    ...(expectedSha256 === undefined ? {} : { expectedSha256 }),
  }
}

function validateExpectedSize(value: unknown): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0) {
    throw new TypeError('download expected size is invalid')
  }
  return value
}

function validateExpectedSha256(value: unknown): string {
  if (typeof value !== 'string' || !/^[0-9a-f]{64}$/i.test(value)) {
    throw new TypeError('download expected SHA-256 is invalid')
  }
  return value.toLowerCase()
}

export function buildBackendRequestPath(value: BackendDownloadRequest): string {
  const request = validateBackendDownloadRequest(value)
  const query = new URLSearchParams(request.query)
  const text = query.toString()
  return `${request.apiPath}${text ? `?${text}` : ''}`
}

export function validateBridgePath(value: unknown): string {
  if (typeof value !== 'string') throw new TypeError('path must be a string')
  const candidate = value.trim()
  if (!candidate || candidate.length > 32_767 || /[\u0000-\u001f]/.test(candidate)) {
    throw new TypeError('path is invalid')
  }
  return candidate
}

export function validateArtifactFileName(value: string): string {
  const name = validateChooseSavePathOptions({ suggestedName: value }).suggestedName
  if (WINDOWS_RESERVED_NAME_RE.test(name) || name.endsWith('.') || name.endsWith(' ')) {
    throw new TypeError('suggestedName must be a safe Artifact file name')
  }
  const lower = name.toLocaleLowerCase()
  const compound = COMPOUND_ARTIFACT_SUFFIXES.find((suffix) => lower.endsWith(suffix))
  if (compound) return compound
  const lastDot = name.lastIndexOf('.')
  return lastDot <= 0 ? '<none>' : lower.slice(lastDot)
}

export function isOpenableArtifactFileName(value: string): boolean {
  validateArtifactFileName(value)
  const lower = value.toLocaleLowerCase()
  return OPENABLE_ARTIFACT_SUFFIXES.some((suffix) => lower.endsWith(suffix))
}

export function validateCapabilityId(value: unknown): string {
  if (typeof value !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value)) {
    throw new TypeError('capabilityId is invalid')
  }
  return value
}

export function validateFileDesktopActionRef(value: unknown): string {
  if (typeof value !== 'string' || !/^fda1_[0-9a-f]{32}$/.test(value)) {
    throw new TypeError('file desktop action reference is invalid')
  }
  return value
}

export function validateExternalUrl(value: unknown): string {
  if (typeof value !== 'string') throw new TypeError('url must be a string')
  const candidate = value.trim()
  if (!candidate || candidate.length > 2_048 || /[\u0000-\u001f]/.test(candidate)) {
    throw new TypeError('url is invalid')
  }
  let parsed: URL
  try {
    parsed = new URL(candidate)
  } catch {
    throw new TypeError('url is invalid')
  }
  if (
    parsed.protocol !== 'https:'
    || !parsed.hostname
    || parsed.username
    || parsed.password
  ) {
    throw new TypeError('desktop bridge only allows credential-free HTTPS urls')
  }
  return parsed.href
}

export function validateClipboardText(value: unknown): string {
  if (
    typeof value !== 'string'
    || value.length === 0
    || value.length > MAX_CLIPBOARD_TEXT_LENGTH
    || value.includes('\u0000')
  ) {
    throw new TypeError('clipboard text is invalid')
  }
  return value
}

export function validateRendererReadyReport(value: unknown): RendererHostReport {
  const record = asRecord(value, 'renderer ready report')
  if ('resolvedTheme' in record) {
    rejectUnknownKeys(record, ['resolvedTheme'])
    if (record.resolvedTheme !== 'light' && record.resolvedTheme !== 'dark') {
      throw new TypeError('resolved theme is invalid')
    }
    return { resolvedTheme: record.resolvedTheme }
  }
  rejectUnknownKeys(record, ['healthOk', 'phase', 'surface', 'siteId'])
  if (typeof record.healthOk !== 'boolean') throw new TypeError('healthOk must be a boolean')
  if (!['mounted', 'interactive', 'failed'].includes(String(record.phase))) {
    throw new TypeError('renderer phase is invalid')
  }
  if (record.surface !== undefined && !['main', 'workspace-window'].includes(String(record.surface))) {
    throw new TypeError('renderer surface is invalid')
  }
  if (record.siteId !== undefined) validateSiteId(record.siteId, 'siteId')
  return {
    healthOk: record.healthOk,
    phase: record.phase as RendererReadyReport['phase'],
    ...(record.surface === undefined ? {} : { surface: record.surface as RendererReadyReport['surface'] }),
    ...(record.siteId === undefined ? {} : { siteId: record.siteId as string }),
  }
}

const RENDERER_WORKLOAD_PHASES = new Set<RendererWorkloadReport['phase']>([
  'session-selected',
  'trackside-request-started',
  'trackside-response-received',
  'trackside-cache-building',
  'trackside-cache-ready',
  'echarts-init',
  'echarts-set-option',
  'echarts-interactive',
  'chart-disposed',
])

export function validateRendererWorkloadReport(value: unknown): RendererWorkloadReport {
  const record = asRecord(value, 'renderer workload report')
  rejectUnknownKeys(record, [
    'module',
    'route',
    'phase',
    'sessionId',
    'sourceFileId',
    'radio',
    'totalFrames',
    'returnedFrames',
    'totalLinkPoints',
    'returnedLinkPoints',
    'seriesCount',
    'pointCount',
    'metadataCount',
    'conflictEdgeCount',
    'echartsInstanceCount',
    'canvasCount',
    'meshInstanceCount',
    'tracksideCacheCount',
    'tracksideChartCount',
    'activeDetailRequests',
    'tracksideCacheBuildCount',
    'tracksideCacheDisposeCount',
    'chartInitCount',
    'chartDisposeCount',
    'viewportStart',
    'viewportEnd',
    'heapUsedBytes',
    'heapTotalBytes',
    'heapLimitBytes',
    'reportRevision',
  ])
  if (record.module !== 'mesh-analysis') throw new TypeError('renderer workload module is invalid')
  if (record.route !== '/rail-transit/mesh-analysis') throw new TypeError('renderer workload route is invalid')
  if (!RENDERER_WORKLOAD_PHASES.has(record.phase as RendererWorkloadReport['phase'])) {
    throw new TypeError('renderer workload phase is invalid')
  }
  const result: RendererWorkloadReport = {
    module: 'mesh-analysis',
    route: '/rail-transit/mesh-analysis',
    phase: record.phase as RendererWorkloadReport['phase'],
    reportRevision: boundedInteger(record.reportRevision, 'reportRevision', 1, 2_147_483_647),
  }
  if (record.sessionId !== undefined) {
    if (typeof record.sessionId !== 'string' || !/^[0-9A-Za-z][0-9A-Za-z_.:-]{0,159}$/.test(record.sessionId)) {
      throw new TypeError('renderer workload sessionId is invalid')
    }
    result.sessionId = record.sessionId
  }
  if (record.sourceFileId !== undefined) {
    result.sourceFileId = boundedInteger(record.sourceFileId, 'sourceFileId', 1, 2_147_483_647)
  }
  if (record.radio !== undefined) {
    result.radio = record.radio === null ? null : boundedInteger(record.radio, 'radio', 0, 255)
  }
  for (const field of [
    'totalFrames',
    'returnedFrames',
    'totalLinkPoints',
    'returnedLinkPoints',
    'seriesCount',
    'pointCount',
    'metadataCount',
    'conflictEdgeCount',
    'echartsInstanceCount',
    'canvasCount',
    'meshInstanceCount',
    'tracksideCacheCount',
    'tracksideChartCount',
    'activeDetailRequests',
    'tracksideCacheBuildCount',
    'tracksideCacheDisposeCount',
    'chartInitCount',
    'chartDisposeCount',
  ] as const) {
    if (record[field] !== undefined) result[field] = boundedInteger(record[field], field, 0, 100_000_000)
  }
  for (const field of ['heapUsedBytes', 'heapTotalBytes', 'heapLimitBytes'] as const) {
    if (record[field] !== undefined) result[field] = boundedInteger(record[field], field, 0, Number.MAX_SAFE_INTEGER)
  }
  for (const field of ['viewportStart', 'viewportEnd'] as const) {
    if (record[field] === undefined) continue
    if (
      typeof record[field] !== 'string'
      || record[field].length > 64
      || !/^[0-9TZ: .+-]+$/.test(record[field])
    ) throw new TypeError(`renderer workload ${field} is invalid`)
    result[field] = record[field]
  }
  return result
}

function boundedInteger(
  value: unknown,
  field: string,
  minimum: number,
  maximum: number,
): number {
  if (!Number.isSafeInteger(value) || Number(value) < minimum || Number(value) > maximum) {
    throw new TypeError(`renderer workload ${field} is invalid`)
  }
  return Number(value)
}

function validateFilters(value: unknown): FileFilter[] {
  if (!Array.isArray(value) || value.length > MAX_FILTERS) {
    throw new TypeError(`filters must contain at most ${MAX_FILTERS} entries`)
  }
  return value.map((item) => {
    const record = asRecord(item, 'file filter')
    rejectUnknownKeys(record, ['name', 'extensions'])
    if (
      typeof record.name !== 'string'
      || !record.name.trim()
      || record.name.trim().length > FILTER_NAME_MAX
    ) {
      throw new TypeError('filter name is invalid')
    }
    if (
      !Array.isArray(record.extensions)
      || record.extensions.length === 0
      || record.extensions.length > MAX_EXTENSIONS
      || record.extensions.some((extension) => typeof extension !== 'string' || !EXTENSION_RE.test(extension))
    ) {
      throw new TypeError('filter extensions are invalid')
    }
    return {
      name: record.name.trim(),
      extensions: [...record.extensions] as string[],
    }
  })
}

function validateBackendApiPath(value: unknown): string {
  if (typeof value !== 'string') throw new TypeError('apiPath must be a string')
  const candidate = value.trim()
  if (
    !candidate.startsWith('/api/')
    || candidate.length > MAX_API_PATH_LENGTH
    || /[\\?#\u0000-\u001f]/.test(candidate)
    || candidate.includes('//')
  ) {
    throw new TypeError('apiPath must be a safe relative /api path')
  }
  let decoded: string
  try {
    decoded = decodeURIComponent(candidate)
  } catch {
    throw new TypeError('apiPath contains invalid escaping')
  }
  if (decoded.split('/').some((part) => part === '.' || part === '..')) {
    throw new TypeError('apiPath traversal is not allowed')
  }
  const parsed = new URL(candidate, 'http://127.0.0.1')
  if (parsed.origin !== 'http://127.0.0.1' || parsed.pathname !== candidate) {
    throw new TypeError('apiPath must be a safe relative /api path')
  }
  return candidate
}

function validateArtifactEndpoint(apiPath: string, query: Record<string, string>): void {
  if(apiPath==='/api/v2/integer/catalog/devices/batch-create/template'&&(!/^[1-9][0-9]{0,18}$/.test(query.site_id)
    ||BigInt(query.site_id)>9223372036854775807n||!/^[a-f0-9]{32}$/.test(query.requested_launch_id)))
    throw new TypeError('invalid native device template scope')
  const endpoint = DOWNLOAD_ENDPOINTS.find(({ pattern }) => pattern.test(apiPath))
  if (
    !endpoint
    || Object.keys(query).some((key) => !endpoint.query.has(key))
    || [...(endpoint?.required ?? [])].some((key) => !query[key])
  ) {
    throw new TypeError('apiPath must be an approved Artifact download endpoint')
  }
  const persistedRaw=/^\/api\/v2\/integer\/tasks\/history\/([1-9][0-9]{0,18})\/raw$/.exec(apiPath)
  if(persistedRaw&&([query.site_id,query.session_id,persistedRaw[1]].some(value=>! /^[1-9][0-9]{0,18}$/.test(value)||BigInt(value)>9223372036854775807n)||! /^[a-f0-9]{32}$/.test(query.requested_launch_id)||! /^[a-f0-9]{64}$/.test(query.receipt_sha256)))throw new TypeError('invalid persisted Raw scope')
  const switchReport = v2SwitchHistoryReportDownloadPath.exec(apiPath)
  if (switchReport && ([query.site_id, query.session_id, switchReport[1]].some(value =>
    !/^[1-9][0-9]{0,18}$/.test(value) || BigInt(value) > 9223372036854775807n)
    || !/^[a-f0-9]{32}$/.test(query.requested_launch_id) || !/^[a-f0-9]{64}$/.test(query.receipt_sha256))) {
    throw new TypeError('invalid exact switch history report scope')
  }
  const quickPingRaw=/^\/api\/v2\/integer\/quick-ping\/history\/([1-9][0-9]{0,18})\/raw$/.exec(apiPath)
  if(quickPingRaw&&([query.site_id,query.session_id,quickPingRaw[1]].some(value=>! /^[1-9][0-9]{0,18}$/.test(value)||BigInt(value)>9223372036854775807n)
      ||! /^[a-f0-9]{32}$/.test(query.launch_id)||!['0','1','2'].includes(query.probe_sequence)||! /^[a-f0-9]{64}$/.test(query.receipt_sha256)
      ||query.prior_launch_id!==undefined&&(!/^[a-f0-9]{32}$/.test(query.prior_launch_id)||query.prior_launch_id===query.launch_id)))
    throw new TypeError('invalid exact Quick Ping Raw scope')
  const rawTask=/^\/api\/v2\/integer\/collection-history\/([1-9][0-9]{0,18})\/raw$/.exec(apiPath)
  if(rawTask&&(!/^[1-9][0-9]{0,18}$/.test(query.site_id)||BigInt(query.site_id)>9223372036854775807n
      ||BigInt(rawTask[1])>9223372036854775807n||!/^[a-f0-9]{32}$/.test(query.requested_launch_id)))
    throw new TypeError('invalid native Raw scope')
  if (apiPath === '/api/v2/integer/heartbeat/history') {
    const validId = (value: string | undefined): boolean => Boolean(value && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n)
    if (!validId(query.site_id) || !/^[a-f0-9]{32}$/.test(query.launch_id) || !/^[a-f0-9]{32}$/.test(query.prior_launch_id)
      || query.prior_launch_id === query.launch_id || !validId(query.run_id) || !validId(query.sequence)) {
      throw new TypeError('invalid exact Heartbeat Raw scope')
    }
  }
  if (apiPath === '/api/v2/integer/syslog/history/raw') {
    const validId = (value: string | undefined): boolean => Boolean(value && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n)
    if (!validId(query.site_id) || !validId(query.run_id) || !validId(query.session_id)
      || !validId(query.raw_stream_id) || !validId(query.segment_id)
      || !/^[a-f0-9]{32}$/.test(query.requested_launch_id) || !/^[a-f0-9]{32}$/.test(query.capture_launch_id)
      || !/^[a-f0-9]{64}$/.test(query.raw_sha256)) {
      throw new TypeError('invalid exact Syslog History Raw scope')
    }
  }
  if (apiPath === '/api/v2/integer/history-index/syslog-facts') {
    const validId = (value: string | undefined): boolean => Boolean(value && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n)
    const validNs = (value: string | undefined): boolean => Boolean(value && /^(?:0|[1-9][0-9]{0,18})$/.test(value) && BigInt(value) <= 9223372036854775807n)
    const cursor = ['after_received_ns','after_session_id','after_raw_stream_id','after_sequence']
    const unassociated = 'source_ip' in query || 'mapping_state' in query
    const validSelection = unassociated
      ? /^[0-9a-f:.]{1,45}$/.test(query.source_ip ?? '') && ['UNMAPPED','AMBIGUOUS'].includes(query.mapping_state)
        && !['device_id','address_id','run_id','session_id','transport','keyword'].some(key => key in query)
      : validId(query.device_id) && validId(query.address_id)
    if (!validId(query.site_id) || !/^[a-f0-9]{32}$/.test(query.requested_launch_id)
      || !validSelection
      || !validNs(query.received_from_ns) || !validNs(query.received_before_ns)
      || BigInt(query.received_from_ns) >= BigInt(query.received_before_ns)
      || BigInt(query.received_before_ns) - BigInt(query.received_from_ns) > 31n * 86_400_000_000_000n
      || !validId(query.raw_run_id) || !validId(query.raw_segment_id) || !validId(query.raw_session_id)
      || !validId(query.raw_stream_id) || !validId(query.raw_sequence) || !validNs(query.raw_received_ns)
      || BigInt(query.raw_received_ns) < BigInt(query.received_from_ns) || BigInt(query.raw_received_ns) >= BigInt(query.received_before_ns)
      || !['NATIVE_CAPTURE','MACHINE_RETURN'].includes(query.raw_origin)
      || !/^[a-f0-9]{64}$/.test(query.raw_sha256) || !/^[a-f0-9]{64}$/.test(query.segment_receipt_sha256)
      || cursor.some(key => key in query) && !cursor.every(key => key in query)
      || 'after_received_ns' in query && !validNs(query.after_received_ns)
      || ['after_session_id','after_raw_stream_id','after_sequence'].some(key => key in query && !validId(query[key]))
      || 'run_id' in query && query.run_id !== query.raw_run_id
      || 'session_id' in query && query.session_id !== query.raw_session_id
      || 'limit' in query && (!/^[0-9]+$/.test(query.limit) || Number(query.limit) < 1 || Number(query.limit) > 64)
      || 'transport' in query && !['TCP','UDP'].includes(query.transport)
      || 'keyword' in query && (query.keyword.length > 128 || /[\x00-\x1f\x7f]/.test(query.keyword))) {
      throw new TypeError('invalid exact enrolled Syslog Raw scope')
    }
  }
  const exactMrAcRaw=v2MrAcRawDownloadPath.exec(apiPath)
  if(exactMrAcRaw&&([query.site_id,query.device_id,query.address_id,query.session_id,exactMrAcRaw[1]].some(value=>
      !/^[1-9][0-9]{0,18}$/.test(value)||BigInt(value)>9223372036854775807n)||
      !/^[a-f0-9]{32}$/.test(query.requested_launch_id)||!['PRIMARY','BACKUP'].includes(query.role)||!/^[a-f0-9]{64}$/.test(query.receipt_sha256)))
    throw new TypeError('invalid exact native MR/AC Raw scope')
  if(apiPath==='/api/v2/integer/catalog/trackside-ap/export'){
    const validId=(value:string|undefined)=>Boolean(value&&/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n)
    const values=query.selected_ids?.split(',')??[]
    const filters=['ap_name','station','station_id','organization_id','include_descendants','planning_state','query'].filter(k=>k in query)
    const evidence=['optical_state','association_state','optical_anomaly_only'].filter(k=>k in query)
    const anomalyOnly = query.optical_anomaly_only === '1'
    const settingsVersion = query.expected_optical_settings_version
    const hasSettingsDigest = /^[a-f0-9]{64}$/.test(settingsVersion ?? '')
    if(!validId(query.site_id)||!/^[a-f0-9]{32}$/.test(query.requested_launch_id)||!['selected','filtered'].includes(query.mode)
        ||(query.mode==='selected'?(!values.length||values.length>64||new Set(values).size!==values.length||!values.every(validId)||filters.length>0||evidence.length>0)
          :('selected_ids' in query||(!anomalyOnly&&!filters.some(k=>k!=='include_descendants'))))
        ||('optical_anomaly_only' in query&&!['0','1'].includes(query.optical_anomaly_only))
        ||(anomalyOnly&&!hasSettingsDigest)
        ||('optical_state' in query&&!['observed','rx_unavailable','ambiguous','not_observed','unavailable'].includes(query.optical_state))
        ||('association_state' in query&&!['reported_ip_match','ambiguous','not_observed','unavailable'].includes(query.association_state))
        ||('planning_state' in query&&!['segment_recorded','not_recorded'].includes(query.planning_state))
        ||(settingsVersion!==undefined&&settingsVersion!=='none'&&!hasSettingsDigest)
        ||('station_id' in query&&(!validId(query.station_id)||'station' in query))
        ||('organization_id' in query&&(!validId(query.organization_id)||'station' in query||'station_id' in query))
        ||('include_descendants' in query&&(!['0','1'].includes(query.include_descendants)||!('organization_id' in query)))
        ||['ap_name','station','query'].some(k=>k in query&&(!query[k]||query[k].trim()!==query[k]||query[k].length>200||/[\x00-\x1f]/.test(query[k]))))
      throw new TypeError('invalid exact trackside AP export scope')
  }
  if(apiPath==='/api/v2/integer/catalog/switch-port-inventory/optical-history/export') {
    const validId=(value:string|undefined)=>Boolean(value&&/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n)
    const tasks=query.task_ids?.split(',')??[],sessions=query.session_ids?.split(',')??[],receipts=query.receipt_sha256s?.split(',')??[]
    if(!['site_id','device_id','address_id','from_ns','before_ns'].every(key=>validId(query[key]))
      ||BigInt(query.before_ns)<=BigInt(query.from_ns)||BigInt(query.before_ns)-BigInt(query.from_ns)>31n*86400n*1000000000n
      ||!/^[a-f0-9]{32}$/.test(query.requested_launch_id)||!query.interface||query.interface.trim()!==query.interface
      ||query.interface.length>80||/[\x00-\x1f\x7f]/.test(query.interface)
      ||!tasks.length||tasks.length>8||sessions.length!==tasks.length||receipts.length!==tasks.length
      ||new Set(tasks).size!==tasks.length||!tasks.every(validId)||!sessions.every(validId)||!receipts.every(value=>/^[a-f0-9]{64}$/.test(value)))
      throw new TypeError('invalid exact switch optical History export scope')
  }
  if(apiPath==='/api/v2/integer/catalog/ac-fit-ap-resources/export'){
    const validId=(value:string|undefined)=>Boolean(value&&/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n)
    if(!['site_id','ac_id','address_id','source_id','generation_id','observed_at_ns'].every(key=>validId(query[key]))
        ||!/^[a-f0-9]{32}$/.test(query.requested_launch_id)||!/^[a-f0-9]{64}$/.test(query.evidence)
        ||!['PRIMARY','BACKUP'].includes(query.role)||query.address.length>45||!/^[0-9a-fA-F:.]+$/.test(query.address))
      throw new TypeError('invalid native AC Current snapshot export scope')
  }
  if (apiPath === '/api/v2/integer/catalog/fit-ap-inventory/export') {
    const validId = (value: string | undefined): boolean => Boolean(value && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n)
    const selected=query.selected_ids?.split(',')??[]
    if(!validId(query.site_id)||!validId(query.ac_id)||!/^[a-f0-9]{32}$/.test(query.requested_launch_id)
        ||!['filtered','selected','all'].includes(query.mode)||(query.mode==='selected')!==('selected_ids' in query)
        ||(query.mode!=='filtered'&&['search','org_id','unassigned'].some(key=>key in query))
        ||('selected_ids' in query&&(!selected.length||selected.length>64||new Set(selected).size!==selected.length||!selected.every(validId)))
        ||('org_id' in query&&!validId(query.org_id))
        ||('unassigned' in query&&(query.unassigned!=='true'||'org_id' in query))
        ||('search' in query&&(!query.search||query.search.length>100||query.search.trim()!==query.search||/[\x00-\x1f]/.test(query.search))))
      throw new TypeError('invalid native FIT-AP workbook scope')
  }
  if (apiPath === '/api/v2/integer/local-diagnostic/wireless-export') {
    const rows=query.rows.split(',')
    if(!/^[1-9][0-9]{0,18}$/.test(query.site_id)||BigInt(query.site_id)>9223372036854775807n||!/^[a-f0-9]{32}$/.test(query.requested_launch_id)
      ||!/^[a-f0-9]{32}$/.test(query.scan_ref)||!['csv','xlsx'].includes(query.format)||rows.length>256||new Set(rows).size!==rows.length
      ||!rows.every(row=>/^(?:0|[1-9][0-9]{0,2})$/.test(row)&&Number(row)<256))throw new TypeError('invalid exact wireless observation export scope')
  }
  if (apiPath === '/api/v2/integer/catalog/rail-base-data/export') {
    if (!/^[1-9][0-9]{0,18}$/.test(query.site_id)||BigInt(query.site_id)>9223372036854775807n
      ||!/^[a-f0-9]{32}$/.test(query.requested_launch_id)||!['stations','segments','vehicles'].includes(query.category))
      throw new TypeError('invalid native rail base-data export scope')
  }
  if (apiPath === '/api/v2/integer/catalog/device-archive/export') {
    const validId = (value: string | undefined): boolean => Boolean(value && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n)
    const selected = query.selected_ids?.split(',') ?? []
    if (!validId(query.site_id) || !/^[a-f0-9]{32}$/.test(query.requested_launch_id)
      || ('mode' in query && query.mode !== 'selected')
      || ('format' in query && !['csv','xlsx'].includes(query.format))
      || (query.mode === 'selected') !== ('selected_ids' in query)
      || ('selected_ids' in query && (!selected.length || selected.length > 100 || new Set(selected).size !== selected.length || !selected.every(validId)
        || ['org_id','unassigned','kind','search'].some(key => key in query)))
      || ('org_id' in query && !validId(query.org_id))
      || ('unassigned' in query && (query.unassigned !== 'true' || 'org_id' in query))
      || ('kind' in query && !['switch', 'ac', 'fit_ap', 'mr', 'other'].includes(query.kind))
      || ('search' in query && (!query.search || query.search.length > 100 || query.search.trim() !== query.search || /[\x00-\x1f]/.test(query.search)))) {
      throw new TypeError('invalid native V2 device archive export scope')
    }
  }
  if (apiPath === '/api/v2/integer/unattended/history/export') {
    validateNativeUnattendedExportScope(query, true)
  }
  if (v2LocalMeshReportDownloadPath.test(apiPath)) {
    if (!/^[1-9][0-9]{0,18}$/.test(query.site_id) || BigInt(query.site_id) > 9223372036854775807n
      || !/^[a-f0-9]{32}$/.test(query.requested_launch_id)) throw new TypeError('invalid local MESH report scope')
  }
  const localMeshRaw = v2LocalMeshRawDownloadPath.exec(apiPath)
  if (localMeshRaw) {
    if (![localMeshRaw[1], query.site_id, query.session_id].every(id =>
      /^[1-9][0-9]{0,18}$/.test(id) && BigInt(id) <= 9223372036854775807n)
      || !/^[a-f0-9]{32}$/.test(query.requested_launch_id) || !/^[a-f0-9]{32}$/.test(query.origin_launch_id)
      || !/^[a-f0-9]{64}$/.test(query.raw_sha256)) throw new TypeError('invalid local MESH raw history scope')
  }
  if (apiPath === '/api/v2/integer/history-index/mesh-observation-export') {
    validateNativeUnattendedExportScope({...query,operation:'QUICK_PING'})
    const validCommandScope = 'include_raw_only' in query
      ? query.include_raw_only === 'true' && query.origin === 'NATIVE_CAPTURE'
        && ['MR_MESH_LINK', 'MR_MESH_SWITCH_HISTORY', 'MR_CHANNEL_BUSY', 'MR_RADIO_STATISTICS'].includes(query.operation)
      : ['MR_MESH_LINK', 'AC_MESH_LINK'].includes(query.operation) && ['NATIVE_CAPTURE', 'MACHINE_RETURN'].includes(query.origin)
    if (!['PRIMARY','BACKUP'].includes(query.role) || !validCommandScope) throw new TypeError('invalid exact Mesh-Link export scope')
  }
  if (apiPath === '/api/v2/integer/history-index/syslog-unassociated-export') {
    // Site/time gate without any invented mapped identity. The backend
    // independently verifies canonical IP and exact saved mapping state.
    validateNativeUnattendedExportScope({...query,operation:'SYSLOG'})
    if(!/^[0-9a-f:.]{1,45}$/.test(query.source_ip)||!['UNMAPPED','AMBIGUOUS'].includes(query.mapping_state)) {
      throw new TypeError('invalid exact unassociated Syslog export scope')
    }
  }
  if (apiPath === '/api/v2/integer/history-index/wmesh-event-export') {
    // Reuse the exact integer target and UTC half-open range gate. WMESH
    // stays 24h; explicit SYSLOG_ALL permits 31d for this selected address.
    validateNativeUnattendedExportScope({...query,operation:'QUICK_PING'})
    const validMac= /^(?:[a-f0-9]{12}|(?:[a-f0-9]{2}:){5}[a-f0-9]{2}|(?:[a-f0-9]{2}-){5}[a-f0-9]{2}|(?:[a-f0-9]{4}-){2}[a-f0-9]{4}|(?:[a-f0-9]{4}\.){2}[a-f0-9]{4})$/i
    const allSyslog=query.event_type==='SYSLOG_ALL'
    const wideRange=allSyslog||query.event_type==='APMGR_ALL'
    if (!['PRIMARY','BACKUP'].includes(query.role) || (!wideRange && Date.parse(query.before_at)-Date.parse(query.from_at)>86_400_000)
       || !['WMESH_ALL','MESH_LINKUP','MESH_LINKDOWN','MESH_ACTIVELINK_SWITCH','IFNET_PHY_UPDOWN','MR_LOG','APMGR_ALL','SYSLOG_ALL'].includes(query.event_type)
       || ((allSyslog||query.event_type==='APMGR_ALL') && ('mac' in query || 'mac_field' in query || 'keyword' in query))
       || ('mac_field' in query && !['PEER','RADIO'].includes(query.mac_field))
       || ('mac' in query && (!validMac.test(query.mac) || ['IFNET_PHY_UPDOWN','MR_LOG'].includes(query.event_type)))
       || ('keyword' in query && query.keyword.length>256)) {
      throw new TypeError('invalid exact V2 WMESH event export scope')
    }
  }

}

function validateNativeUnattendedExportScope(query: Record<string, string>, allowTargets = false): void {
  const validId = (value: string | undefined): boolean => Boolean(value && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n)
  const exactUtc = (value: string): number => {
    if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(value)) return NaN
    const millis = Date.parse(value)
    return Number.isFinite(millis) && new Date(millis).toISOString() === value ? millis : NaN
  }
  const from = exactUtc(query.from_at), before = exactUtc(query.before_at)
  const validRole = (role: unknown) => role === 'PRIMARY' || role === 'BACKUP'
  let validTargets = false
  if ('targets' in query && allowTargets && !('device_id' in query) && !('address_id' in query) && !('role' in query)) {
    try {
      const targets: unknown = JSON.parse(query.targets)
      validTargets = Array.isArray(targets) && targets.length >= 1 && targets.length <= 16
        && targets.every(t => Array.isArray(t) && t.length === 3
          && typeof t[0] === 'string' && validId(t[0]) && typeof t[1] === 'string' && validId(t[1]) && validRole(t[2]))
        && new Set(targets.map(t => t[0] + ':' + t[1])).size === targets.length
    } catch { validTargets = false }
  }
  if (!validId(query.site_id) || !/^[a-f0-9]{32}$/.test(query.requested_launch_id)
    || query.format !== 'json' || !Number.isFinite(from) || !Number.isFinite(before)
    || from < 0 || before > 9223372036854 || before <= from || before - from > 31 * 86_400_000
    || ('collection_id' in query && (!['HEARTBEAT', 'QUICK_PING'].includes(query.operation) || 'targets' in query || !validId(query.collection_id)))
    || (allowTargets && (('role' in query && (!validRole(query.role) || query.operation === 'SYSLOG'))
      || ((query.operation === 'QUICK_PING' || query.operation === 'FIT_AP_OPTICAL') && !('targets' in query) && !validRole(query.role))))
    || (query.operation === 'PROBE_COMBINED' && !validTargets)
    || (query.operation === 'FIT_AP_OPTICAL' && ('targets' in query || !('device_id' in query) || !('address_id' in query) || !('role' in query)))
    || (query.operation === 'HEARTBEAT' || query.operation === 'QUICK_PING' || query.operation === 'PROBE_COMBINED' || query.operation === 'FIT_AP_OPTICAL'
      ? ('targets' in query ? !validTargets : !validId(query.device_id) || !validId(query.address_id))
      : query.operation !== 'SYSLOG' || 'device_id' in query || 'address_id' in query || 'targets' in query)) {
    throw new TypeError('invalid native V2 unattended export scope')
  }
}

function validateQuery(value: unknown): Record<string, string> {
  const record = asRecord(value, 'download query')
  const entries = Object.entries(record)
  if (entries.length > MAX_QUERY_FIELDS) {
    throw new TypeError(`download query must contain at most ${MAX_QUERY_FIELDS} fields`)
  }
  const result: Record<string, string> = {}
  for (const [key, item] of entries) {
    if (!QUERY_KEY_RE.test(key) || SENSITIVE_QUERY_KEY_RE.test(key)) {
      throw new TypeError('download query key is invalid')
    }
    if (
      typeof item !== 'string'
      || item.length > MAX_QUERY_VALUE_LENGTH
      || /[\u0000-\u001f]/.test(item)
    ) {
      throw new TypeError('download query value is invalid')
    }
    result[key] = item
  }
  return result
}

function asRecord(value: unknown, name: string): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new TypeError(`${name} must be an object`)
  }
  return value as Record<string, unknown>
}

function rejectUnknownKeys(record: Record<string, unknown>, allowed: string[]): void {
  const unknown = Object.keys(record).filter((key) => !allowed.includes(key))
  if (unknown.length) throw new TypeError(`unsupported field: ${unknown[0]}`)
}
