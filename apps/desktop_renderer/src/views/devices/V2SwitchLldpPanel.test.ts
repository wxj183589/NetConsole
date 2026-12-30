// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { SwitchLldpPage } from '../../api/v2SwitchLldpScope'
import type { V2CollectionHistoryItem } from '../../api/v2CollectionHistory'

const mocks = vi.hoisted(() => ({
  runtimeOperations: [] as string[], canNative: vi.fn(), requestNative: vi.fn(), recoverNative: vi.fn(),
  getSwitchLldpPage: vi.fn(), getSwitchLldpCollectionStatus: vi.fn(), collectSwitchLldp: vi.fn(),
  getSwitchPortInventory: vi.fn(), canRequestSwitchPortInventory: vi.fn(), requestSwitchPortInventoryCollection: vi.fn(),
  getV2CollectionHistory: vi.fn(), readExactSwitchHistory: vi.fn(),
}))
vi.mock('../../api/v2SwitchLldp', () => mocks)
vi.mock('../../api/v2CollectionHistory', () => ({
  getV2CollectionHistory: mocks.getV2CollectionHistory,
  getV2CollectionHistoryRaw: vi.fn(), getV2CollectionHistoryRawEvidence: vi.fn(),
  getV2ImportedMrMeshHistory: vi.fn(), getV2ImportedResourceHistory: vi.fn(),
}))
vi.mock('../../api/v2PersistentTaskHistory', () => ({ readExactSwitchHistory: mocks.readExactSwitchHistory }))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => ({ hostType: 'electron', v2RuntimeCollectionOperations: mocks.runtimeOperations }),
  getPlatformAdapter: () => ({ recoverV2NativeCollection: mocks.recoverNative }),
}))
vi.mock('../../platform/v2NativeCollection', () => ({
  canRequestV2NativeCollection: mocks.canNative, requestV2NativeCollection: mocks.requestNative,
}))
vi.mock('../../api/v2SwitchPortInventory', () => ({
  getSwitchPortInventory: mocks.getSwitchPortInventory,
  canRequestSwitchPortInventory: mocks.canRequestSwitchPortInventory,
  requestSwitchPortInventoryCollection: mocks.requestSwitchPortInventoryCollection,
}))
import Panel from './V2SwitchLldpPanel.vue'
import V2CollectionHistoryPanel from './V2CollectionHistoryPanel.vue'

const props = {
  siteId: '9007199254740993', launchId: 'a'.repeat(32), deviceId: 9,
  addresses: [{ address_id: 12, role: 'PRIMARY', address: '192.0.2.12' }],
}
const absent: SwitchLldpPage = {
  site_id: props.siteId, launch_id: props.launchId, device_id: 9, address_id: 12,
  status: 'absent', observed_at_ns: null, evidence: null, next_cursor: null, items: [],
}
const observed: SwitchLldpPage = { ...absent, status: 'observed', observed_at_ns: '900719925474099301', evidence: 'a'.repeat(64) }

const availability = (collection_available: boolean) => ({
  site_id: props.siteId, launch_id: props.launchId, device_id: 9, address_id: 12, collection_available,
})
beforeEach(() => {
  mocks.getSwitchLldpCollectionStatus.mockResolvedValue(availability(false))
  mocks.getV2CollectionHistory.mockResolvedValue({ items: [], next_cursor: null })
})
afterEach(() => {
  mocks.runtimeOperations = []; mocks.canNative.mockReset(); mocks.requestNative.mockReset(); mocks.recoverNative.mockReset()
  mocks.getSwitchLldpPage.mockReset()
  mocks.getSwitchLldpCollectionStatus.mockReset()
  mocks.collectSwitchLldp.mockReset()
  mocks.getSwitchPortInventory.mockReset()
  mocks.readExactSwitchHistory.mockReset()
  mocks.canRequestSwitchPortInventory.mockReset().mockReturnValue(false)
  mocks.requestSwitchPortInventoryCollection.mockReset()
  mocks.getV2CollectionHistory.mockReset()
})

it('restores the prior port snapshot from verified History Facts after panel remount', async () => {
  const current = {
    ...absent, status: 'observed' as const, observed_at_ns: '200', evidence: 'b'.repeat(64),
    items: [{ interface_name: 'GE1/0/1', link_status: 'DOWN', neighbor_sysname: 'Current-Peer' }],
  }
  const prior = {
    ...current, observed_at_ns: '100', evidence: 'a'.repeat(64),
    items: [{ interface_name: 'GE1/0/1', link_status: 'UP', neighbor_sysname: 'Previous-Peer' }],
  }
  mocks.getSwitchPortInventory.mockResolvedValue(current)
  mocks.getV2CollectionHistory.mockResolvedValue({ items: [
    { task_id: '21', session_id: '31', operation: 'SWITCH_PORT_INVENTORY', outcome: 'OBSERVED',
      observed_at_ns: '100', role: 'PRIMARY', device_id: '9', address_id: '12', fact_count: 1,
      raw_receipt_sha256: 'a'.repeat(64) },
    { task_id: '22', session_id: '32', operation: 'SWITCH_PORT_INVENTORY', outcome: 'OBSERVED',
      observed_at_ns: '200', role: 'PRIMARY', device_id: '9', address_id: '12', fact_count: 1,
      raw_receipt_sha256: 'c'.repeat(64) },
  ], next_cursor: null })
  mocks.readExactSwitchHistory.mockResolvedValue(prior)

  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()

  expect(mocks.getV2CollectionHistory).toHaveBeenCalledWith({
    siteId: props.siteId, launchId: props.launchId, operation: 'SWITCH_PORT_INVENTORY',
    deviceId: '9', addressId: '12', role: 'PRIMARY',
  }, { limit: 100, signal: expect.any(AbortSignal) })
  expect(mocks.readExactSwitchHistory.mock.calls[0][1]).toMatchObject({
    task_id: '21', session_id: '31', operation: 'SWITCH_PORT_INVENTORY', completed_at_ns: '100',
  })
  expect(wrapper.text()).toContain('与上次 Current 相比')
  expect(wrapper.text()).toContain('链路状态 UP → DOWN')
  expect(wrapper.text()).toContain('LLDP 邻居 Previous-Peer → Current-Peer')
  wrapper.unmount()
})

