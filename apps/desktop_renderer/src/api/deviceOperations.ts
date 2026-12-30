import { apiRequest } from './client'

export const deviceMaintenanceTask = 'device_maintenance_collection'
const root = '/api/device-operations'

export function getDeviceTaskCapabilities(): Promise<{ upgrade_lab: boolean; config_deploy_lab?: boolean; fit_ap_tasks?: DeviceTaskKind[] }> {
  return apiRequest(root + '/capabilities')
}

export const deviceTaskLabels = {
  configuration: '配置收集', backup: '配置备份', diagnostic: '诊断收集',
  optical: '光衰收集', lldp: 'LLDP 收集', version: '版本检查', custom: '自定义命令采集',
  wireless: '无线信息收集', mesh: 'MESH 收集',
  config_diff: '配置快照差异', config_preview: '已保存配置快照', health: '设备健康检查',
  config_generate: '生成待审阅配置', config_deploy_preview: '实验配置预览', config_deploy: '实验配置下发',
  upgrade_lab: '模拟版本升级',
} as const

export type DeviceTaskKind = keyof typeof deviceTaskLabels
export type TargetGroup = number | 'all' | 'ungrouped'

export interface CommandTemplate {
  source: string
  schema_fields: Record<string, { type: string; required?: boolean; default?: unknown }>
  values: Record<string, unknown>
}

export interface CommandPreview {
  commands: string[]
  risk: 'read_only' | 'configuration_change'
}

export interface SavedTemplateDefinition extends Omit<CommandTemplate, 'values'> {
  name: string
  category: string
  vendor: 'h3c'
  platform: 'comware'
  device_roles: string[]
  command_type: CommandPreview['risk']
  enabled: boolean
}

export interface SavedTemplate extends SavedTemplateDefinition {
  template_id: string
  version: number
  updated_at: string
}

export interface SavedTemplateParameters {
  template_id: string
  version: number
  values: Record<string, unknown>
}

export interface SavedTemplatePreview extends CommandPreview {
  template_id: string
  version: number
  preview_digest: string
}

export interface DeviceTaskReference {
  lifecycle?: 'CREATED' | 'QUEUED' | 'RETRYING'
  scheduled_at?: string | null
  task_id: string
  run_id: string
  target_count: number
}

export interface DeviceExecution {
  management_address?: string
  current_device_group?: { id: number | null; name: string } | null
  device_type?: string
  identity_from_current_inventory?: boolean
  upgrade_status?: 'verified' | 'rolled_back' | 'already_current'
  previous_version?: string
  device_uuid: string
  device_name?: string
  status: 'success' | 'failed' | 'partial' | 'skipped'
  started_at: string
  finished_at: string
  elapsed_ms?: number
  message?: string
  warning_message?: string
  collect_run_uuid?: string
  software_version?: string
  device_model?: string
  snapshot_ids?: number[]
  snapshot_versions?: { id: number; type: string; timestamp: string; content_sha256: string; file_sha256: string | null }[]
  snapshot_types?: string[]
  record_count?: number
  records_truncated?: boolean
  wireless_summary?: Record<string, unknown>
  ac_time?: string
  records?: Record<string, unknown>[]
  deployment?: { diff: string; address: string; verified?: boolean; restored?: boolean; rollback_status?: string; plan_sha256?: string }
  command_results?: { command: string; status: string; output: string; elapsed_ms?: number }[]
}

export interface DeviceTaskResult {
  lifecycle?: 'CREATED' | 'QUEUED' | 'RUNNING' | 'RETRYING' | 'CANCELLED' | 'FAILED' | 'SUCCEEDED' | 'PARTIAL_SUCCESS' | null
  kind?: DeviceTaskKind
  task_id?: string
  run_id?: string
  template?: { template_id?: string }
  items?: DeviceExecution[]
}

function post<T>(path: string, body?: object): Promise<T> {
  return apiRequest<T>(root + path, { method: 'POST', body: body ? JSON.stringify(body) : undefined })
}

export function previewCommandTemplate(template: CommandTemplate): Promise<CommandPreview> {
  return post('/templates/preview', template)
}

export function listCommandTemplates(): Promise<SavedTemplate[]> {
  return apiRequest(root + '/templates')
}

