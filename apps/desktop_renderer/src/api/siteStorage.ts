import { apiRequest } from './client'

export interface SiteRecord {
  site_id: string
  display_name: string
  line_name?: string | null
  project_type?: string | null
  path?: string
  registry_revision?: string
  created_at: string
  updated_at: string
  remark: string
  active: boolean
  size_bytes: number
  site_kind: 'formal' | 'demo' | 'legacy'
  classification: string
  managed_demo: boolean
  demo_seed_version: string
  migration_status: string
  data_integrity: 'ok' | 'unknown' | 'failed'
  recommended_action: string
  audited_at: string
}

export interface SiteSSHRelay {
  site_id: string
  enabled: boolean
  host: string
  port: number
  username: string
  credential_ref: string
  revision: string
  password_configured: boolean
  complete: boolean
  runtime_status?: string
  runtime_message?: string
  host_key_status?: string
  host_key_fingerprint_sha256?: string
  host_key_updated_at?: string
}

export interface SiteAuditSummary {
  display_name: string
  site_id: string
  total_size: number
  file_count: number
  directory_count: number
  is_current: boolean
  is_registered: boolean
  is_referenced_by_bootstrap: boolean
  is_demo: boolean
  managed_demo: boolean
  demo_seed_version: string
  migration_status: string
  raw_log_count: number
  parsed_database_count: number
  report_count: number
  artifact_count: number
  task_count: number
  online_mr_session_count: number
  mesh_source_count: number
  unique_business_data: boolean
  duplicate_candidates: string[]
  referenced_records: string[]
  classification: string
  recommended_action: string
  can_delete: boolean
  safe_to_replace: boolean
}

export interface SiteCleanupPlan {
  cleanup_token: string
  site_id: string
  classification: string
  blocking_reasons: string[]
  recoverable: boolean
  can_delete: boolean
}

export interface SiteRetentionCandidate {
  candidate_id: string
  category: 'current_database' | 'expired_raw' | 'history_backup' | 'outdated_database' | 'task_history' | string
  relative_path: string
  display_name: string
  size_bytes: number
  estimated_release_bytes: number
  age_days: number
  status: string
  recommended_action: 'keep' | 'archive' | 'delete' | 'purge' | string
  safe: boolean
  reason: string
  details: Record<string, unknown>
}

export interface SiteRetentionReport {
  scan_token: string
  site_id: string
  display_name: string
  generated_at: string
  policy: {
    backup_archive_days: number
    backup_delete_days: number
    online_mr_raw_archive_days: number
    task_event_retention_days: number
    task_retention_status: 'USER_POLICY_REQUIRED' | string
    typed_task_retention_apply_enabled: boolean
    typed_task_retention_proposal: {
      progress_event_days: number
      ordinary_event_days: number
      terminal_metadata_days: number
      terminal_snapshot_days: number
      terminal_result_days: number
    }
    rollback_keep_count: number
  }
  summary: {
    total_bytes: number
    current_database_bytes: number
    raw_bytes: number
    parsed_bytes: number
    backup_bytes: number
    other_bytes: number
    safe_cleanup_bytes: number
    compressible_bytes: number
    actionable_count: number
  }
  candidates: SiteRetentionCandidate[]
}

export interface DataRootSnapshot {
  data_root: string
  default_data_root: string
  site_count: number
  active_site_id: string
  storage_mode: 'persistent' | 'isolated_test'
  data_root_kind: 'persistent' | 'temporary'
  persistent: boolean
  disk?: {
    drive_root: string
    drive_type: string
    drive_type_code?: number | null
    is_system_drive: boolean
    total_bytes?: number | null
    free_bytes?: number | null
    warnings: string[]
  }
  recommended_data_root?: string
}

export interface SiteTaskResponse { task_id: string; task_type: string }
export interface SiteTrashResponse { site_id: string; display_name: string; trash_path: string; recoverable: boolean }

export type SitePackageType = 'full_migration' | 'sanitized_share' | 'field_collection' | 'collection_return' | 'lightweight'
export type SiteConflictChoice = 'local' | 'returned' | 'manual'

export interface SitePackageConflict {
  conflict_id: string
  entity_type: string
  entity_id: string
  field: string
  base_value: unknown
  local_value: unknown
  returned_value: unknown
  resolvable?: boolean
}

export interface SiteReturnLldpCounts {
  already_present: number
  skipped: number
  existing_raw_unverified?: number
  reason?: 'ambiguous_batch' | 'existing_history' | 'existing_ap' | 'outside_supported_scope_or_evidence' | 'unverified_return' | 'raw_only'
}

