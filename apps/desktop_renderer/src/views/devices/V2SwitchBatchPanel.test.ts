// @vitest-environment happy-dom

import { defineComponent } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getDetail: vi.fn(), start: vi.fn(), cancel:vi.fn(), recover: vi.fn(), config: { v2SwitchBatch: true as true } as { v2SwitchBatch?: true },
}))
vi.mock('../../api/v2IntegerCatalog', () => ({ getIntegerCatalogDevice: mocks.getDetail }))
vi.mock('../../api/v2SwitchBatch', () => ({ startSwitchBatch: mocks.start, cancelSwitchBatch:mocks.cancel }))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: () => mocks.config, getPlatformAdapter: () => ({ recoverV2NativeCollection: mocks.recover }) }))

import Panel from './V2SwitchBatchPanel.vue'

const HistoryStub = defineComponent({
  props: {
    siteId: [String, Number], launchId: String, operation: String, deviceId: [String, Number], addressId: [String, Number], addressRole: String,
    autoLoad: Boolean, persistedSwitchPorts: Boolean, persistedSwitchLldp: Boolean, lockSwitchAddress: Boolean, switchTask: Object,
  },
  template: '<div data-testid="history-stub">{{ siteId }} {{ launchId }} {{ operation }} {{ deviceId }} {{ addressId }} {{ addressRole }}</div>',
})

const props = {
  siteId: '9', launchId: 'a'.repeat(32), rows: [
    { device_id: '11', name: 'Switch A', kind: 'switch', state: '当前' },
    { device_id: '12', name: 'Switch B', kind: 'switch', state: '当前' },
    { device_id: '13', name: 'AC', kind: 'ac', state: '当前' },
  ],
}

function detail(deviceId: string, addressId: string, role: 'PRIMARY' | 'BACKUP', address: string) {
  return {
    site_id: props.siteId, launch_id: props.launchId,
    device: { device_id: deviceId, name: `Switch ${deviceId}`, kind: 'switch' },
    addresses: { items: [{ address_id: addressId, role, address }], has_more: false, next_cursor: null },
  }
}

afterEach(() => {
  mocks.getDetail.mockReset()
  mocks.start.mockReset()
  mocks.cancel.mockReset()
  mocks.recover.mockReset()
  mocks.config = { v2SwitchBatch: true }
})

it('resolves selected switch addresses then submits one batch request', async () => {
  mocks.getDetail.mockImplementation((_, deviceId: string) => Promise.resolve(
    deviceId === '11' ? detail('11', '21', 'PRIMARY', '192.0.2.11') : detail('12', '22', 'BACKUP', '192.0.2.12'),
  ))
  mocks.start.mockResolvedValue({
    status: 'completed',
    items: [
      { device_id: '11', address_id: '21', role: 'PRIMARY', address: '192.0.2.11', status: 'observed', task_id: '101', session_id: '201', fact_count: 2, raw_receipt_sha256: 'a'.repeat(64) },
      { device_id: '12', address_id: '22', role: 'BACKUP', address: '192.0.2.12', status: 'raw_only', task_id: '102', session_id: '202', fact_count: null, raw_receipt_sha256: 'b'.repeat(64) },
    ],
  })
  const wrapper = mount(Panel, { props, global: { stubs: { V2CollectionHistoryPanel: HistoryStub } } })

  await wrapper.get('select[aria-label="选择交换机"]').setValue(['11', '12'])
  await flushPromises()
  await wrapper.get('button').trigger('click')
  await flushPromises()

  expect(mocks.getDetail).toHaveBeenCalledTimes(4)
  expect(mocks.start).toHaveBeenCalledExactlyOnceWith({
    request_id:expect.stringMatching(/^[a-f0-9]{32}$/),
    operation: 'switch-port-inventory',
    targets: [
      { device_id: '11', address_id: '21', role: 'PRIMARY', address: '192.0.2.11' },
      { device_id: '12', address_id: '22', role: 'BACKUP', address: '192.0.2.12' },
    ],
  })
  expect(wrapper.get('[role="status"]').text()).toContain('已完成 2 台交换机采集')
  expect(wrapper.text()).toContain('记录数 2 · 原始数据已确认')
  expect(wrapper.text()).toContain('记录数 — · 原始数据已确认')
  expect(wrapper.emitted('finished')?.[0]?.[0]).toMatchObject({ status: 'completed' })
  expect(wrapper.getComponent(HistoryStub).props('autoLoad')).toBe(true)
  await wrapper.findAll('[data-testid="native-switch-batch-history"]')[0]!.trigger('click')
  expect(wrapper.get('[data-testid="history-stub"]').text()).toContain('9 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa SWITCH_PORT_INVENTORY 11 21 PRIMARY')
  await wrapper.get('select[aria-label="选择交换机"]').setValue(['11'])
  mocks.getDetail.mockResolvedValueOnce(detail('12', '32', 'PRIMARY', '192.0.2.32'))
  await wrapper.get('select[aria-label="选择交换机"]').setValue(['11', '12'])
  await flushPromises()
  expect(wrapper.get('select[aria-label="Switch B 管理地址"]').text()).toContain('192.0.2.32')
  await wrapper.findAll('[data-testid="native-switch-batch-history"]')[1]!.trigger('click')
  expect(wrapper.getComponent(HistoryStub).props()).toMatchObject({
    persistedSwitchPorts: true, persistedSwitchLldp: false, lockSwitchAddress: true,
    deviceId: '12', addressId: '22', addressRole: 'BACKUP', switchTask: { taskId: '102', sessionId: '202', receipt: 'b'.repeat(64) },
  })
})

