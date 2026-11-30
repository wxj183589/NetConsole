import assert from 'node:assert/strict'
import { createServer } from 'node:net'
import { mkdir, writeFile } from 'node:fs/promises'
import { chromium } from '@playwright/test'

const output = process.argv[2]
assert(output)
await mkdir(output, { recursive: true })
const clients = []
const server = createServer(socket => {
  const client = { socket, data: '', authenticated: false, passwordPrompt: false }
  clients.push(client)
  socket.write('login: ')
  socket.on('error', () => undefined)
  socket.on('data', bytes => {
    client.data += bytes.toString()
    if (!client.passwordPrompt && client.data.includes('operator\r\n')) { client.passwordPrompt = true; socket.write('Password: ') }
    if (!client.authenticated && client.data.includes('fixture-only\r\n')) {
      client.authenticated = true
      client.data = ''
      socket.write('<PHASE588>')
    }
  })
})
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
const browser = await chromium.connectOverCDP(process.env.NETCONSOLE_CONSOLE_TEST_CDP || 'http://127.0.0.1:15883')
const page = browser.contexts()[0].pages()[0]
const steps = []
async function check(name, fn) {
  try { await fn(); steps.push({ name, status: 'PASS' }) }
  catch (error) { steps.push({ name, status: 'FAIL', error: String(error) }); throw error }
}
async function waitFor(predicate) {
  for (let i = 0; i < 90; i++) {
    if (predicate()) return
    await new Promise(resolve => setTimeout(resolve, 100))
  }
  throw new Error('Loopback expectation timed out')
}
const viewport = page.locator('.console-workspace')
try {
  await page.evaluate(async () => {
    const router = document.querySelector('#app').__vue_app__.config.globalProperties.$router
    await router.push('/console')
  })
  await viewport.waitFor()
  const health = await page.evaluate(async () => (await import('/src/api/client.ts')).getHealth())
  assert.equal(health.data_environment, 'test')
  assert(health.data_root.endsWith(process.env.NETCONSOLE_CONSOLE_TEST_ROOT || 'phase588-console-gui'))
  await check('Telnet loopback reaches terminal', async () => {
    await page.getByRole('button', { name: '快速连接', exact: true }).first().click()
    const dialog = page.getByRole('dialog')
    await dialog.getByText('TELNET', { exact: true }).click()
    await dialog.getByPlaceholder('默认使用主机地址').fill('Phase588 loopback')
    await dialog.getByPlaceholder('IP 地址或主机名').fill('127.0.0.1')
    await dialog.locator('input[type=number]').first().fill(String(server.address().port))
    await dialog.locator('input[autocomplete=username]').fill('operator')
    await dialog.locator('input[type=password]').fill('fixture-only')
    await dialog.getByRole('button', { name: '连接', exact: true }).click()
    await waitFor(() => clients.some(c => c.authenticated))
    await page.locator('.terminal-host:visible .xterm-helper-textarea').waitFor({ state: 'attached' })
    await page.locator('.terminal-pane:visible .terminal-connection-overlay').waitFor({ state: 'hidden' })
  })
  const term = page.locator('.terminal-host:visible').first()
  const paste = text => term.evaluate((node, data) => {
    const clipboardData = new DataTransfer()
    clipboardData.setData('text/plain', data)
    node.dispatchEvent(new ClipboardEvent('paste', { clipboardData, bubbles: true, cancelable: true }))
  }, text)
  const cdp = await page.context().newCDPSession(page)
  for (const [width, height] of [[1920,1080],[2560,1440]]) {
    await cdp.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false })
    await check('Terminal menu stays within viewport ' + width, async () => {
      await term.evaluate((node, { width, height }) => node.dispatchEvent(new MouseEvent('contextmenu', {
        bubbles: true, cancelable: true, clientX: width - 2, clientY: height - 2,
      })), { width, height })
      const menu = page.getByRole('menu', { name: '终端操作' })
      await menu.waitFor()
      const box = await menu.boundingBox()
      assert(box.x >= 0 && box.y >= 0 && box.x + box.width <= width && box.y + box.height <= height)
      await page.screenshot({ path: output + '/menu-' + width + '.png' })
      await page.keyboard.press('Escape')
    })
  }
  await check('Cancel emits no bytes and edited paste preserves blank line', async () => {
    await page.waitForTimeout(350)
    const client = clients.find(c => c.authenticated)
    client.data = ''
    await term.locator('.xterm-helper-textarea').focus()
    await page.waitForTimeout(200)
    await paste('first\n\noriginal\n')
    const dialog = page.getByRole('dialog', { name: '确认多行粘贴' })
    await dialog.getByRole('button', { name: '取消', exact: true }).click()
    await page.waitForTimeout(200)
    assert.equal(client.data, '')
    await paste('first\n\noriginal\n')
    await dialog.getByRole('textbox', { name: '待粘贴内容' }).fill('first\n\nedited\n')
    await page.screenshot({ path: output + '/paste-edit.png' })
    await dialog.getByRole('button', { name: '粘贴', exact: true }).click()
    await waitFor(() => client.data.endsWith('edited\r\n'))
    assert.equal(client.data.replaceAll('\x00', ''), 'first\r\n\r\nedited\r\n')
  })
  await check('Stopping a running paste prevents the remaining lines from being sent', async () => {
    const client = clients.find(c => c.authenticated)
    client.data = ''
    await term.locator('.xterm-helper-textarea').focus()
    await paste(Array.from({ length: 100 }, (_, index) => `fixture-${index}\n`).join(''))
    const dialog = page.getByRole('dialog', { name: '确认多行粘贴' })
    await dialog.getByRole('button', { name: '粘贴', exact: true }).click()
    const status = term.locator('..').getByRole('status')
    await status.waitFor()
    await waitFor(() => client.data.includes('fixture-0\r\n'))
    await term.locator('..').getByRole('button', { name: '停止发送' }).click()
    const stoppedAt = client.data
    await page.waitForTimeout(250)
    assert.equal(client.data, stoppedAt)
    assert(!client.data.includes('fixture-99'))
  })
  await check('Unexpected Telnet close reconnects without replay', async () => {
    clients.find(c => c.authenticated).socket.end()
    await waitFor(() => clients.filter(c => c.authenticated).length >= 2)
    assert(!clients.at(-1).data.includes('edited'))
  })
  await cdp.send('Emulation.clearDeviceMetricsOverride')
} finally {
  await writeFile(output + '/console.json', JSON.stringify({ steps }, null, 2))
  await browser.close()
  for (const client of clients) client.socket.destroy()
  server.close()
}
