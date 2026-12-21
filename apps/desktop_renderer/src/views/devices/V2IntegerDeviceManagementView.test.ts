// @vitest-environment happy-dom

import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  activeSiteContext: { value: { siteId: '1', displayName: 'Site A', revision: 'a' } as null | { siteId: string; displayName: string; revision: string } },
  listIntegerCatalogDevices: vi.fn(),
  refreshSiteContext: vi.fn(),
}))

vi.mock('../../api/v2IntegerCatalog', () => ({
  listIntegerCatalogDevices: mocks.listIntegerCatalogDevices,
}))
vi.mock('../../stores/siteContext', () => ({
  activeSiteContext: mocks.activeSiteContext,
  refreshSiteContext: mocks.refreshSiteContext,
}))

import V2IntegerDeviceManagementView from './V2IntegerDeviceManagementView.vue'

const tableStub = defineComponent({
  name: 'NcDataTable',
  props: { data: { type: Array, default: () => [] } },
  setup(props) {
    return () => h('div', { 'data-testid': 'catalog-rows' }, props.data.map((row) => h('span', { key: String((row as { device_id: string }).device_id) }, (row as { name: string }).name)))
  },
})

function pendingRequest(): { promise: Promise<unknown>; resolve: (value: unknown) => void } {
  let resolve!: (value: unknown) => void
  const promise = new Promise<unknown>((next) => { resolve = next })
  return { promise, resolve }
}

afterEach(() => {
  mocks.activeSiteContext.value = { siteId: '1', displayName: 'Site A', revision: 'a' }
  mocks.listIntegerCatalogDevices.mockReset()
  mocks.refreshSiteContext.mockReset()
})

describe('V2 integer device management route', () => {
  it('keeps a late site A catalog response from replacing site B with the same integer device ID', async () => {
    const first = pendingRequest()
    const second = pendingRequest()
    mocks.listIntegerCatalogDevices
      .mockImplementationOnce(() => first.promise)
      .mockImplementationOnce(() => second.promise)
    mocks.refreshSiteContext.mockImplementation(async () => mocks.activeSiteContext.value)

    const wrapper = mount(V2IntegerDeviceManagementView, {
      global: {
        stubs: {
          NcDataTable: tableStub,
          'el-alert': true,
          'el-empty': true,
          'el-skeleton': true,
        },
      },
    })
    await flushPromises()

    mocks.activeSiteContext.value = { siteId: '2', displayName: 'Site B', revision: 'b' }
    window.dispatchEvent(new Event('netconsole:current-site-changed'))
    await flushPromises()

    second.resolve({
      site_id: 2,
      items: [{ device_id: 1, name: 'device-B', kind: 'switch', org_id: null, retired: false }],
      next_cursor: null,
      has_more: false,
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('device-B')

    first.resolve({
      site_id: 1,
      items: [{ device_id: 1, name: 'device-A', kind: 'switch', org_id: null, retired: false }],
      next_cursor: null,
      has_more: false,
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('device-B')
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).not.toContain('device-A')
    expect(mocks.listIntegerCatalogDevices).toHaveBeenNthCalledWith(1, '1', { signal: expect.any(AbortSignal) })
    expect(mocks.listIntegerCatalogDevices).toHaveBeenNthCalledWith(2, '2', { signal: expect.any(AbortSignal) })
  })
})
