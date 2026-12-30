// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import DeviceInventoryFacts from './DeviceInventoryFacts.vue'
import type { InventoryDetail } from '../../api/v2DeviceInventory'

const m = vi.hoisted(() => ({ optical: vi.fn() }))
vi.mock('../../api/v2FitApOptical', () => ({ getFitApOpticalPage: m.optical }))
vi.mock('../../api/v2SwitchLldp', () => ({
  getSwitchLldpPage: vi.fn(), getSwitchLldpCollectionStatus: vi.fn(), collectSwitchLldp: vi.fn(),
}))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => ({ hostType: 'electron', integerPersistentReadOnly: { siteId: '8', launchId: 'a'.repeat(32) } }),
}))
vi.mock('../../platform/v2NativeCollection', () => ({
  canRequestV2NativeCollection: () => false, requestV2NativeCollection: vi.fn(),
}))

const launch = 'a'.repeat(32)
const deviceId = '9007199254740993'
const detail = {
  site_id: 8, launch_id: launch,
  device: { device_id: deviceId, kind: 'fit_ap', name: 'AP', retired: false, org_id: null },
  controller_id: 17, controller_name: 'AC',
  addresses: { items: [{ address_id: 3, role: 'PRIMARY', address: '192.0.2.3' }], has_more: false, next_cursor: null },
  ports: { items: [], has_more: false, next_cursor: null },
  fit_aps: { items: [], has_more: false, next_cursor: null },
} satisfies InventoryDetail

const opticalPage = (next_cursor: string | null, name: string) => ({
  site_id: 8, launch_id: launch, fit_ap_id: deviceId, address_id: '3', next_cursor,
  items: [{ interface: name, ac_id: 17, source_id: 23, generation_id: 2, observed_at_ns: '1797916500000000000',
    rx_dbm: -3, tx_dbm: -2, module_status: 'ok', optical_status: 'normal' }],
})

const wrappers: ReturnType<typeof mount>[] = []
function open(inventoryDetail: InventoryDetail = detail) {
  const wrapper = mount(DeviceInventoryFacts, { props: { siteId: '8', launchId: launch, detail: inventoryDetail }, global: { stubs: {
    V2CollectionHistoryPanel: true,
    V2SwitchLldpPanel: true,
    'el-button': { props: ['disabled'], emits: ['click'], template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>' },
  } } })
  wrappers.push(wrapper)
  return wrapper
}

function button(wrapper: ReturnType<typeof open>, label: string) {
  const found = wrapper.findAll('button').find(row => row.text() === label)
  expect(found, label).toBeDefined()
  return found!
}

beforeEach(() => { vi.resetAllMocks() })
afterEach(() => { wrappers.splice(0).forEach(wrapper => wrapper.unmount()) })

describe('FIT-AP optical facts in device inventory', () => {
  it('uses only the retained device and address for optical history after retirement', async () => {
    let finishCurrent!: (page: ReturnType<typeof opticalPage>) => void
    m.optical.mockImplementationOnce(() => new Promise(resolve => { finishCurrent = resolve }))
    const wrapper = open()
    await button(wrapper, '主 · 192.0.2.3').trigger('click')
    const current = m.optical.mock.calls[0][1].signal as AbortSignal

    await wrapper.setProps({ detail: { ...detail, device: { ...detail.device, retired: true } } })
    expect(current.aborted).toBe(true)
    finishCurrent(opticalPage(null, 'GE1'))
    await flushPromises()
    expect(wrapper.text()).not.toContain('GE1')

    await button(wrapper, '主 · 192.0.2.3').trigger('click')
    expect(m.optical).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('AP 光衰历史')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.getComponent({ name: 'V2CollectionHistoryPanel' }).props()).toMatchObject({
      siteId: '8', launchId: launch, operation: 'FIT_AP_OPTICAL', deviceId, addressId: '3', addressRole: 'PRIMARY',
    })
  })

  it('keeps the verified page and retry cursor when a refresh page fails', async () => {
    m.optical.mockResolvedValueOnce(opticalPage('2', 'GE1'))
      .mockRejectedValueOnce(new Error('temporary history failure'))
      .mockResolvedValueOnce(opticalPage('3', 'GE2'))
    const wrapper = open()

    await button(wrapper, '主 · 192.0.2.3').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('GE1')

    await button(wrapper, '下一页').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('无法核验')
    expect(wrapper.text()).toContain('GE1')
    expect(wrapper.text()).not.toContain('GE2')

    await button(wrapper, '重新读取').trigger('click')
    await flushPromises()
    expect(m.optical).toHaveBeenLastCalledWith(
      { siteId: '8', launchId: launch, fitApId: deviceId, addressId: '3' },
      { after: '2', signal: expect.any(AbortSignal) },
    )
    expect(wrapper.text()).toContain('GE2')
    m.optical.mockResolvedValueOnce(opticalPage(null,'GE3')).mockResolvedValueOnce(opticalPage('3','GE2'))
    await button(wrapper, '下一页').trigger('click')
    await flushPromises()
    await button(wrapper, '上一页').trigger('click')
    await flushPromises()
    expect(m.optical.mock.lastCall?.[1].after).toBe('2')
    expect(wrapper.text()).toContain('第 2 页')
  })
})
