import { execFileSync } from 'node:child_process'
import { readdirSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const appRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const testFiles = readdirSync(resolve(appRoot, 'scripts'))
  .filter((name) => name.endsWith('.test.mjs') && name !== 'dev-runtime.test.mjs')
  .sort()

if (testFiles.length !== 26) {
  throw new Error(`Expected 26 independent Node contract tests, found ${testFiles.length}`)
}

execFileSync(process.execPath, ['--test', ...testFiles.map((name) => resolve(appRoot, 'scripts', name))], {
  cwd: appRoot,
  stdio: 'inherit',
  windowsHide: true,
})
