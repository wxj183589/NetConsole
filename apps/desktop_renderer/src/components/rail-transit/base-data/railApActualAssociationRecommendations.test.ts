import { describe, expect, it } from 'vitest'
import type { StationApResource } from '../../../api/railInfrastructure'
import type { PublishedDesignPoint } from '../../../api/railApDesignAssociation'
import { recommendActualApAssociations } from './railApActualAssociationRecommendations'

const ap = (changes: Partial<StationApResource> = {}): StationApResource => ({
  row_id: 'row-1', ap_identity_entity_id: 'identity-1', ap_uuid: 'ap-1', ap_name: 'FIT-AP-01',
  ap_mac: '00:11:22:33:44:55', serial_number: 'SN-1', model: 'WA', switch_device_uuid: 'sw-1',
  switch_name: 'SW-1', interface_name: 'GE1/0/1', link_status: 'UP', recognition_status: 'identified',
  physical_station_uid: 'station-1', physical_station_id: 'station-1', physical_station_name: '车站A',
  physical_station_source: 'switch_lldp_exact', station_affiliation_status: 'confirmed', station_affiliation_reason: '',
  mileage: { raw: 'K1+000', normalized: 'K1+000', meters: 1000, line_type: 'K', valid: true, error: '' },
  assignment: { ap_identity_entity_id: 'identity-1', station_uid: 'station-1', station_name: '车站A', direction: 'up', section_uid: 'section-1', section_name: '区间1', area_type: 'section', updated_at: '' },
  ...changes,
})
const point = (id: string, changes: Partial<PublishedDesignPoint['point']> = {}, item: Partial<PublishedDesignPoint> = {}): PublishedDesignPoint => ({
  project_id: 'project-1', version_id: 'version-1', version_number: 1, from_station_uid: 'station-1', to_station_uid: 'station-2',
  owner_station_uid: 'station-1', owner_station_name: '车站A', association: null,
  point: { id, code: id, side: 'left', direction: 'up', mileage_m: 1000, continuous_m: 0, station_id: 'station-1', owner_station_id: 'station-1', interval_id: 'section-1', source: 'manual', locked: false, active: true, remark: '', ...changes },
  ...item,
})
describe('actual AP association recommendations', () => {
  it('ranks exact engineering evidence without writing an association', () => {
    const apValue = ap()
    const candidates = recommendActualApAssociations(apValue, [point('FIT-AP-01'), point('other', { mileage_m: 1400 })], 'station-1')
    expect(candidates[0]).toMatchObject({ level: 'high', score: 100 })
    expect(candidates[0]?.evidence).toContain('实际 AP 名称与设计点编号精确匹配（规范化）')
    expect(apValue.assignment?.section_uid).toBe('section-1')
  })

  it('reports occupied points and direction mismatches as conflicts', () => {
    const candidate = recommendActualApAssociations(ap({ ap_name: 'Other', assignment: { ...ap().assignment!, direction: 'down' } }), [point('P1', { direction: 'up' }, { association: { id: 'link-1', ap_uuid: 'other-ap', point_id: 'P1', version_id: 'version-1', status: 'ACTIVE', review_required: false } })], 'station-1')[0]
    expect(candidate?.level).toBe('conflict')
    expect(candidate?.conflicts.join(' ')).toContain('另一台实际 AP')
    expect(candidate?.conflicts.join(' ')).toContain('工程方向冲突')
  })

  it('uses the configurable odd/even rule only as supporting evidence', () => {
    const candidate = recommendActualApAssociations(ap({ ap_name: 'Unmatched', interface_name: 'GE1/0/3', assignment: null }), [point('P1', { direction: 'up', mileage_m: null, interval_id: '' })], 'station-1', { enabled: true, odd: 'up', even: 'down' })[0]
    expect(candidate?.evidence).toContain('端口单双号规则支持上行')
    expect(candidate?.level).toBe('low')
  })
})
