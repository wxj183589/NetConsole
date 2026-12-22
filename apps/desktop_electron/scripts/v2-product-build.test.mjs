import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm, stat } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { test } from 'node:test'
import { buildV2Product } from './build.mjs'

test('builds the isolated V2 product bundle with its startup identity', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-product-build-'))
  try {
    const productApp = await buildV2Product(root)
    const packageJson = JSON.parse(await readFile(resolve(productApp, 'package.json'), 'utf8'))
    const mainBundle = await readFile(resolve(productApp, 'dist/main/index.cjs'), 'utf8')

    assert.equal(packageJson.name, 'netconsole-v2-product')
    assert.equal(packageJson.main, 'dist/main/index.cjs')
    const locked = JSON.parse(await readFile(new URL('../package.json', import.meta.url), 'utf8'))
    assert.equal(packageJson.build.electronVersion, locked.devDependencies.electron)
    assert.equal(packageJson.build?.extraResources?.[0]?.to, 'backend')
    assert.match(packageJson.build?.extraResources?.[0]?.from ?? '', /package-resources[\\/]backend/u)
    assert.match(mainBundle, /v2_product=1/u)
    assert.match(mainBundle, /startSelectedV2Product\(\);/u)
    await stat(resolve(productApp, 'dist/preload/persistent-catalog.cjs'))
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})
