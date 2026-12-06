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
    expect(storage.get('[data-cad-rail]').attributes('x1')).toBe('768')
    expect(storage.get('[data-cad-rail]').attributes('x2')).toBe('1200')
    expect(storage.get('[data-cad-observed-span]').attributes('x1')).toBe('768')
    expect(storage.get('[data-cad-observed-span]').attributes('x2')).toBe('768')
    expect(Number(storage.get('[data-cad-rail]').attributes('y1'))).toBeGreaterThan(170)
    expect(Number(storage.get('[data-cad-rail]').attributes('y1'))).toBeLessThan(650)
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
    expect(wrapper.get('svg').attributes('height')).toBe('995')
    expect(wrapper.get('[data-cad-track=right] line').attributes('y1')).toBe('830')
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

  it('places each direction outside its chainages at the current viewport center', async () => {
    const wrapper = mount(Drawing, { props: {
      axes: { left: axis(25000, 1000, 'down-ap', 'down'), right: axis(25100, 1200, 'up-ap', 'up') },
      points: [point('down-ap', 'left', 25500), point('up-ap', 'right', 25600)],
      prefixes: { left: 'ZDK', right: 'YDK' }, directions: { left: 'down', right: 'up' },
      width: 2400, directionCenterX: 900,
    } })
    const down = wrapper.get('[data-cad-direction=down]')
    const up = wrapper.get('[data-cad-direction=up]')
    expect([down.attributes('x'), down.attributes('y'), down.text()]).toEqual(['900', '40', '← 下行'])
    expect([up.attributes('x'), up.attributes('y'), up.text()]).toEqual(['900', '795', '上行 →'])
    expect(wrapper.get('[data-cad-ap=down-ap] circle').attributes('cx')).toBe('1020')
    await wrapper.setProps({ directionCenterX: 1400 })
    expect(wrapper.get('[data-cad-direction=down]').attributes('x')).toBe('1400')
    expect(wrapper.get('[data-cad-direction=up]').attributes('x')).toBe('1400')
    expect(wrapper.get('[data-cad-ap=down-ap] circle').attributes('cx')).toBe('1020')
    wrapper.unmount()
  })

  it.each([
    { name: 'right', positions: [700, 600], start: 1200, end: 1632, observedStart: 1416, observedEnd: 1632 },
    { name: 'left', positions: [400, 300], start: 768, end: 1200, observedStart: 768, observedEnd: 984 },
    { name: 'both sides', positions: [700, 300], start: 768, end: 1632, observedStart: 768, observedEnd: 1632 },
  ])('uses the station and valid $name AP positions instead of observed bounds', ({ positions, start, end, observedStart, observedEnd }) => {
    const storagePoints = positions.map((position, index) => point(`storage-${index}`, 'left', 25000 + position))
    const wrapper = mount(Drawing, { props: {
      axes: { left: axis(25000, 1000, 'down', 'down'), right: axis(25000, 1000, 'up', 'up') },
      points: storagePoints, prefixes: { left: 'ZDK', right: 'YDK' },
      directions: { left: 'down', right: 'up' }, width: 2400,
      connectedAuxiliaryTracks: [{ id: 'storage', name: '左线存车线', type: 'stabling', station_id: 'station',
        bounds_source: 'observed_points', start_side: 'left', start_m: 25000, end_m: 26000,
        start_position_m: 0, end_position_m: 1000,
        points: positions.map((position, index) => ({ id: `storage-${index}`, position_m: position })) }],
    } })
    const rail = wrapper.get('[data-cad-rail]')
    expect([Number(rail.attributes('x1')), Number(rail.attributes('x2'))]).toEqual([start, end])
    const observed = wrapper.get('[data-cad-observed-span]')
    expect([Number(observed.attributes('x1')), Number(observed.attributes('x2'))]).toEqual([observedStart, observedEnd])
    expect(wrapper.findAll('[data-cad-aux-ap] circle').map(item => Number(item.attributes('cx'))))
      .toEqual(positions.slice().sort((a, b) => a - b).map(position => 120 + position * 2.16))
    wrapper.unmount()
  })

  it('does not infer a rail when the station center or valid AP is missing', () => {
    const baseAxis = axis(25000, 1000, 'down', 'down')
    const baseTrack = { id: 'storage', name: '左线存车线', type: 'stabling', station_id: 'station',
      bounds_source: 'observed_points' as const, start_side: 'left' as const,
      start_m: 25200, end_m: 25400, start_position_m: 200, end_position_m: 400,
      points: [{ id: 'storage-ap', position_m: 300 }] }
    for (const [alignment, points] of [
      [baseAxis, []],
      [baseAxis, [{ ...point('storage-ap', 'left', 25300), active: false }]],
      [baseAxis, [{ ...point('storage-ap', 'left', 25300), mileage_m: NaN }]],
      [{ ...baseAxis, anchors: baseAxis.anchors.filter(item => item.id !== 'station') }, [point('storage-ap', 'left', 25300)]],
      [{ ...baseAxis, anchors: baseAxis.anchors.map(item => item.id === 'station' ? { ...item, position_m: NaN } : item) }, [point('storage-ap', 'left', 25300)]],
    ] as [RailDesignAxisProjection, RailDesignPoint[]][]) {
      const wrapper = mount(Drawing, { props: { axes: { left: alignment, right: axis(25000, 1000, 'up', 'up') },
        points, prefixes: { left: 'ZDK', right: 'YDK' }, directions: { left: 'down', right: 'up' },
        width: 2400, connectedAuxiliaryTracks: [baseTrack] } })
      expect(wrapper.find('[data-cad-rail]').exists()).toBe(false)
      expect(wrapper.find('[data-cad-observed-span]').exists()).toBe(false)
      wrapper.unmount()
    }
  })

  it('maps ZDK and YDK separately and keeps the same engineering rule in a station focus window', () => {
    const left = axis(25000, 1000, 'down', 'down')
    const right = axis(25100, 1000, 'up', 'up')
    const tracks = (leftPosition: number, rightPosition: number) => [
      { id: 'left-storage', name: '左线存车线', type: 'stabling', station_id: 'station', bounds_source: 'observed_points' as const,
        start_side: 'left' as const, start_m: 25000, end_m: 26000, start_position_m: 0, end_position_m: 1000,
        points: [{ id: 'left-ap', position_m: leftPosition }] },
      { id: 'right-storage', name: '右线存车线', type: 'stabling', station_id: 'station', bounds_source: 'observed_points' as const,
        start_side: 'right' as const, start_m: 25100, end_m: 26100, start_position_m: 0, end_position_m: 1000,
        points: [{ id: 'right-ap', position_m: rightPosition }] },
    ]
    const points = [point('left-ap', 'left', 25600), point('right-ap', 'right', 25700)]
    const common = { points, prefixes: { left: 'ZDK', right: 'YDK' }, directions: { left: 'down' as const, right: 'up' as const }, width: 2400 }
    const full = mount(Drawing, { props: { ...common, axes: { left, right }, connectedAuxiliaryTracks: tracks(600, 600) } })
    expect(full.get('[data-cad-aux-track=left-storage] [data-cad-rail]').attributes('x1')).toBe('1200')
    expect(full.get('[data-cad-aux-track=right-storage] [data-cad-rail]').attributes('x1')).toBe('1200')
    expect(full.get('[data-cad-aux-track=left-storage]').text()).toContain('ZDK25+600')
    expect(full.get('[data-cad-aux-track=right-storage]').text()).toContain('YDK25+700')
    expect(Number(full.get('[data-cad-aux-track=right-storage] [data-cad-rail]').attributes('y1'))
      - Number(full.get('[data-cad-aux-track=left-storage] [data-cad-rail]').attributes('y1'))).toBe(120)
    const upperFrame = full.get('[data-cad-aux-track=left-storage] [data-cad-aux-ap] rect')
    const lowerFrame = full.get('[data-cad-aux-track=right-storage] [data-cad-aux-ap] rect')
    expect(Number(upperFrame.attributes('y')) + Number(upperFrame.attributes('height')))
      .toBeLessThan(Number(lowerFrame.attributes('y')))
    const focusedAxes = { left: { ...left, length_m: 400, anchors: left.anchors.map(item => ({ ...item, position_m: item.position_m - 400 })) },
      right: { ...right, length_m: 400, anchors: right.anchors.map(item => ({ ...item, position_m: item.position_m - 400 })) } }
    const focus = mount(Drawing, { props: { ...common, axes: focusedAxes, connectedAuxiliaryTracks: tracks(200, 200) } })
    expect(focus.get('[data-cad-aux-track=left-storage] [data-cad-rail]').attributes('x1')).toBe('660')
    expect(focus.get('[data-cad-aux-track=left-storage] [data-cad-rail]').attributes('x2')).toBe('1200')
    expect(focus.get('[data-cad-aux-track=right-storage] [data-cad-rail]').attributes('x2')).toBe('1200')
    full.unmount()
    focus.unmount()
  })
})
