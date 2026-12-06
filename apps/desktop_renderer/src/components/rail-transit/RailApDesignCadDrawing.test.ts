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
  it('uses green for APs with pending association and keeps observed storage between mainlines', () => {
    const pending = { ...point('pending', 'left', 25300), uncertain: true, interval_source: 'pending' }
    const wrapper = mount(Drawing, { props: {
      axes: { left: axis(25000, 1000, 'pending', 'down'), right: axis(25000, 1000, 'up-ap', 'up') },
      points: [pending, point('storage-ap', 'left', 25300)],
      prefixes: { left: 'ZDK', right: 'YDK' }, directions: { left: 'down', right: 'up' }, width: 2400,
      connectedAuxiliaryTracks: [{ id: 'storage', name: '左线存车线', type: 'stabling',
        station_id: 'station', bounds_source: 'observed_points', start_side: 'left',
        start_m: 25200, end_m: 25400, start_position_m: 200, end_position_m: 400,
        points: [{ id: 'storage-ap', position_m: 300 }] }],
    } })
    expect(wrapper.get('[data-cad-ap=pending] rect').attributes('stroke')).toBe('#34d399')
    const storage = wrapper.get('[data-cad-aux-track=storage]')
    expect(storage.get('[data-cad-rail]').attributes('x1')).toBe('152')
    expect(storage.get('[data-cad-rail]').attributes('x2')).toBe('1384')
    expect(storage.get('[data-cad-observed-span]').attributes('x1')).toBe('552')
    expect(storage.get('[data-cad-observed-span]').attributes('x2')).toBe('984')
    expect(Number(storage.get('[data-cad-rail]').attributes('y1'))).toBeGreaterThan(170)
    expect(Number(storage.get('[data-cad-rail]').attributes('y1'))).toBeLessThan(810)
    expect(storage.get('[data-cad-aux-ap=storage-ap] circle').attributes('fill')).toBe('#34d399')
    expect(storage.get('[data-cad-aux-ap=storage-ap] line').attributes('stroke')).toBe('#34d399')
    expect(storage.get('[data-cad-aux-ap=storage-ap] rect').attributes('width')).toBe('96')
    expect(storage.get('[data-cad-aux-ap=storage-ap]').text()).toContain('ZDK25+300')
    expect(storage.text()).toContain('左线存车线')
    expect(storage.text()).not.toContain('端点资料待补充')
    wrapper.unmount()
  })
  it('draws only explicitly projected auxiliary turnout connections', () => {
    const wrapper = mount(Drawing, { props: {
      axes: { left: axis(25000, 1000, 'down-ap', 'down'), right: axis(25100, 1200, 'up-ap', 'up') },
      points: [], prefixes: { left: 'ZDK', right: 'YDK' }, directions: { left: 'down', right: 'up' }, width: 2400,
      connectedAuxiliaryTracks: [{ id: 'siding', name: '存车线', type: 'stabling', start_side: 'left',
        start_m: 25200, end_m: 25400, start_position_m: 200, end_position_m: 400,
        start_connection_position_m: 200, points: [] }],
    } })
    expect(wrapper.findAll('[data-cad-aux-track]')).toHaveLength(1)
    expect(wrapper.get('[data-cad-aux-track=siding]').findAll('line')).toHaveLength(2)
    wrapper.unmount()
  })
  it('reserves separate space for several auxiliary tracks and respects AP layers', async () => {
    const tracks = ['siding', 'turnback', 'service'].map((id, index) => ({
      id, name: id, type: index === 1 ? 'turnback' : 'stabling', start_side: 'left' as const,
      start_m: 25200, end_m: 25400, start_position_m: 200, end_position_m: 400,
      start_connection_position_m: 200, points: [{ id: `${id}-ap`, position_m: 300 }],
    }))
    const wrapper = mount(Drawing, { props: {
      axes: { left: axis(25000, 1000, 'down-ap', 'down'), right: axis(25100, 1200, 'up-ap', 'up') },
      points: tracks.map(track => point(track.points[0]!.id, 'left', 25300)),
      prefixes: { left: 'ZDK', right: 'YDK' }, directions: { left: 'down', right: 'up' }, width: 2400,
      connectedAuxiliaryTracks: tracks,
    } })
    expect(wrapper.get('svg').attributes('height')).toBe('1340')
    expect(wrapper.get('[data-cad-track=right] line').attributes('y1')).toBe('1170')
    expect(wrapper.findAll('[data-cad-aux-ap]')).toHaveLength(3)
    expect(wrapper.get('[data-cad-aux-track=turnback] [data-cad-aux-ap] circle').attributes('fill')).toBe('#34d399')
    await wrapper.setProps({ showLabels: false, showPoints: false })
    expect(wrapper.findAll('[data-cad-aux-ap]')).toHaveLength(0)
    wrapper.unmount()
  })
  it('keeps directions, AP coordinates and station chainages independent', () => {
    const wrapper = mount(Drawing, { props: {
      axes: { left: axis(25000, 1000, 'down-ap', 'down'), right: axis(25100, 1200, 'up-ap', 'up') },
      points: [point('down-ap', 'left', 25500), point('up-ap', 'right', 25600)],
      prefixes: { left: 'ZDK', right: 'YDK' }, directions: { left: 'down', right: 'up' }, width: 2400,
    } })
    expect(wrapper.findAll('[data-cad-track]')).toHaveLength(2)
    expect(wrapper.get('[data-cad-ap=down-ap] circle').attributes('cy')).toBe('170')
    expect(wrapper.get('[data-cad-ap=up-ap] circle').attributes('cy')).toBe('650')
    expect(wrapper.get('[data-cad-ap=up-ap] text').attributes('y')).toBe('669')
    expect(wrapper.get('[data-cad-ap=down-ap] circle').attributes('cx')).toBe('1020')
    expect(wrapper.get('[data-cad-ap=up-ap] circle').attributes('cx')).toBe('1020')
    expect(wrapper.get('[data-cad-station=station]').text()).toContain('ZDK25+500')
    expect(wrapper.get('[data-cad-station=station]').text()).toContain('YDK25+600')
    expect(wrapper.findAll('[data-cad-station]')).toHaveLength(3)
    wrapper.unmount()
  })
})
