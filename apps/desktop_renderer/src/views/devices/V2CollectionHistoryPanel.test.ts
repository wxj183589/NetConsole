// @vitest-environment happy-dom

import { flushPromises, mount, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ getV2CollectionHistory: vi.fn(), getV2CollectionHistoryRaw: vi.fn(), getV2CollectionHistoryRawEvidence:vi.fn(), getV2ImportedMrMeshHistory:vi.fn(),getV2ImportedResourceHistory:vi.fn() }))
vi.mock('../../api/v2CollectionHistory', () => mocks)
const exactSwitchHistoryMock=vi.hoisted(()=>vi.fn())
vi.mock('../../api/v2PersistentTaskHistory',()=>({readExactSwitchHistory:exactSwitchHistoryMock}))
const opticalMocks=vi.hoisted(()=>({getLocalOpticalHistory:vi.fn()}))
vi.mock('../../api/v2FitApOptical',()=>opticalMocks)
import Panel from './V2CollectionHistoryPanel.vue'
import GroundNativeMrHistory from '../../components/ground-unattended/GroundNativeMrHistory.vue'

const props = {
  siteId: '9007199254740993', launchId: 'a'.repeat(32), operation: 'FIT_AP_OPTICAL' as const,
  deviceId: '9007199254740994', addressId: '9007199254740995',
}

afterEach(() => {Object.values(mocks).forEach(mock => mock.mockReset());exactSwitchHistoryMock.mockReset();opticalMocks.getLocalOpticalHistory.mockReset()})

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

it('rejects a LLDP History page whose scope or evidence identity differs', async () => {
  const switchProps = { ...props, operation: 'SWITCH_LLDP' as const }
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    site_id: props.siteId, launch_id: props.launchId, operation: 'SWITCH_PORT_INVENTORY',
    device_id: props.deviceId, address_id: props.addressId, evidence: 'WRONG_EVIDENCE', items: [],
  })
  const wrapper = mount(Panel, { props: switchProps })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('统一采集历史证据范围不一致')
  expect(wrapper.find('tbody').exists()).toBe(false)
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

