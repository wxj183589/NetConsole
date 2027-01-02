// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setRendererFeaturesForTest } from '../../features'
import { ApiRequestError } from '../../api/client'
import { clearSiteContext, setActiveSiteContext } from '../../stores/siteContext'
import HeartbeatPage from './HeartbeatPage.vue'
import OverviewPage from './OverviewPage.vue'

const api = vi.hoisted(() => ({ heartbeat: vi.fn(), timeline: vi.fn(), syslog: vi.fn() }))
const nativeApi = vi.hoisted(() => ({ devices: vi.fn(), device: vi.fn(), status: vi.fn(), start: vi.fn(), stop: vi.fn(), readback: vi.fn(), current: vi.fn(), historyScope: vi.fn(), history: vi.fn(), historyRaw: vi.fn() }))
const runtime = vi.hoisted(() => ({ config: {} as { integerPersistentReadOnly?: { siteId: string; launchId: string } }, listener: undefined as (() => void) | undefined }))
const fileDownload = vi.hoisted(() => ({ download: vi.fn() }))
const injected = vi.hoisted(() => ({ current: {} as Record<string, unknown> }))
vi.mock('../../api/groundUnattended', () => ({ getGroundHeartbeat: api.heartbeat, listGroundTimeline: api.timeline, requestGroundSyslogControl: api.syslog }))
vi.mock('../../api/v2IntegerHeartbeat', () => ({
  getIntegerHeartbeatStatus: nativeApi.status,
  startIntegerHeartbeat: nativeApi.start,
  stopIntegerHeartbeat: nativeApi.stop,
  getIntegerHeartbeatReadback: nativeApi.readback,
  getIntegerHeartbeatCurrent: nativeApi.current,
  getIntegerHeartbeatHistoryScope: nativeApi.historyScope,
  getIntegerHeartbeatHistory: nativeApi.history,
  getIntegerHeartbeatHistoryRaw: nativeApi.historyRaw,
  integerHeartbeatIdText: (value: unknown) => String(value),
}))
vi.mock('../../api/v2IntegerCatalog', async original => ({
  ...await original<typeof import('../../api/v2IntegerCatalog')>(),
  listIntegerCatalogDevices: nativeApi.devices, getIntegerCatalogDevice: nativeApi.device,
}))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => runtime.config,
  downloadBackendResource: fileDownload.download,
  onPlatformRuntimeStatusChanged: (listener: () => void) => { runtime.listener = listener; return () => { if (runtime.listener === listener) runtime.listener = undefined } },
}))
vi.mock('./useGroundUnattended', () => ({ useGroundContext: () => injected.current }))
vi.mock('../../composables/useExternalTerminalLauncher', () => ({ useExternalTerminalLauncher: () => ({}) }))
const internalConsole = vi.hoisted(() => ({ openDeviceConsoleTab: vi.fn() }))
vi.mock('../../composables/useDeviceConsoleTab', () => ({ useDeviceConsoleTab: () => internalConsole }))

const snapshot = {
  run_id: 'run-1', run_state: 'RUNNING', mr_counts: { ONLINE: 1, OFFLINE: 0 },
  train_counts: { BOTH_ONLINE: 1, CT_ONLY: 1, TRAIN_OFFLINE: 1 }, trains: [{ train_id: 't1', train_no: '001', status: 'CT_ONLY' }],
  mrs: [{ mr_uuid: 'mr-1', train_id: 't1', train_no: '001', mr_name: 'Mock CT', role: 'CT', status: 'ONLINE', engine_state: 'RUNNING', unreachable_since: '', last_success_at: '2026-01-01', last_recovery_at: '', consecutive_recovery_successes: 0, updated_at: '2026-01-01', ip_states: [
    { ip: '192.0.2.1', sent_count: 10, received_count: 8, lost_count: 2, avg_rtt_ms: 2 },
    { ip: '192.0.2.2', sent_count: 10, received_count: 10, lost_count: 0, avg_rtt_ms: 1 },
  ] }],
}
const pingTargets = [{ mr_id: 'mr-1', target_ip: '192.0.2.1' }, { mr_id: 'mr-1', target_ip: '192.0.2.2' }]
const props = { trains: [], pingTargets, trainColumns: [], pingColumns: [], trainFilter: '', pingFilter: { query: '', endpoint: '', station: '', section: '', minLoss: 0 }, locationStats: { ap: 0, station: 0, unmatched: 0, excluded: 0 }, statusLabel: String, statusType: () => 'info', endpoint: () => undefined, endpointRadioTooltip: () => '', controlSourceLabel: String }
const global = {
  renderStubDefaultSlot: true,
  stubs: {
    NcDataTable: { props: ['data'], template: '<div><slot v-if="data.length" name="cell-actions" :row="data[0]" /></div>' },
    ElButton: { emits: ['click'], template: '<button @click="$emit(\'click\')"><slot /></button>' },
    ElDrawer: { props: ['modelValue'], template: '<div v-if="modelValue"><slot /></div>' },
    ElDescriptionsItem: { template: '<div><slot /></div>' },
    ElTableColumn: { template: '<div />' },
  },
}

beforeEach(() => {
  vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue(undefined as never)
  setRendererFeaturesForTest({ 'module.console': { visible: true, enabled: true }, 'ground_unattended.quick_ping': { visible: true, enabled: true }, 'capability.ground_unattended.quick_ping': { visible: true, enabled: true } })
  injected.current = {
    activeTab: ref('heartbeat'), pageVisible: ref(true), pageActivated: ref(true), selectedRunId: ref('run-1'), quickContextRevision: ref(0),
    status: ref(null), profile: ref({ syslog_server_ip: '192.0.2.200', syslog_server_port: 514 }), health: ref(null), syslogTransport: ref(null), syslogTransportLoading: ref(false),
    t: (_key: string, fallback: string) => fallback, statusType: () => 'info', bytes: String,
    groundStatusLabel: String, groundRunModeLabel: String,
  }
  api.heartbeat.mockResolvedValue(snapshot)
  api.timeline.mockResolvedValue({ items: [{ event_id: 1, severity: 'error', event_type: 'deep_scheduler_failed', title: '深采失败', message: 'mock', ts: '2026-01-01' }], total: 1 })
})
afterEach(() => { vi.restoreAllMocks(); vi.clearAllMocks(); vi.useRealTimers(); runtime.config = {}; runtime.listener = undefined; clearSiteContext() })

