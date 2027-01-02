import type { BrowserWindow } from 'electron'
import { describe, expect, it, vi } from 'vitest'

import {
  contentSecurityPolicy,
  desktopSessionCookiePath,
  installWindowSecurity,
  isAllowedNavigation,
  isTrustedRendererSender,
  secureWebPreferences,
} from '../src/main/security'
import {
  MANAGED_RENDERER_RETRY_ACTION,
  ManagedRendererRetryNavigation,
} from '../src/main/renderer-theme-display-gate'
import {
  validateArtifactFileName,
  validateBackendDownloadRequest,
} from '../src/shared/validation'

describe('Electron security policy', () => {
  it('allows opaque workspace files and rejects paths or extra query fields', () => {
    const apiPath = '/api/file-management/workspace/files/0123456789abcdef0123456789abcdef'
    expect(validateBackendDownloadRequest({ apiPath, suggestedName: 'startup.cfg' })).toMatchObject({ apiPath })
    for (const suffix of ['../secret', 'short', '0123456789abcdef0123456789abcdef/extra']) {
      expect(() => validateBackendDownloadRequest({
        apiPath: `/api/file-management/workspace/files/${suffix}`, suggestedName: 'startup.cfg',
      })).toThrow()
    }
    expect(() => validateBackendDownloadRequest({ apiPath, suggestedName: 'startup.cfg', query: { path: 'C:/secret' } })).toThrow()
  })
  it('disables DevTools in production while preserving the development workflow', () => {
    const production = secureWebPreferences('preload.cjs', false)
    const development = secureWebPreferences('preload.cjs', true)

    expect(production.devTools).toBe(false)
    expect(development.devTools).toBe(true)
    expect(production).toMatchObject({
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
      webSecurity: true,
      webviewTag: false,
    })
  })

  it('keeps the exact normalized Artifact extension for save-type matching', () => {
    expect(validateArtifactFileName('固件.bin')).toBe('.bin')
    expect(validateArtifactFileName('startup.conf')).toBe('.conf')
    expect(validateArtifactFileName('无扩展')).toBe('<none>')
    expect(validateArtifactFileName('.env')).toBe('<none>')
    expect(validateArtifactFileName('capture.vendor-format')).toBe('.vendor-format')
    expect(validateArtifactFileName('archive.tar.gz')).toBe('.tar.gz')
    expect(validateArtifactFileName('archive.zip.gz')).toBe('.zip.gz')
    expect(validateArtifactFileName('capture.other-format')).not.toBe(
      validateArtifactFileName('capture.vendor-format'),
    )
  })

  it('accepts only formal Artifact download endpoints and endpoint-specific query fields', () => {
    const approved = [
      ['/api/device-management/exports/task-1/download', { artifact_id: 'artifact-1' }],
      ['/api/config-collection/artifacts/artifact-1', undefined],
      ['/api/file-management/downloads/task-1/file', { site_id: 'demo' }],
      ['/api/terminal/sftp/transfers/0123456789abcdef0123456789abcdef/file', undefined],
      ['/api/terminal/sftp/transfer-log', undefined],
      ['/api/ac-management/extensions/artifacts/artifact-1/download', undefined],
      ['/api/ac-management/fit-aps/omnipeek/artifacts/artifact-1/download', undefined],
      ['/api/ac-management/fit-aps/artifacts/artifact-1/download', undefined],
      ['/api/rail-transit/mesh-analysis/sessions/session-1/artifacts/artifact-1/download', undefined],
      ['/api/rail-transit/mesh-analysis/sessions/%E4%BC%9A%E8%AF%9D%2F1/artifacts/%E6%8A%A5%E5%91%8A%2F1/download', undefined],
      ['/api/rail-transit/trackside-ap-business/artifacts/artifact-1/download', undefined],
      ['/api/rail-transit/ground-unattended/artifacts/archive-1/download', undefined],
      ['/api/rail-transit/ground-unattended/artifacts/archive-1/summary-download', undefined],
      ['/api/rail-transit/base-data/station-template', undefined],
      ['/api/rail-transit/base-data/station-template-export', { site_id: 'demo' }],
      ['/api/online-mr/report-artifacts/artifact-1/download', undefined],
      ['/api/rail-transit/mesh-analysis/report-artifacts/artifact-1/download', undefined],
      ['/api/network-tools/artifacts/artifact-1', undefined],
      ['/api/network-tools/wireless-scan/artifacts/artifact-1', undefined],
      ['/api/command-reference/artifacts/artifact-1/download', undefined],
      ['/api/system-maintenance/artifacts/open_source_txt/artifact-1', undefined],
      ['/api/job-center/artifacts/artifact-1', undefined],
    ] as const
    for (const [apiPath, query] of approved) {
      expect(validateBackendDownloadRequest({ apiPath, query, suggestedName: '报告.zip' })).toMatchObject({ apiPath })
    }

    expect(() => validateBackendDownloadRequest({
      apiPath: '/api/health',
      suggestedName: 'health.json',
    })).toThrow('approved Artifact download endpoint')
    expect(() => validateBackendDownloadRequest({
      apiPath: '/api/config-collection/artifacts/artifact-1',
      query: { site_id: 'demo' },
      suggestedName: '配置.zip',
    })).toThrow('approved Artifact download endpoint')
    expect(() => validateBackendDownloadRequest({
      apiPath: '/api/device-management/exports/task-1/download',
      suggestedName: '设备.csv',
    })).toThrow('approved Artifact download endpoint')
    expect(() => validateBackendDownloadRequest({
      apiPath: '/api/rail-transit/ground-unattended/archives/archive-1/download',
      suggestedName: '越权归档.zip',
    })).toThrow('approved Artifact download endpoint')
    expect(() => validateBackendDownloadRequest({
      apiPath: '/api/rail-transit/ground-unattended/artifacts/../archive-1/download',
      suggestedName: '穿越归档.zip',
    })).toThrow()
    for (const apiPath of [
      '/api/rail-transit/ground-unattended/artifacts/%61rchive-1/download',
      '/api/rail-transit/ground-unattended/artifacts/archive%2F1/download',
      '/api/rail-transit/ground-unattended/artifacts/archive.1/download',
      '/api/rail-transit/ground-unattended/artifacts/archive-1/download?token=secret',
      '/api/terminal/sftp/transfers/../file',
      '/api/terminal/sftp/transfers/%30abc/file',
      '/api/terminal/sftp/transfers/0123456789abcdef0123456789abcdef/file?path=C:/secret',
    ]) {
      expect(() => validateBackendDownloadRequest({
        apiPath,
        suggestedName: '越权归档.zip',
      })).toThrow()
    }
    expect(() => validateBackendDownloadRequest({
      apiPath: '/api/rail-transit/ground-unattended/artifacts/archive-1/download',
      query: { token: 'secret' },
      suggestedName: '越权归档.zip',
    })).toThrow()
  })

  it('limits the development cookie to WebSocket paths and authenticates production assets', () => {
    expect(desktopSessionCookiePath(true)).toBe('/ws')
    expect(desktopSessionCookiePath(false)).toBe('/')
  })

  it('keeps production script policy free of eval and limits connections to loopback origins', () => {
    const policy = contentSecurityPolicy(false, [
      'http://127.0.0.1:43123',
      'https://example.com',
    ])

    expect(policy).toContain("script-src 'self'")
    expect(policy).not.toContain('unsafe-eval')
    expect(policy).toContain('http://127.0.0.1:43123')
    expect(policy).toContain('ws://127.0.0.1:43123')
    expect(policy).not.toContain('example.com')
    expect(policy).toContain("object-src 'none'")
    expect(policy).toContain("frame-ancestors 'none'")
  })

  it('allows navigation only inside an explicitly registered loopback origin', () => {
    const origins = ['http://127.0.0.1:5173']
    expect(isAllowedNavigation('http://127.0.0.1:5173/tasks', origins)).toBe(true)
    expect(isAllowedNavigation('http://127.0.0.1:5174/tasks', origins)).toBe(false)
    expect(isAllowedNavigation('http://127.0.0.1:5173/api/health', origins)).toBe(false)
    expect(isAllowedNavigation('http://127.0.0.1:5173/ws/tasks', origins)).toBe(false)
    expect(isAllowedNavigation('http://127.0.0.1:5173/%61pi/health', origins)).toBe(false)
    expect(isAllowedNavigation('http://127.0.0.1:5173/api%2Fhealth', origins)).toBe(false)
    expect(isAllowedNavigation('http://127.0.0.1:5173/%5F%5Fdesktop_session', origins)).toBe(false)
    expect(isAllowedNavigation('http://127.0.0.1:5173/__desktop_session', origins)).toBe(false)
    expect(isAllowedNavigation('https://example.com', origins)).toBe(false)
    expect(isAllowedNavigation('file:///C:/Windows/System32/calc.exe', origins)).toBe(false)
  })

  it('prevents backend navigation without changing the current renderer page', () => {
    const listeners = new Map<string, (...args: unknown[]) => void>()
    const sessionListeners = new Map<string, (...args: unknown[]) => void>()
    let openHandler: ((details: { url: string }) => { action: 'deny' }) | undefined
    const blocked = vi.fn()
    const window = {
      webContents: {
        setWindowOpenHandler: vi.fn((handler) => { openHandler = handler }),
        on: vi.fn((event, handler) => listeners.set(event, handler)),
        session: {
          on: vi.fn((event, handler) => sessionListeners.set(event, handler)),
          setPermissionCheckHandler: vi.fn(),
          setPermissionRequestHandler: vi.fn(),
          webRequest: { onHeadersReceived: vi.fn() },
        },
      },
    } as unknown as BrowserWindow
    installWindowSecurity(
      window,
      () => ['http://127.0.0.1:5173'],
      () => ['http://127.0.0.1:5173', 'http://127.0.0.1:43123'],
      true,
      blocked,
      blocked,
    )
    const navigate = listeners.get('will-navigate') as (
      event: { preventDefault(): void },
      target: string,
    ) => void
    const redirect = listeners.get('will-redirect') as (
      event: { preventDefault(): void },
      target: string,
    ) => void
    const backendEvent = { preventDefault: vi.fn() }
    const redirectEvent = { preventDefault: vi.fn() }
    const pageEvent = { preventDefault: vi.fn() }
    const downloadEvent = { preventDefault: vi.fn() }

    navigate(backendEvent, 'http://127.0.0.1:5173/api/file-management/downloads/task/file')
    redirect(redirectEvent, 'http://127.0.0.1:43123/api/health')
    navigate(pageEvent, 'http://127.0.0.1:5173/tasks')
    sessionListeners.get('will-download')?.(downloadEvent)

    expect(backendEvent.preventDefault).toHaveBeenCalledOnce()
    expect(redirectEvent.preventDefault).toHaveBeenCalledOnce()
    expect(pageEvent.preventDefault).not.toHaveBeenCalled()
    expect(downloadEvent.preventDefault).toHaveBeenCalledOnce()
    expect(openHandler?.({ url: 'https://example.com' })).toEqual({ action: 'deny' })
    expect(blocked).toHaveBeenCalledTimes(4)
  })

  it('keeps the security guard while allowing one Main-managed retry action', async () => {
    const listeners = new Map<string, Array<(...args: unknown[]) => void>>()
    const currentUrl = 'data:text/html;charset=utf-8,managed-error'
    const blocked = vi.fn()
    const retry = vi.fn(async () => undefined)
    const window = {
      isDestroyed: vi.fn(() => false),
      webContents: {
        getURL: vi.fn(() => currentUrl),
        setWindowOpenHandler: vi.fn(),
        on: vi.fn((event: string, handler: (...args: unknown[]) => void) => {
          listeners.set(event, [...(listeners.get(event) ?? []), handler])
        }),
        session: {
          on: vi.fn(),
          setPermissionCheckHandler: vi.fn(),
          setPermissionRequestHandler: vi.fn(),
          webRequest: { onHeadersReceived: vi.fn() },
        },
      },
    } as unknown as BrowserWindow
    installWindowSecurity(
      window,
      () => ['http://127.0.0.1:5173'],
      () => ['http://127.0.0.1:5173'],
      true,
      blocked,
    )
    const navigation = new ManagedRendererRetryNavigation(window, retry)
    navigation.armForStatusPage(currentUrl)
    const event = { preventDefault: vi.fn() }

    for (const listener of listeners.get('will-navigate') ?? []) {
      listener(event, MANAGED_RENDERER_RETRY_ACTION)
    }
    await vi.waitFor(() => expect(retry).toHaveBeenCalledOnce())

    expect(listeners.get('will-navigate')).toHaveLength(2)
    expect(event.preventDefault).toHaveBeenCalledTimes(2)
    expect(blocked).toHaveBeenCalledWith(MANAGED_RENDERER_RETRY_ACTION)
  })

  it('trusts only the current main frame at an allowed origin for IPC', () => {
    const mainFrame = { url: 'http://127.0.0.1:5173/tasks' }
    const webContents = { mainFrame }
    const window = { webContents }
    const origins = ['http://127.0.0.1:5173']

    expect(isTrustedRendererSender({ sender: webContents, senderFrame: mainFrame }, window, origins)).toBe(true)
    expect(isTrustedRendererSender({ sender: webContents, senderFrame: { url: mainFrame.url } }, window, origins)).toBe(false)
    mainFrame.url = 'https://example.com/'
    expect(isTrustedRendererSender({ sender: webContents, senderFrame: mainFrame }, window, origins)).toBe(false)
  })
})

