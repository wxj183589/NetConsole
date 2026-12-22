import { randomBytes } from 'node:crypto'
import { createWriteStream, existsSync, lstatSync, mkdirSync } from 'node:fs'
import { spawn, spawnSync } from 'node:child_process'
import { createServer } from 'node:net'
import { dirname, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { chromium } from '@playwright/test'

const rendererRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const repoRoot = resolve(rendererRoot, '..', '..')
const workspaceRoot = /[\\/]worktrees[\\/]/.test(repoRoot) ? resolve(repoRoot, '..', '..') : resolve(repoRoot, '..')
const canonicalRunsRoot = resolve(workspaceRoot, 'test-data', 'NetConsole', '_runs')
const canonicalTestRoot = resolve(canonicalRunsRoot, 'd222-live')
const runId = new Date().toISOString().replaceAll(':', '').replaceAll('.', '-') + '-' + randomBytes(4).toString('hex')
const dataRoot = resolve(canonicalTestRoot, runId)
const devScript = resolve(repoRoot, 'apps', 'desktop_electron', 'scripts', 'dev.mjs')
const sessionId = 'd222-' + runId
let currentSessionId = sessionId
let supervisor
let browser
let page
let sequence = 0
let exitCode
let backendOrigin = ''
let sampleProducer
let previousProcessSample
const requests = []
let eventStream
let logStream

function record(event) {
  eventStream?.write(JSON.stringify({ at: new Date().toISOString(), ...event }) + '\n')
}

function assertOwnedPath(target, parent) {
  const root = resolve(parent)
  const candidate = resolve(target)
  const child = relative(root, candidate)
  if (!child || child.startsWith('..') || resolve(root, child) !== candidate) throw new Error('Test DataRoot escaped the task run directory')
  if (lstatSync(root).isSymbolicLink()) throw new Error('Test run container is a reparse point')
}

async function freePort() {
  const server = createServer()
  await new Promise((resolvePromise, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', resolvePromise)
  })
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('Could not allocate a local port')
  await new Promise((resolvePromise, reject) => server.close(error => error ? reject(error) : resolvePromise()))
  return address.port
}

async function waitUntil(predicate, timeoutMs = 20_000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (predicate()) return
    await new Promise(resolvePromise => setTimeout(resolvePromise, 50))
  }
  throw new Error('Timed out waiting for Live acceptance')
}

async function apiRequest(path, options = {}) {
  return page.evaluate(async ({ requestPath, requestOptions }) => {
    const client = await import('/src/api/client.ts')
    return client.apiRequest(requestPath, requestOptions)
  }, { requestPath: path, requestOptions: options })
}

async function appendSample(metrics) {
  const timestamp = new Date().toISOString()
  await apiRequest('/api/dev/online-mr-synthetic/sessions/' + encodeURIComponent(currentSessionId) + '/samples', {
    method: 'POST', body: JSON.stringify({ timestamp, metrics }),
  })
  return timestamp
}

function startSampleProducer(intervalMs = 5_000) {
  sampleProducer = setInterval(() => {
    const value = -45 - (Math.floor(Date.now() / intervalMs) % 8)
    void appendSample({ rssi: value, tx_busy: 10 + (Math.abs(value) % 18), ping_rtt: 1 + (Math.abs(value) % 5), ping_loss: 0 })
      .catch(error => record({ operation: 'sample-append-error', message: String(error) }))
  }, intervalMs)
}

