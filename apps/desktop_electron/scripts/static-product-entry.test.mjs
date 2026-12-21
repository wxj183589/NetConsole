import assert from 'node:assert/strict'
import { test } from 'node:test'
import { dispatchStaticProductEntry } from './static-product-entry.mjs'

function start(overrides = {}) {
  const calls = []
  const target = dispatchStaticProductEntry({
    argv: ['app'], packaged: false, platform: 'win32',
    catalog: () => { calls.push('catalog'); return 'catalog' },
    blocked: (reason) => { calls.push('blocked'); return reason },
    ...overrides,
  })
  return [target, calls]
}

test('the normal Windows development launch selects only existing Static Catalog, including its explicit alias', () => {
  assert.deepEqual(start(), ['catalog', ['catalog']])
  assert.deepEqual(start({ argv: ['app', '--v2-persistent-catalog'] }), ['catalog', ['catalog']])
  assert.deepEqual(start({ platform: 'linux' }), ['platform-unavailable', ['blocked']])
  assert.deepEqual(start({ packaged: true }), ['packaged-runtime-unavailable', ['blocked']])
})

test('the formal artifact cannot jump to a TEST or legacy composition using launch arguments', () => {
  const testFlag = '--v2-integer-runtime'
  for (const argv of [['app', testFlag], [testFlag, testFlag], [testFlag + '=1'], [testFlag, '--v2-persistent-catalog']]) {
    assert.deepEqual(start({ argv }), ['integer-test-unavailable', ['blocked']])
  }
  for (const argv of [['--v2-persistent-catalog=1'], ['--v2-persistent-catalog', '--legacy']]) {
    assert.deepEqual(start({ argv }), ['invalid-startup-selection', ['blocked']])
  }
  assert.deepEqual(start({ argv: ['app', '--legacy', '--smoke', '--data-root', 'ignored'] }), ['catalog', ['catalog']])
})
