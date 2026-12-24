// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { apiRequest } from '../../api/client'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import AcMeshLinkPage from './AcMeshLinkPage.vue'

const binding = { siteId: '41', launchId: 'a'.repeat(32) }
const runtime = vi.hoisted(() => ({ collect: vi.fn(async () => ({status: 'observed'})), recover: vi.fn(), approved: true, ordinary: false }))
vi.mock('../../platform/runtime', async original => ({
  ...await original<typeof import('../../platform/runtime')>(),
  getRuntimeConfig: () => ({ integerPersistentReadOnly: binding, v2RuntimeCollectionOperations: runtime.ordinary ? ['ac-mesh-link'] : [], v2NativeCollectionScopes: runtime.approved ? [{ operation: 'ac-mesh-link', deviceId: '21', addressId: '23' }] : [] }),
  getPlatformRuntimeStatus: () => ({ state: 'ready' }), getPlatformAdapter: () => ({ requestV2NativeCollection: runtime.collect, recoverV2NativeCollection: runtime.recover }),
  onPlatformRuntimeStatusChanged: () => () => undefined,
}))
vi.mock('../../api/client', async original => ({ ...await original<typeof import('../../api/client')>(), apiRequest: vi.fn() }))
vi.mock('./useGroundUnattended', () => ({ useGroundContext: () => ({}) }))
const api = vi.mocked(apiRequest)
afterEach(() => { vi.useRealTimers(); clearSiteContext(); setSiteContextMode('legacy'); vi.resetAllMocks(); runtime.approved = true; runtime.ordinary = false })

it('uses actual AC name and backup address, one exact collection and observed rows without legacy queries or invented grouping', async () => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: binding.siteId, revision: binding.launchId, display_name: 'fixture' })
  runtime.collect.mockResolvedValue({status:'observed', task_id:'51', session_id:'61', raw_receipt_sha256:'a'.repeat(64)} as never)
  let read = 0
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) return {
      site_id: 41, launch_id: binding.launchId, device:{device_id:21,name:'AC-West',kind:'ac'},
      addresses: {items:[{address_id:23,role:'BACKUP',address:'192.0.2.23'}],has_more:false,next_cursor:null},
    }
    expect(path).toMatch(/^\/api\/v2\/integer\/catalog\/ac-mesh-link\/observations\?/)
    expect(new URL(path,'http://localhost').searchParams.get('address_id')).toBe('23')
    return {site_id:'41', launch_id:binding.launchId,device_id:'21',address_id:'23',
      source_mode:'ac-mesh-link-verified-observations',task_state:read++ ? 'COMPLETED':'ADMITTED',
      items:read===1 ? []:[{received_ns:'1797897600123456789',device_clock:null,local_ap_name:'AP-1',
        peer_name:'MR-2',peer_mac:'00:11:22:33:44:55',local_mac:'66:77:88:99:aa:bb',reported_state:'Forwarding',rssi:-52,
        rx_packets:'123',tx_packets:'456'}]}
  })
  const wrapper=shallowMount(AcMeshLinkPage,{props:{nativeOnly:true},global:{stubs:{
    ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
    NcDataTable:{props:['data'],template:'<div class="facts">{{ data[0].peer_name }} {{ data[0].received_time }}</div>'},
  }}})
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('AC-West')
    expect(wrapper.text()).toContain('192.0.2.23 (BACKUP)')
    const collect=wrapper.findAll('button')[0]!
    expect(collect.attributes('disabled')).toBeUndefined()
    await collect.trigger('click'); await flushPromises()
    expect(runtime.collect).toHaveBeenCalledWith({operation:'ac-mesh-link',deviceId:'21',addressId:'23'})
    expect(wrapper.get('.facts').text()).toContain('MR-2')
    expect(wrapper.get('.facts').text()).toContain('.123456789Z')
    expect(wrapper.get('[data-testid="native-ac-mesh-evidence"]').text()).toContain('Task 51 · Session 61 · Facts 1')
    expect(wrapper.get('[data-testid="native-ac-mesh-evidence"]').text()).toContain(`Raw receipt SHA-256 ${'a'.repeat(64)}`)
    expect(collect.attributes('disabled')).toBeDefined()
    setActiveSiteContext({site_id:'42',revision:'b'.repeat(32)})
    await flushPromises()
    expect(wrapper.find('.facts').exists()).toBe(false)
    expect(wrapper.find('[data-testid="native-ac-mesh-evidence"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('AC-West')
    expect(api.mock.calls.every(([path]) => path.startsWith('/api/v2/integer/'))).toBe(true)
  } finally { wrapper.unmount() }
})

