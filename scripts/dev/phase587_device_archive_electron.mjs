import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'
import { performance } from 'node:perf_hooks'
import { fileURLToPath } from 'node:url'

const [portText, expectedRoot, outputArg, mode = 'a'] = process.argv.slice(2)
const port = Number(portText)
if (!Number.isInteger(port) || port <= 0 || port > 65535 || !path.isAbsolute(expectedRoot ?? '') ||
    !path.isAbsolute(outputArg ?? '') || !['a', 'b', 'both'].includes(mode)) {
  throw new Error('Run from the Renderer directory: node <script> <cdp-port> <isolated-root> <report-directory> [a|b|both]')
}
const checkout = path.dirname(fileURLToPath(new URL('../../package.json', import.meta.url)))
const parent = path.dirname(checkout)
const workspace = path.basename(parent).toLowerCase() === 'worktrees' ? path.dirname(parent) : parent
const realBase = await fs.realpath(path.join(workspace, 'test-data', 'NetConsole'))
const realRoot = await fs.realpath(expectedRoot)
assert.equal(path.dirname(realRoot).toLowerCase(), realBase.toLowerCase())
assert.equal(realRoot.toLowerCase(), path.resolve(expectedRoot).toLowerCase())
const markerText = await fs.readFile(path.join(expectedRoot, 'runtime_mode.json'), 'utf8').catch(error => {
  if (error.code !== 'ENOENT') throw error
  return null
})
const persistent = markerText !== null
assert.ok(mode !== 'both' || persistent, 'Both Sites require a synthetic development candidate')
if (persistent) {
  const marker = JSON.parse(markerText)
  assert.equal(marker.mode, 'development')
  assert.equal(marker.created_from, 'phase587-device-archive-fixture')
}
const { chromium, expect } = createRequire(path.join(process.cwd(), 'package.json'))('@playwright/test')
const evidence = { expectedRoot, mode, requests: [], steps: [], screenshots: [] }
const browser = await chromium.connectOverCDP('http://127.0.0.1:' + port)
const page = browser.contexts().flatMap(context => context.pages()).find(p => /^https?:\/\/localhost:|^https?:\/\/127\.0\.0\.1:/.test(p.url()))
if (!page) throw new Error('No source Electron window')
page.setDefaultTimeout(12_000)
await fs.mkdir(outputArg, { recursive: true })

const archive = page.locator('.device-archive-list')
const management = page.locator('.device-management')
const archiveLinks = () => archive.locator('.el-table__body a')
const counts = (scope, name, value) => expect(scope.locator('.device-groups').getByRole('button', { name: name + ' (' + value + ')', exact: true })).toBeVisible()

page.on('response', response => {
  const url = new URL(response.url())
  if (url.pathname.startsWith('/api/device-management/')) {
    evidence.requests.push({ path: url.pathname, status: response.status(), elapsedMs: response.request().timing().responseEnd })
  }
})

async function run(name, procedure) {
  const started = performance.now()
  try {
    await procedure()
    evidence.steps.push({ name, status: 'PASS', elapsedMs: Math.round(performance.now() - started) })
  } catch (error) {
    evidence.steps.push({ name, status: 'FAIL', elapsedMs: Math.round(performance.now() - started), error: String(error) })
    throw error
  }
}

async function screenshot(name) {
  const file = path.join(outputArg, name + '.png')
  await page.screenshot({ path: file, animations: 'disabled' })
  evidence.screenshots.push(file)
}

async function navigate(name, query) {
  await page.evaluate(async route => {
    const router = document.querySelector('#app')?.__vue_app__?.config.globalProperties.$router
    if (!router) throw new Error('Vue Router unavailable')
    await router.push(route)
  }, { name, query })
}

async function assertFixtureRuntime(site) {
  const actual = await page.evaluate(async () => {
    const runtime = await window.netconsoleDesktop?.getRuntimeConfig()
    if (!runtime || new URL(runtime.apiBaseUrl).hostname !== '127.0.0.1') throw new Error('No local desktop runtime')
    const response = await fetch(runtime.apiBaseUrl + '/api/v1/storage/data-root', {
      headers: { 'X-NetConsole-Session': runtime.apiToken },
      credentials: 'include',
    })
    if (!response.ok) throw new Error('Data-root guard failed with HTTP ' + response.status)
    return response.json()
  })
  assert.equal(actual.storage_mode, persistent ? 'persistent' : 'isolated_test')
  assert.equal(actual.persistent, persistent)
  assert.equal(path.normalize(actual.data_root).toLowerCase(), path.normalize(expectedRoot).toLowerCase())
  assert.equal(actual.active_site_id, 'phase587-archive-' + site)
  assert.equal(actual.site_count, 2)
}

async function search(value) {
  await archive.getByRole('textbox', { name: '搜索设备' }).fill(value)
  await archive.getByRole('button', { name: '搜索', exact: true }).click()
}

