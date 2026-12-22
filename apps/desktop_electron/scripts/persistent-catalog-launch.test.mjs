import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { spawn } from 'node:child_process'
import { EventEmitter, once } from 'node:events'
import { resolve } from 'node:path'
import { test } from 'node:test'
import {
  catalogChildInvocation,
  confirmCatalogReadiness,
  createCatalogChildShutdown,
  dispatchCatalogDesktopEntry,
  launchApprovedCatalog,
  selectCatalogDesktopEntry,
  validateCatalogApproval,
} from './persistent-catalog-launch.mjs'

const flag = '--v2-persistent-catalog'

test('only an exact development opt-in dispatches Catalog before legacy initialization', async () => {
  const calls = []
  const entries = {
    legacy: () => calls.push('legacy'),
    catalog: () => { calls.push('catalog'); throw new Error('unavailable') },
    product: () => { calls.push('product'); throw new Error('unavailable') },
    blocked: () => calls.push('blocked'),
  }
  assert.throws(() => dispatchCatalogDesktopEntry(['application', flag], false, entries), /unavailable/)
  assert.deepEqual(calls, ['catalog'])
  assert.equal(selectCatalogDesktopEntry(['application', '--v2-integer-runtime'], false), 'legacy')
  assert.equal(selectCatalogDesktopEntry(['application', '--v2-product'], false), 'product')
  assert.equal(selectCatalogDesktopEntry(['application', '--v2-product'], true), 'blocked')
  assert.equal(selectCatalogDesktopEntry(['application', flag], true), 'blocked')
  for (const args of [[flag, flag], [flag, '--data-root', 'invalid'], [flag + '=fixture'],
    ['--v2-integer-runtime', flag], ['--v2-product', '--v2-persistent-catalog'], ['--v2-product=fixture']]) {
    assert.equal(selectCatalogDesktopEntry(['application', ...args], false), 'blocked')
  }
  assert.throws(() => dispatchCatalogDesktopEntry(['application', '--v2-product'], false, entries), /unavailable/)
  assert.deepEqual(calls, ['catalog', 'product'])
  dispatchCatalogDesktopEntry(['app','--some-existing-legacy-control'], false, entries)
  assert.deepEqual(calls, ['catalog', 'product', 'legacy'])
})

