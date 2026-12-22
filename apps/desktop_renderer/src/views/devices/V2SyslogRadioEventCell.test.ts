// @vitest-environment happy-dom

import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'

import type { IntegerSyslogRadioEvent } from '../../api/v2SyslogRadioEvent'
import Cell from './V2SyslogRadioEventCell.vue'

const blank: IntegerSyslogRadioEvent = {
  state: 'UNSUPPORTED', family: null, event_type: null, peer_mac: null, previous_peer_mac: null,
  reported_rssi: null, previous_reported_rssi: null, interface_name: null, physical_state: null,
  reason_code: null, switch_reason_code: null, old_active_link_missing: null,
}

it('shows actual radio transition and preserves zero/negative reported RSSI without a unit conversion', () => {
  const wrapper = mount(Cell, {
    props: { event: {
      ...blank, state: 'PARSED', family: 'WMESH', event_type: 'MESH_ACTIVELINK_SWITCH',
      previous_peer_mac: '0200-0000-0001', peer_mac: '0200-0000-0002',
      previous_reported_rssi: -32, reported_rssi: 0, switch_reason_code: 0,
      old_active_link_missing: false,
    } },
  })
  expect(wrapper.text()).toContain('Mesh 主链路切换')
  expect(wrapper.text()).toContain('已解析')
  expect(wrapper.text()).toContain('0200-0000-0001')
  expect(wrapper.text()).toContain('0200-0000-0002')
  expect(wrapper.findAll('dd').map(item => item.text())).toEqual(['0200-0000-0001', '0200-0000-0002', '-32', '0', '0'])
  expect(wrapper.text()).toContain('RSSI（报告值）')
  expect(wrapper.text()).not.toContain('dBm')
  expect(wrapper.text()).not.toContain('车辆')
  wrapper.unmount()
})

it('distinguishes missing endpoints from explicit reported no-active-link evidence', async () => {
  const event: IntegerSyslogRadioEvent = {
    ...blank, state: 'PARTIAL', family: 'WMESH', event_type: 'MESH_ACTIVELINK_SWITCH',
    old_active_link_missing: true,
  }
  const wrapper = mount(Cell, { props: { event } })
  expect(wrapper.text()).toContain('部分解析')
  expect(wrapper.text()).toContain('日志明确无活动链路')
  expect(wrapper.findAll('dd').map(item => item.text())).toEqual(['日志明确无活动链路', '未提供'])
  await wrapper.setProps({ event: { ...event, old_active_link_missing: false } })
  expect(wrapper.findAll('dd').map(item => item.text())).toEqual(['未提供', '未提供'])
  expect(wrapper.text()).not.toContain('日志明确无活动链路')
  wrapper.unmount()
})

it.each([
  ['RAW_ONLY', '仅保留 Raw（未解析）'],
  ['UNSUPPORTED', '非支持的无线事件'],
  ['MALFORMED', '无线事件解析失败'],
] as const)('does not turn %s into valid radio evidence', (state, label) => {
  const wrapper = mount(Cell, { props: { event: {
    ...blank, state,
    family: state === 'MALFORMED' ? 'WMESH' : null,
    event_type: state === 'MALFORMED' ? 'MESH_LINKDOWN' : null,
    peer_mac: 'untrusted', reported_rssi: 99,
  } } })
  expect(wrapper.get('[data-testid="syslog-radio-event-state"]').text()).toBe(label)
  expect(wrapper.find('dl').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('untrusted')
  if (state === 'MALFORMED') expect(wrapper.text()).toContain('Mesh 链路断开')
  wrapper.unmount()
})

it('renders IFNET and CFGMAN evidence without automatic attribution', async () => {
  const wrapper = mount(Cell, { props: { event: {
    ...blank, state: 'PARSED', family: 'IFNET', event_type: 'IFNET_PHY_UPDOWN',
    interface_name: 'WLAN-Radio1/0/1', physical_state: 'DOWN',
  } } })
  expect(wrapper.text()).toContain('接口物理状态变化')
  expect(wrapper.text()).toContain('WLAN-Radio1/0/1')
  expect(wrapper.text()).toContain('DOWN')
  await wrapper.setProps({ event: { ...blank, state: 'PARSED', family: 'CFGMAN', event_type: 'CFGMAN_CFGCHANGED' } })
  expect(wrapper.text()).toContain('配置变更')
  expect(wrapper.text()).not.toContain('WLAN-Radio1/0/1')
  wrapper.unmount()
})

it('marks missing classification separately rather than claiming an unsupported or empty event', () => {
  const wrapper = mount(Cell)
  expect(wrapper.text()).toBe('未提供无线事件分类')
  expect(wrapper.text()).not.toContain('已解析')
  wrapper.unmount()
})


it('shows exact reported radio MACs and quantities without treating them as live statistics', () => {
  const wrapper = mount(Cell, { props: { event: {
    ...blank, state: 'PARSED', family: 'WMESH', event_type: 'MESH_ACTIVELINK_SWITCH',
    peer_mac: '0200-0000-0002', previous_peer_mac: '0200-0000-0001',
    peer_radio_mac: '0200-0000-00b1', previous_peer_radio_mac: '0200-0000-00a1',
    reported_peer_quantity: 13, reported_link_quantity: 0,
  } } })
  expect(wrapper.text()).toContain('切出端 radio MAC（报告）')
  expect(wrapper.text()).toContain('0200-0000-00a1')
  expect(wrapper.text()).toContain('0200-0000-00b1')
  expect(wrapper.text()).toContain('Peer 数量（日志报告）')
  expect(wrapper.findAll('dd').map(item => item.text())).toEqual(['0200-0000-0001', '0200-0000-0002', '0200-0000-00a1', '0200-0000-00b1', '13', '0'])
  expect(wrapper.text()).not.toContain('当前在线')
  wrapper.unmount()
})
