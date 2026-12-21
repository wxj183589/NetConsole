import { spawn as spawnChild } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { lstatSync, realpathSync } from 'node:fs'
import { dirname, parse, relative, resolve, sep } from 'node:path'

import { resolveTestArtifactPath } from './dev-runtime.mjs'

const INTEGER_RUNTIME_MODEL = 'netconsole-v2-integer'
const INTEGER_RUNTIME_SCHEMA_VERSION = 1
const INTEGER_RUNTIME_PYTHON_MODULE = 'netconsole.backend.electron_runtime'
const INTEGER_RUNTIME_LAUNCH_ARGUMENT = '--v2-integer-runtime'
const INTEGER_RUNTIME_READY_PATH = '/api/v2/integer/ready'
const INTEGER_RUNTIME_HEALTH_PATH = '/api/v2/integer/health'
const SYSLOG_PATH = '/api/v2/integer/syslog'
const SYSLOG_IDS = ['run_id', 'session_id', 'stream_id']
const SYSLOG_STATES = new Set(['READY', 'RUNNING', 'PARTIAL', 'STOPPED', 'UNAVAILABLE'])
const PROBE_IDS = ['task_id', 'session_id', 'source_id', 'generation_id', 'device_id', 'address_id']
const PROBE_STATES = new Set(['READY', 'RUNNING', 'STOPPED', 'COMPLETED', 'CANCELLED', 'FAILED', 'FAILED_UNCONFIRMED'])
const INTEGER_RUNTIME_STATIC_SNAPSHOT_PATH = '/api/v2/integer/static-snapshot'
const INTEGER_RUNTIME_DEFAULT_TIMEOUT_MS = 5_000
const INTEGER_RUNTIME_MAX_TIMEOUT_MS = 30_000
const INTEGER_RUNTIME_MAX_SESSION_TOKEN_LENGTH = 256
const INTEGER_RUNTIME_MAX_ROOT_LENGTH = 3_000
const INTEGER_RUNTIME_MAX_JSON_LINE_LENGTH = 8_192
const INTEGER_RUNTIME_JSON_SAFE_ID = BigInt(Number.MAX_SAFE_INTEGER)
const INTEGER_RUNTIME_SQLITE_MAX_ID = (1n << 63n) - 1n
const INTEGER_RUNTIME_WORKSPACE_TEST_RUNS_ROOT = dirname(
  dirname(resolveTestArtifactPath('_runs', 'integer-runtime-contract')),
)

export {
  INTEGER_RUNTIME_DEFAULT_TIMEOUT_MS,
  INTEGER_RUNTIME_HEALTH_PATH,
  INTEGER_RUNTIME_LAUNCH_ARGUMENT,
  INTEGER_RUNTIME_MAX_TIMEOUT_MS,
  INTEGER_RUNTIME_MODEL,
  INTEGER_RUNTIME_READY_PATH,
  INTEGER_RUNTIME_SCHEMA_VERSION,
  INTEGER_RUNTIME_STATIC_SNAPSHOT_PATH,
}

export function buildIntegerRuntimeLauncherArguments({ port = 0, rendererOrigin } = {}) {
  if (port !== 0) throw new TypeError('Integer runtime requires an ephemeral port 0')
  const arguments_ = [
    '-m',
    INTEGER_RUNTIME_PYTHON_MODULE,
    '--dev-mode',
    INTEGER_RUNTIME_LAUNCH_ARGUMENT,
    '--host',
    '127.0.0.1',
    '--port',
    '0',
  ]
  if (rendererOrigin !== undefined) {
    validateRendererOrigin(rendererOrigin)
    arguments_.push('--renderer-origin', rendererOrigin)
  }
  return arguments_
}

