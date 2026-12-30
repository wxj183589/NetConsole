// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ canRequestV2NativeCollection: vi.fn(), requestV2NativeCollection: vi.fn() }))
vi.mock('../../platform/v2NativeCollection', () => mocks)
vi.mock('../devices/V2CollectionHistoryPanel.vue', () => ({ default: { template: '<div data-testid="channel-busy-history" />' } }))

import Panel from './NativeMrChannelBusyPanel.vue'

afterEach(() => Object.values(mocks).forEach(mock => mock.mockReset()))

it('passes the selected radio through the formal Electron collection request and mounts History', async () => {
  mocks.canRequestV2NativeCollection.mockReturnValue(true)
  mocks.requestV2NativeCollection.mockResolvedValue({ status: 'observed', task_id: '12', session_id: '13', count: 2 })
  const wrapper = mount(Panel, { props: {
    siteId: '8', launchId: 'a'.repeat(32), deviceId: '10', addressId: '11', addressRole: 'BACKUP',
  } })
  wrapper.get('[data-testid="channel-busy-history"]')
  expect(wrapper.get('[data-testid="collect-mr-channel-busy"]').attributes('disabled')).toBeUndefined()
  const radioSelect = wrapper.get('[aria-label="Channel Busy Radio"]')
  ;(radioSelect.element as HTMLSelectElement).value = '3'
  await radioSelect.trigger('change')
  await wrapper.get('[data-testid="collect-mr-channel-busy"]').trigger('click')
  await flushPromises()
  expect(mocks.requestV2NativeCollection).toHaveBeenCalledExactlyOnceWith({
    operation: 'mr-channel-busy', deviceId: '10', addressId: '11', radio: 3,
  })
  expect(wrapper.get('[role="status"]').text()).toContain('Radio 3')
  wrapper.unmount()
})

it('keeps collection disabled when the V2 runtime does not advertise the operation', async () => {
  mocks.canRequestV2NativeCollection.mockReturnValue(false)
  const wrapper = mount(Panel, { props: {
    siteId: '8', launchId: 'a'.repeat(32), deviceId: '10', addressId: '11', addressRole: 'PRIMARY',
  } })
  expect(wrapper.get('[data-testid="collect-mr-channel-busy"]').attributes('disabled')).toBeDefined()
  expect(mocks.requestV2NativeCollection).not.toHaveBeenCalled()
  wrapper.unmount()
})


it('requires an explicit Radio selection for native MR statistics and clears it for a new address', async () => {
  mocks.canRequestV2NativeCollection.mockReturnValue(true)
  mocks.requestV2NativeCollection.mockResolvedValue({ status: 'raw_only' })
  const wrapper = mount(Panel, { props: {
    siteId: '8', launchId: 'a'.repeat(32), deviceId: '10', addressId: '11', addressRole: 'BACKUP', operation: 'MR_RADIO_STATISTICS',
  } })
  const collect = '[data-testid="collect-mr-radio-statistics"]'
  expect(wrapper.get(collect).attributes('disabled')).toBeDefined()
  await wrapper.get('select').setValue('3')
  await wrapper.get(collect).trigger('click')
  await flushPromises()
  expect(mocks.requestV2NativeCollection).toHaveBeenCalledExactlyOnceWith({
    operation: 'mr-radio-statistics', deviceId: '10', addressId: '11', radio: 3,
  })
  expect(wrapper.get('[role="status"]').text()).toContain('Radio 3')
  await wrapper.setProps({ addressId: '12', addressRole: 'PRIMARY' })
  expect(wrapper.get(collect).attributes('disabled')).toBeDefined()
  expect(wrapper.find('[role="status"]').exists()).toBe(false)
  wrapper.unmount()
})
