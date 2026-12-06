import { describe, expect, it } from 'vitest'
import type { RailDesignData, RailDesignEngineeringPreview, RailDesignPoint } from '../../api/railApDesign'
import { applyAutoAssociation, previewAutoAssociation } from './railApDesignAutoAssociation'

const point = (id: string, changes: Partial<RailDesignPoint> = {}): RailDesignPoint => ({
  id, code: id, side: 'left', direction: 'down', mileage_m: 1100, continuous_m: 100,
  station_id: '', owner_station_id: '', interval_id: '', source: 'manual', locked: false, active: true, remark: '', ...changes,
})

describe('AP engineering association preview', () => {
  it('associates terminal points, preserves manual locks, and reports conflicts without changing source', () => {
    const data = { points: [
      point('match'), point('locked', { locked: true }), point('conflict', { owner_station_id: 'other' }),
      point('missing', { mileage_m: null }), point('explicit', { interval_id: 'formal', interval_source: 'formal' }),
    ] } as RailDesignData
    const projection = { alignments: { left: {
      length_m: 1500, direction: 'down',
      intervals: [{ id: 'terminal', name: '端接', from_id: 'st1', to_id: 'design-endpoint:left:low', start_m: 0, end_m: 300, boundary_source: 'station_boundary' }],
      ownership_segments: [{ start_m: 0, end_m: 300, owner_station_id: 'st1', source: 'terminal_adjacent' }],
      points: data.points.filter(item => item.id !== 'missing').map(item => ({ id: item.id, position_m: 100, interval_id: 'terminal' })),
    } } } as RailDesignEngineeringPreview
    const preview = previewAutoAssociation(data, projection)
    expect(preview.counts).toMatchObject({ matched: 1, conflict: 1, missing_mileage: 1, protected: 2 })
    expect(data.points[0]?.interval_id).toBe('')
    const updated = applyAutoAssociation(data, preview)
    expect(updated[0]).toMatchObject({ interval_id: 'terminal', owner_station_id: 'st1', interval_source: 'design_geometry' })
    expect(updated.slice(1)).toEqual(data.points.slice(1))
    expect(previewAutoAssociation({ ...data, points: updated }, projection).counts.matched).toBe(0)
  })

  it('keeps station-center spans pending when surveyed station edges are absent', () => {
    const data = { points: [point('reference')] } as RailDesignData
    const projection = { alignments: { left: {
      length_m: 1500, direction: 'down',
      intervals: [{ id: 'reference', name: '参考', from_id: 'st1', to_id: 'st2', start_m: 0, end_m: 300, boundary_source: 'station_center_reference' }],
      points: [{ id: 'reference', position_m: 100 }],
    } } } as RailDesignEngineeringPreview
    const preview = previewAutoAssociation(data, projection)
    expect(preview.counts).toMatchObject({ matched: 0, pending: 1 })
    expect(applyAutoAssociation(data, preview)).toEqual(data.points)
  })
  it('can confirm a design interval from station-center geometry when the documented AP owner agrees', () => {
    const data = { points: [point('owned', { owner_station_id: 'st1' }),
      point('wrong', { owner_station_id: 'st3' })] } as RailDesignData
    const projection = { alignments: { left: {
      length_m: 1500, direction: 'down',
      intervals: [{ id: 'reference', name: '参考', from_id: 'st1', to_id: 'st2', start_m: 0, end_m: 300, boundary_source: 'station_center_reference' }],
      points: data.points.map(item => ({ id: item.id, position_m: 100 })),
    } } } as RailDesignEngineeringPreview
    const preview = previewAutoAssociation(data, projection)
    expect(preview.counts).toMatchObject({ matched: 1, conflict: 1 })
    expect(applyAutoAssociation(data, preview)[0]?.interval_id).toBe('reference')
  })
  it('preserves imported station-chainage relationships with matching endpoints', () => {
    const imported = point('imported', { owner_station_id: 'st1', interval_id: 'workbook-id',
      interval_source: 'workbook_station_chainage', from_station_id: 'st1', to_station_id: 'st2' })
    const data = { points: [imported] } as RailDesignData
    const projection = { alignments: { left: {
      length_m: 1500, direction: 'down',
      intervals: [{ id: 'derived-id', name: '设计区间', from_id: 'st2', to_id: 'st1',
        start_m: 0, end_m: 300, boundary_source: 'station_center_reference' }],
      points: [{ id: imported.id, position_m: 100 }],
    } } } as RailDesignEngineeringPreview
    const preview = previewAutoAssociation(data, projection)
    expect(preview.counts).toMatchObject({ matched: 0, unchanged: 1 })
    expect(preview.existing).toBe(1)
    expect(applyAutoAssociation(data, preview)).toEqual(data.points)
  })
})
