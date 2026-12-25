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

test('accepted AC batch survives a transient status failure and clears only after its exact terminal status', async () => {
  const start = source.indexOf('async function monitorAcResourceBatchFence(')
  assert.ok(start >= 0)
  const open = source.indexOf('{', start)
  let depth = 0
  let end = -1
  for (let index = open; index < source.length; index += 1) {
    if (source[index] === '{') depth += 1
    if (source[index] === '}') depth -= 1
    if (depth === 0) { end = index + 1; break }
  }
  assert.ok(end > open)
  const declaration = source.slice(start, end)
    .replace('(batchId:string)', '(batchId)')
    .replaceAll('acResourceBatchFenced', 'context.acResourceBatchFenced')
  let fenced = true
  let calls = 0
  const context = {
    owned: { siteId: '7', launchId: '9', baseUrl: 'http://catalog.invalid', token: 'test-token' },
    isCurrent: () => true,
    setTimeout: callback => { callback(); return 0 },
    fetch: async () => {
      calls += 1
      if (calls === 1) return { ok: false, headers: { get: () => null } }
      return {
        ok: true,
        headers: { get: name => name === 'cache-control' ? 'no-store' : null },
        json: async () => ({ site_id: '7', launch_id: '9', batch_id: calls === 2 ? 'other-batch' : 'batch-1', status: 'completed' }),
      }
    },
  }
  Object.defineProperty(context, 'acResourceBatchFenced', { get: () => fenced, set: value => { fenced = value } })
  const monitor = new Function('context', `
    const { owned, isCurrent, fetch, setTimeout } = context
    return (${declaration})
  `)(context)
  await monitor('batch-1')
  assert.equal(calls, 3, 'monitor should retry transient status and ignore another batch terminal')
  assert.equal(fenced, false, 'only the matching terminal batch may release the fence')
})
