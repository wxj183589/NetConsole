import { afterEach, expect, it, vi } from 'vitest'
import {
  getIntegerUnattendedStatus, startIntegerUnattended, stopIntegerUnattended, getIntegerUnattendedTasks, getIntegerSavedUnattendedPlan, saveIntegerUnattendedPlan, cancelIntegerFiniteTask, stopIntegerHeartbeatWindow, stopIntegerSyslogRun, type IntegerUnattendedStatus, type IntegerUnattendedSelection,
} from './v2IntegerUnattended'
import { getIntegerResidentPlanExecutions, isExactGroundSyslogTerminalRecovery } from './v2IntegerUnattended'

const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
const absent = { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' } as const
const ready: IntegerUnattendedStatus = {
  model: 'netconsole-v2-integer', schema_version: 1, site_id: scope.siteId, launch_id: scope.launchId,
  state: 'OPEN', availability: 'PARTIAL', terminal_for_launch: false, aggregate_start_available: false,
  owners: {
    quick_ping: absent, heartbeat: absent, fit_ap_optical: absent, switch_lldp: absent,
    switch_port_inventory: absent, ac_fit_ap_resources: absent, mr_mesh_link: absent, ac_mesh_link: absent, config_snapshot: absent, device_diagnostic: absent,
    syslog: { configured: true, state: 'READY', drain: 'NOT_PROBED' },
  },
}
const pending = {
  ...ready, state: 'DRAIN_PENDING', terminal_for_launch: true,
  owners: { ...ready.owners, syslog: { configured: true, state: 'RUNNING', drain: 'UNCONFIRMED' } },
}
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), {
  status, headers: { 'Content-Type': 'application/json' },
})
afterEach(() => vi.unstubAllGlobals())

const residentHistoryPage = {
  site_id: scope.siteId, launch_id: scope.launchId, plan_generation: '2',
  items: [], next_cursor: null, unindexed_sources: [],
}
const residentLatest = {
  execution_key: '7.QUICK_PING.4', plan_generation: '2', activation_sequence: '7', origin_launch_id: 'b'.repeat(32),
  source: 'QUICK_PING', round_number: 4, run_id: null, parent_task_id: null, state: 'CANCELLED',
  started_at_ns: null, completed_at_ns: '1798614000000000000', failure_reason: 'STOPPED_BEFORE_DISPATCH', tasks: [{
    task_id: '8', session_id: '9', run_id: null, operation: 'QUICK_PING', state: 'CANCELLED',
    outcome: 'CANCELLED', started_at_ns: null, completed_at_ns: '1798614000000000000',
    failure_reason: 'STOPPED_BEFORE_DISPATCH', history: { fact_count: 0, raw_receipt_sha256: null },
  }],
}

it('requests the latest verified completion only on an opted-in first history page', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(json({ ...residentHistoryPage, latest_completed: residentLatest }))
    .mockResolvedValueOnce(json({ ...residentHistoryPage, latest_completed: null }))
    .mockResolvedValueOnce(json(residentHistoryPage))
  vi.stubGlobal('fetch', fetchMock)
  const options = { planGeneration: '2', cursor: null, signal: new AbortController().signal, includeLatest: true }
  await expect(getIntegerResidentPlanExecutions(scope, options)).resolves.toMatchObject({ latest_completed: residentLatest })
  await expect(getIntegerResidentPlanExecutions(scope, options)).resolves.toHaveProperty('latest_completed', null)
  await expect(getIntegerResidentPlanExecutions(scope, { ...options, cursor: 'next', includeLatest: false })).resolves.toEqual(residentHistoryPage)
  await expect(getIntegerResidentPlanExecutions(scope, { ...options, cursor: 'next' })).rejects.toThrow('历史范围未确认')
  expect(fetchMock).toHaveBeenCalledTimes(3)
  expect(new URL(String(fetchMock.mock.calls[0]![0]), 'http://test.invalid').searchParams.get('include_latest')).toBe('1')
  const continuation = new URL(String(fetchMock.mock.calls[2]![0]), 'http://test.invalid').searchParams
  expect(continuation.get('cursor')).toBe('next')
  expect(continuation.has('include_latest')).toBe(false)
})

it.each([
  residentHistoryPage,
  { ...residentHistoryPage, launch_id: 'c'.repeat(32), latest_completed: residentLatest },
  { ...residentHistoryPage, latest_completed: { ...residentLatest, plan_generation: '3' } },
  { ...residentHistoryPage, latest_completed: { ...residentLatest, origin_launch_id: 'invalid' } },
  { ...residentHistoryPage, latest_completed: { ...residentLatest, state: 'UNCONFIRMED' } },
  { ...residentHistoryPage, latest_completed: { ...residentLatest, completed_at_ns: null } },
  { ...residentHistoryPage, latest_completed: { ...residentLatest, tasks: [{}] } },
])('rejects malformed or out-of-scope latest completion %#', async (page) => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json(page)))
  await expect(getIntegerResidentPlanExecutions(scope, {
    planGeneration: '2', cursor: null, signal: new AbortController().signal, includeLatest: true,
  })).rejects.toThrow('执行证据未确认')
})

const optical = { device_id:'9007199254740993', address_id:'41', role:'BACKUP', address:'192.0.2.74',
  ac_id:'7', ac_address_id:'8', ac_address:'2001:db8::7' } as const
const acMesh = { device_id:'7', address_id:'8', role:'BACKUP', address:'2001:db8::7' } as const
const dedicated: IntegerUnattendedSelection = { quick_ping_targets:[], heartbeat_targets:[], syslog:false, syslog_revision:null,
  period_seconds:5, fit_ap_optical_targets:[optical] }