export function buildIntegerRuntimeHandshake({
  sessionToken, integerSite, quickPingScope, quickPingCapability, syslogScope, syslogCapability,
  heartbeatScope, heartbeatCapability,
} = {}) {
  validateSessionToken(sessionToken)
  const scope = validateIntegerSite(integerSite)
  const handshake = { session_token: sessionToken, integer_site: scope }
  if (quickPingScope !== undefined) {
    const ping = validateProbeScope(quickPingScope, "Quick Ping")
    if (typeof quickPingCapability !== 'string' || !/^[a-f0-9]{64}$/u.test(quickPingCapability) || quickPingCapability === sessionToken) {
      throw new TypeError('Integer runtime Quick Ping requires distinct trusted start authority')
    }
    handshake.integer_quick_ping = Object.freeze({
      ...ping, site_id: scope.site_id, launch_id: scope.launch_id,
      task: 'quick_ping', profile: 'quick_ping', start_capability: quickPingCapability,
    })
  } else if (quickPingCapability !== undefined) {
    throw new TypeError('Integer runtime Quick Ping authority requires an explicit TEST scope')
  }
  if (syslogScope !== undefined) {
    const syslog = validateSyslogScope(syslogScope)
    if (typeof syslogCapability !== 'string' || !/^[a-f0-9]{64}$/u.test(syslogCapability)
      || syslogCapability === sessionToken || syslogCapability === quickPingCapability) {
      throw new TypeError('Integer runtime Syslog requires distinct trusted start authority')
    }
    handshake.integer_syslog = Object.freeze({
      ...syslog, site_id: scope.site_id, launch_id: scope.launch_id, start_capability: syslogCapability,
    })
  } else if (syslogCapability !== undefined) {
    throw new TypeError('Integer runtime Syslog authority requires an explicit TEST scope')
  }
  if (heartbeatScope !== undefined) {
    const probe = validateProbeScope(heartbeatScope, 'Heartbeat')
    if (typeof heartbeatCapability !== 'string' || !/^[a-f0-9]{64}$/u.test(heartbeatCapability)
      || [sessionToken, quickPingCapability, syslogCapability].includes(heartbeatCapability)) {
      throw new TypeError('Integer runtime Heartbeat requires distinct trusted start authority')
    }
    handshake.integer_heartbeat = Object.freeze({
      ...probe, site_id: scope.site_id, launch_id: scope.launch_id,
      task: 'heartbeat', profile: 'heartbeat', start_capability: heartbeatCapability,
    })
  } else if (heartbeatCapability !== undefined) {
    throw new TypeError('Integer runtime Heartbeat authority requires an explicit TEST scope')
  }
  return Object.freeze(handshake)
}

export function buildIntegerRuntimeEnvironment({ integerSiteRoot, loggerRoot, baseEnvironment = process.env } = {}) {
  validateWorkspaceTestRoot(integerSiteRoot, 'Integer runtime site root')
  validateWorkspaceTestRoot(loggerRoot, 'Integer runtime logger root')
  if (samePath(integerSiteRoot, loggerRoot)) {
    throw new TypeError('Integer runtime logger root must be separate from the site root')
  }
  if (!baseEnvironment || typeof baseEnvironment !== 'object') {
    throw new TypeError('Integer runtime base environment is required')
  }

  const environment = Object.fromEntries(
    Object.entries(baseEnvironment).filter(([key]) => !isInheritedRuntimeSelector(key)),
  )
  Object.assign(environment, {
    NETCONSOLE_RUNTIME_MODE: 'test',
    NETCONSOLE_ALLOW_PRODUCTION_WRITE: '0',
    NETCONSOLE_COLLECTION_MODE: 'disabled',
    NETCONSOLE_DATA_ROOT: loggerRoot,
  })
  return environment
}

export async function checkIntegerRuntime({
  baseUrl,
  sessionToken,
  integerSite,
  fetchImpl = globalThis.fetch,
  signal,
  timeoutMs = INTEGER_RUNTIME_DEFAULT_TIMEOUT_MS,
} = {}) {
  const origin = validateLoopbackBaseUrl(baseUrl)
  validateSessionToken(sessionToken)
  const scope = validateIntegerSite(integerSite)
  validateTimeout(timeoutMs)
  if (typeof fetchImpl !== 'function') throw new TypeError('Integer runtime fetch implementation is required')
  validateSignal(signal)

  const operation = createOperationSignal(signal, timeoutMs)
  try {
    const expected = {
      model: INTEGER_RUNTIME_MODEL,
      schema_version: INTEGER_RUNTIME_SCHEMA_VERSION,
      site_id: scope.site_id,
      launch_id: scope.launch_id,
    }
    const ready = await requestJson(fetchImpl, new URL(INTEGER_RUNTIME_READY_PATH, origin), sessionToken, operation.signal)
    assertRuntimeResponse(ready, expected, 'ready', 'ready')
    const health = await requestJson(fetchImpl, new URL(INTEGER_RUNTIME_HEALTH_PATH, origin), sessionToken, operation.signal)
    assertRuntimeResponse(health, expected, 'health', 'ok')
    return Object.freeze({
      model: INTEGER_RUNTIME_MODEL,
      schemaVersion: INTEGER_RUNTIME_SCHEMA_VERSION,
      status: 'ready',
    })
  } finally {
    operation.dispose()
  }
}

