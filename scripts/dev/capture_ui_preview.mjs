import { mkdir, writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { chromium } from '../../apps/desktop_renderer/node_modules/@playwright/test/index.mjs'

// Attach to the isolated dev:codex Electron opened for this run.
const [port, output, ...paths] = process.argv.slice(2)
if (!/^\d+$/.test(port ?? '') || Number(port) < 1 || Number(port) > 65535 || !output || !paths.length
    || paths.some(path => !path.startsWith('/') || path.startsWith('//'))) {
  throw new Error('Usage: node scripts/dev/capture_ui_preview.mjs <CDP port> <report directory> <route> [...]')
}

const directory = resolve(output)
const browser = await chromium.connectOverCDP('http://127.0.0.1:' + port)
const records = []
try {
  const page = browser.contexts().flatMap(context => context.pages()).find(candidate => {
    const url = new URL(candidate.url())
    return url.hostname === '127.0.0.1' && url.protocol === 'http:'
  })
  if (!page) throw new Error('Isolated Electron Renderer unavailable')
  const origin = new URL(page.url()).origin
  const status = await page.evaluate(async () => {
    const runtime = await window.netconsoleDesktop?.getRuntimeConfig()
    if (!runtime || new URL(runtime.apiBaseUrl).hostname !== '127.0.0.1') return null
    const response = await fetch(runtime.apiBaseUrl + '/api/dev/runtime-status', {
      headers: { 'X-NetConsole-Session': runtime.apiToken },
    })
    return response.ok ? response.json() : null
  })
  if (status?.storage_mode !== 'isolated_test') {
    throw new Error('Capture requires a TEST runtime title and native bridge')
  }
  await mkdir(directory, { recursive: true })
  for (const [index, path] of paths.entries()) {
    await page.evaluate(async route => {
      await document.querySelector('#app').__vue_app__.config.globalProperties.$router.push(route)
    }, path)
    const actual = new URL(page.url())
    if (actual.origin !== origin || actual.pathname !== new URL(path, origin).pathname) {
      throw new Error('Route was redirected: ' + path)
    }
    const state = await page.evaluate(() => ({
      theme: document.documentElement.dataset.theme,
      viewport: [innerWidth, innerHeight],
      window: [outerWidth, outerHeight],
      pageOverflow: document.documentElement.scrollWidth - innerWidth,
    }))
    const name = String(index + 1).padStart(2, '0') + '-' + (actual.pathname.replace(/[^a-z0-9-]+/gi, '-').replace(/^-|-$/g, '') || 'dashboard') + '.png'
    await page.screenshot({ path: resolve(directory, name) })
    records.push({ path, name, ...state })
  }
} finally {
  if (records.length) await writeFile(resolve(directory, 'ui-preview.json'), JSON.stringify(records, null, 2) + '\n')
  await browser.close()
}
