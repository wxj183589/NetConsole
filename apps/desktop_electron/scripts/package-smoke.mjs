import { spawn, spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:net'
import { basename, relative, resolve } from 'node:path'
import { isDeepStrictEqual } from 'node:util'
import { V2_PRODUCT_VERSION } from './build.mjs'
import { cleanupIsolatedRuntime, createIsolatedRuntime, writeIsolatedRuntimeFailure } from './dev-runtime.mjs'
import {
  assertProductionApIdentityStartupSmokeLogs,
  parsePackageApIdentityStartupSmoke,
} from './package-smoke-ap-identity.js'

const appRoot = resolve(import.meta.dirname, '..')
const projectRoot = resolve(appRoot, '..', '..')
const unpackedRoot = resolve(
  process.env.NETCONSOLE_V2_PRODUCT_UNPACKED_ROOT?.trim()
    || resolve(projectRoot, 'dist', 'electron-v2-product', 'win-unpacked'),
)
const buildEdition = String(process.env.NETCONSOLE_BUILD_EDITION || 'full').trim().toLowerCase()
const portablePackageSmoke = process.env.NETCONSOLE_PORTABLE_PACKAGE_SMOKE === '1'
const v2ProductPackageSmoke = process.argv.includes('--v2-product')
if (buildEdition !== 'full') {
  throw new Error(`NETCONSOLE_BUILD_EDITION 当前仅允许 full，当前为：${buildEdition}`)
}
const apIdentityStartupSmokeScenarios = parsePackageApIdentityStartupSmoke(
  process.env.NETCONSOLE_PACKAGE_AP_IDENTITY_STARTUP_SMOKE,
)
const qtPackagePrefixes = [
  'pyside2',
  'pyside6',
  'pyqt5',
  'pyqt6',
  'shiboken2',
  'shiboken6',
  'qfluentwidgets',
  'pyqt-fluent-widgets',
  'pyside2-fluent-widgets',
  'pyside6-fluent-widgets',
  'sip',
]
const qtBasenames = new Set([
  'qwindows.dll',
  'qwindowsd.dll',
  'qminimal.dll',
  'qminimald.dll',
  'qoffscreen.dll',
  'qoffscreend.dll',
  'qgif.dll',
  'qgifd.dll',
  'qico.dll',
  'qicod.dll',
  'qjpeg.dll',
  'qjpegd.dll',
  'qsvg.dll',
  'qsvgd.dll',
  'qsvgicon.dll',
  'qsvgicond.dll',
  'qtga.dll',
  'qtgad.dll',
  'qtiff.dll',
  'qtiffd.dll',
  'qwbmp.dll',
  'qwbmpd.dll',
  'qwebp.dll',
  'qwebpd.dll',
  'sip.pyd',
  'sip.dll',
  'sip.so',
  'qtwebengineprocess.exe',
  'qt.conf',
])
const qtLibraryPattern = /^(?:lib)?qt[56][a-z0-9_.-]*\.(?:dll|pyd|so|dylib)$/i
const qtPythonExtensionPattern = /^qt(?:core|gui|widgets|network|qml|quick|svg|webengine|webchannel|websockets|opengl|printsupport)\.(?:pyd|so)$/i
const qtTranslationPattern = /^qt(?:base|declarative|quickcontrols|webengine)?_[a-z0-9_-]+\.qm$/i
const requiredComponentNames = [
  'python',
  'electron',
  'chromium',
  'node.js',
  'fping',
  'iperf3 windows x64 cygwin dynamic-auth',
  'cjson (embedded in iperf3)',
  'cygwin runtime (fping bundle)',
  'cygwin runtime (iperf3 bundle)',
  'openssl runtime (iperf3 bundle)',
  'zlib runtime (iperf3 bundle)',
  'websockets',
  'tzdata',
  'pyinstaller',
  'pyinstaller-hooks-contrib',
]
const requiredProductionFeatureIds = [
  'capability.desktop_native_integration',
  'devices.securecrt_sessions',
  'module.ac',
  'module.command_reference',
  'module.config_collection',
  'module.devices',
  'module.file_management',
  'module.logs',
  'module.network_tools',
  'module.rail_transit',
  'module.system_settings',
  'network_tools.traffic',
  'online_mr.advanced_ping',
  'online_mr.analysis_fping_1s',
  'online_mr.analysis_link_details',
  'online_mr.collection_notes',
  'online_mr.iperf_test',
  'rail.online_mr_analysis',
  'rail.online_mr_collection',
  'module.fit_ap',
  'module.ac',
  'module.command_reference',
  'module.config_collection',
  'capability.config_collection.fetch',
  'capability.devices.connection_test',
  'capability.devices.form_connection_test',
  'module.devices',
  'capability.devices.collect',
  'capability.devices.desktop_actions',
  'capability.devices.export',
  'capability.devices.import',
  'capability.devices.write',
  'module.file_management',
  'capability.file_management.desktop_actions',
  'capability.file_management.download',
  'capability.file_management.remote',
  'module.task_center',
  'module.ground_unattended',
  'module.logs',
  'module.mesh_analysis',
  'capability.mesh.import',
  'capability.mesh.report_export',
  'module.network_tools',
  'module.online_mr_analysis',
  'capability.online_mr.parse',
  'module.online_mr',
  'capability.online_mr.report_export',
  'capability.rail_transit.task_control',
  'module.trackside_ap',
  'capability.trackside_ap.export',
  'capability.trackside_ap.plan',
  'capability.trackside_ap.plan_export',
  'capability.trackside_ap.plan_write',
  'capability.trackside_ap.wps_sync',
  'module.train_online',
  'capability.train_online.collect',
  'capability.train_online.history_export',
  'capability.train_online.mapping_export',
  'capability.train_online.mapping_import',
  'capability.train_online.mapping_write',
  'capability.train_online.refresh',
  'module.rail_base_data',
  'capability.rail_base_data.write',
  'module.system_settings',
  'mesh.generate_report',
]
const expectedPackagedPythonLicenses = {
  pyinstaller: {
    file: 'PYINSTALLER_COPYING.txt',
    sha256: 'dcf75fdb959db1e3b41c0f8505069d2ece781b5ec6b3d0a4d30975cfc6580245',
  },
  'pyinstaller-hooks-contrib': {
    file: 'PYINSTALLER_HOOKS_CONTRIB_LICENSE.txt',
    sha256: '91d0baaff00773038e72c0a1fc9d5d2d38706b7a2b9c04f34296608f931b9cd0',
  },
}
const expectedIperfFiles = {
  'iperf3.exe': '4aae5eee2b90c716d93bdc54c530a854596c92ff996859973b9f44e73799294e',
  'cygwin1.dll': '0ab76b4724499df54b75b7fa701788f1e77425ce65c8bca0a9f2120598bb8a70',
  'cygcrypto-3.dll': '3cfcab214b827485265c21f5c365af5055ee47ca507cc56a1422661288d51ea6',
  'cygz.dll': '827576482185c48ed3698454594260ee27ba32180127b8ba28c5ca68a867ce38',
}
const expectedIperfLicenseFiles = {
  'AR51AN_APACHE-2.0.txt': 'c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4',
  'CYGWIN_LGPL-3.0.txt': 'e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118',
  'CYGWIN_LINKING_EXCEPTION.txt': '794433752103cf4bbb4a84a1bdb8fbc150abb1762704bb35fecc9f7f820be984',
  'GPL-3.0.txt': '0ae0485a5bd37a63e63603596417e4eb0e653334fa6c7f932ca3a0e85d4af227',
  'IPERF3_LICENSE.txt': '6c6e9abd761ff429c11189cd93bdee5bff7e3591253bd614b253a5f4fd30cbe5',
  'OPENSSL_APACHE-2.0.txt': '7d5450cb2d142651b8afa315b5f238efc805dad827d91ba367d8516bc9d49e7a',
  'ZLIB_LICENSE.txt': 'e32ff4e00d9d94930537635291da39e7e612703334bf6fde8c7f1686fe8a45a2',
}
const expectedFpingFiles = {
  'fping.exe': '1d9758eb14e99123f5217020cbc19d8ecfd18a5a8afcd727e9b310c6edd53c1e',
  'cygwin1.dll': 'd5562774ec1475bd1dab84c5249b273e60cc53e6aa968981414a4d6a3f8e2bfd',
}
const expectedFpingLicenseFiles = {
  COPYING: '6051b27e4b4a648f7bc8b329024da53a6e95ce88fcf0ccc259c371a74b741757',
  'COPYING.LIB': '1a45b1d0a8603dfe2cfc644f9dab970b1762f92babe2aac6eb2f5d4572c4a680',
  'GPL-3.0.txt': '0ae0485a5bd37a63e63603596417e4eb0e653334fa6c7f932ca3a0e85d4af227',
  CYGWIN_LICENSE: '794433752103cf4bbb4a84a1bdb8fbc150abb1762704bb35fecc9f7f820be984',
  'CYGWIN_LICENSE_NOTE.txt': '39872eccdbdb5ed0952e2bf175532227defa3fc97fec69a96a7fef744535fbf4',
}
const expectedFpingComplianceFiles = {
  'BUILD_RECIPE.md': 'fea183b150facb2ed253ebd409b7868110cd30c0652512fa530f66c1944c43fe',
  'CORRESPONDING_SOURCE.md': '2bc2de594c91f109152be4c04c4c60853fe39ee07add6ba52371f58703ac6af2',
  'CYGWIN_ICMP_COMPAT.patch': 'b6824f5ca4a1d59c280df39db75b8926d5eab1f3006a22ca9acfe4e3d89ed5bc',
}
const expectedIperfComplianceFiles = {
  'CORRESPONDING_SOURCE.md': '4cddb3ccfd370b42d62ca69f741a46b0b9f828c93b8fe9a7b99e9e686e3248c7',
  'licenses/README.md': '31d120a478c8d5f245b31fba5e74f9cc5960dc801907b9dee370da4157820909',
}
const expectedIperfFileEntries = {
  'iperf3.exe': { name: 'iperf3.exe', version: '3.21', sha256: expectedIperfFiles['iperf3.exe'] },
  'cygwin1.dll': { name: 'cygwin1.dll', version: '3.6.7-1', sha256: expectedIperfFiles['cygwin1.dll'] },
  'cygcrypto-3.dll': { name: 'cygcrypto-3.dll', version: '3.0.19', sha256: expectedIperfFiles['cygcrypto-3.dll'] },
  'cygz.dll': { name: 'cygz.dll', version: '1.3.2', sha256: expectedIperfFiles['cygz.dll'] },
}
const expectedFpingFileEntries = {
  'fping.exe': { name: 'fping.exe', version: '5.5', sha256: expectedFpingFiles['fping.exe'] },
  'cygwin1.dll': { name: 'cygwin1.dll', version: '3.6.9-1', sha256: expectedFpingFiles['cygwin1.dll'] },
}
const expectedIperfUpstreamSources = {
  iperf3: {
    name: 'iperf3',
    version: '3.21',
    repository: 'https://github.com/esnet/iperf',
    tag: '3.21',
    tag_object: 'ec66336d2c152bf964f671e9e20a11de05edb239',
    tag_commit: 'd39cf41526626b4e5a130f115d931cd6cbdffc19',
    license_file: 'licenses/IPERF3_LICENSE.txt',
  },
  'Cygwin Runtime': {
    name: 'Cygwin Runtime',
    version: '3.6.7-1',
    source_package: 'cygwin-3.6.7-1-src',
    source_index: 'https://cygwin.com/packages/summary/cygwin-src.html',
    source_contents: 'https://cygwin.com/packages/src/cygwin-src/cygwin-3.6.7-1-src',
    source_archive_path: 'src/release/cygwin/cygwin-3.6.7-1-src.tar.xz',
    source_archive_size: 9309160,
    source_archive_sha512: '82a190c3516511af7d1305e1bcd4aa0177c1fb584b6468a887a9119565bccd88630b2a3b826d902983a83adefb11545346dcf27616186304d6c66879e1647335',
    license_file: 'licenses/CYGWIN_LGPL-3.0.txt',
    gpl_file: 'licenses/GPL-3.0.txt',
    exception_file: 'licenses/CYGWIN_LINKING_EXCEPTION.txt',
  },
  'OpenSSL Cygwin Runtime': {
    name: 'OpenSSL Cygwin Runtime',
    version: '3.0.19-1',
    source_index: 'https://cygwin.com/packages/summary/openssl-src.html',
    license_file: 'licenses/OPENSSL_APACHE-2.0.txt',
  },
  'zlib Cygwin Runtime': {
    name: 'zlib Cygwin Runtime',
    version: '1.3.2-1',
    source_index: 'https://cygwin.com/packages/summary/zlib-src.html',
    license_file: 'licenses/ZLIB_LICENSE.txt',
  },
}
const expectedFpingUpstreamSources = {
  fping: {
    name: 'fping',
    version: '5.5',
    repository: 'https://github.com/schweikert/fping',
    tag: 'v5.5',
    tag_commit: '06f9481ef3cf79c2aa973718366fb13927777689',
  },
  'Cygwin Runtime': {
    name: 'Cygwin Runtime',
    version: '3.6.9-1',
    source_package: 'cygwin-3.6.9-1-src',
    source_index: 'https://cygwin.com/packages/summary/cygwin-src.html',
    source_contents: 'https://cygwin.com/packages/src/cygwin-src/cygwin-3.6.9-1-src',
    source_archive_path: 'src/release/cygwin/cygwin-3.6.9-1-src.tar.xz',
    source_archive_size: 9312760,
    source_archive_sha512: '771ab64fff17323a32b7cb56140c974d446899a5d4eb5b76115e14cd8fe2e4108be5f30112e441def0f86666d37ab35ba5fb31950910d91ffc12ba69e0934f6e',
    repository: 'https://cygwin.com/git/newlib-cygwin.git',
    tag: 'cygwin-3.6.9',
    tag_object: 'f802d89cdc3fbbfbb47f5a6b3a4e27b7a2363795',
    tag_commit: 'daabea98682f3f4bef0044829a8d24226135bb71',
  },
}
const allowedIperfFiles = new Set([
  ...Object.keys(expectedIperfFiles),
  'README.md',
  'SOURCE_PROVENANCE.json',
  ...Object.keys(expectedIperfComplianceFiles),
  ...Object.keys(expectedIperfLicenseFiles).map((name) => `licenses/${name}`),
])
const allowedFpingFiles = new Set([
  ...Object.keys(expectedFpingFiles),
  ...Object.keys(expectedFpingLicenseFiles),
  ...Object.keys(expectedFpingComplianceFiles),
  'README.md',
  'README.txt',
  'SOURCE_PROVENANCE.json',
  'VERSION.txt',
])
const expectedDeviceInventoryCommands = [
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
]
const expectedMobileRouterDeviceInventoryCommands = [
  'screen-length disable',
  'display current-configuration | include sysname',
  'display version',
  'display device',
  'display device manuinfo',
  'display boot-loader',
  'display interface',
]
const expectedZteDeviceInventoryCommands = [
  'show version',
  'show interface brief',
  'show running-config switchvlan',
  'show vlan',
  'show opticalinfo brief',
  'show lldp neighbor brief',
  'show lldp entry',
]
const expectedDeviceInventoryProfiles = new Map([
  ['h3c.comware.switch.generic.device-inventory.v1', expectedDeviceInventoryCommands],
  ['h3c.comware.wireless_controller.generic.device-inventory.v1', expectedDeviceInventoryCommands],
  ['h3c.comware.mobile_router.generic.device-inventory.v1', expectedMobileRouterDeviceInventoryCommands],
  ['zte.zxr10.switch.generic.device-inventory.v3', expectedZteDeviceInventoryCommands],
])

const executableNameArgument = process.argv.indexOf('--resolve-windows-executable')
if (executableNameArgument >= 0) {
  const packageJsonPath = process.argv[executableNameArgument + 1]
  if (!packageJsonPath) throw new Error('--resolve-windows-executable 必须提供 package.json 路径。')
  console.log(resolveWindowsExecutableName(resolve(packageJsonPath)))
  process.exit(0)
}

const executable = resolve(unpackedRoot, v2ProductPackageSmoke
  ? 'NetConsoleV2.exe'
  : resolveWindowsExecutableName(resolve(appRoot, 'package.json')))
const toolRootArgument = process.argv.indexOf('--validate-tool-root')
if (toolRootArgument >= 0) {
  const toolRoot = process.argv[toolRootArgument + 1]
  if (!toolRoot) throw new Error('--validate-tool-root 必须提供工具根目录。')
  validateIperfDistribution(resolve(toolRoot, 'iperf3'))
  validateFpingDistribution(resolve(toolRoot, 'fping'))
  console.log('Electron runtime tool guard passed with an exact local-only manifest.')
  process.exit(0)
}

const residue = walk(unpackedRoot).filter((path) => {
  return isQtResidue(relative(unpackedRoot, path))
})
if (residue.length) throw new Error(`Electron 包检测到 Qt 残留：${residue.slice(0, 20).join(', ')}`)

if (portablePackageSmoke) validatePortablePackageMarker()
validateDeviceCommandProfiles()
validateDeviceCompatibilityProfiles()
validateFrozenLogPolicy()
validatePackagedRuntimeFeaturePolicy()
validatePackagedBuildMetadata()
if (v2ProductPackageSmoke) {
  validateV2ProductBuildMetadata()
} else {
  validateVersionConsistency()
  validateElevatedLauncher()
}
validateIperfDistribution()
validateFpingDistribution()
const runtimeVersions = readElectronRuntimeVersions()
validateComplianceArtifacts(runtimeVersions)
validateFrozenTimezoneResources()

const { root: smokeRoot } = createIsolatedRuntime(undefined, '', 'electron-package-smoke')
const smokeDataRoot = smokeRoot
let smokeFailed = false
const smokeUserDataRoot = resolve(smokeDataRoot, 'runtime', 'electron', 'user-data')
mkdirSync(smokeUserDataRoot, { recursive: true })
try {
  if (v2ProductPackageSmoke) {
    validateFrozenV2Backend(smokeRoot)
  } else {
    validateFrozenWorkerTextProtocol(smokeRoot)
    await validateFrozenGroundUnattendedStatus(resolve(smokeRoot, 'frozen-ground-status'))
    validateFrozenDeviceDatabaseMigration(resolve(smokeRoot, 'frozen-device-database'))
  }
  const result = spawnSync(
    executable,
    [`--user-data-dir=${smokeUserDataRoot}`],
    {
      cwd: unpackedRoot,
      env: {
        ...process.env,
        NETCONSOLE_PROJECT_ROOT: projectRoot,
        NETCONSOLE_DATA_ROOT: smokeDataRoot,
        NETCONSOLE_RUNTIME_MODE: 'test',
        NETCONSOLE_STORAGE_MODE: 'isolated_test',
        NETCONSOLE_DEV_TEMP_DATA_ROOT: '1',
        NETCONSOLE_DEV_TEMP_USER_DATA_ROOT: smokeUserDataRoot,
        NETCONSOLE_ELECTRON_SMOKE_TEST: '1',
      },
      stdio: v2ProductPackageSmoke ? 'pipe' : 'inherit',
      ...(v2ProductPackageSmoke ? { encoding: 'utf8' } : {}),
      timeout: 45_000,
      windowsHide: true,
    },
  )
  if (result.error) throw result.error
  if (result.status !== 0) throw new Error(`Electron packaged smoke failed with exit code ${result.status}`)
  if (v2ProductPackageSmoke) {
    if (!result.stdout?.includes('NETCONSOLE_V2_PRODUCT_FIRST_RUN_READY')) {
      throw new Error('V2 Product smoke did not reach its isolated first-run entry')
    }
  } else {
    validatePackagedRuntimeIdentityLogs(smokeDataRoot)
    validatePackagedApIdentityStartupSmoke(smokeRoot, apIdentityStartupSmokeScenarios)
  }
} catch (error) {
  smokeFailed = true
  try {
    console.error('Package smoke failure evidence:', writeIsolatedRuntimeFailure(smokeRoot, 'package-smoke'))
  } catch (evidenceError) {
    console.error('Package smoke failure evidence could not be written:', evidenceError.message)
  }
  throw error
} finally {
  try {
    cleanupIsolatedRuntime(smokeRoot)
  } catch (cleanupError) {
    console.error('Package smoke runtime retained:', smokeRoot, cleanupError.message)
    if (!smokeFailed) throw cleanupError
  }
}

if (v2ProductPackageSmoke) {
  console.log('Electron V2 package passed first-run entry, frozen Backend admission, and package resource checks.')
} else {
  const editionSmokeScope = 'ground unattended status HTTP 200'
  console.log(`Electron packaged smoke passed with frozen timezone data, device compatibility profiles, device database migration/list HTTP 200, ${editionSmokeScope}, MESH import context idempotency, four duplicate basenames, duplicate-safe archive naming, frozen Worker Chinese protocol, no Qt residue, and NOTICE/SBOM metadata.`)
}

function validateFrozenV2Backend(dataRoot) {
  const cwd = resolve(unpackedRoot, 'resources', 'backend')
  const backend = resolve(cwd, 'NetConsoleBackend.exe')
  const env = {
    ...process.env,
    NETCONSOLE_DATA_ROOT: dataRoot,
    NETCONSOLE_RUNTIME_MODE: 'desktop-packaged',
    NETCONSOLE_STORAGE_MODE: 'persistent',
    NETCONSOLE_DEV_REAL_DATA: '0',
    NETCONSOLE_ALLOW_PRODUCTION_WRITE: '0',
  }
  // The empty object cannot select an enrollment or authorize first-run writes.
  for (const [command, status, marker] of [
    ['--v2-product-child', 1, '"event":"startup-blocked"'],
    ['--v2-product-first-run', 1, '"event":"failed"'],
    ['--electron-backend', 2, 'NETCONSOLE_V2_BACKEND_REQUIRES_PRODUCT_COMMAND'],
  ]) {
    const result = spawnSync(backend, [command], {
      cwd, env, input: '{}\n', encoding: 'utf8', timeout: 30_000, windowsHide: true,
    })
    if (result.error) throw result.error
    const output = result.stdout + result.stderr
    if (result.status !== status || !output.includes(marker)) {
      throw new Error('Frozen V2 Backend probe failed for ' + command + ' with exit ' + result.status + ': ' + output)
    }
  }
}

function validateFrozenWorkerTextProtocol(dataRoot) {
  const backend = resolve(unpackedRoot, 'resources', 'backend', 'NetConsoleBackend.exe')
  const jobPath = resolve(dataRoot, 'runtime', 'temp', 'frozen-worker-encoding-job.json')
  mkdirSync(resolve(dataRoot, 'runtime', 'temp'), { recursive: true })
  writeFileSync(jobPath, JSON.stringify({
    job_id: 'package-smoke-worker-encoding',
    task_type: 'open_source_notice_scan',
    params: {},
    cancel_path: '',
  }), 'utf8')
  const environment = {
    ...process.env,
    NETCONSOLE_DATA_ROOT: dataRoot,
    NETCONSOLE_RUNTIME_MODE: 'test',
    NETCONSOLE_STORAGE_MODE: 'isolated_test',
  }
  delete environment.PYTHONUTF8
  delete environment.PYTHONIOENCODING
  const result = spawnSync(
    backend,
    ['--background-worker', '--job', jobPath],
    {
      cwd: resolve(unpackedRoot, 'resources', 'backend'),
      env: environment,
      encoding: null,
      timeout: 30_000,
      windowsHide: true,
    },
  )
  if (result.error) throw result.error
  if (result.status !== 0) {
    throw new Error(`冻结 Worker 中文探针失败，exit=${result.status}`)
  }
  const stdout = Buffer.from(result.stdout ?? [])
  if (!stdout.length || stdout.some((value) => value > 0x7f)) {
    throw new Error('冻结 Worker 内部协议不是代码页无关的 ASCII JSON bytes。')
  }
  let text
  try {
    text = new TextDecoder('utf-8', { fatal: true }).decode(stdout)
  } catch (cause) {
    throw new Error('冻结 Worker stdout 不是严格 UTF-8。', { cause })
  }
  const events = text.split(/\r?\n/u).filter(Boolean).map((line) => JSON.parse(line))
  const serialized = JSON.stringify(events)
  const messages = events.map((event) => String(event.message ?? ''))
  if (
    serialized.includes('\uFFFD')
    || !messages.includes('正在扫描运行依赖')
    || !messages.includes('后台任务完成')
  ) {
    throw new Error('冻结 Worker 中文事件未逐字恢复或包含替换字符。')
  }
}

function validateFrozenTimezoneResources() {
  const backendRoot = resolve(unpackedRoot, 'resources', 'backend')
  const packagedFiles = walk(backendRoot)
    .filter((path) => statSync(path).isFile())
    .map((path) => relative(backendRoot, path).replaceAll('\\', '/'))
  const zoneinfoFiles = packagedFiles.filter((path) =>
    path.includes('/tzdata/zoneinfo/'),
  )
  if (zoneinfoFiles.length !== 604) {
    throw new Error(
      `冻结 Backend 的 tzdata 时区资源不完整：仅发现 ${zoneinfoFiles.length} 个 zoneinfo 文件。`,
    )
  }
  for (const required of [
    'tzdata/zoneinfo/Asia/Shanghai',
    'tzdata/zoneinfo/UTC',
    'tzdata/zoneinfo/Europe/Bucharest',
    'tzdata/zoneinfo/America/New_York',
    'tzdata/zoneinfo/iso3166.tab',
    'tzdata/zoneinfo/tzdata.zi',
    'tzdata/zoneinfo/zone.tab',
    'tzdata/zoneinfo/zone1970.tab',
  ]) {
    if (!packagedFiles.some((path) => path.endsWith(required))) {
      throw new Error(`冻结 Backend 缺少代表性时区资源：${required}`)
    }
  }
}

async function validateFrozenGroundUnattendedStatus(dataRoot) {
  const backend = resolve(unpackedRoot, 'resources', 'backend', 'NetConsoleBackend.exe')
  const token = 'netconsole-packaged-timezone-smoke-session-token'
  mkdirSync(dataRoot, { recursive: true })
  const environment = {
    ...process.env,
    NETCONSOLE_DATA_ROOT: dataRoot,
    NETCONSOLE_RUNTIME_MODE: 'test',
    NETCONSOLE_STORAGE_MODE: 'isolated_test',
    PYTHONTZPATH: '',
  }
  const child = spawn(
    backend,
    ['--electron-backend', '--port', '0'],
    {
      cwd: resolve(unpackedRoot, 'resources', 'backend'),
      env: environment,
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true,
    },
  )
  let stdout = ''
  let stderr = ''
  let pendingStdout = ''
  let port = 0
  let exitCode = null
  let responseBody = ''
  let resolveListening
  let rejectListening
  let resolveShutdownAck
  const listening = new Promise((resolvePromise, rejectPromise) => {
    resolveListening = resolvePromise
    rejectListening = rejectPromise
  })
  const shutdownAck = new Promise((resolvePromise) => {
    resolveShutdownAck = resolvePromise
  })
  const exited = new Promise((resolvePromise) => {
    child.once('exit', (code) => {
      exitCode = code
      if (!port) rejectListening(new Error(`冻结 Backend 在监听前退出：exit=${code}`))
      resolvePromise(code)
    })
  })
  child.once('error', (error) => rejectListening(error))
  child.stdin.on('error', () => {})
  child.stdout.on('data', (chunk) => {
    const text = chunk.toString('utf8')
    stdout += text
    pendingStdout += text
    const lines = pendingStdout.split(/\r?\n/u)
    pendingStdout = lines.pop() ?? ''
    for (const line of lines) {
      let payload
      try {
        payload = JSON.parse(line)
      } catch {
        continue
      }
      if (
        payload?.event === 'netconsole.electron_backend.listening'
        && Number.isInteger(payload.port)
        && payload.port > 0
      ) {
        port = payload.port
        resolveListening(port)
      } else if (
        payload?.event === 'netconsole.electron_backend.shutdown_complete'
        || payload?.event === 'netconsole.electron_backend.shutdown_ack'
      ) {
        resolveShutdownAck()
      }
    }
  })
  child.stderr.on('data', (chunk) => {
    stderr += chunk.toString('utf8')
  })
  child.stdin.write(`${JSON.stringify({ session_token: token })}\n`)

  const edition = buildEdition
  let failure = null
  try {
    port = await withTimeout(listening, 20_000, '冻结 Backend 监听超时')
    const backendRoot = resolve(unpackedRoot, 'resources', 'backend')
    const runtimeRoot = resolve(backendRoot, '_internal', 'netconsole', 'assets', 'runtime')
    const rendererRoot = resolve(backendRoot, '_internal', 'netconsole', 'assets', 'desktop_renderer')
    const metadata = JSON.parse(readFileSync(resolve(runtimeRoot, 'build-metadata.json'), 'utf8'))
    const frontend = JSON.parse(readFileSync(resolve(rendererRoot, 'desktop-renderer-build-meta.json'), 'utf8'))
    const healthResponse = await fetch(`http://127.0.0.1:${port}/api/health`, {
      headers: { 'X-NetConsole-Session': token },
      signal: AbortSignal.timeout(10_000),
    })
    const healthBody = await healthResponse.text()
    if (healthResponse.status !== 200 || !(healthResponse.headers.get('content-type') ?? '').includes('application/json')) {
      throw new Error(`冻结 Backend /api/health 请求失败：HTTP ${healthResponse.status}, body=${healthBody}`)
    }
    const health = JSON.parse(healthBody)
    const expectedBuildId = `${metadata.app_version}+${metadata.backend_commit}`
    if (
      health?.status !== 'ok'
      || health?.build_id !== expectedBuildId
      || health?.backend_commit !== metadata.backend_commit
      || health?.frontend_commit !== frontend.git_commit_full
      || health?.commit_sha_short !== metadata.git_commit_short
      || health?.edition !== edition
      || health?.packaged_dirty !== false
      || health?.build_timestamp !== metadata.build_time_utc
    ) {
      throw new Error(`冻结 Backend /api/health 构建身份不一致：${healthBody}`)
    }
    console.log(`HEALTH_BUILD_ID=${health.build_id}`)
    console.log(`HEALTH_BACKEND_COMMIT=${health.backend_commit}`)
    console.log(`HEALTH_FRONTEND_COMMIT=${health.frontend_commit}`)
    const featuresResponse = await fetch(`http://127.0.0.1:${port}/api/features`, {
      headers: { 'X-NetConsole-Session': token },
      signal: AbortSignal.timeout(10_000),
    })
    const featuresBody = await featuresResponse.text()
    if (featuresResponse.status !== 200 || !(featuresResponse.headers.get('content-type') ?? '').includes('application/json')) {
      throw new Error(`冻结 Backend /api/features 请求失败：HTTP ${featuresResponse.status}, body=${featuresBody}`)
    }
    const effectiveFeatures = JSON.parse(featuresBody)
    const consoleEnabled = effectiveFeatures?.items?.find(
      (item) => item?.feature_id === 'module.console',
    )?.enabled
    if (consoleEnabled) {
      for (const [kind, expectedCount] of [['highlight', 22], ['dangerous', 226]]) {
        const rulesResponse = await fetch(`http://127.0.0.1:${port}/api/terminal/rules/${kind}`, {
          headers: { 'X-NetConsole-Session': token },
          signal: AbortSignal.timeout(10_000),
        })
        const rules = await rulesResponse.json()
        if (rulesResponse.status !== 200 || rules?.rules?.length !== expectedCount) {
          throw new Error(`冻结 Backend 终端规则加载失败 (${kind})：HTTP ${rulesResponse.status}`)
        }
      }
      console.log('PACKAGED_TERMINAL_RULES=PASS')
    }
    const effectiveWpsSync = effectiveFeatures?.items?.find(
      (item) => item?.feature_id === 'capability.trackside_ap.wps_sync',
    )
    const effectiveWpsExpected = true
    if (
      !effectiveWpsSync
      || effectiveWpsSync.visible !== effectiveWpsExpected
      || effectiveWpsSync.enabled !== effectiveWpsExpected
    ) {
      throw new Error(`冻结 Backend ${edition} WPS 云同步有效 Feature 状态错误：${featuresBody}`)
    }
    const changelogResponse = await fetch(`http://127.0.0.1:${port}/api/system-maintenance/changelog`, {
      headers: { 'X-NetConsole-Session': token },
      signal: AbortSignal.timeout(10_000),
    })
    const changelogBody = await changelogResponse.text()
    if (changelogResponse.status !== 200 || !(changelogResponse.headers.get('content-type') ?? '').includes('application/json')) {
      throw new Error(`冻结 Backend /api/system-maintenance/changelog 请求失败：HTTP ${changelogResponse.status}, body=${changelogBody}`)
    }
    const changelog = JSON.parse(changelogBody)
    validatePackagedChangelog(changelog)
    const url =
      `http://127.0.0.1:${port}/api/rail-transit/ground-unattended/status`
    for (let attempt = 1; attempt <= 2; attempt += 1) {
      const response = await fetch(url, {
        headers: { 'X-NetConsole-Session': token },
        signal: AbortSignal.timeout(10_000),
      })
      responseBody = await response.text()
      const contentType = response.headers.get('content-type') ?? ''
      if (response.status !== 200 || !contentType.includes('application/json')) {
        throw new Error(
          `第 ${attempt} 次无人值守状态请求失败：HTTP ${response.status}, `
          + `Content-Type=${contentType}, body=${responseBody}`,
        )
      }
      let payload
      try {
        payload = JSON.parse(responseBody)
      } catch (cause) {
        throw new Error(`第 ${attempt} 次无人值守状态响应不是 JSON。`, {
          cause,
        })
      }
      if (
        payload?.timezone !== 'Asia/Shanghai'
        || typeof payload?.site_id !== 'string'
        || typeof payload?.state !== 'string'
        || typeof payload?.enabled !== 'boolean'
        || !String(payload?.next_start_at ?? '')
        || !String(payload?.next_end_at ?? '')
      ) {
        throw new Error(
          `第 ${attempt} 次无人值守状态响应不符合冻结运行契约：${responseBody}`,
        )
      }
    }
    const requestJson = async (path, init = {}, expectedStatus = 200) => {
      const response = await fetch(`http://127.0.0.1:${port}${path}`, {
        ...init,
        headers: {
          'Content-Type': 'application/json',
          'X-NetConsole-Session': token,
          ...(init.headers ?? {}),
        },
        signal: AbortSignal.timeout(10_000),
      })
      const body = await response.text()
      if (response.status !== expectedStatus || !(response.headers.get('content-type') ?? '').includes('application/json')) {
        throw new Error(`MESH smoke 请求失败：${path}, HTTP ${response.status}, body=${body}`)
      }
      return JSON.parse(body)
    }
    const existingGroups = await requestJson('/api/device-management/groups')
    const group = existingGroups.find((item) => item.name === '车载-MR') ?? await requestJson(
      '/api/device-management/groups',
      {
        method: 'POST',
        body: JSON.stringify({ name: '车载-MR' }),
      },
      201,
    )
    const groupId = Number(group?.id)
    if (!Number.isInteger(groupId) || groupId <= 0) throw new Error('MESH smoke 未取得车载-MR 分组标识。')
    for (const [name, address] of [['列车34-MR-CT', '192.0.2.34'], ['列车34-MR-CW', '192.0.2.35']]) {
      await requestJson('/api/device-management/devices', {
        method: 'POST',
        body: JSON.stringify({
          name,
          system_name: name,
          device_type: 'MR',
          device_vendor: 'H3C',
          group_id: groupId,
          primary_address: address,
          ssh_enabled: true,
          telnet_enabled: false,
          snmp_enabled: false,
        }),
      }, 201)
    }
    const mrs = await requestJson('/api/rail-transit/base-data/mrs?page=1&page_size=200')
    const mrNames = new Set((mrs.items ?? []).map((item) => String(item.name ?? '')))
    if (!mrNames.has('列车34-MR-CT') || !mrNames.has('列车34-MR-CW')) {
      throw new Error(`MESH smoke 基础资料 MR 不完整：${JSON.stringify(mrs)}`)
    }
    const profilesBefore = await requestJson('/api/rail-transit/mesh-analysis/profiles')
    const firstPrepare = await requestJson('/api/rail-transit/mesh-analysis/import-context/prepare', { method: 'POST' })
    const profilesAfter = await requestJson('/api/rail-transit/mesh-analysis/profiles')
    const secondPrepare = await requestJson('/api/rail-transit/mesh-analysis/import-context/prepare', { method: 'POST' })
    const createdProfileCount = profilesAfter.length - profilesBefore.length
    if (
      firstPrepare.created_count !== createdProfileCount
      || createdProfileCount < 2
      || secondPrepare.created_count !== 0
      || !Array.isArray(profilesBefore)
      || profilesAfter.length < 2
      || !profilesAfter.some((item) => item.display_name === '列车34-MR-CT')
      || !profilesAfter.some((item) => item.display_name === '列车34-MR-CW')
    ) {
      throw new Error(`MESH smoke 导入上下文幂等性失败：${JSON.stringify({ firstPrepare, secondPrepare, profilesAfter })}`)
    }
    const ctProfile = profilesAfter.find((item) => item.display_name === '列车34-MR-CT')
    const meshLogTimestamps = [
      '2026/07/27 08:10:01.001',
      '2026/07/28 00:18:56.311',
      '2026/07/28 13:20:16.625',
      '2026/07/29 00:03:11.002',
    ]
    const meshLogs = meshLogTimestamps.map((timestamp) => [
      `[1] ${timestamp}`,
      `[1] Active 30f5-277a-5a2f ${timestamp.replace(/\.\d+$/, '')} 0d 00h 00m 03s 1 36/43 2%/4% 45%/47% 3/1 15/27 60/72060 88/105 0/5000 2/297 314/0 0/93 0/0 0/0 0/0`,
      '',
    ].join('\n'))
    const previewMeshLogs = async (logs = meshLogs) => {
      const form = new FormData()
      for (const meshLog of logs) {
        form.append('files', new Blob([meshLog], { type: 'text/plain' }), 'meshlog.log')
      }
      const response = await fetch(`http://127.0.0.1:${port}/api/rail-transit/mesh-analysis/import-preview`, {
        method: 'POST',
        body: form,
        headers: { 'X-NetConsole-Session': token },
        signal: AbortSignal.timeout(10_000),
      })
      const body = await response.text()
      if (response.status !== 200 || !(response.headers.get('content-type') ?? '').includes('application/json')) {
        throw new Error(`MESH smoke 日志预览失败：HTTP ${response.status}, body=${body}`)
      }
      return JSON.parse(body)
    }
    const waitForMeshTask = async (taskId) => {
      for (let attempt = 0; attempt < 200; attempt += 1) {
        const snapshot = await requestJson(`/api/online-mr/tasks/${encodeURIComponent(taskId)}`)
        if (snapshot.status === 'COMPLETED') return snapshot
        if (['FAILED', 'CANCELLED'].includes(snapshot.status)) {
          throw new Error(`MESH smoke 导入任务失败：${JSON.stringify(snapshot)}`)
        }
        await new Promise((resolvePromise) => setTimeout(resolvePromise, 100))
      }
      throw new Error('MESH smoke 导入任务等待超时')
    }
    const readMeshTaskResult = async (taskId) => {
      const task = await requestJson(`/api/tasks/${encodeURIComponent(taskId)}`)
      if (task.status !== 'COMPLETED') {
        throw new Error(`MESH smoke 通用任务结果状态异常：${JSON.stringify(task)}`)
      }
      return task.result ?? {}
    }
    const importPreview = await previewMeshLogs()
    const importItems = importPreview.items ?? []
    const expectedStoredFilenames = [
      '2026_07_27_1meshlog.log',
      '2026_07_28_1meshlog.log',
      '2026_07_28_2meshlog.log',
      '2026_07_29_1meshlog.log',
    ]
    if (
      !ctProfile?.mr_id
      || importItems.length !== 4
      || new Set(importItems.map((item) => item.member_id)).size !== 4
      || importItems.some((item) => item.original_name !== 'meshlog.log')
      || importItems.some((item) => item.duplicate_status !== 'new')
      || importItems.some((item) => String(item.content_sha256 ?? '').length !== 64)
      || JSON.stringify(importItems.map((item) => item.stored_filename)) !== JSON.stringify(expectedStoredFilenames)
    ) {
      throw new Error(`MESH smoke 归档预览不符合契约：${JSON.stringify(importPreview)}`)
    }
    const mappings = importItems.map((item) => ({
      member_id: item.member_id,
      train_number: '34',
      role: 'CT',
      profile_id: ctProfile.mr_id,
    }))
    const firstImport = await requestJson('/api/rail-transit/mesh-analysis/bundles/import', {
      method: 'POST',
      body: JSON.stringify({
        preview_id: importPreview.preview_id,
        mappings,
        explicit_confirmation: true,
      }),
    }, 202)
    const firstImportTask = await waitForMeshTask(firstImport.task_id)
    const firstImportResult = await readMeshTaskResult(firstImport.task_id)
    if (
      firstImportTask.result_summary?.imported_count !== 4
      || firstImportResult.imported_count !== 4
      || JSON.stringify(
        (firstImportResult.source_results ?? [])
          .map((item) => item.stored_filename)
          .sort(),
      ) !== JSON.stringify([...expectedStoredFilenames].sort())
    ) {
      throw new Error(`MESH smoke 首次导入结果不符合契约：${JSON.stringify({ firstImportTask, firstImportResult })}`)
    }
    const duplicatePreview = await previewMeshLogs([meshLogs[1]])
    const duplicateItem = duplicatePreview.items?.[0]
    const duplicateProfileState = duplicateItem?.profile_import_states?.find(
      (state) => state.profile_id === ctProfile.mr_id,
    )
    if (
      duplicateProfileState?.duplicate_status !== 'duplicate_same_mr'
      || duplicateProfileState?.existing_stored_filename !== '2026_07_28_1meshlog.log'
      || !duplicateProfileState?.existing_session_id
    ) {
      throw new Error(`MESH smoke 重复预览未命中已有来源：${JSON.stringify(duplicatePreview)}`)
    }
    const duplicateImport = await requestJson('/api/rail-transit/mesh-analysis/bundles/import', {
      method: 'POST',
      body: JSON.stringify({
        preview_id: duplicatePreview.preview_id,
        mappings: [{ ...mappings[1], member_id: duplicateItem.member_id }],
        explicit_confirmation: true,
      }),
    }, 202)
    const duplicateImportTask = await waitForMeshTask(duplicateImport.task_id)
    const duplicateImportResult = await readMeshTaskResult(duplicateImport.task_id)
    const sessionsAfterDuplicate = await requestJson('/api/rail-transit/mesh-analysis/sessions?page=1&page_size=50')
    if (
      duplicateImportTask.result_summary?.imported_count !== 0
      || duplicateImportTask.result_summary?.duplicate_count !== 1
      || duplicateImportResult.imported_count !== 0
      || duplicateImportResult.duplicate_count !== 1
      || sessionsAfterDuplicate.total !== 4
    ) {
      throw new Error(`MESH smoke 重复导入防护失败：${JSON.stringify({ duplicateImportTask, duplicateImportResult, sessionsAfterDuplicate })}`)
    }
    child.stdin.write(`${JSON.stringify({ command: 'shutdown' })}\n`)
    await withTimeout(shutdownAck, 10_000, '冻结 Backend 正常停止确认超时')
    child.stdin.write(`${JSON.stringify({ command: 'exit' })}\n`)
    const code = await withTimeout(exited, 10_000, '冻结 Backend 退出超时')
    if (code !== 0) throw new Error(`冻结 Backend 非正常退出：exit=${code}`)
    await assertLoopbackPortReleased(port)
    if (
      stdout.includes('ModuleNotFoundError')
      || stderr.includes('ModuleNotFoundError')
      || stdout.includes('ZoneInfoNotFoundError')
      || stderr.includes('ZoneInfoNotFoundError')
    ) {
      throw new Error('冻结 Backend 输出包含时区模块或资源缺失异常。')
    }
  } catch (cause) {
    failure = cause
  } finally {
    if (exitCode === null) {
      child.kill()
      try {
        await withTimeout(exited, 5_000, '冻结 Backend 强制回收超时')
      } catch {
        // The diagnostic below reports the residual process failure.
      }
    }
  }
  if (exitCode === null) {
    failure ??= new Error('冻结 Backend 进程未完成回收。')
  }
  if (failure) {
    throw new Error(
      [
        `冻结 Backend 无人值守 /status HTTP smoke 失败：${failure.message}`,
        `data_root=${dataRoot}`,
        `port=${port || 'unknown'}`,
        `exit=${exitCode ?? 'running'}`,
        `response=${responseBody || '<empty>'}`,
        `stdout=${stdout || '<empty>'}`,
        `stderr=${stderr || '<empty>'}`,
      ].join('\n'),
      { cause: failure },
    )
  }
}

function validateFrozenDeviceDatabaseMigration(dataRoot) {
  const backend = resolve(unpackedRoot, 'resources', 'backend', 'NetConsoleBackend.exe')
  const python = process.env.NETCONSOLE_BUILD_PYTHON
    || process.env.NETCONSOLE_PYTHON
    || resolve(projectRoot, '.venv', 'Scripts', 'python.exe')
  const script = resolve(projectRoot, 'scripts', 'build', 'smoke_frozen_device_database.py')
  const result = spawnSync(
    python,
    [script, '--backend', backend, '--data-root', dataRoot],
    {
      cwd: projectRoot,
      env: {
        ...process.env,
        NETCONSOLE_RUNTIME_MODE: 'test',
        NETCONSOLE_STORAGE_MODE: 'isolated_test',
      },
      encoding: 'utf8',
      timeout: 90_000,
      windowsHide: true,
    },
  )
  if (result.error) throw result.error
  if (result.status !== 0) {
    throw new Error(
      [
        `冻结 Backend 设备数据库 smoke 失败，exit=${result.status}`,
        `stdout=${result.stdout || '<empty>'}`,
        `stderr=${result.stderr || '<empty>'}`,
      ].join('\n'),
    )
  }
}

function validatePackagedApIdentityStartupSmoke(dataRoot, scenarios) {
  if (scenarios.length === 0) return
  const python = process.env.NETCONSOLE_BUILD_PYTHON
    || process.env.NETCONSOLE_PYTHON
    || resolve(projectRoot, '.venv', 'Scripts', 'python.exe')
  const helper = resolve(projectRoot, 'scripts', 'build', 'smoke_production_ap_identity_startup.py')
  for (const scenario of scenarios) {
    const scenarioRoot = resolve(dataRoot, `ap-identity-startup-${scenario}`)
    const helperEnvironment = {
      ...process.env,
      NETCONSOLE_RUNTIME_MODE: 'test',
      NETCONSOLE_STORAGE_MODE: 'isolated_test',
    }
    const prepare = spawnSync(
      python,
      [helper, 'prepare', '--data-root', scenarioRoot, '--scenario', scenario],
      {
        cwd: projectRoot,
        env: helperEnvironment,
        encoding: 'utf8',
        timeout: 30_000,
        windowsHide: true,
      },
    )
    if (prepare.error) throw prepare.error
    if (prepare.status !== 0) {
      throw new Error([
        `AP Identity ${scenario} fixture prepare failed, exit=${prepare.status}`,
        `stdout=${prepare.stdout || '<empty>'}`,
        `stderr=${prepare.stderr || '<empty>'}`,
      ].join('\n'))
    }

    const userDataRoot = resolve(scenarioRoot, 'runtime', 'electron', 'user-data')
    mkdirSync(userDataRoot, { recursive: true })
    const result = spawnSync(
      executable,
      [`--user-data-dir=${userDataRoot}`],
      {
        cwd: unpackedRoot,
        env: {
          ...helperEnvironment,
          NETCONSOLE_PROJECT_ROOT: projectRoot,
          NETCONSOLE_DATA_ROOT: scenarioRoot,
          NETCONSOLE_DEV_TEMP_DATA_ROOT: '1',
          NETCONSOLE_DEV_TEMP_USER_DATA_ROOT: userDataRoot,
          NETCONSOLE_ELECTRON_SMOKE_TEST: '1',
        },
        encoding: 'utf8',
        stdio: 'pipe',
        timeout: 45_000,
        windowsHide: true,
      },
    )
    if (result.error) throw result.error
    const electronLog = readFileSync(resolve(scenarioRoot, 'runtime', 'logs', 'electron.log'), 'utf8')
    const backendLog = readFileSync(resolve(scenarioRoot, 'runtime', 'logs', 'app.log'), 'utf8')
    assertProductionApIdentityStartupSmokeLogs({
      scenario,
      exitCode: result.status,
      electronLog,
      backendLog,
    })

    const verify = spawnSync(
      python,
      [helper, 'verify', '--data-root', scenarioRoot],
      {
        cwd: projectRoot,
        env: helperEnvironment,
        encoding: 'utf8',
        timeout: 30_000,
        windowsHide: true,
      },
    )
    if (verify.error) throw verify.error
    if (verify.status !== 0) {
      throw new Error([
        `AP Identity ${scenario} fixture verify failed, exit=${verify.status}`,
        `stdout=${verify.stdout || '<empty>'}`,
        `stderr=${verify.stderr || '<empty>'}`,
      ].join('\n'))
    }
    console.log(`AP_IDENTITY_STARTUP_SMOKE=${scenario}:PASS`)
  }
}

function withTimeout(promise, timeoutMs, message) {
  let timer
  return Promise.race([
    promise,
    new Promise((_, rejectPromise) => {
      timer = setTimeout(() => rejectPromise(new Error(message)), timeoutMs)
    }),
  ]).finally(() => clearTimeout(timer))
}

function assertLoopbackPortReleased(port) {
  return new Promise((resolvePromise, rejectPromise) => {
    const server = createServer()
    server.once('error', rejectPromise)
    server.listen(port, '127.0.0.1', () => {
      server.close((error) => {
        if (error) rejectPromise(error)
        else resolvePromise()
      })
    })
  })
}

function resolveWindowsExecutableName(packageJsonPath) {
  const packageJson = JSON.parse(readFileSync(packageJsonPath, 'utf8'))
  const executableName = packageJson?.build?.win?.executableName
  if (typeof executableName !== 'string' || !executableName.trim()) {
    throw new Error(
      `Electron Builder 构建契约错误：${packageJsonPath} 必须设置 build.win.executableName。`,
    )
  }
  return `${executableName.trim()}.exe`
}

function validateComplianceArtifacts(runtimeVersions) {
  const backendRoot = resolve(unpackedRoot, 'resources', 'backend')
  const noticePath = resolve(backendRoot, '_internal', 'netconsole', 'assets', 'open_source_notices.json')
  const componentsPath = resolve(backendRoot, '_internal', 'netconsole', 'assets', 'THIRD_PARTY_COMPONENTS.md')
  const sbomPath = resolve(backendRoot, '_internal', 'netconsole', 'assets', 'sbom.cdx.json')
  const notices = JSON.parse(readFileSync(noticePath, 'utf8'))
  const sbom = JSON.parse(readFileSync(sbomPath, 'utf8'))
  const packagedLicenseRoot = resolve(backendRoot, '_internal', 'netconsole', 'assets', 'licenses')
  if (!readFileSync(resolve(unpackedRoot, 'LICENSE.electron.txt'), 'utf8').trim()) {
    throw new Error('Electron 包缺少 Electron LICENSE 文本。')
  }
  if (!readFileSync(resolve(unpackedRoot, 'LICENSES.chromium.html'), 'utf8').trim()) {
    throw new Error('Electron 包缺少 Chromium 第三方许可证文本。')
  }
  if (!readFileSync(componentsPath, 'utf8').trim()) throw new Error('Electron 包缺少第三方组件说明。')
  const unknownLicenses = new Set(['', 'unknown', 'unknown license', 'not declared', '未在包元数据中声明'])
  const unknown = notices.filter((item) => unknownLicenses.has(String(item.license ?? '').trim().toLowerCase()) || String(item.status ?? '').toLowerCase() === 'blocked')
  if (unknown.length) throw new Error(`Electron 包存在未知许可证：${unknown.map((item) => item.name).join(', ')}`)
  const noticeNames = new Set(notices.map((item) => String(item.name).toLowerCase()))
  for (const required of requiredComponentNames) {
    if (!noticeNames.has(required)) throw new Error(`Electron 包 NOTICE 缺少 ${required}。`)
  }
  for (const [name, expected] of Object.entries(expectedPackagedPythonLicenses)) {
    const notice = notices.find((item) => String(item.name).toLowerCase() === name)
    if (
      !notice
      || !Array.isArray(notice.license_files)
      || notice.license_files.length !== 1
      || notice.license_files[0] !== `licenses/${expected.file}`
    ) {
      throw new Error(`Electron 包 NOTICE 的 ${name} 许可证清单不精确。`)
    }
    if (sha256(resolve(packagedLicenseRoot, expected.file)) !== expected.sha256) {
      throw new Error(`Electron 包 ${name} 许可证文本哈希不匹配。`)
    }
  }
  validateRuntimeVersion(notices, 'Electron', runtimeVersions.electron)
  validateRuntimeVersion(notices, 'Chromium', runtimeVersions.chrome)
  validateRuntimeVersion(notices, 'Node.js', runtimeVersions.node)
  if (sbom.bomFormat !== 'CycloneDX' || sbom.specVersion !== '1.5' || !Number.isInteger(sbom.version) || sbom.version < 1 || !Array.isArray(sbom.components)) {
    throw new Error('Electron 包缺少有效 CycloneDX 1.5 SBOM。')
  }
  const sbomNames = new Set(sbom.components.map((item) => String(item.name).toLowerCase()))
  for (const required of requiredComponentNames) {
    if (!sbomNames.has(required)) throw new Error(`Electron 包 SBOM 缺少 ${required}。`)
  }
  for (const item of sbom.components) {
    const licenses = Array.isArray(item.licenses) ? item.licenses : []
    const licenseValues = licenses.map((entry) => String(entry.expression ?? entry.license?.id ?? entry.license?.name ?? '').trim().toLowerCase())
    if (!item.name || !item.version || !item['bom-ref'] || !item.purl || validatePurl(String(item.purl)) || item['bom-ref'] !== item.purl || !licenseValues.length || licenseValues.some((value) => unknownLicenses.has(value))) {
      throw new Error(`Electron 包 SBOM 组件缺少许可证：${item.name ?? '<unknown>'}`)
    }
  }
  validateRuntimeVersion(sbom.components, 'Electron', runtimeVersions.electron)
  validateRuntimeVersion(sbom.components, 'Chromium', runtimeVersions.chrome)
  validateRuntimeVersion(sbom.components, 'Node.js', runtimeVersions.node)
  validatePythonArtifactInventory(backendRoot, sbom)
}

function validatePackagedRuntimeFeaturePolicy() {
  const backendRoot = resolve(unpackedRoot, 'resources', 'backend')
  const runtimeRoot = resolve(backendRoot, '_internal', 'netconsole', 'assets', 'runtime')
  const buildInfo = JSON.parse(readFileSync(resolve(runtimeRoot, 'build_info.json'), 'utf8'))
  const featureFlags = JSON.parse(readFileSync(resolve(runtimeRoot, 'feature_flags.json'), 'utf8'))
  const edition = buildEdition
  if (buildInfo.edition !== edition || buildInfo.feature_profile !== edition) {
    throw new Error(`Electron 包 build_info 与 ${edition}/${edition} 版本策略不一致。`)
  }
  if (featureFlags.profile !== edition || !featureFlags.features || typeof featureFlags.features !== 'object') {
    throw new Error(`Electron 包缺少有效 ${edition} Feature Profile。`)
  }
  const requiredFeatureIds = requiredProductionFeatureIds
  for (const featureId of requiredFeatureIds) {
    const state = featureFlags.features[featureId]
    if (!state || state.visible !== true || state.enabled !== true || state.internal_only === true) {
      throw new Error(`Electron 包生产功能基线关闭必要能力：${featureId}`)
    }
  }
  const wpsSyncState = featureFlags.features['capability.trackside_ap.wps_sync']
  const wpsSyncExpected = true
  if (!wpsSyncState || wpsSyncState.internal_only !== false || (
    wpsSyncState.visible !== wpsSyncExpected
    || wpsSyncState.enabled !== wpsSyncExpected
    || wpsSyncState.client_package !== wpsSyncExpected
  )) {
    throw new Error(`Electron ${edition} 包 WPS 云同步交付状态不符合 Full-only 契约。`)
  }
  for (const [featureId, state] of Object.entries(featureFlags.features)) {
    if (state.enabled !== true && state.visible === true) {
      throw new Error(`Electron 包功能状态非法：已禁用功能仍显示入口：${featureId}`)
    }
  }
  for (const path of [
    resolve(runtimeRoot, 'feature_flags.local.json'),
    resolve(backendRoot, 'runtime', 'feature_flags.local.json'),
  ]) {
    try {
      readFileSync(path)
      throw new Error('Electron 包不得包含本地功能 override。')
    } catch (cause) {
      if (cause instanceof Error && cause.message === 'Electron 包不得包含本地功能 override。') throw cause
      if (!cause || typeof cause !== 'object' || cause.code !== 'ENOENT') throw cause
    }
  }
}

function validateFrozenLogPolicy() {
  const policyPath = resolve(
    unpackedRoot,
    'resources',
    'backend',
    '_internal',
    'netconsole',
    'resources',
    'log_policy.json',
  )
  const policy = JSON.parse(readFileSync(policyPath, 'utf8'))
  if (
    policy.schema_version !== 1
    || policy.electron?.max_file_bytes !== 20 * 1024 * 1024
    || policy.backend?.max_file_bytes !== 20 * 1024 * 1024
    || policy.electron?.retention_days !== 7
    || policy.backend?.retention_days !== 7
    || policy.electron?.queue_soft_limit_bytes !== 4 * 1024 * 1024
    || policy.electron?.queue_hard_limit_bytes !== 8 * 1024 * 1024
    || policy.raw_collection?.truncate !== false
  ) {
    throw new Error('Electron 包 frozen backend 日志策略资源缺失或内容不符合基线。')
  }
}

function validatePackagedBuildMetadata() {
  const backendRoot = resolve(unpackedRoot, 'resources', 'backend')
  const runtimeRoot = resolve(backendRoot, '_internal', 'netconsole', 'assets', 'runtime')
  const rendererRoot = resolve(backendRoot, '_internal', 'netconsole', 'assets', 'desktop_renderer')
  const metadata = JSON.parse(readFileSync(resolve(runtimeRoot, 'build-metadata.json'), 'utf8'))
  const frontend = JSON.parse(readFileSync(resolve(rendererRoot, 'desktop-renderer-build-meta.json'), 'utf8'))
  const git = spawnSync('git', ['-C', projectRoot, 'rev-parse', 'HEAD'], {
    encoding: 'utf8',
    timeout: 10_000,
    windowsHide: true,
  })
  if (git.error) throw git.error
  if (git.status !== 0) throw new Error('package smoke 无法读取构建仓库 Git HEAD。')
  const sourceHead = String(git.stdout ?? '').trim()
  const commits = [
    metadata.git_commit_full,
    metadata.backend_commit,
    metadata.frontend_commit,
    frontend.git_commit,
    frontend.git_commit_full,
    frontend.backend_commit,
    frontend.frontend_commit,
  ].map((value) => String(value ?? ''))
  if (!sourceHead || commits.some((value) => value !== sourceHead)) {
    throw new Error(`Electron 包提交号与构建 Git HEAD 不一致：source=${sourceHead || '<missing>'}`)
  }
  if (
    metadata.git_commit_short !== sourceHead.slice(0, 8)
    || frontend.git_commit_short !== sourceHead.slice(0, 8)
    || metadata.build_time_utc !== frontend.build_time_utc
    || metadata.build_dirty !== false
    || frontend.build_dirty !== false
  ) {
    throw new Error('Electron 包构建时间、短提交号或 dirty 状态不一致。')
  }
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/u.test(String(metadata.build_time_utc))) {
    throw new Error('Electron 包构建时间不是秒级 ISO 8601 UTC。')
  }
  if (v2ProductPackageSmoke && (
    metadata.app_version !== V2_PRODUCT_VERSION
    || metadata.product_version !== V2_PRODUCT_VERSION
    || metadata.file_version !== `${V2_PRODUCT_VERSION}.${metadata.build_number}`
    || ['app_version', 'product_version', 'file_version', 'build_number']
      .some((field) => frontend[field] !== metadata[field])
  )) {
    throw new Error('Electron 包 Backend 和 Renderer 版本须匹配 V2 产品版本。')
  }
  console.log(`SOURCE_GIT_HEAD=${sourceHead}`)
  console.log(`PACKAGED_BACKEND_COMMIT=${metadata.backend_commit}`)
  console.log(`PACKAGED_FRONTEND_COMMIT=${metadata.frontend_commit}`)
  console.log(`SELF_CHECK_COMMIT=${metadata.backend_commit}`)
  console.log(`PACKAGED_BUILD_TIME=${metadata.build_time_utc}`)
  console.log(`PACKAGED_DIRTY=${String(metadata.build_dirty).toLowerCase()}`)
}

