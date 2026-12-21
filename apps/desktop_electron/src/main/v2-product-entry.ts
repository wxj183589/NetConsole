import {
  startSelectedPersistentCatalog,
  type ApprovedCatalogSource,
} from './persistent-catalog-entry'

// shortcut: product is source-run and catalog-only; upgrade when the four-store V2 backend has a packaged entry.
export function startSelectedV2Product(loadApproved?: ApprovedCatalogSource): Promise<void> {
  return startSelectedPersistentCatalog(loadApproved, 'product')
}