it('finds the latest verified port snapshot beyond the first History page', async () => {
  const current = {
    ...absent, status: 'observed' as const, observed_at_ns: '200', evidence: 'b'.repeat(64),
    items: [{ interface_name: 'GE1/0/1', link_status: 'DOWN', neighbor_sysname: 'Current-Peer' }],
  }
  const olderFailures = Array.from({ length: 100 }, (_, index) => ({
    task_id: String(1000 + index), session_id: String(2000 + index), operation: 'SWITCH_PORT_INVENTORY',
    outcome: 'FAILED' as const, observed_at_ns: String(index + 1), role: 'PRIMARY' as const,
  }))
  const previous: V2CollectionHistoryItem = {
    task_id: '1200', session_id: '2200', operation: 'SWITCH_PORT_INVENTORY', outcome: 'OBSERVED',
    observed_at_ns: '150', role: 'PRIMARY', device_id: '9', address_id: '12', fact_count: 1,
    site_id: props.siteId, source_id: '3', generation_id: '4', raw_receipt_sha256: 'a'.repeat(64),
    raw_file_id: 'raw-file', receipt_file_id: 'receipt-file', raw_locator: 'switch/session/1.raw',
  }
  const currentHistory: V2CollectionHistoryItem = {
    ...previous, task_id: '1201', session_id: '2201', observed_at_ns: '200', raw_receipt_sha256: 'b'.repeat(64),
  }
  mocks.getSwitchPortInventory.mockResolvedValue(current)
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    items: olderFailures, next_cursor: { observed_at_ns: '100', task_id: '1099' },
  }).mockResolvedValueOnce({ items: [previous, currentHistory], next_cursor: null })
  mocks.readExactSwitchHistory.mockResolvedValue({
    ...current, observed_at_ns: 150, evidence: 'a'.repeat(64),
    items: [{ interface_name: 'GE1/0/1', link_status: 'UP', neighbor_sysname: 'Previous-Peer' }],
  })

  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()

  expect(mocks.getV2CollectionHistory).toHaveBeenCalledTimes(2)
  expect(mocks.getV2CollectionHistory).toHaveBeenNthCalledWith(2, expect.anything(), {
    afterObservedAtNs: '100', afterTaskId: '1099', limit: 100, signal: expect.any(AbortSignal),
  })
  expect(mocks.readExactSwitchHistory.mock.calls[0][1]).toMatchObject({ task_id: '1200' })
  expect(wrapper.text()).toContain('Previous-Peer')
  expect(wrapper.text()).toContain('Current-Peer')
  wrapper.unmount()
})

it('uses the task order to restore a prior snapshot with the same observation timestamp', async () => {
  const current = {
    ...absent, status: 'observed' as const, observed_at_ns: '200', evidence: 'b'.repeat(64),
    items: [{ interface_name: 'GE1/0/1', link_status: 'DOWN', neighbor_sysname: 'Current-Peer' }],
  }
  const prior: V2CollectionHistoryItem = {
    task_id: '21', session_id: '31', operation: 'SWITCH_PORT_INVENTORY', outcome: 'OBSERVED',
    observed_at_ns: '200', role: 'PRIMARY', device_id: '9', address_id: '12', fact_count: 1,
    site_id: props.siteId, source_id: '3', generation_id: '4', raw_receipt_sha256: 'a'.repeat(64),
    raw_file_id: 'raw-file', receipt_file_id: 'receipt-file', raw_locator: 'switch/session/1.raw',
  }
  const currentHistory: V2CollectionHistoryItem = {
    ...prior, task_id: '22', session_id: '32', raw_receipt_sha256: current.evidence,
  }
  mocks.getSwitchPortInventory.mockResolvedValue(current)
  mocks.getV2CollectionHistory.mockResolvedValue({ items: [prior, currentHistory], next_cursor: null })
  mocks.readExactSwitchHistory.mockResolvedValue({
    ...current, observed_at_ns: 200, evidence: prior.raw_receipt_sha256,
    items: [{ interface_name: 'GE1/0/1', link_status: 'UP', neighbor_sysname: 'Previous-Peer' }],
  })

  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()

  expect(mocks.readExactSwitchHistory.mock.calls[0][1]).toMatchObject({ task_id: prior.task_id, session_id: prior.session_id })
  expect(wrapper.text()).toContain('Previous-Peer')
  expect(wrapper.text()).toContain('Current-Peer')
  wrapper.unmount()
})

it('compares switch port facts and ignores sub-tolerance optical power jitter', async () => {
  const current = {
    ...absent, status: 'observed' as const, observed_at_ns: '200', evidence: 'b'.repeat(64),
    items: [{
      interface_name: 'GE1/0/1', link_status: 'UP', description: '备用上联', speed: '10G', vlan: '20',
      module_serial_number: 'SN-2', rx_power: '-9.85 dBm', tx_power: '-4.75 dBm', rx_low_alarm: '-18 dBm',
    }],
  }
  const prior = {
    ...current, observed_at_ns: '100', evidence: 'a'.repeat(64),
    items: [{
      interface_name: 'GE1/0/1', link_status: 'UP', description: '临时上联', speed: '1G', vlan: '10',
      module_serial_number: 'SN-1', rx_power: '-10.00 dBm', tx_power: '-5.00 dBm', rx_low_alarm: '-20 dBm',
    }],
  }
  mocks.getSwitchPortInventory.mockResolvedValue(current)
  mocks.getV2CollectionHistory.mockResolvedValue({ items: [
    { task_id: '21', session_id: '31', operation: 'SWITCH_PORT_INVENTORY', outcome: 'OBSERVED',
      observed_at_ns: '100', role: 'PRIMARY', device_id: '9', address_id: '12', fact_count: 1,
      raw_receipt_sha256: 'a'.repeat(64) },
    { task_id: '22', session_id: '32', operation: 'SWITCH_PORT_INVENTORY', outcome: 'OBSERVED',
      observed_at_ns: '200', role: 'PRIMARY', device_id: '9', address_id: '12', fact_count: 1,
      raw_receipt_sha256: 'c'.repeat(64) },
  ], next_cursor: null })
  mocks.readExactSwitchHistory.mockResolvedValue(prior)

  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()

  const changes = wrapper.get('[aria-label="端口与 LLDP 变化"]').text()
  expect(changes).toContain('描述 临时上联 → 备用上联')
  expect(changes).toContain('速率 1G → 10G')
  expect(changes).toContain('VLAN 10 → 20')
  expect(changes).toContain('模块序列号 SN-1 → SN-2')
  expect(changes).toContain('Tx 光功率 -5.00 dBm → -4.75 dBm')
  expect(changes).toContain('Rx 低告警 -20 dBm → -18 dBm')
  expect(changes).not.toContain('Rx 光功率')
  wrapper.unmount()
})