export async function readIntegerRuntimeStaticSnapshot({
  baseUrl,
  sessionToken,
  integerSite,
  fetchImpl = globalThis.fetch,
  signal,
  timeoutMs = INTEGER_RUNTIME_DEFAULT_TIMEOUT_MS,
} = {}) {
  const origin = validateLoopbackBaseUrl(baseUrl)
  validateSessionToken(sessionToken)
  const scope = validateIntegerSite(integerSite)
  validateTimeout(timeoutMs)
  if (typeof fetchImpl !== 'function') throw new TypeError('Integer runtime fetch implementation is required')
  validateSignal(signal)

  const operation = createOperationSignal(signal, timeoutMs)
  try {
    const snapshot = await requestJson(
      fetchImpl,
      new URL(INTEGER_RUNTIME_STATIC_SNAPSHOT_PATH, origin),
      sessionToken,
      operation.signal,
    )
    if (
      !snapshot
      || typeof snapshot !== 'object'
      || Array.isArray(snapshot)
      || snapshot.kind !== 'netconsole-v2-static-snapshot'
      || snapshot.schema !== 1
      || snapshot.site_id !== scope.site_id
      || !snapshot.records
      || typeof snapshot.records !== 'object'
      || Array.isArray(snapshot.records)
    ) {
      throw new Error('Integer runtime static snapshot contract is missing or mismatched')
    }
    return Object.freeze(snapshot)
  } finally {
    operation.dispose()
  }
}

function validateProbeScope(value, label) {
  if (!value || typeof value !== 'object' || Array.isArray(value)
    || Object.keys(value).length !== PROBE_IDS.length + 1 || !Object.hasOwn(value, 'role')
    || !['PRIMARY', 'BACKUP'].includes(value.role)) {
    throw new TypeError(`Integer runtime ${label} requires the exact integer TEST task and address role`)
  }
  const scope = { role: value.role }
  for (const key of PROBE_IDS) {
    if (!Object.hasOwn(value, key)) throw new TypeError(`Integer runtime ${label} requires all integer TEST identifiers`)
    validateIntegerWireId(value[key])
    scope[key] = value[key]
  }
  return Object.freeze(scope)
}

function validateSyslogScope(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)
    || Object.keys(value).length !== SYSLOG_IDS.length || SYSLOG_IDS.some((key) => !Object.hasOwn(value, key))) {
    throw new TypeError('Integer runtime Syslog requires the exact integer TEST run, session and stream')
  }
  const scope = {}
  for (const key of SYSLOG_IDS) {
    validateIntegerWireId(value[key])
    scope[key] = value[key]
  }
  return Object.freeze(scope)
}

function makeSyslogController({ baseUrl, sessionToken, scope, capability, fetchImpl, child, transport }) {
  let used = false
  async function call(action, method, startCapability) {
    if (!isChildAlive(child) || transport.stopPromise) throw new Error('Integer runtime Syslog owner is closing')
    const url = new URL(`${SYSLOG_PATH}/${action}`, baseUrl)
    url.searchParams.set('site_id', String(scope.site_id))
    url.searchParams.set('launch_id', scope.launch_id)
    const operation = createOperationSignal(undefined, INTEGER_RUNTIME_MAX_TIMEOUT_MS)
    try {
      const payload = await requestJson(fetchImpl, url, sessionToken, operation.signal, {
        method,
        ...(startCapability ? { extraHeaders: { 'x-netconsole-syslog-start': startCapability } } : {}),
      })
      if (!SYSLOG_STATES.has(payload?.state)
        || (['RUNNING', 'PARTIAL'].includes(payload.state) ? !isValidPort(payload.port) : payload.port !== null)
        || !Number.isInteger(payload.confirmed_facts) || payload.confirmed_facts < 0 || payload.confirmed_facts > 256
        || (payload.observed_loss !== undefined && (!payload.observed_loss || typeof payload.observed_loss !== 'object'
          || Array.isArray(payload.observed_loss)))) {
        throw new Error('Integer runtime Syslog status response is invalid')
      }
      return Object.freeze({
        state: payload.state, port: payload.port, confirmed_facts: payload.confirmed_facts,
        observed_loss: Boolean(payload.observed_loss && Object.keys(payload.observed_loss).length),
      })
    } finally {
      operation.dispose()
    }
  }
  return Object.freeze({
    start: () => {
      if (used) return Promise.reject(new Error('Integer runtime Syslog start is one-use'))
      used = true
      return call('start', 'POST', capability)
    },
    status: () => call('status', 'GET'),
    stop: () => call('stop', 'POST'),
  })
}