it('only admits bounded native device archive CSV/XLSX formats and exact site/launch/filter', () => {
  const valid = { apiPath: '/api/v2/integer/catalog/device-archive/export',
    suggestedName: '设备档案.csv', query: { site_id: '19', requested_launch_id: 'a'.repeat(32), org_id: '2', kind: 'switch' } }
  expect(validateBackendDownloadRequest(valid)).toMatchObject(valid)
  for (const extra of [{site_id:'0'}, {requested_launch_id:'bad'}, {unassigned:'true'}, {kind:'anything'},
    {search:' '}, {org_id:'9223372036854775808'}, {password:'x'}, {path:'C:/other'}]) {
    expect(() => validateBackendDownloadRequest({...valid, query:{...valid.query,...extra}})).toThrow()
  }
  expect(() => validateBackendDownloadRequest({...valid,suggestedName:'archive.json'})).toThrow()
  const selected={...valid,query:{site_id:'19',requested_launch_id:'a'.repeat(32),mode:'selected',selected_ids:'9007199254740993,2'}}
  expect(validateBackendDownloadRequest(selected)).toMatchObject(selected)
  const workbook = {...valid, query:{...valid.query,format:'xlsx'}, suggestedName:'设备档案.xlsx'}
  expect(validateBackendDownloadRequest(workbook)).toMatchObject(workbook)
  expect(() => validateBackendDownloadRequest({...workbook,suggestedName:'设备档案.csv'})).toThrow()
  for(const extra of [{selected_ids:''},{selected_ids:'01'},{selected_ids:'1,1'},{selected_ids:'1,9223372036854775808'},
    {selected_ids:Array.from({length:101},(_,i)=>String(i+1)).join(',')},{mode:'all'},{org_id:'2'},{search:'x'},{unassigned:'false'},{kind:'switch'},{format:'ods'}])
    expect(()=>validateBackendDownloadRequest({...selected,query:{...selected.query,...extra}})).toThrow()
  expect(()=>validateBackendDownloadRequest({...valid,query:{...valid.query,selected_ids:'1'}})).toThrow()
})

