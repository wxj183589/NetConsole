// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getDetail: vi.fn(), start: vi.fn(), config: { v2SwitchBatch: true as true } as { v2SwitchBatch?: true },
}))
vi.mock('../../api/v2IntegerCatalog', () => ({ getIntegerCatalogDevice: mocks.getDetail }))
vi.mock('../../api/v2SwitchBatch', () => ({ startSwitchBatch: mocks.start }))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: () => mocks.config }))

import Panel from './V2SwitchBatchPanel.vue'

const props = {
  siteId: '9', launchId: 'a'.repeat(32), rows: [
    { device_id: '11', name: 'Switch A', kind: 'switch', state: '当前' },
    { device_id: '12', name: 'Switch B', kind: 'switch', state: '当前' },
    { device_id: '13', name: 'AC', kind: 'ac', state: '当前' },
  ],
}

function detail(deviceId: string, addressId: string, role: 'PRIMARY' | 'BACKUP', address: string) {
  return {
    site_id: props.siteId, launch_id: props.launchId,
    device: { device_id: deviceId, name: `Switch ${deviceId}`, kind: 'switch' },
    addresses: { items: [{ address_id: addressId, role, address }], has_more: false, next_cursor: null },
  }
}

afterEach(() => {
  mocks.getDetail.mockReset()
  mocks.start.mockReset()
  mocks.config = { v2SwitchBatch: true }
})

it('resolves selected switch addresses then submits one batch request', async () => {
  mocks.getDetail.mockImplementation((_, deviceId: string) => Promise.resolve(
    deviceId === '11' ? detail('11', '21', 'PRIMARY', '192.0.2.11') : detail('12', '22', 'BACKUP', '192.0.2.12'),
  ))
  mocks.start.mockResolvedValue({
    status: 'completed',
    items: [
      { device_id: '11', address_id: '21', role: 'PRIMARY', address: '192.0.2.11', status: 'observed' },
      { device_id: '12', address_id: '22', role: 'BACKUP', address: '192.0.2.12', status: 'raw_only' },
    ],
  })
  const wrapper = mount(Panel, { props })

  await wrapper.get('select[aria-label="选择交换机"]').setValue(['11', '12'])
  await wrapper.get('button').trigger('click')
  await flushPromises()

  expect(mocks.getDetail).toHaveBeenCalledTimes(2)
  expect(mocks.start).toHaveBeenCalledExactlyOnceWith({
    operation: 'switch-port-inventory',
    targets: [
      { device_id: '11', address_id: '21', role: 'PRIMARY', address: '192.0.2.11' },
      { device_id: '12', address_id: '22', role: 'BACKUP', address: '192.0.2.12' },
    ],
  })
  expect(wrapper.get('[role="status"]').text()).toContain('已完成 2 台交换机采集')
})

it('keeps the formal entry unavailable when Electron did not advertise switch batch', async () => {
  mocks.config = {}
  const wrapper = mount(Panel, { props })
  expect(wrapper.get('button').attributes('disabled')).toBeDefined()
  expect(wrapper.text()).toContain('当前桌面未提供交换机批量采集能力')
})
