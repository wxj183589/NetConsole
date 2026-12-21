// @vitest-environment happy-dom

import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  activeSiteContext: { value: { siteId: '1', displayName: 'Site A', revision: 'a' } as null | { siteId: string; displayName: string; revision: string } },
  listIntegerCatalogDevices: vi.fn(),
  listIntegerCatalogOrganizations: vi.fn(),
}))

vi.mock('../../api/v2IntegerCatalog', () => ({
  listIntegerCatalogDevices: mocks.listIntegerCatalogDevices,
  listIntegerCatalogOrganizations: mocks.listIntegerCatalogOrganizations,
}))
vi.mock('../../stores/siteContext', () => ({
  activeSiteContext: mocks.activeSiteContext,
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
  mocks.listIntegerCatalogOrganizations.mockReset()
})

describe('V2 integer device management route', () => {
  it('keeps a late site A catalog response from replacing site B with the same integer device ID', async () => {
    const first = pendingRequest()
    const second = pendingRequest()
    mocks.listIntegerCatalogDevices
      .mockImplementationOnce(() => first.promise)
      .mockImplementationOnce(() => second.promise)

    const wrapper = mount(V2IntegerDeviceManagementView, {
      props: { expectedSiteId: '1', expectedLaunchId: 'a'.repeat(32) },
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
    await wrapper.setProps({ expectedSiteId: '2', expectedLaunchId: 'b'.repeat(32) })
    await flushPromises()

    second.resolve({
      site_id: 2, launch_id: 'b'.repeat(32),
      items: [{ device_id: 1, name: 'device-B', kind: 'switch', org_id: null, retired: false }],
      next_cursor: null,
      has_more: false,
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('device-B')

    first.resolve({
      site_id: 1, launch_id: 'a'.repeat(32),
      items: [{ device_id: 1, name: 'device-A', kind: 'switch', org_id: null, retired: false }],
      next_cursor: null,
      has_more: false,
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('device-B')
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).not.toContain('device-A')
    expect(mocks.listIntegerCatalogDevices).toHaveBeenNthCalledWith(1, '1', { limit: 100, signal: expect.any(AbortSignal) })
    expect(mocks.listIntegerCatalogDevices).toHaveBeenNthCalledWith(2, '2', { limit: 100, signal: expect.any(AbortSignal) })
    wrapper.unmount()
  })

  it('preserves adjacent unsafe integer IDs and forwards the exact pagination cursor', async () => {
    const launch_id = 'a'.repeat(32)
    const site_id = 1
    const entry = (device_id: string, name: string) => ({ device_id, name, kind: 'switch', org_id: null, retired: false })
    mocks.listIntegerCatalogDevices
      .mockResolvedValueOnce({
        site_id, launch_id, items: [entry('9007199254740992', 'device-first')],
        next_cursor: '9007199254740992', has_more: true,
      })
      .mockResolvedValueOnce({
        site_id, launch_id, items: [entry('9007199254740993', 'device-second')],
        next_cursor: null, has_more: false,
      })
    const wrapper = mount(V2IntegerDeviceManagementView, {
      props: { expectedSiteId: '1', expectedLaunchId: launch_id },
      global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('device-first')
    const next = wrapper.findAll('button').find((button) => button.text() === '下一页')
    expect(next).toBeDefined()
    await next!.trigger('click')
    await flushPromises()
    expect(mocks.listIntegerCatalogDevices).toHaveBeenNthCalledWith(2, '1', {
      afterId: '9007199254740992', limit: 100, signal: expect.any(AbortSignal),
    })
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('device-second')
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).not.toContain('device-first')
    wrapper.unmount()
  })
})

it('shows organizations only through the existing persistent view and keeps exact scope IDs', async () => {
  const siteId = '9007199254740993'
  const launchId = 'f'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({
    site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false,
  })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({
    site_id: siteId, launch_id: launchId, next_cursor: null, has_more: false,
    items: [{ org_id: '9007199254740994', parent_org_id: null, name: 'Synthetic organization', kind: 'station' }],
  })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  expect(wrapper.get('details').text()).toContain('Synthetic organization')
  expect(wrapper.get('details').text()).toContain('9007199254740994')
  expect(mocks.listIntegerCatalogOrganizations).toHaveBeenCalledWith(siteId, { signal: expect.any(AbortSignal) })
  wrapper.unmount()
})
