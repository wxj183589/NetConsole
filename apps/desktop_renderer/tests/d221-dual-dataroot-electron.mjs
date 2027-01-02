import { createWriteStream, existsSync, lstatSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { spawn, execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { createServer } from 'node:net'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { randomBytes } from 'node:crypto'

import { chromium } from '@playwright/test'

const execFileAsync = promisify(execFile)
const rendererRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const repoRoot = resolve(rendererRoot, '..', '..')
const workspaceRoot = /[\\/]worktrees[\\/]/.test(repoRoot) ? resolve(repoRoot, '..', '..') : resolve(repoRoot, '..')
const taskId = 'd221-dual-dataroot'
const runId = new Date().toISOString().replaceAll(':', '').replaceAll('.', '-') + '-' + randomBytes(4).toString('hex')
const runsRoot = resolve(workspaceRoot, 'test-data', 'NetConsole', '_runs', taskId)
const dataRunRoot = resolve(runsRoot, runId)
const reportRoot = resolve(workspaceRoot, 'reports', 'tests', taskId)
const reportPath = resolve(reportRoot, runId)
const devScript = resolve(repoRoot, 'apps', 'desktop_electron', 'scripts', 'dev.mjs')
const fixtureModule = 'tests.support.d221_dual_dataroot_fixture'
const python = process.env.NETCONSOLE_PYTHON || resolve(repoRoot, '.venv', 'Scripts', 'python.exe')
const instances = []
const errors = []
const events = []
let failure

function assertOwnedPath(target, parent) {
  const parentPath = resolve(parent)
  const targetPath = resolve(target)
  const child = relative(parentPath, targetPath)
  if (!child || child === '..' || child.startsWith('..' + '\\') || child.startsWith('..' + '/') || resolve(parentPath, child) !== targetPath) {
    throw new Error('Refusing an output path outside its approved task container')
  }
  if (lstatSync(parentPath).isSymbolicLink()) throw new Error('Task output container must not be a symbolic link')
}

function record(event) {
  const value = { at: new Date().toISOString(), ...event }
  events.push(value)
  writeFileSync(join(reportPath, 'events.jsonl'), events.map((item) => JSON.stringify(item)).join('\n') + '\n', 'utf8')
}

async function freePort() {
  const server = createServer()
  await new Promise((resolvePromise, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', resolvePromise)
  })
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('Could not allocate a local port')
  await new Promise((resolvePromise, reject) => server.close((error) => error ? reject(error) : resolvePromise()))
  return address.port
}

async function waitForDevTools(instance) {
  const deadline = Date.now() + 120_000
  while (Date.now() < deadline) {
    if (instance.supervisor.exitCode !== null || instance.supervisor.signalCode !== null) {
      throw new Error(instance.label + ' Electron supervisor exited before CDP became ready')
    }
    try {
      const response = await fetch('http://127.0.0.1:' + instance.devToolsPort + '/json/version')
      if (response.ok) return response.json()
    } catch {
      // Electron is still starting its local debugging endpoint.
    }
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 250))
  }
  throw new Error(instance.label + ' Electron CDP endpoint did not become ready')
}

