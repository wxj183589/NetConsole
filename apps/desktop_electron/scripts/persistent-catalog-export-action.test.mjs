import assert from 'node:assert/strict'
import test from 'node:test'
import { runStaticCatalogExport } from './persistent-catalog-export-action.mjs'

test('native export sends only an opaque name from the approved parent after explicit confirmation', async () => {
  const calls = []
  const owned = {
    siteId: '9007199254740993', exportDirectory: 'D:\\SyntheticExports',
    exportStaticSnapshot: async (name) => { calls.push(name); return 'exists' },
  }
  const choose = async suggested => {
    assert.equal(suggested, 'D:\\SyntheticExports\\NetConsole-V2-Static-9007199254740993.json')
    return { canceled: false, filePath: 'd:\\syntheticexports\\Static.json' }
  }
  assert.equal(await runStaticCatalogExport({ owned, choose, isCurrent: () => true }), 'exists')
  assert.deepEqual(calls, ['Static.json'])
})

test('cancel, outside parent, missing authority and switched site never send an owner command', async () => {
  let active = true
  const owned = {
    siteId: '1', exportDirectory: 'D:\\SyntheticExports',
    exportStaticSnapshot: async () => assert.fail('unexpected export command'),
  }
  assert.equal(await runStaticCatalogExport({
    owned, isCurrent: () => true, choose: async () => ({ canceled: true }),
  }), 'cancelled')
  assert.equal(await runStaticCatalogExport({
    owned, isCurrent: () => true, choose: async () => ({ canceled: false, filePath: 'D:\\Other\\Static.json' }),
  }), 'outside')
  assert.equal(await runStaticCatalogExport({
    owned: { siteId: '1' }, isCurrent: () => true, choose: async () => assert.fail('unapproved dialog'),
  }), 'unavailable')
  assert.equal(await runStaticCatalogExport({
    owned, isCurrent: () => active, choose: async () => {
      active = false
      return { canceled: false, filePath: 'D:\\SyntheticExports\\Static.json' }
    },
  }), 'unavailable')
})
