// @vitest-environment happy-dom

import { flushPromises, mount, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ getV2CollectionHistory: vi.fn(), getV2CollectionHistoryRaw: vi.fn(), getV2CollectionHistoryRawEvidence:vi.fn(), getV2PersistedTaskRawEvidence:vi.fn(), getV2CollectionTaskStatus: vi.fn(), getV2ImportedMrMeshHistory:vi.fn(),getV2ImportedResourceHistory:vi.fn(), downloadBackendResource: vi.fn() }))
vi.mock('../../api/v2CollectionHistory', () => mocks)
vi.mock('../../platform/runtime', () => ({ downloadBackendResource: mocks.downloadBackendResource }))
const exactSwitchHistoryMock=vi.hoisted(()=>vi.fn())
const persistedTaskHistoryMock=vi.hoisted(()=>vi.fn())
vi.mock('../../api/v2PersistentTaskHistory',()=>({readExactSwitchHistory:exactSwitchHistoryMock,readPersistedTaskHistory:persistedTaskHistoryMock}))
const opticalMocks=vi.hoisted(()=>({getLocalOpticalHistory:vi.fn(),getLocalOpticalHistoryRaw:vi.fn()}))
vi.mock('../../api/v2FitApOptical',()=>opticalMocks)
const nativeMrMocks=vi.hoisted(()=>({getNativeMrArchive:vi.fn(),getNativeMrArchiveRawEvidence:vi.fn(),getNativeMrChannelBusyResult:vi.fn(),nativeMrArchiveRawDownloadRequest:vi.fn(()=>({apiPath:'/api/v2/integer/history-index/mr-channel-busy/32/result/raw',query:{site_id:'9007199254740993',receipt_sha256:'d'.repeat(64)},suggestedName:'mr-raw.raw',filters:[]})),nativeMrArchiveDownloadRequest:vi.fn(()=>({
  apiPath:'/api/v2/integer/history-index/mesh-observation-export',query:{origin:'NATIVE_CAPTURE',format:'json'},
  suggestedName:'netconsole-v2-mr-history.json',filters:[{name:'V2 MR 归档事实及原始回显 JSON',extensions:['json']}],
}))}))
vi.mock('../../api/v2NativeMrHistory',()=>nativeMrMocks)
import Panel from './V2CollectionHistoryPanel.vue'
import GroundNativeMrHistory from '../../components/ground-unattended/GroundNativeMrHistory.vue'

const props = {
  siteId: '9007199254740993', launchId: 'a'.repeat(32), operation: 'FIT_AP_OPTICAL' as const,
  deviceId: '9007199254740994', addressId: '9007199254740995',
}

afterEach(() => {Object.values(mocks).forEach(mock => mock.mockReset());exactSwitchHistoryMock.mockReset();persistedTaskHistoryMock.mockReset();Object.values(opticalMocks).forEach(mock => mock.mockReset());nativeMrMocks.getNativeMrArchive.mockReset();nativeMrMocks.getNativeMrArchiveRawEvidence.mockReset();nativeMrMocks.getNativeMrChannelBusyResult.mockReset();nativeMrMocks.nativeMrArchiveRawDownloadRequest.mockClear();nativeMrMocks.nativeMrArchiveDownloadRequest.mockClear()})

it('exports FIT-AP optical History JSON through the native Save As path', async () => {
  mocks.downloadBackendResource.mockResolvedValue({ status: 'saved' })
  const wrapper = mount(Panel, { props: { ...props, addressRole: 'PRIMARY' } })
  await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-23T12:00')
  await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-23T13:00')
  await wrapper.get('[data-testid="export-optical-history"]').trigger('click')
  await flushPromises()
  expect(mocks.downloadBackendResource).toHaveBeenCalledWith(expect.objectContaining({
    apiPath: '/api/v2/integer/unattended/history/export',
    suggestedName: 'netconsole-v2-unattended-fit_ap_optical.json',
    query: expect.objectContaining({ operation: 'FIT_AP_OPTICAL', device_id: props.deviceId, address_id: props.addressId, role: 'PRIMARY' }),
    filters: [{ name: 'JSON 文件', extensions: ['json'] }],
  }))
  expect(wrapper.get('[role="status"]').text()).toContain('已保存')
  wrapper.unmount()
})

it('unlocks optical export after a stale save and enforces the local history window', async () => {
  let finish!: () => void
  mocks.downloadBackendResource.mockImplementationOnce(() => new Promise(resolve => {
    finish = () => resolve({ status: 'saved' })
  }))
  const wrapper = mount(Panel, { props: { ...props, addressRole: 'PRIMARY' } })
  const button = wrapper.get('[data-testid="export-optical-history"]')
  await button.trigger('click')
  await wrapper.setProps({ addressRole: 'BACKUP' })
  finish()
  await flushPromises()
  expect(button.attributes('disabled')).toBeUndefined()
  expect(wrapper.text()).not.toContain('已保存')
  await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-01-01T12:00')
  await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-02-01T12:01')
  await button.trigger('click')
  expect(wrapper.text()).toContain('31 天以内')
  expect(mocks.downloadBackendResource).toHaveBeenCalledOnce()
  wrapper.unmount()
})

it('reports Save As cancellation without creating another request', async () => {
  mocks.downloadBackendResource.mockResolvedValue({ status: 'cancelled' })
  const wrapper = mount(Panel, { props: { ...props, addressRole: 'BACKUP' } })
  await wrapper.get('[data-testid="export-optical-history"]').trigger('click')
  await flushPromises()
  expect(mocks.downloadBackendResource).toHaveBeenCalledOnce()
  expect(wrapper.get('[role="status"]').text()).toContain('取消保存')
  wrapper.unmount()
})

it.each(['MR_MESH_LINK','MR_CHANNEL_BUSY','MR_MESH_SWITCH_HISTORY'] as const)('exports the selected exact %s time range and reports Save As cancellation',async operation=>{
  mocks.downloadBackendResource.mockResolvedValue({status:'cancelled'})
  const wrapper=mount(Panel,{props:{...props,operation,addressRole:'BACKUP'}})
  await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-23T12:00')
  await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-23T13:00')
  await wrapper.get('[data-testid="native-mr-archive-export"]').trigger('click')
  await flushPromises()
  expect(nativeMrMocks.nativeMrArchiveDownloadRequest).toHaveBeenCalledWith(expect.objectContaining({
    siteId:props.siteId,launchId:props.launchId,deviceId:props.deviceId,addressId:props.addressId,role:'BACKUP',
    from:new Date('2026-12-23T12:00').toISOString(),before:new Date('2026-12-23T13:00').toISOString(),
  }),operation)
  expect(mocks.downloadBackendResource).toHaveBeenCalledOnce()
  expect(wrapper.get('[data-testid="native-mr-archive-export-status"]').text()).toContain('取消保存')
  wrapper.unmount()
})

it('queries the formal History index and replays the linked Raw evidence', async () => {
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    site_id: props.siteId, launch_id: props.launchId, operation: props.operation,
    device_id: props.deviceId, address_id: props.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX',
    items: [{
      task_id: '12', session_id: '13', site_id: props.siteId, operation: props.operation,
      source_id: '2', generation_id: '3', device_id: props.deviceId, address_id: props.addressId,
      role: 'BACKUP', observed_at_ns: '101', outcome: 'OBSERVED', fact_count: 1,
      raw_receipt_sha256: 'a'.repeat(64), raw_file_id: 'b'.repeat(32), receipt_file_id: 'c'.repeat(32),
      raw_locator: 'fit_ap_optical/session-13/1.raw',
    }],
  })
  mockOpticalTaskStatus()
  mocks.getV2CollectionHistoryRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('optical raw'))
  const wrapper = mount(Panel, { props: { ...props, addressRole: 'BACKUP' } })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(mocks.getV2CollectionHistory).toHaveBeenCalledWith({
    siteId: props.siteId, launchId: props.launchId, operation: props.operation,
    deviceId: props.deviceId, addressId: props.addressId, role: 'BACKUP',
  }, { limit: 20 })
  await wrapper.findAll('button').find(button => button.text() === '回放 Raw')!.trigger('click')
  await flushPromises()
  expect(mocks.getV2CollectionTaskStatus).toHaveBeenCalledWith(
    { siteId: props.siteId, launchId: props.launchId }, '12', expect.any(AbortSignal),
  )
  expect(mocks.getV2CollectionHistoryRawEvidence).toHaveBeenCalledWith(
    { siteId: props.siteId, launchId: props.launchId }, '12', 'a'.repeat(64), expect.any(AbortSignal),
  )
  expect(mocks.getV2CollectionHistoryRaw).not.toHaveBeenCalled()
  expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('optical raw')
  mocks.downloadBackendResource.mockResolvedValueOnce({status:'saved'})
  await wrapper.findAll('button').find(button => button.text() === '保存 Raw')!.trigger('click')
  await flushPromises()
  expect(mocks.getV2CollectionTaskStatus).toHaveBeenCalledTimes(2)
  expect(mocks.downloadBackendResource).toHaveBeenLastCalledWith({
    apiPath:'/api/v2/integer/tasks/history/12/raw',
    query:{site_id:props.siteId,requested_launch_id:props.launchId,session_id:'13',receipt_sha256:'a'.repeat(64)},
    suggestedName:'netconsole-v2-task-12.raw',filters:[{name:'V2 Raw 文件',extensions:['raw']}],
  })
  expect(wrapper.get('[role="status"]').text()).toBe('Raw 已保存。')
  wrapper.unmount()
})