it('maps LLDP batch results to the exact target History and Raw entry', async () => {
  mocks.getDetail.mockResolvedValue(detail('11', '21', 'PRIMARY', '192.0.2.11'))
  mocks.start.mockResolvedValue({
    status: 'completed',
    items: [{ device_id: '11', address_id: '21', role: 'PRIMARY', address: '192.0.2.11', status: 'observed', task_id: '301', session_id: '401' }],
  })
  const wrapper = mount(Panel, { props, global: { stubs: { V2CollectionHistoryPanel: HistoryStub } } })

  await wrapper.get('select[aria-label="交换机批量采集类型"]').setValue('switch-lldp')
  await wrapper.get('select[aria-label="选择交换机"]').setValue(['11'])
  await flushPromises()
  await wrapper.get('button').trigger('click')
  await flushPromises()
  await wrapper.get('[data-testid="native-switch-batch-history"]').trigger('click')

  expect(wrapper.text()).toContain('已发布')
  expect(wrapper.get('[data-testid="history-stub"]').text()).toContain('9 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa SWITCH_LLDP 11 21 PRIMARY')
  expect(wrapper.getComponent(HistoryStub).props()).toMatchObject({
    persistedSwitchPorts: false, persistedSwitchLldp: true, lockSwitchAddress: true,
    switchTask: { taskId: '301', sessionId: '401' },
  })
})

it('confirms an unconfirmed target drain without retrying it', async () => {
  mocks.getDetail.mockResolvedValue(detail('11', '21', 'PRIMARY', '192.0.2.11'))
  mocks.start.mockResolvedValue({
    status: 'unconfirmed',
    items: [{ device_id: '11', address_id: '21', role: 'PRIMARY', address: '192.0.2.11', status: 'unconfirmed',
      task_id: '101', session_id: '201', raw_receipt_sha256: 'a'.repeat(64) }],
  })
  mocks.recover.mockResolvedValue({ status: 'drained' })
  const wrapper = mount(Panel, { props, global: { stubs: { V2CollectionHistoryPanel: HistoryStub } } })

  await wrapper.get('select[aria-label="选择交换机"]').setValue(['11'])
  await flushPromises()
  await wrapper.get('button').trigger('click')
  await flushPromises()
  await wrapper.get('[data-testid="native-switch-batch-recover"]').trigger('click')
  await flushPromises()

  expect(mocks.recover).toHaveBeenCalledExactlyOnceWith({ operation: 'switch-port-inventory', deviceId: '11', addressId: '21' })
  expect(mocks.start).toHaveBeenCalledOnce()
  expect(wrapper.text()).toContain('已确认上次采集排空')
  expect(wrapper.text()).toContain('失败')
  expect(wrapper.findAll('[data-testid="native-switch-batch-history"]')).toHaveLength(1)
  await wrapper.get('[data-testid="native-switch-batch-history"]').trigger('click')
  expect(wrapper.get('[data-testid="history-stub"]').text())
    .toContain('9 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa SWITCH_PORT_INVENTORY 11 21 PRIMARY')
})

