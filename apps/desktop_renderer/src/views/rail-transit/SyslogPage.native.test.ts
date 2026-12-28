// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { ref, nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearSiteContext, setActiveSiteContext } from '../../stores/siteContext'
import SyslogPage from './SyslogPage.vue'

const nativeApi = vi.hoisted(() => ({
  config: vi.fn(), save: vi.fn(), status: vi.fn(), historyScope: vi.fn(), history: vi.fn(), readback: vi.fn(), reopen: vi.fn(), stop: vi.fn(), retry: vi.fn(), restartConfig:vi.fn(), rawRequest: vi.fn(),
}))
const runtime = vi.hoisted(() => ({
  config: {} as { integerPersistentReadOnly?: { siteId: string; launchId: string } },
  listener: undefined as (() => void) | undefined,
  download: vi.fn(),
}))
const context = vi.hoisted(() => ({ current: {} as Record<string, unknown> }))

vi.mock('./useGroundUnattended', () => ({ useGroundContext: () => context.current }))
vi.mock('../../api/v2IntegerSyslog', () => ({
  getIntegerSyslogConfig: nativeApi.config,
  saveIntegerSyslogConfig: nativeApi.save,
  getIntegerSyslogStatus: nativeApi.status,
  getIntegerSyslogHistoryScope: nativeApi.historyScope,
  getIntegerSyslogHistory: nativeApi.history,
  integerSyslogHistoryRawDownloadRequest: nativeApi.rawRequest,
  getIntegerSyslogReadback: nativeApi.readback,
  reopenIntegerSyslog: nativeApi.reopen,
  stopIntegerSyslog: nativeApi.stop,
  retryMissingIntegerSyslog: nativeApi.retry,
  restartIntegerSyslogConfig: nativeApi.restartConfig,
}))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => runtime.config,
  downloadBackendResource: runtime.download,
  onPlatformRuntimeStatusChanged: (listener: () => void) => {
    runtime.listener = listener
    return () => { if (runtime.listener === listener) runtime.listener = undefined }
  },
}))

const workspace = { template: '<div><slot name="header" /><slot name="summary" /><slot name="actions" /><slot /><slot name="pagination" /></div>' }
const filter = { props: ['labels', 'placeholder'], template: '<div />' }
const scope = { siteId: '41', launchId: 'a'.repeat(32) }
const savedListener = { address: '0.0.0.0', port: 5514, tcp_enabled: true, udp_enabled: true, revision: 'r'.repeat(64) }
const binding = { model: 'netconsole-v2-integer' as const, schema_version: 1 as const, site_id: scope.siteId, launch_id: scope.launchId }
const historyScope = {
  site_id: scope.siteId, launch_id: scope.launchId, capture_launch_id: 'b'.repeat(32),
  run_id: '7', session_id: '8', raw_stream_id: '9', segment_id: '10',
  raw_sha256: 'c'.repeat(64),
}
const readyStatus = { ...binding, state: 'READY', saved_listener: savedListener, address: null, tcp_address: null, udp_address: null, loss: {} }
const config = { ...binding, saved_listener: savedListener }
const facts = [
  { sequence: '1', transport: 'TCP', source_ip: '192.0.2.41', source_port: 5514, received_ns: '1766383200000000000', device_id: '4', address_id: '5', mapping_state: 'VERIFIED', parse_state: 'PARSED', format: 'RFC3164', priority: 6, message: 'native tcp fact', reported_time_text: 'Dec 22 12:00:00', device_time_with_offset: null },
  { sequence: '2', transport: 'UDP', source_ip: '192.0.2.42', source_port: 5514, received_ns: '1766383260000000000', device_id: '5', address_id: '6', mapping_state: 'VERIFIED', parse_state: 'PARSED', format: 'RFC3164', priority: 6, message: 'native udp fact', reported_time_text: 'Dec 22 12:01:00', device_time_with_offset: null },
]

function makeContext(): Record<string, unknown> {
  return {
    NcLogWorkspace: workspace, NcMultiValueFilter: filter, NcDataTable: { template: '<div />' },
    syslogFilter: ref({ trainId: '', mrName: '', mrRole: [], sourceIp: '', eventType: [], peerName: '', systemName: '', facility: '', severity: [], identityStatus: [], eventFamily: [], commandSource: [], physicalState: [], correlationStatus: [], correlationConfidence: [], dataSource: [], keyword: '', page: 1, pageSize: 50 }),
    syslogCategoryPages: { 'active-link-switch': { items: [], total: 0, totalExact: true, page: 1, pageSize: 50 }, 'link-down': { items: [], total: 0, totalExact: true, page: 1, pageSize: 50 }, 'link-up': { items: [], total: 0, totalExact: true, page: 1, pageSize: 50 }, other: { items: [], total: 0, totalExact: true, page: 1, pageSize: 50 } },
    syslogCategoryRevision: ref(0), resetSyslogCategoryPages: vi.fn(), syslogRecords: ref([]), syslogColumns: [],
    syslogAdvancedFiltersOpen: ref(false), syslogAdvancedFilterCount: ref(0), selectedSyslogRecords: ref([]),
    syslogDiagnostics: ref(null), syslogStatistics: ref({}), syslogLoading: ref(false), syslogAutoRefresh: ref(false),
    syslogTotal: ref(0), syslogTotalExact: ref(true), syslogBackendState: 'UNKNOWN', syslogRequestId: '',
    syslogLastAttemptAt: '', syslogFailureCount: 0, syslogErrorCode: '', syslogIssue: null, historicalRun: false,
    syslogDeleteBlocked: false, syslogHasActiveFilters: false, syslogDeleteDerived: ref(false), syslogDeleteLoading: ref(false),
    syslogTimeRange: ref([]), health: ref(null), groundEventLabel: String, groundSourceLabel: String, groundStatusLabel: String,
    loadSyslog: vi.fn(), openBackendLogs: vi.fn(), showSyslogRecord: vi.fn(), syslogRowKey: (row: { record_id?: string }) => row.record_id,
    deleteSyslog: vi.fn(), Delete: undefined, Refresh: undefined,
  }
}

