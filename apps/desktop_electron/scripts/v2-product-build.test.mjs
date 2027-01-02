import assert from 'node:assert/strict'
import { mkdir, mkdtemp, readFile, rm, stat, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { Arch, build as buildWindowsArtifact, Platform } from 'electron-builder'
import { buildV2Product, V2_PRODUCT_VERSION } from './build.mjs'

function assertMainSourceMapIsolation(sourceMapText) {
  const { sourcesContent } = JSON.parse(sourceMapText)
  assert.ok(sourcesContent.some((source) => source?.includes('resolveDesktopBackgroundColor')))
  for (const retiredSelector of ['netconsole.backend.electron_runtime', 'loadDesktopConfig', '--electron-backend']) {
    assert.equal(
      sourcesContent.some((source) => source?.includes(retiredSelector)),
      false,
      'Main source map embeds retired startup code: ' + retiredSelector,
    )
  }
}

test('the common main entry bundles the V2 hosts without the legacy desktop', async () => {
  const { metafile, outputFiles } = await build({
    absWorkingDir: fileURLToPath(new URL('../', import.meta.url)),
    entryPoints: ['src/main/entry.ts'],
    bundle: true,
    platform: 'node',
    format: 'cjs',
    external: ['electron'],
    outfile: 'dist/main/index.cjs',
    sourcemap: true,
    metafile: true,
    write: false,
  })
  const inputs = Object.keys(metafile.inputs)
  assert.ok(inputs.includes('src/main/v2-product-entry.ts'))
  assert.ok(inputs.includes('src/main/persistent-catalog-entry.ts'))
  assert.ok(!inputs.includes('src/main/index.ts'))
  assert.ok(!inputs.includes('src/main/integer-runtime-test-window.ts'))
  const sourceMap = outputFiles.find((file) => file.path.endsWith('.cjs.map'))
  assert.ok(sourceMap)
  assertMainSourceMapIsolation(sourceMap.text)
})

test('builds the isolated V2 product bundle with its startup identity', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-product-build-'))
  try {
    const productApp = await buildV2Product(root)
    const packageJson = JSON.parse(await readFile(resolve(productApp, 'package.json'), 'utf8'))
    const mainBundle = await readFile(resolve(productApp, 'dist/main/index.cjs'), 'utf8')

    assert.equal(packageJson.name, 'netconsole-v2-product')
    assert.equal(packageJson.main, 'dist/main/index.cjs')
    assert.equal(packageJson.version, V2_PRODUCT_VERSION)
    assert.equal(packageJson.build.appId, 'com.loveok.netconsole.v2')
    const locked = JSON.parse(await readFile(new URL('../package.json', import.meta.url), 'utf8'))
    assert.notEqual(packageJson.version, locked.version)
    assert.match(packageJson.version, /^1\.6\.\d+-dev\.\d+$/u)
    assert.doesNotMatch(packageJson.version, /rc\d*$/iu)
    assert.equal(packageJson.build.electronVersion, locked.devDependencies.electron)
    assert.equal(packageJson.build.forceCodeSigning, false)
    assert.match(packageJson.build.icon, /resources\/branding\/netconsole\.ico$/u)
    assert.equal(packageJson.build?.extraResources?.[0]?.to, 'backend')
    assert.match(packageJson.build?.extraResources?.[0]?.from ?? '', /package-resources[\\/]backend/u)
    assert.match(mainBundle, /v2_product=1/u)
    assert.match(mainBundle, /startSelectedV2Product\(\);/u)
    assertMainSourceMapIsolation(await readFile(resolve(productApp, 'dist/main/index.cjs.map'), 'utf8'))
    await stat(resolve(productApp, 'dist/preload/persistent-catalog.cjs'))
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})

test('emits official isolated V2 portable and NSIS target contracts', async () => {
  const packageJson = JSON.parse(await readFile(new URL('../package.json', import.meta.url), 'utf8'))
  assert.match(packageJson.scripts['dev:v2-product'], /build:main.*build:renderer:v2-product.*electron \. --v2-product/u)
  assert.match(packageJson.scripts['package:v2-product:dual'], /package-v2-product\.mjs --target both/u)
  assert.match(packageJson.scripts['package:v2-product:portable'], /package-v2-product\.mjs --target portable/u)
  assert.match(packageJson.scripts['package:v2-product:nsis'], /package-v2-product\.mjs --target nsis/u)

  assert.equal(packageJson.build, undefined)

  for (const target of ['portable', 'nsis']) {
    const root = await mkdtemp(join(tmpdir(), `netconsole-v2-product-${target}-`))
    try {
      const productApp = await buildV2Product(root, target)
      const generated = JSON.parse(await readFile(resolve(productApp, 'package.json'), 'utf8'))
      assert.equal(generated.version, V2_PRODUCT_VERSION)
      assert.deepEqual(generated.build.win.target, [{ target, arch: ['x64'] }])
      assert.equal(generated.build.appId, 'com.loveok.netconsole.v2')
      assert.equal(generated.build.win.executableName, 'NetConsoleV2')
      assert.equal(generated.build.portable.unpackDirName, true)
      assert.deepEqual(generated.build.files, ['dist/main/**/*', 'dist/preload/**/*', 'package.json'])
      assert.equal(generated.build.forceCodeSigning, false)
      assert.match(generated.build.icon, /resources\/branding\/netconsole\.ico$/u)
      if (target === 'nsis') {
        assert.equal(generated.build.nsis.perMachine, false)
        assert.equal(generated.build.nsis.deleteAppDataOnUninstall, false)
        assert.equal(generated.build.nsis.script, undefined)
        assert.equal(generated.build.nsis.include, undefined)
        assert.equal(generated.build.nsis.installerIcon, generated.build.icon)
        assert.equal(generated.build.nsis.uninstallerIcon, generated.build.icon)
        assert.equal(generated.build.nsis.installerHeaderIcon, generated.build.icon)
      } else {
        assert.equal(generated.build.nsis, undefined)
      }
    } finally {
      await rm(root, { recursive: true, force: true })
    }
  }
})

test('the locked dual packager omits the shared Portable extraction directory define', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-portable-defines-'))
  try {
    const productApp = await buildV2Product(resolve(root, 'product'), 'nsis')
    const prepared = resolve(root, 'prepared')
    await mkdir(prepared)
    await writeFile(resolve(prepared, 'NetConsoleV2.exe'), 'temporary packager fixture')
    let portableDefines
    await buildWindowsArtifact({
      projectDir: productApp,
      prepackaged: prepared,
      targets: Platform.WINDOWS.createTarget('portable', Arch.x64),
      config: {
        directories: { output: resolve(root, 'output') },
        // Inspect the real NSIS defines without packaging the fixture or downloading NSIS.
        portable: { useZip: true },
      },
      effectiveOptionComputed: ([defines]) => {
        portableDefines = defines
        return true
      },
    })
    assert.ok(portableDefines)
    assert.equal(portableDefines.APP_FILENAME, 'netconsole-v2-product')
    assert.equal(portableDefines.REQUEST_EXECUTION_LEVEL, 'user')
    assert.equal(Object.hasOwn(portableDefines, 'UNPACK_DIR_NAME'), false)
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})

test('rejects unsupported V2 Windows targets before generating a package', async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-product-invalid-'))
  try {
    await assert.rejects(() => buildV2Product(root, 'squirrel'), /Unsupported V2 Product Windows target/u)
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})