function makeProbeController({ profile, baseUrl, sessionToken, scope, capability, fetchImpl, child, transport }) {
  const heartbeat = profile === 'heartbeat'
  const label = heartbeat ? 'Heartbeat' : 'Quick Ping'
  const count = heartbeat ? 'confirmed_facts' : 'samples'
  const noReply = heartbeat ? 'TIMEOUT' : 'NO_REPLY'
  const maxReceipts = heartbeat ? 128 : 8
  let used = false
  async function call(action, method = 'GET', expectedStatus = 200, startCapability) {
    if (!isChildAlive(child) || transport.stopPromise) throw new Error(`Integer runtime ${label} owner is closing`)
    const url = new URL(`/api/v2/integer/${profile}/${action}`, baseUrl)
    url.searchParams.set('site_id', String(scope.site_id))
    url.searchParams.set('launch_id', scope.launch_id)
    const operation = createOperationSignal(undefined, INTEGER_RUNTIME_MAX_TIMEOUT_MS)
    try {
      const payload = await requestJson(fetchImpl, url, sessionToken, operation.signal, {
        method, expectedStatus,
        ...(startCapability ? { extraHeaders: { [`x-netconsole-${profile}-start`]: startCapability } } : {}),
      })
      if (action === 'facts') {
        if (!Array.isArray(payload?.facts) || payload.facts.length !== 3
          || payload.facts.some((fact) => !(fact?.outcome === 'REPLY'
            ? typeof fact.rtt_ms === 'number' && Number.isFinite(fact.rtt_ms) && fact.rtt_ms >= 0
            : fact?.outcome === noReply && fact.rtt_ms === null))) {
          throw new Error(`Integer runtime ${label} Facts response is not a bounded batch`)
        }
        return payload
      }
      if (!PROBE_STATES.has(payload?.state)
        || !Number.isInteger(payload[count]) || payload[count] < 0 || payload[count] > 3
        || !Number.isInteger(payload.sealed_receipts) || payload.sealed_receipts < 0 || payload.sealed_receipts > maxReceipts
        || typeof payload.drain_unconfirmed !== 'boolean') {
        throw new Error(`Integer runtime ${label} status response is invalid`)
      }
      return payload
    } finally {
      operation.dispose()
    }
  }
  return Object.freeze({
    start: () => {
      if (used) return Promise.reject(new Error(`Integer runtime ${label} start is one-use`))
      used = true
      return call('start', 'POST', 202, capability)
    },
    status: () => call('status'),
    facts: () => call('facts'),
    stop: () => call('stop', 'POST'),
  })
}

export async function launchIntegerRuntime({
  pythonExecutable = process.env.NETCONSOLE_PYTHON || 'python',
  sessionToken,
  integerSite,
  loggerRoot,
  quickPingScope,
  syslogScope,
  heartbeatScope,
  cwd,
  rendererOrigin,
  spawnImpl = spawnChild,
  fetchImpl = globalThis.fetch,
  timeoutMs = INTEGER_RUNTIME_DEFAULT_TIMEOUT_MS,
} = {}) {
  if (typeof pythonExecutable !== 'string' || !pythonExecutable.trim()) {
    throw new TypeError('Integer runtime Python executable is required')
  }
  validateSessionToken(sessionToken)
  const scope = validateIntegerSite(integerSite)
  validateTimeout(timeoutMs)
  const roots = authorizeIntegerRuntimeRoots(scope.root, loggerRoot)
  const authorizedScope = Object.freeze({ ...scope, root: roots.site.path })
  const environment = buildIntegerRuntimeEnvironment({
    integerSiteRoot: roots.site.path,
    loggerRoot: roots.logger.path,
  })
  const capability = quickPingScope === undefined ? undefined : randomBytes(32).toString('hex')
  const syslogCapability = syslogScope === undefined ? undefined : randomBytes(32).toString('hex')
  const heartbeatCapability = heartbeatScope === undefined ? undefined : randomBytes(32).toString('hex')
  const handshake = buildIntegerRuntimeHandshake({
    sessionToken, integerSite: authorizedScope, quickPingScope, quickPingCapability: capability,
    syslogScope, syslogCapability, heartbeatScope, heartbeatCapability,
  })
  if ([capability, syslogCapability, heartbeatCapability].some((value) => value !== undefined)) {
    environment.NETCONSOLE_STORAGE_MODE = 'isolated_test'
  }
  if (typeof spawnImpl !== 'function') throw new TypeError('Integer runtime spawn implementation is required')

  const child = spawnImpl(
    pythonExecutable,
    buildIntegerRuntimeLauncherArguments({ rendererOrigin }),
    {
      cwd,
      env: environment,
      shell: false,
      windowsHide: true,
      stdio: ['pipe', 'pipe', 'pipe'],
    },
  )
  const transport = attachChildTransport(child)
  try {
    child.stdin.write(`${JSON.stringify(handshake)}\n`, 'utf8')
    const listening = await waitWithTimeout(transport.listening, timeoutMs, 'listening')
    if (listening.host !== '127.0.0.1' || !isValidPort(listening.port)) {
      throw new Error('Integer runtime listener must be owned on 127.0.0.1 with an exact port')
    }
    if (!isChildAlive(child)) throw new Error('Integer runtime child exited before authentication')
    const baseUrl = `http://127.0.0.1:${listening.port}`
    await checkIntegerRuntime({
      baseUrl,
      sessionToken,
      integerSite: authorizedScope,
      fetchImpl,
      timeoutMs,
    })
    if (!isChildAlive(child)) throw new Error('Integer runtime child exited after authentication')

    const runtime = {
      baseUrl,
      port: listening.port,
      stop: () => stopIntegerRuntime({ child, transport }),
      ...(syslogCapability === undefined ? {} : { syslog: makeSyslogController({
        baseUrl, sessionToken, scope: authorizedScope, capability: syslogCapability, fetchImpl, child, transport,
      }) }),
      ...(capability === undefined ? {} : { quickPing: makeProbeController({
        profile: 'quick-ping', baseUrl, sessionToken, scope: authorizedScope, capability, fetchImpl, child, transport,
      }) }),
      ...(heartbeatCapability === undefined ? {} : { heartbeat: makeProbeController({
        profile: 'heartbeat', baseUrl, sessionToken, scope: authorizedScope, capability: heartbeatCapability,
        fetchImpl, child, transport,
      }) }),
    }
    return Object.freeze(runtime)
  } catch (error) {
    await terminateChild(child, transport)
    throw error
  }
}

