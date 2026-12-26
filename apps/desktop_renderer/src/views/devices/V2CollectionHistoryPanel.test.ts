// @vitest-environment happy-dom

import { flushPromises, mount, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ getV2CollectionHistory: vi.fn(), getV2CollectionHistoryRaw: vi.fn(), getV2CollectionHistoryRawEvidence:vi.fn(), getV2ImportedMrMeshHistory:vi.fn(),getV2ImportedResourceHistory:vi.fn() }))
vi.mock('../../api/v2CollectionHistory', () => mocks)
vi.mock('../../platform/runtime', () => ({downloadBackendResource:mocks.getV2CollectionHistoryRaw}))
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
  expect(mocks.getV2CollectionHistoryRawEvidence).toHaveBeenCalledWith(
    { siteId: props.siteId, launchId: props.launchId }, '12', 'a'.repeat(64), undefined, undefined,
  )
  expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('optical raw')
  mocks.getV2CollectionHistoryRaw.mockResolvedValueOnce({status:'saved'})
  await wrapper.findAll('button').find(button => button.text() === '保存 Raw')!.trigger('click')
  await flushPromises()
  expect(mocks.getV2CollectionHistoryRaw).toHaveBeenLastCalledWith({
    apiPath:'/api/v2/integer/collection-history/12/raw',
    query:{site_id:props.siteId,requested_launch_id:props.launchId},
    suggestedName:'netconsole-v2-task-12.raw',filters:[{name:'V2 Raw 文件',extensions:['raw']}],
  })
  expect(wrapper.get('[role="status"]').text()).toBe('Raw 已保存。')
  wrapper.unmount()
})

it('renders GB18030 H3C Raw evidence as Chinese text', async () => {
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    site_id: props.siteId, launch_id: props.launchId, operation: props.operation,
    device_id: props.deviceId, address_id: props.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX',
    items: [{
      task_id: '12', session_id: '13', site_id: props.siteId, operation: props.operation,
      source_id: null, generation_id: null, device_id: props.deviceId, address_id: props.addressId,
      role: 'PRIMARY', observed_at_ns: '101', outcome: 'OBSERVED', fact_count: 1,
      raw_receipt_sha256: 'a'.repeat(64), raw_file_id: null, receipt_file_id: null, raw_locator: 'optical/session-13/1.raw',
    }],
    next_cursor: null,
  })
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