it('rejects ambiguous dedicated targets and missing or too-short mixed periods before calling the host', async () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch',fetchMock)
  const anotherAp = { ...optical, device_id:'9', address_id:'42' }
  const invalid: IntegerUnattendedSelection[] = [
    { ...dedicated, ac_mesh_targets:[{...acMesh,device_id:'10',address_id:'11'}], period_seconds:4 },
    { ...dedicated, quick_ping_targets:[{device_id:'5',address_id:'6'}], period_seconds:undefined },
    { ...dedicated, syslog:true, syslog_revision:'a'.repeat(64), period_seconds:undefined },
    { ...dedicated, heartbeat_targets:undefined, heartbeat_target:{device_id:'5',address_id:'6'} },
    { ...dedicated, fit_ap_optical_targets:[optical,{...anotherAp,ac_address_id:'10'}] },
    { ...dedicated, fit_ap_optical_targets:[optical,{...anotherAp,role:'PRIMARY'}] },
    { ...dedicated, fit_ap_optical_targets:[{...optical,ac_address:'ff00::7'}] },
    { ...dedicated, fit_ap_optical_targets:[{...optical,ac_id:optical.device_id}] },
    { ...dedicated, fit_ap_optical_targets:[], ac_mesh_targets:[acMesh,acMesh] },
    { ...dedicated, fit_ap_optical_targets:[], ac_mesh_targets:[acMesh], period_seconds:4 },
  ]
  for (const selection of invalid) await expect(startIntegerUnattended(scope,selection)).rejects.toThrow('管理地址')
  expect(fetchMock).not.toHaveBeenCalled()
})

it('rejects save readback that substitutes another AC address identity for the selected FIT-AP', async () => {
  const plan = { quick_ping_targets:[], heartbeat_targets:[], syslog:false, period_seconds:1, fit_ap_optical_targets:[optical] }
  const stored = { ...ready, schema_ready:true, revision:'b'.repeat(64), plan:{...plan,fit_ap_optical_targets:[{
    ...optical, ac_address_id:'9', state:'READY', reason:null, device_name:'轨旁 FIT-AP', ac_name:'AC',
  }]} }
  const fetchMock = vi.fn(async () => json(stored))
  vi.stubGlobal('fetch',fetchMock)
  await expect(saveIntegerUnattendedPlan(scope,plan,null,null)).rejects.toThrow('保存回读未确认')
  expect(fetchMock).toHaveBeenCalledTimes(1)
})

it('uses current scope and an explicit empty POST, accepting pending without claiming completion', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) =>
    String(input).includes('/stop?') ? json(pending, 202) : json(ready))
  vi.stubGlobal('fetch', fetchMock)
  const signal = new AbortController().signal
  expect(await getIntegerUnattendedStatus(scope, signal)).toEqual(ready)
  expect(await stopIntegerUnattended(scope, signal)).toEqual(pending)
  const calls = fetchMock.mock.calls as unknown as Array<[RequestInfo | URL, RequestInit?]>
  expect(calls.map(([url]) => String(url))).toEqual(['status', 'stop'].map(
    endpoint => `/api/v2/integer/unattended/${endpoint}?site_id=${scope.siteId}&launch_id=${scope.launchId}`,
  ))
  expect(calls.map(([, init]) => init?.method)).toEqual([undefined, 'POST'])
  expect(calls[1]![1]?.body).toBeUndefined()
})

it('accepts an exact local-stop offer after its failed round worker exits', async () => {
  const failed: IntegerUnattendedStatus = {
    ...ready,
    owners: { ...ready.owners, heartbeat: { configured: true, state: 'READY', drain: 'NOT_PROBED' } },
    cycle: {
      active: false, state: 'FAILED', period_seconds: 2, rounds_started: 1, rounds_completed: 0,
      last_results: [{ owner: 'heartbeat', status: 'UNCONFIRMED' }], fault: 'HEARTBEAT_WINDOW_FAILED',
      generation: 12, local_stop_available: true, local_stop_pending: false,
    },
    aggregate_start_available: false,
    aggregate_reserved_owners: ['heartbeat'],
  }
  const fetchMock = vi.fn(async () => json(failed))
  vi.stubGlobal('fetch', fetchMock)
  expect(await getIntegerUnattendedStatus(scope)).toEqual(failed)
})

it('accepts a read-only pending stop only when prior trackside drainage is unconfirmed', async () => {
  const prior = { ...pending, availability: 'EMPTY', owners: { ...ready.owners, syslog: absent }, prior_trackside_drain_unconfirmed: true }
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(json(prior, 202))
    .mockResolvedValueOnce(json({ ...prior, prior_trackside_drain_unconfirmed: undefined }))
    .mockResolvedValueOnce(json({ ...prior, state: 'DRAINED' }))
    .mockResolvedValueOnce(json({ ...pending, prior_trackside_drain_unconfirmed: true }))
  vi.stubGlobal('fetch', fetchMock)
  await expect(stopIntegerUnattended(scope)).resolves.toEqual(prior)
  for (let index = 0; index < 3; index++) {
    await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('Host')
  }
})

it.each([
  { ...ready, site_id: '9007199254740994' },
  { ...ready, launch_id: 'b'.repeat(32) },
  { ...ready, aggregate_start_available: true },
  { ...ready, availability: 'ALL_CONFIGURED' },
  { ...ready, state: 'DRAINED', terminal_for_launch: true },
  { ...ready, state: 'DRAIN_FAILED', terminal_for_launch: true },
  { ...ready, owners: { ...ready.owners, syslog: absent } },
  { ...ready, owners: { ...ready.owners, heartbeat: { configured: false, state: 'RUNNING', drain: 'NOT_CONFIGURED' } } },
])('rejects wrong scope or contradictory owner and aggregate states', async value => {
  vi.stubGlobal('fetch', vi.fn(async () => json(value)))
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('Host')
})

it('accepts a verified archive after terminal drain while keeping old responses and pending rules', async () => {
  const run = { run_id: '9007199254740993', session_id: '9007199254740995', state: 'ARCHIVED' }
  const drained = {
    ...ready, state: 'DRAINED', terminal_for_launch: true,
    owners: { ...ready.owners, syslog: { configured: true, state: 'STOPPED', drain: 'DRAINED' } },
  }
  const openRun = { ...ready, ground_syslog_run: { ...run, state: 'STOP_AVAILABLE' } }
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(json(openRun))
    .mockResolvedValueOnce(json(drained))
    .mockResolvedValueOnce(json({ ...drained, ground_syslog_run: run }))
    .mockResolvedValueOnce(json({ ...pending, ground_syslog_run: run }))
    .mockResolvedValueOnce(json({ ...drained, ground_syslog_run: { ...run, state: 'STOP_AVAILABLE' } }))
    .mockResolvedValueOnce(json({ ...drained, state: 'DRAIN_FAILED', owners: { ...ready.owners, syslog: { configured: true, state: 'STOPPED', drain: 'FINALIZATION_FAILED' } }, ground_syslog_run: run }))
  vi.stubGlobal('fetch', fetchMock)
  expect(await getIntegerUnattendedStatus(scope)).toEqual(openRun)
  expect(await getIntegerUnattendedStatus(scope)).toEqual(drained)
  expect(await stopIntegerUnattended(scope)).toMatchObject({ ground_syslog_run: run })
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('本计划 Syslog')
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('本计划 Syslog')
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('本计划 Syslog')
})