async function stopIntegerRuntime({ child, transport }) {
  if (transport.stopPromise) return transport.stopPromise
  transport.stopPromise = (async () => {
    if (isChildAlive(child)) {
      sendControl(child, { command: 'shutdown' })
      await waitWithTimeout(transport.shutdownComplete, INTEGER_RUNTIME_MAX_TIMEOUT_MS, 'shutdown')
      if (isChildAlive(child)) {
        sendControl(child, { command: 'exit' })
        child.stdin.end()
      }
    }
    await waitWithTimeout(transport.exited, INTEGER_RUNTIME_MAX_TIMEOUT_MS, 'exit')
  })().catch(async (error) => {
    await terminateChild(child, transport)
    throw error
  })
  return transport.stopPromise
}

function validateLoopbackBaseUrl(value) {
  if (typeof value !== 'string' || !value.trim()) throw new TypeError('Integer runtime base URL is required')
  let url
  try {
    url = new URL(value)
  } catch {
    throw new TypeError('Integer runtime base URL must be a valid URL')
  }
  if (
    url.protocol !== 'http:'
    || url.hostname !== '127.0.0.1'
    || !url.port
    || url.username
    || url.password
    || url.pathname !== '/'
    || url.search
    || url.hash
  ) {
    throw new TypeError('Integer runtime base URL must be an http://127.0.0.1:<port> origin')
  }
  return url
}

async function requestJson(fetchImpl, url, sessionToken, signal, {
  method, expectedStatus = 200, extraHeaders,
} = {}) {
  let response
  try {
    response = await awaitWithAbort(
      () => fetchImpl(url, {
        cache: 'no-store',
        redirect: 'error',
        headers: { 'x-netconsole-session': sessionToken, ...extraHeaders },
        ...(method ? { method } : {}),
        signal,
      }),
      signal,
    )
  } catch (error) {
    if (error?.code === 'INTEGER_RUNTIME_TIMEOUT') throw error
    throw new Error(`Integer runtime request failed: ${url.pathname}`)
  }
  if (
    response?.redirected === true
    || response?.type === 'opaqueredirect'
    || (typeof response?.url === 'string' && response.url && response.url !== url.href)
  ) {
    throw new Error(`Integer runtime redirect rejected: ${url.pathname}`)
  }
  if (response?.status !== expectedStatus || !response?.ok) {
    throw new Error(`Integer runtime request failed: ${url.pathname}`)
  }
  if (readHeader(response, 'cache-control') !== 'no-store') {
    throw new Error(`Integer runtime cache policy rejected: ${url.pathname}`)
  }
  try {
    return await awaitWithAbort(() => response.json(), signal)
  } catch (error) {
    if (error?.code === 'INTEGER_RUNTIME_TIMEOUT') throw error
    throw new Error(`Integer runtime response is not JSON: ${url.pathname}`)
  }
}

function assertRuntimeResponse(value, expected, stage, status) {
  if (
    !value
    || typeof value !== 'object'
    || Array.isArray(value)
    || value.model !== expected.model
    || value.schema_version !== expected.schema_version
    || value.site_id !== expected.site_id
    || value.launch_id !== expected.launch_id
    || value.status !== status
  ) {
    throw new Error(`Integer runtime ${stage} contract is missing or mismatched`)
  }
}