it('accepts only bounded exact selected WMESH event range downloads',()=>{
  const query={site_id:'19',requested_launch_id:'a'.repeat(32),device_id:'17',address_id:'14',role:'BACKUP',from_at:'2026-12-21T00:00:00.000Z',before_at:'2026-12-22T00:00:00.000Z',event_type:'WMESH_ALL',format:'json',mac:'0200-0000-0001'}
  const request={apiPath:'/api/v2/integer/history-index/wmesh-event-export',query,suggestedName:'events.json'}
  expect(validateBackendDownloadRequest(request)).toMatchObject({query})
  for(const invalid of [{...query,device_id:''},{...query,role:'ALL'},{...query,before_at:'2026-12-23T00:00:00.000Z'},{...query,mac:'0200'},{...query,event_type:'MR_LOG'},{...query,scope:'site'}])
    expect(()=>validateBackendDownloadRequest({...request,query:invalid})).toThrow()
  expect(()=>validateBackendDownloadRequest({...request,suggestedName:'events.csv'})).toThrow()
})

it('allows exact selected Syslog message export through 31 days without any widening or hidden filter',()=>{
  const query={site_id:'19',requested_launch_id:'a'.repeat(32),device_id:'17',address_id:'14',role:'BACKUP',
    from_at:'2026-12-01T00:00:00.000Z',before_at:'2027-01-01T00:00:00.000Z',event_type:'SYSLOG_ALL',format:'json'}
  const request={apiPath:'/api/v2/integer/history-index/wmesh-event-export',query,suggestedName:'netconsole-v2-syslog-messages.json'}
  expect(validateBackendDownloadRequest(request)).toMatchObject({query})
  for(const invalid of [{...query,before_at:'2027-01-01T00:00:00.001Z'},{...query,device_id:''},{...query,address_id:'0'},
    {...query,role:'ALL'},{...query,keyword:'x'},{...query,mac:'0200-0000-0001'},{...query,mac_field:'PEER'},
    {...query,targets:'[["17","14"]]'}, {...query,event_type:'WMESH_ALL'}])
    expect(()=>validateBackendDownloadRequest({...request,query:invalid})).toThrow()
  expect(()=>validateBackendDownloadRequest({...request,suggestedName:'messages.csv'})).toThrow()
})

