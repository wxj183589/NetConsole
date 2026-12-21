import assert from 'node:assert/strict'
import { test } from 'node:test'
import { EventEmitter } from 'node:events'
import { PassThrough } from 'node:stream'
import { dirname, join } from 'node:path'

import {
  buildIntegerRuntimeEnvironment,
  buildIntegerRuntimeHandshake,
  buildIntegerRuntimeLauncherArguments,
  checkIntegerRuntime,
  launchIntegerRuntime,
  readIntegerRuntimeStaticSnapshot,
  INTEGER_RUNTIME_DEFAULT_TIMEOUT_MS,
  INTEGER_RUNTIME_HEALTH_PATH,
  INTEGER_RUNTIME_LAUNCH_ARGUMENT,
  INTEGER_RUNTIME_MAX_TIMEOUT_MS,
  INTEGER_RUNTIME_MODEL,
  INTEGER_RUNTIME_READY_PATH,
  INTEGER_RUNTIME_SCHEMA_VERSION,
  INTEGER_RUNTIME_STATIC_SNAPSHOT_PATH,
} from './integer-runtime-contract.mjs'
import { cleanupIsolatedRuntime, createIsolatedRuntime, resolveTestArtifactPath } from './dev-runtime.mjs'

const baseUrl = 'http://127.0.0.1:43127'
const sessionToken = 'S'.repeat(32)
const workspaceTestRunsRoot = dirname(dirname(resolveTestArtifactPath('_runs', 'integer-runtime-contract')))
const syntheticSiteRoot = join(workspaceTestRunsRoot, 'electron-unit')
const syntheticLoggerRoot = join(workspaceTestRunsRoot, 'electron-vitest')
const nestedSiteRoot = join(workspaceTestRunsRoot, 'dot-gui-9dcfb61f8c', 'active')
const nestedLoggerRoot = join(nestedSiteRoot, 'runtime')
const integerSite = {
  root: syntheticSiteRoot,
  site_id: '9223372036854775807',
  launch_id: 'a'.repeat(32),
}
const loggerRoot = syntheticLoggerRoot

function response(payload, { ok = true, status = 200, headers = { 'cache-control': 'no-store' }, ...metadata } = {}) {
  return { ok, status, headers, ...metadata, json: async () => payload }
}

function validPayload(status, overrides = {}) {
  return {
    model: INTEGER_RUNTIME_MODEL,
    schema_version: INTEGER_RUNTIME_SCHEMA_VERSION,
    site_id: integerSite.site_id,
    launch_id: integerSite.launch_id,
    status,
    ...overrides,
  }
}

function checkOptions(fetchImpl, overrides = {}) {
  return {
    baseUrl,
    sessionToken,
    integerSite,
    fetchImpl,
    ...overrides,
  }
}

test('builds the exact Python integer runtime argv and stdin handshake', () => {
  assert.deepEqual(buildIntegerRuntimeLauncherArguments(), [
    '-m',
    'netconsole.backend.electron_runtime',
    '--dev-mode',
    INTEGER_RUNTIME_LAUNCH_ARGUMENT,
    '--host',
    '127.0.0.1',
    '--port',
    '0',
  ])
  assert.throws(() => buildIntegerRuntimeLauncherArguments({ port: 43127 }), /ephemeral port 0/)
  assert.deepEqual(buildIntegerRuntimeLauncherArguments({ rendererOrigin: 'http://127.0.0.1:5173' }).slice(-2), [
    '--renderer-origin',
    'http://127.0.0.1:5173',
  ])
  assert.throws(
    () => buildIntegerRuntimeLauncherArguments({ rendererOrigin: 'http://localhost:5173' }),
    /renderer origin/,
  )
  assert.deepEqual(buildIntegerRuntimeHandshake({ sessionToken, integerSite }), {
    session_token: sessionToken,
    integer_site: integerSite,
  })
})

