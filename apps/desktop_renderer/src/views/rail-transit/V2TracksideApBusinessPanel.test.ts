// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import type { TracksideApBusinessPage, TracksideApBusinessRow } from '../../api/v2TracksideApScope'

const mocks = vi.hoisted(() => ({ getTracksideApBusinessPage: vi.fn() }))
vi.mock('../../api/v2TracksideAp', () => mocks)
import Panel from './V2TracksideApBusinessPanel.vue'

const props = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
const row: TracksideApBusinessRow = {
  fit_ap_id: '9007199254740995', ac_id: 11, planning_state: 'not_recorded',
  association_state: 'reported_ip_match', ap_optical_state: 'observed',
  lldp_observed_at_ns: '1797916400000000000', ap_optical_observed_at_ns: '1797916500000000000',
  site: 'TEST station', device_name: 'TEST switch', switch_vendor: null, interface_name: 'GE1/0/1',
  link_status: null, ap_mac: 'aa:bb:cc:dd:ee:ff', ap_name: 'TEST unplanned AP',
  switch_rx_power: null, switch_optical_status: null, ap_rx_power: 0, ap_optical_status: null,
  updated_at: '1797916500000000000',
}
const page: TracksideApBusinessPage = {
  site_id: props.siteId, launch_id: props.launchId, items: [row], next_cursor: null,
  facts_status: 'available', verified_zero_switch_observations: 1,
}

afterEach(() => mocks.getTracksideApBusinessPage.mockReset())

it('shows exact mature 12 columns and an unplanned AP, distinguishes zero from unknown', async () => {
  mocks.getTracksideApBusinessPage.mockResolvedValueOnce(page)
  const wrapper = mount(Panel, { props })
  await flushPromises()
  expect(wrapper.findAll('th').map(th => th.text())).toEqual([
    '站点', '车站交换机', '交换机厂商', '接口', '链路', 'AP MAC', 'AP名称',
    '交换机侧收光光衰', '交换机侧光衰状态', 'AP侧收光光衰', 'AP侧光衰状态', '业务更新时间',
  ])
  expect(wrapper.findAll('tbody tr')).toHaveLength(1)
  expect(wrapper.findAll('td')).toHaveLength(12)
  expect(wrapper.text()).toContain('TEST unplanned AP')
  expect(wrapper.text()).toContain('未登记区间资料')
  expect(wrapper.text()).toContain('LLDP 报告 IP 唯一匹配')
  const cells = wrapper.findAll('td')
  expect(cells[8].text()).toBe('未知')
  expect(cells[9].text()).toBe('0')
  expect(cells[10].text()).toBe('未知')
  expect(cells[11].text()).toContain('1797916500000000000 ns')
  expect(wrapper.text()).toContain('该数量不是 AP 离线数量')
  wrapper.unmount()
})

it('preserves static-only rows and never interprets missing facts as zero', async () => {
  const unavailable: TracksideApBusinessRow = {
    ...row, association_state: 'unavailable', ap_optical_state: 'unavailable', device_name: null,
    interface_name: null, ap_mac: null, ap_rx_power: null, updated_at: null,
    lldp_observed_at_ns: null, ap_optical_observed_at_ns: null,
  }
  mocks.getTracksideApBusinessPage.mockResolvedValueOnce({
    ...page, items: [unavailable], facts_status: 'unavailable', verified_zero_switch_observations: null,
  })
  const wrapper = mount(Panel, { props })
  await flushPromises()
  expect(wrapper.text()).toContain('当前 Dynamic 事实不可用')
  expect(wrapper.text()).toContain('TEST unplanned AP')
  expect(wrapper.findAll('td')[9].text()).toBe('未知')
  expect(wrapper.text()).not.toContain('已验证零邻居')
  wrapper.unmount()
})

it('passes exact cursor and discards a late previous-site page', async () => {
  let resolve!: (p: TracksideApBusinessPage) => void
  mocks.getTracksideApBusinessPage.mockResolvedValueOnce({ ...page, next_cursor: row.fit_ap_id })
    .mockReturnValueOnce(new Promise(done => { resolve = done }))
    .mockResolvedValueOnce({ ...page, site_id: '9007199254740997', launch_id: 'b'.repeat(32), items: [] })
  const wrapper = mount(Panel, { props })
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '下一页')!.trigger('click')
  const [, options] = mocks.getTracksideApBusinessPage.mock.calls[1]
  expect(options.after).toBe(row.fit_ap_id)
  await wrapper.setProps({ siteId: '9007199254740997', launchId: 'b'.repeat(32) })
  expect(options.signal.aborted).toBe(true)
  resolve(page)
  await flushPromises()
  // A two-prop switch must not issue an intermediate mismatched site/launch
  // request, even though the previous page is invalidated synchronously.
  expect(mocks.getTracksideApBusinessPage).toHaveBeenCalledTimes(3)
  expect(mocks.getTracksideApBusinessPage.mock.calls[2][0]).toEqual({
    siteId: '9007199254740997', launchId: 'b'.repeat(32),
  })
  expect(wrapper.text()).not.toContain('TEST unplanned AP')
  expect(wrapper.text()).toContain('当前页面无 FIT-AP 资源')
  wrapper.unmount()
})