async function startInstance(fixture, suffix) {
  const instance = {
    ...fixture,
    label: fixture.label + suffix,
    devToolsPort: await freePort(),
    rendererPort: await freePort(),
    logPath: join(reportPath, 'electron-' + fixture.label + suffix + '.log'),
  }
  const log = createWriteStream(instance.logPath, { flags: 'wx' })
  instance.supervisor = spawn(process.execPath, [devScript, '--isolated-test-data', fixture.data_root], {
    cwd: repoRoot,
    env: {
      ...process.env,
      NETCONSOLE_DEV_PORT: String(instance.rendererPort),
      NETCONSOLE_DEVTOOLS_PORT: String(instance.devToolsPort),
    },
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  })
  instance.supervisor.stdout.pipe(log)
  instance.supervisor.stderr.pipe(log)
  instance.exitPromise = new Promise((resolvePromise) => instance.supervisor.once('exit', (code) => resolvePromise(code ?? 1)))
  instances.push(instance)
  record({ operation: 'instance-start', label: instance.label, supervisor_pid: instance.supervisor.pid, data_root: fixture.data_root, renderer_port: instance.rendererPort, devtools_port: instance.devToolsPort })
  const browserInfo = await waitForDevTools(instance)
  instance.browser = await chromium.connectOverCDP('http://127.0.0.1:' + instance.devToolsPort)
  const deadline = Date.now() + 60_000
  while (Date.now() < deadline) {
    instance.page = instance.browser.contexts().flatMap((context) => context.pages()).find((page) => page.url().startsWith('http://127.0.0.1:' + instance.rendererPort + '/'))
    if (instance.page && await instance.page.evaluate(() => Boolean(window.netconsoleDesktop)).catch(() => false)) break
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 300))
  }
  if (!instance.page) throw new Error(instance.label + ' Electron renderer did not load')
  instance.page.on('pageerror', (error) => errors.push({ label: instance.label, message: error.message }))
  await instance.page.locator('#app').waitFor({ state: 'attached', timeout: 30_000 })
  await instance.page.waitForFunction(() => {
    const router = document.querySelector('#app')?.__vue_app__?.config?.globalProperties?.$router
    return Boolean(router)
  }, null, { timeout: 30_000 })
  await instance.page.waitForFunction(async () => {
    const runtime = await import('/src/platform/runtime.ts')
    return runtime.getRuntimeConfig().hostType === 'electron'
  }, null, { timeout: 30_000 })
  const health = await instance.page.evaluate(async () => {
    const api = await import('/src/api/client.ts')
    return api.getHealth()
  })
  const normalize = (value) => resolve(String(value || '')).replaceAll('\\', '/').toLowerCase()
  if (health.data_environment !== 'test' || health.production_write_allowed || normalize(health.data_root) !== normalize(fixture.data_root)) {
    throw new Error(instance.label + ' Backend health did not confirm its isolated DataRoot: ' + JSON.stringify(health))
  }
  const context = await instance.page.evaluate(async () => {
    const store = await import('/src/stores/siteContext.ts')
    const api = await import('/src/api/siteStorage.ts')
    const runtime = await api.getActiveSiteRuntimeContext()
    return { context: store.getSiteContextSnapshot(), runtime }
  })
  if (context.context?.siteId !== fixture.site_id || context.runtime.active_site_id !== fixture.site_id) {
    throw new Error(instance.label + ' did not load the seeded active Site: ' + JSON.stringify(context))
  }
  const ownerPath = join(fixture.data_root, 'runtime', 'locks', 'netconsole-backend.lock')
  const backendOwner = JSON.parse(readFileSync(ownerPath, 'utf8'))
  if (resolve(backendOwner.data_root) !== resolve(fixture.data_root) || !Number.isInteger(backendOwner.pid)) {
    throw new Error(instance.label + ' Backend lock did not prove its PID, DataRoot and active Site: ' + JSON.stringify(backendOwner))
  }
  instance.backendPid = backendOwner.pid
  record({ operation: 'instance-ready', label: instance.label, electron_browser: browserInfo.Browser, data_root: health.data_root, site_id: context.context.siteId, source_revision: context.context.revision, backend_pid: instance.backendPid })
  await instance.page.evaluate(async () => {
    const router = document.querySelector('#app').__vue_app__.config.globalProperties.$router
    await router.isReady()
    await router.push('/rail-transit/history-v2')
  })
  await instance.page.locator('.history-v2-page').waitFor({ state: 'visible', timeout: 30_000 })
  const history = await instance.page.evaluate(async (fixtureValue) => {
    const page = document.querySelector('.history-v2-page')
    const state = page.__vueParentComponent.setupState
    const siteContextModule = await import('/src/stores/siteContext.ts')
    const activeSite = siteContextModule.getSiteContextSnapshot()
    state.sourceMode = 'archive'
    state.setCustomRange([fixtureValue.start_time, fixtureValue.end_time])
    await state.load()
    const adapterModule = await import('/src/adapters/historyV2.ts')
    const query = {
      ...adapterModule.defaultHistoryV2Query('ground'),
      site_id: fixtureValue.site_id, mr_id: 'd221-shared-mr', metric: ['mesh_state'],
      start_time: fixtureValue.start_time, end_time: fixtureValue.end_time, resolution: '1m',
      data_root_scope: fixtureValue.data_root, source_revision: activeSite?.revision || '',
      query_scope: 'ground:d221:shared-business-object',
    }
    const queried = await new adapterModule.ArchiveGroundDataAdapter().query(query)
    return {
      page_result: state.result,
      query: queried.query,
      points: queried.points,
      active_site: activeSite,
      page_errors: state.error,
      loading: state.loading,
    }
  }, fixture)
  if (history.active_site?.siteId !== fixture.site_id || history.query.site_id !== fixture.site_id || history.page_errors) {
    throw new Error(instance.label + ' History V2 page context/query failed: ' + JSON.stringify(history))
  }
  if (!history.page_result?.points?.length || history.page_result.points.every((point) => point.value !== Number(fixture.expected_rssi))) {
    throw new Error(instance.label + ' History V2 page did not render the actual archived metric: ' + JSON.stringify(history.page_result))
  }
  const meshPoint = history.points.find((point) => point.metric === 'mesh_state')
  if (!meshPoint || meshPoint.value !== 1 || !meshPoint.raw_ref?.includes(fixture.raw_file_id)) {
    throw new Error(instance.label + ' archive response did not contain its DataRoot Raw locator: ' + JSON.stringify(meshPoint))
  }
  if (!existsSync(fixture.raw_file) || !readFileSync(fixture.raw_file, 'utf8').includes('D221_RAW_MARKER_' + fixture.label)) {
    throw new Error(instance.label + ' Raw marker was not found in its own DataRoot')
  }
  instance.evidence = {
    label: instance.label, data_root: fixture.data_root, site_id: history.query.site_id,
    source_revision: history.active_site.revision, expected_rssi: Number(fixture.expected_rssi),
    actual_ping_values: history.page_result.points.map((point) => point.value),
    raw_ref: meshPoint.raw_ref, raw_file: fixture.raw_file,
    raw_marker: readFileSync(fixture.raw_file, 'utf8').trim(),
  }
  record({ operation: 'actual-backend-history-query', status: 'PASS', ...instance.evidence })
  return instance
}

