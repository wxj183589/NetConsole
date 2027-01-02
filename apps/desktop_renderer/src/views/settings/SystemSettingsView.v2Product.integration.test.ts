// @vitest-environment happy-dom

import { defineComponent } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { OPTICAL_ALARM_THRESHOLD_CHANGED } from '../../types/systemSettings'

const scope = { siteId: '41', launchId: 'a'.repeat(32) }
const mocks = vi.hoisted(() => ({
  getSystemSettings: vi.fn(),
  getTracksideOpticalSettings: vi.fn(),
  saveTracksideOpticalSettings: vi.fn(),
  getRawCaptureSnapshot: vi.fn(),
  getRuntimeConfig: vi.fn(),
  getCloseToTrayState: vi.fn(),
}))

vi.mock('../../api/systemSettings', () => ({
  clearRawCaptures: vi.fn(),
  deleteRawCapture: vi.fn(),
  getRawCaptureSnapshot: mocks.getRawCaptureSnapshot,
  getSystemSettings: mocks.getSystemSettings,
  getTracksideOpticalSettings: mocks.getTracksideOpticalSettings,
  saveTracksideOpticalSettings: mocks.saveTracksideOpticalSettings,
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

async function mountSettings() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/settings', component: SystemSettingsView }] })
  await router.push('/settings')
  await router.isReady()
  const wrapper = mount(defineComponent({ template: '<RouterView />' }), {
    global: {
      plugins: [router],
      stubs: {
        'el-alert': defineComponent({ props: ['title'], template: '<p role="alert">{{ title }}</p>' }),
        'el-button': defineComponent({
          props: ['disabled'], emits: ['click'],
          template: `<button :disabled="disabled" @click="$emit('click')"><slot /></button>`,
        }),
        'el-checkbox': true, 'el-switch': true,
        'el-form': defineComponent({ template: '<div><slot /></div>' }),
        'el-form-item': defineComponent({ template: '<div><slot /></div>' }),
        'el-input': defineComponent({
          props: ['modelValue', 'disabled'], emits: ['update:modelValue'],
          template: `<input :value="modelValue" :disabled="disabled" @input="$emit('update:modelValue', $event.target.value)" />`,
        }),
        DailyRestartPanel: true,
      },
    },
  })
  await flushPromises()
  return wrapper
}

describe('SystemSettingsView V2 product integration', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getRuntimeConfig.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: scope })
    mocks.getTracksideOpticalSettings.mockResolvedValue({ version: null, threshold_dbm: null, default_threshold_dbm: -13.99 })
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
    const wrapper = await mountSettings()
    expect(mocks.getRuntimeConfig).toHaveBeenCalled()
    expect(mocks.getRuntimeConfig.mock.results.at(-1)?.value).toMatchObject({ hostType: 'electron', integerPersistentReadOnly: scope })
    expect(mocks.getCloseToTrayState).toHaveBeenCalledOnce()
    expect(mocks.getSystemSettings).not.toHaveBeenCalled()
    expect(mocks.getRawCaptureSnapshot).not.toHaveBeenCalled()
    expect(mocks.getTracksideOpticalSettings).toHaveBeenCalledExactlyOnceWith(scope)
    expect(mocks.saveTracksideOpticalSettings).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="v2-settings-unavailable"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="theme"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('applies the default only after save and keeps the next edit on the committed version', async () => {
    const version = 'b'.repeat(64)
    mocks.saveTracksideOpticalSettings.mockResolvedValueOnce({ version, threshold_dbm: -13.99, default_threshold_dbm: -13.99 })
    const wrapper = await mountSettings()
    const input = wrapper.get<HTMLInputElement>('[data-testid="optical-alarm-threshold"]')
    const save = wrapper.get<HTMLButtonElement>('[data-testid="save-optical-settings"]')
    expect(input.element.value).toBe('')
    expect(save.element.disabled).toBe(true)
    await input.setValue('bad')
    expect(save.element.disabled).toBe(true)
    await wrapper.get('[data-testid="reset-optical-alarm-threshold"]').trigger('click')
    expect(input.element.value).toBe('-13.99')
    expect(mocks.saveTracksideOpticalSettings).not.toHaveBeenCalled()
    await save.trigger('click')
    await flushPromises()
    expect(mocks.saveTracksideOpticalSettings).toHaveBeenCalledExactlyOnceWith(scope, -13.99, null)
    expect(save.element.disabled).toBe(true)

    mocks.saveTracksideOpticalSettings.mockRejectedValueOnce(new Error('光衰设置已变更，请重新加载后保存'))
    await input.setValue('-10.2')
    await save.trigger('click')
    await flushPromises()
    expect(mocks.saveTracksideOpticalSettings).toHaveBeenLastCalledWith(scope, -10.2, version)
    expect(wrapper.get('[role="alert"]').text()).toContain('请重新加载')
    expect(input.element.value).toBe('-10.2')
    await wrapper.get('[data-testid="cancel-optical-settings"]').trigger('click')
    expect(input.element.value).toBe('-13.99')
    wrapper.unmount()
  })

  it('ignores a save result after the active launch changes', async () => {
    let finishSave: (result: unknown) => void = () => {}
    mocks.saveTracksideOpticalSettings.mockReturnValueOnce(new Promise(resolve => { finishSave = resolve }))
    const wrapper = await mountSettings()
    const changed = vi.fn()
    window.addEventListener(OPTICAL_ALARM_THRESHOLD_CHANGED, changed)
    try {
      await wrapper.get('[data-testid="optical-alarm-threshold"]').setValue('-12.50')
      const save = wrapper.get<HTMLButtonElement>('[data-testid="save-optical-settings"]')
      await save.trigger('click')
      expect(save.element.disabled).toBe(true)
      mocks.getRuntimeConfig.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { ...scope, launchId: 'c'.repeat(32) } })
      finishSave({ version: 'b'.repeat(64), threshold_dbm: -12.5, default_threshold_dbm: -13.99 })
      await flushPromises()
      expect(wrapper.get('[role="alert"]').text()).toContain('当前局点会话已变更')
      expect(changed).not.toHaveBeenCalled()
      await save.trigger('click')
      expect(mocks.saveTracksideOpticalSettings).toHaveBeenCalledExactlyOnceWith(scope, -12.5, null)
    } finally {
      window.removeEventListener(OPTICAL_ALARM_THRESHOLD_CHANGED, changed)
      wrapper.unmount()
    }
  })
})
