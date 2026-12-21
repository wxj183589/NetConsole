const INTEGER_RUNTIME_MODEL = 'netconsole-v2-integer'
const INTEGER_RUNTIME_SCHEMA_VERSION = 1
const INTEGER_RUNTIME_LAUNCH_ARGUMENT = '--v2-integer-runtime'
const INTEGER_RUNTIME_READY_PATH = '/api/v2/integer/ready'
const INTEGER_RUNTIME_HEALTH_PATH = '/api/v2/integer/health'

export {
  INTEGER_RUNTIME_HEALTH_PATH,
  INTEGER_RUNTIME_LAUNCH_ARGUMENT,
  INTEGER_RUNTIME_MODEL,
  INTEGER_RUNTIME_READY_PATH,
  INTEGER_RUNTIME_SCHEMA_VERSION,
}

export function buildIntegerRuntimeLauncherArguments({ port = 0 } = {}) {
  if (!Number.isInteger(port) || port < 0 || port > 65_535) {
    throw new TypeError('Integer runtime port must be an integer between 0 and 65535')
  }
  return [INTEGER_RUNTIME_LAUNCH_ARGUMENT, '--host', '127.0.0.1', '--port', String(port)]
}

export async function checkIntegerRuntime({ baseUrl, fetchImpl = fetch, signal } = {}) {
  const origin = validateLoopbackBaseUrl(baseUrl)
  const ready = await requestJson(fetchImpl, new URL(INTEGER_RUNTIME_READY_PATH, origin), signal)
  assertReadyResponse(ready)
  const health = await requestJson(fetchImpl, new URL(INTEGER_RUNTIME_HEALTH_PATH, origin), signal)
  assertHealthResponse(health)
  return Object.freeze({
    model: INTEGER_RUNTIME_MODEL,
    schemaVersion: INTEGER_RUNTIME_SCHEMA_VERSION,
    status: 'ready',
  })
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
    response = await fetchImpl(url, { cache: 'no-store', signal })
  } catch {
    throw new Error(`Integer runtime request failed: ${url.pathname}`)
  }
  if (!response?.ok) throw new Error(`Integer runtime request failed: ${url.pathname}`)
  try {
    return await response.json()
  } catch {
    throw new Error(`Integer runtime response is not JSON: ${url.pathname}`)
  }
}

function assertReadyResponse(value) {
  if (!isContractPayload(value) || value.status !== 'ready') {
    throw new Error('Integer runtime is not ready')
  }
}

function assertHealthResponse(value) {
  if (!isContractPayload(value) || value.status !== 'ok') {
    throw new Error('Integer runtime health check failed')
  }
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
