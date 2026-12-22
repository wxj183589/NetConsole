// @vitest-environment happy-dom

import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  activeSiteContext: { value: { siteId: '1', displayName: 'Site A', revision: 'a' } as null | { siteId: string; displayName: string; revision: string } },
  getIntegerCatalogDevice: vi.fn(),
  listIntegerCatalogDevices: vi.fn(),
  listIntegerCatalogOrganizations: vi.fn(),
}))

vi.mock('../../api/v2IntegerCatalog', () => ({
  getIntegerCatalogDevice: mocks.getIntegerCatalogDevice,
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
  setup(props, { slots }) {
    return () => h('div', { 'data-testid': 'catalog-rows' }, props.data.map((row) => h('span', { key: String((row as { device_id: string }).device_id) }, slots['cell-name']?.({ row }) ?? (row as { name: string }).name)))
  },
})

function pendingRequest(): { promise: Promise<unknown>; resolve: (value: unknown) => void } {
  let resolve!: (value: unknown) => void
  const promise = new Promise<unknown>((next) => { resolve = next })
  return { promise, resolve }
}

afterEach(() => {
  mocks.activeSiteContext.value = { siteId: '1', displayName: 'Site A', revision: 'a' }
  mocks.getIntegerCatalogDevice.mockReset()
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

it('keeps earlier organization rows when loading the next bounded page', async () => {
  const siteId = '1'
  const launchId = 'a'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({
    site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false,
  })
  mocks.listIntegerCatalogOrganizations
    .mockResolvedValueOnce({
      site_id: siteId, launch_id: launchId, next_cursor: '10', has_more: true,
      items: [{ org_id: '10', parent_org_id: null, name: 'Line', kind: 'line' }],
    })
    .mockResolvedValueOnce({
      site_id: siteId, launch_id: launchId, next_cursor: null, has_more: false,
      items: [{ org_id: '11', parent_org_id: '10', name: 'Station', kind: 'station' }],
    })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  const details = wrapper.get('details')
  expect(details.text()).toContain('Line')
  await details.get('button').trigger('click')
  await flushPromises()
  expect(details.text()).toContain('Line')
  expect(details.text()).toContain('Station')
  expect(mocks.listIntegerCatalogOrganizations).toHaveBeenNthCalledWith(2, siteId, {
    afterId: '10', signal: expect.any(AbortSignal),
  })
  wrapper.unmount()
})

it('identifies the Electron V2 product slice without changing the read-only data contract', async () => {
  mocks.listIntegerCatalogDevices.mockResolvedValue({
    site_id: '1', launch_id: 'a'.repeat(32), items: [], next_cursor: null, has_more: false,
  })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: '1', expectedLaunchId: 'a'.repeat(32), persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  expect(wrapper.get('.site').text()).toContain('基础资料切片')
  wrapper.unmount()
})

const exactDevice = { device_id: '9007199254740994', name: 'Synthetic FIT-AP', kind: 'fit_ap', org_id: null, retired: false }
const relatedPage = <T,>(items: T[]) => ({ items, has_more: false, next_cursor: null })
const scopeA = { site_id: '9007199254740993', launch_id: 'a'.repeat(32) }
const scopeB = { site_id: '9007199254740995', launch_id: 'b'.repeat(32) }
const exactDetail = {
  ...scopeA, device: exactDevice, controller_id: '9007199254740996',
  addresses: relatedPage([{ address_id: 1, role: 'PRIMARY', address: '192.0.2.1' }]),
  ports: relatedPage([{ port_id: '9007199254740997', name: 'Synthetic port' }]),
}

function mountPersistent() {
  mocks.listIntegerCatalogDevices.mockImplementation(async (site: string) => ({
    ...(site === scopeA.site_id ? scopeA : scopeB), ...relatedPage([exactDevice]),
  }))
  mocks.listIntegerCatalogOrganizations.mockImplementation(async (site: string) => ({
    ...(site === scopeA.site_id ? scopeA : scopeB), ...relatedPage([]),
  }))
  return mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: scopeA.site_id, expectedLaunchId: scopeA.launch_id, persistentReadOnly: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
}

it('opens the exact row, shows only available addresses, and paginates ports independently', async () => {
  mocks.getIntegerCatalogDevice
    .mockResolvedValueOnce({ ...exactDetail, ports: { ...exactDetail.ports, has_more: true, next_cursor: '9007199254740997' } })
    .mockResolvedValueOnce({ ...exactDetail, ports: relatedPage([{ port_id: '9007199254740998', name: 'Next synthetic port' }]) })
  const wrapper = mountPersistent()
  await flushPromises()
  await wrapper.get('button.detail-link').trigger('click')
  await flushPromises()
  const panel = wrapper.get('section[aria-label="设备详情（只读）"]')
  expect(panel.text()).toContain('主用（PRIMARY）：192.0.2.1')
  expect(panel.text()).not.toContain('BACKUP')
  expect(panel.text()).toContain('关联 AC ID：9007199254740996')
  expect(panel.text()).toContain('Synthetic port')
  expect(mocks.getIntegerCatalogDevice).toHaveBeenNthCalledWith(1, scopeA.site_id, exactDevice.device_id, { signal: expect.any(AbortSignal) })
  await panel.findAll('button').find(button => button.text() === '端口下一页')!.trigger('click')
  await flushPromises()
  expect(panel.text()).toContain('Next synthetic port')
  expect(panel.text()).toContain('192.0.2.1')
  expect(mocks.getIntegerCatalogDevice).toHaveBeenNthCalledWith(2, scopeA.site_id, exactDevice.device_id, { signal: expect.any(AbortSignal), afterPortId: '9007199254740997' })
  wrapper.unmount()
})

it('aborts a late wrong-site detail for the same device and rejects mismatched identities', async () => {
  const pending = pendingRequest()
  mocks.getIntegerCatalogDevice.mockImplementationOnce(() => pending.promise)
    .mockResolvedValueOnce({ ...exactDetail, ...scopeB, device: { ...exactDevice, device_id: 3 } })
  const wrapper = mountPersistent()
  await flushPromises()
  await wrapper.get('button.detail-link').trigger('click')
  const signal = mocks.getIntegerCatalogDevice.mock.calls[0][2].signal as AbortSignal
  await wrapper.setProps({ expectedSiteId: scopeB.site_id, expectedLaunchId: scopeB.launch_id })
  await flushPromises()
  expect(signal.aborted).toBe(true)
  await wrapper.get('button.detail-link').trigger('click')
  await flushPromises()
  pending.resolve(exactDetail)
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('不匹配')
  expect(wrapper.text()).not.toContain('192.0.2.1')
  wrapper.unmount()
})

it('submits and clears scoped backend search, aborting a stale prior query', async () => {
  const wrapper = mountPersistent()
  await flushPromises()
  const slow = pendingRequest()
  mocks.listIntegerCatalogDevices.mockImplementationOnce(() => slow.promise)
  const field = wrapper.get('select[aria-label="查询字段"]')
  const input = wrapper.get('input[aria-label="设备查询关键词"]')
  await field.setValue('device_id')
  await input.setValue(exactDevice.device_id)
  await wrapper.get('form').trigger('submit')
  expect(mocks.listIntegerCatalogDevices).toHaveBeenLastCalledWith(scopeA.site_id, {
    limit: 100, signal: expect.any(AbortSignal), search: { field: 'device_id', value: exactDevice.device_id },
  })
  const oldSignal = mocks.listIntegerCatalogDevices.mock.lastCall?.[1].signal as AbortSignal
  await wrapper.findAll('button').find(button => button.text() === '清除查询')!.trigger('click')
  await flushPromises()
  expect(oldSignal.aborted).toBe(true)
  expect(mocks.listIntegerCatalogDevices).toHaveBeenLastCalledWith(scopeA.site_id, {
    limit: 100, signal: expect.any(AbortSignal),
  })
  slow.resolve({ ...scopeA, ...relatedPage([{ ...exactDevice, name: 'stale result' }]) })
  await flushPromises()
  expect(wrapper.text()).toContain(exactDevice.name)
  expect(wrapper.text()).not.toContain('stale result')
  wrapper.unmount()
})
