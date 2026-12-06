// @vitest-environment happy-dom

import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type { ApDirection, InfrastructureNode, StationApResource } from '../../../api/railInfrastructure'
import type { PublishedDesignPoint } from '../../../api/railApDesignAssociation'
import type { Section } from '../../../types/railTransitBaseData'
import RailDualTrackMap from './RailDualTrackMap.vue'
import StationDualTrackApLayout from './StationDualTrackApLayout.vue'
import mapSource from './RailDualTrackMap.vue?raw'
import { buildRailMapPresentation } from './railMapPresentation'
import { buildStationDualTrackLayout, resolveStationTrackSides } from './stationDualTrackApPresentation'

function station(uid: string, code: string, order: number | null, mileage: number | null): InfrastructureNode {
  return {
    uid, code, name: `${code}站`, kind: 'station', source: 'engineering', aliases: [], projects: [], devices: [],
    sections: [], ac_service_stations: [], station: {
      id: uid, node_uid: uid, name: `${code}站`, code, line_name: '测试线', sort_order: order, ap_count: 0,
      section_count: 0, mileage_min: null, mileage_max: null, remark: '', source_station_value: '',
      source_station_key: '', source_order_text: '', source_order: null, canonical_station_name: `${code}站`,
      node_type: 'station', path_code: 'MAIN', participates_in_direction: true, structure_type: 'unknown',
      platform_layout: 'unknown', center_mileage_text: mileage == null ? '' : String(mileage), center_mileage_m: mileage,
      is_line_terminal: false, is_service_terminal: false, turnback_capable: false, turnback_type: 'none',
      track_facilities: [], turnback_direction: 'none', terminal_extension_enabled: false,
      terminal_endpoint_label: '', terminal_extension_distance_m: null, terminal_endpoint_mileage_text: '',
      enabled: true, source_kind: 'manual', source_device_count: 0, source_sync_status: 'manual', source_last_seen_at: '',
    },
  }
}

function section(id: string, intervalUid: string, role: 'increasing' | 'decreasing', left: string, right: string): Section {
  const increasing = role === 'increasing'
  return {
    id, interval_uid: intervalUid, name: `${left}-${right}-${role}`, section_code: id,
    section_kind: 'between_stations', path_code: 'MAIN', direction_role: role, engineering_area_type: 'mainline',
    line_direction: increasing ? '上行' : '下行', start_node_type: 'station',
    start_node_uid: increasing ? left : right, start_station: increasing ? left : right,
    end_node_type: 'station', end_node_uid: increasing ? right : left, end_station: increasing ? right : left,
    line_side: increasing ? '右线' : '左线', auto_generated: false, generation_key: '', manual_override_fields: [],
    section_mileage_start_m: null, section_mileage_end_m: null, section_mileage_open_end: false,
    section_mileage_source: 'manual', enabled: true, source_kind: 'manual', ap_count: 0,
    mileage_min: null, mileage_max: null, remark: '',
  }
}

function intervalNode(uid: string, sections: Section[]): InfrastructureNode {
  return {
    uid, code: '', name: uid, kind: 'section', source: 'engineering', station: null, aliases: [], projects: [],
    devices: [], sections, ac_service_stations: [],
  }
}

function interval(uid: string, left: string, right: string): Section[] {
  return [section(`${uid}-up`, uid, 'increasing', left, right), section(`${uid}-down`, uid, 'decreasing', left, right)]
}

function ap(name: string, owner: string, sectionUid: string, direction: ApDirection, meters: number | null): StationApResource {
  return {
    row_id: name, ap_identity_entity_id: name, ap_uuid: name, ap_name: name,
    ap_mac: '', serial_number: '', model: '', switch_device_uuid: 'switch', switch_name: 'SW',
    interface_name: '', link_status: 'UP', recognition_status: 'identified',
    physical_station_uid: 'b', physical_station_id: 'b', physical_station_name: '车站B',
    physical_station_source: 'switch_lldp_exact', station_affiliation_status: 'confirmed', station_affiliation_reason: '',
    assignment: {
      ap_identity_entity_id: name, station_uid: owner, station_name: owner, section_uid: sectionUid,
      section_name: '', direction, area_type: 'section', updated_at: '',
    },
    mileage: meters == null ? null : {
      raw: '', normalized: `K${meters}`, meters, line_type: '', valid: true, error: '',
    },
  }
}

