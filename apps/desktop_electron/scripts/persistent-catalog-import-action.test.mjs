import assert from 'node:assert/strict'
import { test } from 'node:test'
import { runStaticCatalogImport } from './persistent-catalog-import-action.mjs'

test('native confirmation receives only approved canonical site; cancel and stale cannot write', async () => {
  const seen = []
  const owned = { importSiteId: '9007199254740993', importStaticSnapshot: async (...args) => {
    seen.push(args)
    return 'imported'
  } }
  let current = true
  assert.equal(await runStaticCatalogImport({
    owned, isCurrent: () => current, confirm: async () => false,
  }), 'cancelled')
  assert.equal(await runStaticCatalogImport({
    owned, isCurrent: () => current, confirm: async () => { current = false; return true },
  }), 'unavailable')
  assert.deepEqual(seen, [])
  current = true
  assert.equal(await runStaticCatalogImport({
    owned, isCurrent: () => current, confirm: async site => site === '9007199254740993',
  }), 'imported')
  assert.deepEqual(seen, [[]])
})
