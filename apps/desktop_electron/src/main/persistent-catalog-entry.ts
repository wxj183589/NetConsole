import { app } from 'electron'
import { launchApprovedCatalog, type ApprovedCatalogActivation, type OwnedPersistentCatalog } from '../../scripts/persistent-catalog-launch.mjs'

/** Only an independently verified, operator-owned control record may implement
 *  this source. No CLI, renderer, environment, or same-root discovery. */
export type ApprovedCatalogSource = () => Promise<ApprovedCatalogActivation | undefined>

const noApprovedSource: ApprovedCatalogSource = async () => undefined

export async function startSelectedPersistentCatalog(
  loadApproved: ApprovedCatalogSource = noApprovedSource,
  presentReadOnly: (session: OwnedPersistentCatalog) => Promise<void> = noApprovedPresentation,
): Promise<void> {
  let owned: OwnedPersistentCatalog | undefined
  try {
    const approved = await loadApproved()
    if (!approved) throw new Error('Catalog activation unavailable')
    owned = await launchApprovedCatalog(approved)
    await presentReadOnly(owned)
    await owned.close()
    app.exit(0)
  } catch {
    if (owned) await owned.close().catch(() => undefined)
    process.stderr.write('NETCONSOLE_PERSISTENT_CATALOG_UNAVAILABLE\n')
    app.exit(78)
  }
}

async function noApprovedPresentation(): Promise<void> {
  throw new Error('Catalog presentation unavailable')
}
