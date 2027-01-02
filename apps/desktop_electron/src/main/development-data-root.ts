import { existsSync, lstatSync, mkdirSync, realpathSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, dirname, isAbsolute, relative, resolve, sep } from 'node:path'

export type DesktopStorageMode = 'persistent' | 'isolated_test'

export interface DesktopStorageContext {
  mode: DesktopStorageMode
  persistent: boolean
  dataRoot: string
  runtimeRoot: string
  userDataRoot: string
  sessionDataRoot: string
  cacheRoot: string
  logsRoot: string
  crashDumpsRoot: string
  tempRoot: string
}

export interface DesktopStorageResolutionOptions {
  portableMode?: boolean
  portableAppRoot?: string
}

const configuredProjectRoot = process.env.NETCONSOLE_PROJECT_ROOT?.trim()
const projectRoot = configuredProjectRoot
  ? resolve(configuredProjectRoot)
  : resolve(process.cwd(), '..', '..')
export function resolveDesktopTestDataRoot(repositoryRoot: string): string {
  const repositoryParent = resolve(repositoryRoot, '..')
  const worktreesParent = ['development', 'verification', 'build'].includes(basename(repositoryParent).toLowerCase())
    ? resolve(repositoryParent, '..')
    : repositoryParent
  const workspaceRoot = basename(worktreesParent).toLowerCase() === 'worktrees'
    && basename(resolve(worktreesParent, '..')).toLowerCase() === 'netconsole-workspace'
    && existsSync(resolve(worktreesParent, '..', 'NetConsole', '.git'))
    ? resolve(worktreesParent, '..')
    : repositoryParent
  return resolve(workspaceRoot, 'test-data', 'NetConsole')
}
export const WINDOWS_TEST_DATA_ROOT = resolveDesktopTestDataRoot(projectRoot)
const FORBIDDEN_PERSISTENT_ROOTS = [
  'D:\\NetConsoleData',
  'D:\\NetConsoleData-dev',
  'G:\\NetConsoleData',
]

const V2_PERSISTENT_ROOT_MARKER = '.netconsole-v2-persistent'
const V2_DESKTOP_NOT_READY = 'V2_PERSISTENT_RUNTIME_NOT_WIRED'

function rejectLegacyDesktopOnV2Root(root: string): void {
  try {
    const canonical = safeRealPath(root)
    for (const candidate of [root, canonical]) {
      for (let current = candidate; ; current = dirname(current)) {
        if (basename(current).toLowerCase() === 'netconsoledata-dev-v2') {
          throw new Error(V2_DESKTOP_NOT_READY)
        }
        try {
          lstatSync(resolve(current, V2_PERSISTENT_ROOT_MARKER))
          throw new Error(V2_DESKTOP_NOT_READY)
        } catch (error) {
          const code = (error as NodeJS.ErrnoException).code
          if (code !== 'ENOENT' && code !== 'ENOTDIR') throw error
        }
        if (dirname(current) === current) break
      }
    }
  } catch {
    throw new Error(V2_DESKTOP_NOT_READY)
  }
}

export function resolveDesktopStorageContext(
  environment: NodeJS.ProcessEnv = process.env,
  systemTempRoot = tmpdir(),
  platform: NodeJS.Platform = process.platform,
  options: DesktopStorageResolutionOptions = {},
): DesktopStorageContext {
  const requestedMode = environment.NETCONSOLE_STORAGE_MODE?.trim() || 'persistent'
  const configuredRoot = environment.NETCONSOLE_DATA_ROOT?.trim()
  if (environment.NETCONSOLE_V2_PERSISTENT?.trim()) throw new Error(V2_DESKTOP_NOT_READY)
  if (configuredRoot && isAbsolute(configuredRoot)) rejectLegacyDesktopOnV2Root(resolve(configuredRoot))
  if (requestedMode === 'persistent') {
    if (environment.NETCONSOLE_DEV_TEMP_DATA_ROOT === '1' || environment.NETCONSOLE_DEV_TEMP_USER_DATA_ROOT) {
      throw new Error('Persistent desktop runtime must not use temporary storage markers')
    }
    if (!configuredRoot) {
      throw new Error('尚未配置 NetConsole 数据目录。请通过安装程序选择数据存放位置；优先推荐非系统盘，也可以使用 C:\\ProgramData\\NetConsole\\Data。')
    }
    const dataRoot = validatePersistentDataRoot(
      configuredRoot,
      environment,
      systemTempRoot,
      platform,
      options,
    )
    const runtimeRoot = environment.NETCONSOLE_RUNTIME_ROOT?.trim()
      ? validateRuntimeRoot(environment.NETCONSOLE_RUNTIME_ROOT, dataRoot, systemTempRoot, platform)
      : undefined
    return buildContext('persistent', dataRoot, runtimeRoot)
  }
  if (
    requestedMode !== 'isolated_test'
    || environment.NETCONSOLE_DEV_TEMP_DATA_ROOT !== '1'
    || environment.NETCONSOLE_RUNTIME_MODE !== 'test'
    || Boolean(environment.NETCONSOLE_V2_TEST_HOME)
  ) {
    throw new Error('Desktop storage mode is invalid')
  }
  if (!configuredRoot) throw new Error('Isolated desktop data root is missing')
  const dataRoot = validateIsolatedPath(configuredRoot, WINDOWS_TEST_DATA_ROOT)
  return buildContext('isolated_test', dataRoot)
}

export function ensureDesktopRuntimePaths(context: DesktopStorageContext): void {
  for (const path of [
    context.dataRoot,
    context.userDataRoot,
    context.sessionDataRoot,
    context.cacheRoot,
    context.logsRoot,
    context.crashDumpsRoot,
    context.tempRoot,
  ]) mkdirSync(path, { recursive: true })
}

