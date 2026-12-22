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
vi.mock('../navigation/registry', () => ({
  findNavigation: () => undefined,
  visibleNavigation: () => [],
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

const statusBar = defineComponent({
  props: { backendOnline: Boolean },
  setup(props) {
    return () => h('output', { 'data-testid': 'backend-state' }, props.backendOnline ? 'online' : 'offline')
  },
})
const Empty = defineComponent({ template: '<div />' })

const scope = { siteId: '41', launchId: 'a'.repeat(32) }
const ready = {
  model: 'netconsole-v2-integer', schema_version: 1, status: 'ready', site_id: '41', launch_id: scope.launchId,
}

function mounted() {
  return mount(AppLayout, {
    global: {
      stubs: {
        CurrentSiteIndicator: Empty,
        DesktopRuntimeStatus: Empty,
        GlobalNavigationRail: Empty,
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
    mocks.getIntegerRuntimeReady.mockResolvedValue(ready)
    mocks.getAppInfo.mockResolvedValue({ version: '1.6.0-dev.0' })
    mocks.loadRendererFeatures.mockResolvedValue(undefined)
  })

  it('mounts the mature shell from native readiness and makes no legacy health/feature calls', async () => {
    const wrapper = mounted()
    await flushPromises()

    expect(mocks.getIntegerRuntimeReady).toHaveBeenCalledOnce()
    expect(mocks.getHealth).not.toHaveBeenCalled()
    expect(mocks.loadRendererFeatures).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="backend-state"]').text()).toBe('online')
    wrapper.unmount()
  })

  it('keeps a stale success from reviving the shell after a newer readiness failure', async () => {
    let resolveFirst: ((value: typeof ready) => void) | undefined
    mocks.getIntegerRuntimeReady
      .mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
      .mockRejectedValueOnce(new Error('offline'))
    const wrapper = mounted()
    await Promise.resolve()

    mocks.runtimeListener?.({ state: 'ready' })
    await flushPromises()
    expect(wrapper.get('[data-testid="backend-state"]').text()).toBe('offline')

    resolveFirst?.(ready)
    await flushPromises()
    expect(wrapper.get('[data-testid="backend-state"]').text()).toBe('offline')
    expect(mocks.getHealth).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
