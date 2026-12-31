// @vitest-environment happy-dom

import { mount, shallowMount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import NcCard from './NcCard.vue'
import NcStatusTag from './NcStatusTag.vue'
import NcTable from './NcTable.vue'
import NcLayout from '../layouts/NcLayout.vue'

describe('NetConsole design system foundations', () => {
  it('renders cards with stable header, actions and content regions', () => {
    const wrapper = mount(NcCard, {
      props: { title: '在线 MR', subtitle: '实时指标' },
      slots: { actions: '<button>刷新</button>', default: '<p>RSSI -67 dBm</p>' },
    })
    expect(wrapper.get('h2').text()).toBe('在线 MR')
    expect(wrapper.get('.nc-card__actions').text()).toBe('刷新')
    expect(wrapper.get('.nc-card__body').text()).toContain('RSSI')
  })

  it('normalizes status values and keeps running distinct from completion', () => {
    const wrapper = mount(NcStatusTag, { props: { status: 'running' } })
    const tag = wrapper.findComponent({ name: 'ElTag' })
    expect(wrapper.text()).toContain('运行中')
    expect(tag.props('type')).toBe('primary')
    expect(wrapper.find('.nc-status-tag__dot').exists()).toBe(true)
  })

  it.each([
    ['AVAILABLE', '可用', 'success'],
    ['UNAVAILABLE', '不可用', 'danger'],
    ['MATCHED', '已核证', 'success'],
    ['AMBIGUOUS', '有冲突', 'warning'],
    ['UNLOCATED', '未定位', 'warning'],
    ['UNASSIGNED', '未归属', 'warning'],
    ['OBSERVED', '已观测', 'success'],
    ['RAW_ONLY', '仅原始数据', 'warning'],
    ['DRAIN_UNCONFIRMED', '排空未确认', 'warning'],
    ['UNCONFIRMED', '未确认', 'warning'],
    ['PARTIAL', '部分完成', 'warning'],
    ['READY', '待启动', 'info'],
    ['NO_REPLY', '未回复', 'danger'],
    ['REPLY', '已回复', 'success'],
    ['PARSED', '已解析', 'success'],
    ['NOT_CONFIGURED', '未配置', 'info'],
    ['NOT_STARTED', '未启动', 'info'],
    ['ATTEMPTED', '已尝试', 'info'],
    ['OWNED', '任务持有中', 'primary'],
    ['BUSY', '处理中', 'primary'],
    ['NOT_COMPLETED', '未完成', 'info'],
    ['DRAIN_PENDING', '排空中', 'warning'],
    ['DRAINED', '已排空', 'success'],
    ['DRAIN_FAILED', '排空失败', 'danger'],
    ['FINALIZATION_FAILED', '收尾失败', 'danger'],
    ['FAILED_UNCONFIRMED', '失败未确认', 'warning'],
    ['PREPARATION_ABANDONED', '准备未执行', 'info'],
    ['PARTIAL_SUCCESS', '部分成功', 'warning'],
    ['ADMITTED', '已受理', 'info'],
    ['DISPATCH_CLAIMED', '已派发', 'primary'],
    ['OPEN', '会话开放', 'primary'],
    ['EMPTY', '无活动采集', 'info'],
    ['ACTIVE', '运行中', 'primary'],
    ['PAUSED', '已暂停', 'info'],
    ['BLOCKED', '待核实', 'warning'],
    ['ALL_CONFIGURED', '已全部配置', 'success'],
    ['NOT_PROBED', '尚未检查', 'info'],
    ['SUCCESS', '成功', 'success'],
  ] as const)('maps V2 business status %s to %s without exposing the raw enum', (status, label, type) => {
    const wrapper = mount(NcStatusTag, { props: { status } })
    const tag = wrapper.findComponent({ name: 'ElTag' })
    expect(wrapper.text()).toContain(label)
    expect(wrapper.text()).not.toContain(status)
    expect(tag.props('type')).toBe(type)
  })

  it('keeps a consumer-provided label while retaining the mapped status color', () => {
    const wrapper = mount(NcStatusTag, { props: { status: 'UNAVAILABLE', label: '当前设备不可用' } })
    const tag = wrapper.findComponent({ name: 'ElTag' })
    expect(wrapper.text()).toContain('当前设备不可用')
    expect(tag.props('type')).toBe('danger')
  })

  it('keeps a missing backend status from crashing the page', () => {
    const wrapper = mount(NcStatusTag)
    expect(wrapper.text()).toContain('未知')
  })

  it('forwards data and density defaults to the Element Plus table', () => {
    const rows = [{ name: 'AP01' }]
    const wrapper = shallowMount(NcTable, { props: { data: rows } })
    const table = wrapper.findComponent({ name: 'ElTable' })
    expect(table.props('data')).toEqual(rows)
    expect(table.props('stripe')).toBe(true)
    expect(wrapper.classes()).toContain('nc-table')
  })

  it('provides a responsive page frame without replacing the application shell', () => {
    const wrapper = mount(NcLayout, {
      props: { eyebrow: 'AC 管理', title: 'FIT-AP 资源', description: '当前局点资源' },
      slots: { actions: '<button>更新</button>', default: '<div>列表</div>' },
    })
    expect(wrapper.get('h1').text()).toBe('FIT-AP 资源')
    expect(wrapper.get('.nc-layout__actions').text()).toBe('更新')
    expect(wrapper.get('.nc-layout__body').text()).toBe('列表')
  })
})
