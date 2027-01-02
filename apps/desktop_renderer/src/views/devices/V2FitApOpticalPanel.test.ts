// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import type { FitApOpticalPage } from '../../api/v2FitApOpticalScope'

const mocks = vi.hoisted(() => ({ getFitApOpticalPage: vi.fn() }))
vi.mock('../../api/v2FitApOptical', () => mocks)
import V2FitApOpticalPanel from './V2FitApOpticalPanel.vue'

const props = {
  siteId: '9007199254740993', launchId: 'a'.repeat(32), fitApId: 9,
  addresses: [{ address_id: 12, role: 'PRIMARY', address: '192.0.2.12' }],
}
const empty: FitApOpticalPage = {
  site_id: props.siteId, launch_id: props.launchId, fit_ap_id: 9,
  address_id: 12, next_cursor: null, items: [],
}

afterEach(() => mocks.getFitApOpticalPage.mockReset())

it('renders null without fabricating zero; pages with exact address and cursor', async () => {
  mocks.getFitApOpticalPage.mockResolvedValueOnce({
    ...empty, next_cursor: 'GE1/0/2', items: [{
      interface: 'GE1/0/2', ac_id: 1, source_id: 2, generation_id: 3,
      observed_at_ns: '900719925474099300', rx_dbm: null, tx_dbm: 0,
      module_status: 'failed', optical_status: 'alarm',
    }],
  }).mockResolvedValueOnce(empty)
  const wrapper = mount(V2FitApOpticalPanel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  expect(wrapper.findAll('td').map(cell => cell.text())).toEqual([
    'GE1/0/2', 'failed / alarm', '未记录', '0', '900719925474099300', '1',
  ])
  await wrapper.findAll('button').find(button => button.text() === '下一页')!.trigger('click')
  await flushPromises()
  expect(mocks.getFitApOpticalPage).toHaveBeenLastCalledWith({
    siteId: props.siteId, launchId: props.launchId, fitApId: 9, addressId: '12',
  }, { after: 'GE1/0/2', signal: expect.any(AbortSignal) })
  expect(wrapper.text()).toContain('本页无已验证')
  wrapper.unmount()
})

it.each([{role:'BACKUP'}, {address:'192.0.2.77'}])('invalidates the selected address on %o', async change => {
  mocks.getFitApOpticalPage.mockResolvedValueOnce(empty)
  const wrapper = mount(V2FitApOpticalPanel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  expect(wrapper.text()).toContain('本页无已验证')
  await wrapper.setProps({addresses:[{...props.addresses[0]!, ...change}]})
  expect(wrapper.get('select').element.value).toBe('')
  expect(wrapper.text()).not.toContain('本页无已验证')
  wrapper.unmount()
})

it('ignores old launch completion and distinguishes unavailable from empty', async () => {
  let resolve!: (page: FitApOpticalPage) => void
  mocks.getFitApOpticalPage.mockReturnValueOnce(new Promise(done => { resolve = done }))
    .mockRejectedValueOnce(new Error('unavailable'))
  const wrapper = mount(V2FitApOpticalPanel, { props })
  await wrapper.get('select').setValue('12')
  const signal = mocks.getFitApOpticalPage.mock.calls[0][1].signal as AbortSignal
  await wrapper.setProps({ launchId: 'b'.repeat(32) })
  expect(signal.aborted).toBe(true)
  resolve(empty)
  await flushPromises()
  expect(wrapper.text()).not.toContain('本页无已验证')
  await wrapper.get('select').setValue('12')
  await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toContain('不可用')
  expect(wrapper.text()).not.toContain('本页无已验证')
  wrapper.unmount()
})

it('keeps the verified page when a next-page read fails and retries its cursor', async () => {
  mocks.getFitApOpticalPage.mockResolvedValueOnce({
    ...empty,
    next_cursor: 'GE1/0/2',
    items: [{
      interface: 'GE1/0/2', ac_id: 1, source_id: 2, generation_id: 3,
      observed_at_ns: '900719925474099300', rx_dbm: -2, tx_dbm: -1,
      module_status: 'ok', optical_status: 'normal',
    }],
  }).mockRejectedValueOnce(new Error('next page unavailable')).mockResolvedValueOnce(empty)
  const wrapper = mount(V2FitApOpticalPanel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '下一页')!.trigger('click')
  await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toContain('不可用')
  expect(wrapper.text()).toContain('GE1/0/2')
  expect(wrapper.text()).not.toContain('本页无已验证')
  await wrapper.findAll('button').find(button => button.text() === '重试')!.trigger('click')
  await flushPromises()
  expect(mocks.getFitApOpticalPage).toHaveBeenLastCalledWith({
    siteId: props.siteId, launchId: props.launchId, fitApId: 9, addressId: '12',
  }, { after: 'GE1/0/2', signal: expect.any(AbortSignal) })
  expect(wrapper.text()).toContain('本页无已验证')
  wrapper.unmount()
})