it('keeps a verified Current snapshot when optional History comparison is unavailable', async () => {
  const current = {
    ...absent, status: 'observed' as const, observed_at_ns: '200', evidence: 'b'.repeat(64),
    items: [{ interface_name: 'GE1/0/1', link_status: 'UP' }],
  }
  mocks.getSwitchPortInventory.mockResolvedValue(current)
  mocks.getV2CollectionHistory.mockRejectedValue(new Error('history unavailable'))

  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()

  expect(wrapper.text()).toContain('当前端口 Current 已读取')
  expect(wrapper.text()).toContain('GE1/0/1')
  expect(wrapper.text()).toContain('history unavailable')
  expect(wrapper.find('[aria-label="SWITCH_PORT_INVENTORY 当前端口"]').exists()).toBe(true)
  wrapper.unmount()
})

it('distinguishes absent, observed zero with exact time, and preserves a failed refresh', async () => {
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
  expect(wrapper.text()).toContain(observed.evidence)
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toContain('已保留上次已核证')
  expect(wrapper.text()).toContain(observed.observed_at_ns)
  wrapper.unmount()
})

it('shows the backend LLDP association evidence for each current neighbor', async () => {
  mocks.getSwitchLldpPage.mockResolvedValue({
    ...observed,
    items: [{ local_interface: 'GE1/0/1', neighbor_sysname: 'Trackside-A', neighbor_ip: '192.0.2.50' }],
    association_basis: 'CURRENT_STATIC_MANAGEMENT_ADDRESS',
    neighbor_associations: [{ state: 'AMBIGUOUS', device_id: null, address_id: null, role: null }],
  })
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  expect(wrapper.text()).toContain('管理地址关联有歧义')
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

it('preserves the verified LLDP page when a continuation request fails', async () => {
  const cursor = 'd'.repeat(64) + ':1'
  mocks.getSwitchLldpPage.mockResolvedValueOnce({
    ...observed, items: [{ local_interface: 'GE1/0/3', neighbor_sysname: 'verified first-page peer' }], next_cursor: cursor,
  }).mockRejectedValueOnce(new Error('continuation unavailable')).mockResolvedValueOnce({
    ...observed, items: [{ local_interface: 'GE1/0/4', neighbor_sysname: 'verified second-page peer' }], next_cursor: null,
  })
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()

  await wrapper.get('[data-testid="switch-lldp-next-page"]').trigger('click')
  await flushPromises()

  expect(mocks.getSwitchLldpPage).toHaveBeenCalledTimes(2)
  expect(wrapper.text()).toContain('verified first-page peer')
  expect(wrapper.text()).toContain(observed.evidence)
  expect(wrapper.find('[role=alert]').exists()).toBe(true)
  await wrapper.get('[data-testid="switch-lldp-next-page"]').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('verified second-page peer')
  expect(wrapper.text()).not.toContain('verified first-page peer')
  mocks.getSwitchLldpPage.mockResolvedValueOnce({...observed,next_cursor:cursor})
  await wrapper.get('[data-testid="switch-lldp-previous"]').trigger('click')
  await flushPromises()
  expect(mocks.getSwitchLldpPage.mock.lastCall?.[1].cursor).toBeUndefined()
  expect(wrapper.text()).toContain('第 1 页')
  expect(wrapper.find('[data-testid="switch-lldp-previous"]').exists()).toBe(false)
  wrapper.unmount()
})

it('preserves the verified LLDP page when a first-page refresh fails', async () => {
  const firstPage = {
    ...observed,
    next_cursor: 'e'.repeat(64) + ':1',
    items: [{ local_interface: 'GE1/0/5', neighbor_sysname: 'verified refresh peer' }],
  }
  mocks.getSwitchLldpPage.mockResolvedValueOnce(firstPage)
    .mockRejectedValueOnce(new Error('refresh unavailable'))
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '返回首页')!.trigger('click')
  await flushPromises()

  expect(wrapper.text()).toContain('verified refresh peer')
  expect(wrapper.get('[role=alert]').text()).toContain('已保留上次已核证')
  expect(wrapper.find('[data-testid="switch-lldp-next-page"]').exists()).toBe(true)
  wrapper.unmount()
})

it('isolates same-site management-address changes from late LLDP and port pages', async () => {
  let resolveLldp!: (page: SwitchLldpPage) => void
  let resolvePorts!: (page: unknown) => void
  const backup = { ...observed, address_id: 13 }
  const cursor = 'c'.repeat(64) + ':1'
  mocks.getSwitchLldpPage.mockReturnValueOnce(new Promise(resolve => { resolveLldp = resolve }))
    .mockResolvedValueOnce({ ...backup, items: [{ local_interface: 'Backup-Port', neighbor_sysname: 'Backup-Peer' }], next_cursor: cursor })
    .mockResolvedValueOnce({ ...backup, items: [{ local_interface: 'Backup-Next', neighbor_sysname: 'Backup-Next-Peer' }] })
  mocks.getSwitchPortInventory.mockReturnValueOnce(new Promise(resolve => { resolvePorts = resolve }))
    .mockResolvedValueOnce({ ...backup, items: [{ interface_name: 'Backup-Inventory', link_status: 'UP' }] })
  const wrapper = mount(Panel, { props: { ...props, addresses: [
    ...props.addresses, { address_id: 13, role: 'BACKUP', address: '192.0.2.13' },
  ] } })
  await wrapper.get('select').setValue('12')
  const lldpSignal = mocks.getSwitchLldpPage.mock.calls[0][1].signal
  const portSignal = mocks.getSwitchPortInventory.mock.calls[0][1]
  await wrapper.get('select').setValue('13')
  await flushPromises()
  expect(lldpSignal.aborted).toBe(true)
  expect(portSignal.aborted).toBe(true)
  resolveLldp({ ...observed, items: [{ local_interface: 'Primary-Late', neighbor_sysname: 'Primary-Late-Peer' }] })
  resolvePorts({ ...observed, items: [{ interface_name: 'Primary-Late-Inventory', link_status: 'DOWN' }] })
  await flushPromises()
  expect(wrapper.text()).not.toContain('Primary-Late')
  expect(wrapper.text()).toContain('Backup-Peer')
  expect(wrapper.text()).toContain('Backup-Inventory')
  await wrapper.findAll('button').find(button => button.text() === '下一页')!.trigger('click')
  await flushPromises()
  expect(mocks.getSwitchLldpPage).toHaveBeenNthCalledWith(3, {
    siteId: props.siteId, launchId: props.launchId, deviceId: 9, addressId: '13',
  }, { cursor, signal: expect.any(AbortSignal) })
  expect(wrapper.text()).toContain('Backup-Next-Peer')
  expect(wrapper.text()).not.toContain('Primary-Late')
  wrapper.unmount()
})

it.each([
  { role: 'BACKUP', address: '192.0.2.12' },
  { role: 'PRIMARY', address: '192.0.2.99' },
])('invalidates the selected address when its registered content changes to $role $address', async (changed) => {
  let finishLldp!: (page: SwitchLldpPage) => void
  let finishPorts!: (page: unknown) => void
  mocks.getSwitchLldpPage.mockReturnValue(new Promise(resolve => { finishLldp = resolve }))
  mocks.getSwitchPortInventory.mockReturnValue(new Promise(resolve => { finishPorts = resolve }))
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  const lldpSignal = mocks.getSwitchLldpPage.mock.calls[0][1].signal
  const portSignal = mocks.getSwitchPortInventory.mock.calls[0][1]
  await wrapper.setProps({ addresses: props.addresses.map(address => ({ ...address })) })
  expect((wrapper.get('select').element as HTMLSelectElement).value).toBe('12')
  expect(lldpSignal.aborted).toBe(false)
  await wrapper.setProps({ addresses: [{ address_id: 12, ...changed }] })
  expect((wrapper.get('select').element as HTMLSelectElement).value).toBe('')
  expect(lldpSignal.aborted).toBe(true)
  expect(portSignal.aborted).toBe(true)
  finishLldp({ ...observed, items: [{ local_interface: 'Previous-LLDP' }] })
  finishPorts({ ...observed, items: [{ interface_name: 'Previous-Port' }] })
  await flushPromises()
  expect(wrapper.text()).not.toContain('Previous-')
  expect(wrapper.find('[aria-label="SWITCH_PORT_INVENTORY 当前端口"]').exists()).toBe(false)
  wrapper.unmount()
})

it('offers one explicit POST only for exact available scope, then refreshes true zero observation', async () => {
  mocks.getSwitchLldpCollectionStatus.mockResolvedValueOnce(availability(true))
  mocks.getSwitchLldpPage.mockResolvedValueOnce(absent).mockResolvedValueOnce(observed)
  mocks.collectSwitchLldp.mockResolvedValueOnce({
    site_id: props.siteId, launch_id: props.launchId, device_id: 9, address_id: 12,
    session_id: '9007199254740994', status: 'observed', count: 0,
  })
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  expect(mocks.collectSwitchLldp).not.toHaveBeenCalled()
  await wrapper.findAll('button').find(button => button.text() === '采集一次 LLDP')!.trigger('click')
  await flushPromises()
  expect(mocks.collectSwitchLldp).toHaveBeenCalledTimes(1)
  expect(mocks.collectSwitchLldp.mock.calls[0][0]).toEqual({
    siteId: props.siteId, launchId: props.launchId, deviceId: 9, addressId: '12',
  })
  expect(wrapper.text()).toContain('本次采集已发布：0 个邻居')
  expect(wrapper.text()).toContain('已验证：0 个邻居')
  expect(wrapper.findAll('button').some(button => button.text() === '采集一次 LLDP')).toBe(false)
  wrapper.unmount()
})

it.each(['failed', 'absent', 'old', 'zero', 'fresh'])(
  'confirms LLDP Current after native completion with %s readback', async mode => {
    mocks.runtimeOperations = ['switch-lldp']
    mocks.canNative.mockReturnValue(true)
    mocks.requestNative.mockResolvedValue({ status: 'observed' })
    const previous = { ...observed, observed_at_ns: '100', items: [{ local_interface: 'OLD-PORT' }] }
    const fresh = { ...observed, observed_at_ns: '101', items: [{ local_interface: 'NEW-PORT' }] }
    let finish!: (page: SwitchLldpPage) => void
    let reject!: (cause: Error) => void
    mocks.getSwitchLldpPage.mockResolvedValueOnce(previous).mockReturnValueOnce(new Promise((resolve, fail) => {
      finish = resolve; reject = fail
    })).mockResolvedValue(fresh)
    const wrapper = mount(Panel, { props: { ...props, refreshToken: 0 } })
    await wrapper.get('select').setValue('12')
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === '采集一次 LLDP')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('本次采集已发布')
    expect(wrapper.text()).not.toContain('OLD-PORT')
    if (mode === 'failed') reject(new Error('Current unavailable'))
    else finish(mode === 'absent' ? absent : mode === 'old' ? previous : mode === 'zero' ? { ...fresh, items: [] } : fresh)
    await flushPromises()
    if (mode === 'fresh' || mode === 'zero') {
      expect(wrapper.text()).toContain('本次采集已发布')
      if (mode === 'zero') expect(wrapper.text()).toContain('已验证：0 个邻居')
      else expect(wrapper.text()).toContain('NEW-PORT')
      // A batch refresh is a different operation and must retire this
      // mounted panel's previous single-collection success banner.
      mocks.getSwitchLldpPage.mockRejectedValueOnce(new Error('batch Current unavailable'))
      await wrapper.setProps({ refreshToken: 1 })
      await flushPromises()
      expect(wrapper.text()).not.toContain('本次采集已发布')
    } else {
      expect(wrapper.text()).not.toContain('本次采集已发布')
      expect(wrapper.text()).toContain('当前 LLDP 读回未确认')
      expect(wrapper.text()).toContain('不要重复采集')
      const retry = wrapper.findAll('button').find(button => ['从首页重试', '刷新', '返回首页'].includes(button.text()))!
      await retry.trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('本次采集已发布')
      expect(wrapper.text()).toContain('NEW-PORT')
    }
    expect(mocks.requestNative).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  },
)

