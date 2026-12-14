import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { isNavigationFailure, NavigationFailureType, type Router } from 'vue-router'

import {
  WORKSPACE_DEFAULT_ROUTE,
  canonicalizeWorkspaceRoute,
  sanitizeWorkspaceTitle,
} from '../workspace/route-identity'
import {
  WORKSPACE_SCHEMA_VERSION,
  loadWorkspace,
  saveWorkspace,
} from '../workspace/persistence'
import {
  WORKSPACE_TITLE_EVENT,
  openWorkspaceWindow,
  updateDesktopWorkspaceTitle,
} from '../workspace/runtime'
import type {
  CanonicalWorkspaceRoute,
  WorkspaceTab,
  WorkspaceWindowState,
} from '../workspace/types'
import { notifyBeforeSiteSwitch, SiteSwitchCancelled } from '../workspace/site-switch'

const SAVE_DEBOUNCE_MS = 250
const BASE_DATA_ROUTE_NAME = 'rail-transit-base-data'

function isTemporaryFitApRoute(routeFullPath: string): boolean {
  const [pathname, query = ''] = routeFullPath.split('?', 2)
  return pathname === '/console' && new URLSearchParams(query).get('temporary_fit_ap') === '1'
}

export const useWorkspaceStore = defineStore('workspace', () => {
  const windowId = ref('browser-main')
  const tabs = ref<WorkspaceTab[]>([])
  const activeTabId = ref('')
  const initialized = ref(false)
  let router: Router | undefined
  let removeAfterEach: (() => void) | undefined
  let saveTimer: ReturnType<typeof setTimeout> | undefined
  let activation = 0
  let removeTransferListener: (() => void) | undefined
  const returnTargets = new Map<string, string>()

  const activeTab = computed(() => (
    tabs.value.find((tab) => tab.id === activeTabId.value) || null
  ))
  const activeCacheKey = computed(() => activeTab.value?.cacheKey || '')
  const cachedTabs = computed(() => tabs.value.filter((tab) => routePolicy(tab.routeFullPath)?.cache))

  function routeCacheKey(routeFullPath: string): string {
    const current = activeTab.value
    if (current?.routeFullPath === routeFullPath) return current.cacheKey
    const exact = tabs.value.find((tab) => tab.routeFullPath === routeFullPath)
    if (exact) return exact.cacheKey
    if (current && router) {
      const resolved = router.resolve(routeFullPath)
      if (typeof resolved.name === 'string' && resolved.name === current.routeName) {
        return current.cacheKey
      }
    }
    return routeFullPath
  }

  async function initialize(nextRouter: Router): Promise<void> {
    if (initialized.value) return
    router = nextRouter
    const restored = await loadWorkspace(nextRouter)
    windowId.value = restored.windowId
    if (restored.snapshot) {
      restoreSnapshot(restored.snapshot)
    } else {
      const initial = safeCanonical(nextRouter.currentRoute.value.fullPath)
      const tab = createTab(initial)
      tabs.value = [tab]
      activeTabId.value = tab.id
    }
    sortTabs()
    removeAfterEach = nextRouter.afterEach((to, _from, failure) => {
      if (!failure) synchronizeRoute(to.fullPath)
    })
    initialized.value = true
    removeTransferListener = window.netconsoleDesktop?.onWorkspaceTabTransferred?.(event => {
      if ('removed' in event) {
        void closeTab(event.removed)
      } else if (!tabs.value.some(tab => tab.id === event.added.id)) {
        tabs.value.push(event.added)
        sortTabs()
        void activateTab(event.added.id, { preserveRouteIntent: true })
      }
    })
    const initialRoute = nextRouter.currentRoute.value
    const explicitBaseDataLink = initialRoute.name === BASE_DATA_ROUTE_NAME && typeof initialRoute.query.tab === 'string'
    const explicitDeepLink = explicitBaseDataLink || Boolean(initialRoute.redirectedFrom)
      || initialRoute.meta.preserveStartupRoute === true
    if (explicitDeepLink) await openOrActivateRoute(initialRoute.fullPath)
    const restoredTarget = activeTab.value?.routeFullPath || WORKSPACE_DEFAULT_ROUTE
    const target = explicitDeepLink ? initialRoute.fullPath : restored.snapshot
      ? landingRouteForWorkspaceActivation(restoredTarget)
      : restoredTarget
    if (target !== restoredTarget && activeTab.value) {
      updateTabRouteIntent(activeTab.value, safeCanonical(target))
    }
    if (nextRouter.currentRoute.value.fullPath !== target) {
      await nextRouter.replace(target)
    }
    syncTitle()
    scheduleSave()
    window.addEventListener('beforeunload', flushPersistence)
    window.addEventListener(WORKSPACE_TITLE_EVENT, handleTitleEvent)
  }

  function dispose(): void {
    removeTransferListener?.()
    removeAfterEach?.()
    removeAfterEach = undefined
    window.removeEventListener('beforeunload', flushPersistence)
    window.removeEventListener(WORKSPACE_TITLE_EVENT, handleTitleEvent)
    flushPersistence()
  }

  async function openRoute(
    routeFullPath: string,
    options: { duplicate?: boolean; activate?: boolean } = {},
  ): Promise<WorkspaceTab> {
    const canonical = safeCanonical(routeFullPath)
    if (!options.duplicate && canonical.policy.identity !== 'multiple') {
      const existing = tabs.value.find((tab) => tab.identityKey === canonical.identityKey)
      if (existing) {
        updateTabRouteIntent(existing, canonical)
        if (options.activate !== false) await activateTab(existing.id, { preserveRouteIntent: true })
        else scheduleSave()
        return existing
      }
    }
    const tab = createTab(canonical, Boolean(options.duplicate))
    tabs.value.push(tab)
    sortTabs()
    if (options.activate !== false) await activateTab(tab.id, { preserveRouteIntent: true })
    scheduleSave()
    return tab
  }

  async function openOrActivateRoute(routeFullPath: string): Promise<WorkspaceTab> {
    return openRoute(routeFullPath)
  }

  async function activateTab(
    tabId: string,
    options: { preserveRouteIntent?: boolean } = {},
  ): Promise<void> {
    const tab = tabs.value.find((candidate) => candidate.id === tabId)
    if (!tab) return
    const targetRoute = options.preserveRouteIntent
      ? tab.routeFullPath
      : landingRouteForWorkspaceActivation(tab.routeFullPath)
    if (targetRoute !== tab.routeFullPath) {
      updateTabRouteIntent(tab, safeCanonical(targetRoute))
    }
    activeTabId.value = tab.id
    tab.lastActivatedAt = Date.now()
    syncTitle()
    scheduleSave()
    if (router && router.currentRoute.value.fullPath !== targetRoute) {
      const attempt = ++activation
      const previousRoute = router.currentRoute.value.fullPath
      try {
        const failure = await router.push(targetRoute)
        if (failure && !isNavigationFailure(failure, NavigationFailureType.cancelled)) {
          restoreCurrentTabAfterFailure(attempt, previousRoute)
        }
      } catch {
        restoreCurrentTabAfterFailure(attempt, previousRoute)
      }
    }
  }

  function restoreCurrentTabAfterFailure(attempt: number, previousRoute: string): void {
    if (attempt !== activation || router?.currentRoute.value.fullPath !== previousRoute) return
    const previous = tabs.value.find((tab) => tab.routeFullPath === previousRoute)
    if (previous) activeTabId.value = previous.id
    else synchronizeRoute(previousRoute)
    syncTitle()
    scheduleSave()
  }

  function moveTab(tabId: string, targetId: string): void {
    const from = tabs.value.findIndex(tab => tab.id === tabId)
    const to = tabs.value.findIndex(tab => tab.id === targetId)
    if (from < 0 || to < 0 || from === to || tabs.value[from].pinned !== tabs.value[to].pinned) return
    const [tab] = tabs.value.splice(from, 1)
    tabs.value.splice(to, 0, tab)
    scheduleSave()
  }

  async function closeTab(tabId: string): Promise<void> {
    const index = tabs.value.findIndex((tab) => tab.id === tabId)
    if (index < 0 || tabs.value[index].pinned) return
    const closingActive = activeTabId.value === tabId
    const returnTabId = returnTargets.get(tabId)
    tabs.value.splice(index, 1)
    returnTargets.delete(tabId)
    for (const [sourceId, targetId] of returnTargets) {
      if (targetId === tabId) returnTargets.delete(sourceId)
    }
    if (!closingActive) {
      scheduleSave()
      return
    }
    if (tabs.value.length === 0) {
      const fallback = createTab(safeCanonical(WORKSPACE_DEFAULT_ROUTE))
      tabs.value = [fallback]
      activeTabId.value = fallback.id
    } else {
      activeTabId.value = tabs.value.some(tab => tab.id === returnTabId)
        ? String(returnTabId)
        : tabs.value[Math.max(0, index - 1)]?.id || tabs.value[0].id
    }
    syncTitle()
    scheduleSave()
    if (router && activeTab.value) await router.replace(activeTab.value.routeFullPath)
  }

  async function closeOtherTabs(tabId: string): Promise<void> {
    const target = tabs.value.find((tab) => tab.id === tabId)
    if (!target) return
    tabs.value = tabs.value.filter((tab) => tab.id === tabId || tab.pinned)
    activeTabId.value = target.id
    sortTabs()
    syncTitle()
    scheduleSave()
    if (router?.currentRoute.value.fullPath !== target.routeFullPath) {
      await router?.replace(target.routeFullPath)
    }
  }

  function closeTabsToRight(tabId: string): void {
    const index = tabs.value.findIndex((tab) => tab.id === tabId)
    if (index < 0) return
    const removedIds = new Set(
      tabs.value.slice(index + 1).filter((tab) => !tab.pinned).map((tab) => tab.id),
    )
    tabs.value = tabs.value.filter((tab) => !removedIds.has(tab.id))
    if (removedIds.has(activeTabId.value)) void activateTab(tabId)
    scheduleSave()
  }

  async function duplicateTab(tabId = activeTabId.value): Promise<WorkspaceTab | null> {
    const source = tabs.value.find((tab) => tab.id === tabId)
    if (!source || !canDuplicateTab(source.id)) return null
    return openRoute(source.routeFullPath, { duplicate: true })
  }

  function canDuplicateTab(tabId = activeTabId.value): boolean {
    const source = tabs.value.find((tab) => tab.id === tabId)
    return Boolean(source && routePolicy(source.routeFullPath)?.allowDuplicate)
  }

  function pinTab(tabId: string): void {
    const tab = tabs.value.find((candidate) => candidate.id === tabId)
    if (!tab) return
    tab.pinned = true
    sortTabs()
    scheduleSave()
  }

  function unpinTab(tabId: string): void {
    const tab = tabs.value.find((candidate) => candidate.id === tabId)
    if (!tab) return
    tab.pinned = false
    sortTabs()
    scheduleSave()
  }

  function updateActiveTabRoute(routeFullPath: string): void {
    synchronizeRoute(routeFullPath)
  }

  function updateTabTitle(title: string, tabId = activeTabId.value): void {
    const tab = tabs.value.find((candidate) => candidate.id === tabId)
    if (!tab) return
    tab.title = sanitizeWorkspaceTitle(title)
    if (tab.id === activeTabId.value) syncTitle()
    scheduleSave()
  }

  function setTabReturnTarget(tabId: string, returnTabId: string): void {
    if (tabId === returnTabId) return
    if (!tabs.value.some(tab => tab.id === tabId) || !tabs.value.some(tab => tab.id === returnTabId)) return
    returnTargets.set(tabId, returnTabId)
  }

  async function popOutTab(tabId = activeTabId.value, detach = false): Promise<{ success: boolean; error?: string }> {
    const tab = tabs.value.find((candidate) => candidate.id === tabId)
    if (!tab) return { success: false, error: '当前没有可打开的标签' }
    if (!routePolicy(tab.routeFullPath)?.allowNewWindow || tab.pinned) {
      return { success: false, error: '该页面不允许移到其他窗口' }
    }
    if (!window.netconsoleDesktop?.openWorkspaceWindow) return openWorkspaceWindow(tab.routeFullPath, tab.title)
    await persistNow()
    return openWorkspaceWindow(tab.routeFullPath, tab.title, { tabId, ...(detach ? { detach } : {}) })
  }

  async function acceptTabDrop(source: { windowId: string; tabId: string; routeFullPath: string; title: string }): Promise<{ success: boolean; error?: string }> {
    await persistNow()
    return openWorkspaceWindow(source.routeFullPath, source.title, { fromWindowId: source.windowId, tabId: source.tabId })
  }

  function canMoveTab(tab: WorkspaceTab): boolean {
    return !tab.pinned && Boolean(routePolicy(tab.routeFullPath)?.allowNewWindow)
  }

  async function createWorkspaceWindow(): Promise<{ success: boolean; error?: string }> {
    return openWorkspaceWindow(WORKSPACE_DEFAULT_ROUTE, 'Dashboard')
  }

  function restoreSnapshot(snapshot: WorkspaceWindowState): void {
    windowId.value = snapshot.windowId
    tabs.value = snapshot.tabs.map((tab) => ({ ...tab }))
    activeTabId.value = snapshot.activeTabId
  }

  function createSnapshot(): WorkspaceWindowState {
    const persistableTabs = tabs.value.filter(tab => !isTemporaryFitApRoute(tab.routeFullPath))
    const snapshotTabs = persistableTabs.length
      ? persistableTabs
      : [createTab(safeCanonical(WORKSPACE_DEFAULT_ROUTE))]
    const snapshotActiveTabId = persistableTabs.some(tab => tab.id === activeTabId.value)
      ? activeTabId.value
      : snapshotTabs[0]?.id || ''
    return {
      schemaVersion: WORKSPACE_SCHEMA_VERSION,
      windowId: windowId.value,
      activeTabId: snapshotActiveTabId,
      tabs: snapshotTabs.map((tab) => ({
        ...tab,
        title: sanitizeWorkspaceTitle(tab.title),
      })),
    }
  }

  async function prepareForSiteSwitch(
    targetSiteId: string,
    settingsRouteFullPath: string,
  ): Promise<WorkspaceWindowState> {
    const checkpoint = createSnapshot()
    try {
      if (!await notifyBeforeSiteSwitch(targetSiteId)) throw new SiteSwitchCancelled()

      const dashboardCanonical = safeCanonical(WORKSPACE_DEFAULT_ROUTE)
      const settingsCanonical = safeCanonical(settingsRouteFullPath)
      const dashboard = tabs.value.find((tab) => tab.routeName === dashboardCanonical.routeName)
        || createTab(dashboardCanonical)
      const settings = tabs.value.find((tab) => tab.routeName === settingsCanonical.routeName)
        || createTab(settingsCanonical)
      updateTabRouteIntent(settings, settingsCanonical)
      tabs.value = dashboard.id === settings.id ? [settings] : [dashboard, settings]
      activeTabId.value = settings.id
      sortTabs()
      syncTitle()
      if (router?.currentRoute.value.fullPath !== settings.routeFullPath) {
        await router?.replace(settings.routeFullPath)
      }
      await persistNow()
      return checkpoint
    } catch (cause) {
      restoreSnapshot(checkpoint)
      sortTabs()
      syncTitle()
      const target = activeTab.value?.routeFullPath || WORKSPACE_DEFAULT_ROUTE
      if (router?.currentRoute.value.fullPath !== target) {
        await router?.replace(target).catch(() => undefined)
      }
      throw cause
    }
  }

  async function restoreAfterFailedSiteSwitch(checkpoint: WorkspaceWindowState): Promise<void> {
    restoreSnapshot(checkpoint)
    sortTabs()
    syncTitle()
    const target = activeTab.value?.routeFullPath || WORKSPACE_DEFAULT_ROUTE
    if (router?.currentRoute.value.fullPath !== target) await router?.replace(target)
    await persistNow()
  }

  function synchronizeRoute(routeFullPath: string): void {
    if (!initialized.value || !router) return
    const canonical = safeCanonical(routeFullPath)
    const current = activeTab.value
    if (!current) {
      const tab = createTab(canonical)
      tabs.value.push(tab)
      activeTabId.value = tab.id
      scheduleSave()
      return
    }
    const conflict = tabs.value.find((tab) => (
      tab.id !== current.id && tab.identityKey === canonical.identityKey
    ))
    if (conflict && canonical.policy.identity !== 'multiple') {
      if (!current.pinned) tabs.value = tabs.value.filter((tab) => tab.id !== current.id)
      activeTabId.value = conflict.id
      conflict.routeFullPath = canonical.routeFullPath
      conflict.lastActivatedAt = Date.now()
    } else {
      Object.assign(current, {
        ...(canonical.routeName ? { routeName: canonical.routeName } : {}),
        routeFullPath: canonical.routeFullPath,
        identityKey: canonical.identityKey,
        title: current.routeName === canonical.routeName ? current.title : canonical.title,
        lastActivatedAt: Date.now(),
      })
    }
    syncTitle()
    scheduleSave()
  }

  function safeCanonical(routeFullPath: string): CanonicalWorkspaceRoute {
    if (!router) throw new Error('工作区路由尚未初始化')
    try {
      return canonicalizeWorkspaceRoute(router, routeFullPath)
    } catch {
      return canonicalizeWorkspaceRoute(router, WORKSPACE_DEFAULT_ROUTE)
    }
  }

  function landingRouteForWorkspaceActivation(routeFullPath: string): string {
    try {
      const resolved = router?.resolve(routeFullPath)
      if (resolved?.name !== BASE_DATA_ROUTE_NAME || !resolved.query.tab) return routeFullPath
      const url = new URL(routeFullPath, 'http://netconsole.local')
      url.searchParams.delete('tab')
      return `${url.pathname}${url.search}${url.hash}`
    } catch {
      return routeFullPath
    }
  }

  function routePolicy(routeFullPath: string): CanonicalWorkspaceRoute['policy'] | null {
    if (!router) return null
    try {
      return canonicalizeWorkspaceRoute(router, routeFullPath).policy
    } catch {
      return null
    }
  }

  function createTab(
    canonical: CanonicalWorkspaceRoute,
    duplicate = false,
  ): WorkspaceTab {
    const now = Date.now()
    const id = createId('tab')
    const instanceId = createId('instance')
    return {
      id,
      instanceId,
      ...(canonical.routeName ? { routeName: canonical.routeName } : {}),
      routeFullPath: canonical.routeFullPath,
      title: canonical.title,
      identityKey: duplicate
        ? `${canonical.identityKey}:instance:${instanceId}`
        : canonical.identityKey,
      cacheKey: `${canonical.routeName || 'route'}:${instanceId}`,
      pinned: false,
      openedAt: now,
      lastActivatedAt: now,
    }
  }

  function updateTabRouteIntent(tab: WorkspaceTab, canonical: CanonicalWorkspaceRoute): void {
    const sameRoute = tab.routeName === canonical.routeName
    Object.assign(tab, {
      ...(canonical.routeName ? { routeName: canonical.routeName } : {}),
      routeFullPath: canonical.routeFullPath,
      identityKey: canonical.identityKey,
      title: sameRoute ? tab.title : canonical.title,
      lastActivatedAt: Date.now(),
    })
  }

  function sortTabs(): void {
    tabs.value = tabs.value
      .map((tab, index) => ({ tab, index }))
      .sort((left, right) => (
        Number(right.tab.pinned) - Number(left.tab.pinned)
        || left.index - right.index
      ))
      .map(({ tab }) => tab)
  }

  function syncTitle(): void {
    updateDesktopWorkspaceTitle(activeTab.value?.title || 'NetConsole')
  }

  function handleTitleEvent(event: Event): void {
    const title = (event as CustomEvent<unknown>).detail
    if (typeof title === 'string') updateTabTitle(title)
  }

  function scheduleSave(): void {
    if (!initialized.value) return
    if (saveTimer) clearTimeout(saveTimer)
    saveTimer = setTimeout(() => {
      saveTimer = undefined
      void saveWorkspace(createSnapshot())
    }, SAVE_DEBOUNCE_MS)
  }

  function flushPersistence(): void {
    if (!initialized.value) return
    if (saveTimer) clearTimeout(saveTimer)
    saveTimer = undefined
    void saveWorkspace(createSnapshot())
  }

  async function persistNow(): Promise<void> {
    if (!initialized.value) return
    if (saveTimer) clearTimeout(saveTimer)
    saveTimer = undefined
    await saveWorkspace(createSnapshot())
  }

  return {
    windowId,
    tabs,
    activeTabId,
    initialized,
    activeTab,
    activeCacheKey,
    cachedTabs,
    routeCacheKey,
    initialize,
    dispose,
    openRoute,
    openOrActivateRoute,
    activateTab,
    moveTab,
    closeTab,
    closeOtherTabs,
    closeTabsToRight,
    duplicateTab,
    canDuplicateTab,
    pinTab,
    unpinTab,
    updateActiveTabRoute,
    updateTabTitle,
    setTabReturnTarget,
    popOutTab,
    acceptTabDrop,
    canMoveTab,
    persistNow,
    createWorkspaceWindow,
    restoreSnapshot,
    createSnapshot,
    prepareForSiteSwitch,
    restoreAfterFailedSiteSwitch,
    flushPersistence,
  }
})

function createId(prefix: string): string {
  const random = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
  return `${prefix}-${random}`
}
