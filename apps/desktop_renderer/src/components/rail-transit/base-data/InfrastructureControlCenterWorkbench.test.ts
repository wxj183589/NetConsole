// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type { InfrastructureNode } from '../../../api/railInfrastructure'
import InfrastructureControlCenterWorkbench from './InfrastructureControlCenterWorkbench.vue'

const center: InfrastructureNode = {
  uid: 'cocc', kind: 'cocc', code: 'COCC', name: '中心控制室', source: 'engineering', station: null,
  aliases: [], projects: [], sections: [], ac_service_stations: ['0101 港北路站'], construction_stage: 'phase_1',
  devices: [
    { device_uuid: 'ac-1', name: '无线控制器1-1期', device_type: 'AC', device_role: 'wireless_controller', role: '', source: 'engineering', section_uid: null, vendor: 'H3C', model: 'WX', work_scope_status: 'included', service_stations: ['0101 港北路站', '0102 塘栖站'] },
    { device_uuid: 'sw-1', name: '核心交换机-1Q', device_type: 'SW', device_role: 'switch', role: '', source: 'engineering', section_uid: null, vendor: 'H3C', model: 'S', work_scope_status: 'included', service_stations: [] },
  ],
}

describe('InfrastructureControlCenterWorkbench', () => {
  it('uses real device groups and keeps AC service stations separate from physical ownership', async () => {
    const wrapper = mount(InfrastructureControlCenterWorkbench, {
      attachTo: document.body,
      props: { node: center, lineName: '杭州地铁9号线' },
    })
    expect(wrapper.text()).toContain('设备总数2')
    expect(wrapper.text()).toContain('无线控制器1')
    expect(wrapper.text()).toContain('交换机1')
    expect(wrapper.text()).not.toContain('上行区间')
    await wrapper.get('button.device-row').trigger('click')
    await flushPromises()
    expect(document.body.textContent).toContain('物理归属')
    expect(document.body.textContent).toContain('中心控制室 / 无线控制器1-1期')
    expect(document.body.textContent).toContain('0101 港北路站')
    expect(document.body.textContent).toContain('0102 塘栖站')
    wrapper.unmount()
  })
})
