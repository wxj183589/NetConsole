const INTEGER_RUNTIME_MODEL = 'netconsole-v2-integer'
const INTEGER_RUNTIME_SCHEMA_VERSION = 1
const INTEGER_RUNTIME_LAUNCH_ARGUMENT = '--v2-integer-runtime'
const INTEGER_RUNTIME_READY_PATH = '/api/v2/integer/ready'
const INTEGER_RUNTIME_HEALTH_PATH = '/api/v2/integer/health'
const INTEGER_RUNTIME_DEFAULT_TIMEOUT_MS = 5_000
const INTEGER_RUNTIME_MAX_TIMEOUT_MS = 30_000
const INTEGER_RUNTIME_MAX_PROOF_LENGTH = 512

export {
  INTEGER_RUNTIME_DEFAULT_TIMEOUT_MS,
  INTEGER_RUNTIME_HEALTH_PATH,
  INTEGER_RUNTIME_LAUNCH_ARGUMENT,
  INTEGER_RUNTIME_MAX_TIMEOUT_MS,
  INTEGER_RUNTIME_MODEL,
  INTEGER_RUNTIME_READY_PATH,
  INTEGER_RUNTIME_SCHEMA_VERSION,
}

export function buildIntegerRuntimeLauncherArguments({ port = 0 } = {}) {
  if (!Number.isInteger(port) || port < 0 || port > 65_535) {
    throw new TypeError('Integer runtime port must be an integer between 0 and 65535')
  }
  // This is a future-producer argument contract; the official Python backend does not consume it.
  return [INTEGER_RUNTIME_LAUNCH_ARGUMENT, '--host', '127.0.0.1', '--port', String(port)]
}

export async function checkIntegerRuntime({
  baseUrl,
  runtimeChallenge,
  runtimeSession,
  fetchImpl = fetch,
  signal,
  timeoutMs = INTEGER_RUNTIME_DEFAULT_TIMEOUT_MS,
} = {}) {
  const origin = validateLoopbackBaseUrl(baseUrl)
  const proof = validateRuntimeProof(runtimeChallenge, runtimeSession)
  validateTimeout(timeoutMs)
  if (typeof fetchImpl !== 'function') throw new TypeError('Integer runtime fetch implementation is required')
  validateSignal(signal)

  const operation = createOperationSignal(signal, timeoutMs)
  try {
    const ready = await requestJson(fetchImpl, new URL(INTEGER_RUNTIME_READY_PATH, origin), operation.signal)
    assertReadyResponse(ready, proof)
    const health = await requestJson(fetchImpl, new URL(INTEGER_RUNTIME_HEALTH_PATH, origin), operation.signal)
    assertHealthResponse(health, proof)
    return Object.freeze({
      model: INTEGER_RUNTIME_MODEL,
      schemaVersion: INTEGER_RUNTIME_SCHEMA_VERSION,
      status: 'ready',
    })
  } finally {
    operation.dispose()
  }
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

async function requestJson(fetchImpl, url, signal) {
  let response
  try {
    response = await awaitWithAbort(
      () => fetchImpl(url, { cache: 'no-store', redirect: 'error', signal }),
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
  if (!response?.ok) throw new Error(`Integer runtime request failed: ${url.pathname}`)
  try {
    return await awaitWithAbort(() => response.json(), signal)
  } catch (error) {
    if (error?.code === 'INTEGER_RUNTIME_TIMEOUT') throw error
    throw new Error(`Integer runtime response is not JSON: ${url.pathname}`)
  }
}

function assertReadyResponse(value, proof) {
  if (!isContractPayload(value) || value.status !== 'ready') {
    throw new Error('Integer runtime is not ready')
  }
  assertRuntimeProof(value, proof, 'ready')
}

function assertHealthResponse(value, proof) {
  if (!isContractPayload(value) || value.status !== 'ok') {
    throw new Error('Integer runtime health check failed')
  }
  assertRuntimeProof(value, proof, 'health')
}

function isContractPayload(value) {
  return Boolean(
    value
      && typeof value === 'object'
      && !Array.isArray(value)
      && value.model === INTEGER_RUNTIME_MODEL
      && value.schema_version === INTEGER_RUNTIME_SCHEMA_VERSION,
  )
}

function validateRuntimeProof(runtimeChallenge, runtimeSession) {
  validateProofValue('runtime challenge', runtimeChallenge)
  validateProofValue('runtime session', runtimeSession)
  return Object.freeze({ runtimeChallenge, runtimeSession })
}

function validateProofValue(label, value) {
  if (
    typeof value !== 'string'
    || value.length === 0
    || value.length > INTEGER_RUNTIME_MAX_PROOF_LENGTH
    || /[\u0000-\u001f\u007f]/u.test(value)
  ) {
    throw new TypeError(`Integer runtime ${label} is required and must be a bounded string`)
  }
}

function assertRuntimeProof(value, proof, stage) {
  if (value.runtime_challenge !== proof.runtimeChallenge || value.runtime_session !== proof.runtimeSession) {
    throw new Error(`Integer runtime ${stage} pairing proof is missing or mismatched`)
  }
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