function workbookPoint(
  id: string, intervalId: string, from: string, to: string, direction: 'up' | 'down', chainage: number,
): PublishedDesignPoint {
  return {
    project_id: 'p', version_id: 'v', version_number: 1, association: null,
    from_station_uid: from, to_station_uid: to, owner_station_uid: from, owner_station_name: from,
    point: {
      id, code: id, side: direction === 'up' ? 'right' : 'left', direction, mileage_m: chainage,
      continuous_m: chainage, station_id: from, owner_station_id: from, interval_id: intervalId,
      interval_source: 'workbook_station_chainage', source: 'import', locked: false, active: true, remark: '',
    },
  }
}

describe('station dual-track AP layout', () => {
  const a = station('a', '925', 1, 1000)
  const b = station('b', '926', 2, 2000)
  const c = station('c', '927', 3, 3000)
  const left = intervalNode('ab', interval('ab', 'a', 'b'))
  const right = intervalNode('bc', interval('bc', 'b', 'c'))

  it('uses the two adjacent physical intervals and separates contiguous engineering owners by actual chainage', () => {
    const nodes = [c, a, right, b, left, station('d', '928', 4, 4000)]
    const local = [ap('AP02', 'b', 'ab-up', 'up', 1600), ap('AP03', 'b', 'ab-up', 'up', 1800)]
    const adjacent = [
      ap('AP04', 'a', 'ab-up', 'up', 1900), ap('AP01', 'a', 'ab-up', 'up', 1200),
      ap('AP05', 'b', 'bc-down', 'down', 2100), ap('AP06', 'c', 'bc-down', 'down', 2700),
      ap('AP07', 'c', 'other-down', 'down', 3500), local[0]!,
    ]
    const model = buildStationDualTrackLayout(nodes, b, resolveStationTrackSides(nodes, b), local, adjacent)
    expect(model.anchors.map(item => [item.uid, item.active])).toEqual([['a', false], ['b', true], ['c', false]])
    expect(model.intervals.map(item => item.uid)).toEqual(['ab', 'bc'])
    expect(model.intervals[0].tracks.up.map(run => [run.ownerUid, run.points.map(point => point.ap?.ap_name)])).toEqual([
      ['a', ['AP01']], ['b', ['AP02', 'AP03']], ['a', ['AP04']],
    ])
    expect(model.intervals[1].tracks.down.map(run => [run.ownerUid, run.points[0]?.mileageM])).toEqual([
      ['b', 2100], ['c', 2700],
    ])
    expect(model.pending).toEqual([])
  })

  it('shows a line endpoint and keeps missing or special AP arrangements off the tracks', () => {
    const nodes = [a, b, left]
    const special = ap('yard', 'a', 'ab-up', 'not_applicable', 1200)
    special.assignment!.area_type = 'stabling'
    const model = buildStationDualTrackLayout(nodes, a, resolveStationTrackSides(nodes, a), [
      ap('no-mileage', 'a', 'ab-up', 'up', null),
      ap('no-direction', 'a', 'ab-up', 'unspecified', 1500),
      ap('wrong-direction', 'a', 'ab-up', 'down', 1550),
      ap('unknown-owner', 'missing', 'ab-up', 'up', 1600),
      ap('no-interval', 'a', '', 'up', 1700), special,
    ], [])
    expect(model.anchors.map(item => item.kind)).toEqual(['endpoint', 'station', 'station'])
    expect(model.intervals.map(item => item.uid)).toEqual(['', 'ab'])
    expect(model.intervals[1].tracks).toEqual({ up: [], down: [] })
    expect(model.intervals[1].pending.map(item => item.reason)).toEqual(['mileage', 'direction', 'direction', 'owner'])
    expect(model.pending.map(item => item.reason)).toEqual(['interval', 'special'])
  })

  it('retains the station anchors when a direction or shared interval identity is missing', () => {
    const nodes = [a, b, c, intervalNode('ab', [left.sections[0]!]), right]
    const model = buildStationDualTrackLayout(nodes, b, resolveStationTrackSides(nodes, b), [ap('AP01', 'a', 'ab-up', 'up', 1200)], [])
    expect(model.anchors.map(item => item.uid)).toEqual(['a', 'b', 'c'])
    expect(model.intervals.map(item => item.uid)).toEqual(['', 'bc'])
    expect(model.pending[0]?.reason).toBe('interval')
  })

  it('only overlays published design points with an exact organization interval mapping', () => {
    const nodes = [a, b, c, left, right]
    const published = {
      project_id: 'p', version_id: 'v', version_number: 1, association: null,
      from_station_uid: 'a', to_station_uid: 'b', owner_station_uid: 'a', owner_station_name: '925站',
      point: {
        id: 'design-a', code: 'YAP925-01', side: 'right', direction: 'up', mileage_m: 1250,
        continuous_m: 250, station_id: 'station-a', owner_station_id: 'station-a', interval_id: 'design-only-id',
        source: 'generated', locked: false, active: true, remark: '',
      },
    } as const
    const detached = { ...published, to_station_uid: 'x', point: { ...published.point, id: 'design-x' } }
    const model = buildStationDualTrackLayout(nodes, b, resolveStationTrackSides(nodes, b), [], [], [published, detached])
    expect(model.intervals[0].tracks.up[0]?.points[0]).toMatchObject({ design: published, mileageM: 1250 })
    expect(model.designPending).toEqual([detached])
  })
  it('keeps multiple actual APs under one formal interval beside its design point', async () => {
    const nodes = [a, b, c, left, right]
    const design = workbookPoint('design-ab', 'design-derived-ab', 'a', 'b', 'down', 1550)
    const actualOne = ap('actual-1', 'a', 'ab-down', 'down', 1500)
    const actualTwo = ap('actual-2', 'a', 'ab-down', 'down', 1600)
    const model = buildStationDualTrackLayout(nodes, b, resolveStationTrackSides(nodes, b),
      [actualOne, actualTwo], [], [design])
    expect(model.intervals[0].uid).toBe('ab')
    expect(model.intervals[0].tracks.down.flatMap(run => run.points).filter(point => point.ap)).toHaveLength(2)
    expect(model.intervals[0].tracks.down.flatMap(run => run.points).filter(point => point.design)).toHaveLength(1)
    const wrapper = mount(StationDualTrackApLayout, { props: { model } })
    await wrapper.get('[data-interval-uid="ab"]').trigger('click')
    const details = wrapper.get('.dual-track-detail').text()
    expect(details).toContain('实际 AP 2')
    expect(details).toContain('设计点位 1')
    expect(details).toContain('差异 +1')
    wrapper.unmount()
  })

  it('shows both published design-derived intervals by exact ordered neighboring station IDs', async () => {
    const nodes = [c, a, b, station('d', '928', 4, 4000)]
    const west = workbookPoint('design-west', 'design-ab', 'a', 'b', 'down', 1650)
    const east = workbookPoint('design-east', 'design-bc', 'b', 'c', 'up', 2450)
    const wrongNeighborhood = workbookPoint('design-other', 'design-bd', 'b', 'd', 'up', 2600)
    const wrongStation = workbookPoint('design-unmapped', 'design-xb', 'bad-a', 'b', 'down', 1500)
    const actual = ap('actual', 'a', 'design-ab', 'down', 1600)
    const model = buildStationDualTrackLayout(nodes, b, resolveStationTrackSides(nodes, b), [actual], [], [
      west, east, wrongNeighborhood, wrongStation,
    ])
    expect(model.intervals.map(({ uid, source, label }) => ({ uid, source, label }))).toEqual([
      { uid: 'design-ab', source: 'workbook_station_chainage', label: '925–926' },
      { uid: 'design-bc', source: 'workbook_station_chainage', label: '926–927' },
    ])
    expect(model.intervals[0].tracks.down[0]?.points[0]?.design).toBe(west)
    expect(model.intervals[1].tracks.up[0]?.points[0]?.design).toBe(east)
    expect(model.designPending).toEqual([wrongNeighborhood, wrongStation])
    expect(model.pending[0]).toMatchObject({ ap: actual, reason: 'interval' })

    const wrapper = mount(StationDualTrackApLayout, { props: { model } })
    const heading = wrapper.get('[data-interval-uid="design-ab"]')
    expect(heading.text()).toContain('设计派生区间')
    expect(heading.attributes('title')).toContain('正式区间待配置')
    await heading.trigger('click')
    expect(wrapper.get('.dual-track-detail').text()).toContain('差异')
    expect(wrapper.get('.dual-track-detail').text()).toContain('设计点位待关联')
    await wrapper.get('[data-track="down"] .dual-track-ap').trigger('click')
    expect(wrapper.emitted('design')).toEqual([[west]])
    wrapper.unmount()
  })

  it('keeps a conflicting derived ID pending and lets formal intervals take precedence', () => {
    const nodes = [a, b, c, right]
    const west = workbookPoint('design-west', 'design-ab', 'a', 'b', 'down', 1650)
    const conflict = workbookPoint('design-conflict', 'design-ab', 'b', 'a', 'down', 1650)
    const east = workbookPoint('design-east', 'design-bc', 'b', 'c', 'up', 2450)
    const wrongFormalId = workbookPoint('design-wrong', 'bc', 'a', 'b', 'down', 1800)
    const model = buildStationDualTrackLayout(nodes, b, resolveStationTrackSides(nodes, b), [], [], [
      west, conflict, east, wrongFormalId,
    ])
    expect(model.intervals.map(({ uid, source }) => ({ uid, source }))).toEqual([
      { uid: '', source: 'pending' }, { uid: 'bc', source: 'formal' },
    ])
    expect(model.intervals[1].tracks.up[0]?.points[0]?.design).toBe(east)
    expect(model.designPending).toEqual([west, conflict, wrongFormalId])
  })
})

