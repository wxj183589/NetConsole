import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { mkdtemp, writeFile, unlink, rmdir } from 'node:fs/promises'
import { createServer } from 'node:http'
import childProcess, { spawn } from 'node:child_process'
import { syncBuiltinESMExports } from 'node:module'
import { PassThrough } from 'node:stream'
import { EventEmitter, once } from 'node:events'
import { join, resolve } from 'node:path'
import { tmpdir } from 'node:os'
import { test } from 'node:test'
import {
  catalogChildInvocation,
  confirmCatalogReadiness,
  createCatalogChildShutdown,
  dispatchCatalogDesktopEntry,
  launchApprovedCatalog,
  resolveCatalogListeningLaunchId,
  selectCatalogDesktopEntry,
  validateCatalogApproval,
  validateFitApCredentialScope,
  validateAcResourceBatchStartResponse,
  unconfirmedAcResourceBatchStart,
  buildFitApCredentialCommand,
  collectApprovedFitApOptical,
  isTrustedFitApPromptSender,
  executeConfigSaveForce,
  previewConfigSaveForce,
} from './persistent-catalog-launch.mjs'
import { requestDeviceDiagnosticBatch, runDeviceDiagnosticBatch } from '../src/main/device-diagnostic-batch.ts'
import { runSelectedStaticImport, runStaticCatalogImport } from './persistent-catalog-import-action.mjs'
import { runCatalogSiteWindows } from './persistent-catalog-switch.mjs'

const flag = '--v2-persistent-catalog'

test('actual unexpected Product writer exit creates a fresh owned same-site child', { timeout: 5000 }, async context => {
  const backend = `
    const { createServer } = require('node:http')
    const { createInterface } = require('node:readline')
    const input = createInterface({ input: process.stdin })
    let server
    input.on('line', line => {
      if (line === 'test-exit') process.exit(7)
      const wire = JSON.parse(line)
      if (wire.command === 'shutdown') {
        input.close()
        server.close(() => console.log(JSON.stringify({ event: 'closed' })))
        server.closeAllConnections()
        return
      }
      if (wire.requested_site_id !== undefined && wire.requested_site_id !== 8) process.exit(8)
      server = createServer((request, response) => {
        if (request.url !== '/api/v2/integer/ready' || request.headers['x-netconsole-session'] !== wire.session_token) {
          response.writeHead(403).end()
          return
        }
        response.setHeader('Cache-Control', 'no-store')
        response.end(JSON.stringify({ model: 'netconsole-v2-integer', schema_version: 1, status: 'ready',
          profile: 'persistent-readonly', site_id: '8', launch_id: wire.launch_id,
          site_create_enabled: true, metadata_edit_enabled: true }))
      })
      server.listen(0, '127.0.0.1', () => console.log(JSON.stringify({ event: 'listening',
        port: server.address().port, site_id: '8', site_choices: ['8'],
        requested_launch_id: wire.launch_id, launch_id: wire.launch_id })))
    })
  `
  const originalSpawn = childProcess.spawn
  const children = []
  const mockedSpawn = context.mock.method(childProcess, 'spawn', (executable, _args, options) => {
    const child = originalSpawn(executable, ['-e', backend], options)
    children.push(child)
    return child
  })
  syncBuiltinESMExports()
  const approved = { operatorDirectory: resolve('NetConsole-V2-Operator'),
    pythonExecutable: process.execPath, backendSourceRoot: resolve('.') }
  const requested = [], owners = []
  try {
    await runCatalogSiteWindows({
      isStopping: () => false,
      launch: async requestedSiteId => {
        if (children.length) assert.equal(children[0].exitCode, 7)
        requested.push(requestedSiteId)
        return launchApprovedCatalog(approved, { surface: 'product', requestedSiteId })
      },
      present: async owned => {
        owners.push(owned)
        assert.equal(owned.interruptedWriterExited(), false)
        if (owners.length === 2) return undefined
        const status = new Promise(done => owned.onBackendStatusChanged(done))
        children[0].stdin.write('test-exit\n')
        assert.deepEqual(await status, { state: 'failed' })
        assert.equal(owned.interruptedWriterExited(), true)
        return 'recover-interrupted-site'
      },
    })
    assert.deepEqual(requested, [undefined, '8'])
    assert.notEqual(owners[0].launchId, owners[1].launchId)
    assert.notEqual(owners[0].token, owners[1].token)
    assert.equal(owners[1].interruptedWriterExited(), false)
    assert.equal((await owners[1].getBackendStatus()).state, 'stopped')
  } finally {
    mockedSpawn.mock.restore()
    syncBuiltinESMExports()
    for (const child of children) if (child.exitCode === null) child.kill()
  }
})

test('save force preserves its exact preview, admission and one-shot recovery identity', async () => {
  const requestId = 'b'.repeat(32)
  const siteId = '8'
  const launchId = 'a'.repeat(32)
  const target = {
    site_id: siteId, source_id: '12', generation_id: '13', local_device_id: '14',
    device_id: '9', address_id: '6', role: 'BACKUP', address: '192.0.2.9',
  }
  const plan = {
    command: 'save force', confirmation_token: 'c'.repeat(32), kind: 'switch',
    profile_id: 'h3c.comware.v9.switch.config-save-force.v1', software_version: 'Comware V9', target,
  }
  const calls = []
  let current = true
  const send = async (command, id, fields, validate) => {
    assert.equal(id, requestId)
    calls.push({ command, fields })
    let response
    if (command === 'preview-config-save-force') response = {
      event: command, request_id: id, status: 'previewed', plan,
    }
    else if (command === 'confirm-config-save-force') response = {
      event: command, request_id: id, status: 'prepared', scope: { ...target, launch_id: launchId },
      task_id: '21', session_id: '22',
    }
    else response = { event: command, request_id: id, status: command === 'recover-config-save-force' ? 'drained' : 'accepted' }
    return validate(response)
  }
  const reviewed = await previewConfigSaveForce({
    siteId, launchId, deviceId: target.device_id, addressId: target.address_id, requestId, send,
    current: () => current, saved: true,
    run: async (prepared, dispatch) => ({ status: 'observed', task_id: prepared.task_id, dispatch }),
  })
  assert.equal(reviewed.target.address, target.address)
  assert.equal(Object.hasOwn(reviewed, 'confirmation_token'), false)
  const prepared = await reviewed.confirm()
  assert.equal(prepared.scope.role, 'BACKUP')
  assert.deepEqual(await prepared.provide({ port: 22, username: 'fixture', password: 'synthetic' }), 'accepted')
  assert.deepEqual(await prepared.useSaved('d'.repeat(64)), 'failed')
  assert.deepEqual(await prepared.execute(), { status: 'observed', task_id: '21', dispatch: requestId })
  assert.equal(await prepared.execute(), 'failed')
  assert.equal(await prepared.recover(), 'drained')
  assert.equal(calls.filter(item => item.command === 'provide-config-save-force-credential').length, 1)
  current = false
  assert.equal(await reviewed.confirm(), 'failed')
})

test('save force HTTP uncertainty retains the exact prepared task and never resends', async () => {
  const prepared = { scope: {
    site_id: '8', launch_id: 'a'.repeat(32), device_id: '9', address_id: '6',
  }, task_id: '21', session_id: '22' }
  let requests = 0
  const result = await executeConfigSaveForce('http://127.0.0.1:43120', 'e'.repeat(32), prepared, 'b'.repeat(32), async (url, options) => {
    requests++
    assert.match(url, /config-save-force\/execute/u)
    assert.equal(options.method, 'POST')
    assert.equal(options.headers['X-NetConsole-Config-Save-Force-Request'], 'b'.repeat(32))
    throw new Error('fixture response unavailable')
  })
  assert.equal(result.status, 'unconfirmed')
  assert.equal(result.task_id, prepared.task_id)
  assert.equal(result.session_id, prepared.session_id)
  assert.equal(requests, 1)
})

test('save force admits the registered AC, switch and MR Comware major-role profiles only', async () => {
  const roles = [
    ['ac', 'wireless_controller'], ['switch', 'switch'], ['mr', 'mobile_router'],
  ]
  for (const major of [7, 9]) {
    for (const [kind, role] of roles) {
      const requestId = 'a'.repeat(32)
      const target = {
        site_id: '8', source_id: '12', generation_id: '13', local_device_id: '14',
        device_id: '9', address_id: '6', role: 'BACKUP', address: '192.0.2.9',
      }
      const plan = {
        command: 'save force', confirmation_token: 'c'.repeat(32), kind,
        profile_id: 'h3c.comware.v' + major + '.' + role + '.config-save-force.v1',
        software_version: 'Comware V' + major, target,
      }
      const send = async (command, id, _fields, validate) => validate({
        event: command, request_id: id, status: 'previewed', plan,
      })
      const reviewed = await previewConfigSaveForce({
        siteId: '8', launchId: 'b'.repeat(32), deviceId: '9', addressId: '6', requestId, send,
        current: () => true, saved: false, run: async () => 'unused',
      })
      assert.equal(reviewed.profile_id, plan.profile_id)
    }
  }
  for (const [kind, acceptedRole] of roles) {
    for (const [, otherRole] of roles.filter(([, role]) => role !== acceptedRole)) {
      const plan = {
        command: 'save force', confirmation_token: 'c'.repeat(32), kind,
        profile_id: 'h3c.comware.v7.' + otherRole + '.config-save-force.v1',
        software_version: 'Comware V7', target: {
          site_id: '8', source_id: '12', generation_id: '13', local_device_id: '14',
          device_id: '9', address_id: '6', role: 'BACKUP', address: '192.0.2.9',
        },
      }
      await assert.rejects(previewConfigSaveForce({
        siteId: '8', launchId: 'b'.repeat(32), deviceId: '9', addressId: '6',
        requestId: 'd'.repeat(32),
        send: async (command, id, _fields, validate) => validate({
          event: command, request_id: id, status: 'previewed', plan,
        }),
        current: () => true, saved: false, run: async () => 'unused',
      }), /Invalid configuration save profile/u)
    }
  }
})

test('AC resource batch start preserves the exact batch identity for accepted and unconfirmed replies', () => {
  const requestId = 'a'.repeat(32)
  assert.deepEqual(validateAcResourceBatchStartResponse({
    event: 'ac-resource-batch-start', request_id: requestId, status: 'accepted',
  }, requestId), { status: 'accepted', batchId: requestId })
  assert.deepEqual(validateAcResourceBatchStartResponse({
    event: 'ac-resource-batch-start', request_id: requestId, status: 'unconfirmed',
  }, requestId), { status: 'unconfirmed', batchId: requestId })
  assert.deepEqual(unconfirmedAcResourceBatchStart(requestId), { status: 'unconfirmed', batchId: requestId })
  assert.equal(validateAcResourceBatchStartResponse({
    event: 'ac-resource-batch-start', request_id: requestId, status: 'failed',
  }, requestId), 'failed')
  assert.throws(() => validateAcResourceBatchStartResponse({
    event: 'ac-resource-batch-start', request_id: 'b'.repeat(32), status: 'unconfirmed',
  }, requestId), /Invalid AC resource batch start response/)
  assert.throws(() => validateAcResourceBatchStartResponse({
    event: 'ac-resource-batch-start', request_id: requestId, status: 'unconfirmed', batch_id: requestId,
  }, requestId), /Invalid AC resource batch start response/)
})

test('selects V2 Product and Catalog and rejects retired or invalid startup modes', () => {
  const entries = {
    catalog: () => 'catalog',
    product: () => 'product',
    blocked: () => 'blocked',
  }
  const integerRuntime = '--v2-integer-runtime'
  const product = '--v2-product'
  const fixture = ['--integer-site-root', 'fixture']
  const cases = [
    [[], false, 'product'],
    [[], true, 'product'],
    [[product], false, 'product'],
    [[flag], false, 'catalog'],
    [[product], true, 'blocked'],
    [[flag], true, 'blocked'],
    [[integerRuntime], false, 'blocked'],
    [[integerRuntime], true, 'blocked'],
    [[integerRuntime + '=fixture'], false, 'blocked'],
    [[integerRuntime, ...fixture], false, 'blocked'],
    [[...fixture, integerRuntime], false, 'blocked'],
    [[integerRuntime, flag], false, 'blocked'],
    [[product, integerRuntime], false, 'blocked'],
    [[flag, flag], false, 'blocked'],
    [[flag, '--data-root', 'invalid'], false, 'blocked'],
    [[flag + '=fixture'], false, 'blocked'],
    [[product, flag], false, 'blocked'],
    [[product + '=fixture'], false, 'blocked'],
    [['--some-existing-legacy-control'], false, 'blocked'],
  ]
  for (const [args, packaged, expected] of cases) {
    const argv = ['application', ...args]
    assert.equal(selectCatalogDesktopEntry(argv, packaged), expected, JSON.stringify({ args, packaged }))
    assert.equal(dispatchCatalogDesktopEntry(argv, packaged, entries), expected)
  }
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
    extra = {}
    await assert.rejects(confirmCatalogReadiness({ ...config, port, copyReadonly: true }), /scope mismatch/)
    extra = { stopped_copy_readonly: false }
    await assert.rejects(confirmCatalogReadiness({ ...config, port, copyReadonly: true }), /scope mismatch/)
    extra = { stopped_copy_readonly: true }
    assert.equal(await confirmCatalogReadiness({ ...config, port, copyReadonly: true }), `http://127.0.0.1:${port}`)
    await assert.rejects(confirmCatalogReadiness({ ...config, port }), /scope mismatch/)
  } finally { await new Promise(resolve => server.close(resolve)) }
})

async function withStaticImportWire(context, preview, run, readyFields = {}) {
  const child = new EventEmitter()
  const requests = new EventEmitter()
  child.stdin = new EventEmitter()
  child.stdout = new PassThrough()
  const commands = []
  let approvedSiteId = preview.site_id
  const emit = message => child.stdout.write(JSON.stringify(message) + '\n')
  const server = createServer((req, res) => {
    const first = commands[0]
    assert.equal(req.headers['x-netconsole-session'], first.session_token)
    res.setHeader('Cache-Control', 'no-store')
    res.end(JSON.stringify({ model: 'netconsole-v2-integer', schema_version: 1, status: 'ready',
      profile: 'persistent-readonly', site_id: '8', launch_id: first.launch_id, ...readyFields }))
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  child.stdin.write = line => {
    const command = JSON.parse(line)
    commands.push(command)
    if (commands.length === 1) emit({ event: 'listening', port: server.address().port, site_id: '8',
      site_choices: ['8'], requested_launch_id: command.launch_id, launch_id: command.launch_id,
      selected_static_export: true, selected_static_import: true, selected_static_upgrade: true,
      import_site_id: approvedSiteId, import_preview: preview })
    else requests.emit('command', command)
  }
  child.stdin.end = () => child.emit('close', 1, null)

  const mockedSpawn = context.mock.method(childProcess, 'spawn', () => child)
  syncBuiltinESMExports()
  try {
    const launch = (siteId = preview.site_id) => {
      approvedSiteId = siteId
      return launchApprovedCatalog({ operatorDirectory: resolve('NetConsole-V2-Operator'),
        pythonExecutable: process.execPath, backendSourceRoot: resolve('.') }, { surface: 'product' })
    }
    await run({ launch, commands, requests, emit, child })
  } finally {
    mockedSpawn.mock.restore()
    syncBuiltinESMExports()
    child.stdout.end()
    await new Promise(resolve => server.close(resolve))
  }
}

test('selected Static import accepts an uncertain receipt and reports child exit without a receipt', async context => {
  const preview = { site_id: '2', display_name: 'Synthetic site', filename: 'Static.json', snapshot_schema: 16,
    snapshot_sha256: 'a'.repeat(64), has_syslog_settings: true, organizations: 3, devices: 1, management_addresses: 0,
    ports: 0, fit_ap_ac: 0, rail_segments: 1, fit_ap_segments: 0, vehicles: 0, fit_ap_segment_assignment_periods: 2 }
  await withStaticImportWire(context, preview, async ({ launch, commands, emit, child }) => {
    const owned = await launch()
    assert.deepEqual(owned.importPreview, preview)
    const approved = owned.importStaticSnapshot()
    const approvalCommand = commands.at(-1)
    assert.equal(approvalCommand.command, 'import-static')
    emit({ event: 'static-import', request_id: approvalCommand.request_id, status: 'imported' })
    assert.equal(await approved, 'imported')
    const selected = owned.previewSelectedStatic('D:\\Downloads\\Static.json')
    const previewCommand = commands.at(-1)
    assert.equal(previewCommand.command, 'preview-selected-static')
    emit({ event: 'static-selected-preview', request_id: previewCommand.request_id, status: 'preview',
      preview_id: previewCommand.request_id, preview })
    const review = await selected
    assert.deepEqual(review, { previewId: previewCommand.request_id, preview })
    const imported = owned.importSelectedStatic(review.previewId)
    const importCommand = commands.at(-1)
    assert.equal(importCommand.preview_id, review.previewId)
    emit({ event: 'static-selected-import', request_id: importCommand.request_id, status: 'imported' })
    assert.equal(await imported, 'imported')
    for (const status of ['imported', 'exists', 'failed', 'unconfirmed']) {
      const receipt = owned.importSelectedStatic('b'.repeat(32))
      const command = commands.at(-1)
      assert.equal(command.command, 'import-selected-static')
      assert.equal(command.preview_id, 'b'.repeat(32))
      emit({ event: 'static-selected-import', request_id: command.request_id, status })
      assert.equal(await Promise.race([receipt, owned.getBackendStatus()]), status)
    }
    assert.equal((await owned.getBackendStatus()).state, 'ready')
    const lost = owned.importSelectedStatic('c'.repeat(32))
    assert.equal(commands.at(-1).preview_id, 'c'.repeat(32))
    child.emit('exit', 1, null)
    child.emit('close', 1, null)
    assert.equal(await lost, 'unconfirmed')
    assert.equal((await owned.getBackendStatus()).state, 'failed')
  })
})

// Exact private DTO emitted by Python for a canonical Static schema 9 package.
const vehiclePreview = { site_id: '1', display_name: 'Synthetic performance test', filename: 'synthetic-vehicle.json',
  snapshot_schema: 9, snapshot_sha256: '6bb0bf2fe3d6ba7558179a79dffaf8754194f3a5564f003a2a33b851b649cc4e',
  has_syslog_settings: true, organizations: 1, devices: 3, management_addresses: 1, ports: 8,
  fit_ap_ac: 0, rail_segments: 0, fit_ap_segments: 0, vehicles: 1, vehicle_device_address_assignments: 1 }
const vehicleStaticFile = 'D:\\Downloads\\synthetic-vehicle.json'

async function withSplitCapabilityWire(context, fields, run, options = {}) {
  const child = new EventEmitter()
  child.stdin = new EventEmitter()
  child.stdout = new PassThrough()
  let command
  child.stdin.write = line => {
    command = JSON.parse(line)
    child.stdout.write(JSON.stringify({ event: 'listening', port: 43123, site_id: '8', site_choices: ['8'],
      requested_launch_id: command.launch_id, launch_id: command.launch_id, ...options.announcement }) + '\n')
  }
  child.stdin.end = () => {
    child.stdout.write('{"event":"closed"}\n')
    child.emit('exit', 0, null)
    child.emit('close', 0, null)
  }
  const spawned = context.mock.method(childProcess, 'spawn', () => child)
  syncBuiltinESMExports()
  const fetched = context.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify({
    model: 'netconsole-v2-integer', schema_version: 1, profile: 'persistent-readonly', status: 'ready',
    site_id: '8', launch_id: command.launch_id, ...fields,
  }), { headers: { 'Cache-Control': 'no-store' } }))
  try {
    await run(launchApprovedCatalog({ operatorDirectory: resolve('NetConsole-V2-Operator'), ...(options.packaged
      ? { backendExecutable: resolve('NetConsoleBackend.exe') }
      : { pythonExecutable: process.execPath, backendSourceRoot: resolve('.') }) },
    { surface: 'product', timeoutMs: 100, ...(options.copy ? { copyReaderDigest: 'd'.repeat(64) } : {}) }), child, fetched, () => command)
  } finally {
    fetched.mock.restore()
    spawned.mock.restore()
    syncBuiltinESMExports()
    child.stdout.end()
  }
}

test('split capability accepts minimal source and verified packaged metadata only', async context => {
  const split = { site_schema: 4, write_enabled: false, metadata_edit_enabled: false }
  const build = { version: '1.6.0-dev.0', commit: 'a'.repeat(40), dirty: false }
  for (const options of [{}, { packaged: true, announcement: { backend_build: build } }]) {
    await withSplitCapabilityWire(context, split, async pending => {
      const owned = await pending
      assert.deepEqual(await owned.getCatalogReadCapability(), {
        entityModel: 'fit-ap-split-v4-readonly', siteId: owned.siteId, launchId: owned.launchId,
      })
      for (const name of ['importSelectedStatic', 'exportSelectedStatic', 'saveLocalSsh', 'startOpticalBatch']) {
        assert.equal(name in owned, false)
      }
      await owned.close()
      await assert.rejects(owned.getCatalogReadCapability(), /no longer current/)
    }, options)
  }
  for (const fields of [{}, { site_schema: 3 }]) {
    await withSplitCapabilityWire(context, fields, async pending => {
      const owned = await pending
      assert.equal('getCatalogReadCapability' in owned, false)
      await owned.close()
    })
  }
})

