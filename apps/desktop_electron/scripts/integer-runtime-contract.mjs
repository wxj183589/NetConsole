import { spawn as spawnChild } from 'node:child_process'
import { statSync } from 'node:fs'

const INTEGER_RUNTIME_MODEL = 'netconsole-v2-integer'
const INTEGER_RUNTIME_SCHEMA_VERSION = 1
const INTEGER_RUNTIME_PYTHON_MODULE = 'netconsole.backend.electron_runtime'
const INTEGER_RUNTIME_LAUNCH_ARGUMENT = '--v2-integer-runtime'
const INTEGER_RUNTIME_READY_PATH = '/api/v2/integer/ready'
const INTEGER_RUNTIME_HEALTH_PATH = '/api/v2/integer/health'
const INTEGER_RUNTIME_STATIC_SNAPSHOT_PATH = '/api/v2/integer/static-snapshot'
const INTEGER_RUNTIME_DEFAULT_TIMEOUT_MS = 5_000
const INTEGER_RUNTIME_MAX_TIMEOUT_MS = 30_000
const INTEGER_RUNTIME_MAX_SESSION_TOKEN_LENGTH = 256
const INTEGER_RUNTIME_MAX_ROOT_LENGTH = 3_000
const INTEGER_RUNTIME_MAX_JSON_LINE_LENGTH = 8_192
const INTEGER_RUNTIME_JSON_SAFE_ID = BigInt(Number.MAX_SAFE_INTEGER)
const INTEGER_RUNTIME_SQLITE_MAX_ID = (1n << 63n) - 1n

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

export function buildIntegerRuntimeLauncherArguments({ port = 0 } = {}) {
  if (port !== 0) throw new TypeError('Integer runtime requires an ephemeral port 0')
  return [
    '-m',
    INTEGER_RUNTIME_PYTHON_MODULE,
    '--dev-mode',
    INTEGER_RUNTIME_LAUNCH_ARGUMENT,
    '--host',
    '127.0.0.1',
    '--port',
    '0',
  ]
}

export function buildIntegerRuntimeHandshake({ sessionToken, integerSite } = {}) {
  validateSessionToken(sessionToken)
  const scope = validateIntegerSite(integerSite)
  return Object.freeze({ session_token: sessionToken, integer_site: scope })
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

export async function launchIntegerRuntime({
  pythonExecutable = process.env.NETCONSOLE_PYTHON || 'python',
  sessionToken,
  integerSite,
  loggerRoot,
  cwd,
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
  assertExistingDirectory(scope.root, 'Integer runtime site root')
  const environment = buildIntegerRuntimeEnvironment({
    integerSiteRoot: scope.root,
    loggerRoot,
  })
  if (typeof spawnImpl !== 'function') throw new TypeError('Integer runtime spawn implementation is required')

  const child = spawnImpl(
    pythonExecutable,
    buildIntegerRuntimeLauncherArguments(),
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
    child.stdin.write(`${JSON.stringify(buildIntegerRuntimeHandshake({ sessionToken, integerSite: scope }))}\n`, 'utf8')
    const listening = await waitWithTimeout(transport.listening, timeoutMs, 'listening')
    if (listening.host !== '127.0.0.1' || !isValidPort(listening.port)) {
      throw new Error('Integer runtime listener must be owned on 127.0.0.1 with an exact port')
    }
    if (!isChildAlive(child)) throw new Error('Integer runtime child exited before authentication')
    const baseUrl = `http://127.0.0.1:${listening.port}`
    await checkIntegerRuntime({
      baseUrl,
      sessionToken,
      integerSite: scope,
      fetchImpl,
      timeoutMs,
    })
    if (!isChildAlive(child)) throw new Error('Integer runtime child exited after authentication')

    const runtime = {
      baseUrl,
      port: listening.port,
      stop: () => stopIntegerRuntime({ child, transport }),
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

async function requestJson(fetchImpl, url, sessionToken, signal) {
  let response
  try {
    response = await awaitWithAbort(
      () => fetchImpl(url, {
        cache: 'no-store',
        redirect: 'error',
        headers: { 'x-netconsole-session': sessionToken },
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
  if (response?.status !== 200 || !response?.ok) {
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
  const normalized = value.replaceAll('\\', '/').replace(/\/+$/u, '')
  const segments = normalized.split('/').filter(Boolean)
  const workspace = segments.findIndex((segment) => segment.toLowerCase() === 'netconsole-workspace')
  const testData = segments.findIndex((segment, index) => index > workspace && segment.toLowerCase() === 'test-data')
  const netconsole = testData >= 0 && segments[testData + 1]?.toLowerCase() === 'netconsole'
  const runs = netconsole && segments[testData + 2]?.toLowerCase() === '_runs'
  const absolute = normalized.startsWith('/') || /^[a-z]:\//iu.test(normalized)
  const leaf = segments.at(-1)
  if (!absolute || workspace < 0 || testData !== workspace + 1 || !runs || segments.length <= testData + 3 || /^\d+$/u.test(leaf)) {
    throw new TypeError(`${label} must be an absolute isolated Workspace test-data/NetConsole/_runs root without a site number suffix`)
  }
}

function assertExistingDirectory(value, label) {
  validateWorkspaceTestRoot(value, label)
  try {
    if (!statSync(value).isDirectory()) throw new Error()
  } catch {
    throw new Error(`${label} must already exist as a directory`)
  }
}

function samePath(left, right) {
  return left.replaceAll('\\', '/').replace(/\/+$/u, '').toLowerCase()
    === right.replaceAll('\\', '/').replace(/\/+$/u, '').toLowerCase()
}

function isInheritedRuntimeSelector(key) {
  return key === 'NETCONSOLE_SESSION_TOKEN'
    || key === 'NETCONSOLE_RUNTIME_SESSION'
    || /^NETCONSOLE_(?:.*(?:DATA_ROOT|DEV_REAL_DATA|PRODUCTION|DEFAULT|PROFILE|REPOSITORY|SITE_UUID|STORAGE_MODE|ACTIVE_SITE|RENDERER_ORIGIN).*|RUNTIME_MODE|ALLOW_PRODUCTION_WRITE|COLLECTION_MODE)$/u.test(key)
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
  return {
    promise,
    resolve: resolvePromise,
    reject: rejectPromise,
    get settled() { return state.settled },
  }
}
