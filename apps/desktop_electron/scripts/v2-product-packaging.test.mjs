import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { cp, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { test } from 'node:test'
import { V2_PRODUCT_VERSION } from './build.mjs'

import {
  createPreparedBundleMetadata,
  createNodeScriptInvocation,
  createPrepackagedBuildArgs,
  createPnpmInvocation,
  inspectPackagerRoot,
  nsisTemplatePathDiagnostic,
  parseV2ProductArgs,
  stagePreparedBundleMetadata,
  V2_PNPM_VERSION,
  V2_PRODUCT_BUILD_METADATA_NAME,
  V2_PRODUCT_BUILD_METADATA_SCHEMA,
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

function sha256(value) {
  return createHash('sha256').update(value).digest('hex')
}

function createAsar(files) {
  const header = { files: {} }
  const payload = []
  let offset = 0
  for (const [path, content] of Object.entries(files)) {
    const parts = path.split('/')
    let directory = header
    for (const part of parts.slice(0, -1)) {
      directory.files[part] ??= { files: {} }
      directory = directory.files[part]
    }
    const buffer = Buffer.from(content)
    directory.files[parts.at(-1)] = { size: buffer.length, offset: String(offset) }
    payload.push(buffer)
    offset += buffer.length
  }
  const headerJson = Buffer.from(JSON.stringify(header), 'utf8')
  const prefix = Buffer.alloc(16)
  prefix.writeUInt32LE(4, 0)
  prefix.writeUInt32LE(headerJson.length + 8, 4)
  prefix.writeUInt32LE(headerJson.length + 4, 8)
  prefix.writeUInt32LE(headerJson.length, 12)
  return Buffer.concat([prefix, headerJson, ...payload])
}

function buildMetadata(commit, version = V2_PRODUCT_VERSION) {
  const productVersion = version.replace(/^v/u, '')
  return {
    app_version: version, product_version: productVersion, file_version: `${productVersion}.0`,
    git_commit_full: commit, git_commit_short: commit.slice(0, 8),
    frontend_commit: commit, backend_commit: commit, build_time_utc: '2026-12-22T00:00:00Z',
    build_dirty: false, build_source: 'git-release', build_number: 0, published: false,
  }
}

function rendererMetadata(commit, version = V2_PRODUCT_VERSION) {
  const metadata = buildMetadata(commit, version)
  return {
    ...metadata, git_commit: commit,
    build_time: metadata.build_time_utc,
    build_id: `${version}+${commit}`, navigation_schema_version: 1,
  }
}

async function writeRendererMetadata(backend, commit, version) {
  const renderer = join(backend, '_internal', 'netconsole', 'assets', 'desktop_renderer')
  await mkdir(renderer, { recursive: true })
  await writeFile(join(renderer, 'index.html'), '<title>Renderer</title>')
  await writeFile(join(renderer, 'desktop-renderer-build-meta.json'), JSON.stringify(rendererMetadata(commit, version)))
}

async function createPreparedBundle(root, expected, { sourceCommit = expected.source_git_commit, backendVersion } = {}) {
  const resources = join(root, 'resources')
  const backend = join(resources, 'backend')
  const appAsar = createAsar({
    'dist/main/index.cjs': 'main',
    'dist/preload/persistent-catalog.cjs': 'preload',
  })
  await mkdir(backend, { recursive: true })
  await writeFile(join(root, 'NetConsoleV2.exe'), 'electron')
  await writeFile(join(resources, 'app.asar'), appAsar)
  await writeFile(join(backend, 'NetConsoleBackend.exe'), 'backend')
  await mkdir(join(backend, '_internal', 'netconsole', 'assets', 'runtime'), { recursive: true })
  await writeFile(join(backend, '_internal', 'netconsole', 'assets', 'runtime', 'build-metadata.json'), JSON.stringify(buildMetadata(expected.source_git_commit, backendVersion)))
  await writeRendererMetadata(backend, expected.source_git_commit)
  await writeFile(
    join(resources, V2_PRODUCT_BUILD_METADATA_NAME),
    JSON.stringify({
      ...expected,
      source_git_commit: sourceCommit,
      prepared_app_asar_sha256: sha256(appAsar),
    }),
  )
}

function preparedEvidence() {
  const commit = 'a'.repeat(40)
  return {
    schema: V2_PRODUCT_BUILD_METADATA_SCHEMA,
    source_git_commit: commit,
    product_app: {
      name: 'netconsole-v2-product',
      version: V2_PRODUCT_VERSION,
      app_id: 'com.loveok.netconsole.v2',
      main_sha256: sha256('main'),
      preload_sha256: sha256('preload'),
    },
    backend: {
      version: V2_PRODUCT_VERSION,
      executable_sha256: sha256('backend'),
      build_metadata_sha256: sha256(JSON.stringify(buildMetadata(commit))),
      build_git_commit_full: commit,
    },
    renderer: {
      version: V2_PRODUCT_VERSION,
      build_metadata_sha256: sha256(JSON.stringify(rendererMetadata(commit))),
      build_git_commit_full: commit,
    },
  }
}

test('runs JavaScript CLIs through the current Node executable', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-cli-invocation-'))
  try {
    const cli = join(root, 'builder-cli.js')
    await writeFile(cli, 'console.log(process.argv[2])')
    const invocation = createNodeScriptInvocation(cli, ['--version'])
    assert.equal(invocation.command, process.execPath)
    assert.deepEqual(invocation.args, [cli, '--version'])
    assert.equal(execFileSync(invocation.command, invocation.args, { encoding: 'utf8' }).trim(), '--version')
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})

test('does not pass pnpm.cmd as a direct Windows executable', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-pnpm-invocation-'))
  try {
    const pnpm = join(root, 'pnpm.cmd')
    await writeFile(pnpm, '@echo off')
    const invocation = createPnpmInvocation(['--version'], {
      env: { NETCONSOLE_PNPM_PATH: pnpm, ComSpec: 'C:\\Windows\\System32\\cmd.exe' },
      platform: 'win32',
    })
    assert.equal(invocation.command, 'C:\\Windows\\System32\\cmd.exe')
    assert.deepEqual(invocation.args.slice(0, 4), ['/d', '/s', '/c', 'call'])
    assert.equal(invocation.args[4], pnpm)
    assert.equal(invocation.args[5], '--version')
    await writeFile(pnpm, '@echo off\r\necho 11.16.0\r\n')
    assert.equal(execFileSync(invocation.command, invocation.args, { encoding: 'utf8' }).trim(), '11.16.0')
    assert.equal(V2_PNPM_VERSION, '11.16.0')
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})

test('uses the pinned Corepack pnpm when pnpm provides npm_execpath', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-pnpm-mjs-invocation-'))
  try {
    const pnpm = join(root, 'pnpm.mjs')
    await writeFile(pnpm, 'console.log(process.argv[2])')
    const nodePath = process.execPath
    const invocation = createPnpmInvocation(['--version'], {
      env: { npm_execpath: pnpm, ComSpec: 'C:\\Windows\\System32\\cmd.exe' },
      platform: 'win32',
      nodePath,
    })
    assert.equal(invocation.command, 'C:\\Windows\\System32\\cmd.exe')
    assert.deepEqual(invocation.args.slice(0, 5), [
      '/d',
      '/s',
      '/c',
      'call',
      join(resolve(process.execPath, '..'), 'corepack.cmd'),
    ])
    assert.deepEqual(invocation.args.slice(5), ['pnpm@11.16.0', '--version'])
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})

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
  for (const [args, target, artifact] of [[portable, 'portable', 'portable'], [nsis, 'nsis', 'setup']]) {
    assert.deepEqual(args.slice(0, -1), [
      '--projectDir', 'D:\\v2-app', '--prepackaged', 'D:\\v2\\win-unpacked', '--win', target, '--x64',
    ])
    assert.equal(args.at(-1), '--config.win.artifactName=NetConsoleV2-${version}-${arch}-'
      + artifact + '.${ext}')
  }
})

