import { apiRequest } from './client'
import type { RailTransitTask } from '../types/railTransitWeb'

export type VehicleQualityGrain = 'total' | 'minute' | 'hour' | 'day' | 'week' | 'month'
export type VehicleQualityHistoryFilters = Partial<Record<'source' | 'line_id' | 'direction' | 'station_id' | 'train_id' | 'mr_id' | 'mr_role' | 'section_id', string>>

export interface VehicleQualityMetrics {
  success: number; loss: number; timeout: number; collector_error: number; warmup: number; not_run: number
  unknown: number; probe_total: number; loss_rate: number | null; rtt_count: number; rtt_avg_ms: number | null
  rtt_p95_ms: number | null; rtt_min_ms: number | null; rtt_max_ms: number | null
}

export interface VehicleQualityHistoryRow extends VehicleQualityMetrics {
  bucket: string; train_id: string; mr_id: string; target_ip: string; mr_role: string; direction: string
  station_id: string; section_id: string; position_quality: string; source: string
}

export interface VehicleQualityHistoryReport {
  schema: 'ground_vehicle_quality_v2'; site_id: string; start: string; end: string; time_zone: string
  grain: VehicleQualityGrain; filters: VehicleQualityHistoryFilters; totals: VehicleQualityMetrics
  unlocated_probes: number; unlocated_ratio: number | null; mean_train_loss_rate: number | null
  max_train_loss_rate: number | null; trains_with_loss: number
  location_evidence: { located_probes: number; unlocated_probes: number; has_unlocated: boolean }
  page: number; page_size: number; total_rows: number; has_more: boolean
  rows: VehicleQualityHistoryRow[]
}

export async function getVehicleQualityHistoryReport(query: {
  siteId: string; start: string; end: string; grain: VehicleQualityGrain; timeZone?: string
  page?: number; pageSize?: number
  filters?: VehicleQualityHistoryFilters
}, signal?: AbortSignal): Promise<VehicleQualityHistoryReport> {
  const params = new URLSearchParams({ start: query.start, end: query.end, grain: query.grain, time_zone: query.timeZone ?? 'UTC',
    page: String(query.page ?? 1), page_size: String(query.pageSize ?? 100) })
  for (const [key, value] of Object.entries(query.filters ?? {})) if (value) params.set(key, value)
  const report = await apiRequest<VehicleQualityHistoryReport>(
    '/api/rail-transit/ground-unattended/history/vehicle-quality?' + params,
    signal ? { signal, coalesce: false } : { coalesce: false },
  )
  if (!report || report.schema !== 'ground_vehicle_quality_v2' || String(report.site_id) !== query.siteId
    || !Array.isArray(report.rows) || !report.totals || !report.location_evidence
    || report.page !== (query.page ?? 1) || report.page_size !== (query.pageSize ?? 100)
    || !Number.isInteger(report.total_rows) || report.total_rows < report.rows.length
    || report.rows.length > report.page_size || typeof report.has_more !== 'boolean') {
    throw new Error('车辆质量 History 响应范围或格式无效')
  }
  return report
}

export function startVehicleQualityHistoryExport(query: {
  siteId: string; start: string; end: string; grain: VehicleQualityGrain; timeZone?: string
  filters?: VehicleQualityHistoryFilters
}): Promise<RailTransitTask> {
  const body: Record<string, string> = {
    start: query.start, end: query.end, grain: query.grain, time_zone: query.timeZone ?? 'UTC',
  }
  for (const [key, value] of Object.entries(query.filters ?? {})) if (value) body[key] = value
  return apiRequest<RailTransitTask>('/api/rail-transit/ground-unattended/history/vehicle-quality/export?expected_site=' +
    encodeURIComponent(query.siteId), { method: 'POST', body: JSON.stringify(body) })
}