it.each(['device', 'address'])('discards pending LLDP readback after changing %s', async mode => {
  mocks.runtimeOperations = ['switch-lldp']
  mocks.canNative.mockReturnValue(true)
  mocks.requestNative.mockResolvedValue({ status: 'observed' })
  let finish!: (page: SwitchLldpPage) => void
  mocks.getSwitchLldpPage.mockResolvedValueOnce({ ...observed, observed_at_ns: '100' })
    .mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    .mockImplementation(scope => Promise.resolve({ ...absent, device_id: scope.deviceId, address_id: scope.addressId }))
  const wrapper = mount(Panel, { props: { ...props, addresses: [
    ...props.addresses, { address_id: 13, role: 'BACKUP', address: '192.0.2.13' },
  ] } })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '采集一次 LLDP')!.trigger('click')
  await flushPromises()
  if (mode === 'device') {
    await wrapper.setProps({ deviceId: 10 })
    await wrapper.get('select').setValue('12')
  } else await wrapper.get('select').setValue('13')
  finish({ ...observed, observed_at_ns: '101', items: [{ local_interface: 'DETACHED-PORT' }] })
  await flushPromises()
  expect(wrapper.text()).not.toContain('本次采集已发布')
  expect(wrapper.text()).not.toContain('当前 LLDP 读回未确认')
  expect(wrapper.text()).not.toContain('DETACHED-PORT')
  expect(wrapper.text()).toContain('无当前 LLDP 观测记录')
  expect(mocks.requestNative).toHaveBeenCalledTimes(1)
  wrapper.unmount()
})