it.each([
  { operation: 'SWITCH_PORT_INVENTORY', acrossRoles: false },
  { operation: 'SWITCH_LLDP', acrossRoles: false },
  { operation: 'SWITCH_PORT_INVENTORY', acrossRoles: true },
  { operation: 'SWITCH_LLDP', acrossRoles: true },
] as const)('continues $operation history and binds evidence to the captured identity (across roles: $acrossRoles)', async ({ operation, acrossRoles }) => {
  const lldp = operation === 'SWITCH_LLDP'
  const target = {
    ...props, operation, persistedSwitchPorts: !lldp, persistedSwitchLldp: lldp,
    addressRole: acrossRoles ? undefined : 'BACKUP', addressId: '9007199254740996',
    switchAddressHistoryAcrossRoles: acrossRoles,
  }
  const selectedTarget = { deviceId: target.deviceId, addressId: target.addressId, ...(acrossRoles ? {} : { role: 'BACKUP' }) }
  const historical = {
    session_id: '42', task_id: '41', operation: operation, state: 'COMPLETED' as const,
    source_id: '7', generation_id: '8', device_id: target.deviceId, address_id: target.addressId, role: 'BACKUP' as const,
    device_name: null, current_address: null, admitted_at_ns: '100', completed_at_ns: '200', outcome: 'OBSERVED',
    fact_count: 1, raw_receipt_sha256: 'a'.repeat(64), quick_ping_fact_evidence: null,
    first_probe_received_at: null, last_probe_received_at: null,
  }
  persistedTaskHistoryMock.mockResolvedValueOnce({ site_id: target.siteId, launch_id: target.launchId,
    items: [], next_cursor: '50', unknown_time_count: 0 })
    .mockResolvedValueOnce({ site_id: target.siteId, launch_id: target.launchId,
      items: acrossRoles ? [historical, { ...historical, task_id: '39', session_id: '40', role: 'PRIMARY' }] : [historical],
      next_cursor: null, unknown_time_count: 0 })
  exactSwitchHistoryMock.mockResolvedValueOnce({
    task_id: '41', session_id: '42', site_id: target.siteId, launch_id: target.launchId,
    device_id: target.deviceId, address_id: target.addressId, role: 'BACKUP', observed_at_ns: '200',
    receipt_sha256: 'a'.repeat(64), captured_address: '192.0.2.82', vendor: 'H3C',
    evidence: lldp ? 'NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS' : 'NATIVE_RAW_REPARSED_COMMITTED_FACTS',
    items: lldp ? [{ local_interface: 'GE1/0/1', neighbor_sysname: 'NEIGHBOR' }]
      : [{ interface_name: 'GE1/0/1', status: 'UP' }],
  })
  mocks.getV2PersistedTaskRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('captured backup switch raw'))
  const wrapper = mount(Panel, { props: target })
  try {
    await wrapper.get(lldp ? 'button' : '[data-testid="switch-port-history-selected"]').trigger('click'); await flushPromises()
    expect(persistedTaskHistoryMock).toHaveBeenLastCalledWith(
      { siteId: target.siteId, launchId: target.launchId },
      expect.objectContaining({ operation, target: selectedTarget, cursor: null }),
    )
    expect(wrapper.get('[role="status"]').text()).toContain('继续下一页')
    await wrapper.get(lldp ? '[data-testid="collection-history-next"]' : '[data-testid="switch-port-history-next"]').trigger('click'); await flushPromises()
    expect(persistedTaskHistoryMock.mock.lastCall?.[1]).toMatchObject({ cursor: '50', target: selectedTarget })
    expect(wrapper.text()).toContain(target.addressId + ' · 备用')
    if (acrossRoles) {
      expect(persistedTaskHistoryMock.mock.lastCall?.[1]?.target).toEqual(selectedTarget)
      expect(wrapper.text()).toContain(target.addressId + ' · 主用')
      expect(wrapper.find(lldp ? '[data-testid="switch-lldp-history-all"]' : '[data-testid="switch-port-history-all"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="imported-resource-history"]').exists()).toBe(true)
    }
    expect(wrapper.find('[data-testid="save-switch-history-json"]').exists()).toBe(false)
    const selectedRow = wrapper.findAll('tbody tr')[0]!
    await selectedRow.get(lldp ? '[data-testid="collection-history-switch-lldp"]' : '[data-testid="collection-history-switch-port-facts"]').trigger('click'); await flushPromises()
    expect(exactSwitchHistoryMock.mock.calls[0]?.[1]).toMatchObject({
      task_id: '41', session_id: '42', device_id: target.deviceId, address_id: target.addressId, role: 'BACKUP',
      completed_at_ns: '200', raw_receipt_sha256: 'a'.repeat(64),
    })
    const facts = wrapper.get(lldp ? '[data-testid="collection-history-switch-lldp-facts"]'
      : '[data-testid="collection-history-switch-port-facts-panel"]')
    expect(facts.text()).toContain('192.0.2.82')
    if (lldp) expect(facts.text()).toContain('NEIGHBOR')
    expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
    const save = wrapper.get('[data-testid="save-switch-history-json"]')
    const endpoint = lldp ? 'switch-lldp-neighbors' : 'switch-port-facts'
    mocks.downloadBackendResource.mockResolvedValueOnce({ status: 'cancelled' }).mockResolvedValueOnce({ status: 'saved' })
    await save.trigger('click'); await flushPromises()
    expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({
      apiPath: '/api/v2/integer/tasks/history/41/' + endpoint,
      query: { site_id: target.siteId, requested_launch_id: target.launchId, session_id: '42', receipt_sha256: 'a'.repeat(64) },
      suggestedName: 'NetConsole-V2-' + endpoint + '-41.json',
      filters: [{ name: 'JSON 文件', extensions: ['json'] }],
    })
    expect(wrapper.text()).not.toContain('交换机历史 JSON 已保存')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    await save.trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('交换机历史 JSON 已保存')
    await selectedRow.find('button').trigger('click'); await flushPromises()
    expect(mocks.getV2PersistedTaskRawEvidence).toHaveBeenCalledWith(
      { siteId: target.siteId, launchId: target.launchId }, '41', '42', 'a'.repeat(64), expect.any(AbortSignal),
    )
    expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('captured backup switch raw')
    mocks.downloadBackendResource.mockResolvedValueOnce({ status: 'saved' })
    await selectedRow.findAll('button').find(button => button.text() === '保存 Raw')!.trigger('click'); await flushPromises()
    expect(mocks.downloadBackendResource).toHaveBeenCalledWith(expect.objectContaining({
      apiPath: '/api/v2/integer/tasks/history/41/raw',
      query: { site_id: target.siteId, requested_launch_id: target.launchId, session_id: '42', receipt_sha256: 'a'.repeat(64) },
    }))
    expect(mocks.getV2CollectionHistory).not.toHaveBeenCalled()
    expect(mocks.getV2CollectionHistoryRawEvidence).not.toHaveBeenCalled()
    let finishSave!: (result: { status: string; error: string }) => void
    mocks.downloadBackendResource.mockImplementationOnce(() => new Promise(resolve => { finishSave = resolve }))
    await save.trigger('click')
    await wrapper.setProps({ addressRole: 'PRIMARY', addressId: props.addressId })
    finishSave({ status: 'failed', error: '旧范围的历史保存失败' })
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="save-switch-history-json"]').exists()).toBe(false)
    expect(wrapper.find('tbody tr').exists()).toBe(false)
    expect(wrapper.find('[data-testid="collection-history-raw"]').exists()).toBe(false)
    expect(wrapper.find('tbody tr').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it.each([
  { state: 'COMPLETED', outcome: 'OBSERVED', sessionId: '9007199254740997', cursor: '9007199254740998', receipt: 'a'.repeat(64) },
  { state: 'FAILED', outcome: 'FAILED', sessionId: '42', cursor: '43', receipt: null },
  { state: 'CANCELLED', outcome: 'CANCELLED', sessionId: '9223372036854775807', cursor: null, receipt: null },
])('pins batch history to the original address and session for $state', async ({ state, outcome, sessionId, cursor, receipt }) => {
  const target = { ...props, operation: 'SWITCH_LLDP' as const, addressRole: 'BACKUP' as const,
    persistedSwitchLldp: true, lockSwitchAddress: true, switchTask: { taskId: '41', sessionId, receipt }, autoLoad: true }
  const row = { operation: target.operation, device_id: target.deviceId, address_id: target.addressId,
    role: target.addressRole, session_id: sessionId, task_id: '41', state, outcome, fact_count: receipt ? 1 : null, raw_receipt_sha256: receipt }
  persistedTaskHistoryMock.mockResolvedValue({ items: [row, { ...row, task_id: '39', session_id: '40' }], next_cursor: '39' })
  const wrapper = mount(Panel, { props: target })
  try {
    await flushPromises()
    expect(persistedTaskHistoryMock.mock.lastCall?.[1]).toMatchObject({
      cursor, target: { deviceId: target.deviceId, addressId: target.addressId, role: 'BACKUP' }, operation: target.operation,
    })
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    const original = wrapper.get('tbody tr')
    expect(original.text()).toContain(sessionId)
    expect(original.text()).toContain({ OBSERVED: '已观测', FAILED: '失败', CANCELLED: '已取消' }[outcome])
    expect(wrapper.find('[data-testid="collection-history-next"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="switch-lldp-history-all"]').exists()).toBe(false)
    const save = original.findAll('button').find(button => button.text() === '保存 Raw')
    if (!receipt) {
      expect(save).toBeUndefined()
      expect(original.get('button').attributes('disabled')).toBeDefined()
      return
    }
    mocks.downloadBackendResource.mockResolvedValue({ status: 'saved' })
    await save!.trigger('click'); await flushPromises()
    expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      apiPath: '/api/v2/integer/tasks/history/41/raw',
      query: { site_id: target.siteId, requested_launch_id: target.launchId, session_id: sessionId, receipt_sha256: receipt },
    }))
    await wrapper.setProps({ switchTask: { ...target.switchTask, receipt: 'b'.repeat(64) } })
    await wrapper.get('button').trigger('click'); await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('Raw 收据未核对')
    expect(wrapper.find('tbody tr').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it('uses device-wide persisted switch history without depending on a current Static address', async () => {
  const target = { ...props, operation: 'SWITCH_PORT_INVENTORY' as const, persistedSwitchPorts: true }
  persistedTaskHistoryMock.mockResolvedValue({ site_id: target.siteId, launch_id: target.launchId, items: [], next_cursor: null, unknown_time_count: 0 })
  const wrapper = mount(Panel, { props: target })
  await wrapper.get('[data-testid="switch-port-history-all"]').trigger('click'); await flushPromises()
  expect(persistedTaskHistoryMock).toHaveBeenCalledWith(
    { siteId: target.siteId, launchId: target.launchId },
    expect.objectContaining({ operation: 'SWITCH_PORT_INVENTORY', target: { deviceId: target.deviceId }, cursor: null }),
  )
  expect(wrapper.find('[data-testid="switch-port-history-selected"]').exists()).toBe(false)
  wrapper.unmount()
})

it.each(['refresh', 'next'] as const)('retains verified switch Raw and cursor when a persisted %s fails', async action => {
  const target = { ...props, operation: 'SWITCH_PORT_INVENTORY' as const, persistedSwitchPorts: true, addressRole: 'PRIMARY' as const }
  const first = {
    task_id: '49', session_id: '50', operation: target.operation, state: 'COMPLETED' as const,
    device_id: target.deviceId, address_id: target.addressId, role: 'PRIMARY' as const,
    completed_at_ns: '200', outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: 'a'.repeat(64),
  }
  const second = { ...first, task_id: '47', session_id: '48', completed_at_ns: '100' }
  persistedTaskHistoryMock.mockResolvedValueOnce({ site_id: target.siteId, launch_id: target.launchId,
    items: [first], next_cursor: '45', unknown_time_count: 0 })
    .mockRejectedValueOnce(new Error('temporary page failure'))
    .mockResolvedValueOnce({ site_id: target.siteId, launch_id: target.launchId,
      items: [second], next_cursor: '43', unknown_time_count: 0 })
  mocks.getV2PersistedTaskRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('verified switch raw'))
  const wrapper = mount(Panel, { props: target })
  try {
    await wrapper.get('[data-testid="switch-port-history-selected"]').trigger('click'); await flushPromises()
    await wrapper.find('tbody tr').findAll('button')[0]!.trigger('click'); await flushPromises()
    expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('verified switch raw')
    const actionButton = action === 'refresh' ? 'switch-port-history-selected' : 'switch-port-history-next'
    await wrapper.get(`[data-testid="${actionButton}"]`).trigger('click'); await flushPromises()
    expect(persistedTaskHistoryMock.mock.lastCall?.[1]).toMatchObject({ cursor: action === 'refresh' ? null : '45' })
    expect(wrapper.get('[role="alert"]').text()).toContain('temporary page failure')
    expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('verified switch raw')
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    expect(wrapper.get('[data-testid="switch-port-history-next"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-testid="switch-port-history-next"]').trigger('click'); await flushPromises()
    expect(persistedTaskHistoryMock.mock.lastCall?.[1]).toMatchObject({ cursor: '45', target: { deviceId: target.deviceId, addressId: target.addressId } })
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    expect(wrapper.text()).toContain('47')
    expect(wrapper.find('[data-testid="switch-port-history-next"]').exists()).toBe(true)
    persistedTaskHistoryMock.mockRejectedValueOnce(new Error('all-address history unavailable'))
    await wrapper.get('[data-testid="switch-port-history-all"]').trigger('click'); await flushPromises()
    expect(persistedTaskHistoryMock.mock.lastCall?.[1]?.target).toEqual({ deviceId: target.deviceId })
    expect(wrapper.get('[role="alert"]').text()).toContain('all-address history unavailable')
    expect(wrapper.find('tbody tr').exists()).toBe(false)
    expect(wrapper.find('[data-testid="switch-port-history-next"]').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it('drops late persisted Facts, Raw and page responses when the selected task, page or launch changes', async () => {
  const target = { ...props, operation: 'SWITCH_PORT_INVENTORY' as const, persistedSwitchPorts: true }
  const first = { task_id: '49', session_id: '50', operation: target.operation, state: 'COMPLETED',
    device_id: target.deviceId, address_id: '8', role: 'BACKUP', completed_at_ns: '200',
    outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: 'a'.repeat(64) }
  const second = { ...first, task_id: '47', session_id: '48', address_id: '7', role: 'PRIMARY', raw_receipt_sha256: 'b'.repeat(64) }
  const page = { site_id: target.siteId, launch_id: target.launchId, items: [first, second], next_cursor: '45', unknown_time_count: 0 }
  let resolveFacts!: (value: unknown) => void
  let resolveRaw!: (value: Uint8Array) => void
  let resolvePage!: (value: unknown) => void
  exactSwitchHistoryMock.mockImplementationOnce(() => new Promise(resolve => { resolveFacts = resolve }))
  mocks.getV2PersistedTaskRawEvidence.mockImplementationOnce(() => new Promise(resolve => { resolveRaw = resolve }))
  persistedTaskHistoryMock.mockResolvedValueOnce(page).mockImplementationOnce(() => new Promise(resolve => { resolvePage = resolve }))
  const wrapper = mount(Panel, { props: target })
  try {
    await wrapper.get('[data-testid="switch-port-history-all"]').trigger('click'); await flushPromises()
    const [firstRow, secondRow] = wrapper.findAll('tbody tr')
    await firstRow!.get('[data-testid="collection-history-switch-port-facts"]').trigger('click')
    const factsSignal = exactSwitchHistoryMock.mock.lastCall?.[2] as AbortSignal
    await secondRow!.get('button').trigger('click')
    const rawSignal = mocks.getV2PersistedTaskRawEvidence.mock.lastCall?.[4] as AbortSignal
    expect(factsSignal.aborted).toBe(true)
    await wrapper.get('[data-testid="switch-port-history-next"]').trigger('click')
    const pageSignal = persistedTaskHistoryMock.mock.lastCall?.[1].signal as AbortSignal
    expect(rawSignal.aborted).toBe(true)
    await wrapper.setProps({ launchId: 'b'.repeat(32) })
    expect(pageSignal.aborted).toBe(true)
    resolveFacts({ ...first, captured_address: '192.0.2.82', items: [{ interface_name: 'Stale-Facts' }] })
    resolveRaw(new TextEncoder().encode('Stale-Raw'))
    resolvePage({ ...page, items: [{ ...second, task_id: '41', session_id: '42' }], next_cursor: null })
    await flushPromises()
    expect(wrapper.find('tbody tr').exists()).toBe(false)
    expect(wrapper.find('[data-testid="collection-history-raw"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="collection-history-switch-port-facts-panel"]').exists()).toBe(false)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it('keeps the returned switch-port evidence reader available for the selected address', async () => {
  const target = { ...props, operation: 'SWITCH_PORT_INVENTORY' as const, persistedSwitchPorts: true, addressRole: 'PRIMARY' }
  const observedAtNs = String(BigInt(Date.parse('2026-12-22T12:01')) * 1000000n)
  const item = { task_id: '12', session_id: '13', site_id: target.siteId, operation: target.operation,
    source_id: '2', generation_id: '3', device_id: target.deviceId, address_id: target.addressId,
    role: 'PRIMARY', observed_at_ns: observedAtNs, capture_at_ns: observedAtNs, outcome: 'OBSERVED', fact_count: 1,
    raw_receipt_sha256: 'a'.repeat(64), raw_locator: 'machine-transfer/abcdef0123456789-9.raw', source_name: '现场电脑',
    resource_evidence: 'COMMITTED_FACTS_NATIVE_RAW_REPARSED', observations: [{ interface_name: 'GE1/0/1' }],
  }
  mocks.getV2ImportedResourceHistory.mockResolvedValueOnce({ site_id: target.siteId, launch_id: target.launchId,
    device_id: target.deviceId, address_id: target.addressId, operation: target.operation,
    evidence: 'MACHINE_RESOURCE_RETURN_RECONCILED', items: [item], sources: [{ source_id: '2', name: '现场电脑' }], next_cursor: null,
  })
  mocks.getV2CollectionHistoryRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('returned switch ports'))
  const wrapper = mount(Panel, { props: target })
  try {
    await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-22T12:00')
    await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-22T12:02')
    await wrapper.get('[data-testid="imported-resource-history"]').trigger('click'); await flushPromises()
    await wrapper.get('tbody tr button').trigger('click'); await flushPromises()
    expect(mocks.getV2CollectionHistoryRawEvidence).toHaveBeenCalledWith(
      { siteId: target.siteId, launchId: target.launchId }, '12', item.raw_receipt_sha256, expect.any(AbortSignal),
      { operation: target.operation, deviceId: target.deviceId, addressId: target.addressId },
    )
    expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('returned switch ports')
    expect(persistedTaskHistoryMock).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it.each([{ session_id: '14' }, { state: 'RUNNING' }])('rejects FIT-AP Raw save when the selected task differs (%j)', async overrides => {
  mocks.getV2CollectionHistory.mockResolvedValue(rawReplayPage())
  mockOpticalTaskStatus(overrides)
  const wrapper = mount(Panel, { props: { ...props, addressRole: 'PRIMARY', autoLoad: true } })
  try {
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === '保存 Raw')!.trigger('click')
    await flushPromises()
    expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
    expect(wrapper.get('[role="alert"]').text()).toContain('任务回读与该条光衰历史不一致')
    expect(wrapper.findAll('button').find(button => button.text() === '保存 Raw')!.attributes('disabled')).toBeUndefined()
  } finally { wrapper.unmount() }
})

it('does not open the FIT-AP Raw save dialog when the selected address role changes during task verification', async () => {
  const page = rawReplayPage()
  mocks.getV2CollectionHistory.mockResolvedValue(page)
  let finishStatus!: (value: Record<string, unknown>) => void
  mocks.getV2CollectionTaskStatus.mockImplementationOnce(() => new Promise(resolve => { finishStatus = resolve }))
  const wrapper = mount(Panel, { props: { ...props, addressRole: 'PRIMARY', autoLoad: true } })
  try {
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === '保存 Raw')!.trigger('click')
    await flushPromises()
    await wrapper.setProps({ addressRole: 'BACKUP' })
    finishStatus({
      site_id: props.siteId, launch_id: props.launchId, operation: 'FIT_AP_OPTICAL', task_id: '12',
      session_id: '13', state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 1,
    })
    await flushPromises()
    expect(mocks.getV2CollectionTaskStatus.mock.calls[0]![2]).toMatchObject({ aborted: true })
    expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it('discards a FIT-AP Raw save completion after switching to the other address role', async () => {
  const page = rawReplayPage()
  const backupAddress = '24'
  const backupPage = rawReplayPage('FIT_AP_OPTICAL', backupAddress)
  mocks.getV2CollectionHistory.mockResolvedValueOnce(page).mockResolvedValueOnce({ ...backupPage, items: [] })
  mockOpticalTaskStatus()
  let finishSave!: (value: { status: 'saved' }) => void
  mocks.downloadBackendResource.mockImplementationOnce(() => new Promise(resolve => { finishSave = resolve }))
  const wrapper = mount(Panel, { props: { ...props, addressRole: 'PRIMARY', autoLoad: true } })
  try {
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === '保存 Raw')!.trigger('click')
    await flushPromises()
    await wrapper.setProps({ addressId: backupAddress, addressRole: 'BACKUP' })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    finishSave({ status: 'saved' })
    await flushPromises()
    expect(mocks.downloadBackendResource).toHaveBeenCalledOnce()
    expect(wrapper.get('[role="status"]').text()).toBe('暂无已索引的历史任务。')
    expect(wrapper.text()).not.toContain('Raw 已保存。')
  } finally { wrapper.unmount() }
})

it.each(['SWITCH_LLDP', 'SWITCH_PORT_INVENTORY'] as const)('replays %s only through receipt-bound Raw evidence', async operation => {
  const switchProps = { ...props, operation }
  const item = {
    task_id: '12', session_id: '13', site_id: props.siteId, operation, source_id: '2', generation_id: '3',
    device_id: props.deviceId, address_id: props.addressId, role: 'PRIMARY', observed_at_ns: '101',
    outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: 'a'.repeat(64), raw_file_id: 'b'.repeat(32),
    receipt_file_id: 'c'.repeat(32), raw_locator: `switch-${operation === 'SWITCH_LLDP' ? 'lldp' : 'port-inventory'}/session-13/1.raw`,
  }
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    site_id: props.siteId, launch_id: props.launchId, operation, device_id: props.deviceId, address_id: props.addressId,
    evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [item],
  })
  mocks.getV2CollectionHistoryRawEvidence.mockResolvedValueOnce(new TextEncoder().encode(`${operation} raw`))
  const wrapper = mount(Panel, { props: switchProps })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '回放 Raw')!.trigger('click')
  await flushPromises()
  expect(mocks.getV2CollectionHistoryRawEvidence).toHaveBeenCalledWith(
    { siteId: props.siteId, launchId: props.launchId }, '12', 'a'.repeat(64), expect.any(AbortSignal), undefined,
  )
  expect(mocks.getV2CollectionHistoryRaw).not.toHaveBeenCalled()
  expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain(`${operation} raw`)
  wrapper.unmount()
})

it('opens MR Channel Busy History and replays its radio-bound Raw evidence', async () => {
  const channelBusyProps = { ...props, operation: 'MR_CHANNEL_BUSY' as const, addressRole: 'BACKUP' }
  const item = {
    task_id: '12', session_id: '13', site_id: props.siteId, operation: 'MR_CHANNEL_BUSY' as const,
    source_id: '2', generation_id: '3', device_id: props.deviceId, address_id: props.addressId,
    role: 'BACKUP' as const, observed_at_ns: '101', outcome: 'OBSERVED' as const, fact_count: 2,
    raw_receipt_sha256: 'a'.repeat(64), raw_file_id: 'b'.repeat(32), receipt_file_id: 'c'.repeat(32),
    raw_locator: 'mr_channel_busy/session-13/1.raw',
  }
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    site_id: props.siteId, launch_id: props.launchId, operation: channelBusyProps.operation,
    device_id: props.deviceId, address_id: props.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [item],
  })
  mocks.getV2CollectionHistoryRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('display ar5drv 2 channelbusy'))
  const wrapper = mount(Panel, { props: channelBusyProps })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(mocks.getV2CollectionHistory).toHaveBeenCalledWith({
    siteId: props.siteId, launchId: props.launchId, operation: 'MR_CHANNEL_BUSY',
    deviceId: props.deviceId, addressId: props.addressId, role: 'BACKUP',
  }, { limit: 20 })
  expect(wrapper.text()).toContain('MR Channel Busy')
  await wrapper.findAll('button').find(button => button.text() === '回放 Raw')!.trigger('click')
  await flushPromises()
  expect(mocks.getV2CollectionHistoryRawEvidence).toHaveBeenCalledWith(
    { siteId: props.siteId, launchId: props.launchId }, '12', 'a'.repeat(64), expect.any(AbortSignal), undefined,
  )
  expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('display ar5drv 2 channelbusy')
  wrapper.unmount()
})

it.each([false, true])('reads Channel Busy archive pages and replays exact Raw with fixed window %s', async fixed => {
  const archiveProps={...props,operation:'MR_CHANNEL_BUSY' as const,addressRole:'PRIMARY' as const}
  const window = { from: '2026-12-20T00:00:15.250Z', before: '2026-12-21T00:01:30.125Z' }
  const range = fixed ? window : {
    from: new Date('2026-12-20T00:00').toISOString(), before: new Date('2026-12-21T00:00').toISOString(),
  }
  const target = { siteId: props.siteId, launchId: props.launchId, deviceId: props.deviceId,
    addressId: props.addressId, role: 'PRIMARY', ...range }
  const row={task_id:'32',session_id:'33',site_id:props.siteId,operation:'MR_CHANNEL_BUSY',device_id:props.deviceId,address_id:props.addressId,
    role:'PRIMARY',observed_at_ns:'2026',outcome:'OBSERVED',fact_count:2,raw_receipt_sha256:'d'.repeat(64),raw_locator:'mr_channel_busy/session-33/1.raw'}
  const cursor={observed_at_ns:'2026',task_id:'32'}
  nativeMrMocks.getNativeMrArchive.mockResolvedValueOnce({items:[row],next_cursor:cursor})
    .mockResolvedValueOnce({items:[],next_cursor:null})
  const wrapper=mount(Panel,{props:{ ...archiveProps, ...(fixed ? { fixedWindow: window } : {}) }})
  if (fixed) {
    expect(wrapper.find('input[type="datetime-local"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="imported-resource-history"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('读取 Tasks / History')
  } else {
    await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-20T00:00')
    await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-21T00:00')
  }
  await wrapper.get('[data-testid="native-mr-archive-history"]').trigger('click')
  await flushPromises()
  expect(nativeMrMocks.getNativeMrArchive).toHaveBeenCalledWith(target,
    expect.objectContaining({operation:'MR_CHANNEL_BUSY',signal:expect.any(AbortSignal)}))
  expect(wrapper.text()).toContain('32')
  nativeMrMocks.getNativeMrArchiveRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('channel busy raw'))
  await wrapper.findAll('button').find(button=>button.text()==='回放 Raw')!.trigger('click')
  await flushPromises()
  expect(nativeMrMocks.getNativeMrArchiveRawEvidence).toHaveBeenCalledWith({siteId:props.siteId,launchId:props.launchId,
    deviceId:props.deviceId,addressId:props.addressId,role:'PRIMARY',operation:'MR_CHANNEL_BUSY',taskId:'32',sessionId:'33',receiptSha256:'d'.repeat(64)},expect.any(AbortSignal))
  mocks.downloadBackendResource.mockResolvedValueOnce({status:'saved'})
  await wrapper.findAll('button').find(button=>button.text()==='保存 Raw')!.trigger('click')
  await flushPromises()
  expect(nativeMrMocks.nativeMrArchiveRawDownloadRequest).toHaveBeenCalledWith({siteId:props.siteId,launchId:props.launchId,
    deviceId:props.deviceId,addressId:props.addressId,role:'PRIMARY',operation:'MR_CHANNEL_BUSY',taskId:'32',sessionId:'33',receiptSha256:'d'.repeat(64)})
  nativeMrMocks.getNativeMrChannelBusyResult.mockResolvedValueOnce({outcome:'OBSERVED',fact_count:2,command:{observations:[{
    ordinal:1,radio:2,row_index:1,device_time:'12:01:02',ctl_busy:4,tx_busy:5,rx_busy:6,ext_busy:null,ctl_channel:36,
    channel_band:'5GHz',bandwidth_mhz:80,record_interval_seconds:60,
  }]}})
  await wrapper.get('[data-testid="native-mr-channel-busy-facts-32"]').trigger('click')
  await flushPromises()
  expect(nativeMrMocks.getNativeMrChannelBusyResult).toHaveBeenCalledWith(expect.objectContaining({operation:'MR_CHANNEL_BUSY',taskId:'32',outcome:'OBSERVED',factCount:2}),expect.any(AbortSignal))
  expect(wrapper.get('[data-testid="native-mr-channel-busy-facts"]').text()).toContain('12:01:02')
  expect(wrapper.get('[data-testid="native-mr-channel-busy-facts"]').text()).toContain('36')
  await wrapper.get('[data-testid="native-mr-archive-next"]').trigger('click')
  await flushPromises()
  expect(nativeMrMocks.getNativeMrArchive).toHaveBeenLastCalledWith(target,expect.objectContaining({after:cursor,operation:'MR_CHANNEL_BUSY'}))
  mocks.downloadBackendResource.mockResolvedValueOnce({ status: 'saved' })
  await wrapper.get('[data-testid="native-mr-archive-export"]').trigger('click')
  await flushPromises()
  expect(nativeMrMocks.nativeMrArchiveDownloadRequest).toHaveBeenCalledWith(target, 'MR_CHANNEL_BUSY')
  wrapper.unmount()
})

it('keeps the verified MR archive page, cursor, and Raw after a failed continuation', async () => {
  const archiveProps={...props,operation:'MR_CHANNEL_BUSY' as const,addressRole:'PRIMARY' as const}
  const window = { from: '2026-12-20T00:00:00.000Z', before: '2026-12-21T00:00:00.000Z' }
  const target = { siteId: props.siteId, launchId: props.launchId, deviceId: props.deviceId,
    addressId: props.addressId, role: 'PRIMARY', ...window }
  const row={task_id:'32',session_id:'33',site_id:props.siteId,operation:'MR_CHANNEL_BUSY',device_id:props.deviceId,address_id:props.addressId,
    role:'PRIMARY',observed_at_ns:'2026',outcome:'OBSERVED',fact_count:2,raw_receipt_sha256:'d'.repeat(64),raw_locator:'mr_channel_busy/session-33/1.raw'}
  const cursor={observed_at_ns:'2026',task_id:'32'}
  nativeMrMocks.getNativeMrArchive.mockResolvedValueOnce({items:[row],next_cursor:cursor})
    .mockRejectedValueOnce(new Error('下一页归档暂不可用'))
  nativeMrMocks.getNativeMrArchiveRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('verified channel busy raw'))
  const wrapper=mount(Panel,{props:{...archiveProps,fixedWindow:window}})
  try {
    await wrapper.get('[data-testid="native-mr-archive-history"]').trigger('click')
    await flushPromises()
    await wrapper.findAll('button').find(button=>button.text()==='回放 Raw')!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('verified channel busy raw')

    await wrapper.get('[data-testid="native-mr-archive-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('下一页归档暂不可用')
    expect(wrapper.text()).toContain('32')
    expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('verified channel busy raw')
    expect(wrapper.find('[data-testid="native-mr-archive-next"]').exists()).toBe(true)
    expect(nativeMrMocks.getNativeMrArchive).toHaveBeenLastCalledWith(target,expect.objectContaining({after:cursor}))
  } finally { wrapper.unmount() }
})

it('invalidates a pending Channel Busy archive page and cursor when the archive window changes', async () => {
  let resolveNextPage!: (value: { items: unknown[]; next_cursor: object | null }) => void
  const pendingNextPage = new Promise<{ items: unknown[]; next_cursor: object | null }>(resolve => { resolveNextPage = resolve })
  const oldWindow = { from: '2026-12-20T00:00:00.000Z', before: '2026-12-21T00:00:00.000Z' }
  const newWindow = { from: oldWindow.before, before: '2026-12-22T00:00:00.000Z' }
  const cursor = { observed_at_ns: String(BigInt(Date.parse(oldWindow.from)) * 1000000n + 1n), task_id: '32' }
  nativeMrMocks.getNativeMrArchive.mockResolvedValueOnce({ items: [], next_cursor: cursor })
    .mockReturnValueOnce(pendingNextPage)
    .mockResolvedValueOnce({ items: [], next_cursor: null })
  const wrapper = mount(Panel, { props: { ...props, operation: 'MR_CHANNEL_BUSY', addressRole: 'PRIMARY', fixedWindow: oldWindow } })
  try {
    await wrapper.get('[data-testid="native-mr-archive-history"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="native-mr-archive-next"]').trigger('click')
    const request = nativeMrMocks.getNativeMrArchive.mock.calls[1]?.[1]
    expect(request?.after).toEqual(cursor)

    await wrapper.setProps({ fixedWindow: newWindow })
    expect(request?.signal.aborted).toBe(true)
    resolveNextPage({ items: [], next_cursor: cursor })
    await flushPromises()
    expect(wrapper.find('[data-testid="native-mr-archive-next"]').exists()).toBe(false)

    await wrapper.get('[data-testid="native-mr-archive-history"]').trigger('click')
    await flushPromises()
    expect(nativeMrMocks.getNativeMrArchive).toHaveBeenLastCalledWith(expect.objectContaining(newWindow),
      expect.objectContaining({ after: undefined, operation: 'MR_CHANNEL_BUSY' }))
  } finally { wrapper.unmount() }
})

it('disables formal Raw replay when History has no committed receipt digest', async () => {
  const panelProps = { ...props, operation: 'AC_FIT_AP_RESOURCES' as const }
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    site_id: props.siteId, launch_id: props.launchId, operation: panelProps.operation,
    device_id: props.deviceId, address_id: props.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX',
    items: [{
      task_id: '14', session_id: '15', site_id: props.siteId, operation: panelProps.operation,
      source_id: '2', generation_id: '3', device_id: props.deviceId, address_id: props.addressId,
      role: 'PRIMARY', observed_at_ns: '102', outcome: 'FAILED', fact_count: null,
      raw_receipt_sha256: null, raw_file_id: null, receipt_file_id: null, raw_locator: null,
    }],
  })
  const wrapper = mount(Panel, { props: panelProps })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.findAll('button').find(button => button.text() === '回放 Raw')?.attributes('disabled')).toBeDefined()
  expect(mocks.getV2CollectionHistoryRawEvidence).not.toHaveBeenCalled()
  wrapper.unmount()
})

it.each(['SWITCH_LLDP', 'SWITCH_PORT_INVENTORY'] as const)('keeps %s Facts and Raw on the same task during late reads', async operation => {
  const items = ['12','14'].map((task_id, index) => ({
    task_id, session_id: String(Number(task_id) + 1), site_id: props.siteId, operation,
    source_id: '2', generation_id: '3', device_id: props.deviceId, address_id: props.addressId,
    role: 'PRIMARY', observed_at_ns: String(101 + index), outcome: 'OBSERVED', fact_count: 0,
    raw_receipt_sha256: (index ? 'b' : 'a').repeat(64),
  }))
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    site_id: props.siteId, launch_id: props.launchId, operation, device_id: props.deviceId, address_id: props.addressId,
    evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items,
  })
  const wrapper = mount(Panel, { props: { ...props, operation } })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  const raw = wrapper.findAll('button').filter(button => button.text() === '回放 Raw')
  const facts = wrapper.findAll(operation === 'SWITCH_LLDP' ? '[data-testid="collection-history-switch-lldp"]'
    : '[data-testid="collection-history-switch-port-facts"]')
  let finish!: () => void
  mocks.getV2CollectionHistoryRawEvidence.mockImplementationOnce(() => new Promise(resolve => {
    finish = () => resolve(new TextEncoder().encode('late task 12'))
  }))
  await raw[0]!.trigger('click')
  exactSwitchHistoryMock.mockResolvedValueOnce({ task_id: '14', captured_address: '192.0.2.14', items: [] })
  await facts[1]!.trigger('click')
  expect(mocks.getV2CollectionHistoryRawEvidence.mock.lastCall?.[3].aborted).toBe(true)
  finish()
  await flushPromises()
  expect(wrapper.text()).not.toContain('late task 12')
  expect(wrapper.text()).toContain('192.0.2.14')
  mocks.getV2CollectionHistoryRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('same task'))
  await raw[1]!.trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('192.0.2.14')
  expect(wrapper.text()).toContain('same task')
  mocks.getV2CollectionHistoryRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('new task'))
  await raw[0]!.trigger('click')
  await flushPromises()
  expect(wrapper.text()).not.toContain('192.0.2.14')
  expect(wrapper.text()).toContain('new task')
  wrapper.unmount()
})

