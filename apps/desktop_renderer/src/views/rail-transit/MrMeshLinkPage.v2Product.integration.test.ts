// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { apiRequest } from '../../api/client'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import MrMeshLinkPage from './MrMeshLinkPage.vue'

const NcStatusTag = defineComponent({
  props: { status: { type: String, default: '' }, label: { type: String, default: '' } },
  computed: { display(): string {
    return this.label || (({ FAILED: '失败', OBSERVED: '已观测', RAW_ONLY: '仅原始数据' }[this.status] ?? this.status) || '未知')
  } },
  template: '<span>{{ display }}</span>',
})

const binding = { siteId: '41', launchId: 'a'.repeat(32) }
const runtime = vi.hoisted(() => ({ collect: vi.fn(), recover: vi.fn() }))
vi.mock('../../platform/runtime', async original => ({
  ...await original<typeof import('../../platform/runtime')>(),
  getRuntimeConfig: () => ({ integerPersistentReadOnly: binding, v2RuntimeCollectionOperations: ['mr-mesh-link'] }),
  getPlatformRuntimeStatus: () => ({ state: 'ready' }), getPlatformAdapter: () => ({ requestV2NativeCollection: runtime.collect, recoverV2NativeCollection: runtime.recover }),
  onPlatformRuntimeStatusChanged: () => () => undefined,
}))
vi.mock('../../api/client', async original => ({ ...await original<typeof import('../../api/client')>(), apiRequest: vi.fn() }))
const api = vi.mocked(apiRequest)

afterEach(() => { vi.useRealTimers(); clearSiteContext(); setSiteContextMode('legacy'); vi.resetAllMocks() })

