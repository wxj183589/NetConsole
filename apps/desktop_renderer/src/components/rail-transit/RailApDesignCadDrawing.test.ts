// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type { RailDesignAxisProjection, RailDesignPoint } from '../../api/railApDesign'
import Drawing from './RailApDesignCadDrawing.vue'

const point = (id: string, side: 'left' | 'right', mileage_m: number): RailDesignPoint => ({
  id, code: id, side, direction: side === 'left' ? 'down' : 'up', mileage_m, continuous_m: mileage_m,
  station_id: '', owner_station_id: '', interval_id: '', source: 'import', locked: false, active: true, remark: '',
})
const axis = (start_m: number, length_m: number, id: string, direction: 'up' | 'down'): RailDesignAxisProjection => ({
  start_m, end_m: start_m + length_m, length_m, direction,
  anchors: [
    { id: `design-endpoint:${id}:low`, name: '线路端点', kind: 'endpoint', mileage_m: start_m, position_m: 0 },
    { id: 'station', name: '工程站', kind: 'station', mileage_m: start_m + 500, position_m: 500 },
    { id: `design-endpoint:${id}:high`, name: '线路终点', kind: 'endpoint', mileage_m: start_m + length_m, position_m: length_m },
  ],
  points: [{ id, position_m: 500, interval_id: '' }], intervals: [], ranges: [],
})

describe('CAD double-track drawing', () => {
  it('keeps directions, AP coordinates and station chainages independent', () => {
    const wrapper = mount(Drawing, { props: {
      axes: { left: axis(25000, 1000, 'down-ap', 'down'), right: axis(25100, 1200, 'up-ap', 'up') },
      points: [point('down-ap', 'left', 25500), point('up-ap', 'right', 25600)],
      prefixes: { left: 'ZDK', right: 'YDK' }, directions: { left: 'down', right: 'up' }, width: 2400,
    } })
    expect(wrapper.findAll('[data-cad-track]')).toHaveLength(2)
    expect(wrapper.get('[data-cad-ap=down-ap] circle').attributes('cy')).toBe('170')
    expect(wrapper.get('[data-cad-ap=up-ap] circle').attributes('cy')).toBe('650')
    expect(wrapper.get('[data-cad-ap=down-ap] circle').attributes('cx')).toBe('1020')
    expect(wrapper.get('[data-cad-ap=up-ap] circle').attributes('cx')).toBe('1020')
    expect(wrapper.get('[data-cad-station=station]').text()).toContain('ZDK25+500')
    expect(wrapper.get('[data-cad-station=station]').text()).toContain('YDK25+600')
    expect(wrapper.findAll('[data-cad-station]')).toHaveLength(3)
    wrapper.unmount()
  })
})
