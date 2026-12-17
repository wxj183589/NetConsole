/** Run against an owned source Electron launched with --codex and NETCONSOLE_DEVTOOLS_PORT. */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { appendFileSync, openSync, closeSync } from 'node:fs'
import { createRequire } from 'node:module'
import { setTimeout as delay } from 'node:timers/promises'
import { parseArgs } from 'node:util'

const require = createRequire(new URL('../../apps/desktop_renderer/package.json', import.meta.url))
const { chromium } = require('@playwright/test')
const { values } = parseArgs({
  options: Object.fromEntries(['port', 'output', 'nav', 'refresh', 'switch', 'mixed-minutes', 'route', 'snapshot'].map(
    (name) => [name, { type: 'string' }],
  ).concat([['diagnostic-gc', { type: 'boolean' }], ['warm', { type: 'boolean' }]])),
})
function count(name, fallback, min = 0, max = Number.MAX_SAFE_INTEGER) {
  const value = Number(values[name] ?? fallback)
  assert.ok(Number.isSafeInteger(value) && value >= min && value <= max, 'Invalid --' + name)
  return value
}
const port = count('port', NaN, 1, 65535)
const config = {
  nav: count('nav', 500),
  refresh: count('refresh', 100),
  switch: count('switch', 100),
  mixedMinutes: count('mixed-minutes', 60),
}
assert.ok(values.output, 'Supply a new --output JSONL path in the isolated test run')
closeSync(openSync(values.output, 'wx'))
function record(kind, data = {}) {
  appendFileSync(values.output, JSON.stringify({ at: new Date().toISOString(), kind, ...data }) + '\n')
}

