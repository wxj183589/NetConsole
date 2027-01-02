import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { createSocket } from 'node:dgram'
import { once } from 'node:events'
import { existsSync } from 'node:fs'
import { connect } from 'node:net'
import { isAbsolute, join } from 'node:path'
import { setTimeout } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'

import { cleanupIsolatedRuntime, createIsolatedRuntime } from './dev-runtime.mjs'
import { launchIntegerRuntime } from './integer-runtime-contract.mjs'
import { parseIntegerRuntimeArguments } from './integer-runtime-window.mjs'

const baseArgs = [
  '--v2-integer-runtime',
  '--integer-site-root', 'not opened by parser',
  '--integer-site-id', '1',
  '--integer-launch-id', 'a'.repeat(32),
  '--integer-logger-root', 'not opened by parser',
]
const syslogArgs = [
  '--integer-syslog-run-id', '19',
  '--integer-syslog-session-id', '20',
  '--integer-syslog-stream-id', '9223372036854775807',
]

test('Syslog TEST main parser admits only complete integer scope, never an endpoint or a capability', () => {
  assert.equal(parseIntegerRuntimeArguments(baseArgs).syslogScope, undefined)
  assert.deepEqual(parseIntegerRuntimeArguments([...baseArgs, ...syslogArgs]).syslogScope, {
    run_id: 19, session_id: 20, stream_id: '9223372036854775807',
  })
  assert.throws(() => parseIntegerRuntimeArguments([...baseArgs, ...syslogArgs.slice(0, -2)]), /all explicit TEST/)
  for (const key of ['--syslog-host', '--syslog-port', '--start-capability']) {
    assert.throws(() => parseIntegerRuntimeArguments([...baseArgs, ...syslogArgs, key, '123']), /does not accept/)
  }
})

const init = String.raw`
from pathlib import Path
import sys
from netconsole.repositories.v2_integer_foundation import initialize_integer_site
initialize_integer_site(Path(sys.argv[1]), 1)
`
const cold = String.raw`
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
import sys
folder = Path(sys.argv[1])
raw = (folder / "integer-syslog.raw").read_bytes()
expected = (b"<189>D15 synthetic UDP", b"<188>D15 synthetic TCP")
assert raw == b"".join(expected)
index = folder / "integer-syslog.sqlite3"
assert not any(index.with_name(index.name + suffix).exists() for suffix in ("-wal", "-shm", "-journal"))
with closing(sqlite3.connect(index.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
    db.execute("PRAGMA query_only=ON")
    assert db.execute("SELECT site_id,run_id,session_id,raw_stream_id FROM integer_syslog_segment").fetchall() == [(1, 19, 20, 21)]
    rows = db.execute(
        "SELECT r.sequence,r.offset,r.size,r.digest,r.transport,f.raw_sha256 "
        "FROM integer_syslog_receipt r JOIN integer_syslog_fact f USING(sequence) ORDER BY r.sequence"
    ).fetchall()
    assert len(rows) == 2
    offset = 0
    for i, (seq, start, size, digest, protocol, fact_digest) in enumerate(rows):
        body = expected[i]
        assert seq == i + 1 and start == offset and size == len(body)
        assert protocol == ("UDP", "TCP")[i]
        assert digest == fact_digest == sha256(raw[start:start+size]).hexdigest()
        offset += size
    assert offset == len(raw)
`

async function waitFacts(controller, count) {
  const deadline = Date.now() + 10_000
  do {
    const status = await controller.status()
    assert.equal(status.state, 'RUNNING')
    if (status.confirmed_facts === count) return
    await setTimeout(25)
  } while (Date.now() < deadline)
  assert.fail('genuine isolated dual-protocol Facts did not arrive')
}

const python = process.env.NETCONSOLE_D15_TEST_PYTHON
test('Windows common Electron launcher keeps Syslog idle until action, confirms same-port UDP/TCP and cold evidence', {
  skip: process.platform !== 'win32' || !python,
  timeout: 75_000,
}, async () => {
  assert.ok(isAbsolute(python) && existsSync(python))
  const site = createIsolatedRuntime(undefined, '', 'd15-node-syslog-fixture')
  const logger = createIsolatedRuntime(undefined, '', 'd15-node-syslog-logger')
  const cwd = fileURLToPath(new URL('../../../src', import.meta.url))
  let runtime
  let passed = false
  try {
    execFileSync(python, ['-c', init, site.root], {
      cwd, windowsHide: true, env: {
        ...process.env, NETCONSOLE_RUNTIME_MODE: 'test', NETCONSOLE_STORAGE_MODE: 'isolated_test',
        NETCONSOLE_ALLOW_PRODUCTION_WRITE: '0', NETCONSOLE_COLLECTION_MODE: 'disabled',
      },
    })
    runtime = await launchIntegerRuntime({
      pythonExecutable: python, cwd, sessionToken: randomBytes(32).toString('base64url'),
      integerSite: { root: site.root, site_id: 1, launch_id: randomBytes(16).toString('hex') },
      loggerRoot: logger.root, syslogScope: { run_id: 19, session_id: 20, stream_id: 21 }, timeoutMs: 30_000,
    })
    assert.equal(runtime.quickPing, undefined)
    const controller = runtime.syslog
    const scope = join(site.root, '1', 'integer-syslog', '19')
    assert.deepEqual(await controller.status(), { state: 'READY', port: null, confirmed_facts: 0, observed_loss: false })
    assert.equal(existsSync(scope), false)
    const writable = await controller.start()
    assert.equal(writable.state, 'RUNNING')
    assert.ok(writable.port > 0 && writable.port <= 65535)
    await assert.rejects(controller.start(), /one-use/)
    const udp = createSocket('udp4')
    try {
      await new Promise((resolve, reject) => {
        udp.send('<189>D15 synthetic UDP', writable.port, '127.0.0.1', (error) => error ? reject(error) : resolve())
      })
    } finally {
      udp.close()
    }
    await waitFacts(controller, 1)
    const tcp = connect({ host: '127.0.0.1', port: writable.port })
    try {
      const sent = Buffer.from('<188>D15 synthetic TCP')
      await once(tcp, 'connect')
      tcp.end(Buffer.concat([Buffer.from(`${sent.length} `), sent]))
      await waitFacts(controller, 2)
    } finally {
      tcp.destroy()
    }
    assert.deepEqual(await controller.stop(), { state: 'STOPPED', port: null, confirmed_facts: 2, observed_loss: false })
    const check = createSocket('udp4')
    try {
      check.bind(writable.port, '127.0.0.1')
      await once(check, 'listening')
    } finally {
      check.close()
    }
    await runtime.stop()
    await assert.rejects(controller.status(), /owner is closing/)
    execFileSync(python, ['-c', cold, scope], { cwd, windowsHide: true })
    passed = true
  } finally {
    await runtime?.stop()
    if (passed) {
      cleanupIsolatedRuntime(site.root)
      cleanupIsolatedRuntime(logger.root)
    }
  }
})
