/** Only the main-owned native confirmation can invoke the preapproved action. */
export async function runStaticCatalogImport({ owned, isCurrent, confirm }) {
  const { importSiteId, importStaticSnapshot } = owned
  if (!importSiteId || !importStaticSnapshot || !isCurrent()) return 'unavailable'
  if (!await confirm(importSiteId)) return 'cancelled'
  if (!isCurrent()) return 'unavailable'
  return importStaticSnapshot()
}
