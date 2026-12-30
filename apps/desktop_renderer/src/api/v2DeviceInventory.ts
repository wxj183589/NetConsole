import { apiRequest } from './client'
import type { IntegerCatalogDevice, IntegerCatalogDevicePage, IntegerWireId } from './v2IntegerCatalog'

export interface InventoryDevice extends IntegerCatalogDevice {
  primary_address: string | null
  backup_address: string | null
  engineering_attributes?: DeviceEngineeringAttributes
}

export type EngineeringProjectPhase = 'phase_1' | 'phase_2' | 'phase_3' | 'other' | 'unspecified'
export type EngineeringParticipation = 'included' | 'excluded' | 'unspecified'
export type EngineeringWorkScope = 'included' | 'excluded'
export interface DeviceEngineeringAttributes {
  project_phase: EngineeringProjectPhase
  debugging_status: EngineeringParticipation
  work_scope_status: EngineeringWorkScope
  work_scope_reason: string | null
  updated_at_ns: string | null
}
export interface DeviceEngineeringAttributesBatchItem {
  device_id: string
  expected_updated_at_ns: string | null
  fields: Partial<Pick<DeviceEngineeringAttributes, 'project_phase' | 'debugging_status' | 'work_scope_status' | 'work_scope_reason'>>
}
export interface DeviceEngineeringAttributesBatchResultItem {
  device_id: IntegerWireId
  status: 'SAVED' | 'UNCHANGED' | 'CONFLICT' | 'NOT_FOUND' | 'FORBIDDEN' | 'INVALID'
  engineering_attributes?: DeviceEngineeringAttributes
}
export function updateDeviceEngineeringAttributesBatch(siteId: string, launchId: string, items: DeviceEngineeringAttributesBatchItem[]) {
  const params = new URLSearchParams({ site_id: siteId, requested_launch_id: launchId })
  return apiRequest<{ site_id: IntegerWireId; launch_id: string; items: DeviceEngineeringAttributesBatchResultItem[] }>(
    `/api/v2/integer/catalog/device-engineering-attributes/batch?${params}`,
    { method: 'POST', body: JSON.stringify({ items }), coalesce: false },
  )
}
export interface InventoryPage extends Omit<IntegerCatalogDevicePage, 'items'> {
  items: InventoryDevice[]
}
export interface InventoryFilters {
  search: string
  organization: string
  kind: string
}

export function listIntegerInventory(siteId: string, filters: InventoryFilters, options: {
  limit: number
  afterId?: IntegerWireId
  signal: AbortSignal
}): Promise<InventoryPage> {
  const params = new URLSearchParams({ site_id: siteId, inventory: 'true', limit: String(options.limit) })
  if (filters.search) params.set('search', filters.search)
  if (filters.organization === '__ungrouped__') params.set('unassigned', 'true')
  else if (filters.organization) params.set('org_id', filters.organization)
  if (filters.kind) params.set('kind', filters.kind)
  if (options.afterId !== undefined) params.set('after_id', String(options.afterId))
  return apiRequest<InventoryPage>(`/api/v2/integer/catalog/devices?${params}`, {
    signal: options.signal, coalesce: false,
  })
}

import type { IntegerCatalogDeviceDetail } from './v2IntegerCatalog'
export interface InventoryDetail extends IntegerCatalogDeviceDetail {
  controller_name: string | null
  fit_aps: { items: InventoryDevice[]; next_cursor: IntegerWireId | null; has_more: boolean }
  fit_ap_summary?: { total: number; retired: number; unassigned: number; segment_unrecorded: number }
  replacements?: { predecessor_id: IntegerWireId | null; successor_id: IntegerWireId | null }
}

export function getIntegerInventoryDetail(siteId: string, deviceId: string, options: {
  afterAddressId?: IntegerWireId
  afterPortId?: IntegerWireId
  afterFitApId?: IntegerWireId
  fitApOrganization?: string
  fitApSearch?: string
  includeReplacements?: boolean
  signal?: AbortSignal
} = {}): Promise<InventoryDetail> {
  const params = new URLSearchParams({ site_id: siteId, inventory: 'true', limit: '100' })
  if (options.afterAddressId !== undefined) params.set('after_address_id', String(options.afterAddressId))
  if (options.afterPortId !== undefined) params.set('after_port_id', String(options.afterPortId))
  if (options.afterFitApId !== undefined) params.set('after_fit_ap_id', String(options.afterFitApId))
  if (options.fitApOrganization === '__unassigned__') params.set('fit_ap_unassigned', 'true')
  else if (options.fitApOrganization) params.set('fit_ap_org_id', options.fitApOrganization)
  if (options.fitApSearch) params.set('fit_ap_search', options.fitApSearch)
  if (options.includeReplacements) params.set('include_replacements', 'true')
  return apiRequest<InventoryDetail>(`/api/v2/integer/catalog/devices/${encodeURIComponent(deviceId)}?${params}`, {
    ...(options.signal ? { signal: options.signal } : {}), coalesce: false,
  })
}

