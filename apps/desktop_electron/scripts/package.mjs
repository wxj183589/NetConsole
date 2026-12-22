import { execFileSync } from 'node:child_process'
import { cpSync, existsSync, readFileSync, rmSync } from 'node:fs'
import { basename, dirname, delimiter, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const appRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const projectRoot = resolve(appRoot, '..', '..')
const projectParent = resolve(projectRoot, '..')
const workspaceRoot = basename(projectParent).toLowerCase() === 'worktrees'
  ? resolve(projectParent, '..')
  : projectParent
const packageJson = JSON.parse(readFileSync(resolve(appRoot, 'package.json'), 'utf8'))
const version = String(packageJson.version)
const python = discoverPython()
const releaseRoot = resolve(projectRoot, 'dist', '_build', 'backend-release', `v${version}`, 'pyinstaller', 'NetConsoleBackend')
const stagingRoot = resolve(appRoot, 'dist', 'package-resources')
const backendStaging = resolve(stagingRoot, 'backend')
const edition = String(process.env.NETCONSOLE_BUILD_EDITION || 'full').trim().toLowerCase()
const portableBuild = process.env.NETCONSOLE_PORTABLE_BUILD === '1'
const args = process.argv.slice(2)
if (args.length && !(args.length === 1 && args[0] === '--v2-product')) {
  throw new Error('Unknown Backend package profile')
}
const rendererProfile = args.length ? 'v2-product' : 'v1'

if (!python) throw new Error('未找到项目 .venv Python，无法构建 NetConsoleBackend.exe')
if (edition !== 'full') {
  throw new Error(`NETCONSOLE_BUILD_EDITION 当前仅允许 full，当前为：${edition}`)
}

const env = { ...process.env, NETCONSOLE_BUILD_EDITION: edition, NETCONSOLE_RENDERER_PROFILE: rendererProfile }
const sourceRoot = resolve(projectRoot, 'src')
env.PYTHONPATH = env.PYTHONPATH ? `${sourceRoot}${delimiter}${env.PYTHONPATH}` : sourceRoot

if (!portableBuild) {
  execFileSync(
    python,
    ['-m', 'scripts.build.build_installer', '--prepare-identity'],
    { cwd: projectRoot, env, stdio: 'inherit' },
  )
}

execFileSync(
  python,
  [
    '-m',
    'scripts.build.check_runtime_deps',
    '--locked-environment',
    '--requirements',
    'requirements-build.txt',
    '--constraints',
    'constraints.txt',
  ],
  { cwd: projectRoot, env, stdio: 'inherit' },
)

execFileSync(
  python,
  [
    '-m',
    'scripts.build.build_release',
    '--backend',
    'pyinstaller',
    '--skip-install',
    '--no-zip',
    '--release',
  ],
  { cwd: projectRoot, env, stdio: 'inherit' },
)

if (!existsSync(resolve(releaseRoot, 'NetConsoleBackend.exe'))) {
  throw new Error(`Backend 构建产物不存在：${releaseRoot}`)
}

rmSync(stagingRoot, { recursive: true, force: true })
cpSync(releaseRoot, backendStaging, { recursive: true, force: false })
execFileSync(
  python,
  [
    '-m',
    'scripts.build.prepare_electron_edition',
    '--backend-root',
    backendStaging,
    '--edition',
    edition,
  ],
  { cwd: projectRoot, env, stdio: 'inherit' },
)
console.log(`Electron Backend staged: ${backendStaging} (${edition})`)

function discoverPython() {
  if (process.env.NETCONSOLE_PYTHON) return process.env.NETCONSOLE_PYTHON
  const relative = process.platform === 'win32'
    ? ['.venv', 'Scripts', 'python.exe']
    : ['.venv', 'bin', 'python']
  const candidates = [resolve(projectRoot, ...relative), resolve(workspaceRoot, 'NetConsole', ...relative)]
  return candidates.find((candidate) => existsSync(candidate))
}