test('split startup rejects write announcements, copy and mismatched scope', async context => {
  const split = { site_schema: 4, write_enabled: false, metadata_edit_enabled: false }
  for (const announcement of [{ selected_static_export: true }, { unexpected: true }, { backend_build: {} }]) {
    await withSplitCapabilityWire(context, split, pending => assert.rejects(pending), { announcement })
  }
  for (const patch of [{ site_id: '9' }, { launch_id: 'b'.repeat(32) }, { write_enabled: true }]) {
    await withSplitCapabilityWire(context, { ...split, ...patch }, pending => assert.rejects(pending))
  }
  await withSplitCapabilityWire(context, { ...split, stopped_copy_readonly: true },
    pending => assert.rejects(pending), { copy: true })
  await withSplitCapabilityWire(context, split, pending => assert.rejects(pending),
    { packaged: true, announcement: { backend_build: {} } })
})

test('split getter rechecks readiness and rejects shutdown or exit during read', async context => {
  const split = { site_schema: 4, write_enabled: false, metadata_edit_enabled: false }
  for (const action of ['shutdown', 'exit']) {
    await withSplitCapabilityWire(context, split, async (pending, child) => {
      const owned = await pending
      for (const patch of [{ site_id: '9' }, { launch_id: 'b'.repeat(32) }, { site_schema: 3 },
        { site_schema: undefined }, { metadata_edit_enabled: true }]) {
        const mocked = context.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify({
          model: 'netconsole-v2-integer', schema_version: 1, profile: 'persistent-readonly', status: 'ready',
          site_id: owned.siteId, launch_id: owned.launchId, ...split, ...patch,
        }), { headers: { 'Cache-Control': 'no-store' } }))
        try { await assert.rejects(owned.getCatalogReadCapability()) }
        finally { mocked.mock.restore() }
      }
      let release
      const mocked = context.mock.method(globalThis, 'fetch', () => new Promise(resolve => { release = resolve }))
      try {
        const reading = owned.getCatalogReadCapability()
        if (action === 'shutdown') await owned.close()
        else { child.emit('exit', 1, null); child.emit('close', 1, null) }
        release(new Response(JSON.stringify({ model: 'netconsole-v2-integer', schema_version: 1,
          profile: 'persistent-readonly', status: 'ready', site_id: owned.siteId,
          launch_id: owned.launchId, ...split }), { headers: { 'Cache-Control': 'no-store' } }))
        await assert.rejects(reading, /no longer current/)
        await assert.rejects(owned.getCatalogReadCapability(), /no longer current/)
        assert.equal(mocked.mock.callCount(), 1)
      } finally { mocked.mock.restore() }
    })
  }
})

test('split negative cases reach authenticated ready and reject the intended branch', async context => {
  const split = { site_schema: 4, write_enabled: false, metadata_edit_enabled: false }
  const build = { version: '1.6.0-dev.0', commit: 'a'.repeat(40), dirty: false }
  await withSplitCapabilityWire(context, { ...split, stopped_copy_readonly: true }, async (pending, _child, fetched, command) => {
    await assert.rejects(pending, /Persistent V2 Catalog start unconfirmed/)
    assert.equal(fetched.mock.callCount(), 1)
    await assert.rejects(confirmCatalogReadiness({ port: 43123, token: command().session_token,
      siteId: '8', launchId: command().launch_id, copyReadonly: true }),
    /Catalog split read capability unconfirmed/)
    assert.equal(fetched.mock.callCount(), 2)
  }, { copy: true, announcement: { stopped_copy_readonly: true } })
  await withSplitCapabilityWire(context, split, async (pending, _child, fetched, command) => {
    await assert.rejects(pending, /Persistent V2 Catalog start unconfirmed/)
    assert.equal(fetched.mock.callCount(), 1)
    assert.equal(await confirmCatalogReadiness({ port: 43123, token: command().session_token,
      siteId: '8', launchId: command().launch_id }), 'http://127.0.0.1:43123')
  }, { announcement: { backend_build: build } })
  await withSplitCapabilityWire(context, split, async pending => {
    const owned = await pending
    assert.equal(typeof owned.getCatalogReadCapability, 'function')
    await owned.close()
  }, { packaged: true, announcement: { backend_build: build } })
  await withSplitCapabilityWire(context, split, async (pending, _child, fetched) => {
    await assert.rejects(pending, /Persistent V2 Catalog start unconfirmed/)
    assert.equal(fetched.mock.callCount(), 1)
  }, { packaged: true, announcement: { backend_build: build, selected_static_export: true } })
})

test('writer observation requires consecutive authenticated writable readiness replies', async context => {
  const writer = { site_create_enabled: true, metadata_edit_enabled: true }
  await withStaticImportWire(context, vehiclePreview, async ({ launch, child }) => {
    const owned = await launch()
    const modes = ['writer', 'writer', 'readonly', 'writer', 'writer', 'wrong-launch', 'writer', 'writer', 'writer']
    let checks = 0
    let stable = 0
    const fetch = context.mock.method(globalThis, 'fetch', async (url, options) => {
      assert.equal(url, owned.baseUrl + '/api/v2/integer/ready')
      assert.equal(options.headers['X-NetConsole-Session'], owned.token)
      const mode = modes[checks++]
      return new Response(JSON.stringify({ model: 'netconsole-v2-integer', schema_version: 1, status: 'ready',
        profile: 'persistent-readonly', site_id: owned.siteId,
        launch_id: mode === 'wrong-launch' ? 'e'.repeat(32) : owned.launchId,
        ...(mode === 'readonly' ? { site_create_enabled: false, metadata_edit_enabled: false } : writer),
      }), { headers: { 'Cache-Control': 'no-store' } })
    })
    context.mock.timers.enable({ apis: ['setTimeout'] })
    const stop = owned.observeStablePrimaryWriter(() => { ++stable })
    try {
      for (let i = 0; i < modes.length; ++i) {
        context.mock.timers.tick(10_000)
        await new Promise(setImmediate)
        assert.equal(checks, i + 1)
        assert.equal(stable, i === modes.length - 1 ? 1 : 0)
      }
      const cancelled = owned.observeStablePrimaryWriter(() => assert.fail('cancelled observation continued'))
      cancelled()
      context.mock.timers.tick(30_000)
      assert.equal(checks, modes.length)
    } finally {
      stop()
      context.mock.timers.reset()
      fetch.mock.restore()
      child.emit('exit', 1, null)
      child.emit('close', 1, null)
    }
  }, writer)
})

test('schema-9 approved and selected imports confirm the exact preview through the child protocol', async context => {
  await withStaticImportWire(context, vehiclePreview, async ({ launch, requests, emit }) => {
    const owned = await launch()
    const isCurrent = () => true
    const confirm = async preview => {
      assert.deepEqual(preview, vehiclePreview)
      return true
    }
    const waitForCommand = () => once(requests, 'command', { signal: AbortSignal.timeout(2000) })
    const approvedCommand = waitForCommand()
    const approved = runStaticCatalogImport({ owned, isCurrent, confirm })
    const [approval] = await Promise.race([approvedCommand, approved.then(result => assert.fail('Approved command missing: ' + result))])
    assert.deepEqual(approval, { command: 'import-static', site_id: 8, launch_id: owned.launchId, request_id: approval.request_id })
    emit({ event: 'static-import', request_id: approval.request_id, status: 'imported' })
    assert.equal(await approved, 'imported')

    const selectionCommand = waitForCommand()
    const selected = runSelectedStaticImport({ owned, isCurrent, confirm,
      choose: async () => ({ canceled: false, filePaths: [vehicleStaticFile] }) })
    const stoppedBeforeApply = selected.then(result => assert.fail('Selected command missing: ' + result))
    const [selection] = await Promise.race([selectionCommand, stoppedBeforeApply])
    assert.deepEqual(selection, { command: 'preview-selected-static', site_id: 8, launch_id: owned.launchId,
      request_id: selection.request_id, path: vehicleStaticFile })
    const applyCommand = waitForCommand()
    emit({ event: 'static-selected-preview', request_id: selection.request_id, status: 'preview',
      preview_id: selection.request_id, preview: vehiclePreview })
    const [apply] = await Promise.race([applyCommand, stoppedBeforeApply])
    assert.deepEqual(apply, { command: 'import-selected-static', site_id: 8, launch_id: owned.launchId,
      request_id: apply.request_id, preview_id: selection.request_id })
    emit({ event: 'static-selected-import', request_id: apply.request_id, status: 'imported' })
    assert.equal(await selected, 'imported')
  })
})

test('schema-9 child protocol rejects mismatched sites and malformed import receipts', async context => {
  await withStaticImportWire(context, vehiclePreview, async ({ launch, commands }) => {
    await assert.rejects(launch('3'))
    assert.equal(commands.some(command => command.command === 'import-static'), false)
  })
  await withStaticImportWire(context, vehiclePreview, async ({ launch, commands, emit, child }) => {
    const owned = await launch()
    const selected = owned.previewSelectedStatic(vehicleStaticFile)
    const request = commands.at(-1)
    emit({ event: 'static-selected-preview', request_id: request.request_id, status: 'preview',
      preview_id: request.request_id, preview: { ...vehiclePreview, site_id: owned.siteId } })
    assert.equal((await owned.getBackendStatus()).state, 'failed')
    child.emit('exit', 1, null)
    assert.equal(await selected, 'unconfirmed')
    assert.equal(commands.some(command => command.command === 'import-selected-static'), false)
  })
  for (const [issue, action, event] of [
    ['extra', 'importStaticSnapshot', 'static-import'],
    ['wrong-request', 'importSelectedStatic', 'static-selected-import'],
  ]) {
    await withStaticImportWire(context, vehiclePreview, async ({ launch, commands, emit, child }) => {
      const owned = await launch()
      const reply = owned[action]('b'.repeat(32))
      const requestId = commands.at(-1).request_id
      const receipt = issue === 'extra' ? { request_id: requestId, site_id: '2' } : { request_id: 'f'.repeat(32) }
      emit({ event, status: 'imported', ...receipt })
      assert.equal((await owned.getBackendStatus()).state, 'failed')
      child.emit('exit', 1, null)
      assert.equal(await reply, 'unconfirmed')
    })
  }
})

test('selected Static upgrade accepts vehicle address assignments and witnessed FIT-AP reassignments', async context => {
  await withStaticImportWire(context, vehiclePreview, async ({ launch, commands, emit, child }) => {
    const owned = await launch()
    const selected = owned.previewSelectedStaticUpgrade('D:\\Downloads\\Upgrade.json')
    const request = commands.at(-1)
    assert.equal(request.command, 'preview-selected-static-upgrade')
    const preview = { site_id: owned.siteId, base_snapshot_sha256: 'b'.repeat(64), target_snapshot_sha256: 'c'.repeat(64),
      counts: { organizations: 1, vehicles: 1, devices: 1, management_addresses: 1,
        vehicle_device_address_assignments: 1, fit_ap_controller_reassignments: 1 },
      review: [['fit_ap_controller_reassignments', 'AP / Old AC', 'New AC']] }
    emit({ event: 'static-upgrade-preview', request_id: request.request_id, status: 'preview',
      preview_id: request.request_id, preview })
    child.emit('exit', 0, null)
    child.emit('close', 0, null)
    assert.deepEqual(await selected, { previewId: request.request_id, preview })
  })
})