it('ordinary AC selection uses registered catalog and backup role, repeats new task without fixed grant scopes',async()=>{
  runtime.approved=false;runtime.ordinary=true
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:'41',revision:binding.launchId})
  let collected=0
  runtime.collect.mockImplementation(async()=>{collected++;return {status:'observed'}})
  api.mockImplementation(async path=>{
    const scope={site_id:41,launch_id:binding.launchId}
    if(path.startsWith('/api/v2/integer/catalog/devices?')) return {...scope,
      items:[{device_id:21,name:'AC-East',kind:'ac',retired:false},{device_id:22,name:'not AC',kind:'switch',retired:false}],has_more:false,next_cursor:null}
    if(path.startsWith('/api/v2/integer/catalog/devices/21?')) return {...scope,device:{device_id:21,name:'AC-East',kind:'ac',retired:false},
      addresses:{items:[{address_id:23,role:'PRIMARY',address:'192.0.2.23'},{address_id:24,role:'BACKUP',address:'192.0.2.24'}],has_more:false,next_cursor:null}}
    expect(path).toMatch(/^\/api\/v2\/integer\/catalog\/ac-mesh-link\/observations\?/)
    expect(new URL(path,'http://localhost').searchParams.get('address_id')).toBe('24')
    return {...scope,device_id:'21',address_id:'24',source_mode:'ac-mesh-link-verified-observations',
      task_state:collected?'COMPLETED':'NOT_STARTED',items:collected?[{received_ns:'1797897600123456789',device_clock:null,
        local_ap_name:'AP-2',peer_name:'MR-2',peer_mac:'00:11:22:33:44:55',local_mac:'66:77:88:99:aa:bb',
        reported_state:'Forwarding',rssi:-52,rx_packets:'123',tx_packets:'456'}]:[]}
  })
  const wrapper=shallowMount(AcMeshLinkPage,{props:{nativeOnly:true},global:{stubs:{
    ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
    ElSelect:{props:['modelValue'],emits:['update:modelValue'],template:'<div><slot/></div>'},
    ElOption:{props:['label'],template:'<span>{{label}}</span>'},
    NcDataTable:{props:['data'],template:'<div class="facts">{{data[0].peer_name}}</div>'},
  }}})
  try{
    await flushPromises()
    expect(wrapper.text()).toContain('AC-East');expect(wrapper.text()).not.toContain('not AC')
    const vm=wrapper.vm as unknown as {native:{selectController:(value:string)=>Promise<void>;addressId:{value:string};collect:()=>Promise<void>;canCollect:{value:boolean}}}
    await vm.native.selectController('21');await flushPromises()
    vm.native.addressId.value='24';await flushPromises()
    expect(wrapper.text()).toContain('192.0.2.24 (BACKUP)')
    expect(vm.native.canCollect.value).toBe(true)
    await vm.native.collect();await flushPromises()
    expect(vm.native.canCollect.value).toBe(true)
    await vm.native.collect();await flushPromises()
    expect(runtime.collect).toHaveBeenCalledTimes(2)
    expect(runtime.collect).toHaveBeenCalledWith({operation:'ac-mesh-link',deviceId:'21',addressId:'24'})
  } finally {wrapper.unmount()}
})

it('reads the matching AC MESH batch receipt into the formal page evidence bar', async () => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: binding.siteId, revision: binding.launchId, display_name: 'fixture' })
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) return {
      site_id: 41, launch_id: binding.launchId, device: { device_id: 21, name: 'AC-West', kind: 'ac' },
      addresses: { items: [{ address_id: 23, role: 'PRIMARY', address: '192.0.2.23' }], has_more: false, next_cursor: null },
    }
    return { site_id: '41', launch_id: binding.launchId, device_id: '21', address_id: '23',
      source_mode: 'ac-mesh-link-verified-observations', task_state: 'COMPLETED', items: [] }
  })
  const wrapper = shallowMount(AcMeshLinkPage, { props: { nativeOnly: true }, global: { stubs: {
    ElButton: { props: ['disabled'], template: '<button :disabled="disabled"><slot/></button>' },
    NcDataTable: { props: ['data'], template: '<div class="facts"></div>' },
  } } })
  try {
    await flushPromises()
    const vm = wrapper.vm as unknown as { native: { refreshAfterBatch: (result: unknown) => Promise<void> } }
    await vm.native.refreshAfterBatch({
      status: 'completed',
      items: [{ device_id: '21', address_id: '23', role: 'PRIMARY', address: '192.0.2.23', status: 'observed',
        task_id: '71', session_id: '81', fact_count: 2, raw_receipt_sha256: 'b'.repeat(64) }],
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="native-ac-mesh-evidence"]').text()).toContain('Task 71 · Session 81 · Facts 2')
    expect(wrapper.get('[data-testid="native-ac-mesh-evidence"]').text()).toContain(`Raw receipt SHA-256 ${'b'.repeat(64)}`)
  } finally { wrapper.unmount() }
})