function validateSessionToken(value) {
  if (
    typeof value !== 'string'
    || value.length < 32
    || value.length > INTEGER_RUNTIME_MAX_SESSION_TOKEN_LENGTH
    || !/^[A-Za-z0-9_-]+$/u.test(value)
  ) {
    throw new TypeError('Integer runtime session token must be a 32..256 character URL-safe string')
  }
}

function validateRendererOrigin(value) {
  let url
  try {
    url = new URL(value)
  } catch {
    throw new TypeError('Integer runtime renderer origin must be a valid URL')
  }
  if (
    url.protocol !== 'http:'
    || url.hostname !== '127.0.0.1'
    || !url.port
    || url.username
    || url.password
    || url.pathname !== '/'
    || url.search
    || url.hash
    || url.origin !== value
  ) {
    throw new TypeError('Integer runtime renderer origin must be an http://127.0.0.1:<port> origin')
  }
}

function validateIntegerSite(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new TypeError('Integer runtime site scope is required')
  }
  const keys = Object.keys(value).sort()
  if (keys.join('\0') !== ['launch_id', 'root', 'site_id'].join('\0')) {
    throw new TypeError('Integer runtime site scope has unexpected fields')
  }
  validateWorkspaceTestRoot(value.root, 'Integer runtime site root')
  validateIntegerWireId(value.site_id)
  if (typeof value.launch_id !== 'string' || !/^[a-f0-9]{32}$/u.test(value.launch_id)) {
    throw new TypeError('Integer runtime launch_id must be 32 lowercase hexadecimal characters')
  }
  return Object.freeze({ root: value.root, site_id: value.site_id, launch_id: value.launch_id })
}

function validateIntegerWireId(value) {
  if (typeof value === 'number') {
    if (!Number.isSafeInteger(value) || value < 1) {
      throw new TypeError('Integer runtime site_id must be a safe positive integer or exact decimal string')
    }
    return
  }
  if (
    typeof value !== 'string'
    || !/^[1-9][0-9]*$/u.test(value)
    || value.length > 19
  ) {
    throw new TypeError('Integer runtime site_id must be a safe positive integer or exact decimal string')
  }
  const parsed = BigInt(value)
  if (parsed <= INTEGER_RUNTIME_JSON_SAFE_ID || parsed > INTEGER_RUNTIME_SQLITE_MAX_ID) {
    throw new TypeError('Integer runtime site_id string must be above JS safe max and within SQLite int64')
  }
}

function validateWorkspaceTestRoot(value, label) {
  if (typeof value !== 'string' || !value || value.length > INTEGER_RUNTIME_MAX_ROOT_LENGTH || value.includes('\0')) {
    throw new TypeError(`${label} must be an absolute isolated Workspace test root`)
  }
  const normalized = value.replaceAll('/', '\\').replace(/\\+$/u, '')
  if (
    normalized.startsWith('\\\\')
    || !/^[a-z]:\\/iu.test(normalized)
    || normalized.slice(3).split('\\').some((segment) => !segment || segment === '.' || segment === '..' || segment.includes(':'))
  ) {
    throw new TypeError(`${label} must be a canonical local Windows TEST path without UNC, device, dotdot, or ADS syntax`)
  }
  const target = resolve(value)
  const trustedRuns = resolve(INTEGER_RUNTIME_WORKSPACE_TEST_RUNS_ROOT)
  const leaf = target.split(sep).at(-1)
  if (!isPathWithin(target, trustedRuns) || /^\d+$/u.test(leaf)) {
    throw new TypeError(`${label} must be an existing descendant of the Workspace TEST _runs root`)
  }
  return target
}

function assertExistingDirectory(value, label) {
  const target = validateWorkspaceTestRoot(value, label)
  const authority = inspectExistingDirectory(INTEGER_RUNTIME_WORKSPACE_TEST_RUNS_ROOT, 'Workspace TEST _runs root')
  const candidate = inspectExistingDirectory(target, label)
  if (!sameCanonicalPath(candidate.path, target) || !isPathWithin(candidate.path, authority.path)) {
    throw new Error(`${label} must resolve to its canonical Workspace TEST location`)
  }
  return candidate
}

function authorizeIntegerRuntimeRoots(siteRoot, loggerRoot) {
  const site = assertExistingDirectory(siteRoot, 'Integer runtime site root')
  const logger = assertExistingDirectory(loggerRoot, 'Integer runtime logger root')
  if (sameCanonicalPath(site.path, logger.path) || sameIdentity(site.identity, logger.identity)) {
    throw new Error('Integer runtime site and logger roots must have separate filesystem identities')
  }
  if (isPathWithin(site.path, logger.path) || isPathWithin(logger.path, site.path)) {
    throw new Error('Integer runtime site and logger roots must not be nested')
  }
  return { site, logger }
}

