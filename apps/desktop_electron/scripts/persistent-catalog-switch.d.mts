import type { OwnedPersistentCatalog } from './persistent-catalog-launch.mjs'
export function runCatalogSiteWindows(options: {
  launch: (siteId?: string) => Promise<OwnedPersistentCatalog>
  present: (owned: OwnedPersistentCatalog) => Promise<string | undefined>
  isStopping: () => boolean
}): Promise<void>