export function getCommandTemplateVersions(templateId: string): Promise<SavedTemplate[]> {
  return apiRequest(`${root}/templates/${encodeURIComponent(templateId)}/versions`)
}

export function saveCommandTemplate(definition: SavedTemplateDefinition, current?: SavedTemplate, offline = false): Promise<SavedTemplate> {
  if (!current) return post(offline ? '/templates?offline_configuration=true' : '/templates', definition)
  return apiRequest(`${root}/templates/${encodeURIComponent(current.template_id)}?expected_version=${current.version}${offline ? '&offline_configuration=true' : ''}`, {
    method: 'PUT', body: JSON.stringify(definition),
  })
}

export function previewSavedTemplate(parameters: SavedTemplateParameters): Promise<SavedTemplatePreview> {
  return post('/templates/saved-preview', parameters)
}

export interface DeviceTaskPayload {
  kind: DeviceTaskKind
  device_uuids: string[]
  group_id: TargetGroup | null
  organization_uid?: string | null
  concurrency?: number
  command_timeout?: number
  scheduled_at?: string
  template?: CommandTemplate
  saved_template?: SavedTemplateParameters & { preview_digest: string }
  deployment_confirmed?: boolean
  deployment_preview_id?: string
  target_digest?: string
}

export interface DeviceTaskPreflight {
  digest: string
  targets: { device_uuid: string; name: string; address: string; device_type: string; eligible: boolean; reason: string }[]
}

export function preflightDeviceTask(payload: DeviceTaskPayload, expectedSite: string): Promise<DeviceTaskPreflight> {
  return post('/tasks/preflight?expected_site=' + encodeURIComponent(expectedSite), payload)
}

export function startDeviceTask(payload: DeviceTaskPayload, expectedSite = ''): Promise<DeviceTaskReference> {
  return post('/tasks' + (expectedSite ? `?expected_site=${encodeURIComponent(expectedSite)}` : ''), payload)
}

export interface DeviceTaskSchedule {
  task_id: string
  scheduled_at: string
  request: { kind: DeviceTaskKind; device_uuids: string[] }
  status: 'WAITING' | 'SUBMITTED' | 'FAILED' | 'CANCELLED'
  error: string
  next_execution_at?: string | null
  last_execution_at?: string | null
  execution_round?: number
  execution_task_id?: string | null
  execution_run_id?: string | null
  execution_status?: string | null
  execution_result?: string
  execution_error?: string
}

export function listDeviceTaskSchedules(): Promise<DeviceTaskSchedule[]> {
  return apiRequest(root + '/schedules')
}

export function cancelDeviceTaskSchedule(id: string): Promise<void> {
  return apiRequest(`${root}/schedules/${encodeURIComponent(id)}`, { method: 'DELETE' })
}

export function getDeviceTaskResult(id: string, expectedSite = ''): Promise<DeviceTaskResult> {
  const query = expectedSite ? `?expected_site=${encodeURIComponent(expectedSite)}` : ''
  return apiRequest(`${root}/tasks/${encodeURIComponent(id)}/result${query}`)
}

export function retryDeviceTask(id: string, expectedSite = '', deviceUuid?: string): Promise<DeviceTaskReference> {
  const query = new URLSearchParams()
  if (expectedSite) query.set('expected_site', expectedSite)
  if (deviceUuid) query.set('device_uuid', deviceUuid)
  return post(`/tasks/${encodeURIComponent(id)}/retry` + (query.size ? `?${query}` : ''))
}

export function listTaskOrganizations(): Promise<{ uid: string; name: string; parent_uid: string }[]> {
  return apiRequest(root + '/organizations')
}

export function startDeviceTaskResultExport(id: string, format: 'xlsx' | 'csv' | 'json' | 'txt', expectedSite = ''): Promise<{ task_id: string }> {
  const query = new URLSearchParams({ format })
  if (expectedSite) query.set('expected_site', expectedSite)
  return post(`/tasks/${encodeURIComponent(id)}/exports?${query}`)
}


export function startTaskLogExport(
  taskId: string, site: string,
  filters: { device_id: string; level: string; keyword: string; started_at?: string; ended_at?: string },
): Promise<{ task_id: string }> {
  return post(`/tasks/${encodeURIComponent(taskId)}/log-exports?expected_site=${encodeURIComponent(site)}`, filters)
}