async function stopInstance(instance) {
  if (!instance) return
  if (instance.browser) {
    try {
      const session = await instance.browser.newBrowserCDPSession()
      await Promise.race([session.send('Browser.close').catch(() => undefined), new Promise((resolvePromise) => setTimeout(resolvePromise, 1000))])
    } catch {
      // The renderer may already have closed during failure cleanup.
    }
    await instance.browser.close().catch(() => undefined)
  }
  if (instance.supervisor && instance.supervisor.exitCode === null) {
    const exited = await Promise.race([instance.exitPromise.then(() => true), new Promise((resolvePromise) => setTimeout(() => resolvePromise(false), 15_000))])
    if (!exited) {
      instance.supervisor.kill('SIGINT')
      await Promise.race([instance.exitPromise, new Promise((resolvePromise) => setTimeout(resolvePromise, 20_000))])
    }
  }
  record({ operation: 'instance-stop', label: instance.label, exit_code: instance.supervisor?.exitCode ?? null })
}

async function exerciseHistoryPageRaces(instance) {
  const page = instance.page
  const requests = []
  await page.evaluate(() => {
    const nativeFetch = window.fetch.bind(window)
    window.fetch = (input, init = {}) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      if (!url.includes('/api/rail-transit/ground-unattended/syslog-records')) return nativeFetch(input, init)
      return nativeFetch(input, { ...init, signal: undefined })
    }
  })
  await page.route('**/api/rail-transit/ground-unattended/syslog-records*', async (route) => {
    const request = { route, url: route.request().url(), settled: false }
    requests.push(request)
    record({ operation: 'synthetic-syslog-request', request_id: requests.length, url: request.url, classification: 'PLAYWRIGHT_NETWORK_LAYER_SYNTHETIC' })
    await new Promise((resolvePromise) => { request.release = resolvePromise })
  })
  const waitForRequest = async (count) => {
    const deadline = Date.now() + 15_000
    while (requests.length < count && Date.now() < deadline) await new Promise((resolvePromise) => setTimeout(resolvePromise, 50))
    if (requests.length < count) throw new Error('Timed out waiting for synthetic Syslog request ' + count)
    return requests[count - 1]
  }
  const fulfill = async (request, marker, status = 200) => {
    const parsed = new URL(request.url)
    const pageNumber = Number(parsed.searchParams.get('page') || 1)
    const current = {
      receive_time: '2026-12-13T01:00:00.000Z', device_time: '', source_ip: '192.0.2.21', severity: 'info',
      train_id: 'd221-train', train_no: 'D221', device_uuid: 'd221-device', mr_name: 'D221 MR', mr_role: 'CT',
      parse_status: 'parsed', raw_text: marker, global_receive_sequence: pageNumber, raw_file_id: 'raw-' + marker,
      raw_file_status: 'available', raw_line_number: pageNumber, archive_entry: '', event_type: marker,
    }
    await request.route.fulfill({
      status, contentType: 'application/json',
      body: JSON.stringify(status === 200 ? { items: [current], total: 400, page: pageNumber, page_size: 200, total_exact: true } : { detail: marker }),
    })
    request.settled = true
    request.release()
    record({ operation: 'synthetic-syslog-response', request_id: requests.indexOf(request) + 1, marker, status, page: pageNumber })
  }

  await page.getByRole('tab', { name: 'Syslog' }).click()
  const staleInitial = await waitForRequest(1)
  await page.locator('.history-v2-page').getByRole('button', { name: '取消' }).click()
  await page.locator('.history-v2-page').getByRole('button', { name: '查询' }).click()
  const currentFirstPage = await waitForRequest(2)
  await fulfill(currentFirstPage, 'D221_PAGE_CURRENT_A')
  await page.locator('.events-panel').getByRole('row').filter({ hasText: 'D221_PAGE_CURRENT_A' }).first().waitFor({ state: 'visible' })
  await fulfill(staleInitial, 'D221_OLD_INITIAL_ERROR', 503)
  await page.waitForTimeout(150)
  if (await page.locator('.events-panel').getByRole('row').filter({ hasText: 'D221_OLD_INITIAL_ERROR' }).count()) throw new Error('A late 503 replaced the current Syslog result')

  await page.locator('[aria-label="历史数据分页"]:visible').getByRole('button', { name: '下一页' }).click()
  const staleSecondPage = await waitForRequest(3)
  if (new URL(staleSecondPage.url).searchParams.get('page') !== '2') throw new Error('Pagination did not issue the expected second-page request')
  await page.locator('.history-v2-page').getByRole('button', { name: '取消' }).click()
  await page.locator('.history-v2-page').getByRole('button', { name: '查询' }).click()
  const currentRefresh = await waitForRequest(4)
  await fulfill(currentRefresh, 'D221_PAGE_CURRENT_B')
  await page.locator('.events-panel').getByRole('row').filter({ hasText: 'D221_PAGE_CURRENT_B' }).first().waitFor({ state: 'visible' })
  await fulfill(staleSecondPage, 'D221_OLD_PAGE_SUCCESS')
  await page.waitForTimeout(150)
  if (!(await page.locator('.events-panel').getByRole('row').filter({ hasText: 'D221_PAGE_CURRENT_B' }).count())) throw new Error('A late page response replaced the refreshed Syslog page')
  if (await page.locator('.events-panel').getByRole('row').filter({ hasText: 'D221_OLD_PAGE_SUCCESS' }).count()) throw new Error('A stale page response became visible')
  const paginationText = await page.locator('[aria-label="历史数据分页"]:visible').innerText()
  if (!paginationText.includes('第 1 页') || !paginationText.includes('范围共 400 条')) throw new Error('Current pagination state was not preserved: ' + paginationText)
  const currentRawLocator = await page.locator('.events-panel').getByRole('row').filter({ hasText: 'D221_PAGE_CURRENT_B' }).innerText()
  if (!currentRawLocator.includes('raw-D221_PAGE_CURRENT_B')) throw new Error('The current Syslog result lost its Raw locator')
  record({ operation: 'history-pagination-and-old-error-races', status: 'PASS', current_marker: 'D221_PAGE_CURRENT_B', pagination: paginationText, raw_locator_visible: true, classification: 'PLAYWRIGHT_NETWORK_LAYER_SYNTHETIC' })

  await page.locator('.history-v2-page').getByRole('button', { name: '查询' }).click()
  const pendingOnClose = await waitForRequest(5)
  await page.evaluate(async () => {
    const router = document.querySelector('#app').__vue_app__.config.globalProperties.$router
    await router.push('/')
  })
  await page.locator('.history-v2-page').waitFor({ state: 'detached' })
  await fulfill(pendingOnClose, 'D221_CLOSED_PAGE_LATE_SUCCESS')
  await page.evaluate(async () => {
    const router = document.querySelector('#app').__vue_app__.config.globalProperties.$router
    await router.push('/rail-transit/history-v2')
  })
  await page.locator('.history-v2-page').waitFor({ state: 'visible' })
  await page.getByRole('tab', { name: 'Syslog' }).click()
  const reopenedQuery = await waitForRequest(6)
  await fulfill(reopenedQuery, 'D221_PAGE_REOPENED')
  await page.locator('.events-panel').getByRole('row').filter({ hasText: 'D221_PAGE_REOPENED' }).first().waitFor({ state: 'visible' })
  if (errors.some((item) => item.label === instance.label)) throw new Error('Page close/reopen race produced an unhandled renderer error: ' + JSON.stringify(errors))
  record({ operation: 'history-pending-query-page-close', status: 'PASS', old_request_id: 5, reopened_request_id: 6, classification: 'PLAYWRIGHT_NETWORK_LAYER_SYNTHETIC' })
  await page.unroute('**/api/rail-transit/ground-unattended/syslog-records*')
}

