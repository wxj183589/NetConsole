<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { Menu as MenuIcon } from '@element-plus/icons-vue'
import GlobalNavigationRail from './GlobalNavigationRail.vue'
import ModuleSidebar from './ModuleSidebar.vue'
import GlobalTaskStatusBar from './GlobalTaskStatusBar.vue'
import { ElMessage } from 'element-plus'

import { getHealth, getRendererBuildMeta } from '../api/client'
import { isFeatureEnabled, isFeatureVisible, loadRendererFeatures } from '../features'
import {
  findNavigation,
  visibleNavigation,
  type NavigationItem,
} from '../navigation/registry'
import DesktopRuntimeStatus from '../components/DesktopRuntimeStatus.vue'
import CurrentSiteIndicator from '../components/CurrentSiteIndicator.vue'
import WorkspaceTabBar from '../components/workspace/WorkspaceTabBar.vue'
import { navigationTitle, t } from '../i18n/runtime'
import { visibleVersionIdentity } from '../platform/buildIdentity'
import {
  getPlatformAdapter,
  onPlatformRuntimeStatusChanged,
} from '../platform/runtime'
import { setWorkspaceWindowTitleContext } from '../workspace/runtime'
import {
  startExportSaveCoordinator,
  stopExportSaveCoordinator,
} from '../composables/useUserSelectedExport'
import { useWorkspaceStore } from '../stores/workspace'
import AppRouteView from './AppRouteView.vue'

const COLLAPSED_KEY = 'netconsole.desktop.sidebar.collapsed'
const BUILD_MISMATCH_MESSAGE = '当前 Desktop Renderer 资源与后端版本不一致，请重新构建桌面界面资源。'

const route = useRoute()
const workspace = useWorkspaceStore()
const version = ref('')
const backendBuildId = ref('')
const frontendBuildId = ref('')
const frontendMetaLoaded = ref(false)
const backendOnline = ref(false)
const dataRoot = ref('')
const unattendedStatus = ref('')
const dataEnvironmentLabel = ref('')
const serverBuildWarningPresent = ref(Boolean(document.querySelector('[data-netconsole-build-warning]')))
const viewportWidth = ref(window.innerWidth)
const savedCollapse = sessionStorage.getItem(COLLAPSED_KEY)
const manualCollapsed = ref(savedCollapse === null ? null : savedCollapse === '1')
const deviceListRoute = computed(() => route.name === 'device-management')
const deviceSidebarOverride = ref<boolean | null>(null)
const drawerOpen = ref(false)
const railVisible = ref(true)
const moduleHidden = ref(false)
const favorites = ref(readPaths('favorites'))
const recent = ref(readPaths('recent'))
let removeTraySiteSwitchListener: (() => void) | undefined
let removeRuntimeStatusListener: (() => void) | undefined
let backendHealthGeneration = 0

const mobile = computed(() => viewportWidth.value < 850)
const sidebarCollapsed = computed(() => !mobile.value && (
  deviceListRoute.value
    ? deviceSidebarOverride.value ?? (viewportWidth.value < 2200)
    : manualCollapsed.value ?? (viewportWidth.value < 1100)
))
const navigationItems = computed(() => visibleNavigation(isFeatureVisible))
const activeNavigation = computed(() => findNavigation(String(route.meta.navigationId || 'dashboard')))
const activeMenu = computed(() => activeNavigation.value?.route_path || '/')
const activeModule = computed(() => navigationItems.value.find(entry =>
  entry.navigation_id === (activeNavigation.value?.parent_id || activeNavigation.value?.navigation_id),
))
const frontendMismatch = computed(() => (
  !import.meta.env.DEV
  && backendOnline.value
  && !serverBuildWarningPresent.value
  && (!frontendMetaLoaded.value || !frontendBuildId.value || frontendBuildId.value !== backendBuildId.value)
))

function readPaths(key: string): string[] {
  try {
    const value: unknown = JSON.parse(sessionStorage.getItem('netconsole.workspace.' + key) || '[]')
    return Array.isArray(value) ? value.filter(path => typeof path === 'string') : []
  } catch { return [] }
}

function toggleFavorite(path: string): void {
  favorites.value = favorites.value.includes(path) ? favorites.value.filter(value => value !== path) : [...favorites.value, path]
  sessionStorage.setItem('netconsole.workspace.favorites', JSON.stringify(favorites.value))
}

function selectModule(entry: NavigationItem): void {
  if (moduleHidden.value) moduleHidden.value = false
  if (mobile.value) drawerOpen.value = true
  if (entry.navigation_id === activeModule.value?.navigation_id) return
  const candidates = (entry.children.length ? entry.children : [entry])
    .filter(child => child.route_path && (!child.feature_id || isFeatureEnabled(child.feature_id)))
  const target = recent.value.find(path => candidates.some(child => child.route_path === path)) || candidates[0]?.route_path
  if (target) void selectNavigation(target)
}

function toggleSidebar(): void {
  if (mobile.value) {
    drawerOpen.value = !drawerOpen.value
    return
  }
  if (deviceListRoute.value) {
    deviceSidebarOverride.value = !sidebarCollapsed.value
    return
  }
  manualCollapsed.value = !sidebarCollapsed.value
  sessionStorage.setItem(COLLAPSED_KEY, manualCollapsed.value ? '1' : '0')
}

async function selectNavigation(path: string): Promise<void> {
  await workspace.openOrActivateRoute(path)
  if (mobile.value) drawerOpen.value = false
}

async function openChangelog(): Promise<void> {
  await workspace.openOrActivateRoute('/logs?tab=changelog')
}

function updateViewport(): void {
  viewportWidth.value = window.innerWidth
  if (!mobile.value) drawerOpen.value = false
}

