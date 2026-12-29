import { createHash } from 'node:crypto'
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http'
import { mkdir, mkdtemp, readFile, readdir, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { basename, dirname, isAbsolute, resolve } from 'node:path'

import { afterEach, describe, expect, it, vi } from 'vitest'

import { registerDesktopIpc } from '../src/main/ipc'
import { BackendDownloadManager } from '../src/main/backend-download'
import { validatePersistentArtifactRequest } from '../src/main/persistent-artifact-download'
import { GrantedPathRegistry } from '../src/main/path-access'
import { createDesktopBridge, type IpcRendererLike } from '../src/preload/bridge'
import { DESKTOP_IPC, type BackendDownloadRequest } from '../src/shared/bridge'

class FakeIpcMain {
  readonly handlers = new Map<string, (event: { sender: unknown }, value?: unknown) => unknown>()

  handle(channel: string, listener: (event: { sender: unknown }, value?: unknown) => unknown): void {
    this.handlers.set(channel, listener)
  }

  removeHandler(channel: string): void {
    this.handlers.delete(channel)
  }

  on(): void {}
}

const cleanup: Array<() => Promise<void>> = []

afterEach(async () => {
  await Promise.all(cleanup.splice(0).map((callback) => callback()))
})

it('saves a native vehicle workbook only with a granted target and verified receipt, including after reopening', async () => {
  const content = Buffer.from('vehicle probe workbook transport fixture')
  const digest = createHash('sha256').update(content).digest('hex')
  const launch = 'a'.repeat(32)
  const nextLaunch = 'b'.repeat(32)
  const scope = { siteId: '19', launchId: launch }
  const siteQuery = { site_id: scope.siteId, requested_launch_id: launch }
  const route = '/api/v2/integer/vehicle-quality/exports/93/artifacts/93'
  const server = await loopbackServer((_request, response) => {
    response.writeHead(200, {
      'Cache-Control': 'no-store', 'Content-Length': content.length, 'X-Content-Sha256': digest,
      'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    })
    response.end(content)
  })
  cleanup.push(server.close)
  const directory = await mkdtemp(resolve(tmpdir(), 'netconsole-vehicle-quality-save-'))
  cleanup.push(() => rm(directory, { recursive: true, force: true }))
  const target = resolve(directory, '报告.xlsx')
  const second = resolve(directory, '原报告.xlsx')
  const paths = new GrantedPathRegistry()
  const manager = new BackendDownloadManager({
    backend: { getRuntimeInfo: () => ({ baseUrl: server.origin, apiToken: server.token }) },
    window: {} as never,
    dialog: { showSaveDialog: vi.fn(async () => ({ canceled: false, filePath: second })) },
    pathRegistry: paths, downloadsDirectory: () => directory, exclusivePublication: true,
  })
  cleanup.push(() => manager.shutdown())
  const artifact = { apiPath: route, query: siteQuery, suggestedName: '车辆通信质量报告.xlsx',
    expectedSizeBytes: content.length, expectedSha256: digest }
  const selected = { ...artifact, destinationPath: target }
  expect(() => validatePersistentArtifactRequest({ ...selected, expectedSha256: undefined }, scope)).toThrow()
  expect(() => validatePersistentArtifactRequest({ ...selected, apiPath: route.replace('/93/artifacts', '/94/artifacts') }, scope)).toThrow()
  expect((await manager.download(validatePersistentArtifactRequest(selected, scope))).status).toBe('failed')
  await paths.grantSavePath(target)
  const wrongDigest = validatePersistentArtifactRequest({ ...selected, expectedSha256: 'f'.repeat(64) }, scope)
  expect(await manager.download(wrongDigest)).toMatchObject({ status: 'failed', errorCode: 'FILE_INTEGRITY_MISMATCH' })
  expect(await readdir(directory)).toEqual([])
  expect((await manager.download(validatePersistentArtifactRequest(selected, scope))).status).toBe('saved')
  expect(await readFile(target)).toEqual(content)
  const reopened = { siteId: scope.siteId, launchId: nextLaunch }
  expect(() => validatePersistentArtifactRequest(artifact, reopened)).toThrow()
  const renewed = { ...artifact, query: { ...siteQuery, requested_launch_id: nextLaunch } }
  expect((await manager.download(validatePersistentArtifactRequest(renewed, reopened))).status).toBe('saved')
  expect(await readFile(second)).toEqual(content)
})

describe('artifact save bridge integration', () => {
  it.each(['legacy CSV', 'native V2 JSON', 'native Quick Ping JSON', 'native multi-address JSON', 'native combined probe JSON', 'native WMESH event JSON', 'native Syslog message JSON', 'native unassociated Syslog JSON', 'native Mesh observation JSON', 'native MR archive JSON', 'native device archive CSV', 'native device template XLSX'] as const)('writes and verifies a real file through Preload bridge, Main IPC and download manager (%s)', async (variant) => {
    const native = variant !== 'legacy CSV'
    const combined = variant === 'native combined probe JSON'
    const multi = variant === 'native multi-address JSON' || combined
    const quickPing = variant === 'native Quick Ping JSON' || multi
    const wmesh = variant === 'native WMESH event JSON'
    const syslogMessages = variant === 'native Syslog message JSON'
    const unknownSyslog = variant === 'native unassociated Syslog JSON'
    const mrArchive = variant === 'native MR archive JSON'
    const mesh = variant === 'native Mesh observation JSON' || mrArchive
    const archive = variant === 'native device archive CSV'
    const template = variant === 'native device template XLSX'
    const content = Buffer.from(template ? 'bounded template transport fixture' : native && !archive ? JSON.stringify({coverage:'COMMITTED_FACTS_ONLY_RAW_ONLY_OR_MISSING_NOT_ENUMERATED', facts:['原始回采']})
      : '\uFEFF名称,厂商\r\nAC-1,H3C\r\nSW-1,ZTE\r\n', 'utf8')
    const sha256 = createHash('sha256').update(content).digest('hex')
    let requestedUrl = ''
    const server = await loopbackServer((request, response) => {
      requestedUrl = request.url || ''
      response.writeHead(200, {
        'Content-Type': template ? 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' : native && !archive ? 'application/json' : 'text/csv; charset=utf-8',
        'Content-Length': String(content.byteLength),
      })
      response.end(content)
    })
    cleanup.push(server.close)

    const configuredTarget = native ? undefined : process.env.NETCONSOLE_ARTIFACT_ACCEPTANCE_PATH?.trim()
    const testDirectory = configuredTarget
      ? dirname(configuredTarget)
      : await mkdtemp(resolve(tmpdir(), 'netconsole-artifact-save-integration-'))
    if (!configuredTarget) cleanup.push(() => rm(testDirectory, { recursive: true, force: true }))
    const target = configuredTarget || resolve(testDirectory, template ? '设备模板.xlsx' : native && !archive ? '用户选择历史.json' : '设备表.csv')
    if (!isAbsolute(target)) throw new Error('NETCONSOLE_ARTIFACT_ACCEPTANCE_PATH must be absolute')
    await mkdir(dirname(target), { recursive: true })

    const ipcMain = new FakeIpcMain()
    const sender = {}
    const parentWindow = {
      id: 23,
      isDestroyed: () => false,
      isMinimized: () => false,
      isVisible: () => true,
      isFocused: () => true,
      focus: vi.fn(),
    }
    const shell = {
      openPath: vi.fn(async () => ''),
      showItemInFolder: vi.fn(),
      openExternal: vi.fn(async () => undefined),
    }
    const logger = vi.fn()
    const registration = registerDesktopIpc({
      ipcMain,
      dialog: {
        showOpenDialog: vi.fn(async () => ({ canceled: true, filePaths: [] })),
        showSaveDialog: vi.fn(async () => ({ canceled: false, filePath: target })),
        showMessageBox: vi.fn(async () => ({ response: 1 })),
      },
      shell,
      window: parentWindow,
      windowForEvent: () => parentWindow,
      appInfo: { version: '1.4.3', platform: 'win32', isPackaged: false },
      backend: {
        getStatus: () => ({ state: 'ready', baseUrl: server.origin }),
        getRuntimeInfo: () => ({ baseUrl: server.origin, apiToken: 'integration-token-' + 'x'.repeat(32) }),
      },
      pathRegistry: new GrantedPathRegistry(),
      isTrustedSender: (event) => event.sender === sender,
      logger,
    })
    cleanup.push(() => registration.shutdown())

    const ipcRenderer: IpcRendererLike = {
      invoke: async (channel, value) => {
        const handler = ipcMain.handlers.get(channel)
        if (!handler) throw new Error(`missing IPC handler: ${channel}`)
        return handler({ sender }, value)
      },
      send: vi.fn(),
      on: vi.fn(),
      removeListener: vi.fn(),
    }
    const bridge = createDesktopBridge(ipcRenderer)

    const request: BackendDownloadRequest = template ? {
      apiPath:'/api/v2/integer/catalog/devices/batch-create/template',
      query:{site_id:'19',requested_launch_id:'a'.repeat(32)},suggestedName:'设备模板.xlsx',
    } : archive ? {
      apiPath: '/api/v2/integer/catalog/device-archive/export',
      query: { site_id: '19', requested_launch_id: 'a'.repeat(32), org_id: '2', kind: 'switch' },
      suggestedName: 'netconsole-v2-device-archive.csv',
    } : mesh ? {
      apiPath:'/api/v2/integer/history-index/mesh-observation-export',query:{site_id:'19',requested_launch_id:'a'.repeat(32),device_id:'17',address_id:'14',role:'BACKUP',
        from_at:'2026-12-21T00:00:00.000Z',before_at:'2026-12-22T00:00:00.000Z',format:'json',
        ...(mrArchive ? {operation:'MR_CHANNEL_BUSY',origin:'NATIVE_CAPTURE',include_raw_only:'true'}
          : {operation:'MR_MESH_LINK',origin:'MACHINE_RETURN'})},suggestedName:'netconsole-v2-mesh-observations.json',
    } : unknownSyslog ? {
      apiPath:'/api/v2/integer/history-index/syslog-unassociated-export',query:{site_id:'19',requested_launch_id:'a'.repeat(32),source_ip:'192.0.2.5',
        mapping_state:'AMBIGUOUS',from_at:'2026-12-21T00:00:00.000Z',before_at:'2026-12-23T00:00:00.000Z',format:'json'},suggestedName:'netconsole-v2-syslog-unassociated.json',
    } : syslogMessages ? {
      apiPath:'/api/v2/integer/history-index/wmesh-event-export',query:{site_id:'19',requested_launch_id:'a'.repeat(32),device_id:'17',address_id:'14',role:'BACKUP',
        from_at:'2026-12-21T00:00:00.000Z',before_at:'2026-12-23T00:00:00.000Z',event_type:'SYSLOG_ALL',format:'json'},suggestedName:'netconsole-v2-syslog-messages.json',
    } : wmesh ? {
      apiPath:'/api/v2/integer/history-index/wmesh-event-export',query:{site_id:'19',requested_launch_id:'a'.repeat(32),device_id:'17',address_id:'14',role:'BACKUP',
        from_at:'2026-12-21T00:00:00.000Z',before_at:'2026-12-22T00:00:00.000Z',event_type:'WMESH_ALL',mac:'0200-0000-0001',mac_field:'PEER',format:'json'},suggestedName:'netconsole-v2-wmesh-events.json',
    } : native ? {
      apiPath: '/api/v2/integer/unattended/history/export',
      query: { site_id:'19',requested_launch_id:'a'.repeat(32),operation:combined ? 'PROBE_COMBINED' : quickPing ? 'QUICK_PING' : 'SYSLOG',from_at:'2026-12-21T00:00:00.000Z',
        before_at:'2026-12-22T00:00:00.000Z',format:'json', ...(multi ? {targets:'[["17","13","PRIMARY"],["17","14","BACKUP"]]'} : quickPing ? {device_id:'17',address_id:'14',role:'BACKUP'} : {}) },
      suggestedName:quickPing ? 'netconsole-v2-unattended-quick_ping.json' : 'netconsole-v2-unattended-syslog.json',
    } : {
      apiPath:'/api/device-management/exports/integration-task/download',query:{artifact_id:'integration-artifact'},
      suggestedName:basename(target),expectedSizeBytes:content.byteLength,expectedSha256:sha256,
    }
    const result = await bridge.downloadBackendResource(request)
    const received = new URL(requestedUrl, server.origin)
    expect(received.pathname).toBe(request.apiPath)
    expect(Object.fromEntries(received.searchParams)).toEqual(request.query)

    expect(result).toMatchObject({
      status: 'saved',
      fileName: basename(target),
      directoryLabel: '用户选择的目录',
      sizeBytes: content.byteLength,
      sha256,
      capabilityId: expect.stringMatching(/^[0-9a-f-]{36}$/),
    })
    expect(await readFile(target)).toEqual(content)
    expect((await readdir(dirname(target))).some((name) => name.endsWith('.part'))).toBe(false)
    expect(result.capabilityId).toBeTruthy()
    await expect(bridge.openPath(result.capabilityId!)).resolves.toEqual({ success: true })
    await expect(bridge.showItemInFolder(result.capabilityId!)).resolves.toEqual({ success: true })
    expect(shell.openPath).toHaveBeenCalledWith(target)
    expect(shell.showItemInFolder).toHaveBeenCalledWith(target)
    expect(logger).toHaveBeenCalledWith(
      'ARTIFACT_LOCAL_FILE_COMMITTED',
      expect.stringContaining(`file=${basename(target)}`),
    )
    expect(JSON.stringify(logger.mock.calls)).not.toContain(server.token)
    expect(JSON.stringify(logger.mock.calls)).not.toContain(dirname(target))
  })
})

async function loopbackServer(
  handler: (request: IncomingMessage, response: ServerResponse) => void,
): Promise<{ origin: string; token: string; close(): Promise<void> }> {
  const server = createServer(handler)
  await new Promise<void>((resolvePromise) => server.listen(0, '127.0.0.1', resolvePromise))
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('loopback server address unavailable')
  return {
    origin: `http://127.0.0.1:${address.port}`,
    token: 'integration-token-' + 'x'.repeat(32),
    close: () => new Promise<void>((resolvePromise, reject) => {
      server.close((error) => error ? reject(error) : resolvePromise())
    }),
  }
}

it('rejects ambiguous, oversized, or widened native multi-address history scopes before file selection', async()=>{
  const {validatePersistentArtifactRequest}=await import('../src/main/persistent-artifact-download')
  const scope={siteId:'19',launchId:'a'.repeat(32)}
  const base={site_id:scope.siteId,requested_launch_id:scope.launchId,operation:'HEARTBEAT',
    from_at:'2026-12-21T00:00:00.000Z',before_at:'2026-12-22T00:00:00.000Z',format:'json'}
  const request=(query:Record<string,string>)=>({apiPath:'/api/v2/integer/unattended/history/export',query:{...base,...query},suggestedName:'history.json'})
  expect(validatePersistentArtifactRequest(request({targets:'[["17","13","PRIMARY"],["17","14","BACKUP"]]'}),scope).query?.targets).toBe('[["17","13","PRIMARY"],["17","14","BACKUP"]]')
  const malformed:Record<string,string>[]=[
    {targets:'[["17","13","PRIMARY"],["17","13","BACKUP"]]'}, {targets:'[[17,13,"PRIMARY"]]'}, {targets:'[]'},
    {targets:'[["17","13"]]'}, {targets:'[["17","13","UNKNOWN"]]'},
    {targets:'[["17","13","PRIMARY"]]',role:'PRIMARY'},
    {targets:JSON.stringify(Array.from({length:17},(_,i)=>['17',String(i+1),'PRIMARY']))},
    {targets:'[["17","13","PRIMARY"]]',device_id:'17'}, {targets:'[["17","13","PRIMARY"]]',operation:'SYSLOG'},
    {targets:'[["17","9223372036854775808","PRIMARY"]]'},
    {operation:'PROBE_COMBINED',device_id:'17',address_id:'13'},
  ]
  for(const query of malformed) expect(()=>validatePersistentArtifactRequest(request(query),scope)).toThrow('invalid native V2 unattended export scope')
})

it.each(['HEARTBEAT', 'QUICK_PING'])('accepts an exact single-address %s collection ID without widening the download scope', async operation => {
  const { validatePersistentArtifactRequest } = await import('../src/main/persistent-artifact-download')
  const scope = { siteId: '19', launchId: 'a'.repeat(32) }
  const request = {
    apiPath: '/api/v2/integer/unattended/history/export',
    suggestedName: 'history.json',
    query: {
      site_id: scope.siteId, requested_launch_id: scope.launchId, operation,
      from_at: '2026-12-21T00:00:00.000Z', before_at: '2026-12-22T00:00:00.000Z', format: 'json',
      device_id: '17', address_id: '14', role: 'BACKUP', collection_id: '9007199254740993',
    },
  }
  expect(validatePersistentArtifactRequest(request, scope).query).toEqual(request.query)
  for (const query of [
    { ...request.query, collection_id: '9223372036854775808' },
    { ...request.query, collection_id: '01' },
    { ...request.query, operation: 'SYSLOG' },
    { ...request.query, address_id: '' },
    { ...request.query, role: 'UNKNOWN' },
    Object.fromEntries(Object.entries({ ...request.query, targets: '[["17","14","BACKUP"]]' })
      .filter(([key]) => key !== 'device_id' && key !== 'address_id')),
    Object.fromEntries(Object.entries({ ...request.query, operation: 'PROBE_COMBINED', targets: '[["17","14","BACKUP"]]' })
      .filter(([key]) => key !== 'device_id' && key !== 'address_id')),
  ]) {
    expect(() => validatePersistentArtifactRequest({ ...request, query }, scope)).toThrow('invalid native V2 unattended export scope')
  }
})