it('reads AC MESH Current/Facts/Raw/Tasks/History, stops the task, and recovers unconfirmed work', async () => {
  vi.useFakeTimers()
  runtime.approved = false; runtime.ordinary = true
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: binding.siteId, revision: binding.launchId, display_name: 'fixture' })
  runtime.collect.mockResolvedValue({ status: 'observed', task_id: '51', session_id: '52', fact_count: 1, raw_receipt_sha256: 'b'.repeat(64) } as never)
  runtime.recover.mockResolvedValue({ status: 'drained' })
  const rawText = '{"ac":"raw","task_id":"51"}\n'
  const rawPayload = new TextEncoder().encode(rawText)
  const rawDigest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', rawPayload)), b => b.toString(16).padStart(2, '0')).join('')
  let taskState: 'RUNNING' | 'CANCELLED' | 'RAW_ONLY' = 'RUNNING'
  let liveTaskId=51,liveSessionId=52,pendingStop=false
  let cancelAvailable = true
  const owners = () => ({
    quick_ping: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
    heartbeat: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
    fit_ap_optical: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
    switch_lldp: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
    switch_port_inventory: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
    ac_fit_ap_resources: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
    mr_mesh_link: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
    config_snapshot: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
    syslog: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
    ac_mesh_link: { configured: true, state: taskState === 'RUNNING' ? 'RUNNING' : 'COMPLETED', drain: 'NOT_PROBED' },
  })
  const unattended = () => ({
    model: 'netconsole-v2-integer', schema_version: 1, site_id: 41, launch_id: binding.launchId,
    state: 'OPEN', availability: 'PARTIAL', terminal_for_launch: false, aggregate_start_available: false,
    owners: owners(), coverage: 'CURRENT_HOST_BOUND_ONLY', quick_ping_task: { status: 'NOT_BOUND', task: null },
    // Latest generic owner summary belongs to the other active device.
    // Stop/Raw controls must use only the actual selected device/address.
    mesh_tasks: [
      {task_id:61,session_id:62,operation:'AC_MESH_LINK',state:'RUNNING',outcome:null,fact_count:null,individual_cancel_available:true,
        target:{device_id:99,address_id:98,address:'192.0.2.98',role:'BACKUP'}},
      {task_id:liveTaskId,session_id:liveSessionId,operation:'AC_MESH_LINK',state:taskState,
        outcome:taskState==='RUNNING'?null:taskState,fact_count:null,raw_receipt_sha256:'b'.repeat(64),individual_cancel_available:cancelAvailable,
        target:{device_id:21,address_id:23,address:'192.0.2.23',role:'PRIMARY'}},
    ],
    other_runs:[{owner:'ac_mesh_link',identity_origin:'HOST_BOUND_SESSION',run_id:null,session_id:62,tasks_binding:'READ',
      tasks:[{task_id:61,session_id:62,operation:'AC_MESH_LINK',state:'RUNNING',outcome:null,fact_count:null,individual_cancel_available:true}]}],
  })
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/devices?')) {
      return { site_id: 41, launch_id: binding.launchId, items: [{ device_id: 21, name: 'AC-West', kind: 'ac', retired: false }], has_more: false, next_cursor: null }
    }
    if (path.startsWith('/api/v2/integer/catalog/devices/21?')) {
      return { site_id: 41, launch_id: binding.launchId, device: { device_id: 21, name: 'AC-West', kind: 'ac', retired: false },
        addresses: { items: [{ address_id: 23, role: 'PRIMARY', address: '192.0.2.23' }], has_more: false, next_cursor: null } }
    }
    if (path.startsWith('/api/v2/integer/catalog/ac-mesh-link/observations?')) {
      return { site_id: '41', launch_id: binding.launchId, device_id: '21', address_id: '23', source_mode: 'ac-mesh-link-verified-observations',
        task_state: 'COMPLETED', items: [{ received_ns: '1797897600123456789', device_clock: null, local_ap_name: 'AP-1', peer_name: 'MR-2',
          peer_mac: '00:11:22:33:44:55', local_mac: '66:77:88:99:aa:bb', reported_state: 'Forwarding', rssi: -52, rx_packets: '123', tx_packets: '456' }] }
    }
    if(path.startsWith('/api/v2/integer/history-index/ac-mesh/latest?'))return {
      site_id:41,launch_id:binding.launchId,device_id:21,address_id:23,role:'PRIMARY',operation:'AC_MESH_LINK',
      coverage:'LATEST_NATIVE_OBSERVED_OR_RAW_ONLY_COMMAND_NOT_LIVE_LINK_STATE',outcome:'OBSERVED',fact_count:1,
      evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',command:{site_id:41,device_id:21,address_id:23,historical_role:'PRIMARY',
        observed_address:'192.0.2.23',task_id:71,session_id:72,source_id:1,generation_id:2,origin:'NATIVE_CAPTURE',
        observation_semantics:'OBSERVATION_ONLY',received_ns:'1797897600123456789',terminal_at_ns:'1797897600123456789',raw_sha256:rawDigest,
        raw_receipt_sha256:'e'.repeat(64),original_receipt_sha256:'e'.repeat(64),observations:[{ordinal:1,device_clock:null,local_ap_name:'AP-1',peer_name:'LATEST-MR',peer_mac:'00:11:22:33:44:55',local_mac:'66:77:88:99:aa:bb',reported_link_state:'UP',rssi:-42,rx_packets:123,tx_packets:456}]}
    }
    if (path.startsWith('/api/v2/integer/history-index/ac-mesh?')) {
      const query=new URL(path,'http://localhost').searchParams
      const from_ns=query.get('from_ns')!,before_ns=query.get('before_ns')!
      const received_ns=String(BigInt(from_ns)+1n)
      const after=Number(query.get('after_task_id')||0),limit=Number(query.get('limit'))
      const all=Array.from({length:9},(_,i)=>51+i).filter(id=>id>after)
      const items=all.slice(0,limit).map(task_id=>({task_id,session_id:task_id+100,received_ns,source_id:1,generation_id:2,
        observed_address:'192.0.2.23',observations:[{ordinal:1,device_clock:null,local_ap_name:'AP-1',
          peer_name:'MR-'+task_id,peer_mac:'00:11:22:33:44:55',local_mac:'66:77:88:99:aa:bb',reported_link_state:'UP',
          rssi:-52,rx_packets:123,tx_packets:456}]}))
      const has_more=all.length>limit
      return {site_id:41,launch_id:binding.launchId,device_id:21,address_id:23,role:'PRIMARY',operation:'AC_MESH_LINK',
        from_ns,before_ns,evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',has_more,
        next_cursor:has_more?{received_ns,task_id:items.at(-1)!.task_id}:null,items}
    }
    if (path.startsWith('/api/v2/integer/collection-history?')) return {
      site_id: 41, launch_id: binding.launchId, operation: 'AC_MESH_LINK', device_id: 21, address_id: 23,
      evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [{ task_id: '51', session_id: '52', site_id: '41', operation: 'AC_MESH_LINK',
        source_id: null, generation_id: null, device_id: '21', address_id: '23', role: 'PRIMARY', observed_at_ns: '1797897600123456789',
        outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: 'b'.repeat(64), raw_file_id: 'c'.repeat(32), receipt_file_id: 'd'.repeat(32), raw_locator: 'ac_mesh_link/session-52/1.raw' }],
    }
    if (path.startsWith('/api/v2/integer/unattended/tasks?')) return unattended()
    if (path.startsWith('/api/v2/integer/unattended/tasks/'+liveTaskId+'/cancel?')) {
      if(pendingStop)return {site_id:41,launch_id:binding.launchId,task_id:liveTaskId,session_id:liveSessionId,operation:'AC_MESH_LINK',state:'RUNNING',drain:'DRAIN_PENDING'}
      taskState = 'CANCELLED'; cancelAvailable = false
      return { site_id: 41, launch_id: binding.launchId, task_id: liveTaskId, session_id: liveSessionId, operation: 'AC_MESH_LINK', state: 'CANCELLED', drain: 'DRAINED' }
    }
    throw new Error(`unexpected API path: ${path}`)
  })
  vi.stubGlobal('fetch', vi.fn(async () => new Response(rawPayload, { status: 200, headers: {
    'cache-control': 'no-store', 'x-netconsole-raw-receipt-sha256': 'b'.repeat(64), 'x-netconsole-raw-payload-sha256': rawDigest,
  } })))
  const wrapper = shallowMount(AcMeshLinkPage, { props: { nativeOnly: true }, global: { stubs: {
    ElButton: { props: ['disabled'], template: '<button :disabled="disabled"><slot /></button>' },
    ElInput: { template: '<input />' }, ElSelect: { props: ['modelValue'], template: '<div><slot /></div>' },
    ElOption: { props: ['label'], template: '<span>{{ label }}</span>' },
    NativeMeshLatestObservation:false,
    NcDataTable: { props: ['data'], template: '<div class="facts">{{ data[0].peer_name }} {{ data[0].received_time }}</div>' },
  } } })
  try {
    await flushPromises()
    const vm = wrapper.vm as unknown as { native: {
      selectController: (value: string) => Promise<void>; collect: () => Promise<void>; loadRaw: (item: unknown) => Promise<void>
      stopCurrentTask: () => Promise<void>; recoverCurrent: () => Promise<void>; canCollect: { value: boolean }; busy:{value:boolean}; collecting:{value:boolean};feedback:{value:string};taskError:{value:string}
      currentTask: { value: { taskId: string; individualCancelAvailable: boolean } | null }; historyItems: { value: unknown[] }; historyFacts:{value:{peer_name:string}[]}; historyPage:{value:number};historyError:{value:string};historyPreset:{value:string};historyStart:{value:string};historyEnd:{value:string};loadHistory:()=>Promise<void>;nextHistoryPage:()=>Promise<void>;previousHistoryPage:()=>Promise<void>
      rawEvidence: { value: { text: string } | null }; recoveryAvailable: { value: boolean }
    } }
    await vm.native.selectController('21')
    await flushPromises()
    expect(wrapper.text()).toContain('MR-2')
    expect(vm.native.historyFacts.value.map(row=>row.peer_name)).toEqual(Array.from({length:8},(_,i)=>'MR-'+(51+i)))
    const initialQuery=new URL(api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/history-index/ac-mesh?')).at(-1)![0],'http://localhost').searchParams
    await vm.native.nextHistoryPage()
    expect(vm.native.historyPage.value).toBe(1)
    expect(vm.native.historyFacts.value.map(row=>row.peer_name)).toEqual(['MR-59'])
    const nextQuery=new URL(api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/history-index/ac-mesh?')).at(-1)![0],'http://localhost').searchParams
    expect(nextQuery.get('after_ns')).toBe(String(BigInt(initialQuery.get('from_ns')!)+1n))
    expect(nextQuery.get('after_task_id')).toBe('58')
    expect(nextQuery.get('from_ns')).toBe(initialQuery.get('from_ns'))
    expect(nextQuery.get('before_ns')).toBe(initialQuery.get('before_ns'))
    await vm.native.previousHistoryPage()
    expect(vm.native.historyPage.value).toBe(0)
    expect(vm.native.historyFacts.value).toHaveLength(8)
    vm.native.historyPreset.value='custom'
    await vm.native.loadHistory()
    expect(vm.native.historyError.value).toContain('有效的历史时间范围')
    expect(vm.native.historyFacts.value).toHaveLength(0)
    vm.native.historyStart.value='2026-12-22T08:00';vm.native.historyEnd.value='2026-12-22T09:00'
    await vm.native.loadHistory()
    expect(vm.native.historyFacts.value).toHaveLength(8)
    await vm.native.nextHistoryPage()
    expect(vm.native.historyFacts.value.map(row=>row.peer_name)).toEqual(['MR-59'])
    let finishOld!:()=>void
    let oldSignal:AbortSignal|undefined
    const ordinaryApi=api.getMockImplementation()!
    api.mockImplementationOnce((path,options)=>new Promise(resolve=>{
      oldSignal=options?.signal??undefined
      finishOld=()=>{void ordinaryApi(path,options).then(resolve)}
    }))
    const stalePage=vm.native.previousHistoryPage()
    await flushPromises()
    vm.native.historyEnd.value='2026-12-22T10:00'
    expect(oldSignal?.aborted).toBe(true)
    finishOld();await stalePage;await flushPromises()
    expect(vm.native.historyFacts.value).toHaveLength(0)
    await vm.native.loadHistory()
    await vm.native.nextHistoryPage()
    expect(vm.native.historyFacts.value.map(row=>row.peer_name)).toEqual(['MR-59'])

    expect(wrapper.get('[data-testid="ac-mesh-current-task-evidence"]').text()).toContain(`Task 51 · Session 52 · RUNNING · Facts — · Raw receipt SHA-256 ${'b'.repeat(64)}`)
    expect(vm.native.canCollect.value).toBe(false)
    expect(wrapper.get('[data-testid="mesh-latest-summary"]').text()).toContain('1 条设备报告观测')
    const historyCallsBefore=api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/history-index/ac-mesh?')).length
    const callsBeforeRefresh = api.mock.calls.length
    await vi.advanceTimersByTimeAsync(10_000)
    await flushPromises()
    expect(api.mock.calls.length).toBeGreaterThan(callsBeforeRefresh)
    expect(api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/history-index/ac-mesh?')).length).toBe(historyCallsBefore)
    // The previous task is terminal. A new actual bridge call is still
    // pending when its independently persisted current Task appears.
    taskState='CANCELLED';cancelAvailable=false
    await vi.advanceTimersByTimeAsync(10_000);await flushPromises()
    expect(vm.native.canCollect.value).toBe(true)
    let finish!:(value:{status:'raw_only';task_id:string;session_id:string;fact_count:null;raw_receipt_sha256:string})=>void
    runtime.collect.mockReturnValueOnce(new Promise(resolve=>{finish=resolve}) as never)
    const pending=vm.native.collect()
    await flushPromises()
    expect(runtime.collect).toHaveBeenCalledWith({ operation: 'ac-mesh-link', deviceId: '21', addressId: '23' })
    expect(vm.native.collecting.value).toBe(true)
    expect(vm.native.busy.value).toBe(true)
    expect(vm.native.canCollect.value).toBe(false)
    liveTaskId=81;liveSessionId=82;taskState='RUNNING';cancelAvailable=true;pendingStop=true
    const historyBeforePoll=api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/history-index/ac-mesh?')).length
    await vi.advanceTimersByTimeAsync(1000);await flushPromises()
    expect(vm.native.currentTask.value?.taskId).toBe('81')
    expect(wrapper.get('[data-testid="ac-mesh-stop"]').attributes('disabled')).toBeUndefined()
    await vm.native.stopCurrentTask();await flushPromises()
    expect(api.mock.calls.some(([path,options])=>path.startsWith('/api/v2/integer/unattended/tasks/81/cancel?')&&path.includes('session_id=82')&&options?.method==='POST')).toBe(true)
    expect(vm.native.taskError.value).toBe('')
    expect(vm.native.feedback.value).toContain('仍在排空')
    expect(vm.native.collecting.value).toBe(true)
    expect(vm.native.busy.value).toBe(true)
    expect(vm.native.canCollect.value).toBe(false)
    expect(api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/history-index/ac-mesh?')).length).toBe(historyBeforePoll)
    taskState='RAW_ONLY';cancelAvailable=false;pendingStop=false
    finish({status:'raw_only',task_id:'81',session_id:'82',fact_count:null,raw_receipt_sha256:'b'.repeat(64)})
    await pending;await flushPromises()
    expect(vm.native.collecting.value).toBe(false)
    expect(vm.native.busy.value).toBe(false)
    const afterCollectPolls=api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/unattended/tasks?')).length
    await vi.advanceTimersByTimeAsync(1000);await flushPromises()
    expect(api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/unattended/tasks?')).length).toBe(afterCollectPolls)
    expect(vm.native.feedback.value).toContain('仅保留原始数据，未确认解析')
    expect(vm.native.historyItems.value).toHaveLength(1)
    await vm.native.loadRaw(vm.native.historyItems.value[0])
    expect(vm.native.rawEvidence.value?.text).toBe(rawText)
    runtime.collect.mockResolvedValue({ status: 'unconfirmed' } as never)
    await vm.native.collect()
    await flushPromises()
    expect(vm.native.recoveryAvailable.value).toBe(true)
    await vm.native.recoverCurrent()
    await flushPromises()
    expect(runtime.recover).toHaveBeenCalledWith({ operation: 'ac-mesh-link', deviceId: '21', addressId: '23' })
    expect(vm.native.recoveryAvailable.value).toBe(false)
  } finally { wrapper.unmount() }
})