it('allows recovery only for the witnessed launch and exact Syslog run and session', async () => {
  const marker = { run_id: 13, session_id: 14, previous_drain: 'FINALIZATION_FAILED' } as const
  const failed: IntegerUnattendedStatus = {
    ...ready, state: 'DRAIN_FAILED', terminal_for_launch: true,
    owners: { ...ready.owners, syslog: { configured: true, state: 'UNAVAILABLE', drain: 'FINALIZATION_FAILED' } },
    ground_syslog_terminal_recovery: { ...marker, state: 'RETRY_AVAILABLE' },
  }
  const recovered: IntegerUnattendedStatus = {
    ...failed, state: 'DRAINED',
    owners: { ...ready.owners, syslog: { configured: true, state: 'STOPPED', drain: 'DRAINED' } },
    ground_syslog_run: { run_id: 13, session_id: 14, state: 'ARCHIVED' },
    ground_syslog_terminal_recovery: { ...marker, state: 'RECOVERED' },
  }
  const independent = { ...marker, origin: 'INDEPENDENT' } as const
  const independentFailed = { ...failed, ground_syslog_terminal_recovery: { ...independent, state: 'RETRY_AVAILABLE' } }
  const independentRecovered = { ...recovered, ground_syslog_run: undefined,
    ground_syslog_terminal_recovery: { ...independent, state: 'RECOVERED' } }
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(json(failed))
    .mockResolvedValueOnce(json(recovered))
    .mockResolvedValueOnce(json(independentFailed))
    .mockResolvedValueOnce(json(independentRecovered))
    .mockResolvedValueOnce(json({ ...independentRecovered, ground_syslog_run: recovered.ground_syslog_run }))
    .mockResolvedValueOnce(json({ ...recovered, ground_syslog_run: { ...recovered.ground_syslog_run, session_id: 15 } }))
    .mockResolvedValueOnce(json({ ...failed, owners: { ...failed.owners, heartbeat: { configured: true, state: 'RUNNING', drain: 'UNCONFIRMED' } } }))
    .mockResolvedValueOnce(json({ ...recovered, launch_id: 'b'.repeat(32) }))
  vi.stubGlobal('fetch', fetchMock)
  expect(isExactGroundSyslogTerminalRecovery(await getIntegerUnattendedStatus(scope), await getIntegerUnattendedStatus(scope))).toBe(true)
  const exactIndependentFailure = await getIntegerUnattendedStatus(scope)
  const exactIndependentRecovery = await getIntegerUnattendedStatus(scope)
  expect(isExactGroundSyslogTerminalRecovery(exactIndependentFailure, exactIndependentRecovery)).toBe(true)
  expect(isExactGroundSyslogTerminalRecovery(failed, exactIndependentRecovery)).toBe(false)
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('Syslog')
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('Syslog')
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('Syslog')
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('Host')
  expect(isExactGroundSyslogTerminalRecovery(failed, { ...recovered, ground_syslog_terminal_recovery: undefined })).toBe(false)
  expect(isExactGroundSyslogTerminalRecovery(failed, { ...recovered, launch_id: 'b'.repeat(32) })).toBe(false)
  expect(isExactGroundSyslogTerminalRecovery(failed, { ...recovered, ground_syslog_terminal_recovery: { ...marker, state: 'RECOVERED', session_id: 15 } })).toBe(false)
  expect(isExactGroundSyslogTerminalRecovery(recovered, failed)).toBe(false)
})

it('does not issue malformed identities or a newline-suffixed launch', async () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  await expect(stopIntegerUnattended({ ...scope, siteId: 9007199254740992 })).rejects.toThrow('无效')
  await expect(stopIntegerUnattended({ ...scope, siteId: '1\n' })).rejects.toThrow('无效')
  await expect(stopIntegerUnattended({ ...scope, launchId: scope.launchId + '\n' })).rejects.toThrow('无效')
  expect(fetchMock).not.toHaveBeenCalled()
})

it('distinguishes exact persisted Tasks evidence from an unlinked native run', async () => {
  const snapshot = {
    ...ready, coverage: 'CURRENT_HOST_BOUND_ONLY',
    quick_ping_task: { status: 'READ', task: {
      task_id: 1, session_id: '9007199254740995', persisted_state: 'COMPLETED',
      fact_evidence: 'UNCONFIRMED', verified_facts: null,
    } },
    other_runs: [{ owner: 'syslog', identity_origin: 'HOST_BOUND_RUN', run_id: 1, session_id: 2, tasks_binding: 'READ', tasks: [
      { task_id: 3, session_id: 4, operation: 'SYSLOG', state: 'RAW_ONLY', outcome: 'RAW_ONLY', fact_count: 1 },
    ] }],
  }
  const fetchMock = vi.fn(async () => json(snapshot))
  vi.stubGlobal('fetch', fetchMock)
  expect(await getIntegerUnattendedTasks(scope)).toEqual(snapshot)
  const calls = fetchMock.mock.calls as unknown as Array<[RequestInfo | URL, RequestInit?]>
  expect(String(calls[0]![0])).toContain('/unattended/tasks?')
  expect(calls[0]![1]?.method).toBeUndefined()
  vi.stubGlobal('fetch', vi.fn(async () => json({
    ...snapshot, quick_ping_task: { ...snapshot.quick_ping_task, task: {
      ...snapshot.quick_ping_task.task, verified_facts: 3,
    } },
  })))
  await expect(getIntegerUnattendedTasks(scope)).rejects.toThrow('Facts')
})

