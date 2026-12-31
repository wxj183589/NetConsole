// @vitest-environment happy-dom
import { defineComponent } from 'vue'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import NativeMeshBatchPanel from './NativeMeshBatchPanel.vue'

const mocks = vi.hoisted(() => ({
  getDetail: vi.fn(),
  start: vi.fn(),
  cancel: vi.fn(),
  recover: vi.fn(),
  exact: vi.fn(),
  save: vi.fn(),
}))
vi.mock('../../api/client',async original=>({...await original<typeof import('../../api/client')>(),apiRequest:mocks.exact}))
vi.mock('../../api/v2IntegerCatalog', async original => ({
  ...await original<typeof import('../../api/v2IntegerCatalog')>(),
  getIntegerCatalogDevice: mocks.getDetail,
}))
vi.mock('../../api/v2MeshBatch', async original => ({
  ...await original<typeof import('../../api/v2MeshBatch')>(),
  startMeshBatch: mocks.start,
  cancelMeshBatch: mocks.cancel,
}))
vi.mock('../../platform/runtime', async original => ({
  ...await original<typeof import('../../platform/runtime')>(),
  getRuntimeConfig: () => ({ integerPersistentReadOnly: { siteId: '41', launchId: 'a'.repeat(32) } }),
  getPlatformAdapter: () => ({ recoverV2NativeCollection: mocks.recover }),
  downloadBackendResource: mocks.save,
}))

const ElSelect = defineComponent({
  props: { modelValue: { type: [String, Array], default: undefined } },
  emits: ['update:modelValue'],
  template: '<div><slot /></div>',
})

const ElButton = defineComponent({
  props: { disabled: Boolean, loading: Boolean },
  emits: ['click'],
  template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
})

const ElOption = defineComponent({ props: { label: String }, template: '<span>{{ label }}</span>' })
const ElTag = defineComponent({ template: '<span><slot /></span>' })
const NcStatusTag = defineComponent({
  props: { status: { type: String, default: '' }, label: { type: String, default: '' } },
  computed: { display(): string {
    return this.label || (({ OBSERVED: '已观测', RAW_ONLY: '仅原始数据', UNCONFIRMED: '未确认', FAILED: '失败' }[this.status] ?? this.status) || '未知')
  } },
  template: '<span class="nc-status-tag-stub">{{ display }}</span>',
})
const ElAlert = defineComponent({ props: { title: String }, template: '<div role="alert">{{ title }}</div>' })
const HistoryStub = defineComponent({
  props: { siteId: [String, Number], launchId: String, operation: String, deviceId: [String, Number], addressId: [String, Number], addressRole: String, autoLoad: Boolean },
  template: '<div data-testid="history-stub">{{ siteId }} {{ launchId }} {{ operation }} {{ deviceId }} {{ addressId }} {{ addressRole }}</div>',
})

it('shows operator cancellation separately from a failed MESH batch', async () => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: 'a'.repeat(32), display_name: 'fixture' })
  mocks.getDetail.mockResolvedValue({
    site_id: '41', launch_id: 'a'.repeat(32),
    device: { device_id: '41', name: 'MR-41', kind: 'mr', retired: false },
    addresses: { items: [{ address_id: '61', role: 'PRIMARY', address: '192.0.2.41' }], has_more: false, next_cursor: null },
  })
  mocks.start.mockResolvedValue({ status: 'cancelled', items: [] })
  const wrapper = shallowMount(NativeMeshBatchPanel, {
    props: { operation: 'mr-mesh-link', kind: 'mr', runtimeMode: true,
      devices: [{ device_id: '41', name: 'MR-41', kind: 'mr', org_id: null, retired: false }] },
    global: { stubs: { ElSelect, ElButton, ElOption, ElAlert, ElTag, NcStatusTag, V2CollectionHistoryPanel: HistoryStub } },
  })
  try {
    await wrapper.findAllComponents(ElSelect)[0]!.vm.$emit('update:modelValue', ['41'])
    await flushPromises()
    await flushPromises()
    expect(wrapper.get('[data-testid="native-mesh-batch-start"]').attributes('disabled')).toBeUndefined()
    await wrapper.find('[data-testid="native-mesh-batch-start"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('已取消，未提交任何 MESH 采集目标。')
    expect(wrapper.text()).not.toContain('批量已返回逐目标结果')
  } finally { wrapper.unmount() }
})