it('shows operator cancellation separately from a failed batch', async () => {
  mocks.getDetail.mockResolvedValue(detail('11', '21', 'PRIMARY', '192.0.2.11'))
  mocks.start.mockResolvedValue({ status: 'cancelled', items: [] })
  const wrapper = mount(Panel, { props, global: { stubs: { V2CollectionHistoryPanel: HistoryStub } } })

  await wrapper.get('select[aria-label="选择交换机"]').setValue(['11'])
  await flushPromises()
  await wrapper.get('button').trigger('click')
  await flushPromises()

  expect(wrapper.text()).toContain('已取消，未提交任何交换机采集目标。')
  expect(wrapper.text()).not.toContain('批量采集未完成')
})

it('keeps the formal entry unavailable when Electron did not advertise switch batch', async () => {
  mocks.config = {}
  const wrapper = mount(Panel, { props })
  expect(wrapper.get('button').attributes('disabled')).toBeDefined()
  expect(wrapper.text()).toContain('当前桌面未提供交换机批量采集能力')
})

it('drops selections removed by a catalog refresh before allowing a new batch', async () => {
  mocks.start.mockResolvedValue({ status: 'completed', items: [] })
  const wrapper = mount(Panel, { props, global: { stubs: { V2CollectionHistoryPanel: HistoryStub } } })

  await wrapper.get('select[aria-label="选择交换机"]').setValue(['11'])
  await wrapper.setProps({ rows: [{ device_id: '13', name: 'AC', kind: 'ac', state: '当前' }] })

  expect(wrapper.get('button').attributes('disabled')).toBeDefined()
  expect(wrapper.findAll('select[aria-label="选择交换机"] option:checked')).toHaveLength(0)
  expect(mocks.start).not.toHaveBeenCalled()
})

it('requires an exact explicit role for dual-address devices and rejects fresh drift without fallback', async()=>{
  let changed=false
  const both=()=>({...detail('11','21','PRIMARY','192.0.2.11'),addresses:{items:[
    {address_id:'21',role:'PRIMARY',address:'192.0.2.11'},
    {address_id:'25',role:'BACKUP',address:changed?'192.0.2.99':'192.0.2.25'},
  ],has_more:false,next_cursor:null}})
  mocks.getDetail.mockImplementation((_,id:string)=>Promise.resolve(id==='11'?both():detail('12','22','PRIMARY','192.0.2.12')))
  mocks.start.mockResolvedValue({status:'partial',items:[]})
  const wrapper=mount(Panel,{props,global:{stubs:{V2CollectionHistoryPanel:HistoryStub}}})
  await wrapper.get('select[aria-label="选择交换机"]').setValue(['11','12'])
  await flushPromises()
  expect(wrapper.get('button').attributes('disabled')).toBeDefined()
  await wrapper.get('select[aria-label="Switch A 管理地址"]').setValue('25')
  changed=true
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(mocks.start).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('未提交任何采集任务')
  expect((wrapper.get('select[aria-label="Switch B 管理地址"]').element as HTMLSelectElement).value).toBe('22')
  expect(wrapper.get('button').attributes('disabled')).toBeDefined()
  await wrapper.get('select[aria-label="Switch A 管理地址"]').setValue('25')
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(mocks.start).toHaveBeenCalledExactlyOnceWith({request_id:expect.stringMatching(/^[a-f0-9]{32}$/),operation:'switch-port-inventory',targets:[
    {device_id:'11',address_id:'25',role:'BACKUP',address:'192.0.2.99'},
    {device_id:'12',address_id:'22',role:'PRIMARY',address:'192.0.2.12'},
  ]})
})

