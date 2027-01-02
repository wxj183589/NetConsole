// @vitest-environment happy-dom

import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getHealth: vi.fn(),
  getRendererBuildMeta: vi.fn(),
  getIntegerRuntimeReady: vi.fn(),
  getRuntimeConfig: vi.fn(),
  getAppInfo: vi.fn(),
  onPlatformRuntimeStatusChanged: vi.fn(),
  refreshSiteContext: vi.fn(),
  clearSiteContext: vi.fn(),
  loadRendererFeatures: vi.fn(),
  setWorkspaceWindowTitleContext: vi.fn(),
  startExportSaveCoordinator: vi.fn(),
  stopExportSaveCoordinator: vi.fn(),
  openOrActivateRoute: vi.fn(),
  runtimeListener: undefined as undefined | ((status: { state: 'starting' | 'ready' | 'stopped' | 'failed' }) => void),
}))

vi.mock('../api/client', () => ({
  getHealth: mocks.getHealth,
  getRendererBuildMeta: mocks.getRendererBuildMeta,
}))
vi.mock('../api/v2IntegerCatalog', () => ({ getIntegerRuntimeReady: mocks.getIntegerRuntimeReady }))
vi.mock('../features', () => ({
  isFeatureVisible: () => true,
  loadRendererFeatures: mocks.loadRendererFeatures,
}))
vi.mock('../platform/buildIdentity', () => ({ visibleVersionIdentity: () => '1.6.0-dev.0' }))
vi.mock('../platform/runtime', () => ({
  getPlatformAdapter: () => ({
    getAppInfo: mocks.getAppInfo,
    onTraySiteSwitchRequested: () => () => undefined,
  }),
  getRuntimeConfig: mocks.getRuntimeConfig,
  onPlatformRuntimeStatusChanged: (listener: (status: { state: 'starting' | 'ready' | 'stopped' | 'failed' }) => void) => {
    mocks.runtimeListener = listener
    return () => undefined
  },
}))
vi.mock('../stores/siteContext', () => ({
  clearSiteContext: mocks.clearSiteContext,
  refreshSiteContext: mocks.refreshSiteContext,
}))
vi.mock('../workspace/runtime', () => ({ setWorkspaceWindowTitleContext: mocks.setWorkspaceWindowTitleContext }))
vi.mock('../composables/useUserSelectedExport', () => ({
  startExportSaveCoordinator: mocks.startExportSaveCoordinator,
  stopExportSaveCoordinator: mocks.stopExportSaveCoordinator,
}))
vi.mock('../stores/workspace', () => ({
  useWorkspaceStore: () => ({ openOrActivateRoute: mocks.openOrActivateRoute }),
}))
vi.mock('vue-router', async () => {
  const actual = await vi.importActual<typeof import('vue-router')>('vue-router')
  return { ...actual, useRoute: () => ({ meta: {} }) }
})

import AppLayout from './AppLayout.vue'
import { flattenNavigation, type NavigationItem } from '../navigation/registry'

const statusBar = defineComponent({
  props: { backendOnline: Boolean },
  setup(props, { slots }) {
    return () => h('div', [h('output', { 'data-testid': 'backend-state' }, props.backendOnline ? 'online' : 'offline'), slots.version?.()])
  },
})
const Empty = defineComponent({ template: '<div />' })
const NativeNavigation = defineComponent({
  props: { entries: { type: Array as () => NavigationItem[], required: true } },
  setup(props) {
    return () => h('nav', flattenNavigation(props.entries).map(entry =>
      h('span', { 'data-navigation': entry.navigation_id }, entry.title)))
  },
})

const scope = { siteId: '41', launchId: 'a'.repeat(32) }
function mounted() {
  return mount(AppLayout, {
    global: {
      stubs: {
        CurrentSiteIndicator: Empty,
        DesktopRuntimeStatus: Empty,
        GlobalNavigationRail: NativeNavigation,
        GlobalTaskStatusBar: statusBar,
        ModuleSidebar: Empty,
        WorkspaceTabBar: Empty,
        AppRouteView: Empty,
      },
    },
  })
}

