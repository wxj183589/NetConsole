import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

const source = await readFile(new URL('../src/main/persistent-catalog-entry.ts', import.meta.url), 'utf8')

test('persistent product keeps batch admission per collection kind', () => {
  assert.match(source, /const collectionBatchPending = new Set<CollectionBatchKind>\(\)/)
  assert.match(source, /collectionBatchPending\.size > 0/)
  for (const kind of ['optical', 'ac-resource', 'config', 'switch', 'mesh']) {
    assert.match(source, new RegExp(`collectionBatchPending\.has\\('${kind}'\\)`))
    assert.match(source, new RegExp(`collectionBatchPending\.add\\('${kind}'\\)`))
    assert.match(source, new RegExp(`collectionBatchPending\.delete\\('${kind}'\\)`))
  }
})

test('config batch does not use the global file fence for admission', () => {
  const start = source.indexOf('ipcMain.handle(configBatchChannel')
  const end = source.indexOf('ipcMain.handle(switchBatchChannel', start)
  assert.ok(start >= 0 && end > start)
  const block = source.slice(start, end)
  assert.doesNotMatch(block, /owned\.copyReadonly \|\| !owned\.startConfigBatch \|\| fileActionBusy\(\)/)
  assert.match(block, /fileActionPending \|\| collectionBatchPending\.has\('config'\)/)
})
