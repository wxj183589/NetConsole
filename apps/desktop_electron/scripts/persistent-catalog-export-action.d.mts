import type { OwnedPersistentCatalog, StaticExportResult } from './persistent-catalog-launch.mjs'

export function runStaticCatalogExport(options: {
  owned: OwnedPersistentCatalog
  isCurrent: () => boolean
  choose: (suggested: string) => Promise<{ canceled: boolean; filePath?: string }>
}): Promise<StaticExportResult | 'unavailable' | 'cancelled' | 'outside'>
