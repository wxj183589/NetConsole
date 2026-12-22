import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, readdirSync, realpathSync, statSync } from 'node:fs'
import { dirname, isAbsolute, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { buildV2Product } from './build.mjs'

export const V2_PACKAGER_ROOT_ENV = 'NETCONSOLE_V2_PACKAGER_ROOT'
export const WINDOWS_MAX_PATH = 260
export const V2_PRODUCT_TARGETS = Object.freeze(['portable', 'nsis'])

const appRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const projectRoot = resolve(appRoot, '..', '..')
const defaultProductApp = resolve(projectRoot, 'dist', 'v2-product-app')
const defaultOutputRoot = resolve(projectRoot, 'dist', 'electron-v2-product')

export function nsisTemplatePathDiagnostic(templatePath) {
  const length = templatePath.length
  if (length < WINDOWS_MAX_PATH) return null
  return [
    `V2_NSIS_TEMPLATE_PATH_TOO_LONG: ${length} characters (Win32 MAX_PATH=${WINDOWS_MAX_PATH})`,
    templatePath,
    'Use an already installed, verified short packager root; this workflow does not install dependencies or change Windows long-path/security settings.',
  ].join('\n')
}

function readJson(path) {
  return JSON.parse(readFileSync(path, 'utf8'))
}

function sha256(path) {
  return createHash('sha256').update(readFileSync(path)).digest('hex')
}

function packagePath(root, packageName) {
  const direct = join(root, 'node_modules', packageName, 'package.json')
  if (existsSync(direct)) return resolve(direct)

  const virtualStore = join(root, 'node_modules', '.pnpm')
  if (existsSync(virtualStore)) {
    const candidates = readdirSync(virtualStore)
      .filter((name) => name.startsWith(`${packageName}@`))
      .sort()
    for (const candidate of candidates) {
      const nested = join(virtualStore, candidate, 'node_modules', packageName, 'package.json')
      if (existsSync(nested)) return resolve(nested)
    }
  }
  throw new Error(`V2 packager missing ${packageName}/package.json under ${root}`)
}

export function inspectPackagerRoot(root) {
  const resolvedRoot = resolve(root)
  const builderPackagePath = join(resolvedRoot, 'node_modules', 'electron-builder', 'package.json')
  const builderCliPath = join(resolvedRoot, 'node_modules', 'electron-builder', 'cli.js')
  if (!existsSync(builderPackagePath) || !existsSync(builderCliPath)) {
    throw new Error(`V2 packager missing electron-builder CLI under ${resolvedRoot}`)
  }
  const appBuilderPackagePath = packagePath(resolvedRoot, 'app-builder-lib')
  const appBuilderRoot = dirname(appBuilderPackagePath)
  const nsisTemplatePath = join(
    appBuilderRoot,
    'templates',
    'nsis',
    'include',
    'allowOnlyOneInstallerInstance.nsh',
  )
  if (!existsSync(nsisTemplatePath)) {
    throw new Error(`V2 packager missing NSIS template: ${nsisTemplatePath}`)
  }
  const resolvedNsisTemplatePath = realpathSync(nsisTemplatePath)
  return {
    root: resolvedRoot,
    builderCliPath: resolve(builderCliPath),
    builderPackagePath: resolve(builderPackagePath),
    builderPackage: readJson(builderPackagePath),
    appBuilderPackagePath,
    appBuilderPackage: readJson(appBuilderPackagePath),
    nsisTemplatePath: resolvedNsisTemplatePath,
    hashes: {
      builderCli: sha256(builderCliPath),
      builderPackage: sha256(builderPackagePath),
      appBuilderPackage: sha256(appBuilderPackagePath),
      nsisTemplate: sha256(nsisTemplatePath),
    },
  }
}

export function verifyShortPackagerRoot(root, canonical, pinnedBuilderVersion) {
  const candidate = inspectPackagerRoot(root)
  const candidateManifestPath = join(candidate.root, 'package.json')
  const candidateLockPath = join(candidate.root, 'pnpm-lock.yaml')
  if (!existsSync(candidateManifestPath) || !existsSync(candidateLockPath)) {
    throw new Error(
      `V2 short packager must include package.json and the exact pnpm-lock.yaml provenance: ${candidate.root}`,
    )
  }
  const candidateManifest = readJson(candidateManifestPath)
  if (candidateManifest.devDependencies?.['electron-builder'] !== pinnedBuilderVersion) {
    throw new Error(
      `V2 short packager electron-builder is not pinned to ${pinnedBuilderVersion}: ${candidate.root}`,
    )
  }
  if (sha256(candidateLockPath) !== canonical.lockHash) {
    throw new Error('V2 short packager pnpm-lock.yaml does not match the project lockfile')
  }
  for (const [name, hash] of Object.entries(canonical.hashes)) {
    if (candidate.hashes[name] !== hash) {
      throw new Error(`V2 short packager ${name} hash does not match the pinned project dependency`)
    }
  }
  if (candidate.builderPackage.version !== pinnedBuilderVersion) {
    throw new Error(`V2 short packager electron-builder version mismatch: ${candidate.builderPackage.version}`)
  }
  if (candidate.appBuilderPackage.version !== pinnedBuilderVersion) {
    throw new Error(`V2 short packager app-builder-lib version mismatch: ${candidate.appBuilderPackage.version}`)
  }
  return candidate
}

function resolvePackager() {
  const projectPackage = readJson(join(appRoot, 'package.json'))
  const pinnedBuilderVersion = projectPackage.devDependencies?.['electron-builder']
  if (typeof pinnedBuilderVersion !== 'string' || !/^\d+\.\d+\.\d+$/u.test(pinnedBuilderVersion)) {
    throw new Error('V2 Product requires an exact pinned electron-builder version')
  }

  const canonical = inspectPackagerRoot(appRoot)
  if (canonical.builderPackage.version !== pinnedBuilderVersion) {
    throw new Error(
      `Project electron-builder version mismatch: ${canonical.builderPackage.version} != ${pinnedBuilderVersion}`,
    )
  }
  if (canonical.appBuilderPackage.version !== pinnedBuilderVersion) {
    throw new Error(
      `Project app-builder-lib version mismatch: ${canonical.appBuilderPackage.version} != ${pinnedBuilderVersion}`,
    )
  }
  const lockPath = join(appRoot, 'pnpm-lock.yaml')
  if (!existsSync(lockPath)) throw new Error(`Project lockfile is missing: ${lockPath}`)
  canonical.lockHash = sha256(lockPath)

  const configured = process.env[V2_PACKAGER_ROOT_ENV]?.trim()
  if (!configured) return canonical
  if (!isAbsolute(configured)) {
    throw new Error(`${V2_PACKAGER_ROOT_ENV} must be an absolute path to an existing preinstalled packager root`)
  }
  return verifyShortPackagerRoot(configured, canonical, pinnedBuilderVersion)
}

export function verifyPreparedBundle(unpackedRoot) {
  const root = resolve(unpackedRoot)
  const requiredFiles = [
    join(root, 'NetConsoleV2.exe'),
    join(root, 'resources', 'app.asar'),
    join(root, 'resources', 'backend', 'NetConsoleBackend.exe'),
  ]
  const missing = requiredFiles.filter((path) => !existsSync(path) || !statSync(path).isFile())
  if (missing.length) {
    throw new Error(`V2 prepared dir bundle is incomplete: ${missing.join(', ')}`)
  }
  return root
}

export function createPrepackagedBuildArgs(target, productApp, unpackedRoot) {
  if (!V2_PRODUCT_TARGETS.includes(target)) {
    throw new Error(`Unsupported V2 prepackaged target: ${target}`)
  }
  const artifactSuffix = target === 'portable' ? 'portable' : 'setup'
  return [
    '--projectDir',
    productApp,
    '--prepackaged',
    unpackedRoot,
    '--win',
    target,
    '--x64',
    `--config.win.artifactName=NetConsoleV2-\${version}-\${arch}-${artifactSuffix}.\${ext}`,
  ]
}

function run(command, args, cwd) {
  execFileSync(command, args, {
    cwd,
    env: process.env,
    stdio: 'inherit',
    windowsHide: true,
  })
}

function parseArgs(args) {
  let target = 'both'
  let preparedDir
  for (let index = 0; index < args.length; index += 1) {
    const arg = args[index]
    if (arg === '--target') target = args[++index]
    else if (arg.startsWith('--target=')) target = arg.slice('--target='.length)
    else if (arg === '--prepared-dir') preparedDir = args[++index]
    else if (arg.startsWith('--prepared-dir=')) preparedDir = arg.slice('--prepared-dir='.length)
    else throw new Error(`Unknown V2 product packaging argument: ${arg}`)
  }
  if (!['both', ...V2_PRODUCT_TARGETS].includes(target)) {
    throw new Error(`Unsupported V2 Product packaging target: ${target}`)
  }
  if (preparedDir && !isAbsolute(preparedDir)) {
    throw new Error('--prepared-dir must be an absolute path to an existing V2 win-unpacked directory')
  }
  return { target, preparedDir }
}

export async function packageV2Product(args = process.argv.slice(2)) {
  const options = parseArgs(args)
  const packager = resolvePackager()
  const targets = options.target === 'both' ? [...V2_PRODUCT_TARGETS] : [options.target]
  if (targets.includes('nsis')) {
    const diagnostic = nsisTemplatePathDiagnostic(packager.nsisTemplatePath)
    if (diagnostic) {
      throw new Error(
        `${diagnostic}\nSet ${V2_PACKAGER_ROOT_ENV} to a verified short root and retry with the same prepared dir:\n` +
        `$env:${V2_PACKAGER_ROOT_ENV} = '<absolute-short-packager-root>'\n` +
        `pnpm --dir '${appRoot}' run package:v2-product:nsis -- --prepared-dir '<absolute-win-unpacked>'`,
      )
    }
  }

  const productApp = defaultProductApp
  let unpackedRoot
  if (options.preparedDir) {
    unpackedRoot = verifyPreparedBundle(options.preparedDir)
  } else {
    const candidate = join(defaultOutputRoot, 'win-unpacked')
    if (existsSync(candidate)) {
      throw new Error(
        `V2 prepared dir already exists; use --prepared-dir to reuse it instead of rebuilding: ${candidate}`,
      )
    }
    const pnpm = process.platform === 'win32' ? 'pnpm.cmd' : 'pnpm'
    run(pnpm, ['run', 'package:prepare'], appRoot)
    // Keep the shared NSIS policy in the project config; --dir still creates the single prepared bundle.
    await buildV2Product(productApp, 'nsis')
    run(packager.builderCliPath, ['--projectDir', productApp, '--dir', '--win', '--x64'], appRoot)
    unpackedRoot = verifyPreparedBundle(candidate)
  }

  if (!existsSync(join(productApp, 'package.json'))) {
    throw new Error(`V2 product project metadata is missing: ${join(productApp, 'package.json')}`)
  }
  mkdirSync(defaultOutputRoot, { recursive: true })
  for (const target of targets) {
    const argsForTarget = createPrepackagedBuildArgs(target, productApp, unpackedRoot)
    run(packager.builderCliPath, argsForTarget, appRoot)
  }
  return { preparedDir: unpackedRoot, targets }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  packageV2Product().catch((error) => {
    console.error(`V2 product packaging failed: ${error.message}`)
    process.exitCode = 1
  })
}
