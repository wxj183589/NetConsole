// @vitest-environment happy-dom

import { defineComponent } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const scope = { siteId: '41', launchId: 'a'.repeat(32) }
const mocks = vi.hoisted(() => ({
  getSystemSettings: vi.fn(),
  getRawCaptureSnapshot: vi.fn(),
  getRuntimeConfig: vi.fn(),
  getCloseToTrayState: vi.fn(),
}))

vi.mock('../../api/systemSettings', () => ({
  clearRawCaptures: vi.fn(),
  deleteRawCapture: vi.fn(),
  getRawCaptureSnapshot: mocks.getRawCaptureSnapshot,
  getSystemSettings: mocks.getSystemSettings,
  reloadSystemSettings: vi.fn(),
  saveSystemSettings: vi.fn(),
}))
vi.mock('../../features', () => ({ isFeatureEnabled: () => true }))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: mocks.getRuntimeConfig,
  getPlatformAdapter: () => ({
    selectSettingsColor: vi.fn(),
    executeSettingsAction: vi.fn(),
  }),
}))
vi.mock('../../components/feedback/useConfirm', () => ({ useConfirm: () => ({ confirm: vi.fn() }) }))

import SystemSettingsView from './SystemSettingsView.vue'

describe('SystemSettingsView V2 product integration', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getRuntimeConfig.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: scope })
    mocks.getCloseToTrayState.mockResolvedValue({ enabled: true, available: true })
    Object.defineProperty(window, 'netconsoleDesktop', {
      configurable: true,
      value: {
        getCloseToTrayState: mocks.getCloseToTrayState,
        setCloseToTrayEnabled: vi.fn(async (enabled: boolean) => ({ enabled, available: true })),
        onCloseToTrayChanged: vi.fn(() => vi.fn()),
      },
    })
  })

  it('keeps the mature settings shell, uses trusted desktop IPC, and skips legacy settings APIs', async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/settings', component: SystemSettingsView }] })
    await router.push('/settings')
    await router.isReady()
    const wrapper = mount(defineComponent({ template: '<RouterView />' }), {
      global: {
        plugins: [router],
        stubs: {
          'el-alert': true, 'el-button': true, 'el-checkbox': true, 'el-form': true, 'el-switch': true,
          DailyRestartPanel: true,
        },
      },
    })
    await flushPromises()

    expect(mocks.getRuntimeConfig).toHaveBeenCalled()
    expect(mocks.getRuntimeConfig.mock.results.at(-1)?.value).toMatchObject({ hostType: 'electron', integerPersistentReadOnly: scope })
    expect(mocks.getCloseToTrayState).toHaveBeenCalledOnce()
    expect(mocks.getSystemSettings).not.toHaveBeenCalled()
    expect(mocks.getRawCaptureSnapshot).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="v2-settings-unavailable"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="theme"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