it('disables formal Raw replay when History has no committed receipt digest', async () => {
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    site_id: props.siteId, launch_id: props.launchId, operation: props.operation,
    device_id: props.deviceId, address_id: props.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX',
    items: [{
      task_id: '14', session_id: '15', site_id: props.siteId, operation: props.operation,
      source_id: '2', generation_id: '3', device_id: props.deviceId, address_id: props.addressId,
      role: 'PRIMARY', observed_at_ns: '102', outcome: 'FAILED', fact_count: null,
      raw_receipt_sha256: null, raw_file_id: null, receipt_file_id: null, raw_locator: null,
    }],
  })
  const wrapper = mount(Panel, { props })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.findAll('button').find(button => button.text() === '回放 Raw')?.attributes('disabled')).toBeDefined()
  expect(mocks.getV2CollectionHistoryRawEvidence).not.toHaveBeenCalled()
  expect(wrapper.findAll('button').find(button => button.text() === '保存 Raw')?.attributes('disabled')).toBeDefined()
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
  const meshProps={...props,operation:'AC_MESH_LINK' as const}
  const item={task_id:'12',session_id:'13',site_id:props.siteId,operation:'AC_MESH_LINK',
    source_id:'2',generation_id:'3',device_id:props.deviceId,address_id:props.addressId,
    role:'BACKUP',observed_at_ns:String(BigInt(Date.parse('2026-12-22T00:00:30'))*1000000n),outcome:'OBSERVED',fact_count:1,
    raw_receipt_sha256:'a'.repeat(64),raw_locator:'machine-transfer/abcdef0123456789-9.raw'}
  mocks.getV2ImportedMrMeshHistory.mockResolvedValueOnce({site_id:props.siteId,launch_id:props.launchId,operation:'AC_MESH_LINK',
    device_id:props.deviceId,address_id:props.addressId,evidence:'MACHINE_RETURN_RECONCILED',items:[item],next_cursor:null})
  mocks.getV2CollectionHistoryRawEvidence.mockResolvedValueOnce(new TextEncoder().encode('real AC response'))
  const wrapper=mount(Panel,{props:meshProps})
  await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-22T00:00')
  await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-22T00:01')
  await wrapper.get('[data-testid="imported-ac-mesh-history"]').trigger('click');await flushPromises()
  expect(mocks.getV2ImportedMrMeshHistory).toHaveBeenCalledWith({...meshProps},expect.objectContaining({beforeObservedAtNs:String(BigInt(Date.parse('2026-12-22T00:01'))*1000000n)}))
  expect(wrapper.text()).toContain('已核对回传原始命令回显及事实')
  expect(wrapper.findAll('button').some(button=>button.text()==='保存 Raw')).toBe(false)
  await wrapper.findAll('button').find(button=>button.text()==='回放 Raw')!.trigger('click');await flushPromises()
  expect(mocks.getV2CollectionHistoryRawEvidence).toHaveBeenCalledWith({siteId:props.siteId,launchId:props.launchId},'12',item.raw_receipt_sha256,undefined,
    {deviceId:props.deviceId,addressId:props.addressId,operation:'AC_MESH_LINK'})
  expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('real AC response')
  await wrapper.setProps({deviceId:'123'})
  expect(wrapper.find('[data-testid="collection-history-raw"]').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('real AC response')
  wrapper.unmount()
})

it('binds returned MR history to the selected management role before displaying evidence', async () => {
  const meshProps={...props,operation:'MR_MESH_LINK' as const,addressRole:'BACKUP'}
  const item={task_id:'12',session_id:'13',site_id:props.siteId,operation:'MR_MESH_LINK',
    source_id:'2',generation_id:'3',device_id:props.deviceId,address_id:props.addressId,
    role:'PRIMARY',observed_at_ns:String(BigInt(Date.parse('2026-12-22T00:00:30'))*1000000n),outcome:'OBSERVED',fact_count:1,
    raw_receipt_sha256:'a'.repeat(64),raw_locator:'machine-transfer/abcdef0123456789-9.raw'}
  const page={site_id:props.siteId,launch_id:props.launchId,operation:'MR_MESH_LINK',role:'BACKUP',
    device_id:props.deviceId,address_id:props.addressId,evidence:'MACHINE_RETURN_RECONCILED',items:[item],next_cursor:null}
  mocks.getV2ImportedMrMeshHistory.mockResolvedValueOnce(page).mockResolvedValueOnce({...page,items:[{...item,role:'BACKUP'}]})
  const wrapper=mount(Panel,{props:meshProps})
  await wrapper.get('input[aria-label="回传历史开始"]').setValue('2026-12-22T00:00')
  await wrapper.get('input[aria-label="回传历史结束"]').setValue('2026-12-22T00:01')
  const read=()=>wrapper.get('[data-testid="imported-mr-mesh-history"]').trigger('click')
  await read(); await flushPromises()
  expect(mocks.getV2ImportedMrMeshHistory).toHaveBeenLastCalledWith(expect.objectContaining({role:'BACKUP'}),expect.any(Object))
  expect(wrapper.text()).toContain('回传记录范围或证据不一致。')
  expect(wrapper.text()).not.toContain('回放 Raw')
  await read(); await flushPromises()
  expect(wrapper.text()).toContain('回放 Raw')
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
  expect(mocks.getV2CollectionHistoryRawEvidence).toHaveBeenCalledWith({siteId:props.siteId,launchId:props.launchId},'12',row.raw_receipt_sha256,undefined,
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
