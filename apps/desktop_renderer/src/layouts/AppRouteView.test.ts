// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h, onMounted, onUnmounted } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useWorkspaceStore } from '../stores/workspace'
import { setSiteContextMode } from '../stores/siteContext'

vi.mock('../views/console/ConsoleEntry.vue', () => ({ __esModule: true, default: { template: '<div data-console-page />' } }))
import AppRouteView from './AppRouteView.vue'

beforeEach(() => {
  setActivePinia(createPinia())
  localStorage.clear()
  Reflect.deleteProperty(window, 'netconsoleDesktop')
})

describe('AppRouteView cache boundary', () => {
  it('keeps the V2 console on navigation and unmounts it when its workspace tab closes', async () => {
    const page = defineComponent({ setup: () => () => 'dashboard' })
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/', name: 'dashboard', component: page },
      { path: '/console', name: 'device-console', component: page, meta: { workspace: { cache: true } } },
    ] })
    await router.push('/')
    const workspace = useWorkspaceStore()
    await workspace.initialize(router)
    setSiteContextMode('v2-product')
    const wrapper = mount(AppRouteView, { global: { plugins: [router] } })
    try {
      const terminal = await workspace.openOrActivateRoute('/console')
      await flushPromises()
      expect(wrapper.find('[data-console-page]').exists()).toBe(true)
      await workspace.openOrActivateRoute('/')
      await flushPromises()
      expect(wrapper.find('[data-console-page]').exists()).toBe(true)
      await workspace.closeTab(terminal.id)
      await flushPromises()
      expect(wrapper.find('[data-console-page]').exists()).toBe(false)
    } finally {
      wrapper.unmount()
      setSiteContextMode('legacy')
    }
  })

  it('unmounts ordinary pages and retains only routes with workspace.cache enabled', async () => {
    const ordinary = { mounted: vi.fn(), unmounted: vi.fn() }
    const cached = { mounted: vi.fn(), unmounted: vi.fn() }
    const OrdinaryPage = defineComponent({
      name: 'OrdinaryPage',
      setup() {
        onMounted(ordinary.mounted)
        onUnmounted(ordinary.unmounted)
        return () => 'ordinary'
      },
    })
    const CachedPage = defineComponent({
      name: 'CachedPage',
      setup() {
        onMounted(cached.mounted)
        onUnmounted(cached.unmounted)
        return () => 'cached'
      },
    })
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', name: 'dashboard', component: OrdinaryPage, meta: { title: 'Dashboard' } },
        { path: '/cached', name: 'cached', component: CachedPage, meta: { title: 'Cached', workspace: { cache: true } } },
      ],
    })
    await router.push('/')
    await router.isReady()
    const workspace = useWorkspaceStore()
    await workspace.initialize(router)
    const wrapper = mount(AppRouteView, { global: { plugins: [router] } })
    await flushPromises()

    const cachedTab = await workspace.openOrActivateRoute('/cached')
    await flushPromises()
    expect(ordinary.unmounted).toHaveBeenCalledOnce()
    expect(cached.mounted).toHaveBeenCalledOnce()
    expect(workspace.cachedTabs.map((tab) => tab.id)).toEqual([cachedTab.id])

    await workspace.openOrActivateRoute('/')
    await flushPromises()
    expect(ordinary.mounted).toHaveBeenCalledTimes(2)
    expect(cached.unmounted).not.toHaveBeenCalled()

    await workspace.closeTab(cachedTab.id)
    await flushPromises()
    expect(cached.unmounted).toHaveBeenCalledOnce()
    wrapper.unmount()
  })

  it('does not reuse a stale page wrapper when direct router navigation changes a tab route', async () => {
    const DevicePage = defineComponent({
      name: 'DeviceManagementView',
      setup: () => () => h('section', { 'data-device-page': '' }, '设备管理页面'),
    })
    const MeshPage = defineComponent({
      name: 'MeshAnalysisView',
      setup: () => () => h('section', { 'data-mesh-page': '' }, 'MESH 页面'),
    })
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', name: 'dashboard', component: DevicePage, meta: { title: 'Dashboard' } },
        { path: '/network/devices', name: 'device-management', component: DevicePage, meta: { title: '设备管理' } },
        { path: '/rail-transit/mesh-analysis', name: 'mesh-analysis', component: MeshPage, meta: {
          title: 'MR 原始 MESH 日志分析',
          workspace: { cache: true },
        } },
      ],
    })
    await router.push('/network/devices')
    await router.isReady()
    const workspace = useWorkspaceStore()
    await workspace.initialize(router)
    const wrapper = mount(AppRouteView, { global: { plugins: [router] } })
    await flushPromises()

    expect(wrapper.get('[data-device-page]').text()).toBe('设备管理页面')
    const deviceCacheKey = workspace.activeTab?.cacheKey

    await router.push('/rail-transit/mesh-analysis')
    await flushPromises()

    expect(router.currentRoute.value.name).toBe('mesh-analysis')
    expect(workspace.activeTab?.routeName).toBe('mesh-analysis')
    expect(workspace.activeTab?.cacheKey).toBe(deviceCacheKey)
    expect(wrapper.find('[data-device-page]').exists()).toBe(false)
    expect(wrapper.get('[data-mesh-page]').text()).toBe('MESH 页面')
    wrapper.unmount()
  })

  it('switches between cached business pages when direct navigation retains the tab cache key', async () => {
    const Ground = defineComponent({ name: 'Ground', setup: () => () => h('section', { 'data-ground': '' }, 'Ground') })
    const Online = defineComponent({ name: 'Online', setup: () => () => h('section', { 'data-online': '' }, 'Online MR') })
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/', name: 'dashboard', component: Ground },
      { path: '/ground', name: 'ground', component: Ground, meta: { workspace: { cache: true } } },
      { path: '/online', name: 'online', component: Online, meta: { workspace: { cache: true } } },
    ] })
    await router.push('/ground')
    await router.isReady()
    const workspace = useWorkspaceStore()
    await workspace.initialize(router)
    const wrapper = mount(AppRouteView, { global: { plugins: [router] } })
    await flushPromises()
    const key = workspace.activeTab?.cacheKey
    await router.push('/online')
    await flushPromises()
    expect(workspace.activeTab?.cacheKey).toBe(key)
    expect(wrapper.find('[data-ground]').exists()).toBe(false)
    expect(wrapper.get('[data-online]').text()).toBe('Online MR')
    await router.push('/ground')
    await flushPromises()
    expect(wrapper.find('[data-online]').exists()).toBe(false)
    expect(wrapper.get('[data-ground]').text()).toBe('Ground')
    wrapper.unmount()
  })
})
