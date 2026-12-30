import type { SpawnOptions } from 'node:child_process'
import type { EventEmitter } from 'node:events'
import { expect, it, vi } from 'vitest'
import { startSelectedPersistentCatalog } from '../src/main/persistent-catalog-entry'

type Frame = { url: string }
type Sender = { sender: unknown; senderFrame: Frame }
type Handler = (event: Sender, value?: unknown) => unknown
const desktop = vi.hoisted(() => ({
  handlers: new Map<string, Handler>(),
  loaded: vi.fn<(url: string) => void>(),
  confirm: vi.fn(),
  exit: vi.fn(),
  window: undefined as (EventEmitter & {
    webContents: { mainFrame: Frame }; destroy: () => void
  }) | undefined,
}))

vi.mock('electron', async () => {
  const { EventEmitter } = await import('node:events')
  class Window extends EventEmitter {
    webContents = Object.assign(new EventEmitter(), {
      mainFrame: { url: '' },
      session: Object.assign(new EventEmitter(), {
        cookies: { set: vi.fn() },
        webRequest: { onHeadersReceived: vi.fn() },
        setPermissionCheckHandler: vi.fn(),
        setPermissionRequestHandler: vi.fn(),
        clearStorageData: vi.fn(),
        closeAllConnections: vi.fn(),
      }),
      setWindowOpenHandler: vi.fn(),
      send: vi.fn(),
    })
    destroyed = false
    constructor() {
      super()
      desktop.window = this
    }
    isDestroyed() { return this.destroyed }
    destroy() { this.destroyed = true; this.emit('closed') }
    setTitle() {}
    setMenu() {}
    show() {}
    async loadURL(url: string) {
      this.webContents.mainFrame.url = url
      desktop.loaded(url)
    }
  }
  return {
    app: Object.assign(new EventEmitter(), {
      isReady: () => true, whenReady: async () => undefined,
      setName: vi.fn(), getPath: () => process.env.NETCONSOLE_DATA_ROOT, exit: desktop.exit,
    }),
    BrowserWindow: Window,
    dialog: { showMessageBox: desktop.confirm },
    ipcMain: {
      handle: (channel: string, fn: Handler) => desktop.handlers.set(channel, fn),
      removeHandler: (channel: string) => desktop.handlers.delete(channel),
    },
    Menu: { buildFromTemplate: () => ({}) },
    clipboard: {},
    shell: {},
  }
})

vi.mock('node:child_process', async importOriginal => {
  const real = await importOriginal<typeof import('node:child_process')>()
  const backend = String.raw`
    const { createServer } = require('node:http')
    const { createInterface } = require('node:readline')
    const assert = require('node:assert/strict')
    const input = createInterface({ input: process.stdin })
    const emit = message => console.log(JSON.stringify(message))
    let server, launch, cycleStarted = false
    input.on('line', line => {
      const command = JSON.parse(line)
      if (command.command === 'shutdown') {
        input.close()
        server.close(() => emit({event: 'closed'}))
        server.closeAllConnections()
      } else if (command.command === 'start-mesh-cycle') {
        assert.equal(cycleStarted, false)
        cycleStarted = true
        assert.match(command.request_id, /^[0-9a-f]{32}$/)
        assert.deepEqual(command, {
          command: 'start-mesh-cycle', request_id: command.request_id,
          site_id: '8', launch_id: launch.launch_id, operation: 'mr-radio-statistics',
          target: {device_id: '21', address_id: '23', role: 'BACKUP', address: '192.0.2.2', radio: 2},
          period_seconds: 30,
        })
        emit({event: 'mesh-cycle-start', request_id: command.request_id, status: 'accepted'})
      } else {
        assert.equal(launch, undefined)
        launch = command
        server = createServer((request, response) => {
          if (request.url !== '/api/v2/integer/ready' || request.headers['x-netconsole-session'] !== launch.session_token) {
            response.writeHead(403).end()
            return
          }
          response.setHeader('Cache-Control', 'no-store')
          response.end(JSON.stringify({ model: 'netconsole-v2-integer', schema_version: 1,
            status: 'ready', profile: 'persistent-readonly', site_id: '8', launch_id: launch.launch_id }))
        })
        server.listen(0, '127.0.0.1', () => emit({event: 'listening', port: server.address().port,
          site_id: '8', site_choices: ['8'], requested_launch_id: launch.launch_id, launch_id: launch.launch_id,
          runtime_collection_operations: ['mr-radio-statistics'], local_ssh_configuration: true, runtime_mesh_cycle: true}))
      }
    })
  `
  return {
    ...real,
    spawn: (_executable: string, _args: readonly string[], options: SpawnOptions) =>
      real.spawn(process.execPath, ['-e', backend], options),
  }
})

it('sends the confirmed original Radio request from the bound Product Shell to its managed child', async () => {
  const cycleChannel = 'netconsole:v2-catalog:mesh-cycle'
  const running = startSelectedPersistentCatalog(async () => ({
    operatorDirectory: process.env.NETCONSOLE_DATA_ROOT!,
    pythonExecutable: process.execPath,
    backendSourceRoot: process.cwd(),
  }), 'product')
  try {
    await vi.waitFor(() => expect(desktop.loaded).toHaveBeenCalledOnce(), { timeout: 5_000 })
    const win = desktop.window!
    const event = { sender: win.webContents, senderFrame: win.webContents.mainFrame }
    const cycle = desktop.handlers.get(cycleChannel)!
    const target = { device_id: '21', address_id: '23', role: 'BACKUP', address: '192.0.2.2', radio: 2 }
    const request = { operation: 'mr-radio-statistics', target, periodSeconds: 30 }
    await expect(cycle(event, request)).rejects.toThrow('Untrusted V2 product shell')
    expect(desktop.handlers.get('netconsole:v2-catalog:runtime')!(event)).toMatchObject({
      v2MeshCycle: true, v2RuntimeCollectionOperations: ['mr-radio-statistics'],
    })
    await expect(cycle({ ...event, senderFrame: { ...event.senderFrame } }, request)).rejects.toThrow('Untrusted V2 product shell')
    await expect(cycle(event, { ...request, target: { ...target, radio: 4 } })).resolves.toEqual({ status: 'failed' })
    await expect(cycle(event, { operation: request.operation, periodSeconds: 30, targets: [target] })).resolves.toEqual({ status: 'failed' })
    expect(desktop.confirm).not.toHaveBeenCalled()
    desktop.confirm.mockResolvedValueOnce({ response: 1 }).mockResolvedValueOnce({ response: 0 })
    await expect(cycle(event, request)).resolves.toEqual({ status: 'cancelled' })
    await expect(cycle(event, request)).resolves.toEqual({ status: 'accepted', cycleId: expect.stringMatching(/^[0-9a-f]{32}$/) })
    expect(desktop.confirm.mock.lastCall?.[1].detail).toContain('192.0.2.2 · 备用 · Radio 2')
  } finally {
    desktop.window?.destroy()
    await running
  }
  expect(desktop.exit).toHaveBeenCalledExactlyOnceWith(0)
  expect(desktop.handlers.has(cycleChannel)).toBe(false)
})
