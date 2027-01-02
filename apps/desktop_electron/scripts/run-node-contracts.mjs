import { execFileSync } from 'node:child_process'
import { readdirSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const scriptsRoot = dirname(fileURLToPath(import.meta.url))
const appRoot = resolve(scriptsRoot, '..')

export function selectNodeContracts(requested, entries) {
  const available = entries
    .filter((name) => /^[A-Za-z0-9][A-Za-z0-9._-]*\.test\.mjs$/.test(name) && name !== 'dev-runtime.test.mjs')
    .sort()
  if (available.length === 0) throw new Error('No independent Node contract tests found')
  const selected = requested.length === 0 ? available : requested
  const seen = new Set()
  for (const name of selected) {
    if (!available.includes(name)) throw new Error(`Unknown Node contract test: ${name}`)
    if (seen.has(name)) throw new Error(`Duplicate Node contract test: ${name}`)
    seen.add(name)
  }
  return [...selected]
}

export function runNodeContracts(requested, execute = execFileSync) {
  const entries = readdirSync(scriptsRoot, { withFileTypes: true })
    .filter((entry) => entry.isFile())
    .map((entry) => entry.name)
  const testFiles = selectNodeContracts(requested, entries)
  execute(process.execPath, ['--test', ...testFiles.map((name) => resolve(scriptsRoot, name))], {
    cwd: appRoot,
    stdio: 'inherit',
    windowsHide: true,
  })
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  runNodeContracts(process.argv.slice(2))
}