export interface SiteReturnImportReceipt {
  result?: {
    lldp_history?: SiteReturnLldpCounts & { imported: number }
    idempotent_replay?: boolean
    deletion_requests_ignored?: number
  }
}

export function getSiteReturnImportReceipt(taskId: string): Promise<SiteReturnImportReceipt> {
  return apiRequest(`/api/tasks/${encodeURIComponent(taskId)}`)
}

export interface SitePackageInspection {
  ap_design_engineering?: { schema_version: number; counts: Record<string, number> }
  engineering_conflict_reason?: string
  engineering_merge?: {
    inserts: number; updates: number; conflicts: string[]; unmatched_ap_refs: string[]; preview_token: string; new_files?: number
    device_conflict_counts?: Partial<Record<'DEVICE_LOCAL_ID_COLLISION' | 'DEVICE_STABLE_UUID_CONTENT_CONFLICT' | 'DEVICE_STABLE_UUID_DIFFERENT_LOCAL_ID', number>>
    publications: { project_id: string; before_version: string; after_version: string; points: {
      point_id: string; code?: string; kind: string; fields: Record<string, [unknown, unknown]>
    }[] }[]
  }
  site_id: string
  target_site_id?: string
  site_uuid: string
  site_name: string
  package_type: SitePackageType
  package_profile?: string
  package_id: string
  base_revision: number
  local_revision?: number
  file_count: number
  site_identity_match?: boolean
  new_files?: number
  duplicate_files?: number
  new_tasks?: number
  updated_tasks?: number
  new_records?: number
  updated_records?: number
  duplicate_records?: number
  unsupported_records?: number
  lldp_history?: SiteReturnLldpCounts & { admitted: number }
  deletion_requests?: number
  conflict_count: number
  conflicts: SitePackageConflict[]
  invalid_count: number
  estimated_additional_bytes: number
  create_snapshot?: boolean
  can_import: boolean
  structured_recovery_pending?: boolean
  app_version?: string
  included_domains?: string[]
  portable_files?: { kind: 'drawing' | 'trackside_workbook' | 'terminal_display'; status: 'included' | 'missing' | 'external'; file_name?: string; row_count?: number }[]
  trackside_snapshot?: { snapshot_id: string; business_revision: string; generated_at: string; content_sha256: string; source_site_id: string }
  contains_credentials: boolean
  credentials_encrypted: boolean
  encrypted: boolean
  credential_reentry_count: number
  table_preferences?: Record<string, unknown>
}

// All four values are independently supplied by the operator, not derived
// from the package being checked.
export interface SiteCollectionReturnAuthority {
  package_sha256: string
  site_uuid: string
  baseline_id: string
  source_package_id: string
}

export interface SiteConflictResolution {
  conflict_id: string
  choice: SiteConflictChoice
  manual_value?: unknown
}

// These are operation capability labels, not session credentials.  The
// backend still requires the authenticated local Desktop session and the
// explicit Production-write process flag before accepting them.
export const SITE_OPERATION_AUTHORIZATION = {
  create: 'SITE_CREATE_AUTHORIZED',
  update: 'SITE_UPDATE_AUTHORIZED',
  activate: 'SITE_ACTIVATE_AUTHORIZED',
  trash: 'SITE_TRASH_AUTHORIZED',
  retentionApply: 'SITE_RETENTION_APPLY_AUTHORIZED',
  cleanupApply: 'SITE_CLEANUP_APPLY_AUTHORIZED',
  cleanupRestore: 'SITE_CLEANUP_RESTORE_AUTHORIZED',
  import: 'SITE_IMPORT_AUTHORIZED',
  migrate: 'SITE_MIGRATE_AUTHORIZED',
  dataRootMigration: 'DATA_ROOT_HTTP_MIGRATION_AUTHORIZED',
} as const

