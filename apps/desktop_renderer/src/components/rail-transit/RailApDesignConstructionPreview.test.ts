// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import type { RailDesignData, RailDesignEngineeringPreview, RailDesignPoint } from '../../api/railApDesign'
import Preview from './RailApDesignConstructionPreview.vue'

const point: RailDesignPoint = {
  id: 'one', code: 'AP-01', side: 'left', direction: 'down', mileage_m: 150, continuous_m: 150,
  station_id: 'a', owner_station_id: 'a', interval_id: 'ab', source: 'import', active: true, locked: false, remark: '原表',
}
const alignment = { prefix: 'Z', direction: 'down' as const, curves: [], environments: [], ownership_boundaries: [] }
const data: RailDesignData = {
  rules: { variants: [] },
  left: alignment, right: { ...alignment, direction: 'up' },
  stations: [{ id: 'a', code: '1', name: '甲站', platform_length_m: 100 }, { id: 'b', code: '2', name: '乙站', platform_length_m: 100 }],
  chainages: [], auxiliary: [], points: [point],
  regions: [{ id: 'yard', name: '测试停车场', type: 'parking_yard' }],
}
const interval = { id: 'ab', name: '甲—乙', from_id: 'a', to_id: 'b', direction: 'down' as const, start_m: 100, end_m: 200 }
const engineering: RailDesignEngineeringPreview = {
  issues: [],
  alignments: { left: {
    start_m: 0, end_m: 400, length_m: 400, direction: 'down',
    anchors: [{ id: 'a', name: '甲站', kind: 'station', mileage_m: 100, position_m: 100 }],
    intervals: [interval], points: [{ id: 'one', position_m: 150, interval_id: 'ab' }], ranges: [],
  } },
  statistics: {
    total: 1, left: 1, right: 0, auxiliary: 0, station_count: 2, region_count: 1, auxiliary_count: 0,
    pending: 0, by_owner: [], by_interval: [], by_direction: [], by_region: [], by_auxiliary: [],
  },
  engineering_summary: {
    total: 4, point_total: 1, manual_total: 3, stations: [], access: [], totals: [],
    facilities: [{ id: 'yard', name: '测试停车场', type: 'parking_yard', indoor_count: 1, yard_count: 2, other_count: 0, count: 3, source: 'manual' }],
  },
}
const propertiesText = () => document.querySelector('.preview-properties')?.textContent || ''