function inspectExistingDirectory(value, label) {
  // shortcut: Node cannot prove arbitrary Windows reparse tags or TOCTOU; require native lstat/realpath evidence and keep that residual explicit.
  let finalInfo
  for (const component of pathComponents(value)) {
    let info
    try {
      info = lstatSync(component, { bigint: true })
    } catch {
      throw new Error(`${label} must already exist and be inspectable`)
    }
    if (
      typeof info.isDirectory !== 'function'
      || typeof info.isSymbolicLink !== 'function'
      || typeof info.dev !== 'bigint'
      || typeof info.ino !== 'bigint'
    ) {
      throw new Error(`${label} lacks the required native filesystem identity proof`)
    }
    if (info.isSymbolicLink()) {
      throw new Error(`${label} must not contain a symlink, junction, or reparse-point link`)
    }
    if (!info.isDirectory()) {
      throw new Error(`${label} path components must be directories`)
    }
    finalInfo = info
  }
  if (typeof realpathSync.native !== 'function') {
    throw new Error(`${label} requires native realpath support`)
  }
  let realPath
  try {
    realPath = realpathSync.native(value)
  } catch {
    throw new Error(`${label} must have a readable native realpath`)
  }
  if (!sameCanonicalPath(realPath, value)) {
    throw new Error(`${label} must use the native canonical path spelling`)
  }
  return {
    path: realPath,
    identity: { dev: finalInfo.dev, ino: finalInfo.ino },
  }
}

function pathComponents(value) {
  const target = resolve(value)
  const root = parse(target).root
  const components = [root]
  let cursor = root
  for (const segment of target.slice(root.length).split(sep).filter(Boolean)) {
    cursor = resolve(cursor, segment)
    components.push(cursor)
  }
  return components
}

function samePath(left, right) {
  return left.replaceAll('\\', '/').replace(/\/+$/u, '').toLowerCase()
    === right.replaceAll('\\', '/').replace(/\/+$/u, '').toLowerCase()
}

function sameCanonicalPath(left, right) {
  return resolve(left).replace(/[\\/]+$/u, '') === resolve(right).replace(/[\\/]+$/u, '')
}

function sameIdentity(left, right) {
  return left.dev === right.dev && left.ino === right.ino
}

function isInheritedRuntimeSelector(key) {
  return /^NETCONSOLE_/iu.test(key)
    || /^(?:APPDATA|LOCALAPPDATA|USERPROFILE|HOMEDRIVE|HOMEPATH|TEMP|TMP|TMPDIR|LOG_DIR|LOG_ROOT|PROJECT_ROOT|REPOSITORY_ROOT|PROFILE_ROOT|PORTABLE_ROOT|PORTABLE_MODE|PYTHONHOME|PYTHONPATH|PYTHONUSERBASE|VIRTUAL_ENV|NODE_OPTIONS|NODE_PATH)$/iu.test(key)
}

function readHeader(response, name) {
  if (response?.headers && typeof response.headers.get === 'function') {
    return response.headers.get(name)
  }
  const value = response?.headers?.[name] ?? response?.headers?.[name.toLowerCase()]
  return typeof value === 'string' ? value.trim().toLowerCase() : undefined
}

function validateTimeout(timeoutMs) {
  if (!Number.isInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > INTEGER_RUNTIME_MAX_TIMEOUT_MS) {
    throw new TypeError(`Integer runtime timeout must be an integer between 1 and ${INTEGER_RUNTIME_MAX_TIMEOUT_MS}ms`)
  }
}

function validateSignal(signal) {
  if (
    signal !== undefined
    && (
      typeof signal !== 'object'
      || typeof signal.aborted !== 'boolean'
      || typeof signal.addEventListener !== 'function'
      || typeof signal.removeEventListener !== 'function'
    )
  ) {
    throw new TypeError('Integer runtime signal must be an AbortSignal')
  }
}

function isValidPort(value) {
  return Number.isInteger(value) && value > 0 && value <= 65_535
}

function isChildAlive(child) {
  return child?.exitCode === null
}

