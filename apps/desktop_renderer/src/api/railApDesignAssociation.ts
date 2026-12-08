import { apiRequest } from './client'
import type { RailDesignPoint } from './railApDesign'
import type { Section } from '../types/railTransitBaseData'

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
  formal_interval_status?: 'CONFIRMED' | 'RESOLVED' | 'MISSING_SOURCE' | 'AMBIGUOUS' | 'UNLINKED' | 'REVIEW_REQUIRED'
  formal_interval_candidates?: Section[]
  formal_section_uid?: string
  formal_section_name?: string
  formal_start_station?: string
  formal_end_station?: string
  association: DesignAssociation | null
  association_device_missing?: boolean
}

export interface DesignAssociationHistory {
  current: DesignAssociation | null
  history: { action: DesignAssociationAction; before: DesignAssociation | null; after: DesignAssociation | null;
    created_at: string; actor: string; reason: string; design_snapshot?: DesignAssociationSnapshot | null;
    before_design_snapshot?: DesignAssociationSnapshot | null }[]
}
export interface DesignAssociationSnapshot extends Partial<RailDesignPoint> {
  formal_interval_uid?: string
  formal_interval_name?: string
  formal_start_station?: string
  formal_end_station?: string
  formal_endpoint_uids?: string[]
  interval_migration?: { from_uid: string; to_uid: string; evidence: string }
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
  migration?: { fromUid: string; toUid: string; evidence: string },
): Promise<DesignAssociationHistory> {
  return apiRequest(associationPath(siteId, apUuid), {
    method: 'POST',
    body: JSON.stringify({
      action, explicit_confirmation: true, point_id: point?.point.id || '',
      expected_association_id: current?.id || '', expected_published_version_id: point?.version_id || '',
      reason, expected_replaced_association_id: expectedReplacedAssociationId, station_uid: stationUid,
      migration_from_uid: migration?.fromUid, migration_to_uid: migration?.toUid, migration_evidence: migration?.evidence,
    }),
  })
}

export function changeDesignAssociationBatch(
  siteId: string, stationUid: string, rows: { apUuid: string; current?: DesignAssociation | null; point?: PublishedDesignPoint;
    sync?: boolean; migration?: { fromUid: string; toUid: string; evidence: string } }[],
  reason: string,
): Promise<DesignAssociationHistory[]> {
  return apiRequest(`${root}/association-batches?${new URLSearchParams({ site_id: siteId })}`, {
    method: 'POST',
    body: JSON.stringify({ station_uid: stationUid, items: rows.map(({ apUuid, current, point, sync, migration }) => ({
      ap_uuid: apUuid, action: sync ? 'replace' : point ? 'link' : 'unlink', explicit_confirmation: true, reason,
      migration_from_uid: migration?.fromUid, migration_to_uid: migration?.toUid, migration_evidence: migration?.evidence,
      point_id: point?.point.id || '', expected_published_version_id: point?.version_id || '',
      expected_association_id: current?.id || '',
    })) }),
  })
}
