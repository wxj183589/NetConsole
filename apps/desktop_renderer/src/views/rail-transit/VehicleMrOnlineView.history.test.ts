// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import View from './VehicleMrOnlineView.vue'
import Evidence from '../../components/rail-transit/VehicleHistorySignalEvidence.vue'

const api = vi.hoisted(() => ({
  listVehicleMrOnline: vi.fn(), getVehicleMrOnlineDetail: vi.fn(), listVehicleMrEvents: vi.fn(),
  listVehicleMrControllers: vi.fn(async () => []), listVehicleMrMappings: vi.fn(async () => []),
  recoverVehicleMrOnlineTasks: vi.fn(async () => []),
}))
vi.mock('../../api/vehicleMrOnline', () => api)
vi.mock('vue-router', () => ({ useRoute: () => ({query: {}}), useRouter: () => ({}) }))
vi.mock('../../composables/useUserSelectedExport', () => ({ useUserSelectedExport: () => ({}) }))
vi.mock('../../components/feedback/useConfirm', () => ({ useConfirm: () => ({}) }))
vi.mock('../../features', () => ({ isFeatureEnabled: () => true }))

it('keeps evidence and history rows on the newest selected train when requests finish out of order', async () => {
  const train = (id: string) => ({ train_id: id, train_name: id, ct: { endpoint: 'CT' }, tc: { endpoint: 'TC' } })
  const a = train('alpha'), b = train('bravo')
  api.listVehicleMrOnline.mockResolvedValue({ site_id: 'demo', items: [a,b] })
  api.getVehicleMrOnlineDetail.mockImplementation(async id => id === 'alpha' ? a : b)
  let finishA!: (v: unknown) => void
  api.listVehicleMrEvents.mockImplementation(id => id === 'alpha' ? new Promise(r => { finishA = r })
    : Promise.resolve({ items: [{car_end_label:'TC2', rssi:0}] }))
  const w = shallowMount(View, { global: {
    config: {warnHandler: () => {}},
    stubs: { NcFloatingWindow: {template: '<div><slot /></div>'}, VehicleHistorySignalEvidence: false },
  } })
  await flushPromises()
  const list = w.findAllComponents({ name: 'NcDataTable' })[0]
  list.vm.$emit('row-dblclick', a); await flushPromises()
  expect(w.findComponent(Evidence).exists()).toBe(false)
  list.vm.$emit('row-dblclick', b); await flushPromises()
  expect(w.getComponent(Evidence).text()).toContain('TC2：1 / 1')
  finishA({items: [{car_end_label:'TC1', rssi:33}]}); await flushPromises()
  expect(w.getComponent(Evidence).text()).toContain('TC1：无记录')
  const history = w.findAllComponents({ name: 'NcDataTable' }).find(t => t.props('tableId') === 'rail-vehicle-mr-online-history')
  expect(history?.props('data')).toEqual([{car_end_label:'TC2', rssi:0}])
  w.unmount()
})

it('warns when the vehicle history query reaches its fixed result cap', async () => {
  const train = { train_id: 'alpha', train_name: 'alpha', ct: { endpoint: 'CT' }, tc: { endpoint: 'TC' } }
  api.listVehicleMrOnline.mockResolvedValue({ site_id: 'demo', items: [train] })
  api.getVehicleMrOnlineDetail.mockResolvedValue(train)
  api.listVehicleMrEvents.mockResolvedValue({ items: Array.from({ length: 1000 }, (_, id) => ({ id })), total: 1000 })
  const w = shallowMount(View, { global: {
    config: { warnHandler: () => {} },
    stubs: {
      NcFloatingWindow: { template: '<div><slot /></div>' }, VehicleHistorySignalEvidence: false,
      'el-alert': { props: ['title'], template: '<div data-testid="vehicle-history-limit-warning">{{ title }}</div>' },
    },
  } })
  await flushPromises()
  w.findAllComponents({ name: 'NcDataTable' })[0].vm.$emit('row-dblclick', train)
  await flushPromises()
  expect(w.get('[data-testid=vehicle-history-limit-warning]').text()).toContain('可能还有更多记录')
  w.unmount()
})
