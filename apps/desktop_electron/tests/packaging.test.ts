import { cpSync, existsSync, mkdtempSync, readFileSync, rmSync, unlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { spawnSync } from 'node:child_process'

import { describe, expect, it } from 'vitest'
// @ts-expect-error The packaging entry is an executable .mjs script without a declaration file.
import { parseV2ProductArgs } from '../scripts/package-v2-product.mjs'

const appRoot = resolve(import.meta.dirname, '..')
describe('Electron-only packaging', () => {
  it('accepts the pnpm argument separator for the V2 prepared-dir entry', () => {
    const preparedDir = process.platform === 'win32' ? 'D:/prepared' : '/tmp/prepared'

    expect(parseV2ProductArgs(['--', '--target', 'portable', '--prepared-dir', preparedDir])).toEqual({
      target: 'portable',
      preparedDir,
    })
  })

  it('routes official Windows builds and smoke through the V2 product', () => {
    const packageJson = JSON.parse(readFileSync(resolve(appRoot, 'package.json'), 'utf8'))

    expect(packageJson.scripts.package).toBe('pnpm run package:v2-product:dual')
    expect(packageJson.scripts).not.toHaveProperty('package:full')
    expect(packageJson.scripts).not.toHaveProperty('package:all')
    expect(packageJson.scripts).not.toHaveProperty('package:customer')
    expect(packageJson.scripts['package:portable']).toBe('node scripts/package-v2-product.mjs --target portable')
    expect(packageJson.scripts).not.toHaveProperty('package:legacy')
    expect(packageJson.scripts['smoke:package'])
      .toBe('pnpm run package:v2-product:dual && node scripts/package-smoke.mjs --v2-product')
    const smokeScript = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8')
    expect(smokeScript).toContain("'NetConsoleV2.exe'")
    expect(smokeScript).toContain('validateV2ProductBuildMetadata()')
    expect(packageJson).not.toHaveProperty('build')
  })

  it('builds the backend without a system Python dependency', () => {
    const script = readFileSync(resolve(appRoot, 'scripts', 'package.mjs'), 'utf8')

    expect(script).toContain('scripts.build.build_release')
    expect(script).toContain('scripts.build.check_runtime_deps')
    expect(script).toContain('--locked-environment')
    expect(script).toContain('constraints.txt')
    expect(script).toContain('NetConsoleBackend.exe')
    expect(script).toContain("'.venv', 'Scripts', 'python.exe'")
    expect(script).toContain("const workspaceRoot = basename(projectParent).toLowerCase() === 'worktrees'")
    expect(script).toContain("resolve(workspaceRoot, 'NetConsole', ...relative)")
    expect(script).toContain("'--release'")
    expect(script).toContain("['-m', 'scripts.build.build_metadata', '--package-version', V2_PRODUCT_VERSION]")
    expect(script).not.toContain('scripts.build.build_installer')
  })

  it('prepares V2 releases with type checking and Backend staging only', () => {
    const manifest = JSON.parse(readFileSync(resolve(appRoot, 'package.json'), 'utf8'))
    expect(manifest.scripts['package:prepare:v2-product'])
      .toBe('pnpm run typecheck && node scripts/package.mjs --v2-product')
    expect(manifest.scripts['package:prepare'])
      .toBe('pnpm run build:main && node scripts/package.mjs --v2-product')

    const packager = readFileSync(resolve(appRoot, 'scripts', 'package-v2-product.mjs'), 'utf8')
    expect(packager).toContain("'tsc'), ['--noEmit', '-p', 'tsconfig.json']")
    expect(packager).toContain("'package.mjs'), ['--v2-product']")
    expect(packager).not.toContain("'build.mjs'), []")
  })

  it('revalidates the frozen Backend archive when reusing a prepared directory', () => {
    const packager = readFileSync(resolve(appRoot, 'scripts', 'package-v2-product.mjs'), 'utf8')
    const backendPackager = readFileSync(resolve(appRoot, 'scripts', 'package.mjs'), 'utf8')

    expect(packager).toContain('verifyReusablePreparedBundle(options.preparedDir, expectedMetadata)')
    expect(packager).toContain("'--validate-v2-backend-archive'")
    expect(backendPackager).toContain("args[0] === '--validate-v2-backend-archive'")
    expect(backendPackager).toContain("scripts.build.clean_build_spec")
  })

  it('uses the independent V2 portable packaging entry', () => {
    expect(JSON.parse(readFileSync(resolve(appRoot, 'package.json'), 'utf8')).scripts['package:portable'])
      .toBe('node scripts/package-v2-product.mjs --target portable')
    expect(existsSync(resolve(appRoot, 'scripts', 'package-portable.mjs'))).toBe(false)
  })

  it('scans the packaged app for forbidden Qt runtime files', () => {
    const script = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8').toLowerCase()

    for (const marker of [
      'pyside2',
      'pyside6',
      'pyqt5',
      'pyqt6',
      'shiboken2',
      'shiboken6',
      'qfluentwidgets',
      'qt[56]',
      'qtwebengineprocess.exe',
      'qt.conf',
      'sip.pyd',
      'qwindows.dll',
      'qwindowsd.dll',
    ]) {
      expect(script).toContain(marker)
    }
    expect(script).toContain('netconsole_electron_smoke_test'.toLowerCase())
  })

  it('runs the packaged Electron smoke only in a managed workspace test root', () => {
    const script = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8')

    expect(script).toContain("from './dev-runtime.mjs'")
    expect(script).toContain("const { root: smokeRoot } = createIsolatedRuntime(undefined, '', 'electron-package-smoke')")
    expect(script).toContain('const smokeDataRoot = smokeRoot')
    expect(script).toContain('NETCONSOLE_DATA_ROOT: smokeDataRoot')
    expect(script).toContain("NETCONSOLE_RUNTIME_MODE: 'test'")
    expect(script).toContain("NETCONSOLE_STORAGE_MODE: 'isolated_test'")
    expect(script).toContain("writeIsolatedRuntimeFailure(smokeRoot, 'package-smoke')")
    expect(script).toContain('cleanupIsolatedRuntime(smokeRoot)')
  })

  it('requires the packaged production feature baseline', () => {
    const script = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8')

    expect(script).toContain('requiredProductionFeatureIds')
    expect(script.match(/'capability\.devices\.connection_test'/g)).toHaveLength(1)
    expect(script.match(/'capability\.devices\.form_connection_test'/g)).toHaveLength(1)
    expect(script).toContain('capability.devices.collect')
    expect(script).toContain('module.online_mr_analysis')
    expect(script).toContain('capability.mesh.import')
    expect(script).toContain('capability.trackside_ap.wps_sync')
    expect(script).toContain('wpsSyncState.client_package !== wpsSyncExpected')
    expect(script).toContain('Electron 包生产功能基线关闭必要能力')
  })

  it('compares packaged build metadata with the actual Git HEAD', () => {
    const script = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8')

    expect(script).toContain('build-metadata.json')
    expect(script).toContain("['-C', projectRoot, 'rev-parse', 'HEAD']")
    expect(script).toContain('metadata.build_dirty !== false')
    expect(script).toContain('frontend.git_commit_full')
    expect(script).toContain('PACKAGED_BACKEND_COMMIT=')
    expect(script).toContain('PACKAGED_FRONTEND_COMMIT=')
  })

  it('requires matching V2 versions and denies the old frozen Backend entry', () => {
    const script = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8')

    expect(script).toContain('metadata.product_version !== V2_PRODUCT_VERSION')
    expect(script).toContain('metadata.backend?.version !== product.version')
    expect(script).toContain('metadata.renderer?.version !== product.version')
    expect(script).toContain('NETCONSOLE_V2_BACKEND_REQUIRES_PRODUCT_COMMAND')
  })

  it('requires runtime-versioned NOTICE and a strict CycloneDX SBOM', () => {
    const script = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8').toLowerCase()

    expect(script).toContain('open_source_notices.json')
    expect(script).toContain('third_party_components.md')
    expect(script).toContain('sbom.cdx.json')
    expect(script).toContain('electron')
    expect(script).toContain('chromium')
    expect(script).toContain('node.js')
    expect(script).toContain('cygwin runtime')
    expect(script).toContain('iperf3 windows x64 cygwin dynamic-auth')
    expect(script).toContain('openssl runtime (iperf3 bundle)')
    expect(script).toContain('zlib runtime (iperf3 bundle)')
    expect(script).toContain('electron_run_as_node')
    expect(script).toContain('license.electron.txt')
    expect(script).toContain('licenses.chromium.html')
    expect(script).toContain('bom-ref')
    expect(script).toContain('purl')
    expect(script).toContain('unknown')
    expect(script).toContain('pyinstaller-artifact-inventory.json')
    expect(script).toContain('pyinstaller-approved-distributions.json')
    expect(script).toContain('netconsole.pyinstaller-artifact-inventory.v1')
    expect(script).toContain('netconsole.pyinstaller-approved-distributions.v1')
    expect(script).toContain('pyinstaller_copying.txt')
    expect(script).toContain('pyinstaller_hooks_contrib_license.txt')
    expect(script).toContain('netconsolebackend.exe')
    expect(script).toContain("'tzdata'")
    expect(script).toContain('zoneinfofiles.length !== 604')
    expect(script).toContain('tzdata/zoneinfo/asia/shanghai')
    expect(script).toContain('tzdata/zoneinfo/utc')
    expect(script).toContain('tzdata/zoneinfo/europe/bucharest')
    expect(script).toContain('tzdata/zoneinfo/america/new_york')
    expect(script).toContain('tzdata/zoneinfo/tzdata.zi')
    expect(script).toContain('tzdata/zoneinfo/zone1970.tab')
  })

  it('pins the approved iPerf3 3.21 dynamic-auth asset and licenses', () => {
    const script = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8').toLowerCase()

    expect(script).toContain('iperf-3.21-win64-dynamic-auth.zip')
    expect(script).toContain('0d3ac723df5cc7b2ab1851fe9441c14291c6583b6acf8ef81dabee73c145c2eb')
    for (const name of ['iperf3.exe', 'cygwin1.dll', 'cygcrypto-3.dll', 'cygz.dll']) {
      expect(script).toContain(name)
    }
    for (const name of ['ar51an_apache-2.0.txt', 'iperf3_license.txt', 'gpl-3.0.txt', 'cygwin_lgpl-3.0.txt', 'openssl_apache-2.0.txt', 'zlib_license.txt']) {
      expect(script).toContain(name)
    }
    expect(script).toContain('cygwin-3.6.7-1-src.tar.xz')
    expect(script).toContain('corresponding_source.md')
  })

  it('pins the actual patched fping build and Cygwin corresponding source', () => {
    const script = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8').toLowerCase()

    expect(script).toContain('v5.5-ground-heartbeat')
    expect(script).toContain('cygwin_icmp_compat.patch')
    expect(script).toContain('build_recipe.md')
    expect(script).toContain('cygwin-3.6.9-1-src.tar.xz')
    expect(script).toContain('gpl-3.0.txt')
  })

  it('rejects duplicate, incomplete, tampered, or missing local tool provenance', () => {
    const script = resolve(appRoot, 'scripts', 'package-smoke.mjs')
    const source = resolve(appRoot, '..', '..', 'resources', 'tools', 'windows-x64')
    const mutations: Array<(root: string) => void> = [
      (root) => rewriteProvenance(root, 'iperf3', (payload) => {
        payload.files.unshift({ ...payload.files[0] })
      }),
      (root) => rewriteProvenance(root, 'iperf3', (payload) => {
        payload.files[0].version = '999'
      }),
      (root) => rewriteProvenance(root, 'iperf3', (payload) => {
        payload.unapproved = true
      }),
      (root) => rewriteProvenance(root, 'iperf3', (payload) => {
        payload.upstream_sources[2] = { name: 'OpenSSL Cygwin Runtime' }
      }),
      (root) => unlinkSync(resolve(root, 'fping', 'README.txt')),
    ]

    for (const mutate of mutations) {
      const temporary = mkdtempSync(join(tmpdir(), 'netconsole-electron-tool-guard-'))
      const toolRoot = resolve(temporary, 'windows-x64')
      try {
        cpSync(source, toolRoot, { recursive: true })
        mutate(toolRoot)
        const result = spawnSync(
          process.execPath,
          [script, '--validate-tool-root', toolRoot],
          { cwd: appRoot, encoding: 'utf8' },
        )
        expect(result.status, result.stdout + result.stderr).not.toBe(0)
      } finally {
        rmSync(temporary, { recursive: true, force: true })
      }
    }
  })

  it('validates the packaged device inventory command profile', () => {
    const script = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8')

    expect(script).toContain('device_command_profiles.json')
    expect(script).toContain('2026.07.device-command-profiles.v1')
    expect(script).toContain('device.inventory.collect')
    for (const command of [
      'screen-length disable',
      'display current-configuration | include sysname',
      'display version',
      'display device',
      'display device manuinfo',
      'display boot-loader',
      'display interface',
      'display transceiver interface',
      'display transceiver manuinfo interface',
      'display transceiver diagnosis interface',
      'display lldp neighbor-information list',
      'display lldp neighbor-information verbose',
    ]) {
      expect(script).toContain(command)
    }
  })
})

function rewriteProvenance(
  root: string,
  tool: 'iperf3' | 'fping',
  mutate: (payload: any) => void,
) {
  const path = resolve(root, tool, 'SOURCE_PROVENANCE.json')
  const payload = JSON.parse(readFileSync(path, 'utf8'))
  mutate(payload)
  writeFileSync(path, `${JSON.stringify(payload, null, 2)}\n`, 'utf8')
}