test('isolates the child environment from inherited production and profile selectors', () => {
  const environment = buildIntegerRuntimeEnvironment({
    integerSiteRoot: integerSite.root,
    loggerRoot,
    baseEnvironment: {
      PATH: 'kept',
      NETCONSOLE_DATA_ROOT: 'production-root',
      NETCONSOLE_DEV_REAL_DATA: 'production-dev-root',
      NETCONSOLE_V2_REPOSITORY_PROFILE: 'default-profile',
      NETCONSOLE_V2_REPOSITORY_ROOT: 'default-root',
      NETCONSOLE_V2_SITE_UUID: 'default-site',
      NETCONSOLE_PROFILE: 'default-profile',
      NETCONSOLE_PROJECT_ROOT: 'old-project-root',
      NETCONSOLE_LOG_ROOT: 'old-log-root',
      NETCONSOLE_TEMP_ROOT: 'old-temp-root',
      NETCONSOLE_PORTABLE_BUILD: '1',
      NETCONSOLE_SESSION_TOKEN: 'inherited-token',
      NETCONSOLE_RUNTIME_SESSION: 'inherited-session',
      PYTHONPATH: 'untrusted-python-path',
      NODE_OPTIONS: 'untrusted-node-options',
      TEMP: 'untrusted-temp',
      TMP: 'untrusted-tmp',
    },
  })
  assert.equal(environment.PATH, 'kept')
  assert.equal(environment.NETCONSOLE_RUNTIME_MODE, 'test')
  assert.equal(environment.NETCONSOLE_ALLOW_PRODUCTION_WRITE, '0')
  assert.equal(environment.NETCONSOLE_COLLECTION_MODE, 'disabled')
  assert.equal(environment.NETCONSOLE_DATA_ROOT, loggerRoot)
  assert.equal(environment.NETCONSOLE_DEV_REAL_DATA, undefined)
  assert.equal(environment.NETCONSOLE_V2_REPOSITORY_PROFILE, undefined)
  assert.equal(environment.NETCONSOLE_V2_REPOSITORY_ROOT, undefined)
  assert.equal(environment.NETCONSOLE_V2_SITE_UUID, undefined)
  assert.equal(environment.NETCONSOLE_PROFILE, undefined)
  assert.equal(environment.NETCONSOLE_PROJECT_ROOT, undefined)
  assert.equal(environment.NETCONSOLE_LOG_ROOT, undefined)
  assert.equal(environment.NETCONSOLE_TEMP_ROOT, undefined)
  assert.equal(environment.NETCONSOLE_PORTABLE_BUILD, undefined)
  assert.equal(environment.NETCONSOLE_SESSION_TOKEN, undefined)
  assert.equal(environment.NETCONSOLE_RUNTIME_SESSION, undefined)
  assert.equal(environment.PYTHONPATH, undefined)
  assert.equal(environment.NODE_OPTIONS, undefined)
  assert.equal(environment.TEMP, undefined)
  assert.equal(environment.TMP, undefined)
})

test('does not spawn for untrusted, nested, or same-identity TEST roots', async () => {
  let spawnCalls = 0
  const spawnImpl = () => {
    spawnCalls += 1
    throw new Error('spawn must not be reached')
  }
  const launchOptions = {
    pythonExecutable: 'python',
    sessionToken,
    integerSite,
    loggerRoot,
    spawnImpl,
  }

  await assert.rejects(
    launchIntegerRuntime({
      ...launchOptions,
      integerSite: { ...integerSite, root: `${integerSite.root}\\..\\untrusted` },
    }),
    /dotdot/,
  )
  for (const [root, expected] of [
    [`\\\\server\\share\\NetConsole-Workspace\\test-data\\NetConsole\\_runs\\electron-unit`, /UNC/],
    [`\\\\?\\D:\\study\\NetConsole-Workspace\\test-data\\NetConsole\\_runs\\electron-unit`, /UNC/],
    [`${integerSite.root}:stream`, /ADS/],
    [integerSite.root.replace('electron-unit', 'ELECTRON-UNIT'), /canonical/],
  ]) {
    await assert.rejects(
      launchIntegerRuntime({
        ...launchOptions,
        integerSite: { ...integerSite, root },
      }),
      expected,
    )
  }
  await assert.rejects(
    launchIntegerRuntime({ ...launchOptions, loggerRoot: integerSite.root }),
    /separate filesystem identities/,
  )

  await assert.rejects(
    launchIntegerRuntime({
      ...launchOptions,
      integerSite: { ...integerSite, root: nestedSiteRoot },
      loggerRoot: nestedLoggerRoot,
    }),
    /must not be nested/,
  )
  assert.equal(spawnCalls, 0)
})

