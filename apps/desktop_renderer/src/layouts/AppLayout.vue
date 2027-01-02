<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Menu as MenuIcon } from '@element-plus/icons-vue'
import GlobalNavigationRail from './GlobalNavigationRail.vue'
import ModuleSidebar from './ModuleSidebar.vue'
import GlobalTaskStatusBar from './GlobalTaskStatusBar.vue'
import { ElMessage } from 'element-plus'

import { getHealth, getRendererBuildMeta } from '../api/client'
import { getIntegerRuntimeReady } from '../api/v2IntegerCatalog'
import { isFeatureVisible, loadRendererFeatures } from '../features'
import {
  findNavigation,
  visibleNavigation,
  visibleV2ProductNavigation,
  type NavigationItem,
} from '../navigation/registry'
import DesktopRuntimeStatus from '../components/DesktopRuntimeStatus.vue'
import CurrentSiteIndicator from '../components/CurrentSiteIndicator.vue'
import WorkspaceTabBar from '../components/workspace/WorkspaceTabBar.vue'
import { t } from '../i18n/runtime'
import { visibleVersionIdentity } from '../platform/buildIdentity'
import { clearSiteContext, refreshSiteContext } from '../stores/siteContext'
import {
  getPlatformAdapter,
  getRuntimeConfig,
  onPlatformRuntimeStatusChanged,
} from '../platform/runtime'
import { setWorkspaceWindowTitleContext } from '../workspace/runtime'
import {
  startExportSaveCoordinator,
  stopExportSaveCoordinator,
} from '../composables/useUserSelectedExport'
import { useWorkspaceStore } from '../stores/workspace'
import AppRouteView from './AppRouteView.vue'

const BUILD_MISMATCH_MESSAGE = '当前 Desktop Renderer 资源与后端版本不一致，请重新构建桌面界面资源。'

const route = useRoute()
const workspace = useWorkspaceStore()
const initialRuntime = getRuntimeConfig()
const v2Product = initialRuntime.hostType === 'electron' && Boolean(initialRuntime.integerPersistentReadOnly)
const version = ref('')
const overlay = (navigator as Navigator & { windowControlsOverlay?: EventTarget & { visible: boolean } }).windowControlsOverlay
const showNativeOverlay = ref(Boolean(overlay?.visible))
const backendBuildId = ref('')
const frontendBuildId = ref('')
const frontendMetaLoaded = ref(false)
const backendOnline = ref(false)
const dataRoot = ref('')
const unattendedStatus = ref('')
const dataEnvironmentLabel = ref('')
const serverBuildWarningPresent = ref(Boolean(document.querySelector('[data-netconsole-build-warning]')))
const railVisible = ref(true)
const openedModuleId = ref('')
let moduleTrigger: HTMLElement | undefined
let removeTraySiteSwitchListener: (() => void) | undefined
let removeRuntimeStatusListener: (() => void) | undefined
let backendHealthGeneration = 0
let backendHealthController: AbortController | undefined

const navigationItems = computed(() => v2Product ? visibleV2ProductNavigation() : visibleNavigation(isFeatureVisible))
const activeNavigation = computed(() => findNavigation(String(route.meta.navigationId || 'dashboard')))
const activeMenu = computed(() => activeNavigation.value?.route_path || '/')
const activeModule = computed(() => navigationItems.value.find(entry =>
  entry.navigation_id === (activeNavigation.value?.parent_id || activeNavigation.value?.navigation_id),
))
const openedModule = computed(() => navigationItems.value.find(entry => entry.navigation_id === openedModuleId.value))
const frontendMismatch = computed(() => (
  !v2Product
  && !import.meta.env.DEV
  && backendOnline.value
  && !serverBuildWarningPresent.value
  && (!frontendMetaLoaded.value || !frontendBuildId.value || frontendBuildId.value !== backendBuildId.value)
))

function closeModuleMenu(restoreFocus = true): void {
  if (!openedModuleId.value) return
  openedModuleId.value = ''
  if (restoreFocus) moduleTrigger?.focus()
  moduleTrigger = undefined
}

async function selectModule(entry: NavigationItem, event: MouseEvent): Promise<void> {
  if (openedModuleId.value === entry.navigation_id) {
    closeModuleMenu()
    return
  }
  openedModuleId.value = entry.navigation_id
  moduleTrigger = event.currentTarget as HTMLElement
  if (event.detail === 0) {
    await nextTick()
    document.querySelector<HTMLElement>('#module-navigation .el-menu-item:not(.is-disabled)')?.focus()
  }
}

function toggleRail(): void {
  closeModuleMenu(false)
  railVisible.value = !railVisible.value
}

function dismissModuleMenu(event: KeyboardEvent): void {
  if (event.key !== 'Escape' || !openedModuleId.value || event.defaultPrevented) return
  event.preventDefault()
  closeModuleMenu()
}

async function selectNavigation(path: string): Promise<void> {
  closeModuleMenu()
  await workspace.openOrActivateRoute(path)
}