async function refreshBackendHealth(): Promise<void> {
  const generation = ++backendHealthGeneration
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
  }
}

async function handleTraySiteSwitchRequested(siteId: string): Promise<void> {
  const query = new URLSearchParams({
    section: 'site-storage',
    site_focus: `tray-site-switch-${Date.now()}`,
    tray_site_switch: siteId,
  })
  try {
    await workspace.openOrActivateRoute(`/settings?${query}`)
  } catch {
    getPlatformAdapter().reportSiteSwitchState(false)
    ElMessage.error('无法打开局点切换页面')
  }
}

watch(
  () => route.meta.navigationId,
  () => {
    const path = activeNavigation.value?.route_path
    if (!path) return
    recent.value = [path, ...recent.value.filter(value => value !== path)].slice(0, 30)
    sessionStorage.setItem('netconsole.workspace.recent', JSON.stringify(recent.value))
  },
  { immediate: true },
)

onMounted(async () => {
  window.addEventListener('resize', updateViewport)
  startExportSaveCoordinator()
  removeRuntimeStatusListener = onPlatformRuntimeStatusChanged((status) => {
    if (status.state === 'ready') {
      void refreshBackendHealth()
      return
    }
    backendHealthGeneration += 1
    backendOnline.value = false
  })
  removeTraySiteSwitchListener = getPlatformAdapter().onTraySiteSwitchRequested((siteId) => {
    void handleTraySiteSwitchRequested(siteId)
  })
  try {
    await loadRendererFeatures()
  } catch {
    // Feature 快照不可用时保持 fail-closed，仅保留无 Feature Gate 的 Dashboard。
  }
  await refreshBackendHealth()
  if (!import.meta.env.DEV) {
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
  stopExportSaveCoordinator()
  removeTraySiteSwitchListener?.()
  removeRuntimeStatusListener?.()
})
</script>


<template>
  <div class="app-shell">
    <GlobalNavigationRail v-if="railVisible" :entries="navigationItems" :active="activeModule?.navigation_id" @select="selectModule" @hide="railVisible = false" />
    <div class="app-workspace">
      <header class="app-header">
        <div class="header-leading">
          <el-button v-if="!railVisible" text :icon="MenuIcon" :aria-label="t('shell.show_rail', '显示全局导航')" @click="railVisible = true" />
          <el-button v-if="mobile || moduleHidden" text :icon="MenuIcon" :aria-label="t('shell.toggle_navigation', '切换导航')" @click="mobile ? toggleSidebar() : moduleHidden = false" />
          <div class="header-title">{{ route.name === 'dashboard' ? navigationTitle('dashboard','运维工作台') : workspace.activeTab?.title || route.meta.title }}</div>
        </div>
        <div class="current-site-slot"><CurrentSiteIndicator /></div>
        <div class="header-status">
          <el-button text :title="t('shell.changelog', '打开更新日志')" @click="openChangelog">v{{ version || '--' }}</el-button>
        </div>
      </header>
      <WorkspaceTabBar />
      <div class="workspace-body">
        <button v-if="mobile && drawerOpen" class="sidebar-overlay" type="button" :aria-label="t('shell.hide_module', '隐藏模块导航')" @click="drawerOpen = false" />
        <ModuleSidebar v-if="activeModule && !moduleHidden && (!mobile || drawerOpen)" :module="activeModule" :active="activeMenu" :compact="sidebarCollapsed"
          :favorites="favorites" :recent="recent" @select="selectNavigation" @favorite="toggleFavorite" @compact="toggleSidebar" @hide="mobile ? drawerOpen = false : moduleHidden = true" />
        <main class="app-main">
          <el-alert v-if="frontendMismatch" class="frontend-build-warning" :title="t('shell.build_mismatch', BUILD_MISMATCH_MESSAGE)" type="warning" show-icon :closable="false" />
          <AppRouteView />
        </main>
      </div>
      <GlobalTaskStatusBar :backend-online="backendOnline" :data-root="dataRoot" :unattended-status="unattendedStatus">
        <DesktopRuntimeStatus />
      </GlobalTaskStatusBar>
    </div>
  </div>
</template>

<style scoped>
.app-shell { --nc-workspace-rail-width: var(--nc-shell-sidebar-collapsed-width); --nc-workspace-module-width: 232px; height: 100dvh; display: flex; overflow: hidden; background: var(--nc-bg-app); color: var(--nc-text-primary); }
.app-workspace { min-width: 0; min-height: 0; flex: 1; display: flex; flex-direction: column; }
.app-header { min-height: var(--nc-shell-header-height); display: flex; flex: none; gap: 12px; align-items: center; padding: 0 12px; background: var(--nc-bg-header); border-bottom: 1px solid var(--nc-border-light); }
.header-leading { display: flex; align-items: center; gap: 4px; min-width: 0; }
.header-title { font-weight: 600; overflow-wrap: anywhere; }
.current-site-slot { margin-inline-start: auto; min-width: 0; }
.header-status { display: flex; flex: 0 0 auto; align-items: center; }
.workspace-body { flex: 1; min-height: 0; min-width: 0; display: flex; position: relative; }
.app-main { display: flex; flex-direction: column; width: 100%; flex: 1; min-height: 0; min-width: 0; overflow: auto; padding: var(--nc-content-padding); }
.frontend-build-warning { flex: 0 0 auto; margin-bottom: 8px; }
.sidebar-overlay { position: absolute; inset: 0; background: var(--nc-overlay); border: 0; z-index: 5; }
@media (max-width: 849px) {
  .workspace-body > .module-sidebar { position: absolute; inset-block: 0; inset-inline-start: 0; z-index: 6; }
}
</style>