describe('rail map presentation', () => {
  it('uses confirmed engineering order for a schematic without creating interval identifiers', () => {
    const nodes = [station('c', '903', 3, null), station('a', '901', 1, null), station('b', '902', 2, null)]
    const before = JSON.stringify(nodes)
    const map = buildRailMapPresentation(nodes)
    expect(map.mode).toBe('schematic')
    expect(map.title).toBe('站序示意 · 正式里程待配置')
    expect(map.stations.map(item => item.uid)).toEqual(['a', 'b', 'c'])
    expect(map.segments.every(item => item.intervalUid === null && !item.confirmed)).toBe(true)
    expect(JSON.stringify(nodes)).toBe(before)
  })

  it('refuses incomplete ordering instead of falling back to response order', () => {
    const map = buildRailMapPresentation([station('a', '901', 1, null), station('c', '903', null, null)])
    expect(map.mode).toBe('unavailable')
    expect(map.stations).toEqual([])
    expect(map.note).toContain('停止绘制')
  })

  it('accepts only a unique continuous numeric station-code sequence as fallback', () => {
    const map = buildRailMapPresentation([station('b', '0902', null, null), station('a', '0901', null, null)])
    expect(map.mode).toBe('schematic')
    expect(map.orderSource).toBe('station_code')
    expect(map.stations.map(item => item.uid)).toEqual(['a', 'b'])
  })

  it('renders a formal map only when mileage and both directions share stable interval ids', () => {
    const nodes = [
      station('c', '903', 3, 3000), station('a', '901', 1, 1000), station('b', '902', 2, 2000),
      intervalNode('ab', interval('interval-ab', 'a', 'b')),
      intervalNode('bc', interval('interval-bc', 'b', 'c')),
    ]
    const map = buildRailMapPresentation(nodes)
    expect(map.mode).toBe('formal')
    expect(map.segments.map(item => item.intervalUid)).toEqual(['interval-ab', 'interval-bc'])
    expect(map.segments[0]!.increasing).toMatchObject({ start_node_uid: 'a', end_node_uid: 'b' })
    expect(map.segments[0]!.decreasing).toMatchObject({ start_node_uid: 'b', end_node_uid: 'a' })
  })

  it('keeps confirmed and pending relationships distinct in partial data', () => {
    const nodes = [
      station('a', '901', 1, null), station('b', '902', 2, null), station('c', '903', 3, null),
      intervalNode('ab', interval('interval-ab', 'a', 'b')),
    ]
    const map = buildRailMapPresentation(nodes)
    expect(map.mode).toBe('mixed')
    expect(map.segments.map(item => item.confirmed)).toEqual([true, false])
    expect(map.segments[1]!.intervalUid).toBeNull()
  })

  it('does not choose between duplicate stable intervals for the same adjacent stations', () => {
    const nodes = [
      station('a', '901', 1, 1000), station('b', '902', 2, 2000),
      intervalNode('ab-1', interval('interval-ab-1', 'a', 'b')),
      intervalNode('ab-2', interval('interval-ab-2', 'a', 'b')),
    ]
    const map = buildRailMapPresentation(nodes)
    expect(map.mode).toBe('mixed')
    expect(map.segments[0]).toMatchObject({ confirmed: false, intervalUid: null })
  })
})