function validatePackagedChangelog(payload) {
  const content = String(payload?.content ?? '')
  const versions = [...content.matchAll(/^v(\d+\.\d+\.\d+)(?:\s+-\s+\d{4}-\d{2}-\d{2})?$/gmu)]
    .map((match) => `v${match[1]}`)
  const versionSource = readFileSync(resolve(projectRoot, 'src', 'netconsole', 'core', 'version.py'), 'utf8')
  const appVersionMatch = versionSource.match(/(?:^|\n)\s*APP_VERSION\s*=\s*["'](v?\d+\.\d+\.\d+)["']/u)
  const appVersion = appVersionMatch ? `v${appVersionMatch[1].replace(/^v/u, '')}` : ''
  const sortedVersions = [...versions].sort((left, right) => {
    const leftParts = left.slice(1).split('.').map(Number)
    const rightParts = right.slice(1).split('.').map(Number)
    for (let index = 0; index < leftParts.length; index += 1) {
      if (leftParts[index] !== rightParts[index]) return rightParts[index] - leftParts[index]
    }
    return 0
  })
  if (
    !appVersion
    || payload?.version !== appVersion
    || versions[0] !== appVersion
    || versions.length < 3
    || new Set(versions).size !== versions.length
    || JSON.stringify(versions) !== JSON.stringify(sortedVersions)
  ) {
    throw new Error(`冻结 Backend 更新日志版本顺序错误：${changelogBodyForError(payload)}`)
  }
  if (!content.includes('PyCharm 开发环境') || !content.includes('SFTP 下载与 MESH 导入解耦') || !content.includes('H3C Comware V7/V9 Capability')) {
    throw new Error('冻结 Backend 更新日志缺少既有历史内容指纹。')
  }
  const packagedPath = resolve(
    unpackedRoot,
    'resources',
    'backend',
    '_internal',
    'netconsole',
    'assets',
    'changelog.md',
  )
  if (content !== readFileSync(packagedPath, 'utf8')) {
    throw new Error('冻结 Backend 更新日志 API 与包内资源内容不一致。')
  }
  console.log(`PACKAGED_CHANGELOG=PASS (${versions.slice(0, 3).join(' > ')})`)
}

function changelogBodyForError(payload) {
  return JSON.stringify({ version: payload?.version, content: payload?.content })
}

function validateVersionConsistency() {
  const packageJson = JSON.parse(readFileSync(resolve(appRoot, 'package.json'), 'utf8'))
  const pythonVersionSource = readFileSync(
    resolve(projectRoot, 'src', 'netconsole', 'core', 'version.py'),
    'utf8',
  )
  const pythonVersionMatch = pythonVersionSource.match(/(?:^|\n)\s*APP_VERSION\s*=\s*["']v?(\d+\.\d+\.\d+)["']/u)
  const productName = String(packageJson?.build?.productName ?? '')
  const productVersionMatch = productName.match(/\bv?(\d+\.\d+\.\d+)\b/u)
  const metadataPath = resolve(
    unpackedRoot,
    'resources',
    'backend',
    '_internal',
    'netconsole',
    'assets',
    'runtime',
    'build-metadata.json',
  )
  const metadata = JSON.parse(readFileSync(metadataPath, 'utf8'))
  const versions = [
    pythonVersionMatch?.[1] ?? '',
    String(packageJson?.version ?? '').trim(),
    productVersionMatch?.[1] ?? '',
    String(metadata?.app_version ?? '').trim().replace(/^v/u, ''),
  ]
  if (versions.some((version) => !/^\d+\.\d+\.\d+$/u.test(version)) || new Set(versions).size !== 1) {
    throw new Error(
      `Python APP_VERSION、Electron package.json version、productName 和包内 app_version 不一致：${versions.join(' / ')}`,
    )
  }
  console.log(`VERSION_CONSISTENCY=PASS (${versions[0]})`)
}

function validateV2ProductBuildMetadata() {
  const metadataPath = resolve(unpackedRoot, 'resources', 'v2-product-build-metadata.json')
  const metadata = JSON.parse(readFileSync(metadataPath, 'utf8'))
  const product = metadata.product_app
  const hashes = [
    product?.main_sha256,
    product?.preload_sha256,
    metadata.backend?.executable_sha256,
    metadata.backend?.build_metadata_sha256,
    metadata.renderer?.build_metadata_sha256,
    metadata.prepared_app_asar_sha256,
  ]
  if (
    metadata.schema !== 'netconsole.v2-product-build-metadata.v3'
    || metadata.source_git_commit !== metadata.backend?.build_git_commit_full
    || metadata.source_git_commit !== metadata.renderer?.build_git_commit_full
    || product?.name !== 'netconsole-v2-product'
    || product?.app_id !== 'com.loveok.netconsole.v2'
    || product?.version !== V2_PRODUCT_VERSION
    || metadata.backend?.version !== product.version
    || metadata.renderer?.version !== product.version
    || hashes.some((hash) => !/^[a-f0-9]{64}$/u.test(String(hash ?? '')))
  ) {
    throw new Error('V2 Product 包构建身份或 SHA-256 清单无效。')
  }
  console.log('V2_PRODUCT_BUILD_VERSION=' + product.version)
}

function validatePackagedRuntimeIdentityLogs(dataRoot) {
  const backendRoot = resolve(unpackedRoot, 'resources', 'backend')
  const runtimeRoot = resolve(backendRoot, '_internal', 'netconsole', 'assets', 'runtime')
  const rendererRoot = resolve(backendRoot, '_internal', 'netconsole', 'assets', 'desktop_renderer')
  const metadata = JSON.parse(readFileSync(resolve(runtimeRoot, 'build-metadata.json'), 'utf8'))
  const frontend = JSON.parse(readFileSync(resolve(rendererRoot, 'desktop-renderer-build-meta.json'), 'utf8'))
  const edition = buildEdition
  const expected = [
    `backend_commit=${metadata.backend_commit}`,
    `frontend_commit=${frontend.git_commit_full}`,
    `edition=${edition}`,
    'packaged_dirty=false',
    `build_timestamp=${metadata.build_time_utc}`,
  ]
  const electronLog = readFileSync(resolve(dataRoot, 'runtime', 'logs', 'electron.log'), 'utf8')
  const backendLog = readFileSync(resolve(dataRoot, 'runtime', 'logs', 'app.log'), 'utf8')
  const electronIdentityLines = electronLog.split(/\r?\n/u).filter((line) => line.includes('ELECTRON_BUILD_IDENTITY'))
  const backendIdentityLines = backendLog.split(/\r?\n/u).filter((line) => line.includes('BUILD_IDENTITY'))
  if (electronIdentityLines.length !== 1 || expected.some((value) => !electronIdentityLines[0].includes(value))) {
    throw new Error('正式 Electron 日志未记录完整且一致的构建身份。')
  }
  if (backendIdentityLines.length !== 1 || expected.some((value) => !backendIdentityLines[0].includes(value))) {
    throw new Error('正式 Backend 日志未记录完整且一致的构建身份。')
  }
  console.log(`ELECTRON_LOG_COMMIT=${metadata.backend_commit}`)
  console.log(`BACKEND_LOG_COMMIT=${metadata.backend_commit}`)
}

function validatePortablePackageMarker() {
  const marker = resolve(unpackedRoot, 'portable.mode')
  if (!existsSync(marker) || readFileSync(marker, 'utf8') !== 'NetConsole portable mode\n') {
    throw new Error('便携版制品缺少有效 portable.mode 标识。')
  }
  console.log('PORTABLE_PACKAGE_MARKER=PASS')
}

function validateElevatedLauncher() {
  const helper = resolve(
    unpackedRoot,
    'resources',
    'native',
    'netconsole-elevated-launcher.exe',
  )
  if (!statSync(helper).isFile()) {
    throw new Error('Electron 包缺少工具集管理员启动 helper。')
  }
}

function validatePythonArtifactInventory(backendRoot, sbom) {
  const approval = JSON.parse(readFileSync(
    resolve(projectRoot, 'config', 'pyinstaller-approved-distributions.json'),
    'utf8',
  ))
  assertExactKeys(
    approval,
    ['schema', 'platform', 'python_version', 'distributions', 'v2_product_excluded_distributions'],
    'PyInstaller distribution 批准锁',
  )
  if (
    approval.schema !== 'netconsole.pyinstaller-approved-distributions.v1'
    || approval.platform !== 'windows-x64'
    || approval.python_version !== '3.13'
  ) {
    throw new Error('Electron 包 PyInstaller distribution 批准锁平台或版本不匹配。')
  }
  const approved = validatePythonDistributionRecords(
    approval.distributions,
    'PyInstaller distribution 批准锁',
  )
  const excluded = approval.v2_product_excluded_distributions
  if (!Array.isArray(excluded) || excluded.some((name, index) =>
    typeof name !== 'string' || !approved.has(name) || (index > 0 && excluded[index - 1] >= name)
  )) {
    throw new Error('PyInstaller V2 排除清单必须是有序且唯一的已批准发行物。')
  }
  if (v2ProductPackageSmoke) {
    for (const name of excluded) approved.delete(name)
  }

  const inventoryPath = resolve(
    backendRoot,
    '_internal',
    'netconsole',
    'assets',
    'pyinstaller-artifact-inventory.json',
  )
  const inventory = JSON.parse(readFileSync(inventoryPath, 'utf8'))
  assertExactKeys(
    inventory,
    ['schema', 'executable', 'distributions'],
    'PyInstaller 制品清单',
  )
  if (inventory.schema !== 'netconsole.pyinstaller-artifact-inventory.v1') {
    throw new Error('Electron 包 PyInstaller 制品清单 schema 不受支持。')
  }
  assertExactKeys(inventory.executable, ['name', 'sha256'], 'PyInstaller EXE 记录')
  const backendExecutable = resolve(backendRoot, 'NetConsoleBackend.exe')
  if (
    inventory.executable.name !== 'NetConsoleBackend.exe'
    || inventory.executable.sha256 !== sha256(backendExecutable)
  ) {
    throw new Error('Electron 包 PyInstaller EXE 与制品清单哈希不一致。')
  }
  const actual = validatePythonDistributionRecords(
    inventory.distributions,
    'PyInstaller 制品清单',
  )
  if (!isDeepStrictEqual([...actual], [...approved])) {
    throw new Error('Electron 包 PyInstaller 制品清单不匹配人工批准锁。')
  }

  const sbomPython = new Map()
  for (const item of sbom.components) {
    const match = /^pkg:pypi\/([^@?#]+)@([^?#]+)$/.exec(String(item.purl ?? ''))
    if (!match) continue
    const name = normalizePythonDistributionName(decodeURIComponent(match[1]))
    const version = decodeURIComponent(match[2])
    if (sbomPython.has(name)) throw new Error(`Electron 包 SBOM Python 组件重复：${name}`)
    sbomPython.set(name, version)
  }
  const sortedSbomPython = new Map(
    [...sbomPython].sort(([left], [right]) => (left < right ? -1 : left > right ? 1 : 0)),
  )
  if (!isDeepStrictEqual([...sortedSbomPython], [...actual])) {
    throw new Error('Electron 包 SBOM Python 组件与真实 PyInstaller 制品清单不一致。')
  }
}

function validatePythonDistributionRecords(records, label) {
  if (!Array.isArray(records)) throw new Error(`Electron 包 ${label}不是数组。`)
  const result = new Map()
  let previous = ''
  for (const record of records) {
    assertExactKeys(record, ['name', 'version'], `${label} distribution`)
    const name = String(record.name ?? '')
    const version = String(record.version ?? '')
    if (
      !name
      || name !== normalizePythonDistributionName(name)
      || !version
      || /[\\/:]/.test(version)
      || result.has(name)
      || (previous && previous >= name)
    ) {
      throw new Error(`Electron 包 ${label}包含无效、重复或未排序组件：${name || '<unknown>'}`)
    }
    result.set(name, version)
    previous = name
  }
  return result
}

function normalizePythonDistributionName(value) {
  return String(value).trim().toLowerCase().replace(/[-_.]+/g, '-')
}

function validateIperfDistribution(root = resolve(unpackedRoot, 'resources', 'backend', 'tools', 'windows-x64', 'iperf3')) {
  const provenance = JSON.parse(readFileSync(resolve(root, 'SOURCE_PROVENANCE.json'), 'utf8'))
  assertExactKeys(provenance, [
    'schema_version', 'component', 'version', 'platform', 'verified_at', 'distribution',
    'files', 'license_files', 'upstream_sources', 'compliance_files',
    'corresponding_source_notice', 'external_distribution_source_policy', 'distributor_license_file',
  ], 'iPerf3 provenance root')
  assertExactObject(provenance.distribution, {
    repository: 'https://github.com/ar51an/iperf3-win-builds',
    tag: '3.21',
    tag_commit: '7a24a0a352b6e177993e3b6375e7d38bc8f913e8',
    release_id: 307349802,
    release_url: 'https://github.com/ar51an/iperf3-win-builds/releases/tag/3.21',
    asset_name: 'iperf-3.21-win64-dynamic-auth.zip',
    asset_id: 392879715,
    asset_url: 'https://github.com/ar51an/iperf3-win-builds/releases/download/3.21/iperf-3.21-win64-dynamic-auth.zip',
    published_at: '2026-04-10T01:44:57Z',
    sha256: '0d3ac723df5cc7b2ab1851fe9441c14291c6583b6acf8ef81dabee73c145c2eb',
  }, 'iPerf3 distribution provenance')
  if (
    provenance.schema_version !== 'netconsole.tool-provenance.v1'
    || provenance.component !== 'iperf3-win64-dynamic-auth'
    || provenance.version !== '3.21'
    || provenance.platform !== 'windows-x64-cygwin'
    || provenance.verified_at !== '2026-07-18'
    || provenance.corresponding_source_notice !== 'CORRESPONDING_SOURCE.md'
    || provenance.external_distribution_source_policy !== 'publish the exact corresponding source archive beside the binary release or provide a valid written offer'
    || provenance.distributor_license_file !== 'licenses/AR51AN_APACHE-2.0.txt'
  ) {
    throw new Error('Electron 包 iPerf3 来源不是已批准的 3.21 dynamic-auth 资产。')
  }
  const declared = assertExactNamedEntries(provenance.files, expectedIperfFileEntries, 'iPerf3 文件来源清单')
  assertExactNamedEntries(provenance.upstream_sources, expectedIperfUpstreamSources, 'iPerf3 上游来源清单')
  for (const [name, expected] of Object.entries(expectedIperfFiles)) {
    const actual = createHash('sha256').update(readFileSync(resolve(root, name))).digest('hex')
    if (actual !== expected || declared.get(name).sha256 !== expected) {
      throw new Error(`Electron 包 iPerf3 文件哈希不匹配：${name}`)
    }
  }
  const declaredLicenses = assertExactNamedEntries(provenance.license_files, namedHashEntries(expectedIperfLicenseFiles), 'iPerf3 许可证来源清单')
  for (const [name, expected] of Object.entries(expectedIperfLicenseFiles)) {
    const actual = sha256(resolve(root, 'licenses', name))
    if (actual !== expected || declaredLicenses.get(name).sha256 !== expected) {
      throw new Error(`Electron 包 iPerf3 许可证哈希不匹配：${name}`)
    }
  }
  assertExactNamedEntries(provenance.compliance_files, namedHashEntries(expectedIperfComplianceFiles), 'iPerf3 对应源码清单')
  for (const [name, expected] of Object.entries(expectedIperfComplianceFiles)) {
    if (sha256(resolve(root, name)) !== expected) {
      throw new Error(`Electron 包 iPerf3 对应源码材料哈希不匹配：${name}`)
    }
  }
  validateAllowedFiles(root, allowedIperfFiles, 'iPerf3')
}

function validateFpingDistribution(root = resolve(unpackedRoot, 'resources', 'backend', 'tools', 'windows-x64', 'fping')) {
  const provenance = JSON.parse(readFileSync(resolve(root, 'SOURCE_PROVENANCE.json'), 'utf8'))
  assertExactKeys(provenance, [
    'schema_version', 'component', 'version', 'platform', 'verified_at', 'build', 'files',
    'license_files', 'compliance_files', 'upstream_sources', 'corresponding_source_notice',
    'external_distribution_source_policy',
  ], 'fping provenance root')
  assertExactObject(provenance.build, {
    method: 'local Cygwin x86_64 build',
    built_at: '2026-12-01T06:16:55+08:00',
    git_describe_at_build: 'v5.5-ground-heartbeat',
    source_state: 'upstream v5.5 plus Cygwin ICMP compatibility and Ground Heartbeat timing patch',
    configure_args: ['--disable-ipv6', '--enable-safe-limits'],
    patch_file: 'CYGWIN_ICMP_COMPAT.patch',
    patch_sha256: expectedFpingComplianceFiles['CYGWIN_ICMP_COMPAT.patch'],
    recipe_file: 'BUILD_RECIPE.md',
    recipe_sha256: expectedFpingComplianceFiles['BUILD_RECIPE.md'],
    network_required_during_product_packaging: false,
  }, 'fping build provenance')
  if (
    provenance.schema_version !== 'netconsole.tool-provenance.v1'
    || provenance.component !== 'fping-windows-x64-cygwin'
    || provenance.version !== '5.5'
    || provenance.platform !== 'windows-x64-cygwin'
    || provenance.verified_at !== '2026-07-18'
    || provenance.corresponding_source_notice !== 'CORRESPONDING_SOURCE.md'
    || provenance.external_distribution_source_policy !== 'publish the exact corresponding source archive beside the binary release or provide a valid written offer'
  ) {
    throw new Error('Electron 包 fping 来源不是已批准的本地 Cygwin x64 构建。')
  }
  const declared = assertExactNamedEntries(provenance.files, expectedFpingFileEntries, 'fping 文件来源清单')
  for (const [name, expected] of Object.entries(expectedFpingFiles)) {
    if (sha256(resolve(root, name)) !== expected || declared.get(name).sha256 !== expected) {
      throw new Error(`Electron 包 fping 文件哈希不匹配：${name}`)
    }
  }
  const declaredLicenses = assertExactNamedEntries(provenance.license_files, namedHashEntries(expectedFpingLicenseFiles), 'fping 许可证来源清单')
  for (const [name, expected] of Object.entries(expectedFpingLicenseFiles)) {
    if (sha256(resolve(root, name)) !== expected || declaredLicenses.get(name).sha256 !== expected) {
      throw new Error(`Electron 包 fping 许可证哈希不匹配：${name}`)
    }
  }
  if (!readFileSync(resolve(root, 'CORRESPONDING_SOURCE.md'), 'utf8').trim()) {
    throw new Error('Electron 包 fping 缺少对应源码说明。')
  }
  const declaredCompliance = assertExactNamedEntries(provenance.compliance_files, namedHashEntries(expectedFpingComplianceFiles), 'fping 对应源码清单')
  for (const [name, expected] of Object.entries(expectedFpingComplianceFiles)) {
    if (sha256(resolve(root, name)) !== expected || declaredCompliance.get(name).sha256 !== expected) {
      throw new Error(`Electron 包 fping 对应源码材料哈希不匹配：${name}`)
    }
  }
  assertExactNamedEntries(provenance.upstream_sources, expectedFpingUpstreamSources, 'fping 上游来源清单')
  validateAllowedFiles(root, allowedFpingFiles, 'fping')
}

function sha256(path) {
  return createHash('sha256').update(readFileSync(path)).digest('hex')
}

function namedHashEntries(expected) {
  return Object.fromEntries(Object.entries(expected).map(([name, sha256]) => [name, { name, sha256 }]))
}

function assertExactKeys(actual, expected, label) {
  if (!actual || typeof actual !== 'object' || Array.isArray(actual)) {
    throw new Error(`Electron 包 ${label}不是对象。`)
  }
  const actualKeys = Object.keys(actual)
  if (actualKeys.length !== expected.length || expected.some((name) => !Object.hasOwn(actual, name))) {
    throw new Error(`Electron 包 ${label}属性不是精确批准集合。`)
  }
}

function assertExactObject(actual, expected, label) {
  if (!isDeepStrictEqual(actual, expected)) {
    throw new Error(`Electron 包 ${label}不匹配批准清单。`)
  }
}

function assertExactNamedEntries(actual, expected, label) {
  if (!Array.isArray(actual) || actual.length !== Object.keys(expected).length) {
    throw new Error(`Electron 包 ${label}不是精确批准集合。`)
  }
  const entries = new Map()
  for (const item of actual) {
    const name = item && typeof item === 'object' ? item.name : undefined
    if (typeof name !== 'string' || !name || entries.has(name)) {
      throw new Error(`Electron 包 ${label}包含缺失或重复名称。`)
    }
    entries.set(name, item)
  }
  for (const [name, expectedItem] of Object.entries(expected)) {
    if (!entries.has(name) || !isDeepStrictEqual(entries.get(name), expectedItem)) {
      throw new Error(`Electron 包 ${label}条目不匹配：${name}`)
    }
  }
  return entries
}

function validateAllowedFiles(root, allowed, label) {
  const actual = new Set(listRelativeFiles(root))
  const unexpected = [...actual].filter((path) => !allowed.has(path))
  const missing = [...allowed].filter((path) => !actual.has(path))
  if (unexpected.length || missing.length) {
    throw new Error(`Electron 包 ${label} 目录不是精确批准集合；未批准：${unexpected.join(', ') || '<none>'}；缺失：${missing.join(', ') || '<none>'}`)
  }
}

function listRelativeFiles(root, current = root) {
  const result = []
  for (const entry of readdirSync(current, { withFileTypes: true })) {
    const path = resolve(current, entry.name)
    if (entry.isDirectory()) result.push(...listRelativeFiles(root, path))
    else if (entry.isFile()) result.push(relative(root, path).replaceAll('\\', '/'))
  }
  return result
}

function readElectronRuntimeVersions() {
  const result = spawnSync(
    executable,
    ['-p', 'JSON.stringify(process.versions)'],
    {
      cwd: unpackedRoot,
      env: { ...process.env, ELECTRON_RUN_AS_NODE: '1' },
      encoding: 'utf8',
      timeout: 15_000,
      windowsHide: true,
    },
  )
  if (result.error) throw result.error
  if (result.status !== 0) throw new Error(`无法读取 Electron runtime 版本，exit=${result.status}`)
  const versions = JSON.parse(String(result.stdout ?? '').trim())
  for (const key of ['electron', 'chrome', 'node']) {
    if (!String(versions[key] ?? '').trim()) throw new Error(`Electron runtime 缺少 ${key} 版本。`)
  }
  return versions
}

function validateRuntimeVersion(items, name, expected) {
  const item = items.find((entry) => String(entry.name).toLowerCase() === name.toLowerCase())
  if (!item || String(item.version) !== String(expected)) {
    throw new Error(`${name} 版本与 Electron runtime 不一致：expected=${expected}, actual=${item?.version ?? '<missing>'}`)
  }
}

function validatePurl(value) {
  if (!value || /\s/.test(value)) return 'PURL 缺失或含空白'
  return /^pkg:(?:pypi|npm|generic)\/[^@?#]+@[^?#]+$/.test(value) ? '' : 'PURL 格式无效'
}

function validateDeviceCommandProfiles() {
  const path = resolve(
    unpackedRoot,
    'resources',
    'backend',
    '_internal',
    'netconsole',
    'assets',
    'device_command_profiles.json',
  )
  const payload = JSON.parse(readFileSync(path, 'utf8'))
  if (payload.schema_version !== '2026.07.device-command-profiles.v1') {
    throw new Error('Electron 包命令 Profile schema_version 不受支持。')
  }
  if (!Array.isArray(payload.profiles) || !payload.profiles.length) {
    throw new Error('Electron 包命令 Profile 不能为空。')
  }
  const operations = new Set(payload.profiles.map((profile) => profile.operation_id))
  if (operations.size !== 1 || !operations.has('device.inventory.collect')) {
    throw new Error('Electron 包命令 Profile 只能包含 device.inventory.collect。')
  }
  const profileIds = new Set(payload.profiles.map((profile) => profile.profile_id))
  if (
    profileIds.size !== payload.profiles.length
    || profileIds.size !== expectedDeviceInventoryProfiles.size
    || [...expectedDeviceInventoryProfiles.keys()].some((profileId) => !profileIds.has(profileId))
  ) {
    throw new Error('Electron 包命令 Profile 白名单不匹配。')
  }
  for (const profile of payload.profiles) {
    const expectedCommands = expectedDeviceInventoryProfiles.get(profile.profile_id)
    if (!expectedCommands) {
      throw new Error(`Electron 包命令 Profile 不在白名单内：${profile.profile_id ?? '<unknown>'}`)
    }
    const commands = Array.isArray(profile.steps) ? profile.steps.map((step) => step.command) : []
    if (!isDeepStrictEqual(commands, expectedCommands)) {
      throw new Error(`Electron 包命令 Profile 命令序列不匹配：${profile.profile_id ?? '<unknown>'}`)
    }
  }
}

function validateDeviceCompatibilityProfiles() {
  const path = resolve(
    unpackedRoot,
    'resources',
    'backend',
    '_internal',
    'netconsole',
    'assets',
    'device_compatibility_profiles.json',
  )
  const payload = JSON.parse(readFileSync(path, 'utf8'))
  if (payload.schema_version !== '2026.07.device-compatibility-profiles.v1') {
    throw new Error('Electron 包设备兼容性 Profile schema_version 不受支持。')
  }
  if (!Array.isArray(payload.profiles) || !payload.profiles.length) {
    throw new Error('Electron 包设备兼容性 Profile 不能为空。')
  }
  const profileIds = payload.profiles.map((profile) => String(profile?.profile_id ?? '').trim())
  if (profileIds.some((profileId) => !profileId) || new Set(profileIds).size !== profileIds.length) {
    throw new Error('Electron 包设备兼容性 Profile ID 缺失或重复。')
  }
}

function isQtResidue(path) {
  const normalized = path.toLowerCase().replaceAll('\\', '/')
  const parts = normalized.split('/').filter(Boolean)
  if (parts.some((part) => {
    const canonical = part.replaceAll('_', '-').replaceAll('.', '-')
    return qtPackagePrefixes.some((prefix) => canonical === prefix || canonical.startsWith(`${prefix}-`))
  })) return true
  const basename = parts.at(-1) ?? ''
  return qtBasenames.has(basename)
    || qtLibraryPattern.test(basename)
    || qtPythonExtensionPattern.test(basename)
    || qtTranslationPattern.test(basename)
}

function walk(root) {
  const result = []
  for (const entry of readdirSync(root, { withFileTypes: true })) {
    const path = resolve(root, entry.name)
    result.push(path)
    if (entry.isDirectory()) result.push(...walk(path))
  }
  return result
}
