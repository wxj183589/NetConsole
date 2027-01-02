import { apiRequest } from './client'
import type {
  LldpIncident,
  LldpIncidentAction,
  LldpIncidentPage,
  DeviceConnectionProtocol,
  DeviceConnectionTest,
  DeviceCredentialReveal,
  DeviceDeleteResult,
  DeviceDeleteToken,
  DeviceDetailResponse,
  DeviceDetailHistoryPage,
  DeviceEditProfileResponse,
  DeviceDetailRefreshTask,
  DeviceDetailSectionResponse,
  DeviceInterfaceDetailResponse,
  DeviceInterfaceEngineeringScope,
  DeviceInterfaceEngineeringOverride,
  DeviceDetailSection,
  DeviceDetailSectionQuery,
  DeviceExportRequest,
  DeviceExternalTerminalAction,
  DeviceExternalTerminalBatch,
  DeviceExternalTerminalPreflight,
  DeviceExternalTerminalConfirmation,
  DeviceExternalTerminalSettings,
  DeviceFormConnectionTestRequest,
  DeviceGroup,
  DeviceImportPreview,
  DeviceImportMatchStrategy,
  DeviceImportWriteMode,
  DeviceHistoryPage,
  DeviceRecentChangeCounts,
  DeviceOverviewResponse,
  DeviceListQuery,
  DeviceMaintenanceBatchResult,
  DeviceMaintenanceExecuteRequest,
  DeviceMaintenanceOptions,
  DeviceMaintenancePatchRequest,
  DeviceMaintenancePreview,
  DeviceMaintenanceRequest,
  DeviceMaintenanceResultItem,
  DeviceClassificationUpdateRequest,
  DeviceClassificationUpdateResponse,
  DevicePage,
  DeviceTaskBatch,
  DeviceHealthCheckTask,
  DeviceConnectionHealthCheckTask,
  DeviceTaskReference,
  DeviceWriteRequest,
  DeviceWriteResponse,
} from '../types/deviceManagement'

function queryString(values: DeviceListQuery): string {
  const params = new URLSearchParams()
  Object.entries(values).forEach(([key, value]) => {
    if (Array.isArray(value)) {
      for (const selection of value) if (selection) params.append(key, selection)
    } else if (value !== undefined && value !== null && value !== '') {
      params.set(key, String(value))
    }
  })
  const query = params.toString()
  return query ? `?${query}` : ''
}

export function listDevices(query: DeviceListQuery = {}, signal?: AbortSignal): Promise<DevicePage> {
  return apiRequest<DevicePage>(`/api/device-management/devices${queryString(query)}`, signal ? { signal } : undefined)
}

export function getDevice(deviceUuid: string): Promise<DeviceDetailResponse> {
  return apiRequest<DeviceDetailResponse>(`/api/device-management/devices/${encodeURIComponent(deviceUuid)}`)
}

export function startDeviceMaintenanceResultExport(batchId: string): Promise<DeviceTaskReference> {
  return apiRequest<DeviceTaskReference>(
    `/api/device-management/devices/batch-maintenance/${encodeURIComponent(batchId)}/export`,
    { method: 'POST' },
  )
}

export function getDeviceEditProfile(deviceUuid: string, signal?: AbortSignal): Promise<DeviceEditProfileResponse> {
  return apiRequest<DeviceEditProfileResponse>(
    `/api/device-management/devices/${encodeURIComponent(deviceUuid)}/edit-profile`,
    signal ? { signal } : undefined,
  )
}

export function revealDeviceCredential(deviceUuid: string, credentialField: string): Promise<DeviceCredentialReveal> {
  return apiRequest<DeviceCredentialReveal>(
    `/api/device-management/devices/${encodeURIComponent(deviceUuid)}/credentials/${encodeURIComponent(credentialField)}/reveal`,
  )
}

export function getDeviceOverview(deviceUuid: string, signal?: AbortSignal): Promise<DeviceOverviewResponse> {
  return apiRequest<DeviceOverviewResponse>(`/api/device-management/devices/${encodeURIComponent(deviceUuid)}/overview`, signal ? { signal } : undefined)
}

export function getDeviceRecentChangeCounts(deviceUuid: string, signal?: AbortSignal): Promise<DeviceRecentChangeCounts> {
  return apiRequest<DeviceRecentChangeCounts>(
    `/api/device-management/devices/${encodeURIComponent(deviceUuid)}/recent-change-counts`,
    signal ? { signal } : undefined,
  )
}

