import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const persistentCatalogSource = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'main', 'persistent-catalog-entry.ts'),
  'utf8',
)
const persistentCatalogLaunchSource = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), '..', 'scripts', 'persistent-catalog-launch.mjs'),
  'utf8',
)
const brandingSource = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'main', 'branding.ts'),
  'utf8',
)
const devSource = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), '..', 'scripts', 'dev.mjs'),
  'utf8',
)
const devRuntimeSource = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), '..', 'scripts', 'dev-runtime.mjs'),
  'utf8',
)

describe('Electron shell product contract', () => {
  it('exposes configuration-save and device diagnostic schema upgrades through the Product menu', () => {
    expect(persistentCatalogLaunchSource).toContain('config_save_force_schema_upgrade')
    expect(persistentCatalogLaunchSource).toContain("'CONFIG_SAVE_FORCE_SCHEMA_V1'")
    expect(persistentCatalogSource).toContain("[owned.prepareConfigSaveForceSchemaUpgrade, '设备配置保存']")
    expect(persistentCatalogSource).toContain("[owned.prepareDeviceDiagnosticSchemaUpgrade, '设备诊断与软件版本']")
  })

  it('isolates the packaged V2 smoke operator profile and exits at first run', () => {
    expect(persistentCatalogSource).toContain("process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1'")
    expect(persistentCatalogSource).toContain('resolveDesktopStorageContext(process.env).runtimeRoot')
    expect(persistentCatalogSource).toContain('NETCONSOLE_V2_PRODUCT_FIRST_RUN_READY')
    expect(persistentCatalogSource).toContain("join(approved.operatorDirectory,'catalog-runtime')")
  })

  it('uses the frozen V2 Backend and the isolated V2 Electron profile for package smoke', () => {
    const packageSmokeSource = readFileSync(
      resolve(dirname(fileURLToPath(import.meta.url)), '..', 'scripts', 'package-smoke.mjs'),
      'utf8',
    )
    expect(packageSmokeSource).toContain('NETCONSOLE_V2_PRODUCT_FIRST_RUN_READY')
    expect(packageSmokeSource).toContain('validateFrozenV2Backend(smokeRoot)')
    expect(packageSmokeSource).toContain("NETCONSOLE_ALLOW_PRODUCTION_WRITE: '0'")
    expect(packageSmokeSource).toContain('NETCONSOLE_DATA_ROOT: smokeDataRoot')
    expect(persistentCatalogSource).toContain("join(app.getPath('appData'), 'NetConsole-V2-Operator')")
  })

  it('requires an existing absolute explicit isolated data root and preserves it on exit', () => {
    expect(devSource).toContain("import { dirname, isAbsolute, relative, resolve, sep } from 'node:path'")
    expect(devSource).toContain('isolatedDataArgument >= 0 && (!explicitIsolatedDataRoot || !isAbsolute(explicitIsolatedDataRoot))')
    expect(devRuntimeSource).toContain('Explicit isolated test data root must already exist as a directory')
    expect(devSource).toContain('explicitIsolatedDataRoot ? null : isolatedRuntime')
    expect(devSource).toContain('explicit data root will be preserved')
  })

  it('passes startup profiling to an explicitly selected real-data site', () => {
    expect(devSource).toContain("process.argv.includes('--profile-startup')")
    expect(devSource).toContain('--profile-startup requires --real-dev with an isolated DataRoot')
    expect(devSource).toContain('--profile-startup requires an explicit isolated NETCONSOLE_DEV_REAL_DATA_ROOT')
    expect(devSource).toContain('isProtectedDataRoot(realDevDataRoot)')
    expect(devSource).toContain('NetConsoleData-dev')
    expect(devSource).toContain('NETCONSOLE_DEV_REAL_SITE_ID')
    expect(devSource).toContain("NETCONSOLE_ELECTRON_STARTUP_PROFILE: '1'")
  })

  it('connects real-data Electron playback to the read-only Ground archive root', () => {
    expect(devSource).toContain('NETCONSOLE_GROUND_ARCHIVE_ROOT: realDevDataRoot')
    expect(devSource).toContain("NETCONSOLE_SITE_DATA_MODE: 'read_only'")
    expect(devSource).toContain("NETCONSOLE_COLLECTION_MODE: 'disabled'")
  })

  it('uses the V2 window title and its secure preload', () => {
    expect(persistentCatalogSource).toContain("app.setName(surface === 'product' ? 'NetConsole V2' : 'NetConsole V2 Catalog')")
    expect(persistentCatalogSource).toContain("title: surface === 'product' ? 'NetConsole V2 · 基础资料' : 'NetConsole V2 · 只读目录'")
    expect(persistentCatalogSource).toContain("secureWebPreferences(join(__dirname, '../preload/persistent-catalog.cjs'), false)")
    expect(brandingSource).toContain("resolve(context.resourcesPath, 'branding', 'netconsole.ico')")
    expect(brandingSource).toContain("resolve(context.appPath, '..', '..', 'resources', 'branding', 'netconsole.ico')")
  })

  it('cleans up the dev server for either Electron child completion event', () => {
    expect(devSource).toContain("electron.once('exit', finish)")
    expect(devSource).toContain("electron.once('close', finish)")
  })

  it('can be launched directly without a global pnpm command', () => {
    expect(devSource).not.toContain('npm_execpath')
    expect(devSource).toContain("require.resolve('typescript/package.json')")
    expect(devSource).toContain('Electron main/preload build')
    expect(devSource).toContain('delete electronEnv.ELECTRON_RUN_AS_NODE')
    expect(devSource).toContain("process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1'")
  })

  it('keeps Codex backend coordinates identical for persistent and isolated development', () => {
    expect(devSource).toContain('resolveCodexBackendPort(process.env.NETCONSOLE_DEV_BACKEND_PORT)')
    expect(devSource).toContain('resolveCodexSessionToken(process.env.NETCONSOLE_DEV_SESSION_TOKEN)')
    expect(devSource).toContain("NETCONSOLE_DEV_BACKEND_PORT: String(codexBackendPort)")
    expect(devSource).toContain("NETCONSOLE_DEV_SESSION_TOKEN: codexSessionToken")
    const isolatedBlock = devSource.slice(
      devSource.indexOf('...(isolated ? {'),
      devSource.indexOf('...(codex ? {', devSource.indexOf('...(isolated ? {')),
    )
    expect(isolatedBlock).not.toContain('NETCONSOLE_DEV_BACKEND_PORT')
    expect(isolatedBlock).not.toContain('NETCONSOLE_DEV_SESSION_TOKEN')
  })

  it('warms the renderer entry before Electron starts', () => {
    expect(devSource).toContain("process.stdout.write('Vite process started\\n')")
    expect(devSource).toContain("process.stdout.write('Vite HTTP ready\\n')")
    expect(devSource).toContain("process.stdout.write('Vite warmup ready\\n')")
    expect(devSource).toContain('await warmRendererModules()')
    expect(devSource.indexOf('await waitForVite(vite)')).toBeLessThan(
      devSource.indexOf("process.stdout.write('Electron starting\\n')"),
    )
  })
})
