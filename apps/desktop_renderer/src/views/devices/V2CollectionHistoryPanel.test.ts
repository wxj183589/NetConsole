// @vitest-environment happy-dom

import { flushPromises, mount, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ getV2CollectionHistory: vi.fn(), getV2CollectionHistoryRaw: vi.fn(), getV2CollectionHistoryRawEvidence:vi.fn(), getV2CollectionTaskStatus: vi.fn(), getV2ImportedMrMeshHistory:vi.fn(),getV2ImportedResourceHistory:vi.fn() }))
vi.mock('../../api/v2CollectionHistory', () => mocks)
import Panel from './V2CollectionHistoryPanel.vue'
import GroundNativeMrHistory from '../../components/ground-unattended/GroundNativeMrHistory.vue'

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
  mockOpticalTaskStatus()
  mocks.getV2CollectionHistoryRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('optical raw'))
  const wrapper = mount(Panel, { props })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(mocks.getV2CollectionHistory).toHaveBeenCalledWith({
    siteId: props.siteId, launchId: props.launchId, operation: props.operation,
    deviceId: props.deviceId, addressId: props.addressId,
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

function rawReplayPage(operation: 'FIT_AP_OPTICAL' | 'AC_FIT_AP_RESOURCES' = 'FIT_AP_OPTICAL', addressId = props.addressId) {
  const binding = { site_id: props.siteId, operation, device_id: props.deviceId, address_id: addressId }
  return { ...binding, launch_id: props.launchId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', next_cursor: null,
    items: ['12', '14'].map((taskId, index) => ({ ...binding, task_id: taskId, session_id: '13',
      observed_at_ns: String(101 + index), role: 'PRIMARY', outcome: 'OBSERVED', fact_count: 1,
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
  const optical = operation === 'FIT_AP_OPTICAL'
  const readRaw = optical ? mocks.getV2CollectionHistoryRawEvidence : mocks.getV2CollectionHistoryRaw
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
    expect(readRaw.mock.calls[0]![optical ? 3 : 2]).toMatchObject({ aborted: true })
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
    expect(wrapper.get('tbody tr').text()).toContain(outcome)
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
    { ...base, task_id: '16', role: 'BACKUP' },
  ].map((row, index) => ({ ...row, observed_at_ns: String(101 + index) }))
  mocks.getV2CollectionHistory.mockResolvedValue({ ...page, items: rows })
  const wrapper = mount(Panel, { props: { ...props, addressRole: 'PRIMARY', autoLoad: true } })
  try {
    await flushPromises()
    expect(wrapper.findAll('tbody tr')).toHaveLength(5)
    expect(wrapper.findAll('tbody tr button')).toHaveLength(0)
    expect(wrapper.text()).toContain('CANCELLED')
    expect(wrapper.text()).toContain('DRAIN_UNCONFIRMED')
    expect(wrapper.text()).toContain('FAILED')
    expect(wrapper.text()).toContain('没有可核证的本机原始回显')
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

it('keeps imported Mesh History unavailable when the address role is absent',async()=>{
  const wrapper=mount(Panel,{props:{...props,operation:'MR_MESH_LINK'}})
  const button=wrapper.get('[data-testid="imported-mr-mesh-history"]')
  expect(button.attributes('disabled')).toBeDefined()
  await button.trigger('click')
  expect(mocks.getV2ImportedMrMeshHistory).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('shows exact resource returned source and Raw-derived optical evidence without treating it as immutable Facts',async()=>{
  const row={task_id:'12',session_id:'13',site_id:props.siteId,operation:'FIT_AP_OPTICAL',source_id:'2',generation_id:'1',
    device_id:props.deviceId,address_id:props.addressId,role:'BACKUP',observed_at_ns:'1797897600000000000',capture_at_ns:'1797897600000000000',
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
