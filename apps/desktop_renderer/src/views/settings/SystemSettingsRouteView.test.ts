// @vitest-environment happy-dom

import { defineComponent } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ v2: false }))

vi.mock('../../router/v2ProductGuard', () => ({ isV2ProductMode: () => mocks.v2 }))
vi.mock('./V2SystemSettingsView.vue', () => ({
  name: 'V2SystemSettings',
  __isTeleport: false,
  __isKeepAlive: false,
  __isSuspense: false,
  __v_isVNode: false,
  default: defineComponent({ template: '<div data-testid="v2-settings" />' }),
}))
vi.mock('./SystemSettingsView.vue', () => ({
  name: 'MatureSettings',
  __isTeleport: false,
  __isKeepAlive: false,
  __isSuspense: false,
  __v_isVNode: false,
  default: defineComponent({ template: '<div data-testid="mature-settings" />' }),
}))

import SystemSettingsRouteView from './SystemSettingsRouteView.vue'

describe('SystemSettingsRouteView', () => {
  beforeEach(() => { mocks.v2 = false })

  it('keeps the mature settings page for the legacy runtime', async () => {
    const wrapper = mount(SystemSettingsRouteView)
    await flushPromises()
    expect(wrapper.find('[data-testid="mature-settings"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="v2-settings"]').exists()).toBe(false)
  })

  it('uses the V2 settings page for the product runtime', async () => {
    mocks.v2 = true
    const wrapper = mount(SystemSettingsRouteView)
    await flushPromises()
    expect(wrapper.find('[data-testid="v2-settings"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="mature-settings"]').exists()).toBe(false)
  })
})
