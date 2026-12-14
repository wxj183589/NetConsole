import { spawn, execFileSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { createRequire } from 'node:module'
import { existsSync, lstatSync, mkdirSync, readFileSync } from 'node:fs'
import { dirname, isAbsolute, relative, resolve, sep } from 'node:path'
import { createServer } from 'node:net'
import { fileURLToPath } from 'node:url'

import { cleanupIsolatedRuntime, createIsolatedRuntime, discoverProjectPython, resolveDevelopmentIsolation, writeIsolatedRuntimeFailure } from './dev-runtime.mjs'

const require = createRequire(import.meta.url)
const appRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const projectRoot = resolve(appRoot, '..', '..')
const rendererRoot = resolve(projectRoot, 'apps', 'desktop_renderer')
const rendererRequire = createRequire(resolve(rendererRoot, 'package.json'))
const viteCli = resolve(dirname(rendererRequire.resolve('vite/package.json')), 'bin', 'vite.js')
const typescriptCli = resolve(dirname(require.resolve('typescript/package.json')), 'bin', 'tsc')
const buildScript = resolve(appRoot, 'scripts', 'build.mjs')
const devPort = Number.parseInt(process.env.NETCONSOLE_DEV_PORT || '5173', 10)
if (!Number.isInteger(devPort) || devPort < 1 || devPort > 65_535) throw new Error('NETCONSOLE_DEV_PORT must be a valid TCP port')
const devToolsPort = resolveOptionalPort(process.env.NETCONSOLE_DEVTOOLS_PORT, 'NETCONSOLE_DEVTOOLS_PORT')
const devUrl = `http://127.0.0.1:${devPort}`
const smoke = process.argv.includes('--smoke') || process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1'
const taskCenterSmoke = process.argv.includes('--task-center') || process.argv.includes('--task-window')
const workspaceTraySmoke = process.argv.includes('--workspace-tray')
const codex = process.argv.includes('--codex')
const realDev = process.argv.includes('--real-dev')
const startupProfile = process.argv.includes('--profile-startup')
const onlineMrSynthetic = process.argv.includes('--online-mr-synthetic')
const isolatedDataArgument = process.argv.indexOf('--isolated-test-data')
if (realDev && (codex || smoke || taskCenterSmoke || workspaceTraySmoke || isolatedDataArgument >= 0)) {
  throw new Error('--real-dev cannot be combined with isolated development modes')
}
if (startupProfile && !realDev) {
  throw new Error('--profile-startup requires --real-dev with an isolated DataRoot')
}
const realDevDataRoot = realDev ? resolve(process.env.NETCONSOLE_DEV_REAL_DATA_ROOT || 'D:\\NetConsoleData-dev') : ''
if (startupProfile && (!process.env.NETCONSOLE_DEV_REAL_DATA_ROOT?.trim() || isProtectedDataRoot(realDevDataRoot))) {
  throw new Error('--profile-startup requires an explicit isolated NETCONSOLE_DEV_REAL_DATA_ROOT')
}
const realDevSiteId = realDev ? resolveRealDevSiteId(process.env.NETCONSOLE_DEV_REAL_SITE_ID) : ''
const realDevSite = realDev ? resolveRealDevSiteRoot(realDevDataRoot, realDevSiteId) : ''
const realDevRuntimeRoot = realDev ? resolve(process.env.NETCONSOLE_DEV_RUNTIME_ROOT || 'D:\\NetConsoleRuntime-dev\\R5.0.1') : ''
if (realDev) validateRealDevPaths(realDevDataRoot, realDevSite, realDevRuntimeRoot)
const explicitIsolatedDataRoot = isolatedDataArgument >= 0
  ? process.argv[isolatedDataArgument + 1]
  : ''
if (isolatedDataArgument >= 0 && (!explicitIsolatedDataRoot || !isAbsolute(explicitIsolatedDataRoot))) {
  throw new Error(`--isolated-test-data requires an absolute ${resolve(projectRoot, '..', 'test-data', 'NetConsole', '<run-id>')} path`)
}
const isolated = resolveDevelopmentIsolation({
  codex,
  smoke,
  taskCenterSmoke,
  workspaceTraySmoke,
  explicitRoot: explicitIsolatedDataRoot,
})
if (onlineMrSynthetic && !isolated) {
  throw new Error('--online-mr-synthetic requires an isolated test DataRoot')
}
const codexBackendPort = codex ? resolveCodexBackendPort(process.env.NETCONSOLE_DEV_BACKEND_PORT) : 0
const codexBackendUrl = codex ? `http://127.0.0.1:${codexBackendPort}` : ''
const codexSessionToken = codex
  ? resolveCodexSessionToken(process.env.NETCONSOLE_DEV_SESSION_TOKEN)
  : ''
let isolatedRuntime
let isolatedBuildRuntime

function validateRealDevPaths(dataRoot, siteRoot, runtimeRoot) {
  const productionRoot = resolve('D:\\NetConsoleData')
  if (dataRoot.toLowerCase() === productionRoot.toLowerCase() || isWithin(dataRoot, productionRoot)) {
    throw new Error('R5.0.1 DEV entry refuses the production data root')
  }
  if (!existsSync(dataRoot) || !existsSync(siteRoot)) {
    throw new Error(`R5.0.1 DEV data/site is missing: ${dataRoot}`)
  }
  if (runtimeRoot.toLowerCase() === dataRoot.toLowerCase() || isWithin(runtimeRoot, dataRoot)) {
    throw new Error('R5.0.1 RuntimeRoot must be outside the DEV DataRoot')
  }
  if (existsSync(runtimeRoot) && lstatSync(runtimeRoot).isSymbolicLink()) {
    throw new Error('R5.0.1 RuntimeRoot must not be a symbolic link')
  }
  mkdirSync(runtimeRoot, { recursive: true })
}

function isWithin(candidate, parent) {
  const child = relative(parent, candidate)
  return child !== '' && child !== '..' && !child.startsWith(`..${sep}`)
}

function isProtectedDataRoot(dataRoot) {
  return ['D:\\NetConsoleData', 'D:\\NetConsoleData-dev'].some((protectedRoot) => {
    const normalizedRoot = resolve(protectedRoot)
    return dataRoot.toLowerCase() === normalizedRoot.toLowerCase()
      || isWithin(dataRoot, normalizedRoot)
  })
}

function resolveCodexBackendPort(value) {
  if (value == null || value.trim() === '') return 8000
  const port = Number(value)
  if (!Number.isInteger(port) || port < 1 || port > 65_535) {
    throw new Error('NETCONSOLE_DEV_BACKEND_PORT must be between 1 and 65535')
  }
  return port
}

function resolveOptionalPort(value, name) {
  if (value == null || value.trim() === '') return 0
  const port = Number(value)
  if (!Number.isInteger(port) || port < 1 || port > 65_535) throw new Error(`${name} must be between 1 and 65535`)
  return port
}

function resolveRealDevSiteId(value) {
  const siteId = value?.trim() || 'hzdt-09'
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(siteId)) {
    throw new Error('NETCONSOLE_DEV_REAL_SITE_ID must be a safe site ID')
  }
  return siteId
}