it('accepts a queued exact owner without treating queue admission as persisted Tasks evidence', async () => {
  const queued = {
    ...ready, coverage: 'CURRENT_HOST_BOUND_ONLY',
    owners: { ...ready.owners, switch_lldp: { configured: true, state: 'QUEUED', drain: 'NOT_PROBED' } },
    quick_ping_task: { status: 'NOT_BOUND', task: null }, other_runs: [],
  }
  vi.stubGlobal('fetch', vi.fn(async () => json(queued)))
  const result = await getIntegerUnattendedTasks(scope)
  expect(result.owners.switch_lldp.state).toBe('QUEUED')
  expect(result.quick_ping_task.task).toBeNull()
  expect(result.other_runs).toEqual([])
})

it('verifies the eighth owner and exact finite MR session without inventing a Ground run', async () => {
  const snapshot = {
    ...ready, coverage: 'CURRENT_HOST_BOUND_ONLY',
    owners: { ...ready.owners, mr_mesh_link: { configured: true, state: 'QUEUED', drain: 'NOT_PROBED' } },
    quick_ping_task: { status: 'NOT_BOUND', task: null },
    other_runs: [{
      owner: 'mr_mesh_link', identity_origin: 'HOST_BOUND_SESSION', run_id: null,
      session_id: '9007199254740997', tasks_binding: 'READ',
      tasks: [{task_id: 55, session_id: '9007199254740997', operation: 'MR_MESH_LINK',
        state: 'ADMITTED', outcome: null, fact_count: null}],
    }],
  }
  vi.stubGlobal('fetch', vi.fn(async () => json(snapshot)))
  expect((await getIntegerUnattendedTasks(scope)).owners.mr_mesh_link.state).toBe('QUEUED')
  const wrongRun = { ...snapshot, other_runs: [{ ...snapshot.other_runs[0], identity_origin: 'HOST_BOUND_RUN', run_id: 55 }] }
  vi.stubGlobal('fetch', vi.fn(async () => json(wrongRun)))
  await expect(getIntegerUnattendedTasks(scope)).rejects.toThrow('Host')
  const wrongSession = { ...snapshot, other_runs: [{ ...snapshot.other_runs[0], session_id: 99 }] }
  vi.stubGlobal('fetch', vi.fn(async () => json(wrongSession)))
  await expect(getIntegerUnattendedTasks(scope)).rejects.toThrow('Host')
  const wrongDrain = { ...ready, state: 'DRAINED', terminal_for_launch: true, owners: {
    ...ready.owners, syslog: { configured: true, state: 'STOPPED', drain: 'DRAINED' },
    mr_mesh_link: { configured: true, state: 'DRAIN_UNCONFIRMED', drain: 'UNCONFIRMED' },
  } }
  vi.stubGlobal('fetch', vi.fn(async () => json(wrongDrain)))
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('Host')
})

it('validates ordinary optical host session and rejects cross-operation evidence', async () => {
  const snapshot = { ...ready, coverage: 'CURRENT_HOST_BOUND_ONLY',
    owners: { ...ready.owners, fit_ap_optical: { configured: true, state: 'ATTEMPTED', drain: 'NOT_PROBED' } },
    quick_ping_task: { status: 'NOT_BOUND', task: null },
    other_runs: [{ owner:'fit_ap_optical', identity_origin:'HOST_BOUND_SESSION', run_id:null,
      session_id:'9007199254740999', tasks_binding:'READ',
      tasks:[{task_id:99,session_id:'9007199254740999',operation:'FIT_AP_OPTICAL',state:'COMPLETED',outcome:'OBSERVED',fact_count:1}] }],
  }
  vi.stubGlobal('fetch', vi.fn(async () => json(snapshot)))
  expect((await getIntegerUnattendedTasks(scope)).other_runs[0]?.tasks[0]?.operation).toBe('FIT_AP_OPTICAL')
  const wrong = { ...snapshot, other_runs:[{...snapshot.other_runs[0],tasks:[{...snapshot.other_runs[0]!.tasks[0],operation:'AC_MESH_LINK'}]}] }
  vi.stubGlobal('fetch',vi.fn(async()=>json(wrong)))
  await expect(getIntegerUnattendedTasks(scope)).rejects.toThrow('Host')
})
it('validates ordinary AC resource host session and rejects cross-operation evidence', async () => {
  const snapshot = { ...ready, coverage: 'CURRENT_HOST_BOUND_ONLY',
    owners: { ...ready.owners, ac_fit_ap_resources: { configured: true, state: 'ATTEMPTED', drain: 'NOT_PROBED' } },
    quick_ping_task: { status: 'NOT_BOUND', task: null },
    other_runs: [{ owner:'ac_fit_ap_resources', identity_origin:'HOST_BOUND_SESSION', run_id:null,
      session_id:'9007199254740999', tasks_binding:'READ',
      tasks:[{task_id:99,session_id:'9007199254740999',operation:'AC_FIT_AP_RESOURCES',state:'COMPLETED',outcome:'OBSERVED',fact_count:1}] }],
  }
  vi.stubGlobal('fetch', vi.fn(async () => json(snapshot)))
  expect((await getIntegerUnattendedTasks(scope)).other_runs[0]?.tasks[0]?.operation).toBe('AC_FIT_AP_RESOURCES')
  const wrong = { ...snapshot, other_runs:[{...snapshot.other_runs[0],tasks:[{...snapshot.other_runs[0]!.tasks[0],operation:'AC_MESH_LINK'}]}] }
  vi.stubGlobal('fetch',vi.fn(async()=>json(wrong)))
  await expect(getIntegerUnattendedTasks(scope)).rejects.toThrow('Host')
})
it('validates ordinary switch LLDP host session and rejects cross-operation evidence', async () => {
  const snapshot = { ...ready, coverage: 'CURRENT_HOST_BOUND_ONLY',
    owners: { ...ready.owners, switch_lldp: { configured: true, state: 'ATTEMPTED', drain: 'NOT_PROBED' } },
    quick_ping_task: { status: 'NOT_BOUND', task: null },
    other_runs: [{ owner:'switch_lldp', identity_origin:'HOST_BOUND_SESSION', run_id:null,
      session_id:'9007199254740999', tasks_binding:'READ',
      tasks:[{task_id:99,session_id:'9007199254740999',operation:'SWITCH_LLDP',state:'COMPLETED',outcome:'OBSERVED',fact_count:1}] }],
  }
  vi.stubGlobal('fetch', vi.fn(async () => json(snapshot)))
  expect((await getIntegerUnattendedTasks(scope)).other_runs[0]?.tasks[0]?.operation).toBe('SWITCH_LLDP')
  const wrong = { ...snapshot, other_runs:[{...snapshot.other_runs[0],tasks:[{...snapshot.other_runs[0]!.tasks[0],operation:'AC_MESH_LINK'}]}] }
  vi.stubGlobal('fetch',vi.fn(async()=>json(wrong)))
  await expect(getIntegerUnattendedTasks(scope)).rejects.toThrow('Host')
})
it('validates ordinary switch inventory host session and rejects cross-operation evidence', async () => {
  const snapshot = { ...ready, coverage: 'CURRENT_HOST_BOUND_ONLY',
    owners: { ...ready.owners, switch_port_inventory: { configured: true, state: 'ATTEMPTED', drain: 'NOT_PROBED' } },
    quick_ping_task: { status: 'NOT_BOUND', task: null },
    other_runs: [{ owner:'switch_port_inventory', identity_origin:'HOST_BOUND_SESSION', run_id:null,
      session_id:'9007199254740999', tasks_binding:'READ',
      tasks:[{task_id:99,session_id:'9007199254740999',operation:'SWITCH_PORT_INVENTORY',state:'COMPLETED',outcome:'OBSERVED',fact_count:1}] }],
  }
  vi.stubGlobal('fetch', vi.fn(async () => json(snapshot)))
  expect((await getIntegerUnattendedTasks(scope)).other_runs[0]?.tasks[0]?.operation).toBe('SWITCH_PORT_INVENTORY')
  const wrong = { ...snapshot, other_runs:[{...snapshot.other_runs[0],tasks:[{...snapshot.other_runs[0]!.tasks[0],operation:'AC_MESH_LINK'}]}] }
  vi.stubGlobal('fetch',vi.fn(async()=>json(wrong)))
  await expect(getIntegerUnattendedTasks(scope)).rejects.toThrow('Host')
})
it('reads and cancels exact MR Channel Busy Tasks from the JobCenter snapshot', async () => {
  const task={task_id:'9007199254740998',session_id:'9007199254740999',operation:'MR_CHANNEL_BUSY',state:'RUNNING',
    outcome:null,fact_count:null,individual_cancel_available:true}
  const snapshot={...ready,coverage:'CURRENT_HOST_BOUND_ONLY',
    owners:{...ready.owners,mr_mesh_link:{configured:true,state:'BUSY',drain:'NOT_PROBED'}},
    quick_ping_task:{status:'NOT_BOUND',task:null},
    other_runs:[{owner:'mr_channel_busy',identity_origin:'HOST_BOUND_SESSION',run_id:null,
      session_id:task.session_id,tasks_binding:'READ',tasks:[task]}]}
  vi.stubGlobal('fetch',vi.fn(async()=>json(snapshot)))
  const tasks=await getIntegerUnattendedTasks(scope)
  expect(tasks.other_runs[0]?.tasks[0]?.operation).toBe('MR_CHANNEL_BUSY')
  const cancelResponse={site_id:scope.siteId,launch_id:scope.launchId,task_id:task.task_id,
    session_id:task.session_id,operation:task.operation,state:'CANCELLED',drain:'DRAINED'}
  const cancelFetch=vi.fn(async(_input:RequestInfo|URL)=>json(cancelResponse))
  vi.stubGlobal('fetch',cancelFetch)
  await expect(cancelIntegerFiniteTask(scope,{taskId:task.task_id,sessionId:task.session_id,operation:task.operation}))
    .resolves.toMatchObject({state:'CANCELLED',drain:'DRAINED'})
  expect(String(cancelFetch.mock.calls[0]![0])).toContain('operation=MR_CHANNEL_BUSY')
})


