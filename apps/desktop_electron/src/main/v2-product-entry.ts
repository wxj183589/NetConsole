import {
  startSelectedPersistentCatalog,
  type ApprovedCatalogSource,
} from './persistent-catalog-entry'

// Product startup keeps the fixed operator authority; packaged builds select their package-owned Backend.
export function startSelectedV2Product(loadApproved?: ApprovedCatalogSource): Promise<void> {
  return startSelectedPersistentCatalog(loadApproved, 'product')
}