function resolveRealDevSiteRoot(dataRoot, siteId) {
  const direct = resolve(dataRoot, 'sites', siteId)
  if (existsSync(direct)) return direct
  const registryPath = resolve(dataRoot, 'config', 'site_registry.json')
  let payload
  try {
    payload = JSON.parse(readFileSync(registryPath, 'utf8'))
  } catch {
    throw new Error(`R5.0.1 DEV site is missing: ${siteId}`)
  }
  const record = Array.isArray(payload?.sites)
    ? payload.sites.find((item) => item && item.site_id === siteId)
    : undefined
  const relativePath = typeof record?.relative_path === 'string' ? record.relative_path.trim() : ''
  if (!relativePath) throw new Error(`R5.0.1 DEV site is not registered: ${siteId}`)
  const candidate = resolve(dataRoot, relativePath)
  const sitesRoot = resolve(dataRoot, 'sites')
  if (!isWithin(candidate, sitesRoot) || !existsSync(candidate)) {
    throw new Error(`R5.0.1 DEV registered site path is missing: ${siteId}`)
  }
  return candidate
}

function resolveCodexSessionToken(value) {
  const token = value?.trim() || randomBytes(32).toString('base64url')
  if (!/^[A-Za-z0-9_-]{32,256}$/.test(token)) {
    throw new Error('NETCONSOLE_DEV_SESSION_TOKEN must contain 32-256 URL-safe characters')
  }
  return token
}

