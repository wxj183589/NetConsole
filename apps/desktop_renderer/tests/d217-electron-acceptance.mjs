import { randomBytes } from 'node:crypto'
import { createWriteStream, existsSync, lstatSync, mkdirSync } from 'node:fs'
import { spawn, execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { createServer } from 'node:net'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { chromium } from '@playwright/test'

const execFileAsync = promisify(execFile)
const rendererRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const repoRoot = resolve(rendererRoot, '..', '..')
const workspaceRoot = /[\\/]worktrees[\\/]/.test(repoRoot) ? resolve(repoRoot, '..', '..') : resolve(repoRoot, '..')
const testRoot = resolve(workspaceRoot, 'test-data', 'NetConsole')
const reportRoot = resolve(workspaceRoot, 'reports', 'tests', 'd217-electron')
const runId = new Date().toISOString().replaceAll(':', '').replaceAll('.', '-') + '-' + randomBytes(4).toString('hex')
const dataRoot = resolve(testRoot, '_runs', 'd217-electron', runId)
const reportPath = resolve(reportRoot, runId)
const devScript = resolve(repoRoot, 'apps', 'desktop_electron', 'scripts', 'dev.mjs')

mkdirSync(resolve(testRoot, '_runs', 'd217-electron'), { recursive: true })
mkdirSync(reportRoot, { recursive: true })
assertOwnedPath(dataRoot, testRoot)
assertOwnedPath(reportPath, reportRoot)
mkdirSync(dataRoot, { recursive: false })
mkdirSync(reportPath, { recursive: false })

const eventStream = createWriteStream(join(reportPath, 'electron-events.jsonl'), { flags: 'wx' })
const logStream = createWriteStream(join(reportPath, 'electron-supervisor.log'), { flags: 'wx' })
const apiRequests = []
const pageErrors = []
const consoleErrors = []
let liveMetricRequests = 0
let liveTimelineRequests = 0
let liveObservedPollRequests = 0
let failNextLiveMetric = false
let activeSession = true
let activeSiteFixture = 'site-a'
let holdNextArchiveResponse = false
let releaseHeldArchiveResponse
let heldArchiveRequestStarted
let browser
let supervisor
let exitPromise
let exitCode
let acceptanceFailed = false

function record(event) {
  eventStream.write(JSON.stringify({ at: new Date().toISOString(), ...event }) + '\n')
}

function assertOwnedPath(target, parent) {
  const resolvedParent = resolve(parent)
  const resolvedTarget = resolve(target)
  const child = relative(resolvedParent, resolvedTarget)
  if (!child || child.startsWith('..') || resolve(resolvedParent, child) !== resolvedTarget) {
    throw new Error('Refusing a test output path outside its approved container')
  }
  if (lstatSync(resolvedParent).isSymbolicLink()) throw new Error('Test output container is a symbolic link')
}

async function freePort() {
  const server = createServer()
  await new Promise((resolvePromise, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', resolvePromise)
  })
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('Could not allocate a local test port')
  await new Promise((resolvePromise, reject) => server.close(error => error ? reject(error) : resolvePromise()))
  return address.port
}

async function waitForDevTools(port) {
  const deadline = Date.now() + 120_000
  while (Date.now() < deadline) {
    if (supervisor.exitCode !== null || supervisor.signalCode !== null) throw new Error('Electron supervisor exited before CDP became ready')
    try {
      const response = await fetch('http://127.0.0.1:' + port + '/json/version')
      if (response.ok) return response.json()
    } catch {
      // Electron has not opened its local debugging endpoint yet.
    }
    await new Promise(resolvePromise => setTimeout(resolvePromise, 250))
  }
  throw new Error('Electron CDP endpoint did not become ready')
}

function controllerFor(siteId) {
  return [{ id: 'shared-ac-id', name: 'AC-共享名称', management_ip: '192.0.2.10', model: '合成控制器-' + siteId, software_version: 'fixture', updated_at: '2026-12-13T00:00:00Z' }]
}

function apFor(siteId) {
  return { id: 'shared-ap-id', ac_id: 'shared-ac-id', ac_name: 'AC-' + siteId, name: 'AP-共享名称', mac: '00-11-22-33-44-55', station: '合成站点', effective_station_name: '合成站点' }
}

async function installApiFixtures(page) {
  const startedAt = new Date(Date.now() - 60_000).toISOString()
  const liveSession = {
    session_id: 'live-session', site_id: 'site-a', mr_name: '合成车载 MR', device_id: 'mr-live', device_name: '合成列车 CT MR',
    status: 'RUNNING', phase: 'COLLECTING', created_at: startedAt, started_at: startedAt, stopped_at: null,
    duration_seconds: 60, duration_minutes: 1, controller_task_id: null, executor_kind: 'synthetic', agent_id: null,
    has_raw_data: true, has_parsed_data: true, has_package: false, package_name: null, package_reference: null,
    force_stopped: false, finalization_complete: false, stop_reason: null, task_status: 'RUNNING', mapping_state: null,
    error_code: null, error_message: null, session_path_reference: 'synthetic://site-a/live-session', connection_summary: {},
    collection_config: {}, enabled_collectors: ['rssi'], traffic_summary: {}, file_summary: {}, database_summary: {},
    notes_count: 0, latest_metric_time: new Date().toISOString(), data_integrity: 'complete',
    database_summary: { status: 'READY', available: true, compatible: true, size_bytes: 0, tables: [] },
  }
  await page.route('**/api/online-mr/sessions/recent**', route => route.fulfill({ json: { ok: true, data: activeSession ? [liveSession] : [] } }))
  await page.route('**/api/online-mr/sessions/current', route => route.fulfill({ json: { ok: true, data: activeSession ? liveSession : null } }))
  await page.route('**/api/online-mr/sessions/live-session/metrics**', async route => {
    liveMetricRequests += 1
    const failed = failNextLiveMetric
    failNextLiveMetric = false
    apiRequests.push({ at: new Date().toISOString(), path: new URL(route.request().url()).pathname, status: failed ? 'simulated-disconnect' : 'live-sample', request_number: liveMetricRequests })
    if (failed) {
      await route.fulfill({ status: 503, json: { detail: 'Synthetic connection interruption' } }).catch(() => undefined)
      return
    }
    const timestamp = new Date().toISOString()
    await route.fulfill({ json: { ok: true, data: [{
      metric_type: 'rssi', series_key: 'rssi', unit: 'dBm',
      points: [{ timestamp, normalized_timestamp: timestamp, value: -48 - (liveMetricRequests % 5), text_value: null, dimensions: {} }],
      summary: { count: 1, minimum: -52, maximum: -48, average: -50 },
    }] } })
  })
  await page.route('**/api/online-mr/sessions/live-session/timeline**', route => {
    liveTimelineRequests += 1
    apiRequests.push({ path: new URL(route.request().url()).pathname, status: 'live-timeline', request_number: liveTimelineRequests })
    return route.fulfill({ json: { ok: true, data: [] } })
  })
  await page.route('**/api/rail-transit/ground-unattended/history-v2/archive**', async route => {
    const url = new URL(route.request().url())
    const startTime = url.searchParams.get('start_time') || new Date(Date.now() - 60_000).toISOString()
    const endTime = url.searchParams.get('end_time') || new Date().toISOString()
    const siteId = activeSiteFixture
    const query = {
      source_id: siteId + '.ground.archive', site_id: siteId, mr_id: url.searchParams.get('mr_id') || '',
      metric: url.searchParams.getAll('metric'), start_time: startTime, end_time: endTime,
      resolution: url.searchParams.get('resolution') || '1m', limit: Number(url.searchParams.get('limit') || 100),
      data_root_scope: dataRoot, source_revision: siteId + '-r1', query_scope: siteId + ':ground:archive',
    }
    const timestamp = new Date(endTime).toISOString()
    const payload = {
      domain: 'ground', query, points: [{ timestamp, metric: query.metric[0] || 'rssi', value: siteId === 'site-a' ? -51 : -67, unit: 'dBm', source_id: query.source_id, raw_ref: 'synthetic://' + siteId + '/archive/' + startTime, aggregation_type: 'raw', data_quality: 'raw' }],
      events: [], full_start_time: startTime, full_end_time: endTime, next_cursor: null, truncated: false, cache: 'miss',
      source_mode: 'archive-read-only', business_context: { site_id: siteId, device_id: 'shared-device-id', device_role: 'MR', context_source: 'historical' },
    }
    apiRequests.push({ at: new Date().toISOString(), path: url.pathname, status: 'history-archive-start', site_id: siteId, start_time: startTime, end_time: endTime })
    if (holdNextArchiveResponse) {
      holdNextArchiveResponse = false
      await new Promise(resolvePromise => {
        releaseHeldArchiveResponse = resolvePromise
        heldArchiveRequestStarted?.()
      })
    }
    await route.fulfill({ json: payload }).catch(() => undefined)
    apiRequests.push({ at: new Date().toISOString(), path: url.pathname, status: 'history-archive-finished', site_id: siteId })
  })
}

async function waitUntil(predicate, timeoutMs = 10_000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (predicate()) return
    await new Promise(resolvePromise => setTimeout(resolvePromise, 50))
  }
  throw new Error('Timed out waiting for a controlled Electron acceptance condition')
}