async function openChangelog(): Promise<void> {
  await workspace.openOrActivateRoute(v2Product ? '/logs?tab=about' : '/logs?tab=changelog')
}

function updateViewport(): void {
  showNativeOverlay.value = Boolean(overlay?.visible)
}

async function refreshBackendHealth(): Promise<void> {
  const generation = ++backendHealthGeneration
  backendHealthController?.abort()
  const controller = backendHealthController = new AbortController()
  if (v2Product) {
    try {
      const runtime = getRuntimeConfig()
      const scope = runtime.hostType === 'electron' ? runtime.integerPersistentReadOnly : undefined
      if (!scope) throw new Error('V2 运行时绑定范围未加载')
      const ready = await getIntegerRuntimeReady(controller.signal)
      if (
        ready.profile !== 'persistent-readonly'
        || ready.model !== 'netconsole-v2-integer'
        || ready.schema_version !== 1
        || ready.status !== 'ready'
        || String(ready.site_id) !== scope.siteId
        || ready.launch_id !== scope.launchId
      ) throw new Error('V2 运行时就绪范围不匹配')
      await refreshSiteContext()
      if (generation !== backendHealthGeneration || controller.signal.aborted) return
      backendOnline.value = true
      dataRoot.value = ''
      dataEnvironmentLabel.value = 'V2'
      unattendedStatus.value = '已确认'
      setWorkspaceWindowTitleContext('', 'V2')
      if (!version.value) {
        try { version.value = (await getPlatformAdapter().getAppInfo()).version } catch { /* keep the shell usable */ }
      }
    } catch {
      if (generation !== backendHealthGeneration || controller.signal.aborted) return
      backendOnline.value = false
      dataRoot.value = ''
      dataEnvironmentLabel.value = 'V2 · 未连接'
      unattendedStatus.value = '不可用'
      setWorkspaceWindowTitleContext('', dataEnvironmentLabel.value)
    } finally {
      if (backendHealthController === controller) backendHealthController = undefined
    }
    return
  }
  try {
    const health = await getHealth()
    if (generation !== backendHealthGeneration) return
    if (import.meta.env.DEV) {
      version.value = visibleVersionIdentity(health.version, health.build_id)
    }
    backendBuildId.value = health.build_id
    backendOnline.value = health.status === 'ok'
    unattendedStatus.value = health.unattended_status || ''
    dataRoot.value = String(health.data_root || '')
    dataEnvironmentLabel.value = String(health.data_environment_label || '')
    setWorkspaceWindowTitleContext(dataRoot.value, dataEnvironmentLabel.value)
  } catch {
    if (generation === backendHealthGeneration) backendOnline.value = false
  } finally {
    if (backendHealthController === controller) backendHealthController = undefined
  }
}

async function handleTraySiteSwitchRequested(siteId: string): Promise<void> {
  const query = new URLSearchParams({
    section: 'site-storage',
    site_focus: `tray-site-switch-${Date.now()}`,
    tray_site_switch: siteId,
  })
  try {
    await workspace.openOrActivateRoute(`/storage-management?${query}`)
  } catch {
    getPlatformAdapter().reportSiteSwitchState(false)
    ElMessage.error('无法打开局点切换页面')
  }
}

