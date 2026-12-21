import { execFileSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { existsSync } from 'node:fs'
import { basename, dirname, isAbsolute, resolve } from 'node:path'

import { discoverProjectPython } from './dev-runtime.mjs'
import {
  launchIntegerRuntime,
  readIntegerRuntimeStaticSnapshot,
} from './integer-runtime-contract.mjs'

const INTEGER_RUNTIME_FLAG = '--v2-integer-runtime'
const INTEGER_RUNTIME_JSON_SAFE_ID = BigInt(Number.MAX_SAFE_INTEGER)
const INTEGER_RUNTIME_SQLITE_MAX_ID = (1n << 63n) - 1n
const REQUIRED_ARGUMENTS = [
  '--integer-site-root',
  '--integer-site-id',
  '--integer-launch-id',
  '--integer-logger-root',
]

const QUICK_PING_ID_ARGUMENTS = {
  '--integer-quick-ping-task-id': 'task_id',
  '--integer-quick-ping-session-id': 'session_id',
  '--integer-quick-ping-source-id': 'source_id',
  '--integer-quick-ping-generation-id': 'generation_id',
  '--integer-quick-ping-device-id': 'device_id',
  '--integer-quick-ping-address-id': 'address_id',
}
const QUICK_PING_ROLE_ARGUMENT = '--integer-quick-ping-role'
const QUICK_PING_ARGUMENTS = [...Object.keys(QUICK_PING_ID_ARGUMENTS), QUICK_PING_ROLE_ARGUMENT]
const HEARTBEAT_ID_ARGUMENTS = Object.fromEntries(Object.entries(QUICK_PING_ID_ARGUMENTS).map(([argument, key]) => [
  argument.replace('quick-ping', 'heartbeat'), key,
]))
const HEARTBEAT_ROLE_ARGUMENT = '--integer-heartbeat-role'
const HEARTBEAT_ARGUMENTS = [...Object.keys(HEARTBEAT_ID_ARGUMENTS), HEARTBEAT_ROLE_ARGUMENT]

const SYSLOG_ARGUMENTS = {
  '--integer-syslog-run-id': 'run_id',
  '--integer-syslog-session-id': 'session_id',
  '--integer-syslog-stream-id': 'stream_id',
}

export { INTEGER_RUNTIME_FLAG }

export function parseIntegerRuntimeArguments(argv = []) {
  const values = new Map()
  for (let index = 0; index < argv.length; index += 1) {
    const argument = argv[index]
    if (argument === INTEGER_RUNTIME_FLAG) {
      if (values.has(argument)) throw new Error(`${argument} must be specified once`)
      values.set(argument, true)
      continue
    }
    if (!REQUIRED_ARGUMENTS.includes(argument) && !QUICK_PING_ARGUMENTS.includes(argument)
      && !HEARTBEAT_ARGUMENTS.includes(argument) && !Object.hasOwn(SYSLOG_ARGUMENTS, argument) && argument !== '--python') {
      throw new Error(`Integer runtime caller does not accept ${argument}`)
    }
    if (values.has(argument)) throw new Error(`${argument} must be specified once`)
    const value = argv[++index]
    if (!value || value.startsWith('--')) throw new Error(`${argument} requires a value`)
    values.set(argument, value)
  }
  if (!values.has(INTEGER_RUNTIME_FLAG)) {
    throw new Error('Integer runtime caller requires the explicit --v2-integer-runtime switch')
  }
  for (const argument of REQUIRED_ARGUMENTS) {
    if (!values.has(argument)) throw new Error(`${argument} is required`)
  }
  const quickPingScope = parseProbeScope(values, QUICK_PING_ID_ARGUMENTS, QUICK_PING_ROLE_ARGUMENT, 'Quick Ping')
  const heartbeatScope = parseProbeScope(values, HEARTBEAT_ID_ARGUMENTS, HEARTBEAT_ROLE_ARGUMENT, 'Heartbeat')
  const syslogEntries = Object.entries(SYSLOG_ARGUMENTS)
  let syslogScope
  if (syslogEntries.some(([argument]) => values.has(argument))) {
    if (syslogEntries.some(([argument]) => !values.has(argument))) {
      throw new Error('Integer runtime Syslog requires all explicit TEST run, session and stream arguments')
    }
    syslogScope = Object.freeze(Object.fromEntries(syslogEntries.map(([argument, key]) => [
      key, parseIntegerRuntimeSiteId(values.get(argument)),
    ])))
  }
  return Object.freeze({
    ...(syslogScope ? { syslogScope } : {}),
    ...(quickPingScope ? { quickPingScope } : {}),
    ...(heartbeatScope ? { heartbeatScope } : {}),
    siteRoot: values.get('--integer-site-root'),
    siteId: parseIntegerRuntimeSiteId(values.get('--integer-site-id')),
    launchId: values.get('--integer-launch-id'),
    loggerRoot: values.get('--integer-logger-root'),
    ...(values.has('--python') ? { pythonExecutable: values.get('--python') } : {}),
  })
}

function parseProbeScope(values, mapping, roleArgument, label) {
  const entries = Object.entries(mapping)
  const arguments_ = [...Object.keys(mapping), roleArgument]
  if (!arguments_.some((argument) => values.has(argument))) return undefined
  if (arguments_.some((argument) => !values.has(argument))) {
    throw new Error(`Integer runtime ${label} requires all explicit TEST task and address arguments`)
  }
  const role = values.get(roleArgument)
  if (!['PRIMARY', 'BACKUP'].includes(role)) throw new Error(`Integer runtime ${label} requires PRIMARY or BACKUP`)
  return Object.freeze({
    ...Object.fromEntries(entries.map(([argument, key]) => [key, parseIntegerRuntimeSiteId(values.get(argument))])),
    role,
  })
}

function parseIntegerRuntimeSiteId(value) {
  if (typeof value !== 'string' || !/^[1-9][0-9]*$/u.test(value)) {
    throw new Error('Integer runtime --integer-site-id must be a canonical positive decimal')
  }
  const parsed = BigInt(value)
  if (parsed > INTEGER_RUNTIME_SQLITE_MAX_ID) {
    throw new Error('Integer runtime --integer-site-id must be within SQLite int64')
  }
  return parsed <= INTEGER_RUNTIME_JSON_SAFE_ID ? Number(parsed) : value
}

export function buildIntegerRuntimeSnapshotDocument(snapshot) {
  if (!snapshot || typeof snapshot !== 'object' || Array.isArray(snapshot)) {
    throw new TypeError('Integer runtime static snapshot must be an object')
  }
  const json = JSON.stringify(snapshot, null, 2)
  const escaped = json.replace(/[&<>"']/gu, (character) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[character]))
  return `<!doctype html><html><head><meta charset="utf-8"><title>NetConsole V2 Static Snapshot</title></head><body><pre>${escaped}</pre></body></html>`
}

export function buildIntegerRuntimeSnapshotUrl(snapshot) {
  return `data:text/html;charset=utf-8,${encodeURIComponent(buildIntegerRuntimeSnapshotDocument(snapshot))}`
}

export async function runIntegerRuntimeBrowserWindow({
  BrowserWindow,
  sessionToken,
  integerSite,
  loggerRoot,
  quickPingScope,
  syslogScope,
  heartbeatScope,
  pythonExecutable,
  cwd,
  rendererOrigin,
  fetchImpl,
  spawnImpl,
  timeoutMs,
  launchRuntime = launchIntegerRuntime,
  readStaticSnapshot = readIntegerRuntimeStaticSnapshot,
  existingWindow,
  rendererTarget,
  beforeLoad,
  waitForRendererReady,
} = {}) {
  if (typeof BrowserWindow !== 'function') throw new TypeError('Integer runtime BrowserWindow is required')
  if (existingWindow && !rendererTarget) {
    throw new TypeError('Integer runtime existing BrowserWindow requires a renderer target')
  }
  if (rendererTarget && !existingWindow) {
    throw new TypeError('Integer runtime renderer target requires an existing BrowserWindow')
  }
  const runtime = await launchRuntime({
    pythonExecutable,
    sessionToken,
    integerSite,
    loggerRoot,
    ...(quickPingScope ? { quickPingScope } : {}),
    ...(syslogScope ? { syslogScope } : {}),
    ...(heartbeatScope ? { heartbeatScope } : {}),
    cwd,
    rendererOrigin,
    fetchImpl,
    spawnImpl,
    timeoutMs,
  })
  let window
  try {
    window = existingWindow
    let snapshot
    if (rendererTarget) {
      if (rendererTarget.includes(sessionToken)) {
        throw new Error('Integer runtime renderer target must not contain the session token')
      }
      window = existingWindow
      await beforeLoad?.(runtime, window, sessionToken)
      await window.loadURL(rendererTarget)
      await waitForRendererReady?.()
    } else {
      snapshot = await readStaticSnapshot({
        baseUrl: runtime.baseUrl,
        sessionToken,
        integerSite,
        fetchImpl,
        timeoutMs,
      })
      window = new BrowserWindow({
        show: false,
        width: 1200,
        height: 800,
        backgroundColor: '#0f141c',
        webPreferences: {
          contextIsolation: true,
          nodeIntegration: false,
          sandbox: true,
        },
      })
      await window.loadURL(buildIntegerRuntimeSnapshotUrl(snapshot))
    }
    return Object.freeze({
      runtime,
      ...(snapshot ? { snapshot } : {}),
      window,
      stop: async () => {
        if (!window.isDestroyed?.()) window.destroy()
        await runtime.stop()
      },
    })
  } catch (error) {
    if (window && !window.isDestroyed?.()) window.destroy()
    await runtime.stop()
    throw error
  }
}

function projectRootFromScript() {
  return resolve(dirname(resolve(process.argv[1])), '..', '..')
}

function commonCheckoutRoot(projectRoot) {
  try {
    const commonGitDir = execFileSync(
      'git',
      ['-C', projectRoot, 'rev-parse', '--path-format=absolute', '--git-common-dir'],
      { encoding: 'utf8', windowsHide: true },
    ).trim()
    return resolve(commonGitDir, '..')
  } catch {
    return projectRoot
  }
}

async function runExplicitIntegerRuntimeWindow() {
  const options = parseIntegerRuntimeArguments(process.argv.slice(2))
  if (options.quickPingScope || options.syslogScope || options.heartbeatScope) throw new Error('Integer runtime collection controls require the actual TEST desktop entry')
  const projectRoot = projectRootFromScript()
  if (options.pythonExecutable && (!isAbsolute(options.pythonExecutable) || !existsSync(options.pythonExecutable))) {
    throw new Error('Integer runtime Python executable must be an existing absolute path')
  }
  const pythonExecutable = options.pythonExecutable || discoverProjectPython({
    projectRoot,
    commonRoot: commonCheckoutRoot(projectRoot),
    environment: {},
    log: () => undefined,
  })
  const { app, BrowserWindow } = await import('electron')
  const sessionToken = randomBytes(32).toString('base64url')
  const integerSite = {
    root: options.siteRoot,
    site_id: options.siteId,
    launch_id: options.launchId,
  }

  await app.whenReady()
  let session
  let stopping = false
  const stop = async (exitCode) => {
    if (stopping) return
    stopping = true
    try {
      await session?.stop()
    } finally {
      app.exit(exitCode)
    }
  }
  app.on('before-quit', (event) => {
    if (stopping) return
    event.preventDefault()
    void stop(0)
  })
  app.on('window-all-closed', () => { void stop(0) })
  try {
    session = await runIntegerRuntimeBrowserWindow({
      BrowserWindow,
      sessionToken,
      integerSite,
      loggerRoot: options.loggerRoot,
      pythonExecutable,
      cwd: resolve(projectRoot, 'src'),
    })
    process.stdout.write('V2 integer runtime BrowserWindow is ready (hidden)\n')
  } catch (error) {
    process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`)
    await stop(1)
  }
}

if (process.argv[1] && basename(resolve(process.argv[1])) === 'integer-runtime-window.mjs') {
  void runExplicitIntegerRuntimeWindow()
}