it('opens the formal MR Mesh-Link desktop path, collects through Electron, and reads reconciled History', async () => {
  vi.useFakeTimers()
  let failTasks = false
  vi.setSystemTime('2026-12-22T00:00:10Z')
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: binding.siteId, revision: binding.launchId, display_name: 'fixture' })
  runtime.collect.mockResolvedValue({ status: 'observed' })
  runtime.recover.mockResolvedValue({ status: 'drained' })
  const rawText = '{"mr":"raw","task_id":"51"}\n'
  const rawPayload = new TextEncoder().encode(rawText)
  const rawDigest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', rawPayload)), b => b.toString(16).padStart(2, '0')).join('')
  let taskState: 'RUNNING' | 'CANCELLED' | 'RAW_ONLY' = 'RUNNING'
  let liveTaskId=51,liveSessionId=52,pendingStop=false
  let repeatBoundary = false
  let failFirstHistory = false
  let cancelAvailable = true
  let failTaskRead = false
  const unattended = () => ({
    model: 'netconsole-v2-integer', schema_version: 1, site_id: 41, launch_id: binding.launchId,
    state: 'OPEN', availability: 'PARTIAL', terminal_for_launch: false, aggregate_start_available: false,
    owners: {
      quick_ping: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      heartbeat: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      fit_ap_optical: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      switch_lldp: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      switch_port_inventory: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      ac_fit_ap_resources: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      ac_mesh_link: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      config_snapshot: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      device_diagnostic: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      syslog: { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
      mr_mesh_link: { configured: true, state: taskState === 'RUNNING' ? 'RUNNING' : 'COMPLETED', drain: 'NOT_PROBED' },
    },
    coverage: 'CURRENT_HOST_BOUND_ONLY', quick_ping_task: { status: 'NOT_BOUND', task: null },
    // Latest generic owner summary belongs to the other active device.
    // Stop/Raw controls must use only the actual selected device/address.
    mesh_tasks: [
      {task_id:61,session_id:62,operation:'MR_MESH_LINK',state:'RUNNING',outcome:null,fact_count:null,individual_cancel_available:true,
        target:{device_id:99,address_id:98,address:'192.0.2.98',role:'BACKUP'}},
      {task_id:liveTaskId,session_id:liveSessionId,operation:'MR_MESH_LINK',state:taskState,
        outcome:taskState==='RUNNING'?null:taskState,fact_count:null,raw_receipt_sha256:'b'.repeat(64),individual_cancel_available:cancelAvailable,
        target:{device_id:31,address_id:41,address:'192.0.2.41',role:'PRIMARY'}},
    ],
    other_runs:[{owner:'mr_mesh_link',identity_origin:'HOST_BOUND_SESSION',run_id:null,session_id:62,tasks_binding:'READ',
      tasks:[{task_id:61,session_id:62,operation:'MR_MESH_LINK',state:'RUNNING',outcome:null,fact_count:null,individual_cancel_available:true}]}],
  })
  api.mockImplementation(async path => {
    if (path.startsWith('/api/v2/integer/catalog/devices?')) {
      expect(new URL(path, 'http://localhost').searchParams.get('kind')).toBe('mr')
      return { site_id: 41, launch_id: binding.launchId, items: [{ device_id: 31, name: 'MR-CT', kind: 'mr', retired: false }], has_more: false, next_cursor: null }
    }
    if (path.startsWith('/api/v2/integer/catalog/devices/31?')) {
      return { site_id: 41, launch_id: binding.launchId, device: { device_id: 31, name: 'MR-CT', kind: 'mr', retired: false },
        addresses: { items: [{ address_id: 41, role: 'PRIMARY', address: '192.0.2.41' }], has_more: false, next_cursor: null } }
    }
    if(path.startsWith('/api/v2/integer/history-index/mr-mesh/latest?'))return {
      site_id:41,launch_id:binding.launchId,device_id:31,address_id:41,role:'PRIMARY',operation:'MR_MESH_LINK',
      coverage:'LATEST_NATIVE_OBSERVED_OR_RAW_ONLY_COMMAND_NOT_LIVE_LINK_STATE',outcome:'OBSERVED',fact_count:1,
      evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',command:{site_id:41,device_id:31,address_id:41,historical_role:'PRIMARY',
        observed_address:'192.0.2.41',task_id:71,session_id:72,source_id:1,generation_id:2,origin:'NATIVE_CAPTURE',
        observation_semantics:'OBSERVATION_ONLY',received_ns:'1797897600123456789',terminal_at_ns:'1797897600123456789',raw_sha256:rawDigest,
        raw_receipt_sha256:'e'.repeat(64),original_receipt_sha256:'e'.repeat(64),observations:[{ordinal:1,peer_name:'LATEST-AP',peer_mac:'00:11:22:33:44:55',bssid:'66:77:88:99:aa:bb',interface:'WLAN0',reported_link_state:'UP',rssi:-42,radio_mode:'11ac',reported_online_time:'1d'}]}
    }
    if (path.startsWith('/api/v2/integer/history-index/mr-mesh?')) {
      if (failFirstHistory) throw new Error('history unavailable')
      const query = new URL(path, 'http://localhost').searchParams
      expect(query.get('role')).toBe('PRIMARY')
      const range = { from_ns: query.get('from_ns'), before_ns: query.get('before_ns') }
      if (query.has('after_ns')) {
        expect(query.get('after_ns')).toBe('1797897600123456789')
        expect(query.get('after_task_id')).toBe('51')
        return { site_id: '41', launch_id: binding.launchId, device_id: '31', address_id: '41', role: 'PRIMARY', operation: 'MR_MESH_LINK', ...range,
          evidence: 'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED', has_more: false, next_cursor: null,
          items: [{ task_id: repeatBoundary ? '51' : '52', session_id: '53', received_ns: repeatBoundary ? '1797897600123456789' : '1797897601123456789', observations: [{ peer_name: 'AP-2',
            peer_mac: '00:11:22:33:44:66', bssid: '66:77:88:99:aa:bc', interface: 'WLAN1', reported_link_state: 'UP', rssi: -54,
            radio_mode: '11ac', reported_online_time: '2d' }] }] }
      }
      return { site_id: '41', launch_id: binding.launchId, device_id: '31', address_id: '41', role: 'PRIMARY', operation: 'MR_MESH_LINK', ...range,
        evidence: 'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED', has_more: true, next_cursor: { received_ns: '1797897600123456789', task_id: '51' },
        items: [{ task_id: '51', session_id: '52', source_id: '1', generation_id: '2', received_ns: '1797897600123456789', observations: [{ peer_name: 'AP-1',
          peer_mac: '00:11:22:33:44:55', bssid: '66:77:88:99:aa:bb', interface: 'WLAN0', reported_link_state: 'UP', rssi: -52,
          radio_mode: '11ac', reported_online_time: '1d' }] }] }
    }
    if (failTasks && path.startsWith('/api/v2/integer/collection-history?')) throw new Error('task read unavailable')
    if (path.startsWith('/api/v2/integer/collection-history?')) {
      const query = new URL(path, 'http://localhost').searchParams
      if (query.has('after_task_id')) return {
        site_id: 41, launch_id: binding.launchId, operation: 'MR_MESH_LINK', device_id: 31, address_id: 41,
        evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [{ task_id: '55', session_id: '56', site_id: '41', operation: 'MR_MESH_LINK',
          source_id: '1', generation_id: '3', device_id: '31', address_id: '41', role: 'PRIMARY', observed_at_ns: '1797897600123456789',
          outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: 'a'.repeat(64), raw_file_id: 'e'.repeat(32), receipt_file_id: 'f'.repeat(32), raw_locator: 'mr_mesh_link/session-56/1.raw' }],
        next_cursor: null,
      }
      return {
        site_id: 41, launch_id: binding.launchId, operation: 'MR_MESH_LINK', device_id: 31, address_id: 41,
        evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [{ task_id: '51', session_id: '52', site_id: '41', operation: 'MR_MESH_LINK',
          source_id: '1', generation_id: '2', device_id: '31', address_id: '41', role: 'PRIMARY', observed_at_ns: '1797897600123456789',
          outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: 'b'.repeat(64), raw_file_id: 'c'.repeat(32), receipt_file_id: 'd'.repeat(32), raw_locator: 'mr_mesh_link/session-52/1.raw' },
        { task_id: '53', session_id: '54', site_id: '41', operation: 'MR_MESH_LINK', source_id: '1', generation_id: '1',
          device_id: '31', address_id: '41', role: 'PRIMARY', observed_at_ns: '1797897600123456789', outcome: 'FAILED', fact_count: null,
          raw_receipt_sha256: 'f'.repeat(64), raw_file_id: 'c'.repeat(32), receipt_file_id: 'd'.repeat(32), raw_locator: 'mr_mesh_link/session-54/1.raw' }],
        next_cursor: { observed_at_ns: '1797897600123456789', task_id: '53' },
      }
    }
    if (path.startsWith('/api/v2/integer/unattended/tasks?')) {
      if (failTaskRead) throw new Error('task status unavailable')
      return unattended()
    }
    if (path.startsWith('/api/v2/integer/unattended/tasks/'+liveTaskId+'/cancel?')) {
      if(pendingStop)return {site_id:41,launch_id:binding.launchId,task_id:liveTaskId,session_id:liveSessionId,operation:'MR_MESH_LINK',state:'RUNNING',drain:'DRAIN_PENDING'}
      taskState = 'CANCELLED'; cancelAvailable = false
      return { site_id: 41, launch_id: binding.launchId, task_id: liveTaskId, session_id: liveSessionId, operation: 'MR_MESH_LINK', state: 'CANCELLED', drain: 'DRAINED' }
    }
    throw new Error(`unexpected API path: ${path}`)
  })
  vi.stubGlobal('fetch', vi.fn(async () => new Response(rawPayload, { status: 200, headers: {
    'cache-control': 'no-store', 'x-netconsole-raw-receipt-sha256': 'b'.repeat(64), 'x-netconsole-raw-payload-sha256': rawDigest,
  } })))
  const wrapper = shallowMount(MrMeshLinkPage, { props: { nativeOnly: true }, global: { stubs: {
    ElButton: { props: ['disabled'], emits: ['click'], template: `<button :disabled="disabled" @click="$emit('click', $event)"><slot /></button>` },
    ElInput: { template: '<input />' }, ElSelect: { props: ['modelValue'], template: '<div><slot /></div>' },
    ElOption: { props: ['label'], template: '<span>{{ label }}</span>' },
    NcStatusTag,
    NativeMeshLatestObservation:false,
    NcDataTable: { props: ['data'], template: '<div class="facts">{{ data[0].peer_name }} {{ data[0].received_time }}</div>' },
  } } })
  try {
    await flushPromises()
    const vm = wrapper.vm as unknown as { native: {
      selectDevice: (value: string) => Promise<void>; collect: () => Promise<void>; loadRaw: (item: unknown) => Promise<void>
      stopCurrentTask: () => Promise<void>; recoverCurrent: () => Promise<void>; canCollect: { value: boolean }; busy:{value:boolean}; collecting:{value:boolean};feedback:{value:string};taskError:{value:string}
      currentTask: { value: { taskId: string; individualCancelAvailable: boolean } | null }; historyItems: { value: unknown[] }; historyError: { value: string }
      rawEvidence: { value: { text: string } | null }; recoveryAvailable: { value: boolean }; historyHasMore: { value: boolean }
      observations: { value: Array<{ peer_name: string }> }; loadMoreHistory: () => Promise<void>; loadMoreTaskHistory: () => Promise<void>
    } }
    await vm.native.selectDevice('31')
    await flushPromises()
    expect(wrapper.text()).toContain('MR-CT')
    expect(wrapper.text()).toContain('AP-1')
    const localObservations = wrapper.get('section[aria-labelledby="mr-mesh-local-observations"]')
    const taskHistory = wrapper.get('section[aria-labelledby="mr-mesh-task-history"]')
    expect(localObservations.text()).toContain('本机当前采集代的观测')
    expect(localObservations.text()).not.toContain('Task 53')
    expect(taskHistory.text()).toContain('此地址全部来源的采集记录')
    expect(taskHistory.findAll('article')[1].text()).toContain('Task 53 · 失败')
    expect(taskHistory.findAll('article')[1].text()).toContain('来源 ID 1 · 采集代 ID 1')
    expect(wrapper.find('[data-testid="mr-mesh-history-next"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="mr-mesh-task-history-next"]').exists()).toBe(true)
    const readHistory = wrapper.findAll('button').find(button => button.text() === '读取 History')!
    const historyQueries = () => api.mock.calls.flatMap(([path]) => path.startsWith('/api/v2/integer/history-index/mr-mesh?')
      ? [new URL(path, 'http://localhost').searchParams] : [])
    const taskHistoryQueries = () => api.mock.calls.flatMap(([path]) => path.startsWith('/api/v2/integer/collection-history?')
      ? [new URL(path, 'http://localhost').searchParams] : [])
    async function expectFreshHistory() {
      const before = historyQueries().length
      await readHistory.trigger('click')
      await flushPromises()
      expect(historyQueries()).toHaveLength(before + 1)
      expect(historyQueries().at(-1)?.has('after_ns')).toBe(false)
      expect(historyQueries().at(-1)?.has('after_task_id')).toBe(false)
      expect(vm.native.observations.value.map(row => row.peer_name)).toEqual(['AP-1'])
    }
    expect(taskHistoryQueries().at(-1)?.get('role')).toBe('PRIMARY')
    expect(taskHistoryQueries().at(-1)?.get('after_observed_at_ns')).toBe(historyQueries().at(-1)?.get('from_ns'))
    expect(taskHistoryQueries().at(-1)?.get('before_observed_at_ns')).toBe(historyQueries().at(-1)?.get('before_ns'))
    await expectFreshHistory()
    const firstRange = historyQueries().at(-1)!
    failTasks = true
    await readHistory.trigger('click')
    await flushPromises()
    expect(vm.native.historyError.value).toContain('task read unavailable')
    expect(vm.native.observations.value.map(row => row.peer_name)).toEqual(['AP-1'])
    expect(vm.native.historyItems.value).toHaveLength(2)
    expect(vm.native.historyHasMore.value).toBe(true)
    failTasks = false
    const taskQueriesBeforePaging = taskHistoryQueries().length
    await vm.native.loadMoreHistory()
    await flushPromises()
    expect(historyQueries().at(-1)?.get('from_ns')).toBe(firstRange.get('from_ns'))
    expect(historyQueries().at(-1)?.get('before_ns')).toBe(firstRange.get('before_ns'))
    expect(taskHistoryQueries()).toHaveLength(taskQueriesBeforePaging)
    expect(vm.native.observations.value.map(row => row.peer_name)).toEqual(['AP-1', 'AP-2'])
    expect(vm.native.historyHasMore.value).toBe(false)
    expect(wrapper.find('[data-testid="mr-mesh-history-next"]').exists()).toBe(false)
    await vm.native.loadMoreTaskHistory()
    await flushPromises()
    expect(taskHistoryQueries().at(-1)?.get('after_observed_at_ns')).toBe('1797897600123456789')
    expect(taskHistoryQueries().at(-1)?.get('after_task_id')).toBe('53')
    expect(vm.native.historyItems.value).toHaveLength(3)
    expect(vm.native.historyItems.value.at(-1)).toMatchObject({ task_id: '55', session_id: '56' })
    expect(wrapper.find('[data-testid="mr-mesh-task-history-next"]').exists()).toBe(false)
    await expectFreshHistory()
    repeatBoundary = true
    await vm.native.loadMoreHistory()
    expect(vm.native.observations.value.map(row => row.peer_name)).toEqual(['AP-1'])
    expect(vm.native.historyHasMore.value).toBe(true)
    repeatBoundary = false
    await vm.native.loadMoreHistory()
    await flushPromises()
    expect(wrapper.get('[data-testid="mr-mesh-current-task-evidence"]').text()).toContain(`Task 51 · Session 52 · RUNNING · Facts — · Raw receipt SHA-256 ${'b'.repeat(64)}`)
    expect(vm.native.canCollect.value).toBe(false)
    expect(wrapper.get('[data-testid="mesh-latest-summary"]').text()).toContain('1 条设备报告观测')
    const historyCallsBefore=api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/history-index/mr-mesh?')).length
    const callsBeforeAutoRefresh = api.mock.calls.length
    await vi.advanceTimersByTimeAsync(10_000)
    await flushPromises()
    expect(api.mock.calls.length).toBeGreaterThan(callsBeforeAutoRefresh)
    expect(vm.native.observations.value.map(row=>row.peer_name)).toEqual(['AP-1','AP-2'])
    expect(api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/history-index/mr-mesh?')).length).toBe(historyCallsBefore)
    // The previous task is terminal. A new actual bridge call is still
    // pending when its independently persisted current Task appears.
    cancelAvailable = false
    await vi.advanceTimersByTimeAsync(10_000); await flushPromises()
    expect(vm.native.currentTask.value?.individualCancelAvailable).toBe(false)
    expect(vm.native.canCollect.value).toBe(false)
    await vm.native.collect()
    expect(runtime.collect).not.toHaveBeenCalled()
    failTaskRead = true
    await vi.advanceTimersByTimeAsync(10_000); await flushPromises()
    expect(vm.native.taskError.value).toContain('task status unavailable')
    expect(vm.native.canCollect.value).toBe(false)
    failTaskRead = false
    taskState='CANCELLED';cancelAvailable=false
    await vi.advanceTimersByTimeAsync(10_000);await flushPromises()
    expect(vm.native.canCollect.value).toBe(true)
    let finish!:(value:{status:'raw_only';task_id:string;session_id:string;fact_count:null;raw_receipt_sha256:string})=>void
    runtime.collect.mockReturnValueOnce(new Promise(resolve=>{finish=resolve}) as never)
    const pending=vm.native.collect()
    await flushPromises()
    expect(runtime.collect).toHaveBeenCalledWith({ operation: 'mr-mesh-link', deviceId: '31', addressId: '41' })
    expect(vm.native.collecting.value).toBe(true)
    expect(vm.native.busy.value).toBe(true)
    expect(vm.native.canCollect.value).toBe(false)
    liveTaskId=81;liveSessionId=82;taskState='RUNNING';cancelAvailable=true;pendingStop=true
    const historyBeforePoll=api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/history-index/mr-mesh?')).length
    await vi.advanceTimersByTimeAsync(1000);await flushPromises()
    expect(vm.native.currentTask.value?.taskId).toBe('81')
    expect(wrapper.get('[data-testid="mr-mesh-stop"]').attributes('disabled')).toBeUndefined()
    await vm.native.stopCurrentTask();await flushPromises()
    expect(api.mock.calls.some(([path,options])=>path.startsWith('/api/v2/integer/unattended/tasks/81/cancel?')&&path.includes('session_id=82')&&options?.method==='POST')).toBe(true)
    expect(vm.native.taskError.value).toBe('')
    expect(vm.native.feedback.value).toContain('仍在排空')
    expect(vm.native.collecting.value).toBe(true)
    expect(vm.native.busy.value).toBe(true)
    expect(vm.native.canCollect.value).toBe(false)
    expect(api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/history-index/mr-mesh?')).length).toBe(historyBeforePoll)
    taskState='RAW_ONLY';cancelAvailable=false;pendingStop=false
    finish({status:'raw_only',task_id:'81',session_id:'82',fact_count:null,raw_receipt_sha256:'b'.repeat(64)})
    await pending;await flushPromises()
    expect(vm.native.collecting.value).toBe(false)
    expect(vm.native.busy.value).toBe(false)
    const afterCollectPolls=api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/unattended/tasks?')).length
    await vi.advanceTimersByTimeAsync(1000);await flushPromises()
    expect(api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/unattended/tasks?')).length).toBe(afterCollectPolls)
    expect(vm.native.feedback.value).toContain('仅保留原始数据，未确认解析')
    expect(vm.native.historyItems.value).toHaveLength(2)
    await vm.native.loadRaw(vm.native.historyItems.value[0])
    expect(vm.native.rawEvidence.value?.text).toBe(rawText)
    const failedRaw = new TextEncoder().encode('original failed round')
    const failedRawDigest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', failedRaw)), b => b.toString(16).padStart(2, '0')).join('')
    vi.mocked(fetch).mockImplementationOnce(async path => {
      const url = new URL(String(path), 'http://localhost')
      expect(url.pathname).toBe('/api/v2/integer/tasks/history/53/raw')
      expect(url.searchParams.get('session_id')).toBe('54')
      expect(url.searchParams.get('receipt_sha256')).toBe('f'.repeat(64))
      return new Response(failedRaw, { headers: { 'cache-control': 'no-store',
        'x-netconsole-raw-receipt-sha256': 'f'.repeat(64), 'x-netconsole-raw-payload-sha256': failedRawDigest } })
    })
    await vm.native.loadRaw(vm.native.historyItems.value[1])
    expect(vm.native.rawEvidence.value?.text).toBe('original failed round')
    runtime.collect.mockResolvedValue({ status: 'unconfirmed' })
    await vm.native.collect()
    await flushPromises()
    expect(vm.native.recoveryAvailable.value).toBe(true)
    await vm.native.recoverCurrent()
    await flushPromises()
    expect(runtime.recover).toHaveBeenCalledWith({ operation: 'mr-mesh-link', deviceId: '31', addressId: '41' })
    expect(vm.native.recoveryAvailable.value).toBe(false)
    vi.setSystemTime('2026-12-25T00:00:00Z')
    const start = Date.parse('2026-12-22T00:00:00Z'), end = start + 60_000
    const localInput = (time: number) => new Date(time - new Date(time).getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
    const rangePreset = wrapper.get('select[aria-label="MR 历史时间范围"]')
    await rangePreset.setValue('custom')
    const countBeforeInvalidRange = historyQueries().length
    await readHistory.trigger('click')
    expect(historyQueries()).toHaveLength(countBeforeInvalidRange)
    if (process.env.TZ === 'America/New_York') {
      expect(new Date('2026-03-08T02:30').getHours()).toBe(3)
      await wrapper.get('input[aria-label="MR 历史开始"]').setValue('2026-03-08T02:30')
      await wrapper.get('input[aria-label="MR 历史结束"]').setValue('2026-03-08T03:45')
      await readHistory.trigger('click')
      expect(historyQueries()).toHaveLength(countBeforeInvalidRange)
    }
    await wrapper.get('input[aria-label="MR 历史开始"]').setValue(localInput(start))
    await wrapper.get('input[aria-label="MR 历史结束"]').setValue(localInput(end))
    await expectFreshHistory()
    const toNs = (time: number) => String(BigInt(time) * 1_000_000n)
    expect(historyQueries().at(-1)?.get('from_ns')).toBe(toNs(start))
    expect(historyQueries().at(-1)?.get('before_ns')).toBe(toNs(end))
    expect(taskHistoryQueries().at(-1)?.get('after_observed_at_ns')).toBe(toNs(start))
    expect(taskHistoryQueries().at(-1)?.get('before_observed_at_ns')).toBe(toNs(end))
    expect(vm.native.historyItems.value).toHaveLength(2)
    const staleTask = vm.native.historyItems.value[0]
    let resolveRaw!: (response: Response) => void
    vi.mocked(fetch).mockImplementationOnce(() => new Promise(resolve => { resolveRaw = resolve }))
    const pendingRaw = vm.native.loadRaw(staleTask)
    await flushPromises()
    await rangePreset.setValue('24h')
    resolveRaw(new Response(rawPayload, { status: 200, headers: {
      'cache-control': 'no-store', 'x-netconsole-raw-receipt-sha256': 'b'.repeat(64), 'x-netconsole-raw-payload-sha256': rawDigest,
    } }))
    await pendingRaw
    expect(vm.native.rawEvidence.value).toBeNull()
    expect(vm.native.historyItems.value).toHaveLength(0)
    // If the runtime scope actually changes, abort old Task reads and stop
    // the fast poll; a late old-launch result cannot revive the old page.
    failFirstHistory = true
    await vm.native.selectDevice('31')
    await flushPromises()
    expect(vm.native.observations.value).toBeNull()
    expect(vm.native.canCollect.value).toBe(true)
    let finishOld!:(value:{status:'raw_only'})=>void
    runtime.collect.mockReturnValueOnce(new Promise(resolve=>{finishOld=resolve}) as never)
    const oldLaunch=vm.native.collect();await flushPromises()
    expect(vm.native.collecting.value).toBe(true)
    setActiveSiteContext({site_id:'42',revision:'c'.repeat(32),display_name:'other'})
    await flushPromises()
    expect(vm.native.collecting.value).toBe(false)
    const oldPolls=api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/unattended/tasks?')).length
    await vi.advanceTimersByTimeAsync(1000);await flushPromises()
    expect(api.mock.calls.filter(([path])=>path.startsWith('/api/v2/integer/unattended/tasks?')).length).toBe(oldPolls)
    finishOld({status:'raw_only'});await oldLaunch;await flushPromises()
    expect(vm.native.feedback.value).toBe('')
  } finally { wrapper.unmount() }
})