async function prepareRun() {
  const approvedRunsParent = resolve(workspaceRoot, 'test-data', 'NetConsole', '_runs')
  const approvedReportsParent = resolve(workspaceRoot, 'reports', 'tests')
  if (!existsSync(approvedRunsParent) || !existsSync(approvedReportsParent)) throw new Error('Required approved test/report parent containers are missing')
  if (lstatSync(approvedRunsParent).isSymbolicLink() || lstatSync(approvedReportsParent).isSymbolicLink()) throw new Error('Approved test/report parent containers must not be symbolic links')
  mkdirSync(runsRoot, { recursive: true })
  mkdirSync(reportRoot, { recursive: true })
  assertOwnedPath(dataRunRoot, runsRoot)
  assertOwnedPath(reportPath, reportRoot)
  mkdirSync(dataRunRoot, { recursive: false })
  mkdirSync(reportPath, { recursive: false })
  const roots = ['A', 'B'].map((label) => {
    const dataRoot = resolve(dataRunRoot, label)
    mkdirSync(dataRoot, { recursive: false })
    assertOwnedPath(dataRoot, dataRunRoot)
    return dataRoot
  })
  if (!existsSync(python)) throw new Error('Project virtual environment Python is unavailable')
  const { stdout, stderr } = await execFileAsync(python, ['-m', fixtureModule, ...roots], {
    cwd: repoRoot,
    windowsHide: true,
    env: {
      ...process.env,
      PYTHONPATH: [resolve(repoRoot, 'src'), process.env.PYTHONPATH].filter(Boolean).join(';'),
    },
  })
  if (stderr.trim()) writeFileSync(join(reportPath, 'fixture-stderr.log'), stderr, 'utf8')
  const fixtures = JSON.parse(stdout.trim())
  writeFileSync(join(reportPath, 'fixture-manifest.json'), JSON.stringify(fixtures, null, 2) + '\n', 'utf8')
  record({ operation: 'synthetic-roots-ready', classification: 'SYNTHETIC_ISOLATED_FIXTURE', roots: fixtures })
  return fixtures
}