describe('AP construction drawing preview', () => {
  it('uses compact, collapsible controls for the organization station view', async () => {
    const wrapper = mount(Preview, { props: { data, engineering, organization: true, stationId: 'a' } })

    expect(wrapper.find('.organization-preview').exists()).toBe(true)
    expect(wrapper.get('.preview-filter-more').attributes('open')).toBeUndefined()
    expect(wrapper.find('.preview-layer-control .preview-layers').exists()).toBe(false)
    expect(wrapper.findAll('.preview-layer-control .preview-layers label')).toHaveLength(0)
    await wrapper.get('.preview-layer-control button').trigger('click')
    expect(wrapper.find('.preview-layer-control .preview-layers').exists()).toBe(true)
    expect(wrapper.findAll('.preview-layer-control .preview-layers label')).toHaveLength(16)
    await wrapper.get('.preview-layer-control button').trigger('click')
    expect(wrapper.find('.preview-layer-control .preview-layers').exists()).toBe(false)
    wrapper.unmount()
  })

  it('pans after a threshold without selecting text or activating an AP on release', async () => {
    const wrapper = mount(Preview, { props: { data, engineering } })
    const viewport = wrapper.get('.preview-viewport')
    const el = viewport.element as HTMLElement
    el.scrollLeft = 300
    const capture = vi.fn()
    const release = vi.fn()
    Object.defineProperty(el, 'setPointerCapture', { value: capture, configurable: true })
    Object.defineProperty(el, 'hasPointerCapture', { value: () => true, configurable: true })
    Object.defineProperty(el, 'releasePointerCapture', { value: release, configurable: true })
    const ap = wrapper.get('[data-cad-ap=one]')
    await ap.trigger('pointerdown', { button: 0, pointerId: 1, pointerType: 'mouse', clientX: 200, clientY: 200 })
    await ap.trigger('pointermove', { pointerId: 1, buttons: 1, clientX: 197, clientY: 200 })
    expect(el.scrollLeft).toBe(300)
    expect(capture).not.toHaveBeenCalled()
    await ap.trigger('pointermove', { pointerId: 1, buttons: 1, clientX: 120, clientY: 200 })
    expect(el.scrollLeft).toBe(380)
    expect(capture).toHaveBeenCalledWith(1)
    expect(viewport.classes()).toContain('is-panning')
    await ap.trigger('pointerup', { pointerId: 1 })
    await ap.trigger('click')
    expect(propertiesText()).not.toContain('AP-01')
    expect(viewport.classes()).not.toContain('is-panning')
    expect(release).toHaveBeenCalledWith(1)
    await ap.trigger('click')
    expect(propertiesText()).toContain('AP-01')
    wrapper.unmount()
  })

  it('preserves a stationary station click and clears a drag on window blur', async () => {
    const wrapper = mount(Preview, { props: { data, engineering } })
    const viewport = wrapper.get('.preview-viewport')
    const el = viewport.element as HTMLElement
    const release = vi.fn()
    Object.defineProperty(el, 'setPointerCapture', { value: vi.fn(), configurable: true })
    Object.defineProperty(el, 'hasPointerCapture', { value: () => true, configurable: true })
    Object.defineProperty(el, 'releasePointerCapture', { value: release, configurable: true })
    const station = wrapper.get('[data-cad-station=a]')
    await station.trigger('pointerdown', { button: 0, pointerId: 2, pointerType: 'mouse', clientX: 200, clientY: 200 })
    await station.trigger('pointerup', { pointerId: 2 })
    await station.trigger('click')
    expect(viewport.classes()).toContain('station-focus')
    await station.trigger('pointerdown', { button: 0, pointerId: 3, pointerType: 'mouse', clientX: 200, clientY: 200 })
    await station.trigger('pointermove', { pointerId: 3, buttons: 1, clientX: 100, clientY: 200 })
    expect(viewport.classes()).toContain('is-panning')
    window.dispatchEvent(new Event('blur'))
    await nextTick()
    expect(viewport.classes()).not.toContain('is-panning')
    expect(release).toHaveBeenCalledWith(3)
    wrapper.unmount()
  })
  it('keeps both direction labels centered in the scrolling CAD viewport', async () => {
    const wrapper = mount(Preview, { props: { data, engineering: {
      ...engineering, alignments: { ...engineering.alignments,
        right: { ...engineering.alignments.left!, direction: 'up' as const, points: [] },
      },
    } } })
    const viewport = wrapper.get('.preview-viewport')
    Object.defineProperty(viewport.element, 'clientWidth', { value: 800, configurable: true })
    viewport.element.scrollLeft = 500
    await viewport.trigger('scroll')
    expect(wrapper.get('[data-cad-direction=down]').attributes('x')).toBe('900')
    expect(wrapper.get('[data-cad-direction=up]').attributes('x')).toBe('900')
    viewport.element.scrollLeft = 700
    await viewport.trigger('scroll')
    expect(wrapper.get('[data-cad-direction=down]').attributes('x')).toBe('1100')
    expect(wrapper.get('[data-cad-direction=up]').attributes('x')).toBe('1100')
    wrapper.unmount()
  })
  it('opens the source curve chainages and design interval from the drawing band', async () => {
    const withCurve = { ...engineering, alignments: { left: {
      ...engineering.alignments.left!, ranges: [{ id: 'curve', kind: 'curve' as const,
        start_m: 120, end_m: 180, source_start_m: 120, source_end_m: 180, label: 'R 450 m' }],
    } } }
    const wrapper = mount(Preview, { props: { data, engineering: withCurve } })
    await wrapper.get('.cad-drawing [aria-label="R 450 m"]').trigger('click')
    expect(propertiesText()).toContain('ZDK0+120')
    expect(propertiesText()).toContain('ZDK0+180')
    expect(propertiesText()).toContain('甲—乙')
    wrapper.unmount()
  })

  it('distinguishes the observed workbook span from confirmed engineering endpoints and preserves boundary labels', async () => {
    const line = { id: 'access', name: '车辆段入段线', type: 'depot_entry', positioning: 'chainage', chainage_prefix: 'CRDK' }
    const sourceTrack = { ...line, id: 'source-access', parent_id: 'access', side: 'shared' as const,
      bounds_source: 'observed_points' as const, point_ids: [], start_m: 0, end_m: 545 }
    const wrapper = mount(Preview, { props: {
      data: { ...data, auxiliary: [line] },
      engineering: { ...engineering, source_auxiliary_tracks: [sourceTrack], aux_alignments: {
        'source-access': {
          start_m: 0, end_m: 545, length_m: 545, direction: 'not_applicable', points: [], ranges: [], intervals: [],
          anchors: [
            { id: 'start', name: '首个源表 AP（辅助线路原始记录中的长名称）', kind: 'endpoint', mileage_m: 0, position_m: 0 },
            { id: 'end', name: '末个源表 AP（辅助线路原始记录中的长名称）', kind: 'endpoint', mileage_m: 545, position_m: 545 },
          ],
        },
      } },
    } })
    expect(wrapper.find('[data-aux-track=source-access]').exists()).toBe(false)
    await wrapper.findAll('.preview-layers label').find(item => item.text().includes('出入线 AP'))!.find('input').setValue(true)
    const axis = wrapper.get('[data-aux-track=source-access]')
    expect(axis.get('.preview-endpoint-pending').text()).toContain('上下行方向')
    expect(axis.get('.preview-source-bounds').text()).toContain('CRDK0+000 – CRDK0+545')
    expect(axis.findAll('.preview-endpoint-pending').at(-1)?.text()).toBe('端点资料待补充')
    expect(axis.get('.axis-anchor-edge-start').attributes('title')).toContain('首个源表 AP（辅助线路原始记录中的长名称）')
    expect(axis.get('.axis-anchor-edge-end').attributes('title')).toContain('末个源表 AP（辅助线路原始记录中的长名称）')
    wrapper.unmount()
  })

  it('uses the shared CAD drawing only for an explicitly paired access line', async () => {
    const lines = (['down', 'up'] as const).map(direction => ({
      id: `access-${direction}`, name: `出入线${direction}`, type: 'depot_access', region_id: 'yard',
      connection_uid: 'station-a', start_name: '甲站', end_name: '停车场',
      positioning: 'chainage', chainage_prefix: 'CRDK', direction, start_m: 0, end_m: 400,
    }))
    const accessPoints = lines.map(line => ({ ...point, id: line.id, code: line.id,
      side: 'shared' as const, direction: line.direction, auxiliary_id: line.id,
      mileage_m: line.direction === 'up' ? 250 : 150 }))
    const projection = (id: string, position_m: number) => ({ ...engineering.alignments.left!,
      direction: 'not_applicable' as const, anchors: [], intervals: [], points: [{ id, position_m, interval_id: '' }],
    })
    const wrapper = mount(Preview, { props: {
      data: { ...data, auxiliary: lines, points: accessPoints },
      engineering: { ...engineering, aux_alignments: {
        'access-down': projection('access-down', 150), 'access-up': projection('access-up', 250),
      } },
    } })
    await wrapper.findAll('.preview-layers label').find(item => item.text().includes('出入线 AP'))!.find('input').setValue(true)
    expect(wrapper.findAll('[data-access-pair]')).toHaveLength(1)
    expect(wrapper.findAll('[data-access-pair] [data-cad-track]')).toHaveLength(2)
    expect(wrapper.findAll('[data-access-pair] [data-cad-ap]')).toHaveLength(2)
    expect(wrapper.get('[data-cad-ap=access-down] circle').attributes('cx')).toBe('930')
    expect(wrapper.get('[data-cad-ap=access-up] circle').attributes('cx')).toBe('1470')
    expect(wrapper.findAll('[data-aux-track]')).toHaveLength(0)
    wrapper.unmount()
  })

  it('crops the engineering axis to the selected interval and uses read-only point details', async () => {
    const wrapper = mount(Preview, { props: { data, engineering, projectName: '工程', versionLabel: 'V1' } })
    const axis = wrapper.get('.preview-viewport > .cad-drawing')
    expect(axis.attributes('style')).toContain('2400px')
    await wrapper.findAll('button').find(button => button.text() === '放大')!.trigger('click')
    expect(axis.attributes('style')).toContain('3000px')
    await wrapper.get('[data-cad-station="a"]').trigger('click')
    expect(propertiesText()).toContain('相邻区间')
    const marker = wrapper.get('[data-cad-ap="one"]')
    expect(Number(marker.find('circle').attributes('cx'))).toBeGreaterThan(120)
    await wrapper.get('[data-cad-interval=ab]').trigger('click')
    expect(Number(wrapper.get('[data-cad-ap="one"] circle').attributes('cx'))).toBeGreaterThan(120)
    expect(wrapper.emitted('scope')).toContainEqual([{ kind: 'interval', id: 'ab' }])
    expect(wrapper.get('[data-cad-ap="one"]').text()).toContain('ZDK0+150')
    await wrapper.findAll('.preview-filters select')[1]!.setValue('')
    expect(wrapper.find('[data-cad-ap="one"]').exists()).toBe(true)
    await wrapper.get('[data-cad-interval=ab]').trigger('click')
    await wrapper.findAll('button').find(button => button.text() === '统计')!.trigger('click')
    await wrapper.findAll('button').find(button => button.text() === '工程线路示意')!.trigger('click')
    expect(Number(wrapper.get('[data-cad-ap="one"] circle').attributes('cx'))).toBeGreaterThan(120)
    await wrapper.get('[data-cad-ap=one]').trigger('click')
    expect(propertiesText()).toContain('ZDK0+150')
    expect(propertiesText()).toContain('原表')
    await wrapper.get('input[type=checkbox]:nth-child(1)').setValue(false)
    expect(wrapper.find('[data-cad-ap=one]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('focuses a station and its neighboring intervals without changing projected positions', async () => {
    const focusedData = { ...data, stations: [
      { id: 'a', code: '1', name: '甲站', platform_length_m: 100 },
      { id: 'b', code: '2', name: '乙站', platform_length_m: 100 },
      { id: 'c', code: '3', name: '丙站', platform_length_m: 100 },
      { id: 'd', code: '4', name: '丁站', platform_length_m: 100 },
    ] }
    const focusedEngineering = { ...engineering, alignments: { left: {
      ...engineering.alignments.left!, length_m: 800, end_m: 800,
      anchors: [100, 300, 500, 700].map((position_m, index) => ({
        id: ['a', 'b', 'c', 'd'][index]!, name: ['甲站', '乙站', '丙站', '丁站'][index]!,
        kind: 'station' as const, mileage_m: position_m, position_m,
      })),
      intervals: [
        { ...interval, start_m: 100, end_m: 300 },
        { ...interval, id: 'bc', name: '乙—丙', from_id: 'b', to_id: 'c', start_m: 300, end_m: 500 },
        { ...interval, id: 'cd', name: '丙—丁', from_id: 'c', to_id: 'd', start_m: 500, end_m: 700 },
      ],
      points: [{ id: 'one', position_m: 150, interval_id: 'ab' }],
    } } }
    const wrapper = mount(Preview, { props: { data: focusedData, engineering: focusedEngineering } })
    await wrapper.get('.preview-filters select').setValue('b')
    const axis = wrapper.get('.preview-viewport > .cad-drawing')
    expect(wrapper.get('.preview-viewport').classes()).toContain('station-focus')
    expect(axis.findAll('[data-cad-station]').map(item => item.attributes('aria-label'))).toEqual(['甲站', '乙站', '丙站'])
    expect(axis.findAll('[data-cad-interval]').map(item => item.attributes('data-cad-interval'))).toEqual(['ab', 'bc'])
    expect(axis.get('[data-cad-ap=one] circle').attributes('cx')).toBe('365')
    expect(axis.get('[data-cad-ap=one]').text()).toContain('AP-01')
    expect(axis.get('[data-cad-station=b] rect').attributes('stroke')).toBe('#38bdf8')
    await wrapper.get('.preview-filters select').setValue('')
    expect(wrapper.get('.preview-viewport').classes()).not.toContain('station-focus')
    expect(axis.findAll('[data-cad-station]')).toHaveLength(4)
    wrapper.unmount()
  })

  it('centers a selected station when engineering projection arrives later', async () => {
    const wrapper = mount(Preview, { props: { data } })
    const viewport = wrapper.get('.preview-viewport').element as HTMLElement
    Object.defineProperty(viewport, 'scrollWidth', { configurable: true, value: 4000 })
    Object.defineProperty(viewport, 'clientWidth', { configurable: true, value: 1000 })
    await wrapper.get('.preview-filters select').setValue('a')
    expect(viewport.scrollLeft).toBe(0)
    await wrapper.setProps({ engineering })
    await new Promise(resolve => setTimeout(resolve, 0))
    expect(viewport.scrollLeft).toBeGreaterThan(0)
    wrapper.unmount()
  })

  it('keeps manual facility quantities independent from design points', async () => {
    const wrapper = mount(Preview, { props: { data, engineering } })
    await wrapper.findAll('button').find(button => button.text() === '车辆段与停车场')!.trigger('click')
    await wrapper.findAll('button').find(button => button.text() === '测试停车场')!.trigger('click')
    const attributes = propertiesText()
    expect(attributes).toContain('人工数量 3')
    expect(attributes).toContain('设计点位 0')
    expect(wrapper.emitted('scope')).toContainEqual([{ kind: 'facilities', id: 'yard' }])
    wrapper.unmount()
  })

  it('keeps a documented storage track in the station focus using the same mileage scale', async () => {
    const line = { id: 'storage', name: '站内存车线', type: 'stabling', station_id: 'a' }
    const wrapper = mount(Preview, { props: {
      data: { ...data, auxiliary: [line] },
      engineering: { ...engineering, alignments: { ...engineering.alignments, right: {
        ...engineering.alignments.left!, direction: 'up' as const, points: [],
      } }, connected_auxiliary_tracks: [{ id: 'storage', name: '站内存车线', type: 'stabling',
        start_side: 'left', start_m: 120, end_m: 180, start_position_m: 120, end_position_m: 180,
        start_connection_position_m: 120, points: [] }] },
    } })
    await wrapper.findAll('.preview-layers label').find(item => item.text().includes('存车线'))!.find('input').setValue(true)
    await wrapper.get('.preview-filters select').setValue('a')
    expect(wrapper.findAll('[data-cad-aux-track]')).toHaveLength(1)
    wrapper.unmount()
  })

  it('shows both observed storage spans by their station on the mainline scale', async () => {
    const line = { id: 'storage', name: '存车线', type: 'stabling' }
    const storedPoints = (['left', 'right'] as const).flatMap(side => [150, 250].map((mileage, index) => ({
      ...point, id: `${side}-${index}`, code: `${side}-${index}`, side,
      direction: side === 'left' ? 'down' as const : 'up' as const,
      mileage_m: mileage, continuous_m: mileage, auxiliary_id: 'storage', uncertain: true,
    })))
    const tracks = (['left', 'right'] as const).map(side => ({
      id: `${side}-storage`, parent_id: 'storage', name: `${side}存车线`, type: 'stabling', side,
      station_id: 'a', bounds_source: 'observed_points' as const, point_ids: [`${side}-0`, `${side}-1`],
      start_m: 150, end_m: 250, start_side: side, start_position_m: 150, end_position_m: 250,
      points: [{ id: `${side}-0`, position_m: 150 }, { id: `${side}-1`, position_m: 250 }],
    }))
    const wrapper = mount(Preview, { props: {
      data: { ...data, auxiliary: [line], points: [...data.points, ...storedPoints] },
      engineering: { ...engineering, alignments: { ...engineering.alignments,
        right: { ...engineering.alignments.left!, direction: 'up' as const, points: [] },
      }, source_auxiliary_tracks: tracks.map(track => ({
        id: track.id, parent_id: track.parent_id, name: track.name, type: track.type,
        side: track.side, station_id: track.station_id, bounds_source: track.bounds_source,
        point_ids: track.point_ids, start_m: track.start_m, end_m: track.end_m,
      })), connected_auxiliary_tracks: tracks },
    } })
    expect(wrapper.findAll('[data-cad-aux-track]')).toHaveLength(2)
    expect(wrapper.findAll('[data-cad-aux-ap]')).toHaveLength(4)
    expect(wrapper.findAll('[data-aux-track]')).toHaveLength(0)
    await wrapper.get('.preview-filters select').setValue('a')
    expect(wrapper.findAll('[data-cad-aux-track]')).toHaveLength(2)
    expect(wrapper.findAll('[data-cad-aux-ap]')).toHaveLength(4)
    await wrapper.findAll('.preview-filters select')[3]!.setValue('stabling')
    expect(wrapper.findAll('[data-cad-aux-track]')).toHaveLength(2)
    expect(wrapper.findAll('[data-cad-aux-ap]')).toHaveLength(4)
    wrapper.unmount()
  })
})
