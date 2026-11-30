import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { isAbsolute, resolve } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'

const [portArgument, scenario = 'both', evidenceDirectory] = process.argv.slice(2)
const port = Number(portArgument)
assert(Number.isInteger(port) && port >= 1 && port <= 65535, 'Provide the isolated source Electron CDP port')
assert(['manual', 'scheduled', 'both'].includes(scenario), 'Scenario must be manual, scheduled, or both')
assert(evidenceDirectory && isAbsolute(evidenceDirectory), 'Provide an absolute task evidence directory')
await mkdir(evidenceDirectory, { recursive: true })

const rendererRequire = createRequire(new URL('../../apps/desktop_renderer/package.json', import.meta.url))
const { chromium } = rendererRequire('@playwright/test')
const cdpUrl = `http://127.0.0.1:${port}`
const state = page => page.evaluate(() => window.netconsoleDesktop.getDailyRestartState())
const backend = page => page.evaluate(async () => (await window.netconsoleDesktop.getRuntimeConfig()).apiBaseUrl)

async function browserId() {
  const response = await fetch(`${cdpUrl}/json/version`, { signal: AbortSignal.timeout(1500) })
  assert(response.ok, 'Electron CDP must be available')
  return (await response.json()).webSocketDebuggerUrl
}

async function openSettings(previousId, timeout = 50_000) {
  const deadline = Date.now() + timeout
  let cause
  while (Date.now() < deadline) {
    let browser
    try {
      const id = await browserId()
      if (id === previousId) {
        await delay(400)
        continue
      }
      browser = await chromium.connectOverCDP(cdpUrl, { timeout: 5000, artifactsDir: evidenceDirectory })
      const page = browser.contexts()[0]?.pages().find(candidate => candidate.url().startsWith('http://127.0.0.1:'))
      if (!page) throw new Error('Waiting for the source Electron main window')
      await page.goto(new URL('/settings', page.url()).href, { timeout: 10_000, waitUntil: 'domcontentloaded' })
      await page.locator('.restart-settings input[type=time]').waitFor({ timeout: 10_000 })
      return { id, browser, page }
    } catch (error) {
      cause = error
      await browser?.close().catch(() => undefined)
      await delay(400)
    }
  }
  throw new Error('The replacement Electron did not become interactive', { cause })
}

const labels = {
  now: /^(立即重启|Restart now)$/,
  save: /^(保存|Save)$/,
  recovered: /已恢复|Recovered/,
}

async function saveSchedule(page, { enabled, time }) {
  const start = await state(page)
  if (start.enabled === enabled && start.time === time) return
  const panel = page.locator('.restart-settings')
  const toggle = panel.getByRole('checkbox')
  const toggleLabel = panel.locator('.el-checkbox')
  if (start.enabled !== enabled || !start.enabled) {
    await toggleLabel.click()
  }
  if (time !== start.time) {
    if (!await toggle.isChecked()) await toggleLabel.click()
    await panel.locator('input[type=time]').fill(time)
  }
  if ((await toggle.isChecked()) !== enabled) await toggleLabel.click()
  await panel.getByRole('button', { name: labels.save }).click()
  await page.waitForFunction(
    async expected => {
      const actual = await window.netconsoleDesktop.getDailyRestartState()
      return actual.enabled === expected.enabled && actual.time === expected.time
    },
    { enabled, time },
  )
}

let connection = await openSettings()
const original = await state(connection.page)
const evidence = { initial: original, restarts: [] }
try {
  for (const kind of scenario === 'both' ? ['manual', 'scheduled'] : [scenario]) {
    const { id, page, browser } = connection
    const started = Date.now()
    const oldBackend = await backend(page)
    let due = null
    if (kind === 'manual') {
      await page.locator('.restart-settings').getByRole('button', { name: labels.now }).click()
      const confirm = page.getByRole('dialog').getByRole('button', { name: labels.now })
      await confirm.waitFor()
      await confirm.click().catch(error => {
        if (browser.isConnected()) throw error
      })
    } else {
      const nextMinute = new Date(Date.now() + 80_000)
      const time = [nextMinute.getHours(), nextMinute.getMinutes()].map(value => String(value).padStart(2, '0')).join(':')
      await saveSchedule(page, { enabled: true, time })
      due = (await state(page)).nextRestartAt
      assert(due && Date.parse(due) > started, 'The scheduled trigger must be in the future')
    }
    const timeout = due ? Math.max(50_000, Date.parse(due) - Date.now() + 50_000) : 50_000
    connection = await openSettings(id, timeout)
    await browser.close().catch(() => undefined)
    await connection.page.waitForFunction(async after => {
      const lastResult = (await window.netconsoleDesktop.getDailyRestartState()).lastResult
      return lastResult?.outcome === 'recovered' && Date.parse(lastResult.at) >= after
    }, started, { timeout: 15_000 })
    await connection.page.locator('.restart-settings').getByText(labels.recovered).waitFor({ timeout: 20_000 })
    const newBackend = await backend(connection.page)
    evidence.restarts.push({ kind, due, oldBackend, newBackend, state: await state(connection.page) })
    await connection.page.screenshot({ path: resolve(evidenceDirectory, `restart-${kind}.png`) })
  }
} finally {
  if (!connection.browser.isConnected()) connection = await openSettings()
  try {
    await saveSchedule(connection.page, original)
  } finally {
    await connection.browser.close()
  }
  console.log(JSON.stringify(evidence, null, 2))
}
