import { app } from 'electron'
import { dispatchCatalogDesktopEntry } from '../../scripts/persistent-catalog-launch.mjs'

dispatchCatalogDesktopEntry<void>(process.argv.slice(1), app.isPackaged, {
  legacy: () => { require('./index') },
  product: () => {
    void import('./v2-product-entry')
      .then(({ startSelectedV2Product }) => startSelectedV2Product())
      .catch(() => app.exit(78))
  },
  catalog: () => {
    void import('./persistent-catalog-entry')
      .then(({ startSelectedPersistentCatalog }) => startSelectedPersistentCatalog())
      .catch(() => app.exit(78))
  },
  blocked: () => app.exit(78),
})