it('stops later targets through the formal bridge and keeps completed evidence', async () => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: 'a'.repeat(32), display_name: 'fixture' })
  mocks.getDetail.mockImplementation(async (_site: string, id: string) => ({
    site_id: '41', launch_id: 'a'.repeat(32),
    device: { device_id: id, name: `MR-${id}`, kind: 'mr', retired: false },
    addresses: { items: [{ address_id: `${Number(id) + 20}`, role: 'PRIMARY', address: `192.0.2.${id}` }], has_more: false, next_cursor: null },
  }))
  let resolveBatch!: (value: unknown) => void
  mocks.start.mockReturnValue(new Promise(resolve => { resolveBatch = resolve }))
  mocks.cancel.mockResolvedValue({ status: 'requested' })
  const wrapper = shallowMount(NativeMeshBatchPanel, {
    props: { operation: 'mr-mesh-link', kind: 'mr', runtimeMode: true,
      devices: [{ device_id: '41', name: 'MR-41', kind: 'mr', org_id: null, retired: false }, { device_id: '42', name: 'MR-42', kind: 'mr', org_id: null, retired: false }] },
    global: { stubs: { ElSelect, ElButton, ElOption, ElAlert, ElTag, NcStatusTag, V2CollectionHistoryPanel: HistoryStub } },
  })
  try {
    await wrapper.findAllComponents(ElSelect)[0]!.vm.$emit('update:modelValue', ['41', '42'])
    await flushPromises()
    await wrapper.find('[data-testid="native-mesh-batch-start"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="native-mesh-batch-cancel"]').trigger('click')
    await flushPromises()
    expect(mocks.cancel).toHaveBeenCalledExactlyOnceWith()
    expect(wrapper.text()).toContain('已请求停止后续目标')

    resolveBatch({ status: 'cancelled', items: [{ device_id: '41', address_id: '61', role: 'PRIMARY', address: '192.0.2.41', status: 'observed', task_id: '71', session_id: '81', fact_count: 1, raw_receipt_sha256: 'a'.repeat(64) }] })
    await flushPromises()
    expect(wrapper.text()).toContain('已返回 1 个目标各自的真实执行结果，请核对证据。')
  } finally { wrapper.unmount() }
})

afterEach(() => {
  clearSiteContext(); setSiteContextMode('legacy'); vi.resetAllMocks();vi.unstubAllGlobals()
})

