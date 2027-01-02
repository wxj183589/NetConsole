// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

const catalog = vi.hoisted(() => ({ listIntegerCatalogDevices: vi.fn(), getIntegerCatalogDevice: vi.fn() }))
vi.mock('../../api/v2IntegerCatalog', () => ({
  ...catalog,
}))
vi.mock('../devices/V2CollectionHistoryPanel.vue', () => ({
  default: {
    props: ['siteId', 'launchId', 'operation', 'deviceId', 'addressId', 'addressRole'],
    template: '<div data-testid="history-panel">{{ deviceId }} {{ addressId }} {{ addressRole }}</div>',
  },
}))

import TracksideSiteOpticalHistory from './TracksideSiteOpticalHistory.vue'

const siteId = '41'
const launchId = 'a'.repeat(32)

function device(deviceId: string, name: string) {
  return { device_id: deviceId, name, kind: 'fit_ap', org_id: null, retired: false }
}

function detail(deviceId: string, addresses: Array<{ address_id: string; role: string; address: string }>, next: string | null = null) {
  return {
    site_id: siteId,
    launch_id: launchId,
    device: device(deviceId, 'FIT-AP ' + deviceId),
    controller_id: '90',
    addresses: { items: addresses, has_more: next !== null, next_cursor: next },
    ports: { items: [], has_more: false, next_cursor: null },
  }
}

function mountSubject() {
  return mount(TracksideSiteOpticalHistory, {
    props: { siteId, launchId },
    global: {
      stubs: {
        'el-button': { emits: ['click'], template: '<button @click="$emit(&quot;click&quot;)"><slot /></button>' },
        'el-dialog': { props: ['modelValue'], template: '<div v-if="modelValue"><slot /></div>' },
        'el-select': {
          props: ['modelValue'],
          emits: ['update:modelValue'],
          template: '<select :value="modelValue" @change="$emit(&quot;update:modelValue&quot;, $event.target.value)"><slot /></select>',
        },
        'el-option': { props: ['label', 'value'], template: '<option :value="value">{{ label }}</option>' },
        'el-alert': { props: ['title'], template: '<p role="alert">{{ title }}</p>' },
      },
    },
  })
}

afterEach(() => {
  catalog.listIntegerCatalogDevices.mockReset()
  catalog.getIntegerCatalogDevice.mockReset()
})

it('loads the registered site FIT-AP catalog and reuses the single-address History panel', async () => {
  catalog.listIntegerCatalogDevices
    .mockResolvedValueOnce({ site_id: siteId, launch_id: launchId, items: [device('101', 'AP 101')], has_more: true, next_cursor: '101' })
    .mockResolvedValueOnce({ site_id: siteId, launch_id: launchId, items: [device('102', 'AP 102')], has_more: false, next_cursor: null })
  catalog.getIntegerCatalogDevice
    .mockResolvedValueOnce(detail('102', [{ address_id: '201', role: 'PRIMARY', address: '192.0.2.2' }], '201'))
    .mockResolvedValueOnce(detail('102', [{ address_id: '202', role: 'BACKUP', address: '192.0.2.3' }]))

  const wrapper = mountSubject()
  await wrapper.get('[data-testid="trackside-site-optical-history-open"]').trigger('click')
  await flushPromises()
  expect(catalog.listIntegerCatalogDevices).toHaveBeenNthCalledWith(2, siteId, expect.objectContaining({ kind: 'fit_ap', afterId: '101' }))
  await wrapper.findAll('select')[0].setValue('102')
  await flushPromises()
  expect(catalog.getIntegerCatalogDevice).toHaveBeenNthCalledWith(2, siteId, '102', expect.objectContaining({ afterAddressId: '201' }))
  expect(wrapper.find('[data-testid="history-panel"]').text()).toBe('102 201 PRIMARY')
  await wrapper.findAll('select')[1].setValue('202')
  await flushPromises()
  expect(wrapper.find('[data-testid="history-panel"]').text()).toBe('102 202 BACKUP')
  wrapper.unmount()
})

it('rejects a catalog page whose site scope changed', async () => {
  catalog.listIntegerCatalogDevices.mockResolvedValue({
    site_id: '42', launch_id: launchId, items: [device('101', 'AP 101')], has_more: false, next_cursor: null,
  })
  const wrapper = mountSubject()
  await wrapper.get('[data-testid="trackside-site-optical-history-open"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('范围不可读取')
  expect(catalog.getIntegerCatalogDevice).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('preserves archived FIT-AP History access without requiring a current AC association', async () => {
  catalog.listIntegerCatalogDevices.mockResolvedValue({
    site_id: siteId, launch_id: launchId,
    items: [{ ...device('101', 'Retired'), retired: true }, device('102', 'AP 102')],
    has_more: false, next_cursor: null,
  })
  catalog.getIntegerCatalogDevice.mockImplementation(async (_siteId: string, deviceId: string) => deviceId === '101'
    ? detail('101', [{ address_id: '201', role: 'PRIMARY', address: '192.0.2.1' }])
    : { ...detail('102', [{ address_id: '202', role: 'PRIMARY', address: '192.0.2.2' }]), controller_id: null })
  const wrapper = mountSubject()
  await wrapper.get('[data-testid="trackside-site-optical-history-open"]').trigger('click')
  await flushPromises()
  expect(wrapper.findAll('option').map(option => option.text())).toEqual(['Retired · 已归档 · 101', 'AP 102 · 102'])
  await wrapper.findAll('select')[0].setValue('101')
  await flushPromises()
  expect(wrapper.find('[data-testid="history-panel"]').text()).toBe('101 201 PRIMARY')
  await wrapper.findAll('select')[0].setValue('102')
  await flushPromises()
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(wrapper.find('[data-testid="history-panel"]').text()).toBe('102 202 PRIMARY')
  wrapper.unmount()
})
