// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import DeviceInventoryFacts from './DeviceInventoryFacts.vue'
import type { InventoryDetail } from '../../api/v2DeviceInventory'

const m = vi.hoisted(() => ({
  ports: vi.fn(), canPorts: vi.fn(), collectPorts: vi.fn(), recover: vi.fn(),
  lldp: vi.fn(), lldpStatus: vi.fn(), collectLldp: vi.fn(), optical: vi.fn(),
}))
vi.mock('../../api/v2SwitchPortInventory', () => ({
  getSwitchPortInventory: m.ports, canRequestSwitchPortInventory: m.canPorts,
  requestSwitchPortInventoryCollection: m.collectPorts,
}))
vi.mock('../../api/v2SwitchLldp', () => ({
  getSwitchLldpPage: m.lldp, getSwitchLldpCollectionStatus: m.lldpStatus, collectSwitchLldp: m.collectLldp,
}))
vi.mock('../../api/v2FitApOptical', () => ({ getFitApOpticalPage: m.optical }))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => ({ hostType: 'electron', integerPersistentReadOnly: { siteId: '8', launchId: 'a'.repeat(32) },
    v2RuntimeCollectionOperations: ['switch-port-inventory'] }),
  getPlatformAdapter: () => ({ recoverV2NativeCollection: m.recover }),
}))
vi.mock('../../platform/v2NativeCollection', () => ({
  canRequestV2NativeCollection: () => false, requestV2NativeCollection: vi.fn(),
}))
const launch = 'a'.repeat(32)
const deviceId = '9007199254740993'
const detail = {
  site_id: 8, launch_id: launch, device: { device_id: deviceId, kind: 'switch', name: 'Switch', retired: false,
    org_id: null },
  controller_id: null, controller_name: null,
  addresses: { items: [{ address_id: 3, role: 'PRIMARY', address: '192.0.2.3' },
    { address_id: 4, role: 'BACKUP', address: '192.0.2.4' }], has_more: false, next_cursor: null },
  ports: { items: [], has_more: false, next_cursor: null },
  fit_aps: { items: [], has_more: false, next_cursor: null },
} satisfies InventoryDetail
const page = (address = '3', port = 'GE1/0/3') => ({
  site_id: 8, launch_id: launch, device_id: deviceId, address_id: address, status: 'observed',
  observed_at_ns: '1797916500000000000', evidence: 'b'.repeat(64),
  items: [{ interface_name: port, link_status: 'UP', neighbor_sysname: 'Reported neighbor', rx_power: '-4.2' }],
})
const wrappers: ReturnType<typeof mount>[] = []
function open(enrolledHistoryRead?: boolean) {
  const wrapper = mount(DeviceInventoryFacts, { props: { siteId: '8', launchId: launch, detail, enrolledHistoryRead }, global: { stubs: {
    V2CollectionHistoryPanel: {
      props: ['operation', 'addressId', 'addressRole', 'persistedSwitchLldp'],
      template: '<div class="history" :data-role="addressRole" :data-persisted="persistedSwitchLldp">{{operation}} {{addressId}}</div>',
    },
    'el-button': { props: ['disabled'], emits: ['click'], template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>' },
  } } })
  wrappers.push(wrapper)
  return wrapper
}
function click(wrapper: ReturnType<typeof open>, label: string) {
  const button = wrapper.findAll('button').find(row => row.text() === label)
  expect(button, label).toBeDefined()
  return button!.trigger('click')
}
beforeEach(() => {
  vi.resetAllMocks()
  m.ports.mockResolvedValue(page())
  m.canPorts.mockReturnValue(true)
  m.collectPorts.mockResolvedValue({ status: 'observed' })
  m.lldp.mockImplementation(async scope => ({ site_id: 8, launch_id: launch, device_id: deviceId,
    address_id: scope.addressId, status: 'absent', observed_at_ns: null, next_cursor: null, items: [] }))
  m.lldpStatus.mockResolvedValue({ collection_available: false })
})
afterEach(() => { wrappers.splice(0).forEach(wrapper => wrapper.unmount()) })

describe('formal inventory switch port operations', () => {
  it('uses the explicit address to read Current and collect through the existing switch owner', async () => {
    const wrapper = open()
    expect(m.ports).not.toHaveBeenCalled()
    await click(wrapper, '主 · 192.0.2.3'); await flushPromises()
    expect(m.ports).toHaveBeenCalledWith({ siteId: '8', launchId: launch, deviceId, addressId: '3' }, expect.any(AbortSignal))
    expect(wrapper.text()).toContain('GE1/0/3')
    expect(wrapper.findAll('select')).toHaveLength(1)
    expect(m.lldp).toHaveBeenNthCalledWith(1, {
      siteId: '8', launchId: launch, deviceId, addressId: '3',
    }, { cursor: undefined, signal: expect.any(AbortSignal) })
    expect(wrapper.text()).toContain('无当前 LLDP 观测记录')
    expect(wrapper.findAll('.history').filter(row => row.text().includes('SWITCH_LLDP'))).toHaveLength(1)
    expect(wrapper.findAll('button').some(button => button.text() === '重新读取')).toBe(false)
    await click(wrapper, '刷新'); await flushPromises()
    expect(m.lldp).toHaveBeenCalledTimes(2)
    m.ports.mockResolvedValueOnce({ ...page(), observed_at_ns: '1797916500000000001' })
    await click(wrapper, '采集一次交换机端口'); await flushPromises()
    expect(m.collectPorts).toHaveBeenCalledWith(deviceId, '3')
    expect(m.ports).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('本次交换机端口采集已发布')
    expect(wrapper.findAll('.history').filter(row => row.text().includes('SWITCH_PORT_INVENTORY'))).toHaveLength(1)
    expect(m.collectLldp).not.toHaveBeenCalled()
  })

  it.each([true, false])('scopes LLDP history to the selected address when enrolled read is %s', async enrolled => {
    const wrapper = open(enrolled)
    await click(wrapper, '备 · 192.0.2.4'); await flushPromises()
    const history = () => wrapper.findAll('.history').find(row => row.text().startsWith('SWITCH_LLDP'))!
    expect(history().text()).toBe('SWITCH_LLDP 4')
    expect(history().attributes('data-role')).toBe(enrolled ? 'BACKUP' : undefined)
    expect(history().attributes('data-persisted')).toBe(String(enrolled))
    await click(wrapper, '主 · 192.0.2.3'); await flushPromises()
    expect(history().text()).toBe('SWITCH_LLDP 3')
    expect(history().attributes('data-role')).toBe(enrolled ? 'PRIMARY' : undefined)
  })

  it('clears the port action when the selected address is removed or the device scope changes', async () => {
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.4'); await flushPromises()
    expect(m.ports).toHaveBeenLastCalledWith({ siteId: '8', launchId: launch, deviceId, addressId: '4' }, expect.any(AbortSignal))
    await wrapper.setProps({ detail: { ...detail, addresses: { items: [{ address_id: 3, role: 'PRIMARY', address: '192.0.2.3' }], has_more: false, next_cursor: null } } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('GE1/0/3')
    expect(m.collectPorts).not.toHaveBeenCalled()
  })

  it('aborts stale port reads across device and site changes without choosing an address automatically', async () => {
    let resolve!: (value: ReturnType<typeof page>) => void
    m.ports.mockReturnValueOnce(new Promise(done => { resolve = done }))
    const wrapper = open()
    await click(wrapper, '主 · 192.0.2.3')
    const signal = m.ports.mock.calls[0][1] as AbortSignal
    await wrapper.setProps({ detail: { ...detail, device: { ...detail.device, device_id: '15' } } })
    expect(signal.aborted).toBe(true)
    resolve(page('3', 'Stale-Port')); await flushPromises()
    expect(wrapper.text()).not.toContain('Stale-Port')
    expect(m.ports).toHaveBeenCalledTimes(1)
    await wrapper.setProps({ siteId: '9' })
    await click(wrapper, '备 · 192.0.2.4'); await flushPromises()
    expect(m.ports).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).not.toContain('采集一次交换机端口')
  })

  it('does not read or select when there are no eligible management addresses', async () => {
    const wrapper = open()
    await wrapper.setProps({ detail: { ...detail, addresses: { items: [], has_more: false, next_cursor: null } } })
    await flushPromises()
    expect(m.ports).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('采集一次交换机端口')
    expect(wrapper.text()).toContain('没有已配置的管理地址')
  })

  it.each(['raw_only', 'failed', 'unconfirmed'] as const)('keeps %s distinct and does not retry the native owner', async status => {
    m.collectPorts.mockResolvedValue({ status })
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.4'); await flushPromises()
    await click(wrapper, '采集一次交换机端口'); await flushPromises()
    expect(m.collectPorts).toHaveBeenCalledExactlyOnceWith(deviceId, '4')
    expect(wrapper.text()).not.toContain('本次交换机端口采集已发布')
    if (status === 'unconfirmed') {
      await click(wrapper, '主 · 192.0.2.3'); await flushPromises()
      expect(wrapper.text()).not.toContain('采集一次交换机端口')
      await click(wrapper, '备 · 192.0.2.4'); await flushPromises()
      expect(wrapper.text()).toContain('确认上次端口采集退出')
    }
  })

  it('withholds collection when the selected address is outside the approved profile', async () => {
    m.canPorts.mockReturnValue(false)
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.4'); await flushPromises()
    expect(m.canPorts).toHaveBeenCalledWith(deviceId, '4')
    expect(wrapper.text()).toContain('不在已批准的 V2 原生采集范围内')
    expect(wrapper.text()).not.toContain('采集一次交换机端口')
    expect(m.collectPorts).not.toHaveBeenCalled()
  })
})
