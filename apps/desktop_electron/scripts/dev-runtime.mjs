import { randomUUID } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { existsSync, lstatSync, mkdirSync, mkdtempSync, readdirSync, realpathSync, rmdirSync, unlinkSync, writeFileSync } from 'node:fs'
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path'

const repositoryRoot = resolveRepositoryRoot()
const repositoryParent = resolve(repositoryRoot, '..')
const worktreesParent = ['development', 'verification', 'build'].includes(basename(repositoryParent).toLowerCase())
  ? resolve(repositoryParent, '..')
  : repositoryParent
const workspaceRoot = basename(worktreesParent).toLowerCase() === 'worktrees'
  && basename(resolve(worktreesParent, '..')).toLowerCase() === 'netconsole-workspace'
  && existsSync(resolve(worktreesParent, '..', 'NetConsole', '.git'))
  ? resolve(worktreesParent, '..')
  : repositoryParent
const WINDOWS_TEST_DATA_ROOT = resolve(workspaceRoot, 'test-data', 'NetConsole')
const ownedRuns = new Map()
const FORBIDDEN_PERSISTENT_ROOTS = [
  'D:\\NetConsoleData',
  'D:\\NetConsoleData-dev',
  'G:\\NetConsoleData',
]

function resolveRepositoryRoot() {
  const configuredProjectRoot = process.env.NETCONSOLE_PROJECT_ROOT?.trim()
  if (configuredProjectRoot) return resolve(configuredProjectRoot)

  const entryPath = process.argv[1]
  if (entryPath && basename(dirname(resolve(entryPath))).toLowerCase() === 'scripts') {
    return resolve(dirname(resolve(entryPath)), '..', '..', '..')
  }
  return resolve(process.cwd(), '..', '..')
}

export function resolveDevelopmentIsolation({
  codex = false,
  smoke = false,
  taskCenterSmoke = false,
  workspaceTraySmoke = false,
  explicitRoot = '',
} = {}) {
  return Boolean(codex || smoke || taskCenterSmoke || workspaceTraySmoke || explicitRoot)
}

export function discoverProjectPython({ projectRoot, commonRoot, environment = process.env, platform = process.platform, probe = true, log = () => undefined }) {
  log('ELECTRON_PYTHON_DISCOVERY_START')
  const relative = platform === 'win32' ? ['.venv', 'Scripts', 'python.exe'] : ['.venv', 'bin', 'python']
  const candidates = [
    ...(environment.NETCONSOLE_PYTHON ? [{ path: resolve(environment.NETCONSOLE_PYTHON), source: 'environment' }] : []),
    { path: resolve(projectRoot, ...relative), source: 'checkout' },
    ...(commonRoot && resolve(commonRoot) !== resolve(projectRoot)
      ? [{ path: resolve(commonRoot, ...relative), source: 'common-worktree' }]
      : []),
  ]
  const selected = candidates.find((candidate) => existsSync(candidate.path))
  if (!selected) {
    log('ELECTRON_PYTHON_DISCOVERY_FAILED')
    throw new Error(`未找到项目 Python 运行时；已检查：${candidates.map((item) => item.source).join('、')}`)
  }
  if (probe) {
    try {
      execFileSync(selected.path, ['--version'], { stdio: 'ignore', windowsHide: true })
    } catch {
      log('ELECTRON_PYTHON_DISCOVERY_FAILED')
      throw new Error(`项目 Python 无法执行（来源：${selected.source}），请修复虚拟环境后重试`)
    }
  }
  log('ELECTRON_PYTHON_DISCOVERY_SELECTED', selected.source)
  return selected.path
}

export function resolveTestArtifactPath(section, taskId) {
  return validateIsolatedRoot(resolve(WINDOWS_TEST_DATA_ROOT, section, taskId, randomUUID()), WINDOWS_TEST_DATA_ROOT)
}

export function createIsolatedRuntime(testDataRoot = WINDOWS_TEST_DATA_ROOT, explicitRoot = '', taskId = 'electron-dev') {
  if (process.env.NETCONSOLE_V2_TEST_HOME) throw new Error('External V2 TEST enrollment has been retired')
  if (!/^[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}$/.test(taskId)) throw new Error('Invalid isolated runtime task ID')
  const base = resolve(testDataRoot)
  const runParent = validateIsolatedRoot(resolve(base, '_runs', taskId), base)
  if (!explicitRoot) mkdirSync(runParent, { recursive: true })
  const root = explicitRoot ? validateIsolatedRoot(explicitRoot, base) : mkdtempSync(join(runParent, 'run-'))
  if (explicitRoot) {
    if (!existsSync(root) || !lstatSync(root).isDirectory()) {
      throw new Error('Explicit isolated test data root must already exist as a directory')
    }
  } else {
    ownedRuns.set(root, { base, taskId, identity: entryIdentity(root) })
  }
  const runtime = {
    root,
    dataRoot: root,
    runtimeRoot: resolve(root, 'runtime'),
    userDataRoot: resolve(root, 'runtime', 'electron', 'user-data'),
  }
  for (const path of [runtime.dataRoot, runtime.runtimeRoot, runtime.userDataRoot]) mkdirSync(path, { recursive: true })
  return runtime
}

