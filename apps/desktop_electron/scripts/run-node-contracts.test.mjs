import test from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { runNodeContracts, selectNodeContracts } from './run-node-contracts.mjs'

const scriptsRoot = dirname(fileURLToPath(import.meta.url))
const entries = ['z.test.mjs', 'dev-runtime.test.mjs', 'a.test.mjs', 'helper.mjs']

test('default discovery sorts Node contracts and excludes Vitest', () => {
  assert.deepEqual(selectNodeContracts([], entries), ['a.test.mjs', 'z.test.mjs'])
  assert.deepEqual(entries, ['z.test.mjs', 'dev-runtime.test.mjs', 'a.test.mjs', 'helper.mjs'])
})

test('discovery supports growth beyond the former 26-file limit', () => {
  const names = Array.from({ length: 30 }, (_, index) => 'contract-' + index + '.test.mjs')
  assert.equal(selectNodeContracts([], names).length, 30)
})

test('explicit selection preserves requested order and returns a copy', () => {
  const requested = ['z.test.mjs', 'a.test.mjs']
  const selected = selectNodeContracts(requested, entries)
  assert.deepEqual(selected, requested)
  assert.notEqual(selected, requested)
})

test('empty discovery fails closed', () => {
  assert.throws(() => selectNodeContracts([], ['helper.mjs', 'dev-runtime.test.mjs']), /No independent/)
})

test('paths, options, unknown names and Vitest cannot be selected', () => {
  for (const name of ['../a.test.mjs', './a.test.mjs', 'dir/a.test.mjs', 'dir\\a.test.mjs',
    'C:\\a.test.mjs', '--help', '--test-name-pattern=x', 'missing.test.mjs',
    'dev-runtime.test.mjs', 'A.test.mjs', 'a.test.mjs' + String.fromCharCode(0)]) {
    assert.throws(() => selectNodeContracts([name], entries), /Unknown Node contract/)
  }
})

test('duplicate selections are rejected', () => {
  assert.throws(() => selectNodeContracts(['a.test.mjs', 'a.test.mjs'], entries), /Duplicate/)
})

test('unsafe discovered names are not eligible', () => {
  assert.deepEqual(selectNodeContracts([], [...entries, '--flag.test.mjs', '../evil.test.mjs']),
    ['a.test.mjs', 'z.test.mjs'])
})

test('runner uses current Node, absolute paths and Windows-safe execution options', () => {
  let calls = 0
  runNodeContracts(['run-node-contracts.test.mjs'], (executable, args, options) => {
    calls += 1
    assert.equal(executable, process.execPath)
    assert.deepEqual(args, ['--test', resolve(scriptsRoot, 'run-node-contracts.test.mjs')])
    assert.deepEqual(options, { cwd: resolve(scriptsRoot, '..'), stdio: 'inherit', windowsHide: true })
  })
  assert.equal(calls, 1)
})

test('default execution discovers this regression without invoking nested tests', () => {
  runNodeContracts([], (_executable, args) => {
    assert.ok(args.includes(resolve(scriptsRoot, 'run-node-contracts.test.mjs')))
    assert.ok(!args.includes(resolve(scriptsRoot, 'dev-runtime.test.mjs')))
  })
})

test('invalid selection never launches and execution failures propagate unchanged', () => {
  let launched = false
  assert.throws(() => runNodeContracts(['--help'], () => { launched = true }), /Unknown/)
  assert.equal(launched, false)
  const failure = new Error('synthetic child failure')
  assert.throws(() => runNodeContracts(['run-node-contracts.test.mjs'], () => { throw failure }),
    (error) => error === failure)
})

test('CLI rejects a non-whitelisted option with nonzero exit', () => {
  const result = spawnSync(process.execPath, [resolve(scriptsRoot, 'run-node-contracts.mjs'), '--help'],
    { encoding: 'utf8', windowsHide: true })
  assert.ifError(result.error)
  assert.notEqual(result.status, 0)
  assert.match(result.stderr, /Unknown Node contract test: --help/)
})

test('CLI executes a selected real adjacent contract', () => {
  const env = { ...process.env }
  delete env.NODE_TEST_CONTEXT
  const result = spawnSync(process.execPath,
    [resolve(scriptsRoot, 'run-node-contracts.mjs'), 'static-product-entry.test.mjs'],
    { encoding: 'utf8', windowsHide: true, env })
  assert.ifError(result.error)
  assert.equal(result.status, 0, result.stdout + result.stderr)
  assert.match(result.stdout, /pass 2/)
  assert.match(result.stdout, /fail 0/)
})
