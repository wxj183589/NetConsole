import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import {
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  realpathSync,
  statSync,
  writeFileSync,
} from 'node:fs'
import { dirname, isAbsolute, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { buildV2Product, V2_PRODUCT_VERSION } from './build.mjs'

export const V2_PACKAGER_ROOT_ENV = 'NETCONSOLE_V2_PACKAGER_ROOT'
export const V2_PNPM_PATH_ENV = 'NETCONSOLE_PNPM_PATH'
export const V2_PNPM_VERSION = '11.16.0'
export const WINDOWS_MAX_PATH = 260
export const V2_PRODUCT_TARGETS = Object.freeze(['portable', 'nsis'])
export const V2_PRODUCT_BUILD_METADATA_SCHEMA = 'netconsole.v2-product-build-metadata.v3'
export const V2_PRODUCT_BUILD_METADATA_NAME = 'v2-product-build-metadata.json'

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

function sha256AsarFile(asarPath, relativePath) {
  const archive = readFileSync(asarPath)
  const headerSize = archive.readUInt32LE(12)
  const header = JSON.parse(archive.subarray(16, 16 + headerSize).toString('utf8'))
  const entry = relativePath.split('/').reduce((current, part) => current?.files?.[part], header)
  if (!entry || typeof entry.size !== 'number' || entry.offset === undefined) {
    throw new Error(`V2 prepared dir app.asar is missing ${relativePath}`)
  }
  // Electron ASAR stores the data area after the 8-byte pickle-size prefix.
  const start = 8 + archive.readUInt32LE(4) + Number(entry.offset)
  return createHash('sha256').update(archive.subarray(start, start + entry.size)).digest('hex')
}

function commandOutput(command, args, cwd) {
  return execFileSync(command, args, {
    cwd,
    env: process.env,
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  }).trim()
}

export function createNodeScriptInvocation(scriptPath, args = []) {
  return { command: process.execPath, args: [scriptPath, ...args] }
}

export function createPnpmInvocation(
  args = [],
  {
    env = process.env,
    platform = process.platform,
    nodePath = process.execPath,
  } = {},
) {
  const configured = env[V2_PNPM_PATH_ENV]?.trim()
  const lifecycleScript = env.npm_execpath?.trim()
  const candidate = configured || lifecycleScript
  if (candidate) {
    if (!isAbsolute(candidate) || !existsSync(candidate)) {
      throw new Error(`${configured ? V2_PNPM_PATH_ENV : 'npm_execpath'} must point to an existing absolute pnpm CLI`)
    }
    const isNodeScript = /\.(?:c?js|mjs)$/iu.test(candidate)
    const isPnpmScript = /(?:^|[\\/])pnpm\.(?:c?js|mjs)$/iu.test(candidate)
    if (platform === 'win32' && isPnpmScript) {
      const corepackPath = resolve(dirname(nodePath), 'corepack.cmd')
      if (existsSync(corepackPath)) {
        const comspec = env.ComSpec || env.COMSPEC || 'cmd.exe'
        return {
          command: comspec,
          args: ['/d', '/s', '/c', 'call', corepackPath, `pnpm@${V2_PNPM_VERSION}`, ...args],
        }
      }
    }
    if (platform !== 'win32' || isNodeScript) {
      return {
        command: platform === 'win32' && isNodeScript ? nodePath : candidate,
        args: platform === 'win32' && isNodeScript ? [candidate, ...args] : args,
      }
    }
    const comspec = env.ComSpec || env.COMSPEC || 'cmd.exe'
    return {
      command: comspec,
      args: [
        '/d',
        '/s',
        '/c',
        'call',
        candidate,
        ...args,
      ],
    }
  }

  if (platform === 'win32') {
    const corepackPath = resolve(dirname(nodePath), 'corepack.cmd')
    if (existsSync(corepackPath)) {
      const comspec = env.ComSpec || env.COMSPEC || 'cmd.exe'
      return {
        command: comspec,
        args: [
          '/d',
          '/s',
          '/c',
          'call',
          corepackPath,
          `pnpm@${V2_PNPM_VERSION}`,
          ...args,
        ],
      }
    }
  }

  throw new Error(
    `V2 Product requires the trusted process-only pnpm resolver (${V2_PNPM_PATH_ENV}) or the Node.js Corepack shim`,
  )
}

function runPnpm(args, cwd, { capture = false } = {}) {
  const invocation = createPnpmInvocation(args)
  const output = execFileSync(invocation.command, invocation.args, {
    cwd,
    env: process.env,
    encoding: capture ? 'utf8' : undefined,
    stdio: capture ? ['ignore', 'pipe', 'pipe'] : 'inherit',
    windowsHide: true,
  })
  return capture ? output.trim() : undefined
}

function verifyPinnedPnpm(cwd) {
  const version = runPnpm(['--version'], cwd, { capture: true })
  if (version !== V2_PNPM_VERSION) {
    throw new Error(`V2 Product requires pnpm ${V2_PNPM_VERSION}; resolved ${version || '<empty>'}`)
  }
  return version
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

function backendBuildMetadataPath(backendRoot) {
  const candidates = [
    join(backendRoot, '_internal', 'netconsole', 'assets', 'runtime', 'build-metadata.json'),
    join(backendRoot, 'netconsole', 'assets', 'runtime', 'build-metadata.json'),
  ]
  return candidates.find((path) => existsSync(path))
}

function productRendererEvidence(backendRoot, backendMetadata, sourceCommit) {
  const rendererRoot = [
    join(backendRoot, '_internal', 'netconsole', 'assets', 'desktop_renderer'),
    join(backendRoot, 'netconsole', 'assets', 'desktop_renderer'),
  ].find((root) => existsSync(join(root, 'desktop-renderer-build-meta.json')))
  if (!rendererRoot || !existsSync(join(rendererRoot, 'index.html'))) {
    throw new Error('V2 prepared Renderer build metadata is missing')
  }
  const path = join(rendererRoot, 'desktop-renderer-build-meta.json')
  const renderer = readJson(path)
  const backend = readJson(backendMetadata)
  if (backend.app_version !== V2_PRODUCT_VERSION || backend.product_version !== V2_PRODUCT_VERSION) {
    throw new Error('V2 prepared Backend version does not match the current product')
  }
  if (typeof sourceCommit !== 'string' || !/^[0-9a-f]{40}$/u.test(sourceCommit)) {
    throw new Error('V2 prepared Renderer source commit is not a complete SHA')
  }
  const expectedIdentity = renderer.build_dirty ? `${sourceCommit}-dirty` : sourceCommit
  if (
    renderer.app_version !== V2_PRODUCT_VERSION
    || renderer.product_version !== V2_PRODUCT_VERSION
    || !Number.isInteger(renderer.build_number) || renderer.build_number < 0 || renderer.build_number > 65535
    || typeof renderer.build_source !== 'string' || !renderer.build_source
    || !Number.isInteger(renderer.navigation_schema_version) || renderer.navigation_schema_version < 1
    || renderer.file_version !== `${V2_PRODUCT_VERSION}.${renderer.build_number}`
    || renderer.git_commit_full !== sourceCommit
    || renderer.git_commit_short !== sourceCommit.slice(0, 8)
    || renderer.frontend_commit !== sourceCommit
    || renderer.backend_commit !== sourceCommit
    || renderer.git_commit !== expectedIdentity
    || renderer.build_id !== `${V2_PRODUCT_VERSION}+${expectedIdentity}`
    || renderer.build_time !== renderer.build_time_utc
    || typeof renderer.build_time_utc !== 'string'
    || !renderer.build_time_utc.endsWith('Z')
    || typeof renderer.build_dirty !== 'boolean'
    || typeof renderer.published !== 'boolean'
    || ['app_version', 'product_version', 'file_version',
      'git_commit_full', 'git_commit_short', 'frontend_commit', 'backend_commit',
      'build_time_utc', 'build_dirty', 'build_source', 'build_number', 'published']
      .some((field) => renderer[field] !== backend[field])
  ) {
    throw new Error('V2 prepared Renderer version or provenance does not match the current product')
  }
  return {
    version: renderer.app_version,
    build_metadata_sha256: sha256(path),
    build_git_commit_full: renderer.git_commit_full,
  }
}

export function createPreparedBundleMetadata(
  productApp,
  backendRoot,
  sourceCommit = commandOutput('git', ['rev-parse', 'HEAD'], projectRoot),
) {
  const productPackagePath = join(productApp, 'package.json')
  const productPackage = readJson(productPackagePath)
  const productFiles = {
    main: join(productApp, 'dist', 'main', 'index.cjs'),
    preload: join(productApp, 'dist', 'preload', 'persistent-catalog.cjs'),
  }
  const backendExecutable = join(backendRoot, 'NetConsoleBackend.exe')
  const backendMetadata = backendBuildMetadataPath(backendRoot)
  if (
    productPackage.name !== 'netconsole-v2-product'
    || productPackage.version !== V2_PRODUCT_VERSION
    || productPackage.main !== 'dist/main/index.cjs'
    || productPackage.build?.appId !== 'com.loveok.netconsole.v2'
    || Object.values(productFiles).some((path) => !existsSync(path))
    || !existsSync(backendExecutable)
    || !backendMetadata
  ) {
    throw new Error('V2 prepared source evidence is missing or not generated for the current product')
  }

  const backendBuild = readJson(backendMetadata)
  if (
    backendBuild.git_commit_full !== sourceCommit
    || backendBuild.frontend_commit !== sourceCommit
    || backendBuild.backend_commit !== sourceCommit
  ) {
    throw new Error(
      `V2 prepared Backend metadata commit mismatch: expected ${sourceCommit}, got ${backendBuild.git_commit_full || '<missing>'}`,
    )
  }

  return {
    schema: V2_PRODUCT_BUILD_METADATA_SCHEMA,
    source_git_commit: sourceCommit,
    product_app: {
      name: productPackage.name,
      version: productPackage.version,
      app_id: productPackage.build.appId,
      main_sha256: sha256(productFiles.main),
      preload_sha256: sha256(productFiles.preload),
    },
    backend: {
      version: backendBuild.product_version,
      executable_sha256: sha256(backendExecutable),
      build_metadata_sha256: sha256(backendMetadata),
      build_git_commit_full: backendBuild.git_commit_full,
    },
    renderer: productRendererEvidence(backendRoot, backendMetadata, sourceCommit),
  }
}

export function stagePreparedBundleMetadata(productApp, metadata) {
  const metadataPath = join(productApp, V2_PRODUCT_BUILD_METADATA_NAME)
  writeFileSync(metadataPath, `${JSON.stringify(metadata, null, 2)}\n`, 'utf8')
  const packagePath = join(productApp, 'package.json')
  const productPackage = readJson(packagePath)
  const extraResources = Array.isArray(productPackage.build?.extraResources)
    ? productPackage.build.extraResources.filter((resource) => resource?.to !== V2_PRODUCT_BUILD_METADATA_NAME)
    : []
  productPackage.build.extraResources = [
    ...extraResources,
    { from: V2_PRODUCT_BUILD_METADATA_NAME, to: V2_PRODUCT_BUILD_METADATA_NAME },
  ]
  writeFileSync(packagePath, `${JSON.stringify(productPackage, null, 2)}\n`, 'utf8')
  return metadataPath
}

function assertPreparedMetadata(actual, expected) {
  const { prepared_app_asar_sha256: _preparedAppAsarSha256, ...actualEvidence } = actual
  if (JSON.stringify(actualEvidence) !== JSON.stringify(expected)) {
    throw new Error('V2 prepared dir build metadata does not match the current product source evidence')
  }
}

export function finalizePreparedBundleMetadata(unpackedRoot) {
  const root = resolve(unpackedRoot)
  const metadataPath = join(root, 'resources', V2_PRODUCT_BUILD_METADATA_NAME)
  const metadata = readJson(metadataPath)
  metadata.prepared_app_asar_sha256 = sha256(join(root, 'resources', 'app.asar'))
  writeFileSync(metadataPath, `${JSON.stringify(metadata, null, 2)}\n`, 'utf8')
}

export function verifyPreparedBundle(unpackedRoot, expectedMetadata, { requireAppAsarHash = true } = {}) {
  const root = resolve(unpackedRoot)
  const preparedBackendRoot = join(root, 'resources', 'backend')
  const preparedBackendMetadata = backendBuildMetadataPath(preparedBackendRoot)
  const requiredFiles = [
    join(root, 'NetConsoleV2.exe'),
    join(root, 'resources', 'app.asar'),
    join(preparedBackendRoot, 'NetConsoleBackend.exe'),
    join(root, 'resources', V2_PRODUCT_BUILD_METADATA_NAME),
  ]
  const missing = requiredFiles.filter((path) => !existsSync(path) || !statSync(path).isFile())
  if (!preparedBackendMetadata) missing.push(join(preparedBackendRoot, '_internal', 'netconsole', 'assets', 'runtime', 'build-metadata.json'))
  if (missing.length) {
    throw new Error(`V2 prepared dir bundle is incomplete: ${missing.join(', ')}`)
  }
  const metadata = readJson(join(root, 'resources', V2_PRODUCT_BUILD_METADATA_NAME))
  if (metadata.schema !== V2_PRODUCT_BUILD_METADATA_SCHEMA) {
    throw new Error(`V2 prepared dir build metadata schema mismatch: ${metadata.schema || '<missing>'}`)
  }
  if (metadata.product_app?.version !== V2_PRODUCT_VERSION || metadata.backend?.version !== V2_PRODUCT_VERSION) {
    throw new Error('V2 prepared dir product and Backend version must match the current product')
  }
  if (expectedMetadata) assertPreparedMetadata(metadata, expectedMetadata)
  const preparedBackend = join(preparedBackendRoot, 'NetConsoleBackend.exe')
  if (metadata.backend?.executable_sha256 !== sha256(preparedBackend)) {
    throw new Error('V2 prepared dir Backend EXE hash does not match its build metadata')
  }
  if (metadata.backend?.build_metadata_sha256 !== sha256(preparedBackendMetadata)) {
    throw new Error('V2 prepared dir Backend build metadata hash does not match its source evidence')
  }
  const rendererEvidence = productRendererEvidence(preparedBackendRoot, preparedBackendMetadata, metadata.source_git_commit)
  if (JSON.stringify(metadata.renderer) !== JSON.stringify(rendererEvidence)) {
    throw new Error('V2 prepared dir Renderer metadata hash does not match its source evidence')
  }
  const preparedAppAsarSha256 = sha256(join(root, 'resources', 'app.asar'))
  const preparedAppAsar = join(root, 'resources', 'app.asar')
  for (const [path, expectedHash] of [
    ['dist/main/index.cjs', metadata.product_app?.main_sha256],
    ['dist/preload/persistent-catalog.cjs', metadata.product_app?.preload_sha256],
  ]) {
    if (expectedHash !== sha256AsarFile(preparedAppAsar, path)) {
      throw new Error(`V2 prepared dir app.asar ${path} hash does not match its source evidence`)
    }
  }
  if (
    metadata.prepared_app_asar_sha256
    && metadata.prepared_app_asar_sha256 !== preparedAppAsarSha256
  ) {
    throw new Error('V2 prepared dir app.asar hash does not match its build metadata')
  }
  if (requireAppAsarHash && !metadata.prepared_app_asar_sha256) {
    throw new Error('V2 prepared dir build metadata has no app.asar hash')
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

function runNodeScript(scriptPath, args, cwd) {
  const invocation = createNodeScriptInvocation(scriptPath, args)
  execFileSync(invocation.command, invocation.args, {
    cwd,
    env: process.env,
    stdio: 'inherit',
    windowsHide: true,
  })
}

function runPackagePrepare() {
  runNodeScript(join(appRoot, 'node_modules', 'typescript', 'bin', 'tsc'), ['--noEmit', '-p', 'tsconfig.json'], appRoot)
  runNodeScript(join(appRoot, 'scripts', 'package.mjs'), ['--v2-product'], appRoot)
}

export function verifyReusablePreparedBundle(unpackedRoot, expectedMetadata) {
  const root = verifyPreparedBundle(unpackedRoot, expectedMetadata)
  runNodeScript(join(appRoot, 'scripts', 'package.mjs'), [
    '--validate-v2-backend-archive', join(root, 'resources', 'backend'),
  ], appRoot)
  return root
}

export function parseV2ProductArgs(args) {
  let target = 'both'
  let preparedDir
  let separatorSeen = false
  for (let index = 0; index < args.length; index += 1) {
    const arg = args[index]
    if (arg === '--' && !separatorSeen) separatorSeen = true
    else if (arg === '--target') target = args[++index]
    else if (arg.startsWith('--target=')) target = arg.slice('--target='.length)
    else if (arg === '--prepared-dir') preparedDir = args[++index] ?? ''
    else if (arg.startsWith('--prepared-dir=')) preparedDir = arg.slice('--prepared-dir='.length)
    else throw new Error(`Unknown V2 product packaging argument: ${arg}`)
  }
  if (!['both', ...V2_PRODUCT_TARGETS].includes(target)) {
    throw new Error(`Unsupported V2 Product packaging target: ${target}`)
  }
  if (preparedDir !== undefined && !isAbsolute(preparedDir)) {
    throw new Error('--prepared-dir must be an absolute path to an existing V2 win-unpacked directory')
  }
  return { target, preparedDir }
}

export async function packageV2Product(args = process.argv.slice(2)) {
  const options = parseV2ProductArgs(args)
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
  const backendRoot = resolve(appRoot, 'dist', 'package-resources', 'backend')
  let unpackedRoot
  if (options.preparedDir) {
    const expectedMetadata = createPreparedBundleMetadata(productApp, backendRoot)
    unpackedRoot = verifyReusablePreparedBundle(options.preparedDir, expectedMetadata)
  } else {
    const candidate = join(defaultOutputRoot, 'win-unpacked')
    if (existsSync(candidate)) {
      throw new Error(
        `V2 prepared dir already exists; use --prepared-dir to reuse it instead of rebuilding: ${candidate}`,
      )
    }
    verifyPinnedPnpm(appRoot)
    runPackagePrepare()
    // Keep the shared NSIS policy in the project config; --dir still creates the single prepared bundle.
    await buildV2Product(productApp, 'nsis')
    const expectedMetadata = createPreparedBundleMetadata(productApp, backendRoot)
    stagePreparedBundleMetadata(productApp, expectedMetadata)
    runNodeScript(packager.builderCliPath, ['--projectDir', productApp, '--dir', '--win', '--x64'], appRoot)
    verifyPreparedBundle(candidate, expectedMetadata, { requireAppAsarHash: false })
    finalizePreparedBundleMetadata(candidate)
    unpackedRoot = verifyPreparedBundle(candidate, expectedMetadata)
  }

  if (!existsSync(join(productApp, 'package.json'))) {
    throw new Error(`V2 product project metadata is missing: ${join(productApp, 'package.json')}`)
  }
  mkdirSync(defaultOutputRoot, { recursive: true })
  for (const target of targets) {
    const argsForTarget = createPrepackagedBuildArgs(target, productApp, unpackedRoot)
    runNodeScript(packager.builderCliPath, argsForTarget, appRoot)
  }
  return { preparedDir: unpackedRoot, targets }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  packageV2Product().catch((error) => {
    console.error(`V2 product packaging failed: ${error.message}`)
    process.exitCode = 1
  })
}