export function writeIsolatedRuntimeFailure(root, stage, testDataRoot = WINDOWS_TEST_DATA_ROOT) {
  const target = resolve(root)
  const { base, taskId } = requireOwnedRun(target, testDataRoot)
  const evidence = validateIsolatedRoot(resolve(base, '_evidence', taskId, basename(target)), base)
  mkdirSync(evidence, { recursive: true })
  const path = join(evidence, 'failure.json')
  // Store a controlled stage only, since smoke errors can include child output or credentials.
  writeFileSync(path, JSON.stringify({ taskId, runId: basename(target), status: 'FAIL', stage }) + '\n', { flag: 'wx' })
  return path
}

export function cleanupIsolatedRuntime(root, testDataRoot = WINDOWS_TEST_DATA_ROOT) {
  const target = resolve(root)
  const owner = requireOwnedRun(target, testDataRoot)
  const entries = []
  function inventory(path) {
    validateIsolatedRoot(path, owner.base)
    const identity = entryIdentity(path)
    if (identity.directory) {
      for (const name of readdirSync(path)) inventory(join(path, name))
    }
    entries.push({ path, identity })
  }
  inventory(target)
  for (const { path, identity } of entries) {
    assertIdentity(path, identity)
  }
  for (const { path, identity } of entries) {
    requireOwnedRun(target, owner.base)
    validateIsolatedRoot(path, owner.base)
    assertIdentity(path, identity)
    if (identity.directory) rmdirSync(path)
    else unlinkSync(path)
  }
  ownedRuns.delete(target)
}

function requireOwnedRun(target, testDataRoot) {
  const base = resolve(testDataRoot)
  const owner = ownedRuns.get(target)
  if (!owner || owner.base !== base || dirname(target) !== resolve(base, '_runs', owner.taskId)) {
    throw new Error('Refusing to clean up an isolated runtime this process does not own')
  }
  validateIsolatedRoot(target, base)
  assertIdentity(target, owner.identity)
  return owner
}

function entryIdentity(path) {
  const info = lstatSync(path, { bigint: true })
  if ((!info.isDirectory() && !info.isFile()) || (!info.isDirectory() && info.nlink !== 1n)) {
    throw new Error('Refusing to clean up a linked or unsupported isolated runtime entry')
  }
  return {
    device: info.dev,
    inode: info.ino,
    created: info.birthtimeNs,
    directory: info.isDirectory(),
    modified: info.isFile() ? info.mtimeNs : null,
    size: info.isFile() ? info.size : null,
  }
}

function assertIdentity(path, expected) {
  const actual = entryIdentity(path)
  if (actual.device !== expected.device || actual.inode !== expected.inode || actual.created !== expected.created
    || actual.directory !== expected.directory || actual.modified !== expected.modified || actual.size !== expected.size) {
    throw new Error('Refusing to clean up an isolated runtime entry that changed identity')
  }
}

function validateIsolatedRoot(value, base) {
  const target = resolve(value)
  if (!isPathWithin(target, base)) {
    throw new Error('Refusing to use an unexpected isolated runtime directory')
  }
  const realBase = safeRealPath(base)
  const realTarget = safeRealPath(target)
  const expectedRealTarget = resolve(realBase, relative(base, target))
  if (relative(expectedRealTarget, realTarget) !== '' || !isPathWithin(realTarget, realBase) || isForbiddenPersistentRoot(realTarget)) {
    throw new Error('Refusing to use an isolated runtime redirected outside the test-data root')
  }
  if (existsSync(target) && lstatSync(target).isSymbolicLink()) {
    throw new Error('Refusing to use a symbolic-link isolated runtime directory')
  }
  return target
}

function safeRealPath(value) {
  let cursor = resolve(value)
  const missing = []
  while (!existsSync(cursor)) {
    const parent = dirname(cursor)
    if (parent === cursor) return resolve(value)
    missing.unshift(basename(cursor))
    cursor = parent
  }
  return resolve(realpathSync.native(cursor), ...missing)
}

function isPathWithin(candidate, parent) {
  const child = relative(parent, candidate)
  return child !== '' && child !== '..' && !child.startsWith(`..${sep}`) && !isAbsolute(child)
}

function isForbiddenPersistentRoot(value) {
  if (value.toLowerCase().split(sep).some((part) => part === 'netconsoledata-dev' || part === 'netconsoledata-dev-v2')) return true
  return FORBIDDEN_PERSISTENT_ROOTS.some((root) => {
    const normalized = resolve(root)
    return value === normalized || isPathWithin(value, normalized)
  })
}