async function prepareDataRoot() {
  if (!existsSync(canonicalRunsRoot) || lstatSync(canonicalRunsRoot).isSymbolicLink()) throw new Error('Canonical test-data run container is unavailable or unsafe')
  if (!existsSync(canonicalTestRoot)) mkdirSync(canonicalTestRoot, { recursive: false })
  if (lstatSync(canonicalTestRoot).isSymbolicLink()) throw new Error('Task test-data container is a reparse point')
  assertOwnedPath(dataRoot, canonicalTestRoot)
  mkdirSync(dataRoot, { recursive: false })
  eventStream = createWriteStream(resolve(dataRoot, 'electron-live-events.jsonl'), { flags: 'wx' })
  logStream = createWriteStream(resolve(dataRoot, 'electron-supervisor.log'), { flags: 'wx' })
  mkdirSync(resolve(dataRoot, 'config'), { recursive: true })
  mkdirSync(resolve(dataRoot, 'sites', 'site-a'), { recursive: true })
  const { writeFile } = await import('node:fs/promises')
  await writeFile(resolve(dataRoot, 'config', 'application.json'), JSON.stringify({ current_site: 'site-a' }), { flag: 'wx', encoding: 'utf8' })
  const python = resolve(repoRoot, '.venv', 'Scripts', 'python.exe')
  const initializeSiteDatabase = spawnSync(python, ['-c', [
    'import sys',
    'from pathlib import Path',
    'sys.path.insert(0, str(Path.cwd() / "src"))',
    'from netconsole.core.paths import PathResolver',
    'from netconsole.core.database import Database',
    'paths = PathResolver(app_root=Path.cwd(), data_root=Path(r"' + dataRoot + '"))',
    'Database(paths.site_db_path("site-a")).initialize()',
  ].join('; ')], {
    cwd: repoRoot,
    encoding: 'utf8',
    env: { ...process.env, NETCONSOLE_RUNTIME_MODE: 'test', NETCONSOLE_STORAGE_MODE: 'isolated_test', NETCONSOLE_DATA_ROOT: dataRoot },
  })
  if (initializeSiteDatabase.error || initializeSiteDatabase.status !== 0) {
    throw new Error('Could not initialize the isolated site database: ' + (initializeSiteDatabase.stderr || initializeSiteDatabase.error))
  }
  record({ operation: 'isolated-root-created', data_root: dataRoot })
}

async function launchElectron(rendererPort, devtoolsPort) {
  supervisor = spawn(process.execPath, [devScript, '--isolated-test-data', dataRoot, '--online-mr-synthetic'], {
    cwd: repoRoot,
    env: { ...process.env, NETCONSOLE_DEV_PORT: String(rendererPort), NETCONSOLE_DEVTOOLS_PORT: String(devtoolsPort) },
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  })
  supervisor.stdout.pipe(logStream)
  supervisor.stderr.pipe(logStream)
  supervisor.on('exit', code => { exitCode = code ?? 1 })
  const devtoolsDeadline = Date.now() + 120_000
  let ready = false
  while (Date.now() < devtoolsDeadline) {
    if (exitCode !== undefined) throw new Error('Electron supervisor exited early with ' + exitCode)
    try {
      const response = await fetch('http://127.0.0.1:' + devtoolsPort + '/json/version')
      if (response.ok) { ready = true; break }
    } catch {}
    await new Promise(resolvePromise => setTimeout(resolvePromise, 250))
  }
  if (!ready) throw new Error('Electron CDP endpoint did not start')
  browser = await chromium.connectOverCDP('http://127.0.0.1:' + devtoolsPort)
  const pageDeadline = Date.now() + 60_000
  while (Date.now() < pageDeadline) {
    page = browser.contexts().flatMap(context => context.pages()).find(candidate => candidate.url().startsWith('http://127.0.0.1:' + rendererPort + '/'))
    if (page && await page.evaluate(() => Boolean(window.netconsoleDesktop)).catch(() => false)) break
    await new Promise(resolvePromise => setTimeout(resolvePromise, 250))
  }
  if (!page) {
    const pages = browser.contexts().flatMap(context => context.pages()).map(candidate => candidate.url())
    throw new Error('Electron Renderer did not load. CDP pages: ' + JSON.stringify(pages))
  }
  page.on('request', request => {
    const url = new URL(request.url())
    if (!url.pathname.endsWith('/metrics')) return
    sequence += 1
    backendOrigin = url.origin
    requests.push({ sequence, url: request.url(), started_at_ms: Date.now(), at: new Date().toISOString() })
  })
  page.on('response', response => {
    const request = requests.findLast(row => row.url === response.url() && row.status === undefined)
    if (request) {
      request.status = response.status()
      request.elapsed_ms = Date.now() - request.started_at_ms
    }
  })
  page.on('pageerror', error => record({ operation: 'page-error', message: error.message }))
  page.on('console', message => { if (message.type() === 'error') record({ operation: 'console-error', message: message.text() }) })
  await page.locator('#app').waitFor({ state: 'attached', timeout: 30_000 })
  await page.waitForFunction(() => Boolean(document.querySelector('#app')?.__vue_app__), null, { timeout: 30_000 })
}