it('distinguishes Raw retained parse failure from a previous valid observation', async () => {
  mocks.getSwitchLldpCollectionStatus.mockResolvedValueOnce(availability(true))
  mocks.getSwitchLldpPage.mockResolvedValue(observed)
  mocks.collectSwitchLldp.mockResolvedValueOnce({
    site_id: props.siteId, launch_id: props.launchId, device_id: 9, address_id: 12,
    session_id: 20, status: 'raw_only', count: null, reason: 'parse_failed',
  })
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '采集一次 LLDP')!.trigger('click')
  await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toContain('原始数据已保存')
  expect(wrapper.get('[role=alert]').text()).toContain('解析失败')
  expect(wrapper.get('[role=alert]').text()).toContain('不代表本次采集结果')
  expect(wrapper.text()).not.toContain('本次采集已发布')
  expect(wrapper.text()).toContain('已验证：0 个邻居')
  wrapper.unmount()
})

it('does not turn an unavailable result into approval or retry a failed POST', async () => {
  mocks.getSwitchLldpCollectionStatus.mockRejectedValueOnce(new Error('unavailable'))
    .mockResolvedValueOnce(availability(true))
  mocks.getSwitchLldpPage.mockResolvedValue(absent)
  mocks.collectSwitchLldp.mockRejectedValueOnce(new Error('unconfirmed'))
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  expect(wrapper.findAll('button').some(button => button.text() === '采集一次 LLDP')).toBe(false)
  await wrapper.findAll('button').find(button => button.text() === '刷新')!.trigger('click')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '采集一次 LLDP')!.trigger('click')
  await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toContain('结果未确认')
  expect(mocks.collectSwitchLldp).toHaveBeenCalledTimes(1)
  expect(wrapper.findAll('button').some(button => button.text() === '采集一次 LLDP')).toBe(false)
  wrapper.unmount()
})

it('detaches an in-flight collection from a later site/launch and ignores late result', async () => {
  mocks.getSwitchLldpCollectionStatus.mockResolvedValueOnce(availability(true))
  mocks.getSwitchLldpPage.mockResolvedValue(absent)
  let resolve!: (value: unknown) => void
  mocks.collectSwitchLldp.mockReturnValueOnce(new Promise(done => { resolve = done }))
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '采集一次 LLDP')!.trigger('click')
  const signal = mocks.collectSwitchLldp.mock.calls[0][1]
  await wrapper.setProps({ launchId: 'b'.repeat(32), siteId: '9007199254740995' })
  expect(signal.aborted).toBe(true)
  resolve({ status: 'observed', count: 1 })
  await flushPromises()
  expect(wrapper.text()).not.toContain('本次采集已发布')
  expect(mocks.getSwitchLldpPage).toHaveBeenCalledTimes(1)
  wrapper.unmount()
})

it('reads the formal SWITCH_PORT_INVENTORY Current snapshot and exposes its unified History panel', async () => {
  mocks.getSwitchLldpPage.mockResolvedValue(absent)
  mocks.getSwitchPortInventory.mockResolvedValue({
    site_id: props.siteId, launch_id: props.launchId, device_id: 9, address_id: 12,
    status: 'observed', observed_at_ns: '9007199254740997', evidence: 'b'.repeat(64),
    items: [{ interface_name: 'GigabitEthernet1/0/1', link_status: 'UP', neighbor_sysname: 'Trackside-A', rx_power: '-2.10', tx_power: '-1.80' }],
  })
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  expect(mocks.getSwitchPortInventory).toHaveBeenCalledWith({
    siteId: props.siteId, launchId: props.launchId, deviceId: 9, addressId: '12',
  }, expect.any(AbortSignal))
  expect(wrapper.get('[aria-label="SWITCH_PORT_INVENTORY 当前端口"]').text()).toContain('GigabitEthernet1/0/1')
  expect(wrapper.text()).toContain('Trackside-A')
  expect(wrapper.get('[aria-label="SWITCH_PORT_INVENTORY 当前端口"]').text()).toContain('Tx -1.80')
  expect(wrapper.findAll('[aria-label="SWITCH_PORT_INVENTORY 统一采集历史"]').length).toBe(1)
  wrapper.unmount()
})

it('exposes collected switch-port facts beyond the compact summary', async () => {
  mocks.getSwitchLldpPage.mockResolvedValue(absent)
  mocks.getSwitchPortInventory.mockResolvedValue({
    site_id: props.siteId, launch_id: props.launchId, device_id: 9, address_id: 12,
    status: 'observed', observed_at_ns: '9007199254740997', evidence: 'b'.repeat(64),
    items: [{
      interface_name: 'GigabitEthernet1/0/1', link_status: 'UP', description: '轨旁 AP 上联',
      pvid: '120', vlan: '120,130', module_model: 'SFP-10G-SR', module_serial_number: 'SN-001',
      temperature: '42C', rx_low_alarm: '-14.00', neighbor_ip: '192.0.2.50',
    }],
  })
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  expect(wrapper.text()).toContain('查看端口详细事实')
  expect(wrapper.text()).toContain('轨旁 AP 上联')
  expect(wrapper.text()).toContain('模块序列号')
  expect(wrapper.text()).toContain('SN-001')
  expect(wrapper.text()).toContain('Rx 低告警')
  wrapper.unmount()
})

it('refreshes Current and mounts auto-loading History after a successful batch target', async () => {
  mocks.getSwitchLldpPage.mockResolvedValue(absent)
  mocks.getSwitchPortInventory.mockResolvedValue({
    site_id: props.siteId, launch_id: props.launchId, device_id: 9, address_id: 12,
    status: 'observed', observed_at_ns: '9007199254740997', evidence: 'b'.repeat(64), items: [],
  })
  const wrapper = mount(Panel, {
    props: { ...props, refreshToken: 0 },
    global: { stubs: { V2CollectionHistoryPanel: { props: ['autoLoad'], template: '<div data-testid="history" :data-auto-load="autoLoad" />' } } },
  })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  const lldpCalls = mocks.getSwitchLldpPage.mock.calls.length
  const portCalls = mocks.getSwitchPortInventory.mock.calls.length
  await wrapper.setProps({ refreshToken: 1 })
  await flushPromises()
  expect(mocks.getSwitchLldpPage).toHaveBeenCalledTimes(lldpCalls + 1)
  expect(mocks.getSwitchPortInventory).toHaveBeenCalledTimes(portCalls + 1)
  expect(wrapper.get('[data-testid="history"]').attributes('data-auto-load')).toBe('true')
  wrapper.unmount()
})