export const listSites = () => apiRequest<SiteRecord[]>('/api/v1/sites')
export const getActiveSite = (signal?: AbortSignal) => apiRequest<SiteRecord>('/api/v1/sites/active', signal ? { signal } : undefined)
export const getActiveSiteRuntimeContext = () => apiRequest<{
  active_site_id: string
  registry_revision: string
  sites: Array<{ site_id: string; display_name: string; active: boolean }>
}>('/api/v1/sites/runtime-context')
export const getActiveSiteRuntimeDatabaseStatus = () => apiRequest<{
  site_id: string
  status: 'normal' | 'abnormal' | 'query_failed'
  message: string
  path?: string
  size_bytes?: number
  modified_at?: string
}>('/api/v1/sites/runtime-context/database')
export const getDataRoot = () => apiRequest<DataRootSnapshot>('/api/v1/storage/data-root')
export const updateSite = (siteId: string, payload: { display_name: string; line_name: string | null; project_type: string | null }, authorizationToken = SITE_OPERATION_AUTHORIZATION.update) => apiRequest<SiteRecord>(`/api/v1/sites/${encodeURIComponent(siteId)}`, { method: 'PATCH', body: JSON.stringify({ ...payload, authorization_token: authorizationToken }) })
export const getSiteSSHRelay = (siteId: string) => apiRequest<SiteSSHRelay>(`/api/v1/sites/${encodeURIComponent(siteId)}/ssh-relay`)
export const updateSiteSSHRelay = (siteId: string, payload: { enabled: boolean; host: string; port: number; username: string; password?: string }) => apiRequest<SiteSSHRelay>(`/api/v1/sites/${encodeURIComponent(siteId)}/ssh-relay`, { method: 'PUT', body: JSON.stringify(payload) })
export const testSiteSSHRelay = (siteId: string) => apiRequest<{ success: boolean; site_id: string; host: string; port: number; connection_mode: string; duration_ms: number; message: string; host_key_status?: string; host_key_fingerprint_sha256?: string }>(`/api/v1/sites/${encodeURIComponent(siteId)}/ssh-relay/test`, { method: 'POST' })
export const refreshSiteSSHRelayHostKey = (siteId: string) => apiRequest<{ message: string; host_key_status?: string; host_key_fingerprint_sha256?: string }>(`/api/v1/sites/${encodeURIComponent(siteId)}/ssh-relay/host-key/refresh`, { method: 'POST' })
export const deleteSiteSSHRelayHostKey = (siteId: string) => apiRequest<{ message: string; host_key_status?: string; host_key_fingerprint_sha256?: string }>(`/api/v1/sites/${encodeURIComponent(siteId)}/ssh-relay/host-key`, { method: 'DELETE' })
export const trashSite = (siteId: string, confirmDisplayName: string, authorizationToken = SITE_OPERATION_AUTHORIZATION.trash) => apiRequest<SiteTrashResponse>(`/api/v1/sites/${encodeURIComponent(siteId)}/trash`, { method: 'POST', body: JSON.stringify({ confirm_display_name: confirmDisplayName, authorization_token: authorizationToken }) })
export const createSite = (payload: { site_id: string; display_name: string; remark?: string; activate?: boolean }, authorizationToken = SITE_OPERATION_AUTHORIZATION.create) => apiRequest<SiteRecord>('/api/v1/sites', { method: 'POST', body: JSON.stringify({ ...payload, authorization_token: authorizationToken }) })
export const preflightSiteActivation = (siteId: string) => apiRequest<{ ready: boolean; target_site_id: string; previous_site_id: string; registry_revision?: string }>(`/api/v1/sites/${encodeURIComponent(siteId)}/activate/preflight`, { method: 'POST' })
export interface SiteActivationResult {
  site_id: string
  site_name?: string
  display_name?: string
  revision?: string
  restart_required: boolean
  site_root?: string
  registry_revision?: string
  switch_revision?: string
  runtime_revision?: string
}

export const activateSite = (siteId: string, authorizationToken = SITE_OPERATION_AUTHORIZATION.activate) => apiRequest<SiteActivationResult>(`/api/v1/sites/${encodeURIComponent(siteId)}/activate`, { method: 'POST', body: JSON.stringify({ confirmed: true, authorization_token: authorizationToken }) })
export const inspectSitePackage = (packagePath: string, targetSiteId = '', returnAuthority?: SiteCollectionReturnAuthority, signal?: AbortSignal) =>
  apiRequest<SitePackageInspection>('/api/v1/sites/import/inspect', {
    method: 'POST',
    ...(signal ? { signal } : {}),
    body: JSON.stringify({ package_path: packagePath, target_site_id: targetSiteId, ...(returnAuthority ? { return_authority: returnAuthority } : {}) }),
  })