test('listener deadline fails closed without authenticating and releases the owned child', {
  skip: process.platform !== 'win32' && 'requires native Windows TEST root admission',
}, async (context) => {
  const site = createIsolatedRuntime(undefined, '', 'h7-node-timeout-site')
  context.after(() => cleanupIsolatedRuntime(site.root))
  const logger = createIsolatedRuntime(undefined, '', 'h7-node-timeout-logger')
  context.after(() => cleanupIsolatedRuntime(logger.root))
  const child = Object.assign(new EventEmitter(), {
    stdin: new PassThrough(),
    stdout: new PassThrough(),
    stderr: new PassThrough(),
    exitCode: null,
  })
  const stdinChunks = []
  child.stdin.on('data', (chunk) => stdinChunks.push(chunk.toString('utf8')))
  let kills = 0
  child.kill = () => {
    kills += 1
    child.exitCode = 1
    child.emit('exit', 1, null)
  }
  let requests = 0

  await assert.rejects(launchIntegerRuntime({
    sessionToken,
    integerSite: { ...integerSite, root: site.root },
    loggerRoot: logger.root,
    timeoutMs: 10,
    spawnImpl: () => child,
    fetchImpl: async () => { requests += 1; throw new Error('must not authenticate') },
  }), /listening exceeded 10ms/)

  assert.equal(requests, 0)
  assert.equal(kills, 1)
  assert.equal(child.exitCode, 1)
  assert.ok(child.stdin.destroyed)
  assert.equal(stdinChunks.length, 1, 'only the startup handshake, never a successful drain or exit control')
})

test('accepts a synthetic real contract with authenticated headers and exact integer pairing', async () => {
  const requests = []
  const result = await checkIntegerRuntime(checkOptions(async (url, options) => {
    requests.push({ url, options })
    return response(validPayload(url.pathname === INTEGER_RUNTIME_READY_PATH ? 'ready' : 'ok'))
  }))

  assert.deepEqual(requests.map(({ url }) => url.pathname), [INTEGER_RUNTIME_READY_PATH, INTEGER_RUNTIME_HEALTH_PATH])
  assert.ok(requests.every(({ options }) => options.redirect === 'error'))
  assert.ok(requests.every(({ options }) => options.cache === 'no-store'))
  assert.ok(requests.every(({ options }) => options.headers['x-netconsole-session'] === sessionToken))
  assert.ok(requests.every(({ url }) => !url.href.includes(sessionToken)))
  assert.strictEqual(requests[0].options.signal, requests[1].options.signal)
  assert.deepEqual(result, {
    model: INTEGER_RUNTIME_MODEL,
    schemaVersion: INTEGER_RUNTIME_SCHEMA_VERSION,
    status: 'ready',
  })
})

test('reads the Static snapshot only through the authenticated no-store path and exact site scope', async () => {
  const requests = []
  const snapshot = {
    kind: 'netconsole-v2-static-snapshot',
    schema: 1,
    site_id: integerSite.site_id,
    records: { devices: [] },
  }
  await assert.doesNotReject(
    readIntegerRuntimeStaticSnapshot(checkOptions(async (url, options) => {
      requests.push({ url, options })
      return response(snapshot)
    })),
  )
  assert.deepEqual(requests.map(({ url }) => url.pathname), [INTEGER_RUNTIME_STATIC_SNAPSHOT_PATH])
  assert.equal(requests[0].options.cache, 'no-store')
  assert.equal(requests[0].options.redirect, 'error')
  assert.equal(requests[0].options.headers['x-netconsole-session'], sessionToken)
  assert.equal(requests[0].url.href.includes(sessionToken), false)

  await assert.rejects(
    readIntegerRuntimeStaticSnapshot(checkOptions(async () => response({
      ...snapshot,
      site_id: '9007199254740993',
    }))),
    /static snapshot contract is missing or mismatched/,
  )
})