function spawnNode(args, options = {}) {
  return spawn(process.execPath, args, {
    cwd: appRoot,
    stdio: 'inherit',
    shell: false,
    ...options,
  })
}

function runNode(args, label) {
  return new Promise((resolvePromise, reject) => {
    const child = spawnNode(args)
    child.once('error', reject)
    child.once('exit', (code) => {
      if (code === 0) resolvePromise()
      else reject(new Error(`${label} failed with exit code ${code}`))
    })
  })
}

function commonWorktreeRoot() {
  try {
    const commonGitDir = execFileSync(
      'git',
      ['-C', projectRoot, 'rev-parse', '--path-format=absolute', '--git-common-dir'],
      { encoding: 'utf8' },
    ).trim()
    return resolve(commonGitDir, '..')
  } catch {
    return projectRoot
  }
}

async function waitForVite(vite, timeoutMs = 20_000) {
  const deadline = Date.now() + timeoutMs
  let httpReady = false
  let warmupError
  while (Date.now() < deadline) {
    if (vite.exitCode !== null || vite.signalCode !== null) {
      throw new Error('Vite exited before becoming ready')
    }
    try {
      const response = await fetch(`${devUrl}/@vite/client`)
      if (response.ok && (await response.text()).includes('vite')) {
        if (!httpReady) {
          httpReady = true
          process.stdout.write('Vite HTTP ready\n')
        }
        try {
          await warmRendererModules()
          if (vite.exitCode === null && vite.signalCode === null) {
            process.stdout.write('Vite warmup ready\n')
            return
          }
          throw new Error('Vite exited before becoming ready')
        } catch (cause) {
          warmupError = cause instanceof Error ? cause.message : String(cause)
        }
      }
    } catch {
      // Vite 尚未监听。
    }
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 100))
  }
  throw new Error(`Vite did not become ready at ${devUrl}${warmupError ? `; warmup=${warmupError}` : ''}`)
}

async function warmRendererModules() {
  const modules = [
    '/',
    '/src/main.ts',
    '/src/App.vue',
    '/src/router/index.ts',
    '/src/router/routes.ts',
    '/src/layouts/AppLayout.vue',
    '/src/views/DashboardView.vue',
    '/src/components/feedback/NcConfirmDialog.vue',
  ]
  for (const path of modules) {
    const response = await fetch(`${devUrl}${path}`, { cache: 'no-store' })
    const body = await response.text()
    if (!response.ok) {
      throw new Error(`Renderer warmup failed: ${path} HTTP ${response.status}`)
    }
    if (/Failed to resolve import|Internal server error|Cannot find module/i.test(body)) {
      throw new Error(`Renderer warmup failed: ${path}`)
    }
  }
}

async function warmTaskCenterModules() {
  const modules = [
    '/src/App.vue',
    '/src/task-center/components/GlobalTaskCenter.vue',
    '/src/views/job-center/JobCenterView.vue',
    '/src/components/NcStatusTag.vue',
    '/src/components/feedback/NcConfirmDialog.vue',
    '/src/components/table/NcColumnSettings.vue',
    '/src/components/table/NcDataTable.vue',
  ]
  for (let pass = 0; pass < 2; pass += 1) {
    for (const path of modules) {
      const response = await fetch(`${devUrl}${path}`, { cache: 'no-store' })
      if (!response.ok) throw new Error(`Task window module warmup failed: ${path}`)
      await response.text()
    }
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 600))
  }
}

async function assertPortAvailable(port, label) {
  await new Promise((resolvePromise, reject) => {
    const probe = createServer()
    probe.once('error', () => reject(new Error(`${label} port ${port} is already in use`)))
    probe.listen(port, '127.0.0.1', () => {
      probe.close((cause) => cause ? reject(cause) : resolvePromise())
    })
  })
}