it('binds a failed batch result and recovery to the actual operation, not a later changed selector',async()=>{
  mocks.getDetail.mockResolvedValue(detail('11','21','PRIMARY','192.0.2.11'))
  mocks.start.mockResolvedValue({status:'unconfirmed',items:[{device_id:'11',address_id:'21',role:'PRIMARY',address:'192.0.2.11',status:'unconfirmed',reason:'saved_credential_unavailable'}]})
  mocks.recover.mockResolvedValue({status:'drained'})
  const wrapper=mount(Panel,{props,global:{stubs:{V2CollectionHistoryPanel:HistoryStub}}})
  await wrapper.get('select[aria-label="选择交换机"]').setValue(['11'])
  await flushPromises()
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('已保存凭据不可用')
  await wrapper.get('select[aria-label="交换机批量采集类型"]').setValue('switch-lldp')
  await wrapper.get('[data-testid="native-switch-batch-recover"]').trigger('click')
  await flushPromises()
  expect(mocks.recover).toHaveBeenCalledExactlyOnceWith({operation:'switch-port-inventory',deviceId:'11',addressId:'21'})
})

it('keeps an AP-linked switch restricted to its exact observed address across fresh catalog drift',async()=>{
  const constrained={...props,rows:[{...props.rows[0]!,associatedAddressId:'25'}]}
  let removed=false
  mocks.getDetail.mockImplementation(()=>Promise.resolve({...detail('11','21','PRIMARY','192.0.2.21'),
    addresses:{items:[{address_id:'21',role:'PRIMARY',address:'192.0.2.21'},
      ...removed?[]:[{address_id:'25',role:'BACKUP',address:'192.0.2.25'}]],has_more:false,next_cursor:null}}))
  const wrapper=mount(Panel,{props:constrained})
  await wrapper.get('select[aria-label="选择交换机"]').setValue(['11'])
  await flushPromises()
  const selector=wrapper.get('select[aria-label="Switch A 管理地址"]')
  expect(selector.findAll('option').map(option=>option.attributes('value'))).toEqual(['','25'])
  expect(wrapper.get('button').attributes('disabled')).toBeDefined()
  await selector.setValue('25')
  removed=true
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(mocks.start).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('未提交任何采集任务')
  expect(selector.findAll('option').map(option=>option.attributes('value'))).toEqual([''])
  expect(wrapper.get('button').attributes('disabled')).toBeDefined()
  wrapper.unmount()
})

it('stops the same active selection and keeps cancelled and never-submitted rows distinct',async()=>{
  mocks.getDetail.mockImplementation((_,id:string)=>Promise.resolve(id==='11'?detail('11','21','PRIMARY','192.0.2.11'):detail('12','22','BACKUP','192.0.2.12')))
  let release!:(result:unknown)=>void
  mocks.start.mockReturnValue(new Promise(resolve=>{release=resolve}))
  mocks.cancel.mockResolvedValueOnce({status:'idle'}).mockResolvedValueOnce({status:'requested'})
  const wrapper=mount(Panel,{props,global:{stubs:{V2CollectionHistoryPanel:HistoryStub}}})
  await wrapper.get('select[aria-label="选择交换机"]').setValue(['11','12'])
  await flushPromises()
  await wrapper.get('button').trigger('click')
  await flushPromises()
  const id=mocks.start.mock.calls[0][0].request_id
  await wrapper.get('[data-testid="native-switch-batch-stop"]').trigger('click')
  await flushPromises()
  expect(mocks.cancel).toHaveBeenCalledExactlyOnceWith(id)
  expect(wrapper.get('[data-testid="native-switch-batch-stop"]').attributes('disabled')).toBeUndefined()
  await wrapper.get('[data-testid="native-switch-batch-stop"]').trigger('click')
  await flushPromises()
  expect(mocks.cancel).toHaveBeenNthCalledWith(2,id)
  expect(wrapper.get('[data-testid="native-switch-batch-stop"]').attributes('disabled')).toBeDefined()
  release({status:'cancelled',items:[
    {device_id:'11',address_id:'21',role:'PRIMARY',address:'192.0.2.11',status:'cancelled',task_id:'101',session_id:'201',raw_receipt_sha256:'c'.repeat(64)},
    {device_id:'12',address_id:'22',role:'BACKUP',address:'192.0.2.12',status:'not_submitted'},
  ]})
  await flushPromises()
  expect(wrapper.text()).toContain('192.0.2.11：已取消')
  expect(wrapper.text()).toContain('192.0.2.12：未提交')
  expect(wrapper.findAll('[data-testid="native-switch-batch-history"]')).toHaveLength(1)
  expect(wrapper.find('[data-testid="native-switch-batch-stop"]').exists()).toBe(false)
  wrapper.unmount()
})
