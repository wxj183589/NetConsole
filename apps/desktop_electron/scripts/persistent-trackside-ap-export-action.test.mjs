import test from 'node:test'
import assert from 'node:assert/strict'
import { runTracksideApExcelExport } from './persistent-trackside-ap-export-action.mjs'

test('native chooser sends only exact approved basename after explicit save choice', async () => {
  const calls = []
  const owned = {
    siteId: '9007199254740993', exportDirectory: 'D:\\approved-export',
    exportTracksideApWorkbook: async filename => { calls.push(filename); return 'saved' },
  }
  const result = await runTracksideApExcelExport({
    owned, isCurrent: () => true, choose: async suggested => {
      assert.equal(suggested, 'D:\\approved-export\\NetConsole-V2-Trackside-AP-9007199254740993.xlsx')
      assert.deepEqual(calls, [])
      return { canceled: false, filePath: suggested }
    },
  })
  assert.equal(result, 'saved')
  assert.deepEqual(calls, ['NetConsole-V2-Trackside-AP-9007199254740993.xlsx'])
})

test('outside, cancelled, missing capability or replaced owner never publish', async () => {
  const owned = {
    siteId: '8', exportDirectory: 'D:\\approved-export',
    exportTracksideApWorkbook: async () => assert.fail('unapproved export'),
  }
  assert.equal(await runTracksideApExcelExport({
    owned, isCurrent: () => true, choose: async () => ({ canceled: false, filePath: 'D:\\other\\bad.xlsx' }),
  }), 'outside')
  assert.equal(await runTracksideApExcelExport({
    owned, isCurrent: () => true, choose: async () => ({ canceled: true }),
  }), 'cancelled')
  assert.equal(await runTracksideApExcelExport({
    owned: { ...owned, exportTracksideApWorkbook: undefined }, isCurrent: () => true, choose: async () => assert.fail(),
  }), 'unavailable')
  let current = true
  assert.equal(await runTracksideApExcelExport({
    owned, isCurrent: () => current, choose: async suggested => { current = false; return { canceled: false, filePath: suggested } },
  }), 'unavailable')
})