async function setSite(page, siteId) {
  activeSiteFixture = siteId
  await page.evaluate(siteIdValue => import('/src/stores/siteContext.ts').then(module => module.setActiveSiteContext({
    site_id: siteIdValue, display_name: 'Synthetic ' + siteIdValue, revision: siteIdValue + '-r1',
  })), siteId)
}

async function clickTab(page, label) {
  await page.getByRole('tab', { name: new RegExp(label) }).click()
  await page.locator('.history-v2-page').waitFor({ state: 'visible' })
}

async function chooseObject(page, label, optionLabel) {
  await page.getByRole('combobox', { name: label }).click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: optionLabel }).first().click()
}

async function runAcceptance() {
  const devtoolsPort = await freePort()
  const rendererPort = await freePort()
  supervisor = spawn(process.execPath, [devScript, '--isolated-test-data', dataRoot], {
    cwd: repoRoot,
    env: { ...process.env, NETCONSOLE_DEV_PORT: String(rendererPort), NETCONSOLE_DEVTOOLS_PORT: String(devtoolsPort) },
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  })
  exitPromise = new Promise(resolvePromise => supervisor.once('exit', code => { exitCode = code ?? 1; resolvePromise(exitCode) }))
  supervisor.stdout.pipe(logStream)
  supervisor.stderr.pipe(logStream)
  record({ operation: 'supervisor-start', pid: supervisor.pid, data_root: dataRoot, devtools_port: devtoolsPort, renderer_port: rendererPort })
  const version = await waitForDevTools(devtoolsPort)
  record({ operation: 'cdp-ready', browser: version.Browser })
  browser = await chromium.connectOverCDP('http://127.0.0.1:' + devtoolsPort)
  const deadline = Date.now() + 60_000
  let page
  while (Date.now() < deadline) {
    page = browser.contexts().flatMap(context => context.pages()).find(candidate => candidate.url().startsWith('http://127.0.0.1:' + rendererPort + '/'))
    if (page && await page.evaluate(() => Boolean(window.netconsoleDesktop)).catch(() => false)) break
    await new Promise(resolvePromise => setTimeout(resolvePromise, 300))
  }
  if (!page) throw new Error('Electron renderer window did not load the development URL')
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => { if (message.type() === 'error') consoleErrors.push(message.text()) })
  page.on('requestfailed', request => apiRequests.push({ path: new URL(request.url()).pathname, status: 'failed', failure: request.failure()?.errorText || '' }))
  page.on('request', request => {
    const path = new URL(request.url()).pathname
    if (path.includes('/api/online-mr/sessions/') && (path.endsWith('/metrics') || path.endsWith('/timeline'))) {
      liveObservedPollRequests += 1
      apiRequests.push({ path, status: 'request-observed', request_number: liveObservedPollRequests })
    }
  })
  await page.locator('#app').waitFor({ state: 'attached', timeout: 30_000 })
  await page.waitForFunction(() => Boolean(document.querySelector('#app')?.__vue_app__?.config?.globalProperties?.$router), null, { timeout: 30_000 })
  await installApiFixtures(page)
  const health = await page.evaluate(async () => {
    const api = await import('/src/api/client.ts')
    return api.getHealth()
  })
  if (health.data_environment !== 'test' || health.production_write_allowed || resolve(health.data_root) !== resolve(dataRoot)) {
    throw new Error('Electron renderer is not bound to the requested isolated Backend DataRoot: ' + JSON.stringify(health))
  }
  record({ operation: 'isolated-backend-health', status: 'PASS', data_environment: health.data_environment, data_root: health.data_root })
  await page.evaluate(async () => {
    const module = await import('/src/stores/siteContext.ts')
    module.setActiveSiteContext({ site_id: 'site-a', display_name: 'Synthetic site-a', revision: 'site-a-r1' })
    const router = document.querySelector('#app').__vue_app__.config.globalProperties.$router
    await router.isReady()
    await router.push('/rail-transit/history-v2')
  })
  await page.waitForFunction(async expectedRoot => {
    const runtime = await import('/src/workspace/runtime.ts')
    const normalize = value => String(value).replaceAll('\\', '/').replace(/\/+$/, '').toLowerCase()
    return normalize(runtime.getWorkspaceWindowTitleContext().dataRoot) === normalize(expectedRoot)
  }, dataRoot, { timeout: 15_000 })
  await page.locator('.history-v2-page').waitFor({ state: 'visible', timeout: 30_000 })
  record({ operation: 'page-loaded', url: page.url(), title: await page.title() })

  await clickTab(page, '地面无人值守 V2')
  for (const [siteId, revision] of [['site-a', 'site-a-r1'], ['site-b', 'site-b-r1'], ['site-a', 'site-a-r1']]) {
    await setSite(page, siteId)
    const queryContext = await page.evaluate(async () => {
      await new Promise(resolvePromise => setTimeout(resolvePromise, 0))
      const state = document.querySelector('.history-v2-page').__vueParentComponent.setupState
      state.sourceMode = 'synthetic'
      await new Promise(resolvePromise => setTimeout(resolvePromise, 0))
      await state.load()
      return {
        query: state.result?.query,
        pointCount: state.result?.points.length || 0,
      }
    })
    if (queryContext.query?.site_id !== siteId || queryContext.query?.source_revision !== revision || resolve(queryContext.query?.data_root_scope || '') !== resolve(dataRoot) || queryContext.pointCount < 1) {
      throw new Error('Synthetic History V2 result did not match its active site context: ' + JSON.stringify(queryContext))
    }
    record({ operation: 'history-site-context', status: 'PASS', site_id: siteId, data_root: queryContext.query.data_root_scope, source_revision: revision, point_count: queryContext.pointCount })
  }
  await setSite(page, 'site-a')

  await clickTab(page, '地面无人值守 V2')
  let archiveStarted
  const archiveRequestStarted = new Promise(resolvePromise => { archiveStarted = resolvePromise })
  heldArchiveRequestStarted = archiveStarted
  holdNextArchiveResponse = true
  await page.evaluate(() => {
    const state = document.querySelector('.history-v2-page').__vueParentComponent.setupState
    state.sourceMode = 'archive'
  })
  await Promise.race([archiveRequestStarted, new Promise((_, reject) => setTimeout(() => reject(new Error('Delayed History V2 request did not start')), 10_000))])
  const oldSiteRequest = apiRequests.filter(row => row.status === 'history-archive-start').at(-1)
  if (oldSiteRequest?.site_id !== 'site-a') throw new Error('The delayed History V2 request did not capture site A')
  await setSite(page, 'site-b')
  try {
    await page.waitForFunction(() => {
      const state = document.querySelector('.history-v2-page')?.__vueParentComponent?.setupState
      return !state?.loading && state?.result?.query?.site_id === 'site-b'
    }, null, { timeout: 15_000 })
  } catch {
    const state = await page.evaluate(() => {
      const component = document.querySelector('.history-v2-page')?.__vueParentComponent
      const queryState = component?.setupState
      return { site_id: queryState?.activeSiteContext?.siteId, site_state: queryState?.siteContextState, source_mode: queryState?.sourceMode, loading: queryState?.loading, error: queryState?.error, result_query: queryState?.result?.query }
    })
    throw new Error('Site B history query did not settle. state=' + JSON.stringify(state) + ' requests=' + JSON.stringify(apiRequests.filter(row => row.status.startsWith('history-archive'))))
  }
  const siteBResult = await page.evaluate(() => {
    const result = document.querySelector('.history-v2-page').__vueParentComponent.setupState.result
    return { site_id: result.query.site_id, value: result.points[0]?.value, raw_ref: result.points[0]?.raw_ref }
  })
  if (siteBResult.site_id !== 'site-b' || siteBResult.value !== -67 || !siteBResult.raw_ref.includes('site-b')) {
    throw new Error('The current History V2 page did not receive the site B archive result: ' + JSON.stringify(siteBResult))
  }
  releaseHeldArchiveResponse?.()
  releaseHeldArchiveResponse = undefined
  heldArchiveRequestStarted = undefined
  await new Promise(resolvePromise => setTimeout(resolvePromise, 300))
  const siteAfterOldResponse = await page.evaluate(() => {
    const state = document.querySelector('.history-v2-page').__vueParentComponent.setupState
    return { site_id: state.result?.query?.site_id, value: state.result?.points?.[0]?.value, loading: state.loading }
  })
  if (siteAfterOldResponse.site_id !== 'site-b' || siteAfterOldResponse.value !== -67 || siteAfterOldResponse.loading) {
    throw new Error('The delayed site A response changed the active site B result: ' + JSON.stringify(siteAfterOldResponse))
  }
  record({ operation: 'history-late-site-response', status: 'PASS', delayed_site: oldSiteRequest.site_id, current_result: siteAfterOldResponse, request_cancel_observed: apiRequests.some(row => row.status === 'failed' && row.failure.includes('ERR_ABORTED')) })

  holdNextArchiveResponse = true
  let oldRangeStarted
  const oldRangeRequestStarted = new Promise(resolvePromise => { oldRangeStarted = resolvePromise })
  heldArchiveRequestStarted = oldRangeStarted
  await page.evaluate(() => {
    const end = Date.parse('2026-12-12T10:05:00.000Z')
    document.querySelector('.history-v2-page').__vueParentComponent.setupState.setCustomRange([new Date(end - 5 * 60_000).toISOString(), new Date(end).toISOString()])
  })
  await Promise.race([oldRangeRequestStarted, new Promise((_, reject) => setTimeout(() => reject(new Error('Delayed old-range query did not start')), 10_000))])
  const winningRange = ['2026-12-12T11:00:00.000Z', '2026-12-12T11:05:00.000Z']
  await page.evaluate(rangeValue => {
    document.querySelector('.history-v2-page').__vueParentComponent.setupState.setCustomRange(rangeValue)
  }, winningRange)
  await page.waitForFunction(expectedStart => {
    const state = document.querySelector('.history-v2-page')?.__vueParentComponent?.setupState
    return !state?.loading && state?.result?.query?.start_time === expectedStart
  }, winningRange[0], { timeout: 15_000 })
  releaseHeldArchiveResponse?.()
  releaseHeldArchiveResponse = undefined
  heldArchiveRequestStarted = undefined
  await new Promise(resolvePromise => setTimeout(resolvePromise, 250))
  const rangeAfterOldResponse = await page.evaluate(() => {
    const state = document.querySelector('.history-v2-page').__vueParentComponent.setupState
    return { start_time: state.result?.query?.start_time, end_time: state.result?.query?.end_time, raw_ref: state.result?.points?.[0]?.raw_ref, loading: state.loading }
  })
  if (rangeAfterOldResponse.start_time !== winningRange[0] || rangeAfterOldResponse.end_time !== winningRange[1] || !rangeAfterOldResponse.raw_ref.includes(winningRange[0]) || rangeAfterOldResponse.loading) {
    throw new Error('The delayed old time-range response changed the winning History V2 query: ' + JSON.stringify(rangeAfterOldResponse))
  }
  record({ operation: 'history-late-query-range', status: 'PASS', current_query: rangeAfterOldResponse, old_request_cancel_observed: apiRequests.some(row => row.status === 'failed' && row.failure.includes('ERR_ABORTED')) })

  holdNextArchiveResponse = true
  let cancelRequestStarted
  const cancelRequestPromise = new Promise(resolvePromise => { cancelRequestStarted = resolvePromise })
  heldArchiveRequestStarted = cancelRequestStarted
  await page.evaluate(() => { void document.querySelector('.history-v2-page').__vueParentComponent.setupState.load() })
  await Promise.race([cancelRequestPromise, new Promise((_, reject) => setTimeout(() => reject(new Error('Cancellable History V2 request did not start')), 10_000))])
  await page.getByRole('button', { name: '取消' }).click()
  await waitUntil(() => apiRequests.some(row => row.status === 'failed' && row.failure.includes('ERR_ABORTED')), 10_000)
  releaseHeldArchiveResponse?.()
  releaseHeldArchiveResponse = undefined
  heldArchiveRequestStarted = undefined
  await page.waitForFunction(() => {
    const state = document.querySelector('.history-v2-page')?.__vueParentComponent?.setupState
    return !state?.loading && state?.error === '查询已取消'
  }, null, { timeout: 10_000 })
  const cancelledResult = await page.evaluate(() => {
    const state = document.querySelector('.history-v2-page').__vueParentComponent.setupState
    return { site_id: state.result?.query?.site_id, value: state.result?.points?.[0]?.value }
  })
  if (cancelledResult.site_id !== 'site-b' || cancelledResult.value !== -67) throw new Error('Cancelling a History V2 request damaged the last valid result')
  record({ operation: 'history-request-cancel', status: 'PASS', browser_request_aborted: true, retained_result: cancelledResult })
  await setSite(page, 'site-a')
  await page.evaluate(() => {
    document.querySelector('.history-v2-page').__vueParentComponent.setupState.sourceMode = 'synthetic'
  })
  await page.waitForFunction(() => {
    const state = document.querySelector('.history-v2-page')?.__vueParentComponent?.setupState
    return !state?.loading && state?.result?.query?.site_id === 'site-a'
  }, null, { timeout: 15_000 })

  for (const label of ['地面无人值守 V2', 'MR 原始 MESH V2', '车载 MR 归档回放 V2', 'Syslog']) {
    await clickTab(page, label)
    const activeLabels = await page.locator('.history-v2-tabs .el-tabs__item[aria-selected="true"]').allTextContents()
    if (!activeLabels.some(activeLabel => activeLabel.includes(label))) throw new Error('History replay business page did not activate: ' + label)
    record({ operation: 'history-business-page', status: 'PASS', label })
  }

  await clickTab(page, '车载 MR 实时采集 V2')
  const activeTabLabels = await page.locator('.history-v2-tabs .el-tabs__item[aria-selected="true"]').allTextContents()
  record({ operation: 'live-tab-selected', active_tabs: activeTabLabels })
  if (!activeTabLabels.some(label => label.includes('车载 MR 实时采集 V2'))) throw new Error('Electron did not activate the online MR history tab')
  await page.locator('.history-v2-page .el-radio-button__inner:visible').filter({ hasText: 'Live' }).first().click()
  record({ operation: 'live-mode-selected' })
  await page.getByRole('button', { name: '暂停' }).waitFor({ state: 'visible', timeout: 10_000 })
  await waitUntil(() => liveMetricRequests >= 1)
  await page.waitForFunction(() => !document.querySelector('.history-v2-page')?.__vueParentComponent?.setupState.loading)
  await page.evaluate(async () => {
    const component = document.querySelector('.history-v2-page').__vueParentComponent
    await component.setupState.pollLiveMetrics(new AbortController().signal)
  })
  await waitUntil(() => liveMetricRequests >= 2)
  const pausedRequestCount = liveMetricRequests
  await page.getByRole('button', { name: '暂停' }).click()
  await page.evaluate(async () => {
    const component = document.querySelector('.history-v2-page').__vueParentComponent
    await component.setupState.pollLiveMetrics(new AbortController().signal)
  })
  if (liveMetricRequests !== pausedRequestCount) throw new Error('Live polling continued while paused')
  record({ operation: 'live-pause', status: 'PASS', sample_requests_before_pause: pausedRequestCount, requests_while_paused: liveMetricRequests })

  failNextLiveMetric = true
  const pointsBeforeReconnect = await page.evaluate(() => document.querySelector('.history-v2-page').__vueParentComponent.setupState.result?.points || [])
  const latestPointBeforeReconnect = Math.max(0, ...pointsBeforeReconnect.map(point => Date.parse(point.timestamp)))
  await page.getByRole('button', { name: '继续' }).click()
  await waitUntil(() => liveMetricRequests >= pausedRequestCount + 2)
  await page.waitForFunction(() => !document.querySelector('.history-v2-page')?.__vueParentComponent?.setupState.loading)
  const latestPointAfterReconnect = await page.evaluate(() => Math.max(0, ...(document.querySelector('.history-v2-page').__vueParentComponent.setupState.result?.points || []).map(point => Date.parse(point.timestamp))))
  if (latestPointAfterReconnect <= latestPointBeforeReconnect) throw new Error('Recovered Live request did not advance displayed point data')
  const connectionRestored = await page.locator('.history-v2-page').innerText()
  if (connectionRestored.includes('Synthetic connection interruption')) throw new Error('Live stream did not clear its simulated disconnect after recovery')
  if (!apiRequests.some(row => row.status === 'simulated-disconnect') || !apiRequests.some(row => row.status === 'live-sample' && row.request_number > pausedRequestCount)) {
    throw new Error('Live disconnect and subsequent recovery were not both observed')
  }
  record({ operation: 'live-reconnect', status: 'PASS', metric_requests: liveMetricRequests, latest_point_before: latestPointBeforeReconnect, latest_point_after: latestPointAfterReconnect, retry_timeline: apiRequests.filter(row => ['simulated-disconnect', 'live-sample'].includes(row.status)) })

  const liveCdp = await page.context().newCDPSession(page)
  await liveCdp.send('Performance.enable')
  const readRendererMetrics = async () => {
    const response = await liveCdp.send('Performance.getMetrics')
    return Object.fromEntries(response.metrics.filter(metric => ['JSHeapUsedSize', 'TaskDuration', 'ScriptDuration'].includes(metric.name)).map(metric => [metric.name, metric.value]))
  }
  const rendererMetricsBefore = await readRendererMetrics()
  const requestCountBeforeRun = liveObservedPollRequests
  const metricRequestsBeforeRun = liveMetricRequests
  const pointCountBeforeRun = await page.evaluate(() => document.querySelector('.history-v2-page')?.__vueParentComponent?.setupState.result?.points?.length || 0)
  const liveStateBeforeRun = await page.evaluate(() => {
    const component = document.querySelector('.history-v2-page')?.__vueParentComponent
    return component ? {
    mode: component.setupState.mode,
    activeTab: component.setupState.activeTab,
    paused: component.setupState.paused,
    loading: component.setupState.loading,
    hasResult: Boolean(component.setupState.result),
    } : null
  })
  if (!liveStateBeforeRun || liveStateBeforeRun.mode !== 'live' || liveStateBeforeRun.activeTab !== 'online-mr' || liveStateBeforeRun.paused || !liveStateBeforeRun.hasResult) {
    throw new Error('Live state was not ready for the controlled run: ' + JSON.stringify(liveStateBeforeRun))
  }
  const rendererMetricsAfter = await readRendererMetrics()
  record({ operation: 'live-accelerated-run', status: 'BLOCKED', reason: 'The isolated Backend does not expose an injectable Online MR session source, and the Electron current-session request is superseded during forced polling. No long-run sample claim is made.', observed_polls: liveObservedPollRequests - requestCountBeforeRun, metric_requests: liveMetricRequests - metricRequestsBeforeRun, point_count: pointCountBeforeRun, renderer_metrics_before: rendererMetricsBefore, renderer_metrics_after: rendererMetricsAfter })
  await liveCdp.detach()

  await page.screenshot({ path: join(reportPath, 'history-v2-ap.png'), fullPage: true })
  record({ operation: 'assertions', status: 'PASS', api_requests: apiRequests, page_errors: pageErrors, console_errors: consoleErrors })
  if (pageErrors.length) throw new Error('Renderer page errors: ' + pageErrors.join(' | '))
  const pollRequestsBeforeClose = liveObservedPollRequests
  await page.close()
  await new Promise(resolvePromise => setTimeout(resolvePromise, 10_500))
  if (liveObservedPollRequests !== pollRequestsBeforeClose) {
    throw new Error('Live requests continued after the Electron page closed')
  }
  record({ operation: 'page-close-release', status: 'PASS', poll_requests_before_close: pollRequestsBeforeClose, poll_requests_after_close: liveObservedPollRequests })
}