export const exportSite = (siteId: string, destinationPath: string, packageType: SitePackageType = 'full_migration', tablePreferences: Record<string, unknown> = {}) => apiRequest<SiteTaskResponse>(`/api/v1/sites/${encodeURIComponent(siteId)}/export`, { method: 'POST', body: JSON.stringify({ destination_path: destinationPath, package_type: packageType, table_preferences: tablePreferences }) })
export const exportLightweightBundle = (siteIds: string[], destinationPath: string, tablePreferences: Record<string, unknown>) => apiRequest<SiteTaskResponse>('/api/v1/sites/export-lightweight-bundle/v2', {
  method: 'POST',
  body: JSON.stringify({ site_ids: siteIds, destination_path: destinationPath, table_preferences: tablePreferences }),
})
export const importSite = (payload: { package_path: string; site_id?: string; display_name?: string; replace_site_id?: string; engineering_preview_token?: string; raw_only?: boolean; conflict_resolutions?: SiteConflictResolution[]; return_authority?: SiteCollectionReturnAuthority }, authorizationToken = SITE_OPERATION_AUTHORIZATION.import) => apiRequest<SiteTaskResponse>('/api/v1/sites/import', { method: 'POST', body: JSON.stringify({ ...payload, authorization_token: authorizationToken }) })
export const validateDataRoot = (path: string) => apiRequest<{ valid: boolean; path: string; free_bytes: number; disk?: DataRootSnapshot['disk']; recommended_data_root?: string }>('/api/v1/storage/data-root/validate', { method: 'POST', body: JSON.stringify({ path }) })
export const migrateDataRoot = (path: string, authorizationToken = SITE_OPERATION_AUTHORIZATION.dataRootMigration) => apiRequest<SiteTaskResponse>('/api/v1/storage/data-root/migrate', { method: 'POST', body: JSON.stringify({ path, authorization_token: authorizationToken }) })
export const migrateSite = (siteId: string, destinationRoot: string, authorizationToken = SITE_OPERATION_AUTHORIZATION.migrate) => apiRequest<SiteTaskResponse>(`/api/v1/sites/${encodeURIComponent(siteId)}/migrate`, { method: 'POST', body: JSON.stringify({ destination_root: destinationRoot, authorization_token: authorizationToken }) })
export const auditSite = (siteId: string) => apiRequest<SiteTaskResponse>(`/api/v1/sites/${encodeURIComponent(siteId)}/audit`, { method: 'POST' })
export const getLatestSiteAudit = (siteId: string) => apiRequest<SiteAuditSummary>(`/api/v1/sites/${encodeURIComponent(siteId)}/audit/latest`)
export const scanSiteRetention = (siteId: string) => apiRequest<SiteTaskResponse>(`/api/v1/sites/${encodeURIComponent(siteId)}/retention/scan`, { method: 'POST' })
export const getLatestSiteRetention = (siteId: string) => apiRequest<SiteRetentionReport>(`/api/v1/sites/${encodeURIComponent(siteId)}/retention/latest`)
export const applySiteRetention = (siteId: string, scanToken: string, candidateIds: string[], authorizationToken = SITE_OPERATION_AUTHORIZATION.retentionApply) => apiRequest<SiteTaskResponse>(`/api/v1/sites/${encodeURIComponent(siteId)}/retention/apply`, { method: 'POST', body: JSON.stringify({ scan_token: scanToken, candidate_ids: candidateIds, confirmed: true, authorization_token: authorizationToken }) })
export const prepareSiteCleanup = (siteId: string) => apiRequest<SiteCleanupPlan>(`/api/v1/sites/${encodeURIComponent(siteId)}/cleanup/prepare`, { method: 'POST' })
export const applySiteCleanup = (siteId: string, cleanupToken: string, authorizationToken = SITE_OPERATION_AUTHORIZATION.cleanupApply) => apiRequest<SiteTaskResponse>(`/api/v1/sites/${encodeURIComponent(siteId)}/cleanup/apply`, { method: 'POST', body: JSON.stringify({ cleanup_token: cleanupToken, confirmed: true, authorization_token: authorizationToken }) })
export const restoreSiteCleanup = (cleanupToken: string, authorizationToken = SITE_OPERATION_AUTHORIZATION.cleanupRestore) => apiRequest<SiteTaskResponse>(`/api/v1/sites/recycle/${encodeURIComponent(cleanupToken)}/restore`, { method: 'POST', body: JSON.stringify({ confirmed: true, authorization_token: authorizationToken }) })
export const rebuildDemoSite = (allowUserData = false, authorizationToken = SITE_OPERATION_AUTHORIZATION.cleanupApply) => apiRequest<SiteTaskResponse>('/api/v1/sites/demo/rebuild', { method: 'POST', body: JSON.stringify({ confirmed: true, allow_user_data: allowUserData, authorization_token: authorizationToken }) })
