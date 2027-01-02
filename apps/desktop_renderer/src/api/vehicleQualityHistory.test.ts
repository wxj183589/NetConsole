import { afterEach, expect, it, vi } from 'vitest'
import { apiRequest } from './client'
import { getVehicleQualityHistoryReport, startVehicleQualityHistoryExport } from './vehicleQualityHistory'

vi.mock('./client', () => ({ apiRequest: vi.fn() }))
const request = vi.mocked(apiRequest)
afterEach(() => vi.resetAllMocks())

it('queries the existing report with exact site, interval, grain, and MR filters', async () => {
  request.mockResolvedValue({ schema: 'ground_vehicle_quality_v2', site_id: '41', rows: [], totals: {}, location_evidence: {},
    page: 2, page_size: 25, total_rows: 40, has_more: true })
  const controller = new AbortController()
  await getVehicleQualityHistoryReport({ siteId: '41', start: '2026-12-25T00:00:00.000Z', end: '2026-12-26T00:00:00.000Z',
    grain: 'hour', page: 2, pageSize: 25, filters: { train_id: 'train-1', mr_id: 'mr-1', mr_role: 'CT', section_id: 'section-1' } }, controller.signal)
  const [path, options] = request.mock.calls[0]
  const url = new URL(String(path), 'http://localhost')
  expect(url.pathname).toBe('/api/rail-transit/ground-unattended/history/vehicle-quality')
  expect(Object.fromEntries(url.searchParams)).toEqual({ start: '2026-12-25T00:00:00.000Z', end: '2026-12-26T00:00:00.000Z',
    grain: 'hour', time_zone: 'UTC', page: '2', page_size: '25', train_id: 'train-1', mr_id: 'mr-1', mr_role: 'CT', section_id: 'section-1' })
  expect(options).toMatchObject({ signal: controller.signal, coalesce: false })
})

it('rejects a response from another site', async () => {
  request.mockResolvedValue({ schema: 'ground_vehicle_quality_v2', site_id: '42', rows: [], totals: {}, location_evidence: {},
    page: 1, page_size: 100, total_rows: 0, has_more: false })
  await expect(getVehicleQualityHistoryReport({ siteId: '41', start: 'a', end: 'b', grain: 'hour' }))
    .rejects.toThrow('车辆质量 History 响应范围或格式无效')
})

it('starts an Export Process job with the complete report scope and exact site', async () => {
  request.mockResolvedValue({ task_id: 'export-1' })
  await startVehicleQualityHistoryExport({
    siteId: '41', start: '2026-12-25T00:00:00.000Z', end: '2026-12-26T00:00:00.000Z', grain: 'day',
    filters: { train_id: 'train-1', mr_id: 'mr-1', mr_role: 'CT', section_id: 'section-1' },
  })
  expect(request).toHaveBeenCalledWith(
    '/api/rail-transit/ground-unattended/history/vehicle-quality/export?expected_site=41',
    { method: 'POST', body: JSON.stringify({ start: '2026-12-25T00:00:00.000Z', end: '2026-12-26T00:00:00.000Z',
      grain: 'day', time_zone: 'UTC', train_id: 'train-1', mr_id: 'mr-1', mr_role: 'CT', section_id: 'section-1' }) },
  )
})
