import { createApp, nextTick } from 'vue'
import { createPinia } from 'pinia'

import App from './App.vue'
import router from './router'
import { useWorkspaceStore } from './stores/workspace'
import { getHealth } from './api/client'
import { getIntegerCatalogSiteProfile, getIntegerRuntimeReady } from './api/v2IntegerCatalog'
import { refreshSiteContext, setActiveSiteContext, setSiteContextMode } from './stores/siteContext'
import { observeDesktopSiteCommits } from './workspace/site-switch'
import {
  getPlatformAdapter,
  getRuntimeConfig,
  initializePlatformRuntime,
} from './platform/runtime'
import 'element-plus/theme-chalk/dark/css-vars.css'
import 'element-plus/theme-chalk/el-message.css'
import 'element-plus/theme-chalk/el-message-box.css'
import 'element-plus/theme-chalk/el-notification.css'
import './theme/tokens.css'
import './theme/light.css'
import './theme/dark.css'
import './theme/element-plus.css'
import './styles/main.css'
import { applySafeSystemAppearance, initializeSystemAppearance, observeSystemAppearanceChanges } from './settings/appearance'

const startupProfile = import.meta.env.VITE_NETCONSOLE_STARTUP_PROFILE === '1'
const startupStartedAt = performance.now()

function traceStartupStage(
  stage: string,
  phase: 'start' | 'end',
  request?: string,
  startedAt?: number,
): void {
  if (!startupProfile) return
  const elapsedMs = performance.now() - startupStartedAt
  console.info('NETCONSOLE_STARTUP_STAGE', JSON.stringify({
    stage,
    phase,
    elapsed_ms: Number(elapsedMs.toFixed(1)),
    ...(startedAt === undefined ? {} : { duration_ms: Number((performance.now() - startedAt).toFixed(1)) }),
    ...(request ? { request } : {}),
  }))
}

async function measureStartupStage<T>(
  stage: string,
  request: string | undefined,
  action: () => Promise<T>,
): Promise<T> {
  const startedAt = performance.now()
  traceStartupStage(stage, 'start', request)
  try {
    return await action()
  } finally {
    traceStartupStage(stage, 'end', request, startedAt)
  }
}

async function bootstrap(): Promise<void> {
  // The URL can only require a trusted binding, never grant one.
  const startupUrl = new URL(window.location.href)
  const requiresV2Product = startupUrl.searchParams.get('v2_product') === '1'
  const requiresPersistentCatalog = requiresV2Product || startupUrl.searchParams.get('persistent_catalog') === '1'
  if (requiresPersistentCatalog && !window.netconsoleDesktop) {
    const root = document.querySelector('#app')
    if (root) root.textContent = 'V2 只读目录未获得可信运行时，未启动旧版。'
    return
  }

  // Electron 使用安全深色启动页，业务界面挂载前再应用已保存的主题。
  if (!window.netconsoleDesktop) applySafeSystemAppearance()
  try {
    await measureStartupStage('renderer.platform_runtime', 'IPC:getRuntimeConfig', async () => {
      await initializePlatformRuntime()
    })
  } catch (cause) {
    getPlatformAdapter().reportRendererReady(false, 'failed')
    const root = document.querySelector('#app')
    if (root) root.textContent = cause instanceof Error ? cause.message : '桌面运行时初始化失败'
    return
  }
  const persistent = getRuntimeConfig().integerPersistentReadOnly
  if (requiresPersistentCatalog !== Boolean(persistent)) {
    const root = document.querySelector('#app')
    if (root) root.textContent = 'V2 只读目录未获得可信运行时，未启动旧版。'
    return
  }
  if (persistent) {
    try {
      const ready = await getIntegerRuntimeReady()
      if (ready.profile !== 'persistent-readonly' || ready.status !== 'ready'
        || ready.model !== 'netconsole-v2-integer' || ready.schema_version !== 1
        || String(ready.site_id) !== persistent.siteId || ready.launch_id !== persistent.launchId) {
        throw new Error('V2 Catalog scope mismatch')
      }
      if (!requiresV2Product) {
        const { default: Catalog } = await import('./views/devices/V2IntegerDeviceManagementView.vue')
        createApp(Catalog, {
          expectedSiteId: persistent.siteId, expectedLaunchId: persistent.launchId, persistentReadOnly: true,
          productSurface: false,
        }).use(createPinia()).mount('#app')
        return
      }
      let displayName = ''
      try {
        const profile = await getIntegerCatalogSiteProfile(persistent.siteId)
        if (String(profile.site_id) === persistent.siteId && profile.launch_id === ready.launch_id
          && String(profile.site_profile?.site_id) === persistent.siteId) {
          displayName = profile.site_profile.display_name.trim()
        }
      } catch {
        // The integer site ID remains authoritative; the shell can show it when profile text is unavailable.
      }
      setSiteContextMode('v2-product')
      setActiveSiteContext({
        site_id: persistent.siteId,
        display_name: displayName,
        revision: ready.launch_id,
      })
    } catch {
      const root = document.querySelector('#app')
      if (root) root.textContent = 'V2 设备目录当前不可用，未启动旧版。'
      return
    }
  }
  if (persistent && requiresV2Product) {
    applySafeSystemAppearance()
  } else {
    await measureStartupStage('renderer.system_appearance', 'IPC:read persisted appearance', initializeSystemAppearance)
    observeSystemAppearanceChanges()
  }
  if (window.netconsoleDesktop) observeDesktopSiteCommits()
  const pinia = createPinia()
  const application = createApp(App).use(pinia).use(router)
  await measureStartupStage('renderer.router_ready', 'initial route component resolution', () => router.isReady())
  const currentUrl = new URL(window.location.href)
  const surface = currentUrl.searchParams.get('workspace_window') === '1'
    ? 'workspace-window'
    : 'main'
  await measureStartupStage(
    'renderer.workspace_restore',
    'IPC:getWorkspaceWindowState; initial route redirect',
    () => useWorkspaceStore(pinia).initialize(router),
  )
  const mountStartedAt = performance.now()
  const firstViewStartedAt = performance.now()
  traceStartupStage('renderer.first_view', 'start')
  traceStartupStage('renderer.application_mount', 'start')
  application.mount('#app')
  traceStartupStage('renderer.application_mount', 'end', undefined, mountStartedAt)
  await nextTick()
  traceStartupStage('renderer.first_view', 'end', undefined, firstViewStartedAt)
  const runtime = getPlatformAdapter()
  if (runtime.hostType === 'electron') {
    if (persistent && requiresV2Product) {
      runtime.reportRendererReady(true, 'interactive', surface, persistent.siteId)
      return
    }
    runtime.reportRendererReady(true, 'mounted', surface)
    try {
      const health = await measureStartupStage('renderer.health_check', 'GET /api/health', getHealth)
      const rendererSiteId = surface === 'main'
        ? await measureStartupStage(
          'renderer.site_context',
          'GET /api/v1/sites/runtime-context',
          refreshSiteContext,
        )
          .then((context) => context?.siteId)
          .catch(() => undefined)
        : undefined
      runtime.reportRendererReady(health.status === 'ok', 'interactive', surface, rendererSiteId)
    } catch {
      runtime.reportRendererReady(false, 'failed', surface)
    }
  }
}

void bootstrap()
