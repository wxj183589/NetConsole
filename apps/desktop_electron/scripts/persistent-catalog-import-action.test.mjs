import assert from 'node:assert/strict'
import { test } from 'node:test'
import { normalizeStaticImportResult, runStaticCatalogImport, validateStaticImportPreview } from './persistent-catalog-import-action.mjs'

const summary = {
  site_id: '9007199254740993', display_name: '合成新线路', filename: 'NetConsole V2.json', snapshot_schema: 4,
  snapshot_sha256: 'a'.repeat(64), has_syslog_settings: true, organizations: 38, devices: 800,
  management_addresses: 200, ports: 1076, fit_ap_ac: 683, rail_segments: 7, fit_ap_segments: 14, vehicles: 20,
}

test('native confirmation receives exact verified preview; cancel and stale cannot write', async () => {
  const seen = []
  const owned = { importSiteId: summary.site_id, importPreview: summary, importStaticSnapshot: async (...args) => {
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
    owned, isCurrent: () => current, confirm: async preview => {
      assert.deepEqual(preview, summary)
      assert.ok(Object.isFrozen(preview))
      return true
    },
  }), 'imported')
  assert.deepEqual(seen, [[]])
})

test('absent, mismatched, injected or altered summaries never offer an import operation', async () => {
  for (const bad of [undefined, {...summary, site_id:'2'}, {...summary, filename:'../Static.json'},
    {...summary, snapshot_sha256:'wrong'}, {...summary, devices:50001}, {...summary, path:'private'},
    {...summary, display_name:'unsafe\u202Ename'}, {...summary, snapshot_schema:3}]) {
    assert.throws(() => validateStaticImportPreview(bad, summary.site_id), /Invalid/)
    assert.equal(await runStaticCatalogImport({
      owned: {importSiteId:summary.site_id, importPreview:bad, importStaticSnapshot:async () => assert.fail('unsafe import')},
      isCurrent: () => true, confirm: async () => assert.fail('unverified confirmation'),
    }), 'unavailable')
  }
})

test('transport failure after an approved action is unconfirmed, not an invitation to retry', async () => {
  assert.equal(await runStaticCatalogImport({
    owned: {importSiteId:summary.site_id, importPreview:summary, importStaticSnapshot:async () => {throw new Error('lost response')}},
    isCurrent: () => true, confirm: async () => true,
  }), 'unconfirmed')
})

test('does not promote an untyped child result into a successful import', async () => {
  assert.equal(normalizeStaticImportResult('imported'), 'imported')
  assert.equal(normalizeStaticImportResult('exists'), 'exists')
  assert.equal(normalizeStaticImportResult({status: 'imported'}), 'unconfirmed')
  assert.equal(await runStaticCatalogImport({
    owned: {importSiteId:summary.site_id, importPreview:summary, importStaticSnapshot:async () => ({status:'imported'})},
    isCurrent: () => true, confirm: async () => true,
  }), 'unconfirmed')
})