function attachChildTransport(child) {
  if (!child?.stdin || !child?.stdout || !child?.stderr) {
    throw new TypeError('Integer runtime child must expose piped stdin, stdout and stderr')
  }
  const listening = deferred()
  const shutdownComplete = deferred()
  const exited = deferred()
  let pending = ''
  const onStdout = (chunk) => {
    pending += chunk.toString('utf8')
    if (pending.length > INTEGER_RUNTIME_MAX_JSON_LINE_LENGTH * 2) pending = pending.slice(-INTEGER_RUNTIME_MAX_JSON_LINE_LENGTH)
    const lines = pending.split(/\r?\n/u)
    pending = lines.pop() ?? ''
    for (const line of lines) {
      if (line.length > INTEGER_RUNTIME_MAX_JSON_LINE_LENGTH) continue
      let payload
      try {
        payload = JSON.parse(line)
      } catch {
        continue
      }
      if (payload?.event === 'netconsole.electron_backend.listening') {
        if (typeof payload.host === 'string' && isValidPort(payload.port)) listening.resolve(payload)
        else listening.reject(new Error('Integer runtime listener event is invalid'))
      } else if (payload?.event === 'netconsole.electron_backend.shutdown_complete') {
        shutdownComplete.resolve()
      }
    }
  }
  child.stdout.on('data', onStdout)
  child.stderr.on('data', () => {})
  child.stdin.on('error', () => {})
  child.once('error', (error) => {
    listening.reject(new Error('Integer runtime child failed to start'))
    shutdownComplete.reject(new Error('Integer runtime child failed during shutdown'))
    exited.reject(error)
  })
  child.once('exit', (code, signal) => {
    exited.resolve({ code, signal })
    if (!listening.settled) listening.reject(new Error('Integer runtime child exited before listening'))
    if (!shutdownComplete.settled) shutdownComplete.reject(new Error('Integer runtime child exited before shutdown completion'))
  })
  return { listening: listening.promise, shutdownComplete: shutdownComplete.promise, exited: exited.promise, onStdout }
}

function sendControl(child, payload) {
  if (!isChildAlive(child) || !child.stdin.writable) throw new Error('Integer runtime control pipe is unavailable')
  child.stdin.write(`${JSON.stringify(payload)}\n`, 'utf8')
}

async function terminateChild(child, transport) {
  if (!isChildAlive(child)) return
  try {
    child.stdin.destroy()
  } catch {
    // The pipe can already be closed during startup failure.
  }
  try {
    child.kill()
  } catch {
    // The owned process may have exited between the alive check and kill.
  }
  await Promise.race([transport.exited.catch(() => undefined), new Promise((resolve) => setTimeout(resolve, 2_000))])
  if (isChildAlive(child)) {
    try { child.kill('SIGKILL') } catch { /* best-effort owned-child cleanup */ }
  }
}

function waitWithTimeout(promise, timeoutMs, stage) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`Integer runtime ${stage} exceeded ${timeoutMs}ms`)), timeoutMs)
    promise.then(
      (value) => { clearTimeout(timer); resolve(value) },
      (error) => { clearTimeout(timer); reject(error) },
    )
  })
}

function createOperationSignal(parentSignal, timeoutMs) {
  const controller = new AbortController()
  const timeout = setTimeout(() => {
    const error = new Error(`Integer runtime operation exceeded ${timeoutMs}ms`)
    error.code = 'INTEGER_RUNTIME_TIMEOUT'
    controller.abort(error)
  }, timeoutMs)
  const abortFromParent = () => controller.abort(parentSignal.reason)

  if (parentSignal?.aborted) abortFromParent()
  else parentSignal?.addEventListener('abort', abortFromParent, { once: true })

  return {
    signal: controller.signal,
    dispose() {
      clearTimeout(timeout)
      parentSignal?.removeEventListener('abort', abortFromParent)
    },
  }
}

function awaitWithAbort(operation, signal) {
  return new Promise((resolve, reject) => {
    const finish = (callback, value) => {
      signal.removeEventListener('abort', onAbort)
      callback(value)
    }
    const onAbort = () => finish(reject, signal.reason ?? new Error('Integer runtime operation aborted'))

    if (signal.aborted) {
      onAbort()
      return
    }
    signal.addEventListener('abort', onAbort, { once: true })
    Promise.resolve()
      .then(operation)
      .then((value) => finish(resolve, value), (error) => finish(reject, error))
  })
}

function deferred() {
  let resolvePromise
  let rejectPromise
  const state = { settled: false }
  const promise = new Promise((resolve, reject) => {
    resolvePromise = (value) => { state.settled = true; resolve(value) }
    rejectPromise = (error) => { state.settled = true; reject(error) }
  })
  // A child can fail before its next lifecycle event has a waiter (e.g. shutdown during startup).
  // Observe the rejection immediately, but expose the original promise to preserve awaited failures.
  void promise.catch(() => undefined)
  return {
    promise,
    resolve: resolvePromise,
    reject: rejectPromise,
    get settled() { return state.settled },
  }
}

function isPathWithin(candidate, parent) {
  const child = relative(parent, candidate)
  return child !== '' && child !== '..' && !child.startsWith(`..${sep}`) && !child.startsWith(`${sep}`)
}