async function createSyntheticSession() {
  const session = await apiRequest('/api/dev/online-mr-synthetic/sessions', {
    method: 'POST',
    body: JSON.stringify({ site_id: 'site-a', session_id: sessionId, mr_name: 'MR-07', device_id: 7, device_name: 'Synthetic Train 07 MR' }),
  })
  currentSessionId = sessionId
  await appendSample({ rssi: -50, tx_busy: 12.5, ping_rtt: 3.1, ping_loss: 0 })
  const current = await apiRequest('/api/online-mr/sessions/current')
  if (current.data?.session_id !== sessionId || session.source_id !== 'synthetic-online-mr:' + sessionId) throw new Error('Synthetic session was not available through Online MR APIs')
  record({ operation: 'synthetic-session', status: 'PASS', session_id: sessionId, source_id: session.source_id })
}

async function openLivePage() {
  const health = await page.evaluate(async () => (await import('/src/api/client.ts')).getHealth())
  if (health.data_environment !== 'test' || health.production_write_allowed) throw new Error('Backend is not an isolated TEST runtime: ' + JSON.stringify(health))
  await page.evaluate(async () => {
    const site = await import('/src/stores/siteContext.ts')
    site.setActiveSiteContext({ site_id: 'site-a', display_name: 'Synthetic site-a', revision: 'site-a-r1' })
    const router = document.querySelector('#app').__vue_app__.config.globalProperties.$router
    await router.isReady()
    await router.push('/rail-transit/history-v2')
  })
  await page.locator('.history-v2-page').waitFor({ state: 'visible', timeout: 30_000 })
  await page.evaluate(async () => {
    const state = document.querySelector('.history-v2-page').__vueParentComponent.setupState
    state.activeTab = 'online-mr'
    await new Promise(resolvePromise => setTimeout(resolvePromise, 0))
    state.mode = 'live'
  })
  await page.waitForFunction(expected => {
    const state = document.querySelector('.history-v2-page')?.__vueParentComponent?.setupState
    return state?.mode === 'live' && state?.result?.business_context?.session_id === expected
  }, sessionId, { timeout: 30_000 })
  startSampleProducer()
  record({ operation: 'live-page', status: 'PASS', url: page.url(), health })
}

async function verifyHttpRecovery() {
  const startSequence = sequence
  await apiRequest('/api/dev/online-mr-synthetic/sessions/' + encodeURIComponent(currentSessionId) + '/failures', {
    method: 'POST', body: JSON.stringify({ statuses: [503, 502, 504] }),
  })
  const timestamp = await appendSample({ rssi: -47, tx_busy: 21, ping_rtt: 2.1, ping_loss: 0 })
  await waitUntil(() => sequence >= startSequence + 4, 50_000)
  await page.waitForFunction(expected => {
    const state = document.querySelector('.history-v2-page')?.__vueParentComponent?.setupState
    return state?.result?.points?.some(point => point.timestamp === expected)
  }, timestamp, { timeout: 30_000 })
  const statuses = requests.filter(row => row.sequence > startSequence).map(row => row.status)
  if (![503, 502, 504].every(status => statuses.includes(status)) || statuses.at(-1) !== 200) {
    throw new Error('HTTP 503/502/504 did not recover: ' + JSON.stringify(statuses))
  }
  record({ operation: 'http-recovery', status: 'PASS', statuses, latest_sample: timestamp })
}

async function verifyPauseResumeAndStop() {
  const beforePause = sequence
  await page.evaluate(() => { document.querySelector('.history-v2-page').__vueParentComponent.setupState.paused = true })
  await new Promise(resolvePromise => setTimeout(resolvePromise, 11_000))
  if (sequence !== beforePause) throw new Error('Live sent requests while paused')
  await page.evaluate(() => { document.querySelector('.history-v2-page').__vueParentComponent.setupState.paused = false })
  await waitUntil(() => sequence > beforePause, 15_000)
  record({ operation: 'pause-resume', status: 'PASS', requests_before_pause: beforePause, requests_after_resume: sequence })
}

