// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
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

describe('AP construction drawing preview', () => {
  it('crops the engineering axis to the selected interval and uses read-only point details', async () => {
    const wrapper = mount(Preview, { props: { data, engineering, projectName: '工程', versionLabel: 'V1' } })
    const axis = wrapper.get('.preview-viewport > .engineering-axis')
    expect(axis.attributes('style')).toContain('1002px')
    await wrapper.findAll('button').find(button => button.text() === '放大')!.trigger('click')
    expect(axis.attributes('style')).toContain('1252px')
    await wrapper.get('[data-axis-anchor="station"]').trigger('click')
    expect(wrapper.get('.preview-properties').text()).toContain('相邻区间')
    const marker = wrapper.get('[data-point-id="one"]')
    expect(marker.attributes('style')).toContain('38.25%')
    await wrapper.get('[data-axis-interval=ab]').trigger('click')
    expect(wrapper.get('[data-point-id="one"]').attributes('style')).toContain('50%')
    expect(wrapper.emitted('scope')).toContainEqual([{ kind: 'interval', id: 'ab' }])
    expect(wrapper.get('[data-point-id="one"] .axis-point-chainage').text()).toBe('ZDK0+150')
    await wrapper.findAll('button').find(button => button.text() === '统计')!.trigger('click')
    await wrapper.findAll('button').find(button => button.text() === '工程线路示意')!.trigger('click')
    expect(wrapper.get('[data-point-id="one"]').attributes('style')).toContain('50%')
    await wrapper.get('[data-point-id=one]').trigger('click')
    expect(wrapper.get('.preview-properties').text()).toContain('ZDK0+150')
    expect(wrapper.get('.preview-properties').text()).toContain('原表')
    await wrapper.get('input[type=checkbox]:nth-child(1)').setValue(false)
    expect(wrapper.find('[data-point-id=one]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('keeps manual facility quantities independent from design points', async () => {
    const wrapper = mount(Preview, { props: { data, engineering } })
    await wrapper.findAll('button').find(button => button.text() === '车辆段与停车场')!.trigger('click')
    await wrapper.findAll('button').find(button => button.text() === '测试停车场')!.trigger('click')
    const attributes = wrapper.get('.preview-properties').text()
    expect(attributes).toContain('人工数量 3')
    expect(attributes).toContain('设计点位 0')
    expect(wrapper.emitted('scope')).toContainEqual([{ kind: 'facilities', id: 'yard' }])
    wrapper.unmount()
  })
})
