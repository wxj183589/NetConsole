import type { RailDesignData, RailDesignEngineeringPreview, RailDesignPoint } from '../../api/railApDesign'

export interface AssociationCandidate {
  point: RailDesignPoint
  next: RailDesignPoint
  intervalName: string
  reason: 'matched' | 'pending' | 'conflict' | 'missing_mileage' | 'protected' | 'unchanged'
}

export interface AssociationPreview {
  rows: AssociationCandidate[]
  counts: Record<AssociationCandidate['reason'], number>
  confirmed: number
  existing: number
  unlinked: number
}

export function previewAutoAssociation(data: RailDesignData, projection: RailDesignEngineeringPreview): AssociationPreview {
  const rows: AssociationCandidate[] = []
  const counts: AssociationPreview['counts'] = {
    matched: 0, pending: 0, conflict: 0, missing_mileage: 0, protected: 0, unchanged: 0,
  }
  let confirmed = 0
  let existing = 0
  for (const point of data.points) {
    if (point.active === false || point.auxiliary_id || (point.side !== 'left' && point.side !== 'right')) continue
    const axis = projection.alignments[point.side]
    const mapped = axis?.points.find(item => item.id === point.id)
    const interval = axis?.intervals.find((item, index) => mapped
      && item.start_m <= mapped.position_m
      && (mapped.position_m < item.end_m || index === axis.intervals.length - 1 && mapped.position_m === item.end_m))
    let reason: AssociationCandidate['reason'] = 'unchanged'
    let next = point
    const alreadyAssociated = Boolean(point.interval_id)
    if (alreadyAssociated) existing++
    if (point.locked || point.interval_id && ['manual', 'formal', 'physical'].includes(point.interval_source || '')) confirmed++
    if (point.locked || point.interval_source === 'manual' || point.interval_source === 'unassigned_manual'
      || point.interval_id && !['design_geometry', 'workbook_station_chainage'].includes(point.interval_source || '')) {
      reason = 'protected'
    } else if (point.mileage_m == null) {
      reason = 'missing_mileage'
    } else if (!axis || point.direction !== axis.direction || !mapped || !interval
      || (interval.boundary_source !== 'station_boundary' && !point.owner_station_id)) {
      reason = 'pending'
    } else {
      const stationIds = [interval.from_id, interval.to_id].filter(id => !id.startsWith('design-endpoint:'))
      const importedEndpoints = [point.from_station_id, point.to_station_id].filter((id): id is string => Boolean(id))
      const alreadyDerived = point.interval_source === 'design_geometry' && point.interval_id === interval.id
      if (point.owner_station_id && !stationIds.includes(point.owner_station_id)
        || point.interval_id && point.interval_source === 'workbook_station_chainage'
          && importedEndpoints.some(id => !stationIds.includes(id))) {
        reason = 'conflict'
      } else {
        const owner = axis.ownership_segments?.find(segment => segment.owner_station_id
          && segment.start_m <= mapped.position_m && (mapped.position_m < segment.end_m
            || mapped.position_m === axis.length_m && mapped.position_m === segment.end_m))?.owner_station_id || ''
        const ownerStationId = point.owner_station_id || owner
        next = { ...point, interval_id: interval.id, interval_source: 'design_geometry',
          from_station_id: stationIds[0] || '', to_station_id: stationIds[1] || '',
          owner_station_id: ownerStationId, station_id: point.station_id || ownerStationId }
        reason = alreadyDerived || point.interval_id && point.interval_source === 'workbook_station_chainage'
          && importedEndpoints.length > 0 && importedEndpoints.every(id => stationIds.includes(id))
          ? 'unchanged'
          : next.interval_id !== point.interval_id || next.interval_source !== point.interval_source
            || next.owner_station_id !== point.owner_station_id || next.from_station_id !== point.from_station_id
            || next.to_station_id !== point.to_station_id || next.station_id !== point.station_id ? 'matched' : 'unchanged'
      }
    }
    counts[reason]++
    rows.push({ point, next: reason === 'unchanged' ? point : next, intervalName: interval?.name || '', reason })
  }
  return { rows, counts, confirmed, existing, unlinked: rows.filter(row => !row.next.interval_id).length }
}

export function applyAutoAssociation(data: RailDesignData, preview: AssociationPreview): RailDesignPoint[] {
  const changes = new Map(preview.rows.filter(row => row.reason === 'matched').map(row => [row.point.id, row.next]))
  return data.points.map(point => changes.get(point.id) || point)
}