async function verifyAbnormalRestartIsolation() {
  const previousSessionId = currentSessionId
  await apiRequest('/api/dev/online-mr-synthetic/sessions/' + encodeURIComponent(previousSessionId) + '/actions/crash', { method: 'POST' })
  const nextSessionId = previousSessionId + '-next'
  await apiRequest('/api/dev/online-mr-synthetic/sessions', {
    method: 'POST',
    body: JSON.stringify({ site_id: 'site-a', session_id: nextSessionId, mr_name: 'MR-08', device_id: 8, device_name: 'Synthetic Train 08 MR' }),
  })
  currentSessionId = nextSessionId
  const timestamp = await appendSample({ rssi: -39, tx_busy: 8, ping_rtt: 1.8 })
  await page.waitForFunction(({ expectedSessionId, expectedTimestamp }) => {
    const state = document.querySelector('.history-v2-page')?.__vueParentComponent?.setupState
    return state?.result?.business_context?.session_id === expectedSessionId
      && state?.result?.points?.some(point => point.timestamp === expectedTimestamp)
  }, { expectedSessionId: nextSessionId, expectedTimestamp: timestamp }, { timeout: 30_000 })
  await apiRequest('/api/dev/online-mr-synthetic/sessions/' + encodeURIComponent(previousSessionId), { method: 'DELETE' })
  record({ operation: 'abnormal-restart-isolation', status: 'PASS', previous_session_id: previousSessionId, current_session_id: nextSessionId, sample_time: timestamp })
}

function readProcessResources() {
  const command = [
    '$root = ' + Number(supervisor.pid),
    '$all = Get-CimInstance Win32_Process',
    '$ids = [System.Collections.Generic.HashSet[int]]::new()',
    '[void]$ids.Add($root)',
    '$changed = $true',
    'while ($changed) { $changed = $false; foreach ($process in $all) { if ($ids.Contains([int]$process.ParentProcessId) -and $ids.Add([int]$process.ProcessId)) { $changed = $true } } }',
    '$rows = @(); foreach ($processId in $ids) { $item = Get-Process -Id $processId -ErrorAction SilentlyContinue; if ($item) { $rows += [PSCustomObject]@{ pid = $item.Id; name = $item.ProcessName; cpu_seconds = $item.CPU; rss_bytes = $item.WorkingSet64 } } }',
    '$rows | ConvertTo-Json -Compress -Depth 3',
  ].join('; ')
  const result = spawnSync('powershell.exe', ['-NoProfile', '-Command', command], { encoding: 'utf8', windowsHide: true })
  if (result.error || result.status !== 0 || !result.stdout.trim()) {
    return { process_sample_status: 'BLOCKED', process_sample_error: result.stderr || String(result.error || 'no process data') }
  }
  const rows = JSON.parse(result.stdout.trim())
  const processes = Array.isArray(rows) ? rows : [rows]
  const cpuSeconds = processes.reduce((total, item) => total + Number(item.cpu_seconds || 0), 0)
  const sample = {
    process_sample_status: 'PASS',
    process_count: processes.length,
    rss_bytes: processes.reduce((total, item) => total + Number(item.rss_bytes || 0), 0),
    cpu_seconds: cpuSeconds,
    processes,
  }
  const now = Date.now()
  if (previousProcessSample) {
    const elapsedSeconds = Math.max(0.001, (now - previousProcessSample.at) / 1_000)
    sample.cpu_percent_since_previous = Math.max(0, (cpuSeconds - previousProcessSample.cpu_seconds) / elapsedSeconds * 100)
  }
  previousProcessSample = { at: now, cpu_seconds: cpuSeconds }
  return sample
}