let browser
try {
  browser = await chromium.connectOverCDP('http://127.0.0.1:' + port)
  const context = browser.contexts()[0]
  const page = context.pages().find((candidate) => /^http:\/\/127\.0\.0\.1:\d+\//.test(candidate.url()))
  assert.ok(page, 'Owned source Electron page not found')
  const cdp = await context.newCDPSession(page)
  const system = await browser.newBrowserCDPSession()
  await cdp.send('Performance.enable')
  const metricsToKeep = new Set(['Documents', 'Frames', 'JSEventListeners', 'Nodes', 'JSHeapUsedSize', 'JSHeapTotalSize'])
  let requests = 0
  let pageErrors = 0
  let crashes = 0
  const active = new Set()
  const messages = new Map()
  const sockets = new Set()
  page.on('websocket', (socket) => {
    sockets.add(socket)
    socket.once('close', () => sockets.delete(socket))
  })
  page.on('request', (request) => {
    if (!/\/api\//.test(request.url())) return
    requests++
    active.add(request)
  })
  page.on('requestfinished', (request) => active.delete(request))
  page.on('requestfailed', (request) => active.delete(request))
  page.on('framenavigated', (frame) => {
    if (frame === page.mainFrame()) {
      active.clear()
      sockets.clear()
    }
  })
  page.on('pageerror', (error) => { pageErrors++; record('pageerror', { message: String(error) }) })
  page.on('crash', () => { crashes++; record('crash') })
  page.on('console', (message) => {
    if (!['warning', 'error'].includes(message.type())) return
    const text = message.text().split('\n')[0].slice(0, 250)
    messages.set(text, (messages.get(text) ?? 0) + 1)
  })
  const ready = () => page.locator('.app-route-viewport').waitFor({ timeout: 20000 })
  await ready()
  const paths = await page.evaluate(() =>
    document.querySelector('#app').__vue_app__.config.globalProperties.$router.getRoutes()
      .filter((route) => route.name && !route.redirect && !route.path.includes(':'))
      .map((route) => route.path),
  )
  record('start', { config, paths, route: values.route, diagnosticGc: !!values['diagnostic-gc'] })
  let seed = 586
  function randomPath() {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0
    return paths[Math.floor(seed / 4294967296 * paths.length)]
  }
  async function navigate(path) {
    return page.evaluate(async (target) => {
      const { $router: router, $pinia: pinia } = document.querySelector('#app').__vue_app__.config.globalProperties
      await pinia._s.get('workspace').openOrActivateRoute(target)
      return router.currentRoute.value.fullPath
    }, path)
  }
  async function sample(stage, i, collect = false) {
    if (collect) await cdp.send('HeapProfiler.collectGarbage')
    const { metrics } = await cdp.send('Performance.getMetrics')
    const domCounters = await cdp.send('Memory.getDOMCounters')
    const pids = (await system.send('SystemInfo.getProcessInfo')).processInfo.filter((process) => process.type === 'renderer').map((process) => process.id)
    const rendererRssBytes = process.platform !== 'win32' || pids.length === 0 ? null : JSON.parse(execFileSync(
      'powershell.exe',
      ['-NoProfile', '-Command', 'ConvertTo-Json -Compress -InputObject @(Get-Process -Id ' + pids.join(',') + " -ErrorAction SilentlyContinue | Select-Object Id,WorkingSet64)"],
      { encoding: 'utf8', timeout: 5000 },
    ))
    const state = await page.evaluate(() => {
      const workspace = document.querySelector('#app').__vue_app__.config.globalProperties.$pinia._s.get('workspace')
      return { openTabs: workspace.tabs.length, configuredCachedTabs: workspace.cachedTabs.length }
    })
    record(stage, { i, path: new URL(page.url()).pathname, requests, activeRequests: active.size, observedActiveWebSockets: sockets.size, domCounters, rendererRssBytes, state, metrics: Object.fromEntries(metrics.filter(({ name }) => metricsToKeep.has(name)).map(({ name, value }) => [name, value])) })
  }
  if (values.warm) {
    for (const path of paths) {
      for (let attempt = 1; ; attempt++) {
        await ready()
        try {
          const actual = await navigate(path)
          record('warm-route', { path, actual })
          break
        } catch (error) {
          if (attempt === 3 || !/Execution context was destroyed|Failed to fetch dynamically imported module/.test(String(error))) throw error
          record('warm-reload', { path, attempt, message: String(error) })
          await delay(500)
        }
      }
    }
    await page.reload({ waitUntil: 'domcontentloaded', timeout: 20000 })
    await ready()
    requests = 0
    pageErrors = 0
    active.clear()
    messages.clear()
  }
  await sample('initial', 0, true)
  for (let i = 1; i <= config.nav; i++) {
    if (values.route) await navigate('/')
    const target = values.route || randomPath()
    const actual = await navigate(target)
    if (actual !== target) record('route-redirect', { i, target, actual })
    await delay(125)
    if (i % 25 === 0 || i === config.nav) {
      await sample('nav', i)
      if (values['diagnostic-gc']) await sample('nav-after-gc', i, true)
    }
  }
  if (config.refresh) record('before-first-refresh', { navigationCount: config.nav })
  for (let i = 1; i <= config.refresh; i++) {
    await page.reload({ waitUntil: 'domcontentloaded', timeout: 20000 })
    await ready()
    if (i === 1 || i % 10 === 0 || i === config.refresh) await sample('refresh', i)
  }
  for (let i = 1; i <= config.switch; i++) {
    await navigate(randomPath())
    await page.evaluate(async () => {
      const workspace = document.querySelector('#app').__vue_app__.config.globalProperties.$pinia._s.get('workspace')
      if (workspace.activeTab && !workspace.activeTab.pinned) await workspace.closeTab(workspace.activeTab.id)
    })
    if (i % 10 === 0 || i === config.switch) await sample('open-close', i)
  }
  async function runMixedStep(i) {
    if (i % 15 === 1) {
      await navigate('/logs')
      await page.getByPlaceholder('搜索事件或详情').fill('启动')
      await page.getByRole('button', { name: '查询', exact: true }).click()
      return 'log-search'
    }
    if (i % 15 === 6) {
      await navigate('/devices/archive')
      await page.getByRole('textbox', { name: /搜索设备/ }).fill('192.0.2.')
      await page.getByRole('button', { name: '搜索', exact: true }).click()
      return 'archive-search'
    }
    if (i % 15 === 11) {
      await navigate('/rail-transit/ground-unattended-replay')
      await page.locator('.ground-page > header').getByRole('button', { name: '刷新', exact: true }).click()
      return 'ground-replay-refresh'
    }
    await navigate(randomPath())
    return 'route'
  }

  const mixedStart = Date.now()
  let mixedSteps = 0
  for (let i = 1; Date.now() - mixedStart < config.mixedMinutes * 60000; i++) {
    const action = await runMixedStep(i)
    if (i % 10 === 0) {
      await page.reload({ waitUntil: 'domcontentloaded', timeout: 20000 })
      await ready()
      await sample('mixed', i)
    }
    mixedSteps++
    record('mixed-step', { i, action })
    await delay(Math.max(0, Math.min(12000, config.mixedMinutes * 60000 - (Date.now() - mixedStart))))
  }
  await navigate('/')
  await sample('final-after-gc', 0, true)
  if (values.snapshot) {
    closeSync(openSync(values.snapshot, 'wx'))
    const chunk = ({ chunk }) => appendFileSync(values.snapshot, chunk)
    cdp.on('HeapProfiler.addHeapSnapshotChunk', chunk)
    try {
      await cdp.send('HeapProfiler.takeHeapSnapshot')
    } finally {
      cdp.off('HeapProfiler.addHeapSnapshotChunk', chunk)
    }
    record('snapshot', { path: values.snapshot })
  }
  record('complete', { requests, pageErrors, crashes, mixedSteps, console: Object.fromEntries(messages) })
  assert.equal(pageErrors + crashes, 0, 'Renderer errors recorded')
} catch (error) {
  record('error', { message: String(error) })
  console.error(String(error))
  process.exitCode = 1
} finally {
  await browser?.close()
}
