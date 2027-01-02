import { EventEmitter } from 'node:events'
import { join } from 'node:path'
import { expect, it, vi } from 'vitest'
import { startSelectedPersistentCatalog } from '../src/main/persistent-catalog-entry'
import { V2_MESH_PREVIEW_IPC } from '../src/shared/bridge'

const { launchApprovedCatalog, handlers, appExit, render } = vi.hoisted(() => ({
  launchApprovedCatalog: vi.fn(),
  handlers: new Map<string, (event: unknown, value?: unknown) => unknown>(),
  appExit: vi.fn(),
  render: vi.fn(),
}))

vi.mock('../scripts/persistent-catalog-launch.mjs', () => ({ launchApprovedCatalog }))

vi.mock('electron', () => ({
  app: Object.assign(new EventEmitter(), {
    setName: vi.fn(), whenReady: vi.fn(), isReady: () => true, exit: appExit,
    getPath: () => join(process.env.NETCONSOLE_DATA_ROOT!, 'mesh-preview-user-data'),
  }),
  dialog: { showMessageBox: async () => ({ response: 0 }) },
  Menu: { buildFromTemplate: (items: Electron.MenuItemConstructorOptions[]) => items },
  ipcMain: {
    handle(channel: string, handler: (event: unknown, value?: unknown) => unknown) {
      if (handlers.has(channel)) throw new Error('Duplicate IPC handler: ' + channel)
      handlers.set(channel, handler)
    },
    removeHandler(channel: string) { handlers.delete(channel) },
  },
  BrowserWindow: class extends EventEmitter {
    destroyed = false
    constructor(readonly options: Electron.BrowserWindowConstructorOptions) { super() }
    menu: Electron.MenuItemConstructorOptions[] = []
    webContents = Object.assign(new EventEmitter(), {
      mainFrame: { url: '' },
      setWindowOpenHandler: vi.fn(),
      session: Object.assign(new EventEmitter(), {
        cookies: { set: vi.fn() },
        setPermissionCheckHandler: vi.fn(),
        setPermissionRequestHandler: vi.fn(),
        webRequest: { onHeadersReceived: vi.fn() },
        clearStorageData: vi.fn(),
        closeAllConnections: vi.fn(),
      }),
    })

    setTitle() {}
    setMenu(menu: Electron.MenuItemConstructorOptions[]) { this.menu = menu }
    isDestroyed() { return this.destroyed }
    async loadURL(url: string) {
      this.webContents.mainFrame.url = url
      await render(this)
    }
    show() {}
    close() { this.destroy() }
    destroy() {
      this.destroyed = true
      this.emit('closed')
    }
  },
}))