async function runLongRun() {
  const durationMs = Number(process.env.D222_LIVE_DURATION_MINUTES || 30) * 60_000
  if (!Number.isFinite(durationMs) || durationMs < 0) throw new Error('D222_LIVE_DURATION_MINUTES must be a non-negative number')
  const startedAt = Date.now()
  const checkpoints = []
  while (Date.now() - startedAt < durationMs) {
    const nextCheckpoint = Math.min(60_000, durationMs - (Date.now() - startedAt))
    await new Promise(resolvePromise => setTimeout(resolvePromise, nextCheckpoint))
    const snapshot = await page.evaluate(() => {
      const state = document.querySelector('.history-v2-page')?.__vueParentComponent?.setupState
      const poller = state?.livePoller
      return {
        mode: state?.mode,
        activeTab: state?.activeTab,
        loading: state?.loading,
        point_count: state?.result?.points?.length || 0,
        session_id: state?.result?.business_context?.session_id || null,
        heap_bytes: performance.memory?.usedJSHeapSize ?? null,
        timer_count: poller?.timer == null ? 0 : 1,
        request_count: poller?.request ? 1 : 0,
        canvas_count: document.querySelectorAll('.history-v2-page canvas').length,
      }
    })
    const source = await apiRequest('/api/dev/online-mr-synthetic/sessions/' + encodeURIComponent(currentSessionId))
    const checkpoint = {
      elapsed_seconds: Math.round((Date.now() - startedAt) / 1_000),
      ...snapshot,
      samples: source.sample_count,
      metric_requests: sequence,
      latest_metric_request_ms: requests.at(-1)?.elapsed_ms ?? null,
      ...readProcessResources(),
    }
    checkpoints.push(checkpoint)
    record({ operation: 'live-long-run-checkpoint', ...checkpoint })
    if (snapshot.mode !== 'live' || snapshot.activeTab !== 'online-mr' || snapshot.session_id !== currentSessionId) {
      throw new Error('Live page context changed during long run: ' + JSON.stringify(checkpoint))
    }
    if (snapshot.point_count > 2_000) throw new Error('Live chart exceeded its bounded point budget')
  }
  const elapsedMinutes = (Date.now() - startedAt) / 60_000
  record({ operation: 'live-long-run-summary', elapsed_minutes: elapsedMinutes, checkpoints })
  return elapsedMinutes
}

async function verifyPollingStopsOnPageTransition() {
  const beforeStop = sequence
  await page.evaluate(async () => {
    const router = document.querySelector('#app').__vue_app__.config.globalProperties.$router
    await router.push('/')
  })
  await page.waitForFunction(() => !document.querySelector('.history-v2-page'), null, { timeout: 15_000 })
  await new Promise(resolvePromise => setTimeout(resolvePromise, 11_000))
  if (sequence !== beforeStop) throw new Error('Live continued polling after the History page was destroyed')
  record({ operation: 'page-transition-release', status: 'PASS', stopped_request_sequence: beforeStop })
}

async function runAcceptance() {
  await prepareDataRoot()
  const rendererPort = await freePort()
  const devtoolsPort = await freePort()
  await launchElectron(rendererPort, devtoolsPort)
  await createSyntheticSession()
  await openLivePage()
  await verifyHttpRecovery()
  await verifyPauseResumeAndStop()
  await verifyAbnormalRestartIsolation()
  const liveMinutes = await runLongRun()
  await verifyPollingStopsOnPageTransition()
  const ended = await apiRequest('/api/dev/online-mr-synthetic/sessions/' + encodeURIComponent(currentSessionId) + '/actions/end', { method: 'POST' })
  const cleaned = await apiRequest('/api/dev/online-mr-synthetic/sessions/' + encodeURIComponent(currentSessionId), { method: 'DELETE' }).catch(() => null)
  if (sampleProducer) clearInterval(sampleProducer)
  record({ operation: 'synthetic-session-cleanup', status: cleaned === null ? 'BLOCKED' : 'PASS', ended_state: ended.state })
  record({ operation: 'acceptance-summary', status: 'PASS', live_minutes: liveMinutes, request_count: sequence, backend_origin: backendOrigin })
}

async function shutdown() {
  if (browser) await browser.close().catch(() => undefined)
  if (sampleProducer) clearInterval(sampleProducer)
  if (supervisor && supervisor.exitCode === null) {
    supervisor.kill('SIGINT')
    await Promise.race([
      new Promise(resolvePromise => supervisor.once('exit', resolvePromise)),
      new Promise(resolvePromise => setTimeout(resolvePromise, 30_000)),
    ])
    if (supervisor.exitCode === null) supervisor.kill('SIGTERM')
  }
  eventStream?.end()
  logStream?.end()
}

const relativeRunPath = relative(canonicalTestRoot, dataRoot)
if (!relativeRunPath || relativeRunPath.startsWith('..')) throw new Error('Invalid canonical test DataRoot')
try {
  await runAcceptance()
} catch (error) {
  record({ operation: 'acceptance-summary', status: 'FAIL', error: String(error), data_root: dataRoot })
  process.exitCode = 1
  throw error
} finally {
  await shutdown()
}