it('resolves selected AC targets in bounded waves and submits one batch with per-target statuses', async () => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: 'a'.repeat(32), display_name: 'fixture' })
  mocks.getDetail.mockImplementation(async (_site: string, id: string) => ({
    site_id: '41', launch_id: 'a'.repeat(32),
    device: { device_id: id, name: `AC-${id}`, kind: 'ac', retired: false },
    addresses: { items: [{ address_id: `${Number(id) + 20}`, role: 'PRIMARY', address: `192.0.2.${id}` }], has_more: false, next_cursor: null },
  }))
  mocks.start.mockResolvedValue({ status: 'partial', items: [
    { device_id: '1', address_id: '21', role: 'PRIMARY', address: '192.0.2.1', status: 'observed', fact_count: 2, raw_receipt_sha256: 'a'.repeat(64) },
    { device_id: '2', address_id: '22', role: 'PRIMARY', address: '192.0.2.2', status: 'raw_only', fact_count: null, raw_receipt_sha256: 'b'.repeat(64) },
  ] })
  const wrapper = shallowMount(NativeMeshBatchPanel, {
    props: {
      operation: 'ac-mesh-link', kind: 'ac', runtimeMode: true,
      devices: [{ device_id: '1', name: 'AC-1', kind: 'ac', org_id: null, retired: false }, { device_id: '2', name: 'AC-2', kind: 'ac', org_id: null, retired: false }],
    },
    global: { stubs: { ElSelect, ElButton, ElOption, ElAlert: true, ElTag, NcStatusTag, V2CollectionHistoryPanel: HistoryStub } },
  })
  try {
    const selects = wrapper.findAllComponents(ElSelect)
    await selects[0]!.vm.$emit('update:modelValue', ['1', '2'])
    await flushPromises()
    expect(mocks.getDetail).toHaveBeenCalledTimes(2)
    expect(wrapper.findAllComponents(ElSelect)).toHaveLength(3)
    await wrapper.find('[data-testid="native-mesh-batch-start"]').trigger('click')
    await flushPromises()
    expect(mocks.start).toHaveBeenCalledExactlyOnceWith({ operation: 'ac-mesh-link', targets: [
      { device_id: '1', address_id: '21', role: 'PRIMARY', address: '192.0.2.1' },
      { device_id: '2', address_id: '22', role: 'PRIMARY', address: '192.0.2.2' },
    ] })
    expect(wrapper.text()).toContain('正式有界 Scheduler 负责跨设备并发')
    expect(wrapper.text()).not.toContain('每波最多 2 个')
    expect(wrapper.text()).toContain('已观测')
    expect(wrapper.text()).toContain('仅原始数据')
    expect(wrapper.text()).toContain('Facts 2')
    expect(wrapper.text()).toContain(`Raw ${'a'.repeat(64)}`)
    expect(wrapper.emitted('finished')?.[0]?.[0]).toMatchObject({ status: 'partial' })
    expect(wrapper.getComponent(HistoryStub).props('autoLoad')).toBe(false)
    await wrapper.findAll('[data-testid="native-mesh-batch-history"]')[0]!.trigger('click')
    expect(wrapper.get('[data-testid="history-stub"]').text()).toContain('AC_MESH_LINK 1 21 PRIMARY')
  } finally { wrapper.unmount() }
})

it('opens the exact MR target in the formal History and Raw path with task identity', async () => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: 'a'.repeat(32), display_name: 'fixture' })
  mocks.getDetail.mockResolvedValue({
    site_id: '41', launch_id: 'a'.repeat(32),
    device: { device_id: '31', name: 'MR-31', kind: 'mr', retired: false },
    addresses: { items: [{ address_id: '41', role: 'PRIMARY', address: '192.0.2.41' }], has_more: false, next_cursor: null },
  })
  const target = { device_id: '31', address_id: '41', role: 'PRIMARY' as const, address: '192.0.2.41' }
  mocks.start.mockResolvedValue({ status: 'partial', items: [{ ...target, status: 'raw_only' as const, task_id: '51', session_id: '52', fact_count: null, raw_receipt_sha256: 'c'.repeat(64) }] })
  const wrapper = shallowMount(NativeMeshBatchPanel, {
    props: { operation: 'mr-mesh-link', kind: 'mr', runtimeMode: true,
      devices: [{ device_id: '31', name: 'MR-31', kind: 'mr', org_id: null, retired: false }] },
    global: { stubs: { ElSelect, ElButton, ElOption, ElAlert: true, ElTag, NcStatusTag, V2CollectionHistoryPanel: HistoryStub } },
  })
  try {
    await wrapper.findAllComponents(ElSelect)[0]!.vm.$emit('update:modelValue', ['31'])
    await flushPromises()
    await wrapper.find('[data-testid="native-mesh-batch-start"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="native-mesh-batch-history"]').trigger('click')
    expect(wrapper.text()).toContain('Task 51 · Session 52')
    expect(wrapper.text()).toContain(`Raw ${'c'.repeat(64)}`)
    expect(wrapper.get('[data-testid="history-stub"]').text()).toContain('MR_MESH_LINK 31 41 PRIMARY')
  } finally { wrapper.unmount() }
})