it('cancels exact current finite task and rejects a mismatched or optimistic drain response',async()=>{
  const task={taskId:'9007199254740994',sessionId:'9007199254740995',operation:'SWITCH_PORT_INVENTORY'}
  const pending={site_id:scope.siteId,launch_id:scope.launchId,task_id:task.taskId,session_id:task.sessionId,operation:task.operation,state:'RUNNING',drain:'DRAIN_PENDING'}
  const fetchMock=vi.fn().mockResolvedValueOnce(json(pending,202)).mockResolvedValueOnce(json({...pending,drain:'DRAINED'})).mockResolvedValueOnce(json({...pending,task_id:'3',drain:'DRAINED',state:'CANCELLED'}))
  vi.stubGlobal('fetch',fetchMock)
  expect(await cancelIntegerFiniteTask(scope,task)).toEqual(pending)
  expect(String(fetchMock.mock.calls[0]![0])).toContain(`/unattended/tasks/${task.taskId}/cancel?site_id=${scope.siteId}&launch_id=${scope.launchId}&session_id=${task.sessionId}&operation=${task.operation}`)
  expect(fetchMock.mock.calls[0]![1]).toMatchObject({method:'POST'})
  await expect(cancelIntegerFiniteTask(scope,task)).rejects.toThrow('未确认')
  await expect(cancelIntegerFiniteTask(scope,task)).rejects.toThrow('未确认')
  await expect(cancelIntegerFiniteTask(scope,{...task,operation:'SYSLOG'})).rejects.toThrow('无效')
  expect(fetchMock).toHaveBeenCalledTimes(3)
})


it.each(['DISPATCH_CLAIMED','CANCELLED'])('accepts Quick Ping drain with persisted state %s',async(state)=>{
  const task={taskId:'22',sessionId:'23',operation:'QUICK_PING'}
  const drained={site_id:scope.siteId,launch_id:scope.launchId,task_id:22,session_id:23,operation:'QUICK_PING',state,native_outcome:'CANCELLED',drain:'DRAINED'}
  vi.stubGlobal('fetch',vi.fn(async()=>json(drained)))
  expect(await cancelIntegerFiniteTask(scope,task)).toEqual(drained)
})


it('supports exact config task native drain without treating unresolved close as terminal',async()=>{
  const task={taskId:'26',sessionId:'27',operation:'CONFIG_SNAPSHOT'}
  const pending={site_id:scope.siteId,launch_id:scope.launchId,task_id:26,session_id:27,operation:task.operation,state:'DRAIN_UNCONFIRMED',drain:'DRAIN_PENDING'}
  vi.stubGlobal('fetch',vi.fn().mockResolvedValueOnce(json(pending,202)).mockResolvedValueOnce(json({...pending,drain:'DRAINED'})))
  expect(await cancelIntegerFiniteTask(scope,task)).toEqual(pending)
  await expect(cancelIntegerFiniteTask(scope,task)).rejects.toThrow('未确认')
})