it('renders receipt-bound LLDP neighbor Facts from the formal History page', async () => {
  const switchProps={...props,operation:'SWITCH_LLDP' as const}
  const item={task_id:'12',session_id:'13',site_id:props.siteId,operation:'SWITCH_LLDP',source_id:'2',generation_id:'3',device_id:props.deviceId,
    address_id:props.addressId,role:'BACKUP',observed_at_ns:'101',outcome:'OBSERVED',fact_count:1,raw_receipt_sha256:'a'.repeat(64),
    raw_file_id:'b'.repeat(32),receipt_file_id:'c'.repeat(32),raw_locator:'switch_lldp/session-13/1.raw'}
  mocks.getV2CollectionHistory.mockResolvedValueOnce({site_id:props.siteId,launch_id:props.launchId,operation:'SWITCH_LLDP',device_id:props.deviceId,
    address_id:props.addressId,evidence:'COMMITTED_RAW_AND_CURRENT_INDEX',items:[item]})
  exactSwitchHistoryMock.mockResolvedValueOnce({task_id:'12',session_id:'13',device_id:props.deviceId,address_id:props.addressId,site_id:props.siteId,
    launch_id:props.launchId,role:'BACKUP',observed_at_ns:'101',receipt_sha256:'a'.repeat(64),captured_address:'192.0.2.10',vendor:'H3C',
    evidence:'NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS',items:[{local_interface:'GE1/0/1',neighbor_sysname:'switch-02',neighbor_interface:'GE1/0/24',neighbor_mac:'00:11:22:33:44:55',neighbor_ip:'192.0.2.20'}]})
  const wrapper=mount(Panel,{props:switchProps});await wrapper.get('button').trigger('click');await flushPromises()
  await wrapper.get('[data-testid="collection-history-switch-lldp"]').trigger('click');await flushPromises()
  expect(exactSwitchHistoryMock).toHaveBeenCalledWith({siteId:props.siteId,launchId:props.launchId},expect.objectContaining({task_id:'12',session_id:'13',
    operation:'SWITCH_LLDP',state:'COMPLETED',device_id:props.deviceId,address_id:props.addressId,role:'BACKUP',completed_at_ns:'101',outcome:'OBSERVED',
    fact_count:1,raw_receipt_sha256:'a'.repeat(64)}),expect.any(AbortSignal))
  expect(wrapper.get('[data-testid="collection-history-switch-lldp-facts"]').text()).toContain('switch-02')
  expect(wrapper.text()).toContain('GE1/0/24')
  wrapper.unmount()
})