it.each([
  ['SWITCH_PORT_INCOMPLETE_PAGING', '命令回显分页未完成'],
  ['SWITCH_PORT_MISSING_COMMAND_EVIDENCE', '命令回显为空或缺失'],
  ['SWITCH_PORT_COMMAND_FAILED', '设备报告命令执行失败'],
  [null, '具体原因未记录'], [undefined, '具体原因未记录'],
  ['synthetic-sensitive-exception-text', '具体原因未记录'],
])('shows only a stable explanation for switch-port RawOnly reason %s', async (reason, label) => {
  const switchProps = { ...props, operation: 'SWITCH_PORT_INVENTORY' as const }
  mocks.getV2CollectionHistory.mockResolvedValueOnce({
    site_id: props.siteId, launch_id: props.launchId, operation: switchProps.operation,
    device_id: props.deviceId, address_id: props.addressId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX',
    items: [{ task_id: '12', session_id: '13', site_id: props.siteId, operation: switchProps.operation,
      source_id: '2', generation_id: '3', device_id: props.deviceId, address_id: props.addressId,
      role: 'PRIMARY', observed_at_ns: '101', outcome: 'RAW_ONLY', fact_count: null,
      raw_receipt_sha256: 'a'.repeat(64), raw_file_id: 'b'.repeat(32), receipt_file_id: 'c'.repeat(32),
      raw_locator: 'switch_port_inventory/session-13/1.raw', unpublished_reason: reason }],
  })
  const wrapper = mount(Panel, { props: switchProps })
  await wrapper.get('button').trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('未发布当前端口事实')
  expect(wrapper.text()).toContain(label)
  expect(wrapper.text()).not.toContain('synthetic-sensitive-exception-text')
  expect(wrapper.findAll('button').some(button => button.text() === '回放 Raw')).toBe(true)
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
  await wrapper.findAll('button').find(button=>button.text()==='回放 Raw')!.trigger('click');await flushPromises()
  expect(mocks.getV2CollectionHistoryRawEvidence).toHaveBeenCalledWith({siteId:props.siteId,launchId:props.launchId},'12',item.raw_receipt_sha256,undefined,
    {deviceId:props.deviceId,addressId:props.addressId,operation:'AC_MESH_LINK'})
  expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('real AC response')
  await wrapper.setProps({deviceId:'123'})
  expect(wrapper.find('[data-testid="collection-history-raw"]').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('real AC response')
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
  expect(mocks.getV2CollectionHistoryRawEvidence).toHaveBeenCalledWith({siteId:props.siteId,launchId:props.launchId},'12',row.raw_receipt_sha256,undefined,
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

it('shows scoped native historical optical values and exact continuation without a mounted owner',async()=>{
  const begin='2026-12-23T12:00',end='2026-12-23T13:00'
  const lower=BigInt(Date.parse(begin))*1000000n,upper=BigInt(Date.parse(end))*1000000n
  const firstTime=String(lower+1n),nextTime=String(lower+2n)
  const row={task_id:'12',source_id:'2',generation_id:'3',captured_at_ns:firstTime,completed_at_ns:firstTime,
    role:'BACKUP',address:'192.0.2.21',raw_receipt_sha256:'a'.repeat(64),
    observations:[{interface:'GE1/0/2',rx_dbm:-7.55,tx_dbm:0}]}
  const mark={observed_at_ns:firstTime,task_id:'12'}
  opticalMocks.getLocalOpticalHistory.mockResolvedValueOnce({items:[row],scanned_count:8,next_cursor:mark})
    .mockResolvedValueOnce({items:[{...row,task_id:'13',captured_at_ns:nextTime,completed_at_ns:nextTime,
      observations:[{interface:'GE1/0/2',rx_dbm:-11.11,tx_dbm:null}]}],scanned_count:1,next_cursor:null})
  const wrapper=mount(Panel,{props})
  await wrapper.get('input[aria-label="回传历史开始"]').setValue(begin)
  await wrapper.get('input[aria-label="回传历史结束"]').setValue(end)
  await wrapper.get('[data-testid="local-optical-history"]').trigger('click')
  await flushPromises()
  expect(opticalMocks.getLocalOpticalHistory).toHaveBeenLastCalledWith({siteId:props.siteId,launchId:props.launchId,
    fitApId:props.deviceId,addressId:props.addressId},{fromNs:String(lower),beforeNs:String(upper),cursor:undefined},expect.any(AbortSignal))
  const panel=wrapper.get('[aria-label="本机光衰历史数值"]')
  expect(panel.text()).toContain('-7.55')
  expect(panel.text()).toContain('192.0.2.21 · 备用')
  expect(panel.text()).not.toContain('-11.11')
  await wrapper.get('[data-testid="local-optical-next"]').trigger('click')
  await flushPromises()
  expect(opticalMocks.getLocalOpticalHistory.mock.lastCall?.[1]).toMatchObject({cursor:mark})
  expect(wrapper.get('[aria-label="本机光衰历史数值"]').text()).toContain('-11.11')
  expect(wrapper.get('[aria-label="本机光衰历史数值"]').text()).toContain('未报告')
  expect(mocks.getV2ImportedResourceHistory).not.toHaveBeenCalled()
  await wrapper.setProps({addressId:'9007199254740996'})
  expect(wrapper.find('[aria-label="本机光衰历史数值"]').exists()).toBe(false)
  wrapper.unmount()
})

it('rejects contradictory local optical numeric evidence and scope',async()=>{
  const {assertLocalOpticalHistoryPage,localOpticalHistoryPath}=await import('../../api/v2FitApOpticalScope')
  const scope={siteId:props.siteId,launchId:props.launchId,fitApId:props.deviceId,addressId:props.addressId}
  const range={fromNs:'1000',beforeNs:'2000'}
  const row={task_id:'12',source_id:'2',generation_id:'3',captured_at_ns:'1001',completed_at_ns:'1002',
    role:'BACKUP' as const,address:'192.0.2.21',raw_receipt_sha256:'a'.repeat(64),
    observations:[{interface:'GE1/0/2',rx_dbm:0,tx_dbm:null}]}
  const page={site_id:props.siteId,launch_id:props.launchId,fit_ap_id:props.deviceId,address_id:props.addressId,
    from_ns:'1000',before_ns:'2000',evidence:'LOCAL_RAW_RECEIPT_REPARSED_AND_TASK_INDEX' as const,
    items:[row],scanned_count:1,next_cursor:null}
  expect(localOpticalHistoryPath(scope,range)).toContain('/local-history?')
  expect(()=>assertLocalOpticalHistoryPage(scope,range,page)).not.toThrow()
  expect(()=>assertLocalOpticalHistoryPage(scope,range,{...page,address_id:'999'})).toThrow()
  expect(()=>assertLocalOpticalHistoryPage(scope,range,{...page,items:[{...row,observations:[{interface:'GE1/0/2',rx_dbm:null,tx_dbm:null}]}]})).toThrow()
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
