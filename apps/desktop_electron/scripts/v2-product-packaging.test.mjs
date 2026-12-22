import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { cp, mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { test } from 'node:test'

import {
  createPrepackagedBuildArgs,
  inspectPackagerRoot,
  nsisTemplatePathDiagnostic,
  verifyPreparedBundle,
  verifyShortPackagerRoot,
  WINDOWS_MAX_PATH,
} from './package-v2-product.mjs'

async function createPackager(root, lock = 'lock') {
  await mkdir(join(root, 'node_modules', 'electron-builder'), { recursive: true })
  await mkdir(join(root, 'node_modules', 'app-builder-lib', 'templates', 'nsis', 'include'), { recursive: true })
  await writeFile(join(root, 'package.json'), JSON.stringify({ devDependencies: { 'electron-builder': '26.15.3' }}))
  await writeFile(join(root, 'pnpm-lock.yaml'), lock)
  await writeFile(join(root, 'node_modules', 'electron-builder', 'cli.js'), 'cli')
  await writeFile(join(root, 'node_modules', 'electron-builder', 'package.json'), JSON.stringify({ name: 'electron-builder', version: '26.15.3' }))
  await writeFile(join(root, 'node_modules', 'app-builder-lib', 'package.json'), JSON.stringify({ name: 'app-builder-lib', version: '26.15.3' }))
  await writeFile(join(root, 'node_modules', 'app-builder-lib', 'templates', 'nsis', 'include', 'allowOnlyOneInstallerInstance.nsh'), 'template')
}

test('diagnoses the exact NSIS template path limit before invoking the builder', () => {
  const longPath = `C:\\${'x'.repeat(WINDOWS_MAX_PATH)}`
  assert.match(nsisTemplatePathDiagnostic(longPath), /V2_NSIS_TEMPLATE_PATH_TOO_LONG/u)
  assert.match(nsisTemplatePathDiagnostic(longPath), /MAX_PATH=260/u)
  assert.equal(nsisTemplatePathDiagnostic('C:\\short\\allowOnlyOneInstallerInstance.nsh'), null)
})

test('requires the short packager to carry the same lock and critical dependency hashes', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-packager-test-'))
  const canonicalRoot = join(root, 'canonical')
  const shortRoot = join(root, 'short')
  try {
    await createPackager(canonicalRoot)
    await cp(canonicalRoot, shortRoot, { recursive: true })
    const canonical = inspectPackagerRoot(canonicalRoot)
    canonical.lockHash = createHash('sha256').update('lock').digest('hex')
    const verified = verifyShortPackagerRoot(shortRoot, canonical, '26.15.3')
    assert.equal(verified.builderPackage.version, '26.15.3')
    await writeFile(join(shortRoot, 'pnpm-lock.yaml'), 'different-lock')
    assert.throws(
      () => verifyShortPackagerRoot(shortRoot, canonical, '26.15.3'),
      /pnpm-lock\.yaml does not match/u,
    )
    await writeFile(join(shortRoot, 'pnpm-lock.yaml'), 'lock')
    await writeFile(join(shortRoot, 'node_modules', 'electron-builder', 'cli.js'), 'different-cli')
    assert.throws(
      () => verifyShortPackagerRoot(shortRoot, canonical, '26.15.3'),
      /builderCli hash does not match/u,
    )
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})

test('uses one prepared directory for both prepackaged targets', () => {
  const portable = createPrepackagedBuildArgs('portable', 'D:\\v2-app', 'D:\\v2\\win-unpacked')
  const nsis = createPrepackagedBuildArgs('nsis', 'D:\\v2-app', 'D:\\v2\\win-unpacked')
  assert.equal(portable[portable.indexOf('--prepackaged') + 1], 'D:\\v2\\win-unpacked')
  assert.equal(nsis[nsis.indexOf('--prepackaged') + 1], 'D:\\v2\\win-unpacked')
  assert.match(portable.at(-1), /portable/u)
  assert.match(nsis.at(-1), /setup/u)
})

test('rejects an incomplete prepared V2 bundle', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-bundle-test-'))
  try {
    assert.throws(() => verifyPreparedBundle(root), /prepared dir bundle is incomplete/u)
  } finally {
    await rm(resolve(root), { recursive: true, force: true })
  }
})
