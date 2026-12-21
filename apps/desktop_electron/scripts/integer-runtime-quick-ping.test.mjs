import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { isAbsolute, join } from 'node:path'
import { setTimeout } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import { randomBytes } from 'node:crypto'

import { cleanupIsolatedRuntime, createIsolatedRuntime } from './dev-runtime.mjs'
import { launchIntegerRuntime } from './integer-runtime-contract.mjs'
import { parseIntegerRuntimeArguments } from './integer-runtime-window.mjs'

const args = [
  '--v2-integer-runtime',
  '--integer-site-root', 'not opened by parser',
  '--integer-site-id', '1',
  '--integer-launch-id', 'a'.repeat(32),
  '--integer-logger-root', 'not opened by parser',
]
const task = [
  '--integer-quick-ping-task-id', '1',
  '--integer-quick-ping-session-id', '2',
  '--integer-quick-ping-source-id', '3',
  '--integer-quick-ping-generation-id', '4',
  '--integer-quick-ping-device-id', '9223372036854775807',
  '--integer-quick-ping-address-id', '7',
  '--integer-quick-ping-role', 'PRIMARY',
]

test('actual entry parser requires explicit complete integer scope and forbids caller authority or address', () => {
  assert.equal(parseIntegerRuntimeArguments(args).quickPingScope, undefined)
  assert.deepEqual(parseIntegerRuntimeArguments([...args, ...task]).quickPingScope, {
    task_id: 1, session_id: 2, source_id: 3, generation_id: 4, device_id: '9223372036854775807', address_id: 7, role: 'PRIMARY',
  })
  assert.throws(() => parseIntegerRuntimeArguments([...args, ...task.slice(0, -2)]), /all explicit TEST/)
  assert.throws(() => parseIntegerRuntimeArguments([...args, ...task, '--start-capability', 'secret']), /does not accept/)
  assert.throws(() => parseIntegerRuntimeArguments([...args, ...task, '--ip', '127.0.0.1']), /does not accept/)
  assert.throws(() => parseIntegerRuntimeArguments([...args, ...task.slice(0, -1), 'UNKNOWN']), /PRIMARY or BACKUP/)
})

const initFixture = String.raw`
import json
from contextlib import closing
from pathlib import Path
import sys
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories.v2_integer_foundation import initialize_integer_site
site = initialize_integer_site(Path(sys.argv[1]), 1)
device_id = site.register_device("C13 synthetic loopback", kind="switch")
address_id = site.register_management_address(device_id, "PRIMARY", "127.0.0.1")
source_id = site.register_source("c13-loopback")
generation_id = site.enroll_source_generation(source_id)
site.bind_source_device(SourceDeviceKey(source_id, generation_id, 1), device_id)
with closing(site._open("tasks", writable=True)) as db, db:
    task_id = db.execute("INSERT INTO tasks(state) VALUES (?)",
                         ("HEARTBEAT_TEST_ADMITTED" if len(sys.argv) > 2 else "ADMITTED",)).lastrowid
    session_id = db.execute("INSERT INTO sessions(task_id,source_id,generation_id) VALUES (?,?,?)",
                            (task_id, source_id, generation_id)).lastrowid
print(json.dumps(dict(task_id=task_id, session_id=session_id, source_id=source_id,
                      generation_id=generation_id, device_id=device_id, address_id=address_id, role="PRIMARY")))
`

const nativePython = process.env.NETCONSOLE_C13_TEST_PYTHON
test('Windows common Electron launcher admits existing integer owner without auto-start then captures native loopback', {
  skip: process.platform !== 'win32' || !nativePython,
  timeout: 75_000,
}, async () => {
  assert.ok(isAbsolute(nativePython) && existsSync(nativePython))
  const fixture = createIsolatedRuntime(undefined, '', 'c13-node-quick-ping-fixture')
  const logger = createIsolatedRuntime(undefined, '', 'c13-node-quick-ping-logger')
  const cwd = fileURLToPath(new URL('../../../src', import.meta.url))
  let runtime
  let passed = false
  try {
    const quickPingScope = JSON.parse(execFileSync(nativePython, ['-c', initFixture, fixture.root], {
      cwd, encoding: 'utf8', windowsHide: true,
      env: {
        ...process.env, NETCONSOLE_RUNTIME_MODE: 'test', NETCONSOLE_STORAGE_MODE: 'isolated_test',
        NETCONSOLE_ALLOW_PRODUCTION_WRITE: '0', NETCONSOLE_COLLECTION_MODE: 'disabled',
      },
    }))
    runtime = await launchIntegerRuntime({
      pythonExecutable: nativePython, cwd, sessionToken: randomBytes(32).toString('base64url'),
      integerSite: { root: fixture.root, site_id: 1, launch_id: randomBytes(16).toString('hex') },
      loggerRoot: logger.root, quickPingScope, timeoutMs: 30_000,
    })
    const quickPing = runtime.quickPing
    assert.deepEqual(await quickPing.status(), { state: 'READY', samples: 0, sealed_receipts: 0, drain_unconfirmed: false })
    assert.equal(existsSync(join(fixture.root, '1', 'raw', 'quick_ping')), false)
    assert.equal((await quickPing.start()).state, 'RUNNING')
    await assert.rejects(quickPing.start(), /one-use/)
    let state
    const deadline = Date.now() + 15_000
    do {
      state = await quickPing.status()
      assert.ok(['RUNNING', 'COMPLETED'].includes(state.state))
      if (state.state === 'RUNNING') await setTimeout(30)
    } while (state.state === 'RUNNING' && Date.now() < deadline)
    assert.equal(state.state, 'COMPLETED')
    assert.equal(state.samples, 3)
    assert.equal((await quickPing.facts()).facts.length, 3)
    assert.equal((await quickPing.stop()).drain_unconfirmed, false)
    await runtime.stop()
    await assert.rejects(quickPing.status(), /owner is closing/)
    passed = true
  } finally {
    await runtime?.stop()
    if (passed) {
      cleanupIsolatedRuntime(fixture.root)
      cleanupIsolatedRuntime(logger.root)
    }
  }
})

