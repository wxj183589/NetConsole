// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setRendererFeaturesForTest, resetRendererFeaturesForTest } from '../../features'
import { setAppLocale } from '../../i18n/runtime'
import { clearSiteContext, setActiveSiteContext } from '../../stores/siteContext'
import QuickPingPage from './QuickPingPage.vue'
import { ElMessageBox } from 'element-plus'
import pageSource from './QuickPingPage.vue?raw'

const api = vi.hoisted(() => ({ list: vi.fn(), get: vi.fn(), start: vi.fn(), stop: vi.fn(), stopTarget: vi.fn(), samples: vi.fn() }))
const nativeApi = vi.hoisted(() => ({
  ready: vi.fn(), setup: vi.fn(), target: vi.fn(), devices: vi.fn(), device: vi.fn(), status: vi.fn(), start: vi.fn(), stop: vi.fn(), history: vi.fn(),
  batchStart: vi.fn(), batchStatus: vi.fn(), batchStop: vi.fn(), batchHistory: vi.fn(),
}))
const runtime = vi.hoisted(() => ({
  config: {} as { integerPersistentReadOnly?: { siteId: string; launchId: string } },
  listener: undefined as ((status: unknown) => void) | undefined,
}))
const fileDownload = vi.hoisted(() => ({ download: vi.fn() }))
vi.mock('../../api/groundUnattended', () => ({
  listGroundQuickPing: api.list, getGroundQuickPing: api.get,
  startGroundQuickPing: api.start, stopGroundQuickPing: api.stop, stopGroundQuickPingTarget: api.stopTarget,
  getGroundQuickPingSamples: api.samples,
}))
vi.mock('../../api/v2IntegerCatalog', async original => ({
  ...await original<typeof import('../../api/v2IntegerCatalog')>(),
  getIntegerRuntimeReady: nativeApi.ready,
  registerIntegerQuickPingLocalSource: nativeApi.setup,
  getIntegerQuickPingApprovedTarget: nativeApi.target,
  listIntegerCatalogDevices: nativeApi.devices,
  getIntegerCatalogDevice: nativeApi.device,
  getIntegerQuickPingStatus: nativeApi.status,
  startIntegerQuickPing: nativeApi.start,
  stopIntegerQuickPing: nativeApi.stop,
  getIntegerQuickPingHistory: nativeApi.history,
  startIntegerQuickPingBatch:nativeApi.batchStart, getIntegerQuickPingBatchStatus:nativeApi.batchStatus,
  stopIntegerQuickPingBatch:nativeApi.batchStop, getIntegerQuickPingBatchHistory:nativeApi.batchHistory,
}))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => runtime.config,
  downloadBackendResource: fileDownload.download,
  onPlatformRuntimeStatusChanged: (listener: (status: unknown) => void) => {
    runtime.listener = listener
    return () => { if (runtime.listener === listener) runtime.listener = undefined }
  },
}))

const stats = { sent: 2, received: 1, lost: 1, loss_rate_percent: 50, min_rtt_ms: 4, avg_rtt_ms: 4, max_rtt_ms: 4, jitter_ms: 0, current_consecutive_loss: 1, max_consecutive_loss: 1 }
const run = { run_id: 'run-1', state: 'RUNNING', targets: [], stats, target_stats: {}, recent_samples: [], started_at: '2026-01-01', ended_at: '', error: '' }
const completedRun = { ...run, state: 'COMPLETED', ended_at: '2026-01-01T00:10:00Z', targets: [{ target_ip: '192.0.2.1' }] }
const trains = [{ train_id: 't1', train_no: '001', endpoints: [{ endpoint: 'CT', mr_id: 'm1', mr_name: 'MR1', management_ip: '192.0.2.1', backup_management_ip: '192.0.2.2' }] }]
const statusRenderOptions = { global: { stubs: { ElTag: { template: '<span class="el-tag"><slot /></span>' } } } }
const nativeScope = { siteId: '41', launchId: 'a'.repeat(32) }
const nativeTarget = {
  model: 'netconsole-v2-integer', schema_version: 1, site_id: '41', launch_id: nativeScope.launchId,
  device_id: 11, address_id: 22, role: 'PRIMARY', address: '127.0.0.1',
  configuration: { packet_size: 64, probe_count: 3, interval_ms: 100, timeout_ms: 100 },
}
const nativeVerifiedFacts = [
  { probe_sequence: 0, received_at: '2026-12-22T05:00:00Z', outcome: 'REPLY', rtt_ms: 4 },
  { probe_sequence: 1, received_at: '2026-12-22T05:00:01Z', outcome: 'NO_REPLY', rtt_ms: null },
  { probe_sequence: 2, received_at: '2026-12-22T05:00:02Z', outcome: 'REPLY', rtt_ms: 5 },
]
const nativeVerifiedHistory = (facts = nativeVerifiedFacts) => ({
  model: 'netconsole-v2-integer', schema_version: 1,
  site_id: nativeScope.siteId, launch_id: nativeScope.launchId, task_id: 101, session_id: 202,
  target: { device_id: 11, address_id: 22, role: 'PRIMARY', approved_address: '127.0.0.1' },
  has_more: false, next_cursor: null, facts,
})
const nativeDetail = (deviceId: number, name: string) => ({
  launch_id: nativeScope.launchId, site_id: '41',
  device: { device_id: deviceId, name, kind: 'ac', org_id: null, retired: false },
  controller_id: null,
  addresses: { items: [
    { address_id: 22, role: 'PRIMARY', address: '127.0.0.1' },
    { address_id: 33, role: 'BACKUP', address: '127.0.0.2' },
  ], next_cursor: null, has_more: false },
  ports: { items: [], next_cursor: null, has_more: false },
})
const nativeDetailForScope = (scope: { siteId: string; launchId: string }, deviceId: number, name: string) => ({
  ...nativeDetail(deviceId, name), site_id: scope.siteId, launch_id: scope.launchId,
})

beforeEach(() => setRendererFeaturesForTest({ 'capability.ground_unattended.quick_ping': { visible: true, enabled: true } }))
afterEach(() => {
  vi.clearAllMocks(); vi.useRealTimers(); resetRendererFeaturesForTest(); setAppLocale('zh_CN')
  runtime.config = {}; runtime.listener = undefined; clearSiteContext()
})

