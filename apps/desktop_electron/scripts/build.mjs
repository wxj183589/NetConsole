import { execFile } from 'node:child_process'
import { copyFile, mkdir, readFile, rm, writeFile } from 'node:fs/promises'
import { readFileSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'


const appRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const execFileAsync = promisify(execFile)
const v2ProductWindowsTargets = new Set(['dir', 'portable', 'nsis'])
// Reading product identity and prepared metadata does not need to load the build tool.
const build = async (options) => (await import('esbuild')).build(options)
// V2 internal artifact version stays independent from the legacy V1 package.
const versionSource = readFileSync(resolve(appRoot, '..', '..', 'src/netconsole/core/version.py'), 'utf8')
export const V2_PRODUCT_VERSION = versionSource.match(/^V2_PRODUCT_VERSION\s*=\s*["']([^"']+)["']/m)?.[1]
if (!V2_PRODUCT_VERSION) throw new Error('Missing independent V2_PRODUCT_VERSION')

const common = {
  bundle: true,
  platform: 'node',
  format: 'cjs',
  target: 'node24',
  external: ['electron'],
  sourcemap: true,
  logLevel: 'info',
}

export async function buildIsolatedElectronApp(runtimeRoot) {
  const stage = resolve(runtimeRoot, 'electron-test-build')
  await mkdir(stage)
  const isolatedApp = resolve(stage, 'apps', 'desktop_electron')
  const branding = join('resources', 'branding', 'netconsole.ico')
  await mkdir(isolatedApp, { recursive: true })
  await mkdir(dirname(resolve(stage, branding)), { recursive: true })
  await copyFile(resolve(appRoot, '..', '..', branding), resolve(stage, branding))
  const { name, version, main } = JSON.parse(await readFile(resolve(appRoot, 'package.json'), 'utf8'))
  await writeFile(resolve(isolatedApp, 'package.json'), JSON.stringify({ name, version, main }), { flag: 'wx' })
  await buildMain(resolve(isolatedApp, 'dist'))
  return isolatedApp
}

async function buildMain(outputRoot) {
  await mkdir(resolve(outputRoot, 'native'), { recursive: true })
  const results = await Promise.allSettled([
    build({
      ...common,
      entryPoints: [resolve(appRoot, 'src/main/entry.ts')],
      outfile: resolve(outputRoot, 'main/index.cjs'),
    }),
    build({
      ...common,
      entryPoints: [resolve(appRoot, 'src/preload/index.ts')],
      outfile: resolve(outputRoot, 'preload/index.cjs'),
    }),
    build({
      ...common,
      entryPoints: [resolve(appRoot, 'src/preload/persistent-catalog.ts')],
      outfile: resolve(outputRoot, 'preload/persistent-catalog.cjs'),
    }),
    build({ ...common, entryPoints: [resolve(appRoot, 'src/preload/fit-ap-credential.ts')],
      outfile: resolve(outputRoot, 'preload/fit-ap-credential.cjs') }),
    execFileAsync('go', [
      'build',
      '-trimpath',
      '-ldflags=-s -w -H=windowsgui',
      '-o',
      resolve(outputRoot, 'native/netconsole-elevated-launcher.exe'),
      resolve(appRoot, 'native/elevated-launcher/main_windows.go'),
    ], {
      cwd: appRoot,
      env: { ...process.env, CGO_ENABLED: '0', GOOS: 'windows', GOARCH: 'amd64' },
      windowsHide: true,
    }),
  ])
  const failure = results.find((result) => result.status === 'rejected')
  if (failure) throw failure.reason
}

async function buildStaticProduct() {
  // Separate app path and package metadata; this artifact does not contain
  // the old desktop or the isolated TEST main bundle.
  const staticApp = resolve(appRoot, '..', '..', 'dist', 'v2-static-app')
  await Promise.all([
    build({ ...common, entryPoints: [resolve(appRoot, 'src/main/static-product-entry.ts')],
      outfile: resolve(staticApp, 'dist/main/index.cjs') }),
    build({ ...common, entryPoints: [resolve(appRoot, 'src/preload/persistent-catalog.ts')],
      outfile: resolve(staticApp, 'dist/preload/persistent-catalog.cjs') }),
  ])
  await writeFile(resolve(staticApp, 'package.json'),
    JSON.stringify({ name: 'netconsole-v2-static', version: V2_PRODUCT_VERSION, main: 'dist/main/index.cjs' }))
}

export async function buildV2Product(
  outputRoot = resolve(appRoot, '..', '..', 'dist', 'v2-product-app'),
  target = 'dir',
) {
  if (!v2ProductWindowsTargets.has(target)) {
    throw new Error(`Unsupported V2 Product Windows target: ${target}`)
  }
  const productApp = resolve(outputRoot)
  const productIcon = relative(
    productApp, resolve(appRoot, '..', '..', 'resources', 'branding', 'netconsole.ico'),
  ).replaceAll('\\', '/')
  const { devDependencies } = JSON.parse(await readFile(resolve(appRoot, 'package.json'), 'utf8'))
  const electronVersion = devDependencies?.electron
  if (typeof electronVersion !== 'string' || !/^\d+\.\d+\.\d+$/.test(electronVersion)) {
    throw new Error('V2 Product requires an exact pinned Electron version')
  }
  const productLauncher = [
    "import { startSelectedV2Product } from './src/main/v2-product-entry.ts'",
    'void startSelectedV2Product()',
  ].join('\n')
  await Promise.all([
    build({ ...common, stdin: {
      contents: productLauncher,
      resolveDir: appRoot,
      sourcefile: 'v2-product-launcher.ts',
    },
      outfile: resolve(productApp, 'dist/main/index.cjs') }),
    build({ ...common, entryPoints: [resolve(appRoot, 'src/preload/persistent-catalog.ts')],
      outfile: resolve(productApp, 'dist/preload/persistent-catalog.cjs') }),
    build({ ...common, entryPoints: [resolve(appRoot, 'src/preload/fit-ap-credential.ts')],
      outfile: resolve(productApp, 'dist/preload/fit-ap-credential.cjs') }),
  ])
  await writeFile(resolve(productApp, 'package.json'),
    JSON.stringify({
      name: 'netconsole-v2-product', version: V2_PRODUCT_VERSION, main: 'dist/main/index.cjs',
      build: {
        appId: 'com.loveok.netconsole.v2', productName: 'NetConsole V2', asar: true,
        icon: productIcon,
        electronVersion, forceCodeSigning: false,
        directories: { output: '../../dist/electron-v2-product' },
        files: ['dist/main/**/*', 'dist/preload/**/*', 'package.json'],
        extraResources: [{
          from: relative(productApp, resolve(appRoot, 'dist', 'package-resources', 'backend')).replaceAll('\\', '/'),
          to: 'backend',
        }],
        win: {
          executableName: 'NetConsoleV2',
          target: [{ target, arch: ['x64'] }],
          ...(target === 'portable'
            ? { artifactName: 'NetConsoleV2-${version}-${arch}-portable.${ext}' }
            : target === 'nsis'
              ? { artifactName: 'NetConsoleV2-${version}-${arch}-setup.${ext}' }
              : {}),
        },
        // Dual packaging uses the NSIS project config for both targets.
        // In the pinned builder, true omits UNPACK_DIR_NAME and uses per-run $PLUGINSDIR.
        ...(target === 'dir' ? {} : { portable: { unpackDirName: true } }),
        // V2 never uses the V1 HKLM DataRoot include; its operator authority is per-user.
        ...(target === 'nsis'
          ? { nsis: { oneClick: false, perMachine: false, allowToChangeInstallationDirectory: true,
            deleteAppDataOnUninstall: false, installerIcon: productIcon,
            uninstallerIcon: productIcon, installerHeaderIcon: productIcon } }
          : {}),
      },
    }))
  return productApp
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2)
  if (args.length === 1 && args[0] === '--v2-static') await buildStaticProduct()
  else if (args[0] === '--v2-product') {
    const target = args.length === 1
      ? 'dir'
      : args.length === 3 && args[1] === '--target'
        ? args[2]
        : args.length === 2 && args[1].startsWith('--target=')
          ? args[1].slice('--target='.length)
          : undefined
    if (!target) throw new Error('Unknown Electron build profile')
    await buildV2Product(undefined, target)
  }
  else if (!args.length) {
    const outputRoot = resolve(appRoot, 'dist')
    await rm(outputRoot, { recursive: true, force: true })
    await buildMain(outputRoot)
  } else throw new Error('Unknown Electron build profile')
}