describe('AppLayout V2 product health integration', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.runtimeListener = undefined
    mocks.getRuntimeConfig.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: scope })
    mocks.getIntegerRuntimeReady.mockResolvedValue({
      profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1,
      status: 'ready', site_id: scope.siteId, launch_id: scope.launchId,
    })
    mocks.refreshSiteContext.mockResolvedValue({ siteId: '41', displayName: 'V2 局点', revision: scope.launchId })
    mocks.getAppInfo.mockResolvedValue({ version: '1.6.0-dev.0' })
    mocks.loadRendererFeatures.mockResolvedValue(undefined)
  })

  it('mounts the mature shell from native readiness and makes no legacy health/feature calls', async () => {
    const wrapper = mounted()
    await flushPromises()

    expect(mocks.getIntegerRuntimeReady).toHaveBeenCalledOnce()
    expect(mocks.getIntegerRuntimeReady).toHaveBeenCalledWith(expect.any(AbortSignal))
    expect(mocks.refreshSiteContext).toHaveBeenCalledOnce()
    expect(mocks.getHealth).not.toHaveBeenCalled()
    expect(mocks.loadRendererFeatures).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="backend-state"]').text()).toBe('online')
    expect(wrapper.get('[data-navigation="device-console"]').text()).toBe('控制台')
    expect(wrapper.get('[data-navigation="files.config-collection"]').text()).toBe('配置采集中心')
    expect(wrapper.get('[data-navigation="logs"]').text()).toBe('运行日志与关于')
    await wrapper.get('.status-version').trigger('click')
    expect(mocks.openOrActivateRoute).toHaveBeenCalledWith('/logs?tab=about')
    expect(wrapper.get('[data-navigation="rail.online-mr-analysis"]').text()).toBe('车载 MR 归档回放')
    expect(wrapper.get('[data-navigation="rail.online-mr"]').text()).toBe('车载 MR 实时采集')
    // The formal file manager is already limited by the product route guard to native SFTP.
    expect(wrapper.get('[data-navigation="files.manager"]').text()).toBe('文件管理')
    expect(wrapper.get('[data-navigation="rail.mesh-analysis"]').text()).toBe('MR 原始 MESH 日志预览')
    for (const id of ['tasks.backup']) {
      expect(wrapper.find(`[data-navigation="${id}"]`).exists()).toBe(false)
    }
    wrapper.unmount()
  })

  it('keeps V2 offline when native readiness does not match the trusted scope', async () => {
    mocks.getIntegerRuntimeReady.mockResolvedValue({
      profile: 'persistent-readonly', model: 'wrong-model', schema_version: 1,
      status: 'ready', site_id: scope.siteId, launch_id: scope.launchId,
    })
    const wrapper = mounted()
    await flushPromises()

    expect(wrapper.get('[data-testid="backend-state"]').text()).toBe('offline')
    expect(mocks.refreshSiteContext).not.toHaveBeenCalled()
    expect(mocks.getHealth).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keeps a stale success from reviving the shell after a newer readiness failure', async () => {
    let resolveFirstContext: ((value: { siteId: string; displayName: string; revision: string }) => void) | undefined
    mocks.refreshSiteContext
      .mockImplementationOnce(() => new Promise(resolve => { resolveFirstContext = resolve }))
      .mockRejectedValueOnce(new Error('offline'))
    const wrapper = mounted()
    await Promise.resolve()

    mocks.runtimeListener?.({ state: 'ready' })
    await flushPromises()
    expect(wrapper.get('[data-testid="backend-state"]').text()).toBe('offline')

    resolveFirstContext?.({ siteId: '41', displayName: 'V2 局点', revision: scope.launchId })
    await flushPromises()
    expect(wrapper.get('[data-testid="backend-state"]').text()).toBe('offline')
    expect(mocks.getHealth).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