test('accepts pnpm forwarding an argument separator after the configured target', () => {
  const preparedDir = resolve('prepared-fixture')
  assert.deepEqual(parseV2ProductArgs(['--target', 'nsis', '--', '--prepared-dir', preparedDir]), {
    target: 'nsis',
    preparedDir,
  })
  for (const pathArgs of [[], ['relative']]) {
    assert.throws(
      () => parseV2ProductArgs(['--target', 'both', '--', '--prepared-dir', ...pathArgs]),
      /must be an absolute path/u,
    )
  }
})

test('rejects an incomplete prepared V2 bundle', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-bundle-test-'))
  try {
    assert.throws(() => verifyPreparedBundle(root), /prepared dir bundle is incomplete/u)
  } finally {
    await rm(resolve(root), { recursive: true, force: true })
  }
})

test('accepts only a prepared bundle linked to the current source evidence', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-bundle-metadata-test-'))
  try {
    const expected = preparedEvidence()
    await createPreparedBundle(root, expected)
    assert.equal(verifyPreparedBundle(root, expected), resolve(root))
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})

test('refuses stale prepared metadata without modifying the supplied bundle', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-stale-bundle-test-'))
  try {
    const expected = preparedEvidence()
    await createPreparedBundle(root, expected, { sourceCommit: 'c'.repeat(40) })
    const metadataPath = join(root, 'resources', V2_PRODUCT_BUILD_METADATA_NAME)
    const before = await readFile(metadataPath, 'utf8')
    assert.throws(
      () => verifyPreparedBundle(root, expected),
      /does not match the current product source evidence/u,
    )
    assert.equal(await readFile(metadataPath, 'utf8'), before)
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})