describe('QuickPingPage', () => {
  function enableNative(): void {
    runtime.config = { integerPersistentReadOnly: nativeScope }
    setActiveSiteContext({ site_id: nativeScope.siteId, display_name: 'Synthetic site', revision: 'r1' })
    nativeApi.ready.mockResolvedValue({ site_id: nativeScope.siteId, launch_id: nativeScope.launchId, model: 'netconsole-v2-integer', schema_version: 1, status: 'ready' })
    nativeApi.target.mockResolvedValue(nativeTarget)
    nativeApi.devices.mockResolvedValue({ site_id: nativeScope.siteId, launch_id: nativeScope.launchId, items: [{ device_id: 11, name: 'AC-1', kind: 'ac', org_id: null, retired: false }], next_cursor: null, has_more: false })
    nativeApi.device.mockResolvedValue(nativeDetail(11, 'AC-1'))
    nativeApi.status.mockResolvedValue({ site_id: nativeScope.siteId, launch_id: nativeScope.launchId, status: 'ready' })
  }

  it('uses the mature selection and finite-result workflow without legacy task APIs', async () => {
    enableNative()
    nativeApi.start.mockResolvedValue({ site_id: nativeScope.siteId, launch_id: nativeScope.launchId, status: 'completed', task_id: 101, session_id: 202, completion_witness: 'PERSISTED' })
    nativeApi.history.mockResolvedValue(nativeVerifiedHistory(nativeVerifiedFacts.map(fact => ({ ...fact, raw_receipt_sha256: 'a'.repeat(64) }))))
    fileDownload.download.mockResolvedValue({ status: 'saved' })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      nativeMode: boolean; nativeAddressId: string; nativeCanStart: boolean; nativeState: string; nativeLoading: boolean; nativeHistoryState: string; nativeTaskId: string; nativeSessionId: string; nativeScope: {siteId:string;launchId:string}; currentNativeScope: () => {siteId:string;launchId:string}|undefined; startNative: () => Promise<void>; saveNativeRaw: (fact: unknown) => Promise<void>; nativeFacts: unknown[]; nativeHistoryRange: Date[]
    }
    expect(vm.nativeMode).toBe(true)
    expect(wrapper.text()).toContain('3 次探测')
    expect(wrapper.text()).toContain('包大小 64 字节')
    expect(vm.nativeCanStart).toBe(true)
    vm.nativeAddressId = '33'
    await flushPromises()
    expect(vm.nativeCanStart).toBe(false)
    vm.nativeAddressId = '22'
    await vm.startNative()
    expect(nativeApi.start).toHaveBeenCalledWith(nativeScope.siteId, nativeScope.launchId, expect.any(AbortSignal))
    expect(nativeApi.history).toHaveBeenCalledWith(
      nativeScope.siteId, nativeScope.launchId, '101', '202', expect.objectContaining({ limit: 3 }),
    )
    expect(vm.nativeFacts).toHaveLength(3)
    expect((vm.nativeFacts[0] as { raw_receipt_sha256?: string }).raw_receipt_sha256).toBe('a'.repeat(64))
    expect([vm.nativeState, vm.nativeLoading, vm.nativeHistoryState, vm.nativeTaskId, vm.nativeSessionId]).toEqual(['已完成', false, 'verified', '101', '202'])
    expect(vm.currentNativeScope()).toEqual(nativeScope)
    expect(wrapper.get('[data-testid="native-quick-ping-facts"]').text()).toContain('第 1 次')
    expect(wrapper.get('[data-testid="native-quick-ping-facts"]').text()).toContain('成功')
    expect(wrapper.get('[data-testid="native-quick-ping-facts"]').text()).toContain('未收到回复')
    expect(wrapper.get('[data-testid="native-quick-ping-facts"]').text()).toContain('2026-12-22T05:00:01Z')
    await wrapper.get('[data-testid="native-quick-ping-raw-0"]').trigger('click')
    expect(fileDownload.download).toHaveBeenCalledExactlyOnceWith({
      apiPath: '/api/v2/integer/quick-ping/history/101/raw',
      query: { site_id: nativeScope.siteId, launch_id: nativeScope.launchId, session_id: '202', probe_sequence: '0', receipt_sha256: 'a'.repeat(64) },
      suggestedName: 'NetConsole-V2-Quick-Ping-101-probe-1.raw',
    })
    expect(wrapper.get('[data-testid="native-quick-ping-raw-status"]').text()).toContain('已校验并保存')
    vm.nativeHistoryRange = [new Date('2026-12-22T05:00:00Z'), new Date('2026-12-22T05:30:00Z')]
    await flushPromises()
    expect(nativeApi.history).toHaveBeenLastCalledWith(
      nativeScope.siteId, nativeScope.launchId, '101', '202', expect.objectContaining({
        receivedFrom: '2026-12-22T05:00:00.000Z', receivedBefore: '2026-12-22T05:30:00.000Z',
      }),
    )
    expect(api.start).not.toHaveBeenCalled()
    expect(api.list).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['direct', 'batch'])('replays only the verified deadline Raw in the %s result', async (entry) => {
    enableNative()
    const batch = entry === 'batch'
    nativeApi.ready.mockResolvedValue({ ...nativeTarget, status: 'ready', quick_ping_runtime_admission: true,
      quick_ping_batch_supported: batch, quick_ping_batch_admission: batch })
    if (batch) {
      nativeApi.batchStatus.mockResolvedValue({ ...nativeTarget, status: 'partial', batch_sequence: 1, drain_unconfirmed: false,
        items: [{ device_id: 11, address_id: 22, role: 'PRIMARY', address: '127.0.0.1', state: 'FAILED',
          persisted_state: 'FAILED', admission: 'DURABLY_ADMITTED', task_id: 101, session_id: 202,
          reason: 'QUICK_PING_NATIVE_DEADLINE', raw_records: 1, facts: null, raw_receipt_sha256: null }] })
    } else {
      nativeApi.status.mockResolvedValue({ ...nativeTarget, status: 'failed', reason: 'QUICK_PING_NATIVE_DEADLINE',
        task_id: 101, session_id: 202, raw_records: 1, drain_unconfirmed: false })
    }
    const digest = 'b'.repeat(64)
    const history = { ...nativeVerifiedHistory([]), evidence: 'ENROLLED_TASKS_RAW_DEADLINE_RECONCILED',
      reason: 'QUICK_PING_NATIVE_DEADLINE', raw_receipts: [{ sequence: 0, received_at: '2026-12-22T05:00:00Z', receipt_sha256: digest }] }
    const historyApi = batch ? nativeApi.batchHistory : nativeApi.history
    historyApi.mockResolvedValueOnce({ ...history, facts: nativeVerifiedFacts }).mockResolvedValueOnce(history)
    fileDownload.download.mockResolvedValueOnce({ status: 'saved' })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    try {
      await flushPromises()
      const read = batch ? 'native-batch-history' : 'native-quick-ping-history-retry'
      const save = batch ? 'native-batch-quick-ping-raw-0' : 'native-quick-ping-raw-0'
      await wrapper.get('[data-testid="' + read + '"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-testid="' + save + '"]').exists()).toBe(false)
      await wrapper.get('[data-testid="' + read + '"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-testid="native-quick-ping-facts"]').exists()).toBe(false)
      expect(fileDownload.download).not.toHaveBeenCalled()
      await wrapper.get('[data-testid="' + save + '"]').trigger('click')
      expect(fileDownload.download).toHaveBeenCalledExactlyOnceWith({
        apiPath: '/api/v2/integer/quick-ping/history/101/raw',
        query: { site_id: nativeScope.siteId, launch_id: nativeScope.launchId, session_id: '202', probe_sequence: '0', receipt_sha256: digest },
        suggestedName: 'NetConsole-V2-Quick-Ping-101-probe-1.raw',
      })
    } finally {
      wrapper.unmount()
    }
  })

  it('admits the actual selected primary/backup target in a normal enrolled runtime without a manual per-task grant', async () => {
    enableNative()
    nativeApi.ready.mockResolvedValue({ ...nativeTarget, status: 'ready', quick_ping_runtime_admission: true })
    const backup = { ...nativeTarget, address_id: 33, role: 'BACKUP', address: '127.0.0.2' }
    nativeApi.target.mockResolvedValue(backup)
    nativeApi.start.mockResolvedValue({ ...nativeTarget, status: 'completed', task_id: 101, session_id: 202, completion_witness: 'PERSISTED' })
    nativeApi.history.mockResolvedValue({ ...nativeVerifiedHistory(), target: { device_id: 11, address_id: 33, role: 'BACKUP', approved_address: '127.0.0.2' } })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    try {
      await flushPromises()
      const vm = wrapper.vm as unknown as { nativeRuntimeAdmission: boolean; nativeState: string; nativeAddressId: string; nativeCanStart: boolean;
        nativeFacts: unknown[]; loadNativeDevice: (id:string) => Promise<void>; startNative: () => Promise<void> }
      expect(vm.nativeRuntimeAdmission).toBe(true)
      expect(vm.nativeState).toBe('未开始')
      expect(nativeApi.target).not.toHaveBeenCalled()  // before the actual user selection
      expect(vm.nativeCanStart).toBe(false)
      await vm.loadNativeDevice('11')
      vm.nativeAddressId = '33'; await flushPromises()
      expect(nativeApi.target).toHaveBeenCalledExactlyOnceWith(nativeScope.siteId, nativeScope.launchId, expect.any(AbortSignal), { deviceId: '11', addressId: '33' })
      expect(vm.nativeCanStart).toBe(true)
      await vm.startNative()
      expect(nativeApi.start).toHaveBeenCalledExactlyOnceWith(nativeScope.siteId, nativeScope.launchId, expect.any(AbortSignal), { deviceId: '11', addressId: '33' })
      expect(nativeApi.target).toHaveBeenLastCalledWith(nativeScope.siteId, nativeScope.launchId, expect.any(AbortSignal))
      expect(vm.nativeState).toBe('已完成')
      expect(vm.nativeFacts).toHaveLength(3)
      expect(vm.nativeCanStart).toBe(false)
      expect(api.start).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('runs two selected addresses, retries only the failed row and discards a late failure after a new batch',async()=>{
    enableNative()
    nativeApi.ready.mockResolvedValue({...nativeTarget,status:'ready',quick_ping_runtime_admission:true,quick_ping_batch_supported:true,quick_ping_batch_admission:true})
    const base={model:'netconsole-v2-integer',schema_version:1,site_id:nativeScope.siteId,launch_id:nativeScope.launchId,drain_unconfirmed:false}
    nativeApi.batchStatus.mockResolvedValue({...base,status:'ready',batch_sequence:0,items:[]})
    const backup={...nativeTarget,address_id:33,role:'BACKUP',address:'127.0.0.2'}
    nativeApi.target.mockImplementation((_site,_launch,_signal,selection)=>Promise.resolve(selection?.addressId==='33'?backup:nativeTarget))
    const item=(target:typeof nativeTarget,task:number,session:number)=>({
      device_id:target.device_id,address_id:target.address_id,role:target.role,address:target.address,state:'COMPLETED',
      admission:'DURABLY_ADMITTED',task_id:task,session_id:session,persisted_state:'COMPLETED',facts:3,raw_records:4,raw_receipt_sha256:`${task}`.padStart(64,'a'),reason:null,
    })
    const one=item(nativeTarget,101,201),two=item(backup,102,202)
    nativeApi.batchStart.mockResolvedValue({...base,status:'completed',batch_sequence:1,items:[one,two]})
    const receipts = ['a', 'b', 'c'].map(value => value.repeat(64))
    const facts = nativeVerifiedFacts.map((fact, index) => ({ ...fact, raw_receipt_sha256: receipts[index] }))
    nativeApi.batchHistory.mockResolvedValue({...nativeVerifiedHistory(facts),task_id:102,session_id:202,
      target:{device_id:11,address_id:33,role:'BACKUP',approved_address:'127.0.0.2'}})
    const wrapper=shallowMount(QuickPingPage,{props:{trains:[],active:true},
      global:{stubs:{ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot /></button>'}}}})
    try {
      await flushPromises()
      const vm=wrapper.vm as unknown as {nativeAddressId:string;loadNativeDevice:(id:string)=>Promise<void>;
        addNativeBatchTarget:()=>void;startNativeBatch:()=>Promise<void>;nativeError:string;
        batchSelections:unknown[];batchCanStart:boolean}
      await vm.loadNativeDevice('11')
      vm.nativeAddressId='22';await flushPromises();vm.addNativeBatchTarget();vm.addNativeBatchTarget()
      vm.nativeAddressId='33';await flushPromises();vm.addNativeBatchTarget()
      expect(vm.batchSelections).toHaveLength(2);expect(vm.batchCanStart).toBe(true)
      await vm.startNativeBatch()
      expect(nativeApi.batchStart).toHaveBeenCalledExactlyOnceWith(nativeScope.siteId,nativeScope.launchId,[
        {deviceId:'11',addressId:'22'},{deviceId:'11',addressId:'33'},
      ],expect.any(AbortSignal),expect.stringMatching(/^[0-9a-f]{32}$/))
      expect(wrapper.get('[data-testid="native-batch-results"]').text()).toContain('127.0.0.2')
      expect(wrapper.get('[data-testid="native-batch-results"]').text()).toContain('Task 101')
      expect(wrapper.get('[data-testid="native-batch-results"]').text()).toContain('Session 202')
      expect(wrapper.get('[data-testid="native-batch-results"]').text()).toContain(`Raw ${'102'.padStart(64,'a')}`)
      const rows=()=>wrapper.get('[data-testid="native-batch-results"]').findAll('tbody tr')
      const action=(index:number)=>rows()[index]!.get('[data-testid="native-batch-history"]')
      const error='[data-testid="native-batch-history-error"]'
      vm.nativeError='已有操作提示'
      nativeApi.batchHistory.mockRejectedValueOnce(new Error('archive unavailable'))
      await action(1).trigger('click');await flushPromises()
      expect(rows()[0]!.find(error).exists()).toBe(false)
      expect(rows()[1]!.get(error).text()).toContain('此地址的检测结果暂未确认')
      expect(action(1).text()).toBe('重试')
      expect(vm.nativeError).toBe('已有操作提示')
      expect(wrapper.find('[data-testid="native-batch-history-result"]').exists()).toBe(false)
      await action(1).trigger('click');await flushPromises()
      expect(nativeApi.batchHistory.mock.calls.map(args=>args.slice(0,4))).toEqual([
        [nativeScope.siteId,nativeScope.launchId,'102','202'],[nativeScope.siteId,nativeScope.launchId,'102','202'],
      ])
      expect(wrapper.find(error).exists()).toBe(false)
      expect(wrapper.get('[data-testid="native-batch-history-result"]').text()).toContain('第 3 次')
      const save = wrapper.get('[data-testid="native-batch-quick-ping-raw-1"]')
      const saveNotice = '[data-testid="native-batch-quick-ping-raw-status"]'
      fileDownload.download.mockResolvedValueOnce({ status: 'cancelled' }).mockResolvedValueOnce({ status: 'saved' })
      await save.trigger('click'); await flushPromises()
      const request = {
        apiPath: '/api/v2/integer/quick-ping/history/102/raw',
        query: { site_id: nativeScope.siteId, launch_id: nativeScope.launchId, session_id: '202', probe_sequence: '1', receipt_sha256: receipts[1] },
        suggestedName: 'NetConsole-V2-Quick-Ping-102-probe-2.raw',
      }
      expect(fileDownload.download).toHaveBeenCalledExactlyOnceWith(request)
      expect(wrapper.get(saveNotice).text()).toBe('已取消保存探测 Raw')
      await save.trigger('click'); await flushPromises()
      expect(fileDownload.download).toHaveBeenLastCalledWith(request)
      expect(wrapper.get(saveNotice).text()).toBe('已校验并保存所选探测 Raw')

      let finishSave!: (result: { status: 'saved' }) => void
      fileDownload.download.mockImplementationOnce(() => new Promise(resolve => { finishSave = resolve }))
      await save.trigger('click')
      let rejectOld!:(error:Error)=>void
      nativeApi.batchHistory.mockImplementationOnce(()=>new Promise((_resolve,reject)=>{rejectOld=reject}))
      await action(1).trigger('click')
      const signal=nativeApi.batchHistory.mock.calls[2]![4] as AbortSignal
      nativeApi.batchStart.mockResolvedValueOnce({...base,status:'completed',batch_sequence:2,items:[one,two]})
      await vm.startNativeBatch();await flushPromises()
      expect(signal.aborted).toBe(true)
      rejectOld(new Error('late error')); finishSave({ status: 'saved' }); await flushPromises()
      expect(wrapper.find(error).exists()).toBe(false)
      expect(wrapper.find(saveNotice).exists()).toBe(false)
      expect(action(1).text()).toBe('查看结果')
      expect(wrapper.find('[data-testid="native-batch-history-result"]').exists()).toBe(false)
      expect(api.start).not.toHaveBeenCalled();expect(nativeApi.start).not.toHaveBeenCalled()
    }finally{wrapper.unmount()}
  })

  it('allows a completed row to show verified Facts while other batch targets are still running',async()=>{
    enableNative()
    nativeApi.ready.mockResolvedValue({...nativeTarget,status:'ready',quick_ping_runtime_admission:true,quick_ping_batch_supported:true,quick_ping_batch_admission:true})
    const base={model:'netconsole-v2-integer',schema_version:1,site_id:nativeScope.siteId,launch_id:nativeScope.launchId,drain_unconfirmed:false}
    const first={device_id:11,address_id:22,role:'PRIMARY',address:'127.0.0.1',state:'COMPLETED',
      admission:'DURABLY_ADMITTED',task_id:101,session_id:202,persisted_state:'COMPLETED',facts:3,raw_records:4,raw_receipt_sha256:'a'.repeat(64),reason:null}
    const second={...first,device_id:12,address_id:33,role:'BACKUP',address:'127.0.0.2',state:'RUNNING',persisted_state:'DISPATCH_CLAIMED',task_id:102,session_id:203,facts:null,raw_records:null,raw_receipt_sha256:null}
    nativeApi.batchStatus.mockResolvedValue({...base,status:'running',batch_sequence:1,items:[first,second]})
    nativeApi.batchHistory.mockResolvedValue({...nativeVerifiedHistory(),task_id:101,session_id:202,target:{device_id:11,address_id:22,role:'PRIMARY',approved_address:'127.0.0.1'}})
    const wrapper=shallowMount(QuickPingPage,{props:{trains:[],active:true},global:{stubs:{ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot /></button>'}}}})
    try{
      await flushPromises()
      const actions=wrapper.get('[data-testid="native-batch-results"]').findAll('[data-testid="native-batch-history"]')
      expect(actions[0]!.attributes('disabled')).toBeUndefined()
      expect(actions[1]!.attributes('disabled')).toBeDefined()
      await actions[0]!.trigger('click');await flushPromises()
      expect(nativeApi.batchHistory).toHaveBeenCalledExactlyOnceWith(nativeScope.siteId,nativeScope.launchId,'101','202',expect.any(AbortSignal))
      expect(wrapper.get('[data-testid="native-batch-history-result"]').text()).toContain('第 3 次')
      expect(wrapper.get('[data-testid="native-batch-results"]').text()).toContain('检测中')
      expect(nativeApi.batchStop).not.toHaveBeenCalled()
    }finally{wrapper.unmount()}
  })

  it('explains actual resource rejection without exposing technical task identities',async()=>{
    enableNative()
    nativeApi.ready.mockResolvedValue({...nativeTarget,status:'ready',quick_ping_runtime_admission:true,quick_ping_batch_supported:true,quick_ping_batch_admission:true})
    nativeApi.batchStatus.mockResolvedValue({model:'netconsole-v2-integer',schema_version:1,site_id:nativeScope.siteId,
      launch_id:nativeScope.launchId,drain_unconfirmed:false,status:'partial',batch_sequence:1,items:[{
        device_id:11,address_id:22,role:null,address:null,state:'NOT_STARTED',admission:'RESOURCE_STOP',
        task_id:null,session_id:null,persisted_state:null,facts:null,raw_records:null,reason:'RESOURCE_CHANGED_BEFORE_DISPATCH',
      }]})
    const wrapper=shallowMount(QuickPingPage,{props:{trains:[],active:true}})
    try {
      await flushPromises()
      expect(wrapper.get('[data-testid="native-batch-results"]').text()).toContain('未启动：存储资源不足或未确认')
      expect(wrapper.get('[data-testid="native-batch-results"]').text()).not.toContain('RESOURCE_STOP')
      expect(nativeApi.start).not.toHaveBeenCalled()
    } finally {wrapper.unmount()}
  })

  it('requests early stop for the exact pending start without fabricating a terminal batch',async()=>{
    enableNative()
    nativeApi.ready.mockResolvedValue({...nativeTarget,status:'ready',quick_ping_runtime_admission:true,quick_ping_batch_supported:true,quick_ping_batch_admission:true})
    const base={model:'netconsole-v2-integer',schema_version:1,site_id:nativeScope.siteId,launch_id:nativeScope.launchId,drain_unconfirmed:false}
    const ready={...base,status:'ready',batch_sequence:0,items:[]}
    nativeApi.batchStatus.mockResolvedValue(ready)
    let finish!:(status:unknown)=>void
    nativeApi.batchStart.mockImplementation(()=>new Promise(resolve=>{finish=resolve}))
    nativeApi.batchStop.mockResolvedValue(ready)
    const wrapper=shallowMount(QuickPingPage,{props:{trains:[],active:true}})
    try {
      await flushPromises()
      const vm=wrapper.vm as unknown as {nativeAddressId:string;loadNativeDevice:(id:string)=>Promise<void>;
        addNativeBatchTarget:()=>void;startNativeBatch:()=>Promise<void>;stopNativeBatch:()=>Promise<void>;
        batchCanStop:boolean;batchCanStart:boolean;nativeError:string}
      await vm.loadNativeDevice('11')
      vm.nativeAddressId='22';await flushPromises();vm.addNativeBatchTarget()
      expect(vm.batchCanStart).toBe(true)
      const starting=vm.startNativeBatch()
      await flushPromises()
      expect(vm.batchCanStop).toBe(true)
      const token=nativeApi.batchStart.mock.calls[0]![4]
      expect(token).toMatch(/^[0-9a-f]{32}$/)
      await vm.stopNativeBatch()
      expect(nativeApi.batchStop).toHaveBeenCalledWith(nativeScope.siteId,nativeScope.launchId,undefined,{requestToken:token})
      expect(vm.nativeError).toContain('等待实际排空')
      expect(vm.batchCanStart).toBe(false)
      finish({...base,status:'cancelled',batch_sequence:1,items:[{device_id:11,address_id:22,state:'NOT_STARTED',admission:'NOT_SUBMITTED',
        task_id:null,session_id:null,persisted_state:null,facts:null,raw_records:null,reason:'STOPPED_BEFORE_ADMISSION'}]})
      await starting;await flushPromises()
      expect(vm.batchCanStop).toBe(false)
      expect(vm.nativeError).toBe('')
    }finally{wrapper.unmount()}
  })

  it('does not let a status poll started before stop overwrite the confirmed terminal batch',async()=>{
    vi.useFakeTimers()
    enableNative()
    nativeApi.ready.mockResolvedValue({...nativeTarget,status:'ready',quick_ping_runtime_admission:true,quick_ping_batch_supported:true,quick_ping_batch_admission:true})
    const base={model:'netconsole-v2-integer',schema_version:1,site_id:nativeScope.siteId,launch_id:nativeScope.launchId,drain_unconfirmed:false}
    const ready={...base,status:'ready',batch_sequence:0,items:[]}
    nativeApi.batchStatus.mockResolvedValueOnce(ready)
    let finishStart!:(status:unknown)=>void
    nativeApi.batchStart.mockImplementation(()=>new Promise(resolve=>{finishStart=resolve}))
    let finishStalePoll!:(status:unknown)=>void
    nativeApi.batchStatus.mockImplementationOnce(()=>new Promise(resolve=>{finishStalePoll=resolve}))
    nativeApi.batchStop.mockResolvedValue({...base,status:'cancelled',batch_sequence:1,items:[{device_id:11,address_id:22,role:'PRIMARY',address:'127.0.0.1',
      state:'CANCELLED',admission:'DURABLY_ADMITTED',task_id:101,session_id:202,persisted_state:'PREPARATION_ABANDONED',
      facts:0,raw_records:0,raw_receipt_sha256:null,reason:'OWNER_STOPPED'}]})
    const wrapper=shallowMount(QuickPingPage,{props:{trains:[],active:true}})
    try{
      await flushPromises()
      const vm=wrapper.vm as unknown as {nativeAddressId:string;loadNativeDevice:(id:string)=>Promise<void>;
        addNativeBatchTarget:()=>void;startNativeBatch:()=>Promise<void>;stopNativeBatch:()=>Promise<void>;
        batchResult:{status:string}}
      await vm.loadNativeDevice('11');vm.nativeAddressId='22';await flushPromises();vm.addNativeBatchTarget()
      const starting=vm.startNativeBatch();await flushPromises()
      await vi.advanceTimersByTimeAsync(300)
      expect(finishStalePoll).toBeTypeOf('function')
      await vm.stopNativeBatch()
      expect(vm.batchResult.status).toBe('cancelled')
      finishStalePoll({...base,status:'running',batch_sequence:1,items:[{device_id:11,address_id:22,role:'PRIMARY',address:'127.0.0.1',
        state:'RUNNING',admission:'DURABLY_ADMITTED',task_id:101,session_id:202,persisted_state:'DISPATCH_CLAIMED',
        facts:null,raw_records:null,raw_receipt_sha256:null,reason:null}]})
      await flushPromises()
      expect(vm.batchResult.status).toBe('cancelled')
      finishStart({...base,status:'cancelled',batch_sequence:1,items:[]})
      await starting
    }finally{wrapper.unmount()}
  })

  it.each([
    ['CANCELLED','DISPATCH_CLAIMED','OWNER_STOPPED','已停止，取消结果未确认'],
    ['FAILED_UNCONFIRMED','DISPATCH_CLAIMED','CANCELLATION_TASK_READBACK_UNCONFIRMED','已停止，取消结果未确认'],
    ['CANCELLED','PREPARATION_ABANDONED','OWNER_STOPPED','已取消'],
    ['CANCELLED','CANCELLED','OWNER_STOPPED','已取消'],
    ['FAILED','FAILED','QUICK_PING_NATIVE_DEADLINE','采集超时'],
  ])('renders owned batch stop %s with persisted state %s',async(state,persisted_state,reason,label)=>{
    enableNative()
    nativeApi.ready.mockResolvedValue({...nativeTarget,status:'ready',quick_ping_runtime_admission:false,quick_ping_batch_supported:true,quick_ping_batch_admission:false})
    const base={model:'netconsole-v2-integer',schema_version:1,site_id:nativeScope.siteId,launch_id:nativeScope.launchId,batch_sequence:1,drain_unconfirmed:false}
    const active={device_id:11,address_id:22,role:'PRIMARY',address:'127.0.0.1',state:'RUNNING',admission:'DURABLY_ADMITTED',
      task_id:101,session_id:201,persisted_state:null,facts:null,raw_records:null,reason:null}
    const later={device_id:11,address_id:33,role:null,address:null,state:'NOT_STARTED',admission:'NOT_SUBMITTED',
      task_id:null,session_id:null,persisted_state:null,facts:null,raw_records:null,reason:'WAITING_FOR_SHARED_SLOT'}
    nativeApi.batchStatus.mockResolvedValue({...base,status:'running',items:[active,later]})
    nativeApi.batchStop.mockResolvedValue({...base,status:state==='FAILED'?'partial':'cancelled',items:[
      {...active,state,persisted_state,raw_records:persisted_state==='PREPARATION_ABANDONED'?0:1,reason},
      {...later,reason:'STOPPED_BEFORE_ADMISSION'},
    ]})
    const wrapper=shallowMount(QuickPingPage,{props:{trains:[],active:true}})
    try{
      await flushPromises()
      const vm=wrapper.vm as unknown as {batchCanStop:boolean;stopNativeBatch:()=>Promise<void>}
      expect(wrapper.get('[data-testid="native-batch-results"]').text()).toContain('等待共享采集资源（尚未接纳）')
      expect(vm.batchCanStop).toBe(true);await vm.stopNativeBatch()
      expect(nativeApi.batchStop).toHaveBeenCalledWith(nativeScope.siteId,nativeScope.launchId,undefined,{batchSequence:1})
      const results=wrapper.get('[data-testid="native-batch-results"]')
      expect(results.text()).toContain(label)
      if(persisted_state==='DISPATCH_CLAIMED') expect(results.text()).not.toContain('已取消')
      expect(wrapper.get('[data-testid="native-batch-results"]').text()).toContain('未启动')
      expect(nativeApi.stop).not.toHaveBeenCalled();expect(api.stop).not.toHaveBeenCalled()
    }finally{wrapper.unmount()}
  })

  it('initializes genuinely unused local provenance with explicit confirmation and fresh ready, without a collection', async () => {
    enableNative()
    nativeApi.ready.mockResolvedValueOnce({ ...nativeTarget, status: 'ready', quick_ping_local_source_setup: true })
      .mockResolvedValueOnce({ ...nativeTarget, status: 'ready', quick_ping_runtime_admission: true })
    const confirm = vi.spyOn(ElMessageBox, 'confirm').mockRejectedValueOnce('cancel').mockResolvedValueOnce('confirm' as never)
    nativeApi.setup.mockResolvedValue({ ...nativeTarget, status: 'registered' })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    try {
      await flushPromises()
      const vm = wrapper.vm as unknown as { nativeAddressId: string; nativeCanStart: boolean; nativeCanSetup: boolean; nativeLocalSourceSetup: boolean;
        loadNativeDevice: (id:string) => Promise<void>; setupNativeLocalSource: () => Promise<void> }
      expect(wrapper.find('[data-testid="native-quick-ping-source-setup"]').exists()).toBe(true)
      expect(nativeApi.target).not.toHaveBeenCalled()
      await vm.loadNativeDevice('11')
      vm.nativeAddressId = '22'; await flushPromises()
      expect(vm.nativeCanSetup).toBe(true)
      expect(vm.nativeCanStart).toBe(false)
      await vm.setupNativeLocalSource()
      expect(nativeApi.setup).not.toHaveBeenCalled()
      await vm.setupNativeLocalSource()
      expect(nativeApi.setup).toHaveBeenCalledExactlyOnceWith(nativeScope.siteId, nativeScope.launchId, {deviceId:'11',addressId:'22'}, expect.any(AbortSignal))
      expect(nativeApi.ready).toHaveBeenCalledTimes(2)
      expect(vm.nativeLocalSourceSetup).toBe(false)
      expect(vm.nativeCanStart).toBe(false) // user has yet to select and explicitly start
      expect(nativeApi.start).not.toHaveBeenCalled()
      expect(api.start).not.toHaveBeenCalled()
    } finally { confirm.mockRestore(); wrapper.unmount() }
  })

  it('never enables collection from failed provenance registration', async () => {
    enableNative()
    nativeApi.ready.mockResolvedValue({ ...nativeTarget, status: 'ready', quick_ping_local_source_setup: true })
    nativeApi.setup.mockRejectedValueOnce(new Error('source conflict'))
    const confirm = vi.spyOn(ElMessageBox, 'confirm').mockResolvedValueOnce('confirm' as never)
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    try {
      await flushPromises()
      const vm = wrapper.vm as unknown as { nativeAddressId: string; nativeCanStart: boolean; nativeLocalSourceSetup: boolean;
        loadNativeDevice: (id:string) => Promise<void>; setupNativeLocalSource: () => Promise<void>; startNative: () => Promise<void> }
      await vm.loadNativeDevice('11')
      vm.nativeAddressId = '22'; await flushPromises()
      await vm.setupNativeLocalSource()
      await vm.startNative()
      expect(vm.nativeLocalSourceSetup).toBe(true)
      expect(vm.nativeCanStart).toBe(false)
      expect(nativeApi.start).not.toHaveBeenCalled()
      expect(api.start).not.toHaveBeenCalled()
    } finally { confirm.mockRestore(); wrapper.unmount() }
  })

  it('allows an explicitly chosen second runtime detection only after exact terminal drain is read back', async () => {
    enableNative()
    nativeApi.ready.mockResolvedValue({ ...nativeTarget, status: 'ready', quick_ping_runtime_admission: true })
    const completed = { ...nativeTarget, status: 'completed', task_id: 101, session_id: 202, completion_witness: 'PERSISTED' }
    nativeApi.start.mockResolvedValueOnce(completed).mockResolvedValueOnce({ ...completed, task_id: 102, session_id: 203 })
    nativeApi.history.mockResolvedValueOnce(nativeVerifiedHistory()).mockResolvedValueOnce({ ...nativeVerifiedHistory(), task_id: 102, session_id: 203 })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    try {
      await flushPromises()
      const vm = wrapper.vm as unknown as { nativeAddressId: string; nativeCanStart: boolean; nativeState: string; nativeFacts: unknown[];
        loadNativeDevice: (id:string) => Promise<void>; startNative: () => Promise<void>; prepareNextNative: () => Promise<void> }
      await vm.loadNativeDevice('11')
      vm.nativeAddressId = '22'; await flushPromises()
      await vm.startNative()
      expect(vm.nativeFacts).toHaveLength(3)
      expect(wrapper.find('[data-testid="native-quick-ping-next"]').exists()).toBe(true)
      nativeApi.status.mockResolvedValueOnce({ ...completed, status: 'drain_unconfirmed', drain_unconfirmed: true })
      await vm.prepareNextNative()
      expect(vm.nativeFacts).toHaveLength(3)
      expect(vm.nativeCanStart).toBe(false)
      nativeApi.status.mockResolvedValueOnce(completed)
      await vm.prepareNextNative()
      expect(vm.nativeCanStart).toBe(true)
      expect(vm.nativeFacts).toEqual([])
      expect(nativeApi.start).toHaveBeenCalledTimes(1) // preparing isn't collecting
      await vm.startNative()
      expect(nativeApi.start).toHaveBeenCalledTimes(2)
      expect(nativeApi.history).toHaveBeenLastCalledWith(nativeScope.siteId, nativeScope.launchId, '102', '203', expect.objectContaining({ limit: 3 }))
      expect(vm.nativeState).toBe('已完成')
      expect(vm.nativeFacts).toHaveLength(3)
      expect(api.start).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('rejects stale/mismatched selection previews and never submits a task until the exact selected runtime target is verified', async () => {
    enableNative()
    nativeApi.ready.mockResolvedValue({ ...nativeTarget, status: 'ready', quick_ping_runtime_admission: true })
    let resolveOld!: (value: unknown) => void
    nativeApi.target.mockReturnValueOnce(new Promise(resolve => { resolveOld = resolve })).mockResolvedValueOnce(nativeTarget)
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    try {
      await flushPromises()
      const vm = wrapper.vm as unknown as { nativeAddressId: string; nativeCanStart: boolean; loadNativeDevice: (id:string) => Promise<void>; startNative: () => Promise<void> }
      await vm.loadNativeDevice('11')
      vm.nativeAddressId = '22'; await flushPromises()
      const old = nativeApi.target.mock.calls[0]?.[2] as AbortSignal
      vm.nativeAddressId = '33'; await flushPromises()
      expect(old.aborted).toBe(true)
      expect(vm.nativeCanStart).toBe(false) // response was for the wrong selected address
      resolveOld(nativeTarget); await flushPromises()
      expect(vm.nativeCanStart).toBe(false)
      await vm.startNative()
      expect(nativeApi.start).not.toHaveBeenCalled()
      expect(api.start).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('does not display facts if the runtime admitted target differs from the user-selected preview', async () => {
    enableNative()
    nativeApi.ready.mockResolvedValue({ ...nativeTarget, status: 'ready', quick_ping_runtime_admission: true })
    nativeApi.target.mockResolvedValueOnce(nativeTarget).mockResolvedValueOnce({ ...nativeTarget, address_id: 33, role: 'BACKUP', address: '127.0.0.2' })
    nativeApi.start.mockResolvedValue({ ...nativeTarget, status: 'completed', task_id: 101, session_id: 202, completion_witness: 'PERSISTED' })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    try {
      await flushPromises()
      const vm = wrapper.vm as unknown as { nativeAddressId: string; nativeCanStart: boolean; nativeState: string; nativeFacts: unknown[];
        loadNativeDevice: (id:string) => Promise<void>; startNative: () => Promise<void> }
      await vm.loadNativeDevice('11')
      vm.nativeAddressId = '22'; await flushPromises()
      expect(vm.nativeCanStart).toBe(true)
      await vm.startNative()
      expect(nativeApi.start).toHaveBeenCalledOnce()
      expect(nativeApi.history).not.toHaveBeenCalled()
      expect(vm.nativeFacts).toEqual([])
      expect(vm.nativeState).toBe('已完成，结果待确认')
      expect(vm.nativeCanStart).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('restores the exact admitted runtime target on page re-entry without a new preview or start', async () => {
    enableNative()
    nativeApi.ready.mockResolvedValue({ ...nativeTarget, status: 'ready', quick_ping_runtime_admission: true })
    nativeApi.status.mockResolvedValue({ ...nativeTarget, status: 'completed', task_id: 101, session_id: 202, completion_witness: 'PERSISTED' })
    nativeApi.history.mockResolvedValue(nativeVerifiedHistory())
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    try {
      await flushPromises()
      const vm = wrapper.vm as unknown as { nativeAddressId:string; nativeState:string; nativeFacts:unknown[]; nativeCanStart:boolean }
      expect(nativeApi.target).toHaveBeenCalledExactlyOnceWith(nativeScope.siteId, nativeScope.launchId, expect.any(AbortSignal))
      expect(vm.nativeAddressId).toBe('22')
      expect(vm.nativeState).toBe('已完成')
      expect(vm.nativeFacts).toHaveLength(3)
      expect(vm.nativeCanStart).toBe(false)
      expect(nativeApi.start).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('replays the exact completed address after a change and requires a current address for the next run', async () => {
    enableNative()
    nativeApi.ready.mockResolvedValue({ ...nativeTarget, status: 'ready', quick_ping_runtime_admission: true })
    nativeApi.status.mockResolvedValue({ ...nativeTarget, status: 'completed', task_id: 101, session_id: 202, completion_witness: 'PERSISTED' })
    const detail = nativeDetail(11, 'AC-1')
    const newAddress = { address_id: 44, role: 'PRIMARY', address: '127.0.0.3' }
    nativeApi.device.mockResolvedValue({ ...detail, addresses: { ...detail.addresses, items: [detail.addresses.items[1], newAddress] } })
    nativeApi.history.mockResolvedValue(nativeVerifiedHistory())
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    try {
      await flushPromises()
      const vm = wrapper.vm as unknown as { nativeState: string; nativeCanStart: boolean; nativeFacts: unknown[];
        nativeAddressId: string; prepareNextNative: () => Promise<void>; selectNativeAddress: (id: string) => void }
      expect(nativeApi.history).toHaveBeenCalledExactlyOnceWith(
        nativeScope.siteId, nativeScope.launchId, '101', '202', expect.objectContaining({ limit: 3 }),
      )
      expect(vm.nativeState).toBe('已完成')
      expect(vm.nativeFacts).toHaveLength(3)
      expect(wrapper.text()).toContain('已接纳目标 · 主用 · 127.0.0.1')
      expect(vm.nativeCanStart).toBe(false)

      await vm.prepareNextNative()
      vm.selectNativeAddress('22')
      expect(vm.nativeAddressId).toBe('')
      expect(vm.nativeCanStart).toBe(false)
      nativeApi.target.mockResolvedValue({ ...nativeTarget, ...newAddress })
      vm.selectNativeAddress('44')
      await flushPromises()
      expect(nativeApi.target).toHaveBeenLastCalledWith(nativeScope.siteId, nativeScope.launchId,
        expect.any(AbortSignal), { deviceId: '11', addressId: '44' })
      expect(vm.nativeCanStart).toBe(true)
      expect(nativeApi.start).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('restores a running native task from the V2 status caller after page re-entry', async () => {
    enableNative()
    nativeApi.status.mockResolvedValue({
      site_id: nativeScope.siteId, launch_id: nativeScope.launchId, status: 'running', task_id: 101, session_id: 202,
    })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      nativeState: string; nativeTaskId: string; nativeSessionId: string; nativeCanStart: boolean; nativeCanStop: boolean; nativeFacts: unknown[]
    }
    expect(nativeApi.status).toHaveBeenCalledWith(nativeScope.siteId, nativeScope.launchId, expect.any(AbortSignal))
    expect(vm.nativeState).toBe('检测中')
    expect(vm.nativeTaskId).toBe('101')
    expect(vm.nativeSessionId).toBe('202')
    expect(vm.nativeCanStart).toBe(false)
    expect(vm.nativeCanStop).toBe(true)
    expect(vm.nativeFacts).toEqual([])
    expect(nativeApi.history).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('restores completed native facts through the same V2 History mapping', async () => {
    enableNative()
    nativeApi.status.mockResolvedValue({
      site_id: nativeScope.siteId, launch_id: nativeScope.launchId, status: 'completed', task_id: 101, session_id: 202,
      completion_witness: 'PERSISTED',
    })
    nativeApi.history.mockResolvedValue(nativeVerifiedHistory())
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    await flushPromises()
    const vm = wrapper.vm as unknown as { nativeState: string; nativeFacts: unknown[] }
    expect(vm.nativeState).toBe('已完成')
    expect(vm.nativeFacts).toHaveLength(3)
    expect(nativeApi.history).toHaveBeenCalledWith(
      nativeScope.siteId, nativeScope.launchId, '101', '202', expect.objectContaining({ limit: 3 }),
    )
    wrapper.unmount()
  })

  it.each([
    { target: { ...nativeVerifiedHistory().target, role: 'BACKUP' } },
    { target: { ...nativeVerifiedHistory().target, approved_address: '127.0.0.2' } },
    { target: undefined },
    { facts: nativeVerifiedFacts.slice(0, 2) },
    { facts: [nativeVerifiedFacts[0], nativeVerifiedFacts[0], nativeVerifiedFacts[2]] },
    { facts: [{ ...nativeVerifiedFacts[0], received_at: '2026-02-30T05:00:00Z' }, ...nativeVerifiedFacts.slice(1)] },
    { facts: [nativeVerifiedFacts[0], { ...nativeVerifiedFacts[1], rtt_ms: 0 }, nativeVerifiedFacts[2]] },
    { has_more: true, next_cursor: 1 },
  ])('rejects mismatched or incomplete current-run Quick Ping evidence: %j', async patch => {
    enableNative()
    nativeApi.status.mockResolvedValue({
      site_id: nativeScope.siteId, launch_id: nativeScope.launchId, status: 'completed', task_id: 101, session_id: 202, completion_witness: 'PERSISTED',
    })
    nativeApi.history.mockResolvedValue({ ...nativeVerifiedHistory(), ...patch })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    await flushPromises()
    const vm = wrapper.vm as unknown as { nativeState: string; nativeFacts: unknown[]; nativeHistoryState: string; nativeSelectionLocked: boolean }
    expect(vm.nativeState).toBe('已完成，结果待确认')
    expect(vm.nativeHistoryState).toBe('failed')
    expect(vm.nativeSelectionLocked).toBe(true)
    expect(vm.nativeFacts).toEqual([])
    expect(wrapper.find('[data-testid="native-quick-ping-facts"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('当前历史事实尚未确认')
    expect(wrapper.text()).not.toContain('当前时间范围没有已保存探测事实')
    wrapper.unmount()
  })

  it('keeps a real verified empty range distinct from malformed/out-of-range facts and stale responses', async () => {
    enableNative()
    nativeApi.status.mockResolvedValue({
      site_id: nativeScope.siteId, launch_id: nativeScope.launchId, status: 'completed', task_id: 101, session_id: 202, completion_witness: 'PERSISTED',
    })
    nativeApi.history.mockResolvedValue(nativeVerifiedHistory())
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    await flushPromises()
    const vm = wrapper.vm as unknown as { nativeFacts: unknown[]; nativeHistoryRange: Date[] | null; nativeHistoryState: string; nativeSelectionLocked: boolean }
    expect(vm.nativeFacts).toHaveLength(3)
    expect(vm.nativeSelectionLocked).toBe(true)
    let release!: (value: unknown) => void
    nativeApi.history.mockReturnValueOnce(new Promise(resolve => { release = resolve }))
    vm.nativeHistoryRange = [new Date('2026-12-22T05:00:00Z'), new Date('2026-12-22T05:00:01Z')]; await flushPromises()
    expect(vm.nativeHistoryState).toBe('loading')
    expect(vm.nativeFacts).toEqual([])
    nativeApi.history.mockResolvedValueOnce(nativeVerifiedHistory([]))
    vm.nativeHistoryRange = [new Date('2026-12-22T06:00:00Z'), new Date('2026-12-22T06:00:01Z')]; await flushPromises()
    expect(vm.nativeHistoryState).toBe('verified')
    expect(vm.nativeFacts).toEqual([])
    expect(wrapper.text()).toContain('当前时间范围没有已保存探测事实')
    release(nativeVerifiedHistory(nativeVerifiedFacts.slice(0, 1))); await flushPromises()
    expect(vm.nativeFacts).toEqual([])
    nativeApi.history.mockResolvedValueOnce(nativeVerifiedHistory(nativeVerifiedFacts.slice(1, 2)))
    vm.nativeHistoryRange = [new Date('2026-12-22T05:00:00Z'), new Date('2026-12-22T05:00:01Z')]; await flushPromises()
    expect(vm.nativeHistoryState).toBe('failed')  // sample exactly at excluded endpoint
    expect(wrapper.text()).not.toContain('当前时间范围没有已保存探测事实')
    vm.nativeHistoryRange = null; await flushPromises()
    expect(vm.nativeHistoryState).toBe('verified')
    expect(vm.nativeFacts).toHaveLength(3)
    wrapper.unmount()
  })

  it.each(['PERSISTED', 'UNCONFIRMED'])('retries only the approved History without manufacturing completion evidence (%s)', async completion_witness => {
    enableNative()
    nativeApi.status.mockResolvedValue({
      site_id: nativeScope.siteId, launch_id: nativeScope.launchId, status: 'completed', task_id: 101, session_id: 202, completion_witness,
    })
    nativeApi.history.mockRejectedValueOnce(new Error('temporary readback failure')).mockResolvedValue(nativeVerifiedHistory())
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true },
      global: { stubs: { ElButton: { props: ['disabled'], emits: ['click'], template: `<button :disabled="disabled" @click="$emit('click')"><slot /></button>` } } } })
    try {
      await flushPromises()
      const vm = wrapper.vm as unknown as { nativeState: string; nativeFacts: unknown[]; nativeHistoryState: string; retryNativeHistory: () => Promise<void> }
      expect(vm.nativeState).toBe('已完成，结果待确认')
      const retry = wrapper.get('[data-testid="native-quick-ping-history-retry"]')
      expect(retry.text()).toContain('重试读取结果')
      await retry.trigger('click'); await flushPromises()
      expect(vm.nativeHistoryState).toBe('verified')
      expect(vm.nativeFacts).toHaveLength(3)
      expect(vm.nativeState).toBe(completion_witness === 'PERSISTED' ? '已完成' : '已完成，结果待确认')
      expect(nativeApi.history).toHaveBeenCalledTimes(2)
      expect(nativeApi.start).not.toHaveBeenCalled()
      expect(nativeApi.stop).not.toHaveBeenCalled()
      runtime.config = { integerPersistentReadOnly: { ...nativeScope, launchId: 'c'.repeat(32) } }
      await vm.retryNativeHistory()
      expect(nativeApi.history).toHaveBeenCalledTimes(2)
      expect(api.start).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('stops through the native owner and keeps the start request alive until cancellation is confirmed', async () => {
    enableNative()
    let resolveStart!: (value: unknown) => void
    nativeApi.start.mockReturnValue(new Promise(resolve => { resolveStart = resolve }))
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    await flushPromises()
    const vm = wrapper.vm as unknown as { startNative: () => Promise<void>; stopNative: () => Promise<void>; nativeCanStop: boolean; nativeState: string }
    const start = vm.startNative()
    await flushPromises()
    expect(vm.nativeCanStop).toBe(true)
    nativeApi.stop.mockResolvedValue({ site_id: nativeScope.siteId, launch_id: nativeScope.launchId, status: 'cancelled', facts: 0, raw_records: 2 })
    await vm.stopNative()
    expect(nativeApi.stop).toHaveBeenCalledWith(nativeScope.siteId, nativeScope.launchId, expect.any(AbortSignal))
    expect(vm.nativeState).toBe('已取消')
    resolveStart({ site_id: nativeScope.siteId, launch_id: nativeScope.launchId, status: 'cancelled', facts: 0, raw_records: 2 })
    await start
    wrapper.unmount()
  })

  it('reads completed Facts when stop wins a completion race', async () => {
    enableNative()
    let resolveStart!: (value: unknown) => void
    nativeApi.start.mockReturnValue(new Promise(resolve => { resolveStart = resolve }))
    nativeApi.stop.mockResolvedValue({
      site_id: nativeScope.siteId, launch_id: nativeScope.launchId, status: 'completed',
      task_id: 101, session_id: 202, facts: 3, raw_records: 4, completion_witness: 'PERSISTED',
    })
    nativeApi.history.mockResolvedValue(nativeVerifiedHistory())
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      startNative: () => Promise<void>; stopNative: () => Promise<void>; nativeState: string
      nativeTaskId: string; nativeSessionId: string; nativeFacts: unknown[]
    }
    const start = vm.startNative()
    await flushPromises()
    await vm.stopNative()
    expect(vm.nativeState).toBe('已完成')
    expect(vm.nativeTaskId).toBe('101')
    expect(vm.nativeSessionId).toBe('202')
    expect(nativeApi.history).toHaveBeenCalledWith(
      nativeScope.siteId, nativeScope.launchId, '101', '202', expect.objectContaining({ limit: 3 }),
    )
    expect(vm.nativeFacts).toHaveLength(3)
    resolveStart({ site_id: nativeScope.siteId, launch_id: nativeScope.launchId, status: 'completed', task_id: 101, session_id: 202, completion_witness: 'PERSISTED' })
    await start
    wrapper.unmount()
  })

  it('keeps the mature native route closed when Host approval is rejected', async () => {
    enableNative()
    nativeApi.target.mockRejectedValue(new Error('operator approval required'))
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    await flushPromises()
    const vm = wrapper.vm as unknown as { nativeState: string; nativeError: string; nativeCanStart: boolean; nativeCanStop: boolean }
    expect(vm.nativeState).toBe('暂不可用')
    expect(vm.nativeError).toBe('当前工作区尚未授权快速检测。')
    expect(vm.nativeCanStart).toBe(false)
    expect(vm.nativeCanStop).toBe(false)
    expect(nativeApi.start).not.toHaveBeenCalled()
    expect(nativeApi.history).not.toHaveBeenCalled()
    expect(api.start).not.toHaveBeenCalled()
    expect(api.list).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('can retry an unconfirmed stop, preserves completion witness uncertainty, and rejects a stale start failure', async () => {
    enableNative()
    let failStart!: (cause: unknown) => void
    nativeApi.start.mockReturnValue(new Promise((_resolve, reject) => { failStart = reject }))
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    await flushPromises()
    const vm = wrapper.vm as unknown as { startNative: () => Promise<void>; stopNative: () => Promise<void>; nativeState: string; nativeCanStop: boolean; nativeCanStart: boolean }
    const start = vm.startNative()
    await flushPromises()
    nativeApi.stop.mockRejectedValueOnce(new Error('Quick Ping drain is not confirmed'))
    await vm.stopNative()
    expect(vm.nativeState).toBe('停止未确认')
    expect(vm.nativeCanStop).toBe(true)
    expect(vm.nativeCanStart).toBe(false)
    nativeApi.stop.mockResolvedValueOnce({ site_id: nativeScope.siteId, launch_id: nativeScope.launchId,
      status: 'completed', task_id: 101, session_id: 202, completion_witness: 'UNCONFIRMED' })
    nativeApi.history.mockResolvedValue(nativeVerifiedHistory())
    await vm.stopNative()
    expect(nativeApi.stop).toHaveBeenCalledTimes(2)
    expect(vm.nativeState).toBe('已完成，结果待确认')
    expect(vm.nativeCanStop).toBe(false)
    failStart(new Error('delayed start transport failure'))
    await start
    expect(vm.nativeState).toBe('已完成，结果待确认')
    expect(nativeApi.start).toHaveBeenCalledOnce()
    wrapper.unmount()
  })

  it.each([false, true])('discards an old launch start/stop reply across a live site change (stop=%s)', async doStop => {
    enableNative()
    let resolveStart!: (value: unknown) => void, resolveStop!: (value: unknown) => void
    nativeApi.start.mockReturnValue(new Promise(resolve => { resolveStart = resolve }))
    nativeApi.stop.mockReturnValue(new Promise(resolve => { resolveStop = resolve }))
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    await flushPromises()
    const vm = wrapper.vm as unknown as { startNative: () => Promise<void>; stopNative: () => Promise<void>; nativeState: string; nativeFacts: unknown[]; nativeTaskId: string; nativeSessionId: string }
    const start = vm.startNative()
    await flushPromises()
    const stop = doStop ? vm.stopNative() : undefined
    await flushPromises()
    const siteB = { siteId: '42', launchId: 'b'.repeat(32) }
    runtime.config = { integerPersistentReadOnly: siteB }
    nativeApi.ready.mockResolvedValue({ site_id: siteB.siteId, launch_id: siteB.launchId, model: 'netconsole-v2-integer', schema_version: 1, status: 'ready' })
    nativeApi.target.mockResolvedValue({ ...nativeTarget, site_id: siteB.siteId, launch_id: siteB.launchId, device_id: 12 })
    nativeApi.devices.mockResolvedValue({ site_id: siteB.siteId, launch_id: siteB.launchId, items: [{ device_id: 12, name: 'AC-B' }], next_cursor: null, has_more: false })
    nativeApi.device.mockResolvedValue(nativeDetailForScope(siteB, 12, 'AC-B'))
    nativeApi.status.mockResolvedValue({ site_id: siteB.siteId, launch_id: siteB.launchId, status: 'ready' })
    setActiveSiteContext({ site_id: siteB.siteId, display_name: 'Synthetic B', revision: 'r2' })
    await flushPromises()
    expect(vm.nativeState).toBe('未开始')
    expect((nativeApi.start.mock.calls[0]?.[2] as AbortSignal).aborted).toBe(true)
    if (doStop) {
      expect((nativeApi.stop.mock.calls[0]?.[2] as AbortSignal).aborted).toBe(true)
      resolveStop({ site_id: nativeScope.siteId, launch_id: nativeScope.launchId, status: 'cancelled' })
      await stop
    }
    resolveStart({ site_id: nativeScope.siteId, launch_id: nativeScope.launchId, status: 'completed', task_id: 101, session_id: 202, completion_witness: 'PERSISTED' })
    await start
    expect(vm.nativeState).toBe('未开始')
    expect(vm.nativeFacts).toEqual([])
    expect(vm.nativeTaskId).toBe('')
    expect(vm.nativeSessionId).toBe('')
    expect(nativeApi.history).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('discards a late device response after an exact device selection changes', async () => {
    enableNative()
    let resolveFirst!: (value: unknown) => void
    nativeApi.device.mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve }))
      .mockResolvedValue(nativeDetail(12, 'AC-2'))
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false } })
    await flushPromises()
    const vm = wrapper.vm as unknown as { loadNativeDevice: (id: string) => Promise<void>; nativeDevice: { device: { device_id: number; name: string } } }
    await vm.loadNativeDevice('12')
    resolveFirst(nativeDetail(11, 'late AC-1'))
    await flushPromises()
    expect(vm.nativeDevice.device.device_id).toBe(12)
    expect(vm.nativeDevice.device.name).toBe('AC-2')
    wrapper.unmount()
  })

  it('resets device, selection and results across an A to B to A site switch', async () => {
    enableNative()
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false } })
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      nativeFacts: unknown[]; nativeDeviceId: string; nativeAddressId: string; nativeDevice: unknown
    }
    vm.nativeFacts = [{ probe_sequence: 0 }]
    const siteB = { siteId: '42', launchId: 'b'.repeat(32) }
    runtime.config = { integerPersistentReadOnly: siteB }
    nativeApi.ready.mockResolvedValue({ site_id: siteB.siteId, launch_id: siteB.launchId, model: 'netconsole-v2-integer', schema_version: 1, status: 'ready' })
    nativeApi.target.mockResolvedValue({ ...nativeTarget, site_id: siteB.siteId, launch_id: siteB.launchId, device_id: 12 })
    nativeApi.devices.mockResolvedValue({ site_id: siteB.siteId, launch_id: siteB.launchId, items: [{ device_id: 12, name: 'AC-B', kind: 'ac', org_id: null, retired: false }], next_cursor: null, has_more: false })
    nativeApi.device.mockResolvedValue(nativeDetailForScope(siteB, 12, 'AC-B'))
    setActiveSiteContext({ site_id: siteB.siteId, display_name: 'Synthetic B', revision: 'r2' })
    await flushPromises()
    expect(vm.nativeDeviceId).toBe('12')
    expect(vm.nativeFacts).toEqual([])
    expect(vm.nativeAddressId).toBe('22')
    runtime.config = { integerPersistentReadOnly: nativeScope }
    nativeApi.ready.mockResolvedValue({ site_id: nativeScope.siteId, launch_id: nativeScope.launchId, model: 'netconsole-v2-integer', schema_version: 1, status: 'ready' })
    nativeApi.target.mockResolvedValue(nativeTarget)
    nativeApi.devices.mockResolvedValue({ site_id: nativeScope.siteId, launch_id: nativeScope.launchId, items: [{ device_id: 11, name: 'AC-1', kind: 'ac', org_id: null, retired: false }], next_cursor: null, has_more: false })
    nativeApi.device.mockResolvedValue(nativeDetail(11, 'AC-1'))
    setActiveSiteContext({ site_id: nativeScope.siteId, display_name: 'Synthetic A', revision: 'r3' })
    await flushPromises()
    expect(vm.nativeDeviceId).toBe('11')
    expect(vm.nativeFacts).toEqual([])
    expect(vm.nativeAddressId).toBe('22')
    wrapper.unmount()
  })

  it('does not expose internal approval wording or hardcoded operation settings in the page copy', () => {
    expect(pageSource).not.toContain('Host 已批准有限任务')
    expect(pageSource).not.toContain('搜索 MR 名称或 UUID')
    expect(pageSource).not.toContain('3 次探测 · 100 ms 间隔 · 100 ms 超时')
    expect(pageSource).not.toContain('内部任务身份由 Host 自动绑定')
  })

  it('keeps loss events per target below the chart and removes the packet detail table', async () => {
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false } })
    ;(wrapper.vm as unknown as { selected: unknown }).selected = {
      ...run,
      targets: [
        { target_ip: '192.0.2.1', mr_role: 'CT' },
        { target_ip: '192.0.2.2', mr_role: 'CT' },
      ],
      loss_events: [
        { target_ip: '192.0.2.1', loss_count: 2 },
        { target_ip: '192.0.2.2', loss_count: 3 },
      ],
    }
    await flushPromises()
    const groups = (wrapper.vm as unknown as { lossEventGroups: Array<{ targetIp: string }> }).lossEventGroups
    expect(groups.map((group) => group.targetIp)).toEqual(['192.0.2.1', '192.0.2.2'])
    expect(pageSource.indexOf('<QuickPingChart')).toBeLessThan(pageSource.indexOf('v-for="group in lossEventGroups"'))
    expect(pageSource).not.toContain('<el-table :data="sampleRows"')
    wrapper.unmount()
  })

  it('updates the live task statistics when the application language changes', async () => {
    setAppLocale('zh_CN')
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false } })
    ;(wrapper.vm as unknown as { selected: typeof run }).selected = run
    await flushPromises()
    expect(wrapper.find('.metrics').text()).toContain('发送 / 接收 / 丢包')
    expect(wrapper.find('.metrics').text()).toContain('连续丢包 当前 / 最大')
    setAppLocale('en_US')
    await flushPromises()
    const metrics = wrapper.find('.metrics').text()
    expect(metrics).toContain('Sent / Received / Lost 2 / 1 / 1')
    expect(metrics).toContain('Packet loss 50.00%')
    expect(metrics).toContain('Min / Average / Max RTT')
    expect(metrics).toContain('Jitter')
    expect(metrics).toContain('Consecutive loss Current / Maximum')
    expect(metrics).not.toMatch(/[\p{Script=Han}]/u)
    wrapper.unmount()
  })

  it('keeps loss events collapsed until the operator opens the native details', async () => {
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false } })
    ;(wrapper.vm as unknown as { selected: unknown }).selected = {
      ...run,
      loss_events: [{ train_id: 'train:41', mr_role: 'CT', state: 'RECOVERED', loss_count: 3 }],
    }
    await flushPromises()
    const events = wrapper.find('details.loss-events')
    expect(events.exists()).toBe(true)
    expect((events.element as HTMLDetailsElement).open).toBe(false)
    expect(events.find('summary').text()).toContain('丢包事件 (1)')
    wrapper.unmount()
  })

  it('does not start a task without the Quick Ping capability', async () => {
    resetRendererFeaturesForTest()
    const wrapper = shallowMount(QuickPingPage, { props: { trains: trains as never, active: false } })
    const vm = wrapper.vm as unknown as { selectedKeys: string[]; start: () => Promise<void> }
    vm.selectedKeys = ['m1:PRIMARY:192.0.2.1']
    await vm.start()
    expect(api.start).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it('preselects the exact requested MR after inventory arrives', async () => {
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false, mrId: 'm1' } })
    await wrapper.setProps({ trains: trains as never })
    expect((wrapper.vm as unknown as { selectedKeys: string[] }).selectedKeys).toEqual(['m1:PRIMARY:192.0.2.1', 'm1:BACKUP:192.0.2.2'])
    wrapper.unmount()
  })

  it('sends history pagination and full date filters to the server', async () => {
    api.list.mockResolvedValue({ items: [], total: 701 })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false } })
    const vm = wrapper.vm as unknown as { historyPage: number; historyQuery: string; historyState: string; historyRange: Date[]; refresh: () => Promise<void>; historyTotal: number }
    vm.historyPage = 12; vm.historyQuery = '001'; vm.historyState = 'COMPLETED'
    vm.historyRange = [new Date('2026-01-01T00:00:00+08:00'), new Date('2026-01-31T23:59:59+08:00')]
    await vm.refresh()
    expect(api.list).toHaveBeenCalledWith(50, expect.any(Object), expect.objectContaining({ offset: 550, query: '001', state: 'COMPLETED', start_time: '2025-12-31T16:00:00.000Z', end_time: '2026-01-31T15:59:59.000Z' }))
    expect(vm.historyTotal).toBe(701)
    wrapper.unmount()
  })

  it('keeps cursor pages bounded and discards samples from the previous range', async () => {
    let resolveOld!: (value: unknown) => void
    api.samples.mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve }))
      .mockResolvedValue({ items: [{ received_at: 'new' }], next_cursor: 'cursor-2', scan_budget_exhausted: false })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false } })
    const vm = wrapper.vm as unknown as { selected: unknown; sampleTarget: string; sampleRange: string; loadSamples: (next?: boolean) => Promise<void>; sampleRows: unknown[] }
    vm.selected = { ...run, targets: [{ target_ip: '192.0.2.1' }] }; vm.sampleTarget = '192.0.2.1'
    await flushPromises()
    const old = vm.loadSamples()
    vm.sampleRange = 'all'
    await vm.loadSamples()
    resolveOld({ items: [{ received_at: 'old' }], next_cursor: '' })
    await old
    expect(vm.sampleRows).toEqual([{ received_at: 'new' }])
    await vm.loadSamples(true)
    expect(api.samples).toHaveBeenLastCalledWith('run-1', expect.objectContaining({ target_ip: '192.0.2.1', cursor: 'cursor-2', limit: 1000 }), expect.any(Object))
    expect(vm.sampleRows).toHaveLength(1)
    wrapper.unmount()
  })

  it('continues empty budget pages to the first populated historical window page', async () => {
    api.samples.mockReset()
      .mockResolvedValueOnce({ items: [], next_cursor: 'scan-1', scan_budget_exhausted: true })
      .mockResolvedValueOnce({ items: [{ received_at: 'first' }], next_cursor: 'scan-2', scan_budget_exhausted: true })
      .mockResolvedValueOnce({ items: [], next_cursor: 'scan-3', scan_budget_exhausted: true })
      .mockResolvedValueOnce({ items: [{ received_at: 'next' }], next_cursor: '', scan_budget_exhausted: false })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false } })
    const vm = wrapper.vm as unknown as {
      selected: unknown; sampleTarget: string; loadSamples: (next?: boolean) => Promise<void>
      samplePage: number; sampleCursor: string; sampleRows: unknown[]
    }
    vm.selected = completedRun
    vm.sampleTarget = '192.0.2.1'
    await flushPromises()
    await vm.loadSamples()
    expect(api.samples).toHaveBeenCalledTimes(2)
    const [, query, options] = api.samples.mock.calls[0]!
    expect(query).toEqual(expect.objectContaining({
      start_time: '2026-01-01T00:05:00.000Z', end_time: '2026-01-01T00:10:00.000Z', cursor: '',
    }))
    expect(api.samples).toHaveBeenNthCalledWith(2, 'run-1', { ...query, cursor: 'scan-1' }, options)
    expect(vm.sampleRows).toEqual([{ received_at: 'first' }])
    expect(vm.samplePage).toBe(1)
    expect(vm.sampleCursor).toBe('scan-2')
    await vm.loadSamples(true)
    expect(api.samples).toHaveBeenNthCalledWith(3, 'run-1', { ...query, cursor: 'scan-2' }, expect.any(Object))
    expect(api.samples).toHaveBeenLastCalledWith('run-1', { ...query, cursor: 'scan-3' }, expect.any(Object))
    expect(vm.sampleRows).toEqual([{ received_at: 'next' }])
    expect(vm.samplePage).toBe(2)
    wrapper.unmount()
  })

  it('keeps a manual continuation after the historical scan cap', async () => {
    api.samples.mockReset().mockImplementation((_runId, { cursor }) => Promise.resolve({
      items: [], next_cursor: String(Number(cursor) + 1), scan_budget_exhausted: true,
    }))
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false } })
    const vm = wrapper.vm as unknown as {
      selected: unknown; sampleTarget: string; loadSamples: (next?: boolean) => Promise<void>
      sampleCursor: string; sampleBudgetExhausted: boolean; sampleRows: unknown[]; samplePage: number
    }
    vm.selected = completedRun
    vm.sampleTarget = '192.0.2.1'
    await flushPromises()
    await vm.loadSamples()
    expect(api.samples).toHaveBeenCalledTimes(32)
    expect(vm.sampleCursor).toBe('32')
    expect(vm.sampleBudgetExhausted).toBe(true)
    vm.sampleRows = [{ received_at: 'last visible page' }]
    await vm.loadSamples(true)
    expect(api.samples).toHaveBeenCalledTimes(64)
    expect(vm.sampleCursor).toBe('64')
    expect(vm.sampleRows).toEqual([{ received_at: 'last visible page' }])
    expect(vm.samplePage).toBe(1)
    wrapper.unmount()
  })

  it('does not follow a historical cursor after a newer range aborts the request', async () => {
    let finishOld!: (value: unknown) => void
    api.samples.mockReset().mockImplementationOnce(() => new Promise((resolve) => { finishOld = resolve }))
      .mockResolvedValueOnce({ items: [{ received_at: 'new' }], next_cursor: '', scan_budget_exhausted: false })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false } })
    const vm = wrapper.vm as unknown as {
      selected: unknown; sampleTarget: string; sampleRange: string
      loadSamples: () => Promise<void>; sampleRows: unknown[]
    }
    vm.selected = completedRun
    vm.sampleTarget = '192.0.2.1'
    await flushPromises()
    const old = vm.loadSamples()
    vm.sampleRange = 'all'
    await vm.loadSamples()
    finishOld({ items: [], next_cursor: 'old-cursor', scan_budget_exhausted: true })
    await old
    expect(api.samples).toHaveBeenCalledTimes(2)
    expect(api.samples.mock.calls[0]?.[2].signal.aborted).toBe(true)
    expect(vm.sampleRows).toEqual([{ received_at: 'new' }])
    wrapper.unmount()
  })

  it('uses unlimited duration by default and sends the API null contract', async () => {
    api.list.mockResolvedValue({ items: [run], total: 1 })
    api.get.mockResolvedValue(run)
    api.start.mockResolvedValue(run)
    const wrapper = shallowMount(QuickPingPage, { props: { trains: trains as never, active: false } })
    const vm = wrapper.vm as unknown as { selectedKeys: string[]; durationMode: string; start: () => Promise<void> }
    expect(vm.durationMode).toBe('unlimited')
    vm.selectedKeys = ['m1:PRIMARY:192.0.2.1']
    await vm.start()
    expect(api.start).toHaveBeenCalledWith(expect.objectContaining({ interval_ms: 200, timeout_ms: 1000, packet_size: 64, duration_seconds: null }))
    wrapper.unmount()
  })

  it('starts with the selected backup address and custom duration', async () => {
    api.list.mockResolvedValue({ items: [run], total: 1 })
    api.get.mockResolvedValue(run)
    api.start.mockResolvedValue(run)
    const wrapper = shallowMount(QuickPingPage, { props: { trains: trains as never, active: false } })
    const vm = wrapper.vm as unknown as { selectedKeys: string[]; durationMode: string; customDuration: number; start: () => Promise<void> }
    vm.selectedKeys = ['m1:BACKUP:192.0.2.2']
    vm.durationMode = 'custom'
    vm.customDuration = 75
    await vm.start()
    expect(api.start).toHaveBeenCalledWith(expect.objectContaining({ interval_ms: 200, timeout_ms: 1000, packet_size: 64, duration_seconds: 75, targets: [expect.objectContaining({ target_ip: '192.0.2.2', address_role: 'BACKUP' })] }))
    wrapper.unmount()
  })

  it('loads selected history details and stops polling after deactivation', async () => {
    vi.useFakeTimers()
    api.list.mockResolvedValue({ items: [run], total: 1 })
    api.get.mockResolvedValue({ ...run, state: 'COMPLETED' })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: true } })
    await flushPromises()
    const vm = wrapper.vm as unknown as { selectRun: (value: typeof run) => Promise<void>; selected: typeof run }
    await vm.selectRun(run)
    expect(api.get).toHaveBeenCalledWith('run-1', expect.objectContaining({ signal: expect.any(AbortSignal) }))
    expect(vm.selected.state).toBe('COMPLETED')
    await wrapper.setProps({ active: false })
    const count = api.list.mock.calls.length
    await vi.advanceTimersByTimeAsync(5000)
    expect(api.list).toHaveBeenCalledTimes(count)
    wrapper.unmount()
  })

  it.each([
    ['RUNNING', '运行中'], ['STOPPING', '正在停止'], ['COMPLETED', '已完成'], ['FAILED', '失败'],
    ['CANCELLED', '已取消'], ['TIME_LIMIT', '已达到时限'], ['INTERRUPTED', '已中断'],
  ])('renders the formal Quick Ping state %s with a user-facing label', async (state, label) => {
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false }, ...statusRenderOptions })
    ;(wrapper.vm as unknown as { selected: typeof run }).selected = { ...run, state }
    await flushPromises()
    expect(wrapper.find('[data-testid="quick-ping-run-status"]').text()).toContain(label)
    wrapper.unmount()
  })

  it('keeps a failed result visible and prevents a second stop while stopping', async () => {
    api.stop.mockResolvedValue({ ...run, state: 'STOPPING' })
    api.list.mockResolvedValue({ items: [{ ...run, state: 'STOPPING' }], total: 1 })
    api.get.mockResolvedValue({ ...run, state: 'STOPPING' })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false }, ...statusRenderOptions })
    const vm = wrapper.vm as unknown as { selected: typeof run; stop: () => Promise<void>; canStop: (value: typeof run | null) => boolean }
    vm.selected = { ...run, state: 'STOPPING', error: '停止请求仍在处理' }
    await flushPromises()
    expect(wrapper.find('[data-testid="quick-ping-run-status"]').text()).toContain('正在停止')
    expect(wrapper.html()).toContain('停止请求仍在处理')
    expect(vm.canStop(vm.selected)).toBe(false)
    await vm.stop()
    expect(api.stop).not.toHaveBeenCalled()
    vm.selected = { ...run, state: 'RUNNING' }
    expect(vm.canStop(vm.selected)).toBe(true)
    await vm.stop()
    expect(api.stop).toHaveBeenCalledWith('run-1')
    wrapper.unmount()
  })

  it('keeps a start error visible for the operator', async () => {
    api.start.mockRejectedValue(new Error('Quick Ping 后端不可用'))
    const wrapper = shallowMount(QuickPingPage, { props: { trains: trains as never, active: false } })
    const vm = wrapper.vm as unknown as { selectedKeys: string[]; start: () => Promise<void>; error: string }
    vm.selectedKeys = ['m1:PRIMARY:192.0.2.1']
    await vm.start()
    expect(vm.error).toBe('Quick Ping 后端不可用')
    expect(wrapper.html()).toContain('Quick Ping 后端不可用')
    wrapper.unmount()
  })

  it('ignores an older history request when another run is selected', async () => {
    let resolveOld!: (value: typeof run) => void
    api.list.mockResolvedValue({ items: [run], total: 1 })
    api.get.mockImplementation((id: string) => id === 'run-1' ? new Promise((resolve) => { resolveOld = resolve }) : Promise.resolve({ ...run, run_id: 'run-2' }))
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false } })
    const vm = wrapper.vm as unknown as { selectRun: (value: typeof run) => Promise<void>; selected: typeof run }
    const older = vm.selectRun(run)
    await vm.selectRun({ ...run, run_id: 'run-2' })
    resolveOld(run)
    await older
    expect(vm.selected.run_id).toBe('run-2')
    wrapper.unmount()
  })
})