async function waitForCodexBackend(electronProcess, timeoutMs = 30_000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (electronProcess.exitCode !== null || electronProcess.signalCode !== null) {
      throw new Error('Electron exited before the Codex development backend became ready')
    }
    try {
      const response = await fetch(`${codexBackendUrl}/api/dev/runtime-status`, {
        cache: 'no-store',
        headers: { 'X-NetConsole-Session': codexSessionToken },
      })
      if (response.ok) {
        const status = await response.json()
        if (
          status.runtime_mode === 'electron-development'
          && status.backend_ready === true
          && status.traffic_service_ready === true
          && status.data_root === '<redacted>'
        ) return status
      }
    } catch {
      // Electron 仍在启动受管 Backend。
    }
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 100))
  }
  throw new Error('Codex development backend did not become ready')
}

const pythonExecutable = discoverProjectPython({
  projectRoot,
  commonRoot: commonWorktreeRoot(),
  log: (event, detail = '') => process.stdout.write(`${event}${detail ? ` source=${detail}` : ''}\n`),
})
await assertPortAvailable(devPort, 'Vite dev')
if (codex) await assertPortAvailable(codexBackendPort, 'Codex backend')

let vite
let electron
let stoppingPromise

function waitForChildExit(child, timeoutMs = 5_000) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return Promise.resolve(true)
  return new Promise((resolvePromise) => {
    let settled = false
    const finish = (exited) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      child.removeListener('exit', onExit)
      child.removeListener('close', onExit)
      child.removeListener('error', onExit)
      resolvePromise(exited)
    }
    const onExit = () => finish(true)
    const timer = setTimeout(() => finish(false), timeoutMs)
    child.once('exit', onExit)
    child.once('close', onExit)
    child.once('error', onExit)
  })
}

function terminateProcessTree(child) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return
  if (process.platform === 'win32' && child.pid) {
    try {
      execFileSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], {
        stdio: 'ignore',
        windowsHide: true,
      })
      return
    } catch {
      // 进程可能已自行退出；下面的普通 kill 负责最后确认。
    }
  }
  child.kill('SIGTERM')
}

function stopChildren() {
  if (stoppingPromise) return stoppingPromise
  stoppingPromise = (async () => {
    const children = [electron, vite].filter(Boolean)
    for (const child of children) terminateProcessTree(child)
    const exited = await Promise.all(children.map((child) => waitForChildExit(child)))
    for (const [index, child] of children.entries()) {
      if (!exited[index] && child.exitCode === null && child.signalCode === null) child.kill('SIGKILL')
    }
    await Promise.all(children.map((child) => waitForChildExit(child, 1_000)))
  })()
  return stoppingPromise
}

function requestGracefulSignalShutdown() {
  void (async () => {
    const exited = await waitForChildExit(electron, 5_000)
    if (!exited) await stopChildren()
  })()
}

process.once('SIGINT', requestGracefulSignalShutdown)
process.once('SIGTERM', requestGracefulSignalShutdown)