it('binds the open switch-port History to the selected backup while retaining device-wide History for retired devices', async () => {
  const addresses = [...props.addresses, { address_id: 13, role: 'BACKUP', address: '192.0.2.13' }]
  const wrapper = mount(Panel, { props: { ...props, addresses, selectedAddressId: '13' } })
  try {
    const portHistory = () => wrapper.findAllComponents(V2CollectionHistoryPanel).find(panel => panel.props('operation') === 'SWITCH_PORT_INVENTORY')!
    expect(portHistory().props()).toMatchObject({ deviceId: 9, addressId: '13', addressRole: 'BACKUP', persistedSwitchPorts: true })
    const lldpHistory = wrapper.findAllComponents(V2CollectionHistoryPanel).find(panel => panel.props('operation') === 'SWITCH_LLDP')!
    expect(lldpHistory.props('persistedSwitchPorts')).toBe(false)
    const portReads = mocks.getSwitchPortInventory.mock.calls.length
    await wrapper.setProps({ historyOnly: true })
    expect(portHistory().props()).toMatchObject({ deviceId: 9, addressId: '', persistedSwitchPorts: true, autoLoad: false })
    expect(wrapper.find('[data-testid="switch-port-history-all"]').exists()).toBe(true)
    expect(wrapper.find('[aria-label="SWITCH_PORT_INVENTORY 当前端口"]').exists()).toBe(false)
    expect(mocks.getSwitchPortInventory).toHaveBeenCalledTimes(portReads)
  } finally { wrapper.unmount() }
})

it('shows link and LLDP neighbor changes between distinct Current snapshots', async () => {
  mocks.getSwitchLldpPage.mockResolvedValue(absent)
  mocks.getSwitchPortInventory
    .mockResolvedValueOnce({
      site_id: props.siteId, launch_id: props.launchId, device_id: 9, address_id: 12,
      status: 'observed', observed_at_ns: '100', evidence: 'd'.repeat(64),
      items: [
        {
          interface_name: 'GigabitEthernet1/0/1', link_status: 'UP',
          neighbor_sysname: 'Access-A', neighbor_interface: 'GigabitEthernet1/0/7',
        },
        { interface_name: 'GigabitEthernet1/0/2', link_status: 'DOWN' },
      ],
    })
    .mockResolvedValueOnce({
      site_id: props.siteId, launch_id: props.launchId, device_id: 9, address_id: 12,
      status: 'observed', observed_at_ns: '200', evidence: 'e'.repeat(64),
      items: [
        {
          interface_name: 'GigabitEthernet1/0/1', link_status: 'DOWN',
          neighbor_sysname: 'Access-B', neighbor_interface: 'GigabitEthernet1/0/8',
        },
        { interface_name: 'GigabitEthernet1/0/3', link_status: 'UP' },
      ],
    })
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  expect(wrapper.find('[aria-label="端口与 LLDP 变化"]').exists()).toBe(false)
  await wrapper.findAll('button').find(button => button.text() === '读取 SWITCH_PORT_INVENTORY')!.trigger('click')
  await flushPromises()
  const changes = wrapper.get('[aria-label="端口与 LLDP 变化"]').text()
  expect(changes).toContain('链路状态 UP → DOWN')
  expect(changes).toContain('LLDP 邻居 Access-A · GigabitEthernet1/0/7 → Access-B · GigabitEthernet1/0/8')
  expect(changes).toContain('GigabitEthernet1/0/2 · 端口记录 DOWN → 未出现在当前快照')
  expect(changes).toContain('GigabitEthernet1/0/3 · 端口记录 上次快照未记录 → UP')
  wrapper.unmount()
})

it('matches equivalent interface aliases when comparing Current snapshots', async () => {
  mocks.getSwitchLldpPage.mockResolvedValue(absent)
  mocks.getSwitchPortInventory
    .mockResolvedValueOnce({
      ...absent, status: 'observed', observed_at_ns: '100', evidence: 'd'.repeat(64),
      items: [{ interface_name: 'GigabitEthernet1/0/1', link_status: 'UP' }],
    })
    .mockResolvedValueOnce({
      ...absent, status: 'observed', observed_at_ns: '200', evidence: 'e'.repeat(64),
      items: [{ interface_name: 'GE1/0/1', link_status: 'DOWN' }],
    })
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '读取 SWITCH_PORT_INVENTORY')!.trigger('click')
  await flushPromises()
  const changes = wrapper.get('[aria-label="端口与 LLDP 变化"]').text()
  expect(changes).toContain('链路状态 UP → DOWN')
  expect(changes).not.toContain('端口记录 UP → 未出现在当前快照')
  expect(changes).not.toContain('端口记录 上次快照未记录 → DOWN')
  wrapper.unmount()
})

it('shows the Current route error without inventing a V1 inventory result', async () => {
  mocks.getSwitchLldpPage.mockResolvedValue(absent)
  mocks.getSwitchPortInventory.mockRejectedValue(new Error('交换机端口当前数据不可用'))
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '读取 SWITCH_PORT_INVENTORY')!.trigger('click')
  await flushPromises()
  expect(wrapper.get('[aria-label="SWITCH_PORT_INVENTORY 当前端口"] [role="alert"]').text()).toContain('当前数据不可用')
  expect(wrapper.text()).not.toContain('V1')
  wrapper.unmount()
})

it('uses only the approved switch-port native scope, then refreshes Current and the History surface', async () => {
  mocks.getSwitchLldpPage.mockResolvedValue(absent)
  mocks.canRequestSwitchPortInventory.mockReturnValue(true)
  mocks.requestSwitchPortInventoryCollection.mockResolvedValue({ status: 'observed' })
  mocks.getSwitchPortInventory.mockResolvedValueOnce({ ...absent, evidence: null }).mockResolvedValue({
    site_id: props.siteId, launch_id: props.launchId, device_id: 9, address_id: 12,
    status: 'observed', observed_at_ns: '9007199254740998', evidence: 'c'.repeat(64), items: [],
  })
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '采集一次交换机端口')!.trigger('click')
  await flushPromises()
  expect(mocks.canRequestSwitchPortInventory).toHaveBeenCalledWith('9', '12')
  expect(mocks.requestSwitchPortInventoryCollection).toHaveBeenCalledWith('9', '12')
  expect(mocks.getSwitchPortInventory).toHaveBeenCalledWith({
    siteId: props.siteId, launchId: props.launchId, deviceId: 9, addressId: '12',
  }, expect.any(AbortSignal))
  expect(wrapper.text()).toContain('本次交换机端口采集已发布')
  expect(wrapper.text()).toContain('已验证：0 个端口')
  wrapper.unmount()
})