it('uses exact Heartbeat window identity and rejects a stale or unconfirmed terminal reply',async()=>{
  const runId='9007199254740994';const pending={site_id:scope.siteId,launch_id:scope.launchId,run_id:runId,native_state:'DRAIN_UNCONFIRMED',drain:'DRAIN_PENDING'}
  const mock=vi.fn().mockResolvedValueOnce(json(pending,202)).mockResolvedValueOnce(json({...pending,drain:'DRAINED'})).mockResolvedValueOnce(json({...pending,run_id:'12'}))
  vi.stubGlobal('fetch',mock)
  expect(await stopIntegerHeartbeatWindow(scope,runId)).toEqual(pending)
  expect(String(mock.mock.calls[0]![0])).toContain(`/unattended/heartbeat-runs/${runId}/stop?site_id=${scope.siteId}&launch_id=${scope.launchId}`)
  await expect(stopIntegerHeartbeatWindow(scope,runId)).rejects.toThrow('未确认')
  await expect(stopIntegerHeartbeatWindow(scope,runId)).rejects.toThrow('未确认')
})


it('uses exact unified Syslog run/session and rejects unconfirmed archive success',async()=>{
  const pending={site_id:scope.siteId,launch_id:scope.launchId,run_id:'31',session_id:'32',drain:'DRAIN_PENDING',archive_confirmed:false}
  const mock=vi.fn().mockResolvedValueOnce(json(pending,202)).mockResolvedValueOnce(json({...pending,drain:'DRAINED'})).mockResolvedValueOnce(json({...pending,session_id:'33'}))
  vi.stubGlobal('fetch',mock)
  expect(await stopIntegerSyslogRun(scope,'31','32')).toEqual(pending)
  expect(String(mock.mock.calls[0]![0])).toContain(`/unattended/syslog-runs/31/stop?site_id=${scope.siteId}&launch_id=${scope.launchId}&session_id=32`)
  await expect(stopIntegerSyslogRun(scope,'31','32')).rejects.toThrow('未确认')
  await expect(stopIntegerSyslogRun(scope,'31','32')).rejects.toThrow('未确认')
})


it('retains exact optical task cancellation state and rejects premature drain',async()=>{
  const task={taskId:'51',sessionId:'52',operation:'FIT_AP_OPTICAL'}
  const pending={site_id:scope.siteId,launch_id:scope.launchId,task_id:51,session_id:52,operation:task.operation,state:'DRAIN_UNCONFIRMED',drain:'DRAIN_PENDING'}
  vi.stubGlobal('fetch',vi.fn().mockResolvedValueOnce(json(pending,202)).mockResolvedValueOnce(json({...pending,drain:'DRAINED'})))
  expect(await cancelIntegerFiniteTask(scope,task)).toEqual(pending)
  await expect(cancelIntegerFiniteTask(scope,task)).rejects.toThrow('未确认')
})

it('exposes exact unmounted optical Task rows without inventing a running owner, cancel, or Raw',async()=>{
  const batchId='d'.repeat(32)
  const preparation={batch_id:batchId,address:'192.0.2.81',role:'BACKUP',terminal_unconfirmed:true,recovery_available:true}
  const task={task_id:31,session_id:32,operation:'FIT_AP_OPTICAL',state:'ADMITTED',outcome:null,fact_count:null,raw_receipt_sha256:null,individual_cancel_available:false,preparation}
  const snapshot={...ready,coverage:'CURRENT_HOST_BOUND_ONLY',quick_ping_task:{status:'NOT_BOUND',task:null},other_runs:[],
    owners:{...ready.owners,fit_ap_optical:{configured:true,state:'READY',drain:'UNCONFIRMED'}},optical_tasks:[task]}
  const fetchMock=vi.fn().mockResolvedValueOnce(json(snapshot))
  vi.stubGlobal('fetch',fetchMock)
  expect((await getIntegerUnattendedTasks(scope)).optical_tasks).toEqual([task])
  const failed={...task,state:'FAILED',outcome:'FAILED',preparation:{...preparation,terminal_unconfirmed:false,recovery_available:false}}
  fetchMock.mockResolvedValueOnce(json({...snapshot,optical_tasks:[failed]}))
  expect((await getIntegerUnattendedTasks(scope)).optical_tasks).toEqual([failed])
  for(const invalid of [
    {...task,individual_cancel_available:true},
    {...task,raw_receipt_sha256:'a'.repeat(64)},
    {...task,state:'RUNNING'},
    {...task,preparation:{...preparation,batch_id:'wrong'}},
    {...failed,preparation:{...failed.preparation,recovery_available:true}},
  ]){
    fetchMock.mockResolvedValueOnce(json({...snapshot,optical_tasks:[invalid]}))
    await expect(getIntegerUnattendedTasks(scope)).rejects.toThrow('FIT-AP 光衰持久任务范围未确认')
  }
})

it('validates the independent MESH current tasks and rejects wrong target/owner evidence',async()=>{
  const target={device_id:11,address_id:21,address:'192.0.2.21',role:'PRIMARY'}
  const task={task_id:51,session_id:61,operation:'MR_MESH_LINK',state:'RUNNING',outcome:null,fact_count:null,individual_cancel_available:true,target}
  const second={...task,task_id:52,session_id:62,target:{device_id:12,address_id:22,address:'192.0.2.22',role:'BACKUP'}}
  const snap={...ready,coverage:'CURRENT_HOST_BOUND_ONLY',quick_ping_task:{status:'NOT_BOUND',task:null},
    owners:{...ready.owners,mr_mesh_link:{configured:true,state:'BUSY',drain:'NOT_PROBED'}},other_runs:[],mesh_tasks:[task,second]}
  vi.stubGlobal('fetch',vi.fn(async()=>json(snap)))
  expect((await getIntegerUnattendedTasks(scope)).mesh_tasks).toEqual([task,second])
  for(const invalid of [{...task,target:{...target,address_id:0}},{...task,operation:'AC_MESH_LINK'},{...task,task_id:52}]){
    vi.stubGlobal('fetch',vi.fn(async()=>json({...snap,mesh_tasks:[invalid,second]})))
    await expect(getIntegerUnattendedTasks(scope)).rejects.toThrow('MESH')
  }
})