onMounted(async () => {
  window.addEventListener('resize', updateViewport)
  window.addEventListener('keydown', dismissModuleMenu)
  overlay?.addEventListener('geometrychange', updateViewport)
  startExportSaveCoordinator()
  removeRuntimeStatusListener = onPlatformRuntimeStatusChanged((status) => {
    if (status.state === 'ready') {
      void refreshBackendHealth()
      return
    }
    backendHealthGeneration += 1
    backendHealthController?.abort()
    backendOnline.value = false
    dataEnvironmentLabel.value = status.state === 'failed' ? 'V2 · 未连接' : 'V2 · 连接中'
    unattendedStatus.value = status.state === 'failed' ? '不可用' : '连接中'
    if (v2Product) clearSiteContext(status.state === 'failed' ? 'error' : 'loading')
  })
  if (!v2Product) {
    removeTraySiteSwitchListener = getPlatformAdapter().onTraySiteSwitchRequested((siteId) => {
      void handleTraySiteSwitchRequested(siteId)
    })
    try {
      await loadRendererFeatures()
    } catch {
      // Feature 快照不可用时保持 fail-closed，仅保留无 Feature Gate 的 Dashboard。
    }
  }
  await refreshBackendHealth()
  if (!v2Product && !import.meta.env.DEV) {
    try {
      const metadata = await getRendererBuildMeta()
      frontendBuildId.value = metadata.build_id
      version.value = visibleVersionIdentity(metadata.app_version, metadata.build_id)
      frontendMetaLoaded.value = true
    } catch {
      frontendMetaLoaded.value = false
    }
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', updateViewport)
  window.removeEventListener('keydown', dismissModuleMenu)
  overlay?.removeEventListener('geometrychange', updateViewport)
  stopExportSaveCoordinator()
  removeTraySiteSwitchListener?.()
  removeRuntimeStatusListener?.()
  backendHealthController?.abort()
})
</script>


<template>
  <div class="app-shell">
    <header class="workspace-title-bar" :class="{ 'native-overlay': showNativeOverlay }">
      <div class="shell-navigation">
        <el-button text :icon="MenuIcon"
          :aria-label="railVisible ? t('shell.hide_rail', '隐藏全局导航') : t('shell.show_rail', '显示全局导航')"
          :aria-pressed="!railVisible" @click="toggleRail" />
      </div>
      <WorkspaceTabBar :v2-product="v2Product" />
      <div class="title-bar-drag-space" aria-hidden="true" />
    </header>
    <div class="shell-body">
      <GlobalNavigationRail v-if="railVisible" :entries="navigationItems" :active="activeModule?.navigation_id"
        :expanded="openedModuleId" @select="selectModule" @hide="toggleRail" />
      <button v-if="openedModule" class="module-menu-dismiss" type="button" tabindex="-1"
        aria-label="关闭模块导航" @click="closeModuleMenu()" />
      <ModuleSidebar v-if="openedModule" id="module-navigation" :module="openedModule" :v2-product="v2Product"
        :active="activeMenu" @select="selectNavigation" @hide="closeModuleMenu()" />
      <main class="app-main">
        <el-alert v-if="frontendMismatch" class="frontend-build-warning" :title="t('shell.build_mismatch', BUILD_MISMATCH_MESSAGE)" type="warning" show-icon :closable="false" />
        <AppRouteView />
      </main>
    </div>
    <GlobalTaskStatusBar :backend-online="backendOnline" :data-root="dataRoot" :unattended-status="unattendedStatus" :v2-product="v2Product">
      <template #site><CurrentSiteIndicator /></template>
      <template #version>
        <button class="status-version" type="button" :title="v2Product ? '关于当前运行版本' : t('shell.changelog', '打开更新日志')" @click="openChangelog">v{{ version || '--' }}</button>
      </template>
      <DesktopRuntimeStatus />
    </GlobalTaskStatusBar>
  </div>
</template>

<style scoped>
.app-shell { --nc-workspace-rail-width: var(--nc-shell-sidebar-collapsed-width); height: 100dvh; display: flex; flex-direction: column; overflow: hidden; background: var(--nc-bg-app); color: var(--nc-text-primary); }
.shell-body { display: flex; flex: 1; min-width: 0; min-height: 0; position: relative; }
.module-menu-dismiss { position: absolute; inset: 0 0 0 var(--nc-workspace-rail-width); z-index: 19; border: 0; background: transparent; }
.shell-body > .module-sidebar { position: absolute; inset-block-start: 8px; inset-inline-start: calc(var(--nc-workspace-rail-width) + 4px); z-index: 20; width: min(216px, calc(100% - var(--nc-workspace-rail-width) - 12px)); max-height: calc(100% - 16px); border: 1px solid var(--nc-border-light); border-radius: var(--nc-radius-base); box-shadow: var(--el-box-shadow-light); }
.workspace-title-bar { display: flex; flex: 0 0 44px; align-items: stretch; background: var(--nc-bg-header); border-bottom: 1px solid var(--nc-border-light); }
.workspace-title-bar.native-overlay {
  height: env(titlebar-area-height, 44px);
  flex-basis: env(titlebar-area-height, 44px);
  padding-inline-start: env(titlebar-area-x, 0px);
  padding-inline-end: calc(100% - env(titlebar-area-width, 100%) - env(titlebar-area-x, 0px));
  -webkit-app-region: drag;
}
.shell-navigation { display: flex; align-items: center; flex: none; padding-inline: 4px; -webkit-app-region: no-drag; }
.workspace-title-bar :deep(.workspace-tab-bar) { flex: 0 1 auto; width: max-content; height: 100%; border-bottom: 0; -webkit-app-region: no-drag; }
.workspace-title-bar :deep(.workspace-tab-scroll) { flex: 0 1 auto; align-items: center; gap: 4px; }
.workspace-title-bar :deep(.workspace-tab) { height: 32px; width: min(168px, 24vw); border: 0; border-radius: var(--nc-radius-base); }
.workspace-title-bar :deep(.workspace-tab__close) { margin-inline-start: auto; }
.title-bar-drag-space { flex: 1 0 42px; }
.native-overlay .title-bar-drag-space { -webkit-app-region: drag; user-select: none; }
.status-version { border: 0; padding: 0; background: transparent; color: var(--nc-text-secondary); font: inherit; cursor: pointer; }
.app-main { display: flex; flex-direction: column; width: 100%; flex: 1; min-height: 0; min-width: 0; overflow: auto; padding: var(--nc-content-padding); }
.frontend-build-warning { flex: 0 0 auto; margin-bottom: 8px; }
</style>
