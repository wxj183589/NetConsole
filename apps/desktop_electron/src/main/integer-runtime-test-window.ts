import { randomBytes } from 'node:crypto'
import { isAbsolute, relative, resolve, sep } from 'node:path'

import { WINDOWS_TEST_DATA_ROOT } from './development-data-root'

import {
  INTEGER_RUNTIME_FLAG,
  parseIntegerRuntimeArguments,
  runIntegerRuntimeBrowserWindow,
  type IntegerHeartbeatScope,
  type IntegerQuickPingScope,
  type IntegerSyslogScope,
  type IntegerRuntimeBrowserWindowConstructor,
  type IntegerRuntimeBrowserWindowOptions,
  type IntegerRuntimeBrowserWindowSession,
  type IntegerRuntimeSiteId,
} from '../../scripts/integer-runtime-window.mjs'

// Native TEST Heartbeat admission can exceed the shared default on a cold Windows start.
const WINDOWS_HEARTBEAT_TEST_TIMEOUT_MS = 12_000

export { INTEGER_RUNTIME_FLAG }

export type IntegerRuntimeTestSession = IntegerRuntimeBrowserWindowSession

interface IntegerRuntimeStartupOptions {
  siteRoot: string
  siteId: IntegerRuntimeSiteId
  launchId: string
  loggerRoot: string
  quickPingScope?: IntegerQuickPingScope
  syslogScope?: IntegerSyslogScope
  heartbeatScope?: IntegerHeartbeatScope
  dataRoot: string
}

type RuntimeWindowRunner = (
  options: IntegerRuntimeBrowserWindowOptions,
) => Promise<IntegerRuntimeTestSession>

export function readIntegerRuntimeTestStartupArguments(
  argv: readonly string[] = process.argv.slice(1),
  environment: NodeJS.ProcessEnv = process.env,
  isPackaged = false,
): IntegerRuntimeStartupOptions | undefined {
  const flagIndex = argv.indexOf(INTEGER_RUNTIME_FLAG)
  if (flagIndex < 0) return undefined
  if (isPackaged) throw new Error('Integer runtime TEST is development-only')

  const parsed = parseIntegerRuntimeArguments([...argv.slice(flagIndex)])
  if (parsed.pythonExecutable !== undefined) {
    throw new Error('Actual Electron integer runtime startup does not accept --python')
  }
  const dataRoot = requireIsolatedTestEnvironment(environment)

  return Object.freeze({
    siteRoot: requireString(parsed.siteRoot, '--integer-site-root'),
    siteId: parsed.siteId,
    launchId: requireString(parsed.launchId, '--integer-launch-id'),
    loggerRoot: requireString(parsed.loggerRoot, '--integer-logger-root'),
    ...(parsed.quickPingScope ? { quickPingScope: parsed.quickPingScope } : {}),
    ...(parsed.syslogScope ? { syslogScope: parsed.syslogScope } : {}),
    ...(parsed.heartbeatScope ? { heartbeatScope: parsed.heartbeatScope } : {}),
    dataRoot,
  })
}

export async function startIntegerRuntimeTestWindow({
  BrowserWindow,
  pythonExecutable,
  cwd,
  argv,
  environment,
  runWindow = runIntegerRuntimeBrowserWindow,
  existingWindow,
  rendererTarget,
  rendererOrigin,
  beforeLoad,
  waitForRendererReady,
}: {
  BrowserWindow: IntegerRuntimeBrowserWindowConstructor
  pythonExecutable: string
  cwd: string
  argv?: readonly string[]
  environment?: NodeJS.ProcessEnv
  runWindow?: RuntimeWindowRunner
  existingWindow?: IntegerRuntimeBrowserWindowOptions['existingWindow']
  rendererTarget?: string
  rendererOrigin?: string
  beforeLoad?: IntegerRuntimeBrowserWindowOptions['beforeLoad']
  waitForRendererReady?: IntegerRuntimeBrowserWindowOptions['waitForRendererReady']
}): Promise<IntegerRuntimeTestSession | undefined> {
  const options = readIntegerRuntimeTestStartupArguments(argv, environment)
  if (!options) return undefined

  return runWindow({
    BrowserWindow,
    sessionToken: randomBytes(32).toString('base64url'),
    integerSite: {
      root: options.siteRoot,
      site_id: options.siteId,
      launch_id: options.launchId,
    },
    loggerRoot: options.loggerRoot,
    ...(options.quickPingScope ? { quickPingScope: options.quickPingScope } : {}),
    ...(options.syslogScope ? { syslogScope: options.syslogScope } : {}),
    ...(options.heartbeatScope ? { heartbeatScope: options.heartbeatScope } : {}),
    ...(options.heartbeatScope && process.platform === 'win32'
      ? { timeoutMs: WINDOWS_HEARTBEAT_TEST_TIMEOUT_MS }
      : {}),
    pythonExecutable,
    cwd,
    ...(existingWindow ? { existingWindow } : {}),
    ...(rendererTarget ? { rendererTarget } : {}),
    ...(rendererOrigin ? { rendererOrigin } : {}),
    ...(beforeLoad ? { beforeLoad } : {}),
    ...(waitForRendererReady ? { waitForRendererReady } : {}),
  })
}

function requireIsolatedTestEnvironment(environment: NodeJS.ProcessEnv): string {
  const required: Record<string, string> = {
    NETCONSOLE_RUNTIME_MODE: 'test',
    NETCONSOLE_STORAGE_MODE: 'isolated_test',
    NETCONSOLE_DEV_TEMP_DATA_ROOT: '1',
  }
  for (const [key, expected] of Object.entries(required)) {
    if (environment[key] !== expected) {
      throw new Error(`Integer runtime startup requires ${key}=${expected}`)
    }
  }
  if (environment.NETCONSOLE_DEV_REAL_DATA === '1' || environment.NETCONSOLE_V2_TEST_HOME) {
    throw new Error('Integer runtime startup rejects real-data or external TEST selectors')
  }

  const dataRoot = environment.NETCONSOLE_DATA_ROOT?.trim()
  if (!dataRoot || !isAbsolute(dataRoot)) {
    throw new Error('Integer runtime startup requires an isolated TEST data root')
  }
  const relativeRoot = relative(resolve(WINDOWS_TEST_DATA_ROOT), resolve(dataRoot))
  const parts = relativeRoot.split(sep).filter(Boolean)
  if (parts.length !== 3 || parts[0] !== '_runs') {
    throw new Error('Integer runtime startup data root must be one authorized TEST run')
  }
  return dataRoot
}

function requireString(value: unknown, argument: string): string {
  if (typeof value !== 'string' || !value) throw new Error(`${argument} requires a value`)
  return value
}
