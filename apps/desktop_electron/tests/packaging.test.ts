import { cpSync, existsSync, mkdtempSync, readFileSync, rmSync, unlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { spawnSync } from 'node:child_process'

import { describe, expect, it } from 'vitest'
// @ts-expect-error The packaging entry is an executable .mjs script without a declaration file.
import { parseV2ProductArgs } from '../scripts/package-v2-product.mjs'

const appRoot = resolve(import.meta.dirname, '..')
const versionSource = readFileSync(
  resolve(appRoot, '..', '..', 'src', 'netconsole', 'core', 'version.py'),
  'utf8',
)
const appVersion = versionSource.match(/^APP_VERSION\s*=\s*["']v?([^"']+)["']/m)?.[1]

describe('Electron-only packaging', () => {
  it('accepts the pnpm argument separator for the V2 prepared-dir entry', () => {
    const preparedDir = process.platform === 'win32' ? 'D:/prepared' : '/tmp/prepared'

    expect(parseV2ProductArgs(['--', '--target', 'portable', '--prepared-dir', preparedDir])).toEqual({
      target: 'portable',
      preparedDir,
    })
  })

  it('packages the managed backend and preserves user data on uninstall', () => {
    const packageJson = JSON.parse(readFileSync(resolve(appRoot, 'package.json'), 'utf8'))

    expect(appVersion).toBeDefined()
    expect(packageJson.scripts.package).toBe('pnpm run package:v2-product:dual')
    expect(packageJson.scripts['package:full']).toBe('node scripts/build-edition-installer.mjs full')
    expect(packageJson.scripts).not.toHaveProperty('package:all')
    expect(packageJson.scripts).not.toHaveProperty('package:customer')
    expect(packageJson.scripts['package:portable']).toBe('node scripts/package-v2-product.mjs --target portable')
    expect(packageJson.scripts).not.toHaveProperty('package:legacy')
    expect(packageJson.scripts['smoke:package'])
      .toBe('pnpm run package:v2-product:dual && node scripts/package-smoke.mjs --v2-product')
    const smokeScript = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8')
    expect(smokeScript).toContain("process.argv.includes('--v2-product')")
    expect(smokeScript).toContain("'NetConsoleV2.exe'")
    expect(smokeScript).toContain('validateV2ProductBuildMetadata()')
    expect(packageJson.build.productName).toBe(`NetConsole v${appVersion} by wxj`)
    expect(packageJson.build.win.executableName).toBe('NetConsole')
    expect(packageJson.build.electronDist).toBe('node_modules/electron/dist')
    expect(packageJson.build.extraResources).toContainEqual({
      from: 'dist/package-resources/backend',
      to: 'backend',
    })
    expect(packageJson.build.extraResources).toContainEqual({
      from: '../../resources/branding',
      to: 'branding',
      filter: ['netconsole.ico', 'netconsole.png'],
    })
    expect(packageJson.build.extraResources).toContainEqual({
      from: 'dist/native',
      to: 'native',
      filter: ['netconsole-elevated-launcher.exe'],
    })
    expect(packageJson.build.win.icon).toBe('../../resources/branding/netconsole.ico')
    expect(packageJson.build.nsis.installerIcon).toBe('../../resources/branding/netconsole.ico')
    expect(packageJson.build.nsis.uninstallerIcon).toBe('../../resources/branding/netconsole.ico')
    expect(packageJson.build.nsis.installerHeaderIcon).toBe('../../resources/branding/netconsole.ico')
    expect(packageJson.build.nsis.deleteAppDataOnUninstall).toBe(false)
    expect(packageJson.build.nsis.perMachine).toBe(true)
    expect(packageJson.build.nsis.include).toBe('build/installer-data-root.nsh')
    expect(packageJson.build.nsis.unicode).toBe(true)
    expect(packageJson.build.win.target[0]).toEqual({ target: 'nsis', arch: ['x64'] })
  })

  it('builds a unique commit-named installer through the final EXE gate', () => {
    const packageJson = JSON.parse(readFileSync(resolve(appRoot, 'package.json'), 'utf8'))
    const launcher = readFileSync(resolve(appRoot, 'scripts', 'build-edition-installer.mjs'), 'utf8')
    const builder = readFileSync(resolve(appRoot, '..', '..', 'scripts', 'build', 'build_edition_installers.py'), 'utf8')
    const baseBuilder = readFileSync(resolve(appRoot, '..', '..', 'scripts', 'build', 'build_installer.py'), 'utf8')

    expect(packageJson.scripts.package).toBe('pnpm run package:v2-product:dual')
    expect(launcher).toContain('scripts.build.build_edition_installers')
    expect(launcher).toContain("resolve(projectRoot, 'src')")
    expect(launcher).toContain('`${sourceRoot}${delimiter}${env.PYTHONPATH}`')
    expect(launcher).toContain('{ cwd: projectRoot, env, stdio: \'inherit\' }')
    expect(builder).toContain('NETCONSOLE_PNPM_PATH')
    expect(builder).toContain('_resolve_pnpm_command()')
    expect(builder).toContain('NetConsole-{label}-{app_version}.{build_number}-{short}-x64-setup.exe')
    expect(builder).toContain('electron-builder')
    expect(builder).toContain('--config.win.artifactName=')
    expect(baseBuilder).toContain('SubType = NSIS-3 Unicode')
    expect(baseBuilder).toContain('InstallerGitCommit')
    expect(baseBuilder).toContain('installer_policy_source_sha256')
    expect(baseBuilder).toContain('real_windows_install_status')
  })

  it('lets the direct Windows packaging entry use and release the locked Corepack pnpm shim', () => {
    const script = readFileSync(
      resolve(appRoot, '..', '..', 'scripts', 'build', 'package_windows.ps1'),
      'utf8',
    )

    expect(script).toContain('function Resolve-PnpmCommand')
    expect(script).toContain('corepack.cmd')
    expect(script).toContain('pnpm@$script:CorepackPnpmVersion')
    expect(script).toContain('$env:NETCONSOLE_PNPM_PATH = $pnpmPath')
    expect(script).toContain('package-tool-shim-')
    expect(script).toContain('Remove-Item -LiteralPath $resolvedShimRoot -Recurse -Force')
  })

  it('adds a separate, validated business-data-root page to the existing NSIS installer', () => {
    const script = readFileSync(resolve(appRoot, 'build', 'installer-data-root.nsh'), 'utf8')

    expect(script).toContain('Page custom NetConsoleInstallModePageCreate NetConsoleInstallModePageLeave')
    expect(script).toContain('Page custom NetConsoleDataRootPageCreate NetConsoleDataRootPageLeave')
    expect(script).toContain('!ifndef BUILD_UNINSTALLER')
    expect(script).toContain('选择 NetConsole 数据存放位置')
    expect(script).toContain('NetConsoleRefreshInstallModeDescription')
    expect(script).toContain('NetConsoleRefreshDataRootPageText')
    expect(script).toContain('NetConsoleInstallModeReuseClicked')
    expect(script).toContain('NetConsoleInstallModeFreshClicked')
    expect(script).toContain('NetConsoleInstallModeMigrateClicked')
    expect(script).toContain('沿用已有数据（推荐）')
    expect(script).toContain('全新安装')
    expect(script).toContain('迁移已有数据（高级）')
    expect(script).not.toContain('沿用已有数据（推荐，REUSE_EXISTING_DATA）')
    expect(script).not.toContain('全新安装（FRESH_CLEAN_INSTALL）')
    expect(script).not.toContain('迁移已有数据（高级，MIGRATE_EXISTING_DATA）')
    expect(script).toContain('NetConsoleDataRootPageModeLabel')
    expect(script).toContain('NetConsoleDataRootPageSourceLabel')
    expect(script).toContain('EnableWindow $NetConsoleDataRootInput 0')
    expect(script).toContain('NetConsoleDataRootBrowseButton')
    expect(script).toContain('NetConsole v${NETCONSOLE_INSTALLER_APP_VERSION}')
    expect(script).toContain('GetDriveTypeW')
    expect(script).toContain('优先非系统盘，C 盘也可用')
    expect(script).not.toContain('禁止将业务数据存放在系统盘')
    expect(script).not.toContain('当前配置禁止将业务数据存放在系统盘')
    expect(script).toContain('REUSE_EXISTING_DATA')
    expect(script).toContain('FRESH_CLEAN_INSTALL')
    expect(script).toContain('MIGRATE_EXISTING_DATA')
    expect(script).toContain('site_registry.json')
    expect(script).toContain('--mode reuse')
    expect(script).toContain('--mode clean-install')
    expect(script).toContain('NORMAL_UNINSTALL')
    expect(script).toContain('CLEAN_UNINSTALL')
    expect(script).toContain('NetConsoleDataRootChanged')
    expect(script).toContain('--migrate-data-root')
    expect(script).toContain('--validate-data-root')
    expect(script).toContain('--diagnostic-log-path')
    expect(script).toContain('--diagnostic-id')
    expect(script).toContain('NetConsoleBackendDiagnosticLogPath')
    expect(script).toContain('NetConsoleInstallerDiagnosticId')
    expect(script).toContain('NetConsolePreflightExistingDataRoot')
    expect(script).toContain('NetConsolePrepareProgramInstallTransaction')
    expect(script).toContain('NetConsoleRollbackProgramInstallTransaction')
    expect(script).toContain('NetConsoleCheckProgramDirectoryHasEntries')
    expect(script).toContain('NetConsoleCheckProgramDirectoryIdentity')
    expect(script).toContain('NetConsoleProgramDirectoryIsNetConsole')
    expect(script).toContain('result=non-netconsole-directory')
    expect(script).toContain('program=unchanged')
    expect(script).toContain('NSIS may create an empty $INSTDIR')
    expect(script).toContain('SetOutPath "$TEMP"')
    expect(script).toContain('Rename "$INSTDIR" "$NetConsoleProgramBackupRoot"')
    expect(script).toContain('Rename "$NetConsoleProgramBackupRoot" "$INSTDIR"')
    expect(script).toContain('IfErrors NetConsoleProgramBackupFailed NetConsoleProgramBackedUp')
    expect(script).toContain('IfErrors NetConsoleRollbackFailed NetConsoleRollbackRestored')
    expect(script).toContain('COMMITTED_BACKUP_RETAINED')
    expect(script).toContain('保护非程序文件')
    const commitSection = script.slice(script.indexOf('Delete "$NetConsoleProgramMarkerPath"'))
    expect(commitSection).not.toContain('RMDir /r "$NetConsoleProgramBackupRoot"')
    const prepareIndex = script.indexOf('Function NetConsolePrepareProgramInstallTransaction')
    const prepareMoveIndex = script.indexOf('Rename "$INSTDIR" "$NetConsoleProgramBackupRoot"')
    const prepareOutputIndex = script.indexOf('SetOutPath "$TEMP"', prepareIndex)
    expect(prepareOutputIndex).toBeGreaterThan(prepareIndex)
    expect(prepareOutputIndex).toBeLessThan(prepareMoveIndex)
    expect(script).toContain('.netconsole-install-backup-')
    expect(script).toContain('.netconsole-installer-new-')
    expect(script).toContain('program=unchanged')
    expect(script).toContain('failed-old-program-preserved-as-backup')
    expect(script).toContain('IfSilent NetConsoleSilentPreflight NetConsoleInteractiveInstallerInit')
    expect(script).toContain('--collect-host-profile')
    expect(script).toContain('--set-runtime-performance-mode')
    expect(script).toContain('${If} $NetConsoleEnvironmentDataRoot != "$NetConsoleDataRoot"')
    expect(script).toContain('IfFileExists "$NetConsoleExistingDataRoot\\." NetConsoleMigrationSourceAvailable')
    expect(script).toContain('NetConsoleMigrationSourceAvailable:')
    expect(script).not.toContain('StrCmp "$NetConsoleEnvironmentDataRoot" "$NetConsoleDataRoot" +2 0')
    expect(script).not.toContain('IfFileExists "$NetConsoleExistingDataRoot\\." +2 0')
    expect(script).toContain('StrCpy $NetConsolePerformanceMode "standard"')
    expect(script).not.toContain('NetConsoleRuntimeModePageCreate')
    expect(script).not.toContain('NetConsoleRuntimeModePageLeave')
    expect(script).not.toContain('NetConsoleRuntimeModeStandard')
    expect(script).not.toContain('NetConsoleRuntimeModeUnattended')
    expect(script).not.toContain('server_unattended')
    expect(script).not.toContain('服务器 / 无人值守优先')
    expect(script).not.toContain('Microsoft Windows NT\\CurrentVersion") "ProductName"')
    expect(script).toContain('Clean install initializes only the independently selected target')
    expect(script).toContain('Backend 数据根初始化或兼容性校验失败')
    expect(script).toContain('Function NetConsoleDataRootCheckEntries')
    expect(script).toContain('FindFirst $NetConsoleDataRootFindHandle $NetConsoleDataRootFindName "$NetConsoleDataRoot\\*"')
    expect(script).toContain('FindNext $NetConsoleDataRootFindHandle $NetConsoleDataRootFindName')
    expect(script).toContain('StrCmp $NetConsoleDataRootFindName "."')
    expect(script).toContain('StrCmp $NetConsoleDataRootFindName ".."')
    expect(script).toContain('StrCmp $NetConsoleDataRootFindName ".netconsole-installer-write-test.tmp"')
    expect(script).toContain('StrCmp $NetConsoleDataRootFindName ".netconsole-installer-rename-test.tmp"')
    expect(script).not.toContain('StrCpy $NetConsoleDataRoot "$NetConsoleDataRoot\\NetConsoleData"')
    expect(script).not.toContain('是否在其中创建 NetConsoleData 子目录')

    const dataPage = script.slice(
      script.indexOf('Function NetConsoleDataRootPageCreate'),
      script.indexOf('Function NetConsoleBrowseDataRoot'),
    )
    expect(dataPage).not.toContain('NETCONSOLE_INSTALLER_BUILD_ID')
    expect(dataPage).not.toContain('NETCONSOLE_INSTALLER_GIT_SHORT')
    expect(dataPage).not.toContain('NETCONSOLE_INSTALLER_BUILD_TIME')

    const leaveFunction = script.slice(script.indexOf('Function NetConsoleDataRootPageLeave'))
    const locationIndex = leaveFunction.indexOf('Call NetConsoleValidateDataRootLocation')
    const classifyIndex = leaveFunction.indexOf('Call NetConsoleDataRootCheckEntries')
    const probeIndex = leaveFunction.indexOf('Call NetConsoleRunDataRootProbe')
    const preflightIndex = leaveFunction.indexOf('Call NetConsolePreflightExistingDataRoot')
    const transactionIndex = leaveFunction.indexOf('Call NetConsolePrepareProgramInstallTransaction')
    expect(locationIndex).toBeGreaterThan(-1)
    expect(classifyIndex).toBeGreaterThan(-1)
    expect(probeIndex).toBeGreaterThan(classifyIndex)
    expect(preflightIndex).toBeGreaterThan(probeIndex)
    expect(transactionIndex).toBeGreaterThan(preflightIndex)
    expect(leaveFunction.slice(probeIndex)).not.toContain('Call NetConsoleDataRootCheckEntries')
    const locationFunction = script.slice(
      script.indexOf('Function NetConsoleValidateDataRootLocation'),
      script.indexOf('Function NetConsoleDataRootCheckEntries'),
    )
    expect(locationFunction).toContain("System::Call 'kernel32::GetDriveTypeW(w r1)i.r2'")
    expect(locationFunction).not.toContain("System::Call 'kernel32::GetDriveTypeW(w r0)i.r1'")
    expect(locationFunction).toContain('Call NetConsoleNormalizeDataRootPath')
    expect(locationFunction).not.toContain('GetFullPathName $NetConsoleDataRootNormalized')
    const normalizer = script.slice(
      script.indexOf('Function NetConsoleNormalizeDataRootPath'),
      script.indexOf('Function NetConsoleDataRootCheckEntries'),
    )
    expect(normalizer).toContain("kernel32::GetFullPathNameW")
    expect(normalizer).toContain('${NSIS_MAX_STRLEN}')
    expect(normalizer).toContain('NC_PATH_NOT_ABSOLUTE')
    expect(normalizer).toContain('NC_PATH_INVALID_CHARACTER')
    expect(normalizer).not.toContain('GetFullPathName $NetConsoleDataRootNormalized')
    expect(script).toContain('GetDriveTypeW accepts a root path such as E:\\, never E:\\NetConsoleData')
    expect(script).toContain('DataRoot selected path: $NetConsoleDataRoot')
    expect(script).toContain('DataRoot normalized path: $NetConsoleDataRootNormalized')
    expect(script).toContain('DataRoot drive root: $NetConsoleDataRootDriveRoot')
    expect(script).toContain('DataRoot GetDriveTypeW: $NetConsoleDataRootDriveType')
    expect(script).toContain('DataRoot existing entry: $NetConsoleDataRootFindName')
    expect(script).toContain('目录包含现有普通文件')
    expect(script).not.toContain('所选目录非空且不是已识别的 NetConsole 数据根')
    expect(script).toContain('!macro customHeader')
    expect(script).toContain('VIAddVersionKey /LANG=1033 "InstallerGitCommit"')
    expect(script).toContain('VIAddVersionKey /LANG=1033 "InstallerBuildId"')
    expect(script).toContain('VIAddVersionKey /LANG=1033 "InstallerPolicySHA256"')
    expect(script).toContain('netconsole-installer-build.json')
    expect(script).toContain('netconsole-installer-data-root.nsh')
    expect(script).toContain('NetConsole v${NETCONSOLE_INSTALLER_APP_VERSION} · ${NETCONSOLE_INSTALLER_EDITION} 安装器')
    expect(script).toContain('WriteRegStr HKLM "Software\\NetConsole" "DataRoot"')
    expect(script).not.toContain('DeleteRegKey HKLM "Software\\NetConsole"')
  })

  it('probes rename support with a unique file inside the selected data root', () => {
    const script = readFileSync(resolve(appRoot, 'build', 'installer-data-root.nsh'), 'utf8')
    const probeFunction = script.slice(
      script.indexOf('Function NetConsoleRunDataRootProbe'),
      script.indexOf('Function NetConsoleDataRootPageLeave'),
    )
    const closeIndex = script.indexOf('FileClose $0')
    const renameIndex = script.indexOf('MoveFileExW(w "$NetConsoleDataRootProbeSource", w "$NetConsoleDataRootProbeTarget"')

    expect(script).toContain('.netconsole-install-probe-$NetConsoleDataRootProbePid-$NetConsoleDataRootProbeTick.tmp')
    expect(script).toContain('GetCurrentProcessId')
    expect(script).toContain('GetTickCount')
    expect(script).toContain('FlushFileBuffers')
    expect(script).toContain('NetConsole-install-probe-v1')
    expect(closeIndex).toBeGreaterThan(-1)
    expect(renameIndex).toBeGreaterThan(closeIndex)
    expect(script).toContain('FileRead $0 $NetConsoleDataRootProbeActual')
    expect(script).toContain('Delete "$NetConsoleDataRootProbeTarget"')
    expect(script).toContain('错误来源：$NetConsoleDataRootProbeErrorSource')
    expect(script).toContain('错误码：$NetConsoleDataRootProbeErrorCode')
    expect(script).toContain('目录不可写（访问被拒绝）')
    expect(script).toContain('临时探测文件正在被其他程序占用')
    expect(script).toContain('文件系统不支持同目录文件重命名')
    expect(script).not.toContain('StrCpy $NetConsoleDataRootProbeSource "$NetConsoleDataRoot\\.netconsole-installer-write-test.tmp"')
    expect(script).not.toContain('StrCpy $NetConsoleDataRootProbeTarget "$NetConsoleDataRoot\\.netconsole-installer-rename-test.tmp"')
    expect(script).not.toContain('Delete "$NetConsoleDataRoot\\.netconsole-installer-write-test.tmp"')
    expect(script).not.toContain('Delete "$NetConsoleDataRoot\\.netconsole-installer-rename-test.tmp"')
    expect(script).not.toContain('Rename "$NetConsoleDataRoot"')
    expect(script).not.toContain('MoveFileExW(w "$NetConsoleDataRoot"')
    expect(probeFunction).not.toContain('$TEMP')
    expect(probeFunction).not.toContain('$PLUGINSDIR')
  })

  it('resolves the packaged executable from the Electron Builder contract', () => {
    const script = resolve(appRoot, 'scripts', 'package-smoke.mjs')
    const packageJsonPath = resolve(appRoot, 'package.json')
    const configured = spawnSync(
      process.execPath,
      [script, '--resolve-windows-executable', packageJsonPath],
      { cwd: appRoot, encoding: 'utf8' },
    )

    expect(configured.status, configured.stdout + configured.stderr).toBe(0)
    expect(configured.stdout.trim()).toBe('NetConsole.exe')

    const temporary = mkdtempSync(join(tmpdir(), 'netconsole-electron-package-contract-'))
    const invalidPackageJsonPath = resolve(temporary, 'package.json')
    try {
      writeFileSync(invalidPackageJsonPath, JSON.stringify({ build: { win: {} } }), 'utf8')
      const missing = spawnSync(
        process.execPath,
        [script, '--resolve-windows-executable', invalidPackageJsonPath],
        { cwd: appRoot, encoding: 'utf8' },
      )

      expect(missing.status, missing.stdout + missing.stderr).not.toBe(0)
      expect(missing.stderr).toContain('build.win.executableName')
    } finally {
      rmSync(temporary, { recursive: true, force: true })
    }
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
    expect(script).toContain("['-m', 'scripts.build.build_metadata', '--package-version', version]")
    expect(script).not.toContain('scripts.build.build_installer')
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

  it('requests the frozen Backend ground unattended status with packaged tzdata', () => {
    const script = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8')

    expect(script).toContain('validateFrozenTimezoneResources')
    expect(script).toContain('validateFrozenGroundUnattendedStatus')
    expect(script).toContain("PYTHONTZPATH: ''")
    expect(script).toContain('/api/rail-transit/ground-unattended/status')
    expect(script).toContain("payload?.timezone !== 'Asia/Shanghai'")
    expect(script).not.toContain("edition !== 'customer'")
    expect(script).not.toContain("edition === 'customer'")
    expect(script).toContain('for (let attempt = 1; attempt <= 2; attempt += 1)')
    expect(script).toContain('assertLoopbackPortReleased')
    expect(script).toContain('ground unattended status HTTP 200')
  })

  it('prepares MESH context and verifies duplicate-safe archive imports through the frozen Backend', () => {
    const script = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8')

    expect(script).toContain('/api/device-management/groups')
    expect(script).toContain('/api/device-management/devices')
    expect(script).toContain('列车34-MR-CT')
    expect(script).toContain('列车34-MR-CW')
    expect(script).toContain('/api/rail-transit/mesh-analysis/profiles')
    expect(script).toContain('/api/rail-transit/mesh-analysis/import-context/prepare')
    expect(script).toContain('firstPrepare.created_count !== createdProfileCount')
    expect(script).toContain('createdProfileCount < 2')
    expect(script).toContain('secondPrepare.created_count !== 0')
    expect(script).toContain('/api/rail-transit/mesh-analysis/import-preview')
    expect(script).toContain('/api/online-mr/tasks/')
    expect(script).toContain('/api/tasks/')
    expect(script).toContain('new Set(importItems.map((item) => item.member_id)).size !== 4')
    expect(script).toContain("item.original_name !== 'meshlog.log'")
    expect(script).toContain('2026_07_27_1meshlog.log')
    expect(script).toContain('2026_07_28_1meshlog.log')
    expect(script).toContain('2026_07_28_2meshlog.log')
    expect(script).toContain('2026_07_29_1meshlog.log')
    expect(script).toContain("duplicateProfileState?.duplicate_status !== 'duplicate_same_mr'")
    expect(script).toContain('sessionsAfterDuplicate.total !== 4')
    expect(script).toContain('MESH import context idempotency, four duplicate basenames, duplicate-safe archive naming')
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
    expect(script).toContain('/api/features')
    expect(script).toContain('effectiveWpsSync.visible !== effectiveWpsExpected')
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

  it('guards Python, Electron, productName, and packaged versions as one contract', () => {
    const script = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8')

    expect(script).toContain('APP_VERSION')
    expect(script).toContain('packageJson?.version')
    expect(script).toContain('packageJson?.build?.productName')
    expect(script).toContain('metadata?.app_version')
    expect(script).toContain('VERSION_CONSISTENCY=PASS')
    expect(script).toContain('Python APP_VERSION、Electron package.json version、productName 和包内 app_version 不一致')
  })

  it('verifies the frozen health response and runtime logs use the same packaged identity', () => {
    const script = readFileSync(resolve(appRoot, 'scripts', 'package-smoke.mjs'), 'utf8')

    expect(script).toContain('/api/health')
    expect(script).toContain('health?.backend_commit !== metadata.backend_commit')
    expect(script).toContain('health?.frontend_commit !== frontend.git_commit_full')
    expect(script).toContain('health?.packaged_dirty !== false')
    expect(script).toContain('validatePackagedRuntimeIdentityLogs(smokeDataRoot)')
    expect(script).toContain("resolve(dataRoot, 'runtime', 'logs', 'electron.log')")
    expect(script).toContain("resolve(dataRoot, 'runtime', 'logs', 'app.log')")
    expect(script).toContain('ELECTRON_BUILD_IDENTITY')
    expect(script).toContain('BUILD_IDENTITY')
    expect(script).toContain('electronIdentityLines.length !== 1')
    expect(script).toContain('backendIdentityLines.length !== 1')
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

describe('Local Windows packaging launcher', () => {
  const repositoryRoot = resolve(appRoot, '..', '..')
  const cmdPath = resolve(repositoryRoot, '一键打包安装包.cmd')
  const cmdBytes = readFileSync(cmdPath)
  const cmd = cmdBytes.toString('utf8')
  const localScript = readFileSync(resolve(repositoryRoot, 'scripts', 'build', 'package_local.ps1'), 'utf8')
  const formalScript = readFileSync(resolve(repositoryRoot, 'scripts', 'build', 'package_windows.ps1'), 'utf8')

  it('uses the launcher directory and preserves the real exit code', () => {
    expect(cmd).toContain('%~dp0')
    expect(cmd).toContain('chcp 65001')
    expect(cmd).toContain('package_local.ps1')
    expect(cmd).toContain('%*')
    expect(cmd).toContain('%ERRORLEVEL%')
    expect(cmd).toContain('pause')
    expect(cmd).toContain('exit /b %EXIT_CODE%')
    expect(cmd).toContain('打包完成')
    expect(cmd).toContain('打包失败')
  })

  it('uses cmd.exe-safe UTF-8 text with CRLF line endings', () => {
    const attributes = readFileSync(resolve(repositoryRoot, '.gitattributes'), 'utf8')

    expect(attributes).toContain('*.cmd text eol=crlf')
    expect(cmdBytes.subarray(0, 3).equals(Buffer.from([0xef, 0xbb, 0xbf]))).toBe(false)
    expect(cmd.startsWith('@echo off\r\n')).toBe(true)
    expect(cmd.replaceAll('\r\n', '')).not.toContain('\n')
  })

  it('supports Full-only and preflight selections without a second builder', () => {
    expect(localScript).toContain('[ValidateSet("full", "preflight")]')
    expect(localScript).toContain('[string]$Edition = "full"')
    expect(localScript).toContain('package_windows.ps1')
    expect(localScript).toContain('Tee-Object -FilePath $ChildLogPath -Append')
    expect(localScript).toContain('Add-Content -LiteralPath $logPath -Encoding UTF8')
    expect(localScript).toContain('-PreflightOnly')
    expect(localScript).toContain('Get-ExpectedEditions')
    expect(localScript).toContain('package-logs')
    expect(localScript).not.toContain('package:legacy')
    expect(localScript).not.toContain('electron-builder')
    expect(formalScript).toContain('[ValidateSet("full")]')
    expect(formalScript).toContain('[string]$Edition = "full"')
    expect(formalScript).toContain('$packageScript = "package:full"')
    expect(localScript).toContain('"-Edition",')
    expect(formalScript).toContain('[switch]$NoOpenOutput')
  })

  it('does not accept retired customer password inputs', () => {
    expect(localScript).not.toContain('Read-CustomerPassword')
    expect(localScript).not.toContain('Read-Host')
    expect(localScript).not.toContain('CUSTOMER_UNLOCK_PASSWORD')
    expect(localScript).not.toContain('--password')
    expect(localScript).not.toContain('-Password')
    expect(formalScript).not.toContain('resolve_customer_unlock_password')
    expect(formalScript).not.toContain('CUSTOMER_PASSWORD_SOURCE=')
    expect(formalScript).not.toContain('CUSTOMER_BUILD_PREFLIGHT=PASS')
    expect(formalScript).not.toContain('构建客户版前必须设置 NETCONSOLE_CUSTOMER_UNLOCK_PASSWORD')
    expect(cmd).not.toContain('CUSTOMER_UNLOCK_PASSWORD')
  })

  it('keeps the formal preflight and concurrency gates', () => {
    expect(localScript).toContain('Global\\NetConsoleLocalInstallerBuild')
    expect(localScript).toContain('WaitOne(0)')
    expect(localScript).toContain('已有 NetConsole 打包任务正在运行')
    expect(localScript).toContain('status", "--porcelain"')
    expect(localScript).toContain('"@{upstream}"')
    expect(localScript).toContain('pip", "check"')
    expect(localScript).toContain('AvailableFreeSpace')
    expect(localScript).toContain('10GB')
    expect(formalScript).toContain('$PreflightOnly')
    expect(formalScript).toContain('$head -ne $upstream')
    expect(formalScript).toContain('node_modules\\electron\\install.js')
    expect(formalScript).toContain('node_modules\\electron\\dist\\electron.exe')
    expect(formalScript).toContain('Electron 分发目录恢复失败')
  })

  it('falls back to a process-local Corepack pnpm without changing the machine', () => {
    expect(localScript).toContain('CorepackPnpmVersion = "11.16.0"')
    expect(localScript).toContain('corepack.cmd')
    expect(localScript).toContain('dist\\_package_tool_shims')
    expect(localScript).toContain('package-tool-shim-')
    expect(localScript).toContain('pnpm@$script:CorepackPnpmVersion %*')
    expect(localScript).toContain('NETCONSOLE_PNPM_PATH')
    expect(localScript).toContain('[Environment]::SetEnvironmentVariable("PYTHONUTF8", "1", "Process")')
    expect(localScript).toContain('[Environment]::SetEnvironmentVariable("PYTHONIOENCODING", "utf-8", "Process")')
    expect(localScript).toContain('$originalBuildEnvironment[$environmentName]')
    expect(localScript).toContain('[Environment]::SetEnvironmentVariable("PATH", $originalProcessPath, "Process")')
    expect(localScript).toContain('Remove-Item -LiteralPath $resolvedShimRoot -Recurse -Force')
    expect(localScript).toContain('Remove-Item -LiteralPath $resolvedShimContainer -Force')
    expect(localScript).not.toContain('corepack enable')
    expect(localScript).not.toContain('npm install -g')
  })

  it('creates an atomic, self-contained release directory and summary', () => {
    expect(localScript).toContain('D:\\study\\NetConsole-Workspace\\release')
    expect(localScript).not.toContain('dist\\release')
    expect(localScript).not.toContain('C:\\NetConsoleRelease')
    expect(localScript).not.toContain('D:\\NetConsoleRelease')
    expect(localScript).toContain('.staging-')
    expect(localScript).toContain('Move-Item -LiteralPath $stagingRoot -Destination $finalRoot')
    expect(localScript).toContain('SHA256SUMS.txt')
    expect(localScript).toContain('BUILD_SUMMARY.json')
    expect(localScript).toContain('BUILD_SUMMARY.md')
    expect(localScript).toContain('artifact_sha256')
    expect(localScript).toContain('real_windows_install_status = "PENDING"')
    expect(localScript).toContain('server_installation_status = "PENDING"')
    expect(localScript).toContain('package_smoke = "PASS"')
    expect(localScript).toContain('$manifest.build_commit -ne $manifest.installer_git_commit')
    expect(localScript).toContain('$manifest.build_timestamp -ne $manifest.installer_build_time_utc')
    expect(localScript).toContain('自动构建和包内校验已通过；真实 Windows GUI 安装验收仍为 PENDING。')
    expect(localScript).toContain('explorer.exe')
    expect(localScript).toContain('Explorer 打开失败')
    expect(localScript).not.toContain('D:\\NetConsoleData')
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