it.each(['failed', 'absent', 'old', 'fresh'])(
  'confirms port Current after native completion with %s readback', async mode => {
    const previous = { ...absent, status: 'observed', observed_at_ns: '9007199254740998', evidence: 'd'.repeat(64), items: [] }
    const fresh = { ...previous, observed_at_ns: '9007199254740999' }
    mocks.getSwitchLldpPage.mockResolvedValue(absent)
    mocks.canRequestSwitchPortInventory.mockReturnValue(true)
    mocks.requestSwitchPortInventoryCollection.mockResolvedValue({ status: 'observed' })
    mocks.getSwitchPortInventory.mockResolvedValueOnce(previous)
    if (mode === 'failed') mocks.getSwitchPortInventory.mockRejectedValueOnce(new Error('unavailable'))
    else mocks.getSwitchPortInventory.mockResolvedValueOnce(mode === 'fresh' ? fresh : mode === 'old' ? previous : { ...absent, evidence: null })
    const wrapper = mount(Panel, { props })
    await wrapper.get('select').setValue('12')
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === '采集一次交换机端口')!.trigger('click')
    await flushPromises()
    if (mode === 'fresh') {
      expect(wrapper.text()).toContain('本次交换机端口采集已发布')
      expect(wrapper.text()).toContain('已验证：0 个端口')
    } else {
      expect(wrapper.text()).toContain('当前端口读回未确认')
      expect(wrapper.text()).not.toContain('本次交换机端口采集已发布')
    }
    expect(mocks.requestSwitchPortInventoryCollection).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  },
)