test('readiness requires existing session header, no-store, exact persistent scope and precise IDs', async () => {
  const config = { token: 'synthetic-header', launchId: 'a'.repeat(32), siteId: '9007199254740993' }
  let extra = {}
  const server = createServer((req, res) => {
    assert.equal(req.url, '/api/v2/integer/ready')
    if (req.headers['x-netconsole-session'] !== config.token) { res.writeHead(401).end(); return }
    res.setHeader('Cache-Control', 'no-store')
    res.end(JSON.stringify({model: 'netconsole-v2-integer', schema_version: 1, status: 'ready',
      profile: 'persistent-readonly', site_id: config.siteId, launch_id: config.launchId, ...extra }))
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    const port = server.address().port
    assert.equal(await confirmCatalogReadiness({ ...config, port }), `http://127.0.0.1:${port}`)
    for (extra of [{ profile: 'test' }, { launch_id: 'b'.repeat(32) },
      { site_id: 9007199254740993 }, { site_id: '7001' }]) {
      await assert.rejects(confirmCatalogReadiness({ ...config, port }), /scope mismatch/)
    }
    await assert.rejects(confirmCatalogReadiness({ ...config, token: 'wrong', port }), /not authenticated/)
  } finally { await new Promise(resolve => server.close(resolve)) }
})

test('Catalog host handoff rejects uncontracted collection capabilities without echoing paths or credentials', () => {
  const operatorDirectory = 'C:\\private\\NetConsole-V2-Operator'
  const pythonExecutable = 'C:\\private\\python.exe'
  const backendSourceRoot = 'C:\\private\\src'
  const secret = 'operator-approval-secret-never-echo'
  for (const capability of ['quickPingApproval', 'syslogApproval', 'capabilities']) {
    assert.throws(() => validateCatalogApproval({
      operatorDirectory, pythonExecutable, backendSourceRoot, [capability]: secret,
    }), error => {
      assert.match(error.message, /unsupported capability/)
      assert.doesNotMatch(error.message, new RegExp(operatorDirectory.replaceAll('\\', '\\\\')))
      assert.doesNotMatch(error.message, new RegExp(secret))
      return true
    })
  }
  assert.throws(() => validateCatalogApproval({
    controlDirectory: operatorDirectory, controlVolumeId: '0123456789abcdef', controlFileId: 'a'.repeat(32),
    siteId: '1', pythonExecutable, backendSourceRoot, quickPingApproval: secret,
  }), /unsupported capability/)
})

test('persistent renderer preload has no approval-minting channel', () => {
  const preload = readFileSync(new URL('../src/preload/persistent-catalog.ts', import.meta.url), 'utf8')
  assert.match(preload, /getRuntimeConfig/)
  assert.doesNotMatch(preload, /approval|quick.?ping|syslog/i)
  assert.doesNotMatch(preload, /ipcRenderer\.(send|sendSync)/)
})


test('product child cannot be launched with a direct receipt or a caller-named module', async () => {
  const direct = {
    controlDirectory: resolve('synthetic-catalog-control'), controlVolumeId: '0123456789abcdef',
    controlFileId: 'a'.repeat(32), siteId: '1',
    pythonExecutable: resolve('synthetic-python.exe'), backendSourceRoot: resolve('synthetic-src'),
  }
  await assert.rejects(launchApprovedCatalog(direct, { surface: 'product' }), /launch surface/)
  const fixed = {
    operatorDirectory: resolve('NetConsole-V2-Operator'),
    pythonExecutable: direct.pythonExecutable, backendSourceRoot: direct.backendSourceRoot,
  }
  await assert.rejects(launchApprovedCatalog(fixed, { surface: 'arbitrary.module' }), /launch surface/)
})

test('only the fixed product child gets Desktop mode, without ambient application selectors', () => {
  const parentEnv = {
    SYSTEMROOT: 'C:/synthetic-windows', NETCONSOLE_RUNTIME_MODE: 'test',
    NETCONSOLE_DATA_ROOT: 'C:/untrusted-data', PYTHONPATH: 'C:/untrusted-code',
  }
  assert.deepEqual(catalogChildInvocation('catalog', parentEnv), {
    args: ['-B', '-m', 'netconsole.backend.v2_persistent_catalog_child'],
    env: { SYSTEMROOT: 'C:/synthetic-windows' },
  })
  assert.deepEqual(catalogChildInvocation('product', parentEnv), {
    args: ['-B', '-m', 'netconsole.backend.v2_persistent_product_child'],
    env: { SYSTEMROOT: 'C:/synthetic-windows', NETCONSOLE_RUNTIME_MODE: 'desktop-development' },
  })
})

test('packaged product uses the fixed packaged Backend child and rejects Catalog mode', () => {
  const parentEnv = {
    SYSTEMROOT: 'C:/synthetic-windows', NETCONSOLE_DATA_ROOT: 'C:/untrusted-data',
  }
  assert.deepEqual(catalogChildInvocation('product', parentEnv, true), {
    args: ['--v2-product-child'],
    env: { SYSTEMROOT: 'C:/synthetic-windows', NETCONSOLE_RUNTIME_MODE: 'desktop-packaged' },
  })
  assert.throws(() => catalogChildInvocation('catalog', parentEnv, true), /not approved/)
  assert.deepEqual(validateCatalogApproval({
    operatorDirectory: 'C:/approved/NetConsole-V2-Operator',
    backendExecutable: 'C:/approved/resources/backend/NetConsoleBackend.exe',
  }), {
    operatorDirectory: 'C:/approved/NetConsole-V2-Operator',
    backendExecutable: 'C:/approved/resources/backend/NetConsoleBackend.exe',
  })
  assert.throws(() => validateCatalogApproval({
    operatorDirectory: 'C:/approved/NetConsole-V2-Operator',
    backendExecutable: 'C:/approved/resources/backend/NetConsoleBackend.exe',
    pythonExecutable: 'C:/untrusted/python.exe',
  }), /unsupported capability/)
})

function syntheticShutdown(confirmedClosed = () => false) {
  const child = new EventEmitter()
  const commands = []
  child.stdin = { end: command => commands.push(command) }
  child.kill = () => assert.fail('must never force-close the owned child')
  const shutdown = createCatalogChildShutdown(child, { confirmedClosed, timeoutMs: 12 })
  return { child, commands, shutdown }
}

test('unconfirmed shutdown retains owned child and retries only observation', async () => {
  let closedEvent = false
  const { child, commands, shutdown } = syntheticShutdown(() => closedEvent)
  await assert.rejects(shutdown.close(), /close unconfirmed/)
  closedEvent = true
  // An acknowledgement is not process-exit evidence.
  await assert.rejects(shutdown.close(), /close unconfirmed/)
  child.emit('close', 0, null)
  await shutdown.close()
  await shutdown.close()
  assert.deepEqual(commands, ['{"command":"shutdown"}\n'])
})

test('a presented child needs both exact clean process exit and closed event', async () => {
  for (const [ack, code, signal] of [[false, 0, null], [true, 1, null], [true, null, 'SIGTERM']]) {
    const { child, commands, shutdown } = syntheticShutdown(() => ack)
    const close = shutdown.close()
    child.emit('close', code, signal)
    await assert.rejects(close, /close unconfirmed/)
    await assert.rejects(shutdown.close(), /close unconfirmed/)
    assert.deepEqual(commands, ['{"command":"shutdown"}\n'])
  }
})

test('unpresented failed launch requires observed process exit, not collector acknowledgement', async () => {
  const { child, commands, shutdown } = syntheticShutdown()
  await assert.rejects(shutdown.closeUnpresented(), /close unconfirmed/)
  child.emit('close', 1, null)
  await shutdown.closeUnpresented()
  await assert.rejects(shutdown.close(), /close unconfirmed/)
  assert.deepEqual(commands, ['{"command":"shutdown"}\n'])
})

test('native child remains alive through bounded shutdown timeout, then naturally closes', async () => {
  const child = spawn(process.execPath, ['-e', `
    const chunks = []
    process.stdin.on('data', chunk => chunks.push(chunk))
    process.stdin.on('end', () => setTimeout(() => {
      if (Buffer.concat(chunks).toString() !== '{"command":"shutdown"}\\n') process.exit(2)
      process.stdout.write('{"event":"closed"}\\n')
    }, 120))
    process.stdin.resume()
  `], {stdio: ['pipe', 'pipe', 'ignore']})
  let observed = ''
  child.stdout.setEncoding('utf8')
  child.stdout.on('data', chunk => { observed += chunk })
  const exit = once(child, 'close')
  const shutdown = createCatalogChildShutdown(child, {
    confirmedClosed: () => observed === '{"event":"closed"}\n', timeoutMs: 12,
  })
  await assert.rejects(shutdown.close(), /close unconfirmed/)
  assert.equal(child.exitCode, null)
  assert.equal(child.killed, false)
  assert.deepEqual(await exit, [0, null])
  await shutdown.close()
  assert.equal(child.killed, false)
})
