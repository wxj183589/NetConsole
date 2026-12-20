import assert from 'node:assert/strict'
import { test } from 'node:test'
import { spawnSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

import {
  legacyPackagedStartupAllowed,
  matchesClosedRcPackagedPair,
  projectRcPackagedIdentity,
  requireLegacyPackagedStartup,
} from '../../apps/desktop_electron/src/main/rc-packaged-identity.mjs'

const app = new URL('../../apps/desktop_electron/', import.meta.url)
const legacy = JSON.parse(readFileSync(new URL('package.json', app), 'utf8'))
const executable = fileURLToPath(new URL('scripts/rc-identity-preflight.mjs', app))

test('real legacy package name still enters the legacy startup', () => {
  assert.equal(legacyPackagedStartupAllowed(legacy), true)
  requireLegacyPackagedStartup(() => legacy, () => assert.fail('legacy package denied'))
})

test('install and portable metadata share a manifest but no legacy or peer namespace', () => {
  const installed = projectRcPackagedIdentity('installed')
  const portable = projectRcPackagedIdentity('portable')
  for (const field of ['packageName', 'appId', 'executableName', 'artifactStem', 'profileNamespace', 'backendDataNamespace']) {
    assert.notEqual(installed[field], portable[field], field)
  }
  for (const [artifact, kind] of [[installed, 'installed'], [portable, 'portable']]) {
    assert.notEqual(artifact.appId, legacy.build.appId)
    assert.notEqual(artifact.executableName, legacy.build.win.executableName)
    assert.equal(artifact.packageMetadata.name, artifact.packageName)
    assert.equal(artifact.packageMetadata.netconsoleRcTestIdentity.appId, artifact.appId)
    assert.equal(artifact.packageMetadata.netconsoleRcTestIdentity.artifactKind, kind)
    assert.equal(artifact.buildEnabled, false)
  }
  assert.match(installed.nsisGuid, /^[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}$/i)
  assert.notEqual(installed.registrySubkey.toLowerCase(), 'netconsole')
  assert.equal(portable.nsisGuid, undefined)
  assert.notEqual(portable.modeMarker, 'portable.mode')
})

test('closed RC pairing rejects cross-artifact metadata and legacy executable aliases', () => {
  for (const kind of ['installed', 'portable']) {
    const other = kind === 'installed' ? 'portable' : 'installed'
    const projected = projectRcPackagedIdentity(kind)
    const peer = projectRcPackagedIdentity(other)
    const manifest = projected.packageMetadata
    const basename = `${projected.backendExecutableName}.exe`
    const descriptor = {
      ...manifest.netconsoleRcTestIdentity,
      backendExecutableName: projected.backendExecutableName,
      profileNamespace: projected.profileNamespace,
      backendDataNamespace: projected.backendDataNamespace,
      buildEnabled: false,
    }
    assert.equal(matchesClosedRcPackagedPair(manifest, descriptor, basename), true)
    assert.equal(legacyPackagedStartupAllowed(manifest), false)
    for (const rejected of ['NetConsoleBackend.exe', `./${basename}`, `${basename}.`, basename.toLowerCase(), `${peer.backendExecutableName}.exe`]) {
      assert.equal(matchesClosedRcPackagedPair(manifest, descriptor, rejected), false)
    }
    for (const rejected of [
      { ...descriptor, buildEnabled: true },
      { ...descriptor, backendExecutableName: 'NetConsoleBackend' },
      { ...descriptor, profileNamespace: peer.profileNamespace },
      { ...descriptor, backendDataNamespace: peer.backendDataNamespace },
      { ...descriptor, artifactKind: other },
      { ...descriptor, legacyFallback: true },
      // Inherited values are not emitted own build metadata.
      Object.create(descriptor),
    ]) assert.equal(matchesClosedRcPackagedPair(manifest, rejected, basename), false)
    assert.equal(matchesClosedRcPackagedPair(peer.packageMetadata, descriptor, basename), false)
    assert.equal(matchesClosedRcPackagedPair(legacy, descriptor, basename), false)
  }
})

test('wrong, incomplete or unreadable identity cannot continue past the startup gate', () => {
  const cases = [
    () => { throw new Error('missing app manifest') },
    () => null,
    () => ({ name: 'unknown' }),
    () => ({ name: legacy.name, netconsoleRcTestIdentity: null }),
    ...['installed', 'portable'].flatMap(kind => {
      const { packageMetadata } = projectRcPackagedIdentity(kind)
      return [() => packageMetadata, () => ({ name: packageMetadata.name })]
    }),
  ]
  for (const read of cases) {
    const events = []
    assert.throws(() => {
      requireLegacyPackagedStartup(read, () => events.push('deny'))
      events.push('legacy root')
    }, /denied before opening/)
    assert.deepEqual(events, ['deny'])
  }
})

test('real preflight is read-only and cannot be enabled with extra arguments', () => {
  for (const kind of ['installed', 'portable']) {
    const result = spawnSync(process.execPath, [executable, '--describe', kind], { encoding: 'utf8' })
    assert.equal(result.status, 0, result.stderr)
    assert.deepEqual(JSON.parse(result.stdout), projectRcPackagedIdentity(kind))
  }
  for (const args of [[], ['--build'], ['--describe', 'legacy'], ['--describe', 'portable', '--build']]) {
    const result = spawnSync(process.execPath, [executable, ...args], { encoding: 'utf8' })
    assert.equal(result.status, 2)
    assert.equal(result.stdout, '')
    assert.match(result.stderr, /RC_BUILD_BLOCKED/)
  }
})

test('Electron enters the identity gate before querying the legacy profile or lock', () => {
  const entry = readFileSync(new URL('src/main/index.ts', app), 'utf8')
  const guard = entry.indexOf('  requireLegacyPackagedStartup(')
  assert.ok(guard > 0)
  for (const sensitive of ["app.getPath('userData')", 'initializeDesktopStorage()', 'app.requestSingleInstanceLock()']) {
    const access = entry.indexOf(sensitive)
    assert.ok(access > guard, sensitive)
  }
})