it('shows a verified zero-neighbor LLDP result without inferring offline state',async()=>{
  const switchProps={...props,operation:'SWITCH_LLDP' as const}
  mocks.getV2CollectionHistory.mockResolvedValueOnce({site_id:props.siteId,launch_id:props.launchId,operation:'SWITCH_LLDP',device_id:props.deviceId,
    address_id:props.addressId,evidence:'COMMITTED_RAW_AND_CURRENT_INDEX',items:[{task_id:'12',session_id:'13',site_id:props.siteId,operation:'SWITCH_LLDP',
      source_id:null,generation_id:null,device_id:props.deviceId,address_id:props.addressId,role:'PRIMARY',observed_at_ns:'101',outcome:'OBSERVED',fact_count:0,
      raw_receipt_sha256:'a'.repeat(64),raw_file_id:null,receipt_file_id:null,raw_locator:'switch_lldp/session-13/1.raw'}]})
  exactSwitchHistoryMock.mockResolvedValueOnce({task_id:'12',session_id:'13',device_id:props.deviceId,address_id:props.addressId,site_id:props.siteId,
    launch_id:props.launchId,role:'PRIMARY',observed_at_ns:'101',receipt_sha256:'a'.repeat(64),captured_address:'192.0.2.10',vendor:'H3C',
    evidence:'NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS',items:[]})
  const wrapper=mount(Panel,{props:switchProps});await wrapper.get('button').trigger('click');await flushPromises()
  await wrapper.get('[data-testid="collection-history-switch-lldp"]').trigger('click');await flushPromises()
  expect(wrapper.get('[data-testid="collection-history-switch-lldp-facts"]').text()).toContain('原始回显核实为零条 LLDP 邻居')
  wrapper.unmount()
})

it('rejects unreadable LLDP Facts without rendering a business result',async()=>{
  const switchProps={...props,operation:'SWITCH_LLDP' as const}
  mocks.getV2CollectionHistory.mockResolvedValueOnce({site_id:props.siteId,launch_id:props.launchId,operation:'SWITCH_LLDP',device_id:props.deviceId,
    address_id:props.addressId,evidence:'COMMITTED_RAW_AND_CURRENT_INDEX',items:[{task_id:'12',session_id:'13',site_id:props.siteId,operation:'SWITCH_LLDP',
      source_id:null,generation_id:null,device_id:props.deviceId,address_id:props.addressId,role:'PRIMARY',observed_at_ns:'101',outcome:'OBSERVED',fact_count:1,
      raw_receipt_sha256:'a'.repeat(64),raw_file_id:null,receipt_file_id:null,raw_locator:'switch_lldp/session-13/1.raw'}]})
  exactSwitchHistoryMock.mockRejectedValueOnce(new Error('交换机历史 Facts 与所选任务不一致'))
  const wrapper=mount(Panel,{props:switchProps});await wrapper.get('button').trigger('click');await flushPromises()
  await wrapper.get('[data-testid="collection-history-switch-lldp"]').trigger('click');await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('交换机历史 Facts 与所选任务不一致')
  expect(wrapper.find('[data-testid="collection-history-switch-lldp-facts"]').exists()).toBe(false)
  wrapper.unmount()
})

it('aborts LLDP Facts reads and ignores late results after address scope changes',async()=>{
  const switchProps={...props,operation:'SWITCH_LLDP' as const}
  mocks.getV2CollectionHistory.mockResolvedValueOnce({site_id:props.siteId,launch_id:props.launchId,operation:'SWITCH_LLDP',device_id:props.deviceId,
    address_id:props.addressId,evidence:'COMMITTED_RAW_AND_CURRENT_INDEX',items:[{task_id:'12',session_id:'13',site_id:props.siteId,operation:'SWITCH_LLDP',
      source_id:null,generation_id:null,device_id:props.deviceId,address_id:props.addressId,role:'PRIMARY',observed_at_ns:'101',outcome:'OBSERVED',fact_count:1,
      raw_receipt_sha256:'a'.repeat(64),raw_file_id:null,receipt_file_id:null,raw_locator:'switch_lldp/session-13/1.raw'}]})
  let resolveResult!: (value:unknown)=>void
  exactSwitchHistoryMock.mockImplementationOnce(()=>new Promise(resolve=>{resolveResult=resolve}))
  const wrapper=mount(Panel,{props:switchProps});await wrapper.get('button').trigger('click');await flushPromises()
  await wrapper.get('[data-testid="collection-history-switch-lldp"]').trigger('click')
  const signal=exactSwitchHistoryMock.mock.calls[0]![2] as AbortSignal
  await wrapper.setProps({addressId:'9007199254740996'})
  expect(signal.aborted).toBe(true)
  resolveResult({task_id:'12',session_id:'13',device_id:props.deviceId,address_id:props.addressId,site_id:props.siteId,launch_id:props.launchId,
    role:'PRIMARY',observed_at_ns:'101',receipt_sha256:'a'.repeat(64),captured_address:'192.0.2.10',vendor:'H3C',
    evidence:'NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS',items:[{local_interface:'GE1/0/1'}]})
  await flushPromises()
  expect(wrapper.find('[data-testid="collection-history-switch-lldp-facts"]').exists()).toBe(false)
  wrapper.unmount()
})

it('renders receipt-bound switch port Facts from the formal History page', async () => {
  const switchProps={...props,operation:'SWITCH_PORT_INVENTORY' as const}
  const item={task_id:'12',session_id:'13',site_id:props.siteId,operation:'SWITCH_PORT_INVENTORY',source_id:'2',generation_id:'3',device_id:props.deviceId,
    address_id:props.addressId,role:'PRIMARY',observed_at_ns:'101',outcome:'OBSERVED',fact_count:1,raw_receipt_sha256:'a'.repeat(64),
    raw_file_id:'b'.repeat(32),receipt_file_id:'c'.repeat(32),raw_locator:'switch_port_inventory/session-13/1.raw'}
  mocks.getV2CollectionHistory.mockResolvedValueOnce({site_id:props.siteId,launch_id:props.launchId,operation:'SWITCH_PORT_INVENTORY',device_id:props.deviceId,
    address_id:props.addressId,evidence:'COMMITTED_RAW_AND_CURRENT_INDEX',items:[item]})
  exactSwitchHistoryMock.mockResolvedValueOnce({task_id:'12',session_id:'13',device_id:props.deviceId,address_id:props.addressId,site_id:props.siteId,
    launch_id:props.launchId,role:'PRIMARY',observed_at_ns:'101',receipt_sha256:'a'.repeat(64),captured_address:'192.0.2.10',vendor:'H3C',
    evidence:'NATIVE_RAW_REPARSED_COMMITTED_FACTS',items:[{interface_name:'GE1/0/1',status:'UP',speed:'1000',duplex:'FULL',neighbor_sysname:'switch-02',neighbor_interface:'GE1/0/24'}]})
  const wrapper=mount(Panel,{props:switchProps});await wrapper.get('button').trigger('click');await flushPromises()
  await wrapper.get('[data-testid="collection-history-switch-port-facts"]').trigger('click');await flushPromises()
  expect(exactSwitchHistoryMock).toHaveBeenCalledWith({siteId:props.siteId,launchId:props.launchId},expect.objectContaining({task_id:'12',session_id:'13',
    operation:'SWITCH_PORT_INVENTORY',state:'COMPLETED',device_id:props.deviceId,address_id:props.addressId,role:'PRIMARY',completed_at_ns:'101',
    outcome:'OBSERVED',fact_count:1,raw_receipt_sha256:'a'.repeat(64)}),expect.any(AbortSignal))
  expect(wrapper.get('[data-testid="collection-history-switch-port-facts-panel"]').text()).toContain('GE1/0/1')
  expect(wrapper.text()).toContain('switch-02')
  expect(wrapper.find('[data-testid="collection-history-switch-lldp-facts"]').exists()).toBe(false)
  wrapper.unmount()
})

it('fails closed when formal resource History returns a mismatched scope or cursor', async () => {
  mocks.getV2CollectionHistory.mockResolvedValue({
    site_id: props.siteId, launch_id: props.launchId, operation: props.operation,
    device_id: '999', address_id: props.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX',
    items: [{ task_id:'12', session_id:'13', site_id:props.siteId, operation:props.operation, source_id:null, generation_id:null,
      device_id:props.deviceId, address_id:props.addressId, role:null, observed_at_ns:'100', outcome:'OBSERVED', fact_count:1,
      raw_receipt_sha256:'a'.repeat(64), raw_file_id:null, receipt_file_id:null, raw_locator:'x' }],
    next_cursor: null,
  })
  const wrapper=mount(Panel,{props:{...props,autoLoad:true}})
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('范围或证据不一致')
  expect(wrapper.find('tbody').exists()).toBe(false)
  wrapper.unmount()
})