export interface DeviceBatchDestination {org_id:string;name:string;kind:string;parent_org_id:string|null}
export interface DeviceBatchMoveDestination extends DeviceBatchDestination {
  ancestors: [orgId: string, name: string][] // Immediate parent first, ending at the root.
}
export interface DeviceBatchSnapshot {device_id:string;name:string;kind:string;org_id:string|null;primary_address:string|null;backup_address:string|null}
export function moveDeviceOrganizations(siteId:string,launchId:string,targets:DeviceBatchSnapshot[],destination:DeviceBatchMoveDestination|null) {
  const params=new URLSearchParams({site_id:siteId,requested_launch_id:launchId})
  return apiRequest<{site_id:IntegerWireId;launch_id:string;device_ids:IntegerWireId[];changed_ids:IntegerWireId[];org_id:IntegerWireId|null}>(`/api/v2/integer/catalog/devices/batch-organization?${params}`,{method:'POST',body:JSON.stringify({targets,destination}),coalesce:false})
}
export function retireDeviceSelection(siteId:string,launchId:string,targets:DeviceBatchSnapshot[]) {
  const params=new URLSearchParams({site_id:siteId,requested_launch_id:launchId})
  return apiRequest<{site_id:IntegerWireId;launch_id:string;device_ids:IntegerWireId[];retired:boolean}>(`/api/v2/integer/catalog/devices/batch-retire?${params}`,{method:'POST',body:JSON.stringify({targets}),coalesce:false})
}

export function registerDeviceReplacement(siteId: string, launchId: string, retiredDeviceId: string, payload: {
  name: string; kind: string; org_id: IntegerWireId | null
  primary_address: string | null; backup_address: string | null
  expected_primary_address_id: IntegerWireId | null; expected_backup_address_id?: IntegerWireId
}) {
  const params = new URLSearchParams({ site_id: siteId, requested_launch_id: launchId })
  return apiRequest<{ site_id: IntegerWireId; launch_id: string; old_device_id: IntegerWireId; device_id: IntegerWireId }>(
    `/api/v2/integer/catalog/devices/${encodeURIComponent(retiredDeviceId)}/replace?${params}`,
    { method: 'POST', body: JSON.stringify(payload), coalesce: false },
  )
}

export interface DevicePrimaryAddressChange {
  expected_primary_address_id: string
  expected_primary_address: string
  replacement_primary_address: string
}

export interface ClosedManagementAddress {
  address_id: IntegerWireId
  role: 'PRIMARY' | 'BACKUP'
  address: string
  opened_at_ns: string | null
  closed_at_ns: string
}

export interface SwitchManagementAddressHistory {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  device_id: IntegerWireId
  items: ClosedManagementAddress[]
  next_cursor: IntegerWireId | null
}

export function getSwitchManagementAddressHistory(siteId: string, launchId: string, deviceId: string,
  beforeAddressId: string | null, signal: AbortSignal): Promise<SwitchManagementAddressHistory> {
  const params = new URLSearchParams({ site_id: siteId, requested_launch_id: launchId })
  if (beforeAddressId !== null) params.set('before_address_id', beforeAddressId)
  return apiRequest(
    `/api/v2/integer/catalog/devices/${encodeURIComponent(deviceId)}/management-address-history?${params}`,
    { signal, coalesce: false },
  )
}

export interface DevicePrimaryAddressReceipt {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  device_id: IntegerWireId
  old_address_id: IntegerWireId
  address_id: IntegerWireId
  primary_address: string
}

export function changeDevicePrimaryAddress(siteId: string, launchId: string, deviceId: string, payload: DevicePrimaryAddressChange) {
  const params = new URLSearchParams({ site_id: siteId, requested_launch_id: launchId })
  return apiRequest<DevicePrimaryAddressReceipt>(
    `/api/v2/integer/catalog/devices/${encodeURIComponent(deviceId)}/change-primary-address?${params}`,
    { method: 'POST', body: JSON.stringify(payload), coalesce: false },
  )
}

