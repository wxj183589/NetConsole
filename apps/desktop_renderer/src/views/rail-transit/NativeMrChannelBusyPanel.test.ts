// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ canRequestV2NativeCollection: vi.fn(), requestV2NativeCollection: vi.fn(), recover: vi.fn() }))
vi.mock('../../platform/v2NativeCollection', () => ({
  canRequestV2NativeCollection: mocks.canRequestV2NativeCollection,
  requestV2NativeCollection: mocks.requestV2NativeCollection,
}))
vi.mock('../../platform/runtime', () => ({ getPlatformAdapter: () => ({ recoverV2NativeCollection: mocks.recover }) }))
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

it('recovers the original Radio when an unconfirmed collection finishes after the detail closes', async () => {
  mocks.canRequestV2NativeCollection.mockReturnValue(true)
  let finish!: (result: { status: 'unconfirmed' }) => void
  mocks.requestV2NativeCollection.mockReturnValue(new Promise(resolve => { finish = resolve }))
  mocks.recover.mockResolvedValueOnce({ status: 'unconfirmed' }).mockResolvedValueOnce({ status: 'drained' })
  const props = {
    siteId: '8', launchId: 'b'.repeat(32), deviceId: '10', addressId: '11',
    addressRole: 'BACKUP' as const, operation: 'MR_RADIO_STATISTICS' as const,
  }
  const collect = '[data-testid="collect-mr-radio-statistics"]'
  const recover = '[data-testid="recover-mr-radio-statistics"]'
  const original = mount(Panel, { props })
  await original.get('select').setValue('3')
  await original.get(collect).trigger('click')
  original.unmount()
  const reopened = mount(Panel, { props })
  expect(reopened.get(collect).attributes('disabled')).toBeDefined()
  finish({ status: 'unconfirmed' })
  await flushPromises()
  expect(reopened.get(recover).text()).toContain('Radio 3')
  await reopened.setProps({ addressId: '12', addressRole: 'PRIMARY' })
  expect(reopened.find(recover).exists()).toBe(false)
  await reopened.setProps({ addressId: '11', addressRole: 'BACKUP' })
  await reopened.get(recover).trigger('click')
  await flushPromises()
  expect(reopened.get('[role="status"]').text()).toContain('仍未确认排空')
  await reopened.get(recover).trigger('click')
  await flushPromises()
  expect(reopened.find(recover).exists()).toBe(false)
  const scope = { operation: 'mr-radio-statistics', deviceId: '10', addressId: '11', radio: 3 }
  expect(mocks.recover.mock.calls).toEqual([[scope], [scope]])
  expect(mocks.requestV2NativeCollection).toHaveBeenCalledTimes(1)
  reopened.unmount()
})
