import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  INTEGER_RUNTIME_FLAG,
  buildIntegerRuntimeSnapshotDocument,
  buildIntegerRuntimeSnapshotUrl,
  parseIntegerRuntimeArguments,
  runIntegerRuntimeBrowserWindow,
} from './integer-runtime-window.mjs'

const integerSite = Object.freeze({
  root: 'D:\\study\\NetConsole-Workspace\\test-data\\NetConsole\\_runs\\g5\\site',
  site_id: '9223372036854775807',
  launch_id: 'a'.repeat(32),
})
const snapshot = Object.freeze({
  kind: 'netconsole-v2-static-snapshot',
  schema: 1,
  site_id: integerSite.site_id,
  records: { devices: [] },
})

test('requires the explicit integer runtime switch and all isolated roots', () => {
  assert.throws(() => parseIntegerRuntimeArguments([]), /explicit --v2-integer-runtime/)
  assert.throws(() => parseIntegerRuntimeArguments([INTEGER_RUNTIME_FLAG]), /--integer-site-root is required/)
  assert.throws(() => parseIntegerRuntimeArguments([
    INTEGER_RUNTIME_FLAG,
    '--integer-site-root', integerSite.root,
    '--integer-site-id', integerSite.site_id,
    '--integer-launch-id', integerSite.launch_id,
    '--integer-logger-root', `${integerSite.root}-logger`,
    '--legacy-backend',
  ]), /does not accept --legacy-backend/)
  assert.deepEqual(parseIntegerRuntimeArguments([
    INTEGER_RUNTIME_FLAG,
    '--integer-site-root', integerSite.root,
    '--integer-site-id', integerSite.site_id,
    '--integer-launch-id', integerSite.launch_id,
    '--integer-logger-root', `${integerSite.root}-logger`,
  ]), {
    siteRoot: integerSite.root,
    siteId: integerSite.site_id,
    launchId: integerSite.launch_id,
    loggerRoot: `${integerSite.root}-logger`,
  })
})

test('normalizes canonical CLI site IDs at the typed ingress', () => {
  const parse = (siteId) => parseIntegerRuntimeArguments([
    INTEGER_RUNTIME_FLAG,
    '--integer-site-root', integerSite.root,
    '--integer-site-id', siteId,
    '--integer-launch-id', integerSite.launch_id,
    '--integer-logger-root', `${integerSite.root}-logger`,
  ]).siteId

  assert.equal(parse('7001'), 7001)
  assert.equal(parse(String(Number.MAX_SAFE_INTEGER)), Number.MAX_SAFE_INTEGER)
  assert.equal(parse('9007199254740992'), '9007199254740992')
  assert.equal(parse('9223372036854775807'), '9223372036854775807')

  for (const siteId of ['0', '01', '+7001', '-7001', '7001x', '7001.0', '9223372036854775808']) {
    assert.throws(() => parse(siteId), /integer-site-id/)
  }
})

test('renders the authenticated snapshot in a hidden BrowserWindow without leaking the token', async () => {
  const calls = []
  const runtime = { baseUrl: 'http://127.0.0.1:43127', stop: async () => calls.push('runtime.stop') }
  class FakeBrowserWindow {
    constructor(options) {
      this.options = options
      this.destroyed = false
    }

    async loadURL(url) {
      this.url = url
      calls.push('window.loadURL')
    }

    isDestroyed() { return this.destroyed }
    destroy() { this.destroyed = true; calls.push('window.destroy') }
  }

  const session = await runIntegerRuntimeBrowserWindow({
    BrowserWindow: FakeBrowserWindow,
    sessionToken: 'S'.repeat(32),
    integerSite,
    loggerRoot: `${integerSite.root}-logger`,
    pythonExecutable: 'python.exe',
    launchRuntime: async (options) => {
      calls.push({ launch: options })
      return runtime
    },
    readStaticSnapshot: async (options) => {
      calls.push({ snapshot: options })
      return snapshot
    },
  })

  assert.equal(session.window.options.show, false)
  assert.equal(session.window.options.webPreferences.sandbox, true)
  assert.ok(session.window.url.startsWith('data:text/html;charset=utf-8,'))
  assert.equal(decodeURIComponent(session.window.url).includes('9223372036854775807'), true)
  assert.equal(decodeURIComponent(session.window.url).includes('S'.repeat(32)), false)
  assert.equal(calls[0].launch.integerSite, integerSite)
  assert.equal(calls[1].snapshot.baseUrl, runtime.baseUrl)
  assert.equal(calls[1].snapshot.integerSite, integerSite)

  await session.stop()
  assert.deepEqual(calls.slice(-2), ['window.destroy', 'runtime.stop'])
})

