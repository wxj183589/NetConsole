import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  buildIntegerRuntimeLauncherArguments,
  checkIntegerRuntime,
  INTEGER_RUNTIME_HEALTH_PATH,
  INTEGER_RUNTIME_LAUNCH_ARGUMENT,
  INTEGER_RUNTIME_MODEL,
  INTEGER_RUNTIME_READY_PATH,
  INTEGER_RUNTIME_SCHEMA_VERSION,
} from './integer-runtime-contract.mjs'

const baseUrl = 'http://127.0.0.1:43127'

function response(payload, ok = true) {
  return { ok, json: async () => payload }
}

function validPayload(status) {
  return { model: INTEGER_RUNTIME_MODEL, schema_version: INTEGER_RUNTIME_SCHEMA_VERSION, status }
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

test('accepts only ready then healthy responses from the expected model', async () => {
  const paths = []
  const result = await checkIntegerRuntime({
    baseUrl,
    fetchImpl: async (url) => {
      paths.push(url.pathname)
      return response(validPayload(url.pathname === INTEGER_RUNTIME_READY_PATH ? 'ready' : 'ok'))
    },
  })

  assert.deepEqual(paths, [INTEGER_RUNTIME_READY_PATH, INTEGER_RUNTIME_HEALTH_PATH])
  assert.deepEqual(result, {
    model: INTEGER_RUNTIME_MODEL,
    schemaVersion: INTEGER_RUNTIME_SCHEMA_VERSION,
    status: 'ready',
  })
})

test('rejects a not-ready response without probing health', async () => {
  const paths = []
  await assert.rejects(
    checkIntegerRuntime({
      baseUrl,
      fetchImpl: async (url) => {
        paths.push(url.pathname)
        return response(validPayload('starting'))
      },
    }),
    /not ready/,
  )
  assert.deepEqual(paths, [INTEGER_RUNTIME_READY_PATH])
})

test('rejects a wrong model on ready or health without reporting success', async () => {
  await assert.rejects(
    checkIntegerRuntime({
      baseUrl,
      fetchImpl: async (url) => response({
        model: url.pathname === INTEGER_RUNTIME_READY_PATH ? 'netconsole-legacy' : INTEGER_RUNTIME_MODEL,
        schema_version: INTEGER_RUNTIME_SCHEMA_VERSION,
        status: url.pathname === INTEGER_RUNTIME_READY_PATH ? 'ready' : 'ok',
      }),
    }),
    /not ready/,
  )

  await assert.rejects(
    checkIntegerRuntime({
      baseUrl,
      fetchImpl: async (url) => response({
        model: url.pathname === INTEGER_RUNTIME_READY_PATH ? INTEGER_RUNTIME_MODEL : 'netconsole-legacy',
        schema_version: INTEGER_RUNTIME_SCHEMA_VERSION,
        status: url.pathname === INTEGER_RUNTIME_READY_PATH ? 'ready' : 'ok',
      }),
    }),
    /health check failed/,
  )
})

test('rejects invalid loopback origins and transport failures', async () => {
  await assert.rejects(
    checkIntegerRuntime({ baseUrl: 'http://localhost:43127', fetchImpl: async () => response(validPayload('ready')) }),
    /127\.0\.0\.1/,
  )
  await assert.rejects(
    checkIntegerRuntime({ baseUrl, fetchImpl: async () => { throw new Error('connection refused') } }),
    /request failed/,
  )
})