test('Heartbeat accepts only its complete explicitly selected integer scope', () => {
  const flags = task.map((item) => item.replace('quick-ping', 'heartbeat'))
  const parsed = parseIntegerRuntimeArguments([...args, ...flags])
  assert.equal(parsed.quickPingScope, undefined)
  assert.equal(parsed.heartbeatScope.device_id, '9223372036854775807')
  assert.throws(() => parseIntegerRuntimeArguments([...args, ...flags.slice(0, -2)]), /all explicit TEST/)
})

const heartbeatPython = process.env.NETCONSOLE_H7_TEST_PYTHON
test('Windows common TEST launcher manually starts and closes actual pinned Heartbeat, without Quick Ping fallback', {
  skip: process.platform !== 'win32' || !heartbeatPython, timeout: 75_000,
}, async () => {
  assert.ok(isAbsolute(heartbeatPython) && existsSync(heartbeatPython))
  const fixture = createIsolatedRuntime(undefined, '', 'h7-node-heartbeat-fixture')
  const logger = createIsolatedRuntime(undefined, '', 'h7-node-heartbeat-logger')
  const cwd = fileURLToPath(new URL('../../../src', import.meta.url))
  let runtime
  let passed = false
  try {
    const heartbeatScope = JSON.parse(execFileSync(heartbeatPython, ['-c', initFixture, fixture.root, 'heartbeat'], {
      cwd, encoding: 'utf8', windowsHide: true,
      env: { ...process.env, NETCONSOLE_RUNTIME_MODE: 'test', NETCONSOLE_STORAGE_MODE: 'isolated_test',
        NETCONSOLE_ALLOW_PRODUCTION_WRITE: '0', NETCONSOLE_COLLECTION_MODE: 'disabled' },
    }))
    runtime = await launchIntegerRuntime({
      pythonExecutable: heartbeatPython, cwd, sessionToken: randomBytes(32).toString('base64url'),
      integerSite: { root: fixture.root, site_id: 1, launch_id: randomBytes(16).toString('hex') },
      loggerRoot: logger.root, heartbeatScope, timeoutMs: 30_000,
    })
    assert.equal(runtime.quickPing, undefined)
    assert.equal(runtime.syslog, undefined)
    const heartbeat = runtime.heartbeat
    assert.deepEqual(await heartbeat.status(), { state: 'READY', confirmed_facts: 0, sealed_receipts: 0, drain_unconfirmed: false })
    assert.equal(existsSync(join(fixture.root, '1', 'raw', 'heartbeat')), false)
    assert.equal((await heartbeat.start()).state, 'RUNNING')
    await assert.rejects(heartbeat.start(), /one-use/)
    let state
    const deadline = Date.now() + 15_000
    do {
      state = await heartbeat.status()
      assert.ok(['RUNNING', 'COMPLETED'].includes(state.state))
      if (state.state === 'RUNNING') await setTimeout(30)
    } while (state.state === 'RUNNING' && Date.now() < deadline)
    assert.equal(state.state, 'COMPLETED')
    assert.equal(state.confirmed_facts, 3)
    const { facts } = await heartbeat.facts()
    assert.deepEqual(facts.map((probe) => probe.probe_sequence).sort(), [0, 1, 2])
    assert.ok(facts.every((probe) => probe.outcome === 'REPLY' && /^[1-9][0-9]*$/u.test(probe.event_ns)))
    assert.equal((await heartbeat.stop()).drain_unconfirmed, false)
    await runtime.stop()
    await assert.rejects(heartbeat.status(), /owner is closing/)
    passed = true
  } finally {
    await runtime?.stop()
    if (passed) {
      cleanupIsolatedRuntime(fixture.root)
      cleanupIsolatedRuntime(logger.root)
    }
  }
})