test('loads a trusted Vue target in the caller-owned hidden BrowserWindow', async () => {
  const calls = []
  const runtime = { baseUrl: 'http://127.0.0.1:43127', stop: async () => calls.push('runtime.stop') }
  const existingWindow = {
    async loadURL(url) {
      this.url = url
      calls.push('window.loadURL')
    },
    isDestroyed: () => false,
    destroy: () => calls.push('window.destroy'),
  }
  const target = 'http://127.0.0.1:5173/?netconsole_host=electron&workspace_window_id=integer-test'
  const session = await runIntegerRuntimeBrowserWindow({
    BrowserWindow: class {},
    sessionToken: 'S'.repeat(32),
    integerSite,
    loggerRoot: `${integerSite.root}-logger`,
    pythonExecutable: 'python.exe',
    existingWindow,
    rendererTarget: target,
    launchRuntime: async () => runtime,
    readStaticSnapshot: async () => { throw new Error('static snapshot must not be read') },
    beforeLoad: async (receivedRuntime, receivedWindow, receivedToken) => {
      calls.push({ beforeLoad: receivedRuntime, receivedWindow, receivedToken })
    },
    waitForRendererReady: async () => calls.push('renderer.ready'),
  })

  assert.equal(session.window, existingWindow)
  assert.equal(existingWindow.url, target)
  assert.equal(target.includes('S'.repeat(32)), false)
  assert.equal(calls[0].beforeLoad, runtime)
  assert.equal(calls[0].receivedWindow, existingWindow)
  assert.equal(calls[0].receivedToken, 'S'.repeat(32))
  assert.deepEqual(calls.slice(1), ['window.loadURL', 'renderer.ready'])

  await session.stop()
  assert.deepEqual(calls.slice(-2), ['window.destroy', 'runtime.stop'])
})

test('stops the isolated backend and never creates a window when Static fails', async () => {
  let browserWindowCalls = 0
  let stopCalls = 0
  await assert.rejects(
    runIntegerRuntimeBrowserWindow({
      BrowserWindow: class {
        constructor() { browserWindowCalls += 1 }
      },
      sessionToken: 'S'.repeat(32),
      integerSite,
      loggerRoot: `${integerSite.root}-logger`,
      launchRuntime: async () => ({
        baseUrl: 'http://127.0.0.1:43127',
        stop: async () => { stopCalls += 1 },
      }),
      readStaticSnapshot: async () => { throw new Error('static snapshot rejected') },
    }),
    /static snapshot rejected/,
  )
  assert.equal(browserWindowCalls, 0)
  assert.equal(stopCalls, 1)
})

test('cleans up a hidden window if its local snapshot page cannot load', async () => {
  let windowDestroyed = false
  let stopCalls = 0
  await assert.rejects(
    runIntegerRuntimeBrowserWindow({
      BrowserWindow: class {
        async loadURL() { throw new Error('data page rejected') }
        isDestroyed() { return false }
        destroy() { windowDestroyed = true }
      },
      sessionToken: 'S'.repeat(32),
      integerSite,
      loggerRoot: `${integerSite.root}-logger`,
      launchRuntime: async () => ({
        baseUrl: 'http://127.0.0.1:43127',
        stop: async () => { stopCalls += 1 },
      }),
      readStaticSnapshot: async () => snapshot,
    }),
    /data page rejected/,
  )
  assert.equal(windowDestroyed, true)
  assert.equal(stopCalls, 1)
})

test('escapes snapshot text before putting it in the data document', () => {
  const document = buildIntegerRuntimeSnapshotDocument({ ...snapshot, evil: '<script>alert(1)</script>' })
  assert.equal(document.includes('<script>alert(1)</script>'), false)
  assert.equal(document.includes('&lt;script&gt;'), true)
  assert.ok(buildIntegerRuntimeSnapshotUrl(snapshot).startsWith('data:text/html;charset=utf-8,'))
})