it('accepts FAILED optical Raw only with exact digest and no verified Facts or cancellation',async()=>{
  const task={task_id:31,session_id:32,operation:'FIT_AP_OPTICAL',state:'FAILED',outcome:'FAILED',fact_count:null,raw_receipt_sha256:'a'.repeat(64),individual_cancel_available:false}
  const snapshot={...ready,coverage:'CURRENT_HOST_BOUND_ONLY',quick_ping_task:{status:'NOT_BOUND',task:null},other_runs:[],optical_tasks:[task]}
  const fetchMock=vi.fn().mockResolvedValueOnce(json(snapshot))
  vi.stubGlobal('fetch',fetchMock)
  expect((await getIntegerUnattendedTasks(scope)).optical_tasks).toEqual([task])
  for(const invalid of [{...task,raw_receipt_sha256:'wrong'},{...task,fact_count:1},{...task,individual_cancel_available:true},{...task,outcome:'OBSERVED'}]){
    fetchMock.mockResolvedValueOnce(json({...snapshot,optical_tasks:[invalid]}))
    await expect(getIntegerUnattendedTasks(scope)).rejects.toThrow('FIT-AP 光衰持久任务范围未确认')
  }
})


it.each([[[]],[['syslog']],[['quick_ping','quick_ping']],[['heartbeat']]])(
  'rejects invalid active aggregate reservation evidence %j',async reserved=>{
    const value={...ready,owners:{...ready.owners,quick_ping:{configured:true,state:'READY',drain:'NOT_PROBED'}},
      cycle:{active:true,state:'WAITING',period_seconds:7,rounds_started:1,rounds_completed:1,last_results:[{owner:'quick_ping',status:'COMPLETED'}],fault:null},
      aggregate_reserved_owners:reserved}
    vi.stubGlobal('fetch',vi.fn(async()=>json(value)))
    await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('预约所有者')
  },
)

it('accepts a running MR Mesh unattended reservation and returns its cycle evidence status', async () => {
  const value: IntegerUnattendedStatus = {
    ...ready,
    owners: { ...ready.owners, mr_mesh_link: { configured: true, state: 'RUNNING', drain: 'UNCONFIRMED' } },
    cycle: { active: true, state: 'WAITING', period_seconds: 30, rounds_started: 1, rounds_completed: 0,
      last_results: [], fault: null },
    aggregate_reserved_owners: ['mr_mesh_link'],
    mr_mesh_cycle: { cycle_id: 'b'.repeat(32), state: 'running', active: true,
      target: { device_id: '9007199254740993', address_id: '9007199254740994', role: 'PRIMARY', address: '192.0.2.1' },
      period_seconds: 30, rounds_started: 1, rounds_completed: 0, failure_reason: null, last: null },
  }
  vi.stubGlobal('fetch', vi.fn(async () => json(value)))
  expect(await getIntegerUnattendedStatus(scope)).toEqual(value)
})

it('accepts an independent MR Mesh cycle with an empty aggregate reservation', async () => {
  const configured = { configured: true, state: 'READY', drain: 'NOT_PROBED' } as const
  const value: IntegerUnattendedStatus = {
    ...ready,
    aggregate_start_available: true,
    owners: { ...ready.owners, quick_ping: configured, heartbeat: configured,
      mr_mesh_link: { configured: true, state: 'OWNED', drain: 'UNCONFIRMED' } },
    aggregate_reserved_owners: [],
    mr_mesh_cycle: { cycle_id: 'b'.repeat(32), state: 'waiting', active: true,
      target: { device_id: '9007199254740993', address_id: '9007199254740994', role: 'PRIMARY', address: '192.0.2.1' },
      period_seconds: 30, rounds_started: 1, rounds_completed: 1, failure_reason: null, last: null },
  }
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(json(value))
    .mockResolvedValueOnce(json({ ...value, aggregate_reserved_owners: ['mr_mesh_link'] }))
    .mockResolvedValueOnce(json({ ...value, owners: { ...value.owners, mr_mesh_link: absent } }))
  vi.stubGlobal('fetch', fetchMock)
  expect(await getIntegerUnattendedStatus(scope)).toEqual(value)
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('预约所有者')
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('MR Mesh cycle status is invalid')
})

it('validates the bounded Syslog task preview without mistaking it for complete History', async () => {
  const tasks=Array.from({length:128},(_,i)=>({task_id:i+10,session_id:i+200,operation:'SYSLOG',state:'RUNNING',outcome:null,fact_count:null}))
  const run={owner:'syslog',identity_origin:'HOST_BOUND_RUN',run_id:1,session_id:2,tasks_binding:'READ',tasks,tasks_total_count:160,tasks_has_more:true}
  const snapshot={...ready,coverage:'CURRENT_HOST_BOUND_ONLY',quick_ping_task:{status:'NOT_BOUND',task:null},other_runs:[run]}
  vi.stubGlobal('fetch',vi.fn(async()=>json(snapshot)))
  expect((await getIntegerUnattendedTasks(scope)).other_runs[0]?.tasks_total_count).toBe(160)
  for(const invalid of [{...run,tasks_has_more:false},{...run,tasks_total_count:127},{...run,tasks:tasks.slice(1)},{...run,tasks_total_count:undefined}]) {
    vi.stubGlobal('fetch',vi.fn(async()=>json({...snapshot,other_runs:[invalid]})))
    await expect(getIntegerUnattendedTasks(scope)).rejects.toThrow('Host')
  }
})


it('loads an old site as empty without issuing any write or capture',async()=>{
  const empty={model:'netconsole-v2-integer',schema_version:1,site_id:scope.siteId,launch_id:scope.launchId,schema_ready:false,revision:null,plan:null}
  const fetchMock=vi.fn(async()=>json(empty))
  vi.stubGlobal('fetch',fetchMock)
  expect(await getIntegerSavedUnattendedPlan(scope)).toEqual(empty)
  const calls=fetchMock.mock.calls as unknown as Array<[RequestInfo|URL,RequestInit]>
  expect(calls).toHaveLength(1)
  expect(String(calls[0]![0])).toContain('/unattended/plan?')
  expect(calls[0]![1]?.method).toBeUndefined()
})

