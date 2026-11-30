import { appendFileSync, mkdirSync, readFileSync, realpathSync } from 'node:fs'
import { basename, isAbsolute, join, relative, resolve } from 'node:path'

import { chromium } from '@playwright/test'

const [port, dataRoot, reportPath, deviceId] = process.argv.slice(2)
if (!/^\d+$/.test(port || '') || !isAbsolute(dataRoot || '') || !isAbsolute(reportPath || '')) {
  throw new Error('Usage: node tests/source-electron-route-acceptance.mjs <CDP port> <isolated data root> <new report directory> [device UUID]')
}
const ownedRoot = realpathSync(dataRoot)
const rootContainer = resolve(ownedRoot, '..')
if (basename(rootContainer).toLowerCase() !== 'netconsole' || basename(resolve(rootContainer, '..')).toLowerCase() !== 'test-data') {
  throw new Error('Expected a NetConsole isolation run directory')
}

const browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`)
let page
let viewport
try {
  const candidates = browser.contexts().flatMap(context => context.pages())
  for (const candidate of candidates) {
    if (/^http:\/\/127\.0\.0\.1:\d+\//.test(candidate.url()) && await candidate.evaluate(() => Boolean(window.netconsoleDesktop))) {
      page = candidate
      break
    }
  }
  if (!page) throw new Error('Source Electron page not found')
  const health = await page.evaluate(async () => {
    const { getHealth } = await import('/src/api/client.ts')
    return getHealth()
  })
  if (!['test', 'development'].includes(health.data_environment) || health.production_write_allowed || relative(ownedRoot, realpathSync(health.data_root)) !== '') {
    throw new Error('Renderer is not bound to the specified isolated test root')
  }

  if (health.data_environment === 'development') {
    const marker = JSON.parse(readFileSync(join(ownedRoot, 'runtime_mode.json'), 'utf8'))
    if (marker.created_from !== 'phase587-device-archive-fixture') throw new Error('Persistent source validation requires the synthetic device fixture')
  }
  await page.locator('.app-route-viewport').waitFor({ state: 'visible' })
  mkdirSync(reportPath)
  const report = join(reportPath, 'routes.jsonl')
  const record = row => appendFileSync(report, JSON.stringify({ at: new Date().toISOString(), ...row }) + '\n')
  const responseEvents = []
  const requestEvents = []
  const pageErrors = []
  page.on('request', request => {
    const { pathname } = new URL(request.url())
    if (pathname.startsWith('/api/')) requestEvents.push(pathname)
  })
  page.on('response', response => {
    const url = new URL(response.url())
    if (url.pathname.startsWith('/api/')) responseEvents.push({ path: url.pathname, status: response.status() })
  })
  page.on('pageerror', error => pageErrors.push(error.message))
  const routes = await page.evaluate(async () => {
    const router = document.querySelector('#app').__vue_app__.config.globalProperties.$router
    await router.isReady()
    return router.getRoutes()
      .filter(route => typeof route.name === 'string' && !route.redirect && route.components?.default)
      .map(route => ({ name: route.name, path: route.path, title: route.meta.title }))
  })
  record({ operation: 'manifest', routes, activeSite: health.active_site_id })
  const cdp = await page.context().newCDPSession(page)

  async function navigate(name, params, replace = false) {
    return page.evaluate(async ({ name, params, replace }) => {
      const router = document.querySelector('#app').__vue_app__.config.globalProperties.$router
      const result = await router[replace ? 'replace' : 'push']({ name, params })
      return { name: router.currentRoute.value.name, failure: result?.type ?? null }
    }, { name, params, replace })
  }

  async function observe(route, operation, action, screenshot = false) {
    const startResponses = responseEvents.length
    const startRequests = requestEvents.length
    const startErrors = pageErrors.length
    const start = performance.now()
    const outcome = await action()
    if (outcome?.name && outcome.name !== route.name) {
      record({ ...route, viewport, operation, status: 'NOT AVAILABLE', actual: outcome })
      return outcome
    }
    await page.locator('.app-route-viewport').waitFor({ state: 'visible' })
    await page.waitForFunction(() => !document.querySelector('.app-route-viewport > .route-loading'))
    const readyMs = Math.round(performance.now() - start)
    // A bounded observation window captures initial data and records longer requests as busy.
    await page.waitForTimeout(300)
    const view = await page.locator('.app-route-viewport').evaluate(element => ({
      busy: element.querySelectorAll('[aria-busy="true"], .el-skeleton, .el-loading-mask').length,
      alerts: [...element.querySelectorAll('[role="alert"]')].filter(node => node.getClientRects().length).length,
      emptyTables: [...element.querySelectorAll('.el-table__empty-block')].filter(node => node.getClientRects().length).length,
      content: [...element.children].some(node => node.getClientRects().length && node.textContent.trim()),
      overflowPx: Math.max(0, element.scrollWidth - element.clientWidth),
    }))
    const errors = pageErrors.slice(startErrors)
    const responses = responseEvents.slice(startResponses)
    const requests = requestEvents.slice(startRequests)
    const file = screenshot ? `${viewport.width}-${route.name}-${operation}.png` : null
    if (file) await page.screenshot({ path: join(reportPath, file), timeout: 10_000 })
    const status = view.content && !errors.length ? 'OBSERVED' : 'FAIL'
    record({ ...route, viewport, operation, status, readyMs, view, requests, responses, errors, screenshot: file })
    return outcome
  }

  for (const [width, height] of [[1920, 1080], [2560, 1440]]) {
    viewport = { width, height, mode: 'CDP viewport emulation' }
    await cdp.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false })
    for (const route of routes) {
      const params = route.name === 'device-detail' && deviceId ? { deviceId } : undefined
      if (route.path.includes(':') && !params) {
        record({ ...route, viewport, status: 'NOT AVAILABLE', reason: 'missing route fixture' })
        continue
      }
      try {
        const outcome = await observe(route, 'enter', () => navigate(route.name, params), true)
        if (outcome.name !== route.name) continue
        const parent = route.name === 'dashboard' ? 'tasks' : 'dashboard'
        await navigate(parent)
        await observe(route, 'return', async () => {
          await page.evaluate(async () => {
            const router = document.querySelector('#app').__vue_app__.config.globalProperties.$router
            router.back()
          })
          await page.waitForFunction(async name => document.querySelector('#app')?.__vue_app__?.config.globalProperties.$router.currentRoute.value.name === name, route.name)
        })
        await navigate(parent)
        await observe(route, 'reenter', () => navigate(route.name, params))
        await observe(route, 'reload', async () => {
          await page.reload({ waitUntil: 'domcontentloaded' })
          await page.waitForFunction(async name => document.querySelector('#app')?.__vue_app__?.config.globalProperties.$router.currentRoute.value.name === name, route.name)
        })
      } catch (error) {
        record({ ...route, viewport, status: 'FAIL', error: String(error) })
      }
    }
  }

  for (const { name, apiPath } of [
    { name: 'ac-controllers', apiPath: '/api/ac-management/deployments' },
    { name: 'tasks', apiPath: '/api/job-center/tasks' },
    { name: 'device-file-manager', apiPath: '/api/file-management/workspace/entries' },
  ]) {
    await navigate('dashboard')
    const matcher = url => url.pathname === apiPath
    const failRead = route => route.request().method() === 'GET'
      ? route.fulfill({ status: 500, json: { detail: 'Phase 5.8.7 isolated read fault' } })
      : route.fallback()
    await page.route(matcher, failRead)
    try {
      await navigate(name)
      const retry = page.locator('.app-route-viewport [role="alert"] button').filter({ hasText: /重试|Retry/ }).first()
      await retry.waitFor({ state: 'visible', timeout: 10_000 })
      await page.screenshot({ path: join(reportPath, `${name}-error.png`) })
      await page.unroute(matcher, failRead)
      await Promise.all([
        page.waitForResponse(response => matcher(new URL(response.url())) && response.ok()),
        retry.click(),
      ])
      const remaining = await retry.count()
      record({ name, operation: 'read-error-retry', status: 'HTTP RECOVERED', remainingAlerts: remaining })
    } catch (error) {
      record({ name, operation: 'read-error-retry', status: 'FAIL', error: String(error) })
    } finally {
      await page.unroute(matcher, failRead)
    }
  }
  const switchTargets = ['device-management', 'device-archives', 'tasks', 'ground-unattended', 'ground-unattended-replay', 'ac-controllers', 'device-file-manager']
  const switched = await page.evaluate(async (names) => {
    const router = document.querySelector('#app').__vue_app__.config.globalProperties.$router
    return Promise.all(names.map(async name => {
      const outcome = await router.push({ name })
      return { name, failure: outcome?.type ?? null }
    }))
  }, switchTargets)
  const activeRoute = await page.evaluate(() => document.querySelector('#app').__vue_app__.config.globalProperties.$router.currentRoute.value.name)
  record({ operation: 'rapid-switch', status: activeRoute === switchTargets.at(-1) ? 'OBSERVED' : 'FAIL', activeRoute, switched })
  await cdp.send('Emulation.clearDeviceMetricsOverride')
  await cdp.detach()
} finally {
  await browser.close()
}
