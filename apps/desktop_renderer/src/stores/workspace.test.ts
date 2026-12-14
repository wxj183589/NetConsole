// @vitest-environment happy-dom

import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useWorkspaceStore } from './workspace'

function createTestRouter(initial = '/') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'dashboard', component: {}, meta: { title: 'Dashboard' } },
      { path: '/devices', name: 'devices', component: {}, meta: { title: '设备管理' } },
      { path: '/storage-management', name: 'site-storage', component: {}, meta: { preserveStartupRoute: true } },
      { path: '/rail-transit/base-data', name: 'rail-transit-base-data', component: {}, meta: { title: '基础资料' } },
      { path: '/rail-transit/infrastructure', name: 'rail-transit-infrastructure', component: {}, meta: { title: '基础设施' } },
      { path: '/devices/:deviceId', name: 'device-detail', component: {}, meta: {
        title: '设备详情',
        workspace: { identity: 'resource', resourceParams: ['deviceId'], allowDuplicate: true },
      } },
      { path: '/mesh', name: 'mesh', component: {}, meta: {
        title: 'MESH',
        workspace: { identity: 'singleton', cache: true, allowDuplicate: false },
      } },
      { path: '/file-manager', name: 'device-file-manager', component: {}, meta: {
        title: '文件管理', workspace: { identity: 'singleton', cache: true, allowDuplicate: false },
      } },
      { path: '/device-files', name: 'device-file-downloads', redirect: to => ({
        name: 'device-file-manager',
        query: { ...to.query, view: typeof to.query.view === 'string' ? to.query.view : 'downloads' },
        hash: to.hash,
      }), meta: { title: '文件管理' } },
      { path: '/console', name: 'device-console', component: {}, meta: {
        title: '控制台',
        workspace: { identity: 'resource', resourceQuery: ['site_id', 'device_uuid'], cache: true, allowDuplicate: false },
      } },
      { path: '/settings', name: 'system-settings', component: {}, meta: { title: '系统设置' } },
    ],
  })
  return router.push(initial).then(() => router)
}

beforeEach(() => {
  setActivePinia(createPinia())
  localStorage.clear()
  sessionStorage.clear()
  Reflect.deleteProperty(window, 'netconsoleDesktop')
})