it('does not expose a switch-port collection action outside the approved scope', async () => {
  mocks.getSwitchLldpPage.mockResolvedValue(absent)
  mocks.canRequestSwitchPortInventory.mockReturnValue(false)
  const wrapper = mount(Panel, { props })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  expect(wrapper.findAll('button').some(button => button.text() === '采集一次交换机端口')).toBe(false)
  expect(wrapper.text()).toContain('不在已批准的 V2 原生采集范围内')
  expect(mocks.requestSwitchPortInventoryCollection).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('uses ordinary private Host collection for selected backup and never fixed POST/status', async () => {
  mocks.runtimeOperations = ['switch-lldp']
  mocks.canNative.mockReturnValue(true)
  mocks.requestNative.mockResolvedValue({ status: 'observed' })
  const backup = { ...absent, address_id: 13 }
  mocks.getSwitchLldpPage.mockResolvedValueOnce(backup).mockResolvedValueOnce({ ...backup, status: 'observed', observed_at_ns: '100' })
  const wrapper = mount(Panel, { props: { ...props, addresses: [...props.addresses, { address_id: 13, role: 'BACKUP', address: '192.0.2.13' }] } })
  await wrapper.get('select').setValue('13')
  await flushPromises()
  expect(mocks.getSwitchLldpCollectionStatus).not.toHaveBeenCalled()
  await wrapper.findAll('button').find(button => button.text() === '采集一次 LLDP')!.trigger('click')
  await flushPromises()
  expect(mocks.requestNative).toHaveBeenCalledExactlyOnceWith({ operation: 'switch-lldp', deviceId: '9', addressId: '13' })
  expect(mocks.collectSwitchLldp).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('本次采集已发布')
  expect(mocks.getSwitchLldpPage).toHaveBeenCalledTimes(2)
  wrapper.unmount()
})

it.each(['observed', 'raw_only', 'failed', 'unconfirmed'])(
  'reloads selected backup LLDP History from its first page after native %s', async status => {
    mocks.runtimeOperations = ['switch-lldp']
    mocks.canNative.mockReturnValue(true)
    mocks.requestNative.mockResolvedValue({ status })
    mocks.getSwitchLldpPage.mockResolvedValue({ ...absent, address_id: 13 })
    mocks.getSwitchPortInventory.mockResolvedValue({ ...absent, address_id: 13 })
    const historyScope = {
      siteId: props.siteId, launchId: props.launchId, operation: 'SWITCH_LLDP', deviceId: '9', addressId: '13',
    }
    const historyPage = (task: string, next = false) => ({
      site_id: String(historyScope.siteId), launch_id: historyScope.launchId, operation: historyScope.operation,
      device_id: historyScope.deviceId, address_id: historyScope.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX',
      items: [{ task_id: task, session_id: task, site_id: String(historyScope.siteId), operation: historyScope.operation,
        source_id: '8', generation_id: '1', device_id: historyScope.deviceId, address_id: historyScope.addressId,
        role: 'BACKUP', outcome: 'OBSERVED', observed_at_ns: '100', fact_count: 0, raw_receipt_sha256: 'a'.repeat(64),
        raw_file_id: '31', receipt_file_id: '32', raw_locator: 'switch_lldp/fixture' }],
      next_cursor: next ? { observed_at_ns: '100', task_id: task } : null,
    })
    mocks.getV2CollectionHistory.mockResolvedValueOnce(historyPage('20', true))
      .mockResolvedValueOnce(historyPage('21')).mockResolvedValueOnce(historyPage('22'))
    const wrapper = mount(Panel, { props: { ...props, addresses: [
      ...props.addresses, { address_id: 13, role: 'BACKUP', address: '192.0.2.13' },
    ] } })
    await wrapper.get('select').setValue('13')
    await flushPromises()
    const history = () => wrapper.get('[aria-label="SWITCH_LLDP 统一采集历史"]')
    await history().findAll('button').find(button => button.text() === '读取 Tasks / History')!.trigger('click')
    await flushPromises()
    await history().get('[data-testid="collection-history-next"]').trigger('click')
    await flushPromises()
    expect(mocks.getV2CollectionHistory).toHaveBeenNthCalledWith(2, historyScope, {
      afterObservedAtNs: '100', afterTaskId: '20', limit: 20,
    })
    expect(history().get('tbody tr td:nth-child(2)').text()).toBe('21')
    await wrapper.findAll('button').find(button => button.text() === '采集一次 LLDP')!.trigger('click')
    await flushPromises()
    expect(mocks.getV2CollectionHistory).toHaveBeenNthCalledWith(3, historyScope, { limit: 20 })
    expect(history().get('tbody tr td:nth-child(2)').text()).toBe('22')
    expect(mocks.getV2CollectionHistory).toHaveBeenCalledTimes(3)
    expect(mocks.requestNative).toHaveBeenCalledExactlyOnceWith({
      operation: 'switch-lldp', deviceId: '9', addressId: '13',
    })
    if (status !== 'observed') expect(wrapper.text()).not.toContain('本次采集已发布')
    wrapper.unmount()
  },
)

it('does not refresh the new address History after a detached native LLDP completion', async () => {
  mocks.runtimeOperations = ['switch-lldp']
  mocks.canNative.mockReturnValue(true)
  mocks.getSwitchLldpPage.mockImplementation(scope => Promise.resolve({ ...absent, address_id: scope.addressId }))
  let settle!: (value: unknown) => void
  mocks.requestNative.mockReturnValueOnce(new Promise(resolve => { settle = resolve }))
  const wrapper = mount(Panel, { props: { ...props, addresses: [
    ...props.addresses, { address_id: 13, role: 'BACKUP', address: '192.0.2.13' },
  ] } })
  await wrapper.get('select').setValue('12')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '采集一次 LLDP')!.trigger('click')
  await wrapper.get('select').setValue('13')
  settle({ status: 'observed' })
  await flushPromises()
  expect(wrapper.get('select').element.value).toBe('13')
  expect(wrapper.text()).not.toContain('本次采集已发布')
  expect(mocks.getV2CollectionHistory).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('confirms only the original selected backup native exit before enabling a new LLDP action', async () => {
  mocks.runtimeOperations = ['switch-lldp']
  mocks.canNative.mockReturnValue(true)
  mocks.requestNative.mockResolvedValueOnce({status:'unconfirmed'}).mockResolvedValueOnce({status:'observed'})
  mocks.recoverNative.mockResolvedValueOnce({status:'unconfirmed'}).mockResolvedValueOnce({status:'drained'})
  const backup = {...absent,address_id:13}
  mocks.getSwitchLldpPage.mockResolvedValue(backup)
  const wrapper = mount(Panel,{props:{...props,addresses:[...props.addresses,{address_id:13,role:'BACKUP',address:'192.0.2.13'}]}})
  await wrapper.get('select').setValue('13')
  await flushPromises()
  await wrapper.findAll('button').find(b=>b.text()==='采集一次 LLDP')!.trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('原生退出确认前不可再次采集')
  expect(wrapper.findAll('button').some(b=>b.text()==='采集一次 LLDP')).toBe(false)
  await wrapper.get('[data-testid="lldp-recover-native"]').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('原生退出仍未确认')
  expect(mocks.requestNative).toHaveBeenCalledTimes(1)
  await wrapper.get('[data-testid="lldp-recover-native"]').trigger('click')
  await flushPromises()
  expect(mocks.recoverNative).toHaveBeenCalledTimes(2)
  expect(mocks.recoverNative).toHaveBeenCalledWith({operation:'switch-lldp',deviceId:'9',addressId:'13'})
  expect(wrapper.text()).toContain('已确认上次原生采集退出')
  expect(wrapper.text()).not.toContain('本次采集已发布')
  expect(mocks.requestNative).toHaveBeenCalledTimes(1)
  await wrapper.findAll('button').find(b=>b.text()==='采集一次 LLDP')!.trigger('click')
  await flushPromises()
  expect(mocks.requestNative).toHaveBeenCalledTimes(2)
  wrapper.unmount()
})

it('remembers the exact uncertain native address after detaching the renderer request',async()=>{
  mocks.runtimeOperations=['switch-lldp']
  mocks.canNative.mockReturnValue(true)
  mocks.getSwitchLldpPage.mockImplementation(scope=>Promise.resolve({...absent,address_id:Number(scope.addressId)}))
  let settle!: (value:unknown)=>void
  mocks.requestNative.mockReturnValueOnce(new Promise(resolve=>{settle=resolve}))
  const wrapper=mount(Panel,{props:{...props,addresses:[...props.addresses,{address_id:13,role:'BACKUP',address:'192.0.2.13'}]}})
  await wrapper.get('select').setValue('12')
  await flushPromises()
  await wrapper.findAll('button').find(b=>b.text()==='采集一次 LLDP')!.trigger('click')
  await wrapper.get('select').setValue('13')
  settle({status:'unconfirmed'})
  await flushPromises()
  expect(wrapper.findAll('button').some(b=>b.text()==='采集一次 LLDP')).toBe(false)
  expect(wrapper.find('[data-testid="lldp-recover-native"]').exists()).toBe(false)
  expect(wrapper.text()).toContain('切回原地址确认释放')
  await wrapper.get('select').setValue('12')
  await flushPromises()
  expect(wrapper.find('[data-testid="lldp-recover-native"]').exists()).toBe(true)
  wrapper.unmount()
})


it('keeps both native actions fenced until exact switch-port exit has been confirmed', async () => {
  mocks.runtimeOperations=['switch-port-inventory','switch-lldp']
  mocks.canNative.mockReturnValue(true)
  mocks.canRequestSwitchPortInventory.mockReturnValue(true)
  mocks.getSwitchLldpPage.mockResolvedValue(absent)
  mocks.getSwitchPortInventory.mockResolvedValue({...absent,items:[]})
  mocks.requestSwitchPortInventoryCollection.mockResolvedValueOnce({status:'unconfirmed'}).mockResolvedValueOnce({status:'observed'})
  mocks.recoverNative.mockResolvedValueOnce({status:'unconfirmed'}).mockResolvedValueOnce({status:'drained'})
  const wrapper=mount(Panel,{props})
  await wrapper.get('select').setValue('12')
  await flushPromises()
  const has=(text:string)=>wrapper.findAll('button').some(b=>b.text()===text)
  await wrapper.findAll('button').find(b=>b.text()==='采集一次交换机端口')!.trigger('click')
  await flushPromises()
  expect(has('采集一次交换机端口')).toBe(false)
  expect(has('采集一次 LLDP')).toBe(false)
  await wrapper.get('[data-testid="port-recover-native"]').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('原生退出仍未确认')
  expect(has('采集一次 LLDP')).toBe(false)
  await wrapper.get('[data-testid="port-recover-native"]').trigger('click')
  await flushPromises()
  expect(mocks.recoverNative).toHaveBeenCalledTimes(2)
  expect(mocks.recoverNative).toHaveBeenCalledWith({operation:'switch-port-inventory',deviceId:'9',addressId:'12'})
  expect(wrapper.text()).toContain('原失败/未确认结果保持不变')
  expect(wrapper.text()).not.toContain('本次交换机端口采集已发布')
  expect(mocks.requestSwitchPortInventoryCollection).toHaveBeenCalledTimes(1)
  expect(has('采集一次 LLDP')).toBe(true)
  await wrapper.findAll('button').find(b=>b.text()==='采集一次交换机端口')!.trigger('click')
  await flushPromises()
  expect(mocks.requestSwitchPortInventoryCollection).toHaveBeenCalledTimes(2)
  wrapper.unmount()
})
