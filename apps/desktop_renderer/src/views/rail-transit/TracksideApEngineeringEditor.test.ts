// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import TracksideApEngineeringEditor from './TracksideApEngineeringEditor.vue'

const detail = vi.hoisted(() => vi.fn())
vi.mock('../../api/acManagement', () => ({ getAcApDetail: detail }))
vi.mock('../ac-management/stationPagination', () => ({ listAllStations: async () => [] }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }), useRouter: () => ({}) }))

describe('rail AP optical endpoints', () => {
  it.each([
    ['device_optical_modules', '-18.5 dBm', '2026-12-08 13:00', '正常'],
    ['neighbor_rx_power', '-18.5 dBm', '原端口采集时间未知', '历史端口读数'],
    ['', '—', '—', '尚未采集'],
  ])('renders independent evidence for %s', async (source, power, time, status) => {
    detail.mockResolvedValue({
      ap: { id: 'ap-1', name: 'AP 1' },
      optical: {
        rx_power: '', ap_rx_status: 'no_data', ap_collected_at: '',
        switch_rx_power: '-18.5', switch_collected_at: source === 'neighbor_rx_power' ? '' : '2026-12-08 13:00',
        switch_rx_source: source, switch_rx_status: 'normal', source_switch: 'Switch 1', source_interface: 'GE1/0/1',
      },
    })
    const wrapper = shallowMount(TracksideApEngineeringEditor, {
      props: { apId: 'ap-1' },
      global: { stubs: {
        ElDialog: { template: '<section><slot /></section>' }, ElForm: true, ElFormItem: true,
        ElSelect: true, ElButton: true, ElOption: true, ElInput: true, ElAlert: true,
      }, directives: { loading: {} } },
    })
    await flushPromises()
    const [ap, sw] = wrapper.findAll('tbody tr')
    expect(ap.findAll('td').map(cell => cell.text())).toEqual(['--', '—', '光诊断未采集'])
    expect(sw.findAll('td').map(cell => cell.text())).toEqual([power, time, status])
    wrapper.unmount()
  })
})
