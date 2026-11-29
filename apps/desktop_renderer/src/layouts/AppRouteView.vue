<template>
  <div class="app-route-viewport" :aria-busy="routeLoading">
    <div v-if="routeLoading" class="route-loading" role="status" :aria-label="t('common.loading', '正在加载')" />
    <div v-if="failedRoute" class="route-load-error" role="alert">
      <span>{{ t('workspace.route_load_failed', '页面加载失败') }}</span>
      <el-button size="small" @click="workspace.openOrActivateRoute(failedRoute)">{{ t('common.retry', '重试') }}</el-button>
    </div>
    <ConsoleWorkspaceView v-if="consoleOpened" :key="consoleGeneration" v-show="isConsoleRoute" :workspace-visible="isConsoleRoute" />
    <RouterView v-slot="{ Component, route: viewRoute }">
      <KeepAlive :include="cachedWorkspaceComponentNames" :max="10">
        <component
          v-if="viewRoute.name !== 'device-console'"
          :is="cachedRouteComponent(Component, routeRenderKey(viewRoute.fullPath, viewRoute.name))"
          :key="routeRenderKey(viewRoute.fullPath, viewRoute.name)"
        />
      </KeepAlive>
    </RouterView>
  </div>
</template>

<script setup lang="ts">
import { cloneVNode, computed, defineAsyncComponent, defineComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import type { Component, VNode } from 'vue'

import { useWorkspaceStore } from '../stores/workspace'
import { CURRENT_SITE_CHANGED_EVENT } from '../workspace/site-switch'
import { failedRoute, routeLoading } from '../router/routeLoading'
import { t } from '../i18n/runtime'

const workspace = useWorkspaceStore()
const ConsoleWorkspaceView = defineAsyncComponent(() => import('../views/console/ConsoleWorkspaceView.vue'))
const route = useRoute()
const isConsoleRoute = computed(() => route.name === 'device-console')
const consoleOpened = ref(isConsoleRoute.value)
const consoleGeneration = ref(0)
function clearOldSiteConsole() { consoleGeneration.value++; consoleOpened.value = isConsoleRoute.value }
onMounted(() => window.addEventListener(CURRENT_SITE_CHANGED_EVENT, clearOldSiteConsole))
onBeforeUnmount(() => window.removeEventListener(CURRENT_SITE_CHANGED_EVENT, clearOldSiteConsole))
watch(isConsoleRoute, value => { if (value) consoleOpened.value = true })
type CachedRouteComponent = {
  sourceType: VNode['type']
  wrapper: Component
}

const cachedRouteComponents = new Map<string, CachedRouteComponent>()
const cachedWorkspaceComponentNames = computed(() => (
  workspace.cachedTabs.map((tab) => cacheComponentName(`${String(tab.routeName)}:${tab.cacheKey}`))
))

function routeRenderKey(fullPath: string, routeName: string | symbol | null | undefined): string {
  return `${String(routeName)}:${workspace.routeCacheKey(fullPath)}`
}

function cacheComponentName(cacheKey: string): string {
  return `WorkspacePage_${cacheKey.replace(/[^A-Za-z0-9_]/g, '_')}`
}

function cachedRouteComponent(component: VNode, cacheKey: string): Component {
  const existing = cachedRouteComponents.get(cacheKey)
  if (existing?.sourceType === component.type) return existing.wrapper
  const cached = defineComponent({
    name: cacheComponentName(cacheKey),
    setup: () => () => cloneVNode(component),
  })
  cachedRouteComponents.set(cacheKey, { sourceType: component.type, wrapper: cached })
  return cached
}

watch(
  () => new Set(workspace.tabs.map((tab) => `${String(tab.routeName)}:${tab.cacheKey}`)),
  (activeKeys) => {
    for (const key of cachedRouteComponents.keys()) {
      if (!activeKeys.has(key)) cachedRouteComponents.delete(key)
    }
  },
)
</script>

<style scoped>
.app-route-viewport { position: relative; }
.route-loading { position: absolute; inset: 0 0 auto; height: 2px; z-index: 2; overflow: hidden; pointer-events: none; }
.route-loading::after { display: block; width: 30%; height: 100%; content: ''; background: var(--nc-primary); animation: route-loading 1.2s ease-in-out infinite; }
.route-load-error { display: flex; align-items: center; gap: 8px; padding: 8px 12px; color: var(--nc-danger); }
@keyframes route-loading { from { transform: translateX(-100%); } to { transform: translateX(340%); } }
@media (prefers-reduced-motion: reduce) { .route-loading::after { animation: none; width: 100%; } }
</style>
