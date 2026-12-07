import { apiRequest } from './client'
import type { RailDesignPoint } from './railApDesign'

export type DesignAssociationAction = 'link' | 'replace' | 'close' | 'unlink'

export interface DesignAssociation {
  id: string
  ap_uuid: string
  point_id: string
  version_id: string
  status: string
  review_required: boolean
}

export interface PublishedDesignPoint {
  project_id: string
  version_id: string
  version_number: number
  point: RailDesignPoint
  from_station_uid: string
  to_station_uid: string
  owner_station_uid: string
  owner_station_name: string
  physical_interval_label?: string
  formal_interval_uid?: string
  formal_section_uid?: string
  formal_section_name?: string
  association: DesignAssociation | null
}

export interface DesignAssociationHistory {
  current: DesignAssociation | null
  history: { action: DesignAssociationAction; before: DesignAssociation | null; after: DesignAssociation | null;
    created_at: string; actor: string; reason: string; design_snapshot?: DesignAssociationSnapshot | null;
    before_design_snapshot?: Partial<RailDesignPoint> | null }[]
}
export interface DesignAssociationSnapshot extends Partial<RailDesignPoint> {
  formal_interval_uid?: string
  formal_interval_name?: string
}

const root = '/api/rail-transit/ap-design'

export async function publishedDesignPoints(siteId: string, stationUid: string, signal?: AbortSignal): Promise<PublishedDesignPoint[]> {
  const query = new URLSearchParams({ site_id: siteId, station_uid: stationUid })
  const result = await apiRequest<{ items: PublishedDesignPoint[] }>(`${root}/published-points?${query}`, { signal })
  return result.items
}

function associationPath(siteId: string, apUuid: string): string {
  return `${root}/associations/${encodeURIComponent(apUuid)}?${new URLSearchParams({ site_id: siteId })}`
}

export function getDesignAssociation(siteId: string, apUuid: string, signal: AbortSignal): Promise<DesignAssociationHistory> {
  return apiRequest(associationPath(siteId, apUuid), { signal })
}

export function changeDesignAssociation(
  siteId: string, apUuid: string, action: DesignAssociationAction, current: DesignAssociation | null, point?: PublishedDesignPoint,
  reason = '', expectedReplacedAssociationId = '', stationUid = '',
): Promise<DesignAssociationHistory> {
  return apiRequest(associationPath(siteId, apUuid), {
    method: 'POST',
    body: JSON.stringify({
      action, explicit_confirmation: true, point_id: point?.point.id || '',
      expected_association_id: current?.id || '', expected_published_version_id: point?.version_id || '',
      reason, expected_replaced_association_id: expectedReplacedAssociationId, station_uid: stationUid,
    }),
  })
}

export function changeDesignAssociationBatch(
  siteId: string, stationUid: string, rows: { apUuid: string; current?: DesignAssociation | null; point?: PublishedDesignPoint }[],
  reason: string,
): Promise<DesignAssociationHistory[]> {
  return apiRequest(`${root}/association-batches?${new URLSearchParams({ site_id: siteId })}`, {
    method: 'POST',
    body: JSON.stringify({ station_uid: stationUid, items: rows.map(({ apUuid, current, point }) => ({
      ap_uuid: apUuid, action: point ? 'link' : 'unlink', explicit_confirmation: true, reason,
      point_id: point?.point.id || '', expected_published_version_id: point?.version_id || '',
      expected_association_id: current?.id || '',
    })) }),
  })
}