beforeEach(() => {
  context.current = makeContext()
  runtime.config = { integerPersistentReadOnly: scope }
  setActiveSiteContext({ site_id: scope.siteId, display_name: 'Synthetic site', revision: 'r1' })
  nativeApi.config.mockResolvedValue(config)
  nativeApi.status.mockResolvedValue(readyStatus)
  nativeApi.historyScope.mockResolvedValue(historyScope)
  nativeApi.reopen.mockResolvedValue({ ...readyStatus, state: 'RUNNING', tcp_address: { host: '0.0.0.0', port: 5514 }, udp_address: { host: '0.0.0.0', port: 5514 } })
  nativeApi.stop.mockResolvedValue({ ...readyStatus, state: 'STOPPED' })
  nativeApi.history.mockResolvedValue({ ...historyScope, items: facts, has_more: false, next_cursor: null })
  nativeApi.rawRequest.mockImplementation((siteId, launchId, selected) => ({
    apiPath: '/api/v2/integer/syslog/history/raw',
    query: {site_id:siteId,requested_launch_id:launchId,capture_launch_id:selected.captureLaunchId,run_id:String(selected.runId),
      session_id:String(selected.sessionId),raw_stream_id:String(selected.rawStreamId),segment_id:String(selected.segmentId),raw_sha256:selected.rawSha256},
    suggestedName:`NetConsole-V2-Syslog-${selected.runId}-segment-${selected.segmentId}.raw`,
  }))
})

afterEach(() => { runtime.config = {}; runtime.listener = undefined; clearSiteContext(); vi.resetAllMocks() })