test('FIT-AP preparation and cancellation timeouts require exact private drain proof', { timeout: 6000 }, async context => {
  const operations = [
    'fit-ap', 'switch-lldp', 'switch-port-inventory', 'ac-fit-ap-resources', 'mr-mesh-link',
    'mr-mesh-switch-history', 'mr-channel-busy', 'mr-radio-statistics', 'ac-mesh-link', 'config-snapshot', 'device-diagnostic',
  ]
  const child = new EventEmitter()
  child.stdin = new EventEmitter()
  child.stdout = new PassThrough()
  const commands = []
  const emit = message => child.stdout.write(JSON.stringify(message) + '\n')
  const server = createServer((req, res) => {
    const { session_token, launch_id } = commands[0]
    assert.equal(req.headers['x-netconsole-session'], session_token)
    assert.equal(req.url, '/api/v2/integer/ready')
    res.setHeader('Cache-Control', 'no-store')
    res.end(JSON.stringify({ model: 'netconsole-v2-integer', schema_version: 1, status: 'ready',
      profile: 'persistent-readonly', site_id: '8', launch_id }))
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  child.stdin.write = line => {
    const command = JSON.parse(line)
    commands.push(command)
    if (commands.length === 1) emit({ event: 'listening', port: server.address().port, site_id: '8',
      site_choices: ['8'], requested_launch_id: command.launch_id, launch_id: command.launch_id,
      runtime_collection_operations: operations })
  }
  const mockedSpawn = context.mock.method(childProcess, 'spawn', () => child)
  syncBuiltinESMExports()
  try {
    const owned = await launchApprovedCatalog({ operatorDirectory: resolve('NetConsole-V2-Operator'),
      pythonExecutable: process.execPath, backendSourceRoot: resolve('.') }, { surface: 'product' })
    assert.deepEqual(owned.runtimeCollectionOperations, operations)
    context.mock.timers.enable({ apis: ['setTimeout'] })
    const opticalSelection = { ac_id: '3', role: 'BACKUP', address: '192.0.2.1', assignment_period: '4' }
    const prepare = bind => owned.prepareRuntimeCollection('fit-ap', '9', '6', undefined, bind, opticalSelection)
    let recover
    const preparing = prepare(prove => {
      assert.equal(commands.length, 1)
      recover = prove
    })
    const original = commands.at(-1)
    assert.equal(original.command, 'prepare-runtime-collection')
    assert.deepEqual(original.optical_selection, opticalSelection)
    assert.equal(typeof recover, 'function')
    context.mock.timers.tick(15000)
    assert.equal(await preparing, 'unconfirmed')
    assert.equal(await prepare(), 'failed')
    assert.equal(commands.at(-1), original)

    const probe = (recover, original) => {
      const pending = recover()
      const command = commands.at(-1)
      const { request_id: probeId } = command
      assert.match(probeId, /^[a-f0-9]{32}$/)
      assert.notEqual(probeId, original.request_id)
      assert.deepEqual(command, { command: 'recover-fit-ap-preparation', site_id: original.site_id,
        launch_id: original.launch_id, operation: original.operation, device_id: original.device_id,
        address_id: original.address_id, request_id: probeId, dispatch_id: original.request_id })
      return { pending, probeId }
    }
    const reply = (request_id, status) => emit({ event: 'fit-ap-preparation-recovery', request_id, status })
    const uncertain = probe(recover, original)
    reply(original.request_id, 'cancelled')
    reply(uncertain.probeId, 'unconfirmed')
    assert.equal(await uncertain.pending, false)
    assert.equal(await prepare(), 'failed')
    const proved = probe(recover, original)
    assert.notEqual(proved.probeId, uncertain.probeId)
    reply(uncertain.probeId, 'cancelled')
    reply(proved.probeId, 'cancelled')
    assert.equal(await proved.pending, true)

    const next = prepare(prove => { recover = prove })
    const prepared = commands.at(-1)
    assert.notEqual(prepared.request_id, original.request_id)
    emit({ event: 'runtime-collection-prepare', request_id: prepared.request_id, status: 'prepared', scope: {
      site_id: '8', launch_id: prepared.launch_id, fit_ap_id: '9', address_id: '6', ac_id: '3',
      controller_local_id: '4', target_local_id: '10', source_id: '1', generation_id: '2',
      role: 'BACKUP', address: '192.0.2.1',
    } })
    const actions = await next
    const cancelling = actions.cancel()
    assert.equal(commands.at(-1).request_id, prepared.request_id)
    assert.equal(commands.at(-1).command, 'cancel-runtime-collection')
    context.mock.timers.tick(10000)
    assert.equal(await cancelling, 'unconfirmed')
    assert.equal(await prepare(), 'failed')
    const afterCancel = probe(recover, prepared)
    emit({ event: 'runtime-collection-cancel', request_id: prepared.request_id, status: 'cancelled' })
    reply(afterCancel.probeId, 'cancelled')
    assert.equal(await afterCancel.pending, true)
    const retry = prepare()
    const retryRequest = commands.at(-1)
    assert.notEqual(retryRequest.request_id, prepared.request_id)
    emit({ event: 'runtime-collection-prepare', request_id: retryRequest.request_id, status: 'failed' })
    assert.equal(await retry, 'failed')
  } finally {
    context.mock.timers.reset()
    child.emit('exit', 0, null)
    child.emit('close', 0, null)
    mockedSpawn.mock.restore()
    syncBuiltinESMExports()
    child.stdout.end()
    await new Promise(resolve => server.close(resolve))
  }
})

test('native terminal failed open closes only the exact retained handle and preserves uncertain drain', async context => {
  const child = new EventEmitter()
  child.stdin = new EventEmitter()
  child.stdout = new PassThrough()
  const commands = []
  const closeRequests = []
  const emit = message => child.stdout.write(JSON.stringify(message) + '\n')
  const handle = '9007199254740993'
  let closeStatus = 202
  let closeLaunchId
  let closeCacheControl = true
  const server = createServer((req, res) => {
    const { session_token, launch_id } = commands[0]
    assert.equal(req.headers['x-netconsole-session'], session_token)
    res.setHeader('Cache-Control', 'no-store')
    if (req.url === '/api/v2/integer/ready') {
      res.end(JSON.stringify({ model: 'netconsole-v2-integer', schema_version: 1, status: 'ready',
        profile: 'persistent-readonly', site_id: '8', launch_id }))
      return
    }
    closeRequests.push([req.method, req.url])
    if (!closeCacheControl) res.removeHeader('Cache-Control')
    res.statusCode = closeStatus
    res.end(JSON.stringify({ site_id: '8', launch_id: closeLaunchId ?? launch_id,
      status: closeStatus === 200 ? 'closed' : 'drain_pending' }))
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  child.stdin.write = line => {
    const command = JSON.parse(line)
    commands.push(command)
    if (commands.length === 1) {
      emit({ event: 'listening', port: server.address().port, site_id: '8', site_choices: ['8'],
        requested_launch_id: command.launch_id, launch_id: command.launch_id,
        runtime_terminal_enabled: true, local_ssh_configuration: true })
    } else if (command.command === 'prepare-runtime-terminal') {
      emit({ event: 'runtime-terminal-prepare', request_id: command.request_id, status: 'prepared', scope: {
        site_id: command.site_id, launch_id: command.launch_id, device_id: command.device_id,
        address_id: command.address_id, role: 'BACKUP', address: '192.0.2.1', protocol: command.protocol,
      } })
    }
  }
  child.stdin.end = () => queueMicrotask(() => {
    emit({ event: 'closed' })
    child.emit('exit', 0, null)
    child.emit('close', 0, null)
  })
  const mockedSpawn = context.mock.method(childProcess, 'spawn', () => child)
  syncBuiltinESMExports()
  try {
    const root = resolve('.')
    const owned = await launchApprovedCatalog({ operatorDirectory: join(root, 'NetConsole-V2-Operator'),
      pythonExecutable: process.execPath, backendSourceRoot: root }, { surface: 'product' })
    const credentials = { username: 'fixture', password: 'synthetic', port: 22 }
    const session = { session_handle: handle, device_id: '9', address_id: '6', role: 'BACKUP',
      address: '192.0.2.1', protocol: 'SSH', state: 'DRAIN_UNCONFIRMED' }
    const receipt = { status: 'unconfirmed', drain: { ...session, site_id: '8', launch_id: owned.launchId } }
    const reply = (status, extra) => emit({ event: 'runtime-terminal-open', request_id: commands.at(-1).request_id,
      status, ...extra })

    const ordinary = await owned.prepareRuntimeTerminal('9', '6', 'SSH')
    const failure = ordinary.provide(credentials)
    reply('failed')
    assert.equal(await failure, 'failed')
    assert.equal(closeRequests.length, 0)

    const pending = await owned.prepareRuntimeTerminal('9', '6', 'TELNET')
    const pendingDrain = pending.provide(credentials)
    reply('unconfirmed', { session })
    assert.deepEqual(await pendingDrain, receipt)

    closeStatus = 200
    closeLaunchId = 'f'.repeat(32)
    const mismatched = await owned.prepareRuntimeTerminal('9', '6', 'SSH')
    const mismatchedDrain = mismatched.useSaved('a'.repeat(64))
    assert.equal(commands.at(-1).command, 'runtime-terminal-use-saved')
    reply('unconfirmed', { session })
    assert.deepEqual(await mismatchedDrain, receipt)

    closeLaunchId = undefined
    closeCacheControl = false
    const uncachedProof = await owned.prepareRuntimeTerminal('9', '6', 'SSH')
    const unverifiedDrain = uncachedProof.useSaved('a'.repeat(64))
    reply('unconfirmed', { session })
    assert.deepEqual(await unverifiedDrain, receipt)

    closeCacheControl = true
    const confirmed = await owned.prepareRuntimeTerminal('9', '6', 'SSH')
    const confirmedDrain = confirmed.useSaved('a'.repeat(64))
    reply('unconfirmed', { session })
    assert.equal(await confirmedDrain, 'failed')
    assert.deepEqual(closeRequests, Array.from({ length: 4 }, () => [
      'DELETE', '/api/v2/integer/terminal/sessions/' + handle + '?site_id=8&requested_launch_id=' + owned.launchId,
    ]))

    const next = await owned.prepareRuntimeTerminal('9', '6', 'SSH')
    const opened = next.provide(credentials)
    const live = { ...session, session_handle: 12, device_id: 9, address_id: 6, state: 'OPEN' }
    reply('opened', { session: live })
    assert.deepEqual(await opened, live)

    const malformed = await owned.prepareRuntimeTerminal('9', '6', 'SSH')
    const rejected = malformed.provide(credentials)
    reply('unconfirmed', { session: { ...session, device_id: 10 } })
    assert.equal((await owned.getBackendStatus()).state, 'failed')
    assert.equal(closeRequests.length, 4)
    child.emit('exit', 1, null)
    assert.equal(await rejected, 'unconfirmed')
  } finally {
    child.emit('close', 0, null)
    mockedSpawn.mock.restore()
    syncBuiltinESMExports()
    child.stdout.end()
    await new Promise(resolve => server.close(resolve))
  }
})

test('Product schema upgrade requires a valid capability and confirmed close', async context => {
  const cases = [
    { name: 'rejects non-boolean upgrade', fields: { config_save_force_schema_upgrade: 'true' } },
    { name: 'rejects simultaneous write and upgrade', fields: { config_save_force_schema_upgrade: true, config_save_force_enabled: true } },
    { name: 'prepares the exact upgrade and confirms the clean close', fields: { config_save_force_schema_upgrade: true }, closed: true },
    { name: 'withholds confirmation without the closed receipt', fields: { config_save_force_schema_upgrade: true }, closed: false },
    { name: 'rejects non-boolean device diagnostic upgrade', fields: { device_diagnostic_schema_upgrade: 'true' } },
    { name: 'prepares the exact device diagnostic upgrade and confirms the clean close',
      fields: { device_diagnostic_schema_upgrade: true }, closed: true,
      method: 'prepareDeviceDiagnosticSchemaUpgrade', capability: 'DEVICE_DIAGNOSTIC_SCHEMA_V1' },
    { name: 'withholds device diagnostic upgrade confirmation without the closed receipt',
      fields: { device_diagnostic_schema_upgrade: true }, closed: false,
      method: 'prepareDeviceDiagnosticSchemaUpgrade', capability: 'DEVICE_DIAGNOSTIC_SCHEMA_V1' },
    { name: 'rejects non-boolean Online MR session upgrade', fields: { mr_online_session_schema_upgrade: 'true' } },
    { name: 'prepares the exact Online MR session upgrade and confirms the clean close',
      fields: { mr_online_session_schema_upgrade: true }, closed: true,
      method: 'prepareMrOnlineSessionSchemaUpgrade', capability: 'MR_ONLINE_SESSION_SCHEMA_V1' },
    { name: 'withholds Online MR session upgrade confirmation without the closed receipt',
      fields: { mr_online_session_schema_upgrade: true }, closed: false,
      method: 'prepareMrOnlineSessionSchemaUpgrade', capability: 'MR_ONLINE_SESSION_SCHEMA_V1' },
    { name: 'rejects non-boolean Syslog reporter role upgrade', fields: { syslog_reporter_role_schema_upgrade: 'true' } },
    { name: 'prepares the exact Syslog reporter role upgrade and confirms the clean close',
      fields: { syslog_reporter_role_schema_upgrade: true }, closed: true,
      method: 'prepareSyslogReporterRoleSchemaUpgrade', capability: 'SYSLOG_REPORTER_ROLE_SCHEMA_V1' },
    { name: 'rejects non-boolean vehicle quality export upgrade', fields: { vehicle_quality_export_schema_upgrade: 'true' } },
    { name: 'prepares vehicle quality export upgrade and confirms clean close',
      fields: { vehicle_quality_export_schema_upgrade: true }, closed: true,
      method: 'prepareVehicleQualityExportSchemaUpgrade', capability: 'VEHICLE_QUALITY_EXPORT_SCHEMA_V1' },
    { name: 'withholds vehicle quality export upgrade confirmation without a closed receipt',
      fields: { vehicle_quality_export_schema_upgrade: true }, closed: false,
      method: 'prepareVehicleQualityExportSchemaUpgrade', capability: 'VEHICLE_QUALITY_EXPORT_SCHEMA_V1' },
    { name: 'rejects non-boolean AC Mesh-Link History upgrade', fields: { ac_mesh_link_history_schema_upgrade: 'true' } },
    { name: 'prepares AC Mesh-Link History upgrade and confirms clean close',
      fields: { ac_mesh_link_history_schema_upgrade: true }, closed: true,
      method: 'prepareAcMeshLinkHistorySchemaUpgrade', capability: 'AC_MESH_LINK_HISTORY_SCHEMA_V1' },
    { name: 'withholds AC Mesh-Link History upgrade confirmation without a closed receipt',
      fields: { ac_mesh_link_history_schema_upgrade: true }, closed: false,
      method: 'prepareAcMeshLinkHistorySchemaUpgrade', capability: 'AC_MESH_LINK_HISTORY_SCHEMA_V1' },
    { name: 'withholds Syslog reporter role upgrade confirmation without the closed receipt',
      fields: { syslog_reporter_role_schema_upgrade: true }, closed: false,
      method: 'prepareSyslogReporterRoleSchemaUpgrade', capability: 'SYSLOG_REPORTER_ROLE_SCHEMA_V1' },
  ]
  for (const { name, fields, closed, method = 'prepareConfigSaveForceSchemaUpgrade',
    capability = 'CONFIG_SAVE_FORCE_SCHEMA_V1' } of cases) {
    await context.test(name, async subtest => {
      const child = new EventEmitter()
      child.stdin = new EventEmitter()
      child.stdout = new PassThrough()
      const emit = message => child.stdout.write(JSON.stringify(message) + '\n')
      const commands = []
      const server = createServer((req, res) => {
        const { session_token, launch_id } = commands[0]
        assert.equal(req.headers['x-netconsole-session'], session_token)
        res.setHeader('Cache-Control', 'no-store')
        res.end(JSON.stringify({ model: 'netconsole-v2-integer', schema_version: 1, status: 'ready',
          profile: 'persistent-readonly', site_id: '8', launch_id }))
      })
      await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
      const root = resolve('.')
      const target = join(root, 'new-backup')
      child.stdin.write = line => {
        const command = JSON.parse(line)
        commands.push(command)
        if (commands.length === 1) {
          emit({ event: 'listening', port: server.address().port, site_id: '8', site_choices: ['8'],
            requested_launch_id: command.launch_id, launch_id: command.launch_id, ...fields })
        } else {
          emit({ event: 'config-schema-prepare', request_id: command.request_id, status: 'prepared', target })
        }
      }
      child.stdin.end = line => {
        const command = JSON.parse(line)
        commands.push(command)
        queueMicrotask(() => {
          if (command.command === 'stop-and-upgrade-config-schema') {
            emit({ event: 'config-schema-upgrade', request_id: command.request_id, status: 'upgraded' })
          }
          if (closed) emit({ event: 'closed' })
          child.emit('exit', 0, null)
          child.emit('close', 0, null)
        })
      }
      const mockedSpawn = subtest.mock.method(childProcess, 'spawn', () => child)
      syncBuiltinESMExports()
      try {
        const launching = launchApprovedCatalog({ operatorDirectory: join(root, 'NetConsole-V2-Operator'),
          pythonExecutable: process.execPath, backendSourceRoot: root }, { surface: 'product' })
        if (closed === undefined) {
          await assert.rejects(launching, error => error.childClosed && /start unconfirmed/.test(error.message))
          return
        }
        const owned = await launching
        assert.equal(owned.prepareConfigSaveForce, undefined)
        assert.equal(owned.prepareConfigSchemaUpgrade, undefined)
        const prepared = await owned[method](root)
        const prepareId = commands[1].request_id
        const launchId = commands[0].launch_id
        assert.match(prepareId, /^[0-9a-f]{32}$/)
        assert.deepEqual(commands[1], { command: 'prepare-config-schema-upgrade', request_id: prepareId,
          site_id: '8', launch_id: launchId, backup_parent: root, capability })
        assert.equal(prepared.target, target)
        assert.equal(owned.configSchemaUpgradeConfirmed, false)
        const result = prepared.run()
        assert.equal(await prepared.run(), 'failed')
        assert.equal(await result, closed ? 'upgraded' : 'unconfirmed')
        const stopId = commands[2].request_id
        assert.match(stopId, /^[0-9a-f]{32}$/)
        assert.notEqual(stopId, prepareId)
        assert.deepEqual(commands[2], { command: 'stop-and-upgrade-config-schema', request_id: stopId,
          prepare_id: prepareId, site_id: '8', launch_id: launchId })
        assert.equal(commands.length, 3)
        assert.equal(owned.configSchemaUpgradeConfirmed, closed)
      } finally {
        mockedSpawn.mock.restore()
        syncBuiltinESMExports()
        child.stdout.end()
        await new Promise(resolve => server.close(resolve))
      }
    })
  }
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
  // This tests path-shape approval, not the installed Windows executable.
  // Use absolute native paths on the test OS; a C:/ path is relative on POSIX.
  const operatorDirectory = resolve('approved', 'NetConsole-V2-Operator')
  const backendExecutable = resolve('approved', 'resources', 'backend', 'NetConsoleBackend.exe')
  assert.deepEqual(validateCatalogApproval({operatorDirectory, backendExecutable}), {
    operatorDirectory, backendExecutable,
  })
  assert.throws(() => validateCatalogApproval({operatorDirectory, backendExecutable:'relative.exe'}), /unavailable/)
  assert.throws(() => validateCatalogApproval({
    operatorDirectory, backendExecutable, pythonExecutable:resolve('untrusted','python.exe'),
  }), /unsupported capability/)
})

test('Backend Build ID belongs to the currently authenticated packaged Product child', async t => {
  const version = '1.6.0-dev.0'
  const commit = 'a'.repeat(40)
  const build = { version, commit, dirty: true }
  const unknown = { status: 'UNKNOWN' }
  const verified = { status: 'VERIFIED', buildId: version + '+' + commit + '-dirty', version, commit }
  const cases = [
    { name: 'packaged build', announcement: build, expected: verified },
    { name: 'missing build', announcement: undefined, expected: unknown },
    { name: 'extra identity field', announcement: { ...build, renderer_commit: 'b'.repeat(40) }, expected: unknown },
    { name: 'invalid version', announcement: { ...build, version: 'invalid' }, expected: unknown },
    { name: 'invalid SHA', announcement: { ...build, commit: commit.slice(0, 8) }, expected: unknown },
    { name: 'invalid dirty', announcement: { ...build, dirty: 1 }, expected: unknown },
    { name: 'source product', announcement: build, source: true, expected: unknown },
    { name: 'stopped copy', announcement: build, copy: true, expected: unknown },
  ]
  for (const { name, announcement, expected, source, copy } of cases) {
    await t.test(name, async context => {
      let initial
      let ready = true
      const child = new EventEmitter()
      child.stdin = new EventEmitter()
      child.stdout = new PassThrough()
      const emit = event => child.stdout.write(JSON.stringify(event) + '\n')
      const copyFields = copy ? { stopped_copy_readonly: true } : {}
      child.stdin.write = line => {
        initial = JSON.parse(line)
        emit({ event: 'listening', port: 30001, site_id: '8', site_choices: ['8'],
          requested_launch_id: initial.launch_id, launch_id: initial.launch_id, backend_build: announcement, ...copyFields })
      }
      const fetch = context.mock.method(globalThis, 'fetch', async (url, options) => {
        assert.equal(url, 'http://127.0.0.1:30001/api/v2/integer/ready')
        assert.equal(options.headers['X-NetConsole-Session'], initial.session_token)
        return new Response(JSON.stringify({ model: 'netconsole-v2-integer', schema_version: 1, status: 'ready',
          profile: 'persistent-readonly', site_id: '8', launch_id: ready ? initial.launch_id : 'e'.repeat(32),
          ...copyFields }), { headers: { 'Cache-Control': 'no-store' } })
      })
      const spawnProcess = context.mock.method(childProcess, 'spawn', () => child)
      syncBuiltinESMExports()
      try {
        const operatorDirectory = resolve('NetConsole-V2-Operator')
        const approved = source
          ? { operatorDirectory, pythonExecutable: process.execPath, backendSourceRoot: resolve('.') }
          : { operatorDirectory, backendExecutable: resolve('NetConsoleBackend.exe') }
        const owned = await launchApprovedCatalog(approved, { surface: 'product',
          ...(copy ? { copyReaderDigest: 'a'.repeat(64) } : {}) })
        assert.deepEqual(await owned.getBackendBuild(), expected)
        ready = false
        assert.deepEqual(await owned.getBackendBuild(), unknown)
        ready = true
        assert.deepEqual(await owned.getBackendBuild(), expected)
        child.emit(copy ? 'close' : 'exit', 7, null)
        const checks = fetch.mock.callCount()
        assert.deepEqual(await owned.getBackendBuild(), unknown)
        assert.equal(fetch.mock.callCount(), checks)
      } finally {
        spawnProcess.mock.restore()
        syncBuiltinESMExports()
        child.stdout.end()
      }
    })
  }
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
  await assert.rejects(shutdown.close(), error => error.childExited === false && /close unconfirmed/.test(error.message))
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
    await assert.rejects(close, error => error.childExited === true && /close unconfirmed/.test(error.message))
    await assert.rejects(shutdown.close(), error => error.childExited === true)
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

test('owned product announcement binds the effective ID to the fresh private parent challenge', () => {
  const parentChallenge = 'a'.repeat(32)
  const ticketLaunch = 'b'.repeat(32)
  assert.equal(resolveCatalogListeningLaunchId('product', parentChallenge, {
    event: 'listening', requested_launch_id: parentChallenge, launch_id: ticketLaunch,
  }), ticketLaunch)
  assert.equal(resolveCatalogListeningLaunchId('product', parentChallenge, {
    event: 'listening', requested_launch_id: parentChallenge, launch_id: parentChallenge,
  }), parentChallenge)
  for (const bad of [
    {}, { launch_id: ticketLaunch }, { requested_launch_id: parentChallenge },
    { requested_launch_id: 'c'.repeat(32), launch_id: ticketLaunch },
    { requested_launch_id: parentChallenge, launch_id: ticketLaunch.toUpperCase() },
    { requested_launch_id: parentChallenge, launch_id: 'b'.repeat(31) },
    { requested_launch_id: parentChallenge, launch_id: 123 },
    { requested_launch_id: parentChallenge, launch_id: ticketLaunch + '\n' },
  ]) assert.throws(() => resolveCatalogListeningLaunchId('product', parentChallenge, bad), /launch handoff/)
})

test('ordinary Catalog never replaces its random launch identity', () => {
  const parentChallenge = 'a'.repeat(32)
  assert.equal(resolveCatalogListeningLaunchId('catalog', parentChallenge, { event: 'listening' }), parentChallenge)
  for (const unexpected of [{ launch_id: 'b'.repeat(32) }, { requested_launch_id: parentChallenge }]) {
    assert.throws(() => resolveCatalogListeningLaunchId('catalog', parentChallenge, unexpected), /launch handoff/)
  }
  assert.throws(() => resolveCatalogListeningLaunchId('catalog', 'arbitrary-string', {}), /requested launch identity/)
})

test('authenticated ready response must match the effective child launch, never the parent challenge', async () => {
  const parentChallenge = 'a'.repeat(32)
  const effective = resolveCatalogListeningLaunchId('product', parentChallenge, {
    requested_launch_id: parentChallenge, launch_id: 'e'.repeat(32),
  })
  const config = { token: 'synthetic-ticket-session', siteId: '9007199254740993' }
  let reported = effective
  const server = createServer((req, res) => {
    assert.equal(req.url, '/api/v2/integer/ready')
    if (req.headers['x-netconsole-session'] !== config.token) return res.writeHead(401).end()
    res.setHeader('Cache-Control', 'no-store')
    res.end(JSON.stringify({ model: 'netconsole-v2-integer', schema_version: 1, status: 'ready',
      profile: 'persistent-readonly', site_id: config.siteId, launch_id: reported }))
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    const port = server.address().port
    assert.equal(await confirmCatalogReadiness({ ...config, port, launchId: effective }), `http://127.0.0.1:${port}`)
    reported = parentChallenge
    await assert.rejects(confirmCatalogReadiness({ ...config, port, launchId: effective }), /scope mismatch/)
  } finally { await new Promise(resolve => server.close(resolve)) }
})

// Exercise the real parent process/pipe/HTTP and action code using an owned
// synthetic executable on POSIX. No field data, Python approval or grant is
// synthesized by this fixture; Windows unit tests cover the same wire cases.
test('owned product launch and Static/AP actions carry only the authenticated effective child ID', {
  skip: process.platform === 'win32' || /\s/u.test(process.execPath),
}, async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-launch-binding-'))
  const executable = join(root, 'synthetic-backend.mjs')
  const effective = 'e'.repeat(32)
  const callerChoice = 'c'.repeat(32)
  const siteId = '9007199254740993'
  await writeFile(executable, `#!${process.execPath}
import {createServer} from 'node:http'
import {createInterface} from 'node:readline'
const effective = '${effective}'
const siteId = '${siteId}'
const scope = {site_id:siteId, launch_id:effective, ac_id:'1', fit_ap_id:'3', address_id:'4', role:'PRIMARY',
  address:'127.0.0.1', source_id:'1', generation_id:'2', controller_local_id:'8', target_local_id:'9'}
const switchScope = {site_id:siteId, launch_id:effective, device_id:'7', address_id:'6', role:'PRIMARY',
  address:'127.0.0.1', source_id:'1', generation_id:'2', local_device_id:'10'}
const switchPortScope = {...switchScope}
let switchAccepted = false
let switchDispatch
let switchCollected = false
let switchPortAccepted = false
let switchPortDispatch
let switchPortCollected = false
let credentialAccepted = false
let dispatchId
let collected = false
let apExported = false
let imported = false
const importPreview = {site_id:'2',display_name:'Synthetic new site',filename:'Static.json',snapshot_schema:4,
  snapshot_sha256:'a'.repeat(64),has_syslog_settings:true,organizations:1,devices:3,management_addresses:3,
  ports:1,fit_ap_ac:1,rail_segments:1,fit_ap_segments:1,vehicles:0}
const emit = event => process.stdout.write(JSON.stringify(event) + '\\n')
const input = createInterface({input: process.stdin})
let first
let server
const watchdog = setTimeout(() => { process.exitCode = 2; input.close(); server?.closeAllConnections(); server?.close() }, 5000)
input.on('line', line => {
  const value = JSON.parse(line)
  if (!first) {
    first = value
    if (first.launch_id === '${callerChoice}' || !/^[0-9a-f]{32}$/.test(first.launch_id)) return process.exitCode = 2
    server = createServer((req, res) => {
      if (req.url.startsWith('/api/v2/integer/catalog/switch-port-inventory/collect?')) {
        const query = new URL(req.url, 'http://127.0.0.1').searchParams
        if (!switchPortAccepted || switchPortCollected || req.method !== 'POST' || req.headers['x-netconsole-session'] !== first.session_token
            || req.headers['x-netconsole-switch-port-request'] !== switchPortDispatch
            || req.headers['x-netconsole-switch-request'] !== undefined
            || query.get('site_id') !== siteId || query.get('requested_launch_id') !== effective
            || query.get('device_id') !== '7' || query.get('address_id') !== '6' || query.size !== 4) {
          res.writeHead(403).end(); return
        }
        switchPortCollected = true
        res.setHeader('Cache-Control', 'no-store')
        res.end(JSON.stringify({site_id:siteId,launch_id:effective,device_id:'7',address_id:'6',status:'observed',count:2,task_id:'103',session_id:'203'}))
        return
      }
      if (req.url.startsWith('/api/v2/integer/catalog/switch-lldp/collect?')) {
        const query = new URL(req.url, 'http://127.0.0.1').searchParams
        if (!switchAccepted || switchCollected || req.method !== 'POST' || req.headers['x-netconsole-session'] !== first.session_token
            || req.headers['x-netconsole-switch-request'] !== switchDispatch || switchDispatch === dispatchId
            || query.get('site_id') !== siteId || query.get('requested_launch_id') !== effective
            || query.get('device_id') !== '7' || query.get('address_id') !== '6' || query.size !== 4) {
          res.writeHead(403).end(); return
        }
        switchCollected = true
        res.setHeader('Cache-Control', 'no-store')
        res.end(JSON.stringify({site_id:siteId,launch_id:effective,device_id:'7',address_id:'6',status:'observed',count:1,task_id:'101',session_id:'201'}))
        return
      }
      if (req.url.startsWith('/api/v2/integer/catalog/fit-ap-optical/collect?')) {
        const query = new URL(req.url, 'http://127.0.0.1').searchParams
        if (!credentialAccepted || collected || req.method !== 'POST' || req.headers['x-netconsole-session'] !== first.session_token
            || req.headers['x-netconsole-optical-request'] !== dispatchId
            || query.get('site_id') !== siteId || query.get('requested_launch_id') !== effective
            || query.get('fit_ap_id') !== '3' || query.get('address_id') !== '4' || query.size !== 4) {
          res.writeHead(403).end(); return
        }
        collected = true
        res.setHeader('Cache-Control', 'no-store')
        res.end(JSON.stringify({site_id:siteId,launch_id:effective,status:'observed',count:1,task_id:'102',session_id:'202'}))
        return
      }
      if (req.url.startsWith('/api/v2/integer/collection-tasks/')) {
        const parsed = new URL(req.url, 'http://127.0.0.1')
        const taskId = parsed.pathname.split('/').pop()
        if (parsed.searchParams.get('site_id') !== siteId || parsed.searchParams.get('requested_launch_id') !== effective
            || !['101', '102', '103'].includes(taskId)) {
          res.writeHead(403).end(); return
        }
        res.setHeader('Cache-Control', 'no-store')
        res.end(JSON.stringify({site_id:siteId,launch_id:effective,task_id:taskId,session_id:taskId === '101' ? '201' : taskId === '103' ? '203' : '202',
          operation:taskId === '101' ? 'SWITCH_LLDP' : taskId === '103' ? 'SWITCH_PORT_INVENTORY' : 'FIT_AP_OPTICAL',
          state:'COMPLETED',outcome:'OBSERVED',fact_count:taskId === '103' ? 2 : 1,completed_at_ns:'1'}))
        return
      }
      if (req.url.startsWith('/api/v2/integer/collection-history/')) {
        const parsed = new URL(req.url, 'http://127.0.0.1')
        const taskId = parsed.pathname.split('/')[5]
        if (parsed.searchParams.get('site_id') !== siteId || parsed.searchParams.get('requested_launch_id') !== effective
            || !['101', '102', '103'].includes(taskId)) {
          res.writeHead(403).end(); return
        }
        res.setHeader('Cache-Control', 'no-store')
        res.end('raw-evidence')
        return
      }
      if (req.url.startsWith('/api/v2/integer/collection-history?')) {
        const parsed = new URL(req.url, 'http://127.0.0.1')
        const taskId = parsed.searchParams.get('operation') === 'SWITCH_LLDP' ? '101'
          : parsed.searchParams.get('operation') === 'SWITCH_PORT_INVENTORY' ? '103' : '102'
        if (parsed.searchParams.get('site_id') !== siteId || parsed.searchParams.get('requested_launch_id') !== effective
            || parsed.searchParams.get('device_id') !== (taskId === '101' || taskId === '103' ? '7' : '3')
            || parsed.searchParams.get('address_id') !== (taskId === '101' || taskId === '103' ? '6' : '4')) {
          res.writeHead(403).end(); return
        }
        res.setHeader('Cache-Control', 'no-store')
        res.end(JSON.stringify({site_id:siteId,launch_id:effective,evidence:'COMMITTED_RAW_AND_CURRENT_INDEX',items:[{
          task_id:taskId,session_id:taskId === '101' ? '201' : taskId === '103' ? '203' : '202',
          outcome:'OBSERVED',fact_count:taskId === '103' ? 2 : 1,
        }]}))
        return
      }
      if (req.url !== '/api/v2/integer/ready' || req.headers['x-netconsole-session'] !== first.session_token) {
        res.writeHead(401).end(); return
      }
      res.setHeader('Cache-Control', 'no-store')
      res.end(JSON.stringify({model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',site_id:siteId,launch_id:effective}))
    })
    server.listen(0, '127.0.0.1', () => emit({event:'listening',port:server.address().port,site_id:siteId,
       site_choices:[siteId],requested_launch_id:first.launch_id,launch_id:effective,export_directory:process.cwd(),trackside_ap_export:true,stopped_site_copy_target:process.cwd(),fit_ap_credential_scope:scope,switch_lldp_credential_scope:switchScope,switch_port_inventory_credential_scope:switchPortScope,
      import_site_id:importPreview.site_id,import_preview:importPreview}))
  } else if (value.command === 'export-static') {
    emit({event:'static-export',request_id:value.request_id,status:value.launch_id === effective && value.site_id === siteId ? 'saved' : 'failed'})
  } else if (value.command === 'export-trackside-ap') {
    const valid = value.launch_id === effective && value.site_id === siteId
      && /^[0-9a-f]{32}$/.test(value.request_id) && value.filename === 'Trackside.xlsx'
      && Object.keys(value).sort().join(',') === 'command,filename,launch_id,request_id,site_id'
    emit({event:'trackside-ap-export', request_id:value.request_id, status:valid ? (apExported ? 'exists' : 'saved') : 'failed'})
    if (valid) apExported = true
  } else if (value.command === 'import-static') {
    const valid = value.launch_id === effective && value.site_id === siteId
      && /^[0-9a-f]{32}$/.test(value.request_id)
      && Object.keys(value).sort().join(',') === 'command,launch_id,request_id,site_id'
    emit({event:'static-import',request_id:value.request_id,status:valid ? (imported ? 'exists' : 'imported') : 'failed'})
    if (valid) imported = true
  } else if (value.command === 'provide-fit-ap-credential') {
    credentialAccepted = !credentialAccepted && JSON.stringify(value.scope) === JSON.stringify(scope)
      && value.username === 'fixture' && value.password === 'synthetic-secret' && value.port === 22
    if (credentialAccepted) dispatchId = value.request_id
    emit({event:'fit-ap-credential',request_id:value.request_id,status:credentialAccepted ? 'accepted' : 'failed'})
  } else if (value.command === 'provide-switch-lldp-credential') {
    switchAccepted = !switchAccepted && JSON.stringify(value.scope) === JSON.stringify(switchScope)
      && value.username === 'switch-fixture' && value.password === 'synthetic-switch-secret' && value.port === 22
    if (switchAccepted) switchDispatch = value.request_id
    emit({event:'switch-lldp-credential',request_id:value.request_id,status:switchAccepted ? 'accepted' : 'failed'})
  } else if (value.command === 'provide-switch-port-inventory-credential') {
    switchPortAccepted = !switchPortAccepted && JSON.stringify(value.scope) === JSON.stringify(switchPortScope)
      && value.username === 'switch-port-fixture' && value.password === 'synthetic-switch-port-secret' && value.port === 22
    if (switchPortAccepted) switchPortDispatch = value.request_id
    emit({event:'switch-port-inventory-credential',request_id:value.request_id,status:switchPortAccepted ? 'accepted' : 'failed'})
  } else if (value.command === 'stop-and-copy-site') {
    const valid = value.launch_id === effective && value.site_id === siteId
      && /^[0-9a-f]{32}$/.test(value.request_id)
      && Object.keys(value).sort().join(',') === 'command,launch_id,request_id,site_id'
    clearTimeout(watchdog)
    input.close()
    server.close(() => {
      emit({event:'stopped-site-copy',request_id:value.request_id,status:valid ? 'saved' : 'failed'})
      emit({event:'closed'})
    })
    server.closeAllConnections()
  } else if (value.command === 'shutdown') {
    clearTimeout(watchdog)
    input.close()
    server.close(() => emit({event:'closed'}))
    server.closeAllConnections()
  }
})
`, { mode: 0o700 })
  let owned
  try {
    owned = await launchApprovedCatalog({
      operatorDirectory: join(root, 'NetConsole-V2-Operator'), pythonExecutable: executable, backendSourceRoot: root,
    }, { surface: 'product', timeoutMs: 3000, launchId: callerChoice })
    assert.equal(owned.launchId, effective)
    assert.equal(owned.siteId, siteId)
    assert.deepEqual(await owned.getBackendStatus(), { state: 'ready', baseUrl: owned.baseUrl })
    const statuses = []
    const unsubscribe = owned.onBackendStatusChanged(value => statuses.push(value))
    assert.equal(await owned.exportStaticSnapshot('synthetic.json'), 'saved')
    assert.equal(owned.importSiteId, '2')
    assert.equal(owned.importPreview.display_name, 'Synthetic new site')
    assert.equal(owned.importPreview.devices, 3)
    assert.equal(owned.importPreview.snapshot_sha256, 'a'.repeat(64))
    assert.ok(Object.isFrozen(owned.importPreview))
    assert.equal(await owned.importStaticSnapshot(), 'imported')
    assert.equal(await owned.importStaticSnapshot(), 'exists')
    assert.equal(await owned.exportTracksideApWorkbook('../outside.xlsx'), 'failed')
    assert.equal(await owned.exportTracksideApWorkbook('CON.xlsx'), 'failed')
    assert.equal(await owned.exportTracksideApWorkbook('Trackside.xlsx'), 'saved')
    assert.equal(await owned.exportTracksideApWorkbook('Trackside.xlsx'), 'exists')
    assert.equal(await owned.collectFitApOptical(), 'failed')
    assert.equal(owned.fitApCredentialScope.site_id, siteId)
    assert.equal(await owned.provideFitApCredential({ username:'fixture', password:'synthetic-secret', port:22 }), 'accepted')
    assert.equal(await owned.provideFitApCredential({ username:'fixture', password:'synthetic-secret', port:22 }), 'failed')
    assert.equal(await owned.collectSwitchLldp(), 'failed')
    assert.equal(owned.switchCredentialScope.device_id, '7')
    assert.equal(await owned.provideSwitchCredential({ username:'switch-fixture', password:'synthetic-switch-secret', port:22 }), 'accepted')
    assert.equal(await owned.provideSwitchCredential({ username:'switch-fixture', password:'synthetic-switch-secret', port:22 }), 'failed')
    assert.deepEqual(await owned.collectSwitchLldp(), {site_id:siteId,launch_id:effective,device_id:'7',address_id:'6',status:'observed',count:1,task_id:'101',session_id:'201'})
    assert.equal(await owned.collectSwitchLldp(), 'failed')
    assert.equal(owned.switchPortInventoryCredentialScope.device_id, '7')
    assert.equal(await owned.provideSwitchPortInventoryCredential({ username:'switch-port-fixture', password:'synthetic-switch-port-secret', port:22 }), 'accepted')
    assert.equal(await owned.provideSwitchPortInventoryCredential({ username:'switch-port-fixture', password:'synthetic-switch-port-secret', port:22 }), 'failed')
    assert.deepEqual(await owned.collectSwitchPortInventory(), {site_id:siteId,launch_id:effective,device_id:'7',address_id:'6',status:'observed',count:2,task_id:'103',session_id:'203'})
    assert.equal(await owned.collectSwitchPortInventory(), 'failed')
    assert.deepEqual(await owned.collectFitApOptical(), {site_id:siteId,launch_id:effective,status:'observed',count:1,task_id:'102',session_id:'202'})
    assert.equal(await owned.collectFitApOptical(), 'failed')
    assert.equal(owned.stoppedSiteCopyTarget, root)
    assert.equal(await owned.copyStoppedSite(), 'saved')
    assert.equal(await owned.copyStoppedSite(), 'failed')
    await owned.close()
    assert.deepEqual(statuses, [{ state: 'stopped' }])
    assert.deepEqual(await owned.getBackendStatus(), { state: 'stopped' })
    unsubscribe()
  } finally {
    await owned?.close()
    await unlink(executable)
    await rmdir(root)
  }
})

test('exact optical credential scope and command reject widening or hidden fields', () => {
  const scope = { site_id:'8', launch_id:'a'.repeat(32), ac_id:'1', fit_ap_id:'3', address_id:'4',
    source_id:'1', generation_id:'2', controller_local_id:'8', target_local_id:'9', role:'PRIMARY', address:'127.0.0.1' }
  assert.deepEqual(validateFitApCredentialScope(scope, '8', scope.launch_id), scope)
  assert.throws(() => validateFitApCredentialScope({...scope, role:'other'}, '8', scope.launch_id), /Invalid/)
  assert.throws(() => validateFitApCredentialScope({...scope, address:'<script>'}, '8', scope.launch_id), /Invalid/)
  assert.throws(() => validateFitApCredentialScope(scope, '9', scope.launch_id), /Invalid/)
  const request = JSON.parse(buildFitApCredentialCommand(scope, 'b'.repeat(32), { username:'fixture', password:'secret', port:22 }))
  assert.equal(request.scope.site_id, '8')
  assert.throws(() => buildFitApCredentialCommand(scope, 'b'.repeat(32), { username:'fixture', password:'secret', port:22, command:'arbitrary' }), /Invalid/)
})

test('AC resource wire uses its own scope, endpoint, header and Tasks/History operation', async () => {
  const scope = { site_id:'8', launch_id:'a'.repeat(32), ac_id:'1', address_id:'4',
    source_id:'1', generation_id:'2', role:'PRIMARY', address:'127.0.0.1' }
  assert.deepEqual(validateFitApCredentialScope(scope, '8', scope.launch_id, 'ac-fit-ap-resources'), scope)
  const credential = JSON.parse(buildFitApCredentialCommand(scope, 'b'.repeat(32), {
    username:'fixture', password:'secret', port:22,
  }, 'ac-fit-ap-resources'))
  assert.equal(credential.command, 'provide-ac-fit-ap-resources-credential')
  assert.equal(credential.scope.ac_id, '1')
  assert.throws(() => validateFitApCredentialScope({ ...scope, fit_ap_id:'3' }, '8', scope.launch_id, 'ac-fit-ap-resources'), /Invalid/)

  const response = (value) => {
    const bytes = Buffer.from(JSON.stringify(value))
    let sent = false
    return {
      ok: true,
      headers: { get: name => name.toLowerCase() === 'cache-control' ? 'no-store' : null },
      body: { getReader: () => ({
        read: async () => sent ? { done: true } : (sent = true, { done: false, value: new Uint8Array(bytes) }),
        cancel: async () => undefined,
      }) },
    }
  }
  const task = { site_id:'8', launch_id:scope.launch_id, task_id:'42', operation:'AC_FIT_AP_RESOURCES',
    state:'COMPLETED', outcome:'OBSERVED', fact_count:3 }
  const history = { evidence:'COMMITTED_RAW_AND_CURRENT_INDEX', items:[{ task_id:'42', outcome:'OBSERVED', fact_count:3 }] }
  const calls = []
  const result = await collectApprovedFitApOptical('http://127.0.0.1:43123', 'token', scope, 'c'.repeat(32), async (url, init) => {
    calls.push({ url: String(url), init })
    if (calls.length === 1) return response({ site_id:'8', launch_id:scope.launch_id, ac_id:'1', address_id:'4', task_id:'42', status:'observed', count:3 })
    if (calls.length === 2) return response(task)
    if (calls.length === 3) return response(history)
    return { ok:true, headers:{ get: name => name.toLowerCase() === 'cache-control' ? 'no-store' : null }, arrayBuffer:async () => new ArrayBuffer(1) }
  }, 'ac-fit-ap-resources')
  assert.equal(result.status, 'observed')
  const collect = new URL(calls[0].url)
  assert.equal(collect.pathname, '/api/v2/integer/catalog/ac-fit-ap-resources/collect')
  assert.deepEqual(Object.fromEntries(collect.searchParams), {
    site_id:'8', requested_launch_id:scope.launch_id, ac_id:'1', address_id:'4',
  })
  assert.equal(calls[0].init.headers['X-NetConsole-AC-Resource-Request'], 'c'.repeat(32))
  const indexed = new URL(calls[2].url)
  assert.equal(indexed.searchParams.get('operation'), 'AC_FIT_AP_RESOURCES')
  assert.equal(indexed.searchParams.get('device_id'), '1')
})

test('switch port inventory wire uses its independent endpoint, header and Tasks/History operation', async () => {
  const scope = { site_id:'8', launch_id:'a'.repeat(32), device_id:'7', address_id:'6',
    source_id:'1', generation_id:'2', local_device_id:'10', role:'PRIMARY', address:'127.0.0.1' }
  assert.deepEqual(validateFitApCredentialScope(scope, '8', scope.launch_id, 'switch-port-inventory'), scope)
  const credential = JSON.parse(buildFitApCredentialCommand(scope, 'b'.repeat(32), {
    username:'fixture', password:'secret', port:22,
  }, 'switch-port-inventory'))
  assert.equal(credential.command, 'provide-switch-port-inventory-credential')

  const response = value => {
    const bytes = Buffer.from(JSON.stringify(value))
    let sent = false
    return {
      ok: true,
      headers: { get: name => name.toLowerCase() === 'cache-control' ? 'no-store' : null },
      body: { getReader: () => ({
        read: async () => sent ? { done: true } : (sent = true, { done: false, value: new Uint8Array(bytes) }),
        cancel: async () => undefined,
      }) },
    }
  }
  const calls = []
  const result = await collectApprovedFitApOptical('http://127.0.0.1:43123', 'token', scope, 'c'.repeat(32), async (url, init) => {
    calls.push({ url: String(url), init })
    if (calls.length === 1) return response({ site_id:'8', launch_id:scope.launch_id, device_id:'7', address_id:'6', task_id:'42', status:'observed', count:3 })
    if (calls.length === 2) return response({ site_id:'8', launch_id:scope.launch_id, task_id:'42', operation:'SWITCH_PORT_INVENTORY', state:'COMPLETED', outcome:'OBSERVED', fact_count:3 })
    if (calls.length === 3) return response({ evidence:'COMMITTED_RAW_AND_CURRENT_INDEX', items:[{ task_id:'42', outcome:'OBSERVED', fact_count:3 }] })
    return { ok:true, headers:{ get: name => name.toLowerCase() === 'cache-control' ? 'no-store' : null }, arrayBuffer:async () => new ArrayBuffer(1) }
  }, 'switch-port-inventory')
  assert.equal(result.status, 'observed')
  const collect = new URL(calls[0].url)
  assert.equal(collect.pathname, '/api/v2/integer/catalog/switch-port-inventory/collect')
  assert.deepEqual(Object.fromEntries(collect.searchParams), {
    site_id:'8', requested_launch_id:scope.launch_id, device_id:'7', address_id:'6',
  })
  assert.equal(calls[0].init.headers['X-NetConsole-Switch-Port-Request'], 'c'.repeat(32))
  assert.equal(calls[0].init.headers['X-NetConsole-Switch-Request'], undefined)
  const indexed = new URL(calls[2].url)
  assert.equal(indexed.searchParams.get('operation'), 'SWITCH_PORT_INVENTORY')
  assert.equal(indexed.searchParams.get('device_id'), '7')
})

test('device diagnostic batch stops after an unconfirmed HTTP dispatch', async context => {
  const baseUrl = 'http://127.0.0.1:43123'
  const dispatch = 'c'.repeat(32)
  const targets = [{ device_id: '7', address_id: '6' }, { device_id: '7', address_id: '8' }]
  const scope = { ...targets[0], site_id: '8', launch_id: 'a'.repeat(32),
    source_id: '1', generation_id: '2', local_device_id: '10', role: 'PRIMARY', address: '192.0.2.1' }
  const reply = (body, response = {}) => Response.json(body, { headers: { 'cache-control': 'no-store' }, ...response })

  for (const [name, response] of [
    ['HTTP 503 after POST', { status: 503 }],
    ['successful HTTP missing no-store', { headers: {} }],
  ]) {
    await context.test(name, async () => {
      const calls = []
      const fetchImpl = async (value, options) => {
        const url = new URL(value)
        calls.push(url.searchParams.get('address_id'))
        assert.equal(options.method, 'POST')
        return reply({}, response)
      }
      const result = await runDeviceDiagnosticBatch(targets, target => collectApprovedFitApOptical(
        baseUrl, 'fixture', { ...scope, ...target }, dispatch, fetchImpl, 'device-diagnostic',
      ))
      assert.deepEqual(result, { status: 'unconfirmed', items: [
        { ...targets[0], status: 'unconfirmed' }, { ...targets[1], status: 'not_submitted' },
      ] })
      assert.deepEqual(calls, ['6'])
      assert.deepEqual(await collectApprovedFitApOptical(
        baseUrl, 'fixture', scope, dispatch, fetchImpl, 'switch-lldp',
      ), { status: 'failed' })
    })
  }

  const refuseFetch = () => assert.fail('Rejected diagnostic must not dispatch a POST')
  assert.deepEqual(await requestDeviceDiagnosticBatch({ targets }, () => false, refuseFetch, refuseFetch),
    { status: 'failed', items: [] })
  await assert.rejects(collectApprovedFitApOptical(
    baseUrl, 'fixture', scope, 'invalid', refuseFetch, 'device-diagnostic',
  ), /Invalid owned collection origin/)

  const failed = { ...targets[0], site_id: scope.site_id, launch_id: scope.launch_id,
    task_id: '42', session_id: '43', status: 'failed', count: null, raw_receipt_sha256: null }
  const terminal = { task_id: failed.task_id, session_id: failed.session_id, outcome: 'FAILED',
    fact_count: null, raw_receipt_sha256: null }
  const calls = []
  const result = await collectApprovedFitApOptical(baseUrl, 'fixture', scope, dispatch, async value => {
    const { pathname } = new URL(value)
    calls.push(pathname)
    if (pathname.endsWith('/collect')) return reply(failed)
    if (pathname.endsWith('/42')) return reply({ ...terminal, site_id: scope.site_id, launch_id: scope.launch_id,
      operation: 'DEVICE_DIAGNOSTIC', state: 'FAILED' })
    return reply({ evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [terminal] })
  }, 'device-diagnostic')
  assert.deepEqual(result, failed)
  assert.deepEqual(calls, ['/api/v2/integer/catalog/device-diagnostic/collect',
    '/api/v2/integer/collection-tasks/42', '/api/v2/integer/collection-history'])
})

test('device diagnostic confirms the observed software-version fact count against Tasks, History and Raw', async () => {
  const target = { device_id: '7', address_id: '6' }
  const scope = { ...target, site_id: '8', launch_id: 'a'.repeat(32),
    source_id: '1', generation_id: '2', local_device_id: '10', role: 'PRIMARY', address: '192.0.2.1' }
  const receipt = 'd'.repeat(64)
  const calls = []
  const reply = body => Response.json(body, { headers: { 'cache-control': 'no-store' } })
  const fetchImpl = async (value, options) => {
    const url = new URL(value)
    calls.push({ url, options })
    if (url.pathname.endsWith('/device-diagnostic/collect')) return reply({
      site_id: scope.site_id, launch_id: scope.launch_id, device_id: scope.device_id, address_id: scope.address_id,
      task_id: '42', session_id: '43', status: 'observed', count: 1, raw_receipt_sha256: receipt,
    })
    if (url.pathname.endsWith('/collection-tasks/42')) return reply({
      site_id: scope.site_id, launch_id: scope.launch_id, task_id: '42', session_id: '43',
      operation: 'DEVICE_DIAGNOSTIC', state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 1,
    })
    if (url.pathname.endsWith('/collection-history')) return reply({
      evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX',
      items: [{ task_id: '42', session_id: '43', outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: receipt }],
    })
    return new Response('diagnostic Raw', { headers: {
      'cache-control': 'no-store', 'x-netconsole-raw-receipt-sha256': receipt,
    } })
  }

  const result = await runDeviceDiagnosticBatch([target], () => collectApprovedFitApOptical(
    'http://127.0.0.1:43123', 'token', scope, 'c'.repeat(32), fetchImpl, 'device-diagnostic',
  ))

  assert.equal(result.status, 'completed')
  assert.equal(result.items[0].status, 'observed')
  assert.equal(result.items[0].count, 1)
  assert.equal(calls.length, 4)
  assert.ok(calls.every(call => call.options.headers['X-NetConsole-Session'] === 'token'))
})

test('credential IPC sender must be the exact live isolated modal main frame and fixed document', () => {
  const url = 'data:text/html,fixture'
  const frame = {url}
  const webContents = {mainFrame:frame}
  let closed = false
  const modal = {webContents,isDestroyed:()=>closed}
  assert.equal(isTrustedFitApPromptSender({sender:webContents,senderFrame:frame}, modal, url), true)
  assert.equal(isTrustedFitApPromptSender({sender:{},senderFrame:frame}, modal, url), false)
  assert.equal(isTrustedFitApPromptSender({sender:webContents,senderFrame:{url}}, modal, url), false)
  assert.equal(isTrustedFitApPromptSender({sender:webContents,senderFrame:frame}, modal, 'http://127.0.0.1'), false)
  closed = true
  assert.equal(isTrustedFitApPromptSender({sender:webContents,senderFrame:frame}, modal, url), false)
})

for (const mode of ['clean', 'nonzero', 'partial', 'missing-ready-copy-flag']) test('actual product copy child lifecycle: ' + mode, {
  skip: process.platform === 'win32' || /\s/u.test(process.execPath),
}, async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-copy-read-'))
  const executable = join(root, 'synthetic-copy.mjs')
  const digest = 'a'.repeat(64)
  const siteId = '9007199254740993'
  await writeFile(executable, `#!${process.execPath}
import {createServer} from 'node:http'
import {createInterface} from 'node:readline'
const input = createInterface({input:process.stdin})
let server
let started = false
const emit = event => process.stdout.write(JSON.stringify(event) + '\\n')
input.on('line', line => {
  const command = JSON.parse(line)
  if (!started) {
    if (command.copy_reader_digest !== '${digest}' || command.requested_site_id !== undefined
        || !/^[a-f0-9]{32}$/.test(command.launch_id)) { process.exit(2); return }
    started = true
    server = createServer((req, res) => {
      if (req.url !== '/api/v2/integer/ready' || req.headers['x-netconsole-session'] !== command.session_token) {
        res.writeHead(403).end(); return
      }
      res.setHeader('Cache-Control', 'no-store')
      res.end(JSON.stringify({model:'netconsole-v2-integer',schema_version:1,status:'ready',
        profile:'persistent-readonly',site_id:'${siteId}',launch_id:command.launch_id,
        ...('${mode}' === 'missing-ready-copy-flag' ? {} : {stopped_copy_readonly:true})}))
    })
    server.listen(0,'127.0.0.1', () => emit({event:'listening',port:server.address().port,
      site_id:'${siteId}',site_choices:['${siteId}'],requested_launch_id:command.launch_id,
      launch_id:command.launch_id,stopped_copy_readonly:true}))
  } else if (command.command === 'shutdown') {
    input.close()
    server.close(() => {
      emit({event:'closed'})
      if ('${mode}' === 'nonzero') process.exitCode = 1
      if ('${mode}' === 'partial') process.stdout.write('partial')
    })
    server.closeAllConnections()
  }
})
`, { mode: 0o700 })
  const approved = { operatorDirectory: join(root, 'NetConsole-V2-Operator'), pythonExecutable: executable, backendSourceRoot: root }
  let owned
  try {
    await assert.rejects(launchApprovedCatalog(approved, { surface:'product', copyReaderDigest:digest, requestedSiteId:'1' }), /selection/)
    await assert.rejects(launchApprovedCatalog(approved, { surface:'catalog', copyReaderDigest:digest }), /selection/)
    if (mode === 'missing-ready-copy-flag') {
      await assert.rejects(launchApprovedCatalog(approved, { surface:'product', copyReaderDigest:digest, timeoutMs:3000 }),
        error => error.childClosed === true)
      return
    }
    owned = await launchApprovedCatalog(approved, { surface:'product', copyReaderDigest:digest, timeoutMs:3000 })
    assert.equal(owned.copyReadonly, true)
    assert.equal(owned.siteId, siteId)
    assert.deepEqual(owned.siteChoices, [siteId])
    assert.equal(owned.copyStoppedSite, undefined)
    assert.equal(owned.exportStaticSnapshot, undefined)
    assert.equal(owned.provideFitApCredential, undefined)
    assert.equal(owned.copyReaderScope, undefined)
    const statuses = []
    owned.onBackendStatusChanged(status => statuses.push(status.state))
    if (mode === 'clean') {
      await owned.close()
      assert.deepEqual(statuses, ['stopped'])
      assert.equal((await owned.getBackendStatus()).state, 'stopped')
    } else {
      await assert.rejects(owned.close(), error => error.childExited === true)
      assert.deepEqual(statuses, ['failed'])
      assert.equal((await owned.getBackendStatus()).state, 'failed')
    }
  } finally {
    await owned?.close().catch(() => undefined)
    await unlink(executable)
    await rmdir(root)
  }
})

test('native copy return performs three separate authenticated child launches with exact process closure', {
  skip: process.platform === 'win32' || /\s/u.test(process.execPath),
}, async () => {
  const { runCatalogSiteWindows } = await import('./persistent-catalog-switch.mjs')
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-copy-return-'))
  const executable = join(root, 'synthetic-copy-return.mjs')
  const digest = 'd'.repeat(64)
  const originBinding = '0'.repeat(64)
  const localSite = '9007199254740993'
  const copiedSite = '9007199254740994'
  await writeFile(executable, `#!${process.execPath}
import {createServer} from 'node:http'
import {createInterface} from 'node:readline'
const input = createInterface({input:process.stdin})
let server
const emit = event => process.stdout.write(JSON.stringify(event) + '\\n')
input.on('line', line => {
  const command = JSON.parse(line)
  if (!server) {
    const copy = command.copy_reader_digest === '${digest}'
    if (copy ? (command.requested_site_id !== undefined || command.return_origin_binding !== undefined) :
        command.copy_reader_digest !== undefined ||
        (command.requested_site_id !== undefined && (command.requested_site_id !== '${localSite}'
          || command.return_origin_binding !== '${originBinding}')) ||
        (command.requested_site_id === undefined && command.return_origin_binding !== undefined)) {
      process.exitCode = 2; input.close(); return
    }
    const siteId = copy ? '${copiedSite}' : '${localSite}'
    server = createServer((req, res) => {
      if (req.url !== '/api/v2/integer/ready' || req.headers['x-netconsole-session'] !== command.session_token) {
        res.writeHead(403).end(); return
      }
      res.setHeader('Cache-Control', 'no-store')
      res.end(JSON.stringify({model:'netconsole-v2-integer',schema_version:1,status:'ready',
        profile:'persistent-readonly',site_id:siteId,launch_id:command.launch_id,
        ...(copy ? {stopped_copy_readonly:true} : {})}))
    })
    server.listen(0,'127.0.0.1', () => emit({event:'listening',port:server.address().port,
      site_id:siteId,site_choices:[siteId],requested_launch_id:command.launch_id,launch_id:command.launch_id,
      ...(copy ? {stopped_copy_readonly:true} : {
        copy_reader_scope:{digest:'${digest}',site_id:'${copiedSite}',directory:process.cwd(),origin_binding:'${originBinding}'}
      })}))
  } else if (command.command === 'shutdown') {
    input.close(); server.close(() => emit({event:'closed'})); server.closeAllConnections()
  }
})
`, {mode: 0o700})
  const approval = {operatorDirectory: join(root, 'NetConsole-V2-Operator'), pythonExecutable: executable, backendSourceRoot: root}
  const owners = []
  try {
    await runCatalogSiteWindows({
      isStopping: () => false,
      launch: async (requestedSiteId, context) => {
        if (owners.length) assert.equal((await owners.at(-1).getBackendStatus()).state, 'stopped')
        const owner = await launchApprovedCatalog(approval, requestedSiteId?.startsWith('copy:')
          ? {surface: 'product', copyReaderDigest: requestedSiteId.slice(5), timeoutMs: 3000}
          : {surface: 'product', requestedSiteId, timeoutMs: 3000, returnOriginBinding: context?.returnOriginBinding})
        owners.push(owner)
        return owner
      },
      present: async (owner, context) => {
        assert.equal((await owner.getBackendStatus()).state, 'ready')
        if (owners.length === 1) return 'copy:' + owner.copyReaderScope.digest
        if (owners.length === 2) {
          assert.equal(owner.siteId, copiedSite)
          assert.equal(owner.copyReadonly, true)
          assert.equal(owner.exportStaticSnapshot, undefined)
          assert.deepEqual(context, {canReturnToSource: true})
          return 'return-to-source'
        }
        assert.equal(owner.siteId, localSite)
        assert.equal(owner.copyReadonly, false)
        assert.equal(context, undefined)
        return undefined
      },
    })
    assert.deepEqual(owners.map(owner => owner.siteId), [localSite, copiedSite, localSite])
    assert.equal(new Set(owners.map(owner => owner.launchId)).size, 3)
    assert.equal(new Set(owners.map(owner => owner.token)).size, 3)
    for (const owner of owners) assert.equal((await owner.getBackendStatus()).state, 'stopped')
  } finally {
    for (const owner of owners) await owner.close().catch(() => undefined)
    await unlink(executable)
    await rmdir(root)
  }
})

test('MR Mesh-Link has a separate credential command, POST, Tasks, History and Raw readback scope', async () => {
  const scope = { site_id:'8', launch_id:'a'.repeat(32), device_id:'9', address_id:'6',
    source_id:'1', generation_id:'2', local_device_id:'10', role:'BACKUP', address:'192.0.2.1' }
  const digest = 'd'.repeat(64)
  const dispatch = 'c'.repeat(32)
  const credential = JSON.parse(buildFitApCredentialCommand(scope, dispatch, {
    username:'fixture', password:'synthetic-secret', port:22,
  }, 'mr-mesh-link'))
  assert.equal(credential.command, 'provide-mr-mesh-link-credential')
  assert.deepEqual(credential.scope, scope)
  assert.throws(() => validateFitApCredentialScope({...scope, ac_id:'4'}, '8', scope.launch_id, 'mr-mesh-link'), /Invalid/)
  const base = { site_id:'8', launch_id:scope.launch_id, task_id:'42', session_id:'43' }
  const response = value => new Response(JSON.stringify(value), { headers: { 'cache-control': 'no-store' } })
  const calls = []
  const result = await collectApprovedFitApOptical('http://127.0.0.1:43123', 'token', scope, dispatch, async (url, init) => {
    calls.push({ url: String(url), init })
    if (calls.length === 1) return response({...base, device_id:'9', address_id:'6', status:'raw_only', count:null, raw_receipt_sha256:digest })
    if (calls.length === 2) return response({...base, operation:'MR_MESH_LINK', state:'RAW_ONLY', outcome:'RAW_ONLY', fact_count:null})
    if (calls.length === 3) return response({ evidence:'COMMITTED_RAW_AND_CURRENT_INDEX',
      items:[{...base, outcome:'RAW_ONLY', fact_count:null, raw_receipt_sha256:digest}] })
    return new Response('synthetic Raw', { headers: { 'cache-control':'no-store', 'x-netconsole-raw-receipt-sha256':digest } })
  }, 'mr-mesh-link')
  assert.equal(result.status, 'raw_only')
  assert.equal(result.task_id, '42')
  assert.equal(result.session_id, '43')
  assert.equal(result.raw_receipt_sha256, digest)
  assert.equal(new URL(calls[0].url).pathname, '/api/v2/integer/catalog/mr-mesh-link/collect')
  assert.equal(calls[0].init.headers['X-NetConsole-MR-Mesh-Request'], dispatch)
  assert.equal(new URL(calls[0].url).searchParams.get('device_id'), '9')
  assert.equal(new URL(calls[2].url).searchParams.get('operation'), 'MR_MESH_LINK')
  assert.equal(new URL(calls[2].url).searchParams.get('address_id'), '6')
  assert.match(calls[3].url, /collection-history\/42\/raw/)
})

test('MR switch history has a separate credential command, POST, Tasks, History and Raw readback scope', async () => {
  const scope = { site_id:'8', launch_id:'a'.repeat(32), device_id:'9', address_id:'6',
    source_id:'1', generation_id:'2', local_device_id:'10', role:'BACKUP', address:'192.0.2.1' }
  const digest = 'd'.repeat(64)
  const dispatch = 'c'.repeat(32)
  const credential = JSON.parse(buildFitApCredentialCommand(scope, dispatch, {
    username:'fixture', password:'synthetic-secret', port:22,
  }, 'mr-mesh-switch-history'))
  assert.equal(credential.command, 'provide-mr-mesh-switch-history-credential')
  assert.deepEqual(credential.scope, scope)
  assert.throws(() => validateFitApCredentialScope({...scope, ac_id:'4'}, '8', scope.launch_id, 'mr-mesh-switch-history'), /Invalid/)
  const base = { site_id:'8', launch_id:scope.launch_id, task_id:'42', session_id:'43' }
  const response = value => new Response(JSON.stringify(value), { headers: { 'cache-control': 'no-store' } })
  const calls = []
  const result = await collectApprovedFitApOptical('http://127.0.0.1:43123', 'token', scope, dispatch, async (url, init) => {
    calls.push({ url: String(url), init })
    if (calls.length === 1) return response({...base, device_id:'9', address_id:'6', status:'raw_only', count:null, raw_receipt_sha256:digest })
    if (calls.length === 2) return response({...base, operation:'MR_MESH_SWITCH_HISTORY', state:'RAW_ONLY', outcome:'RAW_ONLY', fact_count:null})
    if (calls.length === 3) return response({ evidence:'COMMITTED_RAW_AND_CURRENT_INDEX',
      items:[{...base, outcome:'RAW_ONLY', fact_count:null, raw_receipt_sha256:digest}] })
    return new Response('synthetic Raw', { headers: { 'cache-control':'no-store', 'x-netconsole-raw-receipt-sha256':digest } })
  }, 'mr-mesh-switch-history')
  assert.equal(result.status, 'raw_only')
  assert.equal(result.task_id, '42')
  assert.equal(result.session_id, '43')
  assert.equal(result.raw_receipt_sha256, digest)
  assert.equal(new URL(calls[0].url).pathname, '/api/v2/integer/catalog/mr-mesh-switch-history/collect')
  assert.equal(calls[0].init.headers['X-NetConsole-MR-Switch-History-Request'], dispatch)
  assert.equal(new URL(calls[0].url).searchParams.get('device_id'), '9')
  assert.equal(new URL(calls[2].url).searchParams.get('operation'), 'MR_MESH_SWITCH_HISTORY')
  assert.equal(new URL(calls[2].url).searchParams.get('address_id'), '6')
  assert.match(calls[3].url, /collection-history\/42\/raw/)
})

test('MR radio statistics has a separate credential command, POST, Tasks, History and Raw readback scope', async t => {
  const scope = { site_id:'8', launch_id:'a'.repeat(32), device_id:'9', address_id:'6',
    source_id:'1', generation_id:'2', local_device_id:'10', role:'BACKUP', address:'192.0.2.1' }
  const digest = 'd'.repeat(64)
  const dispatch = 'c'.repeat(32)
  const credential = JSON.parse(buildFitApCredentialCommand(scope, dispatch, {
    username:'fixture', password:'synthetic-secret', port:22,
  }, 'mr-radio-statistics'))
  assert.equal(credential.command, 'provide-mr-radio-statistics-credential')
  assert.deepEqual(credential.scope, scope)
  assert.throws(() => validateFitApCredentialScope({...scope, ac_id:'4'}, '8', scope.launch_id, 'mr-radio-statistics'), /Invalid/)
  const base = { site_id:'8', launch_id:scope.launch_id, task_id:'42', session_id:'43' }
  const response = value => new Response(JSON.stringify(value), { headers: { 'cache-control': 'no-store' } })
  const calls = []
  let resultRadio = 3
  async function collect() {
    calls.length = 0
    return collectApprovedFitApOptical('http://127.0.0.1:43123', 'token', scope, dispatch, async (url, init) => {
    calls.push({ url: String(url), init })
    if (calls.length === 1) return response({...base, device_id:'9', address_id:'6', radio:resultRadio, status:'raw_only', count:null, raw_receipt_sha256:digest })
    if (calls.length === 2) return response({...base, operation:'MR_RADIO_STATISTICS', state:'RAW_ONLY', outcome:'RAW_ONLY', fact_count:null})
    if (calls.length === 3) return response({ evidence:'COMMITTED_RAW_AND_CURRENT_INDEX',
      items:[{...base, outcome:'RAW_ONLY', fact_count:null, raw_receipt_sha256:digest}] })
    return new Response('synthetic Raw', { headers: { 'cache-control':'no-store', 'x-netconsole-raw-receipt-sha256':digest } })
    }, 'mr-radio-statistics', 3)
  }
  const result = await collect()
  assert.equal(result.status, 'raw_only')
  assert.equal(result.task_id, '42')
  assert.equal(result.session_id, '43')
  assert.equal(result.raw_receipt_sha256, digest)
  assert.equal(new URL(calls[0].url).pathname, '/api/v2/integer/catalog/mr-radio-statistics/collect')
  assert.equal(calls[0].init.headers['X-NetConsole-MR-Radio-Statistics-Request'], dispatch)
  assert.equal(new URL(calls[0].url).searchParams.get('device_id'), '9')
  assert.equal(new URL(calls[2].url).searchParams.get('operation'), 'MR_RADIO_STATISTICS')
  assert.equal(new URL(calls[2].url).searchParams.get('address_id'), '6')
  assert.match(calls[3].url, /collection-history\/42\/raw/)
  assert.equal(new URL(calls[0].url).searchParams.get('radio'), '3')
  await t.test('rejects a different radio before reading persistence', async () => {
    resultRadio = 2
    await assert.rejects(collect(), /Unconfirmed owned collection/)
    assert.equal(calls.length, 1)
  })
})

test('AC Mesh-Link has a separate credential command, POST, Tasks, History and Raw readback scope', async () => {
  const scope = { site_id:'8', launch_id:'a'.repeat(32), device_id:'9', address_id:'6',
    source_id:'1', generation_id:'2', local_device_id:'10', role:'BACKUP', address:'192.0.2.1' }
  const digest = 'd'.repeat(64)
  const dispatch = 'c'.repeat(32)
  const credential = JSON.parse(buildFitApCredentialCommand(scope, dispatch, {
    username:'fixture', password:'synthetic-secret', port:22,
  }, 'ac-mesh-link'))
  assert.equal(credential.command, 'provide-ac-mesh-link-credential')
  assert.deepEqual(credential.scope, scope)
  assert.throws(() => validateFitApCredentialScope({...scope, ac_id:'4'}, '8', scope.launch_id, 'ac-mesh-link'), /Invalid/)
  const base = { site_id:'8', launch_id:scope.launch_id, task_id:'42', session_id:'43' }
  const response = value => new Response(JSON.stringify(value), { headers: { 'cache-control': 'no-store' } })
  const calls = []
  const result = await collectApprovedFitApOptical('http://127.0.0.1:43123', 'token', scope, dispatch, async (url, init) => {
    calls.push({ url: String(url), init })
    if (calls.length === 1) return response({...base, device_id:'9', address_id:'6', status:'raw_only', count:null, raw_receipt_sha256:digest })
    if (calls.length === 2) return response({...base, operation:'AC_MESH_LINK', state:'RAW_ONLY', outcome:'RAW_ONLY', fact_count:null})
    if (calls.length === 3) return response({ evidence:'COMMITTED_RAW_AND_CURRENT_INDEX',
      items:[{...base, outcome:'RAW_ONLY', fact_count:null, raw_receipt_sha256:digest}] })
    return new Response('synthetic Raw', { headers: { 'cache-control':'no-store', 'x-netconsole-raw-receipt-sha256':digest } })
  }, 'ac-mesh-link')
  assert.equal(result.status, 'raw_only')
  assert.equal(result.task_id, '42')
  assert.equal(result.session_id, '43')
  assert.equal(result.raw_receipt_sha256, digest)
  assert.equal(new URL(calls[0].url).pathname, '/api/v2/integer/catalog/ac-mesh-link/collect')
  assert.equal(calls[0].init.headers['X-NetConsole-AC-Mesh-Request'], dispatch)
  assert.equal(new URL(calls[0].url).searchParams.get('device_id'), '9')
  assert.equal(new URL(calls[2].url).searchParams.get('operation'), 'AC_MESH_LINK')
  assert.equal(new URL(calls[2].url).searchParams.get('address_id'), '6')
  assert.match(calls[3].url, /collection-history\/42\/raw/)
})

test('actual private child runtime finite prepare, credentials, numeric Tasks/Raw readback and cancel', {
  skip: process.platform === 'win32' || /\s/u.test(process.execPath),
}, async () => {
  const root = await mkdtemp(join(tmpdir(), 'netconsole-v2-runtime-finite-'))
  const executable = join(root, 'synthetic-runtime.mjs')
  const digest='d'.repeat(64)
  await writeFile(executable, `#!${process.execPath}
import {createServer} from 'node:http'
import {createHash} from 'node:crypto'
import {createInterface} from 'node:readline'
const input=createInterface({input:process.stdin})
const emit=value=>process.stdout.write(JSON.stringify(value)+'\\n')
let initial,server,pending,terminal,opticalGroup,uncertainUpgrade=false,count=0
let acBatchStarts=0
input.on('line',line=>{
 const msg=JSON.parse(line)
 if(!initial){
   initial=msg
   server=createServer((req,res)=>{
    if(req.headers['x-netconsole-session']!==initial.session_token){res.writeHead(401).end();return}
    const url=new URL(req.url,'http://localhost'),q=url.searchParams
    res.setHeader('Cache-Control','no-store')
    const data=value=>res.end(JSON.stringify(value))
    if(url.pathname==='/api/v2/integer/ready')return data({model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',site_id:'8',launch_id:initial.launch_id})
    if(url.pathname==='/api/v2/integer/catalog/fit-ap-optical/batch/status'&&opticalGroup)return data({site_id:'8',launch_id:initial.launch_id,batch_id:opticalGroup.id,status:'completed',items:opticalGroup.targets})
    if(!pending&&url.pathname.endsWith('/collect'))throw new Error('cancelled or unprepared caller reached HTTP collection')
    if(!pending||q.get('site_id')!=='8'||q.get('requested_launch_id')!==initial.launch_id){res.writeHead(403).end();return}
    const acResources=pending.operation==='ac-fit-ap-resources'
    const lldp=pending.operation==='switch-lldp'
    const switchPorts=pending.operation==='switch-port-inventory'
    const config=pending.operation==='config-snapshot'
    const operation=config?'CONFIG_SNAPSHOT':acResources?'AC_FIT_AP_RESOURCES':lldp?'SWITCH_LLDP':switchPorts?'SWITCH_PORT_INVENTORY':pending.operation==='ac-mesh-link'?'AC_MESH_LINK':'MR_MESH_LINK'
    const base={site_id:8,launch_id:initial.launch_id,task_id:40+count,session_id:60+count}
    if(url.pathname==='/api/v2/integer/catalog/fit-ap-optical/collect'){
      if(pending.collected)throw new Error('one-shot optical caller repeated HTTP collection')
      pending.collected=true
      const valid=pending.operation==='fit-ap'&&pending.credential&&req.headers['x-netconsole-optical-request']===pending.id
        &&q.get('fit_ap_id')===pending.scope.fit_ap_id&&q.get('address_id')===pending.scope.address_id
      pending.uncertain=valid;res.writeHead(valid?503:403).end();return
    }
    if(url.pathname==='/api/v2/integer/catalog/fit-ap-optical/recover'){
      if(!pending.uncertain||req.method!=='POST'||req.headers['x-netconsole-optical-request']!==pending.id
        ||q.get('fit_ap_id')!==pending.scope.fit_ap_id||q.get('address_id')!==pending.scope.address_id){res.writeHead(403).end();return}
      return data({site_id:'8',launch_id:initial.launch_id,fit_ap_id:pending.scope.fit_ap_id,address_id:pending.scope.address_id,status:'drained'})
    }
    if((lldp||switchPorts)&&url.pathname==='/api/v2/integer/catalog/'+pending.operation+'/collect/stop'){
      const header=lldp?'x-netconsole-switch-request':'x-netconsole-switch-port-request'
      if(req.method!=='POST'||req.headers[header]!==pending.id||q.get('device_id')!==pending.scope.device_id||q.get('address_id')!==pending.scope.address_id){res.writeHead(403).end();return}
      pending.stops=(pending.stops||0)+1
      const draining=pending.collected&&pending.uncertain&&pending.stops===1
      res.statusCode=draining?202:200
      return data({...base,device_id:pending.tampered?'99':pending.scope.device_id,address_id:pending.scope.address_id,operation,
        state:draining?'RUNNING':pending.collected&&pending.uncertain?'RAW_ONLY':'CANCELLED',
        outcome:draining?null:pending.collected&&pending.uncertain?'RAW_ONLY':'CANCELLED',fact_count:null,
        raw_receipt_sha256:pending.collected&&pending.uncertain&&!draining?'d'.repeat(64):null,drain:draining?'DRAIN_PENDING':'DRAINED'})
    }
    if(url.pathname==='/api/v2/integer/catalog/switch-port-inventory/collect/recover'){
      if(!pending.uncertain||pending.operation!=='switch-port-inventory'||req.method!=='POST'||req.headers['x-netconsole-switch-port-request']!==pending.id
        ||q.get('device_id')!==pending.scope.device_id||q.get('address_id')!==pending.scope.address_id){res.writeHead(403).end();return}
      return data({site_id:'8',launch_id:initial.launch_id,device_id:pending.scope.device_id,address_id:pending.scope.address_id,status:'drained'})
    }
    if(url.pathname==='/api/v2/integer/catalog/ac-fit-ap-resources/collect/recover'){
      if(!pending.uncertain||pending.operation!=='ac-fit-ap-resources'||req.method!=='POST'||req.headers['x-netconsole-ac-resource-request']!==pending.id
        ||q.get('ac_id')!==pending.scope.ac_id||q.get('address_id')!==pending.scope.address_id){res.writeHead(403).end();return}
      return data({site_id:'8',launch_id:initial.launch_id,ac_id:pending.scope.ac_id,address_id:pending.scope.address_id,status:'drained'})
    }
    if(['mr-mesh-link','ac-mesh-link'].includes(pending.operation)&&url.pathname==='/api/v2/integer/catalog/'+pending.operation+'/collect/recover'){
      const header=pending.operation==='mr-mesh-link'?'x-netconsole-mr-mesh-request':'x-netconsole-ac-mesh-request'
      if(!pending.uncertain||req.method!=='POST'||req.headers[header]!==pending.id||q.get('device_id')!==pending.scope.device_id
        ||q.get('address_id')!==pending.scope.address_id){res.writeHead(403).end();return}
      return data({site_id:'8',launch_id:initial.launch_id,device_id:pending.scope.device_id,address_id:pending.scope.address_id,status:'drained'})
    }
    if(url.pathname==='/api/v2/integer/catalog/'+pending.operation+'/collect'){
      if(pending.collected)throw new Error('one-shot native caller repeated HTTP collection')
      pending.collected=true
      const header=config?'x-netconsole-config-snapshot-request':acResources?'x-netconsole-ac-resource-request':lldp?'x-netconsole-switch-request':switchPorts?'x-netconsole-switch-port-request':pending.operation==='ac-mesh-link'?'x-netconsole-ac-mesh-request':'x-netconsole-mr-mesh-request'
      if(req.method!=='POST'||!pending.credential||req.headers[header]!==pending.id||q.get(acResources?'ac_id':'device_id')!==(acResources?pending.scope.ac_id:pending.scope.device_id)||q.get('address_id')!==pending.scope.address_id){res.writeHead(403).end();return}
      if((switchPorts&&pending.credential&&!pending.saved)||((acResources||['mr-mesh-link','ac-mesh-link'].includes(pending.operation))&&pending.forceUncertain)){pending.uncertain=true;res.writeHead(503).end();return}
      return data({...base,...(acResources?{ac_id:Number(pending.scope.ac_id)}:{device_id:Number(pending.scope.device_id)}),address_id:Number(pending.scope.address_id),status:pending.cancelled?'raw_only':'observed',count:pending.cancelled?null:config?2:1,raw_receipt_sha256:'${digest}',...(pending.cancelled?{reason:'cancelled'}:{})})
    }
    if(url.pathname==='/api/v2/integer/collection-tasks/'+base.task_id)return data({...base,operation,state:pending.cancelled?'CANCELLED':'COMPLETED',outcome:pending.cancelled?'CANCELLED':'OBSERVED',fact_count:pending.cancelled?null:config?2:1,completed_at_ns:'123'})
    if(url.pathname==='/api/v2/integer/collection-history'&&q.get('operation')===operation)return data({evidence:'COMMITTED_RAW_AND_CURRENT_INDEX',items:[{...base,outcome:pending.cancelled?'CANCELLED':'OBSERVED',fact_count:pending.cancelled?null:config?2:1,raw_receipt_sha256:'${digest}',...(pending.cancelled?{operation,device_id:pending.scope.device_id,address_id:pending.scope.address_id,source_id:pending.scope.source_id,generation_id:pending.scope.generation_id,role:pending.tampered?'PRIMARY':pending.scope.role,observed_at_ns:'123'}:{})}]})
    if(url.pathname==='/api/v2/integer/collection-history/'+base.task_id+'/raw'){res.setHeader('x-netconsole-raw-receipt-sha256','${digest}');res.setHeader('x-netconsole-raw-payload-sha256',createHash('sha256').update('synthetic Raw').digest('hex'));return res.end('synthetic Raw')}
    res.writeHead(404).end()
   })
   server.listen(0,'127.0.0.1',()=>emit({event:'listening',port:server.address().port,site_id:'8',site_choices:['8'],requested_launch_id:initial.launch_id,launch_id:initial.launch_id,export_directory:process.cwd(),selected_static_export:true,selected_static_upgrade:true,machine_runtime_heartbeat_return:true,machine_runtime_quick_ping_return:true,machine_runtime_syslog_return:true,machine_runtime_mr_mesh_return:true,machine_runtime_ac_mesh_return:true,machine_runtime_lldp_return:true,machine_runtime_optical_return:true,machine_runtime_base_return:true,local_ssh_configuration:true,runtime_terminal_enabled:true,runtime_mesh_cycle:true,runtime_collection_operations:['ac-mesh-link','mr-mesh-link','mr-channel-busy','mr-mesh-switch-history','ac-fit-ap-resources','switch-lldp','switch-port-inventory','fit-ap','config-snapshot']}))
 }else if(msg.command==='export-selected-static'){
   emit({event:'static-selected-export',request_id:msg.request_id,status:'unconfirmed'})
 }else if(msg.command==='export-selected-static-upgrade'){
   emit({event:'static-upgrade-export',request_id:msg.request_id,status:msg.path.includes('uncertain')?'unconfirmed':msg.base_path&&msg.path?'saved':'failed'})
 }else if(msg.command==='preview-selected-static-upgrade'){
   uncertainUpgrade=msg.path.includes('uncertain')
   emit({event:'static-upgrade-preview',request_id:msg.request_id,status:'preview',preview_id:msg.request_id,preview:{site_id:'8',base_snapshot_sha256:'1'.repeat(64),target_snapshot_sha256:'2'.repeat(64),counts:{devices:1,ports:2,device_renames:1,site_renames:1,device_metadata_updates:1,fit_ap_ac_confirmations:1,fit_ap_segment_confirmations:1,device_replacements:1},review:[['site_renames','Site A','Site B'],['device_renames','old','new'],['device_metadata_updates','Switch','厂商: A → B'],['fit_ap_ac_confirmations','AP','AC'],['fit_ap_segment_confirmations','AP','A → B UP'],['device_replacements','9007199254740993','9007199254740994']]}})
 }else if(msg.command==='apply-selected-static-upgrade'){
   if(msg.preview_id&&!uncertainUpgrade)emit({event:'site-label-updated',site_id:'8',launch_id:initial.launch_id,name:'Site B'})
   emit({event:'static-upgrade-apply',request_id:msg.request_id,status:uncertainUpgrade?'unconfirmed':msg.preview_id?'imported':'failed'})
 }else if(['export-heartbeat-transfer','import-heartbeat-transfer','export-quick-ping-transfer','import-quick-ping-transfer','export-syslog-transfer','import-syslog-transfer','export-mr-mesh-transfer','import-mr-mesh-transfer','export-ac-mesh-transfer','import-ac-mesh-transfer','export-lldp-transfer','import-lldp-transfer','export-optical-transfer','import-optical-transfer','export-base-collection-transfer','import-base-collection-transfer'].includes(msg.command)){
   const valid=msg.site_id===8&&msg.launch_id===initial.launch_id&&['heartbeat.zip','quick.zip','syslog.zip','mr-mesh.zip','ac-mesh.zip','lldp.zip','optical.zip','base.zip','archive.zip','upgrade.zip','conflict.zip'].includes(msg.filename)&&Object.keys(msg).sort().join(',')==='command,filename,launch_id,request_id,site_id'
   const writing=msg.command.startsWith('export-')
   emit({event:writing?'machine-transfer-export':'machine-transfer-import',request_id:msg.request_id,status:valid?(msg.filename==='archive.zip'&&writing?'unsupported_static_extension':msg.filename==='upgrade.zip'&&!writing?'metadata_upgrade_required':msg.filename==='conflict.zip'&&!writing?'metadata_conflict':writing?'saved':'imported'):'failed'})
 }else if(msg.command==='start-fit-ap-batch'){
   const valid=msg.site_id==='8'&&msg.launch_id===initial.launch_id&&msg.targets.length===2
     && msg.targets[0].device_id==='9'&&msg.targets[1].device_id==='10'
     && msg.targets.every(t=>Object.keys(t).sort().join(',')==='ac_id,address,address_id,device_id,role')
     && !('password' in msg)&&Object.keys(msg).sort().join(',')==='command,launch_id,request_id,site_id,targets'
   if(valid)opticalGroup={id:msg.request_id,targets:msg.targets}
   // Simulate the actual child accepting this private request but its ACK
   // never reaches the parent. The authenticated status endpoint still knows
   // the precise private group identity.
   if(!valid||msg.targets[0].address!=='192.0.2.199')emit({event:msg.command,request_id:msg.request_id,status:valid?'accepted':'failed'})
 }else if(msg.command==='start-ac-resource-batch'){
   const valid=msg.site_id==='8'&&msg.launch_id===initial.launch_id&&msg.targets.length===1
     &&/^[1-9][0-9]*$/.test(msg.targets[0].ac_id)&&/^[1-9][0-9]*$/.test(msg.targets[0].address_id)
     &&msg.targets.every(t=>Object.keys(t).sort().join(',')==='ac_id,address,address_id,role')
     &&Object.keys(msg.targets[0]).sort().join(',')==='ac_id,address,address_id,role'
     &&Object.keys(msg).sort().join(',')==='command,launch_id,request_id,site_id,targets'
   acBatchStarts++
   emit({event:'ac-resource-batch-start',request_id:msg.request_id,status:valid?(acBatchStarts===2?'unconfirmed':'accepted'):'failed'})
 }else if(msg.command==='start-mesh-cycle'){
   const targetList=msg.targets??[msg.target]
   const valid=['command,launch_id,operation,period_seconds,request_id,site_id,target','command,launch_id,operation,period_seconds,request_id,site_id,targets'].includes(Object.keys(msg).sort().join(','))
    && ['mr-mesh-link','ac-mesh-link','mr-channel-busy'].includes(msg.operation) && msg.period_seconds===30
     && msg.site_id==='8'&&msg.launch_id===initial.launch_id&&targetList[0].role==='BACKUP'&&targetList[0].address_id==='7'
    && targetList.every(target=>Object.keys(target).sort().join(',')===(msg.operation==='mr-channel-busy'?'address,address_id,device_id,radio,role':'address,address_id,device_id,role'))
    && (msg.operation!=='mr-channel-busy'||targetList.length===1&&[1,2,3].includes(targetList[0].radio))
     && (targetList.length===1||targetList.length===2&&targetList[1].device_id==='10'&&targetList[1].address_id==='8'&&targetList[1].role==='PRIMARY')
   emit({event:'mesh-cycle-start',request_id:msg.request_id,status:valid?'accepted':'failed'})
 }else if(msg.command==='start-config-batch'){
   const valid=msg.site_id==='8'&&msg.launch_id===initial.launch_id&&msg.targets.length===2
    &&msg.targets[0].device_id==='9'&&msg.targets[1].device_id==='9'&&msg.targets[0].address_id==='6'&&msg.targets[1].address_id==='7'
    &&msg.targets.every(t=>Object.keys(t).sort().join(',')==='address,address_id,device_id,role')
    &&Object.keys(msg).sort().join(',')==='command,launch_id,request_id,site_id,targets'
   emit({event:'config-batch-start',request_id:msg.request_id,status:valid?'accepted':'failed'})
 }else if(msg.command==='prepare-runtime-collection'){
   const valid=msg.site_id==='8'&&msg.launch_id===initial.launch_id&&['ac-mesh-link','mr-mesh-link','ac-fit-ap-resources','switch-lldp','switch-port-inventory','config-snapshot','fit-ap'].includes(msg.operation)&&msg.device_id==='9'&&msg.address_id==='6'
   if(!valid){emit({event:'runtime-collection-prepare',request_id:msg.request_id,status:'failed'});return}
   count++;pending={id:msg.request_id,operation:msg.operation,scope:{site_id:'8',launch_id:initial.launch_id,...(msg.operation==='fit-ap'?{fit_ap_id:msg.device_id,ac_id:'3',controller_local_id:'4',target_local_id:'10'}:msg.operation==='ac-fit-ap-resources'?{ac_id:msg.device_id}:{device_id:msg.device_id,local_device_id:'10'}),address_id:msg.address_id,source_id:'1',generation_id:'2',role:'BACKUP',address:'192.0.2.1'}}
   emit({event:'runtime-collection-prepare',request_id:msg.request_id,status:'prepared',scope:pending.scope})
 }else if(msg.command==='local-ssh-status'){
   emit({event:msg.command,request_id:msg.request_id,status:'accepted',credential:{site_id:'8',device_id:msg.device_id,address_id:msg.address_id,configured:true,unreadable:false,role:'BACKUP',address:'192.0.2.1',scope_key:'a'.repeat(64)}})
 }else if(msg.command==='local-ssh-use-prepared'){
   pending.credential=msg.request_id===pending.id&&msg.operation===pending.operation&&JSON.stringify(msg.scope)===JSON.stringify(pending.scope)&&msg.scope_key==='a'.repeat(64)&&!('password' in msg)
   pending.saved=pending.credential
   emit({event:msg.command,request_id:msg.request_id,status:pending.credential?'accepted':'failed'})
 }else if(msg.command==='provide-'+pending?.operation+'-credential'){
   pending.credential=msg.request_id===pending.id&&JSON.stringify(msg.scope)===JSON.stringify(pending.scope)&&['fixture','fixture-uncertain','fixture-cancelled','fixture-cancelled-tamper'].includes(msg.username)&&msg.password==='secret'&&msg.port===22
   pending.forceUncertain=msg.username==='fixture-uncertain'
   pending.cancelled=pending.operation==='switch-lldp'&&msg.username.startsWith('fixture-cancelled')
   pending.tampered=msg.username==='fixture-cancelled-tamper'
   emit({event:pending.operation+'-credential',request_id:msg.request_id,status:pending.credential?'accepted':'failed'})
 }else if(msg.command==='cancel-runtime-collection'){
   if(msg.request_id===pending?.id&&pending.forceUncertain&&['mr-mesh-link','ac-mesh-link'].includes(pending.operation)&&!pending.collected){
     pending.uncertain=true;emit({event:'runtime-collection-cancel',request_id:msg.request_id,status:'unconfirmed'});return
   }
   emit({event:'runtime-collection-cancel',request_id:msg.request_id,status:msg.request_id===pending?.id?'cancelled':'failed'});pending=null
 }else if(msg.command==='prepare-runtime-sftp-upload'){
   const valid=msg.site_id==='8'&&msg.launch_id===initial.launch_id&&msg.handle==='2'&&msg.directory==='/home'&&msg.name==='new.bin'&&msg.length===3&&msg.digest==='a'.repeat(64)
   emit({event:'runtime-sftp-upload-prepare',request_id:msg.request_id,status:valid?'prepared':'failed',
     ...(valid?{scope:{target:'/home/new.bin',session:{session_handle:2,device_id:9,address_id:6,role:'BACKUP',address:'192.0.2.1',protocol:'SSH',state:'OPEN'}}}:{})})
 }else if(msg.command==='prepare-runtime-sftp-directory'){
   const valid=msg.site_id==='8'&&msg.launch_id===initial.launch_id&&msg.handle==='2'&&msg.directory==='/home'&&msg.name==='new dir'
   emit({event:'runtime-sftp-directory-prepare',request_id:msg.request_id,status:valid?'prepared':'failed',
      ...(valid?{scope:{target:'/home/new dir',session:{session_handle:2,device_id:9,address_id:6,role:'BACKUP',address:'192.0.2.1',protocol:'SSH',state:'OPEN'}}}:{})})
 }else if(msg.command==='prepare-runtime-terminal'){
   const valid=msg.site_id==='8'&&msg.launch_id===initial.launch_id&&msg.device_id==='9'&&msg.address_id==='6'&&['SSH','TELNET'].includes(msg.protocol)
   if(!valid){emit({event:'runtime-terminal-prepare',request_id:msg.request_id,status:'failed'});return}
   terminal={id:msg.request_id,scope:{site_id:'8',launch_id:initial.launch_id,device_id:'9',address_id:'6',protocol:msg.protocol,address:'192.0.2.1',role:'BACKUP'}}
   emit({event:'runtime-terminal-prepare',request_id:msg.request_id,status:'prepared',scope:terminal.scope})
 }else if(msg.command==='provide-runtime-terminal-credential'){
   const valid=terminal&&msg.request_id===terminal.id&&JSON.stringify(msg.scope)===JSON.stringify(terminal.scope)&&msg.username==='fixture'&&msg.password==='secret'
   emit({event:'runtime-terminal-open',request_id:msg.request_id,status:valid?'opened':'failed',...(valid?{session:{session_handle:1,device_id:9,address_id:6,role:'BACKUP',address:'192.0.2.1',protocol:terminal.scope.protocol,state:'OPEN'}}:{})})
   terminal=null
 }else if(msg.command==='runtime-terminal-use-saved'){
   const valid=terminal&&msg.request_id===terminal.id&&JSON.stringify(msg.scope)===JSON.stringify(terminal.scope)
      &&msg.scope_key==='a'.repeat(64)&&terminal.scope.protocol==='SSH'
   emit({event:'runtime-terminal-open',request_id:msg.request_id,status:valid?'opened':'failed',...(valid?{session:{session_handle:2,device_id:9,address_id:6,role:'BACKUP',address:'192.0.2.1',protocol:'SSH',state:'OPEN'}}:{})})
   terminal=null
 }else if(msg.command==='cancel-runtime-terminal'){
   emit({event:'runtime-terminal-cancel',request_id:msg.request_id,status:msg.request_id===terminal?.id?'cancelled':'failed'});terminal=null
 }else if(msg.command==='shutdown'){
   input.close();server.close(()=>emit({event:'closed'}));server.closeAllConnections()
 }
})
`,{mode:0o700})
  let owned
  try {
    owned=await launchApprovedCatalog({operatorDirectory:join(root,'NetConsole-V2-Operator'),pythonExecutable:executable,backendSourceRoot:root},{surface:'product',timeoutMs:3000})
    assert.equal(owned.exportMachineReturn,undefined)
    assert.equal(owned.importMachineTransfer,undefined)
    assert.equal(await owned.exportSelectedStaticUpgrade('D:\\base.json','D:\\upgrade.json'),'saved')
    const staticUpgrade=await owned.previewSelectedStaticUpgrade('D:\\upgrade.json')
    assert.deepEqual(staticUpgrade.preview.counts,{devices:1,ports:2,device_renames:1,site_renames:1,device_metadata_updates:1,fit_ap_ac_confirmations:1,fit_ap_segment_confirmations:1,device_replacements:1})
    assert.deepEqual(staticUpgrade.preview.review,[['site_renames','Site A','Site B'],['device_renames','old','new'],['device_metadata_updates','Switch','厂商: A → B'],['fit_ap_ac_confirmations','AP','AC'],['fit_ap_segment_confirmations','AP','A → B UP'],['device_replacements','9007199254740993','9007199254740994']])
    assert.equal(await owned.applySelectedStaticUpgrade(staticUpgrade.previewId),'imported')
    assert.equal(owned.siteLabels['8'],'Site B')
    assert.equal(await owned.exportSelectedStatic('D:\\uncertain.json'),'unconfirmed')
    assert.equal(await owned.exportSelectedStaticUpgrade('D:\\base.json','D:\\uncertain.json'),'unconfirmed')
    const uncertainUpgrade=await owned.previewSelectedStaticUpgrade('D:\\uncertain.json')
    assert.equal(await owned.applySelectedStaticUpgrade(uncertainUpgrade.previewId),'unconfirmed')

    assert.equal(await owned.exportMachineHeartbeatReturn('heartbeat.zip'),'saved')
    assert.equal(await owned.importMachineHeartbeatReturn('heartbeat.zip'),'imported')
    assert.equal(await owned.exportMachineQuickPingReturn('quick.zip'),'saved')
    assert.equal(await owned.importMachineQuickPingReturn('quick.zip'),'imported')
    assert.equal(await owned.exportMachineSyslogReturn('syslog.zip'),'saved')
    assert.equal(await owned.exportMachineMrMeshReturn('mr-mesh.zip'),'saved')
    assert.equal(await owned.exportMachineAcMeshReturn('ac-mesh.zip'),'saved')
    assert.equal(await owned.exportMachineRuntimeLldpReturn('lldp.zip'),'saved')
    assert.equal(await owned.exportMachineRuntimeOpticalReturn('optical.zip'),'saved')
    assert.equal(await owned.exportMachineRuntimeBaseReturn('base.zip'),'saved')
    assert.equal(await owned.importMachineSyslogReturn('syslog.zip'),'imported')
    assert.equal(await owned.importMachineMrMeshReturn('mr-mesh.zip'),'imported')
    assert.equal(await owned.importMachineAcMeshReturn('ac-mesh.zip'),'imported')
    assert.equal(await owned.importMachineRuntimeLldpReturn('lldp.zip'),'imported')
    assert.equal(await owned.importMachineRuntimeOpticalReturn('optical.zip'),'imported')
    assert.equal(await owned.importMachineRuntimeBaseReturn('base.zip'),'imported')
    assert.equal(await owned.exportMachineHeartbeatReturn('wrong.zip'),'failed')
    assert.equal(await owned.exportMachineHeartbeatReturn('archive.zip'),'unsupported_static_extension')
    assert.equal(await owned.importMachineHeartbeatReturn('upgrade.zip'),'metadata_upgrade_required')
    assert.equal(await owned.importMachineSyslogReturn('conflict.zip'),'metadata_conflict')
    assert.deepEqual(owned.runtimeCollectionOperations,['ac-mesh-link','mr-mesh-link','mr-mesh-switch-history','ac-fit-ap-resources','switch-lldp','switch-port-inventory','fit-ap','config-snapshot'])
    assert.equal(owned.exportMachineMrSwitchHistoryReturn,undefined)
    assert.equal(owned.importMachineMrSwitchHistoryReturn,undefined)
    const batch=await owned.startOpticalBatch([{device_id:'9',address_id:'6',ac_id:'3',role:'PRIMARY',address:'192.0.2.1'},{device_id:'10',address_id:'7',ac_id:'3',role:'BACKUP',address:'192.0.2.2'}])
    assert.equal(batch.status,'accepted');assert.match(batch.batchId,/^[0-9a-f]{32}$/)
    const configBatch=await owned.startConfigBatch([{device_id:'9',address_id:'6',role:'PRIMARY',address:'192.0.2.1'},{device_id:'9',address_id:'7',role:'BACKUP',address:'192.0.2.2'}])
    assert.equal(configBatch.status,'accepted');assert.match(configBatch.batchId,/^[0-9a-f]{32}$/)
    const meshCycle=await owned.startMeshCycle({operation:'mr-mesh-link',periodSeconds:30,target:{device_id:'9',address_id:'7',role:'BACKUP',address:'192.0.2.2'}})
    assert.equal(meshCycle.status,'accepted');assert.match(meshCycle.cycleId,/^[0-9a-f]{32}$/)
    const channelBusyCycle=await owned.startMeshCycle({operation:'mr-channel-busy',periodSeconds:30,target:{device_id:'9',address_id:'7',role:'BACKUP',address:'192.0.2.2',radio:2}})
    assert.equal(channelBusyCycle.status,'accepted');assert.match(channelBusyCycle.cycleId,/^[0-9a-f]{32}$/)
    assert.equal(await owned.startMeshCycle({operation:'mr-channel-busy',periodSeconds:30,target:{device_id:'9',address_id:'7',role:'BACKUP',address:'192.0.2.2',radio:4}}),'failed')
    assert.equal(await owned.startMeshCycle({operation:'mr-mesh-link',periodSeconds:10,target:{device_id:'9',address_id:'7',role:'BACKUP',address:'192.0.2.2'}}),'failed')
    const meshCycleGroup=await owned.startMeshCycle({operation:'mr-mesh-link',periodSeconds:30,targets:[{device_id:'9',address_id:'7',role:'BACKUP',address:'192.0.2.2'},{device_id:'10',address_id:'8',role:'PRIMARY',address:'192.0.2.3'}]})
    assert.equal(meshCycleGroup.status,'accepted');assert.match(meshCycleGroup.cycleId,/^[a-f0-9]{32}$/)

    const acResourceBatch=await owned.startAcResourceBatch([{ac_id:'3',address_id:'6',role:'PRIMARY',address:'192.0.2.1'}])
    assert.equal(acResourceBatch.status,'accepted');assert.match(acResourceBatch.batchId,/^[0-9a-f]{32}$/)
    const uncertainAcResourceBatch=await owned.startAcResourceBatch([{ac_id:'4',address_id:'7',role:'PRIMARY',address:'192.0.2.2'}])
    assert.equal(uncertainAcResourceBatch.status,'unconfirmed');assert.match(uncertainAcResourceBatch.batchId,/^[0-9a-f]{32}$/)

    const opticalSelection = {ac_id:'3',role:'BACKUP',address:'192.0.2.1',assignment_period:'0'}
    assert.equal(await owned.prepareRuntimeCollection('fit-ap','9','6'),'failed')
    assert.equal(await owned.prepareRuntimeCollection('fit-ap','999','6',undefined,undefined,opticalSelection),'failed')
    const optical=await owned.prepareRuntimeCollection('fit-ap','9','6',undefined,undefined,opticalSelection)
    assert.equal(await optical.recover(),false)
    assert.equal(await optical.provide({username:'fixture',password:'secret',port:22}),'accepted')
    assert.equal((await optical.collect()).status,'failed')
    assert.equal(await optical.recover(),true)
    assert.equal((await optical.collect()).status,'failed')
    assert.equal(await owned.prepareRuntimeCollection('ac-mesh-link','999','6'),'failed')
    const failedPorts=await owned.prepareRuntimeCollection('switch-port-inventory','9','6')
    assert.equal(await failedPorts.recover(),false)
    assert.equal(await failedPorts.provide({username:'fixture',password:'secret',port:22}),'accepted')
    assert.equal((await failedPorts.collect()).status,'failed')
    assert.equal(await failedPorts.recover(),true)
    assert.equal((await failedPorts.collect()).status,'failed')
    assert.equal((await failedPorts.stop()).drain,'DRAIN_PENDING')
    const portStop=await failedPorts.stop()
    assert.equal(portStop.drain,'DRAINED');assert.equal(portStop.state,'RAW_ONLY');assert.equal(portStop.raw_receipt_sha256,digest)
    const stoppedBeforeCollect=await owned.prepareRuntimeCollection('switch-lldp','9','6')
    assert.equal(await stoppedBeforeCollect.provide({username:'fixture',password:'secret',port:22}),'accepted')
    const cancelledBeforeCollect=await stoppedBeforeCollect.stop()
    assert.equal(cancelledBeforeCollect.state,'CANCELLED');assert.equal(cancelledBeforeCollect.drain,'DRAINED')
    assert.deepEqual(await stoppedBeforeCollect.collect(),{status:'failed'})
    const wrongStop=await owned.prepareRuntimeCollection('switch-lldp','9','6')
    assert.equal(await wrongStop.provide({username:'fixture-cancelled-tamper',password:'secret',port:22}),'accepted')
    assert.equal(await wrongStop.stop(),undefined)
    const failedAc=await owned.prepareRuntimeCollection('ac-fit-ap-resources','9','6')
    assert.equal(await failedAc.recover(),false)
    assert.equal(await failedAc.provide({username:'fixture-uncertain',password:'secret',port:22}),'accepted')
    assert.equal((await failedAc.collect()).status,'failed')
    assert.equal(await failedAc.recover(),true)
    assert.equal((await failedAc.collect()).status,'failed')
    for(const op of ['mr-mesh-link','ac-mesh-link']){
      const failedMesh=await owned.prepareRuntimeCollection(op,'9','6')
      assert.equal(await failedMesh.recover(),false)
      assert.equal(await failedMesh.provide({username:'fixture-uncertain',password:'secret',port:22}),'accepted')
      assert.equal((await failedMesh.collect()).status,'failed')
      assert.equal(await failedMesh.recover(),true)
      assert.equal((await failedMesh.collect()).status,'failed')
    }
    for(const op of ['mr-mesh-link','ac-mesh-link']){
      const beforeDispatch=await owned.prepareRuntimeCollection(op,'9','6')
      assert.equal(await beforeDispatch.recover(),false)
      assert.equal(await beforeDispatch.provide({username:'fixture-uncertain',password:'secret',port:22}),'accepted')
      assert.equal(await beforeDispatch.cancel(),'unconfirmed')
      assert.equal(await beforeDispatch.recover(),false)
      // Main's retained actual prepared private request may now explicitly
      // recheck its own stop after an uncertain credential/cancel result.
      assert.equal(await beforeDispatch.recover(true),true)
      assert.deepEqual(await beforeDispatch.collect(),{status:'failed'})
    }
    const cancelled=await owned.prepareRuntimeCollection('ac-mesh-link','9','6')
    assert.equal(await cancelled.cancel(),'cancelled')
    assert.deepEqual(await cancelled.collect(),{status:'failed'})
    for(const operation of ['mr-mesh-link','ac-mesh-link','ac-fit-ap-resources','switch-lldp','switch-port-inventory','config-snapshot']){
      const prepared=await owned.prepareRuntimeCollection(operation,'9','6')
      assert.equal(prepared.scope.role,'BACKUP')
      if(operation==='switch-port-inventory'){
        const saved=await owned.localSshStatus('9','6')
        assert.equal(await prepared.provideSaved({...saved,address_id:'5'}),'failed')
        assert.equal(await prepared.provideSaved(saved),'accepted')
      }else assert.equal(await prepared.provide({username:'fixture',password:'secret',port:22}),'accepted')
      assert.equal((await prepared.collect()).status,'observed')
      assert.equal((await prepared.collect()).status,'failed')
    }
    const lldpStopped=await owned.prepareRuntimeCollection('switch-lldp','9','6')
    assert.equal(await lldpStopped.provide({username:'fixture-cancelled',password:'secret',port:22}),'accepted')
    const sealed=await lldpStopped.collect()
    assert.equal(sealed.status,'raw_only');assert.equal(sealed.reason,'cancelled');assert.equal(sealed.raw_receipt_sha256,digest)
    const lldpTampered=await owned.prepareRuntimeCollection('switch-lldp','9','6')
    assert.equal(await lldpTampered.provide({username:'fixture-cancelled-tamper',password:'secret',port:22}),'accepted')
    assert.equal((await lldpTampered.collect()).status,'unconfirmed')
    assert.equal(owned.runtimeTerminalEnabled,true)
    assert.equal(await owned.prepareRuntimeTerminal('999','6','SSH'),'failed')
    const cancelledTerminal=await owned.prepareRuntimeTerminal('9','6','SSH')
    assert.equal(await cancelledTerminal.cancel(),'cancelled')
    const terminal=await owned.prepareRuntimeTerminal('9','6','TELNET')
    assert.equal(terminal.scope.protocol,'TELNET')
    assert.deepEqual(await terminal.provide({username:'fixture',password:'secret',port:23}),{
      session_handle:1,device_id:9,address_id:6,role:'BACKUP',address:'192.0.2.1',protocol:'TELNET',state:'OPEN',
    })
    assert.equal(await terminal.provide({username:'fixture',password:'secret',port:23}),'failed')
    const savedTerminal=await owned.prepareRuntimeTerminal('9','6','SSH')
    assert.deepEqual(await savedTerminal.useSaved('a'.repeat(64)),{session_handle:2,device_id:9,address_id:6,role:'BACKUP',address:'192.0.2.1',protocol:'SSH',state:'OPEN'})
    assert.equal(await owned.prepareRuntimeSftpUpload('1','/home','new.bin',3,'a'.repeat(64)),'failed')
    const directory=await owned.prepareRuntimeSftpDirectory('2','/home','new dir')
    assert.equal(directory.scope.target,'/home/new dir');assert.match(directory.requestId,/^[0-9a-f]{32}$/)

    const upload=await owned.prepareRuntimeSftpUpload('2','/home','new.bin',3,'a'.repeat(64))
    assert.match(upload.requestId,/^[a-f0-9]{32}$/)
    assert.equal(upload.scope.target,'/home/new.bin')
    const unconfirmedTargets=[{device_id:'9',address_id:'6',ac_id:'3',role:'PRIMARY',address:'192.0.2.199'},{device_id:'10',address_id:'7',ac_id:'3',role:'BACKUP',address:'192.0.2.2'}]
    const uncertainBatch=await owned.startOpticalBatch(unconfirmedTargets)
    assert.equal(uncertainBatch.status,'unconfirmed')
    assert.match(uncertainBatch.batchId,/^[a-f0-9]{32}$/)
    assert.notEqual(uncertainBatch.batchId,batch.batchId)
    const batchStatus=await fetch(owned.baseUrl+'/api/v2/integer/catalog/fit-ap-optical/batch/status',{headers:{'X-NetConsole-Session':owned.token}})
    assert.equal(batchStatus.status,200)
    const group=await batchStatus.json()
    assert.equal(group.batch_id,uncertainBatch.batchId)
    assert.deepEqual(group.items,unconfirmedTargets)
    await owned.close(); owned=undefined
  } finally {if(owned)await owned.close().catch(()=>undefined);await unlink(executable);await rmdir(root)}
})

test('owned child local SSH configuration returns scoped boolean only and uses private exact commands', {
  skip: process.platform === 'win32' || /\s/u.test(process.execPath),
}, async () => {
  const root=await mkdtemp(join(tmpdir(),'netconsole-local-ssh-'))
  const executable=join(root,'fake.mjs')
  await writeFile(executable,`#!${process.execPath}
import {createServer} from 'node:http'
import {createInterface} from 'node:readline'
const input=createInterface({input:process.stdin})
const emit=value=>process.stdout.write(JSON.stringify(value)+'\\n')
let initial,server,configured=false
input.on('line',line=>{
 const msg=JSON.parse(line)
 if(!initial){
   initial=msg
   server=createServer((req,res)=>{
     res.setHeader('Cache-Control','no-store')
     res.end(JSON.stringify({model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',site_id:'8',launch_id:initial.launch_id}))
   })
   server.listen(0,'127.0.0.1',()=>emit({event:'listening',port:server.address().port,site_id:'8',site_choices:['8'],requested_launch_id:initial.launch_id,launch_id:initial.launch_id,local_ssh_configuration:true}))
 } else if(msg.command==='shutdown'){input.close();server.close(()=>emit({event:'closed'}));server.closeAllConnections()}
 else if(msg.command.startsWith('local-ssh-')){
   const result={event:msg.command,request_id:msg.request_id,status:'failed'}
   if(msg.site_id==='8'&&msg.launch_id===initial.launch_id&&msg.device_id==='9'&&msg.address_id==='6'){
     if(msg.command==='local-ssh-status'){
       result.status='accepted';result.credential={site_id:'8',device_id:'9',address_id:'6',configured,unreadable:false,role:'BACKUP',address:'192.0.2.1',scope_key:'a'.repeat(64)}
     } else if(msg.scope_key==='a'.repeat(64)&&msg.command==='local-ssh-save'&&msg.username==='fixture'&&msg.password==='synthetic'&&msg.port===22&&msg.replace_existing===configured){
       configured=true;result.status='accepted'
     } else if(msg.scope_key==='a'.repeat(64)&&msg.command==='local-ssh-reset'){configured=false;result.status='accepted'}
   }
   emit(result)
 }
})
`,{mode:0o700})
  let owned
  try {
    owned=await launchApprovedCatalog({operatorDirectory:join(root,'NetConsole-V2-Operator'),pythonExecutable:executable,backendSourceRoot:root},{surface:'product',timeoutMs:3000})
    assert.equal(await owned.localSshStatus('10','6'),'failed')
    const status=await owned.localSshStatus('9','6')
    assert.equal(status.configured,false)
    assert.equal(await owned.saveLocalSsh(status,{username:'fixture',password:'synthetic',port:22}),'accepted')
    const current=await owned.localSshStatus('9','6')
    assert.equal(current.configured,true)
    assert.equal('password' in current,false)
    assert.equal(await owned.resetLocalSsh(current),'accepted')
    assert.equal((await owned.localSshStatus('9','6')).configured,false)
    await owned.close();owned=undefined
  } finally {if(owned)await owned.close().catch(()=>undefined);await unlink(executable);await rmdir(root)}
})

test('ordinary native configuration maintenance prepares user backup and confirms only actual closed child', {
  skip: process.platform==='win32'||/\s/u.test(process.execPath),
}, async()=>{
  const root=await mkdtemp(join(tmpdir(),'netconsole-config-upgrade-'))
  const executable=join(root,'fake.mjs')
  await writeFile(executable,`#!${process.execPath}
import {createServer} from 'node:http'
import {createInterface} from 'node:readline'
const input=createInterface({input:process.stdin})
const emit=value=>process.stdout.write(JSON.stringify(value)+'\\n')
let initial,server,prepare
input.on('line',line=>{
 const msg=JSON.parse(line)
 if(!initial){
  initial=msg
  server=createServer((req,res)=>{
   if(req.headers['x-netconsole-session']!==initial.session_token){res.writeHead(403).end();return}
   res.setHeader('Cache-Control','no-store')
   res.end(JSON.stringify({model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',site_id:'8',launch_id:initial.launch_id}))
  })
  server.listen(0,'127.0.0.1',()=>emit({event:'listening',port:server.address().port,site_id:'8',site_choices:['8'],requested_launch_id:initial.launch_id,launch_id:initial.launch_id,config_schema_upgrade:true}))
 }else if(msg.command==='prepare-config-schema-upgrade'){
   if(msg.site_id==='8'&&msg.launch_id===initial.launch_id&&msg.backup_parent===process.cwd()){
      prepare=msg.request_id
      emit({event:'config-schema-prepare',request_id:msg.request_id,status:'prepared',target:msg.backup_parent+'/new-backup'})
   }else emit({event:'config-schema-prepare',request_id:msg.request_id,status:'failed'})
 }else if(msg.command==='stop-and-upgrade-config-schema'){
   const ok=msg.site_id==='8'&&msg.launch_id===initial.launch_id&&msg.prepare_id===prepare
   input.close()
   server.close(()=>{emit({event:'config-schema-upgrade',request_id:msg.request_id,status:ok?'upgraded':'failed'});emit({event:'closed'})})
   server.closeAllConnections()
 }else if(msg.command==='shutdown'){input.close();server.close(()=>emit({event:'closed'}));server.closeAllConnections()}
})
`,{mode:0o700})
  let owned
  try{
    owned=await launchApprovedCatalog({operatorDirectory:join(root,'NetConsole-V2-Operator'),pythonExecutable:executable,backendSourceRoot:root},{surface:'product',timeoutMs:5000})
    assert.equal(owned.configSchemaUpgradeConfirmed,false)
    assert.equal(await owned.prepareConfigSchemaUpgrade('relative'),'failed')
    assert.equal(await owned.prepareConfigSchemaUpgrade(join(root,'wrong')),'failed')
    const prepared=await owned.prepareConfigSchemaUpgrade(root)
    assert.equal(prepared.target,join(root,'new-backup'))
    assert.equal(owned.configSchemaUpgradeConfirmed,false)
    assert.equal((await owned.getBackendStatus()).state,'ready')
    assert.equal(await prepared.run(),'upgraded')
    assert.equal(owned.configSchemaUpgradeConfirmed,true)
    assert.equal((await owned.getBackendStatus()).state,'stopped')
    assert.equal(await prepared.run(),'failed')
    await owned.close();owned=undefined
  }finally{
    if(owned)await owned.close().catch(()=>undefined)
    await unlink(executable);await rmdir(root)
  }
})

test('MR switch-history capability requires exact private backup and actual closed child', {
  skip: process.platform==='win32'||/\s/u.test(process.execPath),
}, async()=>{
  const root=await mkdtemp(join(tmpdir(),'netconsole-mr-switch-upgrade-'))
  const executable=join(root,'fake.mjs')
  await writeFile(executable,`#!${process.execPath}
import {createServer} from 'node:http'
import {createInterface} from 'node:readline'
const input=createInterface({input:process.stdin})
const emit=value=>process.stdout.write(JSON.stringify(value)+'\\n')
let initial,server,prepare
input.on('line',line=>{
 const msg=JSON.parse(line)
 if(!initial){
  initial=msg
  server=createServer((req,res)=>{
   if(req.headers['x-netconsole-session']!==initial.session_token){res.writeHead(403).end();return}
   res.setHeader('Cache-Control','no-store')
   res.end(JSON.stringify({model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',site_id:'8',launch_id:initial.launch_id}))
  })
  server.listen(0,'127.0.0.1',()=>emit({event:'listening',port:server.address().port,site_id:'8',site_choices:['8'],requested_launch_id:initial.launch_id,launch_id:initial.launch_id,mr_switch_history_schema_upgrade:true,quick_ping_history_schema_upgrade:true}))
 }else if(msg.command==='prepare-config-schema-upgrade'){
   if(msg.site_id==='8'&&msg.launch_id===initial.launch_id&&msg.backup_parent===process.cwd()&&['MR_SWITCH_HISTORY_SCHEMA_V1','QUICK_PING_HISTORY_SCHEMA_V1'].includes(msg.capability)){
      prepare=msg.request_id
      emit({event:'config-schema-prepare',request_id:msg.request_id,status:'prepared',target:msg.backup_parent+'/new-backup'})
   }else emit({event:'config-schema-prepare',request_id:msg.request_id,status:'failed'})
 }else if(msg.command==='stop-and-upgrade-config-schema'){
   const ok=msg.site_id==='8'&&msg.launch_id===initial.launch_id&&msg.prepare_id===prepare
   input.close()
   server.close(()=>{emit({event:'config-schema-upgrade',request_id:msg.request_id,status:ok?'upgraded':'failed'});emit({event:'closed'})})
   server.closeAllConnections()
 }else if(msg.command==='shutdown'){input.close();server.close(()=>emit({event:'closed'}));server.closeAllConnections()}
})
`,{mode:0o700})
  let owned
  try{
    owned=await launchApprovedCatalog({operatorDirectory:join(root,'NetConsole-V2-Operator'),pythonExecutable:executable,backendSourceRoot:root},{surface:'product',timeoutMs:5000})
    assert.equal(owned.configSchemaUpgradeConfirmed,false)
    assert.equal(await owned.prepareQuickPingHistorySchemaUpgrade('relative'),'failed')
    const quickPingPrepared=await owned.prepareQuickPingHistorySchemaUpgrade(root)
    assert.equal(quickPingPrepared.target,join(root,'new-backup'))
    assert.equal(await owned.prepareMrSwitchHistorySchemaUpgrade('relative'),'failed')
    assert.equal(await owned.prepareMrSwitchHistorySchemaUpgrade(join(root,'wrong')),'failed')
    const prepared=await owned.prepareMrSwitchHistorySchemaUpgrade(root)
    assert.equal(prepared.target,join(root,'new-backup'))
    assert.equal(owned.configSchemaUpgradeConfirmed,false)
    assert.equal((await owned.getBackendStatus()).state,'ready')
    assert.equal(await prepared.run(),'upgraded')
    assert.equal(owned.configSchemaUpgradeConfirmed,true)
    assert.equal((await owned.getBackendStatus()).state,'stopped')
    assert.equal(await prepared.run(),'failed')
    await owned.close();owned=undefined
  }finally{
    if(owned)await owned.close().catch(()=>undefined)
    await unlink(executable);await rmdir(root)
  }
})

test('ordinary selected stopped-copy prepares user parent and confirms only actual closed child', {
  skip: process.platform==='win32'||/\s/u.test(process.execPath),
}, async()=>{
  const root=await mkdtemp(join(tmpdir(),'netconsole-selected-copy-'))
  const executable=join(root,'fake.mjs')
  await writeFile(executable,`#!${process.execPath}
import {createServer} from 'node:http'
import {createInterface} from 'node:readline'
const input=createInterface({input:process.stdin})
const emit=value=>process.stdout.write(JSON.stringify(value)+'\\n')
let initial,server,prepare
input.on('line',line=>{
 const msg=JSON.parse(line)
 if(!initial){
  initial=msg
  server=createServer((req,res)=>{
   if(req.headers['x-netconsole-session']!==initial.session_token){res.writeHead(403).end();return}
   res.setHeader('Cache-Control','no-store')
   res.end(JSON.stringify({model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',site_id:'8',launch_id:initial.launch_id}))
  })
  server.listen(0,'127.0.0.1',()=>emit({event:'listening',port:server.address().port,site_id:'8',site_choices:['8'],requested_launch_id:initial.launch_id,launch_id:initial.launch_id,selected_stopped_copy:true}))
 }else if(msg.command==='prepare-selected-stopped-copy'){
   if(msg.site_id==='8'&&msg.launch_id===initial.launch_id&&msg.backup_parent===process.cwd()){
      prepare=msg.request_id
      emit({event:'selected-stopped-copy-prepare',request_id:msg.request_id,status:'prepared',target:msg.backup_parent+'/new-backup'})
   }else emit({event:'selected-stopped-copy-prepare',request_id:msg.request_id,status:'failed'})
 }else if(msg.command==='stop-and-copy-selected-site'){
   const ok=msg.site_id==='8'&&msg.launch_id===initial.launch_id&&msg.prepare_id===prepare
   input.close()
   server.close(()=>{emit({event:'stopped-site-copy',request_id:msg.request_id,status:ok?'saved':'failed'});emit({event:'closed'})})
   server.closeAllConnections()
 }else if(msg.command==='shutdown'){input.close();server.close(()=>emit({event:'closed'}));server.closeAllConnections()}
})
`,{mode:0o700})
  let owned
  try{
    owned=await launchApprovedCatalog({operatorDirectory:join(root,'NetConsole-V2-Operator'),pythonExecutable:executable,backendSourceRoot:root},{surface:'product',timeoutMs:5000})
    assert.equal(await owned.prepareSelectedStoppedCopy('relative'),'failed')
    assert.equal(await owned.prepareSelectedStoppedCopy(join(root,'wrong')),'failed')
    const prepared=await owned.prepareSelectedStoppedCopy(root)
    assert.equal(prepared.target,join(root,'new-backup'))
    assert.equal((await owned.getBackendStatus()).state,'ready')
    assert.equal(await prepared.run(),'saved')
    assert.equal((await owned.getBackendStatus()).state,'stopped')
    assert.equal(await prepared.run(),'failed')
    await owned.close();owned=undefined
  }finally{
    if(owned)await owned.close().catch(()=>undefined)
    await unlink(executable);await rmdir(root)
  }
})

test('ordinary selected copy preview requires explicit Main confirmation and starts separate read-only owner',{
  skip:process.platform==='win32'||/\s/u.test(process.execPath),
},async()=>{
  const {runCatalogSiteWindows}=await import('./persistent-catalog-switch.mjs')
  const root=await mkdtemp(join(tmpdir(),'selected-reader-'))
  const executable=join(root,'fake.mjs'),directory=join(root,'copy'),manifest=join(root,'source.manifest.json')
  const digest='d'.repeat(64),origin='a'.repeat(64)
  await writeFile(executable,`#!${process.execPath}
import {createServer} from 'node:http'
import {createInterface} from 'node:readline'
const input=createInterface({input:process.stdin}),emit=value=>process.stdout.write(JSON.stringify(value)+'\\n')
let initial,server,copy
input.on('line',line=>{
 const msg=JSON.parse(line)
 if(!initial){
  initial=msg;copy=msg.copy_reader_digest!==undefined
  if(copy&&(msg.copy_reader_digest!=='${digest}'||msg.copy_reader_selection?.directory!==${JSON.stringify(directory)}||
    msg.copy_reader_selection?.manifest_path!==${JSON.stringify(manifest)})){process.exitCode=2;input.close();return}
  server=createServer((req,res)=>{
   if(req.headers['x-netconsole-session']!==initial.session_token){res.writeHead(403).end();return}
   res.setHeader('Cache-Control','no-store')
   res.end(JSON.stringify({model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',site_id:copy?'9':'8',launch_id:initial.launch_id,...(copy?{stopped_copy_readonly:true}:{})}))
  })
  server.listen(0,'127.0.0.1',()=>emit({event:'listening',port:server.address().port,site_id:copy?'9':'8',site_choices:[copy?'9':'8'],site_labels:copy?{'9':'备份局点'}:{'8':'原局点'},requested_launch_id:initial.launch_id,launch_id:initial.launch_id,...(copy?{stopped_copy_readonly:true}:{selected_stopped_copy:true})}))
 }else if(msg.command==='preview-copy-recovery'){
   const valid=msg.site_id==='8'&&msg.launch_id===initial.launch_id&&msg.directory&&msg.manifest_path&&msg.destination_parent
   if(valid)emit({event:'site-label-updated',site_id:'8',launch_id:initial.launch_id,name:'更名后的局点'})
   emit({event:'copy-recovery-preview',request_id:msg.request_id,status:valid?'prepared':'failed',...(valid?{preview:{site_id:'9',target:msg.destination_parent+'/new-copy',manifest_sha256:'e'.repeat(64)}}:{})})
 }else if(msg.command==='apply-copy-recovery'){
   emit({event:'copy-recovery-apply',request_id:msg.request_id,status:msg.preview_id?'saved':'failed'})
 }else if(msg.command==='preview-selected-copy-reader'){
   emit({event:'selected-copy-reader-preview',request_id:msg.request_id,status:'prepared',preview:{
     digest:'${digest}',site_id:'9',directory:msg.directory,manifest_path:msg.manifest_path,manifest_sha256:'${'e'.repeat(64)}',origin_binding:'${origin}'
   }})
 }else if(msg.command==='shutdown'){input.close();server.close(()=>emit({event:'closed'}));server.closeAllConnections()}
})
`,{mode:0o700})
  const owners=[]
  const approved={operatorDirectory:join(root,'NetConsole-V2-Operator'),pythonExecutable:executable,backendSourceRoot:root}
  try{
    await runCatalogSiteWindows({
      isStopping:()=>false,
      launch:async(request,context)=>{
        if(owners.length)assert.equal((await owners.at(-1).getBackendStatus()).state,'stopped')
        const owner=await launchApprovedCatalog(approved,request?.startsWith('copy:')
          ?{surface:'product',copyReaderDigest:request.slice(5),copyReaderSelection:context.copyReaderSelection,timeoutMs:5000}
          :{surface:'product',timeoutMs:5000})
        owners.push(owner);return owner
      },
      present:async owner=>{
        if(owners.length===1){
          assert.equal(owner.siteLabels['8'],'原局点')
          const updates=[];const unsubscribe=owner.onSiteLabelsChanged(labels=>updates.push(labels['8']))
          const recovery=await owner.prepareCopyRecovery(directory,manifest,root)
          unsubscribe()
          assert.deepEqual(updates,['更名后的局点'])
          assert.equal(owner.siteLabels['8'],'更名后的局点')
          assert.equal(recovery.target,join(root,'new-copy'))
          assert.equal(await recovery.run(),'saved')
          assert.equal(await recovery.run(),'failed')
          assert.equal((await owner.getBackendStatus()).state,'ready')
          const preview=await owner.previewSelectedCopyReader(directory,manifest)
          assert.equal(preview.siteId,'9')
          assert.equal(owner.copyReaderScope,undefined)
          assert.equal(preview.confirm(),true)
          assert.equal(preview.confirm(),false)
          assert.equal(owner.copyReaderScope.digest,digest)
          return 'copy:'+digest
        }
        assert.equal(owner.copyReadonly,true)
        assert.equal(owner.siteLabels['9'],'备份局点')
        assert.equal(owner.previewSelectedCopyReader,undefined)
        assert.equal(owner.prepareSelectedStoppedCopy,undefined)
        assert.equal(owner.prepareCopyRecovery,undefined)
        return undefined
      },
    })
    assert.equal(owners.length,2)
  }finally{for(const owner of owners)await owner.close().catch(()=>undefined);await unlink(executable);await rmdir(root)}
})

test('exact current Static upgrade preview returns unchanged without a write token', {
  skip: process.platform === 'win32' || /\s/u.test(process.execPath),
}, async () => {
  const root=await mkdtemp(join(tmpdir(),'netconsole-current-upgrade-'))
  const executable=join(root,'fake.mjs')
  await writeFile(executable,`#!${process.execPath}
import {createServer} from 'node:http'
import {createInterface} from 'node:readline'
const input=createInterface({input:process.stdin})
const emit=value=>process.stdout.write(JSON.stringify(value)+'\\n')
let initial,server
input.on('line',line=>{
 const msg=JSON.parse(line)
 if(!initial){
   initial=msg
   server=createServer((req,res)=>{
     if(req.headers['x-netconsole-session']!==initial.session_token){res.writeHead(401).end();return}
     res.setHeader('Cache-Control','no-store')
     res.end(JSON.stringify({model:'netconsole-v2-integer',schema_version:1,status:'ready',profile:'persistent-readonly',site_id:'8',launch_id:initial.launch_id}))
   })
   server.listen(0,'127.0.0.1',()=>emit({event:'listening',port:server.address().port,site_id:'8',site_choices:['8'],requested_launch_id:initial.launch_id,launch_id:initial.launch_id,selected_static_export:true,selected_static_upgrade:true}))
 } else if(msg.command==='shutdown'){input.close();server.close(()=>emit({event:'closed'}));server.closeAllConnections()}
 else if(msg.command==='preview-selected-static-upgrade'){
   emit({event:'static-upgrade-preview',request_id:msg.request_id,status:msg.path.endsWith('current.json')?'unchanged':'failed'})
 } else if(msg.command==='apply-selected-static-upgrade'){
   emit({event:'static-upgrade-apply',request_id:msg.request_id,status:'failed'})
 }
})
`,{mode:0o700})
  let owned
  try {
    owned=await launchApprovedCatalog({operatorDirectory:join(root,'NetConsole-V2-Operator'),pythonExecutable:executable,backendSourceRoot:root},{surface:'product',timeoutMs:3000})
    assert.equal(await owned.previewSelectedStaticUpgrade('D:\\current.json'),'unchanged')
    assert.equal(await owned.previewSelectedStaticUpgrade('D:\\wrong.json'),'failed')
    assert.equal(await owned.applySelectedStaticUpgrade('a'.repeat(32)),'failed')
    await owned.close();owned=undefined
  } finally {if(owned)await owned.close().catch(()=>undefined);await unlink(executable);await rmdir(root)}
})