it.each([
  ['ac-mesh-link', 'ac', '1', '21', '192.0.2.1'],
  ['mr-mesh-link', 'mr', '31', '41', '192.0.2.41'],
] as const)('confirms %s unconfirmed target drain without retrying', async (operation, kind, deviceId, addressId, address) => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: 'a'.repeat(32), display_name: 'fixture' })
  mocks.getDetail.mockResolvedValue({
    site_id: '41', launch_id: 'a'.repeat(32),
    device: { device_id: deviceId, name: `${kind}-${deviceId}`, kind, retired: false },
    addresses: { items: [{ address_id: addressId, role: 'PRIMARY', address }], has_more: false, next_cursor: null },
  })
  mocks.start.mockResolvedValue({ status: 'unconfirmed', items: [{
    device_id: deviceId, address_id: addressId, role: 'PRIMARY', address, status: 'unconfirmed',
    task_id: '71', session_id: '81', fact_count: null, raw_receipt_sha256: 'd'.repeat(64),
  }] })
  mocks.recover.mockResolvedValue({ status: 'drained' })
  const wrapper = shallowMount(NativeMeshBatchPanel, {
    props: { operation, kind, runtimeMode: true,
      devices: [{ device_id: deviceId, name: `${kind}-${deviceId}`, kind, org_id: null, retired: false }] },
    global: { stubs: { ElSelect, ElButton, ElOption, ElAlert: true, ElTag, V2CollectionHistoryPanel: HistoryStub } },
  })
  try {
    await wrapper.findAllComponents(ElSelect)[0]!.vm.$emit('update:modelValue', [deviceId])
    await flushPromises()
    await wrapper.find('[data-testid="native-mesh-batch-start"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="native-mesh-batch-recover"]').trigger('click')
    await flushPromises()

    expect(mocks.recover).toHaveBeenCalledExactlyOnceWith({ operation, deviceId, addressId })
    expect(mocks.start).toHaveBeenCalledOnce()
    expect(wrapper.text()).toContain('Task 71 · Session 81')
    expect(wrapper.text()).toContain('Raw ' + 'd'.repeat(64))
  } finally { wrapper.unmount() }
})