it('accepts the exact former endpoint for an ordinary ADDRESS_CLOSED review', async () => {
  const former = { device_id: 4, address_id: 5, state: 'UNAVAILABLE',
    device_name: 'retired endpoint', role: 'BACKUP', address: '192.0.2.10', reason: 'ADDRESS_CLOSED' }
  const response = {
    model: 'netconsole-v2-integer', schema_version: 1, site_id: scope.siteId, launch_id: scope.launchId,
    schema_ready: true, revision: 'b'.repeat(64),
    plan: {
      quick_ping_targets: [former],
      heartbeat_targets: [{ ...former, role: 'PRIMARY' }],
      mr_mesh_targets: [{ ...former, device_id: 6, address_id: 7, address: '2001:db8::7' }],
      syslog: false, period_seconds: 5,
    },
  }
  const fetchMock = vi.fn(async () => json(response))
  vi.stubGlobal('fetch', fetchMock)

  await expect(getIntegerSavedUnattendedPlan(scope)).resolves.toEqual(response)

  const readQuickPingReview = (fields: Record<string, unknown>) => {
    fetchMock.mockResolvedValueOnce(json({
      ...response, plan: { ...response.plan, quick_ping_targets: [{ ...former, ...fields }] },
    }))
    return getIntegerSavedUnattendedPlan(scope)
  }
  await expect(readQuickPingReview({ reason: 'ADDRESS_UNUSABLE', address: null, role: null })).resolves.toBeDefined()
  for (const invalid of [{ address_id: '5' }, { address: '0.0.0.0' }, { address: '192.000.2.10' },
    { address: null }, { role: null }, { role: 'SECONDARY' }, { reason: 'ADDRESS_UNUSABLE' }]) {
    await expect(readQuickPingReview(invalid)).rejects.toThrow('内容未确认')
  }
})

it('saves only exact plan and CAS witness, and refuses mismatched fresh return evidence',async()=>{
  const chosen={quick_ping_targets:[{device_id:'4',address_id:'5'}],heartbeat_targets:[],syslog:true,period_seconds:12}
  const response={model:'netconsole-v2-integer',schema_version:1,site_id:scope.siteId,launch_id:scope.launchId,schema_ready:true,revision:'b'.repeat(64),
    plan:{...chosen,quick_ping_targets:[{device_id:4,address_id:5,state:'READY',device_name:'已核实设备',role:'BACKUP',address:'192.0.2.10',reason:null}]}}
  const fetchMock=vi.fn(async()=>json(response))
  vi.stubGlobal('fetch',fetchMock)
  expect(await saveIntegerUnattendedPlan(scope,chosen,null,'c'.repeat(64))).toEqual(response)
  const calls=fetchMock.mock.calls as unknown as Array<[RequestInfo|URL,RequestInit]>
  expect(calls[0]![1].method).toBe('PUT')
  expect(JSON.parse(String(calls[0]![1].body))).toEqual({plan:chosen,expected_revision:null,syslog_revision:'c'.repeat(64)})
  expect(String(calls[0]![0])).toContain('/unattended/plan?')
  fetchMock.mockResolvedValueOnce(json({...response,plan:{...response.plan,quick_ping_targets:[{...response.plan.quick_ping_targets[0],device_id:6}]}}))
  await expect(saveIntegerUnattendedPlan(scope,chosen,'b'.repeat(64),'c'.repeat(64))).rejects.toThrow('回读未确认')
  await expect(saveIntegerUnattendedPlan(scope,{...chosen,quick_ping_targets:[{device_id:'4\n',address_id:'5'}]},null,'c'.repeat(64))).rejects.toThrow('有效')
  expect(fetchMock).toHaveBeenCalledTimes(2)
})


it.each(['RETAINED','RETAINED_PARTIAL'])('accepts explicit existing Syslog owner result %s but never from a finite owner',async reused=>{
  const selection={quick_ping_targets:[{device_id:'4',address_id:'5'}],heartbeat_targets:[],syslog:true,syslog_revision:'c'.repeat(64)}
  const response={...ready,owners:{...ready.owners,quick_ping:{configured:true,state:'READY',drain:'NOT_PROBED'}},
    start_results:[{owner:'quick_ping',status:'QUEUED'},{owner:'syslog',status:reused}]}
  const fetchMock=vi.fn(async()=>json(response,202))
  vi.stubGlobal('fetch',fetchMock)
  expect(await startIntegerUnattended(scope,selection)).toEqual(response)
  fetchMock.mockResolvedValueOnce(json({...response,start_results:[{owner:'quick_ping',status:reused},{owner:'syslog',status:'ACCEPTED'}]},202))
  await expect(startIntegerUnattended(scope,selection)).rejects.toThrow('启动结果未确认')
})

it('accepts a standalone MR Radio cycle result and rejects mixed sources before dispatch', async () => {
  const radio = { device_id:'4', address_id:'5', role:'BACKUP' as const, address:'192.0.2.10', radio:2 as const }
  const response = {
    ...ready, aggregate_start_available: false, aggregate_reserved_owners: ['mr_radio_statistics'],
    owners: { ...ready.owners, mr_mesh_link: { configured:true, state:'QUEUED', drain:'NOT_PROBED' } },
    cycle: { active:true, state:'RUNNING', period_seconds:5, rounds_started:0, rounds_completed:0, fault:null,
      last_results:[{owner:'mr_radio_statistics', status:'QUEUED'}] },
    start_results:[{ owner:'mr_radio_statistics', status:'QUEUED' }],
  }
  const fetchMock = vi.fn(async () => json(response, 202))
  vi.stubGlobal('fetch', fetchMock)
  await expect(startIntegerUnattended(scope, {
    quick_ping_targets:[], heartbeat_targets:[], mr_radio_targets:[radio], syslog:false, syslog_revision:null, period_seconds:5,
  })).resolves.toEqual(response)
  await expect(startIntegerUnattended(scope, {
    quick_ping_targets:[{device_id:'7',address_id:'8'}], heartbeat_targets:[], mr_radio_targets:[radio],
    syslog:false, syslog_revision:null, period_seconds:5,
  })).rejects.toThrow('管理地址')
  expect(fetchMock).toHaveBeenCalledTimes(1)
})