export interface DeviceBackupAddressChange {
  expected_backup_address_id: string
  expected_backup_address: string
  replacement_backup_address: string
}

export type DeviceBackupAddressReceipt = Omit<DevicePrimaryAddressReceipt, 'primary_address'> & { backup_address: string }

export function changeDeviceBackupAddress(siteId: string, launchId: string, deviceId: string, payload: DeviceBackupAddressChange) {
  const params = new URLSearchParams({ site_id: siteId, requested_launch_id: launchId })
  return apiRequest<DeviceBackupAddressReceipt>(
    '/api/v2/integer/catalog/devices/' + encodeURIComponent(deviceId) + '/change-backup-address?' + params,
    { method: 'POST', body: JSON.stringify(payload), coalesce: false },
  )
}

export interface DeviceManagementAddressRoles {
  site_id: IntegerWireId
  launch_id: string
  device_id: IntegerWireId
  role_revision: string | null
  primary_address_id: IntegerWireId
  primary_address: string
  backup_address_id: IntegerWireId
  backup_address: string
}

export interface DeviceManagementAddressRoleSwap {
  expected_role_revision: string | null
  expected_primary_address_id: string
  expected_primary_address: string
  expected_backup_address_id: string
  expected_backup_address: string
}

export function getDeviceManagementAddressRoles(siteId: string, launchId: string, deviceId: string, signal: AbortSignal) {
  const params = new URLSearchParams({ site_id: siteId, requested_launch_id: launchId })
  return apiRequest<DeviceManagementAddressRoles>(
    '/api/v2/integer/catalog/devices/' + encodeURIComponent(deviceId) + '/management-address-roles?' + params,
    { signal, coalesce: false },
  )
}

export function swapDeviceManagementAddressRoles(siteId: string, launchId: string, deviceId: string, payload: DeviceManagementAddressRoleSwap) {
  const params = new URLSearchParams({ site_id: siteId, requested_launch_id: launchId })
  return apiRequest<DeviceManagementAddressRoles>(
    '/api/v2/integer/catalog/devices/' + encodeURIComponent(deviceId) + '/swap-management-address-roles?' + params,
    { method: 'POST', body: JSON.stringify(payload), coalesce: false },
  )
}

export interface DeviceImportRow {line:number;name:string;kind:string;primary_address:string|null;backup_address:string|null}
export interface DeviceImportError {line:number;message:string;field?:'name'|'kind'|'primary_address'|'backup_address'}
export interface DeviceImportPreviewRow extends DeviceImportRow { action:'CREATE'|'UPDATE'|'UNCHANGED'; match_strategy:string; match_basis:string; device_id:IntegerWireId|null }
export interface DeviceImportPreview {site_id:IntegerWireId;launch_id:string;rows:DeviceImportPreviewRow[];errors:DeviceImportError[];preview_digest:string|null}
export function readDeviceImportWorkbook(siteId:string,launchId:string,file:File,sheetName?:string) {
  const params=new URLSearchParams({site_id:siteId,requested_launch_id:launchId,filename:file.name})
  if(sheetName!==undefined)params.set('sheet_name',sheetName)
  const contentType=file.name.toLowerCase().endsWith('.csv')?'text/csv':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
  return apiRequest<{site_id:IntegerWireId;launch_id:string;sheets:string[];sheet_name:string|null;text:string|null;source_columns?:string[]|null}>(`/api/v2/integer/catalog/devices/batch-create/workbook?${params}`,{
    method:'POST',headers:{'Content-Type':contentType},body:file,coalesce:false,
  })
}
export function previewDeviceBatchImport(siteId:string,launchId:string,text:string,destination:DeviceBatchDestination|null,matchStrategy='SITE_PRIMARY_IP',writeMode='CREATE_ONLY') {
  const params=new URLSearchParams({site_id:siteId,requested_launch_id:launchId})
  return apiRequest<DeviceImportPreview>(`/api/v2/integer/catalog/devices/batch-create/preview?${params}`,{method:'POST',body:JSON.stringify({text,destination,match_strategy:matchStrategy,write_mode:writeMode}),coalesce:false})
}
export function createDeviceBatchImport(siteId:string,launchId:string,text:string,destination:DeviceBatchDestination|null,previewDigest:string,matchStrategy='SITE_PRIMARY_IP',writeMode='CREATE_ONLY') {
  const params=new URLSearchParams({site_id:siteId,requested_launch_id:launchId})
  return apiRequest<{site_id:IntegerWireId;launch_id:string;rows:(DeviceImportPreviewRow&{device_id:IntegerWireId})[]}>(`/api/v2/integer/catalog/devices/batch-create?${params}`,{method:'POST',body:JSON.stringify({text,destination,preview_digest:previewDigest,match_strategy:matchStrategy,write_mode:writeMode}),coalesce:false})
}
export function startDeviceBatchImportReceiptExport(siteId:string,launchId:string,destinationLabel:string,rows:(DeviceImportRow&{device_id:string})[]) {
  return apiRequest<{id:string}>(
    '/api/v2/integer/catalog/device-batch-import/receipt/exports',
    {method:'POST',body:JSON.stringify({site_id:siteId,requested_launch_id:launchId,destination_label:destinationLabel,rows}),coalesce:false},
  )
}