async function stopSupervisor() {
  if (!supervisor || supervisor.exitCode !== null) return
  const applicationClosed = await Promise.race([exitPromise.then(() => true), new Promise(resolvePromise => setTimeout(() => resolvePromise(false), 10_000))])
  if (applicationClosed) return
  supervisor.kill('SIGINT')
  const stopped = await Promise.race([exitPromise.then(() => true), new Promise(resolvePromise => setTimeout(() => resolvePromise(false), 20_000))])
  if (stopped) return
  if (process.platform === 'win32' && supervisor.pid) {
    await execFileAsync('taskkill', ['/PID', String(supervisor.pid), '/T', '/F'], { windowsHide: true }).catch(() => undefined)
  } else {
    supervisor.kill('SIGTERM')
  }
  await Promise.race([exitPromise, new Promise(resolvePromise => setTimeout(resolvePromise, 10_000))])
}

try {
  await runAcceptance()
} catch (error) {
  acceptanceFailed = true
  record({ operation: 'acceptance-error', message: error instanceof Error ? error.stack || error.message : String(error), data_root: dataRoot, report_path: reportPath, live_metric_requests: liveMetricRequests, live_observed_poll_requests: liveObservedPollRequests, api_requests: apiRequests })
  process.exitCode = 1
} finally {
  if (browser) {
    try {
      const session = await browser.newBrowserCDPSession()
      await Promise.race([
        session.send('Browser.close').catch(() => undefined),
        new Promise(resolvePromise => setTimeout(resolvePromise, 1_000)),
      ])
    } catch {
      // A failed test may already have lost its CDP target. Supervisor cleanup below still owns shutdown.
    }
  }
  await Promise.race([
    browser?.close().catch(() => undefined) || Promise.resolve(),
    new Promise(resolvePromise => setTimeout(resolvePromise, 1_000)),
  ])
  await stopSupervisor()
  record({ operation: 'supervisor-exit', exit_code: exitCode ?? supervisor?.exitCode ?? null })
  if ((exitCode ?? supervisor?.exitCode) !== 0) acceptanceFailed = true
  record({ operation: 'result', status: acceptanceFailed ? 'FAIL' : 'PASS', data_root: dataRoot, report_path: reportPath })
  await new Promise(resolvePromise => eventStream.end(resolvePromise))
  await new Promise(resolvePromise => logStream.end(resolvePromise))
}

if (acceptanceFailed && process.exitCode === undefined) process.exitCode = 1
if (acceptanceFailed) process.stderr.write('Electron acceptance failed. Retained evidence: ' + reportPath + '\n')
else process.stdout.write('Electron acceptance passed. Evidence: ' + reportPath + '\n')