export function cleanupIsolatedDesktopRuntime(value: string, testDataRoot = WINDOWS_TEST_DATA_ROOT): void {
  const target = validateIsolatedPath(value, testDataRoot)
  rmSync(target, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 })
}

function buildContext(mode: DesktopStorageMode, dataRoot: string, configuredRuntimeRoot?: string): DesktopStorageContext {
  const runtimeRoot = configuredRuntimeRoot || resolve(dataRoot, 'runtime')
  const electronRoot = resolve(runtimeRoot, 'electron')
  return {
    mode,
    persistent: mode === 'persistent',
    dataRoot,
    runtimeRoot,
    userDataRoot: resolve(electronRoot, 'user-data'),
    sessionDataRoot: resolve(electronRoot, 'session-data'),
    cacheRoot: resolve(electronRoot, 'cache'),
    logsRoot: resolve(runtimeRoot, 'logs'),
    crashDumpsRoot: resolve(electronRoot, 'crash-dumps'),
    tempRoot: resolve(runtimeRoot, 'temp'),
  }
}

function validateRuntimeRoot(
  value: string,
  dataRoot: string,
  systemTempRoot: string,
  platform: NodeJS.Platform,
): string {
  if (!isAbsolute(value)) throw new Error('NETCONSOLE_RUNTIME_ROOT must be an absolute path')
  const target = resolve(value)
  if (isPathWithinOrEqual(target, dataRoot)) {
    throw new Error('NETCONSOLE_RUNTIME_ROOT must be outside NETCONSOLE_DATA_ROOT')
  }
  if (isPathWithinOrEqual(target, systemTempRoot)) {
    throw new Error('NETCONSOLE_RUNTIME_ROOT must not use the system temporary directory')
  }
  if (platform === 'win32' && target.toLowerCase().startsWith('d:\\netconsoledata')) {
    throw new Error('NETCONSOLE_RUNTIME_ROOT must not overlap a NetConsole data root')
  }
  if (existsSync(target) && lstatSync(target).isSymbolicLink()) {
    throw new Error('NETCONSOLE_RUNTIME_ROOT must not be a symbolic link')
  }
  return target
}

function validateIsolatedPath(value: string, testDataRoot: string): string {
  const target = resolve(value)
  const root = resolve(testDataRoot)
  if (!isPathWithin(target, root)) {
    throw new Error('Refusing to use an unexpected isolated desktop runtime')
  }
  const realRoot = safeRealPath(root)
  const realTarget = safeRealPath(target)
  if (!isPathWithin(realTarget, realRoot) || isForbiddenPersistentRoot(realTarget)) {
    throw new Error('Refusing to use an isolated desktop runtime redirected outside the test-data root')
  }
  if (existsSync(target) && lstatSync(target).isSymbolicLink()) {
    throw new Error('Refusing to use a symbolic-link isolated desktop runtime')
  }
  return target
}

function validatePersistentDataRoot(
  value: string,
  environment: NodeJS.ProcessEnv,
  systemTempRoot: string,
  platform: NodeJS.Platform,
  options: DesktopStorageResolutionOptions,
): string {
  if (!value || !isAbsolute(value)) throw new Error('NETCONSOLE_DATA_ROOT must be an absolute path')
  const target = resolve(value)
  const temporary = resolve(systemTempRoot)
  if (isPathWithinOrEqual(target, temporary)) {
    throw new Error('NetConsole data root must not use the system temporary directory')
  }
  if (platform === 'win32') {
    const portableDefault = options.portableMode && options.portableAppRoot
      ? resolve(options.portableAppRoot, 'data')
      : undefined
    const portableApplicationRoot = options.portableMode && options.portableAppRoot
      ? resolve(options.portableAppRoot)
      : undefined
    if (
      portableApplicationRoot
      && isPathWithinOrEqual(target, portableApplicationRoot)
      && target !== portableDefault
    ) {
      throw new Error(`便携版数据根不得位于程序目录：${target}`)
    }
    const forbiddenRoots: Array<[string, string | undefined]> = [
      ['程序安装目录', environment.ProgramFiles],
      ['程序安装目录', environment['ProgramFiles(x86)']],
      ['程序安装目录', environment.ProgramW6432],
    ]
    for (const [label, rawRoot] of forbiddenRoots) {
      if (!rawRoot || !isAbsolute(rawRoot)) continue
      const root = resolve(rawRoot)
      if (isPathWithinOrEqual(target, root)) {
        if (target === portableDefault) continue
        throw new Error(`NetConsole 数据根不得位于${label}：${target}`)
      }
    }
  }
  return target
}

function safeRealPath(value: string): string {
  let cursor = resolve(value)
  const missing: string[] = []
  while (!existsSync(cursor)) {
    const parent = dirname(cursor)
    if (parent === cursor) return resolve(value)
    missing.unshift(basename(cursor))
    cursor = parent
  }
  return resolve(realpathSync.native(cursor), ...missing)
}

function isPathWithin(candidate: string, parent: string): boolean {
  const child = relative(parent, candidate)
  return child !== '' && child !== '..' && !child.startsWith(`..${sep}`) && !isAbsolute(child)
}

function isPathWithinOrEqual(candidate: string, parent: string): boolean {
  const normalizedCandidate = resolve(candidate)
  const normalizedParent = resolve(parent)
  return normalizedCandidate === normalizedParent || isPathWithin(normalizedCandidate, normalizedParent)
}

function isForbiddenPersistentRoot(value: string): boolean {
  if (value.toLowerCase().split(sep).some((part) => part === 'netconsoledata-dev' || part === 'netconsoledata-dev-v2')) return true
  return FORBIDDEN_PERSISTENT_ROOTS.some((root) => isPathWithinOrEqual(value, root))
}