export function addRegisteredDevicePort(siteId:string,launchId:string,deviceId:string,deviceName:string,deviceKind:string,expectedOrgId:string|null,portName:string){
  const params=new URLSearchParams({site_id:siteId,requested_launch_id:launchId})
  return apiRequest<{site_id:IntegerWireId;launch_id:string;device_id:IntegerWireId;port_id:IntegerWireId;name:string}>(
    `/api/v2/integer/catalog/devices/${encodeURIComponent(deviceId)}/ports?${params}`,{method:'POST',body:JSON.stringify({device_name:deviceName,device_kind:deviceKind,expected_org_id:expectedOrgId,port_name:portName}),coalesce:false},
  )
}

interface FitApControllerSelection {
  ap_name: string
  ap_org_id: string | null
  ac_id: string
  ac_name: string
  ac_org_id: string | null
  ac_primary_address: string | null
  ac_backup_address: string | null
}

export function saveFitApController(
  siteId: string, launchId: string, apId: string, selection: FitApControllerSelection,
  expected: { id: string; assignmentPeriod: string } | null,
) {
  const params=new URLSearchParams({site_id:siteId,requested_launch_id:launchId})
  return apiRequest<{site_id:IntegerWireId;launch_id:string;device_id:IntegerWireId;ac_id:IntegerWireId;controller_name:string}>(
    `/api/v2/integer/catalog/devices/${encodeURIComponent(apId)}/fit-ap-controller?${params}`, {
      method: expected === null ? 'POST' : 'PUT',
      body: JSON.stringify(expected === null ? selection : {
        ...selection, expected_ac_id: expected.id, expected_assignment_period: expected.assignmentPeriod,
      }),
      coalesce: false,
    },
  )
}

export interface FitApMacPeriodScope {
  siteId: string
  launchId: string
  fitApId: string
  acId: string
  assignmentPeriod: string
}

export interface FitApMacPeriod {
  period_id: IntegerWireId
  vendor: string
  mac: string
  effective_from_ns: string
  effective_until_ns: string | null
  evidence_reference: string
  close_evidence_reference: string | null
}

export function requestFitApMacPeriod(
  scope: FitApMacPeriodScope,
  change?: { mac: string; vendor: string; evidence_reference: string } | { period_id: string; evidence_reference: string },
) {
  const params = new URLSearchParams({
    site_id: scope.siteId, requested_launch_id: scope.launchId, ac_id: scope.acId, assignment_period: scope.assignmentPeriod,
  })
  return apiRequest<{ site_id: IntegerWireId; launch_id: string; fit_ap_id: IntegerWireId; ac_id: IntegerWireId;
    assignment_period: string; period: FitApMacPeriod | null }>(
    `/api/v2/integer/catalog/devices/${encodeURIComponent(scope.fitApId)}/fit-ap-mac-period?${params}`,
    change === undefined ? { coalesce: false } : {
      method: 'period_id' in change ? 'PUT' : 'POST', body: JSON.stringify(change), coalesce: false,
    },
  )
}

export function addRegisteredDevicePorts(siteId:string,launchId:string,deviceId:string,deviceName:string,deviceKind:string,expectedOrgId:string|null,portNames:string[]){
  const params=new URLSearchParams({site_id:siteId,requested_launch_id:launchId})
  return apiRequest<{site_id:IntegerWireId;launch_id:string;device_id:IntegerWireId;ports:{port_id:IntegerWireId;name:string}[]}>(
    `/api/v2/integer/catalog/devices/${encodeURIComponent(deviceId)}/ports/batch?${params}`,{method:'POST',body:JSON.stringify({device_name:deviceName,device_kind:deviceKind,expected_org_id:expectedOrgId,port_names:portNames}),coalesce:false},
  )
}
