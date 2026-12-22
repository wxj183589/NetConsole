// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ getV2CollectionHistory: vi.fn(), getV2CollectionHistoryRaw: vi.fn() }))
vi.mock('../../api/v2CollectionHistory', () => mocks)
import Panel from './V2CollectionHistoryPanel.vue'

const props = {
  siteId: '9007199254740993', launchId: 'a'.repeat(32), operation: 'FIT_AP_OPTICAL' as const,
  deviceId: '9007199254740994', addressId: '9007199254740995',
}

afterEach(() => Object.values(mocks).forEach(mock => mock.mockReset()))

it('queries the formal History index and replays the linked Raw evidence', async () => {
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    site_id: props.siteId, launch_id: props.launchId, operation: props.operation,
    device_id: props.deviceId, address_id: props.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX',
    items: [{
      task_id: '12', session_id: '13', site_id: props.siteId, operation: props.operation,
      source_id: '2', generation_id: '3', device_id: props.deviceId, address_id: props.addressId,
      role: 'PRIMARY', observed_at_ns: '101', outcome: 'OBSERVED', fact_count: 1,
      raw_receipt_sha256: 'a'.repeat(64), raw_file_id: 'b'.repeat(32), receipt_file_id: 'c'.repeat(32),
      raw_locator: 'fit_ap_optical/session-13/1.raw',
    }],
  })
  mocks.getV2CollectionHistoryRaw.mockResolvedValueOnce(new TextEncoder().encode('optical raw'))
  const wrapper = mount(Panel, { props })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(mocks.getV2CollectionHistory).toHaveBeenCalledWith({
    siteId: props.siteId, launchId: props.launchId, operation: props.operation,
    deviceId: props.deviceId, addressId: props.addressId,
  }, { limit: 20 })
  await wrapper.findAll('button').find(button => button.text() === '回放 Raw')!.trigger('click')
  await flushPromises()
  expect(mocks.getV2CollectionHistoryRaw).toHaveBeenCalledWith(
    { siteId: props.siteId, launchId: props.launchId }, '12',
  )
  expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('optical raw')
  wrapper.unmount()
})

it('accepts AC Mesh-Link as the formal History and Raw replay operation', async () => {
  const meshProps = { ...props, operation: 'AC_MESH_LINK' as const }
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    site_id: meshProps.siteId, launch_id: meshProps.launchId, operation: meshProps.operation,
    device_id: meshProps.deviceId, address_id: meshProps.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [],
  })
  const wrapper = mount(Panel, { props: meshProps })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(mocks.getV2CollectionHistory).toHaveBeenCalledWith({
    siteId: meshProps.siteId, launchId: meshProps.launchId, operation: 'AC_MESH_LINK',
    deviceId: meshProps.deviceId, addressId: meshProps.addressId,
  }, { limit: 20 })
  wrapper.unmount()
})