it('allows exact selected AP connection event export through 31 days on the enrolled address',()=>{
  const query={site_id:'19',requested_launch_id:'a'.repeat(32),device_id:'17',address_id:'14',role:'BACKUP',
    from_at:'2026-12-01T00:00:00.000Z',before_at:'2027-01-01T00:00:00.000Z',event_type:'APMGR_ALL',format:'json'}
  const request={apiPath:'/api/v2/integer/history-index/wmesh-event-export',query,suggestedName:'netconsole-v2-ap-connection-events.json'}
  expect(validateBackendDownloadRequest(request)).toMatchObject({query})
  for(const invalid of [{...query,before_at:'2027-01-01T00:00:00.001Z'},{...query,device_id:''},{...query,address_id:'0'},
    {...query,role:'ALL'},{...query,targets:'[["17","14"]]'},{...query,event_type:'WMESH_ALL'}])
    expect(()=>validateBackendDownloadRequest({...request,query:invalid})).toThrow()
  expect(()=>validateBackendDownloadRequest({...request,suggestedName:'events.csv'})).toThrow()
})

it('accepts exact local or peer Mesh-Link observation downloads, never mixed scope',()=>{
  const query={site_id:'19',requested_launch_id:'a'.repeat(32),device_id:'17',address_id:'14',role:'BACKUP',from_at:'2026-12-21T00:00:00.000Z',before_at:'2026-12-22T00:00:00.000Z',operation:'MR_MESH_LINK',origin:'MACHINE_RETURN',format:'json'}
  const request={apiPath:'/api/v2/integer/history-index/mesh-observation-export',query,suggestedName:'mesh.json'}
  expect(validateBackendDownloadRequest(request)).toMatchObject({query})
  expect(validateBackendDownloadRequest({...request,query:{...query,operation:'AC_MESH_LINK',origin:'NATIVE_CAPTURE'}})).toMatchObject({apiPath:request.apiPath})
  const archive = {...query,origin:'NATIVE_CAPTURE',include_raw_only:'true'}
  for (const operation of ['MR_MESH_LINK','MR_MESH_SWITCH_HISTORY','MR_CHANNEL_BUSY']) {
    const archiveQuery = {...archive,operation}
    expect(validateBackendDownloadRequest({...request,query:archiveQuery})).toMatchObject({query:archiveQuery})
  }
  for(const invalid of [{...query,device_id:''},{...query,role:'ALL'},{...query,origin:'ALL'},{...query,operation:'SYSLOG'},{...query,scope:'site'},
    {...query,operation:'MR_CHANNEL_BUSY',origin:'NATIVE_CAPTURE'}, {...archive,include_raw_only:'false'},
    {...archive,operation:'AC_MESH_LINK'}, {...archive,origin:'MACHINE_RETURN'}])
    expect(()=>validateBackendDownloadRequest({...request,query:invalid})).toThrow()
})