it('opens just the selected recent batch command, shows observations or only Raw, and rejects mismatched evidence',async()=>{
  setSiteContextMode('v2-product')
  const launch='a'.repeat(32)
  setActiveSiteContext({site_id:'41',revision:launch,display_name:'fixture'})
  const original='actual command response\n'
  const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(original))),b=>b.toString(16).padStart(2,'0')).join('')
  const first={device_id:'1',address_id:'21',role:'PRIMARY',address:'192.0.2.1',status:'observed',task_id:'91',session_id:'92',fact_count:1,raw_receipt_sha256:'a'.repeat(64)}
  const second={device_id:'2',address_id:'22',role:'PRIMARY',address:'192.0.2.2',status:'raw_only',task_id:'93',session_id:'94',fact_count:null,raw_receipt_sha256:'b'.repeat(64)}
  mocks.getDetail.mockImplementation(async(_site,id)=>({site_id:'41',launch_id:launch,
    device:{device_id:id,name:'MR-'+id,kind:'mr',retired:false},
    addresses:{items:[{address_id:String(Number(id)+20),role:'PRIMARY',address:'192.0.2.'+id}],has_more:false,next_cursor:null}}))
  mocks.start.mockResolvedValue({status:'partial',items:[first,second]})
  let wrong=false,tampered=false
  mocks.exact.mockImplementation(async path=>{
    const url=new URL(path,'http://localhost')
    const item=url.pathname.includes('/91/result')?first:second
    expect(url.pathname).toBe('/api/v2/integer/history-index/mr-mesh/'+item.task_id+'/result')
    expect(url.searchParams.get('session_id')).toBe(item.session_id)
    expect(url.searchParams.get('receipt_sha256')).toBe(item.raw_receipt_sha256)
    const rawOnly=item.status==='raw_only'
    return {site_id:41,launch_id:launch,device_id:Number(item.device_id),address_id:Number(item.address_id),role:item.role,operation:'MR_MESH_LINK',
      outcome:rawOnly?'RAW_ONLY':'OBSERVED',fact_count:item.fact_count,evidence:rawOnly?'NATIVE_LOCAL_SOURCE_TASKS_RAW_ONLY_RECONCILED':'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',
      command:{site_id:41,device_id:Number(item.device_id),address_id:Number(item.address_id),historical_role:item.role,observed_address:item.address,
        task_id:wrong?1:Number(item.task_id),session_id:Number(item.session_id),source_id:1,generation_id:2,origin:'NATIVE_CAPTURE',
        observation_semantics:rawOnly?'RAW_ONLY_UNPARSED':'OBSERVATION_ONLY',received_ns:'1797897600123456789',terminal_at_ns:'1797897600123456789',
        raw_sha256:digest,raw_receipt_sha256:item.raw_receipt_sha256,original_receipt_sha256:item.raw_receipt_sha256,observations:rawOnly?[]:[
          {ordinal:1,peer_name:'ACTUAL AP',peer_mac:'00:11:22:33:44:55',bssid:'00:11:22:33:44:66',interface:'WLAN1',reported_link_state:'ACTIVE',rssi:34,radio_mode:'ax',reported_online_time:'09s'}
        ]}}
  })
  const fetchMock=vi.fn(async(input:RequestInfo|URL)=>{expect(String(input)).toContain('/mr-mesh/93/result/raw');return new Response(tampered?'tampered':original,{headers:{'cache-control':'no-store','x-netconsole-raw-receipt-sha256':second.raw_receipt_sha256,'x-netconsole-raw-payload-sha256':digest}})})
  vi.stubGlobal('fetch',fetchMock)
  const wrapper=shallowMount(NativeMeshBatchPanel,{props:{operation:'mr-mesh-link',kind:'mr',runtimeMode:true,
    devices:[{device_id:'1',name:'MR-1',kind:'mr',org_id:null,retired:false},{device_id:'2',name:'MR-2',kind:'mr',org_id:null,retired:false}]},
    global:{stubs:{ElSelect,ElButton,ElOption,ElAlert,ElTag,NcStatusTag,V2CollectionHistoryPanel:HistoryStub}}})
  try{
    await wrapper.findAllComponents(ElSelect)[0]!.vm.$emit('update:modelValue',['1','2']);await flushPromises()
    await wrapper.get('[data-testid="native-mesh-batch-start"]').trigger('click');await flushPromises()
    expect(wrapper.get('[data-testid="native-mesh-batch-exact-facts"]').text()).toContain('ACTUAL AP')
    expect(wrapper.get('[data-testid="native-mesh-batch-exact-facts"]').text()).toContain('RSSI 34')
    await wrapper.findAll('[data-testid="native-mesh-batch-history"]')[1]!.trigger('click');await flushPromises()
    expect(wrapper.find('[data-testid="native-mesh-batch-exact-facts"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="native-mesh-batch-exact-summary"]').text()).toContain('仅原始响应已核证')
    mocks.save.mockResolvedValue({status:'saved'})
    await wrapper.get('[data-testid="native-mesh-batch-exact-save"]').trigger('click');await flushPromises()
    expect(mocks.save).toHaveBeenCalledExactlyOnceWith({apiPath:'/api/v2/integer/history-index/mr-mesh/93/result/raw',
      query:{site_id:'41',requested_launch_id:launch,device_id:'2',address_id:'22',role:'PRIMARY',session_id:'94',receipt_sha256:second.raw_receipt_sha256},
      suggestedName:'NetConsole-V2-MR-Mesh-2-93.raw',filters:[{name:'原始命令响应',extensions:['raw']}]})
    expect(wrapper.text()).toContain('完整核证原始响应已保存。')

    await wrapper.get('[data-testid="native-mesh-batch-exact-raw"]').trigger('click');await flushPromises()
    await vi.waitFor(()=>expect(wrapper.get('[data-testid="native-mesh-batch-exact-raw-preview"]').text()).toContain(original.trim()))
    tampered=true
    await wrapper.get('[data-testid="native-mesh-batch-exact-raw"]').trigger('click');await flushPromises()
    await vi.waitFor(()=>expect(wrapper.text()).toContain('SHA-256 校验不匹配'))
    expect(wrapper.find('[data-testid="native-mesh-batch-exact-raw-preview"]').exists()).toBe(false)
    wrong=true
    await wrapper.get('[data-testid="native-mesh-batch-exact-refresh"]').trigger('click');await flushPromises()
    expect(wrapper.find('[data-testid="native-mesh-batch-exact-summary"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('本次批次原始回显或事实证据不一致')
    expect(wrapper.getComponent(HistoryStub).props('deviceId')).toBe('2')
  }finally{wrapper.unmount()}
})