describe('Quick Ping IP selection and individual control', () => {
  it('groups both address roles under one MR and formats history metrics from run data', () => {
    const wrapper = shallowMount(QuickPingPage, { props: { trains: trains as never, active: false } })
    const vm = wrapper.vm as unknown as { targetGroups: Array<{ label: string; rows: Array<{ address_role: string }> }>; runDuration: (value: typeof run) => string }
    expect(vm.targetGroups).toHaveLength(1)
    expect(vm.targetGroups[0]?.label).toBe('001 / CT')
    expect(vm.targetGroups[0]?.rows.map(row => row.address_role)).toEqual(['PRIMARY', 'BACKUP'])
    expect(vm.runDuration({ ...run, started_at: '2026-01-01T00:00:00Z', ended_at: '2026-01-01T01:02:03Z' })).toBe('01:02:03')
    wrapper.unmount()
  })

  it('deduplicates MR aliases by IP while preserving primary and backup addresses', async () => {
    const inventory = [...trains, { train_id: 't2', endpoints: [{ endpoint: 'CW', mr_id: 'alias', mr_name: 'Alias', management_ip: '192.0.2.1' }] }]
    const wrapper = shallowMount(QuickPingPage, { props: { trains: inventory as never, active: false } })
    const vm = wrapper.vm as unknown as { selectedKeys: string[]; selectedTargets: Array<{ target_ip: string }>; targetDisabled: (target: unknown) => boolean; targets: unknown[] }
    vm.selectedKeys = ['m1:PRIMARY:192.0.2.1', 'm1:BACKUP:192.0.2.2', 'alias:PRIMARY:192.0.2.1']
    expect(vm.selectedTargets.map((target) => target.target_ip).sort()).toEqual(['192.0.2.1', '192.0.2.2'])
    await flushPromises()
    expect(wrapper.text()).toContain('2')
    wrapper.unmount()
  })

  it('retains occupied IPs from other history pages and rejects stale selections', async () => {
    api.list.mockResolvedValue({ items: [], total: 200, active_ips: { '192.0.2.1': 'owner-run' } })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: trains as never, active: false } })
    const vm = wrapper.vm as unknown as { selectedKeys: string[]; targets: unknown[]; targetDisabled: (target: unknown) => boolean; historyPage: number; refresh: () => Promise<void>; start: () => Promise<void>; error: string }
    vm.historyPage = 4
    await vm.refresh()
    expect(vm.targetDisabled(vm.targets[0])).toBe(true)
    expect(vm.targetDisabled(vm.targets[1])).toBe(false)
    vm.selectedKeys = ['m1:PRIMARY:192.0.2.1']
    await vm.start()
    expect(api.start).not.toHaveBeenCalled()
    expect(vm.error).toBeTruthy()
    wrapper.unmount()
  })

  it('searches inventory by MR or IP and removes all aliases of a selected IP', async () => {
    const wrapper = shallowMount(QuickPingPage, { props: { trains: trains as never, active: false } })
    const vm = wrapper.vm as unknown as { targetQuery: string; filteredTargets: Array<{ target_ip: string }>; selectedKeys: string[]; selectedTargets: unknown[]; removeTarget: (target: unknown) => void }
    vm.targetQuery = '192.0.2.2'
    expect(vm.filteredTargets.map((target) => target.target_ip)).toEqual(['192.0.2.2'])
    vm.selectedKeys = ['m1:PRIMARY:192.0.2.1', 'm1:BACKUP:192.0.2.2']
    vm.removeTarget(vm.selectedTargets[0])
    expect(vm.selectedKeys).toEqual(['m1:BACKUP:192.0.2.2'])
    wrapper.unmount()
  })

  it('restarts only a cancelled IP as a separate run with prior history intact', async () => {
    const target = { target_ip: '192.0.2.1', mr_id: 'm1', mr_role: 'CT', address_role: 'PRIMARY', train_id: 't1', train_no: '001', mr_name: 'MR1' }
    const previous = {
      ...run, targets: [target], config: { interval_ms: 200, timeout_ms: 1000, packet_size: 64, max_in_flight: 32, duration_seconds: null },
      target_runtime: { '192.0.2.1': { state: 'CANCELLED', started_at: '', ended_at: '', error: '' } },
    }
    const restarted = { ...previous, run_id: 'run-2', state: 'RUNNING' }
    api.start.mockResolvedValue(restarted)
    api.get.mockResolvedValue(restarted)
    api.list.mockResolvedValue({ items: [restarted, previous], total: 2, active_ips: { '192.0.2.1': 'run-2' } })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false } })
    const vm = wrapper.vm as unknown as { selected: unknown; restartTarget: (target: unknown) => Promise<void> }
    vm.selected = previous
    await vm.restartTarget(target)
    expect(api.start).toHaveBeenCalledWith(expect.objectContaining({ targets: [target], interval_ms: 200, duration_seconds: null }))
    expect((vm.selected as { run_id: string }).run_id).toBe('run-2')
    expect(previous.target_runtime['192.0.2.1'].state).toBe('CANCELLED')
    wrapper.unmount()
  })

  it('stops only the requested IP and leaves the batch running', async () => {
    const live = { ...run, targets: [{ target_ip: '192.0.2.1' }, { target_ip: '192.0.2.2' }], target_runtime: { '192.0.2.1': { state: 'RUNNING' }, '192.0.2.2': { state: 'RUNNING' } } }
    api.stopTarget.mockResolvedValue(live); api.get.mockResolvedValue(live); api.list.mockResolvedValue({ items: [live], total: 1 })
    const wrapper = shallowMount(QuickPingPage, { props: { trains: [], active: false } })
    const vm = wrapper.vm as unknown as { selected: unknown; stopTarget: (ip: string) => Promise<void> }
    vm.selected = live
    await vm.stopTarget('192.0.2.1')
    expect(api.stopTarget).toHaveBeenCalledWith('run-1', '192.0.2.1')
    expect(api.stop).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