it('permits only exact unassociated Syslog source and saved state in the local JSON save route',()=>{
  const query={site_id:'19',requested_launch_id:'a'.repeat(32),source_ip:'192.0.2.5',mapping_state:'AMBIGUOUS',
    from_at:'2026-12-01T00:00:00.000Z',before_at:'2027-01-01T00:00:00.000Z',format:'json'}
  const request={apiPath:'/api/v2/integer/history-index/syslog-unassociated-export',query,suggestedName:'netconsole-v2-syslog-unassociated.json'}
  expect(validateBackendDownloadRequest(request)).toMatchObject({query})
  for(const invalid of [{...query,mapping_state:'MAPPED'},{...query,source_ip:'*'},{...query,device_id:'17'},{...query,role:'PRIMARY'},
    {...query,keyword:'x'},{...query,before_at:'2027-01-01T00:00:00.001Z'}])
    expect(()=>validateBackendDownloadRequest({...request,query:invalid})).toThrow()
  expect(()=>validateBackendDownloadRequest({...request,suggestedName:'unassociated.csv'})).toThrow()
})

it('permits source-bound local MESH analysis JSON and ZIP reports through the integrity-checked download route',()=>{
  const request={apiPath:'/api/v2/integer/local-mesh-log/inspect/reports/'+'a'.repeat(32),
    query:{site_id:'19',requested_launch_id:'b'.repeat(32)},suggestedName:'mesh-analysis.json',
    expectedSizeBytes:128,expectedSha256:'c'.repeat(64)}
  expect(validateBackendDownloadRequest(request)).toMatchObject(request)
  expect(validateBackendDownloadRequest({...request,suggestedName:'mesh-analysis.zip'}).suggestedName).toBe('mesh-analysis.zip')
  expect(()=>validateBackendDownloadRequest({...request,expectedSizeBytes:0})).toThrow()
  expect(()=>validateBackendDownloadRequest({...request,expectedSizeBytes:100*1024*1024+1})).toThrow()
  expect(() => validateBackendDownloadRequest({ ...request, expectedSizeBytes: undefined, expectedSha256: undefined }))
    .toThrow('download integrity metadata must include size and SHA-256')
  expect(() => validateBackendDownloadRequest({ ...request, expectedSizeBytes: undefined })).toThrow()
  expect(() => validateBackendDownloadRequest({ ...request, expectedSha256: undefined })).toThrow()
  expect(()=>validateBackendDownloadRequest({...request,suggestedName:'mesh-analysis.csv'})).toThrow()
  expect(()=>validateBackendDownloadRequest({...request,query:{...request.query,site_id:'0'}})).toThrow()
  expect(()=>validateBackendDownloadRequest({...request,query:{...request.query,extra:'x'}})).toThrow()
})
