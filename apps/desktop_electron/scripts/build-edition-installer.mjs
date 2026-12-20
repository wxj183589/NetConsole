import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { delimiter, dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const appRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const projectRoot = resolve(appRoot, '..', '..')
const [edition = 'full', ...extraArgs] = process.argv.slice(2)
const selection = edition.trim().toLowerCase()
if (selection !== 'full' || extraArgs.length > 0) {
  throw new Error('NETCONSOLE_PACKAGE_SELECTION_UNSUPPORTED: 旧版安装器只接受 full，不接受测试版或额外参数。')
}
const python = discoverPython()
if (!python) throw new Error('未找到项目 .venv Python，无法构建版本安装包')

const sourceRoot = resolve(projectRoot, 'src')
const env = { ...process.env }
env.PYTHONPATH = env.PYTHONPATH ? `${sourceRoot}${delimiter}${env.PYTHONPATH}` : sourceRoot

execFileSync(
  python,
  ['-m', 'scripts.build.build_edition_installers', '--editions', selection],
  { cwd: projectRoot, env, stdio: 'inherit' },
)

function discoverPython() {
  if (process.env.NETCONSOLE_PYTHON) return process.env.NETCONSOLE_PYTHON
  const relative = process.platform === 'win32'
    ? ['.venv', 'Scripts', 'python.exe']
    : ['.venv', 'bin', 'python']
  const candidate = resolve(projectRoot, ...relative)
  return existsSync(candidate) ? candidate : undefined
}