async function testSite(site) {
  const label = site.toUpperCase()
  const other = site === 'a' ? 'B' : 'A'
  const prefix = site === 'a' ? '192.0.2.' : '198.51.100.'
  const total = site === 'a' ? 33 : 4
  const selected = site === 'a' ? 31 : 3
  const spare = total - selected - 1
  const deviceName = label + '-Archive-01'

  await run('verified isolated root and active fixture Site ' + label, () => assertFixtureRuntime(site))
  await run('archive defaults to all devices with isolated totals and groups', async () => {
    await navigate('device-archives')
    await counts(archive, '全部设备', total)
    await counts(archive, label + '-Primary', selected)
    await counts(archive, label + '-Spare', spare)
    await counts(archive, '未分组', 1)
    await expect(archive.locator('.device-groups').getByText(other + '-Primary')).toHaveCount(0)
    await expect(archive.getByRole('link', { name: deviceName })).toBeVisible()
    await screenshot(site + '-01-all-devices')
  })
  await run('filter group and search by management IP without crossing Site', async () => {
    await archive.getByRole('button', { name: label + '-Primary (' + selected + ')' }).click()
    await search(other === 'A' ? '192.0.2.' : '198.51.100.')
    await expect(archive.locator('.archive-main')).toHaveAttribute('data-state', 'empty')
    await search(prefix)
    await expect(archiveLinks()).toHaveCount(Math.min(selected, 30))
  })
  await run('restore group, management IP search and server page on detail return', async () => {
    if (site === 'a') {
      await archive.locator('.el-pagination .el-pager').getByText('2', { exact: true }).click()
      await expect(archiveLinks()).toHaveCount(1)
    }
    const link = archiveLinks().first()
    const href = await link.getAttribute('href')
    assert.match(href ?? '', /^\/devices\/[a-f\d-]{36}$/i)
    await link.click()
    await expect(page.locator('.device-detail-page')).toBeVisible()
    await page.getByRole('button', { name: '返回档案列表', exact: true }).click()
    await expect(archive.getByRole('textbox', { name: '搜索设备' })).toHaveValue(prefix)
    await expect(archive.getByRole('button', { name: label + '-Primary (' + selected + ')' })).toHaveAttribute('aria-pressed', 'true')
    await expect(archiveLinks()).toHaveCount(site === 'a' ? 1 : selected)
    await expect(archiveLinks().first()).toHaveAttribute('href', href)
    await screenshot(site + '-02-restored-query')
  })
  await run('move a fixture device in Device Management and retain UUID', async () => {
    await navigate('device-management')
    await counts(management, label + '-Primary', selected)
    await assertFixtureRuntime(site)
    const row = management.getByRole('row').filter({ hasText: deviceName })
    await row.locator('.el-checkbox').click()
    await management.getByRole('button', { name: '批量移动', exact: true }).click()
    const dialog = page.getByRole('dialog', { name: '设置分组', exact: true })
    await dialog.locator('.el-select__wrapper').click()
    await page.getByRole('option', { name: label + '-Spare', exact: true }).click()
    const assignment = page.waitForResponse(response => new URL(response.url()).pathname === '/api/device-management/groups/assign')
    await dialog.getByRole('button', { name: '确认', exact: true }).click()
    const response = await assignment
    assert.ok(response.ok(), 'Group assignment failed with HTTP ' + response.status())
    const movedUuid = response.request().postDataJSON().device_uuids[0]
    evidence.movedDevices ??= {}
    evidence.movedDevices[site] = movedUuid
    await counts(management, label + '-Primary', selected - 1)
    await counts(management, label + '-Spare', spare + 1)
    await navigate('device-archives')
    await archive.getByRole('button', { name: label + '-Spare (' + (spare + 1) + ')' }).click()
    await expect(archive.getByRole('link', { name: deviceName })).toHaveAttribute('href', '/devices/' + movedUuid)
    await screenshot(site + '-03-moved-device')
    await navigate('device-management')
    await counts(management, label + '-Spare', spare + 1)
    await expect(management.getByRole('row').filter({ hasText: deviceName })).toBeVisible()
  })
}

async function switchSite(next) {
  await navigate('system-settings', { section: 'site-storage' })
  const button = page.getByTestId('switch-site-phase587-archive-' + next)
  await button.click()
  await page.getByRole('button', { name: '确认切换局点', exact: true }).click()
  await expect(button).toHaveText('当前局点', { timeout: 30_000 })
  await assertFixtureRuntime(next)
}

try {
  if (mode === 'both') {
    await testSite('a')
    await run('switch to Site B during an outstanding Site A archive read', async () => {
      await navigate('device-archives')
      let finish
      let heldSite
      const release = new Promise(resolve => { finish = resolve })
      await expect(archive.locator('.archive-main')).toHaveAttribute('data-state', 'success')
      const pattern = url => url.pathname === '/api/device-management/devices'
      const handler = async route => {
        try {
          const response = await route.fetch()
          heldSite = (await response.json()).site_name
          await release
          await route.fulfill({ response })
        } catch {
          heldSite ??= null
        }
      }
      await page.route(pattern, handler, { times: 1 })
      try {
        await archive.getByRole('button', { name: '刷新', exact: true }).click()
        await expect.poll(() => heldSite).toBe('phase587-archive-a')
        await switchSite('b')
      } finally {
        finish()
        await page.unroute(pattern, handler)
      }
    })
    await testSite('b')
  } else {
    await testSite(mode)
  }
} catch (error) {
  evidence.error = String(error)
  await screenshot(mode + '-failure').catch(() => {})
  process.exitCode = 1
} finally {
  evidence.viewport = await page.evaluate(() => ({ width: innerWidth, height: innerHeight, scale: devicePixelRatio })).catch(() => null)
  await fs.writeFile(path.join(outputArg, 'archive-' + mode + '.json'), JSON.stringify(evidence, null, 2), 'utf8')
  await browser.close()
}
