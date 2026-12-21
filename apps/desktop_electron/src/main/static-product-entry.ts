import { app } from 'electron'
import { dispatchStaticProductEntry } from '../../scripts/static-product-entry.mjs'

dispatchStaticProductEntry<void>({
  argv: process.argv.slice(1),
  packaged: app.isPackaged,
  platform: process.platform,
  catalog: () => {
    void import('./persistent-catalog-entry')
      .then(({ startSelectedPersistentCatalog }) => startSelectedPersistentCatalog())
      .catch(() => app.exit(78))
  },
  blocked: (reason) => {
    process.stderr.write(`NETCONSOLE_V2_STATIC_UNAVAILABLE ${reason}\n`)
    app.exit(78)
  },
})
