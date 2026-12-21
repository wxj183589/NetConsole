// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getRuntimeConfig: vi.fn(),
  getIntegerRuntimeReady: vi.fn(),
}))

vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: mocks.getRuntimeConfig,
  onPlatformRuntimeStatusChanged: () => () => undefined,
}))

vi.mock('../../api/v2IntegerCatalog', () => ({ getIntegerRuntimeReady: mocks.getIntegerRuntimeReady }))
vi.mock('./DeviceManagementView.vue', () => ({ default: { template: '<div data-testid="legacy-devices" />' } }))
vi.mock('./V2IntegerDeviceManagementView.vue', () => ({ default: { template: '<div data-testid="integer-devices" />' } }))

import RouteView from './DeviceManagementRouteView.vue'

const config = { hostType: 'electron', apiBaseUrl: 'http://127.0.0.1:8001', integerTest: { siteId: '41', launchId: 'a'.repeat(32) } }

describe('Device Management TEST routing', () => {
  beforeEach(() => {
    mocks.getRuntimeConfig.mockReset().mockReturnValue(config)
    mocks.getIntegerRuntimeReady.mockReset()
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
})