describe('mature Syslog native page', () => {
  it.each([false,true])('opens complete Syslog workspace independently of latest closed segment present=%s and unmounts it on switch',async(hasLatest)=>{
    nativeApi.status.mockResolvedValue({...readyStatus,runtime_owner:true,runtime_admission:true})
    nativeApi.historyScope.mockResolvedValue(hasLatest?historyScope:{})
    const wrapper=shallowMount(SyslogPage,{global:{stubs:{ElButton:{template:'<button><slot /></button>'},GroundNativeHistoryPlayback:{props:{syslogOnly:Boolean},template:'<div data-testid="full-history-child">{{syslogOnly}}</div>'}}}})
    try{
      await flushPromises()
      const toggle=wrapper.get('[data-testid="mature-syslog-full-history-toggle"]')
      expect(toggle.text()).toContain('完整历史查询')
      expect(wrapper.find('[data-testid="full-history-child"]').exists()).toBe(false)
      if(hasLatest){
        await wrapper.get('[data-testid="mature-syslog-history-query"]').trigger('click');await flushPromises()
        expect(wrapper.get('[data-testid="mature-syslog-history"]').text()).toContain('native tcp fact')
      }
      await toggle.trigger('click');await flushPromises()
      expect(wrapper.get('[data-testid="full-history-child"]').text()).toBe('true')
      expect(nativeApi.history).toHaveBeenCalledTimes(hasLatest?1:0)
      if(hasLatest) expect(wrapper.get('[data-testid="mature-syslog-history"]').text()).toContain('native tcp fact')
      expect(wrapper.text()).toContain('最近封段不是完整历史')
      setActiveSiteContext({site_id:'99',display_name:'Other site',revision:'r2'})
      await flushPromises()
      expect(wrapper.find('[data-testid="full-history-child"]').exists()).toBe(false)
    }finally{wrapper.unmount()}
  })
  it('saves only the exact authorized closed segment through the native user-file path', async () => {
    runtime.download.mockResolvedValue({ status: 'cancelled' })
    const wrapper = shallowMount(SyslogPage)
    try {
      await flushPromises()
      await wrapper.get('[data-testid="mature-syslog-history-raw-save"]').trigger('click')
      await flushPromises()
      expect(runtime.download).toHaveBeenCalledExactlyOnceWith({
        apiPath: '/api/v2/integer/syslog/history/raw',
        query: {
          site_id: scope.siteId, requested_launch_id: scope.launchId, capture_launch_id: historyScope.capture_launch_id,
          run_id: historyScope.run_id, session_id: historyScope.session_id, raw_stream_id: historyScope.raw_stream_id,
          segment_id: historyScope.segment_id, raw_sha256: historyScope.raw_sha256,
        },
        suggestedName: 'NetConsole-V2-Syslog-7-segment-10.raw',
      })
      expect(wrapper.get('[data-testid="mature-syslog-history-raw-status"]').text()).toContain('已取消保存')
      expect(nativeApi.history).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })
  it('edits one saved listener port only after actual runtime drain and does not hide a restart', async () => {
    const listener = {...savedListener, revision:'a'.repeat(64)}
    const enrolled = {...readyStatus, saved_listener:listener, runtime_owner:true, runtime_admission:true}
    const changed = {...listener, port:6514, tcp_enabled:true, udp_enabled:false, revision:'b'.repeat(64)}
    nativeApi.status.mockResolvedValueOnce(enrolled).mockResolvedValueOnce({...enrolled,saved_listener:changed})
    nativeApi.config.mockResolvedValue({...binding,saved_listener:listener})
    nativeApi.save.mockResolvedValue({...binding,saved_listener:changed})
    nativeApi.reopen.mockResolvedValue({...enrolled,saved_listener:changed,state:'RUNNING',runtime_admission:false,tcp_address:{host:'0.0.0.0',port:6514},udp_address:null})
    const wrapper = shallowMount(SyslogPage)
    try {
      await flushPromises()
      const vm = wrapper.vm as unknown as { nativeDraft:{port:number;tcp_enabled:boolean;udp_enabled:boolean}|undefined; nativeConfigEditable:boolean;
        nativeCanStart:boolean;editNativeConfig:()=>void;saveNativeConfig:()=>Promise<void>;performNative:(operation:'start'|'stop')=>Promise<void> }
      expect(vm.nativeConfigEditable).toBe(true)
      vm.editNativeConfig()
      vm.nativeDraft!.port = 6514; vm.nativeDraft!.udp_enabled = false
      expect(vm.nativeCanStart).toBe(false)
      await vm.saveNativeConfig()
      expect(nativeApi.save).toHaveBeenCalledExactlyOnceWith(scope.siteId,scope.launchId,{address:'0.0.0.0',port:6514,tcp_enabled:true,udp_enabled:false},listener.revision,expect.any(AbortSignal))
      expect(nativeApi.reopen).not.toHaveBeenCalled()
      expect(vm.nativeCanStart).toBe(true)
      await vm.performNative('start')
      expect(nativeApi.reopen).toHaveBeenCalledOnce()
      expect(vm.nativeConfigEditable).toBe(false)
      vm.editNativeConfig()
      expect(vm.nativeDraft).toBeDefined()
      expect(nativeApi.stop).not.toHaveBeenCalled()
      expect(nativeApi.restartConfig).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })
  it.each([
    ['RESTARTED', 'RUNNING', ''],
    ['DRAIN_UNCONFIRMED','UNAVAILABLE','原监听停止/归档未确认'],
    ['SAVE_UNCONFIRMED','STOPPED','新配置保存尚未确认'],
    ['START_UNCONFIRMED','STOPPED','重新启动尚未确认'],
  ])('explicit live reconfigure reflects backend stage %s, never retries another lifecycle operation', async(stage,state,warning) => {
    const listener={...savedListener,revision:'a'.repeat(64)}
    const changed={...listener,port:6514,revision:'b'.repeat(64)}
    const running={...readyStatus,saved_listener:listener,state:'RUNNING',runtime_owner:true,runtime_admission:false,
      address:{host:'0.0.0.0',port:5514},tcp_address:{host:'0.0.0.0',port:5514},udp_address:{host:'0.0.0.0',port:5514}}
    nativeApi.config.mockResolvedValue({...binding,saved_listener:listener})
    nativeApi.status.mockResolvedValue(running)
    nativeApi.restartConfig.mockResolvedValueOnce({...running,restart_stage:stage,state,
      saved_listener:stage==='RESTARTED'||stage==='START_UNCONFIRMED'?changed:listener,
      address:stage==='RESTARTED'?{host:'0.0.0.0',port:6514}:null,
      tcp_address:stage==='RESTARTED'?{host:'0.0.0.0',port:6514}:null,
      udp_address:stage==='RESTARTED'?{host:'0.0.0.0',port:6514}:null})
    const wrapper=shallowMount(SyslogPage)
    try {
      await flushPromises()
      const vm=wrapper.vm as unknown as {nativeDraft:{port:number};editNativeConfig:()=>void;restartNativeConfig:()=>Promise<void>;
        nativeStatusCurrent:boolean;nativeCanStart:boolean;nativeMayNeedStop:boolean}
      vm.editNativeConfig(); vm.nativeDraft.port=6514
      await nextTick()
      expect(wrapper.find('[data-testid="mature-syslog-restart-config"]').exists()).toBe(true)
      expect(nativeApi.restartConfig).not.toHaveBeenCalled()
      expect(nativeApi.save).not.toHaveBeenCalled()
      await vm.restartNativeConfig()
      expect(nativeApi.restartConfig).toHaveBeenCalledExactlyOnceWith(scope.siteId,scope.launchId,
        {address:'0.0.0.0',port:6514,tcp_enabled:true,udp_enabled:true},listener.revision,expect.any(AbortSignal))
      expect(nativeApi.reopen).not.toHaveBeenCalled()
      expect(nativeApi.stop).not.toHaveBeenCalled()
      expect(nativeApi.save).not.toHaveBeenCalled()
      expect(vm.nativeCanStart).toBe(false)
      if (stage==='RESTARTED') {
        expect(vm.nativeStatusCurrent).toBe(true)
        expect(wrapper.get('[data-testid="mature-syslog-protocols"]').text()).toContain('6514')
      } else {
        expect(vm.nativeStatusCurrent).toBe(false)
        expect(wrapper.findAll('el-alert-stub').some(alert=>alert.attributes('title')?.includes(warning))).toBe(true)
      }
      await vm.restartNativeConfig()
      expect(nativeApi.restartConfig).toHaveBeenCalledTimes(1)
    } finally { wrapper.unmount() }
  })

  it('uses trusted native TCP/UDP status, start/stop and authorized History with device filtering', async () => {
    const wrapper = shallowMount(SyslogPage)
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      nativeCanStart: boolean; nativeCanStop: boolean; nativeDeviceId: string; nativeVisibleHistory: unknown[]
      performNative: (operation: 'start' | 'stop') => Promise<void>; loadNativeHistory: () => Promise<void>
    }
    expect(nativeApi.status).toHaveBeenCalledWith(scope.siteId, scope.launchId, expect.any(AbortSignal))
    expect(nativeApi.config).toHaveBeenCalledWith(scope.siteId, scope.launchId, expect.any(AbortSignal))
    expect(vm.nativeCanStart).toBe(true)
    expect(wrapper.text()).toContain('TCP')
    expect(wrapper.text()).toContain('UDP')

    await vm.performNative('start')
    expect(vm.nativeCanStop).toBe(true)
    await vm.performNative('stop')
    expect(nativeApi.reopen).toHaveBeenCalledWith(scope.siteId, scope.launchId, expect.any(AbortSignal))
    expect(nativeApi.stop).toHaveBeenCalledWith(scope.siteId, scope.launchId, expect.any(AbortSignal))

    await vm.loadNativeHistory()
    expect(nativeApi.history).toHaveBeenCalledWith(scope.siteId, scope.launchId, {
      captureLaunchId: historyScope.capture_launch_id, runId: historyScope.run_id, sessionId: historyScope.session_id,
      rawStreamId: historyScope.raw_stream_id, segmentId: historyScope.segment_id, rawSha256: historyScope.raw_sha256,
    }, expect.objectContaining({ limit: 32, signal: expect.any(AbortSignal) }))
    expect(wrapper.find('[data-testid="mature-syslog-history"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('native tcp fact')
    vm.nativeDeviceId = '4'
    await nextTick()
    expect(vm.nativeVisibleHistory).toHaveLength(1)
    expect(wrapper.text()).toContain('设备 4')
    wrapper.unmount()
  })

  it.each([false, true])('allows listener correction after reopening only with verified release %s', async (released) => {
    const listener = { ...savedListener, revision: 'a'.repeat(64) }
    const failed = { ...readyStatus, state: 'UNAVAILABLE', saved_listener: listener, runtime_owner: true,
      runtime_admission: released, resources_released: released, loss: { failure_code: 'LISTENER_UNAVAILABLE' } }
    const changed = { ...listener, port: 6514, revision: 'b'.repeat(64) }
    nativeApi.status.mockResolvedValue(failed)
    nativeApi.config.mockResolvedValue({ ...binding, saved_listener: listener })
    nativeApi.save.mockImplementation(async () => {
      nativeApi.status.mockResolvedValue({ ...failed, saved_listener: changed })
      return { ...binding, saved_listener: changed }
    })
    const first = shallowMount(SyslogPage, { props: { nativeStartBlocked: true } })
    try {
      await flushPromises()
      expect(first.get('[data-testid="mature-syslog-edit-config"]').attributes('disabled')).toBeDefined()
    } finally { first.unmount() }

    const reopened = shallowMount(SyslogPage)
    try {
      await flushPromises()
      const vm = reopened.vm as unknown as { nativeDraft?: { port: number }; nativeConfigEditable: boolean;
        editNativeConfig: () => void; saveNativeConfig: () => Promise<void> }
      expect(vm.nativeConfigEditable).toBe(released)
      vm.editNativeConfig()
      if (released) {
        expect(vm.nativeDraft).toBeDefined()
        vm.nativeDraft!.port = changed.port
        await vm.saveNativeConfig()
        expect(nativeApi.save).toHaveBeenCalledExactlyOnceWith(scope.siteId, scope.launchId,
          { address: listener.address, port: changed.port, tcp_enabled: true, udp_enabled: true },
          listener.revision, expect.any(AbortSignal))
      } else {
        expect(vm.nativeDraft).toBeUndefined()
        expect(nativeApi.save).not.toHaveBeenCalled()
      }
      expect(nativeApi.reopen).not.toHaveBeenCalled()
      expect(nativeApi.stop).not.toHaveBeenCalled()
    } finally { reopened.unmount() }
  })

  it('blocks duplicate listener start after an ambiguous response and permits a scoped stop retry', async () => {
    nativeApi.reopen.mockRejectedValueOnce(new Error('connection interrupted after start'))
    nativeApi.stop.mockRejectedValueOnce(new Error('drain not confirmed'))
    const wrapper = shallowMount(SyslogPage)
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      nativeCanStart: boolean; nativeCanStop: boolean; nativeError: string
      performNative: (operation: 'start' | 'stop') => Promise<void>
    }
    expect(vm.nativeCanStart).toBe(true)
    await vm.performNative('start')
    expect(vm.nativeCanStart).toBe(false)
    expect(vm.nativeCanStop).toBe(true)
    expect(wrapper.text()).toContain('监听状态未确认')
    expect(vm.nativeError).toContain('监听启动状态未确认')
    expect(wrapper.text()).not.toContain('无已报告丢失')
    await vm.performNative('start')
    expect(nativeApi.reopen).toHaveBeenCalledOnce()
    await vm.performNative('stop')
    expect(vm.nativeCanStop).toBe(true)
    expect(vm.nativeError).toContain('停止尚未确认完成')
    expect(wrapper.text()).not.toContain('当前状态：已停止')
    await vm.performNative('stop')
    expect(nativeApi.stop).toHaveBeenCalledTimes(2)
    expect(vm.nativeCanStop).toBe(false)
    expect(vm.nativeCanStart).toBe(false)
    expect(wrapper.text()).toContain('当前状态：已停止')
    expect(wrapper.text()).toContain('无协议监听')
    wrapper.unmount()
  })

  it('does not retain rows from a prior authorized history segment after stop changes its identity', async () => {
    const wrapper = shallowMount(SyslogPage)
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      performNative: (operation: 'start' | 'stop') => Promise<void>; loadNativeHistory: () => Promise<void>
    }
    await vm.loadNativeHistory()
    expect(wrapper.text()).toContain('native tcp fact')
    await vm.performNative('start')
    const nextHistory = { ...historyScope, segment_id: '11' }
    nativeApi.historyScope.mockResolvedValueOnce(nextHistory)
    await vm.performNative('stop')
    expect(wrapper.text()).not.toContain('native tcp fact')
    nativeApi.history.mockResolvedValueOnce({ ...nextHistory, items: [], has_more: false, next_cursor: null })
    await vm.loadNativeHistory()
    expect(nativeApi.history).toHaveBeenLastCalledWith(scope.siteId, scope.launchId, expect.objectContaining({ segmentId: '11' }), expect.anything())
    wrapper.unmount()
  })

  it('retries only the faulted protocol while the same live run stays available', async () => {
    const partial = {...readyStatus, runtime_owner:true, runtime_admission:false, state:'PARTIAL',
      tcp_address:null, udp_address:{host:'0.0.0.0',port:5514}, bind_errors:{TCP:10048}}
    nativeApi.status.mockResolvedValue(partial)
    nativeApi.retry.mockResolvedValueOnce({...partial,recovered:false})
      .mockResolvedValueOnce({...partial,state:'RUNNING',tcp_address:{host:'0.0.0.0',port:5514},bind_errors:{},recovered:true})
    const wrapper = shallowMount(SyslogPage)
    try {
      await flushPromises()
      expect(wrapper.get('[data-testid="mature-syslog-protocols"]').text()).toContain('绑定失败，错误码 10048')
      expect(wrapper.find('[data-testid="mature-syslog-retry-missing"]').exists()).toBe(true)
      const vm=wrapper.vm as unknown as {performNative:(operation:'retry')=>Promise<void>}
      await vm.performNative('retry')
      expect(nativeApi.retry).toHaveBeenCalledWith(scope.siteId,scope.launchId,expect.any(AbortSignal))
      expect(wrapper.text()).toContain('部分协议监听：UDP')
      await vm.performNative('retry')
      await nextTick()
      expect(wrapper.text()).toContain('TCP / UDP 均监听')
      expect(wrapper.find('[data-testid="mature-syslog-retry-missing"]').exists()).toBe(false)
      expect(nativeApi.stop).not.toHaveBeenCalled()
      expect(nativeApi.reopen).not.toHaveBeenCalled()
      await vm.performNative('retry')
      expect(nativeApi.retry).toHaveBeenCalledTimes(2)
    } finally { wrapper.unmount() }
  })

  it('distinguishes a runtime UDP receive fault and keeps same-run retry available despite a failed rebind',async()=>{
    const partial={...readyStatus,runtime_owner:true,runtime_admission:false,state:'PARTIAL',
      tcp_address:{host:'0.0.0.0',port:5514},receive_errors:{UDP:5},bind_errors:{},loss:{udp_receive_errors:1}}
    const blocked={...partial,bind_errors:{UDP:10048},recovered:false}
    const restored={...partial,state:'RUNNING',udp_address:{host:'0.0.0.0',port:5514},receive_errors:{},bind_errors:{},recovered:true}
    nativeApi.status.mockResolvedValue(partial)
    nativeApi.retry.mockResolvedValueOnce(blocked).mockResolvedValueOnce(restored)
    const wrapper=shallowMount(SyslogPage)
    try{
      await flushPromises()
      const vm=wrapper.vm as unknown as {performNative:(operation:'retry')=>Promise<void>;nativeCanRetry:boolean}
      expect(wrapper.text()).toContain('部分协议监听：TCP')
      expect(wrapper.text()).toContain('接收故障，错误码 5')
      expect(wrapper.text()).toContain('UDP 接收故障（未知丢失数量）=1')
      expect(vm.nativeCanRetry).toBe(true)
      await vm.performNative('retry')
      expect(wrapper.text()).toContain('绑定失败，错误码 10048')
      expect(vm.nativeCanRetry).toBe(true) // same UDP key in both maps
      await vm.performNative('retry')
      expect(wrapper.text()).toContain('TCP / UDP 均监听')
      expect(wrapper.text()).not.toContain('接收故障，错误码 5')
      expect(wrapper.text()).toContain('UDP 接收故障（未知丢失数量）=1')
      expect(nativeApi.stop).not.toHaveBeenCalled()
      expect(nativeApi.reopen).not.toHaveBeenCalled()
    }finally{wrapper.unmount()}
  })

  it('shows TCP listener receive failure separately from client/framing rejection and keeps healthy UDP visible',async()=>{
    const partial={...readyStatus,runtime_owner:true,runtime_admission:false,state:'PARTIAL',
      udp_address:{host:'0.0.0.0',port:5514},receive_errors:{TCP:5},bind_errors:{},
      loss:{tcp_listener_errors:1,tcp_framing_rejections:0,tcp_receive_errors:0}}
    nativeApi.status.mockResolvedValue(partial)
    nativeApi.retry.mockResolvedValue({...partial,state:'RUNNING',tcp_address:{host:'0.0.0.0',port:5514},
      receive_errors:{},recovered:true})
    const wrapper=shallowMount(SyslogPage)
    try{
      await flushPromises()
      const vm=wrapper.vm as unknown as {performNative:(operation:'retry')=>Promise<void>;nativeCanRetry:boolean}
      expect(wrapper.text()).toContain('部分协议监听：UDP')
      expect(wrapper.text()).toContain('接收故障，错误码 5')
      expect(wrapper.text()).toContain('TCP 监听接收故障（未知丢失数量）=1')
      expect(wrapper.text()).toContain('TCP 已观测分帧拒绝=0')
      expect(vm.nativeCanRetry).toBe(true)
      await vm.performNative('retry')
      expect(wrapper.text()).toContain('TCP / UDP 均监听')
      expect(wrapper.text()).not.toContain('接收故障，错误码 5')
      expect(wrapper.text()).toContain('TCP 监听接收故障（未知丢失数量）=1')
      expect(nativeApi.stop).not.toHaveBeenCalled()
      expect(nativeApi.reopen).not.toHaveBeenCalled()
    }finally{wrapper.unmount()}
  })

  it('displays only the current verified Raw storage counts and keeps them separate from reported loss', async () => {
    const enrolled = {...readyStatus, runtime_owner:true, runtime_admission:true, storage:{}}
    const storage = {sealed_segments:2, sealed_records:3, message_payload_bytes:123, raw_file_bytes:456,
      receipt_file_bytes:789, close_marker_bytes:0, closed:false}
    nativeApi.status.mockResolvedValue(enrolled)
    nativeApi.reopen.mockResolvedValue({...enrolled, storage, state:'RUNNING', runtime_admission:false,
      loss:{tcp_connections_rejected_at_capacity:1,tcp_framing_rejections:3,tcp_truncated_octet_frames:1,tcp_receive_errors:0,udp_truncated_datagrams:2,udp_invalid_source_datagrams:1}})
    nativeApi.stop.mockResolvedValue({...enrolled, state:'STOPPED', confirmed_facts:3, storage:{...storage, close_marker_bytes:321, closed:true}})
    const wrapper = shallowMount(SyslogPage)
    try {
      await flushPromises()
      expect(wrapper.find('[data-testid="mature-syslog-sealed-storage"]').exists()).toBe(false)
      const vm = wrapper.vm as unknown as {performNative:(operation:'start'|'stop')=>Promise<void>}
      await vm.performNative('start')
      const panel = wrapper.get('[data-testid="mature-syslog-sealed-storage"]')
      expect(panel.text()).toContain('日志 3 条 / 2 段')
      expect(panel.text()).toContain('Raw 文件 456 B')
      expect(panel.text()).toContain('非局点总空间')
      expect(panel.text()).not.toContain('丢失')
      expect(wrapper.text()).toContain('TCP 容量拒绝连接 1 个（非日志丢失计数）')
      expect(wrapper.text()).toContain('TCP 已观测分帧拒绝=3')
      expect(wrapper.text()).toContain('其中明确截断的计数字节帧=1')
      expect(wrapper.text()).toContain('UDP 已检测截断数据报（未作为完整 Raw 保存）=2')
      expect(wrapper.text()).toContain('UDP 来源无效拒绝数据报=1')
      expect(wrapper.text()).toContain('未观测链路/系统丢失未知')
      await vm.performNative('stop')
      await nextTick()
      const stoppedPanel = wrapper.get('[data-testid="mature-syslog-sealed-storage"]')
      expect(stoppedPanel.text()).toContain('Raw 已封存')
      expect(stoppedPanel.text()).toContain('封存标记 321 B')
      expect(stoppedPanel.text()).toContain('已确认结构化事实 3 条')
      setActiveSiteContext({site_id:'99',display_name:'Other site',revision:'r2'})
      await flushPromises()
      expect(wrapper.find('[data-testid="mature-syslog-sealed-storage"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('polls actual protocol traffic without blocking stop and ignores stale in-flight statistics',async()=>{
    vi.useFakeTimers({toFake:['setInterval','clearInterval']})
    const received=(n:number,confirmed:number)=>({received_records:n,received_payload_bytes:n*10,
      raw_confirmed_records:confirmed,raw_confirmed_payload_bytes:confirmed*10,rejected_before_admission:0})
    const running={...readyStatus,runtime_owner:true,runtime_admission:false,state:'RUNNING',
      tcp_address:{host:'127.0.0.1',port:5514},udp_address:{host:'127.0.0.1',port:5514}}
    const emptyPreview={coverage:'LATEST_CONFIRMED_RAW_PREVIEW',total_count:0,has_more:false,items:[]}
    const initial={...running,live_raw_preview:emptyPreview,traffic:{TCP:{...received(1,0),active_connections:1,accepted_connections:1},UDP:received(2,1)}}
    const update={...running,live_raw_preview:{...emptyPreview,total_count:2,items:[
      {sequence:'1',received_ns:'1766400000000000000',transport:'TCP',source_ip:'127.0.0.1',source_port:5515,
       raw_byte_length:10,text_preview:'TCP-message',truncated:false},
      {sequence:'2',received_ns:'1766400000000000001',transport:'UDP',source_ip:'127.0.0.2',source_port:5516,
       raw_byte_length:300,text_preview:'<script>unsafe-looking-text</script>',truncated:true},
    ]},traffic:{TCP:{...received(3,2),active_connections:2,accepted_connections:3},UDP:received(4,2)}}
    const stopped={...readyStatus,runtime_owner:true,runtime_admission:true,state:'STOPPED',
      traffic:{TCP:{...received(3,3),active_connections:0,accepted_connections:3},UDP:received(4,4)}}
    let completePoll!:(value:unknown)=>void
    nativeApi.status.mockResolvedValueOnce(initial).mockResolvedValueOnce(update)
      .mockImplementationOnce(()=>new Promise(resolve=>{completePoll=resolve}))
    nativeApi.stop.mockResolvedValue(stopped)
    const wrapper=shallowMount(SyslogPage)
    try{
      await flushPromises()
      const stats=()=>wrapper.get('[data-testid="mature-syslog-traffic"]').text()
      expect(stats()).toContain('活动接收连接 1 / 累计接纳 1')
      expect(stats()).toContain('0 条 / 0 B')
      const live=()=>wrapper.get('[data-testid="mature-syslog-live-raw"]')
      expect(live().text()).toContain('尚无已确认 Raw 消息')
      await vi.advanceTimersByTimeAsync(2000);await flushPromises()
      expect(stats()).toContain('活动接收连接 2 / 累计接纳 3')
      expect(live().text()).toContain('本次共 2 条')
      expect(live().text()).toContain('TCP-message')
      expect(live().text()).toContain('未确认 Facts')
      expect(live().text()).toContain('<script>unsafe-looking-text</script>')
      expect(live().text()).toContain('（截断）')
      expect(live().find('script').exists()).toBe(false)
      expect(stats()).toContain('3 条 / 30 B')
      await vi.advanceTimersByTimeAsync(2000);await flushPromises()
      const signal=nativeApi.status.mock.calls[2]![2] as AbortSignal
      const vm=wrapper.vm as unknown as {performNative:(operation:'stop')=>Promise<void>}
      await vm.performNative('stop');await flushPromises()
      expect(signal.aborted).toBe(true)
      expect(nativeApi.stop).toHaveBeenCalledTimes(1)
      expect(stats()).toContain('活动接收连接 0 / 累计接纳 3')
      completePoll(update);await flushPromises()
      expect(stats()).toContain('活动接收连接 0 / 累计接纳 3')
      expect(wrapper.find('[data-testid="mature-syslog-live-raw"]').exists()).toBe(false)
      await vi.advanceTimersByTimeAsync(4000);await flushPromises()
      expect(nativeApi.status).toHaveBeenCalledTimes(3)
      setActiveSiteContext({site_id:'99',display_name:'Other site',revision:'r2'})
      await flushPromises()
      expect(wrapper.find('[data-testid="mature-syslog-traffic"]').exists()).toBe(false)
    }finally{wrapper.unmount();vi.useRealTimers()}
  })

  it('refreshes the latest sealed scope once when another product entry stops the listener',async()=>{
    vi.useFakeTimers({toFake:['setInterval','clearInterval']})
    const running={...readyStatus,runtime_owner:true,runtime_admission:false,state:'RUNNING',
      tcp_address:{host:'127.0.0.1',port:5514},udp_address:{host:'127.0.0.1',port:5514}}
    const stopped={...readyStatus,runtime_owner:true,runtime_admission:true,state:'STOPPED'}
    nativeApi.status.mockResolvedValueOnce(running).mockResolvedValueOnce(stopped)
    nativeApi.historyScope.mockResolvedValueOnce(historyScope).mockResolvedValueOnce({...historyScope,segment_id:'11'})
    const wrapper=shallowMount(SyslogPage)
    try{
      await flushPromises()
      await vi.advanceTimersByTimeAsync(2000);await flushPromises()
      expect(nativeApi.status).toHaveBeenCalledTimes(2)
      expect(nativeApi.historyScope).toHaveBeenCalledTimes(2)
      expect(wrapper.text()).toContain('已停止')
      const vm=wrapper.vm as unknown as {nativeHistoryScope:{segmentId:string}}
      expect(vm.nativeHistoryScope.segmentId).toBe('11')
      await vi.advanceTimersByTimeAsync(4000);await flushPromises()
      expect(nativeApi.status).toHaveBeenCalledTimes(2)
    }finally{wrapper.unmount();vi.useRealTimers()}
  })

  it('states the bounded older recovery continuation without claiming all prior runs recovered',async()=>{
    nativeApi.status.mockResolvedValue({...readyStatus,runtime_owner:true,runtime_admission:true,
      finalization_recovery:{state:'UNCONFIRMED',promoted_segments:0,examined_runs:4,unconfirmed_runs:4,more_candidates:true,checkpoint_state:'VERIFIED'}})
    const wrapper=shallowMount(SyslogPage)
    try {
      await flushPromises()
      const message=wrapper.get('[data-testid="mature-syslog-finalization-recovery"]').text()
      expect(message).toContain('本轮核查 4 个历史运行，仍未确认 4 个')
      expect(message).toContain('还有更早候选，下次启动监听时继续核查')
      expect(message).not.toContain('本轮已恢复')
    } finally {wrapper.unmount()}
  })

  it.each([
    ['UNCONFIRMED','恢复续页状态尚未确认'],
    ['RESET','旧恢复进度无效'],
  ] as const)('shows checkpoint %s without false recovery',async(checkpoint_state,text)=>{
    nativeApi.status.mockResolvedValue({...readyStatus,runtime_owner:true,runtime_admission:true,
      finalization_recovery:{state:'UNCONFIRMED',promoted_segments:0,examined_runs:4,unconfirmed_runs:4,more_candidates:true,checkpoint_state}})
    const wrapper=shallowMount(SyslogPage)
    try {
      await flushPromises()
      const message=wrapper.get('[data-testid="mature-syslog-finalization-recovery"]').text()
      expect(message).toContain(text)
      expect(message).not.toContain('本轮已恢复')
      if (checkpoint_state==='UNCONFIRMED') expect(message).not.toContain('下次启动监听时继续核查')
    } finally {wrapper.unmount()}
  })

  it.each([
    ['RECOVERED', '本轮已恢复 1 段'],
    ['PARTIAL', '其他未确认段仍保留原始数据'],
    ['UNCONFIRMED', '不将缺少证据的记录视为已恢复'],
  ])('shows prior finalization recovery %s independently from current run', async (state, text) => {
    const enrolled = {...readyStatus,runtime_owner:true,runtime_admission:true}
    nativeApi.status.mockResolvedValue(enrolled)
    nativeApi.reopen.mockResolvedValue({...enrolled,state:'RUNNING',runtime_admission:false,
      finalization_recovery:{state,promoted_segments:state==='UNCONFIRMED'?0:1}})
    const wrapper=shallowMount(SyslogPage)
    try {
      await flushPromises()
      expect(wrapper.find('[data-testid="mature-syslog-finalization-recovery"]').exists()).toBe(false)
      const vm=wrapper.vm as unknown as {performNative:(operation:'start'|'stop')=>Promise<void>}
      await vm.performNative('start')
      expect(wrapper.get('[data-testid="mature-syslog-finalization-recovery"]').text()).toContain(text)
      setActiveSiteContext({site_id:'99',display_name:'Other site',revision:'r2'})
      await flushPromises()
      expect(wrapper.find('[data-testid="mature-syslog-finalization-recovery"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it.each([
    [2,true,'旧任务封段 2 个','仍有候选未能核查'],
    [0,false,'本轮没有确认新增的旧任务终态','其他未核证记录及接收损失仍未知'],
    [-1,false,'本轮新增终态数量未核实','其他未核证记录及接收损失仍未知'],
  ] as const)('shows actual old unsealed task recovery independently of finalized Facts (%s)',async(count,more,expected,remaining)=>{
    const enrolled={...readyStatus,runtime_owner:true,runtime_admission:true,
      finalization_recovery:{state:'NONE',promoted_segments:0,abandoned_recovery_state:'NONE',abandoned_confirmed_segments:0,abandoned_more_segments:false}}
    nativeApi.status.mockResolvedValue(enrolled)
    nativeApi.reopen.mockResolvedValue({...enrolled,state:'RUNNING',runtime_admission:false,
      finalization_recovery:{...enrolled.finalization_recovery,abandoned_recovery_state:'UNCONFIRMED',abandoned_confirmed_segments:count,abandoned_more_segments:more}})
    const wrapper=shallowMount(SyslogPage)
    try {
      await flushPromises()
      expect(wrapper.find('[data-testid="mature-syslog-abandoned-recovery"]').exists()).toBe(false)
      const vm=wrapper.vm as unknown as {performNative:(op:'start'|'stop')=>Promise<void>}
      await vm.performNative('start')
      const panel=wrapper.get('[data-testid="mature-syslog-abandoned-recovery"]').text()
      expect(panel).toContain('异常退出的旧 Syslog 运行（未封存）')
      expect(panel).toContain(expected);expect(panel).toContain(remaining)
      expect(panel).toContain('不代表 Facts 已提交、采集完整或旧运行已归档')
      expect(panel).toContain('历史任务中选择 Syslog、排空未确认')
      expect(wrapper.find('[data-testid="mature-syslog-finalization-recovery"]').exists()).toBe(false)
      setActiveSiteContext({site_id:'99',display_name:'Other site',revision:'r2'});await flushPromises()
      expect(wrapper.find('[data-testid="mature-syslog-abandoned-recovery"]').exists()).toBe(false)
    }finally{wrapper.unmount()}
  })

  describe('current native Syslog committed preview', () => {
    const stopped = {
      ...readyStatus, state: 'STOPPED', runtime_owner: true, resources_released: true, confirmed_facts: 130,
      storage: { closed: true, sealed_segments: 2, sealed_records: 130, message_payload_bytes: 2000,
        raw_file_bytes: 3000, receipt_file_bytes: 900, close_marker_bytes: 100 },
    }
    const preview = {
      ...binding, coverage: 'LATEST_COMMITTED_PREVIEW', count: 128, total_count: 130, has_more: true,
      readback: Array.from({ length: 128 }, (_, index) => ({ ...facts[index % 2], sequence: index + 3,
        received_ns: 1766383200000000000, message: index === 0 ? '<recent UDP message>' : 'stored preview message' })),
    }
    const readButton = '[data-testid="mature-syslog-committed-preview-query"]'
    const rows = '[data-testid="mature-syslog-committed-preview-rows"]'
    const mountPreview = () => shallowMount(SyslogPage, { global: { stubs: {
      SyslogCommittedPreview: false,
      ElButton: { template: '<button type="button"><slot /></button>' },
    } } })

    it('reads the capped current preview after stop without a fixed history segment', async () => {
      nativeApi.status.mockResolvedValue({ ...stopped, state: 'RUNNING', resources_released: false,
        address: { host: '0.0.0.0', port: 5514 }, storage: { ...stopped.storage, closed: false } })
      nativeApi.stop.mockResolvedValue(stopped)
      nativeApi.historyScope.mockResolvedValue({})
      nativeApi.readback.mockResolvedValue(preview)
      const wrapper = mountPreview()
      try {
        await flushPromises()
        expect(wrapper.find(readButton).exists()).toBe(false)
        await (wrapper.vm as unknown as { performNative: (action: 'stop') => Promise<void> }).performNative('stop')
        expect(nativeApi.readback).not.toHaveBeenCalled()
        await wrapper.get(readButton).trigger('click')
        await flushPromises()
        expect(nativeApi.readback).toHaveBeenCalledExactlyOnceWith(scope.siteId, scope.launchId, expect.any(AbortSignal))
        expect(nativeApi.history).not.toHaveBeenCalled()
        expect(wrapper.get(rows).findAll('tbody tr')).toHaveLength(128)
        expect(wrapper.get(rows).text()).toContain('<recent UDP message>')
        expect(wrapper.get(rows).html()).toContain('&lt;recent UDP message&gt;')
        expect(wrapper.get(rows).text()).not.toContain('设备 4')
        expect(wrapper.text()).toContain('128 / 130')
      } finally { wrapper.unmount() }
    })

    it('still selects the existing fixed History controls when a segment is authorized', async () => {
      nativeApi.status.mockResolvedValue(stopped)
      const wrapper = mountPreview()
      try {
        await flushPromises()
        expect(wrapper.find(readButton).exists()).toBe(false)
        expect(wrapper.find('[data-testid="mature-syslog-history-query"]').exists()).toBe(true)
        expect(nativeApi.readback).not.toHaveBeenCalled()
      } finally { wrapper.unmount() }
    })

    it.each([{ launch_id: 'f'.repeat(32) }, { coverage: undefined }, { total_count: 129 }, { has_more: false }, { readback: [{ ...preview.readback[0], transport: 'SSH' }, ...preview.readback.slice(1)] }])(
      'rejects an invalid current preview response %j', async override => {
        nativeApi.status.mockResolvedValue(stopped)
        nativeApi.historyScope.mockResolvedValue({})
        nativeApi.readback.mockResolvedValue({ ...preview, ...override })
        const wrapper = mountPreview()
        try {
          await flushPromises()
          await wrapper.get(readButton).trigger('click')
          await flushPromises()
          expect(wrapper.find(rows).exists()).toBe(false)
          expect(wrapper.text()).toContain('封存预览未能核对')
        } finally { wrapper.unmount() }
      })

    it.each([{ runtime_owner: false }, { resources_released: false }, { confirmed_facts: 0 },
      { storage: { ...stopped.storage, closed: false } }, { tcp_address: { host: '127.0.0.1', port: 5514 } }])(
      'hides the read action without confirmed stop and sealing %j', async override => {
        nativeApi.status.mockResolvedValue({ ...stopped, ...override })
        nativeApi.historyScope.mockResolvedValue({})
        const wrapper = mountPreview()
        try {
          await flushPromises()
          expect(wrapper.find(readButton).exists()).toBe(false)
          expect(nativeApi.readback).not.toHaveBeenCalled()
        } finally { wrapper.unmount() }
      })

    it('clears a previously loaded preview if the next request is denied', async () => {
      nativeApi.status.mockResolvedValue(stopped)
      nativeApi.historyScope.mockResolvedValue({})
      nativeApi.readback.mockResolvedValueOnce(preview).mockRejectedValueOnce({ status: 403 })
      const wrapper = mountPreview()
      try {
        await flushPromises()
        await wrapper.get(readButton).trigger('click')
        await flushPromises()
        expect(wrapper.find(rows).exists()).toBe(true)
        await wrapper.get(readButton).trigger('click')
        await flushPromises()
        expect(wrapper.find(rows).exists()).toBe(false)
        expect(wrapper.text()).toContain('封存预览未能核对')
      } finally { wrapper.unmount() }
    })

    it('cancels the preview when the same launch reopens the listener', async () => {
      nativeApi.status.mockResolvedValue({ ...stopped, runtime_admission: true })
      nativeApi.historyScope.mockResolvedValue({})
      let finish!: (value: unknown) => void
      nativeApi.readback.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      const wrapper = mountPreview()
      try {
        await flushPromises()
        await wrapper.get(readButton).trigger('click')
        const signal = nativeApi.readback.mock.calls[0][2] as AbortSignal
        await (wrapper.vm as unknown as { performNative: (action: 'start') => Promise<void> }).performNative('start')
        await flushPromises()
        expect(nativeApi.reopen).toHaveBeenCalledExactlyOnceWith(scope.siteId, scope.launchId, expect.any(AbortSignal))
        expect(signal.aborted).toBe(true)
        finish(preview)
        await flushPromises()
        expect(wrapper.find(rows).exists()).toBe(false)
        expect(wrapper.find(readButton).exists()).toBe(false)
      } finally { wrapper.unmount() }
    })

    it('cancels a pending preview when switching sites and discards the old reply', async () => {
      nativeApi.status.mockResolvedValue(stopped)
      nativeApi.historyScope.mockResolvedValue({})
      let finish!: (value: unknown) => void
      nativeApi.readback.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      const wrapper = mountPreview()
      try {
        await flushPromises()
        await wrapper.get(readButton).trigger('click')
        const signal = nativeApi.readback.mock.calls[0][2] as AbortSignal
        setActiveSiteContext({ site_id: '99', display_name: 'Other site', revision: 'r2' })
        await flushPromises()
        expect(signal.aborted).toBe(true)
        finish(preview)
        await flushPromises()
        expect(wrapper.find(rows).exists()).toBe(false)
        expect(wrapper.find(readButton).exists()).toBe(false)
      } finally { wrapper.unmount() }
    })
  })

  it('does not call native APIs when Host scope and active site disagree', async () => {
    setActiveSiteContext({ site_id: '99', display_name: 'Wrong site', revision: 'r1' })
    const wrapper = shallowMount(SyslogPage)
    await flushPromises()
    expect(nativeApi.status).not.toHaveBeenCalled()
    expect(nativeApi.config).not.toHaveBeenCalled()
    expect((wrapper.vm as unknown as { nativeError: string }).nativeError).toContain('当前局点暂时无法进行 Syslog')
    wrapper.unmount()
  })
})
