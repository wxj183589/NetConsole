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

it('uses the backend total for native history pagination', async () => {
  const train = { train_id: 'alpha', train_name: 'alpha', ct: { endpoint: 'CT' }, tc: { endpoint: 'TC' } }
  api.listVehicleMrOnline.mockResolvedValue({ site_id: 'demo', items: [train] })
  api.getVehicleMrOnlineDetail.mockResolvedValue(train)
  api.listVehicleMrEvents.mockResolvedValue({ items: [{ id: 1 }], total: 201, page: 1, page_size: 100 })
  const w = shallowMount(View, { global: {
    config: { warnHandler: () => {} },
    stubs: { NcFloatingWindow: { template: '<div><slot /></div>' }, VehicleHistorySignalEvidence: false },
  } })
  await flushPromises()
  w.findAllComponents({ name: 'NcDataTable' })[0].vm.$emit('row-dblclick', train)
  await flushPromises()
  expect(w.find('.history-pagination').exists()).toBe(true)
  expect(w.text()).toContain('当前第 1 页，共 201 条历史记录')
  expect(api.listVehicleMrEvents).toHaveBeenLastCalledWith('alpha', expect.objectContaining({ page: 1, page_size: 100 }))
  w.unmount()
})

it('keeps history evidence when detail or a later history retry fails', async () => {
  const train = { train_id: 'alpha', train_name: 'alpha', ct: { endpoint: 'CT' }, tc: { endpoint: 'TC' } }
  api.listVehicleMrOnline.mockResolvedValue({ site_id: 'demo', items: [train] })
  api.getVehicleMrOnlineDetail.mockRejectedValue(new Error('detail unavailable'))
  api.listVehicleMrEvents
    .mockResolvedValueOnce({ items: [{ id: 1, car_end_label: 'TC1', rssi: 42 }], total: 1, page: 1, page_size: 100 })
    .mockRejectedValueOnce(new Error('history unavailable'))
  const w = shallowMount(View, { global: {
    config: { warnHandler: () => {} },
    stubs: { NcFloatingWindow: { template: '<div><slot /></div>' }, VehicleHistorySignalEvidence: false },
  } })
  await flushPromises()
  const list = w.findAllComponents({ name: 'NcDataTable' })[0]
  list.vm.$emit('row-dblclick', train)
  await flushPromises()
  const history = w.findAllComponents({ name: 'NcDataTable' }).find(t => t.props('tableId') === 'rail-vehicle-mr-online-history')
  expect(history?.props('data')).toEqual([{ id: 1, car_end_label: 'TC1', rssi: 42 }])
  list.vm.$emit('row-dblclick', train)
  await flushPromises()
  expect(history?.props('data')).toEqual([{ id: 1, car_end_label: 'TC1', rssi: 42 }])
  w.unmount()
})