export function getDeviceDetailSection(
  deviceUuid: string,
  section: Exclude<DeviceDetailSection, 'overview'>,
  query: DeviceDetailSectionQuery = {},
  options: { signal?: AbortSignal } = {},
): Promise<DeviceDetailSectionResponse> {
  const paths: Record<Exclude<DeviceDetailSection, 'overview'>, string> = {
    interfaces: 'interfaces',
    optical: 'transceivers',
    lldp: 'lldp',
    configuration: 'config-snapshots',
    tasks: 'tasks',
    business: 'business-associations',
  }
  const params = new URLSearchParams()
  const values: DeviceDetailSectionQuery = { ...query }
  if (section === 'optical' && values.status) {
    values.severity = values.status
    delete values.status
  }
  Object.entries(values).forEach(([key, value]) => {
    if (Array.isArray(value)) {
      for (const item of value) if (item) params.append(key, item)
    } else if (value !== undefined && value !== null && value !== '') params.set(key, String(value))
  })
  const suffix = params.toString() ? `?${params.toString()}` : ''
  return apiRequest<DeviceDetailSectionResponse>(
    `/api/device-management/devices/${encodeURIComponent(deviceUuid)}/${paths[section]}${suffix}`,
    options.signal ? { signal: options.signal } : undefined,
  )
}

function lldpIncidentsPath(deviceUuid: string): string {
  return `/api/device-management/devices/${encodeURIComponent(deviceUuid)}/lldp/incidents`
}

export function getLldpIncidents(deviceUuid: string, page: number, signal: AbortSignal): Promise<LldpIncidentPage> {
  return apiRequest<LldpIncidentPage>(`${lldpIncidentsPath(deviceUuid)}?page=${page}`, { signal })
}