it('rebinds AC resource batches and isolates MESH checkpoints when product windows switch sites and ports', async () => {
  const sites = ['1', '2']
  const visits = ['1', '2', '1']
  const targets = [{ ac_id: '12', address_id: '34', role: 'PRIMARY', address: '192.0.2.12' }]
  const closed = vi.fn()
  const startBatch = vi.fn<(siteId: string, targets: unknown) => 'cancelled'>(() => 'cancelled')
  launchApprovedCatalog.mockImplementation(async (_, { requestedSiteId = sites[0] }) => ({
    siteId: requestedSiteId,
    siteChoices: sites,
    launchId: String(launchApprovedCatalog.mock.calls.length),
    baseUrl: 'http://127.0.0.1:' + (8710 + launchApprovedCatalog.mock.calls.length),
    token: 'test-session',
    copyReadonly: false,
    startAcResourceBatch: (value: unknown) => startBatch(requestedSiteId, value),
    onBackendStatusChanged: () => vi.fn(),
    close: async () => closed(requestedSiteId),
  }))

  let retiredSender: unknown
  let pendingCheckpointWrite: unknown
  const visited: string[] = []
  const checkpoint = { version: 1, expiresAt: Date.now() + 60_000, gzip: false, raw_size: 9, expanded_size: 9,
    next_preview_offset: 4, raw_sha256: 'a'.repeat(64), content_sha256: 'b'.repeat(64) }
  render.mockImplementation(async window => {
    const sender = { sender: window.webContents, senderFrame: window.webContents.mainFrame }
    const runtime = handlers.get('netconsole:v2-catalog:runtime')!(sender) as {
      integerPersistentReadOnly: { siteId: string }
    }
    const { siteId } = runtime.integerPersistentReadOnly
    const start = handlers.get('netconsole:v2-catalog:ac-resource-batch')!
    const load = handlers.get(V2_MESH_PREVIEW_IPC.load)!
    const save = handlers.get(V2_MESH_PREVIEW_IPC.save)!
    if (retiredSender) {
      await expect(start(retiredSender, targets)).rejects.toThrow('Untrusted V2 product shell')
      await expect(load(retiredSender)).rejects.toThrow('Untrusted V2 product shell')
      await expect(save(retiredSender, null)).rejects.toThrow('Untrusted V2 product shell')
    }
    await expect(start(sender, targets)).resolves.toEqual({ status: 'cancelled' })
    visited.push(siteId)
    expect(new URL(window.webContents.mainFrame.url).port).toBe(String(8710 + visited.length))
    if (visited.length < visits.length) {
      await expect(load(sender)).resolves.toBeNull()
      if (siteId === sites[0]) {
        await expect(save(sender, { ...checkpoint, path: 'mr.log' })).rejects.toThrow()
        pendingCheckpointWrite = save(sender, checkpoint)
      }
      retiredSender = sender
      window.menu.find((item: Electron.MenuItemConstructorOptions) => item.label === '局点').submenu
        .find((item: Electron.MenuItemConstructorOptions) => item.id === 'site-choice-' + visits[visited.length]).click()
    } else {
      await expect(pendingCheckpointWrite).resolves.toBeUndefined()
      await expect(load(sender)).resolves.toEqual(checkpoint)
      await expect(save(sender, null)).resolves.toBeUndefined()
      await expect(load(sender)).resolves.toBeNull()
      window.close()
    }
  })

  await startSelectedPersistentCatalog(async () => ({
    operatorDirectory: process.env.NETCONSOLE_DATA_ROOT!,
    backendExecutable: 'unused-test-backend.exe',
  }), 'product')

  expect(appExit).toHaveBeenCalledWith(0)
  expect(visited).toEqual(visits)
  expect(startBatch.mock.calls).toEqual(visits.map(site => [site, targets]))
  expect(closed.mock.calls).toEqual(visits.map(site => [site]))
  expect(handlers.size).toBe(0)
})

it('retires the interrupted Product window and its IPC scope before reopening the same site', async () => {
  vi.clearAllMocks()
  let statusChanged: ((event: { state: string }) => void) | undefined
  let interrupted = false
  let firstWindow: Electron.BrowserWindow | undefined
  let retiredSender: { sender: Electron.WebContents; senderFrame: Electron.WebFrameMain } | undefined
  const requested: (string | undefined)[] = []
  launchApprovedCatalog.mockImplementation(async (_, { requestedSiteId }) => {
    requested.push(requestedSiteId)
    const index = requested.length
    const crashed = index === 1
    if (firstWindow) {
      expect(firstWindow.isDestroyed()).toBe(true)
      expect(firstWindow.webContents.session.clearStorageData).toHaveBeenCalledOnce()
      expect(firstWindow.webContents.session.closeAllConnections).toHaveBeenCalledOnce()
      expect(handlers.size).toBe(0)
    }
    return { siteId: '1', siteChoices: ['1', '2'], copyReadonly: false,
      baseUrl: `http://127.0.0.1:${8710 + index}`, launchId: `process-${index}`, token: `token-${index}`,
      interruptedWriterExited: () => crashed && interrupted,
      onBackendStatusChanged(listener: typeof statusChanged) { statusChanged = listener; return vi.fn() },
      close: async () => {
        if (crashed) throw Object.assign(new Error('native child exited'), { childExited: true })
      },
    }
  })
  render.mockImplementation(async window => {
    const sender = { sender: window.webContents, senderFrame: window.webContents.mainFrame }
    const runtime = handlers.get('netconsole:v2-catalog:runtime')!
    expect(runtime(sender)).toMatchObject({ integerPersistentReadOnly: { siteId: '1' } })
    expect(window.options.webPreferences.partition).toBe(`v2-catalog-process-${requested.length}`)
    if (!firstWindow) {
      firstWindow = window
      retiredSender = sender
      interrupted = true
      statusChanged?.({ state: 'failed' })
    } else {
      expect(() => runtime(retiredSender)).toThrow('Untrusted V2 Catalog renderer')
      window.close()
    }
  })

  await startSelectedPersistentCatalog(async () => ({
    operatorDirectory: process.env.NETCONSOLE_DATA_ROOT!, backendExecutable: 'unused-test-backend.exe',
  }), 'product')

  expect(appExit).toHaveBeenCalledWith(0)
  expect(requested).toEqual([undefined, '1'])
  expect(handlers.size).toBe(0)
})