it('retains a cross-page 100+ device selection and checks current exact management addresses before submitting',async()=>{
  setSiteContextMode('v2-product')
  const launch='a'.repeat(32)
  setActiveSiteContext({site_id:'41',revision:launch,display_name:'fixture'})
  const device=(id:number)=>({device_id:String(id),name:'MR-'+id,kind:'mr' as const,org_id:null,retired:false})
  const pageOne=Array.from({length:100},(_,i)=>device(i+1))
  const pageTwo=[device(101),device(102)]
  let drift=false
  mocks.getDetail.mockImplementation(async(_site,id)=>({site_id:'41',launch_id:launch,device:device(Number(id)),
    addresses:{items:[{address_id:String(Number(id)+1000+(drift&&id==='1'?1:0)),role:drift&&id==='1'?'BACKUP':'PRIMARY',
      address:drift&&id==='1'?'192.0.2.201':'192.0.2.'+id}],has_more:false,next_cursor:null}}))
  mocks.start.mockResolvedValue({status:'cancelled',items:[]})
  const wrapper=shallowMount(NativeMeshBatchPanel,{props:{operation:'mr-mesh-link',kind:'mr',runtimeMode:true,devices:pageOne},
    global:{stubs:{ElSelect,ElButton,ElOption,ElAlert,ElTag,NcStatusTag,V2CollectionHistoryPanel:HistoryStub}}})
  try{
    await wrapper.findAllComponents(ElSelect)[0]!.vm.$emit('update:modelValue',['1']);await flushPromises()
    expect(wrapper.text()).toContain('已选 1 / 64')
    // During native directory query the current page becomes empty; it is
    // not evidence of device removal. Then another page is displayed.
    await wrapper.setProps({devices:[]})
    expect(wrapper.text()).toContain('已选 1 / 64')
    await wrapper.setProps({devices:pageTwo})
    expect(wrapper.text()).toContain('MR-1 · 1')
    await wrapper.findAllComponents(ElSelect)[0]!.vm.$emit('update:modelValue',['1','101']);await flushPromises()
    expect(wrapper.text()).toContain('已选 2 / 64')
    expect(wrapper.text()).toContain('MR-101 · 101')
    drift=true
    await wrapper.get('[data-testid="native-mesh-batch-start"]').trigger('click');await flushPromises()
    expect(mocks.start).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('所选管理地址已变化，请重新选择：MR-1')
    expect(wrapper.get('[data-testid="native-mesh-batch-start"]').attributes('disabled')).toBeDefined()
    await wrapper.findAllComponents(ElSelect)[1]!.vm.$emit('update:modelValue','1002')
    await flushPromises()
    await wrapper.get('[data-testid="native-mesh-batch-start"]').trigger('click');await flushPromises()
    expect(mocks.start).toHaveBeenCalledExactlyOnceWith({operation:'mr-mesh-link',targets:[
      {device_id:'1',address_id:'1002',role:'BACKUP',address:'192.0.2.201'},
      {device_id:'101',address_id:'1101',role:'PRIMARY',address:'192.0.2.101'},
    ]})
    await wrapper.findAll('[data-testid="native-mesh-batch-remove"]')[0]!.trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('已选 1 / 64')
    await wrapper.get('[data-testid="native-mesh-batch-clear"]').trigger('click');await flushPromises()
    expect(wrapper.find('[data-testid="native-mesh-batch-clear"]').exists()).toBe(false)
    await wrapper.setProps({devices:pageOne})
    await wrapper.findAllComponents(ElSelect)[0]!.vm.$emit('update:modelValue',pageOne.slice(0,65).map(row=>row.device_id))
    await flushPromises()
    expect(wrapper.text()).toContain('每批最多选择 64')
    await wrapper.findAllComponents(ElSelect)[0]!.vm.$emit('update:modelValue',['2']);await flushPromises()
    expect(wrapper.text()).toContain('已选 1 / 64')
    setActiveSiteContext({site_id:'42',revision:'b'.repeat(32),display_name:'different'})
    await flushPromises()
    expect(wrapper.text()).not.toContain('已选 1 / 64')
    expect(wrapper.get('[data-testid="native-mesh-batch-start"]').attributes('disabled')).toBeDefined()
  }finally{wrapper.unmount()}
})
