import { execFileSync } from 'node:child_process'
import { cpSync, existsSync, rmSync } from 'node:fs'
import { basename, dirname, delimiter, isAbsolute, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { V2_PRODUCT_VERSION } from './build.mjs'

const appRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const projectRoot = resolve(appRoot, '..', '..')
const projectParent = resolve(projectRoot, '..')
const workspaceRoot = basename(projectParent).toLowerCase() === 'worktrees'
  ? resolve(projectParent, '..')
  : projectParent
const python = discoverPython()
const releaseRoot = resolve(projectRoot, 'dist', '_build', 'backend-release', V2_PRODUCT_VERSION, 'pyinstaller', 'NetConsoleBackend')
const stagingRoot = resolve(appRoot, 'dist', 'package-resources')
const backendStaging = resolve(stagingRoot, 'backend')
const edition = String(process.env.NETCONSOLE_BUILD_EDITION || 'full').trim().toLowerCase()
const args = process.argv.slice(2)
const validateArchive = args.length === 2 && args[0] === '--validate-v2-backend-archive' && isAbsolute(args[1])
if (args.length && !validateArchive && !(args.length === 1 && args[0] === '--v2-product')) {
  throw new Error('Unknown Backend package profile')
}
const rendererProfile = 'v2-product'

if (!python) throw new Error('未找到项目 .venv Python，无法准备或校验 NetConsoleBackend.exe')

const env = { ...process.env, NETCONSOLE_BUILD_EDITION: edition, NETCONSOLE_RENDERER_PROFILE: rendererProfile }
const sourceRoot = resolve(projectRoot, 'src')
env.PYTHONPATH = env.PYTHONPATH ? `${sourceRoot}${delimiter}${env.PYTHONPATH}` : sourceRoot

if (validateArchive) {
  runPython(['-m', 'scripts.build.clean_build_spec', ...args])
} else {
  prepareBackend()
}

function runPython(args) {
  execFileSync(python, args, { cwd: projectRoot, env, stdio: 'inherit' })
}

function prepareBackend() {
  if (edition !== 'full') {
    throw new Error(`NETCONSOLE_BUILD_EDITION 当前仅允许 full，当前为：${edition}`)
  }
  runPython(['-m', 'scripts.build.build_metadata', '--package-version', V2_PRODUCT_VERSION])
  runPython([
    '-m', 'scripts.build.check_runtime_deps', '--locked-environment', '--requirements', 'requirements-build.txt',
    '--constraints', 'constraints.txt',
  ])
  runPython(['-m', 'scripts.build.build_release', '--backend', 'pyinstaller', '--skip-install', '--no-zip', '--release'])

  if (!existsSync(resolve(releaseRoot, 'NetConsoleBackend.exe'))) {
    throw new Error(`Backend 构建产物不存在：${releaseRoot}`)
  }

  rmSync(stagingRoot, { recursive: true, force: true })
  cpSync(releaseRoot, backendStaging, { recursive: true, force: false })
  runPython(['-m', 'scripts.build.prepare_electron_edition', '--backend-root', backendStaging, '--edition', edition])
  console.log(`Electron Backend staged: ${backendStaging} (${edition})`)
}

function discoverPython() {
  if (process.env.NETCONSOLE_PYTHON) return process.env.NETCONSOLE_PYTHON
  const relative = process.platform === 'win32'
    ? ['.venv', 'Scripts', 'python.exe']
    : ['.venv', 'bin', 'python']
  const candidates = [resolve(projectRoot, ...relative), resolve(workspaceRoot, 'NetConsole', ...relative)]
  return candidates.find((candidate) => existsSync(candidate))
}