try {
  const fixtures = await prepareRun()
  const [rootA, rootB] = fixtures
  const instanceA = await startInstance(rootA, '-first')
  const instanceB = await startInstance(rootB, '-first')
  if (instanceA.evidence.site_id !== instanceB.evidence.site_id) throw new Error('The paired roots did not use the same Site ID')
  if (instanceA.evidence.data_root === instanceB.evidence.data_root) throw new Error('The paired Electron instances resolved to the same DataRoot')
  if (instanceA.evidence.expected_rssi === instanceB.evidence.expected_rssi) throw new Error('The paired fixtures did not contain distinct archived data')
  if (instanceA.evidence.source_revision === instanceB.evidence.source_revision) throw new Error('The paired roots did not produce distinct Site revisions')
  if (instanceA.evidence.raw_ref === instanceB.evidence.raw_ref) throw new Error('The paired roots did not produce distinct Raw locators')
  record({ operation: 'dual-root-isolation', status: 'PASS', same_site_id: instanceA.evidence.site_id, roots: [instanceA.evidence.data_root, instanceB.evidence.data_root], source_revisions: [instanceA.evidence.source_revision, instanceB.evidence.source_revision], raw_locators: [instanceA.evidence.raw_ref, instanceB.evidence.raw_ref] })
  await exerciseHistoryPageRaces(instanceA)
  await stopInstance(instanceB)
  await stopInstance(instanceA)
  const reopenedB = await startInstance(rootB, '-reopened')
  const reopenedA = await startInstance(rootA, '-reopened')
  if (reopenedB.evidence.raw_ref !== instanceB.evidence.raw_ref || reopenedB.evidence.expected_rssi !== instanceB.evidence.expected_rssi) throw new Error('DataRoot B changed its persisted source after Electron restart')
  if (reopenedA.evidence.raw_ref !== instanceA.evidence.raw_ref || reopenedA.evidence.expected_rssi !== instanceA.evidence.expected_rssi) throw new Error('DataRoot A changed its persisted source after Electron restart')
  record({ operation: 'dual-root-reopen', status: 'PASS', reopened_roots: [reopenedB.evidence.data_root, reopenedA.evidence.data_root] })
  await stopInstance(reopenedB)
  await stopInstance(reopenedA)
} catch (cause) {
  failure = cause
  record({ operation: 'acceptance-error', status: 'FAIL', message: cause instanceof Error ? cause.stack || cause.message : String(cause) })
} finally {
  for (const instance of [...instances].reverse()) await stopInstance(instance)
  record({ operation: 'result', status: failure ? 'FAIL' : 'PASS', run_id: runId, data_run_root: dataRunRoot, report_path: reportPath })
}

if (failure) {
  process.stderr.write('D2.21 dual DataRoot Electron acceptance failed. Evidence retained at ' + reportPath + '\n')
  process.exitCode = 1
} else {
  process.stdout.write('D2.21 dual DataRoot Electron acceptance passed. Evidence at ' + reportPath + '\n')
}