describe('RailDualTrackMap', () => {
  it('keeps down above up with fixed arrows and opens a station from either line', async () => {
    const wrapper = mount(RailDualTrackMap, {
      props: { nodes: [station('b', '902', 2, null), station('a', '901', 1, null)] },
    })
    expect(wrapper.attributes('data-map-mode')).toBe('schematic')
    const rows = wrapper.findAll('.track-row')
    expect(rows[0]!.classes()).toContain('down-track')
    expect(rows[1]!.classes()).toContain('up-track')
    expect(rows[0]!.text()).toMatch(/901.*902/)
    expect(rows[1]!.text()).toMatch(/901.*902/)
    expect(rows[0]!.get('.track-direction').text()).toBe('下行线')
    expect(rows[1]!.get('.track-direction').text()).toBe('上行线')
    expect(rows[0]!.get('.track-direction').findComponent({ name: 'ArrowLeft' }).exists()).toBe(true)
    expect(rows[1]!.get('.track-direction').findComponent({ name: 'ArrowRight' }).exists()).toBe(true)
    expect(rows[0]!.findAll('.track-segment')).toHaveLength(1)
    expect(rows[1]!.findAll('.track-segment')).toHaveLength(1)
    await rows[1]!.find('button').trigger('click')
    expect(wrapper.emitted('station')).toEqual([['a']])
  })

  it('centers direction labels inside each track without a left label column', () => {
    const wrapper = mount(RailDualTrackMap, {
      props: { nodes: [station('b', '902', 2, null), station('a', '901', 1, null)] },
    })
    expect(wrapper.find('.track-label').exists()).toBe(false)
    expect(wrapper.findAll('.track-direction')).toHaveLength(2)
    expect(wrapper.findAll('.track-direction-slot')).toHaveLength(2)
    expect(mapSource).toContain('left:50%')
    expect(mapSource).toContain('width:0')
    expect(mapSource).toContain('flex:0 0 0')
    expect(mapSource).toContain('transform:translateX(-50%)')
    expect(mapSource).not.toContain('position:sticky;left:0')
  })
})
