// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { ref, nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearSiteContext, setActiveSiteContext } from '../../stores/siteContext'
import SyslogPage from './SyslogPage.vue'

const nativeApi = vi.hoisted(() => ({
  config: vi.fn(), save: vi.fn(), status: vi.fn(), historyScope: vi.fn(), history: vi.fn(), readback: vi.fn(), reopen: vi.fn(), stop: vi.fn(),
}))
const runtime = vi.hoisted(() => ({
  config: {} as { integerPersistentReadOnly?: { siteId: string; launchId: string } },
  listener: undefined as (() => void) | undefined,
}))
const context = vi.hoisted(() => ({ current: {} as Record<string, unknown> }))

vi.mock('./useGroundUnattended', () => ({ useGroundContext: () => context.current }))
vi.mock('../../api/v2IntegerSyslog', () => ({
  getIntegerSyslogConfig: nativeApi.config,
  saveIntegerSyslogConfig: nativeApi.save,
  getIntegerSyslogStatus: nativeApi.status,
  getIntegerSyslogHistoryScope: nativeApi.historyScope,
  getIntegerSyslogHistory: nativeApi.history,
  getIntegerSyslogReadback: nativeApi.readback,
  reopenIntegerSyslog: nativeApi.reopen,
  stopIntegerSyslog: nativeApi.stop,
}))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => runtime.config,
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
})

afterEach(() => { runtime.config = {}; runtime.listener = undefined; clearSiteContext(); vi.resetAllMocks() })

describe('mature Syslog native page', () => {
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
      expect(vm.nativeDraft).toBeUndefined()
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
      rawStreamId: historyScope.raw_stream_id, segmentId: historyScope.segment_id,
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

  it('displays only the current verified Raw storage counts and keeps them separate from reported loss', async () => {
    const enrolled = {...readyStatus, runtime_owner:true, runtime_admission:true, storage:{}}
    const storage = {sealed_segments:2, sealed_records:3, message_payload_bytes:123, raw_file_bytes:456,
      receipt_file_bytes:789, close_marker_bytes:0, closed:false}
    nativeApi.status.mockResolvedValue(enrolled)
    nativeApi.reopen.mockResolvedValue({...enrolled, storage, state:'RUNNING', runtime_admission:false})
    nativeApi.stop.mockResolvedValue({...enrolled, state:'STOPPED', storage:{...storage, close_marker_bytes:321, closed:true}})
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
      await vm.performNative('stop')
      await nextTick()
      const stoppedPanel = wrapper.get('[data-testid="mature-syslog-sealed-storage"]')
      expect(stoppedPanel.text()).toContain('Raw 已封存')
      expect(stoppedPanel.text()).toContain('封存标记 321 B')
      setActiveSiteContext({site_id:'99',display_name:'Other site',revision:'r2'})
      await flushPromises()
      expect(wrapper.find('[data-testid="mature-syslog-sealed-storage"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it.each([
    ['RECOVERED', '上次归档已恢复 1 段'],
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
