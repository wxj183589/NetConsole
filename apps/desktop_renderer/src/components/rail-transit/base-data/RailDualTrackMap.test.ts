// @vitest-environment happy-dom

import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type { InfrastructureNode } from '../../../api/railInfrastructure'
import type { Section } from '../../../types/railTransitBaseData'
import RailDualTrackMap from './RailDualTrackMap.vue'

function section(id: string, role: 'increasing' | 'decreasing', left: string, right: string): Section {
  return {
    id, name: `${left}-${right}-${role}`, section_code: id, section_kind: 'between_stations', path_code: 'MAIN',
    direction_role: role, engineering_area_type: 'mainline', line_direction: role === 'increasing' ? '上行' : '下行',
    start_node_type: 'station', start_node_uid: left, start_station: left,
    end_node_type: 'station', end_node_uid: right, end_station: right, line_side: '', auto_generated: false,
    generation_key: '', manual_override_fields: [], section_mileage_start_m: null, section_mileage_end_m: null,
    section_mileage_open_end: false, section_mileage_source: 'manual', enabled: true, source_kind: 'manual',
    ap_count: 0, mileage_min: null, mileage_max: null, remark: '',
  }
}

function station(uid: string, code: string, mileage: number, sections: Section[]): InfrastructureNode {
  return {
    uid, code, name: `${code}站`, kind: 'station', source: 'engineering', aliases: [], projects: [], devices: [],
    sections, ac_service_stations: [], station: {
      id: uid, node_uid: uid, name: `${code}站`, code, line_name: '测试线', sort_order: null, ap_count: 0,
      section_count: sections.length, mileage_min: null, mileage_max: null, remark: '', source_station_value: '',
      source_station_key: '', source_order_text: '', source_order: null, canonical_station_name: `${code}站`,
      node_type: 'station', path_code: 'MAIN', participates_in_direction: true, structure_type: 'unknown',
      platform_layout: 'unknown', center_mileage_text: String(mileage), center_mileage_m: mileage,
      is_line_terminal: false, is_service_terminal: false, turnback_capable: false, turnback_type: 'none',
      track_facilities: [], turnback_direction: 'none', terminal_extension_enabled: false,
      terminal_endpoint_label: '', terminal_extension_distance_m: null, terminal_endpoint_mileage_text: '',
      enabled: true, source_kind: 'manual', source_device_count: 0, source_sync_status: 'manual', source_last_seen_at: '',
    },
  }
}

describe('RailDualTrackMap', () => {
  it('orders three stations by mileage and keeps down above up with opposite arrows', () => {
    const abUp = section('ab-up', 'increasing', 'a', 'b')
    const abDown = section('ab-down', 'decreasing', 'a', 'b')
    const bcUp = section('bc-up', 'increasing', 'b', 'c')
    const bcDown = section('bc-down', 'decreasing', 'b', 'c')
    const wrapper = mount(RailDualTrackMap, {
      props: { nodes: [station('c', '0103', 3000, [bcUp, bcDown]), station('a', '0101', 1000, [abUp, abDown]), station('b', '0102', 2000, [abUp, abDown, bcUp, bcDown])] },
    })
    const rows = wrapper.findAll('.track-row')
    expect(rows[0]!.classes()).toContain('down-track')
    expect(rows[1]!.classes()).toContain('up-track')
    expect(rows[0]!.text()).toMatch(/0101.*0102.*0103/)
    expect(rows[1]!.text()).toMatch(/0101.*0102.*0103/)
    expect(rows[0]!.findAllComponents({ name: 'ArrowLeft' })).toHaveLength(2)
    expect(rows[1]!.findAllComponents({ name: 'ArrowRight' })).toHaveLength(2)
  })
})