test('rejects the old reflected proof and mismatched site or launch fields', async () => {
  await assert.rejects(
    checkIntegerRuntime(checkOptions(async () => response({
      ...validPayload('ready'),
      runtime_challenge: 'old-proof',
      runtime_session: 'old-session',
    }))),
    /contract is missing or mismatched/,
  )

  await assert.rejects(
    checkIntegerRuntime(checkOptions(async () => response(validPayload('ready', { site_id: '9007199254740993' })))),
    /contract is missing or mismatched/,
  )

  await assert.rejects(
    checkIntegerRuntime(checkOptions(async () => response(validPayload('ready', { launch_id: 'b'.repeat(32) })))),
    /contract is missing or mismatched/,
  )

  let requests = 0
  await assert.rejects(
    checkIntegerRuntime({
      baseUrl,
      sessionToken,
      integerSite: { ...integerSite, launch_id: 'b'.repeat(32) },
      fetchImpl: async () => {
        requests += 1
        return response(validPayload('ready'))
      },
    }),
    /contract/,
  )
  assert.equal(requests, 1)
})

test('rejects redirects and missing no-store response policy', async () => {
  await assert.rejects(
    checkIntegerRuntime(checkOptions(async () => response(validPayload('ready'), { redirected: true }))),
    /redirect rejected/,
  )

  await assert.rejects(
    checkIntegerRuntime(checkOptions(async (url) => response(validPayload('ready'), {
      url: `${url.origin}/unexpected`,
    }))),
    /redirect rejected/,
  )

  await assert.rejects(
    checkIntegerRuntime(checkOptions(async () => response(validPayload('ready'), { headers: {} }))),
    /cache policy rejected/,
  )
})

test('bounds the authenticated ready and health operation', async () => {
  let observedSignal
  await assert.rejects(
    checkIntegerRuntime(checkOptions((_url, options) => {
      observedSignal = options.signal
      return new Promise(() => {})
    }, { timeoutMs: 10 })),
    /operation exceeded 10ms/,
  )
  assert.equal(observedSignal.aborted, true)

  await assert.rejects(
    checkIntegerRuntime(checkOptions(async () => response(validPayload('ready')), { timeoutMs: 0 })),
    /between 1 and/,
  )
  assert.ok(INTEGER_RUNTIME_DEFAULT_TIMEOUT_MS < INTEGER_RUNTIME_MAX_TIMEOUT_MS)
})

test('rejects invalid integer wire IDs and invalid authentication inputs before fetch', async () => {
  const fetchImpl = async () => response(validPayload('ready'))
  await assert.rejects(
    checkIntegerRuntime(checkOptions(fetchImpl, { sessionToken: 'short' })),
    /32\.\.256/,
  )
  await assert.rejects(
    checkIntegerRuntime(checkOptions(fetchImpl, { integerSite: { ...integerSite, site_id: Number.MAX_SAFE_INTEGER + 2 } })),
    /safe positive integer/,
  )
  await assert.rejects(
    checkIntegerRuntime(checkOptions(fetchImpl, { integerSite: { ...integerSite, site_id: '09007199254740993' } })),
    /safe positive integer/,
  )
  await assert.rejects(
    checkIntegerRuntime(checkOptions(fetchImpl, { integerSite: { ...integerSite, site_id: '9223372036854775808' } })),
    /within SQLite int64/,
  )
})

test('rejects a not-ready response without probing health', async () => {
  const paths = []
  await assert.rejects(
    checkIntegerRuntime(checkOptions(async (url) => {
      paths.push(url.pathname)
      return response(validPayload('starting'))
    })),
    /contract is missing or mismatched/,
  )
  assert.deepEqual(paths, [INTEGER_RUNTIME_READY_PATH])
})

test('rejects a wrong model or HTTP status without reporting success', async () => {
  await assert.rejects(
    checkIntegerRuntime(checkOptions(async () => response(validPayload('ready', { model: 'netconsole-legacy' })))),
    /contract is missing or mismatched/,
  )

  await assert.rejects(
    checkIntegerRuntime(checkOptions(async () => response(validPayload('ready'), { status: 503, ok: false }))),
    /request failed/,
  )
})

test('rejects invalid loopback origins and transport failures', async () => {
  await assert.rejects(
    checkIntegerRuntime(checkOptions(async () => response(validPayload('ready')), { baseUrl: 'http://localhost:43127' })),
    /127\.0\.0\.1/,
  )
  await assert.rejects(
    checkIntegerRuntime(checkOptions(async () => { throw new Error('connection refused') })),
    /request failed/,
  )
})
