// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getRuntimeConfig: vi.fn(),
  getIntegerRuntimeReady: vi.fn(),
  subscribe: vi.fn(),
}))

vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: mocks.getRuntimeConfig,
  onPlatformRuntimeStatusChanged: mocks.subscribe,
}))

vi.mock('../../api/v2IntegerCatalog', () => ({ getIntegerRuntimeReady: mocks.getIntegerRuntimeReady }))
vi.mock('./DeviceManagementView.vue', () => ({ __esModule: true, default: { __isTeleport: false, template: '<div data-testid="legacy-devices" />' } }))
vi.mock('./V2IntegerDeviceManagementView.vue', () => ({ default: { template: '<div data-testid="integer-devices" />' } }))

vi.mock('./DeviceManagementInventory.vue', () => ({ default: { props: ['organizationRenameEnabled'], template: '<div data-testid="mature-inventory" :data-organization-rename-enabled="organizationRenameEnabled" />' } }))

import RouteView from './DeviceManagementRouteView.vue'

const config = { hostType: 'electron', apiBaseUrl: 'http://127.0.0.1:8001', integerTest: { siteId: '41', launchId: 'a'.repeat(32) } }

describe('Device Management TEST routing', () => {
  beforeEach(() => {
    mocks.getRuntimeConfig.mockReset().mockReturnValue(config)
    mocks.getIntegerRuntimeReady.mockReset()
    mocks.subscribe.mockReset().mockReturnValue(() => undefined)
  })

  it.each([401, 404])('does not enter the legacy page after TEST readiness error %i', async (status) => {
    mocks.getIntegerRuntimeReady.mockRejectedValue(Object.assign(new Error('not ready'), { status }))
    const wrapper = mount(RouteView, { global: { stubs: { 'el-alert': true, 'el-skeleton': true } } })
    await flushPromises()
    expect(wrapper.find('.device-management-runtime-error').exists()).toBe(true)
    expect(wrapper.find('[data-testid="legacy-devices"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="integer-devices"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('rejects a stale readiness response from a different site', async () => {
    mocks.getIntegerRuntimeReady.mockResolvedValue({
      model: 'netconsole-v2-integer', schema_version: 1, status: 'ready', site_id: 42, launch_id: 'a'.repeat(32),
    })
    const wrapper = mount(RouteView, { global: { stubs: { 'el-alert': true, 'el-skeleton': true } } })
    await flushPromises()
    expect(wrapper.find('.device-management-runtime-error').exists()).toBe(true)
    expect(wrapper.find('[data-testid="legacy-devices"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('binds the real V2 Product to the persistent read-only scope without a URL marker', async () => {
    window.history.pushState({}, '', '/network/devices?tab=details')
    mocks.getRuntimeConfig.mockReturnValue({
      hostType: 'electron', apiBaseUrl: 'http://127.0.0.1:8001',
      integerPersistentReadOnly: { siteId: '41', launchId: 'b'.repeat(32) },
    })
    mocks.getIntegerRuntimeReady.mockResolvedValue({
      model: 'netconsole-v2-integer', schema_version: 1, status: 'ready', site_id: '41', launch_id: 'b'.repeat(32),
    })
    const wrapper = mount(RouteView, { global: { stubs: { 'el-alert': true, 'el-skeleton': true } } })
    await flushPromises()
    expect(wrapper.find('[data-testid="mature-inventory"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="integer-devices"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="legacy-devices"]').exists()).toBe(false)
    wrapper.unmount()
    window.history.replaceState({}, '', '/network/devices')
  })

  it('passes the backend organization rename capability to the formal product inventory', async () => {
    mocks.getRuntimeConfig.mockReturnValue({
      hostType: 'electron', apiBaseUrl: 'http://127.0.0.1:8001',
      integerPersistentReadOnly: { siteId: '41', launchId: 'b'.repeat(32) },
    })
    mocks.getIntegerRuntimeReady.mockResolvedValue({
      model: 'netconsole-v2-integer', schema_version: 1, status: 'ready', site_id: '41', launch_id: 'b'.repeat(32),
      write_enabled: true, organization_rename_enabled: true,
    })
    const wrapper = mount(RouteView, { global: { stubs: { 'el-alert': true, 'el-skeleton': true } } })
    await flushPromises()
    expect(wrapper.get('[data-testid="mature-inventory"]').attributes('data-organization-rename-enabled')).toBe('true')
    wrapper.unmount()
  })

  it('does not let a URL marker grant V2 Product mode', async () => {
    window.history.pushState({}, '', '/network/devices?v2_product=1')
    mocks.getRuntimeConfig.mockReturnValue(config)
    mocks.getIntegerRuntimeReady.mockResolvedValue({
      model: 'netconsole-v2-integer', schema_version: 1, status: 'ready', site_id: '41', launch_id: 'a'.repeat(32),
    })
    const wrapper = mount(RouteView, {
      global: {
        stubs: {
          'el-alert': { props: ['title'], template: '<div>{{ title }}</div>' },
          'el-skeleton': true,
        },
      },
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="integer-devices"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="legacy-devices"]').exists()).toBe(false)
    expect(wrapper.find('.device-management-runtime-error').exists()).toBe(false)
    wrapper.unmount()
    window.history.replaceState({}, '', '/network/devices')
  })
  it('does not fall back to legacy or TEST when a previously trusted product binding disappears', async () => {
    const launchId = 'b'.repeat(32)
    mocks.getRuntimeConfig.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { siteId: '41', launchId } })
    mocks.getIntegerRuntimeReady.mockResolvedValue({
      model: 'netconsole-v2-integer', schema_version: 1, status: 'ready', site_id: '41', launch_id: launchId,
    })
    const wrapper = mount(RouteView, { global: { stubs: { 'el-alert': true, 'el-skeleton': true } } })
    await flushPromises()
    expect(wrapper.find('[data-testid="mature-inventory"]').exists()).toBe(true)
    const notify = mocks.subscribe.mock.lastCall?.[0]
    notify({ state: 'starting' })
    mocks.getRuntimeConfig.mockReturnValue(config)
    notify({ state: 'ready' })
    await flushPromises()
    expect(wrapper.find('.device-management-runtime-error').exists()).toBe(true)
    expect(wrapper.find('[data-testid="integer-devices"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="legacy-devices"]').exists()).toBe(false)
    mocks.getRuntimeConfig.mockReturnValue({ hostType: 'electron' })
    notify({ state: 'ready' })
    await flushPromises()
    expect(wrapper.find('[data-testid="legacy-devices"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('still opens a genuinely legacy owner when no trusted product runtime has been seen', async () => {
    mocks.getRuntimeConfig.mockReturnValue({ hostType: 'electron' })
    const wrapper = mount(RouteView, { global: { stubs: { 'el-alert': true, 'el-skeleton': true } } })
    await flushPromises()
    await vi.dynamicImportSettled(); await flushPromises()
    expect(wrapper.find('[data-testid="legacy-devices"]').exists()).toBe(true)
    expect(mocks.getIntegerRuntimeReady).not.toHaveBeenCalled()
    wrapper.unmount()
  })

})
