import type { OwnedPersistentCatalog } from './persistent-catalog-launch.mjs'
export type StaticCatalogImportStatus = 'imported' | 'exists' | 'failed' | 'unconfirmed'
export interface StaticCatalogImportPreview {
  readonly site_id: string
  readonly display_name: string
  readonly filename: string
  readonly snapshot_schema: 3 | 4 | 5 | 6 | 7 | 8 | 9 | 12 | 13 | 14 | 15 | 16 | 17 | 18 | 19 | 20 | 21 | 22 | 23 | 24 | 25 | 29
  readonly snapshot_sha256: string
  readonly has_syslog_settings: boolean
  readonly organizations: number
  readonly devices: number
  readonly management_addresses: number
  readonly ports: number
  readonly fit_ap_ac: number
  readonly fit_ap_assignment_periods?: number
  readonly rail_segments: number
  readonly fit_ap_segments: number
  readonly fit_ap_segment_assignment_periods?: number
  readonly management_address_periods?: number
  readonly fit_ap_point_metadata?: number
  readonly fit_ap_station_overrides?: number
  readonly fit_ap_point_directions?: number
  readonly base_snapshot_schema?: number
  readonly vehicle_operating_stations?: number
  readonly vehicle_operating_segments?: number
  readonly device_organization_periods?: number
  readonly fit_ap_controller_transitions?: number
  readonly fit_ap_mac_periods?: number
  readonly unattended_plan_dedicated_targets?: number
  readonly unattended_plan_radio_targets?: number
  readonly vehicles: number
  readonly device_metadata?: number
  readonly organization_retirements?: number
  readonly unattended_plan_options?: number
  readonly unattended_plan_targets?: number
  readonly unattended_plan_ac_targets?: number
  readonly unattended_plan_switch_targets?: number
  readonly device_engineering_attributes?: number
  readonly device_replacements?: number
  readonly vehicle_device_address_assignments?: number
}
export function validateStaticImportPreview(value: unknown, siteId: string): StaticCatalogImportPreview
export function runStaticCatalogImport(options: {
  owned: {
    importSiteId?: string
    importPreview?: StaticCatalogImportPreview
    importStaticSnapshot?: () => Promise<StaticCatalogImportStatus>
  }
  isCurrent(): boolean
  confirm(preview: StaticCatalogImportPreview): Promise<boolean>
}): Promise<StaticCatalogImportStatus | 'unavailable' | 'cancelled'>

export function runSelectedStaticImport(options: {
  owned: OwnedPersistentCatalog
  isCurrent: () => boolean
  choose: () => Promise<{canceled: boolean; filePaths?: string[]}>
  confirm: (preview: StaticCatalogImportPreview) => Promise<boolean>
}): Promise<StaticCatalogImportStatus | 'unavailable' | 'cancelled'>