describe('persisted heartbeat UI', () => {
  it('starts only selected enrolled native Heartbeat target without a per-run approval', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] })
    const scope = { siteId: '41', launchId: 'a'.repeat(32) }
    const binding = {model:'netconsole-v2-integer', schema_version:1, site_id:'41', launch_id:scope.launchId}
    const flags = {runtime_selection_required:true, runtime_admission:true}
    const target = {device_id:'4', address_id:'5', role:'BACKUP', address:'127.0.0.2', source_id:'2', generation_id:'3'}
    const ready = {...binding, ...flags, run_id:null, state:'READY', drained:true, drain_unconfirmed:false}
    const completed = {...binding,...flags,run_id:'7',target,state:'COMPLETED',drained:true,drain_unconfirmed:false}
    const device = {device_id:'4',name:'Synthetic MR',kind:'mr',org_id:null,retired:false}
    runtime.config = {integerPersistentReadOnly:scope}
    setActiveSiteContext({site_id:'41',display_name:'Synthetic site',revision:'r1'})
    nativeApi.status.mockResolvedValue(ready)
    nativeApi.historyScope.mockResolvedValue(binding)
    nativeApi.devices.mockResolvedValue({...binding,items:[device],next_cursor:null,has_more:false})
    nativeApi.device.mockResolvedValue({...binding,device,addresses:{items:[{address_id:'5',role:'BACKUP',address:'127.0.0.2'}]}})
    nativeApi.start.mockResolvedValue(completed)
    nativeApi.readback.mockResolvedValue({...binding,run_id:'7',count:1,readback:[{...binding,run_id:'7',device_id:'4',address_id:'5',role:'BACKUP',sequence:'1',source_id:'2',generation_id:'3',received_at:'2026-12-22T05:00:00Z',probe_sequence:0,outcome:'REPLY',rtt_ms:4,timeout_ms:1000}]})
    nativeApi.current.mockResolvedValue({...binding,count:1,current:[{device_id:'4',address_id:'5',role:'BACKUP',source_id:'2',generation_id:'3',status:'REPLY',run_id:'7',sequence:'1',target:'127.0.0.2',received_at:'2026-12-22T05:00:00Z',probe_sequence:0,rtt_ms:4,timeout_ms:1000,receipt_sha256:'a'.repeat(64),fresh_for_ms:1000}]})
    const wrapper = shallowMount(HeartbeatPage, {props:props as never,global})
    try {
      await flushPromises()
      const vm = wrapper.vm as unknown as {nativeCanStart:boolean;nativeFacts:unknown[];selectNativeDevice:(id:string)=>Promise<void>;selectNativeAddress:(id:string)=>void;performNative:(operation:'start')=>Promise<void>}
      expect(vm.nativeCanStart).toBe(false)
      await vm.performNative('start')
      expect(nativeApi.start).not.toHaveBeenCalled()
      await vm.selectNativeDevice('4')
      vm.selectNativeAddress('5')
      expect(vm.nativeCanStart).toBe(true)
      await vm.performNative('start')
      expect(nativeApi.start).toHaveBeenCalledExactlyOnceWith(scope,expect.any(AbortSignal),{deviceId:'4',addressId:'5'})
      expect(vm.nativeFacts).toHaveLength(1)
      expect(nativeApi.current).toHaveBeenCalledOnce()
      expect(wrapper.find('[data-testid="heartbeat-current"]').text()).toContain('最新收到回复')
      await vi.advanceTimersByTimeAsync(1000)
      expect(wrapper.find('[data-testid="heartbeat-current"]').text()).toContain('观测已过期')
      expect(wrapper.find('[data-testid="mature-heartbeat-facts"]').text()).toContain('成功')
      expect(nativeApi.current).toHaveBeenCalledOnce()
      expect(wrapper.text()).toContain('当前已接纳目标：备用 · 127.0.0.2')
      expect(api.heartbeat).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('reads the last verified Current even when the failed window has no verified samples', async () => {
    const scope = { siteId: '41', launchId: 'a'.repeat(32) }
    const binding = { model: 'netconsole-v2-integer', schema_version: 1, site_id: '41', launch_id: scope.launchId }
    const target = { device_id: '4', address_id: '5', role: 'BACKUP', source_id: '2', generation_id: '3' }
    const status = { ...binding, state: 'FAILED', drained: true, run_id: '8', runtime_selection_required: true,
      runtime_admission: true, drain_unconfirmed: false, target: { ...target, address: '127.0.0.2' } }
    runtime.config = { integerPersistentReadOnly: scope }
    setActiveSiteContext({ site_id: '41', display_name: 'Synthetic site', revision: 'r1' })
    nativeApi.status.mockResolvedValue(status)
    nativeApi.historyScope.mockResolvedValue(binding)
    nativeApi.devices.mockResolvedValue({ ...binding, items: [], next_cursor: null, has_more: false })
    nativeApi.readback.mockResolvedValue({ ...binding, run_id: '8', count: 0, readback: [] })
    nativeApi.current.mockResolvedValue({ ...binding, count: 1, current: [{ ...target, status: 'REPLY', run_id: '7',
      received_at: '2026-12-22T05:00:00Z', rtt_ms: 4, fresh_for_ms: 5000 }] })
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    try {
      await flushPromises()
      expect(nativeApi.current).toHaveBeenCalledExactlyOnceWith(scope, [target], expect.any(AbortSignal))
      expect(wrapper.text()).toContain('当前状态：失败')
      expect(wrapper.find('[data-testid="heartbeat-current"]').text()).toContain('最新收到回复')
      expect(wrapper.find('[data-testid="mature-heartbeat-facts"]').exists()).toBe(false)
      nativeApi.readback.mockRejectedValueOnce(new ApiRequestError('Facts unavailable', 503))
      nativeApi.current.mockRejectedValueOnce(new ApiRequestError('generation changed', 403))
      const vm = wrapper.vm as unknown as { performNative: (operation: 'readback') => Promise<void> }
      await vm.performNative('readback')
      expect(wrapper.find('[data-testid="heartbeat-current"]').exists()).toBe(false)
      expect(wrapper.text()).toContain('当前状态：失败')
    } finally { wrapper.unmount() }
  })

  it('explains a rejected ordinary stop when the current window is controlled by unattended capture',async()=>{
    const scope={siteId:'41',launchId:'a'.repeat(32)}
    const binding={model:'netconsole-v2-integer',schema_version:1,site_id:scope.siteId,launch_id:scope.launchId,run_id:'7'}
    runtime.config={integerPersistentReadOnly:scope}
    setActiveSiteContext({site_id:scope.siteId,display_name:'Synthetic site',revision:'r1'})
    nativeApi.status.mockResolvedValue({...binding,state:'RUNNING',drained:false,drain_unconfirmed:false})
    nativeApi.historyScope.mockResolvedValue(binding)
    nativeApi.stop.mockRejectedValueOnce(new ApiRequestError('Heartbeat belongs to unattended capture or an existing stop; use the current task or unattended workspace',409))
    const wrapper=shallowMount(HeartbeatPage,{props:props as never,global})
    try{
      await flushPromises()
      const vm=wrapper.vm as unknown as {nativeCanStop:boolean;nativeError:string;performNative:(operation:'stop')=>Promise<void>}
      expect(vm.nativeCanStop).toBe(true)
      await vm.performNative('stop')
      expect(nativeApi.stop).toHaveBeenCalledTimes(1)
      expect(vm.nativeError).toContain('请在任务中心或无人值守中确认')
      expect(vm.nativeError).not.toContain('范围已变化')
    }finally{wrapper.unmount()}
  })

  it('allows a pending native start to be cancelled immediately and ignores its late running response',async()=>{
    const scope={siteId:'41',launchId:'a'.repeat(32)}
    const binding={model:'netconsole-v2-integer',schema_version:1,site_id:scope.siteId,launch_id:scope.launchId,run_id:'7'}
    runtime.config={integerPersistentReadOnly:scope}
    setActiveSiteContext({site_id:scope.siteId,display_name:'Synthetic site',revision:'r1'})
    nativeApi.status.mockResolvedValue({...binding,run_id:null,state:'READY',drained:true,drain_unconfirmed:false})
    nativeApi.historyScope.mockResolvedValue(binding)
    let release!:(value:unknown)=>void
    nativeApi.start.mockReturnValueOnce(new Promise(resolve=>release=resolve))
    nativeApi.stop.mockResolvedValueOnce({...binding,state:'STOPPED',drained:true,drain_unconfirmed:false})
    const wrapper=shallowMount(HeartbeatPage,{props:props as never,global})
    try{
      await flushPromises()
      const vm=wrapper.vm as unknown as {nativeCanStop:boolean;nativeStatus:{state:string};nativeMayNeedStop:boolean;performNative:(operation:'start'|'stop')=>Promise<void>}
      const starting=vm.performNative('start')
      await flushPromises()
      expect(nativeApi.start).toHaveBeenCalledTimes(1)
      expect(vm.nativeCanStop).toBe(true)
      const signal=nativeApi.start.mock.calls[0]![1] as AbortSignal
      await vm.performNative('stop')
      expect(signal.aborted).toBe(true)
      expect(nativeApi.stop).toHaveBeenCalledTimes(1)
      expect(vm.nativeStatus.state).toBe('STOPPED')
      release({...binding,state:'RUNNING',drained:false,drain_unconfirmed:false})
      await starting
      expect(vm.nativeStatus.state).toBe('STOPPED')
      expect(vm.nativeMayNeedStop).toBe(false)
    }finally{release?.({...binding,state:'RUNNING',drained:false});wrapper.unmount()}
  })

  it('uses the mature Heartbeat page for trusted native start, stop, facts and filtered history', async () => {
    const scope = { siteId: '41', launchId: 'a'.repeat(32) }
    const binding = { model: 'netconsole-v2-integer', schema_version: 1, site_id: scope.siteId, launch_id: scope.launchId, run_id: '7' }
    const fact = { ...binding, sequence: '1', source_id: '2', generation_id: '3', device_id: '4', address_id: '5', role: 'PRIMARY', received_at: '2026-12-22T05:00:00Z', probe_sequence: 0, outcome: 'REPLY', rtt_ms: 4, timeout_ms: 100 }
    runtime.config = { integerPersistentReadOnly: scope }
    setActiveSiteContext({ site_id: scope.siteId, display_name: 'Synthetic site', revision: 'r1' })
    nativeApi.status.mockResolvedValue({ ...binding, state: 'READY', drained: true, drain_unconfirmed: false })
    nativeApi.historyScope.mockResolvedValue({ site_id: scope.siteId, launch_id: scope.launchId, prior_launch_id: 'b'.repeat(32), run_id: '8' })
    nativeApi.start.mockResolvedValue({ ...binding, state: 'RUNNING', drained: false, drain_unconfirmed: false })
    nativeApi.stop.mockResolvedValue({ ...binding, state: 'COMPLETED', drained: true, drain_unconfirmed: false })
    nativeApi.readback.mockResolvedValue({ ...binding, readback: [fact], count: 1 })
    nativeApi.history.mockResolvedValue({ ...binding, prior_launch_id: 'b'.repeat(32), items: [{ sequence: '1', projection: 'FACT', fact }], count: 1, has_more: false, next_cursor: null })
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      nativeCanStart: boolean; nativeCanStop: boolean; nativeFacts: unknown[]; nativeHistoryRange: Date[]; nativeMode: boolean
      nativeStatus: unknown; nativeStatusCurrent: boolean; nativeBusy: string; nativeError: string
      nativeVisibleHistory: unknown[]; performNative: (operation: 'start' | 'stop') => Promise<void>; loadNativeHistory: () => Promise<void>
    }
    expect(vm.nativeCanStart).toBe(true)
    await vm.performNative('start')
    expect(vm.nativeCanStop).toBe(true)
    await vm.performNative('stop')
    expect(nativeApi.start).toHaveBeenCalledWith(scope, expect.any(AbortSignal))
    expect(nativeApi.stop).toHaveBeenCalledWith(scope, expect.any(AbortSignal))
    expect(vm.nativeFacts).toHaveLength(1)
    expect(wrapper.find('[data-testid="mature-heartbeat-facts"]').exists()).toBe(true)
    await vm.loadNativeHistory()
    expect(nativeApi.history).toHaveBeenCalledWith(scope, 'b'.repeat(32), '8', expect.objectContaining({ limit: 32 }))
    expect(vm.nativeVisibleHistory).toHaveLength(1)
    vm.nativeHistoryRange = [new Date('2026-12-22T06:00:00Z'), new Date('2026-12-22T07:00:00Z')]
    await flushPromises()
    expect(vm.nativeVisibleHistory).toHaveLength(0)
    expect(wrapper.text()).not.toContain('V2IntegerHeartbeatView')
    wrapper.unmount()
  })

  it('keeps verified Heartbeat history rows and retries the same continuation after a read error', async () => {
    const scope = { siteId: '41', launchId: 'a'.repeat(32) }
    const historyScope = { site_id: scope.siteId, launch_id: scope.launchId, prior_launch_id: 'b'.repeat(32), run_id: '8' }
    runtime.config = { integerPersistentReadOnly: scope }
    setActiveSiteContext({ site_id: scope.siteId, display_name: 'Synthetic site', revision: 'r1' })
    nativeApi.status.mockResolvedValue({ ...historyScope, state: 'READY', drained: true, drain_unconfirmed: false })
    nativeApi.historyScope.mockResolvedValue(historyScope)
    const historyItems = (first: number) => Array.from({ length: 32 }, (_unused, index) => ({
      sequence: String(first + index), projection: 'RAW_ONLY', fact: null,
    }))
    nativeApi.history.mockReset()
      .mockResolvedValueOnce({ items: historyItems(1), has_more: true, next_cursor: '32' })
      .mockRejectedValueOnce(new Error('历史暂时不可用'))
      .mockResolvedValueOnce({ items: historyItems(33), has_more: true, next_cursor: '64' })
      .mockRejectedValueOnce(new ApiRequestError('历史授权已撤销', 403))
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    const action = (text: string) => wrapper.findAll('button').find(button => button.text() === text)!
    const rows = () => wrapper.findAll('[data-testid="mature-heartbeat-history"] tbody tr')
    try {
      await flushPromises()
      await action('读取历史记录').trigger('click'); await flushPromises()
      expect(rows()).toHaveLength(32)
      await action('继续加载').trigger('click'); await flushPromises()
      expect(rows()).toHaveLength(32)
      expect(wrapper.get('el-alert-stub').attributes('title')).toContain('已读取记录保持不变')
      await action('重试继续加载').trigger('click'); await flushPromises()
      expect(rows()).toHaveLength(64)
      for (const call of nativeApi.history.mock.calls.slice(1)) {
        expect(call).toEqual([scope, historyScope.prior_launch_id, '8', expect.objectContaining({ afterSequence: '32' })])
      }
      await action('继续加载').trigger('click'); await flushPromises()
      expect(nativeApi.history).toHaveBeenLastCalledWith(scope, historyScope.prior_launch_id, '8', expect.objectContaining({ afterSequence: '64' }))
      expect(rows()).toHaveLength(0)
      expect(action('继续加载')).toBeUndefined()
      expect(wrapper.get('el-alert-stub').attributes('title')).toBe('历史授权已撤销')
    } finally { wrapper.unmount() }
  })

  it('replays a RAW_ONLY history slot only after an explicit click and renders verified UTF-8 text', async () => {
    const scope = { siteId: '41', launchId: 'a'.repeat(32) }
    const historyScope = { site_id: scope.siteId, launch_id: scope.launchId, prior_launch_id: 'b'.repeat(32), run_id: '8' }
    runtime.config = { integerPersistentReadOnly: scope }
    setActiveSiteContext({ site_id: scope.siteId, display_name: 'Synthetic site', revision: 'r1' })
    nativeApi.status.mockResolvedValue({ ...historyScope, state: 'READY', drained: true, drain_unconfirmed: false })
    nativeApi.historyScope.mockResolvedValue(historyScope)
    const item = { sequence: '1', projection: 'RAW_ONLY' as const, fact: null }
    nativeApi.history.mockResolvedValue({ items: [item], has_more: false, next_cursor: null })
    nativeApi.historyRaw.mockResolvedValue(new TextEncoder().encode('raw output\r\n'))
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    try {
      await flushPromises()
      const historyButton = wrapper.findAll('button').find(button => button.text() === '读取历史记录')!
      await historyButton.trigger('click'); await flushPromises()
      expect(nativeApi.historyRaw).not.toHaveBeenCalled()
      const replay = wrapper.findAll('button').find(button => button.text() === '查看 Raw')!
      await replay.trigger('click'); await flushPromises()
      expect(nativeApi.historyRaw).toHaveBeenCalledWith(scope, historyScope.prior_launch_id, historyScope.run_id, item, expect.any(AbortSignal))
      expect(wrapper.get('[data-testid="heartbeat-raw-1"]').text()).toContain('raw output')
      fileDownload.download.mockResolvedValue({ status: 'saved', filePath: 'heartbeat-8-1.raw' })
      const save = wrapper.findAll('button').find(button => button.text() === '保存 Raw')!
      await save.trigger('click'); await flushPromises()
      expect(fileDownload.download).toHaveBeenCalledWith(expect.objectContaining({
        apiPath: '/api/v2/integer/heartbeat/history',
        query: { site_id: '41', launch_id: scope.launchId, prior_launch_id: historyScope.prior_launch_id, run_id: '8', sequence: '1' },
        suggestedName: 'heartbeat-8-1.raw',
      }))
      expect(wrapper.get('el-alert-stub').attributes('title')).toBe('Heartbeat 历史 Raw 已保存。')
    } finally { wrapper.unmount() }
  })

  it('replays and saves the exact Raw slot for a FACT history row after an explicit click', async () => {
    const scope = { siteId: '41', launchId: 'a'.repeat(32) }
    const historyScope = { site_id: scope.siteId, launch_id: scope.launchId, prior_launch_id: 'b'.repeat(32), run_id: '8' }
    runtime.config = { integerPersistentReadOnly: scope }
    setActiveSiteContext({ site_id: scope.siteId, display_name: 'Synthetic site', revision: 'r1' })
    nativeApi.status.mockResolvedValue({ ...historyScope, state: 'READY', drained: true, drain_unconfirmed: false })
    nativeApi.historyScope.mockResolvedValue(historyScope)
    const item = { sequence: 2, projection: 'FACT' as const, fact: {
      run_id: '8', sequence: 2, site_id: '41', source_id: '3', generation_id: '4', device_id: '5', address_id: '6',
      role: 'PRIMARY' as const, received_at: '2026-12-22T00:00:00.000Z', probe_sequence: '1',
      outcome: 'REPLY' as const, rtt_ms: 12, timeout_ms: 100,
    } }
    nativeApi.history.mockResolvedValue({ items: [item], has_more: false, next_cursor: null })
    nativeApi.historyRaw.mockResolvedValue(new TextEncoder().encode('verified fact raw\r\n'))
    fileDownload.download.mockResolvedValue({ status: 'saved', filePath: 'heartbeat-8-2.raw' })
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    try {
      await flushPromises()
      await wrapper.findAll('button').find(button => button.text() === '读取历史记录')!.trigger('click')
      await flushPromises()
      expect(nativeApi.historyRaw).not.toHaveBeenCalled()
      await wrapper.get('[data-testid="heartbeat-history-raw-2"]').trigger('click')
      await flushPromises()
      expect(nativeApi.historyRaw).toHaveBeenCalledWith(scope, historyScope.prior_launch_id, historyScope.run_id, item, expect.any(AbortSignal))
      expect(wrapper.get('[data-testid="heartbeat-raw-2"]').text()).toContain('verified fact raw')
      await wrapper.get('[data-testid="heartbeat-history-save-raw-2"]').trigger('click')
      await flushPromises()
      expect(fileDownload.download).toHaveBeenCalledWith(expect.objectContaining({
        apiPath: '/api/v2/integer/heartbeat/history',
        query: { site_id: '41', launch_id: scope.launchId, prior_launch_id: historyScope.prior_launch_id, run_id: '8', sequence: '2' },
        suggestedName: 'heartbeat-8-2.raw',
      }))
    } finally { wrapper.unmount() }
  })

  it('aborts and clears a prior Raw replay when native history is reinitialized', async () => {
    const scope = { siteId: '41', launchId: 'a'.repeat(32) }
    const historyScope = { site_id: scope.siteId, launch_id: scope.launchId, prior_launch_id: 'b'.repeat(32), run_id: '8' }
    runtime.config = { integerPersistentReadOnly: scope }
    setActiveSiteContext({ site_id: scope.siteId, display_name: 'Synthetic site', revision: 'r1' })
    nativeApi.status.mockResolvedValue({ ...historyScope, state: 'READY', drained: true, drain_unconfirmed: false })
    nativeApi.historyScope.mockResolvedValue(historyScope)
    const item = { sequence: '1', projection: 'RAW_ONLY' as const, fact: null }
    nativeApi.history.mockResolvedValue({ items: [item], has_more: false, next_cursor: null })
    let resolveRaw!: (bytes: Uint8Array) => void
    nativeApi.historyRaw.mockImplementationOnce(() => new Promise(resolve => { resolveRaw = resolve }))
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    try {
      await flushPromises()
      await wrapper.findAll('button').find(button => button.text() === '读取历史记录')!.trigger('click')
      await flushPromises()
      await wrapper.findAll('button').find(button => button.text() === '查看 Raw')!.trigger('click')
      const rawSignal = nativeApi.historyRaw.mock.calls[0]![4] as AbortSignal
      const vm = wrapper.vm as unknown as { initializeNative: () => Promise<void> }
      await vm.initializeNative()
      expect(rawSignal.aborted).toBe(true)
      resolveRaw(new TextEncoder().encode('stale raw output'))
      await flushPromises()
      expect(wrapper.find('[data-testid="heartbeat-raw-1"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it.each(['preview', 'pending read', 'pending save', 'direct refresh'] as const)(
    'keeps Heartbeat Raw results bound to the currently loaded history (%s)', async (operation) => {
      const scope = { siteId: '41', launchId: 'a'.repeat(32) }
      const historyScope = { site_id: scope.siteId, launch_id: scope.launchId, prior_launch_id: 'b'.repeat(32), run_id: '8' }
      const item = { sequence: '1', projection: 'RAW_ONLY' as const, fact: null }
      const firstPage = { items: [item], has_more: true, next_cursor: '1' }
      runtime.config = { integerPersistentReadOnly: scope }
      setActiveSiteContext({ site_id: scope.siteId, display_name: 'Synthetic site', revision: 'r1' })
      nativeApi.status.mockResolvedValue({ ...historyScope, state: 'READY', drained: true, drain_unconfirmed: false })
      nativeApi.historyScope.mockResolvedValue(historyScope)
      nativeApi.history.mockReset().mockResolvedValueOnce(firstPage)
        .mockResolvedValue({ items: [{ ...item }], has_more: false, next_cursor: null })
      if (operation !== 'direct refresh') nativeApi.history.mockRejectedValueOnce(new ApiRequestError('历史授权已撤销', 403))
      let finishRead!: (bytes: Uint8Array) => void
      let finishSave!: (result: { status: 'saved' }) => void
      const oldBytes = new TextEncoder().encode('previous preview')
      const freshBytes = new TextEncoder().encode('fresh preview')
      nativeApi.historyRaw.mockReset().mockResolvedValue(freshBytes).mockReturnValueOnce(
        operation === 'pending read' ? new Promise<Uint8Array>(resolve => { finishRead = resolve }) : Promise.resolve(oldBytes),
      )
      fileDownload.download.mockReset().mockImplementationOnce(() => new Promise(resolve => { finishSave = resolve }))
      const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
      const action = (label: string) => wrapper.findAll('button').find(button => button.text() === label)!
      const preview = '[data-testid="heartbeat-raw-1"]'
      const save = '[data-testid="heartbeat-history-save-raw-1"]'
      try {
        await flushPromises()
        await action('读取历史记录').trigger('click'); await flushPromises()
        await action('查看 Raw').trigger('click'); await flushPromises()
        const rawSignal = nativeApi.historyRaw.mock.calls[0]![4] as AbortSignal
        if (operation !== 'pending read') expect(wrapper.get(preview).text()).toBe('previous preview')
        if (operation === 'pending save') {
          await wrapper.get(save).trigger('click'); await flushPromises()
          expect(fileDownload.download).toHaveBeenCalledOnce()
        }

        if (operation !== 'direct refresh') {
          await action('继续加载').trigger('click'); await flushPromises()
          expect(wrapper.get('el-alert-stub').attributes('title')).toBe('历史授权已撤销')
        }
        if (operation === 'pending read') expect(rawSignal.aborted).toBe(true)
        await action('读取历史记录').trigger('click'); await flushPromises()
        expect(wrapper.find(preview).exists()).toBe(false)
        expect(wrapper.find(save).exists()).toBe(false)
        await action('查看 Raw').trigger('click'); await flushPromises()
        if (operation === 'pending save') expect(wrapper.get(save).attributes('disabled')).toBeDefined()
        finishRead?.(oldBytes)
        finishSave?.({ status: 'saved' })
        await flushPromises()
        expect(wrapper.get(preview).text()).toBe('fresh preview')
        expect(wrapper.get(save).attributes('disabled')).toBeUndefined()
        expect(wrapper.find('el-alert-stub').exists()).toBe(false)
        expect(fileDownload.download).toHaveBeenCalledTimes(operation === 'pending save' ? 1 : 0)
      } finally { wrapper.unmount() }
    },
  )

  it('includes a Heartbeat history boundary record only in the window that starts there', async () => {
    const scope = { siteId: '41', launchId: 'a'.repeat(32) }
    const binding = { site_id: scope.siteId, launch_id: scope.launchId, prior_launch_id: 'b'.repeat(32), run_id: '8' }
    const start = new Date('2026-12-22T12:00:00.000Z')
    const boundary = new Date('2026-12-22T13:00:00.000Z')
    const end = new Date('2026-12-22T14:00:00.000Z')
    runtime.config = { integerPersistentReadOnly: scope }
    setActiveSiteContext({ site_id: scope.siteId, display_name: 'Synthetic site', revision: 'r1' })
    nativeApi.status.mockResolvedValue({ ...binding, state: 'READY', drained: true, drain_unconfirmed: false })
    nativeApi.historyScope.mockResolvedValue(binding)
    const items = [start, new Date(boundary.getTime() - 1), boundary].map((receivedAt, index) => {
      const sequence = String(index + 1)
      return { sequence, projection: 'FACT', fact: { ...binding, sequence, source_id: '2', generation_id: '3',
        device_id: '4', address_id: '5', role: 'PRIMARY', received_at: receivedAt.toISOString(),
        probe_sequence: index, outcome: 'REPLY', rtt_ms: 4, timeout_ms: 100 } }
    })
    nativeApi.history.mockResolvedValue({ items, has_more: false, next_cursor: null })
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    const vm = wrapper.vm as unknown as {
      nativeHistoryRange: Date[]; loadNativeHistory: () => Promise<void>; nativeVisibleHistory: typeof items
    }
    try {
      await flushPromises()
      vm.nativeHistoryRange = [start, boundary]
      await vm.loadNativeHistory()
      expect(vm.nativeVisibleHistory.map(row => row.sequence)).toEqual(['1', '2'])
      vm.nativeHistoryRange = [boundary, end]
      expect(vm.nativeVisibleHistory.map(row => row.sequence)).toEqual(['3'])
    } finally { wrapper.unmount() }
  })

  it('explains RAW_ONLY records omitted by a Heartbeat history time filter', async () => {
    const scope = { siteId: '41', launchId: 'a'.repeat(32) }
    const binding = { site_id: scope.siteId, launch_id: scope.launchId, prior_launch_id: 'b'.repeat(32), run_id: '8' }
    runtime.config = { integerPersistentReadOnly: scope }
    setActiveSiteContext({ site_id: scope.siteId, display_name: 'Synthetic site', revision: 'r1' })
    nativeApi.status.mockResolvedValue({ ...binding, state: 'READY', drained: true, drain_unconfirmed: false })
    nativeApi.historyScope.mockResolvedValue(binding)
    const fact = { ...binding, sequence: '1', source_id: '2', generation_id: '3', device_id: '4', address_id: '5',
      role: 'PRIMARY' as const, received_at: '2026-12-22T12:30:00.000Z', probe_sequence: 0, outcome: 'REPLY' as const, rtt_ms: 4, timeout_ms: 100 }
    nativeApi.history.mockResolvedValue({ items: [
      { sequence: '1', projection: 'FACT' as const, fact },
      { sequence: '2', projection: 'RAW_ONLY' as const, fact: null },
    ], has_more: false, next_cursor: null })
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    const vm = wrapper.vm as unknown as { nativeHistoryRange: Date[]; loadNativeHistory: () => Promise<void>; nativeVisibleHistory: Array<{ sequence: string }> }
    try {
      await flushPromises()
      await vm.loadNativeHistory()
      vm.nativeHistoryRange = [new Date('2026-12-22T12:00:00.000Z'), new Date('2026-12-22T13:00:00.000Z')]
      await nextTick()
      expect(vm.nativeVisibleHistory.map(item => item.sequence)).toEqual(['1'])
      expect(wrapper.get('[data-testid="heartbeat-raw-time-filter-note"]').text()).toContain('1 条已加载的 Raw-only 记录没有可核证接收时间')
      vm.nativeHistoryRange = []
      await nextTick()
      expect(vm.nativeVisibleHistory.map(item => item.sequence)).toEqual(['1', '2'])
      expect(wrapper.find('[data-testid="heartbeat-raw-time-filter-note"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('does not report no Heartbeat history for a date filter while a matching later page is unread', async () => {
    const scope = { siteId: '41', launchId: 'a'.repeat(32) }
    const binding = { site_id: scope.siteId, launch_id: scope.launchId, prior_launch_id: 'b'.repeat(32), run_id: '8' }
    const fact = { ...binding, sequence: '33', source_id: '2', generation_id: '3', device_id: '4', address_id: '5',
      role: 'PRIMARY', received_at: '2026-12-22T12:34:56Z', probe_sequence: 0, outcome: 'REPLY', rtt_ms: 4, timeout_ms: 100 }
    runtime.config = { integerPersistentReadOnly: scope }
    setActiveSiteContext({ site_id: scope.siteId, display_name: 'Synthetic site', revision: 'r1' })
    nativeApi.status.mockResolvedValue({ ...binding, state: 'READY', drained: true, drain_unconfirmed: false })
    nativeApi.historyScope.mockResolvedValue(binding)
    nativeApi.history.mockReset()
      .mockResolvedValueOnce({ items: Array.from({length: 32}, (_unused, index) => ({
        sequence: String(index + 1), projection: 'RAW_ONLY', fact: null,
      })), has_more: true, next_cursor: '32' })
      .mockResolvedValueOnce({ items: [{ sequence: '33', projection: 'FACT', fact }], has_more: false, next_cursor: null })
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    const vm = wrapper.vm as unknown as {
      nativeHistoryRange: Date[] | null; loadNativeHistory: (after?: string) => Promise<void>; nativeVisibleHistory: unknown[]
    }
    try {
      await flushPromises()
      vm.nativeHistoryRange = [new Date('2026-12-22T12:00:00Z'), new Date('2026-12-22T13:00:00Z')]
      await vm.loadNativeHistory(); await flushPromises()
      expect(wrapper.text()).toContain('当前已读取的记录中没有匹配项，可继续加载。')
      expect(wrapper.text()).not.toContain('所选时间范围没有可显示的历史记录。')
      await vm.loadNativeHistory('32'); await flushPromises()
      expect(wrapper.get('[data-testid="mature-heartbeat-history"]').text()).toContain('成功')
      vm.nativeHistoryRange = [new Date('2026-12-22T13:00:00Z'), new Date('2026-12-22T14:00:00Z')]
      await flushPromises()
      expect(wrapper.text()).toContain('已读取的记录中没有匹配的已验证事实。')
      // Element Plus emits null when its date range is cleared.
      vm.nativeHistoryRange = null
      expect(vm.nativeVisibleHistory).toHaveLength(33)
      await flushPromises()
      expect(wrapper.get('[data-testid="mature-heartbeat-history"]').text()).toContain('成功')
      expect(wrapper.text()).not.toContain('已读取的记录中没有匹配的已验证事实。')
      expect(nativeApi.history).toHaveBeenCalledTimes(2)
    } finally { wrapper.unmount() }
  })

  it('preserves verified native status and a completed drain when History discovery or Facts readback is unavailable', async () => {
    const scope = { siteId: '41', launchId: 'a'.repeat(32) }
    const binding = { model: 'netconsole-v2-integer', schema_version: 1, site_id: scope.siteId, launch_id: scope.launchId, run_id: '7' }
    runtime.config = { integerPersistentReadOnly: scope }
    setActiveSiteContext({ site_id: scope.siteId, display_name: 'Synthetic site', revision: 'r1' })
    nativeApi.status.mockResolvedValue({ ...binding, state: 'READY', drained: true, drain_unconfirmed: false })
    let rejectHistory!: (reason: Error) => void
    nativeApi.historyScope.mockReturnValue(new Promise((_resolve, reject) => { rejectHistory = reject }))
    nativeApi.start.mockResolvedValue({ ...binding, state: 'RUNNING', drained: false, drain_unconfirmed: false })
    nativeApi.stop.mockResolvedValue({ ...binding, state: 'COMPLETED', drained: true, drain_unconfirmed: false })
    nativeApi.readback.mockRejectedValue(new Error('facts unavailable'))
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      nativeCanStart: boolean; nativeCanStop: boolean; nativeStatusCurrent: boolean; nativeError: string; nativeFacts: unknown[];
      nativeHistoryScope: unknown; nativeHistoryState: string; performNative: (operation: 'start' | 'stop') => Promise<void>
    }
    expect(vm.nativeStatusCurrent).toBe(true)
    expect(vm.nativeCanStart).toBe(true)
    expect(vm.nativeHistoryScope).toBeUndefined()
    expect(vm.nativeHistoryState).toBe('loading')
    expect(wrapper.text()).toContain('停止状态：尚未启动')
    await vm.performNative('start')
    rejectHistory(new Error('history approval unavailable'))
    await flushPromises()
    expect(vm.nativeHistoryState).toBe('failed')
    expect(vm.nativeCanStop).toBe(true)
    await vm.performNative('stop')
    expect(vm.nativeStatusCurrent).toBe(true)
    expect(vm.nativeCanStop).toBe(false)
    expect(vm.nativeFacts).toEqual([])
    expect(vm.nativeError).toContain('Heartbeat 数据暂时不可用')
    expect(wrapper.text()).toContain('停止状态：已确认完成')
    expect(api.heartbeat).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('never inherits an earlier site stop action when the next site status is unavailable', async () => {
    const scope = { siteId: '41', launchId: 'a'.repeat(32) }
    const binding = { model: 'netconsole-v2-integer', schema_version: 1, site_id: scope.siteId, launch_id: scope.launchId, run_id: '7' }
    runtime.config = { integerPersistentReadOnly: scope }
    setActiveSiteContext({ site_id: scope.siteId, display_name: 'Synthetic A', revision: 'r1' })
    nativeApi.status.mockResolvedValue({ ...binding, state: 'RUNNING', drained: false, drain_unconfirmed: false })
    nativeApi.historyScope.mockResolvedValue({})
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      nativeCanStop: boolean; nativeCanStart: boolean; nativeStatusCurrent: boolean; nativeHistoryRange: Date[];
      performNative: (operation: 'stop') => Promise<void>
    }
    expect(vm.nativeCanStop).toBe(true)
    vm.nativeHistoryRange = [new Date('2026-12-22T05:00:00Z'), new Date('2026-12-22T06:00:00Z')]
    const siteB = { siteId: '42', launchId: 'c'.repeat(32) }
    runtime.config = { integerPersistentReadOnly: siteB }
    nativeApi.status.mockRejectedValue(new Error('new site status unavailable'))
    setActiveSiteContext({ site_id: siteB.siteId, display_name: 'Synthetic B', revision: 'r2' })
    await flushPromises()
    expect(vm.nativeStatusCurrent).toBe(false)
    expect(vm.nativeCanStop).toBe(false)
    expect(vm.nativeCanStart).toBe(false)
    expect(vm.nativeHistoryRange).toEqual([])
    await vm.performNative('stop')
    expect(nativeApi.stop).not.toHaveBeenCalled()
    expect(api.heartbeat).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('shows loading without an empty total and offers refresh after the first request fails', async () => {
    let reject!: (reason: Error) => void
    api.heartbeat.mockImplementationOnce(() => new Promise((_resolve, fail) => { reject = fail }))
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()
    expect(wrapper.text()).toContain('加载中')
    expect(wrapper.findComponent({ name: 'ElPagination' }).exists()).toBe(false)
    reject(new Error('inventory unavailable'))
    await flushPromises()
    expect(wrapper.findComponent({ name: 'ElAlert' }).attributes('title')).toBe('inventory unavailable')
    expect(wrapper.text()).not.toContain('暂无数据')
    await wrapper.findAll('button').find((button) => button.text() === '刷新')!.trigger('click')
    await flushPromises()
    expect(api.heartbeat).toHaveBeenCalledTimes(2)
    expect(wrapper.findAll('.mr-card')).toHaveLength(2)
    wrapper.unmount()
  })

  it('keeps the inventory while hidden and continues reading resident state after Run completion', async () => {
    vi.useFakeTimers()
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()
    ;(injected.current.pageVisible as { value: boolean }).value = false
    await flushPromises()
    expect(wrapper.findAll('.mr-card')).toHaveLength(2)
    ;(injected.current.pageVisible as { value: boolean }).value = true
    await flushPromises()
    ;(injected.current.status as { value: unknown }).value = { state: 'COMPLETED' }
    await flushPromises()
    const calls = api.heartbeat.mock.calls.length
    await vi.advanceTimersByTimeAsync(6_000)
    expect(api.heartbeat).toHaveBeenCalledTimes(calls + 2)
    expect(api.heartbeat.mock.calls.at(-1)?.[0]).toBe('')
    expect(wrapper.findAll('.mr-card')).toHaveLength(2)
    wrapper.unmount()
  })

  it('keeps inventory totals and leaves reachability counts unknown before the first sample', async () => {
    api.heartbeat.mockResolvedValue({ ...snapshot, data_state: 'NOT_STARTED', total_mrs: 42, train_counts: { UNKNOWN: 21 }, mr_counts: { UNKNOWN: 42 }, heartbeat_statistics: { sent_count: 0 }, mrs: snapshot.mrs.map((mr) => ({ ...mr, status: 'UNKNOWN', ip_states: [] })) })
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()
    const metrics = wrapper.findAll('.metrics > div').map((row) => row.find('b').text())
    expect(metrics).toEqual(['21', '—', '—', '—', '42', '—', '42'])
    wrapper.unmount()
  })

  it('polls resident state even when there is no active Ground Run', async () => {
    vi.useFakeTimers()
    ;(injected.current.status as { value: unknown }).value = { state: 'STOPPED' }
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()

    expect(api.heartbeat).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(60_000)
    expect(api.heartbeat).toHaveBeenCalledTimes(21)
    wrapper.unmount()
  })

  it('uses one completion chained timer and continues while the Ground Run is paused', async () => {
    vi.useFakeTimers()
    ;(injected.current.status as { value: unknown }).value = { state: 'RUNNING' }
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()

    expect(api.heartbeat).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(2_999)
    expect(api.heartbeat).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    await flushPromises()
    expect(api.heartbeat).toHaveBeenCalledTimes(2)

    ;(injected.current.status as { value: unknown }).value = { state: 'PAUSED' }
    await flushPromises()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(api.heartbeat).toHaveBeenCalledTimes(22)
    await wrapper.findAll('button').find((button) => button.text() === '暂停刷新')!.trigger('click')
    await flushPromises()
    const calls = api.heartbeat.mock.calls.length
    await vi.advanceTimersByTimeAsync(60_000)
    expect(api.heartbeat).toHaveBeenCalledTimes(calls)
    wrapper.unmount()
  })

  it('backs off failed polls and keeps the last successful snapshot', async () => {
    vi.useFakeTimers()
    ;(injected.current.status as { value: unknown }).value = { state: 'RUNNING' }
    api.heartbeat.mockResolvedValueOnce(snapshot).mockRejectedValueOnce(new Error('temporary failure')).mockResolvedValue({ ...snapshot, run_id: 'run-after-retry' })
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()

    await vi.advanceTimersByTimeAsync(3_000)
    await flushPromises()
    expect(api.heartbeat).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('001')

    await vi.advanceTimersByTimeAsync(5_999)
    expect(api.heartbeat).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(1)
    await flushPromises()
    expect(api.heartbeat).toHaveBeenCalledTimes(3)
    expect(wrapper.text()).toContain('常驻 Heartbeat')
    expect((wrapper.vm as unknown as { heartbeat: { run_id: string } }).heartbeat.run_id).toBe('run-after-retry')
    wrapper.unmount()
  })

  it('offers quick Syslog join and exit from the MR context menu with online gating', async () => {
    const mr = { ...snapshot.mrs[0], management_ip: '192.0.2.1', syslog_status: 'NOT_CONFIGURED' }
    api.heartbeat.mockResolvedValue({ ...snapshot, data_state: 'RUNNING', mrs: [mr] })
    api.syslog.mockResolvedValue({ state: 'RUNNING', run_id: 'run-1', message: '已提交加入请求' })
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      openMenu: (event: MouseEvent, entry: typeof mr) => void;
      controlSyslog: (mode: 'JOIN' | 'EXIT', entry?: typeof mr) => Promise<void>;
      canQuickSyslog: (entry: typeof mr, mode: 'JOIN' | 'EXIT') => boolean;
      menu: { mr: typeof mr } | null;
    }
    expect(vm.canQuickSyslog(mr, 'JOIN')).toBe(true)
    expect(vm.canQuickSyslog(mr, 'EXIT')).toBe(false)
    vm.openMenu(new MouseEvent('contextmenu', { bubbles: true }), mr)
    await flushPromises()
    expect(vm.menu?.mr.mr_uuid).toBe('mr-1')
    await vm.controlSyslog('JOIN', mr)
    expect(api.syslog).toHaveBeenCalledWith(['mr-1'], 'JOIN')
    expect(vm.menu).toBeNull()
    wrapper.unmount()
  })

  it('opens the existing internal console from the Ground MR context menu with stable identity', async () => {
    const mr = { ...snapshot.mrs[0], management_ip: '192.0.2.1' }
    internalConsole.openDeviceConsoleTab.mockResolvedValue({ id: 'console-tab' })
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()
    const vm = wrapper.vm as unknown as { openMenu: (event: MouseEvent, entry: typeof mr) => void; openInternalTerminal: (entry: typeof mr) => void }
    vm.openMenu(new MouseEvent('contextmenu', { bubbles: true, clientX: 10, clientY: 20 }), mr)
    vm.openInternalTerminal(mr)
    expect(internalConsole.openDeviceConsoleTab).toHaveBeenCalledWith({
      deviceUuid: 'mr-1', deviceName: 'Mock CT', primaryAddress: '192.0.2.1',
    })
    wrapper.unmount()
  })

  it('renders one train with independent CT/CW cards and opens the unified monitor', async () => {
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()
    expect(wrapper.findAll('.train-row')).toHaveLength(1)
    expect(wrapper.findAll('.mr-card')).toHaveLength(2)
    expect(wrapper.text()).not.toContain('192.0.2.1')
    expect(wrapper.text()).not.toContain('192.0.2.2')
    expect(wrapper.text()).toContain('Mock CT')
    expect(wrapper.text()).toContain('暂无关联 AP')
    expect(wrapper.text()).toContain('未关联站点')
    expect(wrapper.text()).toContain('仅 CT 可达')
    expect(wrapper.text()).not.toContain('RTT 2 ms')
    expect(wrapper.find('.train-summary').text()).toContain('整车详情')
    expect(wrapper.find('.train-summary').text()).not.toContain('2026-01-01')
    expect(wrapper.find('[table-id="ground-heartbeat-mrs"]').exists()).toBe(false)
    await wrapper.find('.mr-card[role="button"]').trigger('click')
    const vm = wrapper.vm as unknown as { selectedMr: typeof snapshot.mrs[0] }
    expect(vm.selectedMr.ip_states).toHaveLength(2)
    const drawer = wrapper.findComponent({ name: 'MrMonitoringDrawer' })
    expect(drawer.exists()).toBe(true)
    drawer.vm.$emit('quick-ping')
    expect(wrapper.emitted('quick-ping')?.[0]).toEqual(['mr-1'])
    wrapper.unmount()
  })

  it.each([
    ['BOTH_ONLINE', '双端在线'],
    ['CT_ONLY', '仅 CT 可达'],
    ['CW_ONLY', '仅 CW 可达'],
    ['TRAIN_OFFLINE', '整车离线'],
    ['UNKNOWN', '待检测'],
  ])('uses the backend aggregate status %s without collapsing CT/CW state', async (status, label) => {
    api.heartbeat.mockResolvedValueOnce({ ...snapshot, data_state: status === 'UNKNOWN' ? 'NOT_STARTED' : 'RUNNING', trains: [{ ...snapshot.trains[0], status }], mrs: [{ ...snapshot.mrs[0], status: status === 'BOTH_ONLINE' ? 'ONLINE' : 'UNKNOWN' }] })
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()
    expect(wrapper.find('.train-summary').text()).toContain(label)
    wrapper.unmount()
  })

  it('shows paused, stopped and stale as monitoring states in the vehicle column', async () => {
    for (const [dataState, label] of [['PAUSED', '已暂停'], ['STOPPED', '已停止'], ['STALE', '数据过期']] as const) {
      api.heartbeat.mockResolvedValueOnce({ ...snapshot, data_state: dataState, trains: [{ ...snapshot.trains[0], status: 'BOTH_ONLINE' }] })
      const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
      await flushPromises()
      expect(wrapper.find('.train-summary').text()).toContain(label)
      wrapper.unmount()
    }
  })

  it('sends IP and AP search to the backend before pagination', async () => {
    vi.useFakeTimers()
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()
    ;(wrapper.vm as unknown as { search: string }).search = '192.0.2.2'
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(api.heartbeat.mock.calls.at(-1)?.[2]).toMatchObject({ query: '192.0.2.2', page: 1, page_size: 50 })
    wrapper.unmount()
  })

  it('aborts old run requests and ignores a late response', async () => {
    let resolveOld!: (value: typeof snapshot) => void
    api.heartbeat.mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve }))
    const wrapper = shallowMount(HeartbeatPage, { props: props as never, global })
    await flushPromises()
    const oldSignal = api.heartbeat.mock.calls[0]![1].signal as AbortSignal
    api.heartbeat.mockResolvedValue({ ...snapshot, run_id: 'run-2', mrs: [] })
    ;(injected.current.selectedRunId as { value: string }).value = 'run-2'
    await flushPromises()
    resolveOld(snapshot)
    await flushPromises()
    expect(oldSignal.aborted).toBe(true)
    expect(api.heartbeat.mock.calls.at(-1)?.[0]).toBe('')
    expect((wrapper.vm as unknown as { heartbeatMrs: unknown[] }).heartbeatMrs).toEqual([])
    wrapper.unmount()
  })

  it('polls only the active page and stops both page requests after deactivation', async () => {
    vi.useFakeTimers()
    ;(injected.current.status as { value: unknown }).value = { active_run_id: 'run-1' }
    const heartbeat = shallowMount(HeartbeatPage, { props: props as never, global })
    const overview = shallowMount(OverviewPage, { global })
    await flushPromises()
    expect(api.heartbeat).toHaveBeenCalledTimes(1)
    expect(api.timeline).not.toHaveBeenCalled()
    ;(injected.current.activeTab as { value: string }).value = 'overview'
    await flushPromises()
    expect(api.heartbeat).toHaveBeenCalledTimes(2)
    expect(api.timeline).toHaveBeenCalledTimes(1)
    expect(overview.find('[data-testid="v2-heartbeat-metrics"]').text()).toContain('1 / 1 / 1')
    expect(overview.text()).toContain('深采失败')
    ;(injected.current.pageActivated as { value: boolean }).value = false
    await flushPromises()
    await vi.advanceTimersByTimeAsync(15000)
    expect(api.heartbeat).toHaveBeenCalledTimes(2)
    expect(api.timeline).toHaveBeenCalledTimes(1)
    heartbeat.unmount(); overview.unmount()
  })

  it('does not query the latest historical run from the live overview when no run is active', async () => {
    vi.useFakeTimers()
    ;(injected.current.activeTab as { value: string }).value = 'overview'
    ;(injected.current.status as { value: unknown }).value = {
      state: 'STOPPED', active_run_id: '', latest_run_id: 'run-latest',
    }

    const overview = shallowMount(OverviewPage, { global })
    await flushPromises()
    await vi.advanceTimersByTimeAsync(10_000)
    await flushPromises()

    expect(api.heartbeat).not.toHaveBeenCalled()
    expect(api.timeline).not.toHaveBeenCalled()
    expect(overview.findComponent({ name: 'ElAlert' }).exists()).toBe(false)
    overview.unmount()
  })
})
