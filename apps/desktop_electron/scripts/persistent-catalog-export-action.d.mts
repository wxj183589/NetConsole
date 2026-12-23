import type { OwnedPersistentCatalog, StaticExportResult } from './persistent-catalog-launch.mjs'

export function runStaticCatalogExport(options: {
  owned: OwnedPersistentCatalog
  isCurrent: () => boolean
  choose: (suggested: string) => Promise<{ canceled: boolean; filePath?: string }>
}): Promise<StaticExportResult | 'unavailable' | 'cancelled' | 'outside'>

export function runSelectedStaticExport(options: {
  owned: OwnedPersistentCatalog
  isCurrent: () => boolean
  choose: (suggested: string) => Promise<{canceled: boolean; filePath?: string}>
  confirm: (path: string) => Promise<boolean>
}): Promise<StaticExportResult | 'unavailable' | 'cancelled' | 'outside'>
