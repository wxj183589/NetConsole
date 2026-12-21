import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  buildIntegerRuntimeLauncherArguments,
  checkIntegerRuntime,
  INTEGER_RUNTIME_DEFAULT_TIMEOUT_MS,
  INTEGER_RUNTIME_HEALTH_PATH,
  INTEGER_RUNTIME_LAUNCH_ARGUMENT,
  INTEGER_RUNTIME_MAX_TIMEOUT_MS,
  INTEGER_RUNTIME_MODEL,
  INTEGER_RUNTIME_READY_PATH,
  INTEGER_RUNTIME_SCHEMA_VERSION,
} from './integer-runtime-contract.mjs'

const baseUrl = 'http://127.0.0.1:43127'
const runtimeChallenge = 'synthetic-challenge-43127'
const runtimeSession = 'synthetic-session-1'

function response(payload, { ok = true, ...metadata } = {}) {
  return { ok, ...metadata, json: async () => payload }
}

function validPayload(status, overrides = {}) {
  return {
    model: INTEGER_RUNTIME_MODEL,
    schema_version: INTEGER_RUNTIME_SCHEMA_VERSION,
    runtime_challenge: runtimeChallenge,
    runtime_session: runtimeSession,
    status,
    ...overrides,
  }
}

function checkOptions(fetchImpl, overrides = {}) {
  return {
    baseUrl,
    runtimeChallenge,
    runtimeSession,
    fetchImpl,
    ...overrides,
  }
}

test('builds an additive Windows integer runtime argument contract', () => {
  assert.deepEqual(buildIntegerRuntimeLauncherArguments({ port: 43127 }), [
    INTEGER_RUNTIME_LAUNCH_ARGUMENT,
    '--host',
    '127.0.0.1',
    '--port',
    '43127',
  ])
  assert.deepEqual(buildIntegerRuntimeLauncherArguments(), [
    INTEGER_RUNTIME_LAUNCH_ARGUMENT,
    '--host',
    '127.0.0.1',
    '--port',
    '0',
  ])
})

test('accepts a synthetic future-producer response only with exact owner pairing proof', async () => {
  const requests = []
  const result = await checkIntegerRuntime(checkOptions(async (url, options) => {
      requests.push({ url, options })
      return response(validPayload(url.pathname === INTEGER_RUNTIME_READY_PATH ? 'ready' : 'ok'))
    }))

  assert.deepEqual(requests.map(({ url }) => url.pathname), [INTEGER_RUNTIME_READY_PATH, INTEGER_RUNTIME_HEALTH_PATH])
  assert.ok(requests.every(({ options }) => options.redirect === 'error'))
  assert.strictEqual(requests[0].options.signal, requests[1].options.signal)
  assert.deepEqual(result, {
    model: INTEGER_RUNTIME_MODEL,
    schemaVersion: INTEGER_RUNTIME_SCHEMA_VERSION,
    status: 'ready',
  })
})

test('rejects missing or mismatched ready and health pairing proof', async () => {
  await assert.rejects(
    checkIntegerRuntime(checkOptions(async () => response(validPayload('ready', { runtime_session: undefined })))),
    /pairing proof is missing or mismatched/,
  )

  await assert.rejects(
    checkIntegerRuntime(checkOptions(async () => response(validPayload('ready', { runtime_challenge: 'other' })))),
    /pairing proof is missing or mismatched/,
  )

  await assert.rejects(
    checkIntegerRuntime(checkOptions(async (url) => response(validPayload(
      url.pathname === INTEGER_RUNTIME_READY_PATH ? 'ready' : 'ok',
      url.pathname === INTEGER_RUNTIME_HEALTH_PATH ? { runtime_session: 'other' } : {},
    )))),
    /health pairing proof is missing or mismatched/,
  )

  let requests = 0
  await assert.rejects(
    checkIntegerRuntime({
      baseUrl,
      fetchImpl: async () => {
        requests += 1
        return response(validPayload('ready'))
      },
    }),
    /runtime challenge is required/,
  )
  assert.equal(requests, 0)
})

test('rejects redirects before accepting a producer response', async () => {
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
})

test('bounds the whole ready and health operation', async () => {
  let observedSignal
  await assert.rejects(
    checkIntegerRuntime(checkOptions((_url, options) => {
      observedSignal = options.signal
      return new Promise(() => {})
    }, { timeoutMs: 10 })),
    /exceeded 10ms/,
  )
  assert.equal(observedSignal.aborted, true)

  await assert.rejects(
    checkIntegerRuntime(checkOptions(async () => response(validPayload('ready')), { timeoutMs: 0 })),
    /between 1 and/,
  )
  assert.ok(INTEGER_RUNTIME_DEFAULT_TIMEOUT_MS < INTEGER_RUNTIME_MAX_TIMEOUT_MS)
})

test('rejects a not-ready response without probing health', async () => {
  const paths = []
  await assert.rejects(
    checkIntegerRuntime(checkOptions(async (url) => {
      paths.push(url.pathname)
      return response(validPayload('starting'))
    })),
    /not ready/,
  )
  assert.deepEqual(paths, [INTEGER_RUNTIME_READY_PATH])
})

test('rejects a wrong model on ready or health without reporting success', async () => {
  await assert.rejects(
    checkIntegerRuntime(checkOptions(async (url) => response({
        model: url.pathname === INTEGER_RUNTIME_READY_PATH ? 'netconsole-legacy' : INTEGER_RUNTIME_MODEL,
        schema_version: INTEGER_RUNTIME_SCHEMA_VERSION,
        runtime_challenge: runtimeChallenge,
        runtime_session: runtimeSession,
        status: url.pathname === INTEGER_RUNTIME_READY_PATH ? 'ready' : 'ok',
      }))),
    /not ready/,
  )

  await assert.rejects(
    checkIntegerRuntime(checkOptions(async (url) => response({
        model: url.pathname === INTEGER_RUNTIME_READY_PATH ? INTEGER_RUNTIME_MODEL : 'netconsole-legacy',
        schema_version: INTEGER_RUNTIME_SCHEMA_VERSION,
        runtime_challenge: runtimeChallenge,
        runtime_session: runtimeSession,
        status: url.pathname === INTEGER_RUNTIME_READY_PATH ? 'ready' : 'ok',
      }))),
    /health check failed/,
  )
})

test('rejects invalid loopback origins and transport failures', async () => {
  await assert.rejects(
    checkIntegerRuntime({
      baseUrl: 'http://localhost:43127',
      runtimeChallenge,
      runtimeSession,
      fetchImpl: async () => response(validPayload('ready')),
    }),
    /127\.0\.0\.1/,
  )
  await assert.rejects(
    checkIntegerRuntime(checkOptions(async () => { throw new Error('connection refused') })),
    /request failed/,
  )
})