try {
  await runNode([typescriptCli, '--noEmit', '-p', resolve(appRoot, 'tsconfig.json')], 'Electron typecheck')
  let electronAppRoot = appRoot
  if (isolated) isolatedRuntime = createIsolatedRuntime(undefined, explicitIsolatedDataRoot)
  if (isolatedRuntime) {
    // A caller-owned fixture must not accumulate build output or be cleaned by this process.
    if (explicitIsolatedDataRoot) isolatedBuildRuntime = createIsolatedRuntime(undefined, '', 'electron-test-build')
    const { buildIsolatedElectronApp } = await import('./build.mjs')
    electronAppRoot = await buildIsolatedElectronApp((isolatedBuildRuntime ?? isolatedRuntime).runtimeRoot)
    process.stdout.write('Electron test build root: ' + electronAppRoot + '\n')
  } else {
    await runNode([buildScript], 'Electron main/preload build')
  }
  process.stdout.write(isolated
    ? explicitIsolatedDataRoot
      ? 'Isolated test runtime - explicit data root will be preserved\n'
      : 'Isolated temporary test runtime - all data will be deleted\n'
    : 'Persistent development runtime\n')
  process.stdout.write(`Runtime Mode: ${realDev ? 'DEVELOPMENT' : isolated ? 'test' : 'desktop-development'}\n`)
  process.stdout.write(`Storage Mode: ${isolated ? 'isolated_test' : 'persistent'}\n`)
  if (isolatedRuntime) {
    process.stdout.write(`Site Data Root: ${isolatedRuntime.dataRoot}\n`)
    process.stdout.write(`Electron UserData Root: ${isolatedRuntime.userDataRoot}\n`)
    process.stdout.write(`Backend Database Root: ${resolve(isolatedRuntime.dataRoot, 'sites')}\n`)
    process.stdout.write(`Log Root: ${resolve(isolatedRuntime.dataRoot, 'runtime', 'logs')}\n`)
    process.stdout.write(`Temporary Root: ${resolve(isolatedRuntime.dataRoot, 'runtime', 'temp')}\n`)
  } else if (realDev) {
    process.stdout.write(`DataRoot: ${realDevDataRoot}\n`)
    process.stdout.write(`Site: ${realDevSiteId}\n`)
    process.stdout.write(`RuntimeRoot: ${realDevRuntimeRoot}\n`)
    process.stdout.write('SiteDataMode: READ_ONLY (business playback)\n')
    process.stdout.write('CollectionMode: DISABLED\n')
    process.stdout.write('PlaybackMode: ENABLED\n')
    process.stdout.write(`Electron UserData Root: ${resolve(realDevRuntimeRoot, 'electron', 'user-data')}\n`)
    process.stdout.write(`Log Root: ${resolve(realDevRuntimeRoot, 'logs')}\n`)
    process.stdout.write(`Temporary Root: ${resolve(realDevRuntimeRoot, 'temp')}\n`)
  } else {
    process.stdout.write('Site Data Root: resolved by Electron persistent configuration\n')
    process.stdout.write('Electron UserData Root: resolved by Electron persistent configuration\n')
    process.stdout.write('Backend Database Root: resolved by Electron persistent configuration\n')
    process.stdout.write('Log Root: resolved by Electron persistent configuration\n')
    process.stdout.write('Temporary Root: resolved by Electron persistent configuration\n')
  }
  vite = spawnNode([
    viteCli,
    '--host',
    '127.0.0.1',
    '--port',
    String(devPort),
    '--strictPort',
  ], {
    cwd: rendererRoot,
    env: {
      ...process.env,
      ...(startupProfile ? { VITE_NETCONSOLE_STARTUP_PROFILE: '1' } : {}),
      ...(codex ? {
        VITE_API_BASE: codexBackendUrl,
        VITE_DEV_SESSION_TOKEN: codexSessionToken,
      } : {}),
    },
  })
  process.stdout.write('Vite process started\n')
  await waitForVite(vite)
  if (taskCenterSmoke) await warmTaskCenterModules()
  const electronExecutable = require('electron')
  const electronEnv = { ...process.env }
  delete electronEnv.ELECTRON_RUN_AS_NODE
  delete electronEnv.NETCONSOLE_DEV_TEMP_DATA_ROOT
  delete electronEnv.NETCONSOLE_DEV_TEMP_USER_DATA_ROOT
  delete electronEnv.NETCONSOLE_STORAGE_MODE
  if (codex) process.stdout.write('Electron starting\n')
  const startElectron = (restartRequestedAt) => spawn(electronExecutable, [
    ...(devToolsPort ? [`--remote-debugging-port=${devToolsPort}`] : []),
    electronAppRoot,
    ...(restartRequestedAt ? [`--netconsole-restart-at=${restartRequestedAt}`] : []),
  ], {
    cwd: projectRoot,
    stdio: 'inherit',
    shell: false,
    env: {
      ...electronEnv,
      NETCONSOLE_ELECTRON_DEV_SUPERVISOR: '1',
      NETCONSOLE_RENDERER_DEV_URL: devUrl,
      NETCONSOLE_DEV_MODE: '1',
      NETCONSOLE_PROJECT_ROOT: projectRoot,
      NETCONSOLE_PYTHON: pythonExecutable,
      NETCONSOLE_STORAGE_MODE: isolated ? 'isolated_test' : 'persistent',
      NETCONSOLE_RUNTIME_MODE: isolated ? 'test' : 'desktop-development',
      ...(realDev ? {
        NETCONSOLE_DATA_ROOT: realDevDataRoot,
        NETCONSOLE_GROUND_ARCHIVE_ROOT: realDevDataRoot,
        NETCONSOLE_RUNTIME_ROOT: realDevRuntimeRoot,
        NETCONSOLE_ACTIVE_SITE_ID: realDevSiteId,
        NETCONSOLE_ACTIVE_SITE_MODE: 'bootstrap',
        NETCONSOLE_COLLECTION_MODE: 'disabled',
        NETCONSOLE_PLAYBACK_MODE: 'enabled',
        NETCONSOLE_SITE_DATA_MODE: 'read_only',
        NETCONSOLE_SITE_SWITCH_MODE: 'ephemeral_read_only',
        NETCONSOLE_DEV_REAL_DATA: '1',
        ...(startupProfile ? {
          NETCONSOLE_STARTUP_SQL_PROFILE: '1',
          NETCONSOLE_ELECTRON_STARTUP_PROFILE: '1',
        } : {}),
      } : {}),
      ...(isolated ? {
        NETCONSOLE_DATA_ROOT: isolatedRuntime.dataRoot,
        NETCONSOLE_GROUND_ARCHIVE_ROOT: isolatedRuntime.dataRoot,
        NETCONSOLE_DEV_TEMP_DATA_ROOT: '1',
        ...(taskCenterSmoke || workspaceTraySmoke ? { NETCONSOLE_ISOLATED_SMOKE: '1' } : {}),
      } : {}),
      ...(codex ? {
        NETCONSOLE_DEV_BACKEND_PORT: String(codexBackendPort),
        NETCONSOLE_DEV_SESSION_TOKEN: codexSessionToken,
      } : {}),
      ...(smoke ? { NETCONSOLE_ELECTRON_SMOKE_TEST: '1' } : {}),
      ...(taskCenterSmoke ? { NETCONSOLE_ELECTRON_TASK_CENTER_SMOKE: '1' } : {}),
      ...(workspaceTraySmoke ? { NETCONSOLE_ELECTRON_WORKSPACE_TRAY_SMOKE: '1' } : {}),
      ...(onlineMrSynthetic ? { NETCONSOLE_ENABLE_ONLINE_MR_SYNTHETIC: '1' } : {}),
    },
  })
  electron = startElectron()
  const waitForElectronExit = () => new Promise((resolvePromise, reject) => {
    let settled = false
    const finish = (code) => {
      if (settled) return
      settled = true
      resolvePromise(code ?? 1)
    }
    electron.once('error', reject)
    electron.once('exit', finish)
    electron.once('close', finish)
  })
  let electronExit = waitForElectronExit()
  if (codex) {
    const status = await waitForCodexBackend(electron)
    process.stdout.write(`NetConsole Codex development runtime ready: ${devUrl}\n`)
    process.stdout.write(`Runtime mode: ${String(status.runtime_mode || 'electron-development')}\n`)
    process.stdout.write('Vue tests: pnpm --dir apps/desktop_renderer test\n')
    process.stdout.write('Electron tests: pnpm --dir apps/desktop_electron test\n')
  }
  let exitCode = await electronExit
  // Main emits 75 only after the managed Backend and desktop writes have drained.
  while (exitCode === 75) {
    electron = startElectron(Date.now())
    electronExit = waitForElectronExit()
    exitCode = await electronExit
  }
  process.exitCode = exitCode
} catch (error) {
  process.exitCode = 1
  throw error
} finally {
  await stopChildren()
  if (isolatedRuntime && !explicitIsolatedDataRoot) {
    if ((smoke || taskCenterSmoke || workspaceTraySmoke) && process.exitCode) {
      try {
        process.stderr.write('Electron smoke failure evidence: ' + writeIsolatedRuntimeFailure(isolatedRuntime.root, 'electron-dev-smoke') + '\n')
      } catch (error) {
        process.stderr.write('Electron smoke failure evidence could not be written: ' + error.message + '\n')
      }
    }
  }
  for (const ownedRuntime of [isolatedBuildRuntime, explicitIsolatedDataRoot ? null : isolatedRuntime]) {
    if (!ownedRuntime) continue
    try {
      cleanupIsolatedRuntime(ownedRuntime.root)
    } catch (error) {
      process.stderr.write('Isolated runtime retained: ' + ownedRuntime.root + ' (' + error.message + ')\n')
      process.exitCode = 1
    }
  }
}