it('automatically reads formal Tasks / History when the batch page requests a refresh', async () => {
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    site_id: props.siteId, launch_id: props.launchId, operation: props.operation,
    device_id: props.deviceId, address_id: props.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [],
  })
  const wrapper = mount(Panel, { props: { ...props, autoLoad: true } })
  await flushPromises()
  expect(mocks.getV2CollectionHistory).toHaveBeenCalledWith({
    siteId: props.siteId, launchId: props.launchId, operation: props.operation,
    deviceId: props.deviceId, addressId: props.addressId,
  }, { limit: 20 })
  expect(wrapper.text()).toContain('暂无已索引的历史任务')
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

function rawReplayPage(operation: 'FIT_AP_OPTICAL' | 'AC_FIT_AP_RESOURCES' = 'FIT_AP_OPTICAL', addressId = props.addressId, role = 'PRIMARY') {
  const binding = { site_id: props.siteId, operation, device_id: props.deviceId, address_id: addressId }
  return { ...binding, launch_id: props.launchId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', next_cursor: null,
    items: ['12', '14'].map((taskId, index) => ({ ...binding, task_id: taskId, session_id: '13',
      observed_at_ns: String(101 + index), role, outcome: 'OBSERVED', fact_count: 1,
      raw_receipt_sha256: 'a'.repeat(64), raw_locator: 'fit_ap_optical/session-13/1.raw' })) }
}

function mockOpticalTaskStatus(overrides: Record<string, unknown> = {}) {
  mocks.getV2CollectionTaskStatus.mockImplementation(async (_scope, taskId) => ({
    site_id: props.siteId, launch_id: props.launchId, operation: 'FIT_AP_OPTICAL', task_id: taskId,
    session_id: '13', state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 1, ...overrides,
  }))
}

it.each(['FIT_AP_OPTICAL', 'AC_FIT_AP_RESOURCES'] as const)('keeps the most recently chosen %s Raw when another row finishes late', async operation => {
  const encode = new TextEncoder()
  let finishFirst!: (value: Uint8Array) => void
  mocks.getV2CollectionHistory.mockResolvedValue(rawReplayPage(operation))
  mockOpticalTaskStatus()
  const readRaw = mocks.getV2CollectionHistoryRawEvidence
  readRaw.mockImplementationOnce(() => new Promise(resolve => { finishFirst = resolve }))
    .mockResolvedValueOnce(encode.encode('second selected Raw'))
  const wrapper = mount(Panel, { props: { ...props, operation, autoLoad: true } })
  try {
    await flushPromises()
    const rows = wrapper.findAll('tbody tr')
    await rows[0]!.get('button').trigger('click'); await flushPromises()
    await rows[1]!.get('button').trigger('click'); await flushPromises()
    expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('second selected Raw')
    finishFirst(encode.encode('first stale Raw')); await flushPromises()
    expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('second selected Raw')
    expect(wrapper.text()).not.toContain('first stale Raw')
    expect(readRaw.mock.calls[0]![3]).toMatchObject({ aborted: true })
  } finally { wrapper.unmount() }
})

const persistedAcProps = { ...props, operation: 'AC_FIT_AP_RESOURCES' as const, addressRole: 'BACKUP', persistedAcResources: true, autoLoad: true }
const persistedAcRow = {
  session_id: '13', task_id: '12', operation: 'AC_FIT_AP_RESOURCES', state: 'COMPLETED',
  source_id: '2', generation_id: '3', device_id: props.deviceId, address_id: props.addressId, role: 'BACKUP',
  completed_at_ns: '200', outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: 'a'.repeat(64),
}
const persistedAcPage = { site_id: props.siteId, launch_id: props.launchId, next_cursor: null, unknown_time_count: 0 }