test('stages source and native build evidence as a prepared resource', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-source-evidence-test-'))
  try {
    const productApp = join(root, 'product-app')
    const backend = join(root, 'backend')
    const commit = 'e'.repeat(40)
    await mkdir(join(productApp, 'dist', 'main'), { recursive: true })
    await mkdir(join(productApp, 'dist', 'preload'), { recursive: true })
    await mkdir(join(backend, '_internal', 'netconsole', 'assets', 'runtime'), { recursive: true })
    await writeFile(join(productApp, 'dist', 'main', 'index.cjs'), 'main')
    await writeFile(join(productApp, 'dist', 'preload', 'persistent-catalog.cjs'), 'preload')
    await writeFile(join(backend, 'NetConsoleBackend.exe'), 'backend')
    await writeFile(
      join(backend, '_internal', 'netconsole', 'assets', 'runtime', 'build-metadata.json'),
      JSON.stringify(buildMetadata(commit)),
    )
    await writeFile(join(productApp, 'package.json'), JSON.stringify({
      name: 'netconsole-v2-product',
      version: V2_PRODUCT_VERSION,
      main: 'dist/main/index.cjs',
      build: { appId: 'com.loveok.netconsole.v2', extraResources: [] },
    }))
    await writeRendererMetadata(backend, commit)
    const metadata = createPreparedBundleMetadata(productApp, backend, commit)
    assert.equal(metadata.renderer.version, V2_PRODUCT_VERSION)
    assert.equal(metadata.backend.version, V2_PRODUCT_VERSION)
    await writeRendererMetadata(backend, commit, 'v1.5.29')
    assert.throws(() => createPreparedBundleMetadata(productApp, backend, commit), /Renderer version or provenance/u)
    await writeRendererMetadata(backend, commit)
    stagePreparedBundleMetadata(productApp, metadata)
    const staged = JSON.parse(await readFile(join(productApp, 'package.json'), 'utf8'))
    assert.equal(staged.build.extraResources.at(-1).to, V2_PRODUCT_BUILD_METADATA_NAME)
    assert.deepEqual(JSON.parse(await readFile(join(productApp, V2_PRODUCT_BUILD_METADATA_NAME), 'utf8')), metadata)
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})


test('rejects a prepared bundle with legacy Renderer metadata despite the current Electron version', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-legacy-renderer-test-'))
  try {
    const expected = preparedEvidence()
    await createPreparedBundle(root, expected)
    await writeRendererMetadata(join(root, 'resources', 'backend'), expected.source_git_commit, 'v1.5.29')
    assert.throws(() => verifyPreparedBundle(root, expected), /Renderer version or provenance/u)
    // The older schema never bound the Backend version to the product.
    const path = join(root, 'resources', V2_PRODUCT_BUILD_METADATA_NAME)
    const old = JSON.parse(await readFile(path, 'utf8'))
    old.schema = 'netconsole.v2-product-build-metadata.v2'
    delete old.backend.version
    await writeFile(path, JSON.stringify(old))
    assert.throws(() => verifyPreparedBundle(root), /schema mismatch/u)
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})

test('rejects legacy Backend metadata even when the source SHA and its recorded hash match', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-legacy-backend-test-'))
  try {
    const expected = preparedEvidence()
    const backendVersion = 'v1.5.29'
    expected.backend.build_metadata_sha256 = sha256(JSON.stringify(buildMetadata(expected.source_git_commit, backendVersion)))
    await createPreparedBundle(root, expected, { backendVersion })
    assert.throws(() => verifyPreparedBundle(root, expected), /Backend version does not match/u)
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})
