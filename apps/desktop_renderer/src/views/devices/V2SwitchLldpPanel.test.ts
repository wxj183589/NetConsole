// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import type { SwitchLldpPage } from '../../api/v2SwitchLldpScope'

const mocks = vi.hoisted(() => ({ getSwitchLldpPage: vi.fn() }))
vi.mock('../../api/v2SwitchLldp', () => mocks)
import Panel from './V2SwitchLldpPanel.vue'

const props = {
  siteId: '9007199254740993', launchId: 'a'.repeat(32), deviceId: 9,
  addresses: [{ address_id: 12, role: 'PRIMARY', address: '192.0.2.12' }],
}
const absent: SwitchLldpPage = {
  site_id: props.siteId, launch_id: props.launchId, device_id: 9, address_id: 12,
  status: 'absent', observed_at_ns: null, next_cursor: null, items: [],
}
const observed: SwitchLldpPage = { ...absent, status: 'observed', observed_at_ns: '900719925474099301' }

afterEach(() => mocks.getSwitchLldpPage.mockReset())

it('distinguishes absent, observed zero with exact time, and unavailable', async () => {
  mocks.getSwitchLldpPage.mockResolvedValueOnce(absent)
    .mockResolvedValueOnce(observed).mockRejectedValueOnce(new Error('unavailable'))
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  expect(wrapper.text()).toContain('无当前 LLDP 观测记录')
  expect(wrapper.text()).not.toContain('0 个邻居')
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('已验证：0 个邻居')
  expect(wrapper.text()).toContain(observed.observed_at_ns)
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toContain('数据不可用')
  wrapper.unmount()
})

it('uses the exact cursor and aborts on device scope change', async () => {
  const cursor = 'b'.repeat(64) + ':1'
  let resolve!: (page: SwitchLldpPage) => void
  mocks.getSwitchLldpPage.mockResolvedValueOnce({
    ...observed, items: [{ local_interface: 'GE1/0/3', neighbor_sysname: 'reported peer' }], next_cursor: cursor,
  }).mockReturnValueOnce(new Promise(done => { resolve = done }))
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  expect(wrapper.text()).toContain('reported peer')
  await wrapper.findAll('button').find(button => button.text() === '下一页')!.trigger('click')
  const args = mocks.getSwitchLldpPage.mock.calls[1]
  expect(args[0]).toEqual({
    siteId: props.siteId, launchId: props.launchId, deviceId: 9, addressId: '12',
  })
  expect(args[1].cursor).toBe(cursor)
  await wrapper.setProps({ deviceId: 15 })
  expect(args[1].signal.aborted).toBe(true)
  resolve(observed)
  await flushPromises()
  expect(wrapper.text()).not.toContain('0 个邻居')
  wrapper.unmount()
})
