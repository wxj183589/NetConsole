export type StaticCatalogImportStatus = 'imported' | 'exists' | 'failed' | 'unconfirmed'

export function runStaticCatalogImport(options: {
  owned: {
    importSiteId?: string
    importStaticSnapshot?: () => Promise<StaticCatalogImportStatus>
  }
  isCurrent(): boolean
  confirm(siteId: string): Promise<boolean>
}): Promise<StaticCatalogImportStatus | 'unavailable' | 'cancelled'>