describe('workspace store', () => {
  it('keeps the rendered tab active when navigation is refused and permits a later retry', async () => {
    const router = await createTestRouter()
    const store = useWorkspaceStore()
    await store.initialize(router)
    const remove = router.beforeEach(to => to.path !== '/devices')

    await store.openOrActivateRoute('/devices')
    expect(router.currentRoute.value.path).toBe('/')
    expect(store.activeTab?.routeFullPath).toBe('/')
    expect(store.tabs.filter(tab => tab.routeFullPath === '/devices')).toHaveLength(1)

    remove()
    await store.openOrActivateRoute('/devices')
    expect(router.currentRoute.value.path).toBe('/devices')
    expect(store.activeTab?.routeFullPath).toBe('/devices')
  })

  it('activates singleton tabs, separates resources, and duplicates instances', async () => {
    const router = await createTestRouter()
    const store = useWorkspaceStore()
    await store.initialize(router)

    const devices = await store.openOrActivateRoute('/devices')
    await store.openOrActivateRoute('/devices')
    expect(store.tabs.filter((tab) => tab.identityKey === devices.identityKey)).toHaveLength(1)

    const deviceA = await store.openOrActivateRoute('/devices/device-a')
    const deviceB = await store.openOrActivateRoute('/devices/device-b')
    expect(deviceA.identityKey).not.toBe(deviceB.identityKey)

    const duplicate = await store.duplicateTab(deviceB.id)
    expect(duplicate?.instanceId).not.toBe(deviceB.instanceId)
    expect(duplicate?.cacheKey).not.toBe(deviceB.cacheKey)
  })

  it('keeps one console resource tab per site and device while reusing the same device tab', async () => {
    const router = await createTestRouter('/devices')
    const store = useWorkspaceStore()
    await store.initialize(router)
    const source = store.activeTab

    const first = await store.openOrActivateRoute('/console?site_id=site-a&device_uuid=device-a&device_name=A')
    store.updateTabTitle('控制台 · A', first.id)
    const second = await store.openOrActivateRoute('/console?site_id=site-a&device_uuid=device-b&device_name=B')
    const reopened = await store.openOrActivateRoute('/console?site_id=site-a&device_uuid=device-a&device_name=A')

    expect(reopened.id).toBe(first.id)
    expect(first.identityKey).not.toBe(second.identityKey)
    expect(store.tabs.filter(tab => tab.routeName === 'device-console')).toHaveLength(2)
    expect(store.activeTabId).toBe(first.id)
    expect(first.title).toBe('控制台 · A')
    await store.closeTab(first.id)
    expect(store.activeTabId).toBe(source?.id)
    expect(router.currentRoute.value.fullPath).toBe('/devices')
  })

  it('reorders tabs inside their pinned group without changing the active route', async () => {
    const router = await createTestRouter()
    const store = useWorkspaceStore()
    await store.initialize(router)
    const devices = await store.openOrActivateRoute('/devices')
    const mesh = await store.openOrActivateRoute('/mesh')
    const first = store.tabs[0]
    store.pinTab(first.id)

    store.moveTab(mesh.id, first.id)
    expect(store.tabs[0].id).toBe(first.id)
    store.moveTab(mesh.id, devices.id)
    expect(store.tabs.map(tab => tab.id)).toEqual([first.id, mesh.id, devices.id])
    expect(store.activeTabId).toBe(mesh.id)
    expect(router.currentRoute.value.path).toBe('/mesh')
    store.dispose()
  })

  it('atomically reuses the MESH tab for a new session and keeps its cache key stable', async () => {
    const router = await createTestRouter()
    const store = useWorkspaceStore()
    await store.initialize(router)
    const mesh = await store.openOrActivateRoute('/mesh?z=2&session_id=session-1&a=1')
    store.updateTabTitle('MESH：列车06-MR-CT', mesh.id)
    const initialCacheKey = mesh.cacheKey
    await store.openOrActivateRoute('/mesh?session_id=session-2')

    expect(store.tabs.filter((tab) => tab.identityKey === mesh.identityKey)).toHaveLength(1)
    expect(mesh.routeFullPath).toBe('/mesh?session_id=session-2')
    expect(mesh.cacheKey).toBe(initialCacheKey)
    expect(mesh.title).toBe('MESH：列车06-MR-CT')
    expect(router.currentRoute.value.fullPath).toBe('/mesh?session_id=session-2')
    expect(store.routeCacheKey('/mesh?session_id=session-pending')).toBe(initialCacheKey)

    const duplicate = await store.duplicateTab(mesh.id)
    expect(duplicate).toBeNull()
    expect(store.tabs.filter((tab) => tab.routeName === 'mesh')).toHaveLength(1)
    expect(store.routeCacheKey('/mesh?session_id=session-2')).toBe(initialCacheKey)
    expect(store.cachedTabs.map((tab) => tab.id)).toEqual([mesh.id])
  })

  it('returns base data to its overview landing page after workspace re-entry while preserving explicit deep links', async () => {
    const router = await createTestRouter('/rail-transit/base-data?tab=stations')
    const store = useWorkspaceStore()
    await store.initialize(router)
    const baseData = store.activeTab!

    expect(router.currentRoute.value.fullPath).toBe('/rail-transit/base-data?tab=stations')

    await store.openOrActivateRoute('/devices')
    await store.activateTab(baseData.id)
    expect(router.currentRoute.value.fullPath).toBe('/rail-transit/base-data')
    expect(baseData.routeFullPath).toBe('/rail-transit/base-data')

    await store.openOrActivateRoute('/rail-transit/base-data?tab=trackside-ap')
    expect(router.currentRoute.value.fullPath).toBe('/rail-transit/base-data?tab=trackside-ap')
    await store.openOrActivateRoute('/rail-transit/base-data')
    expect(router.currentRoute.value.fullPath).toBe('/rail-transit/base-data')
    await store.openOrActivateRoute('/devices')
    await store.activateTab(baseData.id)
    expect(router.currentRoute.value.fullPath).toBe('/rail-transit/base-data')
  })

  it('keeps infrastructure node intent and base-data tabs in separate workspace entries', async () => {
    const router = await createTestRouter('/rail-transit/base-data?tab=import-audit')
    const store = useWorkspaceStore()
    await store.initialize(router)
    const base = store.activeTab!
    const infrastructure = await store.openOrActivateRoute('/rail-transit/infrastructure?node_uid=station-1')
    expect(infrastructure.id).not.toBe(base.id)
    expect(infrastructure.cacheKey).not.toBe(base.cacheKey)
    await store.activateTab(base.id)
    expect(router.currentRoute.value.path).toBe('/rail-transit/base-data')
    await store.activateTab(infrastructure.id)
    expect(router.currentRoute.value.fullPath).toBe('/rail-transit/infrastructure?node_uid=station-1')
    expect(base.routeName).toBe('rail-transit-base-data')
    expect(infrastructure.routeName).toBe('rail-transit-infrastructure')
  })

  it('restores a persisted base data edit tab to the overview landing page', async () => {
    Object.defineProperty(window, 'netconsoleDesktop', {
      configurable: true,
      value: {
        getWorkspaceWindowState: vi.fn(async () => ({
          windowId: 'main',
          snapshot: {
            schemaVersion: 1,
            windowId: 'main',
            activeTabId: 'base-data',
            tabs: [{
              id: 'base-data',
              instanceId: 'base-data',
              routeFullPath: '/rail-transit/base-data?tab=trackside-ap',
              title: '基础资料',
              identityKey: 'ignored',
              cacheKey: 'base-data',
              pinned: false,
              openedAt: 1,
              lastActivatedAt: 1,
            }],
          },
        })),
        saveWorkspaceWindowState: vi.fn(async () => undefined),
        setWorkspaceWindowTitle: vi.fn(),
      },
    })
    const router = await createTestRouter('/devices')
    const store = useWorkspaceStore()

    await store.initialize(router)

    expect(router.currentRoute.value.fullPath).toBe('/rail-transit/base-data')
    expect(store.activeTab?.routeFullPath).toBe('/rail-transit/base-data')
  })

  it('honors a maintenance bookmark with a restored workspace', async () => {
    const router = await createTestRouter('/storage-management?site_focus=1')
    const store = useWorkspaceStore()
    vi.stubGlobal('netconsoleDesktop', {
      getWorkspaceWindowState: vi.fn(async () => ({
        windowId: 'main',
        snapshot: {
          schemaVersion: 1, windowId: 'main', activeTabId: 'base-data', tabs: [{
            id: 'base-data', instanceId: 'base-data', cacheKey: 'base-data',
            routeFullPath: '/rail-transit/base-data', title: '基础资料',
            pinned: false, openedAt: 1, lastActivatedAt: 1,
          }],
        },
      })),
    })
    await store.initialize(router)
    expect(router.currentRoute.value.fullPath).toBe('/storage-management?site_focus=1')
    expect(store.activeTab?.routeName).toBe('site-storage')
    expect(store.tabs.some(tab => tab.routeName === 'rail-transit-base-data')).toBe(true)
  })

  it('honors an explicit base-data bookmark on reload even when a persisted workspace exists', async () => {
    Object.defineProperty(window, 'netconsoleDesktop', { configurable:true, value:{
      getWorkspaceWindowState: vi.fn(async()=>({windowId:'main',snapshot:{schemaVersion:1,windowId:'main',activeTabId:'infra',tabs:[{
        id:'infra',instanceId:'infra',routeFullPath:'/rail-transit/infrastructure?node_uid=station-1',title:'基础设施',identityKey:'ignored',cacheKey:'infra',pinned:false,openedAt:1,lastActivatedAt:1,
      }]}})), saveWorkspaceWindowState:vi.fn(async()=>undefined),setWorkspaceWindowTitle:vi.fn(),
    } })
    const router=await createTestRouter('/rail-transit/base-data?tab=import-audit')
    const store=useWorkspaceStore(); await store.initialize(router)
    expect(router.currentRoute.value.fullPath).toBe('/rail-transit/base-data?tab=import-audit')
    expect(store.activeTab?.routeName).toBe('rail-transit-base-data')
    expect(store.tabs).toHaveLength(2)
    expect(store.tabs.find((tab) => tab.id === 'infra')?.routeFullPath).toBe('/rail-transit/infrastructure?node_uid=station-1')
    expect(store.activeTab?.cacheKey).not.toBe('infra')
  })

  it('honors a legacy file bookmark instead of restoring stale file-manager state', async () => {
    Object.defineProperty(window, 'netconsoleDesktop', { configurable:true, value:{
      getWorkspaceWindowState: vi.fn(async()=>({windowId:'main',snapshot:{schemaVersion:1,windowId:'main',activeTabId:'files',tabs:[{
        id:'files',instanceId:'files',routeFullPath:'/file-manager?device_uuid=stale&view=sftp',title:'文件管理',identityKey:'ignored',cacheKey:'files',pinned:false,openedAt:1,lastActivatedAt:1,
      }]}})), saveWorkspaceWindowState:vi.fn(async()=>undefined),setWorkspaceWindowTitle:vi.fn(),
    } })
    const router=await createTestRouter('/device-files?compat=1#legacy')
    const store=useWorkspaceStore(); await store.initialize(router)
    expect(router.currentRoute.value.fullPath).toBe('/file-manager?compat=1&view=downloads#legacy')
    expect(store.activeTab?.routeFullPath).toBe('/file-manager?compat=1&view=downloads#legacy')
    expect(store.activeTab?.routeFullPath).not.toContain('device_uuid=stale')
  })

  it('opens the overview after a site switch removes the prior base data tab', async () => {
    const router = await createTestRouter('/rail-transit/base-data?tab=trackside-ap')
    const store = useWorkspaceStore()
    await store.initialize(router)

    await store.prepareForSiteSwitch('line-b', '/settings?section=site-storage')
    await store.openOrActivateRoute('/rail-transit/base-data')

    expect(router.currentRoute.value.fullPath).toBe('/rail-transit/base-data')
    expect(store.activeTab?.routeFullPath).toBe('/rail-transit/base-data')
  })

  it('closes the active tab toward the left', async () => {
    const router = await createTestRouter()
    const store = useWorkspaceStore()
    await store.initialize(router)

    const device = await store.openOrActivateRoute('/devices/device-a')
    const leftId = store.tabs[store.tabs.findIndex((tab) => tab.id === device.id) - 1].id
    await store.closeTab(device.id)
    expect(store.activeTabId).toBe(leftId)
  })

  it('returns a console tab to the business tab that opened it', async () => {
    const router = await createTestRouter('/devices')
    const store = useWorkspaceStore()
    await store.initialize(router)
    const source = store.activeTab!
    await store.openOrActivateRoute('/settings')
    const consoleTab = await store.openOrActivateRoute('/console?site_id=site-a&device_uuid=device-a')
    store.setTabReturnTarget(consoleTab.id, source.id)

    await store.closeTab(consoleTab.id)

    expect(store.activeTabId).toBe(source.id)
    expect(router.currentRoute.value.fullPath).toBe('/devices')
  })

  it('keeps pinned tabs when closing others or tabs to the right', async () => {
    const router = await createTestRouter()
    const store = useWorkspaceStore()
    await store.initialize(router)
    const pinned = await store.openOrActivateRoute('/devices')
    store.pinTab(pinned.id)
    const target = await store.openOrActivateRoute('/devices/device-a')
    await store.openOrActivateRoute('/devices/device-b')
    await store.closeOtherTabs(target.id)
    expect(store.tabs.map((tab) => tab.id)).toEqual([pinned.id, target.id])

    await store.openOrActivateRoute('/mesh?session_id=session-2')
    store.closeTabsToRight(pinned.id)
    expect(store.tabs.some((tab) => tab.id === pinned.id)).toBe(true)
  })

  it('falls back from corrupt persistence and excludes sensitive query data', async () => {
    localStorage.setItem('netconsole.workspace.v1', '{"schemaVersion":1,"tabs":"broken"}')
    const router = await createTestRouter('/mesh?session_id=session-1&confirm_token=secret')
    const store = useWorkspaceStore()
    await store.initialize(router)
    expect(store.tabs).toHaveLength(1)
    expect(JSON.stringify(store.createSnapshot())).not.toContain('secret')
  })

  it('does not persist temporary FIT-AP console tabs', async () => {
    const router = await createTestRouter()
    const store = useWorkspaceStore()
    await store.initialize(router)
    const temporary = await store.openOrActivateRoute(
      '/console?site_id=site-a&device_uuid=terminal-fit-ap-ap-1&temporary_fit_ap=1&fit_ap_ac_id=ac-1&fit_ap_id=ap-1',
    )

    expect(store.tabs.some(tab => tab.id === temporary.id)).toBe(true)
    const snapshot = store.createSnapshot()
    expect(snapshot.tabs.some(tab => tab.id === temporary.id)).toBe(false)
    expect(snapshot.activeTabId).not.toBe(temporary.id)
  })

  it('ignores and clears legacy tabs on a cold Electron start without touching preferences', async () => {
    localStorage.setItem('netconsole.workspace.v1', JSON.stringify({
      schemaVersion: 1,
      windowId: 'main',
      activeTabId: 'tasks-tab',
      tabs: [{ id: 'tasks-tab', routeFullPath: '/tasks' }],
    }))
    localStorage.setItem('netconsole.theme', 'dark')
    sessionStorage.setItem('netconsole.web.open-page-tabs', JSON.stringify({
      version: 1,
      activeRouteName: 'tasks',
      tabs: [{ routeName: 'tasks', path: '/tasks', title: '任务中心' }],
    }))
    Object.defineProperty(window, 'netconsoleDesktop', {
      configurable: true,
      value: {
        getWorkspaceWindowState: vi.fn(async () => ({ windowId: 'main', snapshot: null })),
        saveWorkspaceWindowState: vi.fn(async () => undefined),
        setWorkspaceWindowTitle: vi.fn(),
      },
    })
    const router = await createTestRouter()
    const store = useWorkspaceStore()

    await store.initialize(router)

    expect(store.tabs).toHaveLength(1)
    expect(store.activeTab?.routeName).toBe('dashboard')
    expect(store.activeTab?.routeFullPath).toBe('/')
    expect(router.currentRoute.value.fullPath).toBe('/')
    expect(localStorage.getItem('netconsole.workspace.v1')).toBeNull()
    expect(sessionStorage.getItem('netconsole.web.open-page-tabs')).toBeNull()
    expect(localStorage.getItem('netconsole.theme')).toBe('dark')
  })

  it('uses the Electron bridge for pop-out without exposing arbitrary URLs', async () => {
    const openWorkspaceWindow = vi.fn(async () => ({ success: true }))
    Object.defineProperty(window, 'netconsoleDesktop', {
      configurable: true,
      value: {
        getWorkspaceWindowState: vi.fn(async () => ({ windowId: 'main', snapshot: null })),
        saveWorkspaceWindowState: vi.fn(async () => undefined),
        setWorkspaceWindowTitle: vi.fn(),
        openWorkspaceWindow,
      },
    })
    const router = await createTestRouter('/mesh?session_id=session-1')
    const store = useWorkspaceStore()
    await store.initialize(router)
    await expect(store.popOutTab()).resolves.toEqual({ success: true })
    expect(openWorkspaceWindow).toHaveBeenCalledWith({
      routeFullPath: '/mesh?session_id=session-1',
      title: 'MESH',
      tabId: store.activeTab?.id,
    })
  })

  it('removes site-scoped tabs and restores the checkpoint when switching fails', async () => {
    const router = await createTestRouter()
    const store = useWorkspaceStore()
    await store.initialize(router)
    await store.openOrActivateRoute('/devices')
    await store.openOrActivateRoute('/mesh?session_id=mr-id%3A1')
    const beforeSwitch = store.createSnapshot()
    const event = vi.fn()
    window.addEventListener('netconsole:before-site-switch', event)

    const checkpoint = await store.prepareForSiteSwitch(
      'line-b',
      '/settings?section=site-storage&site_focus=site-switch-1',
    )

    expect(checkpoint).toEqual(beforeSwitch)
    expect(event).toHaveBeenCalledOnce()
    expect(store.tabs.map((tab) => tab.routeName)).toEqual(['dashboard', 'system-settings'])
    expect(store.activeTab?.routeFullPath).toContain('section=site-storage')
    expect(JSON.stringify(store.createSnapshot())).not.toContain('session_id')

    await store.restoreAfterFailedSiteSwitch(checkpoint)
    expect(store.createSnapshot()).toMatchObject({
      windowId: beforeSwitch.windowId,
      activeTabId: beforeSwitch.activeTabId,
      tabs: beforeSwitch.tabs.map(({ lastActivatedAt: _lastActivatedAt, ...tab }) => expect.objectContaining(tab)),
    })
    expect(router.currentRoute.value.query.session_id).toBe('mr-id:1')
    window.removeEventListener('netconsole:before-site-switch', event)
  })

  it('aborts site preparation when a mounted page cancels the switch', async () => {
    const router = await createTestRouter('/mesh')
    const store = useWorkspaceStore()
    await store.initialize(router)
    const blocker = (event: Event) => event.preventDefault()
    window.addEventListener('netconsole:before-site-switch', blocker)

    await expect(store.prepareForSiteSwitch(
      'line-b',
      '/settings?section=site-storage&site_focus=site-switch-cancelled',
    )).rejects.toMatchObject({ name: 'SiteSwitchCancelled' })
    expect(router.currentRoute.value.path).toBe('/mesh')
    window.removeEventListener('netconsole:before-site-switch', blocker)
  })
})