export function appendLldpIncidentAction(deviceUuid: string, incidentId: number, action: LldpIncidentAction, note: string): Promise<LldpIncident> {
  return apiRequest<LldpIncident>(`${lldpIncidentsPath(deviceUuid)}/${incidentId}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, note }),
  })
}

export function getDeviceInterfaceDetail(deviceUuid: string, interfaceName: string, signal?: AbortSignal): Promise<DeviceInterfaceDetailResponse> {
  return apiRequest<DeviceInterfaceDetailResponse>(
    `/api/device-management/devices/${encodeURIComponent(deviceUuid)}/interfaces/${encodeURIComponent(interfaceName)}`,
    signal ? { signal } : undefined,
  )
}

export function updateDeviceInterfaceEngineering(
  deviceUuid: string,
  interfaceName: string,
  payload: DeviceInterfaceEngineeringOverride,
): Promise<DeviceInterfaceEngineeringScope> {
  return apiRequest<DeviceInterfaceEngineeringScope>(
    `/api/device-management/devices/${encodeURIComponent(deviceUuid)}/interfaces/${encodeURIComponent(interfaceName)}/engineering`,
    { method: 'POST', body: JSON.stringify(payload) },
  )
}

export function refreshDeviceDetails(deviceUuid: string, idempotencyKey?: string): Promise<DeviceDetailRefreshTask> {
  return apiRequest<DeviceDetailRefreshTask>(
    `/api/device-management/devices/${encodeURIComponent(deviceUuid)}/refresh`,
    {
      method: 'POST',
      body: JSON.stringify({ operation_id: 'device.inventory.collect', ...(idempotencyKey ? { idempotency_key: idempotencyKey } : {}) }),
    },
  )
}

export function getDeviceRecentChanges(
  deviceUuid: string,
  kind: 'interface' | 'optical' | 'lldp',
  objectName: string,
  page = 1,
  pageSize = 10,
  signal?: AbortSignal,
  window?: { siteId?: string; startTime?: string; endTime?: string },
): Promise<DeviceDetailHistoryPage> {
  const params = new URLSearchParams({ kind, object_name: objectName, page: String(page), page_size: String(pageSize) })
  if (window?.siteId) params.set('expected_site_id', window.siteId)
  if (window?.startTime) params.set('start_time', window.startTime)
  if (window?.endTime) params.set('end_time', window.endTime)
  return apiRequest<DeviceDetailHistoryPage>(
    `/api/device-management/devices/${encodeURIComponent(deviceUuid)}/history?${params}`,
    signal ? { signal } : undefined,
  )
}

export function startDeviceConnectionTest(deviceUuid: string, protocol: DeviceConnectionProtocol): Promise<DeviceConnectionTest> {
  return apiRequest<DeviceConnectionTest>(`/api/device-management/devices/${encodeURIComponent(deviceUuid)}/connection-tests`, {
    method: 'POST',
    body: JSON.stringify({ protocol }),
  })
}

export function getDeviceConnectionTest(taskId: string): Promise<DeviceConnectionTest> {
  return apiRequest<DeviceConnectionTest>(`/api/device-management/connection-tests/${encodeURIComponent(taskId)}`)
}

export function getDeviceGroupTotals(signal?: AbortSignal): Promise<{ total: number; ungrouped: number }> {
  return apiRequest('/api/device-management/groups/totals', { signal })
}

export function listDeviceGroups(signal?: AbortSignal): Promise<DeviceGroup[]> {
  return apiRequest<DeviceGroup[]>('/api/device-management/groups', { signal })
}

export function createDevice(payload: DeviceWriteRequest): Promise<DeviceWriteResponse> {
  return apiRequest<DeviceWriteResponse>('/api/device-management/devices', { method: 'POST', body: JSON.stringify(payload) })
}

export function updateDevice(deviceUuid: string, payload: DeviceWriteRequest): Promise<DeviceWriteResponse> {
  return apiRequest<DeviceWriteResponse>(`/api/device-management/devices/${encodeURIComponent(deviceUuid)}`, { method: 'PUT', body: JSON.stringify(payload) })
}

export function getDeviceMaintenanceOptions(signal?: AbortSignal): Promise<DeviceMaintenanceOptions> {
  return apiRequest<DeviceMaintenanceOptions>(
    '/api/device-management/devices/maintenance-options',
    signal ? { signal } : undefined,
  )
}

export function patchDeviceMaintenance(deviceUuid: string, payload: DeviceMaintenancePatchRequest): Promise<DeviceMaintenanceResultItem> {
  return apiRequest<DeviceMaintenanceResultItem>(
    `/api/device-management/devices/${encodeURIComponent(deviceUuid)}/maintenance`,
    { method: 'PATCH', body: JSON.stringify(payload) },
  )
}

export function previewDeviceMaintenance(payload: DeviceMaintenanceRequest): Promise<DeviceMaintenancePreview> {
  return apiRequest<DeviceMaintenancePreview>('/api/device-management/devices/batch-maintenance/preview', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function executeDeviceMaintenance(payload: DeviceMaintenanceExecuteRequest): Promise<DeviceMaintenanceBatchResult> {
  return apiRequest<DeviceMaintenanceBatchResult>('/api/device-management/devices/batch-maintenance/execute', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function retryDeviceMaintenance(batchId: string): Promise<DeviceMaintenanceBatchResult> {
  return apiRequest<DeviceMaintenanceBatchResult>(
    `/api/device-management/devices/batch-maintenance/${encodeURIComponent(batchId)}/retry`,
    { method: 'POST' },
  )
}

export function getDeviceMaintenanceBatch(batchId: string): Promise<DeviceMaintenanceBatchResult> {
  return apiRequest<DeviceMaintenanceBatchResult>(
    `/api/device-management/devices/batch-maintenance/${encodeURIComponent(batchId)}`,
  )
}

export function duplicateDevice(deviceUuid: string): Promise<DeviceWriteResponse> {
  return apiRequest<DeviceWriteResponse>(`/api/device-management/devices/${encodeURIComponent(deviceUuid)}/duplicate`, { method: 'POST' })
}

export function createDeviceGroup(name: string): Promise<DeviceGroup> {
  return apiRequest<DeviceGroup>('/api/device-management/groups', { method: 'POST', body: JSON.stringify({ name }) })
}

export function renameDeviceGroup(groupId: number, name: string): Promise<DeviceGroup> {
  return apiRequest<DeviceGroup>(`/api/device-management/groups/${groupId}`, { method: 'PATCH', body: JSON.stringify({ name }) })
}

export function deleteDeviceGroup(groupId: number): Promise<void> {
  return apiRequest<void>(`/api/device-management/groups/${groupId}`, { method: 'DELETE' })
}

export function assignDeviceGroup(deviceUuids: string[], groupId: number | null): Promise<{ success: number; failed: number; group_id: number | null }> {
  return apiRequest<{ success: number; failed: number; group_id: number | null }>('/api/device-management/groups/assign', { method: 'POST', body: JSON.stringify({ device_uuids: deviceUuids, group_id: groupId }) })
}

export function updateDeviceClassification(payload: DeviceClassificationUpdateRequest): Promise<DeviceClassificationUpdateResponse> {
  return apiRequest<DeviceClassificationUpdateResponse>('/api/device-management/devices/classification', {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export function issueDeviceDeleteToken(deviceUuids: string[], requireOpticalHistoryRetention = false): Promise<DeviceDeleteToken> {
  return apiRequest<DeviceDeleteToken>('/api/device-management/devices/delete-confirmation', {
    method: 'POST',
    body: JSON.stringify({ device_uuids: deviceUuids, ...(requireOpticalHistoryRetention ? { require_optical_history_retention: true } : {}) }),
  })
}

export function deleteDevices(deviceUuids: string[], confirmationToken: string, requireOpticalHistoryRetention = false): Promise<DeviceDeleteResult> {
  return apiRequest<DeviceDeleteResult>('/api/device-management/devices/batch-delete', {
    method: 'POST',
    body: JSON.stringify({
      device_uuids: deviceUuids, confirmation_token: confirmationToken,
      ...(requireOpticalHistoryRetention ? { require_optical_history_retention: true } : {}),
    }),
  })
}

export function startBatchRefreshDetails(deviceUuids: string[]): Promise<DeviceTaskBatch> {
  return apiRequest<DeviceTaskBatch>('/api/device-management/devices/batch-refresh-details', { method: 'POST', body: JSON.stringify({ device_uuids: deviceUuids }) })
}

export function getBatchRefresh(batchId: string): Promise<DeviceTaskBatch> {
  return apiRequest<DeviceTaskBatch>(`/api/device-management/batch-refreshes/${encodeURIComponent(batchId)}`)
}

export function startBatchConnectionTests(deviceUuids: string[]): Promise<DeviceTaskBatch> {
  return apiRequest<DeviceTaskBatch>('/api/device-management/devices/batch-connection-tests', { method: 'POST', body: JSON.stringify({ device_uuids: deviceUuids }) })
}

export function startDeviceHealthCheck(deviceUuids: string[], concurrencyLimit = 4): Promise<DeviceHealthCheckTask> {
  return apiRequest<DeviceHealthCheckTask>('/api/device-management/health-checks', {
    method: 'POST',
    body: JSON.stringify({ device_uuids: deviceUuids, concurrency_limit: concurrencyLimit }),
  })
}

export function getDeviceHealthCheck(taskId: string): Promise<DeviceHealthCheckTask> {
  return apiRequest<DeviceHealthCheckTask>(`/api/device-management/health-checks/${encodeURIComponent(taskId)}`)
}

export function cancelDeviceHealthCheck(taskId: string): Promise<DeviceHealthCheckTask> {
  return apiRequest<DeviceHealthCheckTask>(`/api/device-management/health-checks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' })
}

export function startDeviceConnectionHealthCheck(deviceUuids: string[], concurrencyLimit = 4): Promise<DeviceConnectionHealthCheckTask> {
  return apiRequest<DeviceConnectionHealthCheckTask>('/api/device-management/devices/connection-health-checks', {
    method: 'POST',
    body: JSON.stringify({ device_uuids: deviceUuids, concurrency_limit: concurrencyLimit }),
  })
}

export function getDeviceConnectionHealthCheck(taskId: string): Promise<DeviceConnectionHealthCheckTask> {
  return apiRequest<DeviceConnectionHealthCheckTask>(`/api/device-management/devices/connection-health-checks/${encodeURIComponent(taskId)}`)
}

export function cancelDeviceConnectionHealthCheck(taskId: string): Promise<DeviceConnectionHealthCheckTask> {
  return apiRequest<DeviceConnectionHealthCheckTask>(`/api/device-management/devices/connection-health-checks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' })
}

export function startDeviceOpticalRefresh(deviceUuid: string): Promise<DeviceTaskReference> {
  return apiRequest<DeviceTaskReference>(`/api/device-management/devices/${encodeURIComponent(deviceUuid)}/refresh-optical`, { method: 'POST' })
}

export function getDeviceHistory(
  deviceUuid: string,
  kind: 'interface' | 'optical' | 'lldp',
  objectName: string,
  page = 1,
  pageSize = 10,
): Promise<DeviceHistoryPage> {
  const params = new URLSearchParams({
    kind,
    object_name: objectName,
    page: String(page),
    page_size: String(pageSize),
  })
  return apiRequest<DeviceHistoryPage>(`/api/device-management/devices/${encodeURIComponent(deviceUuid)}/history?${params}`)
}

export function previewDeviceImport(
  file: File,
  matchStrategy: DeviceImportMatchStrategy,
  writeMode: DeviceImportWriteMode,
): Promise<DeviceImportPreview> {
  const form = new FormData()
  form.append('file', file)
  form.append('match_strategy', matchStrategy)
  form.append('write_mode', writeMode)
  return apiRequest<DeviceImportPreview>('/api/device-management/imports/preview', { method: 'POST', body: form })
}

export function confirmDeviceImport(previewToken: string, duplicateStrategy: 'reject' | 'skip' | 'create_new'): Promise<DeviceTaskReference> {
  return apiRequest<DeviceTaskReference>('/api/device-management/imports/confirm', { method: 'POST', body: JSON.stringify({ preview_token: previewToken, duplicate_strategy: duplicateStrategy }) })
}

export function startDeviceFormConnectionTest(payload: DeviceFormConnectionTestRequest): Promise<DeviceConnectionTest> {
  return apiRequest<DeviceConnectionTest>('/api/device-management/connection-tests/form', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function startDeviceCsvExport(payload: DeviceExportRequest): Promise<DeviceTaskReference> {
  return apiRequest<DeviceTaskReference>('/api/device-management/exports/csv', { method: 'POST', body: JSON.stringify(payload) })
}

export function getDeviceExportTask(taskId: string): Promise<DeviceTaskReference> {
  return apiRequest<DeviceTaskReference>(`/api/device-management/exports/${encodeURIComponent(taskId)}`)
}

export function startDeviceTemplateExport(): Promise<DeviceTaskReference> {
  return apiRequest<DeviceTaskReference>('/api/device-management/exports/template', { method: 'POST', body: JSON.stringify({}) })
}

export function startSecureCrtExport(payload: DeviceExportRequest): Promise<DeviceTaskReference> {
  return apiRequest<DeviceTaskReference>('/api/device-management/exports/securecrt', { method: 'POST', body: JSON.stringify(payload) })
}

export function startSecureCrtExportWithTemplate(payload: DeviceExportRequest, file: File): Promise<DeviceTaskReference> {
  const form = new FormData()
  form.append('selection', JSON.stringify(payload))
  form.append('file', file)
  return apiRequest<DeviceTaskReference>('/api/device-management/exports/securecrt-with-template', { method: 'POST', body: form })
}

export function startDeviceDiagnosticDownload(deviceUuids: string[]): Promise<DeviceTaskReference> {
  return apiRequest<DeviceTaskReference>('/api/device-management/diagnostic-download', { method: 'POST', body: JSON.stringify({ device_uuids: deviceUuids }) })
}

export function requestExternalTerminal(deviceUuid: string, terminalType: 'securecrt' | 'putty' | 'xshell' | 'openssh'): Promise<DeviceExternalTerminalAction> {
  return apiRequest<DeviceExternalTerminalAction>(`/api/device-management/devices/${encodeURIComponent(deviceUuid)}/external-terminal`, { method: 'POST', body: JSON.stringify({ terminal_type: terminalType }) })
}

export function issueExternalTerminalConfirmation(deviceUuids: string[], terminalType: 'securecrt' | 'putty' | 'xshell' | 'openssh'): Promise<DeviceExternalTerminalConfirmation> {
  return apiRequest<DeviceExternalTerminalConfirmation>('/api/device-management/external-terminal/confirmation', { method: 'POST', body: JSON.stringify({ device_uuids: deviceUuids, terminal_type: terminalType }) })
}

export function launchExternalTerminals(deviceUuids: string[], terminalType: 'securecrt' | 'putty' | 'xshell' | 'openssh', confirmationToken = ''): Promise<DeviceExternalTerminalBatch> {
  return apiRequest<DeviceExternalTerminalBatch>('/api/device-management/external-terminal/launch', { method: 'POST', body: JSON.stringify({ device_uuids: deviceUuids, terminal_type: terminalType, confirmation_token: confirmationToken }) })
}

export function getDeviceTerminalPreflight(deviceUuids: string[], terminalType: 'securecrt' | 'putty' | 'xshell' | 'openssh'): Promise<DeviceExternalTerminalPreflight> {
  return apiRequest<DeviceExternalTerminalPreflight>('/api/device-management/external-terminal/preflight', {
    method: 'POST',
    body: JSON.stringify({ device_uuids: deviceUuids, terminal_type: terminalType }),
  })
}

export function getExternalTerminalSettings(): Promise<DeviceExternalTerminalSettings> {
  return apiRequest<DeviceExternalTerminalSettings>('/api/device-management/external-terminal/settings')
}

export function updateExternalTerminalSettings(payload: DeviceExternalTerminalSettings): Promise<DeviceExternalTerminalSettings> {
  return apiRequest<DeviceExternalTerminalSettings>('/api/device-management/external-terminal/settings', { method: 'PUT', body: JSON.stringify(payload) })
}
