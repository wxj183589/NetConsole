// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { getVehicleQualityHistoryReport } from '../../api/vehicleQualityHistory'
import { startVehicleQualityHistoryExport } from '../../api/vehicleQualityHistory'
import VehicleQualityHistoryReport from './VehicleQualityHistoryReport.vue'

const exportMocks = vi.hoisted(() => ({ submit: vi.fn(), hasActive: vi.fn(() => false) }))
vi.mock('../../api/vehicleQualityHistory', () => ({ getVehicleQualityHistoryReport: vi.fn(), startVehicleQualityHistoryExport: vi.fn() }))
vi.mock('../../composables/useUserSelectedExport', () => ({ useUserSelectedExport: () => ({
  submitExportAfterDestinationSelected: exportMocks.submit, hasActiveExportAction: exportMocks.hasActive,
}) }))
vi.mock('../../features', () => ({ isFeatureEnabled: () => true, isFeatureVisible: () => true }))
const getReport = vi.mocked(getVehicleQualityHistoryReport)
const startExport = vi.mocked(startVehicleQualityHistoryExport)
const result = { schema: 'ground_vehicle_quality_v2' as const, site_id: '41', start: '2026-12-25T00:00:00Z', end: '2026-12-26T00:00:00Z',
  grain: 'hour' as const, time_zone: 'UTC', filters: {}, totals: { success: 8, loss: 2, timeout: 0, collector_error: 0, warmup: 0,
    not_run: 0, probe_total: 10, loss_rate: 0.2, rtt_count: 8, rtt_avg_ms: 19, rtt_p95_ms: 31, rtt_min_ms: 8, rtt_max_ms: 31 },
  unlocated_probes: 1, unlocated_ratio: 0.1, mean_train_loss_rate: 0.2, max_train_loss_rate: 0.2, trains_with_loss: 1,
  location_evidence: { located_probes: 9, unlocated_probes: 1, has_unlocated: true }, page: 1, page_size: 100, total_rows: 1,
  has_more: false, rows: [{ bucket: '2026-12-25T10:00+00:00',
    train_id: 'train-1', mr_id: 'mr-1', target_ip: '192.0.2.1', mr_role: 'CT', direction: 'up', station_id: 'station-1',
    section_id: 'section-1', position_quality: 'EXACT', source: 'fast_ping', success: 8, loss: 2, timeout: 0,
    collector_error: 0, warmup: 0, not_run: 0, probe_total: 10, loss_rate: 0.2, rtt_count: 8, rtt_avg_ms: 19,
    rtt_p95_ms: 31, rtt_min_ms: 8, rtt_max_ms: 31 }] }
const stubs = { 'el-date-picker': true, 'el-select': true, 'el-option': true, 'el-input': true,
  'el-button': { props: ['disabled'], template: `<button :disabled="disabled" @click="$emit('click')"><slot /></button>` },
  'el-table': { props: ['data'], template: '<div data-testid="reported-rows"><span v-for="row in data" :key="row.train_id">{{ row.train_id }}</span><slot /></div>' }, 'el-table-column': true }
afterEach(() => vi.resetAllMocks())

it('exports the current report scope through the user-selected Export Process', async () => {
  getReport.mockResolvedValue(result)
  startExport.mockResolvedValue({ task_id: 'export-1' } as never)
  exportMocks.submit.mockImplementation(async options => options.submit())
  const wrapper = mount(VehicleQualityHistoryReport, { props: { siteId: '41' }, global: { stubs } })
  await flushPromises()
  await wrapper.get('[data-testid="vehicle-quality-history-export"]').trigger('click')
  await flushPromises()
  expect(exportMocks.submit).toHaveBeenCalledWith(expect.objectContaining({
    action: 'rail.vehicle_quality_history', taskId: expect.any(Function),
  }))
  expect(startExport).toHaveBeenCalledWith(expect.objectContaining({
    siteId: '41', grain: 'hour', timeZone: 'UTC',
    filters: { train_id: '', mr_id: '', mr_role: '', section_id: '' },
  }))
  wrapper.unmount()
})

it('shows reported vehicle/MR facts and keeps the values explicitly unscored', async () => {
  getReport.mockResolvedValue(result)
  const wrapper = mount(VehicleQualityHistoryReport, { props: { siteId: '41' }, global: { stubs } })
  await flushPromises()
  expect(getReport).toHaveBeenCalledWith(expect.objectContaining({ siteId: '41', grain: 'hour', timeZone: 'UTC' }), expect.any(AbortSignal))
  expect(wrapper.text()).toContain('探测数')
  expect(wrapper.text()).toContain('丢失占比')
  expect(wrapper.text()).toContain('不构成车辆质量评分')
  expect(wrapper.get('[data-testid="reported-rows"]').text()).toContain('train-1')
  wrapper.unmount()
})

it('loads the next bounded page while retaining the aggregate totals', async () => {
  getReport.mockImplementation(async query => ({ ...result, page: query.page ?? 1, total_rows: 101, has_more: query.page !== 2 }))
  const wrapper = mount(VehicleQualityHistoryReport, { props: { siteId: '41' }, global: { stubs } })
  await flushPromises()
  expect(wrapper.text()).toContain('第 1 / 2 页，共 101 组')
  await wrapper.get('.history-pages button:last-child').trigger('click')
  await flushPromises()
  expect(getReport.mock.calls[1][0]).toMatchObject({ siteId: '41', page: 2, pageSize: 100 })
  expect(wrapper.text()).toContain('第 2 / 2 页，共 101 组')
  expect(wrapper.text()).toContain('探测数')
  wrapper.unmount()
})

it('aborts the prior site query and reloads under the new site', async () => {
  const signals: AbortSignal[] = []
  getReport.mockImplementation((_query, signal) => { if (signal) signals.push(signal); return new Promise(() => undefined) })
  const wrapper = mount(VehicleQualityHistoryReport, { props: { siteId: '41' }, global: { stubs } })
  await flushPromises()
  await wrapper.setProps({ siteId: '42' })
  await flushPromises()
  expect(signals[0].aborted).toBe(true)
  expect(getReport.mock.calls[1][0]).toMatchObject({ siteId: '42' })
  wrapper.unmount()
})