it('continues exact AC history through an empty display page and replays and saves indexed Raw', async () => {
  persistedTaskHistoryMock.mockResolvedValueOnce({ ...persistedAcPage, next_cursor: '15', items: [
    { ...persistedAcRow, session_id: '15', task_id: '14', state: 'RUNNING', outcome: null, completed_at_ns: null, raw_receipt_sha256: null },
  ] }).mockResolvedValueOnce({ ...persistedAcPage, items: [persistedAcRow,
    { ...persistedAcRow, session_id: '11', task_id: '10', state: 'FAILED', outcome: 'FAILED', fact_count: null, raw_receipt_sha256: null },
    { ...persistedAcRow, session_id: '10', task_id: '9', state: 'DRAIN_UNCONFIRMED', outcome: 'DRAIN_UNCONFIRMED', fact_count: null, raw_receipt_sha256: null },
  ] })
  mocks.getV2PersistedTaskRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('historical AC Raw'))
  mocks.downloadBackendResource.mockResolvedValueOnce({ status: 'saved' })
  const wrapper = mount(Panel, { props: persistedAcProps })
  try {
    await flushPromises()
    const scope = { siteId: props.siteId, launchId: props.launchId }
    const request = { operation: 'AC_FIT_AP_RESOURCES', target: { deviceId: props.deviceId, addressId: props.addressId, role: 'BACKUP' } }
    expect(persistedTaskHistoryMock).toHaveBeenLastCalledWith(scope, expect.objectContaining({ ...request, cursor: null }))
    expect(wrapper.get('[role="status"]').text()).toContain('继续下一页')
    expect(wrapper.find('tbody tr').exists()).toBe(false)
    await wrapper.get('[data-testid="collection-history-next"]').trigger('click')
    await flushPromises()
    expect(persistedTaskHistoryMock).toHaveBeenLastCalledWith(scope, expect.objectContaining({ ...request, cursor: '15' }))
    const headers = wrapper.findAll('thead th').map(cell => cell.text())
    const addressColumn = headers.indexOf('采集时地址 ID / 角色')
    expect(addressColumn).toBeGreaterThanOrEqual(0)
    const rows = wrapper.findAll('tbody tr')
    expect(rows).toHaveLength(3)
    for (const row of rows) {
      const cells = row.findAll('td')
      expect(cells).toHaveLength(headers.length)
      expect(cells[addressColumn]?.text()).toBe(props.addressId + ' · 备用')
    }
    const [observed, failed, unconfirmed] = rows
    expect(failed!.text()).toContain('失败')
    expect(unconfirmed!.text()).toContain('排空未确认')
    for (const row of [failed!, unconfirmed!]) {
      expect(row.get('button').attributes('disabled')).toBeDefined()
      expect(row.findAll('button')).toHaveLength(1)
    }
    await observed!.findAll('button').find(button => button.text() === '回放 Raw')!.trigger('click')
    await flushPromises()
    expect(mocks.getV2PersistedTaskRawEvidence).toHaveBeenCalledExactlyOnceWith(scope, '12', '13', 'a'.repeat(64), expect.any(AbortSignal))
    expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('historical AC Raw')
    await observed!.findAll('button').find(button => button.text() === '保存 Raw')!.trigger('click')
    await flushPromises()
    expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({
      apiPath: '/api/v2/integer/tasks/history/12/raw',
      query: { site_id: props.siteId, requested_launch_id: props.launchId, session_id: '13', receipt_sha256: 'a'.repeat(64) },
      suggestedName: 'netconsole-v2-task-12.raw', filters: [{ name: 'V2 Raw 文件', extensions: ['raw'] }],
    })
    expect(mocks.getV2CollectionTaskStatus).not.toHaveBeenCalled()
    expect(mocks.getV2CollectionHistory).not.toHaveBeenCalled()
    expect(mocks.getV2CollectionHistoryRawEvidence).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it('rejects a persisted AC row with a mismatched role and withholds actions for a malformed receipt', async () => {
  persistedTaskHistoryMock.mockResolvedValueOnce({ ...persistedAcPage, items: [{ ...persistedAcRow, role: 'PRIMARY' }] })
    .mockResolvedValueOnce({ ...persistedAcPage, items: [{ ...persistedAcRow, raw_receipt_sha256: 'invalid' }] })
  const wrapper = mount(Panel, { props: persistedAcProps })
  try {
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('所选管理地址不一致')
    expect(wrapper.find('tbody tr').exists()).toBe(false)
    await wrapper.get('button').trigger('click')
    await flushPromises()
    const row = wrapper.get('tbody tr')
    expect(row.get('button').attributes('disabled')).toBeDefined()
    expect(row.findAll('button')).toHaveLength(1)
    expect(mocks.getV2PersistedTaskRawEvidence).not.toHaveBeenCalled()
    expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it('discards an old persisted AC history page when the selected role changes', async () => {
  let resolveOldPage!: (page: unknown) => void
  persistedTaskHistoryMock.mockImplementationOnce(() => new Promise(resolve => { resolveOldPage = resolve }))
    .mockResolvedValueOnce({ ...persistedAcPage, items: [{ ...persistedAcRow, role: 'PRIMARY', task_id: '22', session_id: '23' }] })
  const wrapper = mount(Panel, { props: persistedAcProps })
  try {
    await wrapper.setProps({ addressRole: 'PRIMARY' })
    await wrapper.get('button').trigger('click')
    resolveOldPage({ ...persistedAcPage, items: [persistedAcRow] })
    await flushPromises()
    expect(persistedTaskHistoryMock.mock.calls[0]?.[1].signal.aborted).toBe(true)
    const headers = wrapper.findAll('thead th').map(cell => cell.text())
    const cells = wrapper.get('tbody tr').findAll('td')
    expect(cells).toHaveLength(headers.length)
    expect(cells[headers.indexOf('Task')]?.text()).toBe('22')
    expect(cells[headers.indexOf('采集时地址 ID / 角色')]?.text()).toBe(props.addressId + ' · 主用')
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
  } finally { wrapper.unmount() }
})

it('saves native AC FIT-AP resource Raw through exact task, session, and receipt binding', async () => {
  const resourceProps = { ...props, operation: 'AC_FIT_AP_RESOURCES' as const, addressRole: 'BACKUP' as const }
  const page = rawReplayPage('AC_FIT_AP_RESOURCES', props.addressId, 'BACKUP')
  mocks.getV2CollectionHistory.mockResolvedValue(page)
  mockOpticalTaskStatus({ operation: 'AC_FIT_AP_RESOURCES' })
  mocks.downloadBackendResource.mockResolvedValue({ status: 'saved' })
  const wrapper = mount(Panel, { props: { ...resourceProps, autoLoad: true } })
  try {
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === '保存 Raw')!.trigger('click')
    await flushPromises()
    expect(mocks.getV2CollectionTaskStatus).toHaveBeenCalledWith(
      { siteId: props.siteId, launchId: props.launchId }, '12', expect.any(AbortSignal),
    )
    expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({
      apiPath: '/api/v2/integer/tasks/history/12/raw',
      query: { site_id: props.siteId, requested_launch_id: props.launchId, session_id: '13', receipt_sha256: 'a'.repeat(64) },
      suggestedName: 'netconsole-v2-task-12.raw', filters: [{ name: 'V2 Raw 文件', extensions: ['raw'] }],
    })
    expect(wrapper.get('[role="status"]').text()).toBe('Raw 已保存。')
  } finally { wrapper.unmount() }
})

it('does not save native AC FIT-AP Raw after changing the selected address role during task verification', async () => {
  const resourceProps = { ...props, operation: 'AC_FIT_AP_RESOURCES' as const, addressRole: 'PRIMARY' as const }
  mocks.getV2CollectionHistory.mockResolvedValue(rawReplayPage('AC_FIT_AP_RESOURCES', props.addressId, 'PRIMARY'))
  let finishStatus!: (value: Record<string, unknown>) => void
  mocks.getV2CollectionTaskStatus.mockImplementationOnce(() => new Promise(resolve => { finishStatus = resolve }))
  const wrapper = mount(Panel, { props: { ...resourceProps, autoLoad: true } })
  try {
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === '保存 Raw')!.trigger('click')
    await flushPromises()
    await wrapper.setProps({ addressRole: 'BACKUP' })
    finishStatus({ site_id: props.siteId, launch_id: props.launchId, operation: 'AC_FIT_AP_RESOURCES', task_id: '12',
      session_id: '13', state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 1 })
    await flushPromises()
    expect(mocks.getV2CollectionTaskStatus.mock.calls[0]![2]).toMatchObject({ aborted: true })
    expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it('saves a cancelled native AC FIT-AP Raw receipt while keeping its Facts count empty', async () => {
  const resourceProps = { ...props, operation: 'AC_FIT_AP_RESOURCES' as const, addressRole: 'BACKUP' as const }
  const page = rawReplayPage('AC_FIT_AP_RESOURCES', props.addressId, 'BACKUP')
  const item = { ...page.items[0]!, outcome: 'CANCELLED', fact_count: null }
  mocks.getV2CollectionHistory.mockResolvedValue({ ...page, items: [item] })
  mockOpticalTaskStatus({ operation: 'AC_FIT_AP_RESOURCES', state: 'CANCELLED', outcome: 'CANCELLED', fact_count: null })
  mocks.downloadBackendResource.mockResolvedValue({ status: 'saved' })
  const wrapper = mount(Panel, { props: { ...resourceProps, autoLoad: true } })
  try {
    await flushPromises()
    expect(wrapper.findAll('tbody tr')[0]!.findAll('td')[4]!.text()).toBe('—')
    await wrapper.findAll('button').find(button => button.text() === '保存 Raw')!.trigger('click')
    await flushPromises()
    expect(mocks.getV2CollectionTaskStatus).toHaveBeenCalledWith(
      { siteId: props.siteId, launchId: props.launchId }, item.task_id, expect.any(AbortSignal),
    )
    expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({
      apiPath: '/api/v2/integer/tasks/history/' + item.task_id + '/raw',
      query: { site_id: props.siteId, requested_launch_id: props.launchId, session_id: item.session_id,
        receipt_sha256: item.raw_receipt_sha256 },
      suggestedName: 'netconsole-v2-task-' + item.task_id + '.raw',
      filters: [{ name: 'V2 Raw 文件', extensions: ['raw'] }],
    })
    expect(wrapper.get('[role="status"]').text()).toBe('Raw 已保存。')
  } finally { wrapper.unmount() }
})

it('rejects a cancelled native AC FIT-AP Raw receipt when the Tasks session binding differs', async () => {
  const resourceProps = { ...props, operation: 'AC_FIT_AP_RESOURCES' as const, addressRole: 'BACKUP' as const }
  const page = rawReplayPage('AC_FIT_AP_RESOURCES', props.addressId, 'BACKUP')
  const item = { ...page.items[0]!, outcome: 'CANCELLED', fact_count: null }
  mocks.getV2CollectionHistory.mockResolvedValue({ ...page, items: [item] })
  mockOpticalTaskStatus({ operation: 'AC_FIT_AP_RESOURCES', session_id: '14', state: 'CANCELLED', outcome: 'CANCELLED', fact_count: null })
  const wrapper = mount(Panel, { props: { ...resourceProps, autoLoad: true } })
  try {
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === '保存 Raw')!.trigger('click')
    await flushPromises()
    expect(mocks.downloadBackendResource).not.toHaveBeenCalled()
    expect(wrapper.get('[role="alert"]').text()).toContain('任务回读与该条 AC/FIT-AP 历史不一致')
  } finally { wrapper.unmount() }
})

it('clears the previous Raw preview and shows a current read failure without losing History rows', async () => {
  mocks.getV2CollectionHistory.mockResolvedValue(rawReplayPage())
  let rejectRead!: (reason: Error) => void
  mockOpticalTaskStatus()
  mocks.getV2CollectionHistoryRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('previous Raw'))
    .mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectRead = reject }))
  const wrapper = mount(Panel, { props: { ...props, autoLoad: true } })
  try {
    await flushPromises()
    const rows = wrapper.findAll('tbody tr')
    await rows[0]!.get('button').trigger('click'); await flushPromises()
    expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('previous Raw')
    await rows[1]!.get('button').trigger('click'); await flushPromises()
    expect(wrapper.find('[data-testid="collection-history-raw"]').exists()).toBe(false)
    rejectRead(new Error('原始证据暂不可读取')); await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('原始证据暂不可读取')
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)
    expect(wrapper.find('[data-testid="collection-history-raw"]').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it.each(['address', 'page'] as const)('cancels pending optical Raw on a %s change and keeps the new page empty', async transition => {
  const first = rawReplayPage()
  const nextAddress = transition === 'address' ? '24' : props.addressId
  mocks.getV2CollectionHistory.mockResolvedValueOnce({ ...first, next_cursor: { observed_at_ns: '102', task_id: '14' } })
    .mockResolvedValueOnce({ ...rawReplayPage('FIT_AP_OPTICAL', nextAddress), items: [] })
  let finishRaw!: (value: Uint8Array) => void
  mockOpticalTaskStatus()
  mocks.getV2CollectionHistoryRawEvidence.mockImplementationOnce(() => new Promise(resolve => { finishRaw = resolve }))
  const wrapper = mount(Panel, { props: { ...props, autoLoad: true } })
  try {
    await flushPromises()
    await wrapper.get('tbody tr button').trigger('click'); await flushPromises()
    if (transition === 'address') {
      await wrapper.setProps({ addressId: nextAddress })
      await wrapper.get('button').trigger('click')
    } else await wrapper.get('[data-testid="collection-history-next"]').trigger('click')
    await flushPromises()
    finishRaw(new TextEncoder().encode('Raw from the previous scope')); await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toBe('暂无已索引的历史任务。')
    expect(wrapper.find('[data-testid="collection-history-raw"]').exists()).toBe(false)
    expect(mocks.getV2CollectionHistoryRawEvidence.mock.calls[0]![3]).toMatchObject({ aborted: true })
  } finally { wrapper.unmount() }
})

it.each(['RAW_ONLY', 'FAILED'] as const)('replays verified %s optical Raw without reporting Facts', async outcome => {
  const page = rawReplayPage()
  const item = { ...page.items[0], task_id: '9007199254740996', session_id: '9007199254740997',
    role: 'BACKUP', outcome, fact_count: null, raw_locator: 'fit_ap_optical/session-9007199254740997/1.raw' }
  mocks.getV2CollectionHistory.mockResolvedValue({ ...page, items: [item] })
  mockOpticalTaskStatus({ session_id: item.session_id, state: outcome, outcome, fact_count: null })
  mocks.getV2CollectionHistoryRawEvidence.mockResolvedValue(new TextEncoder().encode('preserved output'))
  const wrapper = mount(Panel, { props: { ...props, addressRole: 'BACKUP', autoLoad: true } })
  try {
    await flushPromises()
    await wrapper.get('tbody tr button').trigger('click'); await flushPromises()
    expect(mocks.getV2CollectionHistoryRawEvidence).toHaveBeenCalledExactlyOnceWith(
      { siteId: props.siteId, launchId: props.launchId }, item.task_id, item.raw_receipt_sha256, expect.any(AbortSignal),
    )
    expect(wrapper.get('tbody tr').text()).toContain(outcome === 'RAW_ONLY' ? '仅原始数据' : '失败')
    expect(wrapper.get('tbody tr').findAll('td')[4]!.text()).toBe('—')
    expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('preserved output')
    expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain(item.session_id)
  } finally { wrapper.unmount() }
})

it('keeps non-replayable optical rows visible without reading another task', async () => {
  const page = rawReplayPage()
  const base = page.items[0]!
  const rows = [
    { ...base, task_id: '12', outcome: 'CANCELLED', fact_count: null, raw_receipt_sha256: null, raw_locator: null },
    { ...base, task_id: '13', outcome: 'DRAIN_UNCONFIRMED', fact_count: null },
    { ...base, task_id: '14', outcome: 'FAILED', fact_count: null, raw_receipt_sha256: null, raw_locator: null },
    { ...base, task_id: '15', raw_locator: 'fit_ap_optical/session-14/1.raw' },
  ].map((row, index) => ({ ...row, observed_at_ns: String(101 + index) }))
  mocks.getV2CollectionHistory.mockResolvedValue({ ...page, items: rows })
  const wrapper = mount(Panel, { props: { ...props, addressRole: 'PRIMARY', autoLoad: true } })
  try {
    await flushPromises()
    expect(wrapper.findAll('tbody tr')).toHaveLength(4)
    expect(wrapper.findAll('tbody tr button')).toHaveLength(0)
    expect(wrapper.text()).toContain('已取消')
    expect(wrapper.text()).toContain('排空未确认')
    expect(wrapper.text()).toContain('失败')
    expect(wrapper.text()).toContain('没有可核证的本机原始回显')
    expect(mocks.getV2CollectionHistory).toHaveBeenCalledWith(expect.objectContaining({ role: 'PRIMARY' }), expect.anything())
    expect(mocks.getV2CollectionTaskStatus).not.toHaveBeenCalled()
    expect(mocks.getV2CollectionHistoryRawEvidence).not.toHaveBeenCalled()
    expect(mocks.getV2CollectionHistoryRaw).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it.each([
  { session_id: '14' }, { task_id: '15' }, { launch_id: 'b'.repeat(32) },
  { site_id: '2' }, { fact_count: 2 }, { operation: 'SWITCH_LLDP' }, { state: 'FAILED', outcome: 'FAILED' },
])('rejects inconsistent optical Task readback %j before requesting Raw', async override => {
  mocks.getV2CollectionHistory.mockResolvedValue(rawReplayPage())
  mockOpticalTaskStatus(override)
  const wrapper = mount(Panel, { props: { ...props, autoLoad: true } })
  try {
    await flushPromises()
    await wrapper.get('tbody tr button').trigger('click'); await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('任务回读与该条光衰历史不一致')
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)
    expect(wrapper.find('[data-testid="collection-history-raw"]').exists()).toBe(false)
    expect(mocks.getV2CollectionHistoryRawEvidence).not.toHaveBeenCalled()
    expect(mocks.getV2CollectionHistoryRaw).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it('does not request optical Raw when Task readback finishes after a launch change', async () => {
  mocks.getV2CollectionHistory.mockResolvedValue(rawReplayPage())
  let finishTask!: (value: unknown) => void
  mocks.getV2CollectionTaskStatus.mockImplementation(() => new Promise(resolve => { finishTask = resolve }))
  const wrapper = mount(Panel, { props: { ...props, autoLoad: true } })
  try {
    await flushPromises()
    await wrapper.get('tbody tr button').trigger('click')
    await wrapper.setProps({ launchId: 'b'.repeat(32) })
    finishTask({ site_id: props.siteId, launch_id: props.launchId, operation: props.operation, task_id: '12', session_id: '13',
      state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 1 })
    await flushPromises()
    expect(mocks.getV2CollectionTaskStatus.mock.calls[0]![2]).toMatchObject({ aborted: true })
    expect(mocks.getV2CollectionHistoryRawEvidence).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="collection-history-raw"]').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it.each(['MR_MESH_LINK', 'AC_MESH_LINK'] as const)('renders %s formal evidence identities', async operation => {
  const meshProps = { ...props, operation }
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    site_id: meshProps.siteId, launch_id: meshProps.launchId, operation,
    device_id: meshProps.deviceId, address_id: meshProps.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX',
    items: [{ task_id: '12', session_id: '13', site_id: meshProps.siteId, operation,
      source_id: null, generation_id: null, device_id: meshProps.deviceId, address_id: meshProps.addressId,
      role: 'PRIMARY', observed_at_ns: '101', outcome: 'OBSERVED', fact_count: 2,
      raw_receipt_sha256: 'a'.repeat(64), raw_file_id: null, receipt_file_id: null, raw_locator: 'mesh/session-13/1.raw' }],
    next_cursor: null,
  })
  const wrapper = mount(Panel, { props: meshProps })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain(operation === 'MR_MESH_LINK' ? 'MR Mesh-Link' : 'AC Mesh-Link')
  const cells = wrapper.get('tbody tr').findAll('td')
  expect(cells[1]!.text()).toBe('12')
  expect(cells[2]!.text()).toBe('13')
  expect(cells[4]!.text()).toBe('2')
  expect(cells[5]!.text()).toBe('a'.repeat(64))
  expect(wrapper.find('[data-testid="collection-history-next"]').exists()).toBe(false)
  wrapper.unmount()
})

it('advances formal Mesh History with the exact timestamp and task cursor', async () => {
  const meshProps = { ...props, operation: 'MR_MESH_LINK' as const }
  const first = {
    site_id: meshProps.siteId, launch_id: meshProps.launchId, operation: meshProps.operation,
    device_id: meshProps.deviceId, address_id: meshProps.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX' as const,
    items: [{ task_id: '12', session_id: '13', site_id: meshProps.siteId, operation: meshProps.operation,
      source_id: null, generation_id: null, device_id: meshProps.deviceId, address_id: meshProps.addressId,
      role: 'PRIMARY' as const, observed_at_ns: '101', outcome: 'OBSERVED' as const, fact_count: 2,
      raw_receipt_sha256: 'a'.repeat(64), raw_file_id: null, receipt_file_id: null, raw_locator: 'mesh/session-13/1.raw' }],
    next_cursor: { observed_at_ns: '101', task_id: '12' },
  }
  const second = { ...first, items: [{ ...first.items[0], task_id: '14', session_id: '15', observed_at_ns: '202', raw_receipt_sha256: 'b'.repeat(64) }], next_cursor: null }
  mocks.getV2CollectionHistory.mockResolvedValueOnce(first).mockResolvedValueOnce(second)
  const wrapper = mount(Panel, { props: meshProps })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  await wrapper.get('[data-testid="collection-history-next"]').trigger('click')
  await flushPromises()
  expect(mocks.getV2CollectionHistory).toHaveBeenNthCalledWith(2, {
    siteId: meshProps.siteId, launchId: meshProps.launchId, operation: meshProps.operation,
    deviceId: meshProps.deviceId, addressId: meshProps.addressId,
  }, { afterObservedAtNs: '101', afterTaskId: '12', limit: 20 })
  const cells = wrapper.get('tbody tr').findAll('td')
  expect(cells[1]!.text()).toBe('14')
  expect(cells[2]!.text()).toBe('15')
  expect(cells[4]!.text()).toBe('2')
  expect(cells[5]!.text()).toBe('b'.repeat(64))
  expect(wrapper.find('[data-testid="collection-history-next"]').exists()).toBe(false)
  wrapper.unmount()
})

it('keeps the last formal History page and cursor when continuation fails', async () => {
  const meshProps = { ...props, operation: 'MR_MESH_LINK' as const }
  const first = {
    site_id: meshProps.siteId, launch_id: meshProps.launchId, operation: meshProps.operation,
    device_id: meshProps.deviceId, address_id: meshProps.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX' as const,
    items: [{ task_id: '12', session_id: '13', site_id: meshProps.siteId, operation: meshProps.operation,
      source_id: null, generation_id: null, device_id: meshProps.deviceId, address_id: meshProps.addressId,
      role: 'PRIMARY' as const, observed_at_ns: '101', outcome: 'OBSERVED' as const, fact_count: 2,
      raw_receipt_sha256: 'a'.repeat(64), raw_file_id: null, receipt_file_id: null, raw_locator: 'mesh/session-13/1.raw' }],
    next_cursor: { observed_at_ns: '101', task_id: '12' },
  }
  mocks.getV2CollectionHistory.mockResolvedValueOnce(first).mockRejectedValueOnce(new Error('continuation unavailable'))
  const wrapper = mount(Panel, { props: meshProps })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  await wrapper.get('[data-testid="collection-history-next"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('tbody tr').findAll('td')[1]!.text()).toBe('12')
  expect(wrapper.find('[data-testid="collection-history-next"]').exists()).toBe(true)
  expect(wrapper.get('[role="alert"]').text()).toContain('continuation unavailable')
  wrapper.unmount()
})

it('keeps the verified formal History page and Raw when a refresh fails', async () => {
  const meshProps = { ...props, operation: 'MR_MESH_LINK' as const }
  const page = {
    site_id: meshProps.siteId, launch_id: meshProps.launchId, operation: meshProps.operation,
    device_id: meshProps.deviceId, address_id: meshProps.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX' as const,
    items: [{ task_id: '12', session_id: '13', site_id: meshProps.siteId, operation: meshProps.operation,
      source_id: null, generation_id: null, device_id: meshProps.deviceId, address_id: meshProps.addressId,
      role: 'PRIMARY' as const, observed_at_ns: '101', outcome: 'OBSERVED' as const, fact_count: 1,
      raw_receipt_sha256: 'a'.repeat(64), raw_file_id: null, receipt_file_id: null, raw_locator: 'mesh/session-13/1.raw' }],
    next_cursor: { observed_at_ns: '101', task_id: '12' },
  }
  mocks.getV2CollectionHistory.mockResolvedValueOnce(page).mockRejectedValueOnce(new Error('refresh unavailable'))
  mocks.getV2CollectionHistoryRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('verified MR raw'))
  const wrapper = mount(Panel, { props: meshProps })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '回放 Raw')!.trigger('click')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '读取 Tasks / History')!.trigger('click')
  await flushPromises()

  expect(wrapper.get('tbody tr').findAll('td')[1]!.text()).toBe('12')
  expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('verified MR raw')
  expect(wrapper.get('[role="alert"]').text()).toContain('refresh unavailable')
  expect(wrapper.find('[data-testid="collection-history-next"]').exists()).toBe(true)
  wrapper.unmount()
})

it('reads only reconciled imported AC in the selected time range and clears evidence on device change', async () => {
  const meshProps={...props,operation:'AC_MESH_LINK' as const,addressRole:'BACKUP'}
  const item={task_id:'12',session_id:'13',site_id:props.siteId,operation:'AC_MESH_LINK',
    source_id:'2',generation_id:'3',device_id:props.deviceId,address_id:props.addressId,
    role:'BACKUP',observed_at_ns:String(BigInt(Date.parse('2026-12-22T00:00:30'))*1000000n),outcome:'OBSERVED',fact_count:1,
    raw_receipt_sha256:'a'.repeat(64),raw_locator:'machine-transfer/abcdef0123456789-9.raw'}
  mocks.getV2ImportedMrMeshHistory.mockResolvedValueOnce({site_id:props.siteId,launch_id:props.launchId,operation:'AC_MESH_LINK',role:'BACKUP',
    device_id:props.deviceId,address_id:props.addressId,evidence:'MACHINE_RETURN_RECONCILED',items:[item],next_cursor:null})
  mocks.getV2CollectionHistoryRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('real AC response'))
  const wrapper=mount(Panel,{props:meshProps})
  await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-22T00:00')
  await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-22T00:01')
  await wrapper.get('[data-testid="imported-ac-mesh-history"]').trigger('click');await flushPromises()
  expect(mocks.getV2ImportedMrMeshHistory).toHaveBeenCalledWith({siteId:props.siteId,launchId:props.launchId,deviceId:props.deviceId,addressId:props.addressId,operation:'AC_MESH_LINK',role:'BACKUP'},expect.objectContaining({beforeObservedAtNs:String(BigInt(Date.parse('2026-12-22T00:01'))*1000000n)}))
  expect(wrapper.text()).toContain('已核对回传原始命令回显及事实')
  expect(wrapper.findAll('button').some(button=>button.text()==='保存 Raw')).toBe(false)
  await wrapper.findAll('button').find(button=>button.text()==='回放 Raw')!.trigger('click');await flushPromises()
  expect(mocks.getV2CollectionHistoryRawEvidence).toHaveBeenCalledWith({siteId:props.siteId,launchId:props.launchId},'12',item.raw_receipt_sha256,expect.any(AbortSignal),
    {deviceId:props.deviceId,addressId:props.addressId,operation:'AC_MESH_LINK'})
  expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('real AC response')
  await wrapper.setProps({deviceId:'123'})
  expect(wrapper.find('[data-testid="collection-history-raw"]').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('real AC response')
  wrapper.unmount()
})

it('reads imported MR only for the selected PRIMARY role and rejects a mismatched response row',async()=>{
  const meshProps={...props,operation:'MR_MESH_LINK' as const,addressRole:'PRIMARY'}
  const item={task_id:'12',session_id:'13',site_id:props.siteId,operation:'MR_MESH_LINK',source_id:'2',generation_id:'3',
    device_id:props.deviceId,address_id:props.addressId,role:'BACKUP',observed_at_ns:String(BigInt(Date.parse('2026-12-22T00:00:30'))*1000000n),
    outcome:'OBSERVED',fact_count:1,raw_receipt_sha256:'a'.repeat(64),raw_locator:'machine-transfer/abcdef0123456789-9.raw'}
  mocks.getV2ImportedMrMeshHistory.mockResolvedValueOnce({site_id:props.siteId,launch_id:props.launchId,operation:'MR_MESH_LINK',role:'PRIMARY',
    device_id:props.deviceId,address_id:props.addressId,evidence:'MACHINE_RETURN_RECONCILED',items:[item],next_cursor:null})
  const wrapper=mount(Panel,{props:meshProps})
  await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-22T00:00')
  await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-22T00:01')
  await wrapper.get('[data-testid="imported-mr-mesh-history"]').trigger('click');await flushPromises()
  expect(mocks.getV2ImportedMrMeshHistory).toHaveBeenCalledWith({siteId:props.siteId,launchId:props.launchId,deviceId:props.deviceId,addressId:props.addressId,operation:'MR_MESH_LINK',role:'PRIMARY'},expect.anything())
  expect(wrapper.get('[role="alert"]').text()).toContain('范围或证据不一致')
  wrapper.unmount()
})

it('rejects an imported MR page whose echoed role differs from the selected address role',async()=>{
  const meshProps={...props,operation:'MR_MESH_LINK' as const,addressRole:'PRIMARY'}
  mocks.getV2ImportedMrMeshHistory.mockResolvedValueOnce({site_id:props.siteId,launch_id:props.launchId,operation:'MR_MESH_LINK',role:'BACKUP',
    device_id:props.deviceId,address_id:props.addressId,evidence:'MACHINE_RETURN_RECONCILED',items:[],next_cursor:null})
  const wrapper=mount(Panel,{props:meshProps})
  await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-22T00:00')
  await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-22T00:01')
  await wrapper.get('[data-testid="imported-mr-mesh-history"]').trigger('click');await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('范围或证据不一致')
  wrapper.unmount()
})

it.each(['MR_RADIO_STATISTICS', 'MR_CHANNEL_BUSY', 'MR_MESH_SWITCH_HISTORY'] as const)(
  'keeps local %s history accessible without a machine return action',
  operation => {
    const wrapper = mount(Panel, { props: { ...props, operation, addressRole: 'PRIMARY' } })
    expect(wrapper.find('[data-testid="imported-resource-history"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="native-mr-archive-history"]').isVisible()).toBe(true)
    expect(wrapper.get('[data-testid="native-mr-archive-export"]').isVisible()).toBe(true)
    wrapper.unmount()
  },
)

it.each(['AC_FIT_AP_RESOURCES', 'SWITCH_PORT_INVENTORY', 'SWITCH_LLDP', 'FIT_AP_OPTICAL'] as const)(
  'offers the existing machine resource return action for %s',
  operation => {
    const wrapper = mount(Panel, { props: { ...props, operation, addressRole: 'PRIMARY' } })
    expect(wrapper.get('[data-testid="imported-resource-history"]').isVisible()).toBe(true)
    wrapper.unmount()
  },
)

it('keeps imported Mesh History unavailable when the address role is absent',async()=>{
  const wrapper=mount(Panel,{props:{...props,operation:'MR_MESH_LINK'}})
  const button=wrapper.get('[data-testid="imported-mr-mesh-history"]')
  expect(button.attributes('disabled')).toBeDefined()
  await button.trigger('click')
  expect(mocks.getV2ImportedMrMeshHistory).not.toHaveBeenCalled()
  wrapper.unmount()
})

it.each(['retry', 'scope-change'] as const)('handles a returned MR History page failure with %s', async scenario => {
  const target = { ...props, operation: 'MR_MESH_LINK' as const, addressRole: 'BACKUP' as const }
  const from = Date.parse('2026-12-22T00:00')
  const at = (seconds: number) => String(BigInt(from + seconds * 1000) * 1000000n)
  const item = { task_id: '12', session_id: '13', site_id: target.siteId, operation: target.operation,
    source_id: '2', generation_id: '3', device_id: target.deviceId, address_id: target.addressId,
    role: target.addressRole, observed_at_ns: at(10), outcome: 'OBSERVED', fact_count: 1,
    raw_receipt_sha256: 'a'.repeat(64), raw_locator: 'machine-transfer/abcdef0123456789-9.raw' }
  const cursor = { observed_at_ns: item.observed_at_ns, task_id: item.task_id }
  const first = { site_id: target.siteId, launch_id: target.launchId, operation: target.operation,
    device_id: target.deviceId, address_id: target.addressId, role: target.addressRole,
    evidence: 'MACHINE_RETURN_RECONCILED', items: [item], next_cursor: cursor }
  const last = { ...first, items: [{ ...item, task_id: '14', observed_at_ns: at(20) }], next_cursor: null }
  let failRead!: (reason: Error) => void
  mocks.getV2ImportedMrMeshHistory.mockResolvedValueOnce(first)
    .mockImplementationOnce(() => new Promise((_resolve, reject) => { failRead = reject }))
    .mockResolvedValueOnce(last)
  const wrapper = mount(Panel, { props: target })
  try {
    await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-22T00:00')
    await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-22T00:01')
    await wrapper.get('[data-testid="imported-mr-mesh-history"]').trigger('click'); await flushPromises()
    const next = '[data-testid="collection-history-imported-next"]'
    await wrapper.get(next).trigger('click')
    if (scenario === 'scope-change') await wrapper.setProps({ addressId: '24' })
    failRead(new Error('回传历史暂不可读取')); await flushPromises()
    if (scenario === 'scope-change') {
      const signal = mocks.getV2ImportedMrMeshHistory.mock.calls[1]![1].signal
      expect(signal.aborted).toBe(true)
      expect(wrapper.find('tbody tr').exists()).toBe(false)
      expect(wrapper.find(next).exists()).toBe(false)
      expect(wrapper.find('[role="alert"]').exists()).toBe(false)
      return
    }
    expect(wrapper.get('[role="alert"]').text()).toContain('回传历史暂不可读取')
    expect(wrapper.get('tbody tr').findAll('td')[1]!.text()).toBe('12')
    await wrapper.get(next).trigger('click'); await flushPromises()
    expect(mocks.getV2ImportedMrMeshHistory).toHaveBeenNthCalledWith(2, expect.objectContaining({ role: 'BACKUP' }),
      expect.objectContaining({ afterObservedAtNs: cursor.observed_at_ns, afterTaskId: cursor.task_id }))
    expect(mocks.getV2ImportedMrMeshHistory).toHaveBeenNthCalledWith(3, expect.objectContaining({ role: 'BACKUP' }),
      expect.objectContaining({ afterObservedAtNs: cursor.observed_at_ns, afterTaskId: cursor.task_id }))
    expect(wrapper.get('tbody tr').findAll('td')[1]!.text()).toBe('14')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.find(next).exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it('shows exact resource returned source and Raw-derived optical evidence without treating it as immutable Facts',async()=>{
  const row={task_id:'12',session_id:'13',site_id:props.siteId,operation:'FIT_AP_OPTICAL',source_id:'2',generation_id:'1',
    device_id:props.deviceId,address_id:props.addressId,role:'BACKUP',observed_at_ns:String(BigInt(Date.parse('2026-12-22T00:00'))*1000000n),capture_at_ns:'1797897600000000000',
    outcome:'OBSERVED',fact_count:1,raw_receipt_sha256:'a'.repeat(64),raw_locator:'machine-transfer/abcdef0123456789-9.raw',
    source_name:'现场电脑',resource_evidence:'ORIGINAL_RECEIPT_REPARSED_AND_TASK_INDEX',observations:[{interface:'GE1',rx_dbm:-8.2,tx_dbm:-6.1}]}
  const page={site_id:props.siteId,launch_id:props.launchId,operation:'FIT_AP_OPTICAL',device_id:props.deviceId,address_id:props.addressId,
    evidence:'MACHINE_RESOURCE_RETURN_RECONCILED',items:[row],sources:[{source_id:'2',name:'现场电脑'}],next_cursor:null}
  mocks.getV2ImportedResourceHistory.mockResolvedValue(page)
  const wrapper=mount(Panel,{props})
  await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-22T00:00')
  await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-22T00:01')
  await wrapper.get('[data-testid="imported-resource-history"]').trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('现场电脑')
  expect(wrapper.text()).toContain('原始回显重新解析（非历史事实表）')
  expect(wrapper.text()).toContain('接收光功率(dBm)')
  expect(wrapper.text()).toContain('-8.2')
  await wrapper.get('select').setValue('2');await flushPromises()
  expect(mocks.getV2ImportedResourceHistory).toHaveBeenLastCalledWith(expect.objectContaining({operation:'FIT_AP_OPTICAL'}),expect.objectContaining({sourceId:'2'}))
  mocks.getV2CollectionHistoryRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('verified optical peer raw'))
  await wrapper.findAll('button').find(button=>button.text()==='回放 Raw')!.trigger('click');await flushPromises()
  expect(mocks.getV2CollectionHistoryRawEvidence).toHaveBeenCalledWith({siteId:props.siteId,launchId:props.launchId},'12',row.raw_receipt_sha256,expect.any(AbortSignal),
    {deviceId:props.deviceId,addressId:props.addressId,operation:'FIT_AP_OPTICAL'})
  expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('verified optical peer raw')
  await wrapper.setProps({launchId:'b'.repeat(32)})
  expect(wrapper.text()).not.toContain('现场电脑')
  wrapper.unmount()
})

it('refuses an imported optical history row outside the selected receive-time window',async()=>{
  const row={task_id:'12',session_id:'13',site_id:props.siteId,operation:'FIT_AP_OPTICAL',source_id:'2',generation_id:'1',
    device_id:props.deviceId,address_id:props.addressId,role:'BACKUP',observed_at_ns:String(BigInt(Date.parse('2026-12-22T00:01'))*1000000n),capture_at_ns:'1797897600000000000',
    outcome:'OBSERVED',fact_count:1,raw_receipt_sha256:'a'.repeat(64),raw_locator:'machine-transfer/abcdef0123456789-9.raw',
    source_name:'现场电脑',resource_evidence:'ORIGINAL_RECEIPT_REPARSED_AND_TASK_INDEX',observations:[{interface:'GE1',rx_dbm:-8.2,tx_dbm:-6.1}]}
  mocks.getV2ImportedResourceHistory.mockResolvedValue({site_id:props.siteId,launch_id:props.launchId,operation:'FIT_AP_OPTICAL',
    device_id:props.deviceId,address_id:props.addressId,evidence:'MACHINE_RESOURCE_RETURN_RECONCILED',items:[row],
    sources:[{source_id:'2',name:'现场电脑'}],next_cursor:null})
  const wrapper=mount(Panel,{props})
  await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-22T00:00')
  await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-22T00:01')
  await wrapper.get('[data-testid="imported-resource-history"]').trigger('click');await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('超出所选时间窗')
  expect(wrapper.text()).not.toContain('接收光功率(dBm)')
  wrapper.unmount()
})

it('refuses an imported continuation cursor before the selected receive-time window',async()=>{
  const lower=BigInt(Date.parse('2026-12-22T00:00'))*1000000n
  mocks.getV2ImportedResourceHistory.mockResolvedValue({site_id:props.siteId,launch_id:props.launchId,operation:'FIT_AP_OPTICAL',
    device_id:props.deviceId,address_id:props.addressId,evidence:'MACHINE_RESOURCE_RETURN_RECONCILED',items:[],sources:[],
    next_cursor:{observed_at_ns:String(lower-1n),task_id:'12'}})
  const wrapper=mount(Panel,{props})
  await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-22T00:00')
  await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-22T00:01')
  await wrapper.get('[data-testid="imported-resource-history"]').trigger('click');await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('分页游标不一致')
  expect(wrapper.find('[data-testid="collection-history-imported-next"]').exists()).toBe(false)
  wrapper.unmount()
})

it('opens actual AC structured observation history in existing panel only for an exact selected address role',async()=>{
 const wrapper=shallowMount(Panel,{props:{...props,operation:'AC_MESH_LINK',addressRole:'BACKUP'}})
 await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-22T00:00')
 await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-22T00:01')
 await wrapper.get('[data-testid="ac-complete-local-history"]').trigger('click');await flushPromises()
 expect(wrapper.getComponent(GroundNativeMrHistory).props()).toMatchObject({ac:true,peer:false,target:{siteId:props.siteId,launchId:props.launchId,
   deviceId:props.deviceId,addressId:props.addressId,role:'BACKUP',from:new Date('2026-12-22T00:00').toISOString(),before:new Date('2026-12-22T00:01').toISOString()}})
 await wrapper.get('[data-testid="ac-complete-peer-history"]').trigger('click');await flushPromises()
 expect(wrapper.getComponent(GroundNativeMrHistory).props('peer')).toBe(true)
 await wrapper.setProps({addressId:'123'})
 expect(wrapper.findComponent(GroundNativeMrHistory).exists()).toBe(false)
 wrapper.unmount()
})

it('opens actual MR structured Facts history from the batch target panel with MR semantics', async () => {
 const mrProps={...props,operation:'MR_MESH_LINK' as const,addressRole:'PRIMARY'}
 const wrapper=shallowMount(Panel,{props:mrProps})
 await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-22T00:00')
 await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-22T00:01')
 await wrapper.get('[data-testid="mr-complete-local-history"]').trigger('click');await flushPromises()
 expect(wrapper.getComponent(GroundNativeMrHistory).props()).toMatchObject({ac:false,peer:false,target:{siteId:mrProps.siteId,launchId:mrProps.launchId,
   deviceId:mrProps.deviceId,addressId:mrProps.addressId,role:'PRIMARY',from:new Date('2026-12-22T00:00').toISOString(),before:new Date('2026-12-22T00:01').toISOString()}})
 await wrapper.get('[data-testid="mr-complete-peer-history"]').trigger('click');await flushPromises()
 expect(wrapper.getComponent(GroundNativeMrHistory).props()).toMatchObject({ac:false,peer:true})
 wrapper.unmount()
})

it('shows scoped native historical optical values and exact continuation without a mounted owner',async()=>{
  const begin='2026-12-23T12:00',end='2026-12-23T13:00'
  const lower=BigInt(Date.parse(begin))*1000000n,upper=BigInt(Date.parse(end))*1000000n
  const firstTime=String(lower+1n),nextTime=String(lower+2n)
  const capturedAcId='9007199254740997'
  const row={task_id:'12',session_id:'21',source_id:'2',generation_id:'3',captured_at_ns:firstTime,completed_at_ns:firstTime,
    role:'BACKUP',address:'192.0.2.21',raw_receipt_sha256:'a'.repeat(64),
    observations:[{interface:'GE1/0/2',rx_dbm:-7.55,tx_dbm:0},
      {interface:'ge1/0/3',rx_dbm:null,tx_dbm:null,module_status:'failed',optical_status:'alarm'}]}
  const mark={observed_at_ns:firstTime,task_id:'12'}
  opticalMocks.getLocalOpticalHistory.mockResolvedValueOnce({items:[{...row,ac_id:capturedAcId,
    observation_location:{status:'LOCATED',segment_id:'9007199254740998',from_station_id:'31',to_station_id:'32'},
  }],scanned_count:8,next_cursor:mark})
    .mockRejectedValueOnce(new Error('temporary optical read error'))
    .mockResolvedValueOnce({items:[{...row,task_id:'13',captured_at_ns:nextTime,completed_at_ns:nextTime,
      observations:[{interface:'GE1/0/2',rx_dbm:-11.11,tx_dbm:null}]}],scanned_count:1,next_cursor:null})
  const wrapper=mount(Panel,{props})
  await wrapper.get('input[aria-label="回传历史开始"]').setValue(begin)
  await wrapper.get('input[aria-label="回传历史结束"]').setValue(end)
  await wrapper.get('[data-testid="local-optical-history"]').trigger('click')
  await flushPromises()
  expect(opticalMocks.getLocalOpticalHistory).toHaveBeenLastCalledWith({siteId:props.siteId,launchId:props.launchId,
    fitApId:props.deviceId,addressId:props.addressId},{fromNs:String(lower),beforeNs:String(upper),cursor:undefined},expect.any(AbortSignal))
  const panel=wrapper.get('[aria-label="本机光衰历史"]')
  expect(panel.text()).toContain('-7.55')
  expect(panel.findAll('tbody tr')[1]?.findAll('td').slice(3, 7).map(cell => cell.text()))
    .toEqual(['ge1/0/3', '未报告', '未报告', 'failed / alarm'])
  expect(panel.text()).toContain('192.0.2.21 · 备用')
  expect(panel.get('tbody tr td:nth-child(2)').text()).toBe(capturedAcId)
  expect(panel.text()).toContain('区间 9007199254740998 · 站点 31 → 32')
  expect(panel.findAll('td[rowspan="2"]')).toHaveLength(1)
  expect(panel.text()).not.toContain('-11.11')
  opticalMocks.getLocalOpticalHistoryRaw.mockResolvedValueOnce(new TextEncoder().encode('verified local optical raw'))
  await wrapper.get('[data-testid="local-optical-raw-12"]').trigger('click')
  await flushPromises()
  expect(opticalMocks.getLocalOpticalHistoryRaw).toHaveBeenCalledWith({
    siteId: props.siteId, launchId: props.launchId, fitApId: props.deviceId, addressId: props.addressId,
  }, { task_id: '12', session_id: '21', ac_id: capturedAcId, raw_receipt_sha256: 'a'.repeat(64) }, expect.any(AbortSignal))
  expect(mocks.getV2CollectionHistoryRawEvidence).not.toHaveBeenCalled()
  expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('verified local optical raw')
  await wrapper.get('[data-testid="local-optical-next"]').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('temporary optical read error')
  expect(wrapper.get('[aria-label="本机光衰历史"]').text()).toContain('-7.55')
  await wrapper.get('[data-testid="local-optical-next"]').trigger('click')
  await flushPromises()
  expect(opticalMocks.getLocalOpticalHistory.mock.lastCall?.[1]).toMatchObject({cursor:mark})
  expect(wrapper.get('[aria-label="本机光衰历史"]').text()).toContain('-11.11')
  expect(wrapper.get('[aria-label="本机光衰历史"] td[rowspan="1"]').text()).toBe('未知')
  expect(wrapper.get('[aria-label="本机光衰历史"] tbody tr td:nth-child(2)').text()).toBe('未报告')
  expect(wrapper.find('[data-testid="local-optical-raw-13"]').exists()).toBe(false)
  expect(mocks.getV2ImportedResourceHistory).not.toHaveBeenCalled()
  await wrapper.setProps({addressId:'9007199254740996'})
  expect(wrapper.find('[aria-label="本机光衰历史"]').exists()).toBe(false)
  wrapper.unmount()
})

it('validates local optical power, status evidence, and scope',async()=>{
  const {assertLocalOpticalHistoryPage,localOpticalHistoryPath,localOpticalHistoryRawPath}=await import('../../api/v2FitApOpticalScope')
  const scope={siteId:props.siteId,launchId:props.launchId,fitApId:props.deviceId,addressId:props.addressId}
  const range={fromNs:'1000',beforeNs:'2000'}
  const row={task_id:'12',source_id:'2',generation_id:'3',captured_at_ns:'1001',completed_at_ns:'1002',
    role:'BACKUP' as const,address:'192.0.2.21',raw_receipt_sha256:'a'.repeat(64),
    observations:[{interface:'GE1/0/2',rx_dbm:0,tx_dbm:null}]}
  const page={site_id:props.siteId,launch_id:props.launchId,fit_ap_id:props.deviceId,address_id:props.addressId,
    from_ns:'1000',before_ns:'2000',evidence:'LOCAL_RAW_RECEIPT_REPARSED_AND_TASK_INDEX' as const,
    items:[row],scanned_count:1,next_cursor:null}
  expect(localOpticalHistoryPath(scope,range)).toContain('/local-history?')
  const rawRef = { task_id: '12', session_id: '21', ac_id: '9007199254740997', raw_receipt_sha256: 'a'.repeat(64) }
  const [rawPath, rawQuery] = localOpticalHistoryRawPath(scope, rawRef).split('?')
  expect(rawPath).toBe('/api/v2/integer/catalog/fit-ap-optical/local-history/12/raw')
  expect(Object.fromEntries(new URLSearchParams(rawQuery))).toEqual({
    site_id: props.siteId, requested_launch_id: props.launchId, fit_ap_id: props.deviceId, address_id: props.addressId,
    session_id: '21', ac_id: '9007199254740997', receipt_sha256: rawRef.raw_receipt_sha256,
  })
  expect(() => localOpticalHistoryRawPath(scope, { ...rawRef, session_id: '0' })).toThrow()
  expect(()=>assertLocalOpticalHistoryPage(scope,range,page)).not.toThrow()
  const location = {status:'LOCATED' as const,segment_id:'9007199254740998',from_station_id:'31',to_station_id:'32'}
  expect(()=>assertLocalOpticalHistoryPage(scope,range,{...page,items:[{...row,observation_location:location}]})).not.toThrow()
  expect(()=>assertLocalOpticalHistoryPage(scope,range,{...page,items:[{...row,
    observation_location:{status:'AMBIGUOUS'},
  }]})).not.toThrow()
  expect(()=>assertLocalOpticalHistoryPage(scope,range,{...page,items:[{...row,
    observation_location:{...location,segment_id:'0'},
  }]})).toThrow()
  expect(()=>assertLocalOpticalHistoryPage(scope,range,{...page,items:[{...row,
    observation_location:{...location,to_station_id:'31'},
  }]})).toThrow()
  expect(()=>assertLocalOpticalHistoryPage(scope,range,{...page,items:[{...row,ac_id:'9007199254740997'}]})).not.toThrow()
  expect(()=>assertLocalOpticalHistoryPage(scope,range,{...page,items:[{...row,ac_id:'0'}]})).toThrow()
  expect(()=>assertLocalOpticalHistoryPage(scope,range,{...page,address_id:'999'})).toThrow()
  expect(()=>assertLocalOpticalHistoryPage(scope,range,{...page,items:[{...row,observations:[{interface:'GE1/0/2',rx_dbm:null,tx_dbm:null}]}]})).toThrow()
  const withoutPower = {interface:'ge1/0/3',rx_dbm:null,tx_dbm:null,module_status:'failed',optical_status:'unknown'}
  const mixedPage = {...page,items:[{...row,observations:[...row.observations, withoutPower]}]}
  expect(()=>assertLocalOpticalHistoryPage(scope,range,mixedPage)).not.toThrow()
  expect(()=>assertLocalOpticalHistoryPage(scope,range,{...page,items:[{...row,observations:[
    {...withoutPower,module_status:'unknown',optical_status:'unknown'},
  ]}]})).toThrow()
  expect(()=>assertLocalOpticalHistoryPage(scope,range,{...page,items:[{...row,observations:[
    {...withoutPower,optical_status:'x'.repeat(81)},
  ]}]})).toThrow()
  expect(()=>assertLocalOpticalHistoryPage(scope,range,{...page,items:[{...row,observations:[
    {...withoutPower,rx_dbm:Infinity},
  ]}]})).toThrow()
  expect(()=>assertLocalOpticalHistoryPage(scope,range,{...page,items:[{...row,completed_at_ns:'2000'}]})).toThrow()
})

it('includes current minute in default exclusive historical window',async()=>{
  const now=new Date('2026-12-23T12:42:11.123')
  vi.setSystemTime(now)
  opticalMocks.getLocalOpticalHistory.mockResolvedValueOnce({items:[],scanned_count:0,next_cursor:null})
  const wrapper=mount(Panel,{props})
  try{
    await wrapper.get('[data-testid="local-optical-history"]').trigger('click')
    await flushPromises()
    const range=opticalMocks.getLocalOpticalHistory.mock.lastCall?.[1]
    expect(range.beforeNs).toBe(String(BigInt(new Date('2026-12-23T12:43:00').getTime())*1000000n))
    expect(BigInt(range.beforeNs)-BigInt(range.fromNs)).toBe(23n*3600000n*1000000n)
  }finally{wrapper.unmount();vi.useRealTimers()}
})

it('renders GB18030 H3C Raw evidence as Chinese text', async () => {
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    site_id: props.siteId, launch_id: props.launchId, operation: props.operation,
    device_id: props.deviceId, address_id: props.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX',
    items: [{
      task_id: '12', session_id: '13', site_id: props.siteId, operation: props.operation,
      source_id: null, generation_id: null, device_id: props.deviceId, address_id: props.addressId,
      role: 'PRIMARY', observed_at_ns: '101', outcome: 'OBSERVED', fact_count: 1,
      raw_receipt_sha256: 'a'.repeat(64), raw_file_id: null, receipt_file_id: null, raw_locator: 'fit_ap_optical/session-13/1.raw',
    }],
    next_cursor: null,
  })
  mockOpticalTaskStatus()
  mocks.getV2CollectionHistoryRawEvidence.mockResolvedValueOnce(new Uint8Array([0xd6, 0xd0, 0xce, 0xc4]))
  const wrapper = mount(Panel, { props })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '回放 Raw')!.trigger('click')
  await flushPromises()
  expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('中文')
  expect(wrapper.get('[data-testid="collection-history-raw"]').text()).not.toContain('�')
  wrapper.unmount()
})
